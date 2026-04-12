from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

if __package__ in {None, ""}:
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings


DEFAULT_MODELS = [
    "qwen3.5-27b",
    "qwen3.5-35b-a3b",
    "MiniMax-M2.5",
]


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


def _build_payload(model: str, prompt: str, max_tokens: int, json_mode: bool) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a concise assistant."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "top_p": 0.9,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return payload


def _probe_once(
    client: httpx.Client,
    *,
    url: str,
    api_key: str,
    model: str,
    prompt: str,
    max_tokens: int,
    json_mode: bool,
) -> dict[str, Any]:
    payload = _build_payload(model=model, prompt=prompt, max_tokens=max_tokens, json_mode=json_mode)
    started = time.perf_counter()
    try:
        response = client.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}"},
        )
        elapsed = time.perf_counter() - started
        response.raise_for_status()
        body = response.json()
        message = (((body.get("choices") or [{}])[0].get("message") or {}).get("content")) if isinstance(body, dict) else ""
        usage = body.get("usage") if isinstance(body, dict) else None
        return {
            "model": model,
            "ok": True,
            "status_code": int(response.status_code),
            "elapsed_sec": round(elapsed, 3),
            "usage": usage or {},
            "content_snippet": " ".join(str(message or "").split())[:160],
            "error": "",
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = time.perf_counter() - started
        status_code = 0
        if isinstance(exc, httpx.HTTPStatusError):
            status_code = int(exc.response.status_code)
        return {
            "model": model,
            "ok": False,
            "status_code": status_code,
            "elapsed_sec": round(elapsed, 3),
            "usage": {},
            "content_snippet": "",
            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
        }


def main() -> int:
    settings = get_settings()

    parser = argparse.ArgumentParser(description="Phase 1 model gateway availability check")
    parser.add_argument(
        "--models",
        default=",".join(DEFAULT_MODELS),
        help="Comma-separated model names to probe",
    )
    parser.add_argument(
        "--prompt",
        default="请用一句话说明脑卒中二级预防的核心原则。",
        help="User prompt for the smoke request",
    )
    parser.add_argument("--timeout", type=float, default=float(settings.llm_timeout_seconds), help="Request timeout seconds")
    parser.add_argument("--connect-timeout", type=float, default=10.0, help="Connect timeout seconds")
    parser.add_argument("--max-tokens", type=int, default=128, help="max_tokens for the smoke request")
    parser.add_argument("--json-mode", action="store_true", help="Use response_format=json_object")
    parser.add_argument("--show-content", action="store_true", help="Print response snippets")
    args = parser.parse_args()

    if not settings.llm_api_key:
        print("ERROR: LLM_API_KEY is empty")
        return 2

    models = [item.strip() for item in args.models.split(",") if item.strip()]
    url = _chat_completions_url(settings.llm_api_base)
    timeout = httpx.Timeout(args.timeout, connect=args.connect_timeout)
    client = httpx.Client(timeout=timeout, limits=httpx.Limits(max_connections=4, max_keepalive_connections=2))

    print("=== Phase 1 Model Gateway Check ===")
    print(f"url={url}")
    print(f"models={models}")
    print(f"api_key={_masked_key(settings.llm_api_key)}")
    print(f"timeout={args.timeout}s connect_timeout={args.connect_timeout}s")
    print(f"json_mode={args.json_mode} max_tokens={args.max_tokens}")

    results = [
        _probe_once(
            client,
            url=url,
            api_key=settings.llm_api_key,
            model=model,
            prompt=args.prompt,
            max_tokens=int(args.max_tokens),
            json_mode=bool(args.json_mode),
        )
        for model in models
    ]
    client.close()

    print("\n=== Results ===")
    for item in results:
        if item["ok"]:
            print(
                f"{item['model']}: ok status={item['status_code']} "
                f"elapsed={item['elapsed_sec']}s"
            )
            if args.show_content and item["content_snippet"]:
                print(f"  snippet={item['content_snippet']}")
        else:
            print(
                f"{item['model']}: fail status={item['status_code']} "
                f"elapsed={item['elapsed_sec']}s error={item['error']}"
            )

    print("\n=== JSON ===")
    print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
    return 0 if all(item["ok"] for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
