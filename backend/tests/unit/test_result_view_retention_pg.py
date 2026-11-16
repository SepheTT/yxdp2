"""Existing batch/detail views after eligible expiry and protected draft reads."""
from tests.support import test_env  # noqa: F401
import unittest
from app.core.database import get_conn, execute
from app.services import skill_result_view_service as views, run_process_retention as retention
from tests.unit import test_skill_result_view_pg as fixtures


class ResultRetentionPG(unittest.TestCase):
    setUpClass = classmethod(fixtures.ResultViewTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.ResultViewTests.tearDownClass.__func__)
    setUp = fixtures.ResultViewTests.setUp

    def test_existing_result_and_batch_views_survive_process_expiry(self):
        with get_conn() as conn:
            execute(conn, "UPDATE general_runs SET status='success',created_at='2020-01-01T00:00:00+00:00',ended_at='2020-01-01T00:00:00+00:00' WHERE run_id=ANY(%s)", ([self.parent, *self.children],))
            execute(conn, "UPDATE workflow_v2_iteration_items SET status='success' WHERE parent_run_id=%s", (self.parent,))
            conn.commit()
            before = views.batch_view(conn, self.parent, user_id='u1', role='reviewer')
            detail = views.run_view(conn, self.children[0], user_id='u1', role='reviewer')
            retention.save_settings(conn, enabled=True, days=90, exclude_run_ids=[], updated_by='test')
            summary = retention.purge_process_data(conn)
            self.assertEqual(summary['cleared'], 5, summary)
            self.assertEqual(before, views.batch_view(conn, self.parent, user_id='u1', role='reviewer'))
            self.assertEqual(detail, views.run_view(conn, self.children[0], user_id='u1', role='reviewer'))
            self.assertEqual(detail['refs']['B1']['quote'], '奥美拉唑 20mg qd')
