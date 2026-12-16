"""Frozen input shapes for partial PDF OCR evidence and answer coverage."""
from __future__ import annotations

import unittest
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.core.database import fetch_one
from app.services import document_retrieval_projection_service as projection
from app.services import document_source_reading_service as reading
from app.services import source_qa_service as qa
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_ocr_quality import EXCLUDED_PAGES, filter_ir_for_ocr_quality
from app.services.document_retrieval_gateway import AuthorizationContext, CanonicalDocumentScope
from app.services.document_structure_annotation_service import build_document_structure_annotation

from backend.tests.unit.test_document_table_continuation_projection import fixture, table


def sample():
    ir = fixture()
    ir["source_file_sha256"] = "sha256:" + "a" * 64
    ir["tables"][0]["caption"] = ["表 3 错误识别标题"]
    table(ir, "next", 6, 4, ["续表 3"], data=[("转速", "80"), ("尺寸", "90")])
    for cell in ir["table_cells"]:
        cell["page_no"] = 3 if cell["table_id"] == "base" else 4
    table(ir, "inseparable", 7, 4, ["不可判定归属的跨页表"], data=[("混合值", "示例")])["page_numbers"] = [3, 4]
    for cell in ir["table_cells"]:
        cell.setdefault("page_no", 4)
    text = "此段原文已在清晰页面逐字核实。"
    boundary = {"page_no": 4, "status": "verified", "repair_contract_version": "source_fragment_repair/v2",
                "repair_kind": "page_continuation", "source_file_sha256": ir["source_file_sha256"],
                "parser_text_hash": sha256_uri(text)}
    ir["blocks"] = [
        dict(block_id="bad", page_no=3, page_order_index=1, order_index=1, text="错识识别正文" * 20, block_kind="paragraph"),
        dict(block_id="unsplit", page_no=4, page_order_index=2, order_index=2, text="原页无法拆清的跨页段落",
             source_ref={"source_item_page_no": 3}, block_kind="paragraph"),
        dict(block_id="good", page_no=4, page_order_index=3, order_index=3, text=text,
             source_boundary_status="verified", source_boundary_receipt=boundary,
             source_ref={"source_item_page_no": 3, "page_no": 4, "source_boundary_receipt": boundary}, block_kind="paragraph"),
    ]
    ir["ir_hash"] = canonical_hash(ir)
    return ir


def build(ir, pages):
    annotation = build_document_structure_annotation(ir, source_document_id="doc-equipment",
        parse_run_id=ir["parse_run_id"], annotation_id="annotation-equipment")
    result = projection.build_document_retrieval_projection_v3(ir, annotation, source_document_id="doc-equipment",
        parse_run_id=ir["parse_run_id"], projection_id="projection-equipment",
        embedding_identity={"model": "offline", "revision": "fixture", "dimension": 8},
        ocr_excluded_pages=pages)
    return projection.validate_document_retrieval_projection_v3(result, document_ir=ir, structure_annotation=annotation)


def chapter_ir(first, second, third=None):
    ir = {**fixture(), "tables": [], "table_rows": [], "table_cells": []}
    ir["blocks"] = [
        dict(block_id=f"b{page}", page_no=page, order_index=page, page_order_index=1,
             text=text, block_kind="paragraph", role_hint="body")
        for page, text in enumerate([first, second, third], 1) if text
    ]
    ir["ir_hash"] = canonical_hash(ir)
    return ir


def receipt(page=2):
    return {"outcome": "partial", "hits": [{"page": page, "reason": "repeat_loop", "source_id": f"b{page}"}]}


class OcrPartialEvidenceTests(unittest.TestCase):
    def test_only_confirmed_text_is_searchable_on_an_ocr_excluded_page(self):
        from app.services.document_ocr_quality import check_document_ir, unreliable_pages
        from app.services.text_supplement_contract import apply_operations
        from backend.tests.unit.test_text_supplement import operation, range_for

        wrong = "含有待改的词"
        approved = "人工逐字确认的完整句子。"
        ir = chapter_ir(f"未经确认的前文。{wrong}未经确认的后文。", "另一页正文。")
        ir.update(tables=[], table_rows=[], table_cells=[], parser_sources=["mineru_table_first"])
        ir["blocks"][0]["source_ref"] = {"source_type": "mineru_document_block"}
        ir["blocks"].append(dict(ir["blocks"][0], block_id="repeat", order_index=2,
                                 page_order_index=2, text="异常循环片段" * 30))
        start = ir["blocks"][0]["text"].index(wrong)
        edit = operation(ir, text=approved, kind="correct_text")
        edit.update(anchor=None, ranges=[range_for(ir, "b1", start, start + len(wrong))],
                    source_bbox=[1, 1, 100, 100])
        confirmation = edit["confirmation_receipt"]
        confirmation["receipt_hash"] = canonical_hash(confirmation)
        repaired = apply_operations(ir, [edit])
        repaired["ir_hash"] = canonical_hash(repaired)
        pages = unreliable_pages(check_document_ir(repaired, is_pdf=True))
        self.assertEqual(pages, [1])
        result = build(repaired, pages)
        self.assertEqual(result["chunk_policy"][EXCLUDED_PAGES], [1])
        self.assertEqual([c["evidence_text"] for c in result["chunks"] if c["page_no"] == 1], [approved])
        view = filter_ir_for_ocr_quality(repaired, pages)
        projection.validate_document_retrieval_projection_v3(result, document_ir=view)
        admitted = next(c for c in result["chunks"] if c["page_no"] == 1)
        self.assertEqual(projection.rebuild_v3_evidence_text(view, admitted), approved)
        self.assertEqual(admitted["source_ref"]["bbox"], edit["source_bbox"])

        forged = deepcopy(result)
        next(c for c in forged["chunks"] if c["page_no"] == 1)["source_ref"]["block_id"] = "repeat"
        forged["projection_hash"] = canonical_hash(projection._projection_v3_hash_payload(forged))
        with self.assertRaisesRegex(projection.ProjectionV3Error, "projection_excluded_page_membership"):
            projection.validate_document_retrieval_projection_v3(forged, document_ir=view)

    def test_reference_attachment_filters_before_model_receives_text_and_refs(self):
        from app.services.material_blocks import supplements as sup

        ir = chapter_ir("第 1 页干净正文。", "第 2 页严重失真。")
        file = dict(file_id="file", file_sha256="sha")
        for excluded in (False, True):
            with (
                self.subTest(excluded=excluded),
                patch.object(sup, "fetch_one", side_effect=[None, {"active_parse_run_id": ir["parse_run_id"]},
                    {**file, "source_file_id": "file", "source_file_sha256": "sha",
                     "document_ir_hash": ir["ir_hash"], "ocr_quality_json": receipt() if excluded else None}]),
                patch.object(sup, "fetch_all", return_value=[]),
            ):
                location = sup.parse_location(None, file)
                frozen = {**file, "role": "reference", "location": {"kind": "pdf", **location},
                          "original_name": "设备操作手册.pdf"}
                with (patch.object(sup, "host_user"), patch.object(sup, "revalidate", return_value=(file, Path("fixture.pdf"))),
                      patch("app.services.document_ir_repository_service.load_document_ir", return_value={"document_ir": ir})):
                    packet = sup.model_packet(sup.read_page(None, "run", frozen))
                self.assertEqual(["第 1 页干净正文。"] + ([] if excluded else ["第 2 页严重失真。"]),
                                 [item["text"] for item in packet["items"]])
                self.assertTrue(all(item["source_ref"].startswith("sup_") for item in packet["items"]))
                self.assertEqual("partial" if excluded else "complete", packet["status"])
                self.assertEqual([[2]] if excluded else [], [gap["pages"] for gap in packet["gaps"]])

    def test_targeted_scope_and_extractor_inputs_exclude_body_and_parent(self):
        from app.services import document_distillation_ir_service as ir_engine
        from app.services import document_distillation_scope as scopes
        from app.services import document_targeted_derivation_service as targeted
        from app.services.document_distillation_pipeline import _hydrate_targeted_unit

        ir = chapter_ir("推荐意见1：第 1 页可核实的步骤。", "临床问题2：失真标题。\n推荐意见2：第 2 页严重失真正文。",
                        "推荐意见3：另一条可核实的步骤。")
        raw_packet, raw_structure = scopes.build_structure_artifacts(ir_engine.build_scope_source_packet(ir))
        for excluded in (False, True):
            bundle = dict(document_ir=ir, structural_packet=raw_packet, structure_map=raw_structure,
                          ocr_quality=receipt() if excluded else None)
            with (self.subTest(excluded=excluded),
                  patch("app.services.document_ir_repository_service.load_document_ir", return_value=bundle)):
                _, _, packet, structure = targeted._source_artifacts("source", conn=object(), parse_run_id=ir["parse_run_id"])
                selected = [n["structure_node_id"] for n in structure["nodes"] if n["eligible_for_distillation"]]
                scope = scopes.build_scope_contract(structure, {"mode": "selected", "selected_structure_node_ids": selected},
                    confirmed_by="u", confirmed_at="now")
                units = scopes.build_structure_units({}, packet, structure, scope)
                blocks = {b["block_id"]: b for b in packet["blocks"]}
                hydrated = [_hydrate_targeted_unit(unit, blocks) for unit in units]
                quotes = [f["quote_text"] for unit in hydrated for f in unit["evidence_fragments"]]
                context = [blocks[b]["text"] for unit in units for b in unit["context_block_ids"]]
                self.assertTrue(any("第 1 页可核实" in q for q in quotes))
                self.assertEqual(not excluded, any("第 2 页严重失真" in q for q in quotes))
                self.assertEqual(not excluded, any("失真标题" in text for text in context))
                self.assertTrue(all(f["evidence_span_id"].startswith("espan_")
                                    for unit in hydrated for f in unit["evidence_fragments"]))

    def test_section_crossing_excluded_page_is_partial_but_same_page_stays_ready(self):
        from app.services.packet_classification_reader import locate

        for closing in ("", "\n【药理毒理】", "\n【药理毒理】下一章节。"):
            with self.subTest(closing=closing):
                ir = chapter_ir("【成份】第一页可核实正文。" + closing,
                                "【注意事项】严重失真。", "注意事项续文。\n【药代动力学】下一章节。")
                result = build(ir, [2])
                live = dict(doc_id="doc-equipment", active_parse_run_id=ir["parse_run_id"],
                            active_retrieval_projection_id=result["projection_id"])
                chunks = [{**c, "text": c["evidence_text"]} for c in result["chunks"]]
                sections, breaks = locate(chunks, live, ["成份"], document_ir=filter_ir_for_ocr_quality(ir, [2]))
                section, = sections
                self.assertEqual("ready" if closing else "partial", section["state"])
                self.assertEqual({1}, {f["page_no"] for f in section["fragments"]})
                self.assertEqual(None if closing else [2], section.get("excluded_page_numbers"))
                self.assertEqual([2], breaks[0]["excluded_page_numbers"])

    def test_classification_preparation_reads_confirmed_card_without_joining_across_excluded_pages(self):
        from app.services import document_identity_extractor as identity_extractor
        from app.services import document_retrieval_gateway as gateway
        from app.services import packet_classification_reader as fallback
        from app.services import packet_classification_sources as sources
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        from app.services.material_blocks import label_catalog as cards
        from backend.tests.unit.test_label_catalog import document

        body = "第一页可核实正文。"
        continuation = "注意事项续文。"
        for closing in ("", "\n【药理毒理】", "\n【药理毒理】下一章节。"):
            with self.subTest(closing=closing):
                ir = chapter_ir("【成份】" + body + closing, "【注意事项】严重失真。",
                                continuation + "\n【药代动力学】下一章节。")
                result = build(ir, [2])
                doc, live, _ = document(key="doc-equipment")
                live.update(active_parse_run_id=ir["parse_run_id"],
                            active_retrieval_projection_id=result["projection_id"],
                            active_projection_hash=result["projection_hash"])
                chunks = [{**c, "text": c["evidence_text"], "kb_chunk_id": c["chunk_id"]} for c in result["chunks"]]
                # A confirmed card with a matching snapshot may predate the page-gap fix.
                card = doc["card"]
                card["source_snapshot"] = identity_extractor.snapshot(live)
                card["sections"] = identity_extractor._locate_sections(live, chunks)
                doc.update(card_hash=identity_extractor.digest(card), source_snapshot=card["source_snapshot"])
                exact = CanonicalDocumentScope(doc["doc_id"], ir["parse_run_id"], result["projection_id"])
                scope = SimpleNamespace(canonical_scopes=[exact], authoritative_doc_title=lambda _: "合成说明书")
                registry = HostReceiptRegistry(request_id="ocr-section", run_id="run", scope=SCOPE_SKILL_KB)
                registry.windowed_delivery = True
                host = SimpleNamespace(run_id="run", item_input=SimpleNamespace(
                    conn=Mock(), context={"user_id": "actor"}, registry=registry))
                identity = dict(purpose="target", gap_codes=[], rows=[dict(row_id="row", raw_fields={
                    "name": "某药口服溶液", "manufacturer": "甲厂", "specification": "5mg"})], source_lookup=dict(
                    tool_name="read_drug_label", sections=["成份"], field_bindings={"name": "name"}))
                tool_scope = dict(documents=[doc], preferences={}, hospital_id=None, catalog_complete=True,
                                  transition={}, preferences_revision=0)

                def fetch(conn, sql, params):
                    if "FOR SHARE OF d" in sql:
                        self.assertEqual((doc["doc_id"],), params)
                        return dict(live)
                    if "FROM files WHERE" in sql:
                        return {"file_sha256": live["file_sha256"]}
                    self.assertIn("SELECT ocr_quality_json FROM document_parse_runs", sql)
                    self.assertEqual((ir["parse_run_id"], doc["doc_id"]), params)
                    return {"ocr_quality_json": receipt()}

                with (
                    patch.object(cards, "load_tool_scope", return_value=tool_scope),
                    patch.object(cards, "inventory", return_value=[doc]),
                    patch.object(identity_extractor, "fetch_one", side_effect=fetch) as document_reads,
                    patch.object(identity_extractor, "load_identity_windows", return_value=chunks) as relocalize,
                    patch.object(gateway, "resolve_retrieval_scope", return_value=scope),
                    patch.object(gateway, "fetch_evidence", side_effect=lambda conn, exact_chunk_ids, **kwargs:
                        [c for c in chunks if c["chunk_id"] in exact_chunk_ids]),
                    patch("app.services.material_blocks.transaction.bounded_lock_wait", return_value=nullcontext()),
                    patch("app.services.tool_runtime.reference_data_tools.label_package",
                          return_value=(None, ["label_package_unavailable"])),
                    patch.object(fallback, "read", side_effect=AssertionError("already located by confirmed card")),
                ):
                    prepared = sources.read(host, identity, {"materials": []}, lambda: None)

                self.assertIn("FOR SHARE OF d", document_reads.call_args_list[0].args[1])
                relocalize.assert_called_once()
                windows = prepared["sources"]
                self.assertIn(body, "".join(w["text"] for w in windows))
                self.assertNotIn(continuation, "".join(w["text"] for w in windows))
                self.assertEqual({1}, {w["provenance"]["physical_source"]["page_no"] for w in windows})
                self.assertEqual({bool(closing)}, {w["complete"] for w in windows})
                self.assertEqual([None if closing else [2]] * len(windows),
                                 [w["provenance"].get("excluded_page_numbers") for w in windows])
                self.assertEqual([] if closing else ["source_section_ocr_pages_excluded",
                    "label_package_unavailable", "source_window_incomplete"], prepared["gap_codes"])

    def test_freeze_and_render_use_exact_title_or_filename_with_identity_precedence(self):
        documents = [
            dict(source_document_id=f"d{i}", document_title=title, parse_run_id=f"v{i}", retrieval_projection_id=f"p{i}")
            for i, title in enumerate(("设备操作手册", "设备操作手册新版"), 1)
        ]
        rows = [dict(source_document_id=f"d{i}", parse_run_id=f"v{i}", ocr_quality_json=receipt(i + 2)) for i in (1, 2)]
        for i, doc in enumerate(documents, 1):
            for question in (f"请查《{doc['document_title']}》", f"请查看 {doc['document_title']}.pdf 的步骤"):
                with (self.subTest(question=question), patch.object(qa, "fetch_all", return_value=rows),
                      patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=[])):
                    for requirement in ({}, {"target_document_ids": [f"d{i}"]}):
                        context = dict(documents=documents, delivery_requirement=requirement)
                        frozen = {"question": question, "context": {"ocr_coverage": qa._freeze_ocr_coverage(
                            None, actor="u", is_admin=False, question=question, scope={}, context=context)}}
                        sources = {"S1": dict(doc_id=f"d{i}", parse_run_id=f"v{i}", projection_id=f"p{i}")}
                        text = qa._ocr_answer_notice(frozen, qa._ocr_coverage(frozen, sources, ["S1"]))
                        self.assertIn(f"《{doc['document_title']}》第 {i+2} 页", text)
                        self.assertNotIn(f"《{documents[2-i]['document_title']}》", text)
        question = "只按已经选定的新资料回答，《设备操作手册》是旧资料。"
        context = dict(documents=documents, delivery_requirement={"target_document_ids": ["d2"]})
        with (patch.object(qa, "fetch_all", return_value=rows),
              patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=[])):
            coverage = qa._freeze_ocr_coverage(None, actor="u", is_admin=False, question=question, scope={}, context=context)
        self.assertEqual(["d2"], [item["doc_id"] for item in coverage if item["named"]])

    def test_filtered_projection_replays_and_does_not_import_bad_page_context(self):
        ir = sample()
        result = build(ir, [3])
        safe_ir = filter_ir_for_ocr_quality(ir, [3])
        projection.validate_document_retrieval_projection_v3(result, document_ir=safe_ir)
        self.assertEqual({c["page_no"] for c in result["chunks"]}, {4})
        self.assertEqual(result["stats"][EXCLUDED_PAGES], [3])
        self.assertEqual([b["block_id"] for b in safe_ir["blocks"]], ["good"])
        text = "\n".join(c["search_text"] for c in result["chunks"])
        for expected in ("逐字核实", "转速", "尺寸"):
            self.assertIn(expected, text)
        for excluded in ("错识", "错误识别标题", "不可判定", "无法拆清"):
            self.assertNotIn(excluded, text)
        with self.assertRaisesRegex(ValueError, "projection_ocr_pages_mismatch"):
            projection.validate_document_retrieval_projection_v3(build(ir, []), document_ir=safe_ir)
        self.assertEqual(build(ir, [3, 4])["chunks"], [])

    def test_exact_page_read_assigns_no_citation_to_excluded_page(self):
        ir = sample()
        result = build(ir, [3])
        good = next(c for c in result["chunks"] if c["source_ref"].get("block_id") == "good")
        exact = CanonicalDocumentScope(doc_id="doc-equipment", active_parse_run_id=ir["parse_run_id"],
                                      active_projection_id=result["projection_id"])
        context = {"document_ir_hash": ir["ir_hash"], "source_file_sha256": ir["source_file_sha256"]}
        auth = AuthorizationContext(kind="user_chat", actor_user_id="u", session_id="s")
        record = {"source_document_id": exact.doc_id, "parse_run_id": exact.active_parse_run_id}
        rows = {c["chunk_id"]: c for c in result["chunks"]}
        with (
            patch.object(reading, "_resolve_bound_canonical_scope", return_value=(None, exact)),
            patch(f"{fetch_one.__module__}.fetch_one", return_value=record),
            patch("app.services.document_ir_repository_service.load_document_ir_view", return_value={"document_ir": ir}),
            patch("app.services.document_retrieval_projection_repository_service.load_retrieval_projection", return_value=result),
            patch.object(reading, "_load_rows_by_chunk_ids", return_value=rows) as load,
            patch.object(reading, "_candidate_from_row", side_effect=lambda **k: {
                **k["row"], "text": k["row"]["evidence_text"],
                "source_type": "paragraph" if k["row"] is good else "unknown"}),
            patch.object(reading, "_require_structural_identity"),
        ):
            bad_read = reading.read_exact_source_pages(None, context=context, authorization_context=auth,
                pages=[3], budget=reading.ReadingBudget(), check_execution=lambda: None)
            load.assert_not_called()
            read = reading.read_exact_source_pages(None, context=context, authorization_context=auth,
                pages=[3, 4], budget=reading.ReadingBudget(), check_execution=lambda: None)
        self.assertEqual(bad_read["citeable_units"], [])
        self.assertEqual(bad_read[EXCLUDED_PAGES], [3])
        self.assertEqual([u["chunk_id"] for u in read["citeable_units"]], [good["chunk_id"]])
        self.assertEqual(read["missing_pages"], [3])

    def test_answer_notices_follow_exact_used_versions_and_named_sources(self):
        frozen = {"question": "请逐项列出第3页和第4页的内容", "context": {"ocr_coverage": [
            dict(doc_id="d", title="设备手册", parse_run_id="v2", projection_id="p2", pages=[3], named=False),
            dict(doc_id="x", title="未使用资料", parse_run_id="v5", projection_id="p5", pages=[1], named=False),
            dict(doc_id="z", title="指定资料", parse_run_id="v1", pages=[2], named=True, unavailable=True),
        ]}}
        sources = {"S1": dict(doc_id="d", parse_run_id="v2", projection_id="p2"),
                   "S2": dict(doc_id="x", parse_run_id="v5", projection_id="p5"),
                   "S3": dict(doc_id="d", parse_run_id="v1", projection_id="p1")}
        notice = qa._ocr_answer_notice(frozen, qa._ocr_coverage(frozen, sources, ["S1"]))
        self.assertIn("《设备手册》第 3 页识别内容不可靠，请核对原件或上传清晰版", notice)
        self.assertIn("第 3 页所问内容尚未核实", notice)
        self.assertIn("指定资料", notice)
        self.assertNotIn("未使用资料", notice)
        self.assertNotIn("设备手册", qa._ocr_answer_notice(frozen, qa._ocr_coverage(frozen, sources, ["S3"])))
        self.assertEqual(qa._ocr_answer_notice(frozen, []), "")

    def test_bad_unit_cannot_receive_a_citation_number(self):
        frozen = {"context": {"ocr_coverage": [dict(doc_id="d", parse_run_id="v", projection_id="p", pages=[2])]}}
        sources = {}
        qa.admit_units(frozen, sources, [dict(doc_id="d", parse_run_id="v", projection_id="p", page_no=2)])
        self.assertEqual(sources, {})


class OcrUnavailableAnswerTests(unittest.IsolatedAsyncioTestCase):
    async def test_named_unavailable_source_stops_before_retrieval_or_model(self):
        frozen = {"question": "《资料甲》第2页内容", "max_read_bytes": 20000, "deadline_seconds": 10,
                  "context": {"ocr_coverage": [dict(doc_id="d", title="资料甲", parse_run_id="v",
                      pages=[2], named=True, unavailable=True)]}, "scope": {}}
        finish = Mock()
        with patch.object(qa, "retrieve") as retrieve:
            result = await qa.execute_source_qa(frozen, turn_id="t", token="k", runtime_run_id="r",
                checkpoint_fn=Mock(), finish_fn=finish, resolve_target=Mock(side_effect=AssertionError))
        retrieve.assert_not_called()
        self.assertTrue(result["completed"])
        answer = finish.call_args.args[2]
        self.assertEqual(answer["source_ids"], [])
        self.assertIn("无法依据该资料作答", answer["body"])
