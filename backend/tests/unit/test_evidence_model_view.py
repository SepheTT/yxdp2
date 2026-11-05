"""F: complete evidence projection; no database/provider or semantic gold judge."""

import copy
import json
import unittest

from app.services import document_source_limited_explanation_service as service
from app.services.agent_controlled_excerpt_contract_service import controlled_contract_policy
from app.services.agent_controlled_excerpt_tool_service import _public_units
from backend.tests.unit.test_document_source_quote_publication_service import _bound_context, _candidate


class EvidenceModelViewTests(unittest.TestCase):
    def test_reviewer_deduplicates_only_exact_policy_and_keeps_generator_unchanged(self):
        authority = self.authority()
        authority["units"][0]["evidence_recognition"] = {"human_review": "unknown", "matrix_status": "untrusted"}
        second = copy.deepcopy(authority["units"][0])
        second.update(unit_ref="ref-3", document_ref="doc-B", usage="read_context")
        authority["units"].append(second)
        before = copy.deepcopy(authority)
        prompt = "Review the complete evidence.\n\n" + service.POLICY
        view, binding = service.evidence_model_view(authority, system_prompt=prompt)
        for old, new in zip(authority["units"], view["units"]):
            generated = service.model_evidence_unit_view(old)
            self.assertEqual({k: v for k, v in generated.items() if k != "recognition_policy"}, new)
            if "evidence_recognition" in old:
                self.assertEqual(service.POLICY, generated["recognition_policy"])
                from app.services.document_source_public_view import recognition_view

                self.assertEqual(
                    recognition_view(old["evidence_recognition"], table="table_semantics" in generated),
                    new["evidence_recognition"],
                )
        self.assertEqual(before, authority)
        self.assertEqual("complete-evidence-model-view/v2", binding["schema_version"])
        self.assertEqual(service._object_hash(service.POLICY), binding["global_policy_hash"])
        self.assertEqual("system_prompt_suffix", binding["global_policy_location"])
        self.assertEqual(len(service.POLICY.encode()), binding["global_policy_utf8_bytes"])
        self.assertEqual(service._object_hash(authority), binding["authority_hash"])

    def test_missing_conflicting_or_repeated_global_policy_is_not_deleted(self):
        authority = self.authority()
        authority["units"][0]["evidence_recognition"] = {"human_review": "unknown"}
        for prompt in (
            None,
            0,
            {},
            "",
            "Review\n\n" + service.POLICY.replace("remains usable", "is unusable"),
            service.POLICY + "\n\n" + service.POLICY,
            "Review\n\n" + service.POLICY + " changed",
        ):
            with self.subTest(prompt=str(prompt)[:20]):
                with self.assertRaisesRegex(ValueError, "model_view_policy_invalid"):
                    service.evidence_model_view(authority, system_prompt=prompt)

    def test_old_model_view_is_rejected_without_migration(self):
        context = self.context("v19")
        context["evidence_model_view_binding"]["schema_version"] = "complete-evidence-model-view/v1"
        context["review_context_hash"] = service._object_hash(
            {k: v for k, v in context.items() if k != "review_context_hash"}
        )
        before = copy.deepcopy(context)
        with self.assertRaisesRegex(ValueError, "model_view_version_unsupported"):
            service.project_isolated_review_model_request(context)
        self.assertEqual(before, context)

    def test_status_table_or_policy_binding_tampering_fails_even_with_new_hashes(self):
        from backend.tests.unit.test_document_evidence_recognition import publish

        _, _, original, _ = publish()
        for field in (
            "text",
            "status",
            "table",
            "policy_hash",
            "policy_location",
            "policy_size",
            "policy_reintroduced",
        ):
            context = copy.deepcopy(original)
            unit = context["evidence_model_view"]["units"][0]
            binding = context["evidence_model_view_binding"]
            if field == "text":
                unit["text"] += " changed"
            elif field == "status":
                unit["evidence_recognition"]["human_review"] = "approved"
            elif field == "table":
                unit["table_semantics"]["display"]["whole_table_footnotes"] = []
            elif field == "policy_hash":
                binding["global_policy_hash"] = "sha256:" + "f" * 64
            elif field == "policy_location":
                binding["global_policy_location"] = "user"
            elif field == "policy_size":
                binding["global_policy_utf8_bytes"] -= 1
            else:
                unit["recognition_policy"] = service.POLICY
            binding["model_view_hash"] = service._object_hash(context["evidence_model_view"])
            context["review_context_hash"] = service._object_hash(
                {k: v for k, v in context.items() if k != "review_context_hash"}
            )
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, "model_view_binding_invalid"):
                    service.project_isolated_review_model_request(context)

    def authority(self):
        display = {
            "schema_version": "document-table-row-display/v1",
            "target_row": {"row_id": "row-x", "cells": [{"label": "限定", "value": "不建议停药；仅成人；剂型甲"}]},
            "context_rows": [{"relationship": "position_only", "cells": [{"value": "儿童不适用"}]}],
            "captions": ["量纲 mg"],
            "linked_footnotes": ["除外条件"],
            "whole_table_footnotes": ["不作倒推"],
        }
        return {
            "documents": [
                {"document_ref": "doc-A", "document_title": "同名资料", "parse_run_id": "p1"},
                {"document_ref": "doc-B", "document_title": "同名资料", "parse_run_id": "p2"},
                {"document_ref": "unused", "document_title": "范围内但未读"},
            ],
            "units": [
                {
                    "unit_ref": "ref-1",
                    "document_ref": "doc-A",
                    "text": "完整原文",
                    "page_no": 1,
                    "usage": "candidate_cited",
                    "source_type": "table_row",
                    "source_ref": "host-A",
                    "structural_ref": {
                        "cell_ids": ["a"] * 30,
                        "table_context_binding": {
                            "display": display,
                            "context_scope": "whole_table",
                            "relation_status": "position_only",
                        },
                    },
                },
                {
                    "unit_ref": "ref-2",
                    "document_ref": "doc-B",
                    "text": "完整原文",
                    "page_no": 2,
                    "usage": "read_context",
                    "source_type": "paragraph",
                    "source_ref": "host-B",
                },
            ],
            "candidate_cited_unit_refs": ["ref-1"],
            "workset_coverage": {"complete": True},
        }

    def test_full_text_table_display_and_uncited_units_survive_without_merging(self):
        authority = self.authority()
        before = copy.deepcopy(authority)
        view, binding = service.evidence_model_view(authority)
        self.assertEqual(before, authority)
        self.assertEqual(["ref-1", "ref-2"], [x["unit_ref"] for x in view["units"]])
        self.assertEqual([x["text"] for x in authority["units"]], [x["text"] for x in view["units"]])
        self.assertEqual(
            authority["units"][0]["structural_ref"]["table_context_binding"]["display"],
            view["units"][0]["table_semantics"]["display"],
        )
        self.assertEqual("read_context", view["units"][1]["usage"])
        self.assertEqual(["doc-A", "doc-B"], [x["document_ref"] for x in view["documents"]])
        self.assertNotIn("structural_ref", view["units"][0])
        self.assertEqual(service._object_hash(authority), binding["authority_hash"])
        self.assertEqual(service._object_hash(view), binding["model_view_hash"])
        view["units"][0]["table_semantics"]["display"]["captions"].clear()
        self.assertEqual(before, authority)

    def test_missing_structure_or_document_is_not_silently_made_complete(self):
        for kind in ("structure", "document", "duplicate"):
            data = self.authority()
            if kind == "structure":
                data["units"][0]["structural_ref"] = {"cell_ids": ["x"]}
            if kind == "document":
                data["documents"] = []
            if kind == "duplicate":
                data["units"].append(data["units"][0])
            with self.assertRaises(ValueError):
                service.evidence_model_view(data)

    def context(self, version="v18"):
        units = [_candidate("u1", text="条目甲，只适用于条件乙。"), _candidate("u2", text="条件乙有例外。", page_no=3)]
        candidate = service.build_explanation_candidate(
            question="核对甲", segments=[{"text": "条目甲。", "evidence_refs": ["u1"]}], read_units=units
        )
        return service.build_isolated_review_context(
            context=_bound_context(),
            question="核对甲",
            candidate=candidate,
            read_units=units,
            revision_index=0,
            include_read_workset=True,
            tool_contract_version="default-agent-controlled-excerpt-tool/" + version,
        )

    def test_frozen_arm_changes_only_evidence_representation_and_derived_bindings(self):
        old = self.context()
        original = copy.deepcopy(old)
        new = service.with_evidence_model_view(old)
        for field in (
            "candidate",
            "candidate_hash",
            "question",
            "question_hash",
            "evidence",
            "evidence_hash",
            "review_tool",
            "system_prompt",
            "review_execution",
        ):
            self.assertEqual(old[field], new[field], field)
        self.assertEqual(original, old)
        old_req = service.project_isolated_review_model_request(old)
        new_req = service.project_isolated_review_model_request(new)
        self.assertEqual(old_req["tools"], new_req["tools"])
        self.assertEqual(old_req["messages"][0], new_req["messages"][0])
        body = json.loads(new_req["messages"][1]["content"])
        self.assertEqual(new["evidence_model_view"], body["evidence"])
        self.assertEqual(old["evidence_hash"], body["evidence_model_view_binding"]["authority_hash"])
        self.assertNotEqual(old["review_context_hash"], new["review_context_hash"])

    def test_view_tampering_rejected_even_if_outer_hash_recomputed(self):
        for field in ("text", "page_no", "document_ref"):
            issued = service.with_evidence_model_view(self.context())
            issued["evidence_model_view"]["units"][0][field] = "tampered"
            issued["review_context_hash"] = service._object_hash(
                {k: v for k, v in issued.items() if k != "review_context_hash"}
            )
            with self.assertRaisesRegex(ValueError, "model_view_binding_invalid"):
                service.project_isolated_review_model_request(issued)

    def test_new_binding_required_and_old_contract_unchanged(self):
        old = self.context()
        new = self.context("v19")
        self.assertNotIn("evidence_model_view", old)
        self.assertIn("evidence_model_view", new)
        self.assertIn("oneOf", old["review_tool"]["parameters"]["properties"]["segment_reviews"]["items"])
        self.assertNotIn("oneOf", new["review_tool"]["parameters"]["properties"]["segment_reviews"]["items"])
        self.assertEqual("host-bound-uniform-review-tool/v2", new["review_contract"]["tool_shape_version"])
        self.assertEqual(1, new["review_execution"]["max_attempts"])
        self.assertEqual("protocol_unavailable", new["review_execution"]["truncation_disposition"])
        self.assertEqual(2, old["review_execution"]["max_attempts"])
        new.pop("evidence_model_view")
        new.pop("evidence_model_view_binding")
        new["review_context_hash"] = service._object_hash({k: v for k, v in new.items() if k != "review_context_hash"})
        with self.assertRaisesRegex(ValueError, "model_view_binding_missing"):
            service.project_isolated_review_model_request(new)

    def test_generator_and_reviewer_use_same_unit_projection(self):
        authority = self.authority()["units"][0]
        raw = {
            "candidate_id": authority["unit_ref"],
            "page_no": 1,
            "paragraph_id": "row:1",
            "text": authority["text"],
            "doc_id": "doc-A",
            "doc_title": "同名资料",
            "parse_run_id": "p1",
            "projection_id": "projection1",
            "source_type": "table_row",
            "structural_ref": authority["structural_ref"],
        }
        policy = controlled_contract_policy("default-agent-composable-evidence-model-view/v19")
        generated = _public_units([raw], policy)[0]
        reviewed = service.model_evidence_unit_view(authority)
        self.assertEqual(generated["table_semantics"], reviewed["table_semantics"])
        self.assertEqual(generated["text"], reviewed["text"])
        old = _public_units([raw], controlled_contract_policy("default-agent-composable-review-return/v18"))[0]
        self.assertIn("structural_ref", old)
        self.assertNotIn("structural_ref", generated)

    def test_v19_normal_native_tool_review_publication_and_hash_recheck(self):
        from unittest.mock import patch
        from backend.tests.unit import test_composable_candidate_reference_protocol as native

        helper = native.CandidateReferenceProtocolTests()
        version = "default-agent-composable-evidence-model-view/v19"
        fixture = helper.fixture(version)
        frozen = fixture.step(helper.args())
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v19", frozen["reviewer_context"]["tool_contract_version"]
        )
        self.assertIn("evidence_model_view", frozen["reviewer_context"])
        self.assertIn("own complete source row", frozen["answer_guidance"])
        self.assertNotIn("十药", frozen["answer_guidance"])
        self.assertEqual(
            "published", fixture.review(frozen, complete=True)["publication_result"]["publication"]["status"]
        )
        fixture = helper.fixture(version)
        frozen = fixture.step(helper.args())
        with patch(
            "app.services.agent_controlled_excerpt_tool_service.build_limited_explanation_result",
            side_effect=ValueError("source_hash_invalid"),
        ):
            result = fixture.review(frozen, complete=True)
        self.assertNotEqual("published", result["publication_result"]["publication"]["status"])

    def test_uniform_review_requires_all_segments_once_in_bound_order(self):
        candidate = {
            "segments": [
                {"segment_id": "segment-1", "evidence_unit_refs": ["u1"]},
                {"segment_id": "segment-2", "evidence_unit_refs": ["u2"]},
            ]
        }
        rows = [
            {"segment_id": "segment-1", "verdict": "supported", "evidence_refs": ["u1"]},
            {"segment_id": "segment-2", "verdict": "supported", "evidence_refs": ["u2"]},
        ]
        self.assertEqual(2, len(service._validated_segment_reviews(candidate, rows, workset_refs={"u1", "u2"})))
        for invalid in (
            rows[:1],
            rows[::-1],
            [rows[0], rows[0]],
            rows + [rows[0]],
            [dict(rows[0], evidence_refs=["u2"]), rows[1]],
            [dict(rows[0], evidence_refs=[]), rows[1]],
        ):
            with self.assertRaisesRegex(ValueError, "limited_explanation_review_invalid"):
                service._validated_segment_reviews(candidate, invalid, workset_refs={"u1", "u2"})


if __name__ == "__main__":
    unittest.main()
