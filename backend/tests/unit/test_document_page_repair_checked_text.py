"""Checked text authoring, sealed evidence and source identity."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

from app.services import document_page_repair_checked_text as checked
from app.services import document_page_repair_readings as readings
from app.services import document_page_repair_review as review
from app.services import document_page_repair_v2 as v2
from app.services import document_page_repair_whole_page as whole
from app.services import document_page_text_repair_service as service
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_retrieval_projection_service import rebuild_v3_evidence_text
from backend.tests.unit.test_document_page_repair_whole_page import reader_receipts
from backend.tests.unit.test_ops_repair_document_page_text import connect, ops


def approval_fixture():
    image = Image.new("RGB", (300, 300), "white")
    draw = ImageDraw.Draw(image)
    for y in (40, 90, 140):
        draw.rectangle((32, y, 46, y + 7), fill="black")
    png = review._png(image)
    layout, _ = review.image_regions(png)
    identity = {"doc_id": "doc", "file_id": "file", "source_sha256": sha256_uri("pdf"),
                "parse_run_id": "parse", "projection_id": "projection", "ir_hash": sha256_uri("ir")}
    pages, old_blocks = [], []
    for number in (2, 4):
        render = {"source_sha256": identity["source_sha256"], "image_sha256": layout["image_sha256"],
                  "dpi": review.RENDER_DPI, "page_no": number, "width": 300, "height": 300, "rotation": 0,
                  "zoom": 1, "cropbox": [0, 0, 300, 300], "page_rect": [0, 0, 300, 300]}
        blocks, coverage, drafts = [], [], []
        prior = [f"{number}mg", "邻段一", "邻段二"]
        final = [f"{number}μg", *prior[1:]]
        rapid = [f"{number}mL", *prior[1:]]
        qwen = [f"{number} mL", *prior[1:]]
        for order, (region, before, after) in enumerate(zip(layout["regions"], prior, final, strict=True), 1):
            identifier, box = region["region_id"], region["bbox"]
            blocks.append({"block_id": f"old-{number}-{order}", "page_no": number,
                           "bbox": box, "bbox_space": "mineru_normalized_1000",
                           "block_kind": "text_segment", "role_hint": "body",
                           "page_order_index": order, "text": before})
            coverage.append({"region_id": identifier, "kind": "body", "column": "one",
                             "order": order, "text": after, "target_id": f"draft-{order}"})
            drafts.append({"draft_id": f"draft-{order}", "kind": "paragraph", "bbox": box,
                           "region_ids": [identifier], "page_order_index": order, "text": after})
        evidence = {"qwen": reader_receipts(render, "\n".join(qwen), "", (checked.MODEL, "unused"))[0],
                    "rapidocr": {"status": "complete", "engine_version": "RapidOCR test", "render": render,
                                 "lines": [{"bbox": r["bbox"], "text": text}
                                           for r, text in zip(layout["regions"], rapid, strict=True)]},
                    "old_units": checked.old_units({"blocks": blocks, "table_cells": []}, render),
                    "adjudications": []}
        text = "\n\n".join(final)
        page = {"page_no": number, "render": render, "image_layout": layout, "coverage": coverage,
                "confirmed_text": text, "confirmed_sha256": service.text_sha256(text),
                "candidate_text": "", "candidate_sha256": service.text_sha256(""),
                "confirmed_by": "签署人", "body_blocks": drafts, "mode": "replace",
                "source": "manual_transcription", "checked_text": evidence, "evidence_method": checked.METHOD,
                "structure_operations": [], "replace_old_blocks": [{
                    "block_id": blocks[0]["block_id"], "block_sha256": canonical_hash(blocks[0]),
                    "disposition": "ocr_error_confirmed", "reason": "原图",
                    "region_ids": [coverage[0]["region_id"]]}]}
        disagreement, = [row for row in checked.differences(page) if row["reasons"]]
        evidence["differences"] = [disagreement]
        evidence["adjudications"] = [{"region_id": disagreement["region_id"], "bbox": disagreement["bbox"],
                                      "text": final[0], "reviewer": "裁定人",
                                      "region_texts": {disagreement["region_id"]: final[0]}}]
        old_blocks += blocks
        pages.append(page)
    old_blocks.append({**old_blocks[0], "block_id": "unedited-page", "page_no": 5})
    return png, {"identity": identity, "pages": pages, "approval_version": review.VERSION,
                 "base_projection_hash": sha256_uri("projection")}, {"blocks": old_blocks}


class CheckedTextTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder)
        self.enterContext(patch.object(readings, "_root", return_value=self.root))
        self.enterContext(patch("app.services.knowledge_source_projection_service._receipt_seal_secret",
                                return_value=b"checked-text-test-secret"))

    def seal(self, approval, page, png):
        task = review.review_task(approval["identity"], page["page_no"], page["image_layout"])
        page.update(whole.seal_approval(task, page, approval=approval, png=png))

    def test_multi_page_seal_preserves_old_evidence_and_reissues_edited_body_ids(self):
        png, approval, base = approval_fixture()
        baseline = copy.deepcopy(base)
        for page in approval["pages"]:
            self.seal(approval, page, png)
        approval["confirmation_hash"] = service.confirmation_hash(approval)
        service._check_approval(approval)
        amended = service._derive_ir(base, approval)
        self.assertEqual(base, baseline)
        self.assertEqual(amended["blocks"][-1], base["blocks"][-1])
        self.assertEqual([b["text"] for b in amended["blocks"][:6]],
                         ["2μg", "邻段一", "邻段二", "4μg", "邻段一", "邻段二"])
        self.assertNotEqual(amended["blocks"][1]["block_id"], base["blocks"][1]["block_id"])
        old_chunk = {"source_ref": {"unit_kind": "block", "block_id": "old-2-1", "char_start": 0, "char_end": 3}}
        self.assertEqual(rebuild_v3_evidence_text(base, old_chunk), "2mg")
        for field, value in (("confirmed_by", "另一个人"), ("confirmed_text", "修改第二页")):
            updated = copy.deepcopy(approval)
            updated["pages"][1][field] = value
            first = updated["pages"][0]
            task = review.review_task(updated["identity"], 2, first["image_layout"])
            with self.assertRaisesRegex(review.ReviewError, "proof_changed"):
                whole.check_sealed_approval(task, first, updated)

    def test_incomplete_or_changed_evidence_never_seals(self):
        png, approval, _ = approval_fixture()
        changes = {
            "needs_adjudication": lambda p: p["checked_text"].update(adjudications=[]),
            "coverage_incomplete": lambda p: p["coverage"].pop(),
            "differences_changed": lambda p: p["checked_text"]["differences"].clear(),
            "adjudication_invalid": lambda p: p["checked_text"]["adjudications"][0].update(bbox=[1, 2, 3, 4]),
            "destination_changed": lambda p: p["checked_text"]["adjudications"][0].update(text="不同字面"),
            "structure_change_unsupported": lambda p: p.update(structure_operations=[
                {"operation": "add_table", "cells": [{"rowspan": 2}]}]),
            "evidence_invalid": lambda p: p["checked_text"]["qwen"].update(requested_model="qwen3.6-35b-a3b"),
        }
        for error, alter in changes.items():
            with self.subTest(error=error):
                edited = copy.deepcopy(approval)
                page = edited["pages"][0]
                alter(page)
                with self.assertRaisesRegex(review.ReviewError, error):
                    self.seal(edited, page, png)
        with self.assertRaisesRegex(review.ReviewError, "image_layout_changed"):
            self.seal(approval, approval["pages"][0], png + b"changed")
        approval["pages"][0]["checked_text"]["rapidocr"]["render"] = {"image_sha256": sha256_uri("other")}
        with self.assertRaisesRegex(review.ReviewError, "evidence_invalid"):
            self.seal(approval, approval["pages"][0], png)

    def test_sealed_method_and_adjudication_cannot_be_replaced(self):
        png, approval, _ = approval_fixture()
        page = approval["pages"][0]
        self.seal(approval, page, png)
        for label, alter in (
            ("method", lambda p: p.pop("evidence_method")),
            ("reviewer", lambda p: p["checked_text"]["adjudications"][0].update(reviewer="改人")),
            ("literal", lambda p: p["checked_text"]["adjudications"][0].update(text="改字")),
            ("image", lambda p: p["render"].update(image_sha256=sha256_uri("other"))),
        ):
            with self.subTest(label=label):
                changed = copy.deepcopy(page)
                alter(changed)
                task = review.review_task(approval["identity"], 2, changed["image_layout"])
                with self.assertRaisesRegex(review.ReviewError, "proof_changed"):
                    whole.check_sealed_approval(task, changed)

    def test_repeated_full_page_phrase_needs_a_location_decision(self):
        _, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        evidence["qwen"]["responses"][0]["output"] = "2 mL\n邻段一\n邻段一"
        evidence["rapidocr"]["lines"][-1]["text"] = "邻段一"
        evidence["old_units"][-1]["text"] = "邻段一"
        repeated = [row for row in checked.differences(page) if row["qwen4"] == "邻段一"]
        self.assertEqual(len(repeated), 2)
        for row in repeated:
            self.assertIn("qwen_text_location_ambiguous", row["reasons"])

    def test_edited_paragraph_cannot_drop_repeat_or_reorder_neighbors(self):
        _, approval, ir = approval_fixture()
        page = approval["pages"][0]
        regions = {row["region_id"]: row for row in page["image_layout"]["regions"]}
        original = {row["region_id"]: row for row in page["coverage"]}
        image = service._coordinates(page["render"])
        body = service._ordered_blocks(ir, page["page_no"])
        for replacement in ("", "邻段一邻段一", "邻段二"):
            coverage = copy.deepcopy(original)
            coverage[page["coverage"][1]["region_id"]]["text"] = replacement
            with self.subTest(text=replacement), self.assertRaisesRegex(
                    review.ReviewError, "old_body_disposition_required"):
                v2.checked_body_correspondence(page, body, coverage, regions, image, [])
        coverage = copy.deepcopy(original)
        coverage[page["coverage"][1]["region_id"]]["order"] = 4
        with self.assertRaisesRegex(review.ReviewError, "old_body_order_changed"):
            v2.checked_body_correspondence(page, body, coverage, regions, image, [])

    def test_same_text_cannot_replace_a_supplement_anchor(self):
        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        self.seal(approval, page, png)
        with patch.object(v2, "supplement_dependencies", return_value={"old-2-2"}):
            with self.assertRaisesRegex(review.ReviewError, "protected_region_unaccounted"):
                v2.apply_page(copy.deepcopy(ir), page, approval["identity"], sha256_uri("approval"))
            row = page["coverage"][1]
            row.update(kind="protected_body", target_id="old-2-2")
            page["body_blocks"].pop(1)
            page["confirmed_text"] = "2μg\n\n邻段二"
            page["confirmed_sha256"] = service.text_sha256(page["confirmed_text"])
            self.seal(approval, page, png)
            amended = copy.deepcopy(ir)
            v2.apply_page(amended, page, approval["identity"], sha256_uri("approval"))
            self.assertIn(ir["blocks"][1], amended["blocks"])

    def test_unfrozen_old_ir_fails_even_with_valid_page_proof(self):
        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        self.seal(approval, page, png)
        ir["blocks"][0]["text"] += "。"
        with self.assertRaisesRegex(review.ReviewError, "checked_text_old_ir_changed"):
            v2.apply_page(ir, page, approval["identity"], sha256_uri("approval"))

    def test_cli_validates_all_pages_before_sealing_and_writes_only_after_single_preflight(self):
        png, approval, _ = approval_fixture()
        manifest = self.root / "manifest.json"
        evidence = {}
        for page in approval["pages"]:
            number = page["page_no"]
            evidence[number] = page.pop("checked_text")
            page.pop("evidence_method")
            page["confirmed_by"] = None
            folder = ops._page_folder(self.root, "doc", number)
            folder.mkdir(parents=True)
            (folder / "original.png").write_bytes(png)
            (folder / "checked-text.json").write_text(json.dumps(evidence[number]), encoding="utf-8")
        manifest.write_text(json.dumps({"schema": ops.MANIFEST_SCHEMA, "documents": [approval]}), encoding="utf-8")
        unsigned = manifest.read_bytes()
        args = SimpleNamespace(manifest=manifest, doc_id="doc", reviewer="签署人")
        second = ops._page_folder(self.root, "doc", 4) / "checked-text.json"
        second.write_text(json.dumps({**evidence[4], "adjudications": []}), encoding="utf-8")

        def preflight(conn, document):
            self.assertTrue(conn.read_only)
            service._check_approval(document)
            return {"status": "ready"}

        with patch.object(ops, "_review_v2_page"), patch.object(service, "preflight_document", side_effect=preflight) as gate:
            with self.assertRaisesRegex(ops.RunError, "needs_adjudication"):
                ops._confirm_checked_text(args, connect, service)
            gate.assert_not_called()
            self.assertEqual(manifest.read_bytes(), unsigned)
            self.assertFalse((self.root / "records").exists())
            second.write_text(json.dumps(evidence[4]), encoding="utf-8")
            gate.side_effect = None
            gate.return_value = {"status": "blocked"}
            with self.assertRaisesRegex(ops.RunError, "preflight_not_ready"):
                ops._confirm_checked_text(args, connect, service)
            self.assertEqual(manifest.read_bytes(), unsigned)
            gate.assert_called_once()
            gate.reset_mock(side_effect=True)
            gate.side_effect = preflight
            result = ops._confirm_checked_text(args, connect, service)
            gate.assert_called_once()
        self.assertEqual(result["pages"], [2, 4])
        saved = ops.read_manifest(manifest.read_bytes())["documents"][0]
        service._check_approval(saved)

    def test_checked_package_refuses_old_default_reader_and_confirmation(self):
        _, approval, _ = approval_fixture()
        manifest = self.root / "manifest.json"
        for page in approval["pages"]:
            page.pop("checked_text")
            page.pop("evidence_method")
        folder = ops._page_folder(self.root, "doc", 2)
        folder.mkdir(parents=True)
        (folder / "checked-text.json").touch()
        manifest.write_text(json.dumps({"schema": ops.MANIFEST_SCHEMA, "documents": [approval]}), encoding="utf-8")
        args = SimpleNamespace(manifest=manifest, doc_id="doc", page_no=2, reviewer=None)
        with patch.object(ops, "_whole_page_live_readings") as reader:
            with self.assertRaisesRegex(ops.RunError, "checked_text_mode_required"):
                ops._read_whole_page(args, connect, service, None)
            reader.assert_not_called()
        with self.assertRaisesRegex(ops.RunError, "checked_text_mode_required"):
            ops.confirm_document(manifest, "doc", "签署人", connect, service)
