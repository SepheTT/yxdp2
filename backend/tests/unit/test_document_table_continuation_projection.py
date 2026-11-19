"""F8: projection-only continuation context from fictitious equipment tables."""
from __future__ import annotations

import copy
from collections import Counter
import unittest
from unittest.mock import patch

from app.services import document_retrieval_projection_service as projection
from app.services.document_distillation_scope import canonical_hash
from app.services.document_source_retrieval_service import build_document_source_chunks
from app.services.document_structure_annotation_service import build_document_structure_annotation


def table(ir, tid, order, page, caption=(), headers=(), data=(), width=2):
    value = {"table_id": tid, "order_index": order, "page_no": page, "page_numbers": [page],
             "page_order_index": order, "caption": list(caption), "column_count": width,
             "header_rows_json": [1] if headers else [], "structure_status": "needs_human_review"}
    ir["tables"].append(value)
    for index, values in enumerate(([headers] if headers else []) + list(data), 1):
        row = {"row_id": f"{tid}-r{index}", "table_id": tid, "row_index": index,
               "page_no": page, "cell_ids": []}
        ir["table_rows"].append(row)
        for col, text in enumerate(values, 1):
            cid = f"{row['row_id']}-c{col}"
            row["cell_ids"].append(cid)
            ir["table_cells"].append({"cell_id": cid, "table_id": tid, "row_index": index,
                                      "column_index": col, "text": text,
                                      "is_header": bool(headers and index == 1),
                                      "header_path_json": []})
    return value


def fixture():
    ir = {"schema_version": "document_ir/v3", "parse_run_id": "parse-equipment",
          "source_title": "某设备手册", "blocks": [], "tables": [], "table_cells": [], "table_rows": []}
    table(ir, "base", 5, 3, ["表 3 设备参数"], ["参数", "规格"], [("外壳", "合金")])
    return ir


def rows_v2(ir, tid="next"):
    result = projection.build_document_retrieval_projection(
        ir, source_document_id="doc-equipment", parse_run_id="parse-equipment")
    return [c for c in result["chunks"] if c["chunk_kind"] == "table_row" and c["source_ref"]["table_id"] == tid]


def v3(ir, pid):
    ir["ir_hash"] = canonical_hash({k: v for k, v in ir.items() if k != "ir_hash"})
    annotation = build_document_structure_annotation(
        ir, source_document_id="doc-equipment", parse_run_id="parse-equipment", annotation_id="annotation-equipment")
    result = projection.build_document_retrieval_projection_v3(
        ir, annotation, source_document_id="doc-equipment", parse_run_id="parse-equipment",
        projection_id=pid, embedding_identity={"model": "offline", "revision": "fixture", "dimension": 8})
    projection.validate_document_retrieval_projection_v3(result, document_ir=ir, structure_annotation=annotation)
    return result


class TableContinuationProjectionTests(unittest.TestCase):
    def test_validation_reuses_each_policy_for_mixed_continuations(self):
        cases = (
            ("用药", ("药品", "章节"), [("示例甲", "用法"), ("示例乙", "注意事项")]),
            ("医保收费", ("费用", "编码"), [("项目甲", "A1"), ("项目乙", "A2")]),
            ("检查检验", ("项目", "样本"), [("项目甲", "红管"), ("项目乙", "蓝管")]),
        )
        for topic, headers, data in cases:
            with self.subTest(topic=topic):
                ir = fixture()
                ir["tables"].clear()
                ir["table_rows"].clear()
                ir["table_cells"].clear()
                table(ir, "base", 1, 1, [f"表 1 {topic}"], headers, data)
                table(ir, "legacy", 2, 2, ["续表 1"], data=data)
                table(ir, "region-base", 3, 3, [f"表 2 {topic}"], headers, data).update(region_ordinal=0)
                table(ir, "current", 4, 3, data=data).update(region_ordinal=1)
                frozen = v3(ir, "projection-mixed")
                for chunk in frozen["chunks"]:
                    ref = chunk["source_ref"]
                    if ref.get("table_id") == "legacy" and ref["unit_kind"] == "table_row":
                        self.assertEqual(ref["serialized_evidence_kind"], "table_row/continuation-v2")
                        ref["serialized_evidence_kind"] = "table_row/continuation-v1"
                kinds = Counter(c["source_ref"].get("serialized_evidence_kind") for c in frozen["chunks"])
                self.assertEqual(kinds["table_row/continuation-v1"], 2)
                self.assertEqual(kinds["table_row/continuation-v2"], 2)
                frozen["projection_hash"] = canonical_hash(projection._projection_v3_hash_payload(frozen))
                frozen_before, ir_before = copy.deepcopy(frozen), copy.deepcopy(ir)
                for chunk in frozen["chunks"]:
                    self.assertEqual(projection.rebuild_v3_evidence_text(ir, chunk), chunk["evidence_text"])
                with patch.object(projection, "resolve_table_continuations",
                                  wraps=projection.resolve_table_continuations) as resolve:
                    validated = projection.validate_document_retrieval_projection_v3(frozen, document_ir=ir)
                self.assertEqual(validated, frozen_before)
                self.assertEqual(ir, ir_before)
                self.assertEqual(Counter(call.kwargs["policy"] for call in resolve.call_args_list), {
                    projection.TABLE_CONTINUATION_POLICY_V1: 1, projection.TABLE_CONTINUATION_POLICY: 1,
                })

    def test_validation_keeps_continuation_views_lazy_and_rejects_tampering(self):
        ir = fixture()
        frozen = v3(ir, "projection-no-continuation")
        mixed_ir = fixture()
        table(mixed_ir, "next", 6, 4, ["续表 3"], data=[("转速", "80"), ("尺寸", "90")])
        with_continuation = v3(mixed_ir, "projection-continuation")
        with patch.object(projection, "resolve_table_continuations",
                          wraps=projection.resolve_table_continuations) as resolve:
            self.assertEqual(frozen, projection.validate_document_retrieval_projection_v3(frozen, document_ir=ir))
            self.assertEqual(with_continuation, projection.validate_document_retrieval_projection_v3(with_continuation))
            spoiled = {**with_continuation, "projection_hash": "bad"}
            with self.assertRaisesRegex(ValueError, "^projection_hash_mismatch$"):
                projection.validate_document_retrieval_projection_v3(spoiled, document_ir=mixed_ir)
            resolve.assert_not_called()

        # Re-signing a changed range cannot make it agree with the authoritative IR.
        spoiled = copy.deepcopy(with_continuation)
        ref = next(c["source_ref"] for c in spoiled["chunks"] if c["source_ref"].get("row_id") == "next-r2")
        ref["char_end"] += 1
        spoiled["projection_hash"] = canonical_hash(projection._projection_v3_hash_payload(spoiled))
        with self.assertRaisesRegex(ValueError, "^evidence_char_range_invalid$"):
            projection.validate_document_retrieval_projection_v3(spoiled, document_ir=mixed_ir)

    def test_numbered_caption_spacing_and_headers(self):
        for caption in ("续表 3", "续表3", "　续表　3　", " 续表\t3 "):
            with self.subTest(caption=caption):
                ir = fixture()
                table(ir, "next", 6, 3, [caption], data=[("转速", "80")])
                text = rows_v2(ir)[0]["text"]
                self.assertIn("表题：表 3 设备参数（续）", text)
                self.assertIn("参数: 转速；规格: 80", text)
                self.assertIn("表格结构状态：needs_human_review", text)

    def test_numbered_base_without_space(self):
        ir = fixture()
        ir["tables"][0]["caption"] = ["表3 设备参数"]
        table(ir, "next", 6, 3, ["续表3"], data=[("转速", "80")])
        self.assertIn("表题：表3 设备参数（续）", rows_v2(ir)[0]["text"])

    def test_number_is_exact_and_missing_number_is_unchanged(self):
        for caption in ("续表 1", "续表 4", "续表 3 其他"):
            with self.subTest(caption=caption):
                ir = fixture()
                ir["tables"][0]["caption"] = ["表 12 设备参数"]
                table(ir, "next", 6, 3, [caption], data=[("转速", "80")])
                text = rows_v2(ir)[0]["text"]
                self.assertIn("表题：" + caption, text)
                self.assertNotIn("（续）", text)
                self.assertNotIn("参数: 转速", text)

    def test_numbered_different_width_inherits_caption_only(self):
        ir = fixture()
        table(ir, "next", 6, 3, ["续表 3"], data=[("转速", "80", "稳定")], width=3)
        text = rows_v2(ir)[0]["text"]
        self.assertIn("表 3 设备参数（续）", text)
        self.assertNotIn("参数: 转速", text)

    def test_numbered_preserves_own_headers(self):
        ir = fixture()
        table(ir, "next", 6, 3, ["续表 3"], ["项目", "描述"], [("转速", "80")])
        cells = [c for c in ir["table_cells"] if c["table_id"] == "next" and c["row_index"] == 2]
        for cell, label in zip(cells, ["项目", "描述"]):
            cell["header_path_json"] = [{"text": label, "axis": "column"}]
        self.assertIn("项目: 转速；描述: 80", rows_v2(ir)[1]["text"])

    def test_repeated_header_is_dropped_in_all_projection_paths(self):
        ir = fixture()
        table(ir, "next", 6, 3, data=[("参数", "规格"), ("转速", "80")])
        before = copy.deepcopy(ir)
        chunks = rows_v2(ir)
        self.assertEqual(len(chunks), 1)
        self.assertIn("表题：表 3 设备参数（续）", chunks[0]["text"])
        self.assertIn("参数: 转速；规格: 80", chunks[0]["text"])
        source = build_document_source_chunks(ir, run_id="source-equipment")
        self.assertEqual(len([c for c in source if c["paragraph_id"].startswith("table:next:")]), 1)
        self.assertEqual(ir, before)
        current = v3(ir, "projection-new")
        continuation_rows = [c for c in current["chunks"] if c["chunk_kind"] == "table_row" and c["source_ref"]["table_id"] == "next"]
        self.assertEqual(len(continuation_rows), 1)
        self.assertIn("参数: 转速；规格: 80", continuation_rows[0]["search_text"])

    def test_numbered_continuation_drops_repeated_header_row(self):
        ir = fixture()
        table(ir, "next", 9, 5, ["续表 3"], data=[("参数", "规格"), ("转速", "80")])
        chunks = rows_v2(ir)
        self.assertEqual(len(chunks), 1)
        self.assertIn("表题：表 3 设备参数（续）", chunks[0]["text"])
        self.assertIn("参数: 转速；规格: 80", chunks[0]["text"])
        current = v3(ir, "projection-numbered")
        self.assertEqual(len([c for c in current["chunks"] if c["chunk_kind"] == "table_row"
                              and c["source_ref"]["table_id"] == "next"]), 1)

    def test_numbered_continuation_keeps_first_row_with_own_headers(self):
        ir = fixture()
        table(ir, "next", 9, 5, ["续表 3"], ["参数", "规格"], [("转速", "80")])
        # A table's own header row stays projected as before; only inherited duplicates are dropped.
        self.assertEqual(len(rows_v2(ir)), 2)

    def test_next_page_first_table_inherits(self):
        ir = fixture()
        table(ir, "next", 6, 4, data=[("转速", "80")])
        self.assertIn("表题：表 3 设备参数（续）", rows_v2(ir)[0]["text"])

    def test_next_region_first_table_inherits_on_same_page(self):
        # A two-column scan: the table breaks from the left column into the right one.
        ir = fixture()
        ir["tables"][0].update(region_ordinal=0, page_order_index=29)
        table(ir, "next", 6, 3, data=[("转速", "80")]).update(region_ordinal=1, page_order_index=30)
        ir["blocks"] = [{"block_id": "b1", "page_no": 3, "page_order_index": 28, "text": "说明"},
                        {"block_id": "b2", "page_no": 3, "page_order_index": 31, "text": "注释"}]
        text = rows_v2(ir)[0]["text"]
        self.assertIn("表题：表 3 设备参数（续）", text)
        self.assertIn("参数: 转速；规格: 80", text)
        current = v3(ir, "projection-region")
        row = next(c for c in current["chunks"] if c["source_ref"].get("row_id") == "next-r1")
        self.assertEqual(row["source_ref"]["serialized_evidence_kind"], "table_row/continuation-v2")
        self.assertEqual(projection.rebuild_v3_evidence_text(ir, row), row["evidence_text"])
        v1_view = projection.resolve_table_continuations(ir, policy=projection.TABLE_CONTINUATION_POLICY_V1)
        self.assertFalse(v1_view["tables"][1].get("_continuation_source_table_id"))

    def test_next_region_requires_later_region_and_nothing_between(self):
        for change in ("same_region", "block_between", "no_region", "region_continues"):
            with self.subTest(change=change):
                ir = fixture()
                ir["tables"][0].update(region_ordinal=0, page_order_index=29)
                table(ir, "next", 6, 3, data=[("转速", "80")]).update(region_ordinal=1, page_order_index=31)
                if change == "same_region":
                    ir["tables"][1]["region_ordinal"] = 0
                elif change == "block_between":
                    ir["blocks"] = [{"block_id": "b1", "page_no": 3, "page_order_index": 30, "text": "表 4 其他"}]
                elif change == "no_region":
                    ir["tables"][0].pop("region_ordinal")
                else:
                    # The left column goes on after the first table: two side-by-side tables.
                    ir["blocks"] = [{"block_id": "b1", "page_no": 3, "page_order_index": 40,
                                     "region_ordinal": 0, "text": "左栏正文"}]
                self.assertNotIn("（续）", rows_v2(ir)[0]["text"])

    def test_existing_header_flag_blocks_unlabelled_inference(self):
        ir = fixture()
        value = table(ir, "next", 6, 4, data=[("转速", "80")])
        value["header_rows_json"] = [1]
        self.assertNotIn("（续）", rows_v2(ir)[0]["text"])

    def test_repeated_header_still_requires_width_and_caption(self):
        for missing in ("width", "caption"):
            with self.subTest(missing=missing):
                ir = fixture()
                table(ir, "next", 6, 3, data=[("参数", "规格"), ("转速", "80")])
                if missing == "width":
                    ir["tables"][1]["column_count"] = 3
                else:
                    ir["tables"][0]["caption"] = []
                self.assertEqual(len(rows_v2(ir)), 2)
                self.assertNotIn("（续）", rows_v2(ir)[-1]["text"])

    def test_unproven_continuations_are_rejected(self):
        for change in ("width", "caption", "same_page", "order_gap", "page_gap", "different_parse", "not_first"):
            with self.subTest(change=change):
                ir = fixture()
                table(ir, "next", 6, 4, data=[("转速", "80")])
                if change == "width":
                    ir["tables"][1]["column_count"] = 3
                elif change == "caption":
                    ir["tables"][0]["caption"] = []
                elif change == "same_page":
                    ir["tables"][1].update(page_no=3, page_numbers=[3])
                elif change == "order_gap":
                    ir["tables"][1]["order_index"] = 7
                elif change == "page_gap":
                    ir["tables"][1].update(page_no=5, page_numbers=[5])
                elif change == "different_parse":
                    ir["tables"][1]["parse_run_id"] = "other-parse"
                else:
                    # An earlier table already occupies the destination page.
                    table(ir, "earlier", 1, 4, ["独立表"], data=[("部件", "材料")])
                self.assertNotIn("（续）", rows_v2(ir)[0]["text"])

    def test_numbered_cannot_cross_parse_runs(self):
        ir = fixture()
        value = table(ir, "next", 6, 4, ["续表 3"], data=[("转速", "80")])
        value["parse_run_id"] = "other-parse"
        self.assertIn("表题：续表 3", rows_v2(ir)[0]["text"])

    def test_order_and_chained_continuations(self):
        ir = fixture()
        table(ir, "next", 6, 4, data=[("转速", "80")])
        table(ir, "third", 7, 5, data=[("尺寸", "90")])
        ir["tables"].reverse()
        text = rows_v2(ir, "third")[0]["text"]
        self.assertIn("表题：表 3 设备参数（续）", text)
        self.assertNotIn("（续）（续）", text)
        self.assertIn("参数: 尺寸；规格: 90", text)

    def test_rowspan_values_return_to_column_position(self):
        ir = fixture()
        target = table(ir, "next", 6, 4, data=[("外壳", "合金"), ("ignored", "密封")])
        ir["table_rows"][-1]["cell_ids"] = ["next-r2-c2"]
        target["slot_map"] = [{"row_index": 2, "column_index": 1, "cell_value_state": "merged_inherited", "origin_cell_id": "next-r1-c1"}]
        ir["table_cells"] = [c for c in ir["table_cells"] if c["cell_id"] != "next-r2-c1"]
        with patch.object(projection, "resolve_table_continuations", side_effect=lambda value: value):
            old = v3(ir, "projection-old-span")
        for text in (rows_v2(ir)[1]["text"], next(c["evidence_text"] for c in v3(ir, "projection-span")["chunks"] if c["source_ref"].get("row_id") == "next-r2")):
            self.assertIn("参数: 外壳；规格: 密封", text)
        old_row = next(c for c in old["chunks"] if c["source_ref"].get("row_id") == "next-r2")
        self.assertEqual(projection.rebuild_v3_evidence_text(ir, old_row), old_row["evidence_text"])
        self.assertIn("密封；外壳", old_row["evidence_text"])

    def test_versioned_evidence_hash_and_legacy_replay(self):
        ir = fixture()
        table(ir, "next", 6, 4, ["续表 3"], data=[("转速", "80")])
        # The historical builder used the unchanged v1 renderer on raw IR.
        with patch.object(projection, "resolve_table_continuations", side_effect=lambda value: value):
            old = v3(ir, "projection-old")
            old_v2 = rows_v2(ir)[0]
        old["chunk_policy"].pop("table_continuation_policy")
        old["projection_identity_hash"] = projection.projection_v3_identity_hash(
            document_ir_hash=old["document_ir_hash"], annotation_hash=old["annotation_hash"],
            chunk_policy=old["chunk_policy"], lexical_analyzer_version=old["lexical_analyzer_version"],
            embedding_identity=old["embedding_identity"])
        old["projection_hash"] = canonical_hash(projection._projection_v3_hash_payload(old))
        current = v3(ir, "projection-new")
        old_row = next(c for c in old["chunks"] if c["source_ref"].get("row_id") == "next-r1")
        new_row = next(c for c in current["chunks"] if c["source_ref"].get("row_id") == "next-r1")
        self.assertEqual(old_row["source_ref"]["serialized_evidence_kind"], "table_row/v1")
        self.assertEqual(new_row["source_ref"]["serialized_evidence_kind"], "table_row/continuation-v2")
        self.assertNotEqual(old_row["evidence_text_hash"], new_row["evidence_text_hash"])
        self.assertEqual(old_row["source_unit_id"], new_row["source_unit_id"])
        for field in ("table_id", "row_id", "cell_ids", "page_no"):
            self.assertEqual(old_row["source_ref"][field], new_row["source_ref"][field])
        self.assertNotEqual(old_row["chunk_id"], new_row["chunk_id"])
        self.assertNotEqual(old["projection_identity_hash"], current["projection_identity_hash"])
        for value in (old_row, new_row):
            self.assertEqual(projection.rebuild_v3_evidence_text(ir, value), value["evidence_text"])
            self.assertEqual(projection.chunk_text_hash(value["evidence_text"]), value["evidence_text_hash"])
        projection.validate_document_retrieval_projection_v3(old, document_ir=ir)
        self.assertNotEqual(old_v2["chunk_id"], rows_v2(ir)[0]["chunk_id"])
        self.assertEqual(current["chunk_policy"]["table_continuation_policy"], projection.TABLE_CONTINUATION_POLICY)


if __name__ == "__main__":
    unittest.main()
