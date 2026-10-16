from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from app.tools.bind_evidence import bind_evidence
from backend.tests.support.asset_v1a_utils import (
    PPI_REVIEW_TYPE,
    canonical_asset_content_hash,
    minimal_asset_rule,
    ppi_patient_state,
)


class AssetEvidenceChainTests(unittest.TestCase):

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



if __name__ == "__main__":
    unittest.main()
