"""F: replay classifier and actual Python/Node projection parity; no provider."""
import copy
import json
import os
from pathlib import Path
import subprocess
import unittest

from backend.tests.unit import test_evidence_model_view as fixtures
from app.services.document_source_limited_explanation_service import project_isolated_review_model_request
from app.services.document_source_limited_explanation_service import with_uniform_review_schema
from scripts.ten_drug_frozen_review_ab import classify


class FrozenReviewFixtureTests(unittest.TestCase):
    def context(self):
        return fixtures.EvidenceModelViewTests().context("v19")

    def events(self, context, *, verdict="supported", ref="u1"):
        args = {"action": "review", "candidate_hash": context["candidate_hash"], "evidence_hash": context["evidence_hash"],
                "support_assessment": "complete" if verdict == "supported" else "unknown",
                "task_completeness": "complete", "applicability_boundary": "within_source_scope",
                "segment_reviews": [{"segment_id": "segment-1", "verdict": verdict, "evidence_refs": [ref]}]}
        return [{"type": "tool_call_done", "data": {"id": "F", "name": "document_source_quote", "args": args}},
                {"type": "terminal_receipt", "data": {"audit_call_id": "F-audit", "stop_reason": "toolUse"}}]

    def test_valid_review_and_valid_reject_are_not_original_answer_completion(self):
        context = self.context()
        for verdict, expected in (("supported", "accept"), ("unknown", "reject")):
            observed = classify(context, self.events(context, verdict=verdict))
            self.assertTrue(observed["host_protocol_accepted"])
            self.assertEqual(expected, observed["model_verdict"])
            self.assertFalse(observed["publication_submitted"])
            self.assertFalse(observed["original_question_completed"])

    def test_missing_terminal_audit_length_extra_prose_and_cross_segment_refs_never_pass(self):
        context = self.context()
        base = self.events(context)
        no_audit = copy.deepcopy(base); no_audit[-1]["data"].pop("audit_call_id")
        length = copy.deepcopy(base); length[-1]["data"]["stop_reason"] = "length"
        cases = ([], base[:1], no_audit, length, base+[{"type": "text", "data": "unsanctioned prose"}],
                 self.events(context, ref="u2"), base+[base[0]])
        for events in cases:
            result = classify(context, events)
            self.assertFalse(result["host_protocol_accepted"], events)
            self.assertTrue(result["protocol_errors"], events)

    def test_stop_is_a_protocol_action_not_a_supported_review(self):
        context = self.context()
        events = self.events(context)
        events[0]["data"]["args"] = {"action": "stop"}
        result = classify(context, events)
        self.assertEqual([], result["protocol_errors"])
        self.assertEqual("stop", result["action"])
        self.assertFalse(result["host_protocol_accepted"])
        self.assertIsNone(result["model_verdict"])

    def test_uniform_wire_still_rejects_cross_segment_support_and_retains_diagnostic_refs(self):
        context = self.context()
        uniform = with_uniform_review_schema(context)
        self.assertEqual(context["candidate"], uniform["candidate"])
        self.assertEqual(context["evidence_model_view"], uniform["evidence_model_view"])
        self.assertEqual(context["system_prompt"], uniform["system_prompt"])
        self.assertFalse(classify(uniform, self.events(uniform, ref="u2"))["host_protocol_accepted"])
        self.assertTrue(classify(uniform, self.events(uniform, verdict="unknown", ref="u2"))["host_protocol_accepted"])
        self.assertTrue(classify(uniform, self.events(uniform))["host_protocol_accepted"])

    @unittest.skipUnless(os.environ.get("NODE_REVIEW_PROJECTOR"), "compile Node projection and set NODE_REVIEW_PROJECTOR")
    def test_python_and_actual_compiled_node_consume_same_host_issued_view(self):
        context = self.context()
        request = {"options": {"maxTokens": 2048}, "context": {"systemPrompt": "generator", "tools": [], "messages": [{
            "role": "toolResult", "toolName": "document_source_quote", "timestamp": 1,
            "content": [{"type": "text", "text": json.dumps({"status": "candidate_frozen_for_review", "reviewer_context": context})}],
        }]}}
        module = Path(os.environ["NODE_REVIEW_PROJECTOR"]).resolve().as_uri()
        program = "import {isolateControlledReviewRequest} from " + json.dumps(module) + ";" + \
                  "let data='';for await(const c of process.stdin)data+=c;console.log(JSON.stringify(isolateControlledReviewRequest(JSON.parse(data))));"
        completed = subprocess.run([os.environ.get("NODE_BINARY", "node"), "--input-type=module", "-e", program],
                                   input=json.dumps(request), text=True, capture_output=True, check=True)
        actual = json.loads(completed.stdout)
        expected = project_isolated_review_model_request(context)
        self.assertEqual(expected["messages"][0]["content"], actual["context"]["systemPrompt"])
        self.assertEqual(expected["messages"][1]["content"], actual["context"]["messages"][0]["content"])
        self.assertEqual(expected["tools"][0]["function"], actual["context"]["tools"][0])
        self.assertEqual(expected["max_tokens"], actual["options"]["maxTokens"])


if __name__ == "__main__":
    unittest.main()
