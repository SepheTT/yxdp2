from tests.support import test_env  # noqa: F401
import copy
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from io import BytesIO
from openpyxl import load_workbook
from app.services.material_blocks.consistency import prepare_consistency, screen
from app.services.material_blocks.assembly import DeliverySet
from app.services.patient_record_report_presentation import issue_fields, record_identity
from app.services.batch_check_export_service import workbook_bytes
from app.services import patient_record_result_contract as gate

REQ='抗菌药物；首剂在切皮前 0.5–1 小时；万古霉素、氟喹诺酮类 1–2 小时；术后 24 小时；手术时间超过 3 小时或失血量大于 1500ml；单次超过 50 mg/kg；每日超过 100 mg/kg'


def packet(block, items):
    originals=[]
    for i in items:
        raw=i.pop('_raw');ref=i['fact_id']+'_source'
        i['record_refs']=[dict(source_ref=ref,subrange=dict(start=0,end=len(raw)))];i['dimension']='other'
        originals.append(dict(text=raw,source=dict(source_ref=ref,start=0,end=len(raw))))
    return dict(block_id=block,items=items,originals=originals)


def fixture():
    return [packet('record.medications',[
        dict(fact_id='m1',entry_id='a',name='头孢曲松',dose='1.5',unit='g',frequency='bid',start_time='2026-02-25 14:13',stop_time='2026-02-28 08:28',_raw='头孢曲松 1.5 g bid 2026-02-25 14:13 2026-02-28 08:28')]),
        packet('record.basics',[dict(fact_id='w',fields=dict(name='体重',value='29 kg'),_raw='体重 29 kg')]),
        packet('record.procedures',[dict(fact_id='p',fields=dict(name='手术'),_raw='切皮时间：2026-02-25 15:00\n麻醉开始：2026-02-25 14:30\n手术开始：2026-02-25 14:45\n手术结束：2026-02-25 16:00\n手术时间：4 小时\n失血量：1600ml')])]


class DeterministicFacts(unittest.TestCase):
    def test_repeat_identical_source_bound_math_and_exact_thresholds(self):
        a,b=fixture(),fixture();prepare_consistency(a,REQ);prepare_consistency(b,REQ)
        self.assertEqual(a,b)
        facts={f['kind']:f for f in a[0]['computed_facts']}
        self.assertAlmostEqual(facts['order_duration']['value'],66.25)
        self.assertAlmostEqual(facts['single_dose_per_kg']['value'],1500/29)
        self.assertTrue(facts['single_dose_per_kg']['requirement_comparison']['exceeded'])
        self.assertTrue(facts['daily_dose_per_kg']['requirement_comparison']['exceeded'])
        self.assertTrue(facts['first_dose_to_切皮']['requirement_comparison']['matched'])
        self.assertTrue(facts['postoperative_stop']['requirement_comparison']['exceeded'])
        self.assertTrue(facts['blood_loss']['requirement_comparison']['exceeded'])
        self.assertTrue(facts['surgery_duration']['requirement_comparison']['exceeded'])
        self.assertEqual(facts['single_dose_per_kg']['fact_ids'],['m1','w'])
        self.assertIn('医嘱时间',facts['order_duration']['time_basis'])

    def test_missing_conflicting_and_unsourced_inputs_never_computed(self):
        a=fixture();a[1]['items'][0]['fields']['value']='30 kg'
        a[0]['items'][0]['stop_time']='2026-03-01 00:00'
        facts=prepare_consistency(a,REQ)
        self.assertEqual(next(f for f in facts if f['kind']=='order_duration')['status'],'missing')
        self.assertEqual(next(f for f in facts if f['kind']=='single_dose_per_kg')['status'],'missing')
        a=fixture();a.append(packet('record.basics',[dict(fact_id='w2',fields=dict(name='体重',value='30 kg'),_raw='体重30 kg')]))
        self.assertEqual(next(f for f in prepare_consistency(a,REQ) if f['kind']=='single_dose_per_kg')['status'],'missing')

    def test_numeric_substrings_and_date_only_order_times_are_not_inputs(self):
        a=fixture();a[0]['items'][0]['dose']='0.5'
        facts=prepare_consistency(a,REQ)
        self.assertEqual(next(f for f in facts if f['kind']=='single_dose_per_kg')['status'],'missing')
        a=fixture();a[0]['items'][0]['start_time']='2026-02-25'
        self.assertEqual(next(f for f in prepare_consistency(a,REQ) if f['kind']=='order_duration')['status'],'missing')

    def test_scope_survives_compaction_and_does_not_change_other_requirements(self):
        from app.services.material_blocks.assembly import compact_medication
        a=fixture();prepare_consistency(a,REQ)
        self.assertEqual(compact_medication(a[0]['items'][0])['scope_screen']['status'],'in_scope')
        a=fixture();prepare_consistency(a,'PPI检查')
        self.assertEqual(a[0]['items'][0]['scope_screen']['status'],'outside_scope')

    def test_no_invented_thresholds_or_date_only_precision(self):
        a=fixture();facts=prepare_consistency(a,'抗菌药物')
        self.assertFalse(any('requirement_comparison' in f for f in facts))
        a[2]['originals'][0]['text']='手术日期 2026-02-25'
        facts=prepare_consistency(a,REQ)
        self.assertTrue(all(f['status']=='missing' for f in facts if f['kind'].startswith('first_dose_to_')))

    def test_known_drug_scope_unknowns_and_different_requirement(self):
        self.assertEqual(screen('注射用甲泼尼龙琥珀酸钠（国采）',REQ)['category_code'],'outside_requirement')
        self.assertEqual(screen('注射用头孢曲松钠',REQ)['status'],'in_scope')
        self.assertEqual(screen('头孢合成新药',REQ)['status'],'undetermined')
        self.assertEqual(screen('新药注射液',REQ)['status'],'undetermined')
        self.assertEqual(screen('奥美拉唑与未收录复方药',REQ)['status'],'undetermined')
        self.assertEqual(screen('奥美拉唑','PPI检查')['status'],'in_scope')

    def test_only_delivered_inputs_can_support_host_numbers(self):
        a=fixture();prepare_consistency(a,REQ)
        d=DeliverySet(dict(general_run_id='r',encounter_id='e',version_id='v',parse_run_id='p'))
        d.activate(a[:1]);self.assertFalse(any('mg/kg' in t for t in d.computed_texts))
        d.activate(a);self.assertTrue(any('51.72 mg/kg' in t for t in d.computed_texts))

    def test_outside_scope_drugs_do_not_multiply_surgical_pairs(self):
        from app.services.material_blocks.run_budget import estimate_tokens
        a=fixture();med=a[0]['items'][0];med['name']='注射用奥美拉唑钠'
        a[0]['items']=[{**copy.deepcopy(med),'entry_id':str(n),'fact_id':'m'+str(n)} for n in range(21)]
        a[2]['items']=[{**copy.deepcopy(a[2]['items'][0]),'fact_id':'p'+str(n)} for n in range(4)]
        before=estimate_tokens(a);facts=prepare_consistency(a,'围手术期抗菌药物；切皮前 0.5–1 小时；术后 24 小时')
        self.assertFalse(any(f['kind'].startswith('first_dose_to_') for f in facts))
        # Model packets shed host-only asset provenance; the audit retains it.
        from app.services.material_blocks.assembly import model_medication
        presented=copy.deepcopy(a)
        presented[0]['items']=[model_medication(i) for i in a[0]['items']]
        self.assertLess(estimate_tokens(presented)-before,12000)
        self.assertTrue(any(f['kind']=='order_duration' and f['status']=='computed' for f in facts))

    def test_scope_gate_rejects_exemption_of_antibacterial(self):
        from tests.unit.test_patient_record_result_contract import fixture as contract_fixture
        context,source,registry,draft=contract_fixture()
        delivery=dict(ok=True,**{k:context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
            items=[dict(entry_id='a',name='头孢曲松',source_role='order',classification='drug',scope_screen=screen('头孢曲松',REQ))])
        draft['ledger']=[dict(entry_id='a',verdict='not_applicable',category_code='basic_infusion',reason='无关')]
        with patch.object(gate.contexts,'start_run_context',return_value=(context,{},{})), patch.object(gate.contexts,'receipt_context',return_value=(context,{},{})), patch.object(gate.evidence,'lookup',return_value=source):
            result=gate.validate_report(None,'run',draft,registry,medication_deliveries=[delivery])
        self.assertEqual(result['output_object']['ledger'][0]['verdict'],'not_checked')


class ReadableReport(unittest.TestCase):
    def fixture(self):
        raw='synthetic table alpha beta gamma | dose | time | stopped'
        source=dict(source_ref='r',page_no=3,unit_id='u',excerpt=raw,original_page_url='/patient-records/e?version=v&page=3&unit=u')
        report=dict(facts=[dict(fact_id='m_123',assertion=raw,record_evidence_status='verified',record_refs=[source])])
        issue=dict(issue_id='I1',problem='疗程偏长 {fact:m_123} [m_123]\n'+raw,trigger='需核对',reasoning='原因',recommendation='审核',fact_ids=['m_123'],basis_refs=[])
        return report,issue,raw

    def test_separate_prose_sources_and_do_not_mutate_saved_report(self):
        report,issue,raw=self.fixture();before=copy.deepcopy((report,issue));view=issue_fields(report,issue)
        self.assertIn('疗程偏长',view['problem']);self.assertNotIn(raw,view['problem']);self.assertNotIn('m_123',view['problem'])
        self.assertEqual(view['original_sources'][0]['excerpt'],raw);self.assertEqual((report,issue),before)

    def test_unlocated_tables_are_preserved_and_unverified(self):
        report,issue,raw=self.fixture();issue['problem']+='\na | b | c | d'
        view=issue_fields(report,issue)
        self.assertNotIn('a | b | c | d',view['problem'])
        self.assertEqual(view['original_sources'][-1]['source_kind'],'unlocated')

    def test_confirmed_identity_and_no_uuid_fallback(self):
        with patch('app.services.patient_record_report_presentation.fetch_one',return_value={'confirmed_values_json':json.dumps([dict(field='medical_record_no',value='0123'),dict(field='admission_date',value='2026-01-01'),dict(field='hospital',value='测试医院')])}):
            identity=record_identity(None,'uuid');self.assertEqual(identity['record_number'],'0123');self.assertNotIn('uuid',identity['label'])
        with patch('app.services.patient_record_report_presentation.fetch_one',return_value=None):
            self.assertEqual(record_identity(None,'uuid')['label'],'病案号未确认')

    def test_excel_separate_sources_clickable_no_internal_ids(self):
        from tests.unit.test_batch_check_export import item,report as saved
        from app.services.batch_check_service import project_item
        r,i,raw=self.fixture();r={**saved(),**r,'issues':[{**i,'record_evidence_status':'verified','basis_status':'not_found'}]}
        projected=project_item(item(),dict(run_id='c',status='success'),r,record_label='病案号0123')
        projected['record_identity']=dict(admission_date='2026-01-01',hospital='测试医院')
        book=load_workbook(BytesIO(workbook_bytes(dict(items=[projected],counts={},status='success',unfinished=False))))
        self.assertEqual(book['逐份汇总']['C2'].value,'2026-01-01');self.assertEqual(book['逐份汇总']['D2'].value,'测试医院')
        self.assertNotIn(raw,book['逐份汇总']['Q2'].value)
        self.assertEqual(book['原文出处']['F2'].value,raw);self.assertIsNotNone(book['原文出处']['E2'].hyperlink)


class ComparisonTool(unittest.TestCase):
    def test_unknown_severity_and_metadata_only_diff(self):
        spec=importlib.util.spec_from_file_location('comparison',Path(__file__).resolve().parents[3]/'scripts/dev/compare-material-runs.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        row=dict(run_id='r',status='success',output_object_json=json.dumps(dict(encounter_ref=dict(encounter_id='e',version_id='v'),issues=[dict(problem='private conclusion')],ledger=[])))
        a=module.summarize(row);self.assertIsNone(a['serious_count']);self.assertNotIn('private',json.dumps(a))
        b=copy.deepcopy(a);b['issue_count']=0
        self.assertFalse(module.compare({('e','v'):a},{('e','v'):b})['same'])
