"""PR2 pure compiler and negative contracts; real V2 validator underneath."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import patch
from app.schemas.workflow_cards import WorkflowCards
from app.services import workflow_cards_service as cards
from app.services import general_workflow_v2_service as v2
from app.services.general_workflow_v2_registry import NODE_SPECS


def source(scope='start', output_key='question', step_id=None, path=None):
    value = dict(scope=scope, output_key=output_key, path=path or [])
    if step_id:
        value['step_id'] = step_id
    return value


def card(sid='a', input_source=None):
    return dict(step_id=sid, description='步骤原文', skill_ref=dict(skill_id='child_'+sid, skill_version_id='version_'+sid),
        handling='all', items_source=None, inputs={'context': dict(source=input_source or source(), encoding='native')},
        handoff_text='交接原文', handoff=[dict(key='result', label='交付结果', source=source('step','text',sid))], collect_sources=[])


def draft():
    return dict(schema_version='workflow_cards/v1', form_revision=1,
        start_fields=[dict(key='question', label='材料', type='text', required=True)],
        steps=[card(), card('b', source('step','text','a'))],
        output_fields=[dict(key='report', label='报告', source=source('step','text','b'), primary=True, nullable=False)])


class Resolver:
    def resolve_skill(self, *, node_id, skill_id, skill_version_id=None):
        return dict(skill_id=skill_id, skill_version_id=skill_version_id, input_schema={'fields':[
            dict(key='context', type='textarea', label='审核材料', required=True)]}, runtime_mode='deep_agent')


def contract(_conn=None, **kwargs):
    pin = kwargs['version_id']
    return dict(callable=True, version_id=pin, skill_id=kwargs['skill_id'],
        input_fields=[dict(key='context', label='审核材料', raw_type='textarea', type='text', required=True)],
        output_fields=[f.as_dict() for f in NODE_SPECS['skill'].output_schema])


class CompilerTests(unittest.TestCase):
    def setUp(self):
        self.reader = patch.object(cards, 'read_workflow_v2_call_contract', side_effect=contract).start()
        self.addCleanup(patch.stopall)
        patch.object(v2, 'require_workflow_v2_enabled').start()
        patch.object(v2, 'DbDependencyResolver', return_value=Resolver()).start()
        # Only discovery is synthetic here, not the candidate or graph validator.
        patch.object(v2, 'build_workflow_v2_skill_catalog', return_value=[dict(skill_id='child_'+sid, callable=True) for sid in 'abcdef']).start()
        patch.object(v2, 'workflow_v2_write_capable_skill_ids', return_value=set()).start()
        self.value = draft()

    def run_cards(self, value=None):
        return cards.assemble_workflow_cards(object(), value or self.value, user_id='u')

    def assert_blocked(self, value, code):
        result = self.run_cards(value)
        self.assertIn(code, [i['code'] for i in result['issues']], result)
        self.assertNotIn('projection', result)
        self.assertNotIn('execution_definition_hash', result)
        self.assertTrue(all(i['source'] == 'platform' for i in result['issues']))
        return result

    def each(self):
        value = draft()
        value['steps'][0].update(handling='each', items_source=source('start','files'))
        value['steps'][0]['inputs']['context'].update(source=source('iteration','item'), transform='read_file_text')
        value['steps'][0]['handoff'][0]['source'] = source('step','object','a')
        value['start_fields'].append(dict(key='files', label='文件', type='list<file>', required=True))
        value['steps'][1]['inputs']['context'].update(source=source('step','items','a'), encoding='json_text')
        return value

    def test_same_input_same_hash_no_client_manifest_and_no_input_mutation(self):
        before = deepcopy(self.value)
        first, second = self.run_cards(), self.run_cards()
        self.assertEqual(first['issues'], [])
        self.assertEqual(first, second)
        self.assertEqual(self.value, before)
        self.assertIsNone(first['projection']['frozen_dependencies'])
        self.assertEqual(first['revision'], 1)
        self.assertEqual(first['compiler_version'], 1)
        self.assertEqual(len(first['projection']['nodes']), 4)
        self.assertEqual([n['type'] for n in first['projection']['nodes']], ['start_input','skill','skill','output'])

    def test_reorder_preserves_ids_changes_edges_and_hash(self):
        self.value['steps'][1]['inputs']['context']['source'] = source()
        first = self.run_cards()
        self.value['steps'].reverse()
        self.value['output_fields'][0]['source'] = source('step','text','a')
        second = self.run_cards()
        self.assertEqual(second['issues'], [])
        self.assertEqual(first['step_node_map'], second['step_node_map'])
        self.assertNotEqual(first['execution_definition_hash'], second['execution_definition_hash'])

    def test_reorder_does_not_silently_rebind_downstream(self):
        self.value['steps'].reverse()
        self.assert_blocked(self.value, 'cards_source_not_upstream')

    def test_ref_change_and_pin_change_affect_hash(self):
        before = self.run_cards()['execution_definition_hash']
        self.value['steps'][1]['inputs']['context']['source'] = source()
        self.assertNotEqual(before, self.run_cards()['execution_definition_hash'])
        before = self.run_cards()['execution_definition_hash']
        self.value['steps'][1]['skill_ref']['skill_version_id'] = 'older_version'
        self.assertNotEqual(before, self.run_cards()['execution_definition_hash'])

    def test_each_file_extract_json_report_and_status_output(self):
        result = self.run_cards(self.each())
        self.assertEqual(result['issues'], [], result)
        iteration = next(n for n in result['projection']['nodes'] if n['type'] == 'iteration')
        self.assertEqual(iteration['config']['max_concurrency'], 1)
        self.assertEqual([n['type'] for n in iteration['config']['body']['nodes']], ['document_extract','skill'])
        self.assertEqual(iteration['config']['body']['nodes'][1]['config']['input_mapping']['context']['output_key'], 'text')
        output = result['projection']['nodes'][-1]['config']['fields']
        self.assertEqual(output[-1]['value_ref']['output_key'], 'item_statuses')
        self.assertFalse(output[-1]['primary'])
        self.assertEqual(len(result['step_node_map']['a']['extracts']), 1)

    def test_each_to_each_requires_explicit_new_list_source(self):
        value = self.each()
        value['steps'][1].update(handling='each', items_source=source('step','items','a'))
        value['steps'][1]['inputs']['context'].update(source=source('iteration','item'), encoding='json_text')
        value['output_fields'][0]['source'] = source('step','items','b')
        result = self.run_cards(value)
        self.assertEqual(result['issues'], [], result)
        value['steps'][1]['items_source'] = None
        self.assert_blocked(value, 'cards_items_source_required')

    def test_each_known_non_list_refused(self):
        value = self.each()
        value['steps'][0]['items_source'] = source()
        value['steps'][0]['inputs']['context'].pop('transform')
        self.assert_blocked(value, 'workflow_iteration_input_invalid')

    def test_each_current_index_root_is_legal_with_number_contract(self):
        value = self.each()
        value['steps'][0]['inputs']['context'] = dict(source=source('iteration','index'), encoding='native')
        def number_contract(_conn=None, **kwargs):
            c = contract(**kwargs)
            if kwargs['skill_id'] == 'child_a':
                c['input_fields'][0]['type'] = 'number'
            return c
        class NumberResolver(Resolver):
            def resolve_skill(self, **kwargs):
                r = super().resolve_skill(**kwargs)
                if kwargs['skill_id'] == 'child_a':
                    r['input_schema']['fields'][0]['type'] = 'number'
                return r
        self.reader.side_effect = number_contract
        with patch.object(v2,'DbDependencyResolver',return_value=NumberResolver()):
            self.assertEqual(self.run_cards(value)['issues'], [])

    def test_current_item_outside_each_and_nonroot_refused(self):
        self.value['steps'][0]['inputs']['context']['source'] = source('iteration','item')
        self.assert_blocked(self.value, 'cards_source_not_upstream')
        value = self.each()
        value['steps'][0]['inputs']['extra'] = dict(source=source('iteration','index'), encoding='native')
        self.assert_blocked(value, 'cards_source_not_upstream')

    def test_all_file_explicit_extract_single_and_list_modes(self):
        for declared in ['file','list<file>']:
            value = draft()
            value['start_fields'][0]['type'] = declared
            value['steps'][0]['inputs']['context']['transform'] = 'read_file_text'
            if declared == 'list<file>':
                value['steps'][0]['inputs']['context']['encoding'] = 'json_text'
            result = self.run_cards(value)
            self.assertEqual(result['issues'], [], result)
            ex = next(n for n in result['projection']['nodes'] if n['type'] == 'document_extract')
            self.assertEqual(ex['config']['input_mode'], 'single' if declared == 'file' else 'list')

    def test_file_does_not_implicitly_become_text(self):
        self.value['start_fields'][0]['type'] = 'file'
        self.assert_blocked(self.value, 'workflow_skill_input_invalid')
        self.value['steps'][0]['inputs']['context']['encoding'] = 'json_text'
        self.assert_blocked(self.value, 'cards_encoding_invalid')

    def test_read_file_transform_cannot_accept_text(self):
        self.value['steps'][0]['inputs']['context']['transform'] = 'read_file_text'
        self.assert_blocked(self.value, 'workflow_skill_input_invalid')

    def test_object_text_requires_encoding_and_does_not_add_merge(self):
        self.value['steps'][0]['handoff'][0]['source'] = source('step','object','a')
        self.value['steps'][1]['inputs']['context']['source'] = source('step','object','a')
        self.assert_blocked(self.value, 'cards_encoding_required')
        self.value['steps'][1]['inputs']['context']['encoding'] = 'json_text'
        result = self.run_cards()
        self.assertEqual(result['issues'], [], result)
        self.assertNotIn('merge', [n['type'] for n in result['projection']['nodes']])

    def test_known_scalar_json_invalid_unknown_path_warns(self):
        self.value['steps'][1]['inputs']['context']['encoding'] = 'json_text'
        self.assert_blocked(self.value, 'cards_encoding_invalid')
        self.value['steps'][0]['handoff'][0]['source'] = source('step','object','a')
        self.value['steps'][1]['inputs']['context']['source'] = source('step','object','a',['reviews'])
        result = self.run_cards()
        self.assertEqual(result['issues'], [], result)
        self.assertIn('cards_path_requires_trial', [i['code'] for i in result['warnings']])

    def test_bad_path_on_known_scalar_is_not_type_proof(self):
        self.value['steps'][1]['inputs']['context']['source']['path'] = ['invented']
        self.assert_blocked(self.value, 'workflow_skill_input_invalid')

    def test_multiple_distinct_upstream_merge_has_control_indegree(self):
        value = draft()
        c = card('c', source('collect','values'))
        c['inputs']['context']['encoding'] = 'json_text'
        c['collect_sources'] = [dict(key='first',source=source('step','text','a')), dict(key='second',source=source('step','text','b'))]
        value['steps'].append(c)
        value['output_fields'][0]['source'] = source('step','text','c')
        result = self.run_cards(value)
        self.assertEqual(result['issues'], [], result)
        merge = next(n for n in result['projection']['nodes'] if n['type'] == 'merge')
        upstream = {e['source'] for e in result['projection']['edges'] if e['target'] == merge['id']}
        self.assertEqual(upstream, {result['step_node_map'][sid]['container'] for sid in ['a','b']})
        self.assertEqual(merge['config']['mode'], 'wait_all')
        self.assertTrue(any(e['source']==result['step_node_map']['a']['container'] and e['target']==result['step_node_map']['b']['container'] for e in result['projection']['edges']))

    def test_collect_single_same_upstream_duplicate_key_and_each_refused(self):
        for sources in [[dict(key='x',source=source('step','text','a'))],
            [dict(key='x',source=source('step','text','a')),dict(key='y',source=source('step','text','a'))],
            [dict(key='x',source=source('step','text','a')),dict(key='x',source=source('step','text','b'))]]:
            value = draft()
            c = card('c',source('collect','values'));c['inputs']['context']['encoding']='json_text';c['collect_sources']=sources
            value['steps'].append(c)
            self.assert_blocked(value,'cards_collect_invalid')
        self.value['steps'][0]['inputs']['context']['source'] = source('collect','values')
        self.assert_blocked(self.value,'cards_collect_invalid')

    def test_missing_skill_handling_items_handoff_and_duplicate_identity(self):
        for key, replacement, code in [('skill_ref',None,'cards_skill_missing'),('handling',None,'cards_handling_missing'),('handoff',[],'cards_handoff_missing')]:
            value = draft();value['steps'][0][key]=replacement
            self.assert_blocked(value,code)
        value = draft();value['steps'][1]['step_id']='a'
        self.assert_blocked(value,'cards_identity_invalid')

    def test_required_unknown_and_unsupported_child_inputs(self):
        self.value['steps'][0]['inputs'] = {}
        self.assert_blocked(self.value,'workflow_skill_input_invalid')
        self.value['steps'][0]['inputs'] = {'invented':dict(source=source(),encoding='native')}
        self.assert_blocked(self.value,'workflow_skill_input_invalid')
        def unsupported(_conn=None, **kwargs):
            c=contract(**kwargs);c['input_fields'][0]['type']=None;return c
        self.reader.side_effect=unsupported
        self.value=draft()
        self.assert_blocked(self.value,'cards_contract_unsupported')

    def test_refused_contract_never_leaks_private_reason(self):
        self.reader.return_value = dict(callable=False,reason_code='secret /host/private')
        self.reader.side_effect = None
        result = self.assert_blocked(self.value,'workflow_skill_unavailable')
        self.assertNotIn('secret',str(result))

    def test_output_default_and_exact_one_primary(self):
        self.value['output_fields']=[]
        result = self.run_cards()
        self.assertEqual(result['issues'], [], result)
        final = result['projection']['nodes'][-1]['config']['fields'][0]
        self.assertEqual(final['value_ref']['node_id'],result['step_node_map']['b']['container'])
        self.value=draft();self.value['output_fields'][0]['primary']=False
        self.assert_blocked(self.value,'workflow_output_missing')
        self.value['output_fields']=[draft()['output_fields'][0], {**draft()['output_fields'][0], 'key':'second'}]
        self.assert_blocked(self.value,'workflow_output_missing')

    def test_handoff_cannot_invent_public_port_or_other_step(self):
        for src in [source('step','invented','a'), source('step','text','b'), source()]:
            self.value=draft();self.value['steps'][0]['handoff'][0]['source']=src
            self.assert_blocked(self.value,'cards_handoff_missing')

    def test_all_cannot_silently_drop_items_source(self):
        self.value['steps'][0]['items_source']=source()
        self.assert_blocked(self.value,'cards_items_source_invalid')

    def test_graph_limits_include_helpers_and_status_fields(self):
        self.value['steps']=[card('s'+str(i)) for i in range(19)]
        self.assert_blocked(self.value,'cards_graph_limit')
        value=self.each()
        value['output_fields']=[{**value['output_fields'][0],'key':'o'+str(i),'primary':i==0} for i in range(20)]
        self.assert_blocked(value,'cards_graph_limit')

    def test_forbidden_body_and_forged_graph_manifest_map_hash_are_dto_errors(self):
        for key in ['body','workflow_definition','frozen_dependencies','step_node_map','execution_definition_hash']:
            value=draft();value[key]={}
            self.assert_blocked(value,'cards_dto_invalid')
        value=draft();value['steps'][0]['body']={'nodes':[{'type':'iteration'}]}
        self.assert_blocked(value,'cards_dto_invalid')

    def test_dto_is_closed_bounded_and_does_not_coerce_boolean_paths(self):
        for mutate in [lambda v:v.update(form_revision=True), lambda v:v['steps'][0]['inputs']['context']['source'].update(path=[True]),
            lambda v:v['steps'][0]['skill_ref'].update(skill_version_id=' x '), lambda v:v['steps'][0]['inputs']['context'].update(encoding='magic'),
            lambda v:v['steps'][0].update(step_id='node/path')]:
            value=draft();mutate(value);self.assert_blocked(value,'cards_dto_invalid')

    def test_platform_error_maps_body_and_input_to_step_without_host_message(self):
        result=self.run_cards(self.each());m=result['step_node_map']
        issue=cards.map_workflow_card_issue(dict(code='workflow_skill_input_invalid',message='/private/secret',node_id=m['a']['skill'],field='input_mapping.context'),m)
        self.assertEqual(issue,dict(code='workflow_skill_input_invalid',step_id='a',field='inputs.context',source='platform',params={}))
        self.assertNotIn('secret',str(issue))

    def test_catalog_gate_remains_blocking_after_structural_success(self):
        with patch.object(v2,'build_workflow_v2_skill_catalog',return_value=[]):
            self.assert_blocked(self.value,'resource_access_denied')

    def test_known_file_list_index_remains_file_for_explicit_read(self):
        self.value['start_fields'][0]['type']='list<file>'
        self.value['steps'][0]['inputs']['context'].update(source=source('start','question',path=[0]),transform='read_file_text')
        result=self.run_cards()
        self.assertEqual(result['issues'],[],result)
        self.assertEqual(result['warnings'],[])
        ex=next(n for n in result['projection']['nodes'] if n['type']=='document_extract')
        self.assertEqual(ex['config']['input_mode'],'single')

    def test_unconsumed_handoff_path_cannot_walk_known_scalar(self):
        self.value['steps'][0]['handoff'].append(dict(key='invalid',label='无效字段',source=source('step','text','a',['field'])))
        self.assert_blocked(self.value,'workflow_skill_input_invalid')

    def test_iteration_execution_budget_is_existing_platform_limit(self):
        value=self.each()
        value['steps']=[{**deepcopy(value['steps'][0]),'step_id':sid,'skill_ref':dict(skill_id='child_'+sid,skill_version_id='version_'+sid),
            'handoff':[dict(key='result',label='交付结果',source=source('step','object',sid))]} for sid in 'abcdef']
        value['output_fields'][0]['source']=source('step','items','f')
        self.assert_blocked(value,'cards_graph_limit')
