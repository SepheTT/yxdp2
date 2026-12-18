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
                           "page_order_index": order, "order_index": order, "text": before,
                           "source_item_id": f"parser-{number}-{order}", "locator": f"page:{number}"})
            coverage.append({"region_id": identifier, "bbox": box, "kind": "body", "column": "one",
                             "order": order, "text": after, "target_id": f"old-{number}-{order}"})
            drafts.append({"draft_id": f"old-{number}-{order}", "kind": "paragraph", "bbox": box,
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
                "structure_operations": []}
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
            draft.setdefault("checked_slots_sha256", sha256_uri("test-slots"))
            draft.setdefault("checked_writes", [])
        task = review.review_task(approval["identity"], page["page_no"], page["image_layout"])
        page.update(whole.seal_approval(task, page, approval=approval, png=png))

    def test_multi_page_seal_changes_only_the_signed_old_slots(self):
        png, approval, base = approval_fixture()
        baseline = copy.deepcopy(base)
        for page in approval["pages"]:
            v2.freeze_checked_slice(base, page)
        for page in approval["pages"]:
            self.seal(approval, page, png)
        approval["confirmation_hash"] = service.confirmation_hash(approval)
        service._check_approval(approval)
        amended = service._derive_ir(base, approval)
        self.assertEqual(base, baseline)
        self.assertEqual(amended["blocks"][-1], base["blocks"][-1])
        self.assertEqual([b["text"] for b in amended["blocks"][:6]],
                         ["2μg", "邻段一", "邻段二", "4μg", "邻段一", "邻段二"])
        for before, after in zip(base["blocks"], amended["blocks"], strict=True):
            if before["block_id"] in {"old-2-1", "old-4-1"}:
                for key in ("block_id", "source_item_id", "bbox", "bbox_space", "page_no",
                            "page_order_index", "order_index", "locator"):
                    self.assertEqual(after[key], before[key])
            else:
                self.assertEqual(after, before)
        old_chunk = {"source_ref": {"unit_kind": "block", "block_id": "old-2-1", "char_start": 0, "char_end": 3}}
        self.assertEqual(rebuild_v3_evidence_text(base, old_chunk), "2mg")
        for field, value in (("confirmed_by", "另一个人"), ("confirmed_text", "修改第二页"), ("checked_writes", [])):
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
        for field, value in (("span", [5, 8]), ("proof_entry", 1), ("before", "邻段乙")):
            with self.subTest(field=field):
                changed = copy.deepcopy(approval)
                changed["pages"][0]["checked_text"]["page_adjudications"][0][field] = value
                with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
                    self.seal(changed, changed["pages"][0], png)
        for field, value in (("content", proof + " "), ("image_sha256", sha256_uri("other")),
                             ("path", str(self.root / "proof.json")), ("path", "../proof.json")):
            with self.subTest(field=field):
                changed = copy.deepcopy(approval)
                changed["pages"][0]["checked_text"]["page_proof"][field] = value
                with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
                    self.seal(changed, changed["pages"][0], png)

        for draft in approval["pages"]:
            v2.freeze_checked_slice(base, draft)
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

    def set_page_proof(self, page, entries, adjudications=()):
        evidence = page["checked_text"]
        content = json.dumps(entries, ensure_ascii=False)
        evidence["page_proof"] = {"path": "proof.json", "content": content, "sha256": sha256_uri(content),
                                  "image_sha256": page["render"]["image_sha256"]}
        evidence["page_adjudications"] = list(adjudications)

    def test_page_proof_cleans_splice_before_partition_sealing_and_replay(self):
        png, approval, ir = approval_fixture()
        del approval["pages"][1:]
        page = approval["pages"][0]
        page["checked_text"]["adjudications"][0]["text"] = "μg□"
        self.set_page_proof(page, [{"type": "wrong", "where": "剂量", "image_text": "2μg"}], [{
            "span": [3, 4], "before": "□", "text": "", "proof_entry": 0,
            "basis": [{"bbox": page["coverage"][0]["bbox"]}], "reviewer": "裁定人"}])
        final = "2μg\n邻段一\n邻段二"
        self.assertEqual(checked.reconstruct_checked_text(page)[2], final)
        v2.partition_checked_page(ir, page)
        v2.freeze_checked_slice(ir, page)
        verified = whole.validate_checked_draft(page, png)
        self.assertEqual(verified["final_text"], final)
        self.seal(approval, page, png)
        task = review.review_task(approval["identity"], 2, page["image_layout"])
        whole.check_sealed_approval(task, page, approval)
        approval["confirmation_hash"] = service.confirmation_hash(approval)
        service._check_approval(approval)
        self.assertEqual(service._derive_ir(ir, approval)["blocks"][0]["text"], "2μg")

        # The replay checks proof bytes and spans even for a sealed draft.
        for alter in (lambda e: e["page_proof"].update(content="[]"),
                      lambda e: e["page_adjudications"][0].update(before="伪")):
            with self.subTest(alter=alter):
                changed = copy.deepcopy(approval)
                changed_page = changed["pages"][0]
                alter(changed_page["checked_text"])
                with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
                    checked.reconstruct_checked_text(changed_page)
                with self.assertRaisesRegex(review.ReviewError, "proof_changed"):
                    whole.check_sealed_approval(task, changed_page, changed)
                with patch.object(checked, "verify_destinations", return_value=verified):
                    self.seal(changed, changed_page, png)
                with self.assertRaisesRegex(review.ReviewError, "proof_changed") as replay:
                    whole.check_sealed_approval(task, changed_page, changed)
                self.assertEqual(replay.exception.__cause__.code, checked.ADJUDICATION_ERROR)

    def test_page_proof_cannot_hide_residual_splices_away_from_its_joins(self):
        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        literal = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥"
        ir["blocks"][0]["text"] = literal + "2mg"
        evidence["rapidocr"]["lines"][0]["text"] = literal + "2mL"
        self.refresh_fixture_evidence(page, ir, literal + "2 mL\n邻段一\n邻段二")
        evidence["adjudications"][0]["text"] = "μg□" + literal
        old, new, lines = checked._page_readings(page)
        draft, findings = checked.assemble_checked_text(
            old, new, evidence["differences"], {row["id"]: row for row in evidence["adjudications"]}, None)
        self.assertIn("□", [row["text"] for row in findings])
        start = draft.index(literal, draft.index("□"))
        # Editing an unrelated character, or replacing a larger span while
        # retaining the artifact, must not drop the original splice check.
        for span, replacement in (([start + 15, start + 16], "改"),
                                  ([0, start + 16], "改"), ([0, 1], literal)):
            with self.subTest(span=span):
                before = draft[slice(*span)]
                self.set_page_proof(page, [{"type": "wrong", "where": "正文", "image_text": "改"}], [{
                    "span": span, "before": before, "text": before[:-1] + replacement, "proof_entry": 0,
                    "basis": [{"bbox": page["coverage"][0]["bbox"]}], "reviewer": "裁定人"}])
                self.assertEqual(checked.apply_page_proof(page, draft, lines)[1], [])
                with self.assertRaises(checked.SpliceReviewError) as caught:
                    v2.partition_checked_page(ir, page)
                self.assertIn("□", [row["text"] for row in caught.exception.findings])
                with self.assertRaises(checked.SpliceReviewError):
                    self.seal(approval, page, png)

    def test_page_proof_local_expansion_cannot_hide_a_previously_found_artifact(self):
        literal = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥"
        expansion = "一二三四五六七八九十百千万"
        for remove_artifact in (False, True):
            with self.subTest(remove_artifact=remove_artifact):
                png, approval, ir = approval_fixture()
                del approval["pages"][1:]
                page = approval["pages"][0]
                evidence = page["checked_text"]
                evidence["adjudications"][0]["text"] = "μg□" + literal
                old, new, lines = checked._page_readings(page)
                draft, boundaries = checked._assemble_checked_text(
                    old, new, evidence["differences"], {row["id"]: row for row in evidence["adjudications"]}, None)
                self.assertEqual(boundaries, [1, 26, 27])
                self.assertEqual([(row["offset"], row["text"]) for row in checked.splice_findings(draft, boundaries)],
                                 [(3, "□")])
                replacement = draft[:3] + expansion + draft[4 if remove_artifact else 3:19]
                final = replacement + draft[19:]
                self.set_page_proof(page, [{"type": "wrong", "where": "正文", "image_text": replacement}], [{
                    "span": [0, 19], "before": draft[:19], "text": replacement, "proof_entry": 0,
                    "basis": [{"bbox": page["coverage"][0]["bbox"]}], "reviewer": "裁定人"}])

                if remove_artifact:
                    self.assertEqual(checked.reconstruct_checked_text(page)[2], final)
                    v2.partition_checked_page(ir, page)
                    v2.freeze_checked_slice(ir, page)
                    self.seal(approval, page, png)
                    task = review.review_task(approval["identity"], 2, page["image_layout"])
                    whole.check_sealed_approval(task, page, approval)
                    self.assertEqual(checked.verify_destinations(page)["final_text"], final)
                    continue

                with self.assertRaises(checked.SpliceReviewError) as caught:
                    checked.reconstruct_checked_text(page)
                self.assertEqual([(row["offset"], row["text"]) for row in caught.exception.findings], [(16, "□")])
                with self.assertRaises(checked.SpliceReviewError):
                    v2.partition_checked_page(ir, page)

                # Create the same self-consistent, unsafe seal the previous
                # gate accepted, including the real destination and slot hashes.
                splice_findings = checked.splice_findings
                with patch.object(checked, "splice_findings",
                                  side_effect=lambda text, boundaries, **_: splice_findings(text, boundaries)):
                    v2.partition_checked_page(ir, page)
                    v2.freeze_checked_slice(ir, page)
                    self.seal(approval, page, png)
                    task = review.review_task(approval["identity"], 2, page["image_layout"])
                    whole.check_sealed_approval(task, page, approval)
                with self.assertRaises(checked.SpliceReviewError):
                    self.seal(approval, page, png)
                with self.assertRaisesRegex(review.ReviewError, "proof_changed") as replay:
                    whole.check_sealed_approval(task, page, approval)
                self.assertIsInstance(replay.exception.__cause__, checked.SpliceReviewError)

    def test_page_proof_rechecks_only_the_surviving_artifact_range(self):
        _, approval, _ = approval_fixture()
        page = approval["pages"][0]
        _, _, lines = checked._page_readings(page)
        draft = "2μg，，，" + "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥" * 3 + "□"
        expansion = "一二三四五六七八九十百千万"
        for punctuation in ("，，", "，", ""):
            with self.subTest(punctuation=punctuation):
                after = draft[:3] + expansion + punctuation + draft[6:19]
                self.set_page_proof(page, [{"type": "wrong", "where": "正文", "image_text": after}], [{
                    "span": [0, 19], "before": draft[:19], "text": after, "proof_entry": 0,
                    "basis": [{"bbox": page["coverage"][0]["bbox"]}], "reviewer": "裁定人"}])
                final, findings = checked.apply_page_proof(page, draft, lines, boundaries=[1])
                self.assertEqual(final, after + draft[19:])
                self.assertEqual([(row["offset"], row["text"]) for row in findings],
                                 [(16, punctuation)] if len(punctuation) > 1 else [])

    def test_line_only_proof_is_consumed_and_line_disposition_is_still_verified(self):
        png, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        self.set_page_proof(page, [{"type": "wrong", "where": "剂量", "image_text": "2μg"}])
        with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
            checked.reconstruct_checked_text(page)
        row = evidence["line_adjudications"][0]
        row["proof_entry"] = 0
        self.seal(approval, page, png)
        task = review.review_task(approval["identity"], 2, page["image_layout"])
        whole.check_sealed_approval(task, page, approval)
        for key, invalid in (("proof_entry", 1), ("reason", "")):
            with self.subTest(key=key):
                edited = copy.deepcopy(page)
                edited["checked_text"]["line_adjudications"][0][key] = invalid
                with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
                    checked.reconstruct_checked_text(edited)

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

    def test_formal_seal_preserves_ocr_vote_and_unclear_literal(self):
        png, approval, _ = approval_fixture()
        first, second = approval["pages"]
        first_evidence, second_evidence = first["checked_text"], second["checked_text"]
        difference, = first_evidence["differences"]
        first_evidence["adjudications"][0].update(choice="unclear", text=difference["old_ir"],
                                                   basis=copy.deepcopy([{"bbox": difference["bbox"]}, *difference["rapidocr_lines"]]))
        first_evidence["line_adjudications"][0]["reason"] = "原图不清，保留旧字"
        self.set_first_literal(first, "2mg")
        _, omissions, defaults = checked.prepare_evidence(second)
        self.assertEqual(omissions, [])
        self.assertEqual(defaults[0]["reviewer"], checked.OCR_AGENT)
        second_evidence.update(adjudications=defaults, line_adjudications=[])
        self.set_first_literal(second, "4mL")
        for page in approval["pages"]:
            self.seal(approval, page, png)
        for page in approval["pages"]:
            task = review.review_task(approval["identity"], page["page_no"], page["image_layout"])
            whole.check_sealed_approval(task, page, approval)
        for index, alter in ((0, lambda row: row.update(text="任意字")),
                             (0, lambda row: row["basis"][1].update(line=999)),
                             (1, lambda row: row.update(text="改自动票"))):
            edited = copy.deepcopy(approval)
            page = edited["pages"][index]
            alter(page["checked_text"]["adjudications"][0])
            with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
                self.seal(edited, page, png)

    def set_first_literal(self, page, literal):
        page["coverage"][0]["text"] = page["body_blocks"][0]["text"] = literal
        page["confirmed_text"] = "\n\n".join(row["text"] for row in page["body_blocks"])
        page["confirmed_sha256"] = service.text_sha256(page["confirmed_text"])

    def test_plain_footnotes_remove_delimiters_without_flattening_scientific_powers(self):
        raw = r"输液反应ᵃ、风险比 $^{b}$、缓解率c$、$ad，1 \times 10^{9}/L，1.73m²，[¹⁴C]，$25"
        expected = "输液反应a、风险比 b、缓解率c、ad，1 × 10⁹/L，1.73m²，[¹⁴C]，$25"
        self.assertEqual(checked._format_checked_text(raw, checked.PLAIN_FOOTNOTES), expected)
        self.assertEqual(checked._format_checked_text(raw, None), raw)
        self.assertEqual(checked._format_checked_text(r"血药暴露量（Cmax和AUC），半衰期t_{\mathrm{1/2}}",
                                                      checked.PLAIN_FOOTNOTES),
                         "血药暴露量（Cmax和AUC），半衰期t1/2")

    def test_line_covered_by_applied_adjudication_needs_no_dismissal(self):
        png, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        evidence["rapidocr"]["lines"][0]["text"] = "2μg"
        evidence["rapidocr"]["lines"].append({"text": "另文药品", "bbox": [800, 800, 850, 850]})
        differences, omissions, _ = checked.prepare_evidence(page)
        evidence.update(differences=differences, omissions=omissions, line_adjudications=[])
        evidence["adjudications"] = [{"id": differences[0]["id"], "text": "μg\n另文药品",
                                      "reviewer": "裁定人", "basis": [{"bbox": [800, 800, 850, 850]}]}]
        self.assertIn("l0004", [row["id"] for row in omissions])
        self.set_first_literal(page, "2μg\n另文药品")
        self.seal(approval, page, png)
        whole.check_sealed_approval(review.review_task(approval["identity"], 2, page["image_layout"]), page, approval)
        self.assertTrue(checked.verify_destinations(page)["final_text"].startswith("2μg\n另文药品"))
        evidence["line_adjudications"].append({"id": "l0004", "reviewer": "裁定人", "action": "insert",
                                              "offset": 0, "text": "另文药品\n", "basis": omissions[-1]["rapidocr_lines"]})
        with self.assertRaisesRegex(review.ReviewError, "adjudication_invalid"):
            self.seal(approval, page, png)

    def test_reviewed_line_occurrence_cannot_be_reused_in_signing_or_replay(self):
        for action, first_literal, error in (("insert", "2mg\n2mg", "adjudication_invalid"),
                                              ("covered", "2mg", "ocr_line_undisposed")):
            with self.subTest(action=action):
                png, approval, ir = approval_fixture()
                del approval["pages"][1:]
                page = approval["pages"][0]
                evidence = page["checked_text"]
                evidence["qwen"]["responses"][0]["output"] = "2mg\n邻段一\n邻段二"
                lines = evidence["rapidocr"]["lines"]
                lines[0]["text"] = "2mg"
                if action == "covered":
                    lines.append({"text": "邻段一", "bbox": [800, 800, 850, 850]})
                differences, omissions, defaults = checked.prepare_evidence(page)
                self.assertEqual(differences, [])
                self.assertEqual([item["id"] for item in omissions], ["l0004"] if action == "covered" else [])
                number = 1 if action == "insert" else 4
                evidence.update(differences=differences, omissions=omissions, adjudications=defaults,
                                line_adjudications=[{"id": f"l{number:04d}", "action": action,
                                                     "offset": 0 if action == "insert" else 4,
                                                     "text": "2mg\n" if action == "insert" else "邻段一",
                                                     "reviewer": "裁定人", "basis": checked._line_reference(lines, [number])}])
                self.set_first_literal(page, first_literal)
                unpartitioned = {**page, "coverage": [], "body_blocks": []}
                with self.assertRaisesRegex(review.ReviewError, error):
                    v2.partition_checked_page(ir, unpartitioned)
                with self.assertRaisesRegex(review.ReviewError, error):
                    self.seal(approval, page, png)

                # Emulate a self-consistent signature issued by the former gate.
                # The replay must fail even if the signature and all hashes match.
                claimed = first_literal + "\n邻段一\n邻段二"
                with patch.object(checked, "_verify_line_dispositions", return_value=claimed):
                    self.seal(approval, page, png)
                task = review.review_task(approval["identity"], 2, page["image_layout"])
                with self.assertRaisesRegex(review.ReviewError, "proof_changed") as replay:
                    whole.check_sealed_approval(task, page, approval)
                self.assertIn(error, replay.exception.__cause__.code)

    def test_manual_coverage_can_reserve_a_distinct_occurrence(self):
        lines = [{"text": "邻段一", "bbox": [1, 1, 10, 10]}] * 2
        manual = {"id": "l0002", "action": "covered", "offset": 4, "text": "邻段一",
                  "reviewer": "裁定人", "basis": checked._line_reference(lines, [2])}
        self.assertEqual(checked._verify_line_dispositions([manual], lines, "邻段一\n邻段一"),
                         "邻段一\n邻段一")

    def test_an_omission_can_be_inserted_from_reviewed_original_text(self):
        png, approval, _ = approval_fixture()
        page = approval["pages"][0]
        evidence = page["checked_text"]
        evidence["rapidocr"]["lines"].append({"text": "误识原读", "bbox": [800, 800, 850, 850]})
        differences, omissions, _ = checked.prepare_evidence(page)
        evidence.update(differences=differences, omissions=omissions)
        note = {"id": "l0004", "reviewer": "裁定人", "action": "insert", "offset": 0,
                "text": "原图补行\n", "basis": omissions[-1]["rapidocr_lines"]}
        with self.assertRaisesRegex(review.ReviewError, "ocr_line_undisposed"):
            checked.verify_destinations(page)
        self.set_page_proof(page, [{"type": "missing", "where": "页首", "image_text": "原图补行"}])
        note["proof_entry"] = 0
        evidence["line_adjudications"].append(note)
        with self.assertRaisesRegex(review.ReviewError, "destination_changed"):
            checked.verify_destinations(page)
        self.set_first_literal(page, "原图补行\n2μg")
        self.seal(approval, page, png)
        whole.check_sealed_approval(review.review_task(approval["identity"], 2, page["image_layout"]), page, approval)
        self.assertTrue(checked.verify_destinations(page)["final_text"].startswith("原图补行"))

    def refresh_fixture_evidence(self, page, ir, qwen):
        evidence = page["checked_text"]
        evidence["old_units"] = checked.old_units(
            {"blocks": service._ordered_blocks(ir, page["page_no"])}, page["render"])
        evidence["qwen"] = reader_receipts(page["render"], qwen, "", (checked.MODEL, "unused"))[0]
        differences, omissions, _ = checked.prepare_evidence(page)
        evidence.update(differences=differences, omissions=omissions)
        page["confirmed_text"] = "\n\n".join(row["text"] for row in page["body_blocks"])
        page["confirmed_sha256"] = service.text_sha256(page["confirmed_text"])

    def test_identical_neighbors_cannot_be_swapped_duplicated_or_moved(self):
        _, approval, ir = approval_fixture()
        page = approval["pages"][0]
        ir["blocks"][2]["text"] = "邻段一"
        page["coverage"][2]["text"] = page["body_blocks"][2]["text"] = "邻段一"
        page["checked_text"]["rapidocr"]["lines"][2]["text"] = "邻段一"
        self.refresh_fixture_evidence(page, ir, "2 mL\n邻段一\n邻段一")
        v2.freeze_checked_slice(ir, page)
        self.assertEqual([row["block_id"] for row in page["checked_writes"]], ["old-2-1"])

        for label, mutate in (
            ("same-text swap", lambda p: [row.update(draft_id=key) for row, key in
                zip(p["body_blocks"][1:], ("old-2-3", "old-2-2"), strict=True)]),
            ("duplicate", lambda p: p["body_blocks"].append(p["body_blocks"][1])),
            ("new block", lambda p: p["body_blocks"][1].update(draft_id="new")),
            ("different old slot", lambda p: p["body_blocks"][1].update(page_order_index=4)),
        ):
            forged = copy.deepcopy(page)
            mutate(forged)
            with self.subTest(case=label), self.assertRaisesRegex(review.ReviewError, "ambiguous_slot"):
                v2.freeze_checked_slice(ir, forged)

    def test_resealed_forged_write_and_changed_baseline_are_rejected(self):
        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        v2.freeze_checked_slice(ir, page)
        page["checked_writes"][0]["source_item_id"] = "other-parser-key"
        self.seal(approval, page, png)
        with self.assertRaisesRegex(review.ReviewError, "write_scope_changed"):
            v2.apply_page(ir, page, approval["identity"], sha256_uri("approval"))
        v2.freeze_checked_slice(ir, page)
        self.seal(approval, page, png)
        ir["blocks"][1]["source_item_id"] = "other-neighbor-key"
        with self.assertRaisesRegex(review.ReviewError, "old_ir_changed"):
            v2.apply_page(ir, page, approval["identity"], sha256_uri("approval"))

    def test_legacy_cell_adjudication_is_rejected_before_sealing(self):
        png, approval, _ = approval_fixture()
        page = approval["pages"][0]
        page["checked_text"]["cell_adjudications"] = [{"cell_id": "old-cell"}]
        with self.assertRaisesRegex(review.ReviewError, "requires_structure_repair"):
            self.seal(approval, page, png)

    def test_missing_neighbor_proof_and_extra_neighbor_are_rejected(self):
        png, approval, _ = approval_fixture()
        page = approval["pages"][0]
        for drop in (True, False):
            forged = copy.deepcopy(page)
            if drop:
                forged["coverage"].pop(1)
                forged["body_blocks"].pop(1)
            else:
                added = {**forged["coverage"][1], "region_id": "extra", "order": 4,
                         "kind": "deferred", "reason": "重复"}
                forged["coverage"].append(added)
            forged["image_layout"] = checked.text_layout(forged)
            forged["confirmed_text"] = "\n\n".join(block["text"] for block in forged["body_blocks"])
            with self.assertRaisesRegex(review.ReviewError, "destination_changed"):
                self.seal({**approval, "pages": [forged]}, forged, png)

    def test_supplement_slot_cannot_change_even_with_same_text(self):
        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        with patch.object(v2, "supplement_dependencies", return_value={"old-2-2"}):
            with self.assertRaisesRegex(review.ReviewError, "ambiguous_slot"):
                v2.freeze_checked_slice(ir, page)
            page["coverage"][1].update(kind="protected_body", target_id="old-2-2")
            page["body_blocks"].pop(1)
            page["confirmed_text"] = "2μg\n\n邻段二"
            page["confirmed_sha256"] = service.text_sha256(page["confirmed_text"])
            # The same protected literal moved across an old slot must also fail.
            moved = copy.deepcopy(page)
            moved["coverage"][0]["order"], moved["coverage"][1]["order"] = 2, 1
            with self.assertRaisesRegex(review.ReviewError, "protected_region_order_conflict"):
                v2.freeze_checked_slice(ir, moved)
            v2.freeze_checked_slice(ir, page)
            self.seal(approval, page, png)
            amended = copy.deepcopy(ir)
            v2.apply_page(amended, page, approval["identity"], sha256_uri("approval"))
            self.assertEqual(ir["blocks"][1], amended["blocks"][1])

    def test_table_cannot_move_across_a_selected_body_slot(self):
        _, approval, ir = approval_fixture()
        page = approval["pages"][0]
        table = {"table_id": "active-table", "page_no": 2, "page_order_index": 4,
                 "caption": ["原表题"], "bbox": [45, 760, 250, 850],
                 "bbox_space": "mineru_normalized_1000"}
        ir["tables"] = [{**table, "caption_block_ids": ["caption"]}]
        ir["blocks"].append({"block_id": "caption", "page_no": 2, "page_order_index": 4,
                             "bbox": table["bbox"], "bbox_space": table["bbox_space"],
                             "role_hint": "table_caption", "text": "原表题"})
        self.refresh_fixture_evidence(page, ir, "2 mL\n邻段一\n邻段二\n原表题")
        row = {"region_id": "table-proof", "bbox": table["bbox"], "kind": "table",
               "column": "one", "order": 4, "text": "原表题",
               "target_id": table["table_id"], "association": table["table_id"]}
        page["coverage"].append(row)
        page["image_layout"] = checked.text_layout(page)
        v2.freeze_checked_slice(ir, page)
        self.assertEqual([entry["block_id"] for entry in page["checked_writes"]], ["old-2-1"])

        for old in page["coverage"][:-1]:
            old["order"] += 1
        row["order"] = 1
        with self.assertRaisesRegex(review.ReviewError, "protected_region_order_conflict"):
            v2.freeze_checked_slice(ir, page)

    def test_frozen_missing_projection_source_key_uses_only_original_ir_identity(self):
        old = {"source_ref": {"block_id": "old"}}
        new = {"source_ref": {"block_id": "old", "source_item_id": "original"}}
        fingerprint = service._unaffected_evidence_fingerprint
        signed_baseline = fingerprint(old, checked=True, baseline_source_ids={"old": "original"})
        self.assertEqual(signed_baseline, fingerprint(new, checked=True))
        self.assertNotEqual(signed_baseline, fingerprint(old, checked=True))
        self.assertNotEqual(signed_baseline, fingerprint(
            {"source_ref": {"block_id": "old", "source_item_id": "unrelated"}}, checked=True))

    def test_unfrozen_old_ir_fails_even_with_valid_page_proof(self):
        png, approval, ir = approval_fixture()
        page = approval["pages"][0]
        self.seal(approval, page, png)
        ir["blocks"][0]["text"] += "。"
        with self.assertRaisesRegex(review.ReviewError, "checked_text_old_ir_changed"):
            v2.apply_page(ir, page, approval["identity"], sha256_uri("approval"))

    def test_raw_candidate_prepare_and_auto_confirm_survives_proof_directory_move(self):
        from scripts.ops import kb_package
        from scripts.active_kb_snapshot import rewrite_path_prefixes

        png, approval, ir = approval_fixture()
        del approval["pages"][1:]
        page = approval["pages"][0]
        inputs = page.pop("checked_text")
        page.pop("evidence_method")
        layout, _ = review.image_regions(png)
        page.update(image_layout=layout, coverage=[], body_blocks=[], replace_old_blocks=[],
                    confirmed_text="", confirmed_sha256=service.text_sha256(""), confirmed_by=None,
                    reading_record_sha256s=[], agreement=None)
        manifest = self.root / "manifest.json"
        folder = ops._page_folder(self.root, "doc", 2)
        folder.mkdir(parents=True)
        (folder / "original.png").write_bytes(png)
        (folder / "candidate.txt").write_text(page["candidate_text"])
        current = "\n".join(row["text"] for row in inputs["old_units"])
        (folder / "current.txt").write_text(current)
        (folder / "metadata.json").write_text(json.dumps({
            "identity": approval["identity"], "page_no": 2, "render": page["render"],
            "base_projection_hash": approval["base_projection_hash"], "current_sha256": service.text_sha256(current),
            "candidate_sha256": page["candidate_sha256"], "image_layout_sha256": canonical_hash(layout)}))
        manifest.write_text(json.dumps({"schema": ops.MANIFEST_SCHEMA, "documents": [approval]}))
        proof_dir = self.root / "adjudication"
        proof_dir.mkdir()
        qwen_path, rapid_path = proof_dir / "qwen.json", proof_dir / "rapid.json"
        qwen_path.write_text(json.dumps(inputs["qwen"]))
        rapid_path.write_text(json.dumps(inputs["rapidocr"]))
        args = SimpleNamespace(manifest=manifest, doc_id="doc", page_no=2, reviewer="签署人",
                               checked_qwen_receipt=qwen_path, whole_page_ocr=rapid_path)
        current_state = {"base_projection_hash": approval["base_projection_hash"], "checked_old_units": inputs["old_units"]}
        with patch.object(service, "load_review_page", return_value=current_state) as load:
            prepared = ops._prepare_checked_text(args, connect, service)
            self.assertTrue(load.call_args.args[0].read_only)
        self.assertEqual(prepared["differences"], 1)
        self.assertTrue((folder / "adjudication-needed-r2.json").is_file())
        receipt = folder / "checked-text-r2.json"
        evidence = json.loads(receipt.read_text())
        self.assertEqual(evidence["adjudications"][0]["reviewer"], checked.OCR_AGENT)

        # The original proof lives in an authoring directory under storage.
        proof_file = proof_dir / "proof.json"
        crop_file = proof_dir / "crop.png"
        crop_file.write_bytes(png)
        proof = json.dumps([{"type": "wrong", "where": "第二段", "image_text": "邻段甲"}], ensure_ascii=False)
        proof_file.write_text(proof)
        evidence["page_proof"] = {"path": str(proof_file), "content": proof, "sha256": sha256_uri(proof),
                                  "image_sha256": page["render"]["image_sha256"]}
        evidence["page_adjudications"] = [{"span": [4, 7], "before": "邻段一", "text": "邻段甲", "proof_entry": 0,
                                           "basis": [{"bbox": inputs["old_units"][1]["bbox"], "crop": str(crop_file)}],
                                           "reviewer": "裁定人"}]
        evidence["line_adjudications"] = [{"id": "l0002", "action": "dismiss", "text": "", "reason": "原图为邻段甲",
                                           "basis": checked._line_reference(inputs["rapidocr"]["lines"], [2]),
                                           "reviewer": "裁定人", "proof_entry": 0}]
        receipt.write_text(json.dumps(evidence))

        def preflight(conn, document):
            self.assertTrue(conn.read_only)
            service._check_approval(document)
            return {"status": "ready"}

        with (patch.object(service, "_document"),
              patch.object(service, "_baseline", return_value=(approval["identity"], {"document_ir": ir}, None)),
              patch.object(service, "preflight_document", side_effect=preflight)):
            result = ops._confirm_checked_text(args, connect, service)
        self.assertEqual(result["status"], "confirmed")
        signed = ops.read_manifest(manifest.read_bytes())["documents"][0]
        signed_page = signed["pages"][0]
        self.assertEqual(signed_page["checked_text"]["page_proof"]["path"], "proof.json")
        self.assertEqual(signed_page["checked_text"]["page_adjudications"][0]["basis"][0]["crop"], "crop.png")
        self.assertEqual([row["text"] for row in signed_page["body_blocks"]], ["2mL", "邻段甲"])
        self.assertEqual([row["text"] for row in service._derive_ir(ir, signed)["blocks"]][:3], ["2mL", "邻段甲", "邻段二"])
        proof_dir.rename(self.root / "moved-adjudication")
        self.assertFalse(proof_file.exists())
        self.assertFalse(crop_file.exists())
        service._check_approval(signed)
        # Capture exactly the payload persisted by _write_repair without a DB.
        with patch.object(service, "execute") as store:
            service._write_repair(None, "repair", signed, {})
        payload = store.call_args.args[2][10]
        self.assertEqual(json.loads(payload), signed)
        # The package export discovers files recursively through this function;
        # import rewrites the same source prefixes. The old file is absent from both.
        self.assertEqual(list(kb_package.path_references({"repair_payload_json": payload}, [str(self.root)])), [])
        self.assertEqual(rewrite_path_prefixes(signed, {str(self.root): "/other-storage"}), signed)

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
                v2.freeze_checked_slice(ir, page)

        with (patch.object(ops, "_review_v2_page"), patch.object(service, "freeze_checked_slices", side_effect=freeze),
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

    def test_zero_write_checked_confirmation_leaves_manifest_unsigned(self):
        png, approval, ir = approval_fixture()
        manifest = self.root / "manifest.json"
        for page in approval["pages"]:
            folder = ops._page_folder(self.root, "doc", page["page_no"])
            folder.mkdir(parents=True)
            (folder / "original.png").write_bytes(png)
            (folder / "checked-text-r2.json").write_text(json.dumps(page.pop("checked_text")), encoding="utf-8")
            page.update(coverage=[], body_blocks=[], confirmed_by=None)
        manifest.write_text(json.dumps({"schema": ops.MANIFEST_SCHEMA, "documents": [approval]}), encoding="utf-8")
        unsigned = manifest.read_bytes()
        args = SimpleNamespace(manifest=manifest, doc_id="doc", reviewer="签署人")
        dependencies = {block["block_id"] for block in ir["blocks"]}
        with (patch.object(ops, "_review_v2_page"), patch.object(service, "_document"),
              patch.object(service, "_baseline", return_value=(approval["identity"], {"document_ir": ir}, None)),
              patch.object(v2, "supplement_dependencies", return_value=dependencies),
              patch.object(whole, "seal_approval") as seal, patch.object(service, "preflight_document") as preflight):
            outcome = ops._confirm_checked_text(args, connect, service)
        self.assertEqual(outcome, {"doc_id": "doc", "status": "no_writes", "write_count": 0})
        self.assertEqual(manifest.read_bytes(), unsigned)
        seal.assert_not_called()
        preflight.assert_not_called()

    def test_execute_zero_write_checked_approval_creates_no_request(self):
        png, approval, ir = approval_fixture()
        dependencies = {block["block_id"] for block in ir["blocks"]}
        with patch.object(v2, "supplement_dependencies", return_value=dependencies):
            for page in approval["pages"]:
                v2.partition_checked_page(ir, page)
                v2.freeze_checked_slice(ir, page)
            for page in approval["pages"]:
                self.seal(approval, page, png)
            approval["confirmation_hash"] = service.confirmation_hash(approval)
            self.assertEqual(service._derive_ir(ir, approval)["blocks"], ir["blocks"])
        with (connect() as conn, patch.object(service, "_document"),
              patch.object(service, "_check_current_source"), patch.object(service, "_get_repair", return_value=None),
              patch.object(service, "_prepare", return_value=(approval["identity"], {"document_ir": ir})),
              patch.object(conn, "commit", create=True), patch.object(conn, "rollback", create=True),
              patch.object(service, "_write_repair") as write,
              patch.object(service.requests, "create_ingest_request") as request,
              patch("app.services.canonical_ingest_service.run_canonical_ingest") as activate):
            outcome = service.execute_document(conn, approval)
        self.assertEqual((outcome["status"], outcome["write_count"]), ("no_writes", 0))
        write.assert_not_called()
        request.assert_not_called()
        activate.assert_not_called()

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
