from __future__ import annotations

import unittest

from sqlalchemy import DateTime
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.schema import CreateTable


class TestQcProjectionManifestSchema(unittest.TestCase):
    def test_projection_manifest_table_is_exported_without_suppressed_log(self) -> None:
        from app.core.database_pg import metadata, qc_projection_manifest

        self.assertIs(metadata.tables["qc_projection_manifest"], qc_projection_manifest)
        self.assertNotIn("qc_suppressed_log", metadata.tables)

    def test_required_columns_types_nullability_and_defaults(self) -> None:
        from app.core.database_pg import qc_projection_manifest

        required = {
            "review_run_id",
            "kind",
            "last_qc_run_id",
            "projected_finding_ids",
            "projected_evidence_ids",
            "projected_at",
        }
        self.assertEqual(required, set(qc_projection_manifest.c.keys()))
        self.assertIsInstance(qc_projection_manifest.c.projected_finding_ids.type, JSONB)
        self.assertIsInstance(qc_projection_manifest.c.projected_evidence_ids.type, JSONB)
        self.assertIsInstance(qc_projection_manifest.c.projected_at.type, DateTime)
        self.assertTrue(qc_projection_manifest.c.projected_at.type.timezone)

        for column_name in required:
            self.assertFalse(qc_projection_manifest.c[column_name].nullable)

        self.assertIsNone(qc_projection_manifest.c.kind.server_default)
        self.assertIsNone(qc_projection_manifest.c.kind.default)
        projected_at_default = qc_projection_manifest.c.projected_at.server_default
        self.assertIsNotNone(projected_at_default)
        self.assertIn("now()", str(projected_at_default.arg))

    def test_primary_key_is_review_run_and_kind(self) -> None:
        from app.core.database_pg import qc_projection_manifest

        self.assertEqual(
            ["review_run_id", "kind"],
            [column.name for column in qc_projection_manifest.primary_key.columns],
        )

    def test_foreign_keys_target_review_runs_and_qc_run(self) -> None:
        from app.core.database_pg import qc_projection_manifest

        self.assertEqual(self._fk_targets(qc_projection_manifest, "review_run_id"), {"review_runs.run_id"})
        self.assertEqual(self._fk_targets(qc_projection_manifest, "last_qc_run_id"), {"qc_run.qc_run_id"})
        self.assertEqual(self._fk_ondelete(qc_projection_manifest, "review_run_id"), {"CASCADE"})
        self.assertEqual(self._fk_ondelete(qc_projection_manifest, "last_qc_run_id"), {"RESTRICT"})

    def test_indexes_and_kind_constraint_are_present(self) -> None:
        from app.core.database_pg import qc_projection_manifest

        index_names = {index.name for index in qc_projection_manifest.indexes}
        self.assertIn("idx_qc_projection_manifest_last_qc_run", index_names)
        self.assertNotIn("idx_qc_projection_manifest_kind", index_names)

        constraint = next(
            constraint
            for constraint in qc_projection_manifest.constraints
            if constraint.name == "ck_qc_projection_manifest_kind"
        )
        constraint_sql = str(constraint.sqltext.compile(dialect=postgresql.dialect()))
        self.assertEqual("kind IN ('primary','shadow')", constraint_sql)

    def test_postgresql_ddl_compiles_for_projection_manifest(self) -> None:
        from app.core.database_pg import qc_projection_manifest

        ddl = str(CreateTable(qc_projection_manifest).compile(dialect=postgresql.dialect()))
        self.assertIn("CREATE TABLE qc_projection_manifest", ddl)
        self.assertIn("PRIMARY KEY (review_run_id, kind)", ddl)
        self.assertIn("projected_finding_ids JSONB NOT NULL", ddl)
        self.assertIn("projected_evidence_ids JSONB NOT NULL", ddl)
        self.assertIn("projected_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL", ddl)
        self.assertIn("FOREIGN KEY(review_run_id) REFERENCES review_runs (run_id) ON DELETE CASCADE", ddl)
        self.assertIn("FOREIGN KEY(last_qc_run_id) REFERENCES qc_run (qc_run_id) ON DELETE RESTRICT", ddl)

    def test_metadata_sorted_tables_contains_projection_manifest(self) -> None:
        from app.core.database_pg import metadata, qc_projection_manifest

        self.assertIn(qc_projection_manifest, metadata.sorted_tables)

    def _fk_targets(self, table, column_name: str) -> set[str]:
        return {fk.target_fullname for fk in table.c[column_name].foreign_keys}

    def _fk_ondelete(self, table, column_name: str) -> set[str | None]:
        return {fk.ondelete for fk in table.c[column_name].foreign_keys}


if __name__ == "__main__":
    unittest.main()
