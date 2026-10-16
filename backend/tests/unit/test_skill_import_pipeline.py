from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _DummyDomainProfile:
    def to_dict(self) -> dict:
        return {}


class SkillImportPipelineTests(unittest.TestCase):
    def test_importer_not_limited_to_20(self) -> None:
        from app.services.skill_service import _extract_rules_from_markdown

        body = "\n".join(f"- 规则 {idx}: 若存在风险则调整方案" for idx in range(1, 31))
        markdown = f"# 脑卒中点评规则\n{body}\n"
        rules, stats = _extract_rules_from_markdown(markdown)

        self.assertEqual(len(rules), 30)
        self.assertFalse(stats["truncated"])
        self.assertGreaterEqual(stats["decision_count"], 30)

    def test_importer_extracts_paragraph_rules(self) -> None:
        from app.services.skill_service import _extract_rules_from_markdown

        markdown = """# 抗栓策略

若患者出现消化道出血，则应暂停双抗并启动 PPI 泵入，稳定后评估恢复单抗。
当存在高复发风险时应明确再启动窗口并复评出血风险。
"""
        rules, stats = _extract_rules_from_markdown(markdown)
        conditions = [str(item.get("condition") or "") for item in rules]
        self.assertTrue(any("消化道出血" in text for text in conditions))
        self.assertGreaterEqual(stats["decision_count"], 1)

    def test_importer_extracts_table_rules_minimal(self) -> None:
        from app.services.skill_service import _extract_rules_from_markdown

        markdown = """# 出血处理表
| 条件 | 处理建议 |
| --- | --- |
| 胃管咖啡渣样物 | 停用抗血小板并给予PPI |
| 血红蛋白下降 | 评估出血源并复查 |
"""
        rules, stats = _extract_rules_from_markdown(markdown)
        self.assertGreaterEqual(stats["table_rule_count"], 2)
        self.assertTrue(any("咖啡渣样物" in str(r.get("condition")) for r in rules))

    def test_importer_extracts_table_rules_multi_column(self) -> None:
        from app.services.skill_service import _extract_rules_from_markdown

        markdown = """# 多列规则表
| 场景条件 | 风险判断 | 建议动作 |
| --- | --- | --- |
| 双抗且潜血阳性 | 高风险 | 停用强化抗栓并启用PPI |
"""
        rules, stats = _extract_rules_from_markdown(markdown)
        self.assertGreaterEqual(stats["table_rule_count"], 1)
        self.assertTrue(any("双抗且潜血阳性" in str(r.get("condition")) for r in rules))
        self.assertTrue(any("高风险" in str(r.get("condition")) for r in rules))

    def test_section_classifier_info_priority(self) -> None:
        from app.services.skill_service import _classify_section

        section_type, confidence = _classify_section("输出规范与建议")
        self.assertEqual(section_type, "info_check")
        self.assertEqual(confidence, "high")

    def test_compile_merge_prefers_multi_level_matching(self) -> None:
        from app.services.skill_service import _protect_import_semantics

        originals = [
            {
                "id": "md_rule_1",
                "check": "抗栓规则A",
                "condition": "若出血则停药",
                "rule_type": "decision",
                "emits_finding": True,
                "source_anchor": {"text_hash": "hash_a"},
            },
            {
                "id": "md_rule_2",
                "check": "信息采集B",
                "condition": "输入年龄与NIHSS",
                "rule_type": "info_check",
                "emits_finding": False,
                "source_anchor": {"text_hash": "hash_b"},
            },
        ]
        compiled = [
            {"id": "md_rule_1", "condition": "若出血则停药"},
            {"id": "new_rule", "source_anchor": {"text_hash": "hash_b"}, "condition": "输入年龄与NIHSS"},
        ]
        merged, coverage = _protect_import_semantics(compiled, originals)

        self.assertEqual(coverage, 1.0)
        self.assertEqual(merged[0]["rule_type"], "decision")
        self.assertFalse(merged[1]["emits_finding"])
        self.assertEqual(merged[1]["rule_type"], "info_check")

    def test_compile_merge_hash_match_path(self) -> None:
        from app.services.skill_service import _protect_import_semantics

        originals = [
            {
                "id": "md_rule_1",
                "check": "抗栓规则A",
                "condition": "若出血则停药",
                "rule_type": "decision",
                "emits_finding": True,
                "source_anchor": {"text_hash": "hash_a"},
            }
        ]
        compiled = [{"id": "new_id", "source_anchor": {"text_hash": "hash_a"}, "condition": "改写文本"}]
        merged, coverage = _protect_import_semantics(compiled, originals)
        self.assertEqual(coverage, 1.0)
        self.assertEqual(merged[0]["rule_type"], "decision")

    def test_compile_merge_condition_hash_path(self) -> None:
        from app.services.skill_service import _protect_import_semantics

        originals = [
            {
                "id": "md_rule_1",
                "check": "抗栓规则A",
                "condition": "若 出血 则 停药",
                "rule_type": "decision",
                "emits_finding": True,
                "source_anchor": {"text_hash": "hash_a"},
            }
        ]
        compiled = [{"id": "x", "condition": "若出血则停药"}]
        merged, coverage = _protect_import_semantics(compiled, originals)
        self.assertEqual(coverage, 1.0)
        self.assertTrue(merged[0]["emits_finding"])

    def test_compile_merge_index_fallback_path(self) -> None:
        from app.services.skill_service import _protect_import_semantics

        originals = [
            {"id": "a", "condition": "条件A", "rule_type": "decision", "emits_finding": True},
            {"id": "b", "condition": "条件B", "rule_type": "info_check", "emits_finding": False},
        ]
        compiled = [{"condition": "未知1"}, {"condition": "未知2"}]
        merged, coverage = _protect_import_semantics(compiled, originals)
        self.assertEqual(coverage, 1.0)
        self.assertEqual(merged[1]["rule_type"], "info_check")
        self.assertFalse(merged[1]["emits_finding"])

    def test_publish_blocks_when_validation_is_error(self) -> None:
        from app.services.skill_service import publish_version

        with patch(
            "app.services.skill_service.fetch_one",
            return_value={"validation_result": "error"},
        ):
            with self.assertRaises(ValueError):
                publish_version(object(), "skill-1", "version-1", None, user_id="author-1")

    def test_validator_stroke_hard_gate(self) -> None:
        from app.skills_runtime.validator import validate_compiled_skill

        dsl = {
            "rules": [
                {"check": f"规则{idx}", "condition": "条件", "rule_type": "decision", "emits_finding": True}
                for idx in range(7)
            ],
            "compile_meta": {"merge_coverage": 0.95},
        }
        result, messages = validate_compiled_skill(dsl, review_type="stroke_medication_review")

        self.assertEqual(result, "error")
        self.assertTrue(any("validation_error_decision_count" in msg for msg in messages))

    def test_validate_skill_dsl_passes_review_type(self) -> None:
        from app.tools.validate_skill_dsl import validate_skill_dsl

        dsl = {
            "rules": [
                {"check": f"规则{idx}", "condition": "条件", "rule_type": "decision", "emits_finding": True}
                for idx in range(7)
            ],
            "compile_meta": {"merge_coverage": 0.95},
        }
        result, messages = validate_skill_dsl(dsl, review_type="stroke_medication_review")
        self.assertEqual(result, "error")
        self.assertTrue(any("validation_error_decision_count" in msg for msg in messages))

    def test_validator_merge_coverage_thresholds(self) -> None:
        from app.skills_runtime.validator import validate_compiled_skill

        base_rules = [
            {"check": f"规则{idx}", "condition": "条件", "rule_type": "decision", "emits_finding": True}
            for idx in range(3)
        ]
        dsl_error = {"rules": base_rules, "compile_meta": {"merge_coverage": 0.65}}
        result_error, messages_error = validate_compiled_skill(dsl_error)
        self.assertEqual(result_error, "error")
        self.assertTrue(any("validation_error_merge_coverage" in msg for msg in messages_error))

        dsl_warn = {"rules": base_rules, "compile_meta": {"merge_coverage": 0.80}}
        result_warn, messages_warn = validate_compiled_skill(dsl_warn)
        self.assertEqual(result_warn, "warn")
        self.assertTrue(any("validation_warn_merge_coverage" in msg for msg in messages_warn))

    def test_validator_placeholder_ratio_gate(self) -> None:
        from app.skills_runtime.validator import validate_compiled_skill

        rules = []
        for idx in range(10):
            check = "md_import_rule" if idx < 4 else f"规则{idx}"
            rules.append({"check": check, "condition": "条件", "rule_type": "decision", "emits_finding": True})
        dsl = {"rules": rules, "compile_meta": {"merge_coverage": 0.95}}
        result, messages = validate_compiled_skill(dsl)
        self.assertEqual(result, "error")
        self.assertTrue(any("validation_error_placeholder" in msg for msg in messages))

    def test_compile_version_writes_merge_coverage(self) -> None:
        from app.services.skill_service import compile_version

        row = {
            "clinical_intent": "intent",
            "logic_notes": "notes",
            "rule_templates_json": json.dumps(
                [
                    {
                        "id": "md_rule_1",
                        "condition": "若出血则停药",
                        "rule_type": "decision",
                        "emits_finding": True,
                        "source_anchor": {"text_hash": "hash_a"},
                    }
                ]
            ),
            "risk_mapping_rules_json": json.dumps([]),
            "applicable_review_type": "stroke_medication_review",
        }
        with (
            patch("app.services.skill_service.fetch_one", return_value=row),
            patch(
                "app.services.skill_service.compile_skill",
                return_value={"rules": [{"id": "new_x", "source_anchor": {"text_hash": "hash_a"}, "condition": "x"}]},
            ),
            patch("app.services.skill_service.validate_compiled_skill", return_value=("pass", [])),
            patch("app.services.skill_service.execute") as execute_mock,
        ):
            out = compile_version(object(), "skill-1", "ver-1")

        self.assertIn("merge_coverage", out)
        self.assertEqual(out["merge_coverage"], 1.0)
        dsl_json = execute_mock.call_args[0][2][0]
        stored = json.loads(dsl_json)
        self.assertEqual(stored.get("compile_meta", {}).get("merge_coverage"), 1.0)




    def test_medical_markdown_import_passes_skill_config_to_version(self) -> None:
        from app.services import skill_service

        captured_payload: dict = {}

        def _capture_version(_conn, _skill_id, payload):
            captured_payload.update(payload)
            return "ver-1"

        with (
            patch.object(skill_service, "_create_skill_with_retry", return_value=("skill-1", "code-1")),
            patch.object(skill_service, "create_skill_version", side_effect=_capture_version),
            patch.object(skill_service, "compile_version", return_value={"validation_result": "pass", "validation_messages": []}),
            patch.object(skill_service, "_write_import_source_file", return_value=("file-1", "/tmp/skill.md")),
            patch.object(skill_service, "_create_auto_sandbox_run_for_import", return_value=True),
        ):
            skill_service._create_medical_skill(
                object(),
                "skill.md",
                "# 用药分析\n\n若存在风险则提示。",
                None,
                {
                    "skill_config": {
                        "pipeline_plan_status": "valid",
                        "pipeline_plan": {"steps": [{"step": "llm_reason"}]},
                    },
                    "applicable_review_type": "stroke_medication_review",
                    "capability_type": "pharma_analysis",
                },
            )

        self.assertEqual(captured_payload["skill_config"]["pipeline_plan_status"], "valid")
        self.assertEqual(captured_payload["skill_config"]["pipeline_plan"]["steps"][0]["step"], "llm_reason")

    def test_general_markdown_import_rejects_chart_qc_auto_publish(self) -> None:
        from app.services import skill_service

        with self.assertRaises(ValueError) as ctx:
            skill_service._create_general_skill(
                object(),
                "chart-qc.md",
                "# Chart QC\n\n规则内容",
                None,
                {
                    "capability_type": "chart_qc",
                    "applicable_review_type": "chart_qc_case_review",
                },
            )

        self.assertEqual(str(ctx.exception), "chart_qc_markdown_import_requires_nl_authoring")

    def test_general_markdown_import_allows_chart_qc_materialized_draft(self) -> None:
        from app.services import skill_service

        with (
            patch.object(skill_service, "_create_skill_with_retry", return_value=("skill-1", "code-1")),
            patch.object(skill_service, "_write_import_source_file", return_value=("file-1", "/tmp/skill.md")),
            patch.object(skill_service, "create_skill_package", return_value="pkg-1"),
            patch.object(skill_service, "update_skill_package_materialization"),
            patch.object(skill_service, "_create_general_version", return_value="ver-1") as create_version,
        ):
            result = skill_service._create_general_skill(
                object(),
                "chart-qc.md",
                "# Chart QC\n\n规则内容",
                None,
                {
                    "capability_type": "chart_qc",
                    "applicable_review_type": "chart_qc_case_review",
                    "materialize_package": True,
                },
            )

        self.assertEqual(result["version_id"], "ver-1")
        self.assertFalse(create_version.call_args.kwargs["is_published"])



















if __name__ == "__main__":
    unittest.main()
