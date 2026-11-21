"""Replay all D15/D16 frozen attempts offline through the current publication path."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from app.services import source_qa_partitions as parts, source_qa_service as service
from app.services.source_qa_target_delivery import delivered_notes, enabled

from replay_d6_raw import publish_attempt


def verified_attributions(body, frozen, sources, delivered, source_ids):
    """Check each generated cross-reference against the signed delivered version."""
    partition = frozen.get("source_partitions")
    if not partition:
        return []
    entries = partition["parts"]
    names = parts.short_titles(entries)
    by_version = {parts.identity(part): part for part in entries}
    headings = {"### " + parts._plain_line(p["title"]): p for p in entries}
    records = []
    active = None
    for line in body.splitlines():
        if line.startswith("内容据原件整理，使用时请对照原文"):
            break
        if line in headings:
            active = headings[line]
            continue
        for marker in re.finditer(r"\[(S[1-9][0-9]*)\](?:〔出处：([^〕]*)〕)?", line):
            ref, label = marker.groups()
            if ref not in source_ids and label is None:
                continue
            owner = by_version.get(parts.identity(sources.get(ref, {})))
            if not owner or ref not in delivered or ref not in source_ids:
                raise AssertionError(("unsigned citation", ref))
            if active is None:
                raise AssertionError(("citation outside a part", ref))
            expected = parts._plain_line(names[owner["id"]]) if owner is not active else None
            if label != expected:
                raise AssertionError((ref, owner["title"], label, expected))
            if label is not None:
                records.append({"ref": ref, "title": owner["title"], "label": label,
                                "identity": parts.identity(sources[ref])})
    return records


def replay_attempt(entry, attempt, *, can_correct, strict_ranges):
    frozen, sources = entry["source_qa"], entry["sources"]
    terminal = attempt.get("terminal") or {}
    if terminal.get("stop_reason") not in {"stop", "end_turn"} or terminal.get("error_code"):
        return {"status": "transport_error", "error_code": terminal.get("error_code")}
    messages, raw = attempt["messages"], attempt["raw"]
    payload = json.loads(messages[-1]["content"])
    visible = parts.visible_ids(messages)
    options = {"record_lookup_entry_ids": service.displayed_record_lookup_ids(frozen, messages)}
    if frozen.get("source_partitions") or enabled(frozen):
        options["delivered"] = visible
    if enabled(frozen):
        options["delivered_notes"] = delivered_notes(sources, payload)
    try:
        answer, _ = service.parse_with_name_fallback(raw, sources, frozen, None, strict_ranges=strict_ranges,
                                                     can_correct=can_correct, **options)
    except ValueError as exc:
        return {"status": "parse_error", "error_code": str(exc)}
    if answer["kind"] != "answer":
        return {"status": answer["kind"]}
    try:
        body, status = publish_attempt(frozen, sources, messages, entry["traces"], answer)
    except ValueError as exc:
        return {"status": "finish_error", "error_code": str(exc)}
    return {
        "status": "published",
        "completeness": status,
        "source_ids": answer["source_ids"],
        "body": body,
        "attributions": verified_attributions(body, frozen, sources, visible, answer["source_ids"]),
        "dropped_parts": {key: item["dropped_reason"] for key, item in answer.get("partition_answers", {}).items()
                          if "dropped_reason" in item},
    }


def actual_d16(path):
    result = {}
    for line in path.read_text().splitlines():
        record = json.loads(line)
        for turn in record["turns"]:
            if turn["stage"] == "target":
                key = f'{record["phase"]}|{record["row"]}|{record["attempt_idx"]}'
                result[key] = {key: turn.get(key) for key in ("status", "completeness", "body", "error_code")}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("qa_dir", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline-replay", type=Path)
    args = parser.parse_args()
    prior = {}
    if args.baseline_replay:
        prior = {(r["phase"], r["key"]): r["attempts"] for r in map(json.loads, args.baseline_replay.open())}
    actual = actual_d16(args.qa_dir / "verify-d16/answers.jsonl")
    with args.output.open("w", encoding="utf-8") as output:
        for phase in ("d15", "d16"):
            source = args.qa_dir / f"verify-{phase}/frozen-attempts.json"
            entries = json.loads(source.read_text())
            first, final, early, attempts = Counter(), Counter(), Counter(), Counter()
            for key, entry in entries.items():
                observed = []
                corrected = False
                for index, attempt in enumerate(entry["attempts"]):
                    payload = json.loads(attempt["messages"][-1]["content"])
                    feedback = payload.get("feedback")
                    corrected |= isinstance(feedback, dict) and bool(feedback.get("mechanical_error"))
                    can_correct = not corrected and index + 1 < entry["source_qa"]["max_calls"]
                    observed.append(replay_attempt(entry, attempt, can_correct=can_correct,
                                                   strict_ranges=not corrected and index != 2))
                initial = observed[0] if observed else {"status": "no_attempt"}
                last = observed[-1] if observed else initial
                first_publication = next((a for a in observed if a["status"] == "published"), last)
                first[initial["status"]] += 1
                final[last["status"]] += 1
                early[first_publication["status"]] += 1
                attempts.update(a["status"] for a in observed)
                output.write(json.dumps({"phase": phase, "key": key, "first": initial, "final": last,
                                         "first_publication": first_publication, "attempts": observed,
                                         "baseline": prior.get((phase, key)),
                                         "d16_actual": actual.get(key) if phase == "d16" else None},
                                        ensure_ascii=False) + "\n")
            print(phase, dict(first), dict(final), dict(early), dict(attempts))


if __name__ == "__main__":
    main()
