from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


_SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "chart_qc_harden_fragile_units_json.py"
_SPEC = importlib.util.spec_from_file_location("chart_qc_harden_fragile_units_json", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)


class ChartQcFragileUnitsJsonScriptTests(unittest.TestCase):
    def test_default_contracts_include_full_flow_truncated_homepage_unit(self):
        contract = script.DEFAULT_CONTRACTS["sd_unit_binganshouye"]

        self.assertEqual(contract["version"], script.CONTRACT_VERSION)
        instructions = " ".join(contract["instructions"])
        self.assertIn("首页", instructions)
        self.assertIn("当前批次 id", instructions)
        self.assertIn("results", instructions)
        self.assertLessEqual(contract["max_reasoning_chars"], 150)
        self.assertLessEqual(contract["max_recommendation_chars"], 50)

    def test_default_contracts_include_max_parallel2_fragile_units(self):
        for unit_id in ("sd_unit_zhiqingtongyi", "sd_unit_yizhudan", "sd_unit_section"):
            with self.subTest(unit_id=unit_id):
                contract = script.DEFAULT_CONTRACTS[unit_id]
                self.assertEqual(contract["version"], script.CONTRACT_VERSION)
                instructions = " ".join(contract["instructions"])
                self.assertIn("results", instructions)
                self.assertIn("一个 JSON 对象", instructions)
                self.assertLessEqual(contract["max_reasoning_chars"], 150)
                self.assertLessEqual(contract["max_recommendation_chars"], 50)

        zhiqing = script.DEFAULT_CONTRACTS["sd_unit_zhiqingtongyi"]
        self.assertIn("max_parallel=3", zhiqing["observed_failure_mode"])
        self.assertLessEqual(zhiqing["max_reasoning_chars"], 135)
        self.assertLessEqual(zhiqing["max_recommendation_chars"], 45)

    def test_default_contracts_include_max_parallel3_probe_units(self):
        shoushu = script.DEFAULT_CONTRACTS["sd_unit_shoushujilu"]
        self.assertEqual(shoushu["version"], script.CONTRACT_VERSION)
        shoushu_instructions = " ".join(shoushu["instructions"])
        self.assertIn("手术记录", shoushu_instructions)
        self.assertIn("介入", shoushu_instructions)
        self.assertIn("results", shoushu_instructions)
        self.assertLessEqual(shoushu["max_reasoning_chars"], 145)
        self.assertLessEqual(shoushu["max_recommendation_chars"], 50)

        ruyuan = script.DEFAULT_CONTRACTS["sd_unit_ruyuanjilu"]
        ruyuan_instructions = " ".join(ruyuan["instructions"])
        self.assertIn("batch 2/5", ruyuan["observed_failure_mode"])
        self.assertIn("不要复制入院记录模板", ruyuan_instructions)
        self.assertIn("results", ruyuan_instructions)
        self.assertLessEqual(ruyuan["max_reasoning_chars"], 145)
        self.assertLessEqual(ruyuan["max_recommendation_chars"], 50)

        shangji = script.DEFAULT_CONTRACTS["sd_unit_shangjichafang"]
        shangji_instructions = " ".join(shangji["instructions"])
        self.assertIn("上级医师", shangji_instructions)
        self.assertIn("查房", shangji_instructions)
        self.assertIn("results", shangji_instructions)
        self.assertLessEqual(shangji["max_reasoning_chars"], 135)
        self.assertLessEqual(shangji["max_recommendation_chars"], 45)

    def test_nested_contracts_reports_existing_and_covered_paths(self):
        payload = {
            "reasoning_schema": {
                "reasoning_units": [
                    {"unit_id": "u1"},
                    {"unit_id": "u2", "json_stability_contract": {"old": True}},
                ]
            }
        }
        contracts = {
            "u1": {"version": "v1"},
            "u2": {"version": "v1"},
        }

        updated, changed_paths, coverage = script._apply_nested_contracts(payload, contracts)

        self.assertEqual(
            sorted(changed_paths),
            [
                "reasoning_schema.u1.json_stability_contract",
                "reasoning_schema.u2.json_stability_contract",
            ],
        )
        self.assertEqual(coverage["existing_reasoning_schema_paths"], ["reasoning_schema"])
        self.assertEqual(coverage["covered_reasoning_schema_paths"], ["reasoning_schema"])
        self.assertNotIn("no_reasoning_schema_path_with_targets", coverage)
        units = updated["reasoning_schema"]["reasoning_units"]
        self.assertEqual(units[0]["json_stability_contract"], {"version": "v1"})
        self.assertEqual(units[1]["json_stability_contract"], {"version": "v1"})

    def test_nested_contracts_reports_when_bundle_path_has_no_target_units(self):
        payload = {
            "reasoning_schema": {
                "reasoning_units": [
                    {"unit_id": "other"},
                ]
            }
        }

        _updated, changed_paths, coverage = script._apply_nested_contracts(payload, {"u1": {"version": "v1"}})

        self.assertEqual(changed_paths, [])
        self.assertEqual(coverage["existing_reasoning_schema_paths"], ["reasoning_schema"])
        self.assertEqual(coverage["covered_reasoning_schema_paths"], [])
        self.assertEqual(coverage["missing_unit_ids_by_path"], {"reasoning_schema": ["u1"]})
        self.assertEqual(coverage["no_reasoning_schema_path_with_targets"], ["u1"])

    def test_nested_contracts_reports_non_object_payload(self):
        _updated, changed_paths, coverage = script._apply_nested_contracts(None, {"u1": {"version": "v1"}})

        self.assertEqual(changed_paths, [])
        self.assertFalse(coverage["payload_has_object"])
        self.assertEqual(coverage["no_reasoning_schema_path_with_targets"], ["u1"])


if __name__ == "__main__":
    unittest.main()
