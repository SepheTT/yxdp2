"""PR-K: KB Flex Binding unit tests (T-K1 ~ T-K11)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestBuildBindingScopeFilter(unittest.TestCase):
    """T-K7: _build_binding_scope_filter includes enabled=TRUE."""

    def test_include_all_bound_has_enabled(self) -> None:
        from app.services.kb_service import _build_binding_scope_filter

        sql, params = _build_binding_scope_filter(skill_ids=[], include_all_bound=True)
        self.assertIn("enabled IS TRUE", sql)
        self.assertEqual(params, [])

    def test_with_skill_ids_has_enabled(self) -> None:
        from app.services.kb_service import _build_binding_scope_filter

        sql, params = _build_binding_scope_filter(skill_ids=["s1", "s2"], include_all_bound=False)
        self.assertIn("enabled IS TRUE", sql)
        self.assertIn("skb.skill_id IN", sql)
        self.assertEqual(params, ["s1", "s2"])

    def test_no_skill_ids_has_enabled(self) -> None:
        from app.services.kb_service import _build_binding_scope_filter

        sql, params = _build_binding_scope_filter(skill_ids=[], include_all_bound=False)
        self.assertIn("enabled IS TRUE", sql)
        self.assertIn("global", sql)
        self.assertEqual(params, [])


class TestGetSelectableKb(unittest.TestCase):
    """T-K1: get_selectable_kb returns index_status='success' docs with already_bound."""

    @patch("app.services.kb_service.fetch_all")
    def test_returns_docs_with_already_bound(self, mock_fetch_all: MagicMock) -> None:
        from app.services.kb_service import get_selectable_kb

        mock_fetch_all.return_value = [
            {"doc_id": "d1", "doc_title": "Guide A", "binding_id": "b1"},
            {"doc_id": "d2", "doc_title": "Guide B", "binding_id": None},
        ]

        result = get_selectable_kb(MagicMock(), "skill-1")
        self.assertEqual(len(result), 2)
        self.assertTrue(result[0]["already_bound"])
        self.assertFalse(result[1]["already_bound"])

        sql = mock_fetch_all.call_args[0][1]
        self.assertIn("index_status = 'success'", sql)


class TestBindExistingDoc(unittest.TestCase):
    """T-K2, T-K3: bind_existing_doc success and duplicate handling."""

    @patch("app.services.kb_service.uuid.uuid4", return_value="b1")
    @patch("app.services.kb_service.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.services.kb_service.execute")
    @patch("app.services.kb_service.fetch_one")
    def test_bind_success(self, mock_fetch_one: MagicMock, mock_execute: MagicMock, _mock_now: MagicMock, _mock_uuid: MagicMock) -> None:
        from app.services.kb_service import bind_existing_doc

        mock_fetch_one.side_effect = [
            {"skill_id": "s1"},  # skill exists
            {"doc_id": "d1"},    # doc exists
            {"binding_id": "b1"}, # read back insert
        ]

        result = bind_existing_doc(MagicMock(), "s1", "d1", enabled=True, priority=5)
        self.assertEqual(result["skill_id"], "s1")
        self.assertEqual(result["doc_id"], "d1")
        self.assertEqual(result["priority"], 5)
        self.assertTrue(result["enabled"])
        self.assertIn("binding_id", result)

    @patch("app.services.kb_service.execute")
    @patch("app.services.kb_service.fetch_one")
    def test_bind_duplicate_raises_already_bound(self, mock_fetch_one: MagicMock, mock_execute: MagicMock) -> None:
        from app.services.kb_service import bind_existing_doc

        mock_fetch_one.side_effect = [
            {"skill_id": "s1"},
            {"doc_id": "d1"},
            {"binding_id": "existing"},
        ]

        with self.assertRaises(ValueError) as ctx:
            bind_existing_doc(MagicMock(), "s1", "d1")
        self.assertIn("already_bound:", str(ctx.exception))


class TestUpdateBinding(unittest.TestCase):
    """T-K4, T-K5: update_binding ownership check and success."""

    @patch("app.services.kb_service.fetch_one")
    def test_update_wrong_skill_raises(self, mock_fetch_one: MagicMock) -> None:
        from app.services.kb_service import update_binding

        mock_fetch_one.return_value = None  # no row found

        with self.assertRaises(ValueError) as ctx:
            update_binding(MagicMock(), "wrong-skill", "b1", enabled=False)
        self.assertIn("not found or does not belong", str(ctx.exception))

    @patch("app.services.kb_service.execute")
    @patch("app.services.kb_service.fetch_one")
    def test_update_success(self, mock_fetch_one: MagicMock, mock_execute: MagicMock) -> None:
        from app.services.kb_service import update_binding

        mock_fetch_one.return_value = {
            "binding_id": "b1", "skill_id": "s1", "doc_id": "d1",
            "binding_scope": "specific_skill", "enabled": True, "priority": 0,
        }

        result = update_binding(MagicMock(), "s1", "b1", enabled=False, priority=10)
        self.assertFalse(result["enabled"])
        self.assertEqual(result["priority"], 10)
        mock_execute.assert_called_once()


class TestDeleteBinding(unittest.TestCase):
    """T-K6: delete_binding ownership check + deletion."""

    @patch("app.services.kb_service.fetch_one")
    def test_delete_wrong_skill_raises(self, mock_fetch_one: MagicMock) -> None:
        from app.services.kb_service import delete_binding

        mock_fetch_one.return_value = None

        with self.assertRaises(ValueError):
            delete_binding(MagicMock(), "wrong-skill", "b1")

    @patch("app.services.kb_service.execute")
    @patch("app.services.kb_service.fetch_one")
    def test_delete_success(self, mock_fetch_one: MagicMock, mock_execute: MagicMock) -> None:
        from app.services.kb_service import delete_binding

        mock_fetch_one.return_value = {
            "binding_id": "b1", "skill_id": "s1", "doc_id": "d1",
            "binding_scope": "specific_skill", "enabled": True, "priority": 0,
        }

        result = delete_binding(MagicMock(), "s1", "b1")
        self.assertEqual(result["binding_id"], "b1")
        mock_execute.assert_called_once()


class TestCheckKbReadinessEnabled(unittest.TestCase):
    """T-K10: check_kb_readiness only counts enabled bindings."""

    @patch("app.services.kb_service._table_exists", return_value=True)
    @patch("app.services.kb_service.fetch_one")
    def test_readiness_check1_uses_enabled(self, mock_fetch_one: MagicMock, _mock_table: MagicMock) -> None:
        from app.services.kb_service import check_kb_readiness

        mock_fetch_one.side_effect = [
            {"cnt": 0},  # Check 1: no enabled bindings
        ]

        result = check_kb_readiness(MagicMock(), ["s1"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["reason"], "no_bindings")

        sql = mock_fetch_one.call_args_list[0][0][1]
        self.assertIn("enabled IS TRUE", sql)


class TestApiFeatureFlag(unittest.TestCase):
    """T-K8: feature flag off -> 404 for new and legacy endpoints."""

    def test_feature_gate_raises_404_when_off(self) -> None:
        from unittest.mock import PropertyMock

        with patch("app.api.v1.kb.get_settings") as mock_settings:
            settings_obj = MagicMock()
            type(settings_obj).feature_kb_flex_binding = PropertyMock(return_value=False)
            mock_settings.return_value = settings_obj

            from app.api.v1.kb import _require_kb_flex_feature
            from fastapi import HTTPException

            with self.assertRaises(HTTPException) as ctx:
                _require_kb_flex_feature()
            self.assertEqual(ctx.exception.status_code, 404)


class TestApiAdminAuth(unittest.TestCase):
    """T-K9: no admin token -> 403."""

    def test_require_admin_raises_403_without_token(self) -> None:
        from app.api.deps import require_admin
        from fastapi import HTTPException

        with patch("app.api.deps.get_settings") as mock_settings:
            settings_obj = MagicMock()
            settings_obj.admin_token = "secret123"
            mock_settings.return_value = settings_obj

            with self.assertRaises(HTTPException) as ctx:
                require_admin(x_admin_token=None)
            self.assertEqual(ctx.exception.status_code, 403)

            with self.assertRaises(HTTPException) as ctx:
                require_admin(x_admin_token="wrong")
            self.assertEqual(ctx.exception.status_code, 403)


class TestStrictModeEnabledOnly(unittest.TestCase):
    """T-K11: strict-mode pre-check only counts enabled bindings."""

    @patch("app.services.review_service.fetch_all")
    def test_strict_mode_uses_enabled_case_when(self, mock_fetch_all: MagicMock) -> None:
        from app.services.review_service import _assert_kb_bindings_ready

        mock_fetch_all.return_value = [
            {"skill_id": "s1", "skill_name": "Test Skill", "binding_count": 0},
        ]

        with self.assertRaises(ValueError) as ctx:
            _assert_kb_bindings_ready(
                MagicMock(), ["s1"], ["stroke_medication_review"],
                strict_mode=True, allow_case_only=False,
            )
        self.assertIn("strict_mode", str(ctx.exception))

        sql = mock_fetch_all.call_args[0][1]
        self.assertIn("CASE WHEN skb.enabled IS TRUE", sql)


if __name__ == "__main__":
    unittest.main()
