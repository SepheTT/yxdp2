"""PR1: Tests for dual-skill DB foundation (schema additions + feature flags)."""
from __future__ import annotations

import os
import sys
import unittest
import unittest.mock
import uuid
from pathlib import Path

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from app.schemas.skills import CreateSkillRequest


class TestFeatureFlags(unittest.TestCase):
    """Test feature flag defaults."""

    def setUp(self) -> None:
        self._env_keys = [
            "FEATURE_SKILL_PROFILE_ROUTER",
            "FEATURE_GENERAL_ENGINE",
            "FEATURE_LINEARRAG",
            "FEATURE_KB_FLEX_BINDING",
            "FEATURE_SKILL_MARKET",
            "FEATURE_PRODUCT_REGISTRY_V1",
            "FEATURE_PRODUCT_REGISTRY_LLM_INTENT",
            "FEATURE_CLINICAL_TABLE_BATCH",
            "FEATURE_SELECTED_SKILL_SNAPSHOT_V1",
            "FEATURE_RETRY_INHERIT_SNAPSHOT",
            "ADMIN_TOKEN",
            "SKILL_MARKET_GITHUB_SOURCES",
        ]
        self._saved = {k: os.environ.pop(k) for k in self._env_keys if k in os.environ}
        # Prevent _load_env_file from re-injecting values from .env
        self._patcher = unittest.mock.patch("app.core.config._load_env_file")
        self._patcher.start()
        get_settings.cache_clear()

    def tearDown(self) -> None:
        self._patcher.stop()
        os.environ.update(self._saved)
        get_settings.cache_clear()

    def test_feature_flags_expected_defaults(self):
        s = get_settings()
        self.assertFalse(s.feature_skill_profile_router)
        self.assertFalse(s.feature_general_engine)
        self.assertFalse(s.feature_linearrag)
        self.assertTrue(s.feature_kb_flex_binding)   # default ON: legacy endpoint is flag-gated
        self.assertFalse(s.feature_skill_market)
        self.assertTrue(s.feature_product_registry_v1)
        self.assertFalse(s.feature_product_registry_llm_intent)
        self.assertTrue(s.feature_clinical_table_batch)
        self.assertFalse(s.feature_selected_skill_snapshot_v1)
        self.assertFalse(s.feature_retry_inherit_snapshot)
        self.assertEqual(s.admin_token, "")
        self.assertEqual(s.skill_market_github_sources, "")

    def test_execution_profile_schema_validation(self):
        with self.assertRaises(ValidationError):
            CreateSkillRequest(
                skill_name="s",
                skill_code="code_1",
                skill_category="drug",
                applicable_review_type="stroke_medication_review",
                execution_profile="invalid_profile",
            )
        payload = CreateSkillRequest(
            skill_name="s",
            skill_code="code_2",
            skill_category="drug",
            applicable_review_type="stroke_medication_review",
            execution_profile="general_flexible",
        )
        self.assertEqual(payload.execution_profile, "general_flexible")


class TestDualSkillSchema(unittest.TestCase):
    """Test new columns and tables added in PR1."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        get_settings.cache_clear()
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        get_settings.cache_clear()

    # ── skills.execution_profile ──

    def test_skill_default_execution_profile(self):
        """Existing skill should default to medical_strict."""
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                   applicable_review_type, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (skill_id, "test", f"tc_{uuid.uuid4().hex[:8]}", "test", "stroke_medication_review", "draft", now, now),
            )
            row = fetch_one(conn, "SELECT execution_profile FROM skills WHERE skill_id = %s", (skill_id,))
            self.assertEqual(row["execution_profile"], "medical_strict")
            conn.rollback()

    def test_skill_custom_execution_profile(self):
        """Create skill with general_flexible profile."""
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                   applicable_review_type, status, execution_profile, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (skill_id, "test", f"tc_{uuid.uuid4().hex[:8]}", "test", "stroke_medication_review", "draft", "general_flexible", now, now),
            )
            row = fetch_one(conn, "SELECT execution_profile FROM skills WHERE skill_id = %s", (skill_id,))
            self.assertEqual(row["execution_profile"], "general_flexible")
            conn.rollback()

    def test_skill_invalid_execution_profile_rejected_by_db(self):
        """DB CHECK constraint should reject unsupported execution_profile."""
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            now = utc_now_iso()
            with self.assertRaises(Exception):
                execute(
                    conn,
                    """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                       applicable_review_type, status, execution_profile, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        skill_id,
                        "test",
                        f"tc_{uuid.uuid4().hex[:8]}",
                        "test",
                        "stroke_medication_review",
                        "draft",
                        "invalid_profile",
                        now,
                        now,
                    ),
                )
            conn.rollback()

    # ── skill_versions new columns ──

    def test_skill_versions_pack_format_default(self):
        """skill_versions.pack_format defaults to native_json."""
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            ver_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                   applicable_review_type, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (skill_id, "test", f"tc_{uuid.uuid4().hex[:8]}", "test", "stroke_medication_review", "draft", now, now),
            )
            execute(
                conn,
                """INSERT INTO skill_versions(skill_version_id, skill_id, version_label, created_at)
                VALUES (%s, %s, %s, %s)""",
                (ver_id, skill_id, "v1", now),
            )
            row = fetch_one(conn, "SELECT pack_format, skill_md_path FROM skill_versions WHERE skill_version_id = %s", (ver_id,))
            self.assertEqual(row["pack_format"], "native_json")
            self.assertIsNone(row["skill_md_path"])
            conn.rollback()

    # ── skill_kb_bindings new columns ──

    def test_skill_kb_bindings_defaults(self):
        """skill_kb_bindings.enabled=1, priority=0 by default."""
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            doc_id = str(uuid.uuid4())
            binding_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                   applicable_review_type, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (skill_id, "test", f"tc_{uuid.uuid4().hex[:8]}", "test", "stroke_medication_review", "draft", now, now),
            )
            execute(
                conn,
                """INSERT INTO kb_documents(doc_id, doc_title, doc_type, upload_status, parse_status, index_status, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (doc_id, "test doc", "guideline", "done", "done", "done", now),
            )
            execute(
                conn,
                """INSERT INTO skill_kb_bindings(binding_id, skill_id, doc_id, binding_scope, created_at)
                VALUES (%s, %s, %s, %s, %s)""",
                (binding_id, skill_id, doc_id, "full", now),
            )
            row = fetch_one(conn, "SELECT enabled, priority FROM skill_kb_bindings WHERE binding_id = %s", (binding_id,))
            self.assertTrue(row["enabled"])
            self.assertEqual(row["priority"], 0)
            conn.rollback()

    # ── review_runs.engine_profile ──

    def test_review_runs_engine_profile_default(self):
        """review_runs.engine_profile defaults to medical_strict."""
        with get_conn() as conn:
            case_id = str(uuid.uuid4())
            run_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at)
                VALUES (%s, %s, %s, %s)""",
                (case_id, "test case", "P001", now),
            )
            execute(
                conn,
                """INSERT INTO review_runs(run_id, case_id, review_types_json, status, created_at)
                VALUES (%s, %s, %s, %s, %s)""",
                (run_id, case_id, "[]", "queued", now),
            )
            row = fetch_one(conn, "SELECT engine_profile, skill_snapshot_json FROM review_runs WHERE run_id = %s", (run_id,))
            self.assertEqual(row["engine_profile"], "medical_strict")
            self.assertIsNone(row["skill_snapshot_json"])
            conn.rollback()

    # ── general_runs table ──

    def test_general_runs_crud(self):
        """general_runs table supports insert and read."""
        with get_conn() as conn:
            run_id = str(uuid.uuid4())
            skill_id = str(uuid.uuid4())
            now = utc_now_iso()
            # Create prerequisite skill
            execute(
                conn,
                """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                   applicable_review_type, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (skill_id, "gen_test", f"gc_{uuid.uuid4().hex[:8]}", "general", "stroke_medication_review", "draft", now, now),
            )
            execute(
                conn,
                """INSERT INTO general_runs(run_id, skill_id, input_text, created_at)
                VALUES (%s, %s, %s, %s)""",
                (run_id, skill_id, "test input", now),
            )
            row = fetch_one(conn, "SELECT * FROM general_runs WHERE run_id = %s", (run_id,))
            self.assertIsNotNone(row)
            self.assertEqual(row["input_text"], "test input")
            self.assertEqual(row["engine_profile"], "general_flexible")
            self.assertEqual(row["user_id"], "system")
            self.assertEqual(row["status"], "queued")
            conn.rollback()

    # ── skill_market_listings table ──

    def test_skill_market_listings_crud(self):
        """skill_market_listings table supports insert and read."""
        with get_conn() as conn:
            lid = str(uuid.uuid4())
            skill_id = str(uuid.uuid4())
            now = utc_now_iso()
            # Create prerequisite skill
            execute(
                conn,
                """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                   applicable_review_type, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (skill_id, "mkt_test", f"mc_{uuid.uuid4().hex[:8]}", "test", "stroke_medication_review", "draft", now, now),
            )
            execute(
                conn,
                """INSERT INTO skill_market_listings(listing_id, skill_id, created_at, updated_at)
                VALUES (%s, %s, %s, %s)""",
                (lid, skill_id, now, now),
            )
            row = fetch_one(conn, "SELECT * FROM skill_market_listings WHERE listing_id = %s", (lid,))
            self.assertIsNotNone(row)
            self.assertEqual(row["install_count"], 0)
            self.assertEqual(row["source_type"], "github")
            self.assertEqual(row["status"], "draft")
            self.assertEqual(row["trust_level"], "untrusted")
            self.assertEqual(row["publisher_id"], "system")
            conn.rollback()

    # ── skill_installs table + UNIQUE constraint ──

    def test_skill_installs_crud_and_unique(self):
        """skill_installs table works and enforces unique(user_id, listing_id)."""
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            lid = str(uuid.uuid4())
            iid1 = str(uuid.uuid4())
            iid2 = str(uuid.uuid4())
            now = utc_now_iso()
            user_id = "user_001"
            # Create prerequisite skill and listing
            execute(
                conn,
                """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                   applicable_review_type, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (skill_id, "inst_test", f"ic_{uuid.uuid4().hex[:8]}", "test", "stroke_medication_review", "draft", now, now),
            )
            execute(
                conn,
                """INSERT INTO skill_market_listings(listing_id, skill_id, created_at, updated_at)
                VALUES (%s, %s, %s, %s)""",
                (lid, skill_id, now, now),
            )
            execute(
                conn,
                """INSERT INTO skill_installs(install_id, user_id, listing_id, installed_skill_id, installed_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s)""",
                (iid1, user_id, lid, skill_id, now, now),
            )
            row = fetch_one(conn, "SELECT * FROM skill_installs WHERE install_id = %s", (iid1,))
            self.assertIsNotNone(row)
            self.assertEqual(row["status"], "active")
            self.assertFalse(row["pin_version"])
            # Duplicate (user_id, listing_id) should raise
            with self.assertRaises(Exception):
                execute(
                    conn,
                    """INSERT INTO skill_installs(install_id, user_id, listing_id, installed_skill_id, installed_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s)""",
                    (iid2, user_id, lid, skill_id, now, now),
                )
            conn.rollback()

    # ── Idempotent init_pg_tables ──

    def test_init_pg_tables_idempotent(self):
        """Calling init_pg_tables twice should not raise."""
        from app.core.database_pg import init_pg_tables
        init_pg_tables()
        init_pg_tables()


if __name__ == "__main__":
    unittest.main()
