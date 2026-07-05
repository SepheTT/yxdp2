from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from app.graph.nodes.bind_evidence import bind_evidence_node
from app.graph.nodes.retrieve_evidence import retrieve_evidence
from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from app.tools.bind_evidence import bind_evidence
from backend.tests.support.asset_v1a_utils import (
    PPI_REVIEW_TYPE,
    canonical_asset_content_hash,
    minimal_asset_rule,
    ppi_patient_state,
)


class AssetEvidenceChainTests(unittest.TestCase):
    def test_citation_hit_carries_kb_scope_passes_gate(self) -> None:
        finding = {
            "finding_id": "finding-citation-1",
            "finding_type": "issue",
            "review_type": PPI_REVIEW_TYPE,
            "rule_id": "asset_rule_citation_v1",
            "rule_ref": "asset_rule_citation_v1",
            "_rule_refs": ["asset_rule_citation_v1"],
            "risk_level": "medium",
            "reasoning_path": "deterministic",
            "trigger_conditions": [],
        }
        state = {
            "flags": {},
            "findings": [finding],
            "skill_ids_used": ["skill-with-citation"],
            "runtime_options": {
                "strict_mode": True,
                "_accessible_kb_doc_ids": ["asset-doc-1"],
            },
            "rule_citation_registry_bundle": {
                PPI_REVIEW_TYPE: {
                    "asset_rule_citation_v1": [
                        {
                            "doc_id": "asset-doc-1",
                            "source_chunk_id": "asset-chunk-1",
                            "doc_title": "PPI 指南",
                            "quote_text": "PPI 适应证需结合诊断判断。",
                            "source_type": "rule_asset",
                        }
                    ]
                }
            },
        }

        with patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path", return_value="mock"), patch(
            "app.graph.nodes.retrieve_evidence.check_kb_readiness",
            return_value={"ready": True, "detail": "", "reason": ""},
        ), patch(
            "app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills",
            return_value=[],
        ), patch(
            "app.graph.nodes.retrieve_evidence._fetch_rule_ref_doc_ids_by_ref",
            return_value={},
        ):
            retrieved = retrieve_evidence(state, conn=object())
        bound = bind_evidence_node(retrieved)

        self.assertFalse((bound.get("flags") or {}).get("blocked"), bound.get("errors"))
        evidence = bound["findings"][0]["evidence"]
        self.assertEqual(evidence[0]["source_scope"], "kb")
        self.assertEqual(evidence[0]["source_kind"], "kb")
        self.assertEqual(evidence[0]["source_id"], "asset-doc-1")
        self.assertEqual(evidence[0]["source_chunk_id"], "asset-chunk-1")

    def test_bind_evidence_passes_provenance_through(self) -> None:
        finding = {"finding_id": "finding-provenance-1", "target_medication": "奥美拉唑"}
        evidence = bind_evidence(
            finding=finding,
            evidence_chunks=[
                {
                    "_evidence_source": "kb",
                    "source_scope": "kb",
                    "source_kind": "kb",
                    "source_id": "asset-doc-1",
                    "source_chunk_id": "asset-chunk-1",
                    "doc_title": "PPI 指南",
                    "text": "PPI 适应证需结合诊断判断。",
                    "provenance": {
                        "evidence_grade": "A",
                        "alert_level": "warning",
                        "asset_id": "collection-1",
                    },
                }
            ],
        )

        self.assertEqual(evidence[0]["provenance"]["evidence_grade"], "A")
        self.assertEqual(evidence[0]["provenance"]["asset_id"], "collection-1")

    def test_source_refs_synthesize_a12_shape(self) -> None:
        from app.skills_runtime.prescription_review_engine.asset_loader import (
            AssetRuleSource,
            evidence_candidates_from_rule_source_refs,
        )

        rule = minimal_asset_rule("asset_source_ref_rule_v1")
        rule["evidence_grade"] = "A"
        rule["alert_level"] = "high"
        dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
        asset = AssetRuleSource(
            collection_id="collection-1",
            version="3",
            content_hash=canonical_asset_content_hash(rules={rule["rule_id"]: rule}, dictionaries=dictionaries),
            rules={rule["rule_id"]: rule},
            dictionaries=dictionaries,
        )

        candidates = evidence_candidates_from_rule_source_refs(rule, asset)

        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["source_scope"], "kb")
        self.assertEqual(candidate["source_kind"], "kb")
        self.assertEqual(candidate["source_id"], "asset-source-doc")
        self.assertEqual(candidate["source_chunk_id"], "asset-source-chunk")
        self.assertEqual(candidate["structured_asset_ref"]["asset_id"], "collection-1")
        self.assertEqual(candidate["provenance"]["evidence_grade"], "A")
        self.assertEqual(candidate["provenance"]["asset_version"], "3")

    def test_asset_finding_e2e_not_blocked(self) -> None:
        rule = minimal_asset_rule("asset_evidence_e2e_v1")
        rule["evidence_grade"] = "B"
        rule["alert_level"] = "warning"
        dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
        state = ppi_patient_state()
        state["runtime_options"] = {"strict_mode": True}
        state["asset_rule_source"] = {
            "collection_id": "collection-e2e",
            "version": "1",
            "content_hash": canonical_asset_content_hash(rules={rule["rule_id"]: rule}, dictionaries=dictionaries),
            "rules": {rule["rule_id"]: rule},
            "dictionaries": dictionaries,
            "warnings": [],
        }

        findings, _summary = run_ppi_rule_engine(state)
        state["findings"] = findings
        bound = bind_evidence_node(state)

        self.assertFalse((bound.get("flags") or {}).get("blocked"), bound.get("errors"))
        evidence = bound["findings"][0]["evidence"]
        kb_evidence = [item for item in evidence if item.get("source_scope") == "kb"]
        self.assertTrue(kb_evidence)
        self.assertEqual(kb_evidence[0]["provenance"]["evidence_grade"], "B")
        self.assertEqual(kb_evidence[0]["structured_asset_ref"]["asset_id"], "collection-e2e")


if __name__ == "__main__":
    unittest.main()
