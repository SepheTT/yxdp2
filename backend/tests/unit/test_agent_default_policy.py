from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.agent_default_policy import (
    AgentDefaultPolicyError,
    DEFAULT_AGENT_METHOD_VERSION,
    DEFAULT_AGENT_POLICY,
    DEFAULT_AGENT_TOOL_RUNTIME_TOOLS,
    default_agent_asset_root,
    synthetic_default_agent_version_metadata,
    validate_synthetic_default_agent_version_metadata,
)
from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
    DEFAULT_AGENT_SKILL_NAME,
    DEFAULT_AGENT_VERSION_ID,
)


class AgentDefaultPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tool_specs = [{
            "name": "search_skill_kb",
            "owner": "python",
            "parameters": {"type": "object"},
        }]

    def test_synthetic_metadata_is_exact_and_database_independent(self) -> None:
        value = synthetic_default_agent_version_metadata(tool_specs=self.tool_specs)

        self.assertEqual(value["skill_id"], DEFAULT_AGENT_SKILL_ID)
        self.assertEqual(value["skill_version_id"], DEFAULT_AGENT_VERSION_ID)
        self.assertEqual(value["skill_name"], DEFAULT_AGENT_SKILL_NAME)
        self.assertEqual(value["runtime_adapter"], DEFAULT_AGENT_RUNTIME_ADAPTER)
        self.assertEqual(value["execution_profile"], "general_flexible")
        self.assertEqual(value["runtime_mode"], "deep_agent")
        self.assertEqual(value["execution_protocol"], "tool_runtime_v1")
        self.assertEqual(value["agent_policy_json"], DEFAULT_AGENT_POLICY)
        self.assertEqual(value["tool_runtime_tools_json"], DEFAULT_AGENT_TOOL_RUNTIME_TOOLS)
        self.assertEqual(value["method_version"], DEFAULT_AGENT_METHOD_VERSION)
        self.assertEqual(len(value["method_compile_hash"]), 64)
        self.assertEqual(value["bundle_root_path"], str(default_agent_asset_root()))

    def test_any_identity_or_policy_drift_fails_closed(self) -> None:
        value = synthetic_default_agent_version_metadata(tool_specs=self.tool_specs)
        for field, replacement in (
            ("skill_version_id", "wrong-version"),
            ("runtime_adapter", "wrong-adapter"),
            ("method_compile_hash", "0" * 64),
        ):
            with self.subTest(field=field):
                drifted = {**value, field: replacement}
                with self.assertRaisesRegex(
                    AgentDefaultPolicyError,
                    "agent_default_policy_identity_invalid",
                ):
                    validate_synthetic_default_agent_version_metadata(
                        drifted,
                        tool_specs=self.tool_specs,
                    )

    def test_packaged_assets_and_required_tool_families_exist(self) -> None:
        from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
        from app.services.agent_runtime_contracts import default_agent_system_prompt

        root = default_agent_asset_root()
        self.assertTrue((root / "system-prompt.md").is_file())
        self.assertTrue((root / "scripts" / "spreadsheet_profile.py").is_file())
        prompt = default_agent_system_prompt()
        self.assertIn("Capability questions", prompt)
        self.assertIn("do not present current dynamic availability", prompt)
        self.assertIn("checked only when the user makes an execution request", prompt)
        self.assertIn("Do not call list_skills", prompt)
        self.assertIn("do not present current dynamic availability or a specific output format", prompt)
        self.assertIn("Before any other side-effecting execution for a non-trivial work request", prompt)
        names = {
            item["name"]
            for item in get_default_agent_tool_specs(include_web_search=False)
        }
        self.assertTrue({
            "list_skills",
            "run_skill",
            "create_rich_artifact",
            "search_skill_kb",
        }.issubset(names))

    def test_prompt_keeps_pure_capability_consultation_tool_free(self) -> None:
        from app.services.agent_runtime_contracts import default_agent_system_prompt

        prompt = default_agent_system_prompt()
        self.assertIn("Capability questions", prompt)
        self.assertIn("Do not call list_skills", prompt)
        self.assertIn("merely to answer whether something is possible", prompt)
        self.assertIn("only to questions about possibility", prompt)

    def test_prompt_discovers_explicit_deliverables_before_optional_details(self) -> None:
        from app.services.agent_runtime_contracts import default_agent_system_prompt

        prompt = default_agent_system_prompt()
        self.assertIn("Capability discovery is a read-only execution-planning step", prompt)
        self.assertIn(
            "An explicit request to create, generate, make, produce, build, export, or deliver a concrete artifact",
            prompt,
        )
        self.assertIn(
            "call list_skills with that focused term before asking for optional task details",
            prompt,
        )
        self.assertIn("selected Capability, dedicated task, or child Skill", prompt)
        self.assertIn("explicit artifact-delivery request is not a capability question", prompt)

    def test_prompt_clarifies_unfocused_requests_without_ungrounded_discovery(self) -> None:
        from app.services.agent_runtime_contracts import default_agent_system_prompt

        prompt = default_agent_system_prompt()
        self.assertIn(
            "when no focused term is present, ask a clarifying question instead of running ungrounded discovery",
            prompt,
        )

    def test_executor_rejects_frozen_policy_drift_before_dispatch_context(self) -> None:
        from app.services.agent_default_tool_executor_service import (
            AgentDefaultToolExecutionError,
            _dispatch,
        )
        from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
        from app.services.agent_runtime_phase6_host_service import (
            default_capability_state,
            default_orchestration_state,
            default_runtime_counters,
        )

        tool_specs = get_default_agent_tool_specs(include_web_search=False)
        metadata = synthetic_default_agent_version_metadata(tool_specs=tool_specs)
        metadata["method_compile_hash"] = "0" * 64
        invocation = {
            "run_id": "runtime-run-1",
            "tool_name": "search_skill_kb",
            "frozen_target_json": {
                "tool_specs": tool_specs,
                "default_agent_version_metadata": metadata,
            },
            "capability_state_json": default_capability_state(),
            "orchestration_state_json": default_orchestration_state(),
            "runtime_counters_json": default_runtime_counters(),
        }
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        with patch(
            "app.services.agent_default_tool_executor_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_default_tool_executor_service._workspace",
        ) as workspace, patch(
            "app.services.agent_default_tool_executor_service.build_tool_runtime_tool_set",
        ) as build_tools:
            with self.assertRaisesRegex(
                AgentDefaultToolExecutionError,
                "agent_default_policy_identity_invalid",
            ):
                _dispatch(invocation)
        workspace.assert_not_called()
        build_tools.assert_not_called()

    def test_executor_restores_structured_target_without_hidden_skill_row(self) -> None:
        self._assert_executor_restores_structured_target(
            tool_name="run_skill",
            args={"skill_id": "skill-child", "input_text": "safe input"},
            composer_context={},
        )

    def test_prepare_discovery_restores_target_and_composer_context_without_hidden_skill_row(self) -> None:
        # prepare may carry a stale target, but only discovery may dispatch.
        # plan.md section 3.6 forbids run_skill even for requested/default targets.
        self._assert_executor_restores_structured_target(
            tool_name="list_skills",
            args={"keyword": "safe input"},
            composer_context={"composer_skill_mode": "prepare", "composer_intent": "material_task"},
        )

    def _assert_executor_restores_structured_target(self, *, tool_name, args, composer_context) -> None:
        from app.services.agent_default_tool_executor_service import _dispatch
        from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
        from app.services.agent_material_prepare_policy import discovery_only
        from app.services.agent_runtime_phase6_host_service import (
            default_capability_state,
            default_orchestration_state,
            default_runtime_counters,
        )

        prepare = discovery_only(composer_context)
        tool_specs = get_default_agent_tool_specs(include_web_search=False, material_prepare=prepare)
        structured_target = {
            "skill_id": "skill-child",
            "skill_version_id": "version-child",
            "source": "requested",
        }
        invocation = {
            "run_id": "runtime-run-1",
            "invocation_id": "invocation-1",
            "resource_id": "chat-1",
            "subject_user_id": "user-1",
            "department_id": "department-1",
            "tool_name": tool_name,
            "args_json": args,
            "frozen_target_json": {
                "caller_role": "member",
                "current_user_message": "use the selected skill",
                **composer_context,
                "runtime_file_ids": ["file-1"],
                "kb_scope": {"doc_ids": ["doc-1"]},
                "structured_skill_target": structured_target,
                "tool_specs": tool_specs,
                "default_agent_version_metadata": synthetic_default_agent_version_metadata(
                    tool_specs=tool_specs,
                ),
            },
            "capability_state_json": default_capability_state(
                frozen_target={"structured_skill_target": structured_target},
            ),
            "orchestration_state_json": default_orchestration_state(),
            "runtime_counters_json": default_runtime_counters(),
        }
        conn = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = conn
        context.__exit__.return_value = False
        manager = MagicMock()
        manager.__enter__.return_value = manager
        manager.__exit__.return_value = False
        tool_set = MagicMock()
        tool_set.dispatch.return_value = MagicMock(payload={"ok": True})
        run_context = MagicMock()
        with patch(
            "app.services.agent_default_tool_executor_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_default_tool_executor_service._workspace",
            return_value=("workspace:fixture", Path("/tmp/workspace"), Path("/tmp/input")),
        ), patch(
            "app.services.agent_default_tool_executor_service._stage_runtime_inputs", return_value=([], []),
        ) as stage_inputs, patch(
            "app.services.agent_default_tool_executor_service.LazySandboxSessionManager",
            return_value=manager,
        ) as sandbox_manager, patch(
            "app.services.agent_default_tool_executor_service.RunToolContext.from_run",
            return_value=run_context,
        ) as from_run, patch(
            "app.services.agent_default_tool_executor_service.build_tool_runtime_tool_set",
            return_value=tool_set,
        ) as build_tools:
            payload, dispatch_context = _dispatch(invocation)

        self.assertEqual(payload["ok"], True)
        self.assertEqual(payload["sandbox_workspace_ref"], "workspace:fixture")
        self.assertEqual(
            dispatch_context.capability_decision_state.frozen_target,
            structured_target,
        )
        self.assertEqual(
            dispatch_context.version_meta["skill_version_id"],
            DEFAULT_AGENT_VERSION_ID,
        )
        self.assertEqual(
            sandbox_manager.call_args.kwargs["skill_dir"],
            str(default_agent_asset_root()),
        )
        self.assertEqual(
            from_run.call_args.kwargs["audit_source_context"]["structured_skill_target"],
            structured_target,
        )
        self.assertEqual(
            from_run.call_args.kwargs["audit_source_context"]["composer_skill_mode"],
            composer_context.get("composer_skill_mode"),
        )
        self.assertEqual(
            from_run.call_args.kwargs["audit_source_context"]["composer_intent"],
            composer_context.get("composer_intent"),
        )
        self.assertIs(build_tools.call_args.kwargs["run_ctx"], run_context)
        tool_set.dispatch.assert_called_once_with(tool_name, args)
        if prepare:
            stage_inputs.assert_not_called()
        else:
            stage_inputs.assert_called_once_with(conn, invocation, Path("/tmp/input"))

    def test_selected_skill_must_run_before_a_new_qfo_subtask(self) -> None:
        from app.services.agent_default_tool_executor_service import _dispatch
        from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
        from app.services.agent_runtime_phase6_host_service import (
            default_capability_state,
            default_orchestration_state,
            default_runtime_counters,
        )

        tool_specs = get_default_agent_tool_specs(
            include_web_search=False,
            composable_qfo=True,
        )
        structured_target = {
            "skill_id": "skill-child",
            "skill_version_id": "version-child",
            "source": "requested",
        }
        invocation = {
            "run_id": "runtime-run-1",
            "attempt_id": "attempt-1",
            "invocation_id": "invocation-1",
            "resource_id": "chat-1",
            "subject_user_id": "user-1",
            "tool_name": "document_source_quote",
            "args_json": {"action": "query", "query_text": "new source question"},
            "frozen_target_json": {
                "structured_skill_target": structured_target,
                "tool_specs": tool_specs,
                "default_agent_version_metadata": synthetic_default_agent_version_metadata(
                    tool_specs=tool_specs,
                ),
            },
            "capability_state_json": default_capability_state(
                frozen_target={"structured_skill_target": structured_target},
            ),
            "orchestration_state_json": default_orchestration_state(),
            "runtime_counters_json": default_runtime_counters(),
        }
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        with patch(
            "app.services.agent_default_tool_executor_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_controlled_excerpt_tool_service.execute_controlled_excerpt_tool",
        ) as execute_qfo:
            blocked, dispatch_context = _dispatch(invocation)

        self.assertFalse(blocked["ok"])
        self.assertEqual("requested_skill_target_required", blocked["code"])
        self.assertIsNone(dispatch_context)
        execute_qfo.assert_not_called()

        after_skill = default_capability_state(
            frozen_target={"structured_skill_target": structured_target},
        )
        after_skill.update(
            {
                "capability_executed": True,
                "capability_outcome": "success",
                "decision_path_committed": True,
                "first_child_skill_id": "skill-child",
            }
        )
        invocation["capability_state_json"] = after_skill
        with patch(
            "app.services.agent_default_tool_executor_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_controlled_excerpt_tool_service.execute_controlled_excerpt_tool",
            return_value={"ok": True, "phase": "query"},
        ) as execute_qfo_after_skill:
            allowed, _dispatch_context = _dispatch(invocation)

        self.assertTrue(allowed["ok"])
        self.assertEqual("query", allowed["phase"])
        execute_qfo_after_skill.assert_called_once()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
