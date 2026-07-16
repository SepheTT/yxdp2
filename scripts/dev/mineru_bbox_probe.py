#!/usr/bin/env python3
"""MinerU 云端 bbox 可得性探针（一次性、只读、结构化输出）。

目的：在动手建 Table IR 之前，用真实 PDF 打一次 MinerU 云端，确认返回的
content_list（以及 zip 里更丰富的 middle.json/model.json 等）**到底带不带 bbox /
表格 HTML / cell 结构**。这决定文档蒸馏 Table IR 计划是否可行：

- 若带 bbox + table_html：Table IR 可行，ocr-adapter 只需在归一化层"别丢"。
- 若不带 bbox：计划里"cell 必须有 page/bbox，否则 needs_human_review"会让
  每个 cell 都 needs_human_review → 覆盖门永远阻断发布（死锁）。必须先知道。

本脚本**独立**运行：只依赖 httpx + 标准库，精确复刻
`ocr-adapter/app/backends/mineru_api.py` 的批量调用契约，但抓原始 zip 内容而非
adapter 归一化后的压平文本。**不导入、不修改任何生产代码。**

隐私/合规：
- 会把 --pdf 指定的 PDF 发往外网 MinerU（默认 https://mineru.net）。需用户已授权。
- 报告**只含结构信息**：成员文件名、item 类型/计数、bbox 是否存在及计数、表号
  token（如 "表1"）、字段名清单、文本字段的长度。**不输出原文正文、不输出完整
  表格文本、不输出向量、不写本地隐私绝对路径进 repo。**
- 默认不落原始 zip；如需人工核对可加 --dump-raw，产物写入 scratchpad（gitignored）。

用法（在 backend venv 或任何有 httpx 的环境；token 从 ocr-adapter 环境取）：

    export MINERU_API_TOKEN=<你的 mineru.net token>
    # 可选覆盖：MINERU_API_BASE / MINERU_MODEL_VERSION(pipeline|vlm) / MINERU_LANGUAGE
    python scripts/dev/mineru_bbox_probe.py \
        --pdf /Users/ryan/.yxdp2/storage/uploads/d2493fdb-ab37-4ab7-a21c-92473fefdd47.pdf \
        --out /private/tmp/claude-501/.../scratchpad/mineru_probe_report.json

若 ocr-adapter 跑在 docker 里、token 在容器内，也可在容器内运行本脚本
（把脚本和 PDF 拷进容器，或用 `docker compose exec`）。
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import re
import secrets
import sys
import zipfile
from pathlib import PurePosixPath
from typing import Any

try:
    import httpx
except ImportError:  # pragma: no cover
    sys.exit("需要 httpx：请在 backend/.venv 或 ocr-adapter 环境中运行，或 pip install httpx")


# ── 环境配置（默认值对齐 ocr-adapter/app/config.py）──
API_BASE = os.getenv("MINERU_API_BASE", "https://mineru.net").strip().rstrip("/") or "https://mineru.net"
API_TOKEN = os.getenv("MINERU_API_TOKEN", "").strip()
MODEL_VERSION = os.getenv("MINERU_MODEL_VERSION", "vlm").strip() or "vlm"
LANGUAGE = os.getenv("MINERU_LANGUAGE", "ch").strip() or "ch"
IS_OCR = os.getenv("MINERU_IS_OCR", "true").strip().lower() in {"1", "true", "yes", "on"}
ENABLE_TABLE = os.getenv("MINERU_ENABLE_TABLE", "true").strip().lower() in {"1", "true", "yes", "on"}
ENABLE_FORMULA = os.getenv("MINERU_ENABLE_FORMULA", "true").strip().lower() in {"1", "true", "yes", "on"}

APPLY_TIMEOUT = float(os.getenv("MINERU_APPLY_TIMEOUT_SECONDS", "30"))
UPLOAD_TIMEOUT = float(os.getenv("MINERU_UPLOAD_TIMEOUT_SECONDS", "60"))
POLL_TIMEOUT = float(os.getenv("MINERU_POLL_TIMEOUT_SECONDS", "300"))
POLL_INTERVAL = float(os.getenv("MINERU_POLL_INTERVAL_SECONDS", "3"))
DOWNLOAD_TIMEOUT = float(os.getenv("MINERU_DOWNLOAD_TIMEOUT_SECONDS", "60"))
ZIP_MAX_MB = int(os.getenv("MINERU_ZIP_MAX_UNCOMPRESSED_MB", "200"))

FAILED_STATES = {"failed", "fail", "error", "err"}
TABLE_NO_RE = re.compile(r"表\s*\d+|table\s*\d+", re.IGNORECASE)
HTML_TR_RE = re.compile(r"<\s*tr(?:\s|>|/)", re.IGNORECASE)
HTML_TD_RE = re.compile(r"<\s*td(?:\s|>|/)", re.IGNORECASE)
HTML_TH_RE = re.compile(r"<\s*th(?:\s|>|/)", re.IGNORECASE)


def _auth(content_type: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {API_TOKEN}"}
    if content_type:
        h["Content-Type"] = content_type
    return h


def _unwrap(payload: dict[str, Any], label: str) -> dict[str, Any]:
    code = payload.get("code")
    if code not in (None, 0, "0"):
        raise RuntimeError(f"{label} 失败 code={code} msg={payload.get('msg') or payload.get('message')}")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise RuntimeError(f"{label} data 不是对象")
    return data


def _first_str(item: Any, *keys: str) -> str:
    if isinstance(item, dict):
        for k in keys:
            v = item.get(k)
            if isinstance(v, str) and v:
                return v
    return ""


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, str) and value:
        return [value]
    if isinstance(value, list):
        return [str(v) for v in value if isinstance(v, (str, int, float)) and str(v)]
    return []


def _nested_content_strings(value: Any) -> list[str]:
    if isinstance(value, str) and value:
        return [value]
    if isinstance(value, list):
        return [
            text
            for item in value
            for text in _nested_content_strings(item)
        ]
    if isinstance(value, dict):
        return [
            text
            for key in ("content", "text", "value")
            if key in value
            for text in _nested_content_strings(value[key])
        ]
    return []


def _table_content(item: dict[str, Any]) -> dict[str, Any]:
    content = item.get("content")
    return content if isinstance(content, dict) else {}


def _table_html(item: dict[str, Any]) -> str:
    content = _table_content(item)
    return (
        _first_str(content, "html", "table_html", "table_body")
        or _first_str(item, "table_body", "table_html", "html")
    )


def _table_captions(item: dict[str, Any]) -> list[str]:
    content = _table_content(item)
    values: list[str] = []
    for source in (content, item):
        for key in ("table_caption", "caption"):
            raw = source.get(key)
            values.extend(_as_str_list(raw))
            values.extend(_nested_content_strings(raw))
    return list(dict.fromkeys(values))


def _html_tag_counts(html: str) -> dict[str, int]:
    return {
        "tr": len(HTML_TR_RE.findall(html)),
        "td": len(HTML_TD_RE.findall(html)),
        "th": len(HTML_TH_RE.findall(html)),
    }


async def _create_batch(client: httpx.AsyncClient, *, filename: str, data_id: str) -> tuple[str, str]:
    url = f"{API_BASE}/api/v4/file-urls/batch"
    payload = {
        "files": [{"name": filename, "data_id": data_id, "is_ocr": IS_OCR}],
        "model_version": MODEL_VERSION,
        "language": LANGUAGE,
        "enable_table": ENABLE_TABLE,
        "enable_formula": ENABLE_FORMULA,
    }
    r = await client.post(url, json=payload, headers=_auth("application/json"), timeout=APPLY_TIMEOUT)
    r.raise_for_status()
    body = _unwrap(r.json(), "file-urls/batch")
    batch_id = str(body.get("batch_id") or "")
    file_urls = body.get("file_urls")
    if not batch_id or not isinstance(file_urls, list) or not file_urls:
        raise RuntimeError("响应缺 batch_id 或 file_urls")
    first = file_urls[0]
    upload_url = first if isinstance(first, str) else _first_str(first, "url", "upload_url", "file_url", "signed_url")
    if not upload_url:
        raise RuntimeError("响应缺签名上传 URL")
    return batch_id, upload_url


async def _upload(client: httpx.AsyncClient, *, upload_url: str, pdf: bytes) -> None:
    r = await client.put(upload_url, content=pdf, timeout=UPLOAD_TIMEOUT)
    if r.status_code >= 400:
        raise RuntimeError(f"签名上传返回 HTTP {r.status_code}")


def _find_item(body: dict[str, Any], *, data_id: str, filename: str) -> dict[str, Any] | None:
    cands: list[Any] = []
    for k in ("extract_result", "extract_results", "results", "files"):
        v = body.get(k)
        if isinstance(v, list):
            cands.extend(v)
    if not cands and isinstance(body.get("data_id"), str):
        cands.append(body)
    fallback = None
    for it in cands:
        if not isinstance(it, dict):
            continue
        if it.get("data_id") == data_id:
            return it
        if filename in (it.get("file_name"), it.get("filename"), it.get("name")):
            fallback = it
    return fallback


def _zip_url(item: dict[str, Any]) -> str:
    return _first_str(item, "full_zip_url", "zip_url", "download_url", "full_zip")


async def _poll(client: httpx.AsyncClient, *, batch_id: str, data_id: str, filename: str) -> dict[str, Any]:
    url = f"{API_BASE}/api/v4/extract-results/batch/{batch_id}"
    loop = asyncio.get_event_loop()
    deadline = loop.time() + POLL_TIMEOUT
    last = ""
    while loop.time() < deadline:
        r = await client.get(url, headers=_auth(), timeout=min(15.0, POLL_TIMEOUT))
        r.raise_for_status()
        body = _unwrap(r.json(), "extract-results")
        item = _find_item(body, data_id=data_id, filename=filename)
        if item is not None:
            state = str(item.get("state") or item.get("status") or "").strip().lower()
            last = state or last
            if _zip_url(item):
                return item
            if state in FAILED_STATES:
                msg = _first_str(item, "err_msg", "error_msg", "message") or state
                raise RuntimeError(f"MinerU 任务失败: {msg[:200]}")
        else:
            last = str(body.get("state") or body.get("status") or "result_missing")
        print(f"  ...轮询中 state={last}", file=sys.stderr)
        await asyncio.sleep(POLL_INTERVAL)
    raise RuntimeError(f"轮询超时 last_state={last or 'unknown'}")


async def _download(client: httpx.AsyncClient, *, zip_url: str) -> bytes:
    chunks: list[bytes] = []
    async with client.stream("GET", zip_url, timeout=DOWNLOAD_TIMEOUT) as r:
        if r.status_code >= 400:
            raise RuntimeError(f"zip 下载返回 HTTP {r.status_code}")
        async for c in r.aiter_bytes():
            if c:
                chunks.append(c)
    if not chunks:
        raise RuntimeError("zip 下载为空")
    return b"".join(chunks)


def _read_members(zip_bytes: bytes) -> dict[str, bytes]:
    cap = ZIP_MAX_MB * 1024 * 1024
    archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    members: dict[str, bytes] = {}
    total = 0
    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = str(PurePosixPath(info.filename.replace("\\", "/")))
            with archive.open(info, "r") as f:
                data = f.read()
            total += len(data)
            if total > cap:
                raise RuntimeError("zip 解压超限")
            members[name] = data
    return members


def _count_bbox(obj: Any) -> tuple[int, list[Any]]:
    """递归数 bbox/poly 键出现次数，采一个坐标样例（坐标是数字，非版权文本）。"""
    count = 0
    sample: list[Any] = []
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k in ("bbox", "poly", "layout_bbox") and isinstance(v, (list, tuple)):
                    count += 1
                    if not sample:
                        sample = list(v)[:8]
                else:
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return count, sample


def _inspect_content_list(content_list: Any) -> dict[str, Any]:
    items = content_list if isinstance(content_list, list) else (
        content_list.get("pages") or content_list.get("content") or content_list.get("items") or []
        if isinstance(content_list, dict) else []
    )
    # v2 可能是 pages -> 每页有 items；尽量拍平到 item 级
    flat: list[dict[str, Any]] = []

    def _collect(x: Any) -> None:
        if isinstance(x, dict):
            if "type" in x:
                flat.append(x)
            for v in x.values():
                if isinstance(v, (list, dict)):
                    _collect(v)
        elif isinstance(x, list):
            for e in x:
                _collect(e)

    _collect(items if items else content_list)

    type_counts: dict[str, int] = {}
    keys_by_type: dict[str, set[str]] = {}
    table_items = 0
    tables_with_html = 0
    tables_with_nested_content = 0
    tables_with_image_source = 0
    tables_with_bbox = 0
    table_tokens: set[str] = set()
    items_with_bbox = 0
    table_content_keys: set[str] = set()
    table_html_char_total = 0
    table_html_tag_totals = {"tr": 0, "td": 0, "th": 0}

    for it in flat:
        t = str(it.get("type") or "unknown")
        type_counts[t] = type_counts.get(t, 0) + 1
        keys_by_type.setdefault(t, set()).update(it.keys())
        if any(k in it for k in ("bbox", "poly", "layout_bbox")):
            items_with_bbox += 1
        content = _table_content(it)
        html = _table_html(it)
        is_table_like = t in ("table",) or bool(html) or "table_body" in it or "table_html" in it
        if is_table_like:
            table_items += 1
            if content:
                tables_with_nested_content += 1
                table_content_keys.update(content.keys())
            if html:
                tables_with_html += 1
                table_html_char_total += len(html)
                counts = _html_tag_counts(html)
                for key, value in counts.items():
                    table_html_tag_totals[key] += value
            if _first_str(content, "image_source"):
                tables_with_image_source += 1
            if any(k in it for k in ("bbox", "poly", "layout_bbox")):
                tables_with_bbox += 1
            for cap in _table_captions(it):
                for m in TABLE_NO_RE.findall(cap):
                    table_tokens.add(m.replace(" ", ""))

    return {
        "item_count": len(flat),
        "type_counts": type_counts,
        "keys_by_type": {k: sorted(v) for k, v in keys_by_type.items()},
        "items_with_bbox": items_with_bbox,
        "table_items": table_items,
        "tables_with_html": tables_with_html,
        "tables_with_nested_content": tables_with_nested_content,
        "tables_with_image_source": tables_with_image_source,
        "tables_with_bbox": tables_with_bbox,
        "table_content_keys": sorted(table_content_keys),
        "table_html_char_total": table_html_char_total,
        "table_html_tag_totals": table_html_tag_totals,
        "table_number_tokens_detected": sorted(table_tokens),
    }


async def run(pdf_path: str, out_path: str, dump_raw: str | None) -> dict[str, Any]:
    if not API_TOKEN:
        raise SystemExit("缺 MINERU_API_TOKEN 环境变量")
    with open(pdf_path, "rb") as f:
        pdf = f.read()
    filename = "probe.pdf"
    data_id = f"bbox-probe-{secrets.token_hex(4)}"

    print(f"[1/5] 提交批次 → {API_BASE} (model={MODEL_VERSION}, enable_table={ENABLE_TABLE})", file=sys.stderr)
    async with httpx.AsyncClient(follow_redirects=True) as client:
        batch_id, upload_url = await _create_batch(client, filename=filename, data_id=data_id)
        print(f"      batch_id={batch_id}", file=sys.stderr)
        print("[2/5] 上传 PDF", file=sys.stderr)
        await _upload(client, upload_url=upload_url, pdf=pdf)
        print("[3/5] 轮询结果", file=sys.stderr)
        item = await _poll(client, batch_id=batch_id, data_id=data_id, filename=filename)
        print("[4/5] 下载 zip", file=sys.stderr)
        zip_bytes = await _download(client, zip_url=_zip_url(item))

    print("[5/5] 解析 zip 结构（不落原文）", file=sys.stderr)
    members = _read_members(zip_bytes)

    # 逐成员：文件名 + 大小 + 若是 JSON 则数 bbox
    member_report = []
    content_list_candidates: list[tuple[str, Any]] = []
    for name in sorted(members):
        entry: dict[str, Any] = {"name": name, "bytes": len(members[name])}
        low = name.lower()
        if low.endswith(".json"):
            try:
                obj = json.loads(members[name].decode("utf-8", errors="replace"))
                bbox_n, bbox_sample = _count_bbox(obj)
                entry["bbox_key_count"] = bbox_n
                entry["bbox_sample"] = bbox_sample
                if low.endswith("content_list.json") or low.endswith("content_list_v2.json"):
                    content_list_candidates.append((name, obj))
            except Exception as exc:  # noqa: BLE001
                entry["json_error"] = str(exc)[:120]
        member_report.append(entry)

    selected_content_list: tuple[str, Any] | None = None
    for cand in content_list_candidates:
        if cand[0].lower().endswith("content_list_v2.json"):
            selected_content_list = cand
            break
    if selected_content_list is None and content_list_candidates:
        selected_content_list = content_list_candidates[0]
    content_list_name = selected_content_list[0] if selected_content_list else None
    content_list_obj = selected_content_list[1] if selected_content_list else None

    report: dict[str, Any] = {
        "probe": "mineru_bbox_probe",
        "api_base": API_BASE,
        "model_version": MODEL_VERSION,
        "language": LANGUAGE,
        "enable_table": ENABLE_TABLE,
        "enable_formula": ENABLE_FORMULA,
        "zip_member_count": len(members),
        "zip_members": member_report,
        "content_list_candidates": [name for name, _ in content_list_candidates],
        "content_list_member": content_list_name,
        "content_list_inspection": _inspect_content_list(content_list_obj) if content_list_obj is not None else None,
    }

    # 关键结论（给人看的一句话判定）
    cli = report["content_list_inspection"]
    verdict = {
        "bbox_present_anywhere": any(m.get("bbox_key_count", 0) > 0 for m in member_report),
        "content_list_tables_have_html": bool(cli and cli["tables_with_html"] > 0),
        "content_list_tables_have_nested_content": bool(cli and cli["tables_with_nested_content"] > 0),
        "content_list_tables_have_bbox": bool(cli and cli["tables_with_bbox"] > 0),
        "content_list_items_have_bbox": bool(cli and cli["items_with_bbox"] > 0),
        "content_list_table_html_tag_totals": cli["table_html_tag_totals"] if cli else {},
        "content_list_tables_with_image_source": int(cli["tables_with_image_source"] if cli else 0),
        "table_numbers_detected": cli["table_number_tokens_detected"] if cli else [],
    }
    if verdict["content_list_tables_have_bbox"] or verdict["bbox_present_anywhere"]:
        verdict["feasibility"] = "OK: bbox 可得，Table IR 可行（adapter 只需别丢结构）"
    elif verdict["content_list_tables_have_html"]:
        verdict["feasibility"] = "PARTIAL: 有 table_html 但无 bbox → cell 只能靠 text locator，'必须有 bbox' 规则需放宽为可选，否则死锁"
    else:
        verdict["feasibility"] = "BLOCKED: 既无 bbox 也无 table_html → 云端此配置拿不到表结构，需换 model_version 或 selfhost，Table IR 前提不成立"
    report["verdict"] = verdict

    if dump_raw:
        with open(dump_raw, "wb") as f:
            f.write(zip_bytes)
        report["raw_zip_dumped_to"] = dump_raw + "（含版权原文，仅本地，勿提交）"

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n===== 判定 =====", file=sys.stderr)
    for k, v in verdict.items():
        print(f"  {k}: {v}", file=sys.stderr)
    print(f"\n结构报告已写入: {out_path}", file=sys.stderr)
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description="MinerU 云端 bbox 可得性探针（结构化只读）")
    ap.add_argument("--pdf", required=True, help="真实 PDF 路径")
    ap.add_argument("--out", default="/tmp/mineru_bbox_probe_report.json", help="结构报告输出路径（只含结构，无原文）")
    ap.add_argument("--dump-raw", default=None, help="可选：把原始 zip 落盘供人工核对（含版权原文，勿提交）")
    args = ap.parse_args()
    asyncio.run(run(args.pdf, args.out, args.dump_raw))


if __name__ == "__main__":
    main()
