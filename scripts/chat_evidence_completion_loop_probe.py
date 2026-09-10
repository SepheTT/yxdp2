#!/usr/bin/env python3
"""Two focused E-controlled native ordinary Chat cases; no external model.

Reuses existing isolated infrastructure/build/ingest/message-evidence helpers.
The local provider deliberately emits a partial first draft and full revision.
Its verdicts prove plumbing, NOT independent semantic/medical quality. It never
changes Query ranking, creates tool receipts or registers a publication itself.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

import default_agent_bounded_reading_e_controlled as bounded
import default_agent_controlled_excerpt_e_probe as native
import default_agent_controlled_excerpt_e_real as real
import qfo_e_controlled_probe as infra

ROOT = Path(__file__).resolve().parents[1]
PORTS = dict(bounded.PORTS)
FIRST = "登记受理：报修申请需要提交设备编号和联系人电话。"
SECOND = "紧急联络：闭馆之后，请到西门接待台提交回执。"
VERSION = "default-agent-controlled-excerpt-tool/v18"


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, default=str)


def decision(payload):
    messages = payload.get("messages", [])
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        try:
            value = json.loads(message.get("content", ""))
        except (ValueError, TypeError):
            continue
        if str(value.get("schema_version", "")).startswith("default-agent-composable-completion-preflight/"):
            return {"action": "completion_review", "completion_token": value["completion_token"],
                    "evidence_requirement": "publication_only"}
        if str(value.get("schema_version", "")).startswith("document-source-limited-explanation-review-context/"):
            candidate = value["candidate"]
            complete = "闭馆后" not in value["question"] or len(candidate["segments"]) == 2
            return {"action": "review", "candidate_hash": value["candidate_hash"],
                    "evidence_hash": value["review_contract"]["evidence_hash"],
                    "support_assessment": "complete", "task_completeness": "complete" if complete else "partial",
                    "applicability_boundary": "within_source_scope",
                    "segment_reviews": [{"segment_id": s["segment_id"], "verdict": "supported",
                                         "evidence_refs": s["evidence_unit_refs"]} for s in candidate["segments"]]}
    results = bounded._visible_tool_results(payload)
    latest = results[-1] if results else {}
    if latest.get("local_completion"):
        return "已完成资料核对，请查看附带来源的结果。"
    phase = latest.get("phase")
    if not phase:
        return {"action": "query", "query_text": "登记受理"}
    units = latest.get("units", [])
    first = next((u for u in units if FIRST in u.get("text", "")), None)
    if phase == "query":
        if first is None:
            raise RuntimeError("controlled_first_source_not_in_real_query")
        return {"action": "explain", "explanation_segments": [{"text": FIRST, "evidence_refs": [first["unit_ref"]]}]}
    if phase == "review_rejected":
        return {"action": "find", "literal_keyword": "紧急联络", "evidence_gap": "缺闭馆后的办理地点"}
    if phase == "find":
        match = next((m for m in latest.get("matches", []) if m.get("read_ref") and m.get("read_required") is not False), None)
        if match is None:
            raise RuntimeError("controlled_find_did_not_issue_unread_ref")
        return {"action": "read", "read_ref": match["read_ref"], "evidence_gap": "取得闭馆办理的完整规定"}
    if phase == "read":
        second = next((u for u in units if SECOND in u.get("text", "")), None)
        if first is None or second is None:
            raise RuntimeError("controlled_read_did_not_deliver_both_full_units")
        return {"action": "revise", "base_candidate_hash": latest["revision_guidance"]["base_candidate_hash"],
                "explanation_segments": [{"text": FIRST, "evidence_refs": [first["unit_ref"]]},
                                         {"text": SECOND, "evidence_refs": [second["unit_ref"]]}]}
    raise RuntimeError("unexpected_controlled_phase:" + str(phase))


def provider(port, out):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, body, content_type="application/json"):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.respond(b'{"status":"ok","data":[{"id":"bounded-controlled-local"}]}')

        def do_POST(self):
            identity = uuid.uuid4().hex
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            save(out / (identity + "-request.json"), {"capture_point": "local controlled provider decoded HTTP body",
                 "at": datetime.now(timezone.utc).isoformat(), "path": self.path, "request": payload})
            if self.path.endswith("/embeddings"):
                values = payload["input"] if isinstance(payload["input"], list) else [payload["input"]]
                result = {"object": "list", "model": "bounded-controlled-embedding", "data": [
                    {"object": "embedding", "index": i, "embedding": [1.0] + [0.0]*31} for i in range(len(values))],
                    "usage": {"prompt_tokens": 1, "total_tokens": 1}}
                self.respond(json.dumps(result).encode())
                return
            if not payload.get("tools"):
                response = "隔离闭环验证"
            else:
                try:
                    response = decision(payload)
                except Exception as exc:
                    save(out / (identity + "-failure.json"), {"error": str(exc)})
                    self.send_error(500, "controlled_case_failed")
                    return
            save(out / (identity + "-response.json"), {"response": response, "synthetic_usage": True})
            if isinstance(response, str):
                message = {"role": "assistant", "content": response}
                reason = "stop"
            else:
                message = {"role": "assistant", "tool_calls": [{"index": 0, "id": "call-"+identity,
                    "type": "function", "function": {"name": "document_source_quote", "arguments": json.dumps(response, ensure_ascii=False)}}]}
                reason = "tool_calls"
            base = {"id": identity, "created": int(time.time()), "model": "bounded-controlled-local"}
            usage = {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}
            if payload.get("stream"):
                parts = [{**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": message, "finish_reason": None}]},
                         {**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": reason}], "usage": usage}]
                self.respond(b"".join(b"data: "+json.dumps(p, ensure_ascii=False).encode()+b"\n\n" for p in parts)+b"data: [DONE]\n\n", "text/event-stream")
            else:
                self.respond(json.dumps({**base, "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": reason}], "usage": usage}, ensure_ascii=False).encode())
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def verify_chain(chain, *, repair, out):
    tools = [i for i in chain["tool_invocations"] if i["args_json"].get("action") != "completion_review"]
    actions = [i["args_json"]["action"] for i in tools]
    expected = ["query", "explain", "review", "find", "read", "revise", "review"] if repair else ["query", "explain", "review"]
    publication = tools[-1]["result_json"]["publication_result"]["publication"]
    message = chain["message"]
    finalizer = chain["finalizer"]
    history = chain["history_message"]
    # Compare final text and publication identities, not a status named success.
    checks = {
        "actions": actions == expected,
        "current_tool_contract_receipts": all(t["result_json"]["contract_version"] == VERSION for t in tools),
        "published": publication["status"] == "published",
        "same_db_finalizer_text": message["content"] == finalizer["final_text"],
        "same_db_sse_text": message["content"] == chain["sse_text_delta"],
        "same_history_text": message["content"] == history.get("content"),
        "artifact_has_publication": publication["publication_hash"] in json.dumps(message["artifact_json"]),
        "finalizer_has_publication": publication["publication_hash"] in json.dumps(finalizer["artifact_projection_json"]),
        "history_has_publication": publication["publication_hash"] in json.dumps(history),
        "first_full_text_in_final": FIRST in message["content"],
    }
    if repair:
        query = tools[0]["result_json"]
        read = tools[4]["result_json"]
        checks.update(
            target_absent_from_first_query=SECOND not in json.dumps(query.get("units"), ensure_ascii=False),
            original_ref_preserved=set(u["unit_ref"] for u in query["units"]).issubset(set(u["unit_ref"] for u in read["units"])),
            no_early_candidate_publication=all("publication_result" not in t["result_json"] for t in tools[:-1]),
            full_new_candidate_reviewed=tools[5]["result_json"]["candidate"]["candidate_hash"] == tools[6]["args_json"]["candidate_hash"],
            second_full_text_in_final=SECOND in message["content"],
        )
        requests = [json.loads(p.read_text())["request"] for p in (out / "provider").glob("*-request.json")]
        checks["read_full_units_reached_provider_before_revision"] = any(
            any(r.get("phase") == "read" and FIRST in json.dumps(r.get("units"), ensure_ascii=False)
                and SECOND in json.dumps(r.get("units"), ensure_ascii=False) for r in bounded._visible_tool_results(p))
            for p in requests)
    return {"classification": "E-controlled; deterministic decisions and verdicts, not model quality", "checks": checks,
            "run_id": chain["turn"]["runtime_run_id"], "message_id": message["message_id"], "actions": actions}


def run(out, *, fixture_paragraphs=None, cases=None, verifier=None, provider_entrypoint=None):
    out.mkdir(parents=True, exist_ok=False)
    for name in ("logs", "api", "database", "turns", "ingest", "provider", "model/main", "model/title"):
        (out / name).mkdir(parents=True)
    if not all(infra._port_free(p) for p in PORTS.values()):
        raise RuntimeError("isolated_port_in_use")
    work = Path(tempfile.mkdtemp(prefix="yxdp2-completion-loop."))
    container = "yxdp2-completion-loop-" + uuid.uuid4().hex[:10]
    tag = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    processes, handles = [], []
    env = os.environ.copy()
    pinned_node = Path("/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin")
    if (pinned_node / "node").exists():
        env["PATH"] = str(pinned_node) + ":" + env["PATH"]
    native.PORTS.update(PORTS); real.PORTS.update(PORTS); infra.PORTS.update(PORTS)
    def start(command, name, cwd=None):
        p, h = native._start_process(command, cwd=cwd, env=env, log_path=out / "logs" / name)
        processes.append(p); handles.append(h)
        return p
    try:
        real.PACK = out
        # Neutral background avoids making the controlled short-path fixture
        # depend on arbitrary tie-breaking among 60 identical lexical hits.
        # Query output and ranking remain entirely production-owned.
        paragraphs = [FIRST] + [f"工作日巡检说明第{i}项：巡检人员检查走廊照明和窗户状态，巡检记录按日期归档，档案柜由白班人员管理。" for i in range(1, 60)]
        paragraphs += [SECOND, "西门接待台只受理闭馆后提交的回执，不代替设备维修。"]
        if fixture_paragraphs is not None:
            paragraphs = fixture_paragraphs
        (out / "fixture.txt").write_text("\n\n".join(paragraphs)+"\n", encoding="utf-8")
        pg = work / "postgres"
        subprocess.run(["/opt/homebrew/bin/initdb", "-D", str(pg), "--auth=trust", "--username=postgres", "--no-locale", "--encoding=UTF8"], check=True, stdout=subprocess.DEVNULL)
        start(["/opt/homebrew/bin/postgres", "-D", str(pg), "-h", "127.0.0.1", "-p", str(PORTS["postgres"])], "postgres.log")
        start(["/opt/homebrew/bin/redis-server", "--bind", "127.0.0.1", "--port", str(PORTS["redis"]), "--save", "", "--appendonly", "no", "--dir", str(work)], "redis.log")
        start(["docker", "run", "--rm", "--name", container, "-p", f"127.0.0.1:{PORTS['qdrant_http']}:6333", "-p", f"127.0.0.1:{PORTS['qdrant_grpc']}:6334", "-v", f"{work / 'qdrant'}:/qdrant/storage", "qdrant/qdrant:v1.11.0"], "qdrant.log")
        start([sys.executable, str(provider_entrypoint or __file__), "provider", "--output", str(out / "provider")], "provider.log", ROOT)
        infra._wait_http(f"http://127.0.0.1:{PORTS['provider']}/health", 30)
        infra._wait_http(f"http://127.0.0.1:{PORTS['qdrant_http']}/healthz", 60)
        subprocess.run(["/opt/homebrew/bin/createdb", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres", "completion_loop"], check=True)
        storage = work / "storage"; storage.mkdir()
        env.update({
            "PYTHONPATH": str(ROOT / "backend"), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
            "PG_DSN": f"postgresql://postgres@127.0.0.1:{PORTS['postgres']}/completion_loop", "REDIS_URL": f"redis://127.0.0.1:{PORTS['redis']}/0",
            "QDRANT_URL": f"http://127.0.0.1:{PORTS['qdrant_http']}", "QDRANT_COLLECTION": "completion_"+tag.replace("-", "_"), "VECTOR_BACKEND": "qdrant",
            "EMBEDDING_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1", "EMBEDDING_API_KEY": "local-fixture-only",
            "EMBEDDING_MODEL_NAME": "bounded-controlled-embedding", "EMBEDDING_MODEL_REVISION": "fixed-v1", "EMBEDDING_DIM": "32",
            "LLM_ENABLED": "true", "LLM_MOCK_MODE": "false", "LLM_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1", "LLM_API_KEY": "local-fixture-only",
            "LLM_MODEL_NAME": "bounded-controlled-local", "CHAT_AVAILABLE_MODELS": "bounded-controlled-local", "MODEL_REGISTRY_ENABLED": "true",
            "SETTINGS_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode(), "AUTH_DEBUG_MODE": "true", "INITIAL_ADMIN_PASSWORD": "isolated-fixture-only",
            "FEATURE_CHAT": "true", "FEATURE_CHAT_ARTIFACTS": "true", "DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED": "true",
            "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true", "DOCUMENT_IR_UNIFIED_INGEST_MODE": "active", "RERANKER_ENABLED": "false", "FEATURE_LINEAR_RAG": "false",
            "KNOWLEDGE_DOCUMENT_VISUAL_POLICY": "disabled", "KNOWLEDGE_DOCUMENT_VISUAL_MODE": "off",
            "DOCUMENT_SOURCE_QUOTE_RETRIEVAL_STRATEGY": "existing_kb", "DOCUMENT_SOURCE_QUOTE_SEMANTIC_EXTERNAL_AUTHORIZED": "false",
            "STORAGE_ROOT": str(storage), "EXTERNAL_ARTIFACT_ROOT": str(storage / "external"), "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(storage / "projections"),
            "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": str(storage / "annotations"), "AGENT_RUNTIME_ENABLED": "true", "AGENT_RUNTIME_NODE_URL": f"http://127.0.0.1:{PORTS['node']}",
            "AGENT_RUNTIME_NODE_SERVICE_TOKEN": native.SERVICE_TOKEN, "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": native.PYTHON_TOKEN,
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY": native.GRANT_KEY, "AGENT_RUNTIME_PG_SCHEMA": "agent_completion_"+tag.replace("-", "_"),
            "AGENT_RUNTIME_RECONCILE_INTERVAL_MS": "1000", "YXDP2_GIT_COMMIT": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "AGENT_MODEL_EVALUATION_CAPTURE_DIR": str(out / "model/main"), "LLM_EVALUATION_CAPTURE_DIR": str(out / "model/title"),
        })
        os.environ.update(env)
        from app.core.config import get_settings
        get_settings.cache_clear()
        save(out / "isolation.json", {"ports": PORTS, "work": str(work), "container": container, "storage": str(storage),
             "external_model_requests": 0, "head": env["YXDP2_GIT_COMMIT"], "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
        shutil.copy2(__file__, out / "runner-at-execution.py")
        if provider_entrypoint:
            shutil.copy2(provider_entrypoint, out / "provider-at-execution.py")
        agent_root = native._build_runtime(ROOT, work, out)
        for function, args in ((native._start_backend, (ROOT, env, out, "completion")), (native._start_node, (agent_root, env, out, "completion"))):
            p, h = function(*args); processes.append(p); handles.append(h)
        start([sys.executable, "-m", "arq", "app.worker.WorkerSettings"], "worker.log", ROOT / "backend")
        native._qualify_isolated_model(out)  # Local deterministic fixture, never E-real qualification.
        real._ingest_txt(out, tag, {"document_key": "completion", "path": "fixture.txt", "title": "维修受理说明.txt"})
        results = []
        for name, question in (cases or (("direct", "登记受理需要提供什么？请根据资料回答。"),
                               ("repair", "请说明登记受理需要的材料，以及闭馆后在哪里提交回执。"))):
            status, raw = native._http("POST", f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions", {"title": name, "session_type": "chat"})
            assert status == 200, raw
            session = json.loads(raw)["session_id"]
            save(out / f"{name}-request.json", {"session_id": session, "question": question, "ordinary_chat": True, "enrollment": None})
            result = real._send_turn(out, session_id=session, run_tag=tag, label=name, content=question)
            if not result["ok"]:
                raise RuntimeError(json.dumps(result))
            save(out / f"{name}-runtime-snapshot.json", bounded._runtime_snapshot(
                client_message_id=result["chain"]["client_message_id"], schema=env["AGENT_RUNTIME_PG_SCHEMA"]))
            checks = (verifier(result["chain"], name=name, out=out) if verifier
                      else verify_chain(result["chain"], repair=name == "repair", out=out))
            save(out / f"{name}-checks.json", checks); results.append(checks)
            print(json.dumps(checks, ensure_ascii=False), flush=True)
            if not all(checks["checks"].values()):
                raise RuntimeError("controlled_chain_checks_failed:"+name)
        save(out / "summary.json", {"results": results, "external_model_requests": 0})
    except Exception as exc:
        save(out / "failure.json", {"error": str(exc), "type": type(exc).__name__, "at": datetime.now(timezone.utc).isoformat()})
        raise
    finally:
        for p in reversed(processes):
            if p.poll() is None:
                p.terminate()
        for p in reversed(processes):
            try:
                p.wait(timeout=12)
            except subprocess.TimeoutExpired:
                p.kill(); p.wait(timeout=5)
        subprocess.run(["docker", "stop", container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for h in handles:
            h.close()
        # Deliberately preserve temporary isolated data on failure for diagnosis.
        # No doctor-service process or existing storage is stopped/removed.
        print("EVIDENCE", str(out), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("mode", choices=["run", "provider"])
    parser.add_argument("--output", type=Path, required=True); args = parser.parse_args()
    if args.mode == "provider":
        provider(PORTS["provider"], args.output)
    else:
        run(args.output.resolve())
