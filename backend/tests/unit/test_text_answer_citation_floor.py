"""Offline replay of #737, using captured answers and host-delivered passages."""
from tests.support import test_env  # noqa: F401
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as svc
from app.services.common_result_exit_service import submit_result
from app.services.evidence_floor_service import audit_evidence_floor, audit_structured_floor, original_records
from app.services.tool_runtime import search_skill_kb_tool as search
from tests.unit import test_text_skill_delivery as delivery
from tests.unit.test_deep_agent_runtime import _tool_call

FIXTURE = json.loads((Path(__file__).parents[1] / 'fixtures/text_answer_citation_floor.json').read_text())
QUOTE = '尽早开始单一药物抗病毒治疗，而非联合使用'
TITLE = '儿童流感诊疗及预防指南(1).pdf'
VERSION = {'skill_config': {'evidence_requirements': [{'item': '抗病毒治疗', 'require': 'source_text'}]}}
meta = delivery.meta


class TextAnswerCitationFloorTests(unittest.TestCase):
    run_agent = delivery.TextSkillDeliveryTests.run_agent

    def sources(self, run_id='text-delivery'):
        return [{**s, 'origin_run_id': run_id} for s in FIXTURE['before']['sources']]

    def test_captured_after_answer_zero_citations_is_manual(self):
        result = submit_result({'output': FIXTURE['after']['output']}, version=VERSION,
                               sources=self.sources(), run_id='text-delivery',
                               original_input={'question': '8岁男孩25kg，抗病毒药物怎么选？'})
        floor = result['trace']['evidence_floor']
        self.assertTrue(floor['needs_manual'])
        self.assertEqual(result['verification_status'], 'needs_manual')
        self.assertEqual(result['output'], '【需人工】' + FIXTURE['after']['output'])
        self.assertNotIn('原因：', result['output'])
        self.assertIn('答案没有给出可核对的资料原文', str(floor['manual_review']))
        self.assertEqual(floor['manual_review']['items'][0]['reasons'], floor['findings'][0]['review_reasons'])
        self.assertEqual(floor['findings'][0]['basis'], [])

    def test_captured_before_answer_preserves_verified_finding(self):
        result = audit_evidence_floor(FIXTURE['before']['output'], version=VERSION,
                                     sources=self.sources(), run_id='text-delivery')
        self.assertFalse(result['needs_manual'])
        self.assertTrue(result['findings'])
        self.assertEqual(result['findings'][0]['verdict'], '已核对依据')
        self.assertTrue(any(b['kind'] == 'kb' for b in result['findings'][0]['basis']))

    def test_positive_answer_with_verbatim_quote_uses_shared_matcher(self):
        text = f'结论：应尽早给予单一药物抗病毒治疗。\n依据：《{TITLE}》第7页\n原文：“{QUOTE}”'
        result = audit_evidence_floor(text, version=VERSION, sources=self.sources())
        self.assertFalse(result['needs_manual'])
        self.assertEqual(result['findings'][0]['verdict'], '已核对依据')
        self.assertEqual(result['findings'][0]['basis'][0]['quote'], QUOTE)

    def test_marker_or_locator_without_verbatim_text_is_not_enough(self):
        ref = self.sources()[0]['source_ref']
        for citation in (f'[[source:{ref}]]', f'《{TITLE}》第8页', f'《{TITLE}》'):
            with self.subTest(citation=citation):
                result = audit_evidence_floor('结论：奥司他韦每次60mg。' + citation,
                                             version=VERSION, sources=self.sources())
                self.assertTrue(result['needs_manual'])

    def test_wrong_page_and_fabricated_quote_remain_manual(self):
        for page, quote in ((99, QUOTE), (7, '建议剂量10000mg，每日99次。')):
            with self.subTest(page=page):
                result = audit_evidence_floor(f'结论：应给药。\n依据：《{TITLE}》第{page}页\n原文：“{quote}”',
                                             version=VERSION, sources=self.sources())
                self.assertTrue(result['needs_manual'])
                self.assertIn('citation_rejected', result['findings'][0]['gap_reasons'])

    def test_short_greetings_and_no_answer_statuses_are_not_judgments(self):
        for text in ('你好！', '谢谢。', '你好！很高兴为你服务。', '您好！有什么可以帮助您？',
                     '请提供需要查询的问题。', '资料未提及，需人工核实', '未检索到相关资料，无法给出结论。', ''):
            with self.subTest(text=text):
                result = audit_evidence_floor(text, version=VERSION, sources=self.sources())
                self.assertFalse(result['needs_manual'])
                self.assertEqual(result['findings'], [])
                self.assertEqual(result['output'], text)

    def test_greeting_or_gap_notice_cannot_hide_a_substantive_answer(self):
        for text in ('你好！奥司他韦每次60mg。', '资料未提及，需人工核实。\n剂量为60mg，每日2次。'):
            with self.subTest(text=text):
                self.assertTrue(audit_evidence_floor(text, version=VERSION)['needs_manual'])

    def test_original_question_cannot_support_uncited_positive_answer(self):
        result = audit_evidence_floor('剂量为60mg，每日2次。', version=VERSION,
                                     records=original_records({'question': '剂量为60mg吗？'}))
        self.assertTrue(result['needs_manual'])
        self.assertEqual(result['findings'][0]['basis'], [])

    def test_record_only_table_findings_keep_existing_semantics(self):
        result = audit_evidence_floor('1. 剂量：不合理，原剂量80mg。',
                                     records=original_records({'剂量': '80mg'}))
        self.assertFalse(result['needs_manual'])
        self.assertEqual(result['findings'][0]['basis'][0]['kind'], 'record')

    def test_unbound_general_answer_keeps_existing_semantics(self):
        text = '剂量为60mg，每日2次。'
        result = audit_evidence_floor(text)
        self.assertEqual(result['findings'], [])
        self.assertEqual(result['output'], text)

    def test_structured_result_keeps_item_semantics(self):
        value = {'item': '抗病毒治疗', 'status': '待核对', 'reason': '资料未提及，需人工核实'}
        safe, floor = audit_structured_floor(value, version=VERSION)
        self.assertEqual(safe, value)
        self.assertEqual(floor['findings'], [])

    def test_inline_prompt_requires_title_page_verbatim_and_source_marker(self):
        prompt = svc._build_tool_runtime_prompt(base_prompt='system', bound_files=[], runtime_files=None,
            version_meta=meta(), agent_policy={}, tool_schemas=[search.SEARCH_SKILL_KB_SCHEMA],
            evidence_contract_active=True)
        for phrase in ('每个判断', '《文件名》第N页', '原文', '不得改写', '[[source:'):
            self.assertIn(phrase, prompt)
        self.assertNotIn('/output', prompt)
        self.assertNotIn('write_file', prompt)

    def test_file_token_contract_is_unchanged(self):
        prompt = svc._build_evidence_token_contract_prompt([search.SEARCH_SKILL_KB_SCHEMA],
                                                          evidence_contract_active=True)
        self.assertIn('/output/result.json', prompt)
        self.assertIn('只能引用', prompt)
        self.assertIn('evidence_token_id', prompt)

    def builder(self, conn, **kwargs):
        def payload_builder(*_args, receipt_minter, **_kwargs):
            def execute(args):
                hit = {'doc_id': 'doc', 'doc_title': TITLE, 'page_no': 7, 'chunk_id': 'chunk',
                       'parse_run_id': 'parse', 'projection_id': 'projection', 'text': QUOTE}
                ref = receipt_minter(hit)
                return {'results': [{'doc_title': TITLE, 'page_no': 7, 'content': QUOTE,
                                     'source_ref': ref}], 'total': 1}
            return execute
        with patch.object(search, '_resolve_bound_doc_ids', return_value=['doc']), \
             patch.object(search, 'build_search_skill_kb_payload_executor', side_effect=payload_builder):
            return search.build_search_skill_kb_runtime_tool(conn, **kwargs)

    def test_ten_successful_searches_without_visible_quotes_is_manual(self):
        def finish(observation):
            messages, _ = observation
            payloads = [json.loads(m['content']) for m in messages if m['role'] == 'tool']
            self.assertEqual(len(payloads), 10)
            self.assertTrue(all(p['ok'] and p['results'] for p in payloads))
            self.assertTrue(all(p['results'][0]['evidence_token_id'] for p in payloads))
            refs = ''.join('[[source:' + p['results'][0]['source_ref'] + ']]' for p in payloads)
            return {'content': '结论：奥司他韦每次60mg，每日2次、疗程5天。' + refs, 'tool_calls': []}
        response = {'tool_calls': [_tool_call('search_skill_kb', {'query': '抗病毒治疗'}, call_id=f'search-{i}')
                                   for i in range(10)]}
        result, _, starts = self.run_agent(meta(), 'none', [response, finish], search_builder=self.builder,
                                         max_steps=20)
        self.assertEqual(starts, 0)
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['output'], '【需人工】结论：奥司他韦每次60mg，每日2次、疗程5天。')
        self.assertNotIn('原因：', result['output'])
        floor = result['trace']['evidence_floor']
        self.assertTrue(floor['manual_review']['items'])
        self.assertEqual(floor['manual_review']['items'][0]['reasons'], floor['findings'][0]['review_reasons'])
        self.assertNotIn('[[source:', result['output'])

    def test_runtime_verbatim_answer_is_verified_without_files(self):
        text = f'结论：应尽早给予单一药物抗病毒治疗。\n依据：《{TITLE}》第7页\n原文：“{QUOTE}”'
        result, _, starts = self.run_agent(meta(), 'none', [
            {'tool_calls': [_tool_call('search_skill_kb', {'query': '抗病毒治疗'})]},
            {'content': text, 'tool_calls': []}], search_builder=self.builder)
        self.assertEqual(starts, 0)
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['trace']['evidence_floor']['findings'][0]['verdict'], '已核对依据')
        self.assertIn(QUOTE, result['output'])

    def test_declared_evidence_requirement_applies_even_without_search_tool(self):
        version = {**meta(), **VERSION, 'tool_runtime_tools_json': {
            'schema_version': 'tool_runtime_tools_v1', 'enabled_tools': []}}
        result, _, starts = self.run_agent(version, 'none', [
            {'content': '结论：奥司他韦每次60mg。', 'tool_calls': []}])
        self.assertEqual(starts, 0)
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])

    def test_default_agent_does_not_acquire_skill_qa_floor(self):
        version = {**meta(), 'skill_id': svc.DEFAULT_AGENT_SKILL_ID,
                   'runtime_adapter': svc.DEFAULT_AGENT_RUNTIME_ADAPTER}
        with patch.object(svc, 'resolve_default_agent_retrieval_scope', return_value=(
            {'ordinary_kb_doc_ids': ['doc'], 'distilled_kb_doc_ids': []}, {})):
            result, _, starts = self.run_agent(version, 'none', [
                {'tool_calls': [_tool_call('search_skill_kb', {'query': '温度'})]},
                {'content': '组件蓝的保存温度是20度。', 'tool_calls': []}], search_builder=self.builder)
        self.assertEqual(starts, 0)
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['trace']['evidence_floor']['findings'], [])


if __name__ == '__main__':
    unittest.main()
