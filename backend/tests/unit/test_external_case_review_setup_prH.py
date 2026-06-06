from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch


class CaseReviewExposureSetupTests(unittest.TestCase):
    def test_admin_setup_uses_public_kb_binding_helper(self):
        source = (
            Path(__file__).resolve().parents[2]
            / "app/services/external_skill_exposure_admin_service.py"
        ).read_text(encoding="utf-8")

        self.assertIn("from app.services.review_service import assert_kb_bindings_ready", source)
        self.assertNotIn("import _assert_kb_bindings_ready", source)

    def test_setup_resolvable_blockers_registry_only_contains_kb_allowlist(self):
        from app.services.external_skill_exposure_admin_service import SETUP_RESOLVABLE_BLOCKERS

        self.assertEqual(SETUP_RESOLVABLE_BLOCKERS, frozenset({"CASE_REVIEW_KB_ALLOWLIST_REQUIRED"}))

    def test_require_readiness_creatable_only_resolves_case_review_kb_setup(self):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            _require_readiness_creatable,
        )

        _require_readiness_creatable(
            {
                "status": "setup_required",
                "blockers": [{"code": "CASE_REVIEW_KB_ALLOWLIST_REQUIRED", "setup_fields": ["kb_doc_ids"]}],
            },
            adapter_kind="case_review_pdf",
            runtime_options={"kb_doc_ids": ["doc-1"]},
        )

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            _require_readiness_creatable(
                {
                    "status": "blocked",
                    "blockers": [{"code": "ADAPTER_NOT_IMPLEMENTED"}],
                },
                adapter_kind="case_review_pdf",
                runtime_options={"kb_doc_ids": ["doc-1"]},
            )

        self.assertEqual(ctx.exception.code, "EXPOSURE_NOT_READY")

    @patch("app.services.external_skill_exposure_admin_service.fetch_all")
    @patch("app.services.library_access_service.resolve_readable_doc_ids")
    @patch("app.services.review_service.assert_kb_bindings_ready")
    @patch("app.services.review_service.validate_and_prepare_graph_input")
    def test_kb_setup_validator_requires_binding_visibility_and_intersection(
        self,
        mock_validate_graph_input,
        mock_assert_bindings,
        mock_readable_doc_ids,
        mock_fetch_all,
    ):
        from app.services.external_skill_exposure_admin_service import _validate_case_review_runtime_options

        mock_validate_graph_input.return_value = (["chart_qc"], ["skill-1"])
        mock_readable_doc_ids.return_value = {"doc-1", "doc-2"}
        mock_fetch_all.return_value = [{"doc_id": "doc-1"}]

        result = _validate_case_review_runtime_options(
            MagicMock(),
            tenant_id="hospital-a",
            skill_id="skill-1",
            runtime_options={"selected_skill_ids": ["skill-1"], "kb_doc_ids": ["doc-1"]},
        )

        self.assertEqual(result["selected_skill_ids"], ["skill-1"])
        self.assertEqual(result["kb_doc_ids"], ["doc-1"])
        mock_validate_graph_input.assert_called_once_with(
            ANY,
            ["skill-1"],
            user_id="external_facade:hospital-a",
            role="member",
        )
        mock_assert_bindings.assert_called_once()
        self.assertIn("skill_kb_bindings", mock_fetch_all.call_args.args[1])
        self.assertIn("binding_role = 'reference'", mock_fetch_all.call_args.args[1])

    @patch("app.services.external_skill_exposure_admin_service.validate_facade_user")
    @patch("app.services.external_skill_exposure_admin_service.fetch_all")
    @patch("app.services.library_access_service.resolve_readable_doc_ids")
    @patch("app.services.review_service.assert_kb_bindings_ready")
    @patch("app.services.review_service.validate_and_prepare_graph_input")
    def test_kb_setup_validator_allows_no_kb_when_contract_does_not_need_kb(
        self,
        mock_validate_graph_input,
        mock_assert_bindings,
        mock_readable_doc_ids,
        mock_fetch_all,
        mock_facade_user,
    ):
        from app.services.external_skill_exposure_admin_service import _validate_case_review_runtime_options

        mock_facade_user.return_value = {"user_id": "external_facade:hospital-a", "is_active": True}

        result = _validate_case_review_runtime_options(
            MagicMock(),
            tenant_id="hospital-a",
            skill_id="skill-0603",
            runtime_options={"selected_skill_ids": ["skill-0603"]},
            kb_docs_required=False,
        )

        self.assertEqual(result["selected_skill_ids"], ["skill-0603"])
        self.assertEqual(result["kb_doc_ids"], [])
        mock_validate_graph_input.assert_not_called()
        mock_assert_bindings.assert_not_called()
        mock_readable_doc_ids.assert_not_called()
        mock_fetch_all.assert_not_called()

    @patch("app.services.external_skill_exposure_admin_service.fetch_all")
    @patch("app.services.library_access_service.resolve_readable_doc_ids")
    @patch("app.services.review_service.assert_kb_bindings_ready")
    @patch("app.services.review_service.validate_and_prepare_graph_input")
    def test_kb_setup_validator_fails_when_readable_bound_intersection_is_empty(
        self,
        mock_validate_graph_input,
        _mock_assert_bindings,
        mock_readable_doc_ids,
        mock_fetch_all,
    ):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            _validate_case_review_runtime_options,
        )

        mock_validate_graph_input.return_value = (["chart_qc"], ["skill-1"])
        mock_readable_doc_ids.return_value = {"doc-1"}
        mock_fetch_all.return_value = [{"doc_id": "doc-2"}]

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            _validate_case_review_runtime_options(
                MagicMock(),
                tenant_id="hospital-a",
                skill_id="skill-1",
                runtime_options={"selected_skill_ids": ["skill-1"], "kb_doc_ids": ["doc-1"]},
            )

        self.assertEqual(ctx.exception.code, "CASE_REVIEW_KB_SCOPE_EMPTY")

    @patch("app.services.external_skill_exposure_admin_service.fetch_all")
    @patch("app.services.library_access_service.resolve_readable_doc_ids")
    @patch("app.services.review_service.assert_kb_bindings_ready")
    @patch("app.services.review_service.validate_and_prepare_graph_input")
    def test_kb_setup_validator_fails_when_doc_is_not_visible_to_facade_user(
        self,
        mock_validate_graph_input,
        _mock_assert_bindings,
        mock_readable_doc_ids,
        mock_fetch_all,
    ):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            _validate_case_review_runtime_options,
        )

        mock_validate_graph_input.return_value = (["chart_qc"], ["skill-1"])
        mock_readable_doc_ids.return_value = set()
        mock_fetch_all.return_value = [{"doc_id": "doc-1"}]

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            _validate_case_review_runtime_options(
                MagicMock(),
                tenant_id="hospital-a",
                skill_id="skill-1",
                runtime_options={"selected_skill_ids": ["skill-1"], "kb_doc_ids": ["doc-1"]},
            )

        self.assertEqual(ctx.exception.code, "CASE_REVIEW_KB_DOC_NOT_READABLE")


if __name__ == "__main__":
    unittest.main()
