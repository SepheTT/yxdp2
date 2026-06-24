from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.task_tools import (
    TASK_STATUS_COMPLETED,
    TASK_STATUS_IN_PROGRESS,
    RuntimeTaskState,
    build_task_tool_catalog,
)
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _dispatch_ctx(events: list[dict] | None = None) -> SandboxDispatchContext:
    sink = events if events is not None else []
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda event_type, status, label, **kwargs: sink.append({
            "event_type": event_type,
            "status": status,
            "label": label,
            **kwargs,
        }),
        strategy={},
        version_meta={},
    )


class TestRuntimeTaskState(unittest.TestCase):
    def test_create_update_list_get_snapshot(self):
        state = RuntimeTaskState(max_tasks=2)

        task = state.create(subject="读取输入", description="先看材料", metadata={"phase": 1})
        updated = state.update(task_id=task["task_id"], status=TASK_STATUS_IN_PROGRESS)
        completed = state.update(task_id=task["task_id"], status=TASK_STATUS_COMPLETED)

        self.assertEqual(updated["status"], TASK_STATUS_IN_PROGRESS)
        self.assertEqual(completed["status"], TASK_STATUS_COMPLETED)
        self.assertEqual(state.get(task_id=task["task_id"])["metadata"], {"phase": 1})
        self.assertEqual(state.counts()["completed"], 1)
        self.assertEqual(len(state.list()), 1)

    def test_limits_and_invalid_inputs_are_rejected(self):
        state = RuntimeTaskState(max_tasks=1)
        state.create(subject="任务一")

        with self.assertRaisesRegex(ValueError, "task limit"):
            state.create(subject="任务二")
        with self.assertRaisesRegex(ValueError, "invalid task status"):
            state.update(task_id="1", status="blocked")
        with self.assertRaisesRegex(ValueError, "subject exceeds"):
            RuntimeTaskState().create(subject="x" * 121)
        with self.assertRaisesRegex(ValueError, "metadata must be an object"):
            RuntimeTaskState().create(subject="任务", metadata=["bad"])

    def test_tool_builders_emit_compact_create_update_events(self):
        events: list[dict] = []
        dispatch_ctx = _dispatch_ctx(events)
        catalog = build_task_tool_catalog()
        run_ctx = RunToolContext(run_id="r1", user_id="u1", is_admin=False)

        create_result = catalog["task_create"].build_executor(run_ctx, dispatch_ctx)({
            "subject": "读取材料",
            "description": "看输入文件",
        })
        update_result = catalog["task_update"].build_executor(run_ctx, dispatch_ctx)({
            "task_id": "1",
            "status": TASK_STATUS_COMPLETED,
        })
        unsupported_result = catalog["task_update"].build_executor(run_ctx, dispatch_ctx)({
            "task_id": "1",
            "owner": "worker-1",
        })
        list_result = catalog["task_list"].build_executor(run_ctx, dispatch_ctx)({})
        get_result = catalog["task_get"].build_executor(run_ctx, dispatch_ctx)({"task_id": "1"})

        self.assertTrue(create_result.payload["ok"])
        self.assertTrue(update_result.payload["ok"])
        self.assertFalse(unsupported_result.payload["ok"])
        self.assertIn("not supported", unsupported_result.payload["error"])
        self.assertEqual(list_result.payload["tasks"][0]["status"], TASK_STATUS_COMPLETED)
        self.assertEqual(get_result.payload["task"]["task_id"], "1")
        self.assertEqual([event["event_type"] for event in events], ["agent_task_created", "agent_task_updated"])
        self.assertNotIn("tasks", events[0]["payload"])
        self.assertNotIn("tasks", events[1]["payload"])
        self.assertEqual(events[1]["payload"]["counts"]["completed"], 1)


if __name__ == "__main__":
    unittest.main()
