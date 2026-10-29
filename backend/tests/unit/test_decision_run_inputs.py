"""Decision user fields use the existing schema and the host's exact binding keys."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase

from app.schemas.authoring_form import AuthoringFormInput, DecisionConfirmation
from app.services import decision_rules_lifecycle as lifecycle
from app.services.decision_input_fields import merge_schema
from app.services.decision_rules import rules_hash
from app.services.decision_runtime_service import DecisionSession
from tests.unit.test_decision_rules import load
from tests.unit.test_decision_runtime import version_at


class DecisionRunInputs(TestCase):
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
            self.assertEqual((field['label'], field['description']), (node['label'], node['instruction']))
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
