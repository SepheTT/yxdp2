"""S2 startup and exact-routing contracts. Private PG schema and fake transports only."""
from tests.support import test_env  # noqa: F401
import asyncio
import json
import uuid
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from app.services import general_task_service as tasks, skill_run_service as streams
from app.services import patient_record_models as models, patient_record_skill_input as inputs
from tests.unit import test_patient_record_api as fixture, test_patient_record_p2m1_pg as m1


class EncounterInputPGContracts(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection
    client = fixture.PatientRecordApiTests.client
    upload = fixture.PatientRecordApiTests.upload
    encounter = fixture.PatientRecordApiTests.encounter
    def readable(self):
        return m1.PatientRecordM1PGTests.readable(self, for_run=True)

    def setUp(self):
        fixture.PatientRecordApiTests.setUp(self)
        self.eid, self.vid = self.readable()
        self.sid, self.svid = str(uuid.uuid4()), str(uuid.uuid4())
        with self.connection() as conn:
            for user in (self.owner, self.other):
                conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                    VALUES(%s,%s,'test-only','member','fixture','fixture')""", (user, user))
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
                applicable_review_type,execution_profile,skill_scope,status,owner_user_id,visibility_scope,created_at,updated_at)
                VALUES(%s,'fixture',%s,'general','general','general_flexible','general','published',%s,'system','fixture','fixture')""",
                (self.sid, self.sid, self.owner))
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,runtime_mode,
                runtime_adapter,execution_protocol,runtime_status,is_published,input_schema_json,created_at)
                VALUES(%s,%s,'v1','deep_agent','deep_agent','tool_runtime_v1','ready',1,%s,'fixture')""",
                (self.svid, self.sid, json.dumps({'fields': [{'key': 'record', 'type': 'encounter', 'required': True},
                                                          {'key': 'focus', 'type': 'text'}]})))
            self.skill = conn.execute('SELECT * FROM skills WHERE skill_id=%s', (self.sid,)).fetchone()
            self.version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.svid,)).fetchone()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(tasks, '_ensure_skill_runs_create_accept'))
        self.stack.enter_context(patch.object(tasks, 'resolve_runtime_policy', return_value={
            'can_run': True, 'skill': self.skill, 'version': self.version}))
        self.stack.enter_context(patch.object(tasks, '_build_file_role_context', return_value={}))
        self.stack.enter_context(patch('app.services.general_agent_runtime_service.resolve_bound_files', return_value=[]))
        self.stack.enter_context(patch('app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids', return_value=[]))
        self.submit = self.stack.enter_context(patch.object(tasks, '_EXECUTOR'))
        self.stack.enter_context(patch.object(models, 'resolve_skill_run_model', return_value=MagicMock(
            model_name='qwen3.8-27b', task_name=models.SKILL_RUN_TASK, capability='chat')))

    def raw(self):
        return {'record': {'encounter_id': self.eid, 'version_id': self.vid}, 'focus': '关注用药'}

    def test_entry_prerequisites_read_saved_facts_without_starting_a_run(self):
        from app.services import patient_record_run_context as context
        with self.connection() as conn, patch.object(context.facts, 'facts_enabled', return_value=False):
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            self.assertIsNone(context.version_prerequisite(self.version, conn=conn,
                record_version_ids=[self.vid], user_id=self.owner))
            conn.execute('UPDATE encounter_versions SET current_fact_generation_id=NULL WHERE version_id=%s', (self.vid,))
            blocked = context.version_prerequisite(self.version, conn=conn,
                record_version_ids=[self.vid], user_id=self.owner)
            self.assertEqual(blocked['code'], 'PATIENT_RECORD_FACTS_PAUSED')
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)

    def launch(self, conn, stream, raw=None, user=None, version=None, files=None, case_id=None):
        raw = self.raw() if raw is None else raw
        user = user or self.owner
        version = self.version if version is None else version
        if stream:
            return asyncio.run(streams.stream_skill_run(conn, self.skill, version, user_id=user,
                is_admin=False, inputs=raw, input_files=files))[0]
        with patch.object(tasks, 'resolve_runtime_policy', return_value={
                'can_run': True, 'skill': self.skill, 'version': version}):
            return tasks.create_general_task(conn, {'skill_id': self.sid, 'general_input': raw,
                'input_files': files or [], 'case_id': case_id}, user_id=user)['run_id']

    def test_unpublished_facts_reject_single_trial_and_batch_child_without_dispatch(self):
        from app.services import encounter_skill_run_launch as launch
        from app.services.patient_record_publish_service import version_fingerprint
        parent_id = str(uuid.uuid4())
        with self.connection() as conn:
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at)
                VALUES(%s,%s,%s,%s,'fixture','success','fixture')""", (parent_id,self.sid,self.svid,self.owner))
        for entry in ('single', 'trial', 'batch_child'):
            with self.subTest(entry=entry), self.connection() as conn:
                conn.execute('UPDATE encounter_versions SET current_fact_generation_id=NULL WHERE version_id=%s', (self.vid,))
                before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
                with patch.object(tasks, 'run_skill_sync') as stream_executor:
                    with self.assertRaises(HTTPException) as rejected:
                        if entry == 'batch_child':
                            with patch.object(launch, 'eligible_child', return_value=self.version):
                                launch.create_child(conn, skill_id=self.sid, version_id=self.svid, inputs=self.raw(),
                                    user_id=self.owner, parent_run_id=parent_id, content_hash=version_fingerprint(self.version))
                        else:
                            self.launch(conn, entry == 'trial')
                    self.assertEqual(rejected.exception.status_code, 409)
                    self.assertEqual(rejected.exception.detail['code'], 'PATIENT_RECORD_FACTS_NOT_READY')
                    stream_executor.assert_not_called()
                self.submit.submit.assert_not_called()
                conn.commit()
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)

    def test_queued_and_streaming_persist_same_frozen_binding_without_prompt_ids(self):
        rows = []
        for stream in (False, True):
            with self.connection() as conn:
                run_id = self.launch(conn, stream)
                run = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                binding = conn.execute('SELECT * FROM encounter_run_bindings WHERE run_id=%s', (run_id,)).fetchone()
                snapshot = json.loads(binding['context_json'])
                self.assertEqual((binding['encounter_id'], binding['version_id']), (self.eid, self.vid))
                self.assertEqual(snapshot['user_id'], self.owner)
                self.assertTrue(snapshot['page_manifest'])
                self.assertNotIn(self.eid, run['input_text']); self.assertNotIn(self.vid, run['input_text'])
                self.assertEqual(json.loads(run['inputs_json'])['general_input']['record'], self.raw()['record'])
                rows.append((run['input_text'], {k: v for k, v in snapshot.items() if k != 'general_run_id'}))
                with patch.object(tasks, '_build_system_prompt', return_value='fixture'), patch(
                        'app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent', return_value={}) as agent:
                    tasks._execute_deep_agent(run_id, self.version, run['input_text'], None, conn=conn,
                        run_user_id=self.owner, model_override='wrong-model')
                self.assertEqual(agent.call_args.kwargs['run_tool_context'].encounter_context, snapshot)
                self.assertEqual(agent.call_args.kwargs['llm_config']['model'], 'qwen3.8-27b')
        self.assertEqual(rows[0], rows[1])
        self.submit.submit.assert_called_once()

    def test_queued_and_streaming_freeze_text_size_from_the_bound_parse(self):
        for stream in (False, True):
            with self.subTest(stream=stream), self.connection() as conn:
                run_id = self.launch(conn, stream)
                row = conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',
                                   (run_id,)).fetchone()
                frozen = json.loads(row['skill_version_snapshot_json'])['_runtime_limits']
                bound = conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',
                                     (run_id,)).fetchone()
                context = json.loads(bound['context_json'])
                size = conn.execute('SELECT sum(char_length(full_text)) AS n FROM document_content_units WHERE parse_run_id=%s',
                                    (context['parse_run_id'],)).fetchone()['n']
                self.assertEqual(frozen['record_text_chars'], size)
                self.assertEqual(frozen['record_text_version_id'], context['version_id'])
                self.assertEqual(frozen['record_text_parse_run_id'], context['parse_run_id'])
                if size is None:  # a parse without content units keeps the original cap
                    self.assertEqual((frozen['C'], frozen['record_text_chars_unavailable_reason']),
                                     (frozen['C_base'], 'bound_parse_content_units_unavailable'))
                else:
                    self.assertEqual(frozen['C'], min(1080000, max(frozen['C_base'], 4*size)))

    def test_insert_and_binding_failures_rollback_together_even_if_caller_commits(self):
        from app.services import patient_record_run_context as contexts
        for stream in (False, True):
            for failure in ('insert', 'after_binding'):
                with self.subTest(stream=stream, failure=failure), self.connection() as conn:
                    before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
                    bindings = conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n']
                    real = contexts.bind_run
                    def bind_then_fail(*args, **kwargs):
                        real(*args, **kwargs)
                        raise RuntimeError('after_binding')
                    target = ('app.services.skill_run_service.execute' if stream else
                              'app.services.general_task_service._insert_general_run')
                    with patch(target, side_effect=RuntimeError('insert')) if failure == 'insert' else patch.object(
                            contexts, 'bind_run', side_effect=bind_then_fail):
                        with self.assertRaises(RuntimeError): self.launch(conn, stream)
                    conn.commit()
                    self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)
                    self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n'], bindings)

    def test_a_busy_record_fails_the_streamed_start_instead_of_waiting_on_the_event_loop(self):
        # Another request holds the record row and its commit waits for the loop this start runs on.
        import time
        with self.connection() as holder, self.connection() as conn:
            holder.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE', (self.vid,))
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            conn.commit()
            started = time.monotonic()
            with self.assertRaises(ValueError) as caught:
                self.launch(conn, True)
            self.assertLess(time.monotonic() - started, 15)
            self.assertEqual(str(caught.exception), streams.RECORD_BUSY)
            conn.rollback()
            holder.rollback()
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)
            # Once the row is free the same start goes through.
            self.assertTrue(self.launch(conn, True))

    def test_invalid_and_unauthorized_resources_rejected_in_both_paths(self):
        invalid = [{}, {'record': {}}, {'record': {'encounter_id': self.eid}},
            {'record': {'version_id': self.vid}}, {'record': {'encounter_id': self.eid, 'version_id': self.vid, 'is_admin': True}},
            {'record': [self.raw()['record'], self.raw()['record']]},
            {**self.raw(), 'other': self.raw()['record']},
            {'record': {'encounter_id': 'forged', 'version_id': self.vid}},
            {'record': {'encounter_id': self.eid, 'version_id': 'forged'}}]
        other_eid, other_vid = self.readable()
        invalid.append({'record': {'encounter_id': self.eid, 'version_id': other_vid}})
        for stream in (False, True):
            for raw in invalid:
                with self.subTest(stream=stream, raw=raw), self.connection() as conn:
                    with self.assertRaises((ValueError, HTTPException)): self.launch(conn, stream, raw)
            with self.connection() as conn:
                with self.assertRaises(HTTPException): self.launch(conn, stream, user=self.other)
                with self.assertRaisesRegex(ValueError, 'MIXED_INPUT'): self.launch(conn, stream, files=['pdf'])
                undeclared = {**self.version, 'input_schema_json': '{}'}
                with self.assertRaisesRegex(ValueError, 'NOT_DECLARED'): self.launch(conn, stream, version=undeclared)
                multiple = {**self.version, 'input_schema_json': json.dumps({'fields': [
                    {'key': 'record', 'type': 'encounter'}, {'key': 'second', 'type': 'encounter'}]})}
                with self.assertRaisesRegex(ValueError, 'SINGLE_ENCOUNTER'): self.launch(conn, stream, version=multiple)
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s", (self.vid,))
        for stream in (False, True):
            with self.connection() as conn:
                with self.assertRaises(HTTPException) as raised: self.launch(conn, stream)
                self.assertEqual(raised.exception.detail, 'PATIENT_RECORD_VERSION_VOIDED')
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE skill_id=%s', (self.sid,)).fetchone()['n'], 0)

    def test_merge_resolution_and_current_actor_permissions(self):
        other_eid, other_vid = self.readable()
        with self.connection() as conn:
            conn.execute("""INSERT INTO encounter_merges(merge_id,source_encounter_id,target_encounter_id,confirmed_by,reason,source_revision,target_revision,confirmation_basis_json,created_at) VALUES(%s,%s,%s,%s,'fixture',1,1,'{}','fixture')""", (str(uuid.uuid4()), other_eid, self.eid, self.owner))
        for stream in (False, True):
            with self.connection() as conn:
                run = self.launch(conn, stream, {'record': {'encounter_id': self.eid, 'version_id': other_vid}})
                self.assertIsNotNone(run)
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.other,))
            self.launch(conn, False, user=self.other)
            conn.execute("UPDATE users SET is_active=false WHERE user_id=%s", (self.other,))
        with self.connection() as conn:
            with self.assertRaises(HTTPException): self.launch(conn, True, user=self.other)

    def test_missing_route_rejected_before_either_run_is_created(self):
        for stream in (False, True):
            with self.connection() as conn, patch.object(models, 'resolve_skill_run_model',
                    side_effect=ValueError('PATIENT_RECORD_SKILL_ROUTE_MISSING')):
                with self.assertRaisesRegex(ValueError, 'ROUTE_MISSING'): self.launch(conn, stream)
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE skill_id=%s', (self.sid,)).fetchone()['n'], 0)

    def test_non_patient_skill_preserves_text_without_binding_or_route_resolution(self):
        version = {**self.version, 'input_schema_json': '{"fields":[{"key":"query","type":"text"}]}',
                   'runtime_mode': 'default', 'execution_protocol': 'code_block_v1'}
        for stream in (False, True):
            with self.connection() as conn, patch.object(models, 'resolve_skill_run_model') as resolver:
                raw = '  普通文本  '
                run_id = self.launch(conn, stream, {'query': raw}, version=version)
                self.assertIsNone(conn.execute('SELECT * FROM encounter_run_bindings WHERE run_id=%s', (run_id,)).fetchone())
                text = conn.execute('SELECT input_text FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['input_text']
                self.assertEqual(text, 'query: ' + raw if stream else raw.strip())
                resolver.assert_not_called()


class EncounterDeclarationContracts(unittest.TestCase):
    def test_authoring_input_only_and_version_validation(self):
        from pydantic import ValidationError
        from app.schemas.general_authoring import AuthoringInputSchema, AuthoringOutputSchema
        from app.services.skill_service import create_skill_version
        declaration = {'key': 'record', 'label': '一次就诊', 'type': 'encounter', 'required': True}
        self.assertEqual(AuthoringInputSchema(fields=[declaration]).fields[0].type, 'encounter')
        with self.assertRaises(ValidationError):
            AuthoringOutputSchema(fields=[declaration], result_contract={'kind': 'text', 'description': 'fixture'})
        with self.assertRaisesRegex(ValueError, 'INPUT_ONLY'):
            create_skill_version(MagicMock(), 'skill', {'output_schema': {'fields': [declaration]}})
        with self.assertRaisesRegex(ValueError, 'SINGLE_ENCOUNTER'):
            create_skill_version(MagicMock(), 'skill', {'input_schema': {'fields': [declaration, {**declaration, 'key': 'two'}]}})

    def test_encounter_launch_contract_does_not_change_other_contracts(self):
        from app.services.launch_contract_service import validate_encounter_launch_contract
        base = {'runtime_mode': 'deep_agent', 'runtime_adapter': 'deep_agent', 'execution_protocol': 'tool_runtime_v1'}
        validate_encounter_launch_contract(base)
        for contract in ({'mode': 'job', 'result_surface': 'review_detail', 'runner_scope': 'case'},
                         {'mode': 'chat', 'result_surface': 'chat_thread', 'requires_upload': True}):
            with self.assertRaises(ValueError): validate_encounter_launch_contract({**base, 'launch_contract': contract})
        with self.assertRaises(ValueError): validate_encounter_launch_contract({**base, 'runtime_mode': 'default'})


class EncounterRouteSeedingPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection

    def test_exact_skill_route_seeded_only_in_test_schema_and_general_task_untouched(self):
        from app.services import llm_registry_service as registry
        with self.connection() as conn:
            provider, model_id = str(uuid.uuid4()), str(uuid.uuid4())
            conn.execute("""INSERT INTO llm_provider(provider_id,provider_name,display_name,api_base,api_key_cipher,api_key_kid)
                VALUES(%s,%s,'test-only','http://127.0.0.1:9999/v1','test-only','test-only')""", (provider, provider))
            conn.execute("""INSERT INTO llm_model_registry(model_id,provider_id,model_alias,model_name,display_name,capabilities,is_default_chat)
                VALUES(%s,%s,%s,%s,'fixture','["chat"]',true)""", (model_id, provider, model_id, 'qwen3.8-27b'))
            conn.execute("INSERT INTO llm_task_routing(task_name,model_id,description) VALUES('general_task',%s,'unchanged')", (model_id,))
            before = conn.execute("SELECT * FROM llm_task_routing WHERE task_name='general_task'").fetchone()
            models.ensure_patient_record_task_routes(conn)
            first = conn.execute('SELECT * FROM llm_task_routing WHERE task_name=%s', (models.SKILL_RUN_TASK,)).fetchone()
            models.ensure_patient_record_task_routes(conn)
            second = conn.execute('SELECT * FROM llm_task_routing WHERE task_name=%s', (models.SKILL_RUN_TASK,)).fetchone()
            self.assertEqual(first, second)
            self.assertEqual(first['model_id'], model_id)
            self.assertEqual(before, conn.execute("SELECT * FROM llm_task_routing WHERE task_name='general_task'").fetchone())
            with patch.object(registry, 'get_key_manager') as manager:
                manager.return_value.decrypt.return_value = 'test-only'
                self.assertEqual(models.resolve_skill_run_model(conn).model_name, 'qwen3.8-27b')
                conn.execute("UPDATE llm_model_registry SET model_name='deepseek-v4-flash' WHERE model_id=%s", (model_id,))
                self.assertEqual(models.resolve_skill_run_model(conn).model_name, 'deepseek-v4-flash')
                conn.execute('DELETE FROM llm_task_routing WHERE task_name=%s', (models.SKILL_RUN_TASK,))
                with self.assertRaisesRegex(ValueError, 'ROUTE_MISSING'): models.resolve_skill_run_model(conn)
