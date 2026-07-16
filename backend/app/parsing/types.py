from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ParseResult:
    text: str
    pages: list[dict]
    total_pages: int
    ocr_pages: int
    parse_status: str
    parse_failed_pages: int = 0
    skipped_pages: int = 0
    parse_sources: list[str] | None = None
    metadata: dict[str, Any] | None = None
