"""An explicit 改做批量 choice reaches identification (retire Batch 2 review P2)."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch

from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_workflow as workflow
from app.services.authoring_workspace_core import IdentificationQuestion
from app.services.authoring_workspace_service import unbound_form

ONE_RECORD = '检查这一份病历的用药是否合理。'
CHECKING = {'name': None, 'processing': 'encounter', 'multi_step': False, 'batch_plan': None, 'task_intent': {'kind': 'checking', 'source_quotes': [ONE_RECORD]}}


def form(route, text=ONE_RECORD):
    return AuthoringFormInput(name='合成', authoring_entry=AuthoringEntry(original_text=text, route=route))


class BatchRouteTests(unittest.TestCase):
    def test_only_declared_entry_routes_survive_the_unbound_workspace_form(self):
        self.assertEqual(unbound_form(form('batch')).authoring_entry.route, 'batch')
        self.assertEqual(unbound_form(form('table')).authoring_entry.route, 'table')
        self.assertIsNone(unbound_form(form('encounter')).authoring_entry.route)
        self.assertIsNone(unbound_form(form(None)).authoring_entry.route)

    def test_batch_choice_keeps_the_record_job_and_asks_only_for_the_summary(self):
        question = workflow.identify(form('batch'), CHECKING)
        self.assertIsInstance(question, IdentificationQuestion)
        self.assertEqual(question.question, '全部病历处理完后，希望看到什么汇总？')
        self.assertIsNone(workflow.identify(form(None), CHECKING), 'without the choice one record stays single')

    def test_batch_choice_with_a_summary_becomes_a_record_batch(self):
        text = ONE_RECORD + '最后汇总不合理的份数。'
        suggestion = dict(CHECKING, batch_plan={'object_kind': 'encounter', 'child_query': ONE_RECORD,
                                                'summary_requirement': '最后汇总不合理的份数。'})
        form_out, fields = workflow.identify(form('batch', text), suggestion)
        self.assertEqual(fields['adapter_draft']['kind'], workflow.materials.RECORDS)
        self.assertEqual(fields['adapter_draft']['focus'], ONE_RECORD)
        self.assertEqual(fields['adapter_draft']['summary'], '最后汇总不合理的份数。')

    def test_identification_honours_the_choice_instead_of_a_single_record_check(self):
        for route, expected in (('batch', 'record-batch-requirements'), (None, None)):
            row = {'form_json': form(route).model_dump()}
            ws = {'materials': {}}
            with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=CHECKING), \
                    patch.object(actions.ADAPTERS['record-checking'], 'check_entry', return_value=None):
                actions._identify(None, row, ws, user_id='u', is_admin=True)
            with self.subTest(route=route):
                if expected:
                    self.assertEqual(ws['identification']['key'], expected)
                    self.assertNotEqual(ws.get('adapter_key'), 'record-checking')
                else:
                    self.assertNotEqual((ws.get('identification') or {}).get('key'), 'record-batch-requirements')

    def test_direct_row_checking_is_taken_by_the_table_workspace(self):
        table_text = '逐行核对数量是否与库存一致，最后汇总问题行。'
        suggestion = {'name': None, 'processing': 'table', 'multi_step': False,
                      'sections': {'checks': '逐行核对数量'},
                      'task_intent': {'kind': 'checking', 'source_quotes': [table_text]}}
        row = {'form_json': form('table', table_text).model_dump()}
        ws = {'materials': {}}
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=suggestion), \
                patch.object(actions.ADAPTERS['table-checking'], 'check_entry', return_value=None):
            actions._identify(None, row, ws, user_id='u', is_admin=True)
        self.assertEqual(ws.get('adapter_key'), 'table-checking')
        self.assertNotIn('identification', ws)
        # A table description never gets the record summary question, even with a batch route.
        self.assertIsNone(workflow.identify(form('batch', table_text), suggestion))

    def test_calling_a_published_skill_per_row_reaches_the_fixed_workflow(self):
        child = '每行调用已发布的库存核对技能。'
        summary = '最后按科室汇总问题行。'
        text = child + summary
        suggestion = dict(processing='table', multi_step=True, task_intent={'kind': 'clarify'},
                          batch_plan=dict(object_kind='table', grouping='row', child_query=child,
                                          summary_requirement=summary))
        for route in (None, 'table'):
            with self.subTest(route=route):
                row = {'form_json': unbound_form(form(route, text)).model_dump()}
                ws = {'materials': {}}
                with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=suggestion):
                    actions._identify(None, row, ws, user_id='u', is_admin=True)
                self.assertEqual(ws.get('adapter_key'), workflow.KEY)
                self.assertEqual(ws.get('adapter_draft'), dict(kind=workflow.materials.TABLE, grouping='row', summary=summary))
                self.assertNotIn('identification', ws)

    def test_copying_a_chain_of_published_skills_reports_the_current_limit(self):
        first = '先运行已发布技能 A。'
        second = '再把上一步的结果交给已发布技能 B。'
        suggestion = dict(processing='material', multi_step=True,
                          step_chain=dict(steps=[dict(text=first, source='published', input='main_file'),
                                                dict(text=second, source='published', input='previous_result')]))
        row = {'form_json': unbound_form(form(None, first + second)).model_dump()}
        ws = {'materials': {}}
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=suggestion):
            actions._identify(None, row, ws, user_id='u', is_admin=True)
        self.assertNotIn('adapter_key', ws)
        self.assertEqual(ws['identification']['key'], 'workflow-unsupported')
        self.assertEqual(ws['identification']['question'], workflow.CHAIN_PRIVATE_ONLY)

    def test_after_a_rewrite_every_adapter_is_considered_again(self):
        seen = []
        def spy(key):
            return lambda form, suggestion: seen.append(key)
        row = {'form_json': form(None).model_dump()}
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=CHECKING), \
                patch.multiple(actions, ADAPTERS={key: type('A', (), {'identify': staticmethod(spy(key))})
                                                  for key in actions.ADAPTERS}):
            actions._identify(None, row, {'materials': {}}, user_id='u', is_admin=True)
        self.assertEqual(sorted(seen), sorted(actions.ADAPTERS))

    def test_a_batch_route_does_not_turn_a_chain_or_per_part_description_into_a_record_batch(self):
        chain_text = '先读这份说明书，整理出用法要点。第二步根据上一步整理的要点写成患者须知。'
        chain = dict(CHECKING, processing='material', multi_step=True, task_intent={'kind': 'writing', 'source_quotes': []},
                     step_chain={'steps': [dict(text='先读这份说明书，整理出用法要点。', source='private', input='main_file'),
                                           dict(text='第二步根据上一步整理的要点写成患者须知。', source='private', input='previous_result')]})
        result = workflow.identify(form('batch', chain_text), chain)
        self.assertNotIsInstance(result, IdentificationQuestion, getattr(result, 'question', ''))
        self.assertEqual(result[1]['adapter_draft']['kind'], workflow.materials.CHAIN)
        parts_text = '这份指南按章节逐段整理，每段一行，列出要点。'
        parts = dict(CHECKING, processing='document', task_intent={'kind': 'writing', 'source_quotes': []},
                     material_organization={'kind': workflow.materials.SECTIONS, 'quote': '按章节逐段整理'})
        result = workflow.identify(form('batch', parts_text), parts)
        self.assertNotIsInstance(result, IdentificationQuestion, getattr(result, 'question', ''))
        self.assertEqual(result[1]['adapter_draft']['kind'], workflow.materials.SECTIONS)


if __name__ == '__main__':
    unittest.main()
