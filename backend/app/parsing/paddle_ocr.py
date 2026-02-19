from __future__ import annotations

import io


def ocr_text_fallback(image_bytes: bytes) -> str:
    """
    Optional OCR fallback using PaddleOCR if runtime dependency exists.
    Returns empty string when PaddleOCR is unavailable.
    """
    try:
        import numpy as np  # type: ignore
        from PIL import Image  # type: ignore
        from paddleocr import PaddleOCR  # type: ignore
    except Exception:
        return ""

    try:
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        arr = np.asarray(image)
        ocr = PaddleOCR(use_angle_cls=True, lang="ch")
        result = ocr.ocr(arr, cls=True)
    except Exception:
        return ""

    lines: list[str] = []
    for block in result or []:
        for item in block or []:
            if len(item) < 2:
                continue
            text = str(item[1][0]).strip()
            if text:
                lines.append(text)
    return "\n".join(lines).strip()
