import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from openpyxl import Workbook

from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_workspace_table as table
from app.services.authoring_form_assembler import assemble_form_candidate
from app.services.authoring_form_service import AuthoringFormError
from app.services.table_prescription_material import prepare_table_prescriptions
from app.services.table_review_entry_service import frozen_source_table
from app.services.table_submission_codec import table_cells


class WorkspaceTableTests(unittest.TestCase):
    def _mapping(self):
        return dict(sheet='明细', header_rows=[1], data_start_row=2,
                    column_mapping={'编号': 'A', '数值': 'B'}, mapping_version='user-table-coordinates/v1')

    def _workbook(self, path):
        book = Workbook()
        book.active.title = '明细'
        for row in [('编号', '数值'), ('A', '通过'), ('', '=1+1'), ('=A2', '待核'), ('', '归属未知')]:
            book.active.append(row)
        book.save(path)
        book.close()

    def test_common_studio_read_checks_the_private_table_receipt(self):
        from app.services import authoring_workspace_identity as identity, skill_run_router_service as router
        from app.services import object_access_policy as access, workspace_material_binding as bindings

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'rows.xlsx')
            self._workbook(path)
            file_id = str(uuid4())
            mapping = self._mapping()
            policy = table.InputPolicy(grouping='row', check_fields={'check_1': ['数值']}).model_dump(
                mode='json', exclude_none=True)
            prepared = prepare_table_prescriptions(path, file_id=file_id, **mapping, allow_partial=True)
            frozen = prepared['objects'][0]
            ws = dict(root_id='root', adapter_key=table.KEY, attempts={}, materials={})
            material = table._save_selection(ws, dict(file_id=file_id, file_hash=prepared['file_hash'], mapping=mapping,
                rows=frozen['row_indices'], object_hash=table.digest(frozen), policy_hash=table.digest(policy)), 'primary')
            attempt = dict(purpose='initial', source_draft_id='private', run_id='run', version_id='v1', skill_id='skill',
                           material=material, shape={'policy': policy})
            ws['attempts']['reserved'] = attempt
            binding = table._legacy_trial_binding(ws, attempt, material)
            package = table.preview_launch_kwargs(ws, attempt, material, user_id='author')['workspace_material_binding']
            run = dict(run_id='run', skill_id='skill', skill_version_id='v1', user_id='author', run_purpose='studio_eval',
                       skill_version_snapshot_json={'_workspace_root_id': 'root'}, options_json={'_table_object_binding': binding})
            root = dict(owner_user_id='author', state='applied', workspace=ws, attempts=[attempt])
            with patch.object(bindings, 'saved_row', return_value=run) as saved, \
                    patch.object(access, '_bound_run_access', return_value=(False, None)), \
                    patch('app.services.skill_reference_scope_service.assert_workspace_trial_file_access'), \
                    patch.object(identity, 'fetch_one', return_value={**run}), patch.object(identity, 'version_root', return_value=root), \
                    patch.object(table, 'fetch_one', return_value=run), patch.object(table, '_read', return_value=prepared) as read:
                self.assertIsNone(router.studio_run_read_error(None, run, user_id='author', role='member'))
                read.assert_called_once_with(None, file_id, mapping, 'author')
                launch = dict(skill_id='skill', version={'skill_version_id': 'v1'}, run_id='run',
                    user_id='author', run_purpose='studio_eval', reserved_run_id='run', input_files=[],
                    supplementary_files=[])
                self.assertEqual(bindings.validate_trial_launch(None, package, **launch), (True, {bindings.LEGACY_KEY: binding}))
                for changed in ({'input_files': ['other']}, {'supplementary_files': ['other']},
                                {'reserved_run_id': None}, {'run_purpose': 'production_review'}, {'user_id': 'other'}):
                    with self.subTest(changed=changed), self.assertRaises(ValueError):
                        bindings.validate_trial_launch(None, package, **{**launch, **changed})
                for field in ('adapter', 'purpose', 'run_id', 'actor_id', 'skill_id', 'version_id', 'root_id',
                              'source_id', 'attempt_key', 'selection_digest', 'private'):
                    with self.subTest(field=field), self.assertRaises(ValueError):
                        bindings.validate_trial_launch(None, {**package, field: 'changed'}, **launch)
                run['options_json'][bindings.KEY] = package
                self.assertIsNone(bindings.read_binding(None, run, user_id='author'))
                with self.assertRaisesRegex(ValueError, 'workspace_material_binding_invalid'):
                    bindings.read_binding(None, {**run, 'options_json': {bindings.KEY: package}}, user_id='author')
                self.assertIsNone(router.studio_run_read_error(None, run, user_id='author', role='member'))
                run['options_json'][bindings.KEY] = {**package, 'selection_digest': 'bad'}
                self.assertEqual(router.studio_run_read_error(None, run, user_id='author', role='member'), 'not_found')
                run['options_json'][bindings.KEY] = package
                read.side_effect = AuthoringFormError('FILE_NOT_FOUND')
                self.assertEqual(router.studio_run_read_error(None, run, user_id='author', role='member'), 'not_found')
                saved.return_value = {**run, 'run_purpose': 'production_review'}
                self.assertIsNone(router._run_reader_error(None, saved.return_value,
                                                          user_id='author', role='member'))

    def test_execution_audit_requires_success_source_and_frozen_model(self):
        import sqlite3

        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('''CREATE TABLE llm_call_audit(audit_call_id,run_id,task_name,model_name,source_kind,
            source_id,status_code,error_kind,request_hash,created_at)''')
        negatives = [
            ('diagnosis', 'run', 'general_capability_authoring_v1', 'frozen', 'sandbox', 'mark', 200, None, 'hash', 't'),
            ('failed', 'run', 'general_task', 'frozen', 'general_run', 'run', 503, 'provider_error', 'hash', 't'),
            ('error', 'run', 'general_task', 'frozen', 'general_run', 'run', 200, 'invalid_response', 'hash', 't'),
            ('mismatch', 'run', 'general_task', 'other', 'general_run', 'run', 200, None, 'hash', 't'),
            ('other-source', 'run', 'general_task', 'frozen', 'general_run', 'other', 200, None, 'hash', 't'),
            ('other-run', 'other', 'general_task', 'frozen', 'general_run', 'run', 200, None, 'hash', 't'),
            ('no-request', 'run', 'general_task', 'frozen', 'general_run', 'run', 200, None, None, 't'),
        ]
        insert = 'INSERT INTO llm_call_audit VALUES (?,?,?,?,?,?,?,?,?,?)'
        db.executemany(insert, negatives)
        row = dict(run_id='run', skill_version_snapshot_json={'_runtime_limits': {'model_name': 'frozen'}})
        with patch.object(table, 'fetch_one', side_effect=lambda c, sql, args: c.execute(sql.replace('%s', '?'), args).fetchone()):
            self.assertIsNone(table._execution_audit(db, row))
            db.execute(insert, ('execute', 'run', 'general_task', 'frozen', 'general_run', 'run', 200, None, 'hash', 't'))
            self.assertEqual(table._execution_audit(db, row), ('execute',))

    def test_formula_does_not_hide_other_rows_or_become_an_original(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'rows.xlsx')
            self._workbook(path)
            file_id = str(uuid4())
            mapping = self._mapping()
            obj = prepare_table_prescriptions(path, file_id=file_id, **mapping, group_key_field='编号',
                group_continuation='previous', allow_partial=True)['objects']
            self.assertEqual([o['row_indices'] for o in obj], [[2, 3], [4], [5]])
            self.assertEqual([o['group_unknown'] for o in obj], [False, True, True])
            self.assertEqual(len(table_cells(obj[0])), 3)
            self.assertNotIn('=1+1', repr(obj))
            with patch('app.services.table_review_entry_service.file_path', return_value=path):
                marker = dict(inputs=dict(file=file_id, mapping=mapping))
                source = frozen_source_table(None, marker, obj[0], user_id='actor', is_admin=False)
                self.assertEqual(source['rows'][1]['cells'][0]['coordinate'], 'A3')
                self.assertNotIn('cell_ref', source['rows'][1]['cells'][1])
                obj[0]['unreadable_cells'][0]['anchor'] = 'B2'
                self.assertIsNone(frozen_source_table(None, marker, obj[0], user_id='actor', is_admin=False))
            with self.assertRaisesRegex(ValueError, 'formula_cell_requires_verified_value'):
                prepare_table_prescriptions(path, file_id=file_id, **mapping)

    def test_tsv_all_formula_has_file_identity_without_any_refs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'rows.tsv')
            path.write_text('编号\t数值\n=A1\t=B1\n', encoding='utf-8')
            mapping = {**self._mapping(), 'sheet': 'TSV'}
            obj, = prepare_table_prescriptions(path, file_id='asset', **mapping, allow_partial=True)['objects']
            self.assertEqual(obj['file_hash'], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(obj['cell_refs'], {})
            self.assertEqual(table_cells(obj), [])
            marker = dict(inputs=dict(file='asset', mapping=mapping))
            with patch('app.services.table_review_entry_service.file_path', return_value=path):
                source = frozen_source_table(None, marker, obj, user_id='actor', is_admin=False)
                self.assertEqual(len(source['rows'][0]['cells']), 2)
                self.assertTrue(all(cell['unreadable_reason'] for cell in source['rows'][0]['cells']))

    def test_workspace_receipt_reuses_group_identity_and_does_not_reuse_a_different_group(self):
        domains = (
            ('用药', '药品名称', '用量', '核对每行用量是否记载。'),
            ('收费', '项目编码', '金额', '核对每行金额是否填写。'),
            ('检验', '检验项目', '测定值', '核对每行测定值是否给出。'),
        )
        with tempfile.TemporaryDirectory() as directory:
            for domain, key, field, instruction in domains:
                path = Path(directory, f'{domain}.csv')
                path.write_text(f'{key},{field}\n甲,1\n乙,2\n', encoding='utf-8')
                file_id = str(uuid4())
                form = AuthoringFormInput(name=domain, processing='table',
                    authoring_entry=AuthoringEntry(original_text=instruction, route='table'))
                row = {'form_json': form.model_dump()}
                policy = table.InputPolicy(grouping='row', check_fields={'check_1': [field]}).model_dump(
                    mode='json', exclude_none=True)
                checks = [dict(check_id='check_1', label=field, instruction=instruction, source_quote=instruction)]
                settings = table._settings(form, dict(checks=checks, policy=policy, labels=table.LABELS,
                    confirmed=True, original_grouping='row'), [])
                ws = dict(adapter_draft=dict(settings=settings), materials={})
                args = dict(file_id=file_id, mapping={**self._mapping(), 'sheet': 'CSV', 'column_mapping': {key: 'A', field: 'B'}})
                def act(action, payload):
                    return table.perform_action(None, row, ws, action, payload, request_id='request',
                                                base=None, user_id=domain, is_admin=False)[1]
                with patch('app.services.user_table_review.read_material',
                    side_effect=lambda conn, inputs, user_id, **kw: prepare_table_prescriptions(
                        path, file_id=inputs['file'], **inputs['mapping'], **kw)):
                    preview = act('preview_material', args)
                    selection = {**args, 'rows': [2], 'material_hash': preview['material_hash']}
                    first = act('confirm_material', selection)
                    repeated = act('confirm_material', {**selection, 'slot': 'secondary'})
                    other = act('confirm_material', {**selection, 'rows': [3]})
                    self.assertEqual(first, repeated)
                    self.assertNotEqual(first['material_id'], other['material_id'])
                    self.assertEqual(table.resolve_workspace_material(None, ws, first, user_id=domain), first)
                    _, _, _, frozen = table._selection(None, ws, first, domain)
                    self.assertEqual(frozen['rows'][0]['fields'], {key: '甲', field: '1'})
                    spec = assemble_form_candidate(table._form(form, settings), checks=checks, bundle_files=[], resources=[],
                        author_text=instruction, confirmed_checklist=settings)['skill_spec']
                    self.assertEqual(spec['output_schema']['result_contract']['checks'][0]['instruction'], instruction)
                    with path.open('ab') as handle:
                        handle.write(b'\n')
                    with self.assertRaises(AuthoringFormError):
                        table.resolve_workspace_material(None, ws, first, user_id=domain)

    def test_confirmed_ledger_compiles_same_in_both_checker_modes(self):
        text = '逐行核对收费，检查数量是否有原值。'
        quote = '检查数量是否有原值。'
        form = AuthoringFormInput(name='收费核对', processing='table', input='表格', purpose='核对',
            checks=quote, output='逐项结论', authoring_entry=AuthoringEntry(original_text=text, route='table'))
        checks = [dict(check_id='check_1', label='数量', instruction=quote, source_quote=quote)]
        policy = table.InputPolicy(grouping='row', check_fields={'check_1': ['数量']}).model_dump(
            mode='json', exclude_none=True)
        args = dict(checks=checks, bundle_files=[], resources=[], author_text=text,
                    confirmed_checklist=dict(policy=policy, labels=table.LABELS))
        results = []
        for enabled in (False, True):
            with patch('app.services.authoring_form_assembler.authoring_enabled', return_value=enabled):
                spec = assemble_form_candidate(form, **args)['skill_spec']
                results.append(spec)
                self.assertNotIn('check_runner', spec)
                self.assertEqual(spec['system_prompt'], text)
                self.assertTrue(any(bundle['content'] == text for bundle in spec['bundle_files']))
        self.assertEqual(*results)

    def test_author_resolves_conflicting_original_before_compiling_exact_grouping(self):
        from app.services.fixed_batch_authoring import table_execution_settings
        from app.services.skill_rule_basis_service import AUTHOR_CHECKS_PATH

        original = '每个物理行独立出结论，不合并同号行。'
        check = '逐行核对数量。'
        policy = table.InputPolicy(grouping='group', group_key_field='编号', group_continuation='previous',
            check_fields={'check_1': ['数量']}).model_dump(mode='json', exclude_none=True)
        args = dict(confirmed=True, checks=[dict(check_id='check_1', label='数量', instruction=check, source_quote=check)],
                    policy=policy, labels=table.LABELS)

        def form_for(rule):
            return AuthoringFormInput(name='数量核对', processing='table',
                authoring_entry=AuthoringEntry(original_text=rule + check, route='table'))

        def compile_for(form, settings):
            return assemble_form_candidate(table._form(form, settings), checks=settings['checks'], bundle_files=[], resources=[],
                author_text=form.authoring_entry.original_text, confirmed_checklist=settings)['skill_spec']

        form = form_for(original)
        for answer in ({}, {'original_grouping': 'row'}):
            with self.assertRaisesRegex(AuthoringFormError, 'workspace_table_grouping_confirmation_required'):
                table._settings(form, {**args, **answer}, [])
        settings = table._settings(form, {**args, 'original_grouping': 'row', 'replace_grouping_quote': original}, [])
        spec = compile_for(form, settings)
        self.assertNotIn(original, spec['system_prompt'])
        self.assertIn('按「编号」将同一编号的行合为一组给出结论。', spec['system_prompt'])
        self.assertIn(check, spec['system_prompt'])
        self.assertEqual([rule['text'] for rule in spec['local_rules']], [check])
        self.assertEqual(spec['output_schema']['result_contract']['checks'][0]['instruction'], check)
        self.assertEqual(next(f['content'] for f in spec['bundle_files'] if f['path'] == AUTHOR_CHECKS_PATH), original + check)
        self.assertEqual(table_execution_settings(spec)[table.POLICY_KEY], policy)
        self.assertEqual(form.authoring_entry.original_text, original + check)
        self.assertTrue(table.verify_version_source(dict(spec, logic_notes=spec['system_prompt']),
            {'confirmed_checklist_hash': table.digest(settings)}, {'generation_json': {'confirmed_checklist': settings}},
            {'checks': settings['checks']}, form))

        consistent = form_for('不同号不合并、同号合并。')
        confirmed = table._settings(consistent, {**args, 'original_grouping': 'group'}, [])
        self.assertEqual(compile_for(consistent, confirmed)['system_prompt'], consistent.authoring_entry.original_text)

    def test_save_requirements_reports_the_location_of_rejected_input(self):
        rule = '同号的行合为一组。'
        quote = '1. **核对数量**：数量不能为空。'
        repeated = '检查数量'
        form = AuthoringFormInput(processing='table', authoring_entry=AuthoringEntry(
            original_text=f'{rule}\n{quote}\n{repeated}。{repeated}。', route='table'))
        check = dict(check_id='quantity', label='数量', instruction=quote, source_quote=quote)
        payload = dict(confirmed=True, original_grouping='group', labels=table.LABELS, checks=[check],
            policy=dict(grouping='group', group_key_field='编号', group_continuation='previous',
                        check_fields={'quantity': ['数量']}))
        cases = (
            (dict(original_grouping='row', replace_grouping_quote='每行单独检查。'),
             'workspace_table_grouping_quote_invalid', 'replace_grouping_quote'),
            (dict(checks=[{**check, 'source_quote': repeated}]),
             'workspace_check_quote_invalid', 'checks.0.source_quote'),
            (dict(checks=[{**check, 'supplemental_source_quotes': [repeated]}]),
             'workspace_check_quote_invalid', 'checks.0.supplemental_source_quotes.0'),
            (dict(labels={**table.LABELS, 'issue': ' '}),
             'workspace_requirements_unconfirmed', 'labels.issue'),
        )
        with patch('app.services.authoring_form_service.validate_file_references'):
            for changes, code, field in cases:
                with self.subTest(field=field):
                    with self.assertRaises(AuthoringFormError) as error:
                        table.perform_action(None, {'form_json': form.model_dump()}, {}, 'save_requirements',
                            {**payload, **changes}, base=None, request_id='save', user_id='author', is_admin=False)
                    self.assertEqual(error.exception.status_code, 422)
                    self.assertEqual(error.exception.code, code)
                    self.assertEqual(error.exception.detail, {'code': code, 'fields': [field]})
            selection = dict(file_id=str(uuid4()), sheet='明细')
            ws = dict(materials={})
            with patch('app.services.table_review_entry_service.file_path') as resolve:
                saved, _ = table.perform_action(None, {'form_json': form.model_dump()}, ws, 'save_requirements',
                    {**payload, 'table_selection': selection}, base=None, request_id='save', user_id='author', is_admin=False)
            resolve.assert_called_once_with(None, selection['file_id'], 'author', False)
            self.assertEqual(saved.checks, quote)
            view = table.project_workspace(None, {'form_json': saved.model_dump()}, ws)
            self.assertTrue(view['requirements_confirmed'])
            self.assertFalse(view['ready'])
            self.assertEqual(view['table_selection'], selection)
            self.assertEqual(view['selected_rows'], {})

    def test_replaced_grouping_rule_cannot_be_part_of_a_confirmed_check_quote(self):
        original = '每个物理行独立出结论，不合并同号行。'
        check = '逐行核对数量。'
        text = '📋\n' + original + check
        form = AuthoringFormInput(name='数量核对', processing='table',
            authoring_entry=AuthoringEntry(original_text=text, route='table'))
        policy = table.InputPolicy(grouping='group', group_key_field='编号', group_continuation='previous',
            check_fields={'check_1': ['数量']}).model_dump(mode='json', exclude_none=True)
        args = dict(confirmed=True, policy=policy, labels=table.LABELS,
                    original_grouping='row', replace_grouping_quote=original)
        item = dict(check_id='check_1', label='数量', instruction=original + check, source_quote=check)

        for overlap in ({'source_quote': original + check}, {'source_quote': '同号行。' + check},
                        {'supplemental_source_quotes': [original]}):
            with self.subTest(overlap=overlap):
                checks = [{**item, **overlap}]
                with self.assertRaisesRegex(AuthoringFormError, 'workspace_table_check_quote_replaced') as error:
                    table._settings(form, {**args, 'checks': checks}, [])
                self.assertIn('「数量」', error.exception.detail['message'])
                # A draft sealed before validation must ask for the same correction before compiling.
                sealed = {**args, 'checks': checks}
                with self.assertRaisesRegex(AuthoringFormError, 'workspace_table_check_quote_replaced'):
                    assemble_form_candidate(table._form(form, sealed), checks=checks, bundle_files=[], resources=[],
                        author_text=text, confirmed_checklist=sealed)

        settings = table._settings(form, {**args, 'checks': [item]}, [])
        spec = assemble_form_candidate(table._form(form, settings), checks=settings['checks'], bundle_files=[], resources=[],
            author_text=text, confirmed_checklist=settings)['skill_spec']
        self.assertEqual(spec['output_schema']['result_contract']['checks'][0]['instruction'],
            '按「编号」将同一编号的行合为一组给出结论。空编号接到上一组。' + check)
        self.assertEqual([rule['text'] for rule in spec['local_rules']], [check])

    def test_inspect_and_preview_do_not_touch_unstarted_revision_reservation(self):
        import asyncio
        from types import SimpleNamespace
        from app.services import authoring_workspace_actions as actions, authoring_workspace_service as workspace

        base = dict(version_id='v1', run_id='first')
        attempt = dict(purpose='revision', base=base, source_draft_id='private-source', run_id='pending-run',
                       shape={}, material={'material_id': 'receipt'}, changes_digest=table.digest({}))
        ws = dict(active_attempt_key='reserved', workspace_revision=4,
                  attempts={'reserved': attempt, 'first': dict(base, skill_id='skill')}, current=base,
                  skill_id='skill', adapter_key=table.KEY, materials={}, shape={})
        conn = MagicMock()
        source = {'form_draft_id': 'private-source', 'assist_json': {'workspace_source': {'root_id': 'root', 'request_key': 'reserved'}}}
        version = dict(skill_id='skill', skill_version_id='v2')
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text='核对数值。'))
        actor = SimpleNamespace(user_id='actor', is_admin=False)
        launch = AsyncMock(return_value='stream')

        with patch.object(workspace, 'require_workspace_writes'), patch.object(workspace, '_owned', return_value=({}, ws, table)), \
                patch.object(workspace, '_write') as write, \
                patch.object(workspace, 'fetch_one', side_effect=lambda _, sql, args: version if 'FROM skill_versions' in sql else None), \
                patch.object(table, 'perform_action', return_value=(None, {'ready': True})), \
                patch.object(actions.forms, 'get_form', return_value={'workspace': ws}) as project, \
                patch.object(actions.forms, 'create_form') as create, patch.object(actions.forms, '_owned', return_value=source), \
                patch.object(table, 'prepare_version', return_value={'skill_id': 'skill', 'version_id': 'v2'}) as generate, \
                patch.object(workspace.reference_scope, 'readiness_identity', return_value={}), \
                patch.object(workspace, '_preview', side_effect=[None, {'status': 'running'}]), \
                patch.object(workspace, '_exact_source', return_value=(form, {})), \
                patch.object(workspace, '_current_revision_feedback', return_value={}), \
                patch.object(workspace, '_resolve_material', return_value=attempt['material']), \
                patch.object(table, 'preview_launch_kwargs', return_value={}), patch.object(table, 'validate_trial_basis'), \
                patch.object(workspace, 'preview_call', return_value=('skill', 'v2', {})), \
                patch('app.api.v1.skill_test.start_saved_version_preview', launch):
            for action in ('inspect_material', 'preview_material'):
                result = actions.execute_action(conn, root_id='root', action=action, request_id=action,
                    expected_workspace_revision=4, base=base, payload={}, user_id='actor', is_admin=False)
                self.assertTrue(result['result']['ready'])
                self.assertFalse(project.call_args.kwargs['advance_workspace'])
            conn.commit.assert_not_called()
            self.assertEqual(ws['workspace_revision'], 4)
            self.assertEqual(ws['active_attempt_key'], 'reserved')
            write.assert_not_called()
            payload = dict(expected_workspace_revision=4, purpose='revision', base_version_id='v1', base_run_id='first')
            self.assertEqual(asyncio.run(workspace.start_attempt(conn, root_id='root', actor=actor,
                request_key='new-browser', **payload)), ('stream', 'pending-run'))
            attempt['request_digest'] = table.digest([4, 'revision', 'v1', 'first'])
            self.assertEqual(asyncio.run(workspace.start_attempt(conn, root_id='root', actor=actor,
                request_key='reserved', **payload)), (None, 'pending-run'))
            create.assert_not_called()
            generate.assert_called_once()
            launch.assert_awaited_once()
            self.assertEqual(launch.await_args.kwargs['reserved_run_id'], 'pending-run')
            self.assertEqual(ws['attempts']['reserved']['source_draft_id'], 'private-source')

    def test_multistep_without_batch_plan_keeps_legacy_handoff(self):
        from app.services.authoring_workspace_actions import _identify

        form = AuthoringFormInput(name='两步', authoring_entry=AuthoringEntry(original_text='先逐行核对，再汇总。'))
        ws = {}
        suggestion = dict(processing='table', multi_step=True, task_intent={'kind': 'checking'})
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=suggestion):
            _identify(None, {'form_json': form.model_dump()}, ws, user_id='actor', is_admin=False)
        self.assertEqual(ws['identification']['entry_hint'], 'workflow')

    def test_unknown_object_is_pending_and_does_not_enter_item_denominator(self):
        from app.services import check_items_batch_report as batch

        def entry(rows, *, unknown=False, gaps=()):
            obj = dict(row_indices=rows, unreadable_cells=[], group_unknown=unknown, gaps=list(gaps))
            return (dict(frozen_input_json=obj, attempt=0), {}, None, None)

        entries = [entry([2]), entry([3, 4], unknown=True), entry([5],
            gaps=[dict(reason='formula_cell_requires_verified_value', coordinate='B5')])]
        contract = dict(checks=[dict(check_id='check_1', label='数量')])
        with patch.object(batch, '_verified_report', return_value=(None, '无已核结果')):
            summary = batch._summarize(contract, entries)
        self.assertEqual(summary.counts['physical_rows'], 4)
        self.assertEqual(summary.counts['scope_unconfirmed_rows'], 2)
        self.assertEqual(summary.counts['expected_checks'], 2)
        self.assertEqual(summary.counts['unfinished'], 3)
        self.assertEqual(summary.counts['manual'], 2)
        self.assertEqual(summary.counts['clear'] + summary.counts['empty'] + summary.counts['out_of_scope'], 0)
        self.assertIn('B5', summary.objects[2][2])
        self.assertGreater(len(batch.workbook(summary)), 0)
        self.assertGreater(len(batch.document(summary)), 0)

    def test_mixed_objects_agree_in_completion_list_and_report_filters(self):
        from app.services import check_items_batch_report as batch, check_result_completion as completion
        from app.services.runtime_limits import table_completion
        from app.services.skill_result_view_service import display_outcome, filter_batch_rows
        from app.services.table_review_service import summary_view

        issue = dict(object_id='obj', object_name='对象', check_id='c', check_label='数值', conclusion_code='issue', gap_reasons=[])
        clear = dict(issue, conclusion_code='no_concern')
        contract = {'checks': [{'check_id': 'c', 'label': '数值'}]}
        report = dict(schema_version='check_items/v1', completion={'expected_pairs': 1},
                      coverage_snapshot={'object_ids': ['obj'], 'check_ids': ['c'], 'checks': contract['checks']})
        reports = [None, {**report, 'items': [issue]}, {**report, 'items': [clear]}]
        objects = [dict(item_index=i, row_indices=[i + 2], group_unknown=i == 0, unreadable_cells=[],
            gaps=[dict(coordinate='B3', field='补充')] if i == 1 else []) for i in range(3)]
        projected = [{**obj, 'execution_status': 'failed' if obj['group_unknown'] else 'success',
                      'result': {'check_items_report': result} if result else None} for obj, result in zip(objects, reports)]
        totals = table_completion({'items': projected}, {})
        self.assertEqual((totals['expected'], totals['submitted'], totals['status']), (2, 2, 'partial'))
        self.assertEqual(totals['pending_scope'], {'objects': 1, 'rows': 1})
        self.assertEqual(table_completion({'items': projected[:1]}, {})['status'], 'not_completed')
        derived = completion.table_projection({'status': 'success', 'items': projected})
        self.assertEqual([item['result_completion']['state'] for item in derived['items']], ['incomplete', 'incomplete', 'complete'])
        self.assertEqual(derived['items'][0]['result_completion']['manual_count'], 1)
        self.assertIsNone(derived['items'][0]['result_completion']['expected'])

        child = dict(trace_json={}, ended_at=None, status='success', skill_version_snapshot_json={})
        entries = [(dict(frozen_input_json=obj, item_index=i, attempt=0), {}, None, child if i else None)
                   for i, obj in enumerate(objects)]
        with patch.object(batch, '_verified_report', side_effect=[(reports[1], None), (reports[2], None)]), \
                patch.object(batch, '_detail', return_value=()):
            summary = batch._summarize(contract, entries)
        self.assertEqual(summary.counts['scope_unconfirmed'], 1)
        self.assertEqual(summary.counts['expected_checks'], 2)
        self.assertEqual([set(flags) for flags in summary.object_flags], [
            {'manual', 'unfinished'}, {'issue', 'manual', 'unfinished'}, {'clear'}])
        rows = []
        for item, saved, flags in zip(derived['items'], reports, summary.object_flags):
            item['coverage_flags'] = flags
            material = completion.table_material_coverage(item)
            row = {**item, 'label': '对象', 'material_gap_notes': completion.material_gap_notes(material['gaps'], scope_unknown=material['scope_unknown'])}
            row['display_bucket'], _ = display_outcome(row, saved)
            rows.append(row)
        self.assertEqual([row['item_index'] for row in filter_batch_rows(rows, display_bucket='not_finished')], [0, 1])
        self.assertEqual([row['item_index'] for row in filter_batch_rows(rows, display_bucket='manual')], [0, 1])
        self.assertEqual([row['item_index'] for row in filter_batch_rows(rows, display_bucket='problem')], [1])
        self.assertEqual([row['coverage_flags'] for row in summary_view(derived)['items']], summary.object_flags)

    def test_custom_word_dispatch_and_reference_validation(self):
        import json
        from app.services import batch_report_service as reports
        from app.services.report_blueprint_analysis import validated_sentences

        self.assertTrue(reports.supports_formal_report('user_table_review/v1'))
        self.assertFalse(reports.supports_formal_report('document_sections_v1'))
        cells = {'S1': dict(group='项目甲', measure='数量', value=4)}
        for reference, group, safe in (('[S1]', '项目甲', True), ('[S2]', '项目甲', False),
                                        ('[S1]', '项目乙', False), ('4 项', '项目甲', False)):
            with self.subTest(reference=reference, group=group):
                result, = validated_sentences(json.dumps({'sentences': [{'text': reference, 'group': group}]}), cells)
                self.assertEqual(result['text'], '项目甲 · 数量 4' if safe else '这句分析中的数字无法核对。')

    def test_report_overview_uses_frozen_labels_and_word_counts_problem_objects(self):
        from collections import Counter
        from io import BytesIO
        from docx import Document
        from app.schemas.report_blueprint import default_blueprint
        from app.services import check_items_batch_report as batch, report_blueprint_batch as blueprint_batch
        from app.services.report_blueprint_word import render_word

        summary = batch.Summary(objects=[('第 1 份', '需人工', '')], aspects=[['数量', 0, 0, 1, 0]],
            details={code: [] for code in batch.DETAIL_CODES}, counts=Counter(manual=1), whole_missing=0,
            child_versions=[], labels={'issue': '有差异', 'manual_required': '请复核', 'not_checked': '仍待检', 'no_concern': '吻合'})
        snapshot = blueprint_batch.BatchSnapshot(summary, [{'entries': [], 'unknown': False}], {}, {})
        view = blueprint_batch.render(default_blueprint(), snapshot)
        doc = Document(BytesIO(render_word(view)))
        paragraphs = '\n'.join(p.text for p in doc.paragraphs)
        self.assertIn('请复核 1 份', paragraphs)
        self.assertNotIn('有差异 0 份', paragraphs)
        self.assertEqual(doc.tables[0].cell(0, 1).text, '有差异份数')
        self.assertEqual([cell.text for cell in doc.tables[0].rows[1].cells[1:4]], ['0', '0', '1'])
