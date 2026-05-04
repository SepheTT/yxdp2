from __future__ import annotations

import inspect
import unittest
from unittest.mock import patch


def _state() -> dict:
    return {
        "files": [
            {
                "file_id": "file-1",
                "original_name": "case.pdf",
                "mime_type": "application/pdf",
            }
        ],
        "parsed_pages": [
            {
                "file_id": "file-1",
                "page_no": 1,
                "text": "血常规：WBC 18.5×10^9/L。",
            }
        ],
        "document_sections_bundle": {
            "chart_qc": {
                "section_files": [
                    {
                        "index": 0,
                        "section_type": "lab_report",
                        "instance_name": "血常规报告",
                        "pages": [1],
                        "text": "血常规：WBC 18.5×10^9/L。",
                        "subtype_hint": "pathology_report",
                    }
                ]
            }
        },
    }


def _fake_fetch_one_factory(stores: dict[str, dict]):
    def fake_fetch_one(_conn, sql: str, params: tuple):
        normalized_sql = " ".join(str(sql).split())
        if "INSERT INTO source_file" in normalized_sql:
            storage_file_id = params[1]
            stores["source_file"].setdefault(
                storage_file_id,
                {"source_file_id": params[0], "params": params},
            )
            return {"source_file_id": stores["source_file"][storage_file_id]["source_file_id"]}
        if "INSERT INTO pdf_page" in normalized_sql:
            key = (params[1], params[2])
            stores.setdefault("pdf_page", {})[key] = {"pdf_page_id": params[0], "params": params}
            return {"pdf_page_id": params[0]}
        if "INSERT INTO chart_document" in normalized_sql:
            key = (params[1], params[4], params[5], params[2])
            stores["chart_document"].setdefault(
                key,
                {"chart_document_id": params[0], "params": params},
            )
            return {"chart_document_id": stores["chart_document"][key]["chart_document_id"]}
        if "INSERT INTO chart_section" in normalized_sql:
            chart_section_id = params[0]
            stores["chart_section"].setdefault(
                chart_section_id,
                {"chart_section_id": chart_section_id, "params": params},
            )
            return {"chart_section_id": chart_section_id}
        if "INSERT INTO document_subtype_audit" in normalized_sql:
            chart_document_id = params[1]
            stores["document_subtype_audit"].setdefault(
                chart_document_id,
                {"subtype_audit_id": params[0], "params": params},
            )
            return {
                "subtype_audit_id": stores["document_subtype_audit"][chart_document_id]["subtype_audit_id"]
            }
        raise AssertionError(f"unexpected SQL: {normalized_sql}")

    return fake_fetch_one


class TestChartAssetPopulator(unittest.TestCase):
    def test_populator_is_idempotent_and_builds_context_maps(self) -> None:
        from app.services.chart_asset_populator import populate_chart_assets

        stores = {"source_file": {}, "pdf_page": {}, "chart_document": {}, "chart_section": {}, "document_subtype_audit": {}}
        state = _state()
        with patch(
            "app.services.chart_asset_populator.fetch_one",
            side_effect=_fake_fetch_one_factory(stores),
        ):
            populate_chart_assets(object(), state)
            populate_chart_assets(object(), state)

        self.assertEqual(len(stores["source_file"]), 1)
        self.assertEqual(len(stores["pdf_page"]), 1)
        self.assertEqual(len(stores["chart_document"]), 1)
        self.assertEqual(len(stores["chart_section"]), 1)
        self.assertEqual(len(stores["document_subtype_audit"]), 1)
        pdf_page_params = next(iter(stores["pdf_page"].values()))["params"]
        self.assertEqual(pdf_page_params[2], 1)
        self.assertEqual(pdf_page_params[3], "血常规：WBC 18.5×10^9/L。")
        self.assertIsNone(pdf_page_params[4])
        self.assertEqual(pdf_page_params[5], "unknown")

        chart_document_id = next(iter(stores["chart_document"].values()))["chart_document_id"]
        chart_section_id = next(iter(stores["chart_section"].values()))["chart_section_id"]
        source_file_id = next(iter(stores["source_file"].values()))["source_file_id"]
        context = state["qc_verifier_context"]
        self.assertEqual(
            context["document_subtype_by_chart_document_id"][chart_document_id],
            "lab_report",
        )
        self.assertEqual(
            context["document_subtype_by_source_file_id"][source_file_id],
            "lab_report",
        )
        self.assertEqual(context["document_subtype_by_section_id"]["lab_report#0"], "lab_report")
        self.assertEqual(context["chart_document_id_by_section_id"]["lab_report#0"], chart_document_id)
        self.assertEqual(context["chart_section_id_by_section_id"]["lab_report#0"], chart_section_id)
        self.assertEqual(context["source_file_id_by_section_id"]["lab_report#0"], source_file_id)

    def test_populator_does_not_pass_subtype_hint_to_classifier(self) -> None:
        from app.services.chart_asset_populator import populate_chart_assets

        stores = {"source_file": {}, "pdf_page": {}, "chart_document": {}, "chart_section": {}, "document_subtype_audit": {}}
        state = _state()
        with patch(
            "app.services.chart_asset_populator.fetch_one",
            side_effect=_fake_fetch_one_factory(stores),
        ), patch("app.services.chart_asset_populator.classify_chart_document_subtype") as mock_classifier:
            mock_classifier.return_value = {
                "rule_based_subtype": "lab_report",
                "llm_subtype": None,
                "final_subtype": "lab_report",
                "decision_source": "rule_based",
                "audit_payload": {"classifier_version": "v1"},
            }
            populate_chart_assets(object(), state)

        classifier_input = mock_classifier.call_args.args[0]
        self.assertNotIn("subtype_hint", classifier_input)
        self.assertEqual(classifier_input["normalized_title"], "血常规报告")

    def test_populator_stores_ocr_text_in_pdf_page_ocr_column(self) -> None:
        from app.services.chart_asset_populator import populate_chart_assets

        stores = {"source_file": {}, "pdf_page": {}, "chart_document": {}, "chart_section": {}, "document_subtype_audit": {}}
        state = _state()
        state["parsed_pages"][0]["source"] = "success_ocrmypdf"
        with patch(
            "app.services.chart_asset_populator.fetch_one",
            side_effect=_fake_fetch_one_factory(stores),
        ):
            populate_chart_assets(object(), state)

        pdf_page_params = next(iter(stores["pdf_page"].values()))["params"]
        self.assertIsNone(pdf_page_params[3])
        self.assertEqual(pdf_page_params[4], "血常规：WBC 18.5×10^9/L。")
        self.assertEqual(pdf_page_params[5], "success_ocrmypdf")

    def test_node_noops_without_document_sections_bundle(self) -> None:
        from app.graph.nodes.populate_chart_assets import populate_chart_assets

        state: dict = {}
        out = populate_chart_assets(state, object())
        self.assertEqual(out["qc_verifier_context"], {})

    def test_node_runs_for_non_chart_qc_review_types_to_build_shared_sections(self) -> None:
        from app.graph.nodes.populate_chart_assets import populate_chart_assets

        state = _state()
        state["review_types"] = ["ppi_medication_review"]
        with patch("app.graph.nodes.populate_chart_assets._populate_chart_assets") as mock_populate:
            out = populate_chart_assets(state, object())
        mock_populate.assert_called_once()

    def test_node_runs_for_chart_qc_review_type(self) -> None:
        from app.graph.nodes.populate_chart_assets import populate_chart_assets

        state = _state()
        state["review_types"] = ["chart_qc_case_review"]
        with patch("app.graph.nodes.populate_chart_assets._populate_chart_assets", return_value=state) as mock_populate:
            populate_chart_assets(state, object())
        mock_populate.assert_called_once()


class TestPlatformFindingJoinKeys(unittest.TestCase):
    def test_build_platform_finding_adds_join_keys_from_section_context(self) -> None:
        from app.graph.nodes.run_reasoning_units import _build_platform_finding

        finding = _build_platform_finding(
            cp_id="ER-34",
            result="fail",
            reasoning="结论：[issue] 非病理报告触发 ER-34。",
            recommendation="核验",
            kb_query_hints=[],
            cp_info={"check": "ER-34", "severity": "high"},
            review_type="chart_qc",
            unit_name="unit",
            unit_idx=0,
            selected_section_ids=["lab_report#0"],
            qc_verifier_context={
                "chart_document_id_by_section_id": {"lab_report#0": "cdoc-1"},
                "chart_section_id_by_section_id": {"lab_report#0": "csec-1"},
                "source_file_id_by_section_id": {"lab_report#0": "sf-1"},
            },
        )

        self.assertIsNotNone(finding)
        assert finding is not None
        self.assertEqual(finding["_section_id"], "lab_report#0")
        self.assertEqual(finding["_chart_document_id"], "cdoc-1")
        self.assertEqual(finding["_chart_section_id"], "csec-1")
        self.assertEqual(finding["_source_file_id"], "sf-1")
        trigger = finding["trigger_conditions"][0]
        self.assertEqual(trigger["section_id"], "lab_report#0")
        self.assertEqual(trigger["chart_document_id"], "cdoc-1")
        self.assertEqual(trigger["chart_section_id"], "csec-1")
        self.assertEqual(trigger["source_file_id"], "sf-1")

    def test_build_platform_finding_legacy_call_remains_valid(self) -> None:
        from app.graph.nodes.run_reasoning_units import _build_platform_finding

        finding = _build_platform_finding(
            cp_id="CP-1",
            result="fail",
            reasoning="结论：[issue] test",
            recommendation="test",
            kb_query_hints=[],
            cp_info={"check": "check", "severity": "medium"},
            review_type="chart_qc",
            unit_name="unit",
            unit_idx=0,
        )

        self.assertIsNotNone(finding)
        assert finding is not None
        self.assertNotIn("_chart_document_id", finding)
        self.assertNotIn("_source_file_id", finding)

    def test_v2_platform_finding_carries_direct_case_and_rule_evidence(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings
        from app.graph.nodes.bind_evidence import bind_evidence_node
        from app.graph.nodes.run_reasoning_units import _build_platform_finding

        finding = _build_platform_finding(
            cp_id="SD-0016",
            result="fail",
            reasoning="结构化字段提示已可直接判定入院记录时间超过要求。",
            recommendation="请复核入院记录完成时间。",
            kb_query_hints=[],
            cp_info={
                "check": "入院记录应在规定时限内完成",
                "severity": "低",
                "rule_ref": "规则0016",
                "reference": "山东病历质控规则：入院记录完成时限要求",
                "source": "chart_qc_shandong_inpatient_v1",
            },
            review_type="chart_qc_case_review",
            unit_name="timeline_events",
            unit_idx=0,
            selected_section_ids=["admission_record#0"],
            qc_verifier_context={
                "chart_section_id_by_section_id": {"admission_record#0": "csec-admission"},
            },
            state={"facts_contract_id": "chart_qc_inpatient_v2"},
            case_evidence_quote="入院记录完成时间：2026-03-02 12:00。",
        )

        assert finding is not None
        self.assertNotIn("_source_unit", finding)
        self.assertEqual(len(finding.get("_evidence_candidates") or []), 2)

        state = bind_evidence_node(
            {
                "flags": {},
                "findings": [finding],
                "retrieval_trace": [],
                "runtime_options": {"strict_mode": True, "allow_case_only": False},
            }
        )
        bound = state["findings"][0]
        self.assertTrue(any(item.get("source_scope") == "case" for item in bound["evidence"]))
        self.assertTrue(any(item.get("source_scope") == "kb" for item in bound["evidence"]))

        aggregated = aggregate_findings({"findings": [bound], "gating_missing_info": [], "runtime_options": {}})
        self.assertEqual(len(aggregated["report_sections"]["issue"]), 1)
        self.assertEqual(aggregated["report_sections"]["insufficient"], [])


class TestChartAssetWorkflowWiring(unittest.TestCase):
    def test_populator_runs_after_document_sections_and_before_extension_facts(self) -> None:
        from app.graph.workflow import ReviewWorkflow

        source = inspect.getsource(ReviewWorkflow._build_graph)
        self.assertIn('graph.add_edge("build_document_sections", "populate_chart_assets")', source)
        self.assertIn('graph.add_edge("populate_chart_assets", "build_extension_facts")', source)


if __name__ == "__main__":
    unittest.main()
