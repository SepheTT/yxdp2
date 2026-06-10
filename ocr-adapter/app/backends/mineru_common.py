from __future__ import annotations

import base64
import io
import json
import re
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Any

from app.backends.base import OcrBackendError

_PDF_DATA_URI_PREFIX = "data:application/pdf;base64,"
_READY_STATES = {"done", "success", "completed"}
_FAILED_STATES = {"failed", "fail", "error", "canceled", "cancelled"}
_PENDING_STATES = {"pending", "running", "converting", "waiting-file", "waiting_file", "queued", "processing"}


def _decode_pdf_data_uri(file_uri: str) -> bytes:
    if not file_uri.startswith(_PDF_DATA_URI_PREFIX):
        raise OcrBackendError(502, "backend_invalid_schema", "file must be a PDF data URI")
    encoded = file_uri[len(_PDF_DATA_URI_PREFIX):]
    try:
        return base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise OcrBackendError(502, "backend_invalid_schema", "file contains invalid base64") from exc


def _response_json(response: Any, label: str) -> dict[str, Any]:
    if 400 <= response.status_code < 500:
        raise OcrBackendError(502, "backend_client_error", f"{label} returned HTTP {response.status_code}")
    if response.status_code >= 500:
        raise OcrBackendError(502, "backend_server_error", f"{label} returned HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise OcrBackendError(502, "backend_invalid_json", f"{label} returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise OcrBackendError(502, "backend_invalid_schema", f"{label} response must be a JSON object")
    return data


def _get_str(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    return value if isinstance(value, str) else ""


def _header_int(headers: Any, key: str) -> int | None:
    try:
        value = headers.get(key) or headers.get(key.lower())
    except Exception:
        return None
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _content_list_to_pages(content_list: Any, *, content_list_version: str) -> list[str]:
    if content_list_version == "v2":
        return _v2_content_list_to_pages(content_list)
    return _legacy_content_list_to_pages(content_list)


def _legacy_content_list_to_pages(content_list: Any) -> list[str]:
    if not isinstance(content_list, list):
        raise OcrBackendError(502, "backend_invalid_schema", "MinerU legacy content_list must be an array")
    pages: dict[int, list[str]] = {}
    for item in content_list:
        if not isinstance(item, dict):
            continue
        page_idx = _item_page_idx(item)
        text = _legacy_item_text(item)
        if text:
            pages.setdefault(page_idx, []).append(text)
    return _ordered_pages(pages)


def _legacy_item_text(item: dict[str, Any]) -> str:
    item_type = str(item.get("type") or "").strip().lower()
    if item_type in {"text", "title", "list", "list_item", "equation", "interline_equation"}:
        return _first_str(item, "text", "content").strip()
    if item_type == "table":
        return _html_to_text(_first_str(item, "table_body", "table_html", "html", "text", "content")).strip()
    if item_type in {"image", "chart"}:
        parts = [
            _first_str(item, "img_caption", "caption"),
            _first_str(item, "img_footnote", "footnote"),
            _first_str(item, "text", "content"),
        ]
        return "\n".join(part.strip() for part in parts if part and part.strip()).strip()
    if item_type in {"header", "footer", "aside_text", "page_header", "page_footer", "page_number"}:
        return _first_str(item, "text", "content").strip()
    return _first_str(item, "text", "content", "paragraph_content").strip()


def _v2_content_list_to_pages(content_list: Any) -> list[str]:
    if isinstance(content_list, dict):
        page_items = content_list.get("pages") or content_list.get("content") or content_list.get("items")
    else:
        page_items = content_list
    if not isinstance(page_items, list):
        raise OcrBackendError(502, "backend_invalid_schema", "MinerU content_list_v2 must contain pages array")

    pages: dict[int, list[str]] = {}
    for fallback_idx, page in enumerate(page_items):
        if not isinstance(page, dict):
            continue
        page_idx = _item_page_idx(page, default=fallback_idx)
        items = page.get("paragraphs") or page.get("items") or page.get("content") or page.get("elements") or []
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            text = _v2_item_text(item)
            if text:
                pages.setdefault(page_idx, []).append(text)
    return _ordered_pages(pages)


def _v2_item_text(item: dict[str, Any]) -> str:
    item_type = str(item.get("type") or item.get("category") or "").strip().lower()
    if item_type in {"table"}:
        return _html_to_text(_first_str(item, "table_body", "table_html", "html", "text", "content")).strip()
    if item_type in {"image", "chart"}:
        parts = [
            _first_str(item, "caption", "img_caption"),
            _first_str(item, "footnote", "img_footnote"),
            _first_str(item, "paragraph_content", "text", "content"),
        ]
        return "\n".join(part.strip() for part in parts if part and part.strip()).strip()
    return _first_str(
        item,
        "paragraph_content",
        "text",
        "content",
        "page_header",
        "page_footer",
        "page_number",
    ).strip()


def _item_page_idx(item: dict[str, Any], *, default: int = 0) -> int:
    for key in ("page_idx", "page_index", "page_no", "page"):
        value = item.get(key)
        if isinstance(value, int):
            return max(0, value - 1 if key in {"page_no", "page"} and value > 0 else value)
        if isinstance(value, str) and value.strip().isdigit():
            number = int(value.strip())
            return max(0, number - 1 if key in {"page_no", "page"} and number > 0 else number)
    return max(0, default)


def _first_str(item: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            parts = [str(part) for part in value if isinstance(part, (str, int, float))]
            if parts:
                return "\n".join(parts)
    return ""


def _ordered_pages(pages: dict[int, list[str]]) -> list[str]:
    if not pages:
        return []
    max_page = max(pages)
    return [
        "\n\n".join(part for part in pages.get(idx, []) if part).strip()
        for idx in range(max_page + 1)
    ]


class _TextOnlyHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"tr", "p", "br", "div"}:
            self.parts.append("\n")
        elif tag.lower() in {"td", "th"}:
            self.parts.append("\t")

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if text:
            self.parts.append(text)

    def text(self) -> str:
        raw = " ".join(self.parts)
        raw = re.sub(r"[ \t]*\n[ \t]*", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        raw = re.sub(r"[ \t]{2,}", " ", raw)
        return raw.strip()


def _html_to_text(raw: str) -> str:
    if not raw:
        return ""
    parser = _TextOnlyHtmlParser()
    try:
        parser.feed(raw)
        text = parser.text()
        return text or raw.strip()
    except Exception:
        return re.sub(r"<[^>]+>", " ", raw).strip()
