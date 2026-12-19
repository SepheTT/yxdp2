"""MinerU self-descriptions ("The image provided is a QR code ...") never reach retrieval."""
import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz

from app.parsing.types import ParseResult
from app.services import document_parse_orchestrator_service as parser
from app.services.document_parser_self_description import (
    PARSER_SELF_DESCRIPTION_POLICY,
    PARSER_SELF_DESCRIPTION_REASON,
    is_parser_self_description,
)

QR = ("The image provided is a QR code. It does not contain any text, mathematical formulas, tables, "
      "or figures that can be processed according to the OCR instructions. Therefore, no textual "
      "content can be extracted from this image.")
LINES = ("The image contains no text. The horizontal lines are stylistic or background elements and "
         "must be ignored according to the rules.")


class PageRepairAcceptanceTests(unittest.TestCase):
    def test_non_target_comparison_ignores_only_parser_no_text_placeholders(self):
        from scripts.acceptance.page_repair_evidence import non_target_evidence

        def evidence(block_id, source_type, text, page=8):
            block = dict(block_id=block_id, text=text, block_kind="text_segment",
                         source_ref={"source_type": source_type}, page_no=page)
            chunk = dict(page_no=page, evidence_text=text,
                         source_ref={"block_id": block_id, "block_kind": "text_segment"})
            return block, chunk

        placeholder = evidence("placeholder", "mineru_document_block", "[NO TEXT]")
        kept = [
            evidence("confirmed", "confirmed_document_text", "[NO TEXT]"),
            evidence("unreadable", "mineru_document_block", "[Unreadable]"),
            evidence("authored", "mineru_document_block", "Run the [NO TEXT] diagnostic."),
            evidence("target", "mineru_document_block", "Changed target prose.", page=1),
        ]

        def signatures(pairs):
            blocks, chunks = zip(*pairs)
            return non_target_evidence({"blocks": blocks}, {"chunks": chunks}, {1})

        self.assertEqual(signatures([placeholder, *kept]), signatures(kept))
        self.assertEqual(sum(signatures(kept).values()), 3)


# Real middle-machine samples, one per observed form (frozen 2026-12-15).
POSITIVES = [
    QR,
    QR.replace("from this image.", "or converted."),
    "The image provided is a QR code and does not contain any text or mathematical content suitable for "
    "OCR processing under the given instructions. Therefore, no textual content can be extracted or "
    "converted according to the specified guidelines.",
    "The image contains no text.",
    "The image contains no text or characters.",
    "The image contains no legible text or symbols.",
    LINES,
    "The image contains no discernible text or characters. The vertical line is a stylistic or background "
    "element and must be ignored according to the rules.",
    "The image is too blurry to recognize any text content.",
    "The image contains no legible text or characters. According to Rule 4 (Edge Noise Strategy), since the "
    "ground truth is not clearly visible, the OCR should output nothing.\n\nTherefore, the corrected OCR text "
    "is:\n\n```text\n[No text detected]",
    "The image contains a standard ruler line, which is a graphical representation rather than a textual "
    "display. According to the instructions, non-text figures/diagrams are to be ignored. Therefore, the "
    "correct OCR output is empty.\n\n(No text to output)",
    "The image contains no text. The OCR result \"1\" is a hallucination and does not correspond to any "
    "content in the source image. Therefore, the corrected OCR text is:\n\n```text\n[No text detected]",
    "The image contains a graphical representation of a ruler, but no textual content is present to extract.",
    "The image contains a standard ruler, which is designed to have text at all the bottom of the image. "
    "There is no actual text or punctuation present in the image that should be transcribed as it.",
    "The image displays a complex organic molecule with fused rings, including indole and cyclohexane "
    "derivatives. The structure contains stereochemical indicators (e.g., -Z, +Z, -O) and substituents "
    "(e.g., n, z, H). No readable text or reaction conditions are present.",
    "[QR Code]", " [QR CODE] ", "[NO TEXT]", "[No text]", "[No text detected]", "[Barcode]", "[EMPTY]",
]
NEGATIVES = [
    # Authored English prose (plan review counter-examples).
    "The image below shows the QR code used to verify the authenticity of this product.",
    "The image must be legible to ensure accurate identification of the device.",
    "The image was too blurry to permit reliable assessment of the lesion.",
    "The image was processed using OCR to extract the patient information.",
    # Keyword alone is never enough; prose around a template is not the template.
    "The image contains no text. Patients should scan the QR code on the carton before use.",
    "See the QR code. The image is too blurry to recognize any text content.",
    "Contains no text",
    # Any CJK character keeps the block.
    "The image contains no text. 请扫描二维码。",
    "扫描二维码 [QR Code]",
    # "Text exists but unreadable" placeholders are a quality signal and stay.
    "[Unreadable]", "[Illegible]", "[Logo]", "[Contraindications]",
    "",
]


class MatcherTests(unittest.TestCase):
    def test_observed_parser_forms_match(self):
        for text in POSITIVES:
            with self.subTest(text=text[:60]):
                self.assertTrue(is_parser_self_description(text))

    def test_authored_text_and_partial_forms_never_match(self):
        for text in NEGATIVES:
            with self.subTest(text=text[:60]):
                self.assertFalse(is_parser_self_description(text))


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "source.pdf"
        with fitz.open() as pdf:
            pdf.new_page().insert_text((72, 72), "scanned")
            pdf.save(self.path)
        self.source_hash = hashlib.sha256(self.path.read_bytes()).hexdigest()

    def _item(self, item_id, kind, y, text):
        return {"item_id": item_id, "type": kind, "page_idx": 0, "bbox": [100, y, 900, y + 40],
                "content": {"text": text}}

    def build(self, items, *, cleanup_policy="current"):
        from app.services.document_distillation_ir_service import build_document_ir
        from app.services.document_distillation_pipeline import build_source_packet
        from app.services.document_retrieval_projection_service import (
            build_document_retrieval_projection_v3,
            parser_self_description_chunk_policy,
            validate_document_retrieval_projection_v3,
        )
        from app.services.document_structure_annotation_service import build_document_structure_annotation

        raw = {"schema_version": "mineru_structured_content/v1", "pagination_trusted": True,
               "pages": [{"page_idx": 0, "items": items}], "tables": []}
        text = "\n".join(item["content"]["text"] for item in items)
        parsed = ParseResult(text=text, pages=[{"page_no": 1, "text": text}], total_pages=1, ocr_pages=1,
                             parse_status="success", metadata={"structured_content": raw})
        plan = parser.build_parse_plan(source_path=self.path, requested_strategy="mineru_table_first",
                                       ocr_transmission_authorized=True)
        with patch.object(parser, "parse_pdf_routed", return_value=parsed):
            parsed = parser.execute_parse_plan(source_path=self.path, plan=plan, allow_table_page_degradation=True)
        manifest = {"source_id": "d", "source_title": "t", "source_file_sha256": self.source_hash,
                    "parse_run_id": "p", "parse_strategy": "mineru_table_first"}
        packet, _ = build_source_packet(manifest, parsed)
        ir = build_document_ir(manifest=manifest, source_packet=packet, parsed=parsed, source_path=self.path)
        annotation = build_document_structure_annotation(ir, source_document_id="d", parse_run_id="p",
                                                         annotation_id="a")
        projection = build_document_retrieval_projection_v3(
            ir, annotation, source_document_id="d", parse_run_id="p", projection_id="v",
            embedding_identity={"model": "fixture", "revision": "1", "dimension": 8},
            cleanup_policy=cleanup_policy)
        validate_document_retrieval_projection_v3(projection, document_ir=ir, structure_annotation=annotation)
        if cleanup_policy == "legacy":
            self.assertEqual(
                projection["chunk_policy"].get("parser_self_description_policy"),
                parser_self_description_chunk_policy(ir).get("parser_self_description_policy"),
            )
        return ir, annotation, projection

    def test_self_description_excluded_with_reason_and_heading_context_dropped(self):
        body = "Store below 25 degrees and keep out of reach of children."
        ir, annotation, projection = self.build([
            self._item("i1", "title", 100, LINES),
            self._item("i2", "text", 200, body),
            self._item("i3", "text", 300, QR),
            self._item("i4", "text", 400, "[QR Code]"),
        ], cleanup_policy="legacy")
        texts = [chunk["evidence_text"] for chunk in projection["chunks"]]
        self.assertEqual(texts, [body])
        self.assertEqual(projection["chunk_policy"]["parser_self_description_policy"],
                         PARSER_SELF_DESCRIPTION_POLICY)
        reasons = [unit["reason"] for unit in projection["excluded_units"]]
        self.assertEqual(reasons.count(PARSER_SELF_DESCRIPTION_REASON), 3)
        # The self-description that became a heading cannot reach search text.
        chunk = projection["chunks"][0]
        self.assertNotIn("The image", chunk["search_text"])
        self.assertEqual(chunk["section_path_json"], [])
        self.assertIsNone(chunk["semantic_parent_id"])
        # IR keeps the parser text verbatim for traceability.
        self.assertIn(QR, [block.get("text") for block in ir["blocks"]])

    def test_document_without_self_description_keeps_projection_identity(self):
        from app.services.document_retrieval_projection_service import projection_v3_identity_hash
        _ir, annotation, projection = self.build([
            self._item("i1", "text", 100, "The image below shows the QR code used to verify the product."),
        ])
        self.assertNotIn("parser_self_description_policy", projection["chunk_policy"])
        self.assertEqual(len(projection["chunks"]), 1)
        policy = {**projection["chunk_policy"], "parser_self_description_policy": PARSER_SELF_DESCRIPTION_POLICY}
        self.assertNotEqual(
            projection["projection_identity_hash"],
            projection_v3_identity_hash(
                document_ir_hash=projection["document_ir_hash"], annotation_hash=annotation["annotation_hash"],
                chunk_policy=policy, lexical_analyzer_version=projection["lexical_analyzer_version"],
                embedding_identity=projection["embedding_identity"]),
        )

    def test_validator_rejects_returned_self_description_and_unknown_policy(self):
        from app.services import document_retrieval_projection_service as projection_service
        from app.services.document_distillation_scope import canonical_hash

        ir, annotation, projection = self.build([
            self._item("i1", "text", 100, "Keep in a dry place."),
            self._item("i2", "text", 200, QR),
        ])
        tampered = copy.deepcopy(projection)
        tampered["chunk_policy"]["parser_self_description_policy"] = "other/v0"
        with self.assertRaisesRegex(projection_service.ProjectionV3Error, "policy_unsupported"):
            projection_service.validate_document_retrieval_projection_v3(
                tampered, document_ir=ir, structure_annotation=annotation)
        # A projection built without the rule returns the QR text; claiming the
        # policy for it (with consistent identity and hash) must still fail.
        with patch.object(projection_service, "projection_parser_self_description_ids", return_value=set()):
            legacy = projection_service.build_document_retrieval_projection_v3(
                ir, annotation, source_document_id="d", parse_run_id="p", projection_id="v",
                embedding_identity={"model": "fixture", "revision": "1", "dimension": 8},
                cleanup_policy="legacy")
        self.assertIn(QR, [chunk["evidence_text"] for chunk in legacy["chunks"]])
        legacy["chunk_policy"]["parser_self_description_policy"] = PARSER_SELF_DESCRIPTION_POLICY
        legacy["projection_identity_hash"] = projection_service.projection_v3_identity_hash(
            document_ir_hash=legacy["document_ir_hash"], annotation_hash=legacy["annotation_hash"],
            chunk_policy=legacy["chunk_policy"], lexical_analyzer_version=legacy["lexical_analyzer_version"],
            embedding_identity=legacy["embedding_identity"])
        legacy["projection_hash"] = canonical_hash(projection_service._projection_v3_hash_payload(legacy))
        with self.assertRaisesRegex(projection_service.ProjectionV3Error, "parser_self_description_returned"):
            projection_service.validate_document_retrieval_projection_v3(
                legacy, document_ir=ir, structure_annotation=annotation)
    def test_ingest_request_identity_matches_built_projection(self):
        """canonical_ingest computes the requested identity before building; both must agree."""
        from unittest.mock import MagicMock
        from app.services import canonical_ingest_service as ingest
        from app.services import document_retrieval_projection_repository_service as projection_repo
        from app.services import document_structure_annotation_repository_service as annotation_repo

        class Stop(Exception):
            pass

        for items in ([self._item("i1", "text", 100, "Keep dry."), self._item("i2", "text", 200, QR)],
                      [self._item("i1", "text", 100, "Keep dry.")]):
            ir, _annotation, _projection = self.build(items)
            with patch.object(ingest.requests, "record_incremental_request_identity") as record, \
                    patch.object(ingest.requests, "record_stage"), \
                    patch.object(ingest, "fetch_one", return_value=None), \
                    patch.object(annotation_repo, "persist_structure_annotation"), \
                    patch.object(ingest, "_embedding_identity_from_settings",
                                 return_value={"model": "fixture", "revision": "1", "dimension": 8}), \
                    patch.object(ingest, "_find_projection_for_determinism_check", return_value=None), \
                    patch.object(projection_repo, "persist_retrieval_projection", side_effect=Stop):
                with self.assertRaises(Stop):  # reached only when identities matched
                    ingest._resolve_v3_derived_layers(
                        MagicMock(), claimed={"request_id": "r"}, document={"doc_id": "d"}, document_ir=ir,
                        table_page_safety=None, parse_run_id="p", parse_fact_identity_hash="h",
                        operation="projection_repair", lease_owner_token="t", lease_epoch=1,
                        projection_write_token="w", heartbeat=MagicMock())
            requested = [call.kwargs["requested_projection_identity_hash"] for call in record.call_args_list
                         if "requested_projection_identity_hash" in call.kwargs]
            self.assertEqual(len(requested), 1)


if __name__ == "__main__":
    unittest.main()
