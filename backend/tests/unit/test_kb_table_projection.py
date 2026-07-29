"""KB table-structure projection: MinerU structured_content → header-bound row chunks.

The OCR adapter flattens tables into plain text for `pages[].text` and keeps the real
HTML only in `metadata["structured_content"]`. KB used to read only the former, so
every table lost its row/column structure before chunking even started. These tests
cover the projection that closes that gap, plus the ordering and failure semantics it
has to respect.
"""
from __future__ import annotations

import hashlib
import unittest
from unittest.mock import patch

from app.parsing.types import ParseResult
from app.services.kb_service import (
    TableProjectionError,
    _build_document_chunks,
    _merge_body_and_table_chunks,
)

SCHEMA = "mineru_structured_content/v1"

_EMBED_PATCHER = None


def _stub_embed(texts, **_kwargs):
    """Deterministic offline stand-in for the embedding service.

    Body chunking runs semantic_chunk_pages, which calls the real endpoint. Without
    this the suite ships document text to a remote service, burns quota, and takes
    ~84s instead of ~0.02s — and its results would vary with service availability.
    """
    vectors = []
    for text in texts:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        vectors.append([b / 255.0 for b in digest[:16]])
    return vectors


def setUpModule():
    global _EMBED_PATCHER
    _EMBED_PATCHER = patch("app.llm.embedding.embed_texts", side_effect=_stub_embed)
    _EMBED_PATCHER.start()


def tearDownModule():
    if _EMBED_PATCHER is not None:
        _EMBED_PATCHER.stop()

# Two-level column header: only the IR normalizer assigns cell_id, and header dedupe
# keys on it — projecting the HTML directly would collapse 甲列/乙列 into 总类.
TWO_LEVEL_HTML = (
    "<table>"
    "<tr><td colspan=\"2\">总类</td></tr>"
    "<tr><td>甲列</td><td>乙列</td></tr>"
    "<tr><td>甲值</td><td>乙值</td></tr>"
    "</table>"
)

SIMPLE_HTML = (
    "<table>"
    "<tr><td>药品名称</td><td>最大日剂量</td></tr>"
    "<tr><td>氨氯地平</td><td>10mg</td></tr>"
    "<tr><td>缬沙坦</td><td>320mg</td></tr>"
    "</table>"
)


def _table_item(item_id: str, page_idx: int, html: str, order_index: int = 0, caption=None) -> dict:
    return {
        "item_id": item_id,
        "type": "table",
        "page_idx": page_idx,
        "page_idx_source": "explicit",
        "order_index": order_index,
        "bbox": [0, 0, 100, 100],
        "content": {
            "html": html,
            "text": "",
            "caption": caption or [],
            "footnote": [],
            "image_source": "",
            "table_type": "",
        },
    }


def _parsed(pages: list[dict], tables: list[dict] | None) -> ParseResult:
    metadata = None
    if tables is not None:
        metadata = {
            "structured_content": {
                "schema_version": SCHEMA,
                "content_list_version": "v2",
                "pages": [
                    {"page_idx": page["page_no"] - 1, "items": []} for page in pages
                ],
                "tables": tables,
                "table_count": len(tables),
            }
        }
    return ParseResult(
        text="\n\n".join(str(p.get("text") or "") for p in pages),
        pages=pages,
        total_pages=len(pages) or 1,
        ocr_pages=len(pages),
        parse_status="success",
        metadata=metadata,
    )


def _body(page_no: int, text: str, idx: int = 0) -> dict:
    return {
        "chunk_id": f"doc::kb_{page_no}_{idx}",
        "page_no": page_no,
        "paragraph_id": f"sem_p{page_no}_{idx}",
        "text": text,
    }


def _table(page_no: int, table_order: int, row_index: int, row_id: str = "r") -> dict:
    return {
        "chunk_id": f"docsrc_{page_no}_{table_order}_{row_index}",
        "page_no": page_no,
        "paragraph_id": f"table:t{table_order}:row:{row_id}{row_index}",
        "text": "表格行：x",
        "_table_order": table_order,
        "_row_index": row_index,
    }


class TableProjectionTests(unittest.TestCase):
    def test_header_path_binds_column_name_to_value(self):
        parsed = _parsed(
            [{"page_no": 1, "text": "正文"}],
            [_table_item("i1", 0, SIMPLE_HTML, caption=["表1 降压药剂量"])],
        )
        chunks = _build_document_chunks(
            "doc1", parsed, file_sha256="sha", parse_strategy="force_vlm_ocr",
            source_title="指南", file_id="f1",
        )
        rows = [c for c in chunks if str(c["paragraph_id"]).startswith("table:")]
        self.assertTrue(rows, "structured tables must produce table row chunks")
        joined = "\n".join(str(c["text"]) for c in rows)
        self.assertIn("药品名称: 氨氯地平", joined)
        self.assertIn("最大日剂量: 10mg", joined)
        self.assertIn("表题：表1 降压药剂量", joined)

    def test_multi_level_header_keeps_full_path(self):
        """Guards the cell_id dependency: header dedupe keys on (axis, cell_id), and
        only the IR normalizer assigns cell_id. Parsing the HTML directly would drop
        the second level and render both columns as the collapsed `总类: 甲值`."""
        parsed = _parsed(
            [{"page_no": 1, "text": "正文"}],
            [_table_item("i1", 0, TWO_LEVEL_HTML, caption=["表2 分级"])],
        )
        chunks = _build_document_chunks(
            "doc1", parsed, file_sha256="sha", parse_strategy="force_vlm_ocr",
            source_title="t", file_id="f1",
        )
        joined = "\n".join(
            str(c["text"]) for c in chunks if str(c["paragraph_id"]).startswith("table:")
        )
        self.assertIn("总类 > 甲列: 甲值", joined)
        self.assertIn("总类 > 乙列: 乙值", joined)
        # The collapsed form is what a cell_id-less projection produces.
        self.assertNotIn("总类: 甲值", joined)

    def test_header_binding_requires_a_numbered_caption(self):
        """Known limitation, pinned deliberately.

        `promote_captioned_td_header_rows` only promotes a td-only header band when
        the caption matches 表N / table N. A table MinerU captured without a numbered
        caption still yields one chunk per row — far better than the flattened body
        text — but its cells carry no column names, and the table is marked
        needs_human_review rather than structured.
        """
        parsed = _parsed([{"page_no": 1, "text": "正文"}], [_table_item("i1", 0, SIMPLE_HTML)])
        chunks = _build_document_chunks(
            "doc1", parsed, file_sha256="sha", parse_strategy="force_vlm_ocr",
            source_title="t", file_id="f1",
        )
        rows = [c for c in chunks if str(c["paragraph_id"]).startswith("table:")]
        joined = "\n".join(str(c["text"]) for c in rows)
        self.assertEqual(len(rows), 3, "row-level segmentation still happens")
        self.assertIn("氨氯地平；10mg", joined)
        self.assertNotIn("药品名称: 氨氯地平", joined)
        self.assertIn("needs_human_review", joined)

    def test_paragraph_id_uses_existing_table_row_contract(self):
        parsed = _parsed([{"page_no": 1, "text": "正文"}], [_table_item("i1", 0, SIMPLE_HTML)])
        chunks = _build_document_chunks(
            "doc1", parsed, file_sha256="sha", parse_strategy="force_vlm_ocr",
            source_title="t", file_id="f1",
        )
        rows = [c for c in chunks if str(c["paragraph_id"]).startswith("table:")]
        for chunk in rows:
            parts = str(chunk["paragraph_id"]).split(":")
            self.assertEqual(len(parts), 4)
            self.assertEqual(parts[0], "table")
            self.assertEqual(parts[2], "row")

    def test_merge_keys_never_leak_to_caller(self):
        parsed = _parsed([{"page_no": 1, "text": "正文"}], [_table_item("i1", 0, SIMPLE_HTML)])
        chunks = _build_document_chunks(
            "doc1", parsed, file_sha256="sha", parse_strategy="force_vlm_ocr",
            source_title="t", file_id="f1",
        )
        for chunk in chunks:
            self.assertNotIn("_table_order", chunk)
            self.assertNotIn("_row_index", chunk)

    def test_no_structured_content_leaves_body_untouched(self):
        pages = [{"page_no": 1, "text": "一段正文。" * 40}]
        before = _build_document_chunks("doc1", _parsed(pages, None))
        self.assertTrue(before)
        self.assertFalse([c for c in before if str(c["paragraph_id"]).startswith("table:")])

    def test_structured_content_without_tables_is_not_an_error(self):
        parsed = _parsed([{"page_no": 1, "text": "正文"}], [])
        chunks = _build_document_chunks(
            "doc1", parsed, file_sha256="sha", parse_strategy="force_vlm_ocr",
            source_title="t", file_id="f1",
        )
        self.assertFalse([c for c in chunks if str(c["paragraph_id"]).startswith("table:")])

    def test_unprojectable_table_raises_instead_of_silently_dropping(self):
        """A table that yields no rows must fail the job — degrading to body-only
        chunks would reproduce the silent table loss this projection exists to fix."""
        parsed = _parsed([{"page_no": 1, "text": "正文"}], [_table_item("i1", 0, "<table></table>")])
        with self.assertRaises(TableProjectionError):
            _build_document_chunks(
                "doc1", parsed, file_sha256="sha", parse_strategy="force_vlm_ocr",
                source_title="t", file_id="f1",
            )


class ProjectionParityTests(unittest.TestCase):
    """Same payload → same rows on both sides.

    Independent OCR runs drift, so parity may only be asserted when both sides are
    fed the *same* structured_content. That is exactly what this does: it is the
    only check that proves KB does not re-derive or post-process the table text.
    """

    def _document_ir(self, parsed):
        from app.services.document_distillation_ir_service import build_document_ir

        return build_document_ir(
            manifest={
                "source_file_sha256": "sha",
                "parse_strategy": "force_vlm_ocr",
                "source_title": "指南",
            },
            source_packet={},
            parsed=parsed,
        )

    def test_kb_rows_match_document_source_rows_for_same_payload(self):
        from app.services.document_source_retrieval_service import build_document_source_chunks

        parsed = _parsed(
            [{"page_no": 1, "text": "正文"}],
            [_table_item("i1", 0, SIMPLE_HTML, caption=["表1 降压药剂量"])],
        )
        reference = [
            c
            for c in build_document_source_chunks(
                self._document_ir(parsed), run_id="doc1", document_id="doc1", file_id="f1"
            )
            if str(c["paragraph_id"]).startswith("table:")
        ]
        kb_rows = [
            c
            for c in _build_document_chunks(
                "doc1", parsed, file_sha256="sha", parse_strategy="force_vlm_ocr",
                source_title="指南", file_id="f1",
            )
            if str(c["paragraph_id"]).startswith("table:")
        ]
        self.assertTrue(reference)
        self.assertEqual(
            [(c["paragraph_id"], c["text"], c["page_no"]) for c in reference],
            [(c["paragraph_id"], c["text"], c["page_no"]) for c in kb_rows],
        )
        self.assertEqual(
            [c["chunk_id"] for c in reference], [c["chunk_id"] for c in kb_rows]
        )


class BodyUntouchedTests(unittest.TestCase):
    def test_body_chunks_are_bit_identical_with_and_without_tables(self):
        """The projection only appends; it must not perturb body chunking at all."""
        from app.services.kb_service import _build_body_chunks

        pages = [{"page_no": 1, "text": "一段正文。" * 60}, {"page_no": 2, "text": "另一段。" * 60}]
        with_tables = _parsed(pages, [_table_item("i1", 0, SIMPLE_HTML, caption=["表1 x"])])
        expected = _build_body_chunks("doc1", with_tables)
        merged = _build_document_chunks(
            "doc1", with_tables, file_sha256="sha", parse_strategy="force_vlm_ocr",
            source_title="t", file_id="f1",
        )
        body_out = [c for c in merged if not str(c["paragraph_id"]).startswith("table:")]
        self.assertEqual(
            [(c["chunk_id"], c["paragraph_id"], c["text"]) for c in expected],
            [(c["chunk_id"], c["paragraph_id"], c["text"]) for c in body_out],
        )


class MergeOrderTests(unittest.TestCase):
    def test_table_follows_last_body_chunk_of_same_page(self):
        body = [_body(1, "a", 0), _body(1, "b", 1), _body(2, "c", 0)]
        merged = _merge_body_and_table_chunks(body, [_table(1, 0, 1)])
        ids = [c["paragraph_id"] for c in merged]
        self.assertEqual(ids.index("table:t0:row:r1"), 2)
        self.assertEqual(ids[-1], "sem_p2_0")

    def test_table_on_page_without_body_falls_back_to_earlier_page(self):
        body = [_body(1, "a"), _body(3, "c")]
        merged = _merge_body_and_table_chunks(body, [_table(2, 0, 1)])
        ids = [c["paragraph_id"] for c in merged]
        self.assertEqual(ids, ["sem_p1_0", "table:t0:row:r1", "sem_p3_0"])

    def test_table_before_first_body_page_goes_to_head(self):
        body = [_body(5, "a")]
        merged = _merge_body_and_table_chunks(body, [_table(1, 0, 1)])
        self.assertEqual(merged[0]["paragraph_id"], "table:t0:row:r1")

    def test_document_with_no_body_is_all_tables(self):
        tables = [_table(1, 0, 2), _table(1, 0, 1)]
        merged = _merge_body_and_table_chunks([], tables)
        self.assertEqual([c["_row_index"] for c in merged], [1, 2])

    def test_unknown_page_goes_to_tail(self):
        body = [_body(1, "a")]
        merged = _merge_body_and_table_chunks(body, [_table(None, 0, 1)])
        self.assertEqual(merged[-1]["paragraph_id"], "table:t0:row:r1")

    def test_cross_page_table_rows_are_placed_by_their_own_page(self):
        """A table spanning pages carries its first page as table.page_no; placing by
        that would strand every later row on the wrong page."""
        body = [_body(1, "a"), _body(2, "b")]
        merged = _merge_body_and_table_chunks(body, [_table(1, 0, 1), _table(2, 0, 2)])
        ids = [c["paragraph_id"] for c in merged]
        self.assertEqual(ids.index("table:t0:row:r1"), 1)
        self.assertEqual(ids.index("table:t0:row:r2"), 3)

    def test_multiple_tables_on_one_page_keep_table_then_row_order(self):
        body = [_body(1, "a")]
        tables = [_table(1, 1, 2), _table(1, 0, 2), _table(1, 0, 1), _table(1, 1, 1)]
        merged = _merge_body_and_table_chunks(body, tables)
        order = [(c["_table_order"], c["_row_index"]) for c in merged[1:]]
        self.assertEqual(order, [(0, 1), (0, 2), (1, 1), (1, 2)])

    def test_missing_ordinals_do_not_raise_on_sort(self):
        body = [_body(1, "a")]
        broken = {**_table(1, 0, 1), "_table_order": None, "_row_index": None}
        merged = _merge_body_and_table_chunks(body, [broken])
        self.assertEqual(len(merged), 2)

    def test_non_monotonic_body_anchors_on_nearest_lower_page(self):
        """b1, b2, b1 + a page-3 table.

        The anchor must be the numerically nearest lower page (b2), not the
        positionally last chunk that happens to have a lower page (the trailing b1).
        The helper promises not to reorder the body, so a non-monotonic body is a
        shape it has to handle rather than assume away.
        """
        body = [_body(1, "a", 0), _body(2, "b", 0), _body(1, "c", 1)]
        merged = _merge_body_and_table_chunks(body, [_table(3, 0, 1)])
        ids = [c["paragraph_id"] for c in merged]
        self.assertEqual(ids, ["sem_p1_0", "sem_p2_0", "table:t0:row:r1", "sem_p1_1"])

    def test_repeated_page_anchors_on_its_last_occurrence(self):
        body = [_body(1, "a", 0), _body(2, "b", 0), _body(1, "c", 1)]
        merged = _merge_body_and_table_chunks(body, [_table(1, 0, 1)])
        ids = [c["paragraph_id"] for c in merged]
        self.assertEqual(ids[-1], "table:t0:row:r1")

    def test_body_with_no_usable_pages_puts_tables_first(self):
        body = [{"chunk_id": "c", "page_no": None, "paragraph_id": "sem_pX_0", "text": "x"}]
        merged = _merge_body_and_table_chunks(body, [_table(2, 0, 1)])
        self.assertEqual(merged[0]["paragraph_id"], "table:t0:row:r1")

    def test_body_order_is_never_rewritten(self):
        body = [_body(3, "c"), _body(1, "a"), _body(2, "b")]
        merged = _merge_body_and_table_chunks(body, [_table(1, 0, 1)])
        body_ids = [c["paragraph_id"] for c in merged if str(c["paragraph_id"]).startswith("sem_")]
        self.assertEqual(body_ids, ["sem_p3_0", "sem_p1_0", "sem_p2_0"])


class ChunkBuildFailureStateTests(unittest.TestCase):
    """A failed table projection must not leave a state that index-only retry accepts.

    The local chunks were never replaced, so the previous version is still in
    kb_chunks. Every index-only path — manual retry, the batch path, and the
    automatic startup repair — keys on parse_status='success' AND
    index_status='failed'. Leaving that combination behind would let a reindex
    replay the stale chunks and report success, and the document would go on
    serving content with its tables missing.
    """

    def _run_worker_with_failing_chunk_build(self):
        import asyncio
        from unittest.mock import MagicMock

        import app.kb_worker as kw

        statements: list[tuple] = []
        conn = MagicMock()
        conn.__enter__ = lambda s: conn
        conn.__exit__ = lambda s, *a: False

        row = {
            "doc_id": "d1", "doc_title": "t", "parse_strategy": "force_vlm_ocr",
            "doc_version": "uploaded", "visibility_scope": "user", "owner_user_id": "u",
            "source_file_id": "f1", "source_channel": None, "doc_type": "other",
            "storage_backend": "local", "storage_key": "k", "stored_path": "/tmp/x.pdf",
            "folder_id": None, "file_sha256": "sha",
        }
        parsed = ParseResult(
            text="x", pages=[{"page_no": 1, "text": "x"}], total_pages=1,
            ocr_pages=1, parse_status="success",
        )

        def _execute(_conn, sql, params=()):
            statements.append((" ".join(str(sql).split()), params))

        with patch.object(kw, "get_conn", return_value=conn), \
             patch.object(kw, "fetch_one", return_value=row), \
             patch.object(kw, "execute", side_effect=_execute), \
             patch.object(kw, "require_local_path", return_value="/tmp/x.pdf"), \
             patch("app.parsing.kb_pdf_parser.parse_kb_document", return_value=parsed), \
             patch("app.services.kb_service._build_document_chunks",
                   side_effect=TableProjectionError("boom")):
            # The pre-convergence path now lives under its historical name; the
            # canonical entry point takes `doc_id + request_id` and writes
            # versioned projections instead.
            result = asyncio.run(kw.legacy_index_kb_document({}, "d1"))
        return result, statements

    def test_failure_is_recorded_as_parse_failure_not_index_failure(self):
        result, statements = self._run_worker_with_failing_chunk_build()
        self.assertEqual(result["status"], "chunk_build_failed")
        final = [s for s, _ in statements if "UPDATE kb_documents" in s][-1]
        self.assertIn("parse_status = 'failed'", final)
        self.assertIn("active_job_id = NULL", final)
        # The combination index-only retry keys on must not be produced.
        self.assertNotIn("parse_status = 'success'", final)
        # is_searchable gates chat readiness *and* the readable-doc resolution in
        # front of KB retrieval, but not the rows already in retrieval_chunks — so
        # clearing it cannot retire the stale remote copy, it can only pull a
        # previously working document out of both entry points because a re-parse
        # failed. No other failure branch on this path touches it.
        self.assertNotIn("is_searchable", final)

    def test_recorded_state_is_rejected_by_index_only_retry(self):
        """Ties the worker's state to the precondition that guards reindex."""
        from unittest.mock import MagicMock

        from app.services import kb_service

        conn = MagicMock()
        row = {
            "doc_id": "d1", "doc_title": "t", "owner_user_id": "u",
            "parse_status": "failed", "index_status": "failed",
        }
        with patch.object(kb_service, "fetch_one", return_value=row):
            with self.assertRaises(ValueError):
                kb_service.reindex_kb_document(
                    conn, "d1", current_user_id="u", current_user_role="admin"
                )

    def test_recorded_state_is_not_picked_up_by_batch_reindex(self):
        """The batch path selects on the same combination; a chunk-build failure
        must fall outside it too, or the whole fleet gets replayed stale."""
        from unittest.mock import MagicMock

        from app.services import kb_service

        captured: dict = {}

        def _fetch_all(_conn, sql, params=()):
            captured["sql"] = " ".join(str(sql).split())
            return []

        with patch.object(kb_service, "fetch_all", side_effect=_fetch_all):
            kb_service.batch_enqueue_failed_reindex(MagicMock())
        self.assertIn("parse_status = 'success'", captured["sql"])
        self.assertIn("index_status = 'failed'", captured["sql"])


class ExternalPayloadIdTests(unittest.TestCase):
    def test_worker_payload_reuses_local_chunk_id(self):
        """Local kb_chunks and the remote index must agree on chunk_id, or a
        retrieval hit cannot be resolved back for evidence preview."""
        from app.kb_worker import _build_external_payload

        chunks = [
            {"chunk_id": "doc1::kb_0", "page_no": 1, "paragraph_id": "sem_p1_0", "text": "a"},
            {"chunk_id": "docsrc_abc", "page_no": 2, "paragraph_id": "table:t:row:r", "text": "b"},
        ]
        payload = _build_external_payload(
            "doc1", "title", "v1", chunks, "user", "u1", "f1", None
        )
        self.assertEqual([p["chunk_id"] for p in payload], ["doc1::kb_0", "docsrc_abc"])

    def test_chunk_without_id_falls_back_to_ordinal(self):
        from app.kb_worker import _build_external_payload

        payload = _build_external_payload(
            "doc1", "t", "v1", [{"page_no": 1, "paragraph_id": "p", "text": "a"}],
            "user", None, None, None,
        )
        self.assertEqual(payload[0]["chunk_id"], "doc1::kb::0")


if __name__ == "__main__":
    unittest.main()
