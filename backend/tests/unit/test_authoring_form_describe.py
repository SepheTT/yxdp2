"""Form "describe first" uses synthetic text and an exact-route fake model; no form or draft is written."""
from tests.support import test_env  # noqa: F401
from collections import Counter
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.general_authoring import router
from app.schemas.auth import CurrentUser
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput, FormDescribeOutput, WorkspaceDescribeOutput
from app.services import authoring_form_describe_service as describe
from app.services import general_authoring_session_service as sessions
from app.services.authoring_form_service import AuthoringFormError

RAW = '每天处理一份出院小结。逐条看诊断和用药是否对得上\n结果给科室主任看，列出问题和原文位置'


def reply(processing='material', multi_step=False, name='出院小结核对', **sections):
    return dict(processing=processing, multi_step=multi_step, name=name, sections=sections)


class DescribeTests(unittest.TestCase):
    def test_workspace_material_organization_requires_unique_original_words(self):
        cases = {
            'one_file': '读完整份说明书，列出原文位置',
            'document_parts': '按这份文档各章分别整理，最后合并',
            'files_separate': '每份文件单独整理，最后汇总',
            'files_together': '把这些文件合在一起写一份说明',
            'ambiguous': '把这几份材料整理一下',
        }
        for kind, raw in cases.items():
            with self.subTest(kind=kind):
                output = reply(purpose=[raw])
                output['material_organization'] = dict(kind=kind, quote=raw)
                result, calls = self.run_describe(raw, [output], workspace=True)
                self.assertEqual(result['material_organization'], output['material_organization'])
                self.assertEqual(len(calls), 1)
                rejected, _ = self.run_describe(raw + '。' + raw, [output], workspace=True)
                self.assertNotIn('material_organization', rejected)
                legacy, _ = self.run_describe(raw, [output])
                self.assertNotIn('material_organization', legacy)

    def test_workspace_run_questions_keep_good_items_without_retrying_the_understanding(self):
        raw = '读一份住院病历写报告。本月名单由使用者每次运行时填写，一行一个药名。第二部分逐一评价名单内药品。'
        output = reply(processing='encounter', purpose=[raw])
        good = dict(label='本月名单', source_quote='本月名单由使用者每次运行时填写', name_list=True, list_section='逐一评价')
        output['run_questions'] = [good, dict(label='超' * 31, source_quote='一行一个药名'),
                                   dict(label='没有原句'), 'not a question',
                                   dict(good, label='额外字段', source_quote='第二部分逐一评价名单内药品', unknown=1)]
        result, calls = self.run_describe(raw, [output], workspace=True)
        self.assertEqual(len(calls), 1)
        self.assertFalse(result['fallback'])
        self.assertEqual([item['label'] for item in result['run_questions']], ['本月名单', '额外字段'])
        self.assertIn('run_questions', calls[0]['instruction'])
        legacy, _ = self.run_describe(raw, [output])
        self.assertNotIn('run_questions', legacy)
        failed, _ = self.run_describe(raw, [RuntimeError('down')] * 2, workspace=True)
        self.assertNotIn('run_questions', failed)

    def test_writing_identify_locates_each_run_question_once(self):
        from app.services.authoring_workspace_writing import run_questions

        text = '本月名单由使用者每次运行时填写。本月名单由使用者每次运行时填写。科室由使用者选择。'
        kept = run_questions(text, [
            dict(label='本月名单', source_quote='本月名单由使用者每次运行时填写', name_list=True, list_section='评价'),
            dict(label='科室', source_quote='科室由使用者选择', name_list=True, list_section='评价'),
            dict(label='科室', source_quote='科室由使用者选择'),
            dict(label='', source_quote='科室由使用者选择'),
            dict(label='空原句', source_quote=''),
        ], ['评价', '其他'])
        # The repeated sentence is ambiguous and dropped; a duplicate name is dropped.
        self.assertEqual(kept, [dict(label='科室', source_quote='科室由使用者选择', name_list=True, list_section='评价')])
        self.assertEqual(run_questions(text, [dict(label='科室', source_quote='科室由使用者选择', name_list=True,
                                                   list_section='评价')], ['评价', '评价'])[0]['list_section'], '')
        self.assertEqual(run_questions(text, None, []), [])

    def test_document_columns_stop_before_the_next_instruction(self):
        from app.services.authoring_workspace_document import _row_shape

        shape = _row_shape('每项一行，列为名称、规格，不要改写原文。')
        self.assertEqual([field['label'] for field in shape['fields']], ['名称', '规格'])

    def test_file_prefills_only_explicit_input_policy_and_columns(self):
        from app.services.authoring_workspace_document import identify

        explicit = '每次从资料库选一份说明书。请读完整份材料。每项一行，列为项目、原文写法、原文位置。'
        ambiguous = '处理一份说明书。请读完整份材料。不要列为甲、乙。'
        for text in (explicit, ambiguous):
            with self.subTest(text=text):
                form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=text))
                suggestion = dict(processing='material', sections={}, material_input={
                    'source': 'selected' if text == explicit else 'per_run',
                    'source_quote': '每次从资料库选一份说明书' if text == explicit else '处理一份说明书'})
                _, state = identify(form, suggestion)
                config = state['adapter_draft']
                if text == explicit:
                    self.assertEqual(config['policy'], 'per_run')
                    self.assertEqual([field['label'] for field in config['suggested_shape']['fields']],
                                     ['项目', '原文写法', '原文位置'])
                else:
                    self.assertNotIn('policy', config)
                    self.assertNotIn('suggested_shape', config)

    def test_batch_plan_cannot_silently_drop_a_trailing_requested_action(self):
        raw = '这张表每行按已发布技能查一遍，最后按科室汇总，再给医生发消息'
        output = dict(processing='table',multi_step=True,name='逐行检查',sections=dict(purpose=[raw]),
            batch_plan=dict(object_kind='table',grouping='row',child_query='每行按已发布技能查一遍',
                summary_requirement='最后按科室汇总',unsupported_reason=''))
        result, calls = self.run_describe(raw,[output])
        self.assertIn('再给医生发消息',result['batch_plan']['unsupported_reason'])
        self.assertIn('未安排',result['batch_plan']['unsupported_reason'])
        self.assertEqual(len(calls),1,'source coverage must not spend another model call')
        supported = raw.removesuffix('，再给医生发消息')
        output['sections']={'purpose':[supported]}
        result,_=self.run_describe(supported,[output])
        self.assertEqual(result['batch_plan']['unsupported_reason'],'')

    def run_describe(self, raw, replies, *, workspace=False):
        model = MagicMock()
        contexts = []

        def respond(**kwargs):
            contexts.append(deepcopy(kwargs['context']))
            reply_ = replies[min(len(contexts) - 1, len(replies) - 1)]
            if isinstance(reply_, Exception):
                raise reply_
            # Same schema validation as the real structured client.
            return kwargs['output_model'].model_validate(deepcopy(reply_)).model_dump(), {}

        model.call_structured_exact.side_effect = respond
        with patch.object(sessions, '_assert_route_stable', return_value='route') as route:
            result = describe.draft_form_from_text(None, text=raw, user_id='author', llm_client=model, workspace=workspace)
        route.assert_called_once()
        for call in model.call_structured_exact.call_args_list:
            self.assertIs(call.kwargs['output_model'], WorkspaceDescribeOutput if workspace else FormDescribeOutput)
            self.assertEqual(call.kwargs['task_name'], sessions.GENERAL_AUTHORING_TASK)
            self.assertEqual(call.kwargs['resolved'], 'route')
        return result, contexts

    def test_walkthrough_excerpt_exact_quotes_locate_but_rewrites_do_not(self):
        # Only the excerpt supplied in the bug report, not the unavailable full input or historical model output.
        raw = '每次选一份住院病历，帮我检查质子泵抑制剂（PPI）的使用：只列有问题的地方和病历原文位置。'
        result, _ = self.run_describe(raw, [reply(processing='encounter',
            input=['每次选一份住院病历'], checks=['帮我检查质子泵抑制剂(PPI)的使用'],
            output=['只列有问题的地方和病历原文位置'])])
        self.assertFalse(result['fallback'])
        rewritten, _ = self.run_describe(raw, [reply(checks=['审查抑酸药合理性'])])
        self.assertEqual(rewritten['fallback_reason'], 'quote_unlocated')

    def test_EX001_input_output_misplaced_in_purpose_are_reassigned_before_creation(self):
        raw = '我是医院药师，输入药品名称、厂家和特殊人群，请只依据本品说明书回答是否能用、如何用。每条结论必须给原文和页码。'
        result, contexts = self.run_describe(raw, [reply(purpose=[raw]), reply(
            purpose=['我是医院药师'], input=['输入药品名称、厂家和特殊人群'],
            basis=['请只依据本品说明书'], output=['回答是否能用、如何用', '每条结论必须给原文和页码'])])
        self.assertEqual(len(contexts), 2)
        self.assertIn('输入药品名称', result['sections']['input'])
        self.assertIn('回答是否能用', result['sections']['output'])
        self.assertNotIn('输入药品名称', result['sections']['purpose'])

    def test_deliverable_in_input_is_pointed_out_in_existing_correction(self):
        raw = '读取用户提供的CSV表格，保留金额不少于10的行，并将筛选结果交付为CSV文件。只整理创建要求，先不要发布。'
        wrong = reply(processing='table', purpose=['读取用户提供的CSV表格'],
            input=['并将筛选结果交付为CSV文件'], checks=['保留金额不少于10的行'],
            notes=['只整理创建要求，先不要发布'])
        right = reply(processing='table', input=['读取用户提供的CSV表格'],
            output=['并将筛选结果交付为CSV文件'], checks=['保留金额不少于10的行'],
            notes=['只整理创建要求，先不要发布'])
        result, contexts = self.run_describe(raw, [wrong, right])
        self.assertEqual(len(contexts), 2)
        self.assertIn('output', contexts[1]['misplaced_sections'])
        self.assertTrue(any('并将筛选结果交付为CSV文件' in q for q in contexts[1]['misplaced_source_quotes']['output']))
        self.assertTrue(any('读取用户提供的CSV表格' in q for q in contexts[1]['misplaced_source_quotes']['input']))
        self.assertIn('用户提供的CSV表格', result['sections']['input'])
        self.assertIn('交付为CSV文件', result['sections']['output'])

    def test_original_repeat_with_only_input_missing_is_corrected(self):
        raw = '读取用户提供的CSV表格，保留金额不少于10的行，并将筛选结果交付为CSV文件。只整理创建要求，先不要发布。'
        result, contexts = self.run_describe(raw, [
            reply(processing='table', purpose=['读取用户提供的CSV表格'],
                checks=['保留金额不少于10的行'], output=['并将筛选结果交付为CSV文件']),
            reply(processing='table', input=['读取用户提供的CSV表格'],
                checks=['保留金额不少于10的行'], output=['并将筛选结果交付为CSV文件']),
        ])
        self.assertEqual(len(contexts), 2)
        self.assertEqual(contexts[1]['misplaced_sections'], ['input'])
        self.assertIn('用户提供的CSV表格', result['sections']['input'])

    def test_provided_results_file_does_not_invent_an_output_requirement(self):
        raw = '读取用户提供的检验结果CSV文件。'
        result, contexts = self.run_describe(raw, [reply(purpose=[raw]), reply(input=[raw])])
        self.assertEqual(len(contexts), 2)
        self.assertEqual(contexts[1]['misplaced_sections'], ['input'])
        self.assertEqual(result['sections']['output'], '')

    def test_provided_files_are_input_across_objects_and_formats(self):
        for subject, format_ in [('用药记录', 'CSV'), ('收费记录', 'Excel'), ('检查检验记录', 'PDF')]:
            with self.subTest(subject=subject):
                source = f'读取用户提供的{format_}文件中的{subject}'
                delivery = '将整理结果导出为文件'
                raw = source + '，' + delivery + '。'
                result, contexts = self.run_describe(raw, [
                    reply(purpose=[source], output=[delivery]),
                    reply(input=[source], output=[delivery]),
                ])
                self.assertEqual(len(contexts), 2)
                self.assertTrue(any(source in q for q in contexts[1]['misplaced_source_quotes']['input']))
                self.assertIn(source, result['sections']['input'])

    def test_file_direction_is_explained_before_the_first_model_call(self):
        _, contexts = self.run_describe('读取文件并整理', [reply(purpose=['读取文件并整理'])])
        guides = {g['key']: g['hint'] for g in contexts[0]['section_guide']}
        self.assertIn('用户提供的文件', guides['input'])
        self.assertIn('交付', guides['output'])
        self.assertIn('导出', guides['output'])

    def test_headings_and_list_markers_go_with_the_text_they_head(self):
        # A prompt pasted from another tool: headings and "- " markers are not part of any quote.
        raw = '# Role\n你是一位药师。\n**核心身份定位**\n- 熟练掌握指南。\n- 熟悉流程。\n其他说明一句。\n# Workflow\n1. **解析药物**：识别药名。'
        result, _ = self.run_describe(raw, [reply(purpose=['你是一位药师。', '熟练掌握指南。', '熟悉流程。'],
                                                 steps=['**解析药物**：识别药名。'])])
        sections = result['sections']
        self.assertEqual(sections['purpose'], '# Role\n你是一位药师。\n**核心身份定位**\n- 熟练掌握指南。\n- 熟悉流程。')
        self.assertEqual(sections['steps'], '# Workflow\n1. **解析药物**：识别药名。')
        # Only real leftover words reach notes, not bare headings or "- -" lines.
        self.assertEqual(sections['notes'], '其他说明一句。')

    def test_sections_are_verbatim_spans_in_source_order(self):
        result, contexts = self.run_describe(RAW, [reply(
            purpose=['每天处理一份出院小结'], checks=['逐条看诊断和用药是否对得上'],
            output=['列出问题和原文位置', '结果给科室主任看'])])
        self.assertEqual(len(contexts), 1)
        self.assertEqual(contexts[0]['user_text'], RAW)
        sections = result['sections']
        # Punctuation between spans stays with the sentence before it; spans join in source order.
        self.assertEqual(sections['purpose'], '每天处理一份出院小结。')
        self.assertEqual(sections['checks'], '逐条看诊断和用药是否对得上')
        self.assertEqual(sections['output'], '结果给科室主任看，\n列出问题和原文位置')
        self.assertEqual(sections['notes'], '')
        self.assertEqual(result['empty_sections'], ['input', 'steps', 'basis', 'notes'])
        self.assertEqual((result['processing'], result['multi_step'], result['name'], result['fallback'], result['fallback_reason']),
                         ('material', False, '出院小结核对', False, None))

    def test_typography_and_whitespace_differences_restore_the_original_span(self):
        raw = '核对“名称”：规格（Ａ）；\n  其余照常'
        result, contexts = self.run_describe(raw, [reply(checks=['核对"名称":规格(A);'], notes=['其余照常'])])
        self.assertEqual(len(contexts), 1)
        self.assertEqual(result['sections']['checks'], '核对“名称”：规格（Ａ）；')
        self.assertEqual(result['sections']['notes'], '其余照常')

    def test_uncovered_text_goes_to_notes_in_order(self):
        raw = '甲段内容。乙段内容。丙段内容。'
        result, _ = self.run_describe(raw, [reply(purpose=['甲段内容'], notes=['丙段内容'])])
        self.assertEqual(result['sections']['purpose'], '甲段内容。')
        self.assertEqual(result['sections']['notes'], '乙段内容。\n丙段内容。')
        self.assertFalse(result['fallback'])

    def test_nothing_placed_puts_the_whole_text_in_notes(self):
        result, _ = self.run_describe(RAW, [reply()])
        self.assertEqual(result['sections']['notes'], RAW)
        self.assertEqual(result['empty_sections'], ['purpose', 'input', 'checks', 'steps', 'output', 'basis'])
        self.assertFalse(result['fallback'])

    def test_no_non_whitespace_character_is_lost_or_added(self):
        # Promise is about non-whitespace text only: spans are joined with line breaks and
        # whitespace between spans may be dropped.
        def visible(text):
            return Counter(c for c in text if not c.isspace())
        raw = RAW + '\n  说明：“甲”与"乙"、（丙）都要看。 '
        for quoted in (dict(purpose=['每天处理一份出院小结'], output=['结果给科室主任看']),
                       dict(purpose=['甲'], checks=['乙'], output=['丙']), {}):
            with self.subTest(quoted=quoted):
                result, _ = self.run_describe(raw, [reply(**quoted)])
                self.assertFalse(result['fallback'])
                self.assertEqual(visible(''.join(result['sections'].values())), visible(raw))

    def test_quotes_and_brackets_stay_with_the_span_they_belong_to(self):
        cases = [
            ('甲"乙"', dict(purpose=['甲'], output=['乙']), dict(purpose='甲', output='"乙"')),
            ('甲“乙”', dict(purpose=['甲'], output=['乙']), dict(purpose='甲', output='“乙”')),
            ("甲'乙'", dict(purpose=['甲'], output=['乙']), dict(purpose='甲', output="'乙'")),
            ('甲‘乙’', dict(purpose=['甲'], output=['乙']), dict(purpose='甲', output='‘乙’')),
            ('"甲"乙', dict(purpose=['甲'], output=['乙']), dict(purpose='"甲"', output='乙')),
            ('“甲”，乙。', dict(purpose=['甲'], output=['乙']), dict(purpose='“甲”，', output='乙。')),
            ('甲（乙）', dict(purpose=['甲'], output=['乙']), dict(purpose='甲', output='（乙）')),
            ('甲「乙」', dict(purpose=['甲'], output=['乙']), dict(purpose='甲', output='「乙」')),
        ]
        for raw, quoted, expected in cases:
            with self.subTest(raw=raw):
                sections, errors = describe.place_sections(raw, quoted)
                self.assertEqual(errors, [])
                self.assertEqual({k: sections[k] for k in expected}, expected)
                self.assertEqual(sections['notes'], '')

    def test_bad_quotes_retry_with_reasons_then_accept(self):
        raw = '甲段内容。乙段内容。'
        for first, error in ((reply(purpose=['原文没有这句']), dict(section='purpose', item=1, reason_code='source_quote_not_found')),
                             (reply(purpose=['甲段内容。乙'], notes=['乙段内容']), dict(section='notes', item=1, reason_code='source_quote_overlap'))):
            with self.subTest(error=error['reason_code']):
                result, contexts = self.run_describe(raw, [first, reply(purpose=['甲段内容'], notes=['乙段内容'])])
                self.assertEqual(len(contexts), 2)
                self.assertEqual(contexts[1]['quote_errors'], [error])
                self.assertEqual({k: v for k, v in contexts[1]['previous_sections'].items() if v}, first['sections'])
                self.assertEqual(contexts[1]['user_text'], raw)
                self.assertEqual(result['sections']['purpose'], '甲段内容。')
                self.assertFalse(result['fallback'])

    def test_overlapping_quotes_are_rejected(self):
        raw = '甲段内容很长。乙段内容。'
        _, errors = describe.place_sections(raw, dict(purpose=['甲段内容很长'], checks=['内容很长。乙段']))
        self.assertEqual(errors, [dict(section='checks', item=1, reason_code='source_quote_overlap')])
        # The same span in two sections is an overlap too.
        _, errors = describe.place_sections(raw, dict(purpose=['乙段内容'], notes=['乙段内容']))
        self.assertEqual([e['reason_code'] for e in errors], ['source_quote_overlap'])

    def test_repeated_quotes_take_successive_free_occurrences(self):
        # Long instructions repeat the same wording (two tables with the same column hint).
        raw = '甲表：包含序号、科室。\n乙表：包含序号、科室。\n注意核对'
        sections, errors = describe.place_sections(raw, dict(
            output=['甲表：', '包含序号、科室', '乙表：', '包含序号、科室'], checks=['注意核对']))
        self.assertEqual(errors, [])
        self.assertEqual(sections['output'], '甲表：\n包含序号、科室。\n乙表：\n包含序号、科室。')
        self.assertEqual(sections['notes'], '')
        # A repeat with no free occurrence left is skipped and its text stays in notes.
        sections, errors = describe.place_sections('甲甲', dict(purpose=['甲'], checks=['甲'], output=['甲']))
        self.assertEqual(errors, [dict(section='output', item=1, reason_code='source_quote_ambiguous')])
        self.assertEqual((sections['purpose'], sections['checks']), ('甲', '甲'))

    def test_quotes_still_bad_after_retry_keep_the_placed_ones(self):
        raw = '甲段内容很长。乙段内容。丙段内容。'
        result, contexts = self.run_describe(raw, [reply(purpose=['甲段内容很长'], checks=['内容很长。乙段', '丙段内容'])] * 2)
        self.assertEqual(len(contexts), 2)
        self.assertFalse(result['fallback'])
        self.assertEqual(result['sections']['purpose'], '甲段内容很长。')
        self.assertEqual(result['sections']['checks'], '丙段内容。')
        self.assertEqual(result['sections']['notes'], '乙段内容。')

    def test_still_invalid_after_retry_falls_back_to_purpose(self):
        result, contexts = self.run_describe(RAW, [reply(processing='table', multi_step=True, purpose=['不存在的话'])])
        self.assertEqual(len(contexts), 2)
        self.assertEqual((result['fallback'], result['fallback_reason']), (True, 'quote_unlocated'))
        self.assertEqual(result['sections']['purpose'], RAW)
        self.assertEqual(result['empty_sections'], ['input', 'checks', 'steps', 'output', 'basis', 'notes'])
        self.assertEqual((result['processing'], result['multi_step']), ('table', True))

    def test_multi_step_and_processing_pass_through(self):
        result, _ = self.run_describe(RAW, [reply(processing='encounter', multi_step=True, purpose=[RAW])])
        self.assertEqual((result['processing'], result['multi_step']), ('encounter', True))
        self.assertEqual(result['sections']['purpose'], RAW)

    def test_long_name_is_truncated_to_twenty_characters_on_one_line(self):
        result, _ = self.run_describe(RAW, [reply(name='一二三四五六七八九十\n一二三四五六七八九十多出来的字', purpose=[RAW])])
        self.assertEqual(result['name'], '一二三四五六七八九十 一二三四五六七八九')
        self.assertEqual(len(result['name']), describe.NAME_MAX_CHARS)

    def test_model_failure_falls_back_to_purpose_and_logs_no_text(self):
        secret = '模型输出里的原文片段'
        for exc in (RuntimeError(secret), None):
            with self.subTest(exc=type(exc).__name__), self.assertLogs(describe.logger, 'WARNING') as logs:
                replies = [exc] if exc else [dict(processing='other', multi_step=False, name='', sections={})]
                result, contexts = self.run_describe(RAW, replies)
                self.assertEqual(len(contexts), 1)
                self.assertEqual((result['fallback'], result['fallback_reason']), (True, 'model_failed'))
                self.assertEqual(result['sections']['purpose'], RAW)
                self.assertEqual(result['empty_sections'], ['input', 'checks', 'steps', 'output', 'basis', 'notes'])
                self.assertEqual((result['processing'], result['multi_step'], result['name']), ('material', False, ''))
                self.assertNotIn(secret, '\n'.join(logs.output))
                self.assertNotIn(RAW, '\n'.join(logs.output))
                self.assertIn('reason_code=' + ('form_describe_failed' if exc else 'form_describe_output_invalid'), '\n'.join(logs.output))

    def test_model_failure_on_retry_keeps_first_suggestion_type_and_name(self):
        with self.assertLogs(describe.logger, 'WARNING'):
            result, contexts = self.run_describe(RAW, [reply(processing='table', name='表格核对', purpose=['不存在的话']),
                                                       RuntimeError('boom')])
        self.assertEqual(len(contexts), 2)
        self.assertEqual((result['fallback_reason'], result['processing'], result['name']), (None, 'table', '表格核对'))
        self.assertFalse(result['fallback'])
        self.assertEqual(result['sections']['notes'], RAW)

    def test_correction_failure_preserves_first_placed_sections_and_grounded_intent(self):
        cases = [
            ('检查材料，逐项核对。另有备注。', 'material', 'checking', '检查材料，逐项核对。'),
            ('根据住院病历写说明。另有备注。', 'encounter', 'writing', '根据住院病历写说明。'),
            ('这份表格逐行核对费用。另有备注。', 'table', 'checking', '这份表格逐行核对费用。'),
        ]
        for raw, processing, kind, quote in cases:
            first = reply(processing=processing, purpose=[quote], checks=['不在原话中的片段'])
            first.update(task_intent=dict(kind=kind, source_quotes=[quote]), writing_sections=[])
            if kind == 'writing':
                first['writing_sections'] = [dict(title='正文', requirement='按已记载内容组织说明', source_quotes=[quote])]
            invalid = deepcopy(first)
            invalid['processing'] = 'invalid'
            for failure in (json.JSONDecodeError('synthetic', 'secret', 0), invalid, RuntimeError('secret')):
                with self.subTest(processing=processing, failure=type(failure).__name__), \
                        self.assertLogs(describe.logger, 'WARNING') as logs:
                    result, contexts = self.run_describe(raw, [first, failure])
                expected, _ = describe.place_sections(raw, first['sections'])
                self.assertEqual(result['sections'], expected)
                self.assertEqual(result['writing_sections'], first['writing_sections'])
                self.assertEqual(result['task_intent']['kind'], kind)
                self.assertFalse(result['fallback'])
                self.assertEqual(len(contexts), 2)
                self.assertIn('correction_not_applied', '\n'.join(logs.output))
                self.assertIn('source_id=general_authoring:form_describe_', '\n'.join(logs.output))
                self.assertNotIn('secret', '\n'.join(logs.output))

    def test_correction_failure_still_filters_ungrounded_intent_and_chapters(self):
        first = reply(processing='encounter', purpose=['不存在的片段'])
        first.update(task_intent=dict(kind='writing', source_quotes=['不存在的依据']),
            writing_sections=[dict(title='正文', requirement='整理内容', source_quotes=['不存在的依据'])])
        with self.assertLogs(describe.logger, 'WARNING'):
            result, _ = self.run_describe(RAW, [first, RuntimeError('synthetic')])
        self.assertFalse(result['fallback'])
        self.assertEqual(result['sections']['notes'], RAW)
        self.assertEqual(result['task_intent']['kind'], 'clarify')
        self.assertEqual(result['writing_sections'], [])

    def test_overlapping_first_writing_suggestion_keeps_all_four_chapters_on_correction_failure(self):
        # Overlap shape observed in baseline-capture.json; correction failures are synthetic.
        raw = '根据住院病历写一份药历，包括基本信息、用药经过、药学监护要点和出院用药指导'
        first = reply(processing='encounter', name='住院病历药历撰写',
            purpose=['根据住院病历写一份药历'], input=['根据住院病历'],
            output=['写一份药历，包括基本信息、用药经过、药学监护要点和出院用药指导'])
        first.update(task_intent=dict(kind='writing', source_quotes=['根据住院病历写一份药历']),
            writing_sections=[dict(title=title, requirement='按原文整理' + title, source_quotes=[title])
                for title in ('基本信息', '用药经过', '药学监护要点', '出院用药指导')])
        invalid = deepcopy(first)
        invalid['writing_sections'][0].pop('title')
        for failure in (json.JSONDecodeError('synthetic', '', 0), invalid):
            with self.subTest(failure=type(failure).__name__), self.assertLogs(describe.logger, 'WARNING'):
                result, contexts = self.run_describe(raw, [first, failure])
            self.assertEqual(len(contexts), 2)
            self.assertEqual(result['writing_sections'], first['writing_sections'])
            self.assertEqual(result['task_intent']['kind'], 'writing')
            self.assertFalse(result['fallback'])
            self.assertEqual(Counter(''.join(result['sections'].values())), Counter(raw))
            self.assertEqual(result['sections'], describe.place_sections(raw, first['sections'])[0])

    def test_input_limits_fail_before_any_model_call(self):
        model = MagicMock()
        for text, code in (('  \n ', 'form_describe_text_empty'), ('a' * (describe.DESCRIBE_TEXT_MAX_BYTES + 1), 'form_describe_text_too_large'),
                           ('含\x00字符', 'form_text_invalid_character')):
            with self.subTest(code=code), self.assertRaises(AuthoringFormError) as caught:
                describe.draft_form_from_text(None, text=text, user_id='author', llm_client=model)
            self.assertEqual(caught.exception.code, code)
        model.call_structured_exact.assert_not_called()

    def test_writing_suggestions_use_one_describe_and_keep_verbatim_sections_separate(self):
        raw = '根据住院病历写一份出院小结'
        output = reply(processing='encounter', name='出院小结', purpose=[raw])
        output.update(task_intent=dict(kind='writing', source_quotes=[raw]), writing_sections=[
            dict(title='住院经过', requirement='按病历记载整理本次住院的主要经过', source_quotes=[raw]),
            dict(title='出院安排', requirement='只整理原文已记载的出院安排，未找到时如实说明', source_quotes=[raw])])
        result, contexts = self.run_describe(raw, [output])
        self.assertEqual(len(contexts), 1)
        self.assertEqual(result['writing_sections'], output['writing_sections'])
        self.assertEqual(result['sections']['purpose'], raw)
        self.assertEqual(result['sections']['output'], '')
        self.assertNotIn('住院经过', ''.join(result['sections'].values()))
        self.assertIn('未明确章节时', contexts[0]['instruction'])
        self.assertIn('建议章名不必出现在原话中', contexts[0]['instruction'])
        self.assertIn('不要把建议写入sections', contexts[0]['instruction'])

    def test_writing_suggestion_without_located_task_basis_is_discarded(self):
        raw = '根据住院病历写一份说明'
        output = reply(processing='encounter', purpose=[raw])
        output.update(task_intent=dict(kind='writing', source_quotes=[raw]), writing_sections=[
            dict(title='助手建议章节', requirement='按已记载内容整理', source_quotes=['原话没有这个依据']),
            dict(title='有依据的建议', requirement='按已记载内容整理', source_quotes=[raw])])
        result, _ = self.run_describe(raw, [output])
        self.assertEqual([p['title'] for p in result['writing_sections']], ['有依据的建议'])

    def test_writing_intent_and_material_suggestion_are_independent(self):
        from app.schemas.authoring_form import EntrySuggestion

        raw = '每次上传一份说明书，读完整份后写一份摘要。'
        output = reply(processing='material', purpose=[raw])
        output['task_intent'] = dict(kind='writing', source_quotes=['写一份摘要'])
        output['material_input'] = dict(source='per_run', source_quote='每次上传一份说明书',
            granularity='whole', granularity_quote='读完整份')
        result, _ = self.run_describe(raw, [output], workspace=True)
        self.assertEqual(result['task_intent']['kind'], 'writing')
        self.assertEqual(result['material_input'], output['material_input'])
        saved = EntrySuggestion.model_validate({key: value for key, value in result.items()
                                                if key not in ('sections', 'check_draft')})
        self.assertEqual(EntrySuggestion.model_validate_json(saved.model_dump_json()).material_input,
                         saved.material_input)
        changed = {**output, 'material_input': {**output['material_input'], 'source_quote': '没有这句'}}
        legacy, _ = self.run_describe(raw, [output])
        self.assertEqual(legacy['processing'], 'material')
        self.assertEqual(legacy['task_intent']['kind'], 'clarify')
        result, _ = self.run_describe(raw, [changed], workspace=True)
        self.assertEqual(result['material_input'], {'granularity': 'whole', 'granularity_quote': '读完整份'})
        result, _ = self.run_describe(raw, [{**output, 'multi_step': True}], workspace=True)
        self.assertNotIn('material_input', result)
        self.assertEqual(result['task_intent']['kind'], 'clarify')

    def test_real_describe_missing_chapter_title_stays_invalid_without_inventing_one(self):
        # Frozen shape of the 2026-11-18 real response: all chapter requirements
        # arrived as one item without title. Keep the strict schema and fallback.
        raw = '根据住院病历写一份出院小结'
        output = reply(processing='encounter', purpose=[raw], input=['根据住院病历'], output=['写一份出院小结'])
        output.update(task_intent=dict(kind='writing', source_quotes=[raw]), writing_sections=[
            dict(requirement='按逻辑连贯组织本次住院核心信息', source_quotes=[raw])])
        with self.assertLogs(describe.logger, 'WARNING'):
            result, contexts = self.run_describe(raw, [output])
        self.assertTrue(result['fallback'])
        self.assertEqual(result['writing_sections'], [])
        self.assertEqual(result['sections']['purpose'], raw)
        self.assertEqual(len(contexts), 1)
        self.assertIn('不能省略标题', contexts[0]['instruction'])

    def test_route_errors_propagate_without_model_call(self):
        model = MagicMock()
        with patch.object(sessions, '_assert_route_stable', side_effect=sessions.AuthoringError('route_unavailable')):
            with self.assertRaises(sessions.AuthoringError):
                describe.draft_form_from_text(None, text=RAW, user_id='author', llm_client=model)
        model.call_structured_exact.assert_not_called()


class DescribeApiTests(unittest.TestCase):
    def client(self):
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('author', 'member', 'test', 'test', 'standard')
        app.dependency_overrides[get_db] = lambda: None
        return TestClient(app)

    def test_endpoint_returns_suggestion_and_maps_errors(self):
        suggestion = dict(processing='material', multi_step=False, name='名称', sections={k: '' for k in describe.SECTION_KEYS},
                          empty_sections=list(describe.SECTION_KEYS), fallback=False, fallback_reason=None)
        with patch.object(describe, 'draft_form_from_text', return_value=suggestion) as call:
            response = self.client().post('/api/v1/general-authoring/forms/draft-from-text', json=dict(text='原文'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data'], suggestion)
        self.assertEqual(call.call_args.kwargs, dict(user_id='author', text='原文'))
        for exc, status, detail in ((AuthoringFormError('form_describe_text_too_large'), 422, 'form_describe_text_too_large'),
                                    (sessions.AuthoringError('route_unavailable'), 409, 'route_unavailable')):
            with patch.object(describe, 'draft_form_from_text', side_effect=exc):
                response = self.client().post('/api/v1/general-authoring/forms/draft-from-text', json=dict(text='原文'))
            self.assertEqual((response.status_code, response.json().get('detail')), (status, detail))
        self.assertEqual(self.client().post('/api/v1/general-authoring/forms/draft-from-text', json=dict(text='x', extra=1)).status_code, 422)


class DescribeClientSchemaTests(unittest.TestCase):
    @patch('app.llm.client.load_prompt', return_value='prompt')
    def test_authoring_route_accepts_describe_schema_with_its_own_tool_name(self, _prompt):
        from app.llm.client import LLMClient
        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace(llm_max_tokens=2000, llm_deterministic_temperature=0.0, llm_deterministic_top_p=1.0, llm_deterministic_seed=1)
        client._remote_response = MagicMock(return_value=(reply(purpose=['原文']), [], []))
        resolved = SimpleNamespace(task_name=sessions.GENERAL_AUTHORING_TASK, model_name='m', model_id='model-1',
                                   model_alias='m', provider_id='provider-1', config_version=3)
        out, _ = client.call_structured_exact(task_name=sessions.GENERAL_AUTHORING_TASK, context={'object_type': 'form_sections'},
                                              output_model=FormDescribeOutput, resolved=resolved, deterministic=True)
        self.assertEqual(out['sections']['purpose'], ['原文'])
        kwargs = client._remote_response.call_args.kwargs
        self.assertNotIn('$defs', kwargs['response_json_schema'])
        self.assertEqual(kwargs['structured_tool_name_override'], 'submit_form_sections_v1')
        self.assertIn('context.instruction', kwargs['task_prompt'])
        self.assertIn('不是完整技能草稿', kwargs['task_prompt'])
        self.assertNotEqual(kwargs['task_prompt'], 'prompt')


if __name__ == '__main__':
    unittest.main()
