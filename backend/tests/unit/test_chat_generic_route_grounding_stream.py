"""Generic Chat route: buffered streaming + audited persistence of grounding.

These are integration-style tests over the real `api_send_message` generator: the
LLM stream and the tool executor are faked, everything else (registry minting,
visible-citation audit, artifact extraction, artifact_json merge, SSE framing) is
the production code path.

The invariant under test is a security invariant, not a formatting one: from the
first successfully minted KB receipt onwards, no assistant token may reach the
client before the audit has seen the whole round, so an unverifiable citation can
never be observed by the user and can never be persisted.
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _dummy_request() -> Request:
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request({"type": "http", "method": "POST", "path": "/", "headers": []}, receive)


def _event(event_type: str, data):
    return SimpleNamespace(type=event_type, data=data)


def _text_events(*chunks: str):
    return [_event("text", chunk) for chunk in chunks]


def _kb_call(call_id: str = "call-kb", query: str = "阿司匹林"):
    return _event(
        "tool_call_done",
        {"id": call_id, "name": "search_knowledge_base", "args": {"query": query}},
    )


# One host hit, shaped exactly like a search_kb_hybrid result row.
_HIT = {
    "doc_id": "doc-ppi",
    "doc_title": "PPI用药指南.pdf",
    "chunk_id": "chunk-7",
    "page_no": 12,
    "text": "长期使用需评估获益风险。",
    "exact_evidence_scope": {
        "doc_id": "doc-ppi",
        "active_parse_run_id": "parse-ppi",
        "active_projection_id": "projection-ppi",
        "retrieval_tier": "canonical",
    },
}


class _GroundingStreamHarness(unittest.TestCase):
    """Drives the generic native path and records everything that left the route."""

    def setUp(self):
        self.patchers: dict = {}
        self.sse: list[str] = []
        self.append_calls: list[dict] = []

        def _p(key, *args, **kwargs):
            self.patchers[key] = patch(*args, **kwargs)
            return self.patchers[key].start()

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        _p("get_conn", "app.api.v1.chat.get_conn").return_value = mock_conn

        self.settings = MagicMock()
        self.settings.chat_max_history_messages = 50
        self.settings.llm_timeout_seconds = 30
        self.settings.chat_max_tool_rounds = 4
        self.settings.llm_model_name = "test"
        self.settings.feature_default_agent_chat = False
        self.settings.feature_default_agent_preflight = False
        self.settings.feature_chat_artifacts = False
        self.settings.chat_orchestration_v2 = False
        self.settings.feature_scheduler = False
        _p("get_settings", "app.api.v1.chat.get_settings").return_value = self.settings

        _p("require_owner", "app.api.v1.chat._require_session_owner").return_value = {
            "session_id": "s1",
            "model_name": None,
        }
        _p("get_msgs", "app.api.v1.chat.get_session_messages_core", return_value=[])
        _p(
            "build_llm",
            "app.api.v1.chat.build_core_messages_for_llm",
            return_value=[{"role": "user", "content": "test"}],
        )
        _p("load_upload", "app.api.v1.chat._load_attachment_contents", return_value=[])
        _p("load_ref", "app.api.v1.chat._load_referenced_file_contents", return_value=[])
        _p("fetch_all", "app.api.v1.chat.fetch_all", return_value=[])
        _p("update_session", "app.api.v1.chat.update_session")

        self.append_message = _p("append_msg", "app.api.v1.chat.append_message")
        seq = {"n": 0}

        def fake_append(conn, session_id, role, content, **meta):
            seq["n"] += 1
            record = {
                "message_id": f"msg-{seq['n']}",
                "role": role,
                "content": content,
                **meta,
            }
            self.append_calls.append(record)
            return record

        self.append_message.side_effect = fake_append

        self.stream = _p("stream", "app.api.v1.chat.stream_chat_completion")
        self.exec_tool = _p("exec_tool", "app.api.v1.chat._execute_tool_with_persistence")

    def tearDown(self):
        for patcher in self.patchers.values():
            patcher.stop()

    # -- fakes -------------------------------------------------------------

    def set_rounds(self, rounds: list[list]):
        """Round N of the LLM stream yields `rounds[N]`; later rounds yield nothing."""
        state = {"n": 0}

        async def fake_stream(*a, **kw):
            idx = state["n"]
            state["n"] += 1
            for event in rounds[idx] if idx < len(rounds) else []:
                yield event

        self.stream.side_effect = fake_stream

    def set_kb_executor(self, *, hits=(_HIT,), status="success"):
        """Fake tool executor that mints through the real chat_tools receipt path."""
        from app.llm.chat_tools import _mint_kb_receipts, _record_kb_access

        def fake_execute(executor, args, context, **kwargs):
            registry = context.get("knowledge_receipt_registry")
            _record_kb_access(registry, status)
            _mint_kb_receipts(registry, list(hits))
            return json.dumps({"results": list(hits)}, ensure_ascii=False)

        self.exec_tool.side_effect = fake_execute

    # -- drive -------------------------------------------------------------

    def run_turn(self, session_id="s1", content="阿司匹林用法"):
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        async def run():
            resp = await api_send_message(
                session_id, SendMessageRequest(content=content), _dummy_request(), user_id="u1"
            )
            async for chunk in resp.body_iterator:
                self.sse.append(chunk)

        asyncio.run(run())

    # -- assertions helpers -------------------------------------------------

    def text_deltas(self) -> list[str]:
        return [json.loads(line[2:]) for line in self.sse if line.startswith("0:")]

    def data_parts(self) -> list[dict]:
        parts: list[dict] = []
        for line in self.sse:
            if line.startswith("2:"):
                parts.extend(json.loads(line[2:]))
        return parts

    def grounding_parts(self) -> list[dict]:
        return [p for p in self.data_parts() if p.get("type") == "knowledge_grounding"]

    def assistant_text_rows(self) -> list[dict]:
        return [
            call
            for call in self.append_calls
            if call["role"] == "assistant" and call.get("message_type") in (None, "text")
        ]

    def all_sse(self) -> str:
        return "".join(self.sse)


class NoSearchProgressiveStreamingTest(_GroundingStreamHarness):
    def test_without_any_receipt_text_streams_token_by_token(self):
        self.set_rounds([_text_events("阿司", "匹林", "常用于抗血小板。")])
        self.run_turn()

        self.assertEqual(self.text_deltas(), ["阿司", "匹林", "常用于抗血小板。"])
        self.assertEqual(self.grounding_parts(), [])
        rows = self.assistant_text_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content"], "阿司匹林常用于抗血小板。")
        # No knowledge was touched, so no projection is written at all.
        self.assertIsNone(rows[0].get("artifact_json"))

    def test_empty_search_without_receipts_keeps_progressive_streaming(self):
        self.set_kb_executor(hits=(), status="empty")
        self.set_rounds([[_kb_call()], _text_events("知识", "库无结果，按常规说明。")])
        self.run_turn()

        # No receipt was minted, so the round after the search is still streamed
        # progressively — the switch is receipts, not "a search happened".
        self.assertEqual(self.text_deltas(), ["知识", "库无结果，按常规说明。"])
        self.assertEqual(self.grounding_parts(), [])
        rows = self.assistant_text_rows()
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0].get("artifact_json"))

    def test_error_search_without_receipts_keeps_progressive_streaming(self):
        self.set_kb_executor(hits=(), status="error")
        self.set_rounds([[_kb_call()], _text_events("检索失败", "，以下为一般说明。")])
        self.run_turn()

        self.assertEqual(self.text_deltas(), ["检索失败", "，以下为一般说明。"])
        self.assertEqual(self.grounding_parts(), [])
        self.assertIsNone(self.assistant_text_rows()[0].get("artifact_json"))

    def test_a_hit_the_registry_cannot_vouch_for_does_not_switch_to_buffering(self):
        # Title-only hit: no chunk_id, no page_no → _mint_kb_receipts skips it, so
        # the search "succeeded" but nothing was minted.
        self.set_kb_executor(hits=({"doc_id": "d1", "doc_title": "无定位.pdf"},))
        self.set_rounds([[_kb_call()], _text_events("回答", "正文。")])
        self.run_turn()

        self.assertEqual(self.text_deltas(), ["回答", "正文。"])
        self.assertEqual(self.grounding_parts(), [])


class InvalidCitationIsNeverObservableTest(_GroundingStreamHarness):
    def test_forged_citation_reaches_neither_sse_nor_the_persisted_row(self):
        self.set_kb_executor()
        self.set_rounds(
            [
                [_kb_call()],
                _text_events("建议如下。\n", "来源：《伪造的国家指南.pdf》", "第 3 页"),
            ]
        )
        self.run_turn()

        self.assertNotIn("伪造的国家指南", self.all_sse())
        self.assertNotIn("第 3 页", self.all_sse())
        for call in self.append_calls:
            self.assertNotIn("伪造的国家指南", json.dumps(call, ensure_ascii=False))

        # Exactly one delta, and it is the cleaned body.
        self.assertEqual(self.text_deltas(), ["建议如下。"])
        rows = self.assistant_text_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content"], "建议如下。")

        # Served but not adopted → not_used, no sources, no data part.
        from app.services.chat_artifact_service import extract_knowledge_grounding

        grounding = extract_knowledge_grounding(rows[0]["artifact_json"])
        self.assertEqual(grounding["status"], "not_used")
        self.assertEqual(grounding["sources"], [])
        self.assertEqual(self.grounding_parts(), [])

    def test_wrong_page_on_a_served_document_is_also_stripped(self):
        self.set_kb_executor()
        self.set_rounds(
            [[_kb_call()], _text_events("结论。\n", "来源：《PPI用药指南.pdf》第 999 页")]
        )
        self.run_turn()

        self.assertEqual(self.text_deltas(), ["结论。"])
        self.assertNotIn("999", self.all_sse())
        self.assertEqual(self.grounding_parts(), [])
        from app.services.chat_artifact_service import extract_knowledge_grounding

        grounding = extract_knowledge_grounding(self.assistant_text_rows()[0]["artifact_json"])
        self.assertEqual(grounding["status"], "not_used")

    def test_answer_that_is_only_a_forged_citation_is_not_persisted_at_all(self):
        self.set_kb_executor()
        self.set_rounds([[_kb_call()], _text_events("来源：《伪造.pdf》第 1 页")])
        self.run_turn()

        self.assertNotIn("伪造", self.all_sse())
        self.assertEqual(self.text_deltas(), [])
        self.assertEqual(self.assistant_text_rows(), [])
        self.assertEqual(self.grounding_parts(), [])


class VerifiedCitationTest(_GroundingStreamHarness):
    def test_lifecycle_receipt_switches_to_buffered_audit_and_persists_typed_scope(self):
        lifecycle_hit = {
            "doc_id": "doc-seed",
            "doc_title": "内置规则.pdf",
            "chunk_id": "chunk-seed",
            "page_no": 6,
            "text": "内置规则依据。",
            "exact_evidence_scope": {
                "doc_id": "doc-seed",
                "lifecycle_identity": "revision-1",
                "lifecycle_hash": "sha256:seed",
                "retrieval_tier": "seed",
            },
        }
        self.set_kb_executor(hits=(lifecycle_hit,))
        self.set_rounds(
            [[_kb_call()], _text_events("依据规则。", "来源：《内置规则.pdf》第 6 页")]
        )

        self.run_turn()

        self.assertEqual(self.text_deltas(), ["依据规则。来源：《内置规则.pdf》第 6 页"])
        grounding = self.grounding_parts()[0]["knowledge_grounding"]
        source = grounding["sources"][0]
        self.assertEqual(source["retrieval_tier"], "seed")
        self.assertEqual(source["lifecycle_identity"], "revision-1")
        self.assertEqual(source["lifecycle_hash"], "sha256:seed")
        self.assertIsNone(source["parse_run_id"])
        self.assertIsNone(source["projection_id"])

    def test_one_post_persist_delta_and_one_message_bound_grounding_part(self):
        self.set_kb_executor()
        self.set_rounds(
            [
                [_kb_call()],
                _text_events("需评估获益风险。", "来源：《PPI用药指南.pdf》", "第 12 页"),
            ]
        )
        self.run_turn()

        body = "需评估获益风险。来源：《PPI用药指南.pdf》第 12 页"
        self.assertEqual(self.text_deltas(), [body])

        rows = self.assistant_text_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content"], body)

        parts = self.grounding_parts()
        self.assertEqual(len(parts), 1)
        self.assertEqual(set(parts[0].keys()), {"type", "message_id", "knowledge_grounding"})
        self.assertEqual(parts[0]["message_id"], rows[0]["message_id"])
        projection = parts[0]["knowledge_grounding"]
        self.assertEqual(sorted(projection.keys()), ["scope", "sources", "status"])
        self.assertEqual(projection["status"], "used")
        self.assertEqual(projection["scope"], "system_kb")
        self.assertEqual(len(projection["sources"]), 1)
        source = projection["sources"][0]
        self.assertEqual(source["document_name"], "PPI用药指南.pdf")
        self.assertEqual(source["document_id"], "doc-ppi")
        self.assertEqual(source["chunk_id"], "chunk-7")
        self.assertEqual(source["runtime_owner"], "chat")

    def test_the_grounding_part_arrives_after_the_row_and_after_the_text(self):
        self.set_kb_executor()
        self.set_rounds(
            [[_kb_call()], _text_events("结论。来源：《PPI用药指南.pdf》第 12 页")]
        )
        # Record when the row was written relative to the SSE lines seen so far.
        appended_after_lines: list[int] = []
        original = self.append_message.side_effect

        def tracking_append(conn, session_id, role, content, **meta):
            appended_after_lines.append(len(self.sse))
            return original(conn, session_id, role, content, **meta)

        self.append_message.side_effect = tracking_append
        self.run_turn()

        text_idx = next(i for i, line in enumerate(self.sse) if line.startswith("0:"))
        part_idx = next(
            i
            for i, line in enumerate(self.sse)
            if line.startswith("2:") and "knowledge_grounding" in line
        )
        self.assertLess(text_idx, part_idx)
        # The assistant row was written before the first text line was produced.
        self.assertLessEqual(appended_after_lines[-1], text_idx)

    def test_stored_artifact_json_restores_the_projection_for_the_ui(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        self.set_kb_executor()
        self.set_rounds(
            [[_kb_call()], _text_events("结论。来源：《PPI用药指南.pdf》第 12 页")]
        )
        self.run_turn()

        row = self.assistant_text_rows()[0]
        ui = core_to_ui_messages(
            [
                {
                    "message_id": row["message_id"],
                    "role": "assistant",
                    "message_type": "text",
                    "content": row["content"],
                    "artifact_json": row["artifact_json"],
                }
            ],
            artifacts_enabled=True,
        )
        self.assertEqual(len(ui), 1)
        self.assertEqual(ui[0]["knowledgeGrounding"], self.grounding_parts()[0]["knowledge_grounding"])
        # A grounding-only artifact_json must not make the message look artifact-backed.
        self.assertNotIn("hasArtifact", ui[0])

    def test_mixed_round_keeps_the_verified_citation_and_drops_the_forged_one(self):
        self.set_kb_executor()
        self.set_rounds(
            [
                [_kb_call()],
                _text_events(
                    "结论一。来源：《PPI用药指南.pdf》第 12 页\n",
                    "结论二。来源：《伪造指南.pdf》第 4 页",
                ),
            ]
        )
        self.run_turn()

        deltas = self.text_deltas()
        self.assertEqual(len(deltas), 1)
        self.assertIn("《PPI用药指南.pdf》第 12 页", deltas[0])
        self.assertNotIn("伪造指南", self.all_sse())
        parts = self.grounding_parts()
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["knowledge_grounding"]["status"], "used")

    def test_no_internal_diagnostics_leak_into_the_stream(self):
        self.set_kb_executor()
        self.set_rounds(
            [
                [_kb_call()],
                _text_events("结论。来源：《PPI用药指南.pdf》第 12 页 与 《伪造.pdf》第 1 页"),
            ]
        )
        self.run_turn()

        blob = self.all_sse()
        for forbidden in (
            "registry_id",
            "rejected_citations",
            "served_source_count",
            "adopted_source_count",
            "ignored_model_fields",
            "visible_citations",
            "chat_visible_citation_removed",
            "chat.search_knowledge_base",
        ):
            self.assertNotIn(forbidden, blob, f"{forbidden} leaked into SSE")
        # The rejected-citation projection carries no source refs of its own; the
        # only ids present belong to the adopted receipt.
        self.assertNotIn("伪造", blob)


class BufferingCoversEveryPostReceiptRoundTest(_GroundingStreamHarness):
    def test_intermediate_round_with_tool_calls_is_buffered_and_audited(self):
        self.set_kb_executor()
        self.set_rounds(
            [
                [_kb_call("call-1")],
                # Post-search round that BOTH talks and calls a tool again.
                _text_events("先看一条。\n", "来源：《伪造中间.pdf》第 2 页")
                + [_kb_call("call-2")],
                _text_events("最终结论。来源：《PPI用药指南.pdf》第 12 页"),
            ]
        )
        self.run_turn()

        self.assertNotIn("伪造中间", self.all_sse())
        for call in self.append_calls:
            self.assertNotIn("伪造中间", json.dumps(call, ensure_ascii=False))

        # One delta for the intermediate round, one for the final round.
        self.assertEqual(self.text_deltas(), ["先看一条。", "最终结论。来源：《PPI用药指南.pdf》第 12 页"])

        rows = self.assistant_text_rows()
        self.assertEqual([row["content"] for row in rows], self.text_deltas())
        from app.services.chat_artifact_service import extract_knowledge_grounding

        self.assertEqual(extract_knowledge_grounding(rows[0]["artifact_json"])["status"], "not_used")
        self.assertEqual(extract_knowledge_grounding(rows[1]["artifact_json"])["status"], "used")
        # Only the adopting round emits sources, bound to its own row.
        parts = self.grounding_parts()
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["message_id"], rows[1]["message_id"])

    def test_first_round_grace_text_is_buffered_when_receipts_already_exist(self):
        """A grace round is protected by the same per-round switch.

        Controller B only fires on round 0, which in production is always before
        any search. To exercise the branch we hand the route a registry that has
        already served a source, which is exactly the state the switch reads.
        """
        from app.api.v1.chat import _new_chat_receipt_registry

        registry = _new_chat_receipt_registry("s1")
        registry.record_access(channel="chat.search_knowledge_base", status="success")
        registry.mint(
            document_id="doc-ppi",
            document_name="PPI用药指南.pdf",
            usage="citation",
            runtime_owner="chat",
            locator_kind="chunk",
            chunk_id="chunk-7",
            page_no=12,
            excerpt="host excerpt",
        )
        self.patchers["preloaded"] = patch(
            "app.api.v1.chat._new_chat_receipt_registry", return_value=registry
        )
        self.patchers["preloaded"].start()

        self.settings.chat_orchestration_v2 = True
        self.set_kb_executor()
        self.set_rounds(
            [
                # Grace-eligible: short, opens with a call-action + tool noun.
                _text_events("我先调用知识库搜索一下。\n", "来源：《伪造宽限.pdf》第 9 页"),
                _text_events("最终结论。来源：《PPI用药指南.pdf》第 12 页"),
            ]
        )
        self.run_turn()

        self.assertNotIn("伪造宽限", self.all_sse())
        for call in self.append_calls:
            self.assertNotIn("伪造宽限", json.dumps(call, ensure_ascii=False))
        # Grace round emitted one cleaned delta, then the loop continued.
        self.assertEqual(
            self.text_deltas(),
            ["我先调用知识库搜索一下。", "最终结论。来源：《PPI用药指南.pdf》第 12 页"],
        )
        self.assertEqual(len(self.assistant_text_rows()), 2)
        self.assertEqual(len(self.grounding_parts()), 1)


class ArtifactCompatibilityTest(_GroundingStreamHarness):
    def _artifact_text(self) -> str:
        return (
            "已生成演示。来源：《PPI用药指南.pdf》第 12 页\n"
            '<artifact type="html" title="用药提示">'
            "<div>PPI 提示</div>"
            "</artifact>"
        )

    def test_valid_artifact_and_grounding_coexist_in_one_row(self):
        from app.services.chat_artifact_service import extract_knowledge_grounding

        self.settings.feature_chat_artifacts = True
        self.patchers["bridge"] = patch(
            "app.services.chat_artifact_service.bridge_ai_artifact_to_session",
            return_value=None,
        )
        self.patchers["bridge"].start()
        self.patchers["metric"] = patch(
            "app.services.chat_artifact_metrics.emit_artifact_metric"
        )
        self.patchers["metric"].start()

        self.set_kb_executor()
        artifact_text = self._artifact_text()
        self.set_rounds([[_kb_call()], _text_events(artifact_text)])
        self.run_turn()

        # Client gets the cleaned PRE-extraction body, artifact tag included —
        # same content progressive streaming would have delivered.
        self.assertEqual(self.text_deltas(), [artifact_text])

        rows = self.assistant_text_rows()
        self.assertEqual(len(rows), 1)
        # Stored content is the placeholdered body, exactly as before.
        self.assertNotIn("<artifact", rows[0]["content"])
        self.assertIn("来源：《PPI用药指南.pdf》第 12 页", rows[0]["content"])

        payload = json.loads(rows[0]["artifact_json"])
        self.assertIn(payload["placeholder"], rows[0]["content"])
        self.assertEqual(payload["type"], "html")
        self.assertEqual(payload["title"], "用药提示")
        self.assertIn("<div>PPI 提示</div>", payload["content"])
        self.assertEqual(extract_knowledge_grounding(rows[0]["artifact_json"])["status"], "used")

        self.assertEqual(len(self.grounding_parts()), 1)
        self.assertEqual(self.grounding_parts()[0]["message_id"], rows[0]["message_id"])

    def test_artifact_row_stays_artifact_backed_and_restores_both(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        self.settings.feature_chat_artifacts = True
        self.patchers["bridge"] = patch(
            "app.services.chat_artifact_service.bridge_ai_artifact_to_session",
            return_value=None,
        )
        self.patchers["bridge"].start()
        self.patchers["metric"] = patch(
            "app.services.chat_artifact_metrics.emit_artifact_metric"
        )
        self.patchers["metric"].start()

        self.set_kb_executor()
        self.set_rounds([[_kb_call()], _text_events(self._artifact_text())])
        self.run_turn()

        row = self.assistant_text_rows()[0]
        ui = core_to_ui_messages(
            [
                {
                    "message_id": row["message_id"],
                    "role": "assistant",
                    "message_type": "text",
                    "content": row["content"],
                    "artifact_json": row["artifact_json"],
                }
            ],
            artifacts_enabled=True,
        )
        self.assertTrue(ui[0]["hasArtifact"])
        self.assertIn('<artifact type="html" title="用药提示">', ui[0]["parts"][0]["text"])
        self.assertEqual(ui[0]["knowledgeGrounding"]["status"], "used")

    def test_forged_citation_is_stripped_before_artifact_extraction(self):
        self.settings.feature_chat_artifacts = True
        self.patchers["bridge"] = patch(
            "app.services.chat_artifact_service.bridge_ai_artifact_to_session",
            return_value=None,
        )
        self.patchers["bridge"].start()
        self.patchers["metric"] = patch(
            "app.services.chat_artifact_metrics.emit_artifact_metric"
        )
        self.patchers["metric"].start()

        self.set_kb_executor()
        self.set_rounds(
            [
                [_kb_call()],
                _text_events(
                    "已生成演示。来源：《伪造演示.pdf》第 1 页\n"
                    '<artifact type="html" title="用药提示"><div>ok</div></artifact>'
                ),
            ]
        )
        self.run_turn()

        self.assertNotIn("伪造演示", self.all_sse())
        row = self.assistant_text_rows()[0]
        self.assertNotIn("伪造演示", json.dumps(row, ensure_ascii=False))
        # The artifact itself survived the strip.
        payload = json.loads(row["artifact_json"])
        self.assertEqual(payload["title"], "用药提示")
        self.assertIn(payload["placeholder"], row["content"])
        self.assertEqual(self.grounding_parts(), [])


if __name__ == "__main__":
    unittest.main()
