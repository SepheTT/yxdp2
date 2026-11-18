"""Finite authoring context and at most one local, evidence-preserving correction."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import httpx
from pydantic import ValidationError
from app.schemas.authoring_assist import MaterialSuggestionOutput
from app.services import authoring_material_preparation as owner, authoring_runtime_bridge as bridge
from app.services.authoring_form_service import AuthoringFormError
from tests.unit.test_authoring_material_preparation import fixture


class MaterialCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.cp,self.caps,self.c,self.refs,self.raw,self.catalog,self.saved=fixture()
        self.route=SimpleNamespace(model_name='synthetic',model_id='m',provider_id='p',config_version=1,model_capacity={})
        self.client=MagicMock();self.contexts=[]

    def run_owner(self, outputs):
        queue=iter(outputs)
        def call(**kwargs):
            self.contexts.append(deepcopy(kwargs['context']))
            kwargs['request_admission'](dict(max_tokens=8000,messages=[dict(content=json.dumps(kwargs['context']))]))
            value=next(queue)
            if isinstance(value,Exception):raise value
            return MaterialSuggestionOutput.model_validate(value).model_dump(mode='json'),dict(prompt_hash='prompt-'+str(len(self.contexts)))
        self.client.call_structured_exact.side_effect=call
        with patch('app.services.general_authoring_session_service._assert_route_stable',return_value=self.route) as route, \
             patch('app.services.authoring_reference_scope.token_upper_counter',return_value=lambda _:1000):
            result=owner.make_suggestions(None,self.catalog,self.caps['packet_runtime'],user_id='actor',llm_client=self.client)
        route.assert_called_once();return result

    def test_item_schema_requires_complete_nonblank_unique_bindings(self):
        for field in ('class_name','source_ids','guideline_ids'):
            values=(None,'','   ') if field=='class_name' else (None,[],[' '],['same','same'])
            changed=deepcopy(self.raw);changed['items'][0].pop(field)
            with self.subTest(field=field,kind='missing'),self.assertRaises(ValidationError):MaterialSuggestionOutput.model_validate(changed)
            for value in values:
                changed=deepcopy(self.raw);changed['items'][0][field]=value
                with self.subTest(field=field,value=value),self.assertRaises(ValidationError) as raised:MaterialSuggestionOutput.model_validate(changed)
                self.assertEqual(raised.exception.errors()[0]['loc'],('items',0,field))

    def test_first_valid_response_returns_once_with_strict_context_whitelist(self):
        self.catalog['technical_capabilities']['sources']['noLookup']={}
        self.catalog['source_descriptions'] += [dict(id='noLookup',label='无补充资料'),dict(id='notSelected',label='未选来源')]
        self.catalog['author_segments'][0]['private_extra']='host-only'
        self.catalog['aspects'][0]['private_extra']='host-only'
        result=self.run_owner([self.raw])
        self.assertEqual(result['model_calls'],1);self.assertEqual(self.client.call_structured_exact.call_count,1)
        context=self.contexts[0]
        self.assertEqual(set(context),{'action','instruction','author_segments','aspects','source_descriptions','guidelines'})
        self.assertTrue(all(set(x)=={'key','text','aspect_ids'} for x in context['author_segments']))
        self.assertTrue(all(set(x)=={'id','label'} for x in context['aspects']))
        self.assertEqual(context['source_descriptions'],[dict(id='orders',label='用药记录')])
        self.assertTrue(all(set(x)=={'id','text','aspect_ids','title','pages'} for x in context['guidelines']))
        encoded=json.dumps(context)
        for forbidden in ('file_id','document_id','source_lookup','identity_fields','text_hash','private_extra','technical_capabilities'):
            self.assertNotIn(forbidden,encoded)
        self.assertEqual(self.client.call_structured_exact.call_args.kwargs['max_attempts'],1)

    def test_schema_bad_then_good_has_two_calls_same_route_and_safe_issues_only(self):
        bad=deepcopy(self.raw)
        for key in ('class_name','source_ids','guideline_ids'):bad['items'][0].pop(key)
        result=self.run_owner([bad,self.raw])
        self.assertEqual(result['model_calls'],2)
        self.assertEqual(len(result['requests']),2)
        self.assertEqual(len(self.contexts[1]['output_issues']),3)
        self.assertEqual(self.contexts[1]['previous_items'],[])
        for key in ('author_segments','aspects','source_descriptions','guidelines'):
            self.assertEqual(self.contexts[0][key],self.contexts[1][key])
        for call in self.client.call_structured_exact.call_args_list:
            self.assertIs(call.kwargs['resolved'],self.route);self.assertEqual(call.kwargs['max_attempts'],1)

    def test_host_collects_every_item_and_bad_ids_never_enter_correction(self):
        bad=deepcopy(self.raw);bad['items'][0]['guideline_ids']=['private-document-uuid']
        second=deepcopy(bad['items'][0]);second['source_ids']=['private-field-or-tool'];second['definition_quote']['key']='private-key'
        bad['items'].append(second)
        result=self.run_owner([bad,self.raw])
        self.assertEqual(result['model_calls'],2)
        issues=self.contexts[1]['output_issues']
        self.assertEqual({i['item'] for i in issues},{1,2})
        self.assertTrue({'guideline_ids','source_ids','key'} <= {str(i['field'][-1]) for i in issues})
        encoded=json.dumps(self.contexts[1])
        for value in ('private-document-uuid','private-field-or-tool','private-key'):self.assertNotIn(value,encoded)
        self.assertEqual(self.contexts[1]['previous_items'][0]['class_name'],'合成甲类')

    def test_valid_sibling_survives_wrong_guideline_without_second_request(self):
        raw=deepcopy(self.raw)
        raw['items'].append(dict(raw['items'][0],guideline_ids=['not-delivered']))
        with self.assertLogs(owner.__name__,'WARNING') as logs:
            result=self.run_owner([raw])
        self.assertEqual(result['model_calls'],1)
        self.assertEqual(len(result['items']),1)
        self.assertEqual(len(result['gaps']),1)
        self.assertNotIn('not-delivered',' '.join(logs.output))
        self.assertIn('guideline_not_confirmed',' '.join(logs.output))

    def test_valid_background_survives_failed_target_correction_as_manual_gap(self):
        quote='核对合成目标类别'
        self.catalog['target_scope']=dict(source_id='orders',
            target_class=dict(class_name='合成目标类别',author_quote=quote))
        self.catalog['author_segments'].append(dict(key='C2.range',text=quote,aspect_ids=[]))
        for correction in (self.raw,httpx.ConnectError('synthetic-private-transport-error')):
            self.client.reset_mock();self.contexts.clear()
            with self.subTest(result=type(correction).__name__):
                result=self.run_owner([self.raw,correction])
                self.assertEqual(result['model_calls'],2)
                self.assertEqual(len(result['items']),1)
                self.assertIsNone(result['items'][0].get('purpose'))
                self.assertIn('请手动填写',result['gaps'][0]['message'])
                self.assertEqual(result['gaps'][0]['author_spans'][0]['quote'],quote)
                self.assertNotIn('synthetic-private-transport-error',json.dumps(result))

    def test_second_response_new_failure_type_still_stops_at_two(self):
        first=deepcopy(self.raw);first['items'][0].pop('class_name')
        second=deepcopy(self.raw);second['items'][0]['guideline_ids']=['bad-document-id']
        with self.assertRaises(Exception) as raised:self.run_owner([first,second,self.raw])
        self.assertEqual(type(raised.exception).__name__,'MaterialSuggestionInvalid')
        self.assertEqual(raised.exception.model_calls_used,2)
        self.assertEqual(raised.exception.issues[0]['field'][-1],'guideline_ids')
        self.assertEqual(self.client.call_structured_exact.call_count,2)

    def test_transport_route_capacity_and_capture_failure_never_correct(self):
        for error in (httpx.ConnectError('offline transport'),httpx.HTTPStatusError('quota',request=httpx.Request('POST','http://localhost'),response=httpx.Response(429)),ValueError('material_suggestion_capacity_blocked')):
            self.contexts=[];self.client.reset_mock()
            with self.subTest(error=type(error).__name__),self.assertRaises(type(error)):self.run_owner([error,self.raw])
            self.assertEqual(self.client.call_structured_exact.call_count,1)
        try:MaterialSuggestionOutput.model_validate(dict(items=[{}],gaps=[]))
        except ValidationError as error:captured=error
        captured.evaluation_capture_status='failed'
        self.contexts=[];self.client.reset_mock()
        with self.assertRaises(ValidationError):self.run_owner([captured,self.raw])
        self.assertEqual(self.client.call_structured_exact.call_count,1)
        self.client.reset_mock()
        with patch('app.services.general_authoring_session_service._assert_route_stable',side_effect=RuntimeError('route unavailable')):
            with self.assertRaises(RuntimeError):owner.make_suggestions(None,self.catalog,self.caps['packet_runtime'],user_id='actor',llm_client=self.client)
        self.client.call_structured_exact.assert_not_called()

    def test_host_bad_quote_name_aspect_source_and_guideline_are_aggregated(self):
        bad=deepcopy(self.raw);item=bad['items'][0]
        item.update(class_name='未写出的名称',aspect_ids=['foreign'],source_ids=['unknown'],guideline_ids=['document-uuid'])
        second=deepcopy(item);second['definition_quote']['quote']='改写了原句';bad['items'].extend([second,deepcopy(second)])
        with self.assertRaises(Exception) as raised:self.run_owner([bad,bad])
        self.assertEqual(type(raised.exception).__name__,'MaterialSuggestionInvalid')
        fields={i['field'][-1] for i in raised.exception.issues}
        self.assertTrue({'class_name','aspect_ids','source_ids','guideline_ids','quote'} <= fields)
        self.assertTrue(all(set(i)=={'item','field','reason_code','message'} for i in raised.exception.issues))
        self.assertGreater(len('；'.join(i['message'] for i in raised.exception.issues)),240)

    def test_bridge_two_invalid_responses_leave_saved_draft_and_proposal_untouched(self):
        from uuid import uuid4
        row=dict(revision=3,generation_json={},form_json={},form_draft_id=str(uuid4()))
        before=deepcopy(row);payload=dict(expected_revision=3,expected_bridge_revision=0,request_id=str(uuid4()),confirmation=self.c)
        invalid_type=getattr(owner,'MaterialSuggestionInvalid',None)
        self.assertIsNotNone(invalid_type)
        error=invalid_type([dict(item=1,field=['items',0,'source_ids'],reason_code='source_not_available',message='参考记录未从本次可选范围中完整选择，请重新整理。')],2)
        with patch.object(bridge,'_owned_context',return_value=(row,self.cp,self.caps)),patch.object(bridge,'_resolve_reference_scope'), \
             patch.object(bridge,'_material_catalog',return_value=self.catalog),patch.object(owner,'make_suggestions',side_effect=error), \
             patch.object(bridge,'_persist_material_state') as persist:
            with self.assertRaises(AuthoringFormError) as raised:bridge.suggest_bridge_materials(None,form_draft_id=row['form_draft_id'],payload=payload,user_id='actor')
        self.assertEqual(raised.exception.code,'bridge_material_suggestion_failed')
        self.assertEqual(raised.exception.detail['issues'],error.issues)
        self.assertEqual(raised.exception.detail['model_calls_used'],2)
        persist.assert_not_called();self.assertEqual(row,before)

    def test_schema_four_incomplete_items_only_report_schema_locations(self):
        item=deepcopy(self.raw['items'][0]);item.pop('class_name');item['source_ids']=[]
        item['guideline_ids']=['private-document-uuid']
        bad=dict(items=[deepcopy(item) for _ in range(4)],gaps=[])
        self.run_owner([bad,self.raw])
        issues=self.contexts[1]['output_issues']
        self.assertEqual(len(issues),8)
        self.assertEqual({value['field'][-1] for value in issues},{'class_name','source_ids'})
        self.assertEqual({value['item'] for value in issues},{1,2,3,4})
        self.assertNotIn('private-document-uuid',json.dumps(self.contexts[1]))

    def test_unknown_extra_schema_key_is_not_echoed_in_public_or_correction_fields(self):
        bad=deepcopy(self.raw);bad['items'][0]['private-document-uuid']={'raw':'private-value'}
        self.run_owner([bad,self.raw])
        issue=self.contexts[1]['output_issues'][0]
        self.assertEqual(issue['field'],['items',0,'content'])
        self.assertEqual(issue['reason_code'],'schema_extra_forbidden')
        self.assertNotIn('private-document-uuid',json.dumps(self.contexts[1]))
        self.assertNotIn('private-value',json.dumps(self.contexts[1]))


if __name__=='__main__':unittest.main()
