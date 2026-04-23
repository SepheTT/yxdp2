from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestChartAssetsSchemaRules(unittest.TestCase):
    def test_document_subtype_audit_is_one_to_one_with_document(self):
        from app.core.database_pg import document_subtype_audit

        unique_names = {
            constraint.name for constraint in document_subtype_audit.constraints if getattr(constraint, "name", None)
        }
        self.assertIn("uq_document_subtype_audit_document", unique_names)

    def test_qc_rule_has_required_checks(self):
        from app.core.database_pg import qc_rule

        check_names = {constraint.name for constraint in qc_rule.constraints if getattr(constraint, "name", None)}
        self.assertIn("qc_rule_subtype_consistency", check_names)
        self.assertIn("qc_rule_signoff_gate", check_names)


if __name__ == "__main__":
    unittest.main()
