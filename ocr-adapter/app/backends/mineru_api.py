from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
import secrets
import time
import zipfile
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Any

import httpx
from pydantic import ValidationError

from app.backends.base import OcrBackendError
from app.config import Settings
from app.models.schemas import LayoutParsingRequest, LayoutParsingResponse

logger = logging.getLogger(__name__)

_PDF_DATA_URI_PREFIX = "data:application/pdf;base64,"
_DATA_ID_ALLOWED = re.compile(r"[^A-Za-z0-9_.-]+")
_READY_STATES = {"done", "success", "completed"}
_FAILED_STATES = {"failed", "fail", "error", "canceled", "cancelled"}
_PENDING_STATES = {"pending", "running", "converting", "waiting-file", "waiting_file", "queued", "processing"}


class MineruApiBackend:
    def __init__(self, settings: Settings):
        self._settings = settings

    async def call(
        self,
        req: LayoutParsingRequest,
        *,
        trace_headers: dict[str, str],
    ) -> dict[str, Any]:
        pdf_bytes = _decode_pdf_data_uri(req.file)
        request_id = trace_headers.get("X-Request-Id") or "adapter"
        data_id = _make_data_id(request_id, local_sequence=0)
        filename = f"{data_id}.pdf"
        batch_id: str | None = None

        try:
            async with httpx.AsyncClient() as client:
                batch_id, upload_url = await self._create_batch(client, filename=filename, data_id=data_id)
                await self._upload_file(client, upload_url=upload_url, pdf_bytes=pdf_bytes)
                result_item = await self._poll_result(client, batch_id=batch_id, data_id=data_id, filename=filename)
                full_zip_url = _extract_full_zip_url(result_item)
                zip_bytes = await self._download_zip(client, full_zip_url=full_zip_url)

            normalized = _normalize_zip_output(
                zip_bytes,
                request_id=request_id,
                model=self._settings.mineru_model_version,
                batch_id=batch_id,
                data_id=data_id,
                max_uncompressed_mb=self._settings.mineru_zip_max_uncompressed_mb,
            )
            try:
                LayoutParsingResponse.model_validate(normalized)
            except ValidationError as exc:
                raise OcrBackendError(502, "backend_invalid_schema", str(exc)) from exc
            return normalized
        except OcrBackendError as exc:
            if batch_id and exc.retryable is None:
                raise _mark_post_submission_non_retryable(exc) from exc
            raise
        except httpx.TimeoutException as exc:
            raise OcrBackendError(504, "backend_timeout", "MinerU backend timed out", retryable=False) from exc
        except httpx.HTTPError as exc:
            raise OcrBackendError(
                502,
                "backend_http_error",
                "MinerU backend HTTP error",
                retryable=False if batch_id else None,
            ) from exc

    async def _create_batch(
        self,
        client: httpx.AsyncClient,
        *,
        filename: str,
        data_id: str,
    ) -> tuple[str, str]:
        url = self._settings.mineru_api_base.rstrip("/") + "/api/v4/file-urls/batch"
        payload = {
            "files": [
                {
                    "name": filename,
                    "data_id": data_id,
                    "is_ocr": self._settings.mineru_is_ocr,
                }
            ],
            "model_version": self._settings.mineru_model_version,
            "language": self._settings.mineru_language,
            "enable_table": self._settings.mineru_enable_table,
            "enable_formula": self._settings.mineru_enable_formula,
        }
        response = await client.post(
            url,
            json=payload,
            headers=self._auth_headers(content_type="application/json"),
            timeout=httpx.Timeout(self._settings.mineru_apply_timeout_seconds),
        )
        data = _response_json(response, "MinerU upload-url request")
        body = _unwrap_success_data(data, "MinerU upload-url request")
        batch_id = _get_str(body, "batch_id")
        file_urls = body.get("file_urls")
        if not batch_id or not isinstance(file_urls, list) or not file_urls:
            raise OcrBackendError(502, "backend_invalid_schema", "MinerU upload-url response missing batch_id or file_urls")
        upload_url = _extract_upload_url(file_urls[0])
        if not upload_url:
            raise OcrBackendError(502, "backend_invalid_schema", "MinerU upload-url response missing signed URL")
        return batch_id, upload_url

    async def _upload_file(
        self,
        client: httpx.AsyncClient,
        *,
        upload_url: str,
        pdf_bytes: bytes,
    ) -> None:
        response = await client.put(
            upload_url,
            content=pdf_bytes,
            timeout=httpx.Timeout(self._settings.mineru_upload_timeout_seconds),
        )
        if response.status_code >= 400:
            raise OcrBackendError(
                502,
                "backend_upload_failed",
                f"MinerU signed upload returned HTTP {response.status_code}",
            )

    async def _poll_result(
        self,
        client: httpx.AsyncClient,
        *,
        batch_id: str,
        data_id: str,
        filename: str,
    ) -> dict[str, Any]:
        url = self._settings.mineru_api_base.rstrip("/") + f"/api/v4/extract-results/batch/{batch_id}"
        deadline = time.monotonic() + self._settings.mineru_poll_timeout_seconds
        last_state = ""
        while time.monotonic() < deadline:
            response = await client.get(
                url,
                headers=self._auth_headers(),
                timeout=httpx.Timeout(min(15.0, self._settings.mineru_poll_timeout_seconds)),
            )
            data = _response_json(response, "MinerU batch result request")
            body = _unwrap_success_data(data, "MinerU batch result request")
            item = _find_result_item(body, data_id=data_id, filename=filename)
            if item is None:
                last_state = _get_str(body, "state") or _get_str(body, "status") or "result_missing"
                await asyncio.sleep(self._settings.mineru_poll_interval_seconds)
                continue
            state = (_get_str(item, "state") or _get_str(item, "status") or "").strip().lower()
            last_state = state or last_state
            if state in _READY_STATES:
                return item
            if state in _FAILED_STATES:
                message = _get_str(item, "err_msg") or _get_str(item, "error_msg") or _get_str(item, "message") or state
                raise OcrBackendError(502, "mineru_task_failed", f"MinerU task failed: {message[:200]}")
            if state not in _PENDING_STATES:
                logger.info("MinerU task state not final yet: batch_id=%s data_id=%s state=%s", batch_id, data_id, state)
            await asyncio.sleep(self._settings.mineru_poll_interval_seconds)
        raise OcrBackendError(
            504,
            "backend_timeout",
            f"MinerU batch polling timed out; last_state={last_state or 'unknown'}",
            retryable=False,
        )

    async def _download_zip(self, client: httpx.AsyncClient, *, full_zip_url: str) -> bytes:
        max_compressed = self._settings.mineru_zip_max_compressed_mb * 1024 * 1024
        async with client.stream(
            "GET",
            full_zip_url,
            timeout=httpx.Timeout(self._settings.mineru_download_timeout_seconds),
        ) as response:
            if response.status_code >= 400:
                raise OcrBackendError(502, "backend_download_failed", f"MinerU zip download returned HTTP {response.status_code}")
            content_length = _header_int(response.headers, "Content-Length")
            if content_length is not None and content_length > max_compressed:
                raise OcrBackendError(502, "backend_download_too_large", "MinerU zip download exceeds compressed size limit")

            chunks: list[bytes] = []
            total_size = 0
            async for chunk in response.aiter_bytes():
                if not chunk:
                    continue
                total_size += len(chunk)
                if total_size > max_compressed:
                    raise OcrBackendError(502, "backend_download_too_large", "MinerU zip download exceeds compressed size limit")
                chunks.append(chunk)
            if not chunks:
                raise OcrBackendError(502, "backend_download_failed", "MinerU zip download was empty")
            return b"".join(chunks)

    def _auth_headers(self, *, content_type: str | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._settings.mineru_api_token}"}
        if content_type:
            headers["Content-Type"] = content_type
        return headers


def _decode_pdf_data_uri(file_uri: str) -> bytes:
    if not file_uri.startswith(_PDF_DATA_URI_PREFIX):
        raise OcrBackendError(502, "backend_invalid_schema", "file must be a PDF data URI")
    encoded = file_uri[len(_PDF_DATA_URI_PREFIX):]
    try:
        return base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise OcrBackendError(502, "backend_invalid_schema", "file contains invalid base64") from exc


def _make_data_id(request_id: str, *, local_sequence: int) -> str:
    safe_request_id = _sanitize_data_id(request_id)
    suffix = f"-{int(time.time() * 1000)}-{secrets.token_hex(3)}-b{local_sequence}"
    max_prefix = max(1, 128 - len(suffix))
    return f"{safe_request_id[:max_prefix].rstrip('.-_') or 'mineru'}{suffix}"


def _sanitize_data_id(value: str) -> str:
    text = _DATA_ID_ALLOWED.sub("-", str(value or "").strip())
    text = re.sub(r"-{2,}", "-", text).strip(".-_")
    return text[:128] or "mineru"


def _mark_post_submission_non_retryable(exc: OcrBackendError) -> OcrBackendError:
    return OcrBackendError(exc.status_code, exc.error_type, exc.message, retryable=False)


def _response_json(response: httpx.Response, label: str) -> dict[str, Any]:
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


def _unwrap_success_data(payload: dict[str, Any], label: str) -> dict[str, Any]:
    code = payload.get("code")
    if code not in (None, 0, "0"):
        msg = str(payload.get("msg") or payload.get("message") or code)
        raise OcrBackendError(502, "backend_client_error", f"{label} failed with code {code}")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise OcrBackendError(502, "backend_invalid_schema", f"{label} data must be a JSON object")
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


def _extract_upload_url(item: Any) -> str:
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return ""
    for key in ("url", "upload_url", "file_url", "signed_url"):
        value = item.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _find_result_item(body: dict[str, Any], *, data_id: str, filename: str) -> dict[str, Any] | None:
    candidates: list[Any] = []
    for key in ("extract_result", "extract_results", "results", "files"):
        value = body.get(key)
        if isinstance(value, list):
            candidates.extend(value)
    if not candidates and isinstance(body.get("data_id"), str):
        candidates.append(body)

    fallback: dict[str, Any] | None = None
    for item in candidates:
        if not isinstance(item, dict):
            continue
        if item.get("data_id") == data_id:
            return item
        if item.get("file_name") == filename or item.get("filename") == filename or item.get("name") == filename:
            fallback = item
    return fallback


def _extract_full_zip_url(item: dict[str, Any]) -> str:
    for key in ("full_zip_url", "zip_url", "download_url"):
        value = item.get(key)
        if isinstance(value, str) and value:
            return value
    full_zip = item.get("full_zip")
    if isinstance(full_zip, str) and full_zip:
        return full_zip
    raise OcrBackendError(502, "backend_invalid_schema", "MinerU result missing full_zip_url")


def _normalize_zip_output(
    zip_bytes: bytes,
    *,
    request_id: str,
    model: str,
    batch_id: str,
    data_id: str,
    max_uncompressed_mb: int,
) -> dict[str, Any]:
    members = _read_zip_members(zip_bytes, max_uncompressed_mb=max_uncompressed_mb)
    markdown = _read_markdown(members)
    content_list, content_list_version = _read_content_list(members)
    page_texts = _content_list_to_pages(content_list, content_list_version=content_list_version)
    if not page_texts and markdown.strip():
        page_texts = [markdown.strip()]
    if not markdown.strip():
        markdown = "\n\n".join(page_texts).strip()
    if not markdown.strip():
        raise OcrBackendError(502, "empty_response", "MinerU output markdown is empty")

    return {
        "md_results": markdown,
        "layout_details": [
            [{"index": 0, "content": text, "type": "text", "page_idx": idx}]
            for idx, text in enumerate(page_texts)
        ],
        "data_info": {
            "num_pages": len(page_texts) or 1,
            "backend": "mineru_api",
            "model": model,
            "batch_id": batch_id,
            "data_id": data_id,
            "content_list_version": content_list_version,
        },
        "usage": {},
        "request_id": request_id,
    }


def _read_zip_members(zip_bytes: bytes, *, max_uncompressed_mb: int) -> dict[str, bytes]:
    max_uncompressed = max_uncompressed_mb * 1024 * 1024
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise OcrBackendError(502, "backend_invalid_zip", "MinerU returned invalid zip") from exc

    members: dict[str, bytes] = {}
    total_size = 0
    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            path = PurePosixPath(name)
            if name.startswith("/") or any(part in {"", ".."} for part in path.parts):
                raise OcrBackendError(502, "backend_invalid_zip", "MinerU zip contains unsafe member path")
            normalized = str(path)
            if normalized in members:
                raise OcrBackendError(502, "backend_invalid_zip", "MinerU zip contains duplicate member path")
            chunks: list[bytes] = []
            with archive.open(info, "r") as member_file:
                while True:
                    chunk = member_file.read(65536)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > max_uncompressed:
                        raise OcrBackendError(502, "backend_invalid_zip", "MinerU zip exceeds uncompressed size limit")
                    chunks.append(chunk)
            members[normalized] = b"".join(chunks)
    return members


def _read_markdown(members: dict[str, bytes]) -> str:
    md_names = [
        name for name in members
        if name.lower().endswith(".md") and PurePosixPath(name).name.lower() == "full.md"
    ]
    if not md_names:
        md_names = [name for name in members if name.lower().endswith(".md")]
    if not md_names:
        return ""
    return members[sorted(md_names)[0]].decode("utf-8", errors="replace").strip()


def _read_content_list(members: dict[str, bytes]) -> tuple[Any, str]:
    legacy_names = [
        name for name in members
        if PurePosixPath(name).name.lower().endswith("content_list.json")
        and not PurePosixPath(name).name.lower().endswith("content_list_v2.json")
    ]
    if legacy_names:
        return _json_member(members[sorted(legacy_names)[0]], "content_list.json"), "legacy"
    v2_names = [
        name for name in members
        if PurePosixPath(name).name.lower().endswith("content_list_v2.json")
    ]
    if v2_names:
        return _json_member(members[sorted(v2_names)[0]], "content_list_v2.json"), "v2"
    raise OcrBackendError(502, "mineru_content_list_missing", "MinerU zip missing content_list.json and content_list_v2.json")


def _json_member(raw: bytes, label: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OcrBackendError(502, "backend_invalid_schema", f"MinerU {label} is invalid") from exc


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
