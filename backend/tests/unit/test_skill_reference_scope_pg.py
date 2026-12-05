"""Reference membership lifecycle against real isolated PG, without models."""
from tests.support import test_env  # noqa: F401

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from threading import Barrier, Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_service as forms, skill_reference_scope_service as scopes
from app.services import skill_service as skills
from app.services.skill_run_service import stream_skill_run
from tests.unit import test_authoring_form_compile_pg as harness


class LegacyReferenceScopeTests(unittest.TestCase):
    def test_legacy_resolution_needs_no_run_snapshot_or_database_context(self):
        conn = object()
        requested = {'doc_ids': ['legacy-doc']}
        for context in ({}, {'run_id': 'run', 'version': {'runtime_mode': 'default'}},
                        {'run_id': 'run', 'version': {'runtime_mode': 'deep_agent', 'execution_protocol': 'tool_runtime_v1'}}):
            with self.subTest(context=context), patch.object(scopes, 'trial_doc_ids') as trial, \
                    patch('app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids',
                          return_value=['legacy-doc']) as bound:
                self.assertEqual(scopes.resolve_run_doc_ids(conn, skill_id='skill', user_id='user',
                    is_admin=False, kb_scope=requested, **context), ['legacy-doc'])
                trial.assert_not_called()
                bound.assert_called_once_with(conn, skill_id='skill', user_id='user',
                    is_admin=False, kb_scope=requested)


class ReferenceScopePGTests(unittest.TestCase):
    setUpClass = classmethod(harness.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(harness.FormCompilePGTests.tearDownClass.__func__)
    connection = harness.FormCompilePGTests.connection
    setUp = harness.FormCompilePGTests.setUp
    create = harness.FormCompilePGTests.create
    prepare = harness.FormCompilePGTests.prepare
    generate = harness.FormCompilePGTests.generate
    asset = harness.FormCompilePGTests.asset
    row = harness.FormCompilePGTests.row
    client = harness.pg.PatientRecordApiTests.client
    upload = harness.pg.PatientRecordApiTests.upload
    encounter = harness.pg.PatientRecordApiTests.encounter

    def document(self, title):
        fid = self.asset(title + '.md', (title + '合成原文').encode())
        doc = str(uuid4())
        with self.connection() as conn:
            conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
                owner_user_id,index_status,is_searchable,created_at,upload_status,parse_status)
                VALUES(%s,%s,%s,'guideline','library_upload',%s,'success',true,'test','success','success')''',
                (doc, fid, title, self.user))
        return fid, doc

    def publish(self, result, conn=None):
        if conn is not None:
            return skills.publish_version(conn, result['skill_id'], result['version_id'], None, user_id=self.user, is_admin=True)
        with self.connection() as conn:
            return self.publish(result, conn)

    def released(self):
        a, da = self.document('正式A')
        b, db = self.document('候选B')
        draft = self.create(basis_file_ids=[a])
        result = self.generate(draft, self.prepare(draft))
        self.publish(result)
        return result, a, da, b, db

    def reopen(self, result):
        with self.connection() as conn:
            draft = forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=str(uuid4()), user_id=self.user, is_admin=True)
        # The fixture's single-file drafts are workflow children (independent ones are
        # retired); a revision fork stays on that still-editable path.
        with self.connection() as conn:
            # Old flows are stored data only now (Batch 2); the pending context keeps the child editable.
            from tests.unit.legacy_workflow_fixture import insert_legacy_workflow
            insert_legacy_workflow(conn, owner=self.user, contexts={'review': dict(
                state='pending', child_form_draft_id=draft['form_draft_id'])})
            return forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, is_admin=True)

    def revise(self, result, ids):
        draft = self.reopen(result)
        form = AuthoringFormInput(**draft['form'])
        form.basis_file_ids = ids
        with self.connection() as conn:
            draft = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=form, user_id=self.user, is_admin=True)
        return draft, self.generate(draft, self.prepare(draft))

    def live(self, result):
        with self.connection() as conn:
            version = conn.execute('SELECT skill_version_id FROM skill_versions WHERE skill_id=%s AND is_published=1',
                (result['skill_id'],)).fetchone()
            return version['skill_version_id'], forms.bound_basis_file_ids(conn, result['skill_id'])

    def forget_reference_record(self, result, *, keep_candidate=False):
        with self.connection() as conn:
            value = scopes.meta(self.row(result))
            value.pop('published_reference_basis', None)
            if not keep_candidate:
                value.pop('reference_basis', None)
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                (json.dumps(value), result['version_id']))

    def trial(self, result, *, user=None, options=None):
        with self.connection() as conn:
            skill = conn.execute('SELECT * FROM skills WHERE skill_id=%s', (result['skill_id'],)).fetchone()
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],)).fetchone()
            run, _ = asyncio.run(stream_skill_run(conn, skill, version, user_id=user or self.user, is_admin=False,
                inputs={'input':'合成材料'}, run_purpose='studio_eval', runtime_options=options))
            return conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run,)).fetchone()

    def test_workspace_expectation_limit_and_readback_are_per_run(self):
        from app.services.authoring_examples_service import workspace_expectations

        first, second = (str(uuid4()) for _ in range(2))
        scope = dict(skill_id=str(uuid4()), root_id=str(uuid4()), user_id=self.user,
                     material={'material_id': str(uuid4())})

        def entry(run_id, mark):
            return dict(run_id=run_id, mark_id=mark, scope='same-item')

        older = {f'old-{n}': entry(first, f'old-{n}') for n in range(30)}
        newer = {'new-0': entry(second, 'new-0')}
        with self.connection() as conn:
            workspace_expectations(conn, **scope, run_id=first, update=older)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'examples_full'):
                workspace_expectations(conn, **scope, run_id=first, update={'extra': entry(first, 'extra')})
            workspace_expectations(conn, **scope, run_id=second, update=newer)
            self.assertEqual(workspace_expectations(conn, **scope, run_id=first), older)
            self.assertEqual(workspace_expectations(conn, **scope, run_id=second), newer)
            rows = conn.execute('SELECT source_run_id, expected_json FROM authoring_examples WHERE skill_id=%s',
                                (scope['skill_id'],)).fetchall()
            self.assertEqual({row['source_run_id']: row['expected_json']['items'] for row in rows},
                             {first: older, second: newer})

    def test_workspace_failed_reference_revision_and_late_success_keep_original_review(self):
        from fastapi import HTTPException
        from app.services import authoring_workspace_service as ws
        from app.services import capability_library_service as library
        from app.services import patient_record_publish_service as gate
        from tests.unit.test_publish_patient_record_trial import TrialGatePG
        a, doc_a = self.document('资料甲')
        b, doc_b = self.document('资料乙')
        adapter = ws.ADAPTERS['record-writing']
        material = dict(adapter_key='record-writing', material_id=str(uuid4()), material_revision=str(uuid4()),
                        source_revision=str(uuid4()))
        original = ' \n报告写这一节。\n '
        form = AuthoringFormInput(processing='encounter', name='合成报告', basis_file_ids=[a],
                                  authoring_entry={'original_text': original, 'route': 'encounter'})
        incomplete_runs = set()

        def read_preview(conn, attempt, **kwargs):
            row = conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (attempt['run_id'],)).fetchone()
            if not row:
                return None
            completion = dict(state='incomplete', parts=[dict(title='第一节', state='incomplete')]) if (
                attempt['run_id'] in incomplete_runs) else dict(state='complete')
            return dict(status=row['status'], result_completion=completion)

        def proof(conn, skill_id, version_id, run_id, **kwargs):
            if not run_id:
                raise ValueError('encounter_trial_run_required')
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                                   (skill_id, version_id)).fetchone()
            return version, dict(skill_id=skill_id, skill_version_id=version_id, run_id=run_id)

        def save_run(conn, attempt, status):
            conn.execute("""INSERT INTO general_runs (run_id,skill_id,skill_version_id,user_id,engine_profile,
                run_purpose,status,created_at,input_text) VALUES (%s,%s,%s,%s,'general_flexible','studio_eval',%s,now(),'合成材料')""",
                (attempt['run_id'], attempt['skill_id'], attempt['version_id'], self.user, status))
            TrialGatePG.remote_fixture(self, conn, attempt['run_id'])

        with self.connection() as conn, patch.object(adapter, 'resolve_material', side_effect=lambda _, m, **__: m), \
             patch.object(ws, '_preview', side_effect=read_preview), patch.object(gate, 'trial_proof', side_effect=proof), \
             patch('app.services.reference_readiness_service.unavailable', return_value=None), \
             patch('app.services.library_access_service.resolve_readable_doc_ids',
                   side_effect=lambda *_, requested_doc_ids, **__: requested_doc_ids):
            root = ws.create_workspace(conn, create_request_id=str(uuid4()), adapter_key='record-writing',
                form=form, user_id=self.user, is_admin=True)['form_draft_id']
            actor = dict(root_id=root, user_id=self.user, is_admin=True)
            read = lambda: forms.get_form(conn, form_draft_id=root, user_id=self.user, is_admin=True)['workspace']
            ws.update_workspace(conn, **actor, expected_workspace_revision=0, materials={'primary': material},
                shape={'sections': [dict(title='第一节', source_quotes=['报告写这一节。'])]})
            key1 = str(uuid4())
            first = ws.reserve_attempt(conn, **actor, request_key=key1,
                                       expected_workspace_revision=1, purpose='initial')
            v1 = ws._prepare_version(conn, root, key1, first, user_id=self.user, is_admin=True)
            source = forms._owned(conn, v1['source_draft_id'], self.user)
            save_run(conn, v1, 'success')
            state = read()
            first_target = dict(version_id=v1['version_id'], run_id=v1['run_id'])
            self.assertEqual(state['current'], first_target)
            self.assertTrue(state['review_eligible'])
            ws.update_workspace(conn, **actor, expected_workspace_revision=state['workspace_revision'], review_run_id=v1['run_id'])
            state = read()
            self.assertEqual(state['review_target'], first_target)
            other = dict(material, material_id=str(uuid4()), material_revision=str(uuid4()), source_revision=str(uuid4()))
            state = ws.update_workspace(conn, **actor, expected_workspace_revision=state['workspace_revision'],
                materials={'primary': material, 'secondary': other})['workspace']
            for purpose, expected_material, complete in [('secondary', other, True), ('repeat', material, False)]:
                follow = ws.reserve_attempt(conn, **actor, request_key=str(uuid4()), purpose=purpose,
                    base_version_id=v1['version_id'], base_run_id=v1['run_id'],
                    expected_workspace_revision=state['workspace_revision'])
                self.assertEqual(follow['material'], expected_material)
                self.assertEqual(follow['version_id'], v1['version_id'])
                self.assertNotEqual(follow['run_id'], v1['run_id'])
                if complete:
                    save_run(conn, follow, 'success')
                else:
                    save_run(conn, follow, 'running')
                    state = read()
                    self.assertEqual(state['attempts'][0]['status'], 'running')
                    state = ws.update_workspace(conn, **actor, expected_workspace_revision=state['workspace_revision'],
                                                review_run_id=v1['run_id'])['workspace']
                    self.assertEqual(state['review_target'], first_target)
                    incomplete_runs.add(follow['run_id'])
                    conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (follow['run_id'],))
                state = read()
                self.assertEqual(state['current'], first_target)
                if complete:
                    self.assertEqual(state['review_target'], first_target)
                else:
                    self.assertEqual({key: state['review_target'][key] for key in first_target}, first_target)
                    self.assertEqual(state['review_target']['status'], 'needs_update')
                    self.assertIn('第一节', state['review_target']['message'])
                    self.assertIn('请补跑', state['review_target']['message'])
                self.assertEqual(bool(state['attempts'][0].get('review_eligible')), complete)
            repair = ws.reserve_attempt(conn, **actor, request_key=str(uuid4()), purpose='repeat',
                base_version_id=v1['version_id'], base_run_id=v1['run_id'],
                expected_workspace_revision=state['workspace_revision'])
            save_run(conn, repair, 'success')
            state = read()
            self.assertEqual(state['review_target']['status'], 'needs_update')
            self.assertIn('请重新提交凭证', state['review_target']['message'])
            state = ws.update_workspace(conn, **actor, expected_workspace_revision=state['workspace_revision'],
                                        review_run_id=v1['run_id'])['workspace']
            self.assertEqual(state['review_target'], first_target)
            mark_ids = [str(uuid4()), str(uuid4())]
            for identity in mark_ids:
                ws.update_workspace(conn, **actor, expected_workspace_revision=state['workspace_revision'],
                    feedback_run_id=v1['run_id'], marks=[dict(mark_id=identity, run_id=v1['run_id'], unit_id=None,
                        unit_digest=state['views'][v1['run_id']]['result_digest'], text='合成意见')])
                state = read()
            ws.update_workspace(conn, **actor, expected_workspace_revision=state['workspace_revision'],
                feedback_run_id=v1['run_id'], reference_delta={'add_file_ids': [b], 'remove_file_ids': [a]},
                choices=[dict(mark_id=mark_ids[0], choice='self', before='报告写这一节。', self_text='逐点写这一节。'), dict(mark_id=mark_ids[1], choice='skip')])
            state = read()
            key2 = str(uuid4())
            revision = dict(**actor, request_key=key2, expected_workspace_revision=state['workspace_revision'],
                            purpose='revision', base_version_id=v1['version_id'], base_run_id=v1['run_id'])
            second = ws.reserve_attempt(conn, **revision)
            self.assertEqual(second['material'], material)
            self.assertEqual(ws.reserve_attempt(conn, **revision), second)
            v2 = ws._prepare_version(conn, root, key2, second, user_id=self.user, is_admin=True)
            self.assertEqual(v2['skill_id'], v1['skill_id'])
            self.assertNotEqual(v2['version_id'], v1['version_id'])
            self.assertNotEqual(v2['source_draft_id'], v1['source_draft_id'])
            revised = self.row(v2)
            self.assertEqual(revised['logic_notes'], original.replace('报告写这一节。', '逐点写这一节。'))
            self.assertEqual(json.loads(revised['skill_config_json'])['writing_section_requirements'], {'section_1': '逐点写这一节。'})
            save_run(conn, v2, 'failed')
            self.assertEqual(read()['current'], first_target)
            self.assertEqual([m['doc_id'] for m in scopes.candidate(self.row(v2))['members']], [doc_b])
            self.assertEqual(forms.bound_basis_file_ids(conn, v1['skill_id']), [a])
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_source_read_only'):
                forms.archive_form(conn, form_draft_id=v1['source_draft_id'],
                                   expected_revision=source['revision'], user_id=self.user)
            unchanged = forms._owned(conn, v1['source_draft_id'], self.user)
            self.assertEqual((unchanged['revision'], unchanged['form_json']),
                             (source['revision'], source['form_json']))
            basis = scopes.candidate(self.row(v1))
            scopes.validate_source(conn, basis)
            self.assertEqual(scopes.freeze(conn, skill_id=v1['skill_id'], version=self.row(v1),
                user_id=self.user, is_admin=True, run_purpose='studio_eval', options={}, run_id='offline-replay'),
                ([doc_a], [doc_a]))
            state = read()
            ws.update_workspace(conn, **actor, expected_workspace_revision=state['workspace_revision'],
                feedback_run_id=v1['run_id'], reference_delta={'add_file_ids': [], 'remove_file_ids': []})
            conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (v2['run_id'],))
            self.assertEqual(read()['current'], first_target)
            self.assertEqual([item['run_id'] for item in gate.pending_encounter_trials(conn)
                              if item['skill_id'] == v1['skill_id']], [v1['run_id']])
            self.assertFalse(gate.encounter_trial_readiness(conn, skill_id=v2['skill_id'], version_id=v2['version_id'],
                version=self.row(v2), role='admin', run_id=v2['run_id'])['can_approve'])
            with self.assertRaisesRegex(ValueError, 'workspace_review_target_changed'):
                gate.approve_encounter_trial(conn, skill_id=v2['skill_id'], version_id=v2['version_id'],
                                            run_id=v2['run_id'], user_id=self.user)
            gate.approve_encounter_trial(conn, skill_id=v1['skill_id'], version_id=v1['version_id'],
                                        run_id=v1['run_id'], user_id=self.user)
            conn.commit()
            self.assertIsNone(gate.encounter_publish_readiness(conn, v1['skill_id'], v1['version_id'], self.row(v1)))
            subject = {'user_id': self.user, 'role': 'admin'}
            default = library.get_capability_editor(conn, skill_id=v1['skill_id'], version_id=None, subject=subject)
            explicit = library.get_capability_editor(conn, skill_id=v1['skill_id'], version_id=v2['version_id'], subject=subject)
            self.assertTrue(default['editor_url'].endswith(f'draft_id={root}'))
            self.assertTrue(explicit['editor_url'].endswith(f"version_id={v2['version_id']}"))
            with patch.object(ws, '_preview', side_effect=HTTPException(404)):
                withdrawn = read()
                self.assertEqual(withdrawn['feedback'][v1['run_id']], {'unavailable': True})
                self.assertNotIn(v1['run_id'], withdrawn['views'])

    def test_workspace_rollback_requires_admin_and_committed_history(self):
        from fastapi import HTTPException
        from app.api.v1 import skills as api
        from app.schemas.auth import CurrentUser
        from app.services import patient_record_publish_service as approval

        initial, reference, _, _, _ = self.released()
        _, current = self.revise(initial, [reference])
        self.publish(current)
        _, draft = self.revise(current, [reference])
        member = CurrentUser(self.user, 'member', 'fixture', 'fixture')
        admin = CurrentUser('admin-fixture', 'admin', 'fixture', 'fixture')
        root = str(uuid4())
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.user,))
            for version in (initial, current, draft):
                state = scopes.meta(self.row(version))
                state.setdefault('form_source', {})['workspace_root_id'] = root
                if version is draft:
                    state[approval.APPROVAL_KEY] = {'approved_by': admin.user_id, 'approver_role': 'admin'}
                    # An inherited published basis is still insufficient for a new version.
                    state['published_reference_basis'] = scopes.published_basis(self.row(current))
                conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                             (json.dumps(state), version['version_id']))
        for target, actor, status, code in (
            (initial, member, 403, 'workspace_rollback_admin_required'),
            (draft, admin, 409, 'workspace_rollback_requires_publication'),
        ):
            with self.subTest(code=code), self.connection() as conn, self.assertRaises(HTTPException) as rejected:
                api.rollback_skill_version(initial['skill_id'], api.RollbackSkillRequest(target_version=target['version_id']),
                                           conn=conn, current_user=actor)
            self.assertEqual((rejected.exception.status_code, rejected.exception.detail), (status, code))
            self.assertEqual(self.live(initial), (current['version_id'], [reference]))
        with self.connection() as conn:
            api.rollback_skill_version(initial['skill_id'], api.RollbackSkillRequest(target_version=initial['version_id']),
                                       conn=conn, current_user=admin)
        self.assertEqual(self.live(initial), (initial['version_id'], [reference]))

    def test_workspace_interrupted_launch_and_live_revocation_across_read_exits(self):
        from app.api.v1 import general_authoring, skill_runs, skill_test
        from app.schemas.auth import CurrentUser
        from app.services import authoring_workspace_service as workspace
        from app.services import skill_run_service as runner
        from types import SimpleNamespace
        from tests.unit.test_patient_record_p2m1_pg import PatientRecordM1PGTests

        self.owner = self.user
        self.other = str(uuid4())
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.user,))
        encounter, record = PatientRecordM1PGTests.readable(self, for_run=True)
        material = dict(adapter_key='record-writing', material_id=encounter, material_revision=record)
        file_id, _ = self.document('合成依据')
        form = AuthoringFormInput(processing='encounter', name='合成写作',
            authoring_entry={'original_text': '写一节。', 'route': 'encounter'}, basis_file_ids=[file_id])
        actor = CurrentUser(self.user, 'member', 'fixture', 'fixture')
        owned = dict(user_id=self.user, is_admin=False)
        self.enterContext(patch('app.services.patient_record_models.resolve_skill_run_model',
                                return_value=SimpleNamespace(model_name='offline-fixture')))
        with self.connection() as conn:
            doc = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key='record-writing',
                                             form=form, **owned)
            root = doc['form_draft_id']
            state = workspace.update_workspace(conn, root_id=root, expected_workspace_revision=0,
                materials={'primary': material}, shape={'sections': [dict(title='一节', source_quotes=['写一节。'])]},
                **owned)['workspace']
            cancelled_key = str(uuid4())
            before_cancel = dict(request_key=cancelled_key,
                expected_workspace_revision=state['workspace_revision'], purpose='initial')
            unstarted = workspace.reserve_attempt(conn, root_id=root, **before_cancel, **owned)
            state = workspace.update_workspace(conn, root_id=root,
                expected_workspace_revision=state['workspace_revision'] + 1, cancel_reserved_key=cancelled_key,
                **owned)['workspace']
            self.assertEqual(state['attempts'][0]['status'], 'cancelled')
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_attempt_superseded'):
                asyncio.run(workspace.start_attempt(conn, root_id=root, actor=actor, **before_cancel))
            self.assertFalse(conn.execute('SELECT 1 FROM general_runs WHERE run_id=%s', (unstarted['run_id'],)).fetchone())
        request = dict(request_key=str(uuid4()), expected_workspace_revision=state['workspace_revision'], purpose='initial')
        execute = runner.execute

        def interrupt_at_insert(conn, sql, params=()):
            if 'INSERT INTO general_runs' in sql:
                raise RuntimeError('before run insert')
            return execute(conn, sql, params)

        with self.connection() as conn, patch.object(runner, 'execute', side_effect=interrupt_at_insert):
            with self.assertRaisesRegex(RuntimeError, 'before run insert'):
                asyncio.run(workspace.start_attempt(conn, root_id=root, actor=actor, **request))
            conn.rollback()
        with self.connection() as conn:
            state = forms.get_form(conn, form_draft_id=root, **owned)['workspace']
            reservation = state['attempts'][0]
            self.assertEqual(reservation['status'], 'pending')
            self.assertTrue(reservation['reserved'])
            self.assertEqual(reservation['request_key'], request['request_key'])
            self.assertFalse(conn.execute('SELECT 1 FROM general_runs WHERE run_id=%s', (reservation['run_id'],)).fetchone())
            response, run_id = asyncio.run(workspace.start_attempt(conn, root_id=root, actor=actor, **request))
            self.assertIsNotNone(response)  # Do not consume the stream. Only the real launch transaction runs.
            self.assertEqual(run_id, reservation['run_id'])
            self.assertEqual(asyncio.run(workspace.start_attempt(conn, root_id=root, actor=actor, **request)), (None, run_id))
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE skill_id=%s',
                (reservation['skill_id'],)).fetchone()['n'], 1)
            shape = dict(kind='sections', sections=[dict(key='section_1', title='一节', cited=True)])
            result = dict(shape=shape, state='done', sections={'section_1': '合成正文摘句'})
            conn.execute("UPDATE general_runs SET status='success', output_object_json='{}', author_result_json=%s WHERE run_id=%s",
                         (json.dumps(result), run_id))
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM llm_call_audit WHERE run_id=%s',
                                         (run_id,)).fetchone()['n'], 0)
            row = forms._owned(conn, root, self.user)
            raw = row['assist_json']
            raw['workspace'].setdefault('feedback', {})[run_id] = dict(
                marks=[dict(mark_id='mark', run_id=run_id, unit_id='section_1:0', unit_digest='stale', text='合成标记')],
                changes=[dict(mark_id='mark', evidence='合成诊断摘句')])
            conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s', (Jsonb(raw), root))
        client = self.client()
        for api in (general_authoring, skill_test, skill_runs):
            client.app.include_router(api.router, prefix='/api/v1')
        base = f'/api/v1/general-authoring/forms/{root}'
        preview = f'/api/v1/skill-editor/previews/{run_id}'
        result = f'/api/v1/skill-runs/{run_id}/result-view'
        with client, patch.object(skill_test, 'get_settings', return_value=replace(self.settings, feature_skill_studio=True)):
            allowed = client.get(base).json()['data']['workspace']
            self.assertEqual(allowed['views'][run_id]['units'][0]['text'], '合成正文摘句')
            for url in (preview, result):
                self.assertIn('合成正文摘句', client.get(url).text)
            for withdrawn in ('record', 'reference'):
                with self.subTest(withdrawn=withdrawn), self.connection() as conn:
                    if withdrawn == 'record':
                        conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, encounter))
                    else:
                        conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, file_id))
                    conn.commit()
                    denied = client.get(base).json()['data']['workspace']
                    self.assertNotIn(run_id, denied['views'])
                    self.assertEqual(denied['feedback'][run_id], {'unavailable': True})
                    if withdrawn == 'record':
                        self.assertEqual(denied['materials'], {})
                    else:
                        self.assertEqual(denied['materials']['primary']['material_id'], encounter)
                    # The old assistant's trial-rounds route retired with the old form (batch 3).
                    self.assertEqual(client.put(base + '/assist/trial-rounds', json={'rounds': []}).status_code, 404)
                    for url in (preview, result):
                        response = client.get(url)
                        self.assertIn(response.status_code, (403, 404))
                        self.assertNotIn('合成正文摘句', response.text)
                    if withdrawn == 'record':
                        conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.user, encounter))
                    else:
                        conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.user, file_id))
            with patch.object(workspace, 'get_settings',
                              return_value=replace(self.settings, feature_authoring_workspace_writes=False)):
                readback = client.get(base)
                self.assertEqual(readback.status_code, 200)
                self.assertFalse(readback.json()['data']['workspace']['writes_enabled'])
                for url in (preview, result):
                    self.assertIn('合成正文摘句', client.get(url).text)
                for method, url, payload in (
                    (client.post, '/api/v1/general-authoring/forms/workspaces',
                     dict(create_request_id=str(uuid4()), adapter_key='record-writing', form=form.model_dump(mode='json'))),
                    (client.put, base + '/workspace', dict(expected_workspace_revision=0)),
                    (client.post, base + '/workspace/runs', request),
                    (client.post, f"/api/v1/skill-editor/{reservation['skill_id']}/versions/{reservation['version_id']}/preview-stream",
                     dict(inputs={})),
                ):
                    response = method(url, json=payload)
                    self.assertEqual(response.status_code, 503)
                    self.assertEqual(response.json()['detail'], 'workspace_writes_disabled')
                legacy = client.post('/api/v1/general-authoring/forms', json={
                    'create_request_id': str(uuid4()), 'form': {'name': '旧表单'}})
                self.assertEqual(legacy.status_code, 200, legacy.text)

    def test_unavailable_references_launch_persist_and_remain_visible_after_completion(self):
        from app.services.skill_run_service import _update_run_success
        from app.services.check_result_completion import for_saved_run
        a, da = self.document('说明书A')
        b, db = self.document('说明书B')
        draft = self.create(basis_file_ids=[a,b])
        prepared = self.prepare(draft)
        self.assertTrue(any('激活原文切片' in n for n in prepared['notices']))
        result = self.generate(draft, prepared)
        launched = self.trial(result)
        frozen = json.loads(launched['skill_version_snapshot_json'])['_unavailable_references']
        self.assertEqual({r['doc_id'] for r in frozen}, {da,db})
        self.assertEqual(launched['status'], 'running')
        with self.connection() as conn:
            _update_run_success(launched['run_id'],dict(status='success',output='其他已核对的内容仍保留。'),conn=conn)
            saved = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (launched['run_id'],)).fetchone()
        self.assertEqual(saved['status'], 'success')
        self.assertIn('其他已核对的内容仍保留', saved['output'])
        completion = for_saved_run(saved)
        self.assertFalse(completion['can_claim_clear'])
        self.assertIn('待人工核对', completion['runtime_limits']['message'])
        self.assertIn('激活原文切片', completion['runtime_limits']['message'])
        self.assertEqual(json.loads(saved['skill_version_snapshot_json'])['_unavailable_references'],frozen)

    def test_c1_initial_reconciliation_and_reopen_preserves_removal_and_history(self):
        first, a, da, b, db = self.released()
        with self.connection() as conn:
            original = conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                (scopes.candidate(self.row(first))['source']['form_draft_id'],)).fetchone()['generation_json']
            from app.services.file_binding_service import create_file_binding
            create_file_binding(conn, skill_id=first['skill_id'], file_id=b, user_id=self.user, is_admin=True)
        draft = self.reopen(first)
        self.assertEqual(set(draft['form']['basis_file_ids']), {a, b})
        self.assertFalse(draft['reference_scope']['pending'])
        form = AuthoringFormInput(**draft['form']); form.basis_file_ids = [a]
        with self.connection() as conn:
            saved = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'], form=form, user_id=self.user)
        reopened = self.reopen(first)
        self.assertEqual(reopened['form_draft_id'], draft['form_draft_id'])
        self.assertEqual(reopened['form']['basis_file_ids'], [a])
        self.assertTrue(saved['reference_scope']['pending'])
        with self.connection() as conn:
            now = conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                (scopes.candidate(self.row(first))['source']['form_draft_id'],)).fetchone()['generation_json']
        self.assertEqual(original, now)

    def test_trial_uses_B_mount_names_scope_and_formal_freeze_stays_A(self):
        first, a, da, b, db = self.released()
        draft, second = self.revise(first, [b])
        self.assertEqual(self.live(first), (first['version_id'], [a]))
        run = self.trial(second)
        options = json.loads(run['options_json'])
        self.assertEqual(options['kb_scope']['doc_ids'], [db])
        mounted = json.loads(run['bound_files_snapshot_json'])
        self.assertEqual([f['file_id'] for f in mounted], [b])
        context = json.loads(run['file_role_context_snapshot'])['system']
        self.assertIn('候选B', context); self.assertNotIn('正式A', context)
        with self.connection() as conn:
            self.assertEqual(scopes.trial_doc_ids(conn, run_id=run['run_id'], user_id=self.user), [db])
            for purpose in ('production_review', 'batch_review', 'workflow_child'):
                opts = {}
                docs, override = scopes.freeze(conn, skill_id=first['skill_id'], version=self.row(first), user_id=self.user,
                    is_admin=True, run_purpose=purpose, options=opts, run_id=str(uuid4()))
                self.assertEqual(docs, [da]); self.assertIsNone(override)
            opts = {'run_purpose':'studio_eval', 'kb_scope':{'doc_ids':[db]}}
            docs, override = scopes.freeze(conn, skill_id=first['skill_id'], version=self.row(first), user_id=self.user,
                is_admin=True, run_purpose='production_review', options=opts, run_id=str(uuid4()), requested_scope={'doc_ids':[db]})
            self.assertEqual(docs, []); self.assertIsNone(override)
        self.assertEqual(self.live(first), (first['version_id'], [a]))

    def test_explicit_empty_trial_never_falls_back_to_A(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [])
        run = self.trial(second)
        self.assertEqual(json.loads(run['options_json'])['kb_scope']['doc_ids'], [])
        self.assertIsNone(run['bound_files_snapshot_json'])
        self.assertNotIn('正式A', run['file_role_context_snapshot'] or '')
        self.assertEqual(self.live(first), (first['version_id'], [a]))
        self.publish(second)
        self.assertEqual(self.live(first), (second['version_id'], []))

    def test_preserved_first_revision_uses_new_basis_without_touching_A(self):
        first, a, da, b, db = self.released()
        with self.connection() as conn:
            value = scopes.meta(self.row(first)); value.pop('form_source')
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                (json.dumps(value), first['version_id']))
        draft = self.reopen(first)
        self.assertTrue(draft['preserved_runtime']['reference_editable'])
        form = AuthoringFormInput(**draft['form']); form.basis_file_ids = [b]
        with self.connection() as conn:
            draft = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=form, user_id=self.user, is_admin=True)
        second = self.generate(draft, self.prepare(draft))
        self.assertEqual(self.live(first), (first['version_id'], [a]))
        self.assertEqual(json.loads(self.trial(second)['options_json'])['kb_scope']['doc_ids'], [db])

    def test_generation_after_a_concurrent_legacy_publication_only_stages_B(self):
        a,da=self.document('竞态A');b,db=self.document('竞态B')
        draft=self.create(basis_file_ids=[a]);first=self.generate(draft,self.prepare(draft))
        with self.connection() as conn:
            # Legacy candidate: unlike a new-protocol candidate it has no source
            # revision gate, so publication can land after a later prepare.
            value=scopes.meta(self.row(first));value.pop('reference_basis')
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',(json.dumps(value),first['version_id']))
            form=AuthoringFormInput(**draft['form']);form.basis_file_ids=[b]
            changed=forms.update_form(conn,form_draft_id=draft['form_draft_id'],expected_revision=draft['revision'],form=form,user_id=self.user)
        prepared=self.prepare(changed)
        from app.services import authoring_form_compile_service as compile
        from app.services import general_authoring_session_service as sessions
        with self.connection() as conn:
            catalog=sessions._brief_catalog(conn,user_id=self.user,is_admin=True)
        real_sync=compile.sync_basis_bindings
        def publish_after_prechecks(conn,**kwargs):
            self.publish(first)
            return real_sync(conn,**kwargs)
        # Isolate the binding race from the independent live resource-inventory
        # revision gate. Its rejection behavior remains covered by compile PG.
        with patch.object(sessions,'_brief_catalog',return_value=catalog), patch.object(compile,'sync_basis_bindings',side_effect=publish_after_prechecks):
            second=self.generate(changed,prepared)
        self.assertEqual(first['skill_id'],second['skill_id'])
        self.assertEqual(self.live(first),(first['version_id'],[a]))
        self.assertEqual([m['doc_id'] for m in scopes.candidate(self.row(second))['members']],[db])

    def test_c1_unmapped_and_inactive_references_remain_visible_samples_stay_separate(self):
        first, a, da, b, db = self.released()
        with self.connection() as conn:
            conn.execute('UPDATE kb_documents SET source_file_id=NULL WHERE doc_id=%s', (da,))
            from app.services.file_binding_service import create_file_binding
            create_file_binding(conn, skill_id=first['skill_id'], file_id=b, user_id=self.user, is_admin=True, binding_role='sample')
        draft = self.reopen(first)
        self.assertEqual(draft['form']['basis_file_ids'], [])
        self.assertEqual(draft['reference_scope']['current'], [dict(doc_id=da,file_id=None,status='无文件映射，不能编辑')])
        with self.assertRaisesRegex(ValueError, 'mapping_unavailable'):
            self.prepare(draft)
        with self.connection() as conn:
            conn.execute('UPDATE kb_documents SET source_file_id=%s WHERE doc_id=%s', (a, da))
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (a,))
            state = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, is_admin=True)
        self.assertIn('资料不可用',state['reference_scope']['current'][0]['status'])
        self.assertTrue(state['reference_scope']['baseline_changed'])

    def test_c1_inactive_or_inaccessible_reference_does_not_disappear(self):
        first, a, da, b, db = self.released()
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (a,))
        draft = self.reopen(first)
        self.assertEqual(draft['form']['basis_file_ids'],[a])
        self.assertIn('资料不可用',draft['reference_scope']['current'][0]['status'])

    def test_real_tool_builders_share_gateway_trial_scope_and_reader_receipts(self):
        from types import SimpleNamespace
        from app.services import document_retrieval_gateway as gateway
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.tool_runtime import read_skill_kb_section_tool as reader
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.document_version_scope_service import CanonicalDocumentScope, DocumentVersionScope
        from tests.support.document_source_qualification import mock_current_sources
        from tests.unit.test_tool_runtime_host_search_kb import _dispatch_ctx
        mock_current_sources(self)
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [b]); run = self.trial(second)
        raw = '候选B合成原文' * 1000
        def identities(conn, ids, **kwargs):
            return DocumentVersionScope(canonical_pairs=tuple((d,'parse') for d in ids),
                canonical_scopes=tuple(CanonicalDocumentScope(d,'parse','projection') for d in ids))
        seen = []
        def offline_search(conn, **kwargs):
            # Keep actual gateway authorization/ACL/run-snapshot resolution;
            # only projection hydration and the retrieval corpus are synthetic.
            scope = gateway.resolve_retrieval_scope(conn,kwargs['authorization_context'],kwargs['requested_scope'])
            seen.append([s.doc_id for s in scope.canonical_scopes])
            return SimpleNamespace(candidates=[dict(doc_id=s.doc_id,doc_title='候选B',chunk_id='b-chunk',
                parse_run_id='parse',projection_id='projection',text=raw,page_no=1) for s in scope.canonical_scopes],
                trace={},receipt={},limitations=[])
        with self.connection() as conn, patch.object(gateway,'resolve_document_version_scope',side_effect=identities), \
                patch.object(gateway,'_resolve_authoritative_display_metadata',return_value=()), \
                patch.object(gateway,'search',side_effect=offline_search), \
                patch.object(reader,'ordered_children',return_value=[dict(kb_chunk_id='b-chunk',source_unit_id='unit',
                    page_no=1,section_path_json=['正文'],source_ref_json={},ir_order=0)]), \
                patch.object(reader,'open_canonical_children',return_value=[dict(doc_id=db,chunk_id='b-chunk',
                    page_no=1,text=raw,parse_run_id='parse',projection_id='projection')]):
            version = self.row(second)
            dispatch = _dispatch_ctx(version,host_conn=conn)
            ctx = RunToolContext(run_id=run['run_id'],user_id=self.user,is_admin=True,kb_scope={'doc_ids':[db]})
            tools = runtime._build_tool_runtime_tool_set(run_ctx=ctx,dispatch_ctx=dispatch)
            result = tools.dispatch('search_skill_kb',{'query':'合成原文'}).payload
            self.assertTrue(result['ok'],result);self.assertEqual(seen,[[db]])
            first_page = tools.dispatch('read_skill_kb_section',{'document_name':'候选B','max_chars':4500}).payload
            self.assertTrue(first_page['ok'],first_page)
            self.assertTrue(first_page['results'][0]['source_ref'])
            rest = tools.dispatch('read_skill_kb_section',{'continuation':first_page['continuation']}).payload
            self.assertTrue(rest['ok'],rest)
            denied = tools.dispatch('read_skill_kb_section',{'document_name':'正式A'}).payload
            self.assertFalse(denied['ok'])
            scope = gateway.resolve_retrieval_scope(conn,gateway.AuthorizationContext(kind='skill_run',actor_user_id=self.user,
                persisted_run_id=run['run_id']),gateway.RequestedScope(requested_doc_ids=(da,db)))
            self.assertEqual([s.doc_id for s in scope.canonical_scopes],[db])
            self.assertEqual(scope.denied_requested_ids,(da,))
            directory = reader.build_read_skill_kb_section_tool(conn, receipt_minter=lambda hit:'ref',record_reader=object())
            execute = directory.build_executor(ctx,dispatch)
            self.assertEqual([i['document_id'] for i in execute({'source_kind':'reference','operation':'directory'}).payload['items']],[db])

    def test_publish_is_invisible_until_commit_and_rollback_restores_both(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [b])
        with self.connection() as writer:
            self.publish(second, writer)
            self.assertEqual(self.live(first), (first['version_id'], [a]))
            writer.commit()
        self.assertEqual(self.live(first), (second['version_id'], [b]))
        self.assertEqual(self.publish(second), [])  # Lost response retry.
        with self.connection() as conn:
            skills.rollback_skill(conn, first['skill_id'], first['version_id'], user_id=self.user, is_admin=True)
        self.assertEqual(self.live(first), (first['version_id'], [a]))

    def test_content_export_contains_only_the_current_published_reference_closure(self):
        from app.services.content_release_service import _resolve_general_release_closure
        first, a, da, b, db = self.released()
        with self.connection() as conn:
            conn.execute("UPDATE files SET visibility_scope='system' WHERE file_id=ANY(%s)",([a,b],))
            conn.execute("UPDATE kb_documents SET visibility_scope='system',kb_tier='system',availability_state='ready' WHERE doc_id=ANY(%s)",([da,db],))
        _, second = self.revise(first,[b])
        with self.connection() as conn:
            closure,_ = _resolve_general_release_closure(conn,dict(skill_id=first['skill_id'],skill_version_id=first['version_id']),exported_at='test')
            docs=[item.manifest['source_identity']['doc_id'] for item in closure if item.manifest['family']=='uploaded_knowledge']
            self.assertEqual(docs,[da])
        self.publish(second)
        with self.connection() as conn:
            closure,_ = _resolve_general_release_closure(conn,dict(skill_id=second['skill_id'],skill_version_id=second['version_id']),exported_at='test')
            docs=[item.manifest['source_identity']['doc_id'] for item in closure if item.manifest['family']=='uploaded_knowledge']
            self.assertEqual(docs,[db])

    def test_publish_failures_leave_A_and_V1(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [b])
        for target, values in (
            ('app.services.skill_normalizer.publish_gate.validate_skill_publish', {'side_effect':ValueError('gate failure')}),
            ('app.services.skill_snapshot_service.create_version_snapshot', {'side_effect':ValueError('snapshot failure')}),
            ('app.services.skill_service._run_deep_agent_preflight', {'return_value':('failed','preflight failure')}),
            ('app.services.kb_service.bind_existing_doc', {'side_effect':ValueError('binding failure')}),
        ):
            with self.subTest(target=target), patch(target, **values):
                with self.assertRaises(ValueError), self.connection() as conn:
                    self.publish(second, conn)
            self.assertEqual(self.live(first), (first['version_id'], [a]))
        # A kept/imported runtime may carry a different authoring schema; the
        # new reference contract still makes preflight a blocking gate.
        with self.connection() as conn:
            value=scopes.meta(self.row(second));value['schema_version']='foreign_apply_v1'
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',(json.dumps(value),second['version_id']))
        with patch('app.services.skill_service._run_deep_agent_preflight',return_value=('failed','preflight failure')):
            with self.assertRaisesRegex(ValueError,'preflight failed'), self.connection() as conn:
                self.publish(second,conn)
        self.assertEqual(self.live(first),(first['version_id'],[a]))

    def test_legacy_versions_without_switch_roll_back_without_touching_bindings(self):
        first, a, da, b, db = self.released()
        self.forget_reference_record(first)
        _, second = self.revise(first, [a])
        self.publish(second)
        self.forget_reference_record(second)
        with self.connection() as conn:
            before = conn.execute('SELECT * FROM skill_kb_bindings WHERE skill_id=%s', (first['skill_id'],)).fetchall()
            skills.rollback_skill(conn, first['skill_id'], first['version_id'], user_id=self.user, is_admin=True)
            after = conn.execute('SELECT * FROM skill_kb_bindings WHERE skill_id=%s', (first['skill_id'],)).fetchall()
            self.assertEqual(after, before)
        self.assertEqual(self.live(first), (first['version_id'], [a]))

    def test_legacy_target_uses_unchanged_successor_publication_baseline(self):
        first, a, da, b, db = self.released()
        self.forget_reference_record(first)
        _, second = self.revise(first, [a])
        self.forget_reference_record(second)
        self.publish(second)
        self.assertEqual(scopes.published_basis(self.row(second))['baseline']['version_id'], first['version_id'])
        with self.connection() as conn:
            skills.rollback_skill(conn, first['skill_id'], first['version_id'], user_id=self.user, is_admin=True)
        self.assertEqual(self.live(first), (first['version_id'], [a]))

    def test_legacy_target_after_reference_switch_is_refused_with_reason(self):
        first, a, da, b, db = self.released()
        self.forget_reference_record(first)
        _, second = self.revise(first, [b])
        self.publish(second)
        reason = '该版本发布后资料已变更，且该版本没有资料记录，无法安全回滚资料'
        with self.assertRaisesRegex(ValueError, '^' + reason + '$'), self.connection() as conn:
            skills.rollback_skill(conn, first['skill_id'], first['version_id'], user_id=self.user, is_admin=True)
        self.assertEqual(self.live(first), (second['version_id'], [b]))

    def test_legacy_target_detects_later_switch_across_a_legacy_publication(self):
        first, a, da, b, db = self.released()
        self.forget_reference_record(first)
        _, second = self.revise(first, [a])
        self.publish(second)
        self.forget_reference_record(second)
        _, third = self.revise(second, [b])
        self.publish(third)
        with self.assertRaisesRegex(ValueError, '该版本发布后资料已变更'), self.connection() as conn:
            skills.rollback_skill(conn, first['skill_id'], first['version_id'], user_id=self.user, is_admin=True)
        self.assertEqual(self.live(first), (third['version_id'], [b]))

    def test_reference_switch_before_legacy_target_does_not_block_rollback(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [b])
        self.publish(second)
        _, third = self.revise(second, [b])
        self.publish(third)
        self.forget_reference_record(third)
        _, fourth = self.revise(third, [b])
        self.publish(fourth)
        with self.connection() as conn:
            skills.rollback_skill(conn, third['skill_id'], third['version_id'], user_id=self.user, is_admin=True)
        self.assertEqual(self.live(third), (third['version_id'], [b]))

    def test_missing_publication_order_falls_back_to_target_candidate_hash(self):
        first, a, da, b, db = self.released()
        self.forget_reference_record(first, keep_candidate=True)
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET snapshot_path=NULL WHERE skill_version_id=%s', (first['version_id'],))
            skills.rollback_skill(conn, first['skill_id'], first['version_id'], user_id=self.user, is_admin=True)
        self.assertEqual(self.live(first), (first['version_id'], [a]))
        with self.connection() as conn:
            binding = conn.execute('SELECT binding_id FROM skill_kb_bindings WHERE skill_id=%s', (first['skill_id'],)).fetchone()
            conn.execute('UPDATE skill_kb_bindings SET priority=42 WHERE binding_id=%s', (binding['binding_id'],))
        with self.assertRaisesRegex(ValueError, '该版本发布后资料已变更'), self.connection() as conn:
            skills.rollback_skill(conn, first['skill_id'], first['version_id'], user_id=self.user, is_admin=True)

    def test_plain_publications_record_scope_for_every_runtime_without_candidate(self):
        for processing in ('material', 'table', 'encounter'):
            for with_reference in (False, True):
                with self.subTest(processing=processing, with_reference=with_reference):
                    a, da = self.document('普通发布资料')
                    draft = self.create(processing, basis_file_ids=[a] if with_reference else [])
                    result = self.generate(draft, self.prepare(draft))
                    self.forget_reference_record(result)
                    with self.connection() as conn:
                        before = scopes.current(conn, result['skill_id'])
                    # Record approval is a separate gate; no real-model proof
                    # is manufactured for this reference-snapshot regression.
                    with patch('app.services.patient_record_publish_service.encounter_publish_readiness', return_value=None), \
                            patch.object(scopes, 'validate_source', side_effect=AssertionError('ordinary publication is record-only')), \
                            patch.object(scopes, 'replace_bindings', side_effect=AssertionError('ordinary publication must keep bindings')):
                        self.publish(result)
                    row = self.row(result)
                    self.assertIsNone(scopes.candidate(row))
                    saved = scopes.published_basis(row)
                    self.assertEqual(saved['members'], before)
                    self.assertEqual(saved['hash'], scopes.scope_hash(before))
                    with self.connection() as conn:
                        options = {}
                        _, override = scopes.freeze(conn, skill_id=result['skill_id'], version=row, user_id=self.user,
                            is_admin=True, run_purpose='studio_eval', options=options, run_id=str(uuid4()))
                        self.assertIsNone(override)
                        self.assertNotIn(scopes.RUN_KEY, options)

    def test_plain_publication_snapshot_restores_bindings_without_candidate(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [a])
        self.forget_reference_record(second)
        self.publish(second)
        _, third = self.revise(second, [b])
        self.publish(third)
        self.assertIsNone(scopes.candidate(self.row(second)))
        with self.connection() as conn:
            skills.rollback_skill(conn, second['skill_id'], second['version_id'], user_id=self.user, is_admin=True)
        self.assertEqual(self.live(second), (second['version_id'], [a]))

    def test_published_trial_uses_snapshot_after_source_draft_edit(self):
        first, a, da, b, db = self.released()
        basis = scopes.candidate(self.row(first))
        with self.connection() as conn:
            draft = forms.get_form(conn, form_draft_id=basis['source']['form_draft_id'], user_id=self.user)
            form = AuthoringFormInput(**draft['form']); form.basis_file_ids = [b]; form.notes = '发布后继续编辑'
            forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=form, user_id=self.user, is_admin=True)
            with self.assertRaisesRegex(ValueError, 'reference_source_changed_regenerate_required'):
                scopes.validate_source(conn, basis)
        with patch.object(scopes, 'validate_source', side_effect=AssertionError('published trial must use snapshot')):
            run = self.trial(first)
        self.assertEqual(json.loads(run['options_json'])['kb_scope']['doc_ids'], [da])
        with self.connection() as conn:
            self.assertEqual(scopes.trial_doc_ids(conn, run_id=run['run_id'], user_id=self.user), [da])
        self.assertEqual(self.live(first), (first['version_id'], [a]))

    def test_retry_reuses_only_a_matching_immutable_reference_snapshot(self):
        from app.services.skill_snapshot_service import _version_snapshot_dir
        first, a, da, b, db = self.released();_,second=self.revise(first,[b])
        with patch('app.services.skill_service._run_deep_agent_preflight',return_value=('failed','injected')):
            with self.assertRaises(ValueError),self.connection() as conn:self.publish(second,conn)
        self.assertEqual(self.live(first),(first['version_id'],[a]))
        # Retry adopts the same verified bytes and restores DB snapshot pointers.
        self.publish(second);self.assertTrue(self.row(second)['snapshot_digest'])
        with self.connection() as conn:skills.rollback_skill(conn,first['skill_id'],first['version_id'],user_id=self.user,is_admin=True)
        _,third=self.revise(first,[b])
        with patch('app.services.skill_service._run_deep_agent_preflight',return_value=('failed','injected')):
            with self.assertRaises(ValueError),self.connection() as conn:self.publish(third,conn)
        path=_version_snapshot_dir(third['skill_id'],third['version_id'])/'source'/'authoring_meta.json'
        path.write_text('{}')
        with self.assertRaises(ValueError),self.connection() as conn:self.publish(third,conn)
        self.assertEqual(self.live(first),(first['version_id'],[a]))

    def test_source_edit_and_direct_binding_change_conflict_at_publish(self):
        first, a, da, b, db = self.released()
        draft, second = self.revise(first, [b])
        with self.connection() as conn:
            form = AuthoringFormInput(**draft['form']); form.notes = '继续编辑'
            forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'], form=form, user_id=self.user)
        with self.assertRaisesRegex(ValueError, 'reference_source_changed'), self.connection() as conn:
            self.publish(second, conn)
        # An independent edit gets its own baseline and conflicts with direct binding management.
        _, third = self.revise(first, [b])
        with self.connection() as conn:
            from app.services.kb_service import update_binding
            binding = conn.execute('SELECT * FROM skill_kb_bindings WHERE skill_id=%s', (first['skill_id'],)).fetchone()
            update_binding(conn, first['skill_id'], binding['binding_id'], priority=42)
        with self.assertRaisesRegex(ValueError, 'reference_published_baseline_changed'), self.connection() as conn:
            self.publish(third, conn)
        self.assertEqual(self.live(first), (first['version_id'], [a]))

    def test_forged_descriptor_foreign_run_and_revoked_document_fail_closed(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [b])
        run = self.trial(second)
        with self.assertRaisesRegex(ValueError,'entry_unsupported'), self.connection() as conn:
            scopes.freeze(conn,skill_id=second['skill_id'],version=self.row(second),user_id=self.user,is_admin=True,
                run_purpose='studio_eval',options={},run_id=str(uuid4()),candidate_trial=False)
        for value in ({scopes.RUN_KEY: {}}, {'nested':{'reference_basis':{}}}):
            with self.assertRaisesRegex(ValueError, 'host_owned'):
                self.trial(second, options=value)
        with self.assertRaisesRegex(ValueError, 'identity_mismatch'), self.connection() as conn:
            scopes.trial_doc_ids(conn, run_id=run['run_id'], user_id='other')
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (b,))
        unavailable_run = self.trial(second)
        gaps = json.loads(unavailable_run['skill_version_snapshot_json'])['_unavailable_references']
        self.assertEqual(gaps[0]['reason_code'], 'reference_access_denied')
        from app.services.library_access_service import resolve_readable_doc_ids
        with self.connection() as conn:
            self.assertNotIn(db, resolve_readable_doc_ids(conn, user_id=self.user, requested_doc_ids=[db]))
        warnings = self.publish(second)
        self.assertTrue(any('不可用' in w and '待人工核对' in w for w in warnings))
        self.assertEqual(self.live(first), (second['version_id'], [b]))

    def test_live_signature_or_ambiguous_mapping_requires_regeneration(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [b])
        with self.connection() as conn:
            row = conn.execute('SELECT stored_path FROM files WHERE file_id=%s', (b,)).fetchone()
        path = Path(row['stored_path']); original = path.read_bytes(); path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'content_changed'): self.trial(second)
        path.write_bytes(original)
        with self.connection() as conn:
            conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,index_status,is_searchable,
                upload_status,parse_status,created_at) VALUES(%s,%s,'ambiguous','guideline','success',true,'success','success','test')''', (str(uuid4()), b))
        with self.assertRaisesRegex(ValueError, 'mapping_ambiguous'): self.trial(second)

    def test_published_workflow_dependency_still_blocks_removal_and_rollback(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [b])
        with patch('app.services.general_workflow_v2_service.published_workflow_v2_doc_usage',
                return_value=[dict(skill_version_id='fixed-workflow')]):
            with self.assertRaisesRegex(ValueError, 'binding_in_use'), self.connection() as conn:
                self.publish(second, conn)
        self.assertEqual(self.live(first), (first['version_id'], [a]))

    def test_launch_shared_lock_blocks_publication_without_holding_it_during_execution(self):
        first, a, da, b, db = self.released()
        _, second = self.revise(first, [b])
        started = Event()
        def publish_other():
            started.set()
            self.publish(second)
        with self.connection() as reader, ThreadPoolExecutor(max_workers=1) as executor:
            opts = {}
            docs, _ = scopes.freeze(reader, skill_id=first['skill_id'], version=self.row(first), user_id=self.user,
                is_admin=True, run_purpose='production_review', options=opts, run_id=str(uuid4()))
            future = executor.submit(publish_other)
            self.assertTrue(started.wait(2))
            with self.connection() as observer:
                observer.execute("SET statement_timeout='2s'")
                blocked = observer.execute("SELECT count(*) AS n FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE '%%FROM skills%%'").fetchone()['n']
            # The state visible to a new reader is still the complete old pair.
            self.assertEqual(docs, [da]); self.assertEqual(self.live(first), (first['version_id'], [a]))
            reader.commit()
            future.result(timeout=10)
        self.assertEqual(self.live(first), (second['version_id'], [b]))

    def test_two_candidates_publishing_the_same_baseline_have_one_winner(self):
        from app.core.database_pg import skill_versions
        first, a, da, b, db = self.released()
        draft, second = self.revise(first,[b])
        third = dict(skill_id=first['skill_id'],version_id=str(uuid4()))
        form_id = str(uuid4())
        with self.connection() as conn:
            conn.execute('''INSERT INTO authoring_form_drafts(form_draft_id,owner_user_id,create_request_id,schema_version,form_json,revision)
                SELECT %s,owner_user_id,%s,schema_version,form_json,revision FROM authoring_form_drafts WHERE form_draft_id=%s''',
                (form_id,str(uuid4()),draft['form_draft_id']))
            value = scopes.meta(self.row(second))
            value['reference_basis']['source']['form_draft_id'] = form_id
            value['form_source']['form_draft_id'] = form_id
            columns=[c.name for c in skill_versions.columns if c.name not in ('skill_version_id','authoring_meta_json')]
            conn.execute(f'''INSERT INTO skill_versions(skill_version_id,authoring_meta_json,{','.join(columns)})
                SELECT %s,%s,{','.join(columns)} FROM skill_versions WHERE skill_version_id=%s''',
                (third['version_id'],json.dumps(value),second['version_id']))
        barrier=Barrier(2)
        def attempt(result):
            barrier.wait(timeout=5)
            try: self.publish(result);return 'published'
            except ValueError as exc: return str(exc)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures=[executor.submit(attempt,result) for result in (second,third)]
            outcomes=[f.result(timeout=15) for f in futures]
        self.assertEqual(outcomes.count('published'),1,outcomes)
        self.assertIn('reference_published_baseline_changed',outcomes)
        self.assertEqual(self.live(first)[1],[b])

    def test_direct_binding_writer_serializes_with_publication_and_forces_conflict(self):
        from app.services.kb_service import update_binding
        first, a, da, b, db = self.released()
        _, second = self.revise(first,[b])
        started=Event()
        def attempt():
            started.set()
            self.publish(second)
        with self.connection() as writer, ThreadPoolExecutor(max_workers=1) as executor:
            binding=writer.execute('SELECT binding_id FROM skill_kb_bindings WHERE skill_id=%s',(first['skill_id'],)).fetchone()
            update_binding(writer,first['skill_id'],binding['binding_id'],priority=21)
            future=executor.submit(attempt)
            self.assertTrue(started.wait(2));self.assertFalse(future.done())
            writer.commit()
            with self.assertRaisesRegex(ValueError,'reference_published_baseline_changed'):
                future.result(timeout=10)
        self.assertEqual(self.live(first),(first['version_id'],[a]))

    def test_candidate_normalizes_file_duplicates_and_member_order(self):
        first, a, da, b, db = self.released()
        original=scopes.candidate(self.row(first))
        with self.connection() as conn:
            value=scopes.build_candidate(conn,skill_id=first['skill_id'],file_ids=[a,a],source=original['source'],user_id=self.user,is_admin=True)
            self.assertEqual(value['hash'],original['hash'])
            other=scopes.member(conn,db)
        self.assertEqual(scopes.scope_hash([*original['members'],other]),scopes.scope_hash([other,*original['members']]))
        self.assertEqual(self.live(first),(first['version_id'],[a]))
