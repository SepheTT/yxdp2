"""Vision reads keep the same session scope and original answer/source receipt."""
import copy
import hashlib
import json
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_composable_chat_service as binding
from app.services import document_visual_qa_service as visual
from backend.tests.unit.test_document_composable_chat import context


class AgentDocumentVisualToolTests(unittest.TestCase):
    def setUp(self):
        self.context = context()
        self.frozen = {
            "caller_role": "member", "subject_user_id": "user", "chat_session_id": "session",
            "composable_qfo_contract": {"document_context": {
                "scope_kind": "fixed_document", binding.BINDING_KEY: self.context[binding.BINDING_KEY],
                "documents": [self.context],
            }},
        }
        self.invocation = {
            "run_id": "run", "attempt_id": "attempt", "subject_user_id": "user", "resource_id": "session",
            "frozen_target_json": self.frozen,
            "args_json": {"question": "看第5页的流程图，分支分别到哪里？", "kind": "flow"},
        }
        from app.services.agent_runtime_contracts import canonical_sha256
        self.frozen["composable_qfo_contract"].update(actor_user_id="user", chat_session_id="session")
        self.frozen["composable_qfo_contract_hash"] = canonical_sha256(self.frozen["composable_qfo_contract"])
        self.answer = {
            "contract_version": visual.VISUAL_PAGE_QA_CONTRACT, "answer_status": "answered",
            "answer_text": "图示分为两路。", "answer_markdown": "图示分为两路。",
            "raw_block_matches": [{"source_key": "visual_page_source", "page_no": 5}],
        }

    def test_dispatch_reuses_resolver_and_rechecks_scope_after_call(self):
        with patch.object(binding, "load_document_binding", return_value=self.context), patch.object(
            binding, "validate_document_scope"
        ) as validate, patch.object(visual, "resolve_visual_page_question", return_value=self.answer) as resolve:
            result = visual.execute_bound_visual_page_tool(object(), self.invocation)
        self.assertEqual(validate.call_count, 2)
        self.assertEqual(resolve.call_args.args[1], self.context)
        self.assertEqual(resolve.call_args.args[2], self.invocation["args_json"]["question"])
        self.assertEqual(result["document_grounded_answer"], self.answer)
        self.assertTrue(result["terminal"])
        self.assertEqual(result["output"], self.answer["answer_markdown"])

    def test_model_cannot_select_document_and_scope_drift_or_acl_blocks_model(self):
        for change in ("extra", "drift", "acl", "actor", "session", "contract_hash", "contract_actor"):
            invocation = copy.deepcopy(self.invocation)
            if change == "extra":
                invocation["args_json"]["source_document_id"] = "other"
            if change in {"actor", "session"}:
                invocation["subject_user_id" if change == "actor" else "resource_id"] = "other"
            if change == "contract_hash":
                invocation["frozen_target_json"]["composable_qfo_contract_hash"] = "other"
            if change == "contract_actor":
                invocation["frozen_target_json"]["composable_qfo_contract"]["actor_user_id"] = "other"
            persisted = copy.deepcopy(self.context)
            if change == "drift":
                persisted["parse_run_id"] = "other"
            with self.subTest(change=change), patch.object(binding, "load_document_binding", return_value=persisted), patch.object(
                binding, "validate_document_scope", side_effect=ValueError("FORBIDDEN") if change == "acl" else None
            ), patch.object(visual, "resolve_visual_page_question") as resolve:
                with self.assertRaises(ValueError):
                    visual.execute_bound_visual_page_tool(object(), invocation)
                resolve.assert_not_called()

    def test_post_model_version_drift_does_not_issue_answer(self):
        with patch.object(binding, "load_document_binding", side_effect=[self.context, None]), patch.object(
            binding, "validate_document_scope"
        ), patch.object(visual, "resolve_visual_page_question", return_value=self.answer):
            with self.assertRaises(ValueError):
                visual.execute_bound_visual_page_tool(object(), self.invocation)

    def test_finalization_uses_receipt_answer_and_revalidates_original_source(self):
        row = {"tool_name": "document_read_visual_page", "status": "succeeded", "effect_committed": True,
               "result_json": {"document_grounded_answer": self.answer}}
        with patch.object(binding, "load_document_binding", return_value=self.context), patch.object(
            binding, "validate_document_scope"
        ), patch.object(visual, "validate_visual_page_source") as check:
            answer = visual.revalidate_bound_visual_tool_answer(
                object(), frozen=self.frozen, session_id="session", user_id="user", rows=[row])
            self.assertEqual(answer, self.answer)
            check.assert_called_once_with(unittest.mock.ANY, source=self.answer["raw_block_matches"][0],
                                          document_contexts=[self.context])
            check.side_effect = ValueError("document_source_hash_mismatch")
            with self.assertRaisesRegex(ValueError, "hash_mismatch"):
                visual.revalidate_bound_visual_tool_answer(
                    object(), frozen=self.frozen, session_id="session", user_id="user", rows=[row])

    def test_failed_receipt_cannot_publish_answer(self):
        row = {"tool_name": "document_read_visual_page", "status": "failed", "effect_committed": False,
               "result_json": {"document_grounded_answer": self.answer}}
        with self.assertRaises(ValueError):
            visual.revalidate_bound_visual_tool_answer(
                object(), frozen=self.frozen, session_id="session", user_id="user", rows=[row])

    def test_real_finalizer_branch_ignores_parent_prose_and_discloses_open_tasks(self):
        from app.services import agent_default_finalizer_service as finalizer
        from app.services.agent_runtime_contracts import canonical_domain_hash
        candidate = "伪造的另一份文档结论"
        result = {"terminal": True, "control": "terminate", "terminal_reason": visual.DOCUMENT_VISUAL_QA_TASK,
                  "document_grounded_answer": self.answer, "output": self.answer["answer_markdown"]}
        row = {"tool_name": "document_read_visual_page", "receipt_id": "visual-receipt",
               "status": "succeeded", "effect_committed": True, "termination_eligible": True,
               "job_state": "terminal", "result_json": result}
        body = {"schema_version": "agent-runtime.v1", "request_id": "request", "request_hash": "",
                "attempt_id": "attempt", "candidate_text": candidate,
                "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
                "tool_receipt_refs": ["visual-receipt"], "model_receipt_refs": ["model"]}
        body["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", body)
        host = {"attempt_id": "attempt", "runtime_profile": "default_agent_v1", "run_state": "active",
                "session_state": "active", "state": "active", "chat_session_id": "session",
                "bound_subject_user_id": "user", "runtime_session_id": "runtime-session", "frozen_target_json": self.frozen}

        def fetch(_conn, sql, params=()):
            if "SELECT host.*" in sql:
                return host
            if "agent_registers" in sql:
                return {"value": {"tasks": [{"title": "另一项正文核实", "status": "pending"}]}}
            if "INSERT INTO assistant_finalization_receipts" in sql:
                names = ["receipt_id", "request_id", "request_hash", "run_id", "attempt_id", "finalization_kind",
                         "final_text", "final_text_hash", "artifact_projection_json", "evidence_refs",
                         "tool_receipt_refs", "model_receipt_refs", "created_at"]
                receipt = dict(zip(names, params))
                for key in names[8:12]:
                    receipt[key] = json.loads(receipt[key])
                return receipt
            return None

        with ExitStack() as stack:
            for name, value in (("_tool_rows", [row]), ("_model_refs", (["model"], True)),
                                ("_host_registry", (None, [])), ("_artifact_projection", {}),
                                ("get_settings", SimpleNamespace(agent_runtime_pg_schema="agent_runtime"))):
                stack.enter_context(patch.object(finalizer, name, return_value=value))
            stack.enter_context(patch.object(finalizer, "fetch_one", side_effect=fetch))
            stack.enter_context(patch.object(binding, "load_document_binding", return_value=self.context))
            stack.enter_context(patch.object(binding, "validate_document_scope"))
            stack.enter_context(patch.object(visual, "validate_visual_page_source"))
            receipt = finalizer.finalize_default_agent_assistant(object(), run_id="run", body=body, allow_default_agent=True)
        self.assertNotIn(candidate, receipt["final_text"])
        self.assertIn(self.answer["answer_markdown"], receipt["final_text"])
        self.assertIn("尚未逐项确认完成：另一项正文核实", receipt["final_text"])
        display = receipt["artifact_projection_json"]["document_grounded_answer"]
        self.assertEqual(display["answer_status"], "partial")
        self.assertIn("尚未逐项确认完成", display["answer_markdown"])
        self.assertEqual(display["raw_block_matches"], self.answer["raw_block_matches"])
        from app.services.agent_completion_service import _host_source_closeout_ref
        self.assertEqual(_host_source_closeout_ref(receipt, [row]), "visual_source_closeout:visual-receipt")
        for change in ("prose", "kind", "receipt", "answer"):
            changed = copy.deepcopy(receipt)
            if change == "prose": changed["final_text"] = candidate
            if change == "kind": changed["finalization_kind"] = "default_agent_kb_v2"
            if change == "receipt": changed["artifact_projection_json"]["document_visual_read_receipt"]["receipt_id"] = "other"
            if change == "answer": changed["artifact_projection_json"]["document_grounded_answer"]["answer_markdown"] = candidate
            with self.subTest(change=change):
                self.assertIsNone(_host_source_closeout_ref(changed, [row]))

    def test_visual_tool_is_registered_for_async_gateway_only_when_frozen(self):
        from app.services.agent_runtime_async_tool_service import ASYNC_TOOL_NAMES
        self.assertIn("document_read_visual_page", ASYNC_TOOL_NAMES)
