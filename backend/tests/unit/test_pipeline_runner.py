from __future__ import annotations

import unittest

from app.graph.cancellation import ReviewRunCancelled
from app.skills_runtime.pipeline_plan import compile_pipeline_plan
from app.skills_runtime.pipeline_runner import (
    InvalidPipelinePlan,
    MissingPipelineStepHandler,
    PipelineExecutionContext,
    PipelineStepRegistry,
    build_legacy_graph_step_registry,
    run_compiled_pipeline,
)


class TestPipelineRunner(unittest.TestCase):
    def test_runs_registered_steps_in_sequence(self) -> None:
        registry = PipelineStepRegistry()

        def _record(state, step, _context):
            state.setdefault("visited", []).append(step.step)
            return state

        for step_name in ("parse_pdf", "extract_chart_sections", "llm_reason"):
            registry.register(step_name, _record)

        plan = compile_pipeline_plan(
            ["parse_pdf", "extract_chart_sections", "llm_reason"],
            capability_type="pharma_analysis",
        )

        out = run_compiled_pipeline(
            plan,
            {},
            context=PipelineExecutionContext(
                review_run_id="rr-1",
                case_skill_run_id="csr-1",
                skill_id="skill-1",
                capability_type="pharma_analysis",
            ),
            registry=registry,
        )

        self.assertEqual(out["visited"], ["parse_pdf", "extract_chart_sections", "llm_reason"])
        self.assertEqual(out["current_capability_type"], "pharma_analysis")
        self.assertEqual(out["current_case_skill_run"]["case_skill_run_id"], "csr-1")

    def test_progress_callback_receives_step_lifecycle_and_skips(self) -> None:
        registry = PipelineStepRegistry()
        events = []

        def _record(state, step, _context):
            state.setdefault("visited", []).append(step.step)
            return state

        registry.register("parse_pdf", _record)
        registry.register("llm_reason", _record)
        plan = compile_pipeline_plan(["parse_pdf", "llm_reason"], capability_type="pharma_analysis")

        out = run_compiled_pipeline(
            plan,
            {},
            context=PipelineExecutionContext(
                review_run_id="rr-1",
                case_skill_run_id="csr-1",
                skill_id="skill-1",
                capability_type="pharma_analysis",
                progress_callback=events.append,
            ),
            registry=registry,
            skip_step=lambda step, _state: step.step == "llm_reason",
        )

        self.assertEqual(out["visited"], ["parse_pdf"])
        self.assertEqual(out["pipeline_skipped_steps"], ["llm_reason"])
        self.assertEqual(
            [(event.node, event.status) for event in events],
            [("parse_pdf", "start"), ("parse_pdf", "done"), ("llm_reason", "skip")],
        )
        self.assertEqual(events[0].label, "解析 PDF 文档")
        self.assertEqual(events[0].total_steps, 2)

    def test_cancel_check_stops_before_next_step(self) -> None:
        registry = PipelineStepRegistry()
        visited = []

        def _record(state, step, _context):
            visited.append(step.step)
            return state

        registry.register("parse_pdf", _record)
        registry.register("llm_reason", _record)
        plan = compile_pipeline_plan(["parse_pdf", "llm_reason"], capability_type="pharma_analysis")
        checks = {"count": 0}

        def _cancel_after_first_check() -> None:
            checks["count"] += 1
            if checks["count"] >= 2:
                raise ReviewRunCancelled("rr-1")

        with self.assertRaises(ReviewRunCancelled):
            run_compiled_pipeline(
                plan,
                {},
                context=PipelineExecutionContext(
                    review_run_id="rr-1",
                    case_skill_run_id="csr-1",
                    capability_type="pharma_analysis",
                    cancel_check=_cancel_after_first_check,
                ),
                registry=registry,
            )

        self.assertEqual(visited, ["parse_pdf"])

    def test_handler_cancel_emits_cancelled_progress_not_error(self) -> None:
        registry = PipelineStepRegistry()
        events = []

        def _cancel(_state, _step, _context):
            raise ReviewRunCancelled("rr-1")

        registry.register("parse_pdf", _cancel)
        plan = compile_pipeline_plan(["parse_pdf"], capability_type="pharma_analysis")

        with self.assertRaises(ReviewRunCancelled):
            run_compiled_pipeline(
                plan,
                {},
                context=PipelineExecutionContext(
                    review_run_id="rr-1",
                    case_skill_run_id="csr-1",
                    capability_type="pharma_analysis",
                    progress_callback=events.append,
                ),
                registry=registry,
            )

        self.assertEqual(
            [(event.node, event.status) for event in events],
            [("parse_pdf", "start"), ("parse_pdf", "cancelled")],
        )

    def test_can_run_only_shared_scope(self) -> None:
        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda state, step, context: {**state, "ran": [step.step]})
        registry.register("llm_reason", lambda state, step, context: {**state, "ran": [*state.get("ran", []), step.step]})
        plan = compile_pipeline_plan(["parse_pdf", "llm_reason"], capability_type="pharma_analysis")

        out = run_compiled_pipeline(
            plan,
            {},
            context=PipelineExecutionContext(capability_type="pharma_analysis"),
            registry=registry,
            scopes={"shared"},
        )

        self.assertEqual(out["ran"], ["parse_pdf"])

    def test_missing_handler_is_explicit(self) -> None:
        plan = compile_pipeline_plan(["parse_pdf"], capability_type="pharma_analysis")

        with self.assertRaises(MissingPipelineStepHandler):
            run_compiled_pipeline(
                plan,
                {},
                context=PipelineExecutionContext(capability_type="pharma_analysis"),
                registry=PipelineStepRegistry(),
            )

    def test_invalid_plan_is_rejected_before_execution(self) -> None:
        plan = compile_pipeline_plan(["populate_chart_assets"], capability_type="pharma_analysis")

        with self.assertRaises(InvalidPipelinePlan):
            run_compiled_pipeline(
                plan,
                {},
                context=PipelineExecutionContext(capability_type="pharma_analysis"),
                registry=PipelineStepRegistry(),
            )

    def test_legacy_graph_registry_exposes_safe_default_steps(self) -> None:
        registry = build_legacy_graph_step_registry(conn=object())

        self.assertIn("parse_pdf", registry.steps())
        self.assertIn("persist_artifact", registry.steps())
        self.assertNotIn("persist_finding", registry.steps())

    def test_legacy_graph_registry_accepts_injected_finding_persistence(self) -> None:
        registry = build_legacy_graph_step_registry(conn=object(), persist_findings=lambda state: None)

        self.assertIn("persist_finding", registry.steps())


if __name__ == "__main__":
    unittest.main()
