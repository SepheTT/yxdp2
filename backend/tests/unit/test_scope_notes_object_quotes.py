"""Synthetic shapes from baseline #2/#3; no live model or patient fixtures."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import json
import unittest
from openpyxl import load_workbook
from app.services.evidence_floor_service import audit_evidence_floor, audit_structured_floor, original_records, evidence_prompt
from app.services.table_finding_evidence import record_basis
from app.services.common_result_exit_service import submit_result, verify_submission, adopt_child_result
from app.services.user_table_review import extract_child_result, DEFAULT_RESULT_FORMAT, render_object, validate_result, RESULT_PROMPT
from app.services.table_review_export_service import user_workbook_bytes
from app.services.general_workflow_v2_executors import WorkflowReceiptRegistry

DRUGS = ['苯磺酸氨氯地平片', '泮托拉唑钠肠溶片', '阿托伐他汀钙片']
OBJ = {'item_key': 'synthetic', 'rows': [
    {'row': 46+i, 'fields': {'年龄': '59', '通用名称': drug, '剂量': '40 mg'}} for i, drug in enumerate(DRUGS)]}
BASIS = '- 依据（本次审核对象原文）：\n - 原表第46行 年龄："59岁"\n - 原表第46–48行 通用名称：' + '、'.join(DRUGS) + '（无激素/抗凝/抗血小板药）'
TEXT = ('总体结论：需人工\n\n1. 是否同时使用 NSAIDs 和 PPI\n'
        '- 结论：未用 NSAIDs，本项不适用。\n- 理由：三种药均不是 NSAIDs。\n' + BASIS + '\n\n'
        '2. 胃保护指征判断\n- 结论：不适用（因未用 NSAIDs）。\n- 理由：不进入指征分支。\n' + BASIS + '\n\n'
        '3. PPI 使用合理性（无 NSAIDs 前提）\n- 结论：需人工。\n'
        '- 理由：该项超出用户已确认的审核范围，不能给出专业结论。\n'
        '- 资料缺口说明：资料未返回，需人工核实。\n\n'
        '备注（不影响上述结论，仅提示）：\n额外观察需人工核实。')


class ObjectCellQuotes(unittest.TestCase):
    def test_real_age_and_unquoted_list_bind_all_cells(self):
        basis = record_basis(OBJ, BASIS)
        self.assertEqual({(b['row'], b['column_name']) for b in basis},
                         {(46, '年龄'), (46, '通用名称'), (47, '通用名称'), (48, '通用名称')})
        self.assertEqual(basis[0]['value'], '59')
        self.assertEqual(basis[0]['quote'], '59岁')

    def test_unlocated_labelled_list_is_whole_cell_and_same_object(self):
        text = '通用名称：'+'、'.join(DRUGS)
        self.assertEqual({b['row'] for b in record_basis(OBJ, text)}, {46,47,48})
        self.assertEqual(record_basis(OBJ, text.replace(DRUGS[2], '伪造药品')), [])
        self.assertEqual(record_basis(OBJ, text.replace(DRUGS[2], '阿托伐他汀')), [])
        self.assertEqual(record_basis(original_records([{'rows': [OBJ['rows'][0]]}, {'rows': OBJ['rows'][1:]}]), text), [])

    def test_common_units_and_decimal_equivalence(self):
        for raw, quote in [('59', '59岁'), ('59.0', '59岁'), ('40', '40mg'), ('40 mg', '40mg'), ('2', '2天')]:
            with self.subTest(raw=raw, quote=quote):
                obj = {'rows': [{'row': 4, 'fields': {'字段': raw}}]}
                self.assertTrue(record_basis(obj, "第4行 字段：'"+quote+"'"))

    def test_changed_numbers_unknown_suffix_and_different_units_rejected(self):
        for raw, quote in [('59', '60岁'), ('59', '159岁'), ('59', '59级'), ('59岁', '59kg'), ('40 mg', '40 g'), ('59', '59岁多')]:
            with self.subTest(raw=raw, quote=quote):
                rejected = []
                self.assertEqual(record_basis({'rows': [{'row': 4, 'fields': {'字段': raw}}]},
                    "第4行 字段：'"+quote+"'", rejected=rejected), [])
                self.assertTrue(rejected)

    def test_list_every_member_is_exact_same_object_column(self):
        for text in (BASIS.replace(DRUGS[2], '另一对象药品'), BASIS.replace(DRUGS[2], '阿托伐他汀'),
                     BASIS.replace('46–48', '46–47'), BASIS.replace('通用名称：', '诊断：'),
                     BASIS.replace('第46行 年龄', '第99行 年龄')):
            with self.subTest(text=text):
                rejected = []
                self.assertEqual(record_basis(OBJ, text, rejected=rejected), [])
                self.assertTrue(rejected)

    def test_quoted_list_validates_every_member_and_unlocated_extra_quote(self):
        text = '第46–48行 通用名称：'+'、'.join('“'+drug+'”' for drug in DRUGS)
        self.assertEqual({b['row'] for b in record_basis(OBJ, text)}, {46,47,48})
        self.assertEqual(record_basis(OBJ, text.replace(DRUGS[-1], '伪造药品')), [])
        self.assertEqual(record_basis(OBJ, '第46行 通用名称：“'+DRUGS[0]+'”，剂量“999 mg”'), [])

    def test_wrong_locators_cannot_fall_back_to_real_drug_in_reason(self):
        text = '理由：'+DRUGS[0]+'。\n第99行 通用名称：“'+DRUGS[0]+'”'
        self.assertEqual(record_basis(OBJ, text), [])

    def test_rendered_host_material_keeps_original_coordinates(self):
        records = original_records(render_object(OBJ))
        self.assertEqual([r for r in records['rows'] if r['row'] in (46, 47, 48)], OBJ['rows'])
        self.assertTrue(record_basis(records, BASIS))

    def test_wrapped_objects_cannot_join_located_cells(self):
        objects = [{'item_key': 'a', 'rows': [OBJ['rows'][0]]},
                   {'item_key': 'b', 'rows': OBJ['rows'][1:]}]
        self.assertEqual(record_basis(original_records(objects), BASIS), [])
        wrapped = '\n'.join('对象：'+json.dumps(obj, ensure_ascii=False) for obj in objects)
        self.assertEqual(record_basis(original_records(wrapped), BASIS), [])

    def test_quoted_text_keeps_existing_literal_excerpt_semantics(self):
        obj = {'rows': [{'row': 46, 'fields': {'诊断': '反流性食管炎(LA-B级)；高血压病1级\n补充说明'}}]}
        self.assertTrue(record_basis(obj, '第46行 诊断：“反流性食管炎(LA-B级)；高血压病1级”'))
        self.assertEqual(record_basis(obj, '第46行 诊断：“反流性食管炎(LA-B级)；高血压病2级”'), [])

    def test_shared_single_and_table_binding_and_source_requirement(self):
        text = '1. 胃保护指征：不适用\n'+BASIS
        floor = audit_evidence_floor(text, records=OBJ)
        self.assertFalse(floor['needs_manual'])
        strict = {'skill_config': {'evidence_requirements': [{'item': '胃保护指征', 'require': 'source_text'}]}}
        self.assertIn('source_text_required', audit_evidence_floor(text, version=strict, records=OBJ)['findings'][0]['gap_reasons'])
        child = {'run_id': 'child', 'status': 'success', 'evidence_floor': dict(floor, original_output='总体结论：合理\n'+text)}
        result = extract_child_result(OBJ, '', child, DEFAULT_RESULT_FORMAT)
        self.assertEqual(result['verdict'], '合理')
        self.assertEqual({b['row'] for b in result['findings'][0]['basis']}, {46, 47, 48})


class ScopeNotes(unittest.TestCase):
    def test_baseline_shape_two_in_scope_checks_and_extra_manual_note(self):
        result = submit_result({'output': TEXT}, original_input=render_object(OBJ), run_id='child')
        floor = result['trace']['evidence_floor']
        self.assertFalse(floor['needs_manual'])
        self.assertEqual(len([f for f in floor['findings'] if f.get('derived_from') != 'item_judgements']), 2)
        self.assertEqual(len(floor['summary_notes']), 2)
        self.assertTrue(result['output'].startswith('总体结论：合理'))
        self.assertIn('3. PPI 使用合理性', floor['summary_notes'][0]['text'])
        self.assertIn('资料缺口说明', floor['summary_notes'][0]['text'])
        self.assertTrue(verify_submission(result, run_id='child', original_input=render_object(OBJ), check_input=True))
        adopted = adopt_child_result(result, run_id='child')
        table = extract_child_result(OBJ, result['output'], {'run_id': 'child', 'status': 'success',
            'evidence_floor': adopted['trace']['evidence_floor']}, DEFAULT_RESULT_FORMAT)
        self.assertEqual(table['verdict'], '合理')
        self.assertEqual(len(table['summary_notes']), 2)

    def test_in_scope_negative_under_separate_title_still_derives_negative(self):
        text = TEXT.replace('未用 NSAIDs，本项不适用。', '不合理。')
        result = audit_evidence_floor(text, records=OBJ)
        self.assertFalse(result['needs_manual'])
        self.assertTrue(result['output'].startswith('总体结论：不合理'))
        child = dict(run_id='child', status='success', evidence_floor=dict(result, original_output=text))
        self.assertEqual(extract_child_result(OBJ, result['output'], child, DEFAULT_RESULT_FORMAT)['verdict'], '不合理')

    def test_in_scope_manual_still_counts_with_notes(self):
        text = TEXT.replace('未用 NSAIDs，本项不适用。', '需人工，输入不能判断。')
        floor = audit_evidence_floor(text, records=OBJ)
        self.assertTrue(floor['needs_manual'])
        self.assertIn('总体结论：需人工', floor['output'])
        child = dict(run_id='child', status='success', evidence_floor=dict(floor, original_output=text))
        self.assertEqual(extract_child_result(OBJ, floor['output'], child, DEFAULT_RESULT_FORMAT)['verdict'], '需人工')

    def test_in_scope_forgery_and_source_gaps_not_excused_by_note(self):
        for text, version in [(TEXT.replace('59岁', '60岁'), {}),
            (TEXT, {'skill_config': {'evidence_requirements': [{'item': '胃保护指征', 'require': 'source_text'}]}})]:
            self.assertTrue(audit_evidence_floor(text, records=OBJ, version=version)['needs_manual'])

    def test_explicit_requested_item_cannot_be_relabelled_as_extra(self):
        text = '总体结论：合理\n1. 剂量：需人工\n理由：超出用户已确认的审核范围。\n附注：别的观察需人工。'
        for version in ({'logic_notes': '1. 剂量：检查给药剂量'},
                        {'skill_config': {'evidence_requirements': [{'item': '剂量', 'require': 'record'}]}}):
            self.assertTrue(audit_evidence_floor(text, records=OBJ, version=version)['needs_manual'])

    def test_scope_phrase_in_quote_or_negation_does_not_remove_check(self):
        for phrase in ('理由：并未超出用户审核范围。', '原文：超出用户审核范围。'):
            text = '总体结论：合理\n1. 剂量：需人工\n'+phrase
            self.assertTrue(audit_evidence_floor(text, records=OBJ)['needs_manual'])

    def test_legacy_child_also_excludes_note_and_keeps_in_scope_manual(self):
        text = '总体结论：需人工\n1. 对象核对：合理\n'+BASIS+'\n2. 额外检查：需人工\n理由：超出用户审核范围。'
        child = dict(run_id='child', status='success')
        result = extract_child_result(OBJ, text, child, DEFAULT_RESULT_FORMAT)
        self.assertEqual(result['verdict'], '合理')
        self.assertEqual(len(result['summary_notes']), 1)
        self.assertEqual(extract_child_result(OBJ, text.replace('对象核对：合理', '对象核对：需人工'), child,
            DEFAULT_RESULT_FORMAT)['verdict'], '需人工')

    def test_no_scope_declaration_keeps_unknown_manual_check(self):
        text = '总体结论：合理\n1. 额外项目：需人工，缺少依据。'
        self.assertTrue(audit_evidence_floor(text, records=OBJ)['needs_manual'])

    def test_no_in_scope_check_cannot_become_reasonable(self):
        result = audit_evidence_floor('总体结论：合理\n附注：需人工。', records=OBJ)
        self.assertTrue(result['needs_manual'])
        self.assertIn('summary_unsupported', result['findings'][0]['gap_reasons'])

    def test_notes_only_cannot_bypass_required_source_answer(self):
        result = audit_evidence_floor('提示：额外药品禁用，需人工。', source_required=True)
        self.assertTrue(result['needs_manual'])
        self.assertIn('answer_source_missing', result['findings'][0]['gap_reasons'])

    def test_duplicate_drug_shape_note_only_does_not_count(self):
        text = ('总体结论：合理\n1. 同类重复用药：结论：合理\n'+BASIS+
                '\n附注：剂量观察需人工，与本次检查无关。')
        result = audit_evidence_floor(text, records=OBJ)
        self.assertFalse(result['needs_manual'])
        self.assertEqual(len(result['summary_notes']), 1)

    def test_structured_notes_are_preserved_without_findings_or_manual(self):
        value = {'verdict': '合理', 'findings': [{'check_label': '对象核对', 'verdict': '合理', 'reason': BASIS}],
                 'notes': [{'text': '额外观察需人工，无依据。'}]}
        safe, audit = audit_structured_floor(value, records=OBJ)
        self.assertFalse(audit['needs_manual'])
        self.assertEqual(safe['notes'], value['notes'])
        self.assertEqual(audit['summary_notes'], value['notes'])
        self.assertEqual(safe['verdict'], '合理')

    def test_structured_extra_finding_moves_to_existing_notes(self):
        value = {'verdict': '需人工', 'findings': [
            {'check_label': '对象核对', 'verdict': '合理', 'reason': BASIS},
            {'check_label': '额外检查', 'verdict': '需人工', 'reason': '超出用户已确认的审核范围。'}]}
        safe, audit = audit_structured_floor(value, records=OBJ)
        self.assertEqual(len(safe['findings']), 1)
        self.assertEqual(len(safe['notes']), 1)
        self.assertFalse(audit['needs_manual'])
        self.assertEqual(safe['verdict'], '合理')

    def test_historical_floor_ignores_only_declared_extra_not_active_rejection(self):
        floor = audit_evidence_floor(TEXT, records=OBJ)
        # Mimic a historical floor which included an extra manual judgement.
        old = deepcopy(floor)
        old.pop('summary_notes')
        old.update(original_output=TEXT, needs_manual=True)
        old['findings'].append({'conclusion': '3. 额外检查：需人工', 'reason': '超出用户已确认的审核范围，需人工。',
            'verdict': '需人工', 'basis': [], 'gap_reasons': ['item_manual'], 'review_reasons': [], 'rejected_citations': []})
        child = {'run_id': 'child', 'status': 'success', 'evidence_floor': old}
        self.assertEqual(extract_child_result(OBJ, '', child, DEFAULT_RESULT_FORMAT)['verdict'], '合理')
        old['findings'][1].update(verdict='需人工', gap_reasons=['citation_rejected'])
        self.assertEqual(extract_child_result(OBJ, '', child, DEFAULT_RESULT_FORMAT)['verdict'], '需人工')

    def test_failed_child_and_input_gaps_remain_manual(self):
        floor = dict(audit_evidence_floor(TEXT, records=OBJ), original_output=TEXT)
        child = {'run_id': 'child', 'status': 'failed', 'evidence_floor': floor}
        self.assertEqual(extract_child_result(OBJ, '', child, DEFAULT_RESULT_FORMAT)['verdict'], '需人工')
        child['status'] = 'success'
        self.assertEqual(extract_child_result(dict(OBJ, gaps=['missing']), '', child, DEFAULT_RESULT_FORMAT)['verdict'], '需人工')

    def test_direct_generic_result_reuses_notes_and_scope_gate(self):
        findings = [{'verdict': '合理', 'reason': BASIS}, {'verdict': '需人工', 'reason': '超出用户已确认的审核范围。'}]
        result = validate_result(OBJ, {'result_json': json.dumps({'findings': findings, 'notes': [{'text': '提示'}]})},
            registry=WorkflowReceiptRegistry(run_id='run', request_id='r'), run_id='run', deliveries=[])
        self.assertEqual(result['verdict'], '合理')
        self.assertEqual(len(result['summary_notes']), 2)

    def test_export_separates_notes_and_preserves_text(self):
        item = {'item_index': 0, 'group_key': 'synthetic', 'row_indices': [46,47,48], 'rows': OBJ['rows'], 'status': 'success',
                'result': {'verdict': '合理', 'findings': [], 'summary_notes': [{'text': '额外观察需人工。'}]}}
        book = load_workbook(BytesIO(user_workbook_bytes({'items': [item], 'counts': {'合理': 1}})))
        audit = ''.join(str(c.value) for row in book['技术明细'] for c in row)
        self.assertIn('额外观察需人工。', audit)
        self.assertIn('附注不参与总体结论', audit)
        self.assertEqual(book['逐对象汇总']['C2'].value, '合理')
        self.assertEqual(book['逐对象汇总']['E2'].value, 0)

    def test_platform_prompts_state_scope_and_shared_notes_shape(self):
        from app.services.tool_loop_budget import _FINAL_INSTRUCTION
        for prompt in (evidence_prompt(), RESULT_PROMPT):
            self.assertIn('notes', prompt)
            self.assertIn('不参与总体结论派生', prompt)
        self.assertIn('不参与总体结论派生', _FINAL_INSTRUCTION)
