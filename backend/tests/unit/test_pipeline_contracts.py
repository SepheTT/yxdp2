from __future__ import annotations

import unittest

from app.skills_runtime.pipeline_contracts import (
    get_pipeline_block_contract,
    validate_pipeline_for_capability,
)


class TestPipelineContracts(unittest.TestCase):
    def test_populate_chart_assets_is_chart_qc_private(self) -> None:
        contract = get_pipeline_block_contract("populate_chart_assets")
        self.assertIsNotNone(contract)
        self.assertEqual(contract.capabilities, ("chart_qc",))
        self.assertEqual(contract.idempotency, "self")
        self.assertIn("chart_assets_failed", contract.raises_skill_failure)

    def test_extract_chart_sections_is_shared_block(self) -> None:
        contract = get_pipeline_block_contract("extract_chart_sections")
        self.assertIsNotNone(contract)
        self.assertIn("*", contract.capabilities)
        self.assertIn("chart_section", contract.side_effects)

    def test_validate_pipeline_rejects_capability_private_step(self) -> None:
        warnings = validate_pipeline_for_capability(
            [{"step": "parse_pdf"}, {"step": "populate_chart_assets"}],
            capability_type="pharma_analysis",
        )
        self.assertTrue(any("populate_chart_assets" in warning for warning in warnings))


if __name__ == "__main__":
    unittest.main()
