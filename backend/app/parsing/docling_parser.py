from __future__ import annotations

from pathlib import Path


def parse_pdf_to_text(path: Path) -> str:
    # Phase 1 bootstrap parser: keeps the pipeline shape without external OCR deps.
    raw = path.read_bytes()
    decoded = raw.decode("utf-8", errors="ignore").strip()
    return decoded or f"[binary-pdf-content] source={path.name}"
