from __future__ import annotations

import json
import time
import uuid
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one
from app.llm.registry_runtime import (
    ChatCompletionTarget,
    describe_chat_completion_response,
    post_chat_completion_to_target,
    visible_output_recovery_budget_from_response,
)
from app.services.llm_registry_service import get_config_version, resolve_provider_model_for_test


def _health_case(target: ChatCompletionTarget, name: str, *, messages: list[dict[str, Any]], validator, **kwargs: Any) -> dict[str, Any]:
    started = time.monotonic()
    attempt_count = 0
    recovery_budget: int | None = None
    try:
        attempt_count = 1
        data = post_chat_completion_to_target(target, messages=messages, timeout=60.0, **kwargs)
        recovery_budget = visible_output_recovery_budget_from_response(
            data,
            requested_max_tokens=kwargs.get("max_tokens"),
        )
        if recovery_budget is not None:
            retry_kwargs = dict(kwargs)
            retry_kwargs["max_tokens"] = recovery_budget
            attempt_count = 2
            data = post_chat_completion_to_target(
                target,
                messages=messages,
                timeout=60.0,
                **retry_kwargs,
            )
        metadata = describe_chat_completion_response(
            data,
            requested_max_tokens=recovery_budget or kwargs.get("max_tokens"),
        )
        if str(metadata.get("finish_reason") or "").strip().lower() == "length":
            raise ValueError("response_truncated")
        content = str(data.get("choices", [{}])[0].get("message", {}).get("content") or "")
        validator(content)
        result = {
            "name": name,
            "passed": True,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "attempt_count": attempt_count,
        }
        if recovery_budget is not None:
            result["recovery_max_tokens"] = recovery_budget
        return result
    except Exception as exc:  # noqa: BLE001
        result = {
            "name": name,
            "passed": False,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "attempt_count": attempt_count,
            "error_kind": type(exc).__name__,
            "error_text": str(exc)[:300],
        }
        if recovery_budget is not None:
            result["recovery_max_tokens"] = recovery_budget
        return result


def _non_empty(content: str) -> None:
    if not content.strip():
        raise ValueError("empty_response")


def _json_ok(content: str) -> None:
    parsed = json.loads(content)
    if not isinstance(parsed, dict) or parsed.get("ok") is not True:
        raise ValueError("sentinel_json_invalid")


def _reasoning_split_ok(content: str) -> None:
    if "<think>" in content.lower() or not content.strip():
        raise ValueError("reasoning_split_visible_or_empty")


def run_provider_capability_health(
    conn,
    *,
    provider_id: str,
    model_id: str | None = None,
    include_long_context: bool = True,
    gate_phase: str = "manual",
) -> dict[str, Any]:
    resolved = resolve_provider_model_for_test(conn, provider_id=provider_id, model_id=model_id)
    target = ChatCompletionTarget(
        settings=get_settings(),
        task_name="admin_provider_test",
        source_context={"source_kind": "admin_test", "source_id": f"provider_test:{provider_id}"},
        model_name=resolved.model_name,
        api_base=resolved.api_base,
        api_key=resolved.api_key,
        registry_mode="true",
        resolved=resolved,
    )
    cases = [
        _health_case(
            target,
            "hello",
            messages=[{"role": "user", "content": "Reply with a short hello."}],
            validator=_non_empty,
            max_tokens=32,
            temperature=0.0,
        ),
        _health_case(
            target,
            "structured_json",
            messages=[{"role": "user", "content": 'Return exactly JSON: {"ok": true, "name": "sentinel"}'}],
            validator=_json_ok,
            response_format={"type": "json_object"},
            max_tokens=64,
            temperature=0.0,
        ),
        _health_case(
            target,
            "reasoning_split",
            messages=[{"role": "user", "content": "Think privately if needed, then answer with the single word visible."}],
            validator=_reasoning_split_ok,
            extra_payload={"extra_body": {"reasoning_split": True}},
            max_tokens=64,
            temperature=0.0,
        ),
    ]
    if include_long_context:
        cases.append(
            _health_case(
                target,
                "long_context",
                messages=[
                    {"role": "system", "content": ("context-token " * 4200).strip()},
                    {"role": "user", "content": "Reply with exactly: long_context_ok"},
                ],
                validator=_non_empty,
                max_tokens=32,
                temperature=0.0,
            )
        )
    passed = all(item["passed"] for item in cases)
    result = {
        "provider_id": provider_id,
        "model_id": resolved.model_id,
        "model_alias": resolved.model_alias,
        "model_name": resolved.model_name,
        "passed": passed,
        "cases": cases,
    }
    execute(
        conn,
        """
        INSERT INTO llm_capability_health(
          health_id, provider_id, model_id, config_version, gate_phase,
          passed, case_results, budget_unit_count, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, now())
        """,
        (
            f"llmh_{uuid.uuid4().hex}",
            provider_id,
            resolved.model_id,
            resolved.config_version,
            gate_phase,
            passed,
            json.dumps(cases, ensure_ascii=False),
            len(cases),
        ),
    )
    return result


def run_daily_capability_health(conn, *, daily_budget: int = 40) -> dict[str, Any]:
    rows = fetch_all(
        conn,
        """
        WITH candidates AS (
          SELECT p.provider_id, m.model_id, true AS default_required, 'default' AS sample_reason
          FROM llm_provider p
          JOIN llm_model_registry m ON m.provider_id = p.provider_id
          WHERE p.status = 'enabled'
            AND m.status = 'enabled'
            AND m.is_default_chat = true
          UNION ALL
          SELECT p.provider_id, m.model_id, false AS default_required, 'recent_changed' AS sample_reason
          FROM llm_provider p
          JOIN llm_model_registry m ON m.provider_id = p.provider_id
          WHERE p.status = 'enabled'
            AND m.status = 'enabled'
            AND (
              m.updated_at >= now() - interval '7 days'
              OR p.updated_at >= now() - interval '7 days'
            )
        )
        SELECT provider_id,
               model_id,
               bool_or(default_required) AS default_required,
               string_agg(DISTINCT sample_reason, ',') AS sample_reason
        FROM candidates
        GROUP BY provider_id, model_id
        ORDER BY bool_or(default_required) DESC, provider_id, model_id
        """,
    )
    results: list[dict[str, Any]] = []
    used = 0
    for row in rows:
        if used + 4 > daily_budget:
            results.append({
                "provider_id": row["provider_id"],
                "model_id": row["model_id"],
                "passed": False,
                "skipped": "health_skipped_budget_cap",
                "default_required": bool(row.get("default_required")),
                "sample_reason": row.get("sample_reason"),
            })
            continue
        result = run_provider_capability_health(
            conn,
            provider_id=str(row["provider_id"]),
            model_id=str(row["model_id"]),
            include_long_context=True,
            gate_phase="daily",
        )
        used += len(result.get("cases") or [])
        results.append({
            **result,
            "default_required": bool(row.get("default_required")),
            "sample_reason": row.get("sample_reason"),
        })
    checked = [item for item in results if not item.get("skipped")]
    required_default_skipped = any(item.get("default_required") and item.get("skipped") for item in results)
    return {
        "passed": bool(checked) and all(item.get("passed") for item in checked) and not required_default_skipped,
        "budget_used": used,
        "results": results,
    }


def record_mfe_gate_result(conn, *, gate_phase: str, passed: bool, result: dict[str, Any]) -> dict[str, Any]:
    execute(
        conn,
        """
        INSERT INTO llm_capability_health(
          health_id, provider_id, model_id, config_version, gate_phase,
          passed, case_results, budget_unit_count, mfe_result, created_at
        )
        VALUES (%s, 'mfe', 'mfe', %s, %s, %s, '[]'::jsonb, 0, %s::jsonb, now())
        """,
        (f"llmh_{uuid.uuid4().hex}", get_config_version(conn), gate_phase, passed, json.dumps(result, ensure_ascii=False)),
    )
    return {"passed": passed, "gate_phase": gate_phase}


def evaluate_registry_gate(conn, *, gate_phase: str) -> dict[str, Any]:
    health = fetch_one(
        conn,
        """
        SELECT bool_and(passed) AS passed, count(*) AS count
        FROM llm_capability_health
        WHERE gate_phase IN ('daily', %s)
          AND created_at >= now() - interval '24 hours'
          AND provider_id != 'mfe'
        """,
        (gate_phase,),
    )
    mfe = fetch_one(
        conn,
        """
        SELECT passed
        FROM llm_capability_health
        WHERE gate_phase = %s AND provider_id = 'mfe'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (gate_phase,),
    )
    health_passed = bool(health and health.get("passed") and int(health.get("count") or 0) > 0)
    mfe_passed = bool(mfe and mfe.get("passed"))
    return {
        "gate_phase": gate_phase,
        "passed": health_passed and mfe_passed,
        "capability_health_passed": health_passed,
        "mfe_gate_passed": mfe_passed,
    }


def force_registry_disabled(conn, *, reason: str) -> dict[str, Any]:
    execute(
        conn,
        "UPDATE llm_config_version SET registry_forced_disabled = true, updated_at = now() WHERE singleton = true",
    )
    return {"registry_forced_disabled": True, "reason": reason}
