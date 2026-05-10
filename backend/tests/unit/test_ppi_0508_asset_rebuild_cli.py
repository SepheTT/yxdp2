from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch


def _load_script_module():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "audit_rebuild_ppi_0508_asset.py"
    spec = importlib.util.spec_from_file_location("audit_rebuild_ppi_0508_asset_script", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to load audit_rebuild_ppi_0508_asset.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Ppi0508AssetRebuildCliTests(unittest.TestCase):
    def test_audit_mode_writes_output_path(self):
        module = _load_script_module()
        conn = MagicMock()
        mock_get_conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        payload_candidates = [{"skill_id": "legacy-ppi-0508", "classification": "rebuild_required"}]

        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "reports" / "audit.json"
            stdout = io.StringIO()
            with (
                patch.object(sys, "argv", ["audit_rebuild_ppi_0508_asset.py", "--output-path", str(output_path)]),
                patch.object(module, "get_conn", mock_get_conn),
                patch.object(module, "find_ppi_0508_candidates", return_value=payload_candidates) as mock_find_candidates,
                redirect_stdout(stdout),
            ):
                exit_code = module.main()

            written = json.loads(output_path.read_text(encoding="utf-8"))
            printed = json.loads(stdout.getvalue())

        self.assertEqual(exit_code, 0)
        self.assertEqual(written, printed)
        self.assertEqual(written["mode"], "audit")
        self.assertEqual(written["candidates"], payload_candidates)
        mock_find_candidates.assert_called_once_with(conn)

    def test_old_skill_dry_run_writes_output_path(self):
        module = _load_script_module()
        conn = MagicMock()
        mock_get_conn = MagicMock()
        mock_get_conn.return_value.__enter__.return_value = conn
        dry_run_payload = {
            "mode": "dry_run",
            "old_skill": {"skill_id": "legacy-ppi-0508"},
            "replacement_skill": {"skill_id": "canonical-skill"},
        }

        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "dry-run.json"
            stdout = io.StringIO()
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "audit_rebuild_ppi_0508_asset.py",
                        "--old-skill-id",
                        "legacy-ppi-0508",
                        "--output-path",
                        str(output_path),
                    ],
                ),
                patch.object(module, "get_conn", mock_get_conn),
                patch.object(module, "execute_ppi_0508_replacement", return_value=dry_run_payload) as mock_execute,
                redirect_stdout(stdout),
            ):
                exit_code = module.main()

            written = json.loads(output_path.read_text(encoding="utf-8"))
            printed = json.loads(stdout.getvalue())

        self.assertEqual(exit_code, 0)
        self.assertEqual(written, printed)
        self.assertEqual(written["mode"], "dry_run")
        mock_execute.assert_called_once_with(
            conn,
            old_skill_id="legacy-ppi-0508",
            replacement_skill_id=None,
            actor_user_id="system",
            execute=False,
            confirm_replacement=False,
        )


if __name__ == "__main__":
    unittest.main()
