from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import MagicMock, patch


class CaseReviewPdfAdapterTests(unittest.TestCase):
    def _run_row(self) -> dict:
        return {
            "external_run_id": "11111111-1111-1111-1111-111111111111",
            "tenant_id": "tenant-1",
            "exposure_id": "exposure-1",
            "facade_user_id": "external_facade:tenant-1",
            "skill_id": "review-skill-1",
            "skill_version_id": "review-version-1",
            "mode": "production",
            "idempotency_key": "idem-1",
            "request_json": json.dumps(
                {
                    "input": {
                        "case_name": "case A",
                        "patient_id_masked": "patient-1",
                        "patient_context": {"chief_complaint": "fever"},
                    },
                    "options": {"client_reference_id": "client-1"},
                }
            ),
            "runtime_options_json": json.dumps(
                {
                    "selected_skill_ids": ["review-skill-1"],
                    "kb_doc_ids": ["doc-1", "doc-2"],
                    "strict_mode": True,
                }
            ),
        }

    @patch("app.external.adapters._import_external_artifact_as_file", return_value={"file_id": "file-1"})
    def test_submit_imports_pdf_and_calls_review_helper(self, mock_import):
        from app.external.adapters import CaseReviewPdfAdapter

        captured: dict = {}

        async def fake_submit_external_review(conn, **kwargs):
            captured.update(kwargs)
            return {"kind": "review_run", "run_id": "review-run-1", "case_id": "case-1"}

        artifact = {
            "artifact_id": "artifact-1",
            "storage_key": "runs/tenant-1/ext/artifact-1",
            "original_name": "case.pdf",
        }
        with patch("app.services.review_service.submit_external_review", side_effect=fake_submit_external_review):
            ref = CaseReviewPdfAdapter().submit_or_run(MagicMock(), self._run_row(), [artifact])

        self.assertEqual(ref.kind, "review_run")
        self.assertEqual(ref.run_id, "review-run-1")
        mock_import.assert_called_once()
        self.assertEqual(captured["selected_skill_ids"], ["review-skill-1"])
        self.assertEqual(captured["kb_doc_ids"], ["doc-1", "doc-2"])
        self.assertEqual(captured["artifact_file_id"], "file-1")
        self.assertEqual(captured["external_run_id"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual(captured["request_options"]["skill_version_id"], "review-version-1")
        self.assertEqual(captured["request_options"]["patient_context"], {"chief_complaint": "fever"})

    @patch("app.external.adapters._case_review_kb_docs_required", return_value=False)
    @patch("app.external.adapters._import_external_artifact_as_file", return_value={"file_id": "file-1"})
    def test_submit_allows_empty_kb_doc_ids_when_launch_contract_does_not_need_kb(
        self,
        mock_import,
        _mock_kb_required,
    ):
        from app.external.adapters import CaseReviewPdfAdapter

        captured: dict = {}

        async def fake_submit_external_review(conn, **kwargs):
            captured.update(kwargs)
            return {"kind": "review_run", "run_id": "review-run-1", "case_id": "case-1"}

        row = self._run_row()
        row["runtime_options_json"] = json.dumps({"selected_skill_ids": ["review-skill-1"], "kb_doc_ids": []})
        artifact = {
            "artifact_id": "artifact-1",
            "storage_key": "runs/tenant-1/ext/artifact-1",
            "original_name": "case.pdf",
        }
        with patch("app.services.review_service.submit_external_review", side_effect=fake_submit_external_review):
            ref = CaseReviewPdfAdapter().submit_or_run(MagicMock(), row, [artifact])

        self.assertEqual(ref.kind, "review_run")
        mock_import.assert_called_once()
        self.assertEqual(captured["selected_skill_ids"], ["review-skill-1"])
        self.assertEqual(captured["kb_doc_ids"], [])

    def test_submit_rejects_missing_kb_doc_ids(self):
        from app.external.adapters import CaseReviewPdfAdapter

        row = self._run_row()
        row["runtime_options_json"] = json.dumps({"selected_skill_ids": ["review-skill-1"]})

        with self.assertRaisesRegex(ValueError, "kb_doc_ids"):
            CaseReviewPdfAdapter().submit_or_run(
                MagicMock(),
                row,
                [{"artifact_id": "artifact-1", "storage_key": "runs/t/e/a", "original_name": "case.pdf"}],
            )

    @patch("app.external.adapters.fetch_one")
    def test_sync_maps_blocked_review_to_public_blocked_error(self, mock_fetch_one):
        from app.external.adapters import CaseReviewPdfAdapter

        mock_fetch_one.return_value = {
            "run_id": "review-run-1",
            "status": "blocked",
            "final_outcome": "blocked",
            "overall_risk_level": None,
            "overall_summary": "blocked by guardrail",
            "error_text": None,
            "warning_text": None,
            "owner_user_id": "external_facade:tenant-1",
            "ended_at": "done",
        }

        result = CaseReviewPdfAdapter().sync_status(
            MagicMock(),
            {"internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_json["code"], "INTERNAL_RUN_BLOCKED")

    @patch("app.external.adapters.fetch_one")
    def test_sync_projects_successful_review_detail(self, mock_fetch_one):
        from app.external.adapters import CaseReviewPdfAdapter

        mock_fetch_one.return_value = {
            "run_id": "review-run-1",
            "status": "success",
            "final_outcome": "normal",
            "overall_risk_level": "low",
            "overall_summary": "ok",
            "error_text": None,
            "warning_text": None,
            "owner_user_id": "external_facade:tenant-1",
            "ended_at": "done",
        }
        with patch(
            "app.services.review_service.get_review_detail",
            return_value={
                "doctor_report": {
                    "headline": "ok",
                    "counts": {"issue": 1, "ok": 1, "insufficient": 1},
                    "markdown": "report",
                    "items": [
                        {"finding_id": "f1", "finding_type": "issue", "problem": "p", "reason": "r", "recommendation": "rec"},
                        {"finding_id": "f-pass", "finding_type": "ok", "problem": "pass", "reason": "ok"},
                        {"finding_id": "f-gap", "finding_type": "insufficient", "problem": "gap", "reason": "missing"},
                    ],
                },
                "findings": [
                    {
                        "finding_id": "f1",
                        "run_id": "review-run-1",
                        "case_skill_run_id": "case-skill-run-1",
                        "finding_type": "issue",
                        "risk_level": "low",
                        "checkpoint_id": "cp-1",
                        "recommendation": "rec",
                        "evidence": [
                            {
                                "evidence_id": "ev-1",
                                "chart_document_id": "file-1",
                                "source_id": "source-1",
                                "kb_chunk_id": "chunk-1",
                                "doc_title": "Guideline",
                                "page_no": 2,
                                "quote_text": "quote",
                            }
                        ],
                    },
                    {
                        "finding_id": "f-pass",
                        "finding_type": "ok",
                        "risk_level": "low",
                        "conclusion_text": "passed",
                        "evidence": [],
                    },
                    {
                        "finding_id": "f-gap",
                        "finding_type": "insufficient",
                        "risk_level": "medium",
                        "checkpoint_id": "3.2.1",
                        "conclusion_text": "missing source",
                        "evidence": [],
                    },
                ],
                "trace": {
                    "unit_outcomes": [
                        {
                            "unit_id": "u1",
                            "unit_name": "入院",
                            "checkpoint_id": "1.1.1",
                            "checkpoint_text": "入院记录完整",
                            "rule_id": "chart_qc_0519_rule_1_1_1",
                            "rule_code": "1.1.1",
                            "rule_name": "入院记录包括一般项目、主诉、现病史",
                            "rule_title": "入院记录完整",
                            "rule_group_code": "1.1",
                            "rule_group_name": "入院",
                            "qc_category": "内涵质控",
                            "qc_lane": "content_qc",
                            "deduct_points": 0,
                            "single_reject": False,
                            "trigger_condition": "发现入院记录不完整",
                            "evidence_required": True,
                            "evidence_fields": ["case_quote", "section_type"],
                            "applicable_when": "存在住院入院文书",
                            "not_applicable_when": "非住院病历",
                            "requires_system_data": False,
                            "source_row_id": "1",
                            "checkpoint_severity": "一般缺陷",
                            "raw_result": "pass",
                            "status": "pass",
                            "source": "llm",
                            "confidence": 0.86,
                            "clinician_visible": True,
                            "rationale": "通过",
                            "recommendation": "",
                        },
                        {
                            "unit_id": "u1",
                            "unit_name": "入院",
                            "checkpoint_id": "1.1.3",
                            "checkpoint_text": "既往辅助检查情况全面，无遗漏",
                            "rule_id": "chart_qc_0519_rule_1_1_3",
                            "rule_code": "1.1.3",
                            "rule_name": "检查规则为空，按 0519 规则配置默认符合",
                            "rule_title": "既往辅助检查情况全面，无遗漏",
                            "rule_group_code": "1.1",
                            "rule_group_name": "入院",
                            "qc_category": "内涵质控",
                            "qc_lane": "content_qc",
                            "deduct_points": 0,
                            "single_reject": False,
                            "source_row_id": "3",
                            "checkpoint_severity": "一般缺陷",
                            "raw_result": "pass",
                            "status": "pass",
                            "source": "rule_table_default",
                            "confidence": None,
                            "clinician_visible": True,
                            "reason": "规则表“检查规则”为空，按 0519 规则配置直接判定通过；本项未进行病历内容核查。",
                            "conclusion": "默认符合（检查规则为空，未实际核查）",
                            "rationale": "规则表“检查规则”为空，按 0519 规则配置直接判定通过；本项未进行病历内容核查。",
                        },
                        {
                            "unit_id": "u1",
                            "unit_name": "入院",
                            "checkpoint_id": "cp-1",
                            "checkpoint_text": "问题规则",
                            "rule_code": "cp-1",
                            "rule_name": "问题规则",
                            "checkpoint_severity": "一般缺陷",
                            "raw_result": "fail",
                            "status": "issue",
                            "source": "llm",
                            "confidence": 0.72,
                            "clinician_visible": True,
                            "rationale": "不通过",
                            "recommendation": "rec",
                        },
                        {
                            "unit_id": "u2",
                            "unit_name": "手术",
                            "checkpoint_id": "1.5.1",
                            "checkpoint_text": "无手术场景",
                            "rule_code": "1.5.1",
                            "rule_name": "术前讨论",
                            "checkpoint_severity": "一般缺陷",
                            "raw_result": "na",
                            "status": "na",
                            "source": "llm",
                            "confidence": 0.45,
                            "clinician_visible": True,
                        },
                        {
                            "unit_id": "chart_qc_0519_unit_3_2",
                            "unit_name": "病历书写",
                            "checkpoint_id": "3.2.1",
                            "checkpoint_text": "证据不足",
                            "rule_id": "chart_qc_0519_rule_3_2_1",
                            "rule_code": "3.2.1",
                            "rule_name": "病历书写及时",
                            "checkpoint_severity": "一般缺陷",
                            "raw_result": "missing",
                            "status": "insufficient",
                            "source": "completion_policy",
                            "confidence": None,
                            "clinician_visible": True,
                        },
                    ]
                },
                "artifacts": [
                    {
                        "artifact_id": "artifact-1",
                        "review_run_id": "review-run-1",
                        "case_skill_run_id": "case-skill-run-1",
                        "artifact_kind": "doctor_report",
                        "title": "Report",
                        "status": "published",
                        "content_json": {"internal_file_id": "file-1"},
                    }
                ],
            },
        ):
            result = CaseReviewPdfAdapter().sync_status(
                MagicMock(),
                {"internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
            )

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json["schema_version"], "case_review_report/v1")
        self.assertNotIn("markdown", result.result_json["doctor_report"])
        self.assertEqual(result.result_json["doctor_report"]["headline"], "ok")
        self.assertEqual([item["finding_type"] for item in result.result_json["doctor_report"]["items"]], ["issue", "issue"])
        self.assertEqual([item["finding_type"] for item in result.result_json["actionable_findings"]], ["issue", "issue"])
        self.assertEqual(result.result_json["findings"], result.result_json["actionable_findings"])
        self.assertEqual(result.result_json["findings"][0]["checkpoint_id"], "cp-1")
        self.assertEqual(result.result_json["findings"][0]["evidence"], [{"doc_title": "Guideline", "page_no": 2, "quote_text": "quote"}])
        self.assertEqual([item["status"] for item in result.result_json["rule_results"]], ["pass", "pass", "issue", "na", "issue"])
        self.assertEqual([item["result"] for item in result.result_json["rule_results"]], ["1", "1", "0", "NULL", "0"])
        self.assertEqual(result.result_json["rule_results"][0]["rule_code"], "1.1.1")
        self.assertEqual(result.result_json["rule_results"][0]["evaluationId"], "1.1")
        self.assertEqual(result.result_json["rule_results"][0]["evaluationName"], "入院")
        self.assertEqual(result.result_json["rule_results"][0]["standardId"], "1.1.1")
        self.assertEqual(result.result_json["rule_results"][0]["standardName"], "入院记录包括一般项目、主诉、现病史")
        self.assertEqual(result.result_json["rule_results"][0]["rule_title"], "入院记录完整")
        self.assertEqual(result.result_json["rule_results"][0]["standardOriginalId"], "1")
        self.assertEqual(result.result_json["rule_results"][0]["reason"], "通过")
        self.assertEqual(result.result_json["rule_results"][0]["conclusion"], "通过")
        self.assertEqual(result.result_json["rule_results"][0]["qc_category"], "内涵质控")
        self.assertEqual(result.result_json["rule_results"][0]["deduct_points"], 0)
        self.assertEqual(result.result_json["rule_results"][0]["result_label"], "通过")
        self.assertEqual(result.result_json["rule_results"][1]["standardId"], "1.1.3")
        self.assertEqual(result.result_json["rule_results"][1]["source"], "rule_table_default")
        self.assertEqual(result.result_json["rule_results"][1]["standardName"], "检查规则为空，按 0519 规则配置默认符合")
        self.assertEqual(result.result_json["rule_results"][1]["rule_title"], "既往辅助检查情况全面，无遗漏")
        self.assertEqual(result.result_json["rule_results"][1]["conclusion"], "默认符合（检查规则为空，未实际核查）")
        self.assertNotIn("confidence", result.result_json["rule_results"][1])
        self.assertNotIn("check_field", result.result_json["rule_results"][1])
        self.assertNotIn("check_rule", result.result_json["rule_results"][1])
        self.assertEqual(result.result_json["rule_results"][2]["evaluationId"], "u1")
        self.assertEqual(result.result_json["rule_results"][2]["standardId"], "cp-1")
        self.assertEqual(result.result_json["rule_results"][2]["evidence"], [{"doc_title": "Guideline", "page_no": 2, "quote_text": "quote"}])
        self.assertEqual(result.result_json["rule_results"][4]["original_status"], "insufficient")
        self.assertEqual(result.result_json["rule_results"][4]["result_label"], "不通过")
        self.assertIn("需复核", result.result_json["rule_results"][4]["conclusion"])
        self.assertIn("没有定位到明确缺失项", result.result_json["rule_results"][4]["conclusion"])
        self.assertEqual(result.result_json["artifacts"], [{"artifact_kind": "doctor_report", "title": "Report", "status": "published"}])
        self.assertNotIn("review_run_id", json.dumps(result.result_json))
        for internal_key in (
            "finding_id",
            "run_id",
            "case_skill_run_id",
            "artifact_id",
            "chart_document_id",
            "source_id",
            "kb_chunk_id",
            "internal_file_id",
        ):
            self.assertNotIn(internal_key, json.dumps(result.result_json))

    @patch("app.external.adapters.fetch_one")
    def test_sync_projects_chart_qc_0603_rule_results_with_stable_ids(self, mock_fetch_one):
        from app.external.adapters import CaseReviewPdfAdapter

        mock_fetch_one.return_value = {
            "run_id": "review-run-0603",
            "status": "success",
            "final_outcome": "review_needed",
            "overall_risk_level": "low",
            "overall_summary": "0603 done",
            "error_text": None,
            "warning_text": None,
            "owner_user_id": "external_facade:tenant-1",
            "ended_at": "done",
            "result_schema_version": "chart_qc_0603_v1",
            "analysis_result_json": json.dumps(
                {
                    "chart_qc_0603_result": {
                        "schema_version": "chart_qc_0603_v1",
                        "counts": {"pass": 1, "issue": 0, "na": 0, "review_needed": 1},
                        "results": [
                            {
                                "code": "1.1.1",
                                "rule_code": "1.1.1",
                                "rule_title": "入院记录完整",
                                "rule_requirement": "入院记录包含必填项目",
                                "status": "review_needed",
                                "summary": "需复核：专科情况未自动确认。",
                                "reasoning": "缺少专科情况可校验证据。",
                                "evidence_refs": [
                                    {
                                        "source_kind": "document_quote",
                                        "doc_id": "doc_0003",
                                        "page": 4,
                                        "quote": "入院记录",
                                        "validated": True,
                                    }
                                ],
                                "confidence": 0.6,
                                "source": "llm",
                            },
                            {
                                "code": "1.1.2",
                                "rule_title": "主诉完整",
                                "status": "pass",
                                "summary": "符合。",
                                "evidence_refs": [],
                            },
                        ],
                    }
                },
                ensure_ascii=False,
            ),
        }
        with patch(
            "app.services.review_service.get_review_detail",
            return_value={"doctor_report": {"counts": {"issue": 99}}, "findings": [], "trace": {"unit_outcomes": []}, "artifacts": []},
        ):
            result = CaseReviewPdfAdapter().sync_status(
                MagicMock(),
                {"internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-0603"}'},
            )

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json["counts"], {"pass": 1, "issue": 0, "na": 0, "review_needed": 1})
        self.assertEqual(len(result.result_json["rule_results"]), 2)
        first = result.result_json["rule_results"][0]
        self.assertEqual(first["id"], "1.1.1")
        self.assertEqual(first["rule_id"], "chart_qc_0603_rule_1_1_1")
        self.assertEqual(first["standardId"], "1.1.1")
        self.assertEqual(first["standardName"], "入院记录完整")
        self.assertEqual(first["status"], "review_needed")
        self.assertEqual(first["result_label"], "需复核")
        self.assertEqual(first["result"], "NULL")
        self.assertEqual(first["evidence"][0]["doc_id"], "doc_0003")
        self.assertEqual(first["evidence"][0]["page_no"], 4)
        self.assertEqual(first["evidence"][0]["quote_text"], "入院记录")
        self.assertEqual(result.result_json["rule_results"][1]["id"], "1.1.2")
        self.assertEqual(result.result_json["rule_results"][1]["result"], "1")

    @patch("app.external.adapters.fetch_one", return_value={"status": "cancelled"})
    @patch("app.external.adapters.execute")
    def test_request_cancel_marks_review_cancel_requested_and_aborts(self, mock_execute, mock_fetch_one):
        from app.external.adapters import CaseReviewPdfAdapter

        async def fake_abort(*_args, **_kwargs):
            return None

        with patch("app.services.review_service._abort_review_workflow_job", side_effect=fake_abort):
            result = CaseReviewPdfAdapter().request_cancel(
                MagicMock(),
                {"internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
            )

        self.assertTrue(result.cancelled)
        self.assertIn("cancel_requested_at", mock_execute.call_args.args[1])
        self.assertIn("status IN ('enqueueing', 'queued')", mock_fetch_one.call_args.args[1])


class ExternalReviewHelperTests(unittest.TestCase):
    def test_submit_external_review_inserts_reverse_link_and_intersected_kb_scope(self):
        from app.services.review_service import submit_external_review

        conn = MagicMock()

        class _Result:
            rowcount = 1

        async def fake_enqueue(*_args, **_kwargs):
            return None

        with patch("app.services.review_service._resolve_review_input", return_value=(["ppi_medication_review"], ["review-skill-1"])), patch(
            "app.services.review_service.fetch_one",
            return_value={
                "skill_id": "review-skill-1",
                "applicable_review_type": "ppi_medication_review",
                "capability_type": "legacy_case_review",
                "skill_version_id": "review-version-1",
                "version_label": "v1",
            },
        ), patch("app.services.review_service._load_external_facade_artifact_file"), patch(
            "app.services.review_service._apply_engine_routing", return_value="medical_strict"
        ), patch(
            "app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc-2", "doc-3"]
        ), patch(
            "app.services.system_settings_service.get_kb_default_pdf_parse_strategy", return_value="default"
        ), patch(
            "app.services.review_service._assert_kb_bindings_ready"
        ), patch(
            "app.services.review_service._bound_reference_doc_ids", return_value={"doc-2"}
        ), patch(
            "app.services.review_service._resolve_review_approval_and_dept", return_value=("none", None)
        ), patch(
            "app.services.review_service._ensure_review_case", return_value=("case-1", 1)
        ), patch(
            "app.services.review_service._append_review_terminal_event"
        ), patch(
            "app.services.review_service._enqueue_review_workflow_job", new=fake_enqueue
        ), patch(
            "app.services.review_service.push_event"
        ), patch(
            "app.services.review_service.execute", return_value=_Result()
        ) as mock_execute:
            result = asyncio.run(
                submit_external_review(
                    conn,
                    tenant_id="tenant-1",
                    facade_user_id="external_facade:tenant-1",
                    external_run_id="11111111-1111-1111-1111-111111111111",
                    exposure_id="exposure-1",
                    selected_skill_ids=["review-skill-1"],
                    kb_doc_ids=["doc-1", "doc-2"],
                    artifact_file_id="file-1",
                    artifact_id="artifact-1",
                    mode="production",
                    idempotency_key="idem-1",
                    request_options={"skill_version_id": "review-version-1"},
                )
            )

        self.assertEqual(result["kind"], "review_run")
        insert_calls = [call for call in mock_execute.call_args_list if "INSERT INTO review_runs" in call.args[1]]
        self.assertEqual(len(insert_calls), 1)
        insert_sql = insert_calls[0].args[1]
        insert_params = insert_calls[0].args[2]
        self.assertIn("external_run_id", insert_sql)
        self.assertIn("11111111-1111-1111-1111-111111111111", insert_params)
        runtime_options = json.loads(insert_params[9])
        selected_snapshot = json.loads(insert_params[4])
        self.assertEqual(selected_snapshot[0]["skill_version_id"], "review-version-1")
        self.assertEqual(runtime_options["_accessible_kb_doc_ids"], ["doc-2"])
        self.assertEqual(runtime_options["version_id_for_run"], "review-version-1")


class ExternalFacadeWorkerReviewReconcileTests(unittest.TestCase):
    @patch("app.external.worker.fetch_one")
    @patch("app.external.worker.fetch_all")
    def test_reconcile_repairs_forward_reference_from_review_reverse_link(self, mock_fetch_all, mock_fetch_one):
        from app.external.worker import reconcile_external_run_refs

        mock_fetch_all.side_effect = [
            [{"external_run_id": "ext-1", "kind": "review_run", "run_id": "review-run-1"}],
            [],
            [],
        ]
        mock_fetch_one.return_value = {"external_run_id": "ext-1"}

        repaired = reconcile_external_run_refs(MagicMock())

        self.assertEqual(repaired, 1)
        self.assertEqual(json.loads(mock_fetch_one.call_args.args[2][0])["kind"], "review_run")

    @patch("app.external.worker.fetch_one")
    @patch("app.external.worker.fetch_all")
    def test_reconcile_marks_review_reverse_mismatch_inconsistent(self, mock_fetch_all, mock_fetch_one):
        from app.external.worker import reconcile_external_run_refs

        mock_fetch_all.side_effect = [
            [],
            [
                {
                    "external_run_id": "ext-1",
                    "internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}',
                    "facade_user_id": "external_facade:tenant-1",
                }
            ],
            [],
        ]
        mock_fetch_one.side_effect = [
            {"run_id": "review-run-1", "external_run_id": "other-ext", "owner_user_id": "external_facade:tenant-1"},
            {"external_run_id": "ext-1"},
        ]

        repaired = reconcile_external_run_refs(MagicMock())

        self.assertEqual(repaired, 1)
        self.assertIn("INCONSISTENT_INTERNAL_REF", mock_fetch_one.call_args.args[2][0])

    @patch("app.external.worker.logger.exception")
    @patch("app.external.worker._mark_external_failed")
    @patch("app.external.worker._load_artifacts", return_value=[])
    @patch("app.external.worker.get_adapter")
    def test_submit_failure_rolls_back_before_marking_external_failed(
        self,
        mock_get_adapter,
        _mock_load_artifacts,
        mock_mark_failed,
        _mock_log_exception,
    ):
        from app.external.worker import submit_claimed_run

        conn = MagicMock()
        adapter = MagicMock()
        adapter.submit_or_run.side_effect = RuntimeError("db failure")
        mock_get_adapter.return_value = adapter

        submitted = submit_claimed_run(conn, {"external_run_id": "ext-1", "adapter_kind": "case_review_pdf"})

        self.assertFalse(submitted)
        conn.rollback.assert_called_once()
        mock_mark_failed.assert_called_once()


if __name__ == "__main__":
    unittest.main()
