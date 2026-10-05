"""Synthetic service contracts; no patient data, DB writes or model calls."""
import copy
import importlib.util
from pathlib import Path
import unittest

import app
from app.services.patient_record_medication_projection import catalog_from_text, parse_cell, classify
from app.services.patient_record_medication_vocabulary import ROUTE_WORDS, strip_name_notes, normalize_width
from app.services.patient_record_medication_service import compute_medication_list, load_medication_snapshot
from app.services.patient_record_medication_contract import validate_medication_list, MedicationScope


CATALOG = catalog_from_text('甲药\n乙药\n甲药注射液\n', '')


def unit(n, text, **extra):
    return dict(unit_id=f'1:blocks:{n}', page_no=1, order_index=n,
                unit_type='text', full_text=text, **extra)


def snapshot(units, kind='病程记录'):
    return dict(encounter_id='e', version_id='v', generation_id='g', parse_run_id='p',
                structure_id='s', file_sha256='h', input_hash='frozen', facts=[],
                facts_status='published', page_count=1, failed_pages=[],
                page_statuses=[{'page_no': 1, 'status': 'success'}],
                documents=[dict(document_id='d', document_type=kind, type_status='确定',
                                start_page=1, end_page=1, unit_ids=[u['unit_id'] for u in units])],
                units=units, fact_coverage={'units': {u['unit_id']: 'no_fact' for u in units}})


class MedicationServiceTests(unittest.TestCase):
    def compute(self, units, kind='病程记录'):
        return compute_medication_list(snapshot(units, kind), CATALOG, computed_at='fixed')

    def test_discharge_list_splits_unknown_catalog_name_using_existing_fact(self):
        text = '出院医嘱：继续口服甲药、丙药促进功能恢复。'
        original = snapshot([unit(0, text)], '出院记录')
        original['facts'] = [dict(generation_id='g', occurrence_id='o', fact_id='f', quality='parsed',
            payload={'fields': {'name': '丙药', 'route': '口服'}}, sources=[dict(unit_id='1:blocks:0', page_no=1)])]
        result = compute_medication_list(original, CATALOG)
        self.assertEqual([i['name'] for i in result['items']], ['甲药', '丙药'])
        for i in result['items']:
            self.assertEqual((i['route'], i['order_type']), ('口服', 'discharge'))
            self.assertIsNone(i['dose'])
            source = i['sources'][0]
            self.assertEqual(source['excerpt'], text)
            self.assertEqual(text[source['mention_char_start']:source['mention_char_end']], i['name'])
            name_source = i['field_sources']['name'][0]
            self.assertEqual(text[name_source['char_start']:name_source['char_end']], i['name'])
        self.assertEqual(result['items'][1]['derived_from'], 'transcription_and_facts')
        self.assertEqual(len(result['items'][1]['fact_refs']), 1)
        self.assertFalse(any(i['classification_reason'] == 'fact_source_not_uniquely_resolved' for i in result['unresolved_items']))

    def test_discharge_list_without_fact_is_derived_from_transcript(self):
        result = self.compute([unit(0, '出院医嘱：继续口服甲药、丙药促进功能恢复。')], '出院记录')
        self.assertEqual([i['name'] for i in result['items']], ['甲药', '丙药'])
        i = result['items'][1]
        self.assertEqual(i['derived_from'], 'transcript')
        self.assertIsNone(i['canonical_name'])
        self.assertEqual(i['fact_refs'], [])
        self.assertIsNone(i['dose'])

    def test_discharge_list_keeps_individual_doses_and_sentence_routes(self):
        result = self.compute([unit(0, '出院医嘱：继续口服甲药1 mg、乙药2 mg。继续外用甲药。')], '出院记录')
        self.assertEqual([(i['name'], i['dose'], i['route']) for i in result['items']],
                         [('甲药', '1', '口服'), ('乙药', '2', '口服'), ('甲药', None, '外用')])
        for i in result['items'][:2]:
            self.assertEqual(i['sources'][0]['excerpt'], '出院医嘱：继续口服甲药1 mg、乙药2 mg。')

    def test_discharge_list_route_does_not_cross_sentence_or_promote_exams(self):
        result = self.compute([unit(0, '出院医嘱：继续口服甲药。乙药、丙药。定期复查脑电图、颅脑MRI。')], '出院记录')
        self.assertEqual([i['name'] for i in result['items']], ['甲药', '乙药'])
        self.assertIsNone(result['items'][1]['route'])

    def test_reviewable_route_vocabulary_and_relative_timing(self):
        for route in ROUTE_WORDS:
            for timing in ('qd', '术中', '术前', '术前30min', '术前 30 min'):
                with self.subTest(route=route, timing=timing):
                    parsed = parse_cell(f'未知药散 2 g {route} {timing}')
                    self.assertEqual(parsed['route'], route)
                    self.assertEqual(parsed['frequency'], timing)
                    self.assertEqual(parsed['issues'], [])
                    self.assertEqual(classify(parsed, CATALOG)[0], 'drug')

    def test_forms_and_terminal_notes_are_not_aliases(self):
        for form in ('散', '散剂'):
            parsed = parse_cell(f'未知药{form}（商品名） 2 g 外用 qd')
            self.assertEqual(classify(parsed, CATALOG), ('drug', None, 'order_grammar'))
        for note in ('（省集采）', '（集采）', '（国采）', '（安束喜）', '（冲洗用）', '（科伦）', '(厂家)'):
            raw = f'甲药注射液{note} 1 ml 瘤体内注射 术中'
            parsed = parse_cell(raw)
            self.assertEqual(parsed['name_raw'], raw)
            self.assertEqual(parsed['name_notes'], [note])
            self.assertEqual(classify(parsed, CATALOG)[1], '甲药注射液')
        self.assertEqual(strip_name_notes('甲药（集采）（科伦）'), ('甲药', ['（集采）', '（科伦）']))
        self.assertEqual(strip_name_notes('（内部）甲药'), ('(内部)甲药', []))
        self.assertEqual(classify(parse_cell('甲药污染（集采）'), CATALOG)[0], 'undetermined')

    def test_mixed_width_brackets_are_stripped_and_raw_is_preserved(self):
        for note in ('(集采）', '（集采)', '（集采）', '(集采)'):
            raw = f'甲药注射液{note}　１ ｍｌ 静注 ｑｄ'
            parsed = parse_cell(raw)
            self.assertEqual(parsed['name_raw'], raw)
            self.assertEqual(parsed['name_notes'], [note])
            self.assertEqual(parsed['name_for_matching'], '甲药注射液')
            self.assertEqual(classify(parsed, CATALOG)[1], '甲药注射液')
            self.assertEqual((parsed['dose'], parsed['unit'], parsed['frequency']), ('1', 'ml', 'qd'))
        self.assertEqual(strip_name_notes('甲药（未闭合'), ('甲药(未闭合', []))
        self.assertEqual(classify(parse_cell('甲药（未闭合 1 mg po'), CATALOG)[0], 'undetermined')

    def test_width_mapping_does_not_merge_different_drugs_or_compatibility_symbols(self):
        self.assertEqual(normalize_width('ＡＤ（甲）［乙］｛丙｝，；：／％　'), 'AD(甲)[乙]{丙},;:/% ')
        for a, b in (('维生素ＡＤ滴剂', '维生素Ｄ滴剂'), ('甲药片', '甲药注射液'),
                     ('复方甲药', '甲药'), ('甲药(甲厂家)', '甲药(乙厂家)'), ('药①', '药1')):
            self.assertNotEqual(normalize_width(a), normalize_width(b))
        self.assertEqual(normalize_width('①Ⅳ㎎'), '①Ⅳ㎎')

    def test_catalog_gap_is_unresolved_listed_and_contract_enforced(self):
        u = unit(0, '未知药(品牌） 20 mg iv drip qd')
        original = snapshot([u], '临时医嘱单')
        original['rows'] = [dict(document_id='d', unit_id=u['unit_id'], page_no=1, row_no=1,
            name_raw=u['full_text'], fields={})]
        result = compute_medication_list(original, CATALOG)
        self.assertEqual(result['items'], [])
        gap = result['unresolved_items'][0]
        self.assertEqual(gap['classification'], 'undetermined')
        self.assertEqual(gap['name_raw'], u['full_text'])
        self.assertEqual(gap['catalog_gap_note'], '药名未收录于当前词表，待院内药品目录补充')
        self.assertEqual((result['catalog_gap'], result['coverage']['catalog_gap'],
            result['coverage']['sources']['order']['catalog_gap']), (1, 1, 1))
        self.assertEqual(result['coverage']['silent_dropping'], 0)
        self.assertTrue(any(x['code'] == 'catalog_gap' and gap['item_id'] in x['item_ids'] for x in result['limitations']))
        for field in ('catalog_gap', 'limitations'):
            broken = copy.deepcopy(result)
            broken[field] = 0 if field == 'catalog_gap' else []
            with self.assertRaisesRegex(ValueError, 'catalog_gap'):
                validate_medication_list(broken)
        self.assertNotEqual(classify(parse_cell('未知项目'), CATALOG)[2], 'catalog_gap')
        self.assertNotEqual(classify(parse_cell('未知药（未闭合 1 mg po'), CATALOG)[2], 'catalog_gap')

    def test_order_sheet_defaults_have_structural_field_sources(self):
        u = unit(0, '甲药 1 mg 外用 术前')
        original = snapshot([u], '临时医嘱单')
        original['rows'] = [dict(document_id='d', document_type='临时医嘱单', unit_id=u['unit_id'],
            page_no=1, row_no=1, name_raw=u['full_text'], cells=[u['full_text']], fields={})]
        result = compute_medication_list(original, CATALOG)
        i = result['items'][0]
        self.assertEqual((i['assertion'], i['encounter_scope']), ('recorded_order', 'current'))
        self.assertIsNone(i['administration_time'])
        for f in ('assertion', 'encounter_scope'):
            self.assertEqual(i['field_quality'][f], 'structural_default')
            self.assertEqual(i['field_sources'][f][0]['rule'], 'encounter_order_sheet_default')

    def test_reference_only_is_on_items_coverage_contract_and_limitations(self):
        for kind, role in (('麻醉记录', 'administration_record'), ('病程记录', 'narrative_mention')):
            result = self.compute([unit(0, '给予甲药。未知药物。')], kind)
            for i in result['items'] + result['unresolved_items']:
                self.assertTrue(i['reference_only'])
                self.assertEqual(i['reference_note'], '仅供参考，可能不全')
            self.assertTrue(result['coverage']['sources'][role]['reference_only'])
            self.assertFalse(result['source_policy'][role]['gates_acceptance'])
            self.assertTrue(any(x.get('detail') == '仅供参考，可能不全' and x.get('source_role') == role for x in result['limitations']))
            result['items'][0]['reference_note'] = None
            with self.assertRaisesRegex(ValueError, 'reference_policy'):
                validate_medication_list(result)
        result = self.compute([unit(0, '出院用药：继续口服甲药。')], '出院记录')
        self.assertFalse(result['items'][0]['reference_only'])
        self.assertTrue(result['source_policy']['discharge_medication']['gates_acceptance'])

    def test_unrecognised_input_has_bounded_unresolved_decisions_not_drugs(self):
        original = snapshot([unit(0, '给予甲药。\n未知药物 2mg。；另一个未识别词。')])
        result = compute_medication_list(original, CATALOG)
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['coverage']['silent_dropping'], 0)
        raw = ''.join(s['excerpt'] for i in result['unresolved_items'] for s in i['sources'])
        self.assertIn('未知药物', raw)
        self.assertTrue(all(i['name'] is None and i['classification'] == 'undetermined' for i in result['unresolved_items']))
        result['unresolved_items'].clear()
        result['partitions'] = {'narrative_mention': [result['items'][0]['item_id']]}
        result['total'] = 1
        with self.assertRaisesRegex(ValueError, 'decision_dangling'):
            validate_medication_list(result)
        result = compute_medication_list(original, CATALOG)
        result['span_decisions'].clear()
        with self.assertRaisesRegex(ValueError, 'input_without_decision'):
            validate_medication_list(result)

    def test_import_is_this_worktree(self):
        self.assertEqual(Path(app.__file__).resolve().parent, Path(__file__).resolve().parents[2] / 'app')

    def test_discharge_advice_and_hospital_review_are_separate(self):
        result = self.compute([unit(0, '诊疗经过：给予甲药治疗。'),
                               unit(1, '出院医嘱：继续口服乙药。')], '出院记录')
        self.assertEqual([(i['name'], i['source_role']) for i in result['items']],
                         [('甲药', 'narrative_mention'), ('乙药', 'discharge_medication')])
        self.assertEqual(result['items'][1]['assertion'], 'recommended')
        self.assertIsNone(result['items'][1]['dose'])

    def test_discharge_heading_in_separate_unit_and_page_has_its_own_source(self):
        units = [unit(0, '治疗经过：给予甲药。'), unit(1, '出院医嘱：'), unit(2, '继续口服乙药。')]
        units[2].update(page_no=2, unit_id='2:blocks:0')
        original = snapshot(units, '出院记录'); original['page_count'] = 2
        original['documents'][0]['end_page'] = 2
        result = compute_medication_list(original, CATALOG)
        i = next(i for i in result['items'] if i['name'] == '乙药')
        self.assertEqual(i['source_role'], 'discharge_medication')
        self.assertEqual({s['page_no'] for s in i['field_sources']['source_role']}, {1, 2})
        self.assertIsNone(i['dose'])

    def test_anesthesia_title_and_lab_word_are_not_administration(self):
        result = self.compute([unit(0, '检查结果：甲药浓度测定。')], '麻醉记录')
        self.assertEqual(result['items'], [])
        self.assertEqual(result['unresolved_items'][0]['assertion'], 'unknown')

    def test_plan_header_applies_across_units_without_borrowing_dose(self):
        result = self.compute([unit(0, '诊疗计划：'), unit(1, '甲药。'), unit(2, '给予乙药 1mg。')])
        self.assertEqual({i['assertion'] for i in result['items']}, {'planned'})
        self.assertIsNone(result['items'][0]['dose'])

    def test_prior_planned_negated_consented_are_partitioned(self):
        cases = [('既往口服甲药。', '病程记录', 'prior'),
                 ('拟予甲药治疗。', '病程记录', 'planned'),
                 ('未使用甲药。', '病程记录', 'negated'),
                 ('同意使用甲药。', '知情同意书', 'consented')]
        for text, kind, partition in cases:
            with self.subTest(partition=partition):
                result = self.compute([unit(0, text)], kind)
                self.assertEqual(len(result['items']), 1)
                self.assertIn(result['items'][0]['item_id'], result['partitions'][partition])

    def test_billing_quantity_and_specification_are_not_doses(self):
        u = unit(0, '项目名称 规格 数量 金额', unit_type_override='table')
        u['unit_type'] = 'table'
        u['table_ref'] = {'raw_structure': {'rows': [['项目名称', '规格', '数量', '金额'],
                                                  ['甲药', '10mg/支', '-2', '-6.0']]}}
        result = self.compute([u], '费用清单')
        i = result['items'][0]
        self.assertEqual((i['source_role'], i['quantity_raw'], i['specification_raw']),
                         ('billing', '-2', '10mg/支'))
        self.assertIsNone(i['dose'])
        self.assertNotIn('order', result['partitions'])

    def test_billing_matching_records_notes_without_rewriting_name(self):
        u = unit(0, '项目名称 规格 数量')
        u['unit_type'] = 'table'
        u['table_ref'] = {'raw_structure': {'rows': [['项目名称', '规格', '数量'], ['甲药（集采）', '1mg', '2']]}}
        i = self.compute([u], '费用清单')['items'][0]
        self.assertEqual((i['name_raw'], i['name_notes'], i['canonical_name']), ('甲药（集采）', ['（集采）'], '甲药'))

    def test_anesthesia_event_time_is_not_administration_or_order_start(self):
        result = self.compute([unit(0, '16:36 甲药 0.2mg/mg术后镇痛')], '麻醉记录')
        i = result['items'][0]
        self.assertEqual(i['event_time_raw'], '16:36')
        self.assertIsNone(i['administration_time'])
        self.assertIsNone(i['start_time'])
        self.assertIn('dose_unit_noise', i['issues'])
        self.assertIsNone(i['dose'])
        self.assertIn('0.2mg/mg', i['dose_raw'])

    def test_numeric_noise_is_never_repaired(self):
        result = self.compute([unit(0, '甲药注射液 4m g 静注')], '麻醉记录')
        i = result['items'][0]
        self.assertIsNone(i['dose'])
        self.assertEqual(i['quality'], 'needs_review')
        self.assertIn('4m g', i['dose_raw'])

    def test_concentration_and_per_kg_rate_remain_as_written(self):
        for raw, expected in [('甲药 2%吸入', ('2', '%', 'concentration')),
                              ('甲药 0.5ug/kg·min泵入', ('0.5', 'ug/kg·min', 'per_kg_rate'))]:
            with self.subTest(raw=raw):
                i = self.compute([unit(0, raw)], '麻醉记录')['items'][0]
                self.assertEqual((i['dose'], i['unit'], i['dose_kind']), expected)

    def test_duplicate_native_occurrences_do_not_merge_or_sum(self):
        result = self.compute([unit(0, '给予甲药 1mg。'), unit(1, '给予甲药 1mg。')])
        self.assertEqual(len(result['items']), 2)
        self.assertNotEqual(result['items'][0]['item_id'], result['items'][1]['item_id'])

    def test_unread_failed_scan_unknown_pages_force_partial(self):
        original = snapshot([unit(0, '给予甲药。')])
        original['page_count'] = 3
        original['failed_pages'] = [2]
        original['units'][0]['scan_origin'] = True
        result = compute_medication_list(original, CATALOG)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(len(result['coverage']['pages']), 3)
        self.assertTrue(result['coverage']['pages'][0]['scan_risk'])
        self.assertTrue(result['coverage']['pages'][1]['failed'])
        self.assertFalse(result['coverage']['pages'][2]['read'])

    def test_empty_does_not_claim_no_medication_for_whole_encounter(self):
        result = self.compute([unit(0, '未发现具体药品记录。')])
        self.assertIn('confirmed_scope', result['empty_statement'])
        self.assertEqual(result['coverage']['sources']['administration_record']['status'], 'not_found_in_catalogue')

    def test_facts_unavailable_fallback_and_generation_mismatch(self):
        original = snapshot([unit(0, '给予甲药。')])
        original['facts_status'] = 'unavailable'
        result = compute_medication_list(original, CATALOG)
        self.assertIn('facts_unavailable', [x['code'] for x in result['limitations']])
        original['facts'] = [{'generation_id': 'other', 'sources': []}]
        with self.assertRaisesRegex(ValueError, 'generation'):
            compute_medication_list(original, CATALOG)

    def test_deterministic_identity_immutable_input_and_complete_contract(self):
        original = snapshot([unit(0, '给予甲药 1mg。')]); before = copy.deepcopy(original)
        a = compute_medication_list(original, CATALOG, computed_at='first')
        b = compute_medication_list(original, CATALOG, computed_at='second')
        self.assertEqual(a['list_id'], b['list_id'])
        self.assertEqual(a['items'], b['items'])
        self.assertEqual(original, before)
        validate_medication_list(a)
        a['items'][0]['sources'][0]['version_id'] = 'other'
        with self.assertRaisesRegex(ValueError, 'source'):
            validate_medication_list(a)

    def test_duplicate_units_and_wrong_parse_are_rejected(self):
        original = snapshot([unit(0, '给予甲药。')])
        original['units'].append(copy.deepcopy(original['units'][0]))
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            compute_medication_list(original, CATALOG)
        original['units'].pop(); original['units'][0]['parse_run_id'] = 'other'
        with self.assertRaisesRegex(ValueError, 'parse_run'):
            compute_medication_list(original, CATALOG)

    def test_contract_rejects_billing_dose_and_navigation_citation(self):
        result = self.compute([unit(0, '给予甲药。')])
        result['items'][0]['source_role'] = 'billing'; result['items'][0]['dose'] = '2'
        result['items'][0].update(reference_only=False, reference_note=None)
        with self.assertRaisesRegex(ValueError, 'billing'):
            validate_medication_list(result)
        result['items'][0]['dose'] = None; result['items'][0]['sources'][0]['citation_eligible'] = True
        with self.assertRaisesRegex(ValueError, 'citation'):
            validate_medication_list(result)

    def test_ambiguous_multiple_doses_do_not_publish_one_part_as_confirmed(self):
        i = self.compute([unit(0, '甲药 0.3mg/kg4静ug注/kg·min泵入')], '麻醉记录')['items'][0]
        self.assertIsNone(i['dose'])
        self.assertIn('ambiguous_multiple_doses', i['issues'])

    def test_catalogue_ecg_anesthesia_mismatch_is_in_coverage(self):
        result = self.compute([unit(0, '心电图检查报告')], '麻醉记录')
        self.assertTrue(result['coverage']['pages'][0]['catalogue_type_mismatch'])
        self.assertEqual(result['status'], 'partial')


class Rows:
    def __init__(self, rows): self.rows = rows
    def fetchone(self): return self.rows[0] if self.rows else None
    def __iter__(self): return iter(self.rows)


class ReadOnlyFixture:
    def __init__(self):
        self.settings = dict(default_transaction_read_only='on', transaction_read_only='on', transaction_isolation='repeatable read')
        self.calls = []
        self.version = dict(version_id='v', encounter_id='e', file_sha256='h', status='active', current_fact_generation_id='newer')
        self.generation = dict(generation_id='g', version_id='v', parse_run_id='p', structure_id='s', status='pending',
                               input_hash='frozen', snapshot_json=snapshot([unit(0, '给予甲药。')]), coverage_json={}, failures_json=[])
    def execute(self, sql, args=None):
        self.calls.append((sql, args))
        if sql.startswith('SHOW '):
            key = sql[5:]; return Rows([{key: self.settings[key]}])
        if 'FROM encounter_versions' in sql: return Rows([self.version])
        if 'FROM encounter_fact_generations' in sql: return Rows([self.generation])
        if 'FROM document_parse_pages' in sql: return Rows([dict(page_no=1, status='success')])
        raise AssertionError(sql)


class MedicationLoaderTests(unittest.TestCase):
    scope = MedicationScope('e', 'v', 'p', 's', 'g', 'h', 1)

    def test_fixed_generation_does_not_follow_new_current_pointer(self):
        conn = ReadOnlyFixture(); result = load_medication_snapshot(conn, self.scope)
        self.assertEqual(result['generation_id'], 'g')
        self.assertEqual(result['facts_status'], 'unavailable')
        self.assertTrue(all(sql.startswith(('SHOW ', 'SELECT ')) for sql, _ in conn.calls))
        self.assertNotIn('current_fact_generation_id', ' '.join(sql for sql, _ in conn.calls))

    def test_read_write_connection_is_rejected_before_reading_patient(self):
        conn = ReadOnlyFixture(); conn.settings['transaction_read_only'] = 'off'
        with self.assertRaisesRegex(ValueError, 'read_only'):
            load_medication_snapshot(conn, self.scope)
        self.assertTrue(all(sql.startswith('SHOW ') for sql, _ in conn.calls))

    def test_generation_binding_and_hash_mismatch_are_rejected(self):
        conn = ReadOnlyFixture(); conn.generation['parse_run_id'] = 'other'
        with self.assertRaisesRegex(ValueError, 'generation_scope'):
            load_medication_snapshot(conn, self.scope)
        conn = ReadOnlyFixture(); conn.version['file_sha256'] = 'other'
        with self.assertRaisesRegex(ValueError, 'version_scope'):
            load_medication_snapshot(conn, self.scope)


class CompleteScorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location('complete_score', root / 'tasks/patient-record-platform/evaluation/medication/score_medication.py')
        cls.scorer = importlib.util.module_from_spec(spec); spec.loader.exec_module(cls.scorer)

    def score(self, text, members, role='narrative_mention'):
        original = snapshot([unit(0, text)]); original['rows'] = []
        result = compute_medication_list(original, CATALOG)
        gold = dict(schema_version=2, version_id='v', file_sha256='h', rows=[], billing=[], na_sources=['administration_record'],
                    passages=[dict(page=1, region='text', source_role=role, members=members)])
        return self.scorer.score(gold, result, original)

    def test_zero_denominator_is_na_not_one_hundred_percent(self):
        report = self.score('无具体药品。', [])
        metric = report['by_source']['administration_record']
        self.assertEqual(metric['status'], 'N/A'); self.assertIsNone(metric['drug_recall']['rate'])
        self.assertEqual(report['acceptance'], 'NOT READY')

    def test_wrong_name_on_unique_order_row_does_not_hide_other_returned_fields(self):
        u = unit(0, '甲药(其他商品名) 1 mg po qd')
        original = snapshot([u], '临时医嘱单')
        original['rows'] = [dict(document_id='d', unit_id=u['unit_id'], page_no=1, row_no=1, physical_row=1,
            name_raw=u['full_text'], fields={'start_time': '2026-01-01 00:00'})]
        result = compute_medication_list(original, CATALOG)
        member = dict(name='甲药（商品名）', dose='1', unit='mg', route='po', frequency='qd',
            start_time='2026-01-01 00:00', order_type='unknown', source_role='order', assertion='recorded_order', encounter_scope='current')
        gold = dict(schema_version=2, version_id='v', file_sha256='h', passages=[], billing=[],
            rows=[dict(page=1, row_no=1, physical_row=1, classification='drug', members=[member])])
        report = self.scorer.score(gold, result, original)
        self.assertEqual(report['by_source']['order']['drug_recall']['numerator'], 0)
        self.assertEqual(report['by_source']['order']['field_accuracy']['numerator'], 9)
        self.assertEqual(report['by_source']['order']['field_accuracy']['denominator'], 10)
        self.assertEqual([f['field'] for f in report['failures'] if f['code'] == 'field_wrong_or_missing'], ['name'])

    def test_width_only_scoring_matches_but_different_drugs_do_not(self):
        self.assertEqual(self.scorer.normal('维生素ＡＤ（厂家）'), self.scorer.normal('维生素AD(厂家)'))
        self.assertNotEqual(self.scorer.normal('维生素AD（厂家）'), self.scorer.normal('维生素D(厂家)'))
        self.assertNotEqual(self.scorer.normal('甲药(甲厂家)'), self.scorer.normal('甲药(乙厂家)'))
        original = snapshot([unit(0, '给予甲药（商品名）。')]); original['rows'] = []
        result = compute_medication_list(original, CATALOG)
        gold = dict(schema_version=2, version_id='v', file_sha256='h', rows=[], billing=[], na_sources=[],
            passages=[dict(page=1, region='text', source_role='narrative_mention', members=[dict(name='甲药(商品名)')])])
        self.assertEqual(self.scorer.score(gold, result, original)['by_source']['narrative_mention']['drug_recall']['numerator'], 1)

    def test_catalog_gap_is_not_a_hit_and_gate_does_not_replace_original_recall(self):
        units = [unit(0, '甲药 1 mg po qd'), unit(1, '未知药(品牌） 1 mg po qd')]
        original = snapshot(units, '临时医嘱单')
        original['rows'] = [dict(document_id='d', unit_id=u['unit_id'], page_no=1, row_no=n+1,
            name_raw=u['full_text'], fields={}) for n, u in enumerate(units)]
        result = compute_medication_list(original, CATALOG)
        gold = dict(schema_version=2, version_id='v', file_sha256='h', review_status='approved', passages=[], billing=[],
            rows=[dict(page=1, row_no=n+1, classification='drug', members=[dict(name=name, dose='1', unit='mg', route='po',
                frequency='qd', order_type='unknown', source_role='order', assertion='recorded_order', encounter_scope='current')])
                for n, name in enumerate(('甲药', '未知药(品牌)'))])
        report = self.scorer.score(gold, result, original)
        self.assertEqual(report['by_source']['order']['drug_recall'], self.scorer.ratio(1, 2))
        self.assertFalse(report['numerical_target_met'])
        self.assertEqual(report['acceptance_gate']['verdict'], 'PASS')
        self.assertEqual(report['acceptance_gate']['by_source']['order']['drug_recall'], self.scorer.ratio(1, 1))
        self.assertEqual(report['acceptance_gate']['excluded_catalog_gap_count'], 1)
        self.assertEqual(report['acceptance'], 'READY')
        # Wrong asserted values and loss of provenance still block the gate,
        # even when the affected catalog occurrence is excluded numerically.
        gap = next(i for i in result['unresolved_items'] if i['catalog_gap'])
        gap['dose'] = '2'
        self.assertEqual(self.scorer.score(gold, result, original)['acceptance_gate']['verdict'], 'FAIL')
        gap['dose'] = '1'
        gap['field_sources']['dose'][0]['version_id'] = 'other'
        self.assertEqual(self.scorer.score(gold, result, original)['acceptance_gate']['verdict'], 'FAIL')
        gap['field_sources']['dose'][0]['version_id'] = 'v'
        only_gap_gold = copy.deepcopy(gold); only_gap_gold['rows'][0]['members'] = []
        only_gap_result = copy.deepcopy(result)
        only_gap_result['items'].clear()
        only_gap_report = self.scorer.score(only_gap_gold, only_gap_result, original)
        self.assertEqual(only_gap_report['by_source']['order']['drug_recall'], self.scorer.ratio(0, 1))
        self.assertEqual(only_gap_report['acceptance_gate']['by_source']['order']['drug_recall'], self.scorer.ratio(0, 0))
        self.assertEqual(only_gap_report['acceptance_gate']['verdict'], 'FAIL')  # dangling decision, not an exception
        # Unlisted or missing gaps cannot receive the exception.
        result['limitations'] = [x for x in result['limitations'] if x['code'] != 'catalog_gap']
        self.assertEqual(self.scorer.score(gold, result, original)['acceptance_gate']['verdict'], 'FAIL')
        result['unresolved_items'].clear()
        self.assertGreater(self.scorer.score(gold, result, original)['hard_gates']['silent_dropping'], 0)

    def test_extra_mention_hurts_precision_and_unwarned_wrong_dose_hits_gate(self):
        report = self.score('给予甲药 2mg。给予乙药。', [dict(name='甲药', dose='1', unit='mg', source_role='narrative_mention', assertion='recorded', encounter_scope='current')])
        self.assertEqual(report['by_source']['narrative_mention']['classification_precision']['denominator'], 2)
        self.assertGreater(report['all_source_hard_gates']['unflagged_critical_errors'], 0)
        self.assertEqual(report['hard_gates']['unflagged_critical_errors'], 0)
        self.assertTrue(report['by_source']['narrative_mention']['reference_only'])

    def test_absent_input_is_recall_failure_not_silent_input_dropping(self):
        report = self.score('未列任何药品。', [dict(name='未知药品', source_role='narrative_mention')])
        self.assertEqual(report['by_source']['narrative_mention']['silent_dropping'], 0)
        self.assertTrue(any(f['code'] == 'gold_name_not_in_frozen_transcription' for f in report['failures']))

    def test_unknown_input_has_decision_and_removing_it_hits_global_silent_gate(self):
        original = snapshot([unit(0, '给予未知药物 2mg。')]); original['rows'] = []
        result = compute_medication_list(original, CATALOG)
        gold = dict(schema_version=2, version_id='v', file_sha256='h', rows=[], billing=[], na_sources=[],
            passages=[dict(page=1, region='text', source_role='narrative_mention', members=[dict(name='未知药物')])])
        self.assertEqual(self.scorer.score(gold, result, original)['hard_gates']['silent_dropping'], 0)
        result['unresolved_items'].clear()
        self.assertGreater(self.scorer.score(gold, result, original)['hard_gates']['silent_dropping'], 0)

    def test_unwarned_discharge_dose_error_still_gates_and_is_itemised(self):
        original = snapshot([unit(0, '出院用药：继续口服甲药 2mg。')], '出院记录'); original['rows'] = []
        result = compute_medication_list(original, CATALOG)
        gold = dict(schema_version=2, version_id='v', file_sha256='h', rows=[], billing=[], na_sources=[], passages=[
            dict(page=1, region='discharge', source_role='discharge_medication', members=[dict(name='甲药', dose='1', unit='mg', route='口服',
                source_role='discharge_medication', assertion='recommended', encounter_scope='current')])])
        report = self.scorer.score(gold, result, original)
        self.assertEqual(report['hard_gates']['unflagged_critical_errors'], 1)
        item = report['hard_gate_items'][0]
        self.assertEqual((item['source'], item['page'], item['field']), ('discharge_medication', 1, 'dose'))
        self.assertTrue(item['gates_acceptance'])


if __name__ == '__main__':
    unittest.main()


class VocabularyS3AllSource(unittest.TestCase):
    def test_narrative_timing_and_route_raw_source_policy_and_coverage(self):
        from tests.support.vocabulary_s3 import context
        s=snapshot([unit(0,'给予甲药20 mg 每日2次 ivgtt。')])
        s['terminology_context']=context(); result=compute_medication_list(s,CATALOG,computed_at='fixed')
        item=result['items'][0]
        self.assertEqual(item['dose'],'20')
        self.assertEqual(item['frequency_raw'],'每日2次')
        self.assertEqual(item['terminology']['frequency']['timing']['count'],'2')
        self.assertEqual(item['terminology']['route']['concept_id'],'iv_drip')
        self.assertTrue(item['reference_only']);self.assertFalse(result['source_policy']['narrative_mention']['gates_acceptance'])
        self.assertEqual(result['coverage']['silent_dropping'],0)
        self.assertFalse(item['sources'][0]['citation_eligible'])
        source=item['sources'][0]
        self.assertEqual(s['units'][0]['full_text'][source['char_start']:source['char_end']],source['excerpt'])

    def test_discharge_route_before_name_and_anaesthesia_never_merge_assertions(self):
        from tests.support.vocabulary_s3 import context
        for kind,text in [('出院记录','出院医嘱：继续静脉滴注甲药20 mg 每日两次。'),
                          ('麻醉记录','给予甲药20 mg ivgtt 术中。')]:
            with self.subTest(kind=kind):
                s=snapshot([unit(0,text)],kind);s['terminology_context']=context()
                result=compute_medication_list(s,CATALOG);item=result['items'][0]
                self.assertEqual(item['terminology']['route']['concept_id'],'iv_drip')
                self.assertEqual(item['assertion'],'recommended' if kind=='出院记录' else 'recorded')
                self.assertEqual(item['source_role'],'discharge_medication' if kind=='出院记录' else 'administration_record')

    def test_pinned_payload_ref_fail_closed_and_hash_depends_on_it(self):
        from tests.support.vocabulary_s3 import context
        s=snapshot([unit(0,'给予甲药20 mg bid。')]); legacy=compute_medication_list(s,CATALOG,computed_at='fixed')
        s['terminology_context']=context(); pinned=compute_medication_list(s,CATALOG,computed_at='fixed')
        self.assertNotEqual(pinned['list_id'],legacy['list_id'])
        self.assertEqual(compute_medication_list(s,CATALOG,computed_at='fixed')['list_id'],pinned['list_id'])
        bad=copy.deepcopy(s);bad['terminology_context']['payload']['aliases'][0]['text']='被改写'
        with self.assertRaises(ValueError):compute_medication_list(bad,CATALOG)
        self.assertNotIn('terminology',legacy['items'][0])

    def test_unparsed_narrative_condition_does_not_publish_naked_timing(self):
        from tests.support.vocabulary_s3 import context
        for text in ('给予甲药20 mg qd 疼痛时。','给予甲药20 mg bid prn。'):
            s=snapshot([unit(0,text)]);s['terminology_context']=context()
            item=compute_medication_list(s,CATALOG)['items'][0]
            self.assertNotEqual(item['terminology']['frequency']['status'],'matched')
            self.assertIn('20 mg',item['frequency_raw'])

    def test_unmarked_consumer_uses_legacy_even_with_retained_new_generation(self):
        from unittest.mock import patch
        from app.services import patient_record_medication_service as service
        from tests.support.vocabulary_s3 import context
        s=snapshot([unit(0,'给予甲药20 mg 每日两次 ivgtt。')]);s['terminology_context']=context()
        with patch.object(service,'load_medication_snapshot',return_value=copy.deepcopy(s)):
            old=service.medication_list_for_scope(None,None,CATALOG,legacy=True)
        self.assertEqual(old['terminology_ref']['mode'],'legacy')
        self.assertNotIn('terminology',old['items'][0])
