"""Deep retrieval (enhanced default agent) figure text, offline.

Fixed fixture evidence through the real reader/publication/display validators.
No extractor, embedder, generator or database is used.
"""
import copy
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services import agent_controlled_excerpt_contract_service as contracts
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import chat_evidence_display_service as display
from app.services.document_source_public_view import FIGURE_NOTICE, publication_view
from app.services import document_evidence_status_service as status
from app.services import document_retrieval_gateway as gateway
from app.services import document_source_limited_explanation_service as limited
from app.services import document_source_quote_publication_service as quote
from app.services import document_source_reading_service as reading
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_structure_contract import FIGURE_TEXT_POLICY
from app.services.document_version_scope_service import CanonicalDocumentScope
from backend.tests.unit.test_source_qa_figure_text import build, fixture

MEDICAL_V2 = {
    "schema_version": "medical-document-evidence-contract/v2",
    "supported_source_types": ["paragraph", "heading", "table_row"],
    "table_context_schema_version": "document-table-row-context/v1",
    "source_explicit_dosage": True,
    "patient_specific_decisions": False,
    "patient_applicability": "not_evaluated",
}
EXACT = CanonicalDocumentScope(doc_id="doc-1", active_parse_run_id="prun-1", active_projection_id="drp-fixed")


def _document(ir, *, policy=True, doc_id="doc-1", file_id="file-1"):
    doc = {
        "context_type": "document_source_qa", "source_owner_type": "library_document",
        "library_file_id": file_id, "source_file_id": file_id, "document_id": doc_id,
        "document_title": "图文资料.pdf", "source_title": "图文资料.pdf", "source_document_id": doc_id,
        "parse_run_id": "prun-1" if doc_id == "doc-1" else "parse-" + doc_id,
        "retrieval_projection_id": "drp-fixed" if doc_id == "doc-1" else "projection-" + doc_id,
        "source_file_sha256": ir["source_file_sha256"], "document_ir_hash": ir["ir_hash"],
    }
    return {**doc, "figure_text_policy": FIGURE_TEXT_POLICY} if policy else doc


def _single_context(ir, *, policy=True):
    context = quote.bind_controlled_excerpt_publication(_document(ir, policy=policy))
    context["medical_evidence_contract"] = dict(MEDICAL_V2)
    return context


def _scope_context(ir, *, policy=True):
    context = quote.bind_controlled_excerpt_publication({
        "context_type": quote.SCOPE_CONTEXT_TYPE, "scope_kind": "explicit_comparison",
        "documents": [_document(ir, policy=policy), _document(ir, policy=policy, doc_id="doc-2", file_id="file-2")],
        "document_count": 2, "collection_ids": [],
    })
    context["medical_evidence_contract"] = dict(MEDICAL_V2)
    return context


def figure_setup():
    """Gateway-hydrated figure text row and the reader's unit built from it."""
    ir = fixture()
    projection = build(ir, FIGURE_TEXT_POLICY)
    chunk = next(c for c in projection["chunks"] if c["chunk_kind"] == "figure_node")
    row = copy.deepcopy(chunk)
    row.update(kb_chunk_id=row["chunk_id"], source_unit_type="figure", source_identity={})
    row["structural_ref"] = gateway._trusted_structural_ref(row)
    rows = [row]
    with patch.object(gateway, "load_document_ir_view", return_value={"source_document_id": "doc-1", "document_ir": ir}), \
            patch.object(gateway, "fetch_all", return_value=[]):
        gateway._hydrate_structural_refs(None, rows)
    context = _single_context(ir)
    unit = reading._candidate_from_row(context=context, exact=EXACT, row=rows[0], unit_ref="unit-figure-1")
    return SimpleNamespace(ir=ir, projection=projection, chunk=chunk, row=rows[0], context=context, unit=unit)


QUESTION = "超高危人群的危险因素有哪些"
FRONTEND_FIXTURE = Path(__file__).parents[1] / "fixtures/chat_figure_text_publication.json"


def figure_explanation(f):
    """One reviewed explanation citing the figure text unit (supplied verdict, not semantic Gold)."""
    unit = f.unit
    candidate = limited.build_explanation_candidate(question=QUESTION, segments=[{
        "text": "图中文字列出的高危危险因素包括糖尿病和高血压。", "evidence_refs": [unit["candidate_id"]]}],
        read_units=[unit])
    review_context = limited.build_isolated_review_context(context=f.context, question=QUESTION,
        candidate=candidate, read_units=[unit], revision_index=0, include_read_workset=True,
        tool_contract_version="default-agent-controlled-excerpt-tool/v19")
    review = {"candidate_hash": review_context["candidate_hash"], "evidence_hash": review_context["evidence_hash"],
              "support_assessment": "complete", "task_completeness": "complete",
              "applicability_boundary": "within_source_scope", "segment_reviews": [{
                  "segment_id": "segment-1", "verdict": "supported", "evidence_refs": [unit["candidate_id"]]}]}
    result = limited.build_limited_explanation_result(context=f.context, candidate=candidate, review=review,
        selected_candidates=[unit], candidate_count=1, reading_trace={}, review_context=review_context)
    return candidate, review_context, result


def organize(f, publication, page_order_index=5):
    chunk = {**f.chunk, "file_id": "file-1", "page_order_index": page_order_index}
    projection = {"_chunks": {chunk["chunk_id"]: chunk}, "_parents": {}}
    return chunk, display.organize_publication(
        publication, "m1", {display.document_key(publication["document"]): (projection, f.ir)})


class NewContractCarriesPolicyPerDocumentTests(unittest.TestCase):
    """Step 1: only new contracts, only on each document context."""

    def _settings(self):
        return SimpleNamespace(document_source_quote_experiment_enabled=True,
                               document_source_quote_retrieval_strategy="lexical_only",
                               document_source_quote_semantic_external_authorized=False,
                               document_source_quote_resource_policy="standard")

    def _fetch_one(self, conn, sql, params=()):
        if "FOR UPDATE" in sql:
            return {"session_id": "s", "user_id": "u", "runtime_kind": "pi_v1"}
        if "EXISTS" in sql:
            return {"used": False}
        if sql.lstrip().startswith("UPDATE"):
            return {"session_id": "s"}
        return {"session_id": "s", "user_id": "u", "runtime_kind": "pi_v1",
                "controlled_publication_contract_json": None, "controlled_publication_contract_hash": None,
                "controlled_publication_enrolled_at": None}

    def _resolve(self, conn, *, file_id, bind_controlled_excerpt_experiment, **kwargs):
        doc = _document(fixture(), policy=False, doc_id="doc" + file_id[-1], file_id=file_id)
        return quote.bind_controlled_excerpt_publication(doc) if bind_controlled_excerpt_experiment else doc

    def _contracts(self):
        with patch.object(contracts, "get_settings", return_value=self._settings()), \
                patch.object(contracts, "fetch_one", side_effect=self._fetch_one), \
                patch.object(contracts, "resolve_library_document_chat_context", side_effect=self._resolve):
            single = contracts.enroll_controlled_publication_contract(
                object(), chat_session_id="s", actor_user_id="u", file_id="file1", is_admin=False)
            scope = contracts.enroll_controlled_publication_scope_contract(
                object(), chat_session_id="s", actor_user_id="u", is_admin=False,
                scope_kind="explicit_comparison", file_ids=["file1", "file2"])
        with patch.object(contracts, "composable_qfo_runtime_available", return_value=True), \
                patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc1", "doc2"]), \
                patch.object(contracts, "fetch_all", return_value=[{"doc_id": "doc1", "file_id": "file1"},
                                                                    {"doc_id": "doc2", "file_id": "file2"}]), \
                patch.object(contracts, "resolve_library_document_chat_contexts", side_effect=lambda conn, file_ids, **kw: {
                    file_id: self._resolve(conn, file_id=file_id, bind_controlled_excerpt_experiment=False)
                    for file_id in file_ids}), \
                patch.object(contracts, "get_settings", return_value=self._settings()):
            kb = contracts.build_composable_qfo_contract(
                object(), chat_session_id="s", actor_user_id="u", is_admin=False, kb_scope={})
        return single, scope, kb

    def test_each_new_document_context_carries_the_policy_and_medical_contract_is_untouched(self):
        single, scope, kb = self._contracts()
        self.assertEqual(FIGURE_TEXT_POLICY, single["document_context"]["figure_text_policy"])
        for contract in (scope, kb):
            context = contract["document_context"]
            self.assertNotIn("figure_text_policy", context)
            self.assertEqual([FIGURE_TEXT_POLICY] * 2, [d["figure_text_policy"] for d in context["documents"]])
            # Reading/commit see the grant on every projected member.
            self.assertTrue(all(d["figure_text_policy"] == FIGURE_TEXT_POLICY
                                for d in quote.controlled_scope_documents(context)))
        for contract in (single, scope, kb):
            self.assertEqual(MEDICAL_V2, contract["document_context"]["medical_evidence_contract"])
            self.assertEqual("bound", quote.controlled_excerpt_binding_state(contract["document_context"]))
            self.assertEqual({"paragraph", "heading", "table_row", "figure_text"}, tool._supported_source_types(
                contracts.controlled_contract_policy(contract["contract_version"]),
                quote.controlled_scope_documents(contract["document_context"])[0]))

    def test_frozen_contract_without_policy_keeps_its_hash_and_old_behavior(self):
        single, scope, _ = self._contracts()
        for contract in (single, scope):
            old = copy.deepcopy(contract)
            context = old["document_context"]
            for doc in [context, *context.get("documents", [])]:
                doc.pop("figure_text_policy", None)
            stored_hash = canonical_sha256(old)
            self.assertEqual(old, contracts._validate_contract(copy.deepcopy(old), stored_hash))
            # The new contract is a different frozen object; the old one is not rewritten.
            self.assertNotEqual(canonical_sha256(contract), stored_hash)
            member = quote.controlled_scope_documents(context)[0]
            self.assertEqual({"paragraph", "heading", "table_row"}, tool._supported_source_types(
                contracts.controlled_contract_policy(old["contract_version"]), member))


class ToolGrantsFigureTextPerDocumentTests(unittest.TestCase):
    """Step 2: allowed set and retrieval switch follow the document context."""

    def test_find_helpers_grant_figure_text_only_to_documents_with_the_policy(self):
        ir = fixture()
        granted, plain = _document(ir), _document(ir, policy=False, doc_id="doc-2", file_id="file-2")
        seen = {}

        def find(conn, *, context, supported_source_types, **kwargs):
            seen[context["source_document_id"]] = set(supported_source_types)
            return {"status": "no_match", "matches": []}

        with patch.object(tool, "find_bound_units", side_effect=find):
            tool._find_comparison_units(object(), contexts=[granted, plain], authorization_context=object(),
                keyword="糖尿病", budget=tool.ReadingBudget(max_total_bytes=4096, max_actions=4),
                session_binding_id=None, supported_source_types={"paragraph", "heading", "table_row"},
                ranking_query="糖尿病", exclude_chunk_ids=[])
        self.assertEqual({"paragraph", "heading", "table_row", "figure_text"}, seen["doc-1"])
        self.assertEqual({"paragraph", "heading", "table_row"}, seen["doc-2"])

    def _query(self, policy):
        from backend.tests.unit import test_deep_retrieval_query_step as steps
        original = steps.query_fixture
        captured = {}

        def with_policy(n, service=tool, *, measurement=False):
            base, context, units, invocation, resolved = original(n, service, measurement=measurement)
            if policy:
                context = quote.bind_controlled_excerpt_publication({**context, "documents": [
                    {**d, "figure_text_policy": FIGURE_TEXT_POLICY} for d in context["documents"]]})
                contract = invocation["frozen_target_json"]["composable_qfo_contract"]
                contract["document_context"] = context
                invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(contract)
            captured["units"] = units
            return base, context, units, invocation, resolved

        def observe(stack, service, invocation):
            captured["retrieve"] = stack.enter_context(patch(
                "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
                return_value=(captured["units"], {"retrieval_status": "complete"})))
            captured["read"] = stack.enter_context(patch.object(
                service, "prepare_query_read", return_value={"status": "ok", "citeable_units": captured["units"]}))

        with patch.object(steps, "query_fixture", side_effect=with_policy):
            steps.replay_query(2, observer=observe)
        return captured

    def test_query_retrieval_switch_and_reader_types_follow_the_policy(self):
        granted = self._query(True)
        self.assertIs(True, granted["retrieve"].call_args.kwargs.get("allow_figure_text"))
        self.assertIn("figure_text", granted["read"].call_args.kwargs["supported_source_types"])
        plain = self._query(False)
        self.assertNotIn("allow_figure_text", plain["retrieve"].call_args.kwargs)
        self.assertNotIn("figure_text", plain["read"].call_args.kwargs["supported_source_types"])


class ReaderCommitRevalidationTests(unittest.TestCase):
    """Step 3: commit-time exact re-read accepts figure text only with the policy."""

    def _revalidate(self, context, excerpts, statuses, row):
        with patch.object(reading, "_resolve_bound_canonical_scope", return_value=(object(), EXACT)), \
                patch.object(reading, "_load_rows_by_chunk_ids", return_value={row["kb_chunk_id"]: row}):
            reading.revalidate_publication_excerpts(object(), context=context, authorization_context=object(),
                excerpts=excerpts, evidence_status_by_source_ref=statuses)

    def test_figure_text_is_reread_with_structure_and_status_only_when_granted(self):
        f = figure_setup()
        excerpt = quote._validate_full_unit(f.context, f.unit)
        statuses = {excerpt["source_ref"]: excerpt.pop("evidence_recognition")}
        self.assertEqual(f.unit["structural_ref"], excerpt["structural_ref"])
        self._revalidate(f.context, [excerpt], statuses, f.row)
        changed = copy.deepcopy(statuses)
        next(iter(changed.values()))["human_review"] = "verified"
        with self.assertRaisesRegex(reading.DocumentSourceReadingError, "commit_source_unit_changed"):
            self._revalidate(f.context, [excerpt], changed, f.row)
        without = {k: v for k, v in f.context.items() if k != "figure_text_policy"}
        with self.assertRaisesRegex(reading.DocumentSourceReadingError, "commit_source_unit_changed"):
            self._revalidate(without, [excerpt], statuses, f.row)
        tampered = copy.deepcopy(f.row)
        tampered["structural_ref"]["node_id"] = "other"
        with self.assertRaises(reading.DocumentSourceReadingError):
            self._revalidate(f.context, [excerpt], statuses, tampered)


class PublicationFigureTextTests(unittest.TestCase):
    """Step 4: full-unit validation, structural identity and notice."""

    def test_full_unit_accepts_figure_text_only_when_the_owning_document_is_granted(self):
        f = figure_setup()
        excerpt = quote._validate_full_unit(f.context, f.unit)
        self.assertEqual("figure_text", excerpt["source_type"])
        self.assertEqual(f.unit["structural_ref"], excerpt["structural_ref"])
        self.assertEqual(f.unit["evidence_recognition"], excerpt["evidence_recognition"])
        # Relabelling figure text as prose cannot shed its recognition status.
        relabelled = copy.deepcopy(f.unit); relabelled["source_type"] = "paragraph"
        with self.assertRaises(ValueError):
            quote._validate_full_unit(f.context, relabelled)
        for context in (_single_context(f.ir, policy=False),
                        {k: v for k, v in f.context.items() if k != "medical_evidence_contract"}):
            with self.assertRaisesRegex(ValueError, "document_source_excerpt_unit_invalid"):
                quote._validate_full_unit(context, f.unit)
        for change in ("node", "review", "binding"):
            unit = copy.deepcopy(f.unit)
            if change == "node":
                unit["structural_ref"]["node_id"] = "other"
                unit["source_identity"]["structural_ref"]["node_id"] = "other"
            if change == "review":
                unit["evidence_recognition"]["human_review"] = "verified"
            if change == "binding":
                unit["structural_ref"]["source_boundary_receipt"]["human_review"] = "reviewed"
                unit["source_identity"]["structural_ref"] = unit["structural_ref"]
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "document_source_excerpt_unit_invalid"):
                quote._validate_full_unit(f.context, unit)

    def test_excerpt_publication_keeps_structure_and_states_the_figure_text_notice(self):
        f = figure_setup()
        for multi in (False, True):
            with self.subTest(multi=multi):
                context = _scope_context(f.ir) if multi else f.context
                publication = quote._publication(context=context, status="published",
                    excerpts=[quote._validate_full_unit(context, f.unit)])
                self.assertEqual(
                    "document-source-excerpt-publication/v" + ("13" if multi else "12"), publication["schema_version"]
                )
                self.assertIn("引用 1：" + FIGURE_NOTICE, publication["body_markdown"])
                self.assertEqual(f.unit["structural_ref"], publication["sources"][0]["structural_ref"])
                self.assertEqual(f.unit["evidence_recognition"],
                                 publication["evidence_status_by_source_ref"][publication["excerpts"][0]["source_ref"]])
                quote._validate_publication(json.loads(json.dumps(publication, sort_keys=True)), context=context)
                without = _scope_context(f.ir, policy=False) if multi else _single_context(f.ir, policy=False)
                with self.assertRaises(ValueError):
                    quote._validate_publication(publication, context=without)
                tampered = copy.deepcopy(publication)
                next(iter(tampered["evidence_status_by_source_ref"].values()))["text_only"] = False
                with self.assertRaises(ValueError):
                    quote._validate_publication(tampered, context=context)

    def test_commit_hands_each_document_its_own_policy(self):
        f = figure_setup()
        for multi in (False, True):
            with self.subTest(multi=multi):
                context = _scope_context(f.ir) if multi else f.context
                publication = quote._publication(context=context, status="published",
                    excerpts=[quote._validate_full_unit(context, f.unit)])
                result = quote._result(publication=publication, retrieval_status="complete", failure_kind=None,
                    candidate_count=1, selected_count=1, reading_trace={
                        "contract_version": "document-source-reading-trace/v1", "actions": [],
                        "total_text_bytes": 0, "model_call_count": 0, "model_call_limit": quote.MAX_MODEL_CALLS,
                        "input_token_estimate": 0, "model_input_token_limit": quote.MAX_MODEL_INPUT_TOKENS,
                        "model_call_budget_exhausted": False, "model_input_budget_exhausted": False,
                        "prompt_tokens": 0, "completion_tokens": 0})
                with patch("app.services.document_source_reading_service.revalidate_publication_excerpts") as reader:
                    accepted = quote.revalidate_controlled_excerpt_sources_for_commit(
                        object(), result, context=context, authorization_context=object())
                self.assertEqual("published", accepted["publication"]["status"])
                child = reader.call_args.kwargs["context"]
                self.assertEqual(FIGURE_TEXT_POLICY, child["figure_text_policy"])
                self.assertEqual(MEDICAL_V2, child["medical_evidence_contract"])
                self.assertEqual(publication["evidence_status_by_source_ref"],
                                 reader.call_args.kwargs["evidence_status_by_source_ref"])


class LimitedExplanationFigureTextTests(unittest.TestCase):
    """Step 5: the reviewed explanation path admits and publishes figure text."""

    def test_reviewed_explanation_cites_figure_text_with_notice(self):
        f = figure_setup()
        unit = f.unit
        candidate, review_context, result = figure_explanation(f)
        view = review_context["evidence_model_view"]["units"][0]
        self.assertEqual(FIGURE_NOTICE, view["figure_text"]["notice"])
        publication = result["publication"]
        self.assertEqual("document-source-limited-explanation-publication/v14", publication["schema_version"])
        self.assertTrue(
            publication["body_markdown"].endswith(
                status.recognition_note(
                    publication["evidence_status_by_source_ref"], publication["excerpts"], neutral=True
                )
            )
        )
        self.assertIn("引用 1：" + FIGURE_NOTICE, publication["body_markdown"])
        self.assertEqual(unit["structural_ref"], publication["excerpts"][0]["structural_ref"])
        limited.validate_limited_explanation_publication(publication, context=f.context)
        from app.services.chat_message_adapter import _controlled_excerpt_from_artifact
        self.assertEqual(
            publication_view(publication),
            _controlled_excerpt_from_artifact({"controlled_excerpt_publication": publication}),
        )
        self.assertEqual("published", quote.validate_controlled_excerpt_result_for_commit(
            result, context=f.context)["publication"]["status"])
        with self.assertRaises(ValueError):
            limited.build_isolated_review_context(context=_single_context(f.ir, policy=False), question=QUESTION,
                candidate=candidate, read_units=[unit], revision_index=0, include_read_workset=True,
                tool_contract_version="default-agent-controlled-excerpt-tool/v19")


class DisplayFigureTextTests(unittest.TestCase):
    """Step 6: organized display keeps figure text in reading order."""

    def test_figure_text_is_organized_with_or_without_block_order(self):
        f = figure_setup()
        publication = quote._publication(context=f.context, status="published",
            excerpts=[quote._validate_full_unit(f.context, f.unit)])
        for page_order_index, expected in ((5, 5), (None, 1 << 30)):
            with self.subTest(page_order_index=page_order_index):
                chunk, organized = organize(f, publication, page_order_index)
                group = organized["groups"][0]
                self.assertEqual("unit", group["kind"])
                self.assertEqual("相关原文", group["label"])
                self.assertEqual([7, expected, chunk["chunk_order"], 1], group["items"][0]["position"])

    def test_two_nodes_of_one_figure_are_not_merged_into_unconfirmed_fallback(self):
        first = {"page_no": 7, "page_order_index": 5, "chunk_order": 15, "window_index": 1,
                 "source_ref": {"unit_kind": "figure_node_text"}}
        second = {**first, "chunk_order": 16}
        self.assertLess(display._position(first), display._position(second))
        with self.assertRaisesRegex(ValueError, "reading_order_missing"):
            display._position({**first, "chunk_order": None})

    def test_frontend_fixture_is_the_current_backend_publication_and_display(self):
        # frontend/src/lib/evidence-recognition.test.ts replays this exact Host output.
        f = figure_setup()
        publication = figure_explanation(f)[2]["publication"]
        expected = {
            "message_id": "m1",
            "publication": publication_view(publication),
            "display": organize(f, publication)[1],
        }
        self.assertEqual(expected, json.loads(FRONTEND_FIXTURE.read_text()))


if __name__ == "__main__":
    unittest.main()
