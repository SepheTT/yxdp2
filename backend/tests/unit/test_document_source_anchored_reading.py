"""F: constructed canonical rows, not a real DB/tool receipt or medical review."""
from __future__ import annotations

import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.tests.unit.test_document_source_reading_service import _row, _context, _resolver, _scope
from app.services import document_source_reading_service as service
from app.services import agent_controlled_excerpt_tool_service as controller
from app.services.agent_controlled_excerpt_contract_service import (
    controlled_contract_policy, COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION,
    COMPOSABLE_COMPLETION_LOOP_CONTRACT_VERSION,
)


class AnchoredReadingFixedTests(unittest.TestCase):
    def setUp(self):
        self.context = _context()
        self.auth = SimpleNamespace(kind="agent_run", session_id="s", persisted_run_id="r", attempt_id="a")
        self.binding = service.authorization_run_binding_id(self.auth)
        self.rows = [_row(chunk_id=f"reverse-id-{99-i}", chunk_order=i*10, page_no=i//8+1, text=f"第{i}单元完整正文。") for i in range(32)]
        self.anchor = self.rows[20]
        self.fetches = []

    def issue(self):
        raw = service._open_ref_payload(exact_scope=_scope().canonical_scopes[0], scope_hash="scope:s", session_id=self.binding, row=self.anchor)
        self.exact = {"open_ref": service._hash_payload(raw), "_host_identity": raw,
                      "page_no": self.anchor["page_no"], "locator": self.anchor["paragraph_id"], "preview": self.anchor["evidence_text"]}
        return service.issue_anchor_window(context=self.context, descriptor=self.exact, authorization_binding_id=self.binding)

    def browse(self, _conn, *, resolved_scope, exact_scope, limit, after_chunk_order, before_chunk_order=None):
        del resolved_scope, exact_scope
        values = ([r for r in self.rows if r["chunk_order"] > after_chunk_order][:limit] if before_chunk_order is None
                  else [r for r in self.rows if r["chunk_order"] < before_chunk_order][-limit:])
        self.fetches.append(copy.deepcopy(values))
        return copy.deepcopy(values)

    def read(self, cursor, budget=None, **changes):
        kwargs = dict(context=self.context, authorization_context=self.auth, descriptor=cursor,
            selected_cursor_ref=cursor["cursor_ref"], authorization_binding_id=self.binding,
            budget=budget or service.ReadingBudget(max_total_bytes=48_000, max_actions=12),
            resolve_fn=_resolver, fetch_fn=lambda *a: [copy.deepcopy(self.anchor)], browse_fn=self.browse)
        kwargs.update(changes)
        return service.browse_anchor_window(object(), **kwargs)

    def test_around_backward_forward_are_complete_ordered_and_bounded(self):
        cursor = self.issue()
        first = self.read(cursor)
        self.assertEqual([r["evidence_text"] for r in self.rows[16:24]], [u["text"] for u in first["complete_units"]])
        self.assertTrue(first["anchor_delivered"])
        self.assertEqual(9, sum(map(len, self.fetches)))  # plus separately validated anchor = 10
        self.assertEqual(8, first["returned_unit_count"])
        backward = self.read(first["previous_cursor"])
        self.assertEqual([r["evidence_text"] for r in self.rows[8:16]], [u["text"] for u in backward["complete_units"]])
        forward = self.read(first["next_cursor"])
        self.assertEqual([r["evidence_text"] for r in self.rows[24:32]], [u["text"] for u in forward["complete_units"]])
        self.assertFalse(forward["has_more_after"])
        self.assertIsNone(forward["next_cursor"])
        self.assertEqual(1, backward["action_count"])

    def test_anchor_gets_bytes_before_large_predecessor(self):
        self.anchor["evidence_text"] = "锚"*3000
        self.anchor["evidence_text_hash"] = service._text_hash(self.anchor["evidence_text"])
        self.rows[19]["evidence_text"] = "前"*1500
        self.rows[19]["evidence_text_hash"] = service._text_hash(self.rows[19]["evidence_text"])
        result = self.read(self.issue())
        self.assertTrue(result["anchor_delivered"])
        self.assertIn(self.anchor["evidence_text"], [u["text"] for u in result["complete_units"]])
        self.assertNotIn(self.rows[18]["evidence_text"], [u["text"] for u in result["complete_units"]])
        self.assertEqual("window_truncated", result["blocked_directions"]["before"])
        self.assertEqual(200, result["previous_cursor"]["_host_identity"]["boundary_order"])
        self.assertLessEqual(result["consumed_bytes"], 12_000)

    def test_anchor_too_large_never_returns_only_neighbors(self):
        self.anchor["evidence_text"] = "长"*4001
        self.anchor["evidence_text_hash"] = service._text_hash(self.anchor["evidence_text"])
        with self.assertRaisesRegex(ValueError, "anchor_oversized_unit"):
            self.read(self.issue())

    def test_unknown_neighbor_blocks_its_side_without_skipping(self):
        self.rows[19]["source_unit_type"] = "unknown"
        result = self.read(self.issue())
        self.assertTrue(result["anchor_delivered"])
        self.assertEqual("unsupported_unit", result["blocked_directions"]["before"])
        self.assertIsNone(result["previous_cursor"])
        self.assertTrue(result["has_more_before"])
        self.assertIsNotNone(result["next_cursor"])
        self.assertEqual([r["evidence_text"] for r in self.rows[20:24]], [u["text"] for u in result["complete_units"]])

    def test_reverse_partial_window_uses_nearest_delivered_boundary(self):
        first = self.read(self.issue())
        for row in self.rows[:16]:
            row["evidence_text"] = "界"*1000
            row["evidence_text_hash"] = service._text_hash(row["evidence_text"])
        budget = service.ReadingBudget(max_total_bytes=6500, max_actions=12)
        result = self.read(first["previous_cursor"], budget)
        self.assertEqual([self.rows[14]["kb_chunk_id"], self.rows[15]["kb_chunk_id"]], [u["chunk_id"] for u in result["complete_units"]])
        self.assertEqual(140, result["previous_cursor"]["_host_identity"]["boundary_order"])
        self.assertEqual(6000, budget.consumed_bytes)
        self.assertEqual("window_truncated", result["status"])

    def test_cross_run_cursor_tamper_version_and_revoked_acl_rejected(self):
        cursor = self.issue()
        attacks = [dict(authorization_context=SimpleNamespace(kind="agent_run", session_id="s", persisted_run_id="other", attempt_id="a")),
                   dict(resolve_fn=lambda *a: _scope(parse="new")),
                   dict(resolve_fn=lambda *a: _scope(denied=("doc-1",)))]
        for change in attacks:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.read(cursor, **change)
        forged = copy.deepcopy(cursor); forged["_host_identity"]["boundary_order"] = 0
        with self.assertRaisesRegex(ValueError, "browse_cursor_identity_invalid"):
            self.read(forged)
        self.anchor["evidence_text"] += "篡改"
        with self.assertRaisesRegex(ValueError, "open_source_unit_invalid"):
            self.read(cursor)

    def test_unstructured_table_anchor_is_not_relabelled(self):
        self.anchor["source_unit_type"] = "table_row"
        cursor = self.issue()
        with self.assertRaises(ValueError):
            self.read(cursor, supported_source_types={"paragraph", "heading", "table_row"})

    def test_untrusted_projection_order_is_rejected(self):
        cursor = self.issue()
        def wrong(*args, **kwargs):
            return list(reversed(self.browse(*args, **kwargs)))
        with self.assertRaisesRegex(ValueError, "browse_projection_order_invalid"):
            self.read(cursor, browse_fn=wrong)

    def test_public_types_survive_compaction_without_changing_v15(self):
        cursor = self.issue()
        context = {"source_document_id": "doc-1", "document_title": "资料"}
        state = {"browse_cursors": [{**cursor, "_document_context": context}],
                 "open_descriptors": [{**self.exact, "_document_context": context}]}
        policy = controlled_contract_policy(COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION)
        public = controller._pending_public_read_refs(state, policy)
        self.assertEqual(["anchor_window", "exact_unit"], [r["read_kind"] for r in public])
        self.assertTrue(all(r["page_no"] == self.anchor["page_no"] and r["preview"] for r in public))
        self.assertTrue(all(r["complete_unit"] is False for r in public))
        self.assertNotIn("_host_identity", str(public))
        legacy = controller._public_read_descriptor(self.exact, controlled_contract_policy(COMPOSABLE_COMPLETION_LOOP_CONTRACT_VERSION))
        self.assertNotIn("read_kind", legacy)
        self.assertNotIn("preview", legacy)

    def test_existing_exact_open_still_opens_only_one_unit(self):
        self.issue()
        result = service.open_bound_units(object(), context=self.context, authorization_context=self.auth,
            descriptors=[self.exact], selected_open_refs=[self.exact["open_ref"]], budget=service.ReadingBudget(),
            authorization_binding_id=self.binding, resolve_fn=_resolver, fetch_fn=lambda *a: [self.anchor])
        self.assertEqual(1, result["returned_unit_count"])
        self.assertNotIn("next_cursor", result)

    def test_continuation_revalidates_actual_anchor_bytes_not_only_stored_hash(self):
        first = self.read(self.issue())
        self.anchor["evidence_text"] += "篡改但不更新数据库声明的hash"
        for key in ("previous_cursor", "next_cursor"):
            with self.subTest(direction=key), self.assertRaises(service.DocumentSourceReadingError):
                self.read(first[key])

    def test_neighbor_bad_table_structure_blocks_only_that_direction(self):
        self.rows[19]["source_unit_type"] = "table_row"
        result = self.read(self.issue(), supported_source_types={"paragraph", "table_row"})
        self.assertTrue(result["anchor_delivered"])
        self.assertEqual("structural_identity_invalid", result["blocked_directions"]["before"])
        self.assertIsNone(result["previous_cursor"])
        self.assertEqual(4, len(result["complete_units"]))


class V16NativeContractFixedTests(unittest.TestCase):
    """Entrypoint and finalization adapters, not just the reading helper."""
    def fixture(self):
        from backend.tests.unit.test_agent_composable_completion_loop import ComposableCompletionLoopFixedTests
        from app.services.agent_runtime_contracts import canonical_sha256
        from app.services.agent_controlled_excerpt_contract_service import controlled_contract_limits
        f = ComposableCompletionLoopFixedTests()
        f.setUp()
        f.policy = {**controlled_contract_policy(COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION), "delivery_mode_bound": False}
        f.contract.update(contract_version=COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION,
                          limits=controlled_contract_limits(COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION))
        f.invocation["frozen_target_json"].update(composable_qfo_contract=f.contract,
            composable_qfo_contract_hash=canonical_sha256(f.contract))
        f.prior[0]["contract_version"] = f.policy["tool_contract_version"]
        return f

    def test_v16_real_contract_entry_and_review_terminal_keep_parent_composable(self):
        f = self.fixture()
        _, _, policy = controller._contract(f.invocation)
        self.assertTrue(policy["anchored_reading"])
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的完整步骤。", "evidence_refs": ["unit:first"]}]})
        self.assertEqual("default-agent-controlled-excerpt-tool/v16", candidate["contract_version"])
        published = f.review(candidate, complete=True)
        self.assertEqual("published", published["publication_result"]["publication"]["status"])
        self.assertTrue(published["local_completion"])
        self.assertFalse(published["terminal"])

    def test_v16_stop_closes_local_task_and_host_model_budget_is_not_bypassed(self):
        f = self.fixture()
        with patch.object(controller, "_prior_results", return_value=f.prior):
            with self.assertRaisesRegex(controller.AgentControlledExcerptToolError, "local_model_budget_exhausted"):
                controller.assert_composable_local_model_round(object(), run_id="r", attempt_id="a",
                    frozen_target=f.invocation["frozen_target_json"], next_round=17)
        stopped = f.step({"action": "stop"})
        self.assertTrue(stopped["qfo_closed_for_parent_turn"])
        self.assertFalse(stopped["terminal"])

    def test_legacy_v16_review_rebuilds_issued_shape_not_new_default(self):
        from app.services.document_source_limited_explanation_service import build_isolated_review_context
        from app.services.agent_runtime_contracts import canonical_sha256
        f = self.fixture()
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的完整步骤。", "evidence_refs": ["unit:first"]}]})
        issued = candidate["reviewer_context"]
        old = build_isolated_review_context(context=f.contract["document_context"], question=issued["question"],
            candidate=issued["candidate"], read_units=candidate["_host_state"]["read_units"], revision_index=0,
            include_read_workset=True, tool_contract_version=f.policy["tool_contract_version"], segment_bound_refs=False)
        candidate["reviewer_context"] = old
        candidate["_host_state"]["pending_review_context"] = old
        candidate["_host_state_hash"] = canonical_sha256(candidate["_host_state"])
        result = f.review(candidate, complete=True)
        self.assertEqual("published", result["publication_result"]["publication"]["status"])

    def test_v16_pending_shape_marker_removed_or_unknown_cannot_silently_migrate(self):
        for marker in (None, "unknown-version"):
            f = self.fixture()
            candidate = f.step({"action": "explain", "explanation_segments": [
                {"text": "资料中的完整步骤。", "evidence_refs": ["unit:first"]}]})
            pending = candidate["_host_state"]["pending_review_context"]
            if marker is None:
                pending["review_contract"].pop("tool_shape_version")
            else:
                pending["review_contract"]["tool_shape_version"] = marker
            with self.subTest(marker=marker):
                rejected = f.review(candidate, complete=True)
                self.assertEqual("limited_explanation_review_context_drift", rejected["publication_result"]["retrieval_meta"]["failure_kind"])
                self.assertNotEqual("published", rejected["publication_result"]["publication"]["status"])
                self.assertEqual([], rejected["publication_result"]["publication"]["excerpts"])


class ReverseGatewayFixedTests(unittest.TestCase):
    def test_reverse_uses_exact_scope_nearest_order_then_full_identity_hydration(self):
        from app.services import document_retrieval_gateway as gateway
        exact = _scope().canonical_scopes[0]
        resolved = SimpleNamespace(_seal=gateway._RESOLVED_SCOPE_SEAL, canonical_scopes=(exact,), _historical_doc_ids=frozenset())
        with patch.object(gateway, "fetch_all", return_value=[
            {"kb_chunk_id": "a", "chunk_order": 190}, {"kb_chunk_id": "z", "chunk_order": 180},
        ]) as sql, patch.object(gateway, "fetch_evidence", return_value=[
            _row(chunk_id="a"), _row(chunk_id="z"),
        ]) as hydrate:
            rows = gateway.browse_canonical_children(object(), resolved_scope=resolved, exact_scope=exact,
                after_chunk_order=-1, before_chunk_order=200, limit=1000)
        self.assertEqual([180, 190], [r["chunk_order"] for r in rows])
        self.assertEqual(["z", "a"], [r["kb_chunk_id"] for r in rows])
        self.assertIn("ORDER BY chunk_order DESC", sql.call_args.args[1])
        self.assertEqual(("doc-1", "parse-1", "projection-1", 200, 9), sql.call_args.args[2])
        self.assertEqual(exact, hydrate.call_args.kwargs["exact_evidence_scope"])
        self.assertEqual(["z", "a"], hydrate.call_args.kwargs["exact_chunk_ids"])
        for before in (-1, True, "200"):
            with self.subTest(before=before), self.assertRaises(gateway.DocumentRetrievalGatewayError):
                gateway.browse_canonical_children(object(), resolved_scope=resolved, exact_scope=exact,
                    after_chunk_order=-1, before_chunk_order=before, limit=8)
        resolved._seal = object()
        with self.assertRaisesRegex(gateway.DocumentRetrievalGatewayError, "untrusted_resolved_scope"):
            gateway.browse_canonical_children(object(), resolved_scope=resolved, exact_scope=exact,
                after_chunk_order=-1, before_chunk_order=200, limit=8)


if __name__ == "__main__":
    unittest.main()
