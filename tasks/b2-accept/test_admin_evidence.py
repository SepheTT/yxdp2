"""Safety checks for the acceptance harness only; no API, DB or model traffic."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[2]/'backend')]
import admin_evidence as evidence
import verify


class Rows:
    def __init__(self, rows): self.rows = rows
    def fetchall(self): return deepcopy(self.rows)


class ReadFixture:
    def __init__(self, audits=(), runs=()): self.audits, self.runs = audits, runs
    def execute(self, sql):
        assert sql.startswith('SELECT '), 'No SQL mutation is allowed in accounting'
        return Rows(self.audits if 'FROM llm_call_audit' in sql else self.runs)


def run(rid, attempts, status='success', parent=None):
    return dict(run_id=rid,parent_run_id=parent,status=status,
        options_json={'_runtime_input_pool':{'packet_attempts':attempts}})


def audit(rid, prompt=20, completion=30):
    return dict(run_id=rid,prompt_tokens=prompt,completion_tokens=completion)


class AccountingTests(unittest.TestCase):
    def test_all_earlier_nonpacket_calls_and_both_domains_share_budget(self):
        usage = evidence.usage_snapshot(ReadFixture([audit('old',1_900_000,100_000)]))
        self.assertEqual(usage['known_actual'],2_000_000)
        self.assertTrue(evidence.budget_decision(usage,1_000_000)['allowed'])
        self.assertFalse(evidence.budget_decision(usage,1_000_001)['allowed'])

    def test_packet_ancestor_mirrors_and_audit_are_not_double_billed(self):
        attempts = {'attempt-1':dict(run_id='child',state='settled',actual=50,reserved=100)}
        usage = evidence.usage_snapshot(ReadFixture([audit('child')],
            [run('parent',attempts),run('child',attempts,parent='parent')]))
        self.assertEqual(usage['occupied'],50)
        self.assertEqual(usage['errors'],[])

    def test_missing_or_unknown_usage_cannot_be_treated_as_zero(self):
        usage = evidence.usage_snapshot(ReadFixture([audit('old',None,None)]))
        self.assertFalse(evidence.budget_decision(usage,1)['allowed'])
        usage = evidence.usage_snapshot(ReadFixture([], [run('a',{
            'x':dict(run_id='a',state='unknown',actual=None,reserved=100)})]))
        self.assertEqual(usage['unknown_reserved'],100)
        decision = evidence.budget_decision(usage,1_000_000)
        self.assertTrue(decision['allowed'])
        self.assertEqual(decision['projected_occupied'],1_000_100)
        self.assertFalse(evidence.budget_decision(usage,2_999_901)['allowed'])

    def test_known_unknown_inflight_are_all_added_to_frozen_run_cap(self):
        usage = evidence.usage_snapshot(ReadFixture([audit('old',1_000_000,0)], [run('a',{
            'x':dict(run_id='a',state='unknown',actual=None,reserved=500_000),
            'y':dict(run_id='a',state='inflight',actual=None,reserved=500_000)})]))
        decision = evidence.budget_decision(usage,1_000_000)
        self.assertTrue(decision['allowed'])
        self.assertEqual(decision['projected_occupied'],3_000_000)
        self.assertEqual(decision['next_run_limit'],1_000_000)
        self.assertFalse(evidence.budget_decision(usage,1_000_001)['allowed'])

    def test_missing_zero_negative_or_noninteger_run_cap_fails_closed(self):
        usage = evidence.usage_snapshot(ReadFixture())
        for cap in (None,0,-1,True,1_000_000.0,'1000000'):
            with self.subTest(cap=cap):
                value = evidence.budget_decision(usage,cap)
                self.assertFalse(value['allowed'])
                self.assertIn('positive_frozen_run_limit_required',value['reasons'])

    def test_explicit_zero_settlement_witnesses_free_rejection(self):
        usage = evidence.usage_snapshot(ReadFixture([audit('a',None,None)],[run('a',{
            'x':dict(run_id='a',state='settled',actual=0,reserved=100)})]))
        self.assertEqual(usage['errors'],[])
        self.assertEqual(usage['occupied'],0)

    def test_inflight_and_active_run_block_new_admission(self):
        usage = evidence.usage_snapshot(ReadFixture([], [run('a',{
            'x':dict(run_id='a',state='inflight',actual=None,reserved=100)},status='running')]))
        self.assertEqual(usage['inflight_reserved'],100)
        self.assertFalse(evidence.budget_decision(usage,1)['allowed'])

    def test_actual_over_reservation_is_counted_in_full(self):
        usage = evidence.usage_snapshot(ReadFixture([audit('a',50,100)],[run('a',{
            'x':dict(run_id='a',state='settled',actual=150,reserved=100,overrun=50)})]))
        self.assertEqual(usage['occupied'],150)
        self.assertTrue(evidence.budget_decision(usage,1)['allowed'])

    def test_audit_above_settlement_and_divergent_mirror_fail_closed(self):
        a = {'x':dict(run_id='a',state='settled',actual=40,reserved=100)}
        usage = evidence.usage_snapshot(ReadFixture([audit('a')],[run('a',a)]))
        self.assertIn('audit_exceeds_packet_settlement',usage['errors'])
        b = deepcopy(a); b['x']['actual'] = 41
        usage = evidence.usage_snapshot(ReadFixture([],[run('a',a),run('b',b)]))
        self.assertIn('ancestor_attempt_mirror_mismatch',usage['errors'])


class BoundaryTests(unittest.TestCase):
    def test_disabled_models_refuse_before_preflight_or_http(self):
        c = evidence.Collector.__new__(evidence.Collector)
        c.state = {}
        with patch.object(evidence,'load',return_value=dict(models_enabled=False,mock=False)), \
             patch.object(c,'call') as call, patch.object(c,'preflight') as preflight:
            with self.assertRaisesRegex(evidence.Stop,'models_disabled_no_preview_posted'):
                c.execute(10)
            call.assert_not_called(); preflight.assert_not_called()
        self.assertNotIn('launch_intent_at',c.state)

    def test_progress_keeps_real_f4_stage_and_counts_without_text(self):
        source = dict(schema_version='packet-progress/v1',basis='persisted_execution_ledger',
            stage='judgement',label='private text',stages=[dict(code='followup',state='not_required',label='text',requested_pages=1)])
        value = evidence.progress_counts(source)
        self.assertEqual(value['stage'],'judgement')
        self.assertEqual(value['stages'][0]['requested_pages'],1)
        self.assertNotIn('label',value)
        self.assertNotIn('label',value['stages'][0])

    def test_citations_keep_locations_and_never_quote_or_name(self):
        value = evidence.citation_summary(dict(basis=[dict(source_ref='E1',unit_id='unit1',quote='private',name='private',start=0,end=7)]))
        self.assertEqual(value['count'],1)
        self.assertEqual(value['sources'][0],dict(source_ref='E1',unit_id='unit1',start=0,end=7))

    def test_e1_and_j2_registry_stages_cannot_be_substituted(self):
        cap = evidence.load(evidence.HERE/'approval-patch-final.json')['model_capacity']
        value = dict(phase0_runtime_check_passed=True,global_config_version=6,providers=[],
            models=[dict(model_name='qwen3.6-35b-a3b',model_id='m',provider_id='p',status='enabled',model_capacity=cap)],
            task_routing=[dict(task_name='patient_record_skill_run',capability='chat',model_id='m')])
        self.assertEqual(verify.check_registry(value,'j2')['config_version'],6)
        with self.assertRaises(AssertionError): verify.check_registry(value,'e1')
        value['models'][0]['model_capacity'] = None; value['task_routing'] = []
        verify.check_registry(value,'e1')
        with self.assertRaises(AssertionError): verify.check_registry(value,'j2')


if __name__ == '__main__':
    unittest.main()
