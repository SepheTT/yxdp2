"""Editing the author's description sends writing and table drafts back to identification.

Without this, the saved type stayed while the parts it had understood were cleared, so the
page skipped identification and showed one empty part with a disabled trial button.
"""
from tests.support import test_env  # noqa: F401

import unittest
from unittest.mock import patch

from app.services import authoring_workspace_table as table
from app.services import authoring_workspace_writing as writing
from tests.support.authoring_e2e_path import AuthoringPathPG

TEXT = '根据一份记录写一份报告。第一部分写基本情况。第二部分写处理经过。'
EDITED = TEXT + '第二部分按时间先后写。'
SECTIONS = [dict(title='基本情况', source_quotes=['第一部分写基本情况。']),
            dict(title='处理经过', source_quotes=['第二部分写处理经过。'])]


def writing_suggestion(text):
    return dict(processing='encounter', name='记录报告', multi_step=False, task_intent={'kind': 'writing'},
                sections={'purpose': text}, writing_sections=SECTIONS)


class ReidentifyAfterDescriptionEditPG(AuthoringPathPG, unittest.TestCase):
    def edit_description(self, path, text):
        form = {**path.draft['form'], 'authoring_entry': {**path.draft['form']['authoring_entry'], 'original_text': text}}
        return path.update(form=form)

    def identify_again(self, path, suggestion):
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=suggestion) as describe:
            path.act('identify', {})
        self.assertEqual(describe.call_args.kwargs['text'], suggestion['sections']['purpose'])
        return path.workspace

    def test_writing_description_edit_reidentifies_and_parts_are_not_empty(self):
        path = self.path(TEXT, suggestion=writing_suggestion(TEXT))
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], writing.KEY)
        self.assertEqual(len(path.workspace['adapter_view']['sections']), 2)

        saved = self.edit_description(path, EDITED)
        self.assertIsNone(saved['adapter_key'])
        self.assertIsNone(saved['shape'])

        again = self.identify_again(path, writing_suggestion(EDITED))
        self.assertEqual(again['adapter_key'], writing.KEY)
        self.assertEqual([part['title'] for part in again['adapter_view']['sections']], ['基本情况', '处理经过'])
        self.assertEqual(path.draft['form']['authoring_entry']['original_text'], EDITED)

    def test_writing_name_edit_keeps_type_and_parts(self):
        path = self.path(TEXT, suggestion=writing_suggestion(TEXT))
        path.identify()
        saved = path.update(form={**path.draft['form'], 'name': '自己起的名字'})
        self.assertEqual(saved['adapter_key'], writing.KEY)
        self.assertEqual(len(saved['adapter_view']['sections']), 2)
        self.assertEqual(path.draft['form']['name'], '自己起的名字')

    def test_table_description_edit_reidentifies_and_keeps_the_check_quote(self):
        text = '逐行核对数值。数值超过上限的写明原因。'
        suggestion = lambda body: dict(processing='table', name='逐行核对', task_intent={'kind': 'checking'},
                                       sections={'purpose': body, 'checks': '数值超过上限的写明原因。'})
        path = self.path(text, suggestion=suggestion(text))
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], table.KEY)
        self.assertEqual(path.workspace['adapter_view']['check_text'], '数值超过上限的写明原因。')

        edited = text + '空白的数值也列出来。'
        saved = self.edit_description(path, edited)
        self.assertIsNone(saved['adapter_key'])

        again = self.identify_again(path, suggestion(edited))
        self.assertEqual(again['adapter_key'], table.KEY)
        self.assertEqual(again['adapter_view']['check_text'], '数值超过上限的写明原因。')


    def test_table_name_saved_between_requirement_confirmations_is_kept(self):
        text = '逐行核对测量值。'
        path = self.path(text, suggestion=dict(processing='table', name='逐行核对', task_intent={'kind': 'checking'},
                                               sections={'purpose': text}))
        path.identify()
        requirements = dict(policy=dict(grouping='row', check_fields={'value': ['测量值']}),
            checks=[dict(check_id='value', label='测量值', instruction=text, source_quote=text)],
            labels=table.LABELS, original_grouping='row', confirmed=True)
        path.act('save_requirements', requirements)
        path.update(form={**path.draft['form'], 'name': '自己起的名字'})
        self.assertEqual(path.draft['form']['name'], '自己起的名字')
        path.act('save_requirements', requirements)
        self.assertEqual(path.draft['form']['name'], '自己起的名字')
        self.assertTrue(path.workspace['adapter_view']['requirements_confirmed'])

if __name__ == '__main__':
    unittest.main()
