#!/usr/bin/env python3
"""Replay regression pack variants and produce a scorecard.

Replays D2 (extraction) and D1 (reasoning) variants from a regression pack,
comparing actual outcomes against expected.json expectations.

Usage:
    # Full replay (D2 + D1)
    python scripts/replay_regression_pack.py --pack-dir storage/regression-packs/d84fdbc3-f37b-40a2-8a30-735b718497aa

    # D2 extraction only
    python scripts/replay_regression_pack.py --pack-dir ... --d2-only

    # D1 reasoning only (requires real LLM; mock mode yields all-insufficient)
    python scripts/replay_regression_pack.py --pack-dir ... --skip-extraction

    # Skip reasoning (D2 only, same as --d2-only)
    python scripts/replay_regression_pack.py --pack-dir ... --skip-reasoning

    # By skill ID (uses default storage path)
    python scripts/replay_regression_pack.py --skill-id d84fdbc3-f37b-40a2-8a30-735b718497aa
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


# ---------------------------------------------------------------------------
# D2: Extraction replay
# ---------------------------------------------------------------------------

def _minimal_patient_facts(diagnoses: list[str] | str) -> dict:
    """Build minimal patient_facts with only the diagnosis text (for D2)."""
    if isinstance(diagnoses, str):
        diagnoses = [diagnoses]
    return {
        "diagnoses": diagnoses,
        "comorbidities": [],
        "medications": [],
        "discharge_medications": [],
        "lab_results": [],
        "vitals": [],
        "procedures": [],
        "course_events": [],
        "adverse_events": [],
        "medication_timeline": [],
        "medication_changes": [],
        "clinical_flags": {},
        "document_profile": {},
    }


def _resolve_path(obj: dict, path: str) -> Any:
    """Resolve dotted path like 'clinical_typing.stroke_type'."""
    parts = path.split(".")
    current: Any = obj
    for part in parts:
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def replay_extraction_variant(variant_dir: Path) -> dict:
    """Run a single D2 extraction variant and check against expectations.

    Each variant has:
      - input_text.txt: diagnosis snippet(s), one per line
      - expected.json: fact_level_checks with path/expected/must_not_be
    """
    from app.graph.nodes.extract_clinical_facts_v1 import _build_clinical_typing

    variant_name = variant_dir.name
    input_path = variant_dir / "input_text.txt"
    expected_path = variant_dir / "expected.json"

    if not input_path.exists() or not expected_path.exists():
        return {"variant": variant_name, "match": False, "skipped": True,
                "details": [{"error": f"missing input_text.txt or expected.json in {variant_dir}"}]}

    input_text = input_path.read_text(encoding="utf-8").strip()
    expected_data = json.loads(expected_path.read_text(encoding="utf-8"))

    # Build patient_facts from input text
    diagnosis_lines = [line.strip() for line in input_text.splitlines() if line.strip()]
    patient_facts = _minimal_patient_facts(diagnosis_lines)
    raw_typing = _build_clinical_typing(patient_facts)
    clinical_facts = {"clinical_typing": raw_typing}

    details: list[dict] = []
    all_passed = True

    for check in expected_data.get("fact_level_checks", []):
        actual = _resolve_path(clinical_facts, check["path"])
        expected = check["expected"]
        must_not_be = check.get("must_not_be", [])

        passed = (actual == expected) and (actual not in must_not_be)
        detail = {
            "path": check["path"],
            "expected": expected,
            "actual": actual,
            "must_not_be": must_not_be,
            "passed": passed,
        }
        details.append(detail)
        if not passed:
            all_passed = False

    return {"variant": variant_name, "match": all_passed, "details": details}


# ---------------------------------------------------------------------------
# D1: Reasoning replay
# ---------------------------------------------------------------------------

def _discover_reasoning_cases(reasoning_dir: Path) -> dict[str, Path]:
    """Detect flat (legacy) vs case-subdir layout.

    Returns dict mapping case_id -> case_dir.
    Flat layout (base/ directly under reasoning/) -> {"_flat": reasoning_dir}.
    Case layout (case-*/ subdirs with base/) -> {"case-b": ..., "case-a": ...}.
    """
    if (reasoning_dir / "base").is_dir():
        return {"_flat": reasoning_dir}
    cases: dict[str, Path] = {}
    for child in sorted(reasoning_dir.iterdir()):
        if child.is_dir() and (child / "base").is_dir():
            cases[child.name] = child
    return cases


def _match_expectations(
    outcomes: list[dict],
    expectations: list[dict],
) -> tuple[bool, list[dict]]:
    """Match checkpoint outcomes against expectations.

    Returns (all_passed, detail_list).
    """
    details: list[dict] = []
    all_passed = True

    for exp in expectations:
        unit_id = exp["unit_id"]
        checkpoint_id = exp["checkpoint_id"]
        tolerance = exp.get("tolerance", [exp.get("expected_status", "")])
        must_not_be = exp.get("must_not_be", [])

        # Find matching outcome
        matching = [
            o for o in outcomes
            if o.get("unit_id") == unit_id and o.get("checkpoint_id") == checkpoint_id
        ]

        if not matching:
            details.append({
                "unit_id": unit_id,
                "checkpoint_id": checkpoint_id,
                "expected_status": exp.get("expected_status", ""),
                "actual_status": "missing",
                "in_tolerance": False,
                "not_in_must_not_be": True,
                "passed": False,
            })
            all_passed = False
            continue

        actual_status = matching[0].get("status", "unknown")
        in_tolerance = actual_status in tolerance
        not_in_must_not_be = actual_status not in must_not_be
        passed = in_tolerance and not_in_must_not_be

        details.append({
            "unit_id": unit_id,
            "checkpoint_id": checkpoint_id,
            "expected_status": exp.get("expected_status", ""),
            "actual_status": actual_status,
            "tolerance": tolerance,
            "must_not_be": must_not_be,
            "in_tolerance": in_tolerance,
            "not_in_must_not_be": not_in_must_not_be,
            "passed": passed,
        })
        if not passed:
            all_passed = False

    return all_passed, details


def replay_reasoning_variant(
    variant_dir: Path,
    *,
    base_dir: Path,
    reasoning_schema: dict,
    clinical_intent: str,
    logic_notes: str,
) -> dict:
    """Run a single D1 reasoning variant through execute_review_unit_standalone.

    Loads patient_facts/clinical_facts from variant dir (fallback to base).
    Loads document_sections from variant dir (fallback to base).
    Executes each review-type unit and compares against expected.json.
    """
    from app.graph.nodes.run_reasoning_units import (
        execute_review_unit_standalone,
        log_deterministic_hint_policy_diagnostics,
    )
    from app.core.config import get_settings
    from app.services.clinical_method_bundle_service import resolve_deterministic_hint_policy

    variant_name = variant_dir.name
    settings = get_settings()

    # Load patient_facts (variant override or base)
    pf_path = variant_dir / "patient_facts.json"
    if not pf_path.exists():
        pf_path = base_dir / "patient_facts.json"
    if not pf_path.exists():
        return {"variant": variant_name, "match": False, "skipped": True,
                "details": [{"error": "missing patient_facts.json"}]}
    patient_facts = json.loads(pf_path.read_text(encoding="utf-8"))

    # Load clinical_facts (variant override or base)
    cf_path = variant_dir / "clinical_facts.json"
    if not cf_path.exists():
        cf_path = base_dir / "clinical_facts.json"
    if not cf_path.exists():
        return {"variant": variant_name, "match": False, "skipped": True,
                "details": [{"error": "missing clinical_facts.json"}]}
    clinical_facts = json.loads(cf_path.read_text(encoding="utf-8"))

    # Load document_sections (variant override or base, with coherence warning)
    ds_path = variant_dir / "document_sections.json"
    if not ds_path.exists():
        ds_path = base_dir / "document_sections.json"
        if ds_path.exists() and variant_name != "base":
            print(f"  WARNING: {variant_name} has no document_sections.json, "
                  f"falling back to base — facts may contradict base text")
    if not ds_path.exists():
        return {"variant": variant_name, "match": False, "skipped": True,
                "details": [{"error": "missing document_sections.json"}]}
    section_files = json.loads(ds_path.read_text(encoding="utf-8"))

    # Load expected.json
    expected_path = variant_dir / "expected.json"
    if not expected_path.exists():
        return {"variant": variant_name, "match": False, "skipped": True,
                "details": [{"error": "missing expected.json"}]}
    expected_data = json.loads(expected_path.read_text(encoding="utf-8"))
    expectations = expected_data.get("expectations", [])

    # Build role_map: for regression testing we use section_type directly
    # since document_sections have section_type that matches semantic_role names
    role_map: dict[str, list[str]] = {}
    for sec in section_files:
        st = sec.get("section_type", "")
        if st:
            role_map[st] = [st]

    # Minimal state dict
    fake_state: dict = {
        "patient_facts": patient_facts,
        "clinical_decision_facts": clinical_facts,
        "derived_views": {},
        "extension_facts": {},
        "document_sections_bundle": {},
    }

    # Execute each review-type unit
    all_outcomes: list[dict] = []
    review_units = [u for u in reasoning_schema.get("reasoning_units", []) if u.get("unit_type") == "review"]
    total_units = len(review_units)
    deterministic_hint_policy = resolve_deterministic_hint_policy(reasoning_schema)
    log_deterministic_hint_policy_diagnostics(
        deterministic_hint_policy,
        context={
            "caller": "replay_regression_pack",
            "variant_name": variant_name,
            "unit_count": total_units,
        },
    )

    t0 = time.monotonic()
    for idx, unit in enumerate(review_units):
        try:
            _findings, checkpoint_outcomes, _llm_events = execute_review_unit_standalone(
                unit=unit,
                unit_idx=idx,
                section_files=section_files,
                role_map=role_map,
                patient_facts=patient_facts,
                clinical_facts=clinical_facts,
                clinical_intent=clinical_intent,
                logic_notes=logic_notes,
                review_type="stroke_medication_review",
                state=fake_state,
                settings=settings,
                total_units=total_units,
                hybrid_deterministic_first=bool(deterministic_hint_policy.get("enabled")),
                deterministic_hint_policy=deterministic_hint_policy,
            )
            all_outcomes.extend(checkpoint_outcomes)
        except Exception as exc:
            all_outcomes.append({
                "unit_id": unit.get("unit_id", ""),
                "checkpoint_id": (unit.get("checkpoints") or [{}])[0].get("id", ""),
                "status": "error",
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            })
    duration_ms = int((time.monotonic() - t0) * 1000)

    # Match against expectations
    match, details = _match_expectations(all_outcomes, expectations)

    return {
        "variant": variant_name,
        "match": match,
        "details": details,
        "outcomes": all_outcomes,
        "duration_ms": duration_ms,
    }


# ---------------------------------------------------------------------------
# Scorecard rendering
# ---------------------------------------------------------------------------

def _render_scorecard(
    *,
    pack_name: str,
    d2_results: list[dict],
    d1_results: list[dict],
) -> str:
    """Render a human-readable scorecard."""
    lines: list[str] = []
    lines.append(f"\n=== Regression Pack: {pack_name} ===")

    total = 0
    passed = 0

    # D2 section
    if d2_results:
        lines.append("--- D2: Extraction ---")
        for r in d2_results:
            total += 1
            if r.get("skipped"):
                lines.append(f"  -- {r['variant']:40s}  SKIPPED")
                continue
            if r["match"]:
                passed += 1
                detail_str = "  ".join(
                    f"{d['path']}={d['actual']}" for d in r.get("details", [])
                )
                lines.append(f"  OK {r['variant']:40s}  {detail_str}")
            else:
                detail_str = "  ".join(
                    f"{d['path']}={d['actual']}(expected {d['expected']})"
                    for d in r.get("details", []) if not d.get("passed")
                )
                lines.append(f"  FAIL {r['variant']:40s}  {detail_str}")

    # D1 section — group by case
    if d1_results:
        lines.append("--- D1: Reasoning ---")

        # Group results by case
        case_groups: dict[str, list[dict]] = {}
        for r in d1_results:
            case_id = r.get("case", "_flat")
            case_groups.setdefault(case_id, []).append(r)

        for case_id, case_results in case_groups.items():
            if case_id != "_flat":
                lines.append(f"  [{case_id}]")

            for r in case_results:
                total += 1
                if r.get("skipped"):
                    lines.append(f"  -- {r['variant']:40s}  SKIPPED")
                    continue

                # Build per-checkpoint status string
                cp_parts: list[str] = []
                for d in r.get("details", []):
                    cp_id = d.get("checkpoint_id", "?")
                    actual = d.get("actual_status", "?")
                    cp_parts.append(f"{cp_id}={actual}")
                cp_str = "  ".join(cp_parts)

                duration_str = f"  ({r.get('duration_ms', 0)}ms)" if r.get("duration_ms") else ""

                if r["match"]:
                    passed += 1
                    lines.append(f"  OK {r['variant']:40s}  {cp_str}{duration_str}")
                else:
                    # Find which checks failed
                    fail_parts: list[str] = []
                    for d in r.get("details", []):
                        if not d.get("passed"):
                            cp_id = d.get("checkpoint_id", "?")
                            actual = d.get("actual_status", "?")
                            tol = d.get("tolerance", [])
                            fail_parts.append(f"{cp_id}={actual} (expected in {tol})")
                    fail_str = ", ".join(fail_parts)
                    lines.append(f"  FAIL {r['variant']:40s}  {cp_str}{duration_str}")
                    lines.append(f"       failure: {fail_str}")

    # Summary
    pct = (passed / total * 100) if total > 0 else 0
    lines.append(f"\nResult: {passed}/{total} passed ({pct:.1f}%)")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Replay regression pack variants and produce scorecard")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--skill-id", help="Skill ID (uses default storage path)")
    group.add_argument("--pack-dir", type=Path, help="Direct path to regression pack directory")
    parser.add_argument("--d2-only", action="store_true", help="Run only D2 extraction tests")
    parser.add_argument("--skip-reasoning", action="store_true", help="Skip D1 reasoning tests")
    parser.add_argument("--skip-extraction", action="store_true", help="Skip D2 extraction tests")
    parser.add_argument("--json", action="store_true", help="Output results as JSON instead of scorecard")
    args = parser.parse_args()

    # Resolve pack directory
    if args.pack_dir:
        pack_dir = args.pack_dir.resolve()
    else:
        pack_dir = BACKEND_DIR / "storage" / "regression-packs" / args.skill_id

    if not pack_dir.exists():
        print(f"ERROR: pack directory not found: {pack_dir}")
        sys.exit(1)

    # Load pack.json for metadata
    pack_json_path = pack_dir / "pack.json"
    pack_name = pack_dir.name
    if pack_json_path.exists():
        pack_meta = json.loads(pack_json_path.read_text(encoding="utf-8"))
        pack_name = pack_meta.get("skill_name", pack_name)

    run_d2 = not args.skip_extraction
    run_d1 = not args.skip_reasoning and not args.d2_only

    d2_results: list[dict] = []
    d1_results: list[dict] = []

    # --- D2: Extraction ---
    if run_d2:
        extraction_dir = pack_dir / "extraction"
        if extraction_dir.exists():
            for variant_dir in sorted(extraction_dir.iterdir()):
                if variant_dir.is_dir() and variant_dir.name.startswith("variant_"):
                    result = replay_extraction_variant(variant_dir)
                    d2_results.append(result)
        else:
            print(f"WARNING: extraction directory not found: {extraction_dir}")

    # --- D1: Reasoning ---
    if run_d1:
        import os
        if os.environ.get("LLM_MOCK_MODE", "").lower() in ("true", "1"):
            print("WARNING: LLM_MOCK_MODE=true — D1 reasoning replay will likely "
                  "produce all-insufficient results. Use a real LLM for meaningful D1 scores.")
        reasoning_dir = pack_dir / "reasoning"
        if not reasoning_dir.exists():
            print(f"WARNING: reasoning directory not found: {reasoning_dir}")
        else:
            # Load reasoning schema
            schema_path = reasoning_dir / "reasoning_schema.json"
            if not schema_path.exists():
                print(f"ERROR: reasoning_schema.json not found at {schema_path}")
                sys.exit(1)
            reasoning_schema = json.loads(schema_path.read_text(encoding="utf-8"))

            # Load clinical_intent and logic_notes
            ci_path = reasoning_dir / "clinical_intent.json"
            ln_path = reasoning_dir / "logic_notes.json"
            clinical_intent = ""
            logic_notes = ""
            if ci_path.exists():
                clinical_intent = json.loads(ci_path.read_text(encoding="utf-8")).get("clinical_intent", "")
            if ln_path.exists():
                logic_notes = json.loads(ln_path.read_text(encoding="utf-8")).get("logic_notes", "")

            # Discover cases (flat legacy or case-subdir layout)
            cases = _discover_reasoning_cases(reasoning_dir)
            for case_id, case_dir in cases.items():
                case_base_dir = case_dir / "base"

                # Collect variant directories (base + variant_*)
                variant_dirs: list[Path] = []
                if case_base_dir.exists() and (case_base_dir / "expected.json").exists():
                    variant_dirs.append(case_base_dir)
                for d in sorted(case_dir.iterdir()):
                    if d.is_dir() and d.name.startswith("variant_") and (d / "expected.json").exists():
                        variant_dirs.append(d)

                for variant_dir in variant_dirs:
                    result = replay_reasoning_variant(
                        variant_dir,
                        base_dir=case_base_dir,
                        reasoning_schema=reasoning_schema,
                        clinical_intent=clinical_intent,
                        logic_notes=logic_notes,
                    )
                    result["case"] = case_id
                    d1_results.append(result)

    # --- Output ---
    if args.json:
        output = {
            "pack_name": pack_name,
            "d2_results": d2_results,
            "d1_results": d1_results,
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        scorecard = _render_scorecard(
            pack_name=pack_name,
            d2_results=d2_results,
            d1_results=d1_results,
        )
        print(scorecard)

    # Exit code: non-zero if any variant failed
    all_results = d2_results + d1_results
    if any(not r.get("match") and not r.get("skipped") for r in all_results):
        sys.exit(1)


if __name__ == "__main__":
    main()
