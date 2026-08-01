"""Contract for document-scoped 原文 run recovery.

``resolve_document_source_recovery`` answers "may this document's own 原文 run
be re-enqueued?" from a ``document_id`` alone. A client-supplied run id or a
matching ``file_sha256`` must never be treated as proof: a byte-identical
sibling upload under another owner/authority is a different document, and
inheriting its run is exactly the failure mode the exact-binding check exists
to refuse.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import ANY, AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.v1 import document_distillation as api
from app.schemas.auth import CurrentUser
from app.services import document_distillation_workspace_service as workspace

_WORKBENCH = Path("/unused-workbench")


def _document(
    document_id="doc-1",
    *,
    owner_user_id="owner-1",
    source_authority="his",
    logical_source_key="source-file:sha-1",
    status="active",
):
    return {
        "document_id": document_id,
        "owner_user_id": owner_user_id,
        "source_authority": source_authority,
        "logical_source_key": logical_source_key,
        "status": status,
    }


def _file_row(
    file_id="file-1", *, owner_user_id="owner-1", lifecycle_status="active"
):
    return {
        "file_id": file_id,
        "owner_user_id": owner_user_id,
        "lifecycle_status": lifecycle_status,
    }


def _run(**overrides):
    run = {
        "run_id": "run-1",
        "document_id": "doc-1",
        "source_file_id": "file-1",
        "run_kind": "source_ingest",
        "source_authority": "his",
        "logical_source_key": "source-file:sha-1",
        "updated_at": "2026-07-25",
    }
    run.update(overrides)
    return run


def _fake_db(*, documents=None, file_rows=None, parse_bindings=None):
    """Dispatch by SQL shape, mirroring the resolver's own queries."""
    documents = documents or []
    file_rows = file_rows or []
    parse_bindings = parse_bindings or {}
    docs_by_id = {str(row["document_id"]): row for row in documents}
    files_by_id = {str(row["file_id"]): row for row in file_rows}

    def fetch_one(_conn, sql, params=()):
        if "distilled_documents" in sql:
            return docs_by_id.get(str(params[0]))
        if "FROM files" in sql:
            return files_by_id.get(str(params[0]))
        raise AssertionError(f"unexpected fetch_one: {sql}")

    def fetch_all(_conn, sql, params=()):
        if "document_parse_runs" in sql:
            bound = parse_bindings.get(str(params[0]), [])
            return [{"source_file_id": file_id} for file_id in bound]
        raise AssertionError(f"unexpected fetch_all: {sql}")

    return fetch_all, fetch_one


class ResolveDocumentSourceRecoveryTests(unittest.TestCase):
    def _resolve(
        self,
        *,
        documents=None,
        file_rows=None,
        runs=None,
        parse_bindings=None,
        current_source_effect=ValueError("source_run_not_ready"),
        run_state=None,
        document_id="doc-1",
    ):
        fetch_all, fetch_one = _fake_db(
            documents=documents, file_rows=file_rows, parse_bindings=parse_bindings
        )
        with patch.object(
            workspace, "fetch_one", side_effect=fetch_one
        ), patch.object(workspace, "fetch_all", side_effect=fetch_all), patch.object(
            workspace,
            "resolve_current_source_run",
            side_effect=current_source_effect,
        ), patch.object(
            workspace, "redacted_status", return_value=run_state or {}
        ):
            return workspace.resolve_document_source_recovery(
                MagicMock(), _WORKBENCH, document_id, runs=runs or []
            )

    def test_exact_binding_with_a_recoverable_run_is_retryable(self) -> None:
        result = self._resolve(
            documents=[_document()],
            file_rows=[_file_row()],
            runs=[_run()],
            run_state={"stage": "prepared", "job_id": ""},
        )

        self.assertTrue(result["retryable"])
        self.assertEqual("run-1", result["run_id"])
        self.assertEqual("recoverable_source_run", result["reason"])
        self.assertEqual("prepared_no_job", result["run_state"])

    def test_same_hash_sibling_under_another_owner_fails_closed(self) -> None:
        """The manifest names this document, but the file it points at belongs to
        someone else. Reusing it would let one owner's re-enqueue drive another
        owner's file through OCR."""
        result = self._resolve(
            documents=[_document(owner_user_id="owner-1")],
            file_rows=[_file_row(owner_user_id="someone-else")],
            runs=[_run()],
        )

        self.assertFalse(result["retryable"])
        self.assertEqual("source_file_owner_mismatch", result["reason"])

    def test_authority_drift_between_manifest_and_document_fails_closed(self) -> None:
        result = self._resolve(
            documents=[_document(source_authority="his")],
            file_rows=[_file_row()],
            runs=[_run(source_authority="another-hospital")],
        )

        self.assertFalse(result["retryable"])
        self.assertEqual("binding_drift", result["reason"])

    def test_logical_source_key_drift_fails_closed(self) -> None:
        result = self._resolve(
            documents=[_document(logical_source_key="source-file:sha-1")],
            file_rows=[_file_row()],
            runs=[_run(logical_source_key="source-file:some-other-hash")],
        )

        self.assertFalse(result["retryable"])
        self.assertEqual("binding_drift", result["reason"])

    def test_parse_row_bound_to_a_different_file_fails_closed(self) -> None:
        """The database's own binding record disagrees with the manifest — the
        manifest is not the source of truth it claims to be."""
        result = self._resolve(
            documents=[_document()],
            file_rows=[_file_row()],
            runs=[_run()],
            parse_bindings={"doc-1": ["some-other-file"]},
        )

        self.assertFalse(result["retryable"])
        self.assertEqual("binding_drift", result["reason"])

    def test_no_exact_source_run_is_not_retryable(self) -> None:
        result = self._resolve(documents=[_document()], file_rows=[_file_row()], runs=[])

        self.assertFalse(result["retryable"])
        self.assertIsNone(result["run_id"])
        self.assertEqual("no_exact_source_run", result["reason"])

    def test_targeted_derivation_manifest_is_never_a_source_run(self) -> None:
        result = self._resolve(
            documents=[_document()],
            file_rows=[_file_row()],
            runs=[_run(run_kind="targeted_derivation")],
        )

        self.assertFalse(result["retryable"])
        self.assertEqual("no_exact_source_run", result["reason"])

    def test_enqueue_unknown_is_recoverable_not_terminal(self) -> None:
        """An enqueue whose outcome Redis could neither confirm nor deny.

        Projecting it as terminal would strand the run: nothing is executing it,
        yet the only endpoint that can safely re-check its preserved job id would
        be hidden from the user.
        """
        result = self._resolve(
            documents=[_document()],
            file_rows=[_file_row()],
            runs=[_run()],
            run_state={
                "stage": "enqueue_unknown",
                "job_id": "document-distillation:local-aaaa:run-1:2",
                "retryable": True,
            },
        )

        self.assertTrue(result["retryable"])
        self.assertEqual("enqueue_unknown", result["run_state"])
        self.assertEqual("recoverable_source_run", result["reason"])

    def test_terminal_run_is_not_retryable(self) -> None:
        result = self._resolve(
            documents=[_document()],
            file_rows=[_file_row()],
            runs=[_run()],
            run_state={"stage": "blocked", "retryable": False},
        )

        self.assertFalse(result["retryable"])
        self.assertEqual("terminal_not_recoverable", result["reason"])
        self.assertEqual("run-1", result["run_id"])

    def test_current_source_already_available_is_not_retryable(self) -> None:
        """An existing, readable current source is `/source-index/retry`'s job,
        never this endpoint's — re-ingesting here would throw away a good
        parse."""
        result = self._resolve(
            documents=[_document()],
            file_rows=[_file_row()],
            runs=[_run()],
            current_source_effect=None,
        )

        self.assertFalse(result["retryable"])
        self.assertEqual("current_source_available", result["reason"])

    def test_current_source_with_empty_index_is_index_unavailable_not_available(
        self,
    ) -> None:
        """A current source with zero indexed chunks is not answerable, so it
        must not be reported as `current_source_available` — that text would
        wrongly tell the caller there is already usable 原文 when there is
        none to read. `/source-index/retry` is still the right recovery, never
        another OCR pass."""
        with patch.object(
            workspace,
            "fetch_one",
            side_effect=_fake_db(documents=[_document()], file_rows=[_file_row()])[1],
        ), patch.object(
            workspace,
            "fetch_all",
            side_effect=_fake_db(documents=[_document()], file_rows=[_file_row()])[0],
        ), patch.object(
            workspace,
            "resolve_current_source_run",
            return_value={"source_chunk_count": 0, "canonical_source_ready": False},
        ):
            result = workspace.resolve_document_source_recovery(
                MagicMock(), _WORKBENCH, "doc-1", runs=[_run()]
            )

        self.assertFalse(result["retryable"])
        self.assertEqual("document_source_index_unavailable", result["reason"])

    def test_document_not_found(self) -> None:
        result = self._resolve(documents=[], file_rows=[], runs=[])

        self.assertFalse(result["retryable"])
        self.assertEqual("distilled_document_not_found", result["reason"])

    def test_inactive_document_is_not_retryable(self) -> None:
        result = self._resolve(
            documents=[_document(status="archived")], file_rows=[_file_row()], runs=[]
        )

        self.assertFalse(result["retryable"])
        self.assertEqual("distilled_document_inactive", result["reason"])


class SourceReadinessProjectionTests(unittest.TestCase):
    """The single-document workspace projection must reuse the same exact-
    recovery check the retry endpoint enforces, and must never let an empty
    原文 index masquerade as a retryable source run."""

    def test_index_empty_current_source_projects_index_retry_not_source_retry(
        self,
    ) -> None:
        with patch.object(
            workspace, "resolve_document_source_recovery", return_value={"retryable": True}
        ) as recovery:
            projection = workspace._source_readiness_projection(  # noqa: SLF001
                MagicMock(),
                _WORKBENCH,
                "doc-1",
                document=_document(),
                current_source={"source_chunk_count": 0, "canonical_source_ready": False},
                runs=[],
            )

        recovery.assert_not_called()
        self.assertEqual("unavailable", projection["source_readiness"])
        self.assertEqual("document_source_index_unavailable", projection["source_reason"])
        self.assertFalse(projection["source_run_retryable"])

    def test_answerable_current_source_is_ready_without_consulting_recovery(self) -> None:
        with patch.object(
            workspace, "resolve_document_source_recovery", return_value={"retryable": True}
        ) as recovery:
            projection = workspace._source_readiness_projection(  # noqa: SLF001
                MagicMock(),
                _WORKBENCH,
                "doc-1",
                document=_document(),
                current_source={"source_chunk_count": 5, "canonical_source_ready": False},
                runs=[],
            )

        recovery.assert_not_called()
        self.assertEqual("ready", projection["source_readiness"])
        self.assertFalse(projection["source_run_retryable"])

    def test_no_current_source_defers_retryability_to_the_shared_resolver(self) -> None:
        with patch.object(
            workspace,
            "resolve_document_source_recovery",
            return_value={"retryable": True, "run_id": "run-1"},
        ) as recovery:
            projection = workspace._source_readiness_projection(  # noqa: SLF001
                MagicMock(),
                _WORKBENCH,
                "doc-1",
                document=_document(),
                current_source=None,
                runs=[_run()],
            )

        recovery.assert_called_once()
        self.assertEqual("unavailable", projection["source_readiness"])
        self.assertEqual("source_run_not_ready", projection["source_reason"])
        self.assertTrue(projection["source_run_retryable"])

    def test_no_current_source_projects_false_when_the_resolver_says_not_retryable(
        self,
    ) -> None:
        """A `retryable: False` verdict from the shared resolver must reach the
        page as `source_run_retryable: False`, not be lost or defaulted to
        True — the frontend's not-ready contract has no other source of truth
        for whether a retry action may be offered."""
        with patch.object(
            workspace,
            "resolve_document_source_recovery",
            return_value={"retryable": False, "run_id": None},
        ) as recovery:
            projection = workspace._source_readiness_projection(  # noqa: SLF001
                MagicMock(),
                _WORKBENCH,
                "doc-1",
                document=_document(),
                current_source=None,
                runs=[_run()],
            )

        recovery.assert_called_once()
        self.assertEqual("unavailable", projection["source_readiness"])
        self.assertEqual("source_run_not_ready", projection["source_reason"])
        self.assertFalse(projection["source_run_retryable"])


def _admin_user() -> CurrentUser:
    return CurrentUser(
        user_id="admin-test",
        role="admin",
        display_name="Admin",
        auth_method="test",
        access_profile="standard",
        is_clinical_reviewer=True,
    )


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = _admin_user
    return TestClient(app, raise_server_exceptions=False)


class RetryDocumentSourceRunEndpointTests(unittest.TestCase):
    def _post(self, *, recovery, enqueue=None, enqueue_effect=None):
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        enqueue = enqueue or AsyncMock(return_value={"stage": "queued", "job_id": "job-1"})
        if enqueue_effect is not None:
            enqueue = AsyncMock(side_effect=enqueue_effect)
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api, "resolve_document_source_recovery", return_value=recovery
        ), patch.object(api, "enqueue_document_distillation", enqueue) as enqueue_mock:
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/source-run/retry"
            )
        self.conn = conn
        self.enqueue_mock = enqueue_mock
        return response

    def test_already_available_current_source_is_409_without_enqueue(self) -> None:
        response = self._post(
            recovery={
                "document_id": "doc-1",
                "retryable": False,
                "run_id": None,
                "reason": "current_source_available",
                "run_state": None,
            }
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("document_source_already_available", response.text)
        self.enqueue_mock.assert_not_awaited()

    def test_index_unavailable_current_source_is_409_with_index_unavailable_message(
        self,
    ) -> None:
        """A current source whose index is empty must be reported as
        `document_source_index_unavailable`, not the "already available" text
        — that text would wrongly claim there is already answerable 原文."""
        response = self._post(
            recovery={
                "document_id": "doc-1",
                "retryable": False,
                "run_id": None,
                "reason": "document_source_index_unavailable",
                "run_state": None,
            }
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("document_source_index_unavailable", response.text)
        self.assertNotIn("document_source_already_available", response.text)
        self.enqueue_mock.assert_not_awaited()

    def test_no_recoverable_run_is_409_without_enqueue(self) -> None:
        response = self._post(
            recovery={
                "document_id": "doc-1",
                "retryable": False,
                "run_id": None,
                "reason": "no_exact_source_run",
                "run_state": None,
            }
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("document_source_run_not_retryable", response.text)
        self.enqueue_mock.assert_not_awaited()

    def test_terminal_run_is_409_without_enqueue(self) -> None:
        response = self._post(
            recovery={
                "document_id": "doc-1",
                "retryable": False,
                "run_id": "run-1",
                "reason": "terminal_not_recoverable",
                "run_state": None,
            }
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("document_source_run_not_retryable", response.text)
        self.enqueue_mock.assert_not_awaited()

    def test_document_not_found_is_404_without_enqueue(self) -> None:
        response = self._post(
            recovery={
                "document_id": "doc-1",
                "retryable": False,
                "run_id": None,
                "reason": "distilled_document_not_found",
                "run_state": None,
            }
        )

        self.assertEqual(404, response.status_code, response.text)
        self.enqueue_mock.assert_not_awaited()

    def test_retryable_run_calls_enqueue_only_with_the_resolver_run_id(self) -> None:
        response = self._post(
            recovery={
                "document_id": "doc-1",
                "retryable": True,
                "run_id": "run-resolved",
                "reason": "recoverable_source_run",
                "run_state": "retryable_failed",
            }
        )

        self.assertEqual(200, response.status_code, response.text)
        self.enqueue_mock.assert_awaited_once_with("run-resolved", retry=True)

    def test_enqueue_failure_is_503_and_never_reported_as_queued(self) -> None:
        response = self._post(
            recovery={
                "document_id": "doc-1",
                "retryable": True,
                "run_id": "run-resolved",
                "reason": "recoverable_source_run",
                "run_state": "retryable_failed",
            },
            enqueue_effect=RuntimeError("redis unreachable"),
        )

        self.assertEqual(503, response.status_code, response.text)
        self.assertIn("document_source_run_status_unavailable", response.text)

    def test_resolver_runs_read_only_and_endpoint_rolls_back_before_enqueue(self) -> None:
        self._post(
            recovery={
                "document_id": "doc-1",
                "retryable": True,
                "run_id": "run-resolved",
                "reason": "recoverable_source_run",
                "run_state": "retryable_failed",
            }
        )

        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
