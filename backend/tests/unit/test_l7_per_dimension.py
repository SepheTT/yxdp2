"""Synthetic L7 material replay: no patient snapshots or real model calls."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from pathlib import Path

import jsonschema
from app.services import patient_record_result_contract as gate
from app.services.material_blocks.assembly import compact_medication, model_medication
from app.services.material_blocks.compute import add_computations
from tests.unit import test_patient_record_material_blocks as runtime_fixtures


def dimensions():
    return {key: dict(verdict='checked', reason='该维度已检查，未见可疑') for key in gate.MEDICATION_CHECKS}


class PerDimensionTests(unittest.TestCase):
    def setUp(self):
        self.runtime = runtime_fixtures.RuntimeTests()
        self.runtime.setUp()
        self.addCleanup(self.runtime.doCleanups)
        self.draft = copy.deepcopy(self.runtime.draft)
        self.draft['ledger'][0]['dimensions'] = dimensions()

    def replay(self, draft=None):
        result, _ = self.runtime.run_agent(lambda *a, **kw: self.runtime.response(draft or self.draft))
        self.assertEqual(result['status'], 'success', result.get('audit'))
        return result

    def test_missing_child_dose_basis_preserves_other_checks_and_discloses_gap(self):
        self.draft['ledger'][0]['verdict'] = 'not_checked'  # Old whole-drug habit is overridden.
        self.draft['ledger'][0]['dimensions']['dose'] = dict(verdict='not_checked',
            reason='缺儿童剂量依据', basis_not_found='儿童单次及每日剂量资料')
        result = self.replay(); report = result['output_object']; row = report['ledger'][0]
        self.assertEqual(row['verdict'], 'partial_checked')
        self.assertEqual(report['analysis_completion'], 'partial')
        self.assertEqual(report['ledger_status'], 'partial')
        for key in gate.MEDICATION_CHECKS:
            self.assertEqual(row['dimensions'][key]['verdict'], 'not_checked' if key == 'dose' else 'checked')
        gaps = [g for g in report['gaps'] if g['code'] == 'basis_not_found']
        self.assertEqual([(g['entry_id'], g['dimension'], g['basis_type']) for g in gaps],
                         [('m1', 'dose', '儿童单次及每日剂量资料')])
        self.assertEqual(gaps[0]['name'], row['name'])
        self.assertIn('部分检查', result['output'])
        # The checked dimensions are counted, not expanded; the missing one is listed with its reason.
        self.assertIn(f'其余检查：已检查未见可疑 {len(gate.MEDICATION_CHECKS) - 1} 项', result['output'])
        self.assertNotIn('\n\n频次：', result['output'])  # no separate line per checked dimension
        self.assertIn('没查成；缺儿童剂量依据', result['output'])
        self.assertIn('儿童单次及每日剂量资料', result['output'])

    def test_all_checked_and_applicable_checks_complete(self):
        self.draft['ledger'][0]['dimensions']['antimicrobial'] = dict(verdict='not_applicable', reason='非抗菌药')
        report = self.replay()['output_object']
        self.assertEqual(report['ledger'][0]['verdict'], 'no_concern')
        self.assertEqual(report['analysis_completion'], 'completed')

    def test_missing_dimensions_cannot_claim_complete(self):
        self.draft['ledger'][0]['dimensions'] = {'route': dict(verdict='checked', reason='途径已查')}
        row = self.replay()['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'partial_checked')
        self.assertEqual(row['dimensions']['dose']['verdict'], 'not_checked')
        self.assertIn('未报告', row['dimensions']['dose']['reason'])

    def test_all_unchecked_or_all_exempt_do_not_manufacture_judgement(self):
        for state in ('not_checked', 'not_applicable'):
            for d in self.draft['ledger'][0]['dimensions'].values(): d['verdict'] = state
            report = self.replay()['output_object']
            self.assertEqual(report['ledger'][0]['verdict'], 'not_checked')
            self.assertEqual(report['analysis_completion'], 'not_completed')

    def test_missing_weight_is_record_gap_not_basis_gap(self):
        self.draft['ledger'][0]['dimensions']['dose'] = dict(verdict='not_checked', reason='缺体重')
        report = self.replay()['output_object']
        self.assertEqual(report['ledger'][0]['verdict'], 'partial_checked')
        self.assertFalse(any(g['code'] == 'basis_not_found' for g in report['gaps']))

    def test_multiple_basis_gaps_keep_their_drug_and_dimension(self):
        self.draft['ledger'][0]['dimensions']['dose'] = dict(verdict='not_checked', reason='缺依据', basis_not_found='儿童剂量')
        self.draft['ledger'][0]['dimensions']['interaction'] = dict(verdict='not_checked', reason='缺依据', basis_not_found='配伍资料')
        report = self.replay()['output_object']
        gaps = [g for g in report['gaps'] if g['code'] == 'basis_not_found']
        self.assertEqual([(g['entry_id'], g['dimension'], g['basis_type']) for g in gaps],
                         [('m1', 'dose', '儿童剂量'), ('m1', 'interaction', '配伍资料')])
        self.assertEqual(report['ledger'][0]['dimensions']['route']['verdict'], 'checked')

    def test_partial_checked_without_dimensions_is_rejected_as_coverage(self):
        self.draft['ledger'][0].pop('dimensions')
        self.draft['ledger'][0]['verdict'] = 'partial_checked'
        report = self.replay()['output_object']
        self.assertEqual(report['ledger'][0]['verdict'], 'not_checked')
        self.assertEqual(report['analysis_completion'], 'not_completed')

    def issue_draft(self):
        self.draft['issues'] = copy.deepcopy(runtime_fixtures.contract.fixture()[3]['issues'])
        basis = self.runtime.registry.mint(document_id='synthetic-kb', document_name='合成依据', chunk_id='chunk',
            page_no=1, parse_run_id='kp', projection_id='proj', excerpt='应核对用药', runtime_owner='tool_runtime',
            usage='citation', origin_run_id='run', channel='search_skill_kb')
        self.draft['issues'][0].update(basis_refs=[{'source_ref': basis.source_ref}],
                                     reasoning='参考 {basis:' + basis.source_ref + '}')
        self.draft['ledger'][0]['dimensions']['frequency'] = dict(verdict='issue:I1', reason='见问题 I1')
        self.draft['ledger'][0]['dimensions']['dose'] = dict(verdict='not_checked', reason='缺儿童剂量依据',
                                                          basis_not_found='儿童剂量资料')
        return self.draft

    def test_issue_priority_retains_unchecked_dimensions_and_existing_gate(self):
        draft = self.issue_draft()
        # Host KB receipt must actually be served to the fake model.
        basis = self.runtime.registry.get(draft['issues'][0]['basis_refs'][0]['source_ref'])
        dispatch = self.runtime.dispatch
        self.runtime.dispatch = lambda name, args: ({'ok': True, 'results': [
            {'source_ref': basis.source_ref, 'content': basis.excerpt}]} if name == 'search_skill_kb' else dispatch(name, args))
        responses = iter([{'content': json.dumps({'kb_queries': ['频次依据']})}, self.runtime.response(draft)])
        result, _ = self.runtime.run_agent(lambda *a, **kw: next(responses))
        self.assertEqual(result['status'], 'success')
        report = result['output_object']
        self.assertEqual(report['ledger'][0]['verdict'], 'issue:I1')
        self.assertEqual(report['analysis_completion'], 'partial')
        self.assertEqual(report['issues'][0]['basis_status'], 'source_verified')

    def test_unserved_basis_issue_is_removed_only_from_affected_dimension(self):
        report = self.replay(self.issue_draft())['output_object']
        row = report['ledger'][0]
        self.assertEqual(report['issues'], [])
        self.assertEqual(row['verdict'], 'partial_checked')
        self.assertEqual(row['dimensions']['frequency']['verdict'], 'not_checked')
        self.assertEqual(row['dimensions']['route']['verdict'], 'checked')
        self.assertEqual(report['removed_issue_count'], 1)

    def test_invalid_issue_reference_or_basis_gap_cannot_claim_checked(self):
        for change in (dict(verdict='issue:I9', reason='问题'),
                       dict(verdict='checked', reason='已查', basis_not_found='缺依据')):
            self.draft['ledger'][0]['dimensions']['dose'] = change
            report = self.replay()['output_object']
            self.assertEqual(report['ledger'][0]['verdict'], 'not_checked')
            self.assertNotIn('dimensions', report['ledger'][0])

    def test_035_ledger_stays_readable_without_inventing_dimensions(self):
        result = self.replay(self.runtime.draft)
        self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'no_concern')
        self.assertNotIn('dimensions', result['output_object']['ledger'][0])
        self.assertEqual(result['output_object']['analysis_completion'], 'completed')

    def test_model_schema_and_package_schema_allow_new_and_old_results(self):
        root = Path(__file__).resolve().parents[3] / 'tasks/patient-record-platform/skills/inpatient-medication-review'
        for schema in (gate.report_json_schema(), json.loads((root / 'references/output_contract.schema.json').read_text())):
            jsonschema.validate(self.draft, schema)
            jsonschema.validate(self.runtime.draft, schema)
            self.draft['ledger'][0]['dimensions']['dose'] = dict(verdict='not_checked', reason='缺儿童依据',
                                                              basis_not_found='儿童剂量资料')
            self.draft['ledger'][0]['verdict'] = 'partial_checked'
            jsonschema.validate(self.draft, schema)


class VocabularyProjectionTests(unittest.TestCase):
    def test_unknown_and_ambiguous_remain_host_only_and_daily_math_refuses(self):
        for status in ('unknown', 'ambiguous', 'broader_only'):
            row = dict(entry_id='m1', name='合成药', dose='20', unit='mg', route='旧标准途径', frequency='bid',
                route_raw='静脉滴注', frequency_raw='每日两次', terminology_ref={'mode': 'pinned'},
                terminology={key: dict(status=status, raw_text=raw, timing={'kind': 'interval', 'count': '2'},
                                       concept_id='bid') for key, raw in [('route', '静脉滴注'), ('frequency', '每日两次')]})
            materials = [dict(block_id='record.medications', items=[row]),
                         dict(block_id='record.basics', items=[dict(fields=dict(name='体重', value='20 kg'))])]
            add_computations(materials)
            self.assertIn('dose_per_kg', row['computed'])
            self.assertNotIn('daily_per_kg', row['computed'])
            projected = model_medication(row)
            self.assertNotIn('terminology', projected)
            self.assertEqual(projected['route'], '静脉滴注')
            self.assertEqual(projected['frequency'], '每日两次')
            self.assertIn('词库状态不代表病历缺失', projected['system_normalization']['route'])
            self.assertEqual(compact_medication(projected)['system_normalization'], projected['system_normalization'])
            self.assertEqual(model_medication(projected), projected)
            self.assertEqual(row['terminology']['route']['status'], status)

    def test_unknown_route_material_replay_can_check_other_dimensions(self):
        runtime = runtime_fixtures.RuntimeTests(); runtime.setUp(); self.addCleanup(runtime.doCleanups)
        dispatch = runtime.dispatch
        def vocabulary_dispatch(name, args):
            result = dispatch(name, args)
            if name == 'patient_record_medication_list':
                result['items'][0].update(route_raw='静脉滴注', frequency_raw='每日两次',
                    terminology_ref={'mode': 'pinned'}, terminology={key: dict(status='unknown', raw_text=raw)
                        for key, raw in [('route', '静脉滴注'), ('frequency', '每日两次')]})
            return result
        runtime.dispatch = vocabulary_dispatch
        draft = copy.deepcopy(runtime.draft); draft['ledger'][0]['dimensions'] = dimensions()
        draft['ledger'][0]['dimensions']['dose'] = dict(verdict='not_checked', reason='缺儿童剂量依据', basis_not_found='儿童剂量')
        def model(*args, **kwargs):
            messages = json.dumps(kwargs.get('messages', args), ensure_ascii=False)
            self.assertIn('系统标准化：未收录该写法', messages)
            self.assertIn('静脉滴注', messages)
            self.assertNotIn('"status": "unknown"', messages)
            return runtime.response(draft)
        result, _ = runtime.run_agent(model)
        self.assertEqual(result['status'], 'success')
        row = result['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'partial_checked')
        self.assertEqual(row['dimensions']['route']['verdict'], 'checked')
        self.assertEqual(row['dimensions']['frequency']['verdict'], 'checked')
