from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
    DEFAULT_AGENT_VERSION_ID,
)
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult
from app.services.tool_runtime.run_tool_context import RunToolContext


def _tool_call() -> dict:
    return {
        "id": "call-search-kb",
        "function": {
            "name": "search_skill_kb",
            "arguments": json.dumps({"query": "PPI"}, ensure_ascii=False),
        },
    }


def _terminal_payload(answerability: str | None) -> dict:
    failed = answerability is None
    decision_status = "schema_invalid" if failed else "ok"
    return {
        "ok": not failed,
        "terminal": True,
        "terminal_reason": "default_agent_kb_v2",
        "status": "failed" if failed else "success",
        "output": "本轮证据判定失败。" if failed else f"host rendered {answerability}",
        "error": "default_agent_kb_v2_schema_invalid" if failed else "",
        "contract_version": "default_agent_kb_decision_v2",
        "decision_status": decision_status,
        "answerability": answerability,
        "trace_step": {
            "step": "default_agent_kb_grounding_v2_finalize",
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": decision_status,
            "answerability": answerability,
            "checked_candidate_ids": ["c-1"],
            "omitted_candidate_count": 0,
            "corpus_conflict_exhaustive": False,
        },
    }


def _builder(payload: dict) -> ToolBuilder:
    return ToolBuilder(
        schema={"type": "function", "function": {"name": "search_skill_kb"}},
        build_executor=lambda _run_ctx, _dispatch_ctx: (
            lambda _args: ToolDispatchResult(dict(payload))
        ),
    )


class _HostConn:
    def execute(self, *_args, **_kwargs):
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class DefaultAgentKbGroundingV2RunnerTests(unittest.TestCase):
    @patch("app.services.deep_agent_tool_runtime_service.audit_kb_citations")
    @patch("app.services.deep_agent_tool_runtime_service._default_agent_direct_rag_output")
    @patch("app.services.deep_agent_tool_runtime_service.cleanup_staged_dir")
    @patch("app.services.deep_agent_tool_runtime_service.stage_input_files")
    @patch("app.services.sandbox_backend_adapter.create_sandbox_session")
    @patch("app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool")
    @patch("app.services.general_task_service._call_llm_with_tools")
    @patch("app.services.deep_agent_tool_runtime_service.get_settings")
    def test_all_v2_terminal_states_exit_without_final_llm_or_legacy_postprocessing(
        self,
        mock_settings,
        mock_call_llm,
        mock_build_kb_tool,
        mock_create_session,
        mock_stage_input,
        _mock_cleanup,
        mock_legacy_rag_finalize,
        mock_legacy_citation_audit,
    ) -> None:
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        states = ["direct", "partial", "none", "needs_clarification", "conflict", None]
        with tempfile.TemporaryDirectory() as tmpdir:
            staged_root = Path(tmpdir)
            input_dir = staged_root / "input"
            input_dir.mkdir()
            mock_settings.return_value = SimpleNamespace(
                sandbox_image="skill-runtime:latest",
                sandbox_timeout_seconds=120,
                storage_root=str(staged_root),
                sandbox_staged_dir=staged_root,
                tool_runtime_evidence_tokens_enabled=False,
                feature_default_agent_kb_grounding_v2=True,
            )
            mock_stage_input.return_value = input_dir
            mock_create_session.side_effect = AssertionError(
                "sandbox should not start for Default Agent KB v2"
            )

            for index, answerability in enumerate(states):
                with self.subTest(answerability=answerability):
                    payload = _terminal_payload(answerability)
                    mock_build_kb_tool.return_value = _builder(payload)
                    mock_call_llm.reset_mock()
                    mock_call_llm.return_value = {
                        "content": "",
                        "tool_calls": [_tool_call()],
                    }
                    result = run_tool_runtime_agent(
                        run_id=f"run-default-agent-kb-v2-{index}",
                        system_prompt="system",
                        user_input="search kb",
                        bound_files=[],
                        agent_policy={"max_steps": 4},
                        version_meta={
                            "skill_id": DEFAULT_AGENT_SKILL_ID,
                            "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                            "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                            "bundle_root_path": "/bundle",
                            "tool_runtime_tools_json": json.dumps({
                                "schema_version": "tool_runtime_tools_v1",
                                "enabled_tools": ["search_skill_kb"],
                            }),
                        },
                        run_tool_context=RunToolContext.from_run(
                            run_id=f"run-default-agent-kb-v2-{index}",
                            user_id="u1",
                        ),
                        host_conn=_HostConn(),
                    )

                    self.assertEqual(mock_call_llm.call_count, 1)
                    self.assertEqual(result["output"], payload["output"])
                    self.assertEqual(result["status"], payload["status"])
                    if payload["error"]:
                        self.assertEqual(result["error"], payload["error"])
                    finalize_steps = [
                        step
                        for step in result["trace"]["steps"]
                        if step.get("step") == "default_agent_kb_grounding_v2_finalize"
                    ]
                    self.assertEqual(len(finalize_steps), 1)
                    self.assertEqual(
                        result["trace"]["evidence_tokens"],
                        {
                            "status": "host_validated",
                            "minted_token_count": 0,
                            "tokens": [],
                        },
                    )
                    self.assertNotIn(
                        "kb_citation_audit",
                        [step.get("step") for step in result["trace"]["steps"]],
                    )

        mock_legacy_rag_finalize.assert_not_called()
        mock_legacy_citation_audit.assert_not_called()
        mock_create_session.assert_not_called()


class DefaultAgentSharedUnitCoreTests(unittest.TestCase):
    """The question-unit core is shared with the Default Agent KB path.

    Tightening compound coverage for document chat must not start splitting or
    refusing ordinary Default Agent questions.
    """

    def test_ordinary_default_agent_questions_stay_one_ready_unit(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _v2_question_unitization,
        )

        for question in (
            "奥美拉唑和5%葡萄糖可以配伍使用吗？",
            "PPI 的适应证有哪些？",
            "华法林治疗期间需要监测什么指标？请只依据当前可读正式知识库或文献原文回答。",
            "安全性及有效性如何？",
        ):
            with self.subTest(question=question):
                result = _v2_question_unitization(question)
                self.assertEqual(result["status"], "ready", question)
                self.assertEqual(len(result["units"]), 1, result["units"])

    def test_explicit_multi_part_questions_keep_their_existing_split(self) -> None:
        from app.services.document_dual_layer_rag_service import _v2_question_units

        self.assertEqual(
            _v2_question_units(
                "配伍禁忌是什么意思？奥美拉唑和5%葡萄糖可以吗？并说明pH依据。"
            ),
            [
                "配伍禁忌是什么意思",
                "奥美拉唑和5%葡萄糖可以吗",
                "pH依据",
            ],
        )

    def test_the_model_receives_the_same_span_set_the_host_accepts(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            V2_UNIT_SPAN_LIMIT,
            _extractive_quote_spans,
            assess_answerability_v2,
        )

        quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        candidate = {
            "candidate_id": "a",
            "evidence_tier": "source_document",
            "text": f"前文。{quote}后文。",
        }
        captured: dict = {}

        def answerability(context):
            captured.update(context)
            return (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{"candidate_id": "a", "exact_quote": quote}],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        question = "奥美拉唑和5%葡萄糖可以吗？"
        decision, _meta = assess_answerability_v2(
            question=question,
            candidates=[candidate],
            call_fn=answerability,
        )

        self.assertEqual(decision["decision_status"], "ok")
        offered = captured["candidates"][0]["question_unit_spans"][0]["extractive_spans"]
        accepted = _extractive_quote_spans(
            captured["question_units"][0]["text"],
            candidate,
            limit=V2_UNIT_SPAN_LIMIT,
        )
        self.assertEqual(offered, accepted)


if __name__ == "__main__":
    unittest.main()
