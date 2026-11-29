"""Offline entry-writing contracts; no model calls, patient data or runtime opt-in."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.schemas.authoring_form import AuthoringFormInput, FormDescribeOutput
from app.schemas.author_shape import ShapeConfirmation, shape_hash, output_hash
from app.services import authoring_form_assembler as assembler
from app.services import authoring_form_compile_service as compile
from app.services import authoring_form_describe_service as describe
from app.services import general_authoring_session_service as sessions
from app.services import general_authoring_service as authoring


def writing_form(titles=('记录经过', '未决事项'), requirements=None):
    sections = [dict(key=f'writing_{i}', title=title, cited=True) for i, title in enumerate(titles)]
    form = AuthoringFormInput.model_validate(dict(name='病例摘要', processing='encounter', purpose='整理一份病历成文',
        input='按本次住院范围组织内容', basis='只使用作者选择的参考资料', notes='没找到时如实写未记载',
        creation_intent=dict(kind='writing'), author_shape=dict(kind='sections', show='all', conclusion=None,
            sections=sections), writing_section_requirements=requirements if requirements is not None else {
                section['key']: f'按原文整理{section["title"]}，保留时间与出处。' for section in sections}))
    return form


def confirmed(form):
    return form.model_copy(update={'author_shape_confirmation': ShapeConfirmation(
        shape_hash=shape_hash(form.author_shape), output_hash=output_hash(form.output, form.batch_report,
            writing_source_priorities=form.writing_section_source_priorities))})


class WritingFormContracts(unittest.TestCase):
    def test_legacy_and_partial_drafts_do_not_acquire_intent(self):
        legacy = AuthoringFormInput().model_dump()
        self.assertNotIn('creation_intent', legacy)
        self.assertNotIn('writing_section_requirements', legacy)
        draft = AuthoringFormInput(creation_intent={'kind': 'writing'}, writing_section_requirements={})
        self.assertEqual(draft.model_dump()['writing_section_requirements'], {})

    def test_priorities_are_optional_strict_and_bound_to_existing_writing_sections(self):
        field = 'writing_section_source_priorities'
        original = writing_form().model_dump()
        self.assertNotIn(field, original)
        for empty in (None, {}, {'writing_0': []}):
            self.assertEqual(AuthoringFormInput.model_validate({**original, field: empty}).model_dump(), original)
        valid = {'writing_1': ['LABORATORY_REPORT', 'COURSE_RECORD'], 'writing_0': ['COURSE_RECORD']}
        parsed = AuthoringFormInput.model_validate({**original, field: valid})
        self.assertEqual(parsed.model_dump()[field], valid)
        self.assertEqual(parsed.output, original['output'])
        for invalid in ({'other_section': ['LABORATORY_REPORT']}, {'other_section': []},
                        {'writing_0': ['LABORATORY_REPORT', 'LABORATORY_REPORT']},
                        {'writing_0': ['not_a_source']}, {'writing_0': ['SUMMARY']},
                        {'writing_0': 'LABORATORY_REPORT'}, {'writing_0': [4]}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValidationError, field):
                AuthoringFormInput.model_validate({**original, field: invalid})
        with self.assertRaisesRegex(ValidationError, field):
            AuthoringFormInput.model_validate({**original, field: valid, 'creation_intent': {'kind': 'checking'}})

    def test_priorities_survive_compilation_version_config_bundle_baseline_and_launch_freeze(self):
        import json
        from app.services.general_task_service import build_skill_version_snapshot
        from app.services import patient_record_run_context
        field = 'writing_section_source_priorities'
        priorities = {'writing_0': ['LABORATORY_REPORT', 'COURSE_RECORD']}
        form = confirmed(AuthoringFormInput.model_validate({**writing_form().model_dump(), field: priorities}))
        candidate = assembler.assemble_form_candidate(form, checks=[], resources=[], bundle_files=[], inherited_bundle=True)
        self.assertEqual(candidate['skill_spec'].get(field), priorities)
        self.assertEqual(sessions.validate_skill_candidate(candidate, inherited_bundle=True, canonicalize=True), [])
        self.assertEqual(candidate['skill_spec'][field], priorities)
        config = authoring._draft_skill_config(candidate)
        self.assertEqual(config[field], priorities)
        uploads, _ = authoring._deep_agent_package_uploads(candidate)
        manifest = json.loads(next(upload.content for upload in uploads if upload.relative_path == 'skill.pkg.json'))
        self.assertEqual(manifest['skill_config'][field], priorities)

        spec = candidate['skill_spec']
        row = dict(skill_id='synthetic-skill', skill_version_id='synthetic-version', skill_name='摘要',
            execution_profile='general_flexible', owner_user_id='synthetic-author', visibility_scope='user',
            runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', logic_notes=spec['system_prompt'],
            input_schema_json=spec['input_schema'], output_schema_json=spec['output_schema'],
            skill_config_json=config, authoring_meta_json={'evidence_required': True})
        frozen = SimpleNamespace(state=lambda: {}, text_projection=[])
        with patch.object(sessions, 'fetch_one', return_value=row), patch.object(sessions, '_freeze_version_bundle', return_value=frozen):
            projected = sessions.project_baseline_snapshot(MagicMock(), skill_id='synthetic-skill', version_id='synthetic-version',
                user_id='synthetic-author', is_admin=False)
        self.assertEqual(projected['snapshot']['skill_spec'][field], priorities)
        changed = deepcopy(projected['snapshot'])
        changed['skill_spec'][field]['writing_0'].reverse()
        self.assertNotEqual(sessions.snapshot_hash(projected['snapshot']), sessions.snapshot_hash(changed))
        self.assertIn(f'skill_spec.{field}', [entry['path'] for entry in sessions.build_diff(projected['snapshot'], changed)['entries']])
        snapshot = build_skill_version_snapshot(row)
        self.assertEqual(snapshot['_material_plan_snapshot'][field], priorities)
        saved = {'skill_version_snapshot_json': json.dumps(snapshot)}
        with patch.object(patient_record_run_context, 'fetch_one', return_value=saved), patch.object(
                patient_record_run_context, 'version_requires_facts', wraps=patient_record_run_context.version_requires_facts) as facts:
            self.assertFalse(patient_record_run_context.facts_required(MagicMock(), 'synthetic-run'))
            self.assertEqual(facts.call_args.args[0]['skill_config'][field], priorities)

    def test_confirmation_receipt_is_bound_to_the_author_source_order(self):
        from app.services.authoring_writing import require_writing_form
        field = 'writing_section_source_priorities'
        legacy = confirmed(writing_form())
        original = {**legacy.model_dump(), field: {'writing_0': ['LABORATORY_REPORT', 'COURSE_RECORD']}}
        with self.assertRaisesRegex(ValueError, 'form_shape_unconfirmed'):
            require_writing_form(AuthoringFormInput.model_validate(original))
        adopted = confirmed(AuthoringFormInput.model_validate(original))
        require_writing_form(adopted)
        saved = adopted.model_dump()
        for changed in ({}, {'writing_0': ['COURSE_RECORD', 'LABORATORY_REPORT']}):
            with self.assertRaisesRegex(ValueError, 'form_shape_unconfirmed'):
                require_writing_form(AuthoringFormInput.model_validate({**saved, field: changed}))

    def test_output_is_a_deterministic_projection_of_one_shape_and_requirements(self):
        form = writing_form()
        self.assertIn('记录经过', form.output)
        self.assertIn(form.writing_section_requirements['writing_0'], form.output)
        saved = form.model_dump()
        saved['output'] = '伪造的独立输出要求'
        self.assertEqual(AuthoringFormInput.model_validate(saved).output, form.output)
        changed = deepcopy(saved)
        changed['writing_section_requirements']['writing_0'] += ' 保留剂量变化。'
        self.assertNotEqual(AuthoringFormInput.model_validate(changed).output, form.output)
        renamed = deepcopy(saved)
        renamed['author_shape']['sections'][0]['title'] = '病情经过'
        self.assertNotEqual(AuthoringFormInput.model_validate(renamed).output, form.output)

    def test_writing_preserves_checks_and_steps_verbatim_in_notes_once(self):
        original = writing_form().model_dump()
        original.update(notes='  原注意要求\r\n', checks='  监护指标逐项解释\r\n', steps='先按时间叙述，\n再归纳变化。  ')
        form = AuthoringFormInput.model_validate(original)
        expected = original['notes'] + '\n\n' + original['checks'] + '\n\n' + original['steps']
        self.assertEqual(form.notes, expected)
        self.assertEqual((form.checks, form.steps), ('', ''))
        again = AuthoringFormInput.model_validate(form.model_dump())
        self.assertEqual(again.model_dump(), form.model_dump())
        from app.services.authoring_writing import writing_declarations
        spec = writing_declarations(confirmed(again))
        self.assertIn(expected, spec['system_prompt'])
        self.assertEqual(spec['system_prompt'].count(original['checks']), 1)
        self.assertEqual(spec['system_prompt'].count(original['steps']), 1)
        changed = again.model_dump()
        changed['author_shape']['sections'][0]['title'] = '作者重新命名'
        self.assertEqual(AuthoringFormInput.model_validate(changed).notes, expected)

    def test_writing_empty_notes_take_other_raw_requirements_without_leading_wrapper(self):
        form = AuthoringFormInput(creation_intent={'kind': 'writing'}, checks='检查语句原文', steps='步骤原文')
        self.assertEqual(form.notes, '检查语句原文\n\n步骤原文')
        self.assertEqual((form.checks, form.steps), ('', ''))
        # Checking forms retain their existing fields and their exact notes.
        check = AuthoringFormInput(checks='检查语句原文', steps='步骤原文', notes='原注意')
        self.assertEqual((check.checks, check.steps, check.notes), ('检查语句原文', '步骤原文', '原注意'))

    def test_merged_writing_notes_enforce_field_and_total_byte_limits_on_first_save(self):
        with self.assertRaisesRegex(ValidationError, 'form_text_too_large'):
            AuthoringFormInput(creation_intent={'kind': 'writing'}, notes='n' * 262140, checks='longer text')
        # The two joining blank lines are part of the UTF-8 total as well.
        with self.assertRaisesRegex(ValidationError, 'form_text_too_large'):
            AuthoringFormInput(creation_intent={'kind': 'writing'}, purpose='中' * 100000,
                input='中' * 100000, basis='中' * 100000, checks='中' * 49519, steps='中')

    def test_confirmed_form_requires_exact_nonempty_section_keys(self):
        from app.services.authoring_writing import require_writing_form
        valid = confirmed(writing_form())
        require_writing_form(valid)
        for requirements in ({}, {'writing_0': '仅一条'}, {'writing_0': '内容', 'writing_1': '  '},
                             {'writing_0': '内容', 'writing_1': '内容', 'extra': '多余'}):
            with self.subTest(requirements=requirements), self.assertRaisesRegex(ValueError, 'writing_section_requirements'):
                require_writing_form(confirmed(writing_form(requirements=requirements)))
        with self.assertRaisesRegex(ValueError, 'form_shape_unconfirmed'):
            require_writing_form(writing_form())

    def test_two_shapes_and_three_domains_round_trip_without_business_defaults(self):
        from app.services.authoring_writing import writing_declarations
        for titles in (('治疗经过', '用药变化', '需说明事项'), ('住院过程', '出院情况')):
            for domain in ('用药经过', '收费事项', '检查检验经过'):
                form = writing_form(titles)
                form = AuthoringFormInput.model_validate({**form.model_dump(), 'purpose': domain})
                form = confirmed(form)
                restored = AuthoringFormInput.model_validate(form.model_dump())
                self.assertEqual(restored.model_dump(), form.model_dump())
                projected = writing_declarations(restored)
                self.assertEqual(projected['creation_intent'], {'kind': 'writing'})
                self.assertEqual(projected['record_reading_contract'], 'bound_document_v1')
                self.assertEqual(projected['writing_section_requirements'], form.writing_section_requirements)
                self.assertEqual(projected['material_plan']['reading_scope'], {'mode': 'full_bound_source'})
                self.assertEqual(projected['material_plan']['ledger_mode'], 'not_applicable')
                self.assertEqual(projected['material_plan']['blocks'], [])
                self.assertTrue(projected['material_plan']['limits'])
                self.assertEqual(projected['template']['variant'], 'general_record_check')
                self.assertEqual((projected['runtime_mode'], projected['execution_protocol']), ('deep_agent', 'tool_runtime_v1'))
                self.assertEqual(sum(field['type'] == 'encounter' and field['required'] is True
                    for field in projected['input_schema']['fields']), 1)
                self.assertEqual(projected['output_schema']['author_shape'], form.author_shape.model_dump())
                self.assertFalse({'check_runner', 'object_scope', 'packet_execution'} & projected.keys())

    def test_real_candidate_uses_writing_instead_of_falling_back_to_checking(self):
        candidate = assembler.assemble_form_candidate(confirmed(writing_form()), checks=[], resources=[],
            bundle_files=[], inherited_bundle=True)
        self.assertEqual(candidate['skill_spec']['creation_intent'], {'kind': 'writing'})
        self.assertEqual(sessions.validate_skill_candidate(candidate, inherited_bundle=True), [])

    def test_snapshot_hash_and_diff_include_every_writing_declaration(self):
        from app.services.authoring_writing import writing_declarations
        snapshot = dict(object_type='skill', display_name='摘要', skill_spec=writing_declarations(confirmed(writing_form())))
        for key, value in (('creation_intent', {'kind': 'checking'}), ('record_reading_contract', 'skill_loop_v1'),
                           ('writing_section_requirements', {'writing_0': '变更'})):
            changed = deepcopy(snapshot)
            changed['skill_spec'][key] = value
            self.assertNotEqual(sessions.snapshot_hash(snapshot), sessions.snapshot_hash(changed))
            self.assertIn(f'skill_spec.{key}', [entry['path'] for entry in sessions.build_diff(snapshot, changed)['entries']])

    def test_incomplete_candidate_and_create_revise_apply_reject_before_writes(self):
        from app.services.authoring_writing import writing_declarations
        spec = writing_declarations(confirmed(writing_form()))
        spec.pop('record_reading_contract')
        candidate = dict(object_type='skill', display_name='摘要', skill_spec=spec)
        self.assertEqual(sessions.validate_skill_candidate(candidate), ['record_writing_declaration_invalid'])
        conn = MagicMock()
        for owner, kwargs in ((authoring._apply_deep_agent_skill, {}), (authoring._apply_default_skill, {}),
                              (authoring._revise_deep_agent_skill, {'base': {'skill_id': 'never-written'}}),
                              (authoring._revise_preserved_skill, {'base': {'skill_id': 'never-written'}})):
            with self.assertRaisesRegex(ValueError, 'record_writing_declaration_invalid'):
                owner(conn, draft=dict(skill_spec=spec), user_id='synthetic-author', is_admin=False, **kwargs)
        conn.assert_not_called()
        self.assertEqual(conn.mock_calls, [])
        # A partial declaration without an intent must not turn into checking.
        self.assertEqual(sessions.validate_skill_candidate(dict(candidate, skill_spec={'writing_section_requirements': {}})),
                         ['record_writing_declaration_invalid'])
        scope_only = dict(material_plan=dict(reading_scope=dict(mode='full_bound_source')))
        with self.assertRaisesRegex(ValueError, 'record_writing_declaration_invalid'):
            authoring._apply_deep_agent_skill(conn, draft=dict(skill_spec=scope_only), user_id='synthetic-author', is_admin=False)
        self.assertEqual(conn.mock_calls, [])

    def test_clarification_cannot_compile_or_apply_as_an_ordinary_check(self):
        form = AuthoringFormInput(creation_intent={'kind': 'clarify'})
        with self.assertRaisesRegex(ValueError, 'writing_intent_required'):
            assembler.assemble_form_candidate(form, checks=[], resources=[], bundle_files=[])
        self.assertEqual(sessions.validate_skill_candidate(dict(skill_spec={'creation_intent': {'kind': 'clarify'}})),
                         ['writing_intent_required'])

    def test_preserved_version_cannot_hide_writing_by_stripping_candidate_markers(self):
        original = dict(runtime_mode='deep_agent', skill_config_json=dict(creation_intent=dict(kind='writing')))
        with patch.object(authoring, 'fetch_one', return_value=original), patch.object(authoring, '_stage_deep_agent_package') as stage:
            with self.assertRaisesRegex(ValueError, 'record_writing_declaration_invalid'):
                authoring._revise_preserved_skill(MagicMock(), draft=dict(skill_spec={}),
                    base=dict(skill_id='synthetic-skill', version_id='synthetic-version'), user_id='synthetic-author', is_admin=False)
        stage.assert_not_called()

    def test_baseline_projection_keeps_a_valid_writing_candidate(self):
        from app.services.authoring_writing import writing_declarations, WRITING_FIELDS
        spec = writing_declarations(confirmed(writing_form()))
        self.assertNotIn('writing_section_source_priorities', spec)
        config = {key: deepcopy(spec[key]) for key in (*WRITING_FIELDS, 'template', 'material_plan') if key in spec}
        row = dict(skill_id='synthetic-skill', skill_version_id='synthetic-version', skill_name='摘要',
            execution_profile='general_flexible', owner_user_id='synthetic-author', visibility_scope='user',
            runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', logic_notes=spec['system_prompt'], clinical_intent='整理病历摘要',
            input_schema_json=spec['input_schema'], output_schema_json=spec['output_schema'], skill_config_json=config)
        row['authoring_meta_json'] = {'evidence_required': True}
        frozen = SimpleNamespace(state=lambda: {}, text_projection=[])
        with patch.object(sessions, 'fetch_one', return_value=row), patch.object(sessions, '_freeze_version_bundle', return_value=frozen):
            projected = sessions.project_baseline_snapshot(MagicMock(), skill_id='synthetic-skill', version_id='synthetic-version',
                user_id='synthetic-author', is_admin=False)
        actual = projected['snapshot']['skill_spec']
        for key, value in config.items():
            self.assertEqual(actual[key], value)
        self.assertEqual(sessions.validate_skill_candidate(projected['snapshot'], inherited_bundle=True), [])

    def test_material_validator_accepts_the_integrated_scope_and_rejects_extra_keys(self):
        from app.services.authoring_writing import writing_declarations
        from app.services.material_blocks.contracts import validate_plan
        spec = writing_declarations(confirmed(writing_form()))
        self.assertEqual(validate_plan(spec['material_plan'], spec['input_schema']), spec['material_plan'])
        spec['material_plan']['reading_scope']['unapproved'] = True
        with self.assertRaisesRegex(ValueError, 'material_plan_invalid:reading_scope'):
            validate_plan(spec['material_plan'], spec['input_schema'])

    def test_preserved_prepare_names_invalid_writing_requirements(self):
        form = AuthoringFormInput(body='修改已有正文')
        with patch.object(compile, 'preserved_candidate', side_effect=sessions.AuthoringError(
                'candidate_invalid', 'writing_section_requirements_invalid')):
            errors, candidate = compile.preserved_form_checks(None, form, {}, user_id='synthetic-author', is_admin=False)
        self.assertIsNone(candidate)
        self.assertEqual(errors[0]['code'], 'writing_section_requirements_invalid')

    def test_legacy_entry_suggestion_does_not_acquire_new_saved_fields(self):
        from app.schemas.authoring_form import EntrySuggestion
        legacy = EntrySuggestion(processing='encounter', multi_step=False).model_dump()
        self.assertNotIn('task_intent', legacy)
        self.assertNotIn('writing_sections', legacy)

    def test_duplicate_chapter_names_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, 'author_shape_duplicate_part'):
            writing_form(('同名', '同名'))


class WritingDescribeContracts(unittest.TestCase):
    def run_describe(self, raw, response):
        model = MagicMock()
        model.call_structured_exact.return_value = (FormDescribeOutput.model_validate(response).model_dump(), {})
        with patch.object(sessions, '_assert_route_stable', return_value=SimpleNamespace()):
            result = describe.draft_form_from_text(None, text=raw, user_id='synthetic-author', llm_client=model)
        return result, model

    def test_same_call_returns_grounded_intent_and_section_candidates(self):
        raw = '每次选一份住院病历，写出院小结。住院经过写时间和检查变化；未决事项保留资料缺失。'
        reply = dict(processing='encounter', multi_step=False, name='出院小结', sections=dict(purpose=[raw]),
            task_intent=dict(kind='writing', source_quotes=['写出院小结'], clarification_question=''),
            writing_sections=[dict(title='住院经过', requirement='写时间和检查变化', source_quotes=['住院经过写时间和检查变化']),
                dict(title='未决事项', requirement='保留资料缺失', source_quotes=['未决事项保留资料缺失'])])
        result, model = self.run_describe(raw, reply)
        self.assertEqual(model.call_structured_exact.call_count, 1)
        self.assertEqual(result['task_intent']['kind'], 'writing')
        self.assertEqual(result['writing_sections'], reply['writing_sections'])
        self.assertFalse(result['fallback'])

    def test_source_priorities_are_optional_suggestions_without_losing_grounded_chapters(self):
        raw = '选住院病历写摘要。经过先看病程，再看入院记录。'
        chapter = dict(title='经过', requirement='按时间写经过', source_quotes=['经过先看病程，再看入院记录'])
        reply = dict(processing='encounter', multi_step=False, name='摘要', sections=dict(purpose=[raw]),
            task_intent=dict(kind='writing', source_quotes=['选住院病历写摘要']))
        valid = ['COURSE_RECORD', 'ADMISSION_RECORD']
        for priority_sources in (valid, ['invented_id'], [*valid, valid[0]], 'COURSE_RECORD', [], [{'id': valid[0]}]):
            with self.subTest(priority_sources=priority_sources):
                result, model = self.run_describe(raw, {**reply, 'writing_sections': [{**chapter, 'priority_sources': priority_sources}]})
                expected = {**chapter, 'priority_sources': valid} if priority_sources == valid else chapter
                self.assertEqual(result['writing_sections'], [expected])
                self.assertFalse(result['fallback'])
                self.assertIn('COURSE_RECORD', model.call_structured_exact.call_args.kwargs['context']['instruction'])

    def test_missing_or_fabricated_intent_evidence_asks_one_content_question(self):
        raw = '请帮我处理这份记录。'
        for intent in (None, dict(kind='writing', source_quotes=['编造原话'], clarification_question='')):
            reply = dict(processing='encounter', multi_step=False, name='整理', sections=dict(purpose=[raw]))
            if intent:
                reply['task_intent'] = intent
            result, _ = self.run_describe(raw, reply)
            self.assertEqual(result['task_intent']['kind'], 'clarify')
            self.assertTrue(result['task_intent']['clarification_question'])
            self.assertEqual(result['writing_sections'], [])

    def test_table_and_compound_writing_are_not_reduced_to_single_record_writing(self):
        for raw, processing, multi_step in (('根据这张表写文章', 'table', False),
                                            ('先检查病历，再另写一篇摘要', 'encounter', True)):
            reply = dict(processing=processing, multi_step=multi_step, name='整理', sections=dict(purpose=[raw]),
                task_intent=dict(kind='writing', source_quotes=[raw], clarification_question=''), writing_sections=[])
            result, _ = self.run_describe(raw, reply)
            self.assertEqual(result['task_intent']['kind'], 'clarify')

    def test_negative_or_check_report_stays_checking_when_model_grounds_the_whole_request(self):
        for raw in ('不要写药历，只检查问题', '检查用药是否合理，给检查结果报告', '样例叫药历，实际只检查收费问题'):
            reply = dict(processing='encounter', multi_step=False, name='检查', sections=dict(purpose=[raw]),
                task_intent=dict(kind='checking', source_quotes=[raw], clarification_question=''), writing_sections=[])
            result, _ = self.run_describe(raw, reply)
            self.assertEqual(result['task_intent']['kind'], 'checking')
            self.assertEqual(result['writing_sections'], [])


if __name__ == '__main__':
    unittest.main()
