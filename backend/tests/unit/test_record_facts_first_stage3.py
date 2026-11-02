"""Synthetic, source-bound drug-role and order-duration regressions."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from app.services import patient_record_result_contract as gate
from app.services.material_blocks import consistency
from app.services.material_blocks.assembly import DeliverySet
from tests.unit import test_record_skill_input as fixtures


def packet(start='2026-10-01', stop='2026-10-03', his=False):
    originals, refs = [], []
    for index, (label, value) in enumerate((('开始', start), ('停止', stop))):
        if value is None: continue
        text = '合成药 ' + label + '：' + value
        source = dict(source_ref='order_' + str(index), start=0, end=len(text),
                      page_no=None if his else index+1, unit_id='unit'+str(index))
        if his: source['locator'] = dict(kind='snapshot_detail', detail_id='detail'+str(index))
        originals.append(dict(text=text, source=source))
        refs.append(dict(source_ref=source['source_ref'], subrange=dict(start=0, end=len(text))))
    item = dict(entry_id='entry', fact_id='m_entry', dimension='medication', name='合成药',
                start_time=start, stop_time=stop, record_refs=refs)
    return dict(block_id='record.medications', items=[item], originals=originals)


class DrugRoles(unittest.TestCase):
    def check(self, prose, basis=(), patient='患者使用阿莫西林'):
        fact = dict(fact_id='f', dimension='medication', raw_fields={}, record_refs=[dict(excerpt=patient)])
        matcher, names = gate._drug_matcher([fact])
        issue = {k:'' for k in gate.ISSUE_FIELDS}; issue['recommendation'] = prose
        return gate._check_prose(issue, [fact], [dict(excerpt=b) for b in basis], matcher, names)

    def test_literal_guideline_drug_is_basis(self):
        mentions, unmatched = self.check('建议头孢呋辛', ['推荐头孢呋辛'])
        self.assertFalse(unmatched)
        self.assertEqual(mentions[0]['matched_against'], 'basis')

    def test_absent_drug_is_rejected(self):
        _, unmatched = self.check('建议头孢唑林', ['推荐头孢呋辛'])
        self.assertEqual([m['text'] for m in unmatched], ['头孢唑林'])

    def test_patient_drug_keeps_patient_role(self):
        mentions, unmatched = self.check('患者使用阿莫西林', ['推荐阿莫西林'])
        self.assertFalse(unmatched)
        self.assertEqual(mentions[0]['matched_against'], 'fact')

    def test_other_issue_basis_is_not_available(self):
        self.assertFalse(self.check('建议头孢呋辛', ['推荐头孢呋辛'])[1])
        self.assertTrue(self.check('建议头孢呋辛', ['其他依据'])[1])

    def test_alias_is_not_literal_guideline_authority(self):
        self.assertTrue(self.check('建议阿莫西林', ['建议阿摩西林'], patient='其他用药')[1])


class OrderDuration(unittest.TestCase):
    def compute(self, material, extra=()):
        consistency.prepare_order_durations([material, *extra])
        return material['computed_facts']

    def test_date_difference_and_two_bound_sources(self):
        m = packet(); result = self.compute(m)[0]
        self.assertEqual(result['status'], 'computed')
        self.assertEqual((result['value'], result['unit'], result['granularity']), (2, '天', 'date'))
        self.assertIn('不含首日', result['text'])
        self.assertEqual({r['source_ref'] for r in result['record_refs']}, {'order_0','order_1'})
        self.assertEqual(result['fact_ids'], ['m_entry'])
        self.assertTrue(result['fact_id'].startswith('calc_'))

    def test_missing_stop_is_explicit(self):
        result = self.compute(packet(stop=None))[0]
        self.assertEqual(result['status'], 'missing')
        self.assertIn('缺停止时间', result['text'])
        self.assertNotIn('value', result)

    def test_clock_difference(self):
        result = self.compute(packet('2026-10-01 12:00', '2026-10-03 06:00'))[0]
        self.assertEqual((result['value'], result['unit'], result['granularity']), (42, '小时', 'datetime'))
        self.assertEqual(result['display'], '42.0 小时（跨 2 个日期）')

    def test_mixed_precision_is_gap(self):
        self.assertEqual(self.compute(packet('2026-10-01', '2026-10-03 06:00'))[0]['status'], 'missing')

    def test_unlocated_stop_cannot_compute(self):
        m = packet(); m['originals'] = m['originals'][:1]
        self.assertEqual(self.compute(m)[0]['status'], 'missing')

    def test_his_sources_bind_without_pdf_page(self):
        m = packet(his=True); result = self.compute(m)[0]
        self.assertEqual(result['status'], 'computed')
        self.assertEqual(len(result['record_refs']), 2)
        d = DeliverySet({k:'synthetic' for k in ('general_run_id','encounter_id','version_id','parse_run_id')}); d.facts_first=True
        self.assertFalse(d.facts)
        d.activate([m])
        self.assertIn(result['fact_id'], d.facts)
        self.assertEqual(d.computations[result['fact_id']]['text'], result['text'])

    def test_expanded_daily_rows_merge_by_entry_not_name(self):
        m = packet('2026-10-01','2026-10-02')
        other = packet('2026-10-02','2026-10-03')
        for original in other['originals']:
            original['source']['source_ref'] += '_later'
        for ref in other['items'][0]['record_refs']: ref['source_ref'] += '_later'
        m['items'].extend(other['items']); m['originals'].extend(other['originals'])
        result = self.compute(m)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['value'], 2)
        self.assertEqual(result[0]['row_count'], 2)
        self.assertEqual(len(result[0]['record_refs']), 4)

    def test_surgery_date_bound_or_gap(self):
        m=packet(); procedure=dict(block_id='record.procedures', items=[dict(
            fact_id='p', dimension='procedure', fields=dict(name='手术日期', value='2026-10-01'),
            record_refs=[dict(source_ref='proc',subrange=dict(start=0,end=15))])],
            originals=[dict(text='手术日期：2026-10-01', source=dict(source_ref='proc',start=0,end=15))])
        results=self.compute(m,[procedure])
        postoperative=[r for r in results if r['kind']=='postoperative_date_interval'][0]
        self.assertEqual(postoperative['value'],2)
        self.assertIn('p',postoperative['fact_ids'])
        procedure['originals']=[]
        self.assertEqual([r for r in self.compute(packet(),[procedure]) if r['kind']=='postoperative_date_interval'][0]['status'],'missing')


class ComputedConsumption(unittest.TestCase):
    setUp=fixtures.RecordSkillInputTests.setUp
    dispatch=fixtures.RecordSkillInputTests.dispatch
    make=fixtures.RecordSkillInputTests.make
    empty_report=fixtures.RecordSkillInputTests.empty_report

    def test_calendar_dates_are_host_verified_and_unrelated_issue_cannot_borrow(self):
        from tests.unit.test_patient_record_material_blocks import plan, declaration
        from app.services.patient_record_qa_evidence import digest
        m=packet()
        self.medications=[dict(m['items'][0], classification='drug', source_role='order',
            sources=[dict(page_no=1,unit_id='unit0'),dict(page_no=2,unit_id='unit1')])]
        for o in m['originals']:
            source=dict(self.source, **o['source'], excerpt=o['text'],unit_length=len(o['text']),content_hash=digest(o['text']))
            self.sources[source['source_ref']]=source
        reader=self.make(plan([declaration('record.medications')]))
        self.assertTrue(reader.materials[0].get('computed_facts'))
        reader.input_sent([reader.message()])
        calc=reader.materials[0]['computed_facts'][0]
        draft=self.empty_report()
        draft['issues']=[dict(problem='医嘱跨度2天',trigger='需核对',reasoning='时长2天', recommendation='人工复核',
                             fact_ids=['m_entry',calc['fact_id']],basis_refs=[])]
        report=reader.finish(draft)['output_object']
        self.assertEqual(report['issues'][0]['record_evidence_status'],'verified')
        draft['issues'][0]['fact_ids']=['m_entry']
        report=reader.finish(draft)['output_object']
        self.assertEqual(report['issues'][0]['record_evidence_status'],'verified')
        self.assertTrue(all(m['matched_against']=='computed' and m['calculation']['days']==2
            for m in report['issues'][0]['prose_mentions']))
        # Another issue with only the start date cannot borrow the first issue's
        # stop date or its delivered-but-uncited calculation.
        draft['facts']=[dict(fact_id='other',dimension='course',record_refs=[dict(source_ref='order_0')])]
        draft['issues'].append(dict(draft['issues'][0],fact_ids=['other']))
        report=reader.finish(draft)['output_object']
        self.assertEqual(report['issues'][1]['record_evidence_status'],'partial')

    def test_guideline_roles_still_require_acceptance_delivery_and_local_refs(self):
        reader=self.make()
        _, message=fixtures.RecordSkillInputTests.sent_tool(self,reader,'patient_record_read_original',{'page_no':1})
        reader.input_sent([message])
        basis=self.registry.mint(document_id='kb',document_name='合成指南',chunk_id='synthetic',page_no=2,
            excerpt='推荐头孢呋辛，其他方案需核对。',runtime_owner='tool_runtime',usage='citation',
            origin_run_id='run',channel='search_skill_kb')
        ref=basis.source_ref
        draft=self.empty_report()
        draft['facts']=[dict(fact_id='f',dimension='medication',record_refs=[dict(source_ref='record')])]
        def issue(drug, claims):
            return dict(problem='需核对',trigger='患者医嘱',reasoning='需核对',recommendation='建议'+drug,
                        fact_ids=['f'],basis_refs=claims)
        draft['issues']=[issue('头孢呋辛',[dict(source_ref=ref)])]
        self.assertEqual(reader.finish(draft)['output_object']['issues'][0]['record_evidence_status'],'partial')
        payload=dict(ok=True,results=[dict(source_ref=ref,content='推荐头孢呋辛，其他方案需核对。')])
        reader.returned('search_skill_kb',payload)
        import json
        reader.input_sent([dict(role='tool',content=json.dumps(payload,ensure_ascii=False))])
        self.assertEqual(reader.finish(draft)['output_object']['issues'][0]['record_evidence_status'],'verified')
        draft['issues'].append(issue('头孢呋辛',[]))
        self.assertEqual(reader.finish(draft)['output_object']['issues'][1]['record_evidence_status'],'partial')
        draft['issues']=[issue('头孢唑林',[dict(source_ref=ref)])]
        self.assertEqual(reader.finish(draft)['output_object']['issues'][0]['record_evidence_status'],'partial')
        draft['issues']=[issue('头孢呋辛',[dict(source_ref='record')])]
        self.assertEqual(reader.finish(draft)['output_object']['issues'][0]['basis_status'],'unverified')

    def test_calculation_tool_result_activates_id_only_on_send(self):
        import json
        from app.services.patient_record_qa_evidence import digest
        text='剂量250mg；体重10kg'
        self.source.update(excerpt=text,end=len(text),unit_length=len(text),content_hash=digest(text))
        reader=self.make()
        _, message=fixtures.RecordSkillInputTests.sent_tool(self,reader,'patient_record_read_original',{'page_no':1})
        reader.input_sent([message])
        operand=dict(source_ref='record',subrange=dict(start=0,end=len(text)))
        result=reader.calculate(dict(operation='divide',output_unit='mg/kg',inputs=[
            dict(operand,value=250,unit='mg'),dict(operand,value=10,unit='kg')]))
        self.assertNotIn(result['fact_id'],reader.delivery.facts)
        reader.returned('calculate_record_values',result)
        reader.input_sent([dict(role='tool',content=json.dumps(result,ensure_ascii=False))])
        self.assertIn(result['fact_id'],reader.delivery.computations)
        draft=self.empty_report()
        draft['issues']=[dict(problem='剂量'+result['display'],trigger='需核对',reasoning='需核对',recommendation='人工',
                             fact_ids=[result['fact_id']],basis_refs=[])]
        self.assertEqual(reader.finish(draft)['output_object']['issues'][0]['record_evidence_status'],'verified')
