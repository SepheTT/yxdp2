from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.parsing.native_document_packet import sha256_uri
from app.services.document_grounded_chat_service import _load_grounded_fact_answer_source
from app.services.grounded_extraction.chat_projection import (
    grounded_fact_sets_from_run_result,
    project_grounded_fact_sets_to_chat_answer,
)
from app.services.grounded_extraction.runtime_sources import (
    load_runtime_source,
    persist_runtime_source_units,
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
from app.services.grounded_extraction.sources import build_document_ir_source_units


class RuntimeGroundedSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.storage_root = Path(self.temporary.name)
        self.settings_patch = patch(
            "app.services.grounded_extraction.runtime_sources.get_settings",
            return_value=SimpleNamespace(storage_root=self.storage_root),
        )
        self.settings_patch.start()
        self.run_id = "run-1"
        self.file_id = "file-1"
        self.file_sha = "sha256:" + "a" * 64
        self.text = "患者服用阿司匹林100mg，每日一次。"
        text_hash = sha256_uri(self.text)
        self.unit = SourceUnit(
            unit_id="runtime_unit_1",
            text=self.text,
            text_hash=text_hash,
            locator=SourceLocator(
                locator_space="runtime_file_unit",
                source_id=self.run_id,
                source_version=self.file_sha,
                unit_id="runtime_unit_1",
                source_text_hash=text_hash,
                page_no=1,
                page_semantics="runtime_unit",
                structural_path="/pages/0",
                file_id=self.file_id,
                file_sha256=self.file_sha,
                run_id=self.run_id,
            ),
        )

    def tearDown(self) -> None:
        self.settings_patch.stop()
        self.temporary.cleanup()

    def _answer(self) -> dict:
        persist_runtime_source_units(
            run_id=self.run_id,
            file_id=self.file_id,
            file_sha256=self.file_sha,
            parser_version="legacy/v1",
            units=[self.unit],
        )
        candidate = ExtractionCandidate(
            fact_type="medication",
            extraction_text="阿司匹林100mg",
            alignment_status="exact",
        )
        fact = verify_candidate(candidate, source_unit=self.unit)
        fact_set = GroundedFactSet(
            source_scope={"run_id": self.run_id, "file_id": self.file_id},
            extractor=ExtractorDescriptor(
                engine="current",
                engine_version="test/v1",
                prompt_hash=sha256_uri("prompt"),
                schema_hash=sha256_uri("schema"),
            ),
            coverage=CoverageSummary(
                eligible_units=1,
                processed_units=1,
                failed_units=0,
                eligible_chars=len(self.text),
                processed_chars=len(self.text),
                complete=True,
            ),
            facts=[fact],
        )
        answer = project_grounded_fact_sets_to_chat_answer([fact_set.model_dump(mode="json")])
        assert answer is not None
        return answer

    def test_persisted_packet_is_immutable_and_hash_checked(self) -> None:
        answer = self._answer()
        source_key = answer["knowledge_citations"][0]["source_refs"][0]["source_key"]
        packet = load_runtime_source(run_id=self.run_id, source_key=source_key)
        self.assertEqual(packet.text, self.text)
        path = self.storage_root / "artifacts" / self.run_id / "_internal" / "runtime-sources" / f"{source_key}.json"
        payload = json.loads(path.read_text())
        payload["text"] = "篡改"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "document_source_hash_mismatch"):
            load_runtime_source(run_id=self.run_id, source_key=source_key)

    def test_chat_reader_requires_exact_session_run_file_and_hash_binding(self) -> None:
        answer = self._answer()
        source_key = answer["knowledge_citations"][0]["source_refs"][0]["source_key"]

        def fake_fetch(_conn, sql, params):
            if "FROM general_runs" in sql and "input_files_json" in sql:
                return {
                    "input_files_json": json.dumps([self.file_id]),
                    "options_json": json.dumps({"chat_session_id": "session-1"}),
                    "parent_run_id": None,
                }
            if "FROM files" in sql:
                return {
                    "file_id": self.file_id,
                    "file_sha256": self.file_sha.split(":", 1)[1],
                    "lifecycle_status": "active",
                }
            return None

        with (
            patch("app.services.document_grounded_chat_service.fetch_one", side_effect=fake_fetch),
            patch("app.services.run_artifact_service.ensure_run_read_access"),
            patch("app.services.object_access_policy.check_object_read_access", return_value=None),
        ):
            detail = _load_grounded_fact_answer_source(
                object(),
                answer=answer,
                source_key=source_key,
                session_id="session-1",
                user_id="user-1",
                role="reviewer",
            )
            self.assertEqual(detail["source_text"], self.text)
            with self.assertRaisesRegex(ValueError, "document_source_identity_mismatch"):
                _load_grounded_fact_answer_source(
                    object(),
                    answer=answer,
                    source_key=source_key,
                    session_id="session-2",
                    user_id="user-1",
                    role="reviewer",
                )

    def test_legacy_document_ir_gets_stable_runtime_paths_and_persists(self) -> None:
        document_ir = {
            "source_id": "doc-1",
            "parse_run_id": "parse-1",
            "ir_hash": "sha256:" + "b" * 64,
            "page_semantics": "physical_page",
            "blocks": [
                {
                    "block_id": "block-1",
                    "text": self.text,
                    "text_hash": sha256_uri(self.text),
                    "page_no": 1,
                }
            ],
            "table_cells": [
                {
                    "cell_id": "cell-1",
                    "text": "100 mg",
                    "text_hash": sha256_uri("100 mg"),
                    "page_no": 1,
                }
            ],
        }
        units = build_document_ir_source_units(document_ir)
        self.assertEqual(
            [unit.locator.structural_path for unit in units],
            ["/blocks/0"],
            "legacy isolated cells are not relation-safe extraction units",
        )
        for unit in units:
            unit.locator.file_id = self.file_id
            unit.locator.file_sha256 = self.file_sha
            unit.locator.run_id = self.run_id
        persisted = persist_runtime_source_units(
            run_id=self.run_id,
            file_id=self.file_id,
            file_sha256=self.file_sha,
            parser_version="legacy-pdf/v1",
            units=units,
        )
        self.assertTrue(all(unit.locator.runtime_source_key for unit in persisted))

    def test_matrix_and_accepted_graph_are_composite_source_units(self) -> None:
        document_ir = {
            "source_id": "doc-1",
            "parse_run_id": "parse-1",
            "ir_hash": "sha256:" + "c" * 64,
            "page_semantics": "physical_page",
            "blocks": [],
            "table_cells": [],
            "tables": [{
                "table_id": "table-1",
                "page_no": 2,
                "caption": ["表1 用药范围"],
                "footnote": ["空白仅表示未标示"],
                "matrix_status": "matrix_safe",
                "slot_map_hash": "sha256:slots",
                "slot_map": [
                    {"slot_id": "s11", "row_index": 1, "column_index": 1, "cell_value_state": "source_value", "text": "药物", "origin_cell_id": "c11"},
                    {"slot_id": "s12", "row_index": 1, "column_index": 2, "cell_value_state": "source_value", "text": "适应证", "origin_cell_id": "c12"},
                    {"slot_id": "s21", "row_index": 2, "column_index": 1, "cell_value_state": "source_value", "text": "奥美拉唑", "origin_cell_id": "c21"},
                    {"slot_id": "s22", "row_index": 2, "column_index": 2, "cell_value_state": "source_blank", "text": "", "origin_cell_id": "c22"},
                ],
            }],
            "figures": [{
                "figure_id": "figure-1",
                "page_no": 9,
                "graph_extraction_status": "structured",
                "graph_hash": "sha256:graph",
            }],
            "figure_nodes": [
                {"figure_id": "figure-1", "node_id": "n1", "text": "量表评估"},
                {"figure_id": "figure-1", "node_id": "n2", "text": "客观检查"},
            ],
            "figure_edges": [{
                "figure_id": "figure-1", "edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": "阳性",
            }],
        }
        units = build_document_ir_source_units(
            document_ir,
            structure_reviews={"figure-1": {"decision": "accepted", "graph_hash": "sha256:graph"}},
        )
        by_space = {unit.locator.locator_space: unit for unit in units}
        self.assertIn("document_ir_table_matrix", by_space)
        self.assertIn("[源表为空/未标示]", by_space["document_ir_table_matrix"].text)
        self.assertIn("document_ir_flow_graph", by_space)
        self.assertIn("量表评估 --[阳性]--> 客观检查", by_space["document_ir_flow_graph"].text)

    def test_table_rows_and_cells_cannot_bypass_matrix_contract(self) -> None:
        document_ir = {
            "source_id": "doc-1",
            "parse_run_id": "parse-1",
            "ir_hash": "sha256:" + "d" * 64,
            "page_semantics": "physical_page",
            "blocks": [{
                "block_id": "table-row-1", "block_kind": "table_row",
                "text": "奥美拉唑 | GERD | +", "page_no": 2,
            }],
            "table_cells": [{
                "cell_id": "cell-1", "text": "+", "page_no": 2,
            }],
            "tables": [{
                "table_id": "table-1", "matrix_status": "untrusted", "slot_map": [],
            }],
        }
        self.assertEqual([], build_document_ir_source_units(document_ir))

    def test_empty_file_hash_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "runtime_source_file_sha256_invalid"):
            persist_runtime_source_units(
                run_id=self.run_id,
                file_id=self.file_id,
                file_sha256="",
                parser_version="legacy/v1",
                units=[self.unit],
            )

    def test_distinct_fact_sets_in_one_run_are_not_deduplicated_by_schema(self) -> None:
        first = self._answer_fact_set(file_id="file-1", fact_id_suffix="one")
        second = self._answer_fact_set(file_id="file-2", fact_id_suffix="two")
        result = grounded_fact_sets_from_run_result(
            {"grounded_fact_sets": [first, second, first]}
        )
        self.assertEqual(len(result), 2)
        answer = project_grounded_fact_sets_to_chat_answer(result)
        assert answer is not None
        self.assertEqual(answer["coverage"]["eligible_units"], 2)
        self.assertEqual(len(answer["grounded_facts"]), 2)

    def _answer_fact_set(self, *, file_id: str, fact_id_suffix: str) -> dict:
        candidate = ExtractionCandidate(
            fact_type="medication",
            extraction_text="阿司匹林100mg",
            alignment_status="exact",
        )
        fact = verify_candidate(candidate, source_unit=self.unit)
        fact.fact_id = f"gfact-{fact_id_suffix}"
        return GroundedFactSet(
            source_scope={"run_id": self.run_id, "file_id": file_id},
            extractor=ExtractorDescriptor(
                engine="current",
                engine_version="test/v1",
                prompt_hash=sha256_uri("prompt"),
                schema_hash=sha256_uri("shared-schema"),
            ),
            coverage=CoverageSummary(
                eligible_units=1,
                processed_units=1,
                failed_units=0,
                eligible_chars=len(self.text),
                processed_chars=len(self.text),
                complete=True,
            ),
            facts=[fact],
        ).model_dump(mode="json")


if __name__ == "__main__":
    unittest.main()
