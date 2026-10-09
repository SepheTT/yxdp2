"""PR5 resources and list pagination on an independent PostgreSQL schema."""
from tests.support import test_env  # noqa: F401
from dataclasses import replace
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
from app.core.config import get_settings
from app.services import skill_resources_service as resources, skill_snapshot_service as snapshots
from app.services.skill_run_router_service import list_skill_runs
from tests.unit import test_patient_record_api as pg, test_content_release_general_export as fixtures


class AbilityDetailsPGTests(unittest.TestCase):
    setUpClass = classmethod(pg.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(pg.PatientRecordApiTests.tearDownClass.__func__)
    connection = pg.PatientRecordApiTests.connection

    def setUp(self):
        self.sid = 'detail-' + uuid4().hex; self.ids = [uuid4().hex for _ in range(3)]
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.rule_ids = [uuid4().hex, uuid4().hex]
        settings = replace(get_settings(), storage_root=Path(self.temp))
        self.enterContext(patch.object(snapshots, 'get_settings', return_value=settings))
        with self.connection() as conn:
            collection_id = uuid4().hex
            conn.execute("INSERT INTO rule_collections(collection_id,collection_name,created_at,updated_at) VALUES(%s,'detail fixture','now','now')", (collection_id,))
            for rid, status in zip(self.rule_ids, ('published', 'draft')):
                conn.execute("INSERT INTO rule_assets(rule_id,collection_id,rule_name,scope,severity,rule_card_json,status,created_at,updated_at) VALUES(%s,%s,'rule fixture','case','medium','{}',%s,'now','now')", (rid, collection_id, status))
            conn.execute("INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,owner_user_id,updated_by,visibility_scope,created_at,updated_at) VALUES(%s,'Example',%s,'prompt','general','owner','owner','shared','now','now')", (self.sid, self.sid))
            for i, vid in enumerate(self.ids):
                root = Path(self.temp) / f'live-{i}'; root.mkdir(); (root / 'SKILL.md').write_text(f'live-{i}')
                conn.execute("INSERT INTO skill_versions(skill_version_id,skill_id,version_label,is_published,created_at,bundle_root_path,runtime_adapter,snapshot_digest) VALUES(%s,%s,%s,%s,'now',%s,'deep_agent',%s)", (vid, self.sid, f'v{i}', int(i == 1), str(root), 'saved' if i < 2 else None))
                conn.execute("UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s", (json.dumps({'rules': [{'rule_id': rid} for rid in self.rule_ids]}), vid))
                if i < 2:
                    skill, version = fixtures.rows('deep_agent'); skill['skill_id'] = self.sid; version['skill_version_id'] = vid
                    fixtures.snapshot(Path(self.temp), skill, version, {'SKILL.md': f'snapshot-{i}'.encode()})

    def test_published_historical_draft_and_nonowner_summary_never_mix(self):
        with self.connection() as conn:
            for i, vid in enumerate(self.ids):
                data = resources.get_skill_resources(conn, self.sid, version_id=vid, viewer_user_id='owner', role='member')
                self.assertEqual(data['version']['skill_version_id'], vid)
                self.assertEqual(data['groups'][1]['items'][0]['content'], f'snapshot-{i}' if i < 2 else 'live-2')
                summary = resources.get_skill_resources(conn, self.sid, version_id=vid, viewer_user_id='other', role='member')
                self.assertIsNone(summary['groups'][1]['items'][0]['content'])
                rules = {item['rule_id']: item for item in data['groups'][2]['items']}
                self.assertEqual(rules[self.rule_ids[0]]['actions']['read']['state'], 'ready')
                self.assertEqual(rules[self.rule_ids[1]]['actions']['read']['reason_code'], 'rule_not_published')
                self.assertEqual(rules[self.rule_ids[1]]['actions']['preview']['state'], 'blocked')
            with self.assertRaisesRegex(resources.SkillResourcesError, 'skill_version_not_found'):
                resources.get_skill_resources(conn, self.sid, version_id='foreign', viewer_user_id='owner', role='admin')
            conn.execute("UPDATE skills SET visibility_scope='user' WHERE skill_id=%s", (self.sid,))
            with self.assertRaisesRegex(resources.SkillResourcesError, 'skill_not_found'):
                resources.get_skill_resources(conn, self.sid, version_id=self.ids[0], viewer_user_id='other', role='member')

    def test_count_page_exact_version_and_owner_acl_exclude_preview(self):
        with self.connection() as conn:
            for i in range(15):
                conn.execute("INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,visibility_scope,run_purpose) VALUES(%s,%s,%s,%s,'fixture','success',%s,'user',%s)",
                    (uuid4().hex, self.sid, self.ids[0] if i < 13 else self.ids[1], 'owner' if i < 11 or i >= 13 else 'other', f'2026-10-09T00:00:{i:02d}Z', 'studio_eval' if i == 10 else 'production_review'))
            def read(**kwargs):
                return list_skill_runs(conn, skill_id=self.sid, skill_version_id=self.ids[0], user_id='owner', role='member', department=None, is_department_head=False, **kwargs)
            first = read(page=1, page_size=6); second = read(page=2, page_size=6)
            self.assertEqual(first['total'], 10); self.assertEqual(len(first['items']), 6); self.assertEqual(len(second['items']), 4)
            self.assertTrue(all(row['operator'] == 'owner' for row in first['items'] + second['items']))
            self.assertFalse({row['run_id'] for row in first['items']} & {row['run_id'] for row in second['items']})
            admin = list_skill_runs(conn, skill_id=self.sid, skill_version_id=self.ids[0], user_id='admin', role='admin', department=None, is_department_head=False)
            self.assertEqual(admin['total'], 12)
