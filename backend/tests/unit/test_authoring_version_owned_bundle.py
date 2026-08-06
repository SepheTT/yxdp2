"""create_skill_version must support a version-owned bundle without touching the baseline.

`materialize_local_skill_package` always creates a *new* Skill, so authoring
revise cannot use it.  Instead it stages a fresh package directory and passes an
explicit `bundle_root_path`.  These tests pin both halves of that contract:
the new row points at the new directory, and callers that do not pass the
override keep the historical inherit-from-published behaviour.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services import skill_service


class _Recorder:
    """Captures the skill_versions INSERT so we can assert on stored columns."""

    def __init__(self, prev_version):
        self.prev_version = prev_version
        self.insert_params: tuple | None = None

    def fetch_one(self, _conn, sql, params=None):
        normalized = " ".join(str(sql).split())
        if "FROM skills WHERE skill_id" in normalized:
            return {
                "skill_id": "sk1",
                "execution_profile": "general_flexible",
                "skill_scope": "general",
                "capability_type": "general_prompt",
                "applicable_review_type": "general_task",
                "owner_user_id": "u1",
                "updated_by": "u1",
                "visibility_scope": "user",
            }
        if "execution_protocol, bundle_root_path, package_id FROM skill_versions" in normalized:
            return self.prev_version
        return None

    def execute(self, _conn, sql, params=None):
        normalized = " ".join(str(sql).split())
        if "INSERT INTO skill_versions(" in normalized:
            # Bind by column name so the assertions survive column reordering.
            columns = normalized.split("INSERT INTO skill_versions(", 1)[1].split(")", 1)[0]
            names = [item.strip() for item in columns.split(",") if item.strip()]
            names = [name for name in names if name != "created_at"]
            self.insert_params = dict(zip(names, params or ()))
        return None


def _create_version(prev_version, payload):
    recorder = _Recorder(prev_version)
    base_payload = {
        "version_label": "t",
        "input_schema": {"source": "prompt_editor", "fields": []},
        "output_schema": {},
        "skill_config": {},
        "rule_templates": [],
        "risk_mapping_rules": [],
    }
    with patch.object(skill_service, "fetch_one", recorder.fetch_one), \
         patch.object(skill_service, "execute", recorder.execute), \
         patch.object(skill_service, "fetch_all", lambda *a, **k: []):
        skill_service.create_skill_version(
            object(), "sk1", {**base_payload, **payload}, caller_is_admin=True
        )
    return recorder.insert_params


class TestVersionOwnedBundle(unittest.TestCase):
    def _columns(self, params):
        return params

    def test_explicit_bundle_root_is_stored_instead_of_the_baseline_directory(self):
        params = _create_version(
            {"execution_protocol": "tool_runtime_v1", "bundle_root_path": "/baseline/pkg_old", "package_id": "pkg_old"},
            {
                "runtime_mode": "deep_agent",
                "execution_protocol": "tool_runtime_v1",
                "package_id": "pkg_new",
                "bundle_root_path": "/staged/pkg_new",
            },
        )
        columns = self._columns(params)
        self.assertEqual(columns["bundle_root_path"], "/staged/pkg_new")
        self.assertEqual(columns["package_id"], "pkg_new")
        self.assertNotEqual(columns["bundle_root_path"], "/baseline/pkg_old")

    def test_tool_runtime_survives_when_baseline_was_never_published(self):
        # prev_version is None because the baseline version is unpublished; the
        # staged bundle must still count, otherwise the protocol silently
        # downgrades to code_block_v1 and the applied version stops matching the draft.
        params = _create_version(
            None,
            {
                "runtime_mode": "deep_agent",
                "execution_protocol": "tool_runtime_v1",
                "package_id": "pkg_new",
                "bundle_root_path": "/staged/pkg_new",
            },
        )
        columns = self._columns(params)
        self.assertEqual(columns["execution_protocol"], "tool_runtime_v1")
        self.assertEqual(columns["bundle_root_path"], "/staged/pkg_new")

    def test_without_override_inheritance_is_unchanged(self):
        params = _create_version(
            {"execution_protocol": "tool_runtime_v1", "bundle_root_path": "/baseline/pkg_old", "package_id": "pkg_old"},
            {"runtime_mode": "deep_agent", "execution_protocol": "tool_runtime_v1"},
        )
        columns = self._columns(params)
        self.assertEqual(columns["bundle_root_path"], "/baseline/pkg_old")
        self.assertEqual(columns["package_id"], "pkg_old")

    def test_tool_runtime_still_downgrades_when_no_bundle_exists_at_all(self):
        params = _create_version(None, {"runtime_mode": "deep_agent", "execution_protocol": "tool_runtime_v1"})
        self.assertEqual(self._columns(params)["execution_protocol"], "code_block_v1")

    def test_new_version_is_never_created_published(self):
        params = _create_version(None, {"runtime_mode": "default"})
        self.assertEqual(params["is_published"], 0)


if __name__ == "__main__":
    unittest.main()
