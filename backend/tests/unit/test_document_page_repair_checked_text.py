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
from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
from app.services.document_retrieval_projection_service import rebuild_v3_evidence_text
from backend.tests.unit.test_document_page_repair_whole_page import reader_receipts
from backend.tests.unit.test_ops_repair_document_page_text import connect, ops


def approval_fixture():
    image = Image.new("RGB", (300, 300), "white")
    draw = ImageDraw.Draw(image)
    for y in (40, 90, 140, 240):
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
        for order, (region, before, after) in enumerate(zip(layout["regions"][:3], prior, final, strict=True), 1):
            identifier, box = region["region_id"], region["bbox"]
            blocks.append({"block_id": f"old-{number}-{order}", "page_no": number,
                           "bbox": box, "bbox_space": "mineru_normalized_1000",
                           "block_kind": "text_segment", "role_hint": "body",
                           "page_order_index": order, "text": before})
            coverage.append({"region_id": identifier, "bbox": box, "kind": "body", "column": "one",
                             "order": order, "text": after, "target_id": f"draft-{order}"})
            drafts.append({"draft_id": f"draft-{order}", "kind": "paragraph", "bbox": box,
                           "region_ids": [identifier], "page_order_index": order, "text": after})
        evidence = {"qwen": reader_receipts(render, "\n".join(qwen), "", (checked.MODEL, "unused"))[0],
                    "rapidocr": {"status": "complete", "engine_version": "RapidOCR test", "render": render,
                                 "lines": [{"bbox": r["bbox"], "text": text}
                                           for r, text in zip(layout["regions"][:3], rapid, strict=True)]},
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
        page["image_layout"] = checked.text_layout(page)
        differences, omissions, _ = checked.prepare_evidence(page)
        disagreement, = differences
        evidence.update(differences=differences, omissions=omissions)
        evidence["adjudications"] = [{"id": disagreement["id"], "basis": [{"bbox": coverage[0]["bbox"]}],
                                      "text": "μg", "reviewer": "裁定人"}]
        evidence["line_adjudications"] = [{
            "id": "l0001", "basis": disagreement["rapidocr_lines"], "action": "dismiss",
            "reason": "原图为 μg", "text": "", "reviewer": "裁定人"}]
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
        for draft in approval["pages"]:
            draft.setdefault("checked_body_order", [])
        task = review.review_task(approval["identity"], page["page_no"], page["image_layout"])
        page.update(whole.seal_approval(task, page, approval=approval, png=png))

    def test_multi_page_seal_preserves_old_evidence_and_reissues_edited_body_ids(self):
        png, approval, base = approval_fixture()
        baseline = copy.deepcopy(base)
        for page in approval["pages"]:
            v2.freeze_checked_body_order(base, page)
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
            "image_layout_changed": lambda p: p["coverage"].pop(),
            "ocr_line_undisposed": lambda p: p["checked_text"].update(line_adjudications=[]),
            "differences_changed": lambda p: p["checked_text"]["differences"].clear(),
            "adjudication_invalid": lambda p: p["checked_text"]["adjudications"][0].update(basis=[{"bbox": [1, 2, 1, 4]}]),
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

    def test_page_proof_corrects_agreed_text_and_binds_the_source_and_range(self):
        png, approval, base = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        self.assertFalse(any("邻段一" in row["qwen4"] for row in evidence["differences"]))
        proof = json.dumps([{"type": "wrong", "where": "原图第二段",
                             "final_snippet": "邻段一", "image_text": "邻段甲"}], ensure_ascii=False)
        evidence["page_proof"] = {"path": "proof-r4/p2/proof.json", "sha256": sha256_uri(proof),
                                  "image_sha256": page["render"]["image_sha256"], "content": proof}
        evidence["page_adjudications"] = [{
            "span": [4, 7], "before": "邻段一", "text": "邻段甲", "proof_entry": 0,
            "basis": [{"bbox": page["coverage"][1]["bbox"]}], "reviewer": "main-session-verified",
        }]
        evidence["line_adjudications"].append({
            "id": "l0002", "basis": checked._line_reference(evidence["rapidocr"]["lines"], [2]),
            "action": "dismiss", "reason": "原图为邻段甲", "text": "",
            "reviewer": "main-session-verified", "proof_entry": 0,
        })
        page["coverage"][1]["text"] = page["body_blocks"][1]["text"] = "邻段甲"
        page["confirmed_text"] = page["confirmed_text"].replace("邻段一", "邻段甲")
        page["confirmed_sha256"] = service.text_sha256(page["confirmed_text"])
        page["replace_old_blocks"].append({
            "block_id": base["blocks"][1]["block_id"], "block_sha256": canonical_hash(base["blocks"][1]),
            "disposition": "ocr_error_confirmed", "reason": "整页校对",
            "region_ids": [page["coverage"][1]["region_id"]],
        })

        for field, value in (("span", [5, 8]), ("proof_entry", 1), ("before", "邻段乙")):
            with self.subTest(field=field):
                changed = copy.deepcopy(approval)
                changed["pages"][0]["checked_text"]["page_adjudications"][0][field] = value
                with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
                    self.seal(changed, changed["pages"][0], png)
        for field, value in (("content", proof + " "), ("image_sha256", sha256_uri("other"))):
            with self.subTest(field=field):
                changed = copy.deepcopy(approval)
                changed["pages"][0]["checked_text"]["page_proof"][field] = value
                with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
                    self.seal(changed, changed["pages"][0], png)

        for draft in approval["pages"]:
            v2.freeze_checked_body_order(base, draft)
        self.seal(approval, page, png)
        task = review.review_task(approval["identity"], 2, page["image_layout"])
        whole.check_sealed_approval(task, page, approval)
        for field, value in (("path", "other/proof.json"), ("sha256", sha256_uri("other"))):
            with self.subTest(field=field):
                changed = copy.deepcopy(page)
                changed["checked_text"]["page_proof"][field] = value
                with self.assertRaisesRegex(review.ReviewError, "proof_changed"):
                    whole.check_sealed_approval(task, changed)
        changed = copy.deepcopy(page)
        changed["checked_text"]["page_adjudications"][0]["span"] = [5, 8]
        with self.assertRaisesRegex(review.ReviewError, "proof_changed"):
            whole.check_sealed_approval(task, changed)

        self.seal(approval, approval["pages"][1], png)
        approval["confirmation_hash"] = service.confirmation_hash(approval)
        revised = service._derive_ir(base, approval)
        self.assertEqual([block["text"] for block in revised["blocks"][:3]], ["2μg", "邻段甲", "邻段二"])
        self.assertEqual(revised["blocks"][-1], base["blocks"][-1])

    def test_normalizes_reader_wrapping_and_equivalent_punctuation(self):
        _, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        evidence["qwen"]["responses"][0]["output"] = "２ｍｇ。\n邻段\n一，邻段二"
        evidence["rapidocr"]["lines"][0]["text"] = "2mg"
        self.assertEqual(checked.prepare_evidence(page), ([], [], []))

    def replay_splice(self, old, new, *, custom=None):
        before = checked.Corpus([checked.Part(old)])
        reader = checked.Corpus([checked.Part(new)])
        rows = list(checked._difference_rows(before, reader, []))
        decisions = {
            row["id"]: {"text": row["qwen4"] if custom is None else custom,
                        "choice": "qwen4" if custom is None else "custom", "reviewer": "裁定人"}
            for row in rows
        }
        if custom is not None:
            self.assertEqual(len(rows), 1)
        return checked.assemble_checked_text(before, reader, rows, decisions, None)

    def test_replay_preserves_reader_punctuation_at_ecog_edit(self):
        self.assertEqual(
            self.replay_splice("ECOG PS为，O，甲和ECOG PS为。Z，乙", "ECOG PS为0，甲和ECOG PS为2，乙"),
            ("ECOG PS为0，甲和ECOG PS为2，乙", []),
        )

    def test_reviewed_literal_owns_shared_prefix_once(self):
        self.assertEqual(
            self.replay_splice("无遗漏生存存", "无进展生存期ab", custom="无进展生存期ab"),
            ("无进展生存期ab", []),
        )

    def test_footnote_replaces_incorrect_ocr_marker_and_placeholder(self):
        self.assertEqual(
            self.replay_splice(
                "Kaplan-Meier估计值的□。\n/截止日期为2018年10月11日",
                "Kaplan-Meier估计值的CI。\nh截止日期为2018年10月11日",
                custom="CI。\n*",
            ),
            ("Kaplan-Meier估计值的CI。\n*截止日期为2018年10月11日", []),
        )

    def test_translocation_insertion_keeps_both_delimiters_from_adopted_reading(self):
        self.assertEqual(
            self.replay_splice(
                "del(17p)，t(4;14)和[14;16]分别存在", "del(17p)，t(4;14)和t(14;16)分别存在",
            ),
            ("del(17p)，t(4;14)和t(14;16)分别存在", []),
        )

    def test_voted_interior_does_not_remove_retained_field_delimiter(self):
        self.assertEqual(
            self.replay_splice("78.90(10.02)\n第24周", "78.90 (10.0\n第24周"),
            ("78.90(10.0)\n第24周", []),
        )

    def test_splice_rejects_repeats_and_marks_artifacts_in_window(self):
        for text, boundary, bad in (
            ("无无进展生存期ab", 1, "无无"),
            ("ECOG PS为，。2", 9, "，。"),
            ("该行\n；\n下一行", 5, "；"),
            ("估计值的□。", 4, "□"),
            ("估计值的�。", 4, "�"),
            (r"估计值的\left(", 4, r"\left"),
        ):
            with self.subTest(text=text):
                findings = checked.splice_findings(text, [boundary])
                with self.assertRaises(checked.SpliceReviewError) as caught:
                    checked._require_clean_splices(findings)
                self.assertEqual(caught.exception.findings[0]["text"], bad)
        self.assertFalse(checked.splice_findings("□" + "文" * 20 + "稿末", [21]))

    def test_sealing_reports_artifact_in_reviewed_literal(self):
        png, approval, _ = approval_fixture()
        page = approval["pages"][0]
        page["checked_text"]["adjudications"][0]["text"] = "μg□"
        with self.assertRaises(checked.SpliceReviewError) as caught:
            self.seal(approval, page, png)
        self.assertEqual(caught.exception.findings[0]["text"], "□")

    def test_ocr_can_vote_for_either_text_without_geometric_ink_regions(self):
        _, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        del page["image_layout"]
        differences, omissions, decisions = checked.prepare_evidence(page)
        self.assertEqual(differences[0]["vote"], "candidate_new")
        self.assertEqual(decisions[0]["text"], "mL")
        self.assertEqual(omissions, [])
        evidence["rapidocr"]["lines"][0]["text"] = "2mg"
        differences, omissions, decisions = checked.prepare_evidence(page)
        self.assertEqual(differences[0]["vote"], "keep_old")
        self.assertEqual(decisions[0]["text"], "mg")
        self.assertEqual(omissions, [])

    def test_apply_reviewed_adjudications_preserves_ocr_votes_and_unclear_literal(self):
        _, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        decision, = evidence["adjudications"]
        difference, = evidence["differences"]
        difference["vote"] = "pending"
        voted = {"id": "d0002", "text": "甲", "reviewer": checked.OCR_AGENT}
        evidence["differences"].append({"id": "d0002", "vote": "candidate_new"})
        evidence["adjudications"] = [voted]
        review_row = {"id": decision["id"], "choice": "unclear", "text": "", "basis": "crop,1",
                      "note": "原图过小"}
        ocr_vote, human = checked.apply_reviewed_adjudications(
            page, [review_row], reviewer="claude-sonnet-subagent", verified_ids=[decision["id"]])
        self.assertEqual(ocr_vote, voted)
        self.assertEqual(human["text"], difference["old_ir"])
        self.assertEqual(human["reviewer"], "claude-sonnet-subagent")
        self.assertEqual(human["verified_by"], "main-session-verified")
        self.assertEqual(human["basis"], [{"bbox": difference["bbox"]}, *difference["rapidocr_lines"]])
        for rows in ([], [review_row, review_row], [{**review_row, "basis": "999"}],
                     [{**review_row, "choice": "qwen4", "text": "不同读法"}]):
            with self.subTest(rows=rows), self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
                checked.apply_reviewed_adjudications(page, rows, reviewer="裁定人")

    def test_plain_footnotes_remove_delimiters_without_flattening_scientific_powers(self):
        raw = r"输液反应ᵃ、风险比 $^{b}$、缓解率c$、$ad，1 \times 10^{9}/L，1.73m²，[¹⁴C]，$25"
        expected = "输液反应a、风险比 b、缓解率c、ad，1 × 10⁹/L，1.73m²，[¹⁴C]，$25"
        self.assertEqual(checked._format_checked_text(raw, checked.PLAIN_FOOTNOTES), expected)
        self.assertEqual(checked._format_checked_text(raw, None), raw)
        self.assertEqual(checked._format_checked_text(r"血药暴露量（Cmax和AUC），半衰期t_{\mathrm{1/2}}",
                                                      checked.PLAIN_FOOTNOTES),
                         "血药暴露量（Cmax和AUC），半衰期t1/2")

    def test_line_covered_by_applied_adjudication_needs_no_dismissal(self):
        _, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        evidence["rapidocr"]["lines"][0]["text"] = "2μg"
        evidence["rapidocr"]["lines"].append({"text": "另文药品", "bbox": [800, 800, 850, 850]})
        differences, omissions, _ = checked.prepare_evidence(page)
        evidence.update(differences=differences, omissions=omissions, line_adjudications=[])
        evidence["adjudications"] = [{"id": differences[0]["id"], "text": "μg\n另文药品",
                                      "reviewer": "裁定人", "basis": [{"bbox": [800, 800, 850, 850]}]}]
        self.assertIn("l0004", [row["id"] for row in omissions])
        page["coverage"][0]["text"] = page["body_blocks"][0]["text"] = "2μg\n另文药品"
        self.assertTrue(checked.verify_destinations(page)["final_text"].startswith("2μg\n另文药品"))

    def test_ocr_duplicate_line_requires_two_occurrences(self):
        _, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        evidence["qwen"]["responses"][0]["output"] = "2mg\n邻段一\n邻段二"
        evidence["rapidocr"]["lines"][0]["text"] = "2mg"
        evidence["rapidocr"]["lines"].append({"text": "邻段一", "bbox": [800, 800, 850, 850]})
        _, omissions, _ = checked.prepare_evidence(page)
        self.assertEqual([item["id"] for item in omissions], ["l0004"])

    def test_an_omission_can_be_inserted_from_reviewed_original_text(self):
        _, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        evidence["rapidocr"]["lines"].append({"text": "误识原读", "bbox": [800, 800, 850, 850]})
        differences, omissions, _ = checked.prepare_evidence(page)
        evidence.update(differences=differences, omissions=omissions)
        note = {"id": "l0004", "reviewer": "裁定人", "action": "insert", "offset": 0,
                "text": "原图补行\n", "basis": omissions[-1]["rapidocr_lines"]}
        with self.assertRaisesRegex(review.ReviewError, "ocr_line_undisposed"):
            checked.verify_destinations(page)
        evidence["line_adjudications"].append(note)
        with self.assertRaisesRegex(review.ReviewError, "destination_changed"):
            checked.verify_destinations(page)
        page["coverage"][0]["text"] = "原图补行\n2μg"
        page["body_blocks"][0]["text"] = "原图补行\n2μg"
        self.assertTrue(checked.verify_destinations(page)["final_text"].startswith("原图补行"))

    def test_reordered_body_conserves_old_blocks_and_rejects_drop_or_repeat(self):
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
        first, second = page["coverage"][1:3]
        coverage[first["region_id"]]["order"] = 3
        coverage[second["region_id"]]["order"] = 2
        mapping = v2.checked_body_correspondence(page, body, coverage, regions, image, [])
        self.assertEqual([row["new_order"] for row in mapping], [[1], [3], [2]])
        self.assertEqual([row["adjudication_ids"] for row in mapping], [["d0001"], [], []])
        coverage["extra"] = {**first, "region_id": "extra", "order": 4}
        regions["extra"] = {"bbox": [100, 760, 150, 820]}
        with self.assertRaisesRegex(review.ReviewError, "old_body_disposition_required"):
            v2.checked_body_correspondence(page, body, coverage, regions, image, [])

    def test_resealed_forged_body_mapping_fails_rederivation(self):
        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        v2.freeze_checked_body_order(ir, page)
        page["checked_body_order"][0]["new_order"] = [3]
        self.seal(approval, page, png)
        with self.assertRaisesRegex(review.ReviewError, "body_order_mapping_changed"):
            v2.apply_page(ir, page, approval["identity"], sha256_uri("approval"))

    def cell_fixture(self):
        from io import BytesIO

        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        approval["pages"] = [page]
        block = ir["blocks"].pop(0)
        geometry = {key: block[key] for key in ("bbox", "bbox_space", "page_no", "page_order_index")}
        table = {**geometry, "table_id": "table-1", "row_count": 1, "column_count": 1}
        cell = {**geometry, "table_id": "table-1", "cell_id": "cell-1", "text": "2mg",
                "row_index": 1, "column_index": 1, "rowspan": 1, "colspan": 1, "is_header": False}
        ir.update(tables=[table], table_cells=[cell])
        ir.update(schema_version="document_ir/v3", source_file_sha256=page["render"]["source_sha256"],
                  page_semantics="physical_page", parser_backend="test", source_alignment_contract_version="test",
                  source_fragment_repair_version="test", page_order_contract_version="test")
        page["body_blocks"].pop(0)
        page["replace_old_blocks"].clear()
        page["confirmed_text"] = "邻段一\n\n邻段二"
        page["confirmed_sha256"] = service.text_sha256(page["confirmed_text"])
        part = {"row_index": 1, "column_index": 1, "text": "2μg"}
        page["coverage"][0].update(kind="table", target_id="table-1", association="table-1", table_cell_parts=[part])
        evidence = page["checked_text"]
        evidence["old_units"] = checked.old_units({**ir, "blocks": service._ordered_blocks(ir, 2)}, page["render"])
        evidence["differences"], evidence["omissions"], _ = checked.prepare_evidence(page)
        with Image.open(BytesIO(png)) as image:
            crop = {"bbox": [33, 41, 45, 46], "image_sha256": page["render"]["image_sha256"],
                    "sha256": sha256_uri(review._png(image.crop((33, 41, 45, 46))))}
        evidence["cell_adjudications"] = [{"cell_id": "cell-1", "cell_sha256": canonical_hash(cell),
                                         "reviewer": "裁定人", "text": "2μg", "crop": crop}]
        return png, approval, ir, part

    def test_cell_literal_preserves_identity_and_rebuilds_table(self):
        png, approval, ir, _ = self.cell_fixture()
        page = approval["pages"][0]
        v2.freeze_checked_body_order(ir, page)
        self.seal(approval, page, png)
        original = ir["table_cells"][0].copy()
        self.assertEqual(v2.apply_page(ir, page, approval["identity"], sha256_uri("approval")),
                         {("checked_cell_text", "table-1")})
        rebuilt = rebuild_document_ir_derived_fields(ir)
        cell, = rebuilt["table_cells"]
        self.assertEqual({key: cell[key] for key in original if key != "text"},
                         {key: value for key, value in original.items() if key != "text"})
        self.assertEqual(cell["text"], "2μg")
        self.assertEqual(rebuilt["table_rows"][0]["text"], "2μg")
        self.assertEqual(rebuilt["tables"][0]["slot_map"][0]["text"], "2μg")
        self.assertIn("2μg", rebuilt["tables"][0]["structure_html"])

    def test_cell_literal_can_use_frozen_page_proof(self):
        png, approval, ir, _ = self.cell_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        content = json.dumps([{"type": "wrong", "where": "表格首格", "image_text": "2μg"}], ensure_ascii=False)
        evidence["page_proof"] = {"path": "proof.json", "content": content, "sha256": sha256_uri(content),
                                  "image_sha256": page["render"]["image_sha256"]}
        evidence["adjudications"][0]["text"] = "mL"
        evidence["page_adjudications"] = [{"span": [0, 3], "before": "2mL", "text": "2μg", "proof_entry": 0,
                                           "basis": [{"bbox": page["coverage"][0]["bbox"]}], "reviewer": "裁定人"}]
        evidence["cell_adjudications"] = [{"cell_id": "cell-1", "cell_sha256": canonical_hash(ir["table_cells"][0]),
                                          "proof_entry": 0}]
        v2.freeze_checked_body_order(ir, page)
        self.seal(approval, page, png)
        v2.apply_page(ir, page, approval["identity"], sha256_uri("approval"))
        self.assertEqual(ir["table_cells"][0]["text"], "2μg")

    def test_cell_literal_rejects_structure_changes_and_missing_adjudication(self):
        for field, value in (("row_index", 2), ("column_index", 2), ("rowspan", 2), ("colspan", 2),
                             ("bbox", [10, 10, 20, 20]), ("adjudication", None)):
            png, approval, ir, part = self.cell_fixture()
            page = approval["pages"][0]
            if field == "adjudication":
                page["checked_text"]["cell_adjudications"].clear()
            else:
                part[field] = value
            v2.freeze_checked_body_order(ir, page)
            self.seal(approval, page, png)
            with self.subTest(field=field), self.assertRaisesRegex(review.ReviewError, "requires_structure_repair"):
                v2.apply_page(ir, page, approval["identity"], sha256_uri("approval"))

    def test_same_text_cannot_replace_a_supplement_anchor(self):
        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        with patch.object(v2, "supplement_dependencies", return_value={"old-2-2"}):
            v2.freeze_checked_body_order(ir, page)
            self.seal(approval, page, png)
            with self.assertRaisesRegex(review.ReviewError, "protected_region_unaccounted"):
                v2.apply_page(copy.deepcopy(ir), page, approval["identity"], sha256_uri("approval"))
            row = page["coverage"][1]
            row.update(kind="protected_body", target_id="old-2-2")
            page["body_blocks"].pop(1)
            page["confirmed_text"] = "2μg\n\n邻段二"
            page["confirmed_sha256"] = service.text_sha256(page["confirmed_text"])
            v2.freeze_checked_body_order(ir, page)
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
        png, approval, ir = approval_fixture()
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
            (folder / "checked-text-r2.json").write_text(json.dumps(evidence[number]), encoding="utf-8")
        manifest.write_text(json.dumps({"schema": ops.MANIFEST_SCHEMA, "documents": [approval]}), encoding="utf-8")
        unsigned = manifest.read_bytes()
        args = SimpleNamespace(manifest=manifest, doc_id="doc", reviewer="签署人")
        second = ops._page_folder(self.root, "doc", 4) / "checked-text-r2.json"
        second.write_text(json.dumps({**evidence[4], "adjudications": []}), encoding="utf-8")

        def preflight(conn, document):
            self.assertTrue(conn.read_only)
            service._check_approval(document)
            return {"status": "ready"}

        def freeze(conn, approval):
            self.assertTrue(conn.read_only)
            for page in approval["pages"]:
                v2.freeze_checked_body_order(ir, page)

        with (patch.object(ops, "_review_v2_page"), patch.object(service, "freeze_checked_body_orders", side_effect=freeze),
              patch.object(service, "preflight_document", side_effect=preflight) as gate):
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
