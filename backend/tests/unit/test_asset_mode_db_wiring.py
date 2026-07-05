from __future__ import annotations

import unittest

from app.core.database import close_pool, get_conn
from app.core.database_pg import init_pg_tables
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

    def tearDown(self) -> None:
        with get_conn() as conn:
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
