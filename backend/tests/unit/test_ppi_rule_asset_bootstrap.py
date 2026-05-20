from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from app.services.ppi_rule_asset_bootstrap import (
    PPI_RULE_COLLECTION_ID,
    bootstrap_ppi_rule_assets,
    load_ppi_rule_asset_specs,
)


class PpiRuleAssetBootstrapTests(unittest.TestCase):
    def test_loads_five_dimension_ppi_rule_specs(self) -> None:
        specs = load_ppi_rule_asset_specs()

        self.assertGreaterEqual(len(specs), 5)
        self.assertEqual({spec["scope"] for spec in specs}, {"case"})
        self.assertEqual({spec["capability_type"] for spec in specs}, {"medication_analysis"})
        self.assertIn("indication", {spec["dimension"] for spec in specs})
        self.assertIn("duplicate_medication", {spec["dimension"] for spec in specs})
        self.assertIn("dose_route_frequency", {spec["dimension"] for spec in specs})
        self.assertIn("ddi", {spec["dimension"] for spec in specs})
        for spec in specs:
            self.assertIn("ppi_medication_review", spec["applies_to"]["review_types"])

    def test_bootstrap_mapping_covers_all_yaml_kb_doc_keys(self) -> None:
        from app.services.bootstrap import PPI_RULE_KB_DOC_KEYS, SEED_PPI_REFERENCE_DOC_ID

        required_keys = {
            str(key or "").strip()
            for spec in load_ppi_rule_asset_specs()
            for key in ((spec.get("evidence_requirements") or {}).get("kb_doc_keys") or [])
            if str(key or "").strip()
        }

        self.assertEqual(sorted(required_keys - set(PPI_RULE_KB_DOC_KEYS)), [])
        self.assertEqual(
            {PPI_RULE_KB_DOC_KEYS[key] for key in required_keys},
            {SEED_PPI_REFERENCE_DOC_ID},
        )

    def test_bootstrap_upserts_rules_and_kb_sources(self) -> None:
        calls: list[tuple[str, tuple]] = []

        def _capture_execute(_conn, query: str, params: tuple = ()) -> None:
            calls.append((query, params))

        kb_doc_id_by_key = {
            str(key or "").strip(): f"kb-{str(key or '').strip()}"
            for spec in load_ppi_rule_asset_specs()
            for key in ((spec.get("evidence_requirements") or {}).get("kb_doc_keys") or [])
            if str(key or "").strip()
        }
        with patch("app.services.ppi_rule_asset_bootstrap.execute", side_effect=_capture_execute):
            result = bootstrap_ppi_rule_assets(
                object(),
                kb_doc_id_by_key=kb_doc_id_by_key,
                strict_sources=True,
            )

        self.assertEqual(result["collection_id"], PPI_RULE_COLLECTION_ID)
        spec_count = len(load_ppi_rule_asset_specs())
        self.assertEqual(result["rule_count"], spec_count)
        self.assertGreaterEqual(result["linked_source_count"], spec_count)
        self.assertTrue(
            any("INSERT INTO rule_assets" in query for query, _params in calls),
        )
        source_deletes = [
            (query, params)
            for query, params in calls
            if "DELETE FROM rule_asset_sources" in query
        ]
        self.assertTrue(source_deletes)
        self.assertTrue(all("source_trace_json LIKE" in query for query, _params in source_deletes))
        self.assertFalse(any(query.strip() == "DELETE FROM rule_asset_sources WHERE rule_id = %s" for query, _params in source_deletes))
        source_inserts = [
            params
            for query, params in calls
            if "INSERT INTO rule_asset_sources" in query
        ]
        self.assertGreaterEqual(len(source_inserts), spec_count)
        self.assertTrue(all(params[3] for params in source_inserts))
        self.assertTrue(all(json.loads(params[7])["seed"] is True for params in source_inserts))

    def test_strict_sources_requires_mapped_kb_doc(self) -> None:
        with patch("app.services.ppi_rule_asset_bootstrap.execute"):
            with self.assertRaises(ValueError):
                bootstrap_ppi_rule_assets(
                    object(),
                    kb_doc_id_by_key={},
                    strict_sources=True,
                )


if __name__ == "__main__":
    unittest.main()
