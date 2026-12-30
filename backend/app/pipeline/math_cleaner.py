"""Clean MinerU pseudo-LaTeX physical units & sanitize inline math so raw LaTeX never leaks to PDF."""

from __future__ import annotations

import re


INLINE_MATH_RE = re.compile(r"\$([^$\n]{1,180})\$")


def _try_convert_unit_math_to_plain(inner: str) -> str | None:
    """Convert MinerU over-tagged physical units / simple superscripts into crisp native Unicode text.

    Returns plain text if it's purely a unit/number/footnote superscript (e.g. '45 ℃', '50 kPa', '20%', '^1)^'),
    or None if it is genuine mathematical notation that should be rendered by MiTeX.
    """
    s = inner.strip()
    if not s:
        return ""

    # Genuine complex math indicators -> keep for MiTeX
    if any(k in s for k in (r"\frac", r"\sqrt", r"\sum", r"\int", r"\prod", r"\lim", r"\xrightarrow", r"\rightleftharpoons", r"\matrix", r"\begin")):
        return None

    # Footnote superscript like "^{1)}" or "^ { 1 ) }" or "^{1,2)}"
    m_fn = re.fullmatch(r"\^\s*\{?\s*([0-9,\-a-zA-Z]+\)?)\s*\}?", s)
    if m_fn:
        return f"^{m_fn.group(1)}^"

    # Unwrap \text{...}, \mathrm{...}, \operatorname{...}, \rm{...}, \bf{...}
    unwrapped = s
    for _ in range(3):
        unwrapped = re.sub(r"\\(?:text|mathrm|textrm|mathbf|operatorname|rm)\s*\{([^{}]*)\}", r"\1", unwrapped)

    # Normalize LaTeX spacing and common unit symbols
    unwrapped = re.sub(r"\\[,;:! ]|\\", lambda m: " " if m.group(0) in (r"\,", r"\;", r"\:", r"\ ") else m.group(0), unwrapped)
    unwrapped = re.sub(r"\\quad|\\qquad", " ", unwrapped)
    unwrapped = re.sub(r"\^\s*\{\s*\\circ\s*\}\s*C\b", " ℃", unwrapped)
    unwrapped = re.sub(r"\^\s*\\circ\s*C\b", " ℃", unwrapped)
    unwrapped = re.sub(r"\\circ\s*C\b", "℃", unwrapped)
    unwrapped = re.sub(r"\^\s*\{\s*\\circ\s*\}", "°", unwrapped)
    unwrapped = re.sub(r"\^\s*\\circ\b", "°", unwrapped)
    unwrapped = unwrapped.replace(r"\%", "%")
    unwrapped = unwrapped.replace(r"\pm", "±")
    unwrapped = unwrapped.replace(r"\times", "×")
    unwrapped = unwrapped.replace(r"\cdot", "·")
    unwrapped = unwrapped.replace(r"\geq", "≥").replace(r"\ge", "≥")
    unwrapped = unwrapped.replace(r"\leq", "≤").replace(r"\le", "≤")
    unwrapped = unwrapped.replace(r"\mu", "μ").replace(r"\Omega", "Ω")
    unwrapped = unwrapped.replace(r"\sim", "～").replace("~", " ")

    # Clean leftover braces around simple numbers/units
    unwrapped = re.sub(r"\{([^{}\\]{1,12})\}", r"\1", unwrapped)
    unwrapped = re.sub(r"\s+", " ", unwrapped).strip()
    # Clean spaces before ℃ / % / ° / ) and after (
    unwrapped = re.sub(r"\s+([%°)])", r"\1", unwrapped)
    unwrapped = unwrapped.replace("( ", "(")
    unwrapped = re.sub(r"(\d)\s*℃", r"\1 ℃", unwrapped)

    # If NO backslash LaTeX commands and no unrendered ^/_ remain, it is clean Unicode unit/numeric text!
    if "\\" not in unwrapped and "^" not in unwrapped and "_" not in unwrapped:
        return unwrapped

    return None


def sanitize_latex_for_mitex(expr: str) -> str:
    """Normalize LaTeX macros that MiTeX 0.2.7 may reject (e.g. \\text -> \\mathrm, stray ~)."""
    s = expr.strip()
    s = re.sub(r"\\text\s*\{", r"\\mathrm{", s)
    s = re.sub(r"\\textrm\s*\{", r"\\mathrm{", s)
    s = re.sub(r"\\mathrm\s*\{\s*~\s*", r"\\mathrm{", s)
    s = s.replace(r"\,", " ")
    return s


def clean_inline_pseudo_math(text: str) -> str:
    """Replace unit/numeric pseudo-LaTeX inline spans with crisp Unicode text while preserving real math."""
    if not text:
        return text

    def _repl(m: re.Match) -> str:
        inner = m.group(1)
        plain = _try_convert_unit_math_to_plain(inner)
        if plain is not None:
            return plain
        return f"${sanitize_latex_for_mitex(inner)}$"

    out = INLINE_MATH_RE.sub(_repl, text) if "$" in text else text
    # Normalize "0.5°C" or "温度/°C" or "45° C" -> native GB/T Celsius glyph "℃"
    out = re.sub(r"(\d)\s*°\s*C\b", r"\1 ℃", out)
    out = re.sub(r"°\s*C\b", "℃", out)
    # Remove stray horizontal spaces immediately before full-width CJK punctuation or after CJK opening brackets
    out = re.sub(r"[ \t]+([，。；：！？、）》】」』])", r"\1", out)
    out = re.sub(r"([（《【「『])[ \t]+", r"\1", out)
    # Collapse excess horizontal spaces left by stripped inline math wrappers without destroying newlines
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out
