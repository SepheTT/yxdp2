"""Offline figure text contracts. Never run an extractor, embedder or generator."""

import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from app.services import document_structure_contract as structure
from app.services import document_retrieval_projection_service as projection
from app.services import source_qa_contract as contract
from app.services import source_qa_service as qa
from app.services.document_distillation_scope import canonical_hash
from backend.tests.unit.test_document_rag_vnext_builders import _document_ir, _annotation

POLICY = "source-qa-figure-text/v1"


def fixture():
    data = json.loads((Path(__file__).parents[1] / "fixtures/source_qa_figure_text.json").read_text())
    ir = _document_ir()
    ir.update(
        source_id="doc-1",
        parse_run_id="prun-1",
        source_file_sha256="f90d5cf043c4850b6a0ad86b973fbc10ed43c665e6c09a988b2bde3c231f7bec",
        figures=[data["figure"]],
        figure_nodes=[data["node"]],
        figure_edges=[],
    )
    ir["ir_hash"] = canonical_hash({k: v for k, v in ir.items() if k != "ir_hash"})
    return ir


def build(ir, policy=None):
    return projection.build_document_retrieval_projection_v3(
        ir,
        _annotation(ir),
        source_document_id="doc-1",
        parse_run_id="prun-1",
        projection_id="drp-fixed",
        embedding_identity={"model": "fixture", "revision": "fixture", "dimension": 8},
        **({"figure_text_policy": policy} if policy else {})
    )


class FigureTextTests(unittest.TestCase):
    def test_old_projection_stays_empty_new_text_is_complete_and_no_paths(self):
        ir = fixture()
        old = build(ir)
        new = build(ir, POLICY)
        self.assertFalse(any(c["chunk_kind"].startswith("figure") for c in old["chunks"]))
        chunks = [c for c in new["chunks"] if c["chunk_kind"] == "figure_node"]
        self.assertTrue(chunks)
        text = "".join(c["evidence_text"] for c in chunks)
        for key in ["缺血性脑卒中史", "≥2个高危因素", "严重 ASCVD 事件", "5 糖尿病", "6 高血压"]:
            self.assertIn(key, text)
        self.assertNotIn("INVENTED_VISUAL_ORDER", json.dumps(chunks, ensure_ascii=False))
        self.assertNotIn("structure_mermaid", json.dumps(chunks))
        self.assertNotEqual(old["projection_identity_hash"], new["projection_identity_hash"])
        for p in [old, new]:
            projection.validate_document_retrieval_projection_v3(
                p, document_ir=ir, structure_annotation=_annotation(ir)
            )

    def test_source_binding_is_separate_from_graph_acceptance(self):
        ir = fixture()
        f = ir["figures"][0]
        n = ir["figure_nodes"][0]
        self.assertFalse(structure.graph_qa_eligible(f))
        binding = structure.figure_text_binding(ir, f, n)
        self.assertEqual(binding["status"], "ocr_accepted")
        self.assertEqual(binding["human_review"], "unreviewed")
        self.assertFalse(structure.graph_qa_eligible(f))

    def test_new_frozen_policy_old_object_and_prompt_unchanged(self):
        new = contract.freeze(question="目标值？", actor="u", session_id="s", context={}, history=[], scope={})
        self.assertEqual(new.get("figure_text_policy"), POLICY)
        old = copy.deepcopy(new)
        old.pop("figure_text_policy")
        old.pop("hash")
        old["hash"] = contract.digest(old)
        original = copy.deepcopy(old)
        contract.validate_frozen(old)
        self.assertEqual(old, original)
        bad = copy.deepcopy(new)
        bad["figure_text_policy"] = "future"
        bad.pop("hash")
        bad["hash"] = contract.digest(bad)
        with self.assertRaises(ValueError):
            contract.validate_frozen(bad)

    def test_repairing_the_same_figure_text_again_is_not_nondeterministic(self):
        # Each repair mints a new projection id, which figure text refs carry by contract.
        from app.services.canonical_ingest_service import _projection_content_signature

        ir = fixture()
        first = build(ir, POLICY)
        second = build(ir, POLICY)
        second = json.loads(json.dumps(second).replace("drp-fixed", "drp-second"))
        self.assertEqual(_projection_content_signature(first), _projection_content_signature(second))
        changed = copy.deepcopy(second)
        next(c for c in changed["chunks"] if c["chunk_kind"] == "figure_node")["source_ref"]["node_id"] = "other"
        self.assertNotEqual(_projection_content_signature(first), _projection_content_signature(changed))


class FigureTextSafetyTests(unittest.TestCase):
    def setUp(self):
        from app.services import document_retrieval_gateway as gateway

        self.gateway = gateway
        self.ir = fixture()
        self.projection = build(self.ir, POLICY)
        self.chunks = [c for c in self.projection["chunks"] if c["chunk_kind"] == "figure_node"]

    def hydrate(self, chunk=None, ir=None, reviews=()):
        row = copy.deepcopy(chunk or self.chunks[0])
        row["kb_chunk_id"] = row["chunk_id"]
        row["source_unit_type"] = "figure"
        row["structural_ref"] = self.gateway._trusted_structural_ref(row)
        row["source_identity"] = {}
        rows = [row]
        with patch.object(
            self.gateway,
            "load_document_ir_view",
            return_value={"source_document_id": "doc-1", "document_ir": ir or self.ir},
        ), patch.object(self.gateway, "fetch_all", return_value=list(reviews)):
            self.gateway._hydrate_structural_refs(None, rows)
        return rows

    def test_gateway_binds_text_and_never_hydrates_structure(self):
        rows = self.hydrate()
        self.assertEqual(rows[0]["source_unit_type"], "figure_text")
        self.assertEqual(rows[0]["structural_ref"]["structure_hydration_status"], "exact")
        self.assertNotIn("structure_raw", rows[0]["structural_ref"])
        self.assertEqual(rows[0]["evidence_recognition"]["human_review"], "unreviewed")
        self.assertFalse(rows[0]["evidence_recognition"]["text_layer_verified"])

    def test_exact_ir_binding_tampering_rejected(self):
        cases = [
            ("source_file_sha256", "0" * 64),
            ("ir_hash", "sha256:" + "0" * 64),
            ("parse_run_id", "other"),
            ("source_id", "other"),
        ]
        for key, value in cases:
            with self.subTest(field=key):
                ir = copy.deepcopy(self.ir)
                ir[key] = value
                self.assertEqual(self.hydrate(ir=ir), [])
        for collection, key, value in [
            ("figures", "figure_id", "other"),
            ("figures", "page_no", 8),
            ("figures", "asset_hash", "sha256:" + "0" * 64),
            ("figures", "bbox", [0, 0, 10, 10]),
            ("figures", "crop_transform", {}),
            ("figures", "extractor_receipt", {}),
            ("figures", "graph_extraction_status", "parse_failed"),
            ("figures", "graph_extraction_status", "unsupported"),
            ("figures", "graph_review_status", "rejected"),
            ("figure_nodes", "node_id", "other"),
            ("figure_nodes", "figure_id", "other"),
            ("figure_nodes", "text_hash", "sha256:" + "0" * 64),
            ("figure_nodes", "text", "changed"),
            ("figure_nodes", "bbox", [0, 0, 10, 10]),
            ("figure_nodes", "text_status", "damaged"),
        ]:
            with self.subTest(collection=collection, field=key):
                ir = copy.deepcopy(self.ir)
                ir[collection][0][key] = value
                self.assertEqual(self.hydrate(ir=ir), [])

    def test_projection_and_range_tampering_rejected(self):
        for key, value in [
            ("projection_id", "other"),
            ("parse_run_id", "other"),
            ("doc_id", "other"),
            ("page_no", 8),
            ("source_unit_id", "other"),
            ("chunk_id", "other"),
            ("evidence_text", "changed"),
            ("evidence_text_hash", "bad"),
        ]:
            with self.subTest(field=key):
                chunk = copy.deepcopy(self.chunks[0])
                chunk[key] = value
                self.assertEqual(self.hydrate(chunk), [])
        for key, value in [
            ("char_start", 1),
            ("char_end", 1),
            ("window_count", 99),
            ("node_id", "other"),
            ("figure_id", "other"),
            ("window_index", 0),
            ("text_only", False),
            ("figure_text_policy", "other"),
            ("unit_kind", "block"),
            ("page_no", 8),
            ("projection_id", "other"),
            ("window_policy", {}),
        ]:
            with self.subTest(ref_field=key):
                chunk = copy.deepcopy(self.chunks[0])
                chunk["source_ref"][key] = value
                self.assertEqual(self.hydrate(chunk), [])

    def test_each_boundary_field_is_replayed_not_trusted(self):
        for key in self.chunks[0]["source_ref"]["source_boundary_receipt"]:
            with self.subTest(field=key):
                chunk = copy.deepcopy(self.chunks[0])
                chunk["source_ref"]["source_boundary_receipt"][key] = "tampered"
                self.assertEqual(self.hydrate(chunk), [])

    def test_explicit_rejection_is_respected_but_acceptance_is_not_required(self):
        self.assertTrue(self.hydrate())
        self.assertEqual(self.hydrate(reviews=[{"figure_id": "fig-1", "decision": "rejected"}]), [])

    def test_invalid_receipt_does_not_create_any_text_chunk(self):
        for key in ["extractor_receipt", "crop_transform", "asset_hash", "bbox", "parse_run_id"]:
            with self.subTest(field=key):
                ir = copy.deepcopy(self.ir)
                ir["figures"][0].pop(key)
                self.assertFalse(any(c["chunk_kind"] == "figure_node" for c in build(ir, POLICY)["chunks"]))

    def test_model_view_never_includes_visual_order_paths(self):
        from app.services.document_source_limited_explanation_service import model_evidence_unit_view

        row = self.hydrate()[0]
        unit = {
            "unit_ref": "S1",
            "source_type": "figure_text",
            "text": row["text"],
            "structural_ref": {
                **row["structural_ref"],
                "structure_raw": "INVENTED_VISUAL_ORDER",
                "natural_language_paths": ["UNREVIEWED_PATH"],
            },
            "evidence_recognition": row["evidence_recognition"],
        }
        view = model_evidence_unit_view(unit)
        payload = json.dumps(view, ensure_ascii=False)
        self.assertNotIn("INVENTED_VISUAL_ORDER", payload)
        self.assertNotIn("UNREVIEWED_PATH", payload)
        self.assertIn("图中文字，请对照原图；不包含图中连线或路径。", payload)
        self.assertNotIn("程序识别、未人工核对", payload)
        self.assertNotIn("table_semantics", view)

    def test_old_projection_bytes_and_tables_unaffected(self):
        old = build(self.ir)
        new = build(self.ir, POLICY)
        for chunk in old["chunks"]:
            corresponding = next(c for c in new["chunks"] if c["chunk_id"] == chunk["chunk_id"])
            self.assertEqual(chunk, corresponding)
        saved = json.dumps(old, sort_keys=True)
        projection.validate_document_retrieval_projection_v3(old, document_ir=self.ir)
        self.assertEqual(saved, json.dumps(old, sort_keys=True))

    def test_accepted_graph_nodes_and_edges_keep_their_existing_path(self):
        ir = copy.deepcopy(self.ir)
        f = ir["figures"][0]
        f.update(
            graph_review_status="accepted",
            structure_review={"parse_run_id": "prun-1", "graph_hash": f["graph_hash"], "reviewer_user_id": "reviewer"},
        )
        ir["figure_edges"] = [
            {
                "figure_id": "fig-1",
                "edge_id": "edge-1",
                "from_node_id": "node-1",
                "to_node_id": "node-1",
                "condition_label": "accepted condition",
            }
        ]
        self.assertTrue(structure.graph_qa_eligible(f))
        old = build(ir)
        new = build(ir, POLICY)
        graph = [c for c in old["chunks"] if c["chunk_kind"].startswith("figure")]
        self.assertEqual(len(graph), len([c for c in new["chunks"] if c["chunk_kind"].startswith("figure")]))
        self.assertFalse(any(c["source_ref"].get("unit_kind") == "figure_node_text" for c in new["chunks"]))
        self.assertTrue(any(c["chunk_kind"] == "figure_edge" for c in graph))
        for c in graph:
            match = next(n for n in new["chunks"] if n["chunk_id"] == c["chunk_id"])
            for key in ["source_ref", "evidence_text", "search_text", "evidence_text_hash"]:
                self.assertEqual(c[key], match[key])

    def test_frozen_hash_rejects_unauthorized_enable_and_prompt_is_unchanged(self):
        frozen = contract.freeze(question="q", actor="u", session_id="s", context={}, history=[], scope={})
        old = copy.deepcopy(frozen)
        old.pop("figure_text_policy")
        old.pop("hash")
        old["hash"] = contract.digest(old)
        import inspect

        keys = inspect.signature(contract.generation_system).parameters
        old_prompt = contract.generation_system(**{k: old[k] for k in keys})
        self.assertEqual(old_prompt, contract.generation_system(**{k: frozen[k] for k in keys}))
        old["figure_text_policy"] = POLICY
        with self.assertRaisesRegex(ValueError, "frozen_mismatch"):
            contract.validate_frozen(old)

    def test_other_agent_tools_still_reject_figure_text(self):
        from app.services.agent_controlled_excerpt_tool_service import _supported_source_types

        policy = {"supported_source_types": ["paragraph", "figure_text"]}
        # Without the document's own frozen grant (old contracts, other tools) it is still rejected.
        for context in (None, {}, {"figure_text_policy": "future"}):
            with self.subTest(context=context), self.assertRaisesRegex(ValueError, "source_type_policy_invalid"):
                _supported_source_types(policy, context)
        granted = {"figure_text_policy": POLICY}
        self.assertEqual({"paragraph", "figure_text"}, _supported_source_types(policy, granted))
        self.assertEqual(
            {"paragraph", "heading", "table_row", "figure_text"},
            _supported_source_types({"supported_source_types": ["paragraph", "heading", "table_row"]}, granted),
        )
        self.assertEqual(
            {"paragraph", "heading", "table_row"},
            _supported_source_types({"supported_source_types": ["paragraph", "heading", "table_row"]}, {}),
        )

    def test_policy_cannot_be_removed_from_new_projection(self):
        bad = copy.deepcopy(self.projection)
        bad["chunk_policy"].pop("figure_text_policy")
        with self.assertRaises(ValueError):
            projection.validate_document_retrieval_projection_v3(bad, document_ir=self.ir)

    def test_table_safety_degraded_projection_keeps_existing_figure_exclusion(self):
        from app.services.document_table_page_safety_service import (
            build_table_page_safety_receipt,
            filter_document_ir_for_table_page_safety,
        )

        ir = fixture()
        for excluded_page in (2, 7):
            with self.subTest(excluded_page=excluded_page):
                receipt = build_table_page_safety_receipt(
                    excluded_page_numbers=[excluded_page],
                    checked_page_numbers=[excluded_page],
                    checked_cell_count=1,
                    minimum_similarity=0.1,
                    threshold=0.9,
                )
                filtered = filter_document_ir_for_table_page_safety(ir, receipt)
                self.assertEqual(filtered["figure_nodes"], [])
                self.assertEqual(filtered["figures"], [])
                p = projection.build_document_retrieval_projection_v3(
                    ir,
                    _annotation(ir),
                    source_document_id="doc-1",
                    parse_run_id="prun-1",
                    projection_id="drp-fixed",
                    embedding_identity={"model": "fixture", "revision": "fixture", "dimension": 8},
                    figure_text_policy=POLICY,
                    table_page_safety=receipt,
                )
                self.assertFalse(any(c["chunk_kind"].startswith("figure") for c in p["chunks"]))
                projection.validate_document_retrieval_projection_v3(
                    p, document_ir=ir, structure_annotation=_annotation(ir)
                )
