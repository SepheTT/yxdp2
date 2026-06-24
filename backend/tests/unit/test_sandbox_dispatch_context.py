from __future__ import annotations

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.sandbox_dispatch_context import (
    SandboxDispatchContext,
    ToolRuntimeCounters,
)


class TestSandboxDispatchContext(unittest.TestCase):
    def test_holds_mutable_state_and_yibao_flag(self):
        emitted = []
        dctx = SandboxDispatchContext(
            session=object(),
            warnings=[],
            trace_steps=[],
            emit=lambda *a, **k: emitted.append((a, k)),
            strategy={"constrained_html_mode": False},
            version_meta={},
            prewarmed_scan_bundle=None,
            yibao_runtime_active=True,
        )

        dctx.warnings.append("w1")
        dctx.coverage_events.append({"event": "tool_call", "tool": "execute_command"})
        dctx.counters.bump("html_output_write_count")
        dctx.task_state.create(subject="读取材料")
        dctx.emit("event", "running", "label")

        self.assertTrue(dctx.yibao_runtime_active)
        self.assertEqual(dctx.warnings, ["w1"])
        self.assertEqual(dctx.coverage_events[0]["tool"], "execute_command")
        self.assertEqual(dctx.counters.get("html_output_write_count"), 1)
        self.assertEqual(dctx.task_state.snapshot()[0]["subject"], "读取材料")
        self.assertEqual(len(emitted), 1)

    def test_counters_are_single_shared_object(self):
        counters = ToolRuntimeCounters()
        dctx = SandboxDispatchContext(
            session=object(),
            warnings=[],
            trace_steps=[],
            emit=lambda *a, **k: None,
            strategy={},
            version_meta={},
            counters=counters,
        )

        dctx.counters.set("tool_calls_executed", 3)

        self.assertIs(dctx.counters, counters)
        self.assertEqual(counters.tool_calls_executed, 3)

    def test_task_state_isolated_per_dispatch_context(self):
        first = SandboxDispatchContext(
            session=object(),
            warnings=[],
            trace_steps=[],
            emit=lambda *a, **k: None,
            strategy={},
            version_meta={},
        )
        second = SandboxDispatchContext(
            session=object(),
            warnings=[],
            trace_steps=[],
            emit=lambda *a, **k: None,
            strategy={},
            version_meta={},
        )

        first.task_state.create(subject="first run task")

        self.assertIsNot(first.task_state, second.task_state)
        self.assertEqual(first.task_state.counts()["total"], 1)
        self.assertEqual(second.task_state.counts()["total"], 0)
        self.assertEqual(second.task_state.snapshot(), [])


if __name__ == "__main__":
    unittest.main()
