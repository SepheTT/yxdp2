from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


class CaseRunnerResourceServiceTests(unittest.TestCase):
    @patch("app.services.case_runner_resource_service.list_skill_data_tables")
    @patch("app.services.case_runner_resource_service.list_bound_doc_ids_for_skills")
    @patch("app.services.case_runner_resource_service.fetch_all")
    def test_resolve_case_skill_resources_collects_required_assets(
        self,
        mock_fetch_all,
        mock_bound_doc_ids,
        mock_list_tables,
    ) -> None:
        from app.services.case_runner_resource_service import resolve_case_skill_resources

        mock_fetch_all.side_effect = [
            [
                {
                    "rule_id": "rule-1",
                    "collection_id": "rc-1",
                    "collection_name": "病历质控规则",
                    "rule_code": "QC-001",
                    "rule_name": "缺少过敏史",
                    "capability_type": "chart_qc",
                    "scope": "case",
                    "rule_card_json": (
                        '{"required_views":["patient_facts"],'
                        '"trigger_hints":["过敏史"],'
                        '"judgment_instruction":"检查是否缺少过敏史",'
                        '"output_template":{"finding_type":"issue","risk_level":"medium"}}'
                    ),
                }
            ],
            [
                {"doc_id": "doc-1", "folder_id": "kb-col-1"},
                {"doc_id": "doc-2", "folder_id": "kb-col-2"},
            ],
        ]
        mock_bound_doc_ids.return_value = ["doc-1", "doc-2"]
        mock_list_tables.return_value = [
            {
                "table_id": "table-1",
                "pg_table_name": "case_support",
                "original_name": "case_support.xlsx",
                "sheet_name": "Sheet1",
                "column_names": ["drug_name", "note"],
                "row_count": 12,
            }
        ]

        result = resolve_case_skill_resources(
            MagicMock(),
            skill_row={
                "skill_id": "sk-case",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
            },
            version_row={
                "skill_config_json": (
                    '{"required_case_views":["patient_facts","clinical_typing","missing_critical_info"],'
                    '"required_assets":["reference_kb","rule_assets","data_source"],'
                    '"run_contract":{"needs_data_source":true}}'
                )
            },
            patient_facts={"schema_version": "patient_facts_v1"},
            clinical_facts={"clinical_typing": {}, "missing_critical_info": []},
            runtime_options={
                "_accessible_kb_doc_ids": ["doc-1"],
                "skill_run_context": {
                    "rule_scope": {"collection_ids": ["rc-1"], "rule_ids": ["rule-1", "rule-missing"]},
                    "kb_scope": {"collection_ids": ["kb-col-1"], "doc_ids": ["doc-1", "doc-missing"]},
                    "data_source_scope": {"table_ids": ["table-1", "table-missing"]},
                },
            },
            case_id="case-1",
            case_version=3,
        )

        self.assertEqual(result["case_basic"]["case_id"], "case-1")
        self.assertEqual(result["case_basic"]["case_version"], 3)
        self.assertEqual(result["reference_scope"]["doc_ids"], ["doc-1"])
        self.assertEqual(result["reference_scope"]["resolved_collection_ids"], ["kb-col-1"])
        self.assertEqual(result["reference_scope"]["requested_doc_ids"], ["doc-1", "doc-missing"])
        self.assertEqual(result["resolved_rule_assets"][0]["rule_id"], "rule-1")
        self.assertEqual(result["resolved_rule_scope"]["requested_collection_ids"], ["rc-1"])
        self.assertEqual(result["resolved_rule_scope"]["requested_rule_ids"], ["rule-1", "rule-missing"])
        self.assertEqual(result["resolved_rule_scope"]["resolved_rule_ids"], ["rule-1"])
        self.assertEqual(result["resolved_data_sources"][0]["table_id"], "table-1")
        self.assertEqual(result["errors"], [])
        warning_types = {item["type"] for item in result["warnings"]}
        self.assertIn("requested_kb_docs_unavailable", warning_types)
        self.assertIn("requested_rule_ids_unavailable", warning_types)
        self.assertIn("requested_data_tables_unavailable", warning_types)

    @patch("app.services.case_runner_resource_service.list_skill_data_tables", return_value=[])
    @patch("app.services.case_runner_resource_service.fetch_all")
    def test_resolve_case_skill_resources_enforces_kb_collection_scope(
        self,
        mock_fetch_all,
        _mock_list_tables,
    ) -> None:
        from app.services.case_runner_resource_service import resolve_case_skill_resources

        mock_fetch_all.side_effect = [
            [
                {"doc_id": "doc-1", "folder_id": "kb-col-1"},
                {"doc_id": "doc-2", "folder_id": "kb-col-2"},
            ],
        ]

        result = resolve_case_skill_resources(
            MagicMock(),
            skill_row={
                "skill_id": "sk-case",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
            },
            version_row={"skill_config_json": '{"required_assets":["reference_kb"]}'},
            patient_facts={"schema_version": "patient_facts_v1"},
            clinical_facts={"clinical_typing": {}, "missing_critical_info": []},
            runtime_options={
                "_accessible_kb_doc_ids": ["doc-1", "doc-2"],
                "skill_run_context": {"kb_scope": {"collection_ids": ["kb-col-2"]}},
            },
            case_id="case-1",
            case_version=1,
        )

        self.assertEqual(result["reference_scope"]["doc_ids"], ["doc-2"])
        self.assertEqual(result["reference_scope"]["resolved_collection_ids"], ["kb-col-2"])
        self.assertEqual(result["reference_scope"]["source"], "selected_collections")

    @patch("app.services.case_runner_resource_service.list_skill_data_tables", return_value=[])
    @patch("app.services.case_runner_resource_service.list_bound_doc_ids_for_skills", return_value=[])
    @patch("app.services.case_runner_resource_service.fetch_all", return_value=[])
    def test_resolve_case_skill_resources_reports_missing_required_assets(
        self,
        _mock_fetch_all,
        _mock_bound_doc_ids,
        _mock_list_tables,
    ) -> None:
        from app.services.case_runner_resource_service import resolve_case_skill_resources

        result = resolve_case_skill_resources(
            MagicMock(),
            skill_row={
                "skill_id": "sk-case",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
            },
            version_row={
                "skill_config_json": (
                    '{"required_case_views":["patient_facts"],'
                    '"required_assets":["reference_kb","rule_assets"]}'
                )
            },
            patient_facts={},
            clinical_facts={"clinical_typing": {}, "missing_critical_info": []},
            runtime_options={"skill_run_context": {}},
            case_id="case-1",
            case_version=1,
        )

        error_types = {(item.get("type"), item.get("asset")) for item in result["errors"]}
        self.assertIn(("missing_required_case_views", None), error_types)
        self.assertIn(("missing_required_asset", "reference_kb"), error_types)
        self.assertIn(("missing_required_asset", "rule_assets"), error_types)
        self.assertEqual(result["resolved_rule_scope"]["resolved_rule_ids"], [])
