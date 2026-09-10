#!/usr/bin/env python3
"""Offline/read-only comparison of the two captured failures and current shape.

No model, mutation, repaired verdict or publication. New hypothetical review
objects are explicitly separate from the original captured context/hash.
"""
import argparse
import json
from pathlib import Path
from jsonschema import Draft202012Validator
from app.core.database import get_conn
from app.services.document_source_limited_explanation_service import build_isolated_review_context, validate_isolated_review_response
from chat_review_truncation_closeout import save


def run(before, controlled, output):
    checks = []
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        for name in ("original", "short-control"):
            data = json.loads((before / (name + "-records.json")).read_text())
            explain = next(t for t in data["tools"] if t["args_json"].get("action") == "explain")
            review = next(t["args_json"] for t in data["tools"] if t["args_json"].get("action") == "review")
            original = explain["result_json"]["reviewer_context"]
            frozen = conn.execute("SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id=%s",
                (data["turn"][0]["runtime_run_id"],)).fetchone()["frozen_target_json"]
            state = conn.execute("SELECT result_json FROM domain_tool_receipts WHERE invocation_id=%s",
                (explain["invocation_id"],)).fetchone()["result_json"]["_host_state"]
            kwargs = dict(context=frozen["composable_qfo_contract"]["document_context"], question=original["question"],
                candidate=original["candidate"], read_units=state["read_units"], revision_index=original["revision_index"],
                include_read_workset=True, tool_contract_version=original["tool_contract_version"])
            legacy = build_isolated_review_context(**kwargs, segment_bound_refs=False)
            current = build_isolated_review_context(**kwargs)
            host_error = None
            try:
                validate_isolated_review_response(current, {k:v for k,v in review.items() if k != "action"})
            except ValueError as exc:
                host_error = str(exc)
            item = {"name": name, "run_id": data["turn"][0]["runtime_run_id"], "invocation_id": explain["invocation_id"],
                "original_context_hash": original["review_context_hash"], "hypothetical_current_context_hash": current["review_context_hash"],
                "legacy_v16_full_context_restored_exactly": legacy == original,
                "old_schema_accepts_invalid_response": Draft202012Validator(original["review_tool"]["parameters"]).is_valid(review),
                "new_schema_rejects_invalid_response": not Draft202012Validator(current["review_tool"]["parameters"]).is_valid(review),
                "unchanged_host_rejects": host_error,
                "actual_candidate_unchanged": current["candidate"] == original["candidate"],
                "actual_evidence_unchanged": current["evidence"] == original["evidence"]}
            assert item["legacy_v16_full_context_restored_exactly"] and item["old_schema_accepts_invalid_response"] and item["new_schema_rejects_invalid_response"]
            assert host_error == "limited_explanation_review_invalid"
            checks.append(item)
    contexts = {}
    for path in (controlled / "turns").glob("*.json"):
        for t in json.loads(path.read_text())["tool_invocations"]:
            ctx = t["result_json"].get("reviewer_context")
            if ctx:
                contexts[ctx["candidate_hash"]] = ctx
    observed = []
    for path in (controlled / "provider").glob("*-request.json"):
        request = json.loads(path.read_text())["request"]
        for message in request.get("messages", []):
            if message.get("role") != "user":
                continue
            try:
                value = json.loads(message.get("content", ""))
            except (ValueError, TypeError):
                continue
            if str(value.get("schema_version", "")).startswith("document-source-limited-explanation-review-context/"):
                ctx = contexts[value["candidate_hash"]]
                schema = next(t["function"]["parameters"] for t in request["tools"] if t["function"]["name"] == "document_source_quote")
                observed.append({"request_file": path.name, "candidate_hash": value["candidate_hash"],
                    "same_schema_at_actual_provider": schema == ctx["review_tool"]["parameters"],
                    "shape_version": value["review_contract"].get("tool_shape_version")})
    assert len(observed) == 4 and all(x["same_schema_at_actual_provider"] and x["shape_version"] == "segment-bound-review-tool/v1" for x in observed)
    save(output, {"classification": "offline failure replay plus existing E-controlled decoded HTTP body comparison, zero new model requests",
                  "captured_failures": checks, "actual_node_provider_schemas": observed})
    print(json.dumps({"captured_failures": len(checks), "actual_node_provider_schemas": len(observed), "checks_passed": True}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--controlled", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.before, args.controlled, args.output)
