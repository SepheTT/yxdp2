"""Synthetic layout regressions for explicit raw-entry boundaries.

Fixtures describe typography only. They contain no reference answers or
clinical grouping rules. Layout-specific behaviors require finite declarations.
"""
from tests.support import test_env  # noqa: F401
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import json

from app.services import patient_record_snapshots as owner
from app.services import record_source_raw_entries as raw_owner
from app.services.packet_fact_preparation import SourceRows
from tests.unit.test_record_source_raw_entries import enumerate_text, material, selection


def candidates(result):
    return [row['raw_fields']['entry_text'] for row in result['target_rows']
        if row['projection_state'] == 'candidate_entry']


def unresolved(result):
    return [row['raw_fields']['entry_text'] for row in result['target_rows']
        if row['projection_state'] == 'unresolved_block']


def declared(**policies):
    spec = selection()
    spec['raw_projection']['selectors'][0].update(policies)
    return spec


class RawLayoutGaps(unittest.TestCase):
    def assert_original_coverage(self, text, result):
        """Every selected range stays a contiguous partition of the original."""
        for coverage in result['raw_projection_coverage']:
            self.assertEqual(coverage['detail_id'], result['all_rows'][0]['detail_id'])
            self.assertEqual(coverage['parent_row_id'], result['all_rows'][0]['row_id'])
            parts = coverage['segments']
            self.assertEqual(sum(p['end'] - p['start'] for p in parts), coverage['scope_chars'])
            self.assertEqual(coverage['covered_chars'], coverage['scope_chars'])
            self.assertEqual(coverage['unexplained_chars'], 0)
            self.assertTrue(all(a['end'] == b['start'] for a, b in zip(parts, parts[1:])))
        for row in result['target_rows']:
            quoted = ''.join(text[p['detail_start']:p['detail_end']] for p in row['sources'])
            self.assertEqual(quoted, row['raw_fields']['entry_text'])
            self.assertEqual(row['parent_row_id'], result['all_rows'][0]['row_id'])

    def test_declared_line_per_entry_retains_names_and_separates_attribute_columns(self):
        text = '项目甲\t有\tA01.1\n项目乙\t有\tB02.2'
        spec = declared(line_per_entry=True, attribute_columns=[
            dict(field='status_raw', literal_values=['有']), dict(field='code_raw', code_only=True)])
        result = enumerate_text(text, spec=spec)
        self.assertEqual(candidates(result), ['项目甲', '项目乙'])
        self.assertFalse(unresolved(result))
        self.assertEqual([r['raw_fields']['status_raw'] for r in result['target_rows']], ['有', '有'])
        self.assertEqual([r['raw_fields']['code_raw'] for r in result['target_rows']], ['A01.1', 'B02.2'])
        self.assert_original_coverage(text, result)
        spaced = '项目甲 有\n项目乙 B02.2 1'
        spec['raw_projection']['selectors'][0]['attribute_columns'][0]['literal_values'].append('1')
        result = enumerate_text(spaced, spec=spec)
        self.assertEqual(candidates(result), ['项目甲', '项目乙'])
        self.assertEqual(result['target_rows'][1]['raw_fields']['status_raw'], '1')
        self.assertEqual(result['target_rows'][1]['raw_fields']['code_raw'], 'B02.2')
        self.assert_original_coverage(spaced, result)

    def test_inline_numbering_isolates_one_unclosed_bracket_instead_of_losing_neighbors(self):
        text = '1.项目甲2.项目乙（未闭合3.项目丙'
        result = enumerate_text(text)
        self.assertEqual(candidates(result), ['项目甲', '项目丙'])
        self.assertEqual(unresolved(result), ['项目乙（未闭合'])
        self.assert_original_coverage(text, result)

    def test_uncertain_inline_prefix_and_tail_remain_local(self):
        cases = [
            ('疑点） 1. 项目甲 2. 项目乙', ['项目甲', '项目乙'], ['疑点）']),
            ('1. 项目甲 2. 项目乙 3. 疑点（', ['项目甲', '项目乙'], ['疑点（']),
        ]
        for text, expected, unknown in cases:
            with self.subTest(text=text):
                result = enumerate_text(text)
                self.assertEqual(candidates(result), expected)
                self.assertEqual(unresolved(result), unknown)
                self.assert_original_coverage(text, result)

    def test_literal_course_labels_allow_inline_phrase_and_no_colon(self):
        cases = [
            ('一般说明。术前诊断为“项目甲；项目乙”。\n其他栏目：背景',
                [dict(literal='术前诊断为“', position='inline')], ['项目甲', '项目乙']),
            ('一般说明。患者目前诊断明确：1. 项目甲 2. 项目乙\n其他栏目：背景',
                [dict(literal='患者目前诊断明确：', position='inline')], ['项目甲', '项目乙']),
            ('术前诊断：\n1. 项目甲\n2. 项目乙\n其他栏目：背景',
                [dict(literal='术前诊断：', position='line_start')], ['项目甲', '项目乙']),
        ]
        for text, starts, expected in cases:
            with self.subTest(text=text):
                spec = selection('COURSE_INFO', typed_body=False, headings=[])
                spec['raw_projection']['selectors'][0]['literal_starts'] = starts
                result = enumerate_text(text, data_type='COURSE_INFO', spec=spec)
                self.assertEqual(candidates(result), expected)
                self.assertFalse(unresolved(result))
                self.assert_original_coverage(text, result)

    def test_mixed_width_literal_heading_without_colon_is_explicit(self):
        for label in ('门（急)诊诊断', '门(急）诊诊断'):
            with self.subTest(label=label):
                text = label + ' 项目甲；项目乙\n其他栏目：背景'
                spec = selection(typed_body=False, headings=[label])
                result = enumerate_text(text, spec=spec)
                self.assertEqual(candidates(result), ['项目甲', '项目乙'])
                self.assertFalse(unresolved(result))
                self.assert_original_coverage(text, result)

    def test_numbered_continuation_crosses_only_declared_page_header(self):
        header = '# 第2页\n\n# 机构标题\n# 文书标题\n姓名：占位\n'
        text = '条目：\n1. 项目甲\n2. 项目乙\n' + header + '3. 项目丙\n4. 项目丁\n其他栏目：背景'
        spec = selection(typed_body=False, headings=['条目'])
        spec['raw_projection']['selectors'][0]['page_continuation'] = dict(
            page_marker='hash_zh_page', markdown_headers=True, field_labels=['姓名'])
        snapshot, directory = material(text, cuts=(text.index('# 第2页'),))
        snapshot['units'][0]['page_no'] = 1
        snapshot['units'][1]['page_no'] = 2
        result = owner.enumerate_source_rows(snapshot, directory, dict(selections=[spec]))
        self.assertEqual(candidates(result), ['项目甲', '项目乙', '项目丙', '项目丁'])
        self.assertFalse(unresolved(result))
        self.assert_original_coverage(text, result)
        self.assertTrue(any(p['reason']=='declared_page_continuation' for p in
            result['raw_projection_coverage'][0]['segments']))

    def test_hash_line_numbers_distinguish_adjoining_numeric_name_from_decimal(self):
        text = '# 12.2型项目甲\n# 13.2型项目乙\n# 14.测量值12.2单位'
        result = enumerate_text(text)
        self.assertEqual(candidates(result), ['2型项目甲', '2型项目乙', '测量值12.2单位'])
        self.assertFalse(unresolved(result))
        self.assert_original_coverage(text, result)
        decimal = enumerate_text('测量值12.2单位；剂量0.5单位')
        self.assertEqual(candidates(decimal), ['测量值12.2单位', '剂量0.5单位'])
        adjacent = enumerate_text('11.项目甲12.2型项目乙13.2型项目丙')
        self.assertEqual(candidates(adjacent), ['项目甲', '2型项目乙', '2型项目丙'])
        decimals = enumerate_text('12.2单位；13.2单位')
        self.assertEqual(candidates(decimals), ['12.2单位', '13.2单位'])

    def test_declared_stop_heading_without_colon_does_not_become_an_entry(self):
        text = '条目：\n1. 项目甲\n诊断依据\n病史和查体背景'
        spec = selection(typed_body=False, headings=['条目'])
        spec['raw_projection']['selectors'][0]['stop_headings'] = ['诊断依据']
        result = enumerate_text(text, spec=spec)
        self.assertEqual(candidates(result), ['项目甲'])
        self.assertFalse(unresolved(result))
        self.assertNotIn('病史和查体背景', ''.join(candidates(result)))
        self.assert_original_coverage(text, result)

    def test_out_of_order_numbering_keeps_the_whole_body_unknown(self):
        for text in ('1. 项目甲\n3. 项目丙\n2. 项目乙', '1. 项目甲 3. 项目丙 2. 项目乙'):
            with self.subTest(text=text):
                result = enumerate_text(text)
                self.assertFalse(candidates(result))
                self.assertEqual(unresolved(result), [text])
                self.assert_original_coverage(text, result)

    def test_mechanical_numbering_has_the_same_behavior_for_three_object_domains(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            with self.subTest(domain=domain):
                text = '1. 对象甲 2. 对象乙（未闭合 3. 对象丙'
                result = enumerate_text(text, data_type=domain, spec=selection(domain))
                self.assertEqual(candidates(result), ['对象甲', '对象丙'])
                self.assertEqual(unresolved(result), ['对象乙（未闭合'])
                self.assert_original_coverage(text, result)

    def test_unconfigured_multiline_and_attribute_values_remain_original(self):
        text = '项目甲 有\n项目乙 A01.1 1'
        result = enumerate_text(text)
        self.assertEqual(unresolved(result), [text])
        self.assertFalse(candidates(result))
        untouched = enumerate_text('项目甲 有 A01.1')
        self.assertEqual(candidates(untouched), ['项目甲 有 A01.1'])

    def test_old_raw_split_is_rejected_but_absent_opt_in_shape_stays_unchanged(self):
        spec = selection()
        spec['raw_projection']['split_version'] = 'explicit-source-boundaries/v1'
        with self.assertRaisesRegex(ValueError, 'projection_version'):
            SourceRows.model_validate(dict(selections=[spec]))
        old = deepcopy(spec)
        old.pop('raw_projection')
        self.assertNotIn('raw_projection', SourceRows.model_validate(dict(selections=[old])).model_dump()['selections'][0])

    def test_independent_eligible_scan_retains_parent_unknown_when_matcher_misses_scope(self):
        for policies, text in [
            (dict(headings=['条目']), '条目：\n1. 项目甲'),
            (dict(literal_starts=[dict(literal='明确列为：', position='inline')]), '背景。明确列为：1. 项目甲'),
            (dict(literal_starts=[dict(literal='明确列为：', position='inline_only')]), '背景。明确列为：1. 项目甲'),
        ]:
            with self.subTest(text=text):
                spec = declared(**dict(dict(typed_body=False, headings=[]), **policies))
                with patch.object(raw_owner, '_scopes', return_value=[]):
                    result = enumerate_text(text, spec=spec)
                self.assertFalse(candidates(result))
                self.assertEqual(unresolved(result), [text])
                self.assertEqual(len(result['all_rows']), 1)
                self.assert_original_coverage(text, result)
                self.assertTrue(any(p['reason']=='eligible_anchor_scope_unbound' for c in
                    result['raw_projection_coverage'] for p in c['segments']))

    def test_stop_heading_is_not_an_eligible_shorter_label(self):
        text = '诊断依据\n背景说明'
        result = enumerate_text(text, spec=declared(typed_body=False, headings=['诊断']))
        self.assertFalse(result['target_rows'])
        self.assertEqual(result['raw_projection_coverage'][0]['reason'], 'no_explicit_scope')

    def test_page_continuation_requires_marker_all_declared_lines_and_next_number(self):
        policy = dict(page_marker='hash_zh_page', markdown_headers=True, field_labels=['姓名'])
        for header in ('# 普通标题\n姓名：占位\n', '# 第2页\n未声明正文\n', '# 第2页\n未知字段：占位\n'):
            with self.subTest(header=header):
                text = '1. 项目甲\n' + header + '2. 项目乙'
                result = enumerate_text(text, spec=declared(page_continuation=policy))
                self.assertFalse(any(p['reason']=='declared_page_continuation' for c in
                    result['raw_projection_coverage'] for p in c['segments']))
                self.assert_original_coverage(text, result)

    def test_unconfirmed_page_header_retains_the_unknown_tail_and_does_not_resume_numbers(self):
        text = '条目：\n1. 项目甲\n2. 项目乙\n# 第2页\n未知字段：占位\n3. 项目丙\n4. 项目丁\n诊断依据\n背景说明'
        spec = declared(typed_body=False, headings=['条目'], stop_headings=['诊断依据'],
            page_continuation=dict(page_marker='hash_zh_page', markdown_headers=True, field_labels=['姓名']))
        result = enumerate_text(text, spec=spec)
        self.assertEqual(candidates(result), ['项目甲'])
        self.assertEqual(len(unresolved(result)), 1)
        self.assertTrue(unresolved(result)[0].startswith('2. 项目乙'))
        self.assertIn('3. 项目丙\n4. 项目丁', unresolved(result)[0])
        self.assertNotIn('诊断依据', unresolved(result)[0])
        self.assertTrue(any(p['reason']=='page_continuation_unconfirmed' for c in
            result['raw_projection_coverage'] for p in c['segments']))
        self.assert_original_coverage(text, result)

    def test_field_exclusion_preserves_an_independent_structured_field(self):
        fields = dict(diagnosis='1. 项目甲\n2. 项目乙', summary='叙述标签：背景')
        text = json.dumps(fields, ensure_ascii=False)
        spec = selection(fields=['diagnosis'], typed_body=False)
        spec['raw_projection']['selectors'].append(dict(data_types=['SYNTHETIC'], data_sources=[],
            fields=['summary'], typed_body=False, headings=[], exclude_reason='正文不在本次范围'))
        result = enumerate_text(text, raw=fields, spec=spec)
        self.assertEqual(candidates(result), ['项目甲', '项目乙'])
        self.assertFalse(unresolved(result))
        exclusions = [c for c in result['raw_projection_coverage'] if c.get('exclude_reason')]
        self.assertEqual([c['pointer'] for c in exclusions], ['/summary'])
        self.assert_original_coverage(text, result)

    def test_conflicting_include_and_exclude_scope_is_unknown_in_both_orders(self):
        for reverse in (False, True):
            spec = selection()
            duplicate = deepcopy(spec['raw_projection']['selectors'][0])
            duplicate['exclude_reason'] = '明确但相互冲突的声明'
            spec['raw_projection']['selectors'].append(duplicate)
            if reverse: spec['raw_projection']['selectors'].reverse()
            result = enumerate_text('项目甲', spec=spec)
            self.assertFalse(candidates(result))
            self.assertEqual(unresolved(result), ['项目甲'])
            self.assert_original_coverage('项目甲', result)


def live_result(text, *, data_type='PRESENT_ILLNESS_HISTORY', data_source='ADMISSION_RECORD'):
    asset = json.loads((Path(owner.__file__).resolve().parents[1] /
        'assets/record_source_description.json').read_text())
    live = next(source for source in asset['raw_entry_sources'] if source['id']=='raw_explicit_entries')
    spec = selection(data_type)
    spec['raw_projection'] = deepcopy(live['raw_projection'])
    # Explicitly prove the existing v2 configuration is valid before testing
    # enumeration. This file introduces no selector keys.
    SourceRows.model_validate(dict(selections=[spec]))
    snapshot, directory = material(text, data_type=data_type)
    snapshot['payload'].data[0]['data_source'] = data_source
    snapshot['payload'].raw['data'][0]['data_source'] = data_source
    return owner.enumerate_source_rows(snapshot, directory, dict(selections=[spec]))


class LiveInlineUnknownGap(unittest.TestCase):
    def test_live_present_history_inline_label_retains_parent_and_unknown(self):
        text = '普通叙述，诊断：项目甲。后续说明仍属原父范围'
        result = live_result(text)
        self.assertEqual(len(result['all_rows']), 1)
        self.assertEqual(len(result['target_rows']), 1)
        row = result['target_rows'][0]
        self.assertEqual(row['projection_state'], 'unresolved_block')
        self.assertEqual(row['parent_row_id'], result['all_rows'][0]['row_id'])
        self.assertEqual(row['raw_fields']['entry_text'], text[text.index('，诊断：'):])
        self.assertEqual(row['raw_identity']['physical_ranges'], [[text.index('，诊断：'), len(text)]])
        self.assertEqual(''.join(text[s['detail_start']:s['detail_end']] for s in row['sources']),
            row['raw_fields']['entry_text'])
        self.assertEqual(next(iter(result['objects'].values()))['source_status'], 'unknown')

    def test_literal_does_not_expand_to_an_undeclared_type_or_source(self):
        text = '普通叙述，诊断：项目甲。后续说明'
        for typ, origin in [('PRESENT_ILLNESS_HISTORY', 'COURSE_RECORD'),
                ('COURSE_INFO', 'ADMISSION_RECORD')]:
            with self.subTest(data_type=typ, data_source=origin):
                self.assertFalse(live_result(text, data_type=typ, data_source=origin)['target_rows'])

    def test_longer_labels_are_not_duplicate_short_inline_labels(self):
        text = '普通叙述，初步诊断：项目甲。另一处，检查诊断：项目乙。'
        self.assertFalse(live_result(text)['target_rows'])

    def test_reliable_line_heading_stays_explicit(self):
        result = live_result('初步诊断：\n1. 项目甲\n2. 项目乙')
        self.assertEqual([r['raw_fields']['entry_text'] for r in result['target_rows']], ['项目甲', '项目乙'])
        self.assertTrue(all(r['projection_state']=='candidate_entry' for r in result['target_rows']))

    def test_live_aux_and_present_keep_separate_parents_through_continuation_fields_to_eof(self):
        text = '普通叙述，诊断：争议段。句号后继续\n血\n常规示：续述一\n特\n殊染色结果：续述二直到原文末尾'
        snapshot, directory = material(text, data_type='PRESENT_ILLNESS_HISTORY', did='history-detail')
        extra, extra_directory = material(text, data_type='AUXILIARY_EXAMINATION', did='aux-detail')
        for current in (snapshot, extra):
            current['payload'].data[0]['data_source'] = 'ADMISSION_RECORD'
            current['payload'].raw['data'][0]['data_source'] = 'ADMISSION_RECORD'
        extra['payload'].data[0]['source_order'] = 1
        snapshot['payload'].data.extend(extra['payload'].data)
        snapshot['payload'].raw['data'].extend(extra['payload'].raw['data'])
        snapshot['units'].extend(extra['units'])
        directory['items'].extend(extra_directory['items'])
        spec = selection('PRESENT_ILLNESS_HISTORY')
        spec['data_types'].append('AUXILIARY_EXAMINATION')
        asset = json.loads((Path(owner.__file__).resolve().parents[1] /
            'assets/record_source_description.json').read_text())
        spec['raw_projection'] = deepcopy(asset['raw_entry_sources'][0]['raw_projection'])
        result = owner.enumerate_source_rows(snapshot, directory, dict(selections=[spec]))
        self.assertEqual(len(result['all_rows']), 2)
        self.assertEqual(len(result['objects']), 2)
        self.assertFalse(candidates(result))
        self.assertEqual(len(unresolved(result)), 2)
        parents = {row['detail_id']: row['row_id'] for row in result['all_rows']}
        for row in result['target_rows']:
            self.assertEqual(row['parent_row_id'], parents[row['detail_id']])
            self.assertEqual(row['raw_fields']['entry_text'], text[text.index('，诊断：'):])
            self.assertEqual(row['raw_identity']['physical_ranges'], [[text.index('，诊断：'), len(text)]])
            self.assertTrue(all(s['detail_id']==row['detail_id'] for s in row['sources']))
        self.assertFalse(live_result(text, data_type='AUXILIARY_EXAMINATION',
            data_source='COURSE_RECORD')['target_rows'])

    def test_live_discharge_disordered_inline_layout_retains_the_complete_parent_unknown(self):
        # Q7: this declared layout does not prove reliable per-entry order.
        text = '前置叙述 入院诊断：1.对象甲2.对象乙3.对象丙（未闭合\n# (急)血液分析（紫管）：\n检查原文'
        result = live_result(text, data_type='DISCHARGE_INFO', data_source='DISCHARGE_RECORD')
        self.assertFalse(candidates(result))
        self.assertEqual(unresolved(result), [text])
        row = result['target_rows'][0]
        self.assertEqual(row['parent_row_id'], result['all_rows'][0]['row_id'])
        self.assertEqual(row['raw_identity']['physical_ranges'], [[0, len(text)]])
        self.assertFalse(live_result(text, data_type='DISCHARGE_INFO',
            data_source='ADMISSION_RECORD')['target_rows'])
        self.assertFalse(live_result(text, data_type='AUXILIARY_EXAMINATION',
            data_source='DISCHARGE_RECORD')['target_rows'])

    def test_live_discharge_line_headings_remain_one_explicit_scope(self):
        for prefix in ('', ' \t', '# '):
            with self.subTest(prefix=prefix):
                result = live_result(prefix+'入院诊断：\n1.对象甲\n2.对象乙',
                    data_type='DISCHARGE_INFO', data_source='DISCHARGE_RECORD')
                self.assertEqual(candidates(result), ['对象甲', '对象乙'])
                self.assertFalse(unresolved(result))
                self.assertTrue(all(len(row['source_scope_ids'])==1 for row in result['target_rows']))

    def test_live_cover_table_headers_keep_rows_but_pathology_column_is_outside_scope(self):
        for heading in ('出院诊断 疾病编码 病情 入院 出院诊 断 疾病编码 入病照惰', '出院诊断 入院病情'):
            with self.subTest(heading=heading):
                bare = live_result(heading, data_type='BASIC_INFO', data_source='CASE_COVER')
                self.assertFalse(bare['target_rows'])
                self.assertTrue(bare['raw_projection_coverage'])
                result = live_result(heading+'\n对象甲 有\n对象乙 A01.1 1',
                    data_type='BASIC_INFO', data_source='CASE_COVER')
                self.assertEqual(candidates(result), ['对象甲', '对象乙'])
                self.assertFalse(unresolved(result))
        excluded = live_result('病理诊断 - 疾病编码\n对象甲 有\n对象乙 A01.1 1',
            data_type='BASIC_INFO', data_source='CASE_COVER')
        self.assertFalse(excluded['target_rows'])
        self.assertTrue(any(c.get('exclude_reason') for c in excluded['raw_projection_coverage']))


class DeclaredRetainUnknown(unittest.TestCase):
    def test_retain_unknown_is_a_strict_boolean(self):
        for value in (None, 0, 1, 'true', [], {}):
            with self.subTest(value=value):
                spec = declared(retain_unknown=value)
                with self.assertRaisesRegex(ValueError, 'retain_unknown_invalid'):
                    raw_owner.validate_projection(spec['raw_projection'])
        for value in (False, True):
            spec = declared(retain_unknown=value)
            self.assertIs(raw_owner.validate_projection(spec['raw_projection']), spec['raw_projection'])

    def test_three_domains_keep_the_declared_unknown_and_do_not_expand_the_literal_or_source(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            with self.subTest(domain=domain):
                spec = selection(domain, typed_body=False, headings=[])
                first = spec['raw_projection']['selectors'][0]
                first.update(data_sources=['EXPLICIT_SOURCE'],
                    literal_starts=[dict(literal='，条目：', position='inline')],
                    stop_headings=['诊断依据'], retain_unknown=True)
                second = deepcopy(first)
                second.update(literal_starts=[], headings=['可靠条目'], retain_unknown=False)
                spec['raw_projection']['selectors'].append(second)
                prefix = '背景，条目：1.对象甲2.对象乙。句号后仍属范围\n血\n常规示：续述一\n特\n殊染色结果：续述二'
                for suffix, boundary in [
                        ('\n诊断依据\n说明内容\n可靠条目：\n1.对象丙', '诊断依据'),
                        ('\n可靠条目：\n1.对象丙', '可靠条目'), ('', None)]:
                    with self.subTest(boundary=boundary):
                        text = prefix + suffix
                        end = text.index(boundary) if boundary else len(text)
                        result = enumerate_text(text, data_type=domain, spec=spec)
                        self.assertEqual(candidates(result), ['对象丙'] if boundary else [])
                        self.assertEqual(unresolved(result), [text[text.index('，条目：'):end]])
                        row = next(r for r in result['target_rows'] if r['projection_state']=='unresolved_block')
                        self.assertEqual(row['parent_row_id'], result['all_rows'][0]['row_id'])
                        self.assertEqual(row['raw_identity']['physical_ranges'], [[text.index('，条目：'), end]])
                        self.assertEqual(''.join(text[s['detail_start']:s['detail_end']] for s in row['sources']),
                            row['raw_fields']['entry_text'])

                text_false = '背景，条目：1.对象甲2.对象乙'
                first['retain_unknown'] = False
                explicit = enumerate_text(text_false, data_type=domain, spec=spec)
                self.assertEqual(candidates(explicit), ['对象甲', '对象乙'])
                self.assertFalse(unresolved(explicit))
                first['retain_unknown'] = True
                self.assertFalse(enumerate_text('背景，完整条目：1.对象甲', data_type=domain, spec=spec)['target_rows'])
                snapshot, directory = material(text_false, data_type=domain)
                snapshot['payload'].data[0]['data_source'] = 'OTHER_SOURCE'
                snapshot['payload'].raw['data'][0]['data_source'] = 'OTHER_SOURCE'
                self.assertFalse(owner.enumerate_source_rows(snapshot, directory,
                    dict(selections=[spec]))['target_rows'])


class AutomaticStopGap(unittest.TestCase):
    def test_three_domains_keep_disputed_colon_line_and_following_numbered_child(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            for label in ('续述（限定）', '续述，限定'):
                with self.subTest(domain=domain, label=label):
                    disputed = label + '：争议原文继续保留\n'
                    text = '条目：\n1. 对象甲\n' + disputed + '2. 对象乙\n签名栏：签名内容\n3. 栏目外原文'
                    spec = selection(domain, typed_body=False, headings=['条目'])
                    # No new schema attribute is involved in this coverage red.
                    SourceRows.model_validate(dict(selections=[spec]))
                    snapshot, directory = material(text, data_type=domain,
                        cuts=(text.index(label), text.index('2. 对象乙')))
                    result = owner.enumerate_source_rows(snapshot, directory, dict(selections=[spec]))
                    unknown = [row for row in result['target_rows'] if row['projection_state']=='unresolved_block']
                    self.assertEqual(len(result['all_rows']), 1)
                    self.assertTrue(unknown, 'the disputed source line must retain a parent-backed unknown')
                    self.assertIn(disputed, ''.join(row['raw_fields']['entry_text'] for row in unknown))
                    self.assertEqual([row['raw_fields']['entry_text'] for row in result['target_rows']
                        if row['projection_state']=='candidate_entry'], ['对象甲', '对象乙'])
                    self.assertFalse(any('签名内容' in row['raw_fields']['entry_text'] or
                        '栏目外原文' in row['raw_fields']['entry_text'] for row in result['target_rows']))
                    for row in result['target_rows']:
                        self.assertEqual(row['parent_row_id'], result['all_rows'][0]['row_id'])
                        self.assertEqual(''.join(text[source['detail_start']:source['detail_end']]
                            for source in row['sources']), row['raw_fields']['entry_text'])


class InlineOnlyLabels(unittest.TestCase):
    def test_inline_only_is_a_finite_position_without_changing_old_positions(self):
        for value in ('inline_only ', 'sentence', True, None, 1):
            with self.subTest(value=value):
                spec = declared(typed_body=False,
                    literal_starts=[dict(literal='条目：', position=value)])
                with self.assertRaisesRegex(ValueError, 'literal_start_invalid'):
                    raw_owner.validate_projection(spec['raw_projection'])
        for value in ('inline', 'line_start', 'inline_only'):
            spec = declared(typed_body=False, literal_starts=[dict(literal='条目：', position=value)])
            self.assertIs(raw_owner.validate_projection(spec['raw_projection']), spec['raw_projection'])

    def test_three_domains_inline_only_requires_body_before_the_marker(self):
        for domain in ('MEDICATION', 'CHARGE', 'LABORATORY'):
            with self.subTest(domain=domain):
                spec = selection(domain, typed_body=False, headings=['条目'])
                inline = deepcopy(spec['raw_projection']['selectors'][0])
                inline.update(headings=[], literal_starts=[dict(literal='条目：', position='inline_only')])
                spec['raw_projection']['selectors'].append(inline)
                result = enumerate_text('正文 条目：1.对象甲2.对象乙3.对象丙（未闭合',
                    data_type=domain, spec=spec)
                self.assertEqual(candidates(result), ['对象甲', '对象乙'])
                self.assertEqual(unresolved(result), ['对象丙（未闭合'])
                for prefix in ('', ' \t', '## \t'):
                    text = prefix+'条目：\n1.对象甲\n2.对象乙'
                    line = enumerate_text(text, data_type=domain, spec=spec)
                    self.assertEqual(candidates(line), ['对象甲', '对象乙'])
                    self.assertFalse(unresolved(line))
                    self.assertTrue(all(len(row['source_scope_ids'])==1 for row in line['target_rows']))
                only = deepcopy(spec)
                only['raw_projection']['selectors'] = [inline]
                for prefix in ('', ' \t', '## \t', '#\u3000'):
                    self.assertFalse(enumerate_text(prefix+'条目：1.对象甲',
                        data_type=domain, spec=only)['target_rows'])


if __name__ == '__main__':
    unittest.main()
