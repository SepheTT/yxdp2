from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _member_user():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="member-1",
        role="member",
        display_name="Member",
        auth_method="test",
        department="pharmacy",
        is_department_head=False,
    )


def _clinical_reviewer_user():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="clinical-1",
        role="member",
        display_name="Clinical Reviewer",
        auth_method="test",
        department="pharmacy",
        is_department_head=False,
        is_clinical_reviewer=True,
    )


def _other_member_user():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="member-2",
        role="member",
        display_name="Other Member",
        auth_method="test",
        department="pharmacy",
        is_department_head=False,
    )


class TestSkillNormalizerApi(unittest.TestCase):
    def setUp(self) -> None:
        from app.api.v1.skill_normalizer import router
        from app.api.deps import get_current_user, get_db

        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = object()
        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _member_user

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    @patch("app.services.skill_normalizer.pipeline.fetch_one")
    def test_load_draft_record_prefetches_report_template_json_for_publish_hash(self, mock_fetch_one) -> None:
        from app.services.skill_normalizer.pipeline import _load_draft_record

        mock_fetch_one.return_value = {
            "skill_version_id": "draft-1",
            "skill_id": "skill-1",
            "report_template_json": '{"template_id":"chart_qc_inpatient_v1"}',
            "is_published": 0,
        }

        row = _load_draft_record(self.mock_conn, "draft-1")

        self.assertEqual(row["report_template_json"], '{"template_id":"chart_qc_inpatient_v1"}')
        self.assertIn("sv.report_template_json", mock_fetch_one.call_args.args[1])

    @patch("app.services.skill_normalizer.pipeline.fetch_one")
    def test_hash_echo_validator_requires_all_hashes_for_chart_qc_v2(self, mock_fetch_one) -> None:
        from app.services.skill_normalizer.pipeline import validate_hash_echo

        mock_fetch_one.return_value = {
            "skill_version_id": "draft-1",
            "skill_id": "skill-1",
            "catalog_hash": "new-catalog-hash",
            "facts_contract_id": "chart_qc_inpatient_v2",
            "report_template_id": "chart_qc_inpatient_v1",
            "method_compile_hash": "new-method-hash",
            "is_published": 0,
            "owner_user_id": "member-1",
        }
        with self.assertRaisesRegex(ValueError, "preview_hash_echo_missing:catalog_hash"):
            validate_hash_echo(self.mock_conn, draft_id="draft-1")

    @patch("app.services.skill_normalizer.pipeline.fetch_one")
    def test_hash_echo_validator_rejects_changed_method_hash(self, mock_fetch_one) -> None:
        from app.services.skill_normalizer.pipeline import validate_hash_echo

        mock_fetch_one.return_value = {
            "skill_version_id": "draft-1",
            "skill_id": "skill-1",
            "catalog_hash": "new-catalog-hash",
            "facts_contract_id": "chart_qc_inpatient_v2",
            "report_template_id": "chart_qc_inpatient_v1",
            "method_compile_hash": "new-method-hash",
            "is_published": 0,
            "owner_user_id": "member-1",
        }
        with self.assertRaisesRegex(ValueError, "preview_hash_stale:method_compile_hash"):
            validate_hash_echo(
                self.mock_conn,
                draft_id="draft-1",
                catalog_hash_at_preview="new-catalog-hash",
                facts_contract_id_at_preview="chart_qc_inpatient_v2",
                report_template_id_at_preview="chart_qc_inpatient_v1",
                method_compile_hash_at_preview="old-method-hash",
            )

    @patch("app.services.skill_normalizer.pipeline.fetch_one")
    def test_hash_echo_validator_requires_echo_for_non_v2_draft_with_hash_material(self, mock_fetch_one) -> None:
        from app.services.skill_normalizer.pipeline import validate_hash_echo

        mock_fetch_one.return_value = {
            "skill_version_id": "draft-1",
            "skill_id": "skill-1",
            "catalog_hash": "",
            "facts_contract_id": "shandong_chart_qc_v1",
            "report_template_id": "shandong_chart_qc_v1",
            "method_compile_hash": "",
            "is_published": 0,
            "owner_user_id": "member-1",
        }

        with self.assertRaisesRegex(ValueError, "preview_hash_echo_missing:facts_contract_id"):
            validate_hash_echo(self.mock_conn, draft_id="draft-1")

    @patch("app.services.skill_normalizer.pipeline.fetch_one")
    def test_hash_echo_validator_allows_legacy_draft_without_hash_material(self, mock_fetch_one) -> None:
        from app.services.skill_normalizer.pipeline import validate_hash_echo

        mock_fetch_one.return_value = {
            "skill_version_id": "draft-1",
            "skill_id": "skill-1",
            "catalog_hash": "",
            "facts_contract_id": "",
            "report_template_id": "",
            "method_compile_hash": "",
            "is_published": 0,
            "owner_user_id": "member-1",
        }

        validate_hash_echo(self.mock_conn, draft_id="draft-1")

    @patch("app.api.v1.skill_normalizer.preview_draft")
    def test_preview_endpoint_returns_expected_payload(self, mock_preview_draft) -> None:
        from app.services.skill_normalizer.models import MappingCoverage, PreviewDict
        from app.services.skill_normalizer.pipeline import NormalizePreviewResult

        mock_preview_draft.return_value = NormalizePreviewResult(
            skill_id="skill-1",
            draft_id="draft-1",
            preview=PreviewDict(
                trigger_conditions=["触发条件"],
                judgment_points=["判断点"],
                required_sections=["医嘱单"],
                output_format="输出格式",
                evidence_requirement="证据要求",
            ),
            method_readiness={
                "method_type": "chart_qc_case_review",
                "domain_variant": None,
                "support_status": "existing_supported",
                "publish_gate": "existing_gate",
                "publish_allowed_now": False,
                "publish_blocked_reason": None,
                "warnings": [],
            },
            warnings=[],
            mapping_coverage=MappingCoverage(),
            publishable=True,
            reasoning_schema={"reasoning_units": []},
            authoring_meta={},
            clinical_intent="intent",
            logic_notes="notes",
            applicable_review_type="chart_qc_case_review",
            review_type_source="author_hint",
            candidate_review_types=[],
            needs_review_type_confirmation=False,
        )

        resp = self.client.post(
            "/api/v1/skill-normalize/preview",
            json={
                "nl_description": "检查围手术期抗菌药是否规范",
                "source": {"type": "guideline_doc", "doc_ids": ["doc-1"]},
                "skill_scope_hint": "case",
                "applicable_review_type_hint": "chart_qc_case_review",
                "catalog_id_hint": "chart_qc_shandong_inpatient_v1",
                "facts_contract_id_hint": "chart_qc_inpatient_v2",
                "report_template_id_hint": "chart_qc_inpatient_v1",
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["draft_id"], "draft-1")
        self.assertEqual(data["skill_id"], "skill-1")
        self.assertTrue(data["publishable"])
        self.assertEqual(data["method_readiness"]["method_type"], "chart_qc_case_review")
        self.assertEqual(data["method_readiness"]["publish_gate"], "existing_gate")
        kwargs = mock_preview_draft.call_args.kwargs
        self.assertEqual(kwargs["catalog_id_hint"], "chart_qc_shandong_inpatient_v1")
        self.assertEqual(kwargs["facts_contract_id_hint"], "chart_qc_inpatient_v2")
        self.assertEqual(kwargs["report_template_id_hint"], "chart_qc_inpatient_v1")

    @patch("app.api.v1.skill_normalizer.list_available_fixtures")
    def test_fixtures_endpoint_returns_registry_payload(self, mock_list_available_fixtures) -> None:
        from app.services.skill_normalizer.fixtures_registry import FixtureMeta

        mock_list_available_fixtures.return_value = [
            FixtureMeta(
                fixture_id="typical_inpatient",
                title="典型住院病例",
                scenario_kind="canonical_case",
                category="inpatient",
                status="placeholder",
                compliance_notice="待合规填充",
                tags=["placeholder"],
            )
        ]

        resp = self.client.get("/api/v1/skill-normalize/fixtures")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()["data"]
        self.assertEqual(payload[0]["fixture_id"], "typical_inpatient")
        self.assertEqual(payload[0]["status"], "placeholder")

    def test_method_types_endpoint_returns_phase2_registry_payload(self) -> None:
        resp = self.client.get("/api/v1/skill-normalize/method-types")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()["data"]
        by_type = {item["review_type"]: item for item in payload}

        self.assertEqual(by_type["chart_qc_case_review"]["support_status"], "existing_supported")
        self.assertEqual(by_type["chart_qc_case_review"]["facts_contract_id"], "chart_qc_inpatient_v2")
        self.assertEqual(
            by_type["chart_qc_case_review"]["available_catalogs"],
            ["chart_qc_generic_inpatient_v1", "chart_qc_shandong_inpatient_v1"],
        )
        self.assertEqual(by_type["chart_qc_case_review"]["available_facts_contracts"], ["chart_qc_inpatient_v2"])
        self.assertEqual(by_type["chart_qc_case_review"]["default_facts_contract"], "chart_qc_inpatient_v2")
        self.assertEqual(by_type["medication_analysis_case_review"]["support_status"], "v2_mvp_supported")
        self.assertEqual(by_type["followup_plan"]["support_status"], "v2_mvp_supported")
        self.assertEqual(by_type["followup_plan"]["publish_gate"], "after_dryrun")
        self.assertTrue(by_type["followup_plan"]["authoring_hint_allowed"])
        self.assertTrue(by_type["followup_plan"]["nl_authoring_persist_supported"])
        self.assertTrue(by_type["followup_plan"]["method_run_assertion_required"])
        self.assertFalse(by_type["followup_plan"]["knowledge_evidence_required"])
        self.assertEqual(by_type["stroke_medication_review"]["phase"], "Phase 8")
        self.assertEqual(by_type["stroke_medication_review"]["method_type"], "medication_analysis_case_review")
        self.assertEqual(by_type["stroke_medication_review"]["domain_variant"], "stroke_medication_review")
        self.assertEqual(by_type["stroke_medication_review"]["publish_gate"], "after_dryrun")
        self.assertTrue(by_type["stroke_medication_review"]["nl_authoring_persist_supported"])
        self.assertTrue(by_type["stroke_medication_review"]["method_run_assertion_required"])
        self.assertTrue(by_type["stroke_medication_review"]["knowledge_evidence_required"])
        self.assertEqual(by_type["insurance_appeal"]["support_status"], "planned_hybrid")
        self.assertEqual(by_type["insurance_appeal"]["phase"], "Phase 6")
        self.assertTrue(by_type["insurance_appeal"]["nl_authoring_persist_supported"])
        self.assertTrue(by_type["insurance_appeal"]["method_run_assertion_required"])
        self.assertFalse(by_type["insurance_appeal"]["knowledge_evidence_required"])
        self.assertEqual(by_type["insurance_appeal"]["facts_contract_id"], "generic_clinical_facts_contract_v1")
        self.assertEqual(
            by_type["insurance_appeal"]["hybrid_contract"]["contract_id"],
            "insurance_appeal_hybrid_v1",
        )
        self.assertEqual(
            {item["label"] for item in by_type["insurance_appeal"]["hybrid_contract"]["artifact_schema"]["outputs"]},
            {"申诉正文", "证据附录", "结构化问题点"},
        )
        self.assertEqual(
            {item["label"] for item in by_type["insurance_appeal"]["hybrid_gate_readiness"]["checks"]},
            {"脚本兼容性扫描", "医保政策依据校验", "输出物完整性"},
        )
        self.assertEqual(
            by_type["insurance_appeal"]["hybrid_gate_readiness"]["checks"][0]["status_label"],
            "契约已定义",
        )
        self.assertIsNone(by_type["followup_plan"]["hybrid_contract"])
        self.assertIsNone(by_type["followup_plan"]["hybrid_gate_readiness"])

    def test_capabilities_endpoint_returns_minimal_catalog_payload(self) -> None:
        resp = self.client.get("/api/v1/skill-normalize/capabilities")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()["data"]
        by_id = {item["capability_id"]: item for item in payload}

        self.assertEqual(by_id["extract_patient_facts"]["display_name"], "抽取患者事实")
        self.assertEqual(by_id["extract_patient_facts"]["runtime_step"], "extract_patient_facts")
        self.assertTrue(by_id["extract_patient_facts"]["uses_llm"])
        self.assertIn("medication_analysis_case_review", by_id["extract_patient_facts"]["applicable_method_types"])
        self.assertIn("followup_plan", by_id["extract_patient_facts"]["applicable_method_types"])
        self.assertEqual(
            set(by_id["extract_patient_facts"]),
            {
                "capability_id",
                "display_name",
                "runtime_step",
                "inputs",
                "outputs",
                "uses_llm",
                "evidence_behavior",
                "applicable_method_types",
                "weak_model_notes",
                "validation_issues",
                "validation_status",
            },
        )
        self.assertEqual(by_id["extract_patient_facts"]["validation_issues"], [])
        self.assertEqual(by_id["extract_patient_facts"]["validation_status"], "ready")

    @patch("app.api.v1.skill_normalizer.publish_draft")
    def test_publish_endpoint_passes_explicit_current_user_and_token(self, mock_publish_draft) -> None:
        from app.services.skill_normalizer.pipeline import NormalizePublishResult

        mock_publish_draft.return_value = NormalizePublishResult(
            skill_id="skill-1",
            skill_version_id="draft-1",
            status="published",
            reason=None,
        )

        resp = self.client.post(
            "/api/v1/skill-normalize/publish",
            json={
                "draft_id": "draft-1",
                "method_version": "1.0.0",
                "release_note": "release",
                "approval_token_id": "token-1",
                "catalog_hash_at_preview": "hash-1",
                "facts_contract_id_at_preview": "chart_qc_inpatient_v2",
                "report_template_id_at_preview": "chart_qc_inpatient_v1",
                "method_compile_hash_at_preview": "method-hash-1",
            },
        )

        self.assertEqual(resp.status_code, 200)
        kwargs = mock_publish_draft.call_args.kwargs
        self.assertEqual(kwargs["current_user_id"], "member-1")
        self.assertFalse(kwargs["is_admin"])
        self.assertEqual(kwargs["approval_token_id"], "token-1")
        self.assertEqual(kwargs["catalog_hash_at_preview"], "hash-1")
        self.assertEqual(kwargs["facts_contract_id_at_preview"], "chart_qc_inpatient_v2")
        self.assertEqual(kwargs["report_template_id_at_preview"], "chart_qc_inpatient_v1")
        self.assertEqual(kwargs["method_compile_hash_at_preview"], "method-hash-1")
        self.assertIsNotNone(kwargs["current_user_id"])

    @patch("app.api.v1.skill_normalizer.publish_draft", side_effect=ValueError("publish_restricted_requires_approval_token"))
    def test_publish_endpoint_maps_restricted_error_to_403(self, _mock_publish_draft) -> None:
        resp = self.client.post(
            "/api/v1/skill-normalize/publish",
            json={"draft_id": "draft-1", "method_version": "1.0.0"},
        )
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.v1.skill_normalizer.validate_hash_echo", side_effect=ValueError("preview_hash_stale:catalog_hash"))
    def test_dryrun_endpoint_rejects_stale_preview_hash(self, _mock_validate_hash_echo) -> None:
        resp = self.client.post(
            "/api/v1/skill-normalize/dryrun",
            json={
                "draft_version_id": "draft-1",
                "fixture_id": "fixture-1",
                "catalog_hash_at_preview": "old-hash",
            },
        )
        self.assertEqual(resp.status_code, 422)

    @patch("app.api.v1.skill_normalizer.validate_hash_echo")
    @patch("app.api.v1.skill_normalizer.run_dryrun")
    def test_dryrun_endpoint_passes_current_user(self, mock_run_dryrun, _mock_validate_hash_echo) -> None:
        from app.services.skill_normalizer.dryrun_service import NormalizeDryRunResult

        mock_run_dryrun.return_value = NormalizeDryRunResult(
            run_id="run-1",
            run_purpose="authoring_dryrun",
            status="success",
            findings_count=2,
            method_run_assertion={
                "assertion_version": 1,
                "run_id": "run-1",
                "task_archetype": "chart_qc_case_review",
                "status": "succeeded",
                "blocking_reasons": [],
            },
        )

        resp = self.client.post(
            "/api/v1/skill-normalize/dryrun",
            json={
                "draft_version_id": "draft-1",
                "fixture_id": "fixture-1",
                "stream": False,
            },
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["method_run_assertion"]["assertion_version"], 1)
        self.assertEqual(data["method_run_assertion"]["status"], "succeeded")
        kwargs = mock_run_dryrun.call_args.kwargs
        self.assertEqual(kwargs["current_user_id"], "member-1")
        self.assertFalse(kwargs["is_admin"])

    @patch("app.api.v1.skill_normalizer.get_dryrun_assertion")
    def test_dryrun_assertion_endpoint_passes_current_user(self, mock_get_assertion) -> None:
        mock_get_assertion.return_value = {
            "assertion_version": 1,
            "run_id": "run-1",
            "status": "succeeded",
            "blocking_reasons": [],
        }

        resp = self.client.post(
            "/api/v1/skill-normalize/dryrun-assertion",
            json={"draft_version_id": "draft-1", "run_id": "run-1"},
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["assertion_version"], 1)
        kwargs = mock_get_assertion.call_args.kwargs
        self.assertEqual(kwargs["current_user_id"], "member-1")
        self.assertFalse(kwargs["is_admin"])

    @patch("app.api.v1.skill_normalizer.validate_hash_echo")
    @patch("app.api.v1.skill_normalizer.run_dryrun", side_effect=ValueError("fixture_content_not_populated"))
    def test_dryrun_endpoint_maps_placeholder_fixture_to_422(
        self,
        _mock_run_dryrun,
        _mock_validate_hash_echo,
    ) -> None:
        resp = self.client.post(
            "/api/v1/skill-normalize/dryrun",
            json={"draft_version_id": "draft-1", "fixture_id": "fixture-1"},
        )
        self.assertEqual(resp.status_code, 422)

    @patch("app.api.v1.skill_normalizer.approve_dryrun")
    def test_dryrun_approve_endpoint_passes_current_user(self, mock_approve_dryrun) -> None:
        from app.services.skill_normalizer.dryrun_service import NormalizeDryRunApproveResult
        from app.api.deps import get_current_user

        self.app.dependency_overrides[get_current_user] = _clinical_reviewer_user

        mock_approve_dryrun.return_value = NormalizeDryRunApproveResult(
            draft_id="draft-1",
            run_id="run-1",
            approved_at="2026-04-19T10:00:00Z",
        )

        resp = self.client.post(
            "/api/v1/skill-normalize/dryrun-approve",
            json={"draft_version_id": "draft-1", "run_id": "run-1"},
        )

        self.assertEqual(resp.status_code, 200)
        kwargs = mock_approve_dryrun.call_args.kwargs
        self.assertEqual(kwargs["current_user_id"], "clinical-1")
        self.assertFalse(kwargs["is_admin"])

    @patch("app.api.v1.skill_normalizer.approve_dryrun")
    def test_dryrun_approve_endpoint_requires_clinical_reviewer(self, mock_approve_dryrun) -> None:
        resp = self.client.post(
            "/api/v1/skill-normalize/dryrun-approve",
            json={"draft_version_id": "draft-1", "run_id": "run-1"},
        )

        self.assertEqual(resp.status_code, 403)
        mock_approve_dryrun.assert_not_called()

    @patch("app.api.v1.skill_normalizer.resolve_alert")
    @patch("app.api.v1.skill_normalizer.fetch_one")
    def test_alert_resolve_endpoint_passes_current_user(self, mock_fetch_one, mock_resolve_alert) -> None:
        mock_fetch_one.return_value = {"owner_user_id": "member-1", "updated_by": "member-1"}
        mock_resolve_alert.return_value = {
            "alert_id": "alert-1",
            "skill_id": "skill-1",
            "skill_version_id": "draft-1",
            "resolved_at": "2026-04-19T10:00:00Z",
            "resolved_by": "member-1",
            "resolved_action": "accept_no_action",
            "resolve_note": "accepted",
            "switched_to_version_id": None,
            "skill_status": "published",
            "publish_restricted": False,
        }

        resp = self.client.post(
            "/api/v1/skill-normalize/alerts/alert-1/resolve",
            json={"action": "accept_no_action", "note": "accepted"},
        )

        self.assertEqual(resp.status_code, 200)
        kwargs = mock_resolve_alert.call_args.kwargs
        self.assertEqual(kwargs["resolved_by"], "member-1")
        self.assertEqual(kwargs["action"], "accept_no_action")

    @patch("app.api.v1.skill_normalizer.fetch_one")
    def test_alert_resolve_endpoint_blocks_unrelated_member(self, mock_fetch_one) -> None:
        from app.api.deps import get_current_user

        self.app.dependency_overrides[get_current_user] = _other_member_user
        mock_fetch_one.return_value = {"owner_user_id": "member-1", "updated_by": "member-1"}

        resp = self.client.post(
            "/api/v1/skill-normalize/alerts/alert-1/resolve",
            json={"action": "accept_no_action", "note": "accepted"},
        )
        self.assertEqual(resp.status_code, 403)


if __name__ == "__main__":
    unittest.main()
