from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from app.services import knowledge_item_source_adapters as adapters
from app.skills_runtime.structured_asset_provenance import quote_hash


ROOT = Path(__file__).resolve().parents[3]
CLINICAL_DICT_DIR = ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries"


class KnowledgeItemSourceAdapterTests(unittest.TestCase):
    def test_source_audit_reports_raw_counts_not_canonical_counts(self) -> None:
        report = adapters.build_source_audit(ROOT)
        clinical = _candidate(report, "clinical_dictionaries_json")

        self.assertTrue(clinical["exists"])
        self.assertEqual(clinical["raw_record_count_unit"], "json_top_level_entry")
        self.assertGreater(clinical["raw_record_count"], 0)
        self.assertIn("raw_per_file_counts", clinical)
        self.assertNotIn("canonical_record_count", clinical)
        self.assertFalse(report["writes_db"])

    def test_json_dir_adapter_reports_canonical_counts(self) -> None:
        result = adapters.adapt_clinical_dictionaries_json_dir(CLINICAL_DICT_DIR)

        self.assertGreater(result["canonical_record_count"], 0)
        self.assertEqual(result["canonical_record_count_unit"], "canonical_source_record")
        self.assertEqual(
            result["canonical_record_count"],
            sum(result["per_file_canonical_record_counts"].values()),
        )
        self.assertEqual(
            result["source_manifest"]["raw_record_count"],
            result["canonical_record_count"],
        )

    def test_directory_hash_is_stable_across_file_traversal_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "b.json").write_text('{"entries":[{"entry_id":"b"}]}', encoding="utf-8")
            (root / "a.json").write_text('{"entries":[{"entry_id":"a"}]}', encoding="utf-8")

            first, first_entries = adapters.canonical_dir_hash(root)
            second, second_entries = adapters.canonical_dir_hash(root)

        self.assertEqual(first, second)
        self.assertEqual(first_entries, second_entries)
        self.assertEqual([entry["relative_path"] for entry in first_entries], ["a.json", "b.json"])

    def test_schema_fingerprint_changes_on_shape_not_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            path = root / "ddi_catalog.json"
            path.write_text(
                json.dumps({"interacting_drugs": [{"drug": "A", "severity": "major"}]}),
                encoding="utf-8",
            )
            original = adapters.json_dir_schema_fingerprint(root)

            path.write_text(
                json.dumps({"interacting_drugs": [{"drug": "B", "severity": "minor"}]}),
                encoding="utf-8",
            )
            same_shape = adapters.json_dir_schema_fingerprint(root)

            path.write_text(
                json.dumps({"interacting_drugs": [{"drug": "B", "severity": "minor", "mechanism": "x"}]}),
                encoding="utf-8",
            )
            changed_shape = adapters.json_dir_schema_fingerprint(root)

        self.assertEqual(original, same_shape)
        self.assertNotEqual(original, changed_shape)

    def test_source_manifest_id_changes_when_version_inputs_change(self) -> None:
        base = adapters.source_manifest_id(
            source_authority="source_a",
            source_sha256="sha256:source",
            schema_fingerprint="sha256:schema",
            normalization_map_sha256=None,
        )

        self.assertEqual(
            base,
            adapters.source_manifest_id(
                source_authority="source_a",
                source_sha256="sha256:source",
                schema_fingerprint="sha256:schema",
                normalization_map_sha256=None,
            ),
        )
        self.assertNotEqual(
            base,
            adapters.source_manifest_id(
                source_authority="source_a",
                source_sha256="sha256:source2",
                schema_fingerprint="sha256:schema",
                normalization_map_sha256=None,
            ),
        )
        self.assertNotEqual(
            base,
            adapters.source_manifest_id(
                source_authority="source_a",
                source_sha256="sha256:source",
                schema_fingerprint="sha256:schema2",
                normalization_map_sha256=None,
            ),
        )
        self.assertNotEqual(
            base,
            adapters.source_manifest_id(
                source_authority="source_a",
                source_sha256="sha256:source",
                schema_fingerprint="sha256:schema",
                normalization_map_sha256="sha256:map",
            ),
        )
        self.assertNotEqual(
            base,
            adapters.source_manifest_id(
                source_authority="source_a",
                source_sha256="sha256:source",
                schema_fingerprint="sha256:schema",
                normalization_map_sha256=None,
                stable_identity_scheme_version="stable_item_key_v2",
            ),
        )

    def test_stable_item_key_is_manifest_independent_but_versioned_id_changes(self) -> None:
        stable = adapters.stable_item_key("source_a", "record_1", "ddi")
        manifest_a = adapters.source_manifest_id(
            source_authority="source_a",
            source_sha256="sha256:source_a",
            schema_fingerprint="sha256:schema",
            normalization_map_sha256=None,
        )
        manifest_b = adapters.source_manifest_id(
            source_authority="source_a",
            source_sha256="sha256:source_b",
            schema_fingerprint="sha256:schema",
            normalization_map_sha256=None,
        )

        self.assertEqual(stable, adapters.stable_item_key("source_a", "record_1", "ddi"))
        self.assertNotEqual(
            adapters.versioned_item_id(manifest_a, stable),
            adapters.versioned_item_id(manifest_b, stable),
        )

    def test_different_source_authority_prevents_cross_source_stable_key_collision(self) -> None:
        self.assertNotEqual(
            adapters.stable_item_key("source_a", "record_1", "ddi"),
            adapters.stable_item_key("source_b", "record_1", "ddi"),
        )

    def test_degraded_identity_uses_nfkc_normalized_claim_text(self) -> None:
        full_width = adapters.degraded_stable_item_key(
            source_authority="source_a",
            item_type_hint="definition",
            claim_text=" 奥美拉唑（２０mg） ",
            quote_hashes=["sha256:b", "sha256:a"],
        )
        half_width = adapters.degraded_stable_item_key(
            source_authority="source_a",
            item_type_hint="definition",
            claim_text="奥美拉唑(20mg)",
            quote_hashes=["sha256:a", "sha256:b"],
        )

        self.assertEqual(full_width, half_width)

    def test_canonical_source_refs_preserve_provenance_and_compute_quote_hash(self) -> None:
        result = adapters.adapt_clinical_dictionaries_json_dir(CLINICAL_DICT_DIR)
        record = next(row for row in result["canonical_records"] if row["source_refs"])
        ref = record["source_refs"][0]

        for key in (
            "owner_type",
            "owner_id",
            "doc_title",
            "paragraph_id",
            "source_type",
            "retrieval_score",
        ):
            self.assertIn(key, ref)
        self.assertEqual(ref["quote_hash"], quote_hash(ref["quote_text"]))

    def test_scalar_keyword_records_use_content_stable_source_record_id(self) -> None:
        result = adapters.adapt_clinical_dictionaries_json_dir(CLINICAL_DICT_DIR)
        keyword_records = [
            row
            for row in result["canonical_records"]
            if row["raw_payload"]["relative_path"] == "special_population_flags.json"
        ]

        self.assertEqual(len(keyword_records), 27)
        self.assertNotIn("degraded_identity", {row["identity_quality"] for row in keyword_records})
        self.assertFalse(any(":index_" in row["source_record_id"] for row in keyword_records))

    def test_index_fallback_records_are_marked_degraded_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "dose_table.json").write_text(
                json.dumps({"entries": [{"unknown": {"nested": "payload"}}]}),
                encoding="utf-8",
            )

            result = adapters.adapt_clinical_dictionaries_json_dir(root)

        record = result["canonical_records"][0]
        self.assertIn(":index_", record["source_record_id"])
        self.assertEqual(record["identity_quality"], "degraded_identity")

    def test_probe_reports_per_file_source_ref_coverage(self) -> None:
        result = adapters.adapt_clinical_dictionaries_json_dir(CLINICAL_DICT_DIR)
        report = adapters.build_probe_report(result)

        coverage = report["per_file_source_ref_coverage"]
        self.assertEqual(coverage["ddi_catalog.json"]["coverage"], 1.0)
        self.assertEqual(coverage["special_population_flags.json"]["coverage"], 0.0)

    def test_fake_ids_do_not_complete_normalization(self) -> None:
        status = adapters.normalization_status_from_subject(
            {"drug_ids": ["fake-drug-id"]},
            {"drug_ids": {"omeprazole"}},
        )

        self.assertEqual(status, "unresolved")

    def test_sqlite_schema_uses_readonly_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            sqlite_path = Path(tmpdir) / "readonly.sqlite"
            import sqlite3

            with sqlite3.connect(str(sqlite_path)) as conn:
                conn.execute("CREATE TABLE sample(id TEXT PRIMARY KEY)")

            with adapters._connect_sqlite_readonly(sqlite_path) as conn:  # noqa: SLF001 - contract-level smoke
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("CREATE TABLE should_fail(id TEXT PRIMARY KEY)")

    def test_probe_does_not_import_database_helpers(self) -> None:
        source = Path(adapters.__file__).read_text(encoding="utf-8")

        self.assertNotIn("from app.core.database", source)
        self.assertNotIn("import psycopg", source)


def _candidate(report: dict[str, object], candidate_id: str) -> dict[str, object]:
    for row in report["candidates"]:  # type: ignore[index]
        if row["candidate_id"] == candidate_id:
            return row
    raise AssertionError(f"candidate not found: {candidate_id}")


if __name__ == "__main__":
    unittest.main()
