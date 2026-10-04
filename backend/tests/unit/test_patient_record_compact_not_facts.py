"""Medication navigation, receipt-backed facts and bounded delivery; no models."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest

from app.services import patient_record_result_contract as gate
from app.services.material_blocks.assembly import DeliverySet, Preparation, compact_medication
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.run_budget import RunBudget, estimate_tokens
from app.services.material_blocks.runtime import first_messages, select_materials, judgement_prompt
from tests.unit import test_patient_record_ledger_coverage as ledger_fixtures
from tests.unit import test_patient_record_result_contract as gate_fixtures


class MedicationNavigationTests(unittest.TestCase):
    def setUp(self):
        self.helper = ledger_fixtures.CompactTests()

    def assemble(self, rows, original):
        delivery = DeliverySet({})
        prep = Preparation(lambda *a: dict(ok=True, items=rows, status='complete'), RunBudget(), delivery)
        prep.original = lambda location: ([copy.deepcopy(original)], None)
        block = BLOCKS['record.medications']
        return delivery, block.executor(prep, block, {}, block.max_chars)

    def test_compact_rows_have_no_fact_keys_and_enriched_rows_keep_linked_facts(self):
        row = self.helper.rows(1)[0]
        row['sources'] = [dict(page_no=1, unit_id='u')]
        _, material = self.assemble([row], dict(text='药品0 1g qd',
            source=dict(source_ref='receipt', start=0, end=9)))
        self.assertTrue({'fact_id', 'dimension', 'record_refs'}.isdisjoint(compact_medication(row)))
        item = material['items'][0]
        self.assertEqual(item['entry_id'], row['entry_id'])
        self.assertEqual(item['fact_id'], 'm_' + row['entry_id'])
        self.assertEqual(item['dimension'], 'medication')
        self.assertEqual(item['record_refs'],
            [dict(source_ref='receipt', subrange=dict(start=0, end=9))])
        self.assertNotIn('original_refs', item)

    def test_linked_fact_passes_gate_but_trimmed_navigation_cannot(self):
        fixture = gate_fixtures.PatientRecordResultContracts()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.set_fact_text('出院带药：阿司匹林。')
        row = dict(entry_id='m1', name='阿司匹林', order_type='discharge',
            source_role='discharge_medication', classification='drug', sources=[dict(page_no=1, unit_id='u')])
        _, material = self.assemble([row], dict(text=fixture.source['excerpt'], source=fixture.source))
        delivery = DeliverySet(fixture.context)
        delivery.activate([material])
        item = material['items'][0]
        draft = fixture.id_only()
        draft['facts'] = [{k:item[k] for k in ('fact_id', 'dimension', 'record_refs')}]
        draft['issues'] = []
        draft['ledger'] = [dict(entry_id='m1', verdict='not_checked', reason='待核对')]
        result = gate.validate_report(None, 'run', json.dumps(draft), fixture.registry,
            medication_deliveries=delivery.medications, model_delivery=delivery)
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        self.assertEqual(delivery.facts, {item['fact_id']:draft['facts'][0]})
        # Even a valid stored receipt cannot be cited after its original is trimmed.
        for key in ('fact_id', 'dimension', 'record_refs'):
            material['items'][0].pop(key)
        material['originals'] = []; material['source_refs'] = []
        trimmed = DeliverySet(fixture.context); trimmed.activate([material])
        result = gate.validate_report(None, 'run', json.dumps(draft), fixture.registry,
            medication_deliveries=trimmed.medications, model_delivery=trimmed)
        self.assertEqual(result['status'], 'failed')
        self.assertTrue(any(r['reason']=='ref_not_delivered_to_model' for r in result['audit']['rejections']))
        draft['facts'][0]['record_refs'] = []
        self.assertEqual(gate.validate_report(None, 'run', json.dumps(draft), fixture.registry,
            medication_deliveries=trimmed.medications, model_delivery=trimmed)['status'], 'failed')

    def materials(self, shared=False):
        rows = [compact_medication(i) for i in self.helper.rows(3)]
        originals = []
        for n, row in enumerate(rows):
            ref = 'shared' if shared and n==2 else f'ref{n}'
            if shared and n==0: ref = 'shared'
            row.update(fact_id='m_' + row['entry_id'], dimension='medication',
                record_refs=[dict(source_ref=ref, subrange=dict(start=0, end=1000))])
            original = dict(text='原'*1000, source=dict(source_ref=ref, start=0, end=1000))
            if original not in originals: originals.append(original)
        return self.helper.packet('record.medications', rows, originals)

    def tokens(self, materials):
        return estimate_tokens(dict(messages=first_messages('p', 'u', materials), tools=[]))

    def test_small_overflow_trims_one_entry_only_and_preserves_other_receipts(self):
        material = self.materials()
        selected = select_materials([material], 'p', 'u', [],
            RunBudget(dict(max_prompt_tokens=self.tokens([material])+512-100)))
        meds = selected[0]
        self.assertEqual(meds['items'][:2], material['items'][:2])
        self.assertTrue({'fact_id', 'dimension', 'record_refs'}.isdisjoint(meds['items'][2]))
        self.assertEqual(meds['originals'], material['originals'][:2])
        self.assertEqual(meds['coverage'], material['coverage'])
        self.assertIn(dict(code='record_evidence_missing', item_id=meds['items'][2]['entry_id'],
            detail='first_input_budget'), meds['gaps'])
        delivery = DeliverySet(dict(general_run_id='r', encounter_id='e', version_id='v', parse_run_id='p'))
        delivery.activate(selected)
        self.assertTrue(delivery.allows('ref0', 0, 1000))
        self.assertFalse(delivery.allows('ref2', 0, 1000))

    def test_non_medication_blocks_trim_in_existing_order_before_medication_originals(self):
        meds = self.materials()
        labs = self.helper.packet('record.key_labs', [dict(text='检'*1000)])
        attached = self.helper.packet('supplementation.patient_data', [dict(text='附'*1000)])
        materials = [meds, labs, attached]
        selected = select_materials(materials, 'p', 'u', [],
            RunBudget(dict(max_prompt_tokens=self.tokens(materials)+512-100)))
        self.assertEqual(selected[0]['originals'], meds['originals'])
        self.assertFalse(selected[1]['items'])
        self.assertEqual(selected[2]['items'], attached['items'])
        without_nonmed = [meds, {**labs, 'items':[]}, {**attached, 'items':[]}]
        selected = select_materials(materials, 'p', 'u', [],
            RunBudget(dict(max_prompt_tokens=self.tokens(without_nonmed)+512-100)))
        self.assertFalse(selected[1]['items'])
        self.assertFalse(selected[2]['items'])
        self.assertEqual(selected[0]['items'][:2], meds['items'][:2])
        self.assertTrue({'fact_id', 'dimension', 'record_refs'}.isdisjoint(selected[0]['items'][2]))

    def test_shared_original_is_retained_for_another_entry(self):
        material = self.materials(shared=True)
        selected = select_materials([material], 'p', 'u', [],
            RunBudget(dict(max_prompt_tokens=self.tokens([material])+512-10)))
        self.assertTrue({'fact_id', 'dimension', 'record_refs'}.isdisjoint(selected[0]['items'][2]))
        self.assertIn(material['originals'][0], selected[0]['originals'])
        self.assertEqual(selected[0]['items'][0]['record_refs'], material['items'][0]['record_refs'])

    def test_discharge_drug_order_type_and_original_reach_model(self):
        from tests.unit import test_patient_record_medication_service as service_fixtures
        from app.services.patient_record_medication_service import compute_medication_list
        from app.services.patient_record_medication_tool import bounded_list, MedicationInput
        frozen = service_fixtures.snapshot([service_fixtures.unit(0, '出院带药：继续口服甲药。')], '出院记录')
        projection = compute_medication_list(frozen, service_fixtures.CATALOG, computed_at='fixed')
        rows = bounded_list(projection, MedicationInput(detail=True), material_sources=True)['items']
        self.assertEqual(len(rows), 1)
        delivery, material = self.assemble(rows, dict(text='出院带药：甲药。',
            source=dict(source_ref='receipt', start=0, end=9)))
        messages = first_messages('p', 'u', [material])
        delivered = json.loads(messages[-1]['content'])['prepared_materials'][0]['items'][0]
        self.assertEqual(delivered['order_type'], 'discharge')
        self.assertEqual(delivered['source_role'], 'discharge_medication')
        self.assertEqual(set(delivery.expected), {rows[0]['entry_id']})
        self.assertIsNone(delivered['dose'])
        self.assertIsNone(delivered['frequency'])
        self.assertEqual(delivered['fact_id'], 'm_' + rows[0]['entry_id'])
        self.assertEqual(delivered['dimension'], 'medication')
        self.assertEqual(delivered['record_refs'][0], dict(source_ref='receipt', subrange=dict(start=0, end=9)))

    def test_non_drug_discharge_advice_mislabeled_as_medication_is_not_promoted(self):
        from tests.unit import test_patient_record_medication_service as service_fixtures
        from app.services.patient_record_medication_service import compute_medication_list
        from app.services.patient_record_medication_tool import bounded_list, MedicationInput
        texts = ['出院医嘱：', '1.加强护理，合理饮食，避免感染；',
                 '2.两周后门诊随访，复查超声。', '3.追踪病理结果；', '4.病情变化，及时就诊。']
        frozen = service_fixtures.snapshot([service_fixtures.unit(n, text) for n,text in enumerate(texts)], '出院记录')
        frozen['facts'] = [dict(generation_id='g', occurrence_id=f'o{n}', fact_id=f'f{n}', quality='parsed',
            payload=dict(fields=dict(name=text, order_type='出院带药')),
            sources=[dict(unit_id=f'1:blocks:{n}', page_no=1)]) for n,text in enumerate(texts) if n]
        projection = compute_medication_list(frozen, service_fixtures.CATALOG, computed_at='fixed')
        self.assertFalse(projection['items'])
        self.assertFalse(bounded_list(projection, MedicationInput(detail=True), material_sources=True)['items'])
        retained = {r['occurrence_id'] for item in projection['unresolved_items'] for r in item['fact_refs']}
        self.assertEqual(retained, {f'o{n}' for n in range(1,5)})

    def test_runtime_prompt_contains_complete_skill_and_navigation_boundary(self):
        from pathlib import Path
        from app.services.general_task_service import _build_system_prompt
        root = Path(__file__).resolve().parents[3]/'tasks/patient-record-platform/skills/inpatient-medication-review'
        skill = (root/'SKILL.md').read_text()
        rule = (root/'references/discharge_rule.md').read_text()
        prompt = judgement_prompt(_build_system_prompt(dict(logic_notes=skill)), planned=True)
        prompt += BLOCKS['record.medications'].model_note
        self.assertIn(rule, prompt)
        self.assertEqual(BLOCKS['record.medications'].model_note,
            '涉及剂量时，先在基本信息里找年龄、体重；材料里有就必须用，没有才写缺失。'
            '没有 record_refs 的用药条目只是台账导航：该条无原文，只能记台账，不能作为事实引用。')
