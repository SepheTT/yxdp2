"""Fixed-evidence tests for limited explanation publication.

These tests use constructed complete units and review decisions.  They prove
schema, binding, hash, fail-closed, and public-object invariants only; they do
not prove real retrieval or medical semantic correctness.
"""

from __future__ import annotations

import copy
from contextlib import nullcontext
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

# scripts/evidence_qa_rc1_e_real_reviewer pulls in sibling scripts by bare name
# (they are run as `python scripts/...`); make that importable when this module
# runs alone instead of relying on another test having extended sys.path.
SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from app.services import document_source_limited_explanation_service as service
from app.services.document_source_quote_publication_service import (
    validate_controlled_excerpt_result_for_commit,
)
from backend.tests.unit.test_document_source_quote_publication_service import (
    _base_context,
    _bound_context,
    _candidate,
    _second_context_and_candidate,
)


class LimitedExplanationFixedEvidenceTests(unittest.TestCase):
    def test_formatting_is_frozen_reviewed_and_published_without_rewriting(self):
        _, units = self._candidate()
        text = "## 登记地点\n\n- **八时至二十时**：东门内侧。\n- 二十时后：北门值班室。"
        candidate = service.build_explanation_candidate(question="在哪里登记？", segments=[{
            "text": text, "evidence_refs": ["unit-1", "unit-2"]}], read_units=units)
        issued, review = self._review_v3(candidate, units)
        self.assertEqual(text, issued["candidate"]["segments"][0]["text"])
        result = service.build_limited_explanation_result(context=_bound_context(), candidate=candidate,
            review=review, selected_candidates=units, candidate_count=2, reading_trace={}, review_context=issued)
        publication = result["publication"]
        service.validate_limited_explanation_publication(publication, context=_bound_context())
        self.assertEqual(text, publication["segments"][0]["text"])
        self.assertIn(text, publication["body_markdown"])
        altered = copy.deepcopy(publication)
        altered["segments"][0]["text"] = text.replace("## ", "### ", 1)
        with self.assertRaises(ValueError):
            service.validate_limited_explanation_publication(altered, context=_bound_context())

    def test_supported_reference_permutations_publish_identically(self):
        candidate, units = self._candidate()
        results = []
        for refs in (["unit-1", "unit-2"], ["unit-2", "unit-1"]):
            issued, review = self._review_v3(candidate, units, evidence_refs=refs)
            original = copy.deepcopy(review)
            result = service.build_limited_explanation_result(
                context=_bound_context(), candidate=candidate, review=review,
                selected_candidates=units, candidate_count=2, reading_trace={},
                review_context=issued,
            )
            service.validate_limited_explanation_publication(result["publication"], context=_bound_context())
            self.assertEqual(original, review)
            results.append(result)
        self.assertEqual(results[0], results[1])
        historical = copy.deepcopy(results[0]["publication"])
        historical["review"]["segment_reviews"][0]["evidence_unit_refs"].reverse()
        # Even with new hashes, replay keeps the strict original publication
        # order contract; the repair is at creation, not a validator bypass.
        historical["review"]["review_hash"] = service._object_hash({
            k: v for k, v in historical["review"].items() if k != "review_hash"})
        historical["publication_hash"] = service._object_hash({
            k: v for k, v in historical.items() if k != "publication_hash"})
        with self.assertRaises(ValueError):
            service.validate_limited_explanation_publication(historical, context=_bound_context())

    def test_reference_order_fix_does_not_add_or_duplicate_support(self):
        candidate, units = self._candidate()
        for refs in (["unit-1", "unit-1"], ["unit-1", "unread"]):
            issued, review = self._review_v3(candidate, units, evidence_refs=refs)
            with self.assertRaises(ValueError):
                service.validate_isolated_review_response(issued, review)
        issued, review = self._review_v3(candidate, units, evidence_refs=["unit-2"])
        checked = service.validate_isolated_review_response(issued, review)
        self.assertEqual(["unit-2"], checked["segment_reviews"][0]["evidence_unit_refs"])

    def test_supported_subset_publishes_without_changing_frozen_inputs(self):
        candidate, units = self._candidate()
        for version in (1, 2, 3):
            with self.subTest(review_version=version):
                issued = None
                if version == 1:
                    review = self._review(candidate)
                elif version == 2:
                    review = self._review_v2(candidate, units)
                else:
                    issued, review = self._review_v3(candidate, units)
                review["segment_reviews"][0]["evidence_refs"] = ["unit-2"]
                frozen = copy.deepcopy((candidate, units, review, issued))
                result = service.build_limited_explanation_result(
                    context=_bound_context(), candidate=candidate, review=review,
                    selected_candidates=units, candidate_count=2, reading_trace={}, review_context=issued)
                self.assertEqual(frozen, (candidate, units, review, issued))
                publication = result["publication"]
                self.assertEqual("published", validate_controlled_excerpt_result_for_commit(
                    result, context=_bound_context())["publication"]["status"])
                self.assertEqual(["unit-2"], [item["unit_ref"] for item in publication["excerpts"]])
                self.assertEqual(1, len(publication["sources"]))
                self.assertEqual(1, result["retrieval_meta"]["selected_count"])
                self.assertEqual(2, result["retrieval_meta"]["candidate_count"])
                self.assertEqual(candidate["candidate_hash"], publication["review"]["candidate_hash"])
                self.assertEqual(candidate["segments"][0]["text"], publication["segments"][0]["text"])
                if version != 1:
                    self.assertEqual(review["evidence_hash"], publication["review"]["evidence_hash"])

    def test_subset_is_per_segment_even_when_another_segment_uses_the_ref(self):
        units = [_candidate("unit-1", text="甲。"), _candidate("unit-2", text="乙。", page_no=3),
                 _candidate("unit-3", text="补充。", page_no=4)]
        candidate = service.build_explanation_candidate(question="甲乙", segments=[
            {"text": "甲。", "evidence_refs": ["unit-1", "unit-2", "unit-3"]},
            {"text": "乙。", "evidence_refs": ["unit-1", "unit-2", "unit-3"]}], read_units=units)
        issued, review = self._review_v3(candidate, units)
        review["segment_reviews"] = [
            {"segment_id": "segment-1", "verdict": "supported", "evidence_refs": ["unit-1", "unit-2", "unit-3"]},
            {"segment_id": "segment-2", "verdict": "supported", "evidence_refs": ["unit-2", "unit-1"]}]
        result = service.build_limited_explanation_result(context=_bound_context(), candidate=candidate,
            review=review, selected_candidates=units, candidate_count=3, reading_trace={}, review_context=issued)
        publication = result["publication"]
        service.validate_limited_explanation_publication(publication, context=_bound_context())
        refs = {item["unit_ref"]: item["source_ref"] for item in publication["excerpts"]}
        self.assertEqual([refs["unit-1"], refs["unit-2"]], publication["segments"][1]["evidence_source_refs"])
        self.assertEqual(3, len(publication["excerpts"]))
        # Reattaching an unconfirmed ref must still fail, even with a new hash.
        altered = copy.deepcopy(publication)
        altered["segments"][1]["evidence_source_refs"].append(refs["unit-3"])
        altered["publication_hash"] = service._object_hash({
            k: v for k, v in altered.items() if k != "publication_hash"})
        with self.assertRaises(ValueError):
            service.validate_limited_explanation_publication(altered, context=_bound_context())

    def test_v16_tool_schema_matches_host_per_segment_support_and_diagnostic_refs(self):
        from jsonschema import Draft202012Validator
        units = [_candidate("unit-1", text="条目甲。"), _candidate("unit-2", text="条目乙。", page_no=3),
                 _candidate("unit-3", text="必要限定。", page_no=4)]
        candidate = service.build_explanation_candidate(question="核对甲乙", segments=[
            {"text": "甲。", "evidence_refs": ["unit-1"]}, {"text": "乙。", "evidence_refs": ["unit-2"]},
        ], read_units=units)
        def issue(version):
            return service.build_isolated_review_context(context=_bound_context(), question="核对甲乙", candidate=candidate,
                read_units=units, revision_index=0, include_read_workset=True,
                tool_contract_version="default-agent-controlled-excerpt-tool/" + version)
        old, current = issue("v15"), issue("v16")
        legacy_v16 = service.build_isolated_review_context(context=_bound_context(), question="核对甲乙", candidate=candidate,
            read_units=units, revision_index=0, include_read_workset=True,
            tool_contract_version="default-agent-controlled-excerpt-tool/v16", segment_bound_refs=False)
        self.assertEqual(old["review_tool"], legacy_v16["review_tool"])
        self.assertNotIn("tool_shape_version", legacy_v16["review_contract"])
        self.assertNotIn("tool_shape_version", old["review_contract"])
        self.assertEqual("segment-bound-review-tool/v1", current["review_contract"]["tool_shape_version"])
        schema = current["review_tool"]["parameters"]
        Draft202012Validator.check_schema(schema)
        validate = Draft202012Validator(schema).is_valid
        action = {"action": "review", "candidate_hash": current["candidate_hash"], "evidence_hash": current["evidence_hash"],
            "support_assessment": "complete", "task_completeness": "complete", "applicability_boundary": "within_source_scope",
            "segment_reviews": [
                {"segment_id": "segment-1", "verdict": "supported", "evidence_refs": ["unit-1"]},
                {"segment_id": "segment-2", "verdict": "supported", "evidence_refs": ["unit-2"]},
            ]}
        self.assertTrue(validate(action))
        self.assertTrue(validate({"action": "stop"}))
        service.validate_isolated_review_response(current, {k:v for k,v in action.items() if k != "action"})
        for ref in ("unit-1", "unit-3", "unit:unread"):
            changed = copy.deepcopy(action)
            changed["segment_reviews"][1]["evidence_refs"].append(ref)
            self.assertTrue(Draft202012Validator(old["review_tool"]["parameters"]).is_valid(changed))
            self.assertFalse(validate(changed))
            with self.assertRaisesRegex(ValueError, "limited_explanation_review_invalid"):
                service.validate_isolated_review_response(current, {k:v for k,v in changed.items() if k != "action"})
        diagnostic = copy.deepcopy(action)
        diagnostic["segment_reviews"][1].update(verdict="unknown", evidence_refs=["unit-3"])
        diagnostic["support_assessment"] = diagnostic["task_completeness"] = "unknown"
        self.assertTrue(validate(diagnostic))
        self.assertFalse(service.review_allows_publication(service.validate_isolated_review_response(
            current, {k:v for k,v in diagnostic.items() if k != "action"})))
        # oneOf does not certify order/coverage: Host continues to reject both.
        for rows in (list(reversed(action["segment_reviews"])), [action["segment_reviews"][0]]*2):
            changed = {**action, "segment_reviews": rows}
            self.assertTrue(validate(changed))
            with self.assertRaisesRegex(ValueError, "limited_explanation_review_invalid"):
                service.validate_isolated_review_response(current, {k:v for k,v in changed.items() if k != "action"})

    def test_review_retry_contract_is_versioned_without_reducing_evidence_or_raising_cap(self) -> None:
        candidate, units = self._candidate()
        for version, attempts in [("v9", 1), ("v14", 2)]:
            issued = service.build_isolated_review_context(
                context=_bound_context(), question="请逐项核对", candidate=candidate,
                read_units=units, revision_index=0, include_read_workset=True,
                tool_contract_version="default-agent-controlled-excerpt-tool/" + version,
            )
            request = service.project_isolated_review_model_request(issued)
            self.assertEqual(16_384, request["max_tokens"])
            self.assertEqual(attempts, issued["review_execution"]["max_attempts"])
            self.assertEqual([u["text"] for u in units], [u["text"] for u in issued["evidence"]["units"]])

    def test_partial_list_cannot_be_promoted_by_a_blanket_opening(self) -> None:
        # Supplied verdict exercises Host enforcement, not automatic semantics.
        context = _bound_context()
        context["medical_evidence_contract"] = {"schema_version": "medical-document-evidence-contract/v1"}
        units = [_candidate("unit-1", text="目录列有甲。")]
        candidate = service.build_explanation_candidate(question="甲乙是否均在目录？", segments=[
            {"text": "甲乙均在目录。", "evidence_refs": ["unit-1"]},
            {"text": "本轮只核对甲，乙尚未核实。", "evidence_refs": ["unit-1"]},
        ], read_units=units)
        issued = service.build_isolated_review_context(context=context, question="甲乙是否均在目录？",
            candidate=candidate, read_units=units, revision_index=0, include_read_workset=True)
        self.assertIn("later admission of unverified items does not cure", issued["system_prompt"])
        review = service.validate_isolated_review_response(issued, {
            "candidate_hash": issued["candidate_hash"], "evidence_hash": issued["evidence_hash"],
            "support_assessment": "partial", "task_completeness": "partial",
            "applicability_boundary": "within_source_scope", "segment_reviews": [
                {"segment_id": "segment-1", "verdict": "unsupported", "evidence_refs": ["unit-1"]},
                {"segment_id": "segment-2", "verdict": "supported", "evidence_refs": ["unit-1"]},
            ],
        })
        self.assertFalse(service.review_allows_publication(review))

    def test_recovery_execution_requires_v14_in_both_request_projections(self) -> None:
        candidate, units = self._candidate()
        issued = service.build_isolated_review_context(
            context=_bound_context(), question="核对资料", candidate=candidate,
            read_units=units, revision_index=0, include_read_workset=True,
            tool_contract_version="default-agent-controlled-excerpt-tool/v14",
        )
        for execution, version in [
            (issued["review_execution"], "default-agent-controlled-excerpt-tool/v9"),
            ("invalid", "default-agent-controlled-excerpt-tool/v14"),
        ]:
            changed = copy.deepcopy(issued)
            changed["review_execution"] = execution
            changed["tool_contract_version"] = version
            changed["review_context_hash"] = service._object_hash({
                k: v for k, v in changed.items() if k != "review_context_hash"
            })
            with self.assertRaisesRegex(ValueError, "limited_explanation_review_execution_invalid"):
                service.project_isolated_review_model_request(changed)

    def test_disclaimed_external_rationale_still_requires_full_segment_support(self) -> None:
        # Fixed evidence + supplied reviewer verdict, not proof that a real
        # reviewer detects this error. The real captured counterexample is
        # evaluated separately through the approved Registry route.
        context = _bound_context()
        context["medical_evidence_contract"] = {"schema_version": "medical-document-evidence-contract/v1"}
        units = [_candidate("unit-1", text="资料规定条件A成立时采用措施B，未说明其机制。")]
        text = "条件A成立时采用措施B。从一般认识推测这是因为机制C，但此解释不来自资料。"
        candidate = service.build_explanation_candidate(
            question="资料规定什么措施及其原因？", segments=[{"text": text, "evidence_refs": ["unit-1"]}], read_units=units,
        )
        issued = service.build_isolated_review_context(
            context=context, question="资料规定什么措施及其原因？", candidate=candidate,
            read_units=units, revision_index=0, include_read_workset=True,
        )
        self.assertEqual(text, issued["candidate"]["segments"][0]["text"])
        self.assertIn("A partly supported segment is not supported", issued["system_prompt"])
        self.assertIn("does not authorize publishing", issued["system_prompt"])
        reviewed = service.validate_isolated_review_response(issued, {
            "candidate_hash": issued["candidate_hash"], "evidence_hash": issued["evidence_hash"],
            "support_assessment": "partial", "task_completeness": "partial",
            "applicability_boundary": "overreaches_source_scope",
            "segment_reviews": [{"segment_id": "segment-1", "verdict": "unsupported", "evidence_refs": ["unit-1"]}],
        })
        self.assertFalse(service.review_allows_publication(reviewed))

    def _candidate(self) -> tuple[dict, list[dict]]:
        units = [
            _candidate("unit-1", text="候车区在东门内侧，开放时间为每日八时至二十时。"),
            _candidate("unit-2", text="超过二十时到达的访客应前往北门值班室登记。", page_no=3),
        ]
        candidate = service.build_explanation_candidate(
            question="晚上九点从哪里登记？",
            segments=[{
                "text": "晚上九点已超过候车区开放时段，应到北门值班室登记。",
                "evidence_refs": ["unit-1", "unit-2"],
            }],
            read_units=units,
        )
        return candidate, units

    def _review(self, candidate: dict, verdict: str = "supported", coverage: str = "complete") -> dict:
        return {
            "candidate_hash": candidate["candidate_hash"],
            "coverage": coverage,
            "segment_reviews": [{
                "segment_id": "segment-1",
                "verdict": verdict,
                "evidence_refs": ["unit-1", "unit-2"] if verdict == "supported" else [],
            }],
        }

    def _review_v2(
        self,
        candidate: dict,
        units: list[dict],
        *,
        verdict: str = "supported",
        support: str = "complete",
        completeness: str = "complete",
        applicability: str = "within_source_scope",
        context: dict | None = None,
    ) -> dict:
        issued = service.build_isolated_review_context(
            context=context or _bound_context(), question="晚上九点从哪里登记？",
            candidate=candidate, read_units=units, revision_index=0,
        )
        return {
            "candidate_hash": candidate["candidate_hash"],
            "evidence_hash": issued["evidence_hash"],
            "support_assessment": support,
            "task_completeness": completeness,
            "applicability_boundary": applicability,
            "segment_reviews": [{
                "segment_id": "segment-1",
                "verdict": verdict,
                "evidence_refs": ["unit-1", "unit-2"] if verdict == "supported" else [],
            }],
        }

    def _review_v3(
        self,
        candidate: dict,
        units: list[dict],
        *,
        context: dict | None = None,
        verdict: str = "supported",
        support: str = "complete",
        completeness: str = "complete",
        evidence_refs: list[str] | None = None,
    ) -> tuple[dict, dict]:
        issued = service.build_isolated_review_context(
            context=context or _bound_context(), question="晚上九点从哪里登记？",
            candidate=candidate, read_units=units, revision_index=0,
            include_read_workset=True,
        )
        review = {
            "candidate_hash": candidate["candidate_hash"],
            "evidence_hash": issued["evidence_hash"],
            "support_assessment": support,
            "task_completeness": completeness,
            "applicability_boundary": "within_source_scope",
            "segment_reviews": [{
                "segment_id": "segment-1", "verdict": verdict,
                "evidence_refs": (
                    evidence_refs
                    if evidence_refs is not None
                    else list(candidate["segments"][0]["evidence_unit_refs"])
                ),
            }],
        }
        return issued, review

    def test_v2_reviewer_workset_preserves_per_unit_document_and_uncited_units(self) -> None:
        from app.services import document_source_quote_publication_service as quote

        second_context, second_unit = _second_context_and_candidate()
        context = quote.bind_controlled_excerpt_publication({
            "context_type": quote.SCOPE_CONTEXT_TYPE,
            "scope_kind": "explicit_comparison",
            "documents": [_base_context(), second_context],
            "document_count": 2,
            "collection_ids": [],
            "controlled_retrieval_policy": {
                "schema_version": "controlled-document-retrieval-policy/v1",
                "strategy": "lexical_only",
                "semantic_external_authorized": False,
            },
        })
        cited = _candidate("unit-1", text="甲资料说明日间入口开放至二十时。")
        candidate = service.build_explanation_candidate(
            question="日间入口何时关闭？",
            segments=[{
                "text": "甲资料的日间入口开放至二十时。",
                "evidence_refs": ["unit-1"],
            }],
            read_units=[cited, second_unit],
        )
        issued = service.build_isolated_review_context(
            context=context, question="日间入口何时关闭？", candidate=candidate,
            read_units=[cited, second_unit], revision_index=0,
            include_read_workset=True,
        )
        self.assertEqual(service.WORKSET_REVIEW_CONTEXT_SCHEMA_VERSION, issued["schema_version"])
        self.assertEqual(2, len(issued["evidence"]["documents"]))
        self.assertEqual(
            ["candidate_cited", "read_context"],
            [item["usage"] for item in issued["evidence"]["units"]],
        )
        document_refs = {row["document_ref"] for row in issued["evidence"]["documents"]}
        self.assertEqual(document_refs, {row["document_ref"] for row in issued["evidence"]["units"]})
        without_uncited = service.build_isolated_review_context(
            context=context, question="日间入口何时关闭？", candidate=candidate,
            read_units=[cited], revision_index=0, include_read_workset=True,
        )
        self.assertNotEqual(issued["evidence_hash"], without_uncited["evidence_hash"])

    def test_workset_review_can_cite_uncited_conflict_and_blocks_publication(self) -> None:
        candidate, units = self._candidate()
        exception = _candidate(
            "unit-3", text="维护期间北门值班室暂停办理登记。", page_no=4,
            paragraph_id="paragraph-3",
        )
        issued, review = self._review_v3(
            candidate, [*units, exception], verdict="conflict", support="conflict",
            completeness="partial", evidence_refs=["unit-3"],
        )
        with self.assertRaisesRegex(ValueError, "limited_explanation_not_supported"):
            service.build_limited_explanation_result(
                context=_bound_context(), candidate=candidate, review=review,
                selected_candidates=units, candidate_count=3, reading_trace={},
                review_context=issued,
            )

    def test_workset_positive_publication_binds_review_context_hash(self) -> None:
        candidate, units = self._candidate()
        issued, review = self._review_v3(candidate, units)
        result = service.build_limited_explanation_result(
            context=_bound_context(), candidate=candidate, review=review,
            selected_candidates=units, candidate_count=2, reading_trace={},
            review_context=issued,
        )
        publication = result["publication"]
        self.assertEqual(service.WORKSET_PUBLICATION_SCHEMA_VERSION, publication["schema_version"])
        self.assertEqual(issued["review_context_hash"], publication["review"]["review_context_hash"])
        validate_controlled_excerpt_result_for_commit(result, context=_bound_context())

    def test_host_review_execution_projects_one_native_and_evaluation_request(self) -> None:
        candidate, units = self._candidate()
        issued, _review = self._review_v3(candidate, units)
        request = service.project_isolated_review_model_request(issued)
        self.assertEqual(service.REVIEW_MAX_OUTPUT_TOKENS, request["max_tokens"])
        self.assertEqual(0.0, request["temperature"])
        self.assertFalse(request["parallel_tool_calls"])
        self.assertEqual(["document_source_quote"], [
            row["function"]["name"] for row in request["tools"]
        ])
        source_input = json.loads(request["messages"][1]["content"])
        self.assertEqual(issued["review_context_hash"], source_input["review_context_hash"])
        self.assertEqual(issued["evidence_hash"], source_input["evidence_hash"])

        from scripts import evidence_qa_rc1_e_real_reviewer as runner

        self.assertEqual(request, runner._model_payload(issued))

    def test_shared_review_validator_allows_diagnostic_workset_refs_only_for_failure(self) -> None:
        candidate, units = self._candidate()
        exception = _candidate(
            "unit-3", text="维护期间北门值班室暂停办理登记。", page_no=4,
            paragraph_id="paragraph-3",
        )
        issued, review = self._review_v3(
            candidate, [*units, exception], verdict="conflict", support="conflict",
            completeness="partial", evidence_refs=["unit-3"],
        )
        checked = service.validate_isolated_review_response(issued, review)
        self.assertEqual("conflict", checked["segment_reviews"][0]["verdict"])
        self.assertFalse(service.review_allows_publication(checked))

        claimed_support = copy.deepcopy(review)
        claimed_support["support_assessment"] = "complete"
        claimed_support["task_completeness"] = "complete"
        claimed_support["segment_reviews"][0]["verdict"] = "supported"
        with self.assertRaisesRegex(ValueError, "limited_explanation_review_invalid"):
            service.validate_isolated_review_response(issued, claimed_support)

    def test_review_execution_tamper_fails_before_response_validation(self) -> None:
        candidate, units = self._candidate()
        issued, review = self._review_v3(candidate, units)
        tampered = copy.deepcopy(issued)
        tampered["review_execution"]["max_output_tokens"] = 2048
        with self.assertRaisesRegex(ValueError, "limited_explanation_review_context_invalid"):
            service.validate_isolated_review_response(tampered, review)

    def test_workset_explanation_accepts_single_member_kb_scope_without_direct_wrapper(self) -> None:
        from app.services import document_source_quote_publication_service as quote

        context = quote.bind_controlled_excerpt_publication({
            "context_type": quote.SCOPE_CONTEXT_TYPE,
            "scope_kind": "knowledge_base",
            "documents": [_base_context()],
            "document_count": 1,
            "collection_ids": [],
            "controlled_retrieval_policy": {
                "schema_version": "controlled-document-retrieval-policy/v1",
                "strategy": "existing_kb",
                "semantic_external_authorized": False,
            },
        })
        candidate, units = self._candidate()
        issued, review = self._review_v3(candidate, units, context=context)
        result = service.build_limited_explanation_result(
            context=context, candidate=candidate, review=review,
            selected_candidates=units, candidate_count=2, reading_trace={},
            review_context=issued,
        )
        publication = result["publication"]
        self.assertEqual(service.WORKSET_PUBLICATION_SCHEMA_VERSION, publication["schema_version"])
        self.assertEqual("doc-1", publication["document"]["document_id"])
        validate_controlled_excerpt_result_for_commit(result, context=context)

    def test_multi_document_explanation_requires_and_publishes_per_source_identity(self) -> None:
        from app.services import document_source_quote_publication_service as quote

        second_context, second_unit = _second_context_and_candidate()
        context = quote.bind_controlled_excerpt_publication(
            {
                "context_type": quote.SCOPE_CONTEXT_TYPE,
                "scope_kind": "explicit_comparison",
                "documents": [_base_context(), second_context],
                "document_count": 2,
                "collection_ids": [],
                "controlled_retrieval_policy": {
                    "schema_version": "controlled-document-retrieval-policy/v1",
                    "strategy": "lexical_only",
                    "semantic_external_authorized": False,
                },
            }
        )
        units = [_candidate("unit-1", text="日间入口开放至二十时。"), second_unit]
        candidate = service.build_explanation_candidate(
            question="分别说明两个入口限制",
            segments=[{
                "text": "日间入口开放至二十时；补充规则只适用于夜间入口。",
                "evidence_refs": ["unit-1", "unit-2"],
            }],
            read_units=units,
        )
        result = service.build_limited_explanation_result(
            context=context,
            candidate=candidate,
            review=self._review_v2(candidate, units, context=context),
            selected_candidates=units,
            candidate_count=2,
            reading_trace={
                "contract_version": "document-source-reading-trace/v2",
                "actions": [], "total_text_bytes": 10,
                "model_call_count": 3, "model_call_limit": 8,
                "input_token_estimate": 10, "model_input_token_limit": 24000,
                "model_call_budget_exhausted": False,
                "model_input_budget_exhausted": False,
                "prompt_tokens": 0, "completion_tokens": 0,
            },
        )
        publication = result["publication"]
        self.assertEqual(service.MULTI_PUBLICATION_SCHEMA_VERSION, publication["schema_version"])
        self.assertEqual(["doc-1", "doc-2"], [row["document_id"] for row in publication["sources"]])
        self.assertEqual(
            publication,
            validate_controlled_excerpt_result_for_commit(result, context=context)["publication"],
        )

    def _result(self, context=None, candidate_and_units=None) -> dict:
        candidate, units = candidate_and_units or self._candidate()
        return service.build_limited_explanation_result(
            context=context or _bound_context(),
            candidate=candidate,
            review=self._review(candidate),
            selected_candidates=units,
            candidate_count=2,
            reading_trace={
                "contract_version": "document-source-reading-trace/v2",
                "actions": [],
                "total_text_bytes": 120,
                "model_call_count": 4,
                "model_call_limit": 8,
                "input_token_estimate": 1000,
                "model_input_token_limit": 24000,
                "model_call_budget_exhausted": False,
                "model_input_budget_exhausted": False,
                "prompt_tokens": 0,
                "completion_tokens": 0,
            },
        )

    def test_supported_complete_candidate_is_host_rendered_and_commit_valid(self) -> None:
        result = self._result()
        publication = result["publication"]
        self.assertEqual("controlled_limited_source_explanation", publication["mode"])
        self.assertEqual("limited_source_scope_reviewed", publication["answer_completeness"])
        self.assertEqual("not_evaluated", publication["medical_support"])
        self.assertEqual("not_evaluated", publication["patient_applicability"])
        self.assertEqual(2, len(publication["excerpts"]))
        self.assertEqual(publication["body_markdown"], result["answer_markdown"])
        self.assertEqual(
            publication,
            validate_controlled_excerpt_result_for_commit(
                result, context=_bound_context()
            )["publication"],
        )

    def test_library_enhanced_answer_renders_ocr_gap_alongside_openable_source(self) -> None:
        from app.api.v1 import library as route
        from app.services import agent_runtime_chat_adapter as chat, library_document_chat_service as library
        from app.services.agent_default_finalizer_service import render_composable_response_text
        from app.services.document_ocr_quality import EXCLUDED_PAGES
        from app.services.source_qa_contract import resolve_mode
        from backend.tests.unit.test_library_document_chat_service import _ready_row, LibraryDocumentChatRouteTest

        base = _base_context()
        title = "设备操作手册.pdf"
        for pages in ([], [2]):
            with self.subTest(pages=pages):
                row = {**_ready_row(), "original_name": title, "file_sha256": base["source_file_sha256"],
                       "parse_source_file_sha256": base["source_file_sha256"], "document_ir_hash": base["document_ir_hash"],
                       "projection_stats_json": {EXCLUDED_PAGES: pages}}
                with (patch.object(route, "get_file_or_raise"),
                      patch.object(library, "fetch_one", return_value={"file_id": "file-1"}),
                      patch.object(library, "_load_source_rows", return_value=[row]),
                      patch.object(library, "_active_chunk_counts", return_value={("doc-1", "parse-1", "projection-1"): 2}),
                      patch.object(library, "resolve_readable_doc_ids", return_value=["doc-1"]),
                      patch.object(library, "batch_structure_limitations", return_value={}),
                      patch.object(route, "create_session", return_value={"session_id": "s", "runtime_kind": "pi_v1"}) as create,
                      patch("app.services.document_composable_chat_service.require_available"),
                      patch("app.services.agent_runtime_node_client.AgentRuntimeNodeClient"),
                      patch("app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding")):
                    route.create_library_document_chat_session("file-1", route.CreateLibraryDocumentChatBody(),
                        conn=MagicMock(), current_user=LibraryDocumentChatRouteTest()._user())
                context = create.call_args.kwargs["document_context"]
                self.assertEqual("enhanced", resolve_mode({}, None, enabled=True, has_task=True))
                units = [_candidate("unit-1", page_no=1, doc_title=title),
                         _candidate("unit-2", page_no=3, doc_title=title)]
                candidate = service.build_explanation_candidate(question="第1页和第2页有哪些步骤？",
                    segments=[{"text": units[0]["text"], "evidence_refs": ["unit-1", "unit-2"]}], read_units=units)
                result = self._result(context, (candidate, units))
                publication = validate_controlled_excerpt_result_for_commit(result, context=context)["publication"]
                text = render_composable_response_text(ordinary_text="", publications=[publication])
                turn = dict(turn_id="t", state="running", runtime_run_id="r", runtime_session_id="rs",
                            chat_session_id="s", client_message_id="c", dispatch_context_json={
                                "answer_mode": "enhanced", "document_composable_context": context})
                final_item = dict(qualified_final_text=text, seq=1, finalization={"artifact_projection_json": {
                    "composable_evidence_publications": [publication]}})
                conn = MagicMock()
                with (patch.object(chat, "get_conn", side_effect=lambda: nullcontext(conn)),
                      patch.object(chat, "fetch_one", return_value=turn), patch.object(chat, "execute"),
                      patch.object(chat, "_all_committed_messages", return_value=(1, [])),
                      patch.object(chat, "_qualified_default_agent_projection", return_value=(final_item, {}, "")),
                      patch.object(chat, "_insert_message") as insert):
                    chat.project_terminal_turn(turn_id="t", lookup={"terminal_outcome": "succeeded"}, node=MagicMock())
                saved = insert.call_args.kwargs
                conn.commit.assert_called_once()
                self.assertIn(units[0]["text"], saved["content"])
                self.assertEqual(bool(pages), f"《{title}》第 2 页识别内容不可靠，请核对原件或上传清晰版" in saved["content"])
                artifact = json.loads(saved["artifact_json"])["composable_evidence_publications"][0]
                self.assertEqual([1, 3], [s["page_no"] for s in artifact["sources"]])
                self.assertEqual(artifact["sources"][0]["source_ref"], artifact["excerpts"][0]["source_ref"])

    def test_unsupported_unknown_or_partial_review_cannot_publish(self) -> None:
        candidate, units = self._candidate()
        for verdict, coverage in (
            ("unsupported", "unsupported"),
            ("unknown", "unknown"),
            ("supported", "partial"),
        ):
            with self.assertRaisesRegex(ValueError, "limited_explanation_not_supported"):
                service.build_limited_explanation_result(
                    context=_bound_context(),
                    candidate=candidate,
                    review=self._review(candidate, verdict, coverage),
                    selected_candidates=units,
                    candidate_count=2,
                    reading_trace={},
                )

    def test_unread_source_and_candidate_hash_tamper_are_rejected(self) -> None:
        candidate, units = self._candidate()
        tampered = self._review(candidate)
        tampered["candidate_hash"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(ValueError, "limited_explanation_review_invalid"):
            service.build_limited_explanation_result(
                context=_bound_context(), candidate=candidate, review=tampered,
                selected_candidates=units, candidate_count=2, reading_trace={},
            )
        with self.assertRaisesRegex(ValueError, "limited_explanation_sources_invalid"):
            service.build_limited_explanation_result(
                context=_bound_context(), candidate=candidate,
                review=self._review(candidate), selected_candidates=units[:1],
                candidate_count=2, reading_trace={},
            )

    def test_public_text_source_or_order_change_fails_commit_validation(self) -> None:
        for mutate in (
            lambda value: value["publication"]["segments"][0].__setitem__("text", "改写后正文"),
            lambda value: value["publication"]["sources"].reverse(),
            lambda value: value["publication"]["excerpts"].reverse(),
        ):
            result = copy.deepcopy(self._result())
            mutate(result)
            guarded = validate_controlled_excerpt_result_for_commit(
                result, context=_bound_context()
            )
            self.assertEqual("source_invalid", guarded["publication"]["status"])

    def test_isolated_review_binds_candidate_evidence_and_review_hashes(self) -> None:
        candidate, units = self._candidate()
        result = service.build_limited_explanation_result(
            context=_bound_context(), candidate=candidate,
            review=self._review_v2(candidate, units), selected_candidates=units,
            candidate_count=2, reading_trace={},
        )
        publication = result["publication"]
        self.assertEqual(
            "document-source-limited-explanation-publication/v2",
            publication["schema_version"],
        )
        self.assertEqual(candidate["candidate_hash"], publication["review"]["candidate_hash"])
        self.assertTrue(publication["review"]["evidence_hash"].startswith("sha256:"))
        self.assertTrue(publication["review"]["review_hash"].startswith("sha256:"))
        validate_controlled_excerpt_result_for_commit(result, context=_bound_context())

    def test_scope_overreach_and_unknown_fail_closed(self) -> None:
        candidate, units = self._candidate()
        for overrides in (
            {"applicability": "overreaches_source_scope"},
            {"support": "unknown", "verdict": "unknown"},
        ):
            with self.assertRaisesRegex(ValueError, "limited_explanation_not_supported"):
                service.build_limited_explanation_result(
                    context=_bound_context(), candidate=candidate,
                    review=self._review_v2(candidate, units, **overrides),
                    selected_candidates=units, candidate_count=2, reading_trace={},
                )

    def test_evidence_hash_tamper_fails_closed(self) -> None:
        candidate, units = self._candidate()
        review = self._review_v2(candidate, units)
        review["evidence_hash"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(ValueError, "limited_explanation_review_evidence_mismatch"):
            service.build_limited_explanation_result(
                context=_bound_context(), candidate=candidate, review=review,
                selected_candidates=units, candidate_count=2, reading_trace={},
            )


if __name__ == "__main__":
    unittest.main()
