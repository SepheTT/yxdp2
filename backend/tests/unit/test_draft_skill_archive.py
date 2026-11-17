import unittest
from unittest.mock import MagicMock, patch
from app.services import skill_lifecycle_service as lifecycle


class DraftSkillArchive(unittest.TestCase):
    def test_owner_can_archive_and_other_member_cannot(self):
        skill = dict(owner_user_id='owner',status='draft')
        self.assertTrue(lifecycle.can_manage_skill_lifecycle(dict(user_id='owner',role='member'),skill,allow_owner=True))
        self.assertFalse(lifecycle.can_manage_skill_lifecycle(dict(user_id='other',role='member'),skill,allow_owner=True))

    def test_draft_archive_keeps_history_and_restore_stays_unpublished(self):
        conn=MagicMock()
        with patch.object(lifecycle,'fetch_one',side_effect=[dict(skill_id='s',status='draft'),dict(skill_id='s',status='archived')]), \
             patch.object(lifecycle,'compute_lifecycle_impact',return_value={}), patch.object(lifecycle,'execute') as write:
            lifecycle.archive_skill(conn,'s',archived_by='owner')
        sql=write.call_args_list[0].args[1]
        self.assertIn('archived_from_status',sql)
        self.assertIn('lifecycle_history_json',sql)
        self.assertNotIn('DELETE',str(write.call_args_list))
        with patch.object(lifecycle,'fetch_one',side_effect=[dict(skill_id='s',status='archived',execution_profile='general_flexible',archived_from_status='draft'),None,dict(skill_id='s',status='draft')]), \
             patch.object(lifecycle,'execute') as write:
            restored=lifecycle.restore_skill(conn,'s')
        self.assertEqual(restored['status'],'draft')
        self.assertIn('lifecycle_history_json',write.call_args.args[1])


from tests.unit import test_patient_record_api as fixture
import uuid


class DraftSkillArchivePG(unittest.TestCase):
    setUpClass=classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass=classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection=fixture.PatientRecordApiTests.connection

    def test_draft_roundtrip_keeps_version_run_and_audit_without_publication(self):
        skill,version,run=[uuid.uuid4().hex for _ in range(3)]
        with self.connection() as conn:
            conn.execute("INSERT INTO skills(skill_id,skill_code,skill_name,skill_category,applicable_review_type,status,created_at,updated_at) VALUES(%s,%s,'草稿','general','general','draft','fixture','fixture')",(skill,skill))
            conn.execute("INSERT INTO skill_versions(skill_version_id,skill_id,version_label,is_published,created_at) VALUES(%s,%s,'v1',0,'fixture')",(version,skill))
            conn.execute("INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,engine_profile,status,run_purpose,created_at) VALUES(%s,%s,%s,'owner','synthetic','general_flexible','success','studio_eval','fixture')",(run,skill,version))
            lifecycle.archive_skill(conn,skill,archived_by='owner')
            restored=lifecycle.restore_skill(conn,skill,restored_by='owner')
            self.assertEqual(restored['status'],'draft')
            self.assertEqual(conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(version,)).fetchone()['is_published'],0)
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s',(run,)).fetchone()['status'],'success')
            import json
            history=json.loads(restored['lifecycle_history_json'])
            self.assertEqual([e['action'] for e in history],['archive','restore'])
            self.assertEqual([e['actor'] for e in history],['owner','owner'])
