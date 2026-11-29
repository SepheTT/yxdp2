from tests.support.retired_check_items_fixture import table_check_declaration
"""Scoped authoring contracts using synthetic requirements and offline owners."""
from copy import deepcopy
import json
import unittest
from unittest.mock import MagicMock, patch

from app.schemas.general_authoring import OrganizedTableCheck, ResultContract, SkillDraftSpec
from app.schemas.authoring_form import AuthoringFormInput, PrepareAuthoringFormRequest
from app.services import skill_brief as brief
from app.services import authoring_form_compile_service as compile
from app.services import general_authoring_session_service as sessions
from app.services.general_authoring_service import _draft_skill_config
from app.services.authoring_form_assembler import assemble_form_candidate


def check(number=1, **extra):
    return dict(check_id=f'check_{number}', label=f'检查{number}', instruction='核对名称', source_quote='核对名称', **extra)


def catalog():
    return dict(catalog_revision='catalog1', entries=[dict(id='input.' + typ, version=1, selectable=True,
        bindings=[dict(id='bind.text', availability={'available': True}, selectable_as=['input_schema.fields'])]) for typ in ('text', 'file')],
        templates=[], nodes=[dict(type=k, selectable=True) for k in ('start_input', 'table_prepare', 'iteration', 'skill', 'table_review_result', 'output')], operations={'connections': []})


class AuthoringCheckScopeTests(unittest.TestCase):
    def setUp(self):
        flag = patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': '1'})
        flag.start()
        self.addCleanup(flag.stop)

    def contract(self, checks=None):
        return brief.check_runner_declaration(checks or [check()], source_text='核对名称')

    def candidate(self):
        return assemble_form_candidate(AuthoringFormInput(name='名称', purpose='用途', input='文字', output='结果',
            checks='核对名称', processing='table'), checks=[check()], bundle_files=[dict(path='README.md', content='说明')], resources=[])

    def test_optional_defaults(self):
        value = OrganizedTableCheck(label='检查一', instruction='核对名称', source_quote='核对名称')
        self.assertEqual((value.scope_text, value.scope_mode, value.tools), ('每组', 'group', []))
        self.assertNotIn('scope_text', value.model_dump())
        contract = self.contract()
        self.assertEqual(contract['scopes'], [dict(scope_id='scope_1', text='每组', mode='group', requires=None)])
        self.assertEqual(contract['checks'][0]['tools'], [])

    def test_equal_scope_words_merge_after_whitespace(self):
        contract = self.contract([check(scope_text='每 个条目', scope_mode='each'),
                                  check(2, scope_text='每个条目', scope_mode='each')])
        self.assertEqual(len(contract['scopes']), 1)
        self.assertEqual(contract['checks'][0]['scope_id'], contract['checks'][1]['scope_id'])

    def test_default_dependency_one_each_but_not_two(self):
        rows = [check(scope_text='范围一', scope_mode='each'), check(2)]
        self.assertEqual(self.contract(rows)['scopes'][1]['requires'], 'scope_1')
        rows.append(check(3, scope_text='范围二', scope_mode='each'))
        self.assertIsNone(self.contract(rows)['scopes'][1]['requires'])
        rows[1]['scope_text'] = '含范围二的组'
        rows[2]['scope_text'] = '每个范围二'
        self.assertEqual(self.contract(rows)['scopes'][1]['requires'], 'scope_3')

    def test_source_quote_must_be_literal(self):
        with self.assertRaises(ValueError):
            self.contract([dict(check(), source_quote='别的原文')])

    def test_contract_scopes_tools_and_bindings_are_closed(self):
        from app.services.check_runner.contract import validate_contract, validate_tool_bindings
        from app.services.check_runner.tools import REGISTRY
        valid = self.contract()
        for mutate in (lambda c: c['checks'][0].update(scope_id='missing'),
                       lambda c: c['checks'][0].update(tools=['unknown']),
                       lambda c: c['scopes'][0].update(requires='scope_1'),
                       lambda c: c['scopes'][0].update(mode='bad')):
            bad = deepcopy(valid); mutate(bad)
            with self.assertRaises(ValueError): validate_contract(bad)
        for name, tool in REGISTRY.items():
            self.assertEqual(validate_tool_bindings({name: {tool.inputs[0][0]: '名称'}}), {name: {tool.inputs[0][0]: '名称'}})
            with self.assertRaises(ValueError): validate_tool_bindings({name: {'unknown': '名称'}})
        with self.assertRaises(ValueError): validate_tool_bindings({'unknown': {}})

    def test_marker_is_exact_and_old_contract_remains_strict(self):
        contract = self.contract()
        with self.assertRaises(ValueError): ResultContract.model_validate(contract)
        ResultContract.model_validate(contract, context={'check_runner': {'version': 1}})
        for marker in (None, {'version': True}, {'version': 2}, {'version': 1, 'extra': 1}):
            with self.assertRaises(ValueError): ResultContract.model_validate(contract, context={'check_runner': marker})
        old = table_check_declaration([check()])
        ResultContract.model_validate(old)
        for field, value in [('scope_id', 'scope_1'), ('tools', []), ('no_concern_requires_basis', True)]:
            bad = deepcopy(old); bad['checks'][0][field] = value
            with self.assertRaises(ValueError): ResultContract.model_validate(bad)

    def test_candidate_contract_config_and_publish_declaration(self):
        from app.services.check_runner.contract import declaration
        candidate = self.candidate()
        spec = candidate['skill_spec']
        SkillDraftSpec.model_validate(spec)
        self.assertEqual(spec['check_runner'], {'version': 1})
        config = _draft_skill_config(candidate)
        self.assertEqual(config['check_runner'], {'version': 1})
        version = dict(skill_config=config, output_schema=spec['output_schema'], input_schema=spec['input_schema'],
                       runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', evidence_required=True)
        self.assertEqual(declaration(version)['schema_version'], 'check_runner/v1')
        for change in ({'skill_config': {}}, {'runtime_mode': 'default'}, {'evidence_required': False}):
            with self.assertRaises(ValueError): declaration(dict(version, **change))
        bad = deepcopy(spec); bad.pop('check_runner')
        with self.assertRaises(ValueError): SkillDraftSpec.model_validate(bad)

    def test_other_processing_has_no_marker(self):
        candidate = assemble_form_candidate(AuthoringFormInput(name='名称', purpose='用途', output='结果', processing='material'),
            checks=[], bundle_files=[dict(path='README.md', content='说明')], resources=[])
        self.assertNotIn('check_runner', candidate['skill_spec'])
        self.assertNotIn('check_runner', _draft_skill_config(candidate))

    def test_encounter_has_no_runner_marker(self):
        candidate = assemble_form_candidate(AuthoringFormInput(name='名称', purpose='用途', input='文字', output='结果',
            processing='encounter', record_variant='general_record_check'), checks=[],
            bundle_files=[dict(path='README.md', content='说明')], resources=[])
        self.assertNotIn('check_runner', candidate['skill_spec'])
        self.assertNotIn('check_runner', _draft_skill_config(candidate))

    def test_baseline_projection_and_revision_keep_exact_new_contract(self):
        from app.services import general_authoring_service as owner
        candidate = self.candidate()
        contract = candidate['skill_spec']['output_schema']['result_contract']
        self.assertEqual(sessions._projected_result_contract(contract, check_runner={'version': 1})['scopes'], contract['scopes'])
        self.assertNotEqual(sessions._projected_result_contract(contract)['kind'], 'check_runner_report')
        draft = dict(candidate, draft_id='draft', request_id='request')
        with patch.object(owner, 'fetch_one', return_value=dict(authoring_meta_json={'table_batch_intent': {'draft_id': 'old'}})), \
             patch.object(owner, '_stage_deep_agent_package', return_value=('package', 'root')), \
             patch('app.services.skill_service.create_skill_version', return_value='new_version') as create, \
             patch('app.services.skill_service._run_deep_agent_preflight', return_value=('ready', None)):
            result = owner._revise_deep_agent_skill(MagicMock(), draft=draft,
                base=dict(skill_id='skill', version_id='old_version'), user_id='author', is_admin=False)
        self.assertEqual(result['version_id'], 'new_version')
        payload = create.call_args.args[2]
        self.assertEqual(payload['authoring_meta']['table_batch_intent'], {'draft_id': 'draft_table', 'base_version_id': 'old_version'})  # revision keeps its base so publish versions the same batch workflow
        self.assertEqual(payload['skill_config']['check_runner'], {'version': 1})

    def test_dependency_cancellation_and_tools_survive_reconstruction(self):
        from app.services.check_runner.tools import names
        rows, first = brief.scoped_table_checks([check(scope_text='范围一', scope_mode='each'), check(2, tools=[names()[0]])])
        self.assertEqual(first['scopes'][1]['requires'], 'scope_1')
        rows[1]['requires'] = None
        saved, second = brief.scoped_table_checks(json.loads(json.dumps(rows)))
        self.assertIsNone(second['scopes'][1]['requires'])
        self.assertEqual(second['checks'][1]['tools'], [names()[0]])
        self.assertEqual(brief.check_runner_declaration(saved), second)

    def test_real_deterministic_checks_and_legacy_choice(self):
        form = AuthoringFormInput(name='名称', purpose='用途', input='文字', output='结果', checks='核对名称', processing='table')
        errors, _, frozen, candidate = compile.deterministic_form_checks(form, catalog(), [], bundle=[], asset_errors=[], checks=[check()])
        self.assertEqual(errors, [])
        self.assertEqual(brief.choice_errors(frozen, candidate), [])
        tampered = deepcopy(candidate); tampered['skill_spec']['output_schema']['result_contract']['scopes'][0]['text'] = '其他'
        self.assertIn('brief_check_items_changed', brief.choice_errors(frozen, tampered))
        # A revision keeps its own compiled form: the item ledger of the same checks stays connected,
        # a text contract does not.
        items = deepcopy(candidate); items['skill_spec'].pop('check_runner')
        items['skill_spec']['output_schema']['result_contract'] = table_check_declaration([check()])
        self.assertEqual(brief.choice_errors(frozen, items), [])
        text = deepcopy(items); text['skill_spec']['output_schema']['result_contract'] = dict(kind='text', description='结果')
        self.assertIn('brief_result_not_connected', brief.choice_errors(frozen, text))

    def test_organizer_uses_registry_and_rejects_fabricated_quote(self):
        from app.services.check_runner.tools import REGISTRY
        model = MagicMock()
        model.call_structured_exact.return_value = ({'turn_type': 'checks', 'checks': [check()]}, {})
        with patch.object(sessions, '_assert_route_stable'):
            rows = sessions.organize_checks(None, {'session_id': 'session'}, raw='核对名称', user_id='author', llm_client=model)
        self.assertEqual(rows[0]['scope_mode'], 'group')
        context = model.call_structured_exact.call_args.kwargs['context']
        self.assertEqual(context['platform_modules'], [{'name': n, 'purpose': t.purpose} for n, t in REGISTRY.items()])
        model.call_structured_exact.return_value[0]['checks'][0]['source_quote'] = '别的原文'
        with patch.object(sessions, '_assert_route_stable'), self.assertRaises(sessions.AuthoringError):
            sessions.organize_checks(None, {'session_id': 'session'}, raw='核对名称', user_id='author', llm_client=model)

    def test_scope_overrides_persist_hash_and_readback(self):
        form = AuthoringFormInput(name='名称', purpose='用途', input='文字', output='结果', checks='核对名称', processing='table')
        row = dict(revision=0, state='editing', form_json=form.model_dump(), generation_json={'generations': []})
        def persist(conn, *, generation, **kwargs):
            row['generation_json']['generations'] = [json.loads(json.dumps(generation))]
        with patch.object(compile.forms, '_owned', return_value=row), patch.object(compile, 'fetch_one', return_value=row), \
             patch.object(compile.forms, 'workflow_child_form', return_value=True), \
             patch.object(compile.forms, 'validate_file_references'), patch.object(compile.sessions, '_brief_catalog', return_value=catalog()), \
             patch.object(compile, '_persist', side_effect=persist), patch.object(compile.apply_owner, '_resolve_resources', return_value=[]), \
             patch.object(compile, 'read_assets', return_value=([], [], [])), patch.object(compile.sessions, '_resolve_route'), \
             patch.object(compile.sessions, 'route_provenance', return_value={}), patch.object(compile.sessions, 'organize_checks', return_value=[check()]), \
             patch.object(compile, 'freeze_form_assets', return_value=({}, {}, [])):
            conn = MagicMock()
            first = compile.prepare_form(conn, form_draft_id='form', expected_revision=0, user_id='author')
            request = PrepareAuthoringFormRequest(expected_revision=0, scope_overrides={'check_1': dict(scope_text='每个条目', scope_mode='each', requires=None, tools=[])})
            second = compile.prepare_form(conn, form_draft_id='form', user_id='author', **request.model_dump())
            self.assertNotEqual(first['checks_review_hash'], second['checks_review_hash'])
            self.assertNotEqual(first['prepared_hash'], second['prepared_hash'])
            self.assertEqual(compile.project_generation(compile._generation(row, 0)), second)
            self.assertEqual(second['checks'][0]['scope_mode'], 'each')
            with self.assertRaisesRegex(ValueError, 'form_review_required'):
                compile.generate_form(conn, form_draft_id='form', expected_revision=0, prepared_hash=first['prepared_hash'],
                    checks_review_hash=first['checks_review_hash'], user_id='author')


if __name__ == '__main__':
    unittest.main()


class AuthoringCheckScopeFlagOffTests(unittest.TestCase):
    """Without the checker opt-in, scoped checks compile to the item ledger; scope words stay in the rules."""

    def setUp(self):
        flag = patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': '0'})
        flag.start()
        self.addCleanup(flag.stop)

    def test_assembler_compiles_scoped_checks_to_item_ledger_without_marker(self):
        scoped, _ = brief.scoped_table_checks([check(scope_text='每个条目', scope_mode='each', tools=['drug_interaction_db'])],
                                              source_text='核对名称')
        candidate = assemble_form_candidate(AuthoringFormInput(name='名称', purpose='用途', input='文字', output='结果',
            checks='核对名称', processing='table'), checks=scoped, bundle_files=[dict(path='README.md', content='说明')], resources=[])
        spec = candidate['skill_spec']
        self.assertNotIn('check_runner', spec)
        contract = spec['output_schema']['result_contract']
        self.assertEqual((contract['kind'], contract['schema_version']), ('table_review_report', 'check_items/v1'))
        self.assertTrue(all('scope_id' not in c and 'tools' not in c for c in contract['checks']))
