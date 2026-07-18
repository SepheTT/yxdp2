from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.document_source_retrieval_service import (
    build_document_source_chunks,
    ensure_document_source_index,
    ensure_document_source_indexes,
    index_document_source_run,
)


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
                "footnote": ["注：具体范围以药品说明书为准"],
                "structure_status": "structured",
            }
        ],
        "table_rows": [
            {"row_id": "r1", "table_id": "t1", "page_no": 4, "cell_ids": ["c1", "c2"], "text": "拉莫三嗪 | 2岁及以上"}
        ],
        "table_cells": [
            {"cell_id": "c1", "text": "拉莫三嗪", "header_path_json": ["药物"]},
            {"cell_id": "c2", "text": "2岁及以上", "header_path_json": ["适用年龄"]},
        ],
    }


class DocumentSourceRetrievalServiceTests(unittest.TestCase):
    def test_table_row_keeps_caption_headers_values_and_footnote(self) -> None:
        chunks = build_document_source_chunks(_ir(), run_id="run-1", document_id="doc-1", file_id="file-1")
        table = next(chunk for chunk in chunks if str(chunk["paragraph_id"]).startswith("table:"))
        self.assertIn("表 1 不同年龄人群的用药范围", table["text"])
        self.assertIn("药物: 拉莫三嗪", table["text"])
        self.assertIn("适用年龄: 2岁及以上", table["text"])
        self.assertIn("具体范围以药品说明书为准", table["text"])
        self.assertEqual(table["source_scope"], "document_source")
        self.assertEqual(table["run_id"], "run-1")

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
        ):
            receipt = index_document_source_run(_ir(), run_id="run-1", run_dir=Path(tmp))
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
        self.assertIn("lower(chunk_text) LIKE ANY(%s)", captured["sql"])
        self.assertIn(["run-allowed"], captured["params"])
        self.assertIn("%年龄%", captured["params"][1])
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

    def test_like_expansion_is_limited_to_document_source_scope(self) -> None:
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

        self.assertEqual(len(captured_sql), 3)
        self.assertNotIn("lower(chunk_text) LIKE ANY(%s)", captured_sql[0])
        self.assertNotIn("lower(chunk_text) LIKE ANY(%s)", captured_sql[1])
        self.assertIn("lower(chunk_text) LIKE ANY(%s)", captured_sql[2])


if __name__ == "__main__":
    unittest.main()
