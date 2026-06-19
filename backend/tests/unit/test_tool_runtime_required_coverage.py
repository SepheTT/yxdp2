from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.required_coverage import (
    evaluate_required_coverage,
    load_required_checks_from_bundle,
)
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _checks() -> dict:
    return {
        "schema_version": "required_checks_v1",
        "mode": "observe",
        "checks": [
            {
                "check_id": "ppi.normalize",
                "title": "Normalize",
                "when": {"always": True},
                "expect": {
                    "event": "tool_call",
                    "tool": "execute_command",
                    "command_contains": ["ppi_review_tools.py", "normalize-prescription"],
                },
                "on_missing": "warning",
            },
            {
                "check_id": "ppi.ddi_if_multi_drug",
                "title": "DDI",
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


def _event(command: str) -> dict:
    return {
        "event": "tool_call",
        "tool": "execute_command",
        "args": {"command": command},
    }


class TestToolRuntimeRequiredCoverage(unittest.TestCase):
    def test_passes_when_required_events_are_present(self):
        summary = evaluate_required_coverage(
            _checks(),
            coverage_events=[
                _event("python /skill/scripts/ppi_review_tools.py normalize-prescription --input /input/rx.json"),
                _event("python /skill/scripts/ppi_review_tools.py query-ddi --records /work/records.json"),
            ],
            fixture_conditions={"multiple_drugs": True},
        )

        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["passed_count"], 2)
        self.assertEqual(summary["missing_count"], 0)

    def test_missing_is_observe_only_summary_not_status_mutation(self):
        output = {"findings": [{"status": "reasonable", "evidence": []}]}
        before = json.dumps(output, sort_keys=True)

        summary = evaluate_required_coverage(
            _checks(),
            coverage_events=[
                _event("python /skill/scripts/ppi_review_tools.py normalize-prescription"),
            ],
            fixture_conditions={"multiple_drugs": True},
        )

        self.assertEqual(summary["status"], "missing_present")
        self.assertEqual(summary["missing"][0]["check_id"], "ppi.ddi_if_multi_drug")
        self.assertEqual(summary["missing"][0]["on_missing"], "warning")
        self.assertEqual(json.dumps(output, sort_keys=True), before)
        self.assertEqual(output["findings"][0]["status"], "reasonable")

    def test_fixture_conditions_are_opaque_and_not_recomputed_from_input(self):
        summary = evaluate_required_coverage(
            _checks(),
            coverage_events=[
                _event("python /skill/scripts/ppi_review_tools.py normalize-prescription"),
            ],
            fixture_conditions={
                "multiple_drugs": False,
                "input_that_platform_must_not_parse": {
                    "drugs": ["奥美拉唑", "氯吡格雷"],
                },
            },
        )

        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["checked_count"], 1)
        self.assertEqual(summary["skipped"][0]["check_id"], "ppi.ddi_if_multi_drug")

    def test_matches_untruncated_dispatch_event_not_200_char_preview(self):
        prefix = "python /skill/scripts/ppi_review_tools.py normalize-prescription "
        long_filler = "x" * 260
        tail = " --sentinel-after-preview"
        checks = {
            "schema_version": "required_checks_v1",
            "mode": "observe",
            "checks": [
                {
                    "check_id": "long.tail",
                    "when": {"always": True},
                    "expect": {
                        "event": "tool_call",
                        "tool": "execute_command",
                        "command_contains": ["--sentinel-after-preview"],
                    },
                    "on_missing": "warning",
                }
            ],
        }

        summary = evaluate_required_coverage(
            checks,
            coverage_events=[_event(prefix + long_filler + tail)],
            fixture_conditions={},
        )

        self.assertEqual(summary["status"], "passed")

    def test_rejects_output_semantic_when_clause(self):
        checks = {
            "schema_version": "required_checks_v1",
            "mode": "observe",
            "checks": [
                {
                    "check_id": "bad",
                    "when": {"finding.status": "needs_review"},
                    "expect": {"event": "tool_call", "tool": "execute_command"},
                }
            ],
        }

        with self.assertRaisesRegex(ValueError, "when"):
            evaluate_required_coverage(checks, coverage_events=[], fixture_conditions={})

    def test_loads_required_checks_from_bundle_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            refs = root / "references"
            refs.mkdir()
            (refs / "required_checks.json").write_text(
                json.dumps({"required_checks": _checks()}, ensure_ascii=False),
                encoding="utf-8",
            )

            loaded = load_required_checks_from_bundle(str(root))

        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["schema_version"], "required_checks_v1")
        self.assertEqual(len(loaded["checks"]), 2)

    def test_runtime_helpers_record_untruncated_event_and_finalize_observe_summary(self):
        from app.services.deep_agent_tool_runtime_service import (
            _finalize_required_coverage,
            _record_required_coverage_event,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            refs = root / "references"
            refs.mkdir()
            (refs / "required_checks.json").write_text(
                json.dumps({"required_checks": _checks()}, ensure_ascii=False),
                encoding="utf-8",
            )
            ctx = SandboxDispatchContext(
                session=object(),
                warnings=[],
                trace_steps=[],
                emit=lambda *a, **k: None,
                strategy={},
                version_meta={"required_check_conditions": {"multiple_drugs": True}},
            )
            long_tail = "x" * 260
            sentinel = "--after-preview-boundary"
            _record_required_coverage_event(
                ctx,
                step=1,
                tool_name="execute_command",
                tool_args={
                    "command": (
                        "python /skill/scripts/ppi_review_tools.py normalize-prescription "
                        + long_tail
                        + sentinel
                    )
                },
            )

            self.assertIn(sentinel, ctx.coverage_events[0]["args"]["command"])
            self.assertGreater(len(ctx.coverage_events[0]["args"]["command"]), 200)

            summary = _finalize_required_coverage(dispatch_ctx=ctx, bundle_root_path=str(root))

        self.assertEqual(summary["checked_count"], 2)
        self.assertEqual(summary["missing_count"], 1)
        self.assertEqual(summary["missing"][0]["check_id"], "ppi.ddi_if_multi_drug")


if __name__ == "__main__":
    unittest.main()
