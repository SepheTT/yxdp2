from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import MagicMock, patch


def _ppi_input(records: list[dict] | None = None) -> dict:
    return {
        "job_id": "job-1",
        "user_id": "caller-1",
        "profile_codes": ["comprehensive"],
        "records": records
        if records is not None
        else [
            {
                "record_id": "rec-1",
                "row_index": 1,
                "prescription_no": "RX-1",
                "patient": {"id": "patient-1", "gender": "女", "age": 27},
                "diagnosis": ["食管炎"],
                "drugs": [
                    {
                        "drug_id": "drug-1",
                        "drug_name": "奥美拉唑肠溶胶囊",
                        "dose": 20,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "口服",
                        "days": 14,
                    }
                ],
            }
        ],
    }






class ExternalPrescriptionReviewFacadeTests(unittest.TestCase):
    def _ctx(self):
        from app.services.external_skill_facade_service import ExternalAuthContext

        return ExternalAuthContext(
            api_key_id="key-1",
            tenant_id="tenant-1",
            allowed_modes=["production", "sandbox"],
            scopes=[],
        )

    def _exposure(self) -> dict:
        return {
            "exposure_id": "exp-ppi",
            "tenant_id": "tenant-1",
            "external_skill_id": "ppi_single.v1",
            "display_name": "PPI-Single点评",
            "skill_id": "ppi-single-skill",
            "skill_version_id": "ppi-single-version",
            "adapter_kind": "clinical_prescription_review",
            "input_schema_json": "{}",
            "output_schema_json": '{"result_shape":"record_findings"}',
            "file_policy_json": '{"max_files":0,"allowed_content_types":[]}',
            "runtime_options_json": '{"selected_skill_ids":["ppi-single-skill"],"kb_doc_ids":["doc-1"]}',
        }

    def test_adapter_kind_is_allowlisted(self):
        from app.external.adapters import get_adapter
        from app.services.external_skill_facade_admin_service import validate_adapter_kind

        self.assertEqual(validate_adapter_kind("clinical_prescription_review"), "clinical_prescription_review")
        self.assertIsNotNone(get_adapter("clinical_prescription_review"))

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_create_rejects_missing_record_id_before_accepting_run(self, mock_fetch_one, _mock_execute):
        from app.services.external_skill_facade_service import ExternalFacadeError, create_external_run

        bad = _ppi_input(records=[{**_ppi_input()["records"][0], "record_id": ""}])
        mock_fetch_one.side_effect = [None, self._exposure()]

        with self.assertRaises(ExternalFacadeError) as ctx:
            create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-ppi",
                envelope={"external_skill_id": "ppi_single.v1", "input": bad, "options": {}},
            )

        self.assertEqual(ctx.exception.code, "MISSING_RECORD_ID")

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_create_rejects_duplicate_record_id(self, mock_fetch_one, _mock_execute):
        from app.services.external_skill_facade_service import ExternalFacadeError, create_external_run

        record = _ppi_input()["records"][0]
        bad = _ppi_input(records=[record, {**record, "row_index": 2}])
        mock_fetch_one.side_effect = [None, self._exposure()]

        with self.assertRaises(ExternalFacadeError) as ctx:
            create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-ppi",
                envelope={"external_skill_id": "ppi_single.v1", "input": bad, "options": {}},
            )

        self.assertEqual(ctx.exception.code, "DUPLICATE_RECORD_ID")

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_create_rejects_files_for_prescription_json(self, mock_fetch_one, _mock_execute):
        from app.services.external_skill_facade_service import (
            ExternalFacadeError,
            ExternalFilePayload,
            create_external_run,
        )

        mock_fetch_one.side_effect = [None, self._exposure()]

        with self.assertRaises(ExternalFacadeError) as ctx:
            create_external_run(
                MagicMock(),
                self._ctx(),
                idempotency_key="idem-ppi",
                envelope={"external_skill_id": "ppi_single.v1", "input": _ppi_input(), "options": {}},
                files=[ExternalFilePayload("f1", "x.json", "application/json", b"{}")],
            )

        self.assertEqual(ctx.exception.code, "REQUEST_VALIDATION_FAILED")
        self.assertIn("does not accept files", ctx.exception.message)

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_create_accepts_valid_records_payload(self, mock_fetch_one, _mock_execute):
        from app.services.external_skill_facade_service import create_external_run

        mock_fetch_one.side_effect = [None, self._exposure(), {"active_count": 0}]

        response = create_external_run(
            MagicMock(),
            self._ctx(),
            idempotency_key="idem-ppi-ok",
            envelope={"external_skill_id": "ppi_single.v1", "input": _ppi_input(), "options": {"mode": "production"}},
        )

        self.assertEqual(response["status"], "accepted")

    def test_project_external_run_maps_worker_lost_to_expired_result(self):
        from app.services.external_skill_facade_service import project_external_run

        response = project_external_run(
            {
                "external_run_id": "11111111-1111-1111-1111-111111111111",
                "external_skill_id": "ppi_single.v1",
                "adapter_kind": "clinical_prescription_review",
                "status": "failed",
                "request_json": json.dumps({"input": _ppi_input()}, ensure_ascii=False),
                "result_json": None,
                "error_json": '{"code":"EXTERNAL_WORKER_LOST","message":"external facade worker heartbeat timed out"}',
                "created_at": "created",
                "started_at": "started",
                "completed_at": "done",
            }
        )

        self.assertEqual(response["status"], "failed")
        self.assertEqual(response["error"]["code"], "TASK_EXPIRED")
        self.assertEqual(response["result"]["status"], "expired")
        self.assertEqual(response["result"]["error_code"], "TASK_EXPIRED")
        self.assertEqual(response["result"]["records"][0]["status"], "expired")

    def test_project_external_run_keeps_prescription_status_fallback_raw_without_envelope(self):
        from app.services.external_skill_facade_service import project_external_run

        response = project_external_run(
            {
                "external_run_id": "11111111-1111-1111-1111-111111111111",
                "external_skill_id": "ppi_single.v1",
                "adapter_kind": "clinical_prescription_review",
                "status": "running",
                "request_json": json.dumps({"input": _ppi_input()}, ensure_ascii=False),
                "result_json": None,
                "error_json": None,
                "output_schema_json": json.dumps({"result_shape": "record_findings"}),
                "created_at": "created",
                "started_at": "started",
                "completed_at": None,
            }
        )

        self.assertEqual(response["result"]["result_schema_version"], "record_findings_v1")
        self.assertEqual(response["result"]["status"], "processing")
        self.assertNotEqual(response["result"].get("schema_version"), "external_result_envelope/v1")
        self.assertNotIn("output_json", response["result"])

    def test_project_external_run_wraps_prescription_status_fallback_for_envelope_exposure(self):
        from app.services.external_skill_facade_service import project_external_run

        response = project_external_run(
            {
                "external_run_id": "11111111-1111-1111-1111-111111111111",
                "external_skill_id": "ppi_single_0601.v1",
                "adapter_kind": "clinical_prescription_review",
                "status": "running",
                "request_json": json.dumps({"input": _ppi_input()}, ensure_ascii=False),
                "result_json": None,
                "error_json": None,
                "output_schema_json": json.dumps(
                    {
                        "result_shape": "record_findings",
                        "result_schema_version": "record_findings_v1",
                        "result_envelope_version": "external_result_envelope/v1",
                    }
                ),
                "created_at": "created",
                "started_at": "started",
                "completed_at": None,
            }
        )

        self.assertEqual(response["result"]["schema_version"], "external_result_envelope/v1")
        self.assertEqual(response["result"]["output_schema_version"], "record_findings_v1")
        self.assertEqual(response["result"]["output_json"]["status"], "processing")
        self.assertEqual(response["result"]["output_json"]["result_schema_version"], "record_findings_v1")
        self.assertEqual(response["result"]["output_json"]["records"][0]["status"], "processing")

    def test_project_external_run_wraps_prescription_worker_lost_fallback_for_envelope_exposure(self):
        from app.services.external_skill_facade_service import project_external_run

        response = project_external_run(
            {
                "external_run_id": "11111111-1111-1111-1111-111111111111",
                "external_skill_id": "ppi_single_0601.v1",
                "adapter_kind": "clinical_prescription_review",
                "status": "failed",
                "request_json": json.dumps({"input": _ppi_input()}, ensure_ascii=False),
                "result_json": None,
                "error_json": '{"code":"EXTERNAL_WORKER_LOST","message":"external facade worker heartbeat timed out"}',
                "output_schema_json": {
                    "result_shape": "record_findings",
                    "result_schema_version": "record_findings_v1",
                    "result_envelope_version": "external_result_envelope/v1",
                },
                "created_at": "created",
                "started_at": "started",
                "completed_at": "done",
            }
        )

        self.assertEqual(response["error"]["code"], "TASK_EXPIRED")
        self.assertEqual(response["result"]["schema_version"], "external_result_envelope/v1")
        self.assertEqual(response["result"]["output_schema_version"], "record_findings_v1")
        self.assertEqual(response["result"]["output_json"]["status"], "expired")
        self.assertEqual(response["result"]["output_json"]["error_code"], "TASK_EXPIRED")

    def test_project_external_run_wraps_persisted_result_and_avoids_double_wrap(self):
        from app.services.external_skill_facade_service import project_external_run

        output_schema_json = {
            "result_shape": "record_findings",
            "result_schema_version": "record_findings_v1",
            "result_envelope_version": "external_result_envelope/v1",
        }
        raw_result = {"result_schema_version": "record_findings_v1", "status": "completed", "records": []}

        response = project_external_run(
            {
                "external_run_id": "11111111-1111-1111-1111-111111111111",
                "external_skill_id": "ppi_single_0601.v1",
                "adapter_kind": "clinical_prescription_review",
                "status": "succeeded",
                "request_json": json.dumps({"input": _ppi_input()}, ensure_ascii=False),
                "result_json": json.dumps(raw_result),
                "error_json": None,
                "output_schema_json": output_schema_json,
                "created_at": "created",
                "started_at": "started",
                "completed_at": "done",
            }
        )

        self.assertEqual(response["result"]["schema_version"], "external_result_envelope/v1")
        self.assertEqual(response["result"]["output_json"], raw_result)

        already_wrapped = response["result"]
        second = project_external_run(
            {
                "external_run_id": "11111111-1111-1111-1111-111111111111",
                "external_skill_id": "ppi_single_0601.v1",
                "adapter_kind": "clinical_prescription_review",
                "status": "succeeded",
                "request_json": json.dumps({"input": _ppi_input()}, ensure_ascii=False),
                "result_json": json.dumps(already_wrapped),
                "error_json": None,
                "output_schema_json": output_schema_json,
                "created_at": "created",
                "started_at": "started",
                "completed_at": "done",
            }
        )

        self.assertEqual(second["result"], already_wrapped)

    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_load_run_fetches_output_schema_for_get_projection(self, mock_fetch_one):
        from app.services.external_skill_facade_service import _load_run

        mock_fetch_one.return_value = {
            "external_run_id": "11111111-1111-1111-1111-111111111111",
            "tenant_id": "tenant-1",
            "external_skill_id": "ppi_single_0601.v1",
            "status": "running",
            "adapter_kind": "clinical_prescription_review",
            "output_schema_json": "{}",
        }

        row = _load_run(MagicMock(), self._ctx(), "11111111-1111-1111-1111-111111111111")

        self.assertEqual(row["output_schema_json"], "{}")
        self.assertIn("e.output_schema_json", mock_fetch_one.call_args.args[1])


class ClinicalPrescriptionReviewAdapterTests(unittest.TestCase):
    def _run_row(self) -> dict:
        return {
            "external_run_id": "11111111-1111-1111-1111-111111111111",
            "tenant_id": "tenant-1",
            "exposure_id": "exp-ppi",
            "facade_user_id": "external_facade:tenant-1",
            "skill_id": "ppi-single-skill",
            "skill_version_id": "ppi-single-version",
            "mode": "production",
            "idempotency_key": "idem-1",
            "request_json": json.dumps({"input": _ppi_input(), "options": {"mode": "production"}}, ensure_ascii=False),
            "runtime_options_json": json.dumps(
                {
                    "selected_skill_ids": ["ppi-single-skill"],
                    "kb_doc_ids": ["doc-1", "doc-2"],
                    "strict_mode": True,
                }
            ),
        }









class PrescriptionRecordFindingsProjectionTests(unittest.TestCase):

    def test_validate_prescription_review_input_rejects_invalid_record_shapes(self):
        from app.external.record_findings_projection import validate_prescription_review_input

        cases = [
            ("input_object", [], "INVALID_JSON_SCHEMA"),
            ("records_non_empty", {"records": []}, "INVALID_JSON_SCHEMA"),
            ("records_list", {"records": {"record_id": "rec-1"}}, "INVALID_JSON_SCHEMA"),
        ]
        for _name, payload, expected_code in cases:
            with self.subTest(payload=payload):
                errors = validate_prescription_review_input(payload)
                self.assertEqual(errors[0]["code"], expected_code)

    def test_projection_preserves_evidence_and_blocks_guardrail_findings(self):
        from app.external.record_findings_projection import project_prescription_review_to_record_findings

        request_input = _ppi_input(records=[_ppi_input()["records"][0], {**_ppi_input()["records"][0], "record_id": "rec-2", "row_index": 2}])
        result = project_prescription_review_to_record_findings(
            _analysis_result_fixture(),
            request_input,
            {"external_run_id": "11111111-1111-1111-1111-111111111111", "completed_at": "done"},
        )

        self.assertEqual(result["result_schema_version"], "record_findings_v1")
        self.assertEqual(result["task_id"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual(result["record_count"], 2)
        self.assertEqual(result["failed_count"], 1)
        self.assertEqual(result["records"][1]["status"], "failed")
        self.assertEqual(result["records"][1]["error_code"], "RECORD_SKIPPED_BY_PARSER")
        findings = result["records"][0]["findings"]
        self.assertEqual([item["finding_status"] for item in findings], ["issue", "blocked"])
        self.assertEqual(findings[0]["evidence"][0]["structured_asset_ref"]["asset_id"], "omeprazole_oral_esophagitis_adult")
        self.assertEqual(findings[0]["evidence"][0]["quote_hash"], "sha256:abc")
        self.assertNotIn("quote_hash", findings[0]["evidence"][1])
        self.assertIn("PPI 用法用量需复核", findings[0]["conclusion"])
        self.assertIn("说明书蒸馏", findings[0]["action_recommendation"])
        self.assertNotIn("PPI 表格批量规则筛查参考依据", json.dumps(findings[0]["evidence"], ensure_ascii=False))
        self.assertEqual(findings[1]["error_code"], "EVIDENCE_BLOCKED")
        self.assertEqual(findings[1]["evidence"], [])
        self.assertEqual(findings[1]["title"], "证据不足已阻断")
        self.assertEqual(findings[1]["conclusion"], "该问题缺少必要证据锚点，已按证据约束阻断。")
        self.assertEqual(findings[1]["recommendation"], "该问题缺少必要证据锚点，已按证据约束阻断。")
        self.assertIsNone(findings[1]["action_recommendation"])
        self.assertEqual(findings[1]["trigger_reason"], "该问题缺少必要证据锚点，已按证据约束阻断。")
        self.assertEqual(findings[1]["actual"], {})
        self.assertEqual(findings[1]["expected"], {})
        self.assertEqual(findings[1]["violations"], [])
        self.assertNotIn("未匹配", json.dumps(findings[1], ensure_ascii=False))
        self.assertNotIn("适应证需复核", json.dumps(findings[1], ensure_ascii=False))
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("review-run-1", serialized)
        self.assertNotIn("kb-chunk-internal", serialized)
        self.assertNotIn("storage_key", serialized)

    def test_projection_renames_seed_ppi_reference_evidence_for_single_review(self):
        from app.external.record_findings_projection import project_prescription_review_to_record_findings

        analysis = _analysis_result_fixture()
        analysis["findings"] = [analysis["findings"][0]]
        analysis["findings"][0]["evidence"] = [
            {
                "source_kind": "kb",
                "doc_id": "seed-ppi-prescription-review-reference-kb",
                "doc_title": "PPI 表格批量规则筛查参考依据",
                "source_chunk_id": "seed-ppi-prescription-review-reference-kb::chunk-1",
                "quote_text": "PPI 表格批量规则筛查参考依据。",
            }
        ]

        result = project_prescription_review_to_record_findings(
            analysis,
            _ppi_input(),
            {"external_run_id": "11111111-1111-1111-1111-111111111111", "completed_at": "done"},
        )

        evidence = result["records"][0]["findings"][0]["evidence"]
        self.assertEqual(evidence[0]["doc_title"], "PPI 规则筛查参考依据")
        self.assertIn("PPI 规则筛查参考依据", evidence[0]["quote_text"])
        self.assertNotIn("PPI 表格批量规则筛查参考依据", json.dumps(result, ensure_ascii=False))

    def test_projection_keeps_zero_finding_record_completed(self):
        from app.external.record_findings_projection import project_prescription_review_to_record_findings

        result = project_prescription_review_to_record_findings(
            {
                "findings": [],
                "table_batch_report": {
                    "schema_version": "v2",
                    "patients": [{"patient_id": "rec-1", "prescriptions": []}],
                },
            },
            _ppi_input(),
            {"external_run_id": "11111111-1111-1111-1111-111111111111", "completed_at": "done"},
        )

        self.assertEqual(result["finding_count"], 0)
        self.assertEqual(result["completed_count"], 1)
        self.assertEqual(result["records"][0]["status"], "completed")









    def test_ppi_projection_unknown_rule_conclusion_fallback_remains_non_null(self):
        from app.external.record_findings_projection import project_prescription_review_to_record_findings

        result = project_prescription_review_to_record_findings(
            {
                "findings": [
                    {
                        "finding_id": "unknown-rule-finding",
                        "patient_id": "rec-unknown",
                        "rule_id": "unknown_rule_v9",
                        "finding_type": "issue",
                        "severity": "medium",
                        "evidence_status": "anchored",
                        "conclusion_text": "自定义规则命中，需要复核。",
                        "payload": {
                            "rule_dimension": "dose",
                            "trigger_explanation": "自定义触发原因",
                            "recommendation": {"text": "请人工复核自定义规则。"},
                        },
                        "evidence": [{"source_kind": "table_cell", "doc_title": "table_cell", "quote_text": "20mg"}],
                    }
                ],
                "table_batch_report": {
                    "schema_version": "v2",
                    "patients": [{"patient_id": "rec-unknown", "patient_meta": {"patient_external_id": "patient-unknown"}}],
                },
            },
            _ppi_input(records=[{**_ppi_input()["records"][0], "record_id": "rec-unknown"}]),
            {"external_run_id": "task-unknown", "completed_at": "done"},
        )

        finding = result["records"][0]["findings"][0]
        self.assertEqual(finding["rule_id"], "unknown_rule_v9")
        self.assertEqual(finding["conclusion"], "自定义规则命中，需要复核。")
        self.assertEqual(finding["recommendation"], finding["conclusion"])
        self.assertEqual(finding["action_recommendation"], "请人工复核自定义规则。")

    def test_output_schema_metadata_is_record_findings_only_for_new_adapter(self):
        from app.external.projection import external_output_schema_for_result_shape

        record_schema = external_output_schema_for_result_shape(None, adapter_kind="clinical_prescription_review")
        case_schema = external_output_schema_for_result_shape(None, adapter_kind="case_review_pdf")

        self.assertEqual(record_schema["result_shape"], "record_findings")
        self.assertEqual(record_schema["result_schema_version"], "record_findings_v1")
        self.assertEqual(case_schema["result_shape"], "case_review_report")
        self.assertEqual(case_schema["result_schema_version"], "case_review_report/v1")

    def test_case_review_external_projection_does_not_leak_payload(self):
        from app.external.adapters import _project_external_findings

        result = _project_external_findings(
            [
                {
                    "rule_id": "chart_qc_rule",
                    "finding_type": "issue",
                    "risk_level": "medium",
                    "conclusion_text": "需复核",
                    "payload": {"secret": "should-not-leak"},
                    "evidence": [{"doc_title": "病历", "quote_text": "证据", "kb_chunk_id": "internal"}],
                }
            ]
        )

        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("payload", serialized)
        self.assertNotIn("should-not-leak", serialized)
        self.assertNotIn("kb_chunk_id", serialized)
        self.assertEqual(result[0]["evidence"][0]["doc_title"], "病历")




class ExternalPrescriptionReviewReadinessTests(unittest.TestCase):
    def test_profile_matches_clinical_prescription_json_without_touching_chart_qc_profile(self):
        from app.services.external_interface_profile_service import match_external_interface_profile

        ppi_profile = match_external_interface_profile(
            {
                "capability_type": "medication_analysis",
                "runtime_adapter": "clinical_prescription_json",
                "execution_profile": "medical_strict",
            }
        )
        chart_profile = match_external_interface_profile(
            {
                "capability_type": "chart_qc",
                "runtime_adapter": "clinical_case",
                "execution_profile": "medical_strict",
            }
        )

        self.assertEqual(ppi_profile.adapter_kind, "clinical_prescription_review")
        self.assertEqual(ppi_profile.contract().result_shape, "record_findings")
        self.assertEqual(chart_profile.adapter_kind, "case_review_pdf")
        self.assertEqual(chart_profile.contract().result_shape, "case_review_report")

    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service._load_exposure")
    def test_admin_validate_request_accepts_prescription_records_payload(self, mock_load_exposure, mock_readiness):
        from app.services.external_skill_exposure_admin_service import validate_admin_exposure_request

        mock_load_exposure.return_value = {
            "exposure_id": "exp-ppi",
            "tenant_id": "tenant-1",
            "external_skill_id": "ppi_single.v1",
            "skill_id": "ppi-single-skill",
            "skill_version_id": "ppi-single-version",
            "adapter_kind": "clinical_prescription_review",
            "runtime_options_json": '{"selected_skill_ids":["ppi-single-skill"],"kb_doc_ids":["doc-1"]}',
            "file_policy_json": '{"max_files":0,"allowed_content_types":[]}',
        }
        mock_readiness.return_value = {"status": "ready", "blockers": []}

        result = validate_admin_exposure_request(
            MagicMock(),
            "exp-ppi",
            {
                "idempotency_key": "idem-1",
                "request": {"external_skill_id": "ppi_single.v1", "input": _ppi_input(), "options": {"mode": "production"}},
                "files": [],
            },
        )

        self.assertTrue(result["valid"])
        self.assertEqual(result["errors"], [])

    def test_no_file_policy_is_allowed_for_prescription_review_exposure(self):
        from app.services.external_skill_exposure_admin_service import _tightened_file_policy

        self.assertEqual(
            _tightened_file_policy({}, {"max_files": 0, "allowed_content_types": []}),
            {"max_files": 0, "allowed_content_types": []},
        )


def _analysis_result_fixture() -> dict:
    return {
        "findings": [
            {
                "finding_id": "finding-issue",
                "patient_id": "rec-1",
                "rule_id": "ppi_dose_route_frequency_required_v1",
                "finding_type": "issue",
                "severity": "medium",
                "evidence_status": "anchored",
                "conclusion_text": "PPI 用法用量需复核",
                "payload": {
                    "rule_dimension": "dose_out_of_range",
                    "trigger_explanation": "命中 regimen，实际疗程短于推荐疗程。",
                    "expected_vs_actual": {
                        "actual": {"drug_name": "奥美拉唑肠溶胶囊", "dose": "20mg", "duration": "7天"},
                        "expected": {"dose": "20mg", "duration": "14-28天"},
                        "reason": "疗程超界",
                    },
                    "recommendation": {
                        "text": "Verify route, single dose, frequency, daily dose, treatment duration, and injectable administration constraints against label-derived regimens before judging PPI dose rationality."
                    },
                },
                "evidence": [
                    {
                        "source_kind": "kb",
                        "doc_id": "ppi-label-doc",
                        "doc_title": "PPI 药品说明书",
                        "source_chunk_id": "chunk-public",
                        "kb_chunk_id": "kb-chunk-internal",
                        "paragraph_id": "p1",
                        "quote_text": "奥美拉唑用于食管炎。",
                        "quote_hash": "sha256:abc",
                        "structured_asset_ref": {
                            "asset_type": "dose_regimen",
                            "asset_id": "omeprazole_oral_esophagitis_adult",
                        },
                    },
                    {
                        "source_kind": "kb",
                        "doc_id": "ppi-guideline-doc",
                        "doc_title": "PPI 指南",
                        "quote_text": "普通 KB 证据无 quote_hash。",
                    },
                    {
                        "source_kind": "kb",
                        "doc_id": "seed-ppi-prescription-review-reference-kb",
                        "doc_title": "PPI 表格批量规则筛查参考依据",
                        "source_chunk_id": "seed-ppi-prescription-review-reference-kb::chunk-1",
                        "quote_text": "PPI 表格批量规则筛查参考依据。",
                    },
                ],
            },
            {
                "finding_id": "finding-blocked",
                "patient_id": "rec-1",
                "rule_id": "ppi_indication_required_v1",
                "finding_type": "issue",
                "severity": "low",
                "evidence_status": "blocked",
                "payload": {"rule_dimension": "indication_missing"},
                "evidence": [{"doc_id": "should-not-leak", "quote_text": "blocked"}],
            },
        ],
        "table_batch_report": {
            "schema_version": "v2",
            "patients": [
                {
                    "patient_id": "rec-1",
                    "patient_meta": {"patient_external_id": "patient-1"},
                    "prescriptions": [],
                }
            ],
        },
    }


if __name__ == "__main__":
    unittest.main()
