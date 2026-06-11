#!/usr/bin/env python3
from __future__ import annotations

import argparse
import http.client
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe MinerU upload/extract contract and print redacted JSON.")
    parser.add_argument("--file", type=Path, required=True, help="Local PDF used for the probe.")
    parser.add_argument(
        "--selfhost",
        action="store_true",
        help="Probe a hospital-hosted open-source MinerU /tasks service instead of the cloud batch API.",
    )
    parser.add_argument("--api-base", default="")
    parser.add_argument(
        "--token",
        default="",
        help="MinerU API token. Prefer MINERU_API_TOKEN env; CLI args may appear in shell history/process lists. "
        "Required for cloud (mineru_api) mode; optional for --selfhost.",
    )
    parser.add_argument("--model-version", default=os.getenv("MINERU_MODEL_VERSION", "vlm"))
    parser.add_argument("--language", default=os.getenv("MINERU_LANGUAGE", "ch"))
    parser.add_argument("--page-ranges", default=os.getenv("MINERU_PAGE_RANGES", ""))
    parser.add_argument("--backend", default=os.getenv("MINERU_SELFHOST_BACKEND", "hybrid-auto-engine"))
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    args = parser.parse_args()

    if not args.file.is_file():
        raise SystemExit(f"file not found: {args.file}")

    if args.selfhost:
        return _run_selfhost_probe(args)

    # Cloud (mineru_api) batch contract probe.
    if not args.api_base:
        args.api_base = os.getenv("MINERU_API_BASE", "https://mineru.net")
    if not args.token:
        args.token = os.getenv("MINERU_API_TOKEN", "")
    if not args.token:
        raise SystemExit("MINERU_API_TOKEN or --token is required")

    api_base = args.api_base.rstrip("/")
    data_id = f"probe-{int(time.time() * 1000)}"
    filename = f"{data_id}.pdf"
    payload = {
        "files": [{
            "name": filename,
            "data_id": data_id,
            "is_ocr": True,
        }],
        "model_version": args.model_version,
        "language": args.language,
        "enable_table": True,
        "enable_formula": True,
    }
    if args.page_ranges:
        payload["files"][0]["page_ranges"] = args.page_ranges

    summary: dict[str, Any] = {
        "api_base_host": _url_host(api_base),
        "request": {
            "file_name": filename,
            "data_id": data_id,
            "model_version": args.model_version,
            "is_ocr": True,
            "page_ranges": args.page_ranges or None,
        },
        "steps": [],
    }

    upload_url_resp = _json_request(
        "POST",
        f"{api_base}/api/v4/file-urls/batch",
        token=args.token,
        json_body=payload,
    )
    upload_data = upload_url_resp.get("data") or {}
    batch_id = upload_data.get("batch_id")
    upload_urls = upload_data.get("file_urls") if isinstance(upload_data.get("file_urls"), list) else []
    upload_url = upload_urls[0] if upload_urls else ""
    if isinstance(upload_url, dict):
        upload_url = upload_url.get("url") or upload_url.get("upload_url") or upload_url.get("file_url") or ""
    summary["steps"].append({
        "name": "file-urls/batch",
        "code": upload_url_resp.get("code"),
        "has_batch_id": bool(batch_id),
        "file_urls_count": len(upload_urls),
        "has_first_file_url": bool(upload_url),
        "first_file_url_host": _url_host(str(upload_url)),
    })
    if not batch_id or not upload_url:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 2

    put_status = _put_bytes_no_content_type(str(upload_url), args.file.read_bytes())
    summary["steps"].append({"name": "signed-put", "status": put_status, "content_type_sent": False})
    if put_status >= 400:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 2

    deadline = time.monotonic() + args.timeout
    final_data: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        result_resp = _json_request(
            "GET",
            f"{api_base}/api/v4/extract-results/batch/{batch_id}",
            token=args.token,
        )
        result_data = result_resp.get("data") if isinstance(result_resp.get("data"), dict) else {}
        item = _find_result_item(result_data, data_id=data_id, filename=filename)
        state = (item or result_data).get("state") or (item or result_data).get("status")
        summary["steps"].append({
            "name": "extract-results/batch",
            "code": result_resp.get("code"),
            "state": state,
            "has_matching_data_id": bool(item),
            "result_keys": sorted(item.keys()) if isinstance(item, dict) else sorted(result_data.keys()),
        })
        if isinstance(item, dict) and str(state).lower() == "done":
            final_data = item
            break
        if str(state).lower() in {"failed", "fail", "error", "canceled", "cancelled"}:
            break
        time.sleep(args.poll_interval)

    if final_data:
        zip_url = str(final_data.get("full_zip_url") or final_data.get("zip_url") or "")
        summary["final"] = {
            "state": final_data.get("state") or final_data.get("status"),
            "has_full_zip_url": bool(zip_url),
            "full_zip_url_host": _url_host(zip_url),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    summary["final"] = {"state": "timeout_or_failed", "batch_id_present": bool(batch_id)}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 2


def _run_selfhost_probe(args: argparse.Namespace) -> int:
    """Probe a hospital-hosted MinerU /tasks service end-to-end and print redacted JSON diagnostics.

    Token is OPTIONAL here: if provided (CLI or MINERU_SELFHOST_TOKEN) it is sent as a
    Bearer header; otherwise no Authorization header is sent.
    """
    if not args.api_base:
        args.api_base = os.getenv("MINERU_SELFHOST_API_BASE", "")
    if not args.api_base:
        raise SystemExit("--api-base or MINERU_SELFHOST_API_BASE is required for --selfhost")
    if not args.token:
        args.token = os.getenv("MINERU_SELFHOST_TOKEN", "")

    api_base = args.api_base.rstrip("/")
    token = args.token  # optional
    summary: dict[str, Any] = {
        "mode": "selfhost",
        "api_base_host": _url_host(api_base),
        "request": {
            "file_name": args.file.name,
            "backend": args.backend,
            "language": args.language,
            "authorization_sent": bool(token),
            "return_content_list": True,
        },
        "timings": {},
        "steps": [],
    }

    # 1) POST /tasks (multipart, return_content_list=true)
    t0 = time.monotonic()
    submit_body = _multipart_post_tasks(
        f"{api_base}/tasks",
        token=token,
        file_path=args.file,
        backend=args.backend,
        language=args.language,
    )
    summary["timings"]["submit_seconds"] = round(time.monotonic() - t0, 3)
    task_id = str(submit_body.get("task_id") or "")
    summary["steps"].append({
        "name": "POST /tasks",
        "has_task_id": bool(task_id),
        "status": submit_body.get("status"),
    })
    if not task_id:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 2

    # 2) Poll GET /tasks/{id} to terminal state
    t1 = time.monotonic()
    deadline = time.monotonic() + args.timeout
    final_state = ""
    while time.monotonic() < deadline:
        status_body = _selfhost_get(f"{api_base}/tasks/{task_id}", token=token)
        final_state = str(status_body.get("status") or "").strip().lower()
        if final_state in {"completed", "done", "success"}:
            break
        if final_state in {"failed", "fail", "error", "canceled", "cancelled"}:
            break
        time.sleep(args.poll_interval)
    summary["timings"]["poll_seconds"] = round(time.monotonic() - t1, 3)
    summary["steps"].append({"name": "GET /tasks/{id}", "final_status": final_state or "timeout"})
    if final_state not in {"completed", "done", "success"}:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 2

    # 3) GET /tasks/{id}/result
    t2 = time.monotonic()
    result_body = _selfhost_get(f"{api_base}/tasks/{task_id}/result", token=token)
    summary["timings"]["result_seconds"] = round(time.monotonic() - t2, 3)
    results = result_body.get("results") if isinstance(result_body.get("results"), dict) else {}
    diagnostics: list[dict[str, Any]] = []
    for name, entry in results.items():
        if not isinstance(entry, dict):
            continue
        md = entry.get("md_content")
        content_list = entry.get("content_list")
        page_indices = _content_list_page_indices(content_list)
        diagnostics.append({
            "name": name,
            "entry_keys": sorted(entry.keys()),
            "md_content_len": len(md) if isinstance(md, str) else None,
            "has_content_list": content_list is not None,
            "content_list_type": type(content_list).__name__ if content_list is not None else None,
            "content_list_len": len(content_list) if isinstance(content_list, list) else None,
            "page_idx_min": min(page_indices) if page_indices else None,
            "page_idx_max": max(page_indices) if page_indices else None,
        })
    summary["steps"].append({
        "name": "GET /tasks/{id}/result",
        "backend": result_body.get("backend"),
        "version": result_body.get("version"),
        "result_names": sorted(results.keys()),
    })
    summary["final"] = {"state": final_state, "results": diagnostics}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _selfhost_headers(token: str) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _selfhost_get(url: str, *, token: str) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=_selfhost_headers(token), method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, dict) else {}


def _multipart_post_tasks(
    url: str, *, token: str, file_path: Path, backend: str, language: str
) -> dict[str, Any]:
    boundary = f"----mineruprobe{int(time.time() * 1000)}"
    fields = {
        "backend": backend,
        "lang_list": language,
        "parse_method": "auto",
        "start_page_id": "0",
        "return_md": "true",
        "return_content_list": "true",
        "table_enable": "true",
        "formula_enable": "true",
        "response_format_zip": "false",
    }
    body = bytearray()
    for key, value in fields.items():
        body += f"--{boundary}\r\n".encode("utf-8")
        body += f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8")
        body += f"{value}\r\n".encode("utf-8")
    body += f"--{boundary}\r\n".encode("utf-8")
    body += (
        f'Content-Disposition: form-data; name="files"; filename="{file_path.name}"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode("utf-8")
    body += file_path.read_bytes()
    body += f"\r\n--{boundary}--\r\n".encode("utf-8")

    headers = _selfhost_headers(token)
    headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    req = urllib.request.Request(url, data=bytes(body), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, dict) else {}


def _content_list_page_indices(content_list: Any) -> list[int]:
    """递归扫描 page_idx/page_index/page_no（支持 dict / v2 嵌套 pages/items 结构）。"""
    if isinstance(content_list, str):
        try:
            content_list = json.loads(content_list)
        except (ValueError, TypeError):
            return []
    indices: list[int] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("page_idx", "page_index", "page_no"):
                value = node.get(key)
                if isinstance(value, bool):
                    continue
                if isinstance(value, int):
                    indices.append(value)
                elif isinstance(value, str) and value.strip().lstrip("-").isdigit():
                    indices.append(int(value.strip()))
            for child in node.values():
                _walk(child)
        elif isinstance(node, list):
            for child in node:
                _walk(child)

    _walk(content_list)
    return indices


def _json_request(method: str, url: str, *, token: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = None
    headers = {"Authorization": f"Bearer {token}", "Accept": "*/*"}
    if json_body is not None:
        body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _put_bytes_no_content_type(url: str, data: bytes) -> int:
    parts = urllib.parse.urlsplit(url)
    conn_cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    path = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))
    conn = conn_cls(parts.netloc, timeout=60)
    try:
        conn.request("PUT", path, body=data, headers={"Content-Length": str(len(data))})
        response = conn.getresponse()
        response.read()
        return int(response.status)
    finally:
        conn.close()


def _find_result_item(body: dict[str, Any], *, data_id: str, filename: str) -> dict[str, Any] | None:
    for key in ("extract_result", "extract_results", "results", "files"):
        value = body.get(key)
        if not isinstance(value, list):
            continue
        fallback = None
        for item in value:
            if not isinstance(item, dict):
                continue
            if item.get("data_id") == data_id:
                return item
            if item.get("file_name") == filename or item.get("filename") == filename or item.get("name") == filename:
                fallback = item
        if fallback:
            return fallback
    return None


def _url_host(url: str) -> str:
    if not url:
        return ""
    parts = urllib.parse.urlsplit(url)
    return parts.netloc


if __name__ == "__main__":
    raise SystemExit(main())
