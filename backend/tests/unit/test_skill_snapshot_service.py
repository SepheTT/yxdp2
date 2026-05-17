"""Phase B tests: skill_snapshot_service."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.skill_snapshot_service import (
    create_version_snapshot,
    diff_reasoning_schemas,
    get_version_snapshot,
    get_version_snapshot_detail,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_version_row(**overrides):
    """Minimal skill_versions row for testing."""
    base = {
        "skill_version_id": "v-001",
        "skill_id": "s-001",
        "version_label": "v1.0.0",
        "runtime_adapter": "clinical_case",
        "pack_format": "native_json",
        "reasoning_schema_json": json.dumps({"reasoning_units": [{"unit_id": "u1"}]}),
        "section_schema_json": json.dumps({"sections": []}),
        "facts_contract_json": None,
        "report_template_json": None,
        "authoring_meta_json": None,
        "input_schema_json": None,
        "output_schema_json": None,
        "skill_config_json": None,
        "clinical_intent": "test intent",
        "logic_notes": None,
        "runtime_bundle_json": json.dumps({"bundle": True}),
        "compiled_dsl_json": None,
        "authoring_bundle_json": None,
        "launch_contract_json": None,
        "bundle_root_path": None,
    }
    base.update(overrides)
    return base


def _fake_skill_row(**overrides):
    base = {
        "skill_name": "Test Skill",
        "applicable_review_type": "medication",
        "execution_profile": "standard",
        "domain_engine": "clinical",
        "skill_kind": "chart",
    }
    base.update(overrides)
    return base


def _mock_fetch_one(conn, sql, params=None):
    """Dispatch fake rows based on SQL."""
    if "FROM skills" in sql:
        return _fake_skill_row()
    if "FROM skill_versions" in sql:
        return _fake_version_row()
    return None


# ---------------------------------------------------------------------------
# Test: create_version_snapshot
# ---------------------------------------------------------------------------

class TestCreateVersionSnapshot(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.settings_patcher = patch("app.services.skill_snapshot_service.get_settings")
        mock_settings = self.settings_patcher.start()
        mock_settings.return_value.storage_root = self.tmpdir

    def tearDown(self):
        self.settings_patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    @patch("app.services.skill_snapshot_service.execute")
    @patch("app.services.skill_snapshot_service.fetch_one", side_effect=_mock_fetch_one)
    def test_creates_snapshot_with_manifest(self, _fetch, _exec):
        manifest = create_version_snapshot(MagicMock(), "s-001", "v-001")
        self.assertEqual(manifest["snapshot_version"], "1.0")
        self.assertEqual(manifest["skill_id"], "s-001")
        self.assertTrue(manifest["content_digest"].startswith("sha256:"))
        self.assertGreater(len(manifest["source_files"]), 0)
        # Files actually written to disk
        snap_dir = self.tmpdir / "skill-snapshots" / "s-001" / "v-001"
        self.assertTrue((snap_dir / "manifest.json").exists())
        self.assertTrue((snap_dir / "source" / "reasoning_schema.json").exists())

    @patch("app.services.skill_snapshot_service.execute")
    @patch("app.services.skill_snapshot_service.fetch_one", side_effect=_mock_fetch_one)
    def test_immutability_returns_existing_and_resyncs_db(self, _fetch, _exec):
        conn = MagicMock()
        m1 = create_version_snapshot(conn, "s-001", "v-001")
        # Second call should return existing manifest, not recreate
        m2 = create_version_snapshot(conn, "s-001", "v-001")
        self.assertEqual(m1["content_digest"], m2["content_digest"])
        # execute should be called twice: initial write + re-sync on cache hit
        self.assertEqual(_exec.call_count, 2)

    @patch("app.services.skill_snapshot_service.execute")
    @patch("app.services.skill_snapshot_service.fetch_one", side_effect=_mock_fetch_one)
    def test_incomplete_snapshot_is_recreated(self, _fetch, _exec):
        conn = MagicMock()
        # Create snapshot dir without manifest (simulating incomplete write)
        snap_dir = self.tmpdir / "skill-snapshots" / "s-001" / "v-001"
        snap_dir.mkdir(parents=True)
        (snap_dir / "stale_file.txt").write_text("leftover")
        # Should clean up and create fresh
        manifest = create_version_snapshot(conn, "s-001", "v-001")
        self.assertTrue(manifest["content_digest"].startswith("sha256:"))
        self.assertFalse((snap_dir / "stale_file.txt").exists())

    @patch("app.services.skill_snapshot_service.execute")
    def test_snapshot_copies_bundle_files(self, _exec):
        bundle_root = self.tmpdir / "bundle-src"
        (bundle_root / "scripts").mkdir(parents=True)
        (bundle_root / "scripts" / "scan_inputs.py").write_text("print('ok')\n", encoding="utf-8")
        (bundle_root / "references").mkdir()
        (bundle_root / "references" / "guide.md").write_text("# guide\n", encoding="utf-8")

        def fake_fetch_one(conn, sql, params=None):
            if "FROM skills" in sql:
                return _fake_skill_row()
            if "FROM skill_versions" in sql:
                return _fake_version_row(bundle_root_path=str(bundle_root))
            return None

        with patch("app.services.skill_snapshot_service.fetch_one", side_effect=fake_fetch_one):
            manifest = create_version_snapshot(MagicMock(), "s-001", "v-001")

        self.assertEqual(
            sorted(entry["path"] for entry in manifest["bundle_files"]),
            ["references/guide.md", "scripts/scan_inputs.py"],
        )
        snap_dir = self.tmpdir / "skill-snapshots" / "s-001" / "v-001"
        self.assertTrue((snap_dir / "bundle" / "scripts" / "scan_inputs.py").exists())
        detail = get_version_snapshot_detail("s-001", "v-001", include_content=True)
        self.assertIn("scripts/scan_inputs.py", detail["bundle"])


# ---------------------------------------------------------------------------
# Test: get_version_snapshot_detail (permission trimming)
# ---------------------------------------------------------------------------

class TestSnapshotDetail(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.settings_patcher = patch("app.services.skill_snapshot_service.get_settings")
        mock_settings = self.settings_patcher.start()
        mock_settings.return_value.storage_root = self.tmpdir

    def tearDown(self):
        self.settings_patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _create_test_snapshot(self):
        with patch("app.services.skill_snapshot_service.execute"), \
             patch("app.services.skill_snapshot_service.fetch_one", side_effect=_mock_fetch_one):
            return create_version_snapshot(MagicMock(), "s-001", "v-001")

    def test_full_access_includes_content(self):
        self._create_test_snapshot()
        detail = get_version_snapshot_detail("s-001", "v-001", include_content=True)
        self.assertEqual(detail["access_level"], "full")
        self.assertIsNotNone(detail["source"])
        self.assertIn("reasoning_schema.json", detail["source"])

    def test_summary_only_excludes_content(self):
        self._create_test_snapshot()
        detail = get_version_snapshot_detail("s-001", "v-001", include_content=False)
        self.assertEqual(detail["access_level"], "summary_only")
        self.assertIsNone(detail["source"])
        self.assertIsNone(detail["compiled"])

    def test_nonexistent_snapshot_returns_none(self):
        detail = get_version_snapshot_detail("s-999", "v-999", include_content=True)
        self.assertIsNone(detail)


class TestDiffReasoningSchemas(unittest.TestCase):
    def test_no_changes(self):
        schema = {"reasoning_units": [
            {"unit_id": "u1", "unit_name": "Unit 1", "unit_type": "review",
             "task_template": "check this", "policy_notes": "be strict",
             "checkpoints": [{"id": "CP-01", "check": "test"}],
             "section_selectors": [], "fact_selectors": []},
        ]}
        result = diff_reasoning_schemas(schema, schema)
        self.assertEqual(result["units_added"], [])
        self.assertEqual(result["units_removed"], [])
        self.assertEqual(result["units_changed"], [])

    def test_unit_added(self):
        a = {"reasoning_units": [{"unit_id": "u1", "unit_name": "U1"}]}
        b = {"reasoning_units": [{"unit_id": "u1", "unit_name": "U1"}, {"unit_id": "u2", "unit_name": "U2"}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(result["units_added"], ["u2"])
        self.assertEqual(result["units_removed"], [])

    def test_unit_removed(self):
        a = {"reasoning_units": [{"unit_id": "u1"}, {"unit_id": "u2"}]}
        b = {"reasoning_units": [{"unit_id": "u1"}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(result["units_removed"], ["u2"])
        self.assertEqual(result["units_added"], [])

    def test_checkpoint_changed(self):
        a = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "CP-01", "check": "old text"}]}]}
        b = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "CP-01", "check": "new text"}]}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(len(result["units_changed"]), 1)
        self.assertIn("checkpoint CP-01 changed", result["units_changed"][0]["changes"])

    def test_checkpoint_added(self):
        a = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "CP-01"}]}]}
        b = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "CP-01"}, {"id": "CP-02"}]}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(len(result["units_changed"]), 1)
        self.assertIn("checkpoint CP-02 added", result["units_changed"][0]["changes"])

    def test_selector_changed(self):
        a = {"reasoning_units": [{"unit_id": "u1", "section_selectors": [{"by": "role", "values": ["orders"]}]}]}
        b = {"reasoning_units": [{"unit_id": "u1", "section_selectors": [{"by": "role", "values": ["orders", "notes"]}]}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(len(result["units_changed"]), 1)
        self.assertIn("section_selectors changed", result["units_changed"][0]["changes"])

    def test_task_template_changed(self):
        a = {"reasoning_units": [{"unit_id": "u1", "task_template": "old", "policy_notes": "same"}]}
        b = {"reasoning_units": [{"unit_id": "u1", "task_template": "new", "policy_notes": "same"}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(len(result["units_changed"]), 1)
        self.assertIn("task_template changed", result["units_changed"][0]["changes"])
        self.assertNotIn("policy_notes changed", result["units_changed"][0]["changes"])

    def test_empty_schemas(self):
        result = diff_reasoning_schemas({}, {})
        self.assertEqual(result["units_added"], [])
        self.assertEqual(result["units_removed"], [])
        self.assertEqual(result["units_changed"], [])


if __name__ == "__main__":
    unittest.main()
