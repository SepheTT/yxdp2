"""Fourth-stage regressions: canonical ranges, displays, and local omissions."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.services import patient_record_result_contract as gate
from app.services.material_blocks import compute
from app.services.material_blocks.skill_input import skill_report_prompt
from tests.unit import test_record_skill_input as fixtures
from tests.unit.test_record_facts_first_stage3 import packet
from tests.unit.test_patient_record_material_blocks import plan, declaration
from app.services.patient_record_qa_evidence import digest


class CalculationBindings(unittest.TestCase):
    setUp = fixtures.RecordSkillInputTests.setUp
    dispatch = fixtures.RecordSkillInputTests.dispatch
    make = fixtures.RecordSkillInputTests.make
    empty_report = fixtures.RecordSkillInputTests.empty_report

    def calculation_report(self):
        m = packet('2026-10-01 09:00', '2026-10-03 08:28')
        self.medications = [dict(m['items'][0], classification='drug', source_role='order',
            sources=[dict(page_no=1, unit_id='unit0'), dict(page_no=2, unit_id='unit1')])]
        for o in m['originals']:
            source = dict(self.source, **o['source'], excerpt=o['text'],
                unit_length=len(o['text']), content_hash=digest(o['text']))
            self.sources[source['source_ref']] = source
        reader = self.make(plan([declaration('record.medications')]))
        reader.input_sent([reader.message()])
        calc = reader.materials[0]['computed_facts'][0]
        draft = self.empty_report()
        draft['facts'] = [copy.deepcopy(reader.delivery.facts[calc['fact_id']])]
        draft['issues'] = [dict(problem='需核对', trigger='需核对', reasoning='需核对',
            recommendation='人工复核', fact_ids=[calc['fact_id']], basis_refs=[])]
        return reader, calc, draft

    def test_explicit_short_ref_expands_before_binding_comparison(self):
        reader, _, draft = self.calculation_report()
        draft['facts'][0]['record_refs'] = [dict(source_ref=r['source_ref'])
            for r in draft['facts'][0]['record_refs']]
        result = reader.finish(draft)
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'verified')

    def test_full_subranges_are_accepted(self):
        reader, _, draft = self.calculation_report()
        self.assertEqual(reader.finish(draft)['output_object']['issues'][0]['record_evidence_status'], 'verified')

    def assert_host_calculation(self, reader, calc, draft, *, warning=True):
        expected = copy.deepcopy(reader.delivery.facts[calc['fact_id']]['record_refs'])
        original = copy.deepcopy(draft)
        canonical = copy.deepcopy(draft)
        canonical['facts'] = [copy.deepcopy(reader.delivery.facts[calc['fact_id']])]
        baseline = reader.finish(canonical)
        result = reader.finish(draft)
        self.assertEqual(draft, original)
        self.assertEqual(result['audit']['rejections'], [])
        self.assertEqual('calculation_refs_from_host' in result['audit']['warnings'], warning)
        fact = result['output_object']['facts'][0]
        self.assertEqual(fact['record_evidence_status'], 'verified')
        self.assertEqual(fact['assertion'], calc['text'])
        self.assertEqual(fact['source_type'], 'platform_calculation')
        self.assertEqual([(r['source_ref'], r['start'], r['end']) for r in fact['record_refs']],
                         [(r['source_ref'], r['subrange']['start'], r['subrange']['end']) for r in expected])
        # The fixture leaves its medication ledger unchecked in both reports.
        self.assertEqual(result['output_object']['record_evidence_status'],
                         baseline['output_object']['record_evidence_status'])
        self.assertNotIn('degraded_items_to_manual', result['audit'])
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'verified')

    def test_two_shortened_calculations_do_not_make_the_report_partial(self):
        reader, calc, draft = self.calculation_report()
        # Exercise validate_report without an unrelated medication ledger.
        reader.delivery.ledger_mode = 'not_applicable'
        second_id = 'calc_second'
        reader.delivery.computations[second_id] = copy.deepcopy(calc)
        reader.delivery.computations[second_id]['fact_id'] = second_id
        reader.delivery.facts[second_id] = dict(copy.deepcopy(reader.delivery.facts[calc['fact_id']]), fact_id=second_id)
        short_ref = dict(source_ref=draft['facts'][0]['record_refs'][0]['source_ref'])
        draft['facts'] = [dict(fact_id=fid, record_refs=[short_ref]) for fid in (calc['fact_id'], second_id)]
        draft['issues'][0]['fact_ids'].append(second_id)
        result = gate.validate_report(None, 'run', draft, self.registry, model_delivery=reader.delivery)
        self.assertEqual(result['audit']['rejections'], [])
        self.assertIn('calculation_refs_from_host', result['audit']['warnings'])
        self.assertEqual(len(result['output_object']['facts']), 2)
        self.assertTrue(all(f['source_type'] == 'platform_calculation' for f in result['output_object']['facts']))
        self.assertEqual(result['output_object']['record_evidence_status'], 'verified')

    def test_wrong_ref_uses_host_binding(self):
        reader, calc, draft = self.calculation_report()
        draft['facts'][0]['record_refs'][0]['source_ref'] = 'nonexistent'
        self.assert_host_calculation(reader, calc, draft)

    def test_wrong_interval_uses_host_binding(self):
        reader, calc, draft = self.calculation_report()
        draft['facts'][0]['record_refs'][0]['subrange']['start'] += 1
        self.assert_host_calculation(reader, calc, draft)

    def test_one_short_source_does_not_drop_the_other_calculation_input(self):
        reader, calc, draft = self.calculation_report()
        self.assertEqual(len(draft['facts'][0]['record_refs']), 2)
        draft['facts'][0]['record_refs'] = [dict(source_ref=draft['facts'][0]['record_refs'][0]['source_ref'])]
        self.assert_host_calculation(reader, calc, draft)

    def test_omitted_or_empty_calculation_refs_use_host_binding(self):
        for refs in (None, []):
            with self.subTest(refs=refs):
                reader, calc, draft = self.calculation_report()
                if refs is None:
                    draft['facts'] = [dict(fact_id=calc['fact_id'])]
                else:
                    draft['facts'][0]['record_refs'] = refs
                self.assert_host_calculation(reader, calc, draft, warning=False)

    def test_host_binding_still_requires_actually_delivered_ranges(self):
        reader, _, draft = self.calculation_report()
        reader.delivery.ranges.clear()
        result = reader.finish(draft)
        self.assertFalse(result['output_object']['issues'])
        self.assertIn('ref_not_delivered_to_model', [r['reason'] for r in result['audit']['rejections']])

    def test_unread_calculation_is_not_stripped_from_mixed_issue_as_sourceless(self):
        reader, calc, draft = self.calculation_report()
        good = copy.deepcopy(draft['facts'][0])
        good['fact_id'] = 'good'
        good['record_refs'] = good['record_refs'][:1]
        draft['facts'].append(good)
        draft['facts'][0]['record_refs'] = []
        draft['issues'][0]['fact_ids'].append('good')
        # The ordinary fact keeps its delivered input, the calculation loses
        # its other required input. Its empty model refs are still host-bound.
        reader.delivery.ranges.pop(calc['record_refs'][1]['source_ref'])
        result = reader.finish(draft)
        self.assertIn('good', [f['fact_id'] for f in result['output_object']['facts']])
        self.assertEqual(result['output_object']['issues'], [])
        self.assertIn('issue_fact_not_verified', str(result['audit']['rejections']))
        self.assertNotIn('issue_kept_without_sourceless_fact', result['audit']['warnings'])

    def test_calculation_id_does_not_authorize_new_prose_or_assertion(self):
        reader, calc, draft = self.calculation_report()
        draft['facts'][0]['assertion'] = '虚构用药99999mg'
        draft['issues'][0]['problem'] = '虚构用药99999mg'
        result = reader.finish(draft)
        fact = result['output_object']['facts'][0]
        self.assertEqual(fact['assertion'], calc['text'])
        self.assertIn('patient_record_model_text_unverified', result['audit']['warnings'])
        self.assertEqual(result['output_object']['issues'][0]['prose_check'], 'unreferenced_mentions')

    def test_cross_run_and_version_remain_fatal(self):
        for field in ('general_run_id', 'version_id'):
            with self.subTest(field=field):
                reader, _, draft = self.calculation_report()
                ref = draft['facts'][0]['record_refs'][0]['source_ref']
                if field == 'general_run_id':
                    # Fixture mocks receipt_context; restore its foreign-run
                    # denial instead of expecting the mock to enforce ownership.
                    with patch.object(gate.contexts, 'receipt_context',
                            side_effect=HTTPException(403, 'PATIENT_RECORD_SCOPE_INVALID')):
                        self.assertEqual(reader.finish(draft)['status'], 'failed')
                else:
                    self.sources[ref][field] = 'foreign'
                    self.assertEqual(reader.finish(draft)['status'], 'failed')

    def test_exact_display_is_verified(self):
        reader, calc, draft = self.calculation_report()
        draft['issues'][0]['problem'] = '医嘱跨度' + calc['display']
        self.assertEqual(reader.finish(draft)['output_object']['issues'][0]['record_evidence_status'], 'verified')

    def test_raw_value_is_verified(self):
        reader, calc, draft = self.calculation_report()
        draft['issues'][0]['problem'] = '医嘱跨度' + str(calc['value']) + ' 小时'
        self.assertEqual(reader.finish(draft)['output_object']['issues'][0]['record_evidence_status'], 'verified')

    def test_model_rounding_is_marked(self):
        reader, _, draft = self.calculation_report()
        for value in ('47.47 小时', '47.50 小时', '1.98 天'):
            with self.subTest(value=value):
                draft['issues'][0]['problem'] = '医嘱跨度' + value
                issue = reader.finish(draft)['output_object']['issues'][0]
                self.assertEqual(issue['record_evidence_status'], 'partial')
                self.assertTrue(issue['unreferenced_mentions'])

    def test_removed_issue_degrades_only_its_row(self):
        reader, _, draft = self.calculation_report()
        # Two separate frozen entries; good row is an independently verified gap.
        second = copy.deepcopy(self.medications[0]); second['entry_id'] = 'other'; second['fact_id'] = 'm_other'
        self.medications.append(second)
        reader = self.make(plan([declaration('record.medications')]))
        reader.input_sent([reader.message()])
        draft['facts'] = []
        draft['issues'][0]['fact_ids'] = ['unknown']
        draft['issues'].append(dict(problem='需核对', trigger='需核对', reasoning='需核对',
            recommendation='人工复核', fact_ids=['m_other'], basis_refs=[]))
        draft['ledger'] = [dict(entry_id='entry', verdict='issue:I1', reason='需核对', fact_ids=['m_entry']),
            dict(entry_id='other', verdict='issue:I2', reason='需核对', fact_ids=['m_other'])]
        result = reader.finish(draft)
        self.assertEqual(result['status'], 'success', result['audit'])
        rows = {r['entry_id']: r for r in result['output_object']['ledger']}
        self.assertEqual(rows['other']['verdict'], 'issue:I2')
        self.assertEqual(rows['entry']['verdict'], 'not_checked')
        self.assertIn('所引问题未通过证据核验', rows['entry']['reason'])
        self.assertEqual([i['issue_id'] for i in result['output_object']['issues']], ['I2'])

    def test_removed_issue_degrades_only_dependent_dimension(self):
        reader, _, draft = self.calculation_report()
        draft['facts'] = []
        draft['issues'][0]['fact_ids'] = ['unknown']
        draft['ledger'] = [dict(entry_id='entry', fact_ids=['m_entry'], dimensions=dict(
            antimicrobial=dict(verdict='issue:I1', reason='需核对'),
            duration=dict(verdict='checked', reason='已核对')))]
        result = reader.finish(draft)
        row = result['output_object']['ledger'][0]
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(row['dimensions']['duration']['verdict'], 'checked')
        self.assertEqual(row['dimensions']['antimicrobial']['verdict'], 'not_checked')
        self.assertIn('所引问题未通过证据核验', row['dimensions']['antimicrobial']['reason'])

    def test_report_identity_remains_fatal(self):
        reader, _, draft = self.calculation_report()
        draft['encounter_ref']['version_id'] = 'foreign'
        self.assertEqual(reader.finish(draft)['status'], 'failed')


class DisplayRules(unittest.TestCase):
    def test_clock_display_has_one_decimal_and_date_span(self):
        result = compute.time_difference('2026-10-01 09:00', '2026-10-03 08:28')
        self.assertEqual(result['display'], '47.5 小时（跨 2 个日期）')
        self.assertNotIn('1.977', result['text'])

    def test_days_integer_or_one_decimal(self):
        self.assertEqual(compute.time_difference('2026-10-01', '2026-10-03')['display'], '2 天')
        self.assertEqual(compute.calculation_display(1.25, '天'), '1.2 天')
        self.assertEqual(compute.calculation_display(42, 'h', crossed_date_days=2), '42.0 小时（跨 2 个日期）')
        self.assertEqual(compute.calculation_display(25, 'mg/kg'), '25.00 mg/kg')

    def test_prompt_drug_and_display_constraints(self):
        prompt = skill_report_prompt(dict(encounter_id='synthetic', version_id='synthetic'))
        for text in ('问题正文与建议', '只能使用所引指南原文中逐字出现的药名',
                     '只写类别', '不得自行举具体药名', '逐字使用display'):
            self.assertIn(text, prompt)


if __name__ == '__main__':
    unittest.main()
