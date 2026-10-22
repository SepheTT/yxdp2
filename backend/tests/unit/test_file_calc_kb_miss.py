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
from app.services import agent_composable_parent_boundary_service as parent
from app.services.agent_completion_service import _host_source_closeout_ref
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
        self.preflight_rounds = [{"runtime_run_id": "run", "attempt_id": "attempt", "round": 4,
            "response_json": {"composable_completion_preflight": {"candidate_text": self.candidate,
                "candidate_text_hash": hashlib.sha256(self.candidate.encode()).hexdigest()}}}]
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
            "termination_eligible": True, "job_state": "terminal", "result_json": result})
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
            if "FROM agent_host_rounds" in sql:
                self.assertIn("attempt_id=%s", sql)
                self.assertIn("ORDER BY round DESC LIMIT 1", sql)
                self.assertEqual(("run", "attempt"), params)
                eligible = [r for r in self.preflight_rounds
                    if (r["runtime_run_id"], r["attempt_id"]) == params]
                return max(eligible, key=lambda r: r["round"]) if eligible else None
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
                self.assertEqual("", result["output"])
                self.assertEqual(tool.COMPOSABLE_EVIDENCE_UNAVAILABLE_TERMINAL_REASON, result["terminal_reason"])
                self.assertEqual("terminate", result["control"])
                self.assertEqual(requirement, result["completion_preflight"]["evidence_requirement"])
                self.assertEqual(canonical_sha256(result["_host_state"]), result["_host_state_hash"])
                receipt = self.finalize(result)
                self.assertEqual(self.candidate + tool.SANDBOX_FILE_CALCULATION_NOTICE, receipt["final_text"])
                self.assertEqual("default_agent_composable_ordinary_v2", receipt["finalization_kind"])
                basis = receipt["artifact_projection_json"]["sandbox_file_calculation"]
                self.assertEqual("sandbox_file_calculation", basis["delivery_basis"])
                self.assertEqual(requirement, basis["evidence_requirement"])
                self.assertEqual([{"invocation_id": "execute", "receipt_id": "execute-receipt"}],
                    basis["execution_receipts"])
                self.assertIn("execute-receipt", receipt["tool_receipt_refs"])

    def test_ordinary_approval_also_restores_exact_host_candidate_after_node_trimming(self):
        result = self.review("not_required")
        self.assertEqual(self.candidate, result["output"])
        receipt = self.finalize(result, submitted_text=result["output"].strip())
        self.assertEqual(self.candidate + tool.SANDBOX_FILE_CALCULATION_NOTICE, receipt["final_text"])
        self.assertEqual("not_required",
            receipt["artifact_projection_json"]["sandbox_file_calculation"]["evidence_requirement"])

    def test_earlier_sandbox_approval_uses_the_same_persisted_candidate(self):
        result = self.review()
        result.update(status="sandbox_file_calculation_approved",
            terminal_reason=tool.COMPOSABLE_COMPLETION_TERMINAL_REASON,
            output=self.candidate + tool.SANDBOX_FILE_CALCULATION_NOTICE)
        result["completion_preflight"].update(delivery_basis="sandbox_file_calculation",
            execution_receipts=[{"invocation_id": "execute", "receipt_id": "execute-receipt"}])
        receipt = self.finalize(result)
        self.assertEqual(result["output"], receipt["final_text"])
        self.assertEqual(4, receipt["artifact_projection_json"]["sandbox_file_calculation"]["source_round"])
        self.preflight_rounds = []
        receipt = self.finalize(result)
        self.assertNotIn("sandbox_file_calculation", receipt["artifact_projection_json"])
        self.assertNotIn(self.candidate, receipt["final_text"])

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

    def parent_result(self, choice="deliver", capacity=False):
        self.frozen.update(composable_parent_boundary_version=parent.VERSION,
            composable_parent_runtime_contract={"max_model_attempts": 8 if capacity else 48})
        invocation = {"run_id": "run", "attempt_id": "attempt", "invocation_id": "stop",
            "subject_user_id": "user", "resource_id": "chat", "host_current_round": 6,
            "frozen_target_json": self.frozen}
        with patch.object(parent, "_rows", return_value=[self.execution]), patch.object(
            parent, "fetch_all", return_value=[]), patch.object(
            tool, "_completion_preflight_secret", return_value=b"offline-filecalc"):
            local = parent.attach(object(), invocation, self.stopped["result_json"])
            args = {"action": "completion_review", "boundary_decision": choice,
                "completion_token": local["parent_boundary"]["completion_token"],
                "continuation": {"kind": "ordinary_text" if capacity else "none",
                    "request_quote": self.frozen["execution_request"] if capacity else "",
                    "required_result_refs": []}}
            rows = [self.execution, {**self.stopped, "result_json": local}]
            with patch.object(parent, "_rows", return_value=rows), patch(
                "app.services.document_composable_chat_service.require_available"):
                return parent.execute(object(), {**invocation, "host_current_round": 7}, args)

    def test_parent_deliver_uncertain_and_capacity_recover_persisted_candidate(self):
        for choice, capacity in (("deliver", False), ("uncertain", False), ("continue", True)):
            with self.subTest(choice=choice, capacity=capacity):
                result = self.parent_result(choice, capacity)
                self.assertEqual("", result["output"])
                receipt = self.finalize(result)
                expected = self.candidate + tool.SANDBOX_FILE_CALCULATION_NOTICE
                if choice != "deliver":
                    expected += "\n\n" + result["parent_unfinished_status"]
                self.assertEqual(expected, receipt["final_text"])
                basis = receipt["artifact_projection_json"]["sandbox_file_calculation"]
                self.assertEqual(4, basis["source_round"])
                self.assertEqual(hashlib.sha256(self.candidate.encode()).hexdigest(), basis["candidate_text_hash"])
                self.assertEqual(result["parent_decision"], basis["parent_decision"])
                self.assertEqual(result["terminal_reason"], basis["terminal_reason"])
                self.assertEqual([{"invocation_id": "execute", "receipt_id": "execute-receipt"}], basis["execution_receipts"])
                if capacity:
                    self.assertEqual("parent_capacity_reserved", basis["parent_decision"]["host_limit_reason"])

    def test_finalizer_ineligible_execution_or_preflight_keeps_unavailable(self):
        original_rounds = copy.deepcopy(self.preflight_rounds)
        for mutation in ("no_execution", "failed_execution", "foreign_file", "no_candidate", "hash", "empty",
                         "foreign_attempt", "foreign_run"):
            with self.subTest(mutation=mutation):
                self.preflight_rounds = copy.deepcopy(original_rounds)
                rows = copy.deepcopy([self.execution, self.stopped])
                if mutation == "no_execution": rows.pop(0)
                if mutation == "failed_execution": rows[0]["status"] = "failed"
                if mutation == "foreign_file": rows[0]["result_json"]["sandbox_input_files"][0]["file_id"] = "foreign"
                if mutation == "no_candidate": self.preflight_rounds = []
                if mutation == "hash": self.preflight_rounds[0]["response_json"]["composable_completion_preflight"]["candidate_text_hash"] = "a" * 64
                if mutation == "empty": self.preflight_rounds[0]["response_json"]["composable_completion_preflight"].update(
                    candidate_text="", candidate_text_hash=hashlib.sha256(b"").hexdigest())
                if mutation == "foreign_attempt": self.preflight_rounds[0]["attempt_id"] = "other"
                if mutation == "foreign_run": self.preflight_rounds[0]["runtime_run_id"] = "other"
                receipt = self.finalize(self.parent_result(), rows=rows, submitted_text="模型未持久化的回答")
                self.assertNotIn("sandbox_file_calculation", receipt["artifact_projection_json"])
                self.assertNotIn(self.candidate, receipt["final_text"])
                self.assertNotIn("模型未持久化的回答", receipt["final_text"])
                self.assertEqual("default_agent_composable_evidence_unavailable_v2", receipt["finalization_kind"])

    def test_latest_preflight_wins_and_invalid_latest_does_not_fall_back(self):
        newer = copy.deepcopy(self.preflight_rounds[0])
        newer["round"] = 6
        candidate = "  最近一次候选。 \n"
        newer["response_json"]["composable_completion_preflight"] = {"candidate_text": candidate,
            "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest()}
        self.preflight_rounds.append(newer)
        self.assertEqual(candidate + tool.SANDBOX_FILE_CALCULATION_NOTICE,
            self.finalize(self.parent_result())["final_text"])
        newer["response_json"]["composable_completion_preflight"]["candidate_text_hash"] = "b" * 64
        receipt = self.finalize(self.parent_result())
        self.assertNotIn("sandbox_file_calculation", receipt["artifact_projection_json"])

    def test_finalizer_published_and_fixed_document_unchanged(self):
        result = self.parent_result()
        self.stopped["result_json"]["publication_result"] = {"publication": {
            "status": "published", "publication_hash": "published", "body_markdown": "核验原文"}}
        receipt = self.finalize(result)
        self.assertIn("核验原文", receipt["final_text"])
        self.assertNotIn("sandbox_file_calculation", receipt["artifact_projection_json"])
        self.stopped["result_json"].pop("publication_result")
        self.contract["document_context"][BINDING_KEY] = {}
        self.frozen["composable_qfo_contract_hash"] = canonical_sha256(self.contract)
        receipt = self.finalize(result)
        self.assertNotIn("sandbox_file_calculation", receipt["artifact_projection_json"])
        self.assertEqual("default_agent_composable_evidence_unavailable_v2", receipt["finalization_kind"])

    def test_sandbox_host_closeout_keeps_open_task_statuses_verifiable(self):
        for result in (self.review(), self.parent_result(), self.parent_result("uncertain")):
            with self.subTest(reason=result["terminal_reason"], status=result.get("parent_unfinished_status")):
                receipt = self.finalize(result)
                terminal = {"tool_name": "document_source_quote", "job_state": "terminal", "status": "succeeded",
                    "effect_committed": True, "termination_eligible": True, "receipt_id": "review-receipt", "result_json": result}
                rows = [self.execution, terminal]
                self.assertIsNotNone(_host_source_closeout_ref(receipt, rows))
                tampered = copy.deepcopy(receipt)
                tampered["final_text"] += "篡改"
                self.assertIsNone(_host_source_closeout_ref(tampered, rows))
                self.assertIsNone(_host_source_closeout_ref(receipt, [terminal]))


if __name__ == "__main__":
    unittest.main()
