"""OpenDataLoader PDF parser — stub pending PoC (Step 0).

Will be implemented in Step 2b after ODL PoC freezes the SDK interface.
"""
from __future__ import annotations

from pathlib import Path

from app.parsing.docling_parser import ParseResult


def parse_pdf_with_opendataloader(path: Path) -> ParseResult:
    """Parse a PDF using OpenDataLoader (in-process library + JVM).

    Placeholder — requires Step 0 PoC + Step 2b implementation.
    """
    raise NotImplementedError(
        "OpenDataLoader parser not yet implemented. "
        "Waiting for ODL PoC (Step 0) to freeze SDK interface."
    )
