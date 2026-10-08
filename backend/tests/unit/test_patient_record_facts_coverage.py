"""Synthetic order coverage and one concrete correction; no model calls."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from app.services import patient_record_facts as f
from app.services.patient_record_fact_items import review_failures
from tests.unit.test_patient_record_facts import META, snapshot, unit

OBS = 'patient_record_fact_observations_v1'
ORDER = '奥美拉唑肠溶胶囊20mg，口服，每日一次，早餐前，疗程14天。'


def work():
    units = [unit('医嘱记录'),
             unit('2026-10-08'),
             unit(ORDER),
             unit('另一药物10mg，口服。')]
    for i, u in enumerate(units):
        u.update(unit_id=f'2:blocks:{i+1}', page_no=2, order_index=i)
    snap = snapshot(units)
    snap['documents'][0].update(document_type='医嘱单', start_page=2, end_page=2)
    return f.build_work(snap)[0]


def answer(conflict=False, invalid=False):
    fields = dict(name='奥美拉唑肠溶胶囊', dose='20', unit='mg', route='口服',
                  frequency='每日一次', start_time='2026-10-08')
    if invalid:
        fields['name'] = '虚构药物'
    return dict(facts=[dict(ref='u3', dimension='medication_order', fields=fields,
                           additional_sources=[{'ref':'u2'}]),
                       dict(ref='u4', dimension='medication_order',
                            fields=dict(name='另一药物',dose='10',unit='mg',route='口服'))],
                no_fact=['u1'] + (['u2'] if conflict else []), needs_review=[], failed=[])


class OrderCoverageTests(unittest.TestCase):
    def run_work(self, replies, grouped=False):
        calls=[]
        def model(task, context, *args):
            if grouped and task != OBS:
                return dict(facts=[], no_fact=[u['ref'] for u in context['units']],
                            needs_review=[], failed=[]), META
            calls.append(copy.deepcopy(context))
            reply = replies[min(len(calls)-1, len(replies)-1)]
            return copy.deepcopy(reply), META
        result = f.advance(work(), {}, 'synthetic-version', {}, model,
                           **({} if grouped else {'_task':OBS}))
        return result, calls

    def test_correct_multi_source_order_is_allowed_in_actual_group(self):
        result, calls = self.run_work([answer()], grouped=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(result['facts']), 2)
        order = result['facts'][0]
        self.assertEqual(order['fields']['dose'], '20')
        self.assertEqual(order['fields']['frequency'], '每日一次')
        self.assertEqual({s['unit_id'] for s in order['sources']}, {'2:blocks:2','2:blocks:3'})
        self.assertEqual(result['outcomes'][2]['status'], 'extracted')
        f.revalidate_result(work(), result)

    def test_conflict_gets_ref_specific_feedback_and_corrects_once(self):
        result, calls = self.run_work([answer(conflict=True), answer()], grouped=True)
        self.assertEqual(len(calls), 2)
        feedback = calls[1]['correction_feedback']
        self.assertIn('medication_order', feedback['allowed_dimensions'])
        failures = {x['ref']:x for x in feedback['rejected_units']}
        self.assertEqual(failures['u2']['reason_code'], 'COVERAGE_INVALID')
        self.assertEqual(failures['u3']['reason_code'], 'COVERAGE_MISSING')
        self.assertEqual(set(failures['u2']['related_refs']), {'u2','u3'})
        self.assertIn('additional_sources', failures['u2']['instruction'])
        self.assertEqual(len(result['facts']), 2)  # successful neighbour is not duplicated
        self.assertEqual(result['outcomes'][2]['status'], 'extracted')
        self.assertFalse(result['outcomes'][2]['dimension_gaps'])
        self.assertEqual(len(result['recovery_attempts']), 1)

    def test_repeated_conflict_stays_visible_and_bounded(self):
        result, calls = self.run_work([answer(conflict=True)], grouped=True)
        self.assertEqual(len(calls), 2)
        self.assertEqual([x['fields']['name'] for x in result['facts']], ['另一药物'])
        failure = next(x for x in review_failures([result]) if x['unit_id']=='2:blocks:3')
        self.assertEqual(failure['reason_code'], 'COVERAGE_MISSING')
        self.assertIn('该单元未提取', failure['message'])
        self.assertIn('medication_order', failure['dimension_gaps'][0]['dimensions'])

    def test_missing_receipt_followup_has_feedback_and_no_third_call(self):
        missing = dict(facts=[],no_fact=['u1','u2','u4'],needs_review=[],failed=[])
        result, calls = self.run_work([missing, dict(facts=[],no_fact=[],needs_review=[],failed=[])])
        self.assertEqual(len(calls), 2)
        self.assertEqual([u['text'] for u in calls[1]['units']], [ORDER])
        self.assertEqual(calls[1]['correction_feedback']['rejected_units'][0]['ref'], 'u1')
        self.assertEqual(result['outcomes'][2]['reason_code'], 'COVERAGE_MISSING')

    def test_no_fact_correction_cannot_erase_rejected_order(self):
        nofact = dict(facts=[],no_fact=['u1','u2','u3','u4'],needs_review=[],failed=[])
        result, calls = self.run_work([answer(conflict=True), nofact])
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['outcomes'][2]['status'], 'failed')
        self.assertEqual(result['outcomes'][2]['reason_code'], 'COVERAGE_MISSING')

    def test_invalid_corrected_value_is_not_accepted(self):
        result, calls = self.run_work([answer(conflict=True), answer(invalid=True)])
        self.assertEqual(len(calls), 2)
        self.assertFalse(any(x['fields']['name']=='奥美拉唑肠溶胶囊' for x in result['facts']))
        self.assertEqual(result['outcomes'][2]['reason_code'], 'COVERAGE_MISSING')
        self.assertEqual(result['recovery_attempts'][0]['outcomes'][2]['reason_code'], 'FIELD_NOT_IN_EXCERPT')

    def test_wrong_dimension_gets_correction_without_weakening_gate(self):
        bad=answer()
        bad['facts'][0]['dimension']='procedure'
        bad['facts'][0]['fields']={'name':'奥美拉唑肠溶胶囊'}
        bad['facts'][0].pop('additional_sources')
        bad['no_fact']=['u1','u2']
        result, calls = self.run_work([bad, answer()])
        self.assertEqual(len(calls), 2)
        rejected=calls[1]['correction_feedback']['rejected_units']
        self.assertEqual(rejected[0]['reason_code'], 'WRONG_DIMENSION')
        self.assertEqual(result['outcomes'][2]['status'], 'extracted')

    def test_field_error_feedback_retains_original_reason(self):
        result, calls = self.run_work([answer(invalid=True), answer()])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]['correction_feedback']['rejected_units'][0]['reason_code'],
                         'FIELD_NOT_IN_EXCERPT')
        self.assertEqual(result['outcomes'][2]['status'], 'extracted')

    def test_missing_followup_conflict_cannot_trigger_third_correction(self):
        first=dict(facts=[],no_fact=['u1','u4'],needs_review=[],failed=[])
        conflict=dict(facts=[dict(ref='u2',dimension='medication_order',
            fields={'name':'奥美拉唑肠溶胶囊','start_time':'2026-10-08'},
            additional_sources=[{'ref':'u1'}])],no_fact=['u1'],needs_review=[],failed=[])
        result,calls=self.run_work([first,conflict,answer()])
        self.assertEqual(len(calls),2)
        self.assertEqual(result['outcomes'][2]['status'],'failed')
        self.assertEqual(result['outcomes'][2]['reason_code'],'COVERAGE_MISSING')

    def test_proven_out_of_group_candidate_can_correct_to_group_no_fact(self):
        w=work();calls=[]
        task='patient_record_fact_admin_v1'
        def model(_task,context,*args):
            calls.append(copy.deepcopy(context))
            if len(calls)==1:
                bad=answer();bad['no_fact']=['u1','u2']
                return bad,META
            return dict(facts=[],no_fact=[u['ref'] for u in context['units']],
                        needs_review=[],failed=[]),META
        result=f.advance(w,{},'v',{},model,_task=task)
        self.assertEqual(len(calls),2)
        self.assertEqual(result['facts'],[])
        self.assertTrue(all(o['status']=='no_fact' for o in result['outcomes']))
        self.assertTrue(all(o['reason_code'] is None for o in result['outcomes']))
