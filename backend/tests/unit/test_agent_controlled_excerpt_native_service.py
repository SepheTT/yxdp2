from __future__ import annotations

import hashlib
import copy
import json
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.agent_controlled_excerpt_contract_service import (
    CONTRACT_SCHEMA_VERSION,
    CONTRACT_VERSION,
    DOCTOR_TEST_CONTRACT_VERSION,
    LEGACY_CONTRACT_VERSION,
    LIMITED_CONTRACT_MODE,
    MEASURED_BOUNDED_CONTRACT_VERSION,
    PRIOR_BOUNDED_CONTRACT_VERSION,
    PRIOR_DOCTOR_TEST_CONTRACT_VERSION,
    PRIOR_ISOLATED_REVIEW_CONTRACT_VERSION,
    PRIOR_REVIEW_WORKSET_CONTRACT_VERSION,
    PRIOR_REVIEW_PARITY_CONTRACT_VERSION,
    PRIOR_UNIFIED_READ_CONTRACT_VERSION,
    PRIOR_LIMITED_CONTRACT_VERSION,
    PRIOR_MEDICAL_CONTRACT_VERSION,
    SELF_REVIEW_LIMITED_CONTRACT_VERSION,
    controlled_contract_policy,
    controlled_system_prompt_for_contract,
    _validate_contract,
)
from app.services.agent_controlled_excerpt_tool_service import (
    AgentControlledExcerptToolError,
    TERMINAL_REASON,
    _allowed_actions_for_state,
    _apply_structured_revision,
    _budgeted_result,
    _controlled_retrieval_kwargs,
    controlled_no_tool_recovery_context,
    _expected_actions,
    _issue_ref,
    _maximum_reviewer_input_bytes,
    _mark_already_delivered_matches,
    _pending_public_read_refs,
    _next_model_input_bytes,
    _prior_results,
    _result,
    _validate_args,
    _workset_progress,
    execute_controlled_excerpt_tool,
)
from app.services.document_source_limited_explanation_service import (
    MAX_SEGMENTS,
    MAX_SEGMENT_CHARS,
    MAX_TOTAL_CHARS,
    build_explanation_candidate,
    build_isolated_review_context,
)
from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
from app.services.agent_default_tool_executor_service import _normalize_result
from app.services.agent_runtime_chat_adapter import _controlled_protocol_incomplete_error
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.agent_tool_result_projection_service import (
    normalize_public_tool_result_control,
)
from app.services.document_source_quote_publication_service import (
    MODE,
    STATUS_BUDGET_EXHAUSTED,
    STATUS_NO_QUALIFIED_EXCERPT,
    STATUS_PUBLISHED,
    STATUS_SELECTION_INVALID,
    bind_controlled_excerpt_publication,
)
from app.services.document_source_reading_service import ReadingBudget


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class NativeControlledExcerptFixedEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.context = bind_controlled_excerpt_publication(
            {
                "context_type": "document_source_qa",
                "source_document_id": "doc-1",
                "document_title": "公开测试资料.txt",
                "parse_run_id": "parse-1",
                "retrieval_projection_id": "projection-1",
                "source_file_id": "file-1",
                "source_file_sha256": _sha("file"),
                "document_ir_hash": _sha("ir"),
            }
        )
        self.contract = {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "contract_version": MEASURED_BOUNDED_CONTRACT_VERSION,
            "mode": MODE,
            "state": "active",
            "chat_session_id": "chat-1",
            "actor_user_id": "user-1",
            "document_context": self.context,
            "limits": {
                "max_model_rounds": 8,
                "max_tool_actions": 8,
                "max_reading_actions": 7,
                "max_source_text_bytes": 24_000,
                "max_cumulative_model_input_bytes": 96_000,
            },
        }
        self.invocation = {
            "run_id": "agent-run-1",
            "attempt_id": "attempt-1",
            "invocation_id": "invocation-1",
            "subject_user_id": "user-1",
            "resource_id": "chat-1",
            "args_json": {"action": "query"},
            "frozen_target_json": {
                "execution_request": "目标原文在哪里",
                "controlled_publication_contract": self.contract,
                "controlled_publication_contract_hash": canonical_sha256(self.contract),
            },
        }

        budget_context = {
            "schema_version": "agent-terminal-input-budget/v1",
            "current_model_payload_hash": "a" * 64,
            "current_model_input_bytes": 100,
            "terminal_request_prefix_bytes": 100,
            "terminal_request_suffix_bytes": 100,
            "isolated_context_request_prefix_bytes": 100,
            "isolated_context_request_suffix_bytes": 100,
        }
        self.invocation["host_context"] = {
            **budget_context,
            "context_hash": canonical_sha256(budget_context),
        }
        text = "完整限定原文：儿童患者仅在专业人员指导下使用。"
        self.unit = {
            "candidate_id": "query-original",
            "evidence_tier": "source_document",
            "retrieval_tier": "canonical",
            "doc_id": "doc-1",
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "chunk_id": "chunk-1",
            "child_id": "chunk-1",
            "semantic_parent_id": None,
            "child_order_in_parent": 0,
            "source_unit_id": "unit-1",
            "evidence_text_hash": _sha(text),
            "doc_title": "公开测试资料.txt",
            "page_no": 16,
            "paragraph_id": "p-16-1",
            "source_type": "paragraph",
            "text": text,
            "exact_evidence_scope": {
                "doc_id": "doc-1",
                "active_parse_run_id": "parse-1",
                "active_projection_id": "projection-1",
                "retrieval_tier": "canonical",
            },
            "child_identity": {
                "child_id": "chunk-1",
                "semantic_parent_id": None,
                "child_order_in_parent": 0,
            },
            "source_identity": {
                "doc_id": "doc-1",
                "source_unit_id": "unit-1",
                "page_no": 16,
                "paragraph_id": "p-16-1",
                "evidence_text_hash": _sha(text),
                "section_path_json": [],
                "exact_evidence_scope": {
                    "doc_id": "doc-1",
                    "active_parse_run_id": "parse-1",
                    "active_projection_id": "projection-1",
                    "retrieval_tier": "canonical",
                },
            },
        }

    def test_model_facing_unit_ref_is_short_but_still_run_bound(self) -> None:
        first = _issue_ref(self.invocation, self.unit)
        second = _issue_ref(
            {**self.invocation, "run_id": "agent-run-2"}, self.unit
        )
        self.assertRegex(first, r"^unit:[0-9a-f]{32}$")
        self.assertNotEqual(first, second)

    def test_no_tool_protocol_failure_is_publicly_specific_without_becoming_success(self) -> None:
        with patch(
            "app.services.agent_runtime_chat_adapter.fetch_one",
            return_value={
                "finalization_kind": "default_agent_controlled_protocol_incomplete_v1",
                "qualified": False,
                "failure_codes": ["completion_default_controlled_protocol_incomplete"],
            },
        ):
            self.assertEqual(
                "provider_stop_without_terminal_action",
                _controlled_protocol_incomplete_error(object(), runtime_run_id="agent-run-1"),
            )

    @staticmethod
    def _settings():
        return SimpleNamespace(document_source_quote_experiment_enabled=True, default_agent_json_review_enabled=False)

    def test_unenrolled_default_agent_keeps_original_tools(self) -> None:
        ordinary = get_default_agent_tool_specs(include_web_search=False)
        controlled = get_default_agent_tool_specs(
            include_web_search=False,
            controlled_contract=self.contract,
        )
        self.assertNotIn("document_source_quote", {item["name"] for item in ordinary})
        self.assertEqual(["document_source_quote"], [item["name"] for item in controlled])
        self.assertIn("cursor_ref", controlled[0]["parameters"]["properties"])

    def test_no_tool_recovery_uses_host_transition_set_and_round_budget(self) -> None:
        current = copy.deepcopy(self.contract)
        current["contract_version"] = CONTRACT_VERSION
        current["mode"] = LIMITED_CONTRACT_MODE
        frozen = copy.deepcopy(self.invocation["frozen_target_json"])
        frozen["controlled_publication_contract"] = current
        frozen["controlled_publication_contract_hash"] = canonical_sha256(current)
        frozen["controlled_output_mode"] = "excerpt"
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._prior_results",
            return_value=[],
        ):
            startup = controlled_no_tool_recovery_context(
                object(), run_id="agent-run-1", attempt_id="attempt-1",
                frozen_target=frozen, current_round=1,
            )
        self.assertIsNotNone(startup)
        self.assertEqual(["query"], startup["allowed_actions"])
        self.assertTrue(startup["recovery_permitted"])

        query_result = {
            "phase": "query", "terminal": False,
            "_host_state": {
                "phase": "query",
                "read_units": [self.unit],
                "reading_budget": {"consumed_bytes": 100, "action_count": 1},
                "tool_action_count": 1,
                "delivery_mode": "excerpt",
                "model_input_bytes": 100,
                "terminal_input_budget": {"read_action_permitted": True},
                "open_descriptors": [], "browse_cursors": [],
            },
        }
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._prior_results",
            return_value=[query_result],
        ):
            after_query = controlled_no_tool_recovery_context(
                object(), run_id="agent-run-1", attempt_id="attempt-1",
                frozen_target=frozen, current_round=2,
            )
        self.assertEqual(["find", "select", "stop"], after_query["allowed_actions"])
        self.assertTrue(after_query["recovery_permitted"])

        with patch(
            "app.services.agent_controlled_excerpt_tool_service._prior_results",
            return_value=[query_result],
        ):
            exhausted = controlled_no_tool_recovery_context(
                object(), run_id="agent-run-1", attempt_id="attempt-1",
                frozen_target=frozen, current_round=8,
            )
        self.assertFalse(exhausted["recovery_permitted"])
        self.assertEqual(0, exhausted["remaining_model_rounds"])

    def test_new_and_legacy_contracts_are_explicit_not_silently_reinterpreted(self) -> None:
        self.assertEqual(8, self.contract["limits"]["max_model_rounds"])
        self.assertEqual(7, self.contract["limits"]["max_reading_actions"])
        self.assertIn("bounded reading v3", controlled_system_prompt_for_contract(self.contract))
        self.assertEqual(self.contract, _validate_contract(self.contract, canonical_sha256(self.contract)))

        legacy = copy.deepcopy(self.contract)
        legacy["contract_version"] = LEGACY_CONTRACT_VERSION
        legacy["limits"] = {
            "max_model_rounds": 4, "max_tool_actions": 4,
            "max_source_text_bytes": 24_000,
            "max_cumulative_model_input_bytes": 96_000,
        }
        self.assertEqual(legacy, _validate_contract(legacy, canonical_sha256(legacy)))
        self.assertNotIn("bounded reading v2", controlled_system_prompt_for_contract(legacy))
        legacy_spec = get_default_agent_tool_specs(
            include_web_search=False, controlled_contract=legacy,
        )[0]
        self.assertNotIn("cursor_ref", legacy_spec["parameters"]["properties"])

        prior = copy.deepcopy(self.contract)
        prior["contract_version"] = PRIOR_BOUNDED_CONTRACT_VERSION
        self.assertIn("bounded reading v2", controlled_system_prompt_for_contract(prior))
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v3",
            controlled_contract_policy(PRIOR_BOUNDED_CONTRACT_VERSION)["tool_contract_version"],
        )
        prior_limited = copy.deepcopy(self.contract)
        prior_limited["contract_version"] = PRIOR_LIMITED_CONTRACT_VERSION
        prior_limited["mode"] = LIMITED_CONTRACT_MODE
        self.assertIn(
            "limited explanation v4",
            controlled_system_prompt_for_contract(prior_limited),
        )
        self.assertTrue(
            controlled_contract_policy(PRIOR_LIMITED_CONTRACT_VERSION)["limited_explanation"]
        )
        current = copy.deepcopy(self.contract)
        current["contract_version"] = CONTRACT_VERSION
        current["mode"] = LIMITED_CONTRACT_MODE
        self.assertIn("medical document structure evidence agent v12", controlled_system_prompt_for_contract(current))
        self.assertIn("first action MUST be query", controlled_system_prompt_for_contract(current))
        self.assertIn("isolated reviewer context", controlled_system_prompt_for_contract(current))
        self.assertEqual(current, _validate_contract(current, canonical_sha256(current)))
        current_spec = get_default_agent_tool_specs(
            include_web_search=False, controlled_contract=current,
        )[0]
        self.assertIn("read_ref", current_spec["parameters"]["properties"])
        self.assertIn("select_refs", current_spec["parameters"]["properties"])
        self.assertNotIn("unit_refs", current_spec["parameters"]["properties"])
        self.assertNotIn("open_refs", current_spec["parameters"]["properties"])
        self.assertNotIn("cursor_ref", current_spec["parameters"]["properties"])
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v12",
            controlled_contract_policy(CONTRACT_VERSION)["tool_contract_version"],
        )
        self.assertTrue(controlled_contract_policy(CONTRACT_VERSION)["review_execution_v1"])
        self.assertTrue(controlled_contract_policy(CONTRACT_VERSION)["delivery_mode_bound"])
        doctor = copy.deepcopy(current)
        doctor["contract_version"] = DOCTOR_TEST_CONTRACT_VERSION
        doctor["limits"] = {
            "max_model_rounds": 16,
            "max_tool_actions": 16,
            "max_reading_actions": 12,
            "max_source_text_bytes": 48_000,
            "max_cumulative_model_input_bytes": 96_000,
            "cumulative_model_input_limit_enabled": False,
            "max_single_model_input_bytes": 192_000,
        }
        self.assertEqual(doctor, _validate_contract(doctor, canonical_sha256(doctor)))
        doctor_policy = controlled_contract_policy(DOCTOR_TEST_CONTRACT_VERSION)
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v14",
            doctor_policy["tool_contract_version"],
        )
        self.assertFalse(doctor_policy["cumulative_model_input_limit_enabled"])
        self.assertIn("doctor test evidence agent v14", controlled_system_prompt_for_contract(doctor))
        self.assertTrue(doctor_policy["evidence_gap_required"])
        self.assertTrue(doctor_policy["structured_revision"])

        prior_doctor = controlled_contract_policy(PRIOR_DOCTOR_TEST_CONTRACT_VERSION)
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v13",
            prior_doctor["tool_contract_version"],
        )
        self.assertFalse(prior_doctor["evidence_gap_required"])
        prior_medical = copy.deepcopy(current)
        prior_medical["contract_version"] = PRIOR_MEDICAL_CONTRACT_VERSION
        self.assertIn(
            "medical document evidence agent v11",
            controlled_system_prompt_for_contract(prior_medical),
        )
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v11",
            controlled_contract_policy(PRIOR_MEDICAL_CONTRACT_VERSION)["tool_contract_version"],
        )
        prior_parity = copy.deepcopy(current)
        prior_parity["contract_version"] = PRIOR_REVIEW_PARITY_CONTRACT_VERSION
        self.assertIn("review parity v9", controlled_system_prompt_for_contract(prior_parity))
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v9",
            controlled_contract_policy(PRIOR_REVIEW_PARITY_CONTRACT_VERSION)["tool_contract_version"],
        )
        prior_workset = copy.deepcopy(current)
        prior_workset["contract_version"] = PRIOR_REVIEW_WORKSET_CONTRACT_VERSION
        self.assertIn(
            "reviewed workset v8",
            controlled_system_prompt_for_contract(prior_workset),
        )
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v8",
            controlled_contract_policy(PRIOR_REVIEW_WORKSET_CONTRACT_VERSION)["tool_contract_version"],
        )
        self.assertFalse(
            controlled_contract_policy(PRIOR_REVIEW_WORKSET_CONTRACT_VERSION)["review_execution_v1"]
        )
        prior_unified = copy.deepcopy(current)
        prior_unified["contract_version"] = PRIOR_UNIFIED_READ_CONTRACT_VERSION
        self.assertIn("unified read v7", controlled_system_prompt_for_contract(prior_unified))
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v7",
            controlled_contract_policy(PRIOR_UNIFIED_READ_CONTRACT_VERSION)["tool_contract_version"],
        )
        # The Python projection is the Pi executor schema.  It accepts the
        # sealed isolated-review response; Node removes these fields from every
        # generator request before provider dispatch.
        self.assertIn("support_assessment", current_spec["parameters"]["properties"])
        self.assertIn(
            "review",
            current_spec["parameters"]["properties"]["action"]["enum"],
        )

        prior_isolated = copy.deepcopy(current)
        prior_isolated["contract_version"] = PRIOR_ISOLATED_REVIEW_CONTRACT_VERSION
        self.assertIn(
            "limited explanation v6",
            controlled_system_prompt_for_contract(prior_isolated),
        )
        self.assertIn(
            "open_refs",
            get_default_agent_tool_specs(
                include_web_search=False, controlled_contract=prior_isolated,
            )[0]["parameters"]["properties"],
        )

        prior_self_review = copy.deepcopy(current)
        prior_self_review["contract_version"] = SELF_REVIEW_LIMITED_CONTRACT_VERSION
        self.assertIn("limited explanation v5", controlled_system_prompt_for_contract(prior_self_review))
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v5",
            controlled_contract_policy(SELF_REVIEW_LIMITED_CONTRACT_VERSION)["tool_contract_version"],
        )

    def test_v14_revise_rejects_seven_patches_with_structured_field_details(self) -> None:
        with self.assertRaisesRegex(
            AgentControlledExcerptToolError,
            "agent_controlled_tool_args_invalid",
        ) as caught:
            _validate_args(
                {
                    "action": "revise",
                    "base_candidate_hash": _sha("candidate"),
                    "segment_revisions": [
                        {"segment_id": f"segment-{index}", "operation": "delete"}
                        for index in range(7)
                    ],
                },
                {"revise"},
                typed_action_fields=True,
                limited_explanation=True,
                isolated_reviewer_context=True,
                unified_read_ref=True,
                evidence_gap_required=True,
                structured_revision=True,
            )
        self.assertEqual("segment_revisions", caught.exception.details["path"])
        self.assertEqual(7, caught.exception.details["received_items"])
        self.assertEqual(6, caught.exception.details["max_items"])

    def test_query_is_required_and_direct_query_units_can_be_selected(self) -> None:
        query_read = {
            "status": "ok",
            "citeable_units": [self.unit],
            "navigation_contexts": [],
            "candidate_limit_truncated": False,
            "text_budget_exhausted": False,
            "unsupported_unit_count": 0,
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates", return_value=([self.unit], {"retrieval_status": "complete"})),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_query_candidates_before_model", return_value=[self.unit]),
            patch("app.services.agent_controlled_excerpt_tool_service.prepare_small_document_query_read", return_value=None),
            patch("app.services.agent_controlled_excerpt_tool_service.prepare_query_read", return_value=query_read),
            patch("app.services.agent_controlled_excerpt_tool_service.issue_browse_start", return_value={"cursor_ref": "cursor-start", "evidence_role": "navigation_only", "complete_unit": False, "_host_identity": {"cursor": "start"}}),
        ):
            query_result = execute_controlled_excerpt_tool(object(), self.invocation)
        self.assertFalse(query_result["terminal"])
        self.assertEqual("query", query_result["phase"])
        issued_ref = query_result["units"][0]["unit_ref"]
        self.assertTrue(issued_ref.startswith("unit:"))

        select_invocation = {
            **self.invocation,
            "invocation_id": "invocation-2",
            "args_json": {"action": "select", "unit_refs": [issued_ref]},
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query_result]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_selected_query_units", side_effect=lambda *args, **kwargs: kwargs["selected_candidates"]),
        ):
            selected = execute_controlled_excerpt_tool(object(), select_invocation)
        self.assertTrue(selected["terminal"])
        self.assertEqual(TERMINAL_REASON, selected["terminal_reason"])
        self.assertEqual(STATUS_PUBLISHED, selected["publication_result"]["publication"]["status"])
        self.assertEqual(self.unit["text"], selected["publication_result"]["publication"]["excerpts"][0]["text"])

    def test_successful_query_receipt_keeps_only_safe_embedding_and_ranking_diagnostics(self) -> None:
        from app.services import agent_default_tool_executor_service as executor
        from app.services import agent_tool_gateway_service as gateway

        invocation = copy.deepcopy(self.invocation)
        invocation["invocation_id"] = "01a09562-ee2e-71ca-ba8a-6c787dacda6b"
        contract = invocation["frozen_target_json"]["controlled_publication_contract"]
        contract["document_context"]["controlled_retrieval_policy"] = {
            "strategy": "existing_kb", "semantic_external_authorized": True,
        }
        invocation["frozen_target_json"]["controlled_publication_contract_hash"] = canonical_sha256(contract)
        settings = self._settings()
        settings.default_agent_kb_retrieval_deadline_seconds = 8
        unsafe = {
            "url": "https://fixture.invalid", "api_base": "https://fixture.invalid",
            "api_key": "fixture-only", "headers": {"Authorization": "fixture-only"},
            "body": "fixture input", "vector": [0.1, 0.2],
        }
        attempts = [
            {"status": "error", "timeout_ms": 1500, "elapsed_ms": 100,
             "failure_kind": "http_status", "http_status": 503},
            {"status": "remote_ok", "timeout_ms": 1500, "elapsed_ms": 50, "failure_kind": None},
        ]
        summary = {"status": "remote_ok", "attempt_count": 2, "attempts": attempts, "elapsed_ms": 150}
        trace = {**summary, **unsafe, "attempts": [{**attempt, **unsafe} for attempt in attempts]}
        query_read = {"status": "ok", "citeable_units": [self.unit], "navigation_contexts": [],
                      "candidate_limit_truncated": False, "text_budget_exhausted": False,
                      "unsupported_unit_count": 0}
        for backend, applied, degraded in (("remote", True, False), ("local", False, True)):
            with (
                self.subTest(backend=backend),
                patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[]),
                patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=settings),
                patch("app.services.default_agent_query_embedding_service.embed_default_agent_query",
                      return_value=SimpleNamespace(vector=[0.1, 0.2], status="remote_ok", trace=trace)),
                patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates", return_value=(
                    [self.unit], {"retrieval_status": "complete", "reranker_backend": backend,
                                  "reranker_applied": applied, "ranking_degraded": degraded, **unsafe})),
                patch("app.services.agent_controlled_excerpt_tool_service.revalidate_query_candidates_before_model", return_value=[self.unit]),
                patch("app.services.agent_controlled_excerpt_tool_service.prepare_small_document_query_read", return_value=None),
                patch("app.services.agent_controlled_excerpt_tool_service.prepare_query_read", return_value=query_read),
                patch("app.services.agent_controlled_excerpt_tool_service.issue_browse_start", return_value={
                    "cursor_ref": "cursor-start", "evidence_role": "navigation_only", "complete_unit": False,
                    "_host_identity": {"cursor": "start"}}),
            ):
                query_result = execute_controlled_excerpt_tool(object(), invocation)
            self.assertEqual("query", query_result["phase"])
            self.assertTrue(query_result["units"])
            diagnostics = invocation["_host_query_diagnostics"]
            self.assertEqual(summary, diagnostics["embedding"])
            self.assertEqual(backend, diagnostics["reranker_backend"])
            self.assertIs(applied, diagnostics["reranker_applied"])
            self.assertIs(degraded, diagnostics["ranking_degraded"])
            encoded = json.dumps(diagnostics)
            for field in unsafe:
                self.assertNotIn(f'"{field}"', encoded)
            self.assertNotIn("fixture-only", encoded)
            self.assertNotIn("fixture.invalid", encoded)

            # Use the real executor and receipt writer, mocking only storage and
            # the separately tested consumption tracker. Inspect serialized result_json.
            now = datetime.now(timezone.utc)
            current = {**invocation, "created_at": now, "deadline_at": now + timedelta(seconds=60),
                       "tool_name": "document_source_quote", "args_hash": canonical_sha256({"action": "query"}),
                       "replay_policy": "safe", "binding_attempt_id": invocation["attempt_id"],
                       "host_attempt_id": invocation["attempt_id"], "state": "running", "lease_owner_id": "fixture-worker"}
            stored = {}

            def insert_receipt(conn, sql, params):
                self.assertIn("INSERT INTO domain_tool_receipts", sql)
                columns = ("receipt_id", "invocation_id", "tool_name", "args_hash", "status", "replay_policy",
                           "effect_committed", "termination_eligible", "result_json", "error_code",
                           "error_message_safe", "business_refs", "evidence_refs", "artifact_refs", "created_at")
                row = dict(zip(columns, params))
                for field in ("result_json", "business_refs", "evidence_refs", "artifact_refs"):
                    row[field] = json.loads(row[field])
                stored.update(row)
                return row

            with (
                patch.object(executor, "get_conn", side_effect=lambda: nullcontext(MagicMock())),
                patch.object(executor, "claim_agent_runtime_tool_job", return_value=current),
                patch.object(executor, "_load_job", return_value=current),
                patch.object(executor, "get_tool_receipt", return_value=None),
                patch.object(executor.source_lifecycle, "protected", return_value=False),
                patch.object(executor, "fetch_one"),
                patch.object(gateway, "fetch_one", side_effect=insert_receipt),
            ):
                receipt = executor.execute_agent_runtime_tool_job_sync(
                    invocation["invocation_id"], worker_id="fixture-worker",
                    dispatcher=lambda claimed: (query_result, None), now=now,
                )
            self.assertEqual("succeeded", receipt["status"])
            self.assertEqual(diagnostics, stored["result_json"]["_host_execution"]["query"])
            self.assertEqual(diagnostics, receipt["result"]["_host_execution"]["query"])

    def test_current_contract_uses_typed_refs_and_requires_full_candidate_review(self) -> None:
        current = copy.deepcopy(self.contract)
        current["contract_version"] = CONTRACT_VERSION
        current["mode"] = LIMITED_CONTRACT_MODE
        invocation = copy.deepcopy(self.invocation)
        invocation["frozen_target_json"]["controlled_publication_contract"] = current
        invocation["frozen_target_json"]["controlled_publication_contract_hash"] = canonical_sha256(current)
        invocation["frozen_target_json"]["controlled_output_mode"] = "explanation"
        query_read = {
            "status": "ok", "citeable_units": [self.unit],
            "navigation_contexts": [], "candidate_limit_truncated": False,
            "text_budget_exhausted": False, "unsupported_unit_count": 0,
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates", return_value=([self.unit], {"retrieval_status": "complete"})),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_query_candidates_before_model", return_value=[self.unit]),
            patch("app.services.agent_controlled_excerpt_tool_service.prepare_small_document_query_read", return_value=None),
            patch("app.services.agent_controlled_excerpt_tool_service.prepare_query_read", return_value=query_read),
            patch("app.services.agent_controlled_excerpt_tool_service.issue_browse_start", return_value={"cursor_ref": "cursor-start", "evidence_role": "navigation_only", "complete_unit": False, "_host_identity": {"cursor": "start"}}),
        ):
            query_result = execute_controlled_excerpt_tool(object(), invocation)
        unit_ref = query_result["units"][0]["unit_ref"]
        self.assertIn("explain", query_result["allowed_actions"])

        legacy_select = {
            **invocation, "invocation_id": "legacy-select",
            "args_json": {"action": "select", "unit_refs": [unit_ref]},
        }
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._prior_results",
            return_value=[query_result],
        ):
            rejected = execute_controlled_excerpt_tool(object(), legacy_select)
        self.assertFalse(rejected["terminal"])
        self.assertEqual("protocol_error_recoverable", rejected["status"])
        self.assertEqual(
            "agent_controlled_tool_args_invalid",
            rejected["protocol_error"]["code"],
        )

        explain = {
            **invocation, "invocation_id": "explain",
            "args_json": {
                "action": "explain",
                "explanation_segments": [{
                    "text": "资料要求儿童患者仅在专业人员指导下使用。",
                    "evidence_refs": [unit_ref],
                }],
            },
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query_result]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
        ):
            candidate_result = execute_controlled_excerpt_tool(object(), explain)
        self.assertFalse(candidate_result["terminal"])
        self.assertEqual(["review", "stop"], candidate_result["allowed_actions"])
        self.assertNotIn("publication_result", candidate_result)
        candidate = candidate_result["candidate"]
        reviewer_context = candidate_result["reviewer_context"]
        self.assertEqual(candidate["candidate_hash"], reviewer_context["candidate_hash"])
        self.assertEqual(self.unit["text"], reviewer_context["evidence"]["units"][0]["text"])
        self.assertNotIn("generator", json.dumps(reviewer_context, ensure_ascii=False))

        rejected_review = {
            **invocation, "invocation_id": "review-rejected",
            "args_json": {
                "action": "review",
                "candidate_hash": candidate["candidate_hash"],
                "evidence_hash": reviewer_context["evidence_hash"],
                "support_assessment": "unsupported",
                "task_completeness": "partial",
                "applicability_boundary": "unknown",
                "segment_reviews": [{
                    "segment_id": "segment-1", "verdict": "unsupported",
                    "evidence_refs": [],
                }],
            },
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query_result, candidate_result]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_selected_query_units", side_effect=lambda *args, **kwargs: kwargs["selected_candidates"]),
        ):
            rejected = execute_controlled_excerpt_tool(object(), rejected_review)
        self.assertFalse(rejected["terminal"])
        self.assertEqual(["revise", "stop"], rejected["allowed_actions"])

        revise = {
            **invocation, "invocation_id": "revise",
            "args_json": {
                "action": "revise",
                "explanation_segments": [{
                    "text": "儿童患者仅在专业人员指导下使用。",
                    "evidence_refs": [unit_ref],
                }],
            },
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query_result, candidate_result, rejected]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
        ):
            revised = execute_controlled_excerpt_tool(object(), revise)
        self.assertEqual(1, revised["reviewer_context"]["revision_index"])
        revised_candidate = revised["candidate"]
        revised_review_context = revised["reviewer_context"]
        second_reject = {
            **invocation, "invocation_id": "review-rejected-again",
            "args_json": {
                "action": "review",
                "candidate_hash": revised_candidate["candidate_hash"],
                "evidence_hash": revised_review_context["evidence_hash"],
                "support_assessment": "unknown",
                "task_completeness": "unknown",
                "applicability_boundary": "unknown",
                "segment_reviews": [{
                    "segment_id": "segment-1", "verdict": "unknown",
                    "evidence_refs": [],
                }],
            },
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query_result, candidate_result, rejected, revised]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_selected_query_units", side_effect=lambda *args, **kwargs: kwargs["selected_candidates"]),
        ):
            rejected_again = execute_controlled_excerpt_tool(object(), second_reject)
        self.assertTrue(rejected_again["terminal"])
        self.assertEqual(
            STATUS_NO_QUALIFIED_EXCERPT,
            rejected_again["publication_result"]["publication"]["status"],
        )

        review = {
            **invocation, "invocation_id": "review",
            "args_json": {
                "action": "review",
                "candidate_hash": candidate["candidate_hash"],
                "evidence_hash": reviewer_context["evidence_hash"],
                "support_assessment": "complete",
                "task_completeness": "complete",
                "applicability_boundary": "within_source_scope",
                "segment_reviews": [{
                    "segment_id": "segment-1",
                    "verdict": "supported",
                    "evidence_refs": [unit_ref],
                }],
            },
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query_result, candidate_result]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_selected_query_units", side_effect=lambda *args, **kwargs: kwargs["selected_candidates"]),
        ):
            published = execute_controlled_excerpt_tool(object(), review)
        publication = published["publication_result"]["publication"]
        self.assertTrue(published["terminal"])
        self.assertEqual("controlled_limited_source_explanation", publication["mode"])
        self.assertEqual(
            "isolated_same_route_semantic_review",
            publication["review"]["reviewer_kind"],
        )
        self.assertEqual(self.unit["text"], publication["excerpts"][0]["text"])
        self.assertNotIn("explanation_segments", publication)

    def test_explain_is_not_advertised_without_review_action_space(self) -> None:
        policy = controlled_contract_policy(CONTRACT_VERSION)
        state = {
            "read_units": [self.unit],
            "open_descriptors": [],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_budget": {"consumed_bytes": 10, "action_count": 6},
            "model_input_bytes": 100,
            "tool_action_count": 6,
            "terminal_input_budget": {"read_action_permitted": True},
            "delivery_mode": "explanation",
        }
        self.assertIn("explain", _allowed_actions_for_state("open", state, policy))
        state["tool_action_count"] = 7
        actions = _allowed_actions_for_state("open", state, policy)
        self.assertNotIn("explain", actions)
        self.assertEqual({"stop"}, actions)

    def test_v10_delivery_mode_exposes_only_the_requested_publication_form(self) -> None:
        policy = controlled_contract_policy(CONTRACT_VERSION)
        base = {
            "read_units": [self.unit],
            "open_descriptors": [],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_budget": {"consumed_bytes": 10, "action_count": 1},
            "model_input_bytes": 100,
            "tool_action_count": 1,
            "terminal_input_budget": {"read_action_permitted": True},
        }
        excerpt = _allowed_actions_for_state(
            "query", {**base, "delivery_mode": "excerpt"}, policy
        )
        explanation = _allowed_actions_for_state(
            "query", {**base, "delivery_mode": "explanation"}, policy
        )
        self.assertIn("select", excerpt)
        self.assertNotIn("explain", excerpt)
        self.assertIn("explain", explanation)
        self.assertNotIn("select", explanation)

    def test_v10_withholds_explain_when_the_real_reviewer_chain_will_not_fit(self) -> None:
        policy = controlled_contract_policy(CONTRACT_VERSION)
        budget = ReadingBudget(24_000, 7, consumed_bytes=100, action_count=1)
        state = {
            "phase": "query",
            "read_units": [self.unit],
            "open_descriptors": [],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_request_hashes": [],
            "authorization_binding_id": "binding-1",
            "candidate_count": 1,
            "reading_budget": {"consumed_bytes": 100, "action_count": 1},
            "model_input_bytes": 60_000,
            "tool_action_count": 1,
            "delivery_mode": "explanation",
        }
        invocation = copy.deepcopy(self.invocation)
        invocation["frozen_target_json"]["controlled_output_mode"] = "explanation"
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._maximum_reviewer_input_bytes",
            return_value=40_000,
        ):
            result = _budgeted_result(
                object(),
                invocation=invocation,
                context=self.context,
                prior=[],
                budget=budget,
                policy=policy,
                phase="query",
                status="ok",
                allowed_actions=["explain", "stop"],
                host_state=state,
                units=[],
            )
        self.assertFalse(result["terminal"])
        self.assertEqual(["stop"], result["allowed_actions"])
        terminal_budget = result["_host_state"]["terminal_input_budget"]
        self.assertEqual("agent-terminal-input-budget-state/v2", terminal_budget["schema_version"])
        self.assertEqual(40_000, terminal_budget["completion_chain_required_bytes"])
        self.assertEqual(0, terminal_budget["completion_chain_reserved_bytes"])
        self.assertEqual("explanation", result["delivery_mode"])
        self.assertEqual(self.unit["text"], result["units"][0]["text"])

    def test_v10_reviewer_reserve_bounds_all_supported_json_text_encodings(self) -> None:
        policy = controlled_contract_policy(CONTRACT_VERSION)
        read_units = []
        for index in range(MAX_SEGMENTS * 4):
            unit = copy.deepcopy(self.unit)
            unit["candidate_id"] = f"candidate-{index:02d}-" + ("r" * index)
            unit["source_unit_id"] = f"unit-{index:02d}"
            unit["source_identity"]["source_unit_id"] = unit["source_unit_id"]
            read_units.append(unit)
        host_state = {
            "read_units": read_units,
            "revision_index": 0,
        }
        projection = {
            "current_model_payload_hash": "a" * 64,
            "current_model_input_bytes": 100,
            "terminal_request_prefix_bytes": 100,
            "terminal_request_suffix_bytes": 100,
            "isolated_context_request_prefix_bytes": 100,
            "isolated_context_request_suffix_bytes": 100,
        }
        with patch(
            "app.services.agent_controlled_excerpt_tool_service.build_explanation_candidate",
            wraps=build_explanation_candidate,
        ) as candidate_builder:
            maximum = _maximum_reviewer_input_bytes(
                invocation=self.invocation,
                context=self.context,
                host_state=host_state,
                projection=projection,
                policy=policy,
            )
        measured_shapes = [
            call.kwargs["segments"] for call in candidate_builder.call_args_list
        ]
        self.assertTrue(
            any(
                len(segments) == MAX_SEGMENTS
                and sum(len(segment["text"]) for segment in segments) == MAX_TOTAL_CHARS
                and all(len(segment["evidence_refs"]) == 4 for segment in segments)
                and len(
                    {
                        ref
                        for segment in segments
                        for ref in segment["evidence_refs"]
                    }
                ) == MAX_SEGMENTS * 4
                for segments in measured_shapes
            )
        )
        question = self.invocation["frozen_target_json"]["execution_request"]
        refs = [unit["candidate_id"] for unit in read_units]

        def measured(pattern: str, *, segment_sizes: list[int]) -> int:
            segments = []
            next_ref = 0
            for size in segment_sizes:
                segment_refs = refs[next_ref:next_ref + 4]
                next_ref += len(segment_refs)
                text = (pattern * ((size + len(pattern) - 1) // len(pattern)))[:size]
                segments.append(
                    {"text": text, "evidence_refs": segment_refs}
                )
            candidate = build_explanation_candidate(
                question=question,
                segments=segments,
                read_units=read_units,
            )
            review_context = build_isolated_review_context(
                context=self.context,
                question=question,
                candidate=candidate,
                read_units=read_units,
                revision_index=0,
                include_read_workset=True,
                include_execution_contract=True,
                tool_contract_version=policy["tool_contract_version"],
            )
            return _next_model_input_bytes(
                {"reviewer_context": review_context}, projection
            )

        shapes = {
            "four_segments": [1200, 1200, 1200, 400],
            "six_segments_24_unique_refs": [667, 667, 667, 667, 666, 666],
        }
        for shape_name, segment_sizes in shapes.items():
            for value in ("界", "𠀀", "\\", '"', "a\n", "\x00"):
                with self.subTest(shape=shape_name, value=repr(value)):
                    self.assertLessEqual(
                        measured(value, segment_sizes=segment_sizes), maximum
                    )

    def test_v10_reviewer_reserve_covers_repeated_refs_when_fewer_than_24_units_exist(self) -> None:
        policy = controlled_contract_policy(CONTRACT_VERSION)
        read_units = []
        for index in range(3):
            unit = copy.deepcopy(self.unit)
            unit["candidate_id"] = f"candidate-{index}-" + ("r" * (20 + index))
            unit["source_unit_id"] = f"unit-{index}"
            unit["source_identity"]["source_unit_id"] = unit["source_unit_id"]
            read_units.append(unit)
        projection = {
            "current_model_payload_hash": "a" * 64,
            "current_model_input_bytes": 100,
            "terminal_request_prefix_bytes": 100,
            "terminal_request_suffix_bytes": 100,
            "isolated_context_request_prefix_bytes": 100,
            "isolated_context_request_suffix_bytes": 100,
        }
        maximum = _maximum_reviewer_input_bytes(
            invocation=self.invocation,
            context=self.context,
            host_state={"read_units": read_units, "revision_index": 0},
            projection=projection,
            policy=policy,
        )
        sizes = [667, 667, 667, 667, 666, 666]
        segments = [
            {
                "text": "\x00" * size,
                "evidence_refs": [unit["candidate_id"] for unit in read_units],
            }
            for size in sizes
        ]
        question = self.invocation["frozen_target_json"]["execution_request"]
        candidate = build_explanation_candidate(
            question=question, segments=segments, read_units=read_units
        )
        review_context = build_isolated_review_context(
            context=self.context,
            question=question,
            candidate=candidate,
            read_units=read_units,
            revision_index=0,
            include_read_workset=True,
            include_execution_contract=True,
            tool_contract_version=policy["tool_contract_version"],
        )
        self.assertLessEqual(
            _next_model_input_bytes({"reviewer_context": review_context}, projection),
            maximum,
        )

    def test_v10_short_two_document_explanation_keeps_explain_available(self) -> None:
        policy = controlled_contract_policy(CONTRACT_VERSION)
        second_context = bind_controlled_excerpt_publication(
            {
                "context_type": "document_source_qa",
                "source_document_id": "doc-2",
                "document_title": "第二份公开资料.txt",
                "parse_run_id": "parse-2",
                "retrieval_projection_id": "projection-2",
                "source_file_id": "file-2",
                "source_file_sha256": _sha("file-2"),
                "document_ir_hash": _sha("ir-2"),
            }
        )
        scope = bind_controlled_excerpt_publication(
            {
                "context_type": "controlled_document_scope_qa",
                "scope_kind": "explicit_comparison",
                "documents": [self.context, second_context],
                "document_count": 2,
                "collection_ids": [],
                "controlled_retrieval_policy": {
                    "schema_version": "controlled-document-retrieval-policy/v1",
                    "strategy": "lexical_only",
                    "semantic_external_authorized": False,
                },
            }
        )
        second = copy.deepcopy(self.unit)
        second["candidate_id"] = "query-second-document"
        second["doc_id"] = "doc-2"
        second["source_unit_id"] = "unit-2"
        second["source_identity"]["doc_id"] = "doc-2"
        second["source_identity"]["source_unit_id"] = "unit-2"
        second["source_identity"]["exact_evidence_scope"] = {
            "doc_id": "doc-2",
            "active_parse_run_id": "parse-2",
            "active_projection_id": "projection-2",
            "retrieval_tier": "canonical",
        }
        second["exact_evidence_scope"] = dict(
            second["source_identity"]["exact_evidence_scope"]
        )
        second["parse_run_id"] = "parse-2"
        second["projection_id"] = "projection-2"
        second["doc_title"] = "第二份公开资料.txt"
        state = {
            "phase": "query",
            "read_units": [self.unit, second],
            "open_descriptors": [],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_request_hashes": [],
            "authorization_binding_id": "binding-1",
            "candidate_count": 2,
            "reading_budget": {"consumed_bytes": 200, "action_count": 1},
            "model_input_bytes": 1_000,
            "tool_action_count": 1,
            "delivery_mode": "explanation",
        }
        invocation = copy.deepcopy(self.invocation)
        invocation["frozen_target_json"]["controlled_output_mode"] = "explanation"
        result = _budgeted_result(
            object(),
            invocation=invocation,
            context=scope,
            prior=[],
            budget=ReadingBudget(24_000, 7, consumed_bytes=200, action_count=1),
            policy=policy,
            phase="query",
            status="ok",
            allowed_actions=["explain", "find", "stop"],
            host_state=state,
            units=[],
        )
        self.assertIn("explain", result["allowed_actions"])
        self.assertTrue(result["_host_state"]["terminal_input_budget"]["terminal_action_permitted"])

    def test_v10_compact_workset_keeps_unconsumed_multi_document_read_refs(self) -> None:
        policy = controlled_contract_policy(CONTRACT_VERSION)
        budget = ReadingBudget(24_000, 7, consumed_bytes=100, action_count=2)
        state = {
            "phase": "open",
            "read_units": [self.unit],
            "open_descriptors": [],
            "browse_cursors": [
                {
                    "cursor_ref": "cursor-used",
                    "evidence_role": "navigation_only",
                    "complete_unit": False,
                    "_document_context": {
                        "source_document_id": "doc-1",
                        "document_title": "第一份资料.txt",
                    },
                },
                {
                    "cursor_ref": "cursor-pending",
                    "evidence_role": "navigation_only",
                    "complete_unit": False,
                    "_document_context": {
                        "source_document_id": "doc-2",
                        "document_title": "第二份资料.txt",
                    },
                },
            ],
            "opened_open_refs": [],
            "used_cursor_refs": ["cursor-used"],
            "reading_request_hashes": [],
            "authorization_binding_id": "binding-1",
            "candidate_count": 1,
            "reading_budget": {"consumed_bytes": 100, "action_count": 2},
            "model_input_bytes": 5_000,
            "tool_action_count": 3,
            "delivery_mode": "excerpt",
        }
        invocation = copy.deepcopy(self.invocation)
        invocation["frozen_target_json"]["controlled_output_mode"] = "excerpt"
        result = _budgeted_result(
            object(),
            invocation=invocation,
            context=self.context,
            prior=[],
            budget=budget,
            policy=policy,
            phase="open",
            status="opened",
            allowed_actions=["find", "read", "select", "stop"],
            host_state=state,
            units=[],
            incomplete={"has_more": True},
        )
        self.assertEqual(
            [{
                "read_ref": "cursor-pending",
                "evidence_role": "navigation_only",
                "complete_unit": False,
                "read_required": True,
                "document_id": "doc-2",
                "document_title": "第二份资料.txt",
            }],
            result["read_refs"],
        )

    def test_opened_full_unit_reaches_next_model_state_then_stop_publishes_nothing(self) -> None:
        query_state = {
            "phase": "query",
            "read_units": [],
            "open_descriptors": [],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_request_hashes": [],
            "authorization_binding_id": "agent_run:agent-run-1:attempt-1:chat-1",
            "candidate_count": 0,
            "reading_budget": {"consumed_bytes": 0, "action_count": 1},
            "model_input_bytes": 100,
            "tool_action_count": 1,
        }
        query_result = _result(
            phase="query", status="empty", allowed_actions=["select", "find", "stop"],
            host_state=query_state, units=[], navigation_contexts=[], incomplete={},
        )
        descriptor = {"open_ref": "open-1", "_host_identity": {"chunk_id": "chunk-1"}}
        find_state = {
            "phase": "find",
            "read_units": [],
            "open_descriptors": [descriptor],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_request_hashes": ["find-request"],
            "authorization_binding_id": "agent_run:agent-run-1:attempt-1:chat-1",
            "candidate_count": 1,
            "reading_budget": {"consumed_bytes": 30, "action_count": 2},
            "model_input_bytes": 300,
            "tool_action_count": 2,
        }
        find_result = _result(
            phase="find", status="matched", allowed_actions=["open", "stop"],
            host_state=find_state, matches=[{"open_ref": "open-1", "preview": "儿童患者"}], incomplete={},
        )
        open_invocation = {
            **self.invocation,
            "invocation_id": "open-inv",
            "args_json": {"action": "open", "unit_refs": ["open-1"]},
        }
        opened_unit = {**self.unit, "candidate_id": "open-1"}
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query_result, find_result]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.open_bound_units", return_value={"complete_units": [opened_unit]}),
        ):
            open_result = execute_controlled_excerpt_tool(object(), open_invocation)
        self.assertFalse(open_result["terminal"])
        self.assertEqual(self.unit["text"], open_result["units"][0]["text"])

        stop_invocation = {
            **self.invocation,
            "invocation_id": "stop-inv",
            "args_json": {"action": "stop"},
        }
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query_result, find_result, open_result]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
        ):
            stopped = execute_controlled_excerpt_tool(object(), stop_invocation)
        self.assertTrue(stopped["terminal"])
        self.assertEqual(STATUS_NO_QUALIFIED_EXCERPT, stopped["publication_result"]["publication"]["status"])
        self.assertEqual([], stopped["publication_result"]["publication"]["excerpts"])

    def test_initial_stop_or_forged_select_cannot_bypass_query(self) -> None:
        for args in (
            {"action": "stop"},
            {"action": "select", "unit_refs": ["forged"]},
        ):
            invocation = {**self.invocation, "args_json": args}
            with patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[]):
                result = execute_controlled_excerpt_tool(object(), invocation)
            self.assertTrue(result["terminal"])
            self.assertEqual(TERMINAL_REASON, result["terminal_reason"])
            self.assertNotEqual(STATUS_PUBLISHED, result["publication_result"]["publication"]["status"])

    def _query_result(self) -> dict:
        state = {
            "phase": "query",
            "read_units": [],
            "open_descriptors": [],
            "browse_cursors": [{"cursor_ref": "cursor-start"}],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_request_hashes": [],
            "authorization_binding_id": "agent_run:agent-run-1:attempt-1:chat-1",
            "candidate_count": 0,
            "reading_budget": {"consumed_bytes": 0, "action_count": 1},
            "model_input_bytes": 100,
            "tool_action_count": 1,
        }
        return _result(
            phase="query",
            status="empty",
            allowed_actions=["select", "find", "stop"],
            host_state=state,
            units=[],
            navigation_contexts=[],
            incomplete={},
        )

    def _run_find(self, matches: list[dict], *, status: str) -> tuple[dict, dict]:
        query_result = self._query_result()
        invocation = {
            **self.invocation,
            "invocation_id": "find-invocation",
            "args_json": {"action": "find", "literal_keyword": "普通字面词"},
        }
        with (
            patch(
                "app.services.agent_controlled_excerpt_tool_service._prior_results",
                return_value=[query_result],
            ),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.get_settings",
                return_value=self._settings(),
            ),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.find_bound_units",
                return_value={
                    "status": status,
                    "matches": matches,
                    "truncated": False,
                    "has_more": False,
                },
            ),
        ):
            return query_result, execute_controlled_excerpt_tool(object(), invocation)

    def test_find_without_issued_refs_keeps_bounded_retry_and_browse_actions(self) -> None:
        query_result, find_result = self._run_find([], status="no_match")
        self.assertEqual([], find_result["matches"])
        self.assertEqual(["find", "open", "stop"], find_result["allowed_actions"])
        self.assertEqual(
            {"find", "open", "stop"},
            _expected_actions(
                [query_result, find_result],
                controlled_contract_policy(MEASURED_BOUNDED_CONTRACT_VERSION),
            ),
        )
        self.assertFalse(find_result["incomplete"]["absence_inference_allowed"])

        stop_invocation = {
            **self.invocation,
            "invocation_id": "stop-after-empty-find",
            "args_json": {"action": "stop"},
        }
        with (
            patch(
                "app.services.agent_controlled_excerpt_tool_service._prior_results",
                return_value=[query_result, find_result],
            ),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.get_settings",
                return_value=self._settings(),
            ),
        ):
            stopped = execute_controlled_excerpt_tool(object(), stop_invocation)
        self.assertEqual("stop", stopped["phase"])
        self.assertEqual(
            STATUS_NO_QUALIFIED_EXCERPT,
            stopped["publication_result"]["publication"]["status"],
        )
        self.assertEqual(
            "model_stopped",
            stopped["publication_result"]["retrieval_meta"]["failure_kind"],
        )

    def test_empty_find_still_rejects_old_or_empty_refs_but_allows_second_find(self) -> None:
        query_result, find_result = self._run_find([], status="no_match")
        for args in (
            {"action": "open", "unit_refs": ["query-old-ref"]},
            {"action": "open", "unit_refs": []},
        ):
            invocation = {
                **self.invocation,
                "invocation_id": "invalid-after-empty-find-" + args["action"],
                "args_json": args,
            }
            with (
                patch(
                    "app.services.agent_controlled_excerpt_tool_service._prior_results",
                    return_value=[query_result, find_result],
                ),
                patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            ):
                result = execute_controlled_excerpt_tool(object(), invocation)
            self.assertTrue(result["terminal"])
            self.assertNotEqual("published", result["publication_result"]["publication"]["status"])
            self.assertIn(
                result["publication_result"]["retrieval_meta"]["failure_kind"],
                {"agent_controlled_tool_args_invalid", "open_ref_not_issued"},
            )
        retry = {
            **self.invocation,
            "invocation_id": "second-find",
            "args_json": {"action": "find", "literal_keyword": "第二次"},
        }
        with (
            patch(
                "app.services.agent_controlled_excerpt_tool_service._prior_results",
                return_value=[query_result, find_result],
            ),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.find_bound_units",
                return_value={"status": "no_match", "matches": [], "truncated": False, "has_more": False},
            ),
        ):
            retried = execute_controlled_excerpt_tool(object(), retry)
        self.assertFalse(retried["terminal"])
        self.assertEqual("find", retried["phase"])

    def test_find_with_issued_ref_still_advertises_and_accepts_open(self) -> None:
        descriptor = {
            "open_ref": "open-1",
            "_host_identity": {"chunk_id": "chunk-1"},
        }
        query_result, find_result = self._run_find([descriptor], status="matched")
        self.assertEqual(["find", "open", "stop"], find_result["allowed_actions"])

    def test_public_allowed_actions_cannot_override_host_state_or_budget(self) -> None:
        query_result, find_result = self._run_find([], status="no_match")
        forged = {**find_result, "allowed_actions": ["open", "find", "select"]}
        policy = controlled_contract_policy(MEASURED_BOUNDED_CONTRACT_VERSION)
        self.assertEqual({"find", "open", "stop"}, _expected_actions([query_result, forged], policy))

        state = dict(find_result["_host_state"])
        state["find_matches"] = [{"open_ref": "open-1"}]
        state["reading_budget"] = {"consumed_bytes": 24_000, "action_count": 2}
        exhausted = _result(
            phase="find",
            status="matched",
            allowed_actions=["open", "stop"],
            host_state=state,
            matches=[{"open_ref": "open-1"}],
            incomplete={},
        )
        self.assertEqual({"stop"}, _expected_actions([query_result, exhausted], policy))

    def test_legacy_contract_keeps_empty_find_terminal_only(self) -> None:
        legacy = dict(self.contract)
        legacy["contract_version"] = LEGACY_CONTRACT_VERSION
        legacy["limits"] = {
            "max_model_rounds": 4,
            "max_tool_actions": 4,
            "max_source_text_bytes": 24_000,
            "max_cumulative_model_input_bytes": 96_000,
        }
        legacy_invocation = {
            **self.invocation,
            "frozen_target_json": {
                **self.invocation["frozen_target_json"],
                "controlled_publication_contract": legacy,
                "controlled_publication_contract_hash": canonical_sha256(legacy),
            },
        }
        state = {
            "phase": "find",
            "issued_units": [],
            "find_matches": [],
            "candidate_count": 0,
            "reading_budget": {"consumed_bytes": 0, "action_count": 2},
            "model_input_bytes": 100,
        }
        legacy_find = _result(
            phase="find",
            status="no_match",
            allowed_actions=["stop"],
            host_state=state,
            contract_version="default-agent-controlled-excerpt-tool/v2",
            matches=[],
            incomplete={},
        )
        legacy_invocation["args_json"] = {"action": "find", "literal_keyword": "再次"}
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._prior_results",
            return_value=[legacy_find],
        ):
            result = execute_controlled_excerpt_tool(object(), legacy_invocation)
        self.assertTrue(result["terminal"])
        self.assertEqual("selection_invalid", result["publication_result"]["publication"]["status"])

    def test_two_browse_windows_preserve_earlier_read_refs_for_final_select(self) -> None:
        query_read = {
            "status": "empty", "citeable_units": [], "navigation_contexts": [],
            "candidate_limit_truncated": False, "text_budget_exhausted": False,
            "unsupported_unit_count": 0,
        }
        start = {"cursor_ref": "cursor-start", "evidence_role": "navigation_only", "complete_unit": False, "_host_identity": {"position": -1}}
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates", return_value=([], {"retrieval_status": "complete"})),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_query_candidates_before_model", return_value=[]),
            patch("app.services.agent_controlled_excerpt_tool_service.prepare_query_read", return_value=query_read),
            patch("app.services.agent_controlled_excerpt_tool_service.issue_browse_start", return_value=start),
        ):
            query = execute_controlled_excerpt_tool(object(), self.invocation)
        self.assertEqual(["find", "open", "stop"], query["allowed_actions"])

        next_cursor = {"cursor_ref": "cursor-next", "evidence_role": "navigation_only", "complete_unit": False, "_host_identity": {"position": 0}}
        first_unit = dict(self.unit)
        first_open = {**self.invocation, "invocation_id": "open-first", "args_json": {"action": "open", "cursor_ref": "cursor-start"}}
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.browse_bound_units", return_value={"status": "opened", "complete_units": [first_unit], "has_more": True, "next_cursor": next_cursor}),
        ):
            opened_first = execute_controlled_excerpt_tool(object(), first_open)
        first_ref = opened_first["units"][0]["unit_ref"]
        self.assertIn("open", opened_first["allowed_actions"])

        second_text = "第二个必要完整段落。"
        second_unit = copy.deepcopy(self.unit)
        second_unit.update({
            "chunk_id": "chunk-2", "child_id": "chunk-2",
            "source_unit_id": "unit-2", "paragraph_id": "p-16-2",
            "text": second_text, "evidence_text_hash": _sha(second_text),
        })
        second_unit["child_identity"]["child_id"] = "chunk-2"
        second_unit["source_identity"].update({
            "source_unit_id": "unit-2", "paragraph_id": "p-16-2",
            "evidence_text_hash": _sha(second_text),
        })
        second_open = {**self.invocation, "invocation_id": "open-second", "args_json": {"action": "open", "cursor_ref": "cursor-next"}}
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query, opened_first]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.browse_bound_units", return_value={"status": "end_of_document", "complete_units": [second_unit], "has_more": False, "next_cursor": None}),
        ):
            opened_second = execute_controlled_excerpt_tool(object(), second_open)
        second_ref = opened_second["units"][0]["unit_ref"]
        self.assertEqual(2, len(opened_second["_host_state"]["read_units"]))

        select = {**self.invocation, "invocation_id": "select-both", "args_json": {"action": "select", "unit_refs": [first_ref, second_ref]}}
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[query, opened_first, opened_second]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_selected_query_units", side_effect=lambda *args, **kwargs: kwargs["selected_candidates"]),
        ):
            selected = execute_controlled_excerpt_tool(object(), select)
        self.assertEqual("published", selected["publication_result"]["publication"]["status"])
        self.assertEqual(
            [first_unit["text"], second_unit["text"]],
            [item["text"] for item in selected["publication_result"]["publication"]["excerpts"]],
        )

    def test_open_reuses_first_delivered_ref_for_same_authoritative_unit(self) -> None:
        query = self._query_result()
        first = copy.deepcopy(self.unit)
        first["candidate_id"] = "unit:first-delivery"
        query["_host_state"]["read_units"] = [first]
        query["_host_state"]["candidate_count"] = 1
        query["units"] = [{"unit_ref": first["candidate_id"]}]
        opened_copy = copy.deepcopy(self.unit)
        opened_copy.pop("candidate_id", None)
        invocation = {
            **self.invocation,
            "invocation_id": "open-repeated-authoritative-unit",
            "args_json": {"action": "open", "cursor_ref": "cursor-start"},
        }
        with (
            patch(
                "app.services.agent_controlled_excerpt_tool_service._prior_results",
                return_value=[query],
            ),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.get_settings",
                return_value=self._settings(),
            ),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.browse_bound_units",
                return_value={
                    "status": "end_of_document",
                    "complete_units": [opened_copy],
                    "has_more": False,
                    "next_cursor": None,
                },
            ),
        ):
            result = execute_controlled_excerpt_tool(object(), invocation)
        self.assertEqual("unit:first-delivery", result["units"][0]["unit_ref"])
        self.assertEqual(1, len(result["_host_state"]["read_units"]))
        self.assertEqual(1, result["_host_state"]["candidate_count"])

    def test_find_marks_same_authoritative_unit_as_already_read_across_new_locator(self) -> None:
        delivered = copy.deepcopy(self.unit)
        delivered["candidate_id"] = "unit:first-delivery"
        descriptor = {
            "open_ref": "new-authorization-bound-locator",
            "evidence_role": "navigation_only",
            "complete_unit": False,
            "_host_identity": {
                "exact_evidence_scope": delivered["exact_evidence_scope"],
                "chunk_id": delivered["chunk_id"],
                "source_unit_id": delivered["source_unit_id"],
                "evidence_text_hash": delivered["evidence_text_hash"],
            },
        }
        _mark_already_delivered_matches([descriptor], [delivered])
        self.assertEqual("unit:first-delivery", descriptor["_already_read_unit_ref"])

        query = self._query_result()
        query["_host_state"]["read_units"] = [delivered]
        query["_host_state"]["candidate_count"] = 1
        invocation = {
            **self.invocation,
            "invocation_id": "find-already-delivered",
            "args_json": {"action": "find", "literal_keyword": "完整限定原文"},
        }
        clean_descriptor = copy.deepcopy(descriptor)
        clean_descriptor.pop("_already_read_unit_ref", None)
        with (
            patch(
                "app.services.agent_controlled_excerpt_tool_service._prior_results",
                return_value=[query],
            ),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.get_settings",
                return_value=self._settings(),
            ),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.find_bound_units",
                return_value={
                    "status": "matched",
                    "matches": [clean_descriptor],
                    "truncated": False,
                    "has_more": False,
                },
            ),
        ):
            found = execute_controlled_excerpt_tool(object(), invocation)
        self.assertEqual("unit:first-delivery", found["matches"][0]["already_read_unit_ref"])
        self.assertFalse(found["matches"][0]["read_required"])
        self.assertEqual(1, len(found["_host_state"]["read_units"]))
        self.assertIn("select", found["allowed_actions"])

    def test_v14_repeated_locator_reuses_unit_without_advertising_read(self) -> None:
        delivered = copy.deepcopy(self.unit)
        delivered["candidate_id"] = "unit:first-delivery"
        descriptor = {
            "open_ref": "repeat-locator",
            "_already_read_unit_ref": "unit:first-delivery",
        }
        state = {
            "read_units": [delivered],
            "open_descriptors": [descriptor],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_budget": {"consumed_bytes": 10, "action_count": 2},
            "tool_action_count": 2,
            "delivery_mode": "",
            "scope_kind": "document_set",
        }
        policy = controlled_contract_policy(DOCTOR_TEST_CONTRACT_VERSION)
        actions = _allowed_actions_for_state("find", state, policy)
        self.assertNotIn("read", actions)
        self.assertEqual([], _pending_public_read_refs(state, policy))

    def test_v14_read_requires_concrete_gap_and_structured_revision_preserves_supported_segment(self) -> None:
        allowed = {"read"}
        with self.assertRaisesRegex(ValueError, "agent_controlled_tool_args_invalid"):
            _validate_args(
                {"action": "read", "read_ref": "read:one"},
                allowed,
                typed_action_fields=True,
                limited_explanation=True,
                isolated_reviewer_context=True,
                unified_read_ref=True,
                evidence_gap_required=True,
                structured_revision=True,
            )
        parsed = _validate_args(
            {
                "action": "read", "read_ref": "read:one",
                "evidence_gap": "尚缺注射剂型的适应证",
            },
            allowed,
            typed_action_fields=True,
            limited_explanation=True,
            isolated_reviewer_context=True,
            unified_read_ref=True,
            evidence_gap_required=True,
            structured_revision=True,
        )
        self.assertEqual("尚缺注射剂型的适应证", parsed[6])

        unit = copy.deepcopy(self.unit)
        unit["candidate_id"] = "unit:one"
        candidate = build_explanation_candidate(
            question="问题",
            segments=[
                {"text": "保留句。", "evidence_refs": ["unit:one"]},
                {"text": "错误句。", "evidence_refs": ["unit:one"]},
            ],
            read_units=[unit],
        )
        rebuilt = _apply_structured_revision(
            base_candidate_hash=candidate["candidate_hash"],
            revisions=[{
                "segment_id": "segment-2", "operation": "replace",
                "text": "修订句。", "evidence_refs": ["unit:one"],
            }],
            rejected_candidate=candidate,
            rejected_review={
                "segment_reviews": [
                    {"segment_id": "segment-1", "verdict": "supported"},
                    {"segment_id": "segment-2", "verdict": "unsupported"},
                ],
            },
        )
        self.assertEqual("保留句。", rebuilt[0]["text"])
        self.assertEqual("修订句。", rebuilt[1]["text"])

    def test_v14_workset_progress_distinguishes_reuse_and_structure_augmentation(self) -> None:
        original = copy.deepcopy(self.unit)
        original["candidate_id"] = "unit:original"
        augmented = copy.deepcopy(original)
        augmented["candidate_id"] = "unit:augmented"
        augmented["text"] += " 表头：剂型。"
        augmented["evidence_text_hash"] = _sha(augmented["text"])
        augmented["source_identity"]["evidence_text_hash"] = augmented["evidence_text_hash"]
        progress = _workset_progress(
            before=[original],
            after=[original, augmented],
            current_units=[augmented],
            navigation=[{"open_ref": "repeat", "_already_read_unit_ref": "unit:original"}],
        )
        self.assertEqual(["unit:augmented"], progress["new_complete_unit_refs"])
        self.assertEqual(["unit:augmented"], progress["structure_augmented_unit_refs"])
        self.assertEqual(["unit:original"], progress["reused_complete_unit_refs"])
        self.assertFalse(progress["semantic_sufficiency_decided"])

    def test_terminal_space_and_duplicate_read_are_host_derived(self) -> None:
        policy = controlled_contract_policy(MEASURED_BOUNDED_CONTRACT_VERSION)
        query = self._query_result()
        state = dict(query["_host_state"])
        state["reading_budget"] = {"consumed_bytes": 100, "action_count": 7}
        state["tool_action_count"] = 7
        state["read_units"] = [self.unit]
        exhausted = _result(
            phase="open", status="opened", allowed_actions=["find", "open", "select", "stop"],
            host_state=state, units=[], incomplete={},
        )
        self.assertEqual({"select", "stop"}, _expected_actions([exhausted], policy))

        query_state = dict(query["_host_state"])
        signature = canonical_sha256({"action": "find", "literal_keyword": "重复", "unit_refs": [], "cursor_ref": ""})
        query_state["reading_request_hashes"] = [signature]
        repeated_prior = _result(
            phase="open", status="opened", allowed_actions=["find", "stop"],
            host_state=query_state, units=[], incomplete={},
        )
        invocation = {**self.invocation, "invocation_id": "repeat-find", "args_json": {"action": "find", "literal_keyword": "重复"}}
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[repeated_prior]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.agent_controlled_excerpt_tool_service.find_bound_units") as find_call,
        ):
            result = execute_controlled_excerpt_tool(object(), invocation)
        find_call.assert_not_called()
        self.assertTrue(result["terminal"])
        self.assertEqual("agent_controlled_repeated_read_request", result["publication_result"]["retrieval_meta"]["failure_kind"])

    def test_measured_terminal_input_counterexample_fails_closed_before_round_eight(self) -> None:
        policy = controlled_contract_policy(MEASURED_BOUNDED_CONTRACT_VERSION)
        budget = ReadingBudget(
            max_total_bytes=24_000,
            max_actions=7,
            consumed_bytes=23_000,
            action_count=6,
        )
        state = {
            "phase": "open",
            "read_units": [self.unit],
            "open_descriptors": [],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_request_hashes": [],
            "authorization_binding_id": "binding-1",
            "candidate_count": 1,
            "reading_budget": {"consumed_bytes": 23_000, "action_count": 6},
            "model_input_bytes": 90_706,
            "tool_action_count": 7,
        }
        public = {"units": [], "incomplete": {"has_more": True}}
        probe_projection = {
            **self.invocation["host_context"],
            "terminal_request_prefix_bytes": 1,
            "terminal_request_suffix_bytes": 1,
        }
        probe_projection["context_hash"] = canonical_sha256(
            {key: value for key, value in probe_projection.items() if key != "context_hash"}
        )
        probe = {
            "contract_version": policy["tool_contract_version"],
            "ok": True,
            "status": "opened",
            "phase": "open",
            "terminal": False,
            "allowed_actions": ["select", "stop"],
            **public,
            "_host_state": state,
            "_host_state_hash": canonical_sha256(state),
        }
        encoded_part = _next_model_input_bytes(probe, probe_projection) - 2
        target_next_input = 19_535
        projection = {
            **probe_projection,
            "terminal_request_prefix_bytes": target_next_input - encoded_part - 1,
            "terminal_request_suffix_bytes": 1,
        }
        projection["context_hash"] = canonical_sha256(
            {key: value for key, value in projection.items() if key != "context_hash"}
        )
        invocation = {**self.invocation, "host_context": projection}
        result = _budgeted_result(
            object(),
            invocation=invocation,
            context=self.context,
            prior=[],
            budget=budget,
            policy=policy,
            phase="open",
            status="opened",
            allowed_actions=["select", "stop"],
            host_state=state,
            **public,
        )
        self.assertTrue(result["terminal"])
        self.assertEqual(
            STATUS_BUDGET_EXHAUSTED,
            result["publication_result"]["publication"]["status"],
        )
        trace = result["publication_result"]["retrieval_meta"]["reading_trace"]
        self.assertTrue(trace["model_input_budget_exhausted"])
        self.assertEqual(90_706, result["_host_state"]["model_input_bytes"])
        self.assertLess(23_000, 24_000)
        self.assertGreater(90_706 + target_next_input, 96_000)

    def test_doctor_policy_keeps_terminal_actions_when_only_run_total_exceeds_old_limit(self) -> None:
        policy = controlled_contract_policy(DOCTOR_TEST_CONTRACT_VERSION)
        budget = ReadingBudget(48_000, 12, consumed_bytes=23_000, action_count=6)
        state = {
            "phase": "open",
            "read_units": [self.unit],
            "open_descriptors": [],
            "browse_cursors": [],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_request_hashes": [],
            "authorization_binding_id": "binding-1",
            "candidate_count": 1,
            "reading_budget": {"consumed_bytes": 23_000, "action_count": 6},
            "model_input_bytes": 190_000,
            "tool_action_count": 7,
            "delivery_mode": "excerpt",
        }
        result = _budgeted_result(
            object(),
            invocation=self.invocation,
            context=self.context,
            prior=[],
            budget=budget,
            policy=policy,
            phase="open",
            status="opened",
            allowed_actions=["select", "stop"],
            host_state=state,
            units=[],
            incomplete={"has_more": False},
        )
        self.assertFalse(result["terminal"])
        self.assertEqual(["select", "stop"], result["allowed_actions"])
        terminal_budget = result["_host_state"]["terminal_input_budget"]
        self.assertEqual("agent-terminal-input-budget-state/v3", terminal_budget["schema_version"])
        self.assertFalse(terminal_budget["cumulative_model_input_limit_enabled"])
        self.assertEqual(192_000, terminal_budget["max_single_model_input_bytes"])
        self.assertGreater(terminal_budget["cumulative_after_terminal"], 96_000)

    def test_advertised_and_enforced_actions_share_measured_terminal_budget_state(self) -> None:
        policy = controlled_contract_policy(MEASURED_BOUNDED_CONTRACT_VERSION)
        budget = ReadingBudget(24_000, 7, consumed_bytes=100, action_count=2)
        state = {
            "phase": "open",
            "read_units": [self.unit],
            "open_descriptors": [],
            "browse_cursors": [{"cursor_ref": "next", "_host_identity": {}}],
            "opened_open_refs": [],
            "used_cursor_refs": [],
            "reading_request_hashes": [],
            "authorization_binding_id": "binding-1",
            "candidate_count": 1,
            "reading_budget": {"consumed_bytes": 100, "action_count": 2},
            "model_input_bytes": 5_000,
            "tool_action_count": 3,
        }
        result = _budgeted_result(
            object(),
            invocation=self.invocation,
            context=self.context,
            prior=[],
            budget=budget,
            policy=policy,
            phase="open",
            status="opened",
            allowed_actions=["find", "open", "select", "stop"],
            host_state=state,
            units=[],
            incomplete={"has_more": True},
        )
        self.assertFalse(result["terminal"])
        self.assertEqual(set(result["allowed_actions"]), _expected_actions([result], policy))
        terminal_budget = result["_host_state"]["terminal_input_budget"]
        self.assertTrue(terminal_budget["read_action_permitted"])
        self.assertLessEqual(terminal_budget["cumulative_after_terminal"], 96_000)

    def test_public_result_is_normalized_before_exact_terminal_budget_measurement(self) -> None:
        policy = controlled_contract_policy(MEASURED_BOUNDED_CONTRACT_VERSION)
        budget = ReadingBudget(24_000, 7, consumed_bytes=512, action_count=3)
        public = {
            "units": [
                {
                    "unit_ref": "unit:quoted",
                    "text": '窗口一：“原文”含反斜杠 \\ 与换行\n限定条件。',
                },
                {
                    "unit_ref": "unit:later",
                    "text": "窗口二：保留较早已读单元，不能只测最后窗口。",
                },
            ],
            "incomplete": {"has_more": True},
        }
        state = {
            "phase": "open",
            "read_units": list(public["units"]),
            "open_descriptors": [],
            "browse_cursors": [{"cursor_ref": "next", "_host_identity": {}}],
            "opened_open_refs": [],
            "used_cursor_refs": ["prior-cursor"],
            "reading_request_hashes": ["sha256:" + "c" * 64],
            "authorization_binding_id": "binding-1",
            "candidate_count": 2,
            "reading_budget": {"consumed_bytes": 512, "action_count": 3},
            "model_input_bytes": 0,
            "tool_action_count": 4,
        }

        probe = normalize_public_tool_result_control(
            _result(
                phase="open",
                status="opened",
                allowed_actions=["select", "stop"],
                host_state=state,
                contract_version=policy["tool_contract_version"],
                **public,
            )
        )
        self.assertEqual("continue", probe["control"])
        self.assertEqual(
            probe,
            normalize_public_tool_result_control(
                normalize_public_tool_result_control(probe)
            ),
        )
        encoded = len(
            json.dumps(
                json.dumps(
                    {key: value for key, value in probe.items() if not key.startswith("_host_")},
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ),
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        )
        exact_next_bytes = 4_877
        projection = {
            **self.invocation["host_context"],
            "terminal_request_prefix_bytes": exact_next_bytes - encoded - 1,
            "terminal_request_suffix_bytes": 1,
        }
        self.assertGreaterEqual(projection["terminal_request_prefix_bytes"], 0)
        projection["context_hash"] = canonical_sha256(
            {key: value for key, value in projection.items() if key != "context_hash"}
        )

        for label, cumulative_before, terminal in (
            ("exact_limit", 96_000 - exact_next_bytes, False),
            ("one_byte_over", 96_000 - exact_next_bytes + 1, True),
            ("old_pre_normalization_margin", 96_000 - exact_next_bytes + 25, True),
        ):
            with self.subTest(label=label):
                case_state = copy.deepcopy(state)
                case_state["model_input_bytes"] = cumulative_before
                result = _budgeted_result(
                    object(),
                    invocation={**self.invocation, "host_context": projection},
                    context=self.context,
                    prior=[],
                    budget=budget,
                    policy=policy,
                    phase="open",
                    status="opened",
                    allowed_actions=["select", "stop"],
                    host_state=case_state,
                    **public,
                )
                self.assertEqual(terminal, result["terminal"])
                if terminal:
                    self.assertEqual(
                        STATUS_BUDGET_EXHAUSTED,
                        result["publication_result"]["publication"]["status"],
                    )
                    continue
                normalized = _normalize_result("document_source_quote", result)
                self.assertEqual(result, normalized)
                self.assertEqual(
                    exact_next_bytes,
                    _next_model_input_bytes(normalized, projection),
                )
                terminal_budget = result["_host_state"]["terminal_input_budget"]
                self.assertEqual(exact_next_bytes, terminal_budget["next_terminal_input_bytes"])
                self.assertEqual(96_000, terminal_budget["cumulative_after_terminal"])
                self.assertNotIn(
                    "_host_state",
                    {key: value for key, value in result.items() if not key.startswith("_host_")},
                )

    def test_persisted_receipt_restores_cursor_read_set_and_budget(self) -> None:
        state = {
            "phase": "open",
            "read_units": [self.unit],
            "open_descriptors": [],
            "browse_cursors": [
                {
                    "cursor_ref": "cursor-next",
                    "evidence_role": "navigation_only",
                    "complete_unit": False,
                    "_host_identity": {"after_chunk_order": 8},
                }
            ],
            "opened_open_refs": [],
            "used_cursor_refs": ["cursor-start"],
            "reading_request_hashes": ["sha256:" + "c" * 64],
            "authorization_binding_id": "agent_run:agent-run-1:attempt-1:chat-1",
            "candidate_count": 1,
            "reading_budget": {"consumed_bytes": 321, "action_count": 3},
            "model_input_bytes": 12_345,
            "tool_action_count": 3,
        }
        terminal_budget = {
            "schema_version": "agent-terminal-input-budget-state/v1",
            "current_model_payload_hash": "a" * 64,
            "current_model_input_bytes": 100,
            "cumulative_before_terminal": 12_345,
            "next_terminal_input_bytes": 2_000,
            "cumulative_after_terminal": 14_345,
            "max_cumulative_model_input_bytes": 96_000,
            "read_action_permitted": True,
            "terminal_action_permitted": True,
        }
        state["terminal_input_budget"] = {
            **terminal_budget,
            "state_hash": canonical_sha256(terminal_budget),
        }
        persisted = _result(
            phase="open",
            status="opened",
            allowed_actions=["find", "open", "select", "stop"],
            host_state=state,
            units=[],
            navigation_contexts=[],
            incomplete={"has_more": True},
            contract_version=controlled_contract_policy(
                MEASURED_BOUNDED_CONTRACT_VERSION
            )["tool_contract_version"],
        )
        rows = [
            {
                "invocation_id": "prior-invocation",
                "status": "succeeded",
                "effect_committed": True,
                "result_json": persisted,
            }
        ]
        invocation = {**self.invocation, "invocation_id": "after-restart"}
        with patch(
            "app.services.agent_controlled_excerpt_tool_service.fetch_all",
            return_value=rows,
        ):
            recovered = _prior_results(
                object(), invocation, controlled_contract_policy(MEASURED_BOUNDED_CONTRACT_VERSION)
            )

        recovered_state = recovered[0]["_host_state"]
        self.assertEqual([self.unit], recovered_state["read_units"])
        self.assertEqual("cursor-next", recovered_state["browse_cursors"][0]["cursor_ref"])
        self.assertEqual(
            {"consumed_bytes": 321, "action_count": 3},
            recovered_state["reading_budget"],
        )
        self.assertEqual(12_345, recovered_state["model_input_bytes"])

    def test_existing_kb_strategy_without_external_authorization_stays_local(self) -> None:
        kwargs, audit = _controlled_retrieval_kwargs(
            "自然问题",
            {
                "controlled_retrieval_policy": {
                    "strategy": "existing_kb",
                    "semantic_external_authorized": False,
                }
            },
        )
        self.assertFalse(kwargs["semantic_enabled"])
        self.assertFalse(kwargs["prepare_query_embedding"])
        self.assertTrue(kwargs["require_preloaded_reranker"])
        self.assertEqual("not_authorized", audit["semantic_status"])
        self.assertFalse(audit["semantic_used"])

    def test_v7_executor_schema_has_one_read_handle_and_no_legacy_dual_locator(self) -> None:
        current = {**self.contract, "contract_version": CONTRACT_VERSION, "mode": LIMITED_CONTRACT_MODE}
        spec = get_default_agent_tool_specs(
            include_web_search=False, controlled_contract=current
        )[0]
        properties = spec["parameters"]["properties"]
        self.assertIn("read_ref", properties)
        self.assertNotIn("open_refs", properties)
        self.assertNotIn("cursor_ref", properties)

    def test_kb_scope_query_exposes_only_hits_but_empty_query_keeps_find_available(self) -> None:
        second = bind_controlled_excerpt_publication(
            {
                "context_type": "document_source_qa",
                "source_document_id": "doc-2",
                "document_title": "另一份公开资料.txt",
                "parse_run_id": "parse-2",
                "retrieval_projection_id": "projection-2",
                "source_file_id": "file-2",
                "source_file_sha256": _sha("file-2"),
                "document_ir_hash": _sha("ir-2"),
            }
        )
        scope = bind_controlled_excerpt_publication(
            {
                "context_type": "controlled_document_scope_qa",
                "scope_kind": "knowledge_base",
                "documents": [self.context, second],
                "document_count": 2,
                "collection_ids": [],
                "controlled_retrieval_policy": {
                    "schema_version": "controlled-document-retrieval-policy/v1",
                    "strategy": "lexical_only",
                    "semantic_external_authorized": False,
                },
            }
        )
        contract = {
            **self.contract,
            "contract_version": CONTRACT_VERSION,
            "mode": LIMITED_CONTRACT_MODE,
            "document_context": scope,
        }
        invocation = copy.deepcopy(self.invocation)
        invocation["frozen_target_json"]["controlled_publication_contract"] = contract
        invocation["frozen_target_json"]["controlled_publication_contract_hash"] = canonical_sha256(contract)
        invocation["frozen_target_json"]["controlled_output_mode"] = "excerpt"
        query_read = {
            "status": "ok",
            "citeable_units": [self.unit],
            "navigation_contexts": [],
            "candidate_limit_truncated": False,
            "text_budget_exhausted": False,
            "unsupported_unit_count": 0,
        }

        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates", return_value=([self.unit], {"retrieval_status": "complete"})),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_query_candidates_before_model", return_value=[self.unit]),
            patch("app.services.agent_controlled_excerpt_tool_service.prepare_query_read", return_value=query_read),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.issue_browse_start",
                side_effect=lambda *args, **kwargs: {
                    "cursor_ref": "cursor-" + kwargs["context"]["source_document_id"],
                    "evidence_role": "navigation_only",
                    "complete_unit": False,
                },
            ),
        ):
            query = execute_controlled_excerpt_tool(object(), invocation)

        self.assertEqual(["doc-1"], query["_host_state"]["discovered_document_ids"])
        self.assertEqual(["doc-1"], [item["document_id"] for item in query["read_refs"]])
        self.assertIn("find", query["allowed_actions"])

        empty_read = {**query_read, "status": "empty", "citeable_units": []}
        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates", return_value=([], {"retrieval_status": "complete"})),
            patch("app.services.agent_controlled_excerpt_tool_service.prepare_query_read", return_value=empty_read),
            patch("app.services.agent_controlled_excerpt_tool_service.issue_browse_start") as browse,
        ):
            empty = execute_controlled_excerpt_tool(object(), invocation)
        browse.assert_not_called()
        self.assertEqual(["find", "stop"], empty["allowed_actions"])
        self.assertNotIn("read_refs", empty)

    def test_multi_document_query_visibility_limit_is_turn_wide(self) -> None:
        second = bind_controlled_excerpt_publication(
            {
                "context_type": "document_source_qa",
                "source_document_id": "doc-2",
                "document_title": "另一份公开资料.txt",
                "parse_run_id": "parse-2",
                "retrieval_projection_id": "projection-2",
                "source_file_id": "file-2",
                "source_file_sha256": _sha("file-2"),
                "document_ir_hash": _sha("ir-2"),
            }
        )
        scope = bind_controlled_excerpt_publication(
            {
                "context_type": "controlled_document_scope_qa",
                "scope_kind": "knowledge_base",
                "documents": [self.context, second],
                "document_count": 2,
                "collection_ids": [],
                "controlled_retrieval_policy": {
                    "schema_version": "controlled-document-retrieval-policy/v1",
                    "strategy": "lexical_only",
                    "semantic_external_authorized": False,
                },
            }
        )
        contract = {
            **self.contract,
            "contract_version": CONTRACT_VERSION,
            "mode": LIMITED_CONTRACT_MODE,
            "document_context": scope,
        }
        invocation = copy.deepcopy(self.invocation)
        invocation["frozen_target_json"]["controlled_publication_contract"] = contract
        invocation["frozen_target_json"]["controlled_publication_contract_hash"] = canonical_sha256(contract)
        invocation["frozen_target_json"]["controlled_output_mode"] = "excerpt"
        candidates = []
        for index in range(7):
            unit = copy.deepcopy(self.unit)
            unit.update({
                "candidate_id": f"candidate-{index}",
                "chunk_id": f"chunk-{index}",
                "child_id": f"chunk-{index}",
                "source_unit_id": f"source-unit-{index}",
                "paragraph_id": f"paragraph-{index}",
            })
            unit["child_identity"]["child_id"] = f"chunk-{index}"
            unit["source_identity"].update({
                "source_unit_id": f"source-unit-{index}",
                "paragraph_id": f"paragraph-{index}",
            })
            candidates.append(unit)
        observed_batches: list[list[dict]] = []

        def revalidate(*_args, **kwargs):
            batch = list(kwargs["candidates"])
            observed_batches.append(batch)
            return batch

        def prepare(*_args, **kwargs):
            return {
                "status": "ok",
                "citeable_units": list(kwargs["candidates"]),
                "navigation_contexts": [],
                "candidate_limit_truncated": False,
                "text_budget_exhausted": False,
                "unsupported_unit_count": 0,
            }

        with (
            patch("app.services.agent_controlled_excerpt_tool_service._prior_results", return_value=[]),
            patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=self._settings()),
            patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates", return_value=(candidates, {"retrieval_status": "complete"})),
            patch("app.services.agent_controlled_excerpt_tool_service.revalidate_query_candidates_before_model", side_effect=revalidate),
            patch("app.services.agent_controlled_excerpt_tool_service.prepare_query_read", side_effect=prepare),
            patch(
                "app.services.agent_controlled_excerpt_tool_service.issue_browse_start",
                return_value={"cursor_ref": "cursor-doc-1", "evidence_role": "navigation_only", "complete_unit": False},
            ),
        ):
            result = execute_controlled_excerpt_tool(object(), invocation)

        self.assertEqual(5, sum(len(batch) for batch in observed_batches))
        self.assertEqual(5, len(result["units"]))
        self.assertTrue(result["incomplete"]["candidate_limit_truncated"])

    def test_invalid_last_round_uses_controlled_terminal_instead_of_false_retry(self) -> None:
        current = copy.deepcopy(self.contract)
        current["contract_version"] = CONTRACT_VERSION
        current["mode"] = LIMITED_CONTRACT_MODE
        invocation = copy.deepcopy(self.invocation)
        invocation["args_json"] = {
            "action": "find",
            "literal_keyword": "模型在最后一轮仍尝试查找",
        }
        invocation["frozen_target_json"]["controlled_publication_contract"] = current
        invocation["frozen_target_json"]["controlled_publication_contract_hash"] = canonical_sha256(current)
        invocation["frozen_target_json"]["controlled_output_mode"] = "excerpt"
        prior = [
            {
                "phase": "open",
                "terminal": False,
                "_host_state": {
                    "phase": "open",
                    "read_units": [self.unit],
                    "reading_budget": {
                        "consumed_bytes": 100,
                        "action_count": index + 1,
                    },
                    "tool_action_count": index + 1,
                    "delivery_mode": "excerpt",
                    "model_input_bytes": 10_000,
                    "terminal_input_budget": {
                        "read_action_permitted": index < 6,
                    },
                    "open_descriptors": [],
                    "browse_cursors": [],
                },
            }
            for index in range(7)
        ]
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._prior_results",
            return_value=prior,
        ):
            result = execute_controlled_excerpt_tool(object(), invocation)

        self.assertTrue(result["terminal"])
        self.assertEqual(
            STATUS_SELECTION_INVALID,
            result["publication_result"]["publication"]["status"],
        )
        self.assertEqual(
            "agent_controlled_protocol_retry_budget_exhausted",
            result["publication_result"]["retrieval_meta"]["failure_kind"],
        )

    def test_no_tool_rounds_prevent_false_retry_when_tool_count_is_lower(self) -> None:
        current = copy.deepcopy(self.contract)
        current["contract_version"] = CONTRACT_VERSION
        current["mode"] = LIMITED_CONTRACT_MODE
        invocation = copy.deepcopy(self.invocation)
        invocation["host_current_round"] = 8
        invocation["args_json"] = {"action": "explain", "segments": []}
        invocation["frozen_target_json"]["controlled_publication_contract"] = current
        invocation["frozen_target_json"]["controlled_publication_contract_hash"] = canonical_sha256(current)
        invocation["frozen_target_json"]["controlled_output_mode"] = "excerpt"
        prior = [
            {
                "phase": "open",
                "terminal": False,
                "_host_state": {
                    "phase": "open",
                    "read_units": [self.unit],
                    "reading_budget": {"consumed_bytes": 100, "action_count": index + 1},
                    "tool_action_count": index + 1,
                    "delivery_mode": "excerpt",
                    "model_input_bytes": 10_000,
                    "terminal_input_budget": {"read_action_permitted": True},
                    "open_descriptors": [],
                    "browse_cursors": [],
                },
            }
            for index in range(5)
        ]
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._prior_results",
            return_value=prior,
        ):
            result = execute_controlled_excerpt_tool(object(), invocation)
        self.assertTrue(result["terminal"])
        self.assertEqual(
            "agent_controlled_protocol_retry_budget_exhausted",
            result["publication_result"]["retrieval_meta"]["failure_kind"],
        )


if __name__ == "__main__":
    unittest.main()
