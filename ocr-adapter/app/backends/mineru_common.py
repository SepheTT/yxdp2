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
        return _html_to_text(_table_html(item) or _first_str(item, "text")).strip()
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
        if isinstance(page, dict):
            page_idx = _item_page_idx(page, default=fallback_idx)
            items = page.get("paragraphs") or page.get("items") or page.get("content") or page.get("elements") or []
        elif isinstance(page, list):
            page_idx = fallback_idx
            items = page
        else:
            continue
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            continue
        pages.setdefault(page_idx, [])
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
        return _html_to_text(_table_html(item) or _first_str(item, "text")).strip()
    if item_type in {"image", "chart"}:
        parts = [
            _nested_text(item, "image_caption", "caption", "img_caption"),
            _nested_text(item, "image_footnote", "footnote", "img_footnote"),
            _nested_text(item, "paragraph_content", "text", "content"),
        ]
        return "\n".join(part.strip() for part in parts if part and part.strip()).strip()
    return _nested_text(
        item,
        "paragraph_content",
        "title_content",
        "list_items",
        "equation_content",
        "text",
        "content",
        "page_header_content",
        "page_footer_content",
        "page_number_content",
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


def _content_dict(item: dict[str, Any]) -> dict[str, Any]:
    content = item.get("content")
    return content if isinstance(content, dict) else {}


def _nested_first_str(item: dict[str, Any], *keys: str) -> str:
    content = _content_dict(item)
    for key in keys:
        value = content.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            parts = [str(part) for part in value if isinstance(part, (str, int, float))]
            if parts:
                return "\n".join(parts)
    return _first_str(item, *keys)


def _flatten_nested_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = [_flatten_nested_text(part) for part in value]
        return "".join(part for part in parts if part).strip()
    if isinstance(value, dict):
        if "content" in value:
            content_text = _flatten_nested_text(value.get("content"))
            if content_text:
                return content_text
        parts = [
            _flatten_nested_text(part)
            for key, part in value.items()
            if key not in {"type", "category", "item_type", "bbox", "layout_bbox", "box", "level", "list_type"}
        ]
        return "".join(part for part in parts if part).strip()
    return ""


def _nested_text(item: dict[str, Any], *keys: str) -> str:
    content = _content_dict(item)
    for source in (content, item):
        for key in keys:
            if key not in source:
                continue
            raw = source.get(key)
            if key == "list_items" and isinstance(raw, list):
                text = "\n".join(
                    part
                    for item in raw
                    if (part := _flatten_nested_text(item))
                )
            else:
                text = _flatten_nested_text(raw)
            if text:
                return text
    return ""


def _table_html(item: dict[str, Any]) -> str:
    return _nested_first_str(item, "html", "table_html", "table_body", "content")


def _coerce_bbox(value: Any) -> list[float] | None:
    if isinstance(value, dict):
        candidates = [value.get("bbox"), value.get("layout_bbox"), value.get("box")]
        for candidate in candidates:
            coerced = _coerce_bbox(candidate)
            if coerced is not None:
                return coerced
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    bbox: list[float] = []
    for part in value:
        if isinstance(part, bool) or not isinstance(part, (int, float)):
            return None
        bbox.append(float(part))
    return bbox


def _item_bbox(item: dict[str, Any]) -> list[float] | None:
    for key in ("bbox", "layout_bbox", "box"):
        bbox = _coerce_bbox(item.get(key))
        if bbox is not None:
            return bbox
    return _coerce_bbox(_content_dict(item))


def _listish_text(item: dict[str, Any], *keys: str) -> list[str]:
    content = _content_dict(item)
    values: list[str] = []
    for key in keys:
        raw = content.get(key, item.get(key))
        if isinstance(raw, str) and raw.strip():
            values.append(raw.strip())
        elif isinstance(raw, list):
            text = _flatten_nested_text(raw)
            if text:
                values.append(text)
        elif isinstance(raw, dict):
            text = _flatten_nested_text(raw)
            if text:
                values.append(text)
    return values


def _iter_content_list_items(content_list: Any, *, content_list_version: str) -> list[tuple[int, int, dict[str, Any]]]:
    items_out: list[tuple[int, int, dict[str, Any]]] = []
    if content_list_version == "v2":
        page_item_counts: dict[int, int] = {}
        if isinstance(content_list, dict):
            pages = content_list.get("pages") or content_list.get("content") or content_list.get("items")
        else:
            pages = content_list
        if not isinstance(pages, list):
            return []
        for fallback_idx, page in enumerate(pages):
            if isinstance(page, dict):
                page_idx = _item_page_idx(page, default=fallback_idx)
                items = page.get("paragraphs") or page.get("items") or page.get("elements")
                if items is None and (page.get("type") or page.get("category")):
                    items = [page]
                elif items is None:
                    items = page.get("content") or []
            else:
                page_idx = fallback_idx
                items = page
            if isinstance(items, dict):
                items = [items]
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict):
                    item_idx = page_item_counts.get(page_idx, 0)
                    page_item_counts[page_idx] = item_idx + 1
                    items_out.append((page_idx, item_idx, item))
        return items_out
    if not isinstance(content_list, list):
        return []
    for item_idx, item in enumerate(content_list):
        if isinstance(item, dict):
            items_out.append((_item_page_idx(item), item_idx, item))
    return items_out


def extract_structured_content(content_list: Any, *, content_list_version: str) -> dict[str, Any]:
    """Return a structural MinerU sidecar while preserving the legacy text response."""
    pages: dict[int, list[dict[str, Any]]] = {}
    tables: list[dict[str, Any]] = []
    for page_idx, item_idx, item in _iter_content_list_items(content_list, content_list_version=content_list_version):
        item_type = str(item.get("type") or item.get("category") or "").strip().lower() or "unknown"
        structured: dict[str, Any] = {
            "item_id": f"mineru_p{page_idx + 1}_i{item_idx + 1}",
            "type": item_type,
            "page_idx": page_idx,
            "page_idx_source": "explicit"
            if any(key in item for key in ("page_idx", "page_index", "page_no", "page"))
            else "page_container",
            "order_index": item_idx,
            "bbox": _item_bbox(item),
        }
        if item_type == "table":
            html = _table_html(item)
            structured["content"] = {
                "html": html,
                "text": _html_to_text(html),
                "caption": _listish_text(item, "caption", "table_caption"),
                "footnote": _listish_text(item, "footnote", "table_footnote"),
                "image_source": _nested_first_str(item, "image_source", "image_path", "img_path"),
                "table_type": _nested_first_str(item, "table_type"),
            }
            tables.append(structured)
        elif item_type in {"image", "chart"}:
            structured["content"] = {
                "text": _v2_item_text(item) or _legacy_item_text(item),
                "caption": _listish_text(item, "caption", "img_caption"),
                "footnote": _listish_text(item, "footnote", "img_footnote"),
                "image_source": _nested_first_str(item, "image_source", "image_path", "img_path"),
            }
        else:
            structured["content"] = {"text": _v2_item_text(item) if content_list_version == "v2" else _legacy_item_text(item)}
        pages.setdefault(page_idx, []).append(structured)
    return {
        "schema_version": "mineru_structured_content/v1",
        "content_list_version": content_list_version,
        "pages": [
            {"page_idx": page_idx, "items": sorted(items, key=lambda value: int(value.get("order_index") or 0))}
            for page_idx, items in sorted(pages.items())
        ],
        "tables": sorted(tables, key=lambda value: (int(value.get("page_idx") or 0), int(value.get("order_index") or 0))),
        "table_count": len(tables),
    }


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
