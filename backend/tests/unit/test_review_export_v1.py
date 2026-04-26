from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class ReviewExportV1Tests(unittest.TestCase):
    def test_export_review_markdown_filters_failed_skill_outputs_on_partial_failed(self) -> None:
        from app.services import review_service

        detail = {
            "status": "partial_failed",
            "clinical_outcome": "normal",
            "final_outcome": "normal",
            "overall_risk_level": "medium",
            "overall_summary": "部分完成",
            "model_info": "mock",
            "skill_versions_used": ["A v1", "B v1"],
            "kb_snapshot_id": "kb-1",
            "case_skill_runs": [
                {
                    "case_skill_run_id": "csr-ok",
                    "skill_id": "skill-ok",
                    "version_label": "A v1",
                    "capability_type": "pharma_education",
                    "status": "succeeded",
                },
                {
                    "case_skill_run_id": "csr-bad",
                    "skill_id": "skill-bad",
                    "version_label": "B v1",
                    "capability_type": "chart_qc",
                    "status": "failed",
                    "error_text": "boom",
                },
            ],
            "findings": [
                {
                    "finding_id": "f-ok",
                    "case_skill_run_id": "csr-ok",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "conclusion_text": "成功 finding",
                    "reasoning_path": "r",
                    "recommendation": "a",
                    "trigger_conditions": [],
                    "evidence": [],
                },
                {
                    "finding_id": "f-bad",
                    "case_skill_run_id": "csr-bad",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "conclusion_text": "失败 skill finding",
                    "reasoning_path": "r",
                    "recommendation": "a",
                    "trigger_conditions": [],
                    "evidence": [],
                },
            ],
            "artifacts": [
                {
                    "artifact_id": "art-ok",
                    "case_skill_run_id": "csr-ok",
                    "artifact_kind": "pharma_education_card",
                    "title": "用药教育卡",
                    "status": "draft",
                    "content_json": {"sections": [{"title": "安全提醒", "content": "按时服药"}]},
                },
                {
                    "artifact_id": "art-bad",
                    "case_skill_run_id": "csr-bad",
                    "artifact_kind": "bad",
                    "title": "不应导出",
                    "status": "draft",
                    "content_json": {"sections": [{"title": "bad", "content": "bad"}]},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmpdir, \
            patch.object(review_service, "get_review_detail", return_value=detail), \
            patch.object(review_service, "get_settings", return_value=SimpleNamespace(reports_dir=Path(tmpdir))):

            text = review_service.export_review_markdown(object(), "rr-1")

        self.assertIn("本次 review 部分 skill 失败", text)
        self.assertIn("成功 finding", text)
        self.assertNotIn("失败 skill finding", text)
        self.assertIn("用药教育卡", text)
        self.assertIn("按时服药", text)
        self.assertNotIn("不应导出", text)

    def test_doctor_markdown_appends_artifacts(self) -> None:
        from app.services import review_service

        detail = {
            "doctor_report": {"markdown": "# 医生报告"},
            "status": "success",
            "case_skill_runs": [{"case_skill_run_id": "csr-ok", "status": "succeeded"}],
            "artifacts": [
                {
                    "artifact_id": "art-ok",
                    "case_skill_run_id": "csr-ok",
                    "artifact_kind": "pharma_education_card",
                    "title": "教育卡",
                    "status": "draft",
                    "content_json": {"sections": [{"heading": "监测", "content": "复查 INR"}]},
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmpdir, \
            patch.object(review_service, "get_review_detail", return_value=detail), \
            patch.object(review_service, "get_settings", return_value=SimpleNamespace(reports_dir=Path(tmpdir))):

            text = review_service.export_doctor_markdown(object(), "rr-1")

        self.assertIn("# 医生报告", text)
        self.assertIn("教育卡", text)
        self.assertIn("复查 INR", text)


if __name__ == "__main__":
    unittest.main()
