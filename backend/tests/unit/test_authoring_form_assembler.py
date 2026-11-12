from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import yaml

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_assembler as assembler
from app.services import authoring_form_compile_service as compile
from app.services import general_authoring_session_service as sessions
from app.services.general_task_service import _build_system_prompt

FIXTURES = Path(__file__).parents[1] / 'fixtures' / 'authoring_form'


class FormAssemblerTests(unittest.TestCase):
    def test_record_focus_label_is_author_controlled_and_defaults_without_template_mutation(self):
        from app.services.material_blocks.templates import INPUT
        for variant in ('general_record_check', 'medication_review'):
            for name, expected in (('医保疑点', '医保疑点'), ('', '关注范围'), ('  ', '关注范围')):
                with self.subTest(variant=variant, name=name):
                    form = AuthoringFormInput(processing='encounter', record_variant=variant, name='核查',
                        purpose='核查', input='病历', output='报告', focus_scope_label=name)
                    candidate = assembler.assemble_form_candidate(form, checks=[],
                        bundle_files=[dict(path='README.md', content='说明')], resources=[])
                    focus = candidate['skill_spec']['input_schema']['fields'][1]
                    self.assertEqual(focus, dict(key='focus_scope', label=expected, type='textarea', required=False))
        self.assertEqual(INPUT['fields'][1]['label'], '关注范围')
        self.assertNotIn('focus_scope_label', AuthoringFormInput().model_dump())

    TABLE_CHECKS = [dict(check_id='check_1', label='核对一', instruction='按要点一核对', source_quote='要点一',
                         no_concern_basis_roles=['object_original']),
                    dict(check_id='check_2', label='核对二', instruction='按要点二核对', source_quote='要点二',
                         no_concern_basis_roles=['object_original', 'reference_original'])]

    def table_candidate(self, checks):
        form = AuthoringFormInput(name='表格能力', purpose='核对内容', input='表格输入', output='说明问题', processing='table',
                                  checks='\n'.join(c.get('source_quote', '') for c in checks) or '要点一\n要点二')
        return assembler.assemble_form_candidate(form, checks=checks, bundle_files=[dict(path='README.md', content='说明')], resources=[])

    def test_table_form_compiles_to_item_ledger_with_reference_tools_by_default(self):
        with patch.dict('os.environ'):
            os.environ.pop('CHECK_RUNNER_AUTHORING', None)
            spec = self.table_candidate(self.TABLE_CHECKS)['skill_spec']
        contract = spec['output_schema']['result_contract']
        self.assertNotIn('check_runner', spec)
        self.assertEqual((contract['kind'], contract['schema_version'], contract['object_collection']),
                         ('table_review_report', 'check_items/v1', 'table_objects'))
        self.assertEqual([c['no_concern_basis_roles'] for c in contract['checks']],
                         [['object_original'], ['object_original', 'reference_original']])
        self.assertEqual({tuple(c['assessed_basis_roles']) for c in contract['checks']}, {('object_original', 'reference_original')})
        self.assertLessEqual({'search_skill_kb', 'check_drug_interactions', 'read_drug_label'}, set(spec['tool_runtime_tools']))
        self.assertNotIn('read_skill_kb_section', spec['tool_runtime_tools'])  # supplied by the runtime
        with self.assertRaises(ValueError):
            self.table_candidate([])

    def test_a_material_skill_may_read_labels_and_interactions_too(self):
        # A discharge list or a prescription text needs the same generic reference data as a table row.
        form = AuthoringFormInput(name='用药教育', purpose='给出院带药写用药指导', input='出院带药清单', output='指导单',
                                  processing='material')
        spec = assembler.assemble_form_candidate(form, checks=[], bundle_files=[dict(path='README.md', content='说明')],
                                                 resources=[])['skill_spec']
        self.assertLessEqual({'search_skill_kb', 'check_drug_interactions', 'read_drug_label'}, set(spec['tool_runtime_tools']))

    def test_organizer_and_schema_preserve_required_reference_tools(self):
        from app.schemas.general_authoring import TableChecksOrganizeOutput, OrganizedTableCheck
        model = MagicMock()
        raw = dict(label='核对', instruction='核对相互作用', source_quote='核对相互作用',
            no_concern_requires_tools=['check_drug_interactions'])
        output = TableChecksOrganizeOutput(turn_type='checks', checks=[raw]).model_dump()
        model.call_structured_exact.return_value = (output, {})
        with patch.object(sessions, '_assert_route_stable', return_value=SimpleNamespace()):
            checks = sessions.organize_checks(None, dict(session_id='gas_quote'), raw='核对相互作用', user_id='u', llm_client=model)
        self.assertEqual(checks[0]['no_concern_requires_tools'], ['check_drug_interactions'])
        self.assertEqual(OrganizedTableCheck.model_validate(raw).model_dump()['no_concern_requires_tools'], ['check_drug_interactions'])
        context = model.call_structured_exact.call_args.kwargs['context']
        self.assertIn('no_concern_requires_tools', context['instruction'])
        spec = self.table_candidate(checks)['skill_spec']
        self.assertEqual(spec['output_schema']['result_contract']['checks'][0]['no_concern_requires_tools'], ['check_drug_interactions'])

    def test_checker_only_when_explicitly_enabled(self):
        checks = [dict(c, scope_text='每组', scope_mode='group', tools=[]) for c in self.TABLE_CHECKS]
        with patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': '1'}):
            spec = self.table_candidate(checks)['skill_spec']
        self.assertEqual(spec['check_runner'], {'version': 1})
        self.assertEqual(spec['output_schema']['result_contract']['kind'], 'check_runner_report')


    def test_three_golden_bodies_and_safe_yaml_are_exact(self):
        for path in sorted(FIXTURES.glob('golden-*.json')):
            with self.subTest(path=path.name):
                fixture = json.loads(path.read_text())
                form = AuthoringFormInput(**fixture['form'])
                self.assertEqual(assembler.assemble_body(form), fixture['body'])
                candidate = assembler.assemble_form_candidate(form, checks=[], bundle_files=[dict(path='README.md', content='说明')], resources=[])
                self.assertEqual(candidate['skill_spec']['system_prompt'], fixture['body'])
                self.assertEqual(candidate, assembler.assemble_form_candidate(form, checks=[], bundle_files=[dict(path='README.md', content='说明')], resources=[]))
                wrapped = assembler.serialize_form_skill_md(form.name, fixture['body'])
                _, header, body = wrapped.split('---\n', 2)
                self.assertEqual(yaml.safe_load(header)['name'], form.name)
                self.assertEqual(body[1:], fixture['body'])
                version = dict(logic_notes=fixture['body'], authoring_meta_json=json.dumps({'form_source': {'assembler_version': assembler.ASSEMBLER_VERSION}}))
                self.assertTrue(_build_system_prompt(version).startswith(fixture['body'] + '\n\n'))

    def test_blank_optional_sections_omit_headings_but_filled_bytes_are_unchanged(self):
        raw = '  步骤\r\n\r\n```\r\n x\r\n```\r\n '
        form = AuthoringFormInput(name='能力', purpose='用途', input='输入', output='输出',
                                  steps=raw, checks='', basis=' \r\n ', notes='\n\n')
        body = assembler.assemble_body(form)
        self.assertIn('## 处理步骤\n' + raw, body)
        for title in ('检查项和判断规则', '依据资料说明', '注意事项和举例'):
            self.assertNotIn('## ' + title, body)
        self.assertEqual(form.steps, raw)

    def test_paths_do_not_rename_or_accept_reserved_hidden_names(self):
        for name in ('../a', '/a', 'a/b', '.env', 'SKILL.md', 'config.yaml', 'secrets.txt', 'a\\b', ' a.md'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                assembler.safe_asset_path(name, 'reference')
        self.assertEqual(assembler.safe_asset_path('中文.md', 'reference'), 'references/中文.md')

    def test_quote_owner_only_sees_checks_and_rejects_ungrounded_output(self):
        model = MagicMock()
        model.call_structured_exact.return_value = ({'turn_type': 'checks', 'checks': [dict(label='检查', instruction='核对', source_quote='捏造')]}, {})
        session = dict(session_id='gas_quote', authoring_model_provenance={})
        with patch.object(sessions, '_assert_route_stable', return_value=SimpleNamespace()):
            with self.assertRaises(sessions.AuthoringError):
                sessions.organize_checks(None, session, raw='  核对年龄\r\n', user_id='u', llm_client=model)
        self.assertEqual(model.call_structured_exact.call_args.kwargs['context']['user_requirement'], '  核对年龄\r\n')
        model.chat_tools_exact.assert_not_called()

    def test_original_and_config_guard_cannot_be_replaced(self):
        form = AuthoringFormInput(name='能力', purpose='用途', input='输入', output='输出')
        candidate = assembler.assemble_form_candidate(form, checks=[], bundle_files=[dict(path='README.md', content='说明')], resources=[])
        session = {'form_source': dict(confirmed=True, candidate_hash=assembler.form_candidate_hash(candidate))}
        self.assertEqual(assembler.validate_form_source(session, candidate), [])
        for field, value in (('system_prompt', '改写'), ('execution_protocol', 'code_block_v1')):
            changed = deepcopy(candidate)
            changed['skill_spec'][field] = value
            self.assertEqual(assembler.validate_form_source(session, changed), ['form_source_changed'])
        session['form_source']['confirmed'] = False
        self.assertEqual(assembler.validate_form_source(session, candidate), ['form_review_required'])

    def test_fixed_rules_negation_quotes_and_unknown_inventory(self):
        catalog = {'operations': {'connections': []}}
        for text in ('不要自动发送邮件', '例如“自动发送邮件”', '文档说明：自动发送邮件', '自动发送邮件功能说明'):
            errors, _ = compile.operation_requirements(AuthoringFormInput(notes=text), catalog)
            self.assertEqual(errors, [])
        errors, _ = compile.operation_requirements(AuthoringFormInput(steps='自动发送报告到邮件'), catalog)
        self.assertEqual(errors[0]['code'], 'form_email_unavailable')
        self.assertIn('人工发送', errors[0]['message_template'])
        errors, notices = compile.operation_requirements(AuthoringFormInput(steps='自动发送邮件'), {})
        self.assertFalse(errors)
        self.assertTrue(notices)
        errors, _ = compile.operation_requirements(AuthoringFormInput(steps='自动从HIS获取病历'), catalog)
        self.assertEqual(errors[0]['code'], 'form_his_unavailable')

    def test_utf8_bytes_file_count_and_total_quotas_are_not_character_counts(self):
        from app.services.general_authoring_service import _validate_bundle_files
        with self.assertRaisesRegex(ValueError, 'bundle_file_too_large'):
            _validate_bundle_files([dict(path='references/large.md', content='中' * 90000)])
        with self.assertRaisesRegex(ValueError, 'bundle_too_large'):
            _validate_bundle_files([dict(path=f'references/{i}.md', content='x') for i in range(33)])
        with self.assertRaisesRegex(ValueError, 'bundle_too_large'):
            _validate_bundle_files([dict(path=f'references/{i}.md', content='x' * 262144) for i in range(5)])
        _validate_bundle_files([dict(path='references/boundary.md', content='x' * 262144)])

    def test_full_bytes_strict_decode_readme_collision_and_auto_readme(self):
        from app.schemas.authoring_form import FormAsset
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            text = root / 'text'
            text.write_bytes(b'  full\r\n\r\n end ')
            binary = root / 'binary'
            binary.write_bytes(b'\xff\xfe')
            form = AuthoringFormInput(input='输入\r\n ', output='输出 ', assets=[FormAsset(file_id='text', role='readme')])
            rows = {'text': dict(original_name='说明.md', lifecycle_status='active'), 'binary': dict(original_name='template.bin', lifecycle_status='active')}
            with patch('app.services.library_file_service.get_file_or_raise', side_effect=lambda *a, **kw: rows[kw['file_id']]), \
                 patch('app.core.storage.resolve_file_reference_path', side_effect=lambda row: text if row is rows['text'] else binary):
                bundle, external, errors = compile.read_assets(None, form, user_id='u', is_admin=False)
                self.assertEqual(bundle, [dict(path='README.md', content='  full\r\n\r\n end ')])
                self.assertEqual(external, [])
                form.assets = [FormAsset(file_id='binary', role='reference')]
                bundle, external, errors = compile.read_assets(None, form, user_id='u', is_admin=False)
                self.assertEqual(len(bundle), 1)
                self.assertEqual(bundle[0]['path'], 'README.md')
                self.assertEqual(external, [])
                form.assets = [FormAsset(file_id='text', role='readme'), FormAsset(file_id='binary', role='readme')]
                with self.assertRaisesRegex(ValueError, 'asset_upload_text_required|asset_path_collision'):
                    compile.read_assets(None, form, user_id='u', is_admin=False)
