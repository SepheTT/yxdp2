"""New author opt-in, actual delivery and version identity; no business rule in host code."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import unittest
import hashlib
from unittest.mock import patch
from openpyxl import load_workbook
from app.schemas.authoring_form import AuthoringFormInput
from app.services.authoring_form_assembler import assemble_form_candidate
from app.services.general_authoring_service import _draft_skill_config
from app.services.check_items_contract import declaration, bind_table_input, validate_declaration
from app.services.skill_rule_basis_service import (AUTHOR_CHECKS_PATH, SKILL_RULE_BASIS, BOUND_REFERENCES_KEY,
    deliver_rule_windows, validate_rule_declaration)
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.table_review_export_service import check_items_workbook_bytes
from tests.unit import test_table_check_items as fixtures


def candidate(rule='核对同类条目是否重复。', **form_options):
    form = AuthoringFormInput(name='合成检查', purpose='核对上传表格', input='明细表', output='问题和需人工项',
        processing='table', checks=rule, **form_options)
    checks = [dict(check_id='c0', label='逐项核对', instruction=rule, source_quote=rule,
        no_concern_basis_roles=['object_original'])]
    return assemble_form_candidate(form, checks=checks, bundle_files=[dict(path='README.md', content='合成测试')], resources=[])


def version(rule='核对同类条目是否重复。'):
    draft = candidate(rule)
    spec = draft['skill_spec']
    return dict(skill_version_id='sv', runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
        logic_notes=spec['system_prompt'], bundle_files=spec['bundle_files'], output_schema=spec['output_schema'],
        skill_config=_draft_skill_config(draft), **{BOUND_REFERENCES_KEY: False})


class TableSkillRuleBasis(unittest.TestCase):
    def loop(self, rule='核对同类条目是否重复。', sent=True, strict=False):
        t = fixtures.TableItems()
        t.setUp()
        t.version = version(rule)
        if strict:
            t.version['output_schema']['result_contract']['checks'][0]['no_concern_basis_roles'] = ['object_original', 'reference_original']
        t.acc = TableRowAccumulator(run_id='run', item_contract=declaration(t.version))
        t.message = bind_table_input(t.acc, t.obj, conn=None, user_id='actor', budget=t.budget,
            steps=t.steps, version_id='sv', revalidate=lambda: t.obj)
        t.registry = t.acc.registry
        t.refs = list(t.registry.delivery_windows)
        t.budget.input_sent([t.message])
        msg = deliver_rule_windows(t.acc, t.version)
        if sent:
            t.budget.input_sent([msg])
        ref = next(r for r, w in t.registry.delivery_windows.items() if w['source'].get('rule_origin') == 'skill_check')
        return t, ref

    def test_three_object_domains_use_author_text_without_business_branching(self):
        for rule in ('同类药品不能重复。', '同一项目不能重复收费。', '同一检查检验项目不能重复。'):
            with self.subTest(rule=rule):
                t, ref = self.loop(rule)
                t.append([t.row(code='issue', basis=[t.claim(), t.claim(ref)])])
                result = t.finish()
                item = result['output_object']['items'][0]
                self.assertEqual(item['conclusion_code'], 'issue')
                self.assertEqual(item['gap_reasons'], [])
                source = next(b for b in item['basis'] if b['role'] == 'local_rule_original')
                self.assertEqual((source['quote'], source['skill_version_id'], source['source_locator']['path']), (rule, 'sv', AUTHOR_CHECKS_PATH))
                self.assertIn('技能规则原文', result['output'])
                self.assertNotIn('本院规则原文', result['output'])

    def test_missing_model_citation_or_unsent_or_rewritten_rule_stays_manual(self):
        for mode in ('missing', 'unsent', 'rewritten'):
            with self.subTest(mode=mode):
                t, ref = self.loop(sent=mode != 'unsent')
                basis = [t.claim()]
                if mode != 'missing':
                    basis.append(t.claim(ref) if mode == 'unsent' else dict(source_ref=ref, quote='允许重复。'))
                t.append([t.row(code='issue', basis=basis)])
                item = t.finish()['output_object']['items'][0]
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertIn('normative_original_basis_missing', item['gap_reasons'])

    def test_skill_rule_cannot_prove_table_facts_and_copy_is_table_specific(self):
        t, ref = self.loop()
        t.append([t.row(code='issue', basis=[t.claim(ref)])])
        result = t.finish()
        item = result['output_object']['items'][0]
        self.assertEqual(item['conclusion_code'], 'manual_required')
        self.assertIn('缺少本项表格原文依据', item['review_reasons'])
        self.assertNotIn('病历', str(item['review_reasons']))
        book = load_workbook(BytesIO(check_items_workbook_bytes(result['output_object'])))
        self.assertIn('缺少本项表格原文依据', str(list(book['逐项明细'].values)))

    def test_no_concern_reference_policy_is_unchanged(self):
        for strict, code in ((False, 'no_concern'), (True, 'manual_required')):
            with self.subTest(strict=strict):
                t, ref = self.loop(strict=strict)
                t.append([t.row(code='no_concern', basis=[t.claim(), t.claim(ref)])])
                self.assertEqual(t.finish()['output_object']['items'][0]['conclusion_code'], code)

    def test_bound_references_disable_the_alternative_even_when_unavailable(self):
        v = version()
        v[BOUND_REFERENCES_KEY] = True
        contract = declaration(v)
        self.assertNotIn('local_rules', contract)
        self.assertNotIn('_local_rule_ids', contract['checks'][0])
        t, _ = self.loop()
        self.assertIsNone(deliver_rule_windows(t.acc, v))
        v.pop(BOUND_REFERENCES_KEY)
        self.assertIsNone(deliver_rule_windows(t.acc, v))

    def test_compilation_does_not_mark_bound_files_or_reference_attachments(self):
        for opts in (dict(basis_file_ids=['basis-file']), dict(assets=[dict(file_id='basis-file', role='reference')])):
            spec = candidate(**opts)['skill_spec']
            self.assertNotIn('skill_rule_basis', spec['output_schema']['result_contract'])
            self.assertNotIn('local_rules', spec)

    def test_old_version_has_no_new_policy_and_record_marker_is_invalid(self):
        v = fixtures.version(1)
        before = deepcopy(v)
        self.assertNotIn('local_rules', declaration(v))
        self.assertEqual(v, before)
        v['output_schema']['result_contract'].update(kind='patient_record_report', object_collection='medication_entries', skill_rule_basis=SKILL_RULE_BASIS)
        with self.assertRaisesRegex(ValueError, 'skill_rule_basis_invalid'):
            validate_declaration(v['output_schema']['result_contract'])

    def test_rule_cannot_be_changed_or_borrowed_from_another_check(self):
        v = version()
        v['skill_config']['local_rules'][0]['check_ids'] = ['other_check']
        with self.assertRaisesRegex(ValueError, 'skill_rule_check_source_mismatch'):
            validate_rule_declaration(v)
        v = version()
        next(f for f in v['bundle_files'] if f['path'] == AUTHOR_CHECKS_PATH)['content'] = '被修改的原文'
        with self.assertRaisesRegex(ValueError, 'local_rule_source_mismatch'):
            validate_rule_declaration(v)
        t, ref = self.loop()
        from app.services.check_items_contract import resolve_item_basis
        good, bad = resolve_item_basis([t.claim(ref)], registry=t.registry, run_id='run',
            context=t.acc.item_input.context, conn=None, delivery=t.acc.item_input.delivery, check_id='other_check')
        self.assertEqual(good, [])
        self.assertEqual(bad[0]['code'], 'local_rule_not_for_check')

    def test_export_identifies_skill_rule_and_version_without_page_number(self):
        t, ref = self.loop()
        t.append([t.row(code='issue', basis=[t.claim(), t.claim(ref)])])
        result = t.finish()['output_object']
        book = load_workbook(BytesIO(check_items_workbook_bytes(result)))
        public = next(r for r in book['原文依据'].values if len(r) > 6 and r[6] == '技能规则原文')
        self.assertEqual(public[8], 'sv')
        self.assertTrue(public[9].startswith(AUTHOR_CHECKS_PATH + ':'))
        self.assertIsNone(public[3])
        technical = next(r for r in book['技术详情'].values if r[3] == '技能规则原文')
        self.assertEqual(technical[13], 'sv')
        self.assertEqual(book['逐项明细'].cell(1, 15).value, '技能规则依据')

    def test_runtime_freeze_counts_bindings_even_when_searchable_docs_are_empty(self):
        from app.services import skill_reference_scope_service as scopes
        for bound in (False, True):
            with self.subTest(bound=bound):
                v = version()
                with patch.object(scopes, 'fetch_one', side_effect=[{'owner_user_id': 'author'}, {'exists': 1} if bound else None]), \
                     patch('app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids', return_value=[]), \
                     patch('app.services.reference_readiness_service.freeze_bound_gaps', return_value=[]):
                    docs, _ = scopes.freeze(None, skill_id='s', version=v, user_id='author', is_admin=False,
                        run_purpose='production', options={}, run_id='run')
                self.assertEqual(docs, [])
                self.assertEqual(v[BOUND_REFERENCES_KEY], bound)

    def test_whole_skill_rule_reader_is_not_a_reference_bypass_for_marked_versions(self):
        from app.services.check_items_contract import authorize_source
        from tests.unit.test_reference_tool_availability import build, context
        for bound in (False, True):
            v = version()
            v[BOUND_REFERENCES_KEY] = bound
            acc = TableRowAccumulator(run_id='run', item_contract=declaration(v))
            built, _ = build(v, context(v, acc))
            self.assertNotIn('read_skill_rules', built.executors)
            t, _ = self.loop()
            text = '整份技能中的另一个规则'
            receipt = t.registry.mint(document_id='skill_rule:sv', document_name='技能规则',
                usage='citation', runtime_owner='tool_runtime', locator_kind='chunk', chunk_id='section-0',
                excerpt=text, evidence_text_hash=hashlib.sha256(text.encode()).hexdigest(), origin_run_id='run',
                channel='read_skill_rules', delivery_window=(0, len(text)))
            source = t.registry.delivery_windows[receipt.source_ref]['source']
            self.assertEqual(authorize_source(source, receipt.source_ref, registry=t.registry, run_id='run',
                context=t.acc.item_input.context, conn=None, delivery=t.acc.item_input.delivery), 'skill_rule_reference_not_allowed')
            legacy_context = dict(t.acc.item_input.context)
            legacy_context.pop('skill_rule_basis')
            self.assertIsNone(authorize_source(source, receipt.source_ref, registry=t.registry, run_id='run',
                context=legacy_context, conn=None, delivery=t.acc.item_input.delivery))


if __name__ == '__main__':
    unittest.main()
