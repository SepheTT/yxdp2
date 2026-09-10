#!/usr/bin/env python3
"""One frozen A/B fixture, not a Chat run or a publication receipt.

prepare is offline (no settings, database, or network). run requires an explicit
batch authorization record, resolves the qualified route without fallback, and
makes exactly one attempt. Never retry a failed arm in place.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
import uuid

from app.services.document_source_limited_explanation_service import (
    _object_hash, project_isolated_review_model_request, review_allows_publication,
    validate_isolated_review_response, with_evidence_model_view,
    with_uniform_review_schema,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [
    "backend/app/llm/chat_stream.py", "backend/app/llm/output_sanitizer.py",
    "backend/app/llm/request_options.py", "backend/app/llm/registry_runtime.py",
    "backend/app/services/agent_model_gateway_service.py",
    "backend/app/services/document_source_limited_explanation_service.py",
    "backend/app/services/agent_controlled_excerpt_contract_service.py",
    "backend/app/services/agent_controlled_excerpt_tool_service.py",
    "agent-runtime/src/runtime/isolated-review-context.ts",
    "scripts/ten_drug_frozen_review_ab.py",
]
REQUEST_KEYS = ("messages", "tools", "temperature", "max_tokens", "parallel_tool_calls", "tool_choice")
ROUTE_KEYS = ("task_name", "provider_id", "model_id", "model_name", "api_base", "config_version")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_hashes():
    return {name: file_hash(ROOT / name) for name in SOURCES}


def prepare(latest: Path, out: Path):
    capture_path = latest / "model-captures/8de8a3e9-a7c6-4d58-9dff-2b12938cdaf5.json"
    capture = load(capture_path)
    request = capture["request"]
    records = load(latest / "original-records.json")
    contexts = [row["result_json"]["reviewer_context"] for row in records["tools"]
                if row.get("result_json", {}).get("phase") == "explain"]
    assert len(contexts) == 1, "ambiguous original Explain"
    authority_context = contexts[0]
    arm_a = {key: copy.deepcopy(request[key]) for key in REQUEST_KEYS if key in request}
    assert arm_a["max_tokens"] == 16384 and arm_a["temperature"] == 0
    assert arm_a["parallel_tool_calls"] is False
    expected_a = project_isolated_review_model_request(authority_context)
    assert all(arm_a[key] == value for key, value in expected_a.items()), "capture/context mismatch"
    assert len(authority_context["evidence"]["units"]) == 29
    model_context = with_evidence_model_view(authority_context)
    arm_b = {**arm_a, **project_isolated_review_model_request(model_context)}
    for key in ("tools", "temperature", "max_tokens", "parallel_tool_calls", "tool_choice"):
        assert arm_a.get(key) == arm_b.get(key), key
    assert arm_a["messages"][0] == arm_b["messages"][0], "system drift"
    body_a = json.loads(arm_a["messages"][1]["content"])
    body_b = json.loads(arm_b["messages"][1]["content"])
    original_request = load(latest / "original-request.json")
    assert body_a["question"] == original_request["body"]["content"], "original user input mismatch"
    changed = {key for key in set(body_a) | set(body_b) if body_a.get(key) != body_b.get(key)}
    assert changed == {"evidence", "review_context_hash", "evidence_model_view_binding"}, changed
    for old, new in zip(body_a["evidence"]["units"], body_b["evidence"]["units"], strict=True):
        for key in ("unit_ref", "text", "document_ref", "page_no", "locator", "source_type", "usage"):
            assert old.get(key) == new.get(key), key
        if "structural_ref" in old:
            table = old["structural_ref"]["table_context_binding"]
            assert all(new["table_semantics"].get(key) == table.get(key)
                       for key in ("display", "relation_status", "context_scope"))
    out.mkdir(parents=True, exist_ok=False)
    for arm, context, payload in (("A", authority_context, arm_a), ("B", model_context, arm_b)):
        save(out / f"{arm}-context.json", context)
        save(out / f"{arm}-request.json", payload)
    save(out / "original-request.json", original_request)
    inputs = {p.name: file_hash(p) for p in out.iterdir() if p.is_file()}
    freeze = {
        "schema_version": "ten-drug-frozen-review-ab/v1", "frozen_at": datetime.now(timezone.utc).isoformat(),
        "source_hashes": source_hashes(), "input_hashes": inputs,
        "original_capture_sha256": file_hash(capture_path), "original_capture_id": request["logical_call_id"],
        "route": {key: request[key] for key in ROUTE_KEYS},
        "single_variable": "complete evidence representation; derived view/context hashes recorded separately",
        "changed_source_input_fields": sorted(changed),
        "candidate_hash": authority_context["candidate_hash"], "authority_hash": authority_context["evidence_hash"],
        "view_binding": model_context["evidence_model_view_binding"],
        "units": 29, "source_text_bytes": sum(len(unit["text"].encode()) for unit in body_a["evidence"]["units"]),
        "evidence_bytes": {arm: len(json.dumps(body["evidence"], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
                           for arm, body in (("A", body_a), ("B", body_b))},
        "automatic_recovery": False, "maximum_attempts_per_arm": 2, "external_calls_at_freeze": 0,
        "scope": "Saved authorized evidence fixture; no new source authorization, native tool receipt, or publication is produced",
        "capture_limitation": "Historical dispatch is not final HTTP bytes; first new arm's effective transport parameters must be frozen before the other arm",
    }
    save(out / "freeze.json", freeze)
    return {key: freeze[key] for key in ("candidate_hash", "authority_hash", "units", "evidence_bytes", "external_calls_at_freeze")}


def classify(context, events):
    """Protocol acceptance and model verdict, never self-scored task completion."""
    import jsonschema
    terminal = [row["data"] for row in events if row["type"] == "terminal_receipt"]
    calls = [row["data"] for row in events if row["type"] == "tool_call_done"]
    errors = []
    if len(terminal) != 1 or terminal[0].get("stop_reason") not in {"toolUse", "stop"}:
        errors.append("review_terminal_not_complete")
    if len(terminal) != 1 or not terminal[0].get("audit_call_id"):
        errors.append("review_audit_missing")
    if any(row["type"] == "text" and str(row.get("data") or "").strip() for row in events):
        errors.append("unexpected_assistant_prose")
    host_review = None
    action = None
    if len(calls) != 1 or calls[0].get("name") != context["review_tool"]["name"]:
        errors.append("review_tool_missing_or_multiple")
    else:
        args = calls[0].get("args")
        try:
            jsonschema.validate(args, context["review_tool"]["parameters"])
            action = args["action"]
            if action == "review" and not errors:
                host_review = validate_isolated_review_response(context, {k: v for k, v in args.items() if k != "action"})
        except (ValueError, KeyError, jsonschema.ValidationError) as exc:
            # JSON/schema validation may quote source text; save only a local
            # class/path here. Full decoded tool arguments remain in capture.
            errors.append(type(exc).__name__)
    return {"terminal": terminal, "action": action, "protocol_errors": errors,
            "host_protocol_accepted": host_review is not None and not errors,
            "host_review": host_review,
            "model_verdict": ("accept" if review_allows_publication(host_review) else "reject") if host_review else None,
            "semantic_correctness": "not auto-scored; compare actual verdict and every segment/source separately",
            "publication_submitted": False, "original_question_completed": False}


def prepare_schema(base: Path, out: Path):
    """Conditional second discrimination: B's full view, schema alone changes."""
    original = load(base / "freeze.json")
    control = load(base / "B-context.json")
    changed = with_uniform_review_schema(control)
    assert all(control[k] == changed[k] for k in (
        "candidate", "candidate_hash", "evidence", "evidence_hash", "evidence_model_view",
        "evidence_model_view_binding", "system_prompt", "question", "review_execution"))
    out.mkdir(parents=True, exist_ok=False)
    for name, ctx in (("A", control), ("B", changed)):
        req = {**load(base / "B-request.json"), **project_isolated_review_model_request(ctx)}
        save(out / (name+"-context.json"), ctx); save(out / (name+"-request.json"), req)
    save(out / "original-request.json", load(base / "original-request.json"))
    save(out / "freeze.json", {**original, "source_hashes": source_hashes(),
        "frozen_at": datetime.now(timezone.utc).isoformat(),
        "input_hashes": {p.name: file_hash(p) for p in out.iterdir() if p.is_file()},
        "single_variable": "segment_reviews wire schema and derived shape marker/context hash only",
        "arm_labels": {"A": "B2: full readable view, original schema control", "B": "C1: same full readable view, uniform schema"},
        "prior_external_calls": 2, "maximum_new_calls": 2,
        "audit_adaptation": "Both arms use existing admin_test with unique fixture source_id and no fictitious run. A1/B1 audit constraint failures retained; model payload unchanged by this adaptation.",
        "parent_freeze_sha256": file_hash(base / "freeze.json"),
    })


async def run_one(out: Path, arm: str, repeat: int, authorization: Path, repeat_reason: str):
    from app.llm.chat_stream import _build_payload, stream_chat_completion_to_target
    from app.llm.registry_runtime import resolve_exact_chat_completion_target, request_hash
    # The operator supplies the user's new explicit authorization; never derive
    # this from an old capture, API key, or the task's proposed experiment.
    consent = load(authorization)
    freeze = load(out / "freeze.json")
    assert consent.get("authorized") is True and consent.get("user_message"), "batch authorization required"
    assert consent.get("freeze_sha256") == file_hash(out / "freeze.json"), "authorization scope mismatch"
    assert repeat == 1 or repeat_reason.strip(), "repeat requires a recorded unresolved discrimination reason"
    assert source_hashes() == freeze["source_hashes"], "implementation drift; do not mix arms"
    assert all(file_hash(out / name) == value for name, value in freeze["input_hashes"].items()), "frozen input drift"
    attempt = out / f"{arm}{repeat}"
    attempt.mkdir(exist_ok=False)  # A failed or interrupted attempt is never overwritten.
    logical_id = "ten-drug-review-fixture-" + uuid.uuid4().hex
    started = time.monotonic()
    save(attempt / "started.json", {"at": datetime.now(timezone.utc).isoformat(), "logical_call_id": logical_id,
        "authorization_sha256": file_hash(authorization), "arm": arm, "repeat": repeat, "repeat_reason": repeat_reason})
    target = resolve_exact_chat_completion_target(task_name=freeze["route"]["task_name"], source_context={
        "source_kind": "admin_test", "source_id": logical_id, "stage": "frozen_ab_review",
    })  # Honest fixture identity: no fictitious agent run/attempt or tool receipt.
    route = {"task_name": target.task_name, "provider_id": target.resolved.provider_id,
             "model_id": target.resolved.model_id, "model_name": target.model_name,
             "api_base": target.api_base, "config_version": target.resolved.config_version}
    assert route == freeze["route"], "qualified route drift; no fallback"
    payload = load(out / f"{arm}-request.json")
    context = load(out / f"{arm}-context.json")
    actual, _ = _build_payload(target, **payload)
    # Schema is the declared independent variable only in the conditional pair.
    # Its exact per-arm value is still frozen by input_hashes above.
    varying = {"messages", "tools"} if freeze.get("arm_labels") else {"messages"}
    common = {key: value for key, value in actual.items() if key not in varying}
    common["system"] = actual["messages"][0]
    effective_path = out / "effective-transport-freeze.json"
    if effective_path.exists():
        assert load(effective_path) == common, "effective transport settings changed"
    else:
        save(effective_path, common)
    save(attempt / "request.json", {"at": datetime.now(timezone.utc).isoformat(), "route": route,
         "payload": actual, "payload_hash": request_hash(actual),
         "capture_point": "final transport JSON object, not provider wire bytes"})
    observation = {}; events = []; failure = None
    try:
        async for event in stream_chat_completion_to_target(target, **payload, logical_call_id=logical_id,
                emit_terminal_receipt=True, capture_response_shape=True, transport_observation=observation):
            row = {"type": event.type, "data": event.data}
            events.append(row)
            # Append-only per-event files retain partial results on interruption.
            save(attempt / "events" / f"{len(events):05d}.json", row)
    except BaseException as exc:
        failure = type(exc).__name__
        raise
    finally:
        save(attempt / "observation.json", observation)
        save(attempt / "result.json", {**classify(context, events), "logical_call_id": logical_id,
            "elapsed_ms": int((time.monotonic() - started) * 1000), "exit_exception": failure,
            "external_attempts": 1, "automatic_retries": 0})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare"); prep.add_argument("--latest", type=Path, required=True); prep.add_argument("--out", type=Path, required=True)
    schema = sub.add_parser("prepare-schema"); schema.add_argument("--base", type=Path, required=True); schema.add_argument("--out", type=Path, required=True)
    run = sub.add_parser("run"); run.add_argument("--out", type=Path, required=True)
    run.add_argument("--arm", choices=("A", "B"), required=True); run.add_argument("--repeat", type=int, choices=(1, 2), default=1)
    run.add_argument("--authorization", type=Path, required=True); run.add_argument("--repeat-reason", default="")
    args = parser.parse_args()
    if args.command == "prepare":
        print(json.dumps(prepare(args.latest, args.out), ensure_ascii=False, indent=2))
    elif args.command == "prepare-schema":
        prepare_schema(args.base, args.out)
    else:
        asyncio.run(run_one(args.out, args.arm, args.repeat, args.authorization, args.repeat_reason))


if __name__ == "__main__":
    main()
