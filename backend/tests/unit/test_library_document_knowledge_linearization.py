"""The files row lock is the linearization boundary for 建立文档知识.

Two admins (or one impatient admin double-clicking) can hit
``POST /library-files/{file_id}/intake`` for the same file at the same moment.
Nothing in the UI can prevent that, so the database must: the intake transaction
takes ``SELECT ... FOR UPDATE`` on the exact files row *before* resolving the
relationship, which forces the second request to observe the first one's
committed document instead of creating a rival one.

These tests use two real PostgreSQL connections and an explicit barrier — a
`sleep` would only prove the test machine was slow, not that a lock was held.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services.document_distillation_lifecycle_service import create_document
from app.services.document_distillation_pipeline import (
    bind_document_governance,
    create_run_manifest,
)
from app.services.document_distillation_workspace_service import (
    resolve_document_knowledge_for_file,
)


class LibraryDocumentKnowledgeLinearizationTest(unittest.TestCase):
    OWNER = "library-doc-knowledge-linearization"
    AUTHORITY = "linearization-authority"

    def setUp(self) -> None:
        self.token = uuid.uuid4().hex
        self.file_id = f"file-lin-{self.token}"
        self.file_hash = f"sha256:lin-{self.token}"
        self._workbench = tempfile.TemporaryDirectory()
        self.workbench_root = Path(self._workbench.name)
        with get_conn() as conn:
            execute(
                conn,
                """INSERT INTO files(
                     file_id,original_name,stored_path,storage_backend,storage_key,
                     storage_status,file_sha256,file_size_bytes,uploaded_by,created_at,
                     visibility_scope,owner_user_id,source_channel,lifecycle_status)
                   VALUES(%s,%s,%s,'local',%s,'available',%s,10,%s,%s,
                     'user',%s,'library_upload','active')""",
                (
                    self.file_id,
                    "guideline.pdf",
                    f"/tmp/{self.file_id}.pdf",
                    f"tests/{self.file_id}.pdf",
                    self.file_hash,
                    self.OWNER,
                    utc_now_iso(),
                    self.OWNER,
                ),
            )
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            execute(
                conn,
                "DELETE FROM distilled_documents WHERE owner_user_id=%s",
                (self.OWNER,),
            )
            execute(conn, "DELETE FROM files WHERE file_id=%s", (self.file_id,))
            conn.commit()
        self._workbench.cleanup()

    # ─── helpers ─────────────────────────────────────────────────────

    def _create_source_ingest(self, row: dict[str, Any], document: dict[str, Any]) -> None:
        """Write the run artifacts exactly as the endpoint does.

        Creating the manifest is what makes the *second* contender observe an
        exact binding, so a test that skips it can never prove that only one
        source-ingest exists.
        """
        run_id = f"distill-lin-{uuid.uuid4().hex[:10]}"
        run_dir = self.workbench_root / run_id
        create_run_manifest(
            run_dir,
            file_row=row,
            source_title="并发建立文档知识",
            source_doc_type="guideline",
            source_authority=self.AUTHORITY,
            source_clearance="local_only",
            phi_attestation=False,
            parse_strategy="fast",
            ocr_transmission_authorized=False,
            model_transmission_authorized=False,
            model_id="",
            created_by=self.OWNER,
            run_kind="source_ingest",
        )
        bind_document_governance(
            run_dir,
            document_id=str(document["document_id"]),
            logical_source_key=str(document["logical_source_key"]),
            parent_version_id=None,
        )

    def _intake_transaction_body(self, conn: Any) -> tuple[str, str | None]:
        """Mirror of the intake endpoint's transactional section, including the
        run artifacts it writes before committing."""
        row = fetch_one(
            conn, "SELECT * FROM files WHERE file_id=%s FOR UPDATE", (self.file_id,)
        )
        assert row is not None
        knowledge = resolve_document_knowledge_for_file(
            conn,
            self.workbench_root,
            file_id=self.file_id,
            owner_user_id=self.OWNER,
            source_authority=self.AUTHORITY,
        )
        status = str(knowledge["relationship_status"])
        if status == "unlinked":
            document = create_document(
                conn,
                title="并发建立文档知识",
                owner_user_id=self.OWNER,
                source_authority=self.AUTHORITY,
                logical_source_key=f"source-file:{self.file_hash}",
            )
            self._create_source_ingest(row, document)
            return "created", str(document["document_id"])
        if status == "identity_only_orphan":
            document = fetch_one(
                conn,
                "SELECT * FROM distilled_documents WHERE document_id=%s",
                (knowledge["document_id"],),
            )
            assert document is not None
            self._create_source_ingest(row, document)
            return "recovered", str(document["document_id"])
        return status, knowledge.get("document_id")

    def _source_ingest_runs(self) -> list[str]:
        """Run directories whose manifest binds this exact file to a document."""
        found: list[str] = []
        for run_dir in sorted(self.workbench_root.iterdir()):
            manifest_path = run_dir / "source_manifest.json"
            if not manifest_path.is_file():
                continue
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            governance = manifest.get("document_governance") or {}
            if (
                str(manifest.get("source_file_id") or "") == self.file_id
                and manifest.get("run_kind") == "source_ingest"
                and governance.get("document_id")
            ):
                found.append(run_dir.name)
        return found

    def _assert_backend_waiting_for_lock(self, backend_pid: int) -> None:
        with get_conn() as observer:
            for _ in range(5000):
                row = fetch_one(
                    observer,
                    "SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s",
                    (backend_pid,),
                )
                if str((row or {}).get("wait_event_type") or "") == "Lock":
                    return
            self.fail(f"backend {backend_pid} never blocked on the files row lock")

    def _documents(self) -> list[dict[str, Any]]:
        with get_conn() as conn:
            return fetch_all(
                conn,
                "SELECT * FROM distilled_documents WHERE owner_user_id=%s",
                (self.OWNER,),
            )

    def _run_contending_pair(self) -> dict[str, Any]:
        first_holds_lock = threading.Event()
        release_first = threading.Event()
        second_started = threading.Event()
        shared: dict[str, Any] = {}
        errors: list[BaseException] = []

        def first() -> None:
            try:
                with get_conn() as conn:
                    shared["first"] = self._intake_transaction_body(conn)
                    first_holds_lock.set()
                    self.assertTrue(release_first.wait(10))
                    conn.commit()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
                first_holds_lock.set()
                release_first.set()

        def second() -> None:
            try:
                self.assertTrue(first_holds_lock.wait(10))
                with get_conn() as conn:
                    shared["second_pid"] = int(
                        fetch_one(conn, "SELECT pg_backend_pid() AS pid")["pid"]
                    )
                    second_started.set()
                    shared["second"] = self._intake_transaction_body(conn)
                    conn.commit()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
                second_started.set()

        first_thread = threading.Thread(target=first)
        second_thread = threading.Thread(target=second)
        first_thread.start()
        second_thread.start()

        self.assertTrue(second_started.wait(10))
        # Explicit proof that the second request is parked on the row lock rather
        # than racing ahead — this is the barrier, not a timing guess.
        self._assert_backend_waiting_for_lock(shared["second_pid"])
        release_first.set()
        first_thread.join(10)
        second_thread.join(10)

        self.assertFalse(first_thread.is_alive())
        self.assertFalse(second_thread.is_alive())
        self.assertEqual([], errors)
        return shared

    # ─── tests ───────────────────────────────────────────────────────

    def test_concurrent_first_time_intake_creates_exactly_one_document(self) -> None:
        shared = self._run_contending_pair()

        self.assertEqual("created", shared["first"][0])
        # The loser must not create a rival document; it observes the winner's.
        self.assertNotEqual("created", shared["second"][0])
        self.assertEqual(shared["first"][1], shared["second"][1])

        documents = self._documents()
        self.assertEqual(
            1,
            len(documents),
            f"expected exactly one document, got {[d['document_id'] for d in documents]}",
        )
        runs = self._source_ingest_runs()
        self.assertEqual(
            1, len(runs), f"expected exactly one source-ingest, got {runs}"
        )

    def test_concurrent_recovery_reuses_the_committed_document(self) -> None:
        """Second pass over an already-committed identity: with no parse row and
        no run manifest this is the identity-only orphan shape, and both
        contenders must land on the same document rather than minting a new one
        per attempt."""
        with get_conn() as conn:
            existing = create_document(
                conn,
                title="并发建立文档知识",
                owner_user_id=self.OWNER,
                source_authority=self.AUTHORITY,
                logical_source_key=f"source-file:{self.file_hash}",
            )
            conn.commit()

        shared = self._run_contending_pair()

        self.assertEqual("recovered", shared["first"][0])
        # Once the winner has written its manifest the loser sees an exact
        # binding, not the orphan shape it started from.
        self.assertNotEqual("recovered", shared["second"][0])
        for outcome in (shared["first"], shared["second"]):
            self.assertEqual(existing["document_id"], outcome[1])
        self.assertEqual(1, len(self._documents()))
        runs = self._source_ingest_runs()
        self.assertEqual(
            1, len(runs), f"recovery must not fan out into several runs, got {runs}"
        )


if __name__ == "__main__":
    unittest.main()
