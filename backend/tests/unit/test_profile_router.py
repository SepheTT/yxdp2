"""Tests for PR2 profile router (T-R1 through T-R8 + dispatcher tests)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from app.graph.profile_router import GENERAL_ENGINE, MEDICAL_ENGINE, route_by_profile, run_engine_workflow
from app.services.bootstrap import ensure_seed_data
from app.services.review_service import _resolve_engine_profile


# ---------------------------------------------------------------------------
# T-R1 ~ T-R3: Pure function tests (no DB)
# ---------------------------------------------------------------------------


class TestRouteByProfile(unittest.TestCase):
    """T-R1, T-R2, T-R3: route_by_profile pure function."""

    def test_medical_strict(self) -> None:
        """T-R1: medical_strict -> medical."""
        self.assertEqual(route_by_profile("medical_strict"), MEDICAL_ENGINE)

    def test_general_flexible(self) -> None:
        """T-R2: general_flexible -> general."""
        self.assertEqual(route_by_profile("general_flexible"), GENERAL_ENGINE)

    def test_invalid_raises(self) -> None:
        """T-R3: invalid profile -> ValueError."""
        with self.assertRaises(ValueError):
            route_by_profile("invalid")


class TestRunEngineWorkflow(unittest.TestCase):
    """Dispatcher tests: run_engine_workflow routes correctly."""

    def test_general_raises_not_implemented(self) -> None:
        """general_flexible -> NotImplementedError (PR5 placeholder)."""
        with self.assertRaises(NotImplementedError) as ctx:
            run_engine_workflow("general_flexible", None, {})
        self.assertIn("General Engine", str(ctx.exception))


# ---------------------------------------------------------------------------
# T-R4 ~ T-R8: DB-backed tests
# ---------------------------------------------------------------------------


def _save_env(*keys: str) -> dict[str, str | None]:
    return {k: os.environ.get(k) for k in keys}


def _restore_env(saved: dict[str, str | None]) -> None:
    for key, orig in saved.items():
        if orig is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = orig


class TestProfileRouterIntegration(unittest.TestCase):
    """Integration tests that need PostgreSQL + seed data."""

    _ENV_KEYS = ("LLM_MOCK_MODE", "STORAGE_ROOT", "FEATURE_SKILL_PROFILE_ROUTER", "FEATURE_GENERAL_ENGINE")

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        root = Path(self.tmp_dir.name)

        self._saved_env = _save_env(*self._ENV_KEYS)
        os.environ["LLM_MOCK_MODE"] = "true"
        os.environ["STORAGE_ROOT"] = str(root / "storage")
        get_settings.cache_clear()

        init_db()
        with get_conn() as conn:
            ensure_seed_data(conn)
            conn.commit()

    def tearDown(self) -> None:
        _restore_env(self._saved_env)
        get_settings.cache_clear()
        self.tmp_dir.cleanup()

    def _insert_skill(self, execution_profile: str = "medical_strict", review_type: str = "ppi_medication_review") -> str:
        """Insert a minimal skill with the given execution_profile and return skill_id."""
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        now = utc_now_iso()
        with get_conn() as conn:
            execute(
                conn,
                """
                INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                    applicable_review_type, status, execution_profile, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (skill_id, f"test-{execution_profile}", f"test-{skill_id[:8]}",
                 "drug", review_type, "published", execution_profile, now, now),
            )
            # Add a published version so auto-resolution can find it
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                    skill_version_id, skill_id, version_label, clinical_intent,
                    logic_notes, input_schema_json, output_schema_json,
                    rule_templates_json, risk_mapping_rules_json,
                    compiled_dsl_json, validation_result, validation_messages_json,
                    is_published, release_note, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (version_id, skill_id, "v1.0.0", "test", "test", "{}", "{}",
                 "[]", "[]", '{"rules": []}', "pass", "[]", 1, "seed", now),
            )
            conn.commit()
        return skill_id

    # -- T-R4 --
    def test_flag_off_always_medical(self) -> None:
        """T-R4: Flag OFF -> always medical_strict, regardless of skill profile."""
        os.environ["FEATURE_SKILL_PROFILE_ROUTER"] = "false"
        get_settings.cache_clear()

        from app.services.review_service import _apply_engine_routing

        general_skill_id = self._insert_skill("general_flexible")
        with get_conn() as conn:
            result = _apply_engine_routing(conn, [general_skill_id], ["ppi_medication_review"])
        self.assertEqual(result, "medical_strict")

    # -- T-R5 --
    def test_flag_on_medical_strict(self) -> None:
        """T-R5: Flag ON + medical_strict -> returns medical_strict."""
        os.environ["FEATURE_SKILL_PROFILE_ROUTER"] = "true"
        get_settings.cache_clear()

        from app.services.review_service import _apply_engine_routing

        medical_skill_id = self._insert_skill("medical_strict")
        with get_conn() as conn:
            result = _apply_engine_routing(conn, [medical_skill_id], ["ppi_medication_review"])
        self.assertEqual(result, "medical_strict")

    # -- T-R6 --
    def test_flag_on_general_without_engine_raises(self) -> None:
        """T-R6: Flag ON + general_flexible + general engine OFF -> ValueError."""
        os.environ["FEATURE_SKILL_PROFILE_ROUTER"] = "true"
        os.environ["FEATURE_GENERAL_ENGINE"] = "false"
        get_settings.cache_clear()

        from app.services.review_service import _apply_engine_routing

        general_skill_id = self._insert_skill("general_flexible")
        with get_conn() as conn:
            with self.assertRaises(ValueError) as ctx:
                _apply_engine_routing(conn, [general_skill_id], ["ppi_medication_review"])
        self.assertIn("General Engine", str(ctx.exception))

    # -- T-R7 --
    def test_mixed_effective_profiles_raises(self) -> None:
        """T-R7: Two review_types resolve to different profiles -> ValueError."""
        rt_medical = "test_medical_rt_r7"
        rt_general = "test_general_rt_r7"
        self._insert_skill("medical_strict", review_type=rt_medical)
        self._insert_skill("general_flexible", review_type=rt_general)
        with get_conn() as conn:
            with self.assertRaises(ValueError) as ctx:
                _resolve_engine_profile(conn, [], [rt_medical, rt_general])
        self.assertIn("一致", str(ctx.exception))

    # -- T-R8 --
    def test_empty_skill_ids_default(self) -> None:
        """T-R8: _resolve_engine_profile with empty list -> default via auto-resolution."""
        # Use stroke_medication_review: seed skill is medical_strict and no other test
        # inserts general_flexible skills for this review type.
        with get_conn() as conn:
            result = _resolve_engine_profile(conn, [], ["stroke_medication_review"])
        self.assertEqual(result, "medical_strict")

    # -- T-R9 --
    def test_empty_skill_ids_auto_resolves_general(self) -> None:
        """T-R9: Empty skill IDs + only general_flexible skill for review type -> general_flexible."""
        rt = "test_general_only_r9"
        self._insert_skill("general_flexible", review_type=rt)
        with get_conn() as conn:
            result = _resolve_engine_profile(conn, [], [rt])
        self.assertEqual(result, "general_flexible")

    # -- T-R10 --
    def test_partial_selected_partial_auto(self) -> None:
        """T-R10: selected covers 1 review_type, auto resolves the other. Profile from effective skills."""
        rt_a = "test_rt_a_r10"
        rt_b = "test_rt_b_r10"
        skill_a = self._insert_skill("medical_strict", review_type=rt_a)
        self._insert_skill("medical_strict", review_type=rt_b)
        with get_conn() as conn:
            # selected_skill_ids only covers rt_a; rt_b auto-resolves
            result = _resolve_engine_profile(conn, [skill_a], [rt_a, rt_b])
        self.assertEqual(result, "medical_strict")

    # -- T-R11 --
    def test_partial_selected_mixed_profiles_raises(self) -> None:
        """T-R11: selected=medical for rt_a, auto=general for rt_b -> ValueError (mixed)."""
        rt_a = "test_rt_a_r11"
        rt_b = "test_rt_b_r11"
        skill_a = self._insert_skill("medical_strict", review_type=rt_a)
        self._insert_skill("general_flexible", review_type=rt_b)
        with get_conn() as conn:
            with self.assertRaises(ValueError) as ctx:
                _resolve_engine_profile(conn, [skill_a], [rt_a, rt_b])
        self.assertIn("一致", str(ctx.exception))

    # -- T-R12 --
    def test_general_with_engine_on_still_rejects_pr2(self) -> None:
        """T-R12: general_flexible + feature_general_engine=true -> still rejected (PR2 placeholder)."""
        os.environ["FEATURE_SKILL_PROFILE_ROUTER"] = "true"
        os.environ["FEATURE_GENERAL_ENGINE"] = "true"
        get_settings.cache_clear()

        from app.services.review_service import _apply_engine_routing

        rt = "test_general_rt_r12"
        self._insert_skill("general_flexible", review_type=rt)
        with get_conn() as conn:
            with self.assertRaises(ValueError) as ctx:
                _apply_engine_routing(conn, [], [rt])
        self.assertIn("PR5", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
