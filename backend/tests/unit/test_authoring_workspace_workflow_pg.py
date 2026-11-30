"""Exercise saved-workspace provenance and exact managed workflow reservations."""
from tests.support import test_env  # noqa: F401

import asyncio
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from app.core.config import get_settings
from app.core.database import dumps_json, fetch_one, loads_json, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput, FormAsset
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_workflow as workflow
from app.services import managed_workflow, workspace_workflow_material as materials
from app.services.authoring_workspace_identity import version_root
from tests.unit import test_authoring_form_compile_pg as fixture
from tests.unit import test_authoring_gaps_batch1 as gaps_fixture


class FixedWorkflowWorkspacePG(TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    guide = gaps_fixture.AuthoringGapsPG.guide

    def setUp(self):
        fixture.FormCompilePGTests.setUp(self)
        self.enterContext(patch.object(workspace, 'get_settings',
            return_value=replace(get_settings(), feature_authoring_workspace_writes=True)))

    def test_section_selection_creates_one_exact_private_step(self):
        selection = dict(kind=materials.SECTIONS, manifest={'file_id': str(uuid4())}, page_gaps=[],
            objects=[dict(item_key='page-one', pages=[1], section_path=[], gaps=[])])
        text = '对同一份资料逐段整理。栏目：原文、页码。'
        form = AuthoringFormInput(name='整理试跑', authoring_entry=AuthoringEntry(original_text=text))
        proposal = dict(name=form.name, processing='document', multi_step=False,
            material_organization=dict(kind='document_parts', quote='逐段整理'))
        actor = dict(user_id=self.user, is_admin=True)
        with self.connection() as conn, patch.object(materials, 'section_selection', return_value=selection):
            draft = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=form, **actor)
            root = draft['form_draft_id']

            def action(name, revision, payload):
                return actions.execute_action(conn, root_id=root, action=name, request_id=str(uuid4()),
                    expected_workspace_revision=revision, base=None, payload=payload, **actor)

            with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
                identified = action('identify', 0, {})
            self.assertEqual(identified['draft']['workspace']['adapter_key'], workflow.KEY)
            action('confirm_workflow_requirements', 1, dict(columns=['原文', '页码']))
            args = dict(file_id=selection['manifest']['file_id'])
            preview = action('inspect_workflow_material', 2, args)['result']
            action('confirm_workflow_material', 2, dict(**args, slot='primary',
                selection_digest=preview['selection_digest']))
            key = str(uuid4())
            reserved = workspace.reserve_attempt(conn, root_id=root, request_key=key,
                expected_workspace_revision=3, purpose='initial', **actor)
            applied = workspace._prepare_version(conn, root, key, reserved, **actor)
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (applied['version_id'],))
            graph, steps = managed_workflow.validate_frozen(conn, version, user_id=self.user)
            self.assertEqual(len(steps), 1)
            self.assertTrue(graph['frozen_dependencies']['skills']['organize']['workspace_step'])
            self.assertEqual(str(version_root(conn, version)['form_draft_id']), root)

    def test_section_subset_uses_source_order_and_rejects_stale_or_duplicate_identifiers(self):
        source = dict(manifest={'file_id': 'file'}, page_gaps=[{'page_no': 3}], objects=[
            {'item_key': 'first'}, {'item_key': 'second'}, {'item_key': 'third'}])
        with patch.object(materials.sections, 'select_document', return_value=source):
            selection = materials.section_selection(None, 'file', user_id=self.user,
                                                    item_keys=['third', 'first'])
            self.assertEqual(selection['selected_item_keys'], ['first', 'third'])
            self.assertEqual(selection['original_object_count'], 3)
            self.assertEqual(selection['page_gaps'], [{'page_no': 3}])
            self.assertEqual(materials.read_selection(None, selection, user_id=self.user), selection)
            for keys in (['first', 'first'], ['stale']):
                with self.subTest(keys=keys), self.assertRaises(ValueError):
                    materials.section_selection(None, 'file', user_id=self.user, item_keys=keys)

    def test_shared_revision_affects_every_selected_object_and_the_aggregate(self):
        for kind, steps in ((materials.SECTIONS, ['整理', '合并']), (materials.RECORDS, ['检查', '汇总'])):
            selection = dict(kind=kind, objects=[dict(item_key='first'), dict(item_key='second')])
            with self.subTest(kind=kind), patch.object(workflow, '_selection', return_value=selection):
                plan = workflow.plan_revision(None, {}, {'material': {}}, source_fields={'changed': True},
                                              user_id=self.user, is_admin=False)
                shown = workflow.project_revision_plan(plan)
                self.assertEqual(plan['execution_scope'], 'full')
                self.assertEqual(shown['object_positions'], [1, 2])
                self.assertEqual(shown['steps'], steps)
                self.assertEqual([item['key'] for item in plan['objects']], ['first', 'second'])

    def test_mark_only_reruns_one_object_and_reuses_only_verified_neighbours(self):
        from app.services import workspace_workflow_result as result

        previous = dict(run_id='previous', material={})
        receipt = dict(parent_run_id='original', child_run_id='second-run', result_hash='saved')
        for kind in (materials.SECTIONS, materials.RECORDS):
            selection = dict(kind=kind, objects=[dict(item_key='first'), dict(item_key='second'), dict(item_key='third')])
            changed = dict(retry_marked_units=[result.unit_id(kind, 'first')])
            with self.subTest(kind=kind), patch.object(workflow, '_selection', return_value=selection), \
                    patch.object(result, 'reusable_objects', return_value={'first': receipt, 'second': receipt}):
                plan = workflow.plan_revision(None, {}, previous, source_fields=changed, user_id=self.user, is_admin=False)
                self.assertEqual(plan['execution_scope'], 'partial')
                self.assertEqual(plan['reuse'], {'second': receipt})
                self.assertEqual(workflow.project_revision_plan(plan)['object_positions'], [1, 3])

    def test_standalone_legacy_section_form_is_read_only_at_each_write_entry(self):
        from tests.support.old_form_freeze import keep_old_form_freeze; keep_old_form_freeze(self)
        from app.services import authoring_form_compile_service as compile, authoring_form_service as forms
        from app.services.document_section_organize import require_legacy_creation_slot

        form = AuthoringFormInput(name='已保存的逐段草稿', processing='document', purpose='逐段整理')
        actor = dict(user_id=self.user, is_admin=False)
        with self.connection() as conn:
            historical = forms.create_form(conn, create_request_id=str(uuid4()), form=form, _historical=True, **actor)
            draft_id = historical['form_draft_id']
            read = forms.get_form(conn, form_draft_id=draft_id, **actor)
            self.assertTrue(read['legacy_authoring_read_only'])
            self.assertEqual(read['form']['purpose'], '逐段整理')
            args = dict(form_draft_id=draft_id, expected_revision=read['revision'], **actor)
            for method, options in ((forms.update_form, {'form': form}),
                                    (forms.switch_creation_route, {'route': 'single'}),
                                    (compile.prepare_form, {}),
                                    (compile.generate_form, {'prepared_hash': '', 'checks_review_hash': ''})):
                with self.subTest(method=method.__name__), self.assertRaisesRegex(ValueError, 'legacy_authoring_read_only'):
                    method(conn, **args, **options)
            with self.assertRaisesRegex(ValueError, 'legacy_authoring_read_only'):
                require_legacy_creation_slot(conn, {'form_source': {'form_draft_id': draft_id}}, user_id=self.user)

    def test_batch_recognition_owns_encounter_batch_even_if_intent_is_checking_or_writing(self):
        from app.services import authoring_workspace_checking as checking
        from app.services import authoring_workspace_writing as writing

        text = '逐份读病历。汇总完成数。'
        form = AuthoringFormInput(name='病历批量', authoring_entry=AuthoringEntry(original_text=text))
        base = dict(name=form.name, processing='encounter', multi_step=False,
                    batch_plan=dict(object_kind='encounter', child_query='逐份读病历。', summary_requirement='汇总完成数。'))
        for kind in ('checking', 'writing'):
            proposal = {**base, 'task_intent': {'kind': kind}}
            with self.subTest(kind=kind):
                self.assertIsNone(checking.identify(form, proposal))
                self.assertIsNone(writing.identify(form, proposal))
                self.assertEqual(workflow.identify(form, proposal)[1]['adapter_draft']['kind'], materials.RECORDS)

    def test_record_selection_uses_the_same_structure_identity_as_queued_binding(self):
        resource = {'encounter_id': str(uuid4()), 'version_id': str(uuid4())}
        record = dict(revision=1, file_id='synthetic', file_sha256='sha')
        parse = dict(parse_run_id='parse')
        directory = dict(items=[dict(document_id='frozen-structure:item')])
        generation = dict(generation_id='generated', structure_id='frozen-structure')
        with patch.object(materials.records, 'authorized_version', return_value=(record, parse)), \
                patch.object(materials.structures, 'directory', return_value=directory), \
                patch.object(materials.facts, 'current_selection', return_value={'generation': generation}), \
                patch.object(materials.records.chat, 'page_manifest', return_value=[]):
            saved = materials._record_identity(None, resource, None)
        self.assertEqual(saved['structure_id'], generation['structure_id'])
        self.assertEqual(saved['facts_generation_id'], generation['generation_id'])

    def _start_sections(self, conn, *, attachments):
        from app.services import authoring_form_service as forms, workspace_material_binding as bindings

        conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.user,))
        actor = CurrentUser(self.user, 'member', '测试作者', 'debug')
        user = dict(user_id=actor.user_id, is_admin=actor.is_admin)
        file_id, doc_id = self.guide(conn, name='合成主资料.pdf')
        conn.execute("UPDATE kb_documents SET kb_tier='personal',owner_user_id=%s WHERE doc_id=%s",
                     (self.user, doc_id))
        sample, _ = self.guide(conn, name='合成示例.xlsx')
        text = '对同一份资料逐段整理。栏目：摘要、页码。'
        original = AuthoringFormInput(name='旧逐段草稿', processing='document',
            authoring_entry=AuthoringEntry(original_text=text),
            assets=[FormAsset(file_id=sample, role='output_sample')] if attachments else [],
            basis_file_ids=[file_id] if attachments else [])
        legacy = forms.create_form(conn, create_request_id=str(uuid4()), form=original, _historical=True, **user)
        self.assertTrue(forms.get_form(conn, form_draft_id=legacy['form_draft_id'], **user)['legacy_authoring_read_only'])
        # The copy action carries the author's text and both saved attachment lists.
        copied = AuthoringFormInput(name=original.name, authoring_entry=original.authoring_entry,
                                   assets=original.assets, basis_file_ids=original.basis_file_ids)
        draft = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=copied, **user)
        root = draft['form_draft_id']
        proposal = dict(name=original.name, processing='document', multi_step=False,
                        material_organization=dict(kind=materials.SECTIONS, quote='逐段整理'))
        objects = materials.sections.split_units([
            dict(kb_chunk_id=f'c{page}', page_no=page, text=f'合成原文第 {page} 页', section_path_json='[]', gaps=[])
            for page in (1, 2)], {'file_id': file_id, 'exact': {'doc_id': doc_id}}, target=1)
        selection = dict(kind=materials.SECTIONS, manifest={'file_id': file_id}, page_gaps=[], objects=objects)
        self.enterContext(patch.object(materials, 'section_selection', return_value=selection))

        def action(name, revision, payload):
            return actions.execute_action(conn, root_id=root, action=name, request_id=str(uuid4()),
                expected_workspace_revision=revision, base=None, payload=payload, **user)

        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
            identified = action('identify', 0, {})['draft']
        self.assertEqual(identified['form']['assets'], [asset.model_dump() for asset in original.assets])
        self.assertEqual(identified['form']['basis_file_ids'], original.basis_file_ids)
        action('confirm_workflow_requirements', 1, dict(columns=['摘要', '页码']))
        args = dict(file_id=file_id)
        plan = action('inspect_workflow_material', 2, args)['result']
        confirmation = dict(args, slot='primary', selection_digest=plan['selection_digest'])
        if attachments:
            with self.assertRaisesRegex(ValueError, 'workspace_workflow_attachment_roles_required'):
                action('confirm_workflow_material', 2, confirmation)
            confirmation['confirm_attachment_roles'] = True
        action('confirm_workflow_material', 2, confirmation)
        request_key = str(uuid4())
        with patch('app.services.general_task_service._execute_deep_agent') as model:
            response, run_id = asyncio.run(workspace.start_attempt(conn, root_id=root, actor=actor,
                request_key=request_key, expected_workspace_revision=3, purpose='initial'))
            model.assert_not_called()
        self.assertEqual(response.status_code, 200)
        saved = bindings.saved_row(conn, run_id)
        _, declared, binding, read = bindings.read_binding(conn, saved, user_id=self.user)
        self.assertEqual(declared['requirements']['columns'], ['摘要', '页码'])
        self.assertEqual(read, selection)
        self.assertEqual(fetch_one(conn, 'SELECT input_files_json FROM general_runs WHERE run_id=%s',
                                   (run_id,))['input_files_json'], '[]')
        return actor, root, run_id, saved, binding, selection

    def test_copy_legacy_with_assets_and_basis_reaches_first_saved_run(self):
        from tests.support.old_form_freeze import keep_old_form_freeze; keep_old_form_freeze(self)
        from app.services import workflow_v2_iteration_store as store

        with self.connection() as conn:
            actor, root, run_id, saved, binding, selection = self._start_sections(conn, attachments=True)
            row, ws, _ = workspace._owned(conn, root, actor.user_id)
            original = row['form_json']
            self.assertEqual(len(original['assets']), 1)
            self.assertEqual(len(original['basis_file_ids']), 1)
            self.assertTrue(ws['adapter_draft']['attachment_roles'])
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                (saved['skill_version_id'],))
            graph, _ = managed_workflow.validate_frozen(conn, version, user_id=actor.user_id)
            self.assertTrue(workflow.supports_partial_reuse({'kind': materials.SECTIONS}, graph,
                                                            prepared_iteration=None))
            ctx = SimpleNamespace(conn_factory=self.connection, parent_run_id=run_id, workspace_material=selection,
                workspace_binding=binding, workflow_inputs={}, manifest=graph['frozen_dependencies'], deadline=float('inf'))
            conn.commit()
            materials.sections.prepare(ctx)
            rows = store.items(conn, run_id)
            self.assertEqual([loads_json(row['frozen_input_json'], {}) for row in rows], selection['objects'])
            attempt = ws['attempts'][ws['active_attempt_key']]
            source = fetch_one(conn, 'SELECT form_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                               (attempt['source_draft_id'],))['form_json']
            self.assertEqual((source['assets'], source['basis_file_ids']), ([], []))
            report = materials.sections.merge_results(selection['objects'], [], frozen_columns=['摘要', '页码'])
            preview = dict(run_id=run_id, workspace_result=dict(kind=materials.SECTIONS, report=report))
            advanced = workspace._advance(conn, root, ws['active_attempt_key'], preview, user_id=actor.user_id,
                                          is_admin=actor.is_admin)
            self.assertEqual(advanced['current']['run_id'], run_id)
            resumed, _, _ = workspace._owned(conn, root, actor.user_id)
            self.assertEqual(resumed['form_json']['assets'], original['assets'])
            self.assertEqual(resumed['form_json']['basis_file_ids'], original['basis_file_ids'])

    def test_saved_section_workbooks_and_word_require_original_reuse_receipt(self):
        from tests.support.old_form_freeze import keep_old_form_freeze; keep_old_form_freeze(self)
        from openpyxl import load_workbook
        from app.api.v1.skill_runs import export_result_view_endpoint, export_table_review_endpoint
        from app.services import skill_reference_scope_service as references
        from app.services import workspace_material_binding as bindings, workspace_workflow_result as results
        from app.services import workflow_v2_iteration_store as store
        from app.services.common_result_exit_service import seal_submission
        from app.services.run_artifact_service import resolve_accessible_artifact_path

        org = materials.sections
        with self.connection() as conn:
            actor, _, original, saved, binding, selection = self._start_sections(conn, attachments=False)
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                (saved['skill_version_id'],))
            graph, child_steps = managed_workflow.validate_frozen(conn, version, user_id=self.user)
            step_id = graph['frozen_dependencies']['skills']['organize']['skill_version_id']
            child_version = child_steps[step_id]
            ctx = SimpleNamespace(conn_factory=self.connection, parent_run_id=original, workspace_material=selection,
                workspace_binding=binding, workflow_inputs={}, manifest=graph['frozen_dependencies'], deadline=float('inf'),
                user_id=actor.user_id)
            org.prepare(ctx)
            child = str(uuid4())
            item = selection['objects'][1]
            child_options = {'_document_section': item}
            bindings.bind_child_material(conn, child_version, child_options, run_id=child, user_id=self.user,
                run_purpose='studio_eval', parent_run_id=original, node_id='organize', object_key=item['item_key'],
                inputs={}, input_files=[])
            table = dict(columns=['摘要', '页码'], rows=[dict(cells={'摘要': '沿用资料独有结论', '页码': '2'},
                status='已核对依据', review_reasons=[], basis=[])], section=dict(item_key=item['item_key']),
                completion=dict(status='complete'))
            result = seal_submission(dict(output='fixture', output_object=table, trace={}), run_id=child,
                                     version=child_version, original_input={})
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
                input_text,created_at,parent_run_id,options_json,inputs_json,output,output_object_json,trace_json)
                VALUES(%s,%s,%s,%s,'studio_eval','success','',%s,%s,%s,%s,%s,%s,%s)''',
                (child, child_version['skill_id'], child_version['skill_version_id'], self.user, utc_now_iso(),
                 original, dumps_json(child_options), '{}', result['output'], dumps_json(result['output_object']),
                 dumps_json(result['trace'])))
            conn.execute('''UPDATE workflow_v2_iteration_items SET child_run_id=%s,status='success',result_json=%s
                WHERE parent_run_id=%s AND item_index=1''',
                (child, dumps_json({'child_run': {'run_id': child}}), original))
            receipt = results._receipt(fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child,)))
            current, other = str(uuid4()), str(uuid4())
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) "
                         "VALUES(%s,%s,'test','admin','test','test')", (other, other))
            options = loads_json(saved['options_json'], {})
            options[references.RUN_KEY]['run_id'] = current
            current_binding = dict(binding, run_id=current, private=dict(binding['private'], execution_scope='partial',
                revision_plan={'reuse': {item['item_key']: receipt}}))
            options[bindings.KEY] = current_binding
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
                input_text,created_at,runtime_mode,options_json,inputs_json,skill_version_snapshot_json)
                VALUES(%s,%s,%s,%s,'studio_eval','success','',%s,'workflow',%s,%s,%s)''',
                (current, saved['skill_id'], saved['skill_version_id'], self.user, utc_now_iso(),
                 dumps_json(options), '{}', saved['skill_version_snapshot_json']))
            conn.commit()
            ctx.parent_run_id, ctx.workspace_binding = current, current_binding
            org.prepare(ctx)
            self.assertIsNone(store.items(conn, current)[1]['child_run_id'])
            app_file = org.merge(ctx).artifacts[0]
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
                xlsx = export_result_view_endpoint(current, conn=conn, current_user=actor)
                docx = export_table_review_endpoint(current, conn=conn, current_user=actor, format='docx')
            def read_path(path, reader):
                return resolve_accessible_artifact_path(conn, run_id=current,
                    artifact_path=path, user_id=reader, role='member' if reader == self.user else 'admin')
            from pathlib import Path
            saved_paths = [app_file['path'], *[f"exports/{Path(response.path).name}" for response in (xlsx, docx)]]
            for path in saved_paths:
                data = read_path(path, self.user).read_bytes()
                if path.endswith('.xlsx'):
                    self.assertIn('沿用资料独有结论', str(list(load_workbook(BytesIO(data))['整理结果'].values)))
                else:
                    with ZipFile(BytesIO(data)) as doc:
                        self.assertIn('沿用资料独有结论', doc.read('word/document.xml').decode())
                self.assertIsNone(org.read_access(conn, current, other)[1])
                with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                    read_path(path, other)
            conn.execute("UPDATE general_runs SET output='变更后的原子结果' WHERE run_id=%s", (child,))
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                read_path(saved_paths[0], self.user)

    def test_whole_report_and_mixed_marks_plan_all_objects_and_column_edits_stop_at_preview(self):
        from app.services.workspace_workflow_result import unit_id

        original = '逐段整理。栏目：摘要、页码。'
        form = AuthoringFormInput(name='整理', authoring_entry=AuthoringEntry(original_text=original))
        previous = dict(run_id='saved', version_id='saved-version', material={})
        base = {key: previous[key] for key in ('run_id', 'version_id')}
        ws = dict(workspace_revision=1, attempts={'saved': previous})
        requirements = {'columns': ['摘要', '页码']}
        selection = dict(kind=materials.SECTIONS, objects=[{'item_key': key} for key in ('first', 'second')])
        actor = dict(user_id=self.user, is_admin=False)
        with patch.object(workflow, 'fetch_one'), patch.object(workflow.bindings, 'declaration',
                return_value={'kind': materials.SECTIONS, 'requirements': requirements}), \
                patch.object(workflow, '_selection', return_value=selection):
            for marks in ([None], [None, unit_id(materials.SECTIONS, 'first')]):
                feedback = {'marks': [{'unit_id': mark} for mark in marks]}
                _, _, source = workflow.prepare_revision(None, {}, previous, form, original, [], feedback, **actor)
                plan = workflow.plan_revision(None, {}, previous, source_fields=source, **actor)
                self.assertEqual(plan['execution_scope'], 'full')
                self.assertEqual(workflow.project_revision_plan(plan)['object_positions'], [1, 2])
                self.assertNotIn('reuse', plan)
            for changed in ('逐段整理。栏目：处置、页码。', '逐段整理。'):
                with patch.object(workspace, 'revision_inputs', return_value=(form, changed, [], [], [], {})), \
                        self.assertRaisesRegex(ValueError, 'workspace_workflow_columns_need_confirmation'):
                    workspace.revision_impact(None, ws, workflow, base, **actor)
            _, unchanged_columns, _ = workflow.prepare_revision(
                None, {}, previous, form, '逐段简洁整理。栏目：摘要、页码。', [], {}, **actor)
            self.assertEqual(unchanged_columns, requirements)

    def test_comparison_uses_deliverables_and_sources_even_when_counts_are_equal(self):
        def projection(text, page):
            return {'workspace_result': {'kind': materials.SECTIONS, 'report': {
                'columns': ['处置'], 'sections': [{'item_key': 'section', 'section_index': 1, 'row_count': 1}],
                'rows': [dict(cells={'处置': text}, origins=[{'item_key': 'section'}],
                              basis=[dict(document_id='synthetic', page_no=page, quote='可核对的合成出处')])],
            }}}
        before = workflow.project_preview('before', projection('保留', 1))
        changed_text = workflow.project_preview('after', projection('删除', 1))
        changed_source = workflow.project_preview('after', projection('保留', 2))
        for after in (changed_text, changed_source):
            self.assertTrue(workflow.compare_results(before, after)[0]['rows'][0]['changed'])
            self.assertTrue(after[0]['source_ids'])
        self.assertIn('处置：删除', changed_text[0]['text'])
        self.assertIn('第 2 页', changed_source[0]['text'])
        pending = {'workspace_result': {'kind': materials.RECORDS, 'report': {'items': [
            dict(encounter_id='record', version_id='version', item_index=0, issue_count=None, safe_reason=None)]}}}
        self.assertIn('问题数未知', workflow.project_preview('pending', pending)[0]['text'])

    def test_revision_impact_requires_both_column_lists_to_match_confirmed_columns(self):
        previous = dict(run_id='saved', version_id='saved-version', material={})
        base = {key: previous[key] for key in ('run_id', 'version_id')}
        ws = dict(workspace_revision=1, attempts={'saved': previous})
        actor = dict(user_id=self.user, is_admin=False)
        title = '逐段整理。'
        cases = (
            ('分行栏目被替换', ['摘要', '页码'], '栏目：\n摘要\n页码', '栏目：\n摘要\n处置', False),
            ('正文栏目与手工确认不符', ['摘要', '页码'], '栏目：摘要、处置。', '精简。栏目：摘要、处置。', False),
            ('从界面手工补栏', ['摘要', '页码'], '', '精简。', False),
            ('单列后另起一行加列', ['摘要'], '栏目：摘要', '栏目：摘要\n处置', False),
            ('同一列清单换分隔符', ['摘要', '页码'], '栏目：摘要、页码。', '列名：摘要，\n页码。', True),
            ('栏目顺序调整', ['摘要', '页码'], '栏目：摘要、页码。', '栏目：页码、摘要。', False),
        )
        selection = dict(kind=materials.SECTIONS, objects=[dict(item_key='first')])
        with patch.object(workflow, 'fetch_one'), patch.object(workflow, '_selection', return_value=selection):
            for label, columns, original, changed, allowed in cases:
                form = AuthoringFormInput(name='整理', authoring_entry=AuthoringEntry(original_text=title + original))
                declared = dict(kind=materials.SECTIONS, requirements=dict(columns=columns))
                with self.subTest(label=label), patch.object(workflow.bindings, 'declaration', return_value=declared), \
                        patch.object(workspace, 'revision_inputs', return_value=(form, title + changed, [], [], [], {})):
                    if allowed:
                        impact = workspace.revision_impact(None, ws, workflow, base, **actor)
                        self.assertEqual(impact['plan']['object_positions'], [1])
                    else:
                        with self.assertRaisesRegex(ValueError, 'workspace_workflow_columns_need_confirmation'):
                            workspace.revision_impact(None, ws, workflow, base, **actor)

    def test_comparison_detects_changed_record_source_link_targets(self):
        def projection(source):
            return workflow.project_preview('preview', {'workspace_result': {'kind': materials.RECORDS, 'report': {
                'items': [dict(encounter_id='record', version_id='version', item_index=0, issue_count=1,
                               issues=[dict(problem='合成问题', original_sources=[source])])],
            }}})

        locator = dict(version_id='version', detail_id='first-detail', unit_id='first-unit',
                       detail_start=0, detail_end=12)
        for field, located in (
            ('locator', lambda target: {'locator': target}),
            ('locators', lambda target: {'locators': [target]}),
            ('original_locations', lambda target: {'original_locations': [dict(locator=target, start=0, end=4)]}),
        ):
            source = dict(source_kind='mda_medcase', excerpt='合成出处', start=0, end=4, source_ref='before')
            before = projection(dict(source, **located(locator)))
            identical = projection(dict(source, source_ref='after', **located(locator)))
            self.assertFalse(workflow.compare_results(before, identical)[0]['rows'][0]['changed'])
            for changed in (dict(locator, detail_id='second-detail'), dict(locator, unit_id='second-unit')):
                with self.subTest(field=field, changed=changed):
                    after = projection(dict(source, **located(changed)))
                    self.assertEqual(before[0]['text'], after[0]['text'])
                    self.assertTrue(workflow.compare_results(before, after)[0]['rows'][0]['changed'])
