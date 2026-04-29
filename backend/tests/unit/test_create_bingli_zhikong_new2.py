from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.graph.nodes.run_reasoning_units import execute_review_unit_standalone
from app.skills_runtime.dispatch import should_use_v2_runner
from scripts.create_bingli_zhikong_new2 import (
    NEW2_SOURCE,
    _build_new2_authoring,
    _build_version_payload,
)


def _role_map() -> dict[str, list[str]]:
    # _select_sections resolves semantic_role selectors through this
    # section_type -> roles map; without the homepage mapping the unit would
    # short-circuit as missing_required_roles before deterministic hints run.
    return {
        "医嘱单": ["orders"],
        "病案首页": ["homepage"],
    }


class BingliZhikongNew2SeederTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            (
                cls.section_schema,
                cls.facts_contract,
                cls.report_template,
                cls.authoring_meta,
                cls.compiled_dsl,
                cls.reasoning_schema,
            ) = _build_new2_authoring()
        except FileNotFoundError as exc:
            raise unittest.SkipTest(f"new2 source fixture missing: {exc}") from exc
        cls.version_payload = _build_version_payload(
            section_schema=cls.section_schema,
            facts_contract=cls.facts_contract,
            report_template=cls.report_template,
            authoring_meta=cls.authoring_meta,
            compiled_dsl=cls.compiled_dsl,
            reasoning_schema=cls.reasoning_schema,
        )

    def test_reasoning_schema_keeps_existing_deterministic_switch_enabled(self) -> None:
        schema = self.reasoning_schema
        units = schema.get("reasoning_units") or []
        checkpoints = [
            cp
            for unit in units
            for cp in (unit.get("checkpoints") or [])
            if isinstance(cp, dict)
        ]
        deterministic_eligible = [
            cp for cp in checkpoints if str(cp.get("source") or "") == "shandong_checklist"
        ]

        self.assertEqual(schema.get("source"), "shandong_chart_qc_generated")
        self.assertEqual(schema.get("subsource"), NEW2_SOURCE)
        self.assertEqual(schema.get("execution_mode"), "hybrid_deterministic_first")
        self.assertIs((schema.get("deterministic_hint_policy") or {}).get("enabled"), True)
        self.assertEqual(
            schema.get("execution_mode_intent"),
            "hybrid_rule_engine_first_targeted_llm",
        )
        self.assertEqual(len(units), 8)
        self.assertEqual(schema.get("total_units"), 8)
        self.assertEqual(schema.get("total_items"), 27)
        self.assertEqual(len(checkpoints), 27)
        self.assertEqual(len(deterministic_eligible), 22)
        self.assertEqual((schema.get("runtime_budget") or {}).get("target_checkpoints"), 27)

    def test_new2_pipeline_plan_is_v2_eligible_when_allowlisted(self) -> None:
        settings = SimpleNamespace(
            v2_runner_enabled=True,
            v2_runner_skill_allowlist=("skill-new2",),
            v2_runner_capability_allowlist=(),
        )
        decision = should_use_v2_runner(
            skill_id="skill-new2",
            capability_type="chart_qc",
            skill_version={
                "skill_config_json": json.dumps(
                    self.version_payload.get("skill_config") or {},
                    ensure_ascii=False,
                )
            },
            settings=settings,
        )

        self.assertTrue(decision.use_v2)
        self.assertEqual(decision.reason, "v2_eligible")
        self.assertIsNotNone(decision.plan)
        self.assertTrue(decision.plan.is_valid)
        self.assertEqual(len(decision.plan.steps), 26)

    def test_new2_schema_switch_short_circuits_only_resolved_checkpoints(self) -> None:
        schema = self.reasoning_schema
        hybrid_deterministic_first = (
            str(schema.get("execution_mode") or "").strip() == "hybrid_deterministic_first"
            or str(schema.get("source") or "").strip() == "shandong_chart_qc_generated"
        )
        self.assertTrue(hybrid_deterministic_first)

        unit = {
            "unit_id": "new2_homepage_smoke",
            "unit_name": "病案首页",
            "unit_type": "review",
            "task_template": "Check homepage fields.",
            "section_selectors": [
                {
                    "by": "semantic_role",
                    "values": ["homepage"],
                    "required": True,
                    "display_name": "病案首页",
                },
            ],
            "fact_selectors": [],
            "checkpoints": [
                {
                    "id": "SD-001",
                    "check": "Discharge time is complete.",
                    "severity": "严重缺陷",
                    "source": "shandong_checklist",
                    "field": "出院时间",
                    "suggestion": "Complete discharge time.",
                },
                {
                    "id": "SD-002",
                    "check": "Signature is complete.",
                    "severity": "一般缺陷",
                    "source": "shandong_checklist",
                    "field": "签名",
                },
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        sections = [
            {
                "section_type": "病案首页",
                "text": "出院时间：",
                "field_hints": [
                    {
                        "item_id": "SD-001",
                        "suggested_result": "fail",
                        "confidence": "high",
                        "reason": "empty_value",
                        "evidence": "出院时间：",
                        "notes": ["The field label is present but its value is empty."],
                        "observed_labels": ["出院时间"],
                    },
                    {
                        "item_id": "SD-002",
                        "suggested_result": "review",
                        "confidence": "medium",
                        "reason": "field_not_found",
                        "evidence": "",
                        "notes": ["No stable field label was found."],
                        "observed_labels": [],
                    },
                ],
            }
        ]

        with patch("app.graph.nodes.run_reasoning_units._call_llm") as mock_llm:
            # TODO: keep this mock return shape in sync with _call_llm if that
            # internal protocol changes.
            mock_llm.return_value = (
                json.dumps(
                    {
                        "results": [
                            {
                                "id": "SD-002",
                                "result": "pass",
                                "reasoning": "Conclusion: [pass] signature is complete.",
                                "recommendation": "",
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                {"parse_ok": True, "checkpoint_ids": ["SD-002"], "batch_id": "1/1"},
            )
            findings, outcomes, _events = execute_review_unit_standalone(
                unit_idx=0,
                unit=unit,
                section_files=sections,
                role_map=_role_map(),
                patient_facts={},
                clinical_facts={},
                clinical_intent="chart qc",
                logic_notes="",
                review_type="chart_qc_case_review",
                state={},
                settings=object(),
                # Cosmetic for logging only; assertions depend on outcomes.
                total_units=1,
                hybrid_deterministic_first=hybrid_deterministic_first,
            )

        mock_llm.assert_called_once()
        batch_unit = mock_llm.call_args.args[1]
        self.assertEqual([cp["id"] for cp in batch_unit["checkpoints"]], ["SD-002"])
        self.assertEqual({outcome["checkpoint_id"] for outcome in outcomes}, {"SD-001", "SD-002"})
        self.assertEqual(
            {outcome["checkpoint_id"]: outcome["source"] for outcome in outcomes},
            {"SD-001": "deterministic_hint", "SD-002": "llm"},
        )
        self.assertEqual([finding["_checkpoint_id"] for finding in findings], ["SD-001"])


if __name__ == "__main__":
    unittest.main()
