"""Host delivery regression with fixed receipts; no provider or database evidence."""
import copy
from contextlib import ExitStack
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import agent_default_finalizer_service as finalizer
from app.services.agent_controlled_excerpt_contract_service import (
    COMPOSABLE_DELIVERY_CONTRACT_VERSION,
    controlled_contract_policy,
)
from app.services.agent_runtime_contracts import canonical_domain_hash, canonical_sha256
from app.services.document_composable_chat_service import BINDING_KEY


class FileCalculationKbMissTests(unittest.TestCase):
    def setUp(self):
        self.policy = controlled_contract_policy(COMPOSABLE_DELIVERY_CONTRACT_VERSION)
        self.contract = {
            "contract_version": COMPOSABLE_DELIVERY_CONTRACT_VERSION,
            "chat_session_id": "chat", "actor_user_id": "user",
            "document_context": {"context_type": "knowledge_base_scope",
                "delivery_requirement": {"schema_version": "composable-delivery-requirement/v1",
                    "mode": "explanation"}},
        }
        self.frozen = {
            "composable_qfo_enabled": True, "composable_qfo_contract": self.contract,
            "composable_qfo_contract_hash": canonical_sha256(self.contract),
            "runtime_file_ids": ["file"], "execution_request": "统计上传文件并给出建议",
        }
        self.candidate = "  文件共 2 行，合计 30。\n\n解释和建议：请复核异常值。 \n"
        self.execution = {
            "invocation_id": "execute", "receipt_id": "execute-receipt",
            "tool_name": "execute_command", "status": "succeeded", "effect_committed": True,
            "result_json": {"ok": True, "exit_code": 0, "stdout": "count=2,total=30",
                "sandbox_input_files": [{"file_id": "file", "path": "/input/data.csv"}]},
        }
        state = {"phase": "stop"}
        self.stopped = {
            "invocation_id": "stop", "receipt_id": "stop-receipt",
            "tool_name": "document_source_quote", "status": "succeeded", "effect_committed": True,
            "result_json": {"contract_version": self.policy["tool_contract_version"],
                "phase": "stop", "local_completion": True, "terminal": False,
                "_host_state": state, "_host_state_hash": canonical_sha256(state)},
        }

    def review(self, requirement="uncertain", rows=None):
        rows = [self.execution, self.stopped] if rows is None else rows
        invocation = {
            "run_id": "run", "attempt_id": "attempt", "invocation_id": "review",
            "subject_user_id": "user", "resource_id": "chat", "host_current_round": 5,
            "frozen_target_json": self.frozen, "_test_prior_tool_rows": rows,
        }
        with patch.object(tool, "get_settings", return_value=SimpleNamespace(jwt_secret="x" * 64)):
            preflight = tool.composable_completion_preflight_context(
                run_id="run", attempt_id="attempt", frozen_target=self.frozen,
                candidate_text=self.candidate,
                candidate_text_hash=hashlib.sha256(self.candidate.encode()).hexdigest(),
                current_round=4, tool_rows=rows,
            )
            invocation["args_json"] = {
                "action": "completion_review", "evidence_requirement": requirement,
                "delivery_coverage": "partial",
                "completion_token": preflight["review_context"]["completion_token"],
            }
            with patch.object(tool, "fetch_one", return_value={"response_json": {
                "composable_completion_preflight": preflight["_host_preflight_state"]}}), patch(
                "app.services.document_composable_chat_service.require_available"):
                return tool.execute_controlled_excerpt_tool(object(), invocation)

    def finalize(self, result, rows=None, submitted_text=None):
        rows = copy.deepcopy([self.execution, self.stopped] if rows is None else rows)
        rows.append({"invocation_id": "review", "receipt_id": "review-receipt",
            "tool_name": "document_source_quote", "status": "succeeded", "effect_committed": True,
            "termination_eligible": True, "result_json": result})
        candidate = result["output"] if submitted_text is None else submitted_text
        body = {
            "schema_version": "agent-runtime.v1", "request_id": "finalize", "request_hash": "",
            "attempt_id": "attempt", "candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
            "tool_receipt_refs": [row["receipt_id"] for row in rows], "model_receipt_refs": ["model"],
        }
        body["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", body)
        host = {"attempt_id": "attempt", "runtime_profile": "default_agent_v1", "run_state": "active",
            "session_state": "active", "state": "active", "chat_session_id": "chat",
            "frozen_target_json": self.frozen}

        def fetch(_conn, sql, params=()):
            if "SELECT host.*" in sql:
                return host
            if "INSERT INTO assistant_finalization_receipts" in sql:
                names = ["receipt_id", "request_id", "request_hash", "run_id", "attempt_id",
                    "finalization_kind", "final_text", "final_text_hash", "artifact_projection_json",
                    "evidence_refs", "tool_receipt_refs", "model_receipt_refs", "created_at"]
                receipt = dict(zip(names, params))
                for key in names[8:12]:
                    receipt[key] = json.loads(receipt[key])
                return receipt
            return None

        with ExitStack() as stack:
            stack.enter_context(patch.object(finalizer, "fetch_one", side_effect=fetch))
            stack.enter_context(patch.object(finalizer, "_tool_rows", return_value=rows))
            stack.enter_context(patch.object(finalizer, "_model_refs", return_value=(["model"], True)))
            stack.enter_context(patch.object(finalizer, "_host_registry", return_value=(None, [])))
            stack.enter_context(patch.object(finalizer, "_artifact_projection", return_value={}))
            stack.enter_context(patch.object(finalizer, "capability_status_for_finalization", return_value=None))
            stack.enter_context(patch(
                "app.services.document_source_quote_publication_service.validate_controlled_excerpt_result_for_commit",
                side_effect=lambda value, **kw: value))
            stack.enter_context(patch(
                "app.services.document_source_quote_publication_service.revalidate_controlled_excerpt_sources_for_commit",
                side_effect=lambda conn, value, **kw: value))
            return finalizer.finalize_default_agent_assistant(
                object(), run_id="run", body=body, allow_default_agent=True)

    def test_uncertain_and_required_deliver_exact_candidate_notice_and_receipt_ids(self):
        for requirement in ("uncertain", "required"):
            with self.subTest(requirement=requirement):
                result = self.review(requirement)
                self.assertEqual(self.candidate + tool.SANDBOX_FILE_CALCULATION_NOTICE, result["output"])
                self.assertEqual(tool.COMPOSABLE_COMPLETION_TERMINAL_REASON, result["terminal_reason"])
                self.assertEqual("terminate", result["control"])
                self.assertEqual(requirement, result["completion_preflight"]["evidence_requirement"])
                self.assertEqual(canonical_sha256(result["_host_state"]), result["_host_state_hash"])
                receipt = self.finalize(result)
                self.assertEqual(result["output"], receipt["final_text"])
                self.assertEqual("default_agent_composable_ordinary_v2", receipt["finalization_kind"])
                basis = receipt["artifact_projection_json"]["sandbox_file_calculation"]
                self.assertEqual("sandbox_file_calculation", basis["delivery_basis"])
                self.assertEqual(requirement, basis["evidence_requirement"])
                self.assertEqual([{"invocation_id": "execute", "receipt_id": "execute-receipt"}],
                    basis["execution_receipts"])
                self.assertIn("execute-receipt", receipt["tool_receipt_refs"])

    def test_unavailable_publication_object_does_not_replace_calculation(self):
        self.stopped["result_json"]["publication_result"] = {"publication": {
            "status": "no_qualified_excerpt", "publication_hash": "unavailable",
            "mode": "controlled_limited_source_explanation", "body_markdown": "未取得合格原文"}}
        result = self.review()
        receipt = self.finalize(result)
        self.assertEqual(self.candidate + tool.SANDBOX_FILE_CALCULATION_NOTICE, receipt["final_text"])
        self.assertNotIn("未取得合格原文", receipt["final_text"])

    def test_missing_or_ineligible_execution_keeps_original_unavailable_output(self):
        invalid = [None, {"status": "failed"}, {"effect_committed": False}, {"receipt_id": None},
            {"result_json": {**self.execution["result_json"], "exit_code": 1}},
            {"result_json": {**self.execution["result_json"], "sandbox_input_files": [
                {"file_id": "file"}, {"file_id": "another-turn"}]}}]
        for change in invalid:
            with self.subTest(change=change):
                rows = [self.stopped] if change is None else [{**self.execution, **change}, self.stopped]
                result = self.review(rows=rows)
                self.assertEqual("", result["output"])
                self.assertEqual(tool.COMPOSABLE_EVIDENCE_UNAVAILABLE_TERMINAL_REASON, result["terminal_reason"])
                self.assertNotIn("delivery_basis", result["completion_preflight"])

    def test_unfinished_reading_still_requires_query(self):
        result = self.review(rows=[self.execution])
        self.assertFalse(result["terminal"])
        self.assertEqual(["query"], result["allowed_actions"])

    def test_completion_loads_all_receipts_in_current_attempt_causal_order(self):
        rows = [self.execution, self.stopped]
        with patch("app.services.agent_tool_causal_order_service.causally_ordered_tool_rows",
                   return_value=rows) as read:
            actual = tool._composable_completion_tool_rows(SimpleNamespace(), {
                "run_id": "run", "attempt_id": "attempt", "invocation_id": "review"})
        self.assertEqual(rows, actual)
        self.assertEqual({"run_id": "run", "attempt_id": "attempt", "exclude_invocation_id": "review"},
            read.call_args.kwargs)

    def test_published_and_fixed_document_paths_are_unchanged(self):
        self.stopped["result_json"]["publication_result"] = {"publication": {
            "status": "published", "publication_hash": "published", "body_markdown": "核验原文"}}
        result = self.review()
        self.assertEqual("", result["output"])
        self.assertEqual(tool.COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON, result["terminal_reason"])
        # Even a later unpublished task must not change existing publications.
        published = copy.deepcopy(self.stopped)
        self.stopped["result_json"].pop("publication_result")
        result = self.review(rows=[self.execution, published, self.stopped])
        self.assertEqual("", result["output"])
        self.contract["document_context"][BINDING_KEY] = {}
        self.frozen["composable_qfo_contract_hash"] = canonical_sha256(self.contract)
        result = self.review()
        self.assertEqual("", result["output"])
        self.assertNotIn("delivery_basis", result["completion_preflight"])

    def test_finalizer_rejects_tampered_output_hash_receipts_and_missing_reading(self):
        original = self.review()
        for mutation in ("output", "submitted_text", "notice", "candidate_hash", "no_execution", "foreign_file",
                         "receipt_id", "no_reading", "published", "fixed_document"):
            with self.subTest(mutation=mutation):
                result = copy.deepcopy(original)
                rows = copy.deepcopy([self.execution, self.stopped])
                submitted_text = None
                if mutation == "output":
                    result["output"] = "篡改" + result["output"]
                elif mutation == "submitted_text":
                    submitted_text = "请求中的篡改回答" + result["output"]
                elif mutation == "notice":
                    result["output"] = self.candidate + "\n\n模型自行写的说明"
                elif mutation == "candidate_hash":
                    result["completion_preflight"]["candidate_text_hash"] = "a" * 64
                elif mutation == "no_execution":
                    rows.pop(0)
                elif mutation == "foreign_file":
                    rows[0]["result_json"]["sandbox_input_files"][0]["file_id"] = "foreign"
                elif mutation == "receipt_id":
                    result["completion_preflight"]["execution_receipts"][0]["receipt_id"] = "forged"
                elif mutation == "no_reading":
                    rows.pop()
                elif mutation == "published":
                    rows[-1]["result_json"]["publication_result"] = {"publication": {"status": "published"}}
                elif mutation == "fixed_document":
                    self.contract["document_context"][BINDING_KEY] = {}
                    self.frozen["composable_qfo_contract_hash"] = canonical_sha256(self.contract)
                with self.assertRaises(finalizer.AgentAssistantFinalizationError):
                    self.finalize(result, rows=rows, submitted_text=submitted_text)


if __name__ == "__main__":
    unittest.main()
