from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class BuildSkillVersionSnapshotTests(unittest.TestCase):
    def test_keeps_known_fields_drops_none(self) -> None:
        from app.services.general_task_service import build_skill_version_snapshot

        snap = build_skill_version_snapshot(
            {
                "skill_id": "sk-1",
                "skill_version_id": "sv-1",
                "version_label": "v0.0.1",
                "runtime_mode": "deep_agent",
                "runtime_adapter": "tool_runtime_v1",
                "execution_protocol": "tool_call",
                "clinical_intent": None,
                "agent_policy_json": "{\"max_steps\":60}",
                "tool_runtime_json": None,
                "published_at": "2026-04-26T00:00:00Z",
                "extra_unknown_field": "should be dropped",
            }
        )

        self.assertEqual(snap["skill_id"], "sk-1")
        self.assertEqual(snap["skill_version_id"], "sv-1")
        self.assertEqual(snap["version_label"], "v0.0.1")
        self.assertEqual(snap["runtime_mode"], "deep_agent")
        self.assertEqual(snap["execution_protocol"], "tool_call")
        self.assertEqual(snap["agent_policy_json"], "{\"max_steps\":60}")
        self.assertNotIn("clinical_intent", snap)
        self.assertNotIn("tool_runtime_json", snap)
        self.assertNotIn("extra_unknown_field", snap)


class BuildInputsSnapshotTests(unittest.TestCase):
    def test_normalizes_default_shapes(self) -> None:
        from app.services.general_task_service import build_inputs_snapshot

        snap = build_inputs_snapshot()
        self.assertEqual(snap, {"input_text": "", "input_files": [], "options": {}})

    def test_preserves_options_and_files(self) -> None:
        from app.services.general_task_service import build_inputs_snapshot

        snap = build_inputs_snapshot(
            input_text="patient summary",
            input_files=["file-1", "file-2"],
            options={"_source": "chat", "max_steps": 60},
        )
        self.assertEqual(snap["input_text"], "patient summary")
        self.assertEqual(snap["input_files"], ["file-1", "file-2"])
        self.assertEqual(snap["options"], {"_source": "chat", "max_steps": 60})

    def test_extras_merge_into_top_level(self) -> None:
        from app.services.general_task_service import build_inputs_snapshot

        snap = build_inputs_snapshot(
            input_text="x",
            extras={"_match_method": "exact"},
        )
        self.assertEqual(snap["_match_method"], "exact")
        self.assertEqual(snap["input_text"], "x")


class GetGeneralTaskExposesSnapshotFieldsTests(unittest.TestCase):
    """The detail API must surface skill_version_snapshot and inputs to clients."""

    def _row(self, **overrides):
        base = {
            "run_id": "run-1",
            "skill_id": "sk-1",
            "user_id": "user-1",
            "status": "success",
            "engine_profile": "general_flexible",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_call",
            "output": "ok",
            "error_text": None,
            "error_stage": None,
            "output_artifacts_json": None,
            "warnings_json": None,
            "agent_trace_json": None,
            "workflow_trace_json": None,
            "skill_version_snapshot_json": json.dumps(
                {"skill_version_id": "sv-1", "version_label": "v0.0.1"}
            ),
            "inputs_json": json.dumps(
                {"input_text": "hello", "input_files": [], "options": {"_source": "chat"}}
            ),
            "options_json": None,
            "output_object_json": None,
            "output_file_id": None,
            "output_file_name": None,
            "output_file_size_bytes": None,
            "output_file_sha256": None,
            "output_file_storage_key": None,
            "output_file_content_type": None,
            "output_file_storage_backend": None,
            "started_at": "2026-04-26T00:00:00Z",
            "ended_at": "2026-04-26T00:00:10Z",
            "duration_ms": 10000,
            "created_at": "2026-04-26T00:00:00Z",
        }
        base.update(overrides)
        return base

    def test_detail_returns_snapshot_and_inputs(self) -> None:
        from app.services import general_task_service

        with patch.object(general_task_service, "fetch_one", return_value=self._row()), \
             patch.object(general_task_service, "list_general_run_events", return_value=[]):
            result = general_task_service.get_general_task(object(), "run-1")

        assert result is not None
        self.assertEqual(
            result["skill_version_snapshot"],
            {"skill_version_id": "sv-1", "version_label": "v0.0.1"},
        )
        self.assertEqual(result["inputs"]["input_text"], "hello")
        self.assertEqual(result["inputs"]["options"], {"_source": "chat"})
        self.assertIsNone(result["output_object"])
        self.assertIsNone(result["output_file"])

    def test_detail_does_not_500_when_snapshot_columns_are_null(self) -> None:
        """Fresh DB with brand-new run inserted by older code must still render."""
        from app.services import general_task_service

        legacy_row = self._row(skill_version_snapshot_json=None, inputs_json=None)
        with patch.object(general_task_service, "fetch_one", return_value=legacy_row), \
             patch.object(general_task_service, "list_general_run_events", return_value=[]):
            result = general_task_service.get_general_task(object(), "run-1")

        assert result is not None
        self.assertIsNone(result["skill_version_snapshot"])
        self.assertIsNone(result["inputs"])

    def test_detail_surfaces_output_file_when_present(self) -> None:
        from app.services import general_task_service

        row = self._row(
            output_file_id="f-1",
            output_file_name="report.pdf",
            output_file_size_bytes=4096,
            output_file_sha256="abc",
            output_file_storage_key="s3://bucket/k",
            output_file_content_type="application/pdf",
            output_file_storage_backend="s3",
            output_object_json=json.dumps({"summary": "ok"}),
        )
        with patch.object(general_task_service, "fetch_one", return_value=row), \
             patch.object(general_task_service, "list_general_run_events", return_value=[]):
            result = general_task_service.get_general_task(object(), "run-1")

        assert result is not None
        self.assertEqual(result["output_object"], {"summary": "ok"})
        self.assertEqual(result["output_file"]["file_id"], "f-1")
        self.assertEqual(result["output_file"]["name"], "report.pdf")
        self.assertEqual(result["output_file"]["size_bytes"], 4096)


if __name__ == "__main__":
    unittest.main()
