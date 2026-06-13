#!/usr/bin/env python3
"""Run a single external API smoke call and write a receipt.

This proves the caller-facing facade path is reachable. It is intentionally
small: one submit, optional sandbox-to-production fallback when sandbox mode is
not allowed, then polling until a terminal state or timeout.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib import error, request

REPORT_SCHEMA_VERSION = "external-api-smoke-receipt/v1"
TERMINAL_STATUSES = {"succeeded", "success", "failed", "cancelled", "canceled"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _unique_smoke_id(profile: str, external_skill_id: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"external-smoke:{profile}:{external_skill_id}:{ts}:{uuid.uuid4().hex[:10]}"


def _external_api_url(base_url: str, path: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/api/v1"):
        return f"{base}{path}"
    return f"{base}/api/v1{path}"


def _load_json_arg(raw: str, *, default: dict[str, Any]) -> dict[str, Any]:
    if not raw:
        return default
    path = Path(raw)
    if path.is_file():
        value = json.loads(path.read_text(encoding="utf-8"))
    else:
        value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("input JSON must be an object")
    return value


def _read_token(args: argparse.Namespace) -> str:
    if args.token:
        return args.token.strip()
    if args.token_file:
        return Path(args.token_file).read_text(encoding="utf-8").strip()
    return (os.environ.get("EXTERNAL_API_TOKEN") or "").strip()


def _http_json(
    method: str,
    url: str,
    *,
    token: str,
    body: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    timeout: int = 30,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    data = None
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    req = request.Request(url, data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw.strip() else {}
            return resp.status, parsed if isinstance(parsed, dict) else {"value": parsed}, dict(resp.headers)
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw[:1000]}
        if not isinstance(parsed, dict):
            parsed = {"value": parsed}
        return exc.code, parsed, dict(exc.headers)
    except (error.URLError, TimeoutError, OSError) as exc:
        return 0, {"error": "CONNECTION_FAILED", "message": str(exc)[:500]}, {}


def _http_multipart(
    url: str,
    *,
    token: str,
    request_body: dict[str, Any],
    file_path: Path,
    idempotency_key: str,
    timeout: int,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    boundary = f"----external-smoke-{uuid.uuid4().hex}"
    content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    file_bytes = file_path.read_bytes()
    parts: list[bytes] = []
    parts.append(
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="request"\r\n'
            "Content-Type: application/json; charset=utf-8\r\n\r\n"
            f"{json.dumps(request_body, ensure_ascii=False)}\r\n"
        ).encode("utf-8")
    )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="smoke_file"; filename="{file_path.name}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    data = b"".join(parts)
    req = request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Idempotency-Key": idempotency_key,
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw.strip() else {}
            return resp.status, parsed if isinstance(parsed, dict) else {"value": parsed}, dict(resp.headers)
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw[:1000]}
        if not isinstance(parsed, dict):
            parsed = {"value": parsed}
        return exc.code, parsed, dict(exc.headers)
    except (error.URLError, TimeoutError, OSError) as exc:
        return 0, {"error": "CONNECTION_FAILED", "message": str(exc)[:500]}, {}


def _write_report(report: dict[str, Any], output: Path | None, report_dir: Path | None) -> Path | None:
    if output is None and report_dir is not None:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        output = report_dir / f"offline-external-api-smoke-receipt-{ts}.json"
    if output is None:
        return None
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def _error_message(payload: dict[str, Any]) -> str:
    detail = payload.get("detail")
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("error") or detail)
    if isinstance(detail, str):
        return detail
    return str(payload.get("message") or payload.get("error") or payload)[:500]


def run_smoke(args: argparse.Namespace) -> dict[str, Any]:
    token = _read_token(args)
    external_skill_id = args.external_skill_id.strip()
    profile = args.profile.strip() or "hospital-core-qc"
    client_reference_id = args.client_reference_id or _unique_smoke_id(profile, external_skill_id)
    idempotency_key = args.idempotency_key or client_reference_id
    input_payload = _load_json_arg(args.input_json, default={"smoke": True})
    base_url = args.base_url.rstrip("/")
    warnings: list[str] = []
    blockers: list[str] = []
    next_actions: list[str] = []

    base_report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "created_at": _now_iso(),
        "environment": args.environment,
        "base_url": base_url,
        "external_skill_id": external_skill_id,
        "profile_id": profile,
        "client_reference_id": client_reference_id,
        "idempotency_key_prefix": idempotency_key[:32],
        "mode_requested": "sandbox",
        "mode_used": None,
        "idempotent_replay": False,
        "idempotency_mismatch": False,
        "external_run_id": None,
        "submit_status_code": None,
        "cancel_attempted": False,
        "cancel_status_code": None,
        "terminal_status": None,
        "last_observed_status": None,
        "poll_count": 0,
        "ok": False,
        "warnings": warnings,
        "blockers": blockers,
        "next_actions": next_actions,
    }
    if not external_skill_id:
        blockers.append("--external-skill-id is required")
        return base_report
    if args.dry_run:
        warnings.append("dry-run only; no external API request was sent")
        base_report["terminal_status"] = "dry_run"
        return base_report
    if not token:
        blockers.append("EXTERNAL_API_TOKEN is not configured")
        next_actions.append("提供调用方 external API token 后重跑 smoke")
        return base_report

    submit_url = _external_api_url(base_url, "/external/skill-runs")
    request_body = {
        "external_skill_id": external_skill_id,
        "input": input_payload,
        "options": {"mode": "sandbox", "client_reference_id": client_reference_id},
    }
    file_path = Path(args.file) if args.file else None
    if file_path and not file_path.is_file():
        blockers.append(f"smoke file not found: {file_path}")
        return base_report

    def submit_once(mode: str, key: str) -> tuple[int, dict[str, Any], dict[str, str]]:
        request_body["options"]["mode"] = mode
        if file_path:
            return _http_multipart(
                submit_url,
                token=token,
                request_body=request_body,
                file_path=file_path,
                idempotency_key=key,
                timeout=args.request_timeout,
            )
        return _http_json(
            "POST",
            submit_url,
            token=token,
            body=request_body,
            idempotency_key=key,
            timeout=args.request_timeout,
        )

    status_code, payload, headers = submit_once("sandbox", idempotency_key)
    mode_used = "sandbox"
    if status_code == 403 and "MODE_NOT_ALLOWED" in json.dumps(payload, ensure_ascii=False):
        warnings.append("sandbox mode is not allowed for this token; retried smoke in production mode")
        idempotency_key = _unique_smoke_id(profile, external_skill_id)
        status_code, payload, headers = submit_once("production", idempotency_key)
        mode_used = "production"

    base_report["submit_status_code"] = status_code
    base_report["mode_used"] = mode_used
    base_report["idempotent_replay"] = bool(payload.get("idempotent_replay"))
    base_report["idempotency_mismatch"] = bool(payload.get("_idempotency_mismatch")) or str(
        headers.get("X-Idempotency-Mismatch") or ""
    ).lower() == "true"
    if payload.get("idempotent_replay"):
        blockers.append("submit returned idempotent_replay=true; fixed/reused smoke idempotency key is invalid")
        next_actions.append("重新生成唯一 Idempotency-Key 后重跑 smoke；不要跨执行复用固定 key")
        base_report["terminal_status"] = "invalid_replay"
        return base_report
    if status_code < 200 or status_code >= 300:
        blockers.append(f"submit failed ({status_code}): {_error_message(payload)}")
        next_actions.append("检查 external exposure、token scope、文件策略和 backend 日志后重跑 smoke")
        return base_report

    run_id = str(payload.get("external_run_id") or "")
    base_report["external_run_id"] = run_id or None
    if not run_id:
        blockers.append("submit response did not include external_run_id")
        return base_report

    deadline = time.time() + args.timeout
    last_payload: dict[str, Any] = payload
    poll_count = 0
    while time.time() < deadline:
        poll_count += 1
        code, current, _ = _http_json(
            "GET",
            _external_api_url(base_url, f"/external/skill-runs/{run_id}"),
            token=token,
            timeout=args.request_timeout,
        )
        if code < 200 or code >= 300:
            blockers.append(f"poll failed ({code}): {_error_message(current)}")
            next_actions.append("检查 external run 查询权限与 backend 日志")
            break
        last_payload = current
        status = str(current.get("status") or "").lower()
        base_report["last_observed_status"] = status or None
        if status in TERMINAL_STATUSES:
            base_report["terminal_status"] = status
            break
        time.sleep(args.poll_interval)
    else:
        base_report["terminal_status"] = "timeout"
        blockers.append(f"smoke did not reach terminal status within {args.timeout}s")
        next_actions.append("稍后查询 external_run_id，确认 worker 是否正常消费 external 队列")
        base_report["cancel_attempted"] = True
        cancel_code, cancel_payload, _ = _http_json(
            "POST",
            _external_api_url(base_url, f"/external/skill-runs/{run_id}/cancel"),
            token=token,
            timeout=args.request_timeout,
        )
        base_report["cancel_status_code"] = cancel_code
        if 200 <= cancel_code < 300:
            warnings.append("timeout 后已 best-effort 调用 cancel 端点")
        else:
            warnings.append(f"timeout 后 cancel 失败 ({cancel_code}): {_error_message(cancel_payload)}")

    base_report["poll_count"] = poll_count
    if base_report["terminal_status"] in {"succeeded", "success"}:
        base_report["ok"] = True
    elif not blockers:
        blockers.append(f"smoke terminal_status={base_report['terminal_status']}")
        next_actions.append("查看 external run error 字段和 worker 日志")
    return base_report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one external API smoke call")
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://127.0.0.1"))
    parser.add_argument("--external-skill-id", default="")
    parser.add_argument("--profile", default="hospital-core-qc")
    parser.add_argument("--token", default="")
    parser.add_argument("--token-file", default="")
    parser.add_argument("--input-json", default="", help="JSON object or path to a JSON file")
    parser.add_argument("--file", default="", help="Optional file path for file-based skills")
    parser.add_argument("--client-reference-id", default="")
    parser.add_argument("--idempotency-key", default="", help="Must be unique per execution; fixed keys cause replay")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--request-timeout", type=int, default=30)
    parser.add_argument("--poll-interval", type=float, default=5.0)
    parser.add_argument("--environment", default="hospital-offline")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--report-dir", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = run_smoke(args)
    except Exception as exc:  # noqa: BLE001
        report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "created_at": _now_iso(),
            "environment": args.environment,
            "base_url": args.base_url.rstrip("/"),
            "external_skill_id": args.external_skill_id,
            "ok": False,
            "warnings": [],
            "blockers": [f"external API smoke failed unexpectedly: {exc}"],
            "next_actions": ["检查 smoke 参数、token、网络和 backend 日志后重跑"],
        }
    _write_report(report, args.output, args.report_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") or report.get("terminal_status") == "dry_run" else 1


if __name__ == "__main__":
    raise SystemExit(main())
