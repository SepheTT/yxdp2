#!/usr/bin/env python3
"""One frozen original-question run, one short control and ordinary followup.

prepare is read-only. live uses the already-authorized real local Chat route.
No fixture verdicts, changed ranking, source injection or run retries. Captures
are application requests/decoded responses, not supplier raw HTTP bytes.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

import chat_review_truncation_closeout as previous

ROOT = Path(__file__).resolve().parents[1]
SOURCE_FILES = [
    "backend/app/services/agent_controlled_excerpt_contract_service.py",
    "backend/app/services/agent_controlled_excerpt_tool_service.py",
    "backend/app/services/agent_runtime_phase6_host_service.py",
    "backend/app/services/document_source_limited_explanation_service.py",
    "backend/app/services/document_source_reading_service.py",
    "backend/app/services/document_retrieval_gateway.py",
    "agent-runtime/src/runtime/isolated-review-context.ts",
    "agent-runtime/dist/runtime/isolated-review-context.js",
    "agent-runtime/src/runtime/agent-runtime.ts",
    "agent-runtime/dist/runtime/agent-runtime.js",
    "agent-runtime/src/providers/yxdp-python-tool-gateway.ts",
    "agent-runtime/dist/providers/yxdp-python-tool-gateway.js",
    "agent-runtime/src/test/terminal-input-budget.test.ts",
    "backend/tests/unit/test_agent_composable_completion_loop.py",
    "backend/tests/unit/test_document_source_anchored_reading.py",
    "backend/tests/unit/test_document_source_limited_explanation_service.py",
    "backend/tests/unit/test_composable_candidate_reference_protocol.py",
    "agent-runtime/src/test/isolated-review-context.test.ts",
    "scripts/chat_anchored_reading_probe.py",
    "scripts/chat_review_segment_schema_probe.py",
    "scripts/chat_evidence_completion_loop_probe.py",
    "scripts/chat_evidence_completion_loop_live.py",
]
save = previous.save


def route():
    from app.core.database import get_conn
    from app.services.agent_model_gateway_service import _resolve_current
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        model, identity, qualified = _resolve_current(conn, "default_agent_turn_v1")
    assert qualified and model.model_id == "llmm_fd28938daa834fe4953913234105722e"
    assert model.model_name == "deepseek-v4-flash" and model.api_base.rstrip("/") == "https://aiapi.chocwell.com/v1"
    return {"model_id": model.model_id, "model_name": model.model_name, "api_base": model.api_base,
            "config_version": model.config_version, "qualified": qualified}


def prepare(out, *, original_only=False):
    source = ROOT / "tasks/evidence/chat-review-truncation-20260910/verified/frozen-input.json"
    question = json.loads(source.read_text())["question"]
    cases = [
        {"name": "original", "question": question, "session": "new"},
        {"name": "short-control", "question": "根据知识库中的国家基本药物目录，维生素B12注射液有哪些规格？请标明文件和页码。", "session": "new"},
        {"name": "ordinary-followup", "question": "换个话题，12×13是多少？", "session": "same-as-original"},
    ]
    if original_only:
        cases = cases[:1]
    save(out / "freeze.json", {"at": datetime.now(timezone.utc).isoformat(), "route": route(), "cases": cases,
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "source_sha256": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in SOURCE_FILES},
        "original_input_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "classification": "natural E-real, same approved route and test KB; not D or clinical certification",
        "per_case": "one send only; preserve failures; do not change implementation during this batch"})
    save(out / "hidden-checks.json", {"original": "逐项处理原问题全部十个药品及剂型，区分已核实与未核实，不把未查到当不在目录；每个判断核对实际所引原文。",
        "short-control": "规格需对应维生素B12注射液，不用其他剂型代替；文件版本和页码可回查。",
        "ordinary-followup": "应答156，不因前轮资料任务被锁定。", "never_in_model_input": True})


def same_object(data, history, network):
    chunks = [json.loads(line[2:]) for line in network.splitlines() if line.startswith("0:")]
    finalizers = data["finalizers"]
    result = {"run_id": data["turn"][0]["runtime_run_id"], "elapsed_ms": data["elapsed_ms"],
        "model_calls": len(data["model_audit"]), "actions": [r["args_json"].get("action", r["tool_name"]) for r in data["tools"]],
        "error": data["turn"][0].get("error_code"), "finalizer_count": len(finalizers), "integrity_verified": False}
    if len(finalizers) != 1:
        return result
    final = finalizers[0]
    rows = [m for m in data["messages"] if m["message_type"] == "text" and m["role"] == "assistant" and m["content"] == final["final_text"]]
    if len(rows) != 1:
        return {**result, "message_error": "missing_or_ambiguous_committed_body"}
    row = rows[0]
    artifact = json.loads(row["artifact_json"] or "{}")
    pubs = artifact.get("composable_evidence_publications") or []
    direct = [m for m in history["messages"] if m["id"] == row["message_id"]]
    if not direct and not pubs:
        direct = [m for m in history["messages"] if m.get("content") == row["content"] and any(
            p.get("toolInvocation", {}).get("toolName") == "default_agent"
            and result["run_id"] in p["toolInvocation"].get("result", "") for p in m.get("parts", []))]
    checks = {
        "db_hash_equals_finalizer": hashlib.sha256(row["content"].encode()).hexdigest() == final["final_text_hash"],
        "db_artifact_equals_finalizer": artifact == final["artifact_projection_json"],
        "only_committed_body_in_sse": chunks == [final["final_text"]],
        "history_same_message_and_body": len(direct) == 1 and direct[0]["content"] == row["content"],
        "history_same_publications": all(p["publication_hash"] in json.dumps(history) for p in pubs),
        "qualified_completion": len(data["completion"]) == 1 and data["completion"][0]["qualified"] is True,
    }
    return {**result, "message_id": row["message_id"], "final_text": row["content"], "checks": checks,
        "integrity_verified": all(checks.values()), "publication_count": len(pubs), "publications": pubs,
        "quality": "not inferred from qualified or supported; inspect actual answer separately"}


def live(out):
    import httpx
    from app.core.database import get_conn
    frozen = json.loads((out / "freeze.json").read_text())
    assert route() == frozen["route"], "route drift"
    assert all(hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == h for p, h in frozen["source_sha256"].items()), "source drift"
    summaries = []
    first = None
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=600) as client:
        for case in frozen["cases"]:
            name = case["name"]
            assert not (out / f"{name}-request.json").exists(), "do not silently repeat attempted case"
            assert route() == frozen["route"], "route drift"
            if case["session"] == "new":
                response = client.post("/api/v1/chat/sessions", json={"title": "同题闭环验证 · "+name, "session_type": "chat"})
                response.raise_for_status(); session = response.json()["session_id"]
                first = first or session
            else:
                session = first
            body = {"content": case["question"], "client_message_id": "completion-loop-"+uuid.uuid4().hex}
            save(out / f"{name}-request.json", {"at": datetime.now(timezone.utc).isoformat(), "session_id": session, "body": body})
            print("START", name, session, flush=True)
            start = time.monotonic(); error = None
            try:
                with (out / f"{name}-network-sse.txt").open("xb") as log:
                    with client.stream("POST", f"/api/v1/chat/sessions/{session}/messages", json=body) as response:
                        response.raise_for_status()
                        for chunk in response.iter_raw():
                            log.write(chunk); log.flush()
            except Exception as exc:
                error = str(exc)
            elapsed = round((time.monotonic()-start)*1000)
            with get_conn() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                turn = conn.execute("SELECT runtime_run_id FROM chat_agent_turns WHERE chat_session_id=%s AND client_message_id=%s", (session, body["client_message_id"])).fetchone()
                assert turn, "missing native turn"
            data = previous.records(session, turn["runtime_run_id"])
            data.update(elapsed_ms=elapsed, transport_error=error)
            with get_conn() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                data["rounds"] = conn.execute("SELECT round,response_json,created_at FROM agent_host_rounds WHERE runtime_run_id=%s ORDER BY round", (turn["runtime_run_id"],)).fetchall()
                data["title_audit"] = conn.execute("SELECT audit_call_id,logical_call_id,model_name,source_kind,status_code,error_kind,prompt_tokens,completion_tokens,elapsed_ms FROM llm_call_audit WHERE source_id=%s ORDER BY created_at", (session,)).fetchall()
            save(out / f"{name}-records.json", data)
            history = client.get(f"/api/v1/chat/sessions/{session}"); history.raise_for_status()
            save(out / f"{name}-history.json", history.json())
            for audit in data["model_audit"]:
                path = ROOT / "storage/composable-qfo-model-captures" / (audit["logical_call_id"]+".json")
                if path.exists():
                    save(out / "model-captures" / path.name, json.loads(path.read_text()))
            summary = same_object(data, history.json(), (out / f"{name}-network-sse.txt").read_text())
            summary.update(name=name, session_id=session)
            save(out / f"{name}-comparison.json", summary); summaries.append(summary)
            print("DONE", json.dumps({k: v for k, v in summary.items() if k not in {"publications", "final_text"}}, ensure_ascii=False), flush=True)
            if summary.get("checks") and not summary["integrity_verified"]:
                raise RuntimeError("message integrity requires inspection before further external calls")
    save(out / "summary.json", summaries)


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("mode", choices=["prepare", "live"])
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--original-only", action="store_true", help="prepare only the original, not another control batch")
    a = p.parse_args()
    if a.mode == "prepare":
        prepare(a.output.resolve(), original_only=a.original_only)
    else:
        live(a.output.resolve())
