"""PR1: exact contracts and explicit JSON text transport, entirely synthetic."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from copy import deepcopy
from unittest.mock import MagicMock, patch

from app.services import general_workflow_v2_service as svc
from app.services import general_workflow_v2_studio_projection as projection
from tests.unit.test_general_workflow_v2_service import node, edge, ref, graph, start_node, output_node


class Resolver:
    def __init__(self, target='text'):
        self.target = target

    def resolve_skill(self, **kwargs):
        return dict(skill_id='child', skill_version_id='v1', input_schema={'fields': [
            {'key': 'context', 'label': '审核结果', 'type': self.target, 'required': True}]})


def transport_graph(encoding=None, source=None):
    call = node('call', 'skill', dict(skill_id='child', skill_version_id='v1',
        input_mapping={'context': source or ref('up', 'object')}))
    if encoding is not None:
        call['config']['input_encoding'] = encoding
    return graph([start_node(), node('up', 'skill', {'skill_id': 'child', 'input_mapping': {
        'context': ref('start', 'question')}}), call, output_node(ref('call', 'text'))],
        [edge('e1', 'start', 'up'), edge('e2', 'up', 'call'), edge('e3', 'call', 'out')])


class EncodingValidation(unittest.TestCase):
    def codes(self, value, target='text'):
        return [i.code for i in svc.validate_general_workflow_v2_definition(
            workflow_definition=value, dependency_resolver=Resolver(target))[1]]

    def test_known_object_requires_declaration(self):
        self.assertIn('workflow_skill_input_invalid', self.codes(transport_graph()))
        self.assertIn('workflow_skill_input_invalid', self.codes(transport_graph(source=ref('up','source_refs'))))

    def test_source_type_bridge_is_narrow(self):
        for allowed in ['object','unknown','list<text>','list<number>','list<boolean>','list<enum>','list<object>']:
            self.assertTrue(svc.json_text_source_type_allowed(allowed),allowed)
        for blocked in ['text','number','boolean','file','artifact','encounter','list<file>','list<artifact>','list<encounter>','list<unknown>']:
            self.assertFalse(svc.json_text_source_type_allowed(blocked),blocked)

    def test_explicit_object_and_known_list_pass(self):
        value = transport_graph({'context': 'json_text'})
        self.assertEqual(self.codes(value), [])
        value['nodes'][2]['config']['input_mapping']['context'] = ref('up', 'source_refs')
        self.assertEqual(self.codes(value), [])

    def test_bad_encoding_target_key_shape_and_resource_sources(self):
        for encoding, source, target in [({'context': 'native'}, None, 'text'),
            ({'other': 'json_text'}, None, 'text'), ([], None, 'text'),
            ({'context': 'json_text'}, None, 'number'),
            ({'context': 'json_text'}, None, 'date'),
            ({'context': 'json_text'}, ref('start', 'question'), 'text'),
            ({'context': 'json_text'}, ref('up', 'artifacts'), 'text')]:
            with self.subTest(encoding=encoding, source=source, target=target):
                self.assertIn('workflow_skill_input_invalid', self.codes(transport_graph(encoding, source), target))

    def test_unknown_path_passes_but_bad_ref_does_not(self):
        self.assertEqual(self.codes(transport_graph({'context': 'json_text'}, ref('up', 'object', ['reviews']))), [])
        self.assertIn('workflow_value_ref_invalid', self.codes(transport_graph(
            {'context': 'json_text'}, ref('missing', 'object', ['reviews']))))

    def test_encoding_changes_semantic_hash_and_normalization_preserves_it(self):
        before = transport_graph()
        after = transport_graph({'context': 'json_text'})
        self.assertNotEqual(svc.compute_execution_definition_hash(before), svc.compute_execution_definition_hash(after))
        self.assertEqual(svc.normalize_workflow_v2_definition(after)['nodes'][2]['config']['input_encoding'],
                         {'context': 'json_text'})


class ExactContract(unittest.TestCase):
    def read(self, resolved, entries=None):
        entries = entries if entries is not None else [{'skill_id': 'child', 'callable': True, 'selectable': True}]
        with patch.object(projection, 'build_workflow_v2_resource_catalog', return_value={'capabilities': entries}), \
             patch.object(svc, 'DbDependencyResolver') as resolver:
            resolver.return_value.resolve_skill.return_value = resolved
            result = projection.read_workflow_v2_call_contract(None, skill_id='child', version_id='v1', user_id='u', is_admin=False)
            return result, resolver

    def test_exact_version_label_raw_type_and_nullable_public_outputs(self):
        resolved = Resolver('date').resolve_skill()
        resolved.update(version_label='旧版', output_schema={'fields': [{'key': 'invented', 'type': 'number'}],
            'result_contract': {'kind': 'json', 'required_keys': ['review']}})
        result, resolver = self.read(resolved)
        self.assertTrue(result['callable'])
        self.assertEqual(result['version_label'], '旧版')
        self.assertEqual(result['input_fields'][0]['raw_type'], 'date')
        self.assertIsNone(result['input_fields'][0]['type'])
        self.assertEqual(result['input_fields'][0]['label'], '审核结果')
        self.assertEqual([f['key'] for f in result['output_fields']], ['text', 'object', 'artifacts', 'source_refs'])
        self.assertTrue(result['output_fields'][1]['nullable'])
        self.assertEqual(result['result_contract']['kind'], 'json')
        resolver.return_value.resolve_skill.assert_called_once_with(node_id='call-contract', skill_id='child', skill_version_id='v1')
        again, _ = self.read(resolved)
        self.assertEqual(result['contract_hash'], again['contract_hash'])

    def test_missing_contract_is_not_invented(self):
        result, _ = self.read(Resolver().resolve_skill())
        self.assertIsNone(result['result_contract'])

    def test_exact_resolver_refusal_has_stable_code_without_details(self):
        with patch.object(projection,'build_workflow_v2_resource_catalog',return_value={'capabilities':[
            {'skill_id':'child','callable':True,'selectable':True}]}), patch.object(svc,'DbDependencyResolver') as resolver:
            resolver.return_value.resolve_skill.side_effect=svc.DependencyUnavailable('workflow_skill_unavailable','private details')
            result=projection.read_workflow_v2_call_contract(None,skill_id='child',version_id='v1',user_id='u',is_admin=False)
        self.assertEqual(result['reason_code'],'workflow_skill_unavailable')
        self.assertNotIn('private',repr(result))

    def test_discovery_refusal_exposes_no_version_content(self):
        for entries in [[], [{'skill_id': 'child', 'callable': True, 'selectable': False}]]:
            result, resolver = self.read({'private': 'secret'}, entries)
            self.assertFalse(result['callable'])
            self.assertNotIn('input_fields', result)
            self.assertNotIn('version_label', result)
            resolver.return_value.resolve_skill.assert_not_called()

    def test_wrong_pin_and_external_write_rejected(self):
        for change in [dict(skill_version_id='v2'), dict(external_write_capable=True)]:
            result, _ = self.read({**Resolver().resolve_skill(), **change})
            self.assertFalse(result['callable'])
            self.assertNotIn('input_fields', result)


if __name__ == '__main__':
    unittest.main()

class ResolverGates(unittest.TestCase):
    def test_exact_unpublished_acl_not_ready_and_wrong_profile_rejected(self):
        row = dict(skill_id='child',skill_version_id='v1',version_label='v1',
            execution_profile='general_flexible',visibility_scope='private',owner_user_id='u',
            runtime_mode='deep_agent',runtime_status='ready',input_schema_json='{}')
        for changed in [None, dict(owner_user_id='other'),dict(runtime_status='pending'),
                        dict(execution_profile='clinical'),dict(runtime_mode='workflow')]:
            resolved_row = None if changed is None else {**row,**changed}
            with self.subTest(changed=changed), patch.object(svc,'fetch_one',return_value=resolved_row):
                with self.assertRaises(svc.DependencyUnavailable):
                    svc.DbDependencyResolver(None,user_id='u',is_admin=False).resolve_skill(
                        node_id='test',skill_id='child',skill_version_id='v1')


class RuntimeEncoding(unittest.TestCase):
    def test_json_raw_values_and_source_metadata_unchanged(self):
        from app.services.general_workflow_v2_executors import _json_text_input, RuntimeValue
        raw = {'reviews':[{'text':'中文','score':0,'passed':False},None], 'statuses':['success','failed']}
        value = RuntimeValue(raw,refs=frozenset({'source-a'}),field_refs={'reviews':frozenset({'source-b'})})
        before = deepcopy(value)
        text = _json_text_input(value.value)
        self.assertEqual(json.loads(text),raw)
        self.assertIn('中文',text)
        self.assertEqual(value,before)
        self.assertEqual(value.all_refs(),frozenset({'source-a','source-b'}))

    def test_null_scalar_and_nested_resources_rejected(self):
        from app.services.general_workflow_v2_executors import _json_text_input, NodeFailure
        for raw in [None,'text',42,False, {'file_id':'f'},[{'encounter_id':'e','version_id':'v'}],
                    {'items':[{'artifact_id':'a'}]}, {'resource_ref':{'id':'r'}},[{'type':'file','id':'f'}]]:
            with self.subTest(raw=raw), self.assertRaises(NodeFailure) as raised:
                _json_text_input(raw)
            self.assertEqual(raised.exception.code,'workflow_skill_input_invalid')

    def test_executor_uses_exact_child_text_and_preserves_resolved_value(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from app.services import general_workflow_v2_executors as ex
        from app.services import general_task_service as task
        raw = [{'result':'中文'},None]
        value = ex.RuntimeValue(raw,refs=frozenset({'r'}),element_refs=(frozenset({'r'}),frozenset()))
        resolver = MagicMock();resolver.resolve.return_value = value
        @contextmanager
        def connection(): yield MagicMock()
        ctx = SimpleNamespace(manifest={'skills':{'call':{'skill_id':'child','skill_version_id':'v1'}}},
            conn_factory=connection,user_id='u',is_admin=False,parent_run_id='parent',parent_skill_id='parent-skill',
            safe_mode=True,run_purpose='studio_eval',runtime_file_ids=[],evidence_version={},workflow_inputs={},input_text='',
            external_write_test_mode='mock',document_section_definition=None,user_table_item=None,check_budget=lambda:None,
            cancel_probe=None,registry=MagicMock())
        call = transport_graph({'context':'json_text'})['nodes'][2]
        child_version = {'input_schema_json':json.dumps({'fields':[{'key':'context','type':'text','required':True}]})}
        child = {'run_id':'child-run','status':'success','output':'报告','artifacts':[]}
        with patch('app.services.general_workflow_service._accessible_frozen_child',return_value=child_version), \
             patch('app.services.skill_run_service._build_input_text',side_effect=lambda v,m:m['context']), \
             patch.object(task,'run_skill_sync',return_value=child) as execute, \
             patch.object(ex,'_ChildCancelForwarder'), \
             patch.object(ex,'_assert_child_writes_confirmed'), \
             patch('app.services.general_workflow_runtime._remint_child_grounding',return_value={'child-source'}), \
             patch('app.services.common_result_exit_service.submit_result',side_effect=lambda child,**k:child):
            result = ex.exec_skill(ctx,call,resolver)
            self.assertEqual(json.loads(execute.call_args.kwargs['input_text']),raw)
            self.assertEqual(result.outputs['text'].refs,frozenset({'child-source'}))
            self.assertEqual(value.all_refs(),frozenset({'r'}))
            for bad in [None, 'scalar', {'file_id':'resource'}]:
                resolver.resolve.return_value=ex.RuntimeValue(bad)
                execute.reset_mock()
                with self.assertRaises(ex.NodeFailure) as raised: ex.exec_skill(ctx,call,resolver)
                self.assertEqual(raised.exception.code,'workflow_skill_input_invalid')
                execute.assert_not_called()
            resolver.resolve.return_value=value
            child_version['input_schema_json']=json.dumps({'fields':[{'key':'context','type':'number'}]})
            with self.assertRaises(ex.NodeFailure): ex.exec_skill(ctx,call,resolver)
            resolver.resolve.side_effect=ex.NodeFailure('workflow_value_ref_invalid')
            with self.assertRaises(ex.NodeFailure): ex.exec_skill(ctx,call,resolver)

class EncounterTextEncoding(unittest.TestCase):
    def test_encounter_branch_encodes_only_declared_text_and_keeps_resource_native(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from app.services import general_workflow_v2_executors as ex
        raw = [{'result':'中文'},None]
        record = {'encounter_id':'e','version_id':'record-v1'}
        source = ex.RuntimeValue(raw,refs=frozenset({'upstream'}))
        resolver = ex.ValueResolver({'up':{'object':source},'start':{'record':ex.RuntimeValue(record)}})
        @contextmanager
        def connection(): yield MagicMock()
        ctx = SimpleNamespace(manifest={'skills':{'call':{'skill_id':'child','skill_version_id':'v1'}}},
            conn_factory=connection,user_id='u',is_admin=False,parent_run_id='parent',parent_skill_id='parent-skill',
            safe_mode=True,run_purpose='studio_eval',runtime_file_ids=[],evidence_version={},workflow_inputs={},input_text='',
            external_write_test_mode='mock',document_section_definition=None,user_table_item=None,check_budget=lambda:None,
            cancel_probe=None,registry=MagicMock())
        call=transport_graph({'context':'json_text'})['nodes'][2]
        call['config']['input_mapping']['record']=ref('start','record')
        child_version={'input_schema_json':json.dumps({'fields':[
            {'key':'context','type':'text','required':True},{'key':'record','type':'encounter','required':True}]})}
        with patch('app.services.general_workflow_service._accessible_frozen_child',return_value=child_version), \
             patch('app.services.encounter_skill_run_launch.create_child',return_value={'run_id':'child-run'}) as create, \
             patch('app.services.encounter_skill_run_launch.execute_child',return_value={'run_id':'child-run','status':'success'}), \
             patch.object(ex,'_ChildCancelForwarder'),patch.object(ex,'_assert_child_writes_confirmed'):
            ex.exec_skill(ctx,call,resolver)
            inputs=create.call_args.kwargs['inputs']
            self.assertEqual(json.loads(inputs['context']),raw)
            self.assertEqual(inputs['record'],record)
            self.assertEqual(source.value,raw)
            self.assertEqual(source.refs,frozenset({'upstream'}))
            call['config']['input_encoding']['record']='json_text'
            create.reset_mock()
            with self.assertRaises(ex.NodeFailure) as raised: ex.exec_skill(ctx,call,resolver)
            self.assertEqual(raised.exception.code,'workflow_skill_input_invalid')
            create.assert_not_called()
