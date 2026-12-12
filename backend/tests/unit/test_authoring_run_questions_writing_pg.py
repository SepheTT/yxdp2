"""Run-time questions suggested from the work description: identify -> offer -> adopt/decline -> refresh -> trial."""
from tests.support import test_env  # noqa: F401

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import authoring_workspace_writing as writing
from tests.support.authoring_e2e_path import AuthoringPathPG, Responder
from tests.support.b2_configuration import CAPACITY
from tests.unit.test_authoring_e2e_writing_path_pg import budgeted, write

# The S4 work description (12-12 walkthrough), where the list is asked for twice in different words.
TEXT = (Path(__file__).parents[1] / 'fixtures/authoring_form/run_question_name_list_description.txt').read_text()
FIRST, SECOND = '病历基本信息', '重点药品命中情况与逐一评价明细'
SECTIONS = [dict(title=FIRST, source_quotes=['一、 病历基本信息']),
            dict(title=SECOND, source_quotes=['二、 重点药品命中情况与逐一评价明细'])]
LIST_QUOTE = '本月重点药品名单由使用者每次运行时填写（一行一个药名）'
LIST = dict(label='本月重点药品名单', source_quote=LIST_QUOTE, name_list=True, list_section=SECOND)
QUESTIONS = [
    LIST,
    # The same list again from the "Target Drugs" paragraph: only one list is offered.
    dict(label='本月重点点评药品名单', source_quote='由使用的人每次运行时贴进来（一行一个药品名）',
         name_list=True, list_section=SECOND),
    # Not the author's words: dropped, never shown.
    dict(label='本次关注科室', source_quote='请使用者选择本次关注的科室', name_list=False, list_section=''),
]


def suggestion(text=TEXT, questions=QUESTIONS, sections=SECTIONS):
    return dict(processing='encounter', name='重点药品合理性点评报告', multi_step=False,
                task_intent={'kind': 'writing'}, sections={'purpose': text}, writing_sections=sections,
                run_questions=questions)


class RunQuestionSuggestionsPG(AuthoringPathPG, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch('app.services.patient_record_models.resolve_skill_run_model',
            return_value=SimpleNamespace(model_name='synthetic-approved-runtime', model_id='offline',
                                         config_version=1, model_capacity=CAPACITY)))

    def offered(self, path):
        return (path.workspace['adapter_view'] or {}).get('run_questions')

    def test_identify_offers_one_located_list_bound_to_its_section_without_asking_anything(self):
        path = self.path(TEXT, suggestion=suggestion())
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], writing.KEY)
        self.assertEqual(self.offered(path), [LIST])
        # Only a suggestion: no key issued, nothing asked at run time.
        self.assertEqual(path.workspace['run_fields'], [])
        self.assertEqual(path.reload()['adapter_view']['run_questions'], [LIST])

    def test_adopted_and_declined_suggestions_are_not_offered_after_refresh(self):
        weight = dict(label='患者体重（kg）', source_quote='特殊生理状态（如妊娠、哺乳）', name_list=False, list_section='')
        path = self.path(TEXT, suggestion=suggestion(questions=[LIST, weight]))
        path.identify()
        self.assertEqual([item['label'] for item in self.offered(path)], [LIST['label'], weight['label']])
        # The author adopts the list (renaming it) and saves; the host validates and issues the key.
        path.update(run_fields=[dict(label='本月名单', name_list=True, list_section=SECOND)],
                    settled_run_questions=[LIST['label']])
        [field] = path.workspace['run_fields']
        self.assertTrue(field['key'].startswith('ask_'))
        self.assertEqual((field['name_list'], field['list_section']), (True, SECOND))
        self.assertEqual(self.offered(path), [weight])
        # Declined: gone after a refresh, the saved questions untouched.
        path.update(settled_run_questions=[weight['label']])
        self.assertEqual(path.reload()['adapter_view']['run_questions'], [])
        self.assertEqual(path.workspace['run_fields'], [field])

    def test_reidentify_replaces_suggestions_and_keeps_the_authors_questions_and_answers(self):
        path = self.path(TEXT, suggestion=suggestion())
        path.identify()
        path.update(run_fields=[dict(label=LIST['label'], name_list=True, list_section=SECOND)],
                    settled_run_questions=[LIST['label']])
        [field] = path.workspace['run_fields']
        path.update(run_values={field['key']: '甲药\n乙药'})
        edited = TEXT + '\n本次关注科室由使用者每次运行时选择。'
        path.update(form=dict(path.draft['form'], authoring_entry=dict(original_text=edited)))
        self.assertIsNone(path.workspace['adapter_key'])
        ward = dict(label='本次关注科室', source_quote='本次关注科室由使用者每次运行时选择。', name_list=False, list_section='')
        path.suggestion = suggestion(text=edited, questions=[LIST, ward])
        path.identify()
        self.assertEqual(path.workspace['run_fields'], [field])
        self.assertEqual(path.workspace['run_values'], {field['key']: '甲药\n乙药'})
        # The list the author already has is not offered again; nothing is appended automatically.
        self.assertEqual(self.offered(path), [ward])

    def test_list_whose_section_is_gone_stays_a_list_for_the_author_to_place(self):
        moved = dict(LIST, list_section='逐一评价')
        path = self.path(TEXT, suggestion=suggestion(questions=[moved]))
        path.identify()
        self.assertEqual(self.offered(path), [dict(LIST, list_section='')])
        # Saving it without a report part is refused, as for a hand-written list.
        response = path.member.put(f'/api/v1/general-authoring/forms/{path.root}/workspace', json=dict(
            run_fields=[dict(label=LIST['label'], name_list=True)],
            expected_workspace_revision=path.workspace['workspace_revision']))
        self.assertEqual(response.status_code, 422, response.text[:500])

    def test_suggestions_not_adopted_do_not_reach_the_trial(self):
        sample = self.mda_record()
        path = self.path(TEXT, suggestion=suggestion())
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        trial = path.trial(Responder(budgeted(write)))
        self.assertEqual(trial['status'], 'success')
        self.assertFalse(trial.get('run_answers'))
        self.assertFalse(path.workspace['run_fields_changed'])
        self.assertEqual(self.offered(path), [LIST])


if __name__ == '__main__':
    unittest.main()
