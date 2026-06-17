from __future__ import annotations

import importlib.util
import unittest
from urllib import error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


def _profile() -> dict:
    return {
        "profile_id": "hospital-core-qc",
        "external_skills": [
            {
                "external_skill_id": "chart_qc_0519.v1",
                "skill_code": "chart_qc_0519",
                "display_name": "病历质控0519",
                "requiredness": "required",
            },
            {
                "external_skill_id": "insurance_appeal.v2",
                "skill_code": "insurance_appeal",
                "display_name": "医保申诉",
                "requiredness": "optional",
            },
        ],
    }


def _skill_row(code: str, skill_id: str = "skill-1", version_id: str = "version-1") -> dict:
    return {
        "skill_id": skill_id,
        "skill_name": code,
        "skill_code": code,
        "capability_type": code,
        "skill_status": "published",
        "skill_version_id": version_id,
        "is_published": 1,
        "runtime_adapter": "deep_agent",
        "runtime_status": "ready",
        "bundle_status": "ready",
    }


class ExternalApiReadinessProfileTests(unittest.TestCase):
    @patch("app.services.external_skill_exposure_readiness_service._resolve_external_exposure_readiness_from_row")
    @patch("app.services.external_skill_exposure_readiness_service._token_scope_summary_by_external_id")
    @patch("app.services.external_skill_exposure_readiness_service._load_skill_version_interfaces")
    @patch("app.services.external_skill_exposure_readiness_service._load_latest_published_skill_rows")
    @patch("app.services.external_skill_exposure_readiness_service._load_exposures_by_external_ids")
    def test_profile_readiness_uses_global_exposure_and_warns_on_tenant_exposure(
        self,
        mock_exposures,
        mock_latest,
        mock_exact,
        mock_tokens,
        mock_resolve,
    ):
        from app.services.external_skill_exposure_readiness_service import resolve_external_api_readiness_for_profile

        row = _skill_row("chart_qc_0519", "skill-0519", "version-0519")
        mock_exposures.return_value = [
            {
                "exposure_id": "global-exp",
                "tenant_id": None,
                "external_skill_id": "chart_qc_0519.v1",
                "skill_id": "skill-0519",
                "skill_version_id": "version-0519",
                "status": "active",
            },
            {
                "exposure_id": "tenant-exp",
                "tenant_id": "hospital-a",
                "external_skill_id": "chart_qc_0519.v1",
                "skill_id": "skill-0519",
                "skill_version_id": "version-0519",
                "status": "active",
            },
        ]
        mock_latest.return_value = [row]
        mock_exact.return_value = [row]
        mock_tokens.return_value = {
            "chart_qc_0519.v1": {
                "visible": True,
                "active_key_count": 1,
                "matching_scope_key_count": 1,
                "tenant_count": 1,
                "key_prefixes": ["ext_abc"],
            },
            "insurance_appeal.v2": {
                "visible": False,
                "active_key_count": 1,
                "matching_scope_key_count": 0,
                "tenant_count": 0,
                "key_prefixes": [],
            },
        }
        mock_resolve.return_value = {
            "status": "ready",
            "skill_id": "skill-0519",
            "skill_version_id": "version-0519",
            "skill_name": "chart_qc_0519",
            "published": True,
            "published_version_id": "version-0519",
            "runtime_adapter": "deep_agent",
            "runtime_status": "ready",
            "bundle_status": "ready",
            "contract_status": "materialized",
            "contract_source": "explicit",
            "interface": {"adapter_kind": "case_review_pdf", "implemented": True},
            "contract": {},
            "blockers": [],
        }

        result = resolve_external_api_readiness_for_profile(MagicMock(), deployment_profile=_profile())

        self.assertTrue(result["ok"])
        required = result["items"][0]
        self.assertEqual(required["status"], "ready")
        self.assertEqual(required["exposure_status"], "active")
        self.assertEqual(required["tenant_exposure_count"], 1)
        self.assertIn("per-tenant exposures", required["warnings"][0])
        optional = result["items"][1]
        self.assertEqual(optional["status"], "skipped")
        self.assertEqual(optional["requiredness"], "optional")

    @patch("app.services.external_skill_exposure_readiness_service._resolve_external_exposure_readiness_from_row")
    @patch("app.services.external_skill_exposure_readiness_service._token_scope_summary_by_external_id")
    @patch("app.services.external_skill_exposure_readiness_service._load_skill_version_interfaces")
    @patch("app.services.external_skill_exposure_readiness_service._load_latest_published_skill_rows")
    @patch("app.services.external_skill_exposure_readiness_service._load_exposures_by_external_ids")
    def test_clinical_profile_readiness_accepts_active_tenant_exposure(
        self,
        mock_exposures,
        mock_latest,
        mock_exact,
        mock_tokens,
        mock_resolve,
    ):
        from app.services.external_skill_exposure_readiness_service import resolve_external_api_readiness_for_profile

        row = _skill_row("chart_qc_0519", "skill-0519", "version-0519")
        mock_exposures.return_value = [
            {
                "exposure_id": "tenant-exp",
                "tenant_id": "hospital-a",
                "external_skill_id": "chart_qc_0519.v1",
                "skill_id": "skill-0519",
                "skill_version_id": "version-0519",
                "adapter_kind": "case_review_pdf",
                "status": "active",
            },
        ]
        mock_latest.return_value = [row]
        mock_exact.return_value = [row]
        mock_tokens.return_value = {
            "chart_qc_0519.v1": {
                "visible": True,
                "active_key_count": 1,
                "matching_scope_key_count": 1,
                "tenant_count": 1,
                "key_prefixes": ["ext_abc"],
            },
            "insurance_appeal.v2": {
                "visible": False,
                "active_key_count": 1,
                "matching_scope_key_count": 0,
                "tenant_count": 0,
                "key_prefixes": [],
            },
        }
        mock_resolve.return_value = {
            "status": "ready",
            "skill_id": "skill-0519",
            "skill_version_id": "version-0519",
            "skill_name": "chart_qc_0519",
            "published": True,
            "published_version_id": "version-0519",
            "runtime_adapter": "deep_agent",
            "runtime_status": "ready",
            "bundle_status": "ready",
            "contract_status": "materialized",
            "contract_source": "explicit",
            "interface": {"adapter_kind": "case_review_pdf", "implemented": True},
            "contract": {},
            "blockers": [],
        }

        result = resolve_external_api_readiness_for_profile(MagicMock(), deployment_profile=_profile())

        self.assertTrue(result["ok"])
        required = result["items"][0]
        self.assertEqual(required["status"], "ready")
        self.assertEqual(required["exposure_status"], "active")
        self.assertEqual(required["selected_exposure_scope"], "tenant")
        self.assertEqual(required["tenant_exposure_count"], 1)
        self.assertEqual(required["active_tenant_exposure_count"], 1)
        self.assertEqual(required["blockers"], [])

    @patch("app.services.external_skill_exposure_readiness_service._resolve_external_exposure_readiness_from_row")
    @patch("app.services.external_skill_exposure_readiness_service._token_scope_summary_by_external_id")
    @patch("app.services.external_skill_exposure_readiness_service._load_skill_version_interfaces")
    @patch("app.services.external_skill_exposure_readiness_service._load_latest_published_skill_rows")
    @patch("app.services.external_skill_exposure_readiness_service._load_exposures_by_external_ids")
    def test_clinical_profile_readiness_blocks_inactive_tenant_exposure(
        self,
        mock_exposures,
        mock_latest,
        mock_exact,
        mock_tokens,
        mock_resolve,
    ):
        from app.services.external_skill_exposure_readiness_service import resolve_external_api_readiness_for_profile

        row = _skill_row("chart_qc_0519", "skill-0519", "version-0519")
        mock_exposures.return_value = [
            {
                "exposure_id": "tenant-exp",
                "tenant_id": "hospital-a",
                "external_skill_id": "chart_qc_0519.v1",
                "skill_id": "skill-0519",
                "skill_version_id": "version-0519",
                "adapter_kind": "case_review_pdf",
                "status": "suspended",
            },
        ]
        mock_latest.return_value = [row]
        mock_exact.return_value = [row]
        mock_tokens.return_value = {}
        mock_resolve.return_value = {
            "status": "ready",
            "published": True,
            "published_version_id": "version-0519",
            "runtime_adapter": "deep_agent",
            "runtime_status": "ready",
            "bundle_status": "ready",
            "contract_status": "materialized",
            "contract_source": "explicit",
            "interface": {"adapter_kind": "case_review_pdf", "implemented": True},
            "contract": {},
            "blockers": [],
        }

        result = resolve_external_api_readiness_for_profile(MagicMock(), deployment_profile=_profile())

        self.assertFalse(result["ok"])
        required = result["items"][0]
        self.assertEqual(required["status"], "blocker")
        self.assertIn("tenant exposure inactive", required["blockers"])
        self.assertTrue(any("tenant-scoped exposure" in action for action in required["next_actions"]))

    @patch("app.services.external_skill_exposure_readiness_service._token_scope_summary_by_external_id")
    @patch("app.services.external_skill_exposure_readiness_service._load_skill_version_interfaces")
    @patch("app.services.external_skill_exposure_readiness_service._load_latest_published_skill_rows")
    @patch("app.services.external_skill_exposure_readiness_service._load_exposures_by_external_ids")
    def test_required_missing_published_version_blocks(self, mock_exposures, mock_latest, mock_exact, mock_tokens):
        from app.services.external_skill_exposure_readiness_service import resolve_external_api_readiness_for_profile

        mock_exposures.return_value = []
        mock_latest.return_value = []
        mock_exact.return_value = []
        mock_tokens.return_value = {}

        result = resolve_external_api_readiness_for_profile(MagicMock(), deployment_profile=_profile())

        self.assertFalse(result["ok"])
        self.assertTrue(any("chart_qc_0519.v1" in item for item in result["blockers"]))
        self.assertEqual(result["items"][0]["status"], "blocker")
        self.assertEqual(result["items"][1]["status"], "skipped")

    @patch("app.services.external_skill_exposure_readiness_service.fetch_all")
    def test_token_scope_summary_counts_matching_active_keys_without_values(self, mock_fetch_all):
        from app.services.external_skill_exposure_readiness_service import _token_scope_summary_by_external_id

        mock_fetch_all.return_value = [
            {"tenant_id": "t1", "key_prefix": "ext_abc", "scopes_json": '["external:*"]'},
            {"tenant_id": "t2", "key_prefix": "ext_def", "scopes_json": '["external:insurance_appeal.v2"]'},
        ]

        result = _token_scope_summary_by_external_id(MagicMock(), ["chart_qc_0519.v1", "insurance_appeal.v2"])

        self.assertEqual(result["chart_qc_0519.v1"]["matching_scope_key_count"], 1)
        self.assertEqual(result["insurance_appeal.v2"]["matching_scope_key_count"], 2)
        self.assertEqual(result["insurance_appeal.v2"]["key_prefixes"], ["ext_abc", "ext_def"])


class ExternalApiSmokeScriptTests(unittest.TestCase):
    @staticmethod
    def _load_script():
        path = Path(__file__).resolve().parents[3] / "scripts" / "external_api_smoke.py"
        spec = importlib.util.spec_from_file_location("external_api_smoke", path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        return module

    def test_replay_response_is_invalid_not_pass(self):
        module = self._load_script()
        args = SimpleNamespace(
            token="token-value",
            token_file="",
            external_skill_id="insurance_appeal.v2",
            profile="hospital-core-qc",
            client_reference_id="external-smoke:hospital-core-qc:insurance_appeal.v2:fixed",
            idempotency_key="external-smoke:hospital-core-qc:insurance_appeal.v2:fixed",
            input_json="",
            file="",
            dry_run=False,
            base_url="http://127.0.0.1",
            request_timeout=1,
            timeout=1,
            poll_interval=0.01,
            environment="test",
        )

        with patch.object(
            module,
            "_http_json",
            return_value=(200, {"external_run_id": "run-1", "idempotent_replay": True}, {}),
        ):
            report = module.run_smoke(args)

        self.assertFalse(report["ok"])
        self.assertEqual(report["terminal_status"], "invalid_replay")
        self.assertTrue(any("idempotent_replay" in item for item in report["blockers"]))

    def test_timeout_attempts_best_effort_cancel(self):
        module = self._load_script()
        args = SimpleNamespace(
            token="token-value",
            token_file="",
            external_skill_id="insurance_appeal.v2",
            profile="hospital-core-qc",
            client_reference_id="external-smoke:hospital-core-qc:insurance_appeal.v2:case",
            idempotency_key="external-smoke:hospital-core-qc:insurance_appeal.v2:case",
            input_json="",
            file="",
            dry_run=False,
            base_url="http://127.0.0.1/api/v1",
            request_timeout=1,
            timeout=0,
            poll_interval=0.01,
            environment="test",
        )

        calls: list[tuple[str, str]] = []

        def fake_http(method, url, **_kwargs):
            calls.append((method, url))
            if method == "POST" and url.endswith("/external/skill-runs"):
                return 200, {"external_run_id": "11111111-1111-4111-8111-111111111111", "idempotent_replay": False}, {}
            if method == "POST" and url.endswith("/cancel"):
                return 200, {"status": "cancelled"}, {}
            raise AssertionError(f"unexpected call: {method} {url}")

        with patch.object(module, "_http_json", side_effect=fake_http):
            report = module.run_smoke(args)

        self.assertFalse(report["ok"])
        self.assertEqual(report["terminal_status"], "timeout")
        self.assertTrue(report["cancel_attempted"])
        self.assertEqual(report["cancel_status_code"], 200)
        self.assertTrue(any(url.endswith("/cancel") for _method, url in calls))

    def test_connection_failure_becomes_json_blocker(self):
        module = self._load_script()
        args = SimpleNamespace(
            token="token-value",
            token_file="",
            external_skill_id="insurance_appeal.v2",
            profile="hospital-core-qc",
            client_reference_id="external-smoke:hospital-core-qc:insurance_appeal.v2:case",
            idempotency_key="external-smoke:hospital-core-qc:insurance_appeal.v2:case",
            input_json="",
            file="",
            dry_run=False,
            base_url="http://127.0.0.1/api/v1",
            request_timeout=1,
            timeout=1,
            poll_interval=0.01,
            environment="test",
        )

        with patch.object(
            module.request,
            "urlopen",
            side_effect=error.URLError("connection refused"),
        ):
            report = module.run_smoke(args)

        self.assertFalse(report["ok"])
        self.assertEqual(report["submit_status_code"], 0)
        self.assertTrue(any("submit failed" in item for item in report["blockers"]))


class OfflineReportReaderRedactionTests(unittest.TestCase):
    def test_key_prefixes_are_redacted_in_report_payloads(self):
        from app.services.offline_report_reader import REDACTED, redact

        payload = {"token_visibility": {"key_prefixes": ["esk_secretprefix"]}}

        self.assertEqual(redact(payload)["token_visibility"]["key_prefixes"], [REDACTED])


if __name__ == "__main__":
    unittest.main()
