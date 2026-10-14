"""Synthetic PostgreSQL API exchange, permission and write-validation regressions."""
from tests.support import test_env  # noqa: F401
import csv
import io
import unittest
import uuid
from unittest.mock import patch
from openpyxl import load_workbook, Workbook
from app.services import vocabulary_admin, vocabulary_io as exchange, terminology_store as store
from tests.unit import test_vocabulary_api_s5 as fixture


class VocabularyImportExportPG(unittest.TestCase):
    setUpClass = classmethod(fixture.VocabularyApiPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.VocabularyApiPG.tearDownClass.__func__)
    connection = fixture.VocabularyApiPG.connection
    api = fixture.VocabularyApiPG.api

    def setUp(self):
        self.owner, self.other, self.member, self.viewer = [uuid.uuid4().hex for _ in range(4)]
        with self.connection() as conn:
            for uid, role, clinical in [(self.owner, 'admin', False), (self.other, 'member', True), (self.member, 'member', False), (self.viewer, 'viewer', True)]:
                conn.execute("INSERT INTO users(user_id,username,password_hash,role,is_clinical_reviewer,created_at,updated_at) VALUES(%s,%s,'synthetic',%s,%s,'now','now')", (uid, uid, role, clinical))
            store.import_public_seed(conn)
            self.scope = store.create_hospital_scope(conn, hospital_name='合成词库' + uuid.uuid4().hex, approval_basis='合成核对', user_id=self.owner)
            self.pharmacist = uuid.uuid4().hex
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,is_clinical_reviewer,created_at,updated_at) VALUES(%s,%s,'synthetic','member',true,'now','now')", (self.pharmacist, self.pharmacist))
        self.path = '/api/v1/vocabulary/scopes/' + self.scope['scope_id']

    def row(self, text='院频甲', cid='bid', reason='合成核对', active='已启用', override='否'):
        return ['用药频次', text, exchange.MEANINGS.get(cid, cid), cid, reason, active, override]

    def preview(self, rows, user=None):
        out = io.StringIO(); writer = csv.writer(out); writer.writerow(exchange.HEADERS); writer.writerows(rows)
        return self.api(user).post(self.path + '/import/preview', files={'file': ('vocab.csv', out.getvalue().encode('utf-8-sig'), 'text/csv')})

    def confirm(self, preview, adopt=None, user=None):
        return self.api(user).post(self.path + '/import/confirm', json=dict(revision=preview['revision'], rows=preview['rows'], adopt_rows=adopt or []))

    def detail(self):
        return self.api().get(self.path).json()['data']

    def test_preview_no_write_confirm_same_save_path_and_no_publish(self):
        p = self.preview([self.row()]); self.assertEqual(p.status_code, 200, p.text)
        self.assertEqual(self.detail()['revision'], 1)
        data = p.json()['data']; self.assertEqual(data['items'][0]['status'], 'new')
        with patch.object(vocabulary_admin, 'save', wraps=vocabulary_admin.save) as save:
            result = self.confirm(data, user=self.other)
            self.assertEqual(result.status_code, 200, result.text); self.assertEqual(save.call_count, 1)
        self.assertEqual(result.json()['data']['success'], 1)
        detail = self.detail(); self.assertEqual(detail['revision'], 2); self.assertIsNone(detail['active_release_id'])

    def test_admin_member_self_other_shared_hospital_and_readonly_permissions(self):
        with self.connection() as conn:
            second = store.create_hospital_scope(conn, hospital_name='合成他院' + uuid.uuid4().hex, approval_basis='核对', user_id=self.owner)
        original = self.path
        for uid in (self.owner, self.other, self.pharmacist):
            for scope in (self.scope, second):
                path = '/api/v1/vocabulary/scopes/' + scope['scope_id']
                self.assertEqual(self.api(uid).get(path + '/export?format=csv').status_code, 200)
                self.path = path
                p = self.preview([self.row(text='院频' + uid)], user=uid)
                self.assertEqual(p.status_code, 200, p.text)
                self.assertEqual(self.confirm(p.json()['data'], user=uid).status_code, 200)
                # Both designated members can subsequently edit their own saved draft.
                p = self.preview([self.row(text='院频' + uid, reason='合成本人补充依据')], user=uid)
                self.assertEqual(self.confirm(p.json()['data'], user=uid).status_code, 200)
        self.path = original
        for uid in (self.member, self.viewer):
            self.assertEqual(self.api(uid).get(self.path + '/export').status_code, 403)
            self.assertEqual(self.preview([self.row()], user=uid).status_code, 403)
            self.assertEqual(self.api(uid).post(self.path + '/import/confirm', json=dict(revision=1, rows=[self.row()])).status_code, 403)
        for column, value in [('is_active', False), ('access_profile', 'chat_first'), ('is_clinical_reviewer', False)]:
            with self.connection() as conn:
                conn.execute('UPDATE users SET ' + column + '=%s WHERE user_id=%s', (value, self.other))
            self.assertEqual(self.api(self.other).get(self.path + '/export').status_code, 403)
            self.assertEqual(self.preview([self.row()], user=self.other).status_code, 403)
            self.assertEqual(self.api(self.other).post(self.path + '/import/confirm', json=dict(revision=3, rows=[self.row()])).status_code, 403)
            with self.connection() as conn:
                conn.execute("UPDATE users SET is_active=true,access_profile='standard',is_clinical_reviewer=true WHERE user_id=%s", (self.other,))

    def test_conflict_default_keep_explicit_adopt_update_unchanged(self):
        self.confirm(self.preview([self.row()]).json()['data'])
        p = self.preview([self.row(cid='qd')]).json()['data']
        self.assertEqual(p['items'][0]['status'], 'conflict')
        r = self.confirm(p).json()['data']; self.assertEqual((r['success'], r['skipped']), (0, 1))
        r = self.confirm(p, [2]).json()['data']; self.assertEqual(r['success'], 1)
        self.assertEqual(self.detail()['draft_json']['aliases'][0]['concept_id'], 'qd')
        p = self.preview([self.row(cid='qd', reason='新核对依据')]).json()['data']
        self.assertEqual(p['items'][0]['status'], 'update'); self.assertEqual(self.confirm(p).json()['data']['success'], 1)
        p = self.preview([self.row(cid='qd', reason='新核对依据')]).json()['data']
        self.assertEqual(self.confirm(p).json()['data']['skipped'], 1)

    def test_validation_duplicates_protected_meaning_and_failure_counts(self):
        rows = [self.row(), self.row('bid', 'qd'), self.row('未知含义', 'missing'), self.row('无依据', reason=''), self.row('重复'), self.row('重复')]
        p = self.preview(rows).json()['data']
        self.assertEqual([i['status'] for i in p['items']], ['new'] + ['invalid'] * 5)
        self.assertIn('标准含义', p['items'][1]['reason'])
        result = self.confirm(p).json()['data']; self.assertEqual((result['success'], result['skipped'], result['failed']), (1, 0, 5))
        self.assertEqual(len(result['failures']), 5)
        self.assertEqual(len(self.detail()['draft_json']['aliases']), 1)

    def test_invalid_columns_label_mismatch_and_limits(self):
        wrong_label = self.row('标注不符'); wrong_label[2] = '每日一次'
        p = self.preview([self.row()[:-1], self.row() + ['多余列'], wrong_label]).json()['data']
        self.assertTrue(all(item['status'] == 'invalid' for item in p['items']))
        self.assertEqual(self.confirm(p).json()['data']['failed'], 3)
        self.assertEqual(self.detail()['revision'], 1)
        self.assertEqual(self.preview([self.row(reason='字' * 2001)]).status_code, 400)

    def test_revision_conflict_and_confirm_revalidates_client_rows(self):
        p = self.preview([self.row()]).json()['data']
        self.confirm(p)
        self.assertEqual(self.confirm(p, [2]).status_code, 409)
        p = self.preview([self.row('安全新词')]).json()['data']
        p['rows'] = [self.row('bid', 'qd')]
        result = self.confirm(p).json()['data']; self.assertEqual((result['success'], result['failed']), (0, 1))

    def test_csv_xlsx_roundtrip_disabled_and_formula_text(self):
        self.confirm(self.preview([self.row(text="'=合成公式", active='已停用'), self.row(text='  合成空格写法  ', reason='  合成依据  ')]).json()['data'])
        for fmt in ('csv', 'xlsx'):
            response = self.api().get(self.path + '/export?format=' + fmt)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'private, no-store')
            rows = exchange.parse_file('v.' + fmt, response.content)
            self.assertEqual(rows[0][1], '=合成公式')
            self.assertEqual(rows[0][5], '已停用')
            self.assertEqual(rows[1][1], '  合成空格写法  ')
            self.assertEqual(rows[1][4], '  合成依据  ')
            p = self.api().post(self.path + '/import/preview', files={'file': ('v.' + fmt, response.content)})
            self.assertEqual(p.status_code, 200, p.text)
            self.assertTrue(p.json()['data']['items'][0]['unchanged'])
            self.assertTrue(p.json()['data']['items'][1]['unchanged'])
            if fmt == 'xlsx':
                workbook = load_workbook(io.BytesIO(response.content)); self.assertEqual(workbook['词库']['B2'].data_type, 's')
                self.assertIsNotNone(workbook['词库']['A1'].comment); workbook.close()

    def test_public_readonly_empty_template_file_limits_and_bad_formats(self):
        c = self.api()
        self.assertEqual(c.get('/api/v1/vocabulary/scopes/public/export?format=xlsx').status_code, 200)
        original = self.path; self.path = '/api/v1/vocabulary/scopes/public'
        self.assertEqual(self.preview([self.row()]).status_code, 400)
        self.assertEqual(c.post(self.path + '/import/confirm', json=dict(revision=1, rows=[self.row()])).status_code, 400)
        self.path = original
        empty = c.get(self.path + '/export?format=xlsx').content
        self.assertEqual(c.post(self.path + '/import/preview', files={'file': ('v.xlsx', empty)}).status_code, 400)
        for name, payload in [('v.xlsx', b'bad'), ('v.txt', b'bad'), ('v.csv', b'wrong,headers'), ('v.csv', b'x' * (exchange.MAX_BYTES + 1))]:
            self.assertEqual(c.post(self.path + '/import/preview', files={'file': (name, payload)}).status_code, 400)
        self.assertEqual(self.preview([self.row(str(i)) for i in range(2001)]).status_code, 400)
        self.assertEqual(c.get(self.path + '/export?format=pdf').status_code, 422)

    def test_save_failure_rolls_back_without_success_result(self):
        p = self.preview([self.row()]).json()['data']
        with patch.object(vocabulary_admin, 'save', side_effect=ValueError('合成保存失败')):
            self.assertEqual(self.confirm(p).status_code, 400)
        self.assertEqual(self.detail()['revision'], 1); self.assertEqual(self.detail()['draft_json']['aliases'], [])
