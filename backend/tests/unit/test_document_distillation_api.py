from __future__ import annotations

import tempfile
import unittest
import uuid
import json
from pathlib import Path
from unittest.mock import ANY, AsyncMock, MagicMock, patch
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.v1 import document_distillation as api
from app.schemas.auth import CurrentUser
from app.services import document_distillation_operator as operator_service
from app.services import document_distillation_workbench as workbench_service
from app.services.document_distillation_pipeline import DocumentDistillationError
from app.core.storage import StorageKeyError
from app.services.document_parse_orchestrator_service import DocumentParseOrchestratorError


def _admin_user() -> CurrentUser:
    return CurrentUser(
        user_id="admin-test",
        role="admin",
        display_name="Admin",
        auth_method="test",
        access_profile="standard",
        is_clinical_reviewer=True,
    )


def _unauthorized_user() -> CurrentUser:
    raise HTTPException(status_code=401, detail="unauthorized")


def _member_user() -> CurrentUser:
    return CurrentUser(
        user_id="member-test",
        role="member",
        display_name="Member",
        auth_method="test",
        access_profile="standard",
        is_clinical_reviewer=False,
    )


def _client(user_factory=_admin_user) -> TestClient:
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = user_factory
    return TestClient(app, raise_server_exceptions=False)


class DocumentDistillationApiTests(unittest.TestCase):
    def test_document_first_admin_endpoints_reject_member(self) -> None:
        client = _client(_member_user)
        self.assertEqual(403, client.get("/api/v1/document-distillation/workspace").status_code)
        self.assertEqual(403, client.get("/api/v1/document-distillation/documents/doc-1/workspace").status_code)
        self.assertEqual(403, client.post("/api/v1/document-distillation/documents/doc-1/runs/run-1/publish-reviewed-version", json={}).status_code)
        # 一期维持管理员专用: the new save/merge/activity endpoints too.
        self.assertEqual(403, client.get("/api/v1/document-distillation/target-activity-summary").status_code)
        self.assertEqual(403, client.get("/api/v1/document-distillation/documents/doc-1/target-results").status_code)
        self.assertEqual(
            403,
            client.post(
                "/api/v1/document-distillation/documents/doc-1/targeted-derivations/run-1/save-result",
                json={},
            ).status_code,
        )
        self.assertEqual(
            403,
            client.post("/api/v1/document-distillation/documents/doc-1/target-merge/preview", json={}).status_code,
        )
        self.assertEqual(
            403,
            client.post("/api/v1/document-distillation/documents/doc-1/target-merge/publish", json={}).status_code,
        )
        # The library's read-only 文档知识 projection is admin-only too. The page
        # must simply not request it as a member; a 403 in the console would be a
        # broken page, not a working permission boundary.
        self.assertEqual(
            403, client.get("/api/v1/document-distillation/library-projection").status_code
        )


class LibraryProjectionApiTests(unittest.TestCase):
    """The 资料库 file table's 文档知识 column: read-only, bounded, payload-free."""

    def _get(self, query: str = "", **projection_kwargs):
        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        ctx.__exit__.return_value = False
        captured: dict[str, list[str]] = {}

        def _build(_conn, _root, document_ids):
            captured["document_ids"] = list(document_ids)
            return projection_kwargs.get(
                "payload", {"activity": {"running_count": 0, "review_pending_count": 0,
                                         "attention_count": 0, "total_count": 0}, "documents": {}}
            )

        with patch.object(api, "get_conn", return_value=ctx), \
             patch.object(api, "build_library_projection", side_effect=_build):
            response = _client().get(f"/api/v1/document-distillation/library-projection{query}")
        return response, captured, conn

    def test_document_ids_are_deduplicated_and_trimmed(self) -> None:
        response, captured, _ = self._get(
            "?document_id=doc-1&document_id=doc-1&document_id=+doc-2+&document_id="
        )
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(["doc-1", "doc-2"], captured["document_ids"])

    def test_more_than_one_hundred_documents_is_refused(self) -> None:
        query = "?" + "&".join(f"document_id=doc-{index}" for index in range(101))
        response, captured, _ = self._get(query)
        self.assertEqual(400, response.status_code)
        self.assertEqual("too_many_document_ids", response.json()["detail"]["code"])
        self.assertNotIn("document_ids", captured, "the refused request must not reach the service")

    def test_exactly_one_hundred_documents_is_allowed(self) -> None:
        query = "?" + "&".join(f"document_id=doc-{index}" for index in range(100))
        response, captured, _ = self._get(query)
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(100, len(captured["document_ids"]))

    def test_empty_request_still_returns_activity_and_an_empty_map(self) -> None:
        response, captured, _ = self._get()
        self.assertEqual(200, response.status_code)
        self.assertEqual([], captured["document_ids"])
        body = response.json()["data"]
        self.assertEqual(0, body["activity"]["total_count"])
        self.assertEqual({}, body["documents"])

    def test_rendering_the_library_column_never_commits(self) -> None:
        _, _, conn = self._get("?document_id=doc-1")
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    def test_save_result_requires_the_full_server_side_snapshot(self) -> None:
        """No partial snapshot: every drift hash must come back from the client."""
        complete = {
            "expected_scope_hash": "sha256:scope",
            "expected_decisions_hash": "sha256:decisions",
            "expected_parse_run_id": "parse-1",
            "expected_coverage_state_hash": "sha256:coverage",
            "expected_table_asset_hash": "sha256:tables",
        }
        for missing in complete:
            payload = {key: value for key, value in complete.items() if key != missing}
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/targeted-derivations/run-1/save-result",
                json=payload,
            )
            self.assertEqual(422, response.status_code, f"{missing}: {response.text}")

    def test_save_result_commits_and_returns_only_a_summary(self) -> None:
        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        summary = {
            "target_result_id": "result-1",
            "target_run_id": "run-1",
            "document_id": "doc-1",
            "objective_text": "目标 A",
            "status": "saved",
            "stale_reason": None,
            "revision": 2,
            "accepted_item_count": 7,
            "result_payload_hash": "sha256:payload",
            "saved_at": "2026-07-30T00:00:00Z",
            "updated_at": "2026-07-30T00:00:00Z",
            "already_saved": False,
        }
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            api, "get_conn", return_value=ctx
        ), patch.object(api, "_resolve_run_dir", return_value=Path(temporary)), patch.object(
            api, "save_target_result", return_value=summary
        ) as save:
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/targeted-derivations/run-1/save-result",
                json={
                    "expected_scope_hash": "sha256:scope",
                    "expected_decisions_hash": "sha256:decisions",
                    "expected_parse_run_id": "parse-1",
                    "expected_coverage_state_hash": "sha256:coverage",
                    "expected_table_asset_hash": "sha256:tables",
                    "expected_result_revision": 1,
                },
            )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(summary, response.json()["data"])
        # A saved result payload is never returned to the page.
        self.assertNotIn("result_items_json", response.text)
        self.assertEqual(1, save.call_args.kwargs["expected_result_revision"])
        conn.commit.assert_called_once()

    def test_save_result_conflict_is_a_refresh_not_a_success(self) -> None:
        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            api, "get_conn", return_value=ctx
        ), patch.object(api, "_resolve_run_dir", return_value=Path(temporary)), patch.object(
            api, "save_target_result", side_effect=ValueError("target_result_conflict")
        ):
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/targeted-derivations/run-1/save-result",
                json={
                    "expected_scope_hash": "sha256:scope",
                    "expected_decisions_hash": "sha256:decisions",
                    "expected_parse_run_id": "parse-1",
                    "expected_coverage_state_hash": "sha256:coverage",
                    "expected_table_asset_hash": "sha256:tables",
                    "expected_result_revision": 1,
                },
            )
        self.assertEqual(409, response.status_code, response.text)
        self.assertEqual("target_result_conflict", response.json()["detail"]["code"])
        conn.commit.assert_not_called()

    def test_merge_publish_conflict_rolls_back_and_reports_the_stale_preview(self) -> None:
        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "publish_target_merge", side_effect=ValueError("target_merge_conflict")
        ):
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/target-merge/publish",
                json={
                    "target_result_ids": ["result-1"],
                    "expected_current_version_id": None,
                    "expected_merge_hash": "sha256:merge",
                },
            )
        self.assertEqual(409, response.status_code, response.text)
        self.assertEqual("target_merge_conflict", response.json()["detail"]["code"])
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    def test_merge_conflict_selections_use_stable_ids_not_array_indexes(self) -> None:
        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "preview_target_merge", return_value={"merge_hash": "sha256:merge"}
        ) as preview:
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/target-merge/preview",
                json={
                    "target_result_ids": ["result-1", "result-2"],
                    "conflict_selections": [
                        {"conflict_group_id": "conflict_abc", "selected_candidate_ids": ["cand_1"]}
                    ],
                },
            )
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(
            {"conflict_abc": ["cand_1"]}, preview.call_args.kwargs["conflict_selections"]
        )

        # A duplicated group id is a client bug, not a silent last-write-wins.
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "preview_target_merge"
        ):
            duplicated = _client().post(
                "/api/v1/document-distillation/documents/doc-1/target-merge/preview",
                json={
                    "target_result_ids": ["result-1"],
                    "conflict_selections": [
                        {"conflict_group_id": "conflict_abc", "selected_candidate_ids": ["cand_1"]},
                        {"conflict_group_id": "conflict_abc", "selected_candidate_ids": ["cand_2"]},
                    ],
                },
            )
        self.assertEqual(400, duplicated.status_code, duplicated.text)
        self.assertEqual(
            "target_merge_conflict_selection_invalid", duplicated.json()["detail"]["code"]
        )

    def test_merge_preview_keeps_display_text_without_exposing_internal_claim_key(self) -> None:
        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        preview_result = {
            "merge_hash": "sha256:merge",
            "conflict_groups": [
                {
                    "conflict_group_id": "conflict_abc",
                    "candidates": [
                        {
                            "candidate_id": "cand_1",
                            "claim_text": "内部字段会被脱敏",
                            "statement_text": "妊娠期避免丙戊酸。",
                        }
                    ],
                }
            ],
        }
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "preview_target_merge", return_value=preview_result
        ):
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/target-merge/preview",
                json={"target_result_ids": ["result-1"]},
            )
        self.assertEqual(200, response.status_code, response.text)
        candidate = response.json()["data"]["conflict_groups"][0]["candidates"][0]
        self.assertEqual("妊娠期避免丙戊酸。", candidate["statement_text"])
        self.assertNotIn("claim_text", candidate)

    def test_activity_summary_is_read_only_and_counts_unfinished_tasks(self) -> None:
        """The chip counts *tasks*, matching what the queue lists.

        It used to count targets — including saved ones — so the number invited a
        click through to work the queue had no row for.
        """
        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        counts = {
            "running_count": 3,
            "review_pending_count": 2,
            "attention_count": 1,
            "total_count": 6,
        }
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "scan_unfinished_task_counts", return_value=counts
        ):
            response = _client().get("/api/v1/document-distillation/target-activity-summary")
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(counts, response.json()["data"])
        conn.commit.assert_not_called()
        conn.rollback.assert_called_once()

    def _source_chunk_conn(self):
        conn = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = conn
        return conn, ctx

    def test_source_chunks_read_the_db_resolved_identity_and_write_nothing(self) -> None:
        conn, ctx = self._source_chunk_conn()
        source = {
            "source_run_id": "source-current",
            "parse_run_id": "parse-current",
            "source_file_id": "file-current",
            "document_ir_hash": "sha256:ir",
        }
        page = {
            "document_id": "doc-1",
            "source_run_id": "source-current",
            "parse_run_id": "parse-current",
            "total": 314,
            "source_total": 314,
            "matched_total": 314,
            "offset": 20,
            "limit": 20,
            "items": [{"chunk_id": "docsrc_1", "page_no": 3, "paragraph_id": "block:b1:window:1", "chunk_text": "原文"}],
        }
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "resolve_current_source_run", return_value=source
        ) as resolve, patch.object(api, "read_current_source_chunks", return_value=page) as read:
            response = _client().get(
                "/api/v1/document-distillation/documents/doc-1/source-chunks",
                params={"offset": 20, "limit": 20, "source_run_id": "attacker-run", "run_id": "attacker-run"},
            )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(page, response.json()["data"])
        resolve.assert_called_once_with(conn, "doc-1")
        # The identity reaches the reader from the database only; the query
        # string cannot redirect the read to another run.
        self.assertEqual(
            {
                "document_id": "doc-1",
                "source_run_id": "source-current",
                "parse_run_id": "parse-current",
                "source_file_id": "file-current",
                "offset": 20,
                "limit": 20,
                "q": "",
                # No page asked for means no page filter — the whole current
                # source, exactly as before this parameter existed.
                "page_no": None,
            },
            read.call_args.kwargs,
        )
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    def test_source_chunks_pass_the_requested_page_through_and_echo_it_back(self) -> None:
        """The page the caller is on reaches the reader, and comes back named.

        A viewer and this list are only in sync if the response says which page
        it describes; an offset/limit page alone cannot be told apart from a
        stale read of another page.
        """
        conn, ctx = self._source_chunk_conn()
        page = {
            "document_id": "doc-1",
            "source_run_id": "source-current",
            "parse_run_id": "parse-current",
            "total": 2,
            "source_total": 314,
            "matched_total": 2,
            "offset": 0,
            "limit": 20,
            "page_no": 7,
            "items": [{"chunk_id": "docsrc_7", "page_no": 7, "paragraph_id": "block:b7:window:1", "chunk_text": "第七页"}],
        }
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api,
            "resolve_current_source_run",
            return_value={
                "source_run_id": "source-current",
                "parse_run_id": "parse-current",
                "source_file_id": "file-current",
            },
        ), patch.object(api, "read_current_source_chunks", return_value=page) as read:
            response = _client().get(
                "/api/v1/document-distillation/documents/doc-1/source-chunks",
                params={"page_no": 7},
            )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(7, read.call_args.kwargs["page_no"])
        # A page filter is not a search: the two narrow the read independently.
        self.assertEqual("", read.call_args.kwargs["q"])
        self.assertEqual(7, response.json()["data"]["page_no"])
        self.assertEqual(314, response.json()["data"]["source_total"])
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    def test_source_chunks_reject_a_page_below_one_before_touching_the_database(self) -> None:
        """Page 0 is not a page; it is refused at the edge, not read as 'no filter'."""
        conn, ctx = self._source_chunk_conn()
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "resolve_current_source_run"
        ) as resolve, patch.object(api, "read_current_source_chunks") as read:
            client = _client()
            zero = client.get("/api/v1/document-distillation/documents/doc-1/source-chunks", params={"page_no": 0})
            negative = client.get("/api/v1/document-distillation/documents/doc-1/source-chunks", params={"page_no": -3})

        self.assertEqual(422, zero.status_code, zero.text)
        self.assertEqual(422, negative.status_code, negative.text)
        resolve.assert_not_called()
        read.assert_not_called()
        conn.rollback.assert_not_called()

    def test_source_chunk_search_is_trimmed_bounded_and_read_only(self) -> None:
        conn, ctx = self._source_chunk_conn()
        page = {
            "document_id": "doc-1",
            "source_run_id": "source-current",
            "parse_run_id": "parse-current",
            "total": 0,
            "source_total": 314,
            "matched_total": 0,
            "offset": 0,
            "limit": 20,
            "items": [],
        }
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api,
            "resolve_current_source_run",
            return_value={
                "source_run_id": "source-current",
                "parse_run_id": "parse-current",
                "source_file_id": "file-current",
            },
        ), patch.object(api, "read_current_source_chunks", return_value=page) as read:
            client = _client()
            searched = client.get(
                "/api/v1/document-distillation/documents/doc-1/source-chunks",
                params={"q": "  妊娠  "},
            )
            too_long = client.get(
                "/api/v1/document-distillation/documents/doc-1/source-chunks",
                params={"q": "妊" * 201},
            )

        # Zero hits over a real source is an ordinary empty page, never the
        # 409 that tells the user their 原文 index has to be rebuilt.
        self.assertEqual(200, searched.status_code, searched.text)
        self.assertEqual(0, searched.json()["data"]["matched_total"])
        self.assertEqual(314, searched.json()["data"]["source_total"])
        self.assertEqual([], searched.json()["data"]["items"])
        self.assertEqual("妊娠", read.call_args.kwargs["q"])
        self.assertEqual(422, too_long.status_code, too_long.text)
        self.assertEqual(1, read.call_count)
        conn.commit.assert_not_called()

    def test_source_chunks_bound_the_page_size_and_reject_negative_offsets(self) -> None:
        conn, ctx = self._source_chunk_conn()
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "resolve_current_source_run"
        ) as resolve, patch.object(api, "read_current_source_chunks") as read:
            client = _client()
            over = client.get("/api/v1/document-distillation/documents/doc-1/source-chunks", params={"limit": 101})
            zero = client.get("/api/v1/document-distillation/documents/doc-1/source-chunks", params={"limit": 0})
            negative = client.get("/api/v1/document-distillation/documents/doc-1/source-chunks", params={"offset": -1})

        self.assertEqual(422, over.status_code, over.text)
        self.assertEqual(422, zero.status_code, zero.text)
        self.assertEqual(422, negative.status_code, negative.text)
        resolve.assert_not_called()
        read.assert_not_called()

    def test_source_chunks_fail_closed_with_stable_codes(self) -> None:
        conn, ctx = self._source_chunk_conn()
        with patch.object(api, "get_conn", return_value=ctx), patch.object(
            api, "resolve_current_source_run", side_effect=ValueError("source_run_not_ready")
        ):
            missing_run = _client().get("/api/v1/document-distillation/documents/doc-1/source-chunks")

        conn2, ctx2 = self._source_chunk_conn()
        with patch.object(api, "get_conn", return_value=ctx2), patch.object(
            api, "resolve_current_source_run", return_value={"source_run_id": "r", "parse_run_id": "p", "source_file_id": "f"}
        ), patch.object(
            api, "read_current_source_chunks", side_effect=ValueError("document_source_index_unavailable")
        ):
            no_index = _client().get("/api/v1/document-distillation/documents/doc-1/source-chunks")

        conn3, ctx3 = self._source_chunk_conn()
        with patch.object(api, "get_conn", return_value=ctx3), patch.object(
            api, "resolve_current_source_run", side_effect=ValueError("distilled_document_not_found")
        ):
            no_document = _client().get("/api/v1/document-distillation/documents/doc-1/source-chunks")

        self.assertEqual(404, missing_run.status_code, missing_run.text)
        self.assertEqual("document_source_run_not_found", missing_run.json()["detail"]["code"])
        self.assertEqual(409, no_index.status_code, no_index.text)
        self.assertEqual("document_source_index_unavailable", no_index.json()["detail"]["code"])
        self.assertEqual(404, no_document.status_code, no_document.text)
        self.assertEqual("distilled_document_not_found", no_document.json()["detail"]["code"])
        for failed_conn in (conn, conn2, conn3):
            failed_conn.commit.assert_not_called()
            failed_conn.rollback.assert_called_once()

    def test_source_chunks_are_admin_only(self) -> None:
        self.assertEqual(
            403,
            _client(_member_user).get("/api/v1/document-distillation/documents/doc-1/source-chunks").status_code,
        )

    def test_targeted_create_maps_route_drift_to_stable_configuration_error(self) -> None:
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api,
            "create_targeted_derivation",
            side_effect=DocumentDistillationError("targeted_model_route_drift"),
        ):
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/targeted-derivations",
                json={
                    "objective_text": "提取妊娠期推荐",
                    "objective_hash": "sha256:objective",
                    "source_run_id": "source-1",
                    "parse_run_id": "parse-1",
                    "document_ir_hash": "sha256:ir",
                    "selected_structure_node_ids": ["node-1"],
                    "model_transmission_authorized": True,
                },
            )

        self.assertEqual(409, response.status_code, response.text)
        self.assertEqual(
            {
                "code": "targeted_model_route_drift",
                "message": "文档定向整理模型路由已经变化，请刷新范围并重新授权。",
            },
            response.json()["detail"],
        )
        conn.commit.assert_not_called()

    def test_targeted_reauthorize_commits_the_explicit_model_consent(self) -> None:
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        result = {
            "document_id": "doc-1",
            "run_id": "targeted-1",
            "reauthorization_id": "model-reauthorization-1",
            "failed_unit_count": 2,
            "preserved_completed_unit_count": 14,
            "resolved_model": {"model_alias": "qwen3.6-35b"},
        }
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api,
            "reauthorize_targeted_derivation",
            return_value=result,
        ) as reauthorize:
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/targeted-derivations/targeted-1/reauthorize-model",
                json={},
            )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(result, response.json()["data"])
        # Retry changes no version, so it carries no version guard at all.
        self.assertEqual(
            {
                "document_id": "doc-1",
                "run_id": "targeted-1",
                "reauthorized_by": "admin-test",
            },
            reauthorize.call_args.kwargs,
        )
        conn.commit.assert_called_once()

    def test_discard_needs_no_current_version_guard(self) -> None:
        """A target superseded by another publish must still be able to leave."""
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api,
            "get_document",
            return_value={"document_id": "doc-1"},
        ), patch.object(
            api,
            "set_targeted_status",
            return_value={"run_id": "targeted-1", "targeted_status": "discarded", "document_id": "doc-1"},
        ) as discard:
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/targeted-derivations/targeted-1/discard",
                json={},
            )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("discarded", response.json()["data"]["targeted_status"])
        # Only the named run's own manifest is written, still bound to this document.
        self.assertEqual(("targeted-1", "discarded"), discard.call_args.args)
        self.assertEqual({"expected_document_id": "doc-1"}, discard.call_args.kwargs)
        conn.commit.assert_not_called()

    def test_discard_rejects_a_smuggled_version_guard(self) -> None:
        response = _client().post(
            "/api/v1/document-distillation/documents/doc-1/targeted-derivations/targeted-1/discard",
            json={"expected_current_version_id": "version-1"},
        )
        self.assertEqual(422, response.status_code, response.text)

    def test_content_decisions_require_an_explicit_decision_snapshot(self) -> None:
        missing = _client().patch(
            "/api/v1/document-distillation/runs/run-1/content-decisions",
            json={"decisions": [{"item_id": "item-1", "action": "accept"}]},
        )
        self.assertEqual(422, missing.status_code, missing.text)

        with tempfile.TemporaryDirectory() as temporary, patch.object(
            api, "_resolve_run_dir", return_value=Path(temporary)
        ), patch.object(
            api,
            "load_pipeline_manifest",
            return_value={"artifact_mode": api.SCOPE_ARTIFACT_MODE},
        ), patch.object(
            api,
            "save_human_content_decisions",
            return_value={"complete": False, "decisions_hash": "sha256:next"},
        ) as save:
            response = _client().patch(
                "/api/v1/document-distillation/runs/run-1/content-decisions",
                json={
                    "expected_decisions_hash": "sha256:current",
                    "decisions": [{"item_id": "item-1", "action": "accept"}],
                },
            )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("sha256:next", response.json()["data"]["decisions_hash"])
        self.assertEqual("sha256:current", save.call_args.kwargs["expected_decisions_hash"])

    def test_review_items_hand_back_the_snapshot_a_save_must_return(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            api, "_resolve_run_dir", return_value=Path(temporary)
        ), patch.object(api, "review_items_summary", return_value=[]), patch.object(
            api, "human_decisions_hash", return_value="sha256:current"
        ):
            response = _client().get(
                "/api/v1/document-distillation/runs/run-1/review-items"
            )
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("sha256:current", response.json()["data"]["decisions_hash"])

    def test_current_derived_without_a_published_version_is_an_empty_200(self) -> None:
        """The 当前整理结果 tab is always enterable, so this must not be an error."""
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        payload = {
            "document_id": "doc-1",
            "document_title": "妊娠期用药共识",
            "current_version": None,
            "objective": None,
            "source": None,
            "sections": [],
            "item_count": 0,
        }
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api,
            "get_current_derived_document",
            return_value=payload,
        ):
            response = _client().get(
                "/api/v1/document-distillation/documents/doc-1/current-derived"
            )
        self.assertEqual(200, response.status_code, response.text)
        self.assertIsNone(response.json()["data"]["current_version"])
        self.assertEqual([], response.json()["data"]["sections"])

    def test_publish_reviewed_version_rolls_back_preview_and_commits_apply(self) -> None:
        preview_conn = MagicMock()
        apply_conn = MagicMock()
        preview_ctx = MagicMock(); preview_ctx.__enter__.return_value = preview_conn
        apply_ctx = MagicMock(); apply_ctx.__enter__.return_value = apply_conn
        result = {"document_id": "doc-1", "version_id": "version-1", "projected_kb_doc_id": "distilled-kb-1", "chunk_count": 3, "accepted_count": 3, "decisions_hash": "sha256:d", "already_applied": False}
        def finalize_after_commit(value):
            self.assertTrue(apply_conn.commit.called)
            return value

        with patch.object(api, "get_conn", side_effect=[preview_ctx, apply_ctx]), patch.object(api, "_resolve_run_dir", return_value=Path("run-1")), patch.object(api, "load_pipeline_manifest", return_value={"run_kind": "legacy"}), patch.object(api, "publish_reviewed_distillation_version", return_value=result), patch.object(api, "finalize_deferred_semantic_projection", side_effect=finalize_after_commit):
            preview = _client().post("/api/v1/document-distillation/documents/doc-1/runs/run-1/publish-reviewed-version", json={"apply": False, "expected_current_version_id": None})
            applied = _client().post("/api/v1/document-distillation/documents/doc-1/runs/run-1/publish-reviewed-version", json={"apply": True, "expected_current_version_id": None, "expected_parse_run_id": "parse-1", "expected_coverage_state_hash": "sha256:coverage", "expected_table_asset_hash": "sha256:tables"})
        self.assertEqual(200, preview.status_code, preview.text)
        self.assertTrue(preview.json()["data"]["rolled_back"])
        preview_conn.rollback.assert_called_once()
        preview_conn.commit.assert_not_called()
        self.assertEqual(200, applied.status_code, applied.text)
        apply_conn.commit.assert_called_once()

    def test_targeted_publish_manifest_sync_failure_keeps_committed_success(self) -> None:
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        result = {
            "document_id": "doc-1",
            "version_id": "version-1",
            "projected_kb_doc_id": "distilled-kb-1",
            "chunk_count": 1,
            "accepted_count": 1,
            "decisions_hash": "sha256:d",
            "already_applied": False,
        }

        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api,
            "_resolve_run_dir",
            return_value=Path("target-1"),
        ), patch.object(
            api,
            "load_pipeline_manifest",
            return_value={"run_kind": "targeted_derivation"},
        ), patch.object(
            api,
            "publish_reviewed_distillation_version",
            return_value=result,
        ), patch.object(
            api,
            "set_targeted_status",
            side_effect=OSError("disk unavailable"),
        ), patch.object(
            api.logger,
            "exception",
        ) as log_exception, patch.object(
            api,
            "finalize_deferred_semantic_projection",
            side_effect=lambda value: value,
        ):
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/runs/target-1/publish-reviewed-version",
                json={
                    "apply": True,
                    "expected_current_version_id": None,
                },
            )

        self.assertEqual(200, response.status_code, response.text)
        self.assertTrue(response.json()["data"]["committed"])
        self.assertEqual(
            "targeted_status_manifest_sync_failed",
            response.json()["data"]["artifact_sync_warning"],
        )
        conn.commit.assert_called_once()
        log_exception.assert_called_once()

    def test_publish_requires_explicit_nullable_current_version_guard(self) -> None:
        response = _client().post(
            "/api/v1/document-distillation/documents/doc-1/runs/run-1/publish-reviewed-version",
            json={"apply": False},
        )
        self.assertEqual(422, response.status_code, response.text)

    def test_current_derived_keeps_reviewable_evidence_and_disables_cache(self) -> None:
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        payload = {
            "document_id": "doc-1",
            "sections": [
                {
                    "section": "妊娠期",
                    "items": [
                        {
                            "statement_text": "应监测血药浓度。",
                            "evidence": [{"quote_text": "原文证据"}],
                        }
                    ],
                }
            ],
        }
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api,
            "get_current_derived_document",
            return_value=payload,
        ):
            response = _client().get(
                "/api/v1/document-distillation/documents/doc-1/current-derived"
            )
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("no-store", response.headers["cache-control"])
        self.assertEqual("妊娠期", response.json()["data"]["sections"][0]["section"])
        self.assertEqual(
            "原文证据",
            response.json()["data"]["sections"][0]["items"][0]["evidence"][0]["quote_text"],
        )

    def test_intake_queues_source_parse_without_running_preflight_in_request(self) -> None:
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        file_row = {
            "file_id": "file-1",
            "file_sha256": "sha256:file",
            "original_name": "source.txt",
        }
        document = {
            "document_id": "doc-1",
            "logical_source_key": "source-file:sha256:file",
        }
        manifest = {"source_id": "source-1", "source_title": "测试文档"}
        enqueue = AsyncMock(return_value={"stage": "queued", "job_id": "job-1"})
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            api,
            "get_conn",
            return_value=conn_ctx,
        ), patch.object(api, "_resolve_run_dir", return_value=Path(temporary) / "run-1"), patch.object(
            api,
            "save_uploaded_files",
            return_value={"files": [{"file_id": "file-1"}]},
        ), patch.object(api, "resolve_uploaded_file_id", return_value="file-1"), patch.object(
            api,
            "fetch_one",
            return_value=file_row,
        ), patch.object(api, "create_document", return_value=document), patch.object(
            api,
            "create_run_manifest",
            return_value=manifest,
        ), patch.object(api, "bind_document_governance"), patch.object(
            api,
            "enqueue_document_distillation",
            enqueue,
        ), patch.object(api, "prepare_preflight") as preflight:
            response = _client().post(
                "/api/v1/document-distillation/intakes",
                data={
                    "source_title": "测试文档",
                    "source_authority": "测试来源",
                    "parse_strategy": "fast",
                },
                files={"file": ("source.txt", b"source", "text/plain")},
            )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("queued", response.json()["data"]["stage"])
        preflight.assert_not_called()
        enqueue.assert_awaited_once_with(ANY)

    def _library_intake(
        self,
        *,
        resolved,
        enqueue=None,
        file_row=...,
        path_effect=None,
        plan_effect=None,
        path_return=None,
        canonical=None,
        canonical_effect=None,
    ):
        # `...` means "use the default row"; an explicit None means the file row
        # is genuinely missing, which must surface as 404.
        # The happy path needs a source that really exists on disk, since intake
        # now refuses to commit a document for bytes it cannot read.
        holder = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        holder.write(b"%PDF-1.4 test")
        holder.close()
        default_source = Path(holder.name)
        self.addCleanup(lambda: default_source.unlink(missing_ok=True))
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        file_row = file_row if file_row is not ... else {
            "file_id": "file-1",
            "file_sha256": "sha256:file",
            "original_name": "guideline.pdf",
            "owner_user_id": "admin-test",
            "visibility_scope": "user",
            "lifecycle_status": "active",
        }
        enqueue = enqueue or AsyncMock(return_value={"stage": "queued", "job_id": "job-1"})
        self.captured = {}

        def _create_run_manifest(run_dir, **kwargs):
            self.captured["manifest_kwargs"] = kwargs
            return {"source_id": "source-1", "source_title": "指南"}

        with tempfile.TemporaryDirectory() as temporary, patch.object(
            api, "get_conn", return_value=conn_ctx
        ), patch.object(
            api, "_resolve_run_dir", return_value=Path(temporary) / "run-new"
        ), patch.object(api, "save_uploaded_files") as uploaded, patch.object(
            api, "fetch_one", return_value=file_row
        ), patch.object(
            api, "resolve_document_knowledge_for_file", return_value=resolved
        ), patch.object(
            api, "create_document", return_value={
                "document_id": "doc-1",
                "logical_source_key": "source-file:sha256:file",
            }
        ) as created, patch.object(
            api, "get_document", return_value={
                "document_id": "doc-1",
                "logical_source_key": "source-file:sha256:file",
            }
        ), patch.object(
            api, "create_run_manifest", side_effect=_create_run_manifest
        ), patch.object(api, "bind_document_governance"), patch.object(
            api,
            "require_local_path",
            **(
                {"side_effect": path_effect}
                if path_effect
                else {"return_value": path_return or default_source}
            ),
        ), patch.object(
            api,
            "build_parse_plan",
            **({"side_effect": plan_effect} if plan_effect else {"return_value": {}}),
        ), patch.object(
            api, "enqueue_document_distillation", enqueue
        ), patch.object(
            api,
            "_ensure_canonical_source_ingest",
            **(
                {"side_effect": canonical_effect}
                if canonical_effect
                else {
                    "return_value": canonical
                    or {"doc_id": "kbdoc-1", "stage": "queued", "request_id": "dir_1"}
                }
            ),
        ) as canonical_ingest:
            response = _client().post(
                "/api/v1/document-distillation/library-files/file-1/intake",
                json={
                    "source_title": "指南",
                    "source_doc_type": "guideline",
                    "source_authority": "his",
                    "source_clearance": "local_only",
                    "parse_strategy": "fast",
                },
            )
        self.uploaded = uploaded
        self.enqueue = enqueue
        self.created = created
        self.canonical_ingest = canonical_ingest
        return response

    def test_library_intake_reuses_the_existing_file_and_never_uploads_again(self) -> None:
        """The whole point of the library entry: one file row, reused. A second
        upload would create a duplicate 资料库 record for the same bytes."""
        response = self._library_intake(
            resolved={
                "relationship_status": "unlinked",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 0,
            }
        )

        self.assertEqual(200, response.status_code, response.text)
        self.uploaded.assert_not_called()
        self.canonical_ingest.assert_called_once()
        self.assertEqual(
            "file-1", self.canonical_ingest.call_args.kwargs["file_row"]["file_id"]
        )

    def test_library_intake_no_longer_creates_a_second_source_ingest(self) -> None:
        """Phase 4/7: 建立文档知识 stopped meaning "parse this file again".

        The canonical document owns the only parse and the only index, so intake
        must not mint a `run_kind='source_ingest'` run over the same bytes.
        """
        response = self._library_intake(
            resolved={
                "relationship_status": "unlinked",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 0,
            }
        )

        self.assertEqual(200, response.status_code, response.text)
        self.assertNotIn("manifest_kwargs", self.captured)
        self.enqueue.assert_not_awaited()
        data = response.json()["data"]
        self.assertIsNone(data["run_id"])
        self.assertEqual("kbdoc-1", data["source_document_id"])
        self.assertEqual("dir_1", data["ingest_request_id"])
        self.assertEqual("queued", data["stage"])

    def test_library_intake_links_the_workbench_document_to_the_canonical_one(self) -> None:
        """D2 reverses the ownership: the workbench document references the
        canonical document rather than the parse run depending on it."""
        self._library_intake(
            resolved={
                "relationship_status": "unlinked",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 0,
            }
        )

        self.assertEqual(
            "kbdoc-1", self.created.call_args.kwargs["source_document_id"]
        )

    def test_library_intake_reports_an_already_served_document_as_ready(self) -> None:
        """Re-ingesting a document that already has an active version would
        allocate a pointless new parse version."""
        response = self._library_intake(
            resolved={
                "relationship_status": "unlinked",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 0,
            },
            canonical={"doc_id": "kbdoc-1", "stage": "source_ready", "request_id": None},
        )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("source_ready", response.json()["data"]["stage"])

    def test_library_intake_opens_a_ready_document_without_enqueuing_again(self) -> None:
        response = self._library_intake(
            resolved={
                "relationship_status": "ready",
                "document_id": "doc-1",
                "run_id": None,
                "run_state": None,
                "exact_document_count": 1,
                "hash_candidate_count": 1,
            }
        )

        self.assertEqual(200, response.status_code, response.text)
        data = response.json()["data"]
        self.assertEqual("doc-1", data["document_id"])
        self.assertTrue(data["reused_existing_document"])
        self.assertEqual("source_ready", data["stage"])
        self.enqueue.assert_not_awaited()

    def test_library_intake_recovers_the_existing_run_instead_of_making_a_second(self) -> None:
        enqueue = AsyncMock(return_value={"stage": "queued", "job_id": "job-2"})
        response = self._library_intake(
            resolved={
                "relationship_status": "recoverable_run",
                "document_id": "doc-1",
                "run_id": "run-existing",
                "run_state": "prepared_no_job",
                "exact_document_count": 1,
                "hash_candidate_count": 1,
            },
            enqueue=enqueue,
        )

        self.assertEqual(200, response.status_code, response.text)
        data = response.json()["data"]
        self.assertEqual("run-existing", data["run_id"])
        self.assertEqual("retried_existing_run", data["recovery_action"])
        enqueue.assert_awaited_once_with("run-existing", retry=True)

    def test_library_intake_rebuilds_source_when_the_run_artifacts_are_gone(self) -> None:
        """`recoverable_run` with no run_id means the binding survives only as a
        parse row. There is no run to retry, so recovery ensures the canonical
        ingest for the *existing* document — never a second workbench document,
        and no longer a second source-ingest run."""
        response = self._library_intake(
            resolved={
                "relationship_status": "recoverable_run",
                "document_id": "doc-1",
                "run_id": None,
                "run_state": "no_run_artifact",
                "exact_document_count": 1,
                "hash_candidate_count": 1,
            },
        )

        self.assertEqual(200, response.status_code, response.text)
        data = response.json()["data"]
        self.assertEqual("doc-1", data["document_id"])
        self.assertTrue(data["reused_existing_document"])
        self.assertEqual("created_orphan_recovery_run", data["recovery_action"])
        self.assertEqual("kbdoc-1", data["source_document_id"])
        self.created.assert_not_called()
        self.canonical_ingest.assert_called_once()
        self.enqueue.assert_not_awaited()

    def test_library_intake_rejects_bad_files_before_touching_the_document(self) -> None:
        """File, permission and lifecycle checks must all fire before any run
        directory is created or any document content is handed onward."""
        base = {
            "file_id": "file-1",
            "file_sha256": "sha256:file",
            "original_name": "guideline.pdf",
            "owner_user_id": "admin-test",
            "visibility_scope": "user",
            "lifecycle_status": "active",
        }
        cases = [
            ("source_type_unsupported", 400, {**base, "original_name": "sheet.xlsx"}),
            ("source_file_inactive", 409, {**base, "lifecycle_status": "archived"}),
            ("source_file_forbidden", 403, {**base, "owner_user_id": "somebody-else"}),
            ("source_file_forbidden", 403, {**base, "visibility_scope": "system"}),
            ("source_file_not_found", 404, None),
        ]
        for code, expected_status, file_row in cases:
            with self.subTest(code=code):
                resolver = MagicMock()
                with patch.object(api, "resolve_document_knowledge_for_file", resolver):
                    response = self._library_intake(
                        resolved={
                            "relationship_status": "unlinked",
                            "document_id": None,
                            "run_id": None,
                            "run_state": None,
                            "exact_document_count": 0,
                            "hash_candidate_count": 0,
                        },
                        file_row=file_row,
                    )
                self.assertEqual(expected_status, response.status_code, response.text)
                self.assertIn(code, response.text)
                self.enqueue.assert_not_awaited()

    def test_library_intake_refuses_to_requeue_a_terminal_run(self) -> None:
        """`recoverable_run` also carries runs that failed for good. Retrying one
        rewrites its terminal stage back to `queued` and destroys the error that
        explains what happened — the resolver already distinguishes them via
        run_state, so the API must honour it."""
        enqueue = AsyncMock()
        response = self._library_intake(
            resolved={
                "relationship_status": "recoverable_run",
                "document_id": "doc-1",
                "run_id": "run-terminal",
                "run_state": "terminal_not_recoverable",
                "exact_document_count": 1,
                "hash_candidate_count": 1,
            },
            enqueue=enqueue,
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("document_knowledge_run_not_recoverable", response.text)
        enqueue.assert_not_awaited()

    def test_library_intake_reports_a_stable_retryable_error_when_enqueue_fails(self) -> None:
        """Redis being unreachable must not surface as an opaque 500: the file and
        the canonical document survive, so the client needs to know this is worth
        retrying."""
        from fastapi import HTTPException

        response = self._library_intake(
            resolved={
                "relationship_status": "unlinked",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 0,
            },
            canonical_effect=HTTPException(
                status_code=503,
                detail={"error": "ingest_queue_unavailable"},
            ),
        )

        self.assertEqual(503, response.status_code, response.text)
        self.assertIn("ingest_queue_unavailable", response.text)

    def test_library_intake_reports_binding_drift_distinctly(self) -> None:
        """A manifest that has drifted from its document row is a different problem
        from "this file maps to several documents", and the plan freezes a separate
        code for it so the user is told to re-check the binding rather than to pick
        one of several documents."""
        response = self._library_intake(
            resolved={
                "relationship_status": "ambiguous",
                "document_id": None,
                "run_id": "run-1",
                "run_state": "binding_drift",
                "exact_document_count": 1,
                "hash_candidate_count": 1,
            }
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("document_knowledge_binding_drift", response.text)
        self.enqueue.assert_not_awaited()

    def test_library_intake_rejects_an_unreadable_source_before_creating_anything(self) -> None:
        """`storage_status` is a cached projection; only resolving the path proves
        the bytes are there. Committing a document for a file that cannot be read
        leaves a permanent identity whose parse can only ever fail."""
        unlinked = {
            "relationship_status": "unlinked",
            "document_id": None,
            "run_id": None,
            "run_state": None,
            "exact_document_count": 0,
            "hash_candidate_count": 0,
        }
        response = self._library_intake(
            resolved=unlinked, path_effect=StorageKeyError("STORAGE_KEY_MISSING")
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("source_file_unavailable", response.text)
        self.created.assert_not_called()
        self.enqueue.assert_not_awaited()

    def test_library_intake_rejects_a_resolvable_but_missing_blob(self) -> None:
        """`require_local_path` resolves a path; it does not prove the bytes are
        there — strict mode returns the storage path unconditionally, and legacy
        mode falls back to it when neither candidate exists. `build_parse_plan`
        only inspects the suffix. So a deleted blob would sail through both checks
        and only fail in the worker, after the document is already committed."""
        missing = Path("/tmp/definitely-not-here-%s.pdf" % uuid.uuid4().hex)
        self.assertFalse(missing.exists())
        response = self._library_intake(
            resolved={
                "relationship_status": "unlinked",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 0,
            },
            path_return=missing,
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("source_file_unavailable", response.text)
        self.created.assert_not_called()
        self.assertNotIn("manifest_kwargs", self.captured)
        self.enqueue.assert_not_awaited()

    def test_library_intake_rejects_a_directory_masquerading_as_a_source(self) -> None:
        """`exists()` is not enough: a directory exists but has no bytes to parse."""
        with tempfile.TemporaryDirectory() as tmp:
            response = self._library_intake(
                resolved={
                    "relationship_status": "unlinked",
                    "document_id": None,
                    "run_id": None,
                    "run_state": None,
                    "exact_document_count": 0,
                    "hash_candidate_count": 0,
                },
                path_return=Path(tmp),
            )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn("source_file_unavailable", response.text)
        self.created.assert_not_called()

    def test_library_intake_rejects_unauthorized_external_ocr_before_creating_anything(self) -> None:
        """An external parse strategy without OCR authorisation fails in the
        worker today. It must fail here, before a document exists."""
        unlinked = {
            "relationship_status": "unlinked",
            "document_id": None,
            "run_id": None,
            "run_state": None,
            "exact_document_count": 0,
            "hash_candidate_count": 0,
        }
        response = self._library_intake(
            resolved=unlinked,
            plan_effect=DocumentParseOrchestratorError("ocr_transmission_not_authorized"),
        )

        self.assertGreaterEqual(response.status_code, 400)
        self.assertIn("ocr_transmission_not_authorized", response.text)
        self.created.assert_not_called()
        self.enqueue.assert_not_awaited()

    def test_library_intake_opens_a_ready_document_even_if_the_blob_is_gone(self) -> None:
        """The parsed source lives independently of the original upload, so a
        missing blob must not block opening an already-established document."""
        response = self._library_intake(
            resolved={
                "relationship_status": "ready",
                "document_id": "doc-1",
                "run_id": None,
                "run_state": None,
                "exact_document_count": 1,
                "hash_candidate_count": 1,
            },
            path_effect=StorageKeyError("STORAGE_KEY_MISSING"),
        )

        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("source_ready", response.json()["data"]["stage"])

    def test_library_intake_refuses_an_unproven_identity(self) -> None:
        """Same bytes as an existing document, but nothing proves this file is its
        source. Guessing here would re-point someone else's document."""
        response = self._library_intake(
            resolved={
                "relationship_status": "identity_unproven",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 1,
            }
        )

        self.assertEqual(409, response.status_code, response.text)
        self.assertIn(
            "document_knowledge_file_identity_unproven", response.text
        )
        self.enqueue.assert_not_awaited()

    def test_multipart_intake_keeps_the_bound_run_when_enqueue_fails(self) -> None:
        """The document row is committed before enqueue. Deleting the run
        directory on an enqueue failure leaves a committed document with no
        source, no job and no artifacts to recover from — the exact orphan the
        recovery contract exists to prevent."""
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        enqueue = AsyncMock(side_effect=RuntimeError("redis down"))
        with tempfile.TemporaryDirectory() as temporary:
            run_dir = Path(temporary) / "run-1"
            run_dir.mkdir()
            (run_dir / "source_manifest.json").write_text("{}", encoding="utf-8")
            with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
                api, "_resolve_run_dir", return_value=run_dir
            ), patch.object(
                api, "save_uploaded_files", return_value={"files": [{"file_id": "file-1"}]}
            ), patch.object(
                api, "resolve_uploaded_file_id", return_value="file-1"
            ), patch.object(
                api,
                "fetch_one",
                return_value={
                    "file_id": "file-1",
                    "file_sha256": "sha256:file",
                    "original_name": "source.txt",
                },
            ), patch.object(
                api,
                "create_document",
                return_value={
                    "document_id": "doc-1",
                    "logical_source_key": "source-file:sha256:file",
                },
            ), patch.object(
                api, "create_run_manifest", return_value={"source_title": "测试文档"}
            ), patch.object(api, "bind_document_governance"), patch.object(
                api, "enqueue_document_distillation", enqueue
            ):
                response = _client().post(
                    "/api/v1/document-distillation/intakes",
                    data={"source_title": "测试文档", "source_authority": "测试来源"},
                    files={"file": ("source.txt", b"source", "text/plain")},
                )

            self.assertGreaterEqual(response.status_code, 400)
            self.assertTrue(
                run_dir.exists(),
                "run directory was deleted, leaving the committed document unrecoverable",
            )
            self.assertTrue((run_dir / "source_manifest.json").exists())

    def test_library_intake_creates_no_workbench_document_when_enqueue_fails(self) -> None:
        """The library entry no longer owns a run directory, so the contract it
        has to hold is narrower: a queue outage must surface as a retryable 503
        and must not leave a half-built workbench document behind."""
        from fastapi import HTTPException

        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        enqueue = AsyncMock()
        with tempfile.TemporaryDirectory() as temporary:
            run_dir = Path(temporary) / "run-new"
            run_dir.mkdir()
            (run_dir / "source_manifest.json").write_text("{}", encoding="utf-8")
            real_source = Path(temporary) / "source.pdf"
            real_source.write_bytes(b"%PDF-1.4 test")
            with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
                api, "_resolve_run_dir", return_value=run_dir
            ), patch.object(api, "save_uploaded_files"), patch.object(
                api,
                "fetch_one",
                return_value={
                    "file_id": "file-1",
                    "file_sha256": "sha256:file",
                    "original_name": "guideline.pdf",
                    "owner_user_id": "admin-test",
                    "visibility_scope": "user",
                    "lifecycle_status": "active",
                },
            ), patch.object(
                api,
                "resolve_document_knowledge_for_file",
                return_value={
                    "relationship_status": "unlinked",
                    "document_id": None,
                    "run_id": None,
                    "run_state": None,
                    "exact_document_count": 0,
                    "hash_candidate_count": 0,
                },
            ), patch.object(
                api,
                "create_document",
                return_value={
                    "document_id": "doc-1",
                    "logical_source_key": "source-file:sha256:file",
                },
            ) as created, patch.object(
                api, "create_run_manifest", return_value={"source_title": "指南"}
            ) as manifest, patch.object(api, "bind_document_governance"), patch.object(
                api, "require_local_path", return_value=real_source
            ), patch.object(api, "build_parse_plan", return_value={}), patch.object(
                api, "enqueue_document_distillation", enqueue
            ), patch.object(
                api,
                "_ensure_canonical_source_ingest",
                side_effect=HTTPException(
                    status_code=503, detail={"error": "ingest_queue_unavailable"}
                ),
            ):
                response = _client().post(
                    "/api/v1/document-distillation/library-files/file-1/intake",
                    json={"source_title": "指南", "source_authority": "his"},
                )

            self.assertEqual(503, response.status_code, response.text)
            self.assertIn("ingest_queue_unavailable", response.text)
            # The canonical ingest is ensured *before* any workbench identity is
            # committed, so a queue outage leaves nothing half-built.
            created.assert_not_called()
            manifest.assert_not_called()
            enqueue.assert_not_awaited()

    def test_server_generated_run_id_is_safe_and_not_user_supplied(self) -> None:
        first = api._new_run_id()  # noqa: SLF001 - intake identity contract
        second = api._new_run_id()  # noqa: SLF001 - intake identity contract
        self.assertRegex(first, r"^distill-[0-9]{8}-[a-f0-9]{10}$")
        self.assertNotEqual(first, second)

    def test_publish_skill_kb_delegates_and_commits_only_on_apply(self) -> None:
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        result = {
            "document_id": "doc-1",
            "version_id": "version-1",
            "projected_kb_doc_id": "distilled-kb-1",
            "projection_hash": "sha256:projection",
            "item_count": 2,
            "chunk_count": 3,
            "status": "searchable",
            "dry_run": False,
            "already_applied": False,
        }
        def finalize_after_commit(value):
            self.assertTrue(conn.commit.called)
            return value

        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api,
            "project_current_version_to_skill_kb",
            return_value=result,
        ) as project, patch.object(api, "finalize_deferred_semantic_projection", side_effect=finalize_after_commit):
            response = _client().post(
                "/api/v1/document-distillation/documents/doc-1/versions/version-1/publish-skill-kb",
                json={"apply": True},
            )
        self.assertEqual(200, response.status_code, response.text)
        project.assert_called_once_with(conn, document_id="doc-1", version_id="version-1", apply=True, defer_semantic=True)
        conn.commit.assert_called_once()
        self.assertNotIn("quote_text", response.text)

    def test_source_coverage_get_survives_missing_legacy_file(self) -> None:
        run_dir = api.WORKBENCH_ROOT / "coverage-db-only"
        run_dir.mkdir(parents=True)
        conn = MagicMock()
        conn_ctx = MagicMock(); conn_ctx.__enter__.return_value = conn
        ledger = {
            "schema_version": "document_source_coverage/v1",
            "parse_run_id": "parse-1",
            "coverage_state_hash": "sha256:coverage",
            "coverage_complete": False,
            "metrics": {"blocking_unit_count": 1},
            "units": [],
        }
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api, "load_source_coverage_ledger", return_value=({"parse_run_id": "parse-1", "table_asset_hash": "sha256:tables", "parse_status": "success"}, ledger)
        ), patch.object(api, "fetch_all", return_value=[]):
            response = _client().get("/api/v1/document-distillation/runs/coverage-db-only/coverage")
        self.assertEqual(200, response.status_code, response.text)
        data = response.json()["data"]
        self.assertIsNone(data["coverage"])
        self.assertEqual("sha256:coverage", data["source_coverage"]["coverage_state_hash"])

    def test_source_coverage_put_is_strict_and_conflicts_are_409(self) -> None:
        extra = _client().put(
            "/api/v1/document-distillation/runs/coverage-run/coverage",
            json={
                "expected_coverage_state_hash": "sha256:old",
                "updates": [{
                    "coverage_unit_id": "unit-1",
                    "coverage_status": "no_eligible_knowledge",
                    "reason": "",
                    "candidate_item_ids_json": ["forbidden"],
                }],
            },
        )
        self.assertEqual(422, extra.status_code, extra.text)

        conn = MagicMock()
        conn_ctx = MagicMock(); conn_ctx.__enter__.return_value = conn
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api, "load_source_coverage_ledger", side_effect=DocumentParseOrchestratorError("coverage_state_conflict")
        ):
            conflict = _client().put(
                "/api/v1/document-distillation/runs/coverage-run/coverage",
                json={
                    "expected_coverage_state_hash": "sha256:old",
                    "updates": [{"coverage_unit_id": "unit-1", "coverage_status": "no_eligible_knowledge", "reason": ""}],
                },
            )
        self.assertEqual(409, conflict.status_code, conflict.text)
        self.assertEqual("coverage_state_conflict", conflict.json()["detail"]["code"])
        self.assertIn("刷新概览", conflict.json()["detail"]["message"])

    def test_repair_revision_summary_never_returns_proposal_or_decision_payloads(self) -> None:
        from app.api.v1.document_distillation import _repair_revision_summary

        summary = _repair_revision_summary({
            "repair_revision_id": "repair_rev_1",
            "status": "draft",
            "proposal_hash": "sha256:proposal",
            "proposal_json": '{"claim_text":"private","quote_text":"private"}',
            "decision_json": '{"review_note":"private"}',
        })
        encoded = json.dumps(summary)
        self.assertIn("proposal_hash", encoded)
        self.assertNotIn("proposal_json", encoded)
        self.assertNotIn("decision_json", encoded)
        self.assertNotIn("private", encoded)

    def test_typed_repair_rejects_client_supplied_source_text_before_service(self) -> None:
        response = _client().post(
            "/api/v1/document-distillation/runs/repair-run/remediation-cases/case-1/repair-revisions",
            json={
                "repair_type": "claim_correction",
                "target_item_id": "item-1",
                "claim_text": "Corrected statement",
                "evidence_selections": [{"kind": "approved_ref", "item_id": "item-1", "ref_index": 0}],
                "quote_text": "client supplied source must be rejected",
            },
        )
        self.assertEqual(400, response.status_code, response.text)
        self.assertEqual("repair_request_invalid", response.json()["detail"]["code"])

    def test_repair_context_keeps_full_source_text_but_not_internal_quote_keys(self) -> None:
        conn = MagicMock()
        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        context = {
            "case": {"case_id": "case-1", "status": "reported"},
            "question_text": "Question",
            "answer_text": "Answer",
            "target_items": [{"statement_text": "Knowledge", "source_refs": [{"source_text": "Complete verified source paragraph"}]}],
            "structural_candidates": [],
            "repair_revisions": [],
        }
        with patch.object(api, "get_conn", return_value=conn_ctx), patch.object(
            api,
            "load_remediation_repair_context",
            return_value=context,
        ), patch.object(api, "fetch_one", return_value={"run_id": "repair-run"}):
            response = _client().get(
                "/api/v1/document-distillation/runs/repair-run/remediation-cases/case-1/repair-context"
            )
        self.assertEqual(200, response.status_code, response.text)
        self.assertIn("Complete verified source paragraph", response.text)
        self.assertNotIn("quote_text", response.text)
        conn.rollback.assert_called_once()

    def test_approve_and_activate_commits_knowledge_then_refreshes_projection(self) -> None:
        knowledge_conn = MagicMock()
        projection_conn = MagicMock()
        first_ctx = MagicMock(); first_ctx.__enter__.return_value = knowledge_conn
        second_ctx = MagicMock(); second_ctx.__enter__.return_value = projection_conn
        activation = {
            "repair_revision_id": "repair-rev-1",
            "status": "activated",
            "projection_previously_published": True,
            "document_id": "doc-1",
            "version_id": "version-1",
        }
        with patch.object(api, "get_conn", side_effect=[first_ctx, second_ctx]), patch.object(
            api,
            "approve_and_activate_repair_revision",
            return_value=activation,
        ), patch.object(api, "fetch_one", return_value={"run_id": "repair-run"}), patch.object(
            api,
            "refresh_existing_skill_projection_after_repair",
            return_value={"projection_status": "searchable", "projection_searchable": True, "retrieval_mode": "lexical_only"},
        ):
            response = _client().post(
                "/api/v1/document-distillation/runs/repair-run/repair-revisions/repair-rev-1/approve-and-activate",
                json={"note": "Reviewed"},
            )
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("activated", response.json()["data"]["knowledge_status"])
        self.assertEqual("searchable", response.json()["data"]["projection_status"])
        knowledge_conn.commit.assert_called_once()
        projection_conn.commit.assert_called_once()
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.old_repo_root = api.ROOT
        self.old_root = api.WORKBENCH_ROOT
        self.old_operator_root = operator_service.ROOT
        self.old_workbench_root = workbench_service.ROOT
        api.ROOT = Path(self.tmp.name)
        api.WORKBENCH_ROOT = api.ROOT / "storage" / "document-distillation-workbench"
        operator_service.ROOT = api.ROOT
        workbench_service.ROOT = api.ROOT

    def tearDown(self) -> None:
        api.ROOT = self.old_repo_root
        api.WORKBENCH_ROOT = self.old_root
        operator_service.ROOT = self.old_operator_root
        workbench_service.ROOT = self.old_workbench_root
        self.tmp.cleanup()

    def test_unauthorized_request_rejected_before_run_id_resolution(self) -> None:
        client = _client(_unauthorized_user)
        response = client.get("/api/v1/document-distillation/runs/bad..id/status")
        self.assertEqual(response.status_code, 401)
        self.assertFalse(api.WORKBENCH_ROOT.exists())

    def test_invalid_run_ids_are_rejected(self) -> None:
        client = _client()
        for run_id in ["bad..id", "bad$id"]:
            response = client.get(f"/api/v1/document-distillation/runs/{run_id}/status")
            self.assertEqual(response.status_code, 400, run_id)
            payload = response.json()
            self.assertEqual(payload["detail"]["code"], "invalid_run_id")

        with self.assertRaises(HTTPException) as dotdot_exc:
            api._resolve_run_dir("..")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(dotdot_exc.exception.status_code, 400)

        with self.assertRaises(HTTPException) as dot_exc:
            api._resolve_run_dir(".")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(dot_exc.exception.status_code, 400)

        with self.assertRaises(HTTPException) as abs_exc:
            api._resolve_run_dir("/tmp/outside")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(abs_exc.exception.status_code, 400)

        with self.assertRaises(HTTPException) as slash_exc:
            api._resolve_run_dir("nested/path")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(slash_exc.exception.status_code, 400)

    def test_symlink_escape_is_rejected(self) -> None:
        root = api.WORKBENCH_ROOT
        root.mkdir(parents=True)
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (root / "escape").symlink_to(outside, target_is_directory=True)

        with self.assertRaises(HTTPException) as ctx:
            api._resolve_run_dir("escape")  # noqa: SLF001 - security boundary unit test
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(ctx.exception.detail["code"], "run_path_forbidden")

    def test_prepare_materializes_manifest_packet_and_prompt_under_safe_root(self) -> None:
        client = _client()
        response = client.post(
            "/api/v1/document-distillation/runs/sample-guideline/prepare",
            json={
                "source_manifest": {
                    "source_id": "sample-guideline",
                    "source_doc_type": "guideline",
                    "source_title": "Sample Guideline",
                    "source_authority": "sample-guideline",
                },
                "source_packet_text": "- source_title: Sample Guideline\n\n## Section\n- paragraph_id: p1\n- locator: p1\n- page: 1\n- verbatim_from_pdf_except_whitespace_normalization: true\n\nA source sentence.",
                "prompt_text": "Extract evidence-grounded knowledge items.",
                "model_profile": {"distillation_model": {"model_or_agent": "codex-test"}},
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()["data"]
        self.assertEqual(payload["run_id"], "sample-guideline")
        run_dir = api.WORKBENCH_ROOT / "sample-guideline"
        self.assertTrue((run_dir / "source_manifest.json").exists())
        self.assertTrue((run_dir / "source_packet.md").exists())
        self.assertTrue((run_dir / "distillation_prompt.md").exists())
        encoded = response.text
        self.assertNotIn("quote_text", encoded)
        self.assertNotIn("claim_text", encoded)

    def test_prepare_rejects_manifest_paths_outside_workbench_root(self) -> None:
        client = _client()
        response = client.post(
            "/api/v1/document-distillation/runs/bad-manifest/prepare",
            json={
                "source_manifest": {
                    "source_id": "bad-manifest",
                    "source_doc_type": "guideline",
                    "source_packet_path": "/etc/passwd",
                    "prompt_path": "/etc/passwd",
                }
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "run_path_forbidden")

    def test_status_uses_stable_error_codes_without_internal_paths(self) -> None:
        client = _client()
        ghost_path = api.WORKBENCH_ROOT / "broken-manifest" / "ghost.md"
        response = client.post(
            "/api/v1/document-distillation/runs/broken-manifest/prepare",
            json={
                "source_manifest": {
                    "source_id": "broken-manifest",
                    "source_doc_type": "guideline",
                    "source_packet_path": ghost_path.as_posix(),
                    "prompt_path": ghost_path.as_posix(),
                }
            },
        )
        self.assertGreaterEqual(response.status_code, 400)

        status_response = client.get("/api/v1/document-distillation/runs/broken-manifest/status")
        self.assertEqual(status_response.status_code, 200, status_response.text)
        encoded = status_response.text
        self.assertNotIn(self.tmp.name, encoded)
        self.assertNotIn("ghost.md", encoded)
        reasons = status_response.json()["data"]["blocking_reasons"]
        self.assertIn("source_manifest_invalid:file_missing", reasons)

    def test_export_review_pack_requires_collection_id_query(self) -> None:
        client = _client()
        response = client.post("/api/v1/document-distillation/runs/sample/export-db-review-pack", json={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "collection_id_required")

    def test_apply_review_missing_decision_pack_returns_stable_400(self) -> None:
        client = _client()
        response = client.post("/api/v1/document-distillation/runs/sample/apply-review", json={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "decision_pack_required")
        self.assertEqual(response.json()["detail"]["message"], "decision_pack_required")

    def test_source_grounding_missing_collection_id_returns_stable_400(self) -> None:
        client = _client()
        response = client.get("/api/v1/document-distillation/runs/sample/source-grounding")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "collection_id_required")

    def test_workbench_storage_root_is_gitignored(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        ignore_text = (repo_root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("storage/document-distillation-workbench/", ignore_text.splitlines())

    def test_models_response_exposes_registry_metadata_without_provider_endpoint(self) -> None:
        client = _client()
        with patch.object(
            api,
            "list_registry",
            return_value={
                "models": [
                    {
                        "model_id": "model-1",
                        "model_alias": "strong",
                        "model_name": "strong-v1",
                        "display_name": "Strong",
                        "provider_id": "provider-1",
                        "status": "enabled",
                        "capabilities": ["chat"],
                        "api_base": "https://secret-provider.example/v1",
                    }
                ],
                "model_registry_enabled": "true",
            },
        ), patch.object(api, "get_conn") as get_conn_mock:
            get_conn_mock.return_value.__enter__.return_value = SimpleNamespace(rollback=lambda: None)
            response = client.get("/api/v1/document-distillation/models")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["models"][0]["model_id"], "model-1")
        self.assertNotIn("secret-provider", response.text)
        self.assertNotIn("api_base", response.text)

    def test_multi_unit_status_is_redacted_and_uses_pipeline_state(self) -> None:
        run_dir = api.WORKBENCH_ROOT / "v3c-run"
        run_dir.mkdir(parents=True)
        (run_dir / "source_manifest.json").write_text(
            json.dumps(
                {
                    "artifact_mode": "multi_unit_v1",
                    "source_id": "doc-1",
                    "source_title": "Safe title",
                    "source_doc_type": "guideline",
                    "source_clearance": "local_only",
                    "parse_strategy": "fast",
                    "review_mode": "human_only",
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "run_state.json").write_text(
            json.dumps({"stage": "distilling", "status": "running", "progress_percent": 42}),
            encoding="utf-8",
        )
        response = _client().get("/api/v1/document-distillation/runs/v3c-run/status")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["next_action"], "refresh")
        self.assertNotIn("quote_text", response.text)
        self.assertNotIn("source_packet_text", response.text)

    def test_scope_status_uses_pipeline_state_and_requires_scope_confirmation(self) -> None:
        run_dir = api.WORKBENCH_ROOT / "scope-run"
        run_dir.mkdir(parents=True)
        (run_dir / "source_manifest.json").write_text(
            json.dumps(
                {
                    "artifact_mode": "scope_driven_v1",
                    "source_id": "doc-1",
                    "source_title": "Safe title",
                    "source_doc_type": "guideline",
                    "source_clearance": "local_only",
                    "parse_strategy": "fast",
                    "review_mode": "human_only",
                }
            ),
            encoding="utf-8",
        )
        (run_dir / "run_state.json").write_text(json.dumps({"stage": "scope_pending", "status": "ready"}), encoding="utf-8")
        response = _client().get("/api/v1/document-distillation/runs/scope-run/status")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["next_action"], "confirm_scope")

    def test_scope_endpoint_delegates_confirmed_server_structure_ids(self) -> None:
        with patch.object(api, "confirm_distillation_scope", return_value={"unit_count": 16, "scope": {"mode": "full"}}) as confirm:
            response = _client().put(
                "/api/v1/document-distillation/runs/scope-run/scope",
                json={"mode": "full", "desired_outlets": ["source_rag_only"]},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["unit_count"], 16)
        self.assertEqual(confirm.call_args.kwargs["confirmed_by"], "admin-test")

    def test_protected_evidence_detail_is_admin_only_and_no_store(self) -> None:
        client = _client()
        detail = {
            "item_id": "item-1",
            "item_type": "recommendation",
            "subject": {},
            "claim_text": "Derived claim",
            "condition_expression": {},
            "required_facts": [],
            "source_refs": [{"quote_text": "Verbatim source", "quote_hash": "sha256:x"}],
        }
        with patch.object(api, "protected_item_detail", return_value=detail):
            response = client.get("/api/v1/document-distillation/runs/v3c-run/review-items/item-1/evidence")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertIn("Verbatim source", response.text)
        unauthorized = _client(_unauthorized_user).get("/api/v1/document-distillation/runs/v3c-run/review-items/item-1/evidence")
        self.assertEqual(unauthorized.status_code, 401)

    def test_preflight_errors_use_stable_code_without_provider_details(self) -> None:
        client = _client()
        with patch.object(api, "prepare_preflight", side_effect=DocumentDistillationError("model_registry_required", "https://provider.example/key")):
            response = client.post("/api/v1/document-distillation/runs/v3c-run/preflight", json={})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "model_registry_required")
        self.assertNotIn("provider.example", response.text)


if __name__ == "__main__":
    unittest.main()
