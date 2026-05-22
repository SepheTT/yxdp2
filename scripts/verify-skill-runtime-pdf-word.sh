#!/bin/bash
# Verify that the active skill-runtime image can convert a PDF to Word.
set -euo pipefail

IMAGE="${SANDBOX_IMAGE:-skill-runtime:latest}"

docker run --rm -i "$IMAGE" python3 - <<'PY'
from pathlib import Path

import fitz
from pdf2docx import Converter

pdf_path = Path("/tmp/pdf-word-smoke.pdf")
docx_path = Path("/tmp/pdf-word-smoke.docx")

doc = fitz.open()
page = doc.new_page(width=595, height=842)
page.insert_text((72, 72), "PDF to Word smoke test")
doc.save(pdf_path)
doc.close()

converter = Converter(str(pdf_path))
try:
    converter.convert(str(docx_path), start=0, end=1)
finally:
    converter.close()

if not docx_path.exists() or docx_path.stat().st_size <= 0:
    raise SystemExit("pdf2docx did not produce a non-empty docx")

print(f"pdf-word-smoke ok: {docx_path.stat().st_size} bytes")
PY
