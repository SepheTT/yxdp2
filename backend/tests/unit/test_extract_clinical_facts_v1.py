from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.case_structured_facts_service import persist_case_structured_facts_snapshot




class TestCaseStructuredFactsSnapshotService(unittest.TestCase):
    def test_ready_snapshot_upserts_and_clears_error(self) -> None:
        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        with (
            patch(
                "app.services.case_structured_facts_service.fetch_one",
                return_value=None,
            ),
            patch(
                "app.services.case_structured_facts_service.execute",
                side_effect=_record_execute,
            ),
        ):
            persist_case_structured_facts_snapshot(
                object(),
                case_id="case-1",
                case_version=1,
                run_id="run-1",
                patient_facts={"schema_version": "patient_facts_v1"},
                clinical_facts={"clinical_typing": {}, "missing_critical_info": []},
                structured_status="ready",
                error_text="",
            )

        self.assertEqual(len(executed), 2)
        self.assertIn("INSERT INTO case_structured_facts", executed[0][0])
        self.assertIn("UPDATE review_cases SET last_structured_at = %s, last_ingest_error_text = NULL", executed[1][0])

    def test_failed_snapshot_does_not_overwrite_existing_ready(self) -> None:
        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        with (
            patch(
                "app.services.case_structured_facts_service.fetch_one",
                return_value={"case_id": "case-1", "case_version": 1, "structured_status": "ready"},
            ),
            patch(
                "app.services.case_structured_facts_service.execute",
                side_effect=_record_execute,
            ),
        ):
            persist_case_structured_facts_snapshot(
                object(),
                case_id="case-1",
                case_version=2,
                run_id="run-2",
                patient_facts={"schema_version": "patient_facts_v1"},
                clinical_facts={"clinical_typing": {}, "missing_critical_info": []},
                structured_status="failed",
                error_text="clinical facts failed",
            )

        self.assertEqual(len(executed), 1)
        self.assertNotIn("INSERT INTO case_structured_facts", executed[0][0])
        self.assertIn("UPDATE review_cases SET last_ingest_error_text = %s", executed[0][0])
