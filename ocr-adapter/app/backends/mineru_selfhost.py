from __future__ import annotations

import asyncio
import json as _json
import logging
import re as _re
import time
import xml.etree.ElementTree as _et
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
    extract_structured_content,
    _get_str,
    _response_json,
)
from app.timing import stage, set_page_count, poll_attempt, poll_sleep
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
        set_page_count(page_count)
        request_id = trace_headers.get("X-Request-Id") or "adapter"
        base = s.mineru_selfhost_api_base.rstrip("/")
        submit_attempted = False
        task_id = ""
        try:
            async with httpx.AsyncClient() as client:
                # 即将发起 POST /tasks：保守视为"可能已提交"，后续错误一律不可重试
                submit_attempted = True
                with stage("submit"):
                    task_id = await self._submit(client, base, pdf_bytes)
                deadline = time.monotonic() + s.mineru_poll_timeout_seconds
                with stage("poll"):
                    await self._poll(client, base, task_id, deadline)
                with stage("download"):
                    result = await self._fetch_result(client, base, task_id, deadline)
            with stage("normalize"):
                md, content_list = _extract_result(result)
                layout_details, mode_info = _build_layout_details(
                    md, content_list, page_count, ab_enabled=s.mineru_selfhost_ab_enabled
                )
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
                    "structured_content": _structured_content(content_list, mode_info),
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
            poll_attempt()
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
            await poll_sleep(s.mineru_poll_interval_seconds)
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
            poll_attempt(result=True)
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
            await poll_sleep(s.mineru_poll_interval_seconds)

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


def _structured_content(content_list: Any, mode_info: dict[str, Any]) -> dict[str, Any] | None:
    parsed = _parse_content_list(content_list)
    if parsed is None:
        return None
    version = "v2" if _looks_like_v2_content_list(parsed) else "legacy"
    structured = extract_structured_content(parsed, content_list_version=version)
    structured["pagination_mode"] = mode_info.get("pagination_mode")
    structured["fallback_reason"] = mode_info.get("fallback_reason")
    structured["pagination_trusted"] = bool(
        mode_info.get("pagination_mode") == "content_list" and not mode_info.get("fallback_reason")
    )
    return structured


def _looks_like_v2_content_list(value: Any) -> bool:
    if isinstance(value, dict):
        if isinstance(value.get("content"), dict):
            return True
        if any(isinstance(value.get(key), list) for key in ("pages", "items", "paragraphs", "elements")):
            return True
        return any(_looks_like_v2_content_list(child) for child in value.values() if isinstance(child, (dict, list)))
    if isinstance(value, list):
        return any(_looks_like_v2_content_list(child) for child in value)
    return False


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


def _ordered_coverage(page_texts_in_order: list[str], md: str) -> tuple[bool, float]:
    """**有序 offset 覆盖**：替代旧的 order-blind 8-gram 集合命中率。

    按物理页序逐个取非空页文本，归一化后用单调递增的 ``find(t, pos)`` 在 ``md_norm``
    里命中，任一非空页未按序命中（错页 / 互换 / 内容不在 md / 顺序错乱）立即判失败。
    这样既验证「内容都在」也验证「顺序正确」——order-blind 集合判定只能保证前者，无法
    catch page0/page1 互换（codex P1）。

    返回 ``(ok, coverage)``：
    - ``md_norm`` 为空 → ``(False, 0.0)``。
    - 全部非空页按序命中 → ``coverage = matched/len(md_norm)``，``ok = coverage >= 阈值``。
    - 任一非空页 ``find`` 返回 -1 → 立即 ``(False, matched/len(md_norm))``（部分命中率仅作可观测）。
    - ``actual == md``（各页拼接归一化 == md_norm）天然按序全命中 → ``(True, 1.0)``。
    """
    md_norm = _re.sub(r"\s+", "", md)
    if not md_norm:
        return False, 0.0
    total = len(md_norm)
    matched = 0
    pos = 0
    for raw in page_texts_in_order:
        t = _re.sub(r"\s+", "", raw)
        if not t:
            continue
        idx = md_norm.find(t, pos)
        if idx < 0:
            # 顺序不符 / 内容不在 md / 错页 → 立即失败，覆盖率仅作可观测
            return False, round(matched / total, 4)
        matched += len(t)
        pos = idx + len(t)
    cov = matched / total
    return cov >= _COVERAGE_THRESHOLD, round(cov, 4)


def _plain_table_rows(html: str) -> list[list[str]] | None:
    """Compare only simple, explicit cells; unknown HTML is not equivalence.

    This is a comparison view, not a new document parser. The original HTML
    remains untouched in the structural sidecar. Spans, nested markup and
    hidden/style-dependent content must keep the normal fallback.
    """
    if "<!" in html or "<?" in html:
        return None
    try:
        root = _et.fromstring(html)
    except _et.ParseError:
        return None
    if root.tag != "table" or root.attrib:
        return None
    rows: list[list[str]] = []

    def visit(node: Any) -> bool:
        if (node.text or "").strip():
            return False
        for child in node:
            if (child.tail or "").strip():
                return False
            if child.tag in {"thead", "tbody", "tfoot"}:
                if child.attrib or not visit(child):
                    return False
            elif child.tag == "tr" and not child.attrib and not (child.text or "").strip():
                cells = []
                for cell in child:
                    if (cell.tag not in {"th", "td"} or len(cell)
                            or (cell.tail or "").strip()
                            or any(k not in {"rowspan", "colspan"} or v != "1"
                                   for k, v in cell.attrib.items())):
                        return False
                    cells.append((cell.text or "").strip())
                if not cells:
                    return False
                rows.append(cells)
            else:
                return False
        return True

    if not visit(root) or not rows or any(len(row) != len(rows[0]) for row in rows):
        return None
    return rows


def _table_equivalent_markdown(md: str, content_list: Any) -> str | None:
    """Replace only cell-for-cell equal pipe tables in a comparison copy.

    Do not strip arbitrary punctuation, tags, prose or conditions. All tables
    must match in order, including cell boundaries, empty cells and values.
    Unsupported/ambiguous syntax fails closed to the existing full-text path.
    """
    structured = _structured_content(content_list, {}) or {}
    tables = structured.get("tables") or []
    if not tables or "```" in md or "~~~" in md:
        return None
    # The current page-text adapter does not emit table-sidecar captions or
    # footnotes. Do not claim complete equivalence by comparing cells alone.
    if any(table["content"].get("caption") or table["content"].get("footnote") for table in tables):
        return None
    matrices = [_plain_table_rows(table["content"]["html"]) for table in tables]
    if any(matrix is None for matrix in matrices):
        return None

    def cells(line: str) -> list[str]:
        return [cell.strip() for cell in line.strip().removeprefix("|").removesuffix("|").split("|")]

    lines = md.splitlines()
    output: list[str] = []
    index = table_index = 0
    while index < len(lines):
        if (index + 1 < len(lines) and "|" in lines[index]
                and "|" in lines[index + 1]
                and all(_re.fullmatch(r":?-{3,}:?", cell) for cell in cells(lines[index + 1]))):
            rows = [cells(lines[index])]
            if len(cells(lines[index + 1])) != len(rows[0]):
                return None
            index += 2
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                rows.append(cells(lines[index]))
                index += 1
            if table_index >= len(tables) or rows != matrices[table_index]:
                return None
            output.append(tables[table_index]["content"]["text"])
            table_index += 1
        else:
            output.append(lines[index])
            index += 1
    return "\n".join(output) if table_index == len(tables) else None


def _build_layout_details(
    md: str, content_list: Any, page_count: int, ab_enabled: bool = False
) -> tuple[list[list[dict]], dict[str, Any]]:
    """A+B 融合；★内容保真优先★：先做分页健全性 + **有序**覆盖门槛，任一不满足回退纯 A。

    ``ab_enabled`` 为 False（默认，feature flag ``MINERU_SELFHOST_AB_ENABLED`` 关）→ 直接走
    纯 A：当前真机 md/content_list 文本流格式差异导致 A+B 几乎总 fallback，诚实地默认全文归
    page1（页级定位退化为已知限制），待真机 return_content_list 样例校准后再开。

    ``ab_enabled`` 为 True 时 A+B 启用需**同时**满足（按优先级判定，任一触发即 pure-A）：
    1. 无 overflow：原始 ``page_idx`` 最大值 < 物理页数（1-based 末页 idx==page_count 会触发）。
    2. 有序覆盖达标；单页还要求全文相等，不能用页数豁免缺失/替换。
       原始比较失败时，仅允许经逐格核对的简单 Markdown/HTML 表格表示差异，
       且该比较视图必须全文相等（不使用 95% 阈值放过表外缺失）。
    3. 无 leading-empty 偏移：分配后 ``layout[0]`` 非空（1-based 会让第 0 页空；A+B page_idx
       语义未经真机验证，从严：误伤合法空首页→pure-A 内容安全）。

    返回 ``(layout_details, mode_info)``；``mode_info`` 为非破坏性可观测字段，写入 ``data_info``。
    """
    page_count = max(1, page_count)
    if not ab_enabled:
        # feature flag 关：默认纯 A，不做有序覆盖计算、不尝试 content_list 分页
        pages_text = _content_list_pages(content_list)
        mode_info = {
            "pagination_mode": "pure_a",
            "ordered_prefix_coverage": None,
            "content_list_pages": len(pages_text) if pages_text else None,
            "fallback_reason": "ab_disabled",
        }
        return _pure_a_layout(md, page_count), mode_info
    pages_text = _content_list_pages(content_list)
    if pages_text:
        layout: list[list[dict]] = [[] for _ in range(page_count)]
        # 物理页序文本（长度 == page_count，空页为 ""），既供分页也供有序覆盖
        page_texts_in_order: list[str] = ["" for _ in range(page_count)]
        for idx, text in enumerate(pages_text):
            if idx >= page_count:  # page_idx 超界/偏移 → 截断（损失计入有序覆盖，触发回退）
                break
            if text and text.strip():
                layout[idx] = [{"index": 0, "content": text, "type": "text", "page_idx": idx}]
                page_texts_in_order[idx] = text
        coverage_ok, coverage = _ordered_coverage(page_texts_in_order, md)
        actual_text = _re.sub(r"\s+", "", "".join(page_texts_in_order))
        if page_count == 1:
            coverage_ok = coverage_ok and actual_text == _re.sub(r"\s+", "", md)
        table_equivalence_verified = False
        if not coverage_ok:
            comparison = _table_equivalent_markdown(md, content_list)
            table_equivalence_verified = bool(
                comparison is not None and actual_text
                and actual_text == _re.sub(r"\s+", "", comparison)
            )

        # 健全性门槛：overflow（最强信号）→ 有序覆盖 → leading-empty（1-based 偏移兜底）
        raw_max_idx = _raw_max_page_idx(content_list)
        fallback_reason: str | None = None
        if raw_max_idx is not None and raw_max_idx >= page_count:
            fallback_reason = "page_idx_overflow"
        elif not coverage_ok and not table_equivalence_verified:
            fallback_reason = "ordered_coverage_below_threshold"
        elif not layout[0]:
            # 有序覆盖达标但第 0 页空 → 全文都在但整体右移 → 疑似 1-based 偏移
            fallback_reason = "leading_empty_suspected_1based"

        if fallback_reason is None:
            # 保留原始覆盖率；表格表示差异的独立核对不将原始 0% 改写为 100%。
            mode_info = {
                "pagination_mode": "content_list",
                "ordered_prefix_coverage": coverage,
                "table_equivalence_verified": table_equivalence_verified,
                "content_list_pages": len(pages_text),
                "fallback_reason": None,
            }
            return layout, mode_info
        # 分页不健全或覆盖不足 → 回退纯 A（full_text 完整不丢）
        # fallback 时 ordered_prefix_coverage 是「失败前已命中前缀比例」，非语义覆盖率
        mode_info = {
            "pagination_mode": "content_list_fallback",
            "ordered_prefix_coverage": coverage,
            "content_list_pages": len(pages_text),
            "fallback_reason": fallback_reason,
        }
        return _pure_a_layout(md, page_count), mode_info
    # content_list 不可用 → 纯 A（full_text 完整不丢）
    mode_info = {
        "pagination_mode": "pure_a",
        "ordered_prefix_coverage": None,
        "content_list_pages": None,
        "fallback_reason": "content_list_unavailable",
    }
    return _pure_a_layout(md, page_count), mode_info


def _pure_a_layout(md: str, page_count: int) -> list[list[dict]]:
    """降级纯 A：全文归 page1，其余空，长度恒 == page_count。"""
    layout: list[list[dict]] = [[] for _ in range(max(1, page_count))]
    layout[0] = [{"index": 0, "content": md, "type": "text", "page_idx": 0}]
    return layout
