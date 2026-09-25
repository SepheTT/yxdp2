"""Audit PDF font dictionaries for pages with an unmappable text layer."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

_TEXT_LAYER_UNMAPPABLE_RATIO = 0.5
_NONSEMANTIC_GLYPH_NAME = re.compile(r"G[0-9A-Fa-f]{2,4}|g\d+|glyph\d+|cid\d+|index\d+")
logger = logging.getLogger(__name__)


def _font_text_unmappable(document: Any, xref: int, font_type: str, encoding: str) -> bool:
    """True when the font dictionary itself proves codes cannot become Unicode."""
    if not xref or document.xref_get_key(xref, "ToUnicode")[0] != "null":
        return False
    if font_type == "Type0":
        # Identity CMaps carry glyph ids only; predefined CMaps still map to Unicode.
        return encoding.startswith("Identity")
    if font_type not in {"Type1", "MMType1", "Type3"}:
        return False
    kind, value = document.xref_get_key(xref, "Encoding")
    if kind == "xref":
        value = document.xref_object(int(value.split()[0]))
    elif kind != "dict":
        return False
    match = re.search(r"/Differences\s*\[(.*?)\]", value, re.S)
    names = re.findall(r"/([^\s/\[\]]+)", match.group(1)) if match else []
    nonsemantic = sum(bool(_NONSEMANTIC_GLYPH_NAME.fullmatch(name)) for name in names)
    return bool(names) and nonsemantic * 2 >= len(names)


def _unmappable_text_layer_pages(source_path: Path, page_numbers: set[int]) -> set[int]:
    """Pages whose text is mostly drawn with fonts that have no Unicode mapping.

    Such text layers (e.g. subset Type1 fonts with /Differences names like /G21
    and no /ToUnicode) extract as code garbage in every extractor, so they cannot
    verify OCR. The evidence is read from the PDF's font dictionaries, not
    inferred from OCR output. Any read failure returns no pages.
    """
    if not page_numbers or not source_path.is_file():
        return set()
    try:
        import fitz
    except ImportError:
        return set()
    unmappable: set[int] = set()
    try:
        with fitz.open(str(source_path)) as document:
            for page_no in sorted(page_numbers):
                if not 1 <= page_no <= document.page_count:
                    continue
                page = document[page_no - 1]
                fonts = [
                    (basefont.split("+", 1)[-1], _font_text_unmappable(document, xref, font_type, encoding))
                    for xref, _ext, font_type, basefont, _name, encoding, *_rest in page.get_fonts(full=True)
                ]
                total = mapped_out = 0
                for block in page.get_text("rawdict").get("blocks") or []:
                    if block.get("type") != 0:
                        continue
                    for line in block.get("lines") or []:
                        for span in line.get("spans") or []:
                            count = len(span.get("chars") or [])
                            # MuPDF truncates span font names; require every
                            # matching font to be unmappable.
                            matches = [flag for name, flag in fonts if name.startswith(str(span.get("font") or ""))]
                            total += count
                            if matches and all(matches):
                                mapped_out += count
                if total and mapped_out / total >= _TEXT_LAYER_UNMAPPABLE_RATIO:
                    unmappable.add(page_no)
    except Exception:
        logger.warning("document text layer font audit failed for %s", source_path.name, exc_info=True)
        return set()
    return unmappable
