from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import evidence_qa_rc1_isolated_trial as trial


class IsolatedTrialLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="yxdp2-trial-test.")
        self.root = Path(self.temporary.name) / "real-trial"
        self.route = {
            **trial.real.EXPECTED,
            "provider_name": "fixture-provider",
            "model_alias": "fixture-model",
            "qualification_health_id": "health-fixture",
            "qualification_gate_phase": "manual",
            "qualification_config_version": 27,
            "qualification_passed": True,
            "qualification_case_count": 7,
            "qualification_created_at": "2026-08-19T00:07:48+08:00",
            "credential_copied_only_to_disposable_db": True,
        }

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _prepare(self) -> dict:
        with (
            patch.object(trial.real, "_safe_source_dsn", return_value="local-test-dsn"),
            patch.object(trial.real, "_read_registry_bundle", return_value={"fixture": True}),
            patch.object(trial.real, "_sanitized_route", return_value=self.route),
            patch.object(trial.subprocess, "check_output", return_value="candidate-sha\n"),
        ):
            return trial.prepare_real(self.root)

    def _authorization(self, request_hash: str, *, expires_delta: timedelta) -> dict:
        return {
            "schema_version": "yxdp2-rc1-real-trial-authorization/v1",
            "authorization_id": "authorization-fixture",
            "authorization_request_hash": request_hash,
            "authorized_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": (datetime.now(timezone.utc) + expires_delta).isoformat(),
            "approved": True,
        }

    def test_prepare_real_freezes_route_data_and_fails_closed_without_authorization(self) -> None:
        request = self._prepare()
        self.assertEqual(0, request["external_model_requests_so_far"])
        self.assertEqual(self.route, request["route"])
        self.assertEqual(2, len(request["fixtures_sha256"]))
        self.assertEqual(8, request["planned_interaction"]["messages"])
        self.assertEqual(64, request["technical_limits"]["main_logical_calls"])
        with self.assertRaisesRegex(RuntimeError, "real_trial_authorization_file_required"):
            trial.start(self.root, mode=trial.REAL_MODE)

    def test_prepare_real_does_not_replace_scope_while_trial_is_running(self) -> None:
        self.root.mkdir(parents=True)
        (self.root / trial.STATE).write_text(
            json.dumps({"processes": {"backend": {"pid": 101}}}),
            encoding="utf-8",
        )
        with (
            patch.object(trial, "_alive", return_value=True),
            self.assertRaisesRegex(RuntimeError, "trial_already_running"),
        ):
            trial.prepare_real(self.root)

    def test_real_authorization_is_bound_to_request_hash_and_expiry(self) -> None:
        request = self._prepare()
        authorization_path = self.root / "authorization.json"

        wrong = self._authorization("sha256:" + "0" * 64, expires_delta=timedelta(hours=1))
        authorization_path.write_text(json.dumps(wrong), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "real_trial_authorization_scope_mismatch"):
            trial._validated_real_authorization(self.root, authorization_path)

        expired = self._authorization(
            request["authorization_request_hash"], expires_delta=timedelta(seconds=-1)
        )
        authorization_path.write_text(json.dumps(expired), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "real_trial_authorization_expired"):
            trial._validated_real_authorization(self.root, authorization_path)

        valid = self._authorization(
            request["authorization_request_hash"], expires_delta=timedelta(hours=1)
        )
        authorization_path.write_text(json.dumps(valid), encoding="utf-8")
        self.assertEqual(
            valid,
            trial._validated_real_authorization(self.root, authorization_path),
        )


if __name__ == "__main__":
    unittest.main()
