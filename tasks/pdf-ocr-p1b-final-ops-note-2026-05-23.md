# PDF OCR P1-B Final Ops Note

> Date: 2026-05-23
> Scope: P1-B final deletion and strategy convergence after the guarded backfill.

## Completed State

- Legacy PDF fallback code has been removed from runtime:
  - `backend/app/parsing/docling_parser.py`
  - `backend/app/parsing/ocrmypdf_runner.py`
  - `backend/app/parsing/paddle_ocr.py`
- Current PDF parse strategies are only `fast` and `vlm_ocr`.
- `legacy`, `adaptive`, and `opendataloader` are removed runtime values. If one reaches the router after database normalization, parsing fails closed with `parse_sources=["invalid_parse_strategy"]`.
- Boot-time database normalization converts historical `kb_documents.parse_strategy IN ('adaptive', 'opendataloader')` to `vlm_ocr`. This is a DB metadata update only; it does not reparse files, enqueue jobs, or rewrite chunks.

## Operational Behavior Changes

### VLM OCR Disabled

After P1-B, `VLM_OCR_ENABLED=false` no longer falls back to the removed legacy OCR chain. PDFs with `parse_strategy="vlm_ocr"` degrade to the `fast` text-layer parser.

Impact: scanned PDFs may produce empty or partial text when OCR is disabled. This is the expected emergency-disable behavior after legacy fallback deletion.

### Image File OCR

Standalone image uploads such as `.png`, `.jpg`, `.jpeg`, `.bmp`, `.tif`, and `.tiff` no longer use PaddleOCR fallback.

Current behavior: these files can still be accepted by the upload allowlist, but non-PDF parsing returns an empty text placeholder rather than OCR text.

Operator guidance:

- For scanned clinical content that needs OCR, package it as PDF and use `vlm_ocr`.
- Do not rely on image-file KB uploads for OCR until a new explicit image OCR feature is designed.
- Release notes should call this out as a known behavior change rather than a regression.

## Verification Commands

```bash
PYTHONPATH=backend python3 -c "from app.core.database import init_db; init_db(); print('init_db ok')"

PYTHONPATH=backend python3 - <<'PY'
from app.core.database import fetch_all, get_conn
with get_conn() as conn:
    rows = fetch_all(
        conn,
        """
        SELECT COALESCE(parse_strategy, '<null>') AS parse_strategy, COUNT(*) AS count
        FROM kb_documents
        GROUP BY 1
        ORDER BY 1
        """,
    )
print(rows)
PY
```

Expected: no `legacy`, `adaptive`, or `opendataloader` rows remain in `kb_documents.parse_strategy`.
