from __future__ import annotations

import json
import threading
import unittest
import uuid
from typing import Any

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.parsing.types import ParseResult
from app.retrieval.pg_fts import get_retrieval_chunks_table, upsert_retrieval_chunks
from app.services.chat_service import create_session
from app.services.document_distillation_lifecycle_service import (
    create_document,
    resolve_chat_context,
    resolve_current_source_run,
    validate_pinned_source_context,
)
from app.services import document_parse_orchestrator_service as parse_orchestrator


class DocumentSourceSessionLinearizationTest(unittest.TestCase):
    """The document row lock is the linearization boundary for parse and chat."""

    def setUp(self) -> None:
        self.token = uuid.uuid4().hex
        self.old_run_id = f"source-old-{self.token}"
        self.new_run_id = f"source-new-{self.token}"
        self.old_parse_id = f"parse-old-{self.token}"
        self.new_parse_id = f"parse-new-{self.token}"
        self.old_file_id = f"file-old-{self.token}"
        self.new_file_id = f"file-new-{self.token}"
        self.session_ids: list[str] = []
        with get_conn() as conn:
            self.document = create_document(
                conn,
                title="Source linearization",
                owner_user_id="linearization-test",
                source_authority="test",
                logical_source_key=f"linearization-{self.token}",
            )
            self._insert_file(conn, self.old_file_id, f"sha256:old-{self.token}")
            self._insert_file(conn, self.new_file_id, f"sha256:new-{self.token}")
            execute(
                conn,
                """INSERT INTO document_parse_runs(
                     parse_run_id,distillation_run_id,document_id,source_file_id,source_file_sha256,
                     parse_strategy,parser_backend,parse_plan_hash,parse_status,document_ir_hash,
                     raw_artifact_hash,table_asset_hash,coverage_state_hash,artifact_paths_json,
                     created_by,created_at,updated_at)
                   VALUES(%s,%s,%s,%s,%s,'fast','pymupdf','sha256:old-plan','success',%s,
                     NULL,%s,%s,'{}','linearization-test','2000-01-01T00:00:00+00:00',
                     '2000-01-01T00:00:00+00:00')""",
                (
                    self.old_parse_id,
                    self.old_run_id,
                    self.document["document_id"],
                    self.old_file_id,
                    f"sha256:old-{self.token}",
                    f"sha256:old-ir-{self.token}",
                    parse_orchestrator.canonical_hash([]),
                    parse_orchestrator.coverage_state_hash([]),
                ),
            )
            self._index_chunk(conn, self.old_run_id, self.old_file_id, "old")
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            if self.session_ids:
                execute(
                    conn,
                    "DELETE FROM chat_sessions WHERE session_id=ANY(%s)",
                    (self.session_ids,),
                )
            execute(
                conn,
                f"DELETE FROM {get_retrieval_chunks_table()} WHERE run_id=ANY(%s)",
                ([self.old_run_id, self.new_run_id],),
            )
            execute(
                conn,
                "DELETE FROM document_parse_runs WHERE document_id=%s",
                (self.document["document_id"],),
            )
            execute(
                conn,
                "DELETE FROM files WHERE file_id=ANY(%s)",
                ([self.old_file_id, self.new_file_id],),
            )
            execute(
                conn,
                "DELETE FROM distilled_documents WHERE document_id=%s",
                (self.document["document_id"],),
            )
            conn.commit()

    def _insert_file(self, conn: Any, file_id: str, file_hash: str) -> None:
        execute(
            conn,
            """INSERT INTO files(
                 file_id,original_name,stored_path,storage_backend,storage_key,storage_status,
                 file_sha256,file_size_bytes,uploaded_by,created_at,visibility_scope,
                 owner_user_id,source_channel,lifecycle_status)
               VALUES(%s,%s,%s,'local',%s,'available',%s,10,'linearization-test',%s,
                 'user','linearization-test','document_distillation','active')""",
            (
                file_id,
                f"{file_id}.txt",
                f"/tmp/{file_id}.txt",
                f"tests/{file_id}.txt",
                file_hash,
                utc_now_iso(),
            ),
        )

    def _index_chunk(self, conn: Any, run_id: str, file_id: str, text: str) -> None:
        indexed = upsert_retrieval_chunks(
            [
                {
                    "chunk_id": f"chunk-{run_id}",
                    "source_scope": "document_source",
                    "run_id": run_id,
                    "doc_id": self.document["document_id"],
                    "doc_title": self.document["title"],
                    "page_no": 1,
                    "paragraph_id": f"paragraph-{run_id}",
                    "text": text,
                    "visibility_scope": "user",
                    "owner_user_id": "linearization-test",
                    "file_id": file_id,
                    "lifecycle_status": "active",
                    "is_searchable": True,
                }
            ],
            conn=conn,
            raise_on_error=True,
        )
        self.assertEqual(1, indexed)

    def _persist_new_parse(self, conn: Any) -> None:
        parse_orchestrator.persist_parse_run(
            conn,
            manifest={
                "run_id": self.new_run_id,
                "source_file_id": self.new_file_id,
                "source_file_sha256": f"sha256:new-{self.token}",
                "parse_strategy": "fast",
                "created_by": "linearization-test",
                "document_governance": {
                    "document_id": self.document["document_id"],
                },
            },
            parse_plan={
                "effective_strategy": "fast",
                "parse_plan_hash": "sha256:new-plan",
            },
            parse_result=ParseResult(
                text="new",
                pages=[{"page_no": 1, "text": "new", "source": "pymupdf"}],
                total_pages=1,
                ocr_pages=0,
                parse_status="success",
                parse_sources=["pymupdf"],
            ),
            document_ir={
                "parse_run_id": self.new_parse_id,
                "ir_hash": f"sha256:new-ir-{self.token}",
                "blocks": [],
                "tables": [],
                "table_cells": [],
            },
            coverage_ledger={
                "coverage_state_hash": parse_orchestrator.coverage_state_hash([]),
                "units": [],
            },
            artifact_paths={},
        )
        self._index_chunk(conn, self.new_run_id, self.new_file_id, "new")

    def _assert_backend_waiting_for_lock(self, backend_pid: int) -> None:
        with get_conn() as observer:
            for _ in range(5000):
                row = fetch_one(
                    observer,
                    """SELECT wait_event_type FROM pg_stat_activity
                       WHERE pid=%s""",
                    (backend_pid,),
                )
                if str((row or {}).get("wait_event_type") or "") == "Lock":
                    return
            self.fail(f"backend {backend_pid} did not reach a database lock wait")

    def test_new_parse_commits_first_new_session_pins_new_source(self) -> None:
        parse_persisted = threading.Event()
        release_parse_commit = threading.Event()
        chat_started = threading.Event()
        shared: dict[str, Any] = {}
        errors: list[BaseException] = []

        def parse_worker() -> None:
            try:
                with get_conn() as conn:
                    self._persist_new_parse(conn)
                    parse_persisted.set()
                    self.assertTrue(release_parse_commit.wait(10))
                    conn.commit()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
                parse_persisted.set()
                release_parse_commit.set()

        def chat_worker() -> None:
            try:
                self.assertTrue(parse_persisted.wait(10))
                with get_conn() as conn:
                    shared["chat_pid"] = int(fetch_one(conn, "SELECT pg_backend_pid() AS pid")["pid"])
                    chat_started.set()
                    context = resolve_chat_context(
                        conn,
                        self.document["document_id"],
                        lock=True,
                    )
                    session = create_session(
                        conn,
                        user_id="linearization-test",
                        title="linearized",
                        document_context=context,
                    )
                    shared["context"] = context
                    shared["session"] = session
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
                chat_started.set()

        parse_thread = threading.Thread(target=parse_worker)
        chat_thread = threading.Thread(target=chat_worker)
        parse_thread.start()
        chat_thread.start()
        self.assertTrue(chat_started.wait(10))
        self._assert_backend_waiting_for_lock(shared["chat_pid"])
        release_parse_commit.set()
        parse_thread.join(10)
        chat_thread.join(10)

        self.assertFalse(parse_thread.is_alive())
        self.assertFalse(chat_thread.is_alive())
        self.assertEqual([], errors)
        self.assertEqual(self.new_run_id, shared["context"]["source_run_id"])
        self.assertEqual(self.new_parse_id, shared["context"]["parse_run_id"])
        session_id = str(shared["session"]["session_id"])
        self.session_ids.append(session_id)
        with get_conn() as conn:
            row = fetch_one(
                conn,
                "SELECT document_context_json FROM chat_sessions WHERE session_id=%s",
                (session_id,),
            )
            persisted = json.loads(row["document_context_json"])
        self.assertEqual(self.new_run_id, persisted["source_run_id"])

    def test_session_commits_first_it_pins_old_source_and_remains_valid(self) -> None:
        chat_locked = threading.Event()
        release_chat_commit = threading.Event()
        parse_started = threading.Event()
        shared: dict[str, Any] = {}
        errors: list[BaseException] = []

        def chat_worker() -> None:
            try:
                with get_conn() as conn:
                    context = resolve_chat_context(
                        conn,
                        self.document["document_id"],
                        lock=True,
                    )
                    shared["context"] = context
                    chat_locked.set()
                    self.assertTrue(release_chat_commit.wait(10))
                    session = create_session(
                        conn,
                        user_id="linearization-test",
                        title="linearized",
                        document_context=context,
                    )
                    shared["session"] = session
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
                chat_locked.set()
                release_chat_commit.set()

        def parse_worker() -> None:
            try:
                self.assertTrue(chat_locked.wait(10))
                with get_conn() as conn:
                    shared["parse_pid"] = int(fetch_one(conn, "SELECT pg_backend_pid() AS pid")["pid"])
                    parse_started.set()
                    self._persist_new_parse(conn)
                    conn.commit()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
                parse_started.set()

        chat_thread = threading.Thread(target=chat_worker)
        parse_thread = threading.Thread(target=parse_worker)
        chat_thread.start()
        parse_thread.start()
        self.assertTrue(parse_started.wait(10))
        self._assert_backend_waiting_for_lock(shared["parse_pid"])
        release_chat_commit.set()
        chat_thread.join(10)
        parse_thread.join(10)

        self.assertFalse(chat_thread.is_alive())
        self.assertFalse(parse_thread.is_alive())
        self.assertEqual([], errors)
        self.assertEqual(self.old_run_id, shared["context"]["source_run_id"])
        session_id = str(shared["session"]["session_id"])
        self.session_ids.append(session_id)
        with get_conn() as conn:
            current = resolve_current_source_run(conn, self.document["document_id"])
            historical = validate_pinned_source_context(conn, shared["context"])
        self.assertEqual(self.new_run_id, current["source_run_id"])
        self.assertEqual(self.old_run_id, historical["source_run_id"])


class LibraryDocumentPinnedContextPostgresTest(unittest.TestCase):
    """The library-owned context contract must execute fail-closed in PostgreSQL."""

    def setUp(self) -> None:
        self.conn_ctx = get_conn()
        self.conn = self.conn_ctx.__enter__()
        self.token = uuid.uuid4().hex
        self.file_id = f"library-file-{self.token}"
        self.doc_id = f"library-doc-{self.token}"
        self.parse_id = f"library-parse-{self.token}"
        self.projection_id = f"library-projection-{self.token}"
        self.annotation_id = f"library-annotation-{self.token}"
        self.file_hash = f"sha256:library-{self.token}"
        self._insert_file(self.file_id, self.file_hash)
        self._insert_document()
        self._insert_parse_annotation_projection(
            parse_id=self.parse_id,
            annotation_id=self.annotation_id,
            projection_id=self.projection_id,
            projection_status="active",
        )
        execute(
            self.conn,
            """UPDATE kb_documents
                  SET active_parse_run_id=%s,
                      active_retrieval_projection_id=%s,
                      active_projection_hash=%s
                WHERE doc_id=%s""",
            (
                self.parse_id,
                self.projection_id,
                f"sha256:projection-{self.projection_id}",
                self.doc_id,
            ),
        )
        indexed = upsert_retrieval_chunks(
            [
                {
                    "chunk_id": f"library-chunk-{self.token}",
                    "source_scope": "kb",
                    "run_id": self.parse_id,
                    "doc_id": self.doc_id,
                    "doc_title": "Library contract",
                    "page_no": 1,
                    "paragraph_id": f"paragraph-{self.token}",
                    "text": "exact canonical evidence",
                    "visibility_scope": "user",
                    "owner_user_id": "linearization-test",
                    "file_id": self.file_id,
                    "lifecycle_status": "active",
                    "is_searchable": True,
                    "projection_id": self.projection_id,
                    "structure_annotation_id": self.annotation_id,
                    "retrieval_tier": "canonical",
                }
            ],
            conn=self.conn,
            raise_on_error=True,
        )
        self.assertEqual(1, indexed)
        self.context = {
            "context_type": "document_source_qa",
            "source_owner_type": "library_document",
            "library_file_id": self.file_id,
            "document_id": self.doc_id,
            "source_document_id": self.doc_id,
            "parse_run_id": self.parse_id,
            "retrieval_projection_id": self.projection_id,
            "document_ir_hash": f"sha256:ir-{self.parse_id}",
            "source_file_id": self.file_id,
            "source_file_sha256": self.file_hash,
        }

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn_ctx.__exit__(None, None, None)

    def _insert_file(self, file_id: str, file_hash: str) -> None:
        execute(
            self.conn,
            """INSERT INTO files(
                 file_id,original_name,stored_path,storage_backend,storage_key,storage_status,
                 file_sha256,file_size_bytes,uploaded_by,created_at,visibility_scope,
                 owner_user_id,source_channel,lifecycle_status)
               VALUES(%s,'library-contract.pdf',%s,'local',%s,'available',%s,10,
                 'linearization-test',%s,'user','linearization-test','library_upload','active')""",
            (
                file_id,
                f"/tmp/{file_id}.pdf",
                f"tests/{file_id}.pdf",
                file_hash,
                utc_now_iso(),
            ),
        )

    def _insert_document(self) -> None:
        execute(
            self.conn,
            """INSERT INTO kb_documents(
                 doc_id,doc_title,doc_type,source_file_id,upload_status,parse_status,
                 index_status,created_at,visibility_scope,owner_user_id,source_channel,
                 is_searchable,availability_state,retrieval_tier)
               VALUES(%s,'Library contract','guideline',%s,'success','success','success',%s,
                 'user','linearization-test','library_upload',true,'ready','canonical')""",
            (self.doc_id, self.file_id, utc_now_iso()),
        )

    def _insert_parse_annotation_projection(
        self,
        *,
        parse_id: str,
        annotation_id: str,
        projection_id: str,
        projection_status: str,
    ) -> None:
        now = utc_now_iso()
        execute(
            self.conn,
            """INSERT INTO document_parse_runs(
                 parse_run_id,source_document_id,source_file_id,source_file_sha256,
                 parse_strategy,parser_backend,parse_plan_hash,parse_status,document_ir_hash,
                 artifact_paths_json,created_by,created_at,updated_at)
               VALUES(%s,%s,%s,%s,'fast','pymupdf',%s,'success',%s,'{}',
                 'linearization-test',%s,%s)""",
            (
                parse_id,
                self.doc_id,
                self.file_id,
                self.file_hash,
                f"sha256:plan-{parse_id}",
                f"sha256:ir-{parse_id}",
                now,
                now,
            ),
        )
        execute(
            self.conn,
            """INSERT INTO document_structure_annotations(
                 annotation_id,source_document_id,parse_run_id,document_ir_hash,
                 schema_version,ruleset_version,annotation_identity_hash,annotation_hash,
                 status,artifact_path,created_at,updated_at,verified_at)
               VALUES(%s,%s,%s,%s,'document_structure_annotation/v1','test-rules/v1',
                 %s,%s,'verified',%s,%s,%s,%s)""",
            (
                annotation_id,
                self.doc_id,
                parse_id,
                f"sha256:ir-{parse_id}",
                f"sha256:annotation-identity-{annotation_id}",
                f"sha256:annotation-{annotation_id}",
                f"/tmp/{annotation_id}.json",
                now,
                now,
                now,
            ),
        )
        execute(
            self.conn,
            """INSERT INTO document_retrieval_projections(
                 projection_id,source_document_id,parse_run_id,structure_annotation_id,
                 schema_version,projection_identity_hash,projection_hash,status,write_token,
                 chunk_count,parent_count,artifact_path,created_at,updated_at,verified_at,
                 activated_at)
               VALUES(%s,%s,%s,%s,'document_retrieval_projection/v3',%s,%s,%s,%s,
                 1,0,%s,%s,%s,%s,%s)""",
            (
                projection_id,
                self.doc_id,
                parse_id,
                annotation_id,
                f"sha256:projection-identity-{projection_id}",
                f"sha256:projection-{projection_id}",
                projection_status,
                f"write-{projection_id}",
                f"/tmp/{projection_id}.json",
                now,
                now,
                now,
                now if projection_status == "active" else None,
            ),
        )

    def _assert_context_mismatch_after(self, sql: str, params: tuple[Any, ...]) -> None:
        execute(self.conn, "SAVEPOINT library_context_drift")
        try:
            execute(self.conn, sql, params)
            with self.assertRaisesRegex(ValueError, "document_source_context_mismatch"):
                validate_pinned_source_context(self.conn, self.context)
        finally:
            execute(self.conn, "ROLLBACK TO SAVEPOINT library_context_drift")
            execute(self.conn, "RELEASE SAVEPOINT library_context_drift")

    def test_library_context_rejects_all_active_identity_drift_in_postgres(self) -> None:
        resolved = validate_pinned_source_context(self.conn, self.context)
        self.assertEqual(self.projection_id, resolved["retrieval_projection_id"])

        self._assert_context_mismatch_after(
            "UPDATE files SET file_sha256=%s WHERE file_id=%s",
            (f"sha256:drift-{self.token}", self.file_id),
        )
        self._assert_context_mismatch_after(
            "UPDATE document_retrieval_projections SET status='superseded' WHERE projection_id=%s",
            (self.projection_id,),
        )
        self._assert_context_mismatch_after(
            "UPDATE files SET lifecycle_status='archived' WHERE file_id=%s",
            (self.file_id,),
        )

        new_parse = f"library-parse-new-{self.token}"
        new_annotation = f"library-annotation-new-{self.token}"
        new_projection = f"library-projection-new-{self.token}"
        self._insert_parse_annotation_projection(
            parse_id=new_parse,
            annotation_id=new_annotation,
            projection_id=new_projection,
            projection_status="verified",
        )
        execute(self.conn, "SAVEPOINT library_context_drift")
        try:
            execute(
                self.conn,
                "UPDATE document_retrieval_projections SET status='superseded' WHERE projection_id=%s",
                (self.projection_id,),
            )
            execute(
                self.conn,
                "UPDATE document_retrieval_projections SET status='active',activated_at=%s WHERE projection_id=%s",
                (utc_now_iso(), new_projection),
            )
            execute(
                self.conn,
                """UPDATE kb_documents
                      SET active_parse_run_id=%s,active_retrieval_projection_id=%s,
                          active_projection_hash=%s
                    WHERE doc_id=%s""",
                (
                    new_parse,
                    new_projection,
                    f"sha256:projection-{new_projection}",
                    self.doc_id,
                ),
            )
            with self.assertRaisesRegex(ValueError, "document_source_context_mismatch"):
                validate_pinned_source_context(self.conn, self.context)
        finally:
            execute(self.conn, "ROLLBACK TO SAVEPOINT library_context_drift")
            execute(self.conn, "RELEASE SAVEPOINT library_context_drift")


if __name__ == "__main__":
    unittest.main()
