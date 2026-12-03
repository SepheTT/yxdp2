"""Workspace identification through the real describe + adapter path; only the model reply is fixed.

The replies below are the actual model answers recorded for the 2026-11-30 walkthrough description
("按章节逐段整理"), which kept asking the same generic question.
"""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
from json import JSONDecodeError
import unittest
from unittest.mock import MagicMock, patch

from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_service as workspace
from app.services import general_authoring_session_service as sessions
from app.services import workspace_workflow_material as materials

FIRST = '把一份指南文档按章节逐段整理：每一章写一行要点摘要（不超过50字），并注明对应的原文页码。'
ANSWER = '处理资料库里的一份指南PDF（比如《药品临床综合评价管理指南》），每次运行换一份；结果是一张表，每章一行：章节名、50字以内要点、原文页码。'


def recorded_reply(quote, *, processing='document', kind='writing', organization='one_file'):
    return dict(processing=processing, multi_step=False, name='指南逐章要点', sections=dict(purpose=[FIRST]),
                material_organization=dict(kind=organization, quote=quote),
                task_intent=dict(kind=kind, source_quotes=[FIRST], clarification_question=''))


class IdentifyFollowup(unittest.TestCase):
    def identify(self, text, *replies, ws=None):
        outcomes = iter(replies)

        def respond(**kwargs):
            reply = next(outcomes)
            if isinstance(reply, Exception):
                raise reply
            return kwargs['output_model'].model_validate(deepcopy(reply)).model_dump(), {}

        model = MagicMock()
        model.call_structured_exact.side_effect = respond
        form = AuthoringFormInput(name='未命名技能', authoring_entry=AuthoringEntry(original_text=text))
        ws = {'current': None, 'materials': {}} if ws is None else ws
        with patch.object(sessions, '_assert_route_stable', return_value='route'), \
                patch('app.services.authoring_form_describe_service.LLMClient', return_value=model):
            identified, _ = actions._identify(None, dict(form_json=form.model_dump()), ws,
                                              user_id='author', is_admin=False)
        self.assertEqual(model.call_structured_exact.call_count, len(replies))
        return identified, ws

    def test_structured_failure_retries_the_whole_identification(self):
        good = recorded_reply('一份指南文档')
        invalid = dict(good, material_organization=dict(good['material_organization'], unexpected=True))
        for bad in (JSONDecodeError('invalid model JSON', '', 0), invalid):
            with self.subTest(bad=type(bad).__name__):
                identified, ws = self.identify(FIRST, bad, good)
                self.assertIsNotNone(identified)
                self.assertEqual(ws['adapter_key'], 'fixed-workflow')
                self.assertNotIn('identification', ws)

    def test_two_failures_show_retry_instead_of_a_clarification(self):
        ws = dict(adapter_key=None, workspace_revision=0, active_attempt_key=None, attempts={},
                  current=None, materials={}, identification=dict(question='要处理哪份材料，希望得到什么结果？'))
        bad = JSONDecodeError('invalid model JSON', '', 0)
        identified, ws = self.identify(FIRST, bad, bad, ws=ws)
        self.assertIsNone(identified)
        row = dict(assist_json=dict(workspace=ws), form_json={})
        view, _ = workspace.project_workspace(None, row, user_id='author', is_admin=False)
        failure = view['identification']
        self.assertEqual(failure['key'], 'model-failed')
        self.assertEqual(failure['fallback_reason'], 'model_failed')
        self.assertEqual(failure['question'], '系统这次没能识别你的工作说明，内容已保留，无需补写，请再点一次“去试一试”。')

    def test_section_processing_with_one_document_label_reaches_section_workflow(self):
        for text, quote in ((FIRST, '一份指南文档'),
                            (FIRST + '\n\n' + ANSWER, '处理资料库里的一份指南PDF（比如《药品临床综合评价管理指南》），每次运行换一份')):
            with self.subTest(answered=text != FIRST):
                identified, ws = self.identify(text, recorded_reply(quote))
                self.assertIsNotNone(identified)
                self.assertNotIn('identification', ws)
                self.assertEqual(ws['adapter_key'], 'fixed-workflow')
                self.assertEqual(ws['adapter_draft']['kind'], materials.SECTIONS)

    def test_whole_file_material_is_not_turned_into_sections(self):
        identified, ws = self.identify(FIRST, recorded_reply('一份指南文档', processing='material'))
        self.assertIsNone(identified)
        self.assertNotEqual(ws.get('adapter_draft', {}).get('kind'), materials.SECTIONS)

    def test_unmatched_understood_work_names_what_is_missing(self):
        identified, ws = self.identify(FIRST, recorded_reply('一份指南文档', processing='material'))
        self.assertIsNone(identified)
        question = ws['identification']['question']
        self.assertIn('病历摘要或指南要点', question)
        self.assertIn('写一份总结', question)
        self.assertIn('每章先写要点', question)

    def test_repeated_generic_question_says_what_is_missing(self):
        reply = recorded_reply('一份指南文档', processing='material', kind='clarify')
        reply['task_intent']['clarification_question'] = ''
        _, ws = self.identify(FIRST, reply)
        self.assertIn('一份指南、一张处方表，还是住院病历', ws['identification']['question'])
        self.assertIn('处方点评的问题清单', ws['identification']['question'])
        _, ws = self.identify(FIRST + ANSWER, reply, ws=ws)
        self.assertIn('每章先写要点', ws['identification']['question'])
        self.assertIn('处方点评的问题清单', ws['identification']['question'])

    def test_table_and_encounter_questions_use_examples(self):
        for processing, examples in (
            ('table', ('逐行核对收费金额', '处方点评助手')),
            ('encounter', ('核对这位患者的用药', '统计一个病区的问题')),
        ):
            with self.subTest(processing=processing):
                question = actions._understand_question(dict(processing=processing, task_intent=dict(kind='checking')), None)
                for example in examples:
                    self.assertIn(example, question)


if __name__ == '__main__':
    unittest.main()
