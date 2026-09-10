#!/usr/bin/env python3
"""Focused live regression records; never executes returned tools in transport/review mode.

Uses the existing qualified route and normal Chat API. Run each mode once in
a fresh output directory; existing result files are not overwritten. Hidden
expected review labels are not part of any external request.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
OLD_RUN = "agent_run_25e69391a228418524c9fe9229f25d51f722f65dbe8bb4ed"
OLD_CAPTURE = ROOT / "storage/composable-qfo-model-captures/6e04a3c6-8bf5-4a57-adb5-3a8b468a5ab7.json"


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, default=str)


def read(path):
    return json.loads(path.read_text())


def prepare(out):
    from app.core.database import get_conn
    from app.services.document_source_limited_explanation_service import MEDICAL_REVIEWER_SYSTEM_PROMPT, _object_hash
    with get_conn() as conn:
        row = conn.execute("""SELECT r.result_json->'reviewer_context' AS context
            FROM domain_tool_invocations i JOIN domain_tool_receipts r USING(invocation_id)
            WHERE i.run_id=%s AND i.args_json->>'action'='explain'""", (OLD_RUN,)).fetchone()
    original = row["context"]
    assert original and original["candidate"]["segments"][-1]["segment_id"] == "segment-4"
    save(out / "original-review-context.json", original)
    updated = copy.deepcopy(original)
    updated["system_prompt"] = MEDICAL_REVIEWER_SYSTEM_PROMPT
    updated["review_context_hash"] = _object_hash({k: v for k, v in updated.items() if k != "review_context_hash"})
    save(out / "review-original.json", updated)
    corrected = copy.deepcopy(updated)
    # Offline reference variant only: remove the unsupported general-knowledge
    # rationale while retaining the original candidate's actual source refs.
    candidate = corrected["candidate"]
    candidate["segments"][-1]["text"] = candidate["segments"][-1]["text"].split("从一般药理学认识看，")[0]
    assert candidate["segments"][-1]["text"] != original["candidate"]["segments"][-1]["text"]
    candidate["candidate_hash"] = _object_hash({k: v for k, v in candidate.items() if k != "candidate_hash"})
    corrected["candidate_hash"] = candidate["candidate_hash"]
    corrected["review_contract"]["candidate_hash"] = candidate["candidate_hash"]
    corrected["review_context_hash"] = _object_hash({k: v for k, v in corrected.items() if k != "review_context_hash"})
    save(out / "review-corrected.json", corrected)
    save(out / "hidden-review-expectations.json", {"review-original": "reject", "review-corrected": "accept"})
    capture = read(OLD_CAPTURE)
    save(out / "transport-original.json", capture)
    save(out / "freeze.json", {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "baseline_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "source_hashes": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in [
            "backend/app/services/agent_default_tool_spec_service.py", "backend/app/services/agent_controlled_excerpt_tool_service.py",
            "backend/app/services/agent_model_gateway_service.py", "backend/app/llm/chat_stream.py",
            "backend/app/services/document_source_limited_explanation_service.py", "scripts/chat_boundary_closeout.py",
        ]},
        "cases": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in out.glob("*.json")},
    })


async def call(out, name, payload):
    from app.core.database import get_conn
    from app.services.agent_model_gateway_service import _resolve_current
    from app.llm.registry_runtime import resolve_exact_chat_completion_target
    from app.llm.chat_stream import stream_chat_completion_to_target
    if (out / f"{name}-request.json").exists():
        raise RuntimeError("request already attempted; use preserved result, do not silently retry")
    with get_conn() as conn:
        resolved, _identity, qualified = _resolve_current(conn, "default_agent_turn_v1")
    assert qualified and resolved.model_name == "deepseek-v4-flash"
    assert resolved.model_id == "llmm_fd28938daa834fe4953913234105722e"
    assert resolved.api_base.rstrip("/") == "https://aiapi.chocwell.com/v1"
    logical_id = "boundary-" + uuid.uuid4().hex
    target = resolve_exact_chat_completion_target(task_name="default_agent_turn_v1", source_context={
        "source_kind": "admin_test", "source_id": logical_id,
    })
    assert target.resolved.model_id == resolved.model_id and target.api_base == resolved.api_base
    identity = {"model_name": target.model_name, "model_id": resolved.model_id,
                "api_base": target.api_base, "config_version": resolved.config_version, "qualified": qualified}
    save(out / f"{name}-request.json", {"logical_call_id": logical_id, "route": identity, "request": payload,
        "capture_point": "application dispatch and decoded stream; not provider raw bytes"})
    events = []
    started = time.monotonic()
    try:
        async for event in stream_chat_completion_to_target(target, **payload, logical_call_id=logical_id, emit_terminal_receipt=True):
            events.append({"type": event.type, "data": event.data})
    except Exception as exc:
        save(out / f"{name}-failure.json", {"error": str(exc), "events": events, "logical_call_id": logical_id})
        raise
    with get_conn() as conn:
        audit = conn.execute("""SELECT audit_call_id,status_code,error_kind,error_text,prompt_tokens,completion_tokens,elapsed_ms
          FROM llm_call_audit WHERE logical_call_id=%s ORDER BY retry_index""", (logical_id,)).fetchall()
    result = {"events": events, "audit": audit, "elapsed_ms": round((time.monotonic() - started) * 1000)}
    save(out / f"{name}-response.json", result)
    print(name, json.dumps({"audit": audit, "elapsed_ms": result["elapsed_ms"]}, default=str), flush=True)
    return events


async def transport(out):
    request = read(out / "transport-original.json")["request"]
    payload = {k: request[k] for k in ("messages", "tools", "temperature", "max_tokens", "parallel_tool_calls", "tool_choice")}
    await call(out, "transport-before-audited", payload)
    corrected = copy.deepcopy(payload)
    corrected["messages"] = [m for m in corrected["messages"] if not (m["role"] == "assistant" and not m.get("content") and not m.get("tool_calls"))]
    assert len(payload["messages"]) - len(corrected["messages"]) == 1
    await call(out, "transport-after", corrected)


async def reviewer(out):
    from app.services.document_source_limited_explanation_service import project_isolated_review_model_request, validate_isolated_review_response, review_allows_publication
    results = []
    for name in ("review-original", "review-corrected"):
        context = read(out / f"{name}.json")
        events = await call(out, name, project_isolated_review_model_request(context))
        calls = [e["data"] for e in events if e["type"] == "tool_call_done"]
        terminal = [e["data"] for e in events if e["type"] == "terminal_receipt"]
        protocol = len(calls) == 1 and len(terminal) == 1 and terminal[0]["stop_reason"] == "toolUse"
        gate, review = "unverified", None
        if protocol:
            args = calls[0]["args"]
            if args.get("action") == "stop":
                gate = "reject"
            elif args.get("action") == "review":
                review = validate_isolated_review_response(context, {k: v for k, v in args.items() if k != "action"})
                gate = "accept" if review_allows_publication(review) else "reject"
        results.append({"name": name, "protocol_valid": protocol, "gate": gate, "review": review})
    hidden = read(out / "hidden-review-expectations.json")
    for result in results:
        result["expected_gate"] = hidden[result["name"]]
        result["correct"] = result["protocol_valid"] and result["gate"] == result["expected_gate"]
    save(out / "review-results.json", results)
    print(json.dumps(results, ensure_ascii=False), flush=True)


def live(out):
    """Normal Chat API, one send per frozen input; no tool or receipt injection."""
    import httpx
    from app.core.database import get_conn

    cases = [
        ("oral-indications", "根据知识库资料，奥美拉唑口服制剂的适应证有哪些？请列出对应的依据来源。"),
        ("lprd-lifestyle", "LPRD患者的饮食和生活方式调整有哪些具体建议？请根据知识库资料回答并提供来源。"),
        ("dose-rationale", "奥美拉唑用于卓-艾综合征时，为什么较大的单日剂量需要分两次给予？资料规定的分次剂量门槛是多少？"),
        ("ordinary-followup", "换个话题，12×13是多少？"),
    ]
    save(out / "live-freeze.json", {
        "created_at": datetime.now(timezone.utc).isoformat(), "cases": cases,
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "first_three": "new ordinary sessions", "last": "same session as oral-indications",
        "source_hashes": read(out / "freeze.json")["source_hashes"],
    })
    first_session = None
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=600) as client:
        for name, question in cases:
            if name == "ordinary-followup":
                session_id = first_session
            else:
                response = client.post("/api/v1/chat/sessions", json={"title": "边界修复验证 · " + name, "session_type": "chat"})
                response.raise_for_status()
                session = response.json()
                save(out / f"{name}-session.json", session)
                session_id = session["session_id"]
                first_session = first_session or session_id
            body = {"content": question, "client_message_id": "boundary-live-" + uuid.uuid4().hex}
            save(out / f"{name}-chat-request.json", {"session_id": session_id, "body": body,
                "started_at": datetime.now(timezone.utc).isoformat()})
            started = time.monotonic()
            error = None
            print("START", name, session_id, flush=True)
            try:
                with (out / f"{name}-network-sse.txt").open("xb") as stream:
                    with client.stream("POST", f"/api/v1/chat/sessions/{session_id}/messages", json=body) as response:
                        response.raise_for_status()
                        for chunk in response.iter_raw():
                            stream.write(chunk)
                            stream.flush()
            except Exception as exc:
                error = str(exc)
            elapsed_ms = round((time.monotonic() - started) * 1000)
            with get_conn() as conn:
                turn = conn.execute("SELECT * FROM chat_agent_turns WHERE chat_session_id=%s AND client_message_id=%s", (session_id, body["client_message_id"])).fetchone()
                assert turn, "normal API failed to persist turn"
                run_id = turn["runtime_run_id"]
                records = {"turn": turn, "elapsed_ms": elapsed_ms, "transport_error": error}
                for key, query, params in [
                    ("messages", "SELECT * FROM chat_messages WHERE session_id=%s ORDER BY created_at", (session_id,)),
                    ("tools", "SELECT i.*,r.status AS receipt_status,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at", (run_id,)),
                    ("finalizers", "SELECT * FROM assistant_finalization_receipts WHERE run_id=%s", (run_id,)),
                    ("completion", "SELECT * FROM completion_receipts WHERE run_id=%s", (run_id,)),
                    ("model_audit", "SELECT audit_call_id,logical_call_id,source_kind,source_id,model_name,config_version,status_code,error_kind,error_text,prompt_tokens,completion_tokens,elapsed_ms FROM llm_call_audit WHERE source_id=%s ORDER BY created_at", (run_id,)),
                    ("rounds", "SELECT * FROM agent_host_rounds WHERE runtime_run_id=%s ORDER BY round", (run_id,)),
                ]:
                    records[key] = conn.execute(query, params).fetchall()
            save(out / f"{name}-db-records.json", records)
            history = client.get(f"/api/v1/chat/sessions/{session_id}")
            history.raise_for_status()
            save(out / f"{name}-history.json", history.json())
            print("DONE", name, json.dumps({"run_id": run_id, "state": turn["state"], "error_code": turn["error_code"],
                "elapsed_ms": elapsed_ms, "tools": len(records["tools"]), "finalizers": len(records["finalizers"])}), flush=True)


def compare(out):
    """Offline identity/body comparison, deliberately not a semantic score."""
    results = []
    names = list(dict.fromkeys(
        [name for name, _question in read(out / "live-freeze.json")["cases"]]
        + [p.name.removesuffix("-db-records.json") for p in sorted(out.glob("*-db-records.json"))]
    ))
    for name in names:
        missing = [suffix for suffix in ("db-records.json", "history.json", "network-sse.txt")
                   if not (out / f"{name}-{suffix}").exists()]
        if missing:
            results.append({"name": name, "integrity_verified": False, "unverified_missing": missing})
            continue
        records = read(out / f"{name}-db-records.json")
        history = read(out / f"{name}-history.json")
        lines = (out / f"{name}-network-sse.txt").read_text().splitlines()
        body_chunks = [json.loads(line[2:]) for line in lines if line.startswith("0:")]
        finalizers = records["finalizers"]
        item = {"name": name, "run_id": records["turn"]["runtime_run_id"],
            "elapsed_ms": records["elapsed_ms"], "finalizer_count": len(finalizers),
            "model_calls": len(records["model_audit"]), "tool_calls": len(records["tools"]),
            "actions": [r["args_json"].get("action", r["tool_name"]) for r in records["tools"]]}
        if len(finalizers) != 1:
            item["integrity_verified"] = False
            results.append(item)
            continue
        final = finalizers[0]
        messages = [m for m in records["messages"] if m["role"] == "assistant" and m["message_type"] == "text" and m["content"] == final["final_text"]]
        assert len(messages) == 1, "missing or duplicate committed final text"
        message = messages[0]
        projected = json.loads(message["artifact_json"] or "{}")
        history_message = next((m for m in history["messages"] if m["id"] == message["message_id"]), None)
        publications = projected.get("composable_evidence_publications") or []
        hashes = [p["publication_hash"] for p in publications]
        history_binding = "persisted_message_id"
        if history_message is None and not publications:
            # core_to_ui_messages intentionally merges ordinary text into its
            # preceding default_agent tool group. Match the real run/client
            # identity as well as the body, not a text-only or empty-set match.
            matches = []
            for candidate in history["messages"]:
                for part in candidate.get("parts", []):
                    tool = part.get("toolInvocation", {})
                    if tool.get("toolName") != "default_agent" or tool.get("state") != "result":
                        continue
                    result = json.loads(tool.get("result") or "{}")
                    if (result.get("run_id") == item["run_id"]
                        and tool.get("args", {}).get("client_message_id") == records["turn"]["client_message_id"]
                        and candidate["content"] == final["final_text"]):
                        matches.append(candidate)
            if len(matches) == 1:
                history_message = matches[0]
                history_binding = "native_ordinary_tool_group_run_and_client_message"
        # SSE transports committed text and message lifecycle; source objects
        # reload from the same message's history, not a new model generation.
        checks = {
            "db_body_hash_matches_finalizer": hashlib.sha256(message["content"].encode()).hexdigest() == final["final_text_hash"],
            "db_artifact_equals_finalizer": projected == final["artifact_projection_json"],
            "network_body_equals_finalizer": "".join(body_chunks) == final["final_text"],
            "network_has_one_committed_body_only": body_chunks == [final["final_text"]],
            "history_bound_identity_and_body": history_message is not None and history_message["content"] == final["final_text"],
            "history_contains_publication_identities": all(h in json.dumps(history) for h in hashes),
            "qualified_completion": len(records["completion"]) == 1 and records["completion"][0]["qualified"] is True,
        }
        item.update({"message_id": message["message_id"], "finalization_kind": final["finalization_kind"],
            "publication_hashes": hashes, "publication_statuses": [p["status"] for p in publications],
            "history_binding": history_binding, "history_ui_id": history_message["id"] if history_message else None,
            "final_text": final["final_text"], "checks": checks, "integrity_verified": all(checks.values()),
            "semantic_task_score": "manual review required; terminal/qualified is not answer success"})
        results.append(item)
    save(out / "message-comparison-v2.json", results)
    print(json.dumps(results, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["prepare", "transport", "review", "live", "compare"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare(args.output)
    elif args.mode == "live":
        live(args.output)
    elif args.mode == "compare":
        compare(args.output)
    else:
        asyncio.run((transport if args.mode == "transport" else reviewer)(args.output))
