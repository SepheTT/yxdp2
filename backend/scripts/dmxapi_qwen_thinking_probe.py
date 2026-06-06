from __future__ import annotations

import argparse
import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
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
    has_think_tag: bool = False
    has_reasoning_field: bool = False
    response_preview: str = ""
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

    if mode == "extra_chat_template_disable":
        payload["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
    elif mode == "top_chat_template_disable":
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    elif mode == "top_enable_disable":
        payload["enable_thinking"] = False
    # Legacy DMX modes kept for comparison/backward compatibility.
    elif mode == "extra_disable":
        payload["extra_body"] = {"enable_thinking": False}
    elif mode == "extra_enable_budget50":
        payload["extra_body"] = {"enable_thinking": True, "thinking_budget": 50}
    elif mode == "top_disable":
        # 兼容性探针：有些网关接受顶层字段；若忽略也能通过统计看出效果差异
        payload["enable_thinking"] = False

    return payload


def _payload_summary(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": payload.get("model"),
        "extra_body": payload.get("extra_body"),
        "chat_template_kwargs": payload.get("chat_template_kwargs"),
        "enable_thinking": payload.get("enable_thinking"),
        "temperature": payload.get("temperature"),
        "top_p": payload.get("top_p"),
        "max_tokens": payload.get("max_tokens"),
    }


def _response_signals(data: dict[str, Any]) -> tuple[bool, bool, str]:
    preview = json.dumps(data, ensure_ascii=False)[:800]
    has_think = "<think>" in preview or "</think>" in preview
    choices = data.get("choices") if isinstance(data, dict) else None
    message = {}
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict) and isinstance(first.get("message"), dict):
            message = first["message"]
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    details = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    has_reasoning_field = any(
        key in message
        for key in ("reasoning", "reasoning_content", "reasoning_details")
    ) or int(details.get("reasoning_tokens") or 0) > 0
    return has_think, has_reasoning_field, preview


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
        has_think, has_reasoning_field, preview = _response_signals(data)
        return ProbeRecord(
            mode=mode,
            ok=True,
            elapsed_sec=elapsed,
            status_code=status,
            reasoning_tokens=reasoning_tokens,
            completion_tokens=completion_tokens,
            has_think_tag=has_think,
            has_reasoning_field=has_reasoning_field,
            response_preview=preview,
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
        print(
            "signals "
            f"has_think_runs={sum(1 for r in ok_records if r.has_think_tag)} "
            f"has_reasoning_field_runs={sum(1 for r in ok_records if r.has_reasoning_field)}"
        )
    first_error = next((r.error for r in records if not r.ok and r.error), "")
    if first_error:
        print(f"first_error={first_error}")


def _write_outputs(
    *,
    output_prefix: str,
    config: dict[str, Any],
    payload_summaries: dict[str, dict[str, Any]],
    records: list[ProbeRecord],
) -> None:
    if not output_prefix:
        return
    prefix = Path(output_prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    serializable = [
        {
            "mode": r.mode,
            "ok": r.ok,
            "elapsed_sec": round(r.elapsed_sec, 4),
            "status_code": r.status_code,
            "reasoning_tokens": r.reasoning_tokens,
            "completion_tokens": r.completion_tokens,
            "has_think_tag": r.has_think_tag,
            "has_reasoning_field": r.has_reasoning_field,
            "response_preview": r.response_preview,
            "error": r.error,
        }
        for r in records
    ]
    result = {
        "config": config,
        "payload_summaries": payload_summaries,
        "records": serializable,
    }
    json_path = prefix.with_suffix(".json")
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Qwen3.6 Thinking Contract Probe",
        "",
        "## Config",
        "",
        f"- endpoint: {config['endpoint']}",
        f"- model: {config['model']}",
        f"- modes: {', '.join(config['modes'])}",
        f"- runs: {config['runs']}",
        "",
        "## Payloads",
        "",
    ]
    for mode, summary in payload_summaries.items():
        lines.append(f"### {mode}")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(summary, ensure_ascii=False, indent=2))
        lines.append("```")
        lines.append("")
    lines.extend(["## Results", ""])
    for mode in config["modes"]:
        mode_records = [r for r in records if r.mode == mode]
        ok_records = [r for r in mode_records if r.ok]
        lines.append(f"### {mode}")
        lines.append("")
        lines.append(f"- runs: {len(mode_records)}")
        lines.append(f"- success: {len(ok_records)}")
        lines.append(f"- has_think_tag_runs: {sum(1 for r in ok_records if r.has_think_tag)}")
        lines.append(f"- has_reasoning_field_runs: {sum(1 for r in ok_records if r.has_reasoning_field)}")
        if ok_records:
            lines.append(
                f"- reasoning_tokens: min={min(r.reasoning_tokens for r in ok_records)}, "
                f"max={max(r.reasoning_tokens for r in ok_records)}"
            )
        first_error = next((r.error for r in mode_records if r.error), "")
        if first_error:
            lines.append(f"- first_error: {first_error}")
        lines.append("")
    lines.extend([
        "## Conclusion",
        "",
        "Fill this section after comparing default vs disabled modes. Freeze the first disabled mode accepted by the current gateway that suppresses visible thinking output.",
        "",
    ])
    md_path = prefix.with_suffix(".md")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"\nwrote {json_path}")
    print(f"wrote {md_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe DMX Qwen thinking switch and latency.")
    parser.add_argument("--endpoint", required=True, help="Chat completions endpoint")
    parser.add_argument("--api-key", required=True, help="API key")
    parser.add_argument("--model", default="qwen3.6-27b", help="Model name")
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
        default="default,extra_chat_template_disable,top_chat_template_disable,top_enable_disable",
        help=(
            "Comma-separated modes: "
            "default|extra_chat_template_disable|top_chat_template_disable|top_enable_disable|"
            "extra_disable|extra_enable_budget50|top_disable"
        ),
    )
    parser.add_argument(
        "--output-prefix",
        default="",
        help="Optional output prefix, e.g. tasks/qwen36-thinking-contract-probe-2026-06-06",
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
    payload_summaries: dict[str, dict[str, Any]] = {}
    for mode in modes:
        payload = _build_payload(
            mode=mode,
            model=args.model,
            max_tokens=int(args.max_tokens),
            temperature=float(args.temperature),
            top_p=float(args.top_p),
            prompt=args.prompt,
        )
        payload_summaries[mode] = _payload_summary(payload)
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
            "has_think_tag": r.has_think_tag,
            "has_reasoning_field": r.has_reasoning_field,
            "response_preview": r.response_preview,
            "error": r.error,
        }
        for r in all_records
    ]
    print(json.dumps(serializable, ensure_ascii=False, indent=2))
    _write_outputs(
        output_prefix=args.output_prefix,
        config={
            "endpoint": args.endpoint,
            "model": args.model,
            "modes": modes,
            "runs": args.runs,
            "warmup": args.warmup,
            "timeout": args.timeout,
            "connect_timeout": args.connect_timeout,
            "max_tokens": args.max_tokens,
            "temperature": args.temperature,
            "top_p": args.top_p,
        },
        payload_summaries=payload_summaries,
        records=all_records,
    )

    failed = any(not r.ok for r in all_records)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
