"""Synthetic grammar tests; opt-in frozen data stays outside the repository."""
import copy
import importlib.util
import json
from pathlib import Path
import unittest

from app.services.patient_record_medication_projection import catalog_from_text, parse_cell, project_medications
from tests.support.patient_record_real_fixture import resolve_real_fixture

CATALOG = catalog_from_text('甲药\n乙药\n溶媒\n', '别名甲|甲药\n')
ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('medication_score', ROOT / 'tasks/patient-record-platform/evaluation/medication/score_medication.py')
scoring = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scoring)


def row(n, text, *, doc='d', page=1, fields=None, **kwargs):
    return {'document_id': doc, 'unit_id': f'{page}:table', 'page_no': page, 'row_no': n,
            'name_raw': text, 'cells': ['', '', text], 'fields': fields or {}, 'order_type': 'temporary', **kwargs}


def snapshot(*rows):
    return {'version_id': 'v', 'parse_run_id': 'p', 'generation_id': 'g', 'file_sha256': 'h', 'rows': list(rows), 'facts': []}


class ProjectionTests(unittest.TestCase):
    def project(self, *rows):
        return project_medications(snapshot(*rows), CATALOG)

    def test_three_partitions_unknown_is_not_non_drug(self):
        p = self.project(row(1, '甲药 1 mg'), row(2, '普通饮食'), row(3, '未知项目'))
        self.assertEqual([len(p[b]) for b in ('items', 'excluded_items', 'unresolved_items')], [1, 1, 1])
        self.assertEqual(len(p['row_decisions']), 3)

    def test_restricted_alias_no_substring_acceptance(self):
        p = self.project(row(1, '别名甲 1 mg'), row(2, '甲药检查'), row(3, '甲药皮试 1 mg'))
        self.assertEqual(len(p['items']), 1)
        self.assertEqual(len(p['unresolved_items']), 2)

    def test_unknown_drug_recognised_by_order_grammar(self):
        p = self.project(row(1, '未知复方注射液 200 ml iv drip'))
        i = p['items'][0]
        self.assertEqual(i['name'], '未知复方注射液')
        self.assertEqual(i['classification_reason'], 'order_grammar')
        self.assertEqual(p['row_decisions'][0]['reason'], 'order_grammar')
        self.assertIsNone(i['canonical_name'])
        self.assertIsNone(i['drug_code'])

    def test_reviewable_dosage_forms_and_injection_prefix(self):
        names = ['未知药' + f for f in ('注射液', '注射剂', '片', '胶囊', '颗粒',
                 '口服液', '口服溶液', '混悬液', '乳膏', '软膏', '气雾剂', '栓',
                 '滴眼液', '溶液', '滴剂')]
        names += ['注射用未知药', '注射用未知药(商品名)']
        for name in names:
            with self.subTest(name=name):
                p = self.project(row(1, name + ' 1 mg im'))
                self.assertEqual(p['row_decisions'][0]['classification'], 'drug')
                self.assertEqual(p['items'][0]['name'], name)

    def test_form_without_local_dose_unit_or_route_stays_undetermined(self):
        for raw in ('未知药注射液', '未知药注射液 iv drip', '未知药注射液 1 ml',
                    '未知药注射液 1 iv', '未知药注射液 1 xyz iv', '未知药注射液 0.0 1m g iv'):
            with self.subTest(raw=raw):
                self.assertEqual(self.project(row(1, raw))['row_decisions'][0]['classification'], 'undetermined')

    def test_grammar_never_borrows_group_or_fact_usage(self):
        p = self.project(row(1, '未知药注射液 1 ml ┓'), row(2, '甲药 1 mg iv ┛'))
        self.assertEqual(p['row_decisions'][0]['classification'], 'undetermined')
        s = snapshot(row(1, '未知药注射液'))
        s['facts'] = [{'generation_id': 'g', 'occurrence_id': 'o', 'fact_id': 'f',
                      'quality': 'parsed', 'payload': {'fields': {'dose': '1', 'unit': 'ml', 'route': 'iv'}},
                      'sources': [{'document_id': 'd', 'unit_id': '1:table', 'page_no': 1, 'row_no': 1}]}]
        p = project_medications(s, CATALOG)
        self.assertEqual(p['row_decisions'][0]['classification'], 'undetermined')

    def test_explicit_same_row_columns_must_be_parseable(self):
        p = self.project(row(1, '未知药注射液', fields={'dose': '1', 'unit': 'ml', 'route': 'iv'}))
        self.assertEqual(p['row_decisions'][0]['classification'], 'drug')
        for fields in ({'dose': '未知', 'unit': 'ml', 'route': 'iv'},
                       {'dose': '1', 'unit': '未知', 'route': 'iv'},
                       {'dose': '1', 'unit': 'ml', 'route': '未知'}):
            with self.subTest(fields=fields):
                p = self.project(row(1, '未知药注射液', fields=fields))
                self.assertEqual(p['row_decisions'][0]['classification'], 'undetermined')

    def test_form_like_characters_in_non_drug_not_accepted(self):
        p = self.project(row(1, '注射液检查 1 ml iv'), row(2, '未知药注射液安排 1 ml iv'))
        self.assertEqual([d['classification'] for d in p['row_decisions']], ['non_drug', 'undetermined'])
        for name in ('注射液', '注射用', '未知药颗粒(商品名', '某注射液附注'):
            with self.subTest(name=name):
                p = self.project(row(1, name + ' 1 ml iv'))
                self.assertEqual(p['row_decisions'][0]['classification'], 'undetermined')

    def test_surgery_arrangements_are_non_drug(self):
        for raw in ('拟定于[某日][全身麻醉]下行[某切除术\n]', '拟行某切除术'):
            with self.subTest(raw=raw):
                p = self.project(row(1, raw))
                self.assertEqual(p['row_decisions'][0]['classification'], 'non_drug')
                self.assertEqual(p['row_decisions'][0]['reason'], 'surgery_arrangement')

    def test_surgery_conflict_checks_entire_row(self):
        for raw in ('未知药注射液 1 ml iv 拟行某切除术',
                    '甲药 1 mg iv 拟定于某日下行某切除术',
                    '拟行某切除术使用甲药'):
            with self.subTest(raw=raw):
                p = self.project(row(1, raw))
                self.assertEqual(p['row_decisions'][0]['classification'], 'undetermined')
                self.assertEqual(p['row_decisions'][0]['reason'], 'drug_non_drug_conflict')

    def test_non_drug_rule_conflicts_with_complete_grammar(self):
        p = self.project(row(1, '检测未知药注射液 1 ml iv'))
        self.assertEqual(p['row_decisions'][0]['reason'], 'drug_non_drug_conflict')

    def test_partial_catalog_match_never_becomes_canonical(self):
        catalog = catalog_from_text('甲药注射液\n', '')
        p = project_medications(snapshot(row(1, '甲药注射液未知复方注射液 1 ml iv')), catalog)
        self.assertEqual(p['items'][0]['classification_reason'], 'order_grammar')
        self.assertIsNone(p['items'][0]['canonical_name'])
        self.assertEqual(p['items'][0]['name'], '甲药注射液未知复方注射液')

    def test_catalog_unmatched_preserved_in_item_and_output_issues(self):
        p = self.project(row(1, '未知药胶囊 1 粒 po'))
        i = p['items'][0]
        self.assertIn('catalog_unmatched', i['issues'])
        self.assertIn({'item_id': i['item_id'], 'code': 'catalog_unmatched'}, p['issues'])
        self.assertEqual(i['quality'], 'needs_review')

    def test_catalog_exact_match_keeps_its_basis(self):
        catalog = catalog_from_text('甲药注射液\n', '')
        p = project_medications(snapshot(row(1, '甲药注射液 1 ml iv')), catalog)
        self.assertEqual(p['items'][0]['canonical_name'], '甲药注射液')
        self.assertEqual(p['items'][0]['classification_reason'], 'catalog_exact_or_restricted_alias')
        self.assertNotIn('catalog_unmatched', p['items'][0]['issues'])

    def test_grammar_member_enables_existing_explicit_group_usage(self):
        p = self.project(row(1, '溶媒 100 ml ┓'), row(2, '注射用未知药 1 u iv drip ┛'))
        solvent, drug = p['items']
        self.assertEqual(solvent['route'], 'iv drip')
        self.assertEqual(solvent['field_quality']['route'], 'explicit_inheritance')
        self.assertEqual(solvent['field_sources']['route'][-1]['row_no'], 2)
        self.assertEqual(solvent['dose'], '100')
        self.assertEqual(drug['dose'], '1')
        self.assertIn('catalog_unmatched', drug['issues'])

    def test_thick_group_each_drug_and_shared_usage(self):
        p = self.project(row(1, '溶媒 100 ml ┓'), row(2, '甲药 1.5 g iv\n┛\ndrip bid'))
        a, b = p['items']
        self.assertEqual(a['group_id'], b['group_id'])
        self.assertEqual((a['dose'], b['dose']), ('100', '1.5'))
        self.assertEqual((a['route'], a['frequency']), ('iv drip', 'bid'))
        self.assertEqual(len(a['field_sources']['route']), 2)
        self.assertEqual(a['field_quality']['route'], 'explicit_inheritance')

    def test_closed_group_with_catalog_gap_inherits_warns_and_keeps_sources(self):
        for middle in (False, True):
            with self.subTest(gap_is_middle=middle):
                rows = [row(1, '甲药 1 mg ┓'), row(2, '未知候选 2 mg im ' + ('│' if middle else 'bid ┛'))]
                if middle:
                    rows.append(row(3, '乙药 3 mg im bid ┛'))
                p = self.project(*rows)
                a, gap = p['items'][0], p['unresolved_items'][0]
                self.assertEqual(gap['classification_reason'], 'catalog_gap')
                self.assertEqual(gap['classification'], 'undetermined')
                self.assertIsNone(gap['canonical_name'])
                self.assertEqual((a['route'], a['frequency']), ('im', 'bid'))
                self.assertIn('inherited_from_unresolved_member', a['issues'])
                self.assertNotIn('group_scope_ambiguous', a['issues'])
                for field in ('route', 'frequency'):
                    self.assertEqual(a['field_quality'][field], 'explicit_inheritance')
                    refs = a['field_sources'][field]
                    self.assertEqual([s['row_no'] for s in refs], [1, len(rows)])
                    self.assertEqual(refs[-1]['inherited_from'], (p['items'][-1] if middle else gap)['item_id'])
                    self.assertEqual(refs[-1]['issue'], 'inherited_from_unresolved_member')
                if middle:
                    self.assertEqual(gap['frequency'], 'bid')
                    self.assertIn('inherited_from_unresolved_member', gap['issues'])
                    self.assertEqual(gap['field_quality']['frequency'], 'explicit_inheritance')
                    self.assertEqual([s['row_no'] for s in gap['field_sources']['frequency']], [2, 3])
                else:
                    self.assertNotIn('inherited_from_unresolved_member', gap['issues'])

    def test_catalog_gap_does_not_enable_unclear_group_inheritance(self):
        cases = [
            [row(1, '甲药 1 mg ┓'), row(2, '未知候选 2 mg im bid')],
            [row(1, '甲药 1 mg ┓'), row(2, '未知候选 2 mg im bid ┘')],
            [row(1, '甲药 1 mg ┓'), row(2, '未知候选 2 mg im bid ┛', page=2)],
            [row(1, '甲药 1 mg ┓', fields={'start_time': '10:00'}),
             row(2, '未知候选 2 mg im bid ┛', fields={'start_time': '11:00'})],
            [row(1, '甲药 1 mg ┓'), row(2, '未知候选 2 mg im bid ┛', structure_defect=True)],
        ]
        for rows in cases:
            with self.subTest(rows=rows):
                p = self.project(*rows)
                a = p['items'][0]
                self.assertEqual(p['unresolved_items'][0]['classification_reason'], 'catalog_gap')
                self.assertIsNone(a['route'])
                self.assertIsNone(a['frequency'])
                self.assertNotIn('inherited_from_unresolved_member', a['issues'])
                self.assertNotIn('route', a['field_sources'])

    def test_other_unresolved_member_still_blocks_group_inheritance(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(2, '未知项目 │'), row(3, '乙药 2 mg im bid ┛'))
        self.assertIsNone(p['items'][0]['route'])
        self.assertNotEqual(p['unresolved_items'][0]['classification_reason'], 'catalog_gap')

    def test_both_thin_pairs(self):
        for start, end in (('┐', '┘'), ('┌', '└')):
            p = self.project(row(1, '甲药 1 mg ' + start), row(2, '乙药 2 mg im st ' + end))
            self.assertEqual(p['items'][0]['route'], 'im')

    def test_full_document_sort_cross_work_package(self):
        p = self.project(row(41, '乙药 2 mg im st ┛'), row(40, '甲药 1 mg ┓'))
        self.assertEqual(p['items'][0]['group_member_index'], 0)
        self.assertEqual(p['items'][0]['route'], 'im')

    def test_same_time_never_groups(self):
        p = self.project(row(1, '甲药 1 mg', fields={'start_time': '2020-01-01 10:00'}), row(2, '乙药 2 mg im st', fields={'start_time': '2020-01-01 10:00'}))
        self.assertIsNone(p['items'][0]['group_id'])
        self.assertIsNone(p['items'][0]['route'])

    def test_explicit_values_conflict_stops_inheritance(self):
        p = self.project(row(1, '甲药 1 mg po ┓'), row(2, '乙药 2 mg im bid ┛'))
        self.assertIsNone(p['items'][0]['frequency'])
        self.assertIn('conflicting_sources', p['items'][0]['issues'])

    def test_partial_suffix_cannot_be_shared(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(2, '乙药 2 mg im mystery ┛'))
        self.assertIsNone(p['items'][0]['route'])
        self.assertIn('group_scope_ambiguous', p['items'][0]['issues'])

    def test_missing_closer_no_inheritance(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(2, '乙药 2 mg im bid'))
        self.assertIn('group_unclosed', p['items'][0]['issues'])
        self.assertIsNone(p['items'][0]['route'])

    def test_wrong_pair_no_inheritance(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(2, '乙药 2 mg im bid ┘'))
        self.assertIn('group_scope_ambiguous', p['items'][0]['issues'])
        self.assertIsNone(p['items'][0]['route'])

    def test_nested_no_inheritance(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(2, '乙药 2 mg ┓'), row(3, '溶媒 3 ml im bid ┛'))
        self.assertIsNone(p['items'][0]['route'])
        self.assertIn('group_scope_ambiguous', p['items'][1]['issues'])

    def test_cross_document_never_groups(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(2, '乙药 2 mg im bid ┛', doc='other'))
        self.assertIsNone(p['items'][0]['route'])
        self.assertIsNone(p['items'][1]['group_id'])

    def test_cross_page_requires_continuation_evidence(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(1, '乙药 2 mg im bid ┛', page=2))
        self.assertIsNone(p['items'][0]['route'])
        q = self.project(row(1, '甲药 1 mg ┓'), row(1, '乙药 2 mg im bid ┛', page=2, continues_group=True))
        self.assertEqual(q['items'][0]['route'], 'im')

    def test_cell_wrap_joins_chinese_tokens_preserving_original_cell(self):
        raw = '甲药 1 mg 穴位注\n射 qd'
        p = self.project(row(1, raw), row(2, '乙药 2 mg po bid'))
        self.assertEqual(p['items'][0]['route'], '穴位注射')
        self.assertEqual(p['items'][0]['name_raw'], raw)
        self.assertEqual(p['items'][0]['sources'][0]['excerpt'], raw)
        self.assertNotIn('unparsed_administration_suffix', p['items'][0]['issues'])
        self.assertEqual(p['items'][1]['route'], 'po')

    def test_cell_wrap_never_joins_rows_or_repairs_numeric_noise(self):
        p = self.project(row(1, '甲药 1 mg 穴位注'), row(2, '射 qd'))
        self.assertIsNone(p['items'][0]['route'])
        self.assertIn('unparsed_administration_suffix', p['items'][0]['issues'])
        self.assertIsNone(parse_cell('甲药 0.0\n1m\ng')['dose'])

    def page_group_snapshot(self):
        s = snapshot(row(9, '甲药 1 mg ┓'), row(2, '乙药 2 mg im bid ┛', page=2))
        header = ['日期', '时间', '医嘱内容', '医师签名', '护士签名', '执行时间']
        s['documents'] = [dict(document_id='d', document_type='临时医嘱单', unit_ids=['1:table', '2:table'])]
        s['units'] = [dict(unit_id=f'{p}:table', page_no=p, unit_type='table',
                           table_ref={'raw_structure': {'rows': [header.copy(), ['', '', raw, '', '', '']]}})
                      for p, raw in ((1, '甲药 1 mg ┓'), (2, '乙药 2 mg im bid ┛'))]
        for r in s['rows']:
            r.update(cells=['', '', r['name_raw'], '', '', ''], structure_defect=False)
        return s

    def test_clear_page_boundary_group_has_both_page_field_sources(self):
        p = project_medications(self.page_group_snapshot(), CATALOG)
        a, b = p['items']
        self.assertEqual((a['route'], a['frequency']), ('im', 'bid'))
        self.assertEqual(a['group_id'], b['group_id'])
        self.assertEqual([(s['page_no'], s['row_no']) for s in a['field_sources']['route']], [(1, 9), (2, 2)])
        self.assertNotIn('group_unclosed', a['issues'])

    def test_clear_page_group_with_catalog_gap_inherits_and_warns(self):
        s = self.page_group_snapshot()
        raw = '未知候选 2 mg im bid ┛'
        s['rows'][1]['name_raw'] = s['rows'][1]['cells'][2] = raw
        s['units'][1]['table_ref']['raw_structure']['rows'][1][2] = raw
        p = project_medications(s, CATALOG)
        a, gap = p['items'][0], p['unresolved_items'][0]
        self.assertEqual(gap['classification_reason'], 'catalog_gap')
        self.assertEqual((a['route'], a['frequency']), ('im', 'bid'))
        self.assertEqual(a['group_id'], gap['group_id'])
        self.assertIn('inherited_from_unresolved_member', a['issues'])
        for field in ('route', 'frequency'):
            refs = a['field_sources'][field]
            self.assertEqual([(r['page_no'], r['row_no']) for r in refs], [(1, 9), (2, 2)])
            self.assertEqual(refs[-1]['inherited_from'], gap['item_id'])
        self.assertNotIn('group_unclosed', a['issues'])

    def test_unclear_page_boundary_stays_unclosed(self):
        for defect in ('layout', 'missing_layout', 'ownership', 'page_gap', 'wrong_pair', 'intervening_row', 'structure'):
            with self.subTest(defect=defect):
                s = self.page_group_snapshot()
                if defect == 'layout': s['units'][1]['table_ref']['raw_structure']['rows'][0][5] = '停止时间'
                elif defect == 'missing_layout': s['units'][1].pop('table_ref')
                elif defect == 'ownership': s['documents'].append(copy.deepcopy(s['documents'][0]))
                elif defect == 'page_gap': s['rows'][1]['page_no'] = s['units'][1]['page_no'] = 3
                elif defect == 'wrong_pair': s['rows'][1]['name_raw'] = '乙药 2 mg im bid ┘'
                elif defect == 'intervening_row': s['rows'].insert(1, row(10, '普通饮食'))
                else: s['rows'][1]['structure_defect'] = True
                p = project_medications(s, CATALOG)
                self.assertIsNone(p['items'][0]['route'])
                self.assertIn('group_unclosed', p['items'][0]['issues'])

    def test_time_conflict_stops_group_usage(self):
        p = self.project(row(1, '甲药 1 mg ┓', fields={'start_time': '2020-01-01 10:00'}), row(2, '乙药 2 mg im st ┛', fields={'start_time': '2020-01-01 11:00'}))
        self.assertIsNone(p['items'][0]['route'])
        self.assertIn('group_scope_ambiguous', p['items'][1]['issues'])

    def test_non_drug_inside_group_blocks_inheritance(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(2, '普通饮食'), row(3, '乙药 2 mg im bid ┛'))
        self.assertIsNone(p['items'][0]['route'])
        self.assertEqual(len(p['row_decisions']), 3)

    def test_suffix_orders_relative_and_purpose(self):
        for raw in ('甲药 1 u im 术前30min', '甲药 1 u 术前30min im'):
            p = parse_cell(raw)
            self.assertEqual((p['name'], p['dose'], p['unit'], p['route'], p['frequency']), ('甲药', '1', 'u', 'im', '术前30min'))
            self.assertEqual(p['issues'], [])
        p = parse_cell('甲药 10 ml 造影用')
        self.assertIsNone(p['frequency'])
        self.assertEqual(p['administration_note'], '造影用')

    def test_explicit_suffix_continuation_not_new_drug(self):
        p = self.project(row(1, '甲药 1 mg ┓'), row(2, '乙药 2 mg │'), row(3, '│ im bid ┛'))
        self.assertEqual(len(p['items']), 2)
        self.assertEqual(len(p['row_decisions']), 3)
        self.assertEqual(p['items'][0]['route'], 'im')
        self.assertEqual(p['items'][0]['field_sources']['route'][-1]['row_no'], 3)

    def test_dose_continuation_no_dose_transfer(self):
        p = self.project(row(1, '甲药 ┓'), row(2, '│ 1 mg'), row(3, '乙药 2 mg im st ┛'))
        self.assertEqual(p['items'][0]['dose'], '1')
        self.assertEqual(p['items'][0]['field_sources']['dose'][0]['row_no'], 2)
        self.assertEqual(p['items'][1]['dose'], '2')

    def test_noise_no_numeric_repair_and_raw_preserved(self):
        p = parse_cell('甲药 0.0 1m g/kg')
        self.assertIsNone(p['dose'])
        self.assertIn('dose_unit_noise', p['issues'])
        self.assertEqual(p['name_raw'], '甲药 0.0 1m g/kg')

    def test_independent_column_conflict_exposed(self):
        p = self.project(row(1, '甲药 1 mg im', fields={'route': 'po'}))
        self.assertEqual(p['items'][0]['route'], 'po')
        self.assertEqual(p['items'][0]['route_raw'], 'po')
        self.assertIn('conflicting_sources', p['items'][0]['issues'])

    def test_perkg_not_converted(self):
        p = self.project(row(1, '甲药 0.1 mg/kg im'))
        self.assertEqual(p['items'][0]['dose'], '0.1')
        self.assertEqual(p['items'][0]['dose_kind'], 'per_kg')

    def test_duplicate_real_rows_preserved_input_immutable(self):
        s = snapshot(row(1, '甲药 1 mg'), row(2, '甲药 1 mg'))
        before = copy.deepcopy(s)
        p = project_medications(s, CATALOG)
        self.assertEqual(len(p['items']), 2)
        self.assertNotEqual(p['items'][0]['item_id'], p['items'][1]['item_id'])
        self.assertEqual(s, before)
        self.assertEqual(p, project_medications(s, CATALOG))

    def test_duplicate_input_identity_rejected(self):
        with self.assertRaises(ValueError):
            self.project(row(1, '甲药'), row(1, '甲药'))

    def test_all_sources_and_needs_review_kept(self):
        s = snapshot(row(1, '甲药 1 mg'))
        source = {'document_id': 'd', 'unit_id': '1:table', 'page_no': 1, 'row_no': 1, 'source_id': 's', 'version_id': 'v'}
        s['facts'] = [{'generation_id': 'g', 'occurrence_id': 'o', 'fact_id': 'f', 'quality': 'needs_review', 'payload': {'fields': {'name': '甲药 1 mg'}}, 'sources': [source, dict(source, page_no=9, unit_id='9:t', source_id='s2')]}]
        p = project_medications(s, CATALOG)
        self.assertEqual(p['items'][0]['quality'], 'needs_review')
        ids = {s.get('source_id') for b in ('items', 'unresolved_items') for i in p[b] for s in i['sources']}
        self.assertTrue({'s', 's2'} <= ids)
        self.assertTrue(p['unresolved_items'])

    def test_stale_source_rejected(self):
        s = snapshot()
        s['facts'] = [{'sources': [{'version_id': 'other'}]}]
        with self.assertRaises(ValueError):
            project_medications(s, CATALOG)


class ScoringTests(unittest.TestCase):
    def setup_case(self):
        s = snapshot(row(1, '甲药 1 mg im'))
        p = project_medications(s, CATALOG)
        member = {k: p['items'][0].get(k) for k in scoring.FIELDS}
        g = {'version_id': 'v', 'file_sha256': 'h', 'rows': [{'page': 1, 'row_no': 1, 'source_role': 'order', 'classification': 'drug', 'members': [member]}]}
        return g, p, s

    def test_missing_gold_field_is_wrong(self):
        g, p, s = self.setup_case()
        del p['items'][0]['dose']
        m = scoring.score(g, p, s)['by_source']['order']
        self.assertEqual(m['field_accuracy']['numerator'], m['field_accuracy']['denominator'] - 1)
        self.assertEqual(m['required_field_coverage']['numerator'], m['required_field_coverage']['denominator'] - 1)

    def test_unresolved_fields_score_separately_from_recall(self):
        g, p, s = self.setup_case()
        i = p['items'].pop()
        i['classification'] = 'undetermined'
        p['unresolved_items'].append(i)
        p['row_decisions'][0]['classification'] = 'undetermined'
        r = scoring.score(g, p, s)
        self.assertEqual(r['by_source']['order']['drug_recall']['numerator'], 0)
        self.assertEqual(r['by_source']['order']['field_accuracy']['rate'], 1)
        self.assertFalse(r['numerical_target_met'])

    def test_missing_unresolved_field_is_still_wrong(self):
        g, p, s = self.setup_case()
        i = p['items'].pop()
        del i['dose']
        p['unresolved_items'].append(i)
        r = scoring.score(g, p, s)['by_source']['order']['field_accuracy']
        self.assertEqual(r['numerator'], r['denominator'] - 1)

    def test_inherited_field_wrong_row_is_error(self):
        g, p, s = self.setup_case()
        g['rows'][0]['members'][0]['field_sources'] = {'route': [{'page': 1, 'row_no': 1}]}
        p['items'][0]['field_sources']['route'][0].update(row_no=2, inherited_from='other')
        r = scoring.score(g, p, s)
        self.assertGreater(r['hard_gates']['group_cross_contamination'], 0)
        self.assertLess(r['by_source']['order']['field_accuracy']['rate'], 1)

    def test_extra_field_is_wrong(self):
        g, p, s = self.setup_case()
        p['items'][0]['frequency'] = 'bid'
        r = scoring.score(g, p, s)
        self.assertGreater(r['hard_gates']['unflagged_critical_errors'], 0)
        self.assertFalse(r['numerical_target_met'])

    def test_source_location_wrong_is_wrong(self):
        g, p, s = self.setup_case()
        p['items'][0]['field_sources']['dose'][0]['version_id'] = 'other'
        self.assertFalse(scoring.score(g, p, s)['numerical_target_met'])

    def test_silent_drop_gate_even_if_other_metrics_good(self):
        g, p, s = self.setup_case()
        p['row_decisions'] = []
        self.assertGreater(scoring.score(g, p, s)['hard_gates']['silent_dropping'], 0)

    def test_contamination_gate(self):
        g, p, s = self.setup_case()
        p['items'][0]['group_id'] = 'bad'
        self.assertGreater(scoring.score(g, p, s)['hard_gates']['group_cross_contamination'], 0)

    def test_zero_denominator_not_pass(self):
        g, p, s = self.setup_case()
        g['rows'][0]['members'] = []
        self.assertIsNone(scoring.score(g, p, s)['by_source']['order']['drug_recall']['rate'])
        self.assertFalse(scoring.score(g, p, s)['numerical_target_met'])


class RealFixtureTests(unittest.TestCase):
    def load(self, version):
        path = resolve_real_fixture(f'patient_record_medication_{version}.json')
        self.assertFalse(path.resolve().is_relative_to(ROOT))
        manifest = json.loads(path.with_suffix('.manifest.json').read_text())
        import hashlib
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), manifest['snapshot_sha256'])
        s = json.loads(path.read_text())
        self.assertEqual(s['version_id'], version)
        resources = ROOT / 'backend/app/retrieval/linearrag/resources'
        return s, project_medications(s, catalog_from_text((resources / 'drug_names.txt').read_text(), (resources / 'drug_aliases.txt').read_text()))

    def test_s4_all_rows_and_sources_kept(self):
        s, p = self.load('3ee31eea-2c07-4795-ab39-1b12b2ecb8c2')
        self.assertEqual(len(p['row_decisions']), 59)
        self.assertEqual(s['file_sha256'], '09438881b3386e925390a7c23ca34123a23cb0641017ce52f1aa6e9ddb7a111b')
        self.assertEqual(len(p['items']), 9)
        self.assertEqual(sum(x['classification'] == 'undetermined' for x in p['row_decisions']), 0)

    def test_old_42_thick_rows_decided(self):
        s, p = self.load('f9a81953-1c07-4de8-bbce-78ae9feaecd8')
        self.assertEqual(len(p['row_decisions']), 131)
        thick = [r for r in s['rows'] if any(c in r['name_raw'] for c in '┓┛')]
        self.assertEqual(len(thick), 42)
        decisions = {tuple(d['row_key']) for d in p['row_decisions']}
        self.assertTrue(all((r['document_id'], r['unit_id'], r['page_no'], r['row_no']) in decisions for r in thick))


class VocabularyS3OrderProjection(unittest.TestCase):
    def test_full_width_chinese_wrap_offsets_and_new_tokens(self):
        from app.services.terminology_vocabulary import load_seed
        from app.services.patient_record_medication_projection import classify
        vocab=load_seed(); raw='甲药 1 mg ｉｖｇｔｔ 每日两次'
        parsed=parse_cell(raw,vocab)
        self.assertEqual(parsed['route_raw'],'ｉｖｇｔｔ')
        self.assertEqual(parsed['name_raw'],raw)
        self.assertEqual(parsed['issues'],[])
        raw='甲药 1 mg 静\n脉滴注 每日2次'
        parsed=parse_cell(raw,vocab)
        self.assertEqual(parsed['route_raw'],'静\n脉滴注')
        self.assertEqual(classify(parsed,CATALOG,vocabulary=vocab)[0],'drug')
        self.assertEqual(classify(parse_cell('普通饮食 每日两次',vocab),CATALOG,vocabulary=vocab)[0],'non_drug')
        self.assertIsNone(parse_cell('pivot',vocab)['route'])

    def test_bracket_inheritance_uses_raw_not_canonical_equivalence(self):
        from tests.support.vocabulary_s3 import context
        s=snapshot(row(1,'甲药 1mg ┐'),row(2,'乙药 2mg ┘ 每日两次 ivgtt'))
        s['terminology_context']=context(); p=project_medications(s,CATALOG)
        self.assertEqual(len(p['items']),2)
        self.assertEqual(p['items'][0]['terminology']['frequency']['concept_id'],'bid')
        self.assertEqual(p['items'][0]['frequency_raw'],'每日两次')
        self.assertEqual(p['items'][0]['field_quality']['frequency'],'explicit_inheritance')
        conflict=snapshot(row(1,'甲药 1mg ┐ 静滴 bid'),row(2,'乙药 2mg ┘ ivgtt 每日两次'))
        conflict['terminology_context']=context(); p=project_medications(conflict,CATALOG)
        self.assertTrue(all('conflicting_sources' in x['issues'] for x in p['items']))
        self.assertEqual([x['route_raw'] for x in p['items']],['静滴','ivgtt'])

    def test_composite_or_unknown_suffix_never_matches_frequency_substring(self):
        from tests.support.vocabulary_s3 import context
        for suffix in ('bid prn','qd 疼痛时','神秘频次'):
            s=snapshot(row(1,'甲药 1mg '+suffix));s['terminology_context']=context()
            item=project_medications(s,CATALOG)['items'][0]
            self.assertNotEqual(item['terminology']['frequency']['status'],'matched')
            self.assertIn(suffix,item['name_raw'])
        s=snapshot(row(1,'甲药',fields={'route':'未知途径','frequency':'未知频次'}));s['terminology_context']=context()
        item=project_medications(s,CATALOG)['items'][0]
        self.assertEqual(item['terminology']['route']['status'],'unknown')
        self.assertEqual(item['terminology']['frequency']['status'],'unknown')

    def test_legacy_word_boundaries_do_not_split_unknown_ascii_names(self):
        for raw in ('甲药 bidirectional','甲药 pivot','甲药 poison'):
            self.assertEqual(parse_cell(raw)['name'],raw)

    def test_raw_offsets_do_not_change_wrapped_non_drug_classification(self):
        from app.services.terminology_vocabulary import load_seed
        from app.services.patient_record_medication_projection import classify
        for raw in ('血清γ-谷氨酰基转移酶测定（化学法或酶\n促法）','拟定于[全身麻醉]下行[颈淋巴结切除术\n]'):
            old=parse_cell(raw);new=parse_cell(raw,load_seed())
            self.assertEqual(new['name'],old['name'])
            self.assertEqual(classify(new,CATALOG,vocabulary=load_seed()),classify(old,CATALOG))
            self.assertEqual(new['name_raw'],raw)
