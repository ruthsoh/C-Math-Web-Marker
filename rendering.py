import re
import streamlit as st

_DISPLAY = re.compile(r"\\\[(.+?)\\\]", re.S)
_INLINE = re.compile(r"\\\((.+?)\\\)", re.S)

# A line counts as math if it contains \command, ^ or _{
_HAS_LATEX = re.compile(r"\\[A-Za-z]+|\^|_\{")

# Tokens inside a math line. Latex pieces are kept; plain English runs get wrapped in \text{}
_TOKEN = re.compile(
    r"\\text\{[^{}]*\}"                       # existing \text{...}: keep
    r"|\\(?:begin|end)\{[^{}]*\}"             # \begin{bmatrix}: keep
    r"|\\[A-Za-z]+"                           # \frac, \vec ...: keep
    r"|(?<![A-Za-z])"
    r"(?![A-Z]+\b)"                           # skip ALL-CAPS names like PQR
    r"(?:[A-Za-z]{3,}|As|If|So|Is|By|In|On|To|At|Or)"
    r"(?:[ ,.;:'\-]+[A-Za-z]+)*[.,]?"         # English run such as "points P, Q and R are collinear."
)


def _wrap_text(line: str) -> str:
    def sub(m):
        s = m.group(0)
        return s if s.startswith("\\") else r"\text{" + s + "}"
    return _TOKEN.sub(sub, line)


def repair_control_chars(text: str) -> str:
    """Fix LaTeX corrupted by JSON/Python escapes."""
    text = text.replace("\x08", "\\b").replace("\x0c", "\\f")
    text = re.sub(r"\t(?=ext|imes|heta|au\b|o\b|an\b)", r"\\t", text)
    text = re.sub(r"\r(?=ight|ho\b)", r"\\r", text)
    text = re.sub(r"\n(?=eq(?![a-z]))", r"\\n", text)
    # literal "\n" typed by the model (not \neq, \nabla, \nu ...) -> real newline
    text = re.sub(r"(?<!\\)\\n(?![a-z])", "\n", text)
    return text


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def display_math(content):
    if not content:
        return

    text = repair_control_chars(str(content))

    # Case 1: the model used \( ... \) or \[ ... \] delimiters
    if r"\(" in text or r"\[" in text:
        text = text.replace("\n", "  \n")
        text = _DISPLAY.sub(lambda m: "\n\n$$" + _clean(m.group(1)) + "$$\n\n", text)
        text = _INLINE.sub(lambda m: "$" + _clean(m.group(1)) + "$", text)
        st.markdown(text)
        return

    # Case 2: bare LaTeX with no delimiters
    plain = []

    def flush():
        if plain:
            st.markdown("  \n".join(plain))
            plain.clear()

    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        if _HAS_LATEX.search(line):
            flush()
            st.latex(_wrap_text(line))
        else:
            plain.append(line)
    flush()


# ---------- plain text for the Excel reports ----------
_SYMBOLS = {
    r"\times": "×", r"\cdot": "·", r"\theta": "θ", r"\pi": "π", r"\neq": "≠", r"\ne": "≠",
    r"\leq": "≤", r"\geq": "≥", r"\le": "≤", r"\ge": "≥", r"\to": "→", r"\rightarrow": "→",
    r"\Rightarrow": "⇒", r"\infty": "∞", r"\therefore": "∴", r"\pm": "±", r"\circ": "°",
    r"\Delta": "Δ", r"\delta": "δ", r"\alpha": "α", r"\beta": "β", r"\lim": "lim",
    r"\left": "", r"\right": "", r"\quad": " ", r"\,": " ",
}


def latex_to_text(s) -> str:
    """Readable plain-text version of the model's LaTeX (for spreadsheet cells)."""
    s = repair_control_chars(str(s or ""))
    prev = None
    while prev != s:                                   # nested fractions
        prev = s
        s = re.sub(r"\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", s)
    s = re.sub(r"\\sqrt\{([^{}]*)\}", r"√(\1)", s)
    s = re.sub(r"\\vec\{([^{}]*)\}", "\\1\u20d7", s)
    s = re.sub(r"\\(?:text|textbf|mathbf|mathrm|hat|bar|overrightarrow)\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\begin\{[bpv]?matrix\}(.*?)\\end\{[bpv]?matrix\}",
               lambda m: "[" + re.sub(r"\s*&\s*", ", ", re.sub(r"\s*\\\\\s*", "; ", m.group(1))).strip(" ;") + "]",
               s, flags=re.S)
    s = re.sub(r"\^\{([^{}]*)\}", lambda m: "^" + (m.group(1) if len(m.group(1)) == 1 else "(" + m.group(1) + ")"), s)
    s = re.sub(r"_\{([^{}]*)\}", r"_\1", s)
    for k in sorted(_SYMBOLS, key=len, reverse=True):
        s = s.replace(k, _SYMBOLS[k])
    s = re.sub(r"\\[\(\)\[\]]|\$", "", s)
    s = s.replace("{", "").replace("}", "")
    return re.sub(r"[ \t]+", " ", s).strip()


def safe_cell(v):
    """Stop text from the VLM being executed as an Excel formula."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return " " + v
    return v
