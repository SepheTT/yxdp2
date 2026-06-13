"""Tests for the read-only offline delivery status endpoint (Phase 1 PR6)."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser

_ADMIN_USER = CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test")
_MEMBER_USER = CurrentUser(user_id="member-1", role="member", display_name="Member", auth_method="test")


def _make_client(*, user: CurrentUser | None = _ADMIN_USER) -> TestClient:
    from fastapi import FastAPI
    from app.api.v1.offline_delivery_status import router

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: MagicMock()
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app, raise_server_exceptions=False)


def _report(schema: str, **overrides) -> dict:
    base = {
        "schema_version": schema,
        "created_at": "2026-06-10T10:00:00+08:00",
        "environment": "hospital-offline",
        "deploy_dir": "/opt/yxdp2",
        "delivery_dir": "/opt/delivery",
        "ok": True,
        "stages_completed": ["precheck"],
        "failed_stage": "",
        "warnings": [],
        "blockers": [],
        "next_actions": [],
    }
    base.update(overrides)
    return base


class OfflineDeliveryStatusTestBase(unittest.TestCase):
    """Tmp storage root + reports dir fixture (STORAGE_ROOT monkeypatched)."""

    def setUp(self):
        from app.core.config import get_settings

        self.storage_root = Path(tempfile.mkdtemp(prefix="odstat-"))
        self.reports_dir = self.storage_root / "offline-reports"
        self.reports_dir.mkdir()
        self._env_patch = patch.dict(
            os.environ,
            {"STORAGE_ROOT": str(self.storage_root), "AUTH_DEBUG_MODE": "false"},
            clear=False,
        )
        self._env_patch.start()
        get_settings.cache_clear()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        from app.core.config import get_settings

        self._env_patch.stop()
        get_settings.cache_clear()
        shutil.rmtree(self.storage_root, ignore_errors=True)

    def write_report(self, name: str, payload: dict) -> Path:
        path = self.reports_dir / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def get_status(self) -> dict:
        client = _make_client()
        resp = client.get("/platform/offline-delivery/status")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        return body["data"]


class TestNormalAggregation(OfflineDeliveryStatusTestBase):
    def test_aggregates_latest_reports_with_counts_and_last_verified_at(self):
        self.write_report(
            "DEPLOYMENT_MANIFEST.json",
            {
                "schema_version": "hospital-offline-delivery/v1",
                "created_at": "2026-06-09T12:00:00Z",
                "delivery_source_commit": "abc1234",
                "expected_external_skill_ids": ["chart_qc_0519.v1"],
            },
        )
        # Two install reports: latest filename timestamp must win.
        self.write_report(
            "offline-install-report-20260609-100000.json",
            _report("offline-install-report/v1", ok=False, blockers=["disk full"]),
        )
        self.write_report(
            "offline-install-report-20260610-100000.json",
            _report("offline-install-report/v1", warnings=["w-install"]),
        )
        self.write_report(
            "offline-import-report-20260610-101500.json",
            _report("offline-import-report/v1", warnings=["w-import-1", "w-import-2"]),
        )
        self.write_report(
            "offline-verify-report-20260610-103000.json",
            _report(
                "offline-verify-report/v1",
                created_at="2026-06-10T10:30:00+08:00",
                ok=True,
                blockers=[],
                warnings=["w-verify"],
                checks=[{"id": "api_health", "status": "pass", "detail": "", "next_action": ""}],
            ),
        )
        self.write_report(
            "offline-config-check-report-20260610-095000.json",
            _report("offline-config-check-report/v1", blockers=["LLM_API_BASE missing"]),
        )
        self.write_report(
            "offline-business-regression-report-20260610-104500.json",
            _report("business-regression-report/v1", created_at="2026-06-10T10:45:00+08:00"),
        )

        data = self.get_status()
        self.assertEqual(data["schema_version"], "offline-delivery-ui-status/v1")
        self.assertEqual(data["manifest"]["status"], "ok")
        self.assertEqual(
            data["manifest"]["report"]["delivery_source_commit"], "abc1234"
        )
        self.assertEqual(
            data["latest_reports"]["install"]["file"],
            "offline-install-report-20260610-100000.json",
        )
        self.assertTrue(data["latest_reports"]["install"]["ok"])
        self.assertIsNone(data["latest_reports"]["rollback"])
        self.assertEqual(
            data["latest_reports"]["verify"]["report"]["checks"][0]["id"], "api_health"
        )
        self.assertEqual(
            data["latest_reports"]["business_regression"]["file"],
            "offline-business-regression-report-20260610-104500.json",
        )
        summary = data["summary"]
        self.assertIs(summary["ok"], True)
        self.assertEqual(summary["last_verified_at"], "2026-06-10T10:30:00+08:00")
        self.assertIs(summary["business_regression_ok"], True)
        self.assertEqual(summary["last_business_regression_at"], "2026-06-10T10:45:00+08:00")
        self.assertFalse(summary["empty"])
        # blockers: config_check 1 (older install report's blocker dropped)
        self.assertEqual(summary["blocker_count"], 1)
        # warnings: install 1 + import 2 + verify 1
        self.assertEqual(summary["warning_count"], 4)
        self.assertEqual(data["blockers"], ["[config_check] LLM_API_BASE missing"])

    def test_missing_sync_report_does_not_degrade(self):
        self.write_report(
            "offline-verify-report-20260610-103000.json",
            _report("offline-verify-report/v1", ok=True),
        )
        data = self.get_status()
        self.assertFalse(data["sync_report_available"])
        self.assertIsNone(data["latest_reports"]["sync"])
        self.assertIs(data["summary"]["ok"], True)
        self.assertEqual(data["blockers"], [])
        self.assertFalse(any("sync" in w for w in data["warnings"]))

    def test_sync_report_picked_up_when_present(self):
        self.write_report(
            "middle-sync-report-20260608-090000.json",
            _report("middle-sync-report/v1", ok=True),
        )
        data = self.get_status()
        self.assertTrue(data["sync_report_available"])
        self.assertEqual(data["latest_reports"]["sync"]["status"], "ok")


class TestEmptyStates(OfflineDeliveryStatusTestBase):
    def test_empty_directory_returns_empty_state_http_200(self):
        data = self.get_status()
        self.assertIsNone(data["summary"]["ok"])
        self.assertTrue(data["summary"]["empty"])
        self.assertEqual(data["summary"]["blocker_count"], 0)
        self.assertIsNone(data["manifest"])
        self.assertTrue(data["next_actions"])
        self.assertIn("install", data["next_actions"][0])
        self.assertIn("verify", data["next_actions"][0])

    def test_missing_directory_returns_empty_state_http_200(self):
        shutil.rmtree(self.reports_dir)
        data = self.get_status()
        self.assertTrue(data["summary"]["empty"])
        self.assertIsNone(data["summary"]["ok"])
        self.assertTrue(data["next_actions"])


class TestFaultTolerance(OfflineDeliveryStatusTestBase):
    def test_corrupt_json_does_not_affect_other_reports(self):
        (self.reports_dir / "offline-verify-report-20260610-103000.json").write_text(
            '{"schema_version": "offline-verify-report/v1", "ok": tru', encoding="utf-8"
        )
        self.write_report(
            "offline-install-report-20260610-100000.json",
            _report("offline-install-report/v1", ok=True),
        )
        data = self.get_status()
        verify = data["latest_reports"]["verify"]
        self.assertEqual(verify["status"], "unreadable")
        self.assertIsNotNone(verify["reason"])
        self.assertIsNone(verify["report"])
        # install unaffected; summary.ok falls back to None (no readable verify)
        self.assertEqual(data["latest_reports"]["install"]["status"], "ok")
        self.assertIsNone(data["summary"]["ok"])
        self.assertFalse(data["summary"]["empty"])
        self.assertTrue(any("verify" in w for w in data["warnings"]))

    def test_oversize_report_is_not_read(self):
        path = self.reports_dir / "offline-install-report-20260610-100000.json"
        with path.open("wb") as fh:
            fh.write(b'{"schema_version": "offline-install-report/v1"}')
            fh.seek(5 * 1024 * 1024 + 10)
            fh.write(b" ")
        data = self.get_status()
        install = data["latest_reports"]["install"]
        self.assertEqual(install["status"], "oversize")
        self.assertIsNone(install["report"])
        self.assertIn("上限", install["reason"])

    def test_unknown_schema_is_marked_without_breaking_others(self):
        self.write_report(
            "offline-import-report-20260610-101500.json",
            _report("offline-import-report/v99"),
        )
        self.write_report(
            "offline-verify-report-20260610-103000.json",
            _report("offline-verify-report/v1", ok=False, blockers=["api down"]),
        )
        data = self.get_status()
        imp = data["latest_reports"]["import"]
        self.assertEqual(imp["status"], "unknown_schema")
        self.assertEqual(imp["schema_version"], "offline-import-report/v99")
        self.assertIsNone(imp["report"])
        self.assertIs(data["summary"]["ok"], False)
        self.assertEqual(data["summary"]["blocker_count"], 1)

    def test_same_timestamp_resolved_by_mtime_with_warning(self):
        older = self.write_report(
            "offline-install-report-20260610-100000.json",
            _report("offline-install-report/v1", ok=False, blockers=["old copy"]),
        )
        newer = self.write_report(
            "offline-install-report-20260610-100000-retry.json",
            _report("offline-install-report/v1", ok=True),
        )
        os.utime(older, (1000000000, 1000000000))
        os.utime(newer, (2000000000, 2000000000))
        data = self.get_status()
        install = data["latest_reports"]["install"]
        self.assertEqual(install["file"], "offline-install-report-20260610-100000-retry.json")
        self.assertTrue(install["ok"])
        self.assertTrue(any("同时间戳" in w for w in data["warnings"]))


class TestRedaction(OfflineDeliveryStatusTestBase):
    def test_secret_patterns_and_sensitive_keys_are_masked(self):
        self.write_report(
            "offline-verify-report-20260610-103000.json",
            _report(
                "offline-verify-report/v1",
                ok=True,
                warnings=["llm probe used Bearer abc.def.ghi for auth"],
                effective_config_summary={
                    "llm_api_key": "sk-abcdef1234567890",
                    "llm_api_base": "https://llm.internal:8443/v1",
                    "settings_encryption_key_configured": True,
                    "token_count": 3,
                    "note": "raw key sk-zzzzyyyyxxxx1234 leaked by mistake",
                },
            ),
        )
        data = self.get_status()
        text = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("sk-abcdef1234567890", text)
        self.assertNotIn("sk-zzzzyyyyxxxx1234", text)
        self.assertNotIn("Bearer abc.def.ghi", text)
        cfg = data["latest_reports"]["verify"]["report"]["effective_config_summary"]
        self.assertEqual(cfg["llm_api_key"], "***redacted***")
        self.assertIn("***redacted***", cfg["note"])
        # booleans and counters must survive untouched
        self.assertIs(cfg["settings_encryption_key_configured"], True)
        self.assertEqual(cfg["token_count"], 3)
        self.assertEqual(cfg["llm_api_base"], "https://llm.internal:8443/v1")

    def test_freetext_key_value_and_url_auth_secrets_are_masked(self):
        self.write_report(
            "offline-verify-report-20260610-104000.json",
            _report(
                "offline-verify-report/v1",
                ok=False,
                # Free-text leaks the writer should have caught but didn't.
                blockers=[
                    "db init failed: POSTGRES_PASSWORD=hunter2 rejected",
                    "LLM_API_KEY=raw-secret-value not accepted",
                ],
                warnings=[
                    "connect string postgresql://medai:s3cr3tpw@db:5432/medai timed out",
                    "set SETTINGS_ENCRYPTION_KEY: abc123base64== for boot",
                ],
            ),
        )
        data = self.get_status()
        text = json.dumps(data, ensure_ascii=False)
        # Secret values must be gone...
        self.assertNotIn("hunter2", text)
        self.assertNotIn("raw-secret-value", text)
        self.assertNotIn("s3cr3tpw", text)
        self.assertNotIn("abc123base64==", text)
        # ...while the key name / scheme stays for context.
        verify = data["latest_reports"]["verify"]["report"]
        self.assertTrue(any("POSTGRES_PASSWORD=***redacted***" in b for b in verify["blockers"]))
        self.assertTrue(any("postgresql://medai:***redacted***@db" in w for w in verify["warnings"]))

    def test_config_item_names_and_manual_entry_hints_stay_visible(self):
        # Regression: a field literally named "key" holds a config item NAME and
        # keys_requiring_manual_entry is a list of key NAMES - the whole point of
        # the status page is to show WHICH config/key needs attention. Only the
        # actual secret VALUE must be masked.
        self.write_report(
            "offline-config-check-report-20260610-105000.json",
            _report(
                "offline-config-check-report/v1",
                required=[
                    {"key": "DOMAIN_NAME", "set": False, "masked": False},
                    {"key": "LLM_API_KEY", "set": True, "masked": True},
                ],
                runtime_seed_modes={
                    # the REAL seed-modes hints from import_seed_checks.py: they must
                    # survive the second-layer redaction intact (no "<field>: value"
                    # shape that would mask the first word of the hint).
                    "keys_requiring_manual_entry": [
                        "Re-enter all LLM provider API keys after import (seed exported "
                        "in skeleton mode; providers shipped disabled without keys; DB "
                        "field llm_provider.api_key)",
                        "Re-issue tenant API keys after import (external keys omitted "
                        "from the seed in metadata_only mode; DB field external_api_keys)",
                    ],
                },
                effective_config_summary={"llm_api_key": "sk-rawsecretvalue123"},
            ),
        )
        data = self.get_status()
        cfg = data["latest_reports"]["config_check"]["report"]
        # config item names visible
        self.assertEqual(cfg["required"][0]["key"], "DOMAIN_NAME")
        self.assertEqual(cfg["required"][1]["key"], "LLM_API_KEY")
        # manual-entry hint sentences survive intact (not mangled by redaction)
        hints = cfg["runtime_seed_modes"]["keys_requiring_manual_entry"]
        self.assertTrue(all("***redacted***" not in h for h in hints), hints)
        self.assertTrue(any("llm_provider.api_key" in h for h in hints))
        self.assertTrue(any("external_api_keys" in h for h in hints))
        # but an actual secret VALUE is still masked
        self.assertEqual(cfg["effective_config_summary"]["llm_api_key"], "***redacted***")


class TestAuth(OfflineDeliveryStatusTestBase):
    def test_non_admin_returns_403(self):
        client = _make_client(user=_MEMBER_USER)
        resp = client.get("/platform/offline-delivery/status")
        self.assertEqual(resp.status_code, 403)

    def test_unauthenticated_returns_401(self):
        client = _make_client(user=None)
        resp = client.get("/platform/offline-delivery/status")
        self.assertEqual(resp.status_code, 401)


if __name__ == "__main__":
    unittest.main()
