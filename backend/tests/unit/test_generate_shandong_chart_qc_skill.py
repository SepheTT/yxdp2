from __future__ import annotations

import unittest

from scripts.generate_shandong_chart_qc_skill import (
    DEFAULT_GLOBAL_LLM_RULE_IDS,
    SOURCE_RULE_DOC,
    _build_compiled_dsl,
    _build_facts_contract,
    _build_reasoning_schema,
    _build_section_schema,
    _parse_rules,
)


class TestGenerateShandongChartQcSkill(unittest.TestCase):
    def test_reasoning_schema_compiles_checklists_and_global_rules(self) -> None:
        rules = _parse_rules(SOURCE_RULE_DOC.read_text(encoding="utf-8"))
        section_schema = _build_section_schema()
        facts_contract, checklists = _build_facts_contract(rules)
        compiled_dsl = _build_compiled_dsl()

        reasoning_schema = _build_reasoning_schema(
            section_schema=section_schema,
            checklists=checklists,
            compiled_dsl=compiled_dsl,
        )

        units = reasoning_schema.get("reasoning_units") or []
        selected_global_rule_ids = reasoning_schema.get("global_llm_rule_ids") or []
        global_units = [unit for unit in units if str(unit.get("unit_name") or "").startswith("全局复核·")]
        self.assertEqual(
            len(units),
            len(checklists) + len(selected_global_rule_ids),
        )
        self.assertEqual(
            reasoning_schema.get("total_items"),
            sum(len(v.get("items") or []) for v in checklists.values()) + len(selected_global_rule_ids),
        )
        self.assertEqual(reasoning_schema.get("execution_mode"), "hybrid_deterministic_first")
        self.assertIs((reasoning_schema.get("deterministic_hint_policy") or {}).get("enabled"), True)
        self.assertEqual(
            (reasoning_schema.get("deterministic_hint_policy") or {}).get("unresolved_action"),
            "fallback_to_llm",
        )
        self.assertEqual(selected_global_rule_ids, DEFAULT_GLOBAL_LLM_RULE_IDS)
        self.assertEqual(len(global_units), len(DEFAULT_GLOBAL_LLM_RULE_IDS))

        homepage_unit = next(unit for unit in units if unit.get("unit_name") == "病案首页")
        homepage_checkpoints = homepage_unit.get("checkpoints") or []
        self.assertTrue(any(cp.get("id") == "SD-0010" for cp in homepage_checkpoints))
        checkpoint_0010 = next(cp for cp in homepage_checkpoints if cp.get("id") == "SD-0010")
        self.assertEqual(checkpoint_0010.get("rule_ref"), "规则0010")
        self.assertEqual(checkpoint_0010.get("severity"), "严重缺陷")

        global_unit = next(unit for unit in units if str(unit.get("unit_name") or "").startswith("全局复核·"))
        self.assertEqual(global_unit.get("unit_type"), "review")
        self.assertEqual(len(global_unit.get("checkpoints") or []), 1)


if __name__ == "__main__":
    unittest.main()
