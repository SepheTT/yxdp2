from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _decision(use_v2=True, plan=None):
    from app.skills_runtime.dispatch import V2RouteDecision
    from app.skills_runtime.pipeline_plan import CompiledPipelinePlan, compile_pipeline_plan

    plan_obj = plan or compile_pipeline_plan(
        ["parse_pdf", "chunk_documents", "llm_reason", "persist_finding"],
        capability_type="pharma_analysis",
    )
    return V2RouteDecision(
        use_v2=use_v2,
        execution_path="v2_declarative" if use_v2 else "v1",
        plan=plan_obj,
        reason="v2_eligible" if use_v2 else "flag_off",
    )


class V2RunnerErrorIsolationTests(unittest.TestCase):
    """V2 runner failures must be isolated to the current case_skill_run."""

    def test_invalid_decision_raises(self) -> None:
        from app.skills_runtime.dispatch import V2RouteDecision
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        decision = V2RouteDecision(use_v2=False, execution_path="v1", plan=None, reason="flag_off")
        with self.assertRaises(V2RunnerError):
            execute_v2_declarative(object(), {"run_id": "r"}, decision=decision)

    def test_missing_case_skill_run_id_raises(self) -> None:
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        decision = _decision()
        state = {"run_id": "r-1"}
        with self.assertRaises(V2RunnerError):
            execute_v2_declarative(object(), state, decision=decision)

    def test_pipeline_step_failure_wraps_in_v2_runner_error(self) -> None:
        """A handler exception must surface as V2RunnerError, not bubble raw."""
        from app.skills_runtime import v2_driver
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        def boom(*args, **kwargs):
            raise RuntimeError("step boom")

        # Replace registry build with one whose first step raises.
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda *a, **k: boom())
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            decision = _decision()
            state = {
                "run_id": "r-1",
                "current_case_skill_run": {
                    "case_skill_run_id": "csr-1",
                    "skill_id": "sk-1",
                    "capability_type": "pharma_analysis",
                },
                "current_case_skill_run_id": "csr-1",
                "current_skill_id": "sk-1",
                "current_capability_type": "pharma_analysis",
            }
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(object(), state, decision=decision)


class V2SuccessPathTests(unittest.TestCase):
    def test_success_state_marked_with_execution_path(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: s)
        registry.register("chunk_documents", lambda s, *a, **k: s)

        # Stub llm_reason and persist_finding to add findings without writing DB.
        def llm(state, *a, **k):
            return {**state, "findings": [{"finding_type": "issue", "evidence": [{}]}]}

        registry.register("llm_reason", llm)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            decision = _decision()
            state = {
                "run_id": "r-1",
                "current_case_skill_run": {
                    "case_skill_run_id": "csr-1",
                    "skill_id": "sk-1",
                    "capability_type": "pharma_analysis",
                },
                "current_case_skill_run_id": "csr-1",
                "current_skill_id": "sk-1",
                "current_capability_type": "pharma_analysis",
            }
            result = execute_v2_declarative(object(), state, decision=decision)

        self.assertEqual(result["execution_path"], "v2_declarative")
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["findings"]), 1)


if __name__ == "__main__":
    unittest.main()
