"""Regression cases for the independent whole-page coverage and approval mode."""
from contextlib import nullcontext, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from app.services import document_page_repair_readings as readings
from app.services import document_page_repair_review as review
from app.services import document_page_repair_structure as structure
from app.services import document_page_repair_whole_page as whole
from app.services import document_page_text_repair_service as service
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from scripts.ops import repair_document_page_text as ops


class WholePageCoverageTests(unittest.TestCase):
    def setUp(self):
        self.lines = [{"text": "使用剂量不得超过 8 mg。", "bbox": [80, 100, 350, 125]},
                      {"text": "观察 0.5 小时后记录。", "bbox": [80, 150, 350, 175]}]
        self.layout = {"regions": [{"region_id": str(i), "bbox": row["bbox"]} for i, row in enumerate(self.lines)]}
        self.text = "使用剂量不得超过8mg。\n观察0.5小时后记录。"

    def test_missing_line_from_both_readers_remains_pending(self):
        report = whole.analyze(self.layout, self.lines, self.text.splitlines()[0], self.text.splitlines()[0])
        self.assertFalse(report["points"][0]["reasons"])
        self.assertIn("ocr_line_not_confirmed", report["points"][1]["reasons"])

    def test_critical_values_cannot_be_fuzzed_or_partially_matched(self):
        for changed in (self.text.replace("8mg", "9mg"), self.text.replace("8mg", "80mg"),
                        self.text.replace("8mg", "18mg"), self.text.replace("8mg", "8g"),
                        self.text.replace("0.5", "05"), self.text.replace("不得", "得")):
            with self.subTest(changed=changed):
                report = whole.analyze(self.layout, self.lines, changed, changed)
                self.assertTrue(any(point["reasons"] for point in report["points"]))

    def test_negation_inserted_outside_a_matching_span_is_pending(self):
        self.lines[0]["text"] = "服用该药8mg"
        changed = "不可服用该药8mg\n观察0.5小时后记录。"
        report = whole.analyze(self.layout, self.lines, changed, changed)
        self.assertIn("reader_critical_without_ocr", report["points"][0]["reasons"])

    def test_punctuation_and_spacing_pass_without_reader_coordinates(self):
        edited = "<!-- bbox 990,990,991,991 -->\n使用剂量，不得超过 ８ｍｇ！观察０．５小时后记录"
        report = whole.analyze(self.layout, self.lines, self.text, edited)
        self.assertTrue(all(not p["reasons"] for p in report["points"]))

    def test_one_agreed_occurrence_cannot_witness_two_ocr_lines(self):
        self.lines[1]["text"] = self.lines[0]["text"]
        paragraph = self.text.splitlines()[0]
        report = whole.analyze(self.layout, self.lines, paragraph, paragraph)
        self.assertEqual(sum(not p["reasons"] for p in report["points"]), 1)

    def test_ink_gap_between_lines_is_pending_even_when_text_agrees(self):
        self.layout["regions"].append({"region_id": "unknown", "bbox": [80, 129, 330, 147]})
        report = whole.analyze(self.layout, self.lines, self.text, self.text)
        self.assertEqual(report["uncovered_region_ids"], ["unknown"])
        self.assertIn("ink_without_witness", report["points"][-1]["reasons"])

    def test_original_ink_exposes_line_missing_from_all_three_readings(self):
        image = Image.new("RGB", (450, 450), "white")
        draw = ImageDraw.Draw(image)
        draw.text((30, 40), "visible paragraph", fill="black")
        draw.text((30, 85), "omitted paragraph", fill="black")
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        png = stream.getvalue()
        layout, _ = review.image_regions(png)
        first_band = [r["bbox"] for r in layout["regions"] if r["bbox"][3] < 160]
        omitted = [r["region_id"] for r in layout["regions"] if r["bbox"][1] >= 160]
        self.assertTrue(first_band)
        self.assertTrue(omitted)
        text = "visible paragraph"
        report = whole.analyze(layout, [{"bbox": review.union(first_band), "text": text}], text, text, png=png)
        self.assertFalse(report["points"][0]["reasons"])
        self.assertEqual(report["uncovered_region_ids"], omitted)

    def test_one_reader_difference_is_pending(self):
        changed = self.text.replace("记录", "留存")
        report = whole.analyze(self.layout, self.lines, self.text, changed)
        self.assertEqual(report["points"][1]["reasons"], ["readers_disagree"])

    def test_reader_only_edits_before_a_later_insertion_keep_both_spans(self):
        first = "甲\n" + self.text
        second = self.text + "\n禁用"
        report = whole.analyze(self.layout, self.lines, first, second)
        first_length = len(whole.normalized_text(first))
        second_length = len(whole.normalized_text(second))
        self.assertEqual([point["reasons"] for point in report["points"]], [
            [], ["reader_critical_without_ocr"],
            ["reader_difference_without_ocr"], ["reader_difference_without_ocr"],
        ])
        self.assertEqual(report["points"][1]["unwitnessed_critical"], {"second": ["禁用"]})
        deletion, insertion = report["points"][2:]
        self.assertEqual((deletion["first_span"], deletion["second_span"]), ([0, 1], [0, 0]))
        self.assertEqual((insertion["first_span"], insertion["second_span"]),
                         ([first_length, first_length], [second_length - 2, second_length]))

    def test_noncritical_fuzzy_match_preserves_agreed_reader_text(self):
        witness = "说明书应当妥善保存以便需要的时候可以查询并向使用者完整展示产品资料。"
        self.lines[0]["text"] = witness.replace("妥", "委")
        text = witness + "\n" + self.text.splitlines()[1]
        report = whole.analyze(self.layout, self.lines, text, text)
        self.assertFalse(report["points"][0]["reasons"])
        self.assertLess(report["points"][0]["similarity"], 1)
        self.assertIn("妥善", report["points"][0]["first"])

    def test_expected_limit_fuzzy_ocr_witness_can_miss_storage_condition(self):
        # Expected limitation of the 0.95 OCR witness threshold. The two readers
        # agree with each other, but their text can still change the meaning.
        original = "本品应当在室温条件下密封保存并置于儿童接触不到的地方"
        changed = original.replace("室温", "高温")
        report = whole.analyze(self.layout, [{**self.lines[0], "text": original}],
                               changed, changed)
        self.assertEqual(report["points"][0]["reasons"], [])
        self.assertEqual(report["points"][0]["similarity"], 0.9615)


def reader_receipts(render, first, second, models=("first", "second")):
    return [{**render, "requested_model": model, "operation": "read",
             "prompt_sha256": sha256_uri("prompt"),
             "responses": [{"part": "page", "viewport": [0, 0, 1000, 1000],
                            "input_image_sha256": render["image_sha256"], "http_status": 200,
                            "returned_model": model, "request_id": str(index), "finish_reason": "stop",
                            "output": text}]}
            for index, (model, text) in enumerate(zip(models, (first, second)))]


class WholePageSealingTests(unittest.TestCase):
    def test_each_returned_model_matches_its_request_and_actual_models_are_distinct(self):
        render = {"dpi": 300, "source_sha256": sha256_uri("pdf"), "page_no": 1,
                  "image_sha256": sha256_uri("image")}
        alias = "Qwen4-35B-A3B-NoThinking"
        actual = "Qwen/Qwen4-35B-A3B-FP8"
        for requested, returned, valid in (
            (("first", "second"), ("first", "second"), True),
            ((alias, "second"), (actual, "second"), True),
            (("request1", "request2"), ("other1", "other2"), False),
            (("first", "second"), ("second", "first"), False),
            ((alias, actual), (alias, actual), False),
            ((alias, actual), (actual, actual), False),
        ):
            with self.subTest(requested=requested, returned=returned):
                receipts = reader_receipts(render, "甲", "乙", requested)
                for record, model in zip(receipts, returned):
                    record["responses"][0]["returned_model"] = model
                if valid:
                    self.assertEqual(whole.validate_reader_receipts(receipts, render), ["甲", "乙"])
                else:
                    with self.assertRaisesRegex(review.ReviewError, "receipts_invalid"):
                        whole.validate_reader_receipts(receipts, render)

    def test_final_literal_preserves_semantic_symbols_in_body_cells_and_notes(self):
        image = Image.new("RGB", (300, 300), "white")
        ImageDraw.Draw(image).text((24, 38), "alpha", fill="black")
        png = review._png(image)
        layout, _ = review.image_regions(png)
        region, = layout["regions"]
        identity = {"source_sha256": sha256_uri("pdf")}
        render = {**identity, "page_no": 1, "image_sha256": layout["image_sha256"], "dpi": 300}
        task = review.review_task(identity, 1, layout)
        for kind, source, harmless, changed in (
            ("body", "每次服用1—2片", "每次服用 １—２ 片", "每次服用12片"),
            ("body", "每次服用1~2片", "每次服用 1 ~ 2 片", "每次服用12片"),
            ("body", "每次服用1-2片", "每次服用 1-2 片", "每次服用12片"),
            ("body", "偏差+2", "偏差 + 2", "偏差2"),
            ("body", "温度-2°C", "温度 -2 °C", "温度2°C"),
            ("table", "配制比1:2", "配制比 1：2", "配制比12"),
            ("table", "剂量8μg", "剂量 8 μg", "剂量8mg"),
            ("table", "CO₂与m²", "CO₂ 与 m²", "CO2与m2"),
            ("table_note", "* 仅限甲", "＊\u3000仅限甲", "仅限甲"),
        ):
            with self.subTest(kind=kind, original=source):
                raw = f"| {source} |" if kind == "table" else source
                records = reader_receipts(render, raw, raw)
                row = {"region_id": region["region_id"], "kind": kind, "column": "single",
                       "order": 1, "text": harmless, "association": "table", "target_id": "draft"}
                body = {"draft_id": "draft", "kind": "paragraph", "bbox": region["bbox"],
                        "region_ids": [region["region_id"]], "page_order_index": 0, "text": harmless}
                page = {"page_no": 1, "render": render, "image_layout": layout, "coverage": [row],
                        "confirmed_text": harmless if kind == "body" else "",
                        "body_blocks": [body] if kind == "body" else []}
                approval = {"identity": identity, "pages": [page]}
                ocr = [{"text": source, "bbox": region["bbox"]}]
                with patch.object(readings, "_save_record", return_value=sha256_uri("proof")) as save:
                    self.assertEqual(whole.seal_approval(task, page, records, approval=approval, png=png,
                                                        ocr_lines=ocr)["agreement"]["status"], "agree")
                    save.reset_mock()
                    if kind == "body":
                        body["text"] = page["confirmed_text"] = changed
                        with self.assertRaisesRegex(review.ReviewError, "body_not_independently_read"):
                            whole.seal_approval(task, page, records, approval=approval, png=png, ocr_lines=ocr)
                    row["text"] = changed
                    with self.assertRaisesRegex(review.ReviewError, "text_destination_unverified"):
                        whole.seal_approval(task, page, records, approval=approval, png=png, ocr_lines=ocr)
                    save.assert_not_called()

    def test_final_literal_checks_second_reader_even_when_ocr_alignment_agrees(self):
        image = Image.new("RGB", (300, 300), "white")
        ImageDraw.Draw(image).text((24, 38), "alpha", fill="black")
        png = review._png(image)
        layout, _ = review.image_regions(png)
        region, = layout["regions"]
        identity = {"source_sha256": sha256_uri("pdf")}
        render = {**identity, "page_no": 1, "image_sha256": layout["image_sha256"], "dpi": 300}
        source = "甲：乙"
        records = reader_receipts(render, source, "甲乙")
        page = {"page_no": 1, "render": render, "image_layout": layout, "coverage": [
            {"region_id": region["region_id"], "kind": "table_note", "column": "single",
             "order": 1, "text": source}]}
        with patch.object(readings, "_save_record") as save:
            with self.assertRaisesRegex(review.ReviewError, "text_destination_unverified"):
                whole.seal_approval(review.review_task(identity, 1, layout), page, records,
                                    approval={"identity": identity, "pages": [page]},
                                    png=png, ocr_lines=[{"text": source, "bbox": region["bbox"]}])
            save.assert_not_called()

    def test_new_table_requires_both_readers_to_support_every_slot(self):
        def cell(row, column, value, **spans):
            return {"row_index": row, "column_index": column, "text": value,
                    "rowspan": 1, "colspan": 1, **spans}

        reading = "| 甲 | 乙 |\n| --- | --- |\n|   | 丁 |"
        cells = [cell(1, 1, "甲"), cell(1, 2, "乙"), cell(2, 1, ""), cell(2, 2, "丁")]
        whole._check_new_table_grids([{"operation": "add_table", "cells": cells}], reading, reading)
        symbols = r"|A\|B|" + "\n|---|\n|-|"
        symbol_cells = [cell(1, 1, "A|B"), cell(2, 1, "-")]
        whole._check_new_table_grids([{"operation": "add_table", "cells": symbol_cells}], symbols, symbols)
        self.assertEqual(whole.reader_text(symbols), "A|B\n-")
        variants = (
            ("review colspan", "|甲|乙|", [cell(1, 1, "甲", colspan=2), cell(1, 3, "乙")]),
            ("rowspan", reading, [{**cells[0], "rowspan": 2}, *cells[1:]]),
            ("blank column", reading, [*cells, cell(1, 3, ""), cell(2, 3, "")]),
            ("wrong column", reading, [cells[0], {**cells[1], "column_index": 3}, *cells[2:]]),
            ("missing blank cell", reading, [*cells[:2], cells[3]]),
            ("transposed", reading,
             [{**row, "row_index": row["column_index"], "column_index": row["row_index"]} for row in cells]),
            ("duplicate cell", reading, [*cells, cells[2]]),
            ("missing preceding row", reading, [{**row, "row_index": row["row_index"] + 1} for row in cells]),
            ("changed ratio", "|1:2|", [cell(1, 1, "12")]),
        )
        for name, raw, changed in variants:
            with self.subTest(name=name):
                with self.assertRaisesRegex(review.ReviewError, "table_grid_unverified"):
                    whole._check_new_table_grids([{"operation": "add_table", "cells": changed}], raw, raw)
        with self.assertRaisesRegex(review.ReviewError, "table_grid_unverified"):
            whole._check_new_table_grids([{"operation": "add_table", "cells": cells}], reading,
                                         "| 甲 | 乙 |\n| 丁 |  |")


class WholePageCliTests(unittest.TestCase):
    def test_live_single_page_round_trip_uses_default_models_and_seals_destination(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(readings, "_root", return_value=root / "sealed"))
        self.enterContext(patch(
            "app.services.knowledge_source_projection_service._receipt_seal_secret", return_value=b"fixture-only"
        ))
        image = Image.new("RGB", (300, 300), "white")
        ImageDraw.Draw(image).text((24, 38), "alpha 8mg", fill="black")
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        png = stream.getvalue()
        layout, _ = review.image_regions(png)
        identity = {"doc_id": "fixture", "file_id": "source", "source_sha256": sha256_uri("pdf"),
                    "parse_run_id": "parse", "projection_id": "projection", "ir_hash": sha256_uri("ir")}
        render = {"dpi": 300, "source_sha256": identity["source_sha256"], "page_no": 1,
                  "image_sha256": sha256_uri(png)}
        text = "alpha 8mg"
        parts = ["alpha", "8mg"] if len(layout["regions"]) == 2 else [text]
        self.assertEqual(len(parts), len(layout["regions"]))
        ledger = [{"region_id": row["region_id"], "kind": "body", "column": "single", "order": i,
                   "target_id": "paragraph", "text": piece} for i, (row, piece) in enumerate(zip(layout["regions"], parts), 1)]
        box = review.union([row["bbox"] for row in layout["regions"]])
        page = {"page_no": 1, "render": render, "image_layout": layout, "source": "manual_transcription",
                "mode": "replace", "candidate_text": text, "candidate_sha256": sha256_uri(text),
                "confirmed_text": text, "coverage": ledger, "body_blocks": [{"draft_id": "paragraph", "kind": "paragraph",
                    "text": text, "region_ids": [row["region_id"] for row in ledger], "bbox": box, "page_order_index": 0}]}
        projection = sha256_uri("projection")
        approval = {"approval_version": review.VERSION, "identity": identity, "base_projection_hash": projection,
                    "pages": [page], "confirmation_hash": None}
        folder = root / "fixture" / "page-0001"
        folder.mkdir(parents=True)
        (folder / "original.png").write_bytes(png)
        (folder / "current.txt").write_text(text)
        (folder / "candidate.txt").write_text(text)
        (folder / "metadata.json").write_text(json.dumps({"identity": identity, "page_no": 1, "render": render,
            "base_projection_hash": projection, "image_layout_sha256": canonical_hash(layout),
            "current_sha256": sha256_uri(text), "candidate_sha256": sha256_uri(text),
            "current_units": {"tables": [{"table_id": "protected", "bbox": box}],
                              "table_cells": [{"table_id": "protected", "row_index": 1,
                                               "column_index": 1, "text": text}]}}))
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"schema": ops.MANIFEST_SCHEMA, "documents": [approval]}))
        sent = []
        provider = SimpleNamespace(api_base="http://localhost/v1", api_key="fixture-only")
        http_client = ops.httpx.Client

        def model_response(request):
            self.assertEqual(request.url.path, "/v1/chat/completions")
            payload = json.loads(request.content)
            sent.append(payload)
            model = ("Qwen/Qwen4-35B-A3B-FP8" if payload["model"] == "Qwen4-35B-A3B-NoThinking"
                     else payload["model"])
            return ops.httpx.Response(200, json={"model": model, "id": payload["model"],
                "choices": [{"finish_reason": "stop", "message": {"content": f"| {text} |"}}]})

        def client(*args, **kwargs):
            return http_client(*args, transport=ops.httpx.MockTransport(model_response), **kwargs)

        def validate_preflight(conn, signed):
            service._check_approval(signed)
            return {"status": "ready"}

        def settings():
            return type("Settings", (), {"vlm_ocr_timeout_seconds": 10})()

        def connection(fn, repeatable=True):
            return nullcontext(None)

        write_steps = []

        def operation(name, status):
            def run(conn, signed):
                service._check_approval(signed)
                write_steps.append(name)
                return {"status": status}
            return run

        with (patch.object(whole, "analyze", wraps=whole.analyze) as analyze,
              patch("app.services.llm_registry_service.resolve_provider_for_exact_task_route", return_value=provider),
              patch.object(ops.httpx, "Client", side_effect=client),
              patch.object(ops, "request_candidate", return_value={"status": "complete", "lines": [{"text": text, "bbox": box}]}),
              patch.object(ops, "adapter_connection", return_value=("http://localhost", "fixture")),
              patch("app.core.config.get_settings", side_effect=settings),
              patch("app.core.database.get_conn", side_effect=lambda: nullcontext(None)),
              patch.object(ops, "read_connection", side_effect=connection),
              patch.object(service, "preflight_document", side_effect=validate_preflight) as preflight,
              patch.object(service, "_document", return_value={"active_parse_run_id": "parse",
                                                               "active_retrieval_projection_id": "projection"}),
              patch.object(service, "_readback", return_value=({}, {}, {"projection_id": "projection"})) as readback,
              patch.object(service, "execute_document", side_effect=operation("execute", "activated")),
              patch.object(service, "verify_document", side_effect=operation("verify", "verified")),
              patch.object(service, "rollback_document", side_effect=operation("rollback", "rolled_back")),
              redirect_stdout(io.StringIO()) as output):
            exit_code = ops.main(["--read-whole-page", "--manifest", str(manifest), "--doc-id", "fixture", "--page-no", "1",
                                  "--output-dir", str(root / "audit"), "--reviewer", "fixture-reviewer", "--round-trip"])
        self.assertEqual(exit_code, 0, output.getvalue())
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([row["event"] for row in events],
                         ["read_whole_page", "execute", "verify", "rollback", "rollback_readback"])
        self.assertEqual(events[0]["status"], "confirmed")
        self.assertTrue(events[-1]["exact_receipt_equal"])
        self.assertEqual(write_steps, ["execute", "verify", "rollback"])
        self.assertEqual(readback.call_count, 2)
        self.assertEqual([payload["model"] for payload in sent], ["Qwen4-35B-A3B-NoThinking", "qwen3.6-35b-a3b"])
        self.assertEqual(sent[0]["messages"], sent[1]["messages"])
        self.assertEqual(len(sent[0]["messages"]), 1)
        preflight.assert_called_once()
        signed = json.loads(manifest.read_bytes())["documents"][0]
        service._check_approval(signed)
        for field in ("kind", "body", "confirmed_text", "confirmed_by", "replace_old_blocks", "identity",
                      "base_parse", "base_projection_hash", "approval_version"):
            with self.subTest(tampered=field):
                changed = deepcopy(signed)
                target = changed["pages"][0]
                if field == "kind":
                    target["body_blocks"][0]["kind"] = "heading"
                elif field in {"body", "confirmed_text"}:
                    target["confirmed_text"] = text.replace("8mg", "8 mg")
                    target["confirmed_sha256"] = sha256_uri(target["confirmed_text"])
                    if field == "body":
                        target["body_blocks"][0]["text"] = target["confirmed_text"]
                elif field == "confirmed_by":
                    target[field] = "different-reviewer"
                elif field == "replace_old_blocks":
                    target[field] = [{"block_id": "different"}]
                elif field == "identity":
                    changed["identity"]["file_id"] = "different-source"
                elif field == "base_parse":
                    changed["identity"]["parse_run_id"] = "different-parse"
                elif field == "approval_version":
                    changed[field] = "page_text_repair/v1"
                else:
                    changed[field] = sha256_uri("different-projection")
                changed["confirmation_hash"] = service.confirmation_hash(changed)
                conn = Mock()
                conn.execute.side_effect = AssertionError("tampered approval reached the database")
                operations = {
                    "execute": lambda: service.execute_document(conn, changed),
                    "activate": lambda: service.guard_page_text_activation(conn, {}, "parse", {}, {
                        "repair_payload_json": json.dumps(changed)}),
                    "rollback": lambda: service.rollback_document(conn, changed),
                }
                for name, operation in operations.items():
                    with self.subTest(operation=name):
                        conn.reset_mock()
                        with self.assertRaisesRegex(service.PageTextRepairError, "page_repair_whole_page_proof_changed"):
                            operation()
                        self.assertEqual(conn.mock_calls, [])
        signed["pages"][0]["coverage"][0]["text"] = "modified"
        signed["confirmation_hash"] = service.confirmation_hash(signed)
        with self.assertRaisesRegex(service.PageTextRepairError, "page_repair_whole_page_proof_changed"):
            service._check_approval(signed)
        self.assertEqual(analyze.call_count, 2)
        for call in analyze.call_args_list:
            self.assertEqual(call.kwargs.get("protected_table_boxes"), [box])

    def test_round_trip_rolls_back_if_repair_readback_fails(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "manifest.json"
        approval = {"identity": {"doc_id": "fixture", "parse_run_id": "parse", "projection_id": "projection"},
                    "pages": [{"page_no": 1}]}
        approval["confirmation_hash"] = service.confirmation_hash(approval)
        confirmation = {"doc_id": "fixture", "confirmation_hash": approval["confirmation_hash"]}
        path.write_text(json.dumps({"schema": ops.MANIFEST_SCHEMA, "documents": [approval]}))
        with (patch.object(ops, "read_manifest", side_effect=json.loads),
              patch.object(ops, "read_connection", side_effect=lambda _: nullcontext(None)),
              patch.object(service, "_document", return_value={"active_parse_run_id": "parse",
                                                               "active_retrieval_projection_id": "projection"}),
              patch.object(service, "_readback", return_value=({}, {}, {"projection_id": "projection"})),
              patch.object(service, "execute_document", return_value={"status": "activated"}),
              patch.object(service, "verify_document", return_value={"status": "pending"}),
              patch.object(service, "rollback_document", return_value={"status": "rolled_back"}) as rollback,
              redirect_stdout(io.StringIO()) as output):
            with self.assertRaisesRegex(ops.RunError, "page_repair_round_trip_readback_failed"):
                ops.run_round_trip(path, confirmation, lambda: nullcontext(None), service)
        rollback.assert_called_once_with(None, approval)
        self.assertTrue(json.loads(output.getvalue().splitlines()[-1])["exact_receipt_equal"])

    def test_whole_page_signs_and_applies_a_proven_structure_draft(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(readings, "_root", return_value=root))
        self.enterContext(patch(
            "app.services.knowledge_source_projection_service._receipt_seal_secret", return_value=b"fixture-only"
        ))
        image = Image.new("RGB", (300, 300), "white")
        draw = ImageDraw.Draw(image)
        draw.text((24, 38), "alpha", fill="black")
        draw.text((124, 38), "8mg", fill="black")
        png = review._png(image)
        layout, _ = review.image_regions(png)
        ordered = sorted(layout["regions"], key=lambda region: region["bbox"][0])
        self.assertEqual(len(ordered), 2)
        regions = {r["region_id"]: r for r in ordered}
        texts = ("alpha", "8mg")
        source = {"source_sha256": sha256_uri("pdf")}
        render = {**source, "page_no": 1, "image_sha256": layout["image_sha256"], "dpi": 300, "rotation": 0,
                  "width": 300, "height": 300, "cropbox": [0, 0, 72, 72], "page_rect": [0, 0, 72, 72],
                  "zoom": 300 / 72}
        coverage = [{"region_id": identifier, "kind": "table", "column": "single", "order": i,
                     "target_id": "draft-table", "association": "table", "text": text}
                    for i, (identifier, text) in enumerate(zip(regions, texts), 1)]
        cells = [{"row_index": 1, "column_index": i, "text": text, "region_ids": [identifier],
                  "bbox": regions[identifier]["bbox"], "rowspan": 1, "colspan": 1, "is_header": False}
                 for i, (identifier, text) in enumerate(zip(regions, texts), 1)]
        op = {"operation": "add_table", "draft_id": "draft-table", "association": "table",
              "page_order_index": 1, "region_ids": list(regions), "cells": cells,
              "bbox": review.union([r["bbox"] for r in ordered]), "region_sha256": canonical_hash(ordered)}
        op["draft_sha256"] = canonical_hash(op)
        page = {"page_no": 1, "render": render, "image_layout": layout, "coverage": coverage,
                "structure_operations": [op], "confirmed_text": "", "body_blocks": []}
        task = review.review_task(source, 1, layout)
        lines = [{"text": text, "bbox": r["bbox"]} for r, text in zip(ordered, texts)]
        raw = "| alpha | 8mg |"
        receipts = [{**source, "page_no": 1, "image_sha256": render["image_sha256"],
                     "requested_model": model, "operation": "read", "prompt_sha256": sha256_uri("prompt"),
                     "responses": [{"part": "page", "viewport": [0, 0, 1000, 1000],
                                    "input_image_sha256": render["image_sha256"], "http_status": 200,
                                    "returned_model": model, "request_id": model, "finish_reason": "stop",
                                    "output": raw}]} for model in ("first", "second")]
        approval = {"identity": source, "pages": [page]}
        page.update(whole.seal_approval(task, page, receipts, approval=approval, png=png, ocr_lines=lines))
        ledger, bound = review.check_page_review(source, page)
        ir = {}
        structure.apply_structure(ir, page, ledger, bound, service._coordinates(render), sha256_uri("repair"))
        self.assertEqual([cell["text"] for cell in ir["table_cells"]], list(texts))
        receipts[1]["responses"][0]["output"] = "| alpha8mg |"
        with self.assertRaisesRegex(review.ReviewError, "page_repair_whole_page_.*unverified"):
            whole.seal_approval(task, page, receipts, approval=approval, png=png, ocr_lines=lines)
