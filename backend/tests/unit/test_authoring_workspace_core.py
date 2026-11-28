from copy import deepcopy
from types import SimpleNamespace
import unittest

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
    suggestions = [dict(mark_id=mark['mark_id'], before=before, after=after) for mark in marks]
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
                dict(mark_id='b', choice='self', before='二三', self_text='手改')])
        self.assertEqual(core.confirmed_text('保留', [dict(choice='skip')]), '保留')
        self.assertEqual(core.merge_changes('重重', [{'mark_id': 'm'}], [
            dict(mark_id='m', before='重', after='新')]), [{'mark_id': 'm', 'choice': None}])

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
