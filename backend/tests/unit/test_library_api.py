"""Tests for PR6: Library file & folder management APIs.

Covers:
- File list pagination, filter combos, visibility enforcement
- Patch (rename, move, archive/restore)
- Soft delete
- References
- Reprocess
- Folder CRUD
- Non-empty folder delete rejection
"""
from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Optional
from unittest.mock import ANY, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

for mod_name in ("arq", "arq.constants", "qdrant_client", "qdrant_client.models"):
    if mod_name not in sys.modules:
        sys.modules[mod_name] = types.ModuleType(mod_name)
_arq_consts = sys.modules["arq.constants"]
if not hasattr(_arq_consts, "default_queue_name"):
    _arq_consts.default_queue_name = "arq:queue"  # type: ignore[attr-defined]
if not hasattr(_arq_consts, "health_check_key_suffix"):
    _arq_consts.health_check_key_suffix = "health-check"  # type: ignore[attr-defined]

from app.services.library_file_service import (
    _attach_latest_ingest_request_fields,
    _visibility_where,
    _check_write_permission,
    _serialize_library_file_row,
    archive_duplicate_file_groups,
    list_library_files,
    list_duplicate_file_groups,
    get_file_or_raise,
    patch_library_file,
    soft_delete_file,
    get_file_references,
    reprocess_file,
)
from app.services.library_folder_service import (
    list_folders,
    create_folder,
    rename_folder,
    delete_folder,
)
from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser


_FILE_SVC = "app.services.library_file_service"
_FOLDER_SVC = "app.services.library_folder_service"
_ADMIN_USER = CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test")
_MEMBER_USER = CurrentUser(user_id="member-1", role="member", display_name="Member", auth_method="test")


def _mock_conn():
    conn = MagicMock()
    conn.commit = MagicMock()
    return conn


def _user_file(user_id="u1", **overrides):
    """Build a file row owned by user_id for test mocks."""
    base = {
        "file_id": "f1", "lifecycle_status": "active",
        "visibility_scope": "user", "owner_user_id": user_id,
    }
    base.update(overrides)
    return base


def _system_file(**overrides):
    """Build a system-scope file row for test mocks."""
    base = {
        "file_id": "f1", "lifecycle_status": "active",
        "visibility_scope": "system", "owner_user_id": "admin",
    }
    base.update(overrides)
    return base


def _make_library_app(*, user: Optional[CurrentUser] = None, conn=None) -> FastAPI:
    import app.api.v1.library as lib_mod

    app = FastAPI()
    app.include_router(lib_mod.router, prefix="/api/v1")
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    if conn is not None:
        app.dependency_overrides[get_db] = lambda: conn
    return app


# ─── Router import smoke test ────────────────────────────────────────


class TestRouterImport(unittest.TestCase):
    """Verify that the library router module loads without errors."""

    def test_import_library_router(self):
        import app.api.v1.library as lib_mod
        self.assertTrue(hasattr(lib_mod, "router"))


class TestSavedArtifactsRouteOrder(unittest.TestCase):
    def test_saved_artifacts_route_beats_file_id_catchall(self):
        app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.list_saved_artifacts", return_value={"items": []}) as mock_list, \
                patch("app.api.v1.library.get_file_or_raise") as mock_get_file:
            resp = client.get("/api/v1/library/files/saved-artifacts?run_id=run-1")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"success": True, "data": {"items": []}, "error": None})
        mock_list.assert_called_once()
        mock_get_file.assert_not_called()


class TestParsedContentRoutes(unittest.TestCase):
    def test_file_reader_can_open_verified_document_structure(self):
        app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        payload = {"nodes": [{"label": "1.1"}], "units": [], "next_cursor": None}
        with patch(
            "app.api.v1.library.get_file_or_raise",
            return_value=_user_file("member-1", doc_id="doc-1"),
        ) as get_file, patch(
            "app.api.v1.library.get_document_structure", return_value=payload
        ):
            response = client.get("/api/v1/library/files/f1/document-structure")

        self.assertEqual(200, response.status_code)
        self.assertEqual(payload, response.json()["data"])
        self.assertEqual("member-1", get_file.call_args.kwargs["user_id"])
        self.assertFalse(get_file.call_args.kwargs["is_admin"])

    def test_file_reader_can_open_unified_parsed_content(self):
        app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        payload = {"items": [{"kind": "text", "text": "source"}], "next_cursor": None}
        with patch("app.api.v1.library.get_file_or_raise", return_value=_user_file("member-1")) as get_file, \
                patch("app.api.v1.library.list_parsed_content", return_value=payload):
            response = client.get("/api/v1/library/files/f1/parsed-content")

        self.assertEqual(200, response.status_code)
        self.assertEqual(payload, response.json()["data"])
        self.assertEqual("member-1", get_file.call_args.kwargs["user_id"])
        self.assertFalse(get_file.call_args.kwargs["is_admin"])

    def test_candidate_asset_is_resolved_server_side_from_the_active_version(self):
        for full_page in (False, True):
            app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
            client = TestClient(app, raise_server_exceptions=False)
            candidate = {
                "page_no": 4,
                "bbox": [92, 618, 904, 893],
                "bbox_space": "mineru_normalized_1000",
            }
            with patch(
                "app.api.v1.library.get_file_or_raise",
                return_value=_user_file("member-1"),
            ), patch(
                "app.api.v1.library.get_structure_candidate", return_value=candidate
            ) as resolve_candidate, patch(
                "app.api.v1.library.render_structure_candidate_asset",
                return_value=(b"png", "sha256:asset"),
            ) as render:
                response = client.get(
                    "/api/v1/library/files/f1/parsed-content/candidates/mineru_p4_i22/asset" + ("?full_page=true" if full_page else "")
                )

            self.assertEqual(200, response.status_code)
            self.assertEqual(b"png", response.content)
            self.assertEqual("sha256:asset", response.headers["x-asset-sha256"])
            resolve_candidate.assert_called_once_with(
                ANY,
                ANY,
                source_item_id="mineru_p4_i22",
            )
            render.assert_called_once_with(ANY, candidate, full_page=full_page)

    def test_candidate_asset_maps_unavailable_source_to_422(self):
        from app.services.document_parsed_content_service import ParsedContentError

        app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        with patch(
            "app.api.v1.library.get_file_or_raise",
            return_value=_user_file("member-1"),
        ), patch(
            "app.api.v1.library.get_structure_candidate",
            return_value={"source_item_id": "mineru_p4_i22"},
        ), patch(
            "app.api.v1.library.render_structure_candidate_asset",
            side_effect=ParsedContentError("candidate_asset_unavailable", status=422),
        ):
            response = client.get(
                "/api/v1/library/files/f1/parsed-content/candidates/mineru_p4_i22/asset"
            )

        self.assertEqual(422, response.status_code)
        self.assertEqual("candidate_asset_unavailable", response.json()["detail"])

    def test_create_structure_repair_requires_admin_and_owner_or_system_scope(self):
        body = {
            "source_item_id": "mineru_p4_i22",
            "expected_parse_run_id": "parse-1",
            "expected_document_ir_hash": "sha256:ir",
            "expected_raw_artifact_hash": "sha256:raw",
            "expected_candidate_hash": "sha256:candidate",
            "caption": ["表4"],
            "matrix": [["危险因素", "建议"], ["呼吸衰竭", "使用PPIs"]],
            "footnote": [],
        }
        member_app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        with patch("app.api.v1.library.create_table_structure_repair") as create:
            member_response = TestClient(member_app, raise_server_exceptions=False).post(
                "/api/v1/library/files/f1/parsed-content/structure-repairs",
                json=body,
            )
        self.assertEqual(403, member_response.status_code)
        create.assert_not_called()

        admin_app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        admin_client = TestClient(admin_app, raise_server_exceptions=False)
        with patch(
            "app.api.v1.library.get_file_or_raise",
            return_value=_user_file("another-owner"),
        ), patch("app.api.v1.library.create_table_structure_repair") as create:
            foreign_response = admin_client.post(
                "/api/v1/library/files/f1/parsed-content/structure-repairs",
                json=body,
            )
        self.assertEqual(403, foreign_response.status_code)
        self.assertEqual("STRUCTURE_REPAIR_FORBIDDEN", foreign_response.json()["detail"])
        create.assert_not_called()

        result = {"repair_id": "repair-1", "request_id": "request-1", "status": "queued"}
        for row in (_user_file("admin-1", doc_id="doc-1"), _system_file(owner_user_id="system", doc_id="doc-1")):
            with self.subTest(scope=row["visibility_scope"]), patch(
                "app.api.v1.library.get_file_or_raise", return_value=row,
            ), patch(
                "app.api.v1.library.create_table_structure_repair", return_value=result
            ) as create:
                response = admin_client.post(
                    "/api/v1/library/files/f1/parsed-content/structure-repairs",
                    json=body,
                )
                self.assertEqual(202, response.status_code)
                self.assertEqual(result, response.json()["data"])
                self.assertEqual("admin-1", create.call_args.kwargs["created_by"])
                self.assertEqual(body["matrix"], create.call_args.kwargs["payload"]["matrix"])

    def test_local_table_endpoints_require_admin_and_document_access(self):
        from backend.tests.unit.test_document_local_table_repair import edit_grid, payload, decision

        url = "/api/v1/library/files/f1/parsed-content/local-table-repairs/"
        member = TestClient(_make_library_app(user=_MEMBER_USER, conn=_mock_conn()))
        admin = TestClient(_make_library_app(user=_ADMIN_USER, conn=_mock_conn()))
        for endpoint, body, status in (
            ("preview", {"edit": edit_grid()}, 200),
            ("confirm", decision(payload(edit_grid())).model_dump(), 202),
        ):
            with self.subTest(endpoint=endpoint), patch(f"app.api.v1.library.local_table.{endpoint}") as call:
                self.assertEqual(403, member.post(url + endpoint, json=body).status_code)
                with patch("app.api.v1.library.get_file_or_raise", return_value=_user_file("another-owner")):
                    self.assertEqual(403, admin.post(url + endpoint, json=body).status_code)
                call.assert_not_called()
                call.return_value = {"status": "test"}
                with patch("app.api.v1.library.get_file_or_raise", return_value=_system_file(doc_id="doc-1")):
                    self.assertEqual(status, admin.post(url + endpoint, json=body).status_code)
                self.assertEqual(call.call_args.args[-1], "admin-1")

    def test_structure_repair_status_requires_admin_and_owner_or_system_scope(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        result = {"repair_id": "repair-1", "status": "active"}
        path = "/api/v1/library/files/f1/parsed-content/structure-repairs/repair-1"
        system_row = _system_file(owner_user_id="system", doc_id="doc-1")
        for row in (_user_file("admin-1", doc_id="doc-1"), system_row):
            with self.subTest(scope=row["visibility_scope"]), patch(
                "app.api.v1.library.get_file_or_raise", return_value=row,
            ), patch(
                "app.api.v1.library.get_structure_repair", return_value=result
            ) as get_repair:
                response = client.get(path)
                self.assertEqual(200, response.status_code)
                self.assertEqual(result, response.json()["data"])
                get_repair.assert_called_once_with(ANY, row, repair_id="repair-1")

        member_client = TestClient(_make_library_app(user=_MEMBER_USER, conn=_mock_conn()))
        for denied_client, row, detail in (
            (client, _user_file("another-owner"), "STRUCTURE_REPAIR_FORBIDDEN"),
            (member_client, system_row, "requires admin role"),
        ):
            with self.subTest(detail=detail), patch(
                "app.api.v1.library.get_file_or_raise", return_value=row,
            ), patch("app.api.v1.library.get_structure_repair") as get_repair:
                response = denied_client.get(path)
                self.assertEqual(403, response.status_code)
                self.assertEqual(detail, response.json()["detail"])
                get_repair.assert_not_called()

    def test_structure_repair_routes_map_missing_or_changed_source(self):
        from app.services.document_parsed_content_service import ParsedContentError

        body = {
            "source_item_id": "mineru_p4_i22",
            "expected_parse_run_id": "parse-1",
            "expected_document_ir_hash": "sha256:ir",
            "expected_raw_artifact_hash": "sha256:raw",
            "expected_candidate_hash": "sha256:candidate",
            "caption": [],
            "matrix": [["危险因素", "建议"], ["呼吸衰竭", "使用PPIs"]],
            "footnote": [],
        }
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        with patch(
            "app.api.v1.library.get_file_or_raise",
            side_effect=ValueError("FILE_NOT_FOUND"),
        ):
            post_missing = client.post(
                "/api/v1/library/files/missing/parsed-content/structure-repairs",
                json=body,
            )
            get_missing = client.get(
                "/api/v1/library/files/missing/parsed-content/structure-repairs/repair-1"
            )
        self.assertEqual(404, post_missing.status_code)
        self.assertEqual(404, get_missing.status_code)

        with patch(
            "app.api.v1.library.get_file_or_raise",
            return_value=_user_file("admin-1", doc_id="doc-1"),
        ), patch(
            "app.api.v1.library.create_table_structure_repair",
            side_effect=ParsedContentError("structure_candidate_not_found", status=404),
        ):
            candidate_gone = client.post(
                "/api/v1/library/files/f1/parsed-content/structure-repairs",
                json=body,
            )
        self.assertEqual(404, candidate_gone.status_code)
        self.assertEqual("structure_candidate_not_found", candidate_gone.json()["detail"])

    def test_structure_repair_returns_source_location_detail(self):
        from app.services.document_structure_repair_service import (
            DocumentStructureRepairError,
        )

        body = {
            "source_item_id": "mineru_p4_i22",
            "expected_parse_run_id": "parse-1",
            "expected_document_ir_hash": "sha256:ir",
            "expected_raw_artifact_hash": "sha256:raw",
            "expected_candidate_hash": "sha256:candidate",
            "caption": [],
            "matrix": [["危险因素", "建议"], ["呼吸衰竭", "使用PPIs"]],
            "footnote": [],
        }
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        detail = {
            "code": "source_text_not_verified",
            "location": {"field": "matrix", "row": 2, "column": 1},
        }
        with patch(
            "app.api.v1.library.get_file_or_raise",
            return_value=_user_file("admin-1", doc_id="doc-1"),
        ), patch(
            "app.api.v1.library.create_table_structure_repair",
            side_effect=DocumentStructureRepairError(
                "source_text_not_verified",
                detail=detail,
            ),
        ):
            response = client.post(
                "/api/v1/library/files/f1/parsed-content/structure-repairs",
                json=body,
            )

        self.assertEqual(422, response.status_code)
        self.assertEqual(detail, response.json()["detail"])

    def test_review_figure_requires_admin_and_owner_or_system_scope(self):
        body = {
            "expected_parse_run_id": "parse-1",
            "expected_graph_hash": "sha256:graph",
            "decision": "accepted",
            "reason": "matches source",
        }
        member_app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        with patch("app.api.v1.library.review_figure_structure") as review:
            member_response = TestClient(member_app, raise_server_exceptions=False).post(
                "/api/v1/library/files/f1/parsed-content/figures/figure-1/structure-review",
                json=body,
            )
        self.assertEqual(403, member_response.status_code)
        review.assert_not_called()

        admin_app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        with patch(
            "app.api.v1.library.get_file_or_raise",
            return_value=_user_file("another-owner"),
        ), patch("app.api.v1.library.review_figure_structure") as review:
            foreign_response = TestClient(admin_app, raise_server_exceptions=False).post(
                "/api/v1/library/files/f1/parsed-content/figures/figure-1/structure-review",
                json=body,
            )
        self.assertEqual(403, foreign_response.status_code)
        self.assertEqual("STRUCTURE_REVIEW_FORBIDDEN", foreign_response.json()["detail"])
        review.assert_not_called()

        system_row = _system_file(owner_user_id="system", doc_id="doc-1")
        result = {"figure_id": "figure-1", "graph_review_status": "accepted"}
        with patch(
            "app.api.v1.library.get_file_or_raise", return_value=system_row,
        ), patch("app.api.v1.library.review_figure_structure", return_value=result) as review:
            response = TestClient(admin_app).post(
                "/api/v1/library/files/f1/parsed-content/figures/figure-1/structure-review",
                json=body,
            )
        self.assertEqual(200, response.status_code)
        self.assertEqual(result, response.json()["data"])
        self.assertEqual("admin-1", review.call_args.kwargs["reviewer_user_id"])

    def test_create_figure_graph_repair_requires_admin_and_owner_or_system_scope(self):
        body = {
            "expected_parse_run_id": "parse-1",
            "expected_document_ir_hash": "sha256:ir",
            "expected_graph_hash": "sha256:graph",
            "expected_asset_hash": "sha256:asset",
            "caption": ["诊疗流程"],
            "notes": [],
            "nodes": [
                {"node_id": "n1", "node_kind": "start", "text": "开始"},
                {"node_id": "n2", "node_kind": "terminal", "text": "结束"},
            ],
            "edges": [
                {"edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": ""},
            ],
        }
        member_app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        with patch("app.api.v1.library.create_figure_graph_structure_repair") as create:
            response = TestClient(member_app, raise_server_exceptions=False).post(
                "/api/v1/library/files/f1/parsed-content/figures/figure-1/structure-repairs",
                json=body,
            )
        self.assertEqual(403, response.status_code)
        create.assert_not_called()

        admin_app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        admin_client = TestClient(admin_app, raise_server_exceptions=False)
        path = "/api/v1/library/files/f1/parsed-content/figures/figure-1/structure-repairs"
        with patch(
            "app.api.v1.library.get_file_or_raise", return_value=_user_file("another-owner"),
        ), patch("app.api.v1.library.create_figure_graph_structure_repair") as create:
            response = admin_client.post(path, json=body)
        self.assertEqual(403, response.status_code)
        self.assertEqual("STRUCTURE_REPAIR_FORBIDDEN", response.json()["detail"])
        create.assert_not_called()

        result = {"repair_id": "repair-figure", "repair_kind": "figure_graph", "status": "queued"}
        for row in (_user_file("admin-1", doc_id="doc-1"), _system_file(owner_user_id="system", doc_id="doc-1")):
            with self.subTest(scope=row["visibility_scope"]), patch(
                "app.api.v1.library.get_file_or_raise", return_value=row,
            ), patch(
                "app.api.v1.library.create_figure_graph_structure_repair", return_value=result,
            ) as create:
                response = admin_client.post(path, json=body)
                self.assertEqual(202, response.status_code)
                self.assertEqual(result, response.json()["data"])
                self.assertEqual("figure-1", create.call_args.kwargs["figure_id"])
                self.assertEqual("admin-1", create.call_args.kwargs["created_by"])

    def test_exact_owner_review_and_version_conflict(self):
        from app.services.document_parsed_content_service import ParsedContentError

        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        body = {
            "expected_parse_run_id": "parse-1",
            "expected_graph_hash": "sha256:graph",
            "decision": "accepted",
            "reason": "matches source",
        }
        figure = {"figure_id": "figure-1", "qa_eligible": True}
        with patch(
            "app.api.v1.library.get_file_or_raise",
            return_value=_user_file("admin-1", active_parse_run_id="parse-1"),
        ), patch("app.api.v1.library.review_figure_structure", return_value=figure) as review:
            response = client.post(
                "/api/v1/library/files/f1/parsed-content/figures/figure-1/structure-review",
                json=body,
            )
        self.assertEqual(200, response.status_code)
        self.assertEqual(figure, response.json()["data"])
        self.assertEqual("admin-1", review.call_args.kwargs["reviewer_user_id"])

        with patch(
            "app.api.v1.library.get_file_or_raise",
            return_value=_user_file("admin-1", active_parse_run_id="parse-2"),
        ), patch(
            "app.api.v1.library.review_figure_structure",
            side_effect=ParsedContentError("parsed_content_version_changed", status=409),
        ):
            conflict = client.post(
                "/api/v1/library/files/f1/parsed-content/figures/figure-1/structure-review",
                json=body,
            )
        self.assertEqual(409, conflict.status_code)
        self.assertEqual("parsed_content_version_changed", conflict.json()["detail"])

    def test_file_id_route_still_handles_normal_file_ids(self):
        app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_file_or_raise", return_value={"file_id": "file-1"}) as mock_get_file, \
                patch("app.api.v1.library.refresh_storage_status_for_rows", return_value=[{"file_id": "file-1"}]), \
                patch("app.api.v1.library._serialize_library_file_row", side_effect=lambda row, **_kwargs: row), \
                patch("app.api.v1.library.list_saved_artifacts") as mock_list:
            resp = client.get("/api/v1/library/files/file-1")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertIsNone(body["error"])
        # This test is about route *dispatch* — that `/files/saved-artifacts`
        # does not swallow `/files/{file_id}`. Asserting the whole payload made
        # it fail the moment the detail response grew a field, so it checks the
        # identity it routed to rather than the response shape.
        self.assertEqual(body["data"]["file_id"], "file-1")
        mock_get_file.assert_called_once()
        mock_list.assert_not_called()


class TestSystemKbFeatureFlag(unittest.TestCase):
    def test_system_kb_list_returns_503_when_disabled(self):
        app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_settings", return_value=types.SimpleNamespace(feature_system_kb_tab=False)), \
                patch("app.api.v1.library.list_library_files") as mock_list:
            resp = client.get("/api/v1/library/files?category=system_knowledge_base")

        self.assertEqual(resp.status_code, 503)
        self.assertIn("FEATURE_DISABLED", resp.text)
        mock_list.assert_not_called()

    def test_system_kb_folder_scope_returns_503_when_disabled(self):
        app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_settings", return_value=types.SimpleNamespace(feature_system_kb_tab=False)), \
                patch("app.api.v1.library.list_folders") as mock_list:
            resp = client.get("/api/v1/library/folders?scope=system_kb")

        self.assertEqual(resp.status_code, 503)
        self.assertIn("FEATURE_DISABLED", resp.text)
        mock_list.assert_not_called()

    def test_system_kb_patch_returns_503_when_disabled(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_settings", return_value=types.SimpleNamespace(feature_system_kb_tab=False)), \
                patch("app.api.v1.library._lookup_file_for_flag", return_value={"file_id": "f1", "source_channel": "system_kb_upload"}), \
                patch("app.api.v1.library.patch_library_file") as mock_patch:
            resp = client.patch("/api/v1/library/files/f1", json={"display_name": "new.pdf", "folder_id": None})

        self.assertEqual(resp.status_code, 503)
        self.assertIn("FEATURE_DISABLED", resp.text)
        mock_patch.assert_not_called()

    def test_system_kb_delete_returns_503_when_disabled(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_settings", return_value=types.SimpleNamespace(feature_system_kb_tab=False)), \
                patch("app.api.v1.library._lookup_file_for_flag", return_value={"file_id": "f1", "source_channel": "system_kb_upload"}), \
                patch("app.api.v1.library.soft_delete_file") as mock_delete:
            resp = client.delete("/api/v1/library/files/f1")

        self.assertEqual(resp.status_code, 503)
        self.assertIn("FEATURE_DISABLED", resp.text)
        mock_delete.assert_not_called()

    def test_system_kb_reprocess_returns_503_when_disabled(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_settings", return_value=types.SimpleNamespace(feature_system_kb_tab=False)), \
                patch("app.api.v1.library._lookup_file_for_flag", return_value={"file_id": "f1", "source_channel": "system_kb_upload"}), \
                patch("app.api.v1.library.reprocess_file") as mock_reprocess:
            resp = client.post("/api/v1/library/files/f1/reprocess")

        self.assertEqual(resp.status_code, 503)
        self.assertIn("FEATURE_DISABLED", resp.text)
        mock_reprocess.assert_not_called()

    def test_system_folder_create_returns_503_when_disabled(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_settings", return_value=types.SimpleNamespace(feature_system_kb_tab=False)), \
                patch("app.api.v1.library.create_folder") as mock_create:
            resp = client.post("/api/v1/library/folders", json={
                "folder_name": "System",
                "visibility_scope": "system",
            })

        self.assertEqual(resp.status_code, 503)
        self.assertIn("FEATURE_DISABLED", resp.text)
        mock_create.assert_not_called()

    def test_system_folder_rename_returns_503_when_disabled(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_settings", return_value=types.SimpleNamespace(feature_system_kb_tab=False)), \
                patch("app.api.v1.library._lookup_folder_for_flag", return_value={"folder_id": "fold-1", "visibility_scope": "system"}), \
                patch("app.api.v1.library.rename_folder") as mock_rename:
            resp = client.patch("/api/v1/library/folders/fold-1", json={"folder_name": "New"})

        self.assertEqual(resp.status_code, 503)
        self.assertIn("FEATURE_DISABLED", resp.text)
        mock_rename.assert_not_called()

    def test_system_folder_delete_returns_503_when_disabled(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        with patch("app.api.v1.library.get_settings", return_value=types.SimpleNamespace(feature_system_kb_tab=False)), \
                patch("app.api.v1.library._lookup_folder_for_flag", return_value={"folder_id": "fold-1", "visibility_scope": "system"}), \
                patch("app.api.v1.library.delete_folder") as mock_delete:
            resp = client.delete("/api/v1/library/folders/fold-1")

        self.assertEqual(resp.status_code, 503)
        self.assertIn("FEATURE_DISABLED", resp.text)
        mock_delete.assert_not_called()


class TestSystemKbAuditLog(unittest.TestCase):
    def test_audit_event_includes_event_operation_and_ts(self):
        import app.api.v1.library as lib_mod

        with patch("app.api.v1.library.logger.info") as mock_log:
            lib_mod._audit_system_kb_event(
                "system_kb_delete",
                user_id="admin-1",
                file_id="file-1",
                result_status="success",
            )

        payload = mock_log.call_args.args[1]
        self.assertEqual(payload["event"], "system_kb_delete")
        self.assertEqual(payload["operation"], "delete")
        self.assertEqual(payload["user_id"], "admin-1")
        self.assertEqual(payload["file_id"], "file-1")
        self.assertIn("ts", payload)

    def test_system_kb_patch_failure_writes_audit_log(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        before_row = {
            "file_id": "f1",
            "original_name": "old.pdf",
            "folder_id": "folder-1",
            "lifecycle_status": "active",
            "source_channel": "system_kb_upload",
        }

        with patch("app.api.v1.library._system_kb_enabled", return_value=True), \
                patch("app.api.v1.library._lookup_file_for_flag", return_value=before_row), \
                patch("app.api.v1.library.patch_library_file", side_effect=ValueError("PERMISSION_DENIED")), \
                patch("app.api.v1.library._audit_system_kb_event") as mock_audit:
            resp = client.patch("/api/v1/library/files/f1", json={"display_name": "new.pdf", "folder_id": None})

        self.assertEqual(resp.status_code, 403)
        mock_audit.assert_called_once()
        kwargs = mock_audit.call_args.kwargs
        self.assertEqual(mock_audit.call_args.args[0], "system_kb_patch")
        self.assertEqual(kwargs["operation"], "patch")
        self.assertEqual(kwargs["result_status"], "failed")
        self.assertEqual(kwargs["error_code"], "PERMISSION_DENIED")
        self.assertEqual(kwargs["before_state"]["original_name"], "old.pdf")

    def test_system_kb_delete_failure_writes_audit_log(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        before_row = {
            "file_id": "f1",
            "original_name": "old.pdf",
            "folder_id": "folder-1",
            "lifecycle_status": "active",
            "source_channel": "system_kb_upload",
        }

        with patch("app.api.v1.library._system_kb_enabled", return_value=True), \
                patch("app.api.v1.library._lookup_file_for_flag", return_value=before_row), \
                patch("app.api.v1.library.soft_delete_file", side_effect=ValueError("PERMISSION_DENIED")), \
                patch("app.api.v1.library._audit_system_kb_event") as mock_audit:
            resp = client.delete("/api/v1/library/files/f1")

        self.assertEqual(resp.status_code, 403)
        mock_audit.assert_called_once()
        kwargs = mock_audit.call_args.kwargs
        self.assertEqual(mock_audit.call_args.args[0], "system_kb_delete")
        self.assertEqual(kwargs["operation"], "delete")
        self.assertEqual(kwargs["result_status"], "failed")
        self.assertEqual(kwargs["error_code"], "PERMISSION_DENIED")

    def test_system_kb_reprocess_failure_writes_audit_log(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        before_row = {
            "file_id": "f1",
            "original_name": "old.pdf",
            "folder_id": "folder-1",
            "lifecycle_status": "active",
            "source_channel": "system_kb_upload",
        }

        with patch("app.api.v1.library._system_kb_enabled", return_value=True), \
                patch("app.api.v1.library._lookup_file_for_flag", return_value=before_row), \
                patch("app.api.v1.library.reprocess_file", side_effect=ValueError("CONFLICT:INGEST_RUNNING")), \
                patch("app.api.v1.library._audit_system_kb_event") as mock_audit:
            resp = client.post("/api/v1/library/files/f1/reprocess")

        self.assertEqual(resp.status_code, 409)
        mock_audit.assert_called_once()
        kwargs = mock_audit.call_args.kwargs
        self.assertEqual(mock_audit.call_args.args[0], "system_kb_reprocess")
        self.assertEqual(kwargs["operation"], "reprocess")
        self.assertEqual(kwargs["result_status"], "failed")
        self.assertEqual(kwargs["error_code"], "CONFLICT:INGEST_RUNNING")


class TestFilePreviewEndpoints(unittest.TestCase):
    def test_download_file_inline_returns_file_response(self):
        import app.api.v1.library as lib_mod

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "病例.pdf"
            file_path.write_bytes(b"%PDF-1.4")
            with patch("app.api.v1.library.get_file_or_raise", return_value={
                "file_id": "f1",
                "stored_path": str(file_path),
                "original_name": "病例.pdf",
            }):
                response = lib_mod.download_file(
                    file_id="f1",
                    inline=True,
                    conn=_mock_conn(),
                    user_id="u1",
                    is_admin=False,
                )

        self.assertEqual(response.media_type, "application/pdf")
        self.assertIn("inline;", response.headers.get("content-disposition", ""))
        self.assertIn("filename*=", response.headers.get("content-disposition", ""))

    def test_download_file_uses_storage_key_suffix_when_name_missing(self):
        import app.api.v1.library as lib_mod

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "fallback.pdf"
            file_path.write_bytes(b"%PDF-1.4")
            with patch("app.api.v1.library.get_file_or_raise", return_value={
                "file_id": "f1",
                "stored_path": None,
                "storage_key": "uploads/fallback.pdf",
                "original_name": None,
            }), patch("app.api.v1.library.require_local_path", return_value=file_path):
                response = lib_mod.download_file(
                    file_id="f1",
                    inline=False,
                    conn=_mock_conn(),
                    user_id="u1",
                    is_admin=False,
                )

        self.assertEqual(response.media_type, "application/pdf")
        self.assertIn('filename="fallback.pdf"', response.headers.get("content-disposition", ""))

    def test_download_file_missing_on_disk_returns_file_missing(self):
        import app.api.v1.library as lib_mod

        with patch("app.api.v1.library.get_file_or_raise", return_value={
            "file_id": "f1",
            "stored_path": None,
            "storage_key": "uploads/missing.pdf",
            "original_name": None,
        }), patch("app.api.v1.library.require_local_path", return_value=Path("/tmp/definitely-missing.pdf")):
            with self.assertRaises(lib_mod.HTTPException) as ctx:
                lib_mod.download_file(
                    file_id="f1",
                    inline=False,
                    conn=_mock_conn(),
                    user_id="u1",
                    is_admin=False,
                )

        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.detail, "FILE_MISSING")

    def test_download_file_invalid_storage_key_returns_file_missing(self):
        import app.api.v1.library as lib_mod
        from app.core.storage import StorageKeyError

        with patch("app.api.v1.library.get_file_or_raise", return_value={
            "file_id": "f1",
            "stored_path": None,
            "storage_key": "../escape.pdf",
            "original_name": None,
        }), patch("app.api.v1.library.require_local_path", side_effect=StorageKeyError("STORAGE_KEY_PATH_TRAVERSAL")), patch("app.api.v1.library.logger") as mock_logger:
            with self.assertRaises(lib_mod.HTTPException) as ctx:
                lib_mod.download_file(
                    file_id="f1",
                    inline=False,
                    conn=_mock_conn(),
                    user_id="u1",
                    is_admin=False,
                )

        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.detail, "FILE_MISSING")
        mock_logger.warning.assert_called_once()

    def test_text_preview_returns_envelope(self):
        import app.api.v1.library as lib_mod

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "notes.md"
            file_path.write_text("# 标题\n\n第二行", encoding="utf-8")
            with patch("app.api.v1.library.get_file_or_raise", return_value={
                "file_id": "f1",
                "stored_path": str(file_path),
                "original_name": "notes.md",
            }):
                payload = lib_mod.get_file_text_preview(
                    file_id="f1",
                    conn=_mock_conn(),
                    user_id="u1",
                    is_admin=False,
                )

        self.assertTrue(payload["success"])
        self.assertEqual(payload["data"]["file_id"], "f1")
        self.assertEqual(payload["data"]["content_type"], "text/markdown")
        self.assertIn("标题", payload["data"]["content"])
        self.assertFalse(payload["data"]["truncated"])

    def test_text_preview_rejects_unsupported_binary_types(self):
        import app.api.v1.library as lib_mod

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "report.docx"
            file_path.write_bytes(b"PK\x03\x04")
            with patch("app.api.v1.library.get_file_or_raise", return_value={
                "file_id": "f1",
                "stored_path": str(file_path),
                "original_name": "report.docx",
            }):
                with self.assertRaises(lib_mod.HTTPException) as ctx:
                    lib_mod.get_file_text_preview(
                        file_id="f1",
                        conn=_mock_conn(),
                        user_id="u1",
                        is_admin=False,
                    )

        self.assertEqual(ctx.exception.status_code, 415)


# ─── Visibility WHERE builder ────────────────────────────────────────


class TestVisibilityWhere(unittest.TestCase):
    def test_regular_user(self):
        with patch("app.services.library_file_service._lookup_user_department", return_value=None):
            sql, params = _visibility_where(MagicMock(), user_id="u1")
        # Phase 2: unified policy — owner + global objects
        self.assertIn("owner_user_id = %s", sql)
        self.assertIn("u1", params)

    def test_admin_includes_legacy(self):
        sql, params = _visibility_where(MagicMock(), user_id="admin1", is_admin=True)
        # Admin gets TRUE
        self.assertEqual(sql, "TRUE")
        self.assertEqual(params, [])

    def test_custom_alias(self):
        with patch("app.services.library_file_service._lookup_user_department", return_value=None):
            sql, _ = _visibility_where(MagicMock(), user_id="u1", table_alias="x")
        self.assertIn("x.", sql)


# ─── File listing ────────────────────────────────────────────────────


class TestListLibraryFiles(unittest.TestCase):
    @patch(f"{_FILE_SVC}.fetch_all")
    def test_latest_ingest_request_fields_are_batch_attached(self, mock_all):
        rows = [
            {"file_id": "f1", "doc_id": "d1"},
            {"file_id": "f2", "doc_id": "d2"},
            {"file_id": "f3", "doc_id": None},
        ]
        mock_all.return_value = [
            {
                "source_document_id": "d1",
                "request_status": "partial",
                "last_completed_stage": "verified",
                "failure_code": "shadow_mode_no_activation",
            },
            {
                "source_document_id": "d2",
                "request_status": "success",
                "last_completed_stage": "activated",
                "failure_code": None,
            },
        ]

        _attach_latest_ingest_request_fields(_mock_conn(), rows)

        self.assertEqual(rows[0]["latest_ingest_request_status"], "partial")
        self.assertEqual(rows[0]["latest_ingest_stage"], "verified")
        self.assertEqual(rows[0]["latest_ingest_failure_code"], "shadow_mode_no_activation")
        self.assertEqual(rows[1]["latest_ingest_request_status"], "success")
        self.assertEqual(rows[1]["latest_ingest_stage"], "activated")
        self.assertIsNone(rows[2]["latest_ingest_stage"])
        self.assertIsNone(rows[2]["latest_ingest_failure_code"])
        query = mock_all.call_args.args[1]
        self.assertIn("DISTINCT ON (source_document_id)", query)
        self.assertIn("request_id DESC", query)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_default_shows_active_only(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        result = list_library_files(conn, user_id="u1")
        sql_call = mock_one.call_args[0][1]
        self.assertIn("COALESCE(f.source_channel, '') <> 'sentinel'", sql_call)
        self.assertIn("COALESCE(f.source_channel, '') <> 'external_facade'", sql_call)
        self.assertIn("f.lifecycle_status = 'active'", sql_call)
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["items"], [])

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_pagination(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 25}
        mock_all.return_value = []

        result = list_library_files(conn, user_id="u1", page=2, page_size=10)
        self.assertEqual(result["page"], 2)
        self.assertEqual(result["page_size"], 10)
        self.assertEqual(result["total"], 25)
        # Verify LIMIT and OFFSET params
        data_params = mock_all.call_args[0][2]
        self.assertIn(10, data_params)  # page_size
        self.assertIn(10, data_params)  # offset

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_scope_filter(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", scope="system")
        sql = mock_one.call_args[0][1]
        self.assertIn("f.visibility_scope = %s", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_folder_filter_empty_string(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", folder_id="")
        sql = mock_one.call_args[0][1]
        self.assertIn("folder_id IS NULL", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_search_query(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", q="report")
        sql = mock_one.call_args[0][1]
        self.assertIn("ILIKE", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_lifecycle_status_filter(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", lifecycle_status="archived")
        sql = mock_one.call_args[0][1]
        self.assertIn("f.lifecycle_status = %s", sql)
        self.assertNotIn("f.lifecycle_status = 'active'", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_lifecycle_status_all_disables_default_filter(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", lifecycle_status="all")
        sql = mock_one.call_args[0][1]
        self.assertNotIn("f.lifecycle_status = 'active'", sql)
        self.assertNotIn("f.lifecycle_status = %s", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_storage_status_usable_filter_excludes_known_missing_local_files(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", storage_status="usable")
        sql = mock_one.call_args[0][1]
        params = mock_one.call_args[0][2]

        self.assertIn("COALESCE(f.storage_backend", sql)
        self.assertIn("COALESCE(f.storage_status", sql)
        self.assertIn("<> %s", sql)
        self.assertIn("local", params)
        self.assertIn("missing", params)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_storage_status_exact_filter(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", storage_status="missing")
        sql = mock_one.call_args[0][1]
        params = mock_one.call_args[0][2]

        self.assertIn("f.storage_status = %s", sql)
        self.assertIn("missing", params)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_linked_skill_filter(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", linked_skill_id="sk-1")
        sql = mock_one.call_args[0][1]
        self.assertIn("skill_kb_bindings", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_index_status_filter(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", index_status="success")
        sql = mock_one.call_args[0][1]
        self.assertIn("kd.index_status = %s", sql)

    @patch(f"{_FILE_SVC}._probe_stored_file", return_value=(True, None))
    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_result_shape(self, mock_one, mock_all, _mock_probe):
        conn = _mock_conn()
        mock_one.return_value = {"total": 1}
        mock_all.return_value = [{
            "file_id": "f1", "original_name": "test.pdf",
            "file_size_bytes": 1024, "visibility_scope": "user",
            "owner_user_id": "u1", "folder_id": None,
            "source_channel": "library_upload",
            "storage_backend": "local", "storage_key": "uploads/f1.pdf",
            "storage_status": "available",
            "lifecycle_status": "active", "created_at": "2026-01-01",
            "doc_id": "d1", "parse_status": "success",
            "index_status": "success", "is_searchable": True,
            "graph_status": None,
        }]

        result = list_library_files(conn, user_id="u1")
        item = result["items"][0]
        self.assertEqual(item["file_id"], "f1")
        self.assertTrue(item["is_searchable"])
        self.assertIn("graph_status", item)
        self.assertIn("stored_file_exists", item)
        self.assertIn("storage_backend", item)
        self.assertIn("storage_key", item)
        self.assertIn("storage_status", item)
        self.assertTrue(item["stored_file_exists"])

    @patch(f"{_FILE_SVC}._probe_stored_file")
    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_result_shape_probes_disk_in_list_view(self, mock_one, mock_all, mock_probe):
        conn = _mock_conn()
        mock_one.return_value = {"total": 1}
        mock_probe.return_value = (True, None)
        mock_all.return_value = [{
            "file_id": "f1", "original_name": "test.pdf",
            "file_size_bytes": 1024, "visibility_scope": "user",
            "owner_user_id": "u1", "folder_id": None,
            "source_channel": "library_upload",
            "storage_backend": "local", "storage_key": "uploads/f1.pdf",
            "storage_status": "available",
            "lifecycle_status": "active", "created_at": "2026-01-01",
            "doc_id": "d1", "parse_status": "success",
            "index_status": "success", "is_searchable": True,
            "graph_status": None,
        }]

        result = list_library_files(conn, user_id="u1")

        self.assertTrue(result["items"][0]["stored_file_exists"])
        self.assertIsNone(result["items"][0]["stored_file_error"])
        mock_probe.assert_called_once()

    @patch(f"{_FILE_SVC}._probe_stored_file", return_value=(True, None))
    @patch(f"{_FILE_SVC}.executemany")
    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_list_view_heals_stale_missing_status(self, mock_one, mock_all, mock_executemany, _mock_probe):
        conn = _mock_conn()
        mock_one.return_value = {"total": 1}
        mock_all.return_value = [{
            "file_id": "f1", "original_name": "test.pdf",
            "file_size_bytes": 1024, "visibility_scope": "user",
            "owner_user_id": "u1", "folder_id": None,
            "source_channel": "library_upload",
            "storage_backend": "local", "storage_key": "uploads/f1.pdf",
            "storage_status": "missing",
            "storage_missing_detected_at": "2026-04-18T00:00:00+00:00",
            "lifecycle_status": "active", "created_at": "2026-01-01",
            "doc_id": "d1", "parse_status": "success",
            "index_status": "success", "is_searchable": True,
            "graph_status": None,
        }]

        result = list_library_files(conn, user_id="u1")

        item = result["items"][0]
        self.assertEqual(item["storage_status"], "available")
        self.assertIsNone(item["storage_missing_detected_at"])
        mock_executemany.assert_called_once()
        self.assertIn("SET storage_status = %s", mock_executemany.call_args[0][1])

    @patch(f"{_FILE_SVC}._probe_stored_file", return_value=(True, None))
    @patch(f"{_FILE_SVC}.executemany", side_effect=RuntimeError("db busy"))
    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_list_view_status_refresh_failure_does_not_break_listing(self, mock_one, mock_all, _mock_executemany, _mock_probe):
        conn = _mock_conn()
        mock_one.return_value = {"total": 1}
        mock_all.return_value = [{
            "file_id": "f1", "original_name": "test.pdf",
            "file_size_bytes": 1024, "visibility_scope": "user",
            "owner_user_id": "u1", "folder_id": None,
            "source_channel": "library_upload",
            "storage_backend": "local", "storage_key": "uploads/f1.pdf",
            "storage_status": "missing",
            "storage_missing_detected_at": "2026-04-18T00:00:00+00:00",
            "lifecycle_status": "active", "created_at": "2026-01-01",
            "doc_id": None, "parse_status": None,
            "index_status": None, "is_searchable": False,
            "graph_status": None,
        }]

        result = list_library_files(conn, user_id="u1")

        self.assertEqual(result["items"][0]["storage_status"], "available")
        self.assertTrue(result["items"][0]["stored_file_exists"])

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_category_my_files(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", category="my_files")
        sql = mock_one.call_args[0][1]
        params = mock_one.call_args[0][2]
        for channel in ("'library_upload'", "'kb_submission'"):
            self.assertIn(channel, sql)
        self.assertIn("f.source_channel = 'legacy'", sql)
        self.assertIn("u1", params)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_category_my_files_includes_document_distillation(self, mock_one, mock_all):
        """Document-knowledge intake writes into the shared files table; the owner
        must see that original file in 库/我的文件 instead of believing the system
        keeps two separate file stores."""
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", category="my_files")
        sql = mock_one.call_args[0][1]
        params = mock_one.call_args[0][2]
        self.assertIn("document_distillation", sql)
        # Owner scoping is what keeps another user's intake files out.
        self.assertIn("f.owner_user_id = %s", sql)
        self.assertIn("u1", params)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_document_distillation_stays_out_of_other_categories(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        for category in ("chat_attachments", "ai_generated", "system_knowledge_base"):
            with self.subTest(category=category):
                list_library_files(conn, user_id="u1", category=category)
                sql = mock_one.call_args[0][1]
                self.assertNotIn("document_distillation", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_category_chat_attachments(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", category="chat_attachments")
        sql = mock_one.call_args[0][1]
        self.assertIn("f.source_channel = 'chat_upload'", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_category_ai_generated(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", category="ai_generated")
        sql = mock_one.call_args[0][1]
        self.assertIn("f.source_channel = 'chat_artifact'", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_category_system_knowledge_base(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", category="system_knowledge_base")
        sql = mock_one.call_args[0][1]
        self.assertIn("f.visibility_scope = 'system'", sql)
        # Any system-wide knowledge document, not only those uploaded through the tab.
        self.assertIn("EXISTS (SELECT 1 FROM kb_documents sk WHERE sk.source_file_id = f.file_id)", sql)
        self.assertNotIn("f.source_channel = 'system_kb_upload'", sql)

    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_hide_system_kb_for_kill_switch(self, mock_one, mock_all):
        conn = _mock_conn()
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []

        list_library_files(conn, user_id="u1", hide_system_kb=True)
        sql = mock_one.call_args[0][1]
        self.assertIn("COALESCE(f.source_channel, '') <> 'system_kb_upload'", sql)


class TestDuplicateFileGroups(unittest.TestCase):
    @patch(f"{_FILE_SVC}._stored_file_exists")
    @patch(f"{_FILE_SVC}.fetch_all")
    def test_list_duplicate_groups_recommends_best_keeper(self, mock_all, mock_exists):
        conn = _mock_conn()
        mock_all.return_value = [
            {
                "file_sha256": "sha-1",
                "file_id": "f-searchable",
                "original_name": "病例A.pdf",
                "file_size_bytes": 1024,
                "created_at": "2026-04-14T10:00:00Z",
                "source_channel": "legacy",
                "visibility_scope": "user",
                "owner_user_id": "u1",
                "folder_id": None,
                "folder_name": "根目录",
                "stored_path": "/uploads/a.pdf",
                "doc_id": "d1",
                "index_status": "success",
                "is_searchable": True,
                "skill_count": 1,
                "chat_count": 0,
                "review_count": 0,
            },
            {
                "file_sha256": "sha-1",
                "file_id": "f-older",
                "original_name": "病例A（旧）.pdf",
                "file_size_bytes": 1024,
                "created_at": "2026-04-14T09:00:00Z",
                "source_channel": "legacy",
                "visibility_scope": "user",
                "owner_user_id": "u1",
                "folder_id": None,
                "folder_name": "根目录",
                "stored_path": "/uploads/b.pdf",
                "doc_id": None,
                "index_status": "pending",
                "is_searchable": False,
                "skill_count": 0,
                "chat_count": 1,
                "review_count": 0,
            },
        ]
        mock_exists.side_effect = lambda row: row.get("stored_path") == "/uploads/a.pdf"

        result = list_duplicate_file_groups(conn, user_id="u1")

        self.assertEqual(result["total_groups"], 1)
        self.assertEqual(result["total_duplicate_extras"], 1)
        group = result["groups"][0]
        self.assertEqual(group["keeper_file_id"], "f-searchable")
        self.assertEqual(group["files"][0]["file_id"], "f-searchable")
        self.assertTrue(group["files"][0]["recommended_keep"])
        sql = mock_all.call_args[0][1]
        self.assertIn("f.lifecycle_status = 'active'", sql)
        self.assertIn("HAVING COUNT(1) > 1", sql)

    @patch(f"{_FILE_SVC}._stored_file_exists", return_value=True)
    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_all")
    def test_archive_duplicate_groups_archives_non_keeper(self, mock_all, mock_execute, _mock_exists):
        conn = _mock_conn()
        mock_all.return_value = [
            {
                "file_sha256": "sha-1",
                "file_id": "f-keep",
                "original_name": "病例A.pdf",
                "file_size_bytes": 1024,
                "created_at": "2026-04-14T10:00:00Z",
                "source_channel": "library_upload",
                "visibility_scope": "user",
                "owner_user_id": "u1",
                "folder_id": None,
                "folder_name": "根目录",
                "stored_path": "/uploads/a.pdf",
                "doc_id": "d1",
                "index_status": "success",
                "is_searchable": True,
                "skill_count": 0,
                "chat_count": 0,
                "review_count": 0,
            },
            {
                "file_sha256": "sha-1",
                "file_id": "f-archive",
                "original_name": "病例A-重复.pdf",
                "file_size_bytes": 1024,
                "created_at": "2026-04-14T09:00:00Z",
                "source_channel": "legacy",
                "visibility_scope": "user",
                "owner_user_id": "u1",
                "folder_id": None,
                "folder_name": "根目录",
                "stored_path": "/uploads/b.pdf",
                "doc_id": None,
                "index_status": "pending",
                "is_searchable": False,
                "skill_count": 0,
                "chat_count": 0,
                "review_count": 0,
            },
        ]

        result = archive_duplicate_file_groups(conn, user_id="u1")

        self.assertEqual(result["group_count"], 1)
        self.assertEqual(result["archived_count"], 1)
        self.assertEqual(result["archived_files"][0]["file_id"], "f-archive")
        mock_execute.assert_called_once_with(
            conn,
            "UPDATE files SET lifecycle_status = 'archived' WHERE file_id = %s AND lifecycle_status = 'active'",
            ("f-archive",),
        )
        conn.commit.assert_called_once()


class TestStorageIntegrityAdminAPI(unittest.TestCase):
    def test_member_cannot_access_storage_integrity_overview(self):
        app = _make_library_app(user=_MEMBER_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.get("/api/v1/library/storage-integrity")

        self.assertEqual(resp.status_code, 403)

    @patch("app.api.v1.library.get_storage_integrity_overview")
    def test_admin_can_fetch_storage_integrity_overview(self, mock_overview):
        mock_overview.return_value = {
            "summary": {
                "active_local_files": 10,
                "available_files": 8,
                "missing_files": 1,
                "unknown_files": 1,
                "virtual_files": 2,
            },
            "latest_scan": {"scan_run_id": "scan-1"},
            "recent_runs": [],
            "baseline_scan": None,
        }
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.get("/api/v1/library/storage-integrity")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["summary"]["missing_files"], 1)
        mock_overview.assert_called_once()

    @patch("app.api.v1.library.scan_storage_integrity")
    def test_admin_can_run_storage_integrity_scan(self, mock_scan):
        mock_scan.return_value = {
            "scan_mode": "pre_cutover",
            "missing_count": 0,
            "newly_missing_count": 0,
            "notes": {"phase": "baseline", "allowed_residual_missing": 0},
        }
        conn = _mock_conn()
        app = _make_library_app(user=_ADMIN_USER, conn=conn)
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/scan",
            json={
                "scan_mode": "pre_cutover",
                "phase": "baseline",
                "notes": {"ui_source": "library"},
            },
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["notes"]["phase"], "baseline")
        mock_scan.assert_called_once_with(
            conn,
            scan_mode="pre_cutover",
            notes={
                "ui_source": "library",
                "phase": "baseline",
            },
            recent_grace_minutes=5,
        )
        conn.commit.assert_called_once()

    @patch("app.api.v1.library.scan_storage_integrity")
    def test_scan_returns_409_when_storage_maintenance_lock_is_busy(self, mock_scan):
        from app.core.advisory_locks import StorageMaintenanceLocked

        mock_scan.side_effect = StorageMaintenanceLocked("storage maintenance already running")
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/scan",
            json={"scan_mode": "manual"},
        )

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["detail"], "storage maintenance already running")

    def test_scan_rejects_phase_without_pre_cutover(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/scan",
            json={"scan_mode": "manual", "phase": "baseline"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "SCAN_PHASE_REQUIRES_PRE_CUTOVER_MODE")

    def test_pre_cutover_scan_requires_phase(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/scan",
            json={"scan_mode": "pre_cutover"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "PRE_CUTOVER_SCAN_REQUIRES_PHASE")

    def test_scan_rejects_unsupported_note_keys(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/scan",
            json={"scan_mode": "manual", "notes": {"operator": "codex"}},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "UNSUPPORTED_SCAN_NOTE_KEYS")

    def test_scan_rejects_invalid_recent_grace_minutes(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/scan",
            json={"scan_mode": "manual", "recent_grace_minutes": -1},
        )

        self.assertEqual(resp.status_code, 422)

    def test_scan_rejects_invalid_ui_source_note(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/scan",
            json={"scan_mode": "manual", "notes": {"ui_source": ""}},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "INVALID_SCAN_UI_SOURCE")

    @patch("app.api.v1.library.archive_strict_incompatible_files")
    def test_admin_can_archive_strict_incompatible_rows(self, mock_archive):
        mock_archive.return_value = {
            "archived_count": 2,
            "reason_counts": {"missing_storage_key": 1, "stale_storage_key": 1},
            "archived_files_sample": [{"file_id": "f1", "reason": "missing_storage_key"}],
            "archived_at": "2026-04-15T00:10:00+00:00",
        }
        conn = _mock_conn()
        app = _make_library_app(user=_ADMIN_USER, conn=conn)
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/archive-strict-incompatible",
            json={"confirm": True},
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["archived_count"], 2)
        mock_archive.assert_called_once_with(conn, sample_limit=20)
        conn.commit.assert_called_once()

    @patch("app.api.v1.library.archive_strict_incompatible_files")
    def test_archive_strict_incompatible_returns_409_when_storage_maintenance_lock_is_busy(self, mock_archive):
        from app.core.advisory_locks import StorageMaintenanceLocked

        mock_archive.side_effect = StorageMaintenanceLocked("storage maintenance already running")
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/archive-strict-incompatible",
            json={"confirm": True},
        )

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["detail"], "storage maintenance already running")

    def test_archive_strict_incompatible_requires_confirm(self):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post(
            "/api/v1/library/storage-integrity/archive-strict-incompatible",
            json={"confirm": False},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "ARCHIVE_STRICT_INCOMPATIBLE_REQUIRES_CONFIRM")


# ─── Get file ────────────────────────────────────────────────────────


class TestGetFileOrRaise(unittest.TestCase):
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_not_found_raises(self, mock_one):
        mock_one.return_value = None
        with self.assertRaises(ValueError) as ctx:
            get_file_or_raise(_mock_conn(), file_id="f1", user_id="u1")
        self.assertIn("FILE_NOT_FOUND", str(ctx.exception))

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_found_returns_dict(self, mock_one):
        mock_one.return_value = {"file_id": "f1", "original_name": "test.pdf"}
        result = get_file_or_raise(_mock_conn(), file_id="f1", user_id="u1")
        self.assertEqual(result["file_id"], "f1")
        self.assertIn("COALESCE(f.source_channel, '') <> 'sentinel'", mock_one.call_args[0][1])

    @patch("app.services.library_file_service.resolve_file_reference_path", side_effect=OSError("probe failed"))
    def test_serialize_library_file_row_marks_probe_failures_explicitly(self, mock_resolve):
        row = _serialize_library_file_row(
            _user_file(
                original_name="a.pdf",
                stored_path="/tmp/a.pdf",
                storage_backend="local",
                storage_key="uploads/a.pdf",
                storage_status="unknown",
            )
        )
        self.assertFalse(row["stored_file_exists"])
        self.assertEqual(row["stored_file_error"], "FILE_PROBE_FAILED")


# ─── Patch file ──────────────────────────────────────────────────────


class TestPatchLibraryFile(unittest.TestCase):
    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_rename(self, mock_one, mock_exec):
        mock_one.side_effect = [
            _user_file(original_name="old.pdf"),
            _user_file(original_name="new.pdf"),
        ]
        conn = _mock_conn()
        result = patch_library_file(conn, file_id="f1", user_id="u1", display_name="new.pdf")
        self.assertEqual(result["original_name"], "new.pdf")
        # The knowledge document title moves with the file name: Source Q&A
        # refuses to read a document whose title differs from the shown name.
        self.assertEqual(2, mock_exec.call_count)
        sql, params = mock_exec.call_args_list[1].args[1:3]
        self.assertIn("UPDATE kb_documents SET doc_title", sql)
        self.assertEqual(("new.pdf", "f1"), params)

    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_move_without_rename_keeps_document_title(self, mock_one, mock_exec):
        mock_one.side_effect = [_user_file(), _user_file()]
        patch_library_file(_mock_conn(), file_id="f1", user_id="u1", folder_id=None)
        mock_exec.assert_called_once()

    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_archive(self, mock_one, mock_exec):
        mock_one.side_effect = [
            _user_file(),
            _user_file(lifecycle_status="archived"),
        ]
        conn = _mock_conn()
        result = patch_library_file(conn, file_id="f1", user_id="u1", lifecycle_action="archive")
        self.assertEqual(result["lifecycle_status"], "archived")

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_archive_non_active_raises(self, mock_one):
        mock_one.return_value = _user_file(lifecycle_status="archived")
        with self.assertRaises(ValueError) as ctx:
            patch_library_file(_mock_conn(), file_id="f1", user_id="u1", lifecycle_action="archive")
        self.assertIn("ONLY_ACTIVE_CAN_ARCHIVE", str(ctx.exception))

    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_restore(self, mock_one, mock_exec):
        mock_one.side_effect = [
            _user_file(lifecycle_status="archived"),
            _user_file(),
        ]
        conn = _mock_conn()
        result = patch_library_file(conn, file_id="f1", user_id="u1", lifecycle_action="restore")
        self.assertEqual(result["lifecycle_status"], "active")

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_restore_non_archived_raises(self, mock_one):
        mock_one.return_value = _user_file()
        with self.assertRaises(ValueError) as ctx:
            patch_library_file(_mock_conn(), file_id="f1", user_id="u1", lifecycle_action="restore")
        self.assertIn("ONLY_ARCHIVED_CAN_RESTORE", str(ctx.exception))

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_no_changes_raises(self, mock_one):
        mock_one.return_value = _user_file()
        with self.assertRaises(ValueError) as ctx:
            patch_library_file(_mock_conn(), file_id="f1", user_id="u1")
        self.assertIn("NO_CHANGES", str(ctx.exception))

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_invalid_lifecycle_action(self, mock_one):
        mock_one.return_value = _user_file()
        with self.assertRaises(ValueError) as ctx:
            patch_library_file(_mock_conn(), file_id="f1", user_id="u1", lifecycle_action="invalid")
        self.assertIn("INVALID_LIFECYCLE_ACTION", str(ctx.exception))

    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_move_to_folder(self, mock_one, mock_exec):
        mock_one.side_effect = [
            _user_file(folder_id=None),                     # get_file_or_raise
            {"folder_id": "fold-1", "visibility_scope": "user", "owner_user_id": "u1"},  # folder validation
            _user_file(folder_id="fold-1"),                 # get_file_or_raise (reload)
        ]
        conn = _mock_conn()
        result = patch_library_file(conn, file_id="f1", user_id="u1", folder_id="fold-1")
        self.assertEqual(result["folder_id"], "fold-1")

    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_unset_folder(self, mock_one, mock_exec):
        mock_one.side_effect = [
            _user_file(folder_id="fold-1"),
            _user_file(folder_id=None),
        ]
        conn = _mock_conn()
        result = patch_library_file(conn, file_id="f1", user_id="u1", folder_id=None)
        self.assertIsNone(result["folder_id"])


# ─── Soft delete ─────────────────────────────────────────────────────


class TestSoftDeleteFile(unittest.TestCase):
    def setUp(self):
        docs = patch(f"{_FILE_SVC}.fetch_all", return_value=[])
        docs.start(); self.addCleanup(docs.stop)
        guard = patch(f"{_FILE_SVC}._file_capability_references", return_value={"skill_count": 0, "delete_blockers": []})
        guard.start()
        self.addCleanup(guard.stop)

    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_soft_delete(self, mock_one, mock_exec):
        mock_one.return_value = _user_file()
        conn = _mock_conn()
        result = soft_delete_file(conn, file_id="f1", user_id="u1")
        self.assertEqual(result["lifecycle_status"], "deleted")
        self.assertIn("deleted_at", result)

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_already_deleted_raises(self, mock_one):
        mock_one.return_value = _user_file(lifecycle_status="deleted")
        with self.assertRaises(ValueError) as ctx:
            soft_delete_file(_mock_conn(), file_id="f1", user_id="u1")
        self.assertIn("ALREADY_DELETED", str(ctx.exception))

# ─── References ──────────────────────────────────────────────────────


class TestGetFileReferences(unittest.TestCase):
    def setUp(self):
        guard = patch(f"{_FILE_SVC}._file_capability_references", return_value={"skill_count": 0, "delete_blockers": []})
        self.capability_refs = guard.start()
        self.addCleanup(guard.stop)

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_references_counts(self, mock_one):
        mock_one.side_effect = [
            # get_file_or_raise
            {"file_id": "f1", "lifecycle_status": "active"},
            # chat count
            {"cnt": 1},
            # review count
            {"cnt": 2},
        ]
        self.capability_refs.return_value = {"skill_count": 3, "delete_blockers": []}
        conn = _mock_conn()
        # Pin the 文档知识 resolver: otherwise this test would scan the real
        # workbench directory and change behaviour depending on the checkout.
        with patch(
            "app.services.document_distillation_workspace_service"
            ".resolve_document_knowledge_for_file",
            return_value={
                "relationship_status": "unlinked",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 0,
            },
        ):
            result = get_file_references(conn, file_id="f1", user_id="u1")
        self.assertEqual(result["skill_count"], 3)
        self.assertEqual(result["chat_count"], 1)
        self.assertEqual(result["review_count"], 2)
        self.assertEqual(result["document_knowledge_count"], 0)

    def _references_with_resolver(self, resolved):
        mock_one_values = [
            {"file_id": "f1", "lifecycle_status": "active", "owner_user_id": "u1"},
            {"cnt": 0},
            {"cnt": 0},
            {"cnt": 0},
        ]
        with patch(f"{_FILE_SVC}.fetch_one", side_effect=mock_one_values), patch(
            "app.services.document_distillation_workspace_service"
            ".resolve_document_knowledge_for_file",
            return_value=resolved,
        ):
            return get_file_references(_mock_conn(), file_id="f1", user_id="u1")

    def test_exact_binding_is_counted_as_a_document_knowledge_reference(self):
        result = self._references_with_resolver(
            {
                "relationship_status": "ready",
                "document_id": "doc-1",
                "run_id": None,
                "run_state": None,
                "exact_document_count": 1,
                "hash_candidate_count": 1,
            }
        )
        self.assertEqual(1, result["document_knowledge_count"])
        self.assertEqual("doc-1", result["document_knowledge_document_id"])
        self.assertEqual("ready", result["document_knowledge_relationship_status"])

    def test_run_state_is_exposed_so_the_ui_can_tell_retryable_from_terminal(self):
        """`recoverable_run` covers both "retry this" and "this failed for good".
        Without run_state the panel would offer a recovery button that is
        guaranteed to 409."""
        result = self._references_with_resolver(
            {
                "relationship_status": "recoverable_run",
                "document_id": "doc-1",
                "run_id": "run-1",
                "run_state": "terminal_not_recoverable",
                "exact_document_count": 1,
                "hash_candidate_count": 1,
            }
        )
        self.assertEqual("run-1", result["document_knowledge_run_id"])
        self.assertEqual(
            "terminal_not_recoverable", result["document_knowledge_run_state"]
        )

    def test_hash_candidate_is_not_passed_off_as_a_real_reference(self):
        """A matching hash must not inflate the delete-confirmation count, and it
        must not hand the UI a document_id to open."""
        result = self._references_with_resolver(
            {
                "relationship_status": "identity_unproven",
                "document_id": None,
                "run_id": None,
                "run_state": None,
                "exact_document_count": 0,
                "hash_candidate_count": 2,
            }
        )
        self.assertEqual(0, result["document_knowledge_count"])
        self.assertIsNone(result["document_knowledge_document_id"])
        self.assertEqual(
            "identity_unproven", result["document_knowledge_relationship_status"]
        )


# ─── Reprocess ───────────────────────────────────────────────────────


class TestReprocessFile(unittest.TestCase):
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_not_yet_canonical_document_knowledge_file_cannot_run_generic_kb_reprocess(self, mock_one):
        """Before the file has a canonical parse run its index of record is
        still 文档知识 (document_parse_runs + document_source), so a generic
        library reprocess would manufacture a second, unrelated index over the
        same bytes."""
        mock_one.side_effect = [
            {
                "file_id": "f1",
                "stored_path": "/path/to/file.pdf",
                "lifecycle_status": "active",
                "original_name": "guideline.pdf",
                "visibility_scope": "user",
                "owner_user_id": "u1",
                "source_channel": "document_distillation",
            },
            # kb_documents lookup: no canonical row at all
            None,
        ]
        with self.assertRaises(ValueError) as caught:
            reprocess_file(_mock_conn(), file_id="f1", user_id="u1")
        self.assertIn("DOCUMENT_KNOWLEDGE", str(caught.exception))

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_document_knowledge_file_without_parse_run_still_blocked(self, mock_one):
        """A kb_documents row alone is not enough: the file only leaves the
        workbench's ownership once a canonical parse run exists."""
        mock_one.side_effect = [
            {
                "file_id": "f1",
                "stored_path": "/path/to/file.pdf",
                "lifecycle_status": "active",
                "original_name": "guideline.pdf",
                "visibility_scope": "user",
                "owner_user_id": "u1",
                "source_channel": "document_distillation",
            },
            {
                "doc_id": "d1",
                "parse_status": "success",
                "index_status": "success",
                "active_parse_run_id": None,
                "latest_parse_run_id": None,
            },
        ]
        with self.assertRaises(ValueError) as caught:
            reprocess_file(_mock_conn(), file_id="f1", user_id="u1")
        self.assertIn("DOCUMENT_KNOWLEDGE", str(caught.exception))

    @patch(f"{_FILE_SVC}.enqueue_canonical_ingest", create=True)
    @patch("app.services.kb_service.enqueue_canonical_ingest")
    @patch("app.services.kb_service._check_doc_ingest_lock", return_value=False)
    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_canonical_document_knowledge_file_can_reparse(
        self, mock_one, _mock_exec, _mock_lock, mock_enqueue, _unused
    ):
        """Once the file has a canonical parse run there is only one index left,
        so reparse is the ordinary path — the old refusal no longer applies."""
        mock_enqueue.return_value = {"request_id": "dir_x", "status": "queued"}
        mock_one.side_effect = [
            {
                "file_id": "f1",
                "stored_path": "/path/to/file.pdf",
                "lifecycle_status": "active",
                "original_name": "guideline.pdf",
                "visibility_scope": "user",
                "owner_user_id": "u1",
                "source_channel": "document_distillation",
            },
            {
                "doc_id": "d1",
                "parse_status": "success",
                "index_status": "success",
                "active_parse_run_id": "prun_active",
                "latest_parse_run_id": "prun_active",
            },
            {"last_parse_error_text": None},
        ]

        result = reprocess_file(_mock_conn(), file_id="f1", user_id="u1")

        self.assertEqual(result["doc_id"], "d1")
        self.assertEqual(result["ingest_request_id"], "dir_x")
        self.assertEqual(mock_enqueue.call_args.kwargs["operation_kind"], "reparse")

    @patch("app.services.kb_service.enqueue_canonical_ingest")
    @patch("app.services.kb_service._check_doc_ingest_lock", return_value=False)
    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_reprocess_existing_doc_creates_reparse_request(
        self, mock_one, mock_exec, _mock_lock, mock_enqueue
    ):
        """D2: an explicit user reprocess is a `reparse` — it must allocate a new
        parse version even when the bytes and the policy are unchanged, and it
        must go through a persisted request rather than a bare doc-only job."""
        mock_enqueue.return_value = {"request_id": "dir_abc", "status": "queued"}
        mock_one.side_effect = [
            # get_file_or_raise
            {"file_id": "f1", "stored_path": "/path/to/file.pdf",
             "lifecycle_status": "active", "original_name": "file.pdf",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_channel": "library_upload"},
            # existing doc
            {"doc_id": "d1", "parse_status": "success", "index_status": "success",
             "active_parse_run_id": "prun_1", "latest_parse_run_id": "prun_1"},
            # existing parse error state
            {"last_parse_error_text": None},
        ]
        conn = _mock_conn()

        result = reprocess_file(conn, file_id="f1", user_id="u1")
        self.assertEqual(result["doc_id"], "d1")
        self.assertEqual(result["parse_status"], "pending")
        self.assertEqual(result["ingest_request_id"], "dir_abc")
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["doc_id"], "d1")
        self.assertEqual(kwargs["operation_kind"], "reparse")
        self.assertEqual(kwargs["job_action"], "reprocess")

    @patch("app.services.kb_service.enqueue_canonical_ingest")
    @patch("app.services.kb_service._check_doc_ingest_lock", return_value=False)
    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_reprocess_reports_deferred_while_paused(
        self, mock_one, _mock_exec, _mock_lock, mock_enqueue
    ):
        """§8.1 paused: the request is not created, and the caller must be told
        the document is deferred rather than being shown a fake queued state."""
        mock_enqueue.return_value = {"doc_id": "d1", "status": "deferred",
                                     "index_status": "ingest_deferred"}
        mock_one.side_effect = [
            {"file_id": "f1", "stored_path": "/path/to/file.pdf",
             "lifecycle_status": "active", "original_name": "file.pdf",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_channel": "library_upload"},
            {"doc_id": "d1", "parse_status": "success", "index_status": "success",
             "active_parse_run_id": "prun_1", "latest_parse_run_id": "prun_1"},
            {"last_parse_error_text": None},
        ]

        result = reprocess_file(_mock_conn(), file_id="f1", user_id="u1")
        self.assertEqual(result["index_status"], "ingest_deferred")
        self.assertIsNone(result["ingest_request_id"])

    @patch("app.services.kb_service.enqueue_canonical_ingest")
    @patch("app.services.kb_service._check_doc_ingest_lock", return_value=False)
    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_reprocess_restores_parse_state_when_queue_unavailable(
        self, mock_one, mock_exec, _mock_lock, mock_enqueue
    ):
        """A failed enqueue must not leave the UI claiming "processing", and it
        must not have touched the currently served version."""
        from app.services.kb_service import IngestEnqueueError

        mock_enqueue.side_effect = IngestEnqueueError("d1", "redis down")
        mock_one.side_effect = [
            {"file_id": "f1", "stored_path": "/path/to/file.pdf",
             "lifecycle_status": "active", "original_name": "file.pdf",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_channel": "library_upload"},
            {"doc_id": "d1", "parse_status": "success", "index_status": "success",
             "active_parse_run_id": "prun_1", "latest_parse_run_id": "prun_1"},
            {"last_parse_error_text": "older error"},
        ]

        with self.assertRaises(IngestEnqueueError):
            reprocess_file(_mock_conn(), file_id="f1", user_id="u1")

        restore_calls = [
            call for call in mock_exec.call_args_list
            if "parse_status = %s" in str(call.args[1])
        ]
        self.assertTrue(restore_calls, "expected the previous parse state to be restored")
        self.assertEqual(restore_calls[-1].args[2], ("success", None, "older error", "d1"))

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_mineru_rebuild_rejects_chat_pdf(self, mock_one):
        mock_one.return_value = {
            "file_id": "f1", "stored_path": "/path/to/file.pdf",
            "lifecycle_status": "active", "original_name": "file.pdf",
            "visibility_scope": "user", "owner_user_id": "u1",
            "source_channel": "chat_upload",
        }

        with self.assertRaisesRegex(ValueError, "REQUIRES_LIBRARY_PDF"):
            reprocess_file(
                _mock_conn(), file_id="f1", user_id="u1",
                target_parse_strategy="mineru_table_first",
            )
        self.assertEqual(mock_one.call_count, 1)

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_mineru_rebuild_does_not_infer_pdf_from_stored_path(self, mock_one):
        mock_one.return_value = {
            "file_id": "f1", "stored_path": "/path/to/file.pdf",
            "lifecycle_status": "active", "original_name": "file",
            "visibility_scope": "user", "owner_user_id": "u1",
            "source_channel": "library_upload",
        }

        with self.assertRaisesRegex(ValueError, "TARGET_PARSE_STRATEGY_REQUIRES_PDF"):
            reprocess_file(
                _mock_conn(), file_id="f1", user_id="u1",
                target_parse_strategy="mineru_table_first",
            )
        self.assertEqual(mock_one.call_count, 1)

    @patch("app.services.kb_service.enqueue_canonical_ingest")
    @patch("app.services.kb_service._check_doc_ingest_lock", return_value=False)
    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_mineru_rebuild_uses_explicit_strategy_for_library_pdf(
        self, mock_one, mock_exec, _mock_lock, mock_enqueue
    ):
        mock_enqueue.return_value = {"request_id": "dir_mineru", "status": "queued"}
        mock_one.side_effect = [
            {"file_id": "f1", "stored_path": "/path/to/file.pdf",
             "lifecycle_status": "active", "original_name": "file.pdf",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_channel": "library_upload"},
            {"doc_id": "d1", "parse_status": "success", "index_status": "success",
             "parse_strategy": "fast", "active_parse_run_id": "prun_1",
             "latest_parse_run_id": "prun_1"},
            {"last_parse_error_text": None},
        ]

        result = reprocess_file(
            _mock_conn(), file_id="f1", user_id="u1",
            target_parse_strategy="mineru_table_first",
        )

        self.assertEqual(result["ingest_request_id"], "dir_mineru")
        scheduled_update = mock_exec.call_args_list[0]
        self.assertIn("parse_strategy = %s", scheduled_update.args[1])
        self.assertEqual(scheduled_update.args[2], ("mineru_table_first", "d1"))

    @patch("app.services.ingest_service.enqueue_library_ingest", return_value="pending")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_reprocess_no_existing_doc(self, mock_one, mock_enqueue):
        mock_one.side_effect = [
            # get_file_or_raise
            {"file_id": "f1", "stored_path": "/path/to/file.pdf",
             "lifecycle_status": "active", "original_name": "file.pdf",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_channel": "library_upload"},
            # no existing doc
            None,
        ]
        mock_create = MagicMock(return_value={"doc_id": "d-new"})
        conn = _mock_conn()

        with patch.dict("sys.modules", {
            "app.services.upload_service": MagicMock(
                create_pending_kb_document=mock_create
            ),
        }):
            result = reprocess_file(conn, file_id="f1", user_id="u1")
        self.assertEqual(result["doc_id"], "d-new")
        mock_create.assert_called_once()

    @patch("app.services.ingest_service.enqueue_library_ingest")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_reprocess_legacy_sqlite_without_existing_doc_rejected_before_ingest(self, mock_one, mock_enqueue):
        mock_one.side_effect = [
            # get_file_or_raise
            {"file_id": "f1", "stored_path": "/path/to/encounter.sqlite",
             "lifecycle_status": "active", "original_name": "encounter.sqlite",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_channel": "legacy"},
        ]
        mock_create = MagicMock(return_value={"doc_id": "d-new"})
        conn = _mock_conn()

        with patch.dict("sys.modules", {
            "app.services.upload_service": MagicMock(
                create_pending_kb_document=mock_create
            ),
        }):
            with self.assertRaisesRegex(ValueError, "STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT"):
                reprocess_file(conn, file_id="f1", user_id="u1")

        mock_create.assert_not_called()
        mock_enqueue.assert_not_called()

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_reprocess_chat_artifact_rejected(self, mock_one):
        mock_one.return_value = {
            "file_id": "f1",
            "stored_path": "/path/to/file.html",
            "lifecycle_status": "active",
            "original_name": "file.html",
            "visibility_scope": "user",
            "owner_user_id": "u1",
            "source_channel": "chat_artifact",
        }

        with self.assertRaises(ValueError) as ctx:
            reprocess_file(_mock_conn(), file_id="f1", user_id="u1")
        self.assertIn("REPROCESS_UNSUPPORTED_FOR_CHAT_ARTIFACT", str(ctx.exception))


# ─── Folder CRUD ─────────────────────────────────────────────────────


class TestListFolders(unittest.TestCase):
    @patch(f"{_FOLDER_SVC}.fetch_all")
    def test_list_returns_folders(self, mock_all):
        mock_all.return_value = [
            {"folder_id": "fold-1", "folder_name": "My Folder",
             "visibility_scope": "user", "owner_user_id": "u1",
             "parent_folder_id": None, "sort_order": 0,
             "created_at": "2026-01-01", "updated_at": "2026-01-01",
             "file_count": 3},
        ]
        result = list_folders(_mock_conn(), user_id="u1")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["file_count"], 3)

    @patch(f"{_FOLDER_SVC}.fetch_all")
    def test_list_excludes_deleted(self, mock_all):
        mock_all.return_value = []
        list_folders(_mock_conn(), user_id="u1")
        sql = mock_all.call_args[0][1]
        self.assertIn("deleted_at IS NULL", sql)

    @patch(f"{_FOLDER_SVC}.fetch_all")
    def test_scope_filter(self, mock_all):
        mock_all.return_value = []
        list_folders(_mock_conn(), user_id="u1", scope="system")
        sql = mock_all.call_args[0][1]
        self.assertIn("lf.visibility_scope = %s", sql)


class TestCreateFolder(unittest.TestCase):
    @patch(f"{_FOLDER_SVC}.execute")
    def test_create_success(self, mock_exec):
        conn = _mock_conn()
        result = create_folder(conn, user_id="u1", folder_name="New Folder")
        self.assertIn("folder_id", result)
        self.assertEqual(result["folder_name"], "New Folder")
        self.assertEqual(result["file_count"], 0)
        mock_exec.assert_called_once()
        conn.commit.assert_called_once()

    def test_empty_name_raises(self):
        with self.assertRaises(ValueError) as ctx:
            create_folder(_mock_conn(), user_id="u1", folder_name="")
        self.assertIn("FOLDER_NAME_REQUIRED", str(ctx.exception))

    def test_whitespace_name_raises(self):
        with self.assertRaises(ValueError) as ctx:
            create_folder(_mock_conn(), user_id="u1", folder_name="   ")
        self.assertIn("FOLDER_NAME_REQUIRED", str(ctx.exception))


class TestRenameFolder(unittest.TestCase):
    @patch(f"{_FOLDER_SVC}.execute")
    @patch(f"{_FOLDER_SVC}.fetch_one")
    def test_rename_success(self, mock_one, mock_exec):
        mock_one.return_value = {
            "folder_id": "fold-1", "folder_name": "Old",
            "visibility_scope": "user", "owner_user_id": "u1",
        }
        conn = _mock_conn()
        result = rename_folder(conn, folder_id="fold-1", user_id="u1", new_name="New")
        self.assertEqual(result["folder_name"], "New")

    @patch(f"{_FOLDER_SVC}.fetch_one")
    def test_rename_not_found(self, mock_one):
        mock_one.return_value = None
        with self.assertRaises(ValueError) as ctx:
            rename_folder(_mock_conn(), folder_id="fold-x", user_id="u1", new_name="New")
        self.assertIn("FOLDER_NOT_FOUND", str(ctx.exception))

    def test_rename_empty_name(self):
        with self.assertRaises(ValueError) as ctx:
            rename_folder(_mock_conn(), folder_id="fold-1", user_id="u1", new_name="")
        self.assertIn("FOLDER_NAME_REQUIRED", str(ctx.exception))


class TestDeleteFolder(unittest.TestCase):
    @patch(f"{_FOLDER_SVC}.execute")
    @patch(f"{_FOLDER_SVC}.fetch_one")
    def test_delete_empty_folder(self, mock_one, mock_exec):
        mock_one.side_effect = [
            # _get_folder_or_raise
            {"folder_id": "fold-1", "folder_name": "Empty",
             "visibility_scope": "user", "owner_user_id": "u1"},
            # file count check
            {"cnt": 0},
            # child folder count check
            {"cnt": 0},
        ]
        conn = _mock_conn()
        result = delete_folder(conn, folder_id="fold-1", user_id="u1")
        self.assertTrue(result["deleted"])

    @patch(f"{_FOLDER_SVC}.fetch_one")
    def test_delete_non_empty_files_raises(self, mock_one):
        mock_one.side_effect = [
            {"folder_id": "fold-1", "folder_name": "Has Files",
             "visibility_scope": "user", "owner_user_id": "u1"},
            {"cnt": 3},
        ]
        with self.assertRaises(ValueError) as ctx:
            delete_folder(_mock_conn(), folder_id="fold-1", user_id="u1")
        self.assertIn("FOLDER_NOT_EMPTY", str(ctx.exception))

    @patch(f"{_FOLDER_SVC}.fetch_one")
    def test_delete_with_child_folders_raises(self, mock_one):
        mock_one.side_effect = [
            {"folder_id": "fold-1", "folder_name": "Parent",
             "visibility_scope": "user", "owner_user_id": "u1"},
            # no files
            {"cnt": 0},
            # has child folders
            {"cnt": 2},
        ]
        with self.assertRaises(ValueError) as ctx:
            delete_folder(_mock_conn(), folder_id="fold-1", user_id="u1")
        self.assertIn("FOLDER_NOT_EMPTY", str(ctx.exception))

    @patch(f"{_FOLDER_SVC}.fetch_one")
    def test_delete_not_found(self, mock_one):
        mock_one.return_value = None
        with self.assertRaises(ValueError) as ctx:
            delete_folder(_mock_conn(), folder_id="fold-x", user_id="u1")
        self.assertIn("FOLDER_NOT_FOUND", str(ctx.exception))


# ─── Visibility enforcement ──────────────────────────────────────────


class TestVisibilityEnforcement(unittest.TestCase):
    @patch(f"{_FILE_SVC}.fetch_all")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_list_files_has_visibility(self, mock_one, mock_all):
        mock_one.return_value = {"total": 0}
        mock_all.return_value = []
        list_library_files(_mock_conn(), user_id="u1")
        sql = mock_one.call_args[0][1]
        # Phase 2: unified policy — owner + system-owned global objects + department
        self.assertIn("owner_user_id = %s", sql)
        self.assertIn("department_id IS NULL", sql)

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_get_file_has_visibility(self, mock_one):
        mock_one.return_value = None
        try:
            get_file_or_raise(_mock_conn(), file_id="f1", user_id="u1")
        except ValueError:
            pass
        sql = mock_one.call_args[0][1]
        # Phase 2: unified policy — owner + system-owned global objects
        self.assertIn("owner_user_id = %s", sql)
        self.assertIn("department_id IS NULL", sql)

    @patch(f"{_FOLDER_SVC}.fetch_all")
    def test_list_folders_has_visibility(self, mock_all):
        mock_all.return_value = []
        list_folders(_mock_conn(), user_id="u1")
        sql = mock_all.call_args[0][1]
        # Phase 2: unified policy — owner + system-owned global objects
        self.assertIn("owner_user_id = %s", sql)
        self.assertIn("department_id IS NULL", sql)


# ─── Write authorization ─────────────────────────────────────────────


class TestFileWritePermission(unittest.TestCase):
    """P1: Write permission is separate from read visibility."""

    def test_owner_can_write_own_file(self):
        _check_write_permission(
            _user_file(user_id="u1"), user_id="u1",
        )  # no exception

    def test_non_owner_blocked_from_user_file(self):
        with self.assertRaises(ValueError) as ctx:
            _check_write_permission(
                _user_file(user_id="u1"), user_id="u2",
            )
        self.assertIn("PERMISSION_DENIED", str(ctx.exception))

    def test_non_admin_blocked_from_system_file(self):
        with self.assertRaises(ValueError) as ctx:
            _check_write_permission(
                _system_file(), user_id="u1",
            )
        self.assertIn("PERMISSION_DENIED", str(ctx.exception))

    def test_admin_can_write_system_file(self):
        _check_write_permission(
            _system_file(), user_id="admin1", is_admin=True,
        )  # no exception

    def test_admin_can_write_other_user_file(self):
        # Phase 2: admin is global superadmin, can write any file
        _check_write_permission(
            _user_file(user_id="u1"), user_id="admin1", is_admin=True,
        )  # no exception

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_patch_system_file_blocked_for_non_admin(self, mock_one):
        mock_one.return_value = _system_file()
        with self.assertRaises(ValueError) as ctx:
            patch_library_file(
                _mock_conn(), file_id="f1", user_id="u1",
                display_name="new.pdf",
            )
        self.assertIn("PERMISSION_DENIED", str(ctx.exception))

    @patch(f"{_FILE_SVC}.execute")
    @patch(f"{_FILE_SVC}.fetch_one")
    def test_patch_system_file_allowed_for_admin(self, mock_one, mock_exec):
        mock_one.side_effect = [
            _system_file(),
            _system_file(original_name="new.pdf"),
        ]
        result = patch_library_file(
            _mock_conn(), file_id="f1", user_id="admin1", is_admin=True,
            display_name="new.pdf",
        )
        self.assertEqual(result["original_name"], "new.pdf")

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_delete_system_file_blocked_for_non_admin(self, mock_one):
        mock_one.return_value = _system_file()
        with self.assertRaises(ValueError) as ctx:
            soft_delete_file(_mock_conn(), file_id="f1", user_id="u1")
        self.assertIn("PERMISSION_DENIED", str(ctx.exception))

    @patch(f"{_FILE_SVC}.fetch_one")
    def test_delete_other_user_file_blocked(self, mock_one):
        mock_one.return_value = _user_file(user_id="u2")
        with self.assertRaises(ValueError) as ctx:
            soft_delete_file(_mock_conn(), file_id="f1", user_id="u1")
        self.assertIn("PERMISSION_DENIED", str(ctx.exception))


class TestFolderWritePermission(unittest.TestCase):
    """P1: Folder write authorization."""

    def test_create_system_folder_blocked_for_non_admin(self):
        with self.assertRaises(ValueError) as ctx:
            create_folder(
                _mock_conn(), user_id="u1",
                folder_name="Global", visibility_scope="system",
            )
        self.assertIn("PERMISSION_DENIED", str(ctx.exception))

    @patch(f"{_FOLDER_SVC}.execute")
    def test_create_system_folder_allowed_for_admin(self, mock_exec):
        result = create_folder(
            _mock_conn(), user_id="admin1", is_admin=True,
            folder_name="Global", visibility_scope="system",
        )
        self.assertEqual(result["visibility_scope"], "system")

    @patch(f"{_FOLDER_SVC}.fetch_one")
    def test_rename_system_folder_blocked_for_non_admin(self, mock_one):
        mock_one.return_value = {
            "folder_id": "fold-1", "folder_name": "System Folder",
            "visibility_scope": "system", "owner_user_id": "admin",
        }
        with self.assertRaises(ValueError) as ctx:
            rename_folder(
                _mock_conn(), folder_id="fold-1", user_id="u1",
                new_name="Renamed",
            )
        self.assertIn("PERMISSION_DENIED", str(ctx.exception))

    @patch(f"{_FOLDER_SVC}.fetch_one")
    def test_delete_other_user_folder_blocked(self, mock_one):
        mock_one.return_value = {
            "folder_id": "fold-1", "folder_name": "Someone Else",
            "visibility_scope": "user", "owner_user_id": "u2",
        }
        with self.assertRaises(ValueError) as ctx:
            delete_folder(_mock_conn(), folder_id="fold-1", user_id="u1")
        self.assertIn("PERMISSION_DENIED", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()


class TestPatchFileRoute(unittest.TestCase):
    """Rename/archive send no folder_id; that must keep the folder, while an explicit null moves to 未归类."""

    def _patch(self, body):
        app = _make_library_app(user=_ADMIN_USER, conn=_mock_conn())
        client = TestClient(app, raise_server_exceptions=False)
        with patch("app.api.v1.library._ensure_system_kb_file_write_enabled", return_value=_user_file("admin-1")), \
                patch("app.api.v1.library.patch_library_file", return_value=_user_file("admin-1")) as svc:
            resp = client.patch("/api/v1/library/files/f1", json=body)
        return resp, svc

    def test_rename_without_folder_id_keeps_folder(self):
        resp, svc = self._patch({"display_name": "新名字.pdf"})
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIs(svc.call_args.kwargs["folder_id"], ...)
        self.assertEqual(svc.call_args.kwargs["display_name"], "新名字.pdf")

    def test_archive_without_folder_id_keeps_folder(self):
        resp, svc = self._patch({"lifecycle_action": "archive"})
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIs(svc.call_args.kwargs["folder_id"], ...)

    def test_explicit_null_folder_moves_to_unfiled(self):
        resp, svc = self._patch({"folder_id": None})
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIsNone(svc.call_args.kwargs["folder_id"])

    def test_folder_id_moves(self):
        resp, svc = self._patch({"folder_id": "folder-9"})
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(svc.call_args.kwargs["folder_id"], "folder-9")
