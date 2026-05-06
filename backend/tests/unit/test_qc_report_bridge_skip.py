from __future__ import annotations

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from app.graph.workflow import ReviewWorkflow


class TestQcReportBridgeSkip(unittest.TestCase):
    @contextmanager
    def _env(self, compiler: str):
        from app.core.config import get_settings

        with patch.dict(
            os.environ,
            {
                "JWT_SECRET": "test-secret",
                "CHART_QC_RULE_GATE_V2": "true",
                "CHART_QC_COMPILER": compiler,
            },
            clear=True,
        ):
            get_settings.cache_clear()
            try:
                yield
            finally:
                get_settings.cache_clear()

    def _workflow(self) -> ReviewWorkflow:
        return ReviewWorkflow(conn=object())

    def _state(self) -> dict:
        return {
            "run_id": "rr-bridge",
            "findings": [
                {
                    "finding_id": "f-er34",
                    "finding_type": "issue",
                    "_checkpoint_id": "ER-34",
                    "_chart_document_id": "doc-1",
                    "_source_file_id": "sf-1",
                    "_suppressed_by_rule_gate": True,
                    "suppressed_by_rule_gate": True,
                    "suppressed_reason": "er34_subtype_not_applicable",
                    "evidence": [],
                }
            ],
            "aggregated_findings": [],
            "missing_facts_raw": {},
        }

    @patch("app.graph.workflow.fetch_one", return_value=None)
    @patch("app.graph.workflow.execute")
    def test_legacy_compiler_preserves_rule_gate_bridge(self, mock_execute, _mock_fetch_one) -> None:
        with self._env("legacy"):
            self._workflow()._persist_findings(self._state())

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertTrue(any("INSERT INTO qc_finding(" in sql for sql in sqls))
        self.assertTrue(any("DELETE FROM qc_finding WHERE review_run_id" in sql for sql in sqls))

    @patch("app.graph.workflow.fetch_one", return_value=None)
    @patch("app.graph.workflow.execute")
    def test_new_shadow_skips_bridge_but_keeps_legacy_persistence(self, mock_execute, _mock_fetch_one) -> None:
        with self._env("new_shadow"):
            self._workflow()._persist_findings(self._state())

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertTrue(any("INSERT INTO findings(" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_finding(" in sql for sql in sqls))
        self.assertFalse(any("DELETE FROM qc_finding WHERE review_run_id" in sql for sql in sqls))

    @patch("app.graph.workflow.fetch_one", return_value=None)
    @patch("app.graph.workflow.execute")
    def test_new_primary_skips_rule_gate_bridge(self, mock_execute, _mock_fetch_one) -> None:
        with self._env("new_primary"):
            self._workflow()._persist_findings(self._state())

        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertTrue(any("INSERT INTO findings(" in sql for sql in sqls))
        self.assertFalse(any("INSERT INTO qc_finding(" in sql for sql in sqls))
        self.assertFalse(any("DELETE FROM qc_finding WHERE review_run_id" in sql for sql in sqls))


if __name__ == "__main__":
    unittest.main()
