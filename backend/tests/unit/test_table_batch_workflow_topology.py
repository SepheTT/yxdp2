from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from openpyxl import Workbook


class TableBatchWorkflowTopologyTests(unittest.TestCase):
    def test_workflow_wires_table_batch_branch_without_assess_findings(self) -> None:
        from app.graph.workflow import ReviewWorkflow

        graph = ReviewWorkflow(MagicMock())._build_graph()
        nodes = set(graph.nodes)
        self.assertIn("preload_skill_config", nodes)
        self.assertIn("parse_table", nodes)
        self.assertIn("extract_table_facts", nodes)
        self.assertIn("run_prescription_review_engine", nodes)
        self.assertIn("generate_table_batch_report", nodes)

        self.assertEqual(
            graph.branches["route_input_kind"]["_select_input_kind"].ends,
            {"blocked": "blocked_route", "pdf_case": "parse_pdf", "table_batch": "parse_table"},
        )
        self.assertEqual(
            graph.branches["route_loaded_skill_path"]["_select_loaded_skill_path"].ends,
            {"case_review": "build_document_sections", "table_batch": "run_prescription_review_engine"},
        )
        self.assertEqual(
            graph.branches["bind_evidence"]["_select_after_bind"].ends,
            {"case_review": "assess_findings", "table_batch": "postprocess_findings"},
        )
        self.assertEqual(
            graph.branches["aggregate_findings"]["_select_report_path"].ends,
            {"case_review": "generate_report", "table_batch": "generate_table_batch_report"},
        )
        self.assertNotIn(("bind_evidence", "assess_findings"), graph.edges)
        self.assertNotIn(("aggregate_findings", "generate_report"), graph.edges)

    def test_select_input_kind_routes_legacy_empty_adapter_to_pdf_case(self) -> None:
        from app.graph.workflow import _select_input_kind
        from app.services.skill_service import ALLOWED_RUNTIME_ADAPTERS

        state = {"flags": {}, "errors": []}
        self.assertEqual(_select_input_kind(state), "pdf_case")
        self.assertFalse(state["flags"].get("blocked"))

        for adapter in sorted(ALLOWED_RUNTIME_ADAPTERS - {"clinical_table_batch"}):
            state = {"runtime_adapter": adapter, "flags": {}, "errors": []}
            self.assertEqual(_select_input_kind(state), "pdf_case", adapter)
            self.assertFalse(state["flags"].get("blocked"), adapter)

    def test_select_input_kind_routes_table_batch(self) -> None:
        from app.graph.workflow import _select_input_kind

        state = {"runtime_adapter": "clinical_table_batch", "flags": {}, "errors": []}
        self.assertEqual(_select_input_kind(state), "table_batch")
        self.assertFalse(state["flags"].get("blocked"))

    def test_select_input_kind_blocks_unknown_runtime_adapter(self) -> None:
        from app.graph.workflow import _select_input_kind

        state = {"runtime_adapter": "unknown_adapter", "flags": {}, "errors": []}
        self.assertEqual(_select_input_kind(state), "blocked")
        self.assertTrue(state["flags"]["blocked"])
        self.assertEqual(state["errors"][0]["error_type"], "unknown_runtime_adapter")

    def test_select_skill_path_prioritizes_table_batch_before_platform_prompt(self) -> None:
        from app.graph.workflow import _select_skill_path

        state = {
            "runtime_adapter": "clinical_table_batch",
            "review_types": ["ppi_medication_review"],
            "skill_meta_bundle": {"ppi_medication_review": {"reasoning_mode": "platform_prompt"}},
        }
        self.assertEqual(_select_skill_path(state), "table_batch")

    def test_table_nodes_emit_deterministic_findings_without_llm(self) -> None:
        from app.graph.nodes.extract_table_facts import extract_table_facts
        from app.graph.nodes.parse_table import parse_table
        from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
        from app.graph.nodes.synth_clinical_facts_for_table import synth_clinical_facts_for_table

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "Sheet1"
            ws.append(["住院号", "药品名称", "剂量", "频次", "给药途径", "诊断"])
            ws.append(["p-1", "奥美拉唑", "20mg", "qd", "口服", "胃食管反流"])
            ws.append(["p-1", "艾司奥美拉唑", "20mg", "qd", "口服", "胃食管反流"])
            wb.save(path)

            state = {
                "run_id": "run-1",
                "product_id": "clinical_table_batch_review",
                "runtime_adapter": "clinical_table_batch",
                "preloaded_skill_config": {
                    "parser_preset": {"sheet_strategy": "user_select"},
                    "launch_contract": {"result_surface": "table_batch_report"},
                },
                "files": [{"file_id": "file-1", "original_name": "ppi.xlsx", "stored_path": str(path)}],
                "flags": {},
                "errors": [],
            }

            for node in (
                parse_table,
                extract_table_facts,
                synth_clinical_facts_for_table,
                run_prescription_review_engine,
            ):
                state = node(state)

        self.assertFalse(state["flags"].get("blocked"))
        self.assertEqual(state["expanded_table_sheet"]["schema_version"], "table_sheet_v1")
        self.assertEqual(state["table_patient_facts"][0]["fact_status"], "normalized")
        self.assertEqual(state["per_patient_summary"]["patient_count"], 1)
        self.assertEqual(len(state["findings"]), 1)
        self.assertEqual(state["findings"][0]["rule_group"], "duplicate_medication")
        self.assertTrue(state["findings"][0]["_evidence_candidates"])

    def test_parse_table_blocks_non_table_file(self) -> None:
        from app.graph.nodes.parse_table import parse_table

        state = {"files": [{"file_id": "file-1", "original_name": "case.pdf"}], "flags": {}, "errors": []}
        result = parse_table(state)

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][0]["error_type"], "table_batch_file_type_required")

    def test_parse_table_blocks_missing_required_columns(self) -> None:
        from app.graph.nodes.parse_table import parse_table

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "Sheet1"
            ws.append(["住院号", "剂量", "频次", "给药途径", "诊断"])
            ws.append(["p-1", "20mg", "qd", "口服", "胃食管反流"])
            wb.save(path)

            result = parse_table({
                "files": [{"file_id": "file-1", "original_name": "ppi.xlsx", "stored_path": str(path)}],
                "flags": {},
                "errors": [],
            })

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][0]["error_type"], "table_batch_required_columns_missing")

    def test_run_prescription_review_engine_blocks_empty_table_facts(self) -> None:
        from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine

        state = {"table_patient_facts": [], "flags": {}, "errors": []}
        result = run_prescription_review_engine(state)

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][0]["error_type"], "table_patient_facts_missing")


if __name__ == "__main__":
    unittest.main()
