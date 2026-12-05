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


def proposal(*texts, multi_step=True, **extra):
    from tests.unit.authoring_workspace_contract_pg import chain_steps
    return dict(processing='material', multi_step=multi_step, name='用药提示',
                step_chain=dict(steps=chain_steps(texts), **extra))


class ChainIdentification(unittest.TestCase):
    def test_only_supported_chain_structure_is_accepted(self):
        draft = proposal(FIRST, SECOND)
        draft['step_chain']['steps'][1]['input'] = 'main_file'
        result = workflow.identify(form(FIRST + SECOND), draft)
        self.assertIsInstance(result, IdentificationQuestion)
        draft['step_chain']['steps'][1].update(input='previous_result', source='published')
        result = workflow.identify(form(FIRST + SECOND), draft)
        self.assertEqual((result.key, result.question), ('workflow-unsupported', workflow.CHAIN_PRIVATE_ONLY))
        from tests.unit.authoring_workspace_contract_pg import confirmed_chain_steps
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_shape_invalid'):
            workflow._chain_requirements(confirmed_chain_steps([FIRST] * 5, ['要点']))

    def test_without_a_declared_multi_step_handoff_the_chain_is_not_claimed(self):
        self.assertIsNone(workflow.identify(form(FIRST + SECOND), proposal(FIRST, SECOND, multi_step=False)))
        self.assertIsNone(workflow.identify(form(FIRST + SECOND), dict(processing='material', multi_step=True)))


class ChainRevision(unittest.TestCase):
    steps = [dict(text=FIRST, columns=['要点']), dict(text=SECOND)]
    def amend(self, before, after):
        change = dict(mark_id='m', choice='self', self_before=before, self_text=after)
        return workflow._amended_steps(self.steps, dict(changes=[change]))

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
