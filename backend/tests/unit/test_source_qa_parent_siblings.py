"""Bounded parent-sibling delivery fixtures; no production database or model."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import time

from app.services import document_source_reading_service as reading
from app.services.source_qa_contract import freeze, validate_frozen, digest, PARENT_SIBLING_POLICY_V2, PARENT_SIBLING_POLICY_V3
from app.services.document_version_scope_service import CanonicalDocumentScope


def context():
    return {"source_document_id": "doc", "document_title": "Fixture", "parse_run_id": "parse",
            "retrieval_projection_id": "projection"}


def scope(*, projection="projection"):
    exact = CanonicalDocumentScope(doc_id="doc", active_parse_run_id="parse",
                                    active_projection_id=projection)
    return SimpleNamespace(canonical_scopes=(exact,), denied_requested_ids=(),
                           authorization_scope_hash="scope", authoritative_doc_title=lambda _id: "Fixture")


def row(order, *, parent="parent", text=None, bad_hash=False):
    text = text or f"Item {order}"
    return {"kb_chunk_id": f"child-{order}", "doc_id": "doc", "parse_run_id": "parse",
            "projection_id": "projection", "source_unit_id": f"unit-{order}", "page_no": 2,
            "paragraph_id": f"block:b{order}:window:0", "semantic_parent_id": parent,
            "child_order_in_parent": order, "evidence_text": text,
            "evidence_text_hash": "bad" if bad_hash else reading._text_hash(text),
            "source_unit_type": "paragraph", "source_ref": {}, "section_path_json": []}


def seed(order=2, *, parent="parent"):
    item = row(order, parent=parent)
    return {"doc_id": "doc", "parse_run_id": "parse", "projection_id": "projection",
            "chunk_id": item["kb_chunk_id"], "semantic_parent_id": parent,
            "child_order_in_parent": order, "source_type": "paragraph", "text": item["evidence_text"],
            "evidence_text_hash": item["evidence_text_hash"]}


class ParentSiblingReadingTests(unittest.TestCase):
    def test_source_qa_retrieve_issues_refs_only_for_reader_delivery(self):
        from app.services import source_qa_service as qa
        doc = {**context(), "source_document_title": "Fixture"}
        frozen = freeze(question="what", actor="u", session_id="s",
                        context={"documents": [doc]}, history=[], scope={})
        candidate = {"candidate_id": "hit", "chunk_id": "child-2", "doc_id": "doc",
                     "source_type": "paragraph", "parse_run_id": "parse", "projection_id": "projection"}
        base = {**seed(), "source_unit_id": "unit-2", "source_identity": {"id": "base"}}
        sibling = {**seed(1), "source_unit_id": "unit-1", "source_identity": {"id": "sibling"}}
        cm = MagicMock()
        cm.__enter__.return_value = object()
        patches = (
            patch.object(qa, "get_conn", return_value=cm),
            patch("app.services.document_retrieval_gateway._deadline_connection", side_effect=lambda c, b: c),
            patch("app.services.agent_controlled_excerpt_tool_service._explicit_source_pages", return_value=[]),
            patch("app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs", return_value=({}, {})),
            patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates", return_value=([candidate], {"retrieval_status": "complete"})),
            patch.object(qa, "admit_objects", return_value=[candidate]),
            patch("app.services.document_source_reading_service.revalidate_query_candidates_before_model", return_value=[candidate]),
            patch("app.services.document_source_reading_service.prepare_small_document_query_read", return_value=None),
            patch("app.services.document_source_reading_service.prepare_query_read", return_value={"citeable_units": [base], "navigation_contexts": [{"preview": "NOT EVIDENCE"}]}),
            patch("app.services.document_source_reading_service.read_bound_parent_siblings", return_value={"citeable_units": [sibling], "unread_siblings": [], "action_count": 2, "consumed_bytes": 20}),
        )
        from contextlib import ExitStack
        with ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            units, trace = qa.retrieve(frozen, "what", reading.ReadingBudget(),
                                       time.monotonic() + 10, lambda: None)
            self.assertEqual([u["chunk_id"] for u in units], ["child-2", "child-1"])
            self.assertNotIn("NOT EVIDENCE", str(units))
            self.assertEqual(trace["reads"][-1]["unread_siblings"], [])
            mocks[-1].assert_called_once()
            self.assertEqual(mocks[-1].call_args.kwargs["reserve_actions"], 0)
            self.assertEqual(mocks[-1].call_args.kwargs["budget"].max_actions, 2)
            self.assertEqual(mocks[-1].call_args.kwargs["max_delivered_per_parent"], 6)
            old = {k: v for k, v in frozen.items() if k not in {"hash", "parent_sibling_policy"}}
            old["hash"] = digest(old)
            mocks[-1].reset_mock()
            old_units, _ = qa.retrieve(old, "what", reading.ReadingBudget(),
                                       time.monotonic() + 10, lambda: None)
            self.assertEqual([u["chunk_id"] for u in old_units], ["child-2"])
            mocks[-1].assert_not_called()

    def test_only_new_frozen_requests_enable_sibling_delivery(self):
        frozen = freeze(question="q", actor="u", session_id="s", context={}, history=[], scope={})
        self.assertEqual(frozen["parent_sibling_policy"], PARENT_SIBLING_POLICY_V3)
        validate_frozen(frozen)
        v2 = {**{k: v for k, v in frozen.items() if k != "hash"}, "parent_sibling_policy": PARENT_SIBLING_POLICY_V2}
        validate_frozen({**v2, "hash": digest(v2)})
        old = {k: v for k, v in frozen.items() if k not in {"hash", "parent_sibling_policy"}}
        old["hash"] = digest(old)
        validate_frozen(old)
        self.assertNotIn("parent_sibling_policy", old)
        invalid = {**old, "parent_sibling_policy": "unknown"}
        invalid["hash"] = digest({k: v for k, v in invalid.items() if k != "hash"})
        with self.assertRaises(ValueError):
            validate_frozen(invalid)
        legacy = {**frozen, "version": "source-qa/v1"}
        legacy.pop("answer_fidelity_policy")
        legacy["hash"] = digest({k: v for k, v in legacy.items() if k != "hash"})
        with self.assertRaises(ValueError):
            validate_frozen(legacy)

    def call(self, rows, *, seeds=None, budget=None, omitted_parent_ids=(), resolver=None, **policy):
        # The old pre-rank parent expansion is intentionally absent from the reader API.
        del omitted_parent_ids
        by_id = {r["kb_chunk_id"]: r for r in rows}
        return reading.read_bound_parent_siblings(
            None, context=context(), authorization_context=SimpleNamespace(session_id="session"),
            seeds=seeds or [seed()], budget=budget or reading.ReadingBudget(),
            check_execution=lambda: None,
            resolve_fn=lambda *_: (resolver or scope()),
            list_fn=lambda _conn, _exact, parent: [
                {"kb_chunk_id": r["kb_chunk_id"], "child_order_in_parent": r["child_order_in_parent"]}
                for r in rows if r["semantic_parent_id"] == parent],
            fetch_fn=lambda _conn, _resolved, _exact, ids: [by_id[i] for i in ids if i in by_id],
            **policy,
        )

    def test_nearest_first_parent_limits_and_lookup_reserve(self):
        rows = [row(i) for i in range(30)]
        budget = reading.ReadingBudget(max_actions=3)
        result = self.call(rows, seeds=[seed(25)], budget=budget,
                           max_delivered_per_parent=6, max_bytes_per_parent=6000,
                           reserve_actions=1, reserve_bytes=4096, skip_invalid_parents=True)
        self.assertEqual([u["chunk_id"] for u in result["citeable_units"]],
                         ["child-24", "child-26", "child-23", "child-27", "child-22", "child-28"])
        self.assertLessEqual(budget.action_count, 2)
        self.assertGreaterEqual(budget.remaining_bytes, 4096)
        self.assertEqual(len(result["unread_siblings"]), 23)

    def test_v3_siblings_spend_bytes_not_the_turns_reading_actions(self):
        # The turn's query reads already used all three actions; the anchor's
        # own section must still be delivered (罗红霉素【有效期】 next to 执行标准).
        rows = [row(i) for i in range(5)]
        budget = reading.ReadingBudget(max_actions=3)
        budget.action_count = 3
        result = self.call(rows, seeds=[seed(2)], budget=budget,
                           max_delivered_per_parent=6, max_bytes_per_parent=6000,
                           reserve_actions=0, reserve_bytes=4096, skip_invalid_parents=True,
                           charge_actions=False)
        self.assertEqual([u["chunk_id"] for u in result["citeable_units"]],
                         ["child-1", "child-3", "child-0", "child-4"])
        self.assertEqual(budget.action_count, 3)
        self.assertEqual(result["unread_siblings"], [])
        charged = self.call(rows, seeds=[seed(2)], budget=reading.ReadingBudget(max_actions=3, action_count=3),
                            max_delivered_per_parent=6, max_bytes_per_parent=6000,
                            reserve_actions=0, reserve_bytes=4096, skip_invalid_parents=True)
        self.assertEqual(charged["citeable_units"], [])
        self.assertEqual(len(charged["unread_siblings"]), 4)

    def test_invalid_parent_downgrades_and_other_parent_delivers(self):
        rows = [row(1), {**row(3), "child_order_in_parent": 1}, row(2),
                row(10, parent="other"), row(11, parent="other")]
        result = self.call(rows, seeds=[seed(2), seed(10, parent="other")],
                           max_delivered_per_parent=6, max_bytes_per_parent=6000,
                           reserve_actions=1, reserve_bytes=4096, skip_invalid_parents=True)
        self.assertEqual([u["chunk_id"] for u in result["citeable_units"]], ["child-11"])
        self.assertTrue(any(u["reason"] == "parent_sibling_members_invalid" for u in result["unread_siblings"]))
        self.assertFalse(any(u["chunk_id"] in {"child-2", "child-10"} for u in result["unread_siblings"]))
        missing = self.call([], seeds=[seed()], max_delivered_per_parent=6,
                            max_bytes_per_parent=6000, reserve_actions=1,
                            reserve_bytes=4096, skip_invalid_parents=True)
        self.assertEqual(missing["unread_siblings"][0]["chunk_id"], None)

    def test_scope_change_remains_fail_closed_under_new_policy(self):
        with self.assertRaises(reading.DocumentSourceReadingError):
            self.call([row(1), row(2)], resolver=scope(projection="changed"),
                      max_delivered_per_parent=6, max_bytes_per_parent=6000,
                      reserve_actions=1, reserve_bytes=4096, skip_invalid_parents=True)

    def test_delivers_only_opened_siblings_with_original_identity(self):
        rows = [row(i) for i in range(5)]
        result = self.call(rows, omitted_parent_ids=("parent",))
        self.assertEqual([u["chunk_id"] for u in result["citeable_units"]],
                         ["child-0", "child-1", "child-3", "child-4"])
        self.assertTrue(all(u["evidence_text_hash"] == reading._text_hash(u["text"])
                            for u in result["citeable_units"]))
        self.assertEqual(result["unread_siblings"], [])
        self.assertEqual(result["action_count"], 1)
        self.assertEqual(result["consumed_bytes"], sum(len(u["text"].encode()) for u in result["citeable_units"]))

    def test_budget_keeps_ranked_parent_first_and_names_unread(self):
        rows = [row(i) for i in range(5)] + [row(i, parent="other", text=f"Other {i}") for i in range(10, 13)]
        budget = reading.ReadingBudget(max_total_bytes=18, max_actions=1)
        result = self.call(rows, seeds=[seed(2), seed(11, parent="other")], budget=budget)
        self.assertEqual([u["chunk_id"] for u in result["citeable_units"]], ["child-0", "child-1", "child-3"])
        self.assertEqual({u["chunk_id"] for u in result["unread_siblings"]}, {"child-4", "child-10", "child-12"})
        self.assertEqual(budget.action_count, 1)

    def test_invalid_child_is_not_evidence_and_wrong_version_fails_closed(self):
        result = self.call([row(1, bad_hash=True), row(2)])
        self.assertEqual(result["citeable_units"], [])
        self.assertEqual(result["unread_siblings"][0]["chunk_id"], "child-1")
        with self.assertRaises(reading.DocumentSourceReadingError):
            self.call([row(1), row(2)], resolver=scope(projection="changed"))

    def test_duplicate_member_order_fails_closed_and_cancel_keeps_consumption(self):
        with self.assertRaisesRegex(ValueError, "parent_sibling_members_invalid"):
            self.call([row(1), {**row(3), "child_order_in_parent": 1}, row(2)])
        budget = reading.ReadingBudget()
        checks = 0
        def interrupted():
            nonlocal checks
            checks += 1
            if checks == 5:
                raise ValueError("cancelled")
        rows = [row(i) for i in range(3)]
        by_id = {r["kb_chunk_id"]: r for r in rows}
        with self.assertRaisesRegex(ValueError, "cancelled"):
            reading.read_bound_parent_siblings(None, context=context(),
                authorization_context=SimpleNamespace(session_id="session"),
                seeds=[seed(2)], budget=budget, check_execution=interrupted,
                resolve_fn=lambda *_: scope(),
                list_fn=lambda *_: [{"kb_chunk_id": r["kb_chunk_id"],
                                      "child_order_in_parent": r["child_order_in_parent"]} for r in rows],
                fetch_fn=lambda _conn, _resolved, _exact, ids: [by_id[i] for i in ids])
        self.assertEqual(budget.action_count, 1)
        self.assertEqual(budget.consumed_bytes, len(rows[0]["evidence_text"].encode()))

    def test_parent_navigation_text_is_never_promoted(self):
        result = self.call([row(2)], seeds=[{**seed(), "parent_context": {
            "text": "UNVERIFIED NAVIGATION", "context_is_evidence": False}}])
        self.assertEqual(result["citeable_units"], [])
        self.assertNotIn("UNVERIFIED NAVIGATION", str(result))


if __name__ == "__main__":
    unittest.main()
