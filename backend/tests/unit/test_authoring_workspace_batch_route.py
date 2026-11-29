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
    def test_only_an_explicit_batch_route_survives_the_unbound_workspace_form(self):
        self.assertEqual(unbound_form(form('batch')).authoring_entry.route, 'batch')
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


if __name__ == '__main__':
    unittest.main()
