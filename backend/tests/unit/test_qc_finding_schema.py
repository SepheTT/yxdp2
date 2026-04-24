from __future__ import annotations

import unittest

from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.schema import CreateTable


class TestQcFindingSchema(unittest.TestCase):
    def test_qc_tables_are_exported_without_suppressed_log(self) -> None:
        from app.core.database_pg import metadata, qc_evidence, qc_finding, qc_finding_targets

        self.assertIs(metadata.tables["qc_finding"], qc_finding)
        self.assertIs(metadata.tables["qc_evidence"], qc_evidence)
        self.assertIs(metadata.tables["qc_finding_targets"], qc_finding_targets)
        self.assertNotIn("qc_suppressed_log", metadata.tables)

    def test_qc_finding_required_columns_and_json_payload(self) -> None:
        from app.core.database_pg import qc_finding

        required = {
            "qc_finding_id",
            "qc_run_id",
            "review_run_id",
            "qc_type",
            "rule_id",
            "rule_code",
            "rule_name",
            "rule_summary",
            "subject_type",
            "subject_ref",
            "chart_document_id",
            "chart_section_id",
            "source_file_id",
            "bundle_fingerprint",
            "severity",
            "status",
            "verifier_status",
            "suppressed_reason",
            "finding_title",
            "finding_detail",
            "recommended_action",
            "confidence",
            "pre_suppress_finding_type",
            "suppressed_original_reasoning_path",
            "suppressed_original_conclusion",
            "suppressed_original_recommendation",
            "suppressed_by_rule_gate",
            "finding_payload",
            "created_at",
            "updated_at",
        }
        self.assertTrue(required.issubset(set(qc_finding.c.keys())))
        self.assertIsInstance(qc_finding.c.finding_payload.type, JSONB)
        self.assertFalse(qc_finding.c.qc_run_id.nullable)
        self.assertFalse(qc_finding.c.review_run_id.nullable)
        self.assertFalse(qc_finding.c.rule_code.nullable)
        self.assertFalse(qc_finding.c.status.nullable)
        self.assertFalse(qc_finding.c.verifier_status.nullable)

    def test_qc_evidence_and_targets_required_columns(self) -> None:
        from app.core.database_pg import qc_evidence, qc_finding_targets

        evidence_required = {
            "qc_evidence_id",
            "qc_finding_id",
            "source_file_id",
            "chart_document_id",
            "chart_section_id",
            "source_kind",
            "source_id",
            "source_chunk_id",
            "page_number",
            "quote_text",
            "evidence_payload",
            "created_at",
        }
        target_required = {
            "qc_finding_target_id",
            "qc_finding_id",
            "chart_document_id",
            "chart_section_id",
            "source_file_id",
            "target_role",
            "target_payload",
            "created_at",
        }
        self.assertTrue(evidence_required.issubset(set(qc_evidence.c.keys())))
        self.assertTrue(target_required.issubset(set(qc_finding_targets.c.keys())))
        self.assertIsInstance(qc_evidence.c.evidence_payload.type, JSONB)
        self.assertIsInstance(qc_finding_targets.c.target_payload.type, JSONB)

    def test_foreign_keys_cover_run_asset_and_child_tables(self) -> None:
        from app.core.database_pg import qc_evidence, qc_finding, qc_finding_targets

        self.assertEqual(self._fk_targets(qc_finding, "qc_run_id"), {"qc_run.qc_run_id"})
        self.assertEqual(self._fk_targets(qc_finding, "review_run_id"), {"review_runs.run_id"})
        self.assertEqual(self._fk_targets(qc_finding, "rule_id"), {"qc_rule.rule_id"})
        self.assertEqual(self._fk_targets(qc_finding, "chart_document_id"), {"chart_document.chart_document_id"})
        self.assertEqual(self._fk_targets(qc_finding, "chart_section_id"), {"chart_section.chart_section_id"})
        self.assertEqual(self._fk_targets(qc_finding, "source_file_id"), {"source_file.source_file_id"})
        self.assertEqual(self._fk_targets(qc_evidence, "qc_finding_id"), {"qc_finding.qc_finding_id"})
        self.assertEqual(self._fk_targets(qc_finding_targets, "qc_finding_id"), {"qc_finding.qc_finding_id"})

    def test_indexes_and_constraints_cover_suppressed_audit_queries(self) -> None:
        from app.core.database_pg import qc_evidence, qc_finding, qc_finding_targets

        finding_indexes = {index.name for index in qc_finding.indexes}
        self.assertIn("idx_qc_finding_qc_run", finding_indexes)
        self.assertIn("idx_qc_finding_review_run", finding_indexes)
        self.assertIn("idx_qc_finding_verifier_status", finding_indexes)
        self.assertIn("idx_qc_finding_status", finding_indexes)
        self.assertIn("idx_qc_finding_rule", finding_indexes)
        self.assertIn("idx_qc_finding_subject", finding_indexes)
        self.assertIn("idx_qc_finding_chart_document", finding_indexes)

        evidence_indexes = {index.name for index in qc_evidence.indexes}
        self.assertIn("idx_qc_evidence_finding", evidence_indexes)
        self.assertIn("idx_qc_evidence_chart_document", evidence_indexes)
        self.assertIn("idx_qc_evidence_source_ref", evidence_indexes)

        target_indexes = {index.name for index in qc_finding_targets.indexes}
        self.assertIn("idx_qc_finding_targets_finding", target_indexes)
        self.assertIn("idx_qc_finding_targets_chart_document", target_indexes)

        constraint_names = {constraint.name for constraint in qc_finding.constraints}
        self.assertIn("ck_qc_finding_status", constraint_names)
        self.assertIn("ck_qc_finding_verifier_status", constraint_names)

    def test_postgresql_ddl_compiles_for_new_tables(self) -> None:
        from app.core.database_pg import qc_evidence, qc_finding, qc_finding_targets

        dialect = postgresql.dialect()
        ddl = "\n".join(
            str(CreateTable(table).compile(dialect=dialect))
            for table in (qc_finding, qc_evidence, qc_finding_targets)
        )
        self.assertIn("CREATE TABLE qc_finding", ddl)
        self.assertIn("CREATE TABLE qc_evidence", ddl)
        self.assertIn("CREATE TABLE qc_finding_targets", ddl)
        self.assertIn("verifier_status", ddl)
        self.assertIn("suppressed_reason", ddl)

    def _fk_targets(self, table, column_name: str) -> set[str]:
        return {fk.target_fullname for fk in table.c[column_name].foreign_keys}


if __name__ == "__main__":
    unittest.main()

