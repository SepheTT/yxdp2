"""L7 local repair and evidence boundary regressions; synthetic material only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock, patch
from app.services import patient_record_result_contract as gate
from app.services.material_blocks.assembly import DeliverySet
from tests.unit import test_patient_record_material_blocks as fixtures


class LocalReviewTests(unittest.TestCase):
    def setUp(self):
        self.runtime = fixtures.RuntimeTests()
        self.runtime.setUp()
        self.addCleanup(self.runtime.doCleanups)
        self.runtime.meta['skill_config_json']['material_plan']['medication_kb_lookup'] = True
        self.draft = deepcopy(self.runtime.draft)
        self.draft['facts'] = [dict(fact_id='m_m1')]
        self.draft['ledger'] = [dict(entry_id='m1', dimensions=dict(
            route=dict(verdict='checked', reason='途径已检查'), dose=dict(verdict='checked', reason='剂量已检查')))]
        self.basis = self.runtime.registry.mint(document_id='kb', document_name='指南', chunk_id='chunk',
            page_no=1, parse_run_id='kp', projection_id='proj', excerpt='应核对用药', runtime_owner='tool_runtime',
            usage='citation', origin_run_id='run', channel='search_skill_kb')
        dispatch = self.runtime.dispatch
        self.runtime.dispatch = lambda name, args: dict(ok=True, results=[dict(source_ref=self.basis.source_ref,
            content=self.basis.excerpt)]) if name == 'search_skill_kb' else dispatch(name, args)

    def issue(self, ids=None, basis=True):
        return dict(problem='请核对 {fact:m_m1}', trigger='{fact:m_m1}', reasoning='参考实际交付依据',
            recommendation='请药师审核', fact_ids=['m_m1'] if ids is None else ids,
            basis_refs=[dict(source_ref=self.basis.source_ref)] if basis else [])

    def run_draft(self, draft=None):
        model = Mock(return_value=self.runtime.response(self.draft if draft is None else draft))
        result, steps = self.runtime.run_agent(model)
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(model.call_count, 1)
        return result, steps

    def test_format_errors_are_host_repairs_and_good_issue_survives(self):
        self.draft['issues'] = self.issue()
        self.draft['issues'].update(issue_id='Issue 77', trigger='{ fact : m_m1 }', extra='ignored')
        self.draft['extra'] = 'ignored'
        self.draft.pop('gaps')
        self.draft['ledger'][0]['dimensions']['route'].pop('reason')
        result, steps = self.run_draft({'report': self.draft})
        self.assertEqual(len(result['output_object']['issues']), 1)
        self.assertEqual(result['output_object']['issues'][0]['issue_id'], 'I1')
        self.assertTrue(result['audit']['repairs'])
        self.assertTrue(next(s for s in steps if s['step'] == 'material_draft_check')['repairs'])

    def test_explicit_notes_survive_local_review_and_do_not_become_issues(self):
        self.draft['facts'] = []  # A note-only citation must bind an exact delivered fact.
        self.draft['issues'] = [self.issue()]
        self.draft['issues'][0]['problem'] = '有指征却漏用，应给予治疗'
        self.draft['notes'] = [dict(text='体重缺失，剂量无法核对', fact_ids=['m_m1']),
            dict(text='部分材料未交付', fact_ids=['missing'])]
        result, _ = self.run_draft()
        report = result['output_object']
        self.assertEqual(len(report['issues']), 1)
        self.assertEqual(report['issues'][0]['problem'], '有指征却漏用，应给予治疗')
        self.assertEqual(len(report['summary_notes']), 2)
        self.assertEqual(report['summary_notes'][0]['record_evidence_status'], 'verified')
        self.assertEqual(report['summary_notes'][1]['unverified_fact_ids'], ['missing'])
        self.assertIn('体重缺失，剂量无法核对', result['output'])

    def test_note_only_fact_binding_and_invalid_note_are_local(self):
        self.draft.update(facts=[], issues=[], notes=[dict(text='范围说明', fact_ids=['m_m1']), {'text': ''}])
        result, _ = self.run_draft()
        report = result['output_object']
        self.assertEqual(len(report['summary_notes']), 1)
        self.assertEqual(report['summary_notes'][0]['record_evidence_status'], 'verified')
        self.assertIn('m_m1', {f['fact_id'] for f in report['facts']})
        self.assertEqual(len(result['audit']['note_rejections']), 1)

    def test_null_notes_are_normalized_without_crashing_pre_review_binding(self):
        self.draft.update(issues=[self.issue()], notes=None)
        result, _ = self.run_draft()
        self.assertEqual(len(result['output_object']['issues']), 1)
        self.assertEqual(result['output_object']['summary_notes'], [])

    def test_wrong_ref_and_offsets_relocate_by_delivered_fact_id(self):
        for claim in (dict(source_ref='wrong'), dict(source_ref='record', subrange=dict(start=999, end=1000))):
            with self.subTest(claim=claim):
                draft = deepcopy(self.draft)
                draft['facts'] = [dict(fact_id='m_m1', dimension='medication', record_refs=[claim])]
                draft['issues'] = [self.issue()]
                r, _ = self.run_draft(draft)
                self.assertEqual(r['output_object']['facts'][0]['record_refs'][0]['source_ref'], 'record')
                self.assertEqual(len(r['output_object']['issues']), 1)
                self.assertIn('relocated_in_delivered_record', [x['action'] for x in r['audit']['repairs']])

    def test_wrong_ref_can_be_found_by_normalized_quote_without_known_fact_id(self):
        self.draft['facts'] = [dict(fact_id='new', dimension='medication',
            assertion=self.runtime.source['excerpt'].replace('阿司匹林', '阿司\n匹林'),
            record_refs=[dict(source_ref='wrong')])]
        self.draft['issues'] = [dict(**self.issue(),)]
        self.draft['issues'][0].update(fact_ids=['new'], problem='请核对 {fact:new}', trigger='{fact:new}')
        r, _ = self.run_draft()
        self.assertEqual(len(r['output_object']['issues']), 1)
        self.assertEqual(r['output_object']['facts'][0]['assertion'], self.runtime.source['excerpt'])

    def test_unlocatable_issue_only_removes_that_issue_and_remaps_ledger(self):
        self.draft['issues'] = [self.issue(['unknown']), self.issue()]
        self.draft['ledger'][0]['dimensions'].update(dose=dict(verdict='issue:I1', reason='可疑剂量'),
            route=dict(verdict='issue:I2', reason='可疑途径'))
        r, _ = self.run_draft()
        self.assertEqual(len(r['output_object']['issues']), 1)
        self.assertEqual(r['output_object']['ledger'][0]['dimensions']['dose']['verdict'], 'not_checked')
        self.assertEqual(r['output_object']['ledger'][0]['dimensions']['route']['verdict'], 'issue:I1')
        self.assertEqual(r['output_object']['analysis_completion'], 'partial')
        self.assertEqual(r['output_object']['removed_issue_count'], 1)
        self.assertIn('issue_fact_not_verified', [x['reason'] for x in r['audit']['local_rejections']])

    def test_invalid_enum_or_reason_only_affects_its_dimension(self):
        self.draft['ledger'][0]['dimensions']['dose']['verdict'] = 'invalid'
        r, _ = self.run_draft()
        dims = r['output_object']['ledger'][0]['dimensions']
        self.assertEqual(dims['dose']['verdict'], 'not_checked')
        self.assertEqual(dims['route']['verdict'], 'checked')

    def test_missing_or_unserved_basis_retains_clinical_issue_with_warning(self):
        for ref in ([], [dict(source_ref='unknown')]):
            draft = deepcopy(self.draft)
            issue = self.issue(); issue['basis_refs'] = ref
            draft['issues'] = [issue]
            r, _ = self.run_draft(draft)
            self.assertEqual(len(r['output_object']['issues']), 1)
            self.assertEqual(r['output_object']['issues'][0]['basis_status'], 'not_found' if not ref else 'unverified')
            self.assertIn('依据未核实，需药师确认', r['output'])
            self.assertNotIn('issue_basis_required', str(r['audit']))
            self.assertEqual(r['output_object']['ledger'][0]['dimensions']['route']['verdict'], 'checked')

    def test_no_fuzzy_guess_for_changed_number_unit_or_negation(self):
        for asserted in ('使用阿司匹林；剂量待核对。', '阿司匹林999mg', '氯吡格雷'):
            draft = deepcopy(self.draft)
            draft['facts'] = [dict(fact_id='foreign', dimension='medication', assertion=asserted,
                record_refs=[dict(source_ref='wrong')])]
            draft['issues'] = [self.issue(['foreign'])]
            r, _ = self.run_draft(draft)
            self.assertEqual(r['output_object']['issues'], [])
            self.assertNotIn('foreign', [f['fact_id'] for f in r['output_object']['facts']])
            self.assertNotIn('foreign', [f['fact_id'] for f in r['output_object']['facts']])
            if asserted != '使用阿司匹林；剂量待核对。':
                self.assertNotIn(asserted, r['output'])

    def test_untransmitted_source_cannot_be_relocated(self):
        d = DeliverySet(self.runtime.context)
        d.facts['m_m1'] = dict(fact_id='m_m1', dimension='medication', record_refs=[dict(source_ref='record')])
        result = gate.validate_report(None, 'run', self.draft, self.runtime.registry, model_delivery=d, local_review=True)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['facts'], [])
        self.assertEqual(result['audit']['removed_fact_count'], 1)

    def test_scope_and_receipt_corruption_stay_rejected(self):
        draft = deepcopy(self.draft); draft['encounter_ref']['version_id'] = 'foreign'
        d = DeliverySet(self.runtime.context); d.receive('original', self.runtime.source)
        r = gate.validate_report(None, 'run', draft, self.runtime.registry, model_delivery=d, local_review=True)
        self.assertEqual(r['status'], 'failed')
        for change in (dict(content_hash='forged'), dict(citation_eligible=False), dict(upload_document_id='foreign')):
            source = {**self.runtime.source, **change}
            with patch.object(gate.evidence, 'lookup', return_value=source):
                draft = deepcopy(self.draft); draft['facts'] = [dict(fact_id='f1', dimension='medication', record_refs=[dict(source_ref='record')])]
                r = gate.validate_report(None, 'run', draft, self.runtime.registry, model_delivery=d, local_review=True)
                self.assertEqual(r['output_object']['facts'], [])

    def test_discharge_record_gap_uses_verified_record_without_guideline(self):
        self.runtime.source.update(excerpt='出院带药：阿司匹林。', end=len('出院带药：阿司匹林。'))
        self.runtime.source['content_hash'] = gate.evidence.digest(self.runtime.source['excerpt'])
        dispatch = self.runtime.dispatch
        def discharge(name, args):
            packet = dispatch(name, args)
            if name == 'patient_record_medication_list':
                packet['items'][0].update(source_role='discharge_medication', order_type='discharge', dose=None, frequency=None)
            return packet
        self.runtime.dispatch = discharge
        issue = self.issue(basis=False); issue['problem'] = '出院带药用法用量记录缺失'
        self.draft['issues'] = [issue]
        r, _ = self.run_draft()
        self.assertEqual(len(r['output_object']['issues']), 1)
        self.assertEqual(r['output_object']['issues'][0]['basis_status'], 'not_found')

    def test_extra_bad_ref_does_not_discard_fact_located_in_good_ref(self):
        self.draft['facts'] = [dict(fact_id='new', dimension='medication', record_refs=[
            dict(source_ref='record'), dict(source_ref='unavailable')])]
        issue = self.issue(['new']); issue.update(problem='请核对 {fact:new}', trigger='{fact:new}')
        self.draft['issues'] = [issue]
        r, _ = self.run_draft()
        self.assertEqual(len(r['output_object']['issues']), 1)
        self.assertEqual(len(r['output_object']['facts'][0]['record_refs']), 1)

    def test_prose_and_duplicate_field_are_repaired_without_selecting_conflicting_verdict(self):
        content = json.dumps(self.draft, ensure_ascii=False).replace('"verdict": "checked"',
            '"verdict": "checked", "verdict": "invalid"', 1)
        model = Mock(return_value=dict(content='以下为报告：'+content+'\n以上。'))
        r, _ = self.runtime.run_agent(model)
        self.assertEqual(r['status'], 'success')
        self.assertEqual(model.call_count, 1)
        self.assertEqual(r['output_object']['ledger'][0]['dimensions']['route']['verdict'], 'not_checked')
        self.assertEqual(r['output_object']['ledger'][0]['dimensions']['dose']['verdict'], 'checked')

    def test_fact_label_punctuation_is_repaired_without_changing_source(self):
        self.draft['facts'] = [dict(fact_id='fact 1!', dimension='bad_dimension', record_refs=[dict(source_ref='record')])]
        issue = self.issue(['fact 1!']); issue.update(problem='请核对 {fact:fact 1!}', trigger='{fact:fact 1!}')
        self.draft['issues'] = [issue]
        r, _ = self.run_draft()
        self.assertEqual(len(r['output_object']['issues']), 1)
        fact = next(f for f in r['output_object']['facts'] if f['fact_id'].startswith('l7_fact_'))
        self.assertEqual(fact['record_refs'][0]['source_ref'], 'record')
        self.assertEqual(r['output_object']['issues'][0]['fact_ids'], [fact['fact_id']])

    def test_prose_scanner_is_advisory_not_a_medical_judge(self):
        issue = self.issue(); issue['reasoning'] = '建议核对分析中的999mg，计算仍需药师复核。'
        self.draft['issues'] = [issue]
        r, _ = self.run_draft()
        self.assertEqual(len(r['output_object']['issues']), 1)
        self.assertEqual(r['output_object']['issues'][0]['prose_check'], 'unreferenced_mentions')
        self.assertIn('【未核实】', r['output'])
