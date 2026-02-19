from __future__ import annotations


def ocr_text_fallback(_: bytes) -> str:
    return "[ocr-fallback-not-enabled-in-bootstrap]"
