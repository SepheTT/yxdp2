from __future__ import annotations

import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.core.database import dumps_json
from app.parsing.page_coverage import coverage_receipt
from app.services import document_ingest_contract as ingest
from app.services import document_local_table_repair as local
from app.services.document_structure_repair_service import DocumentStructureRepairError
from app.services.document_ir_repository_service import DOCUMENT_IR_FILE
from app.services.document_table_page_safety_service import (
    CONFIRMED_TABLE_CONTRACT, build_table_page_safety_receipt, _allowed_table,
)
from app.services.kb_service import IngestEnqueueError
from scripts.ops import kb_package


def digest(value):
    return local.canonical_hash(value)


def block(block_id, y, text, *, page=2, x=510):
    return {
        "block_id": block_id, "page_no": page, "page_order_index": y,
        "bbox": [x, y, x + 100, y + 10], "bbox_space": "mineru_normalized_1000",
        "text": text,
    }


def edit_grid():
    return {
        "operation": "add_table", "page_no": 2, "crop": [100, 50, 910, 450],
        "bbox": [500, 100, 900, 400], "caption": "表5 比较", "caption_bbox": [500, 70, 900, 100],
        "row_count": 3, "column_count": 2, "before": "before", "after": "after",
        "cells": [
            {"row_index": r, "column_index": c, "rowspan": 1, "colspan": 1, "text": value,
             "bbox": [300 + 200 * c, 100 * r, 500 + 200 * c, 100 * (r + 1)]}
            for r, row in enumerate([["指标", "值"], ["甲", "-"], ["乙", ""]], 1)
            for c, value in enumerate(row, 1)
        ],
    }


def baseline():
    return {
        "doc_id": "doc", "file_id": "file", "source_file_sha256": "a" * 64,
        "base_parse_run_id": "parse", "base_projection_id": "projection",
        **{key: digest(key) for key in (
            "base_document_ir_hash", "base_projection_hash", "raw_artifact_hash",
            "physical_coverage_hash", "coverage_state_hash",
        )},
    }


def payload(edit):
    return {"base": baseline(), "schema_version": local.VERSION,
            "crop_hash": digest("crop"), "edit": local.normalize(edit)}


def decision(receipt):
    return local.LocalTableConfirmation.model_validate(
        {key: receipt[key] for key in ("base", "edit")} | {"confirmation_hash": digest(receipt)}
    )


def ir_base():
    return {"parse_run_id": "parse", "tables": [], "table_cells": [], "table_rows": [],
            "blocks": [block("before", 45, "上文"), block("after", 460, "下文"),
                       block("other-page", 120, "别页原文", page=1)], "figures": []}


class LocalTableGeometryTests(unittest.TestCase):
    def derive(self, edit, ir=None):
        proof = payload(edit)
        return local.derive(ir_base() if ir is None else ir, proof, digest(proof))

    def test_grid_preserves_printed_dash_and_explicit_blank(self):
        result, table_id, absorbed = self.derive(edit_grid())
        self.assertEqual(result["tables"][0]["table_id"], table_id)
        self.assertFalse(absorbed)
        self.assertEqual(result["blocks"], ir_base()["blocks"])
        cells = result["table_cells"]
        self.assertEqual((cells[3]["text"], cells[3]["cell_value_state"]), ("-", local.CELL_SOURCE_VALUE))
        self.assertEqual((cells[5]["text"], cells[5]["cell_value_state"]), ("", local.CELL_SOURCE_BLANK))

    def test_bad_grid_geometry_is_rejected(self):
        def swap(cells, a, b):
            cells[a]["bbox"], cells[b]["bbox"] = cells[b]["bbox"], cells[a]["bbox"]

        for label, change in (
            ("swapped columns", lambda c: swap(c, 2, 3)),
            ("swapped adjacent rows", lambda c: swap(c, 2, 4)),
            ("outside table", lambda c: c[2].update(bbox=[450, 200, 700, 300])),
            ("missing column", lambda c: c.pop(3)),
            ("crossed span", lambda c: c[2].update(colspan=2, bbox=[500, 200, 900, 300])),
            ("duplicate slot", lambda c: c.append(deepcopy(c[-1]))),
            ("missing header text", lambda c: c[0].update(text="")),
        ):
            with self.subTest(label=label), self.assertRaises(DocumentStructureRepairError):
                edit = edit_grid()
                change(edit["cells"])
                self.derive(edit)

    def test_moved_anchor_figure_and_mixed_block_cannot_be_swallowed(self):
        ir = ir_base()
        for member in ("figures", "blocks"):
            ir[member].append(block("interference", 200, "独立内容"))
            with self.assertRaisesRegex(DocumentStructureRepairError, "existing_.*_overlap"):
                self.derive(edit_grid(), ir)
            ir[member].pop()
        ir["blocks"].insert(1, block("old-other", 455, "未绑定的邻块", x=100))
        with self.assertRaisesRegex(DocumentStructureRepairError, "anchors_changed"):
            self.derive(edit_grid(), ir)

        old = block("mixed", 405, "正确的表注\n独立正文")
        ir = ir_base()
        ir["blocks"].append(old)
        edit = edit_grid()
        edit["notes"] = [{"text": "正确的表注", "bbox": old["bbox"],
                          "old_block": {"block_id": "mixed", "block_hash": digest(old)}}]
        with self.assertRaisesRegex(DocumentStructureRepairError, "unverified_old_block"):
            self.derive(edit, ir)

    def test_add_table_consumes_only_a_matching_old_note(self):
        note = "本表各组结果均按实际完成随访的人数计算。"
        for old_text, accepted in (
            ("本表各组结果均按实际完成随访的 人数计算。", True),
            (note + "禁止混用", False),
            ("禁止混用" + note, False),
            (note + "128", False),
            (note + "另行复核。", False),
        ):
            with self.subTest(old_text=old_text):
                ir, edit = ir_base(), edit_grid()
                old = block("note", 405, old_text)
                ir["blocks"].append(old)
                edit["notes"] = [{"text": note, "bbox": old["bbox"],
                                  "old_block": {"block_id": "note", "block_hash": digest(old)}}]
                if accepted:
                    repaired, _, consumed = self.derive(edit, ir)
                    self.assertEqual(consumed, {"note"})
                    self.assertEqual(repaired["tables"][0]["footnote"], [note])
                else:
                    with self.assertRaisesRegex(DocumentStructureRepairError, "unverified_old_block"):
                        self.derive(edit, ir)
                    self.assertIn(old, ir["blocks"])

    def ocr_note(self, old_text, text, corrections):
        ir, edit = ir_base(), edit_grid()
        old = block("ocr-note", 405, old_text)
        ir["blocks"].append(old)
        ref = {"block_id": old["block_id"], "block_hash": digest(old),
               "ocr_corrections": [{"offset": offset, "before": before, "after": after}
                                   for offset, before, after in corrections]}
        edit["notes"] = [{"text": text, "bbox": old["bbox"], "old_block": ref}]
        return ir, edit

    def test_explicit_ocr_corrections_require_the_entire_note(self):
        old = r"HbA_{1t} \leqslant 6.5\%，Cl=置信区间"
        text = "HbA₁c≤６.５%，CI=置信区间"
        fixes = [(old.index("t"), "t", "c"), (old.index("Cl") + 1, "l", "I")]
        ir, edit = self.ocr_note(old, text, fixes)
        repaired, _, consumed = self.derive(edit, ir)
        self.assertEqual(consumed, {"ocr-note"})
        self.assertEqual(repaired["tables"][0]["footnote"], [text])
        for original, proposed, edits in (
            (old + "禁止混用", text, fixes),
            (old, text, fixes[:1]),
            (old, text.replace("CI", "ci"), fixes),
            (old, text.replace("HbA₁c", "HbA1c"), fixes),
            (old, text.replace("HbA₁c", "HbA¹c"), fixes),
            (old, text.replace("%，", "%"), fixes),
            (old, text, [(0, "t", "c"), fixes[1]]),
            (old, text, [fixes[0], fixes[0], fixes[1]]),
            (old, text, [fixes[0], (len(old), "l", "I")]),
        ):
            with self.subTest(original=original, proposed=proposed, edits=edits):
                ir, edit = self.ocr_note(original, proposed, edits)
                with self.assertRaisesRegex(DocumentStructureRepairError, "unverified_old_block|ocr_correction"):
                    self.derive(edit, ir)

    def test_only_typography_can_differ_without_an_ocr_correction(self):
        original = r"HbA_{1}c \leqslant 6.5\%（m^{2}）"
        for proposed, allowed in (
            ("HbA₁c≤６.５% (m²)", True),
            ("HbA₁c≤６.５% (m₂)", False),
            ("HbA1c≤６.５% (m²)", False),
            ("HbA₁c<６.５% (m²)", False),
        ):
            with self.subTest(proposed=proposed):
                ir, edit = self.ocr_note(original, proposed, [])
                if allowed:
                    self.assertEqual(self.derive(edit, ir)[2], {"ocr-note"})
                else:
                    with self.assertRaisesRegex(DocumentStructureRepairError, "unverified_old_block"):
                        self.derive(edit, ir)

    def test_ocr_corrections_exclude_protected_content_and_excess_edits(self):
        ir, edit = self.ocr_note("abc", "xyz", list(zip(range(3), "abc", "xyz")))
        self.assertEqual(self.derive(edit, ir)[2], {"ocr-note"})
        for original, proposed, fixes, code in (
            ("abcd", "wxyz", list(zip(range(4), "abcd", "wxyz")), "invalid_edit"),
            ("甲乙", "夏", [(0, "甲乙", "夏")], "invalid_edit"),
            ("剂量 1e3 mg", "剂量 1至3 mg", [(4, "e", "至")], "invalid_ocr_correction"),
            ("剂量5毫克以下", "剂量5毫克以上", [(6, "下", "上")], "invalid_ocr_correction"),
            ("剂量 5 mg", "剂量 6 mg", [(3, "5", "6")], "invalid_ocr_correction"),
            ("剂量 五 mg", "剂量 六 mg", [(3, "五", "六")], "invalid_ocr_correction"),
            ("剂量 5 mg", "剂量 5 ng", [(5, "m", "n")], "protected_ocr_correction"),
            ("剂量 5 MG", "剂量 5 NG", [(5, "M", "N")], "protected_ocr_correction"),
            ("剂量 5 摩尔", "剂量 5 摩耳", [(6, "尔", "耳")], "invalid_ocr_correction"),
            ("阈值 ≤5", "阈值 ≥5", [(3, "≤", "≥")], "invalid_ocr_correction"),
            (r"阈值 \leq 5", r"阈值 \geq 5", [(4, "l", "g")], "protected_ocr_correction"),
            ("不宜混用", "不宣混用", [(1, "宜", "宣")], "invalid_ocr_correction"),
            ("can now mix", "can not mix", [(6, "w", "t")], "protected_ocr_correction"),
        ):
            with self.subTest(original=original, fixes=fixes):
                ir, edit = self.ocr_note(original, proposed, fixes)
                with self.assertRaisesRegex(DocumentStructureRepairError, f"local_table_{code}$"):
                    self.derive(edit, ir)

    def test_ocr_corrections_reject_letters_next_to_numeric_characters(self):
        for original, proposed in (
            ("剂量 1e3 mg", "剂量 1x3 mg"),
            ("1eb", "1xb"),
            ("be３", "bx３"),
            (".eb", ".xb"),
            ("be．", "bx．"),
            ("+eb", "+xb"),
            ("be-", "bx-"),
            ("−eb", "−xb"),
            ("A_{1e}", "A_{1x}"),
            ("A_{1e}3", "A₁x3"),
        ):
            with self.subTest(original=original):
                ir, edit = self.ocr_note(original, proposed, [(original.index("e"), "e", "x")])
                with self.assertRaisesRegex(DocumentStructureRepairError, "local_table_protected_ocr_correction$"):
                    self.derive(edit, ir)

    def test_ocr_corrections_check_neighbors_after_full_text_normalization(self):
        for original, proposed in (
            ("剂量 1 x 3 mg", "剂量 1e3 mg"),
            ("A_{1x} 3", "A₁e3"),
            (r"A\text{３} x B", "A3eB"),
            ("A x\t．B", "Ae.B"),
            (r"A x \pm B", "Ae±B"),
            ("A_1 x B", "A₁eB"),
            ("A^{12} x B", "A¹²eB"),
            ("A_{1x} ₃", "A₁e₃"),
        ):
            with self.subTest(original=original):
                ir, edit = self.ocr_note(original, proposed, [(original.rindex("x"), "x", "e")])
                with self.assertRaisesRegex(DocumentStructureRepairError, "local_table_protected_ocr_correction$"):
                    self.derive(edit, ir)

    def test_ocr_corrections_allow_left_closed_numeric_subscript(self):
        for original, proposed in (
            (r"A_{\text{1}} \text{xB}", "A₁eB"),
            ("A_{12} x B", "A₁₂eB"),
            ("A₁ x B", "A₁eB"),
        ):
            with self.subTest(original=original):
                ir, edit = self.ocr_note(original, proposed, [(original.rindex("x"), "x", "e")])
                repaired, _, consumed = self.derive(edit, ir)
                self.assertEqual(consumed, {"ocr-note"})
                self.assertEqual(repaired["tables"][0]["footnote"], [proposed])

    def test_new_table_caption_and_cell_can_consume_only_their_matching_blocks(self):
        ir, edit = ir_base(), edit_grid()
        cell = edit["cells"][0]
        caption = {**block("ocr-caption", 70, "表5 比较"), "bbox": edit["caption_bbox"]}
        header = {**block("ocr-cell", 100, "Iten"), "bbox": cell["bbox"]}
        cell["text"] = "Item"
        ir["blocks"].extend([caption, header])
        edit["caption_old_block"] = {"block_id": "ocr-caption", "block_hash": digest(caption)}
        cell["old_block"] = {"block_id": "ocr-cell", "block_hash": digest(header),
                             "ocr_corrections": [{"offset": 3, "before": "n", "after": "m"}]}
        result, _, consumed = self.derive(edit, ir)
        self.assertEqual(consumed, {"ocr-caption", "ocr-cell"})
        self.assertEqual(result["tables"][0]["caption"], [edit["caption"]])
        self.assertEqual(result["table_cells"][0]["text"], cell["text"])
        self.assertNotIn("old_block", result["table_cells"][0])
        edit["caption_old_block"]["block_hash"] = digest(header)
        with self.assertRaisesRegex(DocumentStructureRepairError, "unverified_old_block"):
            self.derive(edit, ir)

    def test_split_binds_one_old_table_and_duplicate_confirmation_cannot_insert_again(self):
        ir = ir_base()
        left = {"table_id": "left", "page_no": 2, "bbox": [100, 80, 720, 390],
                "bbox_space": "mineru_normalized_1000"}
        ir["tables"] = [left]
        edit = edit_grid()
        edit["split"] = {"table_id": "left", "table_hash": local.table_hash(ir, left),
                         "actual_bbox": [100, 80, 480, 390]}
        result, right, _ = self.derive(edit, ir)
        self.assertEqual(result["tables"][0], left)
        self.assertNotEqual(right, "left")
        with self.assertRaisesRegex(DocumentStructureRepairError, "existing_table_overlap"):
            self.derive(edit, result)
        edit["split"]["actual_bbox"][2] = 550
        with self.assertRaisesRegex(DocumentStructureRepairError, "split_table_overlap"):
            self.derive(edit, ir)
        edit["split"].update(actual_bbox=[100, 80, 480, 390], table_hash=digest("other"))
        with self.assertRaisesRegex(DocumentStructureRepairError, "existing_table_overlap"):
            self.derive(edit, ir)

    def note_case(self):
        ir, target, _ = self.derive(edit_grid())
        table = ir["tables"][0]
        table.update(matrix_status="matrix_safe", footnote=["已有表注"])
        ir["table_cells"][2]["text"] = "标记项1"
        old = block("note", 405, "完整注文")
        ir["blocks"].append(old)
        edit = {"operation": "attach_note", "page_no": 2, "crop": [100, 50, 910, 450],
                "table_id": target, "caption": "表5 比较", "table_hash": local.table_hash(ir, table),
                "note": {"text": "¹完整注文", "scope": "cells", "marker": "1", "bbox": old["bbox"],
                         "old_block": {"block_id": "note", "block_hash": digest(old)},
                         "cells": [{"row_index": 2, "column_index": 1, "bbox": [505, 220, 600, 250],
                                    "observed": "标记项¹"}]}}
        return ir, edit

    def test_attach_only_changes_witnessed_marker_and_preserves_existing_note(self):
        ir, edit = self.note_case()
        neighbor = deepcopy(ir["tables"][0])
        neighbor.update(table_id="adjacent", bbox=[100, 100, 480, 400], caption=["表4 比较"])
        ir["tables"].append(neighbor)
        ir["table_cells"].append({**ir["table_cells"][2], "table_id": "adjacent", "text": "邻表¹"})
        result, target, absorbed = self.derive(edit, ir)
        repaired = result["tables"][0]
        self.assertEqual(absorbed, {"note"})
        self.assertEqual(repaired["table_id"], target)
        self.assertEqual(repaired["footnote"], ["已有表注", "¹完整注文"])
        self.assertEqual(repaired["reviewed_table_notes"]["2"]["cell_ids"], [ir["table_cells"][2]["cell_id"]])
        self.assertEqual(result["table_cells"][2]["text"], "标记项¹")
        self.assertEqual(result["table_cells"][2]["cell_id"], ir["table_cells"][2]["cell_id"])
        self.assertEqual(result["tables"][1], neighbor)
        self.assertEqual(result["table_cells"][-1], ir["table_cells"][-1])

    def test_attach_keeps_explicit_marker_after_numeric_text(self):
        for text in ("12.3¹", "12.3 $^{1}$"):
            with self.subTest(text=text):
                ir, edit = self.note_case()
                ir["table_cells"][2]["text"] = text
                edit["table_hash"] = local.table_hash(ir, ir["tables"][0])
                edit["note"]["cells"][0]["observed"] = "12.3¹"
                repaired, _, consumed = self.derive(edit, ir)
                self.assertEqual(consumed, {"note"})
                self.assertEqual(repaired["table_cells"][2]["text"], text)
                self.assertEqual(repaired["tables"][0]["reviewed_table_notes"]["2"]["cell_ids"],
                                 [ir["table_cells"][2]["cell_id"]])

    def test_plain_marker_outside_label_end_stops_before_record_and_enqueue(self):
        for text, observed, marker, raised in (
            ("12.31", "12.3¹", "1", "¹"),
            ("123", "12³", "3", "³"),
            ("12mg1", "12mg¹", "1", "¹"),
            ("十二1", "十二¹", "1", "¹"),
            ("标记项1后续", "标记项¹后续", "1", "¹"),
        ):
            with self.subTest(text=text):
                ir, edit = self.note_case()
                ir["page_coverage"] = {"pages": [{}, {}]}
                ir["table_cells"][2]["text"] = text
                edit["table_hash"] = local.table_hash(ir, ir["tables"][0])
                edit["note"].update(marker=marker, text=raised + "完整注文")
                edit["note"]["cells"][0]["observed"] = observed
                proof = payload(edit)
                with (
                    patch.object(local, "_review_document"),
                    patch.object(local, "_baseline", return_value=(proof["base"], {"document_ir": ir}, {}, {})),
                    patch.object(local, "_render", return_value=(b"png", proof["crop_hash"])),
                    patch.object(local, "fetch_one", return_value=None),
                    patch.object(ingest, "unified_ingest_mode", return_value=ingest.MODE_ACTIVE),
                    patch.object(local, "execute") as insert,
                    patch("app.services.kb_service.enqueue_canonical_ingest") as enqueue,
                ):
                    with self.assertRaisesRegex(DocumentStructureRepairError, "table_note_scope_changed"):
                        local.confirm(MagicMock(), "file", decision(proof), "admin")
                    insert.assert_not_called()
                    enqueue.assert_not_called()
                self.assertEqual(ir["table_cells"][2]["text"], text)

    def test_table_safety_readmits_only_the_confirmed_table(self):
        ir, target, _ = self.derive(edit_grid())
        ir["source_file_sha256"] = "a" * 64
        table = ir["tables"][0]
        sibling = {**table, "table_id": "adjacent", "source_item_id": "adjacent"}
        ir["tables"].append(sibling)
        base = build_table_page_safety_receipt(
            excluded_page_numbers=[1, 2], checked_page_numbers=[1, 2], checked_cell_count=6,
            minimum_similarity=0.1, threshold=0.8,
        )
        receipt = local.update_safety(base, ir, target, 2)
        self.assertEqual(receipt["contract_version"], CONFIRMED_TABLE_CONTRACT)
        self.assertEqual(receipt["excluded_page_numbers"], [1, 2])
        self.assertTrue(_allowed_table(table, ir, receipt))
        self.assertFalse(_allowed_table(sibling, ir, receipt))

    def test_wrong_table_wrong_column_wrong_marker_scope_and_mixed_note_stop(self):
        for key, change in (
            ("wrong table", lambda ir, e: e.update(table_id="adjacent")),
            ("wrong column", lambda ir, e: e["note"].update(bbox=[130, 405, 230, 415])),
            ("wrong cell", lambda ir, e: e["note"]["cells"][0].update(column_index=2)),
            ("wrong witness box", lambda ir, e: e["note"]["cells"][0].update(bbox=[710, 220, 800, 250])),
            ("missing marker", lambda ir, e: ir["table_cells"][2].update(text="标记项")),
            ("different superscript", lambda ir, e: ir["table_cells"][2].update(text="标记项²")),
            ("omitted cell", lambda ir, e: ir["table_cells"][4].update(text="另一项¹")),
            ("whole-table scope", lambda ir, e: e["note"].update(scope="table", marker=None, cells=[])),
            ("mixed prose", lambda ir, e: ir["blocks"][-1].update(text="完整注文\n独立正文")),
            ("tampered block", lambda ir, e: e["note"]["old_block"].update(block_hash=digest("wrong"))),
        ):
            with self.subTest(key=key), self.assertRaises(DocumentStructureRepairError):
                ir, edit = self.note_case()
                change(ir, edit)
                edit["table_hash"] = local.table_hash(ir, ir["tables"][0])
                if key == "mixed prose":
                    edit["note"]["old_block"]["block_hash"] = digest(ir["blocks"][-1])
                self.derive(edit, ir)


class LocalTableConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.proof = payload(edit_grid())
        self.confirm = decision(self.proof)
        self.base = self.proof["base"]
        self.doc = {"doc_id": "doc", "source_file_id": "file", "file_sha256": "a" * 64,
                    "active_parse_run_id": "parse", "active_retrieval_projection_id": "projection"}
        self.ir = ir_base()
        self.ir["page_coverage"] = {"pages": [{}, {}]}
        self.record = {**local._record_bindings(self.proof), "created_by": "original-admin", "created_at": "2026-12-16",
                       "source_blocks_json": "[]", "repair_payload_json": dumps_json(self.proof)}
        self.record["source_span_receipts_json"] = dumps_json(local._receipt(
            self.proof, self.record["created_by"], self.record["created_at"]))

    def test_ocr_corrections_are_bound_at_preview_and_stored_under_the_confirming_actor(self):
        old = block("ocr-note", 405, "Cl=置信区间")
        self.ir["blocks"].append(old)
        edit = edit_grid()
        correction = {"offset": 1, "before": "l", "after": "I"}
        edit["notes"] = [{"text": "CI=置信区间", "bbox": old["bbox"],
                          "old_block": {"block_id": "ocr-note", "ocr_corrections": [correction]}}]
        with (
            patch.object(local, "_review_document", return_value=self.doc),
            patch.object(local, "_document", return_value=self.doc),
            patch.object(local, "_baseline", return_value=(self.base, {"document_ir": self.ir}, {}, {})),
            patch.object(local, "_render", return_value=(b"png", self.proof["crop_hash"])),
            patch.object(local, "fetch_one", return_value=None),
            patch.object(local, "execute") as insert,
            patch.object(ingest, "unified_ingest_mode", return_value=ingest.MODE_ACTIVE),
            patch("app.services.kb_service.enqueue_canonical_ingest",
                  return_value={"status": ingest.REQUEST_QUEUED, "request_id": "req"}) as enqueue,
        ):
            preview = local.preview(self.conn, "file", local.LocalTableDraft.model_validate({"edit": edit}), "reviewer")
            result = {key: preview[key] for key in ("schema_version", "base", "edit", "crop_hash")}
            ref = result["edit"]["notes"][0]["old_block"]
            self.assertEqual(ref, {"block_id": "ocr-note", "block_hash": digest(old), "ocr_corrections": [correction]})
            self.assertEqual(result["edit"]["notes"][0]["text"], "CI=置信区间")
            self.assertEqual(preview["absorbed_blocks"][0]["text"], old["text"])
            self.assertEqual(preview["confirmation_hash"], digest(result))
            changed = deepcopy(result)
            changed["edit"]["notes"][0]["old_block"]["ocr_corrections"][0]["after"] = "L"
            with self.assertRaisesRegex(DocumentStructureRepairError, "confirmation_changed"):
                local.confirm(self.conn, "file", decision(changed).model_copy(
                    update={"confirmation_hash": preview["confirmation_hash"]}), "reviewer")
            insert.assert_not_called()
            enqueue.assert_not_called()
            local.confirm(self.conn, "file", decision(result), "reviewer")
            insert.assert_called_once()
            enqueue.assert_called_once()
            bindings = local._record_bindings(result)
            stored = insert.call_args.args[2]
            stored_payload, stored_receipt, actor, created = stored[len(bindings):]
            self.assertEqual(actor, "reviewer")
            self.assertEqual(local.loads_json(stored_payload, {}), result)
            record = {**bindings, "source_blocks_json": "[]", "repair_payload_json": stored_payload,
                      "source_span_receipts_json": stored_receipt, "created_by": actor, "created_at": created}
            local.validate_record(record, result)
            with self.assertRaisesRegex(DocumentStructureRepairError, "confirmation_receipt_changed"):
                local.validate_record(record, changed)

    def test_confirmation_checks_every_baseline_field_and_crop_before_insert(self):
        with (
            patch.object(local, "_review_document", return_value=self.doc),
            patch.object(local, "_baseline", return_value=(self.base, {"document_ir": self.ir}, {}, {})),
            patch.object(local, "_render", return_value=(b"png", self.proof["crop_hash"])) as render,
            patch.object(local, "fetch_one", return_value=None),
            patch.object(local, "execute") as insert,
        ):
            for key in self.base:
                with self.subTest(key=key), self.assertRaisesRegex(DocumentStructureRepairError, "base_changed"):
                    local.confirm(self.conn, "file", self.confirm.model_copy(
                        update={"base": {**self.base, key: "wrong"}}), "admin")
            render.return_value = b"png", digest("new crop")
            with self.assertRaisesRegex(DocumentStructureRepairError, "confirmation_changed"):
                local.confirm(self.conn, "file", self.confirm, "admin")
            render.return_value = b"png", self.proof["crop_hash"]
            changed = deepcopy(self.proof)
            changed["edit"]["cells"][3]["text"] = ""
            with self.assertRaisesRegex(DocumentStructureRepairError, "confirmation_changed"):
                local.confirm(self.conn, "file", decision(changed).model_copy(
                    update={"confirmation_hash": self.confirm.confirmation_hash}), "admin")
            insert.assert_not_called()

    def test_prepare_rejects_replaced_pair_and_cropped_source(self):
        for base, crop, code in (
            ({**self.base, "base_projection_id": "replacement"}, self.proof["crop_hash"], "base_changed"),
            (self.base, digest("other crop"), "source_crop_changed"),
        ):
            with (
                patch.object(local, "_document", return_value=self.doc),
                patch.object(local, "_baseline", return_value=(base, {"document_ir": self.ir}, {}, {})),
                patch.object(local, "_render", return_value=(b"png", crop)),
                self.assertRaisesRegex(DocumentStructureRepairError, code),
            ):
                local.prepare(self.conn, "doc", self.record, self.proof)

    def test_successful_transport_retry_uses_original_receipt_before_active_baseline(self):
        target = {"parse_run_id": "new-parse", "projection_id": "new-projection"}
        inputs = {"expected_old_parse_run_id": "parse", "expected_old_projection_id": "projection",
                  "target_parse_run_id": target["parse_run_id"], "target_projection_id": target["projection_id"]}
        receipt = ingest.stage_receipt(stage=ingest.STAGE_ACTIVATED, request_id="req", lease_epoch=1,
                                       lease_owner_token="owner", inputs=inputs, outputs={"active": True},
                                       completed_at="2026-12-16T07:00:00Z")
        request = {"request_status": ingest.REQUEST_SUCCESS, "request_id": "req", "lease_epoch": 1,
                   "lease_owner_token": "owner", "source_document_id": "doc", "source_file_id": "file",
                   "source_file_sha256": "a" * 64, **inputs,
                   "expected_old_active_parse_run_id": "parse", "expected_old_active_retrieval_projection_id": "projection",
                   "stage_receipts_json": dumps_json({ingest.STAGE_ACTIVATED: receipt})}
        with (
            patch.object(local, "_review_document", return_value=self.doc),
            patch.object(local, "fetch_one", return_value=self.record),
            patch.object(local.page_repair, "_repair_request", return_value=request),
            patch.object(local, "_baseline") as load,
            patch.object(local, "execute") as insert,
        ):
            for pair, state in ((target, "already_active"), (local._old_pair(self.base), "already_rolled_back"),
                                ({"parse_run_id": "third", "projection_id": "third-proj"}, "replaced")):
                self.doc.update(active_parse_run_id=pair["parse_run_id"], active_retrieval_projection_id=pair["projection_id"])
                result = local.confirm(self.conn, "file", self.confirm, "retry-admin")
                self.assertEqual((result["status"], result["new_pair"], result["request_id"]), (state, target, "req"))
            load.assert_not_called()
            insert.assert_not_called()

    def test_confirmed_actor_and_private_file_cannot_be_forged(self):
        with self.assertRaises(ValidationError):
            local.LocalTableConfirmation.model_validate({**self.confirm.model_dump(), "created_by": "other"})
        with (
            patch.object(local, "_document", return_value={"visibility_scope": "user", "owner_user_id": "other"}),
            self.assertRaisesRegex(DocumentStructureRepairError, "forbidden"),
        ):
            local._review_document(self.conn, "file", "admin", lock=True)

    def test_enqueue_failure_reuses_saved_confirmation_and_its_actor(self):
        queued = {"request_status": ingest.REQUEST_QUEUED, "request_id": "req"}
        request = {"status": ingest.REQUEST_QUEUED, "request_id": "req"}
        with (
            patch.object(local, "_review_document", return_value=self.doc),
            patch.object(local, "_baseline", return_value=(self.base, {"document_ir": self.ir}, {}, {})),
            patch.object(local, "_render", return_value=(b"png", self.proof["crop_hash"])),
            patch.object(local, "fetch_one", side_effect=[None, self.record, self.record]),
            patch.object(local, "execute") as insert,
            patch.object(local.page_repair, "_repair_request", side_effect=[None, None, queued]),
            patch.object(ingest, "unified_ingest_mode", return_value=ingest.MODE_ACTIVE),
            patch("app.services.kb_service.enqueue_canonical_ingest",
                  side_effect=[IngestEnqueueError("req", "offline"), request]) as enqueue,
        ):
            self.assertEqual(local.confirm(self.conn, "file", self.confirm, "first")["status"], "enqueue_failed")
            self.assertEqual(local.confirm(self.conn, "file", self.confirm, "retry")["request_id"], "req")
            self.assertEqual(local.confirm(self.conn, "file", self.confirm, "another")["request_id"], "req")
            insert.assert_called_once()
            self.assertEqual(enqueue.call_count, 2)
            self.assertEqual(enqueue.call_args.kwargs["created_by"], "original-admin")
            self.assertEqual(enqueue.call_args.kwargs["expected_active_pair"], local._old_pair(self.base))

    def test_complete_physical_coverage_requires_every_original_page_and_db_receipt(self):
        states = {1: "content_like", 2: "content_like", 3: "blank"}
        self.ir["page_coverage"] = coverage_receipt(states, {1, 2})
        complete = self.ir["page_coverage"]
        rows = [{**{key: p[key] for key in ("page_no", "status", "failure_reason", "retry_count")},
                 "attempts": p["retry_count"] + 1} for p in complete["pages"]]
        run = {"parse_status": "success", "coverage_state_hash": self.base["coverage_state_hash"]}
        with (
            patch.object(local, "fetch_one", return_value=run),
            patch.object(local, "fetch_all", return_value=rows) as readback,
        ):
            self.assertEqual(local._physical_coverage(self.conn, self.ir, 2)[0], digest(complete))
            readback.return_value = rows[1:]
            with self.assertRaisesRegex(DocumentStructureRepairError, "physical_coverage_readback_changed"):
                local._physical_coverage(self.conn, self.ir, 2)
            self.ir["page_coverage"] = coverage_receipt(states, {2})
            with self.assertRaisesRegex(DocumentStructureRepairError, "complete_physical_coverage_required"):
                local._physical_coverage(self.conn, self.ir, 2)
            run["parse_status"] = "partial"
            with self.assertRaisesRegex(DocumentStructureRepairError, "complete_base_required"):
                local._physical_coverage(self.conn, self.ir, 2)

    def test_member_package_requires_intact_receipts_base_pair_and_physical_dependencies(self):
        coverage = coverage_receipt({1: "content_like", 2: "content_like"}, {1, 2})
        self.base["physical_coverage_hash"] = digest(coverage)
        repair = {**self.record, **local._record_bindings(self.proof), "repair_payload_json": dumps_json(self.proof)}
        ir = {"page_coverage": coverage, "parse_run_id": "parse", "ir_hash": self.base["base_document_ir_hash"]}
        old_run = {
            "parse_run_id": "parse", "parse_status": "success", "source_document_id": "doc",
            "source_file_id": "file", "source_file_sha256": self.base["source_file_sha256"],
            "document_ir_hash": self.base["base_document_ir_hash"], "raw_artifact_hash": self.base["raw_artifact_hash"],
            "coverage_state_hash": self.base["coverage_state_hash"],
            "artifact_paths_json": dumps_json({"generation_dir": "old", "files": {DOCUMENT_IR_FILE: "old/ir"},
                                                "hashes": {DOCUMENT_IR_FILE: digest(ir)}}),
        }
        old_projection = {"projection_id": "projection", "parse_run_id": "parse",
                          "source_document_id": "doc", "projection_hash": self.base["base_projection_hash"]}
        tables = {
            "document_structure_repairs": [repair],
            "document_parse_runs": [old_run, {"parse_run_id": "new", "structure_repair_id": repair["repair_id"]}],
            "document_retrieval_projections": [old_projection],
            "document_parse_pages": [dict(page, parse_run_id="parse") for page in local.physical_page_rows(coverage)],
        }
        manifest = {"files": [{"source": "old/ir", "sha256": "blob"}]}
        with (
            patch.object(kb_package, "load_table_rows", side_effect=lambda p, t, m: iter(tables[t])),
            patch.object(kb_package, "load_document_ir_blob", return_value=ir),
        ):
            kb_package.validate_local_table_dependencies(Path("/tmp/package"), manifest)
            for table, index in (("document_structure_repairs", 0), ("document_parse_runs", 0),
                                 ("document_retrieval_projections", 0), ("document_parse_pages", 0)):
                with self.subTest(table=table), self.assertRaises(kb_package.Stop):
                    row = tables[table].pop(index)
                    try:
                        kb_package.validate_local_table_dependencies(Path("/tmp/package"), manifest)
                    finally:
                        tables[table].insert(index, row)
            repair["source_span_receipts_json"] = "[]"
            with self.assertRaisesRegex(kb_package.Stop, "member_structure_repair_payload_invalid"):
                kb_package.validate_local_table_dependencies(Path("/tmp/package"), manifest)


if __name__ == "__main__":
    unittest.main()
