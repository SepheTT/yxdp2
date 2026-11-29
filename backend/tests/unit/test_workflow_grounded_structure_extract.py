from __future__ import annotations

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from app.parsing.native_document_packet import sha256_uri
from app.services.general_workflow_v2_executors import (
    ExecutionContext,
    NodeFailure,
    RuntimeValue,
    ValueResolver,
    _extract_one_document,
    _grounded_source_units_for_file,
    exec_grounded_structure_extract,
)
from app.services.grounded_extraction.schemas import (
    CoverageSummary,
    ExtractionCandidate,
    ExtractorDescriptor,
    GroundedFactSet,
    SourceLocator,
    SourceUnit,
)
from app.services.grounded_extraction.verifier import verify_candidate
from app.services.grounded_extraction import GroundedExtractionError


class WorkflowGroundedStructureExtractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.file_sha = "sha256:" + "a" * 64
        self.ctx = ExecutionContext(
            parent_skill_id="skill-1",
            parent_run_id="run-1",
            user_id="user-1",
            is_admin=False,
            run_purpose="production",
            safe_mode=False,
            lifecycle_enforcement="strict",
            registry=SimpleNamespace(),
            manifest={},
            runtime_file_ids=["file-1"],
            runtime_files=[{"file_id": "file-1"}],
            workflow_inputs={},
            input_text="",
            runtime_options={},
        )

    def _unit(self) -> SourceUnit:
        text = "患者服用阿司匹林100mg。"
        text_hash = sha256_uri(text)
        return SourceUnit(
            unit_id="block-1",
            text=text,
            text_hash=text_hash,
            locator=SourceLocator(
                locator_space="document_ir_block",
                source_id="doc-1",
                source_version="sha256:" + "b" * 64,
                unit_id="block-1",
                source_text_hash=text_hash,
                page_no=1,
                page_semantics="physical_page",
                structural_path="/blocks/0",
                parse_run_id="parse-1",
                document_ir_hash="sha256:" + "b" * 64,
            ),
        )

    def test_document_extract_degraded_returns_safe_text_without_inline_fallback(self) -> None:
        with patch(
            "app.services.general_workflow_v2_executors.fetch_one",
            return_value={"doc_id": "doc-1", "total_pages": 3, "parse_status": "success"},
        ), patch(
            "app.services.document_table_page_safety_service.read_degraded_safe_text",
            return_value={
                "state": "degraded",
                "content": "SAFE_ALPHA\nSAFE_GAMMA",
                "warnings": [{"code": "table_pages_excluded", "excluded_page_numbers": [2]}],
                "excluded_page_numbers": [2],
            },
        ):
            text, metadata = _extract_one_document(self.ctx, object(), "file-1")

        self.assertEqual(text, "SAFE_ALPHA\nSAFE_GAMMA")
        self.assertEqual(metadata["excluded_page_numbers"], [2])

    def test_zero_safe_units_skip_extraction_model_and_continue(self) -> None:
        @contextmanager
        def conn_factory():
            yield object()

        self.ctx.conn_factory = conn_factory
        resolver = ValueResolver({"start": {"file": RuntimeValue(value="file-1")}})
        node = {
            "id": "extract",
            "config": {
                "file_ref": {"scope": "node", "node_id": "start", "output_key": "file"},
                "schema_ref": "schema-1",
                "scope": "medication",
                "exact_only": True,
            },
        }
        source_scope = {
            "file_id": "file-1",
            "warnings": [{"code": "table_pages_excluded", "excluded_page_numbers": [2]}],
        }
        with patch(
            "app.services.general_workflow_v2_executors._grounded_source_units_for_file",
            return_value=([], source_scope),
        ), patch(
            "app.services.grounded_extraction.extract_grounded_fact_set"
        ) as model_call:
            result = exec_grounded_structure_extract(self.ctx, node, resolver)

        self.assertEqual(result.outputs["records"].value, [])
        self.assertFalse(result.outputs["coverage"].value["complete"])
        model_call.assert_not_called()

    def test_active_document_ir_exec_path_persists_runtime_evidence(self) -> None:
        calls = 0

        def fake_fetch(_conn, sql, _params):
            nonlocal calls
            calls += 1
            if "FROM files" in sql:
                return {
                    "file_id": "file-1",
                    "stored_path": "/tmp/source.pdf",
                    "file_sha256": self.file_sha,
                }
            self.fail("active version must not be looked up a second time")

        document_ir = {
            "source_id": "doc-1",
            "parse_run_id": "parse-1",
            "ir_hash": "sha256:" + "b" * 64,
            "parser_backend": "legacy-pdf/v1",
            "page_semantics": "physical_page",
            "blocks": [
                {
                    "block_id": "block-1",
                    "text": self._unit().text,
                    "text_hash": self._unit().text_hash,
                    "page_no": 1,
                }
            ],
        }
        with patch(
            "app.services.general_workflow_v2_executors.fetch_one",
            side_effect=fake_fetch,
        ), patch(
            "app.services.document_table_page_safety_service.resolve_canonical_source_safety",
            return_value={
                "state": "full",
                "doc_id": "doc-1",
                "parse_run_id": "parse-1",
                "projection_id": "projection-1",
                "warnings": [],
                "excluded_page_numbers": [],
            },
        ), patch(
            "app.services.document_ir_repository_service.load_document_ir",
            return_value={"document_ir": document_ir},
        ), patch(
            "app.services.grounded_extraction.runtime_sources.persist_runtime_source_units",
            side_effect=lambda **kwargs: kwargs["units"],
        ) as persist:
            units, scope = _grounded_source_units_for_file(self.ctx, object(), "file-1")

        self.assertEqual(calls, 1)
        self.assertEqual(scope["source_kind"], "document_ir")
        self.assertEqual(scope["projection_id"], "projection-1")
        self.assertEqual(units[0].locator.structural_path, "/blocks/0")
        self.assertEqual(units[0].locator.file_sha256, self.file_sha)
        persist.assert_called_once()

    def test_cutover_uses_first_snapshot_then_new_requests_exclude_new_page(self):
        from app.services.document_ocr_quality import EXCLUDED_PAGES
        from app.services import general_workflow_v2_executors as executors

        def ir(run, text):
            return {"source_id": "doc-1", "parse_run_id": run, "ir_hash": "sha256:" + "b" * 64,
                    "blocks": [{"block_id": f"block-{page}", "page_no": page, "text": value, "text_hash": sha256_uri(value)}
                               for page, value in enumerate(["合成的清晰正文。", text], 1)]}
        old = {"state": "full", "doc_id": "doc-1", "parse_run_id": "old", "projection_id": "p-old",
               "warnings": [], "excluded_page_numbers": []}
        new = {**old, "state": "degraded", "parse_run_id": "new", "projection_id": "p-new",
               EXCLUDED_PAGES: [2], "excluded_page_numbers": [2]}
        active = old

        def snapshot(*args):
            nonlocal active
            frozen = active
            active = new
            return frozen

        def fetch(conn, sql, params):
            if "FROM files" in sql:
                return {"file_id": "file-1", "file_sha256": self.file_sha}
            return {"doc_id": "doc-1", "active_parse_run_id": active["parse_run_id"]}

        artifacts = {"old": ir("old", "旧版第 2 页清晰正文。"), "new": ir("new", "新版第 2 页严重失真。")}
        with (patch.object(executors, "fetch_one", side_effect=fetch),
              patch.object(executors, "fetch_all", return_value=[]),
              patch("app.services.document_table_page_safety_service.resolve_canonical_source_safety", side_effect=snapshot),
              patch("app.services.document_ir_repository_service.load_document_ir",
                    side_effect=lambda conn, run: {"document_ir": artifacts[run]}),
              patch("app.services.grounded_extraction.runtime_sources.persist_runtime_source_units",
                    side_effect=lambda **kwargs: kwargs["units"])):
            for expected, length in ((old, 2), (new, 1)):
                units, scope = _grounded_source_units_for_file(self.ctx, object(), "file-1")
                self.assertEqual(length, len(units))
                self.assertEqual({expected["parse_run_id"]}, {unit.locator.parse_run_id for unit in units})
                self.assertEqual(expected["projection_id"], scope["projection_id"])
                self.assertEqual(expected["excluded_page_numbers"], scope["excluded_page_numbers"])
                self.assertFalse(any("严重失真" in unit.text for unit in units))

    def test_exact_only_ports_redact_unverified_candidate_text(self) -> None:
        unit = self._unit()
        verified = verify_candidate(
            ExtractionCandidate(
                fact_type="medication",
                extraction_text="阿司匹林100mg",
                alignment_status="exact",
            ),
            source_unit=unit,
        )
        unverified = verify_candidate(
            ExtractionCandidate(
                fact_type="medication",
                extraction_text="模型自由生成的剂量",
                alignment_status="unaligned",
            ),
            source_unit=unit,
        )
        fact_set = GroundedFactSet(
            source_scope={"run_id": "run-1", "file_id": "file-1"},
            extractor=ExtractorDescriptor(
                engine="langextract",
                engine_version="1.6.0",
                prompt_hash=sha256_uri("prompt"),
                schema_hash=sha256_uri("schema"),
            ),
            coverage=CoverageSummary(
                eligible_units=1,
                processed_units=1,
                failed_units=0,
                eligible_chars=len(unit.text),
                processed_chars=len(unit.text),
                complete=True,
            ),
            facts=[verified, unverified],
        )

        @contextmanager
        def conn_factory():
            yield object()

        self.ctx.conn_factory = conn_factory
        resolver = ValueResolver(
            {"start": {"file": RuntimeValue(value="file-1")}}
        )
        node = {
            "id": "extract",
            "config": {
                "file_ref": {"scope": "node", "node_id": "start", "output_key": "file"},
                "schema_ref": "schema-1",
                "scope": "medication",
                "exact_only": True,
            },
        }
        with patch(
            "app.services.general_workflow_v2_executors._grounded_source_units_for_file",
            return_value=([unit], {"file_id": "file-1"}),
        ), patch(
            "app.services.grounded_extraction.extract_grounded_fact_set",
            return_value=fact_set,
        ):
            result = exec_grounded_structure_extract(self.ctx, node, resolver)

        records = result.outputs["records"].value
        obj = result.outputs["object"].value
        unresolved = result.outputs["unresolved"].value
        self.assertEqual(len(records), 1)
        self.assertEqual(len(obj["facts"]), 1)
        self.assertNotIn("模型自由生成的剂量", str(result.outputs))
        self.assertEqual(unresolved[0]["reason_code"], "exact_verification_required")

    def test_unsupported_current_scope_is_a_stable_invalid_node_error(self) -> None:
        @contextmanager
        def conn_factory():
            yield object()

        self.ctx.conn_factory = conn_factory
        resolver = ValueResolver(
            {"start": {"file": RuntimeValue(value="file-1")}}
        )
        node = {
            "id": "extract",
            "config": {
                "file_ref": {"scope": "node", "node_id": "start", "output_key": "file"},
                "schema_ref": "schema-1",
                "scope": "guideline",
                "exact_only": True,
            },
        }
        with patch(
            "app.services.general_workflow_v2_executors._grounded_source_units_for_file",
            return_value=([self._unit()], {"file_id": "file-1"}),
        ), patch(
            "app.services.grounded_extraction.extract_grounded_fact_set",
            side_effect=GroundedExtractionError("grounded_extraction_engine_scope_unsupported"),
        ):
            with self.assertRaises(NodeFailure) as error:
                exec_grounded_structure_extract(self.ctx, node, resolver)
        self.assertEqual(error.exception.code, "workflow_grounded_extraction_invalid")


if __name__ == "__main__":
    unittest.main()
