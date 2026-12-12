"""A delivered row of a small table brings the rest of its table, continuation parts included."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_table_result_service as tables
from app.services.document_source_reading_service import ReadingBudget
from app.services.source_qa_contract import TABLE_GROUP_POLICY, LEGACY_VERSION, digest, freeze, validate_frozen
from app.services.document_retrieval_gateway import _trusted_structural_ref
from app.services.source_qa_service import in_table_order, with_section_context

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


def stored_rows(projection):
    """kb_chunks stand-in: the projection's stored table_row windows, filtered like the SQL."""
    def query(conn, sql, params):
        assert "unit_kind" in sql and params[:3] == ("d", "p", "v")
        return [{"kb_chunk_id": c["chunk_id"]} for c in projection["chunks"]
                if c["source_ref"].get("unit_kind") == "table_row" and c["source_ref"]["table_id"] in params[3]]
    return query


def run(seed, budget, *, max_rows=tables.TABLE_GROUP_MAX_ROWS, previously_read=(), fail_on_batch=None,
        ir_projection=None, loads=None):
    ir, projection = ir_projection or ir_and_projection()
    opened_batches = []
    loads = loads if loads is not None else []

    def open_units(conn, *, descriptors, budget, **_):
        budget.begin()
        ids = [d["_host_identity"]["chunk_id"] for d in descriptors]
        opened_batches.append(ids)
        for _ in ids:
            budget.consume(10, per_call_remaining=10)
        if fail_on_batch == len(opened_batches):
            # The batch was read, then a unit failed its identity check.
            raise tables.DocumentSourceReadingError("open_source_unit_missing")
        return {"complete_units": [unit(i) for i in ids]}

    with patch.object(tables, "_resolve_bound_canonical_scope", return_value=(SimpleNamespace(authorization_scope_hash="a"), EXACT)), \
            patch("app.services.document_ir_repository_service.load_document_ir_view", return_value={"document_ir": ir}), \
            patch("app.core.database.fetch_one", return_value={"source_document_id": "d", "parse_run_id": "p"}), \
            patch("app.core.database.fetch_all", side_effect=stored_rows(projection)), \
            patch("app.services.document_retrieval_projection_repository_service.load_retrieval_projection",
                  side_effect=lambda *a, **k: loads.append(1) or projection), \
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

    def test_forty_one_windows_return_before_the_projection_is_verified(self):
        def boundary(extra_window):
            ir, _ = ir_and_projection()
            chunks = []
            # Continuation t3 joins t2; row 1 of t2 is split into two windows.
            for table_id, count in (("t2", 19), ("t3", 20)):
                for index in range(1, count + 1):
                    chunks.append({"chunk_id": f"{table_id}-r{index}", "parse_run_id": "p", "projection_id": "v",
                                   "source_ref": {"unit_kind": "table_row", "table_id": table_id, "row_index": index}})
            for window in range(2, 3 + extra_window):
                chunks.append({"chunk_id": f"t2-r1-w{window}", "parse_run_id": "p", "projection_id": "v",
                               "source_ref": {"unit_kind": "table_row", "table_id": "t2", "row_index": 1,
                                              "window_index": window}})
            chunks.append({"chunk_id": "t2-note", "parse_run_id": "p", "projection_id": "v",
                           "source_ref": {"unit_kind": "table_footnote", "table_id": "t2"}})
            chunks.append({"chunk_id": "t4-r1", "parse_run_id": "p", "projection_id": "v",
                           "source_ref": {"unit_kind": "table_row", "table_id": "t4", "row_index": 1}})
            return ir, {"projection_id": "v", "chunks": chunks}
        loads = []
        budget = ReadingBudget(max_total_bytes=100000, max_actions=3)
        units, state, batches = run(unit("t3-r2"), budget, ir_projection=boundary(0), loads=loads)
        self.assertEqual((state["expected_rows"], len(loads), state["complete"]), (40, 1, True))
        self.assertEqual(len(state["ordered_chunk_ids"]), 40)
        loads = []
        budget = ReadingBudget(max_total_bytes=100000, max_actions=3)
        units, state, batches = run(unit("t3-r2"), budget, ir_projection=boundary(1), loads=loads)
        self.assertEqual(loads, [])
        self.assertEqual((units, batches), ([], []))
        self.assertEqual((state["expected_rows"], state["delivered_rows"], state["reason"], state["complete"]),
                         (41, 0, "table_group_too_large", False))
        self.assertEqual(state["table_ids"], ["t2", "t3"])
        self.assertNotIn("ordered_chunk_ids", state)
        self.assertEqual((budget.consumed_bytes, budget.action_count), (0, 0))
        with self.assertRaises(tables.DocumentSourceReadingError):
            run(unit("t4-r1") | {"structural_ref": {"table_id": "t2"}}, ReadingBudget(), ir_projection=boundary(1))

    def test_bytes_bound_the_group(self):
        budget = ReadingBudget(max_total_bytes=25, max_actions=3)
        units, state, _ = run(unit("t2-r1"), budget)
        self.assertFalse(state["complete"])
        self.assertLessEqual(budget.consumed_bytes, 25)

    def test_bytes_read_before_a_failure_stay_charged(self):
        budget = ReadingBudget(max_total_bytes=1000, max_actions=3)
        with self.assertRaises(tables.DocumentSourceReadingError):
            run(unit("t2-r1"), budget, fail_on_batch=1)
        self.assertEqual(budget.consumed_bytes, 40)
        self.assertEqual(budget.action_count, 0)

    def test_model_view_keeps_a_table_block_together(self):
        visible = [{"citation": c} for c in ("S1", "S2", "S3", "S4")]
        authorities = [{"doc_id": "d", "source_type": "table_row", "semantic_parent_id": "p"},
                       {"doc_id": "d", "source_type": "paragraph", "semantic_parent_id": "p", "child_order_in_parent": 1},
                       {"doc_id": "d", "source_type": "table_row", "semantic_parent_id": "p"},
                       {"doc_id": "d", "source_type": "paragraph", "semantic_parent_id": "q"}]
        self.assertEqual([u["citation"] for u in with_section_context(
            [dict(v) for v in visible], authorities, table_rows_in_order=True)], ["S1", "S2", "S3", "S4"])

    def test_only_continuation_v2_references_carry_their_kind(self):
        def hit(kind):
            return {"page_no": 1, "paragraph_id": "table:t:row:r:1",
                    "source_ref": {"unit_kind": "table_row", "table_id": "t", "row_id": "r", "cell_ids": ["c"],
                                   "page_no": 1, "paired_structure_kind": "html",
                                   "paired_structure_hash": "sha256:" + "0" * 64, "serialized_evidence_kind": kind}}
        self.assertNotIn("serialized_evidence_kind", _trusted_structural_ref(hit("table_row/continuation-v1")))
        self.assertNotIn("serialized_evidence_kind", _trusted_structural_ref(hit("table_row/v1")))
        self.assertEqual(_trusted_structural_ref(hit("table_row/continuation-v2"))["serialized_evidence_kind"],
                         "table_row/continuation-v2")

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
