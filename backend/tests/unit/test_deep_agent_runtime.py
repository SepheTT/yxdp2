"""Tests for Deep Agents + llm-sandbox runtime.

Covers:
- medical_strict no regression
- general_flexible/default no regression
- deep_agent runtime dispatch, safe_mode, bound files, audit
- runtime_status filtering in list/match/run
- preflight and revalidate
- Sandbox staging and cleanup
"""
from __future__ import annotations

import json
import hashlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch, call
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.database import dumps_json

# Patch targets: patch where the name is looked up, not where it's defined.
_SKILL_SVC = "app.services.skill_service"
_SVC = "app.services.general_task_service"
_AGENT_SVC = "app.services.general_agent_runtime_service"
# For chat_tools (uses get_conn from app.core.database directly)
_DB = "app.core.database"

# A Default Agent child is only delegatable once it declares a host-verified v3
# completion contract; child fixtures below carry one explicitly.
V3_PPTX_LAUNCH_CONTRACT = {
    "contract_schema_version": "v3",
    "mode": "job",
    "result_surface": "artifact_preview",
    "runner_scope": "general",
    "export_formats": ["pptx"],
    "completion": {
        "schema_version": "completion_v1",
        "kind": "artifact",
        "min_count": 1,
        "formats": ["pptx"],
        "validator_ids": ["artifact_file_v1"],
    },
}

V3_TEXT_LAUNCH_CONTRACT = {
    "contract_schema_version": "v3",
    "mode": "chat",
    "result_surface": "chat_session",
    "runner_scope": "general",
    "completion": {"schema_version": "completion_v1", "kind": "text"},
}


def _inline_artifact_capability_projection(
    skill_id: str,
    *,
    name: str,
    description: str = "Candidate",
    version_id: str | None = None,
    can_auto_select: bool = False,
) -> dict:
    """Current host projection for a delegatable artifact child."""
    return {
        "skill_id": skill_id,
        "display": {"name": name, "description": description},
        "availability": {
            "can_launch": True,
            "can_delegate": True,
            "delegate_reason": None,
            "can_auto_select": can_auto_select,
            "reason": None,
            "auto_select_reason": None if can_auto_select else "not_enabled",
        },
        "completion_contract": {
            "status": "valid_v3",
            "kind": "artifact",
            "formats": ["pptx"],
        },
        "resolved_version_id": version_id or f"version-{skill_id}",
        "execution_route": "child_run",
        "preferred_entry_shell": None,
        "launch_contract": dict(V3_PPTX_LAUNCH_CONTRACT),
        "output_object_types": ["file"],
        "capability_action": {
            "action": "inline",
            "reason": None,
            "target": {"kind": "current_task", "transport": "messages"},
            "launch_summary": "Run in the current task",
            "warning": None,
        },
    }


def _inline_ppt_capability_projection() -> dict:
    return _inline_artifact_capability_projection(
        "ppt-skill",
        name="PPT Skill",
        description="Create PPT",
        version_id="ppt-version",
        can_auto_select=True,
    )


def _patch_llm_messages(*, return_value=None, side_effect=None):
    """Patch the deep agent's envelope LLM call.

    The deep agent runtime consumes `call_llm_raw_messages_envelope`; this keeps
    plain string doubles working by wrapping them in a synthesized envelope,
    exactly as mock/no-key/replay turns are built in production.
    """
    from app.services.general_task_service import _synthesized_llm_envelope

    def adapted(*args, **kwargs):
        if side_effect is not None:
            if isinstance(side_effect, BaseException):
                raise side_effect
            if isinstance(side_effect, type) and issubclass(side_effect, BaseException):
                raise side_effect()
            value = side_effect(*args, **kwargs)
        else:
            value = return_value
        return _synthesized_llm_envelope(value) if isinstance(value, str) else value

    return patch(
        "app.services.general_task_service.call_llm_raw_messages_envelope",
        side_effect=adapted,
    )


def _mock_conn():
    """Create a mock DB connection."""
    conn = MagicMock()
    conn.commit = MagicMock()
    return conn


def _make_fake_pptx(path: Path, *, slide_count: int) -> None:
    with ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        for idx in range(1, slide_count + 1):
            archive.writestr(f"ppt/slides/slide{idx}.xml", "<p:sld/>")


def _progress_display_tool_set():
    from app.services.tool_runtime.orchestration_tools import LIST_SKILLS_TOOL_NAME, display_list_skills
    from app.services.tool_runtime.registry import RuntimeToolSet
    from app.services.tool_runtime.sandbox_tool_display import display_execute_command, display_read_file

    return RuntimeToolSet(
        schemas=[],
        executors={},
        display_table={
            "execute_command": display_execute_command,
            "read_file": display_read_file,
            LIST_SKILLS_TOOL_NAME: display_list_skills,
        },
    )


# ─── 1. medical_strict no regression ────────────────────────────────




class TestAgentNetworkPolicyPermissions(unittest.TestCase):
    """Network access is admin-controlled at the service/API policy boundary."""

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_create_version_network_enabled_requires_admin(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            {"skill_id": "sk-general", "execution_profile": "general_flexible"},
            None,
            None,
            None,
        ]

        with self.assertRaises(ValueError) as ctx:
            create_skill_version(
                _mock_conn(),
                "sk-general",
                {
                    "runtime_mode": "deep_agent",
                    "version_label": "v1",
                    "agent_policy": {
                        "sandbox_image": "skill-runtime:latest",
                        "allow_code_execution": True,
                        "max_steps": 12,
                        "network_enabled": True,
                    },
                },
            )

        self.assertEqual(str(ctx.exception), "network_permission_admin_required")
        mock_exec.assert_not_called()

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_create_version_network_enabled_admin_ok(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            {"skill_id": "sk-general", "execution_profile": "general_flexible"},
            None,
            None,
            None,
        ]

        version_id = create_skill_version(
            _mock_conn(),
            "sk-general",
            {
                "runtime_mode": "deep_agent",
                "version_label": "v1",
                "agent_policy": {
                    "sandbox_image": "skill-runtime:latest",
                    "allow_code_execution": True,
                    "max_steps": 12,
                    "network_enabled": True,
                },
            },
            caller_is_admin=True,
        )

        self.assertTrue(version_id)
        self.assertTrue(mock_exec.called)

    @patch("app.api.v1.skill_test.subprocess.run")
    def test_prompt_test_network_override_requires_admin(self, mock_subprocess):
        from app.api.v1.skill_test import _validate_deep_agent_policy

        mock_subprocess.return_value = MagicMock(returncode=0)
        _policy, errors = _validate_deep_agent_policy(
            {
                "sandbox_image": "skill-runtime:latest",
                "allow_code_execution": True,
                "max_steps": 12,
                "network_enabled": True,
            },
            default_image="skill-runtime:latest",
            caller_is_admin=False,
            enforce_network_admin=True,
        )

        self.assertIn("network_permission_admin_required", errors)

    @patch("app.api.v1.skill_test.subprocess.run")
    def test_prompt_test_existing_network_policy_can_be_validated_by_member(self, mock_subprocess):
        from app.api.v1.skill_test import _validate_deep_agent_policy

        mock_subprocess.return_value = MagicMock(returncode=0)
        _policy, errors = _validate_deep_agent_policy(
            {
                "sandbox_image": "skill-runtime:latest",
                "allow_code_execution": True,
                "max_steps": 12,
                "network_enabled": True,
            },
            default_image="skill-runtime:latest",
            caller_is_admin=False,
            enforce_network_admin=False,
        )

        self.assertNotIn("network_permission_admin_required", errors)


# ─── 2. general_flexible/default no regression ──────────────────────


class TestGeneralDefaultNoRegression(unittest.TestCase):
    """general_flexible + runtime_mode=default follows existing prompt path."""

    def setUp(self):
        self._orig = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        from app.core.config import get_settings
        get_settings.cache_clear()

    def tearDown(self):
        if self._orig is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = self._orig
        from app.core.config import get_settings
        get_settings.cache_clear()

    @patch(f"{_SVC}.execute")
    def test_run_skill_sync_default_creates_audit(self, mock_exec):
        from app.services.general_task_service import run_skill_sync

        conn = _mock_conn()
        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "logic_notes": "You are helpful.",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
            "runtime_mode": "default",
        }

        result = run_skill_sync(
            conn, skill_id="sk-1", version=version,
            input_text="hello", lifecycle_enforcement="allow_non_active", run_purpose="eval", user_id="u1",
        )
        self.assertIn("output", result)
        self.assertEqual(result["runtime_mode"], "default")
        # Verify audit record was created (INSERT + terminal UPDATE ... RETURNING)
        insert_calls = [c for c in mock_exec.call_args_list if "INSERT INTO general_runs" in str(c)]
        self.assertEqual(len(insert_calls), 1)
        update_calls = [c for c in conn.execute.call_args_list if "UPDATE general_runs" in str(c)]
        self.assertTrue(len(update_calls) >= 1)

    @patch(f"{_SVC}._execute_default", return_value={"output": "ok", "artifacts": [], "warnings": []})
    @patch(f"{_SVC}._build_skill_runtime_tools", return_value=([], {}, None))
    @patch(f"{_SVC}._build_file_role_context", return_value={"system": "", "data": ""})
    @patch(f"{_SVC}.fetch_one", return_value=None)
    @patch(f"{_SVC}.execute")
    def test_tool_runtime_context_is_not_persisted_in_options_or_inputs(
        self,
        mock_exec,
        _mock_fetch_one,
        _mock_file_role_context,
        _mock_build_tools,
        _mock_execute_default,
    ):
        from app.services.general_task_service import run_skill_sync

        conn = _mock_conn()
        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "logic_notes": "You are helpful.",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
            "runtime_mode": "default",
        }
        snapshot = {
            "schema_version": "case_context_snapshot_v1",
            "source": "synthetic_eval",
            "patient_context": {"age": 72},
        }

        run_skill_sync(
            conn,
            skill_id="sk-1",
            version=version,
            input_text="hello",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
            user_id="u1",
            options_override={"ordinary": "option"},
            tool_runtime_context={
                "case_context_snapshot": snapshot,
                "required_check_conditions": {"multiple_drugs": True},
            },
        )

        serialized_execute_args = json.dumps(
            [call.args for call in mock_exec.call_args_list],
            ensure_ascii=False,
            default=str,
        )
        self.assertNotIn("case_context_snapshot", serialized_execute_args)
        self.assertNotIn("required_check_conditions", serialized_execute_args)
        self.assertIn("ordinary", serialized_execute_args)

    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}._execute_default", return_value={
        "output": "",
        "artifacts": [],
        "warnings": ["tool_runtime_cancelled"],
        "trace": {"cancelled": True, "steps": [{"tool": "cancel_check", "status": "cancelled"}]},
    })
    @patch(f"{_SVC}._build_skill_runtime_tools", return_value=([], {}, None))
    @patch(f"{_SVC}._build_file_role_context", return_value={"system": "", "data": ""})
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_cancelled_runtime_result_persists_cancelled_not_success(
        self,
        _mock_exec,
        mock_fetch_one,
        _mock_file_role_context,
        _mock_build_tools,
        _mock_execute_default,
        mock_append_event,
    ):
        from app.services.general_task_service import run_skill_sync

        def fake_fetch_one(_conn, query, _params=None):
            if "SELECT status, cancel_requested_at FROM general_runs" in query:
                return {"status": "running", "cancel_requested_at": None}
            if "UPDATE general_runs" in query and "SET status = 'cancelled'" in query:
                return {"run_id": "run-cancelled"}
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "logic_notes": "You are helpful.",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
            "runtime_mode": "default",
        }

        result = run_skill_sync(
            _mock_conn(),
            skill_id="sk-1",
            version=version,
            input_text="hello",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
            run_id_override="run-cancelled",
        )

        self.assertEqual(result["run_id"], "run-cancelled")
        update_queries = [
            call.args[1]
            for call in mock_fetch_one.call_args_list
            if "UPDATE general_runs" in call.args[1]
        ]
        self.assertTrue(any("SET status = 'cancelled'" in query for query in update_queries))
        self.assertFalse(any("SET status = 'success'" in query for query in update_queries))
        event_labels = [call.kwargs.get("label") for call in mock_append_event.call_args_list]
        self.assertIn("已取消", event_labels)
        self.assertNotIn("执行完成", event_labels)
        cancel_event = next(call for call in mock_append_event.call_args_list if call.kwargs.get("label") == "已取消")
        self.assertEqual(cancel_event.kwargs["payload"]["display_title"], "已取消")
        self.assertEqual(cancel_event.kwargs["payload"]["source"], "worker_cancel_observed")

    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}._execute_default", return_value={
        "output": "finished after cancel request",
        "artifacts": [],
        "warnings": [],
        "trace": {"steps": [{"tool": "write_file", "status": "success"}]},
    })
    @patch(f"{_SVC}._build_skill_runtime_tools", return_value=([], {}, None))
    @patch(f"{_SVC}._build_file_role_context", return_value={"system": "", "data": ""})
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_cancel_requested_in_db_persists_cancelled_without_trace_flag(
        self,
        _mock_exec,
        mock_fetch_one,
        _mock_file_role_context,
        _mock_build_tools,
        _mock_execute_default,
        mock_append_event,
    ):
        from app.services.general_task_service import run_skill_sync

        def fake_fetch_one(_conn, query, _params=None):
            if "SELECT status, cancel_requested_at FROM general_runs" in query:
                return {"status": "running", "cancel_requested_at": "2026-06-24T00:00:00Z"}
            if "UPDATE general_runs" in query and "SET status = 'cancelled'" in query:
                return {"run_id": "run-db-cancelled"}
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "logic_notes": "You are helpful.",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
            "runtime_mode": "default",
        }

        run_skill_sync(
            _mock_conn(),
            skill_id="sk-1",
            version=version,
            input_text="hello",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
            run_id_override="run-db-cancelled",
        )

        update_queries = [
            call.args[1]
            for call in mock_fetch_one.call_args_list
            if "UPDATE general_runs" in call.args[1]
        ]
        self.assertTrue(any("SET status = 'cancelled'" in query for query in update_queries))
        self.assertFalse(any("SET status = 'success'" in query for query in update_queries))
        event_labels = [call.kwargs.get("label") for call in mock_append_event.call_args_list]
        self.assertIn("已取消", event_labels)
        self.assertNotIn("执行完成", event_labels)

    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}._execute_default", return_value={
        "output": "",
        "artifacts": [],
        "warnings": ["tool_runtime_cancelled"],
        "trace": {"cancelled": True},
    })
    @patch(f"{_SVC}._build_skill_runtime_tools", return_value=([], {}, None))
    @patch(f"{_SVC}._build_file_role_context", return_value={"system": "", "data": ""})
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_cancelled_runtime_result_does_not_append_duplicate_event_when_terminal_lost(
        self,
        _mock_exec,
        mock_fetch_one,
        _mock_file_role_context,
        _mock_build_tools,
        _mock_execute_default,
        mock_append_event,
    ):
        from app.services.general_task_service import run_skill_sync

        def fake_fetch_one(_conn, query, _params=None):
            if "SELECT status, cancel_requested_at FROM general_runs" in query:
                return {"status": "cancelled", "cancel_requested_at": "2026-06-24T00:00:00Z"}
            if "UPDATE general_runs" in query and "SET status = 'cancelled'" in query:
                return None
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "logic_notes": "You are helpful.",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
            "runtime_mode": "default",
        }

        run_skill_sync(
            _mock_conn(),
            skill_id="sk-1",
            version=version,
            input_text="hello",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
            run_id_override="run-already-cancelled",
        )

        event_labels = [call.kwargs.get("label") for call in mock_append_event.call_args_list]
        self.assertNotIn("已取消", event_labels)
        self.assertNotIn("执行完成", event_labels)

    @patch(f"{_SVC}.fetch_one", return_value=None)
    @patch(f"{_SVC}.execute")
    def test_required_check_conditions_not_allowed_in_options(self, _mock_exec, _mock_fetch_one):
        from app.services.general_task_service import run_skill_sync

        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "logic_notes": "You are helpful.",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
            "runtime_mode": "default",
        }

        with self.assertRaisesRegex(ValueError, "required_check_conditions_not_allowed_in_options"):
            run_skill_sync(
                _mock_conn(),
                skill_id="sk-1",
                version=version,
                input_text="hello",
                lifecycle_enforcement="allow_non_active",
                run_purpose="eval",
                user_id="u1",
                options_override={"required_check_conditions": {"multiple_drugs": True}},
            )


# ─── 3. runtime_status=failed blocks list/match/run ─────────────────


class TestRuntimeStatusFiltering(unittest.TestCase):
    """deep_agent versions with runtime_status=failed are excluded."""

    @patch(f"{_SVC}.fetch_all")
    def test_list_general_skills_filters_failed(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [
            {
                "skill_id": "sk-ok", "skill_name": "ok-skill",
                "updated_at": "2026-01-01", "clinical_intent": None,
                "runtime_mode": "default", "runtime_status": None,
                "display_name": None, "display_description": None, "tags": None,
            },
            {
                "skill_id": "sk-fail", "skill_name": "fail-skill",
                "updated_at": "2026-01-01", "clinical_intent": None,
                "runtime_mode": "deep_agent", "runtime_status": "failed",
                "display_name": None, "display_description": None, "tags": None,
            },
            {
                "skill_id": "sk-ready", "skill_name": "ready-skill",
                "updated_at": "2026-01-01", "clinical_intent": None,
                "runtime_mode": "deep_agent", "runtime_status": "ready",
                "display_name": None, "display_description": None, "tags": None,
            },
        ]

        result = list_general_skills(MagicMock())
        ids = [i["skill_id"] for i in result["items"]]
        self.assertIn("sk-ok", ids)
        self.assertIn("sk-ready", ids)
        self.assertNotIn("sk-fail", ids)

    @patch(f"{_SVC}.fetch_all")
    def test_resolve_general_skill_filters_failed(self, mock_fetch):
        from app.services.general_task_service import _resolve_general_skill

        mock_fetch.return_value = [
            {
                "skill_id": "sk-fail", "skill_name": "fail-skill",
                "updated_at": "2026-01-01", "clinical_intent": None,
                "runtime_mode": "deep_agent", "runtime_status": "failed",
                "display_name": None, "display_description": None, "tags": None,
            },
        ]

        skill_id, method = _resolve_general_skill(MagicMock(), "test")
        self.assertIsNone(skill_id)

    @patch(f"{_SVC}.fetch_all", return_value=[])
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_create_general_task_rejects_runtime_not_ready(self, mock_exec, mock_fetch, mock_fetch_all):
        from app.services.general_task_service import create_general_task

        mock_fetch.side_effect = [
            # Gate 1: skill exists
            {"skill_id": "sk-1", "execution_profile": "general_flexible", "status": "published", "skill_name": "t"},
            # Gate 5: published version
            {
                "skill_version_id": "sv-1", "skill_id": "sk-1",
                "runtime_mode": "deep_agent", "runtime_status": "failed",
                "is_published": 1,
            },
        ]

        with self.assertRaises(ValueError) as ctx:
            create_general_task(_mock_conn(), {"skill_id": "sk-1", "input_text": "test"})
        self.assertIn("RUNTIME_NOT_READY", str(ctx.exception))

    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_create_general_task_rejects_drift_skill_id(self, mock_exec, mock_fetch):
        from app.services.general_task_service import create_general_task

        mock_fetch.return_value = {
            "skill_id": "sk-1",
            "execution_profile": "general_flexible",
            "status": "published",
            "archived_at": "2026-04-27T00:00:00Z",
            "skill_name": "t",
        }

        with self.assertRaises(ValueError) as ctx:
            create_general_task(_mock_conn(), {"skill_id": "sk-1", "input_text": "test"})

        self.assertEqual(str(ctx.exception), "skill_drift_repair_required")
        mock_exec.assert_not_called()


# ─── 4. safe_mode=true → deep_agent_disabled ─────────────────────────


class TestSafeMode(unittest.TestCase):

    @patch(f"{_SVC}.fetch_all", return_value=[])
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_create_general_task_safe_mode_deep_agent_rejected(self, mock_exec, mock_fetch, mock_fetch_all):
        from app.services.general_task_service import create_general_task

        mock_fetch.side_effect = [
            {"skill_id": "sk-1", "execution_profile": "general_flexible", "status": "published", "skill_name": "t"},
            {
                "skill_version_id": "sv-1", "skill_id": "sk-1",
                "runtime_mode": "deep_agent", "runtime_status": "ready",
                "is_published": 1,
            },
        ]

        with self.assertRaises(ValueError) as ctx:
            create_general_task(
                _mock_conn(),
                {"skill_id": "sk-1", "input_text": "test", "safe_mode": True},
            )
        self.assertIn("DEEP_AGENT_DISABLED", str(ctx.exception))

    @patch(f"{_SVC}.execute")
    def test_run_skill_sync_safe_mode_deep_agent_rejected(self, mock_exec):
        from app.services.general_task_service import run_skill_sync

        version = {
            "skill_version_id": "sv-1", "skill_id": "sk-1",
            "runtime_mode": "deep_agent", "runtime_status": "ready",
        }

        with self.assertRaises(ValueError) as ctx:
            run_skill_sync(
                _mock_conn(), skill_id="sk-1", version=version,
                input_text="test", lifecycle_enforcement="allow_non_active", run_purpose="eval", safe_mode=True,
            )
        self.assertIn("DEEP_AGENT_DISABLED", str(ctx.exception))

    def test_safe_mode_default_runs_normally(self):
        """safe_mode=true with runtime_mode=default should work."""
        previous_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        from app.core.config import get_settings
        get_settings.cache_clear()
        try:
            from app.services.general_task_service import run_skill_sync

            conn = _mock_conn()
            version = {
                "skill_version_id": "sv-1", "skill_id": "sk-1",
                "runtime_mode": "default",
                "logic_notes": "test prompt",
                "output_schema_json": None,
                "clinical_intent": None,
                "skill_md_path": None,
            }

            with patch(f"{_SVC}.execute"):
                result = run_skill_sync(
                    conn, skill_id="sk-1", version=version,
                    input_text="test", lifecycle_enforcement="allow_non_active", run_purpose="eval", safe_mode=True,
                )
            self.assertIn("output", result)
        finally:
            if previous_mock_mode is None:
                os.environ.pop("LLM_MOCK_MODE", None)
            else:
                os.environ["LLM_MOCK_MODE"] = previous_mock_mode
            get_settings.cache_clear()


# ─── 5. no_bound_files error ─────────────────────────────────────────


class TestNoBoundFiles(unittest.TestCase):

    @patch(f"{_AGENT_SVC}.resolve_bound_files", return_value=[])
    @patch(f"{_SVC}.fetch_all", return_value=[])
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_create_general_task_no_bound_files(self, mock_exec, mock_fetch, mock_fetch_all, mock_resolve):
        from app.services.general_task_service import create_general_task

        mock_fetch.side_effect = [
            {"skill_id": "sk-1", "execution_profile": "general_flexible", "status": "published", "skill_name": "t"},
            {
                "skill_version_id": "sv-1", "skill_id": "sk-1",
                "runtime_mode": "deep_agent", "runtime_status": "ready",
                "is_published": 1,
            },
            None,  # has_data_tables check
        ]

        with self.assertRaises(ValueError) as ctx:
            create_general_task(
                _mock_conn(),
                {"skill_id": "sk-1", "input_text": "test"},
            )
        self.assertIn("NO_BOUND_FILES", str(ctx.exception))

    @patch(f"{_SVC}._EXECUTOR")
    @patch(f"{_SVC}._resolve_runtime_files", return_value=[
        {"file_id": "upload-1", "stored_path": "/tmp/upload.csv", "original_name": "upload.csv"},
    ])
    @patch(f"{_AGENT_SVC}.resolve_bound_files", return_value=[])
    @patch(f"{_SVC}.fetch_all", return_value=[])
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_create_general_task_runtime_files_satisfy_gate(
        self, mock_exec, mock_fetch, mock_fetch_all, mock_resolve_bound, mock_resolve_runtime, mock_executor
    ):
        from app.services.general_task_service import create_general_task

        mock_fetch.side_effect = [
            {
                "skill_id": "sk-1", "execution_profile": "general_flexible",
                "status": "published", "skill_name": "t", "owner_user_id": "u1",
            },
            {
                "skill_version_id": "sv-1", "skill_id": "sk-1",
                "runtime_mode": "deep_agent", "runtime_status": "ready",
                "is_published": 1,
            },
            None,  # has_data_tables check
        ]

        result = create_general_task(
            _mock_conn(),
            {"skill_id": "sk-1", "input_text": "test", "input_files": ["upload-1"]},
            user_id="u1",
        )

        self.assertEqual(result["status"], "queued")
        mock_resolve_runtime.assert_called_once_with(
            unittest.mock.ANY, ["upload-1"], "u1", is_admin=False,
        )

    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}._EXECUTOR")
    @patch(f"{_SVC}._build_file_role_context", return_value={"system": "", "data": "", "has_visible_samples": False})
    @patch(f"{_AGENT_SVC}.freeze_bound_files_snapshot", return_value='[{"runtime_path":"/kb/doc-2.txt"}]')
    @patch(f"{_AGENT_SVC}.resolve_bound_files", return_value=[{"runtime_path": "/kb/doc-2.txt"}])
    @patch(f"{_SVC}.fetch_all", return_value=[])
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_create_general_task_propagates_runtime_scopes_to_runtime_context(
        self,
        mock_exec,
        mock_fetch,
        mock_fetch_all,
        mock_resolve_bound,
        mock_freeze_snapshot,
        mock_build_frc,
        mock_executor,
        mock_append_event,
    ):
        from app.services.general_task_service import create_general_task

        mock_fetch.side_effect = [
            {"skill_id": "sk-1", "execution_profile": "general_flexible", "status": "published", "skill_name": "t"},
            {
                "skill_version_id": "sv-1", "skill_id": "sk-1",
                "runtime_mode": "deep_agent", "runtime_status": "ready",
                "is_published": 1,
            },
            None,  # has_data_tables check
        ]

        result = create_general_task(
            _mock_conn(),
            {
                "skill_id": "sk-1",
                "input_text": "test",
                "options": {
                    "skill_run_context": {
                        "kb_scope": {
                            "collection_ids": ["kb-col-2"],
                            "doc_ids": ["doc-2"],
                        },
                        "data_source_scope": {
                            "table_ids": ["table-1"],
                        },
                    },
                },
            },
        )

        self.assertEqual(result["status"], "queued")
        mock_resolve_bound.assert_called_once_with(
            unittest.mock.ANY,
            "sk-1",
            user_id="system",
            is_admin=False,
            selected_doc_ids=["doc-2"],
            selected_collection_ids=["kb-col-2"],
        )
        mock_build_frc.assert_called_once_with(
            unittest.mock.ANY,
            "sk-1",
            user_id="system",
            is_admin=False,
            include_data_tables=False,
            selected_doc_ids=["doc-2"],
            selected_doc_collection_ids=["kb-col-2"],
            selected_table_ids=["table-1"],
        )
        mock_freeze_snapshot.assert_called_once()
        mock_append_event.assert_called_once()
        self.assertTrue(mock_executor.submit.called)

    @patch(f"{_AGENT_SVC}.resolve_bound_files", return_value=[])
    @patch(f"{_SVC}.execute")
    def test_run_skill_sync_no_bound_files(self, mock_exec, mock_resolve):
        from app.services.general_task_service import run_skill_sync

        version = {
            "skill_version_id": "sv-1", "skill_id": "sk-1",
            "runtime_mode": "deep_agent", "runtime_status": "ready",
        }

        with self.assertRaises(ValueError) as ctx:
            run_skill_sync(
                _mock_conn(), skill_id="sk-1", version=version,
                input_text="test", lifecycle_enforcement="allow_non_active", run_purpose="eval",
            )
        self.assertIn("NO_BOUND_FILES", str(ctx.exception))


# ─── 6. Audit record persistence ──────────────────────────────────────


class TestAuditRecords(unittest.TestCase):

    def setUp(self):
        self._orig = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        from app.core.config import get_settings
        get_settings.cache_clear()

    def tearDown(self):
        if self._orig is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = self._orig
        from app.core.config import get_settings
        get_settings.cache_clear()

    @patch(f"{_SVC}.execute")
    def test_sync_run_records_user_id_and_caller_is_admin(self, mock_exec):
        from app.services.general_task_service import run_skill_sync

        conn = _mock_conn()
        version = {
            "skill_version_id": "sv-1", "skill_id": "sk-1",
            "runtime_mode": "default",
            "logic_notes": "prompt",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
        }

        run_skill_sync(
            conn, skill_id="sk-1", version=version,
            input_text="test", lifecycle_enforcement="allow_non_active", run_purpose="eval", user_id="admin-user", is_admin=True,
        )

        # Check INSERT call
        insert_calls = [c for c in mock_exec.call_args_list if "INSERT INTO general_runs" in str(c)]
        self.assertEqual(len(insert_calls), 1)
        insert_params = insert_calls[0][0][2]  # args tuple
        # user_id should be 'admin-user'
        self.assertIn("admin-user", insert_params)
        # caller_is_admin should be 1
        self.assertIn(1, insert_params)


# ─── 7. Bound files snapshot ──────────────────────────────────────────


class TestBoundFilesSnapshot(unittest.TestCase):

    def test_freeze_bound_files_snapshot(self):
        from app.services.general_agent_runtime_service import freeze_bound_files_snapshot

        files = [
            {
                "file_id": "f1",
                "stored_path": "/a/b.pdf",
                "storage_backend": "local",
                "storage_key": "uploads/f1.pdf",
                "file_sha256": "abc123",
                "original_name": "test.pdf",
            },
            {
                "file_id": "f2",
                "stored_path": "/a/c.xlsx",
                "storage_backend": "local",
                "storage_key": "uploads/f2.xlsx",
                "file_sha256": "def456",
                "original_name": "data.xlsx",
            },
        ]
        snapshot = freeze_bound_files_snapshot(files)
        parsed = json.loads(snapshot)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["file_id"], "f1")
        self.assertEqual(parsed[0]["stored_path"], "/a/b.pdf")
        self.assertEqual(parsed[0]["storage_backend"], "local")
        self.assertEqual(parsed[0]["storage_key"], "uploads/f1.pdf")
        self.assertEqual(parsed[0]["file_sha256"], "abc123")
        self.assertEqual(parsed[0]["original_name"], "test.pdf")

    @patch(f"{_AGENT_SVC}.fetch_all")
    @patch("app.services.library_access_service.resolve_readable_doc_ids_for_skill", return_value=["doc-1"])
    def test_resolve_bound_files(self, mock_readable, mock_fetch):
        from app.services.general_agent_runtime_service import resolve_bound_files

        mock_fetch.return_value = [
            {"file_id": "f1", "stored_path": "/uploads/f1.pdf", "file_sha256": "abc", "original_name": "test.pdf"},
        ]
        files = resolve_bound_files(MagicMock(), "sk-1", user_id="u1", is_admin=False)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["file_id"], "f1")
        # Verify caller visibility was checked
        mock_readable.assert_called_once_with(
            unittest.mock.ANY, user_id="u1", is_admin=False, skill_id="sk-1",
        )

    @patch("app.services.library_access_service.resolve_readable_doc_ids_for_skill", return_value=[])
    def test_resolve_bound_files_no_readable_docs(self, mock_readable):
        """Caller without access to any bound docs gets empty list."""
        from app.services.general_agent_runtime_service import resolve_bound_files

        files = resolve_bound_files(MagicMock(), "sk-1", user_id="restricted-user")
        self.assertEqual(files, [])


# ─── 8. Host staged directory management ─────────────────────────────


class TestStagedDirManagement(unittest.TestCase):

    def test_stage_input_files(self):
        from app.services.general_agent_runtime_service import stage_input_files, cleanup_staged_dir

        tmpdir = tempfile.mkdtemp()
        try:
            # Create a fake source file
            src_file = Path(tmpdir) / "source.txt"
            src_file.write_text("hello")

            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"):
                bound_files = [
                    {"file_id": "f1", "stored_path": str(src_file), "file_sha256": "abc", "original_name": "input.txt"},
                ]
                input_dir = stage_input_files("run-123", bound_files)
                self.assertTrue(input_dir.exists())
                staged_files = list(input_dir.iterdir())
                self.assertEqual(len(staged_files), 1)
                self.assertEqual(staged_files[0].read_text(), "hello")

                # Cleanup
                cleanup_staged_dir("run-123")
                self.assertFalse((Path(tmpdir) / "staged" / "run-123").exists())
        finally:
            shutil.rmtree(tmpdir)

    def test_stage_input_files_path_traversal_blocked(self):
        """original_name with path traversal is stripped to basename."""
        from app.services.general_agent_runtime_service import stage_input_files

        tmpdir = tempfile.mkdtemp()
        try:
            src_file = Path(tmpdir) / "source.txt"
            src_file.write_text("safe content")

            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"):
                bound_files = [
                    {"file_id": "f1", "stored_path": str(src_file), "file_sha256": "abc",
                     "original_name": "../../etc/evil.txt"},
                ]
                input_dir = stage_input_files("run-traversal", bound_files)

                # File should be inside input_dir, not escaped
                staged_files = list(input_dir.iterdir())
                self.assertEqual(len(staged_files), 1)
                # Name should be just "evil.txt", not "../../etc/evil.txt"
                self.assertEqual(staged_files[0].name, "evil.txt")
                # Should be strictly inside the staged input dir
                self.assertTrue(staged_files[0].resolve().is_relative_to(input_dir.resolve()))
        finally:
            shutil.rmtree(tmpdir)

    def test_required_host_artifact_staging_verifies_hash(self):
        from app.services.general_agent_runtime_service import stage_input_files

        tmpdir = tempfile.mkdtemp()
        try:
            src_file = Path(tmpdir) / "source.pptx"
            src_file.write_bytes(b"stable-pptx-input")
            expected = hashlib.sha256(src_file.read_bytes()).hexdigest()
            host_file = {
                "artifact_id": "art-1",
                "stored_path": str(src_file),
                "original_name": "ignored.pptx",
                "_staged_name": "source-art-1.pptx",
                "_required_runtime_input": True,
                "_expected_sha256": expected,
            }
            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"):
                input_dir = stage_input_files("run-host-artifact", [], runtime_files=[host_file])
            staged = input_dir / "source-art-1.pptx"
            self.assertTrue(staged.is_file())
            self.assertEqual(hashlib.sha256(staged.read_bytes()).hexdigest(), expected)
        finally:
            shutil.rmtree(tmpdir)

    def test_required_host_artifact_hash_change_fails_closed(self):
        from app.services.general_agent_runtime_service import stage_input_files

        tmpdir = tempfile.mkdtemp()
        try:
            src_file = Path(tmpdir) / "source.pptx"
            src_file.write_bytes(b"changed-after-resolution")
            host_file = {
                "artifact_id": "art-1",
                "stored_path": str(src_file),
                "_staged_name": "source-art-1.pptx",
                "_required_runtime_input": True,
                "_expected_sha256": hashlib.sha256(b"old-content").hexdigest(),
            }
            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"):
                with self.assertRaisesRegex(ValueError, "required_runtime_input_hash_mismatch"):
                    stage_input_files("run-host-artifact-stale", [], runtime_files=[host_file])
        finally:
            shutil.rmtree(tmpdir)

    def test_stage_input_files_prefers_storage_key_resolution(self):
        """Storage-aware snapshots should stage from resolver output, not stale stored_path."""
        from app.services.general_agent_runtime_service import stage_input_files

        tmpdir = tempfile.mkdtemp()
        try:
            src_file = Path(tmpdir) / "source.txt"
            src_file.write_text("from-storage-key")

            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"), \
                 patch(f"{_AGENT_SVC}.require_local_path", return_value=src_file) as mock_require:
                bound_files = [
                    {
                        "file_id": "f1",
                        "stored_path": "/stale/legacy/path/source.txt",
                        "storage_backend": "local",
                        "storage_key": "uploads/f1.txt",
                        "file_sha256": "abc",
                        "original_name": "input.txt",
                    },
                ]
                input_dir = stage_input_files("run-storage-key", bound_files)

                staged_files = list(input_dir.iterdir())
                self.assertEqual(len(staged_files), 1)
                self.assertEqual(staged_files[0].read_text(), "from-storage-key")
                mock_require.assert_called_once()
        finally:
            shutil.rmtree(tmpdir)

    def test_stage_input_files_strict_skips_legacy_fallback_when_resolver_rejects(self):
        from app.core.storage import FileResolverError
        from app.services.general_agent_runtime_service import (
            _collect_stage_file_warnings,
            _iter_promptable_files,
            stage_input_files,
        )

        tmpdir = tempfile.mkdtemp()
        try:
            src_file = Path(tmpdir) / "legacy.txt"
            src_file.write_text("legacy-data")

            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"), \
                 patch(f"{_AGENT_SVC}.require_local_path", side_effect=FileResolverError("STRICT_MODE_REQUIRES_STORAGE_KEY")), \
                 patch(f"{_AGENT_SVC}.get_settings", return_value=MagicMock(file_resolver_mode="strict")):
                bound_files = [
                    {
                        "file_id": "f-strict",
                        "stored_path": str(src_file),
                        "storage_backend": "local",
                        "storage_key": None,
                        "file_sha256": "abc",
                        "original_name": "legacy.txt",
                    },
                ]
                input_dir = stage_input_files("run-strict-skip", bound_files)

                self.assertEqual(list(input_dir.iterdir()), [])
                self.assertEqual(bound_files[0]["_stage_error"], "STRICT_MODE_REQUIRES_STORAGE_KEY")
                self.assertEqual(
                    _collect_stage_file_warnings(bound_files, label="bound"),
                    ["bound_file_skipped:f-strict(STRICT_MODE_REQUIRES_STORAGE_KEY)"],
                )
                self.assertEqual(_iter_promptable_files(bound_files), [])
        finally:
            shutil.rmtree(tmpdir)

    def test_janitor_cleans_old_dirs(self):
        from app.services.general_agent_runtime_service import janitor_cleanup_stale

        tmpdir = tempfile.mkdtemp()
        try:
            staged_root = Path(tmpdir) / "staged"
            staged_root.mkdir()

            # Create an old dir (modify mtime to be 3 hours ago)
            old_dir = staged_root / "old-run"
            old_dir.mkdir()
            old_time = time.time() - 3 * 3600
            os.utime(str(old_dir), (old_time, old_time))

            # Create a recent dir
            new_dir = staged_root / "new-run"
            new_dir.mkdir()

            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=staged_root):
                removed = janitor_cleanup_stale(max_age_hours=2)

            self.assertEqual(removed, 1)
            self.assertFalse(old_dir.exists())
            self.assertTrue(new_dir.exists())
        finally:
            shutil.rmtree(tmpdir)


class TestDeepAgentDispatchMetadata(unittest.TestCase):

    @patch("app.services.general_agent_runtime_service.run_deep_agent")
    def test_execute_deep_agent_passes_bundle_root_and_model_config(self, mock_run):
        from app.services.general_task_service import _execute_deep_agent

        mock_run.return_value = {"output": "ok", "artifacts": [], "warnings": []}
        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "bundle_root_path": "/bundle/skill",
            "logic_notes": "system",
            "agent_policy_json": json.dumps({
                "sandbox_image": "python:3.11-slim",
                "allow_code_execution": True,
                "max_steps": 8,
            }),
            "output_schema_json": json.dumps({
                "source": "prompt_editor",
                "model_config": {
                    "model": "qwen-test",
                    "temperature": 0.2,
                    "max_tokens": 2048,
                },
            }),
        }
        snapshot = json.dumps([{
            "file_id": "f1",
            "stored_path": "/tmp/input.csv",
            "file_sha256": "abc",
            "original_name": "contacts.csv",
        }])

        _execute_deep_agent("run-1", version, "query", snapshot)

        kwargs = mock_run.call_args.kwargs
        self.assertEqual(kwargs["version_meta"]["bundle_root_path"], "/bundle/skill")
        self.assertEqual(kwargs["llm_config"]["model"], "qwen-test")
        self.assertEqual(kwargs["bound_files"][0]["original_name"], "contacts.csv")

    @patch("app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent")
    def test_execute_deep_agent_passes_authoring_bundle_to_tool_runtime(self, mock_run):
        from app.services.general_task_service import _execute_deep_agent

        mock_run.return_value = {"output": "ok", "artifacts": [], "warnings": []}
        version = {
            "skill_version_id": "sv-chart-qc",
            "skill_id": "sk-chart-qc",
            "bundle_root_path": "/bundle/chart-qc",
            "logic_notes": "system",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "capability_type": "chart_qc",
            "applicable_review_type": "chart_qc_case_review",
            "agent_policy_json": json.dumps(
                {
                    "sandbox_image": "skill-runtime:latest",
                    "max_steps": 8,
                }
            ),
        }

        _execute_deep_agent("run-chart-qc", version, "query", None)

        kwargs = mock_run.call_args.kwargs
        self.assertEqual(kwargs["version_meta"]["capability_type"], "chart_qc")
        self.assertEqual(kwargs["version_meta"]["applicable_review_type"], "chart_qc_case_review")
        self.assertEqual(
            kwargs["version_meta"]["authoring_bundle"]["section_schema"]["schema_id"],
            "inpatient_cn_base_v1",
        )
        self.assertEqual(
            kwargs["version_meta"]["authoring_bundle"]["facts_contract"]["contract_id"],
            "chart_qc_inpatient_v1",
        )
        self.assertEqual(
            kwargs["version_meta"]["authoring_bundle"]["report_template"]["template_id"],
            "chart_qc_inpatient_v1",
        )

    @patch("app.services.document_rule_citation_service.load_rule_citation_registry_from_db")
    @patch("app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent")
    def test_execute_deep_agent_narrows_citations_with_explicit_rule_scope(self, mock_run, mock_load_citations):
        from app.services.general_task_service import _execute_deep_agent

        mock_run.return_value = {"output": "ok", "artifacts": [], "warnings": []}
        mock_load_citations.return_value = {"规则0038": [{"doc_title": "chart_qc_rules.xlsx"}]}
        version = {
            "skill_version_id": "sv-chart-qc",
            "skill_id": "sk-chart-qc",
            "bundle_root_path": "/bundle/chart-qc",
            "logic_notes": "system",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "capability_type": "chart_qc",
            "applicable_review_type": "chart_qc_case_review",
            "agent_policy_json": json.dumps({"sandbox_image": "skill-runtime:latest", "max_steps": 8}),
        }

        _execute_deep_agent(
            "run-chart-qc",
            version,
            "query",
            None,
            conn=MagicMock(),
            runtime_options={"rule_scope": {"collection_ids": ["rc-1"], "rule_ids": ["rule-0038"]}},
        )

        mock_load_citations.assert_called_once()
        self.assertEqual(mock_load_citations.call_args.kwargs["collection_ids"], ["rc-1"])
        self.assertEqual(mock_load_citations.call_args.kwargs["rule_ids"], ["rule-0038"])
        kwargs = mock_run.call_args.kwargs
        self.assertEqual(
            kwargs["version_meta"]["resolved_rule_scope"]["requested_collection_ids"],
            ["rc-1"],
        )
        self.assertEqual(
            kwargs["version_meta"]["resolved_rule_scope"]["resolved_rule_ids"],
            ["rule-0038"],
        )

    @patch("app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent")
    def test_execute_deep_agent_passes_required_check_conditions_to_tool_runtime(self, mock_run):
        from app.services.general_task_service import _execute_deep_agent

        mock_run.return_value = {"output": "ok", "artifacts": [], "warnings": []}
        version = {
            "skill_version_id": "sv-ppi",
            "skill_id": "sk-ppi",
            "bundle_root_path": "/bundle/ppi",
            "logic_notes": "system",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "agent_policy_json": json.dumps({"sandbox_image": "skill-runtime:latest", "max_steps": 8}),
        }

        _execute_deep_agent(
            "run-ppi",
            version,
            "query",
            None,
            required_check_conditions={"multiple_drugs": True, "route": "oral"},
        )

        kwargs = mock_run.call_args.kwargs
        self.assertEqual(
            kwargs["version_meta"]["required_check_conditions"],
            {"multiple_drugs": True, "route": "oral"},
        )


    def test_persist_artifacts_moves_files(self):
        """Artifacts are moved from staged output to persistent storage."""
        from app.services.general_agent_runtime_service import _persist_artifacts

        tmpdir = tempfile.mkdtemp()
        try:
            staged_output = Path(tmpdir) / "staged" / "run-1" / "output"
            staged_output.mkdir(parents=True)
            persist_root = Path(tmpdir) / "persistent" / "artifacts"

            # Create a fake artifact in staged output
            (staged_output / "report.csv").write_text("a,b,c")

            artifacts = [{"name": "report.csv", "path": "report.csv", "size_bytes": 5}]

            with patch(f"{_AGENT_SVC}._get_artifacts_dir", return_value=persist_root):
                updated = _persist_artifacts("run-1", staged_output, artifacts)

            # File moved to persistent location
            self.assertEqual(len(updated), 1)
            self.assertIn("stored_path", updated[0])
            persist_path = Path(updated[0]["stored_path"])
            self.assertTrue(persist_path.exists())
            self.assertEqual(persist_path.read_text(), "a,b,c")

            # Original no longer exists
            self.assertFalse((staged_output / "report.csv").exists())
        finally:
            shutil.rmtree(tmpdir)

    def test_persist_artifacts_skips_text_disguised_as_pptx(self):
        from app.services.general_agent_runtime_service import _persist_artifacts

        tmpdir = tempfile.mkdtemp()
        try:
            staged_output = Path(tmpdir) / "staged" / "run-1" / "output"
            staged_output.mkdir(parents=True)
            persist_root = Path(tmpdir) / "persistent" / "artifacts"
            (staged_output / "deck.pptx").write_text("not a real pptx", encoding="utf-8")

            artifacts = [{"name": "deck.pptx", "path": "deck.pptx", "size_bytes": 15}]

            with patch(f"{_AGENT_SVC}._get_artifacts_dir", return_value=persist_root):
                updated = _persist_artifacts("run-1", staged_output, artifacts)

            self.assertEqual(updated, [])
            self.assertTrue((staged_output / "deck.pptx").exists())
            self.assertFalse((persist_root / "run-1" / "deck.pptx").exists())
        finally:
            shutil.rmtree(tmpdir)


# ─── 9. Preflight and revalidate ─────────────────────────────────────


class TestPreflight(unittest.TestCase):

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_image_not_found(self, mock_exec, mock_subprocess):
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.return_value = MagicMock(returncode=1)

        version = {
            "agent_policy_json": json.dumps({
                "allow_code_execution": True,
                "max_steps": 12,
                "sandbox_image": "nonexistent:latest",
            }),
        }
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "failed")
        self.assertIn("not found", error)

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_missing_policy_fields(self, mock_exec, mock_subprocess):
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.return_value = MagicMock(returncode=0)

        version = {
            "agent_policy_json": json.dumps({"allow_code_execution": True}),
        }
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "failed")
        self.assertIn("missing fields", error)

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_success(self, mock_exec, mock_subprocess):
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.return_value = MagicMock(returncode=0)

        version = {
            "agent_policy_json": json.dumps({
                "allow_code_execution": True,
                "max_steps": 12,
                "sandbox_image": "skill-runtime:latest",
            }),
        }
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "ready")
        self.assertIsNone(error)

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_tool_runtime_does_not_require_allow_code_execution(self, mock_exec, mock_subprocess):
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.return_value = MagicMock(returncode=0)

        with tempfile.TemporaryDirectory() as bundle_root:
            version = {
                "execution_protocol": "tool_runtime_v1",
                "bundle_root_path": bundle_root,
                "agent_policy_json": json.dumps({
                    "max_steps": 12,
                    "sandbox_image": "skill-runtime:latest",
                }),
            }
            status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "ready")
        self.assertIsNone(error)

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_tool_runtime_requires_bundle_root(self, mock_exec, mock_subprocess):
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.return_value = MagicMock(returncode=0)

        version = {
            "execution_protocol": "tool_runtime_v1",
            "agent_policy_json": json.dumps({
                "max_steps": 12,
                "sandbox_image": "skill-runtime:latest",
            }),
        }
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "failed")
        self.assertIn("bundle_root_path", error)

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_no_policy(self, mock_exec, mock_subprocess):
        from app.services.skill_service import _run_deep_agent_preflight

        version = {"agent_policy_json": None}
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "failed")
        self.assertIn("required", error)

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_revalidate_success(self, mock_exec, mock_subprocess, mock_fetch):
        from app.services.skill_service import revalidate_version

        mock_fetch.return_value = {
            "skill_version_id": "vid-1",
            "skill_id": "sk-1",
            "runtime_mode": "deep_agent",
            "agent_policy_json": json.dumps({
                "allow_code_execution": True,
                "max_steps": 12,
                "sandbox_image": "skill-runtime:latest",
            }),
        }
        mock_subprocess.return_value = MagicMock(returncode=0)

        result = revalidate_version(MagicMock(), "sk-1", "vid-1")
        self.assertEqual(result["runtime_status"], "ready")

    @patch(f"{_SKILL_SVC}.fetch_one")
    def test_revalidate_not_deep_agent_rejected(self, mock_fetch):
        from app.services.skill_service import revalidate_version

        mock_fetch.return_value = {
            "skill_version_id": "vid-1",
            "runtime_mode": "default",
        }
        with self.assertRaises(ValueError) as ctx:
            revalidate_version(MagicMock(), "sk-1", "vid-1")
        self.assertIn("deep_agent", str(ctx.exception))


class _FakeToolRuntimeSession:

    def __init__(self, files: dict[str, str] | None = None):
        self.files = dict(files or {})
        self.read_calls: list[tuple[str, int, int]] = []
        self.write_calls: list[tuple[str, str, bool]] = []
        self.command_calls: list[tuple[str, int]] = []
        self.last_stdout_was_truncated = False
        self.backend_name = "docker"
        self.start_ms = 0

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None

    def read_text_file(self, runtime_path: str, max_chars: int = 12000, offset: int = 0):
        self.read_calls.append((runtime_path, max_chars, offset))
        if runtime_path not in self.files:
            return False, f"file not found: {runtime_path}"
        data = self.files[runtime_path]
        return True, data[offset:offset + max_chars]

    def write_text_file(self, runtime_path: str, content: str, *, append: bool = False):
        self.write_calls.append((runtime_path, content, append))
        if append:
            self.files[runtime_path] = self.files.get(runtime_path, "") + content
        else:
            self.files[runtime_path] = content
        return True, ""

    def copy_from_runtime(self, container_path: str, host_path: str) -> bool:
        if container_path not in self.files:
            return False
        Path(host_path).write_text(self.files[container_path], encoding="utf-8")
        return True

    def list_directory(self, runtime_path: str, *, recursive: bool = False, max_entries: int = 200):
        base = runtime_path.rstrip("/") or "/"
        if base not in {"/skill", "/input", "/work", "/output", "/tmp"}:
            return False, [], f"path not found: {runtime_path}"
        prefix = base + "/"
        items: list[dict[str, str]] = []
        seen_dirs: set[str] = set()
        for runtime_file in sorted(self.files.keys()):
            if not runtime_file.startswith(prefix):
                continue
            relative = runtime_file[len(prefix):]
            if not relative:
                continue
            parts = relative.split("/")
            if recursive:
                for depth in range(1, len(parts)):
                    dir_rel = "/".join(parts[:depth])
                    if dir_rel not in seen_dirs:
                        seen_dirs.add(dir_rel)
                        items.append({"path": dir_rel, "type": "dir"})
                items.append({"path": relative, "type": "file"})
            else:
                entry_rel = parts[0]
                if len(parts) > 1:
                    if entry_rel in seen_dirs:
                        continue
                    seen_dirs.add(entry_rel)
                    items.append({"path": entry_rel, "type": "dir"})
                else:
                    items.append({"path": entry_rel, "type": "file"})
            if len(items) >= max_entries:
                break
        return True, items[:max_entries], ""

    def execute_command(self, command: str, timeout: int = 30):
        self.command_calls.append((command, timeout))
        return 0, "", ""

    def offload_last_stdout(self, sandbox_path: str) -> bool:
        return False

    def collect_output_artifacts(self, host_output_dir: str):
        output_root = Path(host_output_dir)
        output_root.mkdir(parents=True, exist_ok=True)
        artifacts = []
        for runtime_path, content in self.files.items():
            if not runtime_path.startswith("/output/"):
                continue
            rel = runtime_path[len("/output/"):]
            dest = output_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
            artifacts.append(
                {
                    "name": dest.name,
                    "path": rel,
                    "size_bytes": dest.stat().st_size,
                }
            )
        return artifacts


class _NoCancelHostConn:
    def execute(self, *_args, **_kwargs):
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        # Default Agent KB scope resolver reads readable docs via fetch_all;
        # an empty result maps to no_readable_kb, which these prompt/citation
        # tests are agnostic to (they mock the search tool builder).
        return []


class _CancelledHostConn:
    def execute(self, *_args, **_kwargs):
        return self

    def fetchone(self):
        return {"status": "cancelled", "cancel_requested_at": "2026-06-26T00:00:00Z"}

    def fetchall(self):
        return []


def _tool_call(name: str, arguments: dict, *, call_id: str | None = None) -> dict:
    return {
        "id": call_id or f"call-{name}",
        "function": {
            "name": name,
            "arguments": json.dumps(arguments, ensure_ascii=False),
        },
    }


def _tool_runtime_tools_json(*tools: str) -> str:
    return json.dumps(
        {"schema_version": "tool_runtime_tools_v1", "enabled_tools": list(tools)},
        ensure_ascii=False,
    )


def _search_kb_builder_with_audit(audit_event: dict, payload: dict):
    from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult

    def _build_executor(_run_ctx, dispatch_ctx):
        def _executor(_args):
            dispatch_ctx.kb_search_audit.append(audit_event)
            return ToolDispatchResult(payload)

        return _executor

    return ToolBuilder(
        schema={"type": "function", "function": {"name": "search_skill_kb"}},
        build_executor=_build_executor,
    )


def _synthetic_case_context_snapshot() -> dict:
    return {
        "schema_version": "case_context_snapshot_v1",
        "source": "synthetic_eval",
        "case_id": "synthetic-case-1",
        "case_version": 1,
        "patient_context": {"age": 72},
        "patient_facts": {"medication": "omeprazole"},
        "clinical_facts": {"diagnosis": "gerd"},
        "documents": [{"doc_id": "doc-1", "title": "synthetic summary"}],
        "warnings": [],
    }


class TestToolRuntimeRunner(unittest.TestCase):
    def setUp(self):
        # This suite supplies fake sessions: backend discovery must be equally
        # synthetic, independent of the developer's Docker/Colima state.
        backend = patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker")
        backend.start()
        self.addCleanup(backend.stop)

    def test_structured_capability_target_prompt_distinguishes_requested_and_default(self):
        from app.services.deep_agent_tool_runtime_service import _append_capability_target_prompt

        requested = _append_capability_target_prompt(
            "base",
            {
                "source": "requested",
                "skill_id": "skill-exact",
                "skill_name": "Exact Capability",
                "description": "Create the selected artifact.",
            },
        )
        preferred = _append_capability_target_prompt(
            "base",
            {
                "source": "default",
                "skill_id": "skill-preferred",
                "skill_name": "Preferred Capability",
                "description": "Use only when semantically relevant.",
            },
        )

        self.assertIn('"skill_id": "skill-exact"', requested)
        self.assertIn("一次性硬绑定", requested)
        self.assertIn('"skill_id": "skill-preferred"', preferred)
        self.assertIn("不是强制路由", preferred)


    def test_tool_runtime_prompt_lists_bundle_root_files(self):
        from app.services.deep_agent_tool_runtime_service import (
            _build_bundle_file_hints,
            _build_relative_path_hints,
            _resolve_bundle_root_path,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "viewport-base.css").write_text("body {}", encoding="utf-8")
            scripts_dir = root / "scripts"
            scripts_dir.mkdir()
            (scripts_dir / "extract-pptx.py").write_text("print('ok')", encoding="utf-8")

            hints = _build_bundle_file_hints({"bundle_root_path": str(root)})
            rel_hints = _build_relative_path_hints({"bundle_root_path": str(root)})

        self.assertIn("/skill/viewport-base.css", hints)
        self.assertIn("/skill/scripts/extract-pptx.py", hints)
        self.assertIn("`viewport-base.css` 表示 `/skill/viewport-base.css`", rel_hints)
        self.assertEqual(_resolve_bundle_root_path(str(root)), str(root))

    def test_bundle_root_resolution_prefers_existing_repo_storage_path(self):
        from app.services.deep_agent_tool_runtime_service import (
            _build_bundle_file_hints,
            _resolve_bundle_root_path,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "repo" / "storage" / "skill-templates" / "ppi-agentic"
            references = root / "references"
            references.mkdir(parents=True)
            (root / "SKILL.md").write_text("skill", encoding="utf-8")
            (references / "output_contract.md").write_text("contract", encoding="utf-8")

            resolved = _resolve_bundle_root_path(str(root))
            hints = _build_bundle_file_hints({"bundle_root_path": str(root)})

        self.assertEqual(resolved, str(root))
        self.assertIn("/skill/SKILL.md", hints)
        self.assertIn("/skill/references/output_contract.md", hints)

    def test_tool_runtime_progress_display_summarizes_ppi_parser_without_raw_paths(self):
        from app.services.deep_agent_tool_runtime_service import _tool_runtime_event_display_payload

        display = _tool_runtime_event_display_payload(
            _progress_display_tool_set(),
            "execute_command",
            {
                "command": (
                    "python3 /skill/scripts/parse_ppi_prescriptions.py "
                    "--input /input/2026第一季度PPI处方点评表-上传.xlsx "
                    "--output /output/result.json"
                )
            },
        )

        self.assertEqual(display["display_title"], "解析 PPI 处方表")
        self.assertEqual(display["display_summary"], "2026第一季度PPI处方点评表-上传.xlsx → result.json")
        self.assertNotIn("/input", json.dumps(display, ensure_ascii=False))
        self.assertNotIn("/output", json.dumps(display, ensure_ascii=False))
        self.assertNotIn("parse_ppi_prescriptions.py", json.dumps(display, ensure_ascii=False))

    def test_tool_runtime_progress_display_adds_completion_suffix(self):
        from app.services.deep_agent_tool_runtime_service import _tool_runtime_event_display_payload

        display = _tool_runtime_event_display_payload(
            _progress_display_tool_set(),
            "execute_command",
            {
                "command": (
                    "python3 /skill/scripts/parse_ppi_prescriptions.py "
                    "--input /input/source.xlsx --output /output/result.json"
                )
            },
            {"ok": True},
            suffix="完成",
        )

        self.assertEqual(display["display_title"], "解析 PPI 处方表完成")
        self.assertEqual(display["display_summary"], "source.xlsx → result.json")

    def test_tool_runtime_progress_display_summarizes_read_file_chunk(self):
        from app.services.deep_agent_tool_runtime_service import _tool_runtime_event_display_payload

        display = _tool_runtime_event_display_payload(
            _progress_display_tool_set(),
            "read_file",
            {"path": "/output/result.json", "offset": 3000, "max_chars": 2000},
            {"ok": True, "path": "/output/result.json", "content": "abc"},
        )

        self.assertEqual(display["display_title"], "读取文件")
        self.assertEqual(display["display_summary"], "result.json · 从第 3000 字符继续读取 · 最多 2000 字符 · 已读取 3 字符")
        self.assertNotIn("/output", json.dumps(display, ensure_ascii=False))

    def test_tool_runtime_progress_display_summarizes_list_skills_count(self):
        from app.services.deep_agent_tool_runtime_service import _tool_runtime_event_display_payload

        display = _tool_runtime_event_display_payload(
            _progress_display_tool_set(),
            "list_skills",
            {"keyword": "医保"},
            {"ok": True, "total": 3},
            suffix="完成",
        )

        self.assertEqual(display["display_title"], "已找到可用能力")
        self.assertEqual(display["display_summary"], "找到 3 个可用能力")

    def test_tool_runtime_progress_display_summarizes_list_skills_repeat_guard(self):
        from app.services.deep_agent_tool_runtime_service import _tool_runtime_event_display_payload

        display = _tool_runtime_event_display_payload(
            _progress_display_tool_set(),
            "list_skills",
            {},
            {
                "ok": False,
                "code": "list_skills_repeat_limit",
                "display_summary": "请从已有候选中选择",
            },
            suffix="失败",
        )

        self.assertEqual(display["display_title"], "已找到候选能力")
        self.assertEqual(display["display_summary"], "请从已有候选中选择")

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_llm_calls_include_general_run_source_context(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for direct answers")
            mock_call_llm.return_value = {"content": "done", "tool_calls": []}

            result = run_tool_runtime_agent(
                run_id="run-tool-runtime-attribution",
                system_prompt="system",
                user_input="answer",
                bound_files=[],
                agent_policy={"max_steps": 300},
                version_meta={"bundle_root_path": "/bundle"},
            )

        self.assertEqual(result["output"], "done")
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertNotIn("execution_budget_shadow", result["trace"])
        self.assertIsNone(result["sandbox_session_id"])
        self.assertEqual(mock_call_llm.call_count, 1)
        mock_create_session.assert_not_called()
        self.assertEqual(
            mock_call_llm.call_args.kwargs["source_context"],
            {
                "source_kind": "general_run",
                "source_id": "run-tool-runtime-attribution",
                "general_run_id": "run-tool-runtime-attribution",
                "run_id": "run-tool-runtime-attribution",
            },
        )

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_discovery_is_delivered_next_round_and_blocks_same_batch_write(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
            DEFAULT_AGENT_VERSION_ID,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        candidate = _inline_artifact_capability_projection(
            "skill-1",
            name="Capability One",
            description="Create an artifact",
            version_id="version-1",
            can_auto_select=True,
        )
        mock_library.return_value = {"items": [candidate], "total": 1, "page": 1, "page_size": 20}
        observed_messages: list[list[dict]] = []

        def llm_side_effect(messages, _tools, **_kwargs):
            observed_messages.append(deepcopy(messages))
            if len(observed_messages) == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("list_skills", {"keyword": "artifact"}, call_id="call-list"),
                        _tool_call("write_file", {"path": "/output/result.txt", "content": "unsafe"}, call_id="call-same-write"),
                    ],
                }
            if len(observed_messages) == 2:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("write_file", {"path": "/output/result.txt", "content": "safe"}, call_id="call-next-write"),
                    ],
                }
            return {"content": "done", "tool_calls": []}

        mock_call_llm.side_effect = llm_side_effect
        session = _FakeToolRuntimeSession()
        mock_create_session.return_value = session

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-delivery",
                system_prompt="system",
                user_input="create an artifact",
                bound_files=[],
                agent_policy={"max_steps": 6, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-delivery",
                    user_id="member-1",
                    role="member",
                ),
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "请选择一个能力继续。")
        previews = [
            step.get("result_preview", "")
            for step in result["trace"]["steps"]
        ]
        self.assertTrue(any("capability_discovery_required" in preview for preview in previews))
        self.assertEqual(session.write_calls, [])
        self.assertFalse(mock_create_session.called)
        selection_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") == "capability_selection_required"
        ]
        self.assertEqual([step["candidate_ids"] for step in selection_steps], [["skill-1"]])
        second_round_history = observed_messages[1]
        self.assertTrue(any(message.get("role") == "tool" and "capability_discovery_required" in str(message.get("content")) for message in second_round_history))

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_first_empty_discovery_blocks_native_artifact_build(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        """Runtime control for parent 84a6c43a: an empty keyword must not license a build."""
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
            DEFAULT_AGENT_VERSION_ID,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        mock_library.return_value = {"items": [], "total": 0, "page": 1, "page_size": 20}
        rounds: list[int] = []

        def llm_side_effect(_messages, _tools, **_kwargs):
            rounds.append(len(rounds) + 1)
            if len(rounds) == 1:
                return {
                    "content": "",
                    "tool_calls": [_tool_call("list_skills", {"keyword": "PPT制作"}, call_id="call-list")],
                }
            if len(rounds) == 2:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "write_file",
                            {"path": "/output/summer-introduction.pptx", "content": "deck"},
                            call_id="call-native-build",
                        )
                    ],
                }
            return {"content": "我需要先确认可用能力。", "tool_calls": []}

        mock_call_llm.side_effect = llm_side_effect
        session = _FakeToolRuntimeSession()
        mock_create_session.return_value = session

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-empty-discovery",
                system_prompt="system",
                user_input="帮我做一个PPT",
                bound_files=[],
                agent_policy={"max_steps": 6, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-empty-discovery",
                    user_id="member-1",
                    role="member",
                ),
                host_conn=_NoCancelHostConn(),
            )

        previews = [str(step.get("result_preview") or "") for step in result["trace"]["steps"]]
        self.assertTrue(any("capability_discovery_empty" in preview for preview in previews))
        self.assertTrue(any("capability_discovery_required" in preview for preview in previews))
        # The parent never wrote the deck and produced no artifact of its own.
        self.assertEqual(session.write_calls, [])
        self.assertEqual(result["artifacts"], [])
        self.assertEqual(result["output"], "我需要先确认可用能力。")

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_truncated_discovery_refines_into_cta_without_error_progress(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        """Broad query truncated → focused query → CTA is one control flow, not a failure."""
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
            DEFAULT_AGENT_VERSION_ID,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        focused_ids = [f"skill-{index}" for index in range(1, 7)]

        def candidate(skill_id: str) -> dict:
            return _inline_artifact_capability_projection(
                skill_id,
                name=f"Capability {skill_id}",
                can_auto_select=skill_id == "skill-3",
            )

        focused_items = [candidate(skill_id) for skill_id in focused_ids]

        def library_side_effect(_conn, **kwargs):
            query = kwargs.get("query")
            if query == "PPT":
                # Over the 20-candidate discovery ceiling: incomplete, not broken.
                return {
                    "items": [candidate(f"wide-{index}") for index in range(20)],
                    "total": 25,
                    "page": 1,
                    "page_size": 20,
                }
            # Focused query, and the order-preserving revalidation projection.
            return {"items": focused_items, "total": len(focused_items), "page": 1, "page_size": 20}

        mock_library.side_effect = library_side_effect
        rounds: list[int] = []

        def llm_side_effect(_messages, _tools, **_kwargs):
            rounds.append(len(rounds) + 1)
            if len(rounds) == 1:
                return {"content": "", "tool_calls": [_tool_call("list_skills", {"keyword": "PPT"}, call_id="call-wide")]}
            if len(rounds) == 2:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("list_skills", {"keyword": "PPT 演示文稿"}, call_id="call-focused"),
                    ],
                }
            if len(rounds) == 3:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("run_skill", {"skill_id": "skill-3", "input_text": "make a deck"}, call_id="call-run"),
                    ],
                }
            raise AssertionError("host CTA must end the turn without another model round")

        mock_call_llm.side_effect = llm_side_effect
        mock_create_session.side_effect = AssertionError("discovery refinement must not start sandbox")
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-truncated-refinement",
                system_prompt="system",
                user_input="帮我做一个 PPT",
                bound_files=[],
                agent_policy={"max_steps": 6, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-truncated-refinement",
                    user_id="member-1",
                    role="member",
                ),
                progress_callback=events.append,
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(len(rounds), 3)
        self.assertEqual(result["output"], "请选择一个能力继续。")

        cta_indexes = [
            index for index, event in enumerate(events)
            if event["event_type"] == "capability_selection_required"
        ]
        self.assertEqual(len(cta_indexes), 1)
        before_cta = events[: cta_indexes[0]]

        # The truncated round is a running control event, never an error.
        refinement = [
            event for event in before_cta
            if event["event_type"] == "capability_discovery_refinement"
        ]
        self.assertEqual(len(refinement), 1)
        self.assertEqual(refinement[0]["status"], "running")
        self.assertEqual(refinement[0]["payload"]["code"], "capability_discovery_truncated")
        self.assertTrue(refinement[0]["payload"]["control_transfer"])
        self.assertEqual(refinement[0]["payload"]["budget"]["list_skills_calls"], 1)
        self.assertEqual(refinement[0]["payload"]["budget"]["max_list_skills_calls"], 2)

        self.assertEqual([event for event in before_cta if event["status"] == "error"], [])
        self.assertEqual(
            [event for event in before_cta if event["event_type"] == "tool_call_failed"], []
        )

        # No sandbox, task, file, child run or artifact side effect happened.
        mock_create_session.assert_not_called()
        forbidden_prefixes = ("sandbox", "task_", "child_skill", "artifact")
        self.assertEqual(
            [
                event["event_type"] for event in events
                if event["event_type"].startswith(forbidden_prefixes)
            ],
            [],
        )
        self.assertEqual(result["artifacts"], [])

        truncated_steps = [
            step for step in result["trace"]["steps"]
            if step.get("capability_discovery_refinement_pending")
        ]
        self.assertEqual(len(truncated_steps), 1)
        self.assertEqual(truncated_steps[0]["tool"], "list_skills")
        self.assertNotIn("status", truncated_steps[0])

        selection_events = [
            event for event in events if event["event_type"] == "capability_selection_required"
        ]
        self.assertEqual(
            [item["skill_id"] for item in selection_events[0]["payload"]["selection"]["candidates"]],
            focused_ids,
        )

    def test_discovery_refinement_is_pending_only_while_a_query_remains(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _discovery_refinement_pending

        def payload(code: str, used: int, allowed: int) -> dict:
            return {
                "ok": False,
                "code": code,
                "budget": {"list_skills_calls": used, "max_list_skills_calls": allowed},
            }

        for code in ("capability_discovery_truncated", "capability_discovery_empty"):
            self.assertTrue(_discovery_refinement_pending(payload(code, 1, 2)), code)
            # Budget spent: the same code is a real failure again.
            self.assertFalse(_discovery_refinement_pending(payload(code, 2, 2)), code)
        # A repeat guard or a real query exception is never a refinement request.
        self.assertFalse(_discovery_refinement_pending(payload("list_skills_repeat_limit", 1, 2)))
        self.assertFalse(_discovery_refinement_pending({"ok": False, "error": "查询技能失败: RuntimeError"}))
        self.assertFalse(
            _discovery_refinement_pending({"ok": True, "code": "capability_discovery_truncated"})
        )
        self.assertFalse(_discovery_refinement_pending({"ok": False, "code": "capability_discovery_empty"}))

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_discovery_guard_defers_task_and_file_tools_without_error_progress(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        """Staging a task or listing files before discovery is deferred, not failed."""
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
            DEFAULT_AGENT_VERSION_ID,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        mock_library.return_value = {"items": [], "total": 0, "page": 1, "page_size": 20}
        rounds: list[int] = []

        def llm_side_effect(_messages, _tools, **_kwargs):
            rounds.append(len(rounds) + 1)
            if len(rounds) == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("task_create", {"subject": "做一份报告", "description": "先规划"}, call_id="call-task"),
                        _tool_call("list_files", {"path": "/work"}, call_id="call-list-files"),
                    ],
                }
            return {"content": "我需要先确认可用能力。", "tool_calls": []}

        mock_call_llm.side_effect = llm_side_effect
        mock_create_session.side_effect = AssertionError("discovery guard must not start sandbox")
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-discovery-guard",
                system_prompt="system",
                user_input="帮我做一份报告",
                bound_files=[],
                agent_policy={
                    "max_steps": 6,
                    "orchestration_tools_enabled": True,
                    "task_tools_enabled": True,
                },
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-discovery-guard",
                    user_id="member-1",
                    role="member",
                ),
                progress_callback=events.append,
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "我需要先确认可用能力。")

        # Neither tool ran: no task record, no sandbox.
        self.assertEqual(result["trace"].get("tasks", []), [])
        self.assertIs(result["trace"]["sandbox_started"], False)
        mock_create_session.assert_not_called()

        guarded_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") in {"task_create", "list_files"}
        ]
        self.assertEqual([step["tool"] for step in guarded_steps], ["task_create", "list_files"])
        for step in guarded_steps:
            self.assertTrue(step["capability_discovery_diverted"], step["tool"])
            self.assertIn("capability_discovery_required", str(step.get("result_preview") or ""))
            self.assertNotIn("status", step)

        # The guard is a running control event, never a tool failure.
        guard_events = [
            event for event in events if event["event_type"] == "capability_discovery_required"
        ]
        self.assertEqual([event["status"] for event in guard_events], ["running", "running"])
        self.assertEqual(
            [event["payload"]["tool"] for event in guard_events], ["task_create", "list_files"]
        )
        self.assertEqual([event for event in events if event["status"] == "error"], [])
        self.assertEqual(
            [event for event in events if event["event_type"] == "tool_call_failed"], []
        )
        self.assertEqual(
            [event for event in events if event["event_type"].startswith("agent_task_")], []
        )

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_delivered_discovery_still_defers_task_and_sandbox_tools_until_selection(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        """Reproduces the observed PPT turn: 6 candidates delivered, then the model
        stages work anyway. Delivery is not a decision, so nothing may execute
        before the user picks: no task record, no sandbox, no child, no artifact.
        """
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
            DEFAULT_AGENT_VERSION_ID,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        candidate_ids = [f"ppt-skill-{index}" for index in range(1, 7)]

        def candidate(skill_id: str) -> dict:
            return _inline_artifact_capability_projection(
                skill_id,
                name=f"PPT {skill_id}",
            )

        items = [candidate(skill_id) for skill_id in candidate_ids]
        mock_library.return_value = {
            "items": items,
            "total": len(items),
            "page": 1,
            "page_size": 20,
        }
        rounds: list[int] = []

        def llm_side_effect(_messages, _tools, **_kwargs):
            rounds.append(len(rounds) + 1)
            if len(rounds) == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("list_skills", {"keyword": "PPT 演示文稿"}, call_id="call-list-skills"),
                    ],
                }
            if len(rounds) == 2:
                # Discovery is delivered in this round; the model starts working
                # instead of committing an execution path.
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("task_create", {"subject": "做 PPT", "description": "先规划"}, call_id="call-task-create"),
                        _tool_call("task_update", {"task_id": "task-1", "status": "in_progress"}, call_id="call-task-update"),
                        _tool_call("list_files", {"path": "/work"}, call_id="call-list-files"),
                    ],
                }
            if len(rounds) == 3:
                return {"content": "我先整理一下要点。", "tool_calls": []}
            raise AssertionError("host CTA must end the turn without another model round")

        mock_call_llm.side_effect = llm_side_effect
        mock_create_session.side_effect = AssertionError(
            "no sandbox may start before the user selects a capability"
        )
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-delivered-guard",
                system_prompt="system",
                user_input="把刚才的答案做成 PPT",
                bound_files=[],
                agent_policy={
                    "max_steps": 6,
                    "orchestration_tools_enabled": True,
                    "task_tools_enabled": True,
                },
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-delivered-guard",
                    user_id="member-1",
                    role="member",
                ),
                progress_callback=events.append,
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(len(rounds), 3)
        self.assertEqual(result["output"], "请选择一个能力继续。")

        cta_indexes = [
            index for index, event in enumerate(events)
            if event["event_type"] == "capability_selection_required"
        ]
        self.assertEqual(len(cta_indexes), 1)
        self.assertEqual(
            [
                item["skill_id"]
                for item in events[cta_indexes[0]]["payload"]["selection"]["candidates"]
            ],
            candidate_ids,
        )

        # Zero task record, zero sandbox, zero child run, zero artifact before
        # the CTA — the whole point of the completion condition.
        self.assertEqual(result["trace"].get("tasks", []), [])
        self.assertIs(result["trace"]["sandbox_started"], False)
        mock_create_session.assert_not_called()
        self.assertEqual(result["artifacts"], [])
        before_cta = events[: cta_indexes[0]]
        self.assertEqual(
            [
                event["event_type"] for event in before_cta
                if event["event_type"].startswith(("sandbox", "agent_task_", "child_skill", "artifact"))
            ],
            [],
        )

        guarded_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") in {"task_create", "task_update", "list_files"}
        ]
        self.assertEqual(
            [step["tool"] for step in guarded_steps],
            ["task_create", "task_update", "list_files"],
        )
        for step in guarded_steps:
            self.assertTrue(step["capability_discovery_diverted"], step["tool"])
            self.assertIn("capability_discovery_required", str(step.get("result_preview") or ""))
            self.assertNotIn("status", step)

        # Diversion after delivery is still running/info on the same bounded
        # capability-decision budget, never a tool failure.
        guard_events = [
            event for event in events if event["event_type"] == "capability_discovery_required"
        ]
        self.assertEqual([event["status"] for event in guard_events], ["running"] * 3)
        self.assertEqual(
            [event["payload"]["tool"] for event in guard_events],
            ["task_create", "task_update", "list_files"],
        )
        self.assertEqual([event for event in events if event["status"] == "error"], [])
        self.assertEqual(
            [event for event in events if event["event_type"] == "tool_call_failed"], []
        )
        self.assertIn("capability_decision_host_recovery", result["warnings"])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_delivered_candidate_keeps_native_task_and_sandbox_tools_closed(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        """A delivered candidate must be resolved by the user or Skill route;
        native execution cannot silently replace it."""
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
            DEFAULT_AGENT_VERSION_ID,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        candidate = _inline_artifact_capability_projection(
            "skill-1",
            name="Capability One",
            description="Create an artifact",
            version_id="version-1",
        )
        mock_library.return_value = {"items": [candidate], "total": 1, "page": 1, "page_size": 20}
        rounds: list[int] = []

        def llm_side_effect(_messages, _tools, **_kwargs):
            rounds.append(len(rounds) + 1)
            if len(rounds) == 1:
                return {
                    "content": "",
                    "tool_calls": [_tool_call("list_skills", {"keyword": "报告"}, call_id="call-list")],
                }
            if len(rounds) == 2:
                # Delivered, but nothing decided yet: deferred.
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("task_create", {"subject": "写报告", "description": "规划"}, call_id="call-task-early"),
                    ],
                }
            if len(rounds) == 3:
                # The model tries to bypass the delivered candidate. The host
                # must keep native execution closed and return the selection CTA.
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("write_file", {"path": "/output/result.txt", "content": "report"}, call_id="call-write"),
                    ],
                }
            if len(rounds) == 4:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("task_create", {"subject": "写报告", "description": "规划"}, call_id="call-task-late"),
                        _tool_call("list_files", {"path": "/output"}, call_id="call-list-files"),
                    ],
                }
            return {"content": "done", "tool_calls": []}

        mock_call_llm.side_effect = llm_side_effect
        session = _FakeToolRuntimeSession()
        mock_create_session.return_value = session
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-native-commit",
                system_prompt="system",
                user_input="帮我写一份报告",
                bound_files=[],
                agent_policy={
                    "max_steps": 8,
                    "orchestration_tools_enabled": True,
                    "task_tools_enabled": True,
                },
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-native-commit",
                    user_id="member-1",
                    role="member",
                ),
                progress_callback=events.append,
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "请选择一个能力继续。")
        self.assertEqual(session.write_calls, [])
        self.assertFalse(mock_create_session.called)

        diverted = [
            step for step in result["trace"]["steps"]
            if step.get("capability_discovery_diverted")
        ]
        self.assertEqual([step["tool"] for step in diverted], ["task_create", "write_file"])
        self.assertEqual(result["trace"].get("tasks", []), [])
        selection_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") == "capability_selection_required"
        ]
        self.assertEqual([step["candidate_ids"] for step in selection_steps], [["skill-1"]])
        self.assertEqual(
            [event for event in events if event["event_type"] == "tool_call_failed"], []
        )

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_implicit_run_skill_on_six_candidates_emits_host_cta_without_child(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID
        from app.services.tool_runtime.run_tool_context import RunToolContext

        ids = [f"skill-{index}" for index in range(1, 7)]

        def candidate(skill_id: str) -> dict:
            return _inline_artifact_capability_projection(
                skill_id,
                name=f"Capability {skill_id}",
                # Exactly one auto-fit, the shape that used to execute directly.
                can_auto_select=skill_id == "skill-3",
            )

        mock_library.return_value = {
            "items": [candidate(skill_id) for skill_id in ids],
            "total": len(ids),
            "page": 1,
            "page_size": 20,
        }
        rounds: list[int] = []

        def llm_side_effect(_messages, tools, **_kwargs):
            rounds.append(len(rounds) + 1)
            if len(rounds) == 1:
                return {"content": "", "tool_calls": [_tool_call("list_skills", {"keyword": "ppt"}, call_id="call-list")]}
            if len(rounds) == 2:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call("run_skill", {"skill_id": "skill-3", "input_text": "make a deck"}, call_id="call-run"),
                    ],
                }
            raise AssertionError("host CTA must end the turn without another model round")

        mock_call_llm.side_effect = llm_side_effect
        mock_create_session.side_effect = AssertionError("selection CTA must not start sandbox")
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-pre-dispatch",
                system_prompt="system",
                user_input="帮我做一个 PPT",
                bound_files=[],
                agent_policy={"max_steps": 6, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-pre-dispatch",
                    user_id="member-1",
                    role="member",
                ),
                progress_callback=events.append,
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(len(rounds), 2)
        self.assertEqual(result["output"], "请选择一个能力继续。")
        self.assertIn("capability_decision_host_pre_dispatch_selection", result["warnings"])

        selection_events = [
            event for event in events if event["event_type"] == "capability_selection_required"
        ]
        self.assertEqual(len(selection_events), 1)
        selection = selection_events[0]["payload"]["selection"]
        self.assertEqual(selection["reason"], "ambiguous")
        self.assertEqual([item["skill_id"] for item in selection["candidates"]], ids)
        self.assertEqual(
            selection_events[0]["payload"]["decision_source"],
            "host_pre_dispatch_multiple_candidates",
        )
        self.assertTrue(selection_events[0]["payload"]["model_action"])
        self.assertFalse([event for event in events if event["event_type"] == "child_skill_started"])

        selection_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") == "capability_selection_required"
        ]
        self.assertEqual(len(selection_steps), 1)
        self.assertEqual(selection_steps[0]["candidate_ids"], ids)
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_selection_terminal_locks_same_batch_and_allows_one_toolless_finalization(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID
        from app.services.tool_runtime.run_tool_context import RunToolContext

        def candidate(skill_id: str) -> dict:
            return _inline_artifact_capability_projection(
                skill_id,
                name=f"Capability {skill_id}",
                can_auto_select=True,
            )

        mock_library.return_value = {"items": [candidate("skill-1"), candidate("skill-2")], "total": 2, "page": 1, "page_size": 20}
        tools_by_round: list[list[dict]] = []
        messages_by_round: list[list[dict]] = []

        def llm_side_effect(_messages, tools, **_kwargs):
            messages_by_round.append(list(_messages))
            tools_by_round.append(list(tools))
            if len(tools_by_round) == 1:
                return {"content": "", "tool_calls": [_tool_call("list_skills", {"keyword": "candidate"}, call_id="call-list")]}
            if len(tools_by_round) == 2:
                return {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "request_skill_selection",
                            {
                                "skill_ids": ["skill-1", "skill-2"],
                                "reason": "ambiguous",
                                "content_source": {"kind": "request"},
                            },
                            call_id="call-select",
                        ),
                        _tool_call("write_file", {"path": "/output/unsafe.txt", "content": "unsafe"}, call_id="call-after-terminal"),
                    ],
                }
            return {
                "content": "请从候选能力中选择。",
                "tool_calls": [_tool_call("write_file", {"path": "/output/ignored.txt", "content": "ignored"})],
            }

        mock_call_llm.side_effect = llm_side_effect
        mock_create_session.side_effect = AssertionError("terminal selection must not start sandbox")

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-selection",
                system_prompt="system",
                user_input="choose a capability",
                bound_files=[],
                agent_policy={"max_steps": 6, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-selection",
                    user_id="member-1",
                    role="member",
                ),
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "请从候选能力中选择。")
        self.assertEqual(len(tools_by_round), 3)
        self.assertEqual(tools_by_round[2], [])
        self.assertTrue(any(
            message.get("role") == "system" and "Do not claim that you will or did execute native tools" in str(message.get("content"))
            for message in messages_by_round[2]
        ))
        previews = [str(step.get("result_preview") or "") for step in result["trace"]["steps"]]
        self.assertTrue(any("selection_required" in preview for preview in previews))
        self.assertTrue(any("capability_terminal_locked" in preview for preview in previews))
        submitted = [
            step for step in result["trace"]["steps"]
            if step.get("tool") == "skill_selection_submitted"
        ]
        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0]["submitted_subset_size"], 2)
        self.assertEqual(submitted[0]["full_candidate_size"], 2)
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_terminal_result_failure_cannot_be_laundered_into_success(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID
        from app.services.tool_runtime.run_tool_context import RunToolContext

        mock_library.return_value = {
            "items": [
                {
                    "skill_id": "unavailable-ppt",
                    "display": {"name": "Unavailable PPT", "description": "Not delegatable"},
                    "availability": {
                        "can_launch": True,
                        "can_auto_select": False,
                        "reason": None,
                        "auto_select_reason": "completion_contract_missing",
                        "can_delegate": False,
                        "delegate_reason": "completion_contract_missing",
                    },
                    "resolved_version_id": "legacy-ppt-version",
                    "execution_route": "child_run",
                    "preferred_entry_shell": None,
                    "launch_contract": {},
                    "output_object_types": ["file"],
                }
            ],
            "total": 1,
            "page": 1,
            "page_size": 10_000,
        }
        rounds: list[list[dict]] = []

        def llm_side_effect(_messages, tools, **_kwargs):
            rounds.append(list(tools))
            if len(rounds) == 1:
                return {"content": "", "tool_calls": [_tool_call("list_skills", {"keyword": "PPT"}, call_id="call-list-1")]}
            if len(rounds) == 2:
                return {"content": "", "tool_calls": [_tool_call("list_skills", {"keyword": "演示文稿"}, call_id="call-list-2")]}
            return {"content": "已完成。", "tool_calls": []}

        mock_call_llm.side_effect = llm_side_effect
        mock_create_session.side_effect = AssertionError("unavailable terminal must not start sandbox")

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            events: list[dict] = []
            result = run_tool_runtime_agent(
                run_id="run-terminal-result-failure",
                system_prompt="system",
                user_input="帮我做一个 PPT",
                bound_files=[],
                agent_policy={"max_steps": 6, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-terminal-result-failure",
                    user_id="member-1",
                    role="member",
                ),
                progress_callback=events.append,
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error_code"], "capability_execution_unavailable")
        self.assertIn("terminal_result_failed:capability_execution_unavailable", result["warnings"])
        self.assertIn("没有安全可用的启动方式", result["output"])
        self.assertEqual(len(rounds), 3)
        self.assertEqual(rounds[2], [])
        self.assertNotIn("completed", [event["event_type"] for event in events])
        self.assertTrue(any(event["event_type"] == "terminal_result_failed" for event in events))
        terminal = result["trace"]["terminal_result"]
        self.assertFalse(terminal["ok"])
        self.assertEqual(terminal["code"], "capability_execution_unavailable")
        self.assertTrue(terminal["terminal"])
        self.assertEqual(terminal["terminal_reason"], "capability_execution_unavailable")
        failure_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") == "terminal_result_failure"
        ]
        self.assertEqual(len(failure_steps), 1)
        self.assertIn("没有安全可用的启动方式", failure_steps[0]["display_summary"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_child_failure_is_observed_and_locks_native_side_effects(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID
        from app.services.tool_runtime.run_tool_context import RunToolContext

        child_conn = MagicMock(name="child_conn")
        failure_conn = MagicMock(name="failure_conn")
        child_cm = MagicMock()
        child_cm.__enter__.return_value = child_conn
        child_cm.__exit__.return_value = False
        failure_cm = MagicMock()
        failure_cm.__enter__.return_value = failure_conn
        failure_cm.__exit__.return_value = False
        child_row = {
            "skill_id": "ppt-skill",
            "skill_name": "PPT Skill",
            "version": {
                "skill_id": "ppt-skill",
                "skill_version_id": "ppt-version",
                "runtime_mode": "deep_agent",
                "runtime_status": "ready",
                # Delegation requires a host-verified v3 completion contract.
                "launch_contract_json": dict(V3_PPTX_LAUNCH_CONTRACT),
            },
        }
        requested_target = {
            "source": "requested",
            "skill_id": "ppt-skill",
            "skill_version_id": "ppt-version",
            "skill_name": "PPT Skill",
        }
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            # The child failure comes back as an observation, so the parent keeps
            # running: it may inspect and close out its tasks, but every native
            # side effect stays locked.
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call("task_create", {"subject": "生成 PPT"}, call_id="c1"),
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "write_file",
                            {"path": "/output/fallback.pptx", "content": "native redo"},
                            call_id="c2",
                        ),
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "task_update",
                            {"task_id": "1", "status": "completed"},
                            call_id="c3",
                        ),
                    ],
                },
                {"content": "子技能 PPT Skill 执行失败，未能生成文件。", "tool_calls": []},
            ]
            mock_create_session.return_value = _FakeToolRuntimeSession()
            with patch(
                "app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result",
                return_value=SimpleNamespace(row=child_row),
            ), patch(
                "app.services.tool_runtime.orchestration_tools._project_capabilities",
                return_value={"ppt-skill": _inline_ppt_capability_projection()},
            ), patch(
                "app.services.general_task_service.run_skill_sync",
                side_effect=RuntimeError("LLM returned empty response"),
            ), patch(
                "app.services.tool_runtime.orchestration_tools.get_conn",
                side_effect=[child_cm, failure_cm],
            ), patch(
                "app.services.tool_runtime.orchestration_tools.fetch_one",
                return_value={
                    "status": "failed",
                    "error_text": "LLM returned empty response",
                    "output_artifacts_json": "[]",
                },
            ):
                result = run_tool_runtime_agent(
                    run_id="run-default-agent-child-failure",
                    system_prompt="system",
                    user_input="create a presentation",
                    bound_files=[],
                    agent_policy={"max_steps": 6, "orchestration_tools_enabled": True, "task_tools_enabled": True},
                    version_meta={
                        "skill_id": DEFAULT_AGENT_SKILL_ID,
                        "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                        "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                        "bundle_root_path": "/bundle",
                    },
                    run_tool_context=RunToolContext.from_run(
                        run_id="run-default-agent-child-failure",
                        user_id="member-1",
                        role="member",
                        audit_source_context={
                            "execution_request": "create a presentation",
                            "structured_skill_target": requested_target,
                        },
                    ),
                    host_conn=_NoCancelHostConn(),
                    progress_callback=events.append,
                )

        # Parent turn continued (4 LLM rounds) but still ends failed with the
        # child's own error — a failure is never laundered into success.
        self.assertEqual(mock_call_llm.call_count, 4)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], "LLM returned empty response")
        self.assertIn("child_skill_failure_observed", result["warnings"])
        self.assertNotIn("completed", [event["event_type"] for event in events])

        child_runs = result["trace"]["child_runs"]
        self.assertEqual(len(child_runs), 1)
        self.assertEqual(child_runs[0]["capability_outcome"], "failed")
        self.assertEqual(child_runs[0]["skill_id"], "ppt-skill")
        self.assertEqual(child_runs[0]["error_summary"], "LLM returned empty response")
        self.assertNotIn("artifacts", child_runs[0])
        self.assertNotIn("terminal_result", result["trace"])

        steps = {step.get("tool"): step for step in result["trace"]["steps"]}
        # Native side effect refused with its own code, not the discovery code.
        self.assertIn("capability_execution_failed_native_locked", steps["write_file"]["result_preview"])
        # Read-only/run-state bookkeeping stayed available.
        self.assertIn('"ok": true', steps["task_create"]["result_preview"].lower())
        self.assertIn('"ok": true', steps["task_update"]["result_preview"].lower())
        self.assertEqual(steps["child_result_observed"]["status"], "failed")

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_child_cancelled_terminates_parent_without_continuation(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        """Cancellation is the user stopping the turn, never an observation."""
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
            DEFAULT_AGENT_VERSION_ID,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        child_conn = MagicMock(name="child_conn")
        child_cm = MagicMock()
        child_cm.__enter__.return_value = child_conn
        child_cm.__exit__.return_value = False
        child_row = {
            "skill_id": "ppt-skill",
            "skill_name": "PPT Skill",
            "version": {
                "skill_id": "ppt-skill",
                "skill_version_id": "ppt-version",
                "runtime_mode": "deep_agent",
                "runtime_status": "ready",
                # Delegation requires a host-verified v3 completion contract.
                "launch_contract_json": dict(V3_PPTX_LAUNCH_CONTRACT),
            },
        }
        requested_target = {
            "source": "requested",
            "skill_id": "ppt-skill",
            "skill_version_id": "ppt-version",
            "skill_name": "PPT Skill",
        }
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_call_llm.side_effect = AssertionError("a cancelled child must not start a parent round")
            mock_create_session.side_effect = AssertionError("parent sandbox must not start after cancellation")
            with patch(
                "app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result",
                return_value=SimpleNamespace(row=child_row),
            ), patch(
                "app.services.tool_runtime.orchestration_tools._project_capabilities",
                return_value={"ppt-skill": _inline_ppt_capability_projection()},
            ), patch(
                "app.services.general_task_service.run_skill_sync",
                return_value={
                    "run_id": "child-cancelled",
                    "status": "cancelled",
                    "error": "user_stop",
                    "output": "partial output",
                    "runtime_mode": "deep_agent",
                    "artifacts": [{"name": "partial.pptx", "path": "partial.pptx"}],
                    "warnings": ["cancelled"],
                },
            ), patch(
                "app.services.tool_runtime.orchestration_tools.get_conn",
                return_value=child_cm,
            ), patch(
                "app.services.tool_runtime.orchestration_tools.fetch_one",
                return_value={"status": "cancelled", "error_text": "user_stop"},
            ), patch(
                "app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session"
            ) as bridge_artifacts:
                result = run_tool_runtime_agent(
                    run_id="run-default-agent-child-cancelled",
                    system_prompt="system",
                    user_input="create a presentation",
                    bound_files=[],
                    agent_policy={"max_steps": 6, "orchestration_tools_enabled": True, "task_tools_enabled": True},
                    version_meta={
                        "skill_id": DEFAULT_AGENT_SKILL_ID,
                        "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                        "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                        "bundle_root_path": "/bundle",
                    },
                    run_tool_context=RunToolContext.from_run(
                        run_id="run-default-agent-child-cancelled",
                        user_id="member-1",
                        role="member",
                        audit_source_context={
                            "execution_request": "create a presentation",
                            "structured_skill_target": requested_target,
                            "chat_session_id": "session-cancelled",
                        },
                    ),
                    host_conn=_NoCancelHostConn(),
                    progress_callback=events.append,
                )

        # Cancelled goes straight to the parent terminal state.
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["error"], "user_stop")
        mock_call_llm.assert_not_called()
        mock_create_session.assert_not_called()
        bridge_artifacts.assert_not_called()
        self.assertNotIn("completed", [event["event_type"] for event in events])

        # Not an observation: no child_runs record, no continuation prompt.
        self.assertNotIn("child_runs", result["trace"])
        self.assertNotIn(
            "child_result_observed",
            [step.get("tool") for step in result["trace"]["steps"]],
        )
        # Partial artifacts are never projected out of a cancelled child.
        self.assertEqual(result["artifacts"], [])
        terminal = result["trace"]["terminal_result"]
        self.assertEqual(terminal["status"], "cancelled")
        self.assertEqual(terminal["terminal_reason"], "child_skill_failed")
        self.assertNotIn("artifacts", terminal)
        self.assertNotIn("artifact_metas", terminal)

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_child_success_is_observed_and_parent_continues(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID
        from app.services.tool_runtime.run_tool_context import RunToolContext

        child_conn = MagicMock(name="child_conn")
        bridge_conn = MagicMock(name="bridge_conn")
        child_cm = MagicMock()
        child_cm.__enter__.return_value = child_conn
        child_cm.__exit__.return_value = False
        bridge_cm = MagicMock()
        bridge_cm.__enter__.return_value = bridge_conn
        bridge_cm.__exit__.return_value = False
        child_row = {
            "skill_id": "ppt-skill",
            "skill_name": "PPT Skill",
            "version": {
                "skill_id": "ppt-skill",
                "skill_version_id": "ppt-version",
                "runtime_mode": "deep_agent",
                "runtime_status": "ready",
                # Delegation requires a host-verified v3 completion contract.
                "launch_contract_json": dict(V3_PPTX_LAUNCH_CONTRACT),
            },
        }
        requested_target = {
            "source": "requested",
            "skill_id": "ppt-skill",
            "skill_version_id": "ppt-version",
            "skill_name": "PPT Skill",
        }
        events: list[dict] = []
        messages_by_round: list[list[dict]] = []

        def run_child(*_args, **kwargs):
            return {
                "status": "success",
                "output": "PPT 已生成完毕。",
                "runtime_mode": "deep_agent",
                "execution_protocol": "code_block_v1",
                "artifacts": [
                    {
                        "name": "summer-intro.pptx",
                        "path": "summer-intro.pptx",
                        "size_bytes": 40263,
                    }
                ],
                "warnings": [],
                "run_id": kwargs["run_id_override"],
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            # The child result is an observation: the parent keeps its own tools
            # and finishes the remaining steps of the original request.
            def llm_side_effect(messages, _tools, **_kwargs):
                messages_by_round.append(deepcopy(messages))
                responses = [
                    {
                        "content": "",
                        "tool_calls": [
                            _tool_call("task_create", {"subject": "核对 PPT 产物"}, call_id="c1"),
                        ],
                    },
                    {
                        "content": "",
                        "tool_calls": [
                            _tool_call(
                                "write_file",
                                {"path": "/output/handover.md", "content": "# 交付说明"},
                                call_id="c2",
                            ),
                        ],
                    },
                    {
                        "content": "",
                        "tool_calls": [
                            _tool_call(
                                "task_update",
                                {"task_id": "1", "status": "completed"},
                                call_id="c3",
                            ),
                        ],
                    },
                    {"content": "PPT 已由子技能生成，并补充了交付说明。", "tool_calls": []},
                ]
                return responses[len(messages_by_round) - 1]

            mock_call_llm.side_effect = llm_side_effect
            mock_create_session.return_value = _FakeToolRuntimeSession()
            with patch(
                "app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result",
                return_value=SimpleNamespace(row=child_row),
            ), patch(
                "app.services.tool_runtime.orchestration_tools._project_capabilities",
                return_value={"ppt-skill": _inline_ppt_capability_projection()},
            ), patch(
                "app.services.general_task_service.run_skill_sync",
                side_effect=run_child,
            ), patch(
                "app.services.tool_runtime.orchestration_tools.get_conn",
                side_effect=[child_cm, bridge_cm],
            ), patch(
                "app.services.tool_runtime.orchestration_tools.fetch_one",
                return_value={
                    "status": "success",
                    "error_text": None,
                    "output_artifacts_json": "[]",
                },
            ), patch(
                "app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session",
                return_value=[{"artifact_id": "art-1", "title": "summer-intro.pptx"}],
            ) as bridge_artifacts, patch(
                "app.services.chat_inline_artifact_service.verify_artifact_delivery",
                return_value={
                    "ok": True,
                    "artifact_metas": [
                        {"artifact_id": "art-1", "title": "summer-intro.pptx"}
                    ],
                    "qualifying_count": 1,
                },
            ):
                result = run_tool_runtime_agent(
                    run_id="run-default-agent-child-success",
                    system_prompt="system",
                    user_input="create a presentation",
                    bound_files=[],
                    agent_policy={"max_steps": 6, "orchestration_tools_enabled": True, "task_tools_enabled": True},
                    version_meta={
                        "skill_id": DEFAULT_AGENT_SKILL_ID,
                        "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                        "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                        "bundle_root_path": "/bundle",
                    },
                    run_tool_context=RunToolContext.from_run(
                        run_id="run-default-agent-child-success",
                        user_id="member-1",
                        role="member",
                        audit_source_context={
                            "execution_request": "create a presentation",
                            "structured_skill_target": requested_target,
                            "chat_session_id": "session-success",
                        },
                    ),
                    host_conn=_NoCancelHostConn(),
                    progress_callback=events.append,
                )

        self.assertEqual(mock_call_llm.call_count, 4)
        first_parent_messages = messages_by_round[0]
        self.assertTrue(any(
            message.get("role") == "user"
            and "已执行子技能返回的事实数据" in str(message.get("content"))
            for message in first_parent_messages
        ))
        self.assertFalse(any(message.get("role") == "tool" for message in first_parent_messages))
        self.assertFalse(any(message.get("tool_calls") for message in first_parent_messages))
        self.assertEqual(result["status"], "success")
        # The final answer is the parent's, written after observing the child.
        self.assertEqual(result["output"], "PPT 已由子技能生成，并补充了交付说明。")

        child_runs = result["trace"]["child_runs"]
        self.assertEqual(len(child_runs), 1)
        self.assertEqual(child_runs[0]["capability_outcome"], "success")
        self.assertTrue(child_runs[0]["child_run_id"])
        self.assertEqual(
            [artifact["name"] for artifact in child_runs[0]["artifacts"]],
            ["summer-intro.pptx"],
        )
        self.assertEqual(
            [meta["artifact_id"] for meta in child_runs[0]["artifact_metas"]],
            ["art-1"],
        )
        # Strict allowlist: no child output / input / warnings leak into the parent.
        self.assertEqual(
            set(child_runs[0]),
            {
                "child_run_id",
                "skill_id",
                "skill_name",
                "status",
                "capability_outcome",
                "artifacts",
                "artifact_metas",
            },
        )
        self.assertNotIn("terminal_result", result["trace"])

        steps = {step.get("tool"): step for step in result["trace"]["steps"]}
        self.assertEqual(steps["child_result_observed"]["status"], "success")
        # Native side effects are open again after a successful capability.
        self.assertIn('"ok": true', steps["write_file"]["result_preview"].lower())
        bridge_artifacts.assert_called_once()
        completed_events = [
            event for event in events if event["event_type"] == "completed"
        ]
        self.assertEqual(len(completed_events), 1)
        self.assertEqual(completed_events[0]["status"], "done")

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_final_gate_nudges_twice_then_projects_failure_keeping_artifacts(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
        )

        events: list[dict] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_create_session.return_value = _FakeToolRuntimeSession()
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call("task_create", {"subject": "写报告"}, call_id="c1"),
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "write_file",
                            {"path": "/output/report.md", "content": "# 部分结果"},
                            call_id="c2",
                        ),
                    ],
                },
                # Three attempts to finish while the task is still open.
                {"content": "完成。", "tool_calls": []},
                {"content": "完成。", "tool_calls": []},
                {"content": "完成。", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-default-agent-final-gate",
                system_prompt="system",
                user_input="写一份报告",
                bound_files=[],
                agent_policy={"max_steps": 6, "task_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                host_conn=_NoCancelHostConn(),
                progress_callback=events.append,
            )

        # Bounded recovery: two nudges, then a failure projection — not an
        # exception, and never an accepted "done".
        self.assertEqual(mock_call_llm.call_count, 5)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], "default_agent_unfinished_tasks")
        self.assertNotEqual(result["output"], "完成。")
        self.assertIn("写报告", result["output"])
        self.assertIn("default_agent_final_gate_failed", result["warnings"])
        self.assertIn("default_agent_final_gate_retry", result["warnings"])
        self.assertNotIn("completed", [event["event_type"] for event in events])

        # The artifacts produced before the gate fired survive the failure.
        self.assertEqual([a["name"] for a in result["artifacts"]], ["report.md"])
        self.assertEqual(result["trace"]["tasks"][0]["status"], "pending")
        gate_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") == "default_agent_final_gate"
        ]
        self.assertEqual([step["status"] for step in gate_steps], ["retry", "retry", "failed"])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.capability_library_service.list_capability_library")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_falls_back_to_host_selection_after_one_decision_nudge(
        self,
        mock_settings,
        mock_call_llm,
        mock_library,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID
        from app.services.tool_runtime.run_tool_context import RunToolContext

        def candidate(skill_id: str) -> dict:
            return _inline_artifact_capability_projection(
                skill_id,
                name=f"Capability {skill_id}",
                can_auto_select=True,
            )

        mock_library.return_value = {"items": [candidate("skill-1"), candidate("skill-2")], "total": 2, "page": 1, "page_size": 20}
        messages_by_round: list[list[dict]] = []
        tool_names_by_round: list[list[str]] = []

        def llm_side_effect(messages, tools, **_kwargs):
            messages_by_round.append(deepcopy(messages))
            tool_names_by_round.append([
                str((schema.get("function") or {}).get("name") or "")
                for schema in tools
            ])
            round_number = len(messages_by_round)
            if round_number == 1:
                return {"content": "", "tool_calls": [_tool_call("list_skills", {"keyword": "candidate"}, call_id="call-list")]}
            if round_number == 2:
                return {"content": "请选择 Capability skill-1 或 Capability skill-2。", "tool_calls": []}
            return {"content": "请选择一个能力。", "tool_calls": []}

        mock_call_llm.side_effect = llm_side_effect
        mock_create_session.side_effect = AssertionError("selection retry must not start sandbox")
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_stage_input.return_value = input_dir
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            result = run_tool_runtime_agent(
                run_id="run-default-agent-selection-retry",
                system_prompt="system",
                user_input="choose a capability",
                bound_files=[],
                agent_policy={"max_steps": 6, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-selection-retry",
                    user_id="member-1",
                    role="member",
                ),
                host_conn=_NoCancelHostConn(),
                progress_callback=events.append,
            )

        self.assertEqual(result["output"], "请选择一个能力继续。")
        self.assertIn("capability_decision_retry", result["warnings"])
        self.assertIn("capability_decision_host_recovery", result["warnings"])
        self.assertNotIn("capability_decision_not_declared", result["warnings"])
        self.assertTrue(any(
            message.get("role") == "system"
            and "本轮必须用工具提交能力决策" in str(message.get("content"))
            for message in messages_by_round[2]
        ))
        model_selection_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") == "request_skill_selection"
        ]
        self.assertEqual(model_selection_steps, [])
        recovery_step = next(
            step for step in result["trace"]["steps"]
            if step.get("tool") == "capability_selection_required"
        )
        self.assertEqual(
            recovery_step["decision_source"],
            "host_recovery_after_capability_non_decision",
        )
        self.assertFalse(recovery_step["model_action"])
        self.assertEqual(recovery_step["candidate_ids"], ["skill-1", "skill-2"])
        selection_event = next(
            event for event in events
            if event["event_type"] == "capability_selection_required"
        )
        self.assertEqual(
            [
                candidate["skill_id"]
                for candidate in selection_event["payload"]["selection"]["candidates"]
            ],
            ["skill-1", "skill-2"],
        )
        self.assertEqual(
            selection_event["payload"]["decision_source"],
            "host_recovery_after_capability_non_decision",
        )
        self.assertFalse(selection_event["payload"]["model_action"])
        self.assertNotIn("synthetic_decision_source", selection_event["payload"])
        self.assertIn("list_skills", tool_names_by_round[0])
        self.assertIn("list_skills", tool_names_by_round[1])
        self.assertNotIn("list_skills", tool_names_by_round[2])
        self.assertNotIn("task_create", tool_names_by_round[2])
        self.assertIn("request_skill_selection", tool_names_by_round[2])
        self.assertIn("run_skill", tool_names_by_round[2])
        mock_create_session.assert_not_called()

    def _run_tool_runtime_network_policy(self, agent_policy: dict) -> bool:
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            with patch("app.services.deep_agent_tool_runtime_service.get_settings") as mock_settings, \
                 patch("app.services.general_task_service._call_llm_with_tools") as mock_call_llm, \
                 patch("app.services.sandbox_backend_adapter.create_sandbox_session") as mock_create_session, \
                 patch("app.services.deep_agent_tool_runtime_service.stage_input_files") as mock_stage_input, \
                 patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir"), \
                 patch(
                     "app.services.deep_agent_tool_runtime_service._persist_artifacts",
                     side_effect=lambda run_id, output_dir, artifacts: artifacts,
                 ):
                mock_settings.return_value = SimpleNamespace(
                    sandbox_image="skill-runtime:latest",
                    sandbox_timeout_seconds=120,
                    storage_root=str(staged_root),
                    sandbox_staged_dir=staged_root,
                )
                mock_stage_input.return_value = input_dir
                mock_create_session.return_value = _FakeToolRuntimeSession()
                mock_call_llm.side_effect = [
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call-write",
                                "function": {
                                    "name": "write_file",
                                    "arguments": json.dumps({"path": "/output/result.txt", "content": "done"}),
                                },
                            }
                        ],
                    },
                    {"content": "done", "tool_calls": []},
                ]

                result = run_tool_runtime_agent(
                    run_id="run-tool-runtime-network-policy",
                    system_prompt="system",
                    user_input="answer",
                    bound_files=[],
                    agent_policy=agent_policy,
                    version_meta={"bundle_root_path": "/bundle"},
                )

            self.assertEqual(result["output"], "done")
            return mock_create_session.call_args.kwargs["network_disabled"]

    def test_tool_runtime_missing_network_policy_defaults_to_network_disabled(self):
        network_disabled = self._run_tool_runtime_network_policy({"max_steps": 1})
        self.assertIs(network_disabled, True)

    def test_tool_runtime_explicit_network_policy_enables_network(self):
        network_disabled = self._run_tool_runtime_network_policy(
            {"max_steps": 1, "network_enabled": True}
        )
        self.assertIs(network_disabled, False)

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.tool_runtime.network_tools.run_web_search")
    @patch("app.services.deep_agent_tool_runtime_service.is_web_search_provider_enabled", return_value=True)
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_web_search_does_not_create_sandbox(
        self,
        mock_settings,
        mock_call_llm,
        _mock_provider_enabled,
        mock_run_web_search,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_network_tools_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_run_web_search.return_value = {
                "ok": True,
                "query": "PPI review",
                "results": [{"title": "PPI safety", "url": "https://example.com/ppi"}],
            }
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-web-search",
                            "function": {
                                "name": "web_search",
                                "arguments": json.dumps({"query": "PPI review", "max_results": 2}),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-web-search-no-sandbox",
                system_prompt="system",
                user_input="search",
                bound_files=[],
                agent_policy={
                    "max_steps": 4,
                    "web_tools_enabled": True,
                    "network_enabled": False,
                },
                version_meta={"bundle_root_path": "/bundle"},
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual([step["tool"] for step in result["trace"]["steps"]], ["web_search"])
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_web_fetch_url_safety_does_not_create_sandbox(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_network_tools_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for web_fetch URL safety")
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call("web_fetch", {"url": "http://127.0.0.1/"}, call_id="call-web-fetch"),
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-web-fetch-safety-no-sandbox",
                system_prompt="system",
                user_input="fetch localhost",
                bound_files=[],
                agent_policy={"max_steps": 4, "network_enabled": True},
                version_meta={"bundle_root_path": "/bundle"},
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual([step["tool"] for step in result["trace"]["steps"]], ["web_fetch"])
        preview = result["trace"]["steps"][0]["result_preview"]
        self.assertIn("url_not_allowed", preview)
        self.assertIn("private_network_target", preview)
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_write_file_starts_sandbox_once_and_collects_artifact(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                execution_budget_shadow_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.return_value = _FakeToolRuntimeSession()
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "write_file",
                            {"path": "/output/lazy-pilot.txt", "content": "lazy sandbox pilot ok\n"},
                            call_id="call-write",
                        ),
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-write-file-lazy-sandbox",
                system_prompt="system",
                user_input="write output",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={"bundle_root_path": "/bundle"},
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual([step["tool"] for step in result["trace"]["steps"]], ["write_file"])
        self.assertIs(result["trace"]["sandbox_started"], True)
        self.assertEqual(result["trace"]["sandbox_start_reason"], "tool:write_file")
        self.assertTrue(result["sandbox_session_id"])
        self.assertEqual([artifact["path"] for artifact in result["artifacts"]], ["lazy-pilot.txt"])
        shadow = result["trace"]["execution_budget_shadow"]
        self.assertFalse(shadow["enforcement_changed"])
        self.assertEqual(shadow["usage"]["llm_rounds"], 2)
        self.assertEqual(shadow["usage"]["frame_total_tool_calls"], 1)
        self.assertEqual(shadow["usage"]["work_tool_calls"], 1)
        self.assertEqual(shadow["usage"]["task_ops"], 0)
        mock_create_session.assert_called_once()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_length_truncation_recovers_into_a_file_tool_call(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        """A truncated plan is neither a final answer nor an artifact failure."""
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        captured_messages: list[list[dict]] = []
        captured_max_tokens: list[int] = []
        responses = [
            {
                "content": "I will first create a detailed plan and then eventually write",
                "tool_calls": [],
                "finish_reason": "length",
            },
            {
                "content": "",
                "tool_calls": [
                    _tool_call(
                        "write_file",
                        {"path": "/output/recovered.txt", "content": "recovered\n"},
                        call_id="call-recovered-write",
                    )
                ],
                "finish_reason": "tool_calls",
            },
            {"content": "done", "tool_calls": [], "finish_reason": "stop"},
        ]

        def llm_side_effect(messages, _tools, **kwargs):
            captured_messages.append(deepcopy(messages))
            captured_max_tokens.append(int(kwargs["max_tokens"]))
            return responses.pop(0)

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.return_value = _FakeToolRuntimeSession()
            mock_call_llm.side_effect = llm_side_effect

            result = run_tool_runtime_agent(
                run_id="run-truncated-tool-response-recovered",
                system_prompt="system",
                user_input="write output",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={"bundle_root_path": "/bundle"},
            )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["output"], "done")
        self.assertEqual([artifact["path"] for artifact in result["artifacts"]], ["recovered.txt"])
        self.assertEqual(captured_max_tokens, [4000, 8000, 4000])
        self.assertIn("llm_truncated_tool_response_recovery", result["warnings"])
        recovery_step = next(
            step for step in result["trace"]["steps"]
            if step.get("tool") == "llm_truncated_tool_response"
        )
        self.assertEqual(recovery_step["status"], "retrying")
        self.assertNotIn(
            "I will first create a detailed plan",
            json.dumps(captured_messages[1], ensure_ascii=False),
        )

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_repeat_length_truncation_keeps_the_true_failure(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import DeepAgentError, run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("truncated prose must not start the sandbox")
            mock_call_llm.side_effect = [
                {"content": "partial one", "tool_calls": [], "finish_reason": "length"},
                {"content": "partial two", "tool_calls": [], "finish_reason": "length"},
            ]

            with self.assertRaisesRegex(DeepAgentError, "llm_truncated_after_recovery:length") as ctx:
                run_tool_runtime_agent(
                    run_id="run-truncated-tool-response-exhausted",
                    system_prompt="system",
                    user_input="write output",
                    bound_files=[],
                    agent_policy={"max_steps": 4},
                    version_meta={
                        "bundle_root_path": "/bundle",
                        "launch_contract_json": {
                            "contract_schema_version": "v3",
                            "mode": "artifact",
                            "result_surface": "download",
                            "completion": {
                                "schema_version": "completion_v1",
                                "kind": "artifact",
                                "min_count": 1,
                                "formats": ["txt"],
                                "validator_ids": ["artifact_file_v1"],
                            },
                        },
                    },
                )

        self.assertEqual(mock_call_llm.call_count, 2)
        self.assertEqual(
            [call.kwargs["max_tokens"] for call in mock_call_llm.call_args_list],
            [4000, 8000],
        )
        self.assertNotIn(
            "required_artifact_missing",
            json.dumps(ctx.exception.partial_trace, ensure_ascii=False, default=str),
        )
        self.assertEqual(
            [
                step["status"] for step in ctx.exception.partial_trace["steps"]
                if step.get("tool") == "llm_truncated_tool_response"
            ],
            ["retrying", "failed"],
        )
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_create_rich_artifact_redacts_progress_and_trace_args(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        secret = "SECRET_FALLBACK_BODY_SHOULD_NOT_BE_OBSERVED"
        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.return_value = _FakeToolRuntimeSession()
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "create_rich_artifact",
                            {
                                "artifact_type": "chart",
                                "title": "药品分类统计",
                                "fallback_path": "/output/medication-category-report.md",
                                "fallback_markdown": secret,
                                "chart": {
                                    "chart_kind": "bar",
                                    "data": [{"category": "secret-row", "value": 5}],
                                    "encoding": {"x": "category", "y": "value"},
                                },
                            },
                            call_id="call-rich",
                        ),
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]
            events: list[dict] = []

            result = run_tool_runtime_agent(
                run_id="run-create-rich-artifact-redaction",
                system_prompt="system",
                user_input="create chart",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": "/bundle",
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                },
                progress_callback=events.append,
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual({artifact["path"] for artifact in result["artifacts"]}, {
            "medication-category-report.md",
            "artifact_manifest.json",
        })
        started = [event for event in events if event["event_type"] == "tool_call_started" and event["label"] == "create_rich_artifact"]
        self.assertEqual(len(started), 1)
        ended = [event for event in events if event["event_type"] == "tool_call_finished" and event["label"] == "create_rich_artifact"]
        self.assertEqual(len(ended), 1)
        self.assertTrue(started[0]["payload"]["tool_call_id"])
        self.assertEqual(started[0]["payload"]["tool_call_id"], ended[0]["payload"]["tool_call_id"])
        started_args = started[0]["payload"]["args"]
        self.assertEqual(started_args["fallback_markdown"], {"chars": len(secret)})
        self.assertEqual(started_args["chart"]["data"], {"point_count": 1})
        observed = json.dumps({"events": events, "trace": result["trace"]}, ensure_ascii=False)
        self.assertNotIn(secret, observed)
        self.assertNotIn("secret-row", observed)

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_update_rich_document_draft_redacts_progress_and_trace_args(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        secret = "SECRET_LIVE_DRAFT_BODY_SHOULD_NOT_BE_OBSERVED"
        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.return_value = _FakeToolRuntimeSession()
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "update_rich_document_draft",
                            {
                                "action": "start",
                                "title": "用药分析报告",
                                "output_path": "/output/report.md",
                            },
                            call_id="call-start",
                        ),
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "update_rich_document_draft",
                            {
                                "action": "append",
                                "draft_id": "draft-does-not-exist",
                                "markdown_delta": secret,
                            },
                            call_id="call-append",
                        ),
                    ],
                },
                # The draft was started and never finished, so the final gate
                # nudges twice and then projects a failure. Redaction must hold
                # across all of it.
                {"content": "done", "tool_calls": []},
                {"content": "done", "tool_calls": []},
                {"content": "done", "tool_calls": []},
            ]
            events: list[dict] = []
            transient_events: list[dict] = []

            result = run_tool_runtime_agent(
                run_id="run-live-draft-redaction",
                system_prompt="system",
                user_input="create live report",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": "/bundle",
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                },
                progress_callback=events.append,
                transient_event_callback=transient_events.append,
            )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], "default_agent_unpublished_document_draft")
        started = [event for event in events if event["event_type"] == "tool_call_started" and event["label"] == "update_rich_document_draft"]
        self.assertEqual(len(started), 2)
        append_args = started[1]["payload"]["args"]
        self.assertEqual(append_args["markdown_delta"], {"chars": len(secret)})
        observed = json.dumps({"events": events, "trace": result["trace"]}, ensure_ascii=False)
        self.assertNotIn(secret, observed)

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_cancel_before_first_round_does_not_create_sandbox(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start after pre-round cancel")
            mock_call_llm.side_effect = AssertionError("LLM should not be called after pre-round cancel")

            result = run_tool_runtime_agent(
                run_id="run-cancel-before-sandbox",
                system_prompt="system",
                user_input="cancel",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={"bundle_root_path": "/bundle"},
                host_conn=_CancelledHostConn(),
            )

        self.assertTrue(result["trace"]["cancelled"])
        self.assertEqual([step["tool"] for step in result["trace"]["steps"]], ["cancel_check"])
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertNotIn("execution_budget_shadow", result["trace"])
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()
        mock_call_llm.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_all")
    @patch("app.services.skill_service.list_skills")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_list_skills_orchestration_does_not_create_sandbox(
        self,
        mock_settings,
        mock_call_llm,
        mock_list_skills,
        mock_fetch_all,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for list_skills")
            mock_list_skills.return_value = [
                {"skill_id": "sk-1", "skill_name": "PPI 点评", "skill_code": "ppi_review"}
            ]
            mock_fetch_all.return_value = [
                {"skill_id": "sk-1", "runtime_mode": "default", "clinical_intent": "PPI review"}
            ]
            mock_call_llm.side_effect = [
                {"content": "", "tool_calls": [_tool_call("list_skills", {"keyword": "PPI"}, call_id="call-list")]},
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-list-skills-no-sandbox",
                system_prompt="system",
                user_input="find skill",
                bound_files=[],
                agent_policy={"max_steps": 4, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual([step["tool"] for step in result["trace"]["steps"]], ["list_skills"])
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_run_skill_orchestration_early_error_does_not_create_sandbox(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for run_skill early validation")
            mock_call_llm.side_effect = [
                {"content": "", "tool_calls": [_tool_call("run_skill", {"input_text": "run it"}, call_id="call-run-skill")]},
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-skill-early-error-no-sandbox",
                system_prompt="system",
                user_input="run skill",
                bound_files=[],
                agent_policy={"max_steps": 4, "orchestration_tools_enabled": True},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                },
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual([step["tool"] for step in result["trace"]["steps"]], ["run_skill"])
        self.assertIn("skill_target_required", result["trace"]["steps"][0]["result_preview"])
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_read_case_context_does_not_create_sandbox(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_case_context_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for read_case_context")
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "read_case_context",
                            {"section": "patient_context"},
                            call_id="call-case-context",
                        )
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-read-case-context-no-sandbox",
                system_prompt="system",
                user_input="read case",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("read_case_context"),
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-read-case-context-no-sandbox",
                    user_id="u1",
                    case_context_snapshot=_synthetic_case_context_snapshot(),
                ),
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual([step["tool"] for step in result["trace"]["steps"]], ["read_case_context"])
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_search_skill_kb_does_not_create_sandbox(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for search_skill_kb")
            mock_build_kb_tool.return_value = ToolBuilder(
                schema={"type": "function", "function": {"name": "search_skill_kb"}},
                build_executor=lambda _run_ctx, _dispatch_ctx: lambda _args: ToolDispatchResult(
                    {"ok": True, "query": "PPI", "results": [], "total": 0}
                ),
            )
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call("search_skill_kb", {"query": "PPI"}, call_id="call-search-kb"),
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-search-skill-kb-no-sandbox",
                system_prompt="system",
                user_input="search kb",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "skill_id": "sk-1",
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(run_id="run-search-skill-kb-no-sandbox", user_id="u1"),
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual([step["tool"] for step in result["trace"]["steps"]], ["search_skill_kb"])
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_prompt_mentions_kb_absent_when_search_tool_hidden(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start")
            mock_build_kb_tool.return_value = None
            mock_call_llm.return_value = {"content": "done", "tool_calls": []}

            result = run_tool_runtime_agent(
                run_id="run-default-agent-kb-absent-prompt",
                system_prompt="system",
                user_input="search kb",
                bound_files=[],
                agent_policy={"max_steps": 1},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(run_id="run-default-agent-kb-absent-prompt", user_id="u1"),
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "done")
        messages = mock_call_llm.call_args.args[0]
        self.assertIn("当前会话未接入知识库", messages[0]["content"])
        self.assertIn("tool_runtime_search_skill_kb_no_readable_docs", result["warnings"])
        self.assertNotIn("search_skill_kb", [schema["function"]["name"] for schema in mock_call_llm.call_args.args[1]])

    def test_default_agent_prompt_distinguishes_unmapped_document_context(self):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import _append_default_agent_kb_absent_prompt

        prompt = _append_default_agent_kb_absent_prompt(
            "system",
            version_meta={
                "skill_id": DEFAULT_AGENT_SKILL_ID,
                "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
            },
            warnings=["tool_runtime_search_skill_kb_document_context_unmapped"],
            default_agent_kb_scope={"mode": "document_context_session"},
        )

        self.assertIn("当前是文档限定会话", prompt)
        self.assertIn("绝不能回落检索全库", prompt)
        self.assertIn("当前文档检索暂不可用", prompt)
        self.assertNotIn("当前会话未接入药学知识库；本轮不能使用 search_skill_kb", prompt)

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_prompt_omits_kb_absent_when_search_tool_available(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start")
            mock_build_kb_tool.return_value = _search_kb_builder_with_audit(
                {
                    "query": "PPI",
                    "status": "success",
                    "results": [{"doc_title": "PPI指南", "page_no": 3}],
                },
                {"ok": True, "query": "PPI", "results": [{"doc_title": "PPI指南", "page_no": 3}], "total": 1},
            )
            mock_call_llm.return_value = {"content": "done", "tool_calls": []}

            result = run_tool_runtime_agent(
                run_id="run-default-agent-kb-present-prompt",
                system_prompt="system",
                user_input="search kb",
                bound_files=[],
                agent_policy={"max_steps": 1},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(run_id="run-default-agent-kb-present-prompt", user_id="u1"),
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "done")
        messages = mock_call_llm.call_args.args[0]
        self.assertNotIn("当前会话未接入药学知识库", messages[0]["content"])
        self.assertNotIn("tool_runtime_search_skill_kb_no_readable_docs", result["warnings"])
        self.assertIn("search_skill_kb", [schema["function"]["name"] for schema in mock_call_llm.call_args.args[1]])

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_kb_citation_audit_preserves_verified_citation(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for search_skill_kb")
            mock_build_kb_tool.return_value = _search_kb_builder_with_audit(
                {
                    "query": "PPI",
                    "status": "success",
                    "results": [{"doc_title": "PPI指南", "page_no": 3}],
                },
                {"ok": True, "query": "PPI", "results": [{"doc_title": "PPI指南", "page_no": 3}], "total": 1},
            )
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [_tool_call("search_skill_kb", {"query": "PPI"}, call_id="call-search-kb")],
                },
                {"content": "结论。\n依据：《PPI指南》第 3 页", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-default-agent-kb-citation-verified",
                system_prompt="system",
                user_input="search kb",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(run_id="run-default-agent-kb-citation-verified", user_id="u1"),
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], "结论。\n依据：《PPI指南》第 3 页")
        self.assertNotIn("tool_runtime_kb_citation_unverified", result["warnings"])
        audit_steps = [step for step in result["trace"]["steps"] if step.get("step") == "kb_citation_audit"]
        self.assertEqual(len(audit_steps), 1)
        self.assertTrue(audit_steps[0]["ok"])
        self.assertEqual(audit_steps[0]["verified"], [{"doc_title": "PPI指南", "page_no": 3}])

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_kb_citation_audit_strips_unverified_citation(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.kb_citation_audit import (
            KB_CITATION_UNVERIFIED_NOTICE,
            KB_CITATION_UNVERIFIED_WARNING,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for search_skill_kb")
            mock_build_kb_tool.return_value = _search_kb_builder_with_audit(
                {
                    "query": "PPI",
                    "status": "success",
                    "results": [{"doc_title": "PPI指南", "page_no": 3}],
                },
                {"ok": True, "query": "PPI", "results": [{"doc_title": "PPI指南", "page_no": 3}], "total": 1},
            )
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [_tool_call("search_skill_kb", {"query": "PPI"}, call_id="call-search-kb")],
                },
                {"content": "结论。\n依据：《不存在指南》第 9 页", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-default-agent-kb-citation-unverified",
                system_prompt="system",
                user_input="search kb",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(run_id="run-default-agent-kb-citation-unverified", user_id="u1"),
                host_conn=_NoCancelHostConn(),
            )

        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, result["output"])
        self.assertNotIn("不存在指南", result["output"])
        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, result["warnings"])
        audit_steps = [step for step in result["trace"]["steps"] if step.get("step") == "kb_citation_audit"]
        self.assertEqual(len(audit_steps), 1)
        self.assertFalse(audit_steps[0]["ok"])
        self.assertEqual(audit_steps[0]["stripped"], [{"doc_title": "不存在指南", "page_no": 9}])

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_kb_citation_audit_allows_retrieval_error_banner(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.kb_citation_audit import KB_CITATION_UNVERIFIED_WARNING
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for search_skill_kb")
            mock_build_kb_tool.return_value = _search_kb_builder_with_audit(
                {"query": "PPI", "status": "error", "error": "search_error"},
                {"ok": False, "error": "检索失败: boom"},
            )
            final_text = "⚠️ 知识库检索失败，以下内容基于模型自身知识，请人工核实后使用。\n\n可先人工核验。"
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [_tool_call("search_skill_kb", {"query": "PPI"}, call_id="call-search-kb")],
                },
                {"content": final_text, "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-default-agent-kb-citation-error",
                system_prompt="system",
                user_input="search kb",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(run_id="run-default-agent-kb-citation-error", user_id="u1"),
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], final_text)
        self.assertNotIn(KB_CITATION_UNVERIFIED_WARNING, result["warnings"])
        audit_steps = [step for step in result["trace"]["steps"] if step.get("step") == "kb_citation_audit"]
        self.assertEqual(len(audit_steps), 1)
        self.assertEqual(audit_steps[0]["error_count"], 1)
        self.assertEqual(audit_steps[0]["stripped"], [])

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_default_agent_timeout_blocks_model_authored_dosage(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
        )
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.kb_evidence_policy import (
            DOSAGE_RETRIEVAL_FAILED_TEXT,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError(
                "sandbox should not start for search_skill_kb"
            )
            mock_build_kb_tool.return_value = _search_kb_builder_with_audit(
                {
                    "query": "玛巴洛沙韦 儿童 用法用量",
                    "status": "error",
                    "retrieval_status": "failed",
                    "error": "search_error",
                    "error_code": "retrieval_deadline_exceeded",
                },
                {
                    "ok": False,
                    "error": "知识库检索超时，请稍后重新提问。",
                    "error_code": "retrieval_deadline_exceeded",
                    "retrieval_status": "failed",
                },
            )
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        _tool_call(
                            "search_skill_kb",
                            {"query": "玛巴洛沙韦 儿童 用法用量"},
                            call_id="call-search-kb-dose",
                        )
                    ],
                },
                {"content": "建议一次口服60 mg。", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-default-agent-kb-dose-timeout",
                system_prompt="system",
                user_input="儿童玛巴洛沙韦怎么用？",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(
                    run_id="run-default-agent-kb-dose-timeout", user_id="u1"
                ),
                host_conn=_NoCancelHostConn(),
            )

        self.assertEqual(result["output"], DOSAGE_RETRIEVAL_FAILED_TEXT)
        self.assertNotIn("60 mg", result["output"])

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_generic_agent_kb_citation_audit_strips_unverified_citation(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.kb_citation_audit import (
            KB_CITATION_UNVERIFIED_NOTICE,
            KB_CITATION_UNVERIFIED_WARNING,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for search_skill_kb")
            mock_build_kb_tool.return_value = _search_kb_builder_with_audit(
                {
                    "query": "PPI",
                    "status": "success",
                    "results": [{"doc_title": "PPI指南", "page_no": 3}],
                },
                {"ok": True, "query": "PPI", "results": [{"doc_title": "PPI指南", "page_no": 3}], "total": 1},
            )
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [_tool_call("search_skill_kb", {"query": "PPI"}, call_id="call-search-kb")],
                },
                {"content": "结论。\n依据：《不存在指南》第 9 页", "tool_calls": []},
                {"content": "结论。\n依据：《不存在指南》第 9 页", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-generic-kb-citation-not-audited",
                system_prompt="system",
                user_input="search kb",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "skill_id": "sk-1",
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(run_id="run-generic-kb-citation-not-audited", user_id="u1"),
                host_conn=_NoCancelHostConn(),
            )

        # Generic runtime now runs the same kb_citation_audit as Default Agent:
        # the fabricated title is not in the returned hits, so it is removed and
        # the answer is prefixed with the unverified notice.
        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, result["output"])
        self.assertNotIn("不存在指南", result["output"])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(sum(s.get('tool')=='text_answer_source_correction' for s in result['trace']['steps']),1)
        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, result["warnings"])
        audit_steps = [step for step in result["trace"]["steps"] if step.get("step") == "kb_citation_audit"]
        self.assertEqual(len(audit_steps), 1)
        self.assertEqual(
            audit_steps[0]["stripped"],
            [{"doc_title": "不存在指南", "page_no": 9}],
        )

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_generic_agent_without_kb_search_is_reminded_and_adds_no_fake_citation_banner(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.tool_runtime.kb_citation_audit import (
            KB_CITATION_UNVERIFIED_NOTICE,
            KB_CITATION_UNVERIFIED_WARNING,
        )
        from app.services.tool_runtime.run_tool_context import RunToolContext

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for this run")
            mock_build_kb_tool.return_value = _search_kb_builder_with_audit(
                {"query": "PPI", "status": "success", "results": []},
                {"ok": True, "query": "PPI", "results": [], "total": 0},
            )
            final_text = "结论。无需检索知识库。"
            # Ignore the one read reminder and one citation correction: the
            # ungrounded answer is manual, but it has no fabricated citation.
            mock_call_llm.side_effect = [{"content": final_text, "tool_calls": []}]*3

            result = run_tool_runtime_agent(
                run_id="run-generic-kb-audit-noop",
                system_prompt="system",
                user_input="no kb needed",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "skill_id": "sk-1",
                    "bundle_root_path": "/bundle",
                    "tool_runtime_tools_json": _tool_runtime_tools_json("search_skill_kb"),
                },
                run_tool_context=RunToolContext.from_run(run_id="run-generic-kb-audit-noop", user_id="u1"),
                host_conn=_NoCancelHostConn(),
            )

        self.assertIn(final_text, result["output"])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(sum(s.get('tool')=='text_answer_source_tool_reminder' for s in result['trace']['steps']),1)
        self.assertEqual(sum(s.get('tool')=='text_answer_source_correction' for s in result['trace']['steps']),1)
        self.assertNotIn(KB_CITATION_UNVERIFIED_NOTICE, result["output"])
        self.assertNotIn(KB_CITATION_UNVERIFIED_WARNING, result["warnings"])
        audit_steps = [step for step in result["trace"]["steps"] if step.get("step") == "kb_citation_audit"]
        self.assertEqual(audit_steps, [])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_task_tools_create_update_trace_and_compact_events(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        events: list[dict] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                execution_budget_shadow_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("sandbox should not start for task tools")
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-task-create",
                            "function": {
                                "name": "task_create",
                                "arguments": json.dumps({"subject": "读取输入", "description": "先看材料"}),
                            },
                        },
                        {
                            "id": "call-task-update",
                            "function": {
                                "name": "task_update",
                                "arguments": json.dumps({"task_id": "1", "status": "completed"}),
                            },
                        },
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-task-tools",
                system_prompt="system",
                user_input="请拆解并执行",
                bound_files=[],
                agent_policy={"max_steps": 4, "task_tools_enabled": True},
                version_meta={"bundle_root_path": "/bundle"},
                progress_callback=events.append,
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual(result["trace"]["tasks"][0]["subject"], "读取输入")
        self.assertEqual(result["trace"]["tasks"][0]["status"], "completed")
        self.assertEqual(
            [step["tool"] for step in result["trace"]["steps"]],
            ["task_create", "task_update"],
        )
        task_events = [event for event in events if event["event_type"].startswith("agent_task_")]
        self.assertEqual([event["event_type"] for event in task_events], ["agent_task_created", "agent_task_updated"])
        self.assertNotIn("tasks", task_events[0]["payload"])
        self.assertNotIn("tasks", task_events[1]["payload"])
        self.assertEqual(task_events[1]["payload"]["counts"]["completed"], 1)
        first_tool_names = [schema["function"]["name"] for schema in mock_call_llm.call_args_list[0].args[1]]
        self.assertIn("task_create", first_tool_names)
        first_system_prompt = mock_call_llm.call_args_list[0].args[0][0]["content"]
        self.assertIn("task_create/task_update/task_list/task_get", first_system_prompt)
        self.assertIs(result["trace"]["sandbox_started"], False)
        shadow = result["trace"]["execution_budget_shadow"]
        self.assertFalse(shadow["enforcement_changed"])
        self.assertEqual(shadow["resolution"]["legacy_steps_hard"], 4)
        self.assertEqual(shadow["usage"]["llm_rounds"], 2)
        self.assertEqual(shadow["usage"]["frame_total_tool_calls"], 2)
        self.assertEqual(shadow["usage"]["task_ops"], 2)
        self.assertEqual(shadow["usage"]["work_tool_calls"], 0)
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_protocol_recovery_does_not_accept_final_text_with_unfinished_task(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        captured_messages: list[list[dict]] = []
        events: list[dict] = []

        responses = [
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "bad-write",
                        "function": {"name": "write_file", "arguments": '{"path":"/output/a.txt"'},
                    }
                ],
            },
            {
                "content": "",
                "tool_calls": [_tool_call("task_create", {"subject": "生成文件"}, call_id="task-create")],
            },
            {"content": "您好！请问有什么我可以帮您的吗？", "tool_calls": []},
            {
                "content": "",
                "tool_calls": [
                    _tool_call(
                        "task_update",
                        {"task_id": "1", "status": "completed"},
                        call_id="task-complete",
                    )
                ],
            },
            {"content": "原任务已完成。", "tool_calls": []},
        ]

        def _mock_llm(messages, _tools, **_kwargs):
            captured_messages.append(deepcopy(messages))
            return responses[len(captured_messages) - 1]

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                execution_budget_shadow_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("task-only recovery must not start sandbox")
            mock_call_llm.side_effect = _mock_llm

            result = run_tool_runtime_agent(
                run_id="run-protocol-recovery-task-continuation",
                system_prompt="system",
                user_input="生成文件",
                bound_files=[],
                agent_policy={"max_steps": 8, "task_tools_enabled": True},
                version_meta={"bundle_root_path": "/bundle"},
                progress_callback=events.append,
            )

        self.assertEqual(result["output"], "原任务已完成。")
        self.assertEqual(result["trace"]["tasks"][0]["status"], "completed")
        continuation_messages = captured_messages[3]
        self.assertTrue(
            any(
                msg.get("role") == "user" and "不能结束本轮" in str(msg.get("content") or "")
                for msg in continuation_messages
            )
        )
        self.assertIn(
            "tool_call_protocol_continuation_required",
            [event["event_type"] for event in events],
        )
        self.assertIn("tool_call_protocol_recovery_task_incomplete", result["warnings"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_protocol_recovery_unfinished_task_continuation_is_bounded(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import DeepAgentError, run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("unfinished task guard must not start sandbox")
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "bad-write",
                            "function": {"name": "write_file", "arguments": '{"path":"/output/a.txt"'},
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [_tool_call("task_create", {"subject": "生成文件"}, call_id="task-create")],
                },
                {"content": "结束一", "tool_calls": []},
                {"content": "结束二", "tool_calls": []},
                {"content": "结束三", "tool_calls": []},
            ]

            with self.assertRaises(DeepAgentError) as ctx:
                run_tool_runtime_agent(
                    run_id="run-protocol-recovery-task-continuation-bounded",
                    system_prompt="system",
                    user_input="生成文件",
                    bound_files=[],
                    agent_policy={"max_steps": 8, "task_tools_enabled": True},
                    version_meta={"bundle_root_path": "/bundle"},
                )

        self.assertIn("unfinished tasks", str(ctx.exception))
        self.assertEqual(ctx.exception.partial_trace["tasks"][0]["status"], "pending")
        continuation_steps = [
            step
            for step in ctx.exception.partial_trace["steps"]
            if step.get("tool") == "tool_call_protocol_continuation_required"
        ]
        self.assertEqual(len(continuation_steps), 3)
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_stops_between_tool_calls_when_run_cancelled(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        class CancelAfterFirstToolConn:
            def __init__(self):
                self.checks = 0

            def execute(self, *_args, **_kwargs):
                self.checks += 1
                cancelled = self.checks >= 4
                row = {
                    "status": "cancelled" if cancelled else "running",
                    "cancel_requested_at": "2026-06-24T00:00:00Z" if cancelled else None,
                }
                return SimpleNamespace(fetchone=lambda: row)

        events: list[dict] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.return_value = _FakeToolRuntimeSession()
            mock_call_llm.return_value = {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-task-create-1",
                        "function": {
                            "name": "task_create",
                            "arguments": json.dumps({"subject": "第一步"}),
                        },
                    },
                    {
                        "id": "call-task-create-2",
                        "function": {
                            "name": "task_create",
                            "arguments": json.dumps({"subject": "第二步"}),
                        },
                    },
                ],
            }

            result = run_tool_runtime_agent(
                run_id="run-cancel-between-tools",
                system_prompt="system",
                user_input="请拆解",
                bound_files=[],
                agent_policy={"max_steps": 4, "task_tools_enabled": True},
                version_meta={"bundle_root_path": "/bundle"},
                progress_callback=events.append,
                host_conn=CancelAfterFirstToolConn(),
            )

        self.assertIn("tool_runtime_cancelled", result["warnings"])
        self.assertTrue(result["trace"]["cancelled"])
        self.assertEqual(
            [step["tool"] for step in result["trace"]["steps"]],
            ["task_create", "cancel_check"],
        )
        self.assertEqual(len(result["trace"]["tasks"]), 1)
        self.assertEqual(result["trace"]["tasks"][0]["subject"], "第一步")
        self.assertIn("run_cancel_observed", [event["event_type"] for event in events])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_task_snapshot_survives_failed_budget_finalization(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.general_agent_runtime_service import DeepAgentError

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.return_value = _FakeToolRuntimeSession()
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-task-create",
                            "function": {
                                "name": "task_create",
                                "arguments": json.dumps({"subject": "读取输入"}),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-task-update",
                            "function": {
                                "name": "task_update",
                                "arguments": json.dumps({"task_id": "1", "status": "completed"}),
                            },
                        }
                    ],
                },
                # The one plain retry after tools are withdrawn still calls a tool.
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-task-update-again",
                            "function": {
                                "name": "task_update",
                                "arguments": json.dumps({"task_id": "1", "status": "completed"}),
                            },
                        }
                    ],
                },
            ]

            result = run_tool_runtime_agent(
                run_id="run-task-tools-fail",
                system_prompt="system",
                user_input="请拆解并执行",
                bound_files=[],
                agent_policy={"max_steps": 1, "task_tools_enabled": True},
                version_meta={"bundle_root_path": "/bundle"},
            )

        self.assertEqual(result["status"], "failed")
        self.assertIn("finalize_returned_tool_calls", result["error"])
        self.assertTrue(result["output"])
        self.assertEqual(mock_call_llm.call_args.args[1], [])
        self.assertEqual(result["trace"]["tasks"][0]["subject"], "读取输入")
        self.assertEqual(result["trace"]["tasks"][0]["status"], "pending")
        self.assertEqual(result["trace"]["steps"][0]["tool"], "task_create")

    def test_general_run_cancel_requested_treats_terminal_status_as_cancelled(self):
        from app.services.deep_agent_tool_runtime_service import _general_run_cancel_requested

        conn = MagicMock()
        for status in ["success", "failed", "cancelled"]:
            with self.subTest(status=status):
                conn.execute.return_value.fetchone.return_value = {
                    "status": status,
                    "cancel_requested_at": None,
                }
                self.assertTrue(_general_run_cancel_requested(conn, "run-terminal"))

        conn.execute.return_value.fetchone.return_value = {
            "status": "running",
            "cancel_requested_at": None,
        }
        self.assertFalse(_general_run_cancel_requested(conn, "run-running"))

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_sandbox_fatal_is_emitted_and_reraised(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.general_agent_runtime_service import DeepAgentError
        from app.services.sandbox_backend_adapter import SandboxFatalError

        events: list[dict] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            fake_session = _FakeToolRuntimeSession()
            fake_session.execute_command = MagicMock(
                side_effect=SandboxFatalError(
                    "docker exec timed out",
                    container_id="container-1",
                    sandbox_session_id="sandbox-1",
                    reason="execute_command_timeout",
                    command_timeout_seconds=30,
                )
            )
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-timeout",
                            "function": {
                                "name": "execute_command",
                                "arguments": json.dumps({"command": "python /skill/run.py"}),
                            },
                        }
                    ],
                },
                {"content": "should not continue", "tool_calls": []},
            ]

            with self.assertRaises(DeepAgentError) as ctx:
                run_tool_runtime_agent(
                    run_id="run-sandbox-fatal",
                    system_prompt="system",
                    user_input="run",
                    bound_files=[],
                    agent_policy={"max_steps": 4, "network_enabled": False},
                    version_meta={"bundle_root_path": "/bundle"},
                    progress_callback=events.append,
                )

        self.assertIn("docker exec timed out", str(ctx.exception))
        self.assertEqual(mock_call_llm.call_count, 1)
        fatal_events = [event for event in events if event["event_type"] == "sandbox_command_timeout"]
        self.assertEqual(len(fatal_events), 1)
        self.assertEqual(fatal_events[0]["payload"]["container_id"], "container-1")
        self.assertEqual(fatal_events[0]["payload"]["sandbox_session_id"], "sandbox-1")

    def test_tool_runtime_task_tools_gate_excludes_specialized_finalizers(self):
        from app.services.deep_agent_tool_runtime_service import _resolve_task_tools_enabled

        warnings: list[str] = []
        self.assertFalse(_resolve_task_tools_enabled(
            agent_policy={},
            version_meta={},
            yibao_runtime_active=False,
            document_runtime_active=False,
            warnings=warnings,
        ))
        self.assertEqual(warnings, [])
        self.assertFalse(_resolve_task_tools_enabled(
            agent_policy={"task_tools_enabled": False},
            version_meta={},
            yibao_runtime_active=False,
            document_runtime_active=False,
            warnings=warnings,
        ))
        self.assertEqual(warnings, [])

        self.assertFalse(_resolve_task_tools_enabled(
            agent_policy={"task_tools_enabled": True},
            version_meta={},
            yibao_runtime_active=True,
            document_runtime_active=False,
            warnings=warnings,
        ))
        self.assertIn("tool_runtime_task_tools_disabled:yibao_finalizer", warnings)

        warnings = []
        self.assertFalse(_resolve_task_tools_enabled(
            agent_policy={"task_tools_enabled": True},
            version_meta={},
            yibao_runtime_active=False,
            document_runtime_active=True,
            warnings=warnings,
        ))
        self.assertIn("tool_runtime_task_tools_disabled:document_report_finalizer", warnings)

        warnings = []
        self.assertFalse(_resolve_task_tools_enabled(
            agent_policy={"task_tools_enabled": True},
            version_meta={"runtime_adapter": "clinical_event"},
            yibao_runtime_active=False,
            document_runtime_active=False,
            warnings=warnings,
        ))
        self.assertIn("tool_runtime_task_tools_disabled:clinical_event_adapter", warnings)

    @patch("app.services.sandbox_build_service.get_active_packages_for_prompt", return_value={"python": [], "npm": []})
    def test_tool_runtime_prompt_prefers_exact_root_paths(self, _mock_pkgs):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_prompt

        prompt = _build_tool_runtime_prompt(
            base_prompt="You are helpful.",
            bound_files=[],
            runtime_files=None,
            version_meta={
                "bundle_root_path": "/tmp/fake-bundle",
                "required_capabilities": [],
                "entrypoint_hints": [],
            },
            agent_policy={"max_steps": 12, "network_enabled": False},
        )

        self.assertIn("默认按 `/skill/<文件名>` 解析", prompt)
        self.assertIn("不要先尝试 `/skill/references/<文件名>`", prompt)

    def test_infer_tool_runtime_strategy_enables_constrained_html_mode_for_large_pptx(self):
        from app.services.deep_agent_tool_runtime_service import _infer_tool_runtime_strategy

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "bundle"
            scripts_dir = root / "scripts"
            scripts_dir.mkdir(parents=True)
            (scripts_dir / "extract-pptx.py").write_text("print('ok')", encoding="utf-8")
            pptx_path = Path(tmpdir) / "history.pptx"
            _make_fake_pptx(pptx_path, slide_count=22)

            with patch(
                "app.services.deep_agent_tool_runtime_service.get_settings",
                return_value=MagicMock(
                    storage_root=str(Path(tmpdir)),
                    sandbox_staged_dir=str(Path(tmpdir) / "sandbox"),
                ),
            ):
                strategy = _infer_tool_runtime_strategy(
                    user_input="Create /output/history-deck.html from this HTML presentation request",
                    runtime_files=[{"runtime_path": str(pptx_path), "original_name": "history.pptx"}],
                    version_meta={"bundle_root_path": str(root)},
                )

        self.assertTrue(strategy["constrained_html_mode"])
        self.assertEqual(strategy["source_name"], "history.pptx")
        self.assertEqual(strategy["source_slide_count"], 22)
        self.assertEqual(strategy["expected_output_path"], "/output/history-deck.html")
        self.assertEqual(strategy["theme"], "clean tech")

    @patch("app.services.deep_agent_tool_runtime_service.require_local_path")
    def test_infer_tool_runtime_strategy_accepts_storage_backed_runtime_file(self, mock_require_local_path):
        from app.services.deep_agent_tool_runtime_service import _infer_tool_runtime_strategy

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "bundle"
            scripts_dir = root / "scripts"
            scripts_dir.mkdir(parents=True)
            (scripts_dir / "extract-pptx.py").write_text("print('ok')", encoding="utf-8")
            pptx_path = Path(tmpdir) / "history.pptx"
            _make_fake_pptx(pptx_path, slide_count=18)
            mock_require_local_path.return_value = pptx_path

            strategy = _infer_tool_runtime_strategy(
                user_input="Create /output/history-deck.html from this HTML presentation request",
                runtime_files=[{
                    "storage_backend": "local",
                    "storage_key": "uploads/history.pptx",
                    "stored_path": "/old/storage/uploads/history.pptx",
                    "original_name": "history.pptx",
                }],
                version_meta={"bundle_root_path": str(root)},
            )

        self.assertTrue(strategy["constrained_html_mode"])
        self.assertEqual(strategy["source_slide_count"], 18)
        mock_require_local_path.assert_called_once()

    def test_resolve_runtime_file_path_rejects_non_storage_rows_without_runtime_path(self):
        from app.services.deep_agent_tool_runtime_service import _resolve_runtime_file_path

        with self.assertRaises(ValueError) as ctx:
            _resolve_runtime_file_path(
                {
                    "stored_path": "/tmp/legacy-only.pptx",
                    "original_name": "legacy-only.pptx",
                }
            )

        self.assertIn("runtime_path", str(ctx.exception))

    def test_resolve_runtime_file_path_rejects_absolute_paths_outside_managed_roots(self):
        from app.services.deep_agent_tool_runtime_service import _resolve_runtime_file_path

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            storage_root = root / "storage"
            sandbox_root = root / "sandbox"
            outside_file = root / "outside.txt"
            storage_root.mkdir()
            sandbox_root.mkdir()
            outside_file.write_text("x", encoding="utf-8")

            with patch(
                "app.services.deep_agent_tool_runtime_service.get_settings",
                return_value=MagicMock(
                    storage_root=str(storage_root),
                    sandbox_staged_dir=str(sandbox_root),
                ),
            ):
                with self.assertRaises(ValueError) as ctx:
                    _resolve_runtime_file_path({"runtime_path": str(outside_file)})

        self.assertIn("outside managed storage", str(ctx.exception))

    @patch("app.services.sandbox_build_service.get_active_packages_for_prompt", return_value={"python": [], "npm": []})
    def test_tool_runtime_prompt_includes_constrained_html_section(self, _mock_pkgs):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_prompt

        strategy = {
            "constrained_html_mode": True,
            "source_name": "history.pptx",
            "source_slide_count": 22,
            "expected_output_path": "/output/history-deck.html",
            "theme": "clean tech",
            "target_slide_plan": "6-8",
            "style_file_budget": 2,
            "minimum_output_writes": 2,
        }
        prompt = _build_tool_runtime_prompt(
            base_prompt="You are helpful.",
            bound_files=[],
            runtime_files=None,
            version_meta={
                "bundle_root_path": "/tmp/fake-bundle",
                "required_capabilities": [],
                "entrypoint_hints": [],
            },
            agent_policy={"max_steps": 12, "network_enabled": False},
            strategy=strategy,
        )

        self.assertIn("## HTML 受限模式", prompt)
        self.assertIn("预期输出路径：`/output/history-deck.html`", prompt)
        self.assertIn("write_file(append=true)", prompt)
        self.assertIn("timeout_seconds 最大只支持 30 秒", prompt)

    def test_tool_runtime_schema_mentions_execute_command_timeout_cap(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_schemas

        schemas = _build_tool_schemas()
        execute_schema = next(item for item in schemas if item["function"]["name"] == "execute_command")
        self.assertIn("capped at 30", execute_schema["function"]["description"])

    def test_yibao_runtime_guards_are_review_type_scoped(self):
        from app.services.deep_agent_tool_runtime_service import (
            _is_blocked_yibao_assemble_command,
            _is_blocked_yibao_final_artifact_write,
            _yibao_appeal_runtime_active,
            _yibao_appeal_review_type_active,
        )

        self.assertTrue(_yibao_appeal_review_type_active({"applicable_review_type": "yibao_compliance"}))
        self.assertTrue(_yibao_appeal_review_type_active({"applicable_review_type": "insurance_appeal"}))
        self.assertFalse(_yibao_appeal_review_type_active({"applicable_review_type": "chart_qc_case_review"}))
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            scripts = root / "scripts"
            scripts.mkdir()
            self.assertFalse(
                _yibao_appeal_runtime_active(
                    {"applicable_review_type": "yibao_compliance"},
                    str(root),
                )
            )
            (scripts / "assemble_external_result.py").write_text("print('ok')", encoding="utf-8")
            self.assertTrue(
                _yibao_appeal_runtime_active(
                    {"applicable_review_type": "yibao_compliance"},
                    str(root),
                )
            )
            self.assertFalse(
                _yibao_appeal_runtime_active(
                    {"applicable_review_type": "chart_qc_case_review"},
                    str(root),
                )
            )
            self.assertFalse(
                _yibao_appeal_runtime_active(
                    {"applicable_review_type": "yibao_compliance"},
                    None,
                )
            )
        self.assertTrue(_is_blocked_yibao_final_artifact_write("/output/yibao_appeal_result.json", True))
        self.assertTrue(_is_blocked_yibao_final_artifact_write("/work/validation.json", True))
        self.assertFalse(_is_blocked_yibao_final_artifact_write("/output/audit_result.json", True))
        self.assertTrue(_is_blocked_yibao_assemble_command("python3 /skill/scripts/assemble_comprehensive_report.py", True))
        self.assertFalse(_is_blocked_yibao_assemble_command("python3 /skill/scripts/validate_result.py", True))

    def test_yibao_finalize_refreshes_structured_reconciliation_then_validates_and_assembles(self):
        from app.services.deep_agent_tool_runtime_service import _finalize_yibao_appeal_result

        session = _FakeToolRuntimeSession(files={
            "/work/audit_context.json": json.dumps({"source_kind": "structured", "mode": "comprehensive"}),
            "/output/audit_result.json": "{}",
            "/output/yibao_appeal_result.json": json.dumps({
                "schema_version": "yibao_appeal_result/v1",
                "mode": "comprehensive",
                "appeal_items": [],
            }),
        })
        trace_steps: list[dict] = []
        events: list[dict] = []
        warnings: list[str] = []

        next_step = _finalize_yibao_appeal_result(
            session=session,
            trace_steps=trace_steps,
            warnings=warnings,
            emit=lambda event_type, status, label, **kwargs: events.append({
                "event_type": event_type,
                "status": status,
                "label": label,
                **kwargs,
            }),
            next_step=1,
        )

        self.assertGreater(next_step, 1)
        commands = [cmd for cmd, _timeout in session.command_calls]
        self.assertEqual(commands, [
            "cd /work && python3 /skill/scripts/notice_points.py",
            "cd /work && python3 /skill/scripts/match_rules.py",
            "cd /work && python3 /skill/scripts/evaluate_deterministic.py",
            "cd /work && python3 /skill/scripts/reconcile.py",
            "cd /work && python3 /skill/scripts/validate_result.py",
            "cd /work && python3 /skill/scripts/assemble_comprehensive_report.py",
        ])
        self.assertIn("tool_runtime_yibao_reconciliation_refreshed", warnings)
        self.assertTrue(any(step["tool"] == "yibao_finalize_schema_check" for step in trace_steps))

    def test_yibao_runtime_json_copy_fallback_handles_truncated_stdout(self):
        from app.services.deep_agent_tool_runtime_service import _read_yibao_runtime_json

        payload = {
            "schema_version": "yibao_appeal_result/v1",
            "mode": "comprehensive",
            "appeal_items": [{"point_id": "P1", "reasoning": "x" * 20000}],
        }
        session = _FakeToolRuntimeSession(files={
            "/output/yibao_appeal_result.json": json.dumps(payload),
        })

        parsed = _read_yibao_runtime_json(session, "/output/yibao_appeal_result.json", max_chars=200)

        self.assertEqual(parsed["schema_version"], "yibao_appeal_result/v1")
        self.assertEqual(parsed["appeal_items"][0]["point_id"], "P1")

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_read_file_supports_offset_and_max_chars(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession(
                files={"/work/data.txt": "abcdefghij"},
            )
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-1",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps(
                                    {"path": "/work/data.txt", "offset": 3, "max_chars": 4}
                                ),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-read-offset",
                system_prompt="system",
                user_input="read the chunk",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={"bundle_root_path": "/bundle"},
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual(fake_session.read_calls, [("/work/data.txt", 4, 3)])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_required_coverage_observe_summary_uses_dispatch_events(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir) / "runtime"
            input_dir = staged_root / "input"
            input_dir.mkdir(parents=True)
            bundle_root = Path(tmpdir) / "bundle"
            refs = bundle_root / "references"
            refs.mkdir(parents=True)
            (refs / "required_checks.json").write_text(
                json.dumps(
                    {
                        "required_checks": {
                            "schema_version": "required_checks_v1",
                            "mode": "observe",
                            "checks": [
                                {
                                    "check_id": "ppi.normalize",
                                    "when": {"always": True},
                                    "expect": {
                                        "event": "tool_call",
                                        "tool": "execute_command",
                                        "command_contains": [
                                            "ppi_review_tools.py",
                                            "normalize-prescription",
                                        ],
                                    },
                                    "on_missing": "warning",
                                },
                                {
                                    "check_id": "ppi.ddi_if_multi_drug",
                                    "when": {"fixture_conditions": {"multiple_drugs": True}},
                                    "expect": {
                                        "event": "tool_call",
                                        "tool": "execute_command",
                                        "command_contains": ["ppi_review_tools.py", "query-ddi"],
                                    },
                                    "on_missing": "warning",
                                },
                            ],
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            result_json = json.dumps(
                {"findings": [{"status": "reasonable", "conclusion": "kept"}]},
                ensure_ascii=False,
            )
            fake_session = _FakeToolRuntimeSession(files={"/output/result.json": result_json})
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-normalize",
                            "function": {
                                "name": "execute_command",
                                "arguments": json.dumps(
                                    {
                                        "command": (
                                            "python /skill/scripts/ppi_review_tools.py "
                                            "normalize-prescription --input /input/rx.json"
                                        )
                                    }
                                ),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-required-coverage",
                system_prompt="system",
                user_input="review",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": str(bundle_root),
                    "required_check_conditions": {"multiple_drugs": True},
                },
            )

        coverage = result["trace"]["tool_runtime_required_coverage"]
        self.assertEqual(coverage["status"], "missing_present")
        self.assertEqual(coverage["passed"][0]["check_id"], "ppi.normalize")
        self.assertEqual(coverage["missing"][0]["check_id"], "ppi.ddi_if_multi_drug")
        self.assertNotIn("output_object", result)
        self.assertEqual(json.loads(fake_session.files["/output/result.json"])["findings"][0]["status"], "reasonable")

    def test_tool_runtime_required_coverage_finalizes_without_sandbox_for_host_tools(self):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir) / "runtime"
            input_dir = staged_root / "input"
            input_dir.mkdir(parents=True)
            bundle_root = Path(tmpdir) / "bundle"
            refs = bundle_root / "references"
            refs.mkdir(parents=True)
            (refs / "required_checks.json").write_text(
                json.dumps(
                    {
                        "required_checks": {
                            "schema_version": "required_checks_v1",
                            "mode": "observe",
                            "checks": [
                                {
                                    "check_id": "research.web_search",
                                    "when": {"always": True},
                                    "expect": {
                                        "event": "tool_call",
                                        "tool": "web_search",
                                        "args_contains": ["PPI adverse effects"],
                                    },
                                    "on_missing": "warning",
                                }
                            ],
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with patch("app.services.deep_agent_tool_runtime_service.get_settings") as mock_settings, \
                 patch("app.services.general_task_service._call_llm_with_tools") as mock_call_llm, \
                 patch("app.services.deep_agent_tool_runtime_service.is_web_search_provider_enabled", return_value=True), \
                 patch("app.services.tool_runtime.network_tools.run_web_search") as mock_run_web_search, \
                 patch("app.services.sandbox_backend_adapter.create_sandbox_session") as mock_create_session, \
                 patch("app.services.deep_agent_tool_runtime_service.stage_input_files") as mock_stage_input, \
                 patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir"), \
                 patch(
                     "app.services.deep_agent_tool_runtime_service._persist_artifacts",
                     side_effect=lambda run_id, output_dir, artifacts: artifacts,
                 ):
                mock_settings.return_value = SimpleNamespace(
                    sandbox_image="skill-runtime:latest",
                    sandbox_timeout_seconds=120,
                    storage_root=str(staged_root),
                    sandbox_staged_dir=staged_root,
                    tool_runtime_network_tools_enabled=True,
                )
                mock_stage_input.return_value = input_dir
                mock_run_web_search.return_value = {
                    "ok": True,
                    "query": "PPI adverse effects",
                    "results": [{"title": "PPI review", "url": "https://example.com/ppi"}],
                }
                mock_call_llm.side_effect = [
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call-web-search-required",
                                "function": {
                                    "name": "web_search",
                                    "arguments": json.dumps({"query": "PPI adverse effects"}),
                                },
                            }
                        ],
                    },
                    {"content": "done", "tool_calls": []},
                ]

                result = run_tool_runtime_agent(
                    run_id="run-required-coverage-host-only",
                    system_prompt="system",
                    user_input="research",
                    bound_files=[],
                    agent_policy={"max_steps": 4, "network_enabled": True},
                    version_meta={"bundle_root_path": str(bundle_root)},
                    host_conn=_NoCancelHostConn(),
                )

        coverage = result["trace"]["tool_runtime_required_coverage"]
        self.assertEqual(coverage["status"], "passed")
        self.assertEqual(coverage["passed"][0]["check_id"], "research.web_search")
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertIsNone(result["sandbox_session_id"])
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_required_coverage_bad_config_warns_without_failing_run(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir) / "runtime"
            input_dir = staged_root / "input"
            input_dir.mkdir(parents=True)
            bundle_root = Path(tmpdir) / "bundle"
            refs = bundle_root / "references"
            refs.mkdir(parents=True)
            (refs / "required_checks.json").write_text(
                json.dumps(
                    {
                        "required_checks": {
                            "schema_version": "required_checks_v999",
                            "mode": "observe",
                            "checks": [],
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            result_json = json.dumps(
                {"findings": [{"status": "reasonable", "conclusion": "kept"}]},
                ensure_ascii=False,
            )
            fake_session = _FakeToolRuntimeSession(files={"/output/result.json": result_json})
            mock_create_session.return_value = fake_session
            mock_call_llm.return_value = {"content": "done", "tool_calls": []}

            result = run_tool_runtime_agent(
                run_id="run-required-coverage-bad-config",
                system_prompt="system",
                user_input="review",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={"bundle_root_path": str(bundle_root)},
            )

        self.assertEqual(result["output"], "done")
        self.assertIn("tool_runtime_required_coverage_failed", result["warnings"])
        self.assertNotIn("tool_runtime_required_coverage", result["trace"])
        finalize_steps = [
            step for step in result["trace"]["steps"]
            if step.get("tool") == "required_coverage_finalize"
        ]
        self.assertEqual(len(finalize_steps), 1)
        self.assertEqual(finalize_steps[0]["status"], "failed")
        self.assertNotIn("output_object", result)
        self.assertEqual(json.loads(fake_session.files["/output/result.json"])["findings"][0]["status"], "reasonable")

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_mounts_existing_repo_storage_bundle_path(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir) / "runtime-storage"
            input_dir = staged_root / "input"
            input_dir.mkdir(parents=True)
            bundle_root = Path(tmpdir) / "repo" / "storage" / "skill-templates" / "ppi-agentic"
            (bundle_root / "references").mkdir(parents=True)
            (bundle_root / "scripts").mkdir()
            (bundle_root / "SKILL.md").write_text("skill", encoding="utf-8")
            (bundle_root / "references" / "output_contract.md").write_text("contract", encoding="utf-8")

            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.return_value = _FakeToolRuntimeSession()
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-list-files",
                            "function": {
                                "name": "list_files",
                                "arguments": json.dumps({"path": "/skill"}),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-existing-repo-storage-bundle",
                system_prompt="system",
                user_input="review",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={"bundle_root_path": str(bundle_root)},
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual(mock_create_session.call_args.kwargs["skill_dir"], str(bundle_root))

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_prewarms_chart_qc_document_runtime_files(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n"
                "<<<PAGE 2>>>\n出院记录\n出院情况稳定。\n",
                encoding="utf-8",
            )
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession()
            mock_create_session.return_value = fake_session
            mock_call_llm.return_value = {"content": "done", "tool_calls": []}

            result = run_tool_runtime_agent(
                run_id="run-document-prewarm",
                system_prompt="system",
                user_input="请检查病历质控结果",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": "/bundle",
                    "capability_type": "chart_qc",
                    "applicable_review_type": "chart_qc_case_review",
                },
            )

        self.assertEqual(result["output"], "done")
        self.assertIn("/work/scan_summary.json", fake_session.files)
        self.assertIn("/work/facts_contract_summary.json", fake_session.files)
        self.assertIn("/work/field_check_summary.json", fake_session.files)
        scan_summary = json.loads(fake_session.files["/work/scan_summary.json"])
        contract_summary = json.loads(fake_session.files["/work/facts_contract_summary.json"])
        field_check_summary = json.loads(fake_session.files["/work/field_check_summary.json"])
        self.assertEqual(scan_summary["source_file"], "sample.parsed.txt")
        self.assertGreater(scan_summary["sections_found"], 0)
        self.assertEqual(contract_summary["contract_id"], "chart_qc_inpatient_v1")
        self.assertIn("summary", field_check_summary)
        self.assertTrue(any(path.startswith("/work/result_template_") for path in fake_session.files))
        self.assertTrue(any(path.startswith("/work/section_") for path, _content, _append in fake_session.write_calls))
        system_prompt = mock_call_llm.call_args.args[0][0]["content"]
        self.assertIn("## 已预热运行文件", system_prompt)
        self.assertIn("/work/scan_summary.json", system_prompt)
        self.assertIn("/work/facts_contract_summary.json", system_prompt)
        self.assertIn("/work/field_check_summary.json", system_prompt)
        self.assertIn("result_template_", system_prompt)
        self.assertIn("系统会自动校验并补全 `/output/report.md`", system_prompt)

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_prewarms_rule_citation_registry_when_kb_references_exist(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n住院病案首页\n出院时间：\n",
                encoding="utf-8",
            )
            (input_dir / "病历内涵质控规则.md").write_text(
                "### 规则 0038：时间逻辑检查\n- **规则描述**：出院时间不能早于入院时间\n",
                encoding="utf-8",
            )
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession()
            mock_create_session.return_value = fake_session
            mock_call_llm.return_value = {"content": "done", "tool_calls": []}

            result = run_tool_runtime_agent(
                run_id="run-document-citation-prewarm",
                system_prompt="system",
                user_input="请检查病历质控结果",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": "/bundle",
                    "capability_type": "chart_qc",
                    "applicable_review_type": "chart_qc_case_review",
                    "rule_citation_registry": {
                        "指标13": [
                            {
                                "source_type": "rule_asset_source",
                                "doc_title": "chart_qc_indicator_rules.xlsx",
                                "quote_text": "二级护理/三级护理出院率",
                            }
                        ]
                    },
                },
            )

        self.assertEqual(result["output"], "done")
        self.assertIn("/work/rule_citation_registry.json", fake_session.files)
        registry = json.loads(fake_session.files["/work/rule_citation_registry.json"])
        self.assertIn("规则0038", registry)
        self.assertIn("指标13", registry)
        system_prompt = mock_call_llm.call_args.args[0][0]["content"]
        self.assertIn("/work/rule_citation_registry.json", system_prompt)

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_blocks_legacy_assemble_report_when_contract_prewarmed(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n",
                encoding="utf-8",
            )
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession()
            fake_session.execute_command = MagicMock(return_value=(0, "ok", ""))
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-assemble-1",
                            "function": {
                                "name": "execute_command",
                                "arguments": json.dumps(
                                    {"command": "python /skill/scripts/assemble_report.py --patient-name 张三"}
                                ),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-document-contract-block-legacy-assemble",
                system_prompt="system",
                user_input="请检查病历质控结果",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": "/bundle",
                    "capability_type": "chart_qc",
                    "applicable_review_type": "chart_qc_case_review",
                },
            )

        self.assertEqual(result["output"], "done")
        self.assertIn("tool_runtime_legacy_assemble_report_blocked", result["warnings"])
        fake_session.execute_command.assert_not_called()
        tool_message = mock_call_llm.call_args_list[1].args[0][-1]
        self.assertIn("legacy assemble_report.py 被禁止执行", tool_message["content"])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_blocks_legacy_scan_structure_when_prewarmed(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n",
                encoding="utf-8",
            )
            mock_settings.return_value = MagicMock(
                sandbox_image="python:3.11-slim",
                sandbox_timeout_seconds=120,
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession()
            fake_session.execute_command = MagicMock(return_value=(0, "ok", ""))
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-scan-1",
                            "function": {
                                "name": "execute_command",
                                "arguments": json.dumps(
                                    {"command": "python /skill/scripts/scan_structure.py /input/sample.parsed.txt"}
                                ),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-document-contract-block-legacy-scan",
                system_prompt="system",
                user_input="请检查病历质控结果",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": "/bundle",
                    "capability_type": "chart_qc",
                    "applicable_review_type": "chart_qc_case_review",
                },
            )

        self.assertEqual(result["output"], "done")
        self.assertIn("tool_runtime_legacy_scan_structure_blocked", result["warnings"])
        fake_session.execute_command.assert_not_called()
        tool_message = mock_call_llm.call_args_list[1].args[0][-1]
        self.assertIn("legacy scan_structure.py 被禁止执行", tool_message["content"])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_blocks_direct_report_write_when_prewarmed(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        """LLM must not write /output/report.md directly — platform owns report assembly.

        Without this guard, a hand-written /output/report.md makes
        _output_has_report_artifact() True, which causes the autofill branch
        to skip contract validation entirely — a silent bypass of Phase 3.
        """
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n",
                encoding="utf-8",
            )
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession()
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-report",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {"path": "/output/report.md", "content": "# faked report"}
                                ),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-direct-report-write-block",
                system_prompt="system",
                user_input="请检查病历质控结果",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={
                    "bundle_root_path": "/bundle",
                    "capability_type": "chart_qc",
                    "applicable_review_type": "chart_qc_case_review",
                },
            )

        self.assertEqual(result["output"], "done")
        self.assertIn("tool_runtime_direct_report_write_blocked", result["warnings"])
        # The faked content must NOT have been written to sandbox.
        self.assertNotIn("/output/report.md", fake_session.files)
        # The next LLM turn sees the blocked message as a tool_result —
        # guides it toward the correct /work/result_*.json path.
        tool_message = mock_call_llm.call_args_list[1].args[0][-1]
        self.assertIn("禁止直接写入", tool_message["content"])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_allows_direct_report_write_when_not_prewarmed(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        """When prewarm is not active (no contract_summary), LLM-written report.md is allowed.

        Keeps the guard narrow: we only forbid bypass of the platform autofill
        path; skills without document_runtime contract still own their output.
        """
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession()
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-generic-report",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {"path": "/output/report.md", "content": "# ok"}
                                ),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-non-prewarm-report-write",
                system_prompt="system",
                user_input="请给我一份报告",
                bound_files=[],
                agent_policy={"max_steps": 4},
                # No capability_type / applicable_review_type → prewarm inactive.
                version_meta={"bundle_root_path": "/bundle"},
            )

        self.assertEqual(result["output"], "done")
        self.assertNotIn("tool_runtime_direct_report_write_blocked", result["warnings"])
        self.assertIn("/output/report.md", fake_session.files)
        self.assertEqual(fake_session.files["/output/report.md"], "# ok")

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_auto_assembles_report_from_result_files(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n",
                encoding="utf-8",
            )
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession(
                files={
                    "/work/result_0.json": json.dumps(
                        {
                            "section_type": "入院记录",
                            "items": [],
                        },
                        ensure_ascii=False,
                    )
                }
            )
            mock_create_session.return_value = fake_session
            mock_call_llm.return_value = {"content": "done", "tool_calls": []}

            with patch(
                "app.services.deep_agent_tool_runtime_service.assemble_document_report",
                return_value={
                    "merged_results": [],
                    "warnings": [],
                    "contract_validation": {"errors": [], "warnings": []},
                    "report_markdown": "# 住院病历质控审核报告\n\nsample.parsed.txt\n",
                    "publishable": True,
                    "fatal_errors": [],
                },
            ):
                result = run_tool_runtime_agent(
                    run_id="run-document-report-autofill",
                    system_prompt="system",
                    user_input="请检查病历质控结果",
                    bound_files=[],
                    agent_policy={"max_steps": 4},
                    version_meta={
                        "bundle_root_path": "/bundle",
                        "capability_type": "chart_qc",
                        "applicable_review_type": "chart_qc_case_review",
                    },
                )

        self.assertEqual(result["output"], "done")
        self.assertIn("/output/report.md", fake_session.files)
        self.assertIn("质控审核报告", fake_session.files["/output/report.md"])
        self.assertIn("sample.parsed.txt", fake_session.files["/output/report.md"])
        autofill_step = next(item for item in result["trace"]["steps"] if item.get("tool") == "document_report_autofill")
        self.assertTrue(autofill_step.get("publishable"))
        self.assertEqual(autofill_step["contract_error_count"], 0)
        self.assertTrue(any(item["name"] == "report.md" for item in result["artifacts"]))

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_fails_when_contract_validation_has_fatal_errors(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        """publishable=False MUST propagate DeepAgentError and suppress /output/report.md."""
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from app.services.general_agent_runtime_service import DeepAgentError

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n",
                encoding="utf-8",
            )
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession(
                files={
                    "/work/result_ruyuanjilu.json": json.dumps(
                        {"section_type": "入院记录", "items": []},
                        ensure_ascii=False,
                    )
                }
            )
            mock_create_session.return_value = fake_session
            mock_call_llm.return_value = {"content": "done", "tool_calls": []}

            fatal_error_item = {
                "code": "section_count_mismatch",
                "result_file": "result_ruyuanjilu.json",
                "message": "`result_ruyuanjilu.json` 包含 1 个 section_result，期望 2 个。",
            }
            with patch(
                "app.services.deep_agent_tool_runtime_service.assemble_document_report",
                return_value={
                    "merged_results": [],
                    "warnings": [],
                    "contract_validation": {"errors": [fatal_error_item], "warnings": []},
                    "report_markdown": "# partial",
                    "publishable": False,
                    "fatal_errors": [fatal_error_item],
                },
            ):
                with self.assertRaises(DeepAgentError) as cm:
                    run_tool_runtime_agent(
                        run_id="run-contract-fatal",
                        system_prompt="system",
                        user_input="请检查病历质控结果",
                        bound_files=[],
                        agent_policy={"max_steps": 4},
                        version_meta={
                            "bundle_root_path": "/bundle",
                            "capability_type": "chart_qc",
                            "applicable_review_type": "chart_qc_case_review",
                        },
                    )

        self.assertIn("contract validation failed", str(cm.exception))
        self.assertIn("/output/report.md NOT written", str(cm.exception))
        self.assertNotIn("/output/report.md", fake_session.files)
        # partial_trace surfaces the fatal_errors for audit / retry hinting.
        self.assertEqual(cm.exception.partial_trace["fatal_errors"], [fatal_error_item])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_write_file_supports_append(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession()
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-1",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {"path": "/output/demo.html", "content": "<html><body>"}
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-2",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {
                                        "path": "/output/demo.html",
                                        "content": "<section>chunk</section></body></html>",
                                        "append": True,
                                    }
                                ),
                            },
                        }
                    ],
                },
                {"content": "html complete", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-write-append",
                system_prompt="system",
                user_input="write the html in chunks",
                bound_files=[],
                agent_policy={"max_steps": 6},
                version_meta={"bundle_root_path": "/bundle"},
            )

        self.assertEqual(result["output"], "html complete")
        self.assertEqual(
            fake_session.write_calls,
            [
                ("/output/demo.html", "<html><body>", False),
                ("/output/demo.html", "<section>chunk</section></body></html>", True),
            ],
        )
        self.assertEqual(
            fake_session.files["/output/demo.html"],
            "<html><body><section>chunk</section></body></html>",
        )
        self.assertEqual(result["artifacts"][0]["name"], "demo.html")

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_constrained_html_auto_bootstraps_skeleton_after_first_no_tool_reply(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            pptx_path = staged_root / "history.pptx"
            _make_fake_pptx(pptx_path, slide_count=20)

            bundle_root = staged_root / "bundle"
            scripts_dir = bundle_root / "scripts"
            scripts_dir.mkdir(parents=True)
            (scripts_dir / "extract-pptx.py").write_text("print('ok')", encoding="utf-8")

            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession(
                files={"/work/extracted/extracted-slides.json": '{"slides":[1,2,3]}'},
            )
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-extract-1",
                            "function": {
                                "name": "execute_command",
                                "arguments": json.dumps(
                                    {
                                        "command": "python3 /skill/scripts/extract-pptx.py /input/history.pptx /work/extracted",
                                    }
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-1",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps(
                                    {"path": "/work/extracted/extracted-slides.json"}
                                ),
                            },
                        }
                    ],
                },
                {"content": "I need a bit more time to plan the slides.", "tool_calls": []},
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-append-1",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {
                                        "path": "/output/history-deck.html",
                                        "content": "<section class='slide'><h2>Overview</h2></section></main></body></html>",
                                        "append": True,
                                    }
                                ),
                            },
                        }
                    ],
                },
                {"content": "html complete", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-constrained-html-auto-bootstrap",
                system_prompt="system",
                user_input="Create /output/history-deck.html as an HTML presentation from this PPTX",
                bound_files=[],
                agent_policy={"max_steps": 8},
                version_meta={"bundle_root_path": str(bundle_root)},
                runtime_files=[{"runtime_path": str(pptx_path), "original_name": "history.pptx"}],
            )

        self.assertEqual(result["output"], "html complete")
        self.assertIn("tool_runtime_constrained_html_autobootstrap", result["warnings"])
        self.assertEqual(mock_call_llm.call_count, 5)
        self.assertEqual(fake_session.write_calls[0][0], "/output/history-deck.html")
        self.assertFalse(fake_session.write_calls[0][2])
        self.assertTrue(fake_session.write_calls[0][1].startswith("<!DOCTYPE html>"))
        self.assertEqual(fake_session.write_calls[1][0], "/output/history-deck.html")
        self.assertTrue(fake_session.write_calls[1][2])
        fourth_call_messages = mock_call_llm.call_args_list[3].args[0]
        self.assertTrue(any("已为你创建 `/output/history-deck.html` 的基础 skeleton" in str(msg.get("content")) for msg in fourth_call_messages if isinstance(msg, dict)))
        self.assertIn("<section class='slide'><h2>Overview</h2></section>", fake_session.files["/output/history-deck.html"])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_constrained_html_requires_multiple_writes_before_finish(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            pptx_path = staged_root / "history.pptx"
            _make_fake_pptx(pptx_path, slide_count=20)

            bundle_root = staged_root / "bundle"
            scripts_dir = bundle_root / "scripts"
            scripts_dir.mkdir(parents=True)
            (scripts_dir / "extract-pptx.py").write_text("print('ok')", encoding="utf-8")

            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession(
                files={
                    "/work/extracted/extracted-slides.json": '{"slides":[1,2,3,4,5]}',
                    "/skill/viewport-base.css": "body{}",
                },
            )
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-extract-1",
                            "function": {
                                "name": "execute_command",
                                "arguments": json.dumps(
                                    {
                                        "command": "python3 /skill/scripts/extract-pptx.py /input/history.pptx /work/extracted",
                                    }
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-1",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps(
                                    {"path": "/work/extracted/extracted-slides.json"}
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-2",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps(
                                    {"path": "/work/extracted/extracted-slides.json", "offset": 12_000, "max_chars": 12_000}
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-append-1",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {
                                        "path": "/output/history-deck.html",
                                        "content": "<section class='slide'><h2>Overview</h2></section></main></body></html>",
                                        "append": True,
                                    }
                                ),
                            },
                        }
                    ],
                },
                {"content": "html complete", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-constrained-html-auto-bootstrap-round-limit",
                system_prompt="system",
                user_input="Create /output/history-deck.html as an HTML presentation from this PPTX",
                bound_files=[],
                agent_policy={"max_steps": 8},
                version_meta={"bundle_root_path": str(bundle_root)},
                runtime_files=[{"runtime_path": str(pptx_path), "original_name": "history.pptx"}],
            )

        self.assertEqual(result["output"], "html complete")
        self.assertIn("tool_runtime_constrained_html_autobootstrap", result["warnings"])
        self.assertEqual(mock_call_llm.call_count, 5)
        self.assertEqual(fake_session.write_calls[0][0], "/output/history-deck.html")
        self.assertFalse(fake_session.write_calls[0][2])
        self.assertTrue(fake_session.write_calls[0][1].startswith("<!DOCTYPE html>"))
        fourth_call_messages = mock_call_llm.call_args_list[3].args[0]
        self.assertTrue(any("提取后已经过多轮仍未开始写 `/output/history-deck.html`" in str(msg.get("content")) for msg in fourth_call_messages if isinstance(msg, dict)))
        self.assertTrue(fake_session.write_calls[1][2])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_constrained_html_blocks_skill_reads_after_bootstrap(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            pptx_path = staged_root / "history.pptx"
            _make_fake_pptx(pptx_path, slide_count=20)

            bundle_root = staged_root / "bundle"
            scripts_dir = bundle_root / "scripts"
            scripts_dir.mkdir(parents=True)
            (scripts_dir / "extract-pptx.py").write_text("print('ok')", encoding="utf-8")

            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession(
                files={
                    "/work/extracted/extracted-slides.json": '{"slides":[1,2,3,4,5]}',
                    "/skill/viewport-base.css": "body{}",
                },
            )
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-extract-1",
                            "function": {
                                "name": "execute_command",
                                "arguments": json.dumps(
                                    {
                                        "command": "python3 /skill/scripts/extract-pptx.py /input/history.pptx /work/extracted",
                                    }
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-1",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps(
                                    {"path": "/work/extracted/extracted-slides.json"}
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-2",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps(
                                    {"path": "/work/extracted/extracted-slides.json", "offset": 12_000, "max_chars": 12_000}
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-skill-1",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps(
                                    {"path": "/skill/viewport-base.css"}
                                ),
                            },
                        }
                    ],
                },
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-append-1",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {
                                        "path": "/output/history-deck.html",
                                        "content": "<section class='slide'><h2>Overview</h2></section></main></body></html>",
                                        "append": True,
                                    }
                                ),
                            },
                        }
                    ],
                },
                {"content": "html complete", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-constrained-html-block-skill-read-after-bootstrap",
                system_prompt="system",
                user_input="Create /output/history-deck.html as an HTML presentation from this PPTX",
                bound_files=[],
                agent_policy={"max_steps": 9},
                version_meta={"bundle_root_path": str(bundle_root)},
                runtime_files=[{"runtime_path": str(pptx_path), "original_name": "history.pptx"}],
            )

        self.assertEqual(result["output"], "html complete")
        self.assertIn("tool_runtime_constrained_html_autobootstrap", result["warnings"])
        self.assertIn("tool_runtime_constrained_html_blocked_skill_read_after_bootstrap", result["warnings"])
        self.assertEqual(fake_session.read_calls, [
            ("/work/extracted/extracted-slides.json", 12000, 0),
            ("/work/extracted/extracted-slides.json", 12000, 12000),
        ])
        self.assertEqual(fake_session.write_calls[0][0], "/output/history-deck.html")
        self.assertEqual(fake_session.write_calls[1][0], "/output/history-deck.html")
        self.assertTrue(fake_session.write_calls[1][2])
        fifth_call_messages = mock_call_llm.call_args_list[4].args[0]
        self.assertTrue(any("不要再读取 `/skill` 下的模板或样式文件" in str(msg.get("content")) for msg in fifth_call_messages if isinstance(msg, dict)))

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_truncates_tool_call_batch_to_remaining_budget(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            fake_session = _FakeToolRuntimeSession(files={"/work/data.txt": "abcdefghij"})
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-1",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps({"path": "/work/data.txt"}),
                            },
                        },
                        {
                            "id": "call-list-2",
                            "function": {
                                "name": "list_files",
                                "arguments": json.dumps({"path": "/work"}),
                            },
                        },
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-truncated-batch",
                system_prompt="system",
                user_input="read once only",
                bound_files=[],
                agent_policy={"max_steps": 1},
                version_meta={"bundle_root_path": "/bundle"},
            )

        self.assertEqual(result["output"], "done")
        self.assertIn("tool_runtime_tool_call_batch_truncated", result["warnings"])
        self.assertEqual(fake_session.read_calls, [("/work/data.txt", 12000, 0)])
        second_call_messages = mock_call_llm.call_args_list[1].args[0]
        assistant_with_tools = next(msg for msg in second_call_messages if msg.get("role") == "assistant" and msg.get("tool_calls"))
        self.assertEqual(len(assistant_with_tools["tool_calls"]), 1)

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_recovers_from_malformed_tool_call_without_replaying_history(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        _mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        captured_messages: list[list[dict]] = []
        events: list[dict] = []

        def _mock_llm(messages, tools, **_kwargs):
            captured_messages.append(deepcopy(messages))
            if len(captured_messages) == 1:
                return {
                    "content": "正在准备文件",
                    "tool_calls": [
                        {
                            "id": "bad-call",
                            "function": {"name": "write_file", "arguments": '{"path":"/output/result.txt"'},
                        }
                    ],
                }
            return {"content": "done", "tool_calls": []}

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                execution_budget_shadow_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("malformed tool call must not start sandbox")
            mock_call_llm.side_effect = _mock_llm

            result = run_tool_runtime_agent(
                run_id="run-malformed-recovery",
                system_prompt="system",
                user_input="write a file",
                bound_files=[],
                agent_policy={"max_steps": 4},
                version_meta={"bundle_root_path": "/bundle"},
                progress_callback=events.append,
            )

        self.assertEqual(result["output"], "done")
        self.assertIs(result["trace"]["sandbox_started"], False)
        self.assertIn("tool_call_protocol_recovered", result["warnings"])
        self.assertEqual(result["trace"]["execution_budget_shadow"]["usage"]["frame_total_tool_calls"], 0)
        self.assertFalse(any(msg.get("tool_calls") for msg in captured_messages[1]))
        self.assertFalse(any(msg.get("role") == "tool" for msg in captured_messages[1]))
        self.assertTrue(
            any(
                msg.get("role") == "user"
                and "append=true" in str(msg.get("content") or "")
                for msg in captured_messages[1]
            )
        )
        event_types = [event["event_type"] for event in events]
        self.assertIn("tool_call_protocol_error", event_types)
        self.assertIn("tool_call_protocol_retry", event_types)
        self.assertIn("tool_call_protocol_recovered", event_types)

        # One recovery cycle: error, retry and recovery are correlated by a single
        # incident id across both progress events and the persisted trace, so a
        # client can tell "recovered" from "still broken" without guessing.
        cycle_types = {
            "tool_call_protocol_error",
            "tool_call_protocol_retry",
            "tool_call_protocol_recovered",
        }
        event_ids = {
            event["event_type"]: str(event["payload"].get("protocol_incident_id") or "")
            for event in events
            if event["event_type"] in cycle_types
        }
        self.assertEqual(set(event_ids), cycle_types)
        self.assertEqual(len(set(event_ids.values())), 1)
        incident_id = next(iter(event_ids.values()))
        self.assertTrue(incident_id)
        trace_ids = {
            step["tool"]: str(step.get("protocol_incident_id") or "")
            for step in result["trace"]["steps"]
            if step.get("tool") in cycle_types
        }
        self.assertEqual(set(trace_ids), cycle_types)
        self.assertEqual(set(trace_ids.values()), {incident_id})
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_protocol_exhaustion_is_typed_and_side_effect_free(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
    ):
        from app.services.deep_agent_tool_runtime_service import (
            ToolRuntimeProtocolExhaustedError,
            run_tool_runtime_agent,
        )

        captured_messages: list[list[dict]] = []
        events: list[dict] = []

        def _mock_llm(messages, tools, **_kwargs):
            captured_messages.append(deepcopy(messages))
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": f"bad-{len(captured_messages)}",
                        "function": {"name": "write_file", "arguments": "{bad"},
                    }
                ],
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                execution_budget_shadow_enabled=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError("malformed tool call must not start sandbox")
            mock_call_llm.side_effect = _mock_llm

            with self.assertRaises(ToolRuntimeProtocolExhaustedError) as ctx:
                run_tool_runtime_agent(
                    run_id="run-malformed-exhausted",
                    system_prompt="system",
                    user_input="write a file",
                    bound_files=[],
                    agent_policy={"max_steps": 4},
                    version_meta={"bundle_root_path": "/bundle"},
                    progress_callback=events.append,
                )

        self.assertEqual(len(captured_messages), 3)
        self.assertEqual(ctx.exception.code, "tool_call_protocol_exhausted")
        self.assertEqual(ctx.exception.error_stage, "execution")
        self.assertTrue(ctx.exception.partial_trace)
        shadow = ctx.exception.partial_trace["execution_budget_shadow"]
        self.assertEqual(shadow["usage"]["llm_rounds"], 3)
        self.assertEqual(shadow["usage"]["frame_total_tool_calls"], 0)
        self.assertIn(
            "tool_call_protocol_exhausted",
            [step.get("tool") for step in ctx.exception.partial_trace["steps"]],
        )
        for retry_messages in captured_messages[1:]:
            self.assertFalse(any(msg.get("tool_calls") for msg in retry_messages))
            self.assertFalse(any(msg.get("role") == "tool" for msg in retry_messages))
        self.assertIn("tool_call_protocol_exhausted", [event["event_type"] for event in events])

        # An exhausted cycle is still one cycle: every error/retry/exhausted record
        # shares its id, and nothing ever closes it as recovered.
        cycle_ids = {
            str(event["payload"].get("protocol_incident_id") or "")
            for event in events
            if event["event_type"].startswith("tool_call_protocol_")
        }
        self.assertEqual(len(cycle_ids), 1)
        incident_id = next(iter(cycle_ids))
        self.assertTrue(incident_id)
        exhausted_steps = [
            step for step in ctx.exception.partial_trace["steps"]
            if step.get("tool") == "tool_call_protocol_exhausted"
        ]
        self.assertEqual(len(exhausted_steps), 1)
        self.assertEqual(exhausted_steps[0]["protocol_incident_id"], incident_id)
        self.assertEqual(
            [
                event["event_type"] for event in events
                if event["event_type"] == "tool_call_protocol_recovered"
            ],
            [],
        )
        mock_create_session.assert_not_called()

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_protocol_errors_reset_after_valid_tool_round(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        events: list[dict] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir
            fake_session = _FakeToolRuntimeSession(files={"/work/data.txt": "abcdefghij"})
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {"content": "```python\nprint('bad')\n```", "tool_calls": []},
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-1",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps({"path": "/work/data.txt"}),
                            },
                        }
                    ],
                },
                {"content": "```python\nprint('bad again')\n```", "tool_calls": []},
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-2",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps({"path": "/work/data.txt", "offset": 1}),
                            },
                        }
                    ],
                },
                {"content": "```python\nprint('still bad')\n```", "tool_calls": []},
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-3",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps({"path": "/work/data.txt", "offset": 2}),
                            },
                        }
                    ],
                },
                {"content": "done", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-protocol-reset",
                system_prompt="system",
                user_input="keep going",
                bound_files=[],
                agent_policy={"max_steps": 5},
                version_meta={"bundle_root_path": "/bundle"},
                progress_callback=events.append,
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual(result["warnings"].count("tool_runtime_protocol_error: code_block_detected"), 3)
        self.assertEqual(fake_session.read_calls, [
            ("/work/data.txt", 12000, 0),
            ("/work/data.txt", 12000, 1),
            ("/work/data.txt", 12000, 2),
        ])

        # Three independent cycles: the id is stable inside a cycle and a new one
        # is issued after each recovery, so a later failure cannot be silenced by
        # an earlier recovery.
        cycles: list[tuple[str, str]] = []
        pending: str | None = None
        for step in result["trace"]["steps"]:
            incident_id = str(step.get("protocol_incident_id") or "")
            if step.get("tool") == "protocol_error":
                self.assertTrue(incident_id)
                pending = incident_id
            elif step.get("tool") == "tool_call_protocol_recovered":
                self.assertIsNotNone(pending)
                cycles.append((pending or "", incident_id))
                pending = None
        self.assertEqual(len(cycles), 3)
        for error_id, recovered_id in cycles:
            self.assertEqual(error_id, recovered_id)
        self.assertEqual(len({error_id for error_id, _ in cycles}), 3)

        recovered_event_ids = [
            str(event["payload"].get("protocol_incident_id") or "")
            for event in events
            if event["event_type"] == "tool_call_protocol_recovered"
        ]
        self.assertEqual(recovered_event_ids, [recovered_id for _, recovered_id in cycles])

    @patch("app.services.deep_agent_tool_runtime_service._persist_artifacts", side_effect=lambda run_id, output_dir, artifacts: artifacts)
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_tool_runtime_constrained_html_requires_multiple_writes_before_finish(
        self,
        mock_settings,
        mock_call_llm,
        mock_create_session,
        mock_stage_input,
        mock_cleanup,
        mock_persist,
    ):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            pptx_path = staged_root / "history.pptx"
            _make_fake_pptx(pptx_path, slide_count=20)

            bundle_root = staged_root / "bundle"
            scripts_dir = bundle_root / "scripts"
            scripts_dir.mkdir(parents=True)
            (scripts_dir / "extract-pptx.py").write_text("print('ok')", encoding="utf-8")

            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
            )
            mock_stage_input.return_value = input_dir

            fake_session = _FakeToolRuntimeSession()
            mock_create_session.return_value = fake_session
            mock_call_llm.side_effect = [
                {"content": "I will think about the design first.", "tool_calls": []},
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-1",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {"path": "/output/history-deck.html", "content": "<html><body>"}
                                ),
                            },
                        }
                    ],
                },
                {"content": "The deck is basically done.", "tool_calls": []},
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-write-2",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps(
                                    {
                                        "path": "/output/history-deck.html",
                                        "content": "<section>slides</section></body></html>",
                                        "append": True,
                                    }
                                ),
                            },
                        }
                    ],
                },
                {"content": "html complete", "tool_calls": []},
            ]

            result = run_tool_runtime_agent(
                run_id="run-constrained-html",
                system_prompt="system",
                user_input="Create /output/history-deck.html as an HTML presentation from this PPTX",
                bound_files=[],
                agent_policy={"max_steps": 8},
                version_meta={"bundle_root_path": str(bundle_root)},
                runtime_files=[{"runtime_path": str(pptx_path), "original_name": "history.pptx"}],
            )

        self.assertEqual(result["output"], "html complete")
        self.assertEqual(mock_call_llm.call_count, 5)
        second_call_messages = mock_call_llm.call_args_list[1].args[0]
        fourth_call_messages = mock_call_llm.call_args_list[3].args[0]
        self.assertTrue(any("HTML 受限模式未完成" in str(msg.get("content")) for msg in second_call_messages if isinstance(msg, dict)))
        self.assertTrue(any("HTML 受限模式未完成" in str(msg.get("content")) for msg in fourth_call_messages if isinstance(msg, dict)))
        self.assertEqual(
            fake_session.files["/output/history-deck.html"],
            "<html><body><section>slides</section></body></html>",
        )


class TestGeneralRunJanitor(unittest.TestCase):

    @patch(f"{_SVC}.fetch_one", return_value={"run_id": "run-1"})
    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_all")
    def test_janitor_cleanup_stale_general_runs_marks_failed_and_releases_lease(
        self,
        mock_fetch_all,
        mock_execute,
        mock_append_event,
        mock_terminal_update,
    ):
        from app.services.general_task_service import janitor_cleanup_stale_general_runs

        conn = _mock_conn()
        mock_fetch_all.return_value = [
            {
                "run_id": "run-1",
                "status": "running",
                "scheduled_task_id": "task-1",
                "activity_at": "2026-03-24T00:00:00+00:00",
            }
        ]

        cleaned = janitor_cleanup_stale_general_runs(conn, max_age_hours=2)

        self.assertEqual(cleaned, 1)
        sqls = [call.args[1] for call in mock_execute.call_args_list]
        self.assertIn("UPDATE general_runs", mock_terminal_update.call_args.args[1])
        self.assertIn("RETURNING run_id", mock_terminal_update.call_args.args[1])
        self.assertTrue(any("UPDATE scheduled_tasks" in sql for sql in sqls))
        mock_append_event.assert_called_once()
        conn.commit.assert_called_once()

    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_all", return_value=[])
    def test_janitor_cleanup_stale_general_runs_noop_when_no_rows(
        self,
        _mock_fetch_all,
        mock_execute,
        mock_append_event,
    ):
        from app.services.general_task_service import janitor_cleanup_stale_general_runs

        conn = _mock_conn()
        cleaned = janitor_cleanup_stale_general_runs(conn, max_age_hours=2)

        self.assertEqual(cleaned, 0)
        mock_execute.assert_not_called()
        mock_append_event.assert_not_called()
        conn.commit.assert_not_called()


class TestGeneralRunEvents(unittest.TestCase):

    def test_append_general_run_event_retries_on_seq_conflict(self):
        from app.services.general_run_event_service import append_general_run_event

        conn = MagicMock()
        first = MagicMock()
        first.fetchone.return_value = None
        second = MagicMock()
        second.fetchone.return_value = (2,)
        conn.execute.side_effect = [first, second]

        event = append_general_run_event(
            conn,
            "run-1",
            event_type="progress",
            status="running",
            label="step",
            payload={"ok": True},
        )

        self.assertEqual(event["seq"], 2)
        self.assertEqual(conn.execute.call_count, 2)


# ─── 10. Runnable judgment in chat list_review_skills ──────────────────


class TestChatListSkillsRunnable(unittest.TestCase):

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all")
    @patch("app.services.skill_service.list_skills")
    def test_deep_agent_failed_not_runnable(self, mock_list, mock_fetch_all, mock_get_conn):
        from app.llm.chat_tools import execute_list_skills

        cm = MagicMock()
        cm.__enter__ = MagicMock(return_value=MagicMock())
        cm.__exit__ = MagicMock(return_value=False)
        mock_get_conn.return_value = cm

        mock_list.return_value = [
            {"skill_id": "sk-1", "skill_name": "Agent Skill", "skill_code": "AG01",
             "skill_category": "general", "applicable_review_type": "general",
             "execution_profile": "general_flexible"},
        ]
        mock_fetch_all.return_value = [
            {"skill_id": "sk-1", "runtime_mode": "deep_agent", "runtime_status": "failed"},
        ]

        result = json.loads(execute_list_skills({"keyword": ""}))
        sk = result["skills"][0]
        self.assertFalse(sk["runnable"])

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all")
    @patch("app.services.skill_service.list_skills")
    def test_deep_agent_ready_is_runnable(self, mock_list, mock_fetch_all, mock_get_conn):
        from app.llm.chat_tools import execute_list_skills

        cm = MagicMock()
        cm.__enter__ = MagicMock(return_value=MagicMock())
        cm.__exit__ = MagicMock(return_value=False)
        mock_get_conn.return_value = cm

        mock_list.return_value = [
            {"skill_id": "sk-1", "skill_name": "Agent Skill", "skill_code": "AG01",
             "skill_category": "general", "applicable_review_type": "general",
             "execution_profile": "general_flexible"},
        ]
        mock_fetch_all.return_value = [
            {"skill_id": "sk-1", "runtime_mode": "deep_agent", "runtime_status": "ready"},
        ]

        result = json.loads(execute_list_skills({"keyword": ""}))
        sk = result["skills"][0]
        self.assertTrue(sk["runnable"])


# ─── 11. Schema validation ──────────────────────────────────────────


class TestSchemaValidation(unittest.TestCase):

    def test_create_skill_version_request_accepts_runtime_mode(self):
        from app.schemas.skills import CreateSkillVersionRequest

        req = CreateSkillVersionRequest(
            version_label="v1",
            runtime_mode="deep_agent",
            agent_policy={"allow_code_execution": True, "max_steps": 12, "sandbox_image": "test:latest"},
        )
        self.assertEqual(req.runtime_mode, "deep_agent")
        self.assertIsNotNone(req.agent_policy)

    def test_create_skill_version_request_default_runtime_mode(self):
        from app.schemas.skills import CreateSkillVersionRequest

        req = CreateSkillVersionRequest(version_label="v1")
        self.assertEqual(req.runtime_mode, "default")
        self.assertIsNone(req.agent_policy)

    def test_create_skill_version_request_accepts_platform_authoring_fields(self):
        from app.schemas.skills import CreateSkillVersionRequest

        req = CreateSkillVersionRequest(
            version_label="v1",
            section_schema={"sections": []},
            facts_contract={"required_facts": ["chief_complaint"]},
            report_template={"sections": [{"key": "summary"}]},
            authoring_meta={"checkpoints": ["draft"]},
        )
        self.assertEqual(req.section_schema, {"sections": []})
        self.assertEqual(req.facts_contract, {"required_facts": ["chief_complaint"]})
        self.assertEqual(req.report_template, {"sections": [{"key": "summary"}]})
        self.assertEqual(req.authoring_meta, {"checkpoints": ["draft"]})

    def test_create_skill_request_has_no_runtime_mode(self):
        from app.schemas.skills import CreateSkillRequest

        req = CreateSkillRequest(
            skill_name="test",
            skill_code="test",
            skill_category="general",
            applicable_review_type="general",
        )
        self.assertFalse(hasattr(req, "runtime_mode"))

    def test_general_task_request_has_safe_mode(self):
        from app.schemas.general_tasks import GeneralTaskRequest

        req = GeneralTaskRequest(input_text="test", safe_mode=True)
        self.assertTrue(req.safe_mode)

    def test_general_task_detail_response_has_runtime_fields(self):
        from app.schemas.general_tasks import GeneralTaskDetailResponse

        resp = GeneralTaskDetailResponse(
            run_id="r1",
            skill_id="sk-1",
            status="success",
            runtime_mode="deep_agent",
            created_at="2026-01-01",
        )
        self.assertEqual(resp.runtime_mode, "deep_agent")
        self.assertEqual(resp.artifacts, [])
        self.assertEqual(resp.warnings, [])


# ─── 12. Version runnable check ──────────────────────────────────────


class TestVersionRunnable(unittest.TestCase):

    def test_default_version_always_runnable(self):
        from app.services.general_task_service import _is_version_runnable

        self.assertTrue(_is_version_runnable({"runtime_mode": "default"}))
        self.assertTrue(_is_version_runnable({"runtime_mode": None}))
        self.assertTrue(_is_version_runnable({}))

    def test_deep_agent_ready_is_runnable(self):
        from app.services.general_task_service import _is_version_runnable

        self.assertTrue(_is_version_runnable({
            "runtime_mode": "deep_agent",
            "runtime_status": "ready",
        }))

    def test_deep_agent_failed_not_runnable(self):
        from app.services.general_task_service import _is_version_runnable

        self.assertFalse(_is_version_runnable({
            "runtime_mode": "deep_agent",
            "runtime_status": "failed",
        }))

    def test_deep_agent_null_status_not_runnable(self):
        from app.services.general_task_service import _is_version_runnable

        self.assertFalse(_is_version_runnable({
            "runtime_mode": "deep_agent",
            "runtime_status": None,
        }))


# ─── 13. Create version with runtime_mode ────────────────────────────


class TestCreateVersionRuntimeMode(unittest.TestCase):

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_invalid_runtime_mode_rejected(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.return_value = {
            "skill_id": "sk-1",
            "execution_profile": "general_flexible",
        }

        with self.assertRaises(ValueError) as ctx:
            create_skill_version(
                _mock_conn(), "sk-1",
                {"runtime_mode": "invalid_mode", "version_label": "v1"},
            )
        self.assertIn("invalid runtime_mode", str(ctx.exception))

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_deep_agent_version_created(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.return_value = {
            "skill_id": "sk-1",
            "execution_profile": "general_flexible",
        }

        vid = create_skill_version(
            _mock_conn(), "sk-1",
            {
                "runtime_mode": "deep_agent",
                "version_label": "v1",
                "agent_policy": {"allow_code_execution": True, "max_steps": 12, "sandbox_image": "test:latest"},
            },
        )
        self.assertTrue(vid)

        # Verify INSERT includes runtime_mode and agent_policy_json
        insert_call = mock_exec.call_args
        insert_sql = insert_call[0][1]
        self.assertIn("runtime_mode", insert_sql)
        self.assertIn("agent_policy_json", insert_sql)

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_platform_fields_carry_forward_when_omitted(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            {
                "skill_id": "sk-1",
                "execution_profile": "medical_strict",
                "skill_scope": "case",
            },
            {
                "execution_protocol": "code_block_v1",
                "bundle_root_path": None,
            },
            {
                "section_schema_json": dumps_json({"sections": [{"code": "admission_note"}]}),
                "facts_contract_json": dumps_json({"required_facts": ["chief_complaint"]}),
                "report_template_json": dumps_json({"sections": [{"key": "summary"}]}),
                "authoring_meta_json": dumps_json({"checkpoints": ["draft"]}),
            },
        ]

        create_skill_version(
            _mock_conn(),
            "sk-1",
            {"version_label": "v1"},
        )

        params = mock_exec.call_args[0][2]
        self.assertEqual(json.loads(params[9]), {"sections": [{"code": "admission_note"}]})
        self.assertEqual(json.loads(params[10]), {"required_facts": ["chief_complaint"]})
        self.assertEqual(json.loads(params[11]), {"sections": [{"key": "summary"}]})
        self.assertEqual(json.loads(params[12]), {"checkpoints": ["draft"]})

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_platform_fields_preserve_explicit_empty_object_over_carry_forward(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            {
                "skill_id": "sk-1",
                "execution_profile": "medical_strict",
                "skill_scope": "case",
            },
            {
                "execution_protocol": "code_block_v1",
                "bundle_root_path": None,
            },
            {
                "section_schema_json": dumps_json({"sections": [{"code": "admission_note"}]}),
                "facts_contract_json": dumps_json({"required_facts": ["chief_complaint"]}),
                "report_template_json": dumps_json({"sections": [{"key": "summary"}]}),
                "authoring_meta_json": dumps_json({"checkpoints": ["draft"]}),
            },
        ]

        create_skill_version(
            _mock_conn(),
            "sk-1",
            {
                "version_label": "v1",
                "section_schema": {},
                "report_template": {},
            },
        )

        params = mock_exec.call_args[0][2]
        self.assertEqual(json.loads(params[9]), {})
        self.assertEqual(json.loads(params[11]), {})
        self.assertEqual(json.loads(params[10]), {"required_facts": ["chief_complaint"]})
        self.assertEqual(json.loads(params[12]), {"checkpoints": ["draft"]})

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_non_compilation_edits_carry_forward_previous_compiled_dsl(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            {
                "skill_id": "sk-1",
                "execution_profile": "medical_strict",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "applicable_review_type": "chart_qc_case_review",
            },
            {
                "execution_protocol": "code_block_v1",
                "bundle_root_path": None,
            },
            {
                "section_schema_json": dumps_json({"sections": [{"code": "admission_note"}]}),
                "facts_contract_json": dumps_json({"required_facts": ["chief_complaint"]}),
                "report_template_json": dumps_json({"sections": [{"key": "summary"}]}),
                "authoring_meta_json": dumps_json({"compat_mode": "legacy_chart_qc_defaults"}),
                "input_schema_json": dumps_json({"source": "prompt_editor", "fields": []}),
                "output_schema_json": dumps_json(
                    {"source": "prompt_editor", "model_config": {"model": "", "temperature": 0.7, "max_tokens": 4096}}
                ),
                "skill_config_json": dumps_json(
                    {
                        "run_contract": {
                            "needs_case": True,
                            "supports_case_upload": True,
                            "needs_data_source": False,
                            "needs_kb_selector": True,
                            "needs_rule_selector": True,
                        },
                        "required_case_views": [],
                        "required_assets": [],
                        "derived_views": {
                            "enabled": False,
                            "optional_views": [],
                            "required_local_views": [],
                            "persistence": "run_local",
                        },
                    }
                ),
                "rule_templates_json": dumps_json([]),
                "risk_mapping_rules_json": dumps_json([]),
                "compiled_dsl_json": dumps_json({"rules": [{"rule_id": "seed_chart_qc_overview"}]}),
                "validation_result": "pass",
                "validation_messages_json": dumps_json([]),
                "logic_notes": "same prompt",
                "runtime_mode": "default",
            },
        ]

        create_skill_version(
            _mock_conn(),
            "sk-1",
            {
                "version_label": "v1",
                "logic_notes": "same prompt",
                "input_schema": {"source": "prompt_editor", "fields": []},
                "output_schema": {
                    "source": "prompt_editor",
                    "model_config": {"model": "", "temperature": 0.7, "max_tokens": 4096},
                },
                "skill_config": {
                    "run_contract": {
                        "needs_case": True,
                        "supports_case_upload": True,
                        "needs_data_source": False,
                        "needs_kb_selector": True,
                        "needs_rule_selector": True,
                    },
                    "required_case_views": [],
                    "required_assets": [],
                    "derived_views": {
                        "enabled": False,
                        "optional_views": [],
                        "required_local_views": [],
                        "persistence": "run_local",
                    },
                },
                "authoring_meta": {"compat_mode": "new-mode"},
            },
        )

        params = mock_exec.call_args[0][2]
        self.assertEqual(json.loads(params[16]), {"rules": [{"rule_id": "seed_chart_qc_overview"}]})
        self.assertEqual(params[17], "pass")
        self.assertEqual(json.loads(params[18]), [])

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_non_compilation_edits_fall_back_to_latest_non_empty_compiled_dsl(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            {
                "skill_id": "sk-1",
                "execution_profile": "medical_strict",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "applicable_review_type": "chart_qc_case_review",
            },
            {
                "execution_protocol": "code_block_v1",
                "bundle_root_path": None,
            },
            {
                "section_schema_json": dumps_json({"sections": [{"code": "admission_note"}]}),
                "facts_contract_json": dumps_json({"required_facts": ["chief_complaint"]}),
                "report_template_json": dumps_json({"sections": [{"key": "summary"}]}),
                "authoring_meta_json": dumps_json({"compat_mode": "legacy_chart_qc_defaults"}),
                "input_schema_json": dumps_json({"source": "prompt_editor", "fields": []}),
                "output_schema_json": dumps_json(
                    {"source": "prompt_editor", "model_config": {"model": "", "temperature": 0.7, "max_tokens": 4096}}
                ),
                "skill_config_json": dumps_json(
                    {
                        "run_contract": {
                            "needs_case": True,
                            "supports_case_upload": True,
                            "needs_data_source": False,
                            "needs_kb_selector": True,
                            "needs_rule_selector": True,
                        },
                        "required_case_views": [],
                        "required_assets": [],
                        "derived_views": {
                            "enabled": False,
                            "optional_views": [],
                            "required_local_views": [],
                            "persistence": "run_local",
                        },
                    }
                ),
                "rule_templates_json": dumps_json([]),
                "risk_mapping_rules_json": dumps_json([]),
                "compiled_dsl_json": dumps_json({}),
                "validation_result": "warn",
                "validation_messages_json": dumps_json(["not compiled"]),
                "logic_notes": "same prompt",
                "runtime_mode": "default",
            },
            {
                "input_schema_json": dumps_json({"source": "prompt_editor", "fields": []}),
                "output_schema_json": dumps_json(
                    {"source": "prompt_editor", "model_config": {"model": "", "temperature": 0.7, "max_tokens": 4096}}
                ),
                "skill_config_json": dumps_json(
                    {
                        "run_contract": {
                            "needs_case": True,
                            "supports_case_upload": True,
                            "needs_data_source": False,
                            "needs_kb_selector": True,
                            "needs_rule_selector": True,
                        },
                        "required_case_views": [],
                        "required_assets": [],
                        "derived_views": {
                            "enabled": False,
                            "optional_views": [],
                            "required_local_views": [],
                            "persistence": "run_local",
                        },
                    }
                ),
                "rule_templates_json": dumps_json([]),
                "risk_mapping_rules_json": dumps_json([]),
                "compiled_dsl_json": dumps_json({"rules": [{"rule_id": "seed_chart_qc_overview"}]}),
                "validation_result": "pass",
                "validation_messages_json": dumps_json([]),
                "logic_notes": "same prompt",
                "runtime_mode": "default",
            },
        ]

        create_skill_version(
            _mock_conn(),
            "sk-1",
            {
                "version_label": "v1",
                "logic_notes": "same prompt",
                "input_schema": {"source": "prompt_editor", "fields": []},
                "output_schema": {
                    "source": "prompt_editor",
                    "model_config": {"model": "", "temperature": 0.7, "max_tokens": 4096},
                },
                "skill_config": {
                    "run_contract": {
                        "needs_case": True,
                        "supports_case_upload": True,
                        "needs_data_source": False,
                        "needs_kb_selector": True,
                        "needs_rule_selector": True,
                    },
                    "required_case_views": [],
                    "required_assets": [],
                    "derived_views": {
                        "enabled": False,
                        "optional_views": [],
                        "required_local_views": [],
                        "persistence": "run_local",
                    },
                },
                "authoring_meta": {"compat_mode": "new-mode"},
            },
        )

        params = mock_exec.call_args[0][2]
        self.assertEqual(json.loads(params[16]), {"rules": [{"rule_id": "seed_chart_qc_overview"}]})
        self.assertEqual(params[17], "pass")
        self.assertEqual(json.loads(params[18]), [])

    @patch(f"{_SKILL_SVC}.fetch_one")
    @patch(f"{_SKILL_SVC}.execute")
    def test_chart_qc_defaults_backfill_when_previous_platform_fields_missing(self, mock_exec, mock_fetch):
        from app.services.skill_service import create_skill_version

        mock_fetch.side_effect = [
            {
                "skill_id": "sk-1",
                "execution_profile": "general_flexible",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "applicable_review_type": "chart_qc_case_review",
            },
            {
                "execution_protocol": "tool_runtime_v1",
                "bundle_root_path": "/tmp/bundle",
            },
            {
                "section_schema_json": None,
                "facts_contract_json": None,
                "report_template_json": None,
                "authoring_meta_json": None,
            },
            {
                "output_schema_json": json.dumps({}),
                "logic_notes": "",
            },
        ]

        create_skill_version(
            _mock_conn(),
            "sk-1",
            {
                "version_label": "v1",
                "runtime_mode": "deep_agent",
                "logic_notes": "# 病历质控",
                "agent_policy": {"max_steps": 12},
            },
        )

        params = mock_exec.call_args[0][2]
        self.assertEqual(json.loads(params[9])["schema_id"], "inpatient_cn_base_v1")
        self.assertEqual(json.loads(params[10])["contract_id"], "chart_qc_inpatient_v1")
        self.assertEqual(json.loads(params[11])["template_id"], "chart_qc_inpatient_v1")
        self.assertEqual(json.loads(params[12])["compat_mode"], "legacy_chart_qc_defaults")


# ─── 14. Warnings persistence ─────────────────────────────────────────


class TestWarningsPersistence(unittest.TestCase):

    def setUp(self):
        self._orig = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        from app.core.config import get_settings
        get_settings.cache_clear()

    def tearDown(self):
        if self._orig is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = self._orig
        from app.core.config import get_settings
        get_settings.cache_clear()

    @patch(f"{_SVC}.execute")
    def test_sync_run_persists_warnings(self, mock_exec):
        """Warnings from execution result are stored in UPDATE SQL."""
        from app.services.general_task_service import run_skill_sync

        conn = _mock_conn()
        version = {
            "skill_version_id": "sv-1", "skill_id": "sk-1",
            "runtime_mode": "default",
            "logic_notes": "prompt",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
        }

        run_skill_sync(conn, skill_id="sk-1", version=version, input_text="test", lifecycle_enforcement="allow_non_active", run_purpose="eval")

        # The UPDATE call should include warnings_json
        update_calls = [c for c in conn.execute.call_args_list if "UPDATE general_runs" in str(c)]
        self.assertTrue(len(update_calls) >= 1)
        self.assertTrue(any("warnings_json" in c[0][0] for c in update_calls))

    @patch(f"{_SVC}._execute_default", return_value={"output": "ok", "artifacts": [], "warnings": ["tool_warning"]})
    @patch(f"{_SVC}._build_skill_runtime_tools", return_value=([], {}, None))
    @patch(f"{_SVC}._resolve_runtime_files_with_warnings", return_value=([{"file_id": "good-file", "stored_path": "/tmp/good.txt"}], ["runtime_file_skipped:bad-file(FILE_MISSING)"]))
    def test_sync_run_surfaces_runtime_file_warnings(
        self,
        mock_resolve_runtime_files,
        mock_build_tools,
        mock_execute_default,
    ):
        from app.services.general_task_service import run_skill_sync

        conn = _mock_conn()
        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "runtime_mode": "default",
            "logic_notes": "prompt",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
        }

        result = run_skill_sync(
            conn,
            skill_id="sk-1",
            version=version,
            input_text="test",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
            runtime_file_ids=["good-file", "bad-file"],
        )

        self.assertIn("tool_warning", result["warnings"])
        self.assertIn("runtime_file_skipped:bad-file(FILE_MISSING)", result["warnings"])

    def test_get_general_task_reads_warnings(self):
        """get_general_task() parses warnings_json from DB row."""
        from app.services.general_task_service import get_general_task

        mock_conn = MagicMock()
        with patch(f"{_SVC}.fetch_one") as mock_fetch:
            mock_fetch.return_value = {
                "run_id": "r1", "skill_id": "sk-1", "user_id": "u1",
                "status": "success",
                "engine_profile": "general_flexible", "runtime_mode": "deep_agent",
                "output": "result", "error_text": None, "error_stage": None,
                "output_artifacts_json": None,
                "warnings_json": json.dumps(["Step 2: command failed (exit=1)"]),
                "started_at": None, "ended_at": None, "duration_ms": None,
                "created_at": "2026-01-01",
            }
            result = get_general_task(mock_conn, "r1")

        self.assertEqual(result["warnings"], ["Step 2: command failed (exit=1)"])

    def test_get_general_task_empty_warnings(self):
        """get_general_task() returns [] when warnings_json is null."""
        from app.services.general_task_service import get_general_task

        mock_conn = MagicMock()
        with patch(f"{_SVC}.fetch_one") as mock_fetch:
            mock_fetch.return_value = {
                "run_id": "r1", "skill_id": "sk-1", "user_id": "u1",
                "status": "success",
                "engine_profile": "general_flexible", "runtime_mode": "default",
                "output": "result", "error_text": None, "error_stage": None,
                "output_artifacts_json": None, "warnings_json": None,
                "started_at": None, "ended_at": None, "duration_ms": None,
                "created_at": "2026-01-01",
            }
            result = get_general_task(mock_conn, "r1")

        self.assertEqual(result["warnings"], [])

    @patch(f"{_SVC}.build_general_run_trace_payload", return_value={})
    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.get_conn")
    @patch(f"{_SVC}._enrich_version_with_skill_metadata", side_effect=lambda conn, version, skill_id=None: version)
    @patch(
        f"{_SVC}._resolve_runtime_files_with_warnings",
        return_value=([{"file_id": "good-file", "stored_path": "/tmp/good.txt"}], ["runtime_file_skipped:bad-file(FILE_MISSING)"]),
    )
    @patch(
        f"{_SVC}._execute_workflow",
        return_value={"output": "ok", "status": "success", "warnings": ["workflow_warning"], "workflow_trace": []},
    )
    def test_background_workflow_persists_runtime_file_warnings(
        self,
        mock_execute_workflow,
        mock_resolve_runtime_files,
        mock_enrich,
        mock_get_conn,
        mock_fetch_one,
        mock_execute,
        mock_append_event,
        mock_build_trace,
    ):
        from app.services.general_task_service import _run_task

        conn = _mock_conn()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        mock_get_conn.return_value = ctx
        mock_fetch_one.return_value = {
            "bound_files_snapshot_json": None,
            "input_files_json": json.dumps(["good-file", "bad-file"]),
            "user_id": "u1",
            "caller_is_admin": 0,
            "file_role_context_snapshot": "",
            "run_purpose": "production_review",
            "skill_status": "published",
            "skill_archived_at": None,
        }
        version = {
            "skill_id": "sk-1",
            "runtime_mode": "workflow",
            "compiled_dsl_json": json.dumps({"format": "workflow_v1"}),
        }

        _run_task("run-1", {"input_text": "hello", "safe_mode": False}, version)

        self.assertEqual(mock_execute_workflow.call_args.kwargs["runtime_file_ids"], ["good-file"])
        update_calls = [c for c in mock_fetch_one.call_args_list if "UPDATE general_runs" in c.args[1]]
        warnings_json = update_calls[-1].args[2][9]
        self.assertIn("workflow_warning", json.loads(warnings_json))
        self.assertIn("runtime_file_skipped:bad-file(FILE_MISSING)", json.loads(warnings_json))

    @patch(f"{_SVC}.build_general_run_trace_payload", return_value={})
    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.get_conn")
    @patch(f"{_SVC}._enrich_version_with_skill_metadata", side_effect=lambda conn, version, skill_id=None: version)
    @patch(
        f"{_SVC}._resolve_runtime_files_with_warnings",
        return_value=([{"file_id": "good-file", "stored_path": "/tmp/good.txt"}], ["runtime_file_skipped:bad-file(FILE_MISSING)"]),
    )
    @patch(f"{_SVC}._execute_default", return_value={"output": "ok", "status": "success", "warnings": ["tool_warning"]})
    @patch(f"{_SVC}._build_skill_runtime_tools", return_value=([], {}, []))
    def test_background_default_persists_runtime_file_warnings(
        self,
        mock_build_tools,
        mock_execute_default,
        mock_resolve_runtime_files,
        mock_enrich,
        mock_get_conn,
        mock_fetch_one,
        mock_execute,
        mock_append_event,
        mock_build_trace,
    ):
        from app.services.general_task_service import _run_task

        conn = _mock_conn()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        mock_get_conn.return_value = ctx
        mock_fetch_one.return_value = {
            "bound_files_snapshot_json": None,
            "input_files_json": json.dumps(["good-file", "bad-file"]),
            "user_id": "u1",
            "caller_is_admin": 0,
            "file_role_context_snapshot": "",
            "run_purpose": "production_review",
            "skill_status": "published",
            "skill_archived_at": None,
        }
        version = {
            "skill_id": "sk-1",
            "runtime_mode": "default",
            "compiled_dsl_json": None,
        }

        _run_task("run-2", {"input_text": "hello", "options": {}}, version)

        self.assertEqual(mock_build_tools.call_args.kwargs["runtime_files"], [{"file_id": "good-file", "stored_path": "/tmp/good.txt"}])
        update_calls = [c for c in mock_fetch_one.call_args_list if "UPDATE general_runs" in c.args[1]]
        warnings_json = update_calls[-1].args[2][9]
        self.assertIn("tool_warning", json.loads(warnings_json))
        self.assertIn("runtime_file_skipped:bad-file(FILE_MISSING)", json.loads(warnings_json))

    @patch(f"{_SVC}.build_general_run_trace_payload", return_value={})
    @patch(f"{_SVC}.append_general_run_event")
    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.get_conn")
    @patch(f"{_SVC}._build_file_role_context", return_value={"system": "", "data": ""})
    @patch(f"{_SVC}._enrich_version_with_skill_metadata", side_effect=lambda conn, version, skill_id=None: version)
    @patch(f"{_SVC}._execute_default", return_value={"output": "ok", "status": "success", "warnings": []})
    @patch(f"{_SVC}._build_skill_runtime_tools", return_value=([], {}, None))
    def test_background_eval_run_purpose_allows_non_active_skill(
        self,
        mock_build_tools,
        mock_execute_default,
        mock_enrich,
        mock_build_file_role_context,
        mock_get_conn,
        mock_fetch_one,
        mock_execute,
        mock_append_event,
        mock_build_trace,
    ):
        from app.services.general_task_service import _run_task

        conn = _mock_conn()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        mock_get_conn.return_value = ctx
        mock_fetch_one.return_value = {
            "bound_files_snapshot_json": None,
            "input_files_json": None,
            "user_id": "eval-system",
            "caller_is_admin": 0,
            "file_role_context_snapshot": "",
            "run_purpose": "eval",
            "skill_status": "draft",
            "skill_archived_at": None,
        }
        version = {
            "skill_id": "sk-1",
            "runtime_mode": "default",
            "compiled_dsl_json": None,
        }

        _run_task("run-eval", {"input_text": "hello", "options": {}}, version)

        mock_build_tools.assert_called_once()
        mock_execute_default.assert_called_once()


# ─── 15. Caller identity propagation ─────────────────────────────────


class TestCallerIdentityPropagation(unittest.TestCase):
    """Verify resolve_bound_files receives caller context."""

    @patch(f"{_AGENT_SVC}.resolve_bound_files", return_value=[
        {"file_id": "f1", "stored_path": "/a.pdf", "file_sha256": "abc"},
    ])
    @patch(f"{_SVC}.fetch_all", return_value=[])
    @patch(f"{_SVC}.fetch_one")
    @patch(f"{_SVC}.execute")
    def test_create_general_task_passes_user_to_resolve(self, mock_exec, mock_fetch, mock_fetch_all, mock_resolve):
        from app.services.general_task_service import create_general_task

        mock_fetch.side_effect = [
            {"skill_id": "sk-1", "execution_profile": "general_flexible", "status": "published", "skill_name": "t"},
            {
                "skill_version_id": "sv-1", "skill_id": "sk-1",
                "runtime_mode": "deep_agent", "runtime_status": "ready",
                "is_published": 1,
            },
            None,  # has_data_tables check
        ]

        create_general_task(
            _mock_conn(),
            {"skill_id": "sk-1", "input_text": "test"},
            user_id="caller-u1",
            is_admin=True,
        )

        # Verify resolve_bound_files was called with caller context
        mock_resolve.assert_called_once_with(
            unittest.mock.ANY, "sk-1", user_id="caller-u1", is_admin=True,
            selected_doc_ids=[], selected_collection_ids=[],
        )


# ─── 16. Agent loop context preservation (regression for fabrication bug) ──


class TestAgentLoopContextPreservation(unittest.TestCase):
    """Regression: subsequent LLM calls must preserve full instructions + user_input."""

    def _make_mocks(self):
        mock_settings = MagicMock(
            sandbox_image="python:3.11-slim",
            sandbox_timeout_seconds=30,
            sandbox_staged_dir="/tmp/staged",
            storage_root="/tmp/storage",
            sandbox_host_storage_root="",
            deep_agent_planning=True,
            deep_agent_context_compression=False,
        )
        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.collect_output_artifacts.return_value = []
        mock_session.last_stdout_was_truncated = False
        return mock_settings, mock_session

    def _run_deep_agent_network_policy(self, agent_policy: dict) -> bool:
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks()
        with tempfile.TemporaryDirectory() as tmpdir:
            input_dir = Path(tmpdir) / "input"
            input_dir.mkdir()
            mock_settings_obj.sandbox_staged_dir = str(Path(tmpdir) / "staged")
            mock_settings_obj.storage_root = str(Path(tmpdir) / "storage")
            with patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
                 patch(f"{_AGENT_SVC}.stage_input_files", return_value=input_dir), \
                 patch(f"{_AGENT_SVC}.get_settings", return_value=mock_settings_obj), \
                 patch("app.services.sandbox_backend_adapter.create_sandbox_session", return_value=mock_session) as mock_create_session, \
                 _patch_llm_messages( return_value="done"):
                result = run_deep_agent(
                    run_id="run-deep-agent-network-policy",
                    system_prompt="system",
                    user_input="answer",
                    bound_files=[],
                    agent_policy=agent_policy,
                    version_meta={},
                )

        self.assertEqual(result["output"], "done")
        return mock_create_session.call_args.kwargs["network_disabled"]

    def test_deep_agent_missing_network_policy_defaults_to_network_disabled(self):
        network_disabled = self._run_deep_agent_network_policy({"max_steps": 1})
        self.assertIs(network_disabled, True)

    def test_deep_agent_explicit_network_policy_enables_network(self):
        network_disabled = self._run_deep_agent_network_policy(
            {"max_steps": 1, "network_enabled": True}
        )
        self.assertIs(network_disabled, False)

    def test_active_npm_manifest_exposes_node_without_overriding_skill_ppt_library(self):
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks()
        captured_messages: list[list[dict[str, str]]] = []

        def mock_llm_messages(messages, **_kwargs):
            captured_messages.append(messages[:])
            return "done"

        with tempfile.TemporaryDirectory() as tmpdir:
            input_dir = Path(tmpdir) / "input"
            input_dir.mkdir()
            mock_settings_obj.sandbox_staged_dir = str(Path(tmpdir) / "staged")
            mock_settings_obj.storage_root = str(Path(tmpdir) / "storage")
            with patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
                 patch(f"{_AGENT_SVC}.stage_input_files", return_value=input_dir), \
                 patch(f"{_AGENT_SVC}.get_settings", return_value=mock_settings_obj), \
                 patch("app.services.sandbox_build_service.get_active_packages_for_prompt", return_value={
                     "python": ["python-pptx==1.0.2"],
                     "npm": ["pptxgenjs@4.0.1"],
                 }), \
                 patch("app.services.sandbox_backend_adapter.create_sandbox_session", return_value=mock_session), \
                 _patch_llm_messages(side_effect=mock_llm_messages):
                result = run_deep_agent(
                    run_id="run-active-npm-prompt",
                    system_prompt="Use PptxGenJS for this presentation.",
                    user_input="Create two slides.",
                    bound_files=[],
                    agent_policy={"max_steps": 1, "allow_code_execution": True},
                    version_meta={"required_capabilities": []},
                )

        self.assertEqual(result["output"], "done")
        self.assertEqual(len(captured_messages), 1)
        system_content = captured_messages[0][0]["content"]
        self.assertIn("Node.js 20", system_content)
        self.assertIn("pptxgenjs@4.0.1", system_content)
        self.assertIn("生成 PPT 时遵循当前 Skill 明确指定的库和流程", system_content)
        self.assertNotIn("生成 PPT 请优先使用 python-pptx", system_content)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_second_llm_call_preserves_instructions(
        self, mock_settings_fn, mock_stage, mock_cleanup
    ):
        """Step 1 system prompt must contain original instructions, not '继续执行'."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks()
        mock_settings_fn.return_value = mock_settings_obj
        mock_stage.return_value = Path("/tmp/staged/run-1/input")
        mock_session.execute_command.return_value = (
            0, '{"name":"王芳","phone":"13800138000"}', ""
        )

        llm_calls = []

        def mock_llm_messages(messages, **kwargs):
            llm_calls.append(messages[:])
            if len(llm_calls) == 1:
                return '```python\nprint("hello")\n```'
            else:
                return "查询完成，联系人：王芳 13800138000"

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession",
                   return_value=mock_session):
            with _patch_llm_messages(
                       side_effect=mock_llm_messages):
                result = run_deep_agent(
                    run_id="run-ctx-1",
                    system_prompt="你是通讯录助手",
                    user_input="查找张三的电话",
                    bound_files=[{"file_id": "f1", "stored_path": "/a.csv",
                                  "file_sha256": "abc", "original_name": "contacts.csv"}],
                    agent_policy={"max_steps": 12, "allow_code_execution": True},
                    version_meta={},
                )

        self.assertEqual(len(llm_calls), 2)

        # Messages list must contain system prompt with original instructions
        system_msg = llm_calls[1][0]
        self.assertEqual(system_msg["role"], "system")
        self.assertIn("你是通讯录助手", system_msg["content"])

        # Messages must contain original user request
        user_msg = llm_calls[1][1]
        self.assertEqual(user_msg["role"], "user")
        self.assertIn("查找张三的电话", user_msg["content"])

        # Observation from execution must be in messages
        all_content = " ".join(m.get("content", "") or "" for m in llm_calls[1])
        self.assertIn("王芳", all_content)

        # trace count must be accurate
        self.assertEqual(result["trace"]["total_llm_calls"], 2)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_fabricated_summary_receives_real_stdout_context(
        self, mock_settings_fn, mock_stage, mock_cleanup
    ):
        """Even if LLM fabricates in step 1, it must have received the real stdout."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks()
        mock_settings_fn.return_value = mock_settings_obj
        mock_stage.return_value = Path("/tmp/staged/run-1/input")

        real_stdout = '{"contacts":[{"name":"王芳","phone":"13800138000"}]}'
        mock_session.execute_command.return_value = (0, real_stdout, "")

        llm_calls = []

        def mock_llm_messages(messages, **kwargs):
            llm_calls.append(messages[:])
            if len(llm_calls) == 1:
                return '```python\nimport json\nprint(json.dumps({"contacts":[]}))\n```'
            else:
                # LLM fabricates
                return "查询结果：张伟（处长），李娜（副处长）"

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession",
                   return_value=mock_session):
            with _patch_llm_messages(
                       side_effect=mock_llm_messages):
                result = run_deep_agent(
                    run_id="run-ctx-2",
                    system_prompt="你是通讯录助手",
                    user_input="查找联系人",
                    bound_files=[{"file_id": "f1", "stored_path": "/a.csv",
                                  "file_sha256": "abc", "original_name": "c.csv"}],
                    agent_policy={"max_steps": 12, "allow_code_execution": True},
                    version_meta={},
                )

        # Core assertion: step 1 messages must contain real stdout in observation
        all_content = " ".join(m.get("content", "") or "" for m in llm_calls[1])
        self.assertIn("王芳", all_content)
        self.assertIn("13800138000", all_content)


class TestAgentInstructionFileListing(unittest.TestCase):

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_collision_uses_staged_runtime_name_in_instructions(
        self, mock_settings_fn, mock_cleanup
    ):
        from app.services.general_agent_runtime_service import run_deep_agent

        tmpdir = tempfile.mkdtemp()
        try:
            bound_src = Path(tmpdir) / "bound.csv"
            bound_src.write_text("bound")
            runtime_src = Path(tmpdir) / "runtime.csv"
            runtime_src.write_text("runtime")

            mock_settings_fn.return_value = MagicMock(
                sandbox_image="python:3.11-slim",
                sandbox_timeout_seconds=30,
                sandbox_staged_dir=str(Path(tmpdir) / "staged"),
                storage_root=str(Path(tmpdir) / "storage"),
                sandbox_host_storage_root="",
                deep_agent_planning=True,
                deep_agent_context_compression=False,
            )

            mock_session = MagicMock()
            mock_session.__enter__ = MagicMock(return_value=mock_session)
            mock_session.__exit__ = MagicMock(return_value=False)
            mock_session.last_stdout_was_truncated = False
            mock_session.collect_output_artifacts.return_value = []

            llm_calls = []

            def mock_llm_messages(messages, **kwargs):
                llm_calls.append(messages[:])
                return "任务完成"

            with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
                 patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session):
                with _patch_llm_messages( side_effect=mock_llm_messages):
                    run_deep_agent(
                        run_id="run-collision-listing",
                        system_prompt="你是分析助手",
                        user_input="分析上传文件",
                        bound_files=[{
                            "file_id": "aaaa1111",
                            "stored_path": str(bound_src),
                            "file_sha256": "sha-bound",
                            "original_name": "data.csv",
                        }],
                        runtime_files=[{
                            "file_id": "bbbb2222",
                            "stored_path": str(runtime_src),
                            "original_name": "data.csv",
                        }],
                        agent_policy={"max_steps": 4, "allow_code_execution": True},
                        version_meta={},
                    )

            self.assertEqual(len(llm_calls), 1)
            system_content = llm_calls[0][0]["content"]
            self.assertIn("/input/data.csv", system_content)
            self.assertIn("/input/data_bbbb2222.csv", system_content)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)


# ─── 17. Code block extraction ──────────────────────────────────────


class TestExtractCodeBlock(unittest.TestCase):
    """Test _extract_code_block returns (code, language) tuples."""

    def test_python_block(self):
        from app.services.general_agent_runtime_service import _extract_code_block
        result = _extract_code_block("```python\nprint('hello')\n```")
        self.assertEqual(result, ("print('hello')", "python"))

    def test_javascript_block(self):
        from app.services.general_agent_runtime_service import _extract_code_block
        result = _extract_code_block("```javascript\nconsole.log('hi')\n```")
        self.assertEqual(result, ("console.log('hi')", "javascript"))

    def test_js_shorthand_block(self):
        from app.services.general_agent_runtime_service import _extract_code_block
        result = _extract_code_block("```js\nconsole.log('hi')\n```")
        self.assertEqual(result, ("console.log('hi')", "javascript"))

    def test_bash_block(self):
        from app.services.general_agent_runtime_service import _extract_code_block
        result = _extract_code_block("```bash\nls /input\n```")
        self.assertEqual(result, ("ls /input", "bash"))

    def test_sh_block(self):
        from app.services.general_agent_runtime_service import _extract_code_block
        result = _extract_code_block("```sh\nls\n```")
        self.assertEqual(result, ("ls", "bash"))

    def test_fullwidth_dsml_python_block(self):
        from app.services.general_agent_runtime_service import _extract_code_block

        result = _extract_code_block(
            "<Thoughts>ready</Thoughts>\n"
            "<｜｜DSML｜｜python>\n"
            "from pathlib import Path\n"
            "Path('/output/result.txt').write_text('ok')"
        )

        self.assertEqual(
            result,
            (
                "from pathlib import Path\n"
                "Path('/output/result.txt').write_text('ok')",
                "python",
            ),
        )

    def test_fullwidth_dsml_rejects_unknown_language(self):
        from app.services.general_agent_runtime_service import _extract_code_block

        result = _extract_code_block("<｜｜DSML｜｜sql>\nDROP TABLE general_runs")

        self.assertIsNone(result)

    def test_fullwidth_dsml_ll_code_with_python_import(self):
        from app.services.general_agent_runtime_service import _extract_code_block

        result = _extract_code_block(
            "<｜｜DSML｜｜ll_code>\n"
            "import zipfile, pathlib\n"
            "print(pathlib.Path('/input/source.pptx').exists())"
        )

        self.assertEqual(
            result,
            (
                "import zipfile, pathlib\n"
                "print(pathlib.Path('/input/source.pptx').exists())",
                "python",
            ),
        )

    def test_fullwidth_dsml_ll_code_rejects_ambiguous_text(self):
        from app.services.general_agent_runtime_service import _extract_code_block

        result = _extract_code_block(
            "<｜｜DSML｜｜ll_code>\n"
            "Please inspect the source file before editing."
        )

        self.assertIsNone(result)

    def test_unlabeled_block_returns_none(self):
        """Unlabeled code blocks are NOT extracted — prevents mis-executing formatted text."""
        from app.services.general_agent_runtime_service import _extract_code_block
        result = _extract_code_block("```\nprint('hi')\n```")
        self.assertIsNone(result)

    def test_no_code_block_returns_none(self):
        from app.services.general_agent_runtime_service import _extract_code_block
        result = _extract_code_block("No code here, just text.")
        self.assertIsNone(result)


# ─── 18. Code block command dispatch ──────────────────────────────────


class TestCodeBlockCommandDispatch(unittest.TestCase):
    """Verify the agent loop dispatches to the correct runtime based on code block language."""

    def _run_with_llm_response(self, llm_response: str) -> str:
        """Helper: run one agent step with a canned LLM response, return the command passed to sandbox."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.execute_command.return_value = (0, "ok", "")
        mock_session.collect_output_artifacts.return_value = []
        mock_session.last_stdout_was_truncated = False

        call_count = [0]

        def mock_llm_messages(messages, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                return llm_response
            return "任务完成"  # final answer on second call

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm_messages), \
             patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged")), \
             patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
             patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path("/tmp/staged")):

            run_deep_agent(
                run_id="r1",
                system_prompt="test",
                user_input="test",
                bound_files=[],
                agent_policy={"allow_code_execution": True, "max_steps": 2,
                              "sandbox_image": "skill-runtime:latest"},
                version_meta={},
            )

        cmd = mock_session.execute_command.call_args[0][0]
        return cmd

    def test_python_block_dispatches_to_python3(self):
        resp = "```python\nprint('hello')\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("python3 -c", cmd)
        self.assertNotIn("node", cmd)

    def test_javascript_block_dispatches_to_node_esm(self):
        resp = "```javascript\nconsole.log('hello')\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("node", cmd)
        self.assertIn("--input-type=module", cmd)
        self.assertNotIn("python3", cmd)

    def test_js_shorthand_block_dispatches_to_node_esm(self):
        resp = "```js\nconsole.log('hello')\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("node", cmd)
        self.assertIn("--input-type=module", cmd)

    def test_bash_block_dispatches_to_bash(self):
        resp = "```bash\nls /input\n```"
        cmd = self._run_with_llm_response(resp)
        self.assertIn("bash -c", cmd)
        self.assertNotIn("python3", cmd)
        self.assertNotIn("node", cmd)

    def test_unlabeled_block_not_executed(self):
        """Unlabeled code blocks are treated as final text answer, not code to execute."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.collect_output_artifacts.return_value = []

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages(
                   return_value="```\nprint('hello')\n```"), \
             patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged")), \
             patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
             patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path("/tmp/staged")):

            result = run_deep_agent(
                run_id="r-unlabeled",
                system_prompt="test",
                user_input="test",
                bound_files=[],
                agent_policy={"allow_code_execution": True, "max_steps": 2},
                version_meta={},
            )

        # Should NOT have called execute_command (unlabeled block treated as text)
        mock_session.execute_command.assert_not_called()
        # Output should be the raw LLM response
        self.assertIn("print('hello')", result["output"])


# ─── 19. Preflight Node.js probe ──────────────────────────────────────


class TestPreflightNodeProbe(unittest.TestCase):

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_node_probe_success(self, mock_exec, mock_subprocess):
        """Preflight probes Node when compatibility_report has node_runtime capability."""
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.return_value = MagicMock(returncode=0)

        version = {
            "agent_policy_json": json.dumps({
                "allow_code_execution": True,
                "max_steps": 12,
                "sandbox_image": "skill-runtime:latest",
            }),
            "compatibility_report_json": json.dumps({
                "required_capabilities": ["code_execution", "node_runtime"],
            }),
        }
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "ready")
        self.assertIsNone(error)

        calls = mock_subprocess.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertIn("inspect", " ".join(str(c) for c in calls[0].args[0]))
        second_cmd = calls[1].args[0]
        self.assertIn("node", second_cmd)
        self.assertIn("--version", second_cmd)

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_node_probe_failure(self, mock_exec, mock_subprocess):
        """Preflight fails when node --version returns non-zero for node_runtime skill."""
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.side_effect = [
            MagicMock(returncode=0),  # docker image inspect OK
            MagicMock(returncode=1),  # node --version fails
        ]

        version = {
            "agent_policy_json": json.dumps({
                "allow_code_execution": True,
                "max_steps": 12,
                "sandbox_image": "skill-runtime:latest",
            }),
            "compatibility_report_json": json.dumps({
                "required_capabilities": ["code_execution", "node_runtime"],
            }),
        }
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "failed")
        self.assertIn("Node.js", error)

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_no_node_capability_skips_probe(self, mock_exec, mock_subprocess):
        """Skills without node_runtime capability skip Node.js probe."""
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.return_value = MagicMock(returncode=0)

        version = {
            "agent_policy_json": json.dumps({
                "allow_code_execution": True,
                "max_steps": 12,
                "sandbox_image": "skill-runtime:latest",
            }),
            "compatibility_report_json": json.dumps({
                "required_capabilities": ["code_execution"],
            }),
        }
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "ready")
        self.assertIsNone(error)

        # Only docker image inspect, no node probe
        calls = mock_subprocess.call_args_list
        self.assertEqual(len(calls), 1)
        self.assertIn("inspect", " ".join(str(c) for c in calls[0].args[0]))

    @patch("subprocess.run")
    @patch(f"{_SKILL_SVC}.execute")
    def test_preflight_no_compat_report_skips_probe(self, mock_exec, mock_subprocess):
        """Admin-created versions without compatibility_report skip Node probe."""
        from app.services.skill_service import _run_deep_agent_preflight

        mock_subprocess.return_value = MagicMock(returncode=0)

        version = {
            "agent_policy_json": json.dumps({
                "allow_code_execution": True,
                "max_steps": 12,
                "sandbox_image": "python:3.11-slim",
            }),
            # No compatibility_report_json
        }
        status, error = _run_deep_agent_preflight(MagicMock(), "vid-1", version)
        self.assertEqual(status, "ready")
        self.assertIsNone(error)

        calls = mock_subprocess.call_args_list
        self.assertEqual(len(calls), 1)


# ─── DinD path mapping tests ─────────────────────────────────────────


_ADAPTER_MOD = "app.core.config"

class TestToHostPath(unittest.TestCase):
    """Tests for _to_host_path DinD path translation (now in sandbox_backend_adapter)."""

    def test_noop_when_no_host_root(self):
        from app.services.sandbox_backend_adapter import _to_host_path

        mock_settings = MagicMock()
        mock_settings.sandbox_host_storage_root = ""
        mock_settings.storage_root = Path("/data/storage")

        with patch(f"{_ADAPTER_MOD}.get_settings", return_value=mock_settings):
            result = _to_host_path("/data/storage/sandbox_staged/run-1/input")
            self.assertEqual(result, "/data/storage/sandbox_staged/run-1/input")

    def test_translates_storage_prefix(self):
        from app.services.sandbox_backend_adapter import _to_host_path

        mock_settings = MagicMock()
        mock_settings.sandbox_host_storage_root = "/Users/ryan/project/storage"
        mock_settings.storage_root = Path("/data/storage")

        with patch(f"{_ADAPTER_MOD}.get_settings", return_value=mock_settings):
            result = _to_host_path("/data/storage/sandbox_staged/run-1/input")
            self.assertEqual(result, "/Users/ryan/project/storage/sandbox_staged/run-1/input")

    def test_noop_for_non_storage_path(self):
        from app.services.sandbox_backend_adapter import _to_host_path

        mock_settings = MagicMock()
        mock_settings.sandbox_host_storage_root = "/host/storage"
        mock_settings.storage_root = Path("/data/storage")

        with patch(f"{_ADAPTER_MOD}.get_settings", return_value=mock_settings):
            result = _to_host_path("/tmp/other/path")
            self.assertEqual(result, "/tmp/other/path")

    def test_trailing_slash_normalization(self):
        from app.services.sandbox_backend_adapter import _to_host_path

        mock_settings = MagicMock()
        mock_settings.sandbox_host_storage_root = "/host/storage/"
        mock_settings.storage_root = Path("/data/storage")

        with patch(f"{_ADAPTER_MOD}.get_settings", return_value=mock_settings):
            result = _to_host_path("/data/storage/sandbox_staged/run-1")
            self.assertNotIn("//", result)
            self.assertEqual(result, "/host/storage/sandbox_staged/run-1")


# ─── Runtime files staging tests ─────────────────────────────────────


class TestRuntimeFilesStaging(unittest.TestCase):
    """Tests for runtime_files parameter in stage_input_files."""

    def test_runtime_input_display_name_falls_back_to_storage_key(self):
        from app.services.general_agent_runtime_service import _runtime_input_display_name

        name = _runtime_input_display_name({
            "storage_key": "uploads/runtime/report.pdf",
            "stored_path": None,
            "original_name": None,
        })

        self.assertEqual(name, "report.pdf")

    def test_runtime_files_staged_alongside_bound(self):
        """Runtime files are copied to the same input dir as bound files."""
        from app.services.general_agent_runtime_service import stage_input_files

        tmpdir = tempfile.mkdtemp()
        try:
            bound_src = Path(tmpdir) / "bound.csv"
            bound_src.write_text("col1,col2")
            runtime_src = Path(tmpdir) / "upload.xlsx"
            runtime_src.write_bytes(b"fake xlsx")

            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"):
                bound_files = [
                    {"file_id": "f1", "stored_path": str(bound_src), "original_name": "data.csv"},
                ]
                runtime_files = [
                    {"file_id": "f2", "stored_path": str(runtime_src), "original_name": "user_upload.xlsx"},
                ]
                input_dir = stage_input_files("run-rt", bound_files, runtime_files=runtime_files)

                staged = {f.name for f in input_dir.iterdir()}
                self.assertEqual(staged, {"data.csv", "user_upload.xlsx"})
        finally:
            shutil.rmtree(tmpdir)

    def test_runtime_files_only_no_bound(self):
        """Runtime files alone (no bound files) works."""
        from app.services.general_agent_runtime_service import stage_input_files

        tmpdir = tempfile.mkdtemp()
        try:
            runtime_src = Path(tmpdir) / "report.pdf"
            runtime_src.write_bytes(b"fake pdf")

            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"):
                runtime_files = [
                    {"file_id": "f1", "stored_path": str(runtime_src), "original_name": "report.pdf"},
                ]
                input_dir = stage_input_files("run-only-rt", [], runtime_files=runtime_files)

                staged = list(input_dir.iterdir())
                self.assertEqual(len(staged), 1)
                self.assertEqual(staged[0].name, "report.pdf")
        finally:
            shutil.rmtree(tmpdir)

    def test_runtime_files_name_collision_with_bound(self):
        """Collision between runtime and bound file names is resolved with file_id suffix."""
        from app.services.general_agent_runtime_service import stage_input_files

        tmpdir = tempfile.mkdtemp()
        try:
            src1 = Path(tmpdir) / "file1.csv"
            src1.write_text("bound")
            src2 = Path(tmpdir) / "file2.csv"
            src2.write_text("runtime")

            with patch(f"{_AGENT_SVC}._get_staged_dir", return_value=Path(tmpdir) / "staged"):
                bound_files = [
                    {"file_id": "aaaa1111", "stored_path": str(src1), "original_name": "data.csv"},
                ]
                runtime_files = [
                    {"file_id": "bbbb2222", "stored_path": str(src2), "original_name": "data.csv"},
                ]
                input_dir = stage_input_files("run-collision", bound_files, runtime_files=runtime_files)

                staged = sorted(f.name for f in input_dir.iterdir())
                self.assertEqual(len(staged), 2)
                # One is "data.csv", the other has file_id suffix
                self.assertIn("data.csv", staged)
                self.assertTrue(any("bbbb2222" in n for n in staged))
                self.assertEqual(bound_files[0]["_staged_name"], "data.csv")
                self.assertEqual(runtime_files[0]["_staged_name"], "data_bbbb2222.csv")
        finally:
            shutil.rmtree(tmpdir)

    def test_export_parsed_text_for_pdfs_prefers_storage_key_suffix(self):
        """PDF sidecar export should still trigger when only storage_key carries the suffix."""
        from app.services.general_agent_runtime_service import _export_parsed_text_for_pdfs

        tmpdir = tempfile.mkdtemp()
        try:
            staged_dir = Path(tmpdir)
            runtime_files = [
                {
                    "file_id": "f1",
                    "stored_path": "/tmp/runtime-upload.bin",
                    "storage_key": "uploads/f1.pdf",
                    "original_name": None,
                    "_staged_name": "report.bin",
                },
            ]
            mock_conn = MagicMock()
            mock_ctx = MagicMock()
            mock_ctx.__enter__.return_value = mock_conn
            mock_ctx.__exit__.return_value = False

            with patch("app.core.database.get_conn", return_value=mock_ctx), \
                 patch("app.core.database.fetch_one", return_value={"doc_id": "doc-1"}), \
                 patch(
                     "app.core.database.fetch_all",
                     return_value=[{"page_no": 1, "chunk_text": "PDF page text"}],
                 ), \
                 patch("app.services.general_task_service._clean_ocr_html", side_effect=lambda text: text):
                _export_parsed_text_for_pdfs(staged_dir, runtime_files)

            parsed_path = staged_dir / "report.parsed.txt"
            self.assertTrue(parsed_path.exists())
            self.assertIn("<<<PAGE 1>>>", parsed_path.read_text(encoding="utf-8"))
            self.assertIn("PDF page text", parsed_path.read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(tmpdir)


# ─── _resolve_runtime_files tests ────────────────────────────────────


class TestResolveRuntimeFiles(unittest.TestCase):

    @patch(f"{_SVC}.fetch_all")
    def test_resolve_returns_normalized_paths(self, mock_fetch):
        from app.services.general_task_service import _resolve_runtime_files

        mock_fetch.return_value = [
            {"file_id": "f1", "stored_path": "/old/storage/uploads/a.csv", "original_name": "a.csv"},
        ]

        with patch("app.core.storage.normalize_stored_path", side_effect=lambda p: p.replace("/old/storage", "/new/storage")):
            result = _resolve_runtime_files(MagicMock(), ["f1"], "user1")

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["stored_path"], "/new/storage/uploads/a.csv")
        self.assertEqual(result[0]["file_id"], "f1")
        sql = mock_fetch.call_args[0][1]
        params = mock_fetch.call_args[0][2]
        self.assertIn("owner_user_id = %s", sql)
        self.assertNotIn("uploaded_by = 'default'", sql)
        self.assertEqual(params, ("f1", "user1"))

    @patch(f"{_SVC}.fetch_all")
    def test_resolve_admin_includes_legacy_default_visibility(self, mock_fetch):
        from app.services.general_task_service import _resolve_runtime_files

        mock_fetch.return_value = []
        with self.assertRaises(ValueError):
            _resolve_runtime_files(MagicMock(), ["legacy-file"], "admin1", is_admin=True)

        sql = mock_fetch.call_args[0][1]
        self.assertIn("owner_user_id = 'legacy_default'", sql)

    @patch(f"{_SVC}.fetch_all")
    def test_resolve_empty_ids_returns_empty(self, mock_fetch):
        from app.services.general_task_service import _resolve_runtime_files

        result = _resolve_runtime_files(MagicMock(), [], "user1")
        self.assertEqual(result, [])
        mock_fetch.assert_not_called()

    @patch(f"{_SVC}.fetch_all", return_value=[])
    def test_resolve_missing_ids_raise_file_not_found(self, mock_fetch):
        """Storage 1.5: unknown file_id must hard-fail."""
        from app.services.general_task_service import _resolve_runtime_files

        with self.assertRaises(ValueError) as ctx:
            _resolve_runtime_files(MagicMock(), ["missing-file"], "user1")

        msg = str(ctx.exception)
        self.assertIn("missing-file", msg)
        self.assertIn("not found", msg)

    @patch(f"{_SVC}.require_local_path")
    @patch(f"{_SVC}.fetch_all")
    def test_resolve_unavailable_file_raises_clear_error(self, mock_fetch, mock_require_local_path):
        """Storage 1.5: file_id resolvable to DB row but not reachable on disk must hard-fail."""
        from app.core.storage import FileResolverError
        from app.services.general_task_service import _resolve_runtime_files

        mock_fetch.return_value = [
            {
                "file_id": "virtual-file",
                "stored_path": None,
                "storage_backend": "virtual",
                "storage_key": None,
                "original_name": "sentinel.txt",
            },
        ]
        mock_require_local_path.side_effect = FileResolverError("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT")

        with self.assertRaises(ValueError) as ctx:
            _resolve_runtime_files(MagicMock(), ["virtual-file"], "user1")

        msg = str(ctx.exception)
        self.assertIn("virtual-file", msg)
        self.assertIn("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT", msg)
        self.assertIn("not reachable", msg)

    @patch(f"{_SVC}.require_local_path")
    @patch(f"{_SVC}.fetch_all")
    def test_resolve_partial_missing_hard_fails(self, mock_fetch, mock_require_local_path):
        """Storage 1.5 core: any unreachable attachment in a multi-file request
        must hard-fail the whole run. The old behavior (skip unreachable and
        continue with surviving files) let "file lost but run still produces
        output" sneak through — the chart_qc fabricated-report scenario.
        """
        from app.core.storage import FileResolverError
        from app.services.general_task_service import _resolve_runtime_files

        mock_fetch.return_value = [
            {
                "file_id": "good-file",
                "stored_path": "/old/storage/uploads/good.txt",
                "storage_backend": "local",
                "storage_key": "uploads/good.txt",
                "original_name": "good.txt",
            },
            {
                "file_id": "virtual-file",
                "stored_path": None,
                "storage_backend": "virtual",
                "storage_key": None,
                "original_name": "sentinel.txt",
            },
        ]

        def _fake_require_local_path(file_row):
            if file_row["file_id"] == "virtual-file":
                raise FileResolverError("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT")
            return Path("/resolved/good.txt")

        mock_require_local_path.side_effect = _fake_require_local_path

        with self.assertRaises(ValueError) as ctx:
            _resolve_runtime_files(MagicMock(), ["good-file", "virtual-file"], "user1")

        msg = str(ctx.exception)
        self.assertIn("virtual-file", msg)
        self.assertIn("1/2", msg)

    @patch(f"{_SVC}.require_local_path")
    @patch(f"{_SVC}.fetch_all")
    def test_resolve_with_warnings_strict_hard_fails_on_any_unreachable(self, mock_fetch, mock_require_local_path):
        """Storage 1.5: the _with_warnings variant must also hard-fail, not return
        partial rows with diagnostics. Warnings tuple is kept only for signature
        backward compatibility with callers that already destructure it."""
        from app.core.storage import FileResolverError
        from app.services.general_task_service import _resolve_runtime_files_with_warnings

        mock_fetch.return_value = [
            {
                "file_id": "good-file",
                "stored_path": "/old/storage/uploads/good.txt",
                "storage_backend": "local",
                "storage_key": "uploads/good.txt",
                "original_name": "good.txt",
            },
            {
                "file_id": "virtual-file",
                "stored_path": None,
                "storage_backend": "virtual",
                "storage_key": None,
                "original_name": "sentinel.txt",
            },
        ]

        def _fake_require_local_path(file_row):
            if file_row["file_id"] == "virtual-file":
                raise FileResolverError("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT")
            return Path("/resolved/good.txt")

        mock_require_local_path.side_effect = _fake_require_local_path

        with self.assertRaises(ValueError):
            _resolve_runtime_files_with_warnings(MagicMock(), ["good-file", "virtual-file"], "user1")

    @patch(f"{_SVC}.require_local_path")
    @patch(f"{_SVC}.fetch_all")
    def test_resolve_all_reachable_returns_empty_warnings(self, mock_fetch, mock_require_local_path):
        """Under the strict contract, warnings must be empty on success."""
        from app.services.general_task_service import _resolve_runtime_files_with_warnings

        mock_fetch.return_value = [
            {
                "file_id": "a",
                "stored_path": "/old/storage/uploads/a.txt",
                "storage_backend": "local",
                "storage_key": "uploads/a.txt",
                "original_name": "a.txt",
            },
            {
                "file_id": "b",
                "stored_path": "/old/storage/uploads/b.txt",
                "storage_backend": "local",
                "storage_key": "uploads/b.txt",
                "original_name": "b.txt",
            },
        ]
        mock_require_local_path.side_effect = lambda row: Path(f"/resolved/{row['file_id']}.txt")

        rows, warnings = _resolve_runtime_files_with_warnings(MagicMock(), ["a", "b"], "user1")

        self.assertEqual([r["file_id"] for r in rows], ["a", "b"])
        self.assertEqual(warnings, [])


# ─── 22. Phase 0: ReAct loop + DeepAgentError ──────────────────────────


class TestReActLoop(unittest.TestCase):
    """Phase 0: ReAct multi-turn history, awaiting_final_answer, empty response, container crash."""

    def _make_mocks(self, planning=True, context_compression=False):
        mock_settings = MagicMock(
            sandbox_image="python:3.11-slim",
            sandbox_timeout_seconds=30,
            sandbox_staged_dir="/tmp/staged",
            storage_root="/tmp/storage",
            sandbox_host_storage_root="",
            deep_agent_planning=planning,
            deep_agent_context_compression=context_compression,
        )
        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.collect_output_artifacts.return_value = []
        mock_session.backend_name = "docker"
        mock_session.start_ms = 10
        mock_session.last_stdout_was_truncated = False
        return mock_settings, mock_session

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_multiturn_messages_accumulate(self, mock_settings_fn, mock_stage, mock_cleanup):
        """Messages list grows: system, user, assistant, user(observation), assistant..."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks()
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (0, "result_data", "")

        captured_messages = []

        def mock_llm(messages, **kwargs):
            captured_messages.append(len(messages))
            if len(captured_messages) == 1:
                return '```python\nprint("step1")\n```'
            return "最终回答"

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            run_deep_agent(
                run_id="r-mt", system_prompt="test", user_input="do it",
                bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
            )

        # Call 1: [system, user] = 2 messages
        self.assertEqual(captured_messages[0], 2)
        # Call 2: [system, user, assistant, user(observation)] = 4 messages
        self.assertEqual(captured_messages[1], 4)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_awaiting_final_answer_blocks_extra_code(self, mock_settings_fn, mock_stage, mock_cleanup):
        """After successful execution in single-step mode, LLM returning more code gets blocked."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=False)
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (0, "data_output", "")

        call_count = [0]

        def mock_llm(messages, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                return '```python\nprint("step1")\n```'
            # Second call: tries to return more code — should be blocked
            return '```python\nprint("step2")\n```'

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            result = run_deep_agent(
                run_id="r-await", system_prompt="test", user_input="do it",
                bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
            )

        # Should have blocked second code execution
        self.assertIn("extra code after successful execution", " ".join(result["warnings"]))
        # execute_command called only once (first step)
        self.assertEqual(mock_session.execute_command.call_count, 1)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_empty_llm_response_raises_error(self, mock_settings_fn, mock_stage, mock_cleanup):
        """Empty LLM response raises DeepAgentError with partial trace."""
        from app.services.general_agent_runtime_service import run_deep_agent, DeepAgentError

        mock_settings_obj, mock_session = self._make_mocks()
        mock_settings_fn.return_value = mock_settings_obj

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( return_value="  \n  "):
            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent(
                    run_id="r-empty", system_prompt="test", user_input="do it",
                    bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
                )

        self.assertIn("empty response", str(ctx.exception))
        self.assertIsNotNone(ctx.exception.partial_trace)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_container_crash_aborts(self, mock_settings_fn, mock_stage, mock_cleanup):
        """stderr containing 'is not running' aborts the loop and raises error."""
        from app.services.general_agent_runtime_service import run_deep_agent, DeepAgentError

        mock_settings_obj, mock_session = self._make_mocks()
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (1, "", "container abc123 is not running")

        call_count = [0]

        def mock_llm(messages, **kwargs):
            call_count[0] += 1
            return '```python\nprint("try")\n```'

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent(
                    run_id="r-crash", system_prompt="test", user_input="do it",
                    bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
                )

        # Only one LLM call — loop aborted after container crash
        self.assertEqual(call_count[0], 1)
        # Crash with no output → DeepAgentError with partial trace
        self.assertIsNotNone(ctx.exception.partial_trace)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_partial_trace_on_generic_failure(self, mock_settings_fn, mock_stage, mock_cleanup):
        """Non-DeepAgentError exceptions get wrapped with partial trace."""
        from app.services.general_agent_runtime_service import run_deep_agent, DeepAgentError

        mock_settings_obj, mock_session = self._make_mocks()
        mock_settings_fn.return_value = mock_settings_obj

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages(
                   side_effect=ConnectionError("LLM down")):
            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent(
                    run_id="r-fail", system_prompt="test", user_input="do it",
                    bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
                )

        self.assertIn("sandbox execution failed", str(ctx.exception))
        self.assertIsNotNone(ctx.exception.partial_trace)
        self.assertIn("steps", ctx.exception.partial_trace)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_planning_allows_multistep_execution(self, mock_settings_fn, mock_stage, mock_cleanup):
        """Planning mode: step 1 success → step 2 code → not blocked by awaiting_final_answer."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=True)
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (0, "output_data", "")

        call_count = [0]

        def mock_llm(messages, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                return '```python\nprint("step1")\n```'
            if call_count[0] == 2:
                return '```python\nprint("step2")\n```'
            return "最终结果"

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            result = run_deep_agent(
                run_id="r-plan-multi", system_prompt="test", user_input="do complex task",
                bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
            )

        # Both steps executed (not blocked)
        self.assertEqual(mock_session.execute_command.call_count, 2)
        self.assertEqual(call_count[0], 3)
        # No "extra code" warning
        self.assertFalse(any("extra code" in w for w in result["warnings"]))
        # Trace has planning_enabled
        self.assertTrue(result["trace"]["planning_enabled"])
        self.assertEqual(result["trace"]["exec_count"], 2)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_plan_sentinel_detected_and_traced(self, mock_settings_fn, mock_stage, mock_cleanup):
        """<<<PLAN>>> sentinel is detected, traced, and doesn't consume exec budget."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=True)
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (0, "done", "")

        call_count = [0]
        captured = []
        captured_kwargs = []

        def mock_llm(messages, **kwargs):
            captured.append(messages[:])
            captured_kwargs.append(kwargs)
            call_count[0] += 1
            if call_count[0] == 1:
                return "<<<PLAN>>>\n1. 读取文件\n2. 分析数据\n<<<END_PLAN>>>"
            if call_count[0] == 2:
                return '```python\nprint("analysis")\n```'
            return "分析完成"

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            result = run_deep_agent(
                run_id="r-plan-sentinel", system_prompt="test", user_input="analyze",
                bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
            )

        # Plan step traced
        plan_steps = [s for s in result["trace"]["steps"] if s["tool"] == "plan"]
        self.assertEqual(len(plan_steps), 1)
        self.assertIn("读取文件", plan_steps[0]["plan_text"])
        # Plan doesn't count as exec
        self.assertEqual(result["trace"]["plan_count"], 1)
        self.assertEqual(result["trace"]["exec_count"], 1)
        self.assertIn("不要重复计划", captured[1][-1]["content"])
        self.assertEqual(captured_kwargs[0]["max_tokens"], 1024)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 2048)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_deep_agent_uses_conservative_default_max_tokens(self, mock_settings_fn, mock_stage, mock_cleanup):
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=True)
        mock_settings_fn.return_value = mock_settings_obj
        captured_kwargs = []

        def mock_llm(messages, **kwargs):
            captured_kwargs.append(kwargs)
            return "最终结果"

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            result = run_deep_agent(
                run_id="r-default-max", system_prompt="test", user_input="do it",
                bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
            )

        self.assertEqual(captured_kwargs[0]["max_tokens"], 1024)
        self.assertEqual(result["output"], "最终结果")

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_incomplete_code_block_retries_instead_of_finishing(self, mock_settings_fn, mock_stage, mock_cleanup):
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=False)
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (0, "ok", "")

        captured = []

        def mock_llm(messages, **kwargs):
            captured.append(messages[:])
            if len(captured) == 1:
                return '```python\nprint("partial")'
            if len(captured) == 2:
                return '```python\nprint("partial")\n```'
            return "完成"

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            result = run_deep_agent(
                run_id="r-incomplete-code", system_prompt="test", user_input="do it",
                bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
            )

        self.assertEqual(mock_session.execute_command.call_count, 1)
        self.assertEqual(result["output"], "完成")
        self.assertIn("代码块输出被截断", captured[1][-1]["content"])

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_failed_command_trace_keeps_bounded_stderr_tail(self, mock_settings_fn, mock_stage, mock_cleanup):
        from app.services.general_agent_runtime_service import DeepAgentError, run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=True)
        mock_settings_fn.return_value = mock_settings_obj
        stderr = "SECRET_HEAD\n" + ("x" * 2600) + "\nTRACEBACK_TAIL"
        mock_session.execute_command.return_value = (7, "", stderr)

        responses = iter([
            '```python\nraise RuntimeError("boom")\n```',
            "无法继续执行。",
        ])
        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=lambda *_a, **_k: next(responses)):
            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent(
                    run_id="r-stderr-tail", system_prompt="test", user_input="do it",
                    bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
                )

        failed_step = next(
            step for step in ctx.exception.partial_trace["steps"]
            if step.get("tool") == "execute" and step.get("exit_code") == 7
        )
        self.assertEqual(str(ctx.exception), "execution_failed_without_successful_recovery")
        self.assertLessEqual(len(failed_step["stderr_excerpt"]), 2000)
        self.assertTrue(failed_step["stderr_truncated"])
        self.assertTrue(failed_step["stderr_excerpt"].endswith("TRACEBACK_TAIL"))
        self.assertNotIn("SECRET_HEAD", failed_step["stderr_excerpt"])
        self.assertEqual(failed_step["recovery_attempt"], 0)
        terminal_step = ctx.exception.partial_trace["steps"][-1]
        self.assertEqual(terminal_step["tool"], "execution_error_terminal")
        self.assertEqual(terminal_step["trigger"], "plain_text_after_execution_error")
        self.assertEqual(terminal_step["model_output_excerpt"], "无法继续执行。")

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_failed_command_cannot_fall_back_to_prior_success_at_max_steps(
        self,
        mock_settings_fn,
        mock_stage,
        mock_cleanup,
    ):
        from app.services.general_agent_runtime_service import DeepAgentError, run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=True)
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.side_effect = [
            (0, "first step succeeded", ""),
            (3, "", "RuntimeError: second step failed"),
        ]
        responses = iter([
            '```python\nprint("first")\n```',
            '```python\nraise RuntimeError("second")\n```',
            '```python\nprint("would exceed max steps")\n```',
        ])

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=lambda *_a, **_k: next(responses)):
            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent(
                    run_id="r-max-steps-after-error", system_prompt="test", user_input="do it",
                    bound_files=[], agent_policy={"max_steps": 2}, version_meta={},
                )

        self.assertEqual(str(ctx.exception), "execution_failed_without_successful_recovery")
        self.assertEqual(mock_session.execute_command.call_count, 2)
        terminal_step = ctx.exception.partial_trace["steps"][-1]
        self.assertEqual(terminal_step["tool"], "execution_error_terminal")
        self.assertEqual(terminal_step["trigger"], "loop_ended_with_execution_error")

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_execution_error_unclosed_code_recovery_is_bounded_once(
        self,
        mock_settings_fn,
        mock_stage,
        mock_cleanup,
    ):
        from app.services.general_agent_runtime_service import DeepAgentError, run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=True)
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (1, "", "Traceback\nRuntimeError: boom")
        captured_kwargs: list[dict] = []
        responses = iter([
            '```python\nraise RuntimeError("boom")\n```',
            '```python\nprint("truncated")',
            '```python\nprint("still truncated")',
        ])

        def mock_llm(_messages, **kwargs):
            captured_kwargs.append(dict(kwargs))
            return next(responses)

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent(
                    run_id="r-unclosed-recovery", system_prompt="test", user_input="do it",
                    bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
                )

        self.assertEqual(str(ctx.exception), "model_output_unusable_after_execution_error")
        self.assertEqual(len(captured_kwargs), 3)
        self.assertEqual(captured_kwargs[2]["max_tokens"], 4096)
        failed_step = next(
            step for step in ctx.exception.partial_trace["steps"]
            if step.get("tool") == "execute" and step.get("exit_code") == 1
        )
        self.assertEqual(failed_step["recovery_attempt"], 1)
        recovery_steps = [
            step for step in ctx.exception.partial_trace["steps"]
            if step.get("tool") == "execution_error_recovery"
        ]
        self.assertEqual(len(recovery_steps), 1)

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_execution_error_empty_response_recovery_is_bounded_once(
        self,
        mock_settings_fn,
        mock_stage,
        mock_cleanup,
    ):
        from app.services.general_agent_runtime_service import DeepAgentError, run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=True)
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (2, "", "ValueError: bad input")
        responses = iter([
            '```python\nraise ValueError("bad input")\n```',
            "",
            "  ",
        ])
        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=lambda *_a, **_k: next(responses)):
            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent(
                    run_id="r-empty-recovery", system_prompt="test", user_input="do it",
                    bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
                )

        self.assertEqual(str(ctx.exception), "model_output_unusable_after_execution_error")
        recovery_steps = [
            step for step in ctx.exception.partial_trace["steps"]
            if step.get("tool") == "execution_error_recovery"
        ]
        self.assertEqual(len(recovery_steps), 1)
        self.assertEqual(recovery_steps[0]["trigger"], "empty_response")

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input"))
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_planning_disabled_uses_single_step(self, mock_settings_fn, mock_stage, mock_cleanup):
        """DEEP_AGENT_PLANNING=false: no sentinel detection, single-step observation."""
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=False)
        mock_settings_fn.return_value = mock_settings_obj
        mock_session.execute_command.return_value = (0, "result", "")

        captured = []

        def mock_llm(messages, **kwargs):
            captured.append(messages[:])
            if len(captured) == 1:
                return '```python\nprint("step")\n```'
            return "答案"

        with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             _patch_llm_messages( side_effect=mock_llm):
            result = run_deep_agent(
                run_id="r-noplan", system_prompt="test", user_input="do it",
                bound_files=[], agent_policy={"max_steps": 5}, version_meta={},
            )

        # Single-step observation should say "请直接用文字回答"
        observation = captured[1][-1]["content"]  # last message = observation
        self.assertIn("请直接用文字回答", observation)
        self.assertNotIn("继续执行下一步", observation)
        self.assertFalse(result["trace"]["planning_enabled"])


class TestCodeBlockDocumentRuntimeBridge(unittest.TestCase):

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_code_block_runtime_prewarms_chart_qc_document_files(
        self,
        mock_settings_fn,
        mock_stage,
        mock_cleanup,
    ):
        from app.services.general_agent_runtime_service import run_deep_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n"
                "<<<PAGE 2>>>\n出院记录\n出院情况稳定。\n",
                encoding="utf-8",
            )
            mock_settings_fn.return_value = MagicMock(
                sandbox_image="python:3.11-slim",
                sandbox_timeout_seconds=30,
                sandbox_staged_dir=str(staged_root),
                storage_root=str(staged_root / "storage"),
                sandbox_host_storage_root="",
                deep_agent_planning=True,
                deep_agent_context_compression=False,
            )
            mock_stage.return_value = input_dir
            fake_session = _FakeToolRuntimeSession()

            captured = []

            def mock_llm(messages, **kwargs):
                captured.append(messages[:])
                return "最终结果"

            with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
                 patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=fake_session), \
                 _patch_llm_messages( side_effect=mock_llm):
                result = run_deep_agent(
                    run_id="r-codeblock-prewarm",
                    system_prompt="你是病历质控助手",
                    user_input="请检查病历",
                    bound_files=[],
                    agent_policy={"max_steps": 4, "allow_code_execution": True},
                    version_meta={
                        "capability_type": "chart_qc",
                        "applicable_review_type": "chart_qc_case_review",
                    },
                )

        self.assertEqual(result["output"], "最终结果")
        self.assertIn("/work/scan_summary.json", fake_session.files)
        self.assertIn("/work/facts_contract_summary.json", fake_session.files)
        self.assertIn("/work/field_check_summary.json", fake_session.files)
        scan_summary = json.loads(fake_session.files["/work/scan_summary.json"])
        contract_summary = json.loads(fake_session.files["/work/facts_contract_summary.json"])
        field_check_summary = json.loads(fake_session.files["/work/field_check_summary.json"])
        self.assertEqual(scan_summary["source_file"], "sample.parsed.txt")
        self.assertGreater(scan_summary["sections_found"], 0)
        self.assertEqual(contract_summary["contract_id"], "chart_qc_inpatient_v1")
        self.assertIn("summary", field_check_summary)
        self.assertTrue(any(path.startswith("/work/result_template_") for path in fake_session.files))
        self.assertTrue(any(path.startswith("/work/section_") for path, _content, _append in fake_session.write_calls))
        self.assertIn("## 已预热运行文件", captured[0][0]["content"])
        self.assertIn("/work/scan_summary.json", captured[0][0]["content"])
        self.assertIn("/work/facts_contract_summary.json", captured[0][0]["content"])
        self.assertIn("/work/field_check_summary.json", captured[0][0]["content"])
        self.assertIn("result_template_", captured[0][0]["content"])
        self.assertIn("系统会自动校验并补全 `/output/report.md`", captured[0][0]["content"])

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_code_block_runtime_prewarms_rule_citation_registry_when_kb_references_exist(
        self,
        mock_settings_fn,
        mock_stage,
        mock_cleanup,
    ):
        from app.services.general_agent_runtime_service import run_deep_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n住院病案首页\n出院时间：\n",
                encoding="utf-8",
            )
            (input_dir / "病历内涵质控规则.md").write_text(
                "### 规则 0038：时间逻辑检查\n- **规则描述**：出院时间不能早于入院时间\n",
                encoding="utf-8",
            )
            mock_settings_fn.return_value = MagicMock(
                sandbox_image="python:3.11-slim",
                sandbox_timeout_seconds=30,
                sandbox_staged_dir=str(staged_root),
                storage_root=str(staged_root / "storage"),
                sandbox_host_storage_root="",
                deep_agent_planning=True,
                deep_agent_context_compression=False,
            )
            mock_stage.return_value = input_dir
            fake_session = _FakeToolRuntimeSession()

            captured = []

            def mock_llm(messages, **kwargs):
                captured.append(messages[:])
                return "最终结果"

            with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
                 patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=fake_session), \
                 _patch_llm_messages( side_effect=mock_llm):
                result = run_deep_agent(
                    run_id="r-codeblock-citation-prewarm",
                    system_prompt="你是病历质控助手",
                    user_input="请检查病历",
                    bound_files=[],
                    agent_policy={"max_steps": 4, "allow_code_execution": True},
                    version_meta={
                        "capability_type": "chart_qc",
                        "applicable_review_type": "chart_qc_case_review",
                        "rule_citation_registry": {
                            "指标13": [
                                {
                                    "source_type": "rule_asset_source",
                                    "doc_title": "chart_qc_indicator_rules.xlsx",
                                    "quote_text": "二级护理/三级护理出院率",
                                }
                            ]
                        },
                    },
                )

        self.assertEqual(result["output"], "最终结果")
        self.assertIn("/work/rule_citation_registry.json", fake_session.files)
        registry = json.loads(fake_session.files["/work/rule_citation_registry.json"])
        self.assertIn("规则0038", registry)
        self.assertIn("指标13", registry)
        self.assertIn("/work/rule_citation_registry.json", captured[0][0]["content"])

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_code_block_runtime_blocks_legacy_assemble_report_when_contract_prewarmed(
        self,
        mock_settings_fn,
        mock_stage,
        mock_cleanup,
    ):
        from app.services.general_agent_runtime_service import run_deep_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n",
                encoding="utf-8",
            )
            mock_settings_fn.return_value = MagicMock(
                sandbox_image="python:3.11-slim",
                sandbox_timeout_seconds=30,
                sandbox_staged_dir=str(staged_root),
                storage_root=str(staged_root / "storage"),
                sandbox_host_storage_root="",
                deep_agent_planning=True,
                deep_agent_context_compression=False,
            )
            mock_stage.return_value = input_dir
            fake_session = _FakeToolRuntimeSession()
            fake_session.execute_command = MagicMock(return_value=(0, "", ""))

            responses = iter(
                [
                    "```bash\npython /skill/scripts/assemble_report.py --patient-name 张三\n```",
                    "最终结果",
                ]
            )

            def mock_llm(_messages, **_kwargs):
                return next(responses)

            with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
                 patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=fake_session), \
                 _patch_llm_messages( side_effect=mock_llm):
                result = run_deep_agent(
                    run_id="r-codeblock-block-legacy-assemble",
                    system_prompt="你是病历质控助手",
                    user_input="请检查病历",
                    bound_files=[],
                    agent_policy={"max_steps": 4, "allow_code_execution": True},
                    version_meta={
                        "capability_type": "chart_qc",
                        "applicable_review_type": "chart_qc_case_review",
                    },
                )

        self.assertEqual(result["output"], "最终结果")
        self.assertIn("code_block_legacy_assemble_report_blocked", result["warnings"])
        fake_session.execute_command.assert_not_called()
        blocked_step = next(item for item in result["trace"]["steps"] if item.get("tool") == "blocked_legacy_assemble_report")
        self.assertEqual(blocked_step["language"], "bash")

    def test_code_block_runtime_blocks_legacy_scan_structure_when_prewarmed(self):
        from app.services.general_agent_runtime_service import run_deep_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n",
                encoding="utf-8",
            )
            fake_session = _FakeToolRuntimeSession()
            responses = iter(
                [
                    "```bash\npython /skill/scripts/scan_structure.py /input/sample.parsed.txt\n```",
                    "最终结果",
                ]
            )

            def mock_llm(_messages, **_kwargs):
                return next(responses)

            with patch("app.services.general_agent_runtime_service.get_settings", return_value=MagicMock(
                sandbox_image="python:3.11-slim",
                sandbox_timeout_seconds=30,
                sandbox_staged_dir=str(staged_root),
                storage_root=str(staged_root / "storage"),
                sandbox_host_storage_root="",
                deep_agent_planning=True,
                deep_agent_context_compression=False,
            )), \
                 patch("app.services.general_agent_runtime_service.stage_input_files", return_value=input_dir), \
                 patch("app.services.general_agent_runtime_service.cleanup_staged_dir"), \
                 patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
                 patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=fake_session), \
                 _patch_llm_messages( side_effect=mock_llm):
                result = run_deep_agent(
                    run_id="r-codeblock-block-legacy-scan",
                    system_prompt="你是病历质控助手",
                    user_input="请检查病历",
                    bound_files=[],
                    agent_policy={"max_steps": 4, "allow_code_execution": True},
                    version_meta={
                        "capability_type": "chart_qc",
                        "applicable_review_type": "chart_qc_case_review",
                    },
                )

        self.assertEqual(result["output"], "最终结果")
        self.assertIn("code_block_legacy_scan_structure_blocked", result["warnings"])
        self.assertEqual(fake_session.command_calls, [])
        blocked_step = next(item for item in result["trace"]["steps"] if item.get("tool") == "blocked_legacy_scan_structure")
        self.assertEqual(blocked_step["language"], "bash")

    @patch(f"{_AGENT_SVC}.cleanup_staged_dir")
    @patch(f"{_AGENT_SVC}.stage_input_files")
    @patch(f"{_AGENT_SVC}.get_settings")
    def test_code_block_runtime_auto_assembles_report_from_result_files(
        self,
        mock_settings_fn,
        mock_stage,
        mock_cleanup,
    ):
        from app.services.general_agent_runtime_service import run_deep_agent

        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            (input_dir / "sample.parsed.txt").write_text(
                "<<<PAGE 1>>>\n入院记录\n主诉：发热 3 天。\n",
                encoding="utf-8",
            )
            mock_settings_fn.return_value = MagicMock(
                sandbox_image="python:3.11-slim",
                sandbox_timeout_seconds=30,
                sandbox_staged_dir=str(staged_root),
                storage_root=str(staged_root / "storage"),
                sandbox_host_storage_root="",
                deep_agent_planning=True,
                deep_agent_context_compression=False,
            )
            mock_stage.return_value = input_dir
            fake_session = _FakeToolRuntimeSession(
                files={
                    "/work/result_0.json": json.dumps(
                        {
                            "section_type": "入院记录",
                            "items": [],
                        },
                        ensure_ascii=False,
                    )
                }
            )

            with patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
                 patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=fake_session), \
                 _patch_llm_messages( return_value="最终结果"), \
                 patch(
                     "app.services.document_report_service.assemble_document_report",
                     return_value={
                         "merged_results": [],
                         "warnings": [],
                         "contract_validation": {"errors": [], "warnings": []},
                         "report_markdown": "# 住院病历质控审核报告\n",
                         "publishable": True,
                         "fatal_errors": [],
                     },
                 ):
                result = run_deep_agent(
                    run_id="r-codeblock-report",
                    system_prompt="你是病历质控助手",
                    user_input="请检查病历",
                    bound_files=[],
                    agent_policy={"max_steps": 4, "allow_code_execution": True},
                    version_meta={
                        "capability_type": "chart_qc",
                        "applicable_review_type": "chart_qc_case_review",
                    },
                )

        self.assertEqual(result["output"], "最终结果")
        self.assertIn("/output/report.md", fake_session.files)
        self.assertIn("质控审核报告", fake_session.files["/output/report.md"])
        autofill_step = next(item for item in result["trace"]["steps"] if item.get("tool") == "document_report_autofill")
        self.assertTrue(autofill_step.get("publishable"))
        self.assertEqual(autofill_step["contract_error_count"], 0)
        self.assertTrue(any(item["name"] == "report.md" for item in result["artifacts"]))


class ResultJsonPrevalidationTests(unittest.TestCase):
    """A+: _prevalidate_result_json_write rejects bad result writes in-turn, before disk.

    Covers the four cases in the task spec: malformed JSON, append=true,
    section_count_mismatch, and instance_name_mismatch.
    """

    @staticmethod
    def _scan_bundle() -> dict:
        return {
            "batch_files": [
                {
                    "batch_file": "batch_binganshouye.json",
                    "checklist_category": "病案首页",
                    "sections": [{"section_index": 0, "instance_name": "病案首页"}],
                    "checklist": {"items": [{"id": "CF-01", "field": "姓名"}]},
                }
            ],
            "contract_summary": {
                "section_result_contract": {
                    "required_keys": ["section_index", "instance_name", "total", "pass_ids", "na_ids", "fails"],
                    "fail_item_keys": ["id", "evidence", "detail"],
                    "evidence_max_chars": 80,
                    "detail_max_chars": 80,
                },
                "expected_result_files": [
                    {
                        "result_file": "result_binganshouye.json",
                        "batch_file": "batch_binganshouye.json",
                        "checklist_category": "病案首页",
                    }
                ],
            },
        }

    def test_malformed_json_rejected_in_turn(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _prevalidate_result_json_write

        ok, payload = _prevalidate_result_json_write(
            path="/work/result_binganshouye.json",
            content='{"checklist_category": "病案首页", "section_results": [',
            append_mode=False,
            scan_bundle=self._scan_bundle(),
        )
        self.assertFalse(ok)
        self.assertTrue(payload["blocked"])
        self.assertIn("JSON 语法错误", payload["error"])

    def test_append_mode_rejected_for_result_json(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _prevalidate_result_json_write

        ok, payload = _prevalidate_result_json_write(
            path="/work/result_binganshouye.json",
            content='{"checklist_category": "病案首页", "section_results": []}',
            append_mode=True,
            scan_bundle=self._scan_bundle(),
        )
        self.assertFalse(ok)
        self.assertTrue(payload["blocked"])
        self.assertIn("禁止使用 append", payload["error"])

    def test_section_count_mismatch_rejected_in_turn(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _prevalidate_result_json_write

        ok, payload = _prevalidate_result_json_write(
            path="/work/result_binganshouye.json",
            content='{"checklist_category": "病案首页", "section_results": []}',
            append_mode=False,
            scan_bundle=self._scan_bundle(),
        )
        self.assertFalse(ok)
        codes = {e["code"] for e in payload.get("fatal_errors") or []}
        self.assertIn("section_count_mismatch", codes)

    def test_instance_name_mismatch_error_mentions_verbatim_copy(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _prevalidate_result_json_write

        bad = {
            "checklist_category": "病案首页",
            "section_results": [
                {
                    "section_index": 0,
                    "instance_name": "住院病历首页",  # renamed by LLM
                    "total": 1,
                    "pass_ids": ["CF-01"],
                    "na_ids": [],
                    "fails": [],
                }
            ],
        }
        ok, payload = _prevalidate_result_json_write(
            path="/work/result_binganshouye.json",
            content=json.dumps(bad, ensure_ascii=False),
            append_mode=False,
            scan_bundle=self._scan_bundle(),
        )
        self.assertFalse(ok)
        fatal = payload.get("fatal_errors") or []
        mismatch = next((e for e in fatal if e["code"] == "section_instance_mismatch"), None)
        self.assertIsNotNone(mismatch)
        self.assertIn("逐字复制", mismatch["message"])

    def test_valid_payload_allows_write(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _prevalidate_result_json_write

        good = {
            "checklist_category": "病案首页",
            "section_results": [
                {
                    "section_index": 0,
                    "instance_name": "病案首页",
                    "total": 1,
                    "pass_ids": ["CF-01"],
                    "na_ids": [],
                    "fails": [],
                }
            ],
        }
        ok, payload = _prevalidate_result_json_write(
            path="/work/result_binganshouye.json",
            content=json.dumps(good, ensure_ascii=False),
            append_mode=False,
            scan_bundle=self._scan_bundle(),
        )
        self.assertTrue(ok)
        self.assertEqual(payload, {})


class ExecuteCommandResultJsonSnapshotTests(unittest.TestCase):
    """A+ escape-hatch patch: indirect writes to /work/result_*.json via
    ``python3 << EOF ... open(..., 'w')`` must be detected post-exec by
    diffing a before/after snapshot and rejected with the same validator
    that guards write_file.
    """

    def _session(self) -> _FakeToolRuntimeSession:
        return _FakeToolRuntimeSession()

    def test_snapshot_lists_only_llm_result_json_files(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _snapshot_work_result_json_state

        session = self._session()
        session.files["/work/result_binganshouye.json"] = '{"checklist_category":"病案首页","section_results":[]}'
        session.files["/work/result_template_binganshouye.json"] = '{"skeleton":true}'
        session.files["/work/batch_binganshouye.json"] = '{"sections":[]}'
        session.files["/work/scan_summary.json"] = '{}'

        snapshot = _snapshot_work_result_json_state(session)
        self.assertIn("/work/result_binganshouye.json", snapshot)
        self.assertNotIn("/work/result_template_binganshouye.json", snapshot)
        self.assertNotIn("/work/batch_binganshouye.json", snapshot)

    def test_post_exec_diff_flags_malformed_indirect_write(self) -> None:
        """Simulate the actual escape path: execute_command creates a result
        file with bad JSON. Diff pre/post and prevalidate must reject it."""
        from app.services.deep_agent_tool_runtime_service import (
            _prevalidate_result_json_write,
            _snapshot_work_result_json_state,
        )

        session = self._session()
        # Pre: no result file present.
        pre = _snapshot_work_result_json_state(session)

        # Simulate ``python3 << EOF ... with open('/work/result_x.json','w'): ...``
        session.files["/work/result_binganshouye.json"] = '{"checklist_category":"病案首页", "section_results":['

        post = _snapshot_work_result_json_state(session)
        changed = [p for p, c in post.items() if pre.get(p) != c]
        self.assertEqual(changed, ["/work/result_binganshouye.json"])

        scan_bundle = ResultJsonPrevalidationTests._scan_bundle()
        ok, payload = _prevalidate_result_json_write(
            path=changed[0],
            content=post[changed[0]],
            append_mode=False,
            scan_bundle=scan_bundle,
        )
        self.assertFalse(ok)
        self.assertIn("JSON 语法错误", payload["error"])

    def test_post_exec_diff_passes_valid_indirect_write(self) -> None:
        from app.services.deep_agent_tool_runtime_service import (
            _prevalidate_result_json_write,
            _snapshot_work_result_json_state,
        )

        session = self._session()
        pre = _snapshot_work_result_json_state(session)
        good = {
            "checklist_category": "病案首页",
            "section_results": [
                {
                    "section_index": 0,
                    "instance_name": "病案首页",
                    "total": 1,
                    "pass_ids": ["CF-01"],
                    "na_ids": [],
                    "fails": [],
                }
            ],
        }
        session.files["/work/result_binganshouye.json"] = json.dumps(good, ensure_ascii=False)
        post = _snapshot_work_result_json_state(session)
        changed = [p for p, c in post.items() if pre.get(p) != c]
        self.assertEqual(changed, ["/work/result_binganshouye.json"])

        scan_bundle = ResultJsonPrevalidationTests._scan_bundle()
        ok, _payload = _prevalidate_result_json_write(
            path=changed[0],
            content=post[changed[0]],
            append_mode=False,
            scan_bundle=scan_bundle,
        )
        self.assertTrue(ok)


class TestEmptyResponseEnvelopeClassification(unittest.TestCase):
    """Empty child-run answers are classified from their own response envelope."""

    def _make_mocks(self, planning=True):
        mock_settings = MagicMock(
            sandbox_image="python:3.11-slim",
            sandbox_timeout_seconds=30,
            sandbox_staged_dir="/tmp/staged",
            storage_root="/tmp/storage",
            sandbox_host_storage_root="",
            deep_agent_planning=planning,
            deep_agent_context_compression=False,
        )
        mock_session = MagicMock()
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)
        mock_session.collect_output_artifacts.return_value = []
        mock_session.backend_name = "docker"
        mock_session.start_ms = 10
        mock_session.last_stdout_was_truncated = False
        return mock_settings, mock_session

    @staticmethod
    def _envelope(
        text: str,
        *,
        empty_class=None,
        finish_reason="stop",
        raw_content_length=0,
        reasoning_length=0,
        reasoning_field=None,
        requested_max_tokens=1024,
    ):
        from app.services.general_task_service import LLMRawMessageEnvelope

        return LLMRawMessageEnvelope(
            sanitized_content=text,
            finish_reason=finish_reason,
            usage={"completion_tokens": requested_max_tokens},
            requested_max_tokens=requested_max_tokens,
            raw_content_present=raw_content_length > 0,
            raw_content_length=raw_content_length,
            sanitized_content_length=len(text),
            reasoning_present=reasoning_length > 0,
            reasoning_length=reasoning_length,
            reasoning_field=reasoning_field,
            tool_calls_present=False,
            empty_class=empty_class,
        )

    def _run(
        self,
        envelopes,
        *,
        run_id="r-envelope",
        session=None,
        events=None,
        llm_config=None,
        planning=True,
    ):
        from app.services.general_agent_runtime_service import run_deep_agent

        mock_settings_obj, mock_session = self._make_mocks(planning=planning)
        if session is not None:
            mock_session = session
        captured_kwargs: list[dict] = []
        queue = list(envelopes)

        def fake_llm(_messages, **kwargs):
            captured_kwargs.append(kwargs)
            return queue.pop(0)

        with patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
             patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input")), \
             patch(f"{_AGENT_SVC}.get_settings", return_value=mock_settings_obj), \
             patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             patch(
                 "app.services.general_task_service.call_llm_raw_messages_envelope",
                 side_effect=fake_llm,
             ):
            try:
                result = run_deep_agent(
                    run_id=run_id,
                    system_prompt="test",
                    user_input="do it",
                    bound_files=[],
                    agent_policy={"max_steps": 5},
                    version_meta={},
                    llm_config=llm_config,
                    progress_callback=None if events is None else events.append,
                )
                return result, captured_kwargs, None
            except Exception as exc:  # noqa: BLE001
                return None, captured_kwargs, exc

    def test_llm_source_context_binds_the_real_run_id(self):
        _result, captured_kwargs, error = self._run([self._envelope("最终结果")], run_id="r-source-ctx")

        self.assertIsNone(error)
        self.assertEqual(
            captured_kwargs[0]["source_context"],
            {
                "source_kind": "general_run",
                "source_id": "r-source-ctx",
                "general_run_id": "r-source-ctx",
                "run_id": "r-source-ctx",
            },
        )

    def test_truncated_empty_answer_recovers_once_with_a_raised_budget(self):
        events: list[dict] = []
        result, captured_kwargs, error = self._run(
            [
                self._envelope(
                    "",
                    empty_class="truncated",
                    finish_reason="length",
                    reasoning_length=59,
                    reasoning_field="reasoning_content",
                ),
                self._envelope("最终结果"),
            ],
            events=events,
        )

        self.assertIsNone(error)
        self.assertEqual(result["output"], "最终结果")
        self.assertIn("llm_empty_envelope_recovery", result["warnings"])
        self.assertEqual(captured_kwargs[0]["max_tokens"], 1024)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 8192)

        steps = [s for s in result["trace"]["steps"] if s.get("tool") == "llm_empty_envelope"]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["empty_class"], "truncated")
        self.assertEqual(steps[0]["finish_reason"], "length")
        self.assertEqual(steps[0]["requested_max_tokens"], 1024)
        self.assertEqual(steps[0]["raw_content_length"], 0)
        self.assertEqual(steps[0]["sanitized_content_length"], 0)
        self.assertEqual(steps[0]["reasoning_length"], 59)
        self.assertEqual(steps[0]["recovery_ordinal"], 1)

        empty_events = [e for e in events if e["event_type"] == "llm_empty_envelope"]
        self.assertEqual(len(empty_events), 1)
        self.assertEqual(empty_events[0]["payload"]["empty_class"], "truncated")
        self.assertEqual(empty_events[0]["payload"]["recovery_ordinal"], 1)

    def test_truncated_recovery_raises_an_explicitly_configured_budget_to_the_floor(self):
        result, captured_kwargs, error = self._run(
            [
                self._envelope(
                    "",
                    empty_class="truncated",
                    finish_reason="length",
                    requested_max_tokens=1024,
                ),
                self._envelope("最终结果"),
            ],
            llm_config={"model": "", "temperature": None, "max_tokens": 1024},
        )

        self.assertIsNone(error)
        self.assertEqual(result["output"], "最终结果")
        # The configured budget owns the normal call; the single classified
        # recovery uses the existing 8192 cap because length exhaustion is proven.
        self.assertEqual(captured_kwargs[0]["max_tokens"], 1024)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 8192)
        self.assertIn("llm_empty_envelope_recovery", result["warnings"])

    def test_reasoning_only_recovery_raises_an_explicitly_configured_budget(self):
        _result, captured_kwargs, error = self._run(
            [
                self._envelope(
                    "",
                    empty_class="reasoning_only",
                    reasoning_length=120,
                    reasoning_field="reasoning_content",
                    requested_max_tokens=1024,
                ),
                self._envelope("最终结果"),
            ],
            llm_config={"model": "", "temperature": None, "max_tokens": 1024},
        )

        self.assertIsNone(error)
        self.assertEqual(captured_kwargs[0]["max_tokens"], 1024)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 4096)

    def test_reasoning_truncation_uses_the_existing_recovery_cap(self):
        result, captured_kwargs, error = self._run(
            [
                self._envelope(
                    "",
                    empty_class="truncated",
                    finish_reason="length",
                    reasoning_length=6000,
                    reasoning_field="reasoning_content",
                    requested_max_tokens=4000,
                ),
                self._envelope("最终结果"),
            ],
            llm_config={"model": "", "temperature": None, "max_tokens": 4000},
        )

        self.assertIsNone(error)
        self.assertEqual(result["output"], "最终结果")
        self.assertEqual(captured_kwargs[0]["max_tokens"], 4000)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 8192)

    def test_sanitized_away_never_raises_an_explicitly_configured_budget(self):
        _result, captured_kwargs, error = self._run(
            [
                self._envelope("", empty_class="sanitized_away", raw_content_length=42),
                self._envelope("最终结果"),
            ],
            llm_config={"model": "", "temperature": None, "max_tokens": 1024},
        )

        self.assertIsNone(error)
        self.assertEqual(captured_kwargs[0]["max_tokens"], 1024)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 1024)

    def test_execution_error_recovery_still_respects_an_explicit_budget(self):
        """The legacy recovery contract is unchanged by the envelope floor."""
        mock_settings_obj, mock_session = self._make_mocks(planning=False)
        mock_session.execute_command.return_value = (1, "", "boom: traceback")
        envelopes = [
            self._envelope('```python\nprint("try")\n```'),
            self._envelope("", empty_class="truncated", finish_reason="length"),
            self._envelope("最终结果"),
        ]
        captured_kwargs: list[dict] = []

        def fake_llm(_messages, **kwargs):
            captured_kwargs.append(kwargs)
            return envelopes.pop(0)

        with patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
             patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input")), \
             patch(f"{_AGENT_SVC}.get_settings", return_value=mock_settings_obj), \
             patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             patch(
                 "app.services.general_task_service.call_llm_raw_messages_envelope",
                 side_effect=fake_llm,
             ):
            from app.services.general_agent_runtime_service import DeepAgentError, run_deep_agent

            # The plain-text answer after a failed step still ends the run; only
            # the budget contract is under test here.
            with self.assertRaises(DeepAgentError):
                run_deep_agent(
                    run_id="r-exec-recovery-budget",
                    system_prompt="test",
                    user_input="do it",
                    bound_files=[],
                    agent_policy={"max_steps": 5},
                    version_meta={},
                    llm_config={"model": "", "temperature": None, "max_tokens": 1024},
                )

        self.assertEqual([kwargs["max_tokens"] for kwargs in captured_kwargs], [1024, 1024, 1024])

    def test_reasoning_only_empty_answer_recovers_once(self):
        result, captured_kwargs, error = self._run(
            [
                self._envelope(
                    "",
                    empty_class="reasoning_only",
                    reasoning_length=120,
                    reasoning_field="reasoning_content",
                ),
                self._envelope("最终结果"),
            ]
        )

        self.assertIsNone(error)
        self.assertEqual(result["output"], "最终结果")
        self.assertEqual(captured_kwargs[1]["max_tokens"], 4096)

    def test_sanitized_away_recovery_keeps_the_configured_budget(self):
        result, captured_kwargs, error = self._run(
            [
                self._envelope("", empty_class="sanitized_away", raw_content_length=42),
                self._envelope("最终结果"),
            ]
        )

        self.assertIsNone(error)
        self.assertEqual(result["output"], "最终结果")
        # Same planning-round budget on both calls: no envelope-driven raise.
        self.assertEqual(captured_kwargs[0]["max_tokens"], 1024)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 1024)
        self.assertIn("llm_empty_envelope_recovery", result["warnings"])

    def test_classified_recovery_happens_at_most_once_per_run(self):
        _result, captured_kwargs, error = self._run(
            [
                self._envelope("", empty_class="truncated", finish_reason="length"),
                self._envelope("", empty_class="truncated", finish_reason="length"),
            ]
        )

        self.assertIsNotNone(error)
        self.assertEqual(str(error), "llm_empty_after_recovery:truncated")
        self.assertEqual(len(captured_kwargs), 2)
        steps = [
            s for s in error.partial_trace["steps"] if s.get("tool") == "llm_empty_envelope"
        ]
        self.assertEqual(len(steps), 2)
        self.assertEqual([s["recovery_ordinal"] for s in steps], [1, 1])

    def test_true_empty_fails_closed_without_a_retry(self):
        _result, captured_kwargs, error = self._run(
            [self._envelope("", empty_class="true_empty")]
        )

        self.assertIsNotNone(error)
        self.assertEqual(str(error), "LLM returned empty response:true_empty")
        self.assertEqual(len(captured_kwargs), 1)
        steps = [
            s for s in error.partial_trace["steps"] if s.get("tool") == "llm_empty_envelope"
        ]
        self.assertEqual(steps[0]["recovery_ordinal"], 0)
        self.assertEqual(steps[0]["status"], "failed")

    def test_invalid_fails_closed_without_a_retry(self):
        _result, captured_kwargs, error = self._run(
            [self._envelope("", empty_class="invalid")]
        )

        self.assertIsNotNone(error)
        self.assertEqual(str(error), "LLM returned empty response:invalid")
        self.assertEqual(len(captured_kwargs), 1)

    def test_execution_error_recovery_stays_the_only_owner_after_a_failed_step(self):
        from app.services.general_agent_runtime_service import DeepAgentError

        mock_settings_obj, mock_session = self._make_mocks(planning=False)
        mock_session.execute_command.return_value = (1, "", "boom: traceback")
        envelopes = [
            self._envelope('```python\nprint("try")\n```'),
            self._envelope("", empty_class="truncated", finish_reason="length"),
            self._envelope("", empty_class="truncated", finish_reason="length"),
        ]
        captured_kwargs: list[dict] = []

        def fake_llm(_messages, **kwargs):
            captured_kwargs.append(kwargs)
            return envelopes.pop(0)

        with patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
             patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input")), \
             patch(f"{_AGENT_SVC}.get_settings", return_value=mock_settings_obj), \
             patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             patch(
                 "app.services.general_task_service.call_llm_raw_messages_envelope",
                 side_effect=fake_llm,
             ):
            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent = __import__(
                    "app.services.general_agent_runtime_service",
                    fromlist=["run_deep_agent"],
                ).run_deep_agent
                run_deep_agent(
                    run_id="r-mutually-exclusive",
                    system_prompt="test",
                    user_input="do it",
                    bound_files=[],
                    agent_policy={"max_steps": 5},
                    version_meta={},
                )

        # The execution-error recovery owns both empty rounds; the classified
        # recovery never fires, so the run ends on the legacy terminal error.
        self.assertEqual(str(ctx.exception), "model_output_unusable_after_execution_error")
        trace = ctx.exception.partial_trace
        self.assertNotIn(
            "llm_empty_envelope_recovery",
            [step.get("tool") for step in trace["steps"]],
        )
        self.assertTrue(
            any(step.get("tool") == "execution_error_recovery" for step in trace["steps"])
        )
        envelope_steps = [
            step for step in trace["steps"] if step.get("tool") == "llm_empty_envelope"
        ]
        self.assertEqual([step["recovery_ordinal"] for step in envelope_steps], [0, 0])

    # ── §5A: non-empty budget-truncated responses must never be success ──

    _INCIDENT_FRAGMENT = (
        "<<<PLAN>>>\n1. 收集素材与模板\n2. 生成大纲与分页结构\n3. 逐页填充内容，然后"
    )

    def test_incident_truncated_plan_fragment_recovers_and_is_never_output(self):
        """Regression for child 7643fc9a: finish_reason=length, 417 raw chars."""
        events: list[dict] = []
        result, captured_kwargs, error = self._run(
            [
                self._envelope(
                    self._INCIDENT_FRAGMENT,
                    finish_reason="length",
                    raw_content_length=417,
                    reasoning_length=1594,
                    reasoning_field="reasoning_content",
                    requested_max_tokens=1024,
                ),
                self._envelope("完整的最终结果"),
            ],
            events=events,
        )

        self.assertIsNone(error)
        self.assertEqual(result["output"], "完整的最终结果")
        self.assertNotIn("<<<PLAN>>>", result["output"])
        self.assertEqual(captured_kwargs[0]["max_tokens"], 1024)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 8192)

        steps = [s for s in result["trace"]["steps"] if s.get("tool") == "llm_truncated_envelope"]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["finish_reason"], "length")
        self.assertTrue(steps[0]["truncated_by_budget"])
        self.assertEqual(steps[0]["requested_max_tokens"], 1024)
        self.assertEqual(steps[0]["reasoning_length"], 1594)
        self.assertEqual(steps[0]["recovery_ordinal"], 1)
        self.assertEqual(steps[0]["trigger"], "truncated_response")

        truncated_events = [e for e in events if e["event_type"] == "llm_truncated_envelope"]
        self.assertEqual(len(truncated_events), 1)
        serialized = json.dumps(
            {"steps": result["trace"]["steps"], "events": events},
            ensure_ascii=False,
            default=str,
        )
        self.assertNotIn("<<<PLAN>>>", serialized)

    def test_repeat_truncation_fails_closed_without_exposing_the_fragment(self):
        result, captured_kwargs, error = self._run(
            [
                self._envelope(self._INCIDENT_FRAGMENT, finish_reason="length"),
                self._envelope("再次半截的结果", finish_reason="length"),
            ]
        )

        self.assertIsNone(result)
        self.assertEqual(str(error), "llm_truncated_after_recovery:length")
        self.assertEqual(len(captured_kwargs), 2)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 8192)
        self.assertNotIn(
            "<<<PLAN>>>",
            json.dumps(error.partial_trace["steps"], ensure_ascii=False, default=str),
        )

    def test_truncated_then_empty_shares_the_single_classified_recovery(self):
        _result, captured_kwargs, error = self._run(
            [
                self._envelope(self._INCIDENT_FRAGMENT, finish_reason="length"),
                self._envelope("", empty_class="truncated", finish_reason="length"),
            ]
        )

        self.assertEqual(str(error), "llm_empty_after_recovery:truncated")
        self.assertEqual(len(captured_kwargs), 2)
        ordinals = [
            step["recovery_ordinal"]
            for step in error.partial_trace["steps"]
            if step.get("tool") in {"llm_truncated_envelope", "llm_empty_envelope"}
        ]
        self.assertEqual(ordinals, [1, 1])

    def test_empty_then_truncated_shares_the_single_classified_recovery(self):
        _result, captured_kwargs, error = self._run(
            [
                self._envelope("", empty_class="truncated", finish_reason="length"),
                self._envelope(self._INCIDENT_FRAGMENT, finish_reason="length"),
            ]
        )

        self.assertEqual(str(error), "llm_truncated_after_recovery:length")
        self.assertEqual(len(captured_kwargs), 2)
        triggers = [
            step["trigger"]
            for step in error.partial_trace["steps"]
            if step.get("tool") in {"llm_truncated_envelope", "llm_empty_envelope"}
        ]
        self.assertEqual(triggers, ["empty_response", "truncated_response"])

    def test_execution_error_recovery_owns_a_truncated_response_too(self):
        from app.services.general_agent_runtime_service import DeepAgentError

        mock_settings_obj, mock_session = self._make_mocks(planning=False)
        mock_session.execute_command.return_value = (1, "", "boom: traceback")
        envelopes = [
            self._envelope('```python\nprint("try")\n```'),
            self._envelope(self._INCIDENT_FRAGMENT, finish_reason="length"),
            self._envelope(self._INCIDENT_FRAGMENT, finish_reason="length"),
        ]
        captured_kwargs: list[dict] = []

        def fake_llm(_messages, **kwargs):
            captured_kwargs.append(kwargs)
            return envelopes.pop(0)

        with patch(f"{_AGENT_SVC}.cleanup_staged_dir"), \
             patch(f"{_AGENT_SVC}.stage_input_files", return_value=Path("/tmp/staged/r/input")), \
             patch(f"{_AGENT_SVC}.get_settings", return_value=mock_settings_obj), \
             patch("app.services.sandbox_backend_adapter.resolve_effective_backend", return_value="docker"), \
             patch("app.services.sandbox_backend_adapter.DockerSandboxSession", return_value=mock_session), \
             patch(
                 "app.services.general_task_service.call_llm_raw_messages_envelope",
                 side_effect=fake_llm,
             ):
            from app.services.general_agent_runtime_service import run_deep_agent

            with self.assertRaises(DeepAgentError) as ctx:
                run_deep_agent(
                    run_id="r-truncated-exec-error",
                    system_prompt="test",
                    user_input="do it",
                    bound_files=[],
                    agent_policy={"max_steps": 5},
                    version_meta={},
                )

        # The legacy execution-error recovery stayed the sole owner: it produced
        # the terminal error and the classified allowance was never consumed.
        self.assertEqual(str(ctx.exception), "model_output_unusable_after_execution_error")
        steps = ctx.exception.partial_trace["steps"]
        self.assertTrue(any(step.get("tool") == "execution_error_recovery" for step in steps))
        self.assertEqual(
            [
                step["recovery_ordinal"]
                for step in steps
                if step.get("tool") == "llm_truncated_envelope"
            ],
            [0, 0],
        )

    def test_ordinary_short_answer_is_untouched(self):
        result, captured_kwargs, error = self._run([self._envelope("这是一个普通的短回答。")])

        self.assertIsNone(error)
        self.assertEqual(result["output"], "这是一个普通的短回答。")
        self.assertEqual(len(captured_kwargs), 1)
        self.assertNotIn("llm_empty_envelope_recovery", result["warnings"])
        self.assertEqual(
            [
                step
                for step in result["trace"]["steps"]
                if step.get("tool") in {"llm_truncated_envelope", "llm_empty_envelope"}
            ],
            [],
        )

    def test_non_truncated_long_deep_agent_run_completes_without_recovery(self):
        long_answer = "详细分析结果。" * 400
        session = self._make_mocks(planning=False)[1]
        session.execute_command.return_value = (0, "step ok", "")
        result, captured_kwargs, error = self._run(
            [
                self._envelope('```python\nprint("step")\n```'),
                self._envelope(long_answer),
            ],
            session=session,
            planning=False,
        )

        self.assertIsNone(error)
        self.assertEqual(result["output"], long_answer)
        self.assertEqual(len(captured_kwargs), 2)
        self.assertNotIn("llm_empty_envelope_recovery", result["warnings"])
        self.assertEqual(
            [
                step
                for step in result["trace"]["steps"]
                if step.get("tool") in {"llm_truncated_envelope", "llm_empty_envelope"}
            ],
            [],
        )

    def test_unclosed_fence_takes_the_evidence_path_only_when_finish_reason_is_length(self):
        unclosed = '```python\nprint("partial work")'

        # finish_reason=length → one evidence-backed recovery at the existing 8192 cap.
        result, captured_kwargs, error = self._run(
            [
                self._envelope(unclosed, finish_reason="length"),
                self._envelope("完整的最终结果"),
            ]
        )
        self.assertIsNone(error)
        self.assertEqual(captured_kwargs[1]["max_tokens"], 8192)
        self.assertNotIn("incomplete_code_block_retry", result["warnings"])
        self.assertEqual(
            len([s for s in result["trace"]["steps"] if s.get("tool") == "llm_truncated_envelope"]),
            1,
        )

        # finish_reason=stop → the legacy text-shape fence retry is unchanged.
        legacy_result, legacy_kwargs, legacy_error = self._run(
            [
                self._envelope(unclosed, finish_reason="stop"),
                self._envelope("完整的最终结果"),
            ]
        )
        self.assertIsNone(legacy_error)
        self.assertIn("incomplete_code_block_retry", legacy_result["warnings"])
        self.assertEqual(legacy_kwargs[1]["max_tokens"], 1024)
        self.assertEqual(
            [
                s
                for s in legacy_result["trace"]["steps"]
                if s.get("tool") == "llm_truncated_envelope"
            ],
            [],
        )

    def test_trace_and_events_never_carry_raw_content_or_reasoning(self):
        events: list[dict] = []
        _result, _kwargs, error = self._run(
            [
                self._envelope(
                    "",
                    empty_class="sanitized_away",
                    raw_content_length=len("<think>secret chain</think>"),
                ),
                self._envelope("", empty_class="sanitized_away", raw_content_length=5),
            ],
            events=events,
        )

        self.assertIsNotNone(error)
        serialized = json.dumps(
            {"steps": error.partial_trace["steps"], "events": events},
            ensure_ascii=False,
            default=str,
        )
        self.assertNotIn("secret chain", serialized)
        self.assertNotIn("<think>", serialized)


if __name__ == "__main__":
    unittest.main()
