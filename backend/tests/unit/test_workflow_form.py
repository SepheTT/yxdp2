"""Shared mode backward compatibility and complete generated-subset recognition."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from pydantic import ValidationError
from app.schemas.authoring_form import parse_form, CreateAuthoringFormRequest
from app.services import workflow_cards_service as cards
from tests.unit import test_workflow_cards as fixtures


class WorkflowFormUnit(unittest.TestCase):
    def setUp(self):
        fixtures.CompilerTests.setUp(self)

    def project(self, value=None, mutate=None, without_sidecar=False):
        value = value or fixtures.draft()
        built = cards.assemble_workflow_cards(None, value, user_id='u')
        self.assertEqual(built['issues'], [], built)
        definition = deepcopy(built['projection'])
        if mutate:
            mutate(definition)
        sidecar = dict(cards=value, step_node_map=built['step_node_map'], execution_definition_hash=built['execution_definition_hash'])
        return cards.project_workflow_cards(None, definition, None if without_sidecar else sidecar, user_id='u'), definition

    def test_legacy_ability_and_union_forbid_server_fields(self):
        self.assertEqual(parse_form(dict(name='旧能力')).mode, 'ability')
        form = parse_form(dict(mode='workflow', name='流程', cards=fixtures.draft()))
        self.assertEqual(form.mode, 'workflow')
        for extra in ('step_node_map', 'graph', 'generation_json', 'workflow_return_contexts'):
            with self.assertRaises(ValidationError):
                parse_form(dict(mode='workflow', cards=fixtures.draft(), **{extra: {}}))
        with self.assertRaises(ValidationError):
            parse_form(dict(mode='ability', cards=fixtures.draft()))
        value = fixtures.draft(); value['steps'][0]['description'] = '\x00'
        with self.assertRaises(ValidationError):
            parse_form(dict(mode='workflow', cards=value))

    def test_roundtrip_original_labels_versions_output_and_position(self):
        def move(graph):
            graph['nodes'][1]['position'] = dict(x=400, y=300)
        result, graph = self.project(mutate=move)
        self.assertTrue(result['reversible'], result)
        self.assertEqual(result['cards'], parse_form(dict(mode='workflow', cards=fixtures.draft())).cards.model_dump())
        self.assertEqual(graph['nodes'][1]['position']['x'], 400)

    def test_live_graph_pin_description_start_and_output_own_projection(self):
        def edit(graph):
            graph['nodes'][1]['config']['skill_version_id'] = 'upgraded_a'
            graph['nodes'][1]['label'] = '画布改名'
            graph['nodes'][0]['config']['fields'][0]['label'] = '新输入'
            graph['nodes'][-1]['config']['fields'][0]['label'] = '新交付'
        result, _ = self.project(mutate=edit)
        self.assertTrue(result['reversible'], result)
        self.assertEqual(result['cards']['steps'][0]['skill_ref']['skill_version_id'], 'upgraded_a')
        self.assertEqual(result['cards']['steps'][0]['description'], '画布改名')
        self.assertEqual(result['cards']['output_fields'][0]['label'], '新交付')
        self.assertEqual(result['cards']['start_fields'][0]['label'], '新输入')

    def test_all_each_extract_merge_and_default_output_roundtrip(self):
        value = fixtures.draft()
        value['start_fields'].append(dict(key='files', label='文件', type='list<file>', required=True))
        value['steps'][0].update(handling='each', items_source=fixtures.source('start', 'files'))
        value['steps'][0]['inputs']['context'].update(source=fixtures.source('iteration', 'item'), transform='read_file_text')
        value['steps'][0]['handoff'][0]['source'] = fixtures.source('step', 'object', 'a')
        value['steps'][1]['inputs']['context'].update(source=fixtures.source('step', 'items', 'a'), encoding='json_text')
        self.assertTrue(self.project(value)[0]['reversible'])
        self.assertTrue(self.project(value, without_sidecar=True)[0]['reversible'])
        value = fixtures.draft()
        value['start_fields'] = [dict(key='question', label='文件', type='file', required=True)]
        value['steps'][0]['inputs']['context']['transform'] = 'read_file_text'
        self.assertTrue(self.project(value)[0]['reversible'])
        self.assertTrue(self.project(value, without_sidecar=True)[0]['reversible'])
        value = fixtures.draft()
        last = fixtures.card('c', fixtures.source('collect', 'values'))
        last['inputs']['context']['encoding'] = 'json_text'
        last['collect_sources'] = [dict(key=s, source=fixtures.source('step', 'text', s)) for s in 'ab']
        value['steps'].append(last);value['output_fields'] = []
        self.assertTrue(self.project(value)[0]['reversible'])
        self.assertTrue(self.project(value, without_sidecar=True)[0]['reversible'])

    def test_full_coverage_rejects_extra_node_edge_config_or_policy_without_loss(self):
        mutations = [lambda g: g['nodes'][1]['config'].update(extra='lost'),
                     lambda g: g['nodes'][1]['error_policy'].update(max_attempts=2),
                     lambda g: g['nodes'].append(deepcopy(g['nodes'][1])),
                     lambda g: g['edges'].pop(),
                     lambda g: g['nodes'][1].update(type='condition')]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                result, graph = self.project(mutate=mutate)
                self.assertFalse(result['reversible'])
                self.assertIn('画布', result['message'])
                self.assertNotIn('cards', result)

    def test_without_sidecar_recognizes_complete_subset_and_preserves_original_ids(self):
        built = cards.assemble_workflow_cards(None, fixtures.draft(), user_id='u')
        result = cards.project_workflow_cards(None, built['projection'], None, user_id='u')
        self.assertTrue(result['reversible'], result)
        graph = built['projection']
        rename = {n['id']: 'legacy_' + str(i) for i, n in enumerate(graph['nodes'])}
        def rewrite(obj):
            if isinstance(obj, dict):
                for key in ('id', 'node_id', 'source', 'target'):
                    if isinstance(obj.get(key), str) and obj[key] in rename: obj[key] = rename[obj[key]]
                for val in obj.values(): rewrite(val)
            elif isinstance(obj, list):
                for val in obj: rewrite(val)
        rewrite(graph)
        result = cards.project_workflow_cards(None, graph, None, user_id='u')
        self.assertTrue(result['reversible'], result)
        self.assertEqual({m['skill'] for m in result['step_node_map'].values()}, {'legacy_1', 'legacy_2'})

    def test_valid_reorder_and_each_all_change_roundtrip(self):
        value = fixtures.draft()
        value['steps'][1]['inputs']['context']['source'] = fixtures.source()
        built = cards.assemble_workflow_cards(None, value, user_id='u')
        swapped = deepcopy(value);swapped['steps'].reverse()
        graph = cards.assemble_workflow_cards(None, swapped, user_id='u')['projection']
        result = cards.project_workflow_cards(None, graph, dict(cards=value, step_node_map=built['step_node_map']), user_id='u')
        self.assertTrue(result['reversible'], result)
        self.assertEqual([s['step_id'] for s in result['cards']['steps']], ['b', 'a'])
        old = fixtures.draft()
        changed = deepcopy(old);changed['start_fields'].append(dict(key='questions',label='材料列表',type='list<file>',required=True))
        changed['steps'][0].update(handling='each',items_source=fixtures.source('start','questions'))
        changed['steps'][0]['inputs']['context'].update(source=fixtures.source('iteration','item'),transform='read_file_text')
        changed['steps'][1]['inputs']['context'].update(source=fixtures.source('step','items','a'),encoding='json_text')
        graph = cards.assemble_workflow_cards(None, changed, user_id='u')['projection']
        result = cards.project_workflow_cards(None, graph, dict(cards=old), user_id='u')
        self.assertTrue(result['reversible'], result)
        self.assertEqual(result['cards']['steps'][0]['handling'], 'each')
