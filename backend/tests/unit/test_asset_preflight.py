from __future__ import annotations

import copy
import unittest
import uuid

from app.core.database import close_pool, execute, fetch_all, fetch_one, get_conn, loads_json
from app.core.database_pg import init_pg_tables
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from backend.tests.support.asset_v1a_utils import minimal_asset_rule


class AssetPreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def _valid_rule(self, rule_id: str = "preflight_rule_v1") -> dict:
        rule = minimal_asset_rule(rule_id)
        rule["evidence_grade"] = "A"
        rule["alert_level"] = "warning"
        return rule

    def _valid_payload(self) -> tuple[dict, dict[str, str]]:
        rule = self._valid_rule()
        quote = rule["source_refs"][0]["quote_text"]
        chunk_id = rule["source_refs"][0]["source_chunk_id"]
        return {
            "rules": [rule],
            "dictionaries": copy.deepcopy(load_builtin_clinical_dictionaries()),
        }, {chunk_id: f"prefix {quote} suffix"}

    def test_valid_payload_accepted(self) -> None:
        from app.services.knowledge_asset_preflight import validate_asset_draft_payload

        payload, chunks = self._valid_payload()
        report = validate_asset_draft_payload(payload, chunk_lookup=chunks)

        self.assertEqual(report["status"], "accepted")
        self.assertEqual(report["errors"], [])

    def test_missing_required_schema_rejected(self) -> None:
        from app.services.knowledge_asset_preflight import validate_asset_draft_payload

        payload, chunks = self._valid_payload()
        payload["rules"][0].pop("evidence_grade")
        report = validate_asset_draft_payload(payload, chunk_lookup=chunks)

        self.assertEqual(report["status"], "rejected")
        self.assertIn("rule_schema_missing:evidence_grade", report["errors"][0])

    def test_unknown_operator_rejected(self) -> None:
        from app.services.knowledge_asset_preflight import validate_asset_draft_payload

        payload, chunks = self._valid_payload()
        payload["rules"][0]["evaluation"]["conditions"][0]["op"] = "invented_op"
        report = validate_asset_draft_payload(payload, chunk_lookup=chunks)

        self.assertEqual(report["status"], "rejected")
        self.assertIn("unsupported_rule_operator", " ".join(report["errors"]))

    def test_quote_hash_mismatch_rejected(self) -> None:
        from app.services.knowledge_asset_preflight import validate_asset_draft_payload

        payload, chunks = self._valid_payload()
        payload["rules"][0]["source_refs"][0]["quote_hash"] = "sha256:not-real"
        report = validate_asset_draft_payload(payload, chunk_lookup=chunks)

        self.assertEqual(report["status"], "rejected")
        self.assertIn("quote_hash_mismatch", " ".join(report["errors"]))

    def test_quote_not_in_chunk_rejected(self) -> None:
        from app.services.knowledge_asset_preflight import validate_asset_draft_payload

        payload, chunks = self._valid_payload()
        chunk_id = payload["rules"][0]["source_refs"][0]["source_chunk_id"]
        chunks[chunk_id] = "completely different source text"
        report = validate_asset_draft_payload(payload, chunk_lookup=chunks)

        self.assertEqual(report["status"], "rejected")
        self.assertIn("quote_not_found_in_chunk", " ".join(report["errors"]))

    def test_dictionary_missing_key_conflict(self) -> None:
        from app.services.knowledge_asset_preflight import validate_asset_draft_payload

        payload, chunks = self._valid_payload()
        payload["dictionaries"].pop("negative_boundaries")
        report = validate_asset_draft_payload(payload, chunk_lookup=chunks)

        self.assertEqual(report["status"], "conflict")
        self.assertIn("dictionary_missing_keys", " ".join(report["conflicts"]))

    def test_dictionary_cross_reference_rejected(self) -> None:
        from app.services.knowledge_asset_preflight import validate_asset_draft_payload

        payload, chunks = self._valid_payload()
        payload["rules"][0]["evaluation"]["conditions"][0]["args"]["drug_class"] = "NOT_A_CLASS"
        report = validate_asset_draft_payload(payload, chunk_lookup=chunks)

        self.assertEqual(report["status"], "rejected")
        self.assertIn("dictionary_ref_missing:drug_classes", " ".join(report["errors"]))

    def test_domain_conflict_detected(self) -> None:
        from app.services.knowledge_asset_preflight import validate_asset_draft_payload

        payload, chunks = self._valid_payload()
        second = copy.deepcopy(payload["rules"][0])
        second["rule_id"] = "preflight_rule_conflict_v1"
        second["severity"] = "low"
        second["alert_level"] = "block"
        payload["rules"].append(second)
        report = validate_asset_draft_payload(payload, chunk_lookup=chunks)

        self.assertEqual(report["status"], "conflict")
        self.assertIn("rule_conflict", " ".join(report["conflicts"]))

    def test_import_candidate_persists_draft_dicts_and_rows(self) -> None:
        from app.services.rule_asset_service import create_rule_collection, import_candidate

        payload, _chunks = self._valid_payload()
        user_id = f"preflight-user-{uuid.uuid4().hex}"
        collection_id = ""
        with get_conn() as conn:
            collection = create_rule_collection(
                conn,
                collection_name="preflight import",
                capability_type="medication_analysis",
                scope="case",
                description=None,
                user_id=user_id,
            )
            collection_id = collection["collection_id"]
            result = import_candidate(
                conn,
                collection_id,
                rules=payload["rules"],
                dictionaries=payload["dictionaries"],
                source_traces={payload["rules"][0]["rule_id"]: {"source": "unit-test"}},
            )
            conn.commit()
            rows = fetch_all(
                conn,
                "SELECT mapped_rule_json, review_status FROM rule_asset_candidate_rows WHERE collection_id = %s",
                (collection_id,),
            )
            stored = fetch_one(
                conn,
                "SELECT draft_dictionaries_json FROM rule_collections WHERE collection_id = %s",
                (collection_id,),
            )

        self.assertEqual(result["imported_count"], 1)
        self.assertEqual(rows[0]["review_status"], "pending")
        self.assertEqual(loads_json(stored["draft_dictionaries_json"], {}), payload["dictionaries"])
        mapped = loads_json(rows[0]["mapped_rule_json"], {})
        self.assertEqual(mapped["rule_card_json"]["rule_id"], payload["rules"][0]["rule_id"])

        with get_conn() as conn:
            execute(conn, "DELETE FROM rule_asset_candidate_rows WHERE collection_id = %s", (collection_id,))
            execute(conn, "DELETE FROM rule_collections WHERE collection_id = %s", (collection_id,))
            conn.commit()


if __name__ == "__main__":
    unittest.main()
