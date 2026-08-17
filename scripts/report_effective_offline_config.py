#!/usr/bin/env python3
"""Minimal effective runtime config summary for offline deployments.

Used by scripts/hospital-offline-verify.sh as the `effective_config_summary`
producer. STATIC summary only — this is NOT a resolver: it answers "which
model / OCR limits is this environment most likely running with", never "why
did run X pick model Y" (that is per-run diagnostics, out of Phase 1 scope).
It reads environment variables only; it never reads run data.

Sections:
  llm       - MODEL_REGISTRY_ENABLED, legacy/default model (LLM_MODEL_NAME),
              hardcoded task defaults from backend/app/llm/model_router.py
              (imported when available, never duplicated here), whether the
              registry value was forced back to disabled, one-line summary.
  ocr       - backend-side OCR settings (VLM_OCR_API_BASE, VLM_OCR_MAX_PAGES
              default 240) vs adapter-side (OCR_BACKEND, VLLM_MAX_PAGES
              default 4). verify.sh injects the adapter-side values read from
              .env.production because the backend container cannot see the
              ocr-adapter service env. Inconsistent page limits produce a
              warning with the truncation-risk explanation.
  embedding - provider/model, EMBEDDING_DIM, Qdrant URL/collection.

SECRET DISCIPLINE (hard rule): any *_KEY / *_TOKEN / *PASSWORD value is
reported ONLY as {"configured": true|false}. No plaintext, no prefixes, no
suffixes. URLs are emitted with any userinfo credentials masked.

Usage (inside the backend container, PYTHONPATH=/app):
    python scripts/report_effective_offline_config.py [--output report.json]
Exit code 0 = summary produced (warnings included in the JSON); 1 = crash.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

REPORT_SCHEMA_VERSION = "effective-offline-config-summary/v2"

_TRUTHY = {"1", "true", "yes", "on"}


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or "").strip() or default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in _TRUTHY


def _env_int(name: str, default: int) -> tuple[int, bool]:
    """Return (value, parsed_ok). Never crash on a malformed int env."""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default, True
    try:
        return int(raw), True
    except ValueError:
        return default, False


def _secret_status(*names: str) -> dict:
    """First non-empty env var among names decides configured=true. NO VALUES."""
    return {"configured": any((os.environ.get(n) or "").strip() for n in names)}


def _mask_url(url: str) -> str:
    # Defensive: strip userinfo credentials if anyone ever embeds them in a URL.
    return re.sub(r"://([^:/@]+):([^@]*)@", r"://\1:***@", url)


def _task_default_models() -> dict:
    """Hardcoded per-task defaults from app/llm/model_router.py.

    Imported (not duplicated) so this summary cannot drift from the code.
    The import is guarded: on a host without the backend package the section
    degrades to 'unavailable' instead of crashing the report.
    """
    try:
        from app.llm.model_router import default_task_model_map  # noqa: PLC0415

        mapping = default_task_model_map()
        return {
            "available": True,
            "source": "app/llm/model_router.py _DEFAULT_TASK_MODELS (hardcoded)",
            "distinct_models": sorted(set(mapping.values())),
            "task_count": len(mapping),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "source": "app/llm/model_router.py not importable in this context",
            "error": str(exc)[:200],
        }


def build_llm_section(warnings: list[str]) -> dict:
    raw_registry = _env("MODEL_REGISTRY_ENABLED")
    valid = {"false", "shadow", "true"}
    effective_registry = raw_registry.lower() if raw_registry.lower() in valid else "false"
    forced_disabled = bool(raw_registry) and raw_registry.lower() not in valid
    if forced_disabled:
        warnings.append(
            f"MODEL_REGISTRY_ENABLED='{raw_registry}' 不是合法枚举(false|shadow|true)，"
            "后端会强制回退为 false（registry 实际未启用）"
        )

    default_model = _env("LLM_MODEL_NAME")
    default_model_source = "env:LLM_MODEL_NAME"
    if not default_model:
        # Code default in backend/app/core/config.py (get_settings).
        default_model = "deepseek-v4-flash"
        default_model_source = "code_default (backend/app/core/config.py)"

    task_defaults = _task_default_models()
    force_default_for_tasks = _env_bool("LLM_FORCE_DEFAULT_MODEL_FOR_TASKS", False)
    overrides_raw = _env("LLM_TASK_MODEL_OVERRIDES_JSON") or _env("LLM_TASK_MODEL_OVERRIDES")
    mock_mode = _env_bool("LLM_MOCK_MODE", False)

    overrides: dict[str, str] = {}
    overrides_error = ""
    if overrides_raw:
        try:
            parsed = json.loads(overrides_raw)
            if not isinstance(parsed, dict):
                overrides_error = "LLM_TASK_MODEL_OVERRIDES_JSON must be a JSON object"
            else:
                overrides = {
                    str(k).strip(): str(v).strip()
                    for k, v in parsed.items()
                    if str(k).strip() and str(v).strip()
                }
        except Exception as exc:  # noqa: BLE001
            overrides_error = str(exc)[:200]
        if overrides_error:
            warnings.append(f"LLM_TASK_MODEL_OVERRIDES_JSON 无法解析：{overrides_error}")

    if effective_registry == "true":
        summary = (
            "MODEL_REGISTRY_ENABLED=true：任务模型以 DB registry 解析为准"
            f"（fallback 默认模型 {default_model}）"
        )
    else:
        distinct = (task_defaults.get("distinct_models") or ["unknown"]) \
            if task_defaults.get("available") else ["见 model_router.py"]
        if force_default_for_tasks:
            summary = (
                f"registry {'shadow 模式（只影子记录，不改路由）' if effective_registry == 'shadow' else '关闭'}："
                f"LLM_FORCE_DEFAULT_MODEL_FOR_TASKS=true，legacy 任务路由强制使用默认模型 {default_model}"
                f"{'；另存在 LLM_TASK_MODEL_OVERRIDES_JSON 显式覆盖' if overrides else ''}"
            )
        else:
            summary = (
                f"registry {'shadow 模式（只影子记录，不改路由）' if effective_registry == 'shadow' else '关闭'}："
                f"评审类任务走 model_router 硬编码默认 {'/'.join(distinct)}"
                f"{'，存在 LLM_TASK_MODEL_OVERRIDES_JSON 覆盖' if overrides else ''}"
                f"；其余任务走默认模型 {default_model}"
            )
    if mock_mode:
        summary = "LLM_MOCK_MODE=true：所有 LLM 调用为离线 mock，不发真实请求。" + summary
        warnings.append("LLM_MOCK_MODE=true：当前环境不会调用真实模型（确认是否预期）")

    return {
        "registry_enabled": effective_registry == "true",
        "effective_mode": "registry" if effective_registry == "true" else "legacy",
        "model_registry_enabled": effective_registry,
        "model_registry_enabled_raw": raw_registry or "(unset, default false)",
        "registry_forced_disabled": forced_disabled,
        "default_model": default_model,
        "default_model_source": default_model_source,
        "task_default_models": task_defaults,
        "default_task_models": {
            "distinct_models": task_defaults.get("distinct_models") if task_defaults.get("available") else [],
            "task_count": task_defaults.get("task_count") if task_defaults.get("available") else 0,
            "source": task_defaults.get("source"),
        },
        "force_default_model_for_tasks": force_default_for_tasks,
        "task_model_overrides_configured": bool(overrides),
        "task_model_overrides": {
            "configured": bool(overrides),
            "count": len(overrides),
            "distinct_models": sorted(set(overrides.values())),
            "parse_error": overrides_error or None,
        },
        "mock_mode": mock_mode,
        "api_base": _mask_url(_env("LLM_API_BASE") or _env("OPENAI_BASE_URL")),
        "api_key": _secret_status("LLM_API_KEY", "OPENAI_API_KEY"),
        "summary": summary,
    }


def build_ocr_section(warnings: list[str]) -> dict:
    # Backend side (this container's env).
    vlm_enabled = _env_bool("VLM_OCR_ENABLED", False)
    adapter_url = _env("VLM_OCR_API_BASE", "http://ocr-adapter:8090/api/paas/v4")
    backend_max, ok1 = _env_int("VLM_OCR_MAX_PAGES", 240)
    engine_default = _env("PDF_PARSE_ENGINE_DEFAULT", "fast")

    # Adapter side. The backend container does NOT see the ocr-adapter env;
    # verify.sh injects OCR_BACKEND / VLLM_MAX_PAGES read from .env.production
    # (compose feeds the adapter from the same file, defaults mirrored here:
    # OCR_BACKEND mineru_api / VLLM_MAX_PAGES 4, see docker-compose.prod.yml
    # and ocr-adapter/app/config.py).
    ocr_backend_raw = _env("OCR_BACKEND")
    ocr_backend = ocr_backend_raw or "mineru_api"
    adapter_max, ok2 = _env_int("VLLM_MAX_PAGES", 4)
    if not ok1:
        warnings.append("VLM_OCR_MAX_PAGES 不是合法整数，按默认 240 处理")
    if not ok2:
        warnings.append("VLLM_MAX_PAGES 不是合法整数，按默认 4 处理")

    page_limit_consistent = backend_max <= adapter_max
    if not page_limit_consistent:
        warnings.append(
            f"OCR 页数上限不一致：backend VLM_OCR_MAX_PAGES={backend_max} > "
            f"adapter VLLM_MAX_PAGES={adapter_max}。当 OCR_BACKEND=vllm 时，"
            f"超出 adapter 上限的页会被截断，长文档 OCR 结果不完整"
            f"（当前 OCR_BACKEND={ocr_backend}"
            f"{'，正命中该风险' if ocr_backend == 'vllm' else '，mineru 路径不受 VLLM_MAX_PAGES 限制'}）"
        )

    return {
        "backend": ocr_backend,
        "backend_max_pages": backend_max,
        "adapter_max_pages": adapter_max,
        "status": "consistent" if page_limit_consistent else "inconsistent",
        "vlm_ocr_enabled": vlm_enabled,
        "pdf_parse_engine_default": engine_default,
        "adapter_url": _mask_url(adapter_url),
        "ocr_backend": ocr_backend,
        "ocr_backend_source": (
            "env (injected from .env.production by verify.sh)" if ocr_backend_raw
            else "default mineru_api (compose default; value not injected)"
        ),
        "backend_vlm_ocr_max_pages": backend_max,
        "adapter_vllm_max_pages": adapter_max,
        "page_limit_consistent": page_limit_consistent,
        "internal_token": _secret_status("VLM_OCR_INTERNAL_TOKEN"),
        "summary": (
            f"OCR_BACKEND={ocr_backend}, adapter={_mask_url(adapter_url)}, "
            f"backend 单文档 OCR 页上限 {backend_max}, adapter 单请求页上限 {adapter_max}"
        ),
    }


def build_embedding_section(warnings: list[str]) -> dict:
    model = _env("EMBEDDING_MODEL_NAME", "qwen3-embedding")
    api_base = _env("EMBEDDING_API_BASE")
    dim, ok = _env_int("EMBEDDING_DIM", 1024)
    if not ok:
        warnings.append("EMBEDDING_DIM 不是合法整数，按默认 1024 处理")
    qdrant_url = _env("QDRANT_URL")
    if not api_base:
        warnings.append(
            "EMBEDDING_API_BASE 未配置：KB 向量索引/语义检索将不可用（如本次交付包含 KB 检索请补配置）"
        )
    return {
        "provider": "configured" if api_base else "missing",
        "model": model,
        "api_base": _mask_url(api_base),
        "api_key": _secret_status("EMBEDDING_API_KEY"),
        "dim": dim,
        "vector_backend": _env("VECTOR_BACKEND", "qdrant").lower(),
        "qdrant_url": _mask_url(qdrant_url),
        "qdrant_collection": _env("QDRANT_COLLECTION", "pharmacy_review_chunks"),
        "summary": (
            f"embedding={model} (dim={dim}), Qdrant={_mask_url(qdrant_url) or 'unset'}"
        ),
    }


def build_report() -> dict:
    warnings: list[str] = []
    blockers: list[str] = []
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "ok": True,
        "llm": build_llm_section(warnings),
        "ocr": build_ocr_section(warnings),
        "embedding": build_embedding_section(warnings),
        "blockers": blockers,
        "warnings": warnings,
        "next_actions": [
            "确认上述 warning 是否符合本院部署预期；如不符合，修正 hospital.env/.env.production 后重启相关服务并重跑 verify"
        ] if warnings else [],
    }
    return report


def render_markdown(report: dict) -> str:
    llm = report.get("llm") or {}
    ocr = report.get("ocr") or {}
    embedding = report.get("embedding") or {}
    lines = [
        "# Effective Offline Config Summary",
        "",
        f"- Schema: `{report.get('schema_version')}`",
        f"- Created at: `{report.get('created_at')}`",
        f"- OK: `{report.get('ok')}`",
        "",
        "## LLM",
        "",
        f"- Effective mode: `{llm.get('effective_mode')}`",
        f"- MODEL_REGISTRY_ENABLED: `{llm.get('model_registry_enabled_raw')}`",
        f"- Default model: `{llm.get('default_model')}` ({llm.get('default_model_source')})",
        f"- Force default model for tasks: `{llm.get('force_default_model_for_tasks')}`",
        f"- Summary: {llm.get('summary')}",
        "",
        "## OCR",
        "",
        f"- Backend: `{ocr.get('backend')}`",
        f"- Backend max pages: `{ocr.get('backend_max_pages')}`",
        f"- Adapter max pages: `{ocr.get('adapter_max_pages')}`",
        f"- Status: `{ocr.get('status')}`",
        "",
        "## Embedding",
        "",
        f"- Provider: `{embedding.get('provider')}`",
        f"- Model: `{embedding.get('model')}`",
        f"- Vector backend: `{embedding.get('vector_backend')}`",
        "",
    ]
    warnings = report.get("warnings") or []
    blockers = report.get("blockers") or []
    next_actions = report.get("next_actions") or []
    if warnings:
        lines.extend(["## Warnings", ""])
        lines.extend(f"- {item}" for item in warnings)
        lines.append("")
    if blockers:
        lines.extend(["## Blockers", ""])
        lines.extend(f"- {item}" for item in blockers)
        lines.append("")
    if next_actions:
        lines.extend(["## Next Actions", ""])
        lines.extend(f"- {item}" for item in next_actions)
        lines.append("")
    return "\n".join(str(line) for line in lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", default="-", help="output path, '-' for stdout")
    parser.add_argument("--markdown-output", default="", help="optional Markdown summary output path")
    args = parser.parse_args()

    report = build_report()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output == "-":
        print(rendered)
    else:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(rendered + "\n")
        print(f"[effective-config] report written: {args.output}", file=sys.stderr)
    if args.markdown_output:
        with open(args.markdown_output, "w", encoding="utf-8") as fh:
            fh.write(render_markdown(report))
        print(f"[effective-config] markdown written: {args.markdown_output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
