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
    changes = [dict(mark_id=marks[0]['mark_id'], choice='self', self_before=before, self_text=after),
               dict(mark_id=marks[1]['mark_id'], choice='skip')]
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
    def test_self_edit_operations_for_all_workspace_adapters(self):
        from app.services import authoring_workspace_checking as checking, authoring_workspace_document as document
        from app.services import authoring_workspace_table as table, authoring_workspace_workflow as workflow
        from app.services import authoring_workspace_writing as writing, workspace_material_binding as binding
        from app.services import workspace_workflow_chain as chain
        from app.services.workspace_workflow_result import chain_unit_id

        original = '😀保留原文。\n示例：这段只是例子。'
        other = '其他步骤。'
        requirements = dict(version=2, steps=[
            dict(text=other, source='private', role=chain.READER, input_key=chain.FILE_FIELD, columns=[]),
            dict(text=original, source='private', role=chain.WRITER, input_key=chain.HANDOFF_FIELD)])
        step = chain.steps(requirements)[1]['node']
        adapters = [
            (document, {}, {}, original, 'row:1', 'document'),
            (checking, {}, {}, original, 'record:c', 'c'),
            (table, {}, {'checks': [{'check_id': 'c', 'label': '核对', 'source_quote': original}]},
             original, 'row:c', 'c'),
            (writing, {}, {'sections': [{'key': 's', 'title': '小结', 'source_quotes': [original]}]},
             original, 's:0', 's'),
            (workflow, {binding.KEY: {'kind': 'step_chain'}}, requirements, other + original, chain_unit_id(step), step),
        ]
        operations = [
            ('replace', None, '逐字保留。\n示例：这段只是例子。'),
            ('append', 'inline', '😀保留原文。逐字保留。\n示例：这段只是例子。'),
            ('append', 'line', '😀保留原文。\n逐字保留。\n示例：这段只是例子。'),
            ('insert', None, '😀保留原文。\n逐字保留。\n示例：这段只是例子。'),
        ]
        check = {'check_id': 'c', 'label': '核对', 'instruction': '核对\n' + original}
        with patch('app.services.check_items_contract.declaration', return_value={'checks': [check]}):
            for adapter, version, shape, text, unit, key in adapters:
                for operation, placement, expected in operations:
                    with self.subTest(adapter=adapter.KEY, operation=operation, placement=placement):
                        mark = dict(run_id='run', unit_id=None if operation == 'insert' else unit, unit_digest='result')
                        scope = adapter.self_edit_scopes(version, shape, text, mark['unit_id'])
                        anchor = next(iter(core.self_edit_anchors(text, key, scope[key])))
                        choice = dict(operation=operation, placement=placement, target=key, self_text='逐字保留。',
                                      anchor_id=None if operation == 'insert' else anchor)
                        edit = core.plan_self_edit(text, scope, choice, mark, 'base')
                        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
                        revised = core.confirmed_text(text, changes)
                        self.assertEqual(revised, (other if adapter is workflow else '') + expected)
                        if adapter is workflow:
                            amended = workflow._amended_steps(chain.steps(requirements), {'changes': changes})
                            self.assertEqual([item['text'] for item in amended], [other, expected])
                        plan = core.self_edit_readback_plan(text, changes, core.confirmed_edits(text, changes),
                            step_cuts=workflow.revision_step_cuts(shape) if adapter is workflow else None)
                        place, = core.edit_readback(revised, {key: ('目标要求', expected)}, plan)
                        self.assertTrue(place['landed'])
                        self.assertEqual(place['body']['quote'], '逐字保留。')
                        absent, = core.edit_readback(revised, {key: ('目标要求', '另一句。')}, plan)
                        self.assertFalse(absent['landed'])
                        self.assertIsNone(absent['instruction'])
        self.assertEqual(workflow.self_edit_scopes({}, {}, original, None), {})

    def test_self_edit_rejects_ambiguous_duplicate_wrong_target_and_stale_anchor_or_result(self):
        text = '重复。重复。唯一。另一句。'
        scopes = {'step_2': core.edit_scope('第2步', [(0, len(text) - len('另一句。'))], step=2)}
        (anchor,) = core.self_edit_anchors(text, 'step_2', scopes['step_2'])
        units = core.result_units('run', [('step_2', '原结论', [])])
        mark = dict(mark_id='m', run_id='run', unit_id='step_2', unit_digest=units[0]['unit_digest'], text='调整')
        choice = dict(operation='replace', target='step_2', anchor_id=anchor, self_text='新句。')
        for broken, code in [
            (dict(choice, before='重复。'), 'workspace_edit_anchor_changed'),
            (dict(choice, self_text='另一句。'), 'workspace_edit_already_exists'),
            (dict(choice, target='step_3'), 'workspace_edit_target_mismatch'),
            (dict(choice, step=3), 'workspace_edit_target_mismatch'),
            (dict(choice, anchor_id='old'), 'workspace_edit_anchor_changed'),
        ]:
            with self.subTest(code=code, broken=broken), self.assertRaisesRegex(AuthoringFormError, code):
                core.plan_self_edit(text, scopes, broken, mark, 'base')
        self.assertEqual(list(core.self_edit_anchors(text, 'step_2', scopes['step_2']).values())[0][0], '唯一。')
        changed = core.result_units('run', [('step_2', '当前结论', [])])
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_result_changed'):
            core.checked_marks('run', changed, [], [mark])

    def test_scoped_readback_uses_each_adapter_execution_field(self):
        from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
        from app.services import authoring_workspace_checking as checking, authoring_workspace_document as document
        from app.services import authoring_workspace_table as table, authoring_workspace_workflow as workflow
        from app.services import authoring_workspace_writing as writing, check_items_contract as contract
        from app.services import workspace_material_binding as binding, workspace_workflow_chain as chain
        from app.services.workspace_workflow_result import chain_unit_id

        text = '保留原文。'
        edited = '逐句保留原文。'
        check = dict(check_id='c', label='核对范围', instruction=edited,
                     assessed_basis_roles=list(contract.ROLES), scope_basis_roles=['object_original'])
        check_version = dict(logic_notes=edited, skill_config_json={'record_reading_contract': contract.MARKER},
            output_schema_json={'result_contract': dict(schema_version=contract.SCHEMA, kind='patient_record_report',
                object_collection='medication_entries', checks=[check])})
        table_version = dict(logic_notes=edited, skill_config_json={'table_review_contract': contract.TABLE_MARKER},
            output_schema_json={'result_contract': dict(schema_version=contract.SCHEMA, kind='table_review_report',
                object_collection='table_objects', checks=[dict(check, no_concern_basis_roles=['object_original'])])})
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=text))
        _, shape = writing.prepare_form(form, dict(sections=[dict(key='s', title='第一节', source_quotes=[text])]))
        mark = dict(run_id='run', unit_id=None, unit_digest='digest')
        scopes = writing.self_edit_scopes({}, shape, text, None)
        edit = core.plan_self_edit(text, scopes, dict(operation='insert', target='s', self_text=edited), mark, 'v1')
        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
        edits = core.confirmed_edits(text, changes)
        amended = core.apply_edits(text, edits)
        revised, _ = writing.revise_form(form, shape, amended, edits, [], feedback={'changes': changes})
        writer_version = dict(logic_notes=amended,
            skill_config_json={'writing_section_requirements': revised.writing_section_requirements},
            output_schema_json={'author_shape': revised.author_shape.model_dump()})
        requirements = dict(version=2, steps=[
            dict(text=text, source='private', role=chain.READER, input_key=chain.FILE_FIELD, columns=[]),
            dict(text=text, source='private', role=chain.WRITER, input_key=chain.HANDOFF_FIELD)])
        first, second = [item['node'] for item in chain.steps(requirements)]
        declaration = {binding.KEY: {'kind': 'step_chain', 'requirements': requirements}}
        scopes = workflow.self_edit_scopes(declaration, requirements, text + text, chain_unit_id(second))
        self.assertEqual(set(scopes), {second})
        first_scope = workflow.self_edit_scopes(declaration, requirements, text + text, chain_unit_id(first))
        foreign = next(iter(core.self_edit_anchors(text + text, first, first_scope[first])))
        choice = dict(operation='replace', target=first, self_text=edited, anchor_id=foreign)
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_target_mismatch'):
            core.plan_self_edit(text + text, scopes, choice, dict(mark, unit_id=chain_unit_id(second)), 'v1')
        graph = chain.definition([dict(skill_id='reader', version_id='r1'), dict(skill_id='writer', version_id='w2')],
                                 requirements)
        chain_version = dict(declaration, logic_notes=text + '\n' + edited, compiled_dsl_json=graph)
        writer_draft, _ = workflow._writer_draft('source', '工作流', {'text': edited})
        writer_prompt = writer_draft['skill_spec']['system_prompt']

        for adapter, version, key in [
            (checking, check_version, 'c'), (table, table_version, 'c'), (writing, writer_version, 's'),
            (document, {'logic_notes': edited}, 'document'), (workflow, chain_version, second),
        ]:
            with self.subTest(adapter=adapter.KEY), patch.object(workflow, 'fetch_one',
                    side_effect=lambda _conn, _sql, target: {
                        'logic_notes': writer_prompt if target == ('writer', 'w2') else text}):
                instructions = adapter.self_edit_instructions(None, version, {key})
                plan = [('m', dict(target=key, self_text=edited, after=edited, quote_offset=0,
                    patch_start_utf16=core.utf16_length(text + '\n') if adapter is workflow else 0,
                    instruction_fragment=edited, instruction_quote_offset=0, in_example=False))]
                if adapter is writing:
                    plan = core.self_edit_readback_plan(text, changes, edits)
                place, = core.edit_readback(version['logic_notes'], instructions, plan)
                self.assertTrue(place['landed'], place)

    def test_readback_requires_the_expected_body_span_and_the_requirement_not_its_example(self):
        text = '😀说明。\n## 输出示例\n合成内容。'
        scopes = {'c': core.edit_scope('核对', [(0, len(text))])}
        mark = dict(run_id='run', unit_id=None, unit_digest='result')
        edit = core.plan_self_edit(text, scopes, dict(operation='insert', target='c', self_text='保留出处。'),
                                   mark, 'base')
        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
        edits = core.confirmed_edits(text, changes)
        plan = core.self_edit_readback_plan(text, changes, edits)
        body = core.apply_edits(text, edits)
        for instruction in ('不保留出处。', '## 输出示例\n保留出处。'):
            with self.subTest(instruction=instruction):
                place, = core.edit_readback(body, {'c': ('核对', instruction)}, plan)
                self.assertEqual(place['body']['start_utf16'], core.utf16_length('😀说明。\n'))
                self.assertIsNone(place['instruction'])
                self.assertFalse(place['landed'])
        wrong_body = text.replace('合成内容。', '保留出处。')
        place, = core.edit_readback(wrong_body, {'c': ('核对', body)}, plan)
        self.assertIsNone(place['body'])
        self.assertFalse(place['landed'])
        place, = core.edit_readback(body, {'c': ('核对', body)}, plan)
        self.assertIn('## 输出示例', place['instruction']['context_after'])
        self.assertTrue(place['landed'])

    def test_replace_can_shorten_the_removed_quote_but_rejects_duplicates_elsewhere(self):
        mark = dict(run_id='run', unit_id='row', unit_digest='result')
        choice = dict(operation='replace', target='c', self_text='保留原文。')
        original = '必须保留原文。'
        for text in (original, original + '\n只在这处保留原文。'):
            scopes = {'c': core.edit_scope('核对', [(0, len(original))])}
            anchor, = core.self_edit_anchors(text, 'c', scopes['c'])
            choice['anchor_id'] = anchor
            if text == original:
                edit = core.plan_self_edit(text, scopes, choice, mark, 'base')
                self.assertEqual(core.confirmed_text(text, [dict(mark_id='m', choice='self', self_edit=edit)]),
                                 choice['self_text'])
            else:
                with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_already_exists'):
                    core.plan_self_edit(text, scopes, choice, mark, 'base')

    def test_insert_stays_before_the_heading_on_original_line_boundaries(self):
        mark = dict(run_id='run', unit_id=None, unit_digest='result')
        choice = dict(operation='insert', target='c', self_text='新增要求。')
        for newline, heading in (('\r\n', '## 示例'), ('\n', '## 输出示例'), ('\r\n', '## 输出示例')):
            text = newline.join(('原要求。', heading, '示例内容。'))
            edit = core.plan_self_edit(text, {'c': core.edit_scope('核对', [(0, len(text))])}, choice, mark, 'base')
            self.assertEqual(core.confirmed_text(text, [dict(mark_id='m', choice='self', self_edit=edit)]),
                             newline.join(('原要求。', '新增要求。', heading, '示例内容。')))
        text = '开头有 ## 输出示例\n仍是要求。'
        left = text.index('##')
        edit = core.plan_self_edit(text, {'c': core.edit_scope('核对', [(left, len(text))])}, choice, mark, 'base')
        self.assertEqual(edit['span'][0], core.utf16_length(text))

    def test_append_line_completes_both_line_boundaries_and_inline_is_unaffected(self):
        text = '原句。下一句。\r\n末句。'
        scopes = {'c': core.edit_scope('核对', [(0, len(text))])}
        mark = dict(run_id='run', unit_id='row', unit_digest='result')
        anchor = next(iter(core.self_edit_anchors(text, 'c', scopes['c'])))
        for placement, expected in [('line', '原句。\r\n补句。\r\n下一句。\r\n末句。'),
                                    ('inline', '原句。补句。下一句。\r\n末句。')]:
            edit = core.plan_self_edit(text, scopes, dict(operation='append', placement=placement, target='c',
                anchor_id=anchor, self_text='补句。'), mark, 'base')
            self.assertEqual(core.confirmed_text(text, [dict(mark_id='m', choice='self', self_edit=edit)]), expected)

    def test_adjacent_workflow_steps_can_insert_at_the_same_global_offset(self):
        from app.services import authoring_workspace_workflow as workflow

        first, second = '原要求。', '## 输出示例\n示例内容。'
        text = first + second
        scopes = {'one': core.edit_scope('第一步', [(0, len(first))], step=1),
                  'two': core.edit_scope('第二步', [(len(first), len(text))], step=2)}
        mark = dict(run_id='run', unit_id=None, unit_digest='result')

        def choice(mark_id, target, new):
            return dict(mark_id=mark_id, choice='self', self_edit=core.plan_self_edit(
                text, scopes, dict(operation='insert', target=target, self_text=new), mark, 'base'))

        changes = [choice('a', 'two', '第二条。'), choice('z', 'one', '第一条。')]
        amended = workflow._amended_steps([dict(text=first), dict(text=second)],
            {'changes': changes}, step_cuts=[len(first)])
        expected = [first + '\n第一条。', '第二条。\n' + second]
        self.assertEqual([step['text'] for step in amended], expected)
        edits = core.confirmed_edits(text, changes, step_cuts=[len(first)])
        plan = core.self_edit_readback_plan(text, changes, edits, step_cuts=[len(first)])
        self.assertTrue(all(place['landed'] for place in core.edit_readback(
            ''.join(expected), {'one': ('第一步', expected[0]), 'two': ('第二步', expected[1])}, plan)))
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edits_overlap'):
            core.confirmed_edits(text, [changes[1], choice('y', 'one', '额外要求。')], step_cuts=[len(first)])

    def test_legacy_unique_partial_quote_rebinds_and_ambiguous_quote_requires_reselection(self):
        from app.services import authoring_workspace_service as workspace

        text = '逐字保留出处。'
        scopes = {'c': core.edit_scope('核对', [(0, len(text))])}
        mark = dict(mark_id='m', run_id='run', unit_id='row', unit_digest='result')
        legacy = dict(mark_id='m', choice='self', self_before='出处', self_text='资料名称')
        resolve = lambda choice, mark: core.plan_self_edit(text, scopes, choice, mark, 'base')
        feedback = dict(marks=[mark], changes=[legacy])
        workspace._bind_legacy_self_choices(feedback, resolve)
        edit = legacy['self_edit']
        self.assertEqual(edit, resolve(edit, mark))
        edits = core.confirmed_edits(text, [legacy])
        body = core.apply_edits(text, edits)
        self.assertEqual(body, '逐字保留资料名称。')
        plan = core.self_edit_readback_plan(text, [legacy], edits)
        place, = core.edit_readback(body, {'c': ('核对', body)}, plan)
        self.assertTrue(place['landed'])
        self.assertEqual(place['instruction']['quote'], '资料名称')
        ambiguous = text + text
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_anchor_changed'):
            core.plan_self_edit(ambiguous, {'c': core.edit_scope('核对', [(0, len(ambiguous))])},
                                dict(before='出处', self_text='资料名称'), mark, 'base')

    def _writing_revision_readback(self, original, sections, choice):
        from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
        from app.services import authoring_workspace_service as workspace, authoring_workspace_writing as writing

        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        form, shape = writing.prepare_form(form, {'sections': sections})
        mark = dict(mark_id='m', run_id='run', unit_id=None, unit_digest='result')
        scopes = writing.self_edit_scopes({}, shape, original, mark['unit_id'])
        if choice.get('operation') == 'replace':
            target = choice['target']
            anchor, = core.self_edit_anchors(original, target, scopes[target])
            choice = dict(choice, anchor_id=anchor)
        edit = core.plan_self_edit(original, scopes, choice, mark, 'base')
        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
        edits = core.confirmed_edits(original, changes)
        amended = core.apply_edits(original, edits)
        revised, revised_shape = writing.revise_form(form, shape, amended, edits, [], feedback={'changes': changes})
        with patch.object(workspace, '_exact_source', return_value=(form, {})):
            plan = workspace._revision_readback_plan(None, {'feedback': {'run': {'changes': changes}}},
                writing, {'run_id': 'run', 'shape': shape}, user_id='user', is_admin=False, revised_shape=revised_shape)
        version = dict(skill_config_json={'writing_section_requirements': revised.writing_section_requirements},
                       output_schema_json={'author_shape': revised.author_shape.model_dump()})
        return writing, revised, version, plan

    def _writing_overview_edit(self, original, sections, unit_id, choice, quote=None):
        from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
        from app.services import authoring_workspace_service as workspace, authoring_workspace_writing as writing

        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        form, shape = writing.prepare_form(form, {'sections': sections})
        mark = dict(mark_id='m', run_id='run', unit_id=unit_id, unit_digest='result')
        scopes = writing.self_edit_scopes({}, shape, original, unit_id)
        if quote is not None:
            anchor, = [key for key, (text, _, _) in core.self_edit_anchors(
                original, choice['target'], scopes[choice['target']]).items() if text == quote]
            choice = dict(choice, anchor_id=anchor)
        edit = core.plan_self_edit(original, scopes, choice, mark, 'base')
        changes = [dict(mark_id='m', choice='self', self_edit=edit)]
        edits = core.confirmed_edits(original, changes)
        amended = core.apply_edits(original, edits)
        revised, revised_shape = writing.revise_form(form, shape, amended, edits, [], feedback={'changes': changes})
        with patch.object(workspace, '_exact_source', return_value=(form, {})):
            plan = workspace._revision_readback_plan(None, {'feedback': {'run': {'changes': changes}}},
                writing, {'run_id': 'run', 'shape': shape}, user_id='user', is_admin=False, revised_shape=revised_shape)
        version = dict(logic_notes=revised.authoring_entry.original_text,
                       skill_config_json={'writing_section_requirements': revised.writing_section_requirements},
                       output_schema_json={'author_shape': revised.author_shape.model_dump()})
        # The service's readback: the reserved attempt keeps the revised shape and its planned edits.
        place, = workspace._revision_places(None, writing, {'self_edits': plan, 'shape': revised_shape},
                                            version, revised)
        return form, shape, revised, revised_shape, version, place

    def test_writing_text_outside_sections_is_its_own_edit_target(self):
        from app.services import authoring_workspace_writing as writing

        original = ('本技能根据住院病历写药历，监护时段必须填写。\n## 一、入院\n写明入院经过。\n'
                    '中间说明：按时间先后排列。\n## 二、出院\n列出出院带药。\n末尾说明一。末尾说明二。\n')
        sections = [dict(key='one', title='入院', source_quotes=['写明入院经过。']),
                    dict(key='two', title='出院', source_quotes=['列出出院带药。'])]
        overview = writing.OVERVIEW_KEY
        scopes = writing.self_edit_scopes({}, {'sections': sections}, original, None)
        self.assertEqual(set(scopes), {'one', 'two', overview})
        self.assertEqual(scopes[overview]['label'], '开头和其余说明')
        self.assertEqual([original[a:b] for a, b in scopes[overview]['ranges']], [
            '本技能根据住院病历写药历，监护时段必须填写。\n## 一、入院', '中间说明：按时间先后排列。\n## 二、出院',
            '末尾说明一。末尾说明二。'])
        # Marking one section still offers only that section plus the description outside all sections.
        marked = writing.self_edit_scopes({}, {'sections': sections}, original, 'one:0')
        self.assertEqual(set(marked), {'one', overview})
        foreign = next(iter(core.self_edit_anchors(original, 'two', scopes['two'])))
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_target_mismatch'):
            core.plan_self_edit(original, marked, dict(operation='replace', target='two', anchor_id=foreign,
                self_text='改了别的节。'), dict(run_id='run', unit_id='one:0', unit_digest='result'), 'base')

        for before, after, operation in [
            ('本技能根据住院病历写药历，监护时段必须填写。', '本技能根据住院病历写药历，监护时段可不填。', 'replace'),
            ('中间说明：按时间先后排列。', '中间说明：按日期先后排列。', 'replace'),
            ('末尾说明二。', '末尾说明二改。', 'replace'),
            ('末尾说明一。', '末尾补充一句。', 'append'),
        ]:
            with self.subTest(before=before, operation=operation):
                choice = dict(operation=operation, target=overview, self_text=after,
                              **({'placement': 'inline'} if operation == 'append' else {}))
                form, shape, revised, revised_shape, version, place = self._writing_overview_edit(
                    original, sections, 'one:0', choice, quote=before)
                expected = (original.replace(before, after) if operation == 'replace'
                            else original.replace(before, before + after))
                self.assertEqual(revised.authoring_entry.original_text, expected)
                self.assertEqual(revised.writing_section_requirements,
                                 dict(one='写明入院经过。', two='列出出院带药。'))
                self.assertEqual(revised_shape['sections'], shape['sections'])
                self.assertEqual([(s['key'], s['title'], s['source_quotes']) for s in revised_shape['sections']],
                                 [(s['key'], s['title'], s['source_quotes']) for s in sections])
                self.assertTrue(place['landed'], place)
                self.assertEqual(place['label'], '开头和其余说明')
                _, instruction = writing.self_edit_overview(version, revised_shape)[overview]
                self.assertNotIn('写明入院经过。', instruction)
                self.assertNotIn('列出出院带药。', instruction)
                self.assertIn(after, instruction)

    def test_writing_overview_readback_uses_the_revised_shape_quotes(self):
        from app.services import authoring_workspace_writing as writing

        overview = writing.OVERVIEW_KEY
        cases = [
            # Multi-line quotes with a shared heading line; the edited sentence sits between one section's quotes.
            ('## 输出示例\n甲。\n中间。\n乙。\n## 输出示例\n丙。',
             [dict(key='one', title='一', source_quotes=['## 输出示例\n甲。', '乙。']),
              dict(key='two', title='二', source_quotes=['## 输出示例\n丙。'])],
             '中间。', '新说明。', '\n新说明。\n', 'replace'),
            # A line repeated inside and outside a section.
            ('注意。\n第一节：\n注意。核对剂量。\n末尾。',
             [dict(key='one', title='一', source_quotes=['第一节：\n注意。核对剂量。'])],
             '末尾。', '末尾改。', '注意。\n\n\n末尾改。', 'replace'),
            # One section with several separate quotes and text between them.
            ('甲。开头。乙。中段。丙。',
             [dict(key='one', title='一', source_quotes=['甲。', '乙。', '丙。'])],
             '中段。', '中段改。', '开头。\n中段改。', 'replace'),
            # 默认「另起一行」补充，节外与节原句之间没有换行。
            ('总述。节要求。', [dict(key='one', title='一', source_quotes=['节要求。'])],
             '总述。', '补充。', '总述。\n补充。\n', 'append'),
        ]
        for original, sections, before, after, expected_overview, operation in cases:
            with self.subTest(original=original):
                choice = dict(operation=operation, target=overview, self_text=after,
                              **({'placement': 'line'} if operation == 'append' else {}))
                form, shape, revised, revised_shape, version, place = self._writing_overview_edit(
                    original, sections, None, choice, quote=before)
                expected = (original.replace(before, after, 1) if operation == 'replace'
                            else original.replace(before, before + '\n' + after + '\n', 1))
                self.assertEqual(revised.authoring_entry.original_text, expected)
                self.assertEqual([s['source_quotes'] for s in revised_shape['sections']],
                                 [s['source_quotes'] for s in sections])
                self.assertEqual(revised.writing_section_requirements,
                                 {s['key']: '\n'.join(s['source_quotes']) for s in sections})
                self.assertEqual(writing.self_edit_overview(version, revised_shape)[overview][1], expected_overview)
                self.assertTrue(place['landed'], place)
                self.assertFalse(place['instruction'] is None)
        # A shape that does not reproduce the saved requirements offers no readback at all.
        tampered = dict(version, skill_config_json={'writing_section_requirements': {'one': '别的要求。'}})
        self.assertEqual(writing.self_edit_overview(tampered, revised_shape), {})

    def test_writing_without_text_outside_sections_keeps_section_targets(self):
        from app.services import authoring_workspace_writing as writing

        original = '写明入院经过。\n\n  列出出院带药。\n'
        sections = [dict(key='one', title='入院', source_quotes=['写明入院经过。']),
                    dict(key='two', title='出院', source_quotes=['列出出院带药。'])]
        start, second = original.index('列出'), original.index('列出') + len('列出出院带药。')
        self.assertEqual(writing.self_edit_scopes({}, {'sections': sections}, original, None), {
            'one': core.edit_scope('入院', [(0, len('写明入院经过。'))]),
            'two': core.edit_scope('出院', [(start, second)])})
        self.assertEqual(writing.self_edit_scopes({}, {'sections': sections}, original, 'two:0'),
                         {'two': core.edit_scope('出院', [(start, second)])})
        version = dict(logic_notes=original, skill_config_json={'writing_section_requirements': dict(
            one='写明入院经过。', two='列出出院带药。')}, output_schema_json={'author_shape': {'sections': [
            dict(key='one', title='入院'), dict(key='two', title='出院')]}})
        self.assertEqual(writing.self_edit_instructions(None, version, {'one'}),
                         {'one': ('入院', '写明入院经过。'), 'two': ('出院', '列出出院带药。')})
        self.assertEqual(writing.self_edit_overview(version, {'sections': sections}), {})

    def test_writing_readback_lands_second_section_requirement_after_first_section_example(self):
        first, second = '## 输出示例\n这里是合成内容。', '记录来源。'
        writing, revised, version, plan = self._writing_revision_readback(first + '\n' + second, [
            dict(key='one', title='第一章', source_quotes=[first]),
            dict(key='two', title='第二章', source_quotes=[second]),
        ], dict(operation='replace', target='two', before=second, self_text='保留出处。'))
        self.assertEqual(revised.writing_section_requirements['two'], '保留出处。')
        place, = core.edit_readback(revised.authoring_entry.original_text,
                                    writing.self_edit_instructions(None, version, {'two'}), plan)
        self.assertTrue(place['landed'], place)

    def test_writing_readback_rejects_second_section_instruction_with_only_an_example(self):
        first, second = '## 输出示例\n这里是合成内容。', '记录来源。'
        writing, revised, version, plan = self._writing_revision_readback(first + '\n' + second, [
            dict(key='one', title='第一章', source_quotes=[first]),
            dict(key='two', title='第二章', source_quotes=[second]),
        ], dict(operation='replace', target='two', before=second, self_text='保留出处。'))
        version['skill_config_json']['writing_section_requirements'] = dict(
            revised.writing_section_requirements, two='## 输出示例\n保留出处。')
        place, = core.edit_readback(revised.authoring_entry.original_text,
                                    writing.self_edit_instructions(None, version, {'two'}), plan)
        self.assertIsNotNone(place['body'])
        self.assertIsNone(place['instruction'])
        self.assertFalse(place['landed'], place)

    def test_legacy_quote_requires_reselection_when_one_section_has_multiple_matches(self):
        from app.services import authoring_workspace_service as workspace, authoring_workspace_writing as writing

        first, second = '保留出处并补充出处。', '核对出处。'
        original = first + '\n' + second
        shape = {'sections': [dict(key='one', title='第一节', source_quotes=[first]),
                              dict(key='two', title='第二节', source_quotes=[second])]}
        scopes = writing.self_edit_scopes({}, shape, original, None)
        mark = dict(mark_id='m', run_id='run', unit_id=None, unit_digest='result')
        feedback = dict(marks=[mark], changes=[dict(mark_id='m', choice='self', self_before='出处',
                                                   self_text='资料名称')])

        def resolve(choice, mark):
            return core.plan_self_edit(original, scopes, choice, mark, 'base')

        with self.assertRaisesRegex(AuthoringFormError, 'workspace_edit_anchor_changed') as caught:
            workspace._bind_legacy_self_choices(feedback, resolve)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(resolve(dict(target='two', before='出处', self_text='资料名称'), mark)['target'], 'two')

    def test_writing_readback_lands_legacy_partial_edit_inside_section_quote(self):
        writing, revised, version, plan = self._writing_revision_readback('入院摘要请写明入院经过。', [
            dict(key='admission', title='入院摘要', source_quotes=['写明入院经过。']),
        ], dict(before='入院经过', self_text='入院原因'))
        self.assertEqual(revised.authoring_entry.original_text, '入院摘要请写明入院原因。')
        self.assertEqual(revised.writing_section_requirements['admission'], '写明入院原因。')
        place, = core.edit_readback(revised.authoring_entry.original_text,
                                    writing.self_edit_instructions(None, version, {'admission'}), plan)
        self.assertTrue(place['landed'], place)
        self.assertEqual(place['instruction']['context_before'], '写明')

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
                dict(mark_id='a', choice='self', self_before='一二', self_text='改'),
                dict(mark_id='b', choice='self', self_before='二三', self_text='手改')])
        self.assertEqual(core.confirmed_text('保留', [dict(choice='skip')]), '保留')
    def test_sentence_anchors_preserve_utf16_whitespace_and_decimals(self):
        text = '😀 1.2；留在同句。\r\n 原样？再保留！\n重复。重复。'
        anchors = core.sentence_anchors(text)
        self.assertEqual(list(anchors.values()), [
            ('😀 1.2；留在同句。', 0, 12), (' 原样？', 14, 18), ('再保留！', 18, 22)])
        self.assertEqual(list(anchors), list(core.sentence_anchors(text)))
        self.assertFalse(set(anchors) & core.sentence_anchors(text + '新。').keys())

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

    def test_final_edit_rechecks_run_unit_and_digest_and_reopens_only_stale_marks(self):
        from app.services import authoring_workspace_service as workspace

        before = core.result_units('run', [('s', '原来', []), ('t', '不变', [])])
        after = core.result_units('run', [('s', '后来', []), ('t', '不变', [])])
        first, second = [dict(mark_id=unit['unit_id'], run_id='run', unit_id=unit['unit_id'],
                              unit_digest=unit['unit_digest'], text='请核对') for unit in before]
        feedback = dict(marks=[first, second], base_version_id='v1', changes=[
            dict(mark_id='s', self_before='甲', self_text='一', choice='self'),
            dict(mark_id='t', self_before='乙', self_text='二', choice='self')])
        attempt = dict(run_id='run', version_id='v1')
        ws = dict(feedback={'run': feedback})
        ctx = dict(user_id='member', is_admin=False)
        with patch.object(workspace, 'fetch_one'), \
                patch.object(workspace, '_self_edit_source', return_value=('甲乙', {})), \
                patch.object(workspace, '_self_edit_scopes', return_value={'s': core.edit_scope('正文', [(0, 2)])}), \
                patch.object(workspace, '_feedback_context',
                                                                 return_value=(attempt, {}, after)):
            for stale in (first, dict(first, run_id='other'), dict(first, unit_id='gone')):
                feedback['marks'] = [stale, second]
                with self.assertRaises(AuthoringFormError) as rejected:
                    workspace._revision_source(object(), ws, None, attempt, **ctx)
                self.assertEqual(rejected.exception.detail, dict(code='workspace_result_changed', mark_ids=['s']))
            stale = workspace._stale_feedback('run', after, feedback)
            workspace._save_marks('run', after, feedback, [dict(first, unit_digest=after[0]['unit_digest'])], stale)
            self.assertEqual(feedback['changes'], [dict(mark_id='t', self_before='乙', self_text='二', choice='self')])
            feedback['changes'].append(dict(mark_id='s', self_before='甲', self_text='三', choice='self'))
            ready = workspace._current_revision_feedback(object(), ws, None, attempt, **ctx)
            self.assertEqual(core.confirmed_text('甲乙', ready['changes']), '三二')
