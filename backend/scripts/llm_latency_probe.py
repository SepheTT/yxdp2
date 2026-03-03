from __future__ import annotations

import argparse
import json
import statistics
import time
from typing import Any

import httpx

from app.core.config import get_settings


def _chat_completions_url(base: str) -> str:
    normalized = base.rstrip("/")
    if normalized.endswith("/chat/completions"):
        return normalized
    if normalized.endswith("/v1"):
        return f"{normalized}/chat/completions"
    return f"{normalized}/v1/chat/completions"


def _masked_key(value: str) -> str:
    text = str(value or "")
    if len(text) <= 10:
        return "***"
    return f"{text[:6]}...{text[-4:]}"


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, int(round((len(ordered) - 1) * p))))
    return ordered[idx]


def _build_payload(args: argparse.Namespace, settings) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": args.model or settings.llm_model_name,
        "messages": [
            {"role": "system", "content": args.system_prompt},
            {"role": "user", "content": args.user_prompt},
        ],
        "temperature": settings.llm_temperature if args.temperature is None else float(args.temperature),
        "top_p": settings.llm_top_p if args.top_p is None else float(args.top_p),
        "max_tokens": int(args.max_tokens or settings.llm_max_tokens),
    }
    if args.json_mode:
        payload["response_format"] = {"type": "json_object"}
    if args.reasoning_split:
        payload["extra_body"] = {"reasoning_split": True}
    return payload


def main() -> int:
    settings = get_settings()

    parser = argparse.ArgumentParser(description="Standalone LLM latency probe")
    parser.add_argument("--runs", type=int, default=3, help="Number of measured requests")
    parser.add_argument("--warmup", type=int, default=1, help="Warmup requests before measurement")
    parser.add_argument("--timeout", type=float, default=float(settings.llm_timeout_seconds), help="Request timeout seconds")
    parser.add_argument("--connect-timeout", type=float, default=10.0, help="Connect timeout seconds")
    parser.add_argument("--model", default="", help="Override model name")
    parser.add_argument("--temperature", type=float, default=None, help="Override temperature")
    parser.add_argument("--top-p", type=float, default=None, help="Override top_p")
    parser.add_argument("--max-tokens", type=int, default=256, help="max_tokens for this probe")
    parser.add_argument("--json-mode", action="store_true", help="Set response_format=json_object")
    parser.add_argument("--reasoning-split", action="store_true", help="Attach extra_body.reasoning_split=true")
    parser.add_argument(
        "--system-prompt",
        default="You are a precise assistant. Reply in one short sentence.",
        help="System prompt",
    )
    parser.add_argument(
        "--user-prompt",
        default="请用一句话说明脑卒中二级预防的核心原则。",
        help="User prompt",
    )
    parser.add_argument("--show-content", action="store_true", help="Print first response content snippet")
    args = parser.parse_args()

    if not settings.llm_api_key:
        print("ERROR: LLM_API_KEY is empty")
        return 2

    url = _chat_completions_url(settings.llm_api_base)
    payload = _build_payload(args, settings)
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}
    timeout = httpx.Timeout(args.timeout, connect=args.connect_timeout)
    client = httpx.Client(timeout=timeout, limits=httpx.Limits(max_connections=4, max_keepalive_connections=2))

    print("=== Probe Config ===")
    print(f"url={url}")
    print(f"model={payload['model']}")
    print(f"api_key={_masked_key(settings.llm_api_key)}")
    print(f"timeout={args.timeout}s connect_timeout={args.connect_timeout}s")
    print(f"runs={args.runs} warmup={args.warmup}")
    print(f"json_mode={args.json_mode} reasoning_split={args.reasoning_split}")
    print(f"temperature={payload['temperature']} top_p={payload['top_p']} max_tokens={payload['max_tokens']}")

    def _call_once(label: str) -> tuple[bool, float, int, str, str]:
        started = time.perf_counter()
        try:
            response = client.post(url, json=payload, headers=headers)
            elapsed = time.perf_counter() - started
            status_code = int(response.status_code)
            response.raise_for_status()
            body = response.json()
            content = (
                (((body.get("choices") or [{}])[0].get("message") or {}).get("content"))
                if isinstance(body, dict)
                else ""
            )
            usage = body.get("usage") if isinstance(body, dict) else None
            usage_text = json.dumps(usage, ensure_ascii=False) if usage else "{}"
            print(f"{label} ok elapsed={elapsed:.3f}s status={status_code} usage={usage_text}")
            return True, elapsed, status_code, str(content or ""), ""
        except Exception as exc:  # noqa: BLE001
            elapsed = time.perf_counter() - started
            print(f"{label} fail elapsed={elapsed:.3f}s error={type(exc).__name__}: {str(exc)[:200]}")
            return False, elapsed, 0, "", f"{type(exc).__name__}: {str(exc)[:300]}"

    # Warmup
    for i in range(max(0, int(args.warmup))):
        _call_once(f"warmup-{i+1}")

    # Measured runs
    measured: list[tuple[bool, float, int, str, str]] = []
    for i in range(max(1, int(args.runs))):
        measured.append(_call_once(f"run-{i+1}"))

    client.close()

    ok_latencies = [item[1] for item in measured if item[0]]
    fail_count = sum(1 for item in measured if not item[0])
    print("=== Summary ===")
    print(f"total_runs={len(measured)} success={len(ok_latencies)} failed={fail_count}")
    if ok_latencies:
        print(
            "latency_sec "
            f"avg={statistics.mean(ok_latencies):.3f} "
            f"median={statistics.median(ok_latencies):.3f} "
            f"p90={_percentile(ok_latencies, 0.90):.3f} "
            f"min={min(ok_latencies):.3f} "
            f"max={max(ok_latencies):.3f}"
        )
    if args.show_content:
        first_content = next((item[3] for item in measured if item[0] and item[3]), "")
        if first_content:
            snippet = " ".join(first_content.split())[:300]
            print(f"content_snippet={snippet}")
    if fail_count > 0:
        first_error = next((item[4] for item in measured if item[4]), "")
        if first_error:
            print(f"first_error={first_error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
