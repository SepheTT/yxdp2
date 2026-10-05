from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class PersistV2FindingsTests(unittest.TestCase):
    def _state(self, findings):
        return {
            "run_id": "rr-1",
            "current_case_skill_run": {
                "case_skill_run_id": "csr-1",
                "skill_id": "sk-1",
                "capability_type": "pharma_analysis",
            },
            "current_case_skill_run_id": "csr-1",
            "current_capability_type": "pharma_analysis",
            "findings": findings,
        }

    def test_finding_with_evidence_is_anchored(self) -> None:
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            written = v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([
                    {
                        "finding_id": "f-1",
                        "finding_type": "issue",
                        "title": "X",
                        "evidence": [
                            {
                                "doc_title": "doc",
                                "page_no": 2,
                                "source_kind": "kb",
                                "source_id": "doc-1",
                                "quote_text": "evidence",
                            }
                        ],
                    }
                ]),
            )
        self.assertEqual(written, 1)
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        evidence_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO evidence_links" in call.args[1]
        ]
        self.assertEqual(len(finding_inserts), 1)
        self.assertEqual(len(evidence_inserts), 1)
        # evidence_status is at column index 12 in the INSERT tuple
        self.assertEqual(finding_inserts[0].args[2][12], "anchored")

    def test_non_insufficient_finding_without_evidence_is_blocked(self) -> None:
        """Evidence invariant (AGENTS.md): non-insufficient_info finding without
        evidence MUST be persisted with blocked=1 and evidence_status='blocked'.

        V1 enforces this upstream in the bind_evidence graph node; V2 pipelines
        may omit bind_evidence, so persist_v2_findings applies the same rule
        as defense-in-depth so the read filter (evidence_status<>'blocked')
        actually hides black-box conclusions.
        """
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([
                    {"finding_id": "f-2", "finding_type": "issue", "title": "Y"}
                ]),
            )
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        self.assertEqual(len(finding_inserts), 1)
        params = finding_inserts[0].args[2]
        # blocked column is at index 8
        self.assertEqual(params[8], 1, "non-insufficient finding w/o evidence must be blocked=1")
        # evidence_status column is at index 12
        self.assertEqual(params[12], "blocked")

    def test_empty_evidence_dict_does_not_count_as_anchored(self) -> None:
        """A finding with evidence=[{}] (no source_id, no page_no, no scope) is
        not anchorable and must be persisted as blocked, not anchored."""
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([
                    {"finding_id": "f-empty", "finding_type": "issue", "evidence": [{}]}
                ]),
            )
        params = next(
            call.args[2] for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        )
        self.assertEqual(params[8], 1)
        self.assertEqual(params[12], "blocked")

    def test_evidence_without_source_scope_does_not_count_as_anchored(self) -> None:
        """is_valid_evidence_item filters out evidence without a normalized
        source_scope. Such evidence must not flip the finding to anchored."""
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([
                    {
                        "finding_id": "f-noscope",
                        "finding_type": "issue",
                        "evidence": [{"page_no": 1}],
                    }
                ]),
            )
        params = next(
            call.args[2] for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        )
        # No source_scope / source_kind => is_valid_evidence_item returns False
        # => has_anchorable returns False => blocked
        self.assertEqual(params[8], 1)
        self.assertEqual(params[12], "blocked")

    def test_invalid_evidence_rows_skipped_at_insert(self) -> None:
        """Even when a finding has at least one anchored evidence (so the
        finding ends up evidence_status='anchored'), placeholder evidence
        items in the same list must NOT be written to evidence_links — they
        would skew A/B counts and clutter reviewer UI."""
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([
                    {
                        "finding_id": "f-mixed",
                        "finding_type": "issue",
                        "evidence": [
                            {
                                "doc_title": "doc",
                                "page_no": 5,
                                "source_kind": "kb",
                                "source_id": "doc-1",
                                "quote_text": "valid evidence",
                            },
                            {},  # empty placeholder must be skipped
                            {"page_no": 7},  # no source_scope/kind -> invalid
                        ],
                    }
                ]),
            )
        evidence_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO evidence_links" in call.args[1]
        ]
        # only the one valid evidence row should be written
        self.assertEqual(len(evidence_inserts), 1)
        # finding evidence_status should be 'anchored' since one valid item exists
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        self.assertEqual(finding_inserts[0].args[2][12], "anchored")

    def test_observation_unanchored_is_not_blocked(self) -> None:
        """ai_observation findings without evidence are intentionally surfaced as
        observation_unanchored (not blocked) so reviewers can still see them."""
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([
                    {
                        "finding_id": "f-obs",
                        "finding_type": "observation",
                        "source": "ai_observation",
                    }
                ]),
            )
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        params = finding_inserts[0].args[2]
        self.assertEqual(params[8], 0)
        self.assertEqual(params[12], "observation_unanchored")

    def test_explicit_blocked_flag_persists_blocked_status(self) -> None:
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([
                    {"finding_id": "f-3", "finding_type": "issue", "blocked": True}
                ]),
            )
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        self.assertEqual(finding_inserts[0].args[2][12], "blocked")

    def test_insufficient_info_without_evidence_marked_needs_evidence(self) -> None:
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([
                    {"finding_id": "f-4", "finding_type": "insufficient_info"}
                ]),
            )
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        self.assertEqual(finding_inserts[0].args[2][12], "needs_evidence")

    def test_idempotent_clear_before_insert(self) -> None:
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([{"finding_id": "f-5", "finding_type": "issue"}]),
            )
        sql_calls = [call.args[1] for call in mock_execute.call_args_list]
        # First two calls must be the DELETEs scoped to this case_skill_run
        self.assertIn("DELETE FROM evidence_links", sql_calls[0])
        self.assertIn("DELETE FROM findings", sql_calls[1])

    def test_missing_current_case_skill_run_raises(self) -> None:
        from app.skills_runtime import v2_persistence

        with self.assertRaises(RuntimeError):
            v2_persistence.persist_v2_findings(MagicMock(), {"run_id": "rr-1", "findings": []})

    def test_finding_id_is_namespaced_to_case_skill_run(self) -> None:
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                MagicMock(),
                self._state([{"finding_id": "raw-id", "finding_type": "issue"}]),
            )
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        self.assertEqual(finding_inserts[0].args[2][0], "csr-1::raw-id")

    def test_chart_qc_findings_project_to_qc_tables_and_primary_manifest(self) -> None:
        from app.skills_runtime import v2_persistence

        state = {
            "run_id": "rr-chart",
            "current_case_skill_run": {
                "case_skill_run_id": "csr-chart",
                "skill_id": "sk-chart",
                "capability_type": "chart_qc",
            },
            "current_case_skill_run_id": "csr-chart",
            "current_capability_type": "chart_qc",
            "findings": [
                {
                    "finding_id": "f-chart",
                    "finding_type": "issue",
                    "rule_id": "CQ-1",
                    "title": "病历记录不完整",
                    "risk_level": "medium",
                    "reasoning_path": "缺少关键记录",
                    "recommendation": "补充记录",
                    "confidence_score": 0.82,
                    "evidence": [
                        {
                            "source_scope": "case",
                            "source_kind": "chart_section",
                            "source_id": "case-doc-1",
                            "source_chunk_id": "chunk-1",
                            "source_file_id": "sf-1",
                            "chart_document_id": "cdoc-1",
                            "chart_section_id": "csec-1",
                            "page_no": 4,
                            "quote_text": "病历原文",
                        }
                    ],
                }
            ],
        }

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"), \
             patch.object(v2_persistence, "_maybe_persist_rule_gate_qc_rows"):
            v2_persistence.persist_v2_findings(MagicMock(), state)

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertTrue(any("DELETE FROM qc_projection_manifest" in sql for sql in sqls))
        self.assertTrue(any("INSERT INTO qc_finding(" in sql for sql in sqls))
        self.assertTrue(any("INSERT INTO qc_evidence(" in sql for sql in sqls))
        self.assertTrue(any("INSERT INTO qc_finding_targets(" in sql for sql in sqls))
        self.assertTrue(any("INSERT INTO qc_projection_manifest(" in sql for sql in sqls))

        qc_finding_params = next(
            call.args[2] for call in mock_execute.call_args_list
            if "INSERT INTO qc_finding(" in str(call.args[1])
        )
        self.assertEqual(qc_finding_params[0], "csr-chart::f-chart")
        self.assertEqual(qc_finding_params[1], "csr-chart")
        self.assertEqual(qc_finding_params[2], "rr-chart")
        self.assertEqual(qc_finding_params[5], "CQ-1")
        self.assertEqual(qc_finding_params[10], "cdoc-1")
        self.assertEqual(qc_finding_params[11], "csec-1")
        self.assertEqual(qc_finding_params[12], "sf-1")
        self.assertEqual(qc_finding_params[15], "fail")
        self.assertFalse(qc_finding_params[26])
        payload = json.loads(qc_finding_params[27])
        self.assertEqual(payload["_v2_projection_source"], "generic_findings")
        self.assertEqual(payload["_generic_finding_id"], "csr-chart::f-chart")

        qc_evidence_params = next(
            call.args[2] for call in mock_execute.call_args_list
            if "INSERT INTO qc_evidence(" in str(call.args[1])
        )
        self.assertEqual(qc_evidence_params[0], "csr-chart::f-chart::qcev::1")
        self.assertEqual(qc_evidence_params[2], "sf-1")
        self.assertEqual(qc_evidence_params[3], "cdoc-1")
        self.assertEqual(qc_evidence_params[4], "csec-1")
        # D11 inserted source_parse_run_id at index 8, before page_number.
        self.assertIsNone(qc_evidence_params[8])
        self.assertEqual(qc_evidence_params[9], 4)

        manifest_params = next(
            call.args[2] for call in mock_execute.call_args_list
            if "INSERT INTO qc_projection_manifest(" in str(call.args[1])
        )
        self.assertEqual(manifest_params[0], "rr-chart")
        self.assertEqual(manifest_params[1], "primary")
        self.assertEqual(manifest_params[2], "csr-chart")
        self.assertEqual(json.loads(manifest_params[3]), ["csr-chart::f-chart"])
        self.assertEqual(json.loads(manifest_params[4]), ["csr-chart::f-chart::qcev::1"])


class RuleGateDelegationTests(unittest.TestCase):
    """V1's rule_gate qc_finding side effects must still fire under V2 when
    chart_qc_rule_gate_v2 + legacy compiler are enabled."""

    def test_rule_gate_helper_invoked_with_persisted_findings(self) -> None:
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute"), \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"), \
             patch.object(v2_persistence, "_maybe_persist_rule_gate_qc_rows") as mock_rule_gate:
            v2_persistence.persist_v2_findings(
                MagicMock(),
                {
                    "run_id": "rr-1",
                    "current_case_skill_run": {
                        "case_skill_run_id": "csr-1",
                        "skill_id": "sk-chart",
                        "capability_type": "chart_qc",
                    },
                    "current_case_skill_run_id": "csr-1",
                    "current_capability_type": "chart_qc",
                    "findings": [
                        {
                            "finding_id": "rg1",
                            "finding_type": "issue",
                            "evidence": [
                                {
                                    "doc_title": "doc",
                                    "page_no": 2,
                                    "source_kind": "kb",
                                    "source_id": "doc-1",
                                    "quote_text": "ok",
                                }
                            ],
                        }
                    ],
                },
            )
        mock_rule_gate.assert_called_once()
        # the helper must receive the (item, finding_id) tuples, not the raw findings list
        passed_findings = mock_rule_gate.call_args.args[2]
        self.assertEqual(len(passed_findings), 1)
        self.assertEqual(passed_findings[0][1], "csr-1::rg1")

    def test_rule_gate_helper_invoked_with_empty_findings(self) -> None:
        """V1's _persist_rule_gate_qc_rows performs DELETE on stale
        suppressed_by_rule_gate rows even when there are zero new findings.
        A V2 retry that produces zero findings must still trigger the
        cleanup; otherwise stale qc_finding rows persist forever.
        """
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute"), \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"), \
             patch.object(v2_persistence, "_maybe_persist_rule_gate_qc_rows") as mock_rule_gate:
            v2_persistence.persist_v2_findings(
                MagicMock(),
                {
                    "run_id": "rr-1",
                    "current_case_skill_run": {
                        "case_skill_run_id": "csr-1",
                        "skill_id": "sk-chart",
                        "capability_type": "chart_qc",
                    },
                    "current_case_skill_run_id": "csr-1",
                    "current_capability_type": "chart_qc",
                    "findings": [],
                },
            )
        mock_rule_gate.assert_called_once()
        passed_findings = mock_rule_gate.call_args.args[2]
        self.assertEqual(passed_findings, [])


if __name__ == "__main__":
    unittest.main()
