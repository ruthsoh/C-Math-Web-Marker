import hashlib
import io
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, ImageDraw

import auth
import marking
from auth import UserError
from camera import camera_collector
from config import MODEL_REGISTRY
from marking import qlabel
from rendering import display_math, latex_to_text, safe_cell

st.set_page_config(page_title="C-Math Web Marker", page_icon="📐", layout="wide")

COOKIE = "cmath_session"
COOKIE_DAYS = 7          # the database session decides whether the cookie is still valid


# ----------------------------------------
# STAY LOGGED IN ON REFRESH (browser cookie holds the session token)
# ----------------------------------------

def sync_cookie(token=None):
    """Set (token) or clear (None) the session cookie in the browser."""
    val, age = (token or ""), (COOKIE_DAYS * 86400 if token else 0)
    components.html(
        f"""<script>
        try {{
          const d = window.parent.document;
          d.cookie = "{COOKIE}={val}; path=/; max-age={age}; SameSite=Strict"
                     + (window.parent.location.protocol === "https:" ? "; Secure" : "");
        }} catch (e) {{}}
        </script>""", height=0)


def restore_from_cookie():
    """After a page refresh st.session_state is empty: pick the token up from the cookie once."""
    if st.session_state.get("token") or st.session_state.get("_cookie_checked"):
        return
    st.session_state["_cookie_checked"] = True
    tok = st.context.cookies.get(COOKIE)
    if tok and auth.check_session(tok):
        st.session_state["token"] = tok


def current_user():
    token = st.session_state.get("token")
    if not token:
        return None
    user = auth.check_session(token)
    if not user:      # logged in elsewhere, expired, or account deactivated
        st.session_state.clear()
        st.session_state["_cookie_checked"] = True        # do not re-adopt the stale cookie
        st.session_state["notice"] = ("You were signed out: your account was opened in another "
                                      "tab/device, or your session expired.")
    return user


# ----------------------------------------
# LOGIN PAGE
# ----------------------------------------

def login_page():
    st.title("📐 C-Math Web Marker")

    if st.session_state.pop("_clear_cookie", False):      # explicit logout
        sync_cookie(None)
    if "notice" in st.session_state:
        st.warning(st.session_state.pop("notice"))

    page = st.radio("Select an option",
                    ["Tutor Login", "Create Account", "Administrator Login"], horizontal=True)

    if page == "Tutor Login":
        st.subheader("Tutor Login")
        with st.form("login_form"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Login", use_container_width=True)
        if submitted:
            try:
                u = auth.login(username, password)
            except UserError as e:
                st.error(str(e))
            except Exception as e:
                st.error(f"Could not sign in right now ({type(e).__name__}). Please try again.")
            else:
                st.session_state["token"] = u["token"]
                st.rerun()

    elif page == "Create Account":
        st.subheader("Create Tutor Account")
        st.info("You need an invitation code from the website administrator.")
        with st.form("register_form"):
            username = st.text_input("Create Username")
            password = st.text_input("Create Password", type="password")
            confirm_password = st.text_input("Confirm Password", type="password")
            invitation_code = st.text_input("Tutor Invitation Code", type="password")
            submitted = st.form_submit_button("Create Account", use_container_width=True)
        if submitted:
            if password != confirm_password:
                st.error("Passwords do not match.")
            else:
                try:
                    auth.register(username, password, invitation_code)
                except UserError as e:
                    st.error(str(e))
                except Exception as e:
                    st.error(f"Could not create the account ({type(e).__name__}).")
                else:
                    st.success("Account created. Select Tutor Login to sign in.")
    else:
        admin_login_page()


def admin_login_page():
    st.subheader("Administrator Login")
    with st.form("admin_login_form"):
        username = st.text_input("Administrator Username")
        password = st.text_input("Administrator Password", type="password")
        submitted = st.form_submit_button("Login", use_container_width=True)
    if submitted:
        try:
            auth.admin_login(username, password)
        except UserError as e:
            st.error(str(e))
        else:
            st.session_state.admin_logged_in = True
            st.rerun()


# ----------------------------------------
# ADMIN (same logic as before, compacted)
# ----------------------------------------

def invitation_management_section():
    st.subheader("Invitation Code Management")
    st.write("Generate invitation codes for authorised tutors.")
    if st.button("Generate New Invitation Code", use_container_width=True):
        try:
            code, expires = auth.generate_invitation()
            st.session_state.latest_invitation_code = code
            st.session_state.latest_invitation_expiry = expires.strftime("%Y-%m-%d %H:%M UTC")
        except Exception as e:
            st.error(f"Could not generate a code ({type(e).__name__}).")
    code = st.session_state.get("latest_invitation_code")
    if code:
        st.success("Invitation code generated successfully!")
        st.write("**Your invitation code:**")
        st.code(code, language=None)
        st.caption("This code expires after 7 days and can only be used once. "
                   "Share it privately with the authorised tutor.")
        st.write("Expiry:", st.session_state.latest_invitation_expiry)


def tutor_management_section():
    st.subheader("Registered Tutors")
    try:
        tutors = auth.list_tutors()
    except Exception as e:
        st.error(f"Unable to retrieve tutor accounts: {e}")
        return
    if not tutors:
        st.info("No tutor accounts have been registered.")
        return
    active = sum(1 for t in tutors if t["is_active"])
    c1, c2, c3 = st.columns(3)
    c1.metric("Total Tutors", len(tutors))
    c2.metric("Active Tutors", active)
    c3.metric("Deactivated Tutors", len(tutors) - active)
    st.divider()
    for t in tutors:
        with st.container(border=True):
            col1, col2 = st.columns([3, 1])
            with col1:
                st.write(f"**{t['username']}**")
                st.caption(f"Tutor ID: {t['tutor_id']}")
                st.caption(f"Registered: {t['created_at']}")
                (st.success if t["is_active"] else st.error)(
                    "Account Status: Active" if t["is_active"] else "Account Status: Deactivated")
            with col2:
                label = "Deactivate" if t["is_active"] else "Reactivate"
                if st.button(label, key=f"toggle_{t['tutor_id']}"):
                    try:
                        auth.set_tutor_active(t["tutor_id"], not t["is_active"])
                    except UserError as e:
                        st.error(str(e))
                    else:
                        st.rerun()


def admin_dashboard():
    st.title("Administrator Dashboard")
    st.write("Manage tutor accounts and registration invitation codes.")
    if st.button("Logout", key="admin_logout"):
        st.session_state.clear()
        st.rerun()
    st.divider()
    invitation_management_section()
    st.divider()
    tutor_management_section()


# ----------------------------------------
# TUTOR PAGES
# ----------------------------------------

@st.fragment(run_every="15s")
def session_watchdog():
    if not auth.check_session(st.session_state.get("token")):
        st.rerun()          # full rerun -> current_user() clears state -> login page


def logout(user):
    auth.logout(user["session_id"])      # CASCADE wipes this tutor's schemes + statistics
    st.session_state.clear()
    st.session_state["_cookie_checked"] = True
    st.session_state["_clear_cookie"] = True
    st.rerun()


def main_page(user):
    token = st.session_state["token"]
    if st.session_state.get("_cookie_token") != token:    # write the cookie once per login
        sync_cookie(token)
        st.session_state["_cookie_token"] = token

    session_watchdog()
    st.title("📐 C-Math Web Marker")
    st.caption(f"Signed in as {user['username']}. AI marks are suggestions only.")
    if st.button("Logout"):
        logout(user)

    provider = st.selectbox("VLM Provider", list(MODEL_REGISTRY))
    model_name = st.selectbox("VLM Model", list(MODEL_REGISTRY[provider]))
    model = MODEL_REGISTRY[provider][model_name]

    t1, t2, t3, t4 = st.tabs(["Mark Scheme", "Student Scripts", "Results & Reports", "Statistics"])
    with t1:
        mark_scheme_section(user, model)
    with t2:
        student_script_section(user, model)
    with t3:
        if "marking_results" in st.session_state:
            display_results()
            generate_reports(st.session_state.marking_results)
        else:
            st.info("Mark student scripts first.")
    with t4:
        s = marking.statistics(user["session_id"])
        cols = st.columns(4)
        cols[0].metric("Scripts marked", s["scripts_marked"])
        cols[1].metric("Average %", s["average_percentage"])
        cols[2].metric("Highest", s["highest_marks"])
        cols[3].metric("Lowest", s["lowest_marks"])


def mark_scheme_section(user, model):
    st.header("1. Mark Scheme")
    st.caption("Upload the FULL mark scheme. Scripts are then marked only on the questions "
               "detected in them.")

    scheme_name = st.text_input("Mark Scheme Name", placeholder="e.g. Tutorial 1 - Vectors")
    photos = camera_collector("Take a photo of the mark scheme", "scheme")

    uploaded_schemes = st.file_uploader(
        "Upload Mark Scheme (drag and drop or browse)",
        type=["pdf", "jpg", "jpeg", "png"], accept_multiple_files=True, key="scheme_upload")
    if uploaded_schemes:
        st.write("Selected files:")
        for file in uploaded_schemes:
            st.write("📄", file.name)

    if st.button("Read Mark Scheme"):
        files = [(f.name, f.getvalue()) for f in uploaded_schemes or []] + photos
        with st.spinner("Reading mark scheme..."):
            try:
                result = marking.create_scheme(user["session_id"], scheme_name or "Untitled", model, files)
                st.session_state.current_scheme = result
                st.success(f"Detected {len(result['questions'])} question(s)/part(s).")
            except UserError as e:
                st.error(str(e))
            except Exception as e:
                st.error(f"Unexpected error: {type(e).__name__}: {e}")

    scheme = st.session_state.get("current_scheme")
    if scheme:
        st.subheader("Review Extracted Mark Scheme")
        st.info("Please check the detected questions, answers and marks before using this scheme.")
        st.write("Detected: " + ", ".join(qlabel(q) for q in scheme["questions"]))

        edited_questions = []
        for qi, question in enumerate(scheme["questions"]):
            flag = " ⚠ please check" if question.get("needs_review") else ""
            with st.expander(f"{qlabel(question)}  ·  {question.get('topic', '')}{flag}",
                             expanded=bool(question.get("needs_review"))):
                edited = dict(question)
                k = f"{scheme['id']}_{qi}"

                for field, title in (("answer", "Expected Answer"), ("working", "Expected Working"),
                                     ("conditions", "Conditions")):
                    edited[field] = st.text_area(title, value=question.get(field, ""), key=f"scheme_{field}_{k}")
                    st.caption("Rendered Preview")
                    display_math(edited[field])

                st.write("Marking Criteria")
                for mark_type, components_ in question["marks"].items():
                    for component in components_:
                        st.write(f"**{mark_type}: {component['value']:g} mark(s)**")
                        display_math(component["evidence"])
                edited_questions.append(edited)

        if st.button("Save and Confirm Mark Scheme"):
            try:
                st.session_state.current_scheme = marking.update_scheme(
                    scheme["id"], user["session_id"],
                    {"name": scheme["name"], "questions": edited_questions})
                st.success("Mark scheme updated.")
            except UserError as e:
                st.error(str(e))


def student_script_section(user, model):
    st.header("2. Student Scripts")
    schemes = marking.list_schemes(user["session_id"])
    if not schemes:
        st.warning("Upload a mark scheme first.")
        return
    selected = st.selectbox("Mark Scheme", schemes,
                            format_func=lambda x: f"{x['name']} ({x['questions']} questions)")

    uploaded = st.file_uploader("Drag and drop or browse (PDF, JPG, PNG)",
                                type=["pdf", "jpg", "jpeg", "png"],
                                accept_multiple_files=True, key="student_upload")
    photos = camera_collector("Take a photo of a script page", "script")
    items = [(f.name, f.getvalue()) for f in uploaded or []] + photos
    if not items:
        st.info("Upload files or take photos to begin.")
        return

    st.subheader("Group files by student")
    st.caption("Files with the same student name are marked together as one script, "
               "pages in the order shown. Only questions detected in a script are marked.")
    sig = hashlib.md5("|".join(n for n, _ in items).encode()).hexdigest()[:8]
    df = pd.DataFrame({"File": [n for n, _ in items],
                       "Student": [Path(n).stem for n, _ in items]})
    edited = st.data_editor(df, disabled=["File"], hide_index=True, key=f"grouping_{sig}")

    groups = {}
    for (name, raw), student in zip(items, edited["Student"]):
        groups.setdefault((student or "").strip() or Path(name).stem, []).append((name, raw))
    st.write(f"{len(items)} file(s) → {len(groups)} student(s)")

    if st.button("Mark Scripts", type="primary", use_container_width=True):
        try:
            scheme = marking.load_scheme(selected["id"], user["session_id"])
            bar = st.progress(0.0, text="Starting...")
            results = marking.grade_all(
                user["session_id"], scheme, list(groups.items()), model,
                on_progress=lambda d, t: bar.progress(d / t, text=f"Marked {d}/{t} students"))
            st.session_state.marking_results = results
            bar.empty()
            st.success("Marking completed. See the Results & Reports tab.")
        except UserError as e:
            st.error(str(e))
        except Exception as e:
            st.error(f"Unexpected error: {type(e).__name__}: {e}")


# ----------------------------------------
# RESULTS: script pages on the left, VLM output on the right
# ----------------------------------------

def annotate(raw, comps):
    """Draw the boxes of the selected question on a script page (green full / orange part / red none)."""
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    if not comps:
        return im
    d, (w, h) = ImageDraw.Draw(im), im.size
    for c in comps:
        y0, x0, y1, x1 = c["box"]
        full = c["awarded"] >= c["max"] > 0
        colour = "#1a9d3a" if full else ("#e08a00" if c["awarded"] > 0 else "#d62828")
        d.rectangle([x0 / 1000 * w, y0 / 1000 * h, x1 / 1000 * w, y1 / 1000 * h],
                    outline=colour, width=max(3, w // 300))
    return im


def display_results():
    st.header("3. Marking Results")

    for ri, result in enumerate(st.session_state.marking_results):
        if not result["ok"]:
            st.error(f"{result['filename']}: {result['error']}")
            continue

        with st.expander(result["filename"], expanded=True):
            questions = result["questions"]
            if not questions:
                st.warning("No questions from the mark scheme were detected in this script.")
                continue

            top = st.container()
            left, right = st.columns(2)

            focus = right.selectbox(
                "Highlight on the script", ["None"] + [qlabel(q) for q in questions], key=f"focus_{ri}")
            focus_q = next((q for q in questions if qlabel(q) == focus), None)

            with left:
                st.subheader("Student script")
                with st.container(height=800):
                    for pi, raw in enumerate(result.get("images", [])):
                        st.caption(f"Page {pi + 1}")
                        comps = [c for c in (focus_q["components"] if focus_q else [])
                                 if c.get("box") and c.get("page") == pi]
                        st.image(annotate(raw, comps), use_container_width=True)

            with right:
                st.subheader("Marking")
                with st.container(height=800):
                    for qi, q in enumerate(questions):
                        st.markdown(f"#### {qlabel(q)}")
                        st.caption(f"Detected in script as “{q['student_label'] or '?'}”"
                                   + (f" · page(s) {', '.join(str(p) for p in q['pages'])}" if q["pages"] else ""))
                        if q["match_confidence"] == "low":
                            st.warning("Low confidence match to the mark scheme. Please check.")
                        if q["needs_review"]:
                            st.warning(q["review_note"] or "This question requires tutor review.")

                        st.write("**Student answer:**")
                        display_math(q["student_answer"])

                        for ci, c in enumerate(q["components"]):
                            lo, hi = (c["max"], 0.0) if c["type"] == "Penalty" else (0.0, c["max"])
                            c["awarded"] = st.number_input(
                                f"{c['type']} mark (max {c['max']:g})",
                                min_value=float(lo), max_value=float(hi), value=float(c["awarded"]),
                                step=0.5, key=f"mark_{ri}_{qi}_{ci}")
                            st.write("**Mark scheme evidence:**")
                            display_math(c["evidence"])
                            st.write("**Reason:**")
                            display_math(c["reason"])
                        q["total"] = max(0.0, sum(c["awarded"] for c in q["components"]))
                        st.divider()

            result["total"] = sum(q["total"] for q in questions)
            pct = result["total"] / result["possible"] * 100 if result["possible"] > 0 else 0
            with top:
                c1, c2, c3 = st.columns(3)
                c1.metric("Total marks", f"{result['total']:g} / {result['possible']:g}")
                c2.metric("Percentage", f"{pct:.1f}%")
                c3.metric("Questions marked", len(questions))
                if result.get("not_detected"):
                    st.caption("Not detected in this script (left unmarked): "
                               + ", ".join(result["not_detected"]))


def generate_reports(results):
    marks_rows, detailed_rows, summary_rows = [], [], []

    for result in results:
        if not result["ok"]:
            continue
        for q in result["questions"]:
            q_total = sum(c["awarded"] for c in q["components"])
            q_max = sum(c["max"] for c in q["components"] if c["type"] != "Penalty")
            marks_rows.append({"Student": result["filename"], "Question": qlabel(q),
                               "Marks Awarded": q_total, "Maximum Marks": q_max})
            for c in q["components"]:
                detailed_rows.append({
                    "Student": result["filename"], "Question": qlabel(q), "Mark Type": c["type"],
                    "Marks Awarded": c["awarded"], "Maximum Marks": c["max"],
                    "Student Answer": safe_cell(latex_to_text(q["student_answer"])),
                    "Evidence": safe_cell(latex_to_text(c["evidence"])),
                    "Reason": safe_cell(latex_to_text(c["reason"]))})
        summary_rows.append({"Student": result["filename"], "Total": result["total"],
                             "Possible": result["possible"],
                             "Percentage": round(result["total"] / result["possible"] * 100, 1)
                             if result["possible"] else 0})

    def to_xlsx(sheets):
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            for name, rows in sheets.items():
                pd.DataFrame(rows).to_excel(writer, index=False, sheet_name=name)
        return buf.getvalue()

    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    st.download_button("Download Marks Report",
                       data=to_xlsx({"Marks": marks_rows, "Summary": summary_rows}),
                       file_name="cmath_marks_report.xlsx", mime=xlsx)
    st.download_button("Download Detailed Marking Report",
                       data=to_xlsx({"Detailed Marking": detailed_rows, "Summary": summary_rows}),
                       file_name="cmath_detailed_marking.xlsx", mime=xlsx)


# ----------------------------------------
# ENTRY POINT
# ----------------------------------------

if st.session_state.get("admin_logged_in"):
    admin_dashboard()
else:
    restore_from_cookie()
    user = current_user()
    if user:
        main_page(user)
    else:
        login_page()