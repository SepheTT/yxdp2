"""Frozen boundary counterexamples for versioned search-only document cleanup."""
import copy
import unittest
from unittest.mock import patch

from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_ingest_contract import analyze_search_text
from app.services.document_non_body_policy import NON_BODY_POLICY, non_body_hits
from app.services.document_search_text import (
    SEARCH_TEXT_POLICY, apply_formula_edits, formula_edits, formula_query_variants, readable_formula_text,
)
from app.services import document_retrieval_projection_service as projection
from backend.tests.unit.test_document_rag_vnext_builders import _annotation, _block, _document_ir
from backend.tests.unit.test_parser_self_description import QR


class FormulaTests(unittest.TestCase):
    def test_frozen_safe_and_unsafe_complete_source(self):
        positive = {
            r"mg/m^{2}": "mg/m²", r"m^{3}": "m³", r"^{14}C": "¹⁴C", r"H^{+}": "H⁺",
            r"CO_{2}": "CO₂", r"T_{3}": "T₃", r"x_{n}": "xₙ", r"AUC_{0-24}": "AUC₀₋₂₄",
            r"10^{-5}": "10⁻⁵", r"\geqslant5\%": "≥5%", r"2\mug/ml": "2μg/ml",
            r"\mathrm{ml / min}": "ml / min", r"\text{abc}": "abc", r"TNF-\alpha": "TNF-α",
            r"95\%CI:2.0549\sim9.6080": "95%CI:2.0549∼9.6080",
            r"\Delta\pi\approx\div": "Δπ≈÷", r"5\pm2": "5±2",
            r"24\mathrm{h}": "24h", r"\mathrm{CO}_{2}": "CO₂",
        }
        negative = (
            r"\frac{1}{10^{2}}", r"\unknown{10^{2}}", r"\sqrt{x^{2}+y^{2}}",
            r"\mathrm{a_{b}}", r"1\mathrm{2}3", r"x^{2}^{3}", r"AUC_{0-∞}",
            r"C_{max}", r"x_{abc}", r"\mathrm{NAIs}^{[116]}", r"\mug\cdoth/ml",
            r"\foo", r"\simx", r"ref^{2}", r"\text{1 0 0}3",
            r"-46^2 -52^3 -55^4", r"$1 0 0 \%$", r"\unknown|10^{2}", r"^{2}BFF MDI(",
            r"WS_{1}-(X-307)-2004Z-2012", r"A_{2}-37-008",
            "a=\n10^{2}", "10^{2}\n+3",
            r"lateximages/abc.jpg 10^{2}", r"\frac{10^{2}",
        )
        for raw, expected in positive.items():
            with self.subTest(raw=raw):
                self.assertEqual(readable_formula_text(raw), expected)
                self.assertEqual(readable_formula_text(expected), expected)
        for raw in negative:
            with self.subTest(raw=raw):
                self.assertEqual(readable_formula_text(raw), raw)

    def test_windows_share_full_source_decision(self):
        raw = r"前文\frac{1}{10^{2}}。"
        split = raw.index("10")
        self.assertFalse(formula_edits(raw, [(0, split+1), (split, len(raw))]))
        raw = r"前文10^{2}。后文"
        start, end = raw.index("10"), raw.index("}")
        self.assertFalse(formula_edits(raw, [(0, len(raw)), (start+1, len(raw))]))
        edits = formula_edits(raw, [(0, end+1), (start, len(raw))])
        self.assertEqual(apply_formula_edits(raw, edits, start, end+1), "10²")
        self.assertEqual(apply_formula_edits(raw, edits, 0, end+1), "前文10²")
        raw = r"前文\unknown{10^{2}}。后文"
        self.assertFalse(formula_edits(raw, [(0, raw.index("10")), (raw.index("10"), len(raw))]))

    def test_query_variant_and_lossy_fts_do_not_change_exact_identity(self):
        self.assertEqual(formula_query_variants(r"10^{5}"), [r"10^{5}", "10⁵"])
        self.assertEqual(formula_query_variants("10⁵"), ["10⁵", r"10^{5}"])
        self.assertEqual(formula_query_variants(r"\frac{1}{100}"), [r"\frac{1}{100}"])
        self.assertEqual(analyze_search_text("10⁵"), analyze_search_text("105"))
        self.assertEqual(analyze_search_text("≥5%"), analyze_search_text("≤5%"))
        for a, b in (("10⁵", "105"), ("10⁻⁵", "105"), ("≥5%", "≤5%"), ("≥5%", "5%")):
            self.assertNotEqual(readable_formula_text(a), readable_formula_text(b))

    def test_mixed_unicode_scripts_and_math_symbols_keep_complete_expression(self):
        for raw in (r"10^{-5}²", r"10^{2}³", r"CO_{2}₃", r"¹⁴C^{2}",
                    r"10^{2}≈\unknown{x}", r"\unknown{x}≠10^{2}"):
            with self.subTest(raw=raw):
                self.assertEqual(readable_formula_text(raw), raw)
                self.assertEqual(formula_query_variants(raw), [raw])
                self.assertFalse(formula_edits(raw, [(0, len(raw)), (0, len(raw)-1)]))
        self.assertEqual(readable_formula_text(r"10^{-5}"), "10⁻⁵")
        self.assertEqual(formula_query_variants("10⁻⁵"), ["10⁻⁵", r"10^{-5}"])

    def test_continuations_on_either_side_of_physical_lines(self):
        for raw in ("10^{2}+\n3", "10^{2}\n+3", "3±\n10^{2}", "10^{2}\n≈3",
                    "10^{2}+\n3+\n10^{4}", "\\unknown{\n10^{2}+\n10^{3}}",
                    "$$\n10^{2}\n10^{3}\n$$", "10^{2}+\n\n10^{3}"):
            with self.subTest(raw=raw):
                self.assertEqual(readable_formula_text(raw), raw)
                self.assertEqual(formula_query_variants(raw), [raw])
                self.assertEqual(readable_formula_text(raw + "\n10^{-5}"), raw + "\n10⁻⁵")
        self.assertEqual(readable_formula_text(r"37\circ"), "37°")

    def test_standalone_braces_math_delimiters_and_dot_continuation(self):
        for raw in ("\\frac{1}\n{\n10^{2}\n}", "\\[\n10^{2}\n\\]", "\\(\n10^{2}\n\\)",
                    "10^{2}\n·3", "10^{2}\n×3", "10^{2}\n⋅3", "3·\n10^{2}", r"\[10^{2}\]"):
            with self.subTest(raw=raw):
                self.assertEqual(readable_formula_text(raw), raw)
                self.assertEqual(formula_query_variants(raw), [raw])
                self.assertEqual(readable_formula_text(raw + "\n10^{-5}"), raw + "\n10⁻⁵")
        self.assertEqual(readable_formula_text("说明\n10^{-5}"), "说明\n10⁻⁵")


class FormulaRetrievalTests(unittest.TestCase):
    def test_actual_hybrid_lexical_entry_queries_both_variants_once(self):
        from app.retrieval import pg_qdrant_stack as stack
        from tests.support.document_source_qualification import mock_current_sources
        mock_current_sources(self)
        hits = [dict(chunk_id="shared", doc_id="d", _lexical_score=0.5, text="10^{5}")]
        extra = dict(chunk_id="unicode", doc_id="d", _lexical_score=0.4, text="10⁵")
        with patch.object(stack, "_grouped_lexical_candidates", side_effect=[hits, hits + [extra]]) as read, \
             patch.object(stack, "enrich_kb_search_hits", side_effect=lambda conn, hits, **kw: hits):
            result = stack.search_kb_hybrid(query=r"10^{5}", doc_ids=["d"],
                doc_projection_triples=[("d", "r", "p")], conn=object(), semantic_enabled=False, top_k=20)
        self.assertEqual([c.args[0] for c in read.call_args_list], [r"10^{5}", "10⁵"])
        self.assertEqual(read.call_args_list[0].kwargs["scope"], read.call_args_list[1].kwargs["scope"])
        self.assertEqual({h["chunk_id"] for h in result}, {"shared", "unicode"})
        self.assertEqual({h["text"] for h in result}, {r"10^{5}", "10⁵"})


def build(ir, *, legacy=False, max_tokens=24, overlap=4):
    annotation = _annotation(ir)
    p = projection.build_document_retrieval_projection_v3(
        ir, annotation, source_document_id="doc-1", parse_run_id="prun-1",
        projection_id="cleanup-fixed", embedding_identity={"model":"fixture","revision":"1","dimension":8},
        child_max_tokens=max_tokens, token_overlap=overlap, parent_max_tokens=96,
        cleanup_policy="legacy" if legacy else "current")
    projection.validate_document_retrieval_projection_v3(p, document_ir=ir, structure_annotation=annotation)
    return annotation, p


def fixture(blocks, cells=None):
    ir = _document_ir()
    ir["blocks"] = blocks
    if cells is None:
        ir.update(tables=[], table_cells=[], table_rows=[])
    else:
        for cell, raw in zip(ir["table_cells"], cells):
            cell["text"] = raw
    ir["ir_hash"] = canonical_hash({k:v for k,v in ir.items() if k != "ir_hash"})
    return ir


def parser_block(key, order, text, *, role="body", source="mineru_document_block", bbox=None):
    block = _block(key, order, text, role=role,
                   kind="section_heading" if role == "heading" else "paragraph")
    block.update(source_item_id="source:"+key, source_ref={"source_type":source})
    if bbox is not None:
        block.update(bbox=bbox, bbox_space="mineru_normalized_1000")
        block["source_ref"].update(fragment_count=1, source_fragment_coverage_status="complete", source_item_bbox=bbox)
        block["source_boundary_receipt"] = {
            "bbox":bbox,"parser_text_hash":sha256_uri(text),"status":"ocr_accepted"}
    return block


class ProjectionCleanupTests(unittest.TestCase):
    def assert_replay_rejects_search(self, ir, annotation, projection_data, chunk_index, wrong):
        tampered = copy.deepcopy(projection_data)
        chunk = tampered["chunks"][chunk_index]
        self.assertNotEqual(chunk["search_text"], wrong)
        chunk.update(search_text=wrong, search_text_hash=projection.chunk_text_hash(wrong),
                     lexical_text=analyze_search_text(wrong))
        tampered["projection_hash"] = canonical_hash(projection._projection_v3_hash_payload(tampered))
        for options in ({}, {"structure_annotation": annotation}):
            with self.assertRaisesRegex(projection.ProjectionV3Error, "projection_search_text_mismatch"):
                projection.validate_document_retrieval_projection_v3(tampered, document_ir=ir, **options)

    def test_mixed_script_projection_block_cell_and_overlapping_windows(self):
        for raw, wrong in ((r"10^{-5}²", "10⁻⁵²"), (r"10^{2}³", "10²³"),
                           (r"10^{2}≈\unknown{x}", "10²≈\\unknown{x}")):
            with self.subTest(raw=raw):
                text = "前文材料。" + raw + "。后文材料。"
                ir = fixture([_block("mixed", 1, text), _block("safe", 2, r"10^{-5}")],
                             cells=[raw, r"CO_{2}"])
                annotation, new = build(ir, max_tokens=15, overlap=8)
                _, legacy = build(ir, legacy=True, max_tokens=15, overlap=8)
                mixed = [c for c in new["chunks"] if c["source_ref"].get("block_id") == "mixed"]
                self.assertGreater(len(mixed), 1)
                for chunk in mixed:
                    self.assertEqual(projection.projection_display_text(chunk), chunk["evidence_text"])
                self.assertEqual([c["evidence_text"] for c in new["chunks"]],
                                 [c["evidence_text"] for c in legacy["chunks"]])
                self.assertTrue(any("10⁻⁵" in c["search_text"] for c in new["chunks"]
                                    if c["source_ref"].get("block_id") == "safe"))
                rows = [c for c in new["chunks"] if c["source_ref"]["unit_kind"] == "table_row"]
                self.assertTrue(rows)
                self.assertTrue(all(wrong not in c["search_text"] for c in rows))
                self.assertTrue(any(raw in c["search_text"] for c in rows))
                chunk = next(c for c in rows if raw in c["search_text"])
                self.assert_replay_rejects_search(ir, annotation, new, new["chunks"].index(chunk),
                                                  chunk["search_text"].replace(raw, wrong))
                block = next(c for c in mixed if raw in c["evidence_text"])
                self.assert_replay_rejects_search(ir, annotation, new, new["chunks"].index(block),
                                                  block["search_text"].replace(raw, wrong))

    def test_cross_block_and_line_projection_and_tampered_replay(self):
        for opening in (r"\frac{1}{", r"\unknown{"):
            raw = [opening, r"10^{2}+", r"10^{3}+", r"10^{4}}", r"10^{-5}"]
            ir = fixture([_block(f"b{i}", i+1, text) for i, text in enumerate(raw)])
            annotation, new = build(ir)
            self.assertEqual([projection.projection_display_text(c) for c in new["chunks"]],
                             raw[:-1] + ["10⁻⁵"])
            chunk = new["chunks"][2]
            self.assert_replay_rejects_search(ir, annotation, new, 2,
                                              chunk["search_text"].replace(r"10^{3}", "10³"))
        for raw in ("10^{2}+\n3", "10^{2}\n+3", "3±\n10^{2}", "10^{2}\n≈3"):
            with self.subTest(raw=raw):
                ir = fixture([_block("b", 1, raw), _block("safe", 2, r"10^{-5}")])
                annotation, new = build(ir)
                self.assertEqual(projection.projection_display_text(new["chunks"][0]), raw)
                self.assertEqual(projection.projection_display_text(new["chunks"][1]), "10⁻⁵")
                self.assert_replay_rejects_search(ir, annotation, new, 0,
                                                  new["chunks"][0]["search_text"].replace(r"10^{2}", "10²"))
                fragments = raw.split("\n") + [r"10^{-5}"]
                ir = fixture([_block(f"b{i}", i+1, text) for i, text in enumerate(fragments)])
                _, new = build(ir)
                self.assertEqual([projection.projection_display_text(c) for c in new["chunks"]],
                                 fragments[:-1] + ["10⁻⁵"])

    def test_split_braces_delimiters_and_dot_continuation_blocks(self):
        for raw in ([r"\frac{1}", "{", r"10^{2}", "}"], [r"\[", r"10^{2}", r"\]"],
                    [r"\(", r"10^{2}", r"\)"], [r"10^{2}", "·3"], [r"10^{2}", "×3"]):
            with self.subTest(raw=raw):
                blocks = raw + [r"10^{-5}"]
                ir = fixture([_block(f"b{i}", i+1, text) for i, text in enumerate(blocks)])
                annotation, new = build(ir)
                self.assertEqual([projection.projection_display_text(c) for c in new["chunks"]],
                                 raw + ["10⁻⁵"])
                index = next(i for i, c in enumerate(new["chunks"]) if c["search_text"] == r"10^{2}")
                self.assert_replay_rejects_search(ir, annotation, new, index, "10²")
                joined = "\n".join(raw)
                ir = fixture([_block("b", 1, joined), _block("safe", 2, r"10^{-5}")])
                annotation, new = build(ir)
                self.assertEqual(projection.projection_display_text(new["chunks"][0]), joined)
                self.assertEqual(projection.projection_display_text(new["chunks"][1]), "10⁻⁵")
                self.assert_replay_rejects_search(ir, annotation, new, 0,
                                                  new["chunks"][0]["search_text"].replace(r"10^{2}", "10²"))

    def test_independent_tables_do_not_share_formula_decisions_by_text(self):
        from app.services.document_page_text_repair_service import _unaffected_evidence_fingerprint

        ir = fixture([_block("b", 1, "正文。")], cells=[r"CO_{2}", r"\frac{1}{"])
        ir["tables"].append({**ir["tables"][0], "table_id": "t2", "caption": ["第二张表"],
                             "page_order_index": 14})
        ir["table_rows"].append({**ir["table_rows"][0], "table_id": "t2", "row_id": "r2",
                                 "cell_ids": ["c3", "c4"], "page_order_index": 14})
        ir["table_cells"].extend([{**c, "table_id": "t2", "cell_id": cid, "text": value}
                                  for c, cid, value in zip(ir["table_cells"], ("c3", "c4"), (r"CO_{2}", "结果"))])
        ir["ir_hash"] = canonical_hash({k: v for k, v in ir.items() if k != "ir_hash"})
        repaired = copy.deepcopy(ir)
        repaired["table_cells"][1]["text"] = "正常"
        repaired["ir_hash"] = canonical_hash({k: v for k, v in repaired.items() if k != "ir_hash"})
        annotation, before = build(ir, max_tokens=96)
        _, after = build(repaired, max_tokens=96)
        _, old_before = build(ir, legacy=True, max_tokens=96)
        _, old_after = build(repaired, legacy=True, max_tokens=96)
        def rows(p, table_id):
            return [c for c in p["chunks"] if c["source_ref"].get("table_id") == table_id]
        def fingerprint(c):
            return (_unaffected_evidence_fingerprint(c), c["search_text"], c["evidence_segments"],
                    c["search_text_hash"], c["lexical_text"])
        self.assertEqual([fingerprint(c) for c in rows(before, "t2")],
                         [fingerprint(c) for c in rows(after, "t2")])
        self.assertTrue(any("CO₂" in c["search_text"] for c in rows(before, "t2")))
        self.assertFalse(any("CO₂" in c["search_text"] for c in rows(before, "t1")))
        self.assertTrue(any("CO₂" in c["search_text"] for c in rows(after, "t1")))
        self.assertEqual([fingerprint(c) for c in rows(old_before, "t2")],
                         [fingerprint(c) for c in rows(old_after, "t2")])
        chunk = next(c for c in rows(before, "t2") if "CO₂" in c["search_text"])
        self.assert_replay_rejects_search(ir, annotation, before, before["chunks"].index(chunk),
                                          chunk["search_text"].replace("CO₂", r"CO_{2}"))

    def test_continuation_header_reuses_source_cell_identity(self):
        from backend.tests.unit.test_document_table_continuation_projection import table

        ir = fixture([_block("b", 1, "正文。")])
        table(ir, "base", 2, 1, ["表 1 参数"], ["参数", r"CO_{2}"])
        table(ir, "next", 3, 2, ["续表 1"], data=[("数值", "结果")])
        table(ir, "independent", 4, 2, ["表 2 参数"], data=[(r"CO_{2}", "其他")])
        ir["ir_hash"] = canonical_hash({k: v for k, v in ir.items() if k != "ir_hash"})
        _, safe = build(ir, max_tokens=96)
        def row_texts(p, table_id):
            return [c["search_text"] for c in p["chunks"] if c["source_ref"].get("table_id") == table_id
                    and c["source_ref"]["unit_kind"] == "table_row"]
        self.assertTrue(all("CO₂" in text for table_id in ("base", "next", "independent")
                            for text in row_texts(safe, table_id)))
        next_cell = next(c for c in ir["table_cells"] if c["cell_id"] == "next-r1-c1")
        next_cell["text"] = r"\frac{1}{"
        ir["ir_hash"] = canonical_hash({k: v for k, v in ir.items() if k != "ir_hash"})
        _, held = build(ir, max_tokens=96)
        self.assertTrue(all(r"CO_{2}" in text and "CO₂" not in text
                            for table_id in ("base", "next") for text in row_texts(held, table_id)))
        self.assertEqual(row_texts(held, "independent"), row_texts(safe, "independent"))

    def test_windows_exact_and_validator_replay(self):
        ir = fixture([
            _block("simple", 1, r"剂量10^{5}。"),
            _block("complex", 2, r"说明\frac{1}{10^{2}}及更多材料。"),
            _block("unknown", 3, r"说明\unknown{10^{2}}及更多材料。"),
        ])
        orig = copy.deepcopy(ir)
        annotation, new = build(ir, max_tokens=12, overlap=2)
        _, old = build(ir, legacy=True, max_tokens=12, overlap=2)
        self.assertEqual(ir, orig)
        self.assertEqual(new["chunk_policy"]["search_text_policy"], SEARCH_TEXT_POLICY)
        self.assertNotEqual(old["projection_identity_hash"], new["projection_identity_hash"])
        exact = ("evidence_text","evidence_text_hash","char_start","char_end","source_ref","text","text_hash")
        for before, after in zip(old["chunks"],new["chunks"]):
            self.assertEqual({k:before[k] for k in exact},{k:after[k] for k in exact})
            self.assertEqual(projection.rebuild_v3_evidence_text(ir, after), after["evidence_text"])
            if after["source_ref"]["block_id"] != "simple":
                self.assertEqual(projection.projection_display_text(after), after["evidence_text"])
        self.assertIn("10⁵", new["chunks"][0]["search_text"])
        tampered = copy.deepcopy(new)
        chunk = tampered["chunks"][0]
        chunk["search_text"] = "105"
        chunk["search_text_hash"] = projection.chunk_text_hash("105")
        chunk["lexical_text"] = analyze_search_text("105")
        tampered["projection_hash"] = canonical_hash(projection._projection_v3_hash_payload(tampered))
        with self.assertRaisesRegex(projection.ProjectionV3Error,"projection_search_text_mismatch"):
            projection.validate_document_retrieval_projection_v3(tampered, document_ir=ir, structure_annotation=annotation)

    def test_cells_and_open_cross_cell(self):
        for values, expect in (([r"CO_{2}", r"10^{-5}"], True), ([r"\frac{1}{", r"10^{2}}"], False)):
            ir = fixture([_block("b", 1, "表格数据。")], cells=values)
            _, p = build(ir)
            rows = [c for c in p["chunks"] if c["source_ref"]["unit_kind"] == "table_row"]
            self.assertTrue(rows)
            self.assertEqual(any(c["search_text"] != projection._combine_search_text(c["search_context"],c["evidence_text"]) for c in rows), expect)
            for c in rows:
                self.assertEqual(projection.rebuild_v3_evidence_text(ir,c), c["evidence_text"])

    def test_v1_v2_placeholder_and_context(self):
        from backend.tests.unit import test_parser_self_description as parser_tests
        source = parser_tests.ProjectionTests()
        source.setUp()
        self.addCleanup(source.doCleanups)
        items = [
            source._item("h", "title", 100, QR),
            source._item("b1", "text", 200, "正文内容。"),
            source._item("amb", "text", 300, "[NO TEXT]"),
            source._item("case", "text", 400, "[no text]"),
            source._item("unreadable", "text", 500, "[Unreadable]"),
            source._item("copyright", "text", 600, "中华医学会杂志社 版权所有 违者必究"),
            source._item("body", "text", 700, "正文提到二维码。"),
        ]
        _, _, old = source.build(items, cleanup_policy="legacy")
        ir, annotation, new = source.build(items)
        self.assertEqual(new["chunk_policy"]["parser_self_description_policy"],NON_BODY_POLICY)
        ids = {b["text"]: b["block_id"] for b in ir["blocks"]}
        h = ids[QR]
        orig_ids={c["source_ref"].get("block_id") for c in old["chunks"]}
        new_ids={c["source_ref"].get("block_id") for c in new["chunks"]}
        self.assertNotIn(ids["[NO TEXT]"], orig_ids)
        self.assertTrue({ids[x] for x in ("[NO TEXT]","[no text]","[Unreadable]","中华医学会杂志社 版权所有 违者必究","正文提到二维码。")}.issubset(new_ids))
        self.assertNotIn(h,new_ids)
        self.assertTrue(all(QR not in c["search_text"] for c in new["chunks"]))
        audit=next(e for e in new["excluded_units"] if e.get("block_id")==h)
        self.assertEqual(audit["source_text_hash"],sha256_uri(QR))
        self.assertEqual(audit["source_item_id"],next(b["source_item_id"] for b in ir["blocks"] if b["block_id"]==h))
        self.assertEqual(audit["rule_version"],NON_BODY_POLICY)
        tampered=copy.deepcopy(new)
        next(e for e in tampered["excluded_units"] if e.get("block_id")==h)["source_text_hash"]="bad"
        tampered["projection_hash"]=canonical_hash(projection._projection_v3_hash_payload(tampered))
        with self.assertRaisesRegex(projection.ProjectionV3Error,"projection_non_body_audit_mismatch"):
            projection.validate_document_retrieval_projection_v3(tampered,document_ir=ir,structure_annotation=annotation)

    def test_unchanged_legacy_head_and_formula_upgrade(self):
        ir = fixture([parser_block("qr", 1, QR), _block("body", 2, "正文。")])
        annotation, old = build(ir, legacy=True)
        kwargs = dict(source_document_id="doc-1", parse_run_id="prun-1", projection_id="cleanup-fixed",
                      embedding_identity=old["embedding_identity"], child_max_tokens=24, token_overlap=4,
                      parent_max_tokens=96, previous_chunk_policy=old["chunk_policy"])
        current = projection.build_document_retrieval_projection_v3(ir, annotation, **kwargs)
        self.assertEqual(current["projection_identity_hash"], old["projection_identity_hash"])
        authored = fixture([parser_block("placeholder", 1, "[NO TEXT]"), _block("body", 2, "正文。")])
        annotation = _annotation(authored)
        no_rule = {k:v for k,v in old["chunk_policy"].items() if k != "parser_self_description_policy"}
        original = projection.build_document_retrieval_projection_v3(authored, annotation,
            **{**kwargs, "replay_chunk_policy":no_rule})
        current = projection.build_document_retrieval_projection_v3(authored, annotation,
            **{**kwargs, "previous_chunk_policy":no_rule})
        self.assertEqual(current["projection_identity_hash"], original["projection_identity_hash"])
        with_formula = fixture([parser_block("qr", 1, QR), _block("body", 2, r"正文10^{5}。")])
        annotation = _annotation(with_formula)
        current = projection.build_document_retrieval_projection_v3(with_formula, annotation, **kwargs)
        self.assertEqual(current["chunk_policy"]["parser_self_description_policy"], NON_BODY_POLICY)
        self.assertEqual(current["chunk_policy"]["search_text_policy"], SEARCH_TEXT_POLICY)
        self.assertTrue(any(e.get("rule_version") == NON_BODY_POLICY for e in current["excluded_units"]))
        projection.validate_document_retrieval_projection_v3(current, document_ir=with_formula, structure_annotation=annotation)

    def test_independent_footer_geometry_and_guard(self):
        body=parser_block("body",1,"正文",bbox=[100,100,900,900])
        url=parser_block("url",2,"https://example.org",role="footer",bbox=[720,950,842,962])
        empty=parser_block("empty",3,"[NO TEXT]",bbox=[846,947,868,963])
        scan=parser_block("scan",4,r"CS 扫描全能王^{TM}3亿人都在用的扫描App",bbox=[853,970,969,996])
        def hits(blocks):
            return non_body_hits({"blocks":blocks},skip_roles=projection.EXCLUDED_BLOCK_ROLES,skip_kinds=projection.VISUAL_BLOCK_KINDS)
        self.assertIn("empty",hits([body,url,empty]))
        self.assertNotIn("empty",hits([body,empty]))
        self.assertIn("scan",hits([body,scan]))
        self.assertNotIn("scan",hits([body, {**scan,"bbox":[100,500,300,530]}]))
        copyright=parser_block("copyright",4,"中华医学会杂志社 版权所有 违者必究",bbox=[853,970,969,996])
        self.assertNotIn("copyright",hits([body,copyright]))
        self.assertFalse(hits([parser_block("human",1,"[NO TEXT]",source="confirmed_document_text")]))
        self.assertFalse(hits([parser_block("caption",1,QR,role="caption")]))
        self.assertFalse(hits([parser_block("fallback",1,"[no text]",source="structured_page_text_fallback")]))


if __name__ == "__main__":
    unittest.main()
