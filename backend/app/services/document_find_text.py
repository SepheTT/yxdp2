"""Find-only layout matching. Never normalize stored or publishable evidence."""
from __future__ import annotations


# Explicit Unicode White_Space characters, shared with PostgreSQL TRANSLATE.
# Do not fold punctuation, case, digits, units, or zero-width characters.
LAYOUT_WHITESPACE = "\t\n\v\f\r \u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
_LAYOUT_SET = frozenset(LAYOUT_WHITESPACE)
_LAYOUT_DELETE = str.maketrans("", "", LAYOUT_WHITESPACE)


def layout_find_key(text: str) -> str:
    """A navigation comparison key, not a source identity or source text."""
    return text.translate(_LAYOUT_DELETE)


def find_source_span(text: str, keyword: str) -> tuple[int, int, str] | None:
    """Return offsets into the UNMODIFIED text, with exact matches preferred."""
    key = layout_find_key(keyword)
    if not key:
        return None
    start = text.find(keyword)
    if start >= 0:
        return start, start + len(keyword), "literal"
    positions = [i for i, char in enumerate(text) if char not in _LAYOUT_SET]
    folded = "".join(text[i] for i in positions)
    start = folded.find(key)
    if start < 0:
        return None
    return positions[start], positions[start + len(key) - 1] + 1, "layout_whitespace"
