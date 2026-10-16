from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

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




if __name__ == "__main__":
    unittest.main()
