import sqlite3
import unittest
from unittest.mock import patch
from app.services import skill_service


class ExactRollbackTests(unittest.TestCase):
    def test_repeated_version_labels_roll_back_to_selected_id_and_preserve_other_skill(self):
        conn=sqlite3.connect(':memory:'); conn.row_factory=sqlite3.Row
        self.addCleanup(conn.close)
        conn.executescript('''CREATE TABLE skills(skill_id TEXT,status TEXT,archived_at TEXT,
            applicable_review_type TEXT,capability_type TEXT,updated_at TEXT);
            CREATE TABLE skill_versions(skill_id TEXT,skill_version_id TEXT,version_label TEXT,is_published INT);
            INSERT INTO skills VALUES('s','published',NULL,NULL,NULL,NULL),('other','published',NULL,NULL,NULL,NULL);
            INSERT INTO skill_versions VALUES('s','first','同名版本',0),('s','selected','同名版本',0),
                ('s','current','当前版本',1),('other','other-version','同名版本',1);''')
        def one(c,sql,params=()):
            row=c.execute(sql.replace('%s','?').replace(' FOR UPDATE',''),params).fetchone()
            return dict(row) if row else None
        def execute(c,sql,params=()): return c.execute(sql.replace('%s','?'),params)
        with patch.object(skill_service,'fetch_one',one), patch.object(skill_service,'execute',execute), \
             patch('app.services.skill_normalizer.publish_gate.validate_skill_publish'), \
             patch('app.services.skill_reference_scope_service.restore') as restore, \
             patch.object(skill_service,'assert_workflow_v2_publish_route'):
            skill_service.rollback_skill(conn,'s','selected')
        self.assertEqual(restore.call_args.kwargs['skill_id'], 's')
        self.assertEqual(restore.call_args.kwargs['version']['skill_version_id'], 'selected')
        self.assertEqual([r[0] for r in conn.execute('SELECT skill_version_id FROM skill_versions WHERE is_published=1 ORDER BY skill_id')], ['other-version','selected'])

    def test_retired_public_run_stream_route_is_absent(self):
        from app.api.v1.skill_run import router
        self.assertFalse(any(r.path.endswith('/run-stream') for r in router.routes))
        self.assertTrue(any(r.path.endswith('/run-config-v2') for r in router.routes))

class SnapshotDiffAccessTests(unittest.TestCase):
    def test_new_generic_snapshot_endpoint_refuses_nonowner(self):
        from app.api.v1.skills import diff_skill_version_snapshots
        from app.schemas.auth import CurrentUser
        from fastapi import HTTPException
        with patch('app.api.v1.skills.get_skill_detail',return_value={'owner_user_id':'owner'}), \
             patch('app.services.skill_snapshot_service.diff_version_snapshots') as diff:
            with self.assertRaises(HTTPException) as caught:
                diff_skill_version_snapshots('s','a','b',conn=None,current_user=CurrentUser('outsider','member','',''))
            self.assertEqual(caught.exception.status_code,403)
            diff.assert_not_called()

    def test_owner_diff_uses_exact_skill_and_both_versions(self):
        from app.api.v1.skills import diff_skill_version_snapshots
        from app.schemas.auth import CurrentUser
        with patch('app.api.v1.skills.get_skill_detail',return_value={'owner_user_id':'owner'}), \
             patch('app.services.skill_snapshot_service.diff_version_snapshots',return_value={'added_files':[]}) as diff:
            diff_skill_version_snapshots('s','a','b',conn=None,current_user=CurrentUser('owner','member','',''))
            diff.assert_called_once_with('s','a','b')
