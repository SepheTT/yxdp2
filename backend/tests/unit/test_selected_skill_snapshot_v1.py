from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


class SelectedSkillSnapshotV1Tests(unittest.TestCase):
    def _row(self, **overrides):
        row = {
            "skill_id": "skill-1",
            "skill_code": "ppi-table",
            "applicable_review_type": "ppi_medication_review",
            "execution_profile": "medical_strict",
            "skill_scope": "case",
            "domain_engine": "clinical",
            "default_launch_contract_json": None,
            "capability_type": "medication_analysis",
            "skill_version_id": "sv-1",
            "version_label": "v1",
            "runtime_mode": "default",
            "runtime_adapter": "clinical_table_batch",
            "authoring_bundle_json": json.dumps(
                {
                    "product_id": "clinical_table_batch_review",
                    "runtime_adapter": "clinical_table_batch",
                    "capability_bundle": {
                        "facts_contract_preset": "ppi_prescription_facts_v1",
                        "report_template_preset": "table_batch_report_v1",
                    },
                    "parser_preset": {
                        "sheet_strategy": "user_select",
                    },
                }
            ),
            "authoring_meta_json": "{}",
            "runtime_bundle_json": None,
            "launch_contract_json": None,
        }
        row.update(overrides)
        return row

    @patch("app.services.review_service.fetch_all")
    @patch("app.services.review_service.get_settings")
    def test_resolve_selected_skill_snapshots_writes_v1_fields(self, mock_get_settings, mock_fetch_all):
        from app.services.review_service import _resolve_selected_skill_snapshots

        mock_get_settings.return_value.feature_selected_skill_snapshot_v1 = True
        mock_fetch_all.return_value = [self._row()]

        from app.services.terminology_vocabulary import load_seed
        with patch("app.services.terminology_store.select_for_version", return_value={"snapshot": load_seed(), "identity": {"selection_reason": "source_unknown"}}):
            snapshots = _resolve_selected_skill_snapshots(MagicMock(), ["skill-1"])

        self.assertEqual(len(snapshots), 1)
        item = snapshots[0]
        self.assertEqual(item["snapshot_schema_version"], "v1")
        self.assertEqual(item["product_id"], "clinical_table_batch_review")
        self.assertEqual(item["runtime_adapter"], "clinical_table_batch")
        self.assertEqual(item["skill_version_id"], "sv-1")
        self.assertEqual(item["terminology_ref"], load_seed().ref)
        bundle = item["authoring_bundle_snapshot"]
        self.assertEqual(bundle["facts_contract_preset"], "ppi_prescription_facts_v1")
        self.assertEqual(bundle["report_template_preset"], "table_batch_report_v1")
        self.assertEqual(bundle["parser_preset"]["sheet_strategy"], "user_select")
        self.assertEqual(bundle["launch_contract"]["result_surface"], "table_batch_report")
        self.assertEqual(bundle["launch_contract"]["runner_scope"], "case")

    @patch("app.services.review_service.fetch_all")
    @patch("app.services.review_service.get_settings")
    def test_resolve_selected_skill_snapshots_respects_flag_off_v0(self, mock_get_settings, mock_fetch_all):
        from app.services.review_service import _resolve_selected_skill_snapshots

        mock_get_settings.return_value.feature_selected_skill_snapshot_v1 = False
        mock_fetch_all.return_value = [
            self._row(
                runtime_adapter="clinical_case",
                authoring_bundle_json=json.dumps(
                    {
                        "product_id": "clinical_case_review",
                        "runtime_adapter": "clinical_case",
                    }
                ),
            )
        ]

        snapshots = _resolve_selected_skill_snapshots(MagicMock(), ["skill-1"])

        self.assertEqual(snapshots[0]["skill_version_id"], "sv-1")
        self.assertNotIn("snapshot_schema_version", snapshots[0])
        self.assertNotIn("authoring_bundle_snapshot", snapshots[0])

    @patch("app.services.review_service.fetch_all")
    @patch("app.services.review_service.get_settings")
    def test_prescription_json_runtime_forces_v1_snapshot_when_flag_off(self, mock_get_settings, mock_fetch_all):
        from app.services.review_service import _resolve_selected_skill_snapshots

        mock_get_settings.return_value.feature_selected_skill_snapshot_v1 = False
        mock_fetch_all.return_value = [
            self._row(
                runtime_adapter="clinical_prescription_json",
                authoring_bundle_json=json.dumps(
                    {
                        "product_id": "ppi_single_review",
                        "runtime_adapter": "clinical_prescription_json",
                        "report_title": "PPI-Single点评报告（待药师复核）",
                    }
                ),
            )
        ]

        from app.services.terminology_vocabulary import load_seed
        with patch("app.services.terminology_store.select_for_version", return_value={"snapshot": load_seed(), "identity": {"selection_reason": "source_unknown"}}):
            snapshots = _resolve_selected_skill_snapshots(MagicMock(), ["skill-1"])

        item = snapshots[0]
        self.assertEqual(item["snapshot_schema_version"], "v1")
        self.assertEqual(item["product_id"], "ppi_single_review")
        self.assertEqual(item["runtime_adapter"], "clinical_prescription_json")
        bundle = item["authoring_bundle_snapshot"]
        self.assertEqual(bundle["launch_contract"]["result_surface"], "table_batch_report")
        self.assertFalse(bundle["launch_contract"]["requires_upload"])
        self.assertEqual(bundle["launch_contract"]["input_mode"], "json_text")
        self.assertIsNone(bundle.get("parser_preset"))

    def test_validate_selected_skill_snapshot_v1_rejects_v0(self):
        from app.services.review_service import SnapshotSchemaError, _validate_selected_skill_snapshot_v1

        with self.assertRaisesRegex(SnapshotSchemaError, "snapshot_v1_required"):
            _validate_selected_skill_snapshot_v1(
                [
                    {
                        "skill_id": "skill-1",
                        "skill_version_id": "sv-1",
                        "capability_type": "chart_qc",
                        "sequence_no": 0,
                    }
                ]
            )

    @patch("app.services.review_service.fetch_all", return_value=[{"file_id": "file-1"}])
    @patch("app.services.review_service.get_settings")
    @patch("app.services.review_service.fetch_one")
    def test_build_retry_payload_blocks_v0_snapshot(self, mock_fetch_one, mock_get_settings, _mock_fetch_all):
        from app.services.review_service import SnapshotSchemaError, _build_retry_review_payload

        mock_get_settings.return_value.feature_retry_inherit_snapshot = True
        mock_fetch_one.side_effect = [
            {
                "case_id": "case-1",
                "runtime_options_json": "{}",
                "review_types_json": '["ppi_medication_review"]',
                "skill_ids_json": '["skill-1"]',
                "selected_skills_json": json.dumps(
                    [
                        {
                            "skill_id": "skill-1",
                            "skill_version_id": "sv-1",
                            "capability_type": "medication_analysis",
                            "sequence_no": 0,
                        }
                    ]
                ),
            },
            {
                "case_name": "case",
                "patient_id_masked": "p",
                "source_type": "other",
                "visit_date": None,
                "patient_context_json": "{}",
            },
        ]

        with self.assertRaisesRegex(SnapshotSchemaError, "snapshot_v1_required"):
            _build_retry_review_payload(MagicMock(), "run-1")

    @patch("app.services.review_service.fetch_all", return_value=[{"file_id": "file-1"}])
    @patch("app.services.review_service.get_settings")
    @patch("app.services.review_service.fetch_one")
    def test_build_retry_payload_blocks_when_retry_flag_off(self, mock_fetch_one, mock_get_settings, _mock_fetch_all):
        from app.services.review_service import SnapshotSchemaError, _build_retry_review_payload

        mock_get_settings.return_value.feature_retry_inherit_snapshot = False
        mock_fetch_one.side_effect = [
            {
                "case_id": "case-1",
                "runtime_options_json": "{}",
                "review_types_json": '["ppi_medication_review"]',
                "skill_ids_json": '["skill-1"]',
                "selected_skills_json": json.dumps(
                    [
                        {
                            "snapshot_schema_version": "v1",
                            "skill_id": "skill-1",
                            "skill_version_id": "sv-1",
                            "product_id": "clinical_table_batch_review",
                            "runtime_adapter": "clinical_case",
                            "authoring_bundle_snapshot": {
                                "launch_contract": {"result_surface": "review_detail"},
                            },
                        }
                    ]
                ),
            },
            {
                "case_name": "case",
                "patient_id_masked": "p",
                "source_type": "other",
                "visit_date": None,
                "patient_context_json": "{}",
            },
        ]

        with self.assertRaisesRegex(SnapshotSchemaError, "retry_inherit_snapshot_disabled"):
            _build_retry_review_payload(MagicMock(), "run-1")

    @patch("app.services.review_service.fetch_all", return_value=[])
    @patch("app.services.review_service.fetch_one")
    def test_build_workflow_state_injects_snapshot_shortcuts(self, mock_fetch_one, _mock_fetch_all):
        from app.services.review_service import _build_workflow_state

        snapshot = [
            {
                "skill_id": "skill-1",
                "skill_version_id": "sv-1",
                "capability_type": "medication_analysis",
                "review_type": "ppi_medication_review",
                "sequence_no": 0,
                "attempt_no": 1,
                "snapshot_schema_version": "v1",
                "product_id": "clinical_table_batch_review",
                "runtime_adapter": "clinical_table_batch",
                "authoring_bundle_snapshot": {
                    "parser_preset": {"sheet_strategy": "user_select"},
                    "launch_contract": {"result_surface": "table_batch_report"},
                },
            }
        ]
        mock_fetch_one.side_effect = [
            {
                "run_id": "run-1",
                "case_id": "case-1",
                "review_types_json": '["ppi_medication_review"]',
                "selected_skills_json": json.dumps(snapshot),
                "runtime_options_json": "{}",
                "case_snapshot_version": 1,
                "owner_user_id": "alice",
            },
            {
                "case_id": "case-1",
                "case_version": 1,
                "patient_context_json": "{}",
            },
        ]

        state = _build_workflow_state(MagicMock(), "run-1")

        self.assertEqual(state["product_id"], "clinical_table_batch_review")
        self.assertEqual(state["runtime_adapter"], "clinical_table_batch")
        self.assertEqual(state["preloaded_skill_config"]["parser_preset"]["sheet_strategy"], "user_select")

    def test_preload_skill_config_reads_snapshot_only(self):
        from app.graph.nodes.preload_skill_config import preload_skill_config

        state = {
            "selected_skills": [
                {
                    "snapshot_schema_version": "v1",
                    "product_id": "clinical_table_batch_review",
                    "runtime_adapter": "clinical_table_batch",
                    "authoring_bundle_snapshot": {
                        "parser_preset": {"sheet_strategy": "user_select"},
                        "launch_contract": {"result_surface": "table_batch_report"},
                    },
                }
            ],
            "flags": {},
            "errors": [],
        }

        result = preload_skill_config(state)

        self.assertFalse(result["flags"].get("blocked"))
        self.assertEqual(result["product_id"], "clinical_table_batch_review")
        self.assertEqual(result["runtime_adapter"], "clinical_table_batch")
        self.assertEqual(result["launch_contract"]["result_surface"], "table_batch_report")
        self.assertEqual(result["preloaded_skill_config"]["launch_contract"]["result_surface"], "table_batch_report")

    def test_preload_skill_config_blocks_v0_snapshot(self):
        from app.graph.nodes.preload_skill_config import preload_skill_config

        result = preload_skill_config(
            {
                "selected_skills": [
                    {
                        "skill_id": "skill-1",
                        "skill_version_id": "sv-1",
                    }
                ],
                "flags": {},
                "errors": [],
            }
        )

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][0]["error_type"], "snapshot_v1_required")

    def test_preload_skill_config_blocks_missing_table_parser_preset(self):
        from app.graph.nodes.preload_skill_config import preload_skill_config

        result = preload_skill_config(
            {
                "selected_skills": [
                    {
                        "snapshot_schema_version": "v1",
                        "product_id": "clinical_table_batch_review",
                        "runtime_adapter": "clinical_table_batch",
                        "authoring_bundle_snapshot": {
                            "launch_contract": {"result_surface": "table_batch_report"},
                        },
                    }
                ],
                "flags": {},
                "errors": [],
            }
        )

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][0]["error_type"], "parser_preset_missing_for_table_batch")

    @patch("backend.scripts.backfill_selected_skills_v0_to_v1.fetch_all")
    def test_backfill_uses_exact_skill_version_when_present(self, mock_fetch_all):
        from backend.scripts.backfill_selected_skills_v0_to_v1 import _snapshot_for_backfill

        mock_fetch_all.return_value = [self._row(skill_version_id="sv-pinned")]
        row = {
            "run_id": "run-1",
            "skill_ids_json": '["skill-1"]',
            "selected_skills_json": json.dumps(
                [
                    {
                        "skill_id": "skill-1",
                        "skill_version_id": "sv-pinned",
                    }
                ]
            ),
        }

        snapshot = _snapshot_for_backfill(MagicMock(), row)

        self.assertEqual(snapshot[0]["skill_version_id"], "sv-pinned")
        self.assertEqual(snapshot[0]["sequence_no"], 0)
        self.assertEqual(snapshot[0]["snapshot_schema_version"], "v1")


if __name__ == "__main__":
    unittest.main()
