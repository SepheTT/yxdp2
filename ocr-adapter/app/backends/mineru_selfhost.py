from __future__ import annotations

import asyncio
import json as _json
import logging
import re as _re
import time
from typing import Any

import fitz
import httpx
from pydantic import ValidationError

from app.backends.base import OcrBackendError
from app.backends.mineru_common import (
    _FAILED_STATES,
    _READY_STATES,
    _content_list_to_pages,
    _decode_pdf_data_uri,
    _get_str,
    _response_json,
)
from app.config import Settings
from app.models.schemas import LayoutParsingRequest, LayoutParsingResponse

logger = logging.getLogger(__name__)

_COVERAGE_THRESHOLD = 0.95  # content_list 拼接需覆盖 md_content 95% 非空白字符，否则回退纯 A 保全文


class MineruSelfhostBackend:
    def __init__(self, settings: Settings):
        self._settings = settings

    async def call(self, req: LayoutParsingRequest, *, trace_headers: dict[str, str]) -> dict[str, Any]:
        s = self._settings
        pdf_bytes = _decode_pdf_data_uri(req.file)
        page_count = _count_pdf_pages(pdf_bytes)
        request_id = trace_headers.get("X-Request-Id") or "adapter"
        base = s.mineru_selfhost_api_base.rstrip("/")
        submit_attempted = False
        task_id = ""
        try:
            async with httpx.AsyncClient() as client:
                # 即将发起 POST /tasks：保守视为"可能已提交"，后续错误一律不可重试
                submit_attempted = True
                task_id = await self._submit(client, base, pdf_bytes)
                deadline = time.monotonic() + s.mineru_poll_timeout_seconds
                await self._poll(client, base, task_id, deadline)
                result = await self._fetch_result(client, base, task_id, deadline)
            md, content_list = _extract_result(result)
            layout_details, mode_info = _build_layout_details(md, content_list, page_count)
            normalized = {
                "md_results": md,
                "layout_details": layout_details,
                "data_info": {
                    "num_pages": page_count,
                    "backend": "mineru_selfhost",
                    "task_id": task_id,
                    "physical_page_count": page_count,
                    **mode_info,
                },
                "usage": {},
                "request_id": request_id,
            }
            try:
                LayoutParsingResponse.model_validate(normalized)
            except ValidationError as exc:
                raise OcrBackendError(502, "backend_invalid_schema", str(exc)) from exc
            return normalized
        except OcrBackendError as exc:
            # 已尝试提交后的错误一律不可重试，避免业务后端 5xx/timeout 重试导致重复 POST /tasks
            if submit_attempted and exc.retryable is None:
                raise OcrBackendError(exc.status_code, exc.error_type, exc.message, retryable=False) from exc
            raise
        except httpx.TimeoutException as exc:
            # POST /tasks 可能已达服务端但响应未收到 → submit_attempted 时不可重试
            raise OcrBackendError(
                504,
                "backend_timeout",
                "MinerU selfhost timed out",
                retryable=False if submit_attempted else None,
            ) from exc
        except httpx.HTTPError as exc:
            raise OcrBackendError(
                502,
                "backend_http_error",
                "MinerU selfhost HTTP error",
                retryable=False if submit_attempted else None,
            ) from exc

    async def _submit(self, client: httpx.AsyncClient, base: str, pdf_bytes: bytes) -> str:
        s = self._settings
        files = {"files": ("sample.pdf", pdf_bytes, "application/pdf")}
        data = {
            "backend": s.mineru_selfhost_backend,
            "lang_list": s.mineru_language,
            "table_enable": str(s.mineru_enable_table).lower(),
            "formula_enable": str(s.mineru_enable_formula).lower(),
            "parse_method": "auto",
            "start_page_id": "0",
            "return_md": "true",
            "return_content_list": "true",
            "response_format_zip": "false",
        }
        resp = await client.post(
            f"{base}/tasks",
            files=files,
            data=data,
            headers=self._headers(),
            timeout=httpx.Timeout(s.mineru_apply_timeout_seconds),
        )
        body = _response_json(resp, "MinerU selfhost submit")
        task_id = _get_str(body, "task_id")
        if not task_id:
            raise OcrBackendError(502, "backend_invalid_schema", "MinerU selfhost /tasks missing task_id")
        return task_id

    async def _poll(self, client: httpx.AsyncClient, base: str, task_id: str, deadline: float) -> None:
        s = self._settings
        last = ""
        while time.monotonic() < deadline:
            resp = await client.get(
                f"{base}/tasks/{task_id}",
                headers=self._headers(),
                timeout=httpx.Timeout(min(15.0, s.mineru_poll_timeout_seconds)),
            )
            body = _response_json(resp, "MinerU selfhost status")
            state = (_get_str(body, "status") or "").strip().lower()
            last = state or last
            if state in _READY_STATES:
                return
            if state in _FAILED_STATES:
                msg = _get_str(body, "error") or state
                raise OcrBackendError(502, "mineru_task_failed", f"MinerU selfhost task failed: {msg[:200]}")
            await asyncio.sleep(s.mineru_poll_interval_seconds)
        raise OcrBackendError(
            504,
            "backend_timeout",
            f"MinerU selfhost polling timed out; last_state={last or 'unknown'}",
            retryable=False,
        )

    async def _fetch_result(
        self, client: httpx.AsyncClient, base: str, task_id: str, deadline: float
    ) -> dict[str, Any]:
        # /result 可能在 status 转 completed 后短暂仍返回 processing（无 results），在 deadline 内短轮询
        s = self._settings
        while True:
            # deadline 已尽则直接 504，避免再阻塞一个完整 download_timeout
            if time.monotonic() >= deadline:
                raise OcrBackendError(
                    504,
                    "backend_timeout",
                    "MinerU selfhost result not ready before deadline",
                    retryable=False,
                )
            single_timeout = min(
                s.mineru_download_timeout_seconds,
                max(0.1, deadline - time.monotonic()),
            )
            resp = await client.get(
                f"{base}/tasks/{task_id}/result",
                headers=self._headers(),
                timeout=httpx.Timeout(single_timeout),
            )
            body = _response_json(resp, "MinerU selfhost result")
            results = body.get("results")
            if isinstance(results, dict) and results:
                return body
            state = (_get_str(body, "status") or "").strip().lower()
            if state in _FAILED_STATES:
                raise OcrBackendError(
                    502,
                    "mineru_task_failed",
                    f"MinerU selfhost result failed: {_get_str(body, 'error') or state}",
                )
            if time.monotonic() >= deadline:
                raise OcrBackendError(
                    504,
                    "backend_timeout",
                    "MinerU selfhost result not ready before deadline",
                    retryable=False,
                )
            await asyncio.sleep(s.mineru_poll_interval_seconds)

    def _headers(self) -> dict[str, str]:
        token = self._settings.mineru_selfhost_token
        return {"Authorization": f"Bearer {token}"} if token else {}


def _count_pdf_pages(pdf_bytes: bytes) -> int:
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            return max(1, doc.page_count)
    except Exception as exc:
        raise OcrBackendError(502, "backend_invalid_pdf", "MinerU selfhost cannot read PDF page count") from exc


def _extract_result(result: dict[str, Any]) -> tuple[str, Any]:
    results = result.get("results")
    if not isinstance(results, dict) or not results:
        raise OcrBackendError(502, "backend_invalid_schema", "MinerU selfhost result missing 'results'")
    entry = next(iter(results.values()))
    if not isinstance(entry, dict):
        raise OcrBackendError(502, "backend_invalid_schema", "MinerU selfhost result entry malformed")
    md = entry.get("md_content")
    if not isinstance(md, str) or not md.strip():
        raise OcrBackendError(502, "empty_response", "MinerU selfhost md_content empty")
    return md, entry.get("content_list")


_COVERAGE_SHINGLE_K = 8  # 字符 n-gram 长度；双向命中率替代 O(n²) difflib


def _parse_content_list(content_list: Any) -> Any:
    """JSON 字符串解码为对象；None / 非法返回 None。"""
    if content_list is None:
        return None
    if isinstance(content_list, str):
        try:
            return _json.loads(content_list)
        except (ValueError, TypeError):
            return None
    return content_list


def _content_list_pages(content_list: Any) -> list[str] | None:
    """Return per-page text (index == page_idx) or None. 支持 list / dict / JSON 字符串。"""
    parsed = _parse_content_list(content_list)
    if parsed is None:
        return None
    # 院内 protocol v2 可能返回 list 或 dict(pages/items)；两种 version 都试
    for version in ("legacy", "v2"):
        try:
            pages = _content_list_to_pages(parsed, content_list_version=version)
            if pages and any(p.strip() for p in pages):
                return pages
        except OcrBackendError:
            continue
    return None


def _raw_max_page_idx(content_list: Any) -> int | None:
    """递归扫描原始 ``page_idx``/``page_index`` 键的最大值（**不做 1->0 归一化**），用于检测
    1-based / 越界。``page_no``/``page`` 不在此列：它们已被 common 归一化，无错位风险。
    找不到任何键返回 None。"""
    parsed = _parse_content_list(content_list)
    if parsed is None:
        return None
    best: int | None = None

    def _walk(node: Any) -> None:
        nonlocal best
        if isinstance(node, dict):
            for key in ("page_idx", "page_index"):
                value = node.get(key)
                idx: int | None = None
                if isinstance(value, bool):
                    idx = None
                elif isinstance(value, int):
                    idx = value
                elif isinstance(value, str) and value.strip().lstrip("-").isdigit():
                    idx = int(value.strip())
                if idx is not None and (best is None or idx > best):
                    best = idx
            for child in node.values():
                _walk(child)
        elif isinstance(node, list):
            for child in node:
                _walk(child)

    _walk(parsed)
    return best


def _shingles(text: str, k: int = _COVERAGE_SHINGLE_K) -> set[str]:
    """字符 k-gram 集合；短于 k 时退化为 {text}。"""
    if len(text) < k:
        return {text}
    return {text[i : i + k] for i in range(len(text) - k + 1)}


def _coverage_stats(actual_text: str, md: str) -> tuple[bool, float]:
    """单次计算覆盖判定 + 覆盖率数值（去 difflib O(n²)）。

    返回 ``(ok, coverage)``：
    - 快速路径：归一化后完全相等 → ``(True, 1.0)``。
    - 前置快筛：全量长度比例需落在 ``[0.95, 1.10] × len(md)``，否则直接拒（catch 尾丢/膨胀）。
    - 主判定：字符 8-gram 双向命中率（catch 等长无关/错页）；两个方向都需 >= 0.95。
    - ``coverage = min(inter/len(gm), inter/len(ga))``（相等时 1.0）。
    """
    a = _re.sub(r"\s+", "", actual_text)
    m = _re.sub(r"\s+", "", md)
    if not m or not a:
        return False, 0.0
    if a == m:
        return True, 1.0
    # 前置快筛：全量长度比例（catch 长文档尾部丢失 / 冗余膨胀）
    length_ok = len(a) >= _COVERAGE_THRESHOLD * len(m) and len(a) <= 1.10 * len(m)
    ga = _shingles(a)
    gm = _shingles(m)
    if not ga or not gm:
        return False, 0.0
    inter = len(ga & gm)
    recall = inter / len(gm)  # md 被覆盖比例
    precision = inter / len(ga)  # actual 与 md 相关比例（catch 等长无关）
    coverage = round(min(recall, precision), 4)
    ok = length_ok and recall >= _COVERAGE_THRESHOLD and precision >= _COVERAGE_THRESHOLD
    return ok, coverage


def _build_layout_details(
    md: str, content_list: Any, page_count: int
) -> tuple[list[list[dict]], dict[str, Any]]:
    """A+B 融合；★内容保真优先★：先做分页健全性 + 覆盖率门槛，任一不满足回退纯 A。

    A+B 启用需**同时**满足：
    1. 无 overflow：原始 ``page_idx`` 最大值 < 物理页数（1-based 末页 idx==page_count 会触发）。
    2. 无 leading-empty 偏移：分配后 ``layout[0]`` 非空（1-based 会让第 0 页空）。
    3. 覆盖率达标（8-gram 双向命中率，单次计算）。

    返回 ``(layout_details, mode_info)``；``mode_info`` 为非破坏性可观测字段，写入 ``data_info``。
    """
    page_count = max(1, page_count)
    pages_text = _content_list_pages(content_list)
    if pages_text:
        layout: list[list[dict]] = [[] for _ in range(page_count)]
        for idx, text in enumerate(pages_text):
            if idx >= page_count:  # page_idx 超界/偏移 → 截断（损失计入覆盖率，触发回退）
                break
            if text and text.strip():
                layout[idx] = [{"index": 0, "content": text, "type": "text", "page_idx": idx}]
        actual = "".join(el["content"] for page in layout for el in page)
        coverage_ok, coverage = _coverage_stats(actual, md)

        # 健全性门槛：overflow（最强信号）→ 覆盖率 → leading-empty（覆盖率本已达标时的 1-based 偏移）
        raw_max_idx = _raw_max_page_idx(content_list)
        fallback_reason: str | None = None
        if raw_max_idx is not None and raw_max_idx >= page_count:
            fallback_reason = "page_idx_overflow"
        elif not coverage_ok:
            fallback_reason = "coverage_below_threshold"
        elif not layout[0]:
            # 覆盖率达标但第 0 页空 → 全文都在但整体右移 → 疑似 1-based 偏移
            fallback_reason = "leading_empty_suspected_1based"

        if fallback_reason is None:
            mode_info = {
                "pagination_mode": "content_list",
                "content_list_coverage": coverage,
                "content_list_pages": len(pages_text),
                "fallback_reason": None,
            }
            return layout, mode_info
        # 分页不健全或覆盖不足 → 回退纯 A（full_text 完整不丢）
        mode_info = {
            "pagination_mode": "content_list_fallback",
            "content_list_coverage": coverage,
            "content_list_pages": len(pages_text),
            "fallback_reason": fallback_reason,
        }
        return _pure_a_layout(md, page_count), mode_info
    # content_list 不可用 → 纯 A（full_text 完整不丢）
    mode_info = {
        "pagination_mode": "pure_a",
        "content_list_coverage": None,
        "content_list_pages": None,
        "fallback_reason": "content_list_unavailable",
    }
    return _pure_a_layout(md, page_count), mode_info


def _pure_a_layout(md: str, page_count: int) -> list[list[dict]]:
    """降级纯 A：全文归 page1，其余空，长度恒 == page_count。"""
    layout: list[list[dict]] = [[] for _ in range(max(1, page_count))]
    layout[0] = [{"index": 0, "content": md, "type": "text", "page_idx": 0}]
    return layout
