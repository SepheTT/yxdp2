"""Host identity and atomic recovery tests, not model quality claims."""
import copy
import unittest
from unittest.mock import patch

from backend.tests.unit import test_chat_review_delta_recovery as delta
from app.services import agent_controlled_excerpt_tool_service as service
from app.services.agent_runtime_contracts import canonical_sha256


class RevisionBindingTests(unittest.TestCase):
    def test_missing_stale_or_forged_binding_never_mutates_candidate(self):
        for defect in ("missing", "stale", "model_override", "invalid_hash", "wrong_schema"):
            with self.subTest(defect=defect):
                f, frozen, _ = delta.DeltaRecoveryTests().fixture()
                args = {"action": "revise", "segment_updates": [{"segment_id": "segment-2", "text": "修正事实。"}]}
                p = f.invocation["host_context"]
                if defect == "missing":
                    p.pop("dispatched_revision_candidate_hash")
                elif defect == "stale":
                    p["dispatched_revision_candidate_hash"] = "sha256:" + "f" * 64
                elif defect == "model_override":
                    args["base_candidate_hash"] = "sha256:" + "f" * 64
                elif defect == "invalid_hash":
                    p["dispatched_revision_candidate_hash"] = "invalid"
                else:
                    p["schema_version"] = "agent-terminal-input-budget/v1"
                p["context_hash"] = canonical_sha256({k: v for k, v in p.items() if k != "context_hash"})
                result = f.step(args)
                if defect == "model_override":
                    self.assertEqual("protocol_error_recoverable", result["status"])
                    self.assertEqual(frozen["candidate"], result["rejected_candidate"])
                    self.assertNotIn("publication_result", result)
                else:
                    # A broken/stale trusted dispatch cannot be fixed by asking the model to guess identity.
                    self.assertTrue(result["qfo_closed_for_parent_turn"])
                    self.assertEqual("selection_invalid", result["publication_result"]["publication"]["status"])
                self.assertNotIn("candidate", result)

    def test_actual_current_host_round_is_checked_before_identity_binding(self):
        f, _, _ = delta.DeltaRecoveryTests().fixture()
        projection = f.invocation["host_context"]
        good = {"payload_hash": projection["current_model_payload_hash"], "input_bytes": projection["current_model_input_bytes"]}
        for field, value in (("payload_hash", "f" * 64), ("input_bytes", 1)):
            with patch.object(service, "fetch_one", return_value={"response_json": {**good, field: value}}):
                with self.assertRaisesRegex(service.AgentControlledExcerptToolError, "projection_stale"):
                    service._terminal_input_projection(type("Connection", (), {})(), f.invocation, f.policy)
        with patch.object(service, "fetch_one", return_value={"response_json": good}):
            self.assertEqual(projection, service._terminal_input_projection(type("Connection", (), {})(), f.invocation, f.policy))

    def test_helper_preserves_model_args_and_does_not_repair_bad_model_echo(self):
        candidate = {"candidate_hash": "sha256:" + "a" * 64}
        raw = {"action": "revise", "segment_updates": [{"segment_id": "segment-1", "text": "new"}]}
        before = copy.deepcopy(raw)
        bound = service.bind_revision_candidate_identity(raw, candidate, dispatched_candidate_hash=candidate["candidate_hash"])
        self.assertEqual(before, raw)
        self.assertEqual(candidate["candidate_hash"], bound["base_candidate_hash"])
        bad = {**raw, "base_candidate_hash": candidate["candidate_hash"] + "aabb"}
        with self.assertRaises(service.AgentControlledExcerptToolError):
            service.bind_revision_candidate_identity(bad, candidate, dispatched_candidate_hash=candidate["candidate_hash"])

    def test_valid_echo_is_compatible_but_cannot_skip_dispatch_binding(self):
        f, frozen, _ = delta.DeltaRecoveryTests().fixture()
        args = {"action": "revise", "base_candidate_hash": frozen["candidate"]["candidate_hash"],
                "segment_updates": [{"segment_id": "segment-2", "text": "修正事实。"}]}
        revised = f.step(args)
        self.assertEqual(["review", "stop"], revised["allowed_actions"])
        self.assertNotIn("publication_result", revised)
        # A reply from this dispatch must not bind to an unrelated newer candidate.
        with self.assertRaises(service.AgentControlledExcerptToolError):
            service.bind_revision_candidate_identity({k: v for k, v in args.items() if k != "base_candidate_hash"},
                revised["candidate"], dispatched_candidate_hash=frozen["candidate"]["candidate_hash"])


if __name__ == "__main__":
    unittest.main()
