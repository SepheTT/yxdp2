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
    parser = argparse.ArgumentParser(description="Probe MinerU batch upload/extract contract and print redacted JSON.")
    parser.add_argument("--file", type=Path, required=True, help="Local PDF used for the probe.")
    parser.add_argument("--api-base", default=os.getenv("MINERU_API_BASE", "https://mineru.net"))
    parser.add_argument(
        "--token",
        default=os.getenv("MINERU_API_TOKEN", ""),
        help="MinerU API token. Prefer MINERU_API_TOKEN env; CLI args may appear in shell history/process lists.",
    )
    parser.add_argument("--model-version", default=os.getenv("MINERU_MODEL_VERSION", "vlm"))
    parser.add_argument("--language", default=os.getenv("MINERU_LANGUAGE", "ch"))
    parser.add_argument("--page-ranges", default=os.getenv("MINERU_PAGE_RANGES", ""))
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    args = parser.parse_args()

    if not args.token:
        raise SystemExit("MINERU_API_TOKEN or --token is required")
    if not args.file.is_file():
        raise SystemExit(f"file not found: {args.file}")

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
