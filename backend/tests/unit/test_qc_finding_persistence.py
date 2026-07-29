from __future__ import annotations

import json
import os
import unittest
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

from app.graph.workflow import ReviewWorkflow


class TestQcFindingPersistence(unittest.TestCase):
    @contextmanager
    def _rule_gate_env(self, enabled: bool):
        from app.core.config import get_settings

        env = {
            "JWT_SECRET": "test-secret",
            "CHART_QC_RULE_GATE_V2": "true" if enabled else "false",
        }
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, env, clear=True):
            get_settings.cache_clear()
            try:
                yield
            finally:
                get_settings.cache_clear()

    def _workflow(self) -> ReviewWorkflow:
        return ReviewWorkflow(conn=object())

    def _existing_case_skill_run(self, run_id: str = "run-s2") -> dict[str, Any]:
        return {
            "case_skill_run_id": f"{run_id}::qc",
            "qc_run_id": f"{run_id}::qc",
            "skill_id": "chart-qc",
            "capability_type": "chart_qc",
        }

    def _suppressed_finding(self, **overrides: Any) -> dict[str, Any]:
        finding: dict[str, Any] = {
            "finding_id": "f-er34",
            "finding_type": "issue",
            "risk_level": "medium",
            "_checkpoint_id": "ER-34",
            "_chart_document_id": "chart-doc-1",
            "_source_file_id": "source-file-1",
            "trigger_conditions": [{"checkpoint_id": "ER-34", "title": "ER-34 病理报告数量核查"}],
            "reasoning_path": "原始 ER-34 推理",
            "conclusion": "[issue] 原始 ER-34 结论",
            "recommendation": "原始 ER-34 建议",
            "confidence_score": 0.88,
            "status": "na",
            "verifier_status": "suppressed",
            "suppressed_reason": "er34_subtype_not_applicable",
            "_suppressed_by_rule_gate": True,
            "suppressed_by_rule_gate": True,
            "pre_suppress_finding_type": "issue",
            "suppressed_original_reasoning_path": "原始 ER-34 推理",
            "suppressed_original_conclusion": "[issue] 原始 ER-34 结论",
            "suppressed_original_recommendation": "原始 ER-34 建议",
            "evidence": [
                {
                    "source_file_id": "source-file-1",
                    "chart_document_id": "chart-doc-1",
                    "source_kind": "case",
                    "source_id": "case-doc-1",
                    "source_chunk_id": "chunk-1",
                    "page_no": 3,
                    "quote_text": "病理报告记录。",
                }
            ],
            "qc_finding_targets": [
                {
                    "chart_document_id": "chart-doc-1",
                    "source_file_id": "source-file-1",
                    "role": "primary",
                }
            ],
        }
        finding.update(overrides)
        return finding

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_synthetic_suppressed_finding_writes_canonical_qc_rows(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-s2")
        state = {
            "run_id": "run-s2",
            "findings": [self._suppressed_finding()],
            "aggregated_findings": [],
            "missing_facts_raw": {},
        }

        with self._rule_gate_env(True):
            self._workflow()._persist_findings(state)

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertTrue(any("INSERT INTO qc_run" in sql for sql in sqls))
        self.assertTrue(any("INSERT INTO qc_finding(" in sql for sql in sqls))
        self.assertTrue(any("INSERT INTO qc_evidence(" in sql for sql in sqls))
        self.assertTrue(any("INSERT INTO qc_finding_targets(" in sql for sql in sqls))
        qc_run_sql = next(sql for sql in sqls if "INSERT INTO qc_run" in sql)
        self.assertIn(
            "schema_version = COALESCE(qc_run.schema_version, EXCLUDED.schema_version)",
            qc_run_sql,
        )

        qc_finding_call = next(call for call in mock_execute.call_args_list if "INSERT INTO qc_finding(" in str(call.args[1]))
        params = qc_finding_call.args[2]
        self.assertEqual(params[0], "run-s2::f-er34")
        self.assertEqual(params[1], "run-s2::qc")
        self.assertEqual(params[2], "run-s2")
        self.assertEqual(params[3], "form_qc")
        self.assertIsNone(params[4])
        self.assertEqual(params[5], "ER-34")
        self.assertEqual(params[6], "ER-34 病理报告数量核查")
        self.assertEqual(params[9], "chart-doc-1")
        self.assertEqual(params[10], "chart-doc-1")
        self.assertEqual(params[12], "source-file-1")
        self.assertEqual(params[14], "medium")
        self.assertEqual(params[15], "na")
        self.assertEqual(params[16], "suppressed")
        self.assertEqual(params[17], "er34_subtype_not_applicable")
        self.assertEqual(params[22], "issue")
        self.assertTrue(params[26])
        self.assertTrue(json.loads(params[27])["suppressed_by_rule_gate"])

        qc_evidence_call = next(call for call in mock_execute.call_args_list if "INSERT INTO qc_evidence(" in str(call.args[1]))
        evidence_params = qc_evidence_call.args[2]
        self.assertEqual(evidence_params[0], "run-s2::f-er34::qcev::1")
        self.assertEqual(evidence_params[1], "run-s2::f-er34")
        self.assertEqual(evidence_params[2], "source-file-1")
        self.assertEqual(evidence_params[3], "chart-doc-1")
        self.assertEqual(evidence_params[5], "case")
        # D11 inserted source_parse_run_id before page_number; a non-KB
        # evidence anchors no parse run.
        self.assertIsNone(evidence_params[8])
        self.assertEqual(evidence_params[9], 3)
        self.assertEqual(evidence_params[10], "病理报告记录。")

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_canonical_delete_happens_before_reinsert_for_same_run_idempotency(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-idempotent")
        state = {
            "run_id": "run-idempotent",
            "findings": [self._suppressed_finding(finding_id="f-idempotent")],
            "aggregated_findings": [],
            "missing_facts_raw": {},
        }

        with self._rule_gate_env(True):
            self._workflow()._persist_findings(state)

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        delete_evidence_idx = next(i for i, sql in enumerate(sqls) if "DELETE FROM qc_evidence" in sql)
        delete_targets_idx = next(i for i, sql in enumerate(sqls) if "DELETE FROM qc_finding_targets" in sql)
        delete_finding_idx = next(i for i, sql in enumerate(sqls) if "DELETE FROM qc_finding WHERE review_run_id" in sql)
        insert_run_idx = next(i for i, sql in enumerate(sqls) if "INSERT INTO qc_run" in sql)
        insert_finding_idx = next(i for i, sql in enumerate(sqls) if "INSERT INTO qc_finding(" in sql)
        self.assertIn("suppressed_by_rule_gate = TRUE", sqls[delete_evidence_idx])
        self.assertIn("suppressed_by_rule_gate = TRUE", sqls[delete_targets_idx])
        self.assertIn("suppressed_by_rule_gate = TRUE", sqls[delete_finding_idx])
        self.assertLess(delete_evidence_idx, insert_run_idx)
        self.assertLess(delete_targets_idx, insert_run_idx)
        self.assertLess(delete_finding_idx, insert_finding_idx)

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_no_sentinel_does_not_insert_qc_finding_and_keeps_legacy_writes(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-legacy")
        state = {
            "run_id": "run-legacy",
            "findings": [
                {
                    "finding_id": "f-legacy",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "trigger_conditions": {"rule_id": "r1"},
                    "reasoning_path": "legacy reasoning",
                    "recommendation": "legacy recommendation",
                    "confidence_score": 0.9,
                    "blocked": False,
                    "evidence": [
                        {
                            "doc_title": "指南A",
                            "page_no": 1,
                            "quote_text": "quote",
                            "source_scope": "kb",
                            "source_kind": "kb",
                            "source_id": "doc-1",
                            "source_chunk_id": "chunk-1",
                            "retrieval_score": 0.8,
                        }
                    ],
                }
            ],
            "aggregated_findings": [{"finding_id": "f-legacy"}],
            "missing_facts_raw": {"items": []},
        }

        with self._rule_gate_env(False):
            self._workflow()._persist_findings(state)

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertFalse(any("DELETE FROM qc_evidence" in sql for sql in sqls))
        self.assertFalse(any("DELETE FROM qc_finding_targets" in sql for sql in sqls))
        self.assertFalse(any("DELETE FROM qc_finding WHERE review_run_id" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_finding(" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_evidence(" in sql for sql in sqls))
        self.assertTrue(any("DELETE FROM findings WHERE case_skill_run_id" in sql for sql in sqls))

        legacy_finding_call = next(call for call in mock_execute.call_args_list if "INSERT INTO findings(" in str(call.args[1]))
        legacy_params = legacy_finding_call.args[2]
        self.assertEqual(legacy_params[0], "run-legacy::f-legacy")
        self.assertEqual(legacy_params[1], "run-legacy")
        self.assertEqual(legacy_params[2], "issue")
        self.assertEqual(legacy_params[8], 0)

        legacy_evidence_call = next(call for call in mock_execute.call_args_list if "INSERT INTO evidence_links(" in str(call.args[1]))
        evidence_params = legacy_evidence_call.args[2]
        self.assertEqual(evidence_params[0], "run-legacy::f-legacy::1")
        self.assertEqual(evidence_params[1], "run-legacy::f-legacy")
        self.assertEqual(evidence_params[8:11], ("kb", "doc-1", "chunk-1"))

        aggregate_update_call = next(
            call for call in mock_execute.call_args_list
            if "UPDATE review_runs SET aggregated_findings_json" in str(call.args[1])
        )
        self.assertEqual(json.loads(aggregate_update_call.args[2][0]), [{"finding_id": "f-legacy"}])

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_table_cell_evidence_persists_provenance_json(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-table")
        state = {
            "run_id": "run-table",
            "findings": [
                {
                    "finding_id": "f-cell",
                    "finding_type": "issue",
                    "trigger_conditions": [],
                    "evidence": [
                        {
                            "source_scope": "case",
                            "source_kind": "table_cell",
                            "source_id": "file-1:U2hlZXQx:C2",
                            "quote_text": "奥美拉唑",
                            "provenance": {
                                "row_idx": 2,
                                "sheet_name": "Sheet1",
                                "col_letter": "C",
                                "raw_value": "奥美拉唑",
                                "evidence_subtype": "primary",
                            },
                        }
                    ],
                }
            ],
            "aggregated_findings": [],
            "missing_facts_raw": {},
        }

        with self._rule_gate_env(False):
            self._workflow()._persist_findings(state)

        evidence_call = next(call for call in mock_execute.call_args_list if "INSERT INTO evidence_links(" in str(call.args[1]))
        params = evidence_call.args[2]
        self.assertEqual(params[8], "table_cell")
        self.assertEqual(params[9], "file-1:U2hlZXQx:C2")
        # evidence_links gained source_parse_run_id before provenance_json.
        self.assertEqual(json.loads(params[18])["raw_value"], "奥美拉唑")

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_persists_aggregated_findings_when_raw_findings_are_empty(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-agg-only")
        state = {
            "run_id": "run-agg-only",
            "findings": [],
            "aggregated_findings": [
                {
                    "finding_id": "f-agg",
                    "finding_type": "insufficient",
                    "risk_level": "low",
                    "trigger_conditions": ["mock fallback"],
                    "reasoning_path": "aggregated reasoning",
                    "recommendation": "补充证据后复核",
                    "confidence_score": 0.0,
                    "evidence": [],
                }
            ],
            "missing_facts_raw": {},
        }

        with self._rule_gate_env(False):
            self._workflow()._persist_findings(state)

        legacy_finding_call = next(call for call in mock_execute.call_args_list if "INSERT INTO findings(" in str(call.args[1]))
        legacy_params = legacy_finding_call.args[2]
        self.assertEqual(legacy_params[0], "run-agg-only::f-agg")
        self.assertEqual(legacy_params[2], "insufficient")
        self.assertEqual(legacy_params[12], "needs_evidence")

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_multi_skill_finding_ids_are_namespaced_by_case_skill_run(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = {
            "case_skill_run_id": "run-multi::skill-b::attempt-1",
            "qc_run_id": "run-multi::skill-b::attempt-1",
            "skill_id": "skill-b",
            "capability_type": "pharma_analysis",
        }
        state = {
            "run_id": "run-multi",
            "current_case_skill_run_id": "run-multi::skill-b::attempt-1",
            "findings": [
                {
                    "finding_id": "finding_0_0",
                    "finding_type": "insufficient",
                    "risk_level": "low",
                    "trigger_conditions": ["mock fallback"],
                    "reasoning_path": "reasoning",
                    "recommendation": "补充证据后复核",
                    "confidence_score": 0.0,
                    "evidence": [],
                }
            ],
            "aggregated_findings": [],
            "missing_facts_raw": {},
        }

        with self._rule_gate_env(False):
            self._workflow()._persist_findings(state)

        insert_call = next(call for call in mock_execute.call_args_list if "INSERT INTO findings(" in str(call.args[1]))
        self.assertEqual(insert_call.args[2][0], "run-multi::skill-b::attempt-1::finding_0_0")

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_blocked_skill_without_outputs_does_not_clear_prior_rows(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-blocked-empty")
        state = {
            "run_id": "run-blocked-empty",
            "findings": [],
            "aggregated_findings": [],
            "missing_facts_raw": {},
            "flags": {"blocked": True},
            "errors": [{"node": "load_skill_version", "message": "blocked"}],
        }

        with self._rule_gate_env(False):
            self._workflow()._persist_findings(state)

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertFalse(any("DELETE FROM findings WHERE case_skill_run_id" in sql for sql in sqls))
        self.assertFalse(any("DELETE FROM evidence_links WHERE finding_id IN" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO findings(" in sql for sql in sqls))

    @patch("app.skill_runtime.artifacts.persist_platform_document_outputs")
    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_artifact_only_skill_does_not_clear_finding_rows(
        self,
        mock_execute,
        mock_fetch_one,
        mock_persist_artifacts,
    ) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-artifact-only")
        state = {
            "run_id": "run-artifact-only",
            "findings": [],
            "aggregated_findings": [],
            "missing_facts_raw": {},
            "flags": {"blocked": False},
            "platform_document_outputs": [
                {
                    "unit_name": "教育卡",
                    "unit_type": "education",
                    "output": {"title": "患者用药教育", "body": "mock"},
                }
            ],
        }

        with self._rule_gate_env(False):
            self._workflow()._persist_findings(state)

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertFalse(any("DELETE FROM findings WHERE case_skill_run_id" in sql for sql in sqls))
        self.assertFalse(any("DELETE FROM evidence_links WHERE finding_id IN" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO findings(" in sql for sql in sqls))
        mock_persist_artifacts.assert_called_once()

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_flag_false_does_not_delete_or_insert_rule_gate_qc_rows(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-flag-false")
        state = {
            "run_id": "run-flag-false",
            "findings": [self._suppressed_finding()],
            "aggregated_findings": [{"finding_id": "f-er34"}],
            "missing_facts_raw": {},
        }

        with self._rule_gate_env(False):
            self._workflow()._persist_findings(state)

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertFalse(any("DELETE FROM qc_evidence" in sql for sql in sqls))
        self.assertFalse(any("DELETE FROM qc_finding_targets" in sql for sql in sqls))
        self.assertFalse(any("DELETE FROM qc_finding WHERE review_run_id" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_run" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_finding(" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_evidence(" in sql for sql in sqls))
        self.assertTrue(any("INSERT INTO findings(" in sql for sql in sqls))
        self.assertTrue(any("UPDATE review_runs SET aggregated_findings_json" in sql for sql in sqls))

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_flag_true_with_zero_suppressed_clears_prior_rule_gate_qc_rows(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-zero-suppressed")
        state = {
            "run_id": "run-zero-suppressed",
            "findings": [
                {
                    "finding_id": "f-pathology",
                    "finding_type": "issue",
                    "risk_level": "medium",
                    "_checkpoint_id": "ER-34",
                    "trigger_conditions": [{"checkpoint_id": "ER-34"}],
                    "reasoning_path": "pathology pass-through",
                    "recommendation": "keep visible",
                    "evidence": [],
                }
            ],
            "aggregated_findings": [],
            "missing_facts_raw": {},
        }

        with self._rule_gate_env(True):
            self._workflow()._persist_findings(state)

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertTrue(any("DELETE FROM qc_evidence" in sql for sql in sqls))
        self.assertTrue(any("DELETE FROM qc_finding_targets" in sql for sql in sqls))
        self.assertTrue(any("DELETE FROM qc_finding WHERE review_run_id" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_run" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_finding(" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_evidence(" in sql for sql in sqls))
        mock_fetch_one.assert_called()

    @patch("app.graph.workflow.fetch_one")
    @patch("app.graph.workflow.execute")
    def test_s2_sql_does_not_introduce_forbidden_canonical_paths(self, mock_execute, mock_fetch_one) -> None:
        mock_fetch_one.return_value = self._existing_case_skill_run("run-forbidden")
        state = {
            "run_id": "run-forbidden",
            "findings": [self._suppressed_finding()],
            "aggregated_findings": [],
            "missing_facts_raw": {},
        }

        with self._rule_gate_env(True):
            self._workflow()._persist_findings(state)

        emitted_sql = "\n".join(str(call.args[1]) for call in mock_execute.call_args_list)
        self.assertNotIn("qc_suppressed_log", emitted_sql)
        self.assertNotIn("suppressed_findings", emitted_sql)


if __name__ == "__main__":
    unittest.main()
