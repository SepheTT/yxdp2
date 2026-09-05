from __future__ import annotations

from copy import deepcopy
import unittest
from unittest.mock import patch

from app.api.v1.chat import _attach_capability_selection_events
from app.services.agent_default_finalizer_service import _artifact_projection
from app.services.agent_default_tool_executor_service import _normalize_result
from app.services.agent_runtime_contracts import AgentRuntimeContractError
from app.services.tool_runtime.orchestration_tools import is_capability_selection_control


def _candidate(skill_id: str, version_id: str) -> dict:
    return {
        "skill_id": skill_id,
        "skill_version_id": version_id,
        "skill_name": f"Skill {skill_id}",
        "action": "dedicated",
        "validated_target": {
            "kind": "pinned_skill_chat",
            "product_entry": f"/skills/{skill_id}/chat",
            "fresh_task_endpoint": "/api/v1/chat/pinned-sessions/fresh",
        },
        "handoff_context": {"parent_run_id": "run-1"},
        "content_source": {"kind": "request"},
        "warning": "confirmation required",
    }


def _selection_result(*, tool_name: str = "run_skill") -> dict:
    if tool_name == "request_skill_selection":
        code = "skill_selection_required"
        reason = "selection_required"
    else:
        code = "host_capability_selection_required"
        reason = "host_pre_dispatch_selection_required"
    return {
        "ok": True,
        "code": code,
        "control": "request_user_selection",
        "terminal": True,
        "terminal_reason": reason,
        "selection": {
            "reason": "ambiguous",
            "candidates": [
                _candidate("skill-a", "version-a"),
                _candidate("skill-b", "version-b"),
            ],
        },
        "display_summary": "请选择一个能力继续",
    }


def _strict_kwargs(*, tool_name: str = "run_skill") -> dict:
    return {
        "tool_name": tool_name,
        "receipt_status": "succeeded",
        "effect_committed": True,
        "termination_eligible": False,
        "result": _selection_result(tool_name=tool_name),
        "business_refs": [],
        "artifact_refs": [],
        "capability_executed": False,
        "child_run_exists": False,
    }


class CapabilitySelectionControlTests(unittest.TestCase):
    def test_strict_predicate_accepts_both_authoritative_selection_paths(self) -> None:
        self.assertTrue(is_capability_selection_control(**_strict_kwargs()))
        self.assertTrue(
            is_capability_selection_control(
                **_strict_kwargs(tool_name="request_skill_selection")
            )
        )

    def test_strict_predicate_rejects_every_child_or_malformed_boundary(self) -> None:
        cases: dict[str, tuple[str, object]] = {
            "failed_receipt": ("receipt_status", "failed"),
            "effect_not_committed": ("effect_committed", False),
            "termination_eligible": ("termination_eligible", True),
            "capability_executed": ("capability_executed", True),
            "actual_child": ("child_run_exists", True),
            "business_ref": ("business_refs", ["child-run-1"]),
            "artifact_ref": ("artifact_refs", ["artifact-1"]),
        }
        for label, (key, value) in cases.items():
            with self.subTest(label=label):
                kwargs = _strict_kwargs()
                kwargs[key] = value
                self.assertFalse(is_capability_selection_control(**kwargs))

        result_cases = {
            "wrong_code": {"code": "other"},
            "wrong_control": {"control": "terminate"},
            "not_terminal": {"terminal": False},
            "wrong_reason": {"terminal_reason": "selection_required"},
            "empty_selection": {"selection": {"reason": "ambiguous", "candidates": []}},
            "child_id": {"child_run_id": "child-run-1"},
        }
        for label, update in result_cases.items():
            with self.subTest(label=label):
                kwargs = _strict_kwargs()
                kwargs["result"] = {**kwargs["result"], **update}
                self.assertFalse(is_capability_selection_control(**kwargs))

        for missing in ("skill_id", "skill_version_id", "action", "validated_target"):
            with self.subTest(missing=missing):
                kwargs = _strict_kwargs()
                result = deepcopy(kwargs["result"])
                result["selection"]["candidates"][0].pop(missing)
                kwargs["result"] = result
                self.assertFalse(is_capability_selection_control(**kwargs))

    def test_normalize_maps_all_selection_reasons_without_widening_failures(self) -> None:
        for reason in (
            "selection_required",
            "entry_shell_required",
            "host_pre_dispatch_selection_required",
        ):
            with self.subTest(reason=reason):
                result = _normalize_result(
                    "request_skill_selection",
                    {"ok": True, "terminal": True, "terminal_reason": reason},
                )
                self.assertEqual(result["control"], "request_user_selection")
        self.assertEqual(
            _normalize_result(
                "run_skill",
                {"ok": False, "terminal": True, "terminal_reason": "tool_failed"},
            )["control"],
            "terminate",
        )

    @patch("app.services.agent_default_finalizer_service.fetch_one")
    def test_only_strict_selection_skips_the_child_result_contract(self, fetch_one) -> None:
        fetch_one.return_value = {"child_exists": False}
        row = {
            "invocation_id": "invocation-1",
            "tool_name": "run_skill",
            "status": "succeeded",
            "effect_committed": True,
            "termination_eligible": False,
            "result_json": _selection_result(),
            "business_refs": [],
            "artifact_refs": [],
        }
        self.assertEqual(
            _artifact_projection(
                object(),
                rows=[row],
                chat_session_id="chat-1",
                run_id="run-1",
                capability_executed=False,
            ),
            {},
        )
        self.assertEqual(fetch_one.call_count, 1)

        malformed_cases = {
            "wrong_reason": {"terminal_reason": "selection_required"},
            "empty_selection": {"selection": {"candidates": []}},
            "wrong_control": {"control": "terminate"},
            "business_child": {},
            "artifact": {},
            "actual_child": {},
        }
        for label, result_update in malformed_cases.items():
            with self.subTest(label=label):
                bad = deepcopy(row)
                bad["result_json"] = {**bad["result_json"], **result_update}
                bad["business_refs"] = ["child-run-1"] if label == "business_child" else []
                bad["artifact_refs"] = ["artifact-1"] if label == "artifact" else []
                fetch_one.return_value = {"child_exists": label == "actual_child"}
                with self.assertRaises(AgentRuntimeContractError):
                    _artifact_projection(
                        object(),
                        rows=[bad],
                        chat_session_id="chat-1",
                        run_id="run-1",
                        capability_executed=False,
                    )

    @patch("app.api.v1.chat.fetch_all")
    def test_chat_hydration_restores_each_path_once_without_changing_candidates(
        self,
        fetch_all,
    ) -> None:
        for tool_name in ("request_skill_selection", "run_skill"):
            with self.subTest(tool_name=tool_name):
                result = _selection_result(tool_name=tool_name)
                fetch_all.return_value = [{
                    "tool_name": tool_name,
                    "status": "succeeded",
                    "effect_committed": True,
                    "termination_eligible": False,
                    "result_json": result,
                    "business_refs": [],
                    "artifact_refs": [],
                    "capability_state_json": {"capability_executed": False},
                    "child_run_exists": False,
                }]
                progress = {
                    "default-agent-call": {
                        "runId": "run-1",
                        "status": "success",
                        "events": [],
                    }
                }
                _attach_capability_selection_events(object(), progress)
                _attach_capability_selection_events(object(), progress)
                events = progress["default-agent-call"]["events"]
                self.assertEqual(len(events), 1)
                restored = events[0]["payload"]["selection"]["candidates"]
                self.assertEqual(
                    [(item["skill_id"], item["skill_version_id"]) for item in restored],
                    [("skill-a", "version-a"), ("skill-b", "version-b")],
                )
                self.assertEqual(restored, result["selection"]["candidates"])
                self.assertEqual(fetch_all.call_args.args[2], ("run-1",))

    @patch("app.api.v1.chat.fetch_all")
    def test_chat_hydration_rejects_failed_or_non_current_controls(self, fetch_all) -> None:
        bad = _strict_kwargs()
        bad["receipt_status"] = "failed"
        fetch_all.return_value = [{
            "tool_name": bad["tool_name"],
            "status": bad["receipt_status"],
            "effect_committed": bad["effect_committed"],
            "termination_eligible": bad["termination_eligible"],
            "result_json": bad["result"],
            "business_refs": bad["business_refs"],
            "artifact_refs": bad["artifact_refs"],
            "capability_state_json": {"capability_executed": False},
            "child_run_exists": False,
        }]
        progress = {"call": {"runId": "current-run", "status": "success", "events": []}}
        _attach_capability_selection_events(object(), progress)
        self.assertEqual(progress["call"]["events"], [])
        self.assertEqual(fetch_all.call_args.args[2], ("current-run",))


if __name__ == "__main__":
    unittest.main()
