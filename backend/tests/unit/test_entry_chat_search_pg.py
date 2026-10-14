"""Real PostgreSQL search regression; synthetic connection-local tables only."""
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.v1 import chat
from app.api.deps import get_current_user
from app.schemas.auth import CurrentUser
from app.services import chat_service


class EntryChatSearchPGTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute('''CREATE TEMP TABLE chat_sessions (
            session_id text PRIMARY KEY, title text, user_id text, model_name text,
            session_type text, status text DEFAULT 'active', message_count int DEFAULT 1,
            last_message_at text, created_at text DEFAULT '2026-10-01T00:00:00Z',
            updated_at text DEFAULT '2026-10-01T00:00:00Z')''')
        self.conn.execute('''CREATE TEMP TABLE chat_messages (
            message_id text PRIMARY KEY, session_id text, seq int, role text,
            message_type text DEFAULT 'text', content text, created_at text DEFAULT '2026-10-01T00:00:00Z')''')
        self.conn.execute('CREATE INDEX ON chat_messages(session_id,seq)')
        self.conn.execute('''INSERT INTO chat_sessions(session_id,title,user_id,session_type) VALUES
            ('body','旧任务','member','chat'), ('title','合成检索主题','member','pinned_skill'),
            ('other','合成检索他人','other','chat'), ('admin','合成检索管理','admin','chat'),
            ('viewer','只读任务','viewer','chat'), ('tool','内部内容','member','chat'),
            ('patient','病历合成检索','member','patient_record')''')
        self.conn.execute('''INSERT INTO chat_messages(message_id,session_id,seq,role,message_type,content) VALUES
            ('hit','body',1,'user','text','正文中才有合成检索'),
            ('new-hit','body',2,'assistant','text','新的合成检索回答'),
            ('foreign-hit','other',1,'assistant','text','合成检索私有正文'),
            ('viewer-hit','viewer',1,'assistant','text','合成检索只读正文'),
            ('internal','tool',1,'assistant','tool_result','合成检索内部工具内容'),
            ('system','tool',2,'system','text','合成检索系统内容'),
            ('patient-hit','patient',1,'assistant','text','病历合成检索正文')''')
        self.conn.commit()
        self.user = CurrentUser('member','member','合成账号','debug')

        @contextmanager
        def connection():
            try:
                yield self.conn
            finally:
                self.conn.rollback()
        self.patch = patch.object(chat, 'get_conn', connection)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        app = FastAPI()
        app.include_router(chat.router)
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.patient = patch('app.services.patient_record_chat.binding', side_effect=HTTPException(403,'denied'))
        self.patient.start()
        self.addCleanup(self.patient.stop)

    def search(self, q='合成检索', **params):
        response = self.client.get('/chat/sessions', params={'q':q, **params})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_member_own_body_title_and_latest_match(self):
        result = self.search()
        self.assertEqual({r['session_id'] for r in result['items']}, {'body','title'})
        hit = next(r for r in result['items'] if r['session_id']=='body')
        self.assertEqual(hit['matched_message_id'], 'new-hit')
        self.assertIn('合成检索',hit['match_snippet'])
        self.assertEqual(hit['matched_at'],'2026-10-01T00:00:00Z')

    def test_member_other_cannot_leak_even_with_forged_user_query(self):
        self.assertNotIn('foreign-hit',str(self.search(user_id='other')))
        self.user = CurrentUser('other','member','合成账号','debug')
        self.assertEqual([r['session_id'] for r in self.search()['items']],['other'])

    def test_admin_keeps_existing_list_owner_scope(self):
        self.user = CurrentUser('admin','admin','合成管理员','debug')
        self.assertEqual([r['session_id'] for r in self.search()['items']],['admin'])

    def test_viewer_can_search_own_readable_history(self):
        self.user = CurrentUser('viewer','viewer','合成只读','debug')
        self.assertEqual([r['session_id'] for r in self.search()['items']],['viewer'])

    def test_revoked_patient_access_omits_title_and_body(self):
        self.assertNotIn('patient',str(self.search()))
        with patch('app.services.patient_record_chat.binding',return_value=({},{})) as allowed:
            self.assertIn('patient',[r['session_id'] for r in self.search()['items']])
            allowed.assert_called_once()

    def test_internal_tool_system_deleted_unknown_and_empty_sessions_excluded(self):
        for sid, status, kind, count in [('deleted','deleted','chat',1),('unknown','active','hidden',1),('empty','active','chat',0)]:
            self.conn.execute('INSERT INTO chat_sessions(session_id,title,user_id,status,session_type,message_count) VALUES(%s,%s,%s,%s,%s,%s)',(sid,'合成检索','member',status,kind,count))
        self.conn.commit()
        self.assertEqual({r['session_id'] for r in self.search()['items']},{'body','title'})

    def test_literal_wildcards_backslash_case_and_html(self):
        self.conn.execute("UPDATE chat_messages SET content=%s WHERE message_id='hit'",('xx 100% a_b c\\d <script> HELLO',))
        self.conn.commit()
        for term in ('100%','a_b','c\\d','<script>','hello'):
            with self.subTest(term=term):
                self.assertEqual(self.search(term)['items'][0]['matched_message_id'],'hit')
        self.assertEqual(self.search('100_')['items'],[])

    def test_blank_length_limits_and_invalid_pagination(self):
        self.assertEqual(self.search('   ')['items'],[])
        for params in ({'q':'字'*201},{'q':'字','limit':0},{'q':'字','offset':-1}):
            self.assertEqual(self.client.get('/chat/sessions',params=params).status_code,422)

    def test_old_history_and_capped_results_no_global_count(self):
        self.conn.execute('''INSERT INTO chat_sessions(session_id,title,user_id,updated_at)
            SELECT 'bulk-'||n,'合成检索 '||n,'member','2026-10-13T00:00:00Z'
            FROM generate_series(1,110) n''')
        self.conn.commit()
        result = self.search(limit=1000)
        self.assertEqual(len(result['items']),100)
        self.assertTrue(result['has_more'])
        self.assertEqual(result['total'],100)
        self.assertEqual(self.search('正文中')['items'][0]['session_id'],'body')

    def test_long_content_snippet_and_database_timeout(self):
        self.conn.execute("UPDATE chat_messages SET content=%s WHERE message_id='hit'",('前'*5000+'独特定位'+'后'*5000,))
        self.conn.commit()
        result=self.search('独特定位')
        self.assertLessEqual(len(result['items'][0]['match_snippet']),200)
        self.assertIn('独特定位',result['items'][0]['match_snippet'])
        with patch.object(chat,'list_sessions',side_effect=psycopg.errors.QueryCanceled('synthetic timeout')):
            response=self.client.get('/chat/sessions',params={'q':'合成'})
        self.assertEqual(response.status_code,503)
        self.assertIn('搜索超时',response.text)

    def test_additive_index_present_in_metadata_and_migrations(self):
        from app.core import database_pg
        from pathlib import Path
        names={i.name for i in database_pg.chat_sessions.indexes}
        self.assertIn('idx_chat_sessions_owner_visible_updated',names)
        self.assertIn('CREATE INDEX IF NOT EXISTS idx_chat_sessions_owner_visible_updated',Path(database_pg.__file__).read_text())
