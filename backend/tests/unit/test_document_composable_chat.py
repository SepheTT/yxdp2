"""Fixed evidence/dispatch contracts only; these mocks are not real runtime tests."""
import copy
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import document_composable_chat_service as service
from app.services import agent_controlled_excerpt_contract_service as contracts
from app.services import agent_controlled_excerpt_tool_service as tools
from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs, NODE_LOCAL_TOOLS
from app.services.agent_runtime_contracts import canonical_sha256
from backend.tests.unit import test_agent_composable_qfo_integration as fixtures


def context():
    return service.bind_document_context({
        "context_type": "document_source_qa", "source_owner_type": "library_document",
        "library_file_id": "file1", "source_file_id": "file1", "source_file_sha256": "sha256:file",
        "document_id": "doc1", "document_title": "Constructed document", "source_document_id": "doc1", "parse_run_id": "parse1",
        "retrieval_projection_id": "proj1", "document_ir_hash": "sha256:ir",
    })


class DocumentComposableTests(unittest.TestCase):
    def test_fixed_document_writing_guidance_preserves_qualifiers_without_duplicate_summary(self):
        # Guard against the fixed-document prompt contradicting QFO writing rules.
        for rule in (
            "State each\ndistinct evidence gap once",
            "Omit a summary that adds no new supported distinction or synthesis",
            "Preserve distinct conditions, exceptions and conflicts",
            "locators remain in the reviewed answer",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, service.DOCUMENT_PROMPT)

    def test_scope_hash_survives_json_and_detects_each_identity_change(self):
        import json
        bound = context()
        self.assertEqual(bound, service.document_binding(json.dumps(bound)))
        for key in service.IDENTITY_KEYS:
            changed = copy.deepcopy(bound)
            changed[key] += "other"
            with self.subTest(key=key), self.assertRaises(ValueError):
                service.document_binding(changed)

    def test_legacy_and_ordinary_ingress_unchanged_new_binding_native(self):
        from app.api.v1.chat import _classify_chat_message_ingress
        bound = {"runtime_kind": "pi_v1", "document_context_json": context()}
        self.assertEqual("pi_ordinary", _classify_chat_message_ingress(bound))
        old = copy.deepcopy(bound)
        del old["document_context_json"][service.BINDING_KEY]
        self.assertEqual("unsupported", _classify_chat_message_ingress(old))
        old["runtime_kind"] = "legacy"
        self.assertEqual("document", _classify_chat_message_ingress(old))
        self.assertEqual("pi_ordinary", _classify_chat_message_ingress({"runtime_kind": "pi_v1"}))

    def test_omitted_request_scope_keeps_binding_but_cannot_expand(self):
        values = dict(file_ids=[], referenced_file_ids=[], selected_collection_ids=[],
                      selected_document_ids=[], requested_skill_id=None, requested_skill_version_id=None,
                      selection_source_turn_id=None)
        service.validate_request_scope(context(), SimpleNamespace(**values))
        for key in values:
            with self.subTest(key=key), self.assertRaises(ValueError):
                service.validate_request_scope(context(), SimpleNamespace(**{**values, key: ["other"]}))

    def test_scope_revalidates_acl_and_active_version_and_disabled_never_falls_back(self):
        with patch.object(service, "require_available"), patch(
            "app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc1"]
        ), patch("app.services.document_distillation_lifecycle_service.validate_pinned_source_context") as validate:
            service.validate_document_scope(object(), context(), user_id="user1", is_admin=False)
            validate.assert_called_once_with(unittest.mock.ANY, context())
            validate.side_effect = ValueError("document_source_context_mismatch")
            with self.assertRaisesRegex(ValueError, "context_mismatch"):
                service.validate_document_scope(object(), context(), user_id="user1", is_admin=False)
        with patch.object(service, "require_available"), patch(
            "app.services.library_access_service.resolve_readable_doc_ids", return_value=[]
        ), self.assertRaisesRegex(ValueError, "FORBIDDEN"):
            service.validate_document_scope(object(), context(), user_id="user1", is_admin=False)
        with patch.object(contracts, "composable_qfo_runtime_available", return_value=False), self.assertRaisesRegex(ValueError, "unavailable"):
            service.require_available()

    def test_dispatch_cannot_drop_or_substitute_persisted_binding(self):
        with patch.object(service, "load_document_binding", return_value=context()), patch.object(service, "require_available"):
            self.assertEqual(context(), service.validate_dispatch_binding(object(), session_id="s", dispatch={"document_composable_context": context()}))
            for dispatch in ({}, {"document_composable_context": {}}):
                with self.assertRaisesRegex(ValueError, "drift"):
                    service.validate_dispatch_binding(object(), session_id="s", dispatch=dispatch)

    def test_same_catalog_projection_constrains_fixed_entry_not_ordinary_skill(self):
        names = lambda **kw: {s["name"] for s in get_default_agent_tool_specs(include_web_search=True, **kw)}
        fixed = names(composable_qfo=True, fixed_document=True)
        self.assertEqual(NODE_LOCAL_TOOLS | {"document_source_quote", "document_read_visual_page"}, fixed)
        self.assertNotIn("document_read_visual_page", names(composable_qfo=True))
        self.assertIn("run_skill", names(composable_qfo=True))
        self.assertIn("web_fetch", names(composable_qfo=True))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            names(fixed_document=True)

    def test_contract_does_not_select_latest_or_omit_pinned_member(self):
        with patch.object(service, "validate_document_scope") as validate, patch.object(contracts, "composable_qfo_runtime_available", return_value=True), patch(
            "app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc1", "other"]
        ), patch.object(contracts, "resolve_library_document_chat_context") as latest, patch.object(contracts, "fetch_all") as broad:
            contract = contracts.build_composable_qfo_contract(object(), chat_session_id="s", actor_user_id="u", is_admin=False, kb_scope={}, pinned_document_context=context())
            # New contracts add only the per-document figure text grant to the pinned member.
            from app.services.document_structure_contract import FIGURE_TEXT_POLICY
            self.assertEqual([{**context(), "figure_text_policy": FIGURE_TEXT_POLICY}], contract["document_context"]["documents"])
            self.assertEqual("fixed_document", contract["document_context"]["scope_kind"])
            from app.services.document_source_quote_publication_service import controlled_excerpt_binding_state
            self.assertEqual("bound", controlled_excerpt_binding_state(contract["document_context"]))
            latest.assert_not_called()
            broad.assert_not_called()
            validate.assert_called_once()

    def test_zero_tool_not_required_continues_and_guarded_publication_terminates(self):
        base = fixtures.AgentComposableQfoIntegrationTests()
        base.setUp()
        invocation = copy.deepcopy(base.invocation)
        contract = invocation["frozen_target_json"]["composable_qfo_contract"]
        contract["document_context"][service.BINDING_KEY] = context()[service.BINDING_KEY]
        invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(contract)
        candidate = "Unreviewed source claim"
        with patch.object(service, "require_available"), patch.object(tools, "get_settings", return_value=SimpleNamespace(jwt_secret="x" * 64)):
            preflight = tools.composable_completion_preflight_context(run_id="run-1", attempt_id="attempt-1", frozen_target=invocation["frozen_target_json"], candidate_text=candidate, candidate_text_hash=hashlib.sha256(candidate.encode()).hexdigest(), current_round=1, tool_rows=[])
            invocation.update(host_current_round=2, args_json={"action": "completion_review", "completion_token": preflight["review_context"]["completion_token"], "evidence_requirement": "not_required"})
            with patch.object(tools, "fetch_one", return_value={"response_json": {"composable_completion_preflight": preflight["_host_preflight_state"]}}), patch.object(tools, "_completed_composable_qfo_status", return_value=None) as completed:
                result = tools.execute_controlled_excerpt_tool(object(), invocation)
                self.assertFalse(result["terminal"])
                self.assertEqual(["query"], result["allowed_actions"])
                self.assertEqual("not_required", result["_host_state"]["reported_evidence_requirement"])
                self.assertNotIn(candidate, str(result))
                completed.return_value = "published"
                result = tools.execute_controlled_excerpt_tool(object(), invocation)
                self.assertTrue(result["terminal"])
                self.assertEqual("", result["output"])
                self.assertEqual(tools.COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON, result["terminal_reason"])
