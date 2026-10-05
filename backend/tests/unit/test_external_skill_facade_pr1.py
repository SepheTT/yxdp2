from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class ExternalSkillFacadeSchemaTests(unittest.TestCase):
    def test_pr1_metadata_tables_exist(self):
        from app.core import database_pg as db

        for table_name in {
            "external_tenants",
            "external_api_keys",
            "external_skill_exposures",
            "external_skill_runs",
            "external_idempotency_keys",
            "external_run_artifacts",
        }:
            self.assertIn(table_name, db.metadata.tables)

    def test_internal_reverse_link_columns_and_indexes_exist(self):
        from app.core import database_pg as db

        self.assertIn("external_run_id", db.review_runs.c)
        self.assertIn("external_run_id", db.general_runs.c)
        self.assertIn("uq_review_runs_external_run_id", {idx.name for idx in db.review_runs.indexes})
        self.assertIn("uq_general_runs_external_run_id", {idx.name for idx in db.general_runs.indexes})

    def test_v04_runtime_origin_columns_exist(self):
        from app.core import database_pg as db

        for table in (db.review_runs, db.general_runs):
            with self.subTest(table=table.name):
                self.assertIn("runtime_origin", table.c)
                self.assertFalse(table.c.runtime_origin.nullable)
                self.assertEqual("internal", str(table.c.runtime_origin.server_default.arg))

    def test_v04_external_interface_table_exists(self):
        from app.core import database_pg as db
        from sqlalchemy import Text

        self.assertIn("skill_version_external_interfaces", db.metadata.tables)
        table = db.skill_version_external_interfaces
        self.assertEqual(
            {
                "skill_version_id",
                "skill_id",
                "schema_version",
                "interface_json",
                "source",
                "created_by",
                "created_at",
                "updated_at",
            },
            set(table.c.keys()),
        )
        self.assertIsInstance(table.c.skill_version_id.type, Text)
        self.assertIsInstance(table.c.skill_id.type, Text)
        self.assertIn("idx_skill_version_external_interfaces_skill", {idx.name for idx in table.indexes})
        self.assertIn("idx_skill_version_external_interfaces_schema_version", {idx.name for idx in table.indexes})

    def test_v04_init_pg_tables_migration_sql_exists(self):
        from app.core import database_pg as db

        source = Path(db.__file__).read_text(encoding="utf-8")
        self.assertIn('skill_version_external_interfaces = Table(\n    "skill_version_external_interfaces"', source)
        self.assertIn("ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS runtime_origin TEXT DEFAULT 'internal'", source)
        self.assertIn("ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS runtime_origin TEXT DEFAULT 'internal'", source)
        self.assertIn("ALTER TABLE general_runs ALTER COLUMN runtime_origin SET NOT NULL", source)
        self.assertIn("ALTER TABLE review_runs ALTER COLUMN runtime_origin SET NOT NULL", source)

    def test_pr1_does_not_add_platform_v0_tables(self):
        from app.core import database_pg as db

        self.assertNotIn("external_provider_calls", db.metadata.tables)
        self.assertNotIn("external_usage_unit_kinds", db.metadata.tables)
        self.assertNotIn("external_outbox", db.metadata.tables)


class ExternalSkillFacadeAdminHelperTests(unittest.TestCase):
    def test_validate_external_skill_id(self):
        from app.services.external_skill_facade_admin_service import validate_external_skill_id

        self.assertEqual(validate_external_skill_id("case_review_pdf.v1"), "case_review_pdf.v1")
        for invalid in ("CaseReview.v1", "case-review.v1", "case_review_pdf.v1.2", "x" * 65):
            with self.assertRaisesRegex(ValueError, "INVALID_EXTERNAL_SKILL_ID"):
                validate_external_skill_id(invalid)

    def test_validate_adapter_kind(self):
        from app.services.external_skill_facade_admin_service import validate_adapter_kind

        self.assertEqual(validate_adapter_kind("general_json_skill"), "general_json_skill")
        self.assertEqual(validate_adapter_kind("general_file_skill"), "general_file_skill")
        with self.assertRaisesRegex(ValueError, "UNKNOWN_ADAPTER_KIND"):
            validate_adapter_kind("custom_adapter")

    def test_validate_runtime_options_rejects_internal_keys(self):
        from app.services.external_skill_facade_admin_service import validate_runtime_options_no_internal_keys

        self.assertEqual(validate_runtime_options_no_internal_keys({"strict_mode": True}), {"strict_mode": True})
        with self.assertRaisesRegex(ValueError, "FORBIDDEN_INTERNAL_RUNTIME_OPTION"):
            validate_runtime_options_no_internal_keys({"_accessible_kb_doc_ids": ["doc-1"]})

    @patch("app.services.external_skill_facade_admin_service.hash_password", return_value="disabled-hash")
    @patch("app.services.external_skill_facade_admin_service.fetch_one")
    def test_ensure_facade_user_seeds_non_admin_user(self, mock_fetch_one, _mock_hash):
        from app.services.external_skill_facade_admin_service import ensure_facade_user

        mock_fetch_one.return_value = {"user_id": "external_facade:tenant-1"}
        user_id = ensure_facade_user(MagicMock(), tenant_id="tenant-1", department="external")
        sql = mock_fetch_one.call_args.args[1]
        params = mock_fetch_one.call_args.args[2]

        self.assertEqual(user_id, "external_facade:tenant-1")
        self.assertIn("ON CONFLICT (user_id) DO UPDATE", sql)
        self.assertIn("'member'", sql)
        self.assertIn("'standard'", sql)
        self.assertIn("external_facade:tenant-1", params)
        self.assertIn("external_facade_tenant_1", params)

    @patch("app.services.external_skill_facade_admin_service.fetch_one")
    def test_validate_facade_user_rejects_admin(self, mock_fetch_one):
        from app.services.external_skill_facade_admin_service import validate_facade_user

        mock_fetch_one.return_value = {"user_id": "u1", "role": "admin"}
        with self.assertRaisesRegex(ValueError, "FACADE_USER_ADMIN_FORBIDDEN"):
            validate_facade_user(MagicMock(), "u1")

    @patch("app.services.external_skill_facade_admin_service.resolve_runtime_policy")
    def test_validate_general_skill_install_gate_requires_active_install(self, mock_policy):
        from app.services.external_skill_facade_admin_service import validate_general_skill_install_gate

        mock_policy.return_value = {"can_run": False, "reason": "install_required"}
        with self.assertRaisesRegex(ValueError, "SKILL_INSTALL_REQUIRED"):
            validate_general_skill_install_gate(MagicMock(), skill_id="skill-1", facade_user_id="facade")

        mock_policy.return_value = {
            "can_run": True,
            "version_id": "version-1",
            "relationship": "user_install",
            "effective_install_source": "user",
        }
        row = validate_general_skill_install_gate(MagicMock(), skill_id="skill-1", facade_user_id="facade")
        self.assertEqual(row["installed_skill_id"], "skill-1")
        self.assertEqual(row["installed_version_id"], "version-1")
        self.assertEqual(row["relationship"], "user_install")


class ExternalSkillFacadeDefaultHidingTests(unittest.TestCase):
    @patch("app.services.review_service.fetch_all", return_value=[])
    @patch("app.services.review_service.fetch_one", return_value={"total": 0})
    def test_list_reviews_hides_facade_runs_by_default(self, mock_fetch_one, _mock_fetch_all):
        from app.services.review_service import list_reviews

        list_reviews(MagicMock(), role="admin", user_id="admin")
        count_sql = mock_fetch_one.call_args.args[1]
        self.assertIn("rr.external_run_id IS NULL", count_sql)

    @patch("app.services.skill_run_router_service.fetch_all", return_value=[])
    @patch("app.services.skill_run_router_service.fetch_one", return_value={"total": 0})
    def test_unified_skill_run_list_hides_facade_runs_by_default(self, mock_fetch_one, _mock_fetch_all):
        from app.services.skill_run_router_service import list_skill_runs

        list_skill_runs(
            MagicMock(),
            user_id="admin",
            role="admin",
            department=None,
            is_department_head=False,
        )
        count_sql = mock_fetch_one.call_args.args[1]
        self.assertIn("COALESCE(rr.external_run_id, gr.external_run_id) IS NULL", count_sql)


class ProductionSkillRunsViewConsumerRosterTests(unittest.TestCase):
    def _consumer_sources(self) -> dict[str, str]:
        app_root = Path(__file__).resolve().parents[2] / "app"
        sources: dict[str, str] = {}
        for path in app_root.rglob("*.py"):
            rel = path.relative_to(app_root).as_posix()
            if rel == "core/database_pg.py":
                continue
            sources[rel] = path.read_text(encoding="utf-8")
        return sources

    def test_production_skill_runs_view_consumers_are_classified(self):
        sources = self._consumer_sources()
        pattern = re.compile(r"\b(?:production_skill_runs_view|skill_runs_view)\b")
        expected_counts = {
            "api/v1/chat.py": 1,
            "api/v1/skill_test.py": 1,
            "services/audit_service.py": 2,
            "services/general_task_service.py": 1,
            "services/run_artifact_service.py": 1,
            "services/scheduled_task_service.py": 1,
            "services/skill_lifecycle_service.py": 1,
            "services/skill_normalizer/ops_scan.py": 1,
            "services/skill_run_router_service.py": 5,
        }
        actual_counts: dict[str, int] = {}
        for rel, source in sources.items():
            count = len(pattern.findall(source))
            if count:
                actual_counts[rel] = count

        self.assertEqual(expected_counts, actual_counts)

    def test_exclude_consumers_apply_facade_filter(self):
        sources = self._consumer_sources()
        expected_filters = {
            "api/v1/chat.py": ("gr.external_run_id IS NULL", 4),
            "services/audit_service.py": ("gr.external_run_id IS NULL", 1),
            "services/scheduled_task_service.py": ("gr.external_run_id IS NULL", 1),
            "services/skill_lifecycle_service.py": (
                "COALESCE(rr.external_run_id, gr.external_run_id) IS NULL",
                1,
            ),
            "services/skill_normalizer/ops_scan.py": (
                "COALESCE(rr.external_run_id, gr.external_run_id) IS NULL",
                1,
            ),
            "services/skill_run_router_service.py": (
                "COALESCE(rr.external_run_id, gr.external_run_id) IS NULL",
                1,
            ),
        }
        for rel, (needle, expected_min_count) in expected_filters.items():
            with self.subTest(rel=rel):
                self.assertGreaterEqual(sources[rel].count(needle), expected_min_count)
