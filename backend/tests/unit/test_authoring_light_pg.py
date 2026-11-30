"""Serial isolated PostgreSQL/API proof for light creation, with all model exits trapped."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4
import unittest
import backend.tests.unit.test_authoring_questions_pg as legacy_pg
from backend.tests.unit.test_authoring_light import fixtures
from app.services import authoring_form_service as forms, authoring_light as light


class AuthoringLightPGTests(unittest.TestCase):
    setUpClass=classmethod(legacy_pg.AuthoringQuestionsPGTests.setUpClass.__func__)
    tearDownClass=classmethod(legacy_pg.AuthoringQuestionsPGTests.tearDownClass.__func__)
    connection=legacy_pg.AuthoringQuestionsPGTests.connection
    client=legacy_pg.AuthoringQuestionsPGTests.client
    file=legacy_pg.AuthoringQuestionsPGTests.file
    path=legacy_pg.AuthoringQuestionsPGTests.path
    setUp=legacy_pg.AuthoringQuestionsPGTests.setUp
    edit=legacy_pg.AuthoringQuestionsPGTests.edit
    confirm_payload=legacy_pg.AuthoringQuestionsPGTests.confirm_payload

    def create(self,basis=None):
        r=self.client().post('/api/v1/general-authoring/forms',json=dict(create_request_id=str(uuid4()),authoring_flow='questions_v1',form=dict(
            name='合成创建任务',basis_file_ids=basis or [],authoring_questions=dict(schema_version='authoring_questions/v3',original_requirement='作者自己的检查需求'))))
        self.assertEqual(r.status_code,200,r.text)
        return r.json()['data']

    def row(self,d,key):return next(r for r in d['questionnaire']['core_questions'] if r['key']==key)

    def confirm(self,d,key,status=200,payload=None):
        row=self.row(d,key)
        r=self.client().post(self.path(d)+'/questions/'+row['question_id']+'/confirm',json=payload or self.confirm_payload(d,row))
        self.assertEqual(r.status_code,status,r.text)
        return r.json()['data'] if status==200 else r

    def populated(self,basis=None,answers=None):
        d=self.create(basis)
        return self.edit(d,[dict(action='light_material',text='other')]+[dict(action='core_answer',core_answer=a) for a in (answers or fixtures['answers']()).values()])

    def confirmed(self,basis=None,answers=None):
        d=self.populated(basis,answers)
        for key in light.ORDER:d=self.confirm(d,key)
        self.assertTrue(d['questionnaire']['requirements_complete'])
        return d

    def complete(self,d,status=200,payload=None):
        payload=payload or dict(expected_revision=d['revision'],request_id=str(uuid4()),readback_hash=d['questionnaire']['readback_hash'])
        r=self.client().post(self.path(d)+'/complete',json=payload)
        self.assertEqual(r.status_code,status,r.text)
        return (r.json()['data'] if status==200 else r),payload

    def test_ten_manual_confirmations_complete_reopen_no_advanced_shape_models_or_runs(self):
        d=self.confirmed();saved,payload=self.complete(d)
        self.assertEqual(saved['questionnaire']['resolved_count'],10)
        self.assertEqual(saved['questionnaire']['core_confirmation_count'],10)
        self.assertIsNone(saved['form'].get('author_shape'))
        self.assertTrue(saved['authoring_checkpoint']['valid'])
        self.assertEqual(saved['authoring_checkpoint']['authoring_profile'],light.PROFILE)
        self.assertEqual(len(saved['authoring_checkpoint']['core_rules']),10)
        self.assertEqual(saved['runtime_bridge']['checkpoint_id'],saved['authoring_checkpoint']['checkpoint_id'])
        self.assertEqual(saved['runtime_bridge']['bridge_revision'],0)
        self.assertFalse(saved['runtime_bridge']['confirmation_current'])
        reopened=self.client().get(self.path(saved)).json()['data']
        self.assertEqual(reopened['authoring_checkpoint'],saved['authoring_checkpoint'])
        self.assertEqual(reopened['questionnaire']['sections'],saved['questionnaire']['sections'])
        with self.connection() as conn:
            data=conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',(saved['form_draft_id'],)).fetchone()['generation_json']
            self.assertEqual(data['generations'],[])
            for table in ('skills','skill_versions','authoring_drafts','general_runs'):
                self.assertEqual(conn.execute(f'SELECT count(*) AS n FROM {table}').fetchone()['n'],0)
        self.assertTrue(all(spy.call_count==0 for spy in self.model_spies))

    def test_candidates_missing_core_and_stale_core_never_complete(self):
        d=self.populated();r,_=self.complete(d,status=422)
        self.assertEqual(len(r.json()['detail']['question_ids']),10)
        for key in light.ORDER[:-1]:d=self.confirm(d,key)
        r,_=self.complete(d,status=422);self.assertEqual(r.json()['detail']['question_ids'],[self.row(d,'C9')['question_id']])
        d=self.confirm(d,'C9');a=deepcopy(self.row(d,'C10')['core_answer']);a['labels'][0]['meaning']='作者修改了这个词的含义。'
        d=self.edit(d,[dict(action='core_answer',core_answer=a)])
        self.assertEqual({r['key'] for r in d['questionnaire']['core_questions'] if r['status']=='stale'},{'C10','C9'})
        self.complete(d,status=422)

    def test_mixed_standards_confirm_once_same_value_roundtrips_and_metadata_complete(self):
        fid=self.file(formal=True);answers=fixtures['answers']()
        answers['C3']['standards'][0].update(mode='reference',file_ids=[fid],method='作者说明：仅采用相应范围；例外另行说明。\r\n原话保留。')
        answers['C3']['standards'][1].update(mode='own',method='作者在另一个方面写下的判断标准。')
        d=self.confirmed([fid],answers)
        self.assertEqual(self.row(d,'C3')['core_answer'],answers['C3'])
        receipts={r['key']:r['confirmation']['confirmation_id'] for r in d['questionnaire']['core_questions']}
        for key in light.ORDER:
            with self.subTest(key=key):
                d=self.edit(d,[dict(action='core_answer',core_answer=deepcopy(self.row(d,key)['core_answer']))])
                self.assertTrue(d['questionnaire']['requirements_complete'])
                self.assertEqual({r['key']:r['confirmation']['confirmation_id'] for r in d['questionnaire']['core_questions']},receipts)
        form=deepcopy(d['form']);form['name']='作者修改后直接完成的名称'
        d=self.edit(d,[],form=form)
        self.assertEqual(d['questionnaire']['resolved_count'],10)
        saved,_=self.complete(d)
        self.assertEqual(saved['form']['name'],form['name'])
        self.assertIn(form['name'],saved['authoring_checkpoint']['body_text'])
        reopened=self.client().get(self.path(saved)).json()['data']
        self.assertEqual(reopened['authoring_checkpoint'],saved['authoring_checkpoint'])
        # A later same-value save must not turn a completed draft into a stale one.
        same=self.edit(reopened,[dict(action='core_answer',core_answer=deepcopy(self.row(reopened,'C3')['core_answer']))])
        self.assertEqual(same['authoring_checkpoint']['checkpoint_id'],saved['authoring_checkpoint']['checkpoint_id'])
        self.assertEqual(same['questionnaire']['core_confirmation_count'],10)
        self.assertGreater(same['questionnaire']['advanced_unresolved_count'],0)
        self.assertTrue(all(spy.call_count==0 for spy in self.model_spies))

    def test_seeded_output_blocks_direct_completion_until_confirmed(self):
        from psycopg.types.json import Jsonb
        d = self.confirmed()
        output = '只列问题。'
        d = self.edit(d, [dict(action='supplement', topic='T8', text=output)])
        with self.connection() as conn:
            conn.execute('UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s',
                         (Jsonb(dict(generations=[], creation_seed=dict(sections=dict(output=output)))), d['form_draft_id']))
        path = self.path(d)
        d = self.client().get(path).json()['data']
        denied, _ = self.complete(d, status=422)
        self.assertEqual(denied.json()['detail']['code'], 'questionnaire_incomplete')
        row = next(r for r in d['questionnaire']['supplements'] if r['topic'] == 'T8')
        confirmed = self.client().post(path + '/questions/' + row['question_id'] + '/confirm', json=self.confirm_payload(d, row))
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        saved, _ = self.complete(confirmed.json()['data'])
        self.assertIn(output, saved['authoring_checkpoint']['body_text'])

    def test_confirmed_output_supplement_enters_frozen_body(self):
        d = self.confirmed()
        output = '结果只列问题和需要人工核对的事项。'
        d = self.edit(d, [dict(action='supplement', topic='T8', text=output)])
        row = next(entry for entry in d['questionnaire']['supplements'] if entry['topic'] == 'T8')
        response = self.client().post(self.path(d) + '/questions/' + row['question_id'] + '/confirm',
                                      json=self.confirm_payload(d, row))
        self.assertEqual(response.status_code, 200, response.text)
        saved, _ = self.complete(response.json()['data'])
        self.assertIn(output, saved['authoring_checkpoint']['body_text'])
        self.assertEqual(saved['authoring_checkpoint']['supplements'][0]['adopted_text'], output)

    def test_optional_candidate_preserves_complete_checkpoint_then_adoption_and_stale_fallback(self):
        d,_=self.complete(self.confirmed());old=deepcopy(d['authoring_checkpoint'])
        d=self.edit(d,[dict(action='supplement',topic='T2',text='作者补充的具体条件；仅在已确认范围内使用。')])
        self.assertEqual(d['authoring_checkpoint']['checkpoint_id'],old['checkpoint_id'])
        self.assertNotIn('作者补充的具体条件',d['confirmed_body'])
        s=next(s for s in d['questionnaire']['supplements'] if s['topic']=='T2')
        r=self.client().post(self.path(d)+'/questions/'+s['question_id']+'/confirm',json=self.confirm_payload(d,s))
        self.assertEqual(r.status_code,200,r.text);d=r.json()['data']
        self.assertIsNone(d['authoring_checkpoint']);self.assertTrue(d['questionnaire']['core_complete'])
        d,_=self.complete(d);self.assertIn('作者补充的具体条件',d['confirmed_body'])
        adopted=deepcopy(d['authoring_checkpoint'])
        d=self.edit(d,[dict(action='supplement',topic='T2',text='修改但还没有采用的新候选。')])
        self.assertTrue(d['questionnaire']['core_complete']);self.assertNotIn('作者补充的具体条件',d['confirmed_body']);self.assertNotIn('还没有采用的新候选',d['confirmed_body'])
        self.assertEqual(next(s for s in d['questionnaire']['supplements'] if s['topic']=='T2')['status'],'stale')
        d,_=self.complete(d)
        self.assertEqual(next(c for c in d['authoring_checkpoints'] if c['checkpoint_id']==adopted['checkpoint_id'])['body'],adopted['body'])
        self.assertEqual(d['questionnaire']['core_confirmation_count'],10)

    def test_idempotency_readback_cas_cross_action_and_owner_isolation(self):
        d=self.populated();row=self.row(d,'C1');payload=self.confirm_payload(d,row)
        current=self.confirm(d,'C1',payload=payload)
        retry=self.confirm(d,'C1',payload=payload);self.assertEqual(current['revision'],retry['revision'])
        bad={**payload,'request_id':str(uuid4())};self.confirm(current,'C1',payload=bad,status=409)
        changed=deepcopy(row['core_answer']);changed['aspects'][0]['label']='新作者方面名称'
        current=self.edit(current,[dict(action='core_answer',core_answer=changed)])
        self.confirm(current,'C1',payload={**payload,'expected_revision':current['revision'],'request_id':str(uuid4())},status=409)
        self.edit(current,[dict(action='requirement',text='并发另一版本')],request_id=payload['request_id'],status=409)
        self.assertEqual(self.client(user=self.other).get(self.path(current)).status_code,404)
        self.assertEqual(self.client(user=self.other,role='admin').get(self.path(current)).status_code,404)

    def test_platform_write_and_aspect_registration_bypasses_rejected(self):
        d=self.confirmed();p=next(r for r in d['questionnaire']['questions'] if r['template_id']=='G6.unread')
        from backend.tests.unit.test_authoring_questions import author_answer
        self.edit(d,[dict(action='answer',question_id=p['question_id'],answer=author_answer('不能改变技术状态'))],status=422)
        self.edit(d,[dict(action='add_item',kind='aspect',label='不能从可选表增加方面')],status=422)
        form=deepcopy(d['form']);form['authoring_questions']['platform_policy_binding']={}
        self.edit(d,[],form=form,status=422)
        row=dict(id='forged',kind='aspect',label='新方面',aspect_ids=[],scenario_ids=[],field_ids=[],related_ids=[],scope=dict(state='selected'))
        self.edit(d,[dict(action='register_items',registration_rows=[row])],status=422)
        p=next(r for r in d['questionnaire']['questions'] if r['template_id']=='G8.labels')
        a=author_answer('一个没有在核心定义的新词',labels=['核心以外用词'])
        self.edit(d,[dict(action='answer',question_id=p['question_id'],answer=a)],status=422)

    def test_whole_document_method_real_identity_revision_and_acl_redaction(self):
        fid=self.file(formal=True);answers=fixtures['answers']()
        for s in answers['C3']['standards']:s.update(mode='reference',file_ids=[fid],method='')
        d,_=self.complete(self.confirmed([fid],answers));old_id=d['authoring_checkpoint']['checkpoint_id']
        self.assertEqual(d['authoring_checkpoint']['reference_bindings'][0]['file_id'],fid)
        self.assertFalse(any(r.get('status')=='confirmed_source' for r in d['questionnaire']['core_questions']))
        with self.connection() as conn:conn.execute('UPDATE files SET file_sha256=%s WHERE file_id=%s',('changed-synthetic-hash',fid))
        d=self.client().get(self.path(d)).json()['data']
        self.assertIsNone(d['authoring_checkpoint']);self.assertEqual(self.row(d,'C3')['status'],'stale')
        self.assertEqual(self.row(d,'C7')['status'],'confirmed_not_applicable')
        with self.connection() as conn:conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s',(self.other,fid))
        d=self.client().get(self.path(d)).json()['data']
        history=next(c for c in d['authoring_checkpoints'] if c['checkpoint_id']==old_id)
        self.assertNotIn('body',history);self.assertNotIn('core_rules',history)
        self.assertNotIn('sample.bin',str(d))
        self.confirm(d,'C3',status=422)

    def test_unrelated_optional_source_candidate_acl_does_not_block_core_complete(self):
        d=self.confirmed();fid=self.file(formal=True)
        # A merely available reference is not adopted as the standard for any aspect.
        form=deepcopy(d['form']);form['basis_file_ids']=[fid];d=self.edit(d,[],form=form)
        with self.connection() as conn:conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s',(self.other,fid))
        d=self.client().get(self.path(d)).json()['data']
        self.assertTrue(d['questionnaire']['core_complete'])
        saved,_=self.complete(d);self.assertIsNotNone(saved['authoring_checkpoint'])

    def test_explicit_upgrade_preserves_legacy_answers_and_does_not_make_core_receipts(self):
        response=self.client().post('/api/v1/general-authoring/forms',json=dict(create_request_id=str(uuid4()),authoring_flow='questions_v1',form=dict(authoring_questions=dict(original_requirement='旧稿原话'))))
        self.assertEqual(response.status_code,200,response.text);d=response.json()['data']
        d=self.edit(d,[dict(action='add_item',kind='aspect',label='旧登记方面')]);qid=next(r['question_id'] for r in d['questionnaire']['questions'] if r['template_id']=='G1.unit')
        from backend.tests.unit.test_authoring_questions import author_answer
        d=self.edit(d,[dict(action='answer',question_id=qid,answer=author_answer('旧作者原话\r\n不自动拆解'))])
        before=self.client().get(self.path(d)).json()['data'];self.assertEqual(before['form']['authoring_questions']['schema_version'],'authoring_questions/v1')
        d=self.edit(d,[dict(action='upgrade_light')]);self.assertEqual(d['questionnaire']['resolved_count'],0)
        self.assertEqual(d['questionnaire']['core_confirmation_count'],0)
        self.assertEqual(next(r for r in d['questionnaire']['questions'] if r['question_id']==qid)['answer']['text'],'旧作者原话\r\n不自动拆解')
        self.assertEqual(self.row(d,'C1')['core_answer']['aspects'][0]['label'],'旧登记方面')

    def test_atomic_rollback_after_host_projection_failure_and_no_old_receipt_revival(self):
        d=self.confirmed();original=self.row(d,'C7')['core_answer'];changed={**original,'mode':'yes','evidence':'作者时间证据','enough':'作者明确的充分条件'}
        d=self.edit(d,[dict(action='core_answer',core_answer=changed)])
        d=self.edit(d,[dict(action='core_answer',core_answer=original)])
        self.assertEqual(self.row(d,'C7')['status'],'stale')
        before=deepcopy(d);calls=0;real=forms.question_project
        def fail(conn,row,**kw):
            nonlocal calls
            calls+=1
            if row['revision']>before['revision']:raise RuntimeError('synthetic transaction rollback')
            return real(conn,row,**kw)
        with patch.object(forms,'question_project',side_effect=fail):
            self.edit(d,[dict(action='requirement',text='不应提交的修改')],status=422)
        restored=self.client().get(self.path(d)).json()['data']
        self.assertEqual(restored['revision'],before['revision'])
        self.assertEqual(restored['form'],before['form'])

    def test_new_profile_compile_assist_and_session_exits_stay_closed(self):
        d=self.confirmed();fid=d['form_draft_id']
        for path,payload in [(f'/api/v1/general-authoring/forms/{fid}/prepare',dict(expected_revision=d['revision'])),
            (f'/api/v1/general-authoring/forms/{fid}/requirement-review',dict(expected_revision=d['revision']))]:
            # requirement-review itself retired with the old form (batch 3): gone is closed too.
            r=self.client().post(path,json=payload);self.assertIn(r.status_code,(404,409,422),r.text)
        self.assertTrue(all(spy.call_count==0 for spy in self.model_spies))

    def test_one_advanced_member_adopted_then_stale_never_adds_a_core_gate(self):
        from backend.tests.unit.test_authoring_questions import author_answer
        d=self.confirmed();group=next(g for g in d['questionnaire']['groups'] if g['group_id']=='G1.scope')
        target=next(r for r in d['questionnaire']['questions'] if r['template_id']=='G1.include')
        did=str(uuid4())
        def edit(text):return dict(action='save_group',group=dict(group_id='G1.scope',family_id='G1.scope',members=[dict(question_id=target['question_id'],decision_id=did,
                replaces_resolution_ref=next(r for r in d['questionnaire']['questions'] if r['question_id']==target['question_id'])['resolution_ref'],replace_independent=False)]),
            decisions=[dict(decision_id=did,template_id='G1.include',answer=author_answer(text),dependencies_complete=True)])
        d=self.edit(d,[edit('只补充已经确认范围内的特殊情形。')])
        group=next(g for g in d['questionnaire']['groups'] if g['group_id']=='G1.scope')
        payload=dict(expected_revision=d['revision'],request_id=str(uuid4()),family_id='G1.scope',acknowledges_displayed_scope=True,
            **{k:group[k] for k in ('group_members_hash','group_readback_hash','decision_bundle_hash','targets_before_hash','displayed_coverage_hash','source_context_attestations')})
        r=self.client().post(self.path(d)+'/question-groups/G1.scope/confirm',json=payload);self.assertEqual(r.status_code,200,r.text);d=r.json()['data']
        self.assertIn('只补充已经确认范围内',d['confirmed_body'])
        self.assertEqual(sum(r['status'].startswith('confirmed') for r in d['questionnaire']['questions']),1)
        self.assertTrue(d['questionnaire']['core_complete']);d,_=self.complete(d)
        self.assertEqual(len(d['authoring_checkpoint']['advanced_rules']),1)
        frozen=d['authoring_checkpoint']['advanced_rules'][0]
        self.assertEqual(frozen['decision']['answer']['text'],'只补充已经确认范围内的特殊情形。')
        self.assertEqual(len(frozen['adoptions']),1)
        d=self.edit(d,[edit('改动后的可选细节，还没有采用。')])
        self.assertTrue(d['questionnaire']['core_complete']);self.assertNotIn('只补充已经确认范围内',d['confirmed_body'])
        self.assertNotIn('改动后的可选细节',d['confirmed_body']);d,_=self.complete(d)
        self.assertEqual(d['questionnaire']['core_confirmation_count'],10)

    def test_optional_shape_uses_core_words_without_approving_advanced_answers(self):
        d=self.confirmed()
        shape=dict(kind='row',show='problems_only',fields=[dict(key='author_field',label='作者栏目',type='choice',options=['作者用词甲'],multi=False)],sections=[],conclusion=None)
        r=self.client().post(self.path(d)+'/shape-confirm',json=dict(expected_revision=d['revision'],shape=shape))
        self.assertEqual(r.status_code,200,r.text);d=r.json()['data']
        self.assertTrue(d['questionnaire']['optional_shape_valid'])
        self.assertEqual(d['questionnaire']['core_confirmation_count'],10)
        self.assertEqual(sum(r['status'].startswith('confirmed') for r in d['questionnaire']['questions']),0)
        d,_=self.complete(d);self.assertEqual(d['authoring_checkpoint']['output_shape']['fields'][0]['label'],'作者栏目')
        a=deepcopy(self.row(d,'C10')['core_answer']);a['labels'][0]['word']='作者改过的词';d=self.edit(d,[dict(action='core_answer',core_answer=a)])
        self.assertFalse(d['questionnaire']['optional_shape_valid']);d=self.confirm(d,'C10');d=self.confirm(d,'C9');d,_=self.complete(d)
        self.assertIsNone(d['authoring_checkpoint']['output_shape'])
        self.assertEqual(d['form']['author_shape']['fields'][0]['options'],['作者用词甲'])

    def test_partial_reference_selection_saves_and_reopens_without_looking_up_an_empty_id(self):
        d=self.confirmed();a=deepcopy(self.row(d,'C3')['core_answer']);a['standards'][0].update(mode='combined',parts=['reference'],file_ids=[''],method='保留作者还没填完的用法。')
        d=self.edit(d,[dict(action='core_answer',core_answer=a)]);self.assertEqual(self.row(d,'C3')['status'],'stale')
        reopened=self.client().get(self.path(d)).json()['data'];self.assertEqual(self.row(reopened,'C3')['core_answer'],a)
        self.confirm(reopened,'C3',status=422)


if __name__=='__main__':unittest.main()
