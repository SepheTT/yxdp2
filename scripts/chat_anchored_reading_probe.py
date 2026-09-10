#!/usr/bin/env python3
"""E-controlled v16, using the existing isolated native runner and TXT ingest.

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
VERSION = "default-agent-controlled-excerpt-tool/v16"
base_decision = prior.decision


def decision(payload):
    encoded = json.dumps(payload.get("messages", []), ensure_ascii=False)
    if QUESTION not in encoded:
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
    if phase == "read":
        units = latest["units"]
        required = [next((u for u in units if text in u.get("text", "")), None) for text in (EARLY, ANCHOR, LATE)]
        if required[0] is None:
            ref = latest.get("previous_cursor", {}).get("read_ref")
            if not ref:
                raise RuntimeError("missing_previous_cursor_after_anchor_window")
            return {"action": "read", "read_ref": ref, "evidence_gap": "补读前序交接条款"}
        if any(u is None for u in required):
            raise RuntimeError("anchor_full_units_not_delivered")
        return {"action": "explain", "explanation_segments": [
            {"text": text, "evidence_refs": [u["unit_ref"]]} for text, u in zip((EARLY, ANCHOR, LATE), required)]}
    raise RuntimeError("unexpected_anchor_phase:" + str(phase))


def verify(chain, *, name, out):
    prior.VERSION = VERSION
    if name != "anchored":
        return prior.verify_chain(chain, repair=name == "repair", out=out)
    tools = [t for t in chain["tool_invocations"] if t["args_json"].get("action") != "completion_review"]
    actions = [t["args_json"]["action"] for t in tools]
    message, finalizer, history = chain["message"], chain["finalizer"], chain["history_message"]
    publication = tools[-1]["result_json"]["publication_result"]["publication"]
    query, found, opened, previous = [t["result_json"] for t in tools[:4]]
    requests = [json.loads(p.read_text())["request"] for p in (out / "provider").glob("*-request.json")]
    selected = {r for segment in tools[4]["args_json"]["explanation_segments"] for r in segment["evidence_refs"]}
    checks = {
        "actions": actions == ["query", "find", "read", "read", "explain", "review"],
        "v16_actual_receipts": all(t["result_json"]["contract_version"] == VERSION for t in tools),
        "natural_query_lacks_required_early_and_late_units": all(s not in json.dumps(query.get("units"), ensure_ascii=False) for s in (EARLY, LATE)),
        "find_does_not_add_read_units": {u["unit_ref"] for u in query["units"]} == {u["unit_ref"] for u in found["units"]},
        "read_uses_host_anchor_ref": any(m.get("window_read_ref") == tools[2]["args_json"]["read_ref"] for m in found["matches"]),
        "anchor_delivered_in_window": opened["window"]["anchor_delivered"] is True,
        "backward_uses_actual_cursor": opened["previous_cursor"]["read_ref"] == tools[3]["args_json"]["read_ref"],
        "early_only_after_previous_window": EARLY not in json.dumps(opened["units"], ensure_ascii=False) and EARLY in json.dumps(previous["units"], ensure_ascii=False),
        "refs_preserved": {u["unit_ref"] for u in opened["units"]}.issubset({u["unit_ref"] for u in previous["units"]}),
        "selected_refs_delivered_in_actual_next_provider_input": any(QUESTION in json.dumps(p, ensure_ascii=False) and any(
            r.get("phase") == "read" and selected.issubset({u["unit_ref"] for u in r.get("units", [])})
            for r in prior.bounded._visible_tool_results(p)) for p in requests),
        "no_early_candidate_publication": all("publication_result" not in t["result_json"] for t in tools[:-1]),
        "published": publication["status"] == "published",
        "all_required_text_in_final": all(s in message["content"] for s in (EARLY, ANCHOR, LATE)),
        "db_finalizer_sse_history_same_text": message["content"] == finalizer["final_text"] == chain["sse_text_delta"] == history.get("content"),
        "db_artifact_finalizer_history_same_publication": all(publication["publication_hash"] in json.dumps(item) for item in
            (message["artifact_json"], finalizer["artifact_projection_json"], history)),
    }
    return {"classification": "E-controlled, synthetic decisions/review, not model quality", "checks": checks,
            "run_id": chain["turn"]["runtime_run_id"], "message_id": message["message_id"], "actions": actions}


def run(out):
    paragraphs = [prior.FIRST] + [f"日常巡检第{i}项：白班人员检查走廊照明，巡检记录按日期归档。" for i in range(1, 70)]
    paragraphs[50], paragraphs[58], paragraphs[60] = EARLY, ANCHOR, LATE
    paragraphs += [prior.SECOND]
    prior.run(out, fixture_paragraphs=paragraphs, cases=[
        ("direct", "登记受理需要提供什么？请根据资料回答。"),
        ("repair", "请说明登记受理需要的材料，以及闭馆后在哪里提交回执。"),
        ("anchored", QUESTION),
    ], verifier=verify, provider_entrypoint=__file__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["run", "provider"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "provider":
        prior.decision = decision
        prior.provider(prior.PORTS["provider"], args.output)
    else:
        run(args.output.resolve())
