from __future__ import annotations

import argparse
import json
import statistics
import time
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class ProbeRecord:
    mode: str
    ok: bool
    elapsed_sec: float
    status_code: int
    reasoning_tokens: int
    completion_tokens: int
    error: str = ""


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((len(ordered) - 1) * p))
    idx = max(0, min(idx, len(ordered) - 1))
    return ordered[idx]


def _build_payload(
    *,
    mode: str,
    model: str,
    max_tokens: int,
    temperature: float,
    top_p: float,
    prompt: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a concise assistant."},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "temperature": temperature,
        "top_p": top_p,
        "max_tokens": max_tokens,
    }

    # DMX 文档（thinking-qwen）给出的方式：extra_body.enable_thinking + thinking_budget
    if mode == "extra_disable":
        payload["extra_body"] = {"enable_thinking": False}
    elif mode == "extra_enable_budget50":
        payload["extra_body"] = {"enable_thinking": True, "thinking_budget": 50}
    elif mode == "top_disable":
        # 兼容性探针：有些网关接受顶层字段；若忽略也能通过统计看出效果差异
        payload["enable_thinking"] = False

    return payload


def _call_once(
    client: httpx.Client,
    *,
    endpoint: str,
    api_key: str,
    payload: dict[str, Any],
    mode: str,
) -> ProbeRecord:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    started = time.perf_counter()
    try:
        resp = client.post(endpoint, json=payload, headers=headers)
        elapsed = time.perf_counter() - started
        status = int(resp.status_code)
        resp.raise_for_status()
        data = resp.json()
        usage = data.get("usage") or {}
        completion_tokens = int(usage.get("completion_tokens") or 0)
        details = usage.get("completion_tokens_details") or {}
        reasoning_tokens = int(details.get("reasoning_tokens") or 0)
        return ProbeRecord(
            mode=mode,
            ok=True,
            elapsed_sec=elapsed,
            status_code=status,
            reasoning_tokens=reasoning_tokens,
            completion_tokens=completion_tokens,
        )
    except Exception as exc:  # noqa: BLE001
        elapsed = time.perf_counter() - started
        status = 0
        if isinstance(exc, httpx.HTTPStatusError):
            status = int(exc.response.status_code)
        return ProbeRecord(
            mode=mode,
            ok=False,
            elapsed_sec=elapsed,
            status_code=status,
            reasoning_tokens=0,
            completion_tokens=0,
            error=f"{type(exc).__name__}: {str(exc)[:220]}",
        )


def _print_summary(mode: str, records: list[ProbeRecord]) -> None:
    total = len(records)
    ok_records = [r for r in records if r.ok]
    latencies = [r.elapsed_sec for r in ok_records]
    reasoning = [r.reasoning_tokens for r in ok_records]
    completion = [r.completion_tokens for r in ok_records]

    print(f"\n=== {mode} ===")
    print(f"runs={total} success={len(ok_records)} failed={total - len(ok_records)}")
    if latencies:
        print(
            "latency_sec "
            f"avg={statistics.mean(latencies):.3f} "
            f"median={statistics.median(latencies):.3f} "
            f"p90={_pct(latencies, 0.9):.3f} "
            f"min={min(latencies):.3f} "
            f"max={max(latencies):.3f}"
        )
        print(
            "tokens "
            f"completion_avg={statistics.mean(completion):.1f} "
            f"reasoning_avg={statistics.mean(reasoning):.1f} "
            f"reasoning_min={min(reasoning)} reasoning_max={max(reasoning)}"
        )
    first_error = next((r.error for r in records if not r.ok and r.error), "")
    if first_error:
        print(f"first_error={first_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe DMX Qwen thinking switch and latency.")
    parser.add_argument("--endpoint", required=True, help="Chat completions endpoint")
    parser.add_argument("--api-key", required=True, help="API key")
    parser.add_argument("--model", default="qwen3.5-27b", help="Model name")
    parser.add_argument("--runs", type=int, default=3, help="Measured runs per mode")
    parser.add_argument("--warmup", type=int, default=0, help="Warmup runs per mode")
    parser.add_argument("--timeout", type=float, default=90.0, help="Request timeout seconds")
    parser.add_argument("--connect-timeout", type=float, default=10.0, help="Connect timeout seconds")
    parser.add_argument("--max-tokens", type=int, default=512, help="max_tokens")
    parser.add_argument("--temperature", type=float, default=0.1, help="temperature")
    parser.add_argument("--top-p", type=float, default=0.9, help="top_p")
    parser.add_argument(
        "--prompt",
        default="请用一句话说明脑卒中二级预防核心原则。",
        help="User prompt",
    )
    parser.add_argument(
        "--modes",
        default="default,extra_disable,extra_enable_budget50,top_disable",
        help="Comma-separated modes: default|extra_disable|extra_enable_budget50|top_disable",
    )
    args = parser.parse_args()

    modes = [item.strip() for item in args.modes.split(",") if item.strip()]
    timeout = httpx.Timeout(args.timeout, connect=args.connect_timeout)
    client = httpx.Client(timeout=timeout, limits=httpx.Limits(max_connections=8, max_keepalive_connections=4))

    print("=== Config ===")
    print(f"endpoint={args.endpoint}")
    print(f"model={args.model}")
    print(f"modes={modes}")
    print(f"runs={args.runs} warmup={args.warmup}")
    print(f"timeout={args.timeout}s connect_timeout={args.connect_timeout}s")
    print(f"max_tokens={args.max_tokens} temperature={args.temperature} top_p={args.top_p}")

    all_records: list[ProbeRecord] = []
    for mode in modes:
        payload = _build_payload(
            mode=mode,
            model=args.model,
            max_tokens=int(args.max_tokens),
            temperature=float(args.temperature),
            top_p=float(args.top_p),
            prompt=args.prompt,
        )
        # warmup
        for _ in range(max(0, int(args.warmup))):
            _call_once(
                client,
                endpoint=args.endpoint,
                api_key=args.api_key,
                payload=payload,
                mode=mode,
            )
        # measured
        mode_records: list[ProbeRecord] = []
        for idx in range(max(1, int(args.runs))):
            record = _call_once(
                client,
                endpoint=args.endpoint,
                api_key=args.api_key,
                payload=payload,
                mode=mode,
            )
            mode_records.append(record)
            state = "ok" if record.ok else "fail"
            print(
                f"{mode} run-{idx+1} {state} "
                f"elapsed={record.elapsed_sec:.3f}s "
                f"status={record.status_code} "
                f"reasoning_tokens={record.reasoning_tokens}"
            )
        _print_summary(mode, mode_records)
        all_records.extend(mode_records)

    client.close()

    print("\n=== JSON ===")
    serializable = [
        {
            "mode": r.mode,
            "ok": r.ok,
            "elapsed_sec": round(r.elapsed_sec, 4),
            "status_code": r.status_code,
            "reasoning_tokens": r.reasoning_tokens,
            "completion_tokens": r.completion_tokens,
            "error": r.error,
        }
        for r in all_records
    ]
    print(json.dumps(serializable, ensure_ascii=False, indent=2))

    failed = any(not r.ok for r in all_records)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
