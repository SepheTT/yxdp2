from __future__ import annotations

import copy
import unittest
from pathlib import Path

from app.services.knowledge_asset_v3a0 import build_source_rag_candidates, load_json
from app.skills_runtime.structured_asset_provenance import quote_hash


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"


class KnowledgeAssetV3a0SourceRagTests(unittest.TestCase):
    def test_source_rag_candidates_keep_source_refs(self) -> None:
        items = load_json(FIXTURE_DIR / "knowledge_items.json")

        candidates = build_source_rag_candidates(items)

        self.assertGreaterEqual(len(candidates), 3)
        for candidate in candidates:
            self.assertTrue(candidate["item_id"])
            self.assertTrue(candidate["doc_id"])
            self.assertTrue(candidate["source_chunk_id"])
            self.assertTrue(candidate["quote_text"])
            self.assertEqual(candidate["quote_hash"], quote_hash(candidate["quote_text"]))

    def test_source_rag_candidates_drop_bad_quote_hash(self) -> None:
        items = load_json(FIXTURE_DIR / "knowledge_items.json")
        bad_items = copy.deepcopy(items)
        bad_items[2]["source_refs"][0]["quote_hash"] = "sha256:not-the-real-quote"

        candidates = build_source_rag_candidates(bad_items)

        self.assertNotIn(
            "ppi_long_term_reassessment_v3a0",
            {candidate["item_id"] for candidate in candidates},
        )

    def test_ddi_validator_only_item_is_not_source_rag_candidate(self) -> None:
        items = load_json(FIXTURE_DIR / "knowledge_items.json")
        candidates = build_source_rag_candidates(items)

        self.assertNotIn(
            "ppi_ddi_clopidogrel_omeprazole_v3a0",
            {candidate["item_id"] for candidate in candidates},
        )


if __name__ == "__main__":
    unittest.main()
