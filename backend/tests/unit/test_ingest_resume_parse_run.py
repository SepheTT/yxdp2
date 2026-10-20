"""A recovered ingest request resumes the parse run its killed attempt created."""
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services import canonical_ingest_service as canonical
from app.services import document_ingest_contract as contract

POLICY = {"external_transmission_authorized": True}
IDENTITY = {"source_file_sha256": "sha256:file", "effective_parse_strategy": "pymupdf", "parse_policy_snapshot": POLICY}


def _resolve(earlier_run):
    def fetch_one(_conn, sql, _params=()):
        return earlier_run if "origin_ingest_request_id" in sql else None

    executed = []
    with patch.object(canonical, "fetch_one", side_effect=fetch_one), patch.object(
        canonical, "execute", side_effect=lambda _c, sql, params=(): executed.append((" ".join(sql.split()), params))
    ), patch.object(canonical.contract, "new_parse_run_id", return_value="prun-new"), patch.object(
        canonical.requests, "record_incremental_request_identity"
    ) as pin, patch.object(canonical, "_parse_source", side_effect=RuntimeError("parse_started")) as parse:
        try:
            canonical._resolve_parse_run(
                MagicMock(),
                claimed={"request_id": "req-1", "created_by": "startup_repair"},
                document={"doc_id": "doc-1", "active_parse_run_id": None, "source_file_id": "file-1",
                          "file_sha256": "sha256:file", "owner_user_id": "u-1"},
                operation=contract.OPERATION_ENSURE,
                identity_hash=contract.parse_input_identity_hash(**IDENTITY),
                parse_fact_identity_hash=contract.parse_fact_identity_hash(**IDENTITY),
                resolved_policy={"snapshot": POLICY, "effective_strategy": "pymupdf"},
                source_path=Path("/tmp/source.pdf"),
                owner_token="owner-1",
                lease_epoch=2,
                write_token="pwt-1",
                heartbeat=MagicMock(),
            )
        except RuntimeError as exc:
            if str(exc) != "parse_started":
                raise
    return executed, pin, parse


class ResumeParseRunTests(unittest.TestCase):
    def test_first_attempt_creates_its_parse_run(self):
        executed, pin, parse = _resolve(None)
        self.assertEqual(sum("INSERT INTO document_parse_runs" in sql for sql, _ in executed), 1)
        self.assertEqual(pin.call_args.kwargs["target_parse_run_id"], "prun-new")
        parse.assert_called_once()

    def test_recovered_request_resumes_its_unfinished_parse_run(self):
        executed, pin, parse = _resolve({"parse_run_id": "prun-killed", "parse_status": "queued"})
        self.assertFalse(any("INSERT INTO document_parse_runs" in sql for sql, _ in executed))
        self.assertEqual(pin.call_args.kwargs["target_parse_run_id"], "prun-killed")
        self.assertIn(("prun-killed", "doc-1"), [params for sql, params in executed if "latest_parse_run_id" in sql])
        parse.assert_called_once()

    def test_a_finished_run_of_the_same_request_is_not_parsed_again(self):
        with self.assertRaises(canonical.CanonicalIngestError) as raised:
            _resolve({"parse_run_id": "prun-done", "parse_status": "success"})
        self.assertEqual(raised.exception.code, "request_parse_run_already_finished")


if __name__ == "__main__":
    unittest.main()
