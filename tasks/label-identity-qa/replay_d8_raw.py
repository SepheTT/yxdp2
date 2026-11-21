"""Compare D16/D17 frozen partitions and publication attempts to the D8 base."""
import argparse
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from app.services import source_qa_partitions as partitions
from replay_d6_raw import old_partitions
from replay_d7s_raw import replay_attempt


def recorded_readbacks(frozen):
    """Restore version-label and table readbacks from the same frozen request."""
    recorded = (frozen.get("source_partitions") or {}).get("parts", ())
    documents = {doc["source_document_id"]: doc for doc in frozen["context"]["documents"]}
    labels, tables = {}, {}
    for part in recorded:
        doc_id = part["doc_id"]
        title = part["title"].removeprefix(documents[doc_id]["document_title"])
        if part.get("table_binding", {}).get("actual_title"):
            title = title.removesuffix("（" + part["table_binding"]["actual_title"] + "）")
        if part.get("verified_roles"):
            title = title.removesuffix("（" + "、".join(part["verified_roles"]) + "）")
        if title.startswith("（") and title.endswith("）") and not title.startswith("（资料 "):
            labels[doc_id] = title[1:-1]
        if part.get("table_binding") is not None:
            tables[doc_id, json.dumps(part["table_selector"], sort_keys=True)] = part["table_binding"]
    return {"version_labels": labels,
            "resolve_table": lambda doc, selector: tables.get(
                (doc["source_document_id"], json.dumps(selector, sort_keys=True)))}


def replay_entry(entry):
    results = []
    corrected = False
    for index, attempt in enumerate(entry["attempts"]):
        feedback = json.loads(attempt["messages"][-1]["content"]).get("feedback")
        corrected |= isinstance(feedback, dict) and bool(feedback.get("mechanical_error"))
        results.append(replay_attempt(entry, attempt,
            can_correct=not corrected and index + 1 < entry["source_qa"]["max_calls"],
            strict_ranges=not corrected and index != 2))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("qa_dir", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--base", default="953655f58")
    args = parser.parse_args()
    old = old_partitions(args.base)
    with args.output.open("w", encoding="utf-8") as out:
        for phase in ("d16", "d17"):
            path = args.qa_dir / f"verify-{phase}/frozen-attempts.json"
            entries = json.loads(path.read_text())
            totals = Counter()
            for key, entry in entries.items():
                frozen = entry["source_qa"]
                context, question = frozen["context"], frozen["question"]
                readbacks = recorded_readbacks(frozen)
                initial = old.freeze_parts(context, question=question, **readbacks)
                current = partitions.freeze_parts(context, question=question, **readbacks)
                snapshot = frozen.get("source_partitions")
                with patch.multiple(partitions, parse=old.parse, render=old.render, render_table=old.render_table):
                    former = replay_entry(entry)
                fixed = replay_entry(entry)
                differences = {"freeze": initial != current, "snapshot": initial != snapshot, "attempts": former != fixed}
                totals["entries"] += 1
                totals["attempts"] += len(fixed)
                totals.update("new_" + attempt["status"] for attempt in fixed)
                totals.update(name + "_diff" for name, different in differences.items() if different)
                out.write(json.dumps({"phase": phase, "key": key, "differences": differences,
                    "before_partition": initial, "after_partition": current, "recorded_partition": snapshot,
                    "before": former, "after": fixed}, ensure_ascii=False) + "\n")
            print(phase, dict(totals), flush=True)


if __name__ == "__main__":
    main()
