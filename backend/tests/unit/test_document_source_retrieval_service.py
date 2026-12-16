from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.retrieval.pg_fts import get_retrieval_chunks_table, upsert_retrieval_chunks
from app.services.document_distillation_lifecycle_service import (
    create_document,
    resolve_current_source_run,
)
from app.services.document_source_retrieval_service import (
    MAX_SOURCE_CHUNK_PAGE_SIZE,
    build_document_source_chunks,
    ensure_document_source_index,
    ensure_document_source_indexes,
    index_document_source_run,
    read_current_source_chunks,
    retry_document_source_index,
)


def _header(text: str, column_index: int) -> dict:
    """One header-path entry in the shape `assign_table_header_paths` writes.

    Entries are objects, not strings: they carry the header cell's own identity
    alongside its text. Fixtures must use this shape, otherwise a renderer that
    stringifies the whole object still passes its tests.
    """
    return {
        "axis": "column",
        "cell_id": f"dcell_h{column_index}",
        "text": text,
        "row_index": 1,
        "column_index": column_index,
    }


def _ir() -> dict:
    return {
        "source_title": "抗癫痫药物指南",
        "blocks": [
            {
                "block_id": "b1",
                "page_no": 2,
                "role_hint": "recommendation",
                "text": "儿童和成人均可根据具体药物适应证使用抗癫痫药物。",
            },
            {"block_id": "footer", "page_no": 2, "role_hint": "footer", "text": "期刊页脚"},
        ],
        "tables": [
            {
                "table_id": "t1",
                "page_no": 4,
                "caption": ["表 1 不同年龄人群的用药范围"],
                "footnote": ["注：a具体范围以药品说明书为准"],
                "structure_status": "structured",
            }
        ],
        "table_rows": [
            {"row_id": "r1", "table_id": "t1", "page_no": 4, "cell_ids": ["c1", "c2"], "text": "拉莫三嗪 | 2岁及以上"}
        ],
        "table_cells": [
            {"cell_id": "c1", "text": "拉莫三嗪", "header_path_json": [_header("药物", 1)]},
            {"cell_id": "c2", "text": "2岁及以上a", "header_path_json": [_header("适用年龄", 2)]},
        ],
    }


class DocumentSourceRetrievalServiceTests(unittest.TestCase):
    def test_table_row_keeps_caption_headers_values_and_footnote(self) -> None:
        chunks = build_document_source_chunks(_ir(), run_id="run-1", document_id="doc-1", file_id="file-1")
        table = next(chunk for chunk in chunks if str(chunk["paragraph_id"]).startswith("table:"))
        self.assertIn("表 1 不同年龄人群的用药范围", table["text"])
        self.assertIn("药物: 拉莫三嗪", table["text"])
        self.assertIn("适用年龄: 2岁及以上a", table["text"])
        self.assertIn("具体范围以药品说明书为准", table["text"])
        self.assertEqual(table["source_scope"], "document_source")
        self.assertEqual(table["run_id"], "run-1")

    def test_unmarked_table_note_is_not_attached_to_every_row(self) -> None:
        ir = _ir()
        ir["table_rows"][0]["text"] = "拉莫三嗪 | 2岁及以上"
        ir["table_cells"][1]["text"] = "2岁及以上"
        chunks = build_document_source_chunks(
            ir, run_id="run-1", document_id="doc-1", file_id="file-1"
        )
        table = next(chunk for chunk in chunks if str(chunk["paragraph_id"]).startswith("table:"))
        self.assertNotIn("具体范围以药品说明书为准", table["text"])

    def test_table_row_never_leaks_header_path_object_identity(self) -> None:
        """Header entries are objects; only their text may reach retrieval content.

        Rendering the entry itself would put its Python repr — `axis`, `cell_id`,
        the row/column indices — into the text that BM25 tokenises and the
        embedding model reads.
        """
        chunks = build_document_source_chunks(_ir(), run_id="run-1")
        table = next(chunk for chunk in chunks if str(chunk["paragraph_id"]).startswith("table:"))
        for leaked in ("axis", "cell_id", "row_index", "column_index", "dcell_h1"):
            self.assertNotIn(leaked, table["text"])

    def test_table_row_still_renders_historical_string_header_paths(self) -> None:
        ir = _ir()
        ir["table_cells"] = [
            {"cell_id": "c1", "text": "拉莫三嗪", "header_path_json": ["药物"]},
            {"cell_id": "c2", "text": "2岁及以上", "header_path_json": ["适用年龄"]},
        ]
        chunks = build_document_source_chunks(ir, run_id="run-1")
        table = next(chunk for chunk in chunks if str(chunk["paragraph_id"]).startswith("table:"))
        self.assertIn("药物: 拉莫三嗪", table["text"])
        self.assertIn("适用年龄: 2岁及以上", table["text"])

    def test_header_label_is_dropped_only_when_it_repeats_the_whole_value(self) -> None:
        cases = {
            "single level equal to the value is pure repetition": (
                [_header("药物", 1)],
                "药物",
                "表格行：药物",
            ),
            "multi level keeps the levels above the repeated one": (
                [_header("用药", 1), _header("药物", 2)],
                "药物",
                "表格行：用药 > 药物: 药物",
            ),
            "ordinary row keeps label and value": (
                [_header("药物", 1)],
                "拉莫三嗪",
                "表格行：药物: 拉莫三嗪",
            ),
        }
        for reason, (header_path, value, expected) in cases.items():
            with self.subTest(reason):
                ir = _ir()
                ir["table_rows"] = [
                    {"row_id": "r1", "table_id": "t1", "page_no": 4, "cell_ids": ["c1"], "text": value}
                ]
                ir["table_cells"] = [
                    {"cell_id": "c1", "text": value, "header_path_json": header_path}
                ]
                chunks = build_document_source_chunks(ir, run_id="run-1")
                table = next(
                    chunk for chunk in chunks if str(chunk["paragraph_id"]).startswith("table:")
                )
                self.assertIn(expected, table["text"])

    def test_chunk_ids_are_deterministic_and_margin_blocks_are_excluded(self) -> None:
        first = build_document_source_chunks(_ir(), run_id="run-1")
        second = build_document_source_chunks(_ir(), run_id="run-1")
        self.assertEqual([row["chunk_id"] for row in first], [row["chunk_id"] for row in second])
        self.assertFalse(any("期刊页脚" in row["text"] for row in first))

    def test_index_receipt_reports_lexical_only_when_vectors_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch(
            "app.services.document_source_retrieval_service.replace_retrieval_chunks_by_run",
            return_value=2,
        ), patch(
            "app.services.document_source_retrieval_service.delete_qdrant_by_run",
        ), patch(
            "app.services.document_source_retrieval_service.upsert_document_source_semantic_chunks",
            return_value={"semantic_ready": False, "embedding_status": "qdrant_unavailable"},
        ) as upsert:
            receipt = index_document_source_run(_ir(), run_id="run-1", run_dir=Path(tmp), split_timeout=True)
            self.assertIs(upsert.call_args.kwargs["split_timeout"], True)
            self.assertEqual(receipt["retrieval_mode"], "lexical_only")
            self.assertEqual(receipt["chunk_count"], 2)
            stored = json.loads((Path(tmp) / "document_source_index_receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(stored["content_hash"], receipt["content_hash"])

    def test_historical_backfill_uses_exact_run_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "document_ir.json").write_text(json.dumps(_ir(), ensure_ascii=False), encoding="utf-8")
            (root / "source_manifest.json").write_text(
                json.dumps({"document_id": "doc-1", "source_file_id": "file-1"}),
                encoding="utf-8",
            )
            with patch(
                "app.services.document_source_retrieval_service.index_document_source_run",
                return_value={"run_id": root.name, "retrieval_mode": "hybrid"},
            ) as index_run:
                receipt = ensure_document_source_index(root)
            self.assertEqual(receipt["retrieval_mode"], "hybrid")
            self.assertEqual(index_run.call_args.kwargs["run_id"], root.name)
            self.assertEqual(index_run.call_args.kwargs["document_id"], "doc-1")

    def test_default_agent_backfill_resolves_only_exact_run_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "run-1").mkdir()
            with patch(
                "app.services.document_source_retrieval_service.ensure_document_source_index",
                return_value={"run_id": "run-1", "retrieval_mode": "hybrid"},
            ) as ensure:
                receipts = ensure_document_source_indexes(
                    ["run-1", "missing-run", "../outside"],
                    workbench_root=root,
                )
        self.assertEqual("hybrid", receipts["run-1"]["retrieval_mode"])
        self.assertEqual("unavailable", receipts["missing-run"]["retrieval_mode"])
        self.assertNotIn("../outside", receipts)
        ensure.assert_called_once_with((root / "run-1").resolve())

    def test_pre_ir_historical_run_backfills_from_its_exact_source_packet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run-pre-ir"
            root.mkdir()
            (root / "source_manifest.json").write_text(
                json.dumps({
                    "run_id": root.name,
                    "document_id": "doc-old",
                    "source_file_id": "file-old",
                    "source_title": "历史指南",
                    "source_file_sha256": "sha256:old",
                    "parse_strategy": "fast",
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (root / "source_packet.json").write_text(
                json.dumps({
                    "blocks": [{
                        "block_id": "old-block-1",
                        "page_no": 3,
                        "text": "儿童患者应根据具体药物说明书确定适用年龄。",
                    }],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            with patch(
                "app.services.document_source_retrieval_service.index_document_source_run",
                return_value={"run_id": root.name, "retrieval_mode": "lexical_only"},
            ) as index_run:
                receipt = ensure_document_source_index(root)
            self.assertEqual("lexical_only", receipt["retrieval_mode"])
            generated = json.loads((root / "document_ir.json").read_text(encoding="utf-8"))
            self.assertEqual(root.name, generated["run_id"])
            self.assertTrue(any("儿童患者" in block["text"] for block in generated["blocks"]))
            self.assertEqual(root.name, index_run.call_args.kwargs["run_id"])

    def test_ensure_keeps_reusing_a_lexical_only_receipt(self) -> None:
        """`ensure` is the passive backfill path and must stay as-is.

        Only the explicit retry endpoint tightened its reuse rule; widening that
        to `ensure` would re-index on every grounded-chat and skill-KB call that
        happens to sit on a lexical-only run.
        """
        for mode in ("hybrid", "lexical_only"):
            with self.subTest(mode), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "document_source_index_receipt.json").write_text(
                    json.dumps({"run_id": root.name, "retrieval_mode": mode}), encoding="utf-8"
                )
                with patch(
                    "app.services.document_source_retrieval_service.index_document_source_run"
                ) as index_run:
                    receipt = ensure_document_source_index(root)
                self.assertEqual(mode, receipt["retrieval_mode"])
                index_run.assert_not_called()

    def test_pg_source_search_requires_and_pushes_exact_run_ids(self) -> None:
        from app.retrieval import pg_fts

        captured = {}

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def execute(self, sql, params):
                captured["sql"] = sql
                captured["params"] = params

            def fetchall(self):
                return []

        class Conn:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def cursor(self):
                return Cursor()

        with patch.object(pg_fts, "pg_available", return_value=True), patch.object(
            pg_fts, "ensure_pg_schema", return_value=True
        ), patch.object(pg_fts, "_connect", return_value=Conn()):
            self.assertEqual(
                pg_fts.search_retrieval_chunks_fts(
                    "年龄范围",
                    source_scope="document_source",
                    run_ids=["run-allowed"],
                ),
                [],
            )
        self.assertIn("run_id = ANY(%s)", captured["sql"])
        self.assertIn("normalized.chunk_lower LIKE ANY(%s)", captured["sql"])
        self.assertIn(["run-allowed"], captured["params"])
        self.assertTrue(any(
            isinstance(value, list) and "%年龄%" in value
            for value in captured["params"]
        ))
        self.assertEqual(
            pg_fts.search_retrieval_chunks_fts("年龄范围", source_scope="document_source"),
            [],
        )

    def test_pg_source_search_reuses_the_caller_connection(self) -> None:
        from app.retrieval import pg_fts

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def execute(self, _sql, _params):
                return None

            def fetchall(self):
                return []

        class Conn:
            def cursor(self):
                return Cursor()

        conn = Conn()
        with patch.object(pg_fts, "pg_available", return_value=True), patch.object(
            pg_fts, "ensure_pg_schema"
        ) as ensure, patch.object(pg_fts, "_connect") as connect:
            rows = pg_fts.search_retrieval_chunks_fts(
                "年龄范围",
                source_scope="document_source",
                run_ids=["run-allowed"],
                conn=conn,
            )
        self.assertEqual([], rows)
        ensure.assert_not_called()
        connect.assert_not_called()

    def test_like_expansion_keeps_existing_kb_and_document_source_scopes(self) -> None:
        from app.retrieval import pg_fts

        captured_sql = []

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def execute(self, sql, _params):
                captured_sql.append(sql)

            def fetchall(self):
                return []

        class Conn:
            def cursor(self):
                return Cursor()

        with patch.object(pg_fts, "pg_available", return_value=True):
            pg_fts.search_retrieval_chunks_fts(
                "年龄范围",
                source_scope="kb",
                doc_ids=["doc-1"],
                conn=Conn(),
            )
            pg_fts.search_retrieval_chunks_fts(
                "年龄范围",
                source_scope="case",
                run_id="case-run",
                conn=Conn(),
            )
            pg_fts.search_retrieval_chunks_fts(
                "年龄范围",
                source_scope="document_source",
                run_ids=["source-run"],
                conn=Conn(),
            )

        # Round 7: the one-time schema lookup (uncached for a stand-in
        # connection) precedes each LIKE-capable search; count searches only.
        captured_sql[:] = [sql for sql in captured_sql if "pg_attribute" not in sql]
        self.assertEqual(len(captured_sql), 3)
        self.assertIn("normalized.chunk_lower LIKE ANY(%s)", captured_sql[0])
        self.assertNotIn("normalized.chunk_lower LIKE ANY(%s)", captured_sql[1])
        self.assertIn("normalized.chunk_lower LIKE ANY(%s)", captured_sql[2])


class _SourceChunkFixture:
    """Real rows for the reader tests: files, parse runs, IR units and the index.

    Every reader test needs the same two sides of the story — chunks in
    `retrieval_chunks` and the parse-run rows that give them a reading order —
    so the inserts live here and each test class builds its own document.
    """

    def _insert_file(self, conn: Any, file_id: str, file_hash: str) -> None:
        execute(
            conn,
            """INSERT INTO files(
                 file_id,original_name,stored_path,storage_backend,storage_key,storage_status,
                 file_sha256,file_size_bytes,uploaded_by,created_at,visibility_scope,
                 owner_user_id,source_channel,lifecycle_status)
               VALUES(%s,%s,%s,'local',%s,'available',%s,10,'source-chunk-test',%s,
                 'user','source-chunk-test','document_distillation','active')""",
            (file_id, f"{file_id}.pdf", f"/tmp/{file_id}.pdf", f"tests/{file_id}.pdf", file_hash, utc_now_iso()),
        )

    def _insert_parse_run(self, conn: Any, parse_run_id: str, run_id: str, file_id: str, tag: str, created_at: str) -> None:
        execute(
            conn,
            """INSERT INTO document_parse_runs(
                 parse_run_id,distillation_run_id,document_id,source_file_id,source_file_sha256,
                 parse_strategy,parser_backend,parse_plan_hash,parse_status,document_ir_hash,
                 raw_artifact_hash,table_asset_hash,coverage_state_hash,artifact_paths_json,
                 created_by,created_at,updated_at)
               VALUES(%s,%s,%s,%s,%s,'fast','pymupdf',%s,'success',%s,
                 NULL,%s,%s,'{}','source-chunk-test',%s,%s)""",
            (
                parse_run_id, run_id, self.document_id, file_id, f"sha256:{tag}-{self.token}",
                f"sha256:{tag}-plan", f"sha256:{tag}-ir-{self.token}",
                f"sha256:{tag}-table", f"sha256:{tag}-coverage", created_at, created_at,
            ),
        )

    def _insert_block(self, conn: Any, parse_run_id: str, block_id: str, *, page_no: int, order_index: int) -> None:
        execute(
            conn,
            """INSERT INTO document_blocks(
                 document_block_id,parse_run_id,block_id,source_block_id,page_no,order_index,
                 block_kind,role_hint,locator,text_hash,block_hash,source_ref_json)
               VALUES(%s,%s,%s,NULL,%s,%s,'paragraph','body',NULL,%s,%s,'{}')""",
            (
                f"{parse_run_id}-{block_id}", parse_run_id, block_id, page_no, order_index,
                f"sha256:text-{block_id}", f"sha256:block-{block_id}",
            ),
        )

    def _insert_table(self, conn: Any, parse_run_id: str, table_id: str, *, page_no: int, order_index: int) -> None:
        execute(
            conn,
            """INSERT INTO document_tables(
                 document_table_id,parse_run_id,table_id,page_no,page_numbers_json,order_index,
                 bbox_json,caption_json,footnote_json,header_rows_json,structure_status,
                 parser_backend,table_asset_hash,raw_artifact_hash,source_block_ids_json)
               VALUES(%s,%s,%s,%s,%s,%s,NULL,'[]','[]','[]','structured','pymupdf',%s,NULL,'[]')""",
            (
                f"{parse_run_id}-{table_id}", parse_run_id, table_id, page_no,
                json.dumps([page_no]), order_index, f"sha256:asset-{table_id}",
            ),
        )

    def _insert_table_row(
        self,
        conn: Any,
        parse_run_id: str,
        table_id: str,
        row_id: str,
        *,
        page_no: int,
        row_index: int,
        columns: int = 2,
    ) -> None:
        """Insert one table row as its cells — `row_index` only exists per cell."""
        for column_index in range(columns):
            cell_id = f"dcell_{row_id}_{column_index}"
            execute(
                conn,
                """INSERT INTO document_table_cells(
                     document_table_cell_id,parse_run_id,table_id,row_id,cell_id,page_no,
                     row_index,column_index,rowspan,colspan,is_header,header_path_json,
                     text_hash,bbox_json,locator)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,1,1,false,'[]',%s,NULL,%s)""",
                (
                    f"{parse_run_id}-{cell_id}", parse_run_id, table_id, row_id, cell_id, page_no,
                    row_index, column_index, f"sha256:cell-{cell_id}",
                    f"table:{table_id};row:{row_index}",
                ),
            )

    def _index(self, conn: Any, run_id: str, file_id: str, rows: list[tuple[int, str, str]]) -> None:
        indexed = upsert_retrieval_chunks(
            [
                {
                    "chunk_id": f"chunk-{run_id}-{paragraph_id}",
                    "source_scope": "document_source",
                    "run_id": run_id,
                    "doc_id": None,
                    "doc_title": "原文切片阅读",
                    "page_no": page_no,
                    "paragraph_id": paragraph_id,
                    "text": text,
                    "visibility_scope": "user",
                    "owner_user_id": "source-chunk-test",
                    "file_id": file_id,
                    "lifecycle_status": "active",
                    "is_searchable": True,
                }
                for page_no, paragraph_id, text in rows
            ],
            conn=conn,
            raise_on_error=True,
        )
        self.assertEqual(len(rows), indexed)

    def _read(self, conn: Any, **kwargs: Any) -> dict:
        source = resolve_current_source_run(conn, self.document_id)
        return read_current_source_chunks(
            conn,
            document_id=self.document_id,
            source_run_id=str(source["source_run_id"]),
            parse_run_id=str(source["parse_run_id"]),
            source_file_id=str(source["source_file_id"]),
            **kwargs,
        )


class CurrentDocumentSourceChunkReaderTest(_SourceChunkFixture, unittest.TestCase):
    """Reading 原文切片 must show the current source run and nothing else.

    Two successful parse runs of the same document coexist in the index, so a
    reader bound to anything weaker than the resolved current identity would
    silently serve superseded text.
    """

    def setUp(self) -> None:
        self.token = uuid.uuid4().hex
        self.old_run_id = f"srcread-old-{self.token}"
        self.new_run_id = f"srcread-new-{self.token}"
        self.old_parse_id = f"parse-old-{self.token}"
        self.new_parse_id = f"parse-new-{self.token}"
        self.old_file_id = f"file-old-{self.token}"
        self.new_file_id = f"file-new-{self.token}"
        with get_conn() as conn:
            self.document = create_document(
                conn,
                title="原文切片阅读",
                owner_user_id="source-chunk-test",
                source_authority="test",
                logical_source_key=f"source-chunk-{self.token}",
            )
            self.document_id = self.document["document_id"]
            self._insert_file(conn, self.old_file_id, f"sha256:old-{self.token}")
            self._insert_file(conn, self.new_file_id, f"sha256:new-{self.token}")
            self._insert_parse_run(conn, self.old_parse_id, self.old_run_id, self.old_file_id, "old", "2000-01-01T00:00:00+00:00")
            self._insert_parse_run(conn, self.new_parse_id, self.new_run_id, self.new_file_id, "new", "2030-01-01T00:00:00+00:00")

            # Superseded run: same document, still indexed.
            self._index(conn, self.old_run_id, self.old_file_id, [(1, "block:zz-old:window:1", "旧版本正文")])

            # Current run. `aaa` sorts before `bbb`, but the parse run says the
            # opposite, and window 10 must not sort before window 2.
            self._insert_block(conn, self.new_parse_id, "bbb", page_no=1, order_index=1)
            self._insert_block(conn, self.new_parse_id, "aaa", page_no=1, order_index=2)
            self._insert_block(conn, self.new_parse_id, "ccc", page_no=2, order_index=3)
            rows = [
                (1, "block:bbb:window:1", "第一段"),
                (1, "block:aaa:window:1", "第二段"),
                (2, "block:ccc:window:2", "第三页第二窗口"),
                (2, "block:ccc:window:10", "第三页第十窗口"),
            ]
            self._index(conn, self.new_run_id, self.new_file_id, rows)
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            execute(
                conn,
                f"DELETE FROM {get_retrieval_chunks_table()} WHERE run_id=ANY(%s)",
                ([self.old_run_id, self.new_run_id],),
            )
            execute(conn, "DELETE FROM document_blocks WHERE parse_run_id=ANY(%s)", ([self.old_parse_id, self.new_parse_id],))
            execute(conn, "DELETE FROM document_parse_runs WHERE document_id=%s", (self.document_id,))
            execute(conn, "DELETE FROM files WHERE file_id=ANY(%s)", ([self.old_file_id, self.new_file_id],))
            execute(conn, "DELETE FROM distilled_documents WHERE document_id=%s", (self.document_id,))
            conn.commit()

    def test_reads_only_the_current_run_and_never_leaks_the_superseded_one(self) -> None:
        with get_conn() as conn:
            page = self._read(conn, offset=0, limit=100)
            conn.rollback()
        self.assertEqual(self.new_run_id, page["source_run_id"])
        self.assertEqual(self.new_parse_id, page["parse_run_id"])
        self.assertEqual(self.document_id, page["document_id"])
        self.assertEqual(4, page["total"])
        self.assertEqual(4, len(page["items"]))
        self.assertNotIn("旧版本正文", [item["chunk_text"] for item in page["items"]])
        self.assertTrue(all(item["chunk_id"].startswith(f"chunk-{self.new_run_id}") for item in page["items"]))

    def test_order_follows_the_parse_run_not_the_identifier_text(self) -> None:
        with get_conn() as conn:
            page = self._read(conn, offset=0, limit=100)
            conn.rollback()
        self.assertEqual(
            ["第一段", "第二段", "第三页第二窗口", "第三页第十窗口"],
            [item["chunk_text"] for item in page["items"]],
        )
        self.assertEqual([1, 1, 2, 2], [item["page_no"] for item in page["items"]])
        self.assertEqual("block:bbb:window:1", page["items"][0]["paragraph_id"])

    def test_pagination_is_stable_disjoint_and_capped(self) -> None:
        with get_conn() as conn:
            first = self._read(conn, offset=0, limit=2)
            second = self._read(conn, offset=2, limit=2)
            beyond = self._read(conn, offset=10, limit=2)
            capped = self._read(conn, offset=0, limit=5000)
            repeated = self._read(conn, offset=0, limit=2)
            conn.rollback()
        self.assertEqual(4, first["total"])
        self.assertEqual(["第一段", "第二段"], [item["chunk_text"] for item in first["items"]])
        self.assertEqual(["第三页第二窗口", "第三页第十窗口"], [item["chunk_text"] for item in second["items"]])
        self.assertEqual([], beyond["items"])
        self.assertEqual(4, beyond["total"])
        self.assertEqual(MAX_SOURCE_CHUNK_PAGE_SIZE, capped["limit"])
        self.assertEqual(4, len(capped["items"]))
        self.assertEqual(first["items"], repeated["items"])

    def test_search_stays_inside_the_current_run_and_reports_both_totals(self) -> None:
        with get_conn() as conn:
            hit = self._read(conn, offset=0, limit=100, q="第三页")
            superseded = self._read(conn, offset=0, limit=100, q="旧版本")
            conn.rollback()
        self.assertEqual(4, hit["source_total"])
        self.assertEqual(2, hit["matched_total"])
        self.assertEqual(hit["matched_total"], hit["total"])
        self.assertEqual(
            ["第三页第二窗口", "第三页第十窗口"],
            [item["chunk_text"] for item in hit["items"]],
        )
        # The superseded run holds the only chunk that matches this query, and it
        # must stay invisible — a zero-hit page, not a leak.
        self.assertEqual(4, superseded["source_total"])
        self.assertEqual(0, superseded["matched_total"])
        self.assertEqual(0, superseded["total"])
        self.assertEqual([], superseded["items"])

    def test_query_constrains_the_count_and_the_page_together(self) -> None:
        with get_conn() as conn:
            first = self._read(conn, offset=0, limit=1, q="第三页")
            second = self._read(conn, offset=1, limit=1, q="第三页")
            beyond = self._read(conn, offset=2, limit=1, q="第三页")
            conn.rollback()
        for page in (first, second, beyond):
            self.assertEqual(2, page["matched_total"])
            self.assertEqual(2, page["total"])
            self.assertEqual(4, page["source_total"])
        self.assertEqual(["第三页第二窗口"], [item["chunk_text"] for item in first["items"]])
        self.assertEqual(["第三页第十窗口"], [item["chunk_text"] for item in second["items"]])
        self.assertEqual([], beyond["items"])

    def test_blank_query_keeps_the_unfiltered_order_and_pagination(self) -> None:
        with get_conn() as conn:
            plain = self._read(conn, offset=0, limit=100)
            blank = self._read(conn, offset=0, limit=100, q="   ")
            paged = self._read(conn, offset=2, limit=2, q="")
            conn.rollback()
        self.assertEqual(plain["items"], blank["items"])
        self.assertEqual(4, blank["source_total"])
        self.assertEqual(4, blank["matched_total"])
        self.assertEqual(4, blank["total"])
        self.assertEqual(["第三页第二窗口", "第三页第十窗口"], [item["chunk_text"] for item in paged["items"]])

    def test_page_filter_returns_only_that_page_and_keeps_the_source_total(self) -> None:
        """One printed page, so a side-by-side viewer and the list agree.

        `source_total` must keep describing the whole document: it is the number
        that decides whether the index is missing, and a page that happens to
        hold no slices is an ordinary empty page, not a broken document.
        """
        with get_conn() as conn:
            first = self._read(conn, offset=0, limit=100, page_no=1)
            second = self._read(conn, offset=0, limit=100, page_no=2)
            missing = self._read(conn, offset=0, limit=100, page_no=99)
            whole = self._read(conn, offset=0, limit=100)
            conn.rollback()
        self.assertEqual(["第一段", "第二段"], [item["chunk_text"] for item in first["items"]])
        self.assertEqual([1, 1], [item["page_no"] for item in first["items"]])
        self.assertEqual(["第三页第二窗口", "第三页第十窗口"], [item["chunk_text"] for item in second["items"]])
        for page, expected in ((first, 2), (second, 2), (missing, 0)):
            self.assertEqual(4, page["source_total"])
            self.assertEqual(expected, page["matched_total"])
            self.assertEqual(expected, page["total"])
        self.assertEqual([], missing["items"])
        self.assertEqual(1, first["page_no"])
        # An unfiltered read is unchanged and still says so.
        self.assertIsNone(whole["page_no"])
        self.assertEqual(4, whole["matched_total"])

    def test_page_filter_composes_with_query_offset_and_limit(self) -> None:
        """The count and the page must describe one and the same result set."""
        with get_conn() as conn:
            on_page = self._read(conn, offset=0, limit=100, q="第三页", page_no=2)
            other_page = self._read(conn, offset=0, limit=100, q="第三页", page_no=1)
            paged = self._read(conn, offset=1, limit=1, q="第三页", page_no=2)
            beyond = self._read(conn, offset=2, limit=1, q="第三页", page_no=2)
            conn.rollback()
        self.assertEqual(2, on_page["matched_total"])
        self.assertEqual(["第三页第二窗口", "第三页第十窗口"], [item["chunk_text"] for item in on_page["items"]])
        # The text is on page 2 only; intersecting it with page 1 is empty, and
        # the count follows the page rather than the query alone.
        self.assertEqual(0, other_page["matched_total"])
        self.assertEqual([], other_page["items"])
        self.assertEqual(4, other_page["source_total"])
        self.assertEqual(2, paged["matched_total"])
        self.assertEqual(["第三页第十窗口"], [item["chunk_text"] for item in paged["items"]])
        self.assertEqual(2, beyond["matched_total"])
        self.assertEqual([], beyond["items"])

    def test_a_slice_with_no_page_belongs_to_no_page_and_stays_readable(self) -> None:
        """An unknown page must not be attributed to a page it may not be on."""
        with get_conn() as conn:
            self._index(conn, self.new_run_id, self.new_file_id, [(None, "block:nop:window:1", "页码未知的补充说明")])
            first = self._read(conn, offset=0, limit=100, page_no=1)
            whole = self._read(conn, offset=0, limit=100)
            searched = self._read(conn, offset=0, limit=100, q="页码未知")
            searched_on_page = self._read(conn, offset=0, limit=100, q="页码未知", page_no=1)
            conn.rollback()
        texts = [item["chunk_text"] for item in first["items"]]
        self.assertNotIn("页码未知的补充说明", texts)
        self.assertEqual(2, first["matched_total"])
        # It is still part of the document and still findable without a page.
        self.assertEqual(5, first["source_total"])
        self.assertIn("页码未知的补充说明", [item["chunk_text"] for item in whole["items"]])
        self.assertEqual(["页码未知的补充说明"], [item["chunk_text"] for item in searched["items"]])
        self.assertEqual([], searched_on_page["items"])

    def test_pattern_and_quote_characters_are_matched_literally(self) -> None:
        with get_conn() as conn:
            self._index(
                conn,
                self.new_run_id,
                self.new_file_id,
                [
                    (3, "block:pct:window:1", "缓解率 100% 的人群"),
                    (3, "block:und:window:1", "字段 a_b 的说明"),
                    (3, "block:quo:window:1", "含 '; DROP TABLE files; -- 的文本"),
                ],
            )
            percent = self._read(conn, offset=0, limit=100, q="100%")
            underscore = self._read(conn, offset=0, limit=100, q="a_b")
            wildcard_only = self._read(conn, offset=0, limit=100, q="%")
            injection = self._read(conn, offset=0, limit=100, q="'; DROP TABLE files; --")
            still_there = fetch_one(conn, "SELECT COUNT(*) AS n FROM files")["n"]
            conn.rollback()
        self.assertEqual(["缓解率 100% 的人群"], [item["chunk_text"] for item in percent["items"]])
        self.assertEqual(["字段 a_b 的说明"], [item["chunk_text"] for item in underscore["items"]])
        # A bare `%` is a character to look for, not "match everything".
        self.assertEqual(1, wildcard_only["matched_total"])
        self.assertEqual(7, wildcard_only["source_total"])
        self.assertEqual(["含 '; DROP TABLE files; -- 的文本"], [item["chunk_text"] for item in injection["items"]])
        # The quoted text stayed a value: the schema it names is untouched.
        self.assertGreaterEqual(still_there, 2)

    def test_zero_current_chunks_fails_closed_instead_of_showing_an_empty_document(self) -> None:
        with get_conn() as conn:
            execute(
                conn,
                f"DELETE FROM {get_retrieval_chunks_table()} WHERE run_id=%s",
                (self.new_run_id,),
            )
            with self.assertRaises(ValueError) as caught:
                self._read(conn, offset=0, limit=20)
            # A search over a genuinely empty source keeps the same fail-closed
            # meaning; only a zero-hit query over a real source is an empty page.
            with self.assertRaises(ValueError) as searched:
                self._read(conn, offset=0, limit=20, q="第一段")
            conn.rollback()
        self.assertEqual("document_source_index_unavailable", str(caught.exception))
        self.assertEqual("document_source_index_unavailable", str(searched.exception))

    def test_an_unresolved_source_identity_is_refused_before_any_query(self) -> None:
        with get_conn() as conn:
            for kwargs in (
                {"source_run_id": "", "parse_run_id": self.new_parse_id, "source_file_id": self.new_file_id},
                {"source_run_id": self.new_run_id, "parse_run_id": "", "source_file_id": self.new_file_id},
                {"source_run_id": self.new_run_id, "parse_run_id": self.new_parse_id, "source_file_id": ""},
            ):
                with self.assertRaises(ValueError):
                    read_current_source_chunks(conn, document_id=self.document_id, **kwargs)
            conn.rollback()

    def test_reading_writes_nothing(self) -> None:
        table_name = get_retrieval_chunks_table()
        with get_conn() as conn:
            before = fetch_one(conn, f"SELECT COUNT(*) AS n FROM {table_name}")["n"]
            self._read(conn, offset=0, limit=100)
            self._read(conn, offset=0, limit=100, q="第三页")
            after = fetch_one(conn, f"SELECT COUNT(*) AS n FROM {table_name}")["n"]
            blocks = fetch_one(
                conn,
                "SELECT COUNT(*) AS n FROM document_blocks WHERE parse_run_id=%s",
                (self.new_parse_id,),
            )["n"]
            conn.rollback()
        self.assertEqual(before, after)
        self.assertEqual(3, blocks)


class CurrentDocumentSourceTableRowOrderTest(_SourceChunkFixture, unittest.TestCase):
    """A table must be read row by row, in the order the parser saw it.

    `paragraph_id` carries `table:<table_id>:row:<row_id>`, and a real `row_id`
    is a content hash (`drow_...`), so any ordering derived from that string is
    arbitrary. The only place the true position survives is
    `document_table_cells.row_index`.
    """

    TABLE_FIRST = "dtable_zz9f10"
    TABLE_SECOND = "dtable_aa10b2"
    # Lexically a0b9d8 < c4d5e6 < f1e2c3 — the exact reverse of the real order.
    ROWS_FIRST = (("drow_f1e2c3", 0, "表一第一行"), ("drow_a0b9d8", 1, "表一第二行"), ("drow_c4d5e6", 2, "表一第三行"))
    ROW_SECOND = ("drow_0a1b2c", 0, "表二第一行")

    def setUp(self) -> None:
        self.token = uuid.uuid4().hex
        self.run_id = f"srctable-run-{self.token}"
        self.parse_id = f"srctable-parse-{self.token}"
        self.file_id = f"srctable-file-{self.token}"
        with get_conn() as conn:
            self.document_id = create_document(
                conn,
                title="原文切片阅读",
                owner_user_id="source-chunk-test",
                source_authority="test",
                logical_source_key=f"source-chunk-table-{self.token}",
            )["document_id"]
            self._insert_file(conn, self.file_id, f"sha256:table-{self.token}")
            self._insert_parse_run(conn, self.parse_id, self.run_id, self.file_id, "table", "2030-01-01T00:00:00+00:00")

            self._insert_block(conn, self.parse_id, "b0", page_no=1, order_index=1)
            # The later table sorts first by table_id, so order_index has to win.
            self._insert_table(conn, self.parse_id, self.TABLE_FIRST, page_no=1, order_index=2)
            self._insert_table(conn, self.parse_id, self.TABLE_SECOND, page_no=1, order_index=3)
            for row_id, row_index, _ in self.ROWS_FIRST:
                self._insert_table_row(conn, self.parse_id, self.TABLE_FIRST, row_id, page_no=1, row_index=row_index)
            self._insert_table_row(
                conn, self.parse_id, self.TABLE_SECOND, self.ROW_SECOND[0], page_no=1, row_index=self.ROW_SECOND[1]
            )

            chunks = [(1, "block:b0:window:1", "正文段落")]
            chunks += [(1, f"table:{self.TABLE_FIRST}:row:{row_id}", text) for row_id, _, text in self.ROWS_FIRST]
            chunks.append((1, f"table:{self.TABLE_SECOND}:row:{self.ROW_SECOND[0]}", self.ROW_SECOND[2]))
            self._index(conn, self.run_id, self.file_id, chunks)
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            execute(conn, f"DELETE FROM {get_retrieval_chunks_table()} WHERE run_id=%s", (self.run_id,))
            execute(conn, "DELETE FROM document_table_cells WHERE parse_run_id=%s", (self.parse_id,))
            execute(conn, "DELETE FROM document_tables WHERE parse_run_id=%s", (self.parse_id,))
            execute(conn, "DELETE FROM document_blocks WHERE parse_run_id=%s", (self.parse_id,))
            execute(conn, "DELETE FROM document_parse_runs WHERE document_id=%s", (self.document_id,))
            execute(conn, "DELETE FROM files WHERE file_id=%s", (self.file_id,))
            execute(conn, "DELETE FROM distilled_documents WHERE document_id=%s", (self.document_id,))
            conn.commit()

    def test_table_rows_follow_row_index_not_the_hashed_row_id(self) -> None:
        with get_conn() as conn:
            page = self._read(conn, offset=0, limit=100)
            conn.rollback()
        texts = [item["chunk_text"] for item in page["items"]]
        self.assertEqual(
            ["正文段落", "表一第一行", "表一第二行", "表一第三行", "表二第一行"],
            texts,
        )
        paragraph_ids = [item["paragraph_id"] for item in page["items"]]
        # Guard the guard: the expected order must not be reachable by sorting ids.
        self.assertNotEqual(sorted(paragraph_ids), paragraph_ids)

    def test_table_row_order_survives_paging_across_the_page_boundary(self) -> None:
        with get_conn() as conn:
            first = self._read(conn, offset=0, limit=2)
            second = self._read(conn, offset=2, limit=2)
            third = self._read(conn, offset=4, limit=2)
            conn.rollback()
        self.assertEqual(5, first["total"])
        self.assertEqual(["正文段落", "表一第一行"], [item["chunk_text"] for item in first["items"]])
        self.assertEqual(["表一第二行", "表一第三行"], [item["chunk_text"] for item in second["items"]])
        self.assertEqual(["表二第一行"], [item["chunk_text"] for item in third["items"]])


class DocumentSourceRetryReuseContractTests(unittest.TestCase):
    """Every guard in `retry_document_source_index`'s reuse condition.

    Retry is the recovery path an operator reaches for when a run's index is
    wrong, so the bar for answering "already indexed" is high: the receipt must
    prove a complete hybrid projection *and* still describe this exact run. The
    conditions live in one boolean expression, so a later edit can silently drop
    one of them — these cases are that expression's regression net.
    """

    DOCUMENT_ID = "doc-1"
    RUN_ID = "run-1"
    PARSE_RUN_ID = "parse-1"
    IR_HASH = "sha256:ir"
    CHUNK_COUNT = 7

    HEALTHY_RECEIPT = {
        "document_id": DOCUMENT_ID,
        "source_run_id": RUN_ID,
        "parse_run_id": PARSE_RUN_ID,
        "document_ir_hash": IR_HASH,
        "retrieval_mode": "hybrid",
        "semantic_ready": True,
        "embedding_status": "remote_ok",
        "chunk_count": CHUNK_COUNT,
    }

    def _retry(self, receipt: dict, *, db_chunk_count: int = CHUNK_COUNT) -> tuple[dict, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / self.RUN_ID
            root.mkdir()
            (root / "document_ir.json").write_text(
                json.dumps({**_ir(), "ir_hash": self.IR_HASH}, ensure_ascii=False), encoding="utf-8"
            )
            (root / "source_manifest.json").write_text(
                json.dumps({
                    "run_id": self.RUN_ID,
                    "document_id": self.DOCUMENT_ID,
                    "parse_run_id": self.PARSE_RUN_ID,
                    "document_ir_hash": self.IR_HASH,
                    "source_file_id": "file-1",
                }),
                encoding="utf-8",
            )
            (root / "document_source_index_receipt.json").write_text(
                json.dumps(receipt), encoding="utf-8"
            )
            with patch(
                "app.services.document_source_retrieval_service.fetch_one",
                side_effect=[{"parse_run_id": self.PARSE_RUN_ID}, {"n": db_chunk_count}],
            ), patch(
                "app.services.document_source_retrieval_service.index_document_source_run",
                return_value={"run_id": self.RUN_ID, "retrieval_mode": "hybrid"},
            ) as index_run:
                result = retry_document_source_index(
                    object(),
                    run_dir=root,
                    document_id=self.DOCUMENT_ID,
                    source_run_id=self.RUN_ID,
                    parse_run_id=self.PARSE_RUN_ID,
                    document_ir_hash=self.IR_HASH,
                )
            return result, index_run

    def test_a_complete_hybrid_receipt_for_this_run_is_reused(self) -> None:
        result, index_run = self._retry(dict(self.HEALTHY_RECEIPT))
        self.assertTrue(result["reused"])
        index_run.assert_not_called()

    def test_an_incomplete_semantic_projection_is_never_reused(self) -> None:
        """The bug this closes: a failed embedding pass writes a receipt that
        satisfies identity and count, so retry used to answer `reused=true` and
        the run could never climb back to hybrid."""
        degraded = {
            "lexical_only mode": {"retrieval_mode": "lexical_only"},
            "semantic not ready": {"semantic_ready": False},
            "embedding did not reach the remote": {"embedding_status": "qdrant_unavailable"},
            "semantic_ready missing": {"semantic_ready": None},
            "embedding_status missing": {"embedding_status": None},
            "truthy int is not a proven boolean": {"semantic_ready": 1},
            "truthy string is not a proven boolean": {"semantic_ready": "true"},
        }
        for reason, override in degraded.items():
            with self.subTest(reason):
                receipt = {**self.HEALTHY_RECEIPT, **override}
                receipt = {key: value for key, value in receipt.items() if value is not None}
                result, index_run = self._retry(receipt)
                self.assertFalse(result["reused"])
                index_run.assert_called_once()

    def test_a_receipt_describing_another_run_is_never_reused(self) -> None:
        for field in ("document_id", "source_run_id", "parse_run_id", "document_ir_hash"):
            with self.subTest(field):
                result, index_run = self._retry({**self.HEALTHY_RECEIPT, field: "drifted"})
                self.assertFalse(result["reused"])
                index_run.assert_called_once()

    def test_a_receipt_disagreeing_with_the_database_is_never_reused(self) -> None:
        cases = {
            "receipt counts more chunks than the index holds": (
                {**self.HEALTHY_RECEIPT, "chunk_count": self.CHUNK_COUNT + 1},
                self.CHUNK_COUNT,
            ),
            "index is empty regardless of what the receipt claims": (
                {**self.HEALTHY_RECEIPT, "chunk_count": 0},
                0,
            ),
        }
        for reason, (receipt, db_count) in cases.items():
            with self.subTest(reason):
                result, index_run = self._retry(receipt, db_chunk_count=db_count)
                self.assertFalse(result["reused"])
                index_run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
