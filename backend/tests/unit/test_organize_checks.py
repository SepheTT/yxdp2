"""Creation checklist recovery uses synthetic text and an exact-route fake model."""
from copy import deepcopy
import unittest
from unittest.mock import MagicMock, patch

from app.services import authoring_form_compile_service as compile
from app.services import general_authoring_session_service as sessions
from app.schemas.authoring_form import AuthoringFormInput
from tests.unit.test_authoring_check_scope import catalog


class OrganizeChecksTests(unittest.TestCase):
    def organize(self, raw, replies, enabled):
        model = MagicMock()
        contexts = []
        schemas = []

        def respond(**kwargs):
            contexts.append(deepcopy(kwargs['context']))
            schemas.append(kwargs['output_model'].model_json_schema())
            reply = replies[min(len(contexts) - 1, len(replies) - 1)]
            # Exercise the same schema validation as the real structured client.
            return kwargs['output_model'].model_validate(deepcopy(reply)).model_dump(), {}

        model.call_structured_exact.side_effect = respond
        with patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': str(enabled)}), \
             patch.object(sessions, '_assert_route_stable'):
            result = sessions.organize_checks(None, {'session_id': 'synthetic'}, raw=raw, user_id='author', llm_client=model)
        return result, contexts, schemas

    def reply(self, *quotes, **extra):
        return dict(turn_type='checks', checks=[dict(label=f'检查{i}', instruction='核对名称',
            source_quote=quote, **extra) for i, quote in enumerate(quotes, 1)])

    def test_punctuation_width_quotes_and_whitespace_restore_literal_source(self):
        raw = '核对“甲名称”：规格（Ａ）；\n核对「乙名称」、编号。'
        for enabled in (0, 1):
            with self.subTest(enabled=enabled):
                rows, contexts, _ = self.organize(raw, [self.reply('核对"甲名称":规格(A);核对"乙名称",编号.')], enabled)
                self.assertEqual(rows[0]['source_quote'], raw)
                self.assertEqual(len(contexts), 1)

    def test_quote_joining_two_places_must_be_repaired_as_independent_ranges(self):
        raw = '检查一：核对名称。\n检查二：核对编号。\n\n检查一的补充说明：名称须与登记一致。'
        joined = '检查一：核对名称。\n\n检查一的补充说明：名称须与登记一致。'
        for enabled in (0, 1):
            with self.subTest(enabled=enabled):
                fixed = self.reply('检查一：核对名称。', '检查二：核对编号。')
                fixed['checks'][0]['supplemental_source_quotes'] = ['检查一的补充说明：名称须与登记一致。']
                rows, contexts, _ = self.organize(raw, [self.reply(joined), fixed], enabled)
                self.assertEqual(rows[0]['source_quote'], '检查一：核对名称。')
                self.assertEqual(rows[0]['supplemental_source_quotes'], ['检查一的补充说明：名称须与登记一致。'])
                self.assertEqual(len(contexts), 2)
        # Every part must be found; one invented part still fails after the single retry.
        with self.assertRaises(sessions.AuthoringError) as caught:
            self.organize(raw, [self.reply('检查一：核对名称。\n原文没有的一段话。')], 1)
        self.assertEqual(caught.exception.reason_code, 'checks_source_quote_invalid')

    def test_packet_fields_absent_from_schema_and_invalid_extras_ignored(self):
        extra = dict(local_instructions=123, focus_fields='bad', references='bad', local_rule_ids=123,
                     aspects='bad', input_scope='bad', basis_policy='model-invented')
        for enabled in (0, 1):
            with self.subTest(enabled=enabled):
                rows, contexts, schemas = self.organize('核对名称', [self.reply('核对名称', **extra)], enabled)
                self.assertTrue(set(extra).isdisjoint(rows[0]))
                item_schema = schemas[0]['$defs'][schemas[0]['properties']['checks']['items']['$ref'].split('/')[-1]]
                self.assertTrue(set(extra).isdisjoint(item_schema['properties']))
                self.assertEqual(len(contexts), 1)

    def test_retry_has_item_reasons_and_then_accepts(self):
        for enabled in (0, 1):
            with self.subTest(enabled=enabled):
                rows, contexts, _ = self.organize('核对名称；核对编号',
                    [self.reply('核对名称', '不存在的原话'), self.reply('核对名称', '核对编号')], enabled)
                self.assertEqual(len(rows), 2)
                self.assertEqual(len(contexts), 2)
                self.assertEqual(contexts[1]['quote_errors'], [dict(item=2, reason_code='source_quote_not_found', source_quote='不存在的原话')])
                self.assertEqual(contexts[1]['previous_checks'][1]['source_quote'], '不存在的原话')
                self.assertEqual(contexts[1]['user_requirement'], '核对名称；核对编号')

    def test_long_eight_item_input_restores_only_each_source_span(self):
        quotes = [f'核对第{i}项“名称”：要求（Ａ）；' + '保留用户明确写出的判断条件和对应编号。' * 8 for i in range(1, 9)]
        raw = '\n'.join(quotes) + '\n结果保留原文。'
        self.assertGreater(len(raw), 1300)
        replies = self.reply(*(quote.replace('“', '"').replace('”', '"').replace('：', ':') for quote in quotes))
        replies['shared_source_quotes'] = ['结果保留原文。']
        for enabled in (0, 1):
            with self.subTest(enabled=enabled):
                rows, contexts, _ = self.organize(raw, [replies], enabled)
                self.assertEqual([row['source_quote'] for row in rows], quotes)
                self.assertEqual(len(contexts), 1)

    def test_repeated_exact_quote_requires_unique_source_context(self):
        with self.assertRaises(sessions.AuthoringError) as caught:
            self.organize('核对名称；核对名称', [self.reply('核对名称')], 1)
        self.assertIn('source_quote_ambiguous', caught.exception.detail)

    def test_missing_ambiguous_overlapping_and_empty_quotes_fail_after_one_retry(self):
        for enabled in (0, 1):
            for raw, quote, reason in [('核对名称', '另一原话', 'source_quote_not_found'),
                    ('核对：名称；核对:名称', '核对 : 名称', 'source_quote_ambiguous'),
                    ('ＡＡＡ', 'A A', 'source_quote_ambiguous'),
                    ('核对名称', ' \n', 'source_quote_not_found'),
                    ('核对名称', '', 'source_quote_not_found')]:
                with self.subTest(enabled=enabled, reason=reason, quote=quote):
                    calls = []
                    def respond(**kwargs):
                        calls.append(kwargs)
                        return kwargs['output_model'].model_validate(self.reply(quote)).model_dump(), {}
                    model = MagicMock(); model.call_structured_exact.side_effect = respond
                    with patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': str(enabled)}), \
                         patch.object(sessions, '_assert_route_stable'), self.assertRaises(sessions.AuthoringError) as caught:
                        sessions.organize_checks(None, {'session_id': 'synthetic'}, raw=raw, user_id='author', llm_client=model)
                    self.assertEqual(len(calls), 2)
                    self.assertEqual(caught.exception.reason_code, 'checks_source_quote_invalid')
                    self.assertIn(reason, caught.exception.detail)
                    self.assertIn('第 1 项', caught.exception.detail)

    def test_failure_logs_codes_without_source_and_prepare_preserves_detail(self):
        from tests.support.old_form_freeze import lift_old_form_freeze; lift_old_form_freeze(self)
        raw = '合成私有标记：核对名称'
        form = AuthoringFormInput(name='名称', purpose='用途', input='文字', output='结果', checks=raw, processing='table')
        row = dict(form_draft_id='form', owner_user_id='author', revision=0, state='editing',
                   form_json=form.model_dump(), generation_json={'generations': []})
        model = MagicMock(); model.call_structured_exact.return_value = (self.reply('虚构原话'), {})
        def persist(conn, *, generation, **kwargs):
            row['generation_json']['generations'] = [deepcopy(generation)]
        with patch.object(compile.forms, '_owned', return_value=row), patch.object(compile, 'fetch_one', return_value=row), \
             patch.object(compile.forms, 'fetch_one', return_value={'child_exists': 1}), \
             patch.object(compile.forms, 'validate_file_references'), patch.object(sessions, '_brief_catalog', return_value=catalog()), \
             patch.object(compile, '_persist', side_effect=persist), patch.object(compile.apply_owner, '_resolve_resources', return_value=[]), \
             patch.object(compile, 'read_assets', return_value=([], [], [])), patch.object(sessions, '_resolve_route'), \
             patch.object(sessions, 'route_provenance', return_value={}), patch.object(sessions, '_assert_route_stable'), \
             self.assertLogs(compile.__name__, level='WARNING') as logs:
            first = compile.prepare_form(MagicMock(), form_draft_id='form', expected_revision=0, user_id='author', llm_client=model)
            second = compile.prepare_form(MagicMock(), form_draft_id='form', expected_revision=0, user_id='author', llm_client=model)
        self.assertEqual(first['checks_status'], 'failed')
        self.assertEqual(first['checks_error'], second['checks_error'])
        for message in (first['checks_error'], '\n'.join(logs.output)):
            self.assertIn('checks_source_quote_invalid', message)
        self.assertEqual(row['form_json']['checks'], raw)  # Source stays on the requirement card.
        self.assertNotIn(raw, '\n'.join(logs.output))
        self.assertIn('虚构原话', first['checks_error'])  # The author can see which returned quote failed.
        self.assertNotIn('虚构原话', '\n'.join(logs.output))
        self.assertIn('第 1 项', first['checks_error'])
        self.assertIn('原文已保留', first['checks_error'])
        self.assertIn('AuthoringError', '\n'.join(logs.output))
        self.assertEqual(model.call_structured_exact.call_count, 2)


if __name__ == '__main__':
    unittest.main()
