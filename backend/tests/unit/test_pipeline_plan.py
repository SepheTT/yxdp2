from __future__ import annotations

import unittest

from app.skills_runtime.pipeline_plan import compile_pipeline_plan


class TestPipelinePlan(unittest.TestCase):
    def test_compile_splits_shared_and_per_skill_steps(self) -> None:
        plan = compile_pipeline_plan(
            [
                "parse_pdf",
                "extract_chart_sections",
                {"step": "pre_retrieve_kb", "binding": "pharma_kb_v1", "top_k": 30},
                "llm_reason",
                "catalog_evaluate",
            ],
            capability_type="pharma_analysis",
        )

        self.assertTrue(plan.is_valid)
        self.assertEqual([step.step for step in plan.shared_steps], ["parse_pdf", "extract_chart_sections"])
        self.assertEqual(
            [step.step for step in plan.per_skill_steps],
            ["pre_retrieve_kb", "llm_reason", "catalog_evaluate"],
        )
        self.assertEqual(plan.steps[2].config["binding"], "pharma_kb_v1")

    def test_compile_rejects_capability_private_step(self) -> None:
        plan = compile_pipeline_plan(
            ["parse_pdf", "populate_chart_assets"],
            capability_type="pharma_analysis",
        )

        self.assertFalse(plan.is_valid)
        self.assertTrue(any("populate_chart_assets" in error for error in plan.errors))

    def test_compile_rejects_duplicate_sequence_numbers(self) -> None:
        plan = compile_pipeline_plan(
            [
                {"step": "parse_pdf", "sequence_no": 0},
                {"step": "chunk_documents", "sequence_no": 0},
            ],
            capability_type="chart_qc",
        )

        self.assertFalse(plan.is_valid)
        self.assertIn("duplicate pipeline sequence_no: 0", plan.errors)


if __name__ == "__main__":
    unittest.main()
