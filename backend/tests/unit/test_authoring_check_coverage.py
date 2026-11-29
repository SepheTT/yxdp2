"""Original range safety and v2 shared-rule compatibility after host splitting."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.schemas.general_authoring import TableChecksOrganizeOutput, OrganizedTableCheck
from app.services import general_authoring_session_service as sessions
from app.services.authoring_form_assembler import assemble_form_candidate
from app.schemas.authoring_form import AuthoringFormInput
from app.services.general_authoring_service import _draft_skill_config
from app.services.skill_rule_basis_service import AUTHOR_CHECKS_PATH, validate_rule_declaration


def item(quote, **extra):
    return dict(dict(label='合成检查', instruction='核对作者写明的要求', source_quote=quote), **extra)


def reply(*checks, shared=()):
    return dict(turn_type='checks', checks=list(checks), shared_source_quotes=list(shared))


class AuthoringCheckCoverage(unittest.TestCase):
    def organize(self, raw, replies, enabled=0):
        calls = []
        model = MagicMock()
        def respond(**kwargs):
            calls.append(deepcopy(kwargs['context']))
            value = replies[min(len(calls) - 1, len(replies) - 1)]
            return kwargs['output_model'].model_validate(deepcopy(value)).model_dump(), {}
        model.call_structured_exact.side_effect = respond
        with patch.object(sessions, '_assert_route_stable'), patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': str(enabled)}):
            rows = sessions.organize_checks(None, dict(session_id='synthetic'), raw=raw, user_id='author', llm_client=model)
        return rows, calls

    def test_unnumbered_title_and_unquoted_lines_do_not_fail_organization(self):
        raw = '检查项和判断规则：\n核对数量。\n另有说明。'
        rows, calls = self.organize(raw, [reply(item('核对数量。'))])
        self.assertEqual(rows[0]['source_quote'], '核对数量。')
        self.assertEqual(len(calls), 1)

    def test_unnumbered_empty_output_gets_one_correction_without_line_coverage(self):
        raw = '核对数量。'
        rows, calls = self.organize(raw, [reply(), reply(item(raw))])
        self.assertEqual(rows[0]['source_quote'], raw)
        self.assertEqual(len(calls), 2)
        self.assertNotIn('coverage_errors', calls[1])
        with self.assertRaises(sessions.AuthoringError) as caught:
            self.organize(raw, [reply()])
        self.assertEqual(caught.exception.reason_code, 'checks_empty')

    def test_unnumbered_supplement_numeric_change_and_ambiguity_remain_rejected(self):
        for raw, value in [
            ('核对数量。\n补充：数量不得超过24。', reply(item('核对数量。', supplemental_source_quotes=['补充：数量不得超过12。']))),
            ('核对数量。\n数量24；\n数量２４；', reply(item('核对数量。', supplemental_source_quotes=['数 量24；']))),
        ]:
            with self.subTest(raw=raw), self.assertRaises(sessions.AuthoringError) as caught:
                self.organize(raw, [value])
            self.assertEqual(caught.exception.reason_code, 'checks_source_quote_invalid')

    def test_unnumbered_discontinuous_join_is_still_rejected_then_repaired(self):
        lines = ['核对名称。', '核对数量。', '补充说明：保留登记名。']
        value = reply(item(lines[0] + '\n' + lines[2]), item(lines[1]))
        fixed = reply(item(lines[0], supplemental_source_quotes=[lines[2]]), item(lines[1]))
        rows, calls = self.organize('\n'.join(lines), [value, fixed])
        self.assertEqual(rows[0]['source_quote'], lines[0])
        self.assertEqual(rows[0]['supplemental_source_quotes'], [lines[2]])
        self.assertEqual(len(calls), 2)

    def test_multirange_compilation_preserves_exact_originals_and_does_not_mutate_v1(self):
        from tests.unit.test_table_skill_rule_basis import version as old_version
        lines = ['核对数量。', '补充：数量不得超过24。', '全部项目均保留原文。']
        raw = '\n'.join(lines)
        rows, _ = self.organize(raw, [reply(item(lines[0], supplemental_source_quotes=[lines[1]]), shared=[lines[2]])])
        form = AuthoringFormInput(name='合成检查', purpose='核对表格', input='表格', output='问题', checks=raw, processing='table')
        draft = assemble_form_candidate(form, checks=rows, bundle_files=[], resources=[])
        spec = draft['skill_spec']
        contract = spec['output_schema']['result_contract']
        self.assertEqual(contract['skill_rule_basis'], 'author_check_quote/v2')
        self.assertEqual(contract['checks'][0]['supplemental_source_quotes'], lines[1:])
        version = dict(skill_version_id='sv', output_schema=spec['output_schema'], skill_config=_draft_skill_config(draft),
                       bundle_files=spec['bundle_files'], logic_notes=spec['system_prompt'])
        rules = validate_rule_declaration(version)
        self.assertEqual([r['text'] for r in rules], lines)
        for r in rules:
            loc = r['source_locator']
            self.assertEqual(loc['path'], AUTHOR_CHECKS_PATH)
            self.assertEqual(raw[loc['start']:loc['end']], r['text'])
            self.assertEqual(loc['text_hash'], hashlib.sha256(r['text'].encode()).hexdigest())
        original = old_version()
        frozen = deepcopy(original)
        self.assertEqual(len(validate_rule_declaration(original)), 1)
        self.assertEqual(original, frozen)
        bad = deepcopy(version)
        bad['output_schema']['result_contract']['skill_rule_basis'] = 'author_check_quote/v1'
        with self.assertRaisesRegex(ValueError, 'skill_rule_check_source_mismatch'):
            validate_rule_declaration(bad)

    def test_shared_source_is_one_real_rule_associated_with_every_check(self):
        from app.services.skill_rule_basis_service import author_check_rules
        mains = [f'{i}. 核对条目{i}。' for i in range(1, 61)]
        shared = '全部项目适用：' + '保留原文。' * 100
        raw = '\n'.join([*mains, shared])
        checks = [dict(check_id=f'c{i}', label=f'检查{i}', source_quote=text,
                       instruction=text + '\n' + shared, supplemental_source_quotes=[shared]) for i, text in enumerate(mains)]
        rules = author_check_rules(checks, raw)
        self.assertEqual(len(rules), 61)  # The original 100-rule / 20000-character limits still fit.
        common = next(r for r in rules if r['text'] == shared)
        self.assertEqual(common['check_ids'], [c['check_id'] for c in checks])

    def test_v2_rule_delivery_authorization_restore_and_export_keep_exact_marker(self):
        from openpyxl import load_workbook
        from app.services.check_items_contract import declaration, bind_table_input
        from app.services.skill_rule_basis_service import (BOUND_REFERENCES_KEY, deliver_rule_windows,
            authorize_rule_source, restore_rule_snapshot)
        from app.services.structured_table_result_service import TableRowAccumulator
        from app.services.table_review_export_service import check_items_workbook_bytes
        from tests.unit.test_table_check_items import TableItems
        lines = ['核对同类项目。', '补充：同类项目不得重复。']
        rows, _ = self.organize('\n'.join(lines), [reply(item(lines[0], supplemental_source_quotes=[lines[1]]))])
        form = AuthoringFormInput(name='合成检查', purpose='核对表格', input='表格', output='问题', checks='\n'.join(lines), processing='table')
        draft = assemble_form_candidate(form, checks=rows, bundle_files=[], resources=[])
        spec = draft['skill_spec']
        v = dict(skill_version_id='sv', output_schema=spec['output_schema'], skill_config=_draft_skill_config(draft),
                 bundle_files=spec['bundle_files'], logic_notes=spec['system_prompt'], **{BOUND_REFERENCES_KEY: False})
        t = TableItems(); t.setUp(); t.version = v
        t.acc = TableRowAccumulator(run_id='run', item_contract=declaration(v))
        message = bind_table_input(t.acc, t.obj, conn=None, user_id='actor', budget=t.budget,
                                  steps=t.steps, version_id='sv', revalidate=lambda: t.obj)
        t.registry = t.acc.registry
        t.refs = list(t.registry.delivery_windows)
        t.budget.input_sent([message])
        sent = deliver_rule_windows(t.acc, v)
        t.budget.input_sent([sent])
        ref = next(ref for ref, window in t.registry.delivery_windows.items() if window['text'] == lines[1])
        source = t.registry.delivery_windows[ref]['source']
        restored = SimpleNamespace(delivery_windows=t.registry.delivery_windows)
        restore_rule_snapshot(restored, deepcopy(t.registry.local_rule_snapshot))
        self.assertEqual(restored.local_rule_snapshot['skill_rule_basis'], 'author_check_quote/v2')
        self.assertIsNone(authorize_rule_source(source, ref, registry=restored, run_id='run'))
        t.append([t.row(check_id='check_1', code='issue', basis=[t.claim(), t.claim(ref)])])
        result = t.finish()['output_object']
        self.assertEqual(result['items'][0]['conclusion_code'], 'issue')
        rule = next(b for b in result['items'][0]['basis'] if b['role'] == 'local_rule_original')
        self.assertEqual(rule['quote'], lines[1])
        self.assertEqual(rule['rule_origin'], 'skill_check')
        book = load_workbook(BytesIO(check_items_workbook_bytes(result)))
        self.assertEqual(book['逐项明细'].cell(1, 15).value, '技能规则依据')
        self.assertIn('技能规则原文', str(list(book['原文依据'].values)))

    def test_numbered_prepare_keeps_every_item_when_names_are_unusable(self):
        from app.services import authoring_form_compile_service as compile
        from tests.unit.test_authoring_check_scope import catalog
        lines = ['1. 核对名称。', '2. 核对数量。', '补充：保留作者原文。']
        form = AuthoringFormInput(name='合成检查', purpose='核对表格', input='表格', output='问题', checks='\n'.join(lines), processing='table')
        row = dict(revision=0, state='editing', form_json=form.model_dump(), generation_json={'generations': []})
        def persist(conn, *, generation, **kwargs):
            row['generation_json']['generations'] = [deepcopy(generation)]
        model = MagicMock()
        model.call_structured_exact.side_effect = RuntimeError('optional names unavailable')
        with patch.object(compile.forms, '_owned', return_value=row), patch.object(compile, 'fetch_one', return_value=row), \
             patch.object(compile.forms, 'workflow_child_form', return_value=True), \
             patch.object(compile.forms, 'validate_file_references'), patch.object(sessions, '_brief_catalog', return_value=catalog()), \
             patch.object(compile, '_persist', side_effect=persist), patch.object(compile.apply_owner, '_resolve_resources', return_value=[]), \
             patch.object(compile, 'read_assets', return_value=([], [], [])), patch.object(sessions, '_resolve_route'), \
             patch.object(sessions, 'route_provenance', return_value={}), patch.object(sessions, '_assert_route_stable'):
            first = compile.prepare_form(MagicMock(), form_draft_id='form', expected_revision=0, user_id='author', llm_client=model)
            second = compile.prepare_form(MagicMock(), form_draft_id='form', expected_revision=0, user_id='author', llm_client=model)
        self.assertEqual(first['checks_status'], 'organized')
        self.assertEqual(first['checks'], second['checks'])
        self.assertEqual([c['source_quote'] for c in first['checks']], lines[:2])
        self.assertTrue(all(c['supplemental_source_quotes'] == [lines[2]] for c in first['checks']))
        self.assertEqual(model.call_structured_exact.call_count, 1)


if __name__ == '__main__':
    unittest.main()
