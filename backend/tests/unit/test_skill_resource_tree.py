"""Read-only resource projection; all identities and rows are synthetic."""
import unittest
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

from app.services import skill_resources_service as service


class SkillResourceTreeTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            dict(doc_id='allowed', doc_title='可见资料', source_file_id='file-a', index_status='success', enabled=True),
            dict(doc_id='denied', doc_title='隐藏标题', source_file_id='file-hidden', index_status='success', enabled=True),
            dict(doc_id='pending', doc_title='待索引资料', source_file_id='file-p', index_status='queued', enabled=True),
            dict(doc_id='sample', doc_title='样例输入', source_file_id='file-s', binding_role='sample', enabled=True),
        ]
        self.enterContext(patch.object(service, '_load_skill', return_value=dict(
            skill_id='s', skill_name='合成能力', visibility_scope='shared', owner_user_id='owner')))
        self.enterContext(patch.object(service, 'fetch_one', return_value=dict(
            skill_version_id='v1', version_label='第一版', is_published=True)))
        self.enterContext(patch.object(service, 'get_settings', return_value=SimpleNamespace(feature_kb_flex_binding=False)))
        self.enterContext(patch.object(service, '_exact_file_group', return_value=dict(
            kind='package_file', items=[], count=0, state='empty', actions={})))
        self.enterContext(patch.object(service, 'list_skill_bindings', side_effect=lambda *_: self.rows))
        self.queries = []
        self.enterContext(patch.object(service, 'fetch_all', side_effect=self.fetch_all))

    def fetch_all(self, conn, sql, params):
        self.queries.append((sql, params))
        if 'FROM kb_documents d' in sql:
            return [dict(doc_id=d, is_searchable=d == 'allowed') for d in ('allowed', 'pending', 'sample')]
        if 'FROM skill_data_tables' in sql:
            return [dict(table_id='t', original_name='数据表', source_file_id='file-t', row_count=3)]
        if 'FROM files f' in sql:
            return [dict(file_id='file-t')]
        return []

    def read(self, role='member', version_id='v1'):
        result = service.get_skill_resources(None, 's', viewer_user_id='reader', role=role,
                                             department='dept-a', version_id=version_id)
        return {g['kind']: g for g in result['groups']}

    def test_bindings_show_index_state_and_redact_denied_metadata_for_all_roles(self):
        for role in ('admin', 'member', 'viewer'):
            with self.subTest(role=role):
                groups = self.read(role)
                docs = groups['kb_document']['items']
                self.assertEqual(len(docs), 3)
                self.assertEqual(docs[0]['title'], '可见资料')
                self.assertEqual(docs[0]['actions']['read']['state'], 'ready')
                self.assertNotIn('隐藏标题', str(groups))
                self.assertNotIn('file-hidden', str(groups))
                self.assertNotIn('denied', str(docs[1].get('resource_id')))
                self.assertNotIn('title', docs[1])
                self.assertEqual(docs[1]['actions']['read']['reason_code'], 'permission_denied')
                self.assertEqual(docs[2]['title'], '待索引资料')
                self.assertEqual(docs[2]['index_status'], 'queued')
                self.assertEqual(docs[2]['actions']['read']['state'], 'blocked')
                self.assertEqual(groups['sample_file']['items'][0]['title'], '样例输入')
                self.assertIn('各版本共用当前绑定', groups['kb_document']['message'])

    def test_permission_query_reuses_file_and_kb_policies_even_for_viewers(self):
        self.read('viewer')
        sql, params = next(q for q in self.queries if 'FROM kb_documents d' in q[0])
        for fragment in ('d.kb_tier', 'd.department_id', 'f.department_id', 'f.owner_user_id',
                         "f.lifecycle_status = 'active'", 'f.source_channel'):
            self.assertIn(fragment, sql)
        self.assertIn('reader', params)
        self.assertIn('dept-a', params)

    def test_tables_enforce_source_file_access_and_hide_internal_table_names(self):
        groups = self.read()
        self.assertEqual(groups['data_table']['items'][0]['title'], '数据表')
        self.assertNotIn('pg_table_name', str(groups))
        with patch.object(service, 'fetch_all', side_effect=lambda c, sql, p:
                          [] if 'FROM files f' in sql else self.fetch_all(c, sql, p)):
            tables = self.read()['data_table']['items']
        self.assertNotIn('数据表', str(tables))
        self.assertNotIn('file-t', str(tables))
        self.assertEqual(tables[0]['actions']['read']['reason_code'], 'permission_denied')

    def test_current_editor_resources_apply_same_metadata_redaction(self):
        groups = self.read(version_id=None)
        self.assertNotIn('隐藏标题', str(groups))

    def test_wrong_version_is_rejected_before_any_binding_query(self):
        with patch.object(service, 'fetch_one', return_value=None), patch.object(service, 'list_skill_bindings') as bindings:
            with self.assertRaisesRegex(service.SkillResourcesError, 'skill_version_not_found'):
                self.read()
            bindings.assert_not_called()

    def test_attached_version_files_remain_visible_only_after_file_permission_check(self):
        version = dict(skill_version_id='v1', is_published=True, authoring_meta_json={
            'form_source': {'external_assets': [
                {'file_id': 'file-t', 'name': '随附模板.xlsx'},
                {'file_id': 'hidden', 'name': '隐藏随附标题'},
            ]}})
        with patch.object(service, 'fetch_one', return_value=version):
            items = self.read()['attached_file']['items']
        self.assertEqual(items[0]['title'], '随附模板.xlsx')
        self.assertEqual(items[0]['file_id'], 'file-t')
        self.assertNotIn('隐藏随附标题', str(items))
        self.assertNotIn('hidden', str(items))


class BindingPolicyTests(unittest.TestCase):
    def test_real_visibility_predicates_hide_private_inactive_and_private_channel_titles(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        conn.executescript('''
            CREATE TABLE files(file_id TEXT, owner_user_id TEXT, department_id TEXT,
                               visibility_scope TEXT, lifecycle_status TEXT, source_channel TEXT);
            CREATE TABLE kb_documents(doc_id TEXT, source_file_id TEXT, owner_user_id TEXT,
                                      kb_tier TEXT, department_id TEXT, visibility_scope TEXT,
                                      is_searchable BOOLEAN);
        ''')
        rows = []
        cases = [
            ('global', 'system', None, 'shared', 'system', 'active', 'library_upload'),
            ('own', 'reader', None, 'user', 'personal', 'active', 'library_upload'),
            ('private', 'other', None, 'user', 'personal', 'active', 'library_upload'),
            ('department', 'other', 'dept-a', 'shared', 'department', 'active', 'library_upload'),
            ('other-department', 'other', 'dept-b', 'shared', 'department', 'active', 'library_upload'),
            ('archived', 'system', None, 'shared', 'system', 'archived', 'library_upload'),
            ('private-channel', 'system', None, 'shared', 'system', 'active', 'patient_record_upload'),
            ('sentinel', 'system', None, 'shared', 'system', 'active', 'sentinel'),
            ('pending', 'system', None, 'shared', 'system', 'active', 'library_upload'),
            ('disabled', 'system', None, 'shared', 'system', 'active', 'library_upload'),
        ]
        for doc, owner, dept, scope, tier, lifecycle, channel in cases:
            conn.execute('INSERT INTO files VALUES(?,?,?,?,?,?)', (doc, owner, dept, scope, lifecycle, channel))
            conn.execute('INSERT INTO kb_documents VALUES(?,?,?,?,?,?,?)', (doc, doc, owner, tier, dept, scope, doc != 'pending'))
            rows.append(dict(doc_id=doc, doc_title='标题-' + doc, source_file_id=doc,
                             enabled=doc != 'disabled', index_status='queued' if doc == 'pending' else 'success'))
        # Public KB metadata cannot override a private file, or the reverse.
        conn.execute("UPDATE kb_documents SET kb_tier='system' WHERE doc_id='private'")
        conn.execute("UPDATE kb_documents SET kb_tier='personal',owner_user_id='other' WHERE doc_id='other-department'")
        conn.execute("UPDATE files SET owner_user_id='system',department_id=NULL WHERE file_id='other-department'")

        def fetch_all(_conn, sql, params):
            doc_ids, *rest = params
            sql = sql.replace('d.doc_id = ANY(%s)', 'd.doc_id IN (' + ','.join('?' for _ in doc_ids) + ')')
            return [dict(row) for row in conn.execute(sql.replace('%s', '?'), (*doc_ids, *rest))]

        with patch.object(service, 'list_skill_bindings', return_value=rows), patch.object(service, 'fetch_all', side_effect=fetch_all):
            for role, department, expected in [
                ('admin', None, {'global', 'own', 'private', 'department', 'other-department', 'pending', 'disabled'}),
                ('member', 'dept-a', {'global', 'own', 'department', 'pending', 'disabled'}),
                ('viewer', 'dept-a', {'global', 'own', 'department', 'pending', 'disabled'}),
                ('member', None, {'global', 'own', 'pending', 'disabled'}),
            ]:
                with self.subTest(role=role, department=department):
                    group = service._binding_groups(conn, skill_id='s', viewer_user_id='reader', role=role,
                                                    department=department, kb_flex_enabled=False)[0]
                    self.assertEqual(group['count'], len(rows))
                    visible = {item['resource_id']: item for item in group['items'] if 'title' in item}
                    self.assertEqual(set(visible), expected)
                    for doc in set(row['doc_id'] for row in rows) - expected:
                        self.assertNotIn('标题-' + doc, str(group))
                    for doc in ('pending', 'disabled'):
                        self.assertEqual(visible[doc]['actions']['read']['state'], 'blocked')
