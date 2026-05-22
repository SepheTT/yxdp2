#!/usr/bin/env python3
"""Run synthetic Medication Order Safety v0 pilot smoke scenarios.

This is a no-PHI smoke runner. It uses the real package reasoning schema and
runtime validation path, but patches the LLM call with deterministic synthetic
responses.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

PACKAGE_ROOT = BACKEND_ROOT / "app" / "chart_platform" / "method_packages" / "medication_order_safety_v0"
ORDER_CP_ID = "order_core_fields_source_backed"
RENAL_CP_ID = "renal_dose_context_source_backed"


def _package_json(path: str) -> dict[str, Any]:
    return json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))


def _missingness_item(key: str, related_path: str, detail: str) -> dict[str, Any]:
    return {
        "key": key,
        "status": "unknown",
        "related_path": related_path,
        "detail": detail,
        "source_refs": [],
    }


def _insufficient_result(checkpoint_id: str, text: str = "信息不足") -> dict[str, Any]:
    return {
        "id": checkpoint_id,
        "result": "insufficient",
        "reasoning": f"结论：[insufficient] {text}",
        "recommendation": "",
        "severity": "信息不足",
        "kb_query_hints": [],
    }


def _complete_patient_facts(missingness: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "pharmacy_core": {
            "patient_basics": {"age_years": 67, "sex": "male", "weight_kg": 70},
            "medication_orders": [
                {
                    "raw_name": "synthetic-drug-a",
                    "dose_text": "2g",
                    "frequency": "qd",
                    "route": "iv",
                    "source_refs": [{"quote": "synthetic order evidence"}],
                }
            ],
            "key_labs": [
                {
                    "name": "Scr",
                    "value": "70",
                    "unit": "umol/L",
                    "source_refs": [{"quote": "synthetic renal lab evidence"}],
                }
            ],
            "missingness": list(missingness or []),
        }
    }


def _subset_patient_facts(missingness: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    patient_facts = _complete_patient_facts(
        list(missingness or [])
        + [
            _missingness_item(
                "missing_medication_order_core_fields",
                "patient_facts.pharmacy_core.medication_orders.med_1",
                "one emitted order is incomplete",
            )
        ]
    )
    patient_facts["pharmacy_core"]["medication_orders"].append(
        {
            "raw_name": "synthetic-drug-b",
            "dose_text": "100mg",
            "frequency": "",
            "route": "",
            "source_refs": [{"quote": "synthetic incomplete order evidence"}],
        }
    )
    return patient_facts


def _missing_context_patient_facts() -> dict[str, Any]:
    return {
        "pharmacy_core": {
            "patient_basics": {"age_years": None, "sex": "unknown", "weight_kg": None},
            "medication_orders": [
                {
                    "raw_name": "synthetic-drug-a",
                    "dose_text": "",
                    "frequency": "",
                    "route": "",
                    "source_refs": [],
                }
            ],
            "key_labs": [],
            "missingness": [
                _missingness_item("missing_age", "patient_facts.pharmacy_core.patient_basics.age_years", "missing age"),
                _missingness_item("missing_sex", "patient_facts.pharmacy_core.patient_basics.sex", "missing sex"),
                _missingness_item("missing_weight", "patient_facts.pharmacy_core.patient_basics.weight_kg", "missing weight"),
                _missingness_item("missing_renal_function_lab", "patient_facts.pharmacy_core.key_labs", "missing renal lab"),
                _missingness_item(
                    "missing_medication_order_core_fields",
                    "patient_facts.pharmacy_core.medication_orders.med_0",
                    "missing order core fields",
                ),
            ],
        }
    }


def _runtime_state(patient_facts: dict[str, Any]) -> dict[str, Any]:
    schema = _package_json("source/reasoning_schema.json")
    return {
        "run_id": "synthetic-medication-order-safety-smoke",
        "review_types": ["medication_order_safety_review"],
        "facts_contract_id": "pharmacy_l1_core_v0_contract",
        "current_capability_type": "medication_analysis",
        "skill_meta_bundle": {
            "medication_order_safety_review": {
                "reasoning_mode": "platform_prompt",
                "reasoning_schema": schema,
                "clinical_intent": "Synthetic Medication Order Safety v0 smoke.",
                "logic_notes": "Synthetic no-PHI smoke runner.",
            }
        },
        "skill_authoring_bundle": {"medication_order_safety_review": {"section_schema": {"sections": []}}},
        "document_sections_bundle": {"medication_order_safety_review": {"section_files": []}},
        "patient_facts": patient_facts,
        "clinical_decision_facts": {},
        "flags": {"blocked": False, "insufficient_info": False},
        "warnings": [],
        "errors": [],
    }


def _scenario_setup(name: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    if name == "missing_context":
        return (
            _missing_context_patient_facts(),
            [
                _insufficient_result(ORDER_CP_ID, "missing order core fields."),
                _insufficient_result(RENAL_CP_ID, "missing renal-dose context."),
            ],
            {ORDER_CP_ID: "insufficient_info", RENAL_CP_ID: "insufficient_info"},
        )
    if name == "disallowed_pass":
        return (
            _complete_patient_facts(),
            [
                {
                    "id": ORDER_CP_ID,
                    "result": "pass",
                    "reasoning": "结论：[pass] Synthetic order appears complete.",
                    "recommendation": "",
                    "severity": "信息不足",
                    "evidence": "synthetic order evidence",
                    "kb_query_hints": [],
                },
                _insufficient_result(RENAL_CP_ID, "renal context not assessed."),
            ],
            {ORDER_CP_ID: "insufficient_info", RENAL_CP_ID: "insufficient_info"},
        )
    if name == "renal_missingness":
        return (
            _complete_patient_facts(
                [_missingness_item("missing_renal_function_lab", "patient_facts.pharmacy_core.key_labs", "missing renal lab")]
            ),
            [
                _insufficient_result(ORDER_CP_ID, "order context not assessed."),
                {
                    "id": RENAL_CP_ID,
                    "result": "issue",
                    "reasoning": "结论：[issue] Synthetic renal-dose issue.",
                    "recommendation": "Review dose after renal labs are available.",
                    "severity": "中",
                    "evidence": "synthetic renal lab evidence",
                    "kb_query_hints": [],
                },
            ],
            {ORDER_CP_ID: "insufficient_info", RENAL_CP_ID: "insufficient_info"},
        )
    if name == "order_subset_issue":
        return (
            _subset_patient_facts(),
            [
                {
                    "id": ORDER_CP_ID,
                    "result": "issue",
                    "reasoning": "结论：[issue] Synthetic complete-order subset issue.",
                    "recommendation": "Review the complete source-backed order only.",
                    "severity": "中",
                    "evidence": "synthetic order evidence",
                    "kb_query_hints": [],
                },
                _insufficient_result(RENAL_CP_ID, "renal context not assessed."),
            ],
            {ORDER_CP_ID: "issue", RENAL_CP_ID: "insufficient_info"},
        )
    if name == "source_backed_issue":
        return (
            _complete_patient_facts(),
            [
                {
                    "id": ORDER_CP_ID,
                    "result": "issue",
                    "reasoning": "结论：[issue] Synthetic route issue.",
                    "recommendation": "Review route.",
                    "severity": "中",
                    "evidence": "synthetic order evidence",
                    "kb_query_hints": [],
                },
                _insufficient_result(RENAL_CP_ID, "renal context not assessed."),
            ],
            {ORDER_CP_ID: "issue", RENAL_CP_ID: "insufficient_info"},
        )
    raise ValueError(f"unknown smoke scenario: {name}")


def _findings_by_checkpoint(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    findings: dict[str, dict[str, Any]] = {}
    for item in state.get("findings") or []:
        if not isinstance(item, dict):
            continue
        checkpoint_id = str(item.get("_checkpoint_id") or "").strip()
        if checkpoint_id:
            findings[checkpoint_id] = item
    return findings


def run_scenario(name: str) -> dict[str, Any]:
    from app.graph.nodes.run_reasoning_units import run_reasoning_units

    patient_facts, results, expected_status = _scenario_setup(name)
    state = _runtime_state(patient_facts)
    llm_payload = json.dumps({"results": results}, ensure_ascii=False)
    llm_meta = {
        "parse_ok": True,
        "checkpoint_ids": [ORDER_CP_ID, RENAL_CP_ID],
        "batch_id": "1/1",
        "model_name": "synthetic-smoke",
    }
    with patch("app.graph.nodes.run_reasoning_units._call_llm", return_value=(llm_payload, llm_meta)):
        out = run_reasoning_units(state)

    by_checkpoint = _findings_by_checkpoint(out)
    actual_status = {
        checkpoint_id: str(by_checkpoint.get(checkpoint_id, {}).get("finding_type") or "")
        for checkpoint_id in (ORDER_CP_ID, RENAL_CP_ID)
    }
    passed = actual_status == expected_status
    return {
        "scenario": name,
        "passed": passed,
        "expected_status": expected_status,
        "actual_status": actual_status,
        "blocked": bool((out.get("flags") or {}).get("blocked")),
        "finding_count": len(out.get("findings") or []),
        "warning_count": len(out.get("warnings") or []),
    }


def run_scenarios(names: list[str]) -> dict[str, Any]:
    scenarios = [run_scenario(name) for name in names]
    return {
        "schema_version": "medication_order_safety_pilot_smoke/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "package": "medication_order_safety_v0",
        "synthetic_no_phi": True,
        "scenario_count": len(scenarios),
        "passed": all(item["passed"] for item in scenarios),
        "scenarios": scenarios,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        action="append",
        choices=["missing_context", "disallowed_pass", "renal_missingness", "order_subset_issue", "source_backed_issue"],
        help="Scenario to run. Repeat to run multiple; omitted means all.",
    )
    parser.add_argument(
        "--output",
        default=f"tasks/medication-order-safety-pilot-smoke-{date.today().isoformat()}.json",
        help="Output JSON file path relative to the repo root, or '-' for stdout only.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    names = args.scenario or [
        "missing_context",
        "disallowed_pass",
        "renal_missingness",
        "order_subset_issue",
        "source_backed_issue",
    ]
    report = run_scenarios(names)
    output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output == "-":
        print(output, end="")
    else:
        path = REPO_ROOT / args.output
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(output, encoding="utf-8")
        print(f"Wrote {path.relative_to(REPO_ROOT)}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
