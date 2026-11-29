from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import HTTPException

from app.schemas.auth import CurrentUser


class TestChatInlineArtifactService(unittest.TestCase):
    def test_build_skill_tool_result_prefers_existing_html_artifact(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts" / "run-1"
            artifact_dir.mkdir(parents=True, exist_ok=True)
            (artifact_dir / "report.html").write_text("<html>ok</html>", encoding="utf-8")

            settings = MagicMock(storage_root=tmpdir)
            with patch("app.services.chat_inline_artifact_service.get_settings", return_value=settings):
                from app.services.chat_inline_artifact_service import build_skill_tool_result

                result = build_skill_tool_result(
                    "Demo Skill",
                    {
                        "run_id": "run-1",
                        "output": "短摘要",
                        "runtime_mode": "deep_agent",
                        "artifacts": [{"name": "report.html", "path": "report.html", "size_bytes": 15}],
                    },
                )

        self.assertEqual(result["output_format"], "text")
        self.assertEqual(result["original_output_format"], "html")
        self.assertEqual(result["inline_artifact"]["source"], "artifact_file")
        self.assertEqual(result["inline_artifact"]["filename"], "report.html")
        self.assertIn("HTML", result["output"])

    def test_build_skill_tool_result_filters_selected_artifact_from_artifacts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts" / "run-1b"
            artifact_dir.mkdir(parents=True, exist_ok=True)
            (artifact_dir / "report.html").write_text("<html>ok</html>", encoding="utf-8")

            settings = MagicMock(storage_root=tmpdir)
            with patch("app.services.chat_inline_artifact_service.get_settings", return_value=settings):
                from app.services.chat_inline_artifact_service import build_skill_tool_result

                result = build_skill_tool_result(
                    "Demo Skill",
                    {
                        "run_id": "run-1b",
                        "output": "短摘要",
                        "runtime_mode": "deep_agent",
                        "artifacts": [
                            {"name": "report.html", "path": "report.html", "size_bytes": 15},
                            {"name": "notes.txt", "path": "notes.txt", "size_bytes": 5},
                        ],
                    },
                )

        self.assertEqual(result["inline_artifact"]["filename"], "report.html")
        self.assertEqual(result["artifacts"], [{"name": "notes.txt", "path": "notes.txt", "size_bytes": 5}])

    def test_build_skill_tool_result_ignores_artifact_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_root = Path(tmpdir) / "artifacts"
            artifact_dir = artifact_root / "run-1c"
            artifact_dir.mkdir(parents=True, exist_ok=True)
            (artifact_root / "outside.html").write_text("<html>secret</html>", encoding="utf-8")

            settings = MagicMock(storage_root=tmpdir)
            with patch("app.services.chat_inline_artifact_service.get_settings", return_value=settings):
                from app.services.chat_inline_artifact_service import build_skill_tool_result

                result = build_skill_tool_result(
                    "Demo Skill",
                    {
                        "run_id": "run-1c",
                        "output": "短摘要",
                        "runtime_mode": "deep_agent",
                        "artifacts": [{"name": "outside.html", "path": "../outside.html", "size_bytes": 19}],
                    },
                )

        self.assertNotIn("inline_artifact", result)
        self.assertEqual(result["output"], "短摘要")

    def test_build_skill_tool_result_persists_large_stdout_html(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = MagicMock(storage_root=tmpdir)
            html = "<html>" + ("x" * 5000) + "</html>"
            with patch("app.services.chat_inline_artifact_service.get_settings", return_value=settings):
                from app.services.chat_inline_artifact_service import build_skill_tool_result

                result = build_skill_tool_result(
                    "Slides Skill",
                    {
                        "run_id": "run-2",
                        "output": html,
                        "runtime_mode": "deep_agent",
                    },
                )

            stored = Path(tmpdir) / "artifacts" / "run-2" / "_chat_output.html"
            self.assertTrue(stored.is_file())
            self.assertEqual(stored.read_text(encoding="utf-8"), html)
            self.assertEqual(result["output_format"], "text")
            self.assertEqual(result["inline_artifact"]["source"], "stdout_html")
            self.assertEqual(result["inline_artifact"]["filename"], "_chat_output.html")

    def test_build_skill_tool_result_keeps_small_html_inline(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = MagicMock(storage_root=tmpdir)
            with patch("app.services.chat_inline_artifact_service.get_settings", return_value=settings):
                from app.services.chat_inline_artifact_service import build_skill_tool_result

                result = build_skill_tool_result(
                    "Small Skill",
                    {
                        "run_id": "run-3",
                        "output": "<html><body>hi</body></html>",
                        "runtime_mode": "deep_agent",
                    },
                )

        self.assertEqual(result["output_format"], "html")
        self.assertNotIn("inline_artifact", result)
        self.assertIn("<html>", result["output"])

    def test_build_skill_tool_result_strips_internal_tool_markup_from_output(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = MagicMock(storage_root=tmpdir)
            with patch("app.services.chat_inline_artifact_service.get_settings", return_value=settings):
                from app.services.chat_inline_artifact_service import build_skill_tool_result

                result = build_skill_tool_result(
                    "Demo Skill",
                    {
                        "run_id": "run-4a",
                        "output": (
                            "执行中\n"
                            "<|tool_calls_section_begin|><|tool_call_begin|>functions.ReadFile:2"
                            '<|tool_call_argument_begin|>{"file_path":"/skill/references/pitfalls.md"}'
                            "<|tool_call_end|><|tool_calls_section_end|>\n"
                            "执行完成"
                        ),
                        "runtime_mode": "deep_agent",
                    },
                )

        self.assertEqual(result["output"], "执行中\n\n执行完成")
        self.assertNotIn("functions.ReadFile", result["output"])

    def test_build_skill_tool_result_hides_output_file_location_lines(self):
        from app.services.chat_inline_artifact_service import build_skill_tool_result

        result = build_skill_tool_result(
            "PPT Skill",
            {
                "run_id": "run-ppt-1",
                "output": "已完成 PPT 生成。\n文件位置： /output/playstation-intro.pptx",
                "runtime_mode": "deep_agent",
                "artifacts": [
                    {"name": "playstation-intro.pptx", "path": "playstation-intro.pptx", "size_bytes": 1024},
                ],
            },
        )

        self.assertEqual(result["output"], "已完成 PPT 生成。")
        self.assertNotIn("/output/", result["output"])
        self.assertEqual(result["artifacts"][0]["path"], "playstation-intro.pptx")

    def test_build_skill_tool_result_replaces_inline_output_path_with_filename(self):
        from app.services.chat_inline_artifact_service import build_skill_tool_result

        result = build_skill_tool_result(
            "PPT Skill",
            {
                "run_id": "run-ppt-2",
                "output": "PPT 已生成，可下载 /output/decks/playstation-intro.pptx。",
                "runtime_mode": "deep_agent",
                "artifacts": [
                    {
                        "name": "playstation-intro.pptx",
                        "path": "decks/playstation-intro.pptx",
                        "size_bytes": 2048,
                    },
                ],
            },
        )

        self.assertIn("playstation-intro.pptx", result["output"])
        self.assertNotIn("/output/", result["output"])

    def test_build_skill_tool_result_uses_download_hint_when_output_only_path(self):
        from app.services.chat_inline_artifact_service import build_skill_tool_result

        result = build_skill_tool_result(
            "PPT Skill",
            {
                "run_id": "run-ppt-3",
                "output": "文件位置： /output/playstation-intro.pptx",
                "runtime_mode": "deep_agent",
                "artifacts": [
                    {"name": "playstation-intro.pptx", "path": "playstation-intro.pptx", "size_bytes": 1024},
                ],
            },
        )

        self.assertEqual(result["output"], "已生成文件，可通过下方文件按钮下载。")
        self.assertNotIn("/output/", result["output"])

    def test_bridge_run_artifacts_to_session_marks_pptx_as_download_only(self):
        from app.services.chat_inline_artifact_service import bridge_run_artifacts_to_session

        created_row = {
            "artifact_id": "art_1",
            "title": "deck.pptx",
            "content_type": "code",
            "current_version": 1,
            "editable": False,
            "previewable": False,
            "source_artifact_path": "deck.pptx",
        }
        with patch("app.services.chat_inline_artifact_service.validate_run_artifact_file", return_value=MagicMock(valid=True)) as _mock_validate, \
             patch("app.services.session_artifact_service.create_artifact", return_value=created_row) as mock_create, \
             patch("app.services.chat_artifact_metrics.emit_artifact_metric"), \
             patch("app.services.session_artifact_service.append_artifact_id_to_message"):
            metas = bridge_run_artifacts_to_session(
                MagicMock(),
                session_id="sess-1",
                user_id="user-1",
                run_id="run-1",
                skill_name="PPTX Skill",
                tool_result_payload={
                    "artifacts": [
                        {"name": "deck.pptx", "path": "deck.pptx", "size_bytes": 123},
                    ],
                },
            )

        self.assertEqual(len(metas), 1)
        self.assertFalse(metas[0]["editable"])
        self.assertFalse(mock_create.call_args.kwargs["previewable"])
        self.assertFalse(mock_create.call_args.kwargs["editable"])

    def test_bridge_run_artifacts_to_session_skips_invalid_pptx_on_disk(self):
        from app.services.chat_inline_artifact_service import bridge_run_artifacts_to_session

        invalid = MagicMock(valid=False, reason="zip_signature_missing")
        with patch("app.services.chat_inline_artifact_service.validate_run_artifact_file", return_value=invalid), \
             patch("app.services.session_artifact_service.create_artifact") as mock_create, \
             patch("app.services.chat_artifact_metrics.emit_artifact_metric"), \
             patch("app.services.session_artifact_service.append_artifact_id_to_message"):
            metas = bridge_run_artifacts_to_session(
                MagicMock(),
                session_id="sess-1",
                user_id="user-1",
                run_id="run-1",
                skill_name="PPTX Skill",
                tool_result_payload={
                    "artifacts": [
                        {"name": "deck.pptx", "path": "deck.pptx", "size_bytes": 236},
                    ],
                },
            )

        self.assertEqual(metas, [])
        mock_create.assert_not_called()

    def test_delivery_requires_indexed_downloadable_completion_artifact(self):
        from app.services.chat_inline_artifact_service import verify_artifact_delivery

        row = {
            "artifact_id": "art-1",
            "title": "deck.pptx",
            "content_type": "code",
            "current_version": 1,
            "editable": False,
            "source_artifact_path": "deck.pptx",
        }
        completion = SimpleNamespace(kind="artifact", formats=["pptx"], min_count=1)
        with patch(
            "app.services.chat_inline_artifact_service.fetch_all",
            return_value=[row],
        ), patch(
            "app.services.chat_inline_artifact_service.fetch_one",
            return_value={"artifact_ids_json": '["art-1"]'},
        ), patch(
            "app.services.run_artifact_service.resolve_accessible_artifact_path",
            return_value=Path(__file__),
        ), patch(
            "app.services.chat_inline_artifact_service.validate_run_artifact_file",
            return_value=MagicMock(valid=True),
        ):
            delivered = verify_artifact_delivery(
                MagicMock(), session_id="session-1", user_id="user-1",
                role="member", run_id="run-1", completion=completion,
                tool_call_message_id="message-1",
            )
        self.assertTrue(delivered["ok"])
        self.assertEqual([item["artifact_id"] for item in delivered["artifact_metas"]], ["art-1"])

        with patch(
            "app.services.chat_inline_artifact_service.fetch_all",
            return_value=[],
        ), patch(
            "app.services.chat_inline_artifact_service.fetch_one",
            return_value={"artifact_ids_json": "[]"},
        ):
            missing = verify_artifact_delivery(
                MagicMock(), session_id="session-1", user_id="user-1",
                role="member", run_id="run-1", completion=completion,
                tool_call_message_id="message-1",
            )
        self.assertFalse(missing["ok"])

    def test_delivery_fails_when_downloadable_artifact_is_not_on_parent_message(self):
        from app.services.chat_inline_artifact_service import verify_artifact_delivery

        row = {
            "artifact_id": "art-1",
            "title": "deck.pptx",
            "content_type": "code",
            "current_version": 1,
            "editable": False,
            "source_artifact_path": "deck.pptx",
        }
        completion = SimpleNamespace(kind="artifact", formats=["pptx"], min_count=1)
        with patch(
            "app.services.chat_inline_artifact_service.fetch_all", return_value=[row],
        ), patch(
            "app.services.chat_inline_artifact_service.fetch_one",
            return_value={"artifact_ids_json": "[]"},
        ), patch(
            "app.services.run_artifact_service.resolve_accessible_artifact_path",
            return_value=Path(__file__),
        ), patch(
            "app.services.chat_inline_artifact_service.validate_run_artifact_file",
            return_value=MagicMock(valid=True),
        ):
            delivery = verify_artifact_delivery(
                MagicMock(), session_id="session-1", user_id="user-1",
                role="member", run_id="run-1", completion=completion,
                tool_call_message_id="message-1",
            )

        self.assertFalse(delivery["ok"])
        self.assertFalse(delivery["message_association_ok"])


class TestChatArtifactDownloadEndpoint(unittest.TestCase):
    def _make_user(self, user_id: str, role: str = "member") -> CurrentUser:
        return CurrentUser(user_id=user_id, role=role, display_name=user_id, auth_method="test")

    def test_batch_report_download_adds_live_reviews_only_to_registered_report_path(self):
        from app.api.v1.chat import download_artifact
        from fastapi.responses import FileResponse

        relative = 'exports/batch-synthetic.docx'
        path = Path('/tmp') / relative
        with patch('app.api.v1.chat.get_conn') as connection, \
                patch('app.services.run_artifact_service.resolve_accessible_artifact_path', return_value=path) as resolve, \
                patch('app.api.v1.chat.fetch_one', return_value=dict(docx_path=relative, xlsx_path=None)), \
                patch('app.services.batch_report_service.download_scope_reviews', return_value=b'with live reviews') as export:
            actor = self._make_user('owner')
            unrelated = download_artifact('run', 'exports/batch-older.docx', download=1, current_user=actor)
            self.assertIsInstance(unrelated, FileResponse)
            export.assert_not_called()
            response = download_artifact('run', relative, download=1, current_user=actor)
            self.assertEqual(response.body, b'with live reviews')
            self.assertEqual(response.headers['cache-control'], 'private, no-store')
            export.assert_called_once_with(connection.return_value.__enter__.return_value, 'run', relative, path,
                                           user_id='owner', role='member')
            resolve.side_effect = ValueError('ARTIFACT_ACCESS_DENIED')
            export.reset_mock()
            with self.assertRaises(HTTPException) as ctx:
                download_artifact('run', relative, download=1, current_user=actor)
            self.assertEqual(ctx.exception.status_code, 404)
            export.assert_not_called()

    def test_batch_report_download_keeps_stale_docx_and_xlsx_free_of_new_child_reviews(self):
        from collections import Counter
        from io import BytesIO
        from docx import Document
        from openpyxl import Workbook, load_workbook
        from fastapi.responses import FileResponse
        from app.api.v1.chat import download_artifact
        from app.services import batch_report_service as reports, result_item_review_service as reviews
        from app.services.check_items_batch_report import Summary
        from tests.unit.test_result_item_reviews import scope_report

        record_report = scope_report()
        row = dict(label='合成记录', child_run_id='child', scope_reviews=dict(reviewed=1, unreviewed=2))
        summary = Summary([('1', '合成资料', '未完成')], [], {}, Counter(), 0, [])
        live = dict(status='done', started_at='2026-11-29T10:00:00Z', row_count=1,
                    docx_path='exports/batch-synthetic.docx', xlsx_path='exports/batch-synthetic.xlsx')
        parent = dict(run_id='run', status='success', ended_at='2026-11-29T09:00:00Z')
        schema = dict(result_contract=dict(kind='table_review_report', schema_version='check_items/v1'))
        history = []

        def review_child(note):
            item = reviews.enumerate_items(record_report)[0]
            history.append(dict(item_key=item['item_key'], item_hash=item['item_hash'], status='confirmed',
                note=note, revision=len(history) + 1, user_label='合成复核人', created_at='2026-11-29T11:00:00Z'))

        def read_batch_row(_conn, sql, _params):
            return dict(live) if 'batch_reports' in sql else parent

        with tempfile.TemporaryDirectory() as tmp, patch('app.api.v1.chat.get_conn'), \
                patch('app.api.v1.chat.fetch_one', side_effect=read_batch_row), \
                patch.object(reports, 'fetch_one', side_effect=read_batch_row), \
                patch.object(reports, '_parent', return_value=(parent, schema, 'user_table_review/v1')), \
                patch('app.services.check_items_batch_report.read_summary', return_value=summary), \
                patch('app.services.skill_result_view_service.batch_rows', return_value=([row], None)), \
                patch.object(reviews, '_read_run', side_effect=lambda *_args, **_kwargs: dict(
                    user_id='owner', output_object_json=json.dumps(record_report))), \
                patch.object(reviews, 'records', return_value=history), \
                patch('app.services.run_artifact_service.resolve_accessible_artifact_path',
                      side_effect=lambda _conn, *, artifact_path, **_kwargs: Path(tmp) / Path(artifact_path).name):
            doc = Document()
            doc.add_paragraph('旧快照正文')
            doc.save(Path(tmp) / 'batch-synthetic.docx')
            book = Workbook()
            book.active['A1'] = '旧快照正文'
            book.save(Path(tmp) / 'batch-synthetic.xlsx')
            summary.child_versions = [('child', 1, 'success', parent['ended_at'], reviews.result_hash(record_report))]
            live['snapshot_hash'] = summary.snapshot_hash
            actor = self._make_user('owner')
            review_child('第一次复核')
            review_child('原结果追加复核')

            for key in ('docx_path', 'xlsx_path'):
                response = download_artifact('run', live[key], download=1, current_user=actor)
                if key == 'docx_path':
                    updated = Document(BytesIO(response.body))
                    texts = [p.text for p in updated.paragraphs]
                else:
                    updated = load_workbook(BytesIO(response.body))
                    texts = [updated.active['A1'].value, updated['复核处理']['E2'].value]
                self.assertEqual(texts[0], '旧快照正文')
                self.assertTrue(any('原结果追加复核' in t for t in texts))
                self.assertFalse(any('第一次复核' in t for t in texts))

            record_report['coverage_snapshot']['objects'][0]['name'] = '新版合成药'
            record_report['preparation_coverage']['target_selection']['classification_result']['identities'][0][
                'identity']['generic_name'] = '新版合成药'
            summary.child_versions = [('child', 2, 'success', parent['ended_at'], reviews.result_hash(record_report))]
            review_child('新版结果复核')
            for key in ('docx_path', 'xlsx_path'):
                relative = live[key]
                response = download_artifact('run', relative, download=1, current_user=actor)
                self.assertIsInstance(response, FileResponse)
                self.assertEqual(Path(response.path), Path(tmp) / Path(relative).name)

            # An unverified child contributes no result seal to an otherwise matching snapshot.
            summary.child_versions = [('child', 2, 'success', parent['ended_at'], None)]
            live['snapshot_hash'] = summary.snapshot_hash
            for key in ('docx_path', 'xlsx_path'):
                response = download_artifact('run', live[key], download=1, current_user=actor)
                self.assertIsInstance(response, FileResponse)

    def test_download_artifact_requires_owner_or_admin(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts" / "run-4"
            artifact_dir.mkdir(parents=True, exist_ok=True)
            (artifact_dir / "output.html").write_text("<html>secret</html>", encoding="utf-8")
            settings = MagicMock(storage_root=tmpdir)
            mock_conn = MagicMock()
            mock_conn.__enter__ = MagicMock(return_value=mock_conn)
            mock_conn.__exit__ = MagicMock(return_value=False)
            with patch("app.api.v1.chat.get_settings", return_value=settings), \
                 patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
                 patch("app.services.object_access_policy.check_object_read_access", return_value="access_denied"):
                from app.api.v1.chat import download_artifact

                with self.assertRaises(HTTPException) as ctx:
                    download_artifact("run-4", "output.html", download=0, current_user=self._make_user("other-1"))

        self.assertEqual(ctx.exception.status_code, 404)

    def test_download_artifact_allows_owner_and_attachment_download(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts" / "run-5"
            artifact_dir.mkdir(parents=True, exist_ok=True)
            (artifact_dir / "slides.html").write_text("<html>ok</html>", encoding="utf-8")
            settings = MagicMock(storage_root=tmpdir)
            mock_conn = MagicMock()
            mock_conn.__enter__ = MagicMock(return_value=mock_conn)
            mock_conn.__exit__ = MagicMock(return_value=False)
            with patch("app.api.v1.chat.get_settings", return_value=settings), \
                 patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
                 patch("app.services.run_artifact_service.resolve_accessible_artifact_path", return_value=artifact_dir / "slides.html"), \
                 patch("app.services.object_access_policy.check_object_read_access", return_value=None):
                from app.api.v1.chat import download_artifact

                inline_resp = download_artifact("run-5", "slides.html", download=0, current_user=self._make_user("owner-2"))
                download_resp = download_artifact("run-5", "slides.html", download=1, current_user=self._make_user("owner-2"))

        self.assertIsNone(inline_resp.headers.get("content-disposition"))
        self.assertIn("ok", inline_resp.body.decode("utf-8"))
        self.assertIn("attachment", download_resp.headers.get("content-disposition", ""))

    def test_download_artifact_allows_admin(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts" / "run-6"
            artifact_dir.mkdir(parents=True, exist_ok=True)
            (artifact_dir / "nested").mkdir(parents=True, exist_ok=True)
            (artifact_dir / "nested" / "slides.html").write_text("<html>ok</html>", encoding="utf-8")
            settings = MagicMock(storage_root=tmpdir)
            mock_conn = MagicMock()
            mock_conn.__enter__ = MagicMock(return_value=mock_conn)
            mock_conn.__exit__ = MagicMock(return_value=False)
            with patch("app.api.v1.chat.get_settings", return_value=settings), \
                 patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
                 patch("app.services.run_artifact_service.resolve_accessible_artifact_path", return_value=artifact_dir / "nested" / "slides.html"), \
                 patch("app.services.object_access_policy.check_object_read_access", return_value=None):
                from app.api.v1.chat import download_artifact

                resp = download_artifact("run-6", "nested/slides.html", download=0, current_user=self._make_user("admin-1", role="admin"))

        self.assertIn("ok", resp.body.decode("utf-8"))

    def test_download_artifact_inlines_local_styles_for_html_preview(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts" / "run-7" / "bmw-xhs"
            artifact_dir.mkdir(parents=True, exist_ok=True)
            bundle_root = Path(tmpdir) / "bundles" / "skill-1" / "ver-1"
            (bundle_root / "assets").mkdir(parents=True, exist_ok=True)

            (artifact_dir / "index.html").write_text(
                """<!DOCTYPE html>
<html>
<head>
  <link rel="stylesheet" href="../../../assets/base.css">
  <link rel="stylesheet" href="style.css">
</head>
<body class="tpl-demo"><div class="deck"><section class="slide">A</section><section class="slide">B</section></div></body>
</html>""",
                encoding="utf-8",
            )
            (artifact_dir / "style.css").write_text("/* local-style */ .tpl-demo .slide{color:red}", encoding="utf-8")
            (bundle_root / "assets" / "base.css").write_text("/* shared-base */ .deck{position:relative}", encoding="utf-8")

            settings = MagicMock(storage_root=tmpdir)
            mock_conn = MagicMock()
            mock_conn.__enter__ = MagicMock(return_value=mock_conn)
            mock_conn.__exit__ = MagicMock(return_value=False)
            with patch("app.api.v1.chat.get_settings", return_value=settings), \
                 patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
                 patch("app.services.run_artifact_service.get_settings", return_value=settings), \
                 patch("app.services.run_artifact_service.resolve_accessible_artifact_path", return_value=artifact_dir / "index.html"), \
                 patch("app.services.run_artifact_service._resolve_run_skill_bundle_root", return_value=bundle_root), \
                 patch("app.services.object_access_policy.check_object_read_access", return_value=None):
                from app.api.v1.chat import download_artifact

                resp = download_artifact("run-7", "bmw-xhs/index.html", download=0, current_user=self._make_user("owner-7"))

        preview_html = resp.body.decode("utf-8")
        self.assertIn("local-style", preview_html)
        self.assertIn("shared-base", preview_html)
        self.assertNotIn('href="style.css"', preview_html)

    def test_build_skill_tool_result_includes_valid_knowledge_grounding(self):
        from app.services.chat_inline_artifact_service import build_skill_tool_result

        valid_grounding = {
            "status": "used",
            "scope": "skill_kb",
            "sources": [
                {
                    "source_ref": "ref-1",
                    "source_kind": "kb",
                    "document_id": "doc-1",
                    "document_name": "Sample Doc",
                    "chunk_id": "chunk-1",
                    "page_no": 1,
                    "locator_kind": "chunk",
                    "excerpt": "Sample excerpt",
                    "usage": "citation",
                    "runtime_owner": "general_prompt",
                    "origin_run_id": None,
                }
            ],
        }

        result = build_skill_tool_result(
            "Demo Skill",
            {
                "run_id": "run-1",
                "output": "Output with sources",
                "runtime_mode": "default",
                "knowledge_grounding": valid_grounding,
            },
        )

        self.assertIn("knowledge_grounding", result)
        self.assertEqual(result["knowledge_grounding"]["status"], "used")
        self.assertEqual(len(result["knowledge_grounding"]["sources"]), 1)
        self.assertEqual(result["knowledge_grounding"]["sources"][0]["source_ref"], "ref-1")

    def test_build_skill_tool_result_omits_invalid_knowledge_grounding(self):
        from app.services.chat_inline_artifact_service import build_skill_tool_result

        result = build_skill_tool_result(
            "Demo Skill",
            {
                "run_id": "run-1",
                "output": "Output",
                "runtime_mode": "default",
                "knowledge_grounding": {"invalid": "structure"},
            },
        )

        self.assertNotIn("knowledge_grounding", result)

    def test_build_skill_tool_result_omits_empty_sources_grounding(self):
        from app.services.chat_inline_artifact_service import build_skill_tool_result

        empty_grounding = {
            "status": "not_used",
            "scope": "skill_kb",
            "sources": [],
        }

        result = build_skill_tool_result(
            "Demo Skill",
            {
                "run_id": "run-1",
                "output": "Output",
                "runtime_mode": "default",
                "knowledge_grounding": empty_grounding,
            },
        )

        self.assertNotIn("knowledge_grounding", result)

    def test_build_skill_tool_result_omits_missing_knowledge_grounding(self):
        from app.services.chat_inline_artifact_service import build_skill_tool_result

        result = build_skill_tool_result(
            "Demo Skill",
            {
                "run_id": "run-1",
                "output": "Output",
                "runtime_mode": "default",
            },
        )

        self.assertNotIn("knowledge_grounding", result)


if __name__ == "__main__":
    unittest.main()
