from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import authoring_workspace_core as core
from app.services.authoring_form_service import AuthoringFormError


def replay_target(test, *, run_id, skill_id, original_version, next_version_id, material, parts, author_text,
                  before, after):
    original_material = deepcopy(material)
    units = core.result_units(run_id, parts)
    test.assertEqual(len({unit['unit_id'] for unit in units}), len(units))
    marks = [dict(mark_id=str(index), run_id=run_id, unit_id=unit['unit_id'],
                  unit_digest=unit['unit_digest'], text='核对这处') for index, unit in enumerate(units[:2])]
    test.assertEqual(len(core.checked_marks(run_id, units, marks, [marks[0]])), 2)
    for forged in [dict(marks[0], run_id='another'), dict(marks[0], unit_digest='old')]:
        with test.assertRaisesRegex(AuthoringFormError, 'workspace_result_changed'):
            core.checked_marks(run_id, units, marks, [forged])
    suggestions = [dict(mark_id=marks[0]['mark_id'], before=before, after=after)]
    changes = core.merge_changes(author_text, marks, suggestions)
    changes[0]['choice'], changes[1]['choice'] = 'apply', 'skip'
    revised = core.confirmed_text(author_text, changes)
    test.assertEqual(revised, author_text.replace(before, after, 1))
    test.assertNotEqual(revised, author_text)
    v2 = dict(original_version, skill_version_id=next_version_id, logic_notes=revised)
    adapter = SimpleNamespace(build_preview_request=lambda version, frozen: {'inputs': frozen})
    skill, target, request = core.preview_call(skill_id=skill_id, version_id=next_version_id, version=v2, material=material,
                                                adapter=adapter, author_text=revised)
    test.assertEqual((skill, target), (skill_id, next_version_id))
    test.assertEqual(request.inputs, original_material)
    test.assertEqual(material, original_material)
    with test.assertRaisesRegex(AuthoringFormError, 'workspace_version_source_changed'):
        core.preview_call(skill_id=skill_id, version_id=next_version_id, version=original_version, material=material,
                          adapter=adapter, author_text=revised)
    return len(units), sum(bool(unit['source_ids']) for unit in units)


class WorkspaceCoreTests(unittest.TestCase):
    def test_target_version_and_material_are_checked_at_preview_boundary(self):
        for input_key in ('scope', 'value'):
            with self.subTest(input_key=input_key):
                original = ' \r\n😀逐字保留。\n '
                v1 = dict(skill_id='skill', skill_version_id='v1', logic_notes=original,
                    input_schema={'fields': [{'key': input_key, 'required': True}]})
                self.assertEqual(replay_target(self, run_id='run', skill_id='skill', original_version=v1,
                    next_version_id='v2', material={input_key: {'test': 1}},
                    parts=[('one', '第一处', ['a']), ('two', '第二处', [])], author_text=original,
                    before='逐字保留。', after='逐字保留。另列一项。'), (2, 1))

    def test_changes_are_located_on_same_original_and_overlap_is_rejected(self):
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edits_overlap'):
            core.confirmed_text('一二三四', [
                dict(mark_id='a', choice='apply', before='一二', after='改'),
                dict(mark_id='b', choice='self', self_before='二三', self_text='手改')])
        self.assertEqual(core.confirmed_text('保留', [dict(choice='skip')]), '保留')
        change, = core.merge_changes('重重', [{'mark_id': 'm'}], [dict(mark_id='m', before='重', after='新')])
        self.assertEqual(change['diagnosis_issue'], 'span_invalid')
        self.assertNotIn('before', change)

    def test_diagnosis_keeps_valid_suggestion_and_explains_each_rejection(self):
        text = '甲。乙。丙。'
        first, second, third = core.sentence_anchors(text)
        marks = [dict(mark_id=key) for key in ('good', 'missing', 'stale', 'empty', 'same', 'multiple', 'unmatched')]
        def edit(mark_id, sentence_id, replacement):
            return dict(mark_id=mark_id, sentence_id=sentence_id, replacement=replacement, disposition='edit')
        valid = edit('good', first, '改甲。')
        changes = core.merge_changes(text, marks, [valid, valid, edit('good', 'stale', '其他。'),
            edit('missing', None, '改。'), edit('stale', 'stale', '改。'), edit('empty', second, ' '),
            edit('same', second, '乙。'), edit('multiple', second, '改乙。'), edit('multiple', third, '改丙。')])
        self.assertEqual((changes[0]['before'], changes[0]['after']), ('甲。', '改甲。'))
        self.assertEqual([change['diagnosis_issue'] for change in changes[1:]],
            ['sentence_missing', 'sentence_unknown', 'replacement_invalid', 'replacement_unchanged',
             'mark_conflict', 'mark_unmatched'])
        for change in changes[1:]:
            self.assertNotIn('before', change)
            self.assertIn('自己改', change['evidence'])

    def test_sentence_anchors_preserve_utf16_whitespace_and_decimals(self):
        text = '😀 1.2；留在同句。\r\n 原样？再保留！\n重复。重复。'
        anchors = core.sentence_anchors(text)
        self.assertEqual(list(anchors.values()), [
            ('😀 1.2；留在同句。', 0, 12), (' 原样？', 14, 18), ('再保留！', 18, 22)])
        self.assertEqual(list(anchors), list(core.sentence_anchors(text)))
        self.assertFalse(set(anchors) & core.sentence_anchors(text + '新。').keys())

    def test_numbered_suggestions_respect_batch_overlap_and_section_boundaries(self):
        from app.services.authoring_workspace_writing import validate_edit_span

        text = '甲乙。丙丁。戊己。'
        first, second, third = core.sentence_anchors(text)
        suggestions = [dict(mark_id=mark, sentence_id=sentence, replacement='改。',
                            disposition='edit') for mark, sentence in [
            ('a', first), ('b', second), ('c', second), ('d', third), ('e', 'unknown'),
        ]]
        marks = [{'mark_id': s['mark_id']} for s in suggestions]
        shape = dict(sections=[dict(source_quotes=['乙。', '戊己。'])])
        validator = lambda original, start, end: validate_edit_span(original, shape, start, end)
        changes = core.merge_changes(text, marks, suggestions, validate_edit_span=validator)
        self.assertEqual([c.get('before') for c in changes], [None, None, None, '戊己。', None])
        self.assertTrue(all(c.get('evidence') for c in changes if not c.get('before')))
        for old in (
            [dict(choice=None, before='甲乙。', after='先改')],
            [dict(choice='self', self_before='甲乙。', self_text='先改')],
        ):
            changes = core.merge_changes(text, marks[:2], suggestions[:2], old=old)
            self.assertEqual([c.get('before') for c in changes], [None, '丙丁。'])
        skipped = [dict(choice='skip', before='甲乙。', after='先改')]
        self.assertEqual(core.merge_changes(text, marks[:1], suggestions[:1], old=skipped)[0]['before'], '甲乙。')

    def test_writing_comparison_keeps_insert_and_neighbour_in_own_sections(self):
        from app.services.authoring_workspace_writing import compare_results

        before = core.result_units('before', [('s:0', '保持原文', ['same']), ('s:1', '原段', ['same']),
                                             ('n:0', '邻段', ['same'])])
        after = core.result_units('after', [('s:0', '新增段', ['same']), ('s:1', '保持原文', ['same']),
                                           ('s:2', '更改后', ['same']), ('n:0', '邻段', ['same'])])
        self.assertEqual(compare_results(before, after), [
            {'key': 's', 'rows': [dict(before=[], after=['s:0'], changed=True),
                                  dict(before=['s:0'], after=['s:1'], changed=False),
                                  dict(before=['s:1'], after=['s:2'], changed=True)]},
            {'key': 'n', 'rows': [dict(before=['n:0'], after=['n:0'], changed=False)]},
        ])

    def test_writing_comparison_keeps_reason_and_only_host_attached_citations(self):
        from app.services.authoring_workspace_writing import compare_results, project_result

        refs = {'B1': {'quote': '资料原句'}, 'R2': {'quote': '病历原句'}}
        unchecked = '维生素 B1。【出处：R2】'
        first = dict(text='其他段确实有依据。【出处：B1】', source_ids=['B1'])
        second = dict(text=unchecked, reason='本句原文未核实')
        third = dict(text='宿主已核出处。【出处：R2】', source_ids=['R2'])

        def view(part):
            return dict(refs=refs, sections=[dict(key='section_1', reader_parts=[
                first, {'text': '\n\n'}, part, {'text': ' '}, third])])

        before = project_result('before', view(second))
        after = project_result('after', view({'text': unchecked}))
        self.assertEqual(before[0]['source_ids'], ['B1'])
        self.assertEqual(before[1]['source_ids'], ['R2'])
        self.assertEqual(before[1]['reader_parts'][0], {'text': '维生素 B1。（出处未核实）', 'reason': '本句原文未核实'})
        self.assertEqual(before[1]['reader_parts'][-1]['source_ids'], ['R2'])
        self.assertEqual(before[1]['text'], after[1]['text'])
        self.assertEqual([row['changed'] for row in compare_results(before, after)[0]['rows']], [False, True])
        historical = project_result('historical', dict(refs=refs, sections=[dict(key='s', text=unchecked)]))
        self.assertEqual(historical[0]['source_ids'], [])

    def test_switch_from_custom_pair_back_to_proposal_applies_proposal_pair(self):
        from app.services.authoring_workspace_service import _set_choices

        feedback = {'changes': [dict(mark_id='mark', before='甲', after='建议')]}
        _set_choices(feedback, [dict(mark_id='mark', choice='self', before='乙', self_text='手改')])
        self.assertEqual(core.confirmed_text('甲乙', feedback['changes']), '甲手改')
        _set_choices(feedback, [dict(mark_id='mark', choice='apply')])
        self.assertEqual(core.confirmed_text('甲乙', feedback['changes']), '建议乙')
        self.assertEqual(feedback['changes'][0]['self_before'], '乙')

    def test_final_edit_rechecks_run_unit_and_digest_and_reopens_only_stale_marks(self):
        from app.services import authoring_workspace_service as workspace

        before = core.result_units('run', [('s', '原来', []), ('t', '不变', [])])
        after = core.result_units('run', [('s', '后来', []), ('t', '不变', [])])
        first, second = [dict(mark_id=unit['unit_id'], run_id='run', unit_id=unit['unit_id'],
                              unit_digest=unit['unit_digest'], text='请核对') for unit in before]
        feedback = dict(marks=[first, second], base_version_id='v1', changes=[
            dict(mark_id='s', before='甲', after='一', choice='apply'),
            dict(mark_id='t', before='乙', after='二', choice='apply')])
        attempt = dict(run_id='run', version_id='v1')
        ws = dict(feedback={'run': feedback})
        ctx = dict(user_id='member', is_admin=False)
        with patch.object(workspace, 'fetch_one'), patch.object(workspace, '_feedback_context',
                                                                 return_value=(attempt, {}, after)):
            for stale in (first, dict(first, run_id='other'), dict(first, unit_id='gone')):
                feedback['marks'] = [stale, second]
                with self.assertRaises(AuthoringFormError) as rejected:
                    workspace._revision_source(object(), ws, None, attempt, **ctx)
                self.assertEqual(rejected.exception.detail, dict(code='workspace_result_changed', mark_ids=['s']))
            stale = workspace._stale_feedback('run', after, feedback)
            workspace._save_marks('run', after, feedback, [dict(first, unit_digest=after[0]['unit_digest'])], stale)
            self.assertEqual(feedback['changes'], [dict(mark_id='t', before='乙', after='二', choice='apply')])
            feedback['changes'].append(dict(mark_id='s', before='甲', after='三', choice='apply'))
            ready = workspace._current_revision_feedback(object(), ws, None, attempt, **ctx)
            self.assertEqual(core.confirmed_text('甲乙', ready['changes']), '三二')
