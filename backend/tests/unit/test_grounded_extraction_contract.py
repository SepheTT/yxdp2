from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from langextract.core import base_model, types

from app.parsing.native_document_packet import sha256_uri
from app.services.grounded_extraction.engine import (
    GroundedExtractionError,
    _PROMPT_DESCRIPTION,
    _langextract_candidates,
    _normalize_extraction_attributes,
    extract_grounded_fact_set,
)
from app.services.grounded_extraction.langextract_adapter import PlatformLangExtractModel
from app.services.grounded_extraction.schemas import ExtractionCandidate, SourceLocator, SourceUnit
from app.services.grounded_extraction.verifier import verify_candidate


def _unit(text: str, *, source_version: str = "v1") -> SourceUnit:
    return SourceUnit(
        unit_id="unit-1",
        text=text,
        text_hash=sha256_uri(text),
        locator=SourceLocator(
            locator_space="case_page",
            source_id="case-1",
            source_version=source_version,
            unit_id="unit-1",
            source_text_hash=sha256_uri(text),
            page_no=1,
            page_semantics="physical_page",
            run_id="run-1",
            case_id="case-1",
        ),
    )


class _StaticLangExtractModel(base_model.BaseLanguageModel):
    def __init__(self, extraction_text: str) -> None:
        super().__init__()
        self.extraction_text = extraction_text

    def infer(self, batch_prompts, **kwargs):
        del kwargs
        payload = {
            "extractions": [
                {
                    "medication": self.extraction_text,
                    "medication_attributes": {"name": "阿司匹林", "dose": "100 mg"},
                }
            ]
        }
        for _prompt in batch_prompts:
            yield [types.ScoredOutput(score=1.0, output=json.dumps(payload, ensure_ascii=False))]


class GroundedExtractionContractTests(unittest.TestCase):
    def test_provider_scalar_attributes_are_normalized_without_losing_values(self):
        self.assertEqual(
            {
                "count": "42",
                "required": "true",
                "steps": ["human review", "2"],
            },
            _normalize_extraction_attributes(
                {
                    "count": 42,
                    "required": True,
                    "steps": ["human review", 2],
                    "missing": None,
                }
            ),
        )

    def test_langextract_prompt_explicitly_allows_json_object_response_format(self):
        self.assertIn("JSON", _PROMPT_DESCRIPTION)
        self.assertIn('"extractions" array', _PROMPT_DESCRIPTION)
        self.assertIn("do not return prose", _PROMPT_DESCRIPTION)

    def test_registry_adapter_requests_json_object_response_format(self):
        receipt = SimpleNamespace(
            logical_call_id="logical-1",
            audit_call_id="audit-1",
            provider_id="provider-1",
            model_id="model-1",
            model_name="model-1",
            config_version=1,
            request_hash="sha256:request",
        )
        with patch(
            "app.services.grounded_extraction.langextract_adapter.post_chat_completion_with_receipt",
            return_value=(
                {"choices": [{"message": {"content": '{"extractions": []}'}}]},
                receipt,
            ),
        ) as post:
            model = PlatformLangExtractModel.create(
                task_name="document_distillation_extract",
                source_context={"source_kind": "test", "config_version": 1},
                max_model_calls=1,
                timeout_seconds=10,
            )
            model.set_source_unit("unit-1")
            list(model.infer(["test prompt"]))

        self.assertEqual(post.call_args.kwargs["response_format"], {"type": "json_object"})
        self.assertEqual(post.call_args.kwargs["source_context"]["unit_id"], "unit-1")
        self.assertEqual(model.receipts[0]["unit_id"], "unit-1")

    def test_registry_adapter_rejects_a_non_object_or_missing_extractions_envelope(self):
        receipt = SimpleNamespace(
            logical_call_id="logical-1",
            audit_call_id="audit-1",
            provider_id="provider-1",
            model_id="model-1",
            model_name="model-1",
            config_version=1,
            request_hash="sha256:request",
        )
        with patch(
            "app.services.grounded_extraction.langextract_adapter.post_chat_completion_with_receipt",
            return_value=(
                {"choices": [{"message": {"content": '{"facts": []}'}}]},
                receipt,
            ),
        ):
            model = PlatformLangExtractModel.create(
                task_name="document_distillation_extract",
                source_context={"source_kind": "test", "config_version": 1},
                max_model_calls=1,
                timeout_seconds=10,
            )
            with self.assertRaisesRegex(RuntimeError, "grounded_extraction_response_schema_invalid"):
                list(model.infer(["test prompt"]))

    def test_registry_adapter_rejects_malformed_json_envelope(self):
        receipt = SimpleNamespace(
            logical_call_id="logical-1",
            audit_call_id="audit-1",
            provider_id="provider-1",
            model_id="model-1",
            model_name="model-1",
            config_version=1,
            request_hash="sha256:request",
        )
        with patch(
            "app.services.grounded_extraction.langextract_adapter.post_chat_completion_with_receipt",
            return_value=(
                {"choices": [{"message": {"content": "{not-json"}}]},
                receipt,
            ),
        ):
            model = PlatformLangExtractModel.create(
                task_name="document_distillation_extract",
                source_context={"source_kind": "test", "config_version": 1},
                max_model_calls=1,
                timeout_seconds=10,
            )
            with self.assertRaisesRegex(RuntimeError, "grounded_extraction_response_json_invalid"):
                list(model.infer(["test prompt"]))

    def test_exact_unique_hash_and_interval_produce_verified_fact(self):
        text = "患者口服阿司匹林 100 mg，每日一次。"
        candidates = _langextract_candidates(
            _unit(text),
            model=_StaticLangExtractModel(text),
            max_char_buffer=4000,
        )
        self.assertEqual(len(candidates), 1)
        fact = verify_candidate(candidates[0], source_unit=_unit(text))
        self.assertEqual(fact.status, "verified")
        self.assertEqual(fact.alignment_status, "exact")
        self.assertEqual(fact.source_refs[0].quote_text, text)

    def test_duplicate_quote_is_not_verified(self):
        source = _unit("高血压。高血压。")
        fact = verify_candidate(
            ExtractionCandidate(
                fact_type="diagnosis",
                extraction_text="高血压",
                alignment_status="match_exact",
            ),
            source_unit=source,
        )
        self.assertEqual(fact.status, "review_required")
        self.assertEqual(fact.alignment_status, "ambiguous")
        self.assertIn("evidence_span_ambiguous", fact.reason_codes)

    def test_source_version_drift_is_not_verified(self):
        source = _unit("诊断为高血压。", source_version="v2")
        fact = verify_candidate(
            ExtractionCandidate(
                fact_type="diagnosis",
                extraction_text="诊断为高血压。",
                alignment_status="match_exact",
            ),
            source_unit=source,
            expected_source_version="v1",
        )
        self.assertEqual(fact.status, "review_required")
        self.assertEqual(fact.alignment_status, "source_drift")
        self.assertIn("source_version_drift", fact.reason_codes)

    def test_interval_mismatch_is_not_verified(self):
        source = _unit("诊断为高血压。")
        fact = verify_candidate(
            ExtractionCandidate(
                fact_type="diagnosis",
                extraction_text="诊断为高血压。",
                alignment_status="match_exact",
                char_start=0,
                char_end=2,
            ),
            source_unit=source,
        )
        self.assertEqual(fact.status, "review_required")
        self.assertEqual(fact.alignment_status, "unaligned")
        self.assertIn("interval_mismatch", fact.reason_codes)
        self.assertEqual(fact.source_refs, [])

    def test_source_hash_mismatch_is_not_verified(self):
        source = _unit("诊断为高血压。")
        drifted_locator = source.locator.model_copy(
            update={"source_text_hash": sha256_uri("different source")}
        )
        drifted_source = source.model_copy(update={"locator": drifted_locator})
        fact = verify_candidate(
            ExtractionCandidate(
                fact_type="diagnosis",
                extraction_text="诊断为高血压。",
                alignment_status="match_exact",
            ),
            source_unit=drifted_source,
        )
        self.assertEqual(fact.status, "review_required")
        self.assertEqual(fact.alignment_status, "source_drift")
        self.assertIn("source_hash_mismatch", fact.reason_codes)
        self.assertEqual(fact.source_refs, [])

    def test_fuzzy_alignment_cannot_self_promote(self):
        source = _unit("患者口服阿司匹林 100 mg，每日一次。")
        fact = verify_candidate(
            ExtractionCandidate(
                fact_type="medication",
                extraction_text="阿司匹林 100 mg",
                alignment_status="match_fuzzy",
            ),
            source_unit=source,
        )
        self.assertEqual(fact.status, "review_required")
        self.assertEqual(fact.alignment_status, "fuzzy")

    def test_unaligned_unique_verbatim_span_is_promoted_by_platform_verifier(self):
        source = _unit("给予拜阿司匹林抗血小板聚集。")
        fact = verify_candidate(
            ExtractionCandidate(
                fact_type="medication",
                extraction_text="拜阿司匹林",
                alignment_status="unaligned",
            ),
            source_unit=source,
        )
        self.assertEqual(fact.status, "verified")
        self.assertEqual(fact.alignment_status, "exact")
        self.assertEqual(fact.source_refs[0].quote_text, "拜阿司匹林")

    def test_current_engine_rejects_an_unsupported_scope_instead_of_claiming_empty_complete(self):
        with self.assertRaisesRegex(
            GroundedExtractionError,
            "grounded_extraction_engine_scope_unsupported",
        ):
            extract_grounded_fact_set(
                source_units=[_unit("本指南建议监测血药浓度。")],
                source_scope={"scope": "guideline"},
                task_name="grounded_structure_extract",
                source_context={"source_kind": "test", "source_id": "scope-1"},
                engine="current",
                mode="interactive",
            )


if __name__ == "__main__":
    unittest.main()
