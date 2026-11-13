"""Numbered author originals are split by the host, never rewritten by a model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx

from app.llm.client import LLMClient
from app.services.llm_registry_service import ResolvedProvider
from app.services import general_authoring_session_service as sessions


class NumberedCheckTests(unittest.TestCase):
    def organize(self, raw, value=None, error=None, enabled=0):
        model = MagicMock()
        calls = []

        def respond(**kwargs):
            calls.append(deepcopy(kwargs))
            if error:
                raise error
            return kwargs['output_model'].model_validate(value).model_dump(), {}

        model.call_structured_exact.side_effect = respond
        with patch.object(sessions, '_assert_route_stable'), patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': str(enabled)}):
            rows = sessions.organize_checks(None, {'session_id': 'synthetic'}, raw=raw, user_id='author', llm_client=model)
        return rows, calls

    def test_three_object_types_keep_count_original_continuations_and_shared(self):
        for noun, field in (('用药', '给药频次'), ('收费', '计费时长'), ('检查检验', '报告时间')):
            with self.subTest(noun=noun):
                first = f'1. 核对{noun}名称。\n名称按作者登记原文核对。'
                second = f'2. 核对{noun}数量。'
                shared = f'“{field}”字段是指作者填写的原始值。'
                raw = f'检查项和判断规则：\n{first}\n{second}\n{shared}'
                for enabled in (0, 1):
                    rows, calls = self.organize(raw, ['名称', '数量'], enabled=enabled)
                    self.assertEqual([r['source_quote'] for r in rows], [first, second])
                    self.assertEqual([r['label'] for r in rows], ['名称', '数量'])
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(calls[0]['max_attempts'], 1)
                    for row in rows:
                        self.assertEqual(row['supplemental_source_quotes'], [shared])
                        self.assertIn(shared, row['instruction'])
                        self.assertIn(row['source_quote'], raw)

    def test_line_start_numbering_variants_and_markdown(self):
        for a, b in [('1.', '2.'), ('1、', '2、'), ('（1）', '（2）'), ('(1)', '(2)'),
                     ('①', '②'), ('（一）', '（二）'), ('### 1.', '### 2.'), ('**1.', '**2.'), ('- 1.', '- 2.')]:
            raw = f'{a} 核对名称。\n{b} 核对数量。'
            rows, _ = self.organize(raw, ['名称', '数量'])
            self.assertEqual([r['source_quote'] for r in rows], raw.splitlines())

    def test_decimal_date_and_dose_lines_are_continuations(self):
        raw = '1. 核对原文。\n3.5 mg为原文剂量。\n2026.11.13为登记日期。\n2026-11-13为登记日期。\n2. 核对登记。'
        rows, _ = self.organize(raw, ['原文', '登记'])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['source_quote'], raw[:raw.rfind('\n2.')])
        self.assertNotIn('supplemental_source_quotes', rows[0])

    def test_adjacent_ordinary_tail_stays_last_item_and_blank_tail_is_shared(self):
        first, second, tail = '1. 核对名称。', '2. 核对数量。', '保留作者写明的原始记录。'
        rows, _ = self.organize('\n'.join([first, second, tail]), ['名称', '数量'])
        self.assertEqual(rows[1]['source_quote'], second + '\n' + tail)
        self.assertNotIn('supplemental_source_quotes', rows[0])
        rows, _ = self.organize('\n'.join([first, second, '', tail]), ['名称', '数量'])
        self.assertEqual(rows[1]['source_quote'], second)
        self.assertTrue(all(r['supplemental_source_quotes'] == [tail] for r in rows))

    def test_prelude_is_shared_except_pure_title_and_tail_label_is_generic(self):
        prelude = '所有结果均保留原始出处。'
        tail = '备注：请保留作者写明的要求。'
        raw = f'{prelude}\n检查项：\n1. 核对名称。\n2. 核对数量。\n{tail}'
        rows, _ = self.organize(raw, ['名称', '数量'])
        for row in rows:
            self.assertEqual(row['supplemental_source_quotes'], [prelude, tail])
            self.assertNotIn('检查项：', row['instruction'])

    def test_names_fail_closed_to_original_prefix_without_retry_or_check_loss(self):
        raw = '1. 名称登记与提供的原始材料逐字一致。\n2. 数量应按作者要求判断。'
        errors = [json.JSONDecodeError('bad array', '[', 1), RuntimeError('provider unavailable')]
        for value, error in [([], None), (['只有一项'], None), (['x' * 13, '数量'], None),
                             ({'checks': []}, None), *[(None, e) for e in errors]]:
            with self.subTest(value=value, error=type(error).__name__):
                rows, calls = self.organize(raw, value, error)
                self.assertEqual(len(rows), 2)
                self.assertEqual(len(calls), 1)
                self.assertEqual(rows[0]['label'], '名称登记与提供的原始材料')
                self.assertEqual(rows[1]['label'], '数量应按作者要求判断。')
                self.assertTrue(all(1 <= len(r['label']) <= 12 for r in rows))

    def test_eight_numbered_items_keep_attached_supplement_original_as_shared(self):
        prelude = '每个结果都保留作者写明的原文。'
        numbered = [f'{i}. 核对作者写明的第{i}项要求。' for i in range(1, 9)]
        tail = '补充原文：' + '保留用户原文。' * 1200
        raw = '\n'.join([prelude, *numbered, tail])
        rows, calls = self.organize(raw, {'unusable_names': []})
        self.assertEqual(len(rows), 8)
        self.assertEqual([r['source_quote'] for r in rows], numbered)
        self.assertEqual(len(calls), 1)
        for row in rows:
            self.assertEqual(row['supplemental_source_quotes'], [prelude, tail])
            self.assertIn(prelude, row['instruction'])
            self.assertIn(tail, row['instruction'])

    def test_non_numbered_text_uses_existing_quote_retry_without_line_coverage(self):
        raw = '检查项和判断规则：\n核对名称。\n无编号的其他说明。'
        model = MagicMock()
        values = [dict(turn_type='checks', checks=[dict(label='名称', instruction='核对名称', source_quote='虚构')]),
                  dict(turn_type='checks', checks=[dict(label='名称', instruction='核对名称', source_quote='核对名称。')])]
        model.call_structured_exact.side_effect = [(v, {}) for v in values]
        with patch.object(sessions, '_assert_route_stable'):
            rows = sessions.organize_checks(None, {'session_id': 'synthetic'}, raw=raw, user_id='author', llm_client=model)
        self.assertEqual(len(rows), 1)
        self.assertEqual(model.call_structured_exact.call_count, 2)
        self.assertNotIn('coverage_errors', model.call_structured_exact.call_args.kwargs['context'])


class CheckNamesHTTPTests(unittest.TestCase):
    def run_names(self, outcome):
        route = ResolvedProvider(provider_id='names-' + uuid4().hex, provider_name='offline',
            api_base='http://127.0.0.1:9000/v1', api_key='offline-key', api_base_fingerprint='offline',
            model_id='offline-model', model_alias='offline-names', model_name='qwen3.6-35b-a3b',
            capability='chat', task_name=sessions.GENERAL_AUTHORING_TASK, config_version=1)
        client = LLMClient()
        client._http.close()
        client.settings = replace(client.settings, llm_retry_attempts=2, redis_url='')
        payloads = []

        def respond(request):
            payloads.append(json.loads(request.content))
            if isinstance(outcome, type) and issubclass(outcome, httpx.HTTPError):
                raise outcome('offline transport failure', request=request)
            if isinstance(outcome, tuple):
                return httpx.Response(outcome[0], json=outcome[1])
            return httpx.Response(200, json=dict(choices=[dict(finish_reason='stop',
                message=dict(content=outcome))], usage=dict(prompt_tokens=5, completion_tokens=3)))

        client._http = httpx.Client(transport=httpx.MockTransport(respond))
        self.addCleanup(client._http.close)
        with patch.object(sessions, '_assert_route_stable', return_value=route), \
             patch.object(client, '_record_attempt_audit'), patch('app.llm.client.time.sleep') as sleep, \
             patch('app.llm.client.get_effective_qwen36_thinking_mode', return_value=('disabled', 'test')):
            rows = sessions.organize_checks(None, {'session_id': 'synthetic'},
                raw='1. 核对名称。\n2. 核对数量。', user_id='author', llm_client=client)
        self.assertEqual(len(payloads), 1)
        sleep.assert_not_called()
        self.assertNotIn('tools', payloads[0])
        self.assertNotIn('response_format', payloads[0])
        self.assertNotIn('通用 Skill 或 Workflow 草稿', payloads[0]['messages'][0]['content'])
        return rows

    def test_real_client_accepts_bare_json_array_and_keeps_originals(self):
        rows = self.run_names('["名称", "数量"]')
        self.assertEqual([r['label'] for r in rows], ['名称', '数量'])
        self.assertEqual([r['source_quote'] for r in rows], ['1. 核对名称。', '2. 核对数量。'])

    def test_parse_schema_provider_and_transport_failures_make_one_post_then_fallback(self):
        for outcome in ('[', '{"labels":["名称","数量"]}', '["只有一项"]', '[13, "数量"]',
                        (400, {'error': 'unsupported response format'}),
                        (500, {'error': 'offline upstream error'}), httpx.ReadTimeout):
            with self.subTest(outcome=outcome):
                rows = self.run_names(outcome)
                self.assertEqual([r['label'] for r in rows], ['核对名称。', '核对数量。'])


if __name__ == '__main__':
    unittest.main()
