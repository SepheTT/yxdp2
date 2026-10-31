"""Rule package import and waiting state on isolated PG; no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from tests.unit import test_authoring_form_compile_pg as harness
from app.schemas.authoring_form import AuthoringFormInput
from app.schemas.decision import Decision
from app.schemas.decision_authoring import CalculateRequest
from app.services import decision_authoring_service as service
from app.services import authoring_form_service as forms

STANDARD = '本院评分标准：总分达到70分为通过，不足70分为不通过，资料不足待人工判断。'


def rules(overlap=False):
    basis = dict(quote=STANDARD)
    compare = lambda op, v: dict(op=op, left=dict(ref='score'), right=dict(literal=v))
    return dict(schema_version='decision/v1', title='本院评分',
        inputs=[dict(id='score', label='总分', instruction='填写已核对的总分', type='number',
                     domain=dict(min=0, max=100), group='评分资料', basis=basis)],
        calculations=[], checks=[], manual=[], conclusion=dict(label='建议',mode='disjoint',unmatched='manual',
            options=[dict(id='yes',label='通过'),dict(id='no',label='不通过')], rows=[
                dict(id='low',label='较低分数',when=compare('lte' if overlap else 'lt',70),result='no',basis=basis),
                dict(id='high',label='较高分数',when=compare('gte',70),result='yes',basis=basis)]))


class DecisionPackageTests(unittest.TestCase):
    setUpClass = classmethod(harness.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(harness.FormCompilePGTests.tearDownClass.__func__)
    connection = harness.FormCompilePGTests.connection
    setUp = harness.FormCompilePGTests.setUp
    create = harness.FormCompilePGTests.create

    def args(self, d):
        return dict(form_draft_id=d['form_draft_id'], expected_revision=d['revision'], user_id=self.user)

    def test_import_normalizes_rules_keeps_metadata_and_requires_review(self):
        d=self.create(); package=rules()
        package['metadata']=dict(source_hash='optional unchecked hash', questions=[{'question':'口径','answer':'合成答案'}],tool_version='test')
        with self.connection() as conn:
            d=service.import_package(conn,package=package,**self.args(d))
            self.assertEqual(d['revision'],1)
            self.assertEqual(d['form']['decision'],Decision.model_validate(rules()).model_dump(by_alias=True,exclude_none=True))
            self.assertTrue(d['decision_validation']['valid'])
            self.assertFalse(d['decision_confirmed'])
            self.assertTrue(all(not c['reviewed'] for c in d['decision_chapters']))
            self.assertEqual(d['assist']['decision_package']['metadata'],package['metadata'])
            self.assertEqual(d['assist']['decision_package']['revision'],1)
            self.assertFalse(d['form'].get('questions', []))
            with self.assertRaises(forms.AuthoringFormError):
                forms.confirm_decision(conn,rules_hash=d['decision_hash'],**self.args(d))

    def test_all_ability_processing_modes_accept_packages_without_identification(self):
        for processing in ('material', 'table', 'encounter', 'document'):
            d=self.create(processing=processing)
            with self.connection() as conn:
                result=service.import_package(conn,package=rules(),**self.args(d))
                self.assertTrue(result['decision_validation']['valid'])
                self.assertEqual(result['form']['processing'],processing)

    def test_validation_and_replacement_failures_leave_rules_metadata_and_revision_unchanged(self):
        d=self.create()
        with self.connection() as conn:
            for package in ({'schema_version':'decision/v999'},dict(rules(), inputs=[]),dict(rules(), strange=True)):
                with self.assertRaisesRegex(forms.AuthoringFormError,'规则包'):
                    service.import_package(conn,package=package,**self.args(d))
                self.assertEqual(forms.get_form(conn,form_draft_id=d['form_draft_id'],user_id=self.user),d)
            d=service.import_package(conn,package=rules(),**self.args(d))
            changed=dict(rules(),title='替换版本')
            with self.assertRaisesRegex(forms.AuthoringFormError,'确认替换') as error:
                service.import_package(conn,package=changed,**self.args(d))
            self.assertEqual(error.exception.status_code,409)
            self.assertEqual(forms.get_form(conn,form_draft_id=d['form_draft_id'],user_id=self.user),d)
            saved=service.import_package(conn,package=changed,confirmed_replace=True,**self.args(d))
            self.assertEqual(saved['revision'],d['revision']+1)
            self.assertEqual(saved['form']['decision']['title'],'替换版本')
            with self.assertRaises(forms.AuthoringFormError):
                service.import_package(conn,package=rules(),confirmed_replace=True,**self.args(d))

    def test_wait_state_survives_reload_prose_edits_and_failed_upload_and_clears_on_success(self):
        d=self.create()
        with self.connection() as conn:
            waiting=service.wait_for_package(conn,**self.args(d))
            self.assertEqual(waiting['revision'],d['revision'])
            self.assertTrue(waiting['waiting_for_rule_package'])
            self.assertEqual(waiting['assist']['decision_package_wait']['revision'],d['revision'])
            items=forms.list_forms(conn,user_id=self.user)['items']
            self.assertTrue(items[0]['waiting_for_rule_package'])
            self.assertNotIn('form',items[0]);self.assertNotIn('assist',items[0])
            changed=AuthoringFormInput.model_validate(dict(d['form'],purpose='修改后的需求'))
            d=forms.update_form(conn,form=changed,**self.args(d))
            self.assertTrue(d['rule_package_wait_stale'])
            self.assertEqual(d['assist']['decision_package_wait'],dict(waiting['assist']['decision_package_wait'],stale=True))
            self.assertTrue(forms.list_forms(conn,user_id=self.user)['items'][0]['rule_package_wait_stale'])
            with self.assertRaises(forms.AuthoringFormError):
                service.import_package(conn,package={},**self.args(d))
            self.assertTrue(forms.get_form(conn,form_draft_id=d['form_draft_id'],user_id=self.user)['waiting_for_rule_package'])
            d=service.import_package(conn,package=rules(),**self.args(d))
            self.assertFalse(d['waiting_for_rule_package'])
            self.assertNotIn('decision_package_wait',d['assist'])
            self.assertFalse(forms.list_forms(conn,user_id=self.user)['items'][0]['waiting_for_rule_package'])

    def test_import_invalidates_prior_trial_and_rule_edits_preserve_wait_context(self):
        from psycopg.types.json import Jsonb
        d=self.create()
        with self.connection() as conn:
            conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                (Jsonb(dict(trial_rounds=[dict(runs=[dict(run_id='old',stale=False)])])),d['form_draft_id']))
            d=service.import_package(conn,package=rules(),**self.args(d))
            self.assertTrue(d['assist']['trial_rounds'][0]['runs'][0]['stale'])
            d=service.wait_for_package(conn,**self.args(d))
            decision=Decision.model_validate(dict(rules(),title='只修改规则'))
            d=service.save(conn,decision=decision,questions=[],**self.args(d))
            self.assertFalse(d['rule_package_wait_stale'])

    def client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        app=FastAPI();app.include_router(router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.user,'admin','test','test','standard')
        def connect():
            with self.connection() as conn: yield conn
        app.dependency_overrides[get_db]=connect
        return TestClient(app),app

    def test_http_import_wait_errors_acl_and_retired_routes(self):
        from app.api.deps import get_current_user
        from app.schemas.auth import CurrentUser
        client,app=self.client();d=self.create()
        url='/api/v1/general-authoring/forms/'+d['form_draft_id']+'/decision'
        with patch('app.llm.client.LLMClient.call_structured_exact',side_effect=AssertionError('no models')):
            for route in ('identify','draft','proposal','proposal/cancel','questions/q/answer'):
                self.assertEqual(client.post(url+'/'+route,json={}).status_code,404,route)
            self.assertEqual(client.post(url+'/wait',json={'expected_revision':0}).status_code,200)
            bad=client.post(url+'/import',json=dict(expected_revision=0,package={}))
            self.assertEqual(bad.status_code,422,bad.text)
            self.assertIn('规则包',bad.text)
            response=client.post(url+'/import',json=dict(expected_revision=0,package=rules()))
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['data']['revision'],1)
            self.assertEqual(client.post(url+'/import',json=dict(expected_revision=1,package=rules())).status_code,409)
            self.assertEqual(client.post(url+'/import',json=dict(expected_revision=1,package=rules(),confirmed_replace=True)).status_code,200)
            self.assertEqual(client.post(url+'/wait',json=dict(expected_revision=0)).status_code,409)
            app.dependency_overrides[get_current_user]=lambda:CurrentUser('other','member','test','test','standard')
            self.assertEqual(client.post(url+'/wait',json=dict(expected_revision=2)).status_code,404)
            self.assertEqual(client.post(url+'/import',json=dict(expected_revision=2,package=rules(),confirmed_replace=True)).status_code,404)

    def test_pr6_request_zip_allowlist_and_revision_permission(self):
        import io
        import zipfile
        from psycopg.types.json import Jsonb
        from app.api.deps import get_current_user
        from app.schemas.auth import CurrentUser
        d=self.create();client,app=self.client()
        url='/api/v1/general-authoring/forms/'+d['form_draft_id']+'/decision/request-package'
        with self.connection() as conn:
            package=rules();package['inputs'][0]['basis']['quote']='PRIVATE_RULE_QUOTE'
            d=service.import_package(conn,package=package,**self.args(d))
            f=AuthoringFormInput.model_validate(dict(d['form'],purpose='公开的需求描述',notes='PRIVATE_AUTHOR_NOTES'))
            d=forms.update_form(conn,form=f,**self.args(d))
            conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                (Jsonb(dict(input='PRIVATE_INPUT',accepted_facts='PRIVATE_VALUES',scores='PRIVATE_SCORES',
                    trace='PRIVATE_TRACE',source_catalog='PRIVATE_CATALOG',samples='PRIVATE_SAMPLES')),d['form_draft_id']))
        preview=client.post(url+'/preview',json=dict(expected_revision=d['revision']))
        self.assertEqual(preview.status_code,200,preview.text)
        candidates=preview.json()['data']
        self.assertEqual({f['name'] for f in candidates['files']},{'requirements.txt','author-notes.txt','standard-items.txt'})
        self.assertNotIn('PRIVATE_INPUT',preview.text)
        self.assertNotIn('PRIVATE_RULE_QUOTE',preview.text)
        self.assertEqual(next(f['content'] for f in candidates['files'] if f['name']=='standard-items.txt'),'总分')
        payload=dict(expected_revision=d['revision'],files=[dict(name='requirements.txt',content='公开的需求描述'),
            dict(name='author-notes.txt',content='已在预览中删除私密作者说明')],standards=[],privacy_confirmed=True)
        exported=client.post(url+'/download',json=payload)
        self.assertEqual(exported.status_code,200,exported.text if exported.status_code!=200 else '')
        with zipfile.ZipFile(io.BytesIO(exported.content)) as bundle:
            self.assertEqual(bundle.namelist(),['request.json','requirements.txt','author-notes.txt'])
            text=''.join(bundle.read(name).decode() for name in bundle.namelist())
            self.assertNotIn('PRIVATE_',text);self.assertIn('公开的需求描述',text)
        self.assertEqual(client.post(url+'/download',json=dict(payload,privacy_confirmed=False)).status_code,422)
        self.assertEqual(client.post(url+'/download',json=dict(payload,files=[dict(name='trace.json',content='PRIVATE_TRACE')])).status_code,422)
        self.assertEqual(client.post(url+'/download',json=dict(payload,assist_json={})).status_code,422)
        with self.connection() as conn:
            changed=service.save(conn,decision=Decision.model_validate(dict(rules(),title='修订标准条目')),questions=[],**self.args(d))
            self.assertTrue(changed['rule_package_wait_stale'])
        self.assertEqual(client.post(url+'/download',json=payload).status_code,409)
        app.dependency_overrides[get_current_user]=lambda:CurrentUser('other','member','test','test','standard')
        self.assertEqual(client.post(url+'/preview',json=dict(expected_revision=changed['revision'])).status_code,404)
        self.assertEqual(client.post(url+'/download',json=dict(payload,expected_revision=changed['revision'])).status_code,404)

    def test_pr6_authorized_standard_hash_and_acl_rechecked_without_binary_export(self):
        from app.schemas.decision_authoring import RequestPackageDownload
        d=self.create()
        candidate=dict(file_id='f1',title='公开标准',sha256='a'*64)
        kwargs=dict(self.args(d),files=[],standards=[dict(file_id='f1',sha256='a'*64,public_source='https://example.org/standard')],privacy_confirmed=True)
        with self.connection() as conn, patch.object(service,'request_package_preview',return_value=dict(revision=d['revision'],standards=[candidate])):
            content=service.download_request_package(conn,**kwargs)
            import io,zipfile
            with zipfile.ZipFile(io.BytesIO(content)) as bundle:
                self.assertEqual(bundle.namelist(),['request.json','authorized-standards.json'])
                self.assertIn(b'public_source',bundle.read('authorized-standards.json'))
            candidate['sha256']='b'*64
            with self.assertRaisesRegex(forms.AuthoringFormError,'资料已变化'):
                service.download_request_package(conn,**kwargs)
        with self.connection() as conn, patch.object(service,'request_package_preview',side_effect=forms.AuthoringFormError('资料权限已变化',403)):
            with self.assertRaisesRegex(forms.AuthoringFormError,'权限'):
                service.download_request_package(conn,**kwargs)
        with self.assertRaises(ValueError):
            RequestPackageDownload.model_validate(dict(expected_revision=0,files=[],standards=[dict(file_id='f1',sha256='a'*64,public_source='file:///private')],privacy_confirmed=True))

    def test_readonly_calculate_interface_and_unknown_states(self):
        created=self.create()
        from app.api.v1.general_authoring import calculate_decision_endpoint
        with self.connection() as conn:
            for facts,label in [({'score':dict(status='value',value=70)},'通过'),({'score':dict(status='incomplete')},'待人工判断')]:
                payload=CalculateRequest(expected_revision=0,decision=rules(),facts=facts)
                result=calculate_decision_endpoint(created['form_draft_id'],payload,conn=conn,current_user=SimpleNamespace(user_id=self.user,role='member'))
                self.assertEqual(result['data']['conclusion']['label'],label)
                self.assertTrue(result['data']['explanation'])
            self.assertEqual(forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)['revision'],0)

    def test_calculation_explains_the_selected_condition_and_used_default(self):
        created=self.create();decision=rules()
        decision['inputs'][0]['missing']=dict(action='use_value',statuses=['incomplete'],value=70,basis=dict(quote=STANDARD))
        # Two conditions share a recommendation. Only the condition actually
        # selected by the executor may be shown as the reason.
        decision['conclusion']['rows'][0]['result']='yes'
        with self.connection() as conn:
            result=service.calculate(conn,form_draft_id=created['form_draft_id'],expected_revision=0,decision=decision,facts=dict(score=dict(status='incomplete')),user_id=self.user)
        self.assertIn('达到或超过70',result['explanation'])
        self.assertIn('按已确认标准使用 70',result['explanation'])
        self.assertNotIn('不足70',result['explanation'])

    def test_ratio_calculate_endpoint_and_plain_language_change_description(self):
        import json
        from pathlib import Path
        decision=json.loads((Path(__file__).resolve().parents[1]/'fixtures/decision_rules/economy_ratio.json').read_text())
        created=self.create()
        with self.connection() as conn:
            for denominator,expected in ((200,1.5),(0,None)):
                result=service.calculate(conn,form_draft_id=created['form_draft_id'],expected_revision=0,
                    decision=decision,facts=dict(lowest_cost=dict(status='value',value=100),drug_cost=dict(status='value',value=denominator)),user_id=self.user)
                self.assertEqual(result['calculations']['economy_score'],expected)
                self.assertEqual(result['scores'][0]['value'],expected)
                self.assertIn('最低治疗费用 ÷ 评价药品治疗费用 × 3',result['explanation'])
                if denominator==0:
                    self.assertEqual(result['conclusion']['id'],'manual')
                    self.assertIn('分母为 0',result['explanation'])
        text='；'.join(service.describe_node(decision['calculations'][0],decision))
        self.assertIn('最高 3 分',text)


class BooleanQuestionLabelTests(unittest.TestCase):
    def test_question_label_reads_as_answer(self):
        from app.services.decision_authoring_service import describe_condition
        decision = {'inputs': [{'id': 'alt', 'label': '临床是否有替代治疗药物', 'type': 'boolean'}],
                    'calculations': [], 'checks': [], 'manual': [], 'conclusion': {'rows': []}}
        cond = {'op': 'eq', 'left': {'ref': 'alt'}, 'right': {'literal': False}}
        self.assertEqual(describe_condition(cond, decision), '临床是否有替代治疗药物：否')
        cond['right']['literal'] = True
        self.assertEqual(describe_condition(cond, decision), '临床是否有替代治疗药物：是')
