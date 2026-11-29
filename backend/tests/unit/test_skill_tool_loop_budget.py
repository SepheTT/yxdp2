"""Native loops: mock-only admission, forced finalization and citation safety."""
import copy
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.services import general_task_service as svc
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded, _compact_result, _FINAL_NO_TOOLS
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB

TOOLS = [{"type": "function", "function": {"name": "search_skill_kb",
          "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}}]


def tool_call(name="search_skill_kb", args=None):
    return {"id": "call-1", "type": "function", "function": {
        "name": name, "arguments": json.dumps(args or {"query": "question"})}}


def settings(**overrides):
    return SimpleNamespace(skill_tool_loop_max_input_tokens=60000, skill_tool_loop_max_seconds=900,
                           skill_tool_loop_finalize_reserve_seconds=120, **overrides)


class NativeLoopTests(unittest.TestCase):
    def test_total_token_policy_counts_cache_and_readmits_retries(self):
        budget = ToolLoopBudget(settings())
        budget.total_token_budget = True
        budget.use_host_direct_close_input_reserve()
        payload = budget.payload([{'role': 'user', 'content': '整份资料'}], [], {'max_tokens': 128})
        charge = budget.request_charge(payload)
        self.assertGreater(charge, estimate_tokens(payload) + 128)
        budget.max_total_input = 2 * charge - 1
        first = budget.reserve_attempt(payload)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'cumulative_input_cap'):
            budget.reserve_attempt(payload, retry_reserved=first)
        budget.record_usage(first, {'prompt_tokens': 300, 'completion_tokens': 25,
                                    'prompt_tokens_details': {'cached_tokens': 250}})
        self.assertEqual(budget.total_input, 325)
        self.assertEqual(budget.reserve_attempt(payload, retry_reserved=first), charge)
        self.assertEqual(budget.total_input, 325 + charge)

    def run_native(self, responses, *, limit=60000, rounds=1, result=None, registry=None, clock=None,
                   version=None, user_input="question"):
        seen = []
        cfg = settings()
        cfg.skill_tool_loop_max_input_tokens = limit
        executor = Mock(return_value=result or json.dumps({"content": "真实原文", "source_ref": "src1-real"}))

        def call(messages, tools, **kwargs):
            seen.append((copy.deepcopy(messages), copy.deepcopy(tools), kwargs))
            value = responses[len(seen) - 1]
            if isinstance(value, Exception):
                raise value
            return value

        with ExitStack() as stack:
            stack.enter_context(patch.object(svc, "_build_system_prompt", return_value="system"))
            stack.enter_context(patch.object(svc, "get_settings", return_value=cfg))
            stack.enter_context(patch.object(svc, "_DEFAULT_MAX_TOOL_ROUNDS", rounds))
            stack.enter_context(patch.object(svc, "_call_llm_with_tools", side_effect=call))
            if clock:
                stack.enter_context(patch("app.services.tool_loop_budget.time.monotonic", side_effect=clock))
            output = svc._execute_default(version or {}, user_input, tools=TOOLS,
                        tool_executors={"search_skill_kb": executor}, receipt_registry=registry)
        return output, seen, executor

    def test_finalized_and_normal_answers_have_same_validated_result(self):
        from backend.tests.unit.test_evidence_floors import INPUT, REQUIRE, registry
        for version, manual in (({}, False), (REQUIRE, True)):
            with self.subTest(version=version):
                answer = {'content':'总体结论：不合理\n1. 剂量：不合理，原剂量80mg。'}
                kwargs = dict(user_input=json.dumps(INPUT), version=version, registry=registry())
                normal, _, _ = self.run_native([answer], **kwargs)
                final, seen, _ = self.run_native([{'tool_calls':[tool_call()]}, answer], **kwargs)
                for key in ('output', 'output_object', 'knowledge_grounding'):
                    self.assertEqual(final.get(key), normal.get(key), key)
                self.assertEqual(final['trace']['evidence_floor'], normal['trace']['evidence_floor'])
                self.assertEqual(final['trace']['evidence_floor']['needs_manual'], manual)
                self.assertTrue(final['trace']['knowledge_grounding_audit']['served_sources'])
                self.assertEqual(seen[-1][1], [])

    def test_input_cap_stops_tools_and_finalizes(self):
        output, seen, executor = self.run_native(
            [{"tool_calls": [tool_call()]}, {"content": "已有资料的答复；其余需人工。"}],
            limit=3000, rounds=5, result=json.dumps({"content": "证据" * 5000, "source_ref": "src1-real"}))
        self.assertEqual(executor.call_count, 1)
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[-1][1], [])
        self.assertIn("tool_loop_input_cap_reached", output["warnings"])
        self.assertLessEqual(estimate_tokens(ToolLoopBudget(settings()).payload(seen[-1][0], [], seen[-1][2])), 3000)
        self.assertIn("需人工", seen[-1][0][-1]["content"])

    def test_round_cap_requires_a_toolless_final_answer(self):
        output, seen, executor = self.run_native(
            [{"tool_calls": [tool_call()]}, {"content": "final answer"}])
        self.assertEqual(output["output"], "final answer")
        self.assertEqual(executor.call_count, 1)
        self.assertEqual(seen[-1][1], [])
        self.assertIn("tool_loop_max_rounds_reached", output["warnings"])

    def test_time_reserve_stops_native_loop_after_one_tool(self):
        ticks = iter([0, 0, 0, 781])
        output, seen, executor = self.run_native(
            [{"tool_calls": [tool_call()]}, {"content": "已有资料；其余需人工。"}],
            rounds=5, clock=lambda: next(ticks, 781))
        self.assertEqual(executor.call_count, 1)
        self.assertEqual(seen[-1][1], [])
        self.assertIn("tool_loop_time_cap_reached", output["warnings"])

    def test_input_cap_mid_batch_closes_pairs_without_executing_more_tools(self):
        second = tool_call()
        second["id"] = "call-2"
        output, seen, executor = self.run_native(
            [{"tool_calls": [tool_call(), second]}, {"content": "部分结果；需人工。"}],
            rounds=5, limit=3000, result=json.dumps({"content": "资料" * 10000}))
        self.assertEqual(executor.call_count, 1)
        results = [m for m in seen[-1][0] if m["role"] == "tool"]
        self.assertEqual([m["tool_call_id"] for m in results], ["call-1", "call-2"])
        self.assertIn("tool_loop_stopped:input_cap", results[-1]["content"])
        self.assertIn("tool_loop_input_cap_reached", output["warnings"])

    def test_finalization_compacts_large_newest_result_preserving_receipt(self):
        receipt = {"retrieval_status": "complete", "id": "host-receipt", "document_id": "doc1"}
        raw = json.dumps({"retrieval_receipt": receipt, "results": [
            {"source_ref": "src1-real", "doc_id": "doc1", "chunk_id": "c1", "page_no": 7,
             "content": "a" * 30000}]})
        output, seen, _ = self.run_native([{"tool_calls": [tool_call()]}, {"content": "final"}],
                                          result=raw, limit=3000)
        compacted = json.loads(next(m["content"] for m in seen[-1][0] if m["role"] == "tool"))
        self.assertEqual(compacted["retrieval_receipt"], receipt)
        self.assertEqual(compacted["results"][0]["source_ref"], "src1-real")
        self.assertEqual(compacted["results"][0]["page_no"], 7)
        self.assertGreater(output["trace"]["tool_loop_budget"]["compressed_results"], 0)

    def test_finalization_failures_are_explicit_failed_nonempty_results(self):
        for response in (RuntimeError("private provider error"), {"content": ""},
                         {"content": "ignored", "tool_calls": [tool_call()]},
                         {"content": "partial", "finish_reason": "length"}):
            with self.subTest(response=response):
                # A tool call while closing gets one plain retry, which calls a tool again.
                retried = isinstance(response, dict) and bool(response.get("tool_calls"))
                output, seen, executor = self.run_native([{"tool_calls": [tool_call()]}, response, *[response] * retried])
                self.assertEqual(output["status"], "failed")
                self.assertEqual(svc._runtime_result_terminal_status(output), "failed")
                self.assertTrue(output["output"].strip())
                self.assertIn("tool_loop_finalize_failed", output["error"])
                self.assertNotIn("private provider error", output["output"])
                self.assertEqual(executor.call_count, 1)
                self.assertEqual(len(seen), 2 + retried)

    def test_finalization_raises_small_round_output_cap(self):
        # Real case 2026-10-08: rounds used max_tokens=2000 and the 8-item final
        # answer was truncated; the final call must allow a complete answer.
        seen = []
        def call(messages, tools, **kwargs):
            seen.append(kwargs)
            return {"content": "总体结论：合理", "finish_reason": "stop"}
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=60000))
        out = budget.finalize([{"role": "user", "content": "x"}], call_model=call,
                              kwargs={"max_tokens": 2000, "temperature": 0}, reason="input_cap")
        self.assertEqual(out["output"], "总体结论：合理")
        self.assertGreaterEqual(seen[-1]["max_tokens"], 8192)
        budget.finalize([{"role": "user", "content": "x"}], call_model=call,
                        kwargs={"max_tokens": 16000}, reason="input_cap")
        self.assertEqual(seen[-1]["max_tokens"], 16000)

    def test_normal_empty_answer_is_never_success(self):
        output, _, _ = self.run_native([{"content": "   "}])
        self.assertEqual(output["status"], "failed")
        self.assertTrue(output["output"])

    def test_tool_schema_is_counted_and_oversized_base_is_not_sent(self):
        with patch.object(svc, "_build_system_prompt", return_value="s" * 4000), \
                patch.object(svc, "get_settings", return_value=SimpleNamespace(skill_tool_loop_max_input_tokens=1000)), \
                patch.object(svc, "_call_llm_with_tools") as call:
            output = svc._execute_default({}, "question", tools=TOOLS)
        call.assert_not_called()
        self.assertEqual(output["status"], "failed")
        self.assertIn("input_cap", output["error"])

    def test_final_citations_only_adopt_this_runs_host_receipt(self):
        from backend.tests.unit.test_general_prompt_runtime_grounding import _served
        registry = HostReceiptRegistry(request_id="r", scope=SCOPE_SKILL_KB, run_id="r")
        receipt = _served(registry)
        output, _, _ = self.run_native([
            {"tool_calls": [tool_call()]},
            {"content": f"结论[[source:{receipt.source_ref}]] [[source:src999-forged]]"}], registry=registry,
            result=json.dumps({"source_ref": receipt.source_ref, "content": "妊娠期禁用该药。"}))
        self.assertEqual(len(output["knowledge_grounding"]["sources"]), 1)
        self.assertEqual(output["knowledge_grounding"]["sources"][0]["document_id"], "doc-1")
        self.assertNotIn("[[source:", output["output"])
        self.assertEqual(len(output["trace"]["knowledge_grounding_audit"]["rejected_citations"]), 1)


class BudgetTests(unittest.TestCase):
    def test_time_reserve_closes_without_tools(self):
        now = [0]
        budget = ToolLoopBudget(settings(), clock=lambda: now[0])
        now[0] = 781
        messages = [{"role": "user", "content": "question"}]
        self.assertEqual(budget.stop_reason(messages, TOOLS, {}), "time_cap")
        call = Mock(return_value={"content": "已有资料不足，需人工。"})
        closing = budget.finalize(messages, call_model=call, kwargs={}, reason="time_cap")
        self.assertEqual(closing["output"], "已有资料不足，需人工。")
        self.assertEqual(call.call_args.args[1], [])
        now[0] = 901
        call.reset_mock()
        closing = budget.finalize(messages, call_model=call, kwargs={}, reason="time_cap")
        call.assert_not_called()
        self.assertEqual(closing["status"], "failed")

    def test_a_tool_call_while_closing_gets_one_plain_retry(self):
        tool_call = {"content": "", "tool_calls": [{"id": "c", "function": {"name": "search", "arguments": "{}"}}]}
        messages = [{"role": "user", "content": "question"}]
        call = Mock(side_effect=[tool_call, {"content": "按已读资料作答。"}])
        closing = ToolLoopBudget(settings()).finalize(messages, call_model=call, kwargs={}, reason="cumulative_input_cap")
        self.assertEqual(closing["output"], "按已读资料作答。")
        self.assertTrue(closing["audit"]["tool_call_retry"])
        retried = call.call_args_list[1].args
        self.assertEqual(retried[1], [])
        self.assertIn("工具已全部关闭", retried[0][-1]["content"])
        call = Mock(side_effect=[tool_call, tool_call])
        closing = ToolLoopBudget(settings()).finalize(messages, call_model=call, kwargs={}, reason="cumulative_input_cap")
        self.assertEqual((closing["status"], closing["audit"]["failure"]), ("failed", "finalize_returned_tool_calls"))
        self.assertEqual(call.call_count, 2)  # one retry only

    def test_closing_retry_removes_tool_protocol_but_keeps_evidence_and_original_history(self):
        messages = [dict(role='user', content='检查'),
            dict(role='assistant', content='', tool_calls=[tool_call()]),
            dict(role='tool', tool_call_id='call-1', content='{"source_ref":"real","quote":"原文"}')]
        original = copy.deepcopy(messages)
        requests = []
        def call(msgs, tools, **kwargs):
            requests.append(copy.deepcopy(msgs))
            if len(requests) == 1:
                return dict(content='', tool_calls=[tool_call()])
            self.assertFalse(any(m.get('role') == 'tool' or 'tool_calls' in m or 'tool_call_id' in m for m in msgs))
            self.assertIn(messages[-1]['content'], '\n'.join(m['content'] for m in msgs))
            self.assertEqual(tools, [])
            return dict(content='基于原文提交')
        result = ToolLoopBudget(settings()).finalize(messages, call_model=call, kwargs={}, reason='findings_complete')
        self.assertEqual(result['output'], '基于原文提交')
        self.assertEqual(messages, original)
        self.assertIn('tool_calls', requests[0][1])

    def test_plain_retry_is_readmitted_after_history_rewrite(self):
        budget = ToolLoopBudget(settings())
        budget.max_total_input = 10000
        budget.max_attempts = 10
        requests = []
        def call(messages, tools, **kwargs):
            requests.append(copy.deepcopy(messages))
            budget.reserve_attempt(budget.payload(messages, tools, kwargs))
            appended = [*messages, dict(role='system', content=_FINAL_NO_TOOLS)]
            # Exactly enough for append-only growth, insufficient for a rewrite.
            growth = budget.admission_tokens(budget.payload(appended, [], kwargs))
            budget.total_input = budget.max_total_input - growth
            return dict(content='', tool_calls=[tool_call()])
        result = budget.finalize([dict(role='assistant', tool_calls=[tool_call()], content='')],
            call_model=call, kwargs={}, reason='max_steps')
        self.assertEqual(len(requests), 1)
        self.assertEqual(result['audit']['failure'], 'cumulative_input_cap')

    def test_schemas_and_complete_transport_payload_are_admitted(self):
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=2000))
        self.assertEqual(budget.stop_reason([], [{"description": "a" * 6000}], {}), "input_cap")
        with self.assertRaisesRegex(RuntimeError, "input_cap"):
            budget.admit({"messages": [], "provider_options": "a" * 6000})

    def test_compaction_keeps_cited_original_and_every_locator(self):
        raw = {"retrieval_receipt": {"id": "r", "body": "receipt"}, "results": [
            {"source_ref": "used-ref", "chunk_id": "c1", "content": "x" * 10000},
            {"source_ref": "unused-ref", "chunk_id": "c2", "content": "y" * 10000}]}
        reduced = json.loads(_compact_result(json.dumps(raw), 400, "[[source:used-ref]]"))
        self.assertEqual(reduced["results"][0], raw["results"][0])
        self.assertLess(len(reduced["results"][1]["content"]), 500)
        self.assertEqual(reduced["results"][1]["chunk_id"], "c2")
        self.assertEqual(reduced["retrieval_receipt"], raw["retrieval_receipt"])

    def test_protected_evidence_over_limit_fails_without_sending(self):
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=1500))
        messages = [{"role": "assistant", "content": "[[source:used-ref]]"},
                    {"role": "tool", "content": json.dumps({"source_ref": "used-ref", "content": "x" * 10000})}]
        original = copy.deepcopy(messages)
        call = Mock()
        closing = budget.finalize(messages, call_model=call, kwargs={}, reason="input_cap")
        call.assert_not_called()
        self.assertEqual(closing["status"], "failed")
        self.assertEqual(messages, original)

    def test_compression_keeps_prior_quote_and_token_original(self):
        raw = json.dumps({"results": [
            {"evidence_token_id": "evtk_used", "quote_text": "原文" * 6000},
            {"source_ref": "src-new", "content": "长背景" * 6000 + "\n已用原文\n" + "无关" * 6000}]})
        reduced = json.loads(_compact_result(raw, 400, "evtk_used\n已用原文"))
        self.assertEqual(reduced["results"][0]["quote_text"], "原文" * 6000)
        self.assertIn("已用原文", reduced["results"][1]["content"])


class TransportBudgetTests(unittest.TestCase):
    def setUp(self):
        self.cfg = settings(llm_enabled=True, llm_mock_mode=False, llm_api_key="test",
            model_registry_enabled="false", llm_temperature=0, llm_top_p=1, llm_max_tokens=8192,
            llm_reasoning_split=True, llm_retry_attempts=3, llm_retry_backoff_seconds=0.2,
            llm_timeout_seconds=120)
        self.target = SimpleNamespace(model_name="unit-model", qwen36_thinking_mode="provider_default",
            qwen36_thinking_source="test", url="http://127.0.0.1:1/v1/chat/completions", api_key="test",
            resolved=None, api_base="http://127.0.0.1:1")
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(svc, "get_settings", return_value=self.cfg))
        self.stack.enter_context(patch("app.llm.registry_runtime.resolve_chat_completion_target", return_value=self.target))
        self.stack.enter_context(patch("app.llm.registry_runtime.record_chat_completion_attempt"))

    def test_complete_serialized_payload_checked_before_post(self):
        self.cfg.skill_tool_loop_max_input_tokens = 2000
        budget = ToolLoopBudget(self.cfg)
        self.stack.enter_context(patch("app.llm.request_options.apply_llm_request_options",
                                side_effect=lambda payload, **_: payload.update(extra="x" * 6000)))
        with patch.object(svc, "guarded_post") as post, budget.activate():
            with self.assertRaisesRegex(RuntimeError, "input_cap"):
                svc._call_llm_with_tools([{"role": "user", "content": "question"}], TOOLS)
        post.assert_not_called()

    def test_finalization_does_not_retry_a_provider_failure(self):
        import httpx
        budget = ToolLoopBudget(self.cfg)
        response = httpx.Response(503, request=httpx.Request("POST", self.target.url))
        with patch.object(svc, "guarded_post", return_value=response) as post:
            closing = budget.finalize([{"role": "user", "content": "question"}],
                        call_model=svc._call_llm_with_tools, kwargs={}, reason="max_rounds")
        self.assertEqual(post.call_count, 1)
        self.assertNotIn("tools", post.call_args.kwargs["json"])
        self.assertEqual(closing["status"], "failed")
        self.assertIn("HTTPStatusError", closing["error"])

    def test_normal_request_timeout_preserves_finalization_reserve(self):
        import httpx
        now = [0]
        budget = ToolLoopBudget(self.cfg, clock=lambda: now[0])
        now[0] = 750
        response = httpx.Response(200, request=httpx.Request("POST", self.target.url),
            json={"choices": [{"message": {"content": "done"}, "finish_reason": "stop"}]})
        with patch.object(svc, "guarded_post", return_value=response) as post, budget.activate():
            svc._call_llm_with_tools([{"role": "user", "content": "question"}], [])
        self.assertEqual(post.call_args.kwargs["timeout"].read, 30)

    def test_request_timeout_at_reserve_becomes_host_time_cap(self):
        import httpx
        now = [0]
        budget = ToolLoopBudget(self.cfg, clock=lambda: now[0])

        def timeout(*_, **__):
            now[0] = 781
            raise httpx.ReadTimeout("timeout")

        self.cfg.llm_retry_attempts = 0
        with patch.object(svc, "guarded_post", side_effect=timeout), budget.activate():
            with self.assertRaisesRegex(RuntimeError, "time_cap"):
                svc._call_llm_with_tools([{"role": "user", "content": "question"}], [])


class DeepLoopTests(unittest.TestCase):
    def run_deep(self, response, *, input_limit=60000, max_steps=1, round_response=None,
                 version=None, user_input="question"):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from backend.tests.unit.test_deep_agent_runtime import _FakeToolRuntimeSession
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            input_dir = root / "input"
            input_dir.mkdir()
            cfg = settings(sandbox_image="test", sandbox_timeout_seconds=120,
                           storage_root=str(root), sandbox_staged_dir=root)
            cfg.skill_tool_loop_max_input_tokens = input_limit
            prefix = "app.services.deep_agent_tool_runtime_service"
            stack.enter_context(patch(prefix + ".get_settings", return_value=cfg))
            stack.enter_context(patch(prefix + ".stage_input_files", return_value=input_dir))
            stack.enter_context(patch(prefix + ".cleanup_staged_dir"))
            stack.enter_context(patch(prefix + "._persist_artifacts", side_effect=lambda _, __, artifacts: artifacts))
            stack.enter_context(patch("app.services.sandbox_backend_adapter.create_sandbox_session",
                                      return_value=_FakeToolRuntimeSession()))
            stack.enter_context(patch("app.services.sandbox_backend_adapter.resolve_effective_backend",
                                      return_value="docker"))
            seen = []

            def call(messages, tools, **kwargs):
                seen.append((copy.deepcopy(messages), copy.deepcopy(tools)))
                if tools:
                    return round_response or {"tool_calls": [tool_call("task_create", {"subject": "work"})]}
                if isinstance(response, Exception):
                    raise response
                return response

            stack.enter_context(patch.object(svc, "_call_llm_with_tools", side_effect=call))
            if round_response:
                stack.enter_context(patch(prefix + "._MAX_PROTOCOL_ERRORS", 100))
            output = run_tool_runtime_agent(run_id="budget-test", system_prompt="system", user_input=user_input,
                bound_files=[], agent_policy={"max_steps": max_steps, "task_tools_enabled": True},
                version_meta={"bundle_root_path": "/bundle", **(version or {})})
            return output, seen

    def test_finalized_and_normal_answers_use_same_evidence_floor(self):
        from backend.tests.unit.test_evidence_floors import INPUT, REQUIRE
        for version, manual in (({}, False), (REQUIRE, True)):
            with self.subTest(version=version):
                answer = {'content':'总体结论：不合理\n1. 剂量：不合理，原剂量80mg。'}
                kwargs = dict(user_input=json.dumps(INPUT), version=version)
                normal, _ = self.run_deep(answer, round_response=answer, **kwargs)
                final, seen = self.run_deep(answer, **kwargs)
                self.assertEqual(final['output'], normal['output'])
                self.assertEqual(final['output_object'], normal['output_object'])
                self.assertEqual(final['trace']['evidence_floor'], normal['trace']['evidence_floor'])
                self.assertEqual(final['trace']['evidence_floor']['needs_manual'], manual)
                self.assertEqual(seen[-1][1], [])

    def test_tool_limit_finalizes_and_keeps_task_trace(self):
        output, seen = self.run_deep({"content": "已有结果；剩余需人工。"})
        self.assertEqual(seen[-1][1], [])
        self.assertEqual(len(seen), 2)
        self.assertIn("需人工", output["output"])
        self.assertEqual(output["trace"]["tasks"][0]["subject"], "work")

    def test_large_schema_stops_before_first_call(self):
        output, seen = self.run_deep({"content": "需人工补充资料。"}, input_limit=3000)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1], [])
        self.assertIn("tool_loop_input_cap_reached", output["warnings"])

    def test_failed_finalization_has_explicit_failure_and_trace(self):
        output, seen = self.run_deep(RuntimeError("private error"))
        self.assertEqual(output["status"], "failed")
        self.assertTrue(output["output"])
        self.assertEqual(seen[-1][1], [])
        self.assertIn("tool_loop_finalize_failed", output["error"])
        self.assertEqual(output["trace"]["tasks"][0]["status"], "pending")

    def test_round_limit_finalizes_instead_of_raising(self):
        output, seen = self.run_deep({"content": "已有部分结果，需人工。"},
                                     round_response={"content": "```python\nx=1\n```"})
        self.assertEqual(len(seen), 8)
        self.assertEqual(seen[-1][1], [])
        self.assertIn("tool_loop_max_rounds_reached", output["warnings"])
