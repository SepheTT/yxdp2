from __future__ import annotations

import unittest

from app.services.external_facade_schema_preflight import (
    REQUIRED_FACADE_TABLES,
    RepoMigrationEvidence,
    _external_run_id_index_problem,
    _runtime_origin_column_problem,
    classify_root_cause,
    inspect_repo_migration_evidence,
    parse_targets,
    render_markdown,
)


def _repo(
    *,
    has_revisions: bool = False,
    missing_tables: list[str] | None = None,
    missing_columns: dict[str, list[str]] | None = None,
    missing_indexes: dict[str, list[str]] | None = None,
) -> RepoMigrationEvidence:
    return RepoMigrationEvidence(
        git_head="abc123",
        has_alembic_env=True,
        has_alembic_versions_dir=has_revisions,
        alembic_revision_files=["backend/alembic/versions/001.py"] if has_revisions else [],
        code_model_missing_tables=missing_tables or [],
        code_model_missing_columns=missing_columns or {},
        code_model_missing_indexes=missing_indexes or {},
    )


def _snapshot(**overrides):
    base = {
        "existing_tables": list(REQUIRED_FACADE_TABLES) + ["general_runs", "review_runs", "alembic_version"],
        "missing_tables": [],
        "missing_columns": {},
        "column_problems": {},
        "missing_indexes": {},
        "index_problems": {},
        "alembic_version_table_present": True,
        "alembic_versions": ["001"],
    }
    base.update(overrides)
    return base


class ExternalFacadeSchemaPreflightTests(unittest.TestCase):
    def test_runtime_origin_column_requires_not_null_internal_default(self):
        self.assertIsNone(
            _runtime_origin_column_problem(
                {
                    "data_type": "text",
                    "is_nullable": "NO",
                    "column_default": "'internal'::text",
                }
            )
        )
        self.assertEqual(
            "nullable",
            _runtime_origin_column_problem(
                {
                    "data_type": "text",
                    "is_nullable": "YES",
                    "column_default": "'internal'::text",
                }
            ),
        )
        self.assertEqual(
            "wrong_default:none",
            _runtime_origin_column_problem(
                {
                    "data_type": "text",
                    "is_nullable": "NO",
                    "column_default": None,
                }
            ),
        )

    def test_external_run_id_index_requires_unique_partial_single_column(self):
        valid = {
            "is_unique": True,
            "is_partial": True,
            "column_names": ["external_run_id"],
            "predicate": "(external_run_id IS NOT NULL)",
        }

        self.assertIsNone(_external_run_id_index_problem(valid))
        self.assertEqual(
            "not_unique",
            _external_run_id_index_problem(
                {
                    **valid,
                    "is_unique": False,
                }
            ),
        )
        self.assertEqual(
            "wrong_columns:['status', 'external_run_id']",
            _external_run_id_index_problem(
                {
                    **valid,
                    "column_names": ["status", "external_run_id"],
                }
            ),
        )
        self.assertEqual(
            "not_partial_external_run_id",
            _external_run_id_index_problem(
                {
                    **valid,
                    "is_partial": False,
                    "predicate": "",
                }
            ),
        )

    def test_schema_ok_classification(self):
        result = classify_root_cause(_snapshot(), _repo())

        self.assertEqual("schema_ok", result["classification"])
        self.assertIn("Proceed to PR 0", result["recommended_next_step"])

    def test_partial_migration_when_subset_exists(self):
        result = classify_root_cause(
            _snapshot(
                missing_tables=["skill_version_external_interfaces"],
                missing_columns={"general_runs": ["runtime_origin"], "review_runs": ["runtime_origin"]},
            ),
            _repo(missing_tables=["skill_version_external_interfaces"]),
        )

        self.assertEqual("partial_migration", result["classification"])
        self.assertIn("subset", " ".join(result["evidence"]))

    def test_missing_alembic_migration_when_production_uses_alembic_without_revisions(self):
        result = classify_root_cause(
            _snapshot(missing_tables=list(REQUIRED_FACADE_TABLES)),
            _repo(has_revisions=False),
            production_uses_alembic="yes",
        )

        self.assertEqual("missing_alembic_migration", result["classification"])
        self.assertEqual("high", result["confidence"])

    def test_no_init_db_classification_when_declared(self):
        result = classify_root_cause(
            _snapshot(missing_tables=["skill_version_external_interfaces"]),
            _repo(has_revisions=False),
            production_calls_init_db="no",
        )

        self.assertEqual("no_init_db_or_missing_migration_path", result["classification"])
        self.assertIn("production_calls_init_db=no", result["evidence"])

    def test_parse_targets_defaults_to_settings_only_when_empty(self):
        parsed = parse_targets(["dev=postgresql://u:p@localhost/db", "staging=postgresql://u:p@host/db"], None)

        self.assertEqual(
            {
                "dev": "postgresql://u:p@localhost/db",
                "staging": "postgresql://u:p@host/db",
            },
            parsed,
        )

    def test_render_markdown_includes_root_cause_memo_fields(self):
        report = {
            "read_only": True,
            "schema": "public",
            "repo": {
                "git_head": "abc123",
                "has_alembic_env": True,
                "alembic_revision_files": [],
                "code_model_missing_tables": ["skill_version_external_interfaces"],
                "code_model_missing_columns": {"general_runs": ["runtime_origin"]},
                "code_model_missing_indexes": {},
            },
            "targets": [
                {
                    "target": "dev",
                    "database": {"database_name": "pharmacy_review"},
                    "alembic_version_table_present": False,
                    "alembic_versions": [],
                    "missing_tables": ["skill_version_external_interfaces"],
                    "missing_columns": {"general_runs": ["runtime_origin"]},
                    "column_problems": {},
                    "missing_indexes": {},
                    "index_problems": {},
                    "root_cause": {
                        "classification": "partial_migration",
                        "confidence": "high",
                        "recommended_next_step": "Add missing expand-only objects.",
                        "evidence": ["target contains only a subset"],
                    },
                }
            ],
        }

        memo = render_markdown(report)

        self.assertIn("External Facade Schema Preflight PR -1a", memo)
        self.assertIn("Root-cause classification: `partial_migration`", memo)
        self.assertIn("Missing tables", memo)

    def test_current_code_model_matches_preflight_required_objects(self):
        evidence = inspect_repo_migration_evidence()

        self.assertEqual([], evidence.code_model_missing_tables)
        self.assertEqual({}, evidence.code_model_missing_columns)
        self.assertEqual({}, evidence.code_model_missing_indexes)
        self.assertTrue(evidence.has_alembic_env)
        self.assertTrue(evidence.has_alembic_revisions)
