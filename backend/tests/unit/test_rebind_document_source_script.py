from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services import document_ingest_contract as contract


SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "rebind-document-source.py"
SPEC = importlib.util.spec_from_file_location("rebind_document_source_script", SCRIPT_PATH)
assert SPEC and SPEC.loader
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)


def _request_row() -> dict:
    reconciliation = {
        "status": "rebound",
        "document_id": "workbench-1",
        "old_source_document_id": "old-doc",
        "new_source_document_id": "new-doc",
        "old_file_id": "old-file",
        "new_file_id": "new-file",
        "source_file_sha256": "sha256:same",
    }
    activated = contract.stage_receipt(
        stage=contract.STAGE_ACTIVATED,
        request_id="request-1",
        lease_owner_token="token-1",
        lease_epoch=1,
        inputs={"parse_run_id": "parse-1"},
        outputs={"document_knowledge_reconciliation": reconciliation},
        completed_at="2026-08-14T00:00:00Z",
    )
    return {
        "request_id": "request-1",
        "request_status": contract.REQUEST_SUCCESS,
        "stage_receipts_json": json.dumps({contract.STAGE_ACTIVATED: activated}),
    }


class RebindDocumentSourceScriptTests(unittest.TestCase):
    def test_default_mode_is_read_only_and_exact_receipt_driven(self) -> None:
        conn = MagicMock()
        with patch.object(
            script,
            "fetch_one",
            side_effect=[_request_row(), {"source_document_id": "new-doc"}],
        ), patch.object(script, "rebind_source_document") as rebind:
            result = script.reverse_rebind(
                conn,
                ingest_request_id="request-1",
                apply=False,
            )

        self.assertEqual("dry_run", result["mode"])
        self.assertEqual("ready", result["status"])
        self.assertEqual("new-doc", result["from_source_document_id"])
        self.assertEqual("old-doc", result["to_source_document_id"])
        rebind.assert_not_called()
        conn.commit.assert_not_called()

    def test_apply_uses_shared_cas_and_commits_only_on_success(self) -> None:
        conn = MagicMock()
        with patch.object(
            script,
            "fetch_one",
            side_effect=[_request_row(), {"source_document_id": "new-doc"}],
        ), patch.object(script, "rebind_source_document", return_value=True) as rebind:
            result = script.reverse_rebind(
                conn,
                ingest_request_id="request-1",
                apply=True,
            )

        self.assertEqual("reversed", result["status"])
        rebind.assert_called_once_with(
            conn,
            document_id="workbench-1",
            expected_source_document_id="new-doc",
            new_source_document_id="old-doc",
        )
        conn.commit.assert_called_once_with()

    def test_binding_drift_refuses_before_cas(self) -> None:
        conn = MagicMock()
        with patch.object(
            script,
            "fetch_one",
            side_effect=[_request_row(), {"source_document_id": "third-doc"}],
        ), patch.object(script, "rebind_source_document") as rebind:
            with self.assertRaisesRegex(ValueError, "current_binding_drifted"):
                script.reverse_rebind(
                    conn,
                    ingest_request_id="request-1",
                    apply=True,
                )
        rebind.assert_not_called()


if __name__ == "__main__":
    unittest.main()
