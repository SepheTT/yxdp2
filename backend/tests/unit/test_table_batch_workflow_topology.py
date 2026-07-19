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
        self.assertIn("parse_prescription_json", nodes)
        self.assertIn("extract_table_facts", nodes)
        self.assertIn("run_prescription_review_engine", nodes)
        self.assertIn("generate_table_batch_report", nodes)

        self.assertEqual(
            graph.branches["route_input_kind"]["_select_input_kind"].ends,
            {
                "blocked": "blocked_route",
                "pdf_case": "parse_pdf",
                "table_batch": "parse_table",
                "prescription_json": "parse_prescription_json",
            },
        )
        self.assertEqual(
            graph.branches["chunk_and_index"]["_select_after_chunk_path"].ends,
            {"chart_qc_0603": "load_skill_version", "default": "extract_patient_facts"},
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
        from app.services.default_agent_chat_service import DEFAULT_AGENT_RUNTIME_ADAPTER
        from app.services.skill_service import ALLOWED_RUNTIME_ADAPTERS

        state = {"flags": {}, "errors": []}
        self.assertEqual(_select_input_kind(state), "pdf_case")
        self.assertFalse(state["flags"].get("blocked"))

        for adapter in sorted(ALLOWED_RUNTIME_ADAPTERS - {
            "clinical_table_batch",
            "clinical_prescription_json",
            DEFAULT_AGENT_RUNTIME_ADAPTER,
        }):
            state = {"runtime_adapter": adapter, "flags": {}, "errors": []}
            self.assertEqual(_select_input_kind(state), "pdf_case", adapter)
            self.assertFalse(state["flags"].get("blocked"), adapter)

        hidden_agent_state = {"runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER, "flags": {}, "errors": []}
        self.assertEqual(_select_input_kind(hidden_agent_state), "blocked")
        self.assertTrue(hidden_agent_state["flags"].get("blocked"))

    def test_select_input_kind_routes_table_batch(self) -> None:
        from app.graph.workflow import _select_input_kind

        state = {"runtime_adapter": "clinical_table_batch", "flags": {}, "errors": []}
        self.assertEqual(_select_input_kind(state), "table_batch")
        self.assertFalse(state["flags"].get("blocked"))

    def test_select_input_kind_routes_prescription_json(self) -> None:
        from app.graph.workflow import _select_input_kind

        state = {"runtime_adapter": "clinical_prescription_json", "flags": {}, "errors": []}
        self.assertEqual(_select_input_kind(state), "prescription_json")
        self.assertFalse(state["flags"].get("blocked"))

    def test_select_after_chunk_path_skips_generic_fact_extraction_for_0603_snapshot(self) -> None:
        from app.graph.workflow import _select_after_chunk_path

        state = {
            "preloaded_skill_config": {
                "facts_contract": {"contract_id": "chart_qc_0603_v1"},
            },
            "selected_skills": [
                {
                    "authoring_bundle_snapshot": {
                        "facts_contract": {"contract_id": "chart_qc_0603_v1"},
                    }
                }
            ],
        }
        self.assertEqual(_select_after_chunk_path(state), "chart_qc_0603")

    def test_select_after_chunk_path_keeps_default_pdf_fact_extraction(self) -> None:
        from app.graph.workflow import _select_after_chunk_path

        self.assertEqual(_select_after_chunk_path({"runtime_adapter": "clinical_case"}), "default")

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

    def test_prescription_json_nodes_emit_one_report_unit_per_record(self) -> None:
        from app.graph.nodes.extract_table_facts import extract_table_facts
        from app.graph.nodes.parse_prescription_json import parse_prescription_json
        from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
        from app.graph.nodes.synth_clinical_facts_for_table import synth_clinical_facts_for_table

        payload = {
            "job_id": "job-1",
            "records": [
                {
                    "record_id": "rx-record-1",
                    "prescription_no": "P001",
                    "patient": {"id": "same-patient", "name": "张三", "gender": "女", "age": 27},
                    "department": "消化内科门诊",
                    "doctor_name": "医生A",
                    "diagnosis": ["食管炎"],
                    "drugs": [
                        {
                            "drug_id": "d1",
                            "drug_name": "奥美拉唑肠溶胶囊",
                            "dose": 20,
                            "dose_unit": "mg",
                            "frequency": "qd",
                            "route": "口服",
                            "days": 14,
                        },
                        {
                            "drug_id": "d2",
                            "drug_name": "艾司奥美拉唑肠溶片",
                            "dose": 20,
                            "dose_unit": "mg",
                            "frequency": "qd",
                            "route": "口服",
                            "days": 14,
                        },
                    ],
                },
                {
                    "record_id": "rx-record-2",
                    "prescription_no": "P002",
                    "patient": {"id": "same-patient", "name": "张三", "gender": "女", "age": 27},
                    "department": "消化内科门诊",
                    "doctor_name": "医生A",
                    "diagnosis": ["食管炎"],
                    "drugs": [
                        {
                            "drug_id": "d3",
                            "drug_name": "泮托拉唑钠肠溶片",
                            "dose": 40,
                            "dose_unit": "mg",
                            "frequency": "qd",
                            "route": "口服",
                            "days": 14,
                        },
                    ],
                },
            ],
        }
        state = {
            "run_id": "run-json",
            "product_id": "ppi_single_review",
            "runtime_adapter": "clinical_prescription_json",
            "runtime_options": {
                "skill_run_context": {
                    "inline_input": {"prescription_json": payload},
                },
            },
            "flags": {},
            "errors": [],
        }

        for node in (
            parse_prescription_json,
            extract_table_facts,
            synth_clinical_facts_for_table,
            run_prescription_review_engine,
        ):
            state = node(state)

        self.assertFalse(state["flags"].get("blocked"))
        self.assertEqual(state["expanded_table_sheet"]["parser_version"], "ppi_prescription_json_parser_v1")
        self.assertEqual([patient["patient_id"] for patient in state["table_patient_facts"]], ["rx-record-1", "rx-record-2"])
        self.assertEqual(state["per_patient_summary"]["patient_count"], 2)
        duplicate_findings = [item for item in state["findings"] if item.get("rule_group") == "duplicate_medication"]
        self.assertEqual(len(duplicate_findings), 1)
        self.assertEqual(duplicate_findings[0]["payload"]["product_id"], "ppi_single_review")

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
