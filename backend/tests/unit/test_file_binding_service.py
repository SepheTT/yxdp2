"""Tests for PR8: File-bindings facade service.

Covers:
- file_id → doc_id resolution
- is_searchable=true allows binding
- is_searchable=false returns FILE_NOT_READY_FOR_BINDING
- File not visible to caller → FILE_NOT_FOUND
- No kb_document for file → FILE_NOT_READY_FOR_BINDING
- GET file-bindings returns file_id + file_name
- DELETE file-binding delegates correctly
- Router import smoke test
- Duplicate binding returns already_bound
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.file_binding_service import (
    _resolve_file_doc,
    create_file_binding,
    delete_file_binding,
    list_file_bindings,
)

_SVC = "app.services.file_binding_service"


def _mock_conn():
    conn = MagicMock()
    conn.commit = MagicMock()
    return conn


# ─── Router import smoke test ────────────────────────────────────────


class TestRouterImport(unittest.TestCase):
    def test_import_library_router_with_file_bindings(self):
        import app.api.v1.library as lib_mod
        self.assertTrue(hasattr(lib_mod, "list_file_bindings_api"))
        self.assertTrue(hasattr(lib_mod, "create_file_binding_api"))
        self.assertTrue(hasattr(lib_mod, "delete_file_binding_api"))

    def test_file_binding_routes_require_role(self):
        """All file-binding routes must have require_role dependency."""
        import inspect
        import app.api.v1.library as lib_mod

        for fn_name in ("list_file_bindings_api", "create_file_binding_api", "delete_file_binding_api"):
            fn = getattr(lib_mod, fn_name)
            sig = inspect.signature(fn)
            # Check that at least one parameter uses a Depends whose dependency
            # chains through get_current_user (require_role returns a closure
            # that depends on get_current_user).
            has_role_dep = any(
                hasattr(p.default, "dependency")
                for p in sig.parameters.values()
                if p.name == "_current_user"
            )
            self.assertTrue(
                has_role_dep,
                f"{fn_name} must have _current_user parameter with role dependency",
            )


# ─── _resolve_file_doc ───────────────────────────────────────────────


class TestResolveFileDoc(unittest.TestCase):
    @patch(f"{_SVC}.fetch_one")
    def test_file_visible_and_searchable(self, mock_fetch):
        mock_fetch.return_value = {
            "file_id": "f1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "owner_user_id": "u1",
            "lifecycle_status": "active",
            "doc_id": "d1",
            "is_searchable": True,
            "index_status": "success",
        }
        result = _resolve_file_doc(
            _mock_conn(), file_id="f1", user_id="u1"
        )
        self.assertEqual(result["doc_id"], "d1")
        self.assertEqual(result["file_id"], "f1")

    @patch(f"{_SVC}.fetch_one")
    def test_file_not_visible(self, mock_fetch):
        mock_fetch.return_value = None
        with self.assertRaises(ValueError) as ctx:
            _resolve_file_doc(_mock_conn(), file_id="f1", user_id="u1")
        self.assertEqual(str(ctx.exception), "FILE_NOT_FOUND")

    @patch(f"{_SVC}.fetch_one")
    def test_no_kb_document(self, mock_fetch):
        mock_fetch.return_value = {
            "file_id": "f1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "owner_user_id": "u1",
            "lifecycle_status": "active",
            "doc_id": None,
            "is_searchable": None,
            "index_status": None,
        }
        with self.assertRaises(ValueError) as ctx:
            _resolve_file_doc(_mock_conn(), file_id="f1", user_id="u1")
        self.assertEqual(str(ctx.exception), "FILE_NOT_READY_FOR_BINDING")

    @patch(f"{_SVC}.fetch_one")
    def test_not_searchable(self, mock_fetch):
        mock_fetch.return_value = {
            "file_id": "f1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "owner_user_id": "u1",
            "lifecycle_status": "active",
            "doc_id": "d1",
            "is_searchable": False,
            "index_status": "pending",
        }
        with self.assertRaises(ValueError) as ctx:
            _resolve_file_doc(_mock_conn(), file_id="f1", user_id="u1")
        self.assertEqual(str(ctx.exception), "FILE_NOT_READY_FOR_BINDING")

    @patch(f"{_SVC}.fetch_one")
    def test_system_file_visible_to_all(self, mock_fetch):
        """System files are visible to any authenticated user."""
        mock_fetch.return_value = {
            "file_id": "f1",
            "original_name": "guideline.pdf",
            "visibility_scope": "system",
            "owner_user_id": "admin",
            "lifecycle_status": "active",
            "doc_id": "d1",
            "is_searchable": True,
            "index_status": "success",
        }
        result = _resolve_file_doc(
            _mock_conn(), file_id="f1", user_id="regular_user"
        )
        self.assertEqual(result["doc_id"], "d1")
        # Verify the SQL uses the unified policy (owner + system-owned global)
        call_args = mock_fetch.call_args
        sql = call_args[0][1]
        self.assertIn("owner_user_id = %s", sql)
        self.assertIn("department_id IS NULL", sql)

    @patch(f"{_SVC}.fetch_one")
    def test_visibility_sql_includes_user_filter(self, mock_fetch):
        """Verify the query passes user_id for visibility check."""
        mock_fetch.return_value = None
        with self.assertRaises(ValueError):
            _resolve_file_doc(_mock_conn(), file_id="f1", user_id="u1")
        call_args = mock_fetch.call_args
        params = call_args[0][2]
        # params should be (file_id, user_id)
        self.assertIn("f1", params)
        self.assertIn("u1", params)


# ─── create_file_binding ─────────────────────────────────────────────


class TestCreateFileBinding(unittest.TestCase):
    @patch(f"{_SVC}.bind_existing_doc")
    @patch(f"{_SVC}._resolve_file_doc")
    def test_success(self, mock_resolve, mock_bind):
        mock_resolve.return_value = {
            "file_id": "f1",
            "original_name": "test.pdf",
            "doc_id": "d1",
            "is_searchable": True,
        }
        mock_bind.return_value = {
            "binding_id": "b1",
            "skill_id": "s1",
            "doc_id": "d1",
            "binding_scope": "specific_skill",
            "enabled": True,
            "priority": 0,
            "created_at": "2026-01-01T00:00:00Z",
        }
        result = create_file_binding(
            _mock_conn(), skill_id="s1", file_id="f1", user_id="u1"
        )
        # Should have file_id and file_name enrichment
        self.assertEqual(result["file_id"], "f1")
        self.assertEqual(result["file_name"], "test.pdf")
        self.assertEqual(result["doc_id"], "d1")
        self.assertEqual(result["binding_id"], "b1")
        # Verify bind_existing_doc was called with doc_id
        self.assertEqual(mock_bind.call_count, 1)
        args, kwargs = mock_bind.call_args
        self.assertEqual(args[1], "s1")
        self.assertEqual(args[2], "d1")
        self.assertEqual(kwargs["binding_scope"], "specific_skill")

    @patch(f"{_SVC}._resolve_file_doc")
    def test_file_not_found_propagates(self, mock_resolve):
        mock_resolve.side_effect = ValueError("FILE_NOT_FOUND")
        with self.assertRaises(ValueError) as ctx:
            create_file_binding(
                _mock_conn(), skill_id="s1", file_id="f1", user_id="u1"
            )
        self.assertEqual(str(ctx.exception), "FILE_NOT_FOUND")

    @patch(f"{_SVC}._resolve_file_doc")
    def test_not_ready_propagates(self, mock_resolve):
        mock_resolve.side_effect = ValueError("FILE_NOT_READY_FOR_BINDING")
        with self.assertRaises(ValueError) as ctx:
            create_file_binding(
                _mock_conn(), skill_id="s1", file_id="f1", user_id="u1"
            )
        self.assertEqual(str(ctx.exception), "FILE_NOT_READY_FOR_BINDING")

    @patch(f"{_SVC}.bind_existing_doc")
    @patch(f"{_SVC}._resolve_file_doc")
    def test_already_bound(self, mock_resolve, mock_bind):
        mock_resolve.return_value = {
            "file_id": "f1",
            "original_name": "test.pdf",
            "doc_id": "d1",
            "is_searchable": True,
        }
        mock_bind.side_effect = ValueError("already_bound: doc d1 already bound to skill s1")
        with self.assertRaises(ValueError) as ctx:
            create_file_binding(
                _mock_conn(), skill_id="s1", file_id="f1", user_id="u1"
            )
        self.assertIn("already_bound", str(ctx.exception))

    @patch(f"{_SVC}.bind_existing_doc")
    @patch(f"{_SVC}._resolve_file_doc")
    def test_custom_binding_params(self, mock_resolve, mock_bind):
        mock_resolve.return_value = {
            "file_id": "f1",
            "original_name": "test.pdf",
            "doc_id": "d1",
            "is_searchable": True,
        }
        mock_bind.return_value = {
            "binding_id": "b1", "skill_id": "s1", "doc_id": "d1",
            "binding_scope": "global", "enabled": False, "priority": 5,
            "created_at": "2026-01-01T00:00:00Z",
        }
        create_file_binding(
            _mock_conn(), skill_id="s1", file_id="f1", user_id="u1",
            binding_scope="global", enabled=False, priority=5,
        )
        self.assertEqual(mock_bind.call_count, 1)
        args, kwargs = mock_bind.call_args
        self.assertEqual(args[1], "s1")
        self.assertEqual(args[2], "d1")
        self.assertEqual(kwargs["binding_scope"], "global")
        self.assertEqual(kwargs["enabled"], False)
        self.assertEqual(kwargs["priority"], 5)


# ─── list_file_bindings ──────────────────────────────────────────────


class TestListFileBindings(unittest.TestCase):
    @patch(f"{_SVC}.fetch_all")
    def test_returns_file_id_and_name(self, mock_fetch):
        mock_fetch.return_value = [
            {
                "binding_id": "b1", "skill_id": "s1", "doc_id": "d1",
                "binding_scope": "specific_skill", "enabled": True, "priority": 0,
                "created_at": "2026-01-01T00:00:00Z",
                "doc_title": "My Doc", "file_id": "f1", "file_name": "test.pdf",
            },
        ]
        result = list_file_bindings(
            _mock_conn(), skill_id="s1", user_id="u1"
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["file_id"], "f1")
        self.assertEqual(result[0]["file_name"], "test.pdf")
        self.assertEqual(result[0]["doc_id"], "d1")

    @patch(f"{_SVC}.fetch_all")
    def test_empty_list(self, mock_fetch):
        mock_fetch.return_value = []
        result = list_file_bindings(
            _mock_conn(), skill_id="s1", user_id="u1"
        )
        self.assertEqual(result, [])

    @patch(f"{_SVC}.fetch_all")
    def test_sql_joins_files_table(self, mock_fetch):
        mock_fetch.return_value = []
        list_file_bindings(_mock_conn(), skill_id="s1", user_id="u1")
        sql = mock_fetch.call_args[0][1]
        self.assertIn("LEFT JOIN files f", sql)
        self.assertIn("source_file_id", sql)
        self.assertIn("COALESCE(f.source_channel, '') <> 'external_facade'", sql)

    @patch(f"{_SVC}.fetch_all")
    def test_sql_enforces_visibility(self, mock_fetch):
        """Query must contain visibility filter, not return all bindings."""
        mock_fetch.return_value = []
        list_file_bindings(_mock_conn(), skill_id="s1", user_id="u1")
        sql = mock_fetch.call_args[0][1]
        # Phase 2: unified policy — owner + system-owned global objects
        self.assertIn("owner_user_id = %s", sql)
        self.assertIn("department_id IS NULL", sql)

    @patch(f"{_SVC}.fetch_all")
    def test_user_id_passed_as_param(self, mock_fetch):
        """user_id must be in query params for visibility filtering."""
        mock_fetch.return_value = []
        list_file_bindings(_mock_conn(), skill_id="s1", user_id="u1")
        params = mock_fetch.call_args[0][2]
        self.assertIn("u1", params)

    @patch(f"{_SVC}.fetch_all")
    def test_legacy_bindings_hidden_from_non_admin(self, mock_fetch):
        """SQL passes is_admin=False for legacy binding branch."""
        mock_fetch.return_value = []
        list_file_bindings(_mock_conn(), skill_id="s1", user_id="u1", is_admin=False)
        params = mock_fetch.call_args[0][2]
        # Last param is is_admin boolean for the legacy branch
        self.assertFalse(params[-1])

    @patch(f"{_SVC}.fetch_all")
    def test_legacy_bindings_visible_to_admin(self, mock_fetch):
        """SQL passes is_admin=True for legacy binding branch."""
        mock_fetch.return_value = []
        list_file_bindings(_mock_conn(), skill_id="s1", user_id="admin", is_admin=True)
        params = mock_fetch.call_args[0][2]
        self.assertTrue(params[-1])


# ─── delete_file_binding ─────────────────────────────────────────────


class TestDeleteFileBinding(unittest.TestCase):
    @patch(f"{_SVC}.delete_binding")
    @patch(f"{_SVC}.fetch_one")
    def test_owner_can_delete(self, mock_fetch, mock_delete):
        mock_fetch.return_value = {
            "binding_id": "b1", "source_file_id": "f1",
            "visibility_scope": "user", "owner_user_id": "u1",
            "lifecycle_status": "active",
        }
        mock_delete.return_value = {
            "binding_id": "b1", "skill_id": "s1", "doc_id": "d1",
        }
        result = delete_file_binding(
            _mock_conn(), skill_id="s1", binding_id="b1",
            user_id="u1",
        )
        self.assertEqual(result["binding_id"], "b1")
        self.assertEqual(mock_delete.call_count, 1)

    @patch(f"{_SVC}.fetch_one")
    def test_non_owner_cannot_delete_user_file(self, mock_fetch):
        mock_fetch.return_value = {
            "binding_id": "b1", "source_file_id": "f1",
            "visibility_scope": "user", "owner_user_id": "u1",
            "lifecycle_status": "active",
        }
        with self.assertRaises(ValueError) as ctx:
            delete_file_binding(
                _mock_conn(), skill_id="s1", binding_id="b1",
                user_id="other_user",
            )
        self.assertEqual(str(ctx.exception), "PERMISSION_DENIED")

    @patch(f"{_SVC}.delete_binding")
    @patch(f"{_SVC}.fetch_one")
    def test_admin_can_delete_any(self, mock_fetch, mock_delete):
        mock_fetch.return_value = {
            "binding_id": "b1", "source_file_id": "f1",
            "visibility_scope": "user", "owner_user_id": "u1",
            "lifecycle_status": "active",
        }
        mock_delete.return_value = {"binding_id": "b1", "skill_id": "s1", "doc_id": "d1"}
        result = delete_file_binding(
            _mock_conn(), skill_id="s1", binding_id="b1",
            user_id="admin", is_admin=True,
        )
        self.assertEqual(result["binding_id"], "b1")

    @patch(f"{_SVC}.delete_binding")
    @patch(f"{_SVC}.fetch_one")
    def test_system_file_binding_deletable_by_anyone(self, mock_fetch, mock_delete):
        mock_fetch.return_value = {
            "binding_id": "b1", "source_file_id": "f1",
            "visibility_scope": "system", "owner_user_id": "admin",
            "lifecycle_status": "active",
        }
        mock_delete.return_value = {"binding_id": "b1", "skill_id": "s1", "doc_id": "d1"}
        result = delete_file_binding(
            _mock_conn(), skill_id="s1", binding_id="b1",
            user_id="regular_user",
        )
        self.assertEqual(result["binding_id"], "b1")

    @patch(f"{_SVC}.fetch_one")
    def test_legacy_binding_non_admin_denied(self, mock_fetch):
        """Legacy bindings (no source_file_id) require admin to delete."""
        mock_fetch.return_value = {
            "binding_id": "b1", "source_file_id": None,
            "visibility_scope": None, "owner_user_id": None,
            "lifecycle_status": None,
        }
        with self.assertRaises(ValueError) as ctx:
            delete_file_binding(
                _mock_conn(), skill_id="s1", binding_id="b1",
                user_id="u1",
            )
        self.assertEqual(str(ctx.exception), "PERMISSION_DENIED")

    @patch(f"{_SVC}.fetch_one")
    def test_binding_not_found(self, mock_fetch):
        mock_fetch.return_value = None
        with self.assertRaises(ValueError) as ctx:
            delete_file_binding(
                _mock_conn(), skill_id="s1", binding_id="b1",
                user_id="u1",
            )
        self.assertEqual(str(ctx.exception), "BINDING_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
