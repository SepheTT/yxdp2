"""Synthetic replay of s4 reference syntax through actual delivery/basis gates."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from types import SimpleNamespace

from app.services import deep_agent_tool_runtime_service as runtime
from app.services import patient_record_result_contract as gate
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from tests.unit import test_record_kb_cited_refs as fixtures


class RecordReportSourceMarkerTests(unittest.TestCase):
    setUp = fixtures.RecordKBCitedRefs.setUp
    fixture = fixtures.RecordKBCitedRefs.fixture
    hits = fixtures.RecordKBCitedRefs.hits
    draft = fixtures.RecordKBCitedRefs.draft
    make = fixtures.RecordKBCitedRefs.make
    dispatch = fixtures.RecordKBCitedRefs.dispatch
    empty_report = fixtures.RecordKBCitedRefs.empty_report
    sent_tool = fixtures.RecordKBCitedRefs.sent_tool

    def prepared(self, *, sent=True):
        reader, _ = self.fixture()
        self.hits(2, '合成指导原则：预防用药时间为24小时，切皮前核对给药时机。')
        payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '围手术期'})
        if sent:
            reader.input_sent([message])
        refs = [h['source_ref'] for h in payload['results']]
        return reader, refs, self.draft(reader, refs)

    def test_markers_in_all_issue_fields_strip_and_merge_without_duplicates(self):
        reader, refs, raw = self.prepared()
        raw['issues'][0]['basis_refs'] = [{'source_ref': refs[0]}]
        for field in gate.ISSUE_FIELDS:
            raw['issues'][0][field] += f'[[source:{refs[0]}]][[source:{refs[1]}]]'
        original = copy.deepcopy(raw)
        result = reader.finish(raw)
        issue = result['output_object']['issues'][0]
        self.assertEqual([r['source_ref'] for r in issue['basis_refs']], refs)
        self.assertEqual(issue['basis_status'], 'source_verified')
        self.assertTrue(all('[[source:' not in issue[k] for k in gate.ISSUE_FIELDS))
        self.assertNotIn('[[source:', result['output'])
        self.assertEqual(issue['basis_refs'][0]['document_name'], '合成围手术期指南')
        self.assertEqual(issue['basis_refs'][0]['page_no'], 1)
        self.assertEqual(issue['basis_refs'][0]['excerpt'], reader.delivery.kb_content[refs[0]])
        self.assertEqual(raw, original)

    def test_s4_markers_and_comma_separated_basis_keep_one_issue(self):
        reader, refs, raw = self.prepared()
        raw['issues'][0]['problem'] += ''.join(f'[[source:{r}]]' for r in refs)
        raw['issues'][0]['reasoning'] = '参考 {basis:' + ', '.join(refs) + '}'
        result = reader.finish(raw)
        self.assertEqual(len(result['output_object']['issues']), 1, result['audit'])
        issue = result['output_object']['issues'][0]
        self.assertEqual(issue['reasoning'], '参考 ' + ' '.join('{basis:' + r + '}' for r in refs))
        self.assertEqual([r['source_ref'] for r in issue['basis_refs']], refs)
        self.assertFalse(any(g.get('removed_issue') for g in result['output_object']['gaps']))

    def test_forged_foreign_patient_and_unread_markers_never_become_basis(self):
        foreign = HostReceiptRegistry(request_id='other', run_id='other', scope='skill_kb')
        ref = foreign.mint(document_id='guide', document_name='外部指南', chunk_id='c', page_no=9,
            parse_run_id='p', projection_id='proj', excerpt='伪依据', runtime_owner='tool_runtime',
            usage='citation', origin_run_id='other', channel='search_skill_kb').source_ref
        for invalid in ('forged', ref, 'record', 'unread'):
            with self.subTest(invalid=invalid):
                reader, refs, raw = self.prepared(sent=invalid != 'unread')
                invalid_ref = refs[0] if invalid == 'unread' else invalid
                raw['issues'][0]['basis_refs'] = []
                raw['issues'][0]['reasoning'] = f'核对疗程[[source:{invalid_ref}]]'
                result = reader.finish(raw)
                self.assertEqual(len(result['output_object']['issues']), 1)
                issue = result['output_object']['issues'][0]
                self.assertEqual(issue['basis_refs'], [])
                self.assertEqual(issue['basis_status'], 'unverified')
                self.assertEqual(issue['evidence_floor_verdict'], '需人工')
                self.assertTrue(issue['basis_rejections'])
                self.assertNotIn('[[source:', issue['reasoning'])

    def test_combined_basis_still_rejects_unqualified_refs(self):
        reader, refs, raw = self.prepared()
        raw['issues'][0]['basis_refs'].append({'source_ref': 'forged'})
        raw['issues'][0]['reasoning'] = '参考 {basis:' + refs[0] + ', forged}'
        issue = reader.finish(raw)['output_object']['issues'][0]
        self.assertEqual([r['source_ref'] for r in issue['basis_refs']], refs)
        self.assertEqual(issue['basis_status'], 'unverified')
        self.assertIn('依据未核实', issue['reasoning'])

    def test_unknown_or_broken_placeholders_still_remove_issue(self):
        for text in ('参考 {basis:unknown, other}', '参考 {basis:broken', '参考 {fact:f, unknown}'):
            with self.subTest(text=text):
                reader, _, raw = self.prepared()
                raw['issues'][0]['reasoning'] = text
                self.assertEqual(reader.finish(raw)['output_object']['issues'], [])

    def test_markers_cannot_rescue_unverified_patient_fact(self):
        reader, refs, raw = self.prepared()
        raw['issues'][0]['fact_ids'] = ['unknown']
        raw['issues'][0]['problem'] += f'[[source:{refs[0]}]]'
        result = reader.finish(raw)
        self.assertEqual(result['output_object']['issues'], [])
        self.assertIn('issue_fact_not_verified', str(result['audit']['rejections']))

    def test_legacy_contract_does_not_normalize_combined_basis(self):
        reader, refs, raw = self.prepared()
        reader.delivery.skill_defined_scope = False
        raw['issues'][0]['reasoning'] = '参考 {basis:' + ', '.join(refs) + '}'
        result = gate.validate_report(None, 'run', raw, self.registry, model_delivery=reader.delivery)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('issue_invalid_placeholder_or_text', str(result['audit']['rejections']))

    def test_explicit_delivered_basis_token_fills_missing_issue_claim(self):
        reader, refs, raw = self.prepared()
        raw['issues'] = [copy.deepcopy(raw['issues'][0]) for _ in range(4)]
        raw['issues'][3].update(reasoning=f'参考 {{basis:{refs[0]}}}', basis_refs=[])
        result = reader.finish(raw)
        report = result['output_object']
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(report['issues']), 4, result['audit'])
        self.assertEqual(report['issues'][3]['basis_status'], 'source_verified')
        self.assertEqual([r['source_ref'] for r in report['issues'][3]['basis_refs']], [refs[0]])
        self.assertEqual(report['issues'][3]['reasoning'], raw['issues'][3]['reasoning'])
        self.assertEqual(report['analysis_completion'], 'completed')
        self.assertEqual(result['audit']['rejections'], [])
        self.assertFalse(result['audit'].get('degraded_items_to_manual'))
        self.assertFalse(any('removed_issue' in g for g in report['gaps']))
        self.assertIn(dict(path='issues[3].reasoning', action='structured_basis_refs'),
                      result['audit']['reference_normalizations'])

    def test_basis_token_claims_merge_in_all_fields_without_mutating_draft(self):
        for field in gate.ISSUE_FIELDS:
            with self.subTest(field=field):
                reader, refs, raw = self.prepared()
                issue = raw['issues'][0]
                issue['basis_refs'] = [dict(source_ref=refs[1])]
                issue[field] += f' {{basis:{refs[0]}}} {{basis:{refs[0]}}} {{basis:{refs[1]}}}'
                original = copy.deepcopy(raw)
                result = reader.finish(raw)
                normalized = result['output_object']['issues'][0]
                self.assertEqual([r['source_ref'] for r in normalized['basis_refs']], [refs[1], refs[0]])
                self.assertEqual(normalized['basis_status'], 'source_verified')
                self.assertEqual(normalized['fact_ids'], issue['fact_ids'])
                for key in gate.ISSUE_FIELDS:
                    self.assertEqual(normalized[key], issue[key])
                self.assertEqual(raw, original)
                self.assertEqual(result['audit']['reference_normalizations'],
                                 [dict(path=f'issues[0].{field}', action='structured_basis_refs')])

    def test_undeclared_basis_token_requires_actual_same_run_reference_delivery(self):
        for invalid in ('forged', 'foreign', 'patient', 'minted', 'unsent', 'missing_window'):
            with self.subTest(invalid=invalid):
                reader, refs, raw = self.prepared(sent=invalid != 'unsent')
                if invalid == 'foreign':
                    registry = HostReceiptRegistry(request_id='other', run_id='other', scope='skill_kb')
                else:
                    registry = self.registry
                if invalid in ('foreign', 'minted'):
                    bad_ref = registry.mint(document_id='synthetic-extra', document_name='合成参考资料',
                        chunk_id='extra', page_no=1, excerpt='合成参考原文', runtime_owner='tool_runtime',
                        usage='citation', origin_run_id=registry.run_id, channel='search_skill_kb').source_ref
                elif invalid == 'patient':
                    bad_ref = 'record'
                elif invalid == 'forged':
                    bad_ref = 'forged'
                elif invalid == 'unsent':
                    payload, message = self.sent_tool(reader, 'search_skill_kb', {'query': '未发送'})
                    bad_ref = payload['results'][1]['source_ref']
                    payload['results'] = payload['results'][:1]
                    reader.returned('search_skill_kb', payload)
                    message['content'] = json.dumps(payload, ensure_ascii=False)
                    reader.input_sent([message])
                else:
                    # In windowed mode even a legacy delivered receipt needs a window.
                    self.registry.windowed_delivery = True
                    good_ref = refs[0]
                    text = reader.delivery.kb_content[good_ref]
                    receipt = self.registry.get(good_ref)
                    self.registry.prepare_window(good_ref, start=0, end=len(text), text=text,
                        source=dict(receipt.to_public(), source_role='reference', channel=receipt.channel))
                    self.registry.return_window(good_ref)
                    self.assertTrue(self.registry.send_window(good_ref, 0, text))
                    bad_ref = refs[1]
                    self.assertNotIn(bad_ref, self.registry.delivery_windows)
                resolved, reason = gate._delivered_basis(None, 'run', self.registry,
                    dict(source_ref=bad_ref), reader.delivery)
                self.assertIsNone(resolved)
                self.assertIsNotNone(reason)
                raw['issues'][0]['basis_refs'] = [dict(source_ref=refs[0])]
                bad_issue = copy.deepcopy(raw['issues'][0])
                bad_issue.update(reasoning=f'参考 {{basis:{bad_ref}}}', basis_refs=[])
                raw['issues'].append(bad_issue)
                result = reader.finish(raw)
                self.assertEqual(len(result['output_object']['issues']), 1, result['audit'])
                self.assertEqual(result['output_object']['issues'][0]['basis_status'], 'source_verified')
                gap = next(g for g in result['output_object']['gaps'] if 'removed_issue' in g)
                self.assertEqual(gap['removed_issue'], bad_issue)
                self.assertIn(dict(path='issues[1]', reason='issue_invalid_placeholder_or_text'),
                              result['audit']['rejections'])
                self.assertFalse(result['audit'].get('reference_normalizations'))

    def test_basis_token_does_not_repair_unknown_fact_or_malformed_placeholder(self):
        for invalid in ('unknown_fact', 'undeclared_fact', 'broken', 'empty', 'whitespace', 'no_token'):
            with self.subTest(invalid=invalid):
                reader, refs, raw = self.prepared()
                bad_issue = copy.deepcopy(raw['issues'][0])
                bad_issue.update(reasoning=f'参考 {{basis:{refs[0]}}}', basis_refs=[])
                if invalid == 'unknown_fact':
                    bad_issue['fact_ids'] = ['unknown']
                elif invalid == 'undeclared_fact':
                    bad_issue['reasoning'] += ' {fact:unknown}'
                else:
                    bad_issue['reasoning'] = {
                        'broken': f'参考 {{basis:{refs[0]}', 'empty': '参考 {basis:}',
                        'whitespace': f'参考 {{basis: {refs[0]}}}', 'no_token': '请核对依据',
                    }[invalid]
                original = copy.deepcopy(bad_issue)
                raw['issues'].append(bad_issue)
                result = reader.finish(raw)
                report = result['output_object']
                self.assertEqual(report['issues'][0]['basis_status'], 'source_verified')
                if invalid == 'no_token':
                    self.assertEqual(len(report['issues']), 2)
                    self.assertEqual(report['issues'][1]['basis_refs'], [])
                    self.assertEqual(report['issues'][1]['basis_status'], 'not_found')
                else:
                    self.assertEqual(len(report['issues']), 1)
                    gap = next(g for g in report['gaps'] if 'removed_issue' in g)
                    self.assertEqual(gap['removed_issue']['fact_ids'], original['fact_ids'])
                    reason = ('issue_fact_not_verified' if invalid == 'unknown_fact'
                              else 'issue_invalid_placeholder_or_text')
                    self.assertIn(dict(path='issues[1]', reason=reason), result['audit']['rejections'])
                self.assertEqual(bad_issue, original)

    def test_legacy_report_does_not_fill_undeclared_basis_token(self):
        reader, refs, raw = self.prepared()
        reader.delivery.skill_defined_scope = False
        raw['issues'][0].update(reasoning=f'参考 {{basis:{refs[0]}}}', basis_refs=[])
        original = copy.deepcopy(raw)
        result = gate.validate_report(None, 'run', raw, self.registry, model_delivery=reader.delivery)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('issue_invalid_placeholder_or_text', str(result['audit']['rejections']))
        self.assertEqual(result['output_object']['issues'][0]['basis_refs'], [])
        self.assertFalse(result['audit'].get('reference_normalizations'))
        self.assertEqual(raw, original)

    def test_record_prompt_uses_structured_basis_without_text_marker_instructions(self):
        tools = [dict(type='function', function=dict(name=n)) for n in ('search_skill_kb', 'read_skill_kb_section')]
        for version in (
            {'output_schema': {'result_contract': {'kind': 'patient_record_report'}}},
            {'output_schema_json': json.dumps({'result_contract': {'kind': 'patient_record_report'}})},
            {'input_schema': {'fields': [{'key': 'encounter', 'type': 'encounter'}]}},
        ):
            with self.subTest(version=version):
                prompt = runtime._build_tool_runtime_prompt(base_prompt='病历报告', bound_files=[],
                    runtime_files=None, version_meta=version, agent_policy={}, tool_schemas=tools)
                prompt = runtime._append_generic_kb_marker_prompt(prompt, version_meta=version,
                    dispatch_ctx=SimpleNamespace(knowledge_receipt_registry=self.registry), tool_schemas=tools)
                self.assertNotIn('[[source:', prompt)
                self.assertNotIn('每个判断必须附', prompt)


if __name__ == '__main__':
    unittest.main()
