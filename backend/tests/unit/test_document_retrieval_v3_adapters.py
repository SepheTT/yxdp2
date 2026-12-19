from __future__ import annotations

import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.retrieval import pg_fts, vector_qdrant


class _Cursor:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.sql = None
        self.params = None
        self.rowcount = len(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params=None):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return self.rows


class _Connection:
    def __init__(self, rows=None):
        self.cursor_value = _Cursor(rows)

    def cursor(self):
        return self.cursor_value


class DocumentRetrievalV3AdapterTests(unittest.TestCase):
    def test_lexical_analyzer_is_deterministic_and_cjk_aware(self):
        self.assertEqual(pg_fts.LEXICAL_ANALYZER_VERSION, "cjk_lexical_analyzer/v1")
        self.assertEqual(
            pg_fts.analyze_search_text("PPI 咽喉反流 PPI"),
            "ppi 咽 喉 咽喉 反 喉反 流 反流 ppi",
        )

    def test_pg_search_freezes_exact_projection_and_returns_only_evidence_text(self):
        conn = _Connection(
            [
                {
                    "chunk_id": "child-1",
                    "source_scope": "kb",
                    "doc_id": "doc-1",
                    "run_id": "run-1",
                    "projection_id": "projection-1",
                    "chunk_text": "legacy text",
                    "evidence_text": "exact evidence",
                    "search_text": "Section X exact evidence",
                    "evidence_text_hash": "eh",
                    "search_text_hash": "sh",
                    "source_unit_id": "unit-1",
                    "semantic_parent_id": "parent-1",
                    "child_order_in_parent": 0,
                    "source_ref_json": {"block_id": "block-1"},
                    "lexical_score": 0.9,
                }
            ]
        )
        with patch.object(pg_fts, "pg_available", return_value=True):
            hits = pg_fts.search_retrieval_chunks_fts(
                "exact",
                source_scope="kb",
                doc_projection_triples=[("doc-1", "run-1", "projection-1")],
                conn=conn,
            )

        # The exact triple is one key: doc, run and projection are matched
        # together against the materialized scope keys, never as ANY sets.
        self.assertIn("'projection:' || length(doc_id)::text", conn.cursor_value.sql)
        self.assertIn("COALESCE(('projection:' || length(candidate.doc_id)::text || ':' || candidate.doc_id || "
                      "length(candidate.run_id)::text || ':' || candidate.run_id || "
                      "length(candidate.projection_id)::text || ':' || candidate.projection_id) "
                      "IN (SELECT member_key FROM scope_keys), FALSE)",
                      conn.cursor_value.sql)
        self.assertIn(
            "retrieval_tier IS DISTINCT FROM 'semantic_search_unit'",
            conn.cursor_value.sql,
        )
        self.assertEqual(hits[0]["text"], "exact evidence")
        self.assertEqual(hits[0]["evidence_text"], "exact evidence")
        self.assertNotIn("search_text", hits[0])
        self.assertEqual(hits[0]["projection_id"], "projection-1")
        self.assertEqual(hits[0]["source_unit_id"], "unit-1")
        self.assertEqual(hits[0]["source_ref"], {"block_id": "block-1"})

    def test_pg_activation_sets_searchable_and_active_lifecycle_together(self):
        conn = _Connection([{"chunk_id": "child-1"}])
        with (
            patch.object(pg_fts, "pg_available", return_value=True),
            patch.object(pg_fts, "ensure_pg_schema", return_value=True),
        ):
            updated = pg_fts.set_retrieval_chunks_searchable_by_run(
                "run-1",
                projection_id="projection-1",
                projection_write_token="write-1",
                source_scope="kb",
                searchable=True,
                conn=conn,
            )

        self.assertEqual(updated, 1)
        self.assertIn("lifecycle_status = %s", conn.cursor_value.sql)
        self.assertEqual(conn.cursor_value.params[:2], (True, "active"))

    def test_pg_false_path_distinguishes_staged_cleanup_from_superseded_replacement(self):
        staged_conn = _Connection([{"chunk_id": "child-1"}])
        superseded_conn = _Connection([{"chunk_id": "child-1"}])
        with (
            patch.object(pg_fts, "pg_available", return_value=True),
            patch.object(pg_fts, "ensure_pg_schema", return_value=True),
        ):
            staged = pg_fts.set_retrieval_chunks_searchable_by_run(
                "run-1",
                projection_id="projection-staged",
                projection_write_token="write-staged",
                source_scope="kb",
                searchable=False,
                conn=staged_conn,
            )
            superseded = pg_fts.set_retrieval_chunks_searchable_by_run(
                "run-1",
                projection_id="projection-old",
                projection_write_token="write-old",
                source_scope="kb",
                searchable=False,
                lifecycle_status="superseded",
                conn=superseded_conn,
            )

        self.assertEqual(staged, 1)
        self.assertEqual(staged_conn.cursor_value.params[:2], (False, "staged"))
        self.assertEqual(superseded, 1)
        self.assertEqual(
            superseded_conn.cursor_value.params,
            (False, "superseded", "run-1", "kb", "write-old", "projection-old"),
        )
        self.assertIn("projection_write_token = %s", superseded_conn.cursor_value.sql)
        self.assertIn("projection_id = %s", superseded_conn.cursor_value.sql)

    def test_pg_scope_inventory_is_exact_and_grouped_without_evidence_text(self):
        rows = [
            {
                "doc_id": "doc-1",
                "retrieval_tier": "canonical",
                "lifecycle_status": "active",
                "is_searchable": True,
                "row_count": 3,
            }
        ]
        conn = _Connection(rows)
        with (
            patch.object(pg_fts, "pg_available", return_value=True),
            patch.object(pg_fts, "ensure_pg_schema", return_value=True),
        ):
            result = pg_fts.summarize_retrieval_chunk_scope_by_run(
                "run-1",
                projection_id="projection-1",
                projection_write_token="write-1",
                source_scope="kb",
                conn=conn,
            )

        self.assertEqual(result, rows)
        self.assertIn("GROUP BY doc_id, retrieval_tier", conn.cursor_value.sql)
        self.assertNotIn("chunk_text", conn.cursor_value.sql)
        self.assertEqual(
            conn.cursor_value.params,
            ("run-1", "kb", "projection-1", "write-1"),
        )

    def test_qdrant_search_filters_exact_projection_and_preserves_child_identity(self):
        settings = SimpleNamespace(
            vector_backend="qdrant",
            qdrant_url="http://qdrant",
            qdrant_collection="chunks",
            embedding_dim=2,
            qdrant_timeout_seconds=1,
            qdrant_api_key="",
        )
        captured = {}

        def fake_request(method, url, payload, **_kwargs):
            captured.update({"method": method, "url": url, "payload": payload})
            return 200, {
                "result": [
                    {
                        "score": 0.8,
                        "payload": {
                            "chunk_id": "child-1",
                            "source_scope": "kb",
                            "doc_id": "doc-1",
                            "run_id": "run-1",
                            "projection_id": "projection-1",
                            "source_unit_id": "unit-1",
                            "semantic_parent_id": "parent-1",
                            "source_ref": {"block_id": "block-1"},
                            "text": "exact evidence",
                        },
                    }
                ]
            }

        with (
            patch.object(vector_qdrant, "get_settings", return_value=settings),
            patch.object(vector_qdrant, "_qdrant_request", side_effect=fake_request),
        ):
            hits = vector_qdrant.search_semantic_remote(
                query="exact",
                source_scope="kb",
                doc_projection_triples=[("doc-1", "run-1", "projection-1")],
                query_vector=[0.0, 1.0],
                query_vector_is_authoritative=True,
                deadline_monotonic=time.monotonic() + 10,
            )

        version_group = captured["payload"]["filter"]["must"][1]["should"][0]["must"]
        self.assertIn({"key": "projection_id", "match": {"value": "projection-1"}}, version_group)
        self.assertIn(
            {
                "key": "retrieval_tier",
                "match": {"value": "semantic_search_unit"},
            },
            captured["payload"]["filter"]["must_not"],
        )
        self.assertIn(
            {
                "key": "projection_kind",
                "match": {"value": vector_qdrant.DISTILLED_PROJECTION_KIND},
            },
            captured["payload"]["filter"]["must_not"],
        )
        self.assertEqual(hits[0]["text"], "exact evidence")
        self.assertEqual(hits[0]["source_unit_id"], "unit-1")
        self.assertEqual(hits[0]["projection_id"], "projection-1")
        self.assertEqual(hits[0]["source_ref"], {"block_id": "block-1"})

    def test_qdrant_embedding_uses_remaining_deadline_and_never_searches_after_timeout(self):
        settings = SimpleNamespace(
            vector_backend="qdrant",
            qdrant_url="http://qdrant",
            qdrant_collection="chunks",
            embedding_dim=2,
            qdrant_timeout_seconds=1,
            qdrant_api_key="",
        )
        with (
            patch.object(vector_qdrant, "get_settings", return_value=settings),
            patch.object(
                vector_qdrant,
                "embed_texts",
                side_effect=httpx.ReadTimeout("deadline"),
            ) as embed,
            patch.object(vector_qdrant, "_qdrant_request") as request,
        ):
            hits = vector_qdrant.search_semantic_remote(
                query="exact",
                source_scope="kb",
                doc_projection_triples=[("doc-1", "run-1", "projection-1")],
                deadline_monotonic=time.monotonic() + 0.05,
            )

        self.assertEqual(hits, [])
        self.assertGreater(embed.call_args.kwargs["timeout"], 0)
        self.assertLessEqual(embed.call_args.kwargs["timeout"], 0.05)
        request.assert_not_called()

    def test_qdrant_embeds_search_text_but_exposes_only_evidence_text(self):
        settings = SimpleNamespace(qdrant_timeout_seconds=1, qdrant_api_key="", embedding_dim=2)
        captured = {}

        def fake_embed(texts, *, split_gateway_403, split_timeout):
            self.assertTrue(split_gateway_403)
            self.assertTrue(split_timeout)
            captured["texts"] = list(texts)
            return [[0.0, 1.0] for _ in texts], "remote_ok", {"failure_kind": None}

        def fake_request(_method, _url, payload, **_kwargs):
            captured["payload"] = payload
            return 200, {}

        chunk = {
            "chunk_id": "child-1",
            "source_scope": "kb",
            "doc_id": "doc-1",
            "run_id": "run-1",
            "projection_id": "projection-1",
            "source_unit_id": "unit-1",
            "source_ref": {"block_id": "block-1"},
            "evidence_text": "exact evidence",
            "search_text": "Section X exact evidence",
        }
        with (
            patch.object(vector_qdrant, "get_settings", return_value=settings),
            patch.object(vector_qdrant, "embed_texts_with_diagnostics", side_effect=fake_embed),
            patch.object(vector_qdrant, "_qdrant_request", side_effect=fake_request),
        ):
            written = vector_qdrant._upsert_qdrant_points(
                "http://qdrant", "chunks", [chunk], raise_on_error=True
            )

        self.assertEqual(written, 1)
        self.assertEqual(captured["texts"], ["Section X exact evidence"])
        point_payload = captured["payload"]["points"][0]["payload"]
        self.assertEqual(point_payload["text"], "exact evidence")
        self.assertNotIn("search_text", point_payload)
        self.assertEqual(point_payload["projection_id"], "projection-1")
        self.assertEqual(point_payload["source_ref"], {"block_id": "block-1"})

    def test_qdrant_noncanonical_scope_is_exact_and_not_excluded_as_distilled(self):
        settings = SimpleNamespace(
            vector_backend="qdrant",
            qdrant_url="http://qdrant",
            qdrant_collection="chunks",
            embedding_dim=2,
            qdrant_timeout_seconds=1,
            qdrant_api_key="",
        )
        captured = {}

        def fake_request(_method, _url, payload, **_kwargs):
            captured["payload"] = payload
            return 200, {"result": []}

        with (
            patch.object(vector_qdrant, "get_settings", return_value=settings),
            patch.object(vector_qdrant, "_qdrant_request", side_effect=fake_request),
        ):
            vector_qdrant.search_semantic_remote(
                query="exact",
                source_scope="kb",
                lifecycle_scopes=[("doc-1", "approved_derived", "version-1", "hash-1")],
                query_vector=[0.0, 1.0],
                query_vector_is_authoritative=True,
                deadline_monotonic=time.monotonic() + 10,
            )

        query_filter = captured["payload"]["filter"]
        self.assertEqual(
            query_filter["must_not"],
            [{
                "key": "retrieval_tier",
                "match": {"value": "semantic_search_unit"},
            }],
        )
        group = query_filter["must"][1]["should"][0]["must"]
        self.assertIn({"is_empty": {"key": "run_id"}}, group)
        self.assertIn({"is_empty": {"key": "projection_id"}}, group)
        self.assertIn(
            {"key": "lifecycle_identity", "match": {"value": "version-1"}},
            group,
        )
        self.assertIn(
            {"key": "lifecycle_hash", "match": {"value": "hash-1"}},
            group,
        )


if __name__ == "__main__":
    unittest.main()
