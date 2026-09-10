#!/usr/bin/env python3
"""E-controlled v18, using the existing isolated native runner and TXT ingest.

Deterministic local decisions/reviewer, not E-real or medical quality. No Query
result edits, receipt injection, hidden-answer product prompts, or live DB writes.
"""
import argparse
import json
from pathlib import Path

import chat_evidence_completion_loop_probe as prior

ANCHOR = "夜班交接：晚班人员在值班室当面签字，次日上午复核登记。"
EARLY = "钥匙移交：备用钥匙应由交班者和接班者共同点验。"
LATE = "设备交接：故障设备应留存编号和最近一次检查记录。"
QUESTION = "请根据资料说明夜班的钥匙、当面签字和故障设备交接要求。"
VERSION = "default-agent-controlled-excerpt-tool/v18"
CRITICAL_QUESTION = "请完整说明值班交接的钥匙点验、当面签字和故障设备记录要求。"
REF_QUESTION = "登记受理应提供哪些信息？请引用资料回答。"
base_decision = prior.decision


def decision(payload):
    encoded = json.dumps(payload.get("messages", []), ensure_ascii=False)
    critical = CRITICAL_QUESTION in encoded
    if critical:
        for message in reversed(payload.get("messages", [])):
            if message.get("role") != "user":
                continue
            try:
                value = json.loads(message.get("content", ""))
            except (ValueError, TypeError):
                continue
            if str(value.get("schema_version", "")).startswith("document-source-limited-explanation-review-context/"):
                result = base_decision(payload)
                result["task_completeness"] = "complete" if len(value["candidate"]["segments"]) == 3 else "partial"
                return result
    if REF_QUESTION in encoded and "document-source-limited-explanation-review-context/" not in encoded and "default-agent-composable-completion-preflight/" not in encoded:
        results = prior.bounded._visible_tool_results(payload)
        latest = results[-1] if results else {}
        if latest.get("phase") == "query":
            first = next(u for u in latest["units"] if prior.FIRST in u.get("text", ""))
            ref = first["unit_ref"] if latest.get("status") == "protocol_error_recoverable" else "unit:controlled-unissued"
            return {"action": "explain", "explanation_segments": [{"text": prior.FIRST, "evidence_refs": [ref]}]}
    if QUESTION not in encoded and not critical:
        return base_decision(payload)
    # Review fixture certifies plumbing only; use the normal review schema.
    if "document-source-limited-explanation-review-context/" in encoded or "default-agent-composable-completion-preflight/" in encoded:
        return base_decision(payload)
    results = prior.bounded._visible_tool_results(payload)
    latest = results[-1] if results else {}
    if latest.get("local_completion"):
        return "请查看已核对的资料结果。"
    phase = latest.get("phase")
    if not phase:
        return {"action": "query", "query_text": "登记受理"}
    if phase == "query":
        return {"action": "find", "literal_keyword": "夜班交接", "evidence_gap": "查阅交接要求"}
    if phase == "find":
        match = next(m for m in latest["matches"] if ANCHOR[:4] in m.get("preview", ""))
        return {"action": "read", "read_ref": match["window_read_ref"], "evidence_gap": "阅读交接位置的完整窗口"}
    if phase in ("read", "review_rejected"):
        units = latest["units"]
        required = [next((u for u in units if text in u.get("text", "")), None) for text in (EARLY, ANCHOR, LATE)]
        if required[0] is None:
            ref = latest.get("previous_cursor", {}).get("read_ref")
            if not ref:
                raise RuntimeError("missing_previous_cursor_after_anchor_window")
            return {"action": "read", "read_ref": ref, "evidence_gap": "补读前序交接条款"}
        if any(u is None for u in required):
            raise RuntimeError("anchor_full_units_not_delivered")
        segments = [{"text": text, "evidence_refs": [u["unit_ref"]]} for text, u in zip((EARLY, ANCHOR, LATE), required)]
        if phase == "review_rejected":
            return {"action": "revise", "base_candidate_hash": latest["revision_guidance"]["base_candidate_hash"],
                    "explanation_segments": segments}
        return {"action": "explain", "explanation_segments": segments[:2] if critical else segments}
    raise RuntimeError("unexpected_anchor_phase:" + str(phase))


def verify(chain, *, name, out):
    prior.VERSION = VERSION
    if name == "reference-correction":
        # Keep both real gateway calls. The first invalid candidate never becomes
        # a pending review/publication; only the provider's second action may.
        all_tools = chain["tool_invocations"]
        tools = [t for t in all_tools if t["args_json"].get("action") != "completion_review"]
        invalid = tools[1]["result_json"]
        filtered = {**chain, "tool_invocations": [t for t in all_tools if t is not tools[1]]}
        checked = prior.verify_chain(filtered, repair=False, out=out)
        requests = [json.loads(p.read_text())["request"] for p in (out / "provider").glob("*-request.json")]
        checks = checked["checks"]
        checks.update(
            actual_action_sequence=[t["args_json"]["action"] for t in tools] == ["query", "explain", "explain", "review"],
            invalid_candidate_not_frozen=not any(k in invalid for k in ("candidate", "reviewer_context", "publication_result")),
            error_not_ref_replacement=invalid["protocol_error"]["details"]["invalid_refs"] == ["unit:controlled-unissued"],
            invalid_call_counted=invalid["_host_state"]["tool_action_count"] == 2,
            complete_workset_retained=invalid["units"] == tools[0]["result_json"]["units"],
            correction_received_real_protocol_error=any(any(r.get("status") == "protocol_error_recoverable" for r in prior.bounded._visible_tool_results(p)) for p in requests),
        )
        schemas = [t["function"]["parameters"]["properties"].get("explanation_segments") for p in requests
                   for t in p.get("tools", []) if t.get("function", {}).get("name") == "document_source_quote"]
        expected_refs = [u["unit_ref"] for u in invalid["units"]]
        checks["actual_provider_explain_schema_has_delivered_refs_enum"] = any(
            s and s["items"]["properties"]["evidence_refs"]["items"].get("enum") == expected_refs for s in schemas)
        checked["actions"] = [t["args_json"]["action"] for t in tools]
        return checked
    if name not in ("anchored", "critical-review-return"):
        return prior.verify_chain(chain, repair=name == "repair", out=out)
    tools = [t for t in chain["tool_invocations"] if t["args_json"].get("action") != "completion_review"]
    actions = [t["args_json"]["action"] for t in tools]
    message, finalizer, history = chain["message"], chain["finalizer"], chain["history_message"]
    publication = tools[-1]["result_json"]["publication_result"]["publication"]
    query, found, opened, previous = [t["result_json"] for t in tools[:4]]
    requests = [json.loads(p.read_text())["request"] for p in (out / "provider").glob("*-request.json")]
    critical = name == "critical-review-return"
    selected = {r for segment in tools[6 if critical else 4]["args_json"]["explanation_segments"] for r in segment["evidence_refs"]}
    checks = {
        "actions": actions == ["query", "find", "read", "read", "explain", "review"] + (["revise", "review"] if critical else []),
        "current_tool_contract_receipts": all(t["result_json"]["contract_version"] == VERSION for t in tools),
        "natural_query_lacks_required_early_and_late_units": all(s not in json.dumps(query.get("units"), ensure_ascii=False) for s in (EARLY, LATE)),
        "find_does_not_add_read_units": {u["unit_ref"] for u in query["units"]} == {u["unit_ref"] for u in found["units"]},
        "read_uses_host_anchor_ref": any(m.get("window_read_ref") == tools[2]["args_json"]["read_ref"] for m in found["matches"]),
        "anchor_delivered_in_window": opened["window"]["anchor_delivered"] is True,
        "backward_uses_actual_cursor": opened["previous_cursor"]["read_ref"] == tools[3]["args_json"]["read_ref"],
        "early_only_after_previous_window": EARLY not in json.dumps(opened["units"], ensure_ascii=False) and EARLY in json.dumps(previous["units"], ensure_ascii=False),
        "refs_preserved": {u["unit_ref"] for u in opened["units"]}.issubset({u["unit_ref"] for u in previous["units"]}),
        "selected_refs_delivered_in_actual_next_provider_input": any((CRITICAL_QUESTION if critical else QUESTION) in json.dumps(p, ensure_ascii=False) and any(
            r.get("phase") == "read" and selected.issubset({u["unit_ref"] for u in r.get("units", [])})
            for r in prior.bounded._visible_tool_results(p)) for p in requests),
        "no_early_candidate_publication": all("publication_result" not in t["result_json"] for t in tools[:-1]),
        "published": publication["status"] == "published",
        "all_required_text_in_final": all(s in message["content"] for s in (EARLY, ANCHOR, LATE)),
        "db_finalizer_sse_history_same_text": message["content"] == finalizer["final_text"] == chain["sse_text_delta"] == history.get("content"),
        "db_artifact_finalizer_history_same_publication": all(publication["publication_hash"] in json.dumps(item) for item in
            (message["artifact_json"], finalizer["artifact_projection_json"], history)),
    }
    if critical:
        rejected = tools[5]["result_json"]
        snapshot = json.loads((out / f"{name}-runtime-snapshot.json").read_text())
        review_call = next(t for t in snapshot["invocations"] if t["args_json"].get("action") == "review")
        budget = review_call["args_json"]["_host_terminal_input_budget"]
        from app.services.agent_controlled_excerpt_tool_service import _next_model_input_bytes
        bound = _next_model_input_bytes(review_call["result_json"], budget)
        rounds = snapshot["host_rounds"]
        index = next(i for i, r in enumerate(rounds) if r["response_json"]["payload_hash"] == budget["current_model_payload_hash"])
        actual_next = rounds[index+1]["response_json"]["input_bytes"]
        prior.save(out / "critical-budget-comparison.json", {
            "classification": "E-controlled actual Host projection and next authorized model payload; not supplier wire bytes",
            "run_id": snapshot["turn"]["runtime_run_id"], "invocation_id": review_call["invocation_id"],
            "review_model_payload_hash": budget["current_model_payload_hash"], "budget_projection": budget,
            "next_request_bound_bytes": bound, "actual_next_request": rounds[index+1],
            "source_bytes": review_call["result_json"]["_host_state"]["reading_budget"]["consumed_bytes"],
        })
        checks.update(
            first_review_partial=rejected["phase"] == "review_rejected",
            revision_actually_offered="revise" in rejected["allowed_actions"],
            full_revision_reviewed=tools[6]["result_json"]["candidate"]["candidate_hash"] == tools[7]["args_json"]["candidate_hash"],
            actual_next_payload_within_published_bound=actual_next <= bound <= 192000,
            rejection_delivered_to_provider=any(any(r.get("phase") == "review_rejected" and "revise" in r.get("allowed_actions", [])
                and selected.issubset({u["unit_ref"] for u in r.get("units", [])}) for r in prior.bounded._visible_tool_results(p)) for p in requests),
        )
    return {"classification": "E-controlled, synthetic decisions/review, not model quality", "checks": checks,
            "run_id": chain["turn"]["runtime_run_id"], "message_id": message["message_id"], "actions": actions}


def run(out, critical=False):
    paragraphs = [prior.FIRST] + [f"日常巡检第{i}项：白班人员检查走廊照明，巡检记录按日期归档。" for i in range(1, 70)]
    paragraphs[50], paragraphs[58], paragraphs[60] = EARLY, ANCHOR, LATE
    paragraphs += [prior.SECOND]
    if critical:
        # Legal long TXT through the normal parser/index. No hand-added metadata,
        # receipt, Query deletion or budget override. This provider tests plumbing.
        background = "记录归档应保持书写清楚，交接双方核对日期与签名，保管人按日登记并保留完整记录。"
        # The normal parser splits the longer paragraphs into multiple children.
        # Keep the three clauses across anchor/previous windows at that real order.
        paragraphs[50] = "日常巡检第五十项：白班人员检查走廊照明。"
        paragraphs[60] = "日常巡检第六十项：白班人员检查走廊照明。"
        paragraphs[54], paragraphs[59] = EARLY, LATE
        paragraphs = [p + background * 15 for p in paragraphs]
        prior.run(out, fixture_paragraphs=paragraphs, cases=[("critical-review-return", CRITICAL_QUESTION)],
                  verifier=verify, provider_entrypoint=__file__)
        return
    prior.run(out, fixture_paragraphs=paragraphs, cases=[
        ("direct", "登记受理需要提供什么？请根据资料回答。"),
        ("repair", "请说明登记受理需要的材料，以及闭馆后在哪里提交回执。"),
        ("anchored", QUESTION),
        ("reference-correction", REF_QUESTION),
    ], verifier=verify, provider_entrypoint=__file__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["run", "provider"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--critical", action="store_true")
    args = parser.parse_args()
    if args.mode == "provider":
        prior.decision = decision
        prior.provider(prior.PORTS["provider"], args.output)
    else:
        run(args.output.resolve(), critical=args.critical)
