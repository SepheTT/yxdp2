from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch


class TestSessionArtifactBackfillHelpers(unittest.TestCase):
    def test_generate_backfill_batch_id_is_stable(self):
        from app.services.session_artifact_backfill import generate_backfill_batch_id

        batch_id = generate_backfill_batch_id(datetime(2026, 4, 10, 3, 4, 5, tzinfo=timezone.utc))
        self.assertEqual(batch_id, "backfill_20260410_030405")

    def test_should_index_run_output_matches_plan(self):
        from app.services.session_artifact_backfill import should_index_run_output

        self.assertTrue(
            should_index_run_output(
                output="# report",
                output_format="markdown",
                original_output_format=None,
                has_file_artifacts=False,
            )
        )
        self.assertTrue(
            should_index_run_output(
                output="x" * 201,
                output_format="text",
                original_output_format=None,
                has_file_artifacts=False,
            )
        )
        self.assertFalse(
            should_index_run_output(
                output="short text",
                output_format="text",
                original_output_format=None,
                has_file_artifacts=False,
            )
        )
        self.assertFalse(
            should_index_run_output(
                output="<html>report</html>",
                output_format="html",
                original_output_format=None,
                has_file_artifacts=True,
            )
        )

    def test_guess_run_file_content_type(self):
        from app.services.session_artifact_backfill import guess_run_file_content_type

        self.assertEqual(guess_run_file_content_type("report.html"), "html")
        self.assertEqual(guess_run_file_content_type("report.md"), "markdown")
        self.assertEqual(guess_run_file_content_type("note.txt"), "text")
        self.assertEqual(guess_run_file_content_type("script.py"), "code")

    def test_should_backfill_message_artifact_id(self):
        from app.services.session_artifact_backfill import _should_backfill_message_artifact_id

        self.assertFalse(_should_backfill_message_artifact_id('["art_1"]', "art_1"))
        self.assertTrue(_should_backfill_message_artifact_id('["art_1"]', "art_2"))
        self.assertTrue(_should_backfill_message_artifact_id(None, "art_2"))


class TestRollbackBackfillBatch(unittest.TestCase):
    def test_rollbacks_scrub_message_ids_before_delete(self):
        from app.services.session_artifact_backfill import rollback_backfill_batch

        conn = MagicMock()
        with patch("app.services.session_artifact_backfill.fetch_all", return_value=[
            {"artifact_id": "art_1", "source_message_id": "msg_1"},
            {"artifact_id": "art_2", "source_message_id": "msg_1"},
        ]), patch("app.services.session_artifact_backfill.fetch_one", return_value={
            "artifact_ids_json": '["art_1","art_keep","art_2"]'
        }):
            result = rollback_backfill_batch(conn, "backfill_1")

        self.assertEqual(result["deleted_artifacts"], 2)
        update_call = conn.execute.call_args_list[0]
        self.assertIn("UPDATE chat_messages SET artifact_ids_json", update_call.args[0])
        self.assertEqual(update_call.args[1][1], "msg_1")
        self.assertEqual(update_call.args[1][0], '["art_keep"]')
        delete_call = conn.execute.call_args_list[-1]
        self.assertIn("DELETE FROM session_artifacts", delete_call.args[0])


if __name__ == "__main__":
    unittest.main()
