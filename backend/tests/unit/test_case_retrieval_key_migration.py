from __future__ import annotations

import asyncio
import unittest
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


class TestCaseRetrievalKeyMigration(unittest.TestCase):
    @patch("app.retrieval.pg_qdrant_stack.upsert_semantic_chunks")
    @patch("app.retrieval.pg_qdrant_stack.upsert_retrieval_chunks")
    @patch("app.retrieval.pg_qdrant_stack.ensure_pg_schema")
    def test_index_case_chunks_uses_case_snapshot_key(
        self,
        mock_ensure_schema,
        mock_upsert_retrieval,
        mock_upsert_semantic,
    ) -> None:
        from app.retrieval.pg_qdrant_stack import index_case_chunks

        mock_ensure_schema.return_value = True

        count = index_case_chunks(
            case_id="case-1",
            case_version=3,
            run_id="run-1",
            chunks=[
                {
                    "chunk_id": "case_0",
                    "file_id": "file-1",
                    "doc_title": "case-a.pdf",
                    "page_no": 1,
                    "paragraph_id": "p1_1",
                    "text": "阿司匹林 100mg qd",
                }
            ],
            doc_title="retry-case",
        )

        self.assertEqual(count, 1)
        payload = mock_upsert_retrieval.call_args.args[0]
        self.assertEqual(payload[0]["chunk_id"], "case-1::v3::case_0")
        self.assertEqual(payload[0]["case_id"], "case-1")
        self.assertEqual(payload[0]["case_version"], 3)
        self.assertEqual(payload[0]["run_id"], "run-1")
        self.assertEqual(payload[0]["file_id"], "file-1")
        self.assertEqual(payload[0]["doc_title"], "case-a.pdf")
        mock_upsert_semantic.assert_called_once()

    def test_chunk_and_index_preserves_case_file_metadata(self) -> None:
        from app.graph.nodes.chunk_and_index import chunk_and_index

        state = {
            "parsed_pages": [
                {
                    "file_id": "file-1",
                    "file_name": "case-a.pdf",
                    "file_order": 1,
                    "page_no": 2,
                    "global_page_no": 5,
                    "text": "第一页段落。\n\n第二段落。",
                    "source": "text_layer",
                }
            ],
            "patient_context": {"manual_notes": "人工备注"},
            "flags": {"insufficient_info": False, "blocked": False},
        }

        out = chunk_and_index(state)

        physical_chunk = next(item for item in out["chunks"] if item.get("paragraph_id") != "manual_notes")
        manual_chunk = next(item for item in out["chunks"] if item.get("paragraph_id") == "manual_notes")

        self.assertEqual(physical_chunk["file_id"], "file-1")
        self.assertEqual(physical_chunk["file_name"], "case-a.pdf")
        self.assertEqual(physical_chunk["file_order"], 1)
        self.assertEqual(physical_chunk["page_no"], 2)
        self.assertEqual(physical_chunk["global_page_no"], 5)
        self.assertEqual(physical_chunk["doc_title"], "case-a.pdf")
        self.assertIsNone(manual_chunk["page_no"])
        self.assertIsNone(manual_chunk["global_page_no"])

    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote", return_value=[])
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts", return_value=[])
    def test_search_case_hybrid_passes_case_snapshot_filters(
        self,
        mock_search_fts,
        mock_search_semantic,
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_case_hybrid

        search_case_hybrid(case_id="case-1", case_version=3, query="阿司匹林", top_k=12)

        self.assertEqual(mock_search_fts.call_args.kwargs["case_id"], "case-1")
        self.assertEqual(mock_search_fts.call_args.kwargs["case_version"], 3)
        self.assertEqual(mock_search_semantic.call_args.kwargs["case_id"], "case-1")
        self.assertEqual(mock_search_semantic.call_args.kwargs["case_version"], 3)

    @patch("app.retrieval.pg_fts.ensure_pg_schema", return_value=True)
    @patch("app.retrieval.pg_fts.pg_available", return_value=True)
    @patch("app.retrieval.pg_fts._connect")
    def test_pg_fts_case_search_uses_case_id_and_version(
        self,
        mock_connect,
        _mock_available,
        _mock_schema,
    ) -> None:
        from app.retrieval.pg_fts import search_retrieval_chunks_fts

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        search_retrieval_chunks_fts(
            "阿司匹林",
            source_scope="case",
            case_id="case-1",
            case_version=3,
            limit=10,
        )

        executed_sql = mock_cursor.execute.call_args.args[0]
        sql_params = mock_cursor.execute.call_args.args[1]
        self.assertIn("case_id = %s", executed_sql)
        self.assertIn("case_version = %s", executed_sql)
        self.assertIn("case-1", sql_params)
        self.assertIn(3, sql_params)

    @patch("app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True)
    @patch("app.retrieval.vector_qdrant._embed", return_value=[0.1] * 1024)
    @patch("app.retrieval.vector_qdrant._qdrant_request")
    @patch("app.retrieval.vector_qdrant.get_settings")
    def test_qdrant_case_search_uses_case_id_and_version(
        self,
        mock_settings,
        mock_request,
        _mock_embed,
        _mock_ensure,
    ) -> None:
        from app.retrieval.vector_qdrant import search_semantic_remote

        mock_settings.return_value = MagicMock(
            vector_backend="qdrant",
            qdrant_url="http://localhost:6333",
            qdrant_collection="test",
        )
        mock_request.return_value = (200, {"result": []})

        search_semantic_remote(
            query="阿司匹林",
            source_scope="case",
            case_id="case-1",
            case_version=3,
            limit=10,
        )

        payload = mock_request.call_args.args[2]
        must_filters = payload["filter"]["must"]
        self.assertIn({"key": "case_id", "match": {"value": "case-1"}}, must_filters)
        self.assertIn({"key": "case_version", "match": {"value": 3}}, must_filters)


class TestReviewRetryUsesCaseSnapshot(unittest.TestCase):
    @patch("app.services.review_service.create_review_queued", new_callable=AsyncMock, return_value=("run-2", "queued"))
    @patch("app.services.review_service.fetch_all", return_value=[{"file_id": "f1"}])
    @patch("app.services.review_service.get_settings")
    @patch("app.services.review_service.fetch_one")
    def test_retry_review_reuses_existing_case_id(
        self,
        mock_fetch_one,
        mock_settings,
        _mock_fetch_all,
        mock_create_queued,
    ) -> None:
        from app.services.review_service import retry_review_queued

        mock_settings.return_value = SimpleNamespace(feature_retry_inherit_snapshot=True)
        mock_fetch_one.side_effect = [
            {
                "case_id": "case-1",
                "runtime_options_json": '{"_user_id": "alice", "strict_mode": true}',
                "review_types_json": '["stroke_medication_review"]',
                "skill_ids_json": '["skill-1"]',
                "selected_skills_json": json.dumps(
                    [
                        {
                            "snapshot_schema_version": "v1",
                            "skill_id": "skill-1",
                            "skill_version_id": "sv-1",
                            "product_id": "medication_analysis_case_review",
                            "runtime_adapter": "clinical_case",
                            "capability_type": "medication_analysis",
                            "sequence_no": 0,
                            "attempt_no": 1,
                            "authoring_bundle_snapshot": {
                                "launch_contract": {"result_surface": "review_detail"}
                            },
                        }
                    ]
                ),
            },
            {
                "case_name": "test",
                "patient_id_masked": "anon",
                "source_type": "other",
                "visit_date": None,
                "patient_context_json": "{}",
                "case_version": 3,
            },
        ]

        asyncio.run(retry_review_queued(MagicMock(), "run-1", user_id="bob"))

        self.assertEqual(mock_create_queued.call_args.kwargs["user_id"], "alice")
        self.assertEqual(mock_create_queued.call_args.kwargs["case_id_override"], "case-1")

    @patch("app.services.review_service.fetch_all", return_value=[])
    @patch("app.services.review_service.fetch_one")
    def test_build_workflow_state_prefers_run_snapshot_version(
        self,
        mock_fetch_one,
        _mock_fetch_all,
    ) -> None:
        from app.services.review_service import _build_workflow_state

        mock_fetch_one.side_effect = [
            {
                "run_id": "run-1",
                "case_id": "case-1",
                "case_snapshot_version": 4,
                "runtime_options_json": '{"_user_id":"alice"}',
                "review_types_json": '["stroke_medication_review"]',
            },
            {
                "case_id": "case-1",
                "case_version": 2,
                "patient_context_json": "{}",
            },
        ]

        state = _build_workflow_state(MagicMock(), "run-1")

        self.assertEqual(state["case_id"], "case-1")
        self.assertEqual(state["case_version"], 4)


if __name__ == "__main__":
    unittest.main()
