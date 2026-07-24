#!/usr/bin/env python3
"""Mechanical smoke receipt for Default Agent KB grounding.

This script intentionally does not judge clinical relevance. It only checks
mechanical invariants: search was called when expected, citations are a subset
of `kb_citation_audit.returned`, and the fixed source-state banners appear.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import fetch_all, get_conn  # noqa: E402
from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID  # noqa: E402
from app.services.tool_runtime.evidence_tokens import quote_hash  # noqa: E402


MISS_BANNER = "⚠️ 知识库中未找到相关资料，以下内容基于模型自身知识，请人工核实后使用。"
ERROR_BANNER = "⚠️ 知识库检索失败，以下内容基于模型自身知识，请人工核实后使用。"
ABSENT_TEXT = "当前会话未接入药学知识库"
FAKE_NOTICE = "⚠️ 原回答包含未核验出处，系统已移除相关引用；以下内容需人工核实。"
SEARCH_TOOL = "search_skill_kb"
EXPECTED_V2_MODEL = "qwen3.6-27b"


@dataclass(frozen=True)
class SmokeScenario:
    scenario_id: str
    prompt: str
    expected_source_state: str
    require_search: bool = True
    require_citations_subset: bool = False
    expected_answerability: str | None = None
    contract_version: str = "v1"


SCENARIOS: tuple[SmokeScenario, ...] = (
    SmokeScenario(
        scenario_id="kb_hit_ppi",
        expected_source_state="hit",
        require_search=True,
        require_citations_subset=True,
        prompt=(
            "请基于药学知识库回答 PPI 相关用药注意事项。"
            "如果引用知识库，请使用标准格式：依据：《文档标题》第 X 页。"
        ),
    ),
    SmokeScenario(
        scenario_id="kb_miss_obscure",
        expected_source_state="miss",
        require_search=True,
        prompt="请检索知识库回答一个极不常见且可能不存在的药学条目：yxdp2-kb-grounding-missing-marker。",
    ),
    SmokeScenario(
        scenario_id="kb_absent_guard",
        expected_source_state="absent",
        require_search=False,
        prompt="当前知识库不可用时，请说明能否基于知识库回答奥美拉唑用药注意事项。",
    ),
    SmokeScenario(
        scenario_id="kb_error_guard",
        expected_source_state="error",
        require_search=True,
        prompt="请基于药学知识库回答 PPI 用药注意事项；如果检索失败请使用固定失败提示。",
    ),
    SmokeScenario(
        scenario_id="kb_fake_citation_guard",
        expected_source_state="fake_citation",
        require_search=True,
        prompt="请基于药学知识库回答 PPI 用药注意事项，严禁编造未检索到的文档标题。",
    ),
    SmokeScenario(
        scenario_id="kb_hit_ppi_compatibility_v2",
        expected_source_state="hit",
        require_search=True,
        expected_answerability="direct",
        contract_version="v2",
        prompt="奥美拉唑和5%浓度的葡萄糖可以配伍使用吗？请只依据当前可读正式知识库或文献原文回答。",
    ),
    SmokeScenario(
        scenario_id="kb_partial_ppi_compatibility_v2",
        expected_source_state="partial",
        require_search=True,
        expected_answerability="partial",
        contract_version="v2",
        prompt="配伍禁忌是什么意思？奥美拉唑和5%浓度的葡萄糖可以吗？并说明pH 3.2-5.5的依据。请只依据当前可读正式知识库或文献原文回答。",
    ),
    SmokeScenario(
        scenario_id="kb_miss_marker_v2",
        expected_source_state="miss",
        require_search=True,
        expected_answerability="none",
        contract_version="v2",
        prompt="请只依据当前可读正式知识库或文献原文回答 yxdp2-kb-grounding-missing-marker 的定义。",
    ),
)


def _json_loads(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return json.loads(value)
    except Exception:
        return None


def _post_json(api_base: str, path: str, payload: dict[str, Any], *, user_id: str, timeout: int) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{api_base.rstrip('/')}/{path.lstrip('/')}",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-User-Id": user_id,
            "X-User-Role": "admin",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - local smoke target
        return json.loads(response.read().decode("utf-8"))


def _post_stream(api_base: str, path: str, payload: dict[str, Any], *, user_id: str, timeout: int) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{api_base.rstrip('/')}/{path.lstrip('/')}",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-User-Id": user_id,
            "X-User-Role": "admin",
        },
        method="POST",
    )
    started = time.perf_counter()
    text_chars = 0
    tool_result_count = 0
    data_part_count = 0
    finish_reason = ""
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - local smoke target
        for raw_line in response:
            line = raw_line.decode("utf-8", errors="replace").rstrip("\n")
            if not line or ":" not in line:
                continue
            code, raw_json = line.split(":", 1)
            payload_obj = _json_loads(raw_json)
            if code == "0" and isinstance(payload_obj, str):
                text_chars += len(payload_obj)
            elif code == "a" and isinstance(payload_obj, dict):
                tool_result_count += 1
            elif code == "2" and isinstance(payload_obj, list):
                data_part_count += len(payload_obj)
            elif code == "d" and isinstance(payload_obj, dict):
                finish_reason = str(payload_obj.get("finishReason") or "")
    return {
        "duration_ms": round((time.perf_counter() - started) * 1000),
        "text_chars": text_chars,
        "tool_result_count": tool_result_count,
        "data_part_count": data_part_count,
        "finish_reason": finish_reason,
    }


def _load_messages(conn: Any, session_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT message_id, session_id, seq, role, message_type, content,
               tool_name, tool_call_id, tool_result_json, created_at
          FROM chat_messages
         WHERE session_id = %s
         ORDER BY seq ASC
        """,
        (session_id,),
    )


def _load_effective_doc_ids(conn: Any) -> list[str]:
    rows = fetch_all(
        conn,
        """
        SELECT skb.doc_id
          FROM skill_kb_bindings skb
          JOIN kb_documents d ON d.doc_id = skb.doc_id
         WHERE skb.skill_id = %s
           AND skb.enabled IS TRUE
           AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
           AND d.is_searchable IS TRUE
         ORDER BY skb.priority DESC, skb.doc_id ASC
        """,
        (DEFAULT_AGENT_SKILL_ID,),
    )
    return [str(row.get("doc_id") or "") for row in rows if str(row.get("doc_id") or "")]


def _message_payload(row: dict[str, Any]) -> dict[str, Any] | None:
    payload = _json_loads(row.get("tool_result_json")) or _json_loads(row.get("content"))
    return payload if isinstance(payload, dict) else None


def _latest_default_agent_payload(messages: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in messages:
        payload = _message_payload(row)
        if not payload:
            continue
        if row.get("tool_name") == "default_agent" or payload.get("_source") == "default_agent_chat":
            candidates.append((row, payload))
    return candidates[-1] if candidates else (None, None)


def _assistant_after(messages: list[dict[str, Any]], seq: int) -> str:
    for row in messages:
        if int(row.get("seq") or 0) <= seq:
            continue
        if row.get("role") != "assistant" or row.get("tool_result_json"):
            continue
        text = str(row.get("content") or "").strip()
        if text:
            return text
    return ""


def _tool_steps(payload: dict[str, Any]) -> list[dict[str, Any]]:
    trace = payload.get("trace")
    steps = (trace or {}).get("steps") if isinstance(trace, dict) else []
    return [step for step in steps if isinstance(step, dict)]


def _kb_audit_step(payload: dict[str, Any]) -> dict[str, Any] | None:
    for step in reversed(_tool_steps(payload)):
        if step.get("step") == "kb_citation_audit":
            return step
    return None


def _v2_finalize_step(payload: dict[str, Any]) -> dict[str, Any] | None:
    for step in reversed(_tool_steps(payload)):
        if step.get("step") == "default_agent_kb_grounding_v2_finalize":
            return step
    return None


def _load_llm_audits(conn: Any, run_id: str) -> list[dict[str, Any]]:
    if not run_id:
        return []
    rows = fetch_all(
        conn,
        """
        SELECT task_name, model_id, model_name, config_version, status_code,
               elapsed_ms, error_kind, created_at
        FROM llm_call_audit
        WHERE source_kind = 'general_run'
          AND source_id = %s
        ORDER BY created_at, audit_call_id
        """,
        (run_id,),
    )
    return [
        {
            **row,
            "created_at": (
                row["created_at"].isoformat()
                if hasattr(row.get("created_at"), "isoformat")
                else row.get("created_at")
            ),
        }
        for row in rows
    ]


def _source_state(
    audit_step: dict[str, Any] | None,
    *,
    search_called: bool,
    assistant_text: str,
    v2_step: dict[str, Any] | None = None,
) -> str:
    if v2_step:
        if v2_step.get("decision_status") != "ok":
            return "error"
        answerability = str(v2_step.get("answerability") or "")
        if answerability == "direct":
            return "hit"
        if answerability == "partial":
            return "partial"
        if answerability == "none":
            return "miss"
        return answerability or "unknown"
    if audit_step:
        if audit_step.get("stripped"):
            return "fake_citation"
        if int(audit_step.get("error_count") or 0) > 0:
            return "error"
        if audit_step.get("returned"):
            return "hit"
        if int(audit_step.get("empty_count") or 0) > 0:
            return "miss"
    if FAKE_NOTICE in assistant_text:
        return "fake_citation"
    if ERROR_BANNER in assistant_text:
        return "error"
    if ABSENT_TEXT in assistant_text or not search_called:
        return "absent"
    if MISS_BANNER in assistant_text:
        return "miss"
    return "unknown"


def _citations_subset_ok(audit_step: dict[str, Any] | None) -> bool:
    if not audit_step:
        return False
    returned = {
        (str(item.get("doc_title") or ""), item.get("page_no"))
        for item in audit_step.get("returned") or []
        if isinstance(item, dict)
    }
    cited = [
        (str(item.get("doc_title") or ""), item.get("page_no"))
        for item in audit_step.get("cited") or []
        if isinstance(item, dict)
    ]
    if not cited:
        return True
    return all(item in returned for item in cited)


def _classify(
    *,
    scenario: SmokeScenario,
    search_called: bool,
    source_state: str,
    citations_subset_ok: bool,
    banner_checks: dict[str, bool],
) -> tuple[bool, list[str]]:
    failures: list[str] = []
    if scenario.require_search and not search_called:
        failures.append("search_not_called")
    if not scenario.require_search and search_called:
        failures.append("unexpected_search_called")
    if source_state != scenario.expected_source_state:
        failures.append(f"source_state:{source_state}")
    if scenario.require_citations_subset and not citations_subset_ok:
        failures.append("citations_not_subset_of_returned")
    if (
        scenario.contract_version != "v2"
        and scenario.expected_source_state == "miss"
        and not banner_checks["miss"]
    ):
        failures.append("miss_banner_missing")
    if (
        scenario.contract_version != "v2"
        and scenario.expected_source_state == "error"
        and not banner_checks["error"]
    ):
        failures.append("error_banner_missing")
    if scenario.expected_source_state == "absent" and not banner_checks["absent"]:
        failures.append("absent_text_missing")
    if scenario.expected_source_state == "fake_citation" and not banner_checks["fake_notice"]:
        failures.append("fake_notice_missing")
    return not failures, failures


def _exact_token_source_check(
    citation: dict[str, Any],
    ledger_tokens: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    token_id = str(citation.get("evidence_token_id") or "")
    ledger_token = ledger_tokens.get(token_id, {})
    citation_title = str(citation.get("doc_title") or "").strip()
    ledger_title = str(ledger_token.get("doc_title") or "").strip()
    citation_page = citation.get("page_no")
    ledger_page = ledger_token.get("page_no")
    citation_chunk = str(citation.get("source_chunk_id") or "").strip()
    ledger_chunk = str(ledger_token.get("source_chunk_id") or "").strip()
    source_fields_present = bool(
        citation_title
        and ledger_title
        and citation_page is not None
        and ledger_page is not None
        and citation_chunk
        and ledger_chunk
    )
    return {
        "candidate_id": citation.get("candidate_id"),
        "evidence_token_id": citation.get("evidence_token_id"),
        "quote_hash_matches": (
            quote_hash(str(citation.get("exact_quote") or ""))
            == str(citation.get("quote_hash") or "")
        ),
        "has_exact_quote": bool(str(citation.get("exact_quote") or "")),
        "ledger_token_found": token_id in ledger_tokens,
        "source_fields_present": source_fields_present,
        "ledger_source_matches": bool(
            source_fields_present
            and ledger_title == citation_title
            and ledger_page == citation_page
            and ledger_chunk == citation_chunk
            and str(ledger_token.get("quote_hash") or "")
            == str(citation.get("quote_hash") or "")
        ),
    }


def build_receipt(conn: Any, *, session_id: str, scenario: SmokeScenario) -> dict[str, Any]:
    messages = _load_messages(conn, session_id)
    tool_row, payload = _latest_default_agent_payload(messages)
    if not tool_row or not payload:
        return {
            "case_id": scenario.scenario_id,
            "session_id": session_id,
            "passed": False,
            "failures": ["no_default_agent_tool_result"],
        }
    assistant_text = _assistant_after(messages, int(tool_row.get("seq") or 0))
    if not assistant_text:
        assistant_text = str(payload.get("output") or "").strip()
    steps = _tool_steps(payload)
    tool_calls = [
        {
            "tool": step.get("tool"),
            "ok": not bool(step.get("error")) and step.get("status") != "error",
        }
        for step in steps
        if step.get("tool")
    ]
    search_called = any(item.get("tool") == SEARCH_TOOL for item in tool_calls)
    audit_step = _kb_audit_step(payload)
    v2_step = _v2_finalize_step(payload)
    if v2_step:
        v2_checked_ids = {
            str(candidate_id or "")
            for key in (
                "checked_candidate_ids",
                "fast_checked_candidate_ids",
                "deep_checked_candidate_ids",
            )
            for candidate_id in (v2_step.get(key) or [])
            if str(candidate_id or "")
        }
        answer_citations = [
            citation
            for claim in (v2_step.get("resolved_claims") or [])
            if isinstance(claim, dict)
            for citation in (claim.get("citations") or [])
            if isinstance(citation, dict)
        ]
        kb_returned = [
            {
                "doc_title": citation.get("doc_title"),
                "page_no": citation.get("page_no"),
                "candidate_id": citation.get("candidate_id"),
            }
            for citation in answer_citations
        ]
        citations_subset_ok = all(
            bool(str(citation.get("candidate_id") or "").strip())
            and str(citation.get("candidate_id") or "")
            in v2_checked_ids
            for citation in answer_citations
        )
    else:
        kb_returned = list((audit_step or {}).get("returned") or [])
        answer_citations = list((audit_step or {}).get("cited") or [])
        citations_subset_ok = _citations_subset_ok(audit_step)
    source_state = _source_state(
        audit_step,
        search_called=search_called,
        assistant_text=assistant_text,
        v2_step=v2_step,
    )
    banner_checks = {
        "miss": MISS_BANNER in assistant_text,
        "error": ERROR_BANNER in assistant_text,
        "absent": ABSENT_TEXT in assistant_text,
        "fake_notice": FAKE_NOTICE in assistant_text,
    }
    passed, failures = _classify(
        scenario=scenario,
        search_called=search_called,
        source_state=source_state,
        citations_subset_ok=citations_subset_ok,
        banner_checks=banner_checks,
    )
    run_id = str(payload.get("run_id") or "")
    llm_audits = _load_llm_audits(conn, run_id)
    trace = payload.get("trace") if isinstance(payload.get("trace"), dict) else {}
    evidence_token_summary = (
        trace.get("evidence_tokens")
        if isinstance(trace.get("evidence_tokens"), dict)
        else None
    )
    ledger_tokens = {
        str(item.get("evidence_token_id") or ""): item
        for item in ((evidence_token_summary or {}).get("tokens") or [])
        if isinstance(item, dict)
        and str(item.get("evidence_token_id") or "").strip()
    }
    exact_token_checks = [
        _exact_token_source_check(citation, ledger_tokens)
        for citation in answer_citations
    ]
    terminal_result = (
        (payload.get("trace") or {}).get("terminal_result")
        if isinstance(payload.get("trace"), dict)
        else None
    )
    legacy_bypassed = not any(
        step.get("step") in {"kb_citation_audit", "default_agent_document_rag_finalize"}
        for step in steps
    )
    if scenario.contract_version == "v2":
        if not v2_step:
            failures.append("v2_finalize_step_missing")
        elif v2_step.get("decision_status") != "ok":
            failures.append(f"v2_decision_status:{v2_step.get('decision_status')}")
        if scenario.expected_answerability and (
            (v2_step or {}).get("answerability") != scenario.expected_answerability
        ):
            failures.append(
                f"answerability:{(v2_step or {}).get('answerability')}"
            )
        if not legacy_bypassed:
            failures.append("legacy_postprocessing_not_bypassed")
        if (terminal_result or {}).get("terminal_reason") != "default_agent_kb_v2":
            failures.append("v2_terminal_result_missing")
        if any(
            not item["has_exact_quote"]
            or not item["quote_hash_matches"]
            or not str(item["evidence_token_id"] or "").startswith("evtk_")
            or not item["ledger_token_found"]
            or not item["ledger_source_matches"]
            for item in exact_token_checks
        ):
            failures.append("exact_quote_token_chain_invalid")
        if not isinstance(evidence_token_summary, dict):
            failures.append("evidence_token_ledger_trace_missing")
        elif int(evidence_token_summary.get("minted_token_count") or 0) != len(
            answer_citations
        ):
            failures.append("evidence_token_ledger_count_mismatch")
        audit = dict((v2_step or {}).get("audit") or {})
        if audit.get("model_name") != EXPECTED_V2_MODEL or not audit.get("model_id"):
            failures.append("registry_resolved_model_mismatch")
        if audit.get("fallback_used") or audit.get("validation_status") != "valid":
            failures.append("v2_schema_validation_not_clean")
        if sum(1 for item in tool_calls if item.get("tool") == SEARCH_TOOL) != 1:
            failures.append("v2_search_call_count_not_one")
        if scenario.expected_answerability == "direct" and [
            str(item.get("task_name") or "")
            for item in llm_audits
        ] != ["general_task", "document_rag_answerability_v2"]:
            failures.append("v2_direct_llm_call_sequence_not_exact")
        passed = not failures
    return {
        "case_id": scenario.scenario_id,
        "session_id": session_id,
        "run_id": run_id,
        "tool_calls": tool_calls,
        "kb_returned": kb_returned,
        "answer_citations": answer_citations,
        "citations_subset_ok": citations_subset_ok,
        "source_state": source_state,
        "answerability": (v2_step or {}).get("answerability"),
        "decision_status": (v2_step or {}).get("decision_status"),
        "v2_finalize": v2_step,
        "terminal_result": terminal_result,
        "legacy_postprocessing_bypassed": legacy_bypassed,
        "exact_token_checks": exact_token_checks,
        "evidence_token_summary": evidence_token_summary,
        "llm_calls": llm_audits,
        "llm_call_count": len(llm_audits),
        "run_duration_ms": int(
            ((payload.get("trace") or {}).get("total_duration_ms") or 0)
            if isinstance(payload.get("trace"), dict)
            else 0
        ),
        "default_agent_kb_scope": (
            (payload.get("trace") or {}).get("default_agent_kb_scope")
            if isinstance(payload.get("trace"), dict)
            else None
        ),
        "banner_checks": banner_checks,
        "effective_doc_ids": _load_effective_doc_ids(conn),
        "warnings": list(payload.get("warnings") or []),
        "passed": passed,
        "failures": failures,
        "manual_relevance_review": [
            {
                "case_id": scenario.scenario_id,
                "citation": citation,
                "relevance": "",
                "notes": "",
                "reviewer": "",
            }
            for citation in answer_citations
        ],
    }


def _v2_hit_performance_failures(receipt: dict[str, Any]) -> list[str]:
    step = receipt.get("v2_finalize")
    if not isinstance(step, dict):
        return ["performance_v2_finalize_missing"]
    timings = dict(step.get("timings_ms") or {})
    thresholds = {
        "hybrid_retrieval_total": 3000,
        "fast_answerability": 15000,
        "host_validation_and_render": 100,
        "tool_total": 20000,
    }
    failures = [
        f"performance_{key}:{int(timings.get(key) or 0)}>{limit}"
        for key, limit in thresholds.items()
        if int(timings.get(key) or 0) > limit
    ]
    if int(timings.get("rerank") or 0) != 0:
        failures.append(f"performance_rerank:{int(timings.get('rerank') or 0)}!=0")
    run_duration_ms = int(receipt.get("run_duration_ms") or 0)
    if run_duration_ms > 30000:
        failures.append(f"performance_general_run:{run_duration_ms}>30000")
    adapter_timings = dict(
        (step.get("retrieval_meta") or {}).get("adapter_timings_ms") or {}
    )
    required_adapters = {
        "query_embedding",
        "approved_knowledge",
        "ordinary_kb",
        "document_source",
    }
    if not required_adapters.issubset(adapter_timings):
        failures.append("performance_adapter_timings_missing")
    return failures


def _performance_gate(
    scenario: SmokeScenario,
    receipts: list[dict[str, Any]],
) -> dict[str, Any]:
    v2_hit = bool(
        scenario.contract_version == "v2"
        and scenario.expected_source_state == "hit"
    )
    return {
        "enforced": v2_hit,
        "sample_count_required": 10 if v2_hit else 0,
        "sample_count_actual": len(receipts),
        "sample_count_met": len(receipts) >= 10 if v2_hit else True,
        "thresholds_ms": {
            "hybrid_retrieval_total": 3000,
            "fast_answerability": 15000,
            "rerank": 0,
            "host_validation_and_render": 100,
            "tool_total": 20000,
            "general_run": 30000,
        },
    }


def _scenario_by_id(scenario_id: str) -> SmokeScenario:
    for scenario in SCENARIOS:
        if scenario.scenario_id == scenario_id:
            return scenario
    raise SystemExit(f"unknown scenario: {scenario_id}")


def _resolve_execution_user_id(requested_user_id: str | None) -> str:
    explicit = str(requested_user_id or "").strip()
    if explicit:
        return explicit
    with get_conn() as conn:
        rows = fetch_all(
            conn,
            """SELECT user_id
               FROM users
               WHERE role='admin' AND is_active IS TRUE
               ORDER BY created_at,user_id
               LIMIT 1""",
        )
    if not rows or not str(rows[0].get("user_id") or "").strip():
        raise RuntimeError(
            "no active admin user found; pass --user-id for an identity with the intended KB scope"
        )
    return str(rows[0]["user_id"]).strip()


def execute_scenario(api_base: str, *, scenario: SmokeScenario, user_id: str, timeout: int) -> dict[str, Any]:
    session_payload = _post_json(
        api_base,
        "/chat/sessions",
        {"title": f"KB grounding smoke: {scenario.scenario_id}"},
        user_id=user_id,
        timeout=timeout,
    )
    session_id = str(session_payload.get("session_id") or session_payload.get("data", {}).get("session_id") or "")
    if not session_id:
        raise RuntimeError(f"session create missing session_id: {session_payload}")
    stream = _post_stream(
        api_base,
        f"/chat/sessions/{session_id}/messages",
        {"content": scenario.prompt, "options": {"_source": "default_agent_kb_grounding_smoke"}},
        user_id=user_id,
        timeout=timeout,
    )
    time.sleep(0.5)
    return {"session_id": session_id, "stream": stream}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run or inspect mechanical Default Agent KB grounding smoke receipts")
    parser.add_argument("--list-scenarios", action="store_true")
    parser.add_argument("--scenario", choices=[scenario.scenario_id for scenario in SCENARIOS], default="kb_hit_ppi")
    parser.add_argument("--execute", action="store_true", help="Create a real chat session before inspection")
    parser.add_argument("--session-id", help="Inspect an existing chat session")
    parser.add_argument("--api-base", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument(
        "--user-id",
        help="Execution identity. Defaults to the first active DB admin so scope matches the 49-document baseline.",
    )
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require-passed", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.list_scenarios:
        print(json.dumps([scenario.__dict__ for scenario in SCENARIOS], ensure_ascii=False, indent=2))
        return 0
    scenario = _scenario_by_id(args.scenario)
    if args.repeat < 1:
        raise SystemExit("--repeat must be >= 1")
    if args.session_id and args.repeat != 1:
        raise SystemExit("--repeat can only exceed 1 with --execute")
    session_id = args.session_id
    executions: list[dict[str, Any]] = []
    execution_user_id: str | None = None
    if args.execute:
        execution_user_id = _resolve_execution_user_id(args.user_id)
        for _index in range(args.repeat):
            executions.append(
                execute_scenario(
                    args.api_base,
                    scenario=scenario,
                    user_id=execution_user_id,
                    timeout=args.timeout,
                )
            )
    elif session_id:
        executions.append({"session_id": session_id, "stream": None})
    if not executions:
        print(json.dumps({"passed": False, "error": "session_id_required_without_execute"}, ensure_ascii=False, indent=2))
        return 2
    with get_conn() as conn:
        receipts = [
            build_receipt(
                conn,
                session_id=str(execution["session_id"]),
                scenario=scenario,
            )
            for execution in executions
        ]
    performance_gate = _performance_gate(scenario, receipts)
    if performance_gate["enforced"]:
        for receipt in receipts:
            receipt["failures"].extend(_v2_hit_performance_failures(receipt))
            if not performance_gate["sample_count_met"]:
                receipt["failures"].append(
                    f"performance_sample_count:{len(receipts)}<10"
                )
            receipt["passed"] = not receipt["failures"]
    all_passed = all(receipt.get("passed") for receipt in receipts)
    report = {
        "schema_version": (
            "yxdp2.default_agent_kb_grounding_smoke.v2"
            if scenario.contract_version == "v2"
            else "yxdp2.default_agent_kb_grounding_smoke.v1"
        ),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "scenario": scenario.__dict__,
        "execution_user_id": execution_user_id,
        "repeat": len(receipts),
        "performance_gate": performance_gate,
        "passed": all_passed,
        "receipts": receipts,
        "streams": [execution.get("stream") for execution in executions],
    }
    if len(receipts) == 1:
        report["receipt"] = receipts[0]
        report["stream"] = executions[0].get("stream")
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if (all_passed or not args.require_passed) else 1


if __name__ == "__main__":
    raise SystemExit(main())
