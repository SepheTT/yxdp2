from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from app.api.v1.document_distillation import (
    SourceCoverageUpdate,
    _prepare_source_coverage_updates,
)
from app.services.document_distillation_publish_service import (
    _validate_referenced_tables_confirmed,
)
from app.services import document_distillation_pipeline as pipeline
from app.services import document_distillation_workspace_service as workspace
from app.services.document_source_coverage_service import (
    apply_coverage_updates,
    finalize_coverage_ledger,
)


class DocumentDistillationPhaseCReviewWorkbenchTest(unittest.TestCase):
    def _ledger(self) -> dict:
        return finalize_coverage_ledger(
            {
                "schema_version": "document_source_coverage/v1",
                "parse_run_id": "parse-1",
                "units": [
                    {
                        "coverage_unit_id": "table-coverage",
                        "unit_type": "table",
                        "source_ref": {
                            "source_type": "document_table",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                            "coverage_derivation_policy": "child_units",
                        },
                        "coverage_status": "pending",
                        "reason": "",
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "candidate_item_ids_json": [],
                        "spot_check_decision": None,
                        "value_tier_override": "high",
                    },
                    {
                        "coverage_unit_id": "row-coverage",
                        "unit_type": "table_row",
                        "source_ref": {
                            "source_type": "document_table_row",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                            "row_id": "row-1",
                        },
                        "coverage_status": "pending",
                        "reason": "",
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "candidate_item_ids_json": [],
                        "spot_check_decision": None,
                        "value_tier_override": "high",
                    },
                    {
                        "coverage_unit_id": "cell-coverage",
                        "unit_type": "table_cell",
                        "source_ref": {
                            "source_type": "document_table_cell",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                            "cell_ids": ["cell-1"],
                        },
                        "coverage_status": "extracted",
                        "reason": "",
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "candidate_item_ids_json": ["item-1"],
                        "spot_check_decision": None,
                        "value_tier_override": "high",
                    },
                ],
            }
        )

    def test_update_contract_is_strict_and_requires_an_action(self) -> None:
        with self.assertRaises(ValidationError):
            SourceCoverageUpdate.model_validate({"coverage_unit_id": "unit-1"})
        with self.assertRaises(ValidationError):
            SourceCoverageUpdate.model_validate(
                {
                    "coverage_unit_id": "unit-1",
                    "coverage_status": "pending",
                }
            )
        with self.assertRaises(ValidationError):
            SourceCoverageUpdate.model_validate(
                {
                    "coverage_unit_id": "unit-1",
                    "coverage_status": "no_eligible_knowledge",
                    "candidate_item_ids_json": ["item-1"],
                }
            )

    def test_workspace_and_review_summary_expose_only_exact_phase_c_fields(self) -> None:
        with patch.object(
            workspace,
            "load_manifest",
            return_value={
                "source_file_id": "file-1",
                "parse_strategy": "mineru_table_first",
                "source_title": "Guideline",
                "source_authority": "Authority",
                "source_doc_type": "guideline",
                "document_governance": {"document_id": "doc-1"},
            },
        ), patch.object(
            workspace,
            "redacted_status",
            return_value={"stage": "completed", "status": "completed", "next_action": "review_content"},
        ), patch.object(
            workspace,
            "human_decision_progress",
            return_value={},
        ):
            run = workspace._read_run(Path("/tmp/run-1"))  # noqa: SLF001 - Phase C response contract
        self.assertEqual("file-1", run["source_file_id"])
        self.assertEqual("mineru_table_first", run["parse_strategy"])

        items = [
            {
                "item_id": "item-table",
                "item_type": "recommendation",
                "claim_text": "table-backed",
                "source_refs": [
                    {"source_type": "anything", "table_id": "table-2", "page_no": 2},
                    {"source_type": "anything", "table_id": "table-1", "page_no": 2},
                    {"source_type": "anything", "table_id": "table-2", "page_no": 2},
                ],
                "max_execution_class": "support_only",
                "normalized_payload": {},
            },
            {
                "item_id": "item-text",
                "item_type": "recommendation",
                "claim_text": "text-backed",
                "source_refs": [{"source_type": "document_table_row", "page_no": 3}],
                "max_execution_class": "support_only",
                "normalized_payload": {},
            },
        ]
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            pipeline,
            "load_manifest",
            return_value={"artifact_mode": "legacy"},
        ), patch.object(
            pipeline,
            "load_multi_unit_artifacts",
            return_value={"knowledge_items": items},
        ), patch.object(
            pipeline,
            "human_decision_progress",
            return_value={"decisions": []},
        ), patch.object(
            pipeline,
            "candidate_item_hash",
            return_value="sha256:item",
        ):
            summaries = pipeline.review_items_summary(Path(tmp))
        self.assertTrue(summaries[0]["has_table_source"])
        self.assertEqual(["table-1", "table-2"], summaries[0]["source_table_ids"])
        self.assertFalse(summaries[1]["has_table_source"])
        self.assertEqual([], summaries[1]["source_table_ids"])

    def test_confirmed_table_derives_across_separate_puts(self) -> None:
        ledger = self._ledger()
        first = apply_coverage_updates(
            ledger,
            [{"coverage_unit_id": "table-coverage", "spot_check_decision": "confirmed"}],
            expected_coverage_state_hash=ledger["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T01:00:00+00:00",
        )
        first_table = next(unit for unit in first["units"] if unit["unit_type"] == "table")
        self.assertEqual("pending", first_table["coverage_status"])
        self.assertEqual("confirmed", first_table["spot_check_decision"])

        second = apply_coverage_updates(
            first,
            [
                {
                    "coverage_unit_id": "row-coverage",
                    "coverage_status": "no_eligible_knowledge",
                }
            ],
            expected_coverage_state_hash=first["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T01:01:00+00:00",
        )
        second_table = next(unit for unit in second["units"] if unit["unit_type"] == "table")
        self.assertEqual("extracted", second_table["coverage_status"])
        self.assertEqual(["item-1"], second_table["candidate_item_ids_json"])
        self.assertTrue(second["coverage_complete"])

    def test_structure_mismatch_and_explicit_parent_state_are_preserved(self) -> None:
        ledger = self._ledger()
        mismatch = apply_coverage_updates(
            ledger,
            [
                {
                    "coverage_unit_id": "table-coverage",
                    "coverage_status": "needs_human_review",
                    "reason": "table_structure_mismatch",
                    "spot_check_decision": "structure_mismatch",
                }
            ],
            expected_coverage_state_hash=ledger["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T01:00:00+00:00",
        )
        after_child = apply_coverage_updates(
            mismatch,
            [
                {
                    "coverage_unit_id": "row-coverage",
                    "coverage_status": "no_eligible_knowledge",
                }
            ],
            expected_coverage_state_hash=mismatch["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T01:01:00+00:00",
        )
        table = next(unit for unit in after_child["units"] if unit["unit_type"] == "table")
        self.assertEqual("needs_human_review", table["coverage_status"])
        self.assertEqual("table_structure_mismatch", table["reason"])

    @patch("app.api.v1.document_distillation.fetch_all")
    def test_api_preparation_confirms_only_structured_tables_and_cascades_not_a_table(
        self,
        fetch_all_mock,
    ) -> None:
        ledger = self._ledger()
        fetch_all_mock.return_value = [{"table_id": "table-1", "structure_status": "structured"}]
        confirmed = _prepare_source_coverage_updates(
            object(),
            parse_row={"parse_run_id": "parse-1", "parse_strategy": "mineru_table_first"},
            ledger=ledger,
            updates=[{"coverage_unit_id": "table-coverage", "spot_check_decision": "confirmed"}],
        )
        self.assertEqual("confirmed", confirmed[0]["spot_check_decision"])

        fetch_all_mock.return_value = [{"table_id": "table-1", "structure_status": "needs_human_review"}]
        with self.assertRaisesRegex(ValueError, "coverage_table_confirmation_unproven"):
            _prepare_source_coverage_updates(
                object(),
                parse_row={"parse_run_id": "parse-1", "parse_strategy": "fast"},
                ledger=ledger,
                updates=[{"coverage_unit_id": "table-coverage", "spot_check_decision": "confirmed"}],
            )
        cascaded = _prepare_source_coverage_updates(
            object(),
            parse_row={"parse_run_id": "parse-1", "parse_strategy": "fast"},
            ledger=ledger,
            updates=[
                {
                    "coverage_unit_id": "table-coverage",
                    "coverage_status": "excluded_with_reason",
                    "reason": "not_a_table",
                }
            ],
        )
        self.assertEqual(
            {"table-coverage", "row-coverage", "cell-coverage"},
            {update["coverage_unit_id"] for update in cascaded},
        )
        self.assertTrue(all(update["reason"] == "not_a_table" for update in cascaded))
        parent_update = next(update for update in cascaded if update["coverage_unit_id"] == "table-coverage")
        self.assertIn("spot_check_decision", parent_update)
        self.assertIsNone(parent_update["spot_check_decision"])
        excluded = apply_coverage_updates(
            ledger,
            cascaded,
            expected_coverage_state_hash=ledger["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T01:00:00+00:00",
        )
        self.assertTrue(excluded["coverage_complete"])
        self.assertTrue(all(unit["coverage_status"] == "excluded_with_reason" for unit in excluded["units"]))
        self.assertTrue(all(unit["reason"] == "not_a_table" for unit in excluded["units"]))

        with self.assertRaisesRegex(ValueError, "coverage_not_a_table_strategy_forbidden"):
            _prepare_source_coverage_updates(
                object(),
                parse_row={"parse_run_id": "parse-1", "parse_strategy": "mineru_table_first"},
                ledger=ledger,
                updates=[
                    {
                        "coverage_unit_id": "table-coverage",
                        "coverage_status": "excluded_with_reason",
                        "reason": "not_a_table",
                    }
                ],
            )
        fetch_all_mock.return_value = [{"table_id": "table-1", "structure_status": "structured"}]
        with self.assertRaisesRegex(ValueError, "coverage_not_a_table_structure_forbidden"):
            _prepare_source_coverage_updates(
                object(),
                parse_row={"parse_run_id": "parse-1", "parse_strategy": "fast"},
                ledger=ledger,
                updates=[
                    {
                        "coverage_unit_id": "table-coverage",
                        "coverage_status": "excluded_with_reason",
                        "reason": "not_a_table",
                    }
                ],
            )
        fetch_all_mock.return_value = [{"table_id": "table-1", "structure_status": "parse_failed"}]
        with self.assertRaisesRegex(ValueError, "coverage_not_a_table_structure_forbidden"):
            _prepare_source_coverage_updates(
                object(),
                parse_row={"parse_run_id": "parse-1", "parse_strategy": "fast"},
                ledger=ledger,
                updates=[
                    {
                        "coverage_unit_id": "table-coverage",
                        "coverage_status": "excluded_with_reason",
                        "reason": "not_a_table",
                    }
                ],
            )

    def test_publish_gate_fails_closed_for_unconfirmed_referenced_tables(self) -> None:
        ledger = self._ledger()
        ledger["units"][0]["coverage_status"] = "extracted"
        ledger["units"][0]["candidate_item_ids_json"] = ["item-1"]
        with self.assertRaisesRegex(ValueError, "distilled_publish_table_unconfirmed"):
            _validate_referenced_tables_confirmed(ledger, {"item-1"})
        missing_parent = {"units": [dict(ledger["units"][2])]}
        with self.assertRaisesRegex(ValueError, "distilled_publish_table_unconfirmed"):
            _validate_referenced_tables_confirmed(missing_parent, {"item-1"})
        ledger["units"][0]["spot_check_decision"] = "confirmed"
        _validate_referenced_tables_confirmed(ledger, {"item-1"})

        ledger["units"][0]["spot_check_decision"] = None
        _validate_referenced_tables_confirmed(ledger, {"rejected-item"})

        paragraph_only = {
            "units": [
                {
                    "unit_type": "document_block",
                    "coverage_status": "extracted",
                    "source_ref": {"source_type": "document_block", "block_id": "block-1"},
                }
            ]
        }
        _validate_referenced_tables_confirmed(paragraph_only, {"item-1"})


if __name__ == "__main__":
    unittest.main()
