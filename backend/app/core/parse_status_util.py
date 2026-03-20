"""Parse status decomposition utility.

Extracted from kb_service.py to avoid circular imports between
core.database_pg (migration) and services.kb_service.
"""
from __future__ import annotations


def decompose_parse_status(compound: str) -> tuple[str, list[str]]:
    """Decompose compound parse_status into (normalized_status, sources_list).

    Examples:
        'success_docling' -> ('success', ['docling'])
        'success_docling_ocrmypdf' -> ('success', ['docling', 'ocrmypdf'])
        'success_placeholder' -> ('success', [])
        'success_paddle_ocr' -> ('success', ['paddleocr'])
        'pending' -> ('pending', [])
    """
    if not compound:
        return ("pending", [])
    compound = compound.strip().lower()
    if compound in ("pending", "running", "failed"):
        return (compound, [])
    if not compound.startswith("success"):
        return (compound, [])
    if compound == "success":
        return ("success", [])
    suffix = compound[len("success_"):]
    if not suffix or suffix == "placeholder":
        return ("success", [])
    suffix = suffix.replace("paddle_ocr", "paddleocr")
    sources = [s for s in suffix.split("_") if s]
    return ("success", sources)
