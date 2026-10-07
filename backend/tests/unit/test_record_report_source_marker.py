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
