from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestQcRunManifest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = Path(tempfile.mkdtemp(prefix="qc-run-manifest-"))

    def tearDown(self):
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_serialize_manifest_keeps_overlay_fields_only(self):
        from app.qc_runtime.run_manifest import serialize_run_manifest

        payload = serialize_run_manifest(
            {
                "qc_run_id": "run-1",
                "review_run_id": "review-1",
                "source_file_id": "sf-1",
                "run_type": "full",
                "schema_version": "v1",
                "parser_version": "p1",
                "rulebase_version": "r1",
                "prompt_version": "prompt-1",
                "model_name": "qwen3",
                "git_sha": "abc123",
                "branch": "main",
                "dirty_tree": False,
            }
        )

        self.assertEqual(payload["schema_version"], "v1")
        self.assertNotIn("status", payload)
        self.assertNotIn("started_at", payload)

    def test_write_run_manifest_creates_expected_file(self):
        from app.qc_runtime.run_manifest import write_run_manifest

        with patch("app.qc_runtime.run_manifest.get_settings") as mock_settings:
            mock_settings.return_value = type("S", (), {"storage_root": self._tmpdir})()
            path = write_run_manifest(
                {
                    "qc_run_id": "run-2",
                    "review_run_id": "review-2",
                    "run_type": "full",
                    "schema_version": "v1",
                }
            )

        self.assertTrue(path.exists())
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["qc_run_id"], "run-2")
        self.assertEqual(payload["schema_version"], "v1")

    def test_upsert_qc_run_overlay_binds_dirty_tree_as_bool(self):
        from app.qc_runtime import run_manifest

        with (
            patch.object(run_manifest, "fetch_one", side_effect=[None, {"qc_run_id": "run-3", "review_run_id": "run-3"}]),
            patch.object(run_manifest, "execute") as mock_execute,
            patch.object(run_manifest, "build_qc_run_defaults") as mock_defaults,
        ):
            mock_defaults.return_value = {
                "source_file_id": None,
                "run_type": "full",
                "schema_version": "v1",
                "parser_version": "",
                "rulebase_version": "",
                "prompt_version": "",
                "model_name": "mock",
                "git_sha": "",
                "branch": "",
                "dirty_tree": True,
            }
            run_manifest.upsert_qc_run_overlay(object(), review_run_id="run-3")

        params = mock_execute.call_args.args[2]
        self.assertIs(params[11], True)


if __name__ == "__main__":
    unittest.main()
