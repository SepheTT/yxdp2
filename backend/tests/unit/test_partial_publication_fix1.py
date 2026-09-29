"""Preserve the pre-P2 publication object; widen only rejected partial reviews."""
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import document_source_limited_explanation_service as service
from backend.tests.unit import test_chat_answer_support_boundary as boundary
from backend.tests.unit import test_host_owned_notice as notice

ORACLES = Path(__file__).resolve().parents[3] / "tasks/patient-record-platform/evidence/p2-partial-publish/fix1"


def legacy_function(filename, module, name):
    namespace = dict(vars(module))
    exec(compile((ORACLES / filename).read_text(), filename, "exec"), namespace)
    return namespace[name]


class LegacyPublicationCompatibility(unittest.TestCase):
    def legacy(self, step):
        builder = legacy_function("legacy_builder.py", service, "build_limited_explanation_result")
        def build(**kwargs):
            kwargs.pop("diagnostics", None)  # New optional argument absent from HEAD.
            return builder(**kwargs)
        with patch.object(tool, "build_limited_explanation_result", build),              patch.object(tool, "_terminal", legacy_function("legacy_terminal.py", tool, "_terminal")),              patch.object(tool, "review_publication_outcome", side_effect=lambda r:
                          "verified" if service.review_allows_publication(r) else "withheld"):
            return step()

    def test_direct_and_partial_equal_head_publication_result(self):
        for cls in (boundary.AnswerSupportBoundaryTests, boundary.JoinedReadingAnswerSupportBoundaryTests):
            for support, completeness in (("direct", "complete"), ("partial", "partial")):
                def step():
                    f, _, args = cls().fixture()
                    args.update(answer_support=support, task_completeness=completeness)
                    return f.step(args)
                with self.subTest(contract=cls.contract_version, support=support):
                    expected = self.legacy(step)
                    actual = step()
                    self.assertEqual(actual["publication_result"], expected["publication_result"])
                    self.assertEqual(set(actual), set(expected))

    def test_host_notice_equal_head_publication_result(self):
        import json
        for pure, support in ((False, "direct"), (False, "partial"), (True, "none")):
            def step():
                fixture = notice.HostNoticeTests()
                f, _, _ = fixture.fixture(remarks=["尚不能回答"] if pure else None, pure=pure)
                return f.step({"action": "review", "review_json": json.dumps(fixture.response(pure=pure, support=support))})
            with self.subTest(pure=pure, support=support):
                expected = self.legacy(step)
                actual = step()
                self.assertEqual(actual["publication_result"], expected["publication_result"])
                self.assertEqual(set(actual), set(expected))

    def test_previously_rejected_partial_revises_then_publishes_nested_result(self):
        f, candidate, args = boundary.AnswerSupportBoundaryTests().fixture()
        args.update(answer_support="direct", task_completeness="complete", support_assessment="partial")
        rejected = f.step(args)
        self.assertEqual(rejected["status"], "candidate_rejected_revision_available")
        self.assertNotIn("publication_result", rejected)
        revised = f.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                          "explanation_segments": [{"text": "有来源支持的有限事实。", "evidence_refs": ["unit:first"]}]})
        ctx = revised["reviewer_context"]
        args.update(candidate_hash=ctx["candidate_hash"], evidence_hash=ctx["evidence_hash"])
        published = f.step(args)
        result = published["publication_result"]
        self.assertEqual(result["publication_outcome"], "published_with_notice")
        self.assertTrue(result["publication_issues"])
        self.assertEqual(result["publication"]["status"], "published")
        from app.services.document_source_quote_publication_service import validate_controlled_excerpt_result_for_commit
        validate_controlled_excerpt_result_for_commit(result, context=f.base.context)
