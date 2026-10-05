#!/usr/bin/env python3
"""Finite synthetic probes through an existing exact registry route.

No calls without --execute. Numeric CSV only; column meanings and invocation
are documented in tasks/platform-capability/limits/limits-audit.md.
This is an empirical bracket for this task/route, never a vendor specification.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import logging
import random
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class NumericParser(argparse.ArgumentParser):
    def error(self, message):
        print("9,2")
        raise SystemExit(2)

    def print_help(self, file=None):
        print("9,0", file=file or sys.stdout)


def geometric(first, last):
    values = []
    while first <= last:
        values.append(first)
        first *= 2
    if not values or values[-1] != last:
        values.append(last)
    return sorted(set(values))


def input_case(chars, seed):
    rng = random.Random(seed)
    values = rng.sample(range(10000000, 99999999), 3)
    # Unique markers in the beginning, middle and end; fresh values per trial.
    filler = "".join(f"记录{n:07d}:无关数据{rng.randrange(100000,999999)}。\n"
                     for n in range(chars // 20 + 1))
    markers = [f"\n查找键{n}={v}\n" for n, v in enumerate(values)]
    room = max(0, chars - sum(map(len, markers)))
    filler = filler[:room]
    text = markers[0] + filler[:room // 2] + markers[1] + filler[room // 2:] + markers[2]
    messages = [{"role": "system", "content": "只从数据中找查找键0、1、2，按这个顺序返回三个整数的JSON数组；不解释。"},
                {"role": "user", "content": text}]
    return messages, values


def input_correct(content, expected):
    try:
        result = json.loads(content.strip())
        return (isinstance(result, list) and len(result) == 3
                and all(type(v) is int for v in result) and result == expected)
    except (ValueError, TypeError):
        return False


def output_case(rows):
    return [{"role": "system", "content": "严格逐行输出连续十进制整数，从1开始。每行只有一个整数，无空行、前缀、解释、代码围栏。必须输出到指定末项才停止。"},
            {"role": "user", "content": f"输出1到{rows}，含首末项，共{rows}行。"}]


def output_correct(content, rows):
    lines = content.strip().splitlines()
    prefix = 0
    for n, line in enumerate(lines, 1):
        if line != str(n):
            break
        prefix = n
    return prefix == rows and len(lines) == rows, prefix


def resolve_target(task):
    # Do not invoke API startup/init_db/bootstrap/ensure_* routing functions.
    sys.path.insert(0, str(ROOT / "backend"))
    from app.core.config import get_settings
    from app.core.database import get_conn
    from app.llm.registry_runtime import ChatCompletionTarget
    from app.services.llm_registry_service import resolve_provider_for_exact_task_route, effective_model_registry_mode
    from app.services.system_settings_service import get_effective_qwen36_thinking_mode

    settings = get_settings()
    if settings.llm_mock_mode or settings.model_registry_enabled != "true":
        raise RuntimeError("registry_required")
    with get_conn() as conn:
        conn.execute("SET LOCAL transaction_read_only=on")  # LOCAL: a session-level SET would leak to the pooled connection
        if effective_model_registry_mode(conn, settings) != "true":
            raise RuntimeError("registry_disabled")
        resolved = resolve_provider_for_exact_task_route(conn, task_name=task, capability="chat")
        mode, source = get_effective_qwen36_thinking_mode(conn, settings=settings, task_name=task)
    if resolved.model_name != "qwen3.8-27b":
        raise RuntimeError("wrong_model")
    return ChatCompletionTarget(settings=settings, task_name=task,
        source_context={"source_kind": "admin_test", "source_id": "limits_probe_" + uuid.uuid4().hex},
        model_name=resolved.model_name, api_base=resolved.api_base, api_key=resolved.api_key,
        registry_mode="true", resolved=resolved, exact_route=True,
        qwen36_thinking_mode=mode, qwen36_thinking_source=source)


def invoke(target, messages, max_tokens, timeout):
    from app.llm.registry_runtime import post_chat_completion_to_target_with_receipt, assistant_content
    started = time.monotonic()
    try:
        data, receipt = post_chat_completion_to_target_with_receipt(target,
            messages=messages, temperature=0, max_tokens=max_tokens,
            timeout=timeout, max_attempts=1)
        content = assistant_content(data)
        choice = data.get("choices", [{}])[0]
        usage = data.get("usage") or {}
        return content, usage, choice.get("finish_reason"), 0, (time.monotonic()-started)*1000
    except Exception as exc:
        # Never print exception text, response bodies, credentials or content.
        import httpx
        if isinstance(exc, httpx.HTTPStatusError):
            code = exc.response.status_code
        elif isinstance(exc, httpx.TimeoutException):
            code = 408
        else:
            code = 1
        return "", {}, None, code, (time.monotonic()-started)*1000


def main(argv=None):
    parser = NumericParser(add_help=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--task", default="ppi_table_review_v1")
    parser.add_argument("--max-input-chars", type=int, default=131072)
    parser.add_argument("--max-output-tokens", type=int, default=32768)
    parser.add_argument("--max-output-rows", type=int, default=2048)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--max-calls", type=int, default=24)
    parser.add_argument("--max-seconds", type=float, default=1200)
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--seed", type=int, default=20261005)
    args = parser.parse_args(argv)
    if (args.max_input_chars < 128 or args.max_output_tokens < 128 or args.max_output_rows < 1
            or args.repeats < 1 or args.max_calls < 1 or args.max_seconds <= 0 or args.timeout <= 0):
        parser.error("invalid")
    logging.disable(logging.CRITICAL)
    target = None
    if args.execute:
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                target = resolve_target(args.task)
        except Exception:
            print("9,3")
            return 3
    version = target.resolved.config_version if target else -1
    mode = {"disabled": 0, "enabled": 1, "provider_default": 2}.get(
        target.qwen36_thinking_mode if target else "", -1)
    started = time.monotonic()
    calls = 0
    records = []
    plan = ([(1, n, 128) for n in geometric(min(2048,args.max_input_chars),args.max_input_chars)]
            + [(2, n, args.max_output_tokens) for n in geometric(min(32,args.max_output_rows),args.max_output_rows)]
            + [(3, args.max_output_rows*4, n) for n in geometric(min(256,args.max_output_tokens),args.max_output_tokens)])
    stopped = 0
    for phase, size, tokens in plan:
        for repeat in range(args.repeats):
            remaining = args.max_seconds - (time.monotonic()-started)
            if calls >= args.max_calls or remaining <= 0:
                stopped = 1
                break
            messages, expected = input_case(size,args.seed+calls) if phase == 1 else (output_case(size),None)
            chars = sum(len(m["content"]) for m in messages)
            if not args.execute:
                # Dry plan row: no registry/DB/network imports or model calls.
                print(f"0,{phase},{repeat},{chars},{tokens},{size}")
                calls += 1
                continue
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                content, usage, finish, error, elapsed = invoke(target,messages,tokens,min(args.timeout,remaining))
            calls += 1
            correct, prefix = (input_correct(content,expected),0) if phase == 1 else output_correct(content,size)
            correct = int(correct and not error and finish == "stop")
            length = int(finish == "length")
            prompt = usage.get("prompt_tokens",-1)
            completion = usage.get("completion_tokens",-1)
            prompt = prompt if type(prompt) is int else -1
            completion = completion if type(completion) is int else -1
            reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens",-1)
            reasoning = reasoning if type(reasoning) is int else -1
            print(f"{phase},{calls},{repeat},{chars},{prompt},{tokens},{completion},{elapsed:.3f},{correct},{length},{error},{size},{prefix},{version},{mode},{reasoning}",flush=True)
            records.append(dict(phase=phase,size=size,chars=chars,prompt=prompt,completion=completion,
                                correct=correct,length=length,error=error))
        if stopped:
            break
    if args.execute:
        # Proven lower bound: ALL configured repeats passed at that size.
        for phase in (1,2):
            groups = {}
            for r in records:
                if r['phase']==phase:groups.setdefault(r['size'],[]).append(r)
            passes = [size for size,rs in groups.items() if len(rs)==args.repeats and all(r['correct'] for r in rs)]
            lower = max(passes,default=-1)
            failures = [size for size,rs in groups.items() if size>lower and any(not r['correct'] for r in rs)]
            upper = min(failures,default=-1)
            passed = groups.get(lower,[])
            print(f"8,{phase},{lower},{upper},{max((r['prompt'] for r in passed),default=-1)},{max((r['completion'] for r in passed),default=-1)},{stopped},{calls}")
        complete = [r['completion'] for r in records if r['phase'] in (2,3) and r['correct']]
        truncated = [r['completion'] for r in records if r['phase']==3 and r['length']]
        print(f"8,3,{max(complete,default=-1)},{max(truncated,default=-1)},{sum(r['length'] for r in records)},{sum(bool(r['error']) for r in records)},{stopped},{calls}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("9,1")
        raise SystemExit(1)
