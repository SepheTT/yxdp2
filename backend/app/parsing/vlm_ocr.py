"""VLM (Vision Language Model) OCR parser for PDF documents.

Renders each PDF page to PNG, sends to a Vision API (OpenAI-compatible),
and assembles the per-page Markdown/text into a ParseResult.

Supports:
- Configurable DPI, max pages, concurrency, per-page timeout
- Single-page size protection (auto-reduce DPI if PNG too large)
- Partial success (some pages fail → parse_failed_pages > 0)
- Error classification for diagnostics
"""
from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path

import httpx

from app.core.config import get_settings
from app.parsing.docling_parser import ParseResult

logger = logging.getLogger(__name__)

# Prompt sent to the vision model for each page
_PAGE_PROMPT = (
    "请将此页面的全部内容转换为 Markdown 格式输出。"
    "保留原始结构（标题、段落、列表、表格等），不要添加解释或总结。"
    "如果页面包含表格，请使用 Markdown 表格格式。"
    "如果页面是空白的，请回复 [空白页]。"
)


def parse_pdf_with_vlm(path: Path, *, on_page_limit: str = "fail") -> ParseResult:
    """Parse a PDF by rendering pages to PNG and calling a Vision API.

    Runs an async event loop internally for concurrent API calls.
    Designed to be called from synchronous worker code.

    Args:
        on_page_limit: Behavior when PDF exceeds vlm_ocr_max_pages.
            "fail" (default): return failed ParseResult (KB behavior).
            "truncate": process only the first vlm_ocr_max_pages pages,
            skip the rest (review behavior). Skipped pages are recorded
            in ParseResult.skipped_pages.
    """
    s = get_settings()

    # Open PDF
    try:
        import fitz  # pymupdf
        doc = fitz.open(str(path))
    except Exception as exc:
        error_type = "pdf_encrypted" if "password" in str(exc).lower() else "pdf_corrupted"
        return ParseResult(
            text="",
            pages=[],
            total_pages=0,
            ocr_pages=0,
            parse_status="failed",
            parse_failed_pages=0,
            parse_sources=["vlm_ocr"],
        )

    total_pages = len(doc)
    skipped_pages = 0

    # Page limit check
    if total_pages > s.vlm_ocr_max_pages:
        if on_page_limit == "fail":
            doc.close()
            return ParseResult(
                text="",
                pages=[],
                total_pages=total_pages,
                ocr_pages=0,
                parse_status="failed",
                parse_failed_pages=total_pages,
                parse_sources=["vlm_ocr"],
            )
        # truncate mode: process first N pages only
        pages_to_process = s.vlm_ocr_max_pages
        skipped_pages = total_pages - pages_to_process
        logger.info(
            "PDF has %d pages, VLM OCR limit is %d — processing first %d pages (truncate mode)",
            total_pages, s.vlm_ocr_max_pages, pages_to_process,
        )
    else:
        pages_to_process = total_pages

    # Render pages to PNG
    page_images: list[tuple[int, bytes | None, str | None]] = []  # (page_no, png_bytes, error)
    max_bytes = s.vlm_ocr_render_max_mb * 1024 * 1024

    for page_idx in range(pages_to_process):
        page_no = page_idx + 1
        try:
            page = doc[page_idx]
            pix = page.get_pixmap(dpi=s.vlm_ocr_render_dpi, alpha=False)
            png_bytes = pix.tobytes("png")

            # Size protection: retry with lower DPI
            if len(png_bytes) > max_bytes:
                reduced_dpi = max(72, s.vlm_ocr_render_dpi // 2)
                pix = page.get_pixmap(dpi=reduced_dpi, alpha=False)
                png_bytes = pix.tobytes("png")

            if len(png_bytes) > max_bytes:
                page_images.append((page_no, None, "rendering_failed"))
                logger.warning("Page %d of %s exceeds size limit after DPI reduction", page_no, path.name)
            else:
                page_images.append((page_no, png_bytes, None))
        except Exception as exc:
            page_images.append((page_no, None, "rendering_failed"))
            logger.warning("Failed to render page %d of %s: %s", page_no, path.name, exc)

    doc.close()

    # Call Vision API concurrently
    try:
        loop = asyncio.get_running_loop()
        # Already in async context — run in new thread to avoid blocking
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            results = executor.submit(
                asyncio.run,
                _process_pages_async(page_images, s),
            ).result(timeout=s.vlm_ocr_timeout_seconds * pages_to_process + 30)
    except RuntimeError:
        # No running loop — safe to use asyncio.run
        results = asyncio.run(_process_pages_async(page_images, s))

    # Assemble ParseResult
    pages: list[dict] = []
    texts: list[str] = []
    failed_count = 0

    for page_no, text, error in results:
        if error:
            failed_count += 1
            continue
        if text:
            pages.append({"page_no": page_no, "text": text, "source": "vlm_ocr"})
            texts.append(text)

    ocr_pages = len(pages)
    all_text = "\n\n".join(texts)

    if ocr_pages == 0:
        parse_status = "failed"
    else:
        parse_status = "success"

    return ParseResult(
        text=all_text,
        pages=pages,
        total_pages=total_pages,
        ocr_pages=ocr_pages,
        parse_status=parse_status,
        parse_failed_pages=failed_count,
        skipped_pages=skipped_pages,
        parse_sources=["vlm_ocr"],
    )


async def _process_pages_async(
    page_images: list[tuple[int, bytes | None, str | None]],
    settings,
) -> list[tuple[int, str | None, str | None]]:
    """Process all pages concurrently with semaphore-based rate limiting.

    Returns: [(page_no, extracted_text_or_None, error_type_or_None), ...]
    """
    sem = asyncio.Semaphore(settings.vlm_ocr_concurrency)
    results: list[tuple[int, str | None, str | None]] = []

    async with httpx.AsyncClient(timeout=httpx.Timeout(settings.vlm_ocr_timeout_seconds + 10)) as client:
        tasks = []
        for page_no, png_bytes, render_error in page_images:
            if render_error:
                results.append((page_no, None, render_error))
                continue
            tasks.append(_process_single_page(client, sem, page_no, png_bytes, settings))

        if tasks:
            task_results = await asyncio.gather(*tasks, return_exceptions=True)
            for r in task_results:
                if isinstance(r, Exception):
                    logger.error("Unexpected error in VLM page processing: %s", r)
                    results.append((0, None, "api_error"))
                else:
                    results.append(r)

    # Sort by page number
    results.sort(key=lambda x: x[0])
    return results


async def _process_single_page(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    page_no: int,
    png_bytes: bytes,
    settings,
) -> tuple[int, str | None, str | None]:
    """Send a single page image to the Vision API.

    Returns: (page_no, extracted_text, error_type)
    """
    async with sem:
        b64_image = base64.b64encode(png_bytes).decode("ascii")
        payload = {
            "model": settings.vlm_ocr_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{b64_image}"},
                        },
                        {"type": "text", "text": _PAGE_PROMPT},
                    ],
                }
            ],
            "max_tokens": 4096,
            "temperature": 0.1,
        }
        headers = {
            "Content-Type": "application/json",
        }
        if settings.vlm_ocr_api_key:
            headers["Authorization"] = f"Bearer {settings.vlm_ocr_api_key}"

        api_url = settings.vlm_ocr_api_base.rstrip("/") + "/chat/completions"

        try:
            resp = await client.post(
                api_url,
                json=payload,
                headers=headers,
                timeout=settings.vlm_ocr_timeout_seconds,
            )
        except httpx.TimeoutException:
            logger.warning("VLM OCR timeout on page %d", page_no)
            return (page_no, None, "api_timeout")
        except httpx.HTTPError as exc:
            logger.warning("VLM OCR HTTP error on page %d: %s", page_no, exc)
            return (page_no, None, "api_error")

        if resp.status_code != 200:
            logger.warning(
                "VLM OCR API returned %d on page %d: %s",
                resp.status_code,
                page_no,
                resp.text[:200],
            )
            return (page_no, None, "api_error")

        try:
            data = resp.json()
            text = data["choices"][0]["message"]["content"].strip()
            if not text:
                return (page_no, None, "api_error")
            return (page_no, text, None)
        except (KeyError, IndexError, ValueError) as exc:
            logger.warning("VLM OCR response parse error on page %d: %s", page_no, exc)
            return (page_no, None, "api_error")
