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


def _project_ppi_records(records: list[dict]) -> dict:
    from app.external.record_findings_projection import project_prescription_review_to_record_findings
    from app.graph.nodes.aggregate_findings import aggregate_findings
    from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
    from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
    from app.skills_runtime.prescription_review_engine.json_parser import parse_prescription_json_payload
    from app.tools.bind_evidence import bind_evidence

    request_input = _ppi_input(records=records)
    sheet = parse_prescription_json_payload(request_input)
    patients, _ = build_table_patient_facts(sheet)
    findings, _ = run_ppi_rule_engine({"table_patient_facts": patients})
    for finding in findings:
        finding["evidence"] = bind_evidence(finding, finding["_evidence_candidates"])
    aggregated = aggregate_findings({
        "findings": findings,
        "runtime_options": {"cross_bucket_dedup": False},
        "warnings": [],
    })["aggregated_findings"]
    return project_prescription_review_to_record_findings(
        {
            "findings": aggregated,
            "table_batch_report": {
                "schema_version": "v2",
                "patients": [
                    {
                        "patient_id": record["record_id"],
                        "patient_meta": {"patient_external_id": record.get("patient", {}).get("id", record["record_id"])},
                    }
                    for record in records
                ],
            },
        },
        request_input,
        {"external_run_id": "task-ppi", "completed_at": "done"},
    )


def _project_ppi_records_from_table_report(records: list[dict]) -> dict:
    from app.external.record_findings_projection import project_prescription_review_to_record_findings
    from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
    from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
    from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
    from app.skills_runtime.prescription_review_engine.json_parser import parse_prescription_json_payload
    from app.tools.bind_evidence import bind_evidence

    request_input = _ppi_input(records=records)
    sheet = parse_prescription_json_payload(request_input)
    patients, _ = build_table_patient_facts(sheet)
    findings, _ = run_ppi_rule_engine({"table_patient_facts": patients})
    for finding in findings:
        finding["evidence"] = bind_evidence(finding, finding["_evidence_candidates"])
    state = generate_table_batch_report({
        "run_id": "table-report-projection-test",
        "expanded_table_sheet": sheet,
        "table_patient_facts": patients,
        "findings": findings,
        "runtime_adapter": "clinical_prescription_json",
        "product_id": "ppi_single_review",
    })
    return project_prescription_review_to_record_findings(
        {
            "findings": [],
            "table_batch_report": state["table_batch_report"],
        },
        request_input,
        {"external_run_id": "task-ppi-table-report", "completed_at": "done"},
    )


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

    def test_submit_calls_inline_json_review_helper(self):
        from app.external.adapters import ClinicalPrescriptionReviewAdapter

        captured: dict = {}

        async def fake_submit(conn, **kwargs):
            captured.update(kwargs)
            return {"kind": "review_run", "run_id": "review-run-1", "case_id": "case-1"}

        with patch("app.services.review_service.submit_external_prescription_json_review", side_effect=fake_submit):
            ref = ClinicalPrescriptionReviewAdapter().submit_or_run(MagicMock(), self._run_row(), [])

        self.assertEqual(ref.kind, "review_run")
        self.assertEqual(ref.run_id, "review-run-1")
        self.assertEqual(captured["selected_skill_ids"], ["ppi-single-skill"])
        self.assertEqual(captured["skill_version_id"], "ppi-single-version")
        self.assertEqual(captured["kb_doc_ids"], ["doc-1", "doc-2"])
        self.assertEqual(captured["prescription_json"]["records"][0]["record_id"], "rec-1")

    def test_submit_rejects_artifacts(self):
        from app.external.adapters import ClinicalPrescriptionReviewAdapter

        with self.assertRaisesRegex(ValueError, "does not accept file"):
            ClinicalPrescriptionReviewAdapter().submit_or_run(MagicMock(), self._run_row(), [{"artifact_id": "a1"}])

    @patch("app.external.adapters.fetch_one")
    def test_sync_projects_record_findings_success(self, mock_fetch_one):
        from app.external.adapters import ClinicalPrescriptionReviewAdapter

        analysis = _analysis_result_fixture()
        mock_fetch_one.return_value = {
            "run_id": "review-run-1",
            "status": "success",
            "result_schema_version": "table_batch_report_v2",
            "analysis_result_json": json.dumps(analysis, ensure_ascii=False),
            "error_text": None,
            "overall_summary": "ok",
            "ended_at": "done",
        }

        result = ClinicalPrescriptionReviewAdapter().sync_status(
            MagicMock(),
            {**self._run_row(), "internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
        )

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json["result_schema_version"], "record_findings_v1")
        self.assertEqual(result.result_json["task_id"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual(result.result_json["records"][0]["record_id"], "rec-1")

    @patch("app.external.adapters.fetch_one")
    def test_sync_running_review_stays_running(self, mock_fetch_one):
        from app.external.adapters import ClinicalPrescriptionReviewAdapter

        mock_fetch_one.return_value = {
            "run_id": "review-run-1",
            "status": "running",
        }

        result = ClinicalPrescriptionReviewAdapter().sync_status(
            MagicMock(),
            {**self._run_row(), "internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
        )

        self.assertEqual(result.status, "running")
        self.assertIsNone(result.result_json)
        self.assertIsNone(result.error_json)

    @patch("app.external.adapters.fetch_one")
    def test_sync_cancelled_review_stays_cancelled(self, mock_fetch_one):
        from app.external.adapters import ClinicalPrescriptionReviewAdapter

        mock_fetch_one.return_value = {
            "run_id": "review-run-1",
            "status": "cancelled",
            "ended_at": "done",
        }

        result = ClinicalPrescriptionReviewAdapter().sync_status(
            MagicMock(),
            {**self._run_row(), "internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
        )

        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.completed_at, "done")

    @patch("app.external.adapters.fetch_one")
    def test_sync_blocked_review_surfaces_blocked_error(self, mock_fetch_one):
        from app.external.adapters import ClinicalPrescriptionReviewAdapter

        mock_fetch_one.return_value = {
            "run_id": "review-run-1",
            "status": "blocked",
            "overall_summary": "missing required evidence",
            "ended_at": "done",
        }

        result = ClinicalPrescriptionReviewAdapter().sync_status(
            MagicMock(),
            {**self._run_row(), "internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.completed_at, "done")
        self.assertEqual(result.error_json["code"], "INTERNAL_RUN_BLOCKED")
        self.assertIn("missing required evidence", result.error_json["message"])

    @patch("app.external.adapters.fetch_one", return_value={"status": "cancelled"})
    @patch("app.external.adapters.execute")
    def test_request_cancel_marks_prescription_review_cancel_requested(self, mock_execute, mock_fetch_one):
        from app.external.adapters import ClinicalPrescriptionReviewAdapter

        async def fake_abort(*_args, **_kwargs):
            return None

        with patch("app.services.review_service._abort_review_workflow_job", side_effect=fake_abort):
            result = ClinicalPrescriptionReviewAdapter().request_cancel(
                MagicMock(),
                {"internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
            )

        self.assertTrue(result.cancelled)
        self.assertEqual(result.internal_status, "cancelled")
        self.assertIn("cancel_requested_at", mock_execute.call_args.args[1])
        self.assertIn("status IN ('enqueueing', 'queued')", mock_fetch_one.call_args.args[1])


class PrescriptionRecordFindingsProjectionTests(unittest.TestCase):
    def test_ppi_projection_recommendations_match_builtin_yaml(self):
        from app.external.record_findings_projection import _DIMENSION_LABELS, _PPI_RULE_RECOMMENDATIONS_ZH
        from app.skills_runtime.prescription_review_engine.engine import load_builtin_ppi_rules

        builtin_rules = load_builtin_ppi_rules()
        self.assertEqual(set(_PPI_RULE_RECOMMENDATIONS_ZH), set(builtin_rules))
        for rule_id, projected_text in _PPI_RULE_RECOMMENDATIONS_ZH.items():
            with self.subTest(rule_id=rule_id):
                builtin_rule = builtin_rules[rule_id]
                self.assertEqual(projected_text, builtin_rule["recommendation"]["text"])
                self.assertIn(builtin_rule["dimension"], _DIMENSION_LABELS)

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

    def test_projection_uses_table_batch_rule_hits_for_multi_record_ppi_single(self):
        result = _project_ppi_records_from_table_report([
            {
                "record_id": "RX20260526001",
                "row_index": 1,
                "prescription_no": "RX20260526001",
                "patient": {"id": "P20260526001", "name": "张三", "gender": "男", "age": 35},
                "department": "呼吸内科",
                "diagnosis": ["上呼吸道感染"],
                "drugs": [
                    {
                        "drug_id": "drug-1",
                        "drug_name": "奥美拉唑肠溶片",
                        "dose": 20,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "口服",
                        "days": 7,
                    }
                ],
            },
            {
                "record_id": "RX20260526002",
                "row_index": 2,
                "prescription_no": "RX20260526002",
                "patient": {"id": "P20260526002", "name": "李四", "gender": "女", "age": 42},
                "department": "消化内科",
                "diagnosis": ["胃溃疡"],
                "drugs": [
                    {
                        "drug_id": "drug-2",
                        "drug_name": "雷贝拉唑钠肠溶片",
                        "dose": 20,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "口服",
                        "days": 84,
                    }
                ],
            },
        ])

        self.assertEqual(result["record_count"], 2)
        self.assertEqual(result["finding_count"], 2)
        by_record = {record["record_id"]: record for record in result["records"]}
        self.assertEqual(by_record["RX20260526001"]["findings"][0]["rule_id"], "ppi_indication_required_v1")
        self.assertEqual(by_record["RX20260526002"]["findings"][0]["rule_id"], "ppi_dose_route_frequency_required_v1")
        self.assertIn("上呼吸道感染", by_record["RX20260526001"]["findings"][0]["conclusion"])
        self.assertIn("84天", by_record["RX20260526002"]["findings"][0]["trigger_reason"])

    def test_ppi_single_json_dose_hit_projects_explainable_payload(self):
        from app.external.record_findings_projection import project_prescription_review_to_record_findings
        from app.graph.nodes.aggregate_findings import aggregate_findings
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.json_parser import parse_prescription_json_payload
        from app.tools.bind_evidence import bind_evidence

        request_input = _ppi_input(
            records=[
                {
                    "record_id": "rec-dose",
                    "row_index": 79,
                    "prescription_no": "20092",
                    "patient": {"id": "patient-dose", "gender": "女", "age": 55},
                    "diagnosis": ["慢性胃炎", "反流性食管炎"],
                    "drugs": [
                        {
                            "drug_id": "drug-dose",
                            "drug_name": "艾司奥美拉唑镁肠溶片",
                            "spec": "20mg*28",
                            "dose": "20",
                            "dose_unit": "mg",
                            "frequency": "qd",
                            "route": "口服",
                            "days": 28,
                        }
                    ],
                }
            ]
        )
        sheet = parse_prescription_json_payload(request_input)
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({"table_patient_facts": patients})
        self.assertEqual(len(findings), 1)
        for finding in findings:
            finding["evidence"] = bind_evidence(finding, finding["_evidence_candidates"])

        aggregated_state = aggregate_findings({
            "findings": findings,
            "runtime_options": {"cross_bucket_dedup": False},
            "warnings": [],
        })
        aggregated = aggregated_state["aggregated_findings"]
        self.assertEqual(aggregated[0]["finding_type"], "issue")
        self.assertIn("expected_vs_actual", aggregated[0]["payload"])

        result = project_prescription_review_to_record_findings(
            {
                "findings": aggregated,
                "table_batch_report": {
                    "schema_version": "v2",
                    "patients": [{"patient_id": "rec-dose", "patient_meta": {"patient_external_id": "patient-dose"}}],
                },
            },
            request_input,
            {"external_run_id": "task-dose", "completed_at": "done"},
        )

        finding = result["records"][0]["findings"][0]
        self.assertEqual(finding["finding_status"], "issue")
        self.assertEqual(finding["dimension"], "用法用量")
        self.assertEqual(finding["title"], "PPI 用法用量需复核")
        self.assertEqual(finding["summary"], finding["conclusion"])
        self.assertEqual(finding["actual"]["dose"], "20mg")
        self.assertEqual(finding["expected"]["single_dose"], "40mg")
        self.assertGreaterEqual(len(finding["violations"]), 2)
        self.assertIn("实际单次剂量20mg，低于推荐单次剂量40mg", finding["trigger_reason"])
        self.assertNotIn("PPI route", finding["trigger_reason"])
        self.assertIn("艾司奥美拉唑镁肠溶片", finding["conclusion"])
        self.assertIn("单次剂量20mg", finding["conclusion"])
        self.assertIn("单次剂量40mg", finding["conclusion"])
        self.assertIn("推荐为", finding["conclusion"])
        self.assertIn("给药途径口服", finding["conclusion"])
        self.assertNotIn("给药途径oral", finding["conclusion"])
        self.assertEqual(finding["recommendation"], finding["conclusion"])
        self.assertIn("说明书蒸馏", finding["action_recommendation"])
        serialized_evidence = json.dumps(finding["evidence"], ensure_ascii=False)
        self.assertIn("table_cell", serialized_evidence)
        self.assertNotIn("PPI 表格批量规则筛查参考依据", serialized_evidence)

    def test_ppi_single_json_duration_gap_projects_unreasonable_conclusion(self):
        from app.external.record_findings_projection import project_prescription_review_to_record_findings
        from app.graph.nodes.aggregate_findings import aggregate_findings
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.json_parser import parse_prescription_json_payload
        from app.tools.bind_evidence import bind_evidence

        request_input = _ppi_input(
            records=[
                {
                    "record_id": "rec-duration-gap",
                    "prescription_no": "500",
                    "patient": {"id": "patient-duration-gap", "gender": "女", "age": 55},
                    "diagnosis": ["胃溃疡"],
                    "drugs": [
                        {
                            "drug_id": "drug-duration-gap",
                            "drug_name": "艾司奥美拉唑镁肠溶片",
                            "dose": "40",
                            "dose_unit": "mg",
                            "frequency": "qd",
                            "route": "口服",
                            "days": 500,
                        }
                    ],
                }
            ]
        )
        sheet = parse_prescription_json_payload(request_input)
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({"table_patient_facts": patients})
        self.assertEqual(len(findings), 1)
        for finding in findings:
            finding["evidence"] = bind_evidence(finding, finding["_evidence_candidates"])

        aggregated_state = aggregate_findings({
            "findings": findings,
            "runtime_options": {"cross_bucket_dedup": False},
            "warnings": [],
        })
        result = project_prescription_review_to_record_findings(
            {
                "findings": aggregated_state["aggregated_findings"],
                "table_batch_report": {
                    "schema_version": "v2",
                    "patients": [{"patient_id": "rec-duration-gap"}],
                },
            },
            request_input,
            {"external_run_id": "task-duration-gap", "completed_at": "done"},
        )

        finding = result["records"][0]["findings"][0]
        self.assertEqual(finding["finding_status"], "issue")
        self.assertEqual(finding["dimension"], "用法用量")
        self.assertEqual(finding["actual"]["duration"], "500天")
        self.assertIn("duration_outside_range", [item.get("op") for item in finding["violations"]])
        self.assertIn("实际疗程500天，长于推荐疗程", finding["trigger_reason"])
        self.assertIn("疗程500天", finding["conclusion"])
        self.assertIn("PPI 用法用量需复核", finding["conclusion"])

    def test_ppi_single_json_indication_and_special_population_conclusions_are_specific(self):
        from app.external.record_findings_projection import project_prescription_review_to_record_findings
        from app.graph.nodes.aggregate_findings import aggregate_findings
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.json_parser import parse_prescription_json_payload
        from app.tools.bind_evidence import bind_evidence

        request_input = _ppi_input(
            records=[
                {
                    "record_id": "rec-cardiac",
                    "row_index": 13,
                    "prescription_no": "592",
                    "patient": {"id": "c0971378", "gender": "男", "age": 67},
                    "diagnosis": [
                        "高血压",
                        "心衰疾病科门诊",
                        "冠状动脉粥样硬化性心脏病",
                        "冠状动脉支架植入术后",
                        "高胆固醇血症",
                    ],
                    "drugs": [
                        {
                            "drug_id": "drug-rabeprazole",
                            "drug_name": "雷贝拉唑钠肠溶片",
                            "spec": "10mg*28",
                            "dose": 10,
                            "dose_unit": "mg",
                            "frequency": "qd",
                            "route": "口服",
                        },
                        {
                            "drug_id": "drug-inhaler",
                            "drug_name": "布地奈德福莫特罗吸入粉雾剂（II）",
                            "dose": 1,
                            "frequency": "bid",
                            "route": "吸入",
                        },
                    ],
                }
            ]
        )
        sheet = parse_prescription_json_payload(request_input)
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({"table_patient_facts": patients})
        for finding in findings:
            finding["evidence"] = bind_evidence(finding, finding["_evidence_candidates"])
        aggregated = aggregate_findings({
            "findings": findings,
            "runtime_options": {"cross_bucket_dedup": False},
            "warnings": [],
        })["aggregated_findings"]

        result = project_prescription_review_to_record_findings(
            {
                "findings": aggregated,
                "table_batch_report": {
                    "schema_version": "v2",
                    "patients": [{"patient_id": "rec-cardiac", "patient_meta": {"patient_external_id": "c0971378"}}],
                },
            },
            request_input,
            {"external_run_id": "task-cardiac", "completed_at": "done"},
        )

        by_rule = {finding["rule_id"]: finding for finding in result["records"][0]["findings"]}
        indication = by_rule["ppi_indication_required_v1"]
        self.assertIn("患者诊断为「高血压、心衰疾病科门诊", indication["conclusion"])
        self.assertIn("雷贝拉唑钠肠溶片", indication["conclusion"])
        self.assertIn("未匹配", indication["conclusion"])
        self.assertEqual(indication["recommendation"], indication["conclusion"])
        self.assertIn("请确认是否存在", indication["action_recommendation"])
        self.assertNotIn("PPI use requires", indication["trigger_reason"])

        special_population = by_rule["ppi_selection_special_population_v1"]
        self.assertIn("67岁", special_population["conclusion"])
        self.assertIn("雷贝拉唑钠肠溶片", special_population["conclusion"])
        self.assertIn("特殊人群/器官功能状态复核信号", special_population["conclusion"])
        self.assertEqual(special_population["recommendation"], special_population["conclusion"])
        self.assertIn("复核所选 PPI 品种", special_population["action_recommendation"])
        self.assertNotIn("PPI selection should", special_population["trigger_reason"])

    def test_ppi_single_json_chronic_gastritis_heartburn_requires_indication_review(self):
        result = _project_ppi_records([
            {
                "record_id": "rec-gastritis-heartburn",
                "row_index": 13,
                "prescription_no": "RX20260526013",
                "patient": {"id": "P20260526013", "name": "杨五", "gender": "男", "age": 30},
                "department": "消化内科",
                "doctor_name": "朱医师",
                "diagnosis": ["慢性胃炎伴烧心"],
                "drugs": [
                    {
                        "drug_id": "drug-pantoprazole",
                        "drug_name": "注射用泮托拉唑钠",
                        "dose": 40,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "静脉滴注",
                        "days": 3,
                    }
                ],
            }
        ])

        findings = result["records"][0]["findings"]
        by_rule = {finding["rule_id"]: finding for finding in findings}
        indication = by_rule["ppi_indication_required_v1"]
        self.assertEqual(indication["title"], "PPI 适应证需复核")
        self.assertIn("慢性胃炎伴烧心", indication["conclusion"])
        self.assertIn("未匹配", indication["conclusion"])
        self.assertEqual(indication["actual"]["supporting_indication_tags"], [])
        self.assertEqual(indication["actual"]["symptom_only_indication_tags"], ["symptomatic_gerd"])

    def test_ppi_single_json_duplicate_conclusion_names_both_acid_suppressors(self):
        result = _project_ppi_records([
            {
                "record_id": "rec-duplicate",
                "patient": {"id": "patient-duplicate", "gender": "男", "age": 60},
                "diagnosis": ["慢性胃炎"],
                "drugs": [
                    {
                        "drug_id": "drug-omeprazole",
                        "drug_name": "奥美拉唑肠溶胶囊",
                        "dose": 20,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "口服",
                    },
                    {
                        "drug_id": "drug-rabeprazole",
                        "drug_name": "雷贝拉唑钠肠溶片",
                        "dose": 10,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "口服",
                    },
                ],
            }
        ])

        by_rule = {finding["rule_id"]: finding for finding in result["records"][0]["findings"]}
        duplicate = by_rule["ppi_duplicate_ppi_or_pcab_v1"]
        self.assertIn("重复或联合抑酸用药", duplicate["conclusion"])
        self.assertIn("奥美拉唑肠溶胶囊", duplicate["conclusion"])
        self.assertIn("雷贝拉唑钠肠溶片", duplicate["conclusion"])
        self.assertEqual(duplicate["actual"]["drug_count"], 2)
        self.assertEqual(duplicate["expected"]["min_count"], 2)
        self.assertEqual(duplicate["recommendation"], duplicate["conclusion"])

    def test_ppi_single_json_omeprazole_clopidogrel_ddi_conclusion_is_specific(self):
        result = _project_ppi_records([
            {
                "record_id": "rec-ddi",
                "patient": {"id": "patient-ddi", "gender": "男", "age": 60},
                "diagnosis": ["冠状动脉粥样硬化性心脏病"],
                "drugs": [
                    {
                        "drug_id": "drug-omeprazole",
                        "drug_name": "奥美拉唑肠溶胶囊",
                        "dose": 20,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "口服",
                    },
                    {
                        "drug_id": "drug-clopidogrel",
                        "drug_name": "硫酸氢氯吡格雷片",
                        "dose": 75,
                        "dose_unit": "mg",
                        "frequency": "qd",
                        "route": "口服",
                    },
                ],
            }
        ])

        by_rule = {finding["rule_id"]: finding for finding in result["records"][0]["findings"]}
        ddi = by_rule["ppi_omeprazole_clopidogrel_ddi_v1"]
        self.assertIn("PPI 相关相互作用", ddi["conclusion"])
        self.assertIn("氯吡格雷", ddi["conclusion"])
        self.assertIn("奥美拉唑", ddi["conclusion"])
        # Conclusion now prefers asset-specific management/mechanism so it surfaces concrete
        # clinical action rather than the rule-level generic recommendation. The asset text
        # carries the same intent (prefer weak CYP2C19 inhibitor PPIs for clopidogrel users).
        self.assertIn("CYP2C19", ddi["conclusion"])
        self.assertTrue(
            "雷贝拉唑" in ddi["conclusion"] or "泮托拉唑" in ddi["conclusion"],
            msg=f"expected asset-derived alternative PPI in conclusion: {ddi['conclusion']}",
        )
        self.assertNotIn("Prefer pantoprazole/rabeprazole", ddi["conclusion"])
        self.assertNotIn("。。", ddi["conclusion"])
        self.assertTrue(ddi["conclusion"].endswith("。"))
        # action_recommendation continues to surface the rule-level generic recommendation
        # so callers can show both the high-level guidance and the specific evidence text.
        self.assertIn("请优先评估换用 CYP2C19", ddi["action_recommendation"])
        self.assertEqual(ddi["recommendation"], ddi["conclusion"])

    def test_ppi_single_json_hp_incomplete_conclusion_names_missing_components(self):
        result = _project_ppi_records([
            {
                "record_id": "rec-hp",
                "patient": {"id": "patient-hp", "gender": "女", "age": 40},
                "diagnosis": ["幽门螺杆菌感染"],
                "drugs": [
                    {
                        "drug_id": "drug-omeprazole",
                        "drug_name": "奥美拉唑肠溶胶囊",
                        "dose": 20,
                        "dose_unit": "mg",
                        "frequency": "bid",
                        "route": "口服",
                    },
                    {
                        "drug_id": "drug-amoxicillin",
                        "drug_name": "阿莫西林胶囊",
                        "dose": 1000,
                        "dose_unit": "mg",
                        "frequency": "bid",
                        "route": "口服",
                    },
                ],
            }
        ])

        by_rule = {finding["rule_id"]: finding for finding in result["records"][0]["findings"]}
        hp = by_rule["ppi_hp_eradication_regimen_incomplete_v1"]
        self.assertIn("Hp 根除相关适应证", hp["conclusion"])
        self.assertIn("缺少或需核对「铋剂、第2种 Hp 抗菌药」", hp["conclusion"])
        self.assertEqual(hp["actual"]["has_acid_suppressor"], True)
        self.assertEqual(hp["actual"]["has_bismuth"], False)
        self.assertEqual(hp["actual"]["hp_antibiotic_count"], 1)
        self.assertEqual(hp["recommendation"], hp["conclusion"])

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


class ExternalPrescriptionReviewHelperTests(unittest.TestCase):
    def test_submit_external_prescription_json_review_writes_inline_input(self):
        from app.services.terminology_vocabulary import load_seed
        from app.services.review_service import submit_external_prescription_json_review

        conn = MagicMock()

        class _Result:
            rowcount = 1

        async def fake_enqueue(*_args, **_kwargs):
            return None

        skill_version_row = {
            "skill_id": "ppi-single-skill",
            "skill_code": "platform-ppi-single-json-v1",
            "applicable_review_type": "ppi_medication_review",
            "execution_profile": "medical_strict",
            "skill_scope": "clinical",
            "domain_engine": "clinical",
            "default_launch_contract_json": None,
            "capability_type": "medication_analysis",
            "skill_version_id": "ppi-single-version",
            "version_label": "v1",
            "runtime_mode": "default",
            "runtime_adapter": "clinical_prescription_json",
            "authoring_bundle_json": '{"product_id":"ppi_single_review"}',
            "authoring_meta_json": "{}",
            "runtime_bundle_json": "{}",
            "launch_contract_json": None,
        }
        with patch("app.services.terminology_store.select_for_version", return_value={"snapshot": load_seed(), "identity": {"selection_reason": "source_unknown"}}), patch("app.services.review_service._resolve_review_input", return_value=(["ppi_medication_review"], ["ppi-single-skill"])), patch(
            "app.services.review_service.fetch_one",
            return_value=skill_version_row,
        ), patch("app.services.review_service._validate_review_launch_input"), patch(
            "app.services.review_service._apply_engine_routing", return_value="medical_strict"
        ), patch(
            "app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc-1", "doc-2"]
        ), patch(
            "app.services.system_settings_service.get_kb_default_pdf_parse_strategy", return_value="default"
        ), patch(
            "app.services.review_service._assert_kb_bindings_ready"
        ), patch(
            "app.services.review_service._bound_reference_doc_ids", return_value={"doc-1"}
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
            response = asyncio.run(
                submit_external_prescription_json_review(
                    conn,
                    tenant_id="tenant-1",
                    facade_user_id="external_facade:tenant-1",
                    external_run_id="11111111-1111-1111-1111-111111111111",
                    exposure_id="exp-ppi",
                    selected_skill_ids=["ppi-single-skill"],
                    skill_version_id="ppi-single-version",
                    kb_doc_ids=["doc-1", "doc-3"],
                    prescription_json=_ppi_input(),
                    mode="production",
                    idempotency_key="idem-1",
                    request_options={"runtime_options": {"strict_mode": True}},
                )
            )

        self.assertEqual(response["kind"], "review_run")
        insert_calls = [call for call in mock_execute.call_args_list if "INSERT INTO review_runs" in call.args[1]]
        self.assertEqual(len(insert_calls), 1)
        insert_params = insert_calls[0].args[2]
        runtime_options = json.loads(insert_params[9])
        selected_snapshot = json.loads(insert_params[4])
        self.assertEqual(selected_snapshot[0]["runtime_adapter"], "clinical_prescription_json")
        self.assertEqual(runtime_options["_accessible_kb_doc_ids"], ["doc-1"])
        self.assertEqual(runtime_options["version_id_for_run"], "ppi-single-version")
        self.assertEqual(
            runtime_options["skill_run_context"]["inline_input"]["prescription_json"]["records"][0]["record_id"],
            "rec-1",
        )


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
