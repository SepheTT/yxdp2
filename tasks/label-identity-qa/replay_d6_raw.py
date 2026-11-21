"""Replay saved Source QA calls offline, including the publication re-render."""
import argparse
import collections
import json
from pathlib import Path
import subprocess
import types
from unittest.mock import patch

from app.services import source_qa_partitions as partitions, source_qa_service as service
from app.services.source_qa_target_delivery import delivered_notes, enabled

ROOT = Path(__file__).resolve().parents[2]


def publish_attempt(frozen, sources, messages, traces, answer):
    state = {"token": "fixture", "deadline_epoch": 10**12, "sources": sources,
             "traces": traces, "attempts": [{"messages": messages}]}
    turn = {"state": "running", "chat_session_id": frozen["chat_session_id"],
            "client_message_id": "fixture", "runtime_session_id": "fixture",
            "dispatch_context_json": {"source_qa": frozen, "runtime_run_id": "fixture", "source_qa_execution": state}}
    owner = {"user_id": frozen["actor_user_id"], "runtime_lifecycle_state": "open"}
    with patch.object(service, "get_conn"), patch.object(service, "execute"), patch.object(service, "revalidate"), \
         patch.object(service, "fetch_one", side_effect=[turn, owner]), \
         patch("app.services.agent_runtime_chat_adapter._insert_message") as insert:
        service.finish("d6-fixture", "fixture", answer)
    return insert.call_args.kwargs["content"], state["result"]["completeness"]


def old_partitions(revision):
    path = "backend/app/services/source_qa_partitions.py"
    old = types.ModuleType("recorded_source_qa_partitions")
    code = subprocess.check_output(["git", "show", f"{revision}:{path}"], cwd=ROOT)
    exec(compile(code, path, "exec"), old.__dict__)
    return old


def parse_attempt(frozen, sources, messages, raw, *, strict_ranges):
    payload = json.loads(messages[-1]["content"])
    visible = partitions.visible_ids(messages)
    options = {"record_lookup_entry_ids": service.displayed_record_lookup_ids(frozen, messages)}
    if frozen.get("source_partitions") or enabled(frozen):
        options["delivered"] = visible
    if enabled(frozen):
        options["delivered_notes"] = delivered_notes(sources, payload)
    answer, _ = service.parse_with_name_fallback(raw, sources, frozen, None,
                                                  strict_ranges=strict_ranges, **options)
    return answer, visible


def attempt_result(entry, attempt, index, *, describe_correction=True):
    frozen, sources = entry["source_qa"], entry["sources"]
    terminal = attempt.get("terminal") or {}
    messages, raw = attempt["messages"], attempt["raw"]
    saved_feedback = json.loads(messages[-1]["content"]).get("feedback") or {}
    result = {"recorded_feedback": saved_feedback.get("mechanical_error"), "transport": terminal.get("stop_reason")}
    if terminal.get("stop_reason") not in {"stop", "end_turn"} or terminal.get("error_code"):
        return {**result, "status": "transport_error", "error_code": terminal.get("error_code")}
    if not raw:
        return {**result, "status": "missing_raw"}
    try:
        answer, _ = parse_attempt(frozen, sources, messages, raw, strict_ranges=index != 2 and not saved_feedback)
    except ValueError as exc:
        result.update(status="parse_error", error_code=str(exc))
        if describe_correction:
            result["instruction"] = service.format_correction_feedback(frozen, raw, exc)["instruction"]
        return result
    if answer["kind"] != "answer":
        return {**result, "status": answer["kind"], "query": answer.get("query")}
    try:
        body, completeness = publish_attempt(frozen, sources, messages, entry["traces"], answer)
    except ValueError as exc:
        return {**result, "status": "finish_error", "error_code": str(exc)}
    return {**result, "status": "published", "completeness": completeness, "source_ids": answer["source_ids"],
            "body": body, "name_annotations": answer.get("name_citation_violations", []),
            "literal_line_marks": body.count("（此处依据待核对）")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frozen_attempts", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline", default="2fee08d33")
    args = parser.parse_args()
    entries = json.loads(args.frozen_attempts.read_text())
    old = old_partitions(args.baseline)
    totals = collections.Counter()
    with args.output.open("w", encoding="utf-8") as output:
        for key, entry in sorted(entries.items(), key=lambda pair: (int(pair[0].split(":")[0]), pair[0])):
            attempts = []
            for index, attempt in enumerate(entry["attempts"]):
                feedback = json.loads(attempt["messages"][-1]["content"]).get("feedback")
                def parse_baseline(raw, frozen, sources, delivered, **options):
                    limit = 10 if index != 2 and not feedback else None
                    return old.parse(raw, frozen, sources, delivered, max_citation_range=limit)

                with patch.multiple(partitions, parse=parse_baseline, render=old.render):
                    baseline = attempt_result(entry, attempt, index, describe_correction=False)
                fixed = attempt_result(entry, attempt, index)
                attempts.append({"attempt": index, "baseline": baseline, "fixed": fixed})
                totals[fixed["status"]] += 1
            output.write(json.dumps({"key": key, "attempts": attempts}, ensure_ascii=False) + "\n")
    print(json.dumps({"frozen_keys": len(entries), "attempts": totals}, ensure_ascii=False))


if __name__ == "__main__":
    main()
