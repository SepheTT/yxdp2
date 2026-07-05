from __future__ import annotations

import unittest
import uuid
from unittest.mock import patch

from app.core.database import close_pool, execute, get_conn, utc_now_iso
from app.core.database_pg import init_pg_tables
from app.graph.nodes import load_skill_version as load_skill_version_module
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
from backend.tests.support.asset_v1a_utils import (
    PPI_REVIEW_TYPE,
    AssetV1aDbFixture,
    minimal_asset_rule,
    ppi_patient_state,
)


class AssetModeDbWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def setUp(self) -> None:
        self.fixture = AssetV1aDbFixture()
        self.extra_skill_ids: list[str] = []
        self.extra_doc_ids: list[str] = []

    def tearDown(self) -> None:
        with get_conn() as conn:
            if self.extra_skill_ids:
                execute(conn, "DELETE FROM skill_kb_bindings WHERE skill_id = ANY(%s)", (self.extra_skill_ids,))
                execute(conn, "DELETE FROM skill_versions WHERE skill_id = ANY(%s)", (self.extra_skill_ids,))
                execute(conn, "DELETE FROM skills WHERE skill_id = ANY(%s)", (self.extra_skill_ids,))
            if self.extra_doc_ids:
                execute(conn, "DELETE FROM kb_documents WHERE doc_id = ANY(%s)", (self.extra_doc_ids,))
            self.fixture.cleanup(conn)
            conn.commit()

    def _seed_asset_mode_skill(self) -> str:
        rule = minimal_asset_rule("db_wired_asset_rule_v1")
        with get_conn() as conn:
            self.fixture.seed_skill(conn, asset_source_mode="asset", compiled_dsl={"rules": []})
            self.fixture.seed_asset(conn, rules={"db_wired_asset_rule_v1": rule})
            conn.commit()
        return rule["rule_id"]

    def test_db_skill_version_asset_mode_propagates_to_engine(self) -> None:
        rule_id = self._seed_asset_mode_skill()
        state = ppi_patient_state()
        state["runtime_options"] = {"selected_skill_ids": [self.fixture.skill_id]}

        with get_conn() as conn:
            loaded = load_skill_version(state, conn)
            result = run_prescription_review_engine(loaded, conn=conn)

        self.assertFalse((loaded.get("flags") or {}).get("blocked"), loaded.get("errors"))
        self.assertEqual(loaded["skill_meta_bundle"][PPI_REVIEW_TYPE]["asset_source_mode"], "asset")
        self.assertEqual(result["asset_rule_source"]["rules"][rule_id]["rule_id"], rule_id)
        self.assertEqual([finding["rule_id"] for finding in result["findings"]], [rule_id])

    def _seed_reference_competitor(self, conn) -> str:
        now = utc_now_iso()
        skill_id = f"asset-reference-competitor-{uuid.uuid4().hex}"
        version_id = f"asset-reference-version-{uuid.uuid4().hex}"
        doc_id = f"asset-reference-doc-{uuid.uuid4().hex}"
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category,
              applicable_review_type, status, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                "Asset fallback competitor",
                f"asset_reference_competitor_{uuid.uuid4().hex[:8]}",
                "test",
                PPI_REVIEW_TYPE,
                "published",
                now,
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, compiled_dsl_json,
              validation_result, is_published, asset_source_mode, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "v1",
                '{"rules": []}',
                "ok",
                1,
                None,
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, version_label, source_file_id,
              upload_status, parse_status, index_status, created_at,
              visibility_scope, owner_user_id, source_channel, is_searchable, kb_tier
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                doc_id,
                "Reference competitor guideline",
                "guideline",
                "test",
                None,
                "success",
                "success",
                "success",
                now,
                "system",
                self.fixture.user_id,
                "unit-test",
                True,
                "system",
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_kb_bindings(
              binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                f"asset-reference-binding-{uuid.uuid4().hex}",
                skill_id,
                doc_id,
                "specific_skill",
                True,
                0,
                "reference",
                now,
            ),
        )
        self.extra_skill_ids.append(skill_id)
        self.extra_doc_ids.append(doc_id)
        return skill_id

    def test_auto_asset_skill_is_not_replaced_by_bound_doc_fallback(self) -> None:
        self._seed_asset_mode_skill()
        state = ppi_patient_state()
        with get_conn() as conn:
            competitor_skill_id = self._seed_reference_competitor(conn)
            asset_row = load_skill_version_module._find_explicit_version_for_run(conn, self.fixture.version_id)
            fallback_row = load_skill_version_module._find_bound_doc_fallback_skill(conn, PPI_REVIEW_TYPE)
            conn.commit()

        self.assertIsNotNone(asset_row)
        self.assertIsNotNone(fallback_row)
        self.assertNotEqual(asset_row["skill_id"], competitor_skill_id)
        self.assertGreaterEqual(int(fallback_row.get("bound_doc_count") or 0), 1)

        with get_conn() as conn, patch(
            "app.graph.nodes.load_skill_version._find_auto_published_skill",
            return_value=asset_row,
        ):
            loaded = load_skill_version(state, conn)

        meta = loaded["skill_meta_bundle"][PPI_REVIEW_TYPE]
        self.assertFalse((loaded.get("flags") or {}).get("blocked"), loaded.get("errors"))
        self.assertEqual(meta["skill_id"], self.fixture.skill_id)
        self.assertEqual(meta["asset_source_mode"], "asset")
        self.assertEqual(meta["row_source"], "auto")

    def test_audit_bundle_carries_asset_source(self) -> None:
        self._seed_asset_mode_skill()
        state = ppi_patient_state()
        state["runtime_options"] = {"selected_skill_ids": [self.fixture.skill_id]}

        with get_conn() as conn:
            loaded = load_skill_version(state, conn)
            result = run_prescription_review_engine(loaded, conn=conn)

        matching = [
            item for item in result["skill_version_bundle"]
            if item.get("review_type") == PPI_REVIEW_TYPE
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(
            set(matching[0]["asset_source"]),
            {"collection_id", "version", "content_hash"},
        )

    def test_v1a_single_review_type_constraint(self) -> None:
        state = ppi_patient_state()
        state["review_types"] = [PPI_REVIEW_TYPE, "other_review_type"]
        state["skill_meta_bundle"] = {
            PPI_REVIEW_TYPE: {"skill_id": self.fixture.skill_id, "asset_source_mode": "asset"},
            "other_review_type": {"skill_id": "other-skill", "asset_source_mode": "asset"},
        }

        result = run_prescription_review_engine(state, conn=object())

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][-1]["error_stage"], "asset_mode")
        self.assertIn("single_review_type", result["errors"][-1]["message"])

    def test_asset_mode_propagates_via_explicit_version_path(self) -> None:
        self._seed_asset_mode_skill()
        state = ppi_patient_state()
        state["runtime_options"] = {"version_id_for_run": self.fixture.version_id}

        with get_conn() as conn:
            loaded = load_skill_version(state, conn)

        self.assertFalse((loaded.get("flags") or {}).get("blocked"), loaded.get("errors"))
        self.assertEqual(loaded["skill_meta_bundle"][PPI_REVIEW_TYPE]["asset_source_mode"], "asset")


if __name__ == "__main__":
    unittest.main()
