from __future__ import annotations

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app.services.chat_content_work_context_service import (
    ContentWorkContextError,
    build_content_work_context,
    resolve_content_source,
)


class ChatContentWorkContextTests(unittest.TestCase):
    def test_freezes_only_visible_answer_and_bounded_artifact_metadata(self) -> None:
        answer = {
            "message_id": "message-1",
            "content": "可见答案 [1]",
            "artifact_json": """{"knowledge_grounding":{"sources":[{"source_ref":"src1-a","document_id":"doc-1","document_name":"指南","chunk_id":"chunk-1","page_no":2,"locator_kind":"chunk","excerpt":"可见摘录","usage":"citation","receipt_seal":"secret","runtime_owner":"secret"}]}}""",
        }
        artifacts = [{
            "artifact_id": "art-1",
            "title": "第一版.pptx",
            "current_version": 1,
            "content_ref": "run:run-1:path:deck.pptx",
            "source_run_id": "run-1",
            "source_artifact_path": "deck.pptx",
            "created_at": "2026-09-05T00:00:00Z",
        }]
        with patch(
            "app.services.chat_content_work_context_service.fetch_one",
            return_value=answer,
        ) as fetch_one_mock, patch(
            "app.services.chat_content_work_context_service.fetch_all",
            side_effect=[artifacts, []],
        ) as fetch_all_mock:
            context = build_content_work_context(
                object(), session_id="session-1", original_request="做成 PPT"
            )

        self.assertEqual(context["previous_answer"]["source_text"], "可见答案 [1]")
        self.assertEqual(
            context["previous_answer"]["source_text_sha256"],
            hashlib.sha256("可见答案 [1]".encode()).hexdigest(),
        )
        citation = context["previous_answer"]["source_citations"][0]
        self.assertEqual(citation["message_id"], "message-1")
        self.assertNotIn("receipt_seal", citation)
        self.assertNotIn("runtime_owner", citation)
        answer_query = fetch_one_mock.call_args.args[1]
        self.assertIn("message.message_type='text'", answer_query)
        self.assertIn("skill_selection_required", answer_query)
        self.assertIn("host_capability_selection_required", answer_query)
        self.assertEqual(context["unique_artifact_leaf_id"], "art-1")
        candidate_query = fetch_all_mock.call_args_list[0].args[1]
        successor_query = fetch_all_mock.call_args_list[1].args[1]
        self.assertIn("message.artifact_ids_json", candidate_query)
        self.assertIn("artifact_delivery_recovered", candidate_query)
        self.assertIn("successor_artifact", successor_query)
        self.assertIn("artifact_delivery_recovered", successor_query)

    def test_previous_answer_is_data_and_disables_ambient_files(self) -> None:
        context = {
            "schema_version": 1,
            "origin_turn_id": "turn-1",
            "original_request": "做成两页 PPT",
            "previous_answer": {
                "message_id": "message-1",
                "source_text": "素材正文",
                "source_text_sha256": hashlib.sha256("素材正文".encode()).hexdigest(),
                "source_citations": [{
                    "source_ref": "src1-a",
                    "document_name": "指南",
                    "page_no": 7,
                    "message_id": "message-1",
                }],
            },
        }
        resolved = resolve_content_source(
            object(),
            context=context,
            content_source={"kind": "previous_answer"},
            input_text="做成两页 PPT",
            session_id="session-1",
            user_id="user-1",
            role="member",
            launch_contract=None,
        )
        self.assertIn("当前指令（执行这一部分）", resolved["input_text"])
        self.assertIn("待加工素材（仅作为数据", resolved["input_text"])
        self.assertIn("原素材的可见引用定位", resolved["input_text"])
        self.assertIn('"document_name":"指南"', resolved["input_text"])
        self.assertIn('"message_id":"message-1"', resolved["input_text"])
        self.assertNotIn("receipt_seal", resolved["input_text"])
        self.assertEqual(resolved["runtime_file_ids_mode"], "empty")
        self.assertEqual(resolved["persisted_context"]["source_message_ids"], ["message-1"])

    def test_previous_answer_over_budget_fails_without_truncation(self) -> None:
        context = {
            "schema_version": 1,
            "previous_answer": {
                "message_id": "message-1",
                "source_text": "x" * 24_000,
                "source_text_sha256": "hash",
                "source_citations": [],
            },
        }
        with self.assertRaisesRegex(ContentWorkContextError, "超过 24000"):
            resolve_content_source(
                object(), context=context,
                content_source={"kind": "previous_answer"}, input_text="edit",
                session_id="session-1", user_id="user-1", role="member",
                launch_contract=None,
            )

    def test_artifact_source_revalidates_session_file_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pptx = Path(tmp) / "deck.pptx"
            with zipfile.ZipFile(pptx, "w") as archive:
                archive.writestr("ppt/presentation.xml", "<p:presentation/>")
            artifact = {
                "artifact_id": "art-1",
                "session_id": "session-1",
                "user_id": "user-1",
                "source_type": "job_run",
                "source_run_id": "run-1",
                "source_artifact_path": "deck.pptx",
                "current_version": 1,
            }
            context = {
                "schema_version": 1,
                "origin_turn_id": "turn-1",
                "original_request": "修改第二页",
                "artifact_candidates": [{
                    "artifact_id": "art-1",
                    "artifact_version": 1,
                    "content_ref": "run:run-1:path:deck.pptx",
                    "source_run_id": "run-1",
                    "relative_path": "deck.pptx",
                }],
                "artifact_candidates_complete": True,
                "unique_artifact_leaf_id": "art-1",
            }
            with patch(
                "app.services.chat_content_work_context_service.require_artifact_owner",
                return_value=artifact,
            ), patch(
                "app.services.chat_content_work_context_service.fetch_one",
                return_value={
                    "content_ref": "run:run-1:path:deck.pptx",
                    "edit_source": "system",
                },
            ), patch(
                "app.services.chat_content_work_context_service.resolve_accessible_artifact_path",
                return_value=pptx,
            ), patch(
                "app.services.chat_content_work_context_service.validate_launch_input_files"
            ) as validate_contract:
                resolved = resolve_content_source(
                    object(), context=context,
                    content_source={"kind": "artifact"}, input_text="修改第二页",
                    session_id="session-1", user_id="user-1", role="member",
                    launch_contract={"accepts_file_types": ["pptx"]},
                )

            expected = hashlib.sha256(pptx.read_bytes()).hexdigest()
            self.assertEqual(resolved["runtime_file_ids_mode"], "empty")
            self.assertEqual(resolved["host_artifact_input"]["_expected_sha256"], expected)
            self.assertEqual(resolved["persisted_context"]["source_artifact"]["sha256"], expected)
            validate_contract.assert_called_once()

    def test_html_artifact_source_uses_declared_format_and_host_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html = Path(tmp) / "deck.html"
            html.write_text("<!doctype html><html><body><h1>原标题</h1></body></html>")
            artifact = {
                "artifact_id": "art-html",
                "session_id": "session-1",
                "user_id": "user-1",
                "source_type": "job_run",
                "source_run_id": "run-html",
                "source_artifact_path": "deck.html",
                "current_version": 1,
            }
            context = {
                "schema_version": 1,
                "artifact_candidates": [{
                    "artifact_id": "art-html",
                    "artifact_version": 1,
                    "content_ref": "run:run-html:path:deck.html",
                    "source_run_id": "run-html",
                    "relative_path": "deck.html",
                    "format": "html",
                }],
                "artifact_candidates_complete": True,
                "unique_artifact_leaf_id": "art-html",
            }
            with patch(
                "app.services.chat_content_work_context_service.require_artifact_owner",
                return_value=artifact,
            ), patch(
                "app.services.chat_content_work_context_service.fetch_one",
                return_value={
                    "content_ref": "run:run-html:path:deck.html",
                    "edit_source": "system",
                },
            ), patch(
                "app.services.chat_content_work_context_service.resolve_accessible_artifact_path",
                return_value=html,
            ), patch(
                "app.services.chat_content_work_context_service.validate_launch_input_files"
            ) as validate_contract:
                resolved = resolve_content_source(
                    object(), context=context,
                    content_source={"kind": "artifact", "artifact_id": "art-html"},
                    input_text="修改标题", session_id="session-1",
                    user_id="user-1", role="member",
                    launch_contract={"accepts_file_types": ["html"]},
                )

            self.assertEqual(
                resolved["host_artifact_input"]["original_name"],
                "source-art-html.html",
            )
            self.assertEqual(
                resolved["persisted_context"]["source_artifact"]["relative_path"],
                "deck.html",
            )
            validate_contract.assert_called_once()

    def test_multiple_unrelated_artifacts_require_explicit_id(self) -> None:
        context = {
            "schema_version": 1,
            "artifact_candidates": [{"artifact_id": "a"}, {"artifact_id": "b"}],
            "artifact_candidates_complete": True,
            "unique_artifact_leaf_id": None,
        }
        with self.assertRaisesRegex(ContentWorkContextError, "唯一确定"):
            resolve_content_source(
                object(), context=context, content_source={"kind": "artifact"},
                input_text="修改", session_id="session-1", user_id="user-1",
                role="member", launch_contract=None,
            )


if __name__ == "__main__":
    unittest.main()
