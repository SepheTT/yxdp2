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

    def test_debug_override_requires_nonempty_reason(self) -> None:
        from app.services.review_service import _sanitize_debug_override_runtime

        runtime = {
            "debug_override_reason": "   ",
            "debug_override_authorized": True,
            "debug_override_actor": "x",
        }
        out = _sanitize_debug_override_runtime(runtime)
        self.assertIsNone(out.get("debug_override_reason"))
        self.assertFalse(out.get("debug_override_authorized"))

    def test_debug_override_requires_authorization(self) -> None:
        from app.services.review_service import _sanitize_debug_override_runtime

        runtime = {"debug_override_reason": "legacy", "debug_override_authorized": False}
        with self.assertRaises(ValueError):
            _sanitize_debug_override_runtime(runtime)

    def test_find_selected_skill_uses_frozen_skill_version_id(self) -> None:
        from app.graph.nodes import load_skill_version as node

        expected = {"skill_id": "skill-1", "skill_version_id": "ver-frozen"}
        with patch.object(node, "fetch_one", return_value=expected) as mock_fetch:
            row = node._find_selected_published_skill(
                object(),
                "stroke_medication_review",
                ["skill-1"],
                {"skill-1": "ver-frozen"},
            )

        self.assertEqual(row, expected)
        sql = mock_fetch.call_args.args[1]
        params = mock_fetch.call_args.args[2]
        self.assertIn("sv.skill_version_id = %s", sql)
        self.assertEqual(params, ("stroke_medication_review", "skill-1", "ver-frozen"))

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

    def test_load_skill_version_blocks_non_actionable_without_override(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        row = {
            "skill_id": "skill-1",
            "skill_code": "brain1",
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "compiled_dsl_json": "{}",
            "validation_result": "pass",
            "bound_doc_count": 1,
        }
        state = {"review_types": ["stroke_medication_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.loads_json", return_value={"rules": [{"check": "输入项", "rule_type": "info_check", "emits_finding": False}]}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        self.assertTrue(out.get("flags", {}).get("blocked"))
        self.assertEqual(out.get("errors", [])[0].get("error_type"), "skill_rules_non_actionable")

    def test_load_skill_version_allows_artifact_only_skill(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        row = {
            "skill_id": "skill-edu",
            "skill_code": "edu",
            "skill_version_id": "ver-edu",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps(
                {
                    "artifact": {
                        "artifact_kind": "pharma_education_card",
                        "sections": [{"section_id": "safety", "title": "安全提醒"}],
                    },
                    "rules": [
                        {
                            "rule_id": "education_card",
                            "checkpoint": "生成用药教育卡",
                            "rule_type": "artifact",
                            "emits_artifact": True,
                            "emits_finding": False,
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            "validation_result": "pass",
            "bound_doc_count": 1,
            "skill_scope": "case",
            "capability_type": "pharma_education",
            "runtime_bundle_json": None,
            "authoring_bundle_json": None,
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "reasoning_schema_json": None,
            "clinical_intent": "生成用药教育卡",
            "logic_notes": "",
        }
        state = {"review_types": ["pharma_education_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch(
                "app.graph.nodes.load_skill_version.resolve_case_skill_resources",
                return_value={
                    "skill_config": {
                        "artifact_contract": {
                            "emits_artifact": True,
                            "artifact_kind": "pharma_education_card",
                            "template_id": "tpl-edu",
                        }
                    }
                },
            ),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        self.assertFalse(out.get("flags", {}).get("blocked", False))
        meta = out.get("skill_meta_bundle", {}).get("pharma_education_case_review", {})
        self.assertEqual(meta.get("reasoning_mode"), "platform_prompt")
        self.assertTrue(meta.get("emits_artifact"))
        units = ((meta.get("reasoning_schema") or {}).get("reasoning_units") or [])
        self.assertEqual(units[0].get("unit_type"), "education")

    def test_load_skill_version_override_allows_non_actionable(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        row = {
            "skill_id": "skill-1",
            "skill_code": "brain1",
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "compiled_dsl_json": "{}",
            "validation_result": "pass",
            "bound_doc_count": 1,
        }
        state = {
            "review_types": ["stroke_medication_review"],
            "runtime_options": {
                "debug_override_reason": "legacy_migration",
                "debug_override_authorized": True,
                "debug_override_actor": "unit_test",
                "debug_override_source": "tests",
                "debug_override_requested_at": "2026-02-26T00:00:00Z",
            },
        }
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.loads_json", return_value={"rules": [{"check": "输入项", "rule_type": "info_check", "emits_finding": False}]}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        self.assertFalse(out.get("flags", {}).get("blocked", False))
        self.assertTrue(
            any(item.get("type") == "non_actionable_skill_debug_override" for item in out.get("warnings", []))
        )

    def test_load_skill_version_reason_without_authorization_is_blocked(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        row = {
            "skill_id": "skill-1",
            "skill_code": "brain1",
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "compiled_dsl_json": "{}",
            "validation_result": "pass",
            "bound_doc_count": 1,
        }
        state = {
            "review_types": ["stroke_medication_review"],
            "runtime_options": {"debug_override_reason": "legacy_migration", "debug_override_authorized": False},
        }
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.loads_json", return_value={"rules": [{"check": "输入项", "rule_type": "info_check", "emits_finding": False}]}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())
        self.assertTrue(out.get("flags", {}).get("blocked"))
        self.assertEqual(out.get("errors", [])[0].get("error_type"), "debug_override_unauthorized")

    def test_load_skill_version_hydrates_platform_authoring_fields(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        row = {
            "skill_id": "skill-1",
            "skill_code": "brain1",
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": [{"check": "给药方案", "emits_finding": True}]}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "bound_doc_count": 1,
            "section_schema_json": json.dumps({"schema_id": "chart_qc_inpatient_v1"}),
            "facts_contract_json": json.dumps({"required_facts": ["chief_complaint"]}),
            "report_template_json": json.dumps({"sections": [{"key": "summary"}]}),
            "authoring_meta_json": json.dumps({"checkpoints": ["draft"]}),
        }
        state = {"review_types": ["stroke_medication_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        bundle = out.get("skill_authoring_bundle", {}).get("stroke_medication_review", {})
        self.assertEqual(bundle.get("section_schema", {}).get("schema_id"), "chart_qc_inpatient_v1")
        self.assertEqual(bundle.get("facts_contract", {}).get("required_facts"), ["chief_complaint"])
        self.assertEqual(bundle.get("report_template", {}).get("sections", [])[0].get("key"), "summary")
        self.assertEqual(bundle.get("authoring_meta", {}).get("checkpoints"), ["draft"])

    def test_load_skill_version_infers_shandong_legacy_contract_from_template(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        row = {
            "skill_id": "skill-1",
            "skill_code": "shandong-qc",
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": [{"check": "山东质控", "emits_finding": True}]}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "bound_doc_count": 1,
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": json.dumps({"template_id": "shandong_chart_qc_v1"}),
            "authoring_meta_json": None,
            "facts_contract_id": None,
            "catalog_id": None,
            "catalog_version": None,
            "catalog_hash": None,
            "report_template_id": None,
            "method_compile_hash": "hash-1",
        }
        state = {"review_types": ["chart_qc_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        self.assertEqual(out.get("facts_contract_id"), "shandong_chart_qc_v1")
        self.assertEqual(out.get("catalog_id"), "__legacy_no_catalog__")
        self.assertEqual(out.get("report_template_id"), "shandong_chart_qc_v1")
        self.assertEqual(out.get("method_compile_hash"), "hash-1")

    def test_load_skill_version_preserves_linear_artifact_archetype_bundle(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version
        from app.skill_runtime.archetypes import build_linear_artifact_authoring_bundle
        from app.skill_runtime.blueprints import get_blueprint

        authoring_bundle = build_linear_artifact_authoring_bundle(
            blueprint=get_blueprint("inpatient_medication_record") or {},
            template_parameters={"specialty_focus": "cardiology", "attention_points": ["用药时间轴"]},
        )
        row = {
            "skill_id": "skill-artifact",
            "skill_code": "artifact",
            "skill_version_id": "ver-artifact",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": [], "artifact_first": True}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "medication_analysis",
            "bound_doc_count": 1,
            "runtime_bundle_json": None,
            "authoring_bundle_json": json.dumps(authoring_bundle, ensure_ascii=False),
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "reasoning_schema_json": None,
            "clinical_intent": "住院药历",
            "logic_notes": "",
            "output_object_types_json": json.dumps(["review_artifact"]),
        }
        state = {"review_types": ["medication_analysis_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        bundle = out.get("skill_authoring_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(bundle.get("builder_version"), "archetype_v1")
        self.assertEqual(bundle.get("archetype"), "linear_artifact")
        self.assertEqual(bundle.get("archetype_config", {}).get("template_parameters", {}).get("specialty_focus"), "cardiology")
        self.assertFalse(out.get("flags", {}).get("blocked", False))
        meta = out.get("skill_meta_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(meta.get("reasoning_mode"), "artifact_only")
        self.assertTrue(meta.get("emits_artifact"))
        self.assertEqual(meta.get("runtime_bundle_source"), "linear_artifact_archetype")

    def test_load_skill_version_preserves_decision_tree_archetype_bundle(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version
        from app.skill_runtime.archetypes import build_decision_tree_authoring_bundle

        authoring_bundle = build_decision_tree_authoring_bundle(template_id="ppi_sup_decision_tree_v1")
        row = {
            "skill_id": "skill-tree",
            "skill_code": "ppi-tree",
            "skill_version_id": "ver-tree",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": [], "artifact_first": True}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "medication_analysis",
            "bound_doc_count": 1,
            "runtime_bundle_json": None,
            "authoring_bundle_json": json.dumps(authoring_bundle, ensure_ascii=False),
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "reasoning_schema_json": None,
            "clinical_intent": "PPI/SUP 决策树",
            "logic_notes": "",
            "output_object_types_json": json.dumps(["review_artifact"]),
        }
        state = {"review_types": ["medication_analysis_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        bundle = out.get("skill_authoring_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(bundle.get("builder_version"), "archetype_v1")
        self.assertEqual(bundle.get("archetype"), "decision_tree")
        self.assertFalse(out.get("flags", {}).get("blocked", False))
        meta = out.get("skill_meta_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(meta.get("reasoning_mode"), "artifact_only")
        self.assertTrue(meta.get("emits_artifact"))
        self.assertEqual(meta.get("runtime_bundle_source"), "decision_tree_archetype")

    def test_load_skill_version_preserves_weighted_scoring_archetype_bundle(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version
        from app.skill_runtime.archetypes import build_weighted_scoring_authoring_bundle

        authoring_bundle = build_weighted_scoring_authoring_bundle(
            template_id="centralized_procurement_weighted_scoring_v1"
        )
        row = {
            "skill_id": "skill-score",
            "skill_code": "drug-score",
            "skill_version_id": "ver-score",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": [], "artifact_first": True}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "medication_analysis",
            "bound_doc_count": 1,
            "runtime_bundle_json": None,
            "authoring_bundle_json": json.dumps(authoring_bundle, ensure_ascii=False),
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "reasoning_schema_json": None,
            "clinical_intent": "集采药品综合评分",
            "logic_notes": "",
            "output_object_types_json": json.dumps(["review_artifact"]),
        }
        state = {"review_types": ["medication_analysis_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        bundle = out.get("skill_authoring_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(bundle.get("builder_version"), "archetype_v1")
        self.assertEqual(bundle.get("archetype"), "weighted_scoring")
        meta = out.get("skill_meta_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(meta.get("reasoning_mode"), "artifact_only")
        self.assertTrue(meta.get("emits_artifact"))
        self.assertEqual(meta.get("runtime_bundle_source"), "weighted_scoring_archetype")

    def test_load_skill_version_archetype_bundle_wins_over_artifact_contract_metadata(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version
        from app.skill_runtime.archetypes import build_weighted_scoring_authoring_bundle

        authoring_bundle = build_weighted_scoring_authoring_bundle(
            template_id="centralized_procurement_weighted_scoring_v1"
        )
        row = {
            "skill_id": "skill-score",
            "skill_code": "drug-score",
            "skill_version_id": "ver-score",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps(
                {
                    "rules": [],
                    "artifact": {"artifact_kind": "drug_procurement_evaluation_report"},
                }
            ),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "medication_analysis",
            "bound_doc_count": 1,
            "runtime_bundle_json": None,
            "authoring_bundle_json": json.dumps(authoring_bundle, ensure_ascii=False),
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "reasoning_schema_json": None,
            "clinical_intent": "集采药品综合评分",
            "logic_notes": "",
            "output_object_types_json": json.dumps(["review_artifact"]),
        }
        state = {"review_types": ["medication_analysis_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch(
                "app.graph.nodes.load_skill_version.resolve_case_skill_resources",
                return_value={"skill_config": {"artifact_contract": {"emits_artifact": True}}},
            ),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        meta = out.get("skill_meta_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(meta.get("reasoning_mode"), "artifact_only")
        self.assertEqual(meta.get("runtime_bundle_source"), "weighted_scoring_archetype")
        self.assertNotIn("reasoning_schema", meta)

    def test_load_skill_version_archetype_bundle_wins_over_reasoning_schema_metadata(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version
        from app.skill_runtime.archetypes import build_weighted_scoring_authoring_bundle

        authoring_bundle = build_weighted_scoring_authoring_bundle(
            template_id="centralized_procurement_weighted_scoring_v1"
        )
        row = {
            "skill_id": "skill-score",
            "skill_code": "drug-score",
            "skill_version_id": "ver-score",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": [], "artifact_first": True}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "medication_analysis",
            "bound_doc_count": 1,
            "runtime_bundle_json": None,
            "authoring_bundle_json": json.dumps(authoring_bundle, ensure_ascii=False),
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "reasoning_schema_json": json.dumps({"reasoning_units": [{"unit_id": "legacy"}]}),
            "clinical_intent": "集采药品综合评分",
            "logic_notes": "",
            "output_object_types_json": json.dumps(["review_artifact"]),
        }
        state = {"review_types": ["medication_analysis_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        meta = out.get("skill_meta_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(meta.get("reasoning_mode"), "artifact_only")
        self.assertEqual(meta.get("runtime_bundle_source"), "weighted_scoring_archetype")
        self.assertNotIn("reasoning_schema", meta)

    def test_load_skill_version_preserves_edited_decision_tree_archetype_bundle(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version
        from app.skill_runtime.archetypes import build_decision_tree_authoring_bundle

        authoring_bundle = build_decision_tree_authoring_bundle(template_id="ppi_sup_decision_tree_v1")
        criterion = next(
            item
            for item in authoring_bundle["archetype_config"]["criteria"]
            if item["id"] == "active_gi_bleeding"
        )
        criterion["keywords"] = ["柏油样便"]
        authoring_bundle["local_extensions"] = [
            {
                "id": "decision_tree_light_edit",
                "applies_to": "criteria_actions_reassessment",
                "content": {"method": "safe_light_editor_v1"},
            }
        ]
        row = {
            "skill_id": "skill-tree",
            "skill_code": "ppi-tree",
            "skill_version_id": "ver-tree-edited",
            "version_label": "phase3b-edit-20260507T120000",
            "compiled_dsl_json": json.dumps(
                {"rules": [], "artifact_first": True, "builder_version": "archetype_v1", "archetype": "decision_tree"}
            ),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "medication_analysis",
            "bound_doc_count": 1,
            "runtime_bundle_json": None,
            "authoring_bundle_json": json.dumps(authoring_bundle, ensure_ascii=False),
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "reasoning_schema_json": None,
            "clinical_intent": "PPI/SUP 决策树",
            "logic_notes": "skill-builder phase3b-lite decision_tree light editor",
            "output_object_types_json": json.dumps(["review_artifact"]),
        }
        state = {"review_types": ["medication_analysis_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        bundle = out.get("skill_authoring_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(bundle.get("archetype"), "decision_tree")
        active = next(
            item
            for item in bundle.get("archetype_config", {}).get("criteria", [])
            if item.get("id") == "active_gi_bleeding"
        )
        self.assertEqual(active.get("keywords"), ["柏油样便"])
        meta = out.get("skill_meta_bundle", {}).get("medication_analysis_case_review", {})
        self.assertEqual(meta.get("reasoning_mode"), "artifact_only")
        self.assertTrue(meta.get("emits_artifact"))
        self.assertEqual(meta.get("runtime_bundle_source"), "decision_tree_archetype")

    def test_load_skill_version_falls_back_to_chart_qc_presets_when_platform_fields_missing(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        row = {
            "skill_id": "skill-1",
            "skill_code": "chart-qc",
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": [{"check": "病历质控", "emits_finding": True}]}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "bound_doc_count": 1,
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
        }
        state = {"review_types": ["chart_qc_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        bundle = out.get("skill_authoring_bundle", {}).get("chart_qc_case_review", {})
        self.assertEqual(bundle.get("section_schema", {}).get("schema_id"), "inpatient_cn_base_v1")
        self.assertEqual(bundle.get("facts_contract", {}).get("contract_id"), "chart_qc_inpatient_v1")
        self.assertEqual(bundle.get("report_template", {}).get("template_id"), "chart_qc_inpatient_v1")
        self.assertEqual(bundle.get("resolved_sources", {}).get("section_schema"), "preset")
        self.assertEqual(bundle.get("authoring_meta", {}).get("compat_mode"), "legacy_chart_qc_defaults")

    def test_load_skill_version_prefers_clinical_runtime_bundle(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version
        from app.services.clinical_method_bundle_service import build_clinical_method_bundle

        runtime_bundle = build_clinical_method_bundle(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            clinical_intent="bundle intent",
            logic_notes="bundle notes",
            section_schema={
                "schema_id": "bundle-schema",
                "sections": [
                    {
                        "section_type": "入院记录",
                        "keywords": ["入院记录"],
                        "semantic_roles": ["admission_record"],
                    }
                ],
            },
            facts_contract={"contract_id": "bundle-contract", "required_facts": ["chief_complaint"]},
            report_template={"template_id": "bundle-template", "sections": [{"key": "summary"}]},
            authoring_meta={"compat_mode": "legacy_chart_qc_adapter"},
            reasoning_schema={
                "reasoning_units": [
                    {"unit_id": "bundle-unit", "unit_name": "入院记录审查", "unit_type": "review", "checkpoints": []}
                ]
            },
            explicit_fields={"section_schema", "facts_contract", "report_template", "authoring_meta"},
        )
        row = {
            "skill_id": "skill-1",
            "skill_code": "chart-qc",
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": []}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "bound_doc_count": 1,
            "runtime_bundle_json": json.dumps(runtime_bundle),
            "authoring_bundle_json": json.dumps(runtime_bundle["authoring_bundle"]),
            "section_schema_json": json.dumps({"schema_id": "legacy-schema", "sections": []}),
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "reasoning_schema_json": None,
            "clinical_intent": "legacy intent",
            "logic_notes": "legacy notes",
        }
        state = {"review_types": ["chart_qc_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value={"skill_config": {}}),
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, object())

        bundle = out.get("skill_authoring_bundle", {}).get("chart_qc_case_review", {})
        meta = out.get("skill_meta_bundle", {}).get("chart_qc_case_review", {})
        self.assertEqual(bundle.get("section_schema", {}).get("schema_id"), "bundle-schema")
        self.assertEqual(meta.get("reasoning_mode"), "platform_prompt")
        self.assertEqual(meta.get("clinical_intent"), "bundle intent")
        self.assertEqual(meta.get("runtime_bundle_source"), "runtime_bundle")

    def test_build_document_sections_node_builds_bundle_for_chart_qc(self) -> None:
        """Verify the dedicated build_document_sections node builds the bundle.

        PR-A2b moved document_sections_bundle building from load_skill_version
        into a separate workflow node.
        """
        from app.graph.nodes.build_document_sections import build_document_sections
        from app.services.document_section_service import load_section_preset
        from app.services.skill_authoring_service import (
            load_facts_contract_preset,
            load_report_template_preset,
        )

        fixture_text = (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "document_sections"
            / "sample_inpatient_record_a.txt"
        ).read_text(encoding="utf-8")
        state = {
            "run_id": "test-run-1",
            "case_id": "test-case-1",
            "case_version": 1,
            "review_types": ["chart_qc_case_review"],
            "runtime_options": {},
            "parsed_text": fixture_text,
            "files": [{"original_name": "sample_inpatient_record_a.parsed.txt"}],
            "skill_authoring_bundle": {
                "chart_qc_case_review": {
                    "section_schema": load_section_preset("inpatient_cn_base_v1"),
                    "facts_contract": load_facts_contract_preset("chart_qc_inpatient_v1"),
                    "report_template": load_report_template_preset("chart_qc_inpatient_v1"),
                },
            },
            "document_sections_bundle": {},
        }
        conn = MagicMock()
        with (
            patch("app.graph.nodes.build_document_sections.get_cached_document_sections", return_value=None),
            patch("app.graph.nodes.build_document_sections.persist_document_sections_cache"),
        ):
            out = build_document_sections(state, conn)

        document_bundle = out.get("document_sections_bundle", {}).get("chart_qc_case_review", {})
        self.assertEqual(document_bundle.get("schema_id"), "inpatient_cn_base_v1")
        self.assertEqual(document_bundle.get("facts_contract_id"), "chart_qc_inpatient_v1")
        self.assertEqual(
            document_bundle.get("scan_summary", {}).get("source_file"),
            "sample_inpatient_record_a.parsed.txt",
        )
        self.assertGreater(document_bundle.get("scan_summary", {}).get("sections_found", 0), 0)
        self.assertGreater(len(document_bundle.get("batch_files") or []), 0)

    def test_load_skill_version_builds_review_scoped_rule_citation_registry(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        row = {
            "skill_id": "skill-1",
            "skill_code": "chart-qc",
            "skill_version_id": "ver-1",
            "version_label": "v1",
            "compiled_dsl_json": json.dumps({"rules": [{"check": "病历质控", "emits_finding": True}]}),
            "validation_result": "pass",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "bound_doc_count": 1,
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
        }
        resource_bundle = {
            "skill_config": {},
            "resolved_rule_assets": [{"rule_id": "rule-38", "collection_id": "collection-1"}],
            "resolved_rule_scope": {
                "requested_collection_ids": ["collection-1"],
                "resolved_collection_ids": ["collection-1"],
                "resolved_rule_ids": ["rule-38"],
                "source": "selected_collections",
            },
            "reference_scope": {"doc_ids": [], "collection_ids": [], "source": "skill_binding"},
            "resolved_data_sources": [],
            "errors": [],
            "warnings": [],
        }
        conn = object()
        state = {"review_types": ["chart_qc_case_review"], "runtime_options": {}}
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=row),
            patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources", return_value=resource_bundle),
            patch(
                "app.graph.nodes.load_skill_version.load_rule_citation_registry_from_db",
                return_value={"规则0038": [{"doc_title": "chart_qc_rules.xlsx"}]},
            ) as mock_load_registry,
            patch("app.graph.domain_profile.build_domain_profile", return_value=_DummyDomainProfile()),
        ):
            out = load_skill_version(state, conn)

        mock_load_registry.assert_called_once_with(
            conn,
            rule_ids=["rule-38"],
            collection_ids=["collection-1"],
            capability_type="chart_qc",
        )
        self.assertIn("规则0038", out.get("rule_citation_registry_bundle", {}).get("chart_qc_case_review", {}))
        self.assertEqual(
            out.get("skill_meta_bundle", {}).get("chart_qc_case_review", {}).get("resolved_rule_scope", {}).get("resolved_rule_ids"),
            ["rule-38"],
        )

    def test_run_skill_reasoning_fallback_warning_structured(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _run_legacy_fallback

        state = {
            "findings": [],
            "skill_dsl_bundle": {},
            "warnings": [],
        }
        patient_facts = {
            "chief_complaint": "test",
            "text_length": 10,
            "document_profile": {"coverage": {}},
            "document_signals": {},
        }
        with patch(
            "app.skills_runtime.rule_engine.run_rules",
            return_value=[{"finding_id": "f1", "review_type": "stroke_medication_review"}],
        ):
            count = _run_legacy_fallback(
                state,
                "stroke_medication_review",
                patient_facts,
                reason="unit_test",
            )
        self.assertEqual(count, 1)
        self.assertTrue(
            any(
                item.get("type") == "legacy_fallback_used"
                and item.get("fallback_finding_count") == 1
                for item in state.get("warnings", [])
            )
        )


if __name__ == "__main__":
    unittest.main()
