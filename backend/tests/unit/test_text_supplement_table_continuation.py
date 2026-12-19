"""Replay the three production repairs through the real offline IR/projection builders.

The export is the supplied immutable middle-machine evidence, not a hand-built
approximation. No OCR, embedding, Qdrant, model or application service is called.
"""
from __future__ import annotations

import copy
import gzip
import json
import unittest
from collections import Counter
from pathlib import Path

from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
from app.services.document_retrieval_projection_service import (
    FIGURE_TEXT_POLICY,
    build_document_retrieval_projection_v3,
    figure_caption,
    rebuild_v3_evidence_text,
    resolve_table_continuations,
    validate_document_retrieval_projection_v3,
)
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.text_supplement_contract import (
    BBOX_SPACE,
    CONFIRMATION_SCHEMA,
    apply_operations,
    units_for_page,
)
from backend.tests.unit.test_document_table_continuation_projection import fixture, table, v3


EXPORT = (Path(__file__).resolve().parents[1] /
          "fixtures/text_supplement/table-continuation-real/middle-export-3docs.json.gz")


def operations(sample):
    return [op for repair in sample["repairs"]
            for op in json.loads(repair["repair_payload_json"])["operations"]]


def rebuild(doc_id, sample, ir, *, cleanup_policy="current"):
    """Same derived-field -> fresh v16 annotation -> v3 projection as ingest."""
    ir = rebuild_document_ir_derived_fields(copy.deepcopy(ir))
    annotation = build_document_structure_annotation(
        ir, source_document_id=doc_id, parse_run_id=ir["parse_run_id"],
        annotation_id="offline-supptable-annotation")
    metadata = sample["before"]["chunks"][0]
    projection = build_document_retrieval_projection_v3(
        ir, annotation, source_document_id=doc_id, parse_run_id=ir["parse_run_id"],
        projection_id="offline-supptable-projection",
        embedding_identity={"model": "offline", "revision": "fixture", "dimension": 8},
        doc_title=metadata["doc_title"], doc_version=metadata["doc_version"],
        file_id=metadata["file_id"], figure_text_policy=FIGURE_TEXT_POLICY,
        table_page_safety=sample["before"]["bundle"]["table_page_safety"],
        cleanup_policy=cleanup_policy,
    )
    validate_document_retrieval_projection_v3(
        projection, document_ir=ir, structure_annotation=annotation)
    return ir, annotation, projection


def chunk_key(chunk):
    # A row can own several windows. A source_unit_id-only map loses windows.
    return chunk["source_unit_id"], chunk["window_index"]


def ref(chunk):
    return chunk.get("source_ref") or chunk["source_ref_json"]


def unit_id(chunk):
    source = ref(chunk)
    return source.get("block_id") or source.get("table_id") or source.get("figure_id")


def changed_boundary_units(before_ir, after_ir, ops):
    """Only changed/inserted units, insertion gaps and their immediate neighbours."""
    old = {b["block_id"]: b for b in before_ir["blocks"]}
    changed = {b["block_id"] for b in after_ir["blocks"]
               if b["block_id"] not in old or b["text"] != old[b["block_id"]]["text"]}
    changed.update(bid for bid in old if bid not in {b["block_id"] for b in after_ir["blocks"]})
    for op in ops:
        changed.update(r["unit_id"] for r in op.get("ranges") or [])
        anchor = op.get("anchor") or {}
        changed.update(anchor[k] for k in ("anchor_unit_id", "next_unit_id", "prev_unit_id")
                       if anchor.get(k))
    boundary = set(changed)
    for ir in (before_ir, after_ir):
        for page_no in {op["page_no"] for op in ops}:
            units = units_for_page(ir, page_no)
            for index, unit in enumerate(units):
                if unit["unit_id"] in changed:
                    boundary.update(u["unit_id"] for u in units[max(0, index - 1):index + 2])
    return boundary


class RealSupplementTableContinuationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = json.loads(gzip.decompress(EXPORT.read_bytes()))
        cls.replays = {}
        for doc_id, sample in cls.samples.items():
            base = sample["before"]["bundle"]["document_ir"]
            supplemented = apply_operations(base, operations(sample))
            # Repaired parse identity changes in production; no stale annotation reuse.
            supplemented["parse_run_id"] = "offline-supplemented-parse"
            cls.replays[doc_id] = (
                rebuild(doc_id, sample, base), rebuild(doc_id, sample, supplemented))

    def test_main_ordinary_rebuild_preserves_all_exported_table_windows(self):
        # The frozen export predates formula search derivation. Its evidence
        # and all windows stay exact, and only these three search texts change.
        formula_changes = {
            ("dsu_e2a467a3e833ea2e13163144f6f86efd", 1): ((r"V_{2}", "V₂"),),
            ("dsu_65c16d9a9e083f07b510e9b4247c994b", 1): ((r"\geqslant", "≥"), (r"\%", "%")),
            ("dsu_7454dc5f8136867b41c8eccd05bcd534", 1): (
                (r"\mathrm{mg}", "mg"), (r"\mathrm{VKA}", "VKA"),
                (r"\mathrm{mg / kg}", "mg / kg"), (r"\mathrm{IND}", "IND"),
            ),
        }
        observed_changes = set()
        for doc_id, sample in self.samples.items():
            with self.subTest(document=doc_id):
                ordinary = self.replays[doc_id][0][2]
                expected = {chunk_key(c): (c["evidence_text"], c["search_text"])
                            for c in sample["before"]["chunks"] if ref(c).get("table_id")}
                legacy = rebuild(doc_id, sample, sample["before"]["bundle"]["document_ir"],
                                 cleanup_policy="legacy")[2]
                self.assertEqual({chunk_key(c): (c["evidence_text"], c["search_text"])
                                  for c in legacy["chunks"] if ref(c).get("table_id")}, expected)
                for key in expected.keys() & formula_changes.keys():
                    evidence, search = expected[key]
                    original_search = search
                    for raw, derived in formula_changes[key]:
                        search = search.replace(raw, derived)
                    self.assertNotEqual(search, original_search)
                    expected[key] = (evidence, search)
                    observed_changes.add(key)
                actual = {chunk_key(c): (c["evidence_text"], c["search_text"])
                          for c in ordinary["chunks"] if ref(c).get("table_id")}
                self.assertEqual(actual, expected)
        self.assertEqual(observed_changes, formula_changes.keys())

    def test_repair_preserves_exported_continuation_evidence_and_search_bytes(self):
        for doc_id, sample in self.samples.items():
            with self.subTest(document=doc_id):
                repaired_ir, _, repaired = self.replays[doc_id][1]
                expected = {chunk_key(c): c for c in sample["before"]["chunks"]
                            if ref(c).get("serialized_evidence_kind") == "table_row/continuation-v2"}
                self.assertEqual(len(expected), {"36e3afa1": 7, "62de9eed": 20, "86dbc083": 1}[doc_id[:8]])
                actual = {chunk_key(c): c for c in repaired["chunks"]
                          if ref(c).get("serialized_evidence_kind") == "table_row/continuation-v2"}
                self.assertEqual(actual.keys(), expected.keys())
                for key, old in expected.items():
                    self.assertEqual(actual[key]["evidence_text"], old["evidence_text"])
                    self.assertEqual(actual[key]["search_text"], old["search_text"])
                    self.assertEqual(rebuild_v3_evidence_text(repaired_ir, actual[key]), old["evidence_text"])

    def test_no_chunk_evidence_changes_outside_repair_and_neighbour_boundaries(self):
        for doc_id, sample in self.samples.items():
            with self.subTest(document=doc_id):
                (before_ir, _, before), (after_ir, _, after) = self.replays[doc_id]
                boundary = changed_boundary_units(before_ir, after_ir, operations(sample))
                def unchanged(projection):
                    return Counter((chunk_key(c), c["evidence_text"]) for c in projection["chunks"]
                                   if unit_id(c) not in boundary)
                # Compare before/after with exactly the same current builder. The
                # historical export predates main's whitespace-preserving serializer.
                self.assertEqual(unchanged(after), unchanged(before))
                # Table rows are not exempted even if next to an edited body block.
                self.assertEqual(
                    Counter((chunk_key(c), c["evidence_text"], c["search_text"])
                            for c in after["chunks"] if ref(c).get("table_id")),
                    Counter((chunk_key(c), c["evidence_text"], c["search_text"])
                            for c in before["chunks"] if ref(c).get("table_id")))

    def test_every_confirmed_addition_or_correction_is_still_retrievable(self):
        for doc_id, sample in self.samples.items():
            ir, _, projection = self.replays[doc_id][1]
            for op in operations(sample):
                with self.subTest(document=doc_id, operation=op["operation_id"]):
                    affected = [b for b in ir["blocks"] if any(
                        s.get("operation_id") == op["operation_id"]
                        for s in b.get("text_supplement_segments") or [])]
                    self.assertTrue(affected)
                    visible = "".join(c["evidence_text"] for b in affected for c in projection["chunks"]
                                      if ref(c).get("block_id") == b["block_id"])
                    self.assertIn(op["text"], visible)

    def test_table_and_figure_ordinals_ids_and_source_assets_are_preserved(self):
        for doc_id, sample in self.samples.items():
            base = sample["before"]["bundle"]["document_ir"]
            frozen = copy.deepcopy(base)
            applied = apply_operations(base, operations(sample))
            for kind in ("tables", "figures"):
                with self.subTest(document=doc_id, kind=kind):
                    # Page positions legitimately shift around inserted text. All
                    # other original visual facts, including order_index, stay exact.
                    def facts(items):
                        return [{k: v for k, v in item.items()
                                 if k not in {"page_order_index", "page_order_index_by_page"}}
                                for item in items]
                    self.assertEqual(facts(applied[kind]), facts(base[kind]))
            self.assertEqual(applied["table_cells"], base["table_cells"])
            self.assertEqual(base, frozen)

    def test_fresh_annotation_binds_new_ir_and_retains_all_table_bindings(self):
        for doc_id, sample in self.samples.items():
            before_ir, before_ann, _ = self.replays[doc_id][0]
            after_ir, after_ann, _ = self.replays[doc_id][1]
            with self.subTest(document=doc_id):
                self.assertNotEqual(before_ir["ir_hash"], after_ir["ir_hash"])
                self.assertEqual(after_ann["document_ir_hash"], after_ir["ir_hash"])
                self.assertEqual(after_ann["parse_run_id"], after_ir["parse_run_id"])
                self.assertEqual(after_ann["ruleset_version"], "document_structure_rules/v16")
                self.assertEqual(
                    {u["unit_id"] for u in before_ann["unit_annotations"] if u["unit_kind"] == "table"},
                    {u["unit_id"] for u in after_ann["unit_annotations"] if u["unit_kind"] == "table"})

    def test_real_figure_captions_and_source_block_positions_survive_reordering(self):
        for doc_id, sample in self.samples.items():
            base = sample["before"]["bundle"]["document_ir"]
            applied = apply_operations(base, operations(sample))
            blocks = {b["block_id"]: b for b in applied["blocks"]}
            for old, new in zip(base["figures"], applied["figures"]):
                with self.subTest(document=doc_id, figure=old["figure_id"]):
                    self.assertEqual(figure_caption(applied, new), figure_caption(base, old))
                    source = blocks[new["source_block_id"]]
                    self.assertEqual(source["page_order_index"], new["page_order_index"])
                    units = {u["unit_id"] for u in units_for_page(applied, new["page_no"])}
                    self.assertIn(new["figure_id"], units)
                    self.assertNotIn(source["block_id"], units)


class SupplementOrderingContractTests(unittest.TestCase):
    def insert_after_first_table(self, ir, preceding=0):
        units = units_for_page(ir, 3)
        first, second = units[preceding:preceding + 2]
        return {
            "base": {}, "page_no": 3, "operation_kind": "insert_missing_lines", "text": "原图正文",
            "anchor": {"relation": "after", "anchor_unit_id": first["unit_id"],
                       "anchor_hash": first["block_hash"], "next_unit_id": second["unit_id"],
                       "next_unit_hash": second["block_hash"], "sequence": 0},
            "ranges": [], "comparison_regions": [{"bbox": [1, 1, 100, 100]}],
            "bbox_space": BBOX_SPACE, "small_scope_ack": False, "operation_id": "test:1",
            "draft_id": "test", "revision": 1, "confirmation_receipt": {"schema_version": CONFIRMATION_SCHEMA},
        }

    def test_empty_operations_cannot_destroy_existing_continuation(self):
        ir = fixture()
        table(ir, "next", 6, 4, data=[("转速", "80")])
        applied = apply_operations(ir, [])
        self.assertEqual(applied, ir)
        result = resolve_table_continuations(applied)
        self.assertEqual(result["tables"][1].get("_continuation_source_table_id"), "base")

    def test_supplement_keeps_other_page_and_cross_page_table_positions(self):
        ir = fixture()
        cross_page = ir["tables"][0]
        cross_page.update(page_no=3, page_numbers=[3, 4], page_order_index=58,
                          page_order_index_by_page={3: 58, 4: 0})
        table(ir, "next", 6, 3, data=[("转速", "80")]).update(page_order_index=59)
        ir["blocks"] = [
            {"block_id": f"body-{i}", "block_kind": "paragraph", "page_no": 3,
             "page_order_index": i, "order_index": i, "text": "首页原文"}
            for i in range(58)
        ] + [
            {"block_id": "empty", "block_kind": "paragraph", "page_no": 4,
             "page_order_index": 55, "order_index": 121, "text": ""},
            {"block_id": "next-page", "block_kind": "paragraph", "page_no": 4,
             "page_order_index": 54, "order_index": 120, "text": "次页原文"},
        ]
        result = apply_operations(ir, [self.insert_after_first_table(ir, preceding=58)])
        self.assertEqual([b for b in result["blocks"] if b["page_no"] == 4], ir["blocks"][-2:])
        self.assertEqual(result["tables"][0], cross_page)
        self.assertEqual(result["tables"][1]["page_order_index"], 59)
        self.assertEqual([u["text"] for u in units_for_page(result, 3)[-3:]], ["", "原图正文", ""])

    def test_real_body_inserted_between_regions_still_blocks_continuation(self):
        ir = fixture()
        ir["tables"][0].update(page_order_index=1, region_ordinal=0)
        table(ir, "next", 6, 3, data=[("转速", "80")]).update(page_order_index=2, region_ordinal=1)
        self.assertEqual(resolve_table_continuations(ir)["tables"][1].get("_continuation_source_table_id"), "base")
        result = apply_operations(ir, [self.insert_after_first_table(ir)])
        self.assertEqual([t["order_index"] for t in result["tables"]], [5, 6])
        self.assertFalse(resolve_table_continuations(result)["tables"][1].get("_continuation_source_table_id"))

    def test_table_text_projects_at_the_local_slot_on_the_edited_page(self):
        ir = fixture()
        ir["tables"][0].update(page_order_index_by_page={"3": 7}, footnote=["示例表注"])
        table_chunks = [chunk for chunk in v3(ir, "page-slot")["chunks"]
                        if chunk["source_ref"].get("table_id") == "base"]
        self.assertEqual({chunk["chunk_kind"] for chunk in table_chunks},
                         {"table_caption", "table_row", "table_footnote"})
        self.assertTrue(all(chunk["page_order_index"] == 7 for chunk in table_chunks))

    def test_nonadjacent_table_ordinals_are_not_made_adjacent(self):
        ir = fixture()
        table(ir, "next", 7, 4, data=[("转速", "80")])
        result = resolve_table_continuations(apply_operations(ir, []))
        self.assertFalse(result["tables"][1].get("_continuation_source_table_id"))
