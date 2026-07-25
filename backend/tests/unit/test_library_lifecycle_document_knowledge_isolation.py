"""归档/删除资料库文件不级联停用文档知识.

The 资料库 lifecycle only governs the *file record*: archive hides it from the
default list, soft delete flags the row. Neither touches `distilled_documents`,
the parse run, the indexed source chunks, or any pinned chat context — the
document source resolver deliberately does not consult `files.lifecycle_status`.

That is a real, deliberate property, not an accident, so it is asserted here:
the archive/delete confirmation copy promises exactly this, and users make an
irreversible-looking decision based on it.
"""

from __future__ import annotations

import unittest
import uuid
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.retrieval.pg_fts import get_retrieval_chunks_table, upsert_retrieval_chunks
from app.services.document_distillation_lifecycle_service import (
    create_document,
    resolve_current_source_run,
)
from app.services.library_file_service import soft_delete_file, patch_library_file


class LibraryLifecycleDocumentKnowledgeIsolationTest(unittest.TestCase):
    OWNER = "library-lifecycle-isolation"

    def setUp(self) -> None:
        self.token = uuid.uuid4().hex
        self.file_id = f"file-life-{self.token}"
        self.run_id = f"source-life-{self.token}"
        self.parse_run_id = f"parse-life-{self.token}"
        self.file_hash = f"sha256:life-{self.token}"
        with get_conn() as conn:
            execute(
                conn,
                """INSERT INTO files(
                     file_id,original_name,stored_path,storage_backend,storage_key,
                     storage_status,file_sha256,file_size_bytes,uploaded_by,created_at,
                     visibility_scope,owner_user_id,source_channel,lifecycle_status)
                   VALUES(%s,%s,%s,'local',%s,'available',%s,10,%s,%s,
                     'user',%s,'document_distillation','active')""",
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
            self.document = create_document(
                conn,
                title="生命周期隔离文档",
                owner_user_id=self.OWNER,
                source_authority="lifecycle-authority",
                logical_source_key=f"source-file:{self.file_hash}",
            )
            execute(
                conn,
                """INSERT INTO document_parse_runs(
                     parse_run_id,distillation_run_id,document_id,source_file_id,
                     source_file_sha256,parse_strategy,parser_backend,parse_plan_hash,
                     parse_status,document_ir_hash,raw_artifact_hash,table_asset_hash,
                     coverage_state_hash,artifact_paths_json,created_by,created_at,updated_at)
                   VALUES(%s,%s,%s,%s,%s,'fast','pymupdf','sha256:plan','success',%s,
                     NULL,NULL,'sha256:coverage','{}',%s,%s,%s)""",
                (
                    self.parse_run_id,
                    self.run_id,
                    self.document["document_id"],
                    self.file_id,
                    self.file_hash,
                    f"sha256:ir-{self.token}",
                    self.OWNER,
                    utc_now_iso(),
                    utc_now_iso(),
                ),
            )
            upsert_retrieval_chunks(
                [
                    {
                        "chunk_id": f"chunk-{self.run_id}",
                        "source_scope": "document_source",
                        "run_id": self.run_id,
                        "doc_id": self.document["document_id"],
                        "doc_title": self.document["title"],
                        "page_no": 1,
                        "paragraph_id": f"paragraph-{self.run_id}",
                        "text": "指南正文片段",
                        "visibility_scope": "user",
                        "owner_user_id": self.OWNER,
                        "file_id": self.file_id,
                        "lifecycle_status": "active",
                        "is_searchable": True,
                    }
                ],
                conn=conn,
                raise_on_error=True,
            )
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            execute(
                conn,
                f"DELETE FROM {get_retrieval_chunks_table()} WHERE run_id=%s",
                (self.run_id,),
            )
            execute(
                conn,
                "DELETE FROM document_parse_runs WHERE document_id=%s",
                (self.document["document_id"],),
            )
            execute(
                conn,
                "DELETE FROM distilled_documents WHERE document_id=%s",
                (self.document["document_id"],),
            )
            execute(conn, "DELETE FROM files WHERE file_id=%s", (self.file_id,))
            conn.commit()

    def _source_is_usable(self) -> bool:
        with get_conn() as conn:
            source = resolve_current_source_run(conn, self.document["document_id"])
        return int(source["source_chunk_count"]) > 0

    def _document_row(self) -> dict[str, Any] | None:
        with get_conn() as conn:
            return fetch_one(
                conn,
                "SELECT * FROM distilled_documents WHERE document_id=%s",
                (self.document["document_id"],),
            )

    def _parse_rows(self) -> list[dict[str, Any]]:
        with get_conn() as conn:
            return fetch_all(
                conn,
                "SELECT * FROM document_parse_runs WHERE document_id=%s",
                (self.document["document_id"],),
            )

    def test_source_is_usable_before_any_lifecycle_change(self) -> None:
        self.assertTrue(self._source_is_usable())

    def test_archiving_the_library_file_does_not_disable_document_knowledge(self) -> None:
        with get_conn() as conn:
            patch_library_file(
                conn,
                file_id=self.file_id,
                user_id=self.OWNER,
                lifecycle_action="archive",
            )

        with get_conn() as conn:
            row = fetch_one(
                conn, "SELECT lifecycle_status FROM files WHERE file_id=%s", (self.file_id,)
            )
        self.assertEqual("archived", row["lifecycle_status"])
        self.assertTrue(self._source_is_usable())
        self.assertEqual("active", (self._document_row() or {})["status"])
        self.assertEqual(1, len(self._parse_rows()))

    def test_soft_delete_does_not_cascade_into_document_knowledge(self) -> None:
        """The confirmation copy tells the user 文档知识 and 历史问答 survive. If
        this ever starts cascading, that copy becomes a lie."""
        with get_conn() as conn:
            soft_delete_file(conn, file_id=self.file_id, user_id=self.OWNER)

        with get_conn() as conn:
            row = fetch_one(
                conn, "SELECT lifecycle_status FROM files WHERE file_id=%s", (self.file_id,)
            )
        self.assertEqual("deleted", row["lifecycle_status"])
        self.assertTrue(self._source_is_usable())
        self.assertEqual("active", (self._document_row() or {})["status"])
        self.assertEqual(1, len(self._parse_rows()))

    def test_restore_only_brings_back_library_visibility(self) -> None:
        with get_conn() as conn:
            patch_library_file(
                conn,
                file_id=self.file_id,
                user_id=self.OWNER,
                lifecycle_action="archive",
            )
        source_before = None
        with get_conn() as conn:
            source_before = resolve_current_source_run(
                conn, self.document["document_id"]
            )
        with get_conn() as conn:
            patch_library_file(
                conn,
                file_id=self.file_id,
                user_id=self.OWNER,
                lifecycle_action="restore",
            )

        with get_conn() as conn:
            row = fetch_one(
                conn, "SELECT lifecycle_status FROM files WHERE file_id=%s", (self.file_id,)
            )
            source_after = resolve_current_source_run(
                conn, self.document["document_id"]
            )
        self.assertEqual("active", row["lifecycle_status"])
        # Restore must not switch or rebuild the current source.
        self.assertEqual(source_before["source_run_id"], source_after["source_run_id"])
        self.assertEqual(source_before["parse_run_id"], source_after["parse_run_id"])


if __name__ == "__main__":
    unittest.main()
