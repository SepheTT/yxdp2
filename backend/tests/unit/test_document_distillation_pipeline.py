from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.llm.registry_runtime import ChatCompletionReceipt, ChatCompletionTarget
from app.services import document_distillation_pipeline as pipeline
from app.services.llm_registry_service import ResolvedProvider


def _target(model_id: str = "model-distiller") -> ChatCompletionTarget:
    from app.core.config import get_settings

    resolved = ResolvedProvider(
        provider_id="provider-1",
        provider_name="provider",
        api_base="https://provider.example/v1",
        api_key="key",
        api_base_fingerprint="fp",
        model_id=model_id,
        model_alias=model_id,
        model_name=model_id,
        capability="chat",
        task_name="document_distillation_extract",
        config_version=3,
    )
    return ChatCompletionTarget(
        settings=get_settings(),
        task_name="document_distillation_extract",
        source_context={"source_kind": "document_distillation", "source_id": "run-1", "run_id": "run-1", "config_version": 3},
        model_name=model_id,
        api_base=resolved.api_base,
        api_key=resolved.api_key,
        registry_mode="true",
        resolved=resolved,
    )


class DocumentDistillationPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name) / "run-1"
        self.run_dir.mkdir()
        source = "Recommendation: monitor serum concentration during pregnancy."
        block_hash = pipeline.sha256_uri(source)
        block = {
            "block_id": "block-1",
            "source_doc_id": "doc-1",
            "source_title": "Guideline",
            "page_no": 1,
            "paragraph_id": "page_1_segment_1",
            "locator": "page:1;segment:1",
            "block_kind": "text_segment",
            "segmentation_method": "flat_page_text",
            "structure_confidence": "flat_text",
            "text": source,
            "block_hash": block_hash,
        }
        packet = {"schema_version": "document_distillation_source_packet/v3c", "source_id": "doc-1", "source_title": "Guideline", "blocks": [block]}
        packet_path = self.run_dir / "source_packet.json"
        packet_path.write_text(json.dumps(packet), encoding="utf-8")
        prompt = _BACKEND_DIR / "app" / "llm" / "prompts" / "tasks" / "document_distillation_extract.md"
        manifest = {
            "schema_version": pipeline.PIPELINE_SCHEMA_VERSION,
            "artifact_mode": pipeline.ARTIFACT_MODE,
            "run_id": "run-1",
            "source_id": "doc-1",
            "source_file_id": "file-1",
            "source_file_sha256": "source-sha",
            "source_title": "Guideline",
            "source_doc_type": "guideline",
            "source_authority": "authority",
            "source_clearance": "local_only",
            "phi_attestation": False,
            "parse_strategy": "fast",
            "model_transmission_authorized": True,
            "review_mode": "human_only",
            "prompt_version": pipeline.PROMPT_VERSION,
            "source_packet_path": str(packet_path),
            "source_packet_hash": pipeline.sha256_uri(packet_path.read_bytes()),
            "prompt_path": str(prompt),
            "prompt_hash": pipeline.sha256_uri(prompt.read_bytes()),
            "registry_snapshot": {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None},
        }
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        units = pipeline.build_units(manifest, packet)
        pipeline._atomic_write_json(self.run_dir / "unit_manifest.json", {"units": units})
        pipeline.write_state(self.run_dir, attempt_no=1, stage="preflight_passed", status="ready", total_units=1)

    def tearDown(self):
        self.tmp.cleanup()

    def _fake_call(self, target, **kwargs):
        del kwargs
        item = {
            "source_record_id": "monitor-pregnancy",
            "item_type": "monitoring_recommendation",
            "subject": {"population": "pregnancy"},
            "claim_text": "Monitor serum concentration during pregnancy.",
            "condition_expression": {},
            "required_facts": ["patient.pregnancy"],
            "normalized_payload": {},
            "source_block_id": "block-1",
            "quote_text": "monitor serum concentration during pregnancy",
            "proposed_outlets": ["source_rag_only", "checklist_candidate"],
            "confidence": "high",
            "extraction_notes": "direct",
        }
        content = json.dumps({"items": [item]})
        receipt = ChatCompletionReceipt(
            logical_call_id="logical-1",
            request_hash="request-1",
            audit_call_id="audit-1",
            assistant_content=content,
            provider_id=target.resolved.provider_id,
            provider_name=target.resolved.provider_name,
            model_id=target.resolved.model_id,
            model_alias=target.resolved.model_alias,
            model_name=target.resolved.model_name,
            config_version=target.resolved.config_version,
            task_name=target.task_name,
            retry_index=0,
            elapsed_ms=5,
            usage={"prompt_tokens": 10, "completion_tokens": 20},
        )
        return {"choices": [{"message": {"content": content}}]}, receipt

    def _distill(self):
        with patch.object(pipeline, "resolve_attempt_targets", return_value=(_target(), None, {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None})), patch.object(
            pipeline, "_verify_audit", return_value=None
        ):
            return pipeline.run_distillation_sync(self.run_dir, call_fn=self._fake_call)

    def test_multi_unit_run_keeps_per_unit_provenance_and_goes_ready_after_human_decision(self):
        result = self._distill()
        self.assertEqual(result["unit_count"], 1)
        aggregate = json.loads((self.run_dir / "aggregate_receipt.json").read_text())
        self.assertEqual(aggregate["artifact_kind"], "derived_multi_unit_aggregate")
        self.assertNotIn("raw_output_hash", aggregate)
        item_id = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]["item_id"]
        pipeline.save_human_content_decisions(self.run_dir, [{"item_id": item_id, "action": "accept", "pdf_spot_check_passed": True}], reviewer_id="human-1")
        with patch.object(pipeline, "_verify_audit", return_value=None):
            quality = pipeline.validate_multi_unit_run(self.run_dir)
        self.assertTrue(quality["go_qualified"])
        self.assertEqual(quality["hard_gates"]["wrong_evidence_accepted_count"], 0)

    def test_changed_unit_receipt_invalidates_aggregate(self):
        self._distill()
        receipt_path = next((self.run_dir / "attempts" / "1" / "units").glob("*/model_receipt.json"))
        receipt = json.loads(receipt_path.read_text())
        receipt["model_id"] = "tampered"
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        with self.assertRaisesRegex(pipeline.DocumentDistillationError, "unit_provenance_hash_mismatch"):
            pipeline.validate_multi_unit_run(self.run_dir, write_artifacts=False)

    def test_missing_human_decisions_fail_closed(self):
        self._distill()
        with patch.object(pipeline, "_verify_audit", return_value=None):
            with self.assertRaisesRegex(pipeline.DocumentDistillationError, "human_decisions_missing"):
                pipeline.validate_multi_unit_run(self.run_dir, write_artifacts=False)

    def test_packet_builder_is_honest_about_flat_parser_structure(self):
        parsed = SimpleNamespace(
            parse_status="success",
            pages=[{"page_no": 1, "text": "A\tB\tC\n1\t2\t3", "source": "fast"}],
            total_pages=1,
            ocr_pages=0,
            parse_failed_pages=0,
            skipped_pages=0,
            parse_sources=["fast"],
        )
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        packet, report = pipeline.build_source_packet(manifest, parsed)
        self.assertEqual(packet["blocks"][0]["block_kind"], "table_like_text_candidate")
        self.assertEqual(packet["blocks"][0]["structure_confidence"], "heuristic")
        self.assertFalse(report["table_structure_proven"])
        self.assertEqual(report["packet_to_parse_reconstruction_rate"], 1.0)

    def test_model_input_exposes_reference_id_but_not_internal_block_hash(self):
        manifest = pipeline.load_manifest(self.run_dir)
        packet = json.loads((self.run_dir / "source_packet.json").read_text(encoding="utf-8"))
        units = pipeline.build_units(manifest, packet)
        blocks = {block["block_id"]: block for block in packet["blocks"]}
        unit = {**units[0], "blocks": [blocks[block_id] for block_id in units[0]["block_ids"]]}
        content = json.loads(pipeline._unit_user_content(manifest, unit))
        self.assertIn("block_id", content["blocks"][0])
        self.assertNotIn("block_hash", content["blocks"][0])

    def test_multi_unit_import_stays_pending_support_only_and_rolls_back(self):
        from app.core.database import fetch_one, get_conn
        from app.services.knowledge_item_service import import_workbench_run_to_knowledge_staging

        self._distill()
        item_id = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]["item_id"]
        pipeline.save_human_content_decisions(self.run_dir, [{"item_id": item_id, "action": "accept", "pdf_spot_check_passed": True}], reviewer_id="human-1")
        collection_id = "test-v3c-multi-unit-rollback"
        with patch.object(pipeline, "_verify_audit", return_value=None), get_conn() as conn:
            report = import_workbench_run_to_knowledge_staging(conn, self.run_dir, collection_id=collection_id)
            self.assertEqual(report["items_by_review_status"], {"pending": 1})
            self.assertEqual(report["items_by_execution_class"], {"support_only": 1})
            row = fetch_one(conn, "SELECT review_status, max_execution_class, runtime_projection_json FROM knowledge_items WHERE collection_id = %s", (collection_id,))
            self.assertEqual(row["review_status"], "pending")
            self.assertEqual(row["max_execution_class"], "support_only")
            self.assertIn(row.get("runtime_projection_json"), ({}, "{}", None))
            conn.rollback()
        with get_conn() as conn:
            self.assertIsNone(fetch_one(conn, "SELECT collection_id FROM knowledge_item_collections WHERE collection_id = %s", (collection_id,)))
            conn.rollback()

    def test_same_model_reviewer_is_rejected(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        manifest["review_mode"] = "second_model_suggestion"
        manifest["model_id"] = "same"
        manifest["reviewer_model_id"] = "same"
        with patch.object(pipeline, "get_settings", return_value=SimpleNamespace(llm_mock_mode=False, model_registry_enabled="true")), patch.object(
            pipeline, "get_conn"
        ) as get_conn_mock, patch.object(pipeline, "resolve_chat_completion_target", side_effect=[_target("same"), _target("same")]):
            conn = get_conn_mock.return_value.__enter__.return_value
            with patch.object(pipeline, "get_config_version", return_value=3):
                with self.assertRaisesRegex(pipeline.DocumentDistillationError, "reviewer_model_not_independent"):
                    pipeline.resolve_attempt_targets(manifest)

    def test_accept_requires_explicit_pdf_spot_check(self):
        self._distill()
        item_id = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]["item_id"]
        with self.assertRaisesRegex(pipeline.DocumentDistillationError, "pdf_spot_check_required"):
            pipeline.save_human_content_decisions(
                self.run_dir,
                [{"item_id": item_id, "action": "accept"}],
                reviewer_id="human-1",
            )

    def test_multi_unit_revise_is_not_imported_to_staging(self):
        from app.services import knowledge_item_service

        self._distill()
        item_id = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]["item_id"]
        pipeline.save_human_content_decisions(
            self.run_dir,
            [{"item_id": item_id, "action": "revise"}],
            reviewer_id="human-1",
        )
        with patch.object(pipeline, "_verify_audit", return_value=None):
            quality = pipeline.validate_multi_unit_run(self.run_dir, write_artifacts=False)
            self.assertFalse(quality["go_qualified"])
            with patch.object(knowledge_item_service.workbench, "validate_pack", return_value={**quality, "go_qualified": True}):
                report = knowledge_item_service.import_workbench_run_to_knowledge_staging(
                    object(),
                    self.run_dir,
                    dry_run=True,
                )
        self.assertEqual(report["importable_item_count"], 0)
        self.assertEqual(report["skipped_workbench_revise_count"], 1)


if __name__ == "__main__":
    unittest.main()
