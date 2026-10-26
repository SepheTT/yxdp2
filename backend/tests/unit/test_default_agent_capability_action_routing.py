from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.api.v1.chat import (
    _resolve_fresh_dedicated_action,
    _validate_fresh_dedicated_scope,
)
from app.schemas.chat import CreateFreshDedicatedSkillTaskRequest
from app.services.default_agent_capability_service import (
    derive_default_agent_capability_action,
)
from app.services.tool_runtime.orchestration_tools import (
    build_host_recovery_selection,
    build_orchestration_tool_catalog,
)
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


CHAT_CONTRACT = {
    "contract_schema_version": "v3",
    "mode": "chat",
    "result_surface": "chat_session",
    "runner_scope": "general",
}
CASE_CONTRACT = {
    "contract_schema_version": "v3",
    "mode": "job",
    "result_surface": "artifact_preview",
    "runner_scope": "general",
}


def _capability(
    skill_id: str = "skill-1",
    *,
    can_launch: bool = True,
    can_delegate: bool = True,
    can_auto_select: bool = False,
    completion_status: str = "valid_v3",
    execution_route: str = "child_run",
    shell: str | None = "chat",
    policy: str = "auto",
    launch_contract: dict | None = None,
    version_id: str | None = "version-1",
    reason: str | None = None,
) -> dict:
    row = {
        "skill_id": skill_id,
        "display": {
            "name": f"Capability {skill_id}",
            "description": "Produces a user-visible result.",
        },
        "availability": {
            "can_launch": can_launch,
            "can_delegate": can_delegate,
            "can_auto_select": can_auto_select,
            "reason": reason,
            "delegate_reason": None if can_delegate else "completion_contract_missing",
        },
        "completion_contract": {"status": completion_status},
        "resolved_version_id": version_id,
        "execution_route": execution_route,
        "preferred_entry_shell": shell,
        "entry_shell_policy": policy,
        "launch_contract": launch_contract if launch_contract is not None else CHAT_CONTRACT,
        "output_object_types": ["text"],
    }
    row["capability_action"] = derive_default_agent_capability_action(row)
    return row


def _run_ctx() -> RunToolContext:
    return RunToolContext.from_run(
        run_id="parent-run",
        user_id="user-1",
        is_admin=False,
        department_id="dept-1",
        audit_source_context={
            "chat_session_id": "parent-session",
            "current_user_message": "please do the work",
        },
        kb_scope={"doc_ids": ["doc-1"], "collection_ids": ["collection-1"]},
    )


def _dispatch_ctx() -> SandboxDispatchContext:
    ctx = SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=MagicMock(),
        strategy={},
        version_meta={},
        host_conn=object(),
    )
    ctx.capability_decision_state.enabled = True
    return ctx


class CapabilityActionDerivationTests(unittest.TestCase):
    def test_valid_child_contract_is_inline(self) -> None:
        action = derive_default_agent_capability_action(_capability())
        self.assertEqual(action["action"], "inline")
        self.assertEqual(action["target"], {"kind": "current_task", "transport": "messages"})

    def test_missing_child_contract_with_valid_pinned_target_is_dedicated(self) -> None:
        action = derive_default_agent_capability_action(
            _capability(can_delegate=False, completion_status="missing")
        )
        self.assertEqual(action["action"], "dedicated")
        self.assertEqual(action["target"]["kind"], "pinned_skill_chat")
        self.assertEqual(action["target"]["fresh_task_endpoint"], "/api/v1/chat/pinned-sessions/fresh")

    def test_table_review_entry_opens_its_run_page_not_a_chat(self) -> None:
        row = _capability(can_delegate=False, completion_status="missing", shell="chat")
        row["table_review_entry"] = True
        action = derive_default_agent_capability_action(row)
        self.assertEqual(action["action"], "dedicated")
        self.assertEqual(action["target"], {"kind": "run_page",
                                            "product_entry": "/skills/skill-1/run?skill_version_id=version-1"})
        self.assertIsNone(action["warning"])
        # A table review that can genuinely run inline still runs inline.
        inline = dict(_capability(), table_review_entry=True)
        self.assertEqual(derive_default_agent_capability_action(inline)["action"], "inline")

    def test_one_object_table_skill_carries_its_batch_entry_for_files(self) -> None:
        row = _capability(can_delegate=False, completion_status="missing")
        row["table_batch_run_entry"] = "/skills/batch-1/run?skill_version_id=bv1"
        target = derive_default_agent_capability_action(row)["target"]
        self.assertEqual(target["kind"], "pinned_skill_chat")
        self.assertEqual(target["table_batch_entry"], "/skills/batch-1/run?skill_version_id=bv1")
        plain = derive_default_agent_capability_action(_capability(can_delegate=False, completion_status="missing"))
        self.assertNotIn("table_batch_entry", plain["target"])

    def test_invalid_child_contract_with_valid_case_target_is_dedicated(self) -> None:
        action = derive_default_agent_capability_action(_capability(
            can_delegate=False,
            completion_status="invalid",
            execution_route="entry_shell",
            shell="case_workspace",
            policy="case_workspace",
            launch_contract=CASE_CONTRACT,
        ))
        self.assertEqual(action["action"], "dedicated")
        self.assertEqual(action["target"]["kind"], "case_workspace")
        self.assertIn("skill_version_id=version-1", action["target"]["product_entry"])

    def test_missing_contract_without_product_target_is_unavailable(self) -> None:
        action = derive_default_agent_capability_action(_capability(
            can_delegate=False,
            completion_status="missing",
            shell="chat",
            launch_contract={},
        ))
        self.assertEqual(action["action"], "unavailable")
        self.assertEqual(action["reason"], "dedicated_launch_contract_conflict")

    def test_launch_version_and_runtime_failures_are_unavailable(self) -> None:
        cases = [
            (_capability(can_launch=False, reason="runtime_not_ready"), "runtime_not_ready"),
            (_capability(version_id=None), "version_unavailable"),
        ]
        for capability, reason in cases:
            with self.subTest(reason=reason):
                action = derive_default_agent_capability_action(capability)
                self.assertEqual(action["action"], "unavailable")
                self.assertEqual(action["reason"], reason)

    def test_editor_or_conflicting_policy_never_becomes_dedicated(self) -> None:
        editor = _capability(
            can_delegate=False,
            completion_status="missing",
            execution_route="entry_shell",
            shell="case_workspace",
            launch_contract={"mode": "workspace", "result_surface": "workspace_editor"},
        )
        conflict = _capability(
            can_delegate=False,
            completion_status="missing",
            policy="case_workspace",
        )
        self.assertEqual(derive_default_agent_capability_action(editor)["reason"], "editor_target_forbidden")
        self.assertEqual(derive_default_agent_capability_action(conflict)["reason"], "entry_shell_policy_conflict")

    def test_auto_select_cannot_bypass_child_gate_and_dedicated_remains_confirmed(self) -> None:
        action = derive_default_agent_capability_action(_capability(
            can_delegate=False,
            can_auto_select=True,
            completion_status="missing",
        ))
        self.assertEqual(action["action"], "dedicated")
        self.assertIsNotNone(action["warning"])


class DedicatedEligibilityAndScopeTests(unittest.TestCase):
    def _request(self) -> CreateFreshDedicatedSkillTaskRequest:
        return CreateFreshDedicatedSkillTaskRequest(
            skill_id="skill-1",
            skill_version_id="version-1",
            client_request_id="request-1",
            original_request="do the work",
            file_ids=["file-1"],
            referenced_file_ids=["file-2"],
            selected_document_ids=["doc-1"],
            selected_collection_ids=["collection-1"],
            parent_run_id="parent-run",
            parent_session_id="parent-session",
            validated_target={"kind": "pinned_skill_chat"},
        )

    @patch("app.services.launch_contract_service.resolve_version_completion_contract")
    @patch("app.services.skill_service.resolve_preferred_entry_shell", return_value="chat")
    @patch("app.services.launch_contract_service.infer_launch_contract", return_value=CHAT_CONTRACT)
    @patch("app.services.skill_run_service.resolve_public_run_target")
    def test_exact_version_is_revalidated_without_latest_fallback(
        self,
        resolve_target,
        _infer,
        _shell,
        completion,
    ) -> None:
        resolve_target.return_value = {
            "skill": {"skill_id": "skill-1"},
            "version": {"skill_id": "skill-1", "skill_version_id": "version-1", "is_published": True},
            "can_run": True,
        }
        completion.return_value = SimpleNamespace(status="missing", is_valid_v3=False)
        _skill, version, action = _resolve_fresh_dedicated_action(
            object(),
            skill_id="skill-1",
            skill_version_id="version-1",
            user_id="user-1",
            is_admin=False,
        )
        self.assertEqual(version["skill_version_id"], "version-1")
        self.assertEqual(action["action"], "dedicated")
        resolve_target.assert_called_once_with(
            unittest.mock.ANY,
            "skill-1",
            user_id="user-1",
            is_admin=False,
            version_id="version-1",
        )

    @patch("app.services.skill_run_service.resolve_public_run_target")
    def test_unknown_archived_or_changed_version_fails_closed(self, resolve_target) -> None:
        cases = [
            ({"skill": None, "version": None, "can_run": False}, 404, "dedicated_skill_not_found"),
            ({"skill": {"skill_id": "skill-1"}, "version": None, "can_run": False}, 409, "dedicated_skill_version_stale"),
            ({
                "skill": {"skill_id": "skill-1"},
                "version": {"skill_version_id": "latest-other", "is_published": True},
                "can_run": True,
            }, 409, "dedicated_skill_version_stale"),
        ]
        for resolved, status, detail in cases:
            with self.subTest(detail=detail):
                resolve_target.return_value = resolved
                with self.assertRaises(HTTPException) as caught:
                    _resolve_fresh_dedicated_action(
                        object(),
                        skill_id="skill-1",
                        skill_version_id="version-1",
                        user_id="user-1",
                        is_admin=False,
                    )
                self.assertEqual(caught.exception.status_code, status)
                self.assertEqual(caught.exception.detail, detail)

    @patch("app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids")
    @patch("app.services.general_task_service._resolve_runtime_files")
    def test_files_and_each_scope_identity_are_revalidated(
        self,
        resolve_files,
        resolve_docs,
    ) -> None:
        resolve_files.return_value = [{"file_id": "file-1"}, {"file_id": "file-2"}]
        resolve_docs.side_effect = [["doc-1"], ["bound-doc"]]
        resolved = _validate_fresh_dedicated_scope(
            object(),
            req=self._request(),
            user_id="user-1",
            is_admin=False,
        )
        self.assertEqual([row["file_id"] for row in resolved], ["file-1", "file-2"])
        resolve_files.assert_called_once_with(
            unittest.mock.ANY,
            ["file-1", "file-2"],
            "user-1",
            is_admin=False,
        )
        self.assertEqual(resolve_docs.call_count, 2)

    @patch("app.services.general_task_service._resolve_runtime_files", side_effect=ValueError("hidden"))
    def test_unauthorized_file_is_a_bounded_rejection(self, _resolve_files) -> None:
        with self.assertRaises(HTTPException) as caught:
            _validate_fresh_dedicated_scope(
                object(),
                req=self._request(),
                user_id="user-1",
                is_admin=False,
            )
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.detail, "dedicated_file_scope_unavailable")


class MixedCapabilityDeliveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.inline = _capability("inline", can_auto_select=True, version_id="version-inline")
        self.dedicated = _capability(
            "dedicated",
            can_delegate=False,
            can_auto_select=True,
            completion_status="missing",
            version_id="version-dedicated",
        )
        self.unavailable = _capability(
            "unavailable",
            can_delegate=False,
            completion_status="missing",
            launch_contract={},
            version_id="version-unavailable",
        )

    def _projection(self, *rows: dict) -> dict:
        return {"items": list(rows), "total": len(rows), "page": 1, "page_size": 100}

    def test_mixed_pending_snapshot_keeps_both_actions_and_excludes_unavailable_cta(self) -> None:
        ctx = _dispatch_ctx()
        with patch(
            "app.services.capability_library_service.list_capability_library",
            return_value=self._projection(self.inline, self.dedicated, self.unavailable),
        ):
            payload = build_orchestration_tool_catalog()["list_skills"].build_executor(
                _run_ctx(), ctx
            )({"keyword": "presentation", "limit": 20}).payload

        self.assertEqual(payload["inline_total"], 1)
        self.assertEqual(payload["dedicated_total"], 1)
        self.assertEqual(payload["unavailable_total"], 1)
        self.assertEqual([row["action"] for row in payload["skills"]], ["inline", "dedicated"])
        self.assertEqual(set(ctx.capability_decision_state.pending_candidates), {"inline", "dedicated"})
        self.assertEqual(payload["unavailable_reason_counts"], {"dedicated_launch_contract_conflict": 1})

    def test_mixed_request_selection_contains_exact_versions_targets_and_handoff(self) -> None:
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.record_pending([
            self.inline["capability_action"] | {
                "skill_id": "inline",
                "resolved_version_id": "version-inline",
            },
            self.dedicated["capability_action"] | {
                "skill_id": "dedicated",
                "resolved_version_id": "version-dedicated",
            },
        ])
        ctx.capability_decision_state.deliver_pending_for_round(2)
        current = {"inline": self.inline, "dedicated": self.dedicated}
        with patch(
            "app.services.tool_runtime.orchestration_tools.revalidate_delivered_candidates",
            return_value=(current, [self.inline, self.dedicated]),
        ), patch(
            "app.services.tool_runtime.orchestration_tools._selection_handoff_context",
            return_value={
                "parent_run_id": "parent-run",
                "parent_session_id": "parent-session",
                "original_request": "please do the work",
                "file_ids": ["file-1"],
                "referenced_file_ids": ["file-2"],
                "selected_document_ids": ["doc-1"],
                "selected_collection_ids": ["collection-1"],
            },
        ):
            payload = build_orchestration_tool_catalog()["request_skill_selection"].build_executor(
                _run_ctx(), ctx
            )({
                "reason": "ambiguous",
                "skill_ids": ["inline", "dedicated"],
                "content_source": {"kind": "previous_answer"},
            }).payload

        self.assertEqual(payload["selection"]["reason"], "ambiguous")
        self.assertEqual(payload["output"], "请选择一个能力继续。")
        candidates = payload["selection"]["candidates"]
        self.assertEqual([row["action"] for row in candidates], ["inline", "dedicated"])
        self.assertEqual(candidates[0]["skill_version_id"], "version-inline")
        self.assertEqual(candidates[1]["skill_version_id"], "version-dedicated")
        self.assertEqual(candidates[0]["content_source"], {"kind": "previous_answer"})
        self.assertEqual(candidates[1]["handoff_context"]["file_ids"], ["file-1"])

    def test_host_pre_dispatch_mixed_does_not_auto_run_inline(self) -> None:
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.record_pending([
            {**self.inline, **self.inline["capability_action"]},
            {**self.dedicated, **self.dedicated["capability_action"]},
        ])
        ctx.capability_decision_state.deliver_pending_for_round(2)
        with patch(
            "app.services.tool_runtime.orchestration_tools.revalidate_delivered_candidates",
            return_value=(
                {"inline": self.inline, "dedicated": self.dedicated},
                [self.inline, self.dedicated],
            ),
        ), patch(
            "app.services.tool_runtime.orchestration_tools._selection_handoff_context",
            return_value={"parent_run_id": "parent-run", "parent_session_id": "parent-session", "original_request": "work"},
        ), patch("app.services.general_task_service.run_skill_sync") as run_child:
            result = build_orchestration_tool_catalog()["run_skill"].build_executor(
                _run_ctx(), ctx
            )({"skill_id": "inline", "input_text": "work"})

        self.assertEqual(result.payload["code"], "host_capability_selection_required")
        self.assertEqual(result.payload["output"], "请选择一个能力继续。")
        self.assertEqual(len(result.payload["selection"]["candidates"]), 2)
        run_child.assert_not_called()

    def test_host_recovery_revalidates_mixed_snapshot(self) -> None:
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.record_pending([
            {**self.inline, **self.inline["capability_action"]},
            {**self.dedicated, **self.dedicated["capability_action"]},
        ])
        ctx.capability_decision_state.deliver_pending_for_round(2)
        with patch(
            "app.services.tool_runtime.orchestration_tools.revalidate_delivered_candidates",
            return_value=(
                {"inline": self.inline, "dedicated": self.dedicated},
                [self.inline, self.dedicated],
            ),
        ), patch(
            "app.services.tool_runtime.orchestration_tools._selection_handoff_context",
            return_value={"parent_run_id": "parent-run", "parent_session_id": "parent-session", "original_request": "work"},
        ):
            payload = build_host_recovery_selection(_run_ctx(), ctx)

        self.assertEqual([row["action"] for row in payload["selection"]["candidates"]], ["inline", "dedicated"])
        self.assertEqual(payload["output"], "请选择一个能力继续。")


if __name__ == "__main__":
    unittest.main()
