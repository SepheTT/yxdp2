#!/usr/bin/env python3
"""Focused review failure evidence, replay, and one normal Chat reproduction.

prepare is read-only against the application DB. reviewer and live make real
authorized model calls; never run them as unit tests. No retries of a saved run.
Artifacts are application captures, not raw vendor HTTP bytes or semantic scores.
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
OLD_SESSION = "6b5053db-2783-4ddf-959b-9aecade5ee7a"
OLD_RUN = "agent_run_7cfaf3f1c539cc883d14758d3a1c72ec10af2738de287065"


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, default=str)


def records(session_id, run_id):
    from app.core.database import get_conn
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        result = {}
        for key, query, args in [
            ("turn", "SELECT * FROM chat_agent_turns WHERE runtime_run_id=%s", (run_id,)),
            ("messages", "SELECT message_id,role,message_type,content,artifact_json,created_at FROM chat_messages WHERE session_id=%s ORDER BY created_at", (session_id,)),
            ("host", "SELECT runtime_run_id,attempt_id,state,current_round,runtime_counters_json,created_at,terminal_at FROM agent_host_runs WHERE runtime_run_id=%s", (run_id,)),
            ("tools", "SELECT i.invocation_id,i.attempt_id,i.tool_name,i.args_json,r.status,r.result_json,i.created_at FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at", (run_id,)),
            ("finalizers", "SELECT * FROM assistant_finalization_receipts WHERE run_id=%s", (run_id,)),
            ("completion", "SELECT * FROM completion_receipts WHERE run_id=%s", (run_id,)),
            ("model_audit", "SELECT audit_call_id,logical_call_id,model_name,config_version,status_code,error_kind,error_text,prompt_tokens,completion_tokens,elapsed_ms,created_at FROM llm_call_audit WHERE source_id=%s ORDER BY created_at", (run_id,)),
        ]:
            result[key] = conn.execute(query, args).fetchall()
        for row in result["tools"]:
            row["args_json"] = {k: v for k, v in (row["args_json"] or {}).items() if not k.startswith("_host")}
            row["result_json"] = {k: v for k, v in (row["result_json"] or {}).items() if not k.startswith("_host")}
    return result


def prepare(out):
    from app.core.database import get_conn
    from app.services.agent_model_gateway_service import _resolve_current
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        route, _identity, qualified = _resolve_current(conn, "default_agent_turn_v1")
    assert qualified and route.model_id == "llmm_fd28938daa834fe4953913234105722e"
    assert route.model_name == "deepseek-v4-flash" and route.api_base.rstrip("/") == "https://aiapi.chocwell.com/v1"
    old = records(OLD_SESSION, OLD_RUN)
    save(out / "baseline-records.json", old)
    question = next(m["content"] for m in old["messages"] if m["role"] == "user")
    save(out / "frozen-input.json", {"question": question, "original_session": OLD_SESSION,
        "original_run": OLD_RUN, "normal_live_runs": 1, "hidden_quality_reference":
        "逐项核对原问题的全部条目和剂型；不以局部匹配确认整张名单；未知不等于不在目录。来源支持和任务完成分开判断。"})
    files = subprocess.check_output(["git", "diff", "--name-only", "HEAD"], cwd=ROOT, text=True).splitlines()
    files += ["scripts/chat_review_truncation_closeout.py", "agent-runtime/src/test/review-truncation-gateway.test.ts"]
    save(out / "freeze.json", {"created_at": datetime.now(timezone.utc).isoformat(),
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "route": {"model_id": route.model_id, "model_name": route.model_name, "api_base": route.api_base,
                  "config_version": route.config_version, "qualified": qualified},
        "source_sha256": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in sorted(set(files))}})


async def reviewer(out):
    from chat_boundary_closeout import call
    from app.services.document_source_limited_explanation_service import MEDICAL_REVIEWER_SYSTEM_PROMPT, _object_hash, project_isolated_review_model_request, validate_isolated_review_response, review_allows_publication
    old = json.loads((out / "baseline-records.json").read_text())
    issued = copy.deepcopy(next(r["result_json"]["reviewer_context"] for r in old["tools"] if r["args_json"].get("action") == "explain"))
    issued["system_prompt"] = MEDICAL_REVIEWER_SYSTEM_PROMPT
    # Historical evidence replay only; no tool execution or publication.
    issued["review_context_hash"] = _object_hash({k: v for k, v in issued.items() if k != "review_context_hash"})
    save(out / "review-replay-context.json", issued)
    events = await call(out, "review-replay", project_isolated_review_model_request(issued))
    calls = [e["data"] for e in events if e["type"] == "tool_call_done"]
    terminal = [e["data"] for e in events if e["type"] == "terminal_receipt"]
    result = {"kind": "real reviewer on fixed historical evidence; NOT native end-to-end", "terminal": terminal, "accepted": False}
    if len(calls) == 1 and terminal and terminal[-1]["stop_reason"] == "toolUse":
        args = calls[0]["args"]
        if args.get("action") == "review":
            checked = validate_isolated_review_response(issued, {k: v for k, v in args.items() if k != "action"})
            result.update(review=checked, accepted=review_allows_publication(checked))
    save(out / "review-replay-result.json", result)
    print(json.dumps(result, ensure_ascii=False), flush=True)


def live(out):
    import httpx
    from app.core.database import get_conn
    frozen = json.loads((out / "freeze.json").read_text())
    for p, h in frozen["source_sha256"].items():
        assert hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == h, "source drift: " + p
    question = json.loads((out / "frozen-input.json").read_text())["question"]
    assert not (out / "live-request.json").exists(), "do not silently rerun"
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=600) as client:
        response = client.post("/api/v1/chat/sessions", json={"title": "审核截断修复 · 原问题验证", "session_type": "chat"})
        response.raise_for_status()
        session = response.json(); sid = session["session_id"]
        body = {"content": question, "client_message_id": "review-closeout-" + uuid.uuid4().hex}
        save(out / "live-request.json", {"session_id": sid, "body": body, "started_at": datetime.now(timezone.utc).isoformat()})
        print("START", sid, flush=True)
        start = time.monotonic(); error = None
        try:
            with (out / "live-network-sse.txt").open("xb") as stream:
                with client.stream("POST", f"/api/v1/chat/sessions/{sid}/messages", json=body) as response:
                    response.raise_for_status()
                    for chunk in response.iter_raw(): stream.write(chunk); stream.flush()
        except Exception as exc:
            error = str(exc)
        with get_conn() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            turn = conn.execute("SELECT runtime_run_id FROM chat_agent_turns WHERE chat_session_id=%s AND client_message_id=%s", (sid, body["client_message_id"])).fetchone()
        assert turn, "missing native turn"
        run = turn["runtime_run_id"]
        data = records(sid, run)
        data["elapsed_ms"] = round((time.monotonic() - start) * 1000)
        data["transport_error"] = error
        save(out / "live-records.json", data)
        history = client.get(f"/api/v1/chat/sessions/{sid}"); history.raise_for_status()
        save(out / "live-history.json", history.json())
        for row in data["model_audit"]:
            src = ROOT / "storage/composable-qfo-model-captures" / (row["logical_call_id"] + ".json")
            if src.exists(): save(out / "model-captures" / src.name, json.loads(src.read_text()))
        print("DONE", json.dumps({"session_id": sid, "run_id": run, "elapsed_ms": data["elapsed_ms"],
            "models": len(data["model_audit"]), "tools": len(data["tools"]), "finalizers": len(data["finalizers"]),
            "state": data["turn"][0]["state"], "error": data["turn"][0]["error_code"]}), flush=True)


def inspect(out):
    """Read only: keep the failed run's actual terminal records, not a success score."""
    from app.core.database import get_conn
    from app.services.agent_runtime_node_client import AgentRuntimeNodeClient
    from app.services.agent_runtime_chat_activity_service import project_pi_chat_activity
    data = json.loads((out / "live-records.json").read_text())
    history = json.loads((out / "live-history.json").read_text())
    turn = data["turn"][0]; run = turn["runtime_run_id"]
    node = AgentRuntimeNodeClient()
    try:
        lookup = node.lookup_run(run)
        save(out / "live-runtime-terminal.json", lookup)
        after = 0; entries = []
        while True:
            page = node.committed_messages(session_id=turn["runtime_session_id"], after_seq=after)
            entries.extend(page["items"])
            if not page.get("has_more"): break
            next_after = page["next_after_seq"]
            assert next_after > after, "non-advancing runtime cursor"
            after = next_after
        save(out / "live-runtime-tail.json", entries[-3:])
    finally:
        node.close()
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        activity = project_pi_chat_activity(conn, run_id=run, is_admin=True)
        auxiliary = conn.execute("""SELECT audit_call_id,logical_call_id,model_name,source_kind,
            status_code,error_kind,prompt_tokens,completion_tokens,elapsed_ms
            FROM llm_call_audit WHERE source_id=%s ORDER BY created_at""", (turn["chat_session_id"],)).fetchall()
    terminal = next(m for m in data["messages"] if m["message_type"] == "tool_result")
    raw_terminal = json.loads(terminal["content"])
    history_terminals = [p["toolInvocation"]["result"] for m in history["messages"] for p in m.get("parts", [])
        if p.get("type") == "tool-invocation" and p["toolInvocation"].get("state") == "result"]
    network = (out / "live-network-sse.txt").read_text()
    network_items = [json.loads(line[2:]) for line in network.splitlines() if line.startswith("a:")]
    checks = {
        "same_run_in_terminal": raw_terminal["run_id"] == run,
        "db_history_terminal_equal": terminal["content"] in history_terminals,
        "db_sse_terminal_equal": any(item.get("result") == terminal["content"] for item in network_items),
        "no_sse_answer_text": not any(line.startswith("0:") for line in network.splitlines()),
        "no_finalizer_or_completion": not data["finalizers"] and not data["completion"],
        "no_db_artifact": all(m["artifact_json"] is None for m in data["messages"]),
        "activity_failed_not_pending": activity["run_status"] == "failed" and activity["summary"]["verification"] == "not_completed",
        "runtime_terminal": lookup["engine_state"] == "terminal" and lookup["controller_active"] is False,
    }
    save(out / "message-comparison.json", {
        "kind": "failed-run consistency only; no successful publication or answer",
        "run_id": run, "db_terminal_message_id": terminal["message_id"], "checks": checks,
        "runtime_last_error": entries[-1]["message"].get("errorMessage"),
        "activity": activity, "session_auxiliary_audit": auxiliary,
        "runtime_cost_fields_are_not_billing_evidence": True,
    })
    print(json.dumps(checks, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("mode", choices=["prepare", "reviewer", "live", "inspect"])
    p.add_argument("--output", type=Path, required=True); args = p.parse_args()
    if args.mode == "reviewer": asyncio.run(reviewer(args.output))
    else: {"prepare": prepare, "live": live, "inspect": inspect}[args.mode](args.output)
