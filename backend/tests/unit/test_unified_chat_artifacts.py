"""Unit tests for unified chat artifacts v1 (tasks/unified-chat-artifacts-plan-v5.md).

Covers:
- KNOWN_TYPES whitelist expansion in chat_artifact_service.extract_artifact()
- chat_message_adapter row-level injection, merge semantics, run_skill injection
- session_artifact_service helpers (normalize_content_type, extract_run_ids)
"""
from __future__ import annotations

import json
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, patch


class TestExtractArtifactKnownTypes(unittest.TestCase):
    """v5 第 7 轮：KNOWN_TYPES 扩到 {markdown, html, code, text}."""

    def test_markdown_type_preserved(self):
        from app.services.chat_artifact_service import extract_artifact

        raw = '<artifact type="markdown" title="Report"># Hello\n\nbody</artifact>'
        _, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["type"], "markdown")

    def test_text_type_preserved(self):
        from app.services.chat_artifact_service import extract_artifact

        raw = '<artifact type="text" title="Note">plain body text</artifact>'
        _, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["type"], "text")

    def test_html_type_preserved(self):
        from app.services.chat_artifact_service import extract_artifact

        raw = '<artifact type="html" title="Page"><p>Hi</p></artifact>'
        _, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["type"], "html")

    def test_code_type_preserved(self):
        from app.services.chat_artifact_service import extract_artifact

        raw = '<artifact type="code" title="Snippet">print(1)</artifact>'
        _, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["type"], "code")

    def test_unknown_type_normalized_to_code(self):
        from app.services.chat_artifact_service import extract_artifact

        raw = '<artifact type="python" title="Script">print(1)</artifact>'
        _, art = extract_artifact(raw)
        self.assertIsNotNone(art)
        self.assertEqual(art["type"], "code")

    def test_multi_artifact_blocks_skip_extraction(self):
        """v5 第 9 轮：v1 assistant 多 artifact 块返回原文不抽取."""
        from app.services.chat_artifact_service import extract_artifact

        raw = (
            '<artifact type="markdown" title="A">aaa</artifact>\n'
            'text in between\n'
            '<artifact type="html" title="B">bbb</artifact>'
        )
        out_text, art = extract_artifact(raw)
        self.assertIsNone(art)
        self.assertEqual(out_text, raw)


class TestCoreToUiMessagesInjection(unittest.TestCase):
    """v5: core_to_ui_messages is a pure function; caller passes artifact_lookup."""

    def test_single_assistant_row_injects_metas(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        rows = [
            {
                "message_id": "m1",
                "seq": 1,
                "role": "assistant",
                "message_type": "text",
                "content": "hi",
            },
        ]
        lookup = {
            "by_msg": {
                "m1": [{
                    "artifact_id": "art1",
                    "title": "T",
                    "content_type": "markdown",
                    "current_version": 1,
                    "editable": True,
                    "source_type": "ai_generated",
                }],
            },
            "by_run": {},
        }
        out = core_to_ui_messages(rows, artifacts_enabled=True, artifact_lookup=lookup)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["artifact_metas"][0]["artifact_id"], "art1")

    def test_merge_scenario_row_level_injection(self):
        """Two consecutive assistant text rows; only the second has metas → merged msg retains them."""
        from app.services.chat_message_adapter import core_to_ui_messages

        rows = [
            {"message_id": "m1", "seq": 1, "role": "assistant", "message_type": "text", "content": "a"},
            {"message_id": "m2", "seq": 2, "role": "assistant", "message_type": "text", "content": "b"},
        ]
        lookup = {
            "by_msg": {
                "m2": [{
                    "artifact_id": "art2", "title": "T2", "content_type": "text",
                    "current_version": 1, "editable": True, "source_type": "ai_generated",
                }],
            },
            "by_run": {},
        }
        out = core_to_ui_messages(rows, artifacts_enabled=True, artifact_lookup=lookup)
        self.assertEqual(len(out), 1)
        # merged ui_msg['id'] is m1 (first row), but metas from m2 must still be present
        self.assertEqual(out[0]["id"], "m1")
        self.assertEqual(out[0]["artifact_metas"][0]["artifact_id"], "art2")

    def test_merge_dedup_by_artifact_id(self):
        from app.services.chat_message_adapter import _merge_artifact_metas

        msg = {"artifact_metas": [{"artifact_id": "a"}, {"artifact_id": "b"}]}
        _merge_artifact_metas(msg, [{"artifact_id": "b"}, {"artifact_id": "c"}])
        self.assertEqual([m["artifact_id"] for m in msg["artifact_metas"]], ["a", "b", "c"])

    def test_run_skill_metas_injected_into_tool_result_json(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        rows = [
            {
                "message_id": "tc1", "seq": 1, "role": "assistant",
                "message_type": "tool_call", "tool_call_id": "call-1",
                "tool_name": "run_skill", "tool_args_json": "{}",
            },
            {
                "message_id": "tr1", "seq": 2, "role": "assistant",
                "message_type": "tool_result", "tool_call_id": "call-1",
                "content": json.dumps({"skill_name": "X", "run_id": "run-42", "output": "ok"}),
            },
        ]
        lookup = {
            "by_msg": {},
            "by_run": {
                "run-42": [{
                    "artifact_id": "art42", "title": "Report", "content_type": "html",
                    "current_version": 1, "editable": True, "source_type": "job_run",
                }],
            },
        }
        out = core_to_ui_messages(rows, artifacts_enabled=True, artifact_lookup=lookup)
        self.assertEqual(len(out), 1)
        part = out[0]["parts"][0]
        self.assertEqual(part["type"], "tool-invocation")
        result_obj = json.loads(part["toolInvocation"]["result"])
        self.assertEqual(result_obj["artifact_metas"][0]["artifact_id"], "art42")

    def test_run_skill_existing_metas_not_overwritten(self):
        """If tool_result JSON already has artifact_metas (fresh streaming path), don't overwrite."""
        from app.services.chat_message_adapter import core_to_ui_messages

        existing_metas = [{
            "artifact_id": "live-art", "title": "Live", "content_type": "markdown",
            "current_version": 1, "editable": True, "source_type": "job_run",
        }]
        rows = [
            {
                "message_id": "tc1", "seq": 1, "role": "assistant",
                "message_type": "tool_call", "tool_call_id": "call-1",
                "tool_name": "run_skill", "tool_args_json": "{}",
            },
            {
                "message_id": "tr1", "seq": 2, "role": "assistant",
                "message_type": "tool_result", "tool_call_id": "call-1",
                "content": json.dumps({
                    "skill_name": "X",
                    "run_id": "run-42",
                    "output": "ok",
                    "artifact_metas": existing_metas,
                }),
            },
        ]
        lookup = {
            "by_msg": {},
            "by_run": {
                "run-42": [{
                    "artifact_id": "stale-art", "title": "stale", "content_type": "html",
                    "current_version": 1, "editable": True, "source_type": "job_run",
                }],
            },
        }
        out = core_to_ui_messages(rows, artifacts_enabled=True, artifact_lookup=lookup)
        result_obj = json.loads(out[0]["parts"][0]["toolInvocation"]["result"])
        # Must not be overwritten
        self.assertEqual(result_obj["artifact_metas"][0]["artifact_id"], "live-art")

    def test_flag_off_no_injection(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        rows = [
            {"message_id": "m1", "seq": 1, "role": "assistant", "message_type": "text", "content": "hi"},
        ]
        lookup = {
            "by_msg": {"m1": [{"artifact_id": "x"}]},
            "by_run": {},
        }
        out = core_to_ui_messages(rows, artifacts_enabled=False, artifact_lookup=lookup)
        self.assertNotIn("artifact_metas", out[0])

    def test_document_answer_is_structured_without_becoming_generic_artifact(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        answer = {
            "answer_status": "covered_by_approved_knowledge",
            "answer_markdown": "approved",
            "knowledge_citations": [{
                "item_id": "item-1",
                "source_refs": [{
                    "source_chunk_id": "block-1",
                    "quote_hash": "sha256:quote",
                    "page_no": 5,
                }],
            }],
            "raw_block_matches": [],
            "routing_trace": {
                "support_outcome": "direct",
                "structural_disposition": "not_found",
                "final_route": "prose_rag",
            },
        }
        rows = [{
            "message_id": "doc-message",
            "seq": 1,
            "role": "assistant",
            "message_type": "text",
            "content": "approved",
            "artifact_json": json.dumps({"document_grounded_answer": answer}),
        }]
        out = core_to_ui_messages(
            rows,
            artifacts_enabled=True,
            document_feedback_lookup={"doc-message": {"reaction": "up", "status": "active"}},
        )
        self.assertEqual(out[0]["id"], "doc-message")
        self.assertEqual(out[0]["documentGroundedAnswer"]["answer_status"], answer["answer_status"])
        self.assertEqual(
            out[0]["documentGroundedAnswer"]["routing_trace"],
            answer["routing_trace"],
        )
        source = out[0]["documentGroundedAnswer"]["knowledge_citations"][0]["source_refs"][0]
        self.assertRegex(source["source_key"], r"^approved_[0-9a-f]{32}$")
        self.assertEqual(out[0]["documentFeedback"]["reaction"], "up")
        self.assertNotIn("hasArtifact", out[0])

    def test_document_answer_row_never_merges_with_adjacent_assistant_row(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        rows = [
            {"message_id": "plain", "seq": 1, "role": "assistant", "message_type": "text", "content": "plain"},
            {
                "message_id": "doc-message",
                "seq": 2,
                "role": "assistant",
                "message_type": "text",
                "content": "document",
                "artifact_json": json.dumps({
                    "document_grounded_answer": {
                        "answer_status": "not_found_in_document",
                        "answer_markdown": "document",
                        "knowledge_citations": [],
                        "raw_block_matches": [],
                    }
                }),
            },
        ]
        out = core_to_ui_messages(rows, artifacts_enabled=True)
        self.assertEqual([row["id"] for row in out], ["plain", "doc-message"])
        self.assertNotIn("documentGroundedAnswer", out[0])
        self.assertIn("documentGroundedAnswer", out[1])

    def test_controlled_excerpt_keeps_committed_message_identity_on_reload(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        publication = {
            "schema_version": "document-source-excerpt-publication/v2",
            "template_version": "document-source-excerpt-literal-markdown/v2",
            "mode": "controlled_full_unit_excerpt",
            "status": "published",
            "body_markdown": "```text\n完整限定原文。\n```",
            "publication_hash": "sha256:" + "a" * 64,
            "excerpts": [{"unit_ref": "unit:one", "text": "完整限定原文。"}],
            "sources": [{"document_title": "公开测试资料.txt", "page_no": 1}],
        }
        rows = [
            {
                "message_id": "tool-call-message",
                "seq": 1,
                "role": "assistant",
                "message_type": "tool_call",
                "tool_call_id": "call-1",
                "tool_name": "default_agent",
                "tool_args_json": "{}",
            },
            {
                "message_id": "controlled-final-message",
                "seq": 2,
                "role": "assistant",
                "message_type": "text",
                "content": publication["body_markdown"],
                "artifact_json": json.dumps(
                    {"controlled_excerpt_publication": publication},
                    ensure_ascii=False,
                ),
            },
        ]

        out = core_to_ui_messages(rows, artifacts_enabled=True)

        self.assertEqual([message["id"] for message in out], [
            "call-1", "controlled-final-message",
        ])
        restored = out[1]
        self.assertEqual(restored["content"], publication["body_markdown"])
        self.assertEqual(restored["controlledExcerptPublication"], publication)
        self.assertEqual(
            restored["controlledExcerptMessageId"], "controlled-final-message"
        )
        self.assertNotIn("hasArtifact", restored)

    def test_current_workset_explanation_keeps_its_own_history_message(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        publication = {
            "schema_version": "document-source-limited-explanation-publication/v4",
            "template_version": "document-source-limited-explanation-plain/v2",
            "mode": "controlled_limited_source_explanation",
            "status": "published",
            "body_markdown": "资料解释\n\n当前受审解释。",
            "publication_hash": "sha256:" + "a" * 64,
            "segments": [{"segment_id": "segment-1"}],
            "review": {"schema_version": "document-source-limited-explanation-review/v3"},
            "excerpts": [{"unit_ref": "unit:one"}],
            "sources": [{"document_title": "公开测试资料.txt"}],
        }
        rows = [
            {
                "message_id": "tool-call-message", "seq": 1, "role": "assistant",
                "message_type": "tool_call", "tool_call_id": "call-1",
                "tool_name": "default_agent", "tool_args_json": "{}",
            },
            {
                "message_id": "workset-final-message", "seq": 2, "role": "assistant",
                "message_type": "text", "content": publication["body_markdown"],
                "artifact_json": json.dumps({"controlled_excerpt_publication": publication}),
            },
        ]
        out = core_to_ui_messages(rows, artifacts_enabled=True)
        self.assertEqual(["call-1", "workset-final-message"], [message["id"] for message in out])
        self.assertEqual(publication, out[1]["controlledExcerptPublication"])
        self.assertEqual("workset-final-message", out[1]["controlledExcerptMessageId"])

    def test_composable_message_restores_every_publication_without_fake_artifact(self):
        from app.services.chat_artifact_service import artifact_json_has_artifact
        from app.services.chat_message_adapter import core_to_ui_messages

        publications = [
            {
                "schema_version": "document-source-excerpt-publication/v7",
                "template_version": "document-source-excerpt-literal-markdown/v7",
                "mode": "controlled_full_unit_excerpt",
                "status": "published",
                "body_markdown": f"完整原文 {index}",
                "publication_hash": "sha256:" + str(index) * 64,
                "excerpts": [{"unit_ref": f"unit:{index}"}],
                "sources": [{"document_title": f"资料{index}"}],
            }
            for index in (1, 2)
        ]
        artifact = {
            "controlled_excerpt_publication": publications[-1],
            "composable_evidence_publications": publications,
            "composable_response_parts": {
                "schema_version": "default-agent-composable-response/v1",
                "ordinary": {"text": "会议邀请"},
                "answer_outcome": "excerpt_only",
                "publication_hashes": [item["publication_hash"] for item in publications],
            },
        }
        row = {
            "message_id": "mixed-final", "seq": 1, "role": "assistant",
            "message_type": "text",
            "content": "会议邀请\n\n完整原文 1\n\n完整原文 2",
            "artifact_json": json.dumps(artifact, ensure_ascii=False),
        }
        restored = core_to_ui_messages([row], artifacts_enabled=True)[0]
        self.assertEqual(publications, restored["controlledExcerptPublications"])
        self.assertEqual("mixed-final", restored["controlledExcerptMessageId"])
        self.assertEqual("excerpt_only", restored["evidenceAnswerOutcome"])
        self.assertNotIn("hasArtifact", restored)
        self.assertFalse(artifact_json_has_artifact(row["artifact_json"]))

    def test_medical_publication_versions_survive_history_adapter(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        variants = [
            (
                "document-source-excerpt-publication/v4",
                "document-source-excerpt-literal-markdown/v4",
                "controlled_full_unit_excerpt",
                None,
            ),
            (
                "document-source-excerpt-publication/v5",
                "document-source-excerpt-literal-markdown/v5",
                "controlled_full_unit_excerpt",
                None,
            ),
            (
                "document-source-excerpt-publication/v6",
                "document-source-excerpt-literal-markdown/v6",
                "controlled_full_unit_excerpt",
                None,
            ),
            (
                "document-source-excerpt-publication/v7",
                "document-source-excerpt-literal-markdown/v7",
                "controlled_full_unit_excerpt",
                None,
            ),
            (
                "document-source-limited-explanation-publication/v6",
                "document-source-limited-explanation-plain/v4",
                "controlled_limited_source_explanation",
                "document-source-limited-explanation-review/v3",
            ),
            (
                "document-source-limited-explanation-publication/v7",
                "document-source-limited-explanation-plain/v4",
                "controlled_limited_source_explanation",
                "document-source-limited-explanation-review/v3",
            ),
            (
                "document-source-limited-explanation-publication/v8",
                "document-source-limited-explanation-plain/v5",
                "controlled_limited_source_explanation",
                "document-source-limited-explanation-review/v3",
            ),
            (
                "document-source-limited-explanation-publication/v9",
                "document-source-limited-explanation-plain/v5",
                "controlled_limited_source_explanation",
                "document-source-limited-explanation-review/v3",
            ),
        ]
        for index, (schema, template, mode, review_schema) in enumerate(variants, start=1):
            publication = {
                "schema_version": schema,
                "template_version": template,
                "mode": mode,
                "status": "published",
                "body_markdown": f"医学资料结果 {index}",
                "publication_hash": "sha256:" + str(index) * 64,
                "excerpts": [{"unit_ref": f"unit:{index}"}],
                "sources": [{"document_title": "测试医学文献.pdf"}],
            }
            if review_schema is not None:
                publication["segments"] = [{"segment_id": "segment-1"}]
                publication["review"] = {"schema_version": review_schema}
            row = {
                "message_id": f"medical-{index}", "seq": index,
                "role": "assistant", "message_type": "text",
                "content": publication["body_markdown"],
                "artifact_json": json.dumps({"controlled_excerpt_publication": publication}),
            }
            restored = core_to_ui_messages([row], artifacts_enabled=True)[0]
            self.assertEqual(publication, restored["controlledExcerptPublication"])
            self.assertEqual(f"medical-{index}", restored["controlledExcerptMessageId"])
            self.assertNotIn("controlledExcerptUnavailable", restored)

    def test_controlled_publication_version_matrix_rejects_crossed_or_missing_consumers(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        base = {
            "schema_version": "document-source-excerpt-publication/v2",
            "template_version": "document-source-excerpt-literal-markdown/v3",
            "mode": "controlled_full_unit_excerpt",
            "status": "published",
            "body_markdown": "不应显示为普通正文",
            "publication_hash": "sha256:" + "a" * 64,
            "excerpts": [],
            "sources": [],
        }
        rows = [{
            "message_id": "crossed", "seq": 1, "role": "assistant",
            "message_type": "text", "content": base["body_markdown"],
            "artifact_json": json.dumps({"controlled_excerpt_publication": base}),
        }]
        out = core_to_ui_messages(rows, artifacts_enabled=True)
        self.assertEqual("unsupported_controlled_publication", out[0]["controlledExcerptUnavailable"]["status"])
        self.assertNotIn(base["body_markdown"], out[0]["content"])

        explanation = {
            **base,
            "schema_version": "document-source-limited-explanation-publication/v4",
            "template_version": "document-source-limited-explanation-plain/v2",
            "mode": "controlled_limited_source_explanation",
            "segments": [{"segment_id": "segment-1"}],
            "review": {"schema_version": "document-source-limited-explanation-review/v2"},
        }
        rows[0]["artifact_json"] = json.dumps({"controlled_excerpt_publication": explanation})
        out = core_to_ui_messages(rows, artifacts_enabled=True)
        self.assertEqual("unsupported_controlled_publication", out[0]["controlledExcerptUnavailable"]["status"])

    def test_unknown_controlled_publication_is_not_merged_as_plain_assistant_text(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        publication = {
            "schema_version": "document-source-limited-explanation-publication/v999",
            "mode": "controlled_limited_source_explanation",
            "status": "published",
            "body_markdown": "不应作为普通答案显示",
        }
        rows = [
            {"message_id": "prior", "seq": 1, "role": "assistant", "message_type": "text", "content": "此前进度"},
            {
                "message_id": "unknown-controlled", "seq": 2, "role": "assistant",
                "message_type": "text", "content": publication["body_markdown"],
                "artifact_json": json.dumps({"controlled_excerpt_publication": publication}),
            },
        ]
        out = core_to_ui_messages(rows, artifacts_enabled=True)
        self.assertEqual(["prior", "unknown-controlled"], [message["id"] for message in out])
        self.assertNotIn("不应作为普通答案显示", out[1]["content"])
        self.assertEqual("unsupported_controlled_publication", out[1]["controlledExcerptUnavailable"]["status"])

    def test_controlled_excerpt_and_grounding_are_metadata_not_artifacts(self):
        from app.services.chat_artifact_service import artifact_json_has_artifact

        controlled = {
            "controlled_excerpt_publication": {
                "schema_version": "document-source-excerpt-publication/v2",
            }
        }
        self.assertFalse(artifact_json_has_artifact(json.dumps(controlled)))
        controlled["knowledge_grounding"] = {
            "schema_version": "knowledge-grounding/v1",
        }
        self.assertFalse(artifact_json_has_artifact(json.dumps(controlled)))
        controlled["type"] = "markdown"
        self.assertTrue(artifact_json_has_artifact(json.dumps(controlled)))

    def test_evidence_validation_failure_survives_history_adapter(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        answer = {
            "answer_status": "evidence_validation_failed",
            "decision_status": "contract_invalid",
            "answer_markdown": "已检索到候选内容，但证据引用校验未通过。",
            "knowledge_citations": [],
            "raw_block_matches": [],
        }
        rows = [{
            "message_id": "doc-validation-failure",
            "seq": 1,
            "role": "assistant",
            "message_type": "text",
            "content": answer["answer_markdown"],
            "artifact_json": json.dumps({"document_grounded_answer": answer}),
        }]

        out = core_to_ui_messages(rows, artifacts_enabled=True)

        self.assertEqual(
            out[0]["documentGroundedAnswer"]["answer_status"],
            "evidence_validation_failed",
        )
        self.assertEqual(
            out[0]["documentGroundedAnswer"]["decision_status"],
            "contract_invalid",
        )


    def test_every_modern_document_status_survives_reload(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        modern_statuses = [
            "answered",
            "partial",
            "needs_clarification",
            "evidence_conflict",
            "possible_distillation_gap",
            "evidence_review_required",
            "not_found_in_document",
            "not_found_in_selected_documents",
            "evidence_validation_failed",
            "retrieval_error",
            "generation_error",
            "experiment_unavailable",
        ]
        for status in modern_statuses:
            with self.subTest(status=status):
                answer = {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "answer_status": status,
                    "answer_text": "可见答案",
                    "answer_markdown": "可见答案",
                    "evidence_tier": "source_document",
                    "knowledge_citations": [],
                    "raw_block_matches": [],
                }
                rows = [{
                    "message_id": f"doc-{status}",
                    "seq": 1,
                    "role": "assistant",
                    "message_type": "text",
                    "content": "可见答案",
                    "artifact_json": json.dumps(answer_envelope := {
                        "document_grounded_answer": answer
                    }, ensure_ascii=False),
                }]
                del answer_envelope
                out = core_to_ui_messages(rows, artifacts_enabled=True)
                restored = out[0].get("documentGroundedAnswer")
                self.assertIsNotNone(restored, status)
                self.assertEqual(restored["answer_status"], status)
                self.assertEqual(restored["answer_text"], "可见答案")
                self.assertNotIn("hasArtifact", out[0])

    def test_v2_source_keys_are_not_rewritten_on_reload(self):
        from app.services.chat_message_adapter import core_to_ui_messages
        from app.services.document_grounded_chat_service import (
            project_v2_document_answer,
        )

        text = "颅内曲霉菌病又称中枢神经系统曲霉菌病。"
        context = {
            "context_type": "document_source_qa",
            "document_id": "doc-source",
            "document_title": "源文档",
            "source_run_id": "run-source",
            "parse_run_id": "parse-source",
            "document_ir_hash": "sha256:ir",
            "source_file_id": "file-1",
            "source_file_sha256": "sha256:file",
        }
        answer = project_v2_document_answer(
            {
                "contract_version": "default_agent_kb_decision_v2",
                "decision_status": "ok",
                "answerability": "direct",
                "resolved_claims": [{
                    "question_unit_id": "q1",
                    "text": text,
                    "supports": [{"candidate_id": "c1", "exact_quote": text}],
                }],
                "unresolved_claims": [],
                "clarifying_question": "",
                "audit": {},
                "candidate_records": [{
                    "candidate_id": "c1",
                    "evidence_tier": "source_document",
                    "source_bucket": "document_source",
                    "run_id": "run-source",
                    "file_id": "file-1",
                    "chunk_id": "chunk-1",
                    "paragraph_id": "block:blk:window:0",
                    "page_no": 1,
                    "text": text,
                }],
            },
            document_contexts=[context],
        )
        live_key = answer["raw_block_matches"][0]["source_key"]

        rows = [{
            "message_id": "doc-v2",
            "seq": 1,
            "role": "assistant",
            "message_type": "text",
            "content": answer["answer_markdown"],
            "artifact_json": json.dumps(
                {"document_grounded_answer": answer}, ensure_ascii=False
            ),
        }]
        out = core_to_ui_messages(rows, artifacts_enabled=True)
        restored = out[0]["documentGroundedAnswer"]

        self.assertEqual(restored["raw_block_matches"][0]["source_key"], live_key)
        # The persisted answer is the public allowlist, so reload is field-equal
        # to the live envelope.
        self.assertEqual(restored, answer)
        self.assertNotIn("candidate_records", restored)


class TestSessionArtifactServiceHelpers(unittest.TestCase):
    def test_normalize_content_type_whitelist(self):
        from app.services.session_artifact_service import normalize_content_type

        self.assertEqual(normalize_content_type("markdown"), "markdown")
        self.assertEqual(normalize_content_type("HTML"), "html")
        self.assertEqual(normalize_content_type("text"), "text")
        self.assertEqual(normalize_content_type("code"), "code")
        self.assertEqual(normalize_content_type("python"), "code")
        self.assertEqual(normalize_content_type(None), "code")

    def test_derive_artifact_capabilities_marks_pptx_as_download_only(self):
        from app.services.session_artifact_service import derive_artifact_capabilities

        self.assertEqual(
            derive_artifact_capabilities("code", "deck.pptx"),
            (False, False),
        )

    def test_derive_artifact_capabilities_keeps_text_like_files_previewable(self):
        from app.services.session_artifact_service import derive_artifact_capabilities

        self.assertEqual(
            derive_artifact_capabilities("code", "report.json"),
            (True, True),
        )
        self.assertEqual(
            derive_artifact_capabilities("code", "data.tsv"),
            (True, True),
        )
        self.assertEqual(
            derive_artifact_capabilities("markdown", "report.md"),
            (True, True),
        )

    def test_list_session_artifacts_payload_uses_file_created_at_for_uploads(self):
        from app.services.session_artifact_service import list_session_artifacts_payload

        with patch("app.services.session_artifact_service.fetch_all") as mock_fetch_all:
            mock_fetch_all.side_effect = [
                [],
                [
                    {
                        "created_at": "2026-05-02T09:00:00Z",
                        "attachment_ids_json": json.dumps(["file-1"]),
                    }
                ],
                [
                    {
                        "file_id": "file-1",
                        "original_name": "case.pdf",
                        "file_size_bytes": 1234,
                        "created_at": "2026-05-01T08:00:00Z",
                    }
                ],
            ]
            payload = list_session_artifacts_payload(MagicMock(), "sess-1")

        self.assertEqual(payload["uploads"][0]["created_at"], "2026-05-01T08:00:00Z")
        self.assertEqual(payload["uploads"][0]["content_type"], "application/pdf")

    def test_create_artifact_normalizes_output_pseudo_path_for_job_run(self):
        from app.services.session_artifact_service import (
            OUTPUT_PSEUDO_PATH,
            create_artifact,
        )

        conn = MagicMock()
        insert_cursor = MagicMock()
        insert_cursor.fetchone.return_value = None
        conn.execute.return_value = insert_cursor
        existing = {"artifact_id": "art_existing"}

        with patch(
            "app.services.session_artifact_service._find_existing_artifact",
            return_value=existing,
        ) as mock_find, patch(
            "app.services.session_artifact_service.utc_now_iso",
            return_value="2026-04-11T00:00:00Z",
        ):
            out = create_artifact(
                conn,
                session_id="sess-1",
                user_id="u1",
                source_type="job_run",
                source_run_id="run-1",
                source_artifact_path=None,
                title="Skill 输出",
                content_type="text",
            )

        self.assertEqual(out, existing)
        insert_params = conn.execute.call_args.args[1]
        self.assertEqual(insert_params[6], OUTPUT_PSEUDO_PATH)
        self.assertEqual(
            mock_find.call_args.kwargs["source_artifact_path"],
            OUTPUT_PSEUDO_PATH,
        )

    def test_extract_run_ids_from_tool_results(self):
        from app.services.chat_service import _extract_run_ids_from_tool_results

        rows = [
            {"message_type": "text", "content": "hi"},
            {
                "message_type": "tool_result",
                "tool_result_json": json.dumps({"run_id": "r1", "output": "ok"}),
            },
            {
                "message_type": "tool_result",
                "tool_result_json": json.dumps({"run_id": "r2"}),
            },
            # duplicate run_id → single entry
            {
                "message_type": "tool_result",
                "content": json.dumps({"run_id": "r1"}),
            },
            # malformed → skipped
            {"message_type": "tool_result", "content": "not json"},
        ]
        run_ids = _extract_run_ids_from_tool_results(rows)
        self.assertEqual(sorted(run_ids), ["r1", "r2"])

    def test_resolve_content_prefers_artifact_json_content(self):
        from app.services.session_artifact_service import resolve_content

        version_row = {"content_text": None, "content_ref": "message:msg-1"}
        with patch("app.services.session_artifact_service.fetch_one", return_value={
            "content": "[__artifact__x:html:Demo]",
            "artifact_json": json.dumps({"content": "<p>real html</p>"}),
        }):
            content = resolve_content(MagicMock(), version_row)
        self.assertEqual(content, "<p>real html</p>")

    def test_resolve_content_from_run_output(self):
        from app.services.session_artifact_service import resolve_content

        version_row = {"content_text": None, "content_ref": "run:run-1:output"}
        with patch("app.services.session_artifact_service.fetch_one", return_value={"output": "# report"}) as mock_fetch:
            content = resolve_content(MagicMock(), version_row)
        self.assertEqual(content, "# report")
        sql = mock_fetch.call_args.args[1]
        self.assertIn("FROM general_runs", sql)
        self.assertNotIn("production_skill_runs_view", sql)

    def test_resolve_content_from_run_file(self):
        from app.services.session_artifact_service import resolve_content

        version_row = {"content_text": None, "content_ref": "run:run-1:path:report.md"}
        with patch("app.services.session_artifact_service._read_run_artifact_file", return_value="file-body") as mock_read:
            content = resolve_content(MagicMock(), version_row)
        self.assertEqual(content, "file-body")
        mock_read.assert_called_once()
        self.assertEqual(mock_read.call_args.args[:2], ("run-1", "report.md"))

    def test_save_user_edit_conflict_raises(self):
        from app.services.session_artifact_service import ArtifactConflictError, save_user_edit

        with patch("app.services.session_artifact_service.fetch_one", return_value={
            "artifact_id": "art-1",
            "current_version": 2,
            "editable": True,
            "previewable": True,
            "content_type": "markdown",
            "source_artifact_path": "__output__",
        }):
            with self.assertRaises(ArtifactConflictError):
                save_user_edit(
                    MagicMock(),
                    artifact_id="art-1",
                    content_text="updated",
                    base_version_number=1,
                    user_id="u1",
                )

    def test_save_user_edit_validation_raises_on_empty(self):
        from app.services.session_artifact_service import ArtifactValidationError, save_user_edit

        with self.assertRaises(ArtifactValidationError):
            save_user_edit(
                MagicMock(),
                artifact_id="art-1",
                content_text="   ",
                base_version_number=1,
                user_id="u1",
            )

    def test_save_user_edit_rejects_binary_artifact(self):
        from app.services.session_artifact_service import ArtifactValidationError, save_user_edit

        with patch("app.services.session_artifact_service.fetch_one", return_value={
            "artifact_id": "art-1",
            "current_version": 1,
            "editable": True,
            "previewable": True,
            "content_type": "code",
            "source_artifact_path": "slides.pptx",
        }):
            with self.assertRaises(ArtifactValidationError):
                save_user_edit(
                    MagicMock(),
                    artifact_id="art-1",
                    content_text="updated",
                    base_version_number=1,
                    user_id="u1",
                )


class TestBuildSessionUiMessagesArtifactsDisabled(unittest.TestCase):
    def test_final_message_child_refs_hydrate_from_same_session_rows(self):
        from app.services import chat_service

        raw = json.dumps({"artifact_metas": [
            {"artifact_id": "child-file", "title": "untrusted copied title"},
            {"artifact_id": "foreign-file"}, {"artifact_id": "child-file"},
        ]})
        core = [{"message_id": "final-1", "role": "assistant", "message_type": "text",
                 "content": "能力执行已完成", "artifact_json": raw}]
        durable = {"artifact_id": "child-file", "title": "result.xlsx", "content_type": "code",
                   "source_type": "job_run", "editable": False, "current_version": 1}
        with patch.object(chat_service, "get_session_messages_core", return_value=core), \
             patch.object(chat_service, "fetch_all", return_value=[durable]) as fetch, \
             patch("app.services.session_artifact_service.batch_lookup_metas_by_message_ids", return_value={}):
            messages = chat_service.build_session_ui_messages(object(), "same-chat", artifacts_enabled=True)
        self.assertIn("WHERE session_id=%s AND artifact_id=ANY(%s)", fetch.call_args.args[1])
        self.assertEqual(fetch.call_args.args[2][0], "same-chat")
        self.assertEqual([m["artifact_id"] for m in messages[0]["artifact_metas"]], ["child-file"])
        self.assertEqual(messages[0]["artifact_metas"][0]["title"], "result.xlsx")
        self.assertEqual(core[0]["artifact_json"], raw)

    """When artifacts_enabled=False, the service layer must NOT query session_artifacts."""

    def test_no_lookup_calls_when_disabled(self):
        from app.services import chat_service

        fake_core = [
            {"message_id": "m1", "seq": 1, "role": "assistant", "message_type": "text", "content": "hi"},
        ]
        with patch.object(chat_service, "get_session_messages_core", return_value=fake_core), \
             patch("app.services.session_artifact_service.batch_lookup_metas_by_message_ids") as mock_by_msg, \
             patch("app.services.session_artifact_service.batch_lookup_metas_by_run_ids") as mock_by_run:
            result = chat_service.build_session_ui_messages(
                MagicMock(), "s1", limit=10, artifacts_enabled=False
            )
            self.assertEqual(len(result), 1)
            mock_by_msg.assert_not_called()
            mock_by_run.assert_not_called()


class TestResolveSkillById(unittest.TestCase):
    def test_resolve_skill_by_id_admin_bypass(self):
        from app.llm import chat_tools

        fake_row = {"skill_id": "sk-1", "skill_name": "X"}
        # fetch_one is imported inside the function body → patch the source module
        with patch("app.core.database.fetch_one", return_value=fake_row) as mock_fetch:
            out = chat_tools._resolve_skill_by_id(
                MagicMock(), skill_id="sk-1", user_id="u1", is_admin=True
            )
            self.assertEqual(out, fake_row)
            # Verify the SQL includes LEFT JOIN skill_installs predicate
            query = mock_fetch.call_args[0][1]
            self.assertIn("LEFT JOIN skill_installs", query)
            self.assertIn("execution_profile = 'general_flexible'", query)


class TestArtifactsApiMappings(unittest.TestCase):
    def _user(self):
        from types import SimpleNamespace

        return SimpleNamespace(user_id="u1", role="member")

    def test_api_save_user_edit_maps_conflict_to_409(self):
        from fastapi import HTTPException
        from app.api.v1 import artifacts as artifacts_api
        from app.services.session_artifact_service import ArtifactConflictError

        conn = MagicMock()
        req = artifacts_api.SaveArtifactVersionRequest(
            content_text="hello",
            base_version_number=1,
        )
        with patch.object(artifacts_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(artifacts_api, "_require_artifact", return_value={"artifact_id": "art-1"}), \
             patch.object(artifacts_api.sas, "save_user_edit", side_effect=ArtifactConflictError("conflict")):
            with self.assertRaises(HTTPException) as cm:
                artifacts_api.api_save_user_edit("art-1", req, self._user())
        self.assertEqual(cm.exception.status_code, 409)

    def test_api_save_user_edit_maps_validation_to_422(self):
        from fastapi import HTTPException
        from app.api.v1 import artifacts as artifacts_api
        from app.services.session_artifact_service import ArtifactValidationError

        conn = MagicMock()
        req = artifacts_api.SaveArtifactVersionRequest(
            content_text="hello",
            base_version_number=1,
        )
        with patch.object(artifacts_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(artifacts_api, "_require_artifact", return_value={"artifact_id": "art-1"}), \
             patch.object(artifacts_api.sas, "save_user_edit", side_effect=ArtifactValidationError("bad payload")):
            with self.assertRaises(HTTPException) as cm:
                artifacts_api.api_save_user_edit("art-1", req, self._user())
        self.assertEqual(cm.exception.status_code, 422)


class TestDefaultSkillStatusQueries(unittest.TestCase):
    def test_list_sessions_status_query_checks_permission_loss(self):
        from app.services import chat_service

        with patch.object(chat_service, "fetch_one", return_value={"cnt": 0}), \
             patch.object(chat_service, "fetch_all", return_value=[]) as mock_fetch_all:
            chat_service.list_sessions(MagicMock(), user_id="u1")
            query = mock_fetch_all.call_args[0][1]
            self.assertIn("skill_installs", query)
            self.assertIn("visibility_scope = 'system'", query)
            self.assertIn("execution_profile != 'general_flexible'", query)

    def test_get_session_status_query_checks_permission_loss(self):
        from app.services import chat_service

        with patch.object(chat_service, "fetch_one", return_value={}) as mock_fetch_one:
            chat_service.get_session(MagicMock(), "sess-1")
            query = mock_fetch_one.call_args[0][1]
            self.assertIn("skill_installs", query)
            self.assertIn("visibility_scope = 'system'", query)
            self.assertIn("execution_profile != 'general_flexible'", query)


class TestSessionAccessHelper(unittest.TestCase):
    def test_require_session_access_allows_admin(self):
        from app.api.v1 import chat as chat_api

        with patch.object(chat_api, "get_session", return_value={"session_id": "s1", "user_id": "owner"}):
            out = chat_api._require_session_access(
                MagicMock(),
                "s1",
                user_id="admin-user",
                is_admin=True,
            )
            self.assertEqual(out["session_id"], "s1")

    def test_require_session_access_rejects_cross_user_member(self):
        from fastapi import HTTPException
        from app.api.v1 import chat as chat_api

        with patch.object(chat_api, "get_session", return_value={"session_id": "s1", "user_id": "owner"}):
            with self.assertRaises(HTTPException) as cm:
                chat_api._require_session_access(
                    MagicMock(),
                    "s1",
                    user_id="other-member",
                    is_admin=False,
                )
        self.assertEqual(cm.exception.status_code, 403)


class TestChildArtifactDeliveryRetry(unittest.TestCase):
    def test_recovered_event_is_appended_after_existing_failure_projection(self):
        from app.api.v1 import chat as chat_api

        progress = {
            "tool-1": {
                "runId": "parent-1",
                "events": [{
                    "seq": 1,
                    "event_type": "child_artifact_delivery_failed",
                    "status": "error",
                    "label": "文件交付失败",
                }],
            },
        }
        receipt = {
            "result_json": json.dumps({
                "code": "child_artifact_delivery_failed",
                "child_run_id": "child-1",
            }),
        }
        with patch.object(chat_api, "fetch_all", return_value=[receipt]), \
             patch.object(chat_api, "fetch_one", return_value={"event_id": "event-1"}):
            chat_api._attach_child_delivery_events(MagicMock(), progress)

        events = progress["tool-1"]["events"]
        self.assertEqual(
            [event["event_type"] for event in events],
            ["child_artifact_delivery_failed", "artifact_delivery_recovered"],
        )
        self.assertFalse(events[-1]["payload"]["delivery_retryable"])

    def test_retry_rebridges_existing_run_once_without_rerunning_skill(self):
        from types import SimpleNamespace

        from app.api.v1 import chat as chat_api

        conn = MagicMock()
        recovery = {"persisted": False}
        run = {
            "run_id": "child-1",
            "skill_id": "skill-ppt",
            "skill_version_id": "version-ppt",
            "skill_name": "PPT Skill",
            "user_id": "owner-1",
            "status": "success",
            "runtime_mode": "default",
            "output": "done",
            "output_artifacts_json": [{"name": "deck.pptx", "path": "deck.pptx"}],
            "warnings_json": [],
            "options_json": {
                "_source": "default_agent_child_skill",
                "chat_session_id": "session-1",
                "parent_agent_run_id": "parent-1",
                "parent_agent_invocation_id": "invocation-1",
            },
            "launch_contract_json": {
                "contract_schema_version": "v3",
                "mode": "job",
                "result_surface": "artifact_preview",
                "runner_scope": "general",
                "export_formats": ["pptx"],
                "completion": {
                    "schema_version": "completion_v1",
                    "kind": "artifact",
                    "min_count": 1,
                    "formats": ["pptx"],
                    "validator_ids": ["artifact_file_v1"],
                },
            },
            "output_object_types_json": ["artifact"],
            "evidence_convergence_json": None,
        }

        def fake_fetch_one(_conn, query, _params=None):
            if "FROM general_runs run" in query:
                return dict(run)
            if "FROM chat_agent_turns turn" in query:
                return {"message_id": "parent-message-1"}
            if "event_type='artifact_delivery_recovered'" in query:
                return {"event_id": "event-1"} if recovery["persisted"] else None
            return None

        def append_event(*_args, **_kwargs):
            recovery["persisted"] = True

        user = SimpleNamespace(user_id="admin-1", role="admin")
        with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(
                 chat_api,
                 "_require_session_access",
                 return_value={"session_id": "session-1", "user_id": "owner-1"},
             ), \
             patch.object(chat_api, "fetch_one", side_effect=fake_fetch_one) as fetch_one_mock, \
             patch(
                 "app.services.chat_inline_artifact_service.build_skill_tool_result",
                 return_value={"child_run_id": "child-1", "artifacts": [{"path": "deck.pptx"}]},
             ), \
             patch(
                 "app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session",
                 return_value=[{"artifact_id": "artifact-1"}],
             ) as bridge, \
             patch(
                 "app.services.chat_inline_artifact_service.verify_artifact_delivery",
                 return_value={
                     "ok": True,
                     "artifact_metas": [{"artifact_id": "artifact-1"}],
                 },
             ) as verify, \
             patch(
                 "app.services.general_run_event_service.append_general_run_event",
                 side_effect=append_event,
             ) as append, \
             patch("app.services.general_task_service.run_skill_sync") as rerun:
            first = chat_api.api_retry_child_artifact_delivery(
                "session-1", "child-1", user
            )
            second = chat_api.api_retry_child_artifact_delivery(
                "session-1", "child-1", user
            )

        self.assertTrue(first["recovered"])
        self.assertFalse(first["already_delivered"])
        self.assertFalse(second["recovered"])
        self.assertTrue(second["already_delivered"])
        self.assertEqual(append.call_count, 1)
        self.assertEqual(bridge.call_count, 2)
        self.assertEqual(verify.call_count, 2)
        self.assertTrue(all(call.kwargs["user_id"] == "owner-1" for call in bridge.call_args_list))
        self.assertTrue(all(call.kwargs["user_id"] == "owner-1" for call in verify.call_args_list))
        parent_queries = [
            call for call in fetch_one_mock.call_args_list
            if "FROM chat_agent_turns turn" in call.args[1]
        ]
        self.assertEqual(
            parent_queries[0].args[2],
            ("parent-1", "session-1", "invocation-1"),
        )
        rerun.assert_not_called()


class TestSessionAccessAdminRoutes(unittest.TestCase):
    def test_controlled_publication_feedback_uses_server_bound_contract_context(self):
        from app.api.v1 import chat as chat_api
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import DocumentFeedbackStateRequest

        conn = MagicMock()
        session = {"session_id": "s1", "user_id": "owner"}
        context = {"context_type": "controlled_document_scope_qa", "scope_hash": "scope-1"}
        current_user = CurrentUser(
            user_id="owner", role="member", display_name="Owner", auth_method="test"
        )
        with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(chat_api, "_require_session_access", return_value=session), \
             patch.object(chat_api, "_document_context", return_value=None), \
             patch(
                 "app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract",
                 return_value={"document_context": context},
             ) as load_contract, \
             patch.object(
                 chat_api,
                 "set_document_message_feedback",
                 return_value={"reaction": "up"},
             ) as set_feedback:
            result = chat_api.api_set_document_feedback(
                "s1",
                "m1",
                DocumentFeedbackStateRequest(reaction="up"),
                current_user,
            )
        load_contract.assert_called_once_with(
            conn,
            chat_session_id="s1",
            actor_user_id="owner",
            lock=False,
        )
        self.assertEqual(context, set_feedback.call_args.kwargs["context"])
        conn.commit.assert_called_once()
        self.assertEqual("up", result["reaction"])

    def test_document_feedback_route_allows_admin_cross_user_access(self):
        from app.api.v1 import chat as chat_api
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import DocumentFeedbackStateRequest

        conn = MagicMock()
        session = {"session_id": "s1", "user_id": "owner"}
        current_user = CurrentUser(user_id="admin-user", role="admin", display_name="Admin", auth_method="test")
        with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(chat_api, "_require_session_access", return_value=session) as require_access, \
             patch.object(chat_api, "_document_context", return_value={"run_id": "run-1"}), \
             patch.object(chat_api, "set_document_message_feedback", return_value={"reaction": "up"}) as set_feedback:
            result = chat_api.api_set_document_feedback(
                "s1",
                "m1",
                DocumentFeedbackStateRequest(reaction="up"),
                current_user,
            )
        require_access.assert_called_once_with(conn, "s1", user_id="admin-user", is_admin=True)
        set_feedback.assert_called_once()
        conn.commit.assert_called_once()
        self.assertEqual(result["reaction"], "up")

    def test_document_source_route_allows_admin_cross_user_access(self):
        from app.api.v1 import chat as chat_api
        from app.schemas.auth import CurrentUser

        current_user = CurrentUser(user_id="admin-user", role="admin", display_name="Admin", auth_method="test")
        for prefix in ("approved", "structure", "visual_page"):
            with self.subTest(prefix=prefix):
                conn = MagicMock()
                session = {"session_id": "s1", "user_id": "owner"}
                source_key = prefix + "_" + "a" * 32
                with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
                     patch.object(chat_api, "_require_session_access", return_value=session) as require_access, \
                     patch.object(chat_api, "_document_context", return_value={"run_id": "run-1"}), \
                     patch("app.services.document_distillation_lifecycle_service.validate_pinned_context"), \
                     patch.object(chat_api, "_document_run_dir", return_value=Path("/tmp/run-1")), \
                     patch.object(chat_api, "load_document_answer_source", return_value={"source_key": source_key}) as load_source:
                    result = chat_api.api_get_document_answer_source("s1", "m1", source_key, current_user)
                require_access.assert_called_once_with(conn, "s1", user_id="admin-user", is_admin=True)
                load_source.assert_called_once()
                conn.rollback.assert_called_once()
                self.assertEqual(result["source_key"], source_key)


class TestSessionUploadDownload(unittest.TestCase):
    def _user(self, *, role: str = "user"):
        from types import SimpleNamespace

        return SimpleNamespace(user_id="u1", role=role)

    def test_download_upload_masks_not_in_session_as_404(self):
        from fastapi import HTTPException
        from app.api.v1 import chat as chat_api

        conn = MagicMock()
        with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(chat_api, "_require_session_access", return_value={"session_id": "s1"}), \
             patch.object(chat_api, "_session_has_attachment_file", return_value=False):
            with self.assertRaises(HTTPException) as cm:
                chat_api.api_download_session_upload("s1", "file-x", self._user())
        self.assertEqual(cm.exception.status_code, 404)
        self.assertEqual(cm.exception.detail, "file not found")

    def test_download_upload_masks_missing_file_row_as_404(self):
        from fastapi import HTTPException
        from app.api.v1 import chat as chat_api

        conn = MagicMock()
        with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(chat_api, "_require_session_access", return_value={"session_id": "s1"}), \
             patch.object(chat_api, "_session_has_attachment_file", return_value=True), \
             patch.object(chat_api, "fetch_one", return_value=None):
            with self.assertRaises(HTTPException) as cm:
                chat_api.api_download_session_upload("s1", "file-x", self._user())
        self.assertEqual(cm.exception.status_code, 404)
        self.assertEqual(cm.exception.detail, "file not found")

    def test_download_upload_masks_missing_payload_as_404(self):
        from fastapi import HTTPException
        from app.api.v1 import chat as chat_api

        conn = MagicMock()
        with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(chat_api, "_require_session_access", return_value={"session_id": "s1"}), \
             patch.object(chat_api, "_session_has_attachment_file", return_value=True), \
             patch.object(chat_api, "fetch_one", return_value={"original_name": "demo.pdf", "stored_path": "/tmp/missing.pdf"}), \
             patch("app.core.config.normalize_stored_path", return_value="/tmp/missing.pdf"):
            with self.assertRaises(HTTPException) as cm:
                chat_api.api_download_session_upload("s1", "file-x", self._user())
        self.assertEqual(cm.exception.status_code, 404)
        self.assertEqual(cm.exception.detail, "file not found")

    def test_download_upload_masks_malformed_storage_key_as_404(self):
        from fastapi import HTTPException
        from app.api.v1 import chat as chat_api
        from app.core.storage import StorageKeyError

        conn = MagicMock()
        with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
             patch.object(chat_api, "_require_session_access", return_value={"session_id": "s1"}), \
             patch.object(chat_api, "_session_has_attachment_file", return_value=True), \
             patch.object(
                 chat_api,
                 "fetch_one",
                 return_value={
                     "original_name": "demo.pdf",
                     "storage_backend": "local",
                     "storage_key": "../escape.pdf",
                     "stored_path": None,
                 },
             ), \
             patch.object(
                 chat_api,
                 "require_local_path",
                 side_effect=StorageKeyError("STORAGE_KEY_PATH_TRAVERSAL"),
             ):
            with self.assertRaises(HTTPException) as cm:
                chat_api.api_download_session_upload("s1", "file-x", self._user())
        self.assertEqual(cm.exception.status_code, 404)
        self.assertEqual(cm.exception.detail, "file not found")

    def test_download_upload_uses_storage_key_suffix_when_name_missing(self):
        from app.api.v1 import chat as chat_api
        from fastapi.responses import FileResponse

        conn = MagicMock()
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp_dir:
            file_path = Path(tmp_dir) / "file-x.pdf"
            file_path.write_bytes(b"%PDF-1.4 test")

            with patch.object(chat_api, "get_conn", return_value=nullcontext(conn)), \
                 patch.object(chat_api, "_require_session_access", return_value={"session_id": "s1"}), \
                 patch.object(chat_api, "_session_has_attachment_file", return_value=True), \
                 patch.object(
                     chat_api,
                     "fetch_one",
                     return_value={
                         "original_name": None,
                         "storage_backend": "local",
                         "storage_key": "uploads/file-x.pdf",
                         "stored_path": None,
                     },
                 ), \
                 patch.object(chat_api, "require_local_path", return_value=file_path):
                response = chat_api.api_download_session_upload("s1", "file-x", self._user())

        self.assertIsInstance(response, FileResponse)
        self.assertEqual(response.media_type, "application/pdf")
        cd = response.headers.get("Content-Disposition", "")
        self.assertIn('filename="file-x.pdf"', cd)
        self.assertIn("filename*=UTF-8''file-x.pdf", cd)


class TestReadFileContent(unittest.TestCase):
    def test_malformed_storage_key_returns_empty_string_and_logs_warning(self):
        from app.api.v1 import chat as chat_api
        from app.core.storage import StorageKeyError

        with patch.object(
            chat_api,
            "resolve_file_reference_path",
            side_effect=StorageKeyError("STORAGE_KEY_PATH_TRAVERSAL"),
        ), patch.object(chat_api, "logger") as mock_logger:
            result = chat_api._read_file_content(
                {"storage_backend": "local", "storage_key": "../escape.pdf"},
            )

        self.assertEqual(result, "")
        mock_logger.warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
