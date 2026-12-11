from contextlib import nullcontext
import json
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services import source_qa_partitions as partitions, source_qa_service as qa
from app.services import source_qa_target_delivery as delivery
from app.services.document_source_reading_service import ReadingBudget
from app.services.source_qa_contract import freeze, validate_frozen
from backend.tests.unit.test_source_qa_partitions import context
from backend.tests.unit.test_source_qa_supplement_input_capacity import unit


def request(targeted=True):
    return freeze(question="检验规程的留样条件和复检周期是什么？", actor="u", session_id="s",
                  context={"documents": []}, history=[], scope={}, target_delivery=targeted)


def inventory(doc_id, blocks, sections=(), *, complete=True):
    doc = {"source_document_id": doc_id, "document_title": f"检验规程 {doc_id}"}
    units = {key: {**unit(key, text), "doc_id": doc_id, "doc_title": doc["document_title"]}
             for key, text in blocks.items()}
    return {"doc": doc, "raw": {key: {"evidence_text": text} for key, text in blocks.items()},
            "units": units, "context": {}, "required": list(blocks) if complete else [],
            "whole_candidate": list(blocks) if complete else [], "sections": sections,
            "groups": [(s["section_label"], [m["chunk_id"] for m in s["members"]]) for s in sections],
            "ranked": list(blocks)[:1], "anchors": [], "fragments": []}


class TargetDeliveryTests(TestCase):
    def test_unrelated_nine_kilobyte_note_cannot_displace_twenty_one_byte_row(self):
        part = inventory("a", {"row": "r" * 21})
        part["units"]["row"].update(source_type="table_row", structural_ref={"table_id": "t"})
        part["raw"]["row"]["source_ref"] = {"table_id": "t"}
        part["raw"]["note"] = {"evidence_text": "n" * 9000, "source_ref": {"table_id": "t"}}
        part["context"]["note"] = {"kind": "table_footnote", "table_id": "t", "note_index": 1}
        part["whole_candidate"].append("note")
        budget = ReadingBudget()
        with patch.object(delivery.gateway, "resolve_retrieval_scope", return_value=SimpleNamespace(doc_ids=("a",))), \
             patch.object(delivery.gateway, "_named_document_topic_hits", return_value=[]), \
             patch.object(delivery, "freeze_requirements", return_value=[]), \
             patch.object(delivery, "_read_inventory", return_value=part), \
             patch.object(qa, "generation_messages", return_value=([], 0)):
            units, _ = delivery.plan(None, frozen=request(), documents=[part["doc"]], auth=None,
                query="表1写了什么", budget=budget, source_limit=4096, check=lambda: None,
                allowed={"table_row"}, previously_read=(), max_units=600, max_tokens=85000, byte_reserve=12000)
        self.assertEqual([u["chunk_id"] for u in units], ["row"])
        self.assertEqual(budget.consumed_bytes, 21)
        self.assertEqual(units[0]["_whole_document_context"], [])

    def test_table_replay_requires_literal_text_even_with_correct_row_number(self):
        import importlib.util
        from pathlib import Path
        path = Path(__file__).resolve().parents[3] / "tasks/label-identity-qa/replay_delivery.py"
        spec = importlib.util.spec_from_file_location("replay_delivery_verbatim", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tables = [{"column_paths": [[1, ["检验结果"]]], "notes": ["未绑定的准确原文", "同一行脚注"]}]
        shown = {"table": 1, "row": {"cells": [[1, "阴性"]]}, "linked_footnotes": [2]}
        texts = module.shown_texts(shown, tables, same_row=True)
        self.assertFalse(any("阳性" in text for text in texts))
        self.assertFalse(any("未绑定的准确原文" in text for text in texts))
        self.assertIn("表格行：检验结果：阴性", texts)
        self.assertIn("同一行脚注", texts)
    def test_policy_is_frozen_only_when_explicitly_enabled(self):
        current, old = request(), request(False)
        validate_frozen(current)
        validate_frozen(old)
        self.assertTrue(delivery.enabled(current))
        self.assertFalse(delivery.enabled(old))
        self.assertFalse(delivery.enabled({**current, "patient_record_context": {"record": "r"}}))
        with self.assertRaises(ValueError):
            validate_frozen({**old, "target_delivery_policy": current["target_delivery_policy"]})

    def test_read_small_document_and_full_section_from_larger_document(self):
        # The complete named section exceeds the old 12KB per-read limit.
        section = {"section_label": "留样条件", "inventory_complete": True,
                   "members": [{"chunk_id": key} for key in ("b1", "b2", "b3")]}
        a = inventory("a", {"a1": "复检周期：每日"})
        b = inventory("b", {"b1": "留样条件", "b2": "条件一" * 1700, "b3": "条件二" * 1600,
                            "b4": "附录" * 15000}, [section])
        frozen = request()
        budget = ReadingBudget()
        with patch.object(delivery.gateway, "resolve_retrieval_scope",
                          return_value=SimpleNamespace(doc_ids=("a", "b"))), \
                patch.object(delivery.gateway, "_named_document_topic_hits", return_value=[]), \
                patch.object(delivery, "freeze_requirements", return_value=[]), \
                patch.object(delivery, "_read_inventory", side_effect=[a, b]):
            selected, trace = delivery.plan(None, frozen=frozen, documents=[a["doc"], b["doc"]], auth=None,
                query=frozen["question"], budget=budget, source_limit=80000, check=lambda: None,
                allowed={"paragraph"}, previously_read=(), max_units=600, max_tokens=85000, byte_reserve=12000)
        sources = {}
        qa.admit_units(frozen, sources, selected)
        messages, _ = qa.generation_messages(frozen, sources, [trace], None, True)
        payload = json.loads(messages[-1]["content"])
        self.assertEqual([s["text"] for s in payload["sources"]],
                         [a["units"]["a1"]["text"], *(b["units"][key]["text"] for key in ("b1", "b2", "b3"))])
        reports = [s for s in payload["reading_scope"] if "document_title" in s]
        self.assertEqual([s["delivery"] for s in reports], ["全文", "片段"])
        self.assertEqual(reports[1]["sections"], [{"name": "留样条件", "delivery": "整节已读"}])
        self.assertEqual(budget.action_count, 1)
        shifted = dict(payload, sources=payload["sources"][:-1])
        self.assertEqual(delivery.visible_coverage(sources, shifted, [trace])[1]["sections"],
                         [{"name": "留样条件", "delivery": "片段"}])
        supplement = {"target_delivery": [{"document_id": "b", "document_title": "检验规程 b",
            "required": [], "sections": [{"section_label": "责任人", "complete": True, "members": ["b4"]}]}]}
        self.assertEqual(delivery.visible_coverage(sources, payload, [trace, supplement])[1]["sections"],
                         [{"name": "留样条件", "delivery": "整节已读"}, {"name": "责任人", "delivery": "未读"}])

    def test_nonbracketed_section_locators_do_not_change_shared_search(self):
        scope = SimpleNamespace(doc_ids=("a",), authoritative_doc_title=lambda _: "检验规程",
            canonical_scopes=(SimpleNamespace(doc_id="a", active_parse_run_id="p", active_projection_id="v"),))
        query = "检验规程的留样条件要求什么"
        paths = [{"doc_id": "a", "section_path_json": '["留样条件"]', "label": "留样条件"}]
        with patch.object(delivery.gateway, "fetch_all", return_value=paths) as read:
            self.assertEqual(delivery.gateway._named_document_topic_hits(
                None, query=query, scope=scope, named_doc_ids=("a",)), [])
            self.assertEqual(delivery.gateway._named_document_topic_hits(
                None, query=query, scope=scope, named_doc_ids=("a",), paths_only=True),
                [{"doc_id": "a", "section_path_json": ["留样条件"]}])
            self.assertEqual(read.call_count, 2)

    def test_three_document_comparison_never_reads_navigation_or_calls_global_search(self):
        ctx = context("检验规程")
        req = ctx["delivery_requirement"]
        req["source_identity_bindings"][1]["navigation_only"] = True
        ctx["documents"].append({"source_document_id": "unrelated", "document_title": "其他规程"})
        frozen = freeze(question="比较检验规程的留样条件", actor="u", session_id="s", context=ctx,
                        history=[], scope={}, target_delivery=True, source_partitions=partitions.freeze_parts(ctx))
        with patch.object(qa, "get_conn", return_value=nullcontext(None)), \
                patch.object(delivery.gateway, "_deadline_connection", return_value=None), \
                patch.object(delivery, "plan", return_value=([], {"target_delivery": []})) as read, \
                patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
                      side_effect=AssertionError("already recognized")):
            qa.retrieve(frozen, frozen["question"], ReadingBudget(), time.monotonic() + 360, lambda: None)
        self.assertEqual([doc["source_document_id"] for doc in read.call_args.kwargs["documents"]], ["a"])

    def test_projection_lookalike_cannot_replace_the_immutable_opened_window(self):
        doc = {"source_document_id": "a", "document_title": "医保目录",
               "document_ir_hash": "ir", "source_file_sha256": "file"}
        exact = SimpleNamespace(doc_id="a", active_parse_run_id="p", active_projection_id="v")
        scope = {"doc_id": "a", "parse_run_id": "p", "projection_id": "v"}
        raw = {**scope, "chunk_id": "x", "paragraph_id": "para", "page_no": 2,
               "source_unit_id": "u", "evidence_text_hash": "hash", "evidence_text": "计价单位：次",
               "source_ref": {"unit_kind": "block"}}
        with patch.object(delivery.reading, "_resolve_bound_canonical_scope", return_value=(None, exact)), \
                patch.object(delivery, "fetch_one", return_value={"source_document_id": "a",
                                                                 "parse_run_id": "p", "status": "active"}), \
                patch.object(delivery, "load_document_ir_view", return_value={"source_document_id": "a",
                    "document_ir": {"ir_hash": "ir", "source_file_sha256": "file"}}), \
                patch.object(delivery, "load_retrieval_projection", return_value={"chunks": [raw]}), \
                patch.object(delivery.reading, "read_bound_projection_availability",
                             return_value={"projected_unit_count": 1, "excluded_page_numbers": []}), \
                patch.object(delivery.gateway, "fetch_evidence") as opened:
            for identity in ({"projection_id": "v-near-copy"}, {"evidence_text": "计价单位：组"}):
                opened.return_value = [{**raw, **identity}]
                with self.assertRaisesRegex(ValueError, "target_delivery_projection_changed"):
                    delivery._read_inventory(None, doc, None, (), "计价单位是什么", {"paragraph"}, lambda: None, 600)

    def test_same_page_table_notes_require_the_original_table_and_marker(self):
        def bind(table_id, row_id, text):
            return {"structural_ref": {"table_id": table_id, "row_id": row_id, "table_context_binding": {
                "linked_footnote_indices": [1], "display": {"linked_footnotes": [text]}}}}
        tables = {"a": {"footnote": ["a 一小时"]}, "b": {"footnote": ["a 两小时"]}}
        rows = {("a", "1"): {"cell_ids": ["1"]}, ("b", "1"): {"cell_ids": ["1"]}}
        cells = {("a", "1"): {"text": "密封^{a}"}, ("b", "1"): {"text": "未标明"}}
        a, b = bind("a", "1", "a 一小时"), bind("b", "1", "a 两小时")
        self.assertEqual(delivery._table_footnotes(a, tables, rows, cells), {1: "a"})
        self.assertEqual(delivery._table_footnotes(b, tables, rows, cells), {})
        self.assertEqual(a["_target_table_notes"]["texts"], ["a 一小时"])
        self.assertEqual(delivery.linked_note_markers(["a 一小时。b 两小时"], ["密封^{a}"]), {})
        self.assertEqual(delivery.linked_note_markers(["a 一小时", "a 两小时"], ["密封^{a}"]), {})

    def test_only_delivered_signed_note_suffixes_are_normalized(self):
        sources = {"S25": {}, "S45": {"_target_table_notes": {"markers": ["a"], "texts": ["a 两小时"]}}}
        payload = {"sources": [{"citation": "S25"}, {"citation": "S45", "table": 1, "linked_footnotes": [1]}],
                   "tables": [{"notes": ["a 两小时", "a 三小时"]}]}
        raw = json.dumps({"kind": "answer", "body": "留样两小时[S25, S45注]", "completeness": "answered"})
        shown = delivery.delivered_notes(sources, payload)
        answer, _ = qa.parse_with_name_fallback(raw, sources, request(), None,
                                                delivered=set(sources), delivered_notes=shown)
        self.assertEqual(answer["source_ids"], ["S25", "S45"])
        self.assertIn("[S25][S45]", answer["body"])
        for markers in ({}, {"S45": ["a", "b"]}, {"S45": ["a", "a"]}):
            with self.assertRaisesRegex(ValueError, "source_qa_citation_syntax_invalid"):
                qa.parse_with_name_fallback(raw, sources, request(), None,
                                            delivered=set(sources), delivered_notes=markers)
        payload["sources"][1]["linked_footnotes"] = [2]
        self.assertEqual(delivery.delivered_notes(sources, payload)["S45"], [])
        with self.assertRaises(ValueError):
            qa.parse_with_name_fallback(raw, sources, request(False), None)


class SignedTableContextTests(TestCase):
    """D1: a delivered table note/caption is its own signed unit, in projection order."""

    def plan(self, part):
        budget = ReadingBudget()
        with patch.object(delivery.gateway, "resolve_retrieval_scope", return_value=SimpleNamespace(doc_ids=("a",))), \
             patch.object(delivery.gateway, "_named_document_topic_hits", return_value=[]), \
             patch.object(delivery, "freeze_requirements", return_value=[]), \
             patch.object(delivery, "_read_inventory", return_value=part), \
             patch.object(qa, "generation_messages", return_value=([], 0)):
            units, _ = delivery.plan(None, frozen=request(), documents=[part["doc"]], auth=None,
                query="表1写了什么", budget=budget, source_limit=40960, check=lambda: None,
                allowed={"table_row", "paragraph"}, previously_read=(), max_units=600, max_tokens=85000, byte_reserve=12000)
        return units, budget

    def test_note_and_caption_are_signed_between_their_neighbours(self):
        part = inventory("a", {"p1": "第一段。", "p2": "第二段。"})
        part["raw"] = {"p1": part["raw"]["p1"], "cap": {"evidence_text": "表1 剂量"},
                       "note": {"evidence_text": "表注：【禁忌】过敏者禁用。"}, "p2": part["raw"]["p2"]}
        part["whole_candidate"] = list(part["raw"])
        for key, kind, pid in (("cap", "table_caption", "table:t:caption:1:window:1"),
                               ("note", "table_footnote", "table:t:footnote:1:window:1")):
            part["context"][key] = {"reference": key, "text": part["raw"][key]["evidence_text"], "kind": kind,
                                    "table_id": "t", "citable": False, "page_no": 1,
                                    "_unit": {**unit(key, part["raw"][key]["evidence_text"]), "doc_id": "a",
                                              "source_type": "unknown", "paragraph_id": pid}}
        part["context"]["nav"] = {"reference": "nav", "text": "导航", "kind": "table_footnote", "table_id": "t",
                                  "citable": False, "page_no": 1}
        part["raw"]["nav"] = {"evidence_text": "导航"}
        # Notes join a table that has a delivered row (unchanged selection rule).
        part["raw"]["p2"]["source_ref"] = {"table_id": "t"}
        part["linked"] = {}
        units, budget = self.plan(part)
        self.assertEqual([u["chunk_id"] for u in units], ["p1", "cap", "note", "p2"])
        self.assertEqual(units[0]["_whole_document_context"][0]["reference"], "nav")
        self.assertFalse(any(item.get("reference") in {"cap", "note"} for item in units[0]["_whole_document_context"]))
        signed = {}
        qa.admit_units(request(), signed, units)
        self.assertEqual([signed[k]["chunk_id"] for k in signed], ["p1", "cap", "note", "p2"])

    def test_inventory_signs_only_table_note_and_caption_rows(self):
        from app.services.source_qa_contract import table_context_label
        from app.services.document_version_scope_service import CanonicalDocumentScope
        exact = CanonicalDocumentScope(doc_id="d", active_parse_run_id="p", active_projection_id="v", retrieval_tier="t")
        def row(kind, pid):
            text = kind + "原文"
            import hashlib
            return {"kb_chunk_id": "c", "evidence_text": text, "source_unit_id": "u", "paragraph_id": pid,
                    "page_no": 1, "evidence_text_hash": "sha256:" + hashlib.sha256(text.encode()).hexdigest(),
                    "source_unit_type": "unknown", "source_ref": {"unit_kind": kind}}
        from app.services import document_source_reading_service as reading
        note = reading._candidate_from_row(context={"document_title": "x"}, exact=exact,
                                           row=row("table_footnote", "table:t:footnote:2:window:1"), unit_ref="")
        figure = reading._candidate_from_row(context={"document_title": "x"}, exact=exact,
                                             row=row("figure", "figure:f:window:1"), unit_ref="")
        self.assertEqual(table_context_label(note), "〔原文位于表格注释〕")
        self.assertIsNone(table_context_label(figure))
        self.assertIn("表注、表题有自己的 S 编号时只引用它本身的原文", delivery.INSTRUCTIONS)
