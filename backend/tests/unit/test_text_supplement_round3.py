"""Browser defect regressions: cross-language replay, privacy, geometry and sections."""

import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services import document_source_limited_explanation_service as limited
from app.services import text_supplement_service as service
from app.services.text_supplement_contract import *
from app.services.document_evidence_status_service import block_snapshot, validate_snapshot
from backend.tests.unit.test_text_supplement import ir, operation, range_for

FIXTURES = Path(__file__).parents[1] / "fixtures/text_supplement"


class BrowserRegressionTests(unittest.TestCase):
    def test_python_producer_matches_shared_node_fixtures(self):
        cases = json.loads((FIXTURES / "review-view.json").read_text())
        self.assertEqual([c["name"] for c in cases], ["ordinary", "supplement", "mixed", "figure"])
        for case in cases:
            with self.subTest(case=case["name"]):
                result = [limited.model_evidence_unit_view(u) for u in case["evidence"]["units"]]
                for unit in result:
                    unit.pop("recognition_policy", None)
                self.assertEqual(result, case["evidence_model_view"]["units"])

    def test_receipt_details_never_enter_projection_host_or_model_evidence(self):
        from backend.tests.unit.test_document_rag_vnext_builders import _document_ir, _annotation
        from app.services import document_retrieval_projection_service as projection
        from app.services.document_source_public_view import source_view

        base = _document_ir()
        b = base["blocks"][0]
        b["source_ref"] = {"source_type": "mineru_document_block"}
        u = next(x for x in units_for_page(base, b["page_no"]) if x["unit_id"] == b["block_id"])
        p = operation(text="保密边界回归")
        p.update(
            page_no=b["page_no"],
            anchor={
                "relation": "inside",
                "anchor_unit_id": u["unit_id"],
                "anchor_hash": u["block_hash"],
                "offset": 1,
                "context_hash": inside_context_hash(u["text"], 1),
                "sequence": 0,
            },
        )
        p["confirmation_receipt"].update(
            draft_id="PRIVATE_DRAFT",
            render_id="PRIVATE_IMAGE",
            confirmed_by={"display_name": "PRIVATE_NAME", "user_id": "PRIVATE_ACCOUNT"},
            authorization_id="PRIVATE_AUTH",
        )
        p["confirmation_receipt"]["receipt_hash"] = canonical_hash(p["confirmation_receipt"])
        fixed = apply_operations(base, [p])
        self.assertNotIn(
            "confirmation_receipt", json.dumps([b.get("text_supplement_segments") for b in fixed["blocks"]])
        )
        self.assertIn("PRIVATE_DRAFT", json.dumps(fixed[MANIFEST_KEY]))  # library-only frozen ledger
        proj = projection.build_document_retrieval_projection_v3(
            fixed,
            _annotation(fixed),
            source_document_id="doc-1",
            parse_run_id="prun-1",
            projection_id="p",
            embedding_identity={"model": "fixture", "revision": "r", "dimension": 8},
        )
        projection.validate_document_retrieval_projection_v3(
            proj, document_ir=fixed, structure_annotation=_annotation(fixed)
        )
        proof = next(
            c["source_ref"]["source_boundary_receipt"]
            for c in proj["chunks"]
            if (c["source_ref"].get("source_boundary_receipt") or {}).get("contract_version") == "mineru_source_bound/v1"
        )
        candidate = {
            "doc_id": "doc-1",
            "parse_run_id": "prun-1",
            "projection_id": "p",
            "chunk_id": "c",
            "evidence_text_hash": "h",
        }
        status = block_snapshot(candidate, proof)
        validate_snapshot(
            status,
            {"chunk_id": "c", "content_hash": "h"},
            {"document_id": "doc-1", "parse_run_id": "prun-1", "projection_id": "p"},
        )
        host = {
            "units": [{"unit_ref": "r", "text": "正文", "source_type": "paragraph", "evidence_recognition": status}]
        }
        model = limited.model_evidence_unit_view(host["units"][0])
        payload = json.dumps([proj, host, model, source_view(host["units"][0])])
        for word in (
            "PRIVATE_",
            "confirmed_by",
            "render_id",
            "draft_id",
            "authorization_id",
            "confirmation_receipt",
            "display_name",
        ):
            self.assertNotIn(word, payload)
        self.assertNotIn("receipt_hash", json.dumps(proof))
        changed = copy.deepcopy(proj)
        target = next(
            c
            for c in changed["chunks"]
            if (c["source_ref"].get("source_boundary_receipt") or {}).get("contract_version") == "mineru_source_bound/v1"
        )
        target["source_ref"]["source_boundary_receipt"]["parser_text_hash"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            projection.validate_document_retrieval_projection_v3(
                changed, document_ir=fixed, structure_annotation=_annotation(fixed)
            )

    def test_chat_sourceqa_and_skill_tool_outputs_exclude_private_ledger(self):
        from app.services.agent_controlled_excerpt_tool_service import _public_units
        from app.services.source_qa_model_view import compact_source
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
        from backend.tests.unit.test_search_skill_kb_tool_builder import _gateway_bundle

        base = ir()
        p = operation(text="正文")
        p["confirmation_receipt"].update(
            draft_id="PRIVATE_DRAFT", render_id="PRIVATE_IMAGE", confirmed_by={"display_name": "PRIVATE_NAME"}
        )
        fixed = apply_operations(base, [p])
        block = next(b for b in fixed["blocks"] if b["text"] == "正文")
        boundary = retrieval_source_boundary(block)
        hit = {
            "doc_id": "doc",
            "doc_title": "资料",
            "page_no": 1,
            "paragraph_id": "block:b",
            "chunk_id": "c",
            "candidate_id": "r",
            "source_type": "paragraph",
            "text": "正文",
            "parse_run_id": "p",
            "projection_id": "v",
            "evidence_text_hash": "h",
            "source_ref": {"source_boundary_receipt": boundary},
        }
        hit["evidence_recognition"] = block_snapshot(hit, boundary)
        visible = _public_units([hit], {"medical_document_evidence": True, "complete_evidence_model_view": True})
        qa = compact_source(visible[0])
        with patch("app.services.document_retrieval_gateway.search", return_value=_gateway_bundle([hit])):
            skill = build_search_skill_kb_payload_executor(
                object(), skill_id="s", bound_doc_ids=["doc"], linearrag_trace=[], actor_user_id="u"
            )({"query": "正文", "_runtime_general_run_id": "run"})
        rendered = json.dumps([visible, qa, skill])
        for value in ("PRIVATE_", "confirmed_by", "draft_id", "render_id", "confirmation_receipt"):
            self.assertNotIn(value, rendered)

    def test_geometry_no_rotation_and_m36_page5_sideways_text(self):
        # Original M36 p5: 842×595, /Rotate=0; rotate the display, not the source.
        for width, height in ((595, 842), (842, 595)):
            image = {
                "width_px": width * 2,
                "height_px": height * 2,
                "pdf_rotation": 0,
                "render_spec": {"page_rect": [0, 0, width, height], "scale": 2},
            }
            item = {"bbox": [763, 0, 836, 438], "bbox_space": "mineru_normalized_1000"}
            self.assertEqual(page_image_bbox(item, image), ([763, 0, 836, 438], "identity"))
            image["width_px"] += 10
            self.assertEqual(page_image_bbox(item, image), (None, None))

    def test_editor_boxes_bind_the_same_pdf_bytes(self):
        base = ir()
        base["source_file_sha256"] = "source-hash"
        base["blocks"][0].update(bbox=[100, 200, 300, 400], bbox_space="mineru_normalized_1000")
        image = {
            "source_file_sha256": "source-hash",
            "width_px": 1190,
            "height_px": 1684,
            "pdf_rotation": 0,
            "render_spec": {"page_rect": [0, 0, 595, 842], "scale": 2},
        }
        self.assertEqual(units_for_page(base, 1, page_image=image)[0]["coordinate_status"], "verified")
        image["source_file_sha256"] = "other-file"
        self.assertEqual(units_for_page(base, 1, page_image=image)[0]["coordinate_status"], "unknown")

    def test_pdf_rotate_requires_and_transforms_known_source_frame(self):
        expected = {90: [600, 100, 800, 300], 180: [700, 600, 900, 800], 270: [200, 700, 400, 900]}
        for rotation in (90, 180, 270):
            width, height = (842, 595) if rotation in (90, 270) else (595, 842)
            spec = {"page_rect": [0, 0, width, height], "scale": 2, "unrotated_page_size": [595, 842]}
            image = {"width_px": width * 2, "height_px": height * 2, "pdf_rotation": rotation, "render_spec": spec}
            item = {"bbox": [100, 200, 300, 400], "bbox_space": "mineru_normalized_1000"}
            self.assertEqual(page_image_bbox(item, image), (None, None))
            item["source_page_size"] = [595, 842]
            self.assertEqual(page_image_bbox(item, image), (expected[rotation], f"rotate_{rotation}"))

    def test_m36_inline_bracket_heading_starts_independent_unit(self):
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields

        base = json.loads((FIXTURES / "m36-accept-ir.json").read_text())
        target = next(b for b in base["blocks"] if b.get("page_no") == 5 and "雌性和雌性(1)" in b.get("text", ""))
        offset = target["text"].index("雌性和雌性(1)") + len("雌性和雌性")
        u = next(u for u in units_for_page(base, 5) if u["unit_id"] == target["block_id"])
        p = operation(text="【贮藏】密闭保存。【包装】")
        p.update(
            page_no=5,
            anchor={
                "relation": "inside",
                "anchor_unit_id": u["unit_id"],
                "anchor_hash": u["block_hash"],
                "offset": offset,
                "context_hash": inside_context_hash(u["text"], offset),
                "sequence": 0,
            },
        )
        fixed = apply_operations(base, [p])
        blocks = fixed["blocks"]
        inserted = next(i for i, b in enumerate(blocks) if b["text"] == p["text"])
        self.assertTrue(blocks[inserted - 1]["text"].endswith("雌性和雌性"))
        self.assertTrue(blocks[inserted + 1]["text"].startswith("(1)"))
        self.assertEqual(
            [b for b in blocks if b.get("page_no") != 5],
            [b for b in base["blocks"] if b.get("page_no") != 5],
        )

        def reading_order(block):
            return block.get("page_no", 0), block.get("page_order_index", 0)

        self.assertEqual(
            "".join(b["text"] for b in sorted(blocks, key=reading_order)),
            "".join(
                (
                    b["text"]
                    if b["block_id"] != target["block_id"]
                    else b["text"][:offset] + p["text"] + b["text"][offset:]
                )
                for b in sorted(base["blocks"], key=reading_order)
            ),
        )
        rebuild_document_ir_derived_fields(fixed)
        annotation = build_document_structure_annotation(
            fixed, source_document_id=base["source_id"], parse_run_id=base["parse_run_id"], annotation_id="m36-round3"
        )
        labels = [n.get("label") for n in annotation["structure_nodes"]]
        self.assertIn("贮藏", labels)
        self.assertIn("包装", labels)
        stored = fixed[MANIFEST_KEY][-1]
        inverse = {
            "page_no": 5,
            "operation_kind": "revert",
            "operation_id": "undo:1",
            "reverts_operation_id": stored["operation_id"],
            "inverse": stored["inverse"],
            "comparison_regions": p["comparison_regions"],
            "bbox_space": BBOX_SPACE,
        }
        reverted = apply_operations(fixed, [inverse])
        self.assertEqual(
            {b["block_id"]: b["text"] for b in reverted["blocks"]}, {b["block_id"]: b["text"] for b in base["blocks"]}
        )

    def test_whole_paragraph_preselection_counts_and_preserves_only_changed_text(self):
        base = ir()
        base["blocks"][0]["text"] = "原" * 150 + "错" + "尾" * 150
        p = operation(base, text="原" * 150 + "正" + "尾" * 150, kind="correct_text")
        p.update(anchor=None, ranges=[range_for(base, "a", 0, 301)])
        self.assertEqual(changed_codepoints(p), 1)
        scattered = {**p, "text": "新" + p["ranges"][0]["expected_text"][1:-1] + "末"}
        self.assertEqual(changed_codepoints(scattered), 2)
        check_draft_hard_limits(p)
        minimal = narrow_correction(p)
        self.assertEqual(
            (minimal["ranges"][0]["start"], minimal["ranges"][0]["end"], minimal["text"]), (150, 151, "正")
        )
        self.assertEqual(apply_operations(base, [minimal])["blocks"][0]["text"], p["text"])

    def test_version_actor_uses_display_name_without_id_fallback(self):
        with patch.object(service, "fetch_one", return_value={"display_name": "王药师", "username": "admin"}):
            self.assertEqual(service.actor_name(None, "opaque-account"), "王药师")
        with patch.object(service, "fetch_one", return_value=None):
            self.assertNotIn("opaque-account", service.actor_name(None, "opaque-account"))
