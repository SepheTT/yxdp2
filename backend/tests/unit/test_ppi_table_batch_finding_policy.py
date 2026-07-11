from __future__ import annotations

import unittest

from app.skills_runtime.prescription_review_engine.engine import _finding_type_for_rule_group


class PpiTableBatchFindingPolicyTests(unittest.TestCase):
    def test_only_dose_boundary_is_hard_issue_for_table_batch_pilot(self) -> None:
        product_id = "clinical_table_batch_review"

        self.assertEqual(
            _finding_type_for_rule_group("dose_out_of_range", product_id=product_id),
            "issue",
        )
        for group in (
            "indication_missing",
            "drug_selection_review",
            "duplicate_medication",
            "ddi_pair_hit",
        ):
            with self.subTest(group=group):
                self.assertEqual(
                    _finding_type_for_rule_group(group, product_id=product_id),
                    "needs_plan",
                )

    def test_other_prescription_products_keep_existing_issue_semantics(self) -> None:
        self.assertEqual(
            _finding_type_for_rule_group(
                "ddi_pair_hit",
                product_id="ppi_single_review",
            ),
            "issue",
        )


if __name__ == "__main__":
    unittest.main()
