from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATION_PATH = REPO_ROOT / "backend/alembic/versions/20260516_0001_external_facade_v04_schema.py"
ALEMBIC_ENV_PATH = REPO_ROOT / "backend/alembic/env.py"
ARTIFACT_IMPORT_LINK_MIGRATION_PATH = (
    REPO_ROOT / "backend/alembic/versions/20260516_0003_external_artifact_import_link.py"
)


class ExternalFacadeSchemaPr1bTests(unittest.TestCase):
    def test_expand_only_alembic_revision_exists(self):
        source = MIGRATION_PATH.read_text(encoding="utf-8")

        self.assertIn("revision: str = \"20260516_0001\"", source)
        self.assertIn("CREATE TABLE IF NOT EXISTS skill_version_external_interfaces", source)
        self.assertIn("CREATE INDEX IF NOT EXISTS idx_skill_version_external_interfaces_skill", source)
        self.assertIn("ADD COLUMN IF NOT EXISTS runtime_origin TEXT DEFAULT 'internal'", source)
        self.assertIn("ALTER COLUMN runtime_origin SET NOT NULL", source)

    def test_alembic_env_uses_psycopg3_url(self):
        source = ALEMBIC_ENV_PATH.read_text(encoding="utf-8")

        self.assertIn("postgresql+psycopg://", source)
        self.assertIn("pg_dsn.replace", source)

    def test_alembic_revision_has_no_destructive_calls(self):
        source = MIGRATION_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)

        destructive_patterns = {
            "drop_object": re.compile(
                r"\bDROP\b\s+(?:TABLE|COLUMN|INDEX|VIEW|SCHEMA|DATABASE|CONSTRAINT)\b",
                re.IGNORECASE,
            ),
            "drop_column_attribute": re.compile(r"\bDROP\b\s+(?:DEFAULT|NOT\s+NULL)\b", re.IGNORECASE),
            "truncate": re.compile(r"\bTRUNCATE\b\s+(?:TABLE\s+)?[a-z_]", re.IGNORECASE),
            "delete": re.compile(r"\bDELETE\b\s+FROM\b", re.IGNORECASE),
        }
        sql_literals: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                sql_literals.append(node.value)
        combined = "\n".join(sql_literals)
        for name, pattern in destructive_patterns.items():
            with self.subTest(pattern=name):
                self.assertIsNone(pattern.search(combined))


class ExternalFacadeSchemaPrHTests(unittest.TestCase):
    def test_artifact_import_link_schema_exists_in_model_and_migration(self):
        from app.core import database_pg as db

        self.assertIn("imported_file_id", db.external_run_artifacts.c)
        index_names = {index.name for index in db.external_run_artifacts.indexes}
        self.assertIn("uq_external_artifacts_imported_file_id", index_names)

        source = ARTIFACT_IMPORT_LINK_MIGRATION_PATH.read_text(encoding="utf-8")
        self.assertIn("revision: str = \"20260516_0003\"", source)
        self.assertIn("down_revision: Union[str, None] = \"20260516_0002\"", source)
        self.assertIn("ADD COLUMN IF NOT EXISTS imported_file_id VARCHAR", source)
        self.assertIn("CREATE UNIQUE INDEX IF NOT EXISTS uq_external_artifacts_imported_file_id", source)


if __name__ == "__main__":
    unittest.main()
