from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


def _load_script_module():
    script_path = Path(__file__).resolve().parents[3] / "scripts" / "scan_storage_integrity.py"
    spec = importlib.util.spec_from_file_location("scan_storage_integrity_script", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to load scan_storage_integrity.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestScanStorageIntegrityScript(unittest.TestCase):
    def test_phase_requires_pre_cutover_mode(self):
        module = _load_script_module()

        with patch.object(sys, "argv", ["scan_storage_integrity.py", "--mode", "manual", "--phase", "baseline"]):
            exit_code = module.main()

        self.assertEqual(exit_code, 2)

    def test_allowed_residual_requires_pre_cutover_mode(self):
        module = _load_script_module()

        with patch.object(
            sys,
            "argv",
            ["scan_storage_integrity.py", "--mode", "manual", "--allowed-residual-missing", "1"],
        ):
            exit_code = module.main()

        self.assertEqual(exit_code, 2)

    def test_pre_cutover_mode_requires_phase(self):
        module = _load_script_module()

        with patch.object(sys, "argv", ["scan_storage_integrity.py", "--mode", "pre_cutover"]):
            exit_code = module.main()

        self.assertEqual(exit_code, 2)

    def test_recent_grace_minutes_must_be_non_negative_and_bounded(self):
        module = _load_script_module()

        with patch.object(sys, "argv", ["scan_storage_integrity.py", "--recent-grace-minutes", "-1"]):
            exit_code = module.main()
        self.assertEqual(exit_code, 2)

        with patch.object(sys, "argv", ["scan_storage_integrity.py", "--recent-grace-minutes", "10081"]):
            exit_code = module.main()
        self.assertEqual(exit_code, 2)

    def test_notes_json_rejects_unsupported_keys(self):
        module = _load_script_module()

        with patch.object(
            sys,
            "argv",
            ["scan_storage_integrity.py", "--notes-json", '{"operator":"codex"}'],
        ):
            exit_code = module.main()

        self.assertEqual(exit_code, 2)

    @patch("app.services.storage_integrity_service.scan_storage_integrity")
    @patch("app.core.database.get_conn")
    def test_pre_cutover_invocation_passes_notes(self, mock_get_conn, mock_scan_storage_integrity):
        module = _load_script_module()
        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        mock_scan_storage_integrity.return_value = {
            "scan_mode": "pre_cutover",
            "missing_count": 0,
            "notes": {"phase": "baseline", "allowed_residual_missing": 0},
        }

        with patch.object(
            sys,
            "argv",
            [
                "scan_storage_integrity.py",
                "--mode",
                "pre_cutover",
                "--phase",
                "baseline",
                "--allowed-residual-missing",
                "3",
            ],
        ):
            exit_code = module.main()

        self.assertEqual(exit_code, 0)
        mock_scan_storage_integrity.assert_called_once_with(
            conn,
            scan_mode="pre_cutover",
            notes={"phase": "baseline", "allowed_residual_missing": 3},
            recent_grace_minutes=5,
        )

    @patch("app.services.storage_integrity_service.scan_storage_integrity")
    @patch("app.core.database.get_conn")
    def test_notes_json_accepts_ui_source_and_merges_with_phase(self, mock_get_conn, mock_scan_storage_integrity):
        module = _load_script_module()
        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        mock_scan_storage_integrity.return_value = {
            "scan_mode": "pre_cutover",
            "missing_count": 0,
            "notes": {"phase": "baseline", "ui_source": "cli"},
        }

        with patch.object(
            sys,
            "argv",
            [
                "scan_storage_integrity.py",
                "--mode",
                "pre_cutover",
                "--phase",
                "baseline",
                "--notes-json",
                '{"ui_source":"cli"}',
            ],
        ):
            exit_code = module.main()

        self.assertEqual(exit_code, 0)
        mock_scan_storage_integrity.assert_called_once_with(
            conn,
            scan_mode="pre_cutover",
            notes={"phase": "baseline", "ui_source": "cli"},
            recent_grace_minutes=5,
        )

    @patch("app.services.storage_integrity_service.scan_storage_integrity")
    @patch("app.core.database.get_conn")
    def test_cutover_invocation_returns_nonzero_when_gate_fails(self, mock_get_conn, mock_scan_storage_integrity):
        module = _load_script_module()
        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        mock_scan_storage_integrity.return_value = {
            "scan_mode": "pre_cutover",
            "missing_count": 5,
            "notes": {"phase": "cutover"},
            "gate": {"passes": False},
        }

        with patch.object(
            sys,
            "argv",
            ["scan_storage_integrity.py", "--mode", "pre_cutover", "--phase", "cutover"],
        ):
            exit_code = module.main()

        self.assertEqual(exit_code, 3)

    @patch("app.services.storage_integrity_service.scan_storage_integrity")
    @patch("app.core.database.get_conn")
    def test_returns_distinct_exit_code_when_storage_maintenance_lock_is_busy(self, mock_get_conn, mock_scan_storage_integrity):
        from app.core.advisory_locks import StorageMaintenanceLocked

        module = _load_script_module()
        conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        mock_scan_storage_integrity.side_effect = StorageMaintenanceLocked("storage maintenance already running")

        with patch.object(sys, "argv", ["scan_storage_integrity.py", "--mode", "manual"]):
            exit_code = module.main()

        self.assertEqual(exit_code, 4)


if __name__ == "__main__":
    unittest.main()
