from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def ensure_text_layer(pdf_path: str) -> str:
    """
    Best-effort OCR extraction via ocrmypdf sidecar text.
    Returns OCR text on success, otherwise empty string.
    """
    if not shutil.which("ocrmypdf"):
        return ""
    language = os.getenv("OCR_LANGS", "chi_sim+eng").strip() or "chi_sim+eng"

    source = Path(pdf_path)
    if not source.exists():
        return ""

    with tempfile.TemporaryDirectory(prefix="ocrmypdf_") as temp_dir:
        out_pdf = Path(temp_dir) / "ocr_output.pdf"
        sidecar = Path(temp_dir) / "ocr_sidecar.txt"
        cmd = [
            "ocrmypdf",
            "--skip-text",
            "--language",
            language,
            "--sidecar",
            str(sidecar),
            str(source),
            str(out_pdf),
        ]
        try:
            completed = subprocess.run(
                cmd,
                check=False,
                capture_output=True,
                text=True,
                timeout=240,
            )
        except Exception:
            return ""

        if completed.returncode != 0:
            return ""
        if not sidecar.exists():
            return ""
        return sidecar.read_text(encoding="utf-8", errors="ignore").strip()
