"""The canonical entry point stages good pages and only rejects an empty result."""
from __future__ import annotations

import json
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services import canonical_ingest_service as ingest
from app.services.document_ocr_quality import PARTIAL_CODE, REJECT_CODE, UNRELIABLE


class OcrQualityIngestTests(unittest.TestCase):
    def run_candidate(self, operation, *, serving=False, mild=False, reused=False, all_bad=False,
                      same_run=False, mode="active", configured=True, schema="document_ir/v3",
                      repair_kind=None, base_ocr_quality=None):
        request = dict(request_id="req", source_document_id="doc", operation_kind=operation,
                       lease_owner_token="owner", lease_epoch=1)
        conn = MagicMock()
        document = dict(doc_id="doc", active_parse_run_id=("candidate" if same_run else "good") if serving else None,
                        active_retrieval_projection_id="active-projection" if serving else None, is_searchable=serving,
                        ingest_warning_codes_json='["table_structure_unverified"]' if serving else "[]")
        blocks = [
            dict(block_id="a", page_no=1, text="这里仍然可读，个别短语重复个别短语重复。" if mild
                 else "连续出现错误识别的内容" * 20),
            dict(block_id="b", page_no=2, text="清楚可读的原文"),
        ]
        ir = dict(schema_version=schema, parse_strategy="mineru_table_first", blocks=blocks[:1] if all_bad else blocks)
        bundle = {"document_ir": ir}
        if repair_kind:
            bundle["manifest"] = {"structure_repair_id": "repair", "base_parse_run_id": "good"}
        policy = dict(snapshot={}, warning_codes=[], effective_strategy="mineru_table_first",
                      policy={"configured": configured})

        def stage(conn, *, document_ir, ocr_pages, **kwargs):
            from app.services.document_ocr_quality import filter_ir_for_ocr_quality
            safe = filter_ir_for_ocr_quality(document_ir, ocr_pages)
            return {}, {"chunks": safe["blocks"]}, {}

        def stop_after_projection(conn, **kwargs):
            failure = settle(conn, **kwargs)
            if failure:
                return failure
            raise ingest.requests.LeaseLost("test_stop_after_projection")

        settle = ingest._settle_ocr_projection
        def fetch(conn, sql, args):
            if "base.ocr_quality_json" in sql:
                self.assertEqual(args, ("candidate", "doc"))
                if repair_kind == "text_supplement":
                    return {"ocr_quality_json": base_ocr_quality}
                return None
            if "FROM document_retrieval_projections" in sql:
                return dict(status="active", write_token="active-write", chunk_count=1)
            if "SET status = 'superseded'" in sql:
                return dict(status="superseded", write_token="active-write",
                            projection_id="active-projection", parse_run_id="candidate")
            return document

        with (
            patch.object(ingest.requests, "claim_request", return_value=request),
            patch.object(ingest.requests, "LeaseHeartbeat"),
            patch.object(ingest.requests, "assert_lease", return_value=request),
            patch.object(ingest.requests, "finish_request_fenced") as finish,
            patch.object(ingest.requests, "record_stage") as record_stage,
            patch.object(ingest.contract, "unified_ingest_mode", return_value=mode),
            patch.object(ingest, "_load_document", return_value=document),
            patch.object(ingest, "_source_path", return_value=Path("candidate.pdf")),
            patch.object(ingest, "resolve_parse_policy", return_value=policy),
            patch.object(ingest, "_resolve_parse_run", return_value=("candidate", bundle, reused, "fact")),
            patch.object(ingest, "fetch_one", side_effect=fetch) as fetched,
            patch.object(ingest, "execute") as execute,
            patch.object(ingest, "_resolve_v3_derived_layers", side_effect=stage) as project,
            patch.object(ingest, "validate_document_retrieval_projection_v3"),
            patch.object(ingest, "_settle_ocr_projection", side_effect=stop_after_projection) as applied,
            patch("app.retrieval.pg_fts.summarize_retrieval_chunk_scope_by_run", return_value=[
                dict(doc_id="doc", lifecycle_status="active", is_searchable=True, row_count=1, retrieval_tier="canonical")]),
            patch("app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run", return_value=1) as searchable,
            patch("app.services.system_settings_service.resolve_library_pdf_default_strategy", return_value="mineru_table_first"),
        ):
            result = ingest.run_canonical_ingest(conn, request_id="req")
        self.candidate_stages = record_stage.call_args_list
        self.retired_projection = fetched.call_args_list
        self.searchable = searchable
        return result, execute, finish, project, applied

    def test_empty_projection_preserves_receipt_and_never_activates(self):
        result, execute, finish, project, _ = self.run_candidate("ensure", all_bad=True)
        self.assertEqual(project.call_args.kwargs["ocr_pages"], [1])
        self.assertEqual(result["code"], REJECT_CODE)
        sql, args = next(call.args[1:] for call in execute.call_args_list if "SET ocr_quality_json" in call.args[1])
        receipt = json.loads(args[0])
        self.assertEqual((receipt["outcome"], {h["page"] for h in receipt["hits"]}, args[1]),
                         (UNRELIABLE, {1}, "candidate"))
        sql, args = next(call.args[1:] for call in execute.call_args_list if "availability_state=%s" in call.args[1])
        self.assertEqual(args[:3], ("failed", "failed", False))
        self.assertEqual(finish.call_args.kwargs["failure_code"], REJECT_CODE)
        self.assertEqual(finish.call_args.kwargs["failure_detail"], "candidate")

    def test_reparse_and_structure_repair_preserve_serving_version(self):
        for operation in ("reparse", "structure_repair", "projection_repair"):
            with self.subTest(operation=operation):
                result, execute, _, project, _ = self.run_candidate(
                    operation, serving=True, reused=operation == "projection_repair", all_bad=True,
                )
                self.assertEqual(result["code"], REJECT_CODE)
                self.assertEqual(project.call_args.kwargs["ocr_pages"], [1])
                sql, args = next(call.args[1:] for call in execute.call_args_list if "availability_state=%s" in call.args[1])
                self.assertNotIn("active_parse_run_id", sql)
                self.assertNotIn("active_retrieval_projection_id", sql)
                self.assertEqual(args[:3], ("success", "ready_with_warnings", True))
                self.assertEqual(set(json.loads(args[3])), {REJECT_CODE, "table_structure_unverified"})

    def test_all_bad_repair_of_active_run_only_withdraws_service_when_cutover_is_allowed(self):
        from app.services.document_ocr_quality import REPLACE_SOURCE_MESSAGE

        scenarios = (("shadow", True, False), ("active", False, False), ("active", True, True))
        for schema, (mode, configured, withdraws) in product(("document_ir/v2", "document_ir/v3"), scenarios):
            with self.subTest(schema=schema, mode=mode, configured=configured):
                result, executed, finish, _, _ = self.run_candidate(
                    "projection_repair", serving=True, same_run=True, reused=True, all_bad=True,
                    mode=mode, configured=configured, schema=schema,
                )
                self.assertEqual(REJECT_CODE, result["code"])
                self.assertEqual(REJECT_CODE, finish.call_args.kwargs["failure_code"])
                sql = [call.args[1] for call in executed.call_args_list]
                for effect in ("active_parse_run_id=NULL", "active_retrieval_projection_id=NULL",
                               "SET ocr_quality_json"):
                    self.assertEqual(withdraws, any(effect in statement for statement in sql), effect)
                self.assertEqual(withdraws, any("SET status = 'superseded'" in c.args[1] for c in self.retired_projection))
                self.assertEqual(withdraws, self.searchable.called)
                if withdraws:
                    self.assertFalse(self.searchable.call_args.kwargs["searchable"])
                    self.assertEqual("active-projection", self.searchable.call_args.kwargs["projection_id"])
                self.assertEqual(withdraws, any(REPLACE_SOURCE_MESSAGE in call.args[2] for call in executed.call_args_list))
                if not withdraws:
                    expected_reason = "shadow_mode_no_activation" if mode == "shadow" else "ocr_policy_not_configured"
                    self.assertEqual(expected_reason, result["blocked_reason"])
                    outputs = next(c.kwargs["outputs"] for c in self.candidate_stages
                                   if c.kwargs["stage"] == ingest.contract.STAGE_LOCAL_PROJECTED)
                    self.assertEqual((outputs["outcome"], outputs["ocr_quality"]["outcome"]),
                                     ("candidate_rejected", UNRELIABLE))
                    self.assertEqual(expected_reason, outputs["blocked_reason"])

    def test_minor_noise_activates_without_ocr_warning(self):
        _, execute, finish, _, applied = self.run_candidate("ensure", mild=True)
        finish.assert_not_called()
        self.assertEqual(applied.call_args.kwargs["warning_codes"], [])
        args = next(call.args[2] for call in execute.call_args_list if "SET ocr_quality_json" in call.args[1])
        self.assertEqual(json.loads(args[0]), {"outcome": "ok", "hits": []})

    def test_partial_quality_stages_remaining_content_for_every_operation(self):
        for operation in ("ensure", "reparse", "structure_repair", "projection_repair"):
            with self.subTest(operation=operation):
                _, execute, finish, project, applied = self.run_candidate(operation)
                finish.assert_not_called()
                self.assertEqual(project.call_args.kwargs["ocr_pages"], [1])
                self.assertEqual(applied.call_args.kwargs["chunk_count"], 1)
                self.assertEqual(applied.call_args.kwargs["warning_codes"], [PARTIAL_CODE])
                args = next(call.args[2] for call in execute.call_args_list if "SET ocr_quality_json" in call.args[1])
                self.assertEqual(json.loads(args[0])["outcome"], "partial")

    def test_text_supplement_keeps_all_previously_admitted_pages_on_apply_and_reuse(self):
        for operation in ("structure_repair", "ensure", "projection_repair"):
            with self.subTest(operation=operation):
                reused = operation != "structure_repair"
                _, execute, finish, project, applied = self.run_candidate(
                    operation, serving=True, same_run=reused, reused=reused, repair_kind="text_supplement",
                )
                finish.assert_not_called()
                self.assertEqual(project.call_args.kwargs["ocr_pages"], [])
                self.assertEqual(applied.call_args.kwargs["chunk_count"], 2)
                self.assertEqual(applied.call_args.kwargs["warning_codes"], [])
                cleared = {"outcome": "ok", "hits": []}
                self.assertEqual(applied.call_args.kwargs["quality"], cleared)
                if reused:
                    self.assertTrue(applied.call_args.kwargs["defer_receipt"])
                else:
                    args = next(call.args[2] for call in execute.call_args_list if "SET ocr_quality_json" in call.args[1])
                    self.assertEqual(json.loads(args[0]), cleared)

    def test_text_supplement_keeps_existing_exclusion_without_adding_a_page(self):
        receipt = {"outcome": "partial", "hits": [{"page": 2, "source_id": "block:b", "reason": "repeat_loop"}]}
        _, execute, finish, project, applied = self.run_candidate(
            "structure_repair", serving=True, repair_kind="text_supplement", base_ocr_quality=receipt,
        )
        finish.assert_not_called()
        self.assertEqual(project.call_args.kwargs["ocr_pages"], [2])
        self.assertEqual(applied.call_args.kwargs["quality"], receipt)
        self.assertEqual(applied.call_args.kwargs["warning_codes"], [PARTIAL_CODE])
        args = next(call.args[2] for call in execute.call_args_list if "SET ocr_quality_json" in call.args[1])
        self.assertEqual(json.loads(args[0]), receipt)

    def test_page_repair_still_checks_candidate_ocr(self):
        _, _, _, project, _ = self.run_candidate("structure_repair", serving=True, repair_kind="page_text")
        self.assertEqual(project.call_args.kwargs["ocr_pages"], [1])

    def test_rollback_rejects_the_exact_target_before_any_pointer_update(self):
        document = dict(active_parse_run_id="good", active_retrieval_projection_id="projection-good")
        target = dict(parse_status="success", ocr_quality_json={"outcome": UNRELIABLE})
        with patch.object(ingest, "fetch_one", side_effect=[document, target]), patch.object(ingest, "execute") as execute:
            with self.assertRaises(ingest.CanonicalIngestError) as raised:
                ingest.rollback_active_projection_pair(
                    MagicMock(), doc_id="doc", target_parse_run_id="bad", target_projection_id="projection-bad",
                    expected_current_active_parse_run_id="good",
                    expected_current_active_projection_id="projection-good",
                )
        self.assertEqual(raised.exception.code, REJECT_CODE)
        execute.assert_not_called()
