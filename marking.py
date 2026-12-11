import base64, io, json, re, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx
import numpy as np
import pymupdf
from PIL import Image, ImageOps

from auth import UserError
from config import GEMINI_API_KEY, GEMINI_USE_VERTEX, OPENROUTER_KEYS, PROVIDER_OF
from database import sql
from prompts import SYS, build_grade_prompt, build_scheme_prompt

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MAX_SIDE = 1600
MAX_FILE_SIZE = 15 * 1024 * 1024
MAX_FILES = 20            # Community Cloud has limited RAM; 50 is risky
MAX_PDF_PAGES = 30
ALLOWED_SUFFIXES = {".pdf", ".jpg", ".jpeg", ".png"}

VLM_SLOTS = threading.BoundedSemaphore(5)    # caps concurrent VLM calls across ALL users
_http = httpx.Client(timeout=120)
_key_lock, _ki = threading.Lock(), 0
_gem, _gem_lock = None, threading.Lock()


def validate_upload(filename, raw):
    if not raw:
        raise UserError(f"{filename}: Empty file.")
    if len(raw) > MAX_FILE_SIZE:
        raise UserError(f"{filename}: File exceeds 15 MB.")
    if Path(filename or "").suffix.lower() not in ALLOWED_SUFFIXES:
        raise UserError(f"{filename}: Unsupported file format. Please upload JPG, PNG or PDF.")


def prep_upload(raw: bytes, filename: str) -> list[bytes]:
    """JPG/PNG -> one JPEG page image. PDF -> one JPEG per page."""
    suffix = Path(filename or "").suffix.lower()

    if suffix in {".jpg", ".jpeg", ".png"}:
        try:
            return [prep_image(raw)]
        except Exception as e:
            raise UserError(f"{filename}: Unable to read image. {e}")

    if suffix == ".pdf":
        document = None
        try:
            document = pymupdf.open(stream=raw, filetype="pdf")
            if document.is_encrypted:
                raise UserError(f"{filename}: Password-protected PDFs are not supported.")
            if len(document) == 0:
                raise UserError(f"{filename}: The PDF contains no pages.")
            if len(document) > MAX_PDF_PAGES:
                raise UserError(f"{filename}: Maximum {MAX_PDF_PAGES} PDF pages per file.")
            images = []
            for page in document:
                pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2),
                                      colorspace=pymupdf.csRGB, alpha=False)
                images.append(prep_image(pix.tobytes("png")))
            return images
        except UserError:
            raise
        except Exception as e:
            raise UserError(f"{filename}: Unable to read PDF. {e}")
        finally:
            if document is not None:
                document.close()

    raise UserError(f"{filename}: Unsupported file format. Please upload JPG, PNG or PDF.")

def qlabel(q):
    s = f"Q{q.get('question', '')}"
    for k in ("part", "subpart"):
        if q.get(k):
            s += f"({q[k]})"
    return s

def repair_json(t: str) -> str:
    """Close strings/brackets of truncated model output (stack based)."""
    stack, in_str, esc = [], False, False
    for c in t:
        if in_str:
            esc = (c == "\\" and not esc)
            if c == '"' and not esc: in_str = False
            continue
        if c == '"': in_str = True
        elif c in "{[": stack.append("}" if c == "{" else "]")
        elif c in "}]" and stack: stack.pop()
    t = t.rstrip().rstrip(",")
    return t + ('"' if in_str else "") + "".join(reversed(stack))

# LaTeX commands that start with b/f/n/r/t, which JSON would read as \b \f \n \r \t
_LATEX_CMDS = (
    "begin|beta|bar|binom|boldsymbol|bmatrix|big|bigg|bullet|"
    "frac|forall|flat|"
    "neq|ne|nu|not|notin|nabla|neg|newline|ni|"
    "right|rho|rightarrow|rangle|rceil|rfloor|"
    "text|textbf|textit|times|theta|to|tan|tau|tfrac|therefore|triangle|top|tilde"
)

_ESC_RE = re.compile(
    r'(?P<keep>\\\\|\\"|\\u[0-9a-fA-F]{4})'                    # already valid: leave alone
    r'|(?P<cmd>\\(?=(?:' + _LATEX_CMDS + r')(?![A-Za-z])))'    # \frac, \begin, \times ...
    r'|(?P<bad>\\(?!["\\/bfnrt]|u[0-9a-fA-F]{4}))'             # \( \) \[ \] \vec \sqrt ...
)

def fix_latex_escapes(t: str) -> str:
    """Double single backslashes that are really LaTeX, so json.loads keeps them."""
    return _ESC_RE.sub(lambda m: m.group(0) if m.group("keep") else "\\\\", t)

def parse_json(raw: str):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I)
    t = fix_latex_escapes(t)
    try: return json.loads(t)
    except json.JSONDecodeError: return json.loads(repair_json(t))

def prep_image(raw: bytes) -> bytes:
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    s = MAX_SIDE / max(im.size)
    if s < 1: im = im.resize((round(im.width * s), round(im.height * s)), Image.Resampling.LANCZOS)
    b = io.BytesIO(); im.save(b, "JPEG", quality=92); return b.getvalue()

def data_uri(b: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(b).decode()

def key_of(e) -> str:
    f = lambda v: re.sub(r"[\s().]", "", str(v or "")).lower()
    return "|".join(f(e.get(k)) for k in ("question", "part", "subpart"))

def num(v, d=0.0):
    try: return float(v)
    except (TypeError, ValueError): return d

def normalise_scheme(raw) -> dict:
    qs = raw.get("questions") if isinstance(raw, dict) else raw
    merged = {}
    for e in qs or []:
        if not isinstance(e, dict) or not e.get("question"): continue
        marks = {}
        for t in ("M", "A", "Penalty"):
            v = (e.get("marks") or {}).get(t) or []
            v = [v] if isinstance(v, dict) else v
            marks[t] = [{"value": -abs(num(x.get("value"))) if t == "Penalty" else abs(num(x.get("value"), 1)),
                         "evidence": str(x.get("evidence") or "")} for x in v if isinstance(x, dict)]
        k = key_of(e)
        if k in merged:                      # continuation that slipped through: merge, don't drop
            m = merged[k]
            for t in marks:
                have = {i["evidence"] for i in m["marks"][t]}
                m["marks"][t] += [i for i in marks[t] if i["evidence"] not in have]
            m["working"] = (m["working"] + "\n" + str(e.get("working") or "")).strip()
            m["needs_review"] = m["needs_review"] or bool(e.get("needs_review"))
            continue
        merged[k] = {"question": str(e["question"]), "part": str(e.get("part") or ""),
                     "subpart": str(e.get("subpart") or ""), "topic": str(e.get("topic") or "Other"),
                     "answer": str(e.get("answer") or ""), "working": str(e.get("working") or ""),
                     "conditions": str(e.get("conditions") or ""),
                     "needs_review": bool(e.get("needs_review")), "marks": marks}
    return {"questions": list(merged.values())}

def snap_box(gray: np.ndarray, box, slack=6):
    """Tighten a 0-1000 [ymin,xmin,ymax,xmax] box onto nearby ink (never grows >30%)."""
    h, w = gray.shape
    y0, x0, y1, x1 = box[0] / 1000 * h, box[1] / 1000 * w, box[2] / 1000 * h, box[3] / 1000 * w
    sy0, sy1, sx0, sx1 = max(0, int(y0 - 18)), min(h, int(y1 + 18)), max(0, int(x0 - 18)), min(w, int(x1 + 18))
    ink = gray[sy0:sy1, sx0:sx1] < 200
    rows, cols = np.where(ink.any(1))[0], np.where(ink.any(0))[0]
    if len(rows) and len(cols):
        ny0, ny1 = sy0 + max(0, rows[0] - slack), sy0 + rows[-1] + slack
        nx0, nx1 = sx0 + max(0, cols[0] - slack), sx0 + cols[-1] + slack
        if ny1 - ny0 <= (y1 - y0) * 1.3 and nx1 - nx0 <= (x1 - x0) * 1.3:
            y0, y1, x0, x1 = ny0, ny1, nx0, nx1
    return [round(y0 / h * 1000), round(x0 / w * 1000), round(y1 / h * 1000), round(x1 / w * 1000)]

def valid_box(b):
    return isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b) and b[2] > b[0] and b[3] > b[1]

def finalise(scheme, out, grays=None) -> dict:
    got = {key_of(a): a for a in (out.get("answers") or []) if isinstance(a, dict)}
    res, total, possible, missing = [], 0.0, 0.0, []
    for e in scheme["questions"]:
        a = got.get(key_of(e)) or {}
        if not str(a.get("student_answer") or "").strip():
            missing.append(qlabel(e)); continue            # not detected -> left out
        comps_in = {(c.get("type"), int(num(c.get("index"), -1))): c
                    for c in (a.get("components") or []) if isinstance(c, dict)}
        comps, qtot, qmax = [], 0.0, 0.0
        for t in ("M", "A", "Penalty"):
            for i, m in enumerate(e["marks"][t]):
                c = comps_in.get((t, i), {})
                v = num(c.get("marks_awarded"))
                awarded = min(max(v, 0), m["value"]) if t != "Penalty" else max(min(v, 0), m["value"])
                box = c.get("box_2d") if valid_box(c.get("box_2d")) else None
                pg = min(max(int(num(c.get("page"), 1)) - 1, 0), len(grays or [0]) - 1)
                if box and grays: box = snap_box(grays[pg], box)
                if t != "Penalty": qmax += m["value"]
                qtot += awarded
                comps.append({"type": t, "index": i, "max": m["value"], "awarded": awarded,
                              "evidence": m["evidence"], "reason": str(c.get("reason") or ""),
                              "box": box, "page": pg})
        qtot = max(0.0, qtot)
        total += qtot; possible += qmax
        res.append({"key": key_of(e), "question": e["question"], "part": e["part"], "subpart": e["subpart"],
                    "status": "answered", "student_answer": str(a.get("student_answer") or ""),
                    "total": qtot, "possible": qmax, "components": comps,
                    "student_label": str(a.get("student_label") or ""), "pages": a.get("pages") or [],
                    "match_confidence": a.get("match_confidence") or "high",
                    "needs_review": bool(a.get("needs_review")), "review_note": str(a.get("review_note") or "")})
    return {"total": total, "possible": possible, "questions": res, "not_detected": missing}

def _openrouter(system, text, images, model, max_tokens):
    global _ki
    if not OPENROUTER_KEYS:
        raise UserError("No OpenRouter API keys are configured.")
    content = [{"type": "text", "text": text}] + \
              [{"type": "image_url", "image_url": {"url": u}} for u in images]
    last = ""
    for attempt in range(len(OPENROUTER_KEYS) * 2 + 1):
        with _key_lock:
            key = OPENROUTER_KEYS[_ki % len(OPENROUTER_KEYS)]; _ki += 1
        payload = {"model": model, "temperature": 0, "max_tokens": max_tokens,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": content}]}
        try:
            r = _http.post(OPENROUTER_URL, json=payload, headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as e:
            last = str(e); continue
        if r.status_code in (403, 429, 500, 502, 503, 529):
            last = f"HTTP {r.status_code}"; time.sleep(min(attempt, 3)); continue
        if r.status_code >= 400:
            raise UserError(f"VLM error: {r.text[:300]}")
        return r.json()["choices"][0]["message"]["content"]
    raise UserError(f"VLM failed: {last}")

def _gemini(system, text, images, model, max_tokens):
    global _gem
    from google import genai
    from google.genai import types
    with _gem_lock:
        if _gem is None:
            _gem = (genai.Client(vertexai=True, api_key=GEMINI_API_KEY) if GEMINI_USE_VERTEX
                    else genai.Client(api_key=GEMINI_API_KEY))
    parts = [text] + [types.Part.from_bytes(data=base64.b64decode(u.split(",", 1)[1]),
                                            mime_type="image/jpeg") for u in images]
    resp = _gem.models.generate_content(
        model=model, contents=parts,
        config=types.GenerateContentConfig(
            system_instruction=system, temperature=0,
            max_output_tokens=max_tokens, response_mime_type="application/json"))
    if not resp.text:
        raise UserError("Gemini returned an empty response (possibly blocked or truncated).")
    return resp.text

def vlm(system, text, images, model, max_tokens=16000):
    provider = PROVIDER_OF.get(model)
    if not provider:
        raise UserError("Selected VLM model is not allowed.")
    last = None
    for _ in range(2):                                   # one retry on unreadable JSON
        with VLM_SLOTS:
            raw = (_openrouter if provider == "OpenRouter" else _gemini)(
                system, text, images, model, max_tokens)
        try:
            return parse_json(raw)
        except Exception as e:
            last = e
    raise UserError(f"The VLM returned unreadable output: {last}")

# ---------- mark schemes (all scoped to the login session) ----------
def _as_dict(v):
    """json/jsonb columns come back as dict, text columns as str."""
    return json.loads(v) if isinstance(v, (str, bytes, bytearray)) else v

def load_scheme(mid, session_id):
    r = sql("SELECT id, name, data FROM markschemes WHERE id=%s AND session_id=%s", (mid, session_id))
    if not r:
        raise UserError("Mark scheme not found.")
    return {"id": r[0][0], "name": r[0][1], **_as_dict(r[0][2])}

def list_schemes(session_id):
    rows = sql("SELECT id, name, data, created_at FROM markschemes WHERE session_id=%s "
               "ORDER BY created_at DESC", (session_id,))
    return [{"id": i, "name": n, "created_at": c, "questions": len(_as_dict(d)["questions"])}
            for i, n, d, c in rows]

def create_scheme(session_id, name, model, files):          # files: [(filename, bytes)]
    if not files:
        raise UserError("Upload at least one mark scheme file or photo.")
    if len(files) > MAX_FILES:
        raise UserError(f"Maximum {MAX_FILES} files per upload.")
    imgs = []
    for fn, raw in files:
        validate_upload(fn, raw)
        imgs += [data_uri(b) for b in prep_upload(raw, fn)]
    scheme = normalise_scheme(vlm(SYS, build_scheme_prompt(len(imgs)), imgs, model))
    if not scheme["questions"]:
        raise UserError("No questions could be read from the mark scheme.")
    mid = str(uuid.uuid4())
    sql("INSERT INTO markschemes (id, session_id, name, data) VALUES (%s,%s,%s,%s)",
        (mid, session_id, name, json.dumps(scheme)))
    return load_scheme(mid, session_id)

def update_scheme(mid, session_id, body):
    load_scheme(mid, session_id)
    sql("UPDATE markschemes SET data=%s, name=COALESCE(%s, name) WHERE id=%s AND session_id=%s",
        (json.dumps(normalise_scheme(body)), body.get("name"), mid, session_id))
    return load_scheme(mid, session_id)

# ---------- grading ----------
def grade_group(session_id, scheme, name, group, model):
    try:
        imgs = []
        for fn, raw in group:
            validate_upload(fn, raw)
            imgs += prep_upload(raw, fn)
        grays = [np.array(Image.open(io.BytesIO(b)).convert("L")) for b in imgs]
        out = vlm(SYS, build_grade_prompt(scheme, len(imgs)), [data_uri(b) for b in imgs], model)
        marked = finalise(scheme, out if isinstance(out, dict) else {}, grays)
        pct = marked["total"] / marked["possible"] * 100 if marked["possible"] > 0 else 0
        sql("INSERT INTO marking_statistics (statistic_id, session_id, filename, total_marks, "
            "possible_marks, percentage) VALUES (%s,%s,%s,%s,%s,%s)",
            (str(uuid.uuid4()), session_id, name, marked["total"], marked["possible"], pct))
        return {"filename": name, "ok": True, "images": imgs, **marked}
    except UserError as e:
        return {"filename": name, "ok": False, "error": str(e)}
    except Exception as e:
        return {"filename": name, "ok": False, "error": f"{type(e).__name__}: {e}"}

def grade_all(session_id, scheme, groups, model, on_progress=None):
    """groups: [(student_name, [(filename, bytes), ...]), ...]. Call from the main thread."""
    if sum(len(g) for _, g in groups) > MAX_FILES:
        raise UserError(f"Maximum {MAX_FILES} files per batch.")
    results = [None] * len(groups)
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(grade_group, session_id, scheme, n, g, model): i
                for i, (n, g) in enumerate(groups)}
        for done, f in enumerate(as_completed(futs), 1):
            results[futs[f]] = f.result()
            if on_progress:
                on_progress(done, len(groups))
    return results

def statistics(session_id):
    c, avg_m, avg_p, hi, lo = sql(
        "SELECT COUNT(*), AVG(total_marks), AVG(percentage), MAX(total_marks), MIN(total_marks) "
        "FROM marking_statistics WHERE session_id=%s", (session_id,))[0]
    return {"scripts_marked": c, "average_marks": round(avg_m or 0, 2),
            "average_percentage": round(avg_p or 0, 2),
            "highest_marks": hi or 0, "lowest_marks": lo or 0}