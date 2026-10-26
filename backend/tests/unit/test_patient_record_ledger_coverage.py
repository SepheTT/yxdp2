"""Ledger verdict and mandatory medication delivery; offline, no model calls."""
from tests.support import test_env  # noqa: F401
import copy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from app.services import patient_record_result_contract as gate
from app.services.material_blocks.assembly import DeliverySet, Preparation, compact_medication
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.run_budget import RunBudget, estimate_tokens
from app.services.material_blocks.runtime import annotate_report, first_messages, select_materials
from app.services.patient_record_output_budget import size
from tests.unit import test_patient_record_result_contract as fixtures


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PatientRecordResultContracts()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def validate(self, code='solvent_or_carrier', reason='同组溶媒，不是独立治疗目标', *, host_rule=False):
        draft = self.fixture.id_only()
        draft['issues'] = []
        draft['ledger'] = [dict(entry_id='m1', verdict='not_applicable', category_code=code, reason=reason),
                           dict(entry_id='m2', verdict='not_checked', reason='治疗药未查完')]
        deliveries = self.fixture.deliveries()
        if host_rule:
            deliveries[0]['items'][0]['scope_screen'] = dict(status='outside_scope',
                category_code='outside_requirement', reason='需求只检查抗菌药物；宿主按药类别判定范围外')
        return self.fixture.validate(draft, deliveries=deliveries)

    def test_allowed_codes_and_separate_rendering(self):
        for code in gate.NOT_APPLICABLE_CATEGORIES:
            result = self.validate(code, host_rule=code == 'outside_requirement')
            self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_applicable')
            # Display policy: the exempt row is counted on its own line, the unfinished one is listed.
            self.assertIn('不适用 1 项', result['output'])
            self.assertNotIn('同组溶媒', result['output'])
            self.assertIn('没查成；治疗药未查完', result['output'])
            self.assertNotIn('见问题 plicable', result['output'])
            self.assertEqual(result['output_object']['ledger_status'], 'partial')

    def test_invalid_category_or_reason_degrades_to_not_checked(self):
        for code, reason in [('outside_requirement', '模型自行免查但没有宿主规则'), ('other', '原因'), (None, '原因'), ('basic_infusion', ''),
                             ('basic_infusion', ' '*5)]:
            result = self.validate(code, reason)
            self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_checked')
            self.assertTrue(result['audit']['ledger_errors'])

    def test_long_exemption_reason_is_soft_truncated(self):
        result = self.validate('basic_infusion', '字'*101)
        self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_applicable')
        self.assertIn('已截断', result['output_object']['ledger'][0]['reason'])
        self.assertFalse(result['audit']['ledger_errors'])

    def test_category_code_is_conditional_and_unknown_or_duplicate_still_rejected(self):
        for mutation in ('missing', 'extra_on_checked', 'unknown', 'duplicate'):
            draft = self.fixture.id_only(); draft['issues'] = []
            row = dict(entry_id='m1', verdict='not_applicable', category_code='contrast_agent', reason='造影用途')
            if mutation == 'missing': row.pop('category_code')
            if mutation == 'extra_on_checked': row['verdict'] = 'no_concern'
            if mutation == 'unknown': row['entry_id'] = 'foreign'
            draft['ledger'] = [row, copy.deepcopy(row)] if mutation == 'duplicate' else [row]
            result = self.fixture.validate(draft, deliveries=self.fixture.deliveries())
            self.assertEqual(result['output_object']['ledger_status'], 'partial')
            self.assertTrue(result['audit']['ledger_errors'])

    def test_exempt_rows_do_not_complete_unchecked_therapy_or_manufacture_judgement(self):
        result = self.validate(); delivery = DeliverySet(self.fixture.context)
        delivery.activate([]); delivery.receive('patient_record_medication_list', self.fixture.deliveries()[0])
        report = annotate_report(result, delivery, [], RunBudget())['output_object']
        self.assertEqual(report['analysis_completion'], 'not_completed')
        self.assertEqual(report['ledger_status'], 'partial')
        report['ledger'][1].update(verdict='no_concern', reason='已查适用项')
        report = annotate_report(result, delivery, [], RunBudget())['output_object']
        self.assertEqual(report['analysis_completion'], 'completed')

    def test_discharge_documentation_issue_uses_record_fact_without_kb(self):
        self.fixture.set_fact_text('出院带药：阿司匹林。')
        draft = self.fixture.id_only()
        draft['issues'] = [dict(problem='出院带药用法用量记录缺失', trigger='{fact:f1}',
            reasoning='该记录 {fact:f1} 只有药名，居家用药方案无法核对', fact_ids=['f1'], basis_refs=[],
            recommendation='请医生补全出院医嘱的剂量、频次、途径')]
        draft['ledger'] = [dict(entry_id='m1', verdict='not_checked', reason='尚未检查'),
                           dict(entry_id='m2', verdict='issue:I1', reason='出院记录缺剂量频次')]
        result = self.fixture.validate(draft, deliveries=self.fixture.deliveries())
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'verified')
        self.assertEqual(result['output_object']['ledger'][1]['verdict'], 'issue:I1')
        self.assertEqual(result['output_object']['issues'][0]['basis_refs'], [])


class CompactTests(unittest.TestCase):
    def rows(self, count=20):
        return [dict(entry_id=f'm{i}', name=f'药品{i}', dose='1', unit='g', frequency='qd', route='ivgtt',
                     start_time='2026-10-01', stop_time='2026-10-02', order_type='长期',
                     source_role='order', classification='drug', occurrences=[]) for i in range(count)]

    def test_block_reserves_all_rows_before_any_long_original(self):
        rows = self.rows()
        for row in rows: row['sources']=[dict(page_no=1,unit_id=row['entry_id'])]
        delivery = DeliverySet({})
        prep = Preparation(lambda *a: dict(ok=True, items=rows, status='complete'), RunBudget(), delivery)
        block = BLOCKS['record.medications']
        prep.original=lambda location: ([dict(text='长原文'*2000,source=dict(source_ref=location['unit_id'],start=0,end=6000))],None)
        material = block.executor(prep, block, {}, 16000)
        self.assertEqual(set(delivery.expected), {i['entry_id'] for i in material['items']})
        self.assertEqual(material['coverage']['pending_count'], 0)
        self.assertGreater(size(material), 16000)
        self.assertTrue(all(i.get('record_refs') for i in material['items']))
        self.assertTrue(all(i['dose']=='1' and i['frequency']=='qd' for i in material['items']))

    def packet(self, block, items, originals=()):
        return dict(block_id=block, items=items, originals=list(originals), gaps=[], source_refs=[],
                    coverage=dict(expected_count=len(items), delivered_count=len(items), pending_count=0),
                    delivery=dict(payload_hash='0'*64, chars=0, material_id=block))

    def test_round_pressure_preserves_all_compact_fields_and_drops_evidence_eligibility(self):
        rows = [{**compact_medication(i), 'computed':{'large':'算'*500},
                 'fact_id':i['entry_id'], 'dimension':'medication',
                 'record_refs':[dict(source_ref='hidden', subrange=dict(start=0,end=5000))]} for i in self.rows()]
        material = self.packet('record.medications', rows, [dict(text='长'*5000,
            source=dict(source_ref='hidden',start=0,end=5000))])
        labs = self.packet('record.key_labs', [dict(fields=dict(name='检验',result='值'*1000))]*20)
        for reserve, extra in [(3600, []), (0, [dict(role='user',content='修订信息'*1000)])]:
            budget=RunBudget(dict(max_prompt_tokens=14000))
            selected=select_materials([labs,material], 'p', 'u', [], budget, reserve_tokens=reserve, extra=extra)
            meds=selected[1]
            self.assertEqual([i['entry_id'] for i in meds['items']], [i['entry_id'] for i in rows])
            for old,new in zip(rows,meds['items']):
                for field in ('name','dose','unit','frequency','route','start_time','stop_time','entry_id'):
                    self.assertEqual(old[field],new[field])
            self.assertEqual(meds['coverage']['pending_count'],0)
            self.assertTrue(all({'fact_id','dimension','record_refs'}.isdisjoint(i) for i in meds['items']))
            delivery=DeliverySet(dict(general_run_id='r',encounter_id='e',version_id='v',parse_run_id='p'))
            delivery.activate(selected)
            self.assertFalse(delivery.allows('hidden',0,10))
            tokens=estimate_tokens(dict(messages=first_messages('p','u',selected)+extra,tools=[]))
            self.assertLessEqual(tokens,14000-512-reserve)

    def test_impossible_compact_minimum_is_explicit_and_never_silently_drops_rows(self):
        material=self.packet('record.medications',[compact_medication(i) for i in self.rows(100)])
        budget=RunBudget(dict(max_prompt_tokens=1000))
        selected=select_materials([material],'p','u',[],budget)
        self.assertEqual(len(selected[0]['items']),100)
        gap=selected[0]['gaps'][-1]
        self.assertEqual(gap['code'],'medication_compact_input_budget')
        self.assertGreater(gap['required_tokens'],gap['available_tokens'])
        with self.assertRaisesRegex(Exception,'input_cap'):
            budget.admit(dict(messages=first_messages('p','u',selected),tools=[]))

    @unittest.skipUnless(os.environ.get('L7_MEDICATION_SNAPSHOT'), 'optional frozen L7 snapshot')
    def test_sample1_frozen_dispatch(self):
        from tests.support.material_blocks_replay import frozen_dispatch
        with frozen_dispatch(os.environ['L7_MEDICATION_SNAPSHOT']) as (context,dispatch):
            delivery=DeliverySet(context);prep=Preparation(dispatch,RunBudget(),delivery)
            block=BLOCKS['record.medications'];material=block.executor(prep,block,{},block.max_chars)
            self.assertEqual(len(delivery.expected),20)
            self.assertEqual(set(delivery.expected),{i['entry_id'] for i in material['items']})
            self.assertLessEqual(size(material),24000)


class PackageTests(unittest.TestCase):
    def test_version_rule_prompt_and_tooling_hashes_agree(self):
        from app.skills_runtime.skillmd_parser import parse_skill_md
        from app.services.portable_method_package_contract import compute_package_hash, validate_checksums_manifest
        root=Path(__file__).resolve().parents[3]/'tasks/patient-record-platform/skills/inpatient-medication-review'
        files={f.relative_to(root).as_posix():f.read_bytes() for f in root.rglob('*') if f.is_file()}
        manifest=json.loads(files['skill.pkg.json'])
        prompt=files['SKILL.md'].decode()
        self.assertEqual(manifest['version'],'0.3.10')
        self.assertEqual(parse_skill_md(prompt).overrides['version_label'],'0.3.10')
        self.assertIn(files['references/discharge_rule.md'].decode(),prompt)
        self.assertEqual(compute_package_hash(files),manifest['package_hash'])
        self.assertEqual(validate_checksums_manifest(json.loads(files['checksums.json']),files),[])
