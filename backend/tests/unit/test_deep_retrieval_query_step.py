"""Synthetic authorized scope replay through the composable Query domain path.

Retrieval/DB authority is fixed evidence, not live ACL or model validation.
The result builders, availability pin checks, budgets and review reserve are real.
"""
import copy
import hashlib
import json
import unittest
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.agent_controlled_excerpt_contract_service import (
    COMPOSABLE_DELIVERY_CONTRACT_VERSION as VERSION,
    controlled_contract_limits, controlled_contract_policy,
)
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_quote_publication_service import bind_controlled_excerpt_publication
from app.services.document_version_scope_service import CanonicalDocumentScope
from tests.unit import test_agent_controlled_excerpt_native_service as fixtures


def result_bytes(result):
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def receipt_bytes(result):
    # The actual gateway receipt projection/schema, with fixed identity/time.
    # Live executor timing and generated receipt_id are explicitly not fixed.
    from app.services.agent_tool_gateway_service import _receipt_payload
    return result_bytes(_receipt_payload({
        "receipt_id": "tool_receipt_synthetic", "invocation_id": "019a0000-0000-7000-8000-000000000001",
        "tool_name": "document_source_quote", "args_hash": "a" * 64, "status": "succeeded",
        "replay_policy": "safe", "effect_committed": True, "termination_eligible": False,
        "result_json": result, "created_at": datetime(2026, 10, 10, tzinfo=timezone.utc),
    }))


def query_fixture(n, service=tool, *, measurement=False):
    base = fixtures.NativeControlledExcerptFixedEvidenceTests()
    base.setUp()
    # Match persisted identity widths, without copying any real document.
    docs = [{**base.context, "source_document_id": str(uuid5(NAMESPACE_URL, f"doc-{i}")),
             "document_title": f"公开合成检索资料{i+1:03d}.pdf",
             "parse_run_id": str(uuid5(NAMESPACE_URL, f"parse-{i}")),
             "source_file_id": str(uuid5(NAMESPACE_URL, f"file-{i}")),
             "retrieval_projection_id": str(uuid5(NAMESPACE_URL, f"projection-{i}"))} for i in range(n)]
    docs[0] = base.context
    context = bind_controlled_excerpt_publication({
        "context_type": "controlled_document_scope_qa", "scope_kind": "knowledge_base", "documents": docs,
        "controlled_retrieval_policy": {"schema_version": "controlled-document-retrieval-policy/v1",
                                        "strategy": "lexical_only", "semantic_external_authorized": False},
    })
    context["delivery_requirement"] = {"mode": "explanation", "target_document_ids": [], "needs_clarification": False}
    units = []
    for i in range(5):
        unit = copy.deepcopy(base.unit)
        unit.update(chunk_id=f"chunk-{i+1}", child_id=f"chunk-{i+1}", candidate_id=f"query-{i+1}")
        unit["child_identity"]["child_id"] = unit["chunk_id"]
        units.append(unit)
    contract = {**base.contract, "contract_version": VERSION, "mode": controlled_contract_policy(VERSION)["mode"],
                "limits": controlled_contract_limits(VERSION), "document_context": context}
    invocation = copy.deepcopy(base.invocation)
    invocation["host_current_round"] = 1
    invocation["frozen_target_json"] = {
        "execution_request": "请说明这项资料内容。", "composable_qfo_enabled": True,
        "composable_qfo_contract": contract, "composable_qfo_contract_hash": canonical_sha256(contract),
        "composable_parent_boundary_version": "default-agent-composable-parent-boundary/v2",
        "composable_parent_runtime_contract": {"max_model_attempts": 48,
            "max_single_model_input_bytes": controlled_contract_policy(VERSION)["max_single_model_input_bytes"]},
    }
    if measurement:
        invocation["host_context"]["next_request_measurement"] = "node-projected-request/v1"
        invocation["host_context"]["context_hash"] = canonical_sha256({
            k: v for k, v in invocation["host_context"].items() if k != "context_hash"})
    resolved = SimpleNamespace(
        canonical_scopes=tuple(CanonicalDocumentScope(doc_id=d["source_document_id"],
            active_parse_run_id=d["parse_run_id"], active_projection_id=d["retrieval_projection_id"]) for d in docs),
        denied_requested_ids=(), authorization_scope_hash="scope:test",
        authoritative_doc_title=lambda doc_id: next(d["document_title"] for d in docs if d["source_document_id"] == doc_id),
    )
    return base, context, units, invocation, resolved


def replay_query(n, service=tool, *, measurement=False, observer=None):
    # Availability lazily imports this validator. Load its real DB bindings
    # before the scoped provider patch, so it cannot retain the replay's mock.
    from app.services import document_table_page_safety_service  # noqa: F401

    base, context, units, invocation, resolved = query_fixture(n, service, measurement=measurement)
    callbacks = []
    def measure(inv, result, projection):
        callbacks.append(canonical_sha256({k: v for k, v in result.items() if not k.startswith("_host_")}))
        return {"input_bytes": service._next_model_input_bytes(result, projection), "measurement_id": "synthetic"}
    with ExitStack() as stack:
        stack.enter_context(patch.object(service, "_prior_results", return_value=[]))
        stack.enter_context(patch.object(service, "get_settings", return_value=base._settings()))
        stack.enter_context(patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
                                  return_value=(units, {"retrieval_status": "complete"})))
        stack.enter_context(patch.object(service, "revalidate_query_candidates_before_model", side_effect=lambda *a, **k: k["candidates"]))
        stack.enter_context(patch.object(service, "prepare_small_document_query_read", return_value=None))
        stack.enter_context(patch.object(service, "prepare_query_read", return_value={"status": "ok", "citeable_units": units}))
        stack.enter_context(patch.object(service, "issue_browse_start", return_value={
            "cursor_ref": "cursor:start", "evidence_role": "navigation_only", "complete_unit": False, "_host_identity": {"cursor": "start"}}))
        stack.enter_context(patch("app.services.document_retrieval_gateway.resolve_retrieval_scope", return_value=resolved))
        stack.enter_context(patch("app.core.database.fetch_one", return_value={"stats_json": {"chunk_count": 20}}))
        stack.enter_context(patch("app.services.chat_content_work_context_service._current_evidence_rows", return_value=({}, [])))
        stack.enter_context(patch("app.services.agent_composable_parent_boundary_service._rows", return_value=[]))
        stack.enter_context(patch("app.services.agent_composable_parent_boundary_service.fetch_all", return_value=[]))
        stack.enter_context(patch.object(tool, "_completion_preflight_secret", return_value=hashlib.sha256(b"synthetic-signer").digest()))
        stack.enter_context(patch.object(service, "_measure_next_input", side_effect=measure))
        if observer:
            observer(stack, service, invocation)
        result = service.execute_controlled_excerpt_tool(object(), invocation)
    return result, callbacks


class DeepRetrievalQueryStepTests(unittest.TestCase):
    # 2026-10-27: refresh the golden for large-scope coverage: only read
    # documents have details; unread documents are summarized. For n >= 150,
    # the old baseline terminated on input exhaustion; Query now returns
    # normally and permits Explain. Derived budgets/control/hashes change too.
    # 2026-11-13: refresh for the enhanced-verify recovery guidance; replay
    # against main showed answer_guidance is the only changed public field.
    def test_full_query_result_bytes_equal_frozen_preoptimization_baseline(self):
        golden = json.loads((Path(__file__).parents[1] / "fixtures/deep_retrieval_query_step.json").read_text())
        for item in golden:
            with self.subTest(n=item["n"], measurement=item["measurement"]):
                result, callbacks = replay_query(item["n"], measurement=item["measurement"])
                self.assertEqual(item["sha256"], hashlib.sha256(result_bytes(result)).hexdigest())
                self.assertEqual(item["bytes"], len(result_bytes(result)))
                self.assertEqual(item["callbacks"], callbacks)
                self.assertEqual(item["receipt_sha256"], hashlib.sha256(receipt_bytes(result)).hexdigest())

    def test_same_workset_reserve_computed_once_when_read_actions_are_removed(self):
        counts = []
        def observe(stack, service, invocation):
            # Force the real reserve over a test-only input cap, independent
            # of how compactly unread document availability is represented.
            original_policy = service.controlled_contract_policy
            stack.enter_context(patch.object(service, "controlled_contract_policy", side_effect=lambda version: {
                **original_policy(version), "max_single_model_input_bytes": 32_000,
            }))
            counts.append(stack.enter_context(patch.object(service, "_maximum_reviewer_input_bytes", wraps=service._maximum_reviewer_input_bytes)))
        result, _ = replay_query(150, observer=observe)
        self.assertTrue(result["local_completion"])
        self.assertIn("parent_boundary", result)
        self.assertFalse({"find", "open", "read"} & set(result["allowed_actions"]))
        self.assertEqual("agent_controlled_terminal_input_budget_exhausted",
                         result["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual(1, counts[0].call_count)

    def test_reuse_does_not_survive_a_new_query(self):
        counts = []
        def observe(stack, service, invocation):
            counts.append(stack.enter_context(patch.object(service, "_maximum_reviewer_input_bytes", wraps=service._maximum_reviewer_input_bytes)))
        for n in (50, 150):
            replay_query(n, observer=observe)
        self.assertEqual([1, 1], [count.call_count for count in counts])
