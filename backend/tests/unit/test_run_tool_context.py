from __future__ import annotations

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.run_tool_context import RunToolContext


class TestRunToolContext(unittest.TestCase):
    def test_identity_and_field_support_are_separate_from_values(self):
        ctx = RunToolContext(run_id="r1", user_id="u1", is_admin=False, department_id="card")

        self.assertEqual(ctx.user_id, "u1")
        self.assertTrue(ctx.supports_field("department_id"))
        self.assertTrue(ctx.has_context_value("department_id"))
        self.assertTrue(ctx.supports_field("case_id"))
        self.assertFalse(ctx.has_context_value("case_id"))
        self.assertTrue(ctx.supports_field("case_context_snapshot"))
        self.assertFalse(ctx.has_context_value("case_context_snapshot"))
        self.assertTrue(ctx.supports_field("model_override"))
        self.assertFalse(ctx.has_context_value("model_override"))
        self.assertFalse(ctx.supports_field("phi_boundary"))
        self.assertFalse(ctx.has_context_value("phi_boundary"))

    def test_from_run_normalizes_empty_user_to_system(self):
        ctx = RunToolContext.from_run(run_id="r1", user_id="", is_admin=True)

        self.assertEqual(ctx.user_id, "system")
        self.assertTrue(ctx.is_admin)

    def test_typed_role_is_authoritative_and_invalid_roles_fail_to_member(self):
        viewer = RunToolContext.from_run(
            run_id="r1",
            user_id="viewer-1",
            is_admin=True,
            role="viewer",
        )
        invalid = RunToolContext.from_run(run_id="r2", user_id="user-1", role="superuser")

        self.assertEqual(viewer.effective_role, "viewer")
        self.assertFalse(viewer.is_admin)
        self.assertEqual(invalid.effective_role, "member")

    def test_model_override_is_supported_when_present(self):
        ctx = RunToolContext.from_run(run_id="r1", user_id="u1", model_override="qwen3.6-27b")

        self.assertTrue(ctx.supports_field("model_override"))
        self.assertTrue(ctx.has_context_value("model_override"))
        self.assertEqual(ctx.model_override, "qwen3.6-27b")

    def test_case_context_snapshot_is_supported_when_present(self):
        snapshot = {"schema_version": "case_context_snapshot_v1", "source": "synthetic_eval"}
        ctx = RunToolContext.from_run(run_id="r1", user_id="u1", case_context_snapshot=snapshot)

        self.assertTrue(ctx.supports_field("case_context_snapshot"))
        self.assertTrue(ctx.has_context_value("case_context_snapshot"))
        self.assertEqual(ctx.case_context_snapshot, snapshot)

    def test_frozen(self):
        ctx = RunToolContext(run_id="r1", user_id="u1", is_admin=False)

        with self.assertRaises(Exception):
            ctx.user_id = "u2"


if __name__ == "__main__":
    unittest.main()
