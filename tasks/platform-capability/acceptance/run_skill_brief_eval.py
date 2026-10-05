"""Offline Brief-only scoring. Never generates, uploads or calls a model.

Run from the worktree root using the repository's existing Python environment.
Missing real inputs remain blocked; string fidelity is not business correctness.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
from app.services.skill_brief import make_brief, digest  # noqa: E402


def fixture(actor):
    return dict(catalog_revision="offline_brief_gold_v1", entries=[dict(
        id="input."+typ, version=1, selectable=True,
        bindings=[dict(id="bind."+typ, availability={"available": True},
                       selectable_as=["input_schema.fields", "workflow_v2.start_input.fields"])])
        for typ in ("file", "text", "encounter", "list<encounter>")],
        templates=[dict(id="check_one_record", version=1, variant="medication_review",
                        selectable=actor == "admin", catalog_status="trial",
                        catalog_entry_ref={"id": "template.check_one_record", "version": 1, "variant": "medication_review"})],
        operations={"connections": []}, nodes=[dict(type="llm", selectable=True)])


def score(case):
    if case.get("status") == "blocked_missing_input":
        return dict(id=case["id"], status="blocked_missing_input")
    raw = case["raw_text"]
    brief = make_brief(raw, case["choices"], fixture(case["actor"]), resources=case["resources"])
    quotes = [p["source_spans"][0]["quote"] for p in brief["points"]]
    checks = dict(
        exact_raw_preserved=brief["raw_text"] == raw,
        expected_quotes_preserved=quotes == [p["quote"] for p in case["expected_points"]],
        valid_codepoint_spans=all(raw[s["start"]:s["end"]] == s["quote"] for p in brief["points"] for s in p["source_spans"]),
        explicit_route_preserved=brief["route"]["object_type"] == case["expected_route"],
        catalog_gap_matches=bool(brief["platform_gaps"]) == case["expected_platform_gap"],
        no_fabricated_confirmation=brief["confirmation"] is None,
    )
    return dict(id=case["id"], status="passed_brief_structure" if all(checks.values()) else "failed",
                checks=checks, semantic_review_state="needs_human",
                generation="not_executed", executable_coverage="not_scored", professional_additions="not_scored")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads((Path(__file__).with_name("skill-brief-set.v1.json")).read_text())
    results = [score(case) for case in data["cases"]]
    report = dict(mode="offline_brief_only", input_hash=digest(data), model_calls=0,
                  executed=sum(r["status"] != "blocked_missing_input" for r in results),
                  failed=sum(r["status"] == "failed" for r in results),
                  blocked_missing_input=sum(r["status"] == "blocked_missing_input" for r in results),
                  limits=data["limits"], results=results)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n")
    print(json.dumps({k: report[k] for k in ("mode", "executed", "failed", "blocked_missing_input", "model_calls")}, ensure_ascii=False))
    sys.exit(1 if report["failed"] else 0)
