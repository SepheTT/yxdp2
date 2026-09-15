import copy
import unittest
from types import SimpleNamespace

from app.services.document_source_relation_guard import source_choice_issues
from backend.tests.unit import test_composable_candidate_reference_protocol as fixtures
from backend.tests.unit.test_chat_review_recovery import bind_dispatch
from backend.tests.unit.test_document_source_json_review import carrier, decision, VERSION


SOURCE = "如确诊但疗效不佳，应分析依从性，优化 PPI 使用 (包括增加剂量、更换 PPI) 或加用 H2RA，评估生活习惯。"
BAD = "应分析依从性、优化 PPI 使用（增加剂量、更换 PPI）、加用 H2RA，并评估生活习惯。"
GOOD = BAD.replace("）、加用", "）或加用")


def inputs(text, source=SOURCE):
    return ({"segments": [{"segment_id": "segment-1", "text": text, "evidence_unit_refs": ["unit:first"]}]},
            [{"unit_ref": "unit:first", "text": source}])


class SourceRelationTests(unittest.TestCase):
    def test_copied_alternative_replacement_and_exact_original_offsets(self):
        for connector in ["、", "，", "和", "及", "以及", "并", "并且", "且"]:
            text = BAD.replace("）、加用", "）" + connector + "加用")
            candidate, units = inputs(text)
            before = copy.deepcopy((candidate, units))
            issues = source_choice_issues(candidate, units)
            self.assertEqual(1, len(issues), connector)
            for key, original in [("candidate_span", text), ("source_span", SOURCE)]:
                span = issues[0][key]
                self.assertEqual(original[span["start"]:span["end"]], span["text"])
            self.assertEqual(before, (candidate, units))

    def test_preserved_choices_ordinary_lists_and_uncited_text_do_not_block(self):
        for text, source in [(GOOD, SOURCE), (BAD, SOURCE.replace("或加用", "、加用")),
            ("可选择优化 PPI 使用（增加剂量、更换 PPI）、加用 H2RA。", SOURCE),
            ("选项包括优化 PPI 使用（增加剂量、更换 PPI）、加用 H2RA。", SOURCE),
            ("并非优化 PPI 使用（增加剂量、更换 PPI）和加用 H2RA 均为必需。", SOURCE),
            ("增加甲方案和乙方案。", "甲或乙。"),
            ("对于无应答者，应进行客观检查。", SOURCE)]:
            self.assertEqual([], source_choice_issues(*inputs(text, source)), text)
        candidate, units = inputs(BAD, SOURCE.replace("或加用", "、加用"))
        units.append({"unit_ref": "unit:uncited", "text": SOURCE})
        self.assertEqual([], source_choice_issues(candidate, units))

    def test_equivalent_explicitly_cited_wording_and_display_formatting(self):
        candidate, units = inputs(BAD)
        candidate["segments"][0]["evidence_unit_refs"].append("unit:other")
        units.append({"unit_ref": "unit:other", "text": BAD})
        self.assertEqual([], source_choice_issues(candidate, units))
        self.assertTrue(source_choice_issues(*inputs(BAD.replace("PPI", "**PPI**").replace("H2RA", "H２RA"))))

    def test_host_rejection_keeps_model_verdict_and_real_revision_rechecks_every_segment(self):
        f = fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
        f.first["text"] = SOURCE
        # Reissue the fixture unit's exact text identity using its normal helper.
        from app.services.document_source_quote_publication_service import _text_hash
        f.first["evidence_text_hash"] = _text_hash(SOURCE)
        f.first["source_identity"]["evidence_text_hash"] = _text_hash(SOURCE)
        settings = SimpleNamespace(document_source_quote_experiment_enabled=True, default_agent_json_review_enabled=True)
        candidate = f.step({"action": "explain", "explanation_segments": [{"text": BAD, "evidence_refs": ["unit:first"]}]},
                           extra_patches={"get_settings": settings})
        self.assertIn("reviewer_context", candidate, candidate)
        bind_dispatch(f, candidate["reviewer_context"])
        rejected = f.step(carrier(decision()))
        self.assertEqual("candidate_rejected_revision_available", rejected["status"], rejected)
        self.assertNotIn("publication_result", rejected)
        self.assertEqual("supported", rejected["revision_guidance"]["review"]["segment_reviews"][0]["verdict"])
        self.assertEqual("copied_source_choice/v1", rejected["revision_guidance"]["host_validation"]["check"])
        self.assertNotIn("review_protocol_error", rejected["revision_guidance"])
        revised = f.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                          "explanation_segments": [{"text": GOOD, "evidence_refs": ["unit:first"]}]})
        self.assertIn("reviewer_context", revised, revised)
        self.assertNotIn("rejected_host_check", revised["_host_state"])
        bind_dispatch(f, revised["reviewer_context"])
        result = f.step(carrier(decision()))
        publication = result["publication_result"]["publication"]
        self.assertEqual("published", publication["status"], result)
        self.assertEqual(GOOD, publication["segments"][0]["text"])
        self.assertNotEqual(candidate["candidate"]["candidate_hash"], publication["review"]["candidate_hash"])
