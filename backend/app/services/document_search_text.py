"""Conservative, offset-preserving derivation of search-only formula text.

A replacement is decided on the complete source expression. Callers supply all
ranges that will read that source; a range clipping an expression vetoes it
for every occurrence. Offsets always refer to the unchanged source string.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SEARCH_TEXT_POLICY = "source_formula_search_text/v1"

_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "Delta": "Δ",
    "epsilon": "ε", "theta": "θ", "kappa": "κ", "lambda": "λ", "mu": "μ",
    "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "omega": "ω",
    "varepsilon": "ϵ", "vartheta": "ϑ", "varphi": "ϕ",
    "Gamma": "Γ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "ge": "≥", "geq": "≥", "geqslant": "≥", "le": "≤", "leq": "≤", "leqslant": "≤",
    "times": "×", "div": "÷", "approx": "≈", "pm": "±", "cdot": "·",
    "infty": "∞", "ne": "≠", "neq": "≠", "%": "%",
    "rightarrow": "→", "to": "→", "leftarrow": "←",
}
_SUP = dict(zip("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"))
_SUB = dict(zip("0123456789+-n", "₀₁₂₃₄₅₆₇₈₉₊₋ₙ"))
_TOKEN = re.compile(r"\\([A-Za-z]+|[%])|([_^])\s*\{([^{}]*)\}|([_^])([0-9])")
_WRAPPER = re.compile(r"\s*\{([^{}]+)\}")
_RUN_CHAR = re.compile(r"[A-Za-z0-9\s\\^_{}$%+\-−=*/<>.,;:|&#!?()\[\]~°∞∼μ−×÷·≤≥±α-ωΑ-Ω]")
_MARKER = re.compile(r"\\|\^|_\{|\$")
_PATH = re.compile(r'(?i)(?:[A-Z]:[\\/]|(?:https?|file)://|(?:latex)?images/|\.(?:png|jpg|pdf)\b|\x60)')
_SEGMENTED_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9]*_\{\d+\}\s*-\s*(?:\([A-Za-z0-9-]+\)|[A-Za-z0-9]+)\s*-\s*[A-Za-z0-9]+")


@dataclass(frozen=True)
class FormulaEdit:
    start: int
    end: int
    replacement: str


def has_open_formula(text: str) -> bool:
    """A source ending in open syntax cannot prove its neighbour independent."""
    if not _MARKER.search(text):
        return False
    trailing = re.search(r"\\([A-Za-z]+)\s*$", text)
    return (
        text.count("{") != text.count("}")
        or text.count("$") % 2 != 0
        or bool(trailing and trailing[1] not in _SYMBOLS)
        or bool(re.search(r"[_^]\s*$", text))
    )


def _runs(text: str):
    """Maximal source runs; braces keep even unknown outer macros intact."""
    start = None
    depth = 0
    math = False
    for index, char in enumerate(text):
        allowed = bool(_RUN_CHAR.fullmatch(char)) and char != "\n"
        if start is None:
            if not allowed:
                continue
            start = index
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == "$" and not depth:
            math = not math
        if not allowed and not depth and not math:
            yield start, index
            start = None
    if start is not None:
        yield start, len(text)


def _digit_runs(text: str) -> list[str]:
    # Preserve script roles as boundaries. A superscript digit adjacent to a
    # baseline digit is still a distinct cluster, unlike digit concatenation.
    scripts = "⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉"
    reverse = str.maketrans(scripts, "01234567890123456789")
    return [m.group().translate(reverse) for m in re.finditer(
        r"[0-9]+|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[₀₁₂₃₄₅₆₇₈₉]+", text)]


def _convert_run(value: str) -> str | None:
    if (not value or not _MARKER.search(value) or "\n" in value or _PATH.search(value)
            or _SEGMENTED_IDENTIFIER.search(value)
            or re.search(r"\d\s+\d", value)):
        return None
    if value.count("{") != value.count("}") or value.count("$") not in (0, 2):
        return None
    source = value
    if "$" in value:
        if not (value.startswith("$") and value.endswith("$")):
            return None
        value = value[1:-1]
        if not re.search(r"\\|[\^_=%×÷]", value):
            return None
    out = []
    cursor = 0
    previous_script = False
    while cursor < len(value):
        match = _TOKEN.match(value, cursor)
        if not match:
            if value[cursor] in "\\{}^_$":
                return None
            out.append(value[cursor])
            if not value[cursor].isspace():
                previous_script = False
            cursor += 1
            continue
        name, marker, body, bare_marker, digit = match.groups()
        end = match.end()
        before = "".join(out)
        if name:
            if name in {"mathrm", "text"}:
                wrapper = _WRAPPER.match(value, end)
                if not wrapper:
                    return None
                body = wrapper[1]
                end = wrapper.end()
                if not body.strip() or "_" in body or not re.fullmatch(r"[\w /.,%+−-]+", body):
                    return None
                # A wrapper is typography, but removing it must not merge
                # adjacent digit or word tokens. A quantity + unit is safe.
                left = before[-1:] if before else ""
                right = value[end:end + 1]
                if (left.isdigit() and body[0].isdigit()
                        or right.isdigit() and body[-1].isdigit()
                        or left.isalpha() and body[0].isalnum() and not (left == "μ" and body == "g")
                        or right.isalnum() and body[-1].isalnum()):
                    return None
                replacement = body
            elif name == "mug":
                if not re.search(r"\d\s*$", before) or not re.match(r"(?:/|$|\s|[),.])", value[end:]):
                    return None
                replacement = "μg"
            elif name == "sim":
                if not (re.search(r"\d\s*$", before) and re.match(r"\s*[+−-]?\d", value[end:])):
                    return None
                replacement = "∼"
            elif name == "circ":
                if not re.search(r"\d\s*$", before):
                    return None
                replacement = "°"
            elif name in _SYMBOLS:
                replacement = _SYMBOLS[name]
                # TeX's command-terminating space with micro-grams.
                if name == "mu":
                    unit_space = re.match(r" +(?=g\b|\\mathrm\{g\})", value[end:])
                    if unit_space:
                        end += unit_space.end()
            else:
                return None
            previous_script = False
        else:
            marker = marker or bare_marker
            body = body if body is not None else digit
            if previous_script or not body or body != body.strip():
                return None
            base = re.search(r"[A-Za-z0-9]+$", before.rstrip())
            if marker == "^" and body == r"\circ" and base and base[0][-1].isdigit():
                replacement = "°"
            else:
                table = _SUP if marker == "^" else _SUB
                body = body.replace("−", "-")
                if not all(char in table for char in body):
                    return None
                if not base:
                    # Explicit isotope prefix, never an unattached footnote.
                    if marker != "^" or not body.isdigit() or not re.match(r"[A-Z][a-z]?(?![A-Za-z0-9])", value[end:]):
                        return None
                elif marker == "^" and not (
                    base[0] == "10" or (len(base[0]) == 1 and base[0].isalpha())
                    or (body.startswith(("+", "-")) and body[1:].isdigit())
                    or base[0] in {"mm", "cm", "km", "dm"}
                ):
                    return None
                elif marker == "_" and not base[0][0].isalpha():
                    return None
                if value[end:end + 1].isdigit():
                    return None
                replacement = "".join(table[char] for char in body)
            if before.endswith(" ") and marker == "^":
                out[-1] = out[-1].rstrip()
                while out and not out[-1]:
                    out.pop()
            previous_script = True
        out.append(replacement)
        cursor = end
    result = "".join(out)
    if result == source or _digit_runs(source) != _digit_runs(result):
        return None
    return result


def formula_edits(text: str, ranges: list[tuple[int, int]] | None = None) -> list[FormulaEdit]:
    if not _MARKER.search(text) or "`" in text or _PATH.search(text):
        return []
    ranges = [(0, len(text))] if ranges is None else ranges
    edits = []
    for start, end in _runs(text):
        raw = text[start:end]
        start += len(raw) - len(raw.lstrip())
        end -= len(raw) - len(raw.rstrip())
        if start >= end or not any(a <= start < end <= b for a, b in ranges):
            continue
        if any(a < end and start < b and not a <= start < end <= b for a, b in ranges):
            continue
        # A formula continuation on the other side of a physical line
        # boundary is not an independently proven complete expression.
        before_line = text[:start].rstrip(" \t")
        after_line = text[end:].lstrip(" \t")
        if (re.search(r"(?:[=+*/^_-]|\\[A-Za-z]+)\s*\n$", before_line)
                or re.match(r"\n\s*[=+*/^_±×÷]", after_line)):
            continue
        replacement = _convert_run(text[start:end])
        if replacement is not None:
            edits.append(FormulaEdit(start, end, replacement))
    return edits


def apply_formula_edits(text: str, edits: list[FormulaEdit], start: int = 0, end: int | None = None) -> str:
    end = len(text) if end is None else end
    pieces = []
    cursor = start
    for edit in edits:
        if start <= edit.start < edit.end <= end:
            pieces.extend((text[cursor:edit.start], edit.replacement))
            cursor = edit.end
    pieces.append(text[cursor:end])
    return "".join(pieces)


def readable_formula_text(text: str) -> str:
    return apply_formula_edits(text, formula_edits(text))


def formula_query_variants(query: str) -> list[str]:
    """Keep literal queries; add only variants that round-trip through the rule.

    The FTS analyser is intentionally lossy, so these remain candidate queries.
    Exact evidence matching continues to use the original literal.
    """
    derived = readable_formula_text(query)
    if derived != query:
        return [query, derived]
    inverse = {symbol: name for name, symbol in _SYMBOLS.items()
               if symbol not in {"%", "→", "←"}}
    inverse.update({"≥": "geq", "≤": "leq", "∼": "sim"})
    supers = {value: key for key, value in _SUP.items()}
    subs = {value: key for key, value in _SUB.items()}
    pattern = re.compile(
        "[" + "".join(supers) + "]+|[" + "".join(subs) + "]+|["
        + re.escape("".join(inverse)) + "]"
    )

    def reverse(match: re.Match) -> str:
        token = match[0]
        if token[0] in supers:
            return "^{" + "".join(supers[c] for c in token) + "}"
        if token[0] in subs:
            return "_{" + "".join(subs[c] for c in token) + "}"
        if token == "μ" and query[match.end():].startswith("g"):
            return r"\mu "
        return "\\" + inverse[token]

    variant = pattern.sub(reverse, query)
    if variant != query and readable_formula_text(variant) == query:
        return [query, variant]
    return [query]
