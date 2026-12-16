from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.llm.registry_runtime import ChatCompletionReceipt, ChatCompletionTarget
from app.services import document_distillation_pipeline as pipeline
from app.services import document_distillation_queue_identity as queue_identity
from app.services import document_distillation_workbench as workbench
from app.services.llm_registry_service import ResolvedProvider
from tests.support.isolated_redis import IsolatedRedis, redis_server_available


def _target(model_id: str = "model-distiller", *, bypass_outbound_gate: bool = False) -> ChatCompletionTarget:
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
    fields = dict(
        settings=get_settings(),
        task_name="document_distillation_extract",
        source_context={"source_kind": "document_distillation", "source_id": "run-1", "run_id": "run-1", "config_version": 3},
        model_name=model_id,
        api_base=resolved.api_base,
        api_key=resolved.api_key,
        registry_mode="true",
        resolved=resolved,
    )
    if bypass_outbound_gate:
        # ChatCompletionTarget.__post_init__ refuses banned identities, so a
        # banned fixture cannot be built normally. Bypass it deliberately to
        # prove the pipeline's own check is still load-bearing on its own.
        target = object.__new__(ChatCompletionTarget)
        for key, value in fields.items():
            object.__setattr__(target, key, value)
        object.__setattr__(target, "qwen36_thinking_mode", "provider_default")
        object.__setattr__(target, "qwen36_thinking_source", "default")
        return target
    return ChatCompletionTarget(**fields)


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

    def test_document_governance_binding_is_idempotent_and_cannot_be_rebound(self):
        first = pipeline.bind_document_governance(
            self.run_dir,
            document_id="document-1",
            logical_source_key="logical-1",
            parent_version_id="version-1",
        )
        repeated = pipeline.bind_document_governance(
            self.run_dir,
            document_id="document-1",
            logical_source_key="logical-1",
            parent_version_id="version-1",
        )
        self.assertEqual(first, repeated)
        with self.assertRaisesRegex(pipeline.DocumentDistillationError, "document_governance_binding_conflict"):
            pipeline.bind_document_governance(
                self.run_dir,
                document_id="document-2",
                logical_source_key="logical-2",
                parent_version_id=None,
            )

    def test_native_table_packet_uses_per_cell_exact_spans_and_three_row_spot_gate(self):
        import fitz

        pdf_path = Path(self.tmp.name) / "table.pdf"
        document = fitz.open()
        page = document.new_page(width=500, height=500)
        rows = [["Drug", "Dose"], ["Alpha", "10 mg"], ["Beta", "20 mg"], ["Gamma", "30 mg"]]
        x0, y0, width, row_height = 40, 50, 180, 30
        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row):
                rect = fitz.Rect(x0 + column_index * width, y0 + row_index * row_height, x0 + (column_index + 1) * width, y0 + (row_index + 1) * row_height)
                page.draw_rect(rect)
                page.insert_text((rect.x0 + 5, rect.y0 + 19), value)
        document.save(pdf_path)
        document.close()

        packet = pipeline.build_native_table_evidence_packet(pdf_path, run_id="table-run", source_file_sha256="sha")
        candidate = next(table for table in packet["tables"] if len(table["rows"]) == 4)
        self.assertEqual("candidate", candidate["structure_status"])
        self.assertTrue(all(cell.get("quote_hash") for row in candidate["rows"] for cell in row["cells"] if cell["text"]))
        checks = [
            {"table_id": candidate["table_id"], "row_id": row["row_id"], "cell_ids": [cell["cell_id"] for cell in row["cells"] if cell["text"]], "pdf_match": True}
            for row in candidate["rows"][:3]
        ]
        verified = pipeline.apply_table_spot_checks(packet, checks)
        self.assertTrue(verified["table_structure_proven"])
        self.assertEqual(1, verified["verified_table_count"])

    def test_native_table_packet_blocks_ambiguous_cell_text(self):
        import fitz

        pdf_path = Path(self.tmp.name) / "ambiguous-table.pdf"
        document = fitz.open()
        page = document.new_page(width=400, height=400)
        rows = [["Drug", "Dose"], ["Same", "10"], ["Same", "20"], ["Other", "30"]]
        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row):
                rect = fitz.Rect(30 + column_index * 150, 40 + row_index * 28, 180 + column_index * 150, 68 + row_index * 28)
                page.draw_rect(rect)
                page.insert_text((rect.x0 + 4, rect.y0 + 18), value)
        document.save(pdf_path)
        document.close()

        packet = pipeline.build_native_table_evidence_packet(pdf_path, run_id="ambiguous", source_file_sha256="sha")
        table = next(table for table in packet["tables"] if len(table["rows"]) == 4)
        self.assertEqual("blocked", table["structure_status"])
        self.assertIn("evidence_span_ambiguous", table["blocked_reasons"])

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
        pipeline.save_human_content_decisions(self.run_dir, [{"item_id": item_id, "action": "accept", "pdf_spot_check_passed": True}], reviewer_id="human-1", expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir))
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

    def test_packet_persists_plain_text_source_identity_receipt(self):
        identity = {
            "schema_version": "plain-text-source-identity/v1",
            "parser_contract_version": "plain_text_utf8_complete/v1",
            "source_bytes_hash": "sha256:" + "a" * 64,
            "decoded_text_hash": "sha256:" + "b" * 64,
            "coverage_status": "complete",
            "truncated": False,
            "text_transformations": [],
        }
        parsed = SimpleNamespace(
            parse_status="success",
            pages=[{"page_no": 1, "text": "对象  A\n不建议停药", "source": "plain_text_utf8"}],
            total_pages=1,
            ocr_pages=0,
            parse_failed_pages=0,
            skipped_pages=0,
            parse_sources=["plain_text_utf8"],
            metadata={"source_text_identity": identity},
        )
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())

        packet, report = pipeline.build_source_packet(manifest, parsed)

        self.assertEqual(packet["source_text_identity"], identity)
        self.assertEqual(report["source_text_identity"], identity)
        self.assertEqual(packet["blocks"][0]["text"], "对象  A\n不建议停药")

    def test_packet_builder_excludes_blank_physical_pages_from_content_coverage(self):
        parsed = SimpleNamespace(
            parse_status="success",
            pages=[
                {"page_no": 1, "text": "正文第一页", "source": "pymupdf"},
                {"page_no": 2, "text": "", "source": "pymupdf"},
                {"page_no": 3, "text": "正文第三页", "source": "pymupdf"},
            ],
            total_pages=3,
            ocr_pages=0,
            parse_failed_pages=0,
            skipped_pages=0,
            parse_sources=["pymupdf"],
        )
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())

        _packet, report = pipeline.build_source_packet(manifest, parsed)

        self.assertEqual(report["blank_page_count"], 1)
        self.assertEqual(report["page_anchor_coverage"], 1.0)
        self.assertEqual(report["packet_to_parse_reconstruction_rate"], 1.0)

    def test_source_ingest_worker_stops_after_parse_and_index(self):
        manifest = pipeline.load_manifest(self.run_dir)
        manifest["run_kind"] = "source_ingest"
        manifest["artifact_mode"] = pipeline.SCOPE_ARTIFACT_MODE
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        pipeline._atomic_write_json(
            self.run_dir / "preflight.json",
            {
                "document_source_retrieval": {
                    "retrieval_mode": "hybrid",
                    "chunk_count": 3,
                }
            },
        )
        with patch.object(
            pipeline,
            "resolve_run_dir",
            return_value=self.run_dir,
        ), patch.object(pipeline, "run_distillation_sync") as distill:
            result = pipeline.execute_pipeline_sync(self.run_dir.name)

        self.assertTrue(result["source_ready"])
        self.assertEqual(3, result["source_readiness"]["chunk_count"])
        distill.assert_not_called()

    def test_worker_preflight_writes_ir_sidecars_and_enables_index_timeout_splitting(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        manifest["run_kind"] = "source_ingest"
        manifest["artifact_mode"] = pipeline.SCOPE_ARTIFACT_MODE
        manifest["parse_strategy"] = "mineru_table_first"
        manifest["ocr_transmission_authorized"] = True
        manifest["document_governance"] = {"document_id": "document-1", "logical_source_key": "logical-1"}
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        source_path = Path(self.tmp.name) / "source.pdf"
        source_path.write_bytes(b"synthetic")
        fake_root = Path(self.tmp.name)
        prompt_path = fake_root / "backend" / "app" / "llm" / "prompts" / "tasks" / "document_distillation_extract.md"
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        prompt_path.write_text("distill", encoding="utf-8")
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "tables": [
                {
                    "item_id": "table-1",
                    "page_idx": 0,
                    "bbox": [1, 2, 100, 200],
                    "content": {
                        "html": "<table><tr><th>药物</th><th>推荐</th></tr><tr><td>A</td><td>是</td></tr></table>",
                        "caption": ["表 1 推荐矩阵"],
                    },
                }
            ],
        }
        parse_plan = {
            "schema_version": "document_parse_plan/v1",
            "effective_strategy": "mineru_table_first",
            "parse_plan_hash": "sha256:plan",
        }
        parsed = SimpleNamespace(
            parse_status="success",
            pages=[{"page_no": 1, "text": "正文内容足够长，用于构造文档块。", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_failed_pages=0,
            skipped_pages=0,
            parse_sources=["mineru_table_first"],
            metadata={"parse_plan": parse_plan, "structured_content": structured},
        )
        empty_native = {
            "table_count": 0,
            "candidate_table_count": 0,
            "blocked_table_count": 0,
            "verified_table_count": 0,
            "table_structure_proven": False,
            "tables": [],
        }
        fake_conn = MagicMock()
        conn_cm = MagicMock()
        conn_cm.__enter__.return_value = fake_conn
        conn_cm.__exit__.return_value = False
        with patch.object(pipeline, "ROOT", fake_root), \
             patch.object(pipeline, "resolve_run_dir", return_value=self.run_dir), \
             patch.object(pipeline, "_parse_source", return_value=parsed), \
             patch.object(pipeline, "_source_file_row", return_value={"file_id": "file-1"}), \
             patch.object(pipeline, "require_local_path", return_value=source_path), \
             patch.object(pipeline, "write_native_table_evidence_packet", return_value=empty_native), \
             patch.object(pipeline, "get_conn", return_value=conn_cm), \
             patch.object(pipeline.parse_orchestrator, "persist_parse_run") as persist, \
             patch.object(
                 pipeline.source_retrieval_engine,
                 "index_document_source_run",
                 return_value={
                     "schema_version": pipeline.source_retrieval_engine.SOURCE_PROJECTION_SCHEMA,
                     "run_id": self.run_dir.name,
                     "chunk_count": 0,
                     "retrieval_mode": "lexical_only",
                     "embedding_status": "empty",
                     "semantic_ready": False,
                 },
             ) as index_source:
            result = pipeline.execute_pipeline_sync(self.run_dir.name)

        self.assertTrue(result["source_ready"])
        preflight = json.loads((self.run_dir / "preflight.json").read_text())
        self.assertTrue((self.run_dir / "raw_ocr_structured_payload.json").exists())
        self.assertTrue((self.run_dir / "document_ir.json").exists())
        self.assertTrue((self.run_dir / "source_coverage_ledger.json").exists())
        ir = json.loads((self.run_dir / "document_ir.json").read_text())
        coverage = json.loads((self.run_dir / "source_coverage_ledger.json").read_text())
        expected_ir = pipeline.ir_engine.build_document_ir(
            manifest=pipeline.load_manifest(self.run_dir),
            source_packet=json.loads((self.run_dir / "source_packet.json").read_text()),
            parsed=parsed,
            native_table_packet=empty_native,
        )
        self.assertEqual(ir["metrics"]["structured_table_count"], 1)
        self.assertEqual(ir["ir_hash"], expected_ir["ir_hash"])
        self.assertGreater(coverage["metrics"]["table_row_unit_count"], 0)
        self.assertTrue(preflight["table_structure_proven"])
        persist.assert_called_once()
        fake_conn.commit.assert_called_once()
        # `index_document_source_run` opens its own PG connection and talks to
        # Qdrant directly, so the patched `get_conn` above does not contain it.
        # Left real, this test writes its temp-dir run name into the shared
        # retrieval index and leaves it there — the suite must not mutate the
        # very store other checks measure.
        index_source.assert_called_once()
        self.assertEqual(self.run_dir.name, index_source.call_args.kwargs["run_id"])
        self.assertIs(index_source.call_args.kwargs["split_timeout"], True)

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
        pipeline.save_human_content_decisions(self.run_dir, [{"item_id": item_id, "action": "accept", "pdf_spot_check_passed": True}], reviewer_id="human-1", expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir))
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

    def test_targeted_resolution_requires_exact_extract_route(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        manifest["run_kind"] = "targeted_derivation"
        settings = SimpleNamespace(
            llm_mock_mode=False,
            model_registry_enabled="true",
        )
        with patch.object(pipeline, "get_settings", return_value=settings), patch.object(
            pipeline,
            "get_conn",
        ) as get_conn_mock, patch.object(
            pipeline,
            "get_config_version",
            return_value=3,
        ), patch.object(
            pipeline,
            "require_exact_task_route",
            side_effect=pipeline.DocumentDistillationError(
                "targeted_model_route_required"
            ),
        ), patch.object(
            pipeline,
            "resolve_chat_completion_target",
        ) as resolve:
            get_conn_mock.return_value.__enter__.return_value = MagicMock()
            with self.assertRaisesRegex(
                pipeline.DocumentDistillationError,
                "targeted_model_route_required",
            ):
                pipeline.resolve_attempt_targets(
                    manifest,
                    require_authorization=False,
                )
        resolve.assert_not_called()

    def test_targeted_resolution_accepts_only_the_exact_route_identity(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        manifest["run_kind"] = "targeted_derivation"
        settings = SimpleNamespace(
            llm_mock_mode=False,
            model_registry_enabled="true",
        )
        exact = {
            "model_id": "model-distiller",
            "provider_id": "provider-1",
        }
        with patch.object(pipeline, "get_settings", return_value=settings), patch.object(
            pipeline,
            "get_conn",
        ) as get_conn_mock, patch.object(
            pipeline,
            "get_config_version",
            return_value=3,
        ), patch.object(
            pipeline,
            "require_exact_task_route",
            return_value=exact,
        ), patch.object(
            pipeline,
            "resolve_chat_completion_target",
            return_value=_target(),
        ):
            get_conn_mock.return_value.__enter__.return_value = MagicMock()
            distiller, reviewer, snapshots = pipeline.resolve_attempt_targets(
                manifest,
                require_authorization=False,
            )

        self.assertEqual("model-distiller", distiller.resolved.model_id)
        self.assertIsNone(reviewer)
        self.assertEqual("model-distiller", snapshots["distiller"]["model_id"])

        with patch.object(pipeline, "get_settings", return_value=settings), patch.object(
            pipeline,
            "get_conn",
        ) as get_conn_mock, patch.object(
            pipeline,
            "get_config_version",
            return_value=3,
        ), patch.object(
            pipeline,
            "require_exact_task_route",
            return_value=exact,
        ), patch.object(
            pipeline,
            "resolve_chat_completion_target",
            return_value=_target("default-chat-model"),
        ):
            get_conn_mock.return_value.__enter__.return_value = MagicMock()
            with self.assertRaisesRegex(
                pipeline.DocumentDistillationError,
                "targeted_model_route_drift",
            ):
                pipeline.resolve_attempt_targets(
                    manifest,
                    require_authorization=False,
                )

    def test_reauthorize_failed_targeted_units_preserves_completed_units_and_archives_old_calls(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        old_snapshot = {"config_version": 3, "distiller": {"model_id": "old-model"}, "reviewer": None}
        manifest.update(
            {
                "artifact_mode": pipeline.SCOPE_ARTIFACT_MODE,
                "run_kind": "targeted_derivation",
                "targeted_status": "partially_failed",
                "source_run_id": "source-run-1",
                "source_document_ir_hash": "sha256:source-ir",
                "objective_hash": "sha256:objective",
                "registry_snapshot": old_snapshot,
            }
        )
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        packet = json.loads((self.run_dir / "source_packet.json").read_text())
        pipeline._atomic_write_json(self.run_dir / "structural_packet.json", packet)
        pipeline._atomic_write_json(
            self.run_dir / "structure_map.json",
            {"nodes": [{"structure_node_id": "node-1"}]},
        )
        pipeline._atomic_write_json(self.run_dir / "scope_contract.json", {"scope_hash": "sha256:scope"})
        unit_manifest = {
            "units": [
                {
                    "unit_id": "unit-complete",
                    "structure_node_id": "node-1",
                    "block_ids": ["block-1"],
                    "evidence_block_ids": [],
                    "evidence_fragment_ids": [],
                },
                {
                    "unit_id": "unit-failed",
                    "structure_node_id": "node-1",
                    "block_ids": ["block-1"],
                    "evidence_block_ids": [],
                    "evidence_fragment_ids": [],
                },
            ]
        }
        pipeline._atomic_write_json(self.run_dir / "unit_manifest.json", unit_manifest)
        blocks = {str(block["block_id"]): block for block in packet["blocks"]}
        scope = {"scope_hash": "sha256:scope"}
        state_units = {}
        for unit_stub, status in zip(unit_manifest["units"], ["completed_with_items", "failed"]):
            unit = pipeline._hydrate_targeted_unit(unit_stub, blocks)
            state_units[unit_stub["unit_id"]] = {
                "unit_id": unit_stub["unit_id"],
                "structure_node_id": "node-1",
                "input_hash": pipeline._targeted_unit_input_hash(manifest, scope, unit),
                "status": status,
                "call_count": 2 if status == "failed" else 1,
                "normal_receipt_hash": "sha256:normal",
                "repair_receipt_hash": "sha256:repair" if status == "failed" else "",
                "normal_receipt_path": "calls/1/model_receipt.json",
                "repair_receipt_path": "calls/2/model_receipt.json" if status == "failed" else "",
                "candidate_item_ids": ["item-1"] if status == "completed_with_items" else [],
                "candidate_items_path": "targeted_units/unit-complete/candidate_items.json" if status == "completed_with_items" else "",
                "candidate_items_hash": "sha256:candidate" if status == "completed_with_items" else "",
                "receipt_records": [{"audit_call_id": f"audit-{unit_stub['unit_id']}"}],
                "error_code": "model_output_json_invalid" if status == "failed" else "",
            }
        state = {
            "schema_version": "document_targeted_unit_state/v1",
            "run_id": self.run_dir.name,
            "source_run_id": "source-run-1",
            "source_document_ir_hash": "sha256:source-ir",
            "objective_hash": "sha256:objective",
            "prompt_hash": manifest["prompt_hash"],
            "registry_snapshot_hash": pipeline.canonical_hash(old_snapshot),
            "units": state_units,
        }
        pipeline._write_targeted_unit_state(self.run_dir, state)
        old_calls = pipeline._targeted_unit_dir(self.run_dir, "unit-failed") / "calls"
        old_calls.mkdir(parents=True)
        (old_calls / "model_receipt.json").write_text("{}", encoding="utf-8")

        new_snapshot = {"config_version": 4, "distiller": {"model_id": "new-model"}, "reviewer": None}
        with patch.object(pipeline, "bind_model_authorization", return_value=new_snapshot):
            result = pipeline.reauthorize_failed_targeted_units(
                self.run_dir,
                reauthorized_by="admin-1",
            )

        refreshed_manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        refreshed_state = json.loads((self.run_dir / "targeted_unit_state.json").read_text())
        self.assertEqual(1, result["failed_unit_count"])
        self.assertEqual(1, result["preserved_completed_unit_count"])
        self.assertEqual(new_snapshot, refreshed_manifest["registry_snapshot"])
        self.assertEqual("admin-1", refreshed_manifest["model_reauthorization_history"][-1]["reauthorized_by"])
        self.assertEqual("completed_with_items", refreshed_state["units"]["unit-complete"]["status"])
        self.assertEqual(["item-1"], refreshed_state["units"]["unit-complete"]["candidate_item_ids"])
        self.assertEqual("pending", refreshed_state["units"]["unit-failed"]["status"])
        self.assertEqual(0, refreshed_state["units"]["unit-failed"]["call_count"])
        archive = refreshed_state["units"]["unit-failed"]["previous_attempts"][-1]["archived_calls_path"]
        self.assertTrue((self.run_dir / archive / "model_receipt.json").is_file())
        self.assertFalse(old_calls.exists())
        self.assertEqual(
            pipeline.canonical_hash(new_snapshot),
            refreshed_state["registry_snapshot_hash"],
        )

    def test_accept_requires_explicit_pdf_spot_check(self):
        self._distill()
        item_id = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]["item_id"]
        with self.assertRaisesRegex(pipeline.DocumentDistillationError, "pdf_spot_check_required"):
            pipeline.save_human_content_decisions(
                self.run_dir,
                [{"item_id": item_id, "action": "accept"}],
                reviewer_id="human-1",
                expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
            )

    def test_partial_human_decisions_merge_without_requiring_full_review(self):
        self._distill()
        aggregate_path = self.run_dir / "aggregate_artifact.json"
        aggregate = json.loads(aggregate_path.read_text())
        first_item = aggregate["items"][0]
        second_item = {**first_item, "item_id": "sha256:second-partial-review-item"}
        aggregate["items"].append(second_item)
        aggregate_path.write_text(json.dumps(aggregate), encoding="utf-8")
        drafts_path = self.run_dir / "knowledge_item_drafts.json"
        drafts = json.loads(drafts_path.read_text())
        drafts["items"].append(second_item)
        drafts_path.write_text(json.dumps(drafts), encoding="utf-8")
        first = first_item["item_id"]
        pipeline.save_human_content_decisions(
            self.run_dir,
            [{"item_id": first, "action": "revise", "review_note": "first pass"}],
            reviewer_id="human-1",
            expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
        )
        progress = pipeline.human_decision_progress(self.run_dir)
        self.assertEqual(progress["decided_count"], 1)
        self.assertEqual(progress["revise_count"], 1)
        self.assertFalse(progress["complete"])

        pipeline.save_human_content_decisions(
            self.run_dir,
            [{"item_id": first, "action": "accept", "pdf_spot_check_passed": True}],
            reviewer_id="human-2",
            expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
        )
        progress = pipeline.human_decision_progress(self.run_dir)
        self.assertEqual(progress["decided_count"], 1)
        self.assertEqual(progress["accepted_count"], 1)
        self.assertEqual(progress["revise_count"], 0)
        self.assertEqual(progress["decisions"][0]["reviewer_id"], "human-2")

    def test_clear_human_decisions_restores_only_target_items_to_pending(self):
        self._distill()
        aggregate_path = self.run_dir / "aggregate_artifact.json"
        aggregate = json.loads(aggregate_path.read_text())
        first_item = aggregate["items"][0]
        second_item = {**first_item, "item_id": "sha256:second-clear-review-item"}
        aggregate["items"].append(second_item)
        aggregate_path.write_text(json.dumps(aggregate), encoding="utf-8")
        drafts_path = self.run_dir / "knowledge_item_drafts.json"
        drafts = json.loads(drafts_path.read_text())
        drafts["items"].append(second_item)
        drafts_path.write_text(json.dumps(drafts), encoding="utf-8")

        pipeline.save_human_content_decisions(
            self.run_dir,
            [
                {"item_id": first_item["item_id"], "action": "accept", "pdf_spot_check_passed": True},
                {"item_id": second_item["item_id"], "action": "reject"},
            ],
            reviewer_id="human-1",
            expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
        )
        complete = pipeline.human_decision_progress(self.run_dir)
        self.assertTrue(complete["complete"])
        self.assertEqual(2, complete["decided_count"])

        cleared = pipeline.save_human_content_decisions(
            self.run_dir,
            [{"item_id": first_item["item_id"], "action": "clear"}],
            reviewer_id="human-2",
            expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
        )
        self.assertFalse(cleared["complete"])
        self.assertEqual(1, cleared["decided_count"])
        self.assertEqual(1, cleared["pending_count"])
        self.assertEqual(0, cleared["accepted_count"])
        self.assertEqual(1, cleared["rejected_count"])
        self.assertEqual(second_item["item_id"], cleared["decisions"][0]["item_id"])

    def test_clear_rejects_unknown_human_decision_item(self):
        self._distill()
        with self.assertRaisesRegex(pipeline.DocumentDistillationError, "human_decision_item_unknown"):
            pipeline.save_human_content_decisions(
                self.run_dir,
                [{"item_id": "missing-item", "action": "clear"}],
                reviewer_id="human-1",
                expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
            )

    def test_a_stale_snapshot_or_one_bad_item_leaves_the_decision_file_alone(self):
        """Neither failure may overwrite the decisions another reviewer saved."""
        self._distill()
        aggregate_path = self.run_dir / "aggregate_artifact.json"
        aggregate = json.loads(aggregate_path.read_text())
        first_item = aggregate["items"][0]
        second_item = {**first_item, "item_id": "sha256:second-batch-review-item"}
        aggregate["items"].append(second_item)
        aggregate_path.write_text(json.dumps(aggregate), encoding="utf-8")
        drafts_path = self.run_dir / "knowledge_item_drafts.json"
        drafts = json.loads(drafts_path.read_text())
        drafts["items"].append(second_item)
        drafts_path.write_text(json.dumps(drafts), encoding="utf-8")

        empty_snapshot = pipeline.human_decisions_hash(self.run_dir)
        self.assertEqual("", empty_snapshot)
        # Reviewer one decides against the snapshot they were shown.
        pipeline.save_human_content_decisions(
            self.run_dir,
            [{"item_id": first_item["item_id"], "action": "reject", "review_note": "first reviewer"}],
            reviewer_id="human-1",
            expected_decisions_hash=empty_snapshot,
        )
        after_first = pipeline.human_decisions_hash(self.run_dir)
        self.assertNotEqual(empty_snapshot, after_first)
        decisions_path = workbench.reviewer_decisions_path(
            self.run_dir, pipeline.load_manifest(self.run_dir)["source_id"]
        )
        sealed = decisions_path.read_bytes()

        # Reviewer two still holds the pre-first-save snapshot: refused whole.
        with self.assertRaisesRegex(
            pipeline.DocumentDistillationError, "human_decisions_snapshot_stale"
        ):
            pipeline.save_human_content_decisions(
                self.run_dir,
                [
                    {"item_id": first_item["item_id"], "action": "accept", "pdf_spot_check_passed": True},
                    {"item_id": second_item["item_id"], "action": "accept", "pdf_spot_check_passed": True},
                ],
                reviewer_id="human-2",
                expected_decisions_hash=empty_snapshot,
            )
        self.assertEqual(sealed, decisions_path.read_bytes())

        # Fresh snapshot, but one item in the batch is illegal: also whole-batch.
        with self.assertRaisesRegex(
            pipeline.DocumentDistillationError, "pdf_spot_check_required"
        ):
            pipeline.save_human_content_decisions(
                self.run_dir,
                [
                    {"item_id": first_item["item_id"], "action": "accept", "pdf_spot_check_passed": True},
                    {"item_id": second_item["item_id"], "action": "accept"},
                ],
                reviewer_id="human-2",
                expected_decisions_hash=after_first,
            )
        self.assertEqual(sealed, decisions_path.read_bytes())
        progress = pipeline.human_decision_progress(self.run_dir)
        self.assertEqual(1, progress["decided_count"])
        self.assertEqual(1, progress["rejected_count"])
        self.assertEqual(0, progress["accepted_count"])

        # The same batch, all legal, against the current snapshot: accepted, and
        # the response hands back the snapshot the next save has to send.
        result = pipeline.save_human_content_decisions(
            self.run_dir,
            [
                {"item_id": first_item["item_id"], "action": "accept", "pdf_spot_check_passed": True},
                {"item_id": second_item["item_id"], "action": "accept", "pdf_spot_check_passed": True},
            ],
            reviewer_id="human-2",
            expected_decisions_hash=after_first,
        )
        self.assertEqual(2, result["accepted_count"])
        self.assertEqual(
            pipeline.human_decisions_hash(self.run_dir), result["decisions_hash"]
        )

    def test_multi_unit_revise_is_not_imported_to_staging(self):
        from app.services import knowledge_item_service

        self._distill()
        item_id = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]["item_id"]
        pipeline.save_human_content_decisions(
            self.run_dir,
            [{"item_id": item_id, "action": "revise"}],
            reviewer_id="human-1",
            expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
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


class ScopeDrivenDocumentDistillationPipelineTests(unittest.TestCase):
    def setUp(self):
        storage = pipeline.ROOT / "storage"
        storage.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=storage)
        self.run_dir = Path(self.tmp.name)
        raw_text = "推荐意见 1 妊娠期间应监测血药浓度，并根据结果调整剂量。"
        packet = {
            "schema_version": "document_distillation_source_packet/v3c",
            "source_id": "doc-scope",
            "source_title": "Guideline",
            "blocks": [
                {
                    "block_id": "page-1",
                    "source_doc_id": "doc-scope",
                    "source_title": "Guideline",
                    "page_no": 1,
                    "paragraph_id": "page_1",
                    "locator": "page:1",
                    "block_kind": "text_segment",
                    "text": raw_text,
                    "block_hash": pipeline.sha256_uri(raw_text),
                }
            ],
        }
        structural, structure_map = pipeline.scope_engine.build_structure_artifacts(packet)
        scope = pipeline.scope_engine.build_scope_contract(
            structure_map,
            {"mode": "full", "desired_outlets": ["source_rag_only"]},
            confirmed_by="human",
            confirmed_at="now",
        )
        manifest = {
            "schema_version": pipeline.PIPELINE_SCHEMA_VERSION,
            "artifact_mode": pipeline.SCOPE_ARTIFACT_MODE,
            "run_id": self.run_dir.name,
            "source_id": "doc-scope",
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
            "prompt_version": pipeline.SCOPE_PROMPT_VERSION,
            "prompt_path": "backend/app/llm/prompts/tasks/document_distillation_extract.md",
            "scope_contract_path": str((self.run_dir / "scope_contract.json").relative_to(pipeline.ROOT)),
            "scope_hash": scope["scope_hash"],
            "registry_snapshot": {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None},
        }
        units = pipeline.scope_engine.build_structure_units(manifest, structural, structure_map, scope)
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        pipeline._atomic_write_json(self.run_dir / "structural_packet.json", structural)
        pipeline._atomic_write_json(self.run_dir / "structure_map.json", structure_map)
        pipeline._atomic_write_json(self.run_dir / "scope_contract.json", scope)
        pipeline._atomic_write_json(self.run_dir / "unit_manifest.json", {"units": units})
        pipeline.write_state(self.run_dir, stage="preflight_passed", status="ready", total_units=1)

    def tearDown(self):
        self.tmp.cleanup()

    def _fake_call(self, target, **kwargs):
        del kwargs
        block = json.loads((self.run_dir / "structural_packet.json").read_text())["blocks"][0]
        fragment = pipeline.scope_engine.build_evidence_fragments(block)[0]
        content = json.dumps(
            {
                "node_complete": True,
                "items": [
                    {
                        "source_record_id": "pregnancy-monitoring",
                        "item_type": "monitoring_recommendation",
                        "subject": {"population": "pregnancy"},
                        "claim_text": "妊娠期间应监测血药浓度。",
                        "condition_expression": {},
                        "required_facts": ["patient.pregnancy"],
                        "normalized_payload": {},
                        "evidence_spans": [
                            {"source_block_id": block["block_id"], "evidence_span_id": fragment["evidence_span_id"]}
                        ],
                        "proposed_outlets": ["source_rag_only"],
                    }
                ],
            },
            ensure_ascii=False,
        )
        receipt = ChatCompletionReceipt(
            logical_call_id="logical-scope",
            request_hash="request-scope",
            audit_call_id="audit-scope",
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
            usage={},
        )
        return {"choices": [{"message": {"content": content}}]}, receipt

    def _enable_targeted_run(self) -> dict:
        manifest = pipeline.load_manifest(self.run_dir)
        prompt_path = pipeline.ROOT / manifest["prompt_path"]
        manifest.update(
            {
                "run_kind": "targeted_derivation",
                "targeted_status": "prepared",
                "source_run_id": "source-run-1",
                "source_parse_run_id": "parse-run-1",
                "source_document_ir_hash": "sha256:source-ir",
                "document_ir_hash": "sha256:source-ir",
                "objective_text": "提取妊娠期监测建议",
                "objective_hash": pipeline.canonical_hash("提取妊娠期监测建议"),
                "prompt_hash": pipeline.sha256_uri(prompt_path.read_bytes()),
                "document_governance": {
                    "document_id": "document-1",
                    "logical_source_key": "logical-1",
                    "parent_version_id": None,
                },
            }
        )
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        return manifest

    @staticmethod
    def _receipt(target, *, call_index: int, content: str) -> ChatCompletionReceipt:
        return ChatCompletionReceipt(
            logical_call_id=f"logical-targeted-{call_index}",
            request_hash=f"request-targeted-{call_index}",
            audit_call_id=f"audit-targeted-{call_index}",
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
            usage={},
        )

    def test_table_row_candidate_keeps_parse_table_row_and_cell_refs(self):
        block = {
            "block_id": "sblock-table-row",
            "parent_page_block_id": "tblock-row-1",
            "page_no": 3,
            "paragraph_id": "table-row-1",
            "locator": "page:3;table:table-1;row:2",
            "block_kind": "table_row",
            "source_role": "table_candidate",
            "text": "表 1 推荐矩阵\n左乙拉西坦 | 推荐",
            "source_ref": {
                "source_type": "document_table_row",
                "parse_run_id": "parse-run-1",
                "table_id": "table-1",
                "row_id": "row-2",
                "cell_ids": ["cell-3", "cell-4"],
                "cell_header_paths": {
                    "cell-3": ["药物"],
                    "cell-4": ["推荐级别"],
                },
                "bbox": [1, 2, 3, 4],
            },
        }
        fragment = pipeline.scope_engine.build_evidence_fragments(block)[0]
        unit = {
            "unit_id": "unit-table-row",
            "structure_node_id": "node-table",
            "role": "table_candidate",
            "label": "表 1 推荐矩阵",
            "blocks": [block],
            "evidence_block_ids": [block["block_id"]],
            "evidence_fragments": [fragment],
        }
        raw = json.dumps(
            {
                "node_complete": True,
                "items": [
                    {
                        "source_record_id": "levetiracetam-recommended",
                        "item_type": "drug_recommendation_matrix",
                        "claim_text": "左乙拉西坦为推荐选择。",
                        "normalized_payload": {},
                        "evidence_spans": [
                            {"source_block_id": block["block_id"], "evidence_span_id": fragment["evidence_span_id"]}
                        ],
                        "proposed_outlets": ["source_rag_only"],
                    }
                ],
            },
            ensure_ascii=False,
        )
        manifest = pipeline.load_manifest(self.run_dir)
        manifest["parse_run_id"] = "parse-run-1"
        items, complete = pipeline._parse_scope_unit_items(manifest, unit, raw)

        self.assertTrue(complete)
        self.assertEqual(items[0]["item_type"], "recommendation")
        self.assertEqual(items[0]["normalized_payload"]["table_knowledge_type"], "drug_recommendation_matrix")
        ref = items[0]["source_refs"][0]
        self.assertEqual(ref["parse_run_id"], "parse-run-1")
        self.assertEqual(ref["table_id"], "table-1")
        self.assertEqual(ref["row_id"], "row-2")
        self.assertEqual(ref["cell_ids"], ["cell-3", "cell-4"])
        self.assertEqual(
            ref["cell_header_paths"],
            {"cell-3": ["药物"], "cell-4": ["推荐级别"]},
        )

    def test_targeted_retry_reuses_completed_units_without_new_model_calls(self):
        manifest = self._enable_targeted_run()
        snapshots = manifest["registry_snapshot"]
        calls = 0

        def counted_call(target, **kwargs):
            nonlocal calls
            calls += 1
            return self._fake_call(target, **kwargs)

        with patch.object(
            pipeline,
            "resolve_attempt_targets",
            return_value=(_target(), None, snapshots),
        ), patch.object(pipeline, "_verify_audit", return_value=None):
            first = pipeline.run_distillation_sync(self.run_dir, call_fn=counted_call)
            second = pipeline.run_distillation_sync(
                self.run_dir,
                call_fn=lambda *_args, **_kwargs: self.fail(
                    "completed targeted unit called the model again"
                ),
            )

        self.assertEqual(1, calls)
        self.assertTrue(first["review_ready"])
        self.assertTrue(second["review_ready"])
        state = json.loads((self.run_dir / "targeted_unit_state.json").read_text())
        record = next(iter(state["units"].values()))
        self.assertEqual(1, record["call_count"])
        self.assertEqual("completed_with_items", record["status"])

    def test_targeted_grounded_engine_enters_existing_review_gate(self):
        from app.parsing.native_document_packet import sha256_uri as native_sha256_uri
        from app.services.grounded_extraction.schemas import (
            CoverageSummary,
            ExtractorDescriptor,
            GroundedFact,
            GroundedFactSet,
            GroundedSourceRef,
            SourceLocator,
        )

        manifest = self._enable_targeted_run()
        manifest["extraction_engine"] = "langextract"
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        block = json.loads((self.run_dir / "structural_packet.json").read_text())["blocks"][0]
        unit_manifest = json.loads((self.run_dir / "unit_manifest.json").read_text())
        shared_unit = json.loads(json.dumps(unit_manifest["units"][0]))
        shared_unit["unit_id"] = "unit-shared-second-target"
        unit_manifest["units"].append(shared_unit)
        pipeline._atomic_write_json(self.run_dir / "unit_manifest.json", unit_manifest)
        text = str(block["text"])
        quote = "妊娠期间应监测血药浓度，并根据结果调整剂量。"
        start = text.index(quote)
        source_hash = native_sha256_uri(text)
        fact_set = GroundedFactSet(
            source_scope={"kind": "document_targeted_derivation"},
            extractor=ExtractorDescriptor(
                engine="langextract",
                engine_version="1.6.0",
                model_registry_snapshot={
                    "receipts": [
                        {
                            "unit_id": block["block_id"],
                            "logical_call_id": "logical-grounded",
                            "audit_call_id": "audit-grounded",
                            "provider_id": "provider-1",
                            "model_id": "model-distiller",
                        }
                    ]
                },
                prompt_hash="sha256:prompt",
                schema_hash="sha256:schema",
            ),
            coverage=CoverageSummary(
                eligible_units=1,
                processed_units=1,
                failed_units=0,
                eligible_chars=len(text),
                processed_chars=len(text),
                complete=True,
            ),
            facts=[
                GroundedFact(
                    fact_id="gfact-monitor",
                    fact_type="recommendation",
                    value={"text": quote},
                    status="verified",
                    alignment_status="exact",
                    source_refs=[
                        GroundedSourceRef(
                            locator=SourceLocator(
                                locator_space="document_ir_block",
                                source_id="doc-scope",
                                source_version="sha256:source-ir",
                                unit_id=block["block_id"],
                                source_text_hash=source_hash,
                                page_no=1,
                                page_semantics="physical_page",
                                parse_run_id="parse-run-1",
                                document_ir_hash="sha256:source-ir",
                            ),
                            quote_text=quote,
                            quote_hash=native_sha256_uri(quote),
                            raw_start_offset=start,
                            raw_end_offset=start + len(quote),
                            normalized_match_hash=native_sha256_uri(quote),
                        )
                    ],
                )
            ],
        )

        with patch(
            "app.services.grounded_extraction.extract_grounded_fact_set",
            return_value=fact_set,
        ) as extract_mock, patch.object(
            pipeline,
            "resolve_attempt_targets",
            return_value=(_target(), None, manifest["registry_snapshot"]),
        ):
            result = pipeline.run_distillation_sync(
                self.run_dir,
                call_fn=lambda *_args, **_kwargs: self.fail("grounded path must not call legacy transport"),
            )
            repeated = pipeline.run_distillation_sync(
                self.run_dir,
                call_fn=lambda *_args, **_kwargs: self.fail("completed grounded unit must be reused"),
            )

        self.assertTrue(result["review_ready"])
        self.assertTrue(repeated["review_ready"])
        extract_mock.assert_called_once()
        self.assertEqual(
            manifest["registry_snapshot"]["config_version"],
            extract_mock.call_args.kwargs["source_context"]["config_version"],
        )
        self.assertIn(
            "JSON object",
            extract_mock.call_args.kwargs["prompt_description_override"],
        )
        self.assertEqual("review_pending", pipeline.load_manifest(self.run_dir)["targeted_status"])
        items = pipeline.review_items_summary(self.run_dir)
        self.assertEqual(2, len(items))
        aggregate_items = json.loads(
            (self.run_dir / "aggregate_artifact.json").read_text()
        )["items"]
        self.assertEqual(
            {unit_manifest["units"][0]["unit_id"], "unit-shared-second-target"},
            {item["unit_id"] for item in aggregate_items},
        )
        self.assertTrue(all(item["extraction_engine"] == "grounded" for item in items))
        self.assertTrue(all(item["alignment_status"] == "exact" for item in items))
        detail = pipeline.protected_item_detail(self.run_dir, items[0]["item_id"])
        self.assertEqual(quote, detail["source_refs"][0]["quote_text"])
        self.assertEqual("pending", detail.get("review_status", "pending"))
        unit_state = json.loads((self.run_dir / "targeted_unit_state.json").read_text())["units"]
        self.assertEqual({1}, {len(record["candidate_item_ids"]) for record in unit_state.values()})
        decisions = [
            {
                "item_id": item["item_id"],
                "action": "accept",
                "expected_item_hash": pipeline._item_hash(item),
                "expected_source_refs_hash": pipeline.canonical_hash(item["source_refs"]),
                "pdf_spot_check_passed": True,
                "evidence_support": "direct",
            }
            for item in aggregate_items
        ]
        pipeline.save_human_content_decisions(
            self.run_dir,
            decisions,
            reviewer_id="human-reviewer",
            expected_decisions_hash="",
        )
        with patch.object(pipeline, "_verify_audit", return_value=None):
            quality = pipeline.validate_scope_run(self.run_dir)
        self.assertTrue(quality["go_qualified"])
        self.assertEqual("staging_ready", pipeline.load_state(self.run_dir)["stage"])

    def test_targeted_grounded_engine_checks_registry_snapshot_before_extraction(self):
        manifest = self._enable_targeted_run()
        manifest["extraction_engine"] = "langextract"
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        stale = {**manifest["registry_snapshot"], "config_version": 999}
        with patch.object(
            pipeline,
            "resolve_attempt_targets",
            return_value=(_target(), None, stale),
        ), patch(
            "app.services.grounded_extraction.extract_grounded_fact_set",
        ) as extract_mock:
            with self.assertRaisesRegex(
                pipeline.DocumentDistillationError,
                "registry_snapshot_stale",
            ):
                pipeline.run_distillation_sync(
                    self.run_dir,
                    call_fn=lambda *_args, **_kwargs: self.fail("legacy transport must not run"),
                )
        extract_mock.assert_not_called()

    def test_targeted_internal_error_exposes_retryable_manifest_state(self):
        manifest = self._enable_targeted_run()
        pipeline._atomic_write_json(self.run_dir / "preflight.json", {})
        current_source = {
            "source_document_id": manifest.get("source_document_id"),
            "source_run_id": manifest.get("source_run_id"),
            "parse_run_id": manifest.get("source_parse_run_id"),
            "document_ir_hash": manifest.get("source_document_ir_hash"),
        }

        with patch.object(
            pipeline,
            "resolve_run_dir",
            return_value=self.run_dir,
        ), patch(
            "app.services.document_distillation_lifecycle_service.resolve_current_source_run",
            return_value=current_source,
        ), patch.object(
            pipeline,
            "run_distillation_sync",
            side_effect=RuntimeError("provider rejected request"),
        ):
            with self.assertRaisesRegex(RuntimeError, "provider rejected request"):
                pipeline.execute_pipeline_sync(self.run_dir.name)

        self.assertEqual(
            "partially_failed",
            pipeline.load_manifest(self.run_dir)["targeted_status"],
        )
        state = pipeline.load_state(self.run_dir)
        self.assertEqual("failed", state["status"])
        self.assertTrue(state["retryable"])
        self.assertEqual("internal_pipeline_error", state["error_code"])

    def test_targeted_validation_repair_is_bounded_to_two_calls_and_reused(self):
        manifest = self._enable_targeted_run()
        snapshots = manifest["registry_snapshot"]
        call_count = 0

        def repair_call(target, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                content = '{"items": ['
            else:
                _data, valid = self._fake_call(target, **kwargs)
                content = valid.assistant_content
            receipt = self._receipt(
                target,
                call_index=call_count,
                content=content,
            )
            return {"choices": [{"message": {"content": content}}]}, receipt

        with patch.object(
            pipeline,
            "resolve_attempt_targets",
            return_value=(_target(), None, snapshots),
        ), patch.object(pipeline, "_verify_audit", return_value=None):
            result = pipeline.run_distillation_sync(self.run_dir, call_fn=repair_call)
            repeated = pipeline.run_distillation_sync(
                self.run_dir,
                call_fn=lambda *_args, **_kwargs: self.fail(
                    "bounded repair result was not reused"
                ),
            )

        self.assertEqual(2, call_count)
        self.assertTrue(result["review_ready"])
        self.assertTrue(repeated["review_ready"])
        state = json.loads((self.run_dir / "targeted_unit_state.json").read_text())
        record = next(iter(state["units"].values()))
        self.assertEqual(2, record["call_count"])
        self.assertTrue(record["normal_receipt_path"])
        self.assertTrue(record["repair_receipt_path"])

    def test_targeted_run_deduplicates_same_claim_and_evidence_across_units(self):
        manifest = self._enable_targeted_run()
        snapshots = manifest["registry_snapshot"]
        unit_manifest = json.loads((self.run_dir / "unit_manifest.json").read_text())
        duplicate = {
            **unit_manifest["units"][0],
            "unit_id": "sha256:duplicate-targeted-unit",
            "structure_child_index": 2,
            "structure_child_count": 2,
        }
        unit_manifest["units"].append(duplicate)
        pipeline._atomic_write_json(self.run_dir / "unit_manifest.json", unit_manifest)
        call_count = 0

        def duplicate_call(target, **kwargs):
            nonlocal call_count
            call_count += 1
            _data, valid = self._fake_call(target, **kwargs)
            receipt = self._receipt(
                target,
                call_index=call_count,
                content=valid.assistant_content,
            )
            return {"choices": [{"message": {"content": valid.assistant_content}}]}, receipt

        with patch.object(
            pipeline,
            "resolve_attempt_targets",
            return_value=(_target(), None, snapshots),
        ), patch.object(pipeline, "_verify_audit", return_value=None):
            result = pipeline.run_distillation_sync(
                self.run_dir,
                call_fn=duplicate_call,
            )

        self.assertEqual(2, call_count)
        self.assertEqual(1, result["item_count"])
        aggregate = json.loads((self.run_dir / "aggregate_artifact.json").read_text())
        self.assertEqual(1, len(aggregate["items"]))

    def test_targeted_run_rejects_forbidden_model_before_transport(self):
        self._enable_targeted_run()
        for forbidden_identity in (
            "MiniMax-M2.7",
            "MINIMAX-M2.7",
            "minimax_m2.7",
        ):
            with self.subTest(forbidden_identity=forbidden_identity):
                # Outer layer: the outbound target refuses to be built at all.
                from app.core.forbidden_models import ForbiddenModelError

                with self.assertRaises(ForbiddenModelError):
                    _target(forbidden_identity)

                # Inner layer: even if a target reaches the pipeline some other
                # way, the pipeline still blocks it before transport.
                forbidden = _target(forbidden_identity, bypass_outbound_gate=True)
                snapshots = {
                    "config_version": 3,
                    "distiller": pipeline._target_snapshot(forbidden),
                    "reviewer": None,
                }
                manifest = pipeline.load_manifest(self.run_dir)
                manifest["registry_snapshot"] = snapshots
                pipeline._atomic_write_json(
                    self.run_dir / "source_manifest.json",
                    manifest,
                )
                transport = MagicMock()

                with patch.object(
                    pipeline,
                    "resolve_attempt_targets",
                    return_value=(forbidden, None, snapshots),
                ):
                    with self.assertRaisesRegex(
                        pipeline.DocumentDistillationError,
                        "targeted_model_forbidden",
                    ):
                        pipeline.run_distillation_sync(
                            self.run_dir,
                            call_fn=transport,
                        )
                transport.assert_not_called()

    def test_table_caption_candidate_keeps_caption_ref(self):
        block = {
            "block_id": "sblock-table-caption",
            "parent_page_block_id": "tblock-caption-1",
            "page_no": 3,
            "paragraph_id": "table-caption-1",
            "locator": "page:3;table:table-1;caption:1",
            "block_kind": "table_caption",
            "source_role": "table_candidate",
            "text": "表 1 推荐矩阵",
            "source_ref": {
                "source_type": "document_table_caption",
                "parse_run_id": "parse-run-1",
                "table_id": "table-1",
                "caption_id": "caption-1",
                "bbox": [1, 2, 3, 4],
            },
        }
        fragment = pipeline.scope_engine.build_evidence_fragments(block)[0]
        unit = {
            "unit_id": "unit-table-caption",
            "structure_node_id": "node-table",
            "role": "table_candidate",
            "label": "表 1 推荐矩阵",
            "blocks": [block],
            "evidence_block_ids": [block["block_id"]],
            "evidence_fragments": [fragment],
        }
        raw = json.dumps(
            {
                "node_complete": True,
                "items": [
                    {
                        "source_record_id": "table-title",
                        "item_type": "evidence_summary",
                        "claim_text": "该表为推荐矩阵。",
                        "normalized_payload": {"table_knowledge_type": "table_fact"},
                        "evidence_spans": [
                            {"source_block_id": block["block_id"], "evidence_span_id": fragment["evidence_span_id"]}
                        ],
                        "proposed_outlets": ["source_rag_only"],
                    }
                ],
            },
            ensure_ascii=False,
        )
        manifest = pipeline.load_manifest(self.run_dir)
        manifest["parse_run_id"] = "parse-run-1"

        items, complete = pipeline._parse_scope_unit_items(manifest, unit, raw)

        self.assertTrue(complete)
        ref = items[0]["source_refs"][0]
        self.assertEqual(ref["caption_id"], "caption-1")
        self.assertEqual(items[0]["normalized_payload"]["table_source"]["caption_ids"], ["caption-1"])

    def test_final_scope_call_requests_completion_audit_without_restatement(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        scope = json.loads((self.run_dir / "scope_contract.json").read_text())
        unit = json.loads((self.run_dir / "unit_manifest.json").read_text())["units"][0]
        structural = json.loads((self.run_dir / "structural_packet.json").read_text())
        unit["blocks"] = structural["blocks"]
        unit["evidence_fragments"] = pipeline.scope_engine.build_evidence_fragments(structural["blocks"][0])
        payload = json.loads(
            pipeline._scope_unit_user_content(
                manifest,
                scope,
                unit,
                continuation_index=4,
                prior_source_record_ids=["prior-claim"],
            )
        )
        self.assertEqual(payload["output_contract"]["max_items_this_call"], 3)
        self.assertTrue(payload["output_contract"]["single_fragment_completion"])
        self.assertIn("set node_complete=true", payload["output_contract"]["single_fragment_instruction"])
        self.assertTrue(payload["output_contract"]["final_completion_audit"])
        self.assertIn("items=[] and node_complete=true", payload["output_contract"]["final_completion_instruction"])

    def test_table_scope_call_budget_scales_with_unique_cells(self):
        unit = {
            "blocks": [
                {
                    "block_kind": "table_row",
                    "source_ref": {"cell_ids": [f"cell-{index}" for index in range(12)]},
                }
            ]
        }
        self.assertEqual(pipeline._scope_unit_max_calls(unit, 4), 6)
        self.assertEqual(pipeline._scope_unit_max_calls({"blocks": []}, 4), 4)
        self.assertEqual(
            pipeline._scope_unit_max_calls(
                {
                    "blocks": [
                        {
                            "block_kind": "table_footnote",
                            "text": "A；B；C；D；E；F；G；H；I；J；K",
                        }
                    ]
                },
                4,
            ),
            6,
        )

        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        scope = json.loads((self.run_dir / "scope_contract.json").read_text())
        scope_unit = json.loads((self.run_dir / "unit_manifest.json").read_text())["units"][0]
        structural = json.loads((self.run_dir / "structural_packet.json").read_text())
        scope_unit["blocks"] = structural["blocks"]
        scope_unit["evidence_fragments"] = pipeline.scope_engine.build_evidence_fragments(structural["blocks"][0])
        fourth = json.loads(
            pipeline._scope_unit_user_content(
                manifest,
                scope,
                scope_unit,
                continuation_index=4,
                prior_source_record_ids=[],
                max_calls=6,
            )
        )
        fifth = json.loads(
            pipeline._scope_unit_user_content(
                manifest,
                scope,
                scope_unit,
                continuation_index=5,
                prior_source_record_ids=[],
                max_calls=6,
            )
        )
        sixth = json.loads(
            pipeline._scope_unit_user_content(
                manifest,
                scope,
                scope_unit,
                continuation_index=6,
                prior_source_record_ids=[],
                max_calls=6,
            )
        )
        self.assertFalse(fourth["output_contract"]["final_completion_audit"])
        self.assertFalse(fifth["output_contract"]["final_completion_audit"])
        self.assertTrue(sixth["output_contract"]["final_completion_audit"])

    def test_scope_model_output_without_explicit_node_complete_fails_closed(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        unit = json.loads((self.run_dir / "unit_manifest.json").read_text())["units"][0]
        structural = json.loads((self.run_dir / "structural_packet.json").read_text())
        block = structural["blocks"][0]
        fragment = pipeline.scope_engine.build_evidence_fragments(block)[0]
        unit["blocks"] = structural["blocks"]
        unit["evidence_fragments"] = [fragment]
        raw = json.dumps(
            {
                "items": [
                    {
                        "source_record_id": "explicit-completion-required",
                        "item_type": "recommendation",
                        "subject": {},
                        "claim_text": "Directly supported claim.",
                        "condition_expression": {},
                        "required_facts": [],
                        "normalized_payload": {},
                        "evidence_spans": [
                            {"source_block_id": block["block_id"], "evidence_span_id": fragment["evidence_span_id"]}
                        ],
                        "proposed_outlets": ["source_rag_only"],
                    }
                ]
            }
        )
        items, node_complete = pipeline._parse_scope_unit_items(manifest, unit, raw)
        self.assertEqual(len(items), 1)
        self.assertFalse(node_complete)

    def test_scope_parser_ignores_null_item_without_dropping_valid_claim(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        unit = json.loads((self.run_dir / "unit_manifest.json").read_text())["units"][0]
        structural = json.loads((self.run_dir / "structural_packet.json").read_text())
        block = structural["blocks"][0]
        fragment = pipeline.scope_engine.build_evidence_fragments(block)[0]
        unit["blocks"] = structural["blocks"]
        unit["evidence_fragments"] = [fragment]
        raw = json.dumps(
            {
                "items": [
                    {
                        "source_record_id": "valid-before-null",
                        "item_type": "monitoring_recommendation",
                        "claim_text": "妊娠期间应监测血药浓度。",
                        "evidence_spans": [
                            {
                                "source_block_id": block["block_id"],
                                "evidence_span_id": fragment["evidence_span_id"],
                            }
                        ],
                        "proposed_outlets": ["source_rag_only"],
                    },
                    None,
                ],
                "node_complete": True,
            },
            ensure_ascii=False,
        )

        items, node_complete = pipeline._parse_scope_unit_items(manifest, unit, raw)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_record_id"], "valid-before-null")
        self.assertTrue(node_complete)

    def test_reviewer_suggestions_are_batched_and_require_complete_item_coverage(self):
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        manifest["distillation_output_hash"] = "sha256:output"
        manifest["unit_call_set_hash"] = "sha256:calls"
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)
        items = [
            {
                "item_id": f"item-{index}",
                "item_type": "recommendation",
                "claim_text": f"claim-{index}",
                "source_refs": [{"quote_hash": f"sha256:{index}"}],
            }
            for index in range(25)
        ]
        pipeline._atomic_write_json(self.run_dir / "aggregate_artifact.json", {"items": items})
        calls: list[list[str]] = []

        def fake_review_call(target, **kwargs):
            batch = json.loads(kwargs["messages"][1]["content"])["items"]
            calls.append([item["item_id"] for item in batch])
            content = (
                "not-json"
                if len(calls) == 1
                else json.dumps(
                    {
                        "items": [
                            {
                                "item_id": item["item_id"],
                                "suggested_action": "accept",
                                "evidence_support": "direct",
                                "reason": "direct",
                            }
                            for item in batch
                        ]
                    }
                )
            )
            receipt = ChatCompletionReceipt(
                logical_call_id=f"logical-review-{len(calls)}",
                request_hash=f"request-review-{len(calls)}",
                audit_call_id=f"audit-review-{len(calls)}",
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
                usage={},
            )
            return {}, receipt

        with patch.object(pipeline, "_verify_audit", return_value=None):
            output = pipeline.run_reviewer_suggestions_sync(
                self.run_dir,
                _target("reviewer-model"),
                call_fn=fake_review_call,
            )
        self.assertEqual([len(batch) for batch in calls], [5, 5, 5, 5, 5, 5])
        self.assertEqual(output["reviewed_item_count"], 25)
        self.assertEqual(len(output["review_call_ids"]), 5)
        self.assertEqual(len(output["suggestions"]), 25)

    def test_scope_run_uses_exact_span_and_opens_review_only_after_complete_coverage(self):
        pipeline.write_state(self.run_dir, error_code="coverage_gate_failed", retryable=True)
        with patch.object(pipeline, "resolve_attempt_targets", return_value=(_target(), None, {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None})), patch.object(
            pipeline, "_verify_audit", return_value=None
        ):
            result = pipeline.run_distillation_sync(self.run_dir, call_fn=self._fake_call)
        self.assertTrue(result["review_ready"])
        item = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]
        block = json.loads((self.run_dir / "structural_packet.json").read_text())["blocks"][0]
        fragment = pipeline.scope_engine.build_evidence_fragments(block)[0]
        self.assertEqual(item["source_refs"][0]["quote_text"], "推荐意见 1 妊娠期间应监测血药浓度，并根据结果调整剂量。")
        self.assertEqual(item["source_refs"][0]["evidence_span_id"], fragment["evidence_span_id"])
        state = pipeline.load_state(self.run_dir)
        self.assertEqual(state["stage"], "awaiting_human_review")
        self.assertEqual(state["error_code"], "")
        self.assertFalse(state["retryable"])
        coverage = json.loads((self.run_dir / "coverage_ledger.json").read_text())
        self.assertTrue(coverage["review_ready"])

    def test_scope_validation_failure_gets_bounded_repair_call(self):
        calls: list[int] = []

        def fake_call(target, **kwargs):
            call_index = len(calls) + 1
            calls.append(call_index)
            block = json.loads((self.run_dir / "structural_packet.json").read_text())["blocks"][0]
            fragment = pipeline.scope_engine.build_evidence_fragments(block)[0]
            content = (
                '{"items": ['
                if call_index == 4
                else json.dumps(
                    {
                        "node_complete": call_index == 5,
                        "items": (
                            [
                                {
                                    "source_record_id": "repaired-final-call",
                                    "item_type": "monitoring_recommendation",
                                    "subject": {"population": "pregnancy"},
                                    "claim_text": "妊娠期间应监测血药浓度。",
                                    "condition_expression": {},
                                    "required_facts": ["patient.pregnancy"],
                                    "normalized_payload": {},
                                    "evidence_spans": [
                                        {
                                            "source_block_id": block["block_id"],
                                            "evidence_span_id": fragment["evidence_span_id"],
                                        }
                                    ],
                                    "proposed_outlets": ["source_rag_only"],
                                }
                            ]
                            if call_index == 5
                            else []
                        ),
                    }
                )
            )
            receipt = ChatCompletionReceipt(
                logical_call_id=f"logical-repair-{call_index}",
                request_hash=f"request-repair-{call_index}",
                audit_call_id=f"audit-repair-{call_index}",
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
                usage={},
            )
            return {"choices": [{"message": {"content": content}}]}, receipt

        with patch.object(
            pipeline,
            "resolve_attempt_targets",
            return_value=(
                _target(),
                None,
                {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None},
            ),
        ), patch.object(pipeline, "_verify_audit", return_value=None):
            result = pipeline.run_distillation_sync(self.run_dir, call_fn=fake_call)

        self.assertEqual(calls, [1, 2, 3, 4, 5])
        self.assertTrue(result["review_ready"])
        self.assertEqual(pipeline.load_state(self.run_dir)["stage"], "awaiting_human_review")

    def test_source_coverage_file_is_not_advanced_before_db_commit(self):
        structural = json.loads((self.run_dir / "structural_packet.json").read_text())
        block = structural["blocks"][0]
        document_ir = {
            "parse_run_id": "parse-run-1",
            "ir_hash": "sha256:ir",
            "blocks": [
                {
                    "block_id": block["block_id"],
                    "page_no": block["page_no"],
                    "locator": block["locator"],
                    "role_hint": "body",
                }
            ],
            "tables": [],
            "table_rows": [],
            "table_cells": [],
        }
        source_coverage = pipeline.source_coverage_engine.build_source_coverage_ledger(document_ir)
        source_coverage_path = self.run_dir / "source_coverage_ledger.json"
        pipeline._atomic_write_json(source_coverage_path, source_coverage)
        original_bytes = source_coverage_path.read_bytes()
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        manifest["parse_run_id"] = "parse-run-1"
        manifest["coverage_state_hash"] = source_coverage["coverage_state_hash"]
        pipeline._atomic_write_json(self.run_dir / "source_manifest.json", manifest)

        fake_conn = MagicMock()
        conn_cm = MagicMock()
        conn_cm.__enter__.return_value = fake_conn
        conn_cm.__exit__.return_value = False
        with patch.object(
            pipeline,
            "resolve_attempt_targets",
            return_value=(_target(), None, {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None}),
        ), patch.object(pipeline, "_verify_audit", return_value=None), patch.object(
            pipeline, "get_conn", return_value=conn_cm
        ), patch.object(
            pipeline.parse_orchestrator,
            "persist_coverage_ledger",
            side_effect=pipeline.parse_orchestrator.DocumentParseOrchestratorError("coverage_state_conflict"),
        ):
            with self.assertRaisesRegex(pipeline.DocumentDistillationError, "coverage_state_conflict"):
                pipeline.run_distillation_sync(self.run_dir, call_fn=self._fake_call)

        self.assertEqual(source_coverage_path.read_bytes(), original_bytes)
        fake_conn.commit.assert_not_called()

    def test_scope_accepted_subset_import_uses_scope_artifacts_without_single_raw_receipt(self):
        from app.services import knowledge_item_service

        with patch.object(pipeline, "resolve_attempt_targets", return_value=(_target(), None, {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None})), patch.object(
            pipeline, "_verify_audit", return_value=None
        ):
            pipeline.run_distillation_sync(self.run_dir, call_fn=self._fake_call)
        item_id = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]["item_id"]
        pipeline.save_human_content_decisions(
            self.run_dir,
            [{"item_id": item_id, "action": "accept", "pdf_spot_check_passed": True}],
            reviewer_id="human",
            expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
        )
        with patch.object(knowledge_item_service, "fetch_all", return_value=[]), patch.object(
            knowledge_item_service, "fetch_one", return_value=None
        ), patch.object(
            knowledge_item_service.workbench, "load_manifest", return_value=pipeline.load_manifest(self.run_dir)
        ):
            report = knowledge_item_service.import_workbench_run_to_knowledge_staging(
                object(),
                self.run_dir,
                collection_id="scope-subset-dry-run",
                dry_run=True,
                accepted_subset=True,
            )
        self.assertEqual(report["canonical_item_count"], 1)
        self.assertEqual(report["importable_item_count"], 1)
        self.assertEqual(report["items_by_review_status"], {"pending": 1})
        self.assertEqual(report["items_by_execution_class"], {"support_only": 1})

        item = pipeline.load_multi_unit_artifacts(self.run_dir)["knowledge_items"][0]
        item["source_refs"][0].update(
            {
                "source_type": "document_table_row",
                "parse_run_id": "parse-run-1",
                "table_id": "table-1",
                "row_id": "row-1",
                "cell_ids": ["cell-1", "cell-2"],
            }
        )
        manifest = pipeline.load_manifest(self.run_dir)
        capsules = knowledge_item_service._capsules_for_workbench_item(
            collection_id="scope-subset-dry-run",
            item=item,
            manifest=manifest,
            source_authority="test-authority",
            source_doc_type_db="guideline",
            source_manifest_id="sha256:test-manifest",
            now="2026-07-16T00:00:00+00:00",
        )
        row = knowledge_item_service._item_row_for_workbench_item(
            collection_id="scope-subset-dry-run",
            item=item,
            capsules=capsules,
            manifest=manifest,
            quality={},
            decision={"action": "accept", "reviewer_id": "human"},
            source_authority="test-authority",
            source_doc_type_db="guideline",
            source_manifest_id="sha256:test-manifest",
            now="2026-07-16T00:00:00+00:00",
        )
        persisted_ref = json.loads(row["source_refs_json"])[0]
        self.assertEqual("table-1", persisted_ref["table_id"])
        self.assertEqual("row-1", persisted_ref["row_id"])
        self.assertEqual(["cell-1", "cell-2"], persisted_ref["cell_ids"])
        self.assertEqual(capsules[0]["quote_hash"], persisted_ref["quote_hash"])

        with patch.object(knowledge_item_service, "fetch_all", return_value=[]), patch.object(
            knowledge_item_service,
            "fetch_one",
            return_value={"item_id": "existing", "collection_id": "another-collection"},
        ), patch.object(
            knowledge_item_service.workbench, "load_manifest", return_value=pipeline.load_manifest(self.run_dir)
        ):
            with self.assertRaisesRegex(ValueError, "knowledge_item_collection_conflict"):
                knowledge_item_service.import_workbench_run_to_knowledge_staging(
                    object(),
                    self.run_dir,
                    collection_id="scope-subset-dry-run",
                    dry_run=True,
                    accepted_subset=True,
                )

    def test_scope_validation_ignores_bad_quote_hash_on_rejected_item(self):
        with patch.object(
            pipeline,
            "resolve_attempt_targets",
            return_value=(
                _target(),
                None,
                {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None},
            ),
        ), patch.object(pipeline, "_verify_audit", return_value=None):
            pipeline.run_distillation_sync(self.run_dir, call_fn=self._fake_call)

        aggregate_path = self.run_dir / "aggregate_artifact.json"
        drafts_path = self.run_dir / "knowledge_item_drafts.json"
        aggregate = json.loads(aggregate_path.read_text())
        drafts = json.loads(drafts_path.read_text())
        accepted_item = aggregate["items"][0]
        rejected_item = json.loads(json.dumps(accepted_item))
        rejected_item["item_id"] = "sha256:rejected-bad-quote-hash"
        rejected_item["source_refs"][0]["quote_hash"] = "sha256:invalid"
        aggregate["items"].append(rejected_item)
        drafts["items"].append(rejected_item)
        pipeline._atomic_write_json(aggregate_path, aggregate)
        pipeline._atomic_write_json(drafts_path, drafts)

        pipeline.save_human_content_decisions(
            self.run_dir,
            [
                {"item_id": accepted_item["item_id"], "action": "accept", "pdf_spot_check_passed": True},
                {"item_id": rejected_item["item_id"], "action": "reject"},
            ],
            reviewer_id="human",
            expected_decisions_hash=pipeline.human_decisions_hash(self.run_dir),
        )
        with patch.object(pipeline, "_verify_audit", return_value=None):
            quality = pipeline.validate_scope_run(self.run_dir, write_artifacts=False)

        self.assertTrue(quality["go_qualified"])
        self.assertEqual(quality["accepted_count"], 1)
        self.assertEqual(quality["reject_count"], 1)

    def test_scope_retry_uses_new_attempt_only_for_selected_structure_node(self):
        with patch.object(pipeline, "resolve_attempt_targets", return_value=(_target(), None, {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None})), patch.object(
            pipeline, "_verify_audit", return_value=None
        ):
            pipeline.run_distillation_sync(self.run_dir, call_fn=self._fake_call)
        structure_map = json.loads((self.run_dir / "structure_map.json").read_text())
        scope = json.loads((self.run_dir / "scope_contract.json").read_text())
        original_unit_id = json.loads((self.run_dir / "unit_manifest.json").read_text())["units"][0]["unit_id"]
        node_id = scope["selected_structure_node_ids"][0]
        pipeline.save_scope_resolutions(
            self.run_dir,
            {
                "expected_structure_map_hash": structure_map["structure_map_hash"],
                "expected_scope_hash": scope["scope_hash"],
                "decisions": [{"structure_node_id": node_id, "action": "retry", "reason": "retry truncated output"}],
            },
            reviewer_id="human",
        )
        manifest = json.loads((self.run_dir / "source_manifest.json").read_text())
        self.assertEqual(manifest["structure_node_attempts"], {node_id: 2})
        self.assertEqual(manifest["structure_node_fragment_limits"], {node_id: 3})
        self.assertEqual(manifest["scope_hash"], scope["scope_hash"])
        self.assertEqual(json.loads((self.run_dir / "unit_manifest.json").read_text())["units"][0]["unit_id"], original_unit_id)
        self.assertEqual(pipeline.load_state(self.run_dir)["attempt_no"], 2)
        with patch.object(pipeline, "resolve_attempt_targets", return_value=(_target(), None, {"config_version": 3, "distiller": pipeline._target_snapshot(_target()), "reviewer": None})), patch.object(
            pipeline, "_verify_audit", return_value=None
        ):
            pipeline.run_distillation_sync(self.run_dir, call_fn=self._fake_call)
        unit_id = json.loads((self.run_dir / "unit_manifest.json").read_text())["units"][0]["unit_id"].replace("sha256:", "")
        self.assertTrue((self.run_dir / "attempts" / "2" / "units" / unit_id / "calls" / "1" / "model_receipt.json").exists())


class EnqueueDocumentDistillationTests(unittest.IsolatedAsyncioTestCase):
    """Enqueue must not report a run as active before Redis is actually reachable."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name) / "run-enqueue"
        self.run_dir.mkdir()
        pipeline.write_state(self.run_dir, attempt_no=1, stage="prepared", status="prepared")

    def tearDown(self):
        self.tmp.cleanup()

    async def test_redis_connection_failure_leaves_run_prepared(self):
        import arq.connections

        async def failing_create_pool(*_args, **_kwargs):
            raise OSError("redis unavailable")

        with patch.object(pipeline, "resolve_run_dir", return_value=self.run_dir), patch.object(
            arq.connections, "create_pool", failing_create_pool
        ):
            with self.assertRaises(OSError):
                await pipeline.enqueue_document_distillation(self.run_dir.name)

        state = pipeline.load_state(self.run_dir)
        self.assertEqual("prepared", state["stage"])
        self.assertEqual("prepared", state["status"])
        self.assertEqual("", state["job_id"])
        self.assertEqual(1, state["attempt_no"])


class _StubJobStatus:
    """Enough of ``arq.jobs.Job`` to drive the compensation matrix."""

    def __init__(self, status=None, *, raises: Exception | None = None, result_info=None):
        self._status = status
        self._raises = raises
        self._result_info = result_info

    def __call__(self, job_id, redis, _queue_name=None):
        self.job_id = job_id
        self.queue_name = _queue_name
        return self

    async def status(self):
        if self._raises is not None:
            raise self._raises
        return self._status

    async def result_info(self):
        if isinstance(self._result_info, Exception):
            raise self._result_info
        return self._result_info


def _job_result(
    *,
    job_id: str,
    queue_name: str,
    success: bool = True,
    result: object = None,
):
    from datetime import datetime, timezone

    from arq.jobs import JobResult

    now = datetime.now(timezone.utc)
    return JobResult(
        function="run_document_distillation_job",
        args=(),
        kwargs={},
        job_try=1,
        enqueue_time=now,
        score=None,
        job_id=job_id,
        success=success,
        result=result,
        start_time=now,
        finish_time=now,
        queue_name=queue_name,
    )


class EnqueueCompensationTests(unittest.IsolatedAsyncioTestCase):
    """`create_pool` succeeding is not `enqueue_job` succeeding.

    The run is deliberately written as ``queued`` *before* the job is submitted,
    so the worker can never see an attempt the state does not know about. That
    ordering makes a failed or ambiguous enqueue dangerous in the other
    direction: without compensation the run stays ``queued`` forever with nothing
    behind it, which is precisely how the field case ended up showing "排队中"
    with no current source. Every branch below must end in a decided state.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name) / "run-compensate"
        self.run_dir.mkdir()
        pipeline.write_state(self.run_dir, attempt_no=1, stage="prepared", status="prepared")
        self.identity = pipeline.current_queue_identity()
        self.job_id = self.identity.job_id(self.run_dir.name, 1)

    def tearDown(self):
        self.tmp.cleanup()

    def _pool(self, *, enqueue_result=None, enqueue_error: Exception | None = None):
        pool = AsyncMock()
        if enqueue_error is not None:
            pool.enqueue_job.side_effect = enqueue_error
        else:
            pool.enqueue_job.return_value = enqueue_result
        return pool

    async def _enqueue(self, pool, job_stub):
        with patch.object(pipeline, "resolve_run_dir", return_value=self.run_dir), patch(
            "arq.connections.create_pool", AsyncMock(return_value=pool)
        ), patch("arq.jobs.Job", job_stub):
            return await pipeline.enqueue_document_distillation(self.run_dir.name)

    async def test_enqueue_exception_but_job_is_actually_queued_is_reported_active(self):
        from arq.jobs import JobStatus

        result = await self._enqueue(
            self._pool(enqueue_error=RuntimeError("connection reset")),
            _StubJobStatus(JobStatus.queued),
        )
        self.assertTrue(result["already_active"])
        self.assertEqual(result["job_id"], self.job_id)
        state = pipeline.load_state(self.run_dir)
        self.assertEqual(state["stage"], "queued")
        self.assertEqual(state["job_id"], self.job_id)

    async def test_enqueue_returning_none_with_no_job_behind_it_is_orphaned_not_queued(self):
        from arq.jobs import JobStatus

        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._enqueue(self._pool(enqueue_result=None), _StubJobStatus(JobStatus.not_found))
        self.assertEqual(caught.exception.code, "job_enqueue_orphaned")
        state = pipeline.load_state(self.run_dir)
        # The decisive assertion: never left as a queued run with no job.
        self.assertEqual(state["stage"], "orphaned_job")
        self.assertEqual(state["job_id"], "")
        self.assertTrue(state["retryable"])

    async def test_unqueryable_status_is_recorded_as_unknown_and_keeps_the_exact_job_id(self):
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._enqueue(
                self._pool(enqueue_error=RuntimeError("boom")),
                _StubJobStatus(raises=RuntimeError("redis went away")),
            )
        self.assertEqual(caught.exception.code, "enqueue_status_unknown")
        state = pipeline.load_state(self.run_dir)
        self.assertEqual(state["stage"], pipeline.ENQUEUE_UNKNOWN_STAGE)
        # The job id survives on purpose: the next recovery must re-check *this*
        # job before it is allowed to create a rival attempt.
        self.assertEqual(state["job_id"], self.job_id)
        self.assertEqual(state["attempt_no"], 1)
        self.assertTrue(state["retryable"])

    async def test_complete_but_stale_job_ignored_is_not_business_success(self):
        from arq.jobs import JobStatus

        stub = _StubJobStatus(
            JobStatus.complete,
            result_info=_job_result(
                job_id=self.job_id,
                queue_name=self.identity.queue_name,
                success=True,
                result={"run_id": self.run_dir.name, "status": "stale_job_ignored"},
            ),
        )
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._enqueue(self._pool(enqueue_result=None), stub)
        self.assertEqual(caught.exception.code, "job_enqueue_orphaned")
        state = pipeline.load_state(self.run_dir)
        self.assertEqual(state["stage"], "orphaned_job")

    async def test_complete_with_queue_identity_mismatch_is_not_business_success(self):
        from arq.jobs import JobStatus

        stub = _StubJobStatus(
            JobStatus.complete,
            result_info=_job_result(
                job_id=self.job_id,
                queue_name=self.identity.queue_name,
                success=True,
                result={"run_id": self.run_dir.name, "status": "queue_identity_mismatch"},
            ),
        )
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._enqueue(self._pool(enqueue_result=None), stub)
        self.assertEqual(caught.exception.code, "job_enqueue_orphaned")
        self.assertEqual(pipeline.load_state(self.run_dir)["stage"], "orphaned_job")

    async def test_complete_with_failed_result_is_retryable_failure(self):
        from arq.jobs import JobStatus

        stub = _StubJobStatus(
            JobStatus.complete,
            result_info=_job_result(
                job_id=self.job_id,
                queue_name=self.identity.queue_name,
                success=False,
                result=RuntimeError("pipeline blew up"),
            ),
        )
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._enqueue(self._pool(enqueue_result=None), stub)
        self.assertEqual(caught.exception.code, "job_attempt_failed")
        state = pipeline.load_state(self.run_dir)
        self.assertEqual(state["stage"], "failed")
        self.assertTrue(state["retryable"])

    async def test_complete_with_an_unknown_result_shape_is_unknown_not_success(self):
        from arq.jobs import JobStatus

        stub = _StubJobStatus(
            JobStatus.complete,
            result_info=_job_result(
                job_id=self.job_id,
                queue_name=self.identity.queue_name,
                success=True,
                result="a string, not a run result",
            ),
        )
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._enqueue(self._pool(enqueue_result=None), stub)
        self.assertEqual(caught.exception.code, "enqueue_status_unknown")
        self.assertEqual(pipeline.load_state(self.run_dir)["stage"], pipeline.ENQUEUE_UNKNOWN_STAGE)

    async def test_complete_result_from_another_queue_is_never_trusted(self):
        from arq.jobs import JobStatus

        stub = _StubJobStatus(
            JobStatus.complete,
            result_info=_job_result(
                job_id=self.job_id,
                # ARQ's result key is global, so a result written by a worker on
                # another queue is readable here. It proves nothing about us.
                queue_name="arq:document_distillation:local-someone-else",
                success=True,
                result={"run_id": self.run_dir.name, "source_ready": True},
            ),
        )
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._enqueue(self._pool(enqueue_result=None), stub)
        self.assertEqual(caught.exception.code, "enqueue_status_unknown")

    async def test_complete_result_contradicting_the_persisted_state_is_unknown(self):
        from arq.jobs import JobStatus

        stub = _StubJobStatus(
            JobStatus.complete,
            result_info=_job_result(
                job_id=self.job_id,
                queue_name=self.identity.queue_name,
                success=True,
                # Claims completion while the run is still persisted as queued.
                result={"run_id": self.run_dir.name, "source_ready": True},
            ),
        )
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._enqueue(self._pool(enqueue_result=None), stub)
        self.assertEqual(caught.exception.code, "enqueue_status_unknown")

    async def test_compensation_never_overwrites_a_newer_attempt(self):
        from arq.jobs import JobStatus

        superseding_job_id = self.identity.job_id(self.run_dir.name, 7)

        async def enqueue_job(*_args, **_kwargs):
            # A concurrent producer commits a newer attempt between our write and
            # our compensation decision.
            pipeline.write_state(
                self.run_dir, job_id=superseding_job_id, attempt_no=7, stage="queued", status="queued"
            )
            return None

        pool = AsyncMock()
        pool.enqueue_job.side_effect = enqueue_job
        with self.assertRaises(pipeline.DocumentDistillationError):
            await self._enqueue(pool, _StubJobStatus(JobStatus.not_found))
        state = pipeline.load_state(self.run_dir)
        self.assertEqual(state["job_id"], superseding_job_id)
        self.assertEqual(state["attempt_no"], 7)
        self.assertEqual(state["stage"], "queued")

    async def test_enqueue_unknown_recovery_recognises_a_live_job_instead_of_bumping(self):
        from arq.jobs import JobStatus

        pipeline.write_state(
            self.run_dir,
            job_id=self.job_id,
            attempt_no=1,
            queue_identity=self.identity.state_block(),
            stage=pipeline.ENQUEUE_UNKNOWN_STAGE,
            status="failed",
            retryable=True,
        )
        pool = AsyncMock()
        with patch.object(pipeline, "resolve_run_dir", return_value=self.run_dir), patch(
            "arq.connections.create_pool", AsyncMock(return_value=pool)
        ), patch("arq.jobs.Job", _StubJobStatus(JobStatus.in_progress)):
            result = await pipeline.enqueue_document_distillation(self.run_dir.name, retry=True)
        self.assertTrue(result["already_active"])
        self.assertEqual(result["job_id"], self.job_id)
        # A user pressing 恢复 must never create a rival for a job that is running.
        pool.enqueue_job.assert_not_awaited()
        self.assertEqual(pipeline.load_state(self.run_dir)["attempt_no"], 1)

    async def test_enqueue_unknown_recovery_creates_the_next_attempt_once_the_job_is_gone(self):
        from arq.jobs import JobStatus

        pipeline.write_state(
            self.run_dir,
            job_id=self.job_id,
            attempt_no=1,
            queue_identity=self.identity.state_block(),
            stage=pipeline.ENQUEUE_UNKNOWN_STAGE,
            status="failed",
            retryable=True,
        )
        pool = AsyncMock()
        pool.enqueue_job.return_value = object()
        with patch.object(pipeline, "resolve_run_dir", return_value=self.run_dir), patch(
            "arq.connections.create_pool", AsyncMock(return_value=pool)
        ), patch("arq.jobs.Job", _StubJobStatus(JobStatus.not_found)):
            result = await pipeline.enqueue_document_distillation(self.run_dir.name, retry=True)
        self.assertFalse(result["already_active"])
        self.assertEqual(result["attempt_no"], 2)
        pool.enqueue_job.assert_awaited_once()


class NamespacedEnqueuePayloadTests(unittest.IsolatedAsyncioTestCase):
    """A namespaced producer must namespace queue, job id, payload and state."""

    async def test_namespaced_producer_writes_all_four_identity_carriers(self):
        identity = queue_identity.resolve_queue_identity("local-aaaa")
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-ns"
            run_dir.mkdir()
            pipeline.write_state(run_dir, attempt_no=1, stage="prepared", status="prepared")
            pool = AsyncMock()
            pool.enqueue_job.return_value = object()
            with patch.object(pipeline, "resolve_run_dir", return_value=run_dir), patch.object(
                pipeline, "current_queue_identity", return_value=identity
            ), patch("arq.connections.create_pool", AsyncMock(return_value=pool)):
                result = await pipeline.enqueue_document_distillation(run_dir.name)

            state = pipeline.load_state(run_dir)

        expected_job_id = identity.job_id(run_dir.name, 1)
        self.assertEqual(result["job_id"], expected_job_id)
        self.assertEqual(state["job_id"], expected_job_id)
        self.assertEqual(state["queue_identity"], identity.state_block())
        _args, kwargs = pool.enqueue_job.await_args
        self.assertEqual(kwargs["_queue_name"], identity.queue_name)
        self.assertEqual(kwargs["_job_id"], expected_job_id)
        self.assertEqual(kwargs["runtime_id"], "local-aaaa")
        self.assertEqual(kwargs["payload_version"], 2)

    async def test_legacy_producer_sends_the_historical_three_argument_payload(self):
        identity = queue_identity.resolve_queue_identity(None)
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-legacy"
            run_dir.mkdir()
            pipeline.write_state(run_dir, attempt_no=1, stage="prepared", status="prepared")
            pool = AsyncMock()
            pool.enqueue_job.return_value = object()
            with patch.object(pipeline, "resolve_run_dir", return_value=run_dir), patch.object(
                pipeline, "current_queue_identity", return_value=identity
            ), patch("arq.connections.create_pool", AsyncMock(return_value=pool)):
                result = await pipeline.enqueue_document_distillation(run_dir.name)
            state = pipeline.load_state(run_dir)

        self.assertEqual(result["job_id"], f"document-distillation:{run_dir.name}:1")
        self.assertIsNone(state.get("queue_identity"))
        args, kwargs = pool.enqueue_job.await_args
        self.assertEqual(args, ("run_document_distillation_job", run_dir.name, 1, result["job_id"]))
        self.assertEqual(kwargs["_queue_name"], "arq:document_distillation")
        self.assertNotIn("runtime_id", kwargs)
        self.assertNotIn("payload_version", kwargs)

    async def test_a_foreign_namespaced_run_is_refused_rather_than_re_enqueued(self):
        ours = queue_identity.resolve_queue_identity("local-aaaa")
        theirs = queue_identity.resolve_queue_identity("local-bbbb")
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-foreign"
            run_dir.mkdir()
            pipeline.write_state(
                run_dir,
                job_id=theirs.job_id("run-foreign", 1),
                attempt_no=1,
                queue_identity=theirs.state_block(),
                stage="queued",
                status="queued",
            )
            pool = AsyncMock()
            with patch.object(pipeline, "resolve_run_dir", return_value=run_dir), patch.object(
                pipeline, "current_queue_identity", return_value=ours
            ), patch("arq.connections.create_pool", AsyncMock(return_value=pool)):
                with self.assertRaises(pipeline.DocumentDistillationError) as caught:
                    await pipeline.enqueue_document_distillation(run_dir.name)
            pool.enqueue_job.assert_not_awaited()
        self.assertEqual(caught.exception.code, "queue_identity_mismatch")

    async def test_a_half_written_identity_is_refused(self):
        ours = queue_identity.resolve_queue_identity("local-aaaa")
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run-broken"
            run_dir.mkdir()
            # Namespaced job id with no identity block: the halves disagree.
            pipeline.write_state(
                run_dir,
                job_id=ours.job_id("run-broken", 1),
                attempt_no=1,
                stage="queued",
                status="queued",
            )
            with patch.object(pipeline, "resolve_run_dir", return_value=run_dir), patch.object(
                pipeline, "current_queue_identity", return_value=ours
            ):
                with self.assertRaises(pipeline.DocumentDistillationError) as caught:
                    await pipeline.enqueue_document_distillation(run_dir.name)
        self.assertEqual(caught.exception.code, "queue_identity_invalid")


@unittest.skipUnless(redis_server_available(), "redis-server binary not available in this environment")
class LegacyGlobalKeyLivenessTests(unittest.IsolatedAsyncioTestCase):
    """Legacy liveness must be read from the legacy queue *plus* the global keys.

    ``Job.status()`` cannot be used once the producer is namespaced: ARQ's
    result/in-progress keys are keyed by job id alone, so asking with the new
    queue name would read another namespace's keys and call a foreign job "ours".
    Every combination the frozen table does not list has to fail closed.
    """

    LEGACY_JOB_ID = "document-distillation:distill-legacy:4"

    async def asyncSetUp(self) -> None:
        self.redis_box = IsolatedRedis()
        self.redis_box.start()
        # Registered immediately: a failure anywhere below skips asyncTearDown,
        # and a leaked throwaway redis-server outlives the whole test run.
        self.addCleanup(self.redis_box.stop)
        from arq.connections import create_pool

        self.redis = await create_pool(self.redis_box.redis_settings())

    async def asyncTearDown(self) -> None:
        with contextlib.suppress(Exception):
            await self.redis.close()

    async def _probe(self):
        return await pipeline.probe_legacy_job_liveness(self.redis, self.LEGACY_JOB_ID)

    async def test_nothing_anywhere_is_not_found(self):
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_NOT_FOUND)

    async def test_still_in_the_legacy_queue_blocks_migration(self):
        await self.redis.zadd(pipeline.LEGACY_QUEUE_NAME, {self.LEGACY_JOB_ID: 1})
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_NOT_DRAINED)

    async def test_in_progress_with_a_positive_ttl_may_still_be_running(self):
        await self.redis.set(f"arq:in-progress:{self.LEGACY_JOB_ID}", b"1", px=60_000)
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_MAY_BE_ACTIVE)

    async def test_in_progress_without_an_expiry_is_unproven_not_dead(self):
        # A marker that never expires cannot be waited out, so it can neither be
        # declared active nor declared finished.
        await self.redis.set(f"arq:in-progress:{self.LEGACY_JOB_ID}", b"1")
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_UNPROVEN)

    async def test_result_and_in_progress_together_are_unproven(self):
        await self.redis.set(f"arq:in-progress:{self.LEGACY_JOB_ID}", b"1", px=60_000)
        await self.redis.set(f"arq:result:{self.LEGACY_JOB_ID}", self._serialized_result())
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_UNPROVEN)

    async def test_matching_legacy_result_is_readable(self):
        await self.redis.set(f"arq:result:{self.LEGACY_JOB_ID}", self._serialized_result())
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_RESULT_AVAILABLE)

    async def test_result_from_another_queue_is_unproven(self):
        await self.redis.set(
            f"arq:result:{self.LEGACY_JOB_ID}",
            self._serialized_result(queue_name="arq:document_distillation:local-aaaa"),
        )
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_UNPROVEN)

    async def test_result_naming_another_job_is_unproven(self):
        await self.redis.set(
            f"arq:result:{self.LEGACY_JOB_ID}",
            self._serialized_result(job_id="document-distillation:someone-else:1"),
        )
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_UNPROVEN)

    async def test_undecodable_result_is_unproven(self):
        await self.redis.set(f"arq:result:{self.LEGACY_JOB_ID}", b"not a pickle")
        self.assertEqual(await self._probe(), pipeline.LEGACY_LIVENESS_UNPROVEN)

    async def test_an_unreadable_redis_is_unproven_not_absent(self):
        broken = MagicMock()

        async def boom(*_args, **_kwargs):
            raise OSError("connection reset")

        broken.zscore = boom
        self.assertEqual(
            await pipeline.probe_legacy_job_liveness(broken, self.LEGACY_JOB_ID),
            pipeline.LEGACY_LIVENESS_UNPROVEN,
        )

    def _serialized_result(self, *, job_id: str | None = None, queue_name: str | None = None) -> bytes:
        from arq.jobs import serialize_result

        return serialize_result(
            function="run_document_distillation_job",
            args=(),
            kwargs={},
            job_try=1,
            enqueue_time_ms=0,
            success=True,
            result={"run_id": "distill-legacy", "status": "stale_job_ignored"},
            start_ms=0,
            finished_ms=1,
            ref="ref",
            queue_name=queue_name or pipeline.LEGACY_QUEUE_NAME,
            job_id=job_id or self.LEGACY_JOB_ID,
        )


@unittest.skipUnless(redis_server_available(), "redis-server binary not available in this environment")
class LegacyRunConvergenceTests(unittest.IsolatedAsyncioTestCase):
    """A namespaced producer converging one historical unscoped run at a time."""

    async def asyncSetUp(self) -> None:
        self.redis_box = IsolatedRedis()
        self.redis_box.start()
        self.addCleanup(self.redis_box.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = Path(self.tmp.name) / "distill-legacy"
        self.run_dir.mkdir()
        self.identity = queue_identity.resolve_queue_identity("local-aaaa")
        self.legacy_job_id = f"document-distillation:{self.run_dir.name}:4"
        pipeline.write_state(
            self.run_dir,
            run_id=self.run_dir.name,
            job_id=self.legacy_job_id,
            attempt_no=4,
            stage="queued",
            status="queued",
        )

    async def _retry(self):
        from arq.connections import create_pool

        redis = await create_pool(self.redis_box.redis_settings())
        try:
            with patch.object(pipeline, "resolve_run_dir", return_value=self.run_dir), patch.object(
                pipeline, "current_queue_identity", return_value=self.identity
            ), patch("arq.connections.create_pool", AsyncMock(return_value=redis)):
                return await pipeline.enqueue_document_distillation(self.run_dir.name, retry=True)
        finally:
            with contextlib.suppress(Exception):
                await redis.close()

    async def test_a_drained_legacy_job_converges_to_a_namespaced_attempt(self):
        result = await self._retry()
        state = pipeline.load_state(self.run_dir)
        self.assertEqual(result["job_id"], self.identity.job_id(self.run_dir.name, 5))
        self.assertEqual(state["queue_identity"], self.identity.state_block())
        # History is preserved, not rewritten: only a new attempt is added.
        self.assertEqual(state["attempt_no"], 5)

    async def test_an_undrained_legacy_job_blocks_migration(self):
        from arq.connections import create_pool

        redis = await create_pool(self.redis_box.redis_settings())
        try:
            await redis.zadd(pipeline.LEGACY_QUEUE_NAME, {self.legacy_job_id: 1})
        finally:
            await redis.close()
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._retry()
        self.assertEqual(caught.exception.code, pipeline.LEGACY_LIVENESS_NOT_DRAINED)
        # Nothing may be created while a legacy worker could still pick it up.
        self.assertEqual(pipeline.load_state(self.run_dir)["job_id"], self.legacy_job_id)

    async def test_a_possibly_running_legacy_job_blocks_migration(self):
        from arq.connections import create_pool

        redis = await create_pool(self.redis_box.redis_settings())
        try:
            await redis.set(f"arq:in-progress:{self.legacy_job_id}", b"1", px=60_000)
        finally:
            await redis.close()
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._retry()
        self.assertEqual(caught.exception.code, pipeline.LEGACY_LIVENESS_MAY_BE_ACTIVE)

    async def test_an_unproven_legacy_identity_fails_closed(self):
        from arq.connections import create_pool

        redis = await create_pool(self.redis_box.redis_settings())
        try:
            await redis.set(f"arq:result:{self.legacy_job_id}", b"not a pickle")
        finally:
            await redis.close()
        with self.assertRaises(pipeline.DocumentDistillationError) as caught:
            await self._retry()
        self.assertEqual(caught.exception.code, pipeline.LEGACY_LIVENESS_UNPROVEN)

    async def test_a_legacy_stale_job_ignored_result_is_not_treated_as_success(self):
        from arq.connections import create_pool
        from arq.jobs import serialize_result

        redis = await create_pool(self.redis_box.redis_settings())
        try:
            await redis.set(
                f"arq:result:{self.legacy_job_id}",
                serialize_result(
                    function="run_document_distillation_job",
                    args=(),
                    kwargs={},
                    job_try=1,
                    enqueue_time_ms=0,
                    success=True,
                    # This is the field case: an old worker "succeeded" by
                    # refusing to run. It must not close the run as done.
                    result={"run_id": self.run_dir.name, "status": "stale_job_ignored"},
                    start_ms=0,
                    finished_ms=1,
                    ref="ref",
                    queue_name=pipeline.LEGACY_QUEUE_NAME,
                    job_id=self.legacy_job_id,
                ),
            )
        finally:
            await redis.close()
        result = await self._retry()
        self.assertEqual(result["job_id"], self.identity.job_id(self.run_dir.name, 5))
        self.assertFalse(result["already_active"])


if __name__ == "__main__":
    unittest.main()
