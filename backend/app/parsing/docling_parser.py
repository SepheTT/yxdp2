from __future__ import annotations

import re
from pathlib import Path


def parse_pdf_to_text(path: Path) -> str:
    # Phase 1 bootstrap parser: heuristic extraction without external OCR deps.
    raw = path.read_bytes()

    # Try to recover literal strings that often carry PDF text operators.
    literals = re.findall(rb"\(([^)]{2,400})\)", raw)
    literal_texts: list[str] = []
    for part in literals[:25000]:
        text = part.decode("utf-8", errors="ignore").strip()
        if len(text) < 2:
            continue
        if not any(ch.isalpha() or ("\u4e00" <= ch <= "\u9fff") for ch in text):
            continue
        literal_texts.append(text)

    if literal_texts:
        return "\n".join(literal_texts)[:220000]

    decoded = raw.decode("utf-8", errors="ignore")
    # Keep only readable chars to avoid indexing binary gibberish.
    cleaned = "".join(ch if ch.isprintable() else " " for ch in decoded)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:220000] or f"[binary-pdf-content] source={path.name}"
