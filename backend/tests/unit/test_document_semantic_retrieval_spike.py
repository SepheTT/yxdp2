from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.document_semantic_retrieval_spike import (
    MODEL_DIMENSION,
    SemanticEntry,
    SemanticSpikeIndex,
    _approved_text,
    build_hybrid_spike_answer,
    hard_context_diagnostics,
)


class DocumentSemanticRetrievalSpikeTests(unittest.TestCase):
    def test_approved_representation_excludes_evidence_and_free_text_payload(self) -> None:
        item = {
            "item_type": "recommendation",
            "claim_text": "bounded claim",
            "subject": {"drug": "test drug"},
            "source_refs": [{"quote_text": "forbidden quote"}],
            "normalized_payload_json": '{"guidance_note":"forbidden guidance"}',
            "review_note": "forbidden review",
        }
        text = _approved_text(item)
        self.assertIn("bounded claim", text)
        self.assertNotIn("forbidden quote", text)
        self.assertNotIn("forbidden guidance", text)
        self.assertNotIn("forbidden review", text)

    def test_unrecognized_specific_disease_fails_closed_with_hash_only(self) -> None:
        diagnostics = hard_context_diagnostics("乳腺癌化疗期间监测心脏反应")
        self.assertTrue(diagnostics["unresolved_hard_entity_spans"])
        self.assertTrue(all(value.startswith("sha256:") for value in diagnostics["unresolved_hard_entity_spans"]))
        self.assertNotIn("乳腺癌", str(diagnostics["unresolved_hard_entity_spans"]))

    def test_semantic_raw_hit_remains_gap_without_formal_citation(self) -> None:
        vector = [0.0] * MODEL_DIMENSION
        vector[0] = 1.0
        index = SemanticSpikeIndex(
            approved=(),
            raw=(SemanticEntry("block-1:w0", "妊娠期监测", vector, {"block_id": "block-1", "source_role": "recommendation", "page_no": 1, "text": "source", "matched_excerpt": "妊娠期监测"}),),
            model_id="bge-m3", dimension=MODEL_DIMENSION, corpus_fingerprint="sha256:test",
        )
        with (
            patch("app.services.document_semantic_retrieval_spike.build_approved_source_grounding_candidates", return_value=[]),
            patch("app.services.document_semantic_retrieval_spike.search_run_structural_blocks", return_value=[]),
            patch("app.services.document_semantic_retrieval_spike._query_vector", return_value=vector),
            patch("app.services.document_semantic_retrieval_spike._context_allows", return_value=(True, {"unresolved_hard_entity_spans": []})),
        ):
            answer = build_hybrid_spike_answer(object(), {"collection_id": "c"}, "妊娠期监测", None, index)  # type: ignore[arg-type]
        self.assertEqual("possible_distillation_gap", answer["answer_status"])
        self.assertEqual([], answer["knowledge_citations"])
        self.assertFalse(answer["can_emit_hard_finding"])


if __name__ == "__main__":
    unittest.main()
