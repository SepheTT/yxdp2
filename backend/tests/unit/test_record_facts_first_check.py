"""Facts-first consumption regressions, synthetic transport and real gates."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from app.services.material_blocks.skill_input import skill_report_prompt
from app.services.material_blocks.record_index import catalogue
from tests.unit import test_record_skill_input as fixtures
from tests.unit.test_patient_record_material_blocks import plan, declaration


class FactsFirstTests(unittest.TestCase):
    setUp = fixtures.RecordSkillInputTests.setUp
    add_rows = fixtures.RecordSkillInputTests.add_rows
    dispatch = fixtures.RecordSkillInputTests.dispatch
    make = fixtures.RecordSkillInputTests.make
    empty_report = fixtures.RecordSkillInputTests.empty_report

    def test_shared_contract_prevents_whole_drug_exemption_format_failures(self):
        prompt = skill_report_prompt(self.context)
        self.assertIn('category_code必填', prompt)
        self.assertIn('整药not_applicable不填dimensions', prompt)
        self.assertIn('outside_requirement', prompt)
        self.assertIn('notes 写说明，不计问题', prompt)

    def test_entry_identity_and_clinical_boundaries_are_explicit(self):
        prompt = skill_report_prompt(self.context)
        for text in ('ledger使用entry_id', 'm_是fact_id', '实际给药记录缺失', '切口等级', '冲突并列', 'calculate_record_values'):
            self.assertIn(text, prompt)

    def test_short_fact_only_expands_after_actual_send_and_explicit_bad_ref_is_not_repaired(self):
        self.add_rows('diagnosis', 1)
        reader = self.make()
        item = reader.materials[0]['items'][0]
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id=item['fact_id'])]
        self.assertFalse(reader.finish(draft)['output_object']['facts'])
        reader.input_sent([reader.message()])
        checked = reader.finish(draft)
        self.assertEqual(len(checked['output_object']['facts']), 1, checked['audit'])
        draft['facts'][0]['record_refs'] = [dict(source_ref='invented')]
        self.assertFalse(reader.finish(draft)['output_object']['facts'])

    def test_cut_class_literal_preserved_and_local_bad_fact_does_not_erase_other_issue(self):
        self.add_rows('procedure', 2)
        source = self.sources['record-procedure-0']
        source['excerpt'] = source['excerpt'].replace('原文信息', '切口Ⅱ类')
        from app.services.patient_record_qa_evidence import digest
        source.update(end=len(source['excerpt']), unit_length=len(source['excerpt']), content_hash=digest(source['excerpt']))
        self.rows['procedure'][0]['sources'][0]['end'] = source['end']
        reader = self.make(plan([declaration('record.procedures')]))
        reader.input_sent([reader.message()])
        ids = [i['fact_id'] for i in reader.materials[0]['items']]
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id=ids[0]), dict(fact_id=ids[1], record_refs=[dict(source_ref='bad')])]
        draft['issues'] = [dict(problem='需核对', trigger='记录', reasoning='需核对', recommendation='人工审核', fact_ids=[fid], basis_refs=[]) for fid in ids]
        result = reader.finish(draft)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(result['output_object']['issues']), 1)
        self.assertIn('Ⅱ', result['output_object']['facts'][0]['assertion'])
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'verified')
        self.assertTrue(result['audit']['rejections'])

    def test_no_generation_retains_explicit_gap_not_empty_clinical_claim(self):
        original = self.dispatch
        def missing(name, args):
            result = original(name, args)
            if name == 'patient_record_list_records':
                result.payload.update(status='classification_unavailable', items=[], total=None)
            return result
        self.dispatch = missing
        reader = self.make()
        self.assertTrue(any(g['code'] == 'classification_unavailable' for g in reader.materials[0]['gaps']))
        self.assertEqual(reader.materials[0]['items'], [])
        draft = self.empty_report()
        self.assertTrue(all(draft[key] == [] for key in ('facts', 'issues', 'notes')))
        message = reader.message()
        self.assertTrue(all(not m['items'] and not m.get('originals')
            for m in json.loads(message['content'])['prepared_materials']))
        reader.input_sent([message])
        self.assertFalse(reader.delivery.ranges)
        self.assertFalse(reader.delivery.facts)
        self.assertFalse(reader.delivery.search_mentions.receipts)
        result = reader.finish(draft)
        report = result['output_object']
        self.assertTrue(all(report[key] == [] for key in ('facts', 'issues', 'summary_notes')))
        self.assertFalse(report['material_coverage']['expected_complete'])
        self.assertEqual(report['analysis_completion'], 'not_completed')
        self.assertTrue(report['material_coverage']['interrupted'])
        self.assertTrue(any(g['code'] == 'coverage_incomplete' and
            '尚未形成有已交付病历原文' in g.get('detail', '') for g in report['gaps']))
        self.assertTrue(report['material_coverage']['needs_manual'])
        from app.services.check_result_completion import derive
        projection = derive(report, status=result['status'])
        self.assertEqual(projection['state'], 'incomplete')
        from app.services.common_result_exit_service import submit_result
        submission = submit_result(result,run_id='run')
        self.assertEqual(submission['verification_status'],'needs_manual')

    def test_whole_page_prefetch_is_replaced_by_navigation(self):
        reader = self.make(plan([declaration('record.original_pages', {'pages':[1]})]))
        self.assertFalse(any(name == 'patient_record_read_original' for name, _ in self.calls))
        self.assertTrue(reader.record_index['items'])
        self.assertFalse(reader.delivery.ranges)

    def test_complete_initial_navigation_over_200_objects(self):
        from app.services.patient_record_output_budget import size
        from app.services.material_blocks.record_index import INDEX_CHARS
        self.add_rows('diagnosis', 209)
        reader = self.make(capacity=100000)
        payload = json.loads(reader.message()['content'])
        pages = [payload['record_index']] + payload['record_index_continuations']
        rows = [row for page in pages for row in page['items']]
        self.assertEqual(len(rows), 209)
        self.assertEqual(len({row['read_ref'] for row in rows}), 209)
        self.assertTrue(all(i['read_ref'] for i in rows))
        self.assertTrue(all(size(page) <= INDEX_CHARS for page in pages))
        self.assertTrue(pages[0]['has_more'])
        self.assertFalse(pages[-1]['has_more'])
        for before, after in zip(pages, pages[1:]):
            self.assertEqual(before['next_cursor'], after['cursor'])

    def test_default_capacity_catalogue_still_pages_every_callable_navigation_item(self):
        self.add_rows('diagnosis', 209)
        reader = self.make()
        self.assertIn(reader.input_mode, ('catalogue', 'summary'))
        self.assertNotIn('record_index_continuations', reader.navigation())
        page = reader.record_index
        rows = list(page['items'])
        while page['has_more']:
            page = reader.dispatch('prepare_record_materials', dict(cursor=page['next_cursor'])).payload
            rows.extend(page['items'])
        self.assertEqual(len(rows), 209)
        self.assertEqual(len({row['read_ref'] for row in rows}), 209)
        self.assertTrue(all(row['read_args'] == dict(read_ref=row['read_ref']) for row in rows))
        self.assertTrue(reader.dispatch('patient_record_read_original', rows[-1]['read_args']).payload['items'])
        self.assertFalse(reader.delivery.ranges)

    def test_same_schema_pdf_and_his_locator_actual_send_and_forgery(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from app.services import patient_record_qa_evidence as evidence, patient_record_runtime_source as src
        from tests.support.his_facts import snapshot, detail
        snapshot_row = detail(typ='TREATMENT', treatment_name='合成操作')
        snapshot_row['data_content'] += '\n体重：10kg\n诊断：合成诊断\n检验：合成检验 1\n用药：甲药 1mg\n开始：2026-10-01\n停止：2026-10-03\n切口：Ⅱ\n未使用乙药'
        frozen = snapshot(snapshot_row)
        unit = frozen['units'][0]
        text = unit['full_text']
        for kind in ('pdf', 'mda_medcase'):
            with self.subTest(kind=kind):
                self.rows['procedure'] = []
                self.context['source_kind'] = kind
                with patch.object(src, 'snapshot_material', return_value=(dict(units=frozen['units'], parse_run_id='p'), dict(items=frozen['documents']))), patch('app.services.patient_record_access.version', return_value={}), patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(user_id='owner')), patch.object(evidence, 'execute'):
                    if kind == 'mda_medcase':
                        source = evidence.register(None, self.context, 'call', unit_id=unit['unit_id'], page_no=None, representation='full_text', start=0, end=len(text), text=text, quality='snapshot_original', citation_eligible=True)
                        source['returned'] = True
                    else:
                        source = dict(self.source, source_ref='pdf-shared', unit_id=unit['unit_id'], excerpt=text, end=len(text), content_hash=evidence.digest(text))
                    source['unit_length'] = len(text)
                    self.sources = {source['source_ref']:source}
                    location = {k:source[k] for k in ('page_no','unit_id','start','end','locator') if k in source}
                    self.rows['procedure'] = [dict(fact_id='same', fields=dict(name='合成操作'), quality='needs_review', sources=[location])]
                    self.rows['basic_info'] = [dict(fact_id='weight', fields=dict(name='体重',value='10',unit='kg'), quality='needs_review',sources=[location])]
                    self.rows['diagnosis'] = [dict(fact_id='diagnosis', fields=dict(name='合成诊断'), quality='needs_review',sources=[location])]
                    self.rows['lab_result'] = [dict(fact_id='lab', fields=dict(name='合成检验',value='1'),quality='needs_review',sources=[location])]
                    self.medications = [dict(entry_id='entry',name='甲药',dose='1',unit='mg',start_time='2026-10-01',stop_time='2026-10-03',classification='drug',source_role='order',sources=[location])]
                    reader = self.make(plan([declaration('record.procedures'),declaration('record.basics', {'names':['体重']}),declaration('record.diagnoses'),declaration('record.key_labs'),declaration('record.medications')]))
                    draft = self.empty_report()
                    fact_ids = ['procedures_same','basics_weight','diagnoses_diagnosis','key_labs_lab','m_entry']
                    calc=next(m for m in reader.materials if m['block_id']=='record.medications')['computed_facts'][0]
                    self.assertEqual(calc['status'],'computed')
                    fact_ids.append(calc['fact_id'])
                    draft['facts'] = [dict(fact_id=fid) for fid in fact_ids]
                    self.assertFalse(reader.finish(draft)['output_object']['facts'])
                    reader.input_sent([reader.message()])
                    result = reader.finish(draft)
                    self.assertEqual(len(result['output_object']['facts']), 6, result['audit'])
                    self.assertEqual({f['fact_id'] for f in result['output_object']['facts']}, set(fact_ids))
                    computed_fact=result['output_object']['facts'][-1]
                    self.assertEqual(computed_fact['source_type'],'platform_calculation')
                    self.assertEqual(computed_fact['calculation']['value'],2)
                    ref = result['output_object']['facts'][0]['record_refs'][0]
                    self.assertEqual(ref['excerpt'], text)
                    self.assertTrue(reader.delivery.allows(ref['source_ref'], ref['start'], ref['end']))
                    if kind == 'mda_medcase':
                        self.assertIsNone(ref['page_no'])
                        self.assertEqual(ref['locator']['detail_id'], 'a')
                        broken = copy.deepcopy(draft)
                        broken['facts'][0]['record_refs'] = [dict(source_ref=source['source_ref'], locator={**ref['locator'], 'detail_id':'foreign'})]
                        self.assertNotIn('procedures_same', [f['fact_id'] for f in reader.finish(broken)['output_object']['facts']])
                    else:
                        self.assertEqual(ref['page_no'], 1)
                        self.assertEqual((ref['start'],ref['end']), (0,len(text)))

    def test_wrong_entry_and_exemption_shape_still_rejected(self):
        self.medications = [dict(entry_id='entry', name='合成药', classification='drug', source_role='order', sources=[dict(page_no=1, unit_id='unit')])]
        reader = self.make(plan([declaration('record.medications')]))
        reader.input_sent([reader.message()])
        for row in (dict(entry_id='m_entry',verdict='not_applicable',reason='范围外',category_code='outside_requirement'), dict(entry_id='entry',verdict='not_applicable',reason='范围外',dimensions={'route':dict(verdict='checked',reason='途径')})):
            draft = self.empty_report()
            draft['ledger'] = [row]
            result = reader.finish(draft)
            self.assertTrue(result['audit']['ledger_errors'])
            self.assertTrue(all(r['verdict'] == 'not_checked' for r in result['output_object']['ledger']))

    def test_one_malformed_classification_does_not_clear_verified_report(self):
        self.medications = [dict(entry_id=k, name='合成药', classification='drug', source_role='order', sources=[dict(page_no=1, unit_id='unit')]) for k in ('good','bad')]
        reader = self.make(plan([declaration('record.medications')]))
        reader.input_sent([reader.message()])
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id='m_good')]
        draft['ledger'] = [dict(entry_id='good',verdict='not_checked',reason='需人工',fact_ids=['m_good']), dict(entry_id='bad',drug_classification=dict(status='known',classes=[]))]
        result = reader.finish(draft)
        self.assertEqual(len(result['output_object']['facts']), 1, result['audit'])
        self.assertTrue(result['audit']['ledger_shape_diagnostics'])
        self.assertTrue(all(r['verdict']=='not_checked' for r in result['output_object']['ledger']))

    def test_ledger_evidence_contract_is_explicit(self):
        prompt = skill_report_prompt(self.context)
        self.assertIn('ledger每行', prompt)
        self.assertIn('fact_ids/basis_refs', prompt)
        self.assertIn('known的classes必须非空', prompt)

    def test_fact_id_referenced_directly_by_ledger_expands_without_duplicate_definition(self):
        self.medications = [dict(entry_id='entry', name='合成药', classification='drug', source_role='order', sources=[dict(page_no=1, unit_id='unit')])]
        reader = self.make(plan([declaration('record.medications')]))
        draft = self.empty_report()
        draft['ledger'] = [dict(entry_id='entry',verdict='not_checked',reason='需人工',fact_ids=['m_entry'])]
        self.assertFalse(reader.finish(draft)['output_object']['facts'])
        reader.input_sent([reader.message()])
        result = reader.finish(draft)
        self.assertEqual([f['fact_id'] for f in result['output_object']['facts']], ['m_entry'], result['audit'])
        draft['facts'] = [dict(fact_id='m_entry',record_refs=[dict(source_ref='bad')])]
        self.assertFalse(reader.finish(draft)['output_object']['facts'])
