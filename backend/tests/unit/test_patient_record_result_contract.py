"""S3 report gate: mixed receipts and deterministic negative contracts."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.services import patient_record_result_contract as gate, patient_record_qa_evidence as evidence
from app.services.knowledge_source_projection_service import HostReceiptRegistry


def fixture(run_id='run'):
    context = dict(general_run_id=run_id, user_id='owner', qa_run_id='qa', encounter_id='e', version_id='v',
                   parse_run_id='p', document_id='d')
    text = '未使用阿司匹林；剂量待核对。'
    source = dict(source_ref='record', **context, returned_to='owner', returned=True, citation_eligible=True,
        upload_document_id='d', start=0, end=len(text), excerpt=text, content_hash=evidence.digest(text),
        page_no=1, original_page_url='/page/1', quality='needs_review', scan_origin=True,
        recognition='low_confidence', page_handwriting_signal=True)
    registry = HostReceiptRegistry(request_id=run_id, run_id=run_id, scope='skill_kb')
    basis = registry.mint(document_id='kb', document_name='指南', chunk_id='chunk', page_no=2,
        parse_run_id='kp', projection_id='proj', excerpt='应核对用药', runtime_owner='tool_runtime',
        usage='citation', origin_run_id=run_id, channel='search_skill_kb')
    report = {'encounter_ref': {'encounter_id': 'e', 'version_id': 'v'}, 'facts': [
        {'fact_id': 'f1', 'dimension': 'medication', 'raw_fields': {'name': '阿司匹林'},
         'assertion': text, 'record_refs': [{'source_ref': 'record', 'excerpt': text}]}],
        'issues': [{'problem': '请核对 {fact:f1}', 'trigger': '{fact:f1}',
            'reasoning': '参考 {basis:' + basis.source_ref + '}', 'recommendation': '请药师审核',
            'fact_ids': ['f1'], 'basis_refs': [{'source_ref': basis.source_ref}]}], 'gaps': []}
    return context, source, registry, report


class PatientRecordResultContracts(unittest.TestCase):
    def setUp(self):
        self.context, self.source, self.registry, self.report = fixture()
        patches = [patch.object(gate.contexts, 'start_run_context', return_value=(self.context, {}, {})),
            patch.object(gate.contexts, 'receipt_context', return_value=(self.context, {}, {})),
            patch.object(gate.evidence, 'lookup', side_effect=lambda *a: self.source)]
        for p in patches: p.start(); self.addCleanup(p.stop)

    def validate(self, report=None, registry=True, deliveries=()):
        return gate.validate_report(None, 'run', json.dumps(self.report if report is None else report),
                                    self.registry if registry else None, medication_deliveries=deliveries)

    def test_mixed_receipts_negative_and_annotations_preserved(self):
        result = self.validate()
        self.assertEqual(result['status'], 'success')
        saved = result['output_object']
        self.assertEqual(saved['record_evidence_status'], 'verified')
        self.assertEqual(saved['basis_status'], 'source_verified')
        self.assertEqual(saved['clinical_review_status'], gate.CLINICAL_STATUS)
        self.assertIn('未使用阿司匹林', result['output'])
        self.assertIn('含手写内容，请核对原页。', result['output'])
        self.assertEqual(saved['issues'][0]['basis_refs'][0]['document_id'], 'kb')
        self.assertEqual(saved['facts'][0]['record_refs'][0]['quality'], 'needs_review')
        self.assertEqual(self.report['facts'][0]['record_refs'][0], {'source_ref':'record','excerpt':self.source['excerpt']})

    def test_missing_encounter_ref_is_filled_by_host_but_a_different_one_is_rejected(self):
        # The host knows which encounter it delivered; an omitted echo must not discard a valid report.
        self.report.pop('encounter_ref')
        result = self.validate()
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(result['output_object']['encounter_ref'], {'encounter_id': 'e', 'version_id': 'v'})
        self.assertEqual(len(result['output_object']['issues']), 1)
        self.assertIn('encounter_ref_filled_by_host', result['audit']['warnings'])
        wrapped = self.validate({'report': copy.deepcopy(self.report)})
        self.assertEqual(wrapped['status'], 'success', wrapped['audit'])
        self.assertEqual(wrapped['audit']['warnings'].count('encounter_ref_filled_by_host'), 1)
        self.report['encounter_ref'] = {'encounter_id': 'other', 'version_id': 'v'}
        rejected = self.validate()
        self.assertNotEqual(rejected['status'], 'success')
        self.assertEqual(rejected['output_object']['issues'], [])

    def test_missing_gaps_is_filled_by_host_but_missing_issues_still_rejected(self):
        # An omitted gaps array declares no model gaps; it must not discard verified facts and issues.
        self.report.pop('gaps')
        result = self.validate()
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(len(result['output_object']['issues']), 1)
        self.assertIn('gaps_filled_by_host', result['audit']['warnings'])
        self.report.pop('issues')
        rejected = self.validate()
        self.assertNotEqual(rejected['status'], 'success')

    def test_unknown_top_level_fields_are_dropped_and_rest_validated(self):
        # Medication, charge (no own dimension: other) and lab reports share one gate.
        for dimension, extras in (('medication', dict(manual_required=False, not_checked=[], no_concern=[])),
                                  ('other', dict(appeal_summary='', confidence=None)),
                                  ('lab', {'summary': {}, '结论': ''})):
            with self.subTest(dimension=dimension):
                report = copy.deepcopy(self.report)
                report['facts'][0]['dimension'] = dimension
                report.update(extras)
                result = self.validate(report)
                self.assertEqual(result['status'], 'success', result['audit'])
                self.assertEqual(len(result['output_object']['issues']), 1)
                self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
                self.assertIn('report_unknown_fields_dropped', result['audit']['warnings'])
                names = result['audit']['dropped_report_fields']
                self.assertEqual(len(names), len(extras))
                # Non-identifier keys may be patient text: logged by ordinal only.
                self.assertNotIn('结论', names)
                self.assertEqual(result['output_object']['gaps'], self.validate()['output_object']['gaps'])
                self.assertNotIn('dropped_report_fields_with_content', result['audit'])

    def test_dropped_field_with_content_becomes_visible_gap(self):
        self.report.update(manual_required=True, not_checked=['某项'])
        result = self.validate()
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(len(result['output_object']['issues']), 1)
        self.assertEqual(result['audit']['dropped_report_fields_with_content'], ['manual_required', 'not_checked'])
        gaps = [g for g in result['output_object']['gaps'] if '未识别的内容' in g.get('detail', '')]
        self.assertEqual(len(gaps), 1)
        self.assertIn('2 项', gaps[0]['detail'])
        # Field names are technical words: audit only, never on the page.
        self.assertNotIn('manual_required', result['output'])
        self.assertIn('请人工查看原始输出', result['output'])

    def test_unknown_fields_do_not_excuse_missing_or_mistyped_contract_fields(self):
        for mutate in (lambda r: r.pop('issues'), lambda r: r.pop('facts'), lambda r: r.update(issues={})):
            report = copy.deepcopy(self.report)
            mutate(report)
            report['manual_required'] = False
            with self.subTest(keys=sorted(report)):
                self.assertEqual(self.validate(report)['status'], 'failed')
        wrapped = self.validate({'report': {**copy.deepcopy(self.report), 'no_concern': []}})
        self.assertEqual(wrapped['status'], 'success', wrapped['audit'])
        self.assertIn('wrapped_output_unwrapped', wrapped['audit']['warnings'])

    def test_notes_are_visible_without_counting_as_issues_or_changing_ledger(self):
        self.report['notes'] = [dict(text='未使用目标药，无法开展专项检查'),
            dict(text='体重未记录，剂量无法核对', fact_ids=['f1'])]
        self.report['issues'][0]['problem'] = '有指征却漏用，应给予治疗'
        result = self.validate()
        self.assertEqual(result['status'], 'success', result['audit'])
        saved = result['output_object']
        self.assertEqual(len(saved['issues']), 1)
        self.assertEqual(saved['issues'][0]['problem'], '有指征却漏用，应给予治疗')
        self.assertEqual([n['text'] for n in saved['summary_notes']], [n['text'] for n in self.report['notes']])
        self.assertIn('摘要说明（待药师审核，不计问题）：体重未记录，剂量无法核对', result['output'])
        self.assertEqual(saved['summary_notes'][0]['record_evidence_status'], 'not_found')
        self.assertEqual(saved['summary_notes'][1]['record_evidence_status'], 'verified')

    def test_notes_without_facts_do_not_create_evidence_or_coverage(self):
        self.report.update(facts=[], issues=[], notes=[dict(text='缺少材料，无法检查')])
        saved = self.validate()['output_object']
        self.assertEqual(saved['record_evidence_status'], 'not_found')
        self.assertEqual(saved['issues'], [])
        self.assertEqual(saved['summary_notes'][0]['text'], '缺少材料，无法检查')

    def test_not_found_note_needs_no_fact_and_does_not_degrade_valid_evidence(self):
        self.report['notes'] = [dict(text='已查未见目标记录，需补充材料后核对', fact_ids=[])]
        self.report['gaps'] = [dict(code='record_evidence_missing', fact_ids=[])]
        result = self.validate()
        self.assertEqual(result['audit']['rejections'], [])
        self.assertEqual(result['output_object']['record_evidence_status'], 'verified')
        self.assertEqual(len(result['output_object']['facts']), 1)
        note = result['output_object']['summary_notes'][0]
        self.assertEqual(note['fact_ids'], [])
        self.assertEqual(note['record_evidence_status'], 'not_found')

    def test_unresolved_note_facts_warn_without_losing_explanation_or_issue(self):
        self.report['notes'] = [dict(text='部分材料缺失，无法检查', fact_ids=['f2', 'f3'])]
        result = self.validate()
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(result['output_object']['issues']), 1)
        note = result['output_object']['summary_notes'][0]
        self.assertEqual(note['record_evidence_status'], 'unverified')
        self.assertEqual(note['unverified_fact_ids'], ['f2', 'f3'])
        self.assertIn('引用的病历内容未核实到原文', result['output'])

    def test_invalid_note_is_rejected_locally_without_erasing_valid_issue(self):
        self.report['notes'] = [dict(text='有效说明'), dict(text=''), dict(text='说明', fact_ids=['unknown', 'unknown']), {'problem': 'wrong field'}]
        result = self.validate()
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(result['output_object']['issues']), 1)
        self.assertEqual(len(result['output_object']['summary_notes']), 1)
        self.assertEqual(len(result['audit']['note_rejections']), 3)

    def test_legacy_output_without_notes_keeps_issue_and_does_not_error(self):
        self.report['issues'][0]['problem'] = '没有目标药，无法开展检查'
        result = self.validate()
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['summary_notes'], [])
        self.assertEqual(result['output_object']['issues'][0]['problem'], '没有目标药，无法开展检查')

    def test_notes_are_in_shared_schema_and_prompt_with_omission_boundary(self):
        schema = gate.report_json_schema()
        self.assertIn('notes', schema['properties'])
        self.assertNotIn('notes', schema['required'])
        self.assertEqual(schema['properties']['notes']['items']['required'], ['text'])
        self.assertIn('有指征却漏用', schema['properties']['issues']['description'])
        self.assertIn('缺材料或依据', gate.report_prompt(self.context))

    def test_invalid_foreign_and_not_delivered(self):
        cases = [('foreign', {'general_run_id':'other'}), ('user', {'returned_to':'other'}),
                 ('qa', {'qa_run_id':'other'}), ('not-delivered', {'returned':False}),
                 ('classification', {'citation_eligible':False}), ('search', {'citation_eligible':False}),
                 ('hash', {'content_hash':'wrong'}), ('parse', {'parse_run_id':'other'}),
                 ('version', {'version_id':'other'}), ('document', {'upload_document_id':'other'})]
        for name, change in cases:
            with self.subTest(name=name):
                original = self.source; self.source = {**original, **change}
                result = self.validate(); self.source = original
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'blocked')
                self.assertNotIn('阿司匹林', result['output']); self.assertTrue(result['audit']['rejections'])
        with patch.object(gate.contexts, 'receipt_context', side_effect=HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')):
            self.assertEqual(self.validate()['status'], 'failed')

    def test_wrong_excerpt_hash_or_explicit_subrange(self):
        for change in ({'excerpt':'使用氯吡格雷'}, {'content_hash':'forged'}, {'start':0,'end':3,'excerpt':'阿司匹林'}):
            draft=copy.deepcopy(self.report); draft['facts'][0]['record_refs'][0].update(change)
            self.assertEqual(self.validate(draft)['status'], 'failed')

    def test_rejected_record_refs_are_identifiable_without_claim_text(self):
        self.report['facts'][0]['record_refs'] = [
            dict(source_ref='missing-ref-a', excerpt='synthetic private text', patient_name='private'),
            dict(source_ref='missing-ref-b')]
        with patch.object(gate.contexts, 'receipt_context',
                side_effect=HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')):
            result = self.validate()
        self.assertEqual(result['status'], 'failed')
        rejected = [r for r in result['audit']['rejections'] if r['reason'] == 'PATIENT_RECORD_SOURCE_INVALID']
        self.assertEqual(rejected, [
            dict(path='facts[0]', reason='PATIENT_RECORD_SOURCE_INVALID', source_ref='missing-ref-a'),
            dict(path='facts[0]', reason='PATIENT_RECORD_SOURCE_INVALID', source_ref='missing-ref-b')])
        self.assertNotIn('synthetic private text', json.dumps(result['audit']['rejections']))
        self.assertNotIn('patient_name', json.dumps(result['audit']['rejections']))

    def test_malformed_ref_rejection_does_not_copy_arbitrary_claim_fields(self):
        self.report['facts'][0]['record_refs'] = [dict(excerpt='private', patient_name='private')]
        result = self.validate()
        self.assertEqual(result['status'], 'failed')
        rejected = next(r for r in result['audit']['rejections'] if r['reason'] == 'invalid_record_ref')
        self.assertEqual(rejected, dict(path='facts[0]', reason='invalid_record_ref'))

    def test_literal_excerpt_and_legal_subrange(self):
        start=self.source['excerpt'].index('剂量')
        for claim in ({'source_ref':'record','excerpt':'剂量待核对。'},
                      {'source_ref':'record','start':start,'end':len(self.source['excerpt'])}):
            draft=copy.deepcopy(self.report); text=self.source['excerpt'][start:]
            draft['facts'][0].update(assertion=text, raw_fields={'status':text}, record_refs=[claim])
            result=self.validate(draft)
            self.assertEqual(result['status'],'success',result['audit'])
            self.assertEqual(result['output_object']['facts'][0]['record_refs'][0]['start'],start)

    def test_new_or_misread_fact_fields(self):
        for change in ({'assertion':'使用阿司匹林'}, {'raw_fields':{'dose':'100mg'}}):
            draft=copy.deepcopy(self.report); draft['facts'][0].update(change)
            result=self.validate(draft)
            self.assertEqual(result['status'],'success'); self.assertNotIn('100mg',result['output'])
            self.assertEqual(result['output_object']['facts'][0]['model_text_status'], 'unverified')
            self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')

    def set_fact_text(self, text, fields=None):
        self.source.update(excerpt=text, end=len(text), content_hash=evidence.digest(text))
        self.report['facts'][0].update(assertion=text, raw_fields=fields or {'name':'头孢噻肟钠'},
            record_refs=[{'source_ref':'record', 'excerpt':text}])

    def test_normal_analysis_keeps_text_and_two_sections(self):
        self.set_fact_text('头孢噻肟钠预防用药48小时，剂量2g。')
        prose='头孢噻肟钠预防用药已超过48小时，与指南推荐疗程不符'
        self.report['issues'][0]['problem']=prose
        result=self.validate(); issue=result['output_object']['issues'][0]
        self.assertEqual(result['status'],'success')
        self.assertEqual(issue['problem'],prose)
        self.assertEqual(issue['prose_check'],'matched')
        self.assertEqual(issue['record_evidence_status'],'verified')
        self.assertIn('已核实原文事实',result['output'])
        self.assertIn('模型分析（待药师审核）',result['output'])
        self.assertIn(prose,result['output'])

    def test_cited_calendar_differences_match_days_and_weeks_with_audit(self):
        self.set_fact_text('开始2026/5/20 23:59，停止20260603 00:01。', {})
        for prose in ('间隔14天', '间隔14日', '间隔2周'):
            with self.subTest(prose=prose):
                self.report['issues'][0]['problem'] = prose
                issue = self.validate()['output_object']['issues'][0]
                self.assertEqual(issue['prose_check'], 'matched')
                mention = issue['prose_mentions'][0]
                self.assertEqual(mention['matched_against'], 'computed')
                self.assertEqual(mention['calculation']['days'], 14)
                self.assertEqual(mention['calculation']['convention'], '不含首日')
                self.assertEqual({v['fact_id'] for v in mention['calculation']['inputs']}, {'f1'})
        # A course counting both its first and last day is derivable from the same dates.
        self.report['issues'][0]['problem'] = '连续用药15天'
        mention = self.validate()['output_object']['issues'][0]['prose_mentions'][0]
        self.assertEqual((mention['matched_against'], mention['calculation']['convention']), ('computed', '含首尾日'))
        for prose in ('间隔13天', '间隔16天', '间隔3周', '间隔336小时'):
            with self.subTest(prose=prose):
                self.report['issues'][0]['problem'] = prose
                self.assertEqual(self.validate()['output_object']['issues'][0]['record_evidence_status'], 'partial')

    def test_date_arithmetic_cannot_borrow_an_uncited_or_unverified_fact_or_basis(self):
        self.set_fact_text('开始2026-05-20；停止2026-06-03。')
        first, last = self.source['excerpt'].split('；')
        self.report['facts'][0].update(assertion=first, record_refs=[dict(source_ref='record', excerpt=first)])
        second = dict(fact_id='f2', dimension='course', assertion=last, raw_fields={},
            record_refs=[dict(source_ref='record', excerpt=last)])
        self.report['facts'].append(second)
        issue = self.report['issues'][0]
        issue['problem'] = '间隔14天'
        self.assertEqual(self.validate()['output_object']['issues'][0]['record_evidence_status'], 'partial')
        issue['fact_ids'].append('f2')
        self.assertEqual(self.validate()['output_object']['issues'][0]['prose_check'], 'matched')
        second['record_refs'] = []
        self.assertNotEqual(self.validate()['output_object']['issues'][0]['record_evidence_status'], 'verified')
        self.report['facts'].pop()
        issue['fact_ids'] = ['f1']
        ref = self.registry.mint(document_id='kb', document_name='合成依据', chunk_id='dates', page_no=1,
            excerpt=last, runtime_owner='tool_runtime', origin_run_id='run', channel='search_skill_kb', usage='citation')
        issue.update(basis_refs=[dict(source_ref=ref.source_ref)], reasoning='请核对')
        self.assertEqual(self.validate()['output_object']['issues'][0]['record_evidence_status'], 'partial')

    def test_calendar_arithmetic_leap_day_and_ambiguous_year(self):
        for text, prose, expected in (
            ('2024-02-28至2024-03-01', '间隔2天', 'matched'),
            # Non-leap year: 1 day apart, or 2 counting both days; never 3.
            ('2026-02-28至2026-03-01', '间隔3天', 'unreferenced_mentions'),
            ('2026-02-30至2026-03-02', '间隔2天', 'unreferenced_mentions'),
            ('5月20日至6月3日', '间隔14天', 'unreferenced_mentions'),
        ):
            with self.subTest(text=text):
                self.set_fact_text(text)
                self.report['issues'][0]['problem'] = prose
                self.assertEqual(self.validate()['output_object']['issues'][0]['prose_check'], expected)

    def test_mass_frequency_spellings_keep_source_and_require_the_same_mass(self):
        for origin in ('fact', 'basis'):
            for original in ('20mg，每日1次', '20 mg，1次/d', '20mg/次', '20毫克/日'):
                for prose in ('20 mg/d', '20mg/日', '20 mg qd', '20mg/次'):
                    with self.subTest(origin=origin, original=original, prose=prose):
                        self.set_fact_text(original if origin == 'fact' else '已核对用药')
                        issue = self.report['issues'][0]
                        issue.update(problem=prose, basis_refs=[], reasoning='请核对')
                        if origin == 'basis':
                            ref = self.registry.mint(document_id='kb', document_name='合成依据', chunk_id='dose', page_no=1,
                                excerpt=original, runtime_owner='tool_runtime', origin_run_id='run', channel='search_skill_kb', usage='citation')
                            issue['basis_refs'] = [dict(source_ref=ref.source_ref)]
                        saved = self.validate()['output_object']['issues'][0]
                        self.assertEqual(saved['prose_check'], 'matched')
                        self.assertEqual({m['matched_against'] for m in saved['prose_mentions']}, {origin})
        for original in ('20次', '20g', '120mg', '20mg/kg', '20mg/dL', '20；另有5mg'):
            with self.subTest(original=original):
                self.set_fact_text(original)
                self.report['issues'][0].update(problem='20mg/d', basis_refs=[])
                saved = self.validate()['output_object']['issues'][0]
                self.assertEqual(saved['record_evidence_status'], 'partial')
                self.assertEqual(saved['unreferenced_mentions'][0]['text'], '20mg/d')

    def test_equivalent_full_dates_keep_offsets_and_do_not_borrow_a_year(self):
        for original in ('2026-05-20', '2026/5/20', '2026年5月20日', '20260520'):
            self.set_fact_text('日期' + original)
            for spelling in ('2026-05-20', '2026/5/20', '2026年5月20日', '20260520'):
                with self.subTest(original=original, spelling=spelling):
                    prose = '请核对 {fact:f1} 日期' + spelling
                    self.report['issues'][0]['problem'] = prose
                    issue = self.validate()['output_object']['issues'][0]
                    self.assertEqual(issue['prose_check'], 'matched')
                    mention = issue['prose_mentions'][0]
                    self.assertEqual(prose[mention['start']:mention['end']], spelling)
                    self.assertEqual(mention['normalised'], '2026-05-20')
        self.set_fact_text('5月20日；编号1202605209')
        self.report['issues'][0]['problem'] = '日期20260520'
        self.assertEqual(self.validate()['output_object']['issues'][0]['record_evidence_status'], 'partial')
        self.report['issues'][0]['problem'] = '单号12345678'
        self.assertEqual(self.validate()['output_object']['issues'][0]['prose_check'], 'matched')

    def test_short_dictionary_drug_inside_a_word_is_not_a_drug_mention(self):
        self.set_fact_text('患者一般情况稳定')
        self.report['issues'][0]['problem'] = '患者可耐受'
        issue = self.validate()['output_object']['issues'][0]
        self.assertEqual(issue['prose_check'], 'matched')
        self.assertFalse(any(m['type'] == 'drug' for m in issue['prose_mentions']))
        # Same rule for any short Chinese dictionary name; no special drug/word list.
        from app.retrieval.linearrag.medical_ner import _DictionaryMatcher
        matcher = _DictionaryMatcher(['甲乙'])
        self.assertEqual(gate._mentions('甲乙丙', matcher, {'甲乙': '甲乙'}), [])
        self.assertEqual(gate._mentions('甲乙2mg', matcher, {'甲乙': '甲乙'})[0]['type'], 'drug')
        self.set_fact_text('可耐，已给药', {'name': '可耐'})
        self.report['issues'][0]['problem'] = '可耐需核对'
        self.assertEqual(self.validate()['output_object']['issues'][0]['prose_mentions'][0]['matched_against'], 'fact')
        self.report['issues'][0]['problem'] = '琥珀，需核对'
        saved = self.validate()
        self.assertEqual(saved['output_object']['issues'][0]['record_evidence_status'], 'partial')
        self.assertIn('琥珀【未核实】', saved['output'])

    def test_unreferenced_mentions_keep_text_with_original_positions(self):
        self.set_fact_text('头孢噻肟钠2g。')
        for field in gate.ISSUE_FIELDS:
            prose='建议 阿司匹林 １００ 毫克，用头孢噻肟钠3g'
            draft=copy.deepcopy(self.report); draft['issues'][0][field]=prose
            result=self.validate(draft); issue=result['output_object']['issues'][0]
            self.assertEqual(result['status'],'success')
            self.assertEqual(issue[field],prose)
            self.assertEqual(issue['prose_check'],'unreferenced_mentions')
            self.assertEqual(issue['record_evidence_status'],'partial')
            self.assertEqual(result['output_object']['record_evidence_status'],'partial')
            self.assertEqual(result['output_object']['unreferenced_issue_count'],1)
            self.assertEqual({m['type'] for m in issue['unreferenced_mentions']},{'drug','quantity'})
            for mention in issue['unreferenced_mentions']:
                self.assertEqual(mention['field'],field)
                self.assertEqual(prose[mention['start']:mention['end']],mention['text'])
            self.assertIn('阿司匹林【未核实】',result['output'])
            self.assertIn('１００ 毫克【未核实】',result['output'])

    def test_report_gate_accepts_observed_exclusion_and_retains_other_gaps(self):
        from app.services.material_blocks.assembly import DeliverySet
        delivery = DeliverySet(self.context)
        delivery.receive('patient_record_read_original', self.source)
        payload = dict(ok=True, status='complete', **{k:self.context[k] for k in
            ('general_run_id','encounter_id','version_id','parse_run_id')}, items=[], total=0, has_more=False,
            search_scope=dict(kind='whole_record'))
        delivery.search_mentions.returned('patient_record_search', payload, dict(keywords=['华法林']))
        delivery.search_mentions.sent(payload)
        issue = self.report['issues'][0]
        issue['reasoning'] = '病历中未见华法林。'
        result = gate.validate_report(None, 'run', self.report, self.registry, model_delivery=delivery)
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'verified')
        issue['reasoning'] += '患者使用华法林。'
        result = gate.validate_report(None, 'run', self.report, self.registry, model_delivery=delivery)
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'partial')
        self.assertEqual([m['text'] for m in result['output_object']['issues'][0]['unreferenced_mentions']], ['华法林'])

    def test_guideline_numbers_are_basis_mentions_only(self):
        basis=self.registry.mint(document_id='kb',document_name='指南',chunk_id='limit',page_no=3,
            excerpt='预防用药不超过24小时，发布日期2026-10-01。',runtime_owner='tool_runtime',
            origin_run_id='run',channel='search_skill_kb',usage='citation')
        issue=self.report['issues'][0]
        issue.update(reasoning='指南推荐24小时，发布于2026-10-01',basis_refs=[{'source_ref':basis.source_ref}])
        result=self.validate(); saved=result['output_object']['issues'][0]
        self.assertEqual(saved['prose_check'],'matched')
        self.assertEqual({m['matched_against'] for m in saved['prose_mentions']},{'basis'})
        self.assertNotIn('24小时',result['output_object']['facts'][0]['assertion'])
        issue['basis_refs']=[]
        self.assertEqual(self.validate()['output_object']['issues'][0]['prose_check'],'unreferenced_mentions')

    def test_normalisation_without_conversion_or_numeric_substrings(self):
        self.set_fact_text('阿司匹林100mg，2g，48h，肌酐3.7mg/dL，2026-10-01 08:30。', {'name':'阿司匹林'})
        for prose in ('ＡＳＰＩＲＩＮ １００ 毫克，２ 克，48小时，3.7毫克/分升，2026-10-01 08:30',):
            self.report['issues'][0]['problem']=prose
            self.assertEqual(self.validate()['output_object']['issues'][0]['prose_check'],'matched')
        for prose in ('阿司匹林0.1g','阿司匹林2000mg','用药2天','阿司匹林10mg','肌酐3mg/dL',
                      '2026-10-02 08:31','阿司匹林100mg/kg','阿司匹林1000mg', '阿司匹林100.0mg'):
            with self.subTest(prose=prose):
                self.report['issues'][0]['problem']=prose
                self.assertEqual(self.validate()['output_object']['issues'][0]['prose_check'],'unreferenced_mentions')

    def test_report_local_drug_names_and_reference_scope(self):
        self.set_fact_text('合成测试药甲2mg。', {'drug_name':'合成测试药甲'})
        self.report['issues'][0]['problem']='合成测试药甲2mg需审核'
        self.assertEqual(self.validate()['output_object']['issues'][0]['prose_check'],'matched')
        other=copy.deepcopy(self.report['facts'][0]); other['fact_id']='f2'
        other['raw_fields']={'drug_name':'合成测试药乙'}
        self.set_fact_text('合成测试药甲2mg；合成测试药乙3mg。', {'drug_name':'合成测试药甲'})
        other.update(assertion=self.source['excerpt'],record_refs=copy.deepcopy(self.report['facts'][0]['record_refs']))
        self.report['facts'].append(other)
        self.report['facts'][0].update(assertion='合成测试药甲2mg。',
            record_refs=[{'source_ref':'record','excerpt':'合成测试药甲2mg'}])
        # Keep the first fact literal in its own returned subrange.
        self.report['facts'][0]['assertion']='合成测试药甲2mg'
        self.report['issues'][0]['problem']='合成测试药乙3mg需审核'
        issue=self.validate()['output_object']['issues'][0]
        self.assertEqual(issue['prose_check'],'unreferenced_mentions')
        self.assertEqual({m['text'] for m in issue['unreferenced_mentions']},{'合成测试药乙','3mg'})

    def test_a_drug_name_spelled_out_in_the_record_is_the_patient_s(self):
        # The dictionary reads the record's 地塞米松磷酸钠 / 甲泼尼龙琥珀酸钠 as other names than the
        # prose's 地塞米松 / 琥珀; the record still spells them out, so they are not unreferenced.
        self.set_fact_text('地塞米松磷酸钠注射液 5mg，瘤体内注射；注射用甲泼尼龙琥珀酸钠 8mg，静滴 qd。')
        self.report['issues'][0]['problem'] = '术中地塞米松5mg瘤体内注射，甲泼尼龙琥珀酸钠8mg未注明停药时间'
        issue = self.validate()['output_object']['issues'][0]
        self.assertEqual((issue['prose_check'], issue['unreferenced_mentions']), ('matched', []))
        self.report['issues'][0]['problem'] = '术中地塞米松5mg，另用氢化可的松'
        issue = self.validate()['output_object']['issues'][0]
        self.assertEqual([m['text'] for m in issue['unreferenced_mentions']], ['氢化可的松'])

    def test_a_dose_followed_by_a_route_or_frequency_is_still_a_dose(self):
        # Spaces are removed before reading quantities; '8mg iv' must not become an unreadable '8mgiv'.
        self.set_fact_text('地塞米松 8mg iv；奥美拉唑 20mg bid；阿司匹林1片qd。', {'name': '地塞米松'})
        self.report['issues'][0]['problem'] = '地塞米松8mg静推，奥美拉唑 20mg bid，阿司匹林1片'
        issue = self.validate()['output_object']['issues'][0]
        self.assertEqual((issue['prose_check'], issue['unreferenced_mentions']), ('matched', []))
        self.assertTrue({'8mg', '20mg', '1片'} <= {m['normalised'] for m in issue['prose_mentions']})
        self.report['issues'][0]['problem'] = '地塞米松 10mg iv'
        issue = self.validate()['output_object']['issues'][0]
        self.assertEqual([m['text'] for m in issue['unreferenced_mentions']], ['10mg'])
        # Without a space a Latin unit still may not run on into a longer word.
        self.report['issues'][0]['problem'] = '观察2hours'
        self.assertEqual(self.validate()['output_object']['issues'][0]['prose_mentions'], [])

    def test_structural_errors_still_block(self):
        for prose in ('{fact:missing}', '{fact:f1', '{fact: f1}', '{basis:}', '{basis:missing}', '{unknown:f1}'):
            draft=copy.deepcopy(self.report); draft['issues'][0]['problem']=prose
            result=self.validate(draft)
            self.assertEqual(result['status'],'failed')
            self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'],'blocked')
            self.assertEqual(result['output_object']['issues'][0]['problem'],'')
        draft=copy.deepcopy(self.report); draft['issues'][0]['fact_ids']=['missing']
        self.assertEqual(self.validate(draft)['status'],'failed')

    def test_model_gaps_are_normalised_without_report_rejection(self):
        cases = [
            ({'code': 'basis_not_found', 'fact_ids': ['f1'], 'detail': '模型说明'},
             {'code': 'basis_not_found', 'fact_ids': ['f1'], 'detail': '模型说明',
              'detail_origin': 'model', 'citation_eligible': False}),
            ({'code': '患者肌酐999', 'fact_ids': []}, {'code': 'coverage_incomplete', 'fact_ids': []}),
            ('recognition_uncertain', {'code': 'recognition_uncertain', 'fact_ids': []}),
            ('unknown', {'code': 'coverage_incomplete', 'fact_ids': []}),
            ({'code': 'record_evidence_missing', 'fact_ids': ['missing', 'f1']},
             {'code': 'record_evidence_missing', 'fact_ids': ['f1']}),
            ({'fact_ids': ['f1']}, {'code': 'coverage_incomplete', 'fact_ids': ['f1']}),
            ({'code': None, 'fact_ids': []}, {'code': 'coverage_incomplete', 'fact_ids': []}),
            ({'code': [], 'fact_ids': []}, {'code': 'coverage_incomplete', 'fact_ids': []}),
            ({'code': 'basis_not_found'}, {'code': 'basis_not_found', 'fact_ids': []}),
            ({'code': 'basis_not_found', 'fact_ids': ['f1', 'f1', '', None, 1, {}, []]},
             {'code': 'basis_not_found', 'fact_ids': ['f1']}),
            *[({'code': 'coverage_incomplete', 'fact_ids': value},
               {'code': 'coverage_incomplete', 'fact_ids': []}) for value in (None, 'f1', 1, {})],
            *[(value, None) for value in (1, None, [], True)],
        ]
        for gap, expected in cases:
            with self.subTest(gap=gap):
                draft = copy.deepcopy(self.report); draft['gaps'] = [gap]
                result = self.validate(draft)
                self.assertEqual(result['status'], 'success', result['audit'])
                model_gaps = [g for g in result['output_object']['gaps']
                    if 'detail' not in g or g.get('detail_origin') == 'model']
                self.assertEqual(model_gaps, [] if expected is None else [expected])
                self.assertEqual(result['audit']['gaps_normalised'], 0 if isinstance(gap, dict)
                    and gap.get('detail') == '模型说明' else 1)
                self.assertEqual(result['audit']['rejections'], [])
                self.assertEqual(result['output_object']['record_evidence_status'], 'verified')
                self.assertEqual(draft['gaps'], [gap])
                self.assertNotIn('患者肌酐999', result['output'])

    def test_model_gap_detail_is_bounded_plain_text_and_not_evidence(self):
        for raw, expected in (
            (' 缺少\n 体重 {fact:f1} {basis:any} {unknown:x} ', '缺少 体重'),
            ('缺少' + '合成文字' * 30, ('缺少' + '合成文字' * 30)[:60]),
            ('体重{fact:missing', '体重'),
            ('{fact:f1}{basis:x}', ''), ('  ', ''), (42, ''), (None, ''),
        ):
            with self.subTest(raw=raw):
                self.report['gaps'] = [dict(code='record_evidence_missing', fact_ids=['f1'], detail=raw,
                    detail_origin='host', citation_eligible=True)]
                before = copy.deepcopy(self.report)
                result = self.validate()
                self.assertEqual(result['status'], 'success')
                gap = result['output_object']['gaps'][0]
                if expected:
                    self.assertEqual(gap['detail'], expected)
                    self.assertEqual(gap['detail_origin'], 'model')
                    self.assertIs(gap['citation_eligible'], False)
                    self.assertIn('病历未记载：' + expected + '（模型说明，不可引用）', result['output'])
                else:
                    self.assertNotIn('detail', gap)
                    self.assertIn(gate.MODEL_GAP_DETAILS['record_evidence_missing'], result['output'])
                self.assertEqual(self.report, before)
        self.report['gaps'] = [dict(code='record_evidence_missing', detail='未记录999mg', fact_ids=[])]
        self.report['issues'][0]['problem'] = '剂量999mg'
        issue = self.validate()['output_object']['issues'][0]
        self.assertEqual(issue['record_evidence_status'], 'partial')
        self.assertEqual(issue['unreferenced_mentions'][0]['text'], '999mg')

    def test_gap_schema_and_both_prompts_allow_optional_non_evidence_detail(self):
        from jsonschema import Draft202012Validator
        gap_schema = gate.report_json_schema()['properties']['gaps']['items']
        validator = Draft202012Validator(gap_schema)
        self.assertFalse(list(validator.iter_errors(dict(code='record_evidence_missing', fact_ids=[]))))
        self.assertFalse(list(validator.iter_errors(dict(code='record_evidence_missing', fact_ids=[], detail='体重'))))
        for detail in ('', '字' * 61):
            self.assertTrue(list(validator.iter_errors(dict(code='record_evidence_missing', fact_ids=[], detail=detail))))
        for prompt in (gate.report_prompt(self.context), gate.general_report_prompt(self.context)):
            self.assertIn('可选detail', prompt)
            self.assertIn('不可引用，不进入事实或依据', prompt)
            self.assertNotIn('gaps 只允许 code/fact_ids，', prompt)

    def test_gap_normalisation_count_excludes_valid_and_host_gaps(self):
        self.assertEqual(self.validate()['audit']['gaps_normalised'], 0)
        valid = [{'code': code, 'fact_ids': ['f1']} for code in gate.GAP_CODES]
        draft = copy.deepcopy(self.report)
        draft['gaps'] = [*valid, 'basis_not_found', {'code': 'unknown'}, 42]
        result = self.validate(draft)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['audit']['gaps_normalised'], 3)
        self.assertEqual(result['output_object']['gaps'], [*valid,
            {'code': 'basis_not_found', 'fact_ids': []},
            {'code': 'coverage_incomplete', 'fact_ids': []},
            {'code': 'coverage_incomplete', 'fact_ids': [], 'detail': '未取用药清单'}])

    def test_other_report_shapes_remain_strict_with_malformed_gaps(self):
        for key, reason in [('facts', 'fact_shape_invalid'), ('issues', 'issue_shape_invalid'),
                            ('ledger', 'ledger_shape_invalid')]:
            with self.subTest(key=key):
                draft = copy.deepcopy(self.report); draft['gaps'] = ['basis_not_found', 42]
                draft[key] = [{}]
                result = self.validate(draft)
                self.assertEqual(result['status'], 'failed')
                self.assertIn({'path': 'report', 'reason': reason}, result['audit']['rejections'])
                self.assertEqual(result['output_object']['facts'], [])
        for key in ('facts', 'issues', 'ledger', 'gaps'):
            with self.subTest(array=key):
                draft = copy.deepcopy(self.report); draft[key] = {}
                result = self.validate(draft)
                self.assertEqual(result['status'], 'failed')
                self.assertIn({'path': 'report', 'reason': 'report_arrays_required'}, result['audit']['rejections'])

    def test_unknown_fact_dimension_keeps_cited_fact_as_other(self):
        draft = copy.deepcopy(self.report)
        draft['facts'][0]['dimension'] = 'basic_info'
        result = self.validate(draft)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['facts'][0]['dimension'], 'other')
        self.assertIn('facts[0].dimension_unknown_as_other', result['audit']['warnings'])
        self.assertEqual(len(result['output_object']['issues']), len(self.validate()['output_object']['issues']))

    def test_dates_times_lab_units_and_placeholder_offsets(self):
        text='阿司匹林100mg；2026年10月1日 08:30:15；5×10^9/L；3.7mmol/L；36.5℃；80次/分。'
        self.set_fact_text(text, {'name':'阿司匹林'})
        prose='请核对 {fact:f1} 后的2026 年 10 月 1 日 08 : 30 : 15，5×10^9/L、3.7毫摩尔/升、36.5摄氏度、80bpm'
        self.report['issues'][0]['problem']=prose
        issue=self.validate()['output_object']['issues'][0]
        self.assertEqual(issue['prose_check'],'matched')
        self.assertEqual({m['type'] for m in issue['prose_mentions']},{'date','time','quantity'})
        self.assertEqual(len(issue['prose_mentions']),6)
        self.report['issues'][0]['problem']='{fact:f1} 后于2026年10月2日08:31:15，剂量101mg'
        result=self.validate(); issue=result['output_object']['issues'][0]
        self.assertEqual({m['type'] for m in issue['unreferenced_mentions']},{'date','time','quantity'})
        for m in issue['unreferenced_mentions']:
            self.assertEqual(issue['problem'][m['start']:m['end']],m['text'])
        self.assertIn('2026年10月2日【未核实】',result['output'])
        self.assertIn('08:31:15【未核实】',result['output'])

    def test_uncited_or_foreign_basis_rejected_literal_basis_drug_matches(self):
        self.set_fact_text('阿司匹林100mg。', {'name':'阿司匹林'})
        basis=self.registry.mint(document_id='kb',document_name='指南',chunk_id='unused',page_no=2,
            excerpt='氯吡格雷75mg，预防24小时。',runtime_owner='tool_runtime',usage='citation',
            origin_run_id='run',channel='search_skill_kb')
        self.report['issues'][0].update(problem='氯吡格雷75mg，预防24小时',
            reasoning='指南需审核',basis_refs=[])
        self.assertEqual(len(self.validate()['output_object']['issues'][0]['unreferenced_mentions']),3)
        self.report['issues'][0]['basis_refs']=[{'source_ref':basis.source_ref}]
        issue=self.validate()['output_object']['issues'][0]
        self.assertEqual(issue['unreferenced_mentions'],[])
        self.assertEqual([m['matched_against'] for m in issue['prose_mentions'] if m['type']=='drug'],['basis'])
        issue=self.validate(registry=False)['output_object']['issues'][0]
        self.assertEqual(len(issue['unreferenced_mentions']),3)
        self.assertEqual(issue['basis_status'],'unverified')

    def test_prompt_allows_analysis_and_requires_fact_and_basis_references(self):
        prompt=gate.report_prompt(self.context)
        self.assertIn('自由',prompt)
        self.assertNotIn('连接词',prompt)
        self.assertIn('fact_ids',prompt)
        self.assertIn('basis_refs',prompt)

    def test_json_shape_duplicate_keys_and_no_facts(self):
        for raw in ('broken', '{"facts":[],"facts":[]}', '```json\n{}\n```'):
            result=gate.validate_report(None,'run',raw,self.registry)
            self.assertEqual(result['status'],'failed'); self.assertFalse(result['output_object']['facts'])
        # An extra top-level key is dropped (never rendered), its content flagged, the rest validated.
        result=gate.validate_report(None,'run',json.dumps({**self.report,'summary':'患者发热'}),self.registry)
        self.assertEqual(result['status'],'success'); self.assertNotIn('患者发热',result['output'])
        self.assertEqual(result['audit']['dropped_report_fields_with_content'],['summary'])
        draft=copy.deepcopy(self.report); draft['facts']=[]
        self.assertEqual(self.validate(draft)['status'],'failed')
        for target,key,value in [('facts','record_evidence_status','verified'),('issues','clinical_review_status','approved')]:
            draft=copy.deepcopy(self.report); draft[target][0][key]=value
            self.assertEqual(self.validate(draft)['status'],'failed')

    def test_legacy_receipt_basis_accepts_section_reads_but_not_foreign_or_unknown_channels(self):
        def receipt(channel, run_id='run'):
            return self.registry.mint(document_id='kb', document_name='指南', chunk_id=channel + run_id,
                page_no=2, excerpt='应核对用药', runtime_owner='tool_runtime', usage='citation',
                origin_run_id=run_id, channel=channel)
        self.assertFalse(self.registry.windowed_delivery)
        for channel in ('search_skill_kb', 'read_skill_kb_section'):
            ref, reason = gate._basis_ref(self.registry, 'run', {'source_ref': receipt(channel).source_ref})
            self.assertIsNone(reason, channel); self.assertEqual(ref['excerpt'], '应核对用药')
        for basis in (receipt('read_skill_kb_section', 'other'), receipt('free_text')):
            self.assertEqual(gate._basis_ref(self.registry, 'run', {'source_ref': basis.source_ref}),
                             (None, 'basis_not_returned_this_run'))

    def test_unverified_kb_no_kb_and_empty_basis(self):
        for registry in (None, HostReceiptRegistry(request_id='other',run_id='other',scope='skill_kb'),
                         HostReceiptRegistry(request_id='run',run_id='run',scope='system_kb')):
            result=gate.validate_report(None,'run',json.dumps(self.report),registry)
            self.assertEqual(result['status'],'success')
            self.assertEqual(result['output_object']['record_evidence_status'],'verified')
            self.assertEqual(result['output_object']['issues'][0]['basis_status'],'unverified')
            self.assertFalse(result['output_object']['issues'][0]['basis_refs'])
            self.assertIn('依据未核实', result['output'])
        draft=copy.deepcopy(self.report); draft['issues'][0].update(basis_refs=[],reasoning='请核对 {fact:f1}')
        result=self.validate(draft,registry=False)
        self.assertEqual(result['status'],'success')
        self.assertEqual(result['output_object']['issues'][0]['basis_status'],'not_found')

    def test_undeclared_or_unknown_fact(self):
        for change in ({'fact_ids':['missing']}, {'reasoning':'{fact:missing}'}):
            draft=copy.deepcopy(self.report); draft['issues'][0].update(change)
            self.assertEqual(self.validate(draft)['status'],'failed')

    def test_frozen_context_or_actor_revoked(self):
        with patch.object(gate.contexts,'start_run_context',side_effect=HTTPException(409,'PATIENT_RECORD_CONTENT_CHANGED_RETRY')):
            result=self.validate()
            self.assertEqual(result['status'],'failed'); self.assertNotIn('阿司匹林',result['output'])

    def test_missing_quality_blocks_and_numeric_partial_field_is_unverified(self):
        original = self.source
        self.source = {k:v for k,v in original.items() if k != 'quality'}
        self.assertEqual(self.validate()['status'], 'failed')
        text = '阿司匹林100mg，检验3.7。'
        self.source = {**original, 'excerpt':text, 'end':len(text), 'content_hash':evidence.digest(text)}
        for raw in ('10', '10mg', '3'):
            draft = copy.deepcopy(self.report)
            draft['facts'][0].update(assertion=text, raw_fields={'dose':raw},
                record_refs=[{'source_ref':'record','excerpt':text}])
            result = self.validate(draft)
            self.assertEqual(result['status'], 'success')
            self.assertEqual(result['output_object']['facts'][0]['model_text_status'], 'unverified')

    def id_only(self):
        draft = copy.deepcopy(self.report)
        draft['facts'][0] = {'fact_id': 'f1', 'dimension': 'medication', 'record_refs': [{'source_ref': 'record'}]}
        draft['ledger'] = []
        return draft

    def deliveries(self):
        return [{**{k: self.context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
            'ok': True, 'items': [
                {'entry_id': 'm1', 'source_role': 'order', 'classification': 'drug', 'name': '阿司匹林'},
                {'entry_id': 'm2', 'source_role': 'discharge_medication', 'classification': 'drug', 'name': '合成药乙'},
                {'entry_id': 'reference', 'source_role': 'billing', 'classification': 'drug'},
                {'entry_id': 'candidate', 'source_role': 'order', 'classification': 'undetermined'}]}]

    def test_id_only_host_fill_and_missing_receipt(self):
        result = self.validate(self.id_only())
        fact = result['output_object']['facts'][0]
        self.assertEqual(result['status'], 'success')
        self.assertEqual(fact['assertion'], self.source['excerpt'])
        self.assertEqual(fact['raw_fields'], {})
        self.assertEqual(fact['model_text_status'], 'not_provided')
        for key in ('page_no', 'original_page_url', 'quality', 'scan_origin', 'page_handwriting_signal'):
            self.assertEqual(fact['record_refs'][0][key], self.source[key])
        with patch.object(gate.evidence, 'lookup', return_value=None):
            result = self.validate(self.id_only())
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'blocked')

    def test_id_only_subrange_and_mention_check_uses_host_text(self):
        self.set_fact_text('阿司匹林100mg；头孢噻肟钠2g。')
        draft = self.id_only()
        draft['facts'][0]['record_refs'][0]['subrange'] = {'start': 0, 'end': 9}
        draft['issues'][0]['problem'] = '阿司匹林100mg需核对，头孢噻肟钠2g'
        result = self.validate(draft)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['facts'][0]['assertion'], '阿司匹林100mg')
        self.assertEqual({m['text'] for m in result['output_object']['issues'][0]['unreferenced_mentions']}, {'头孢噻肟', '2g'})
        for subrange in ({'start': False, 'end': 9}, {'start': -1, 'end': 9}, {'start': 0}, {'start': 0, 'end': 999}):
            draft['facts'][0]['record_refs'][0]['subrange'] = subrange
            self.assertEqual(self.validate(draft)['status'], 'failed')

    def test_rewritten_model_text_cannot_back_issue_prose(self):
        draft = self.id_only()
        draft['facts'][0].update(raw_fields={'dose': '999mg'}, assertion='阿司匹林999mg')
        draft['issues'][0]['problem'] = '阿司匹林999mg需核对'
        result = self.validate(draft)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        self.assertEqual(result['output_object']['facts'][0]['model_text_status'], 'unverified')
        self.assertEqual([m['text'] for m in result['output_object']['issues'][0]['unreferenced_mentions']], ['999mg'])
        self.assertIn('999mg【未核实】', result['output'])

    def test_ledger_exact_coverage_across_pages_and_repeat_calls(self):
        draft = self.id_only()
        draft['ledger'] = [{'entry_id': 'm1', 'verdict': 'no_concern', 'reason': '已检查适应证、剂量、频次、途径'},
                           {'entry_id': 'm2', 'verdict': 'issue:I1', 'reason': '请看问题'}]
        pages = self.deliveries()
        second = copy.deepcopy(pages[0]); second['items'] = second['items'][1:]
        pages[0]['items'] = pages[0]['items'][:1]
        result = self.validate(draft, deliveries=[*pages, second, second])
        report = result['output_object']
        self.assertEqual(result['status'], 'success')
        self.assertEqual(report['ledger_status'], 'complete')
        self.assertEqual(len(report['ledger']), 2)
        self.assertEqual(report['ledger_missing_entries'], [])
        self.assertEqual(report['issues'][0]['issue_id'], 'I1')

    def test_ledger_missing_unknown_duplicate_bad_issue_and_reason_degrade(self):
        good = [{'entry_id': 'm1', 'verdict': 'no_concern', 'reason': '已检查'},
                {'entry_id': 'm2', 'verdict': 'issue:I1', 'reason': ''}]
        cases = [([], None), (good[:1], None),
                 (good + [{'entry_id': 'unknown', 'verdict': 'not_checked', 'reason': ''}], 'unknown_entry_id'),
                 (good + [good[0]], 'duplicate_entry_id'),
                 ([{**good[0], 'verdict': 'issue:I99'}, good[1]], 'issue_not_found'),
                 ([{**good[0], 'reason': '  '}, good[1]], 'no_concern_reason_required'),
                 ([{**good[0], 'verdict': 'garbage'}, good[1]], 'invalid_verdict'),
                 ([{**good[0], 'verdict': 'not_checked'}, good[1]], None)]
        for rows, error in cases:
            with self.subTest(rows=rows):
                draft = self.id_only(); draft['ledger'] = rows
                result = self.validate(draft, deliveries=self.deliveries())
                self.assertEqual(result['status'], 'success')
                self.assertEqual(result['output_object']['ledger_status'], 'partial')
                self.assertEqual(result['output_object']['record_evidence_status'], 'partial')
                self.assertTrue(result['output_object']['gaps'])
                self.assertIn('patient_record_ledger_partial', result['warnings'])
                if error: self.assertIn(error, str(result['audit']['ledger_errors']))
        missing = self.validate(self.id_only(), deliveries=self.deliveries())['output_object']
        self.assertEqual([x['entry_id'] for x in missing['ledger_missing_entries']], ['m1', 'm2'])
        self.assertEqual(missing['gaps'][0]['entry_ids'], ['m1', 'm2'])

    def test_ledger_na_and_legacy_compatibility(self):
        result = self.validate(self.id_only())
        self.assertEqual(result['output_object']['ledger_status'], 'not_applicable')
        self.assertIn('未取用药清单', result['output'])
        old = self.validate(deliveries=self.deliveries())
        self.assertEqual(old['status'], 'success')
        self.assertEqual(old['output_object']['ledger_status'], 'not_applicable')
        draft = self.id_only(); del draft['ledger']
        self.assertEqual(self.validate(draft, deliveries=self.deliveries())['output_object']['ledger_status'], 'partial')
        foreign = self.deliveries(); foreign[0]['general_run_id'] = 'foreign'
        self.assertEqual(self.validate(self.id_only(), deliveries=foreign)['output_object']['ledger'], [])

    def test_single_wrapper_only_and_prompt_has_direct_fields(self):
        for key in ('contract_shape', 'report'):
            result = self.validate({key: self.id_only()})
            self.assertEqual(result['status'], 'success')
            self.assertIn('wrapped_output_unwrapped', result['warnings'])
        for raw in ({'report': {'report': self.id_only()}}, {'report': self.id_only(), 'extra': 1},
                    {'report': {'facts': []}}, [], None):
            result = gate.validate_report(None, 'run', json.dumps(raw), self.registry)
            self.assertEqual(result['status'], 'failed')
        prompt = gate.report_prompt(self.context)
        self.assertIn('最外层直接是报告字段', prompt)
        self.assertNotIn('"contract_shape":', prompt)
        self.assertIn('entry_id', prompt)

    def test_malformed_ledger_fails_even_when_tool_not_called(self):
        for rows in (['not-an-object'], [{'entry_id': 'm1', 'verdict': 'no_concern'}],
                     [{'entry_id': 'm1', 'verdict': 'no_concern', 'reason': 123}]):
            draft = self.id_only(); draft['ledger'] = rows
            for deliveries in ((), self.deliveries()):
                self.assertEqual(self.validate(draft, deliveries=deliveries)['status'], 'failed')
        draft = self.id_only(); draft['facts'][0]['raw_fields'] = {}
        self.assertEqual(self.validate(draft)['status'], 'success')

    def test_failed_medication_call_is_partial_and_empty_success_is_complete(self):
        failed = self.validate(self.id_only(), deliveries=[{'ok': False, 'error': 'unavailable'}])
        self.assertEqual(failed['status'], 'success')
        self.assertEqual(failed['output_object']['ledger_status'], 'partial')
        self.assertIn('用药清单未成功交付', failed['output'])
        empty = self.deliveries(); empty[0]['items'] = []
        self.assertEqual(self.validate(self.id_only(), deliveries=empty)['output_object']['ledger_status'], 'complete')


class LiteralProseAuditTests(unittest.TestCase):
    def test_strict_original_spelling_does_not_borrow_canonical_or_derived_values(self):
        for literal, source in (('20mg/d', '20mg/次'), ('2d', '2026-11-15至2026-11-17'),
                ('10mg', '100mg'), ('3mg', '3.7mg'), ('拜阿司匹灵', '阿司匹林')):
            with self.subTest(literal=literal, source=source):
                text = '本项为'+literal+'。[S1]'
                missing = gate.literal_prose_audit(text, [dict(citation='S1', text=source)])
                self.assertEqual(missing['status'], 'literal_missing')
                self.assertIn(literal, [m['text'] for m in missing['unmatched']])
                matched = gate.literal_prose_audit(text, [dict(citation='S1', text=literal)])
                self.assertEqual(matched['unmatched'], [])
                self.assertTrue(all(m['matched_refs'] == ['S1'] for m in matched['mentions']))

    def test_units_never_concatenate_or_use_metadata_and_input_stays_unchanged(self):
        text = '日期2026-11-17。[S1][S2]'
        units = [dict(citation='S1', text='2026-11-', source_ref='2026-11-17'),
            dict(citation='S2', text='17', source_date='2026-11-17')]
        before = copy.deepcopy(units)
        audit = gate.literal_prose_audit(text, units)
        self.assertEqual(audit['status'], 'literal_missing')
        self.assertEqual(audit['unmatched'][0]['text'], '2026-11-17')
        self.assertEqual(units, before)
        self.assertEqual(audit['offset_scope'], 'input_text')
        self.assertEqual(audit['evidence_units'][0]['text_hash'], 'sha256:'+evidence.digest('2026-11-'))

    def test_display_masks_preserve_offsets_without_hiding_body_dates_or_quantities(self):
        for prefix in ('1. ', '2、', '(3) ', '（4）'):
            text = prefix+'20mg于2026-11-17记录。[S223]'
            units = [dict(citation='S223', text='20mg于2026-11-17记录。')]
            audit = gate.literal_prose_audit(text, units)
            self.assertEqual(audit['unmatched'], [])
            self.assertEqual({m['text'] for m in audit['mentions']}, {'20mg', '2026-11-17'})
            for mention in audit['mentions']:
                self.assertEqual(text[mention['start']:mention['end']], mention['text'])
        for date in ('2026.11.17', '2026. 11. 17'):
            text = date+'记录20mg。[S223]'
            audit = gate.literal_prose_audit(text, [])
            self.assertIn(date, [m['text'] for m in audit['unmatched']])

    def test_three_object_types_use_dates_and_known_lexical_limits_are_explicit(self):
        for subject in ('用药', '收费', '检验'):
            text = subject+'日期2026-11-17。[S1]'
            self.assertEqual(gate.literal_prose_audit(text,
                [dict(citation='S1', text=subject+'日期2026-11-17')])['unmatched'], [])
            self.assertEqual(gate.literal_prose_audit(text,
                [dict(citation='S1', text=subject+'日期2026-11-16')])['status'], 'literal_missing')
        for text, source in (('术后转康复，既往史见记录。[S1]', '既往史见记录。'),
                ('收费100，日期11-17。[S1]', '收费99，日期11-16。')):
            audit = gate.literal_prose_audit(text, [dict(citation='S1', text=source)])
            self.assertEqual(audit['mentions'], [])  # Known limits, not full-sentence support.
            self.assertEqual(audit['scope'], 'detected_literal_mentions_only')
            self.assertEqual(audit['status'], 'no_literal_miss')


class DrugMatcherUnionTests(unittest.TestCase):
    """The cached vocabulary trie plus per-report names behaves as one trie."""

    def test_report_names_extend_vocabulary_with_longest_match(self):
        from app.retrieval.linearrag.medical_ner import _DictionaryMatcher
        base = next(name for name in gate._drug_vocabulary() if len(name) >= 3)
        longer, prefix = base + '缓释剂型', base[:2]
        facts = [{'dimension': 'medication', 'raw_fields': {'name': value}} for value in (longer, prefix)]
        matcher, names = gate._drug_matcher(facts)
        reference = _DictionaryMatcher(list(names))
        for text in (f'口服{longer}每日', f'{prefix}与{base}', f'{base}缓释', f'{prefix}{longer}{base}'):
            with self.subTest(text=text):
                self.assertEqual(list(matcher.finditer(text)), list(reference.finditer(text)))
        self.assertIn((2, 2 + len(longer), longer), list(matcher.finditer(f'口服{longer}每日')))
