from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fitz

from app.core.database import dumps_json, loads_json
from app.services import canonical_ingest_service as canonical
from app.services import document_ingest_contract as contract
from app.services import document_page_text_repair_service as repair
from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
from app.services.document_ocr_quality import pdf_source_units
from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.document_structure_repair_service import build_repaired_ir_bundle


def _block(key, page, order, text, *, kind="text_segment"):
    return {
        "block_id": key, "page_no": page, "page_order_index": order, "order_index": order,
        "block_kind": kind, "role_hint": "body", "text": text, "text_hash": repair.text_sha256(text),
        "block_hash": repair.text_sha256(text),
    }


def _project(ir, projection_id):
    parse_run_id = ir["parse_run_id"]
    annotation = build_document_structure_annotation(
        ir, source_document_id="doc", parse_run_id=parse_run_id, annotation_id="dsa-" + parse_run_id,
    )
    return build_document_retrieval_projection_v3(
        ir, annotation, source_document_id="doc", parse_run_id=parse_run_id, projection_id=projection_id,
        file_id="file", embedding_identity={"model": "fixture", "revision": "one", "dimension": 8},
    )


class DocumentPageTextRepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "synthetic.pdf"
        with fitz.open() as pdf:
            for text in ("Alpha\nConfirm limits under 12.0 mg.\nBravo", "Unchanged page."):
                pdf.new_page().insert_text((72, 72), text)
            pdf.save(self.source)
        source_hash = repair.sha256_uri(self.source.read_bytes())
        self.base = rebuild_document_ir_derived_fields({
            "schema_version": "document_ir/v3", "parse_run_id": "old", "source_file_sha256": source_hash,
            "page_semantics": "physical_page", "parser_backend": "pymupdf", "parser_sources": ["pymupdf"],
            "source_alignment_contract_version": "source/v1", "source_fragment_repair_version": "fragment/v1",
            "page_order_contract_version": "order/v1",
            "blocks": [_block("a", 1, 1, "Alpha"), _block("b", 1, 2, "Bravo"), _block("c", 2, 1, "Unchanged page.")],
        })
        self.identity = {
            "doc_id": "doc", "file_id": "file", "source_sha256": source_hash,
            "parse_run_id": "old", "projection_id": "p-old", "ir_hash": self.base["ir_hash"],
        }
        self.document = {
            "doc_id": "doc", "source_file_id": "file", "file_sha256": source_hash, "is_searchable": True,
            "retrieval_tier": "canonical", "active_parse_run_id": "old", "active_retrieval_projection_id": "p-old",
        }
        self.approval = {
            "identity": self.identity, "pages": [{
                "page_no": 1, "mode": "insert", "source": "rapidocr_candidate_verified",
                "engine_version": "rapidocr/test", "ocr_config": {"red_channel": True},
                "confirmed_by": "reviewer", "before_anchor": "Alpha", "after_anchor": "Bravo",
                "render": repair.render_page_for_review(self.source, 1, source_hash)[0],
                "candidate_text": "Confirm limits under 12.0 mg.", "confirmed_text": "Confirm limits under 12.0 mg.",
            }],
        }
        self.sign()

    def sign(self):
        for page in self.approval["pages"]:
            for key in ("candidate", "confirmed"):
                page[key + "_sha256"] = repair.text_sha256(page[key + "_text"])
        self.approval["confirmation_hash"] = repair.confirmation_hash(self.approval)

    def derive(self, *, raw=None):
        repair._check_approval(self.approval)
        new = repair._derive_ir(self.base, self.approval, raw)
        new["parse_run_id"] = "new"
        return rebuild_document_ir_derived_fields(new)

    def replace_approval(self):
        self.approval["pages"][0].update(
            mode="replace", before_anchor="", after_anchor="", whole_page_reviewed=True,
            near_total_loss_confirmed=True,
        )
        self.sign()

    def test_build_native_bundle_without_raw_and_replay_exact_evidence(self):
        row = {
            "source_document_id": "doc", "source_file_id": "file", "source_file_sha256": self.identity["source_sha256"],
            "base_parse_run_id": "old", "base_document_ir_hash": self.identity["ir_hash"], "raw_artifact_hash": "",
            "repair_kind": "page_text", "repair_payload_json": dumps_json(self.approval),
            "repair_hash": self.approval["confirmation_hash"],
        }
        with (
            patch("app.services.document_structure_repair_service.fetch_one", return_value=row),
            patch("app.services.document_structure_repair_service.load_document_ir", return_value={"document_ir": self.base}),
            patch.object(repair, "_source_path", return_value=self.source),
        ):
            bundle = build_repaired_ir_bundle(MagicMock(), repair_id="repair", document=self.document, new_parse_run_id="new")
        new = bundle["document_ir"]
        self.assertIsNone(bundle["raw_ocr_payload"])
        self.assertEqual(new["parser_sources"], ["pymupdf", "reviewed_page_text_repair"])
        self.assertEqual(new["page_coverage"]["missing_page_numbers"], [])
        self.assertEqual(repair._ordered_blocks(new, 2), repair._ordered_blocks(self.base, 2))
        old_projection, projection = _project(self.base, "p-old"), _project(new, "p-new")
        repair._verify_repaired_evidence(self.base, old_projection, new, projection, self.approval, None)
        patched = next(c for c in projection["chunks"] if "page_text_repair" in c["source_ref"])
        self.assertEqual(patched["evidence_text"], self.approval["pages"][0]["confirmed_text"])
        self.assertEqual(patched["source_ref"]["page_text_repair"]["source"], "rapidocr_candidate_verified")
        self.assertEqual(patched["source_ref"]["locator"], "page:1")
        self.assertTrue(next(u.machine for u in pdf_source_units(new, is_pdf=True) if "Confirm limits" in u.text))
        projection["chunks"].remove(patched)
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_target_evidence_incomplete"):
            repair._verify_repaired_evidence(self.base, old_projection, new, projection, self.approval, None)

    def test_insert_rejects_duplicate_and_nonadjacent_anchor_without_source_text_in_error(self):
        self.base["blocks"].append(_block("dup", 1, 3, "Alpha"))
        with self.assertRaisesRegex(repair.PageTextRepairError, "^page_repair_anchor_not_unique$"):
            self.derive()
        self.base["blocks"].pop()
        self.base["blocks"][1]["page_order_index"] = 3
        self.base["blocks"].append(_block("intervening", 1, 2, "Existing text"))
        with self.assertRaisesRegex(repair.PageTextRepairError, "^page_repair_anchor_not_adjacent$"):
            self.derive()

    def test_visual_cross_column_requires_confirmed_nonoverlapping_bbox_and_raw_binding(self):
        table = {"table_id": "t", "page_no": 1, "page_order_index": 2, "source_item_ids": ["raw-table"]}
        self.base["tables"] = [table]
        self.base["blocks"][1]["page_order_index"] = 3
        raw = {"pages": [{"page_idx": 0, "items": [{"item_id": "raw-table", "bbox": [0, 100, 450, 700]}]}]}
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_table_figure_boundary"):
            self.derive(raw=raw)
        page = self.approval["pages"][0]
        page["bbox"] = [650, 350, 900, 410]
        self.sign()
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_table_figure_boundary"):
            repair._derive_ir(self.base, self.approval)
        new = repair._derive_ir(self.base, self.approval, raw)
        self.assertEqual(new["tables"], self.base["tables"])
        self.assertEqual(new["blocks"][1]["bbox"], page["bbox"])
        page["bbox"] = [350, 350, 800, 410]
        self.sign()
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_table_figure_boundary"):
            repair._derive_ir(self.base, self.approval, raw)

    def test_whole_page_only_with_review_severe_loss_and_no_structure(self):
        self.replace_approval()
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_not_near_total_loss"):
            self.derive()
        old = _block("bad", 1, 1, "???")
        self.base["blocks"] = [old, self.base["blocks"][-1]]
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_old_block_review_required"):
            self.derive()
        reviews = [{"block_id": "bad", "block_sha256": "sha256:previous",
                    "disposition": "image_margin_confirmed", "reason": "Verified visible watermark."}]
        self.approval["pages"][0]["replace_old_blocks"] = reviews
        self.sign()
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_old_block_changed"):
            self.derive()
        reviews[0]["block_sha256"] = repair.canonical_hash(old)
        self.sign()
        result = self.derive()
        self.assertNotIn("bad", {b["block_id"] for b in result["blocks"]})
        self.base["figures"] = [{"figure_id": "fg", "page_no": 1}]
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_table_figure_boundary"):
            self.derive()

    def test_signatures_bind_confirmation_and_original_file(self):
        page = self.approval["pages"][0]
        page["confirmed_text"] += " changed"
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_text_hash_mismatch"):
            repair._check_approval(self.approval)
        self.sign()
        self.source.write_bytes(b"different")
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_source_changed"):
            repair.render_page_for_review(self.source, 1, self.identity["source_sha256"])

    def test_service_validates_manual_transcription_against_the_original_candidate(self):
        page, = self.approval["pages"]
        page["source"] = "manual_transcription"
        config = page.pop("ocr_config")
        version = page.pop("engine_version")
        self.sign()
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_candidate_source_mismatch"):
            repair._check_approval(self.approval)

        page.update(candidate_source="rapidocr_candidate_verified", engine_version=version, ocr_config=config)
        for confirmed in (page["candidate_text"], "Confirm limits\nunder 12.0 mg."):
            with self.subTest(confirmed=confirmed):
                page["confirmed_text"] = confirmed
                self.sign()
                with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_manual_matches_candidate"):
                    repair._check_approval(self.approval)

        page["confirmed_text"] = "Confirm limits under 13.0 mg."
        self.sign()
        repair._check_approval(self.approval)
        proof = repair._new_block(page, self.identity, self.approval["confirmation_hash"])["source_ref"]["page_text_repair"]
        self.assertEqual(proof["candidate_sha256"], page["candidate_sha256"])
        self.assertEqual(proof["candidate_source"], "rapidocr_candidate_verified")
        self.assertEqual(proof["engine_version"], version)
        self.assertEqual(proof["ocr_config"], config)

        del page["engine_version"]
        self.sign()
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_engine_version_required"):
            repair._check_approval(self.approval)
        page["candidate_text"] = ""
        self.sign()
        repair._check_approval(self.approval)
        page["source"] = "rapidocr_candidate_verified"
        self.sign()
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_candidate_incomplete"):
            repair._check_approval(self.approval)

    def test_pdf_native_source_replays_visible_text_and_engine_on_original_page(self):
        extracted = repair.native_text_for_review(self.source, 1, self.identity["source_sha256"])
        self.assertEqual(extracted["status"], "complete")
        page = self.approval["pages"][0]
        page.update(source="pdf_native_text", engine_version=extracted["engine_version"], candidate_text=extracted["text"])
        with repair._open_pdf(self.source, self.identity["source_sha256"]) as pdf:
            repair._check_native_page(pdf, page)
            page["candidate_text"] = page["confirmed_text"]
            with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_native_candidate_changed"):
                repair._check_native_page(pdf, page)
            page["candidate_text"] = extracted["text"]
            page["confirmed_text"] = "Confirm limits under 120 mg."
            with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_native_text_not_unique"):
                repair._check_native_page(pdf, page)
            page["engine_version"] = "other"
            with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_native_engine_changed"):
                repair._check_native_page(pdf, page)
        with fitz.open() as hidden:
            hidden.new_page().insert_text((72, 72), "Invisible overlay.", render_mode=3)
            self.assertEqual(repair.native_text_for_review(self.source, 99, self.identity["source_sha256"])["status"], "incomplete")
            with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_native_layer_not_visible"):
                repair._native_text(hidden, 1)

    def test_activated_or_resumed_readback_failure_uses_exact_rollback(self):
        conn = MagicMock()
        with (
            patch.object(repair, "verify_document", side_effect=OSError("details suppressed")),
            patch.object(repair, "rollback_document", return_value={"status": "rolled_back"}) as rollback,
        ):
            for status in ("activated", "already_activated"):
                result = repair._verify_after_activation(conn, self.approval, success_status=status)
                self.assertEqual(result, {"status": "rolled_back", "code": "page_repair_post_activation_check_failed"})
            self.assertEqual(rollback.call_count, 2)

    def test_page_repair_derives_from_frozen_policy_with_no_parser_retry(self):
        repair_record = {"repair_kind": "page_text", "base_parse_run_id": "old", "source_document_id": "doc",
                         "repair_hash": self.approval["confirmation_hash"]}
        frozen_policy = {"effective_strategy": "mineru_table_first", "external_transmission_authorized": True}
        old_run = {"parse_fact_identity_hash": "sha256:old-fact", "parser_backend": "mineru",
                   "parse_policy_snapshot_json": dumps_json(frozen_policy), "source_file_id": "file",
                   "parse_strategy": "mineru_table_first", "source_file_sha256": self.identity["source_sha256"]}
        bundle = {"manifest": {}, "source_packet": {}, "document_ir": self.derive(),
                  "coverage_ledger": {}, "structural_packet": {}, "structure_map": {}, "raw_ocr_payload": None}
        resolved = {"snapshot": {"effective_strategy": "fast"}, "warning_codes": ["policy_degraded"],
                    "effective_strategy": "fast"}
        with (
            patch.object(canonical, "fetch_one", side_effect=[repair_record, old_run]),
            patch.object(canonical, "execute") as db_write,
            patch.object(canonical.requests, "record_incremental_request_identity"),
            patch.object(canonical.requests, "record_stage") as record_stage,
            patch.object(canonical.ir_repo, "persist_document_ir", return_value={"artifact_paths": {}}),
            patch("app.services.document_structure_repair_service.build_repaired_ir_bundle", return_value=bundle),
            patch("app.services.document_parse_orchestrator_service.persist_document_ir_rows"),
            patch("app.services.document_parse_orchestrator_service.persist_page_coverage"),
        ):
            _, _, reused, identity = canonical._resolve_parse_run(
                MagicMock(), claimed={"request_id": "req", "structure_repair_id": "dsr",
                                      "expected_old_active_parse_run_id": "old"},
                document=self.document, operation=contract.OPERATION_STRUCTURE_REPAIR,
                identity_hash="sha256:new-policy-input", parse_fact_identity_hash="sha256:new-policy-fact",
                resolved_policy=resolved, source_path=self.source, owner_token="owner", lease_epoch=1,
                write_token="token", heartbeat=MagicMock(),
            )
        expected = contract.structure_repair_parse_fact_identity_hash(
            base_parse_fact_identity_hash=old_run["parse_fact_identity_hash"], repair_hash=repair_record["repair_hash"],
        )
        self.assertEqual(identity, expected)
        self.assertFalse(reused)
        self.assertEqual(resolved["snapshot"], frozen_policy)
        self.assertEqual(resolved["warning_codes"], [])
        args = db_write.call_args_list[0].args[2]
        self.assertEqual(loads_json(args[7], {}), frozen_policy)
        self.assertEqual(args[11], "mineru,reviewed_page_text_repair")
        self.assertEqual(record_stage.call_args_list[0].kwargs["outputs"]["outcome"], "reviewed_page_text_repair")

    def test_active_supplement_is_derived_from_existing_live_segments(self):
        old = copy.deepcopy(self.base)
        old["blocks"][0]["text_supplement_segments"] = [{"text": "Alpha", "operation_id": "supplement:1"}]
        old["text_supplement_operations"] = [{"operation_id": "supplement:1", "text": "Alpha", "page_no": 1}]
        with patch.object(repair, "_load_ir", return_value={"document_ir": old}):
            with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_active_supplement"):
                repair._baseline(MagicMock(), self.document, self.identity)
        changed = {**self.document, "active_retrieval_projection_id": "moved"}
        with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_active_pair_changed"):
            repair._baseline(MagicMock(), changed, self.identity)

    def test_rollback_expected_current_pair_is_frozen_request_target_and_replay_is_safe(self):
        conn = MagicMock()
        new_pair = {"parse_run_id": "new", "projection_id": "p-new"}
        live = {**self.document, "active_parse_run_id": "new", "active_retrieval_projection_id": "p-new"}
        request = {"request_id": "req", "request_status": contract.REQUEST_SUCCESS}
        projection = _project(self.base, "p-old")
        record = {"source_document_id": "doc", "parse_run_id": "old", "write_token": "old-token"}
        local_rows = [
            {**chunk, "kb_chunk_id": chunk["chunk_id"], "projection_status": "verified"}
            for chunk in projection["chunks"]
        ]
        pg_rows = [{**chunk, "is_searchable": True} for chunk in projection["chunks"]]
        with (
            patch.object(repair, "_document", return_value=live) as document,
            patch.object(repair, "_get_repair", return_value={"repair_id": "repair"}),
            patch.object(repair, "_require_record"),
            patch.object(repair, "_repair_request", return_value=request),
            patch.object(repair, "_success_pair", return_value=new_pair),
            patch.object(repair, "_source_path", return_value=self.source),
            patch.object(repair, "_load_ir", return_value={"document_ir": self.base}),
            patch.object(repair, "_projection_record", return_value=record),
            patch.object(repair, "_load_projection", return_value=projection),
            patch.object(canonical, "fetch_all", return_value=local_rows) as fetch_local,
            patch("app.retrieval.pg_fts.list_retrieval_chunk_identities_by_run", return_value=pg_rows),
            patch("app.core.config.get_settings", return_value=SimpleNamespace(vector_backend="pg", qdrant_url="")),
            patch.object(canonical, "rollback_active_projection_pair", return_value={"verification": {"exact": True}}) as rollback,
        ):
            with patch.dict(local_rows[0], evidence_text="Corrupted text with unchanged stored hash"):
                with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_active_index_mismatch"):
                    repair.rollback_document(conn, self.approval)
                conn.commit.assert_not_called()
                conn.rollback.assert_called_once_with()
                self.assertIs(fetch_local.call_args.args[0], conn)
            rollback.assert_called_once()
            rollback.reset_mock()

            first = repair.rollback_document(conn, self.approval)
            self.assertEqual(first["status"], "rolled_back")
            self.assertEqual(first["verification"]["local_count"], len(local_rows))
            conn.commit.assert_called_once_with()
            self.assertEqual(rollback.call_args.kwargs["expected_current_active_parse_run_id"], "new")
            self.assertEqual(rollback.call_args.kwargs["expected_current_active_projection_id"], "p-new")
            self.assertEqual(rollback.call_args.kwargs["target_parse_run_id"], "old")
            self.assertEqual(rollback.call_args.kwargs["target_projection_id"], "p-old")
            document.return_value = self.document
            replay = repair.rollback_document(conn, self.approval)
            self.assertEqual(replay["status"], "already_rolled_back")
            self.assertEqual(replay["verification"], first["verification"])
            document.return_value = {**live, "active_retrieval_projection_id": "other"}
            with self.assertRaisesRegex(repair.PageTextRepairError, "page_repair_active_pair_changed"):
                repair.rollback_document(conn, self.approval)
            rollback.assert_called_once()


if __name__ == "__main__":
    unittest.main()
