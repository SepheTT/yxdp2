"""A delivered row of a small table brings the rest of its table, continuation parts included."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_table_result_service as tables
from app.services.document_source_reading_service import ReadingBudget
from app.services.source_qa_contract import TABLE_GROUP_POLICY, LEGACY_VERSION, digest, freeze, validate_frozen
from app.services.source_qa_service import in_table_order

EXACT = SimpleNamespace(doc_id="d", active_parse_run_id="p", active_projection_id="v", retrieval_tier="t")
SCOPE = {"doc_id": "d", "active_parse_run_id": "p", "active_projection_id": "v", "retrieval_tier": "t"}
CONTEXT = {"document_ir_hash": "h", "source_file_sha256": "s"}


def ir_and_projection():
    """Table 2 breaks from the left column into the right one (a continuation without caption)."""
    ir = {"ir_hash": "h", "source_file_sha256": "s", "parse_run_id": "p", "blocks": [],
          "tables": [{"table_id": "t2", "order_index": 2, "page_no": 1, "page_order_index": 29, "region_ordinal": 0,
                      "caption": ["表2 婴儿剂量表"], "column_count": 2, "header_rows_json": [1]},
                     {"table_id": "t3", "order_index": 3, "page_no": 1, "page_order_index": 30, "region_ordinal": 1,
                      "caption": [], "column_count": 2, "header_rows_json": []},
                     {"table_id": "t4", "order_index": 4, "page_no": 2, "page_order_index": 5, "region_ordinal": 0,
                      "caption": ["表3 其他"], "column_count": 2, "header_rows_json": [1]}],
          "table_rows": [], "table_cells": []}
    chunks = []
    for table_id, count in (("t2", 3), ("t3", 2), ("t4", 2)):
        for index in range(1, count + 1):
            chunks.append({"chunk_id": f"{table_id}-r{index}", "parse_run_id": "p", "projection_id": "v",
                           "source_ref": {"unit_kind": "table_row", "table_id": table_id, "row_index": index}})
    return ir, {"projection_id": "v", "chunks": chunks}


def unit(chunk_id):
    return {"chunk_id": chunk_id, "doc_id": "d", "parse_run_id": "p", "projection_id": "v", "source_type": "table_row",
            "text": "x" * 10, "structural_ref": {"table_id": chunk_id.split("-")[0]}, "exact_evidence_scope": SCOPE}


def run(seed, budget, *, max_rows=tables.TABLE_GROUP_MAX_ROWS, previously_read=()):
    ir, projection = ir_and_projection()
    opened_batches = []

    def open_units(conn, *, descriptors, budget, **_):
        budget.begin()
        ids = [d["_host_identity"]["chunk_id"] for d in descriptors]
        opened_batches.append(ids)
        for _ in ids:
            budget.consume(10, per_call_remaining=10)
        return {"complete_units": [unit(i) for i in ids]}

    with patch.object(tables, "_resolve_bound_canonical_scope", return_value=(SimpleNamespace(authorization_scope_hash="a"), EXACT)), \
            patch("app.services.document_ir_repository_service.load_document_ir_view", return_value={"document_ir": ir}), \
            patch("app.core.database.fetch_one", return_value={"source_document_id": "d", "parse_run_id": "p"}), \
            patch("app.services.document_retrieval_projection_repository_service.load_retrieval_projection", return_value=projection), \
            patch.object(tables, "_open_ref_payload", side_effect=lambda **kw: {"chunk_id": kw["row"]["chunk_id"]}), \
            patch.object(tables, "open_bound_units", side_effect=open_units):
        units, state = tables.read_table_group(None, context=CONTEXT, auth=None, seed=seed, budget=budget,
                                               binding_id="b", check_execution=lambda: None,
                                               previously_read=previously_read, max_rows=max_rows)
    return units, state, opened_batches


class TableGroupTests(unittest.TestCase):
    def test_continuation_rows_are_read_without_spending_turn_actions(self):
        budget = ReadingBudget(max_total_bytes=1000, max_actions=3, action_count=3)
        units, state, batches = run(unit("t3-r2"), budget)
        self.assertEqual(state["table_ids"], ["t2", "t3"])
        self.assertEqual(state["ordered_chunk_ids"], ["t2-r1", "t2-r2", "t2-r3", "t3-r1", "t3-r2"])
        self.assertEqual([u["chunk_id"] for u in units], ["t2-r1", "t2-r2", "t2-r3", "t3-r1"])
        self.assertTrue(state["complete"])
        self.assertEqual(budget.action_count, 3)
        self.assertEqual(budget.consumed_bytes, 40)
        self.assertNotIn("t4-r1", sum(batches, []))

    def test_large_table_stays_row_addressed(self):
        budget = ReadingBudget(max_total_bytes=1000, max_actions=3)
        units, state, batches = run(unit("t2-r1"), budget, max_rows=4)
        self.assertEqual((units, batches, state["reason"]), ([], [], "table_group_too_large"))
        self.assertNotIn("ordered_chunk_ids", state)

    def test_bytes_bound_the_group(self):
        budget = ReadingBudget(max_total_bytes=25, max_actions=3)
        units, state, _ = run(unit("t2-r1"), budget)
        self.assertFalse(state["complete"])
        self.assertLessEqual(budget.consumed_bytes, 25)

    def test_seed_from_other_version_fails_closed(self):
        seed = {**unit("t2-r1"), "exact_evidence_scope": {**SCOPE, "active_projection_id": "old"}}
        with self.assertRaises(tables.DocumentSourceReadingError):
            run(seed, ReadingBudget())

    def test_group_becomes_one_block_in_source_order(self):
        delivered = [{"chunk_id": "p1"}, {"chunk_id": "t3-r2"}, {"chunk_id": "p2"}, {"chunk_id": "t2-r2"}]
        opened = [{"chunk_id": c} for c in ("t2-r1", "t2-r3", "t3-r1")]
        state = {"ordered_chunk_ids": ["t2-r1", "t2-r2", "t2-r3", "t3-r1", "t3-r2"]}
        order = [u["chunk_id"] for u in in_table_order(delivered, opened, [state])]
        self.assertEqual(order, ["p1", "t2-r1", "t2-r2", "t2-r3", "t3-r1", "t3-r2", "p2"])

    def test_only_new_frozen_turns_read_table_groups(self):
        frozen = freeze(question="q", actor="u", session_id="s", context={}, history=[], scope={})
        self.assertEqual(frozen["table_group_policy"], TABLE_GROUP_POLICY)
        legacy = {k: v for k, v in frozen.items() if k != "hash"}
        legacy["version"] = LEGACY_VERSION
        legacy["hash"] = digest(legacy)
        with self.assertRaises(ValueError):
            validate_frozen(legacy)


if __name__ == "__main__":
    unittest.main()
