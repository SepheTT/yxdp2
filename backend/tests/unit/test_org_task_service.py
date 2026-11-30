"""任务中心：状态聚合与入口校验（不连数据库）。"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.org_tasks import ReviewBody, SubmissionBody, TaskCreateBody
from app.services import org_task_service as service


class AggregateStatusTests(unittest.TestCase):
    def test_all_assignees_completed_is_completed(self):
        self.assertEqual(service.aggregate_status({"completed": 2}, "in_progress"), "completed")

    def test_any_submitted_waits_for_review(self):
        self.assertEqual(service.aggregate_status({"submitted": 1, "completed": 1}, "in_progress"), "submitted")

    def test_started_or_partly_accepted_stays_in_progress(self):
        self.assertEqual(service.aggregate_status({"in_progress": 1, "pending": 1}, "pending"), "in_progress")
        self.assertEqual(service.aggregate_status({"completed": 1, "pending": 1}, "submitted"), "in_progress")

    def test_all_pending_is_pending(self):
        self.assertEqual(service.aggregate_status({"pending": 3}, "pending"), "pending")

    def test_cancelled_is_terminal(self):
        self.assertEqual(service.aggregate_status({"completed": 3}, "cancelled"), "cancelled")


class CreateTaskValidationTests(unittest.TestCase):
    def test_blank_title_is_rejected_before_any_write(self):
        with self.assertRaises(HTTPException) as raised:
            service.create_task(None, user_id="u1", title="   ", assignee_ids=["u1"])
        self.assertEqual(raised.exception.status_code, 422)

    def test_empty_assignees_are_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            service.create_task(None, user_id="u1", title="季度点评", assignee_ids=[])
        self.assertEqual(raised.exception.status_code, 422)

    def test_deactivated_assignee_is_rejected(self):
        with patch.object(service, "fetch_all", return_value=[]):
            with self.assertRaises(HTTPException) as raised:
                service.create_task(None, user_id="u1", title="季度点评", assignee_ids=["ghost"])
        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("停用", str(raised.exception.detail))


class RequestBodyTests(unittest.TestCase):
    def test_submission_needs_content_or_attachment(self):
        with self.assertRaises(ValidationError):
            SubmissionBody(content="   ", attachments=[])
        body = SubmissionBody(content=" 已提交第一版 ", attachments=[])
        self.assertEqual(body.content, "已提交第一版")

    def test_reject_requires_reason(self):
        with self.assertRaises(ValidationError):
            ReviewBody(action="reject", comment="  ")
        self.assertEqual(ReviewBody(action="approve", comment="").action, "approve")

    def test_create_body_rejects_blank_title_and_dedupes_assignees(self):
        with self.assertRaises(ValidationError):
            TaskCreateBody(title=" ", assignee_ids=["u1"])
        body = TaskCreateBody(title=" 季度点评 ", assignee_ids=["u1", "u1", "u2"])
        self.assertEqual(body.title, "季度点评")
        self.assertEqual(body.assignee_ids, ["u1", "u2"])


if __name__ == "__main__":
    unittest.main()
