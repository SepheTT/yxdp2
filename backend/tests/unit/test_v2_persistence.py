from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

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
                object(),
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

    def test_non_insufficient_finding_without_evidence_marked_needs_evidence(self) -> None:
        """Evidence invariant: a non-insufficient_info finding with no evidence
        must NOT be persisted as 'anchored'. The unified UI filter excludes
        evidence_status='blocked'; here we use 'needs_evidence' for the
        non-blocked-but-unanchored case so the UI flag-out path can still see
        these audit rows.
        """
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                object(),
                self._state([
                    {"finding_id": "f-2", "finding_type": "issue", "title": "Y"}
                ]),
            )
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        self.assertEqual(len(finding_inserts), 1)
        self.assertEqual(finding_inserts[0].args[2][12], "needs_evidence")

    def test_explicit_blocked_flag_persists_blocked_status(self) -> None:
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                object(),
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
                object(),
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
                object(),
                self._state([{"finding_id": "f-5", "finding_type": "issue"}]),
            )
        sql_calls = [call.args[1] for call in mock_execute.call_args_list]
        # First two calls must be the DELETEs scoped to this case_skill_run
        self.assertIn("DELETE FROM evidence_links", sql_calls[0])
        self.assertIn("DELETE FROM findings", sql_calls[1])

    def test_missing_current_case_skill_run_raises(self) -> None:
        from app.skills_runtime import v2_persistence

        with self.assertRaises(RuntimeError):
            v2_persistence.persist_v2_findings(object(), {"run_id": "rr-1", "findings": []})

    def test_finding_id_is_namespaced_to_case_skill_run(self) -> None:
        from app.skills_runtime import v2_persistence

        with patch.object(v2_persistence, "execute") as mock_execute, \
             patch.object(v2_persistence, "utc_now_iso", return_value="2026-04-27T00:00:00Z"):
            v2_persistence.persist_v2_findings(
                object(),
                self._state([{"finding_id": "raw-id", "finding_type": "issue"}]),
            )
        finding_inserts = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO findings" in call.args[1]
        ]
        self.assertEqual(finding_inserts[0].args[2][0], "csr-1::raw-id")


if __name__ == "__main__":
    unittest.main()
