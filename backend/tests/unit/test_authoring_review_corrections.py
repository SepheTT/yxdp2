import unittest
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app.services import authoring_review_compare as compare
from app.services import authoring_review_facts as facts
from app.services import authoring_review_loop as loop
from app.services import authoring_workspace_checking as checking
from app.services import authoring_workspace_document as document
from app.services import authoring_workspace_identity as identity
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_workflow as workflow
from app.services.authoring_form_service import AuthoringFormError
from app.services.authoring_workspace_core import edit_scope
from tests.unit.test_authoring_review_phase0 import Replay, mark, saved_feedback


def document_preview(text, *, citations=None, row_id='same-row'):
    sources = citations if citations is not None else [dict(page_no=1, quote='合成正文')]
    row = dict(unit_id=row_id, pairable=True, state='verified', cells={'value': text}, citations=sources)
    return dict(status='success', output_object=dict(units=[row]),
                result_view=dict(state='done', fields=[dict(key='value', label='字段')]),
                result_completion=dict(state='complete'))


def document_replay(old, new, *, feedback=None):
    return Replay(document, 'old', 'new', previews={'old': old, 'new': new}, feedback=feedback)


def recheck_choice(row, choice):
    return dict(key=row['key'], evidence_digest=row['evidence_digest'], choice=choice)


class AuthoringReviewCorrections(unittest.TestCase):
    def test_document_fields_display_every_explicitly_bound_citation(self):
        name = dict(quote='通用名称：合成名称', page_no=1)
        second_name = dict(quote='通用名称：另一合成名称', page_no=2)
        rows = [dict(unit_id=f'r{index}', pairable=True, citations=[source], cell_claims={
            'name': dict(text=value, citations=[source], state='verified'),
            'form': dict(text='未标注', citations=[source], state='verified'),
            'other': dict(text='缺项', state='unverified'),
        }) for index, (value, source) in enumerate((('合成名称', name), ('另一合成名称', second_name)), 1)]
        labels = [dict(key=key, label=label) for key, label in (
            ('name', '通用名称'), ('form', '剂型'), ('other', '其他'))]
        preview = dict(output_object=dict(units=rows), result_view=dict(fields=labels))
        projected = facts.items('document-file', preview, [])
        for index, source in enumerate((name, second_name), 1):
            with self.subTest(row=index):
                items = facts.mark_facts(projected, f'r{index}')
                self.assertEqual([[cite['quote'] for cite in item['basis']] for item in items],
                                 [[source['quote']], [source['quote']], []])

    def test_row_citations_show_all_sources_without_asserting_individual_binding(self):
        row = dict(unit_id='r1', pairable=True, state='verified',
                   cells={'name': '合成名称', 'form': '未标注'}, citations=[dict(quote='通用名称：合成名称')])
        projected = facts.items('document-file', dict(output_object=dict(units=[row])), [])
        items = facts.mark_facts(projected, 'r1')
        self.assertEqual([item['basis_scope'] for item in items], ['row', 'row'])
        self.assertEqual([[source['quote'] for source in item['basis']] for item in items],
                         [['通用名称：合成名称'], ['通用名称：合成名称']])

    def test_document_fields_keep_shared_quote_for_source_and_converted_values(self):
        citation = dict(quote='1000克', page_no=1)
        row = dict(unit_id='row', pairable=True, cell_claims={
            'source': dict(text='1000克', state='verified', citations=[citation]),
            'converted': dict(text='1 kg', state='verified', citations=[citation]),
        })
        projected = facts.items('document-file', dict(output_object=dict(units=[row])), [])
        self.assertEqual([[source['quote'] for source in item['basis']]
                          for item in facts.mark_facts(projected, 'row')], [['1000克'], ['1000克']])

    def test_document_field_keeps_bound_quote_with_transformed_value_and_sibling_name(self):
        name = dict(quote='样品甲', page_no=1)
        weight = dict(quote='样品甲净重1000克', page_no=1)
        row = dict(unit_id='row', pairable=True, cell_claims={
            'name': dict(text='样品甲', state='verified', citations=[name]),
            'weight': dict(text='1 kg', state='verified', citations=[weight]),
        })
        preview = dict(output_object=dict(units=[row]))
        for shared in (False, True):
            with self.subTest(shared=shared):
                if shared:
                    row['cell_claims']['name']['citations'].append(weight)
                    row['cell_claims']['weight']['citations'].insert(0, name)
                items = facts.items('document-file', preview, [])
                self.assertEqual([source['quote'] for source in facts.public_result(items['field:row:weight'])['basis']],
                                 [name['quote'], weight['quote']] if shared else [weight['quote']])
                self.assertEqual([source['quote'] for source in facts.mark_facts(items, 'row')[0]['basis']],
                                 [name['quote'], weight['quote']] if shared else [name['quote']])

    def test_same_page_normalized_from_locator_and_duplicate_refs_compare_once(self):
        previous = [dict(quote='同一原句', page=2, ref='R1'), dict(quote='同一原句', page_no=2, ref='R2')]
        current = [dict(quote='同一原句', locator=dict(page_no=2), ref='R9')]
        self.assertEqual(compare.original_sources(previous), compare.original_sources(current))
        different_page = [dict(quote='同一原句', locator=dict(page_no=3), ref='R9')]
        self.assertNotEqual(compare.original_sources(previous), compare.original_sources(different_page))
        different_quote = [dict(quote=' 同一原句 ', page_no=2)]
        self.assertNotEqual(compare.original_sources(previous), compare.original_sources(different_quote))

    def test_row_source_change_enters_the_checklist_only_once_across_two_fields(self):
        previews = [document_preview('原值', citations=[dict(quote=quote, page_no=1)]) for quote in ('原句', '换句')]
        for preview in previews:
            preview['output_object']['units'][0]['cells']['other'] = '不变'
        replay = document_replay(*previews)
        change, = replay.read()['review_loop']['review_items']
        self.assertFalse(change['result_changed'])
        self.assertTrue(change['row_source_changed'])
        self.assertTrue(change['row_sources_unbound'])
        self.assertEqual([col['result']['basis'][0]['quote'] for col in [change['before'], *change['runs']]],
                         ['原句', '换句'])

    def test_changed_document_value_has_no_automatic_author_decision(self):
        replay = document_replay(document_preview('原值'), document_preview('  新值  '))
        state = replay.read()['review_loop']
        self.assertTrue(state['can_review'])
        change, = state['review_items']
        self.assertIsNone(change['choice'])
        self.assertEqual(change['review_reasons'], ['changed'])
        self.assertTrue(change['result_changed'])
        self.assertFalse(change['source_changed'])
        self.assertEqual(change['before']['result']['value'], '原值')
        self.assertEqual(change['runs'][0]['result']['value'].strip(), '新值')

    def test_seen_without_mark_is_persisted_and_older_receipt_is_not_recomputed(self):
        replay = document_replay(document_preview('原值'), document_preview('新值'))
        original, = replay.read()['review_loop']['review_items']
        replay.update(review_run_id='new')
        self.assertEqual(replay.admin()['review_items'], [original])
        replay.update(recheck_choice=recheck_choice(original, 'seen'))
        current, = replay.read()['review_loop']['recheck_rows']
        self.assertEqual(current['choice'], 'seen')
        self.assertEqual(replay.read()['review_loop']['review_items'], [])
        self.assertEqual(replay.read()['review_target']['status'], 'needs_update')
        self.assertFalse(replay.admin()['ready'])
        self.assertEqual(replay.admin()['review_items'], [original])
        replay.update(review_run_id='new')
        self.assertTrue(replay.admin()['ready'])
        self.assertEqual(replay.admin()['review_items'], [])

        replay.add('different', version=2, purpose='repeat', base='new', preview=document_preview('另一个值'))
        current, = replay.read()['review_loop']['review_items']
        self.assertIsNone(current['choice'])
        self.assertNotEqual(current['evidence_digest'], original['evidence_digest'])
        self.assertFalse(replay.admin()['ready'])
        self.assertEqual(replay.admin()['review_items'], [])
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_result_changed'):
            replay.update(recheck_choice=recheck_choice(original, 'seen'))

    def test_feedback_origins_and_reasons_are_merged_in_one_submitted_item(self):
        feedback = {'old': saved_feedback(mark('one', 'same-row', '作者反馈原话甲', item_key='field:same-row:value'),
                                         mark('two', 'same-row', '作者反馈原话乙', item_key='field:same-row:value'),
                                         route='execution')}
        replay = document_replay(document_preview('原值'), document_preview('新值'), feedback=feedback)
        current, = replay.read()['review_loop']['review_items']
        self.assertIn('execution', current['review_reasons'])
        self.assertIn('undecided', current['review_reasons'])
        self.assertEqual({(item['run_id'], item['text'], item['route']) for item in current['feedback']},
                         {('old', '作者反馈原话甲', 'execution'), ('old', '作者反馈原话乙', 'execution')})
        replay.update(recheck_choice=recheck_choice(current, 'unfixed'))
        changed, = replay.read()['review_loop']['review_items']
        self.assertEqual(changed['choice'], 'unfixed')
        self.assertEqual(set(changed['review_reasons']), {'execution', 'unfixed'})
        self.assertEqual(changed['feedback'], current['feedback'])
        replay.update(review_run_id='new')
        self.assertEqual(replay.admin()['review_items'], [changed])

    def test_author_can_fix_or_reopen_a_comparison_without_losing_feedback(self):
        key = 'field:same-row:value'
        feedback = {'old': saved_feedback(mark('one', 'same-row', '原意见', item_key=key))}
        replay = document_replay(document_preview('原值'), document_preview('新值'), feedback=feedback)
        pending, = replay.read()['review_loop']['review_items']
        replay.update(recheck_choice=recheck_choice(pending, 'fixed'))
        state = replay.read()['review_loop']
        fixed, = state['recheck_rows']
        self.assertEqual(fixed['choice'], 'fixed')
        self.assertEqual(fixed['feedback'], pending['feedback'])
        self.assertEqual(state['review_items'], [fixed])
        replay.update(review_run_id='new')
        self.assertTrue(replay.admin()['ready'])
        replay.update(recheck_choice=recheck_choice(fixed, 'undecided'))
        self.assertEqual(replay.read()['review_loop']['review_items'], [pending])
        admin = replay.admin()
        self.assertFalse(admin['ready'])
        self.assertEqual(admin['review_items'], [fixed])

    def test_identical_repeat_keeps_author_choice_and_changed_repeat_says_why(self):
        key = 'field:same-row:value'
        feedback = {'old': saved_feedback(mark('one', 'same-row', '原意见', item_key=key))}
        replay = document_replay(document_preview('原值'), document_preview('新值'), feedback=feedback)
        pending, = replay.read()['review_loop']['review_items']
        replay.update(recheck_choice=recheck_choice(pending, 'fixed'))
        replay.add('same', version=2, purpose='repeat', base='new', preview=document_preview('新值'))
        kept, = replay.read()['review_loop']['recheck_rows']
        self.assertEqual([column['run_id'] for column in kept['runs']], ['new', 'same'])
        self.assertEqual(kept['choice'], 'fixed')
        self.assertNotIn('choice_reset', kept)
        replay.add('changed', version=2, purpose='repeat', base='new', preview=document_preview('别的值'))
        reset, = replay.read()['review_loop']['recheck_rows']
        self.assertEqual(reset['choice'], 'undecided')
        self.assertEqual(reset['choice_reset'], 'result')

    def test_choice_follows_the_latest_result_when_a_repeat_goes_back(self):
        key = 'field:same-row:value'
        feedback = {'old': saved_feedback(mark('one', 'same-row', '原意见', item_key=key))}
        for wrong, right, label in ((document_preview('错'), document_preview('对'), 'value'),
                                    (document_preview('同', citations=[dict(page_no=1, quote='旧原文')]),
                                     document_preview('同', citations=[dict(page_no=1, quote='新原文')]), 'source')):
            with self.subTest(label):
                replay = document_replay(document_preview('原值'), wrong, feedback=deepcopy(feedback))
                replay.add('right', version=2, purpose='repeat', base='new', preview=right)
                row, = replay.read()['review_loop']['review_items']
                replay.update(recheck_choice=recheck_choice(row, 'fixed'))
                replay.add('wrong-again', version=2, purpose='repeat', base='new', preview=deepcopy(wrong))
                row, = replay.read()['review_loop']['review_items']
                self.assertEqual(row['choice'], 'undecided')
                self.assertEqual(row['choice_reset'], 'result')
                replay.update(review_run_id='wrong-again')
                submitted, = replay.admin()['review_items']
                self.assertEqual(submitted['choice'], 'undecided')

    def test_reference_number_alone_does_not_clear_choice_but_new_page_does(self):
        key = 'field:same-row:value'
        feedback = {'old': saved_feedback(mark('one', 'same-row', '原意见', item_key=key))}
        cite = lambda ref, page=1: [dict(page_no=page, quote='合成正文', source_ref=ref)]
        replay = document_replay(document_preview('原值'), document_preview('新值', citations=cite('R1')),
                                 feedback=feedback)
        row, = replay.read()['review_loop']['review_items']
        replay.update(recheck_choice=recheck_choice(row, 'fixed'))
        replay.add('renumbered', version=2, purpose='repeat', base='new',
                   preview=document_preview('新值', citations=cite('R9')))
        self.assertEqual(replay.read()['review_loop']['review_items'][0]['choice'], 'fixed')
        replay.add('moved', version=2, purpose='repeat', base='new',
                   preview=document_preview('新值', citations=cite('R9', page=2)))
        self.assertEqual(replay.read()['review_loop']['review_items'][0]['choice'], 'undecided')

    def test_reset_reason_reads_feedback_content(self):
        key = 'field:same-row:value'
        replay = document_replay(document_preview('A'), document_preview('B'), feedback={
            'old': saved_feedback(mark('one', 'same-row', '请补资料', item_key=key))})
        choice = dict(mark_id='one', route='materials', item_key=key)
        replay.update(feedback_run_id='old', review_choice=dict(choice, material_note=dict(action='missing', text='甲')))
        row, = replay.read()['review_loop']['review_items']
        replay.update(recheck_choice=recheck_choice(row, 'fixed'))
        replay.update(feedback_run_id='old', review_choice=dict(choice, material_note=dict(action='missing', text='乙')))
        row, = replay.read()['review_loop']['review_items']
        self.assertEqual((row['choice'], row['choice_reset']), ('undecided', 'feedback'))

    def test_new_feedback_on_same_item_requires_review_after_its_own_trial(self):
        key = 'field:same-row:value'
        feedback = {'old': saved_feedback(mark('first', 'same-row', '原意见', item_key=key))}
        replay = document_replay(document_preview('A'), document_preview('B'), feedback=feedback)
        first, = replay.read()['review_loop']['review_items']
        replay.update(recheck_choice=recheck_choice(first, 'fixed'))
        replay.update(review_run_id='new')
        submitted, = replay.admin()['review_items']
        self.assertEqual(submitted['choice'], 'fixed')

        new_unit, = replay.read()['views']['new']['units']
        state = replay.update(feedback_run_id='new', marks=[dict(
            mark_id='next', unit_id=new_unit['unit_id'], unit_digest=new_unit['unit_digest'],
            run_id='new', text='新版还有一条问题')])
        pending, = state['review_loop']['review_items']
        self.assertEqual(pending['choice'], 'undecided')
        self.assertNotEqual(pending['evidence_digest'], first['evidence_digest'])
        self.assertEqual([(entry['run_id'], entry['text']) for entry in pending['feedback']],
                         [('old', '原意见'), ('new', '新版还有一条问题')])
        self.assertEqual(pending['before']['run_id'], 'new')
        self.assertEqual(pending['before']['result']['value'], 'B')
        self.assertEqual(pending['runs'], [])
        self.assertEqual(pending['other_runs'], [])
        self.assertFalse(replay.admin()['ready'])

        replay.add('later', version=2, purpose='repeat', base='new', preview=document_preview('C'))
        pending, = replay.read()['review_loop']['review_items']
        self.assertEqual([column['run_id'] for column in pending['runs']], ['later'])
        self.assertEqual(pending['choice_reset'], 'feedback')
        replay.update(review_run_id='later')
        self.assertEqual(replay.admin()['review_items'], [pending])

    def test_secondary_receipt_keeps_main_materials_feedback_and_other_changes(self):
        key = 'field:same-row:value'
        previous, current = document_preview('A'), document_preview('B')
        previous['output_object']['units'][0]['cells']['other'] = '另一个旧值'
        current['output_object']['units'][0]['cells']['other'] = '另一个新值'
        feedback = {'old': saved_feedback(mark('first', 'same-row', '主资料的反馈', item_key=key))}
        replay = document_replay(previous, current, feedback=feedback)
        checklist = replay.read()['review_loop']['review_items']
        self.assertEqual(len(checklist), 2)
        replay.add('secondary', version=2, purpose='secondary', base='new', preview=document_preview('X'),
                   material={'material_id': 'other', 'material_revision': 'r1'})
        replay.state['current'] = dict(run_id='secondary', version_id='v2')

        self.assertEqual(replay.read()['review_loop']['review_items'], checklist)
        replay.update(review_run_id='secondary')
        reviewed = replay.admin()
        self.assertTrue(reviewed['ready'])
        self.assertEqual(reviewed['run_id'], 'secondary')
        self.assertEqual(reviewed['review_items'], checklist)

    def test_receipt_hides_unmatched_feedback_when_its_origin_becomes_unreadable(self):
        feedback = {'old': saved_feedback(mark('whole', None, '已撤回来源中的整份反馈'))}
        replay = document_replay(document_preview('A'), document_preview('A'), feedback=feedback)
        replay.update(review_run_id='new')
        original, = replay.admin()['review_items']
        self.assertIsNone(original['before'])
        self.assertTrue(all(column['result'] is None for column in original['runs']))
        self.assertEqual(original['feedback'][0]['text'], '已撤回来源中的整份反馈')

        original_mock_store = replay.mock_store

        def preview(_conn, attempt, **_):
            if attempt['run_id'] == 'old':
                raise HTTPException(404)
            return replay.previews[attempt['run_id']]

        def mock_store(context):
            original_mock_store(context)
            context.enter_context(patch.object(workspace, '_preview', side_effect=preview))

        with patch.object(replay, 'mock_store', side_effect=mock_store):
            self.assertTrue(replay.read()['feedback']['old']['unavailable'])
            admin = replay.admin()
            self.assertFalse(admin['ready'])
            self.assertEqual(admin['review_items'], [])

    def test_other_completed_repeat_keeps_middle_change_when_latest_restores_original(self):
        replay = document_replay(document_preview('A'), document_preview('A'))
        replay.add('early', version=2, purpose='repeat', base='new', preview=document_preview('A'))
        replay.update(review_run_id='early')
        self.assertTrue(replay.admin()['ready'])
        replay.add('middle', version=2, purpose='repeat', base='new', preview=document_preview('B'))
        replay.add('latest', version=2, purpose='repeat', base='new', preview=document_preview('A'))
        self.assertFalse(replay.admin()['ready'])
        change, = replay.read()['review_loop']['review_items']
        self.assertTrue(change['result_changed'])
        self.assertEqual([column['run_id'] for column in change['runs']], ['new', 'early'])
        middle, = change['other_runs']
        self.assertEqual((middle['run_id'], middle['result']['value']), ('middle', 'B'))
        replay.update(review_run_id='early')
        self.assertEqual(replay.admin()['run_id'], 'early')
        self.assertEqual(replay.admin()['review_items'], [change])
        replay.update(review_run_id='latest')
        current = replay.admin()
        self.assertEqual(current['run_id'], 'latest')
        self.assertEqual(current['review_items'][0]['other_runs'], [middle])

    def test_review_pairs_only_later_trials_on_the_same_material(self):
        replay = document_replay(document_preview('原值'), document_preview('原值'))
        replay.add('repeat', version=2, purpose='repeat', base='new', preview=document_preview('原值'))
        replay.add('secondary', version=2, purpose='secondary', base='new', preview=document_preview('其他材料'),
                   material={'material_id': 'other', 'material_revision': 'r1'})
        state = replay.read()['review_loop']
        self.assertTrue(state['can_review'])
        self.assertEqual(state['review_items'], [])

    def test_secondary_material_repeat_invalidates_receipt_and_reaches_admin(self):
        replay = document_replay(document_preview('A'), document_preview('A'))
        material = {'material_id': 'second', 'material_revision': 'r1'}
        replay.add('second-first', version=2, purpose='secondary', base='new', preview=document_preview('X'), material=material)
        replay.update(review_run_id='new')
        self.assertTrue(replay.admin()['ready'])
        self.assertEqual(replay.admin()['review_items'], [])
        replay.add('second-next', version=2, purpose='secondary', base='new', preview=document_preview('Y'), material=material)
        self.assertFalse(replay.admin()['ready'])
        row, = replay.read()['review_loop']['review_items']
        self.assertEqual((row['before']['run_id'], row['runs'][0]['run_id']), ('second-first', 'second-next'))
        self.assertTrue(row['result_changed'])
        replay.update(review_run_id='new')
        self.assertEqual(replay.admin()['review_items'], [row])

    def test_switching_active_material_keeps_prior_material_execution_feedback(self):
        replay = document_replay(document_preview('A'), document_preview('A'))
        replay.save_feedback('old', saved_feedback(mark('one', 'same-row', '原材料要带上', item_key='field:same-row:value'),
                                                   route='execution'))
        original, = replay.read()['review_loop']['review_items']
        replay.add('switch', version=2, purpose='material', base='new', preview=document_preview('X'),
                   material={'material_id': 'second', 'material_revision': 'r1'})
        replay.state['current'] = dict(run_id='switch', version_id='v2')
        replay.update(review_run_id='switch')
        self.assertEqual(replay.admin()['review_items'], [original])

    def test_material_note_is_submitted_and_editing_it_invalidates_same_run_receipt(self):
        replay = document_replay(document_preview('A'), document_preview('A'), feedback={
            'old': saved_feedback(mark('one', 'same-row', '请补资料', item_key='field:same-row:value'))})
        choice = dict(mark_id='one', route='materials', item_key='field:same-row:value')
        for text in ('原文甲', '原文乙'):
            note = dict(action='missing', text=text)
            replay.update(feedback_run_id='old', review_choice=dict(choice, material_note=note))
            live = replay.read()['review_loop']
            self.assertNotIn('states', live)
            row, = live['review_items']
            self.assertEqual(row['feedback'][0]['material_note'], note)
            if text == '原文乙':
                self.assertFalse(replay.admin()['ready'])
                self.assertEqual(replay.admin()['review_items'][0]['feedback'][0]['material_note']['text'], '原文甲')
            replay.update(review_run_id='new')
            self.assertEqual(replay.admin()['review_items'], [row])

    def test_published_snapshot_matches_admin_and_rejects_recheck(self):
        replay = document_replay(document_preview('A'), document_preview('B'))
        original, = replay.read()['review_loop']['review_items']
        replay.update(review_run_id='new')
        replay.update(recheck_choice=recheck_choice(original, 'seen'))
        replay.published = True
        author = replay.read()
        self.assertEqual(author['review_loop']['review_items'], [])
        self.assertEqual(author['review_target']['review_items'], [original])
        self.assertEqual(author['review_target']['review_items'], replay.admin()['review_items'])
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_review_target_changed'):
            replay.update(recheck_choice=recheck_choice(original, 'undecided'))

    def test_prior_material_feedback_survives_when_new_version_has_no_result_there(self):
        replay = document_replay(document_preview('A'), dict(document_preview('A'), status='failed'))
        replay.save_feedback('old', saved_feedback(mark('one', 'same-row', '原材料要带上', item_key='field:same-row:value'),
                                                   route='execution'))
        replay.add('switch', version=2, purpose='material', base='new', preview=document_preview('X'),
                   material={'material_id': 'second', 'material_revision': 'r1'})
        replay.state['current'] = dict(run_id='switch', version_id='v2')
        replay.update(review_run_id='switch')
        admin = replay.admin()
        self.assertTrue(admin['ready'])
        row, = admin['review_items']
        self.assertEqual([entry['text'] for entry in row['feedback']], ['原材料要带上'])
        self.assertEqual((row['before']['run_id'], row['runs'], row['no_complete_result']), ('old', [], True))

    def test_released_list_cannot_be_resubmitted_with_new_feedback(self):
        replay = document_replay(document_preview('A'), document_preview('A'))
        replay.update(review_run_id='new')
        self.assertEqual(replay.admin()['review_items'], [])
        replay.published = True
        replay.save_feedback('new', saved_feedback(mark('late', 'same-row', '发布后才补的反馈')))
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_review_target_changed'):
            replay.update(review_run_id='new')
        self.assertEqual(replay.admin()['review_items'], [])

    def assert_rows_follow_unchanged_field(self, before_rows, after_rows, *, item_key_field, expected, by_order):
        def preview(rows, run):
            units = [dict(unit_id=f'{run}-{index}', pairable=False, state='verified', cells=cells,
                          citations=[dict(page_no=1, quote=quote, unit_key=f'k{place}') for place, quote in enumerate(quotes)])
                     for index, (cells, quotes) in enumerate(rows)]
            fields = [dict(key=key, label=key) for key in rows[0][0]]
            return dict(status='success', output_object=dict(units=units),
                        result_view=dict(state='done', fields=fields), result_completion=dict(state='complete'))
        replay = document_replay(preview(before_rows, 'old'), preview(after_rows, 'new'))
        with ExitStack() as context:
            replay.mock_store(context)
            projected = facts.run_facts(replay.conn, document, replay.state['attempts']['old'],
                                        replay.previews['old'], [], user_id='author')
        key, = [key for key, item in projected.items() if item['unit_id'] == 'old-0' and item['_field'] == item_key_field]
        replay.save_feedback('old', saved_feedback(mark('row', 'old-0', '照录原文，带序号', item_key=key)))
        rows = replay.read()['review_loop']['recheck_rows']
        target, = [row for row in rows if row['feedback']]
        self.assertEqual(target['runs'][0]['result']['value'], expected)
        self.assertEqual(target.get('paired_by_order', False), by_order)
        self.assertFalse(any(row['pairing_changed'] for row in rows))

    def test_rows_pair_by_order_when_the_author_changed_the_only_distinguishing_field(self):
        # The cells of the local walkthrough runs: version 3 trial 5 and version 4 trial 7.
        quotes = ['通用名称：灭菌注射用水', '[规格](1)100ml (2)500ml', '[贮藏]密闭保存。']
        row = lambda spec: (dict(name='灭菌注射用水', spec=spec, form='未标注', storage='密闭保存。'), quotes)
        self.assert_rows_follow_unchanged_field([row('100ml'), row('500ml')], [row('(1)100ml'), row('(2)500ml')],
                                                item_key_field='spec', expected='(1)100ml', by_order=True)

    def test_rows_pair_by_another_field_when_both_rows_changed_their_key_field(self):
        row = lambda code, value: (dict(code=code, value=value), [f'编号{code}', f'取值{value}'])
        self.assert_rows_follow_unchanged_field([row('A1', '甲'), row('A2', '乙')], [row('B2', '乙'), row('B1', '甲')],
                                                item_key_field='code', expected='B1', by_order=False)

    def document_rows_replay(self, before, after, *, target):
        """Rows are (cells, anchor); every cell cites one quote carrying its value at that anchor."""
        def preview(rows, run):
            units = [dict(unit_id=f'{run}-{index}', pairable=False, state='verified', cells=cells,
                          citations=[dict(page_no=1, quote=f'{field}：{value}', unit_key=f'{anchor}{field}')
                                     for field, value in cells.items()])
                     for index, (cells, anchor) in enumerate(rows)]
            return dict(status='success', output_object=dict(units=units), result_completion=dict(state='complete'),
                        result_view=dict(state='done', fields=[dict(key=key, label=key) for key in rows[0][0]]))
        replay = document_replay(preview(before, 'old'), preview(after, 'new'))
        with ExitStack() as context:
            replay.mock_store(context)
            projected = facts.run_facts(replay.conn, document, replay.state['attempts']['old'],
                                        replay.previews['old'], [], user_id='author')
        row_index, field = target
        key, = [key for key, item in projected.items() if item['unit_id'] == f'old-{row_index}' and item['_field'] == field]
        replay.save_feedback('old', saved_feedback(mark('row', f'old-{row_index}', '照录原文', item_key=key)))
        return {(row['before'] or {}).get('result', {}).get('label') if row['before'] else row['runs'][0]['result']['label']: row
                for row in replay.read()['review_loop']['recheck_rows']}

    def test_swapped_target_values_do_not_pair_rows_by_the_changed_field(self):
        rows = self.document_rows_replay(
            [(dict(code='A1', name='甲'), 'k'), (dict(code='A2', name='乙'), 'k')],
            [(dict(code='A2', name='甲'), 'k'), (dict(code='A1', name='乙'), 'k')], target=(0, 'code'))
        row = rows['1 · code']
        self.assertEqual((row['before']['result']['value'], row['runs'][0]['result']['value']), ('A1', 'A2'))
        self.assertTrue(row['result_changed'])
        self.assertFalse(row.get('paired_by_order', False))
        self.assertNotIn('1 · name', rows)

    def test_reordered_rows_keep_the_row_whose_original_did_not_move(self):
        name = '灭菌注射用水'
        rows = self.document_rows_replay(
            [(dict(name=name, spec='100ml'), 'k'), (dict(name=name, spec='500ml'), 'k')],
            [(dict(name=name, spec='500ml'), 'k'), (dict(name=name, spec='100ml'), 'moved')], target=(0, 'name'))
        target, = [row for row in rows.values() if row['feedback']]
        # The 100ml row moved to second place and its original moved; it still meets the old 100ml row.
        self.assertEqual(target['runs'][0]['result']['label'], '2 · name')
        self.assertFalse(target.get('paired_by_order', False))
        self.assertFalse(any(row['pairing_changed'] or row['result_changed'] for row in rows.values()))

    def test_whole_group_name_match_wins_over_one_coincidentally_equal_form(self):
        rows = self.document_rows_replay(
            [(dict(code='A1', name='甲', form='片'), 'k'), (dict(code='A2', name='乙', form='液'), 'k')],
            [(dict(code='B1', name='甲', form='丸'), 'k'), (dict(code='B2', name='乙', form='片'), 'k')],
            target=(0, 'code'))
        code = rows['1 · code']
        self.assertEqual((code['before']['result']['value'], code['runs'][0]['result']['value']), ('A1', 'B1'))
        self.assertEqual(rows['1 · form']['runs'][0]['result']['value'], '丸')
        self.assertFalse(any(row.get('paired_by_order') or row['pairing_changed'] for row in rows.values()))

    def test_conflicting_whole_group_identities_never_pair_silently(self):
        rows = self.document_rows_replay(
            [(dict(code='A1', name='甲', form='片'), 'k'), (dict(code='A2', name='乙', form='液'), 'k')],
            [(dict(code='B1', name='甲', form='液'), 'k'), (dict(code='B2', name='乙', form='片'), 'k')],
            target=(0, 'code'))
        # Name pairs the rows straight, form pairs them crosswise: fall back to order and say so.
        code = rows['1 · code']
        self.assertEqual((code['before']['result']['value'], code['runs'][0]['result']['value']), ('A1', 'B1'))
        self.assertTrue(all(row.get('paired_by_order') for row in rows.values() if row['runs']))

    def test_added_row_leaves_uniquely_named_rows_paired(self):
        rows = self.document_rows_replay(
            [(dict(code='A1', name='甲'), 'k'), (dict(code='A2', name='乙'), 'k')],
            [(dict(code='B1', name='甲'), 'k'), (dict(code='B2', name='乙'), 'k'), (dict(code='B3', name='丙'), 'k')],
            target=(0, 'code'))
        self.assertEqual((rows['1 · code']['before']['result']['value'], rows['1 · code']['runs'][0]['result']['value']),
                         ('A1', 'B1'))
        self.assertEqual(rows['2 · code']['runs'][0]['result']['value'], 'B2')
        added = rows['3 · name']
        self.assertIsNone(added['before'])
        self.assertTrue(added['pairing_changed'])
        self.assertFalse(any(row['pairing_changed'] for label, row in rows.items() if not label.startswith('3 ·')))
        self.assertFalse(any(row.get('paired_by_order') for row in rows.values()))

    def test_ordinary_file_delivery_reads_sent_text_from_the_same_file_revision(self):
        preview = document_preview('A')
        preview['output_object']['coverage'] = dict(expected=1, delivered=1, gaps=[], units=[dict(
            unit_key='u1', ordinal=1, state='delivered', page_no=1, sent_ranges=[[0, 4]])])
        replay = document_replay(preview, document_preview('A'))
        replay.file_texts = {'u1': '合成正文内容'}
        with ExitStack() as context:
            replay.mock_store(context)
            item, = facts.run_facts(replay.conn, document, replay.state['attempts']['old'], preview, [],
                                    user_id='author').values()
        entry, = facts.public_result(item, include_delivery=True)['delivery']['entries']
        self.assertEqual(entry['excerpt'], '合成正文')
        material = dict(material_id='file', material_revision='saved')
        opened = SimpleNamespace(manifest=lambda: {'material_revision': 'changed'}, units=())
        with patch('app.services.ordinary_file_material.open_material', return_value=opened):
            self.assertEqual(facts._material_texts(None, material, 'author'), {})

    def test_feedback_on_second_repeat_uses_its_result_and_waits_for_a_later_same_material_trial(self):
        replay = document_replay(document_preview('初稿'), document_preview('初跑'))
        replay.add('first', version=2, purpose='repeat', base='new', preview=document_preview('补跑一'))
        replay.add('second', version=2, purpose='repeat', base='new', preview=document_preview('补跑二'))
        replay.add('different', version=2, purpose='secondary', base='new', preview=document_preview('另一份材料'),
                   material={'material_id': 'other', 'material_revision': 'r1'})
        key = 'field:same-row:value'
        replay.save_feedback('second', saved_feedback(mark('late', 'same-row', '补跑二的意见', item_key=key)))
        row, = [row for row in replay.read()['review_loop']['review_items'] if row['feedback']]
        self.assertEqual(row['before']['run_id'], 'second')
        self.assertEqual(row['before']['result']['value'], '补跑二')
        self.assertEqual(row['runs'], [])
        self.assertEqual(row['other_runs'], [])
        self.assertEqual(row['feedback'][0]['run_id'], 'second')
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_result_changed'):
            replay.update(recheck_choice=recheck_choice(row, 'fixed'))
        replay.add('later', version=2, purpose='repeat', base='new', preview=document_preview('补跑三'))
        row, = [row for row in replay.read()['review_loop']['review_items'] if row['feedback']]
        self.assertEqual([column['run_id'] for column in row['runs']], ['later'])
        self.assertEqual(row['runs'][0]['result']['value'], '补跑三')

    def test_legacy_saved_feedback_and_receipt_open_without_reusing_expectations(self):
        key = 'field:same-row:value'
        saved = saved_feedback(mark('mark', 'same-row', '历史意见', item_key=key), route='requirements')
        saved['review_choices']['mark'].update(expectation={'contains': ['历史期望']}, expectation_key='obsolete')
        replay = document_replay(document_preview('原值'), document_preview('新值'), feedback={'old': saved})
        replay.state['review_target'] = dict(run_id='new', version_id='v2', manual_items=[{'label': '历史判定'}])
        workbench = replay.read()
        self.assertIn('重新确认', workbench['review_loop']['legacy_notice'])
        legacy = workbench['feedback']['old']['review_choices']['mark']
        self.assertEqual(legacy, dict(route='requirements', item_key=key))
        self.assertEqual(workbench['review_target']['status'], 'needs_update')
        self.assertIn('重新提交', workbench['review_target']['message'])
        admin = replay.admin()
        self.assertFalse(admin['ready'])
        self.assertIn('重新提交', admin['message'])
        self.assertEqual(admin['review_items'], [])
        changed, = workbench['review_loop']['review_items']
        self.assertEqual(changed['feedback'][0]['text'], '历史意见')
        self.assertEqual(changed['review_reasons'], ['undecided'])

    def test_duplicate_document_keys_are_not_treated_as_a_matched_value(self):
        current = document_preview('新值')
        current['output_object']['units'].append(deepcopy(current['output_object']['units'][0]))
        current['output_object']['units'][1]['cells']['value'] = '另一个新值'
        replay = document_replay(document_preview('原值'), current)
        changes = replay.read()['review_loop']['review_items']
        change, = [row for row in changes if row['before'] and row['before']['result']]
        self.assertIsNone(change['runs'][0]['result'])
        self.assertTrue(all(row['pairing_changed'] and not row['result_changed'] for row in changes))
        self.assertEqual({row['runs'][0]['result']['value'] for row in changes if row is not change},
                         {'新值', '另一个新值'})

    def test_entire_revision_respects_adapter_coverage_and_explicit_incomplete(self):
        for completion, expected_pairs in [
            ({'state': 'complete', 'coverage_known': False}, 1),
            ({'state': 'complete', 'coverage_known': True}, 2),
            ({'state': 'incomplete', 'coverage_known': True}, 1),
        ]:
            with self.subTest(completion=completion, expected_pairs=expected_pairs):
                preview = dict(status='success', result_completion=completion, workspace_result=dict(
                    schema_version='check_items/v1', items=[dict(object_id='obj', check_id='check')],
                    completion=dict(expected_pairs=expected_pairs)))
                self.assertFalse(loop.complete(checking, preview))
        self.assertFalse(loop.complete(SimpleNamespace(assess_run=lambda preview: True),
                                       {'result_completion': {'state': 'incomplete'}}))

    def test_review_limits_follow_actual_version_references_and_adapter(self):
        material = dict(material_id='sample')
        old = dict(run_id='old', version_id='v1', purpose='initial', sequence=0, material=material,
                   reference_readiness={'file': 'old'})
        primary = dict(run_id='new', version_id='v2', purpose='revision', sequence=1, material=material,
                       base={'run_id': 'old'})
        previews = {run_id: dict(status='success') for run_id in ('old', 'new', 'swap', 'swap-again')}
        views = {run_id: dict(units=[]) for run_id in previews}
        for key in ('table-checking', 'document-file', 'record-checking', 'record-writing', 'fixed-workflow'):
            for references in ({'file': 'old'}, {'file': 'new'}, {'file': 'old', 'added': 'ready'}, {}):
                with self.subTest(adapter=key, references=references):
                    new = dict(primary, reference_readiness=references)
                    ws = dict(attempts={'old': old, 'new': new}, current=new,
                              review_target=dict(run_id='new', version_id='v2'))
                    adapter = SimpleNamespace(KEY=key, assess_run=lambda preview: True)
                    unused_delta = {'new': dict(reference_delta={'add_file_ids': ['draft']})}
                    with patch.object(facts, 'run_facts', return_value={}):
                        state = loop.project(None, ws, adapter, previews, views, unused_delta,
                                             user_id='author', review_ready=True)
                    expected = [loop.TABLE_LIMIT] if key == 'table-checking' else []
                    if references != old['reference_readiness']:
                        expected.append(loop.REFERENCE_LIMIT)
                    self.assertEqual(state['limits'], expected)
                    swap = dict(new, run_id='swap', purpose='material', sequence=2, base={'run_id': 'new'},
                                material={'material_id': 'replacement'})
                    swap_again = dict(swap, run_id='swap-again', sequence=3, base={'run_id': 'swap'},
                                      material={'material_id': 'third'})
                    with patch.object(facts, 'run_facts', return_value={}):
                        attempts = {**ws['attempts'], 'swap': swap, 'swap-again': swap_again}
                        after_swap = loop.project(None, dict(ws, current=swap_again, attempts=attempts), adapter,
                            previews, views, unused_delta, user_id='author', review_ready=True)
                    self.assertEqual(after_swap['limits'], expected)
                    ws['review_target'].update(review_digest='saved-receipt', limits=state['limits'])
                    with patch.object(identity, 'version_root', return_value=dict(workspace=ws, state='draft')), \
                         patch.object(identity, '_review_state', return_value=(ws['review_target'], state)), \
                         patch.object(identity, 'fetch_one', return_value=None):
                        readiness = identity.review_readiness(None, {'skill_version_id': 'v2'})
                    self.assertEqual(readiness['limits'], expected)

    def test_unique_editable_paragraph_or_step_is_only_related_to_result(self):
        text = '检查每一项的具体结果。'
        for adapter_key, scope, unit_id, expected in [
            ('record-writing', 'section', 'material:0', 'related'),
            ('fixed-workflow', 'step', 'part:step_1:deliverable', 'related'),
            ('document-file', 'full', 'row:1', 'related'),
            ('record-checking', 'check', 'obj:check', 'exact'),
            ('table-checking', 'grouping', 'obj:check', 'related'),
        ]:
            with self.subTest(adapter_key=adapter_key):
                adapter = SimpleNamespace(KEY=adapter_key,
                    self_edit_scopes=lambda *args: {scope: edit_scope(scope, [(0, len(text))])},
                    self_edit_instructions=lambda *args: {scope: ('标题', text)})
                self.assertEqual(facts.requirements(None, adapter, 'v1', {}, text, unit_id)[0]['status'], expected)

    def test_workflow_retry_scope_uses_only_execution_marks(self):
        marks = [dict(mark_id='selected', unit_id='part:step_1:deliverable'),
                 dict(mark_id='saved', unit_id=None), dict(mark_id='material', unit_id='part:step_2:deliverable')]
        feedback = dict(marks=marks, changes=[], review_choices={
            'selected': {'route': 'execution'}, 'saved': {'route': 'saved'}, 'material': {'route': 'materials'}})
        form = SimpleNamespace(authoring_entry=SimpleNamespace(original_text='B1 执行检查'),
                               model_copy=lambda **kw: form)
        with patch.object(workflow, 'fetch_one'), patch.object(workflow.bindings, 'declaration', return_value={
                'kind': workflow.materials.CHAIN, 'requirements': {}}), patch.object(
                workflow, '_source', return_value={}):
            _, _, source = workflow.prepare_revision(None, {}, {'version_id': 'v1'}, form,
                'B1 执行检查', [], feedback, user_id='author', is_admin=False)
            self.assertTrue(workflow.retry_marked_feedback(feedback))
            self.assertEqual(source, {'retry_marked_units': ['part:step_1:deliverable']})
            feedback['review_choices']['selected']['route'] = 'saved'
            self.assertFalse(workflow.retry_marked_feedback(feedback))
            self.assertEqual(workflow.prepare_revision(None, {}, {'version_id': 'v1'}, form,
                'B1 执行检查', [], feedback, user_id='author', is_admin=False), (None, None, None))
