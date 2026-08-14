"""Resolver contract for 资料库文件 → 文档知识 relationships.

The resolver must keep two different things apart:

* an **exact** ``file_id → document_id`` relationship, proven either by a
  ``document_parse_runs`` row or by a run manifest that binds this exact file to
  a document (this is the only evidence available before a parse row exists), and
* a **content identity candidate**, which only proves that some document was
  registered under the same ``owner + source_authority + logical_source_key``.

Treating the second as the first is what would let a byte-identical second file
silently open — or overwrite — a document it does not belong to.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services import document_distillation_workspace_service as workspace

_WORKBENCH = Path("/unused-workbench")


def _document(
    document_id,
    *,
    owner_user_id="owner-1",
    source_authority="his",
    logical_source_key="source-file:sha-1",
    status="active",
):
    return {
        "document_id": document_id,
        "title": f"title of {document_id}",
        "owner_user_id": owner_user_id,
        "source_authority": source_authority,
        "logical_source_key": logical_source_key,
        "status": status,
    }


def _fake_db(*, parse_rows=None, documents=None, file_row=None, canonical_bindings=None):
    """Dispatch by SQL shape instead of call order, so tests stay readable."""
    parse_rows = parse_rows or []
    documents = documents or []
    canonical_bindings = canonical_bindings or []
    file_row = file_row if file_row is not None else {"file_sha256": "sha-1"}
    by_id = {str(row["document_id"]): row for row in documents}

    def fetch_all(_conn, sql, params=()):
        if "document_parse_runs" in sql and "document_id=%s" in sql:
            return [
                {"parse_run_id": f"parse-of-{row['document_id']}"}
                for row in parse_rows
                if str(row["document_id"]) == str(params[0])
            ]
        if "document_parse_runs" in sql:
            return [
                {"document_id": row["document_id"]}
                for row in parse_rows
                if str(row["source_file_id"]) == str(params[0])
            ]
        if "kb_documents" in sql and "source_document_id" in sql:
            return [
                {"document_id": row["document_id"]}
                for row in canonical_bindings
                if str(row.get("source_file_id", row.get("file_id"))) == str(params[0])
            ]
        if "distilled_documents" in sql:
            owner, logical_key = params[0], params[1]
            return [
                row
                for row in documents
                if row["owner_user_id"] == owner
                and row["logical_source_key"] == logical_key
                and row["status"] == "active"
            ]
        raise AssertionError(f"unexpected fetch_all: {sql}")

    def fetch_one(_conn, sql, params=()):
        if "FROM files" in sql:
            return file_row
        if "distilled_documents" in sql:
            return by_id.get(str(params[0]))
        raise AssertionError(f"unexpected fetch_one: {sql}")

    return fetch_all, fetch_one


class ResolveDocumentKnowledgeForFileTests(unittest.TestCase):
    def test_file_with_no_binding_and_no_candidate_is_unlinked(self) -> None:
        fetch_all, fetch_one = _fake_db()
        with patch.object(workspace, "_scan_runs", return_value=[]), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one):
            result = workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

        self.assertEqual("unlinked", result["relationship_status"])
        self.assertIsNone(result["document_id"])
        self.assertIsNone(result["run_id"])
        self.assertEqual(0, result["exact_document_count"])
        self.assertEqual(0, result["hash_candidate_count"])


    def test_targeted_derivation_manifest_is_not_a_source_binding(self) -> None:
        """Derivation runs work *over* an established source; they never establish
        which file a document's source came from."""
        runs = [
            {
                "run_id": "derive-1",
                "document_id": "doc-1",
                "source_file_id": "file-1",
                "run_kind": "targeted_derivation",
                "updated_at": "2026-07-25",
            }
        ]
        fetch_all, fetch_one = _fake_db()
        with patch.object(workspace, "_scan_runs", return_value=runs), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one):
            result = workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

        self.assertEqual(0, result["exact_document_count"])
        self.assertEqual("unlinked", result["relationship_status"])

    def test_legacy_manifest_without_run_kind_still_binds_exactly(self) -> None:
        """Regression guard. ``run_kind`` only entered manifests in f71504ed; every
        run written before it reads back as ``legacy_full``. Requiring
        ``run_kind == 'source_ingest'`` would silently drop every pre-existing
        binding and re-create documents that already exist."""
        runs = [
            {
                "run_id": "distill-legacy",
                "document_id": "doc-1",
                "source_file_id": "file-1",
                "run_kind": "legacy_full",
                "updated_at": "2026-07-15",
            }
        ]
        fetch_all, fetch_one = _fake_db()
        with patch.object(workspace, "_scan_runs", return_value=runs), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one):
            result = workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

        self.assertEqual(1, result["exact_document_count"])


    def test_exact_binding_with_usable_source_is_ready(self) -> None:
        fetch_all, fetch_one = _fake_db(
            parse_rows=[{"source_file_id": "file-1", "document_id": "doc-1"}],
            documents=[_document("doc-1")],
        )
        with patch.object(workspace, "_scan_runs", return_value=[]), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one), patch.object(
            workspace,
            "resolve_current_source_run",
            return_value={"source_run_id": "run-1", "source_chunk_count": 12},
        ):
            result = workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

        self.assertEqual("ready", result["relationship_status"])
        self.assertEqual("doc-1", result["document_id"])
        self.assertEqual(1, result["exact_document_count"])

    def test_canonical_source_binding_with_usable_source_is_ready(self) -> None:
        """Canonical KB ownership is exact even though its parse row has no
        legacy workbench ``document_id``."""
        fetch_all, fetch_one = _fake_db(
            canonical_bindings=[{"file_id": "file-1", "document_id": "doc-1"}],
            documents=[_document("doc-1")],
        )
        with patch.object(workspace, "_scan_runs", return_value=[]), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one), patch.object(
            workspace,
            "resolve_current_source_run",
            return_value={
                "source_document_id": "kb-1",
                "parse_run_id": "parse-1",
                "canonical_source_ready": True,
                "source_chunk_count": 12,
            },
        ):
            result = workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

        self.assertEqual("ready", result["relationship_status"])
        self.assertEqual("doc-1", result["document_id"])
        self.assertEqual(1, result["exact_document_count"])

    def test_parse_row_pointing_at_another_owner_fails_closed(self) -> None:
        """A parse row alone is not authority to open a document: the document row
        decides who owns it."""
        fetch_all, fetch_one = _fake_db(
            parse_rows=[{"source_file_id": "file-1", "document_id": "doc-1"}],
            documents=[_document("doc-1", owner_user_id="someone-else")],
        )
        with patch.object(workspace, "_scan_runs", return_value=[]), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one):
            result = workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

        self.assertEqual("ambiguous", result["relationship_status"])
        self.assertIsNone(result["document_id"])

    def test_file_bound_to_two_active_documents_fails_closed(self) -> None:
        fetch_all, fetch_one = _fake_db(
            parse_rows=[
                {"source_file_id": "file-1", "document_id": "doc-1"},
                {"source_file_id": "file-1", "document_id": "doc-2"},
            ],
            documents=[_document("doc-1"), _document("doc-2")],
        )
        with patch.object(workspace, "_scan_runs", return_value=[]), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one):
            result = workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

        self.assertEqual("ambiguous", result["relationship_status"])
        self.assertIsNone(result["document_id"])
        self.assertEqual(2, result["exact_document_count"])


    def _resolve_with_run(self, *, run_state, run_stage="prepared"):
        runs = [
            {
                "run_id": "run-1",
                "document_id": "doc-1",
                "source_file_id": "file-1",
                "run_kind": "source_ingest",
                "stage": run_stage,
                "updated_at": "2026-07-25",
            }
        ]
        fetch_all, fetch_one = _fake_db(documents=[_document("doc-1")])
        with patch.object(workspace, "_scan_runs", return_value=runs), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one), patch.object(
            workspace,
            "resolve_current_source_run",
            side_effect=ValueError("source_run_not_ready"),
        ), patch.object(
            workspace, "redacted_status", return_value=run_state
        ):
            return workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

    def test_prepared_run_without_job_is_recoverable(self) -> None:
        """The document row is committed before the job is enqueued, so a
        committed document with a job-less prepared run is the normal shape of a
        crashed/failed enqueue — it must offer recovery, not look finished."""
        result = self._resolve_with_run(
            run_state={
                "stage": "prepared",
                "status": "prepared",
                "job_id": "",
                "retryable": False,
            }
        )

        self.assertEqual("recoverable_run", result["relationship_status"])
        self.assertEqual("doc-1", result["document_id"])
        self.assertEqual("run-1", result["run_id"])

    def test_enqueue_unknown_run_projects_as_recoverable_enqueue_unknown(self) -> None:
        """An unproven enqueue must reach the user as its own recoverable state.

        Folding it into `terminal_not_recoverable` would hide the only endpoint
        that can safely re-check the preserved job id; calling it
        `retryable_failed` would invite a rival attempt for a job that may well
        be alive.
        """
        result = self._resolve_with_run(
            run_stage="enqueue_unknown",
            run_state={
                "stage": "enqueue_unknown",
                "status": "failed",
                "job_id": "document-distillation:local-aaaa:run-1:2",
                "error_code": "enqueue_unknown",
                "retryable": True,
            },
        )

        self.assertEqual("recoverable_run", result["relationship_status"])
        self.assertEqual("enqueue_unknown", result["run_state"])
        self.assertEqual("run-1", result["run_id"])

    def test_retryable_failed_run_is_recoverable(self) -> None:
        result = self._resolve_with_run(
            run_stage="failed",
            run_state={
                "stage": "failed",
                "status": "failed",
                "job_id": "",
                "error_code": "job_enqueue_conflict",
                "retryable": True,
            },
        )

        self.assertEqual("recoverable_run", result["relationship_status"])
        self.assertEqual("run-1", result["run_id"])

    def test_persisted_queued_state_is_not_reported_as_active_without_job_proof(
        self,
    ) -> None:
        """`stage=queued` in the state file only records intent. Claiming the work
        is still running without asking ARQ is exactly how a dead run becomes a
        dead end with no recovery action."""
        result = self._resolve_with_run(
            run_stage="queued",
            run_state={
                "stage": "queued",
                "status": "queued",
                "job_id": "document-distillation:run-1:1",
                "retryable": False,
            },
        )

        self.assertNotEqual("active_run", result["relationship_status"])
        self.assertEqual("recoverable_run", result["relationship_status"])
        self.assertEqual("needs_verification", result["run_state"])


    def test_exact_binding_without_usable_source_or_run_artifacts_is_recoverable(
        self,
    ) -> None:
        """A parse row proves the binding but carries no run artifacts. If that
        parse failed (or indexed nothing) and the run directory is gone, the
        document still exists and still belongs to this file — reporting
        `unlinked` would offer "建立文档知识" for a document already in the DB."""
        fetch_all, fetch_one = _fake_db(
            parse_rows=[{"source_file_id": "file-1", "document_id": "doc-1"}],
            documents=[_document("doc-1")],
        )
        with patch.object(workspace, "_scan_runs", return_value=[]), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one), patch.object(
            workspace,
            "resolve_current_source_run",
            side_effect=ValueError("source_run_not_ready"),
        ):
            result = workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

        self.assertEqual("recoverable_run", result["relationship_status"])
        self.assertEqual("doc-1", result["document_id"])
        self.assertIsNone(result["run_id"])
        self.assertEqual("no_run_artifact", result["run_state"])

    def test_terminally_failed_run_is_never_reported_as_unlinked(self) -> None:
        """A blocked run still means the document exists and this file owns it.
        Reporting `unlinked` would offer "建立文档知识" and push the user into
        re-creating a document they already have."""
        result = self._resolve_with_run(
            run_stage="blocked",
            run_state={
                "stage": "blocked",
                "status": "blocked",
                "job_id": "",
                "error_code": "source_clearance_blocked",
                "retryable": False,
            },
        )

        self.assertNotEqual("unlinked", result["relationship_status"])
        self.assertEqual("doc-1", result["document_id"])
        self.assertEqual("run-1", result["run_id"])
        self.assertEqual("terminal_not_recoverable", result["run_state"])


class ManifestIdentityDriftTests(unittest.TestCase):
    """The manifest and the document row must agree on who this source is.

    A manifest that claims a different authority or a different logical source key
    than the document it points at means the two records have diverged. Opening or
    re-enqueuing on top of that would let a drifted manifest quietly re-point an
    existing document's source.
    """

    def _resolve(self, run_overrides):
        runs = [
            {
                "run_id": "run-1",
                "document_id": "doc-1",
                "source_file_id": "file-1",
                "run_kind": "source_ingest",
                "source_authority": "his",
                "logical_source_key": "source-file:sha-1",
                "stage": "prepared",
                "updated_at": "2026-07-25",
                **run_overrides,
            }
        ]
        fetch_all, fetch_one = _fake_db(documents=[_document("doc-1")])
        with patch.object(workspace, "_scan_runs", return_value=runs), patch.object(
            workspace, "fetch_all", side_effect=fetch_all
        ), patch.object(workspace, "fetch_one", side_effect=fetch_one), patch.object(
            workspace,
            "resolve_current_source_run",
            return_value={"source_run_id": "run-1", "source_chunk_count": 5},
        ), patch.object(
            workspace, "redacted_status", return_value={"stage": "prepared", "job_id": ""}
        ):
            return workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority="his",
            )

    def test_matching_identity_still_resolves(self) -> None:
        result = self._resolve({})
        self.assertEqual("ready", result["relationship_status"])
        self.assertEqual("doc-1", result["document_id"])

    def test_authority_drift_fails_closed(self) -> None:
        result = self._resolve({"source_authority": "another-hospital"})
        self.assertEqual("ambiguous", result["relationship_status"])
        self.assertIsNone(result["document_id"])
        self.assertEqual("binding_drift", result["run_state"])

    def test_logical_source_key_drift_fails_closed(self) -> None:
        result = self._resolve({"logical_source_key": "source-file:some-other-hash"})
        self.assertEqual("ambiguous", result["relationship_status"])
        self.assertIsNone(result["document_id"])
        self.assertEqual("binding_drift", result["run_state"])


class ReadRunIdentityTests(unittest.TestCase):
    def test_read_run_exposes_governance_logical_source_key(self) -> None:
        """The drift check above is only real if the scanner actually surfaces the
        manifest's governance identity. Built through the real writer so the test
        cannot pass against a hand-made manifest the code never produces."""
        import tempfile
        from pathlib import Path as _Path

        from app.services.document_distillation_pipeline import (
            bind_document_governance,
            create_run_manifest,
        )

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = _Path(tmp) / "distill-x"
            create_run_manifest(
                run_dir,
                file_row={
                    "file_id": "file-1",
                    "original_name": "guideline.pdf",
                    "file_sha256": "sha-1",
                },
                source_title="t",
                source_doc_type="guideline",
                source_authority="his",
                source_clearance="local_only",
                phi_attestation=False,
                parse_strategy="fast",
                ocr_transmission_authorized=False,
                model_transmission_authorized=False,
                model_id="",
                created_by="tester",
                run_kind="source_ingest",
            )
            bind_document_governance(
                run_dir,
                document_id="doc-1",
                logical_source_key="source-file:sha-1",
                parent_version_id=None,
            )
            row = workspace._read_run(run_dir)  # noqa: SLF001 - scanner contract

        self.assertEqual("doc-1", row["document_id"])
        self.assertEqual("source-file:sha-1", row["logical_source_key"])
        self.assertEqual("his", row["source_authority"])
        self.assertEqual("source_ingest", row["run_kind"])


class ContentIdentityCandidateTests(unittest.TestCase):
    """A matching content hash is a lead, never a relationship."""

    def _resolve(self, *, documents, parse_rows=None, runs=None, source_authority):
        fetch_all, fetch_one = _fake_db(
            parse_rows=parse_rows or [], documents=documents
        )
        with patch.object(
            workspace, "_scan_runs", return_value=runs or []
        ), patch.object(workspace, "fetch_all", side_effect=fetch_all), patch.object(
            workspace, "fetch_one", side_effect=fetch_one
        ), patch.object(
            workspace,
            "resolve_current_source_run",
            side_effect=ValueError("source_run_not_ready"),
        ):
            return workspace.resolve_document_knowledge_for_file(
                MagicMock(),
                _WORKBENCH,
                file_id="file-1",
                owner_user_id="owner-1",
                source_authority=source_authority,
            )

    def test_readonly_lookup_without_authority_cannot_claim_a_relationship(self) -> None:
        """`/references` has no intake form to read an authority from, so it can
        never prove identity — it must say "needs checking", not "open it"."""
        result = self._resolve(documents=[_document("doc-1")], source_authority=None)

        self.assertEqual("identity_unproven", result["relationship_status"])
        self.assertIsNone(result["document_id"])
        self.assertEqual(0, result["exact_document_count"])
        self.assertEqual(1, result["hash_candidate_count"])

    def test_unique_identity_without_any_exact_binding_is_orphan(self) -> None:
        """Committed document, no parse row, no manifest: the run artifacts were
        lost after the transaction committed. Recovery belongs on this document."""
        result = self._resolve(documents=[_document("doc-1")], source_authority="his")

        self.assertEqual("identity_only_orphan", result["relationship_status"])
        self.assertEqual("doc-1", result["document_id"])

    def test_identity_already_owned_by_another_file_is_unproven(self) -> None:
        """Same bytes, different file row, and the document already has a real
        source binding — reusing it here would silently re-point the document."""
        result = self._resolve(
            documents=[_document("doc-1")],
            parse_rows=[{"source_file_id": "other-file", "document_id": "doc-1"}],
            source_authority="his",
        )

        self.assertEqual("identity_unproven", result["relationship_status"])
        self.assertIsNone(result["document_id"])

    def test_same_hash_under_a_different_authority_is_never_reused(self) -> None:
        result = self._resolve(
            documents=[_document("doc-1", source_authority="another-hospital")],
            source_authority="his",
        )

        self.assertEqual("identity_unproven", result["relationship_status"])
        self.assertIsNone(result["document_id"])

    def test_orphan_recovery_is_refused_when_a_rival_authority_shares_the_hash(
        self,
    ) -> None:
        result = self._resolve(
            documents=[
                _document("doc-1"),
                _document("doc-2", source_authority="another-hospital"),
            ],
            source_authority="his",
        )

        self.assertEqual("identity_unproven", result["relationship_status"])
        self.assertEqual(2, result["hash_candidate_count"])


if __name__ == "__main__":
    unittest.main()
