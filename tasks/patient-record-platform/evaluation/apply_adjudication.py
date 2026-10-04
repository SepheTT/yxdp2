# -*- coding: utf-8 -*-
"""Bake reviewed adjudication verdicts into the gold candidate files.

Only verdicts that say the gold was wrong change the gold:
- missed + system_correct / not_countable -> remove the gold entry
- missed + both_wrong                     -> replace the gold entry with `corrected`
- extra  + system_correct / both_wrong    -> add `corrected` as a new gold entry
- field_mismatch / agreement + system_correct / both_wrong -> replace gold fields
Verdicts gold_correct / undecidable leave the gold unchanged (undecidable entries
are listed in the report instead). Every change is logged in the page `notes`.
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parent


def main(round_name: str, samples: list[str], base: Path = BASE, date: str = "2026-09-27") -> None:
    if base.resolve() == BASE.resolve() or BASE.parents[2] in base.resolve().parents:
        raise ValueError("patient gold must stay outside the repository")
    for sample in samples:
        marker = base / f"adjudication-applied-{round_name}-{sample}.json"
        if marker.exists(): raise ValueError("adjudication already applied: " + str(marker))
        verdicts = json.loads((base / "adjudication" / f"{sample}.json").read_text(encoding="utf-8"))
        items = {x["id"]: x for x in json.loads((base / f"adjudication-input-{round_name}" / f"{sample}.json").read_text(encoding="utf-8"))}
        agreement = base / f"adjudication-input-{round_name}" / f"{sample}.agreement-sample.json"
        if agreement.exists():
            items.update({x["id"]: x for x in json.loads(agreement.read_text(encoding="utf-8"))})
        removals, replacements, additions = defaultdict(set), defaultdict(dict), defaultdict(list)
        counts = defaultdict(int)
        for item_id, verdict in verdicts.items():
            item = items[item_id]
            kind, decision = item["type"], verdict["verdict"]
            corrected = (verdict.get("corrected") or {}).get("fields")
            page = item["page"]
            if kind == "missed" and decision in ("system_correct", "not_countable"):
                removals[page].add(item["gold_index"][1]); counts["removed"] += 1
            elif kind in ("missed", "field_mismatch", "agreement") and decision in ("system_correct", "both_wrong"):
                if not corrected:
                    raise SystemExit(f"{sample} {item_id}: {decision} without corrected fields")
                replacements[page][item["gold_index"][1]] = (corrected, verdict.get("note", ""))
                counts["replaced"] += 1
            elif kind in ("field_mismatch", "agreement") and decision == "not_countable":
                removals[page].add(item["gold_index"][1]); counts["removed"] += 1
            elif kind == "extra" and decision in ("system_correct", "both_wrong"):
                if not corrected:
                    raise SystemExit(f"{sample} {item_id}: {decision} without corrected fields")
                additions[page].append((item["dimension"], corrected, verdict.get("note", "")))
                counts["added"] += 1
        for page in sorted(set(removals) | set(replacements) | set(additions)):
            path = base / "gold-candidates" / sample / f"p{page:03d}.json"
            doc = json.loads(path.read_text(encoding="utf-8"))
            facts = []
            for index, fact in enumerate(doc["facts"]):
                if index in removals[page]:
                    continue
                if index in replacements[page]:
                    fields, _ = replacements[page][index]
                    fact = {**fact, "fields": fields}
                facts.append(fact)
            for dimension, fields, note in additions[page]:
                facts.append({"dimension": dimension, "fields": fields, "location": "判定补入：" + note[:60],
                              "certainty": "clear"})
            doc["facts"] = facts
            doc["notes"] = (doc.get("notes", "") + f" {date} 按 {round_name} 判定修订：删除 {len(removals[page])}、"
                            f"改正 {len(replacements[page])}、补入 {len(additions[page])}。").strip()
            path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        marker.write_text(json.dumps({"date": date, "round": round_name, "counts": dict(counts),
                                      "verdict_ids": sorted(verdicts)}, ensure_ascii=False, indent=2)+"\n")
        print(sample, dict(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round_name")
    parser.add_argument("samples", nargs="+", choices=("s1", "s2", "s3", "s4", "s5"))
    parser.add_argument("--evaluation-dir", type=Path, required=True)
    parser.add_argument("--date", default="2026-09-27")
    args = parser.parse_args()
    main(args.round_name, args.samples, args.evaluation_dir, args.date)
