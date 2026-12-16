from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image, ImageDraw

from app.services import document_page_repair_review as review
from app.services import document_page_repair_readings as readings
from app.services import document_page_repair_structure as structure
from app.services import document_page_repair_v2 as v2
from app.services.document_page_repair_whole_page import _approval_binding
from app.services import document_page_text_repair_service as service
from app.services import document_retrieval_projection_service as projection
from app.services import source_qa_target_delivery as delivery
from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from scripts.ops import repair_document_page_text as ops

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "page_repair_v2"


def real_shape(case):
    return json.loads((FIXTURES / "real_shapes.json").read_bytes())[case]


def seal_structure(op, regions):
    op["bbox"] = review.union([regions[i]["bbox"] for i in op["region_ids"]])
    op["region_sha256"] = canonical_hash([regions[i] for i in op["region_ids"]])
    op["draft_sha256"] = canonical_hash({k: v for k, v in op.items() if k != "draft_sha256"})


class PageRepairV2Tests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(readings, "_root", return_value=self.root))
        self.enterContext(patch(
            "app.services.knowledge_source_projection_service._receipt_seal_secret", return_value=b"fixture-only"
        ))
        self.identity = {"doc_id": "doc", "file_id": "file", "source_sha256": sha256_uri("source"),
                         "parse_run_id": "parse", "projection_id": "projection", "ir_hash": sha256_uri("ir")}
        self.img = sha256_uri("image")
        self.render = {"image_sha256": self.img, "source_sha256": self.identity["source_sha256"],
                       "cropbox": [0, 0, 100, 100], "rotation": 0, "page_rect": [0, 0, 100, 100],
                       "zoom": 1, "width": 100, "height": 100}
        regions = [
            {"region_id": "left", "bbox": [50, 100, 400, 135], "crop_bbox": [30, 85, 426, 150],
             "crop_sha256": sha256_uri("left")},
            {"region_id": "right", "bbox": [550, 100, 900, 135], "crop_bbox": [531, 85, 928, 150],
             "crop_sha256": sha256_uri("right")},
        ]
        text = ["不得使用8mg", "观察0.5小时"]
        coverage = [{"region_id": r["region_id"], "text": t, "kind": "body", "column": r["region_id"],
                     "order": i, "target_id": r["region_id"]}
                    for i, (r, t) in enumerate(zip(regions, text), 1)]
        self.page = {
            "page_no": 1, "mode": "replace", "source": "manual_transcription", "confirmed_by": "test",
            "render": self.render, "candidate_text": "\n\n".join(text), "confirmed_text": "\n\n".join(text),
            "image_layout": {"version": review.COVERAGE_VERSION, "image_sha256": self.img, "regions": regions},
            "coverage": coverage, "body_blocks": [
                {"draft_id": r["region_id"], "kind": "paragraph", "text": t,
                 "region_ids": [r["region_id"]], "bbox": r["bbox"], "page_order_index": index}
                for index, (r, t) in enumerate(zip(regions, text), 1)],
            "replace_old_blocks": [],
        }
        self.approval = {"approval_version": review.VERSION, "base_projection_hash": sha256_uri("projection"),
                         "identity": self.identity, "pages": [self.page]}
        self.seal()

    def seal(self):
        # These tests exercise v2 derivation against an already validated proof.
        # Live whole-page witness validation is covered separately at the CLI.
        task = review.review_task(self.identity, self.page["page_no"], self.page["image_layout"])
        references = [sha256_uri(model) for model in ("first", "second")]
        self.page["reading_record_sha256s"] = references
        for field in ("candidate", "confirmed"):
            self.page[field + "_sha256"] = service.text_sha256(self.page[field + "_text"])
        binding = _approval_binding(task, self.page, self.approval)
        payload = canonical_json({**binding, "proof_sha256": sha256_uri("fixture coverage proof")})
        self.page["whole_page_record_sha256"] = readings._save_record({
            "version": readings.VERSION, "record_kind": "whole-page", "raw_output": payload,
            "output_sha256": sha256_uri(payload),
        })
        self.page["agreement"] = {
            "status": "agree", "task_sha256": canonical_hash(task), "reading_record_sha256s": references,
            "coverage_sha256": canonical_hash(self.page["coverage"]),
        }
        self.approval["confirmation_hash"] = service.confirmation_hash(self.approval)

    def test_identical_ocr_candidate_can_pass_two_readings_and_replace_old_full_body(self):
        before = {"block_id": "before", "page_no": 1, "block_kind": "text_segment",
                  "text": "不得使用8mmg", "page_order_index": 1}
        other = {"block_id": "other", "page_no": 2, "block_kind": "text_segment",
                 "text": "Unchanged", "page_order_index": 1}
        self.page["replace_old_blocks"] = [{
            "block_id": "before", "block_sha256": canonical_hash(before), "disposition": "ocr_error_confirmed",
            "region_ids": ["left"], "reason": "the original spells the unit mg",
        }]
        self.seal()
        service._check_approval(self.approval)
        result = service._derive_ir({"blocks": [before, other]}, self.approval)
        self.assertEqual([b["text"] for b in result["blocks"]], ["不得使用8mg", "观察0.5小时", "Unchanged"])
        self.assertEqual(result["blocks"][-1], other)
        self.assertEqual(len({b["block_id"] for b in result["blocks"]}), 3)

    def test_cut_absorbs_detached_strokes_and_preserves_target_and_neighbor_pixels(self):
        image = Image.new("RGB", (600, 400), "white")
        paint = ImageDraw.Draw(image)
        for x in range(44, 132, 8):
            paint.rectangle((x, 43 if x in {44, 124} else 51, x + 3, 61), fill="black")
            paint.rectangle((x, 64, x + 3, 74), fill="black")
        paint.rectangle((83, 44, 85, 46), fill="black")
        paint.line((180, 20, 180, 164), fill="black", width=2)
        png = review._png(image)

        with patch.object(review, "_inside_text_band", return_value=False):
            unmerged, _ = review.image_regions(png)
        layout, crops = review.image_regions(png)
        self.assertEqual(len(unmerged["regions"]) - len(layout["regions"]), 1)
        first, second = [r for r in layout["regions"] if r["ink_kind"] == "ink"]
        self.assertFalse(review.overlaps(first["bbox"], second["bbox"]))
        self.assertEqual(sum(r["ink_kind"] == "rule" for r in layout["regions"]), 1)
        self.assertTrue(all(any(r["ink_kind"] == part["ink_kind"] and review.contains(r["bbox"], part["bbox"])
                                for r in layout["regions"]) for part in unmerged["regions"]))

        first_png = crops[first["region_id"]]
        self.assertEqual(first["crop_sha256"], sha256_uri(first_png))
        marked = Image.open(io.BytesIO(first_png))
        origin_x, origin_y, _, bottom = review._image_bounds(image, first["crop_bbox"])
        left, top, right, target_bottom = review._image_bounds(image, first["bbox"])
        self.assertEqual(marked.crop((left - origin_x, top - origin_y, right - origin_x,
                                      target_bottom - origin_y)).tobytes(),
                         image.crop((left, top, right, target_bottom)).tobytes())
        self.assertLess(64, bottom)
        neighbor_pixel = marked.getpixel((44 - origin_x, 64 - origin_y))
        self.assertTrue(0 < neighbor_pixel[0] < neighbor_pixel[2] < 255)

    def test_v2_export_renders_higher_resolution_and_preflight_checks_frozen_crops(self):
        page_image = Image.new("RGB", (120, 160), "white")
        ImageDraw.Draw(page_image).text((10, 48), "Scanned page", fill="black")
        source = self.root / "scan.pdf"
        with fitz.open() as pdf:
            page = pdf.new_page(width=120, height=160)
            page.insert_image(page.rect, stream=review._png(page_image))
            pdf.save(source)
        identity = {**self.identity, "source_sha256": sha256_uri(source.read_bytes())}
        projection_hash = sha256_uri("projection")
        scan = {"identity": identity, "base_projection_hash": projection_hash, "pages": [1]}
        current = {"source_path": source, "base_projection_hash": projection_hash, "current_text": "",
                   "current_units": {"blocks": [], "table_cells": []}, "current_evidence": [],
                   "old_body_blocks": [], "table_cell_hashes": {}, "protected_supplement_ids": []}
        ocr_sizes = []

        def recognize(png):
            ocr_sizes.append(Image.open(io.BytesIO(png)).size)
            return {"status": "complete", "lines": []}

        package = self.root / "package"
        with (patch.object(ops, "read_connection", return_value=nullcontext(None)),
              patch.object(service, "load_review_page", return_value=current), redirect_stdout(io.StringIO())):
            approval = ops._export_v2(package, scan, {}, None, service, recognize)
        page, = approval["pages"]
        meta = json.loads((package / identity["doc_id"] / "page-0001" / "metadata.json").read_bytes())
        original = package / identity["doc_id"] / "page-0001" / "original.png"
        task = review.review_task(identity, 1, page["image_layout"])
        self.assertNotIn("image_review_dir", meta)
        self.assertEqual((task["version"], page["image_layout"]["version"]),
                         ("page_image_read/v2", "page_image_regions/v2"))
        self.assertEqual(page["render"]["dpi"], 300)
        with Image.open(original) as rendered:
            self.assertEqual(rendered.size, (500, 667))
        self.assertEqual(ocr_sizes, [(334, 445)])
        with service._open_pdf(source, identity["source_sha256"]) as pdf:
            self.assertEqual(set(service._check_render(pdf, identity, page, True)),
                             {region["region_id"] for region in task["regions"]})
            tampered = copy.deepcopy(page)
            tampered["image_layout"]["regions"][0]["crop_sha256"] = sha256_uri("altered")
            with self.assertRaisesRegex(service.PageTextRepairError, "image_layout_changed"):
                service._check_render(pdf, identity, tampered, True)

    def test_common_region_deletion_still_requires_image_coverage(self):
        self.page["coverage"].pop()
        self.page["body_blocks"].pop()
        self.seal()
        with self.assertRaisesRegex(service.PageTextRepairError, "image_coverage_incomplete"):
            service._check_approval(self.approval)

    def test_common_right_column_and_note_omissions_have_pixel_evidence(self):
        image = Image.new("RGB", (600, 800), "white")
        draw = ImageDraw.Draw(image)
        draw.text((40, 130), "Left side text", fill="black")
        draw.text((350, 130), "Right side text", fill="black")
        draw.text((350, 440), "Table 4 note 1", fill="black")
        png = io.BytesIO()
        image.save(png, format="PNG")
        layout, _ = review.image_regions(png.getvalue())
        for left in (True, False):
            with self.subTest(right_column=left):
                missing = {r["region_id"] for r in layout["regions"]
                           if r["bbox"][0] > 500 and (r["bbox"][1] < 300) == left}
                self.assertTrue(missing)
                witnesses = [{"bbox": r["bbox"], "text": r["region_id"]} for r in layout["regions"]
                             if r["region_id"] not in missing]
                result = review.compare_coverage(layout, witnesses, copy.deepcopy(witnesses))
                self.assertEqual(result["status"], "needs_image_review")
                self.assertEqual({row["region_id"] for row in result["reasons"]}, missing)

    def test_coverage_comparison_preserves_reading_order(self):
        layout = self.page["image_layout"]
        rows = [{"bbox": r["bbox"], "text": r["region_id"]} for r in layout["regions"]]
        self.assertEqual(review.compare_coverage(layout, rows, rows)["status"], "compared_consistent")
        result = review.compare_coverage(layout, rows, list(reversed(rows)))
        self.assertEqual(result["status"], "needs_image_review")
        self.assertIn({"reason": "reading_order_disagreement"}, result["reasons"])

    def test_duplicate_old_block_needs_a_separate_explanation(self):
        old = {"block_id": "original", "text": self.page["body_blocks"][0]["text"]}
        v2._check_old_body(self.page, [old], {}, {})
        with self.assertRaisesRegex(review.ReviewError, "old_block_review_required"):
            v2._check_old_body(self.page, [old, {**old, "block_id": "duplicated"}], {}, {})

    def test_non_target_position_and_structure_are_bound_to_evidence(self):
        original = {"page_no": 2, "page_order_index": 3, "chunk_kind": "table_row", "evidence_text": "同一正文",
                    "source_ref": {"table_id": "table", "cell_ids": ["cell1"], "bbox": [1, 2, 3, 4]}}
        changes = ({"page_order_index": 4}, {"source_ref": {**original["source_ref"], "bbox": [2, 2, 3, 4]}},
                   {"source_ref": {**original["source_ref"], "cell_ids": ["cell2"]}})
        fingerprint = service._unaffected_evidence_fingerprint
        for change in changes:
            self.assertNotEqual(fingerprint(original), fingerprint({**original, **change}))

    def test_d53_real_page_omissions_are_rejected(self):
        cases = (
            ("two_columns", [577, 431, 924, 440], lambda box: box[0] >= 550),
            ("table_note", [501, 218, 611, 229], lambda box: box == [501, 218, 611, 229]),
        )
        for name, anchor, omitted in cases:
            with self.subTest(page=name):
                png = (FIXTURES / f"{name}.png").read_bytes()
                layout, _ = review.image_regions(png)
                self.assertIn(anchor, [region["bbox"] for region in layout["regions"]])
                kept = [region for region in layout["regions"] if not omitted(region["bbox"])]
                removed_ids = {r["region_id"] for r in layout["regions"] if omitted(r["bbox"])}
                witnesses = [{"bbox": r["bbox"], "text": r["region_id"]} for r in kept]
                scan = review.compare_coverage(layout, witnesses, copy.deepcopy(witnesses))
                self.assertEqual(scan["status"], "needs_image_review")
                self.assertTrue(removed_ids <= {reason["region_id"] for reason in scan["reasons"]})

                page = {"page_no": 1, "image_layout": layout,
                        "render": {"image_sha256": layout["image_sha256"]},
                        "coverage": [{"region_id": r["region_id"]} for r in kept]}
                with self.assertRaisesRegex(review.ReviewError, "image_coverage_incomplete"):
                    review.check_page_review(self.identity, page)
                page["image_layout"] = {**layout, "regions": kept}
                with self.assertRaisesRegex(review.ReviewError, "image_layout_changed"):
                    review.check_rendered_layout(png, page)

    def test_nearly_empty_page_preserves_original_qr_footer(self):
        fixture = real_shape("loss")
        footer = fixture["footer"]
        page_no = fixture["page_no"]
        region = fixture["qr_region"]
        self.identity["source_sha256"] = fixture["render"]["source_sha256"]
        self.page.update(page_no=page_no, render=fixture["render"])
        layout = self.page["image_layout"]
        layout["image_sha256"] = fixture["render"]["image_sha256"]
        layout["regions"].append(region)
        # The new paragraphs occupy the slot immediately before and after the footer.
        self.page["body_blocks"][1]["page_order_index"] = 3
        row = {"region_id": region["region_id"], "text": "", "kind": "decoration",
               "column": "single", "order": 3, "target_id": "page-decoration", "reason": "二维码"}
        self.page["coverage"].append(row)
        self.seal()
        derived = service._derive_ir({"blocks": [footer]}, self.approval)
        self.assertEqual(derived["blocks"][1], footer)
        retrievable = {**footer, "source_boundary_reason": "accepted"}
        with self.assertRaisesRegex(service.PageTextRepairError, "protected_region_conflict"):
            service._derive_ir({"blocks": [retrievable]}, self.approval)

    def test_active_table_without_coordinate_tag_uses_provenance_or_ordered_cell_text(self):
        fixture = real_shape("kept_table")
        table, item = fixture["table"], fixture["table_item"]
        image = service._coordinates(fixture["render"])
        self.assertIsNone(structure.structure_box(table, 2, image, [], []))
        self.assertEqual(structure.structure_box(table, 2, image, [], [item]), item["bbox"])
        self.assertIsNone(structure.structure_box(table, 2, image, [], [{**item, "item_id": "other"}]))
        coverage, regions = {}, {}
        witnesses = fixture["witnesses"]
        first_package, approval_pack_expiry, last_package = (witnesses[i][0] for i in (1, 3, 4))
        approval, rest = approval_pack_expiry.split(" 烯", 1)
        package, expiry = ("烯" + rest).rsplit(" ", 1)
        pieces = [list(enumerate(witnesses[0][0].split(), 1)), [(3, first_package)],
                  [(1, witnesses[2][0])], [(2, approval), (3, package), (4, expiry)], [(3, last_package)]]
        for order, ((text, region), band) in enumerate(zip(witnesses, pieces), 2):
            key = region["region_id"]
            coverage[key] = {"kind": "table", "target_id": table["table_id"], "text": text,
                             "order": order, "association": "规格表", "table_cell_parts": [
                                 {"row_index": 1 if order == 2 else 2, "column_index": col, "text": value}
                                 for col, value in band]}
            regions[key] = region
        coverage.update(before={"order": 1, "target_id": "before", "kind": "body"},
                        after={"order": 20, "target_id": "after", "kind": "body"})
        blocks = [{"page_order_index": index, "region_ids": [key]} for index, key in ((13, "before"), (15, "after"))]
        page = {"page_no": 2, "body_blocks": blocks}
        cells = [{"text": text, "table_id": table["table_id"], "page_no": 2, "is_header": index < 4,
                  "row_index": index // 4 + 1, "column_index": index % 4 + 1}
                 for index, text in enumerate(fixture["cell_text"][:8])]
        ir = {"tables": [table], "table_cells": cells}
        self.assertEqual(v2._ordered_table_box(table, ir, page, coverage, regions),
                         review.union([r["bbox"] for r in regions.values()]))
        other_contents = copy.deepcopy(coverage)
        for index, text in ((2, "另一个规格"), (3, "国药准字 H00000000")):
            row = other_contents[witnesses[index][1]["region_id"]]
            row["table_cell_parts"][0]["text"] = text
            row["text"] = " ".join(part["text"] for part in row["table_cell_parts"])
        row = other_contents[witnesses[1][1]["region_id"]]
        row["text"] = row["table_cell_parts"][0]["text"] = cells[6]["text"]
        self.assertIsNone(v2._ordered_table_box(table, ir, page, other_contents, regions))
        misplaced = [{"page_order_index": 12, "region_ids": ["after"]}]
        self.assertIsNone(v2._ordered_table_box(table, ir, {**page, "body_blocks": misplaced}, coverage, regions))
        sibling = {**table, "table_id": "sibling"}
        ir["tables"].append(sibling)
        cells.extend([{**c, "table_id": "sibling"} for c in cells])
        self.assertIsNone(v2._ordered_table_box(table, ir, page, coverage, regions))

    def test_positioned_original_table_requires_double_read_of_active_cell_literal(self):
        fixture = real_shape("kept_table")
        table, source_item = fixture["table"], fixture["table_item"]
        text, region = fixture["witnesses"][2]
        self.identity["source_sha256"] = fixture["render"]["source_sha256"]
        self.page.update(page_no=2, render=fixture["render"])
        self.page["image_layout"].update(image_sha256=fixture["render"]["image_sha256"])
        self.page["image_layout"]["regions"].append(region)
        row = {"region_id": region["region_id"], "kind": "table", "target_id": table["table_id"],
               "order": 3, "column": "single", "association": "规格表", "text": text,
               "table_cell_parts": [{"row_index": 2, "column_index": 1, "text": text}]}
        self.page["coverage"].append(row)
        self.seal()
        cells = [{"text": value, "table_id": table["table_id"], "page_no": 2, "is_header": index < 4,
                  "row_index": index // 4 + 1, "column_index": index % 4 + 1}
                 for index, value in enumerate(fixture["cell_text"])]
        original = {"tables": [table], "table_cells": cells, "blocks": []}
        source = {"pages": [{"page_idx": 1, "items": [source_item]}]}
        self.assertEqual(service._derive_ir(original, self.approval, source)["table_cells"], cells)
        bad = copy.deepcopy(original)
        bad["table_cells"][4]["text"] = "100ml:葡萄糖5g与氯化钠9g"
        with self.assertRaisesRegex(service.PageTextRepairError, "active_table_requires_structure_repair"):
            service._derive_ir(bad, self.approval, source)

    def test_real_headerless_composition_table_uses_every_sealed_cell(self):
        fixture = real_shape("missing_table")
        regions = {r["region_id"]: r for r in fixture["regions"]}
        coverage = {r["region_id"]: r for r in fixture["coverage"]}
        shared_bands = json.loads((FIXTURES / "missing_table_cell_witnesses.json").read_bytes())
        for region_id, boxes in shared_bands.items():
            for part, box in zip(coverage[region_id]["table_cell_parts"], boxes, strict=True):
                part["bbox"] = box
        op = {"operation": "add_table", "draft_id": next(iter(coverage.values()))["target_id"],
              "region_ids": list(coverage), "association": next(iter(coverage.values()))["association"],
              "page_order_index": 2, "cells": fixture["cells"]}
        page = {**fixture, "structure_operations": [op], "agreement": {}}
        seal_structure(op, regions)
        ir = {}
        structure.apply_structure(ir, page, coverage, regions, service._coordinates(page["render"]), sha256_uri("repair"))
        table, = ir["tables"]
        self.assertEqual((table["row_count"], table["column_count"], table["header_rows_json"]), (10, 4, []))
        self.assertEqual(len(ir["table_cells"]), 40)
        self.assertEqual([cell["text"] for cell in ir["table_cells"][:4]], ["亮氨酸", "18.3mg", "异亮氨酸", "5.9mg"])
        for a, b in ((0, 1), (0, 4)):
            with self.subTest(swapped=(a, b)):
                cells = copy.deepcopy(op["cells"])
                cells[a]["bbox"], cells[b]["bbox"] = cells[b]["bbox"], cells[a]["bbox"]
                swapped = {**op, "cells": cells}
                seal_structure(swapped, regions)
                with self.assertRaisesRegex(review.ReviewError, "table_cell_(order_changed|invalid|witness_outside_cell)"):
                    structure.apply_structure({}, {**page, "structure_operations": [swapped]},
                                              coverage, regions, service._coordinates(page["render"]),
                                              sha256_uri("repair"))
        for bounds in (
            ([380, 375, 381, 389], [379, 375, 380, 389]),
            ([378, 375, 379, 389], [380, 375, 381, 389]),
        ):
            with self.subTest(narrowed=bounds):
                cells = copy.deepcopy(op["cells"])
                for cell, bbox in zip(cells[:2], bounds, strict=True):
                    cell["bbox"] = bbox
                narrowed = {**op, "cells": cells}
                seal_structure(narrowed, regions)
                with self.assertRaisesRegex(review.ReviewError, "table_cell_witness_outside_cell"):
                    structure.apply_structure({}, {**page, "structure_operations": [narrowed]}, coverage,
                                              regions, service._coordinates(page["render"]), sha256_uri("repair"))
        missing_witness = copy.deepcopy(coverage)
        missing_witness["r0045"]["table_cell_parts"][0].pop("bbox")
        with self.assertRaisesRegex(review.ReviewError, "table_cell_witness_required"):
            structure.apply_structure({}, page, missing_witness, regions, service._coordinates(page["render"]),
                                      sha256_uri("repair"))
        op["cells"][0]["is_header"] = True
        seal_structure(op, regions)
        with self.assertRaisesRegex(review.ReviewError, "table_cell_invalid"):
            structure.apply_structure({}, page, coverage, regions, service._coordinates(page["render"]), sha256_uri("repair"))
        op["cells"][0]["is_header"] = False
        op["cells"][1]["text"] = "183mg"
        seal_structure(op, regions)
        with self.assertRaisesRegex(review.ReviewError, "table_cell_invalid"):
            structure.apply_structure({}, page, coverage, regions, service._coordinates(page["render"]), sha256_uri("repair"))

    def test_real_footnote_reassigns_only_proved_markers_and_keeps_cell_ids(self):
        fixture = real_shape("footnote")
        regions = {key: witness["region"] for key, witness in fixture["witnesses"].items()}
        operations, coverage, source_items = [], {}, []
        ir = {"tables": [], "table_cells": []}
        for name, note_id, cell_region, marker, association in (
            ("left", "r0085", "r0201", "1", "表1"), ("right", "r0086", "r0028", "2", "右栏续表"),
        ):
            table, cell = fixture[name]["table"], fixture[name]["cell"]
            ir["tables"].append(table)
            ir["table_cells"].append(cell)
            source_items.append({"item_id": table["source_item_ids"][0], "type": "table", "bbox": table["bbox"]})
            coords = [[cell["row_index"], cell["column_index"]]]
            op = {"operation": "table_footnote", "draft_id": name, "region_ids": [note_id], "table_id": table["table_id"],
                  "old_sha256": canonical_hash(table), "old_cells_sha256": canonical_hash([cell]),
                  "association": association, "note_scope": "cells", "marker": marker, "cells": coords,
                  "cell_marker_regions": [cell_region]}
            if name == "left":
                source = fixture["right"]["table"]
                op["move_note_from"] = {"table_id": source["table_id"], "footnote_index": 1,
                                        "old_sha256": canonical_hash(source)}
            seal_structure(op, regions)
            operations.append(op)
            coverage[note_id] = {"kind": "table_note", "target_id": name, "text": fixture["witnesses"][note_id]["text"],
                                 "association": association, "note_scope": "cells", "marker": marker, "cells": coords, "order": 4}
            coverage[cell_region] = {"kind": "table", "target_id": table["table_id"], "association": association,
                                     "cell_marker_at": coords[0], "text": fixture["witnesses"][cell_region]["text"], "order": 2}
        page = {"page_no": 1, "render": fixture["render"], "structure_operations": operations, "agreement": {}}
        image = service._coordinates(page["render"])
        wrong = copy.deepcopy(page)
        wrong["structure_operations"][0].pop("move_note_from")
        seal_structure(wrong["structure_operations"][0], regions)
        with self.assertRaisesRegex(review.ReviewError, "structure_wrong_table"):
            structure.apply_structure(copy.deepcopy(ir), wrong, coverage, regions, image, sha256_uri("repair"), source_items)
        bad_coverage = copy.deepcopy(coverage)
        bad_coverage["r0028"]["text"] = "18.2mg"
        with self.assertRaisesRegex(review.ReviewError, "table_note_scope_changed"):
            structure.apply_structure(copy.deepcopy(ir), page, bad_coverage, regions, image, sha256_uri("repair"), source_items)
        positioned = copy.deepcopy(ir)
        positioned["table_cells"][1].update(bbox=[530, 235, 600, 248], bbox_space="mineru_normalized_1000")
        wrong = copy.deepcopy(page)
        right_op = wrong["structure_operations"][1]
        right_op["old_cells_sha256"] = canonical_hash(positioned["table_cells"][1:])
        seal_structure(right_op, regions)
        with self.assertRaisesRegex(review.ReviewError, "table_note_scope_changed"):
            structure.apply_structure(positioned, wrong, coverage, regions, image, sha256_uri("repair"), source_items)
        for name, bbox, passes in (
            ("grazes", [820, 252, 880, 268], False),
            ("spans neighbor", [820, 252, 925, 268], False),
            ("rounding", [880, 253, 965, 267], True),
        ):
            with self.subTest(name=name):
                positioned = copy.deepcopy(ir)
                positioned["table_cells"][1].update(bbox=bbox, bbox_space="mineru_normalized_1000")
                changed = copy.deepcopy(page)
                operation = changed["structure_operations"][1]
                operation["old_cells_sha256"] = canonical_hash(positioned["table_cells"][1:])
                seal_structure(operation, regions)
                if passes:
                    structure.apply_structure(positioned, changed, coverage, regions, image,
                                              sha256_uri("repair"), source_items)
                    self.assertIn("⁽²⁾", positioned["table_cells"][1]["text"])
                else:
                    with self.assertRaisesRegex(review.ReviewError, "table_note_scope_changed"):
                        structure.apply_structure(positioned, changed, coverage, regions, image,
                                                  sha256_uri("repair"), source_items)
        original_ids = [cell["cell_id"] for cell in ir["table_cells"]]
        structure.apply_structure(ir, page, coverage, regions, image, sha256_uri("repair"), source_items)
        self.assertEqual([cell["cell_id"] for cell in ir["table_cells"]], original_ids)
        self.assertIn("低钙血症⁽¹⁾;低钾血症", ir["table_cells"][0]["text"])
        self.assertTrue(review.literal(ir["table_cells"][1]["text"]).endswith("肌肉痉挛⁽²⁾"))
        for table, cell, note_id in zip(ir["tables"], ir["table_cells"], ("r0085", "r0086")):
            self.assertEqual(table["footnote"], [coverage[note_id]["text"]])
            self.assertEqual(table["reviewed_table_notes"]["1"]["cell_ids"], [cell["cell_id"]])

    def test_real_page_preserves_figure_asset_pointer_with_its_witnessed_owner(self):
        fixture = real_shape("footnote")
        figure, asset, region = (fixture[key] for key in ("figure", "figure_block", "figure_region"))
        self.identity["source_sha256"] = fixture["render"]["source_sha256"]
        self.page["render"] = fixture["render"]
        layout = self.page["image_layout"]
        layout["image_sha256"] = fixture["render"]["image_sha256"]
        layout["regions"].append(region)
        row = {"region_id": region["region_id"], "text": "OCF₂H", "kind": "figure",
               "column": "left", "order": 3, "target_id": figure["figure_id"], "association": "化学结构式"}
        self.page["coverage"].append(row)
        self.seal()
        baseline = {"blocks": [asset], "figures": [figure]}
        derived = service._derive_ir(baseline, self.approval)
        self.assertEqual(derived["figures"], [figure])
        self.assertEqual(derived["blocks"][-1], asset)
        with self.assertRaisesRegex(service.PageTextRepairError, "protected_region_unaccounted"):
            service._derive_ir({**baseline, "figures": [{**figure, "source_block_id": "unrelated"}]}, self.approval)

    def test_real_note_and_following_heading_are_distinct_in_original_pixels(self):
        fixture = real_shape("footnote")
        note, heading = (fixture["rounded_neighbor"][key] for key in ("r0086", "r0088"))
        pixels = fixture["original_pixel_bounds"]
        self.assertTrue(review.regions_overlap(note, heading, {}))
        self.assertFalse(review.regions_overlap(note, heading, pixels))
        overlapping_pixels = {**pixels, "r0088": [525, 537, 556, 548]}
        self.assertTrue(review.regions_overlap(note, heading, overlapping_pixels))

    def test_marked_note_cannot_be_promoted_from_first_row_to_whole_table(self):
        cells = [{"cell_id": "a", "row_index": 1, "column_index": 1, "text": "甲*"},
                 {"cell_id": "b", "row_index": 2, "column_index": 1, "text": "乙"}]
        rows = [{"row_index": n, "cell_ids": [cell["cell_id"]]} for n, cell in enumerate(cells, 1)]
        all_cells = {cell["cell_id"]: cell for cell in cells}
        whole_table = {"note_scope": "table", "marker": None, "cells": []}
        for marker_text in ("* 仅限甲", "注：* 仅限甲", "＊ 仅限甲"):
            with self.subTest(note=marker_text):
                with self.assertRaisesRegex(review.ReviewError, "table_note_scope_changed"):
                    structure._table_footnote({}, cells, whole_table, marker_text, [whole_table], {})
        cell_scope = {"note_scope": "cells", "marker": "*", "cells": [[1, 1]]}
        table = {}
        structure._table_footnote(table, cells, cell_scope, "* 仅限甲", [cell_scope], {})
        structure._table_footnote(table, cells, whole_table, "全部行适用", [whole_table], {})
        notes = [projection._table_footnotes_for_row(table, row, all_cells) for row in rows]
        self.assertEqual(notes, [([(1, "* 仅限甲")], [(2, "全部行适用")]), ([], [(2, "全部行适用")])])

    def test_reviewed_note_follows_merged_origin_and_signed_index(self):
        table = {"table_id": "table", "footnote": ["*注"],
                 "reviewed_table_notes": {"1": {"scope": "cells", "marker": "*", "cell_ids": ["a"]}},
                 "slot_map": [{"row_index": 2, "column_index": 1, "cell_value_state": "merged_inherited",
                               "origin_cell_id": "a"}]}
        cells = {("table", cell): {"text": "结果"} for cell in "abc"}
        binding = {"linked_footnote_indices": [1], "display": {"linked_footnotes": ["*注"]}}
        for row_index, cell, linked in ((2, "b", True), (3, "c", False)):
            row = {"row_index": row_index, "cell_ids": [cell], "row_id": f"row-{row_index}"}
            unit = {"structural_ref": {"table_id": "table", "row_id": row["row_id"],
                                       "table_context_binding": binding}}
            with self.subTest(row=row_index):
                result, _ = projection._table_footnotes_for_row(table, row, {key[1]: value for key, value in cells.items()})
                self.assertEqual(result, [(1, "*注")] if linked else [])
                tables, rows = {"table": table}, {("table", row["row_id"]): row}
                self.assertEqual(delivery._table_footnotes(unit, tables, rows, cells), {1: "*"} if linked else {})
                unit["structural_ref"]["table_context_binding"] = {}
                self.assertEqual(delivery._table_footnotes(unit, tables, rows, cells), {})

    def test_explicit_printed_markers_preserve_exact_identity(self):
        for text, marker in (("关系*", "*"), ("剂量†", "†"), ("条目ᵃ", "a"), ("条目<sup>a</sup>", "a"),
                             ("条目①", "①"), ("条目⁽²⁾", "2"), ("肌肉痉挛 ${12}", None)):
            with self.subTest(text=text):
                self.assertEqual(structure._cell_markers(text), {marker} if marker else set())
        self.assertEqual(structure._cell_markers("标记 ${12} $^{12}$"), {"12"})
        self.assertEqual(structure._cell_markers("18.3mg 2 4a"), set())

    def test_native_columns_follow_reading_order_and_ignore_hidden_line(self):
        with fitz.open() as pdf:
            page = pdf.new_page(width=600, height=800)
            for index in range(3):
                page.insert_text((40, 100 + index * 30), f"Left body paragraph {index}")
                page.insert_text((330, 101 + index * 30), f"Right body paragraph {index}")
            page.insert_text((40, 260), "Hidden OCR", render_mode=3)
            result = review.native_lines(pdf, 1)
            self.assertEqual([line["column"] for line in result["lines"]], ["left"] * 3 + ["right"] * 3)
            self.assertFalse(any("Hidden" in line["text"] for line in result["lines"]))
            self.assertEqual(result["mode"], "mixed")


if __name__ == "__main__":
    unittest.main()
