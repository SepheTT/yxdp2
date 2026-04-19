"""Per-page adaptive PDF parser.

For each page, extracts text with pymupdf first.  Pages yielding fewer
than PAGE_TEXT_THRESHOLD meaningful characters are considered image/scanned
pages and are batch-OCR'd via VLM OCR (GLM-OCR).

Batch splitting respects both a page-count limit and a file-size limit to
stay within GLM-OCR API constraints (100 pages / 50 MB / 180 s timeout).
"""
from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings
from app.parsing.docling_parser import ParseResult

logger = logging.getLogger(__name__)

# ── Tunables ────────────────────────────────────────────────────────
PAGE_TEXT_THRESHOLD = 50       # non-whitespace chars; below → needs OCR
BATCH_MAX_PAGES = 80           # per-batch page cap (API limit 100, margin 20)
BATCH_MAX_SIZE_MB = 40         # per-batch temp PDF size cap (API limit 50 MB)


def parse_pdf_adaptive(path: Path) -> ParseResult:
    """Adaptive PDF parsing: pymupdf text layer + batched VLM OCR for image pages."""
    import fitz  # pymupdf

    try:
        doc = fitz.open(str(path))
    except Exception as exc:
        logger.warning("adaptive_parser: cannot open %s: %s", path.name, exc)
        return _failed(0)

    total_pages = len(doc)
    page_results: list[dict] = []      # final per-page dicts
    ocr_needed: list[tuple[int, int]] = []  # (page_index, estimated_bytes)

    # ── Phase 1: pymupdf text extraction per page (block-aware) ─────
    # Use blocks mode so that visual line structure is preserved.
    # Default get_text() emits glyph-stream order (often one long line per
    # page for Chinese medical PDFs), which defeats downstream line-based
    # heuristics like scan_structure's title detection.
    for i in range(total_pages):
        raw = ""
        try:
            blocks = doc[i].get_text("blocks") or []
            parts: list[str] = []
            for b in blocks:
                # blocks tuple: (x0, y0, x1, y1, text, block_no, block_type)
                if not isinstance(b, (tuple, list)) or len(b) < 7:
                    continue
                if b[6] != 0:  # 0 = text block; skip image blocks
                    continue
                txt = b[4] if isinstance(b[4], str) else ""
                if txt.strip():
                    parts.append(txt.rstrip())
            raw = "\n".join(parts)
        except Exception:
            # Fall back to plain text if blocks mode fails for any reason.
            try:
                raw = doc[i].get_text() or ""
            except Exception:
                raw = ""
        stripped = raw.strip().replace("\n", "").replace(" ", "")
        if len(stripped) >= PAGE_TEXT_THRESHOLD:
            page_results.append({"page_no": i + 1, "text": raw.strip(), "source": "pymupdf"})
        else:
            page_results.append({"page_no": i + 1, "text": "", "source": "pending_ocr"})
            rect = doc[i].rect
            est = int(rect.width * rect.height * 0.5)  # rough per-page size estimate
            ocr_needed.append((i, est))

    text_page_count = total_pages - len(ocr_needed)
    logger.info(
        "adaptive_parser %s: %d pages total, %d text, %d need OCR",
        path.name, total_pages, text_page_count, len(ocr_needed),
    )

    # ── Phase 2: batch OCR ──────────────────────────────────────────
    ocr_ok = 0
    ocr_fail = 0

    if ocr_needed:
        s = get_settings()
        if s.vlm_ocr_enabled and s.vlm_ocr_api_key:
            batches = _split_batches(ocr_needed)
            for batch_indices in batches:
                try:
                    texts = _ocr_batch(doc, batch_indices, path)
                    for idx, text in zip(batch_indices, texts):
                        page_results[idx]["text"] = text
                        page_results[idx]["source"] = "vlm_ocr"
                    ocr_ok += len(batch_indices)
                except Exception:
                    logger.warning(
                        "adaptive_parser: OCR batch failed for %s (%d pages)",
                        path.name, len(batch_indices), exc_info=True,
                    )
                    ocr_fail += len(batch_indices)
                    for idx in batch_indices:
                        page_results[idx]["source"] = "ocr_failed"
        else:
            logger.info("adaptive_parser: VLM OCR not configured, skipping %d image pages", len(ocr_needed))
            ocr_fail = len(ocr_needed)

    doc.close()

    # ── Phase 3: build ParseResult ──────────────────────────────────
    has_content = any(p["text"] for p in page_results)
    full_text = "\n\n".join(p["text"] for p in page_results if p["text"])

    sources = ["pymupdf"]
    if ocr_ok > 0:
        sources.append("vlm_ocr")

    return ParseResult(
        text=full_text,
        pages=page_results,
        total_pages=total_pages,
        ocr_pages=ocr_ok,
        parse_status="success" if has_content else "failed",
        parse_failed_pages=ocr_fail,
        parse_sources=sources,
    )


# ── Internal helpers ────────────────────────────────────────────────

def _failed(total_pages: int) -> ParseResult:
    return ParseResult(
        text="",
        pages=[],
        total_pages=total_pages,
        ocr_pages=0,
        parse_status="failed",
    )


def _split_batches(ocr_pages: list[tuple[int, int]]) -> list[list[int]]:
    """Split OCR page indices into batches respecting page count + size limits."""
    batches: list[list[int]] = []
    cur_batch: list[int] = []
    cur_size = 0
    max_bytes = BATCH_MAX_SIZE_MB * 1024 * 1024

    for page_idx, est_bytes in ocr_pages:
        if cur_batch and (len(cur_batch) >= BATCH_MAX_PAGES or cur_size + est_bytes > max_bytes):
            batches.append(cur_batch)
            cur_batch = []
            cur_size = 0
        cur_batch.append(page_idx)
        cur_size += est_bytes

    if cur_batch:
        batches.append(cur_batch)

    logger.info("adaptive_parser: %d OCR pages → %d batches", len(ocr_pages), len(batches))
    return batches


def _ocr_batch(doc, page_indices: list[int], original_path: Path) -> list[str]:
    """Extract pages → temp PDF → VLM OCR → per-page text list."""
    import fitz

    new_doc = fitz.open()
    for idx in page_indices:
        new_doc.insert_pdf(doc, from_page=idx, to_page=idx)

    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    try:
        new_doc.save(tmp.name)
        new_doc.close()
        tmp.close()

        file_size = Path(tmp.name).stat().st_size
        if file_size > 50 * 1024 * 1024:
            raise ValueError(f"Batch PDF too large: {file_size} bytes (limit 50 MB)")

        from app.parsing.vlm_ocr import parse_pdf_with_vlm
        result = parse_pdf_with_vlm(Path(tmp.name), on_page_limit="fail")

        if result.parse_status == "failed":
            raise RuntimeError(f"VLM OCR returned failed for {len(page_indices)} pages")

        texts: list[str] = []
        for i in range(len(page_indices)):
            if result.pages and i < len(result.pages):
                texts.append(result.pages[i].get("text", ""))
            else:
                texts.append(result.text if len(page_indices) == 1 else "")

        logger.info(
            "adaptive_parser: OCR batch OK for %s — %d pages, %d chars",
            original_path.name, len(page_indices), sum(len(t) for t in texts),
        )
        return texts
    finally:
        try:
            Path(tmp.name).unlink(missing_ok=True)
        except OSError:
            pass
