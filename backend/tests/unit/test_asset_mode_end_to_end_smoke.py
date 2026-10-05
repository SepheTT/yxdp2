from __future__ import annotations

from tests.support.retrieval_gateway_fixture import GatewaySearchMock

import copy
import unittest
from unittest.mock import patch

from app.core.database import close_pool, get_conn
from app.core.database_pg import init_pg_tables
from app.graph.evidence_utils import is_valid_evidence_item
from app.graph.nodes.bind_evidence import bind_evidence_node
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.retrieve_evidence import retrieve_evidence
from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from backend.tests.support.asset_v1a_utils import (
    PPI_REVIEW_TYPE,
    AssetV1aDbFixture,
    minimal_asset_rule,
    ppi_patient_state,
)


class AssetModeEndToEndSmokeTests(unittest.TestCase):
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

    def test_db_backed_asset_mode_runs_engine_retrieve_and_bind(self) -> None:
        rule = minimal_asset_rule("asset_mode_e2e_ppi_source_ref_v1")
        rule["evidence_grade"] = "A"
        rule["alert_level"] = "warning"
        rule["source_refs"][0].update(
            {
                "doc_id": f"asset-source-doc-{self.fixture.suffix}",
                "source_chunk_id": f"asset-source-chunk-{self.fixture.suffix}",
                "doc_title": "PPI asset guideline",
                "quote_text": "PPI guideline recommends pharmacist review when proton pump inhibitor use lacks clear indication.",
            }
        )
        dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())

        with get_conn() as conn:
            self.fixture.seed_skill(conn, asset_source_mode="asset", compiled_dsl={"rules": []})
            collection_id = self.fixture.seed_asset(
                conn,
                rules={rule["rule_id"]: rule},
                dictionaries=dictionaries,
            )
            conn.commit()

        state = ppi_patient_state()
        state["user_id"] = "test-reviewer"
        state["run_id"] = "synthetic-review-run"
        state["runtime_options"] = {
            "selected_skill_ids": [self.fixture.skill_id],
            "strict_mode": True,
            "_accessible_kb_doc_ids": [rule["source_refs"][0]["doc_id"]],
        }

        with get_conn() as conn:
            loaded = load_skill_version(state, conn)
            engine_state = run_prescription_review_engine(loaded, conn=conn)
            with patch(
                "app.graph.nodes.retrieve_evidence.check_kb_readiness",
                return_value={"ready": True, "detail": "", "reason": ""},
            ), patch(
                "app.graph.nodes.retrieve_evidence.search_case_hybrid",
                return_value=[],
            ), patch(
                "app.graph.nodes.retrieve_evidence.search_documents", new_callable=GatewaySearchMock,
                return_value=[],
            ):
                retrieved = retrieve_evidence(engine_state, conn=conn)
            bound = bind_evidence_node(retrieved)

        self.assertFalse((bound.get("flags") or {}).get("blocked"), bound.get("errors"))
        trace = bound["retrieval_trace"][0]
        self.assertEqual(trace["evidence_source"], "asset_source_refs")
        self.assertTrue(trace["asset_source_refs_injected"])
        self.assertEqual(trace["asset_source_ref_candidate_count"], 1)
        self.assertEqual(trace["kb_candidate_count"], 1)
        self.assertEqual(bound["skill_meta_bundle"][PPI_REVIEW_TYPE]["asset_source_mode"], "asset")
        audit_items = [
            item for item in bound["skill_version_bundle"]
            if item.get("review_type") == PPI_REVIEW_TYPE
        ]
        self.assertEqual(audit_items[0]["asset_source"]["collection_id"], collection_id)

        finding = bound["findings"][0]
        kb_evidence = [
            item for item in finding.get("evidence") or []
            if is_valid_evidence_item(item) and str(item.get("source_scope") or "").lower() == "kb"
        ]
        self.assertTrue(kb_evidence, finding)
        self.assertEqual(kb_evidence[0]["source_id"], rule["source_refs"][0]["doc_id"])
        self.assertEqual(kb_evidence[0]["source_chunk_id"], rule["source_refs"][0]["source_chunk_id"])
        self.assertEqual(kb_evidence[0]["provenance"]["evidence_grade"], "A")
        self.assertEqual(kb_evidence[0]["structured_asset_ref"]["asset_id"], collection_id)
        self.assertTrue(any(item.get("asset_source") for item in bound["skill_version_bundle"]))


if __name__ == "__main__":
    unittest.main()
