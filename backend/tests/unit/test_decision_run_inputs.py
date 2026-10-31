"""Decision user fields use the existing schema and the host's exact binding keys."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from tempfile import TemporaryDirectory
from unittest import TestCase

from app.schemas.authoring_form import AuthoringFormInput, DecisionConfirmation
from app.schemas.general_authoring import AuthoringInputSchema
from app.services import decision_rules_lifecycle as lifecycle
from app.services.decision_input_fields import merge_schema
from app.services.decision_rules import rules_hash
from app.services.decision_runtime_service import DecisionSession, attach_decision, fact_snapshot, recompute_example
from tests.unit.test_decision_rules import load, text_rule
from tests.unit.test_decision_runtime import version_at


class DecisionRunInputs(TestCase):
    def test_chinese_text_schema_save_refresh_snapshot_and_replay(self):
        rules = text_rule()
        rules['inputs'][0].update(binding='request.indication', group='评价背景', ui_section='evaluation')
        rules['inputs'] += [dict(id='flag', label='是否存在', instruction='选择', type='boolean', source='user_field'),
                            dict(id='cost', label='比较金额', instruction='同周期', type='number',
                                 source='user_field', ui_section='costs')]
        text = '  原发性高胆固醇血症\n（高危；联合治疗）  '
        inputs = dict(general_input={'request.indication': text, 'flag': False, 'cost': 0})
        with TemporaryDirectory() as root:
            version = version_at(root, rule=rules)
            schema = lifecycle.compile_input_schema(version, {})
            field = schema['fields'][0]
            self.assertEqual((field['type'], field['maxLength'], field['ui_section']), ('text', 500, 'evaluation'))
            self.assertEqual(schema['fields'][-1]['ui_section'], 'costs')
            # Trial-version generation validates the merged form with the authoring field model.
            checked = AuthoringInputSchema.model_validate(schema).model_dump()['fields']
            self.assertEqual([(f.get('maxLength'), f.get('ui_section')) for f in checked],
                             [(f.get('maxLength'), f.get('ui_section')) for f in schema['fields']])
            saved = json.loads(json.dumps(inputs, ensure_ascii=False))
            first = DecisionSession(version, run_id='first', run_inputs=saved)
            # Persisted request and host input are not aliases of caller-owned data.
            saved['general_input']['request.indication'] = 'changed'
            refreshed = DecisionSession(version, run_id='refresh', run_inputs=json.loads(json.dumps(inputs)))
            result = attach_decision({}, first)['output_object']['decision']
            self.assertEqual(result['accepted_facts'], refreshed.calculate()['accepted_facts'])
            self.assertEqual(result['accepted_facts']['indication']['value'], text)
            self.assertIs(result['accepted_facts']['flag']['value'], False)
            self.assertEqual(result['accepted_facts']['cost']['value'], 0)
            snapshot = json.loads(json.dumps(fact_snapshot(result), ensure_ascii=False))
            replay = recompute_example(snapshot, rules)
            self.assertEqual(replay['status'], 'recomputed')
            self.assertEqual(snapshot['inputs']['indication']['value'], text)
            self.assertEqual(next(t['result'] for t in replay['result']['trace']
                                  if t['step'] == 'input' and t['id'] == 'indication'), text)
            for invalid, expected in [('', 'incomplete'), (' \t\n\u3000', 'incomplete'),
                                      ('中' * 501, 'unreadable'), (True, 'unreadable'), (0, 'unreadable')]:
                refreshed.run_inputs['general_input']['request.indication'] = invalid
                calculated = refreshed.calculate()
                self.assertEqual(calculated['accepted_facts']['indication']['status'], expected)
                self.assertFalse(calculated['checks']['filled']['hit'])

    def test_old_boolean_package_stays_readable_but_cannot_supply_new_text_facts(self):
        rules = text_rule()
        old = deepcopy(rules); old['inputs'][0]['type'] = 'boolean'
        with TemporaryDirectory() as root:
            session = DecisionSession(version_at(root, rule=old), run_id='old', run_inputs=dict(indication=True))
            result = attach_decision({}, session)['output_object']['decision']
            self.assertIs(result['accepted_facts']['indication']['value'], True)
            snapshot = fact_snapshot(result)
            self.assertEqual(recompute_example(snapshot, old)['status'], 'recomputed')
            self.assertEqual(recompute_example(snapshot, rules)['status'], 'needs_trial')
            new = DecisionSession(version_at(root, rule=rules), run_id='new', run_inputs=dict(indication=True))
            self.assertEqual(new.calculate()['accepted_facts']['indication']['status'], 'unreadable')
            new.run_inputs = dict(indication='明确适应证')
            snapshot = fact_snapshot(attach_decision({}, new)['output_object']['decision'])
            rules['inputs'][0]['max_length'] = 100
            self.assertEqual(recompute_example(snapshot, rules)['status'], 'needs_trial')

    def setUp(self):
        self.rules = load('a_drug_selection')
        self.rules['inputs'][-1].update(source='user_field', binding='request.purpose', evidence='user_value')
        self.rules['inputs'] += [
            dict(id='flag', label='是否存在', instruction='明确选择是或否', type='boolean', source='user_field'),
            dict(id='cost', label='费用', instruction='填写实际费用', type='number', source='user_field'),
            dict(id='when', label='发生时间', instruction='填写发生时刻', type='datetime', source='user_field', meaning='发生时刻', precision='minute'),
        ]
        self.form = AuthoringFormInput(decision=self.rules)
        self.form.decision_chapter_reviews = {c['id']: c['content_hash'] for c in lifecycle.chapters(self.form)}
        self.form.decision_confirmation = DecisionConfirmation(rules_hash=rules_hash(self.rules),
            questions_hash=lifecycle.questions_hash([]), confirmed_by='test', confirmed_at='now')

    def test_compile_merge_recompile_remove_and_preserved_version(self):
        spec = dict(input_schema=dict(source='prompt_editor', fields=[dict(key='input', type='textarea')]), bundle_files=[], output_schema={})
        lifecycle.compile_rules(self.form, spec)
        fields = spec['input_schema']['fields']
        self.assertEqual([f['key'] for f in fields], ['input', 'request.purpose', 'flag', 'cost', 'when'])
        purpose, flag, cost, when = fields[1:]
        self.assertEqual(purpose['options'], [dict(value=o['id'], label=o['label']) for o in self.rules['inputs'][-4]['options']])
        self.assertEqual(flag['options'], [dict(value='true', label='是'), dict(value='false', label='否')])
        self.assertEqual((cost['type'], when['type']), ('number', 'date'))
        for field, node in zip(fields[1:], [self.rules['inputs'][-4], *self.rules['inputs'][-3:]]):
            self.assertFalse(field['required'])
            self.assertNotIn('defaultValue', field)
            # The model instruction never reaches the person filling the form.
            self.assertEqual((field['label'], field['description']), (node['label'], node.get('help') or ''))
        original = deepcopy(spec)
        lifecycle.compile_rules(self.form, spec)
        self.assertEqual(spec, original)
        kept = lifecycle.with_rule_declaration(dict(output_schema={}, skill_config={}), spec['output_schema'], spec['input_schema'])
        self.assertEqual(kept['input_schema'], spec['input_schema'])
        lifecycle.compile_rules(AuthoringFormInput(), spec)
        self.assertEqual(spec['input_schema']['fields'], [dict(key='input', type='textarea')])

    def test_form_values_roundtrip_binding_nested_flat_false_zero_and_missing(self):
        with TemporaryDirectory() as root:
            version = version_at(root, rule=self.rules)
            schema = lifecycle.compile_input_schema(version, dict(fields=[dict(key='input', type='textarea')]))
            self.assertEqual(schema, merge_schema(dict(fields=[dict(key='input', type='textarea')]), lifecycle.data(self.rules)))
            values = {'request.purpose': 'introduce', 'flag': 'false', 'cost': '0', 'when': '2026-10-30T09:15'}
            for wrapped in (values, dict(general_input=values), dict(general_input={**values, 'request': {'purpose': 'introduce'}})):
                session = DecisionSession(version, run_id='run', run_inputs=wrapped)
                for node in session.rules['inputs']:
                    if node['source'] == 'user_field':
                        field = next(f for f in schema['fields'] if f.get('decision_input') == node['id'])
                        expected = {'flag': False, 'cost': 0}.get(node['id'], values[field['key']])
                        self.assertEqual(session._binding(node), dict(status='value', value=expected, sources=[]))
            session = DecisionSession(version, run_id='run', run_inputs=dict(general_input=dict(request=dict(purpose='introduce'))))
            self.assertEqual(session._binding(session.rules['inputs'][-4])['value'], 'introduce')
            for blank in (None, '', '  '):
                session.run_inputs = dict(general_input=dict(flag=blank, cost=blank))
                for node in session.rules['inputs'][-3:-1]:
                    self.assertEqual(session._binding(node)['status'], 'incomplete')
            session.run_inputs = dict(general_input=None)
            self.assertEqual(session._binding(session.rules['inputs'][-2])['status'], 'incomplete')
            session.run_inputs = dict(general_input=dict(cost='9007199254740993'))
            self.assertEqual(session._binding(session.rules['inputs'][-2])['value'], 9007199254740993)
