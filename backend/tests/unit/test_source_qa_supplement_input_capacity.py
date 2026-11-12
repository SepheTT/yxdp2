"""Supplement admission is bounded by the exact next generation input."""
import asyncio
import copy
import json
import unittest
from types import SimpleNamespace
from tests.support.model_targets import exact_target
from unittest.mock import MagicMock, patch

from app.services import source_qa_service as qa
from app.services.source_qa_contract import digest, freeze, validate_frozen


FEEDBACK = {"instruction": "补查已结束；用现有证据回答并明确剩余缺口，不再请求补查。"}
TRACES = [{"reads": []}, {"reads": []}]


def unit(number, text):
    key = str(number)
    return {"candidate_id": "", "doc_id": "d", "parse_run_id": "p",
        "projection_id": "v", "chunk_id": key, "source_unit_id": key,
        "evidence_text_hash": digest(text), "source_identity": {"chunk": key},
        "source_type": "paragraph", "page_no": 1, "paragraph_id": key,
        "text": text}


def frozen():
    value = freeze(question="设备说明？", actor="u", session_id="s",
        context={"documents": [{"source_document_id": "d"}]}, history=[], scope={})
    # These tests exercise the ordinary input ceiling, not the whole-document one.
    value.pop("whole_document_max_input_bytes")
    return value


class SupplementInputCapacityTests(unittest.TestCase):
    def setUp(self):
        self.frozen = frozen()
        self.sources = {}
        qa.admit_units(self.frozen, self.sources, [unit(1, "原文一")])
        self.new_units = [unit(i, "新来源" + "中" * (i * 50)) for i in range(2, 5)]

    def size_for(self, count):
        sources = dict(self.sources)
        qa.admit_units(self.frozen, sources, self.new_units[:count])
        return qa.generation_messages(self.frozen, sources, TRACES, FEEDBACK, False)[1]

    def test_partial_prefix_preserves_original_and_whole_unit_text(self):
        old = copy.deepcopy(self.sources)
        self.frozen["max_input_bytes"] = self.size_for(2)
        self.assertEqual(qa.admit_supplement(self.frozen, self.sources, self.new_units,
                                             TRACES, FEEDBACK), 2)
        self.assertEqual(self.sources["S1"], old["S1"])
        self.assertEqual(list(self.sources), ["S1", "S2", "S3"])
        self.assertEqual(self.sources["S3"]["text"], self.new_units[1]["text"])
        self.assertEqual(qa.generation_messages(self.frozen, self.sources, TRACES,
                                                FEEDBACK, False)[1], self.frozen["max_input_bytes"])

    def test_all_fit_keeps_existing_admission(self):
        self.frozen["max_input_bytes"] = self.size_for(3)
        self.assertEqual(qa.admit_supplement(self.frozen, self.sources, self.new_units,
                                             TRACES, FEEDBACK), 3)
        self.assertEqual(list(self.sources), ["S1", "S2", "S3", "S4"])

    def test_old_frozen_hash_and_unbounded_admission_remain_unchanged(self):
        old = dict(self.frozen)
        old.pop("supplement_input_policy")
        old["hash"] = digest({k: v for k, v in old.items() if k != "hash"})
        unchanged = copy.deepcopy(old)
        validate_frozen(old)
        self.assertEqual(old, unchanged)
        old["max_input_bytes"] = self.size_for(0)
        self.assertEqual(qa.admit_supplement(old, self.sources, self.new_units,
                                             TRACES, FEEDBACK), 3)
        self.assertEqual(list(self.sources), ["S1", "S2", "S3", "S4"])

    def test_zero_new_sources_drops_only_new_model_scope_and_retains_audit(self):
        old = copy.deepcopy(self.sources)
        traces = [{"reads": [{"scope": "already read"}]}, {"reads": [{"scope": "x" * 10000}]}]
        feedback = dict(FEEDBACK)
        limit = qa.generation_messages(self.frozen, self.sources, traces[:1], feedback, False)[1]
        self.frozen["max_input_bytes"] = limit
        self.assertEqual(qa.admit_supplement(self.frozen, self.sources, self.new_units, traces, feedback), 0)
        messages, size = qa.generation_messages(self.frozen, self.sources, traces, feedback, False)
        self.assertLessEqual(size, limit)
        self.assertEqual(self.sources, old)
        self.assertEqual(len(traces[-1]["reads"][0]["scope"]), 10000)
        self.assertEqual(json.loads(messages[1]["content"])["reading_scope"], [{"reads": traces[0]["reads"]}])

    def test_feedback_alone_at_boundary_fits_without_changing_sources(self):
        traces = [{"reads": []}, {"reads": []}]
        feedback = dict(FEEDBACK)
        self.frozen["max_input_bytes"] = qa.generation_messages(self.frozen, self.sources, traces[:1], None, True)[1]
        self.assertEqual(qa.admit_supplement(self.frozen, self.sources, [], traces, feedback), 0)
        self.assertLessEqual(qa.generation_messages(self.frozen, self.sources, traces, feedback, False)[1], self.frozen["max_input_bytes"])
        self.assertEqual(feedback, {})
        self.assertEqual(traces[-1]["input_capacity_omitted_feedback"], FEEDBACK)

    def test_legacy_capacity_v1_still_keeps_exact_scope_and_hash(self):
        from app.services.source_qa_contract import LEGACY_SUPPLEMENT_INPUT_POLICY
        self.frozen["supplement_input_policy"] = LEGACY_SUPPLEMENT_INPUT_POLICY
        traces = [{"reads": []}, {"reads": [{"scope": "x" * 10000}]}]
        feedback = dict(FEEDBACK)
        self.frozen["max_input_bytes"] = 9000
        saved = copy.deepcopy((self.frozen, traces, feedback))
        self.assertEqual(qa.admit_supplement(self.frozen, self.sources, [], traces, feedback), 0)
        self.assertEqual((self.frozen, traces, feedback), saved)
        self.assertGreater(qa.generation_messages(self.frozen, self.sources, traces, feedback, False)[1], 9000)

    def test_scope_overflow_continues_worker_with_existing_evidence(self):
        self.lookup_reads = [{"scope": "x" * 100000}]
        self.test_none_fit_continues_worker_with_existing_evidence()

    def test_none_fit_continues_worker_with_existing_evidence(self):
        self.frozen["max_input_bytes"] = self.size_for(0)
        self.frozen["hash"] = digest({k: v for k, v in self.frozen.items() if k != "hash"})
        validate_frozen(self.frozen)
        turn = {"state": "accepted", "dispatch_context_json": {
            "source_qa": self.frozen, "runtime_run_id": "r"}}
        cm = MagicMock()
        cm.__enter__.return_value = MagicMock()
        calls = []

        def retrieve(_frozen, _query, budget, *_args, **kwargs):
            calls.append(kwargs.get("supplement", False))
            budget.action_count = 2 if len(calls) == 1 else 3
            return ([unit(1, "原文一")] if len(calls) == 1 else self.new_units,
                    {"reads": getattr(self, "lookup_reads", []) if len(calls) == 2 else []})

        outputs = iter([json.dumps({"kind": "lookup", "query": "设备依据"}),
                        json.dumps({"kind": "answer", "body": "现有资料不能确认。",
                                    "completeness": "insufficient"})])

        async def stream(*_args, **_kwargs):
            yield SimpleNamespace(type="text", data=next(outputs))
            yield SimpleNamespace(type="terminal_receipt", data={"stop_reason": "stop"})

        target = exact_target(model_name="qwen3.8-27b", qwen36_thinking_mode="off",
            api_base="https://unused.invalid", task_name="default_agent_turn_v1",
            resolved=SimpleNamespace(config_version="fixture", provider_id="fixture"))
        sent = []

        async def record_stream(*args, **kwargs):
            sent.append(kwargs["messages"])
            async for event in stream(*args, **kwargs):
                yield event

        with patch.object(qa, "get_conn", return_value=cm), \
             patch.object(qa, "fetch_one", return_value=turn), \
             patch.object(qa, "execute"), patch.object(qa, "checkpoint"), \
             patch.object(qa, "revalidate"), \
             patch.object(qa, "retrieve", side_effect=retrieve), \
             patch.object(qa, "finish") as finish, \
             patch.object(qa, "resolve_source_qa_target", return_value=target), \
             patch("app.llm.chat_stream.stream_chat_completion_to_target", side_effect=record_stream):
            result = asyncio.run(qa.run_source_qa_job({}, "turn"))
        self.assertEqual(result, {"completed": True})
        self.assertEqual(calls, [False, True])
        self.assertEqual(len(sent), 2)
        self.assertEqual([len(json.loads(m[1]["content"])["sources"]) for m in sent], [1, 1])
        self.assertEqual(json.loads(sent[1][1]["content"])["feedback"], FEEDBACK)
        self.assertEqual(finish.call_args.args[2]["completeness"], "insufficient")
        if getattr(self, "lookup_reads", None):
            self.assertEqual(len(json.loads(sent[1][1]["content"])["reading_scope"]), 1)
            self.assertLessEqual(len(json.dumps(sent[1], ensure_ascii=False).encode()), self.frozen["max_input_bytes"])


if __name__ == "__main__":
    unittest.main()
