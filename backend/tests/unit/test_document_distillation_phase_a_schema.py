from __future__ import annotations

import unittest

from app.core.database_pg import metadata


class DocumentDistillationPhaseASchemaTests(unittest.TestCase):
    def test_phase_a_tables_and_version_backrefs_are_declared(self):
        expected_tables = {
            "document_parse_runs",
            "document_blocks",
            "document_tables",
            "document_table_cells",
            "document_coverage_units",
            "document_projection_assets",
        }
        self.assertTrue(expected_tables.issubset(metadata.tables))
        version_columns = set(metadata.tables["distilled_document_versions"].columns.keys())
        self.assertTrue({"parse_run_id", "coverage_hash", "table_asset_hash"}.issubset(version_columns))
        self.assertIn("header_rows_json", metadata.tables["document_tables"].columns)
        self.assertIn("header_path_json", metadata.tables["document_table_cells"].columns)

    def test_parse_run_and_artifact_uniqueness_match_rerun_model(self):
        parse_run = metadata.tables["document_parse_runs"]
        self.assertFalse(parse_run.c.document_id.nullable)
        self.assertFalse(parse_run.c.source_file_id.nullable)
        self.assertFalse(parse_run.c.source_file_sha256.nullable)

        table_constraints = {
            tuple(column.name for column in constraint.columns)
            for constraint in metadata.tables["document_tables"].constraints
            if hasattr(constraint, "columns")
        }
        self.assertIn(("parse_run_id", "table_id"), table_constraints)


if __name__ == "__main__":
    unittest.main()
