from tests.support import test_env  # noqa: F401

import json
import unittest
import uuid

from app.core.database import execute, get_conn, utc_now_iso
from app.services import author_result_edits as edits
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

SHAPE = dict(version=1, kind='row', conclusion=dict(label='结论', options=['合理', '不合理']),
             fields=[dict(key='why', label='原因', type='cited_text', options=[], multi=False, allow_empty=True),
                     dict(key='kind', label='类别', type='choice', options=['剂量', '疗程'], multi=True, allow_empty=True)],
             sections=[], show='problems_only')
RESULT = dict(schema='author_result/v1', shape=SHAPE, state='manual_required', reasons=['按记录或规则需人工判断'],
              conclusion=None, values=dict(why='剂量偏大', kind=['剂量']), sections={}, sources={}, refs={})


class AuthorResultEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='author_edits')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        self.skill_id, self.run_id = str(uuid.uuid4()), str(uuid.uuid4())
        now = utc_now_iso()
        with get_conn() as conn:
            execute(conn, '''INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status, created_at, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', (self.skill_id, 's', 's_' + self.skill_id[:8], 'drug', 'general', 'published', now, now))
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, user_id, input_text, status, created_at, author_result_json)
                VALUES (%s,%s,%s,%s,%s,%s,%s)''', (self.run_id, self.skill_id, 'u1', '', 'success', now, json.dumps(RESULT, ensure_ascii=False)))
            conn.commit()

    def edit(self, path, value, *, user='u1', role='reviewer', revision=0, request=None):
        with get_conn() as conn:
            out = edits.record_edit(conn, run_id=self.run_id, user_id=user, role=role, path=path, value=value,
                                    expected_revision=revision, request_id=request or str(uuid.uuid4()))
            conn.commit()
            return out

    def view(self):
        with get_conn() as conn:
            return edits.effective(RESULT, edits.run_edits(conn, self.run_id))

    def test_edits_overlay_and_keep_the_original(self):
        self.assertEqual(self.edit('conclusion', '不合理'), 1)
        self.assertEqual(self.edit('values.why', '剂量超过说明书上限', revision=1), 2)
        view = self.view()
        self.assertEqual(view['conclusion'], '不合理')
        self.assertEqual(view['state'], 'done')
        self.assertEqual(view['values']['why'], '剂量超过说明书上限')
        self.assertEqual(view['edits']['values.why']['original'], '剂量偏大')
        self.assertEqual(view['edits']['conclusion']['original'], '待人工判断')
        self.assertEqual(view['revision'], 2)

    def test_conflict_permission_validation_and_idempotency(self):
        request = str(uuid.uuid4())
        self.assertEqual(self.edit('values.kind', ['疗程'], request=request), 1)
        self.assertEqual(self.edit('values.kind', ['疗程'], request=request), 1)
        # A replay is the same change by the same person; anything else under that request id is refused.
        for args in (dict(value=['剂量']), dict(value=['疗程'], user='admin', role='admin')):
            with self.subTest(replay=args), self.assertRaises(edits.EditError) as caught:
                self.edit('values.kind', args.pop('value'), request=request, **args)
            self.assertEqual(caught.exception.code, 'result_edit_request_invalid')
        with self.assertRaises(edits.EditError) as stranger:
            self.edit('values.kind', ['疗程'], request=request, user='u2')
        self.assertEqual(stranger.exception.code, 'result_edit_forbidden')
        for args, code in (
                (dict(path='values.why', value='x', revision=0), 'result_edit_conflict'),
                (dict(path='values.why', value='x', revision=1, user='u2'), 'result_edit_forbidden'),
                (dict(path='values.kind', value=['剂量', '其他'], revision=1), 'result_edit_value_invalid'),
                (dict(path='values.missing', value='x', revision=1), 'result_edit_path_invalid'),
                (dict(path='conclusion', value='很好', revision=1), 'result_edit_value_invalid')):
            with self.subTest(code=code), self.assertRaises(edits.EditError) as caught:
                self.edit(args.pop('path'), args.pop('value'), **args)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.edit('values.why', '管理员改', role='admin', user='admin', revision=1), 2)
        with self.assertRaises(edits.EditError) as reused:
            self.edit('values.why', '同一请求改别处', revision=2, request=request)
        self.assertEqual(reused.exception.code, 'result_edit_request_invalid')

    def test_confirming_the_arranged_conclusion_of_a_manual_result_is_recorded(self):
        with get_conn() as conn:
            execute(conn, 'UPDATE general_runs SET author_result_json=%s WHERE run_id=%s',
                    (json.dumps(dict(RESULT, conclusion='不合理'), ensure_ascii=False), self.run_id))
            conn.commit()
        self.assertEqual(self.edit('conclusion', '不合理'), 1)
        with get_conn() as conn:
            view = edits.effective(dict(RESULT, conclusion='不合理'), edits.run_edits(conn, self.run_id))
        self.assertEqual((view['state'], view['conclusion']), ('done', '不合理'))
        self.assertEqual(view['edits']['conclusion']['original'], '待人工判断')

    def test_edits_on_a_changed_result_are_not_applied(self):
        self.edit('values.why', '人工改过')
        changed = dict(RESULT, values=dict(why='重新整理后的原因', kind=[]))
        with get_conn() as conn:
            view = edits.effective(changed, edits.run_edits(conn, self.run_id))
        self.assertEqual(view['values']['why'], '重新整理后的原因')
        self.assertEqual(view['stale_edits'], ['values.why'])


if __name__ == '__main__':
    unittest.main()
