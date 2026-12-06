"""One saved workspace version reaches real run persistence and the host tool loop."""
from tests.support import test_env  # noqa: F401

import asyncio
from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException, Response
from openpyxl import load_workbook

from app.api.v1 import skill_runs as run_api
from app.api.v1.skills import rollback_skill_version
from app.api.v1.skill_test import _project_saved_version_preview
from app.core.config import get_settings
from app.core.database import loads_json
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.schemas.skills import RollbackSkillRequest
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_document as document
from app.services import authoring_workspace_identity as identity
from app.services import authoring_workspace_service as workspace
from app.services import general_task_service as tasks
from app.services import skill_run_router_service as router
from app.services import skill_run_service as runner
from app.services import skill_result_view_service as result_views, skill_service
from app.services import workspace_material_binding as bindings
from app.services.general_run_knowledge_source_service import resolve_general_run_knowledge_source
from app.services.object_access_policy import check_object_read_access
from tests.unit import test_authoring_form_compile_pg as fixture


class DocumentWorkspacePG(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    asset = fixture.FormCompilePGTests.asset

    def setUp(self):
        fixture.FormCompilePGTests.setUp(self)
        self.enterContext(patch.object(workspace, 'get_settings',
            return_value=replace(get_settings(), feature_authoring_workspace_writes=True)))
        for module in (runner, tasks):
            self.enterContext(patch.object(module, 'get_conn', self.connection))
        self.enterContext(patch.object(runner, 'get_settings', return_value=self.settings))
        self.enterContext(patch.object(router, 'get_settings', return_value=self.settings))
        self.file_id = self.asset('test.txt', '第一条原文。\n\n第二条原文。'.encode())
        self.actor = SimpleNamespace(user_id=self.user, role='admin', is_admin=True)

    def receipts(self, messages, tools, **kwargs):
        self.assertEqual([tool['function']['name'] for tool in tools], ['submit_file_result'])
        self.assertIs(kwargs.get('force_tool'), True)
        received = [json.loads(message['content']) for message in messages if message['role'] == 'tool']
        if received:
            windows = received[0]['windows']
            args = dict(rows=[dict(cells={'value': item['text']}, citations=[dict(source_ref=item['source_ref'],
                start=item['start'], end=item['end'], quote=item['text'])]) for item in windows])
        else:
            repair = json.loads(messages[-1]['content'].split('\n', 1)[1])
            args = repair['submission']
        return dict(content='', tool_calls=[dict(id='offline-submit', type='function',
            function=dict(name='submit_file_result', arguments=json.dumps(args, ensure_ascii=False)))])

    def build_draft(self, conn, policy, *, text='每次给一份资料。读完整份，整理原文。', shape=None,
                    name='整篇资料整理'):
        form = AuthoringFormInput(name=name, authoring_entry=AuthoringEntry(original_text=text))
        draft = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None,
                                           form=form, user_id=self.user, is_admin=True)
        root = draft['form_draft_id']
        suggestion = dict(processing='material', name=form.name, multi_step=False,
            task_intent={'kind': 'writing'}, sections={'purpose': text},
            material_input=dict(source='per_run', granularity='whole', granularity_quote='读完整份'))
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=suggestion):
            identified = actions.execute_action(conn, root_id=root, action='identify', request_id=str(uuid4()),
                expected_workspace_revision=0, base=None, payload={}, user_id=self.user, is_admin=True)
        self.assertEqual(identified['draft']['workspace']['adapter_key'], document.KEY)
        actions.execute_action(conn, root_id=root, action='confirm_document_input', request_id=str(uuid4()),
            expected_workspace_revision=1, base=None, payload={'policy': policy}, user_id=self.user, is_admin=True)
        draft = workspace.update_workspace(conn, root_id=root, user_id=self.user, is_admin=True,
            expected_workspace_revision=2, shape=shape or dict(kind='row', fields=[dict(key='value', label='原文', type='cited_text')]),
            materials={'primary': dict(adapter_key=document.KEY, material_id=self.file_id, material_revision='current')})
        return root, draft

    def test_every_independent_old_single_file_draft_is_retired_and_kept_kinds_stay_editable(self):
        entry = {'original_text': '整理一份资料的要点。', 'route': 'material'}
        retired = {
            'chosen single-file route': {'authoring_entry': entry},
            'seven columns before the entry': {'purpose': '整理一份资料的要点。'},
            'route chosen with a one-file organization': {'authoring_entry': {**entry, 'suggestion': {
                'processing': 'material', 'material_organization': {'kind': 'one_file'}}}},
        }
        kept = {
            'blank form': ({}, None),
            'original still waiting for its route': ({'authoring_entry': {**entry, 'route': None}}, None),
            'original that describes several steps': ({'authoring_entry': {**entry, 'suggestion': {
                'processing': 'material', 'multi_step': True}}}, None),
            'original that describes a batch': ({'authoring_entry': {**entry, 'suggestion': {
                'processing': 'material', 'batch_plan': {'object_kind': 'table'}}}}, None),
            'rule package': ({'authoring_entry': entry, 'decision': {'schema_version': 'decision/v1'}}, None),
            'waiting for a rule package': ({'authoring_entry': entry}, {'decision_package_wait': {'revision': 0}}),
            'external operation': ({'authoring_entry': entry, 'operation': {'operation_id': 'synthetic'}}, None),
            'imported body': ({'purpose': '原文', 'body': '保留的正文。'}, None),
            'questionnaire': ({'purpose': '原文', 'authoring_questions': {'schema_version': 'authoring_questions/v3'}}, None),
            'record draft': ({'processing': 'encounter', 'purpose': '原文'}, None),
            'workflow draft': ({'mode': 'workflow', 'purpose': '原文'}, None),
        }
        for label, form in retired.items():
            with self.subTest(label):
                self.assertTrue(document.retires_form({'mode': 'ability', 'processing': 'material', **form}))
        for label, (form, assist) in kept.items():
            with self.subTest(label):
                self.assertFalse(document.retires_form({'processing': 'material', **form}, assist=assist))

    def test_old_single_file_version_stays_read_only_and_no_old_entry_opens(self):
        from app.services import authoring_form_service as forms
        from tests.support.old_form_freeze import keep_old_form_freeze

        draft = fixture.FormCompilePGTests.create(self)
        prepared = fixture.FormCompilePGTests.prepare(self, draft)
        result = fixture.FormCompilePGTests.generate(self, draft, prepared)
        keep_old_form_freeze(self)
        with self.connection() as conn:
            # The workflow that asked for this step is gone: the draft is an ordinary old single-file draft.
            conn.execute("UPDATE authoring_form_drafts SET state='archived' WHERE owner_user_id=%s "
                         "AND form_json->>'mode'='workflow'", (self.user,))
            # Its version runs as published and opens its saved draft read-only (retirement batch 3).
            reopened = forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=str(uuid4()), user_id=self.user, is_admin=True)
            self.assertTrue(reopened['legacy_authoring_read_only'])
            self.assertEqual(reopened['form_draft_id'], draft['form_draft_id'])
            loaded = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, is_admin=True)
            self.assertTrue(loaded['legacy_authoring_read_only'])
            self.assertEqual(loaded['form']['purpose'], draft['form']['purpose'])
            with self.assertRaisesRegex(forms.AuthoringFormError, 'legacy_authoring_read_only'):
                forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=loaded['revision'],
                                  form=AuthoringFormInput(**loaded['form']), user_id=self.user, is_admin=True)
            # "带上原话去创建" into the old entry is gone too: 新建技能 is the only entry.
            with self.assertRaisesRegex(forms.AuthoringFormError, 'legacy_authoring_read_only'):
                forms.create_form(conn, create_request_id=str(uuid4()), user_id=self.user, is_admin=True,
                    form=AuthoringFormInput(authoring_entry=AuthoringEntry(original_text='分三步处理。', route=None)))

    def test_workspace_trial_binds_delivers_and_reads_exact_sources(self):
        async def start(conn, root, draft):
            response, run_id = await workspace.start_attempt(conn, root_id=root, actor=self.actor,
                request_key=str(uuid4()), expected_workspace_revision=draft['workspace']['workspace_revision'],
                purpose='initial')
            stream = response[1] if isinstance(response, tuple) else response.body_iterator
            async for _ in stream:
                pass
            return run_id

        with self.connection() as conn, patch.object(tasks, '_call_llm_with_tools', side_effect=self.receipts):
            root, draft = self.build_draft(conn, 'per_run')
            run_id = asyncio.run(start(conn, root, draft))
            preview = _project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=True)
            self.assertEqual(preview['status'], 'success', preview.get('error_text'))
            self.assertEqual(preview['result_completion']['state'], 'complete')
            self.assertEqual([row['values']['value'] for row in preview['result_view']['table_rows']], ['第一条原文。', '第二条原文。'])
            self.assertEqual(len(preview['knowledge_grounding']['sources']), 2)
            ref = preview['knowledge_grounding']['sources'][1]['source_ref']
            source = resolve_general_run_knowledge_source(conn, run_id=run_id, source_ref=ref,
                                                         user_id=self.user, role='admin')
            self.assertEqual(source.to_meta()['file_unit_ordinal'], 2)
            self.assertTrue(document.assess_review(conn, preview['skill_id'], preview['skill_version_id'], run_id))
            detail = router.get_skill_run_detail(conn, run_id, user_id=self.user, role='admin',
                                                 department=None, is_department_head=False)
            self.assertEqual(len(detail['result_view']['table_rows']), 2)
            stored_trace = conn.execute('SELECT trace_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            limits = loads_json(stored_trace['skill_version_snapshot_json'], {})['_runtime_limits']
            self.assertEqual((limits['C'], limits['cumulative_usage']), (260000, 'total_tokens'))
            trace = loads_json(stored_trace['trace_json'], {})
            trace['knowledge_grounding']['sources'][0]['receipt_seal'] = 'invalid'
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s', (json.dumps(trace), run_id))
            readbacks = [_project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=True),
                         tasks.get_general_task(conn, run_id, include_studio=True, reader_user_id=self.user)]
            detail = router.get_skill_run_detail(conn, run_id, user_id=self.user, role='admin',
                                                 department=None, is_department_head=False)
            readbacks.append({**detail['analysis_result'], 'knowledge_grounding': detail['knowledge_grounding']})
            for public in readbacks:
                # Readers get only the verified content as text, never the sealed report.
                self.assertNotIn('schema_version', public['output'])
                self.assertNotIn('第一条原文', public['output'])
                self.assertIn('第二条原文', public['output'])
                self.assertEqual(len(public['knowledge_grounding']['sources']), 1)
            self.assertEqual(readbacks[0]['result_completion']['label'], '已完成，需人工 1 项')
            self.assertEqual(readbacks[0]['result_view']['result_completion']['label'], '已完成，需人工 1 项')
            self.assertEqual(readbacks[0]['result_view']['table_rows'][0]['state'], 'manual_required')
            self.assertFalse(document.assess_review(conn, preview['skill_id'], preview['skill_version_id'], run_id))
            meta = run_api.get_general_skill_run_knowledge_source_meta_endpoint(
                run_id, ref, Response(), conn=conn, current_user=self.actor)
            self.assertEqual(meta['data']['file_unit_ordinal'], 2)
            download = run_api.download_general_skill_run_knowledge_source_endpoint(
                run_id, ref, conn=conn, current_user=self.actor)
            self.assertEqual(Path(download.path).read_bytes(),
                             '第一条原文。\n\n第二条原文。'.encode())
            bad_ref = trace['knowledge_grounding']['sources'][0]['source_ref']
            with self.assertRaises(HTTPException):
                run_api.download_general_skill_run_knowledge_source_endpoint(
                    run_id, bad_ref, conn=conn, current_user=self.actor)
            run = bindings.saved_row(conn, run_id)
            self.assertEqual(loads_json(run['options_json'], {})[bindings.KEY]['private']['manifest']['file_id'], self.file_id)
            opened = document.files.open_material(conn, file_id=self.file_id, user_id=self.user)
            opened.path.write_bytes(b'replaced')
            self.assertEqual(check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=run_id,
                user_id=self.user, role='admin', owner_column='user_id'), 'access_denied')

    def test_p0_self_edit_reads_persisted_unpublished_version_before_run(self):
        self._check_self_edit_revision()

    def test_p0_resumed_reservation_rejects_changed_result_before_creating_a_version(self):
        self._check_self_edit_revision(change_result_at='reservation')

    def test_p0_form_apply_revalidates_the_result_after_compiler_commits(self):
        self._check_self_edit_revision(change_result_at='apply')

    def _check_self_edit_revision(self, *, change_result_at=None):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.deps import get_current_user
        from app.api.v1 import general_authoring as api, skill_test

        text = '每次给一份资料。读完整份，整理原文。\n\n示例：用短句。'
        own_text = '保留每段原来的顺序。'
        with (
            self.connection() as conn,
            patch.object(tasks, '_call_llm_with_tools', side_effect=self.receipts) as model,
            patch.object(skill_test, 'get_settings', return_value=replace(self.settings, feature_skill_studio=True)),
            TestClient(FastAPI()) as client,
        ):
            name = 'P0-文书自写落点'
            self.file_id = self.asset('P0-合成资料.txt', '第一条原文。\n\n第二条原文。'.encode())
            root, _ = self.build_draft(conn, 'per_run', name=name, text=text)
            app = client.app
            app.include_router(api.router, prefix='/api/v1')
            app.include_router(skill_test.router, prefix='/api/v1')

            def isolated_db():
                with self.connection() as request_conn:
                    yield request_conn

            app.dependency_overrides.update({api.get_db: isolated_db, get_current_user: lambda: self.actor})
            url = f'/api/v1/general-authoring/forms/{root}'

            def data(response):
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()['data']

            def saved():
                return data(client.get(url))['workspace']

            def update(**payload):
                return client.put(url + '/workspace', json=dict(
                    expected_workspace_revision=saved()['workspace_revision'], **payload))

            first = client.post(url + '/workspace/runs', json=dict(
                expected_workspace_revision=saved()['workspace_revision'], request_key=str(uuid4()), purpose='initial'))
            self.assertEqual(first.status_code, 200, first.text)
            base = saved()['current']
            run_id = base['run_id']
            preview = _project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=True)
            self.assertEqual(preview['result_completion']['state'], 'complete')
            view = saved()['views'][run_id]
            mark_id = str(uuid4())
            mark = dict(mark_id=mark_id, run_id=run_id, unit_id=None, unit_digest=view['result_digest'], text='漏了一条')
            data(update(feedback_run_id=run_id, marks=[mark]))
            self.assertEqual(saved()['feedback'][run_id]['changes'], [])
            options = data(client.post(url + '/workspace/actions', json=dict(
                action='self_edit_options', request_id=str(uuid4()), expected_workspace_revision=saved()['workspace_revision'],
                base=base, payload={'mark_id': mark_id})))['result']
            choice = dict(mark_id=mark_id, choice='self', operation='insert', target=options[0]['key'],
                          self_text=own_text, base_version_id=base['version_id'])
            stale = update(feedback_run_id=run_id, choices=[dict(choice, base_version_id=str(uuid4()))])
            self.assertEqual((stale.status_code, stale.json()['detail']), (409, 'workspace_result_changed'))
            data(update(feedback_run_id=run_id, choices=[choice]))
            request = dict(request_key=str(uuid4()), expected_workspace_revision=saved()['workspace_revision'],
                           purpose='revision', base_version_id=base['version_id'], base_run_id=run_id)

            if change_result_at:
                from app.services import authoring_form_compile_service as compiler

                def count_versions():
                    return conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',
                                        (preview['skill_id'],)).fetchone()['n']

                def change_result():
                    row = conn.execute('SELECT trace_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                    trace = loads_json(row['trace_json'], {})
                    trace['knowledge_grounding']['sources'][0]['receipt_seal'] = 'invalid'
                    conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s', (json.dumps(trace), run_id))
                    conn.commit()

                before = count_versions()
                if change_result_at == 'reservation':
                    reserved = workspace.reserve_attempt(conn, root_id=root, user_id=self.user, is_admin=True, **request)
                    self.assertNotIn('version_id', reserved)
                    change_result()
                    with patch.object(document, 'prepare_version', wraps=document.prepare_version) as generate:
                        refused = client.post(url + '/workspace/revision-preview', json=request)
                    generate.assert_not_called()
                else:
                    generate_form = compiler.generate_form

                    def after_prepare(*args, **kwargs):
                        change_result()
                        return generate_form(*args, **kwargs)

                    with patch.object(compiler, 'generate_form', side_effect=after_prepare):
                        refused = client.post(url + '/workspace/revision-preview', json=request)
                self.assertEqual((refused.status_code, refused.json()['detail']),
                                 (409, dict(code='workspace_result_changed', mark_ids=[mark_id])))
                self.assertEqual(count_versions(), before)
                self.assertEqual(model.call_count, 1)
                return

            with patch.object(document, 'self_edit_instructions', return_value={}):
                missing = data(client.post(url + '/workspace/revision-preview', json=request))
                self.assertFalse(missing['edits'][0]['landed'])
                self.assertIsNone(missing['edits'][0]['instruction'])
                refused = client.post(url + '/workspace/runs', json=request)
                self.assertEqual((refused.status_code, refused.json()['detail']), (409, 'workspace_edit_not_landed'))
            receipt = data(client.post(url + '/workspace/revision-preview', json=request))
            self.assertEqual(receipt, data(client.post(url + '/workspace/revision-preview', json=request)))
            (place,) = receipt['edits']
            self.assertTrue(place['landed'], place)
            self.assertEqual(place['body']['quote'], own_text)
            self.assertEqual(place['instruction']['quote'], own_text)
            version = conn.execute('SELECT logic_notes,is_published FROM skill_versions WHERE skill_version_id=%s',
                                   (receipt['version_id'],)).fetchone()
            self.assertIn(own_text + '\n示例：', version['logic_notes'])
            self.assertFalse(version['is_published'])
            self.assertIsNone(bindings.saved_row(conn, receipt['run_id']))
            self.assertEqual(saved()['current'], base)
            self.assertEqual(model.call_count, 1)
            launched = client.post(url + '/workspace/runs', json=request)
            self.assertEqual(launched.status_code, 200, launched.text)
            revised = saved()['current']
            self.assertEqual(revised, dict(version_id=receipt['version_id'], run_id=receipt['run_id']))
            other_material = self.asset('P0-换试跑资料.txt', '一条合成原文。'.encode())
            data(update(materials={
                slot: dict(adapter_key=document.KEY, material_id=other_material, material_revision='current')
                for slot in ('primary', 'secondary')
            }))
            direct = f'/api/v1/skill-editor/{preview["skill_id"]}/versions/{receipt["version_id"]}/preview-stream'
            original_instructions = document.self_edit_instructions
            seen_versions = []

            def missing_on_revised(conn, version, targets):
                seen_versions.append(str(version['skill_version_id']))
                return {} if seen_versions[-1] == receipt['version_id'] else original_instructions(conn, version, targets)

            with patch.object(document, 'self_edit_instructions', side_effect=missing_on_revised):
                for purpose in ('repeat', 'material', 'secondary'):
                    with self.subTest(purpose=purpose):
                        before = model.call_count
                        no_launch = client.post(url + '/workspace/runs', json=dict(
                            request_key=str(uuid4()), expected_workspace_revision=saved()['workspace_revision'],
                            purpose=purpose, base_version_id=revised['version_id'], base_run_id=revised['run_id']))
                        self.assertEqual((no_launch.status_code, no_launch.json()['detail']),
                                         (409, 'workspace_edit_not_landed'))
                        self.assertEqual(model.call_count, before)
                direct_refusal = client.post(direct, json={})
                self.assertEqual((direct_refusal.status_code, direct_refusal.json()['detail']),
                                 (409, 'workspace_edit_not_landed'))
            self.assertEqual(seen_versions.count(receipt['version_id']), 4)
            self.assertLessEqual(set(seen_versions), {base['version_id'], receipt['version_id']})
            if os.environ.get('YXDP2_SELF_EDIT_PRINT_RECEIPT') == '1':
                print(json.dumps(dict(name=name, root_id=root, base=base, baseline_status=preview['status'],
                    unpublished=not version['is_published'], revised_run_started=True, external_model_calls=0,
                    **receipt), ensure_ascii=False), flush=True)

    def test_formal_launches_share_binding_and_resume_from_saved_inputs(self):
        async def collect(stream):
            async for _ in stream:
                pass

        async def launch_trial(conn, root, draft):
            response, run_id = await workspace.start_attempt(conn, root_id=root, actor=self.actor,
                request_key=str(uuid4()), expected_workspace_revision=draft['workspace']['workspace_revision'], purpose='initial')
            await collect(response.body_iterator)
            return run_id

        with self.connection() as conn, patch.object(tasks, '_call_llm_with_tools', side_effect=self.receipts):
            root, draft = self.build_draft(conn, 'fixed')
            trial_id = asyncio.run(launch_trial(conn, root, draft))
            from app.services.authoring_form_service import get_form

            ready = get_form(conn, form_draft_id=root, user_id=self.user, is_admin=True)['workspace']
            current = ready['current']
            self.assertEqual(current['run_id'], trial_id)
            workspace.update_workspace(conn, root_id=root, user_id=self.user, is_admin=True,
                expected_workspace_revision=ready['workspace_revision'], review_run_id=trial_id)
            skill_id = conn.execute('SELECT skill_id FROM general_runs WHERE run_id=%s', (trial_id,)).fetchone()['skill_id']
            version_id = current['version_id']
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
            old_page = identity.review_readiness(conn, version)
            self.assertTrue(old_page['ready'])
            self.assertEqual(old_page['review_items'], [])
            updated = get_form(conn, form_draft_id=root, user_id=self.user, is_admin=True)['workspace']
            marked = workspace.update_workspace(conn, root_id=root, user_id=self.user, is_admin=True,
                expected_workspace_revision=updated['workspace_revision'], feedback_run_id=trial_id,
                marks=[dict(mark_id=str(uuid4()), run_id=trial_id, unit_id=None,
                    unit_digest=updated['views'][trial_id]['result_digest'], text='请核对合成结果')])
            workspace.update_workspace(conn, root_id=root, user_id=self.user, is_admin=True,
                expected_workspace_revision=marked['workspace']['workspace_revision'], review_run_id=trial_id)
            new_page = identity.review_readiness(conn, version)
            self.assertTrue(new_page['ready'])
            self.assertEqual(old_page['run_id'], new_page['run_id'])
            self.assertEqual(len(new_page['review_items']), 1)
            self.assertNotEqual(old_page['review_digest'], new_page['review_digest'])
            conn.commit()
            with self.assertRaisesRegex(ValueError, 'workspace_review_target_changed'):
                skill_service.publish_version(conn, skill_id, version_id, '隔离验收',
                    user_id=self.user, is_admin=True, workspace_review_run_id=trial_id,
                    workspace_review_digest=old_page['review_digest'])
            conn.rollback()
            self.assertFalse(conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s',
                (version_id,)).fetchone()['is_published'])
            skill_service.publish_version(conn, skill_id, version_id, '隔离验收', user_id=self.user, is_admin=True,
                                          workspace_review_run_id=trial_id,
                                          workspace_review_digest=new_page['review_digest'])
            conn.commit()
            self.assertEqual(runner.get_run_config_v2(conn, skill_id, user_id=self.user, is_admin=True)['material_policy']['required'], False)
            skill = conn.execute('SELECT * FROM skills WHERE skill_id=%s', (skill_id,)).fetchone()
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
            async def launch_stream():
                stream_id, stream = await runner.stream_skill_run(conn, skill, version,
                    user_id=self.user, is_admin=True, inputs={}, source='skill_runs')
                await collect(stream)
                return stream_id

            launched = [asyncio.run(launch_stream())]
            queued = tasks._create_general_task_internal(conn, {'skill_id': skill_id, 'input_text': document.PROMPT},
                user_id=self.user, is_admin=True, skill_version_id=version_id, defer_execution=True)
            launched.append(queued['run_id'])
            sync = dict(skill_id=skill_id, version=version, user_id=self.user, is_admin=True, input_text='',
                        lifecycle_enforcement='active_published', run_purpose='production_review')
            tasks.run_skill_sync(conn, **sync, run_id_override=queued['run_id'],
                general_input={document.SLOT: 'fake'}, runtime_file_ids=['fake'], options_override={bindings.KEY: {'fake': True}})
            new_id = str(uuid4())
            tasks.run_skill_sync(conn, **sync, run_id_override=new_id)
            launched.append(new_id)
            for run_id in launched:
                row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(row['status'], 'success', row['error_text'])
                self.assertEqual(loads_json(row['options_json'], {})[bindings.KEY]['private']['manifest']['file_id'], self.file_id)
                limits = loads_json(row['skill_version_snapshot_json'], {})['_runtime_limits']
                self.assertEqual((limits['C'], limits['cumulative_usage']), (260000, 'total_tokens'))
            with self.assertRaisesRegex(ValueError, 'workspace_material_input_invalid'):
                tasks.run_skill_sync(conn, **sync, supplementary_files=[{'file_id': self.file_id}])
            export = dict(skill_id=skill_id, user_id=self.user, role='admin', department=None)
            book = load_workbook(BytesIO(router.export_skill_runs(conn, **export)), read_only=True)
            self.addCleanup(book.close)
            self.assertTrue(any('第二条原文。' in line for line in book.active.values))
            for run_id in launched:
                snapshot = loads_json(bindings.saved_row(conn, run_id)['skill_version_snapshot_json'], {})
                snapshot.pop(bindings.KEY)
                conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                             (json.dumps(snapshot), run_id))
            with self.assertRaises(result_views.ResultViewError):
                result_views.run_view(conn, launched[0], user_id=self.user, role='admin')
            # Runs that exist but can no longer be read are said to be unreadable, not "no results".
            with self.assertRaisesRegex(router.SkillRunRouteError, 'export_runs_not_readable'):
                router.export_skill_runs(conn, **export)

            # A published version that takes its own input remains runnable
            # after the historical fixed version's file changes.
            new_version = skill_service.create_skill_version(conn, skill_id, dict(version_label='standalone-v1',
                runtime_mode='default', clinical_intent='整理本次输入。', logic_notes='整理本次输入。',
                authoring_meta={}), caller_is_admin=True, caller_user_id=self.user)
            skill_service.publish_version(conn, skill_id, new_version, '离线回退验收', user_id=self.user, is_admin=True)
            opened = document.files.open_material(conn, file_id=self.file_id, user_id=self.user)
            opened.path.write_bytes(b'replaced')
            with self.assertRaises(HTTPException) as rejected:
                rollback_skill_version(skill_id, RollbackSkillRequest(target_version=version_id),
                                       conn=conn, current_user=self.actor)
            self.assertEqual(rejected.exception.status_code, 409)
            self.assertIn('这版固定使用的主资料已变更或无法读取', rejected.exception.detail)
            active = conn.execute('SELECT skill_version_id FROM skill_versions WHERE skill_id=%s AND is_published=1',
                                  (skill_id,)).fetchall()
            self.assertEqual([row['skill_version_id'] for row in active], [new_version])

    def test_section_submission_requires_every_heading_and_protects_sealed_text(self):
        shape = dict(kind='sections', sections=[dict(key='first', title='前段'), dict(key='second', title='后段')])

        async def run(complete):
            def respond(messages, tools, **kwargs):
                response = self.receipts(messages, tools, **kwargs)
                call = response['tool_calls'][0]['function']
                if rows := json.loads(call['arguments']).get('rows'):
                    paragraphs = [dict(sentences=[dict(text=row['cells']['value'], citations=row['citations'])])
                                  for row in rows]
                    call['arguments'] = json.dumps(dict(sections=[
                        dict(key='first', paragraphs=paragraphs),
                        dict(key='second', paragraphs=paragraphs[:1] if complete else []),
                    ]))
                return response

            root, draft = self.build_draft(conn, 'per_run', shape=shape)
            with patch.object(tasks, '_call_llm_with_tools', side_effect=respond):
                response, run_id = await workspace.start_attempt(conn, root_id=root, actor=self.actor,
                    request_key=str(uuid4()), expected_workspace_revision=draft['workspace']['workspace_revision'],
                    purpose='initial')
                async for _ in response.body_iterator:
                    pass
            return run_id

        with self.connection() as conn:
            incomplete = asyncio.run(run(False))
            preview = _project_saved_version_preview(conn, incomplete, user_id=self.user, is_admin=True)
            self.assertEqual(preview['result_completion']['state'], 'incomplete')
            self.assertEqual(preview['result_view']['sections'][1]['text'], '待人工核对。')
            self.assertFalse(document.assess_review(conn, preview['skill_id'], preview['skill_version_id'], incomplete))
            complete = asyncio.run(run(True))
            old = result_views.run_view(conn, complete, user_id=self.user, role='admin')
            self.assertFalse(old['editable'])
            self.assertEqual(len(old['sections'][0]['sources']), 2)
            with self.assertRaises(HTTPException) as rejected:
                run_api.edit_result_view_endpoint(complete, run_api.ResultEditRequest(path='sections.first',
                    value='替换正文', expected_revision=0, request_id=str(uuid4())), conn=conn, current_user=self.actor)
            self.assertEqual((rejected.exception.status_code, rejected.exception.detail), (409, 'result_not_editable'))
            self.assertEqual(result_views.run_view(conn, complete, user_id=self.user, role='admin')['sections'],
                             old['sections'])

    def test_editing_first_description_reidentifies_and_can_confirm_input_again(self):
        with self.connection() as conn:
            root, draft = self.build_draft(conn, 'fixed')
            renamed = AuthoringFormInput.model_validate({**draft['form'], 'name': '新的能力名称'})
            draft = workspace.update_workspace(conn, root_id=root, user_id=self.user, is_admin=True,
                expected_workspace_revision=draft['workspace']['workspace_revision'], form=renamed)
            self.assertEqual(draft['workspace']['adapter_view']['policy'], 'fixed')
            text = '每次给一份资料。读完整份，按小标题整理。'
            form = AuthoringFormInput(name='整篇资料整理', authoring_entry=AuthoringEntry(original_text=text))
            saved = workspace.update_workspace(conn, root_id=root, user_id=self.user, is_admin=True,
                expected_workspace_revision=draft['workspace']['workspace_revision'], form=form)['workspace']
            self.assertIsNone(saved['adapter_key'])
            self.assertIsNone(saved['shape'])
            suggestion = dict(processing='material', name=form.name, multi_step=False, sections={'purpose': text},
                task_intent={'kind': 'writing'},
                material_input=dict(source='per_run', granularity='whole', granularity_quote='读完整份'))
            with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=suggestion) as identify:
                identified = actions.execute_action(conn, root_id=root, action='identify', request_id=str(uuid4()),
                    expected_workspace_revision=saved['workspace_revision'], base=None, payload={},
                    user_id=self.user, is_admin=True)['draft']['workspace']
            self.assertEqual(identify.call_args.kwargs['text'], text)
            self.assertEqual(identified['adapter_key'], document.KEY)
            self.assertEqual(identified['materials']['primary']['material_id'], self.file_id)
            confirmed = actions.execute_action(conn, root_id=root, action='confirm_document_input', request_id=str(uuid4()),
                expected_workspace_revision=identified['workspace_revision'], base=None, payload={'policy': 'per_run'},
                user_id=self.user, is_admin=True)['draft']['workspace']
            self.assertEqual(confirmed['adapter_view']['policy'], 'per_run')

    def test_v1_four_rows_without_a_quote_for_the_author_declared_not_found(self):
        shape = dict(kind='row', fields=[dict(key=key, label=key, type='cited_text')
                                         for key in ('item', 'literal', 'location')])
        self.file_id = self.asset('synthetic-v1.txt', '第一项原值。\n\n第三项原值。\n\n第四项原值。'.encode())
        text = '每次给一份资料。读完整份，整理原文。原文确实未标时写“未标注”，有缺口写清位置。'

        def respond(messages, tools, **kwargs):
            response = self.receipts(messages, tools, **kwargs)
            call = response['tool_calls'][0]['function']
            if call['name'] == 'submit_file_result':
                rows = json.loads(call['arguments'])['rows']
                positive = [dict(cells=dict(item=f'项目 {i}', literal=row['cells']['value'], location='正文段'),
                                 citations=row['citations']) for i, row in enumerate(rows, 1)]
                positive.insert(1, dict(cells=dict(item='缺项', literal='未标注', location='未找到明确标注'),
                                        citations=[]))
                self.assertEqual([len(row['citations']) for row in positive], [1, 0, 1, 1])
                call['arguments'] = json.dumps({'rows': positive})
            return response

        async def launch():
            response, run_id = await workspace.start_attempt(conn, root_id=root, actor=self.actor,
                request_key=str(uuid4()), expected_workspace_revision=draft['workspace']['workspace_revision'],
                purpose='initial')
            async for _ in response.body_iterator:
                pass
            return run_id

        with self.connection() as conn, patch.object(tasks, '_call_llm_with_tools', side_effect=respond):
            root, draft = self.build_draft(conn, 'per_run', text=text, shape=shape)
            run_id = asyncio.run(launch())
            preview = _project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=True)
            self.assertEqual(preview['result_completion']['state'], 'complete')
            rows = preview['result_view']['table_rows']
            self.assertEqual([len(row['sources']) for row in rows], [1, 0, 1, 1])
            self.assertEqual(rows[1]['values']['literal'], '未标注')
            self.assertIn('已读完全部可核原文（3/3）', rows[1]['coverage_note'])
            self.assertEqual(preview['output_object']['units'][1]['evidence_status'], 'not_found')
            self.assertTrue(document.assess_review(conn, preview['skill_id'], preview['skill_version_id'], run_id))

    def test_real_docx_gap_leaves_the_verified_rows_publishable(self):
        from docx import Document
        from docx.oxml import OxmlElement

        buffer = BytesIO()
        source = Document()
        source.add_paragraph('第一条原文。')
        source.add_paragraph().add_run()._element.append(OxmlElement('w:drawing'))
        source.add_paragraph('第三条原文。')
        source.save(buffer)
        self.file_id = self.asset('mixed.docx', buffer.getvalue())
        text = '每次给一份资料。读完整份，整理原文。原文确实未标时写“未标注”，有缺口写清位置。'

        def respond(messages, tools, **kwargs):
            self.assertTrue(any(message['role'] == 'tool' for message in messages))
            response = self.receipts(messages, tools, **kwargs)
            call = response['tool_calls'][0]['function']
            arguments = json.loads(call['arguments'])
            arguments['rows'].append(dict(cells={'value': '未标注'}, citations=[]))
            call['arguments'] = json.dumps(arguments, ensure_ascii=False)
            return response

        async def launch(conn, root, draft):
            response, run_id = await workspace.start_attempt(conn, root_id=root, actor=self.actor,
                request_key=str(uuid4()), expected_workspace_revision=draft['workspace']['workspace_revision'],
                purpose='initial')
            async for _ in response.body_iterator:
                pass
            return run_id

        with self.connection() as conn, patch.object(tasks, '_call_llm_with_tools', side_effect=respond):
            root, draft = self.build_draft(conn, 'per_run', text=text)
            run_id = asyncio.run(launch(conn, root, draft))
            preview = _project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=True)
            view = preview['result_view']
            self.assertEqual((view['state'], preview['result_completion']['state']), ('done', 'complete'))
            self.assertEqual([row['state'] for row in view['table_rows']], ['done', 'done', 'manual_required'])
            self.assertIn('待人工核对', view['table_rows'][-1]['coverage_note'])
            self.assertIn('原文第 2 处', ' '.join(view['reasons']))
            self.assertNotIn('暂不能用于发布', ' '.join(view['reasons']))
            self.assertTrue(document.assess_review(conn, preview['skill_id'], preview['skill_version_id'], run_id))
            download = run_api.export_result_view_endpoint(run_id, conn=conn, current_user=self.actor)
            book = load_workbook(download.path, read_only=True)
            self.addCleanup(book.close)
            self.assertIn('待人工核对', str(list(book.active.values)))

    def test_host_sends_many_windows_in_first_submission_request(self):
        self.file_id = self.asset('longer.txt', '\n\n'.join(f'第 {i} 段原文。' for i in range(52)).encode())
        calls = []

        def respond(messages, tools, **kwargs):
            self.assertTrue(kwargs['force_tool'])
            tool, = [tool['function']['name'] for tool in tools]
            calls.append(tool)
            args = {'cursor': 'untrusted position', 'file_id': 'untrusted file'}
            if tool == 'submit_file_result':
                tool_inputs = [json.loads(message['content']) for message in messages if message['role'] == 'tool']
                windows = [window for packet in tool_inputs for window in packet['windows']]
                self.assertEqual([window['ordinal'] for window in windows], list(range(1, 53)))
                item = windows[-1]
                args = dict(rows=[dict(cells={'value': item['text']}, citations=[dict(source_ref=item['source_ref'],
                    start=item['start'], end=item['end'], quote=item['text'])])])
            return dict(content='', tool_calls=[dict(id=f'offline-{len(calls)}', type='function',
                function=dict(name=tool, arguments=json.dumps(args, ensure_ascii=False)))])

        async def launch(conn, draft, root):
            response, run_id = await workspace.start_attempt(conn, root_id=root, actor=self.actor,
                request_key=str(uuid4()), expected_workspace_revision=draft['workspace']['workspace_revision'], purpose='initial')
            async for _ in response.body_iterator:
                pass
            return run_id

        with self.connection() as conn, patch.object(tasks, '_call_llm_with_tools', side_effect=respond):
            root, draft = self.build_draft(conn, 'per_run')
            run_id = asyncio.run(launch(conn, draft, root))
            preview = _project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=True)
            self.assertEqual(preview['result_completion']['state'], 'complete')
        self.assertEqual(calls, ['submit_file_result'])

    def test_same_file_revision_swap_and_exact_publication_rollback(self):
        from app.services.authoring_form_service import get_form

        async def launch(purpose, *, base=None):
            kwargs = {'base_version_id': base['version_id'], 'base_run_id': base['run_id']} if base else {}
            response, run_id = await workspace.start_attempt(conn, root_id=root, actor=self.actor,
                request_key=str(uuid4()), expected_workspace_revision=saved()['workspace_revision'],
                purpose=purpose, **kwargs)
            async for _ in response.body_iterator:
                pass
            return run_id

        def saved():
            return get_form(conn, form_draft_id=root, user_id=self.user, is_admin=True)['workspace']

        def update(**payload):
            return workspace.update_workspace(conn, root_id=root, user_id=self.user, is_admin=True,
                expected_workspace_revision=saved()['workspace_revision'], **payload)

        def publish(run_id, skill_id, version_id):
            update(review_run_id=run_id)
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
            reviewed = identity.review_readiness(conn, version)
            skill_service.publish_version(conn, skill_id, version_id, '隔离验收', user_id=self.user, is_admin=True,
                                          workspace_review_run_id=run_id,
                                          workspace_review_digest=reviewed['review_digest'])
            conn.commit()

        with self.connection() as conn, patch.object(tasks, '_call_llm_with_tools', side_effect=self.receipts):
            root, _ = self.build_draft(conn, 'per_run')
            first_id = asyncio.run(launch('initial'))
            first = saved()['current']
            preview = _project_saved_version_preview(conn, first_id, user_id=self.user, is_admin=True)
            skill_id = preview['skill_id']
            publish(first_id, skill_id, first['version_id'])
            marks = [dict(run_id=first_id, unit_id=unit['unit_id'], unit_digest=unit['unit_digest'],
                          mark_id=str(uuid4()), text='调整要求') for unit in document.project_preview(first_id, preview)]
            update(feedback_run_id=first_id, marks=marks)
            edits = [dict(mark_id=mark['mark_id'], before=before, after=after)
                     for mark, (before, after) in zip(marks, [('每次给一份资料。', '每次给一份资料并保留段落。'),
                                                            ('整理原文。', '逐字整理原文。')])]
            update(feedback_run_id=first_id, choices=[dict(mark_id=item['mark_id'], choice='self',
                  before=item['before'], self_text=item['after']) for item in edits])
            second_id = asyncio.run(launch('revision', base=first))
            second = saved()['current']
            self.assertEqual(second['run_id'], second_id)
            self.assertNotEqual(first['version_id'], second['version_id'])
            second_row = bindings.saved_row(conn, second_id)
            self.assertEqual(second_row['skill_id'], skill_id)
            self.assertEqual(loads_json(second_row['options_json'], {})[bindings.KEY]['private']['manifest']['file_id'], self.file_id)

            swap = self.asset('swap.txt', '换材原文。'.encode())
            update(materials={'primary': dict(adapter_key=document.KEY, material_id=swap, material_revision='current')})
            swap_id = asyncio.run(launch('material', base=second))
            swap_row = bindings.saved_row(conn, swap_id)
            self.assertEqual(swap_row['skill_version_id'], second['version_id'])
            self.assertEqual(loads_json(swap_row['options_json'], {})[bindings.KEY]['private']['manifest']['file_id'], swap)
            publish(second_id, skill_id, second['version_id'])
            skill_service.rollback_skill(conn, skill_id, first['version_id'], user_id=self.user, is_admin=True)
            active = conn.execute('SELECT skill_version_id FROM skill_versions WHERE skill_id=%s AND is_published=1',
                                  (skill_id,)).fetchall()
            self.assertEqual([row['skill_version_id'] for row in active], [first['version_id']])
