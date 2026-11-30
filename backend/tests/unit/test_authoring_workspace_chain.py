"""Sequential two-step workflow: identification, edits, handoff checks and presentation."""
from tests.support import test_env  # noqa: F401

import unittest

from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_workspace_workflow as workflow
from app.services import workspace_workflow_material as materials
from app.services import workspace_workflow_result as results
from app.services.authoring_form_service import AuthoringFormError
from app.services.authoring_workspace_core import IdentificationQuestion

FIRST = '先从说明书整理用法用量要点。'
SECOND = '再据此写一段给患者的用药提示。'


def form(text):
    return AuthoringFormInput(name='串联', authoring_entry=AuthoringEntry(original_text=text))


def proposal(*quotes, multi_step=True, **extra):
    return dict(processing='material', multi_step=multi_step, name='用药提示',
                step_chain=dict(steps=[dict(quote=quote) for quote in quotes], **extra))


class ChainIdentification(unittest.TestCase):
    def test_two_verbatim_ordered_steps_become_a_chain_draft(self):
        _, state = workflow.identify(form(FIRST + SECOND), proposal(FIRST, SECOND))
        self.assertEqual(state['adapter_draft'], dict(kind=materials.CHAIN, steps=[dict(text=FIRST), dict(text=SECOND)]))

    def test_a_clause_left_out_of_a_quote_stays_with_its_step(self):
        text = FIRST + '每条保留原文。' + SECOND
        _, state = workflow.identify(form(text), proposal(FIRST[:-1], SECOND[:-1]))
        self.assertEqual([step['text'] for step in state['adapter_draft']['steps']],
                         [FIRST + '每条保留原文。', SECOND])

    def test_unclear_or_reordered_quotes_ask_one_question(self):
        for quotes in ((SECOND, FIRST), (FIRST, '据此写一份完全不同的东西。'), (FIRST, FIRST)):
            with self.subTest(quotes=quotes):
                question = workflow.identify(form(FIRST + SECOND), proposal(*quotes))
                self.assertIsInstance(question, IdentificationQuestion)
                self.assertEqual(question.key, 'chain-steps')

    def test_more_steps_and_unsupported_actions_are_named_not_dropped(self):
        # Up to four steps chain; a fifth is named, never dropped.
        extra = ['再据此写第三段。', '再据此写第四段。', '再据此写第五段。']
        text = FIRST + SECOND + ''.join(extra)
        question = workflow.identify(form(text), proposal(FIRST, SECOND, *extra))
        self.assertEqual(question.key, 'workflow-unsupported')
        self.assertIn('不超过 4 步', question.question)
        # A third step that is a send action has no handoff and is asked about.
        third = '最后发给患者。'
        question = workflow.identify(form(FIRST + SECOND + third), proposal(FIRST, SECOND, third))
        self.assertIsInstance(question, IdentificationQuestion)
        question = workflow.identify(form(text), proposal(FIRST, SECOND, unsupported_reason='“发给患者”需要外部发送，现在做不到。'))
        self.assertEqual((question.key, question.question), ('workflow-unsupported', '“发给患者”需要外部发送，现在做不到。'))

    def test_host_asks_when_the_model_leaves_unsupported_reason_empty(self):
        cases = {
            # A writing order names no result of the first step.
            ('先写背景。', '再写结尾。'): ('chain-steps', '第二步要拿第一步交出的什么结果'),
            # Two declared materials and a trailing action the model did not quote.
            ('先逐份整理两份说明书的要点。', '再据此写提示。'): ('workflow-unsupported', '最后写回外部系统'),
        }
        texts = {('先写背景。', '再写结尾。'): '先写背景。再写结尾。',
                 ('先逐份整理两份说明书的要点。', '再据此写提示。'): '先逐份整理两份说明书的要点。再据此写提示。最后写回外部系统。'}
        for quotes, (key, words) in cases.items():
            with self.subTest(quotes=quotes):
                question = workflow.identify(form(texts[quotes]), proposal(*quotes))
                self.assertIsInstance(question, IdentificationQuestion)
                self.assertEqual(question.key, key)
                self.assertIn(words, question.question)
        # Material count alone, and a further action alone, each still ask.
        question = workflow.identify(form('先逐份整理两份说明书的要点。再据此写提示。'),
                                     proposal('先逐份整理两份说明书的要点。', '再据此写提示。'))
        self.assertEqual(question.key, 'workflow-unsupported')
        self.assertIn('多份资料', question.question)
        question = workflow.identify(form(FIRST + SECOND + '然后发给患者。'), proposal(FIRST, SECOND))
        self.assertEqual(question.key, 'workflow-unsupported')
        self.assertIn('然后发给患者', question.question)
        # One named file is not several.
        self.assertNotIsInstance(workflow.identify(form('先从1份说明书整理要点。再据此写提示。'),
            proposal('先从1份说明书整理要点。', '再据此写提示。')), IdentificationQuestion)
        # The step text never absorbs the unarranged action.
        self.assertNotIsInstance(workflow.identify(form(FIRST + SECOND), proposal(FIRST, SECOND)), IdentificationQuestion)

    def test_without_a_declared_multi_step_handoff_the_chain_is_not_claimed(self):
        self.assertIsNone(workflow.identify(form(FIRST + SECOND), proposal(FIRST, SECOND, multi_step=False)))
        self.assertIsNone(workflow.identify(form(FIRST + SECOND), dict(processing='material', multi_step=True)))


class ChainRevision(unittest.TestCase):
    steps = [dict(text=FIRST, columns=['要点']), dict(text=SECOND)]
    original = FIRST + SECOND

    def amend(self, before, after):
        from app.services.authoring_workspace_core import apply_edits, confirmed_edits
        change = dict(mark_id='m', choice='apply', before=before, after=after)
        text = apply_edits(self.original, confirmed_edits(self.original, [change]))
        return workflow._amended_steps(self.original, text, self.steps, dict(changes=[change]))

    def test_an_edit_inside_the_second_step_keeps_the_first_step_exactly(self):
        amended = self.amend('写一段', '写三句')
        self.assertEqual(amended[0], self.steps[0])
        self.assertEqual(amended[1]['text'], '再据此写三句给患者的用药提示。')

    def test_an_edit_across_the_step_boundary_needs_confirmation(self):
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_workflow_revision_needs_confirmation'):
            self.amend('要点。再据此', '要点，并据此')

    def test_plan_messages_name_the_rerun_steps(self):
        partial = dict(changed=True, unit='步', steps=['第一步', '第二步'], reuse={'step_1': {}},
                       objects=[dict(key='step_2', position=2)])
        self.assertEqual(workflow.project_revision_plan(partial)['steps'], ['第二步'])
        self.assertIn('沿用第一步', workflow.project_revision_plan(partial)['message'])
        full = dict(partial, reuse={}, objects=[dict(key='step_1', position=1), dict(key='step_2', position=2)])
        self.assertEqual(workflow.project_revision_plan(full)['steps'], ['第一步', '第二步'])


class ChainHandoff(unittest.TestCase):
    verified = [(['每日一次，每次一片。', '原文：每日一次，每次一片（100 mg）。'], ['ref-a']), (['饭后服用。'], ['ref-b'])]

    def test_only_verbatim_basis_from_verified_first_step_text_is_delivered(self):
        matched = results.match_second_step([
            dict(text='请每天吃一片。', basis='每日一次，每次一片'),
            dict(text='饭后吃，每天一片。', basis='饭后服用｜每次一片'),
            dict(text='可以空腹。', basis='空腹服用'),
            dict(text='每片 100 mg。', basis='每次一片（100 mg）'),
            dict(text='跨两段拼接。', basis='每次一片。原文'),
            dict(text='没有依据。', basis=''),
            'not-an-object',
        ], self.verified)
        self.assertEqual([item['state'] for item in matched],
                         ['verified', 'verified', 'manual_required', 'verified', 'manual_required',
                          'manual_required', 'manual_required'])
        self.assertEqual(matched[1]['source_refs'], ['ref-b', 'ref-a'])
        self.assertIsNone(matched[2]['text'])
        self.assertTrue(all(item['reason'] for item in matched[4:]))

    def test_known_gap_blocks_only_coverage_claims(self):
        paragraphs = [
            dict(text='记录了每日一次。', basis='每日一次'),
            dict(text='全文只有这一项。', basis='每日一次'),
            dict(text='没有其他记录。', basis='每日一次'),
            dict(text='第 1 段未见补充。', basis='每日一次'),
            dict(text='另有一项。', basis='第一步不存在的文字'),
        ]
        rows = results.match_second_step(paragraphs, self.verified, known_gaps=['原文第 3 页'])
        self.assertEqual([row['state'] for row in rows],
                         ['verified', 'manual_required', 'manual_required', 'verified', 'manual_required'])
        self.assertIn('第 3 页', rows[1]['reason'])
        self.assertIsNone(rows[2]['text'])
        self.assertEqual(rows[0]['source_refs'], ['ref-a'])
        self.assertFalse(results._second_step_complete(rows))
        self.assertTrue(results._second_step_complete(rows[:-1]))

    def test_each_quote_is_one_contiguous_run_with_its_character_boundaries(self):
        verified = [(['货位 1 2'], ['ref-a']), (['甲'], ['ref-b']), (['每日一次，饭后服用。'], ['ref-c'])]
        matched = results.match_second_step([
            dict(text='去货位十二。', basis='货位12'),
            dict(text='去货位一二。', basis='货位 1 2'),
            dict(text='去货位一二。', basis='货位\n1  2'),
            dict(text='甲。', basis='甲'),
            dict(text='的。', basis='的'),
            dict(text='饭。', basis='饭'),
        ], verified)
        self.assertEqual([item['state'] for item in matched],
                         ['manual_required', 'verified', 'verified', 'verified', 'manual_required', 'manual_required'])
        self.assertEqual(matched[3]['source_refs'], ['ref-b'])

    def test_an_empty_step_says_why_in_the_author_result(self):
        report = dict(kind=results.CHAIN_PROFILE, completion=dict(status='incomplete'), sources={},
            steps=[dict(key='step_1', state='unavailable', rows=[], gaps=['第一步结果无法核对，第二步不能据此交付。']),
                   dict(key='step_2', state='not_delivered', paragraphs=[])])
        author = results.chain_author_result(report)
        self.assertEqual(author['sections']['step_2'], '本次未交付。')
        self.assertIn('无法核对', author['sections']['step_1'])

    def test_readers_never_get_step_text_through_traces(self):
        raw = '未核对的第二步原答'
        node = dict(node_id='step_2', status='success', child_run_id='c', resume_outputs={'text': raw},
                    outputs_summary={'text': {'preview': raw}}, output_preview=raw)
        payload = dict(output='{}', workflow_trace=dict(format='general_workflow_v2', nodes=[node]), events=[])
        results.redact_reader_payload(payload, dict(kind=results.CHAIN_PROFILE))
        self.assertNotIn(raw, str(payload))
        self.assertEqual(payload['workflow_trace']['nodes'][0]['child_run_id'], 'c')
        floor = dict(findings=[dict(conclusion=raw)], original_output=raw)
        parent = dict(output='{}', trace={'evidence_floor': floor}, analysis_result=dict(output='{}', evidence_floor=floor),
                      workflow_trace=dict(nodes=[dict(node_id='step_2', status='success', evidence_floor=floor)]))
        results.redact_reader_payload(parent, dict(kind=results.CHAIN_PROFILE))
        self.assertNotIn(raw, str(parent))
        self.assertEqual(parent['workflow_trace']['nodes'], [dict(node_id='step_2', status='success')])
        child = dict(output='{}', trace={'agent_trace': raw}, workflow_trace={}, events=[raw],
                     analysis_result=dict(output='{}', evidence_floor=floor))
        results.redact_reader_payload(child, dict(kind=results.CHAIN_STEP_PROFILE))
        self.assertNotIn(raw, str(child))

    def test_presentation_withholds_unverified_text_and_keeps_both_step_positions(self):
        report = dict(kind=results.CHAIN_PROFILE, completion=dict(status='incomplete'),
            sources={'ref-a': dict(source_ref='ref-a', excerpt='每日一次，每次一片。')},
            steps=[dict(key='step_1', state='complete', rows=[dict(cells=[['要点', '每日一次，每次一片。']],
                        source_refs=['ref-a'], state='verified')], gaps=[], reused=True),
                   dict(key='step_2', state='incomplete', paragraphs=[dict(text=None, source_refs=[],
                        state='manual_required', reason='依据未找到，待人工核对。')])])
        author = results.chain_author_result(report)
        self.assertEqual([section['key'] for section in author['shape']['sections']], ['step_1', 'step_2'])
        self.assertEqual(author['state'], 'not_checked')
        self.assertEqual(author['reader_parts']['step_1'][0]['source_ids'], ['ref-a'])
        self.assertIn('待人工核对', author['sections']['step_2'])
        units = list(results._chain_units(report))
        self.assertEqual([unit[0] for unit in units], ['step_1:deliverable', 'step_2:deliverable'])
        self.assertIn('沿用上次结果', units[0][1])
        self.assertIsNone(results.chain_author_result(dict(kind='document_sections/v1')))

    def test_second_step_text_is_read_tolerantly_and_bad_format_is_a_named_gap(self):
        fenced = '```json\n{"paragraphs":[{"text":"甲","basis":"乙"}]}\n```'
        self.assertEqual(workflow._second_step(fenced), dict(paragraphs=[dict(text='甲', basis='乙')]))
        self.assertEqual(workflow._second_step('不是 JSON'), dict(paragraphs=[], format_error=True))
        self.assertEqual(workflow._second_step({'rows': []}), dict(paragraphs=[], format_error=True))

    def test_only_the_reader_step_receives_the_bound_file(self):
        material = dict(kind=materials.CHAIN, objects=[dict(file_id='f', material_revision='r', item_key='k')])
        self.assertEqual(workflow.step_input_files(material, node_id='step_1'), ['f'])
        self.assertEqual(workflow.step_input_files(material, node_id='step_2'), [])
        self.assertIsNone(workflow.step_input_files(dict(kind=materials.SECTIONS), node_id='organize'))


if __name__ == '__main__':
    unittest.main()
