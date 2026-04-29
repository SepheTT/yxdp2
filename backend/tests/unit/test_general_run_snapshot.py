from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class BuildSkillVersionSnapshotTests(unittest.TestCase):
    def test_keeps_safe_fields_drops_none(self) -> None:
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
                "published_at": "2026-04-26T00:00:00Z",
                "extra_unknown_field": "should be dropped",
            }
        )

        self.assertEqual(snap["skill_id"], "sk-1")
        self.assertEqual(snap["skill_version_id"], "sv-1")
        self.assertEqual(snap["version_label"], "v0.0.1")
        self.assertEqual(snap["runtime_mode"], "deep_agent")
        self.assertEqual(snap["execution_protocol"], "tool_call")
        self.assertNotIn("clinical_intent", snap)
        self.assertNotIn("extra_unknown_field", snap)

    def test_excludes_hidden_skill_fields(self) -> None:
        """agent_policy_json / tool_runtime_json must not leak into the run detail snapshot.

        skill_access_policy.HIDDEN_SKILL_FIELDS hides agent_policy_json from non-owner
        readers; the snapshot is exposed to anyone who can read the run, so it must
        not carry those fields even though they exist on the version row.
        """
        from app.services.general_task_service import build_skill_version_snapshot
        from app.services.skill_access_policy import HIDDEN_SKILL_FIELDS

        snap = build_skill_version_snapshot(
            {
                "skill_id": "sk-1",
                "skill_version_id": "sv-1",
                "agent_policy_json": "{\"max_steps\":60,\"sandbox_image\":\"private\"}",
                "tool_runtime_json": "{\"allowed_tools\":[\"shell\"]}",
                "compiled_dsl_json": "{\"rules\":[]}",
                "rule_templates_json": "[]",
                "input_schema_json": "{}",
                "output_schema_json": "{}",
                "skill_md_path": "/private/path.md",
                "skill_md_file_id": "fid-internal",
                "bundle_root_path": "/private/bundle",
                "logic_notes": "internal note",
                "contraindication_notes": "internal note",
                "validation_messages_json": "[]",
                "risk_mapping_rules_json": "[]",
            }
        )

        for field in HIDDEN_SKILL_FIELDS:
            self.assertNotIn(field, snap, f"{field} must not be present in run detail snapshot")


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


class UnifiedRouterForwardsNewFieldsTests(unittest.TestCase):
    """The /skill-runs/{id} unified path must surface the snapshot fields, not just output."""

    def _detail(self, **overrides):
        base = {
            "run_id": "run-1",
            "skill_id": "sk-1",
            "status": "success",
            "engine_profile": "general_flexible",
            "output": "ok",
            "artifacts": [],
            "warnings": [],
            "skill_version_snapshot": {"skill_version_id": "sv-1", "version_label": "v0.0.1"},
            "inputs": {"input_text": "hi", "input_files": [], "options": {"_source": "chat"}},
            "output_object": None,
            "output_file": None,
            "error": None,
            "error_stage": None,
            "created_at": "2026-04-26T00:00:00Z",
            "started_at": "2026-04-26T00:00:00Z",
            "ended_at": "2026-04-26T00:00:01Z",
            "duration_ms": 1000,
            "trace": None,
            "workflow_trace": None,
            "trace_version": None,
            "events": [],
        }
        base.update(overrides)
        return base

    def test_normalize_general_run_detail_forwards_snapshot_and_inputs(self) -> None:
        from app.services.skill_run_router_service import _normalize_general_run_detail

        out = _normalize_general_run_detail(self._detail(), {"capability_type": "general"})
        self.assertEqual(
            out["skill_version_snapshot"],
            {"skill_version_id": "sv-1", "version_label": "v0.0.1"},
        )
        self.assertEqual(out["inputs"]["input_text"], "hi")
        self.assertEqual(out["inputs"]["options"], {"_source": "chat"})
        self.assertEqual(out["analysis_result"]["output"], "ok")
        self.assertNotIn("output_object", out["analysis_result"])
        self.assertNotIn("output_file", out["analysis_result"])

    def test_normalize_general_run_detail_attaches_output_object_and_file_when_present(self) -> None:
        from app.services.skill_run_router_service import _normalize_general_run_detail

        detail = self._detail(
            output_object={"summary": "done"},
            output_file={"file_id": "f-1", "name": "out.pdf", "size_bytes": 1024},
        )
        out = _normalize_general_run_detail(detail, None)
        self.assertEqual(out["analysis_result"]["output_object"], {"summary": "done"})
        self.assertEqual(out["analysis_result"]["output_file"]["file_id"], "f-1")


if __name__ == "__main__":
    unittest.main()
