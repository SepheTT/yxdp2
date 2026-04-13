"""Integration test for import-checkpoints full chain via TestClient.

Tests the complete flow: preview → confirm → authoring reload → validate,
including append dedup and replace_standard, using mocked DB.
"""
from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch, call

from fastapi import FastAPI
from fastapi.testclient import TestClient


SAMPLE_MD = """\
# 标准名称：联调测试标准

## 入院记录
- [不合理] QC-INT-001｜主诉缺失或不完整
  引用：第三章第一节
- [严重不合理] QC-INT-002｜现病史缺少关键时间线
  引用：第三章第一节第5条

## 出院记录
- [需关注] QC-INT-010｜出院诊断不完整
"""


def _mock_member():
    from app.schemas.auth import CurrentUser
    return CurrentUser(
        user_id="admin", role="admin", display_name="Admin",
        auth_method="test", department="pharmacy", is_department_head=False,
    )


class TestImportChainIntegration(unittest.TestCase):
    """Full chain: preview → confirm → check schema → second append → replace."""

    def setUp(self):
        from app.api.v1.chart_studio import router

        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()
        from app.api.deps import get_current_user, get_db
        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _mock_member

        self._skill = {"skill_id": "sk-test", "skill_name": "Test Skill",
                       "owner_user_id": "admin", "visibility_scope": "user", "status": "draft"}
        self._empty_version = {
            "skill_version_id": "ver-base",
            "skill_id": "sk-test",
            "reasoning_schema_json": None,
            "section_schema_json": json.dumps({
                "sections": [{"section_type": "admission", "semantic_roles": ["admission_record"]}]
            }),
        }

    def tearDown(self):
        self.app.dependency_overrides.clear()

    def _do_preview(self, content=SAMPLE_MD, **extra):
        payload = {
            "mode": "preview",
            "source_format": "markdown",
            "file_name": "test.md",
            "content": content,
            **extra,
        }
        return self.client.post("/api/v1/chart-studio/sk-test/import-checkpoints", json=payload)

    def _do_confirm(self, base_version_id, content=SAMPLE_MD, strategy="append"):
        payload = {
            "mode": "confirm",
            "source_format": "markdown",
            "file_name": "test.md",
            "content": content,
            "conflict_strategy": strategy,
            "base_version_id": base_version_id,
        }
        return self.client.post("/api/v1/chart-studio/sk-test/import-checkpoints", json=payload)

    @patch("app.api.v1.chart_studio.create_skill_version", return_value="ver-new-1")
    @patch("app.api.v1.chart_studio.utc_now_iso", return_value="2026-04-09")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_full_preview_confirm_chain(self, mock_fetch, mock_access, mock_utc, mock_create_ver):
        """preview → confirm → verify schema has imported units with correct fields."""
        mock_access.return_value = None

        # Preview: 2 calls (skill lookup + latest version)
        mock_fetch.side_effect = [
            self._skill,
            self._empty_version,
        ]
        r = self._do_preview()
        self.assertEqual(r.status_code, 200, r.text)
        preview = r.json()["data"]["preview"]
        self.assertEqual(preview["standard_name"], "联调测试标准")
        self.assertEqual(preview["units_to_create"], 2)
        self.assertEqual(preview["checkpoints_to_create"], 3)
        base = preview["base_version_id"]
        self.assertEqual(base, "ver-base")

        # Confirm: 3 calls (skill + latest version + base version lookup)
        mock_fetch.side_effect = [
            self._skill,
            self._empty_version,
            self._empty_version,  # base version lookup — matches skill_id
        ]
        r2 = self._do_confirm(base)
        self.assertEqual(r2.status_code, 200, r2.text)
        imported = r2.json()["data"]["imported"]
        self.assertEqual(imported["units_created"], 2)
        self.assertEqual(imported["checkpoints_created"], 3)
        self.assertEqual(imported["base_version_id"], "ver-base")

        # Verify create_skill_version was called with correct reasoning_schema
        call_args = mock_create_ver.call_args
        self.assertEqual(call_args[0][1], "sk-test")  # skill_id
        schema = call_args[0][2]["reasoning_schema"]
        units = schema["reasoning_units"]
        self.assertEqual(len(units), 2)

        # Check imported fields
        u0 = units[0]
        self.assertIn("import_meta", u0)
        self.assertEqual(u0["import_meta"]["standard_name"], "联调测试标准")
        self.assertEqual(u0["import_meta"]["import_kind"], "quality_standard")
        cp0 = u0["checkpoints"][0]
        self.assertEqual(cp0["source"], "imported")
        self.assertIn("QC-INT-001", cp0["id"])
        self.assertEqual(cp0["rule_ref"], "QC-INT-001")
        self.assertEqual(cp0["reference"], "第三章第一节")
        self.assertEqual(cp0["severity"], "不合理")

        cp1 = u0["checkpoints"][1]
        self.assertEqual(cp1["severity"], "严重不合理")
        self.assertEqual(cp1["reference"], "第三章第一节第5条")

        # Check section_selectors for 入院记录 (admission_record should be mapped)
        self.assertTrue(len(u0["section_selectors"]) > 0, "入院记录 should have section_selectors")
        self.assertIn("admission_record", u0["section_selectors"][0]["values"])

        # Check 出院记录 unit
        u1 = units[1]
        self.assertEqual(u1["checkpoints"][0]["severity"], "需关注")

    @patch("app.api.v1.chart_studio.create_skill_version")
    @patch("app.api.v1.chart_studio.utc_now_iso", return_value="2026-04-09")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_double_append_no_duplicates(self, mock_fetch, mock_access, mock_utc, mock_create_ver):
        """Append same standard twice — no duplicate unit_ids or checkpoint_ids."""
        mock_access.return_value = None
        mock_create_ver.side_effect = ["ver-after-1", "ver-after-2"]

        # First import
        mock_fetch.side_effect = [self._skill, self._empty_version, self._empty_version]
        r1 = self._do_confirm("ver-base")
        self.assertEqual(r1.status_code, 200, r1.text)
        schema_after_1 = mock_create_ver.call_args_list[0][0][2]["reasoning_schema"]

        # Second import — existing_schema now has the first import's units
        version_after_1 = dict(self._empty_version, reasoning_schema_json=json.dumps(schema_after_1))
        mock_fetch.side_effect = [self._skill, version_after_1, version_after_1]
        r2 = self._do_confirm("ver-base", strategy="append")
        self.assertEqual(r2.status_code, 200, r2.text)
        schema_after_2 = mock_create_ver.call_args_list[1][0][2]["reasoning_schema"]

        units = schema_after_2["reasoning_units"]
        unit_ids = [u["unit_id"] for u in units]
        self.assertEqual(len(unit_ids), 4, f"Expected 4 units, got {len(unit_ids)}: {unit_ids}")
        self.assertEqual(len(set(unit_ids)), 4, f"Duplicate unit_ids: {unit_ids}")

        all_cpids = []
        for u in units:
            for cp in u.get("checkpoints", []):
                all_cpids.append(cp["id"])
        self.assertEqual(len(set(all_cpids)), len(all_cpids), f"Duplicate cpids: {all_cpids}")

    @patch("app.api.v1.chart_studio.create_skill_version")
    @patch("app.api.v1.chart_studio.utc_now_iso", return_value="2026-04-09")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_replace_standard_removes_old(self, mock_fetch, mock_access, mock_utc, mock_create_ver):
        """replace_standard should remove old imported units from same standard."""
        mock_access.return_value = None
        mock_create_ver.side_effect = ["ver-1", "ver-2"]

        # First import
        mock_fetch.side_effect = [self._skill, self._empty_version, self._empty_version]
        self._do_confirm("ver-base")
        schema_1 = mock_create_ver.call_args_list[0][0][2]["reasoning_schema"]

        # Replace
        ver_with_import = dict(self._empty_version, reasoning_schema_json=json.dumps(schema_1))
        mock_fetch.side_effect = [self._skill, ver_with_import, ver_with_import]
        r = self._do_confirm("ver-base", strategy="replace_standard")
        self.assertEqual(r.status_code, 200)
        schema_2 = mock_create_ver.call_args_list[1][0][2]["reasoning_schema"]

        # Should still have exactly 2 units (the replacement), not 4
        units = schema_2["reasoning_units"]
        self.assertEqual(len(units), 2, f"Expected 2 units after replace, got {len(units)}")
        # All should be from the new import
        for u in units:
            self.assertIn("import_meta", u)

    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_cross_skill_base_version_rejected(self, mock_fetch, mock_access):
        """base_version_id from another skill must be rejected."""
        mock_access.return_value = None
        mock_fetch.side_effect = [
            self._skill,           # skill lookup
            self._empty_version,   # latest version
            None,                  # base version lookup — not found for this skill
        ]
        r = self._do_confirm("ver-from-other-skill")
        self.assertEqual(r.status_code, 404)
        self.assertIn("不存在或不属于当前技能", r.json().get("detail", ""))


class TestFindingSourcePropagation(unittest.TestCase):
    """Verify rule_ref/reference/source propagate through runtime finding construction."""

    def test_parse_review_response_propagates_imported_fields(self):
        """Finding from imported checkpoint carries source/rule_ref/reference."""
        from app.graph.nodes.run_reasoning_units import _parse_review_response

        unit = {
            "unit_name": "入院记录",
            "checkpoints": [
                {"id": "QC-001", "check": "主诉缺失", "severity": "不合理",
                 "source": "imported", "rule_ref": "规则0038", "reference": "第三章第一节"},
            ],
        }
        raw = json.dumps({"results": [
            {"id": "QC-001", "reasoning": "结论：[issue] 病历中主诉记录不完整", "recommendation": "补充主诉", "severity": "不合理"},
        ]})
        parsed = _parse_review_response(raw, unit, "chart_qc", 0, checkpoints=unit["checkpoints"])
        findings = parsed["findings"]
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f["source"], "imported")
        self.assertEqual(f["rule_ref"], "规则0038")
        self.assertEqual(f["reference"], "第三章第一节")
        self.assertEqual(f["trigger_conditions"][0]["source"], "imported")
        self.assertEqual(f["trigger_conditions"][0]["rule_ref"], "规则0038")

    def test_checkpoint_severity_takes_priority_over_llm_severity(self):
        """Checkpoint-defined severity must override LLM-returned severity for risk_level."""
        from app.graph.nodes.run_reasoning_units import _parse_review_response

        unit = {
            "unit_name": "检查",
            "checkpoints": [
                {"id": "5.1", "check": "消化道出血后调整", "severity": "严重不合理",
                 "source": "inline", "rule_ref": "", "reference": ""},
            ],
        }
        # LLM returns severity="high" (English) instead of "严重不合理" (Chinese)
        raw = json.dumps({"results": [
            {"id": "5.1", "reasoning": "结论：[issue] 出血后方案调整不合理",
             "recommendation": "调整", "severity": "high"},
        ]})
        parsed = _parse_review_response(raw, unit, "review", 0, checkpoints=unit["checkpoints"])
        findings = parsed["findings"]
        self.assertEqual(len(findings), 1)
        # Must be "high" from _severity_to_risk("严重不合理"), not "low" from _severity_to_risk("high")
        self.assertEqual(findings[0]["risk_level"], "high")

    def test_llm_severity_fallback_when_checkpoint_has_none(self):
        """If checkpoint has no severity, LLM-returned severity is used as fallback."""
        from app.graph.nodes.run_reasoning_units import _parse_review_response

        unit = {
            "unit_name": "检查",
            "checkpoints": [
                {"id": "X.1", "check": "某检查", "source": "inline", "rule_ref": ""},
                # Note: no "severity" key
            ],
        }
        raw = json.dumps({"results": [
            {"id": "X.1", "reasoning": "结论：[issue] 问题",
             "recommendation": "修复", "severity": "不合理"},
        ]})
        parsed = _parse_review_response(raw, unit, "review", 0, checkpoints=unit["checkpoints"])
        findings = parsed["findings"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["risk_level"], "medium")  # "不合理" → medium

    def test_parse_review_response_supports_needs_plan_inline_label(self):
        """A platform conclusion labeled [needs_plan] must stay needs_plan."""
        from app.graph.nodes.run_reasoning_units import _parse_review_response

        unit = {
            "unit_name": "出血后抗栓处理",
            "checkpoints": [
                {"id": "BL-02", "check": "恢复二级预防计划是否具体", "severity": "不合理"},
            ],
        }
        raw = json.dumps(
            {
                "results": [
                    {
                        "id": "BL-02",
                        "reasoning": "结论：[needs_plan] 出血管理期已使用PPI保护，但恢复二级预防的计划不够具体",
                        "recommendation": "建议明确恢复二级预防的时间点或门诊复评安排",
                        "severity": "不合理",
                    }
                ]
            },
            ensure_ascii=False,
        )

        parsed = _parse_review_response(raw, unit, "stroke_medication_review", 0, checkpoints=unit["checkpoints"])
        findings = parsed["findings"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(parsed["results"][0]["result"], "needs_plan")
        self.assertEqual(findings[0]["finding_type"], "needs_plan")
        self.assertGreater(findings[0]["confidence_score"], 0.6)

    def test_make_completion_finding_propagates_imported_fields(self):
        """Missing checkpoint finding still carries imported fields."""
        from app.graph.nodes.run_reasoning_units import _make_completion_finding

        f = _make_completion_finding(
            unit_name="入院记录", review_type="chart_qc", unit_idx=0,
            checkpoint_id="QC-001", checkpoint_text="主诉缺失", severity="不合理",
            finding_type="insufficient_info", reasoning_path="LLM 未返回该检查点",
            rule_ref="规则0038", reference="第三章第一节", source="imported",
        )
        self.assertEqual(f["source"], "imported")
        self.assertEqual(f["rule_ref"], "规则0038")
        self.assertEqual(f["reference"], "第三章第一节")
        self.assertEqual(f["trigger_conditions"][0]["source"], "imported")

    def test_finding_source_extraction_from_trigger_conditions(self):
        """review_service extracts source from trigger_conditions[0]."""
        from app.services.review_service import to_shared_safe_detail

        detail = {
            "run_id": "test-run",
            "findings": [{
                "finding_id": "f1",
                "trigger_conditions": [
                    {"checkpoint_id": "QC-001", "source": "imported", "rule_ref": "规则0038", "reference": "第三章"},
                ],
            }],
            "platform_document_outputs": [{"unit_name": "summary", "output": {"title": "test"}}],
            "doctor_report": {},
        }
        # Extract source (simulates what get_review_detail does)
        for finding in detail["findings"]:
            tc0 = finding["trigger_conditions"][0] if finding["trigger_conditions"] else {}
            if isinstance(tc0, dict):
                finding.setdefault("source", tc0.get("source"))
                finding.setdefault("rule_ref", tc0.get("rule_ref"))

        self.assertEqual(detail["findings"][0]["source"], "imported")
        self.assertEqual(detail["findings"][0]["rule_ref"], "规则0038")

        # Shared-safe returns empty list for platform_document_outputs
        safe = to_shared_safe_detail(detail)
        self.assertEqual(safe.get("platform_document_outputs"), [])


class TestPlatformFindingNotDowngradedByHeuristic(unittest.TestCase):
    """Regression: platform findings must survive _validate_completion without
    being downgraded by chart-keyword heuristics — matching bind_evidence,
    aggregate_findings, and assess_findings behavior."""

    def test_issue_finding_survives_validate_completion(self):
        """Simulates the real regression: cp=3.2 LLM says [issue] with clinical
        reasoning but NO 'chart keyword' in heading. Before fix: downgraded to
        insufficient_info. After fix: stays issue."""
        from app.graph.nodes.run_reasoning_units import _validate_completion

        parsed = {
            "parsed_ok": True,
            "results": [
                {
                    "id": "3.2",
                    "result": "fail",
                    "evidence": "",
                    "reasoning": (
                        "结论：[issue] 双联抗血小板治疗疗程不足\n"
                        "人话解释：疗程仅14天，低于指南21-90天\n"
                        "判定依据：根据指南推荐21-90天"
                        # NOTE: no "病历具体情况" heading — this is the exact case
                        # that previously triggered false downgrade
                    ),
                    "severity": "严重不合理",
                },
            ],
            "findings": [
                {
                    "finding_type": "issue",
                    "risk_level": "high",
                    "_source_unit": "抗血小板治疗评估",
                    "_checkpoint_id": "3.2",
                    "_checkpoint_severity": "严重不合理",
                    "reasoning_path": "结论：[issue] 双联抗血小板治疗疗程不足",
                    "review_type": "stroke_medication_review",
                    "evidence_queries": [],
                    "_source_unit_idx": 2,
                    "_checkpoint_evidence": "",
                },
            ],
        }
        unit = {
            "unit_name": "抗血小板治疗评估",
            "checkpoints": [{"id": "3.2", "check": "双抗疗程", "severity": "严重不合理"}],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        state = {}
        findings = _validate_completion(parsed, unit, "stroke_medication_review", 2, state)

        issue_findings = [f for f in findings if f.get("_checkpoint_id") == "3.2"]
        self.assertEqual(len(issue_findings), 1)
        self.assertEqual(issue_findings[0]["finding_type"], "issue")
        self.assertEqual(issue_findings[0]["risk_level"], "high")

    def test_full_pipeline_platform_issue_preserved(self):
        """End-to-end: parse → validate → finding stays issue for platform unit."""
        from app.graph.nodes.run_reasoning_units import _parse_review_response, _validate_completion

        unit = {
            "unit_name": "出院二级预防评估",
            "unit_type": "review",
            "checkpoints": [
                {"id": "6.1", "check": "出院抗血小板", "severity": "严重不合理",
                 "source": "inline", "rule_ref": ""},
                {"id": "6.2", "check": "出院他汀", "severity": "严重不合理",
                 "source": "inline", "rule_ref": ""},
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        raw = json.dumps({"results": [
            {"id": "6.1", "reasoning": "结论：[issue] 出院时未开具抗血小板药物\n判定依据：二级预防指南",
             "recommendation": "恢复抗血小板", "severity": "high"},
            {"id": "6.2", "reasoning": "结论：[issue] 出院时停他汀\n判定依据：需延续降脂",
             "recommendation": "延续他汀", "severity": "high"},
        ]})

        parsed = _parse_review_response(raw, unit, "stroke", 5, checkpoints=unit["checkpoints"])
        state = {}
        findings = _validate_completion(parsed, unit, "stroke", 5, state)

        issue_findings = [f for f in findings if f["finding_type"] == "issue"]
        self.assertEqual(len(issue_findings), 2, f"Expected 2 issues, got: {[(f['_checkpoint_id'], f['finding_type']) for f in findings]}")
        for f in issue_findings:
            self.assertEqual(f["risk_level"], "high")
            self.assertTrue(f.get("_source_unit"))


if __name__ == "__main__":
    unittest.main()
