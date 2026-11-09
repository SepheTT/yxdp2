"""Serial isolated-PG/API regressions for the seven B1 review findings."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from uuid import uuid4

from backend.tests.unit import test_authoring_light_pg as light_pg
from backend.tests.unit import test_authoring_questions_pg as legacy
from backend.tests.unit.test_authoring_questions import author_answer
from app.schemas.authoring_questions import DraftAnswer
from app.services import authoring_form_service as forms, authoring_questions as q
from app.services.document_parsed_content_service import list_parsed_content
from app.services.library_file_service import get_file_or_raise


class AuthoringReviewFixPGTests(unittest.TestCase):
    setUpClass = classmethod(legacy.AuthoringQuestionsPGTests.setUpClass.__func__)
    tearDownClass = classmethod(legacy.AuthoringQuestionsPGTests.tearDownClass.__func__)
    setUp = legacy.AuthoringQuestionsPGTests.setUp
    connection = legacy.AuthoringQuestionsPGTests.connection
    client = legacy.AuthoringQuestionsPGTests.client
    path = legacy.AuthoringQuestionsPGTests.path
    file = legacy.AuthoringQuestionsPGTests.file
    edit = legacy.AuthoringQuestionsPGTests.edit
    confirm_payload = legacy.AuthoringQuestionsPGTests.confirm_payload
    source_fixture = legacy.AuthoringQuestionsPGTests.source_fixture
    create = light_pg.AuthoringLightPGTests.create
    row = light_pg.AuthoringLightPGTests.row
    confirm = light_pg.AuthoringLightPGTests.confirm
    populated = light_pg.AuthoringLightPGTests.populated
    confirmed = light_pg.AuthoringLightPGTests.confirmed
    complete = light_pg.AuthoringLightPGTests.complete

    def legacy_create(self, version='authoring_questions/v2'):
        response = self.client().post('/api/v1/general-authoring/forms', json=dict(
            create_request_id=str(uuid4()), authoring_flow='questions_v1',
            form=dict(name='作者旧任务', authoring_questions=dict(schema_version=version, original_requirement='作者旧需求'))))
        self.assertEqual(response.status_code, 200, response.text)
        d = response.json()['data']
        return self.edit(d, [dict(action='add_item', kind='aspect', label='作者方面',
                                 registration_scope=dict(state='selected', reason='', impact=''))])

    def direct_confirm(self, d, template, answer=None):
        row = next(r for r in d['questionnaire']['questions'] if r['template_id'] == template)
        d = self.edit(d, [dict(action='answer', question_id=row['question_id'],
                              answer=answer or author_answer('作者明确的独立业务细则。'), dependencies_complete=True)])
        row = next(r for r in d['questionnaire']['questions'] if r['question_id'] == row['question_id'])
        response = self.client().post(self.path(d)+'/questions/'+row['question_id']+'/confirm', json=self.confirm_payload(d, row))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data'], row['question_id']

    def test_F2_put_invalidates_direct_scope_and_keeps_history(self):
        for change in (dict(state='unresolved', reason='', impact=''),
                       dict(state='selected', reason='改过的声明理由', impact=''),
                       dict(state='selected', reason='', impact='改过的影响')):
            with self.subTest(change=change):
                d, qid = self.direct_confirm(self.legacy_create(), 'G1.unit')
                history = deepcopy(d['confirmation_history'])
                d = self.edit(d, [dict(action='set_item_scope', item_id=d['registered_items'][0]['id'], registration_scope=change)])
                row = next(r for r in d['questionnaire']['questions'] if r['question_id'] == qid)
                self.assertEqual(row['status'], 'stale')
                self.assertNotIn(history[-1]['adopted_text'], d['confirmed_body'])
                self.assertEqual(d['confirmation_history'], history)
                with self.connection() as conn:
                    state = forms._owned(conn, d['form_draft_id'], self.owner)['form_json']['authoring_questions']
                self.assertTrue(any(i['confirmation_id'] == history[-1]['confirmation_id'] for i in state['invalidations']))
                d = self.edit(d, [dict(action='set_item_scope', item_id=d['registered_items'][0]['id'],
                                      registration_scope=dict(state='selected', reason='', impact=''))])
                self.assertEqual(next(r for r in d['questionnaire']['questions'] if r['question_id'] == qid)['status'], 'stale')

    def test_F3_two_aspects_to_one_can_reconfirm_and_complete(self):
        d = self.confirmed();old = deepcopy(self.row(d, 'C3')['core_answer'])
        a = deepcopy(self.row(d, 'C1')['core_answer']);a['aspects'] = a['aspects'][:1]
        d = self.confirm(self.edit(d, [dict(action='core_answer', core_answer=a)]), 'C1')
        a = deepcopy(self.row(d, 'C3')['core_answer']);a['standards'][0]['method'] = '作者重新确认的剩余方面标准。'
        d = self.confirm(self.edit(d, [dict(action='core_answer', core_answer=a)]), 'C3')
        self.assertEqual(self.row(d, 'C3')['core_answer']['standards'][1], old['standards'][1])
        a = deepcopy(self.row(d, 'C9')['core_answer']);a['aspect_ids'] = [self.row(d, 'C1')['core_answer']['aspects'][0]['id']]
        d = self.confirm(self.edit(d, [dict(action='core_answer', core_answer=a)]), 'C9')
        saved, _ = self.complete(d)
        self.assertEqual(len(self.row(saved, 'C3')['confirmation']['effective_answer']['standards']), 1)
        self.assertNotIn(old['standards'][1]['method'], saved['authoring_checkpoint']['body_text'])

    def test_F4_advanced_source_withdrawal_freezes_current_projection_without_put(self):
        fid = self.source_fixture();d = self.confirmed([fid])
        d = self.edit(d, [dict(action='add_item', kind='condition', label='作者登记的补充前提',
                              aspect_ids=[d['registered_items'][0]['id']],
                              registration_scope=dict(state='selected', reason='', impact=''))])
        with self.connection() as conn:
            page = list_parsed_content(conn, get_file_or_raise(conn, file_id=fid, user_id=self.owner, is_admin=False), kind='text', limit=100)
        a, b = page['items']
        source = dict(kind='source_text', fragment=a['text'], original_text=a['text'], file_id=fid,
            document_id=page['document_id'], parse_run_id=page['parse_run_id'],
            document_ir_hash=page['document_ir_hash'] or q.digest([q.source_item_snapshot(i) for i in page['items']]),
            item_id=a['id'], item_hash=q.digest(q.source_item_snapshot(a)), context_item_ids=[b['id']],
            context_hash=q.digest([q.source_item_snapshot(b)]), context_checked=True, applicability='作者核对的适用范围')
        answer = DraftAnswer(text=a['text'], requested_disposition='source', scope='已确认的检查方面',
                             premise='条款前提成立', sources=[source]).model_dump()
        d, qid = self.direct_confirm(d, 'G5.counterevidence', answer)
        d, _ = self.complete(d);prior = d['authoring_checkpoint']['checkpoint_id']
        self.assertIn(a['text'], d['confirmed_body'])
        with self.connection() as conn:
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, fid))
        current = self.client().get(self.path(d)).json()['data']
        self.assertEqual(current['questionnaire']['core_confirmation_count'], 10)
        self.assertTrue(current['questionnaire']['requirements_complete'])
        self.assertNotIn(a['text'], str(current))
        self.assertEqual(next(r for r in current['questionnaire']['questions'] if r['question_id'] == qid)['status'], 'stale')
        saved, payload = self.complete(current)
        self.assertTrue(saved['authoring_checkpoint']['valid'])
        self.assertNotIn(a['text'], saved['authoring_checkpoint']['body_text'])
        self.assertNotEqual(saved['authoring_checkpoint']['checkpoint_id'], prior)
        self.assertEqual(saved['revision'], current['revision'])
        retry, _ = self.complete(current, payload=payload)
        self.assertEqual(retry['authoring_checkpoint']['checkpoint_id'], saved['authoring_checkpoint']['checkpoint_id'])
        with self.connection() as conn:
            raw = forms._owned(conn, saved['form_draft_id'], self.owner)
        self.assertEqual({k: raw['form_json'][k] for k in q.BODY_KEYS}, saved['questionnaire']['sections'])
        # A changed core still blocks completion, independently of optional sources.
        changed = deepcopy(self.row(saved, 'C2')['core_answer']);changed['range'] = '新的检查范围'
        form = {**saved['form'], 'basis_file_ids': []}
        self.complete(self.edit(saved, [dict(action='core_answer', core_answer=changed)], form=form), status=422)

    def test_F5_upgrade_keeps_compatible_business_receipt_and_retires_mixed_platform(self):
        d = self.legacy_create()
        d = self.edit(d, [dict(action='set_item_scope', item_id=d['registered_items'][0]['id'],
                              registration_scope=dict(state='selected', reason='作者明确的选用理由', impact='作者明确的影响范围')),
                         dict(action='add_item', kind='condition', label='作者例外条件',
                              aspect_ids=[d['registered_items'][0]['id']],
                              registration_scope=dict(state='selected', reason='', impact=''))])
        d, business = self.direct_confirm(d, 'G5.counterevidence', author_answer('作者保留的纯业务例外。'))
        d, mixed = self.direct_confirm(d, 'G3.cutoff', author_answer('作者尚未拆分的业务与技术混合说明。'))
        d, platform = self.direct_confirm(d, 'G8.completeness', author_answer('旧的纯平台说明。'))
        before = deepcopy(d['confirmation_history'])
        self.assertTrue(all(next(r for r in d['questionnaire']['questions'] if r['question_id'] == qid)['status'] == 'confirmed_author'
                            for qid in (business, mixed, platform)))
        upgraded = self.edit(d, [dict(action='upgrade_light')])
        rows = {r['question_id']: r for r in upgraded['questionnaire']['questions']}
        self.assertEqual(rows[business]['status'], 'confirmed_author')
        self.assertIn('作者保留的纯业务例外。', upgraded['confirmed_body'])
        self.assertEqual(rows[business]['confirmation']['confirmation_id'], before[0]['confirmation_id'])
        for qid, text in ((mixed, '作者尚未拆分的业务与技术混合说明。'), (platform, '旧的纯平台说明。')):
            self.assertEqual(rows[qid]['status'], 'stale')
            self.assertNotIn(text, upgraded['confirmed_body'])
            self.assertEqual(rows[qid]['answer']['text'], text)
        self.assertEqual(upgraded['confirmation_history'], before)
        self.assertEqual(upgraded['questionnaire']['core_confirmation_count'], 0)
        self.assertTrue(upgraded['questionnaire']['upgrade_notices'])
        with self.connection() as conn:
            state = forms._owned(conn, d['form_draft_id'], self.owner)['form_json']['authoring_questions']
        self.assertFalse(any(i['confirmation_id'] == before[0]['confirmation_id'] for i in state['invalidations']))
        self.assertTrue(any(i['question_id'] == mixed and i['reason'] == 'light_profile_requires_business_readback' for i in state['invalidations']))

    def test_F6_marker_changing_edits_replay_exactly_and_reject_key_reuse(self):
        for action in ('requirement', 'upgrade_light'):
            with self.subTest(action=action):
                d = self.create() if action == 'requirement' else self.legacy_create()
                edit = dict(action='requirement', text='作者修改后的新需求') if action == 'requirement' else dict(action='upgrade_light')
                payload = dict(expected_revision=d['revision'], request_id=str(uuid4()), form=deepcopy(d['form']), questionnaire_edits=[edit])
                response = self.client().put(self.path(d), json=payload)
                self.assertEqual(response.status_code, 200, response.text);saved = response.json()['data']
                response = self.client().put(self.path(d), json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['data'], saved)
                for changed in ({**payload, 'form': {**payload['form'], 'name': '同键异内容'}},
                                {**payload, 'preview_run_id': str(uuid4())}):
                    response = self.client().put(self.path(d), json=changed)
                    self.assertEqual(response.status_code, 409, response.text)
                    self.assertEqual(response.json()['detail'], 'questionnaire_idempotency_conflict')
                row = self.row(saved, 'C1')
                confirm_payload = {**self.confirm_payload(saved, row), 'request_id': payload['request_id']}
                response = self.client().post(self.path(saved)+'/questions/'+row['question_id']+'/confirm', json=confirm_payload)
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(self.client(user=self.other).put(self.path(d), json=payload).status_code, 404)
                changed = self.edit(saved, [], form={**saved['form'], 'name': '随后另存的名称'})
                response = self.client().put(self.path(d), json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['data'], changed)

    def test_F5_v1_upgrade_records_scope_migration_without_rewriting_receipts(self):
        for action in ('upgrade_groups', 'upgrade_light'):
            with self.subTest(action=action):
                d, qid = self.direct_confirm(self.legacy_create('authoring_questions/v1'), 'G1.unit')
                before = deepcopy(d['confirmation_history']);receipt_id = before[-1]['confirmation_id']
                d = self.edit(d, [dict(action=action)])
                self.assertEqual(d['confirmation_history'], before)
                self.assertEqual(next(r for r in d['questionnaire']['questions'] if r['question_id'] == qid)['status'], 'confirmed_author')
                with self.connection() as conn:
                    state = forms._owned(conn, d['form_draft_id'], self.owner)['form_json']['authoring_questions']
                self.assertIn(receipt_id, state['migrated_scope_bindings'])
                d = self.edit(d, [dict(action='set_item_scope', item_id=d['registered_items'][0]['id'],
                                      registration_scope=dict(state='selected', reason='迁移后的声明变化', impact=''))])
                self.assertEqual(next(r for r in d['questionnaire']['questions'] if r['question_id'] == qid)['status'], 'stale')

    def test_F5_group_business_receipt_keeps_original_group_provenance(self):
        d = self.legacy_create();aspect = d['registered_items'][0]['id']
        d = self.edit(d, [dict(action='add_item', kind='condition', label='作者的例外条件', aspect_ids=[aspect],
                              registration_scope=dict(state='selected', reason='', impact=''))])
        row = next(r for r in d['questionnaire']['questions'] if r['template_id'] == 'G5.counterevidence')
        did = str(uuid4())
        d = self.edit(d, [dict(action='save_group', group=dict(group_id='G5.exceptions', family_id='G5.exceptions',
            members=[dict(question_id=row['question_id'], decision_id=did, replaces_resolution_ref=row['resolution_ref'])]),
            decisions=[dict(decision_id=did, template_id=row['template_id'], answer=author_answer('作者的共用纯业务例外。'), dependencies_complete=True)])])
        group = next(g for g in d['questionnaire']['groups'] if g['group_id'] == 'G5.exceptions')
        payload = dict(expected_revision=d['revision'], request_id=str(uuid4()), family_id=group['family_id'], acknowledges_displayed_scope=True,
            **{k: group[k] for k in ('group_members_hash', 'group_readback_hash', 'decision_bundle_hash', 'targets_before_hash', 'displayed_coverage_hash', 'source_context_attestations')})
        response = self.client().post(self.path(d)+'/question-groups/G5.exceptions/confirm', json=payload)
        self.assertEqual(response.status_code, 200, response.text);d = response.json()['data']
        before = deepcopy(d['group_confirmation_history'])
        upgraded = self.edit(d, [dict(action='upgrade_light')])
        current = next(r for r in upgraded['questionnaire']['questions'] if r['question_id'] == row['question_id'])
        self.assertEqual(current['status'], 'confirmed_author')
        self.assertEqual(current['confirmation']['group_confirmation_id'], before[-1]['group_confirmation_id'])
        self.assertEqual(upgraded['group_confirmation_history'], before)
        self.assertIn('作者的共用纯业务例外。', upgraded['confirmed_body'])
        self.assertEqual(upgraded['questionnaire']['core_confirmation_count'], 0)

    def test_F7_archived_questionnaire_put_cannot_reactivate_or_replay(self):
        for version in ('authoring_questions/v1', 'authoring_questions/v2', 'authoring_questions/v3'):
            with self.subTest(version=version):
                d = self.create() if version.endswith('/v3') else self.legacy_create(version)
                original = dict(expected_revision=d['revision'], request_id=str(uuid4()), form=deepcopy(d['form']), questionnaire_edits=[])
                response = self.client().put(self.path(d), json=original)
                self.assertEqual(response.status_code, 200, response.text);d = response.json()['data']
                response = self.client().delete(self.path(d), params=dict(expected_revision=d['revision']))
                self.assertEqual(response.status_code, 200, response.text);archived = response.json()['data']
                self.assertEqual(archived['state'], 'archived')
                for payload in (dict(expected_revision=archived['revision'], request_id=str(uuid4()), form=archived['form'], questionnaire_edits=[]), original):
                    response = self.client().put(self.path(d), json=payload)
                    self.assertEqual(response.status_code, 409, response.text[:300])
                    self.assertEqual(response.json()['detail'], 'form_archived')
                reopened = self.client().get(self.path(d)).json()['data']
                self.assertEqual(reopened, archived)
                with self.connection() as conn:
                    raw = forms._owned(conn, d['form_draft_id'], self.owner)
                self.assertEqual(raw['state'], 'archived');self.assertEqual(raw['revision'], archived['revision'])


if __name__ == '__main__':
    unittest.main()
