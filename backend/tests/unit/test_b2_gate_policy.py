"""Four-run continuation accepts partial coverage and reports automatic rates."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest

from tests.support.packet_v2 import row, snapshot
from app.services import packet_layered_evidence as layered

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('tested_b2_gate',ROOT/'tasks/b2-runtime/gate/run-gate-b2c.py')
gate=importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class GatePolicyTests(unittest.TestCase):
    def result(self, **changes):
        report,_=layered.report(snapshot([row(1)]),{}, {})
        return dict(status='success',report=report,stages=[],**changes)

    def test_all_four_partial_runs_continue_and_keep_denominators(self):
        calls=[]
        def run(case):
            calls.append(case)
            return self.result(case_number=case)
        results=gate.run_selected_cases(list(range(4)),run)
        self.assertEqual(calls,list(range(4)))
        self.assertEqual(len(results),4)
        self.assertTrue(all(r['overall_verdict']=='部分未完成' and r['gate_stop_reason'] is None for r in results))
        self.assertTrue(all(r['automatic_conclusions']['expected_pairs']==3 for r in results))
        self.assertTrue(all(r['automatic_conclusions']['automatic_model_rate']==0 for r in results))

    def test_protocol_transport_and_identity_stop_subsequent_runs(self):
        for code in ('narrative_attempt_outcome_unknown','packet_attempt_outcome_unknown','narrative_invalid_json',
                     'packet_invalid_json','packet_answer_shape_invalid','packet_unexpected_tools','packet_transport_or_processing_failed'):
            calls=[]
            def run(case):
                calls.append(case)
                result=self.result()
                result['stages']=[dict(error_code=code)]
                return result
            self.assertEqual(len(gate.run_selected_cases(list(range(4)),run)),1)
            self.assertEqual(calls,[0])
        invalid=self.result()
        invalid['report']['completion']['expected_pairs']=99
        self.assertEqual(gate.gate_stop_reason(invalid),'gate_report_protocol_invalid')
        failed=self.result();failed['status']='failed'
        self.assertEqual(gate.gate_stop_reason(failed),'gate_run_failed')
        for shape in ({},None,[],'invalid'):
            malformed=self.result();malformed['report']=shape
            results=gate.run_selected_cases([0,1],lambda _:deepcopy(malformed))
            self.assertEqual(len(results),1)
            self.assertEqual(results[0]['gate_stop_reason'],'gate_report_protocol_invalid')

    def test_segment_capacity_loss_and_time_limit_are_legal_partial_results(self):
        for code in ('narrative_output_truncated','narrative_atomic_range_capacity_blocked','material_preparation_incomplete'):
            result=self.result();result['stages']=[dict(error_code=code)]
            self.assertIsNone(gate.gate_stop_reason(result))
        for reason in ('time_cap','total_token_cap','cancelled'):
            report,_=layered.report(snapshot([row(1)]),{}, {},metadata=dict(stop_reason=reason))
            result=self.result();result['report']=report
            self.assertIsNone(gate.gate_stop_reason(result))
        report,_=layered.report(snapshot([row(1)]),{}, {},metadata=dict(stop_reason='packet_auth_rejected'))
        result=self.result();result['report']=report
        self.assertEqual(gate.gate_stop_reason(result),'packet_auth_rejected')

    def test_automatic_rates_distinguish_model_eligibility_from_total_pairs(self):
        metrics=gate.automatic_metrics(dict(expected_pairs=4,host_pairs=3,automatic_pairs=1,model_pairs=1,clinical_manual_pairs=0))
        self.assertEqual(metrics['automatic_model_rate'],1)
        self.assertEqual(metrics['automatic_total_rate'],1)
        metrics=gate.automatic_metrics(dict(expected_pairs=4,host_pairs=3,automatic_pairs=0,model_pairs=0,clinical_manual_pairs=0))
        self.assertEqual(metrics['automatic_model_rate'],0)
        self.assertEqual(metrics['automatic_total_rate'],0.75)

    def test_failed_preflight_cannot_report_forecast_as_real_preparation(self):
        failed=self.result()
        failed['status']='failed'
        failed['report'].update(gate_mode='B2C_PREFLIGHT_ONLY',
            preparation_coverage=dict(narrative=dict(counts=dict(proposed=28),complete=False)))
        result=gate.run_selected_cases([0],lambda _:deepcopy(failed))[0]
        self.assertEqual(result['gate_stop_reason'],'gate_run_failed')
        self.assertTrue(result['stale_preflight_report_suppressed'])
        self.assertIsNone(result['preparation_coverage'])
        self.assertIsNone(result['completion'])
        self.assertIsNone(result['automatic_conclusions'])
        failed['status']='success'
        self.assertEqual(gate.gate_stop_reason(failed),'gate_preflight_only_report')
