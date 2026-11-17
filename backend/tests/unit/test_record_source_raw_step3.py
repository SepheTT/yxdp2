"""Declared layout corrections only; synthetic typography, no clinical grouping."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest

from app.services import record_source_raw_entries as raw_owner
from tests.unit.test_record_source_raw_entries import enumerate_text, selection
from tests.unit.test_record_source_raw_gaps import candidates, unresolved, live_result


class Step3DeclaredLayouts(unittest.TestCase):
    def configured(self, domain='SYNTHETIC', **policies):
        spec = selection(domain)
        spec['raw_projection']['selectors'][0].update(policies)
        return spec

    def assert_bound(self, text, result):
        for row in result['target_rows']:
            self.assertEqual(row['parent_row_id'], result['all_rows'][0]['row_id'])
            self.assertEqual(''.join(text[s['detail_start']:s['detail_end']] for s in row['sources']),
                row['raw_fields']['entry_text'])
        for scope in result['raw_projection_coverage']:
            self.assertEqual(scope['unexplained_chars'], 0)
            self.assertEqual(sum(p['end']-p['start'] for p in scope['segments']), scope['scope_chars'])

    def test_semicolon_new_label_closes_numbering_before_sequence_restart(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            text = '条目：1.对象甲2.对象乙；具体分析：1.背景甲2.背景乙'
            spec = self.configured(domain, typed_body=False, headings=['条目'],
                literal_stops=[dict(literal='；具体分析：', position='inline')])
            result = enumerate_text(text, data_type=domain, spec=spec)
            self.assertEqual(candidates(result), ['对象甲', '对象乙'])
            self.assertFalse(unresolved(result))
            self.assert_bound(text, result)

    def test_declared_terminal_item_keeps_first_line_clear_and_tail_unknown(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            text = '1.对象甲2.对象乙\n无标题说明继续（背景'
            spec = self.configured(domain, terminal_numbered_item_newline_ends=True)
            result = enumerate_text(text, data_type=domain, spec=spec)
            self.assertEqual(candidates(result), ['对象甲', '对象乙'])
            self.assertEqual(unresolved(result), ['\n无标题说明继续（背景'])
            self.assertTrue(any(p['reason']=='declared_numbered_line_tail' for c in
                result['raw_projection_coverage'] for p in c['segments']))
            self.assert_bound(text, result)
            legacy = enumerate_text(text, data_type=domain, spec=selection(domain))
            self.assertEqual(unresolved(legacy), ['对象乙\n无标题说明继续（背景'])

    def test_terminal_item_with_no_nonblank_tail_keeps_the_previous_partition(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            for suffix in ('', '\n', '\r\n \t'):
                with self.subTest(domain=domain, suffix=repr(suffix)):
                    text = '1.对象甲2.对象乙' + suffix
                    result = enumerate_text(text, data_type=domain, spec=self.configured(domain,
                        terminal_numbered_item_newline_ends=True))
                    self.assertEqual(candidates(result), ['对象甲', '对象乙'])
                    self.assertFalse(unresolved(result))
                    self.assert_bound(text, result)
                    parts = result['raw_projection_coverage'][0]['segments']
                    self.assertEqual(parts[0]['start'], 0)
                    self.assertEqual(parts[-1]['end'], len(text))
                    self.assertTrue(all(a['end'] == b['start'] for a, b in zip(parts, parts[1:])))

    def test_physical_rows_strip_declared_columns_before_interpreting_punctuation(self):
        text = '对象甲 A01,00x001 1.\n对象乙 B02.2 1'
        spec = self.configured(line_per_entry=True, attribute_columns=[
            dict(field='status_raw', literal_values=['1', '1.']),
            dict(field='code_raw', code_only=True, literal_labels=['疾病编码'])])
        result = enumerate_text(text, spec=spec)
        self.assertEqual(candidates(result), ['对象甲', '对象乙'])
        self.assertFalse(unresolved(result))
        self.assertEqual([r['raw_fields']['status_raw'] for r in result['target_rows']], ['1.', '1'])
        self.assertEqual([r['raw_fields']['code_raw'] for r in result['target_rows']], ['A01,00x001', 'B02.2'])
        self.assert_bound(text, result)
        labeled = '对象甲 疾病编码 A01.1'
        result = enumerate_text(labeled, spec=spec)
        self.assertEqual(candidates(result), ['对象甲'])
        self.assertEqual(result['target_rows'][0]['raw_fields']['code_raw'], 'A01.1')
        self.assert_bound(labeled, result)

    def test_inline_disordered_layout_retains_full_line_prefix_and_only_declared_scope(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            text = '1.锚前跨行碎片\n夹杂检验原文\n对象碎片甲 条目：1.对象乙2.对象丙\n可靠条目：1.对象丁'
            spec = self.configured(domain, typed_body=False, headings=[],
                literal_starts=[dict(literal='条目：', position='inline_only')],
                literal_stops=[dict(literal='检验栏目：', position='inline')],
                scope_whole_body=True, retain_unknown=True)
            extra = deepcopy(spec['raw_projection']['selectors'][0])
            extra.update(scope_whole_body=False, retain_unknown=False,
                literal_starts=[], headings=['可靠条目'])
            spec['raw_projection']['selectors'].append(extra)
            result = enumerate_text(text, data_type=domain, spec=spec)
            self.assertFalse(candidates(result))
            self.assertEqual(unresolved(result), [text])
            self.assert_bound(text, result)

    def test_whole_body_needs_unknown_and_an_inline_only_anchor(self):
        for changes in (dict(retain_unknown=False), dict(literal_starts=[]),
                dict(headings=['条目']), dict(typed_body=True), dict(fields=['entry'])):
            with self.subTest(changes=changes):
                policies = dict(typed_body=False, headings=[], retain_unknown=True,
                    scope_whole_body=True, literal_starts=[dict(literal='条目：', position='inline_only')])
                policies.update(changes)
                with self.assertRaisesRegex(ValueError, 'whole_body_policy_invalid'):
                    raw_owner.validate_projection(self.configured(**policies)['raw_projection'])
        columns = dict(field='code_raw', code_only=True)
        for labels in (None, '疾病编码', [None], ['重复', '重复'], ['换\n行']):
            with self.subTest(labels=labels):
                with self.assertRaisesRegex(ValueError, 'attribute_labels_invalid'):
                    raw_owner.validate_projection(self.configured(attribute_columns=[dict(columns,
                        literal_labels=labels)])['raw_projection'])

    def test_new_selector_policies_are_strict_and_undeclared_output_is_frozen(self):
        for key in ('scope_whole_body', 'terminal_numbered_item_newline_ends'):
            for value in (None, 1, 'true', [], {}):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(ValueError, key + '_invalid'):
                        raw_owner.validate_projection(self.configured(**{key:value})['raw_projection'])
        for value in (True, None, [{}], [dict(literal='x', position='sentence')]):
            with self.subTest(literal_stops=value):
                with self.assertRaises(ValueError):
                    raw_owner.validate_projection(self.configured(literal_stops=value)['raw_projection'])
        text = '1.对象甲2.对象乙\n背景（未闭合'
        spec = selection()
        result = enumerate_text(text, spec=spec)
        spec['raw_projection']['selectors'][0].update(scope_whole_body=False,
            terminal_numbered_item_newline_ends=False, literal_stops=[])
        other = enumerate_text(text, spec=spec)
        self.assertEqual([(r['projection_state'], r['raw_fields']['entry_text']) for r in result['target_rows']],
            [(r['projection_state'], r['raw_fields']['entry_text']) for r in other['target_rows']])


class Step3LiveSourceDeclarations(unittest.TestCase):
    def test_both_cover_headers_are_structure_and_end_before_non_diagnosis_columns(self):
        for header in ('出院诊断 入院病情', '出院诊断 疾病编码 病情 入院 出院诊 断 疾病编码 入病照惰'):
            text = header + '\n主要诊断：对象甲 A01.1 1.\n其他诊断：对象乙 有\n病理诊断：-\n药物过敏 人 1.无2.有\n血型 √ 1.A2.B'
            result = live_result(text, data_type='BASIC_INFO', data_source='CASE_COVER')
            self.assertEqual(candidates(result), ['对象甲', '对象乙'])
            self.assertFalse(unresolved(result))
            self.assertFalse(live_result(header, data_type='BASIC_INFO', data_source='CASE_COVER')['target_rows'])

    def test_live_course_last_line_and_semicolon_analysis_are_explicit(self):
        for ending in ('；具体分析：1.背景甲2.背景乙', '\n无标题背景说明（未闭合'):
            text = '患者目前诊断明确：1.对象甲2.对象乙' + ending
            result = live_result(text, data_type='COURSE_INFO', data_source='COURSE_RECORD')
            self.assertEqual(candidates(result), ['对象甲', '对象乙'])
            self.assertEqual(unresolved(result), [ending] if ending.startswith('\n') else [])

    def test_live_disordered_discharge_preserves_prefix_in_one_unknown(self):
        text = '对象碎片甲 入院诊断：1.对象乙2.对象丙 门诊肝功能（红管)：原文检查数据'
        result = live_result(text, data_type='DISCHARGE_INFO', data_source='DISCHARGE_RECORD')
        self.assertFalse(candidates(result))
        self.assertEqual(unresolved(result), [text])

    def test_last_course_item_retains_a_parent_backed_unknown_for_the_entire_tail(self):
        text = '患者目前诊断明确：1.对象甲2.对象乙\n检查（蓝管）：结果原文（未闭合'
        result = live_result(text, data_type='COURSE_INFO', data_source='COURSE_RECORD')
        self.assertEqual(candidates(result), ['对象甲', '对象乙'])
        self.assertEqual(unresolved(result), ['\n检查（蓝管）：结果原文（未闭合'])
        explicit = live_result('入院诊断：\n1.对象甲', data_type='AUXILIARY_EXAMINATION', data_source='ADMISSION_RECORD')
        self.assertEqual(candidates(explicit), ['对象甲'])

    def test_wrapped_nonfinal_numbered_item_keeps_its_explicit_next_marker_boundary(self):
        text = '患者目前诊断明确：1.对象\n甲2.对象乙\n后续正文'
        result = live_result(text, data_type='COURSE_INFO', data_source='COURSE_RECORD')
        self.assertEqual(candidates(result), ['对象\n甲', '对象乙'])
        self.assertEqual(unresolved(result), ['\n后续正文'])


if __name__ == '__main__':
    unittest.main()
