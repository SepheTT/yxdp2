"""Isolated PG checks for managed workflow approval and reservation."""
from tests.support import test_env  # noqa: F401

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from app.core.database import dumps_json, loads_json, utc_now_iso
from app.services import general_workflow_v2_service as v2, managed_workflow, runtime_limits, skill_service
from app.services import skill_reference_scope_service as references, skill_snapshot_service as snapshots
from app.services.general_authoring_service import _create_skill_record
from app.services.authoring_workspace_identity import allowed_review as REAL_ALLOWED_REVIEW
from app.services.workspace_material_binding import KEY, STEP_KEY, TRIAL_BUDGET_KEY
from tests.unit import test_authoring_form_compile_pg as fixture
from tests.unit.test_general_workflow_v2_service import edge, graph, node, output_node, ref, start_node
from tests.unit.test_workflow_v2_publish_proof import _proof


class ManagedWorkflowPG(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection

    def setUp(self):
        fixture.FormCompilePGTests.setUp(self)
        self.root = str(uuid4())
        self.enterContext(patch('app.services.authoring_workspace_identity.review_adapter',
                                return_value=SimpleNamespace(assess_review=lambda *_: True)))
        self.enterContext(patch('app.services.authoring_workspace_identity.allowed_review', return_value=(True, None)))
        self.enterContext(patch('app.services.authoring_workspace_identity.version_root',
                                return_value={'owner_user_id': self.user}))
        self.enterContext(patch.object(references, 'validate_source'))
        with self.connection() as conn:
            self.skill = _create_skill_record(conn, draft=dict(draft_id=self.root, display_name='测试流程'),
                                              user_id=self.user, skill_kind='workflow')

    def version(self, conn, *, declaration=None, external_child=False):
        step_source = dict(parent_skill_id=self.skill, root_id=self.root)
        child_id = _create_skill_record(conn, draft=dict(draft_id=str(uuid4()), display_name='内部步骤'),
                                        user_id=self.user, skill_kind='prompt')
        child_version = skill_service.create_skill_version(conn, child_id, dict(version_label='草稿',
            input_schema={'fields': [dict(key='text', label='内容', type='text', required=True)]}),
            caller_is_admin=True, _workspace_source=None if external_child else {'workflow_step_source': step_source})
        if external_child:
            conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (child_id,))
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (child_version,))
            snapshots.create_version_snapshot(conn, child_id, child_version)
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                         (dumps_json({'table_batch_entry': {'skill_version_id': str(uuid4())}}), child_version))
        raw = graph([start_node(), node('review', 'skill', dict(skill_id=child_id, skill_version_id=child_version,
            input_mapping={'text': ref('start', 'question')})), output_node(ref('review', 'text'))],
            [edge('start_review', 'start', 'review'), edge('review_output', 'review', 'out')])
        resolver = v2.DbDependencyResolver(conn, user_id=self.user, is_admin=False, skill_id=self.skill,
                                           workspace_root_id=self.root)
        status, issues, frozen = v2.validate_general_workflow_v2_definition(conn, workflow_definition=raw,
            user_id=self.user, freeze_dependencies=True, dependency_resolver=resolver)
        self.assertEqual(status, 'pass', issues)
        self.assertEqual(frozen['frozen_dependencies']['skills']['review']['published_at_freeze'], external_child)
        basis = dict(schema_version=references.SCHEMA, members=[], hash=references.scope_hash([]),
                     baseline=references.baseline(conn, self.skill), source={})
        version_id = skill_service.create_skill_version(conn, self.skill, dict(version_label=str(uuid4()),
            runtime_mode='workflow', workflow_definition=frozen, **v2.project_workflow_v2_io_schema(frozen)),
            caller_is_admin=True, _workspace_source={'form_source': {'workspace_root_id': self.root,
                                                                   'workspace_material': declaration},
                                                    'reference_basis': basis})
        version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
        return version, child_id, child_version

    def run_row(self, conn, version, scope='full', reused=None, *, attach_child=True, max_run=120000):
        run_id = str(uuid4())
        proof = _proof(loads_json(version['compiled_dsl_json'], {}), execution_scope=scope, reused=reused or [])
        options = {KEY: dict(run_id=run_id), TRIAL_BUDGET_KEY: {**runtime_limits.new_workspace_trial_budget(), 'max_run': max_run}}
        now = utc_now_iso()
        conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
            created_at,ended_at,input_text,skill_version_snapshot_json,options_json,workflow_trace_json)
            VALUES(%s,%s,%s,%s,'studio_eval','success',%s,%s,'测试材料',%s,%s,%s)''', (run_id, self.skill,
            version['skill_version_id'], self.user, now, now, dumps_json({'workflow_v2_proof': proof}),
            dumps_json(options), dumps_json({'nodes': [{'node_id': 'review', 'status': 'success'}]})))
        if attach_child and (step := loads_json(version['compiled_dsl_json'], {}).get(
                'frozen_dependencies', {}).get('skills', {}).get('review')):
            child = self.child_row(conn, run_id, step['skill_id'], step['skill_version_id'])
            conn.execute('UPDATE general_runs SET workflow_trace_json=%s WHERE run_id=%s', (dumps_json(
                {'nodes': [dict(node_id='review', type='skill', status='success', child_run_id=child)]}), run_id))
        return run_id

    def child_row(self, conn, parent, skill_id, version_id, *, key='object', purpose='studio_eval'):
        child = str(uuid4())
        options = {STEP_KEY: dict(parent_run_id=parent, run_id=child, node_id='review', object_key=key,
                                  actor_id=self.user, skill_id=skill_id, version_id=version_id, purpose=purpose)}
        conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
            created_at,ended_at,input_text,parent_run_id,options_json)
            VALUES(%s,%s,%s,%s,%s,'success',%s,%s,'测试材料',%s,%s)''',
            (child, skill_id, version_id, self.user, purpose, utc_now_iso(), utc_now_iso(), parent, dumps_json(options)))
        return child

    def publish(self, conn, version, run_id):
        return skill_service.publish_version(conn, self.skill, version['skill_version_id'], '离线验收',
            user_id=self.user, is_admin=True, workspace_review_run_id=run_id)

    def pointer(self, conn):
        row = conn.execute('SELECT skill_version_id FROM skill_versions WHERE skill_id=%s AND is_published=1',
                           (self.skill,)).fetchone()
        return row['skill_version_id'] if row else None

    def test_independent_version_save_rejects_managed_workflow_and_private_step(self):
        # Only workspace-managed skills are guarded; an ordinary skill saves as before.
        with self.connection() as conn:
            _, child_id, _ = self.version(conn)
            for label, skill_id in (('managed_workflow', self.skill), ('private_step', child_id)):
                with self.subTest(case=label):
                    with self.assertRaises(ValueError) as raised:
                        skill_service.create_skill_version(conn, skill_id, dict(version_label=str(uuid4())),
                                                           caller_is_admin=True)
                    self.assertEqual(str(raised.exception), 'workspace_workflow_edit_in_workspace')
            plain = _create_skill_record(conn, draft=dict(draft_id=str(uuid4()), display_name='普通技能'),
                                         user_id=self.user, skill_kind='prompt')
            saved = skill_service.create_skill_version(conn, plain, dict(version_label=str(uuid4())),
                                                       caller_is_admin=True)
            self.assertTrue(conn.execute('SELECT 1 FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                                         (plain, saved)).fetchone())

    def test_exact_approval_snapshot_and_pointer_failure_retry(self):
        with self.connection() as conn:
            version, child_id, child_version = self.version(conn)
            partial = self.run_row(conn, version, scope='partial')
            exact = self.run_row(conn, version)
            conn.commit()
            with self.assertRaisesRegex(ValueError, 'workflow_v2_proof_required'), conn.transaction():
                self.publish(conn, version, partial)
            self.assertIsNone(self.pointer(conn))
            original_execute = skill_service.execute

            def fail_pointer(conn, sql, params):
                if 'SET is_published = 1' in sql:
                    raise RuntimeError('pointer fault')
                return original_execute(conn, sql, params)

            with patch.object(skill_service, 'execute', side_effect=fail_pointer), \
                    self.assertRaisesRegex(RuntimeError, 'pointer fault'), conn.transaction():
                self.publish(conn, version, exact)
            self.assertIsNone(self.pointer(conn))
            events = conn.execute('SELECT count(*) AS n FROM nl_authoring_events WHERE skill_version_id=%s',
                                  (version['skill_version_id'],)).fetchone()['n']
            self.assertEqual(events, 0)
            staged_approval = snapshots.strict_snapshot_metadata(self.skill, version['skill_version_id'])['workspace_review_approval']
            self.assertEqual(staged_approval['run_id'], exact)
            self.publish(conn, version, exact)
            self.publish(conn, version, exact)
            self.assertEqual(self.pointer(conn), version['skill_version_id'])
            db_version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                      (version['skill_version_id'],)).fetchone()
            self.assertEqual(db_version['compiled_dsl_json'], version['compiled_dsl_json'])
            self.assertEqual(references.meta(db_version)['workspace_review_approval'], staged_approval)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM nl_authoring_events WHERE skill_version_id=%s',
                                         (version['skill_version_id'],)).fetchone()['n'], 1)
            self.assertTrue(snapshots.verify_strict_snapshot(child_id, child_version))

    def test_incomplete_child_snapshot_cannot_switch_pointer(self):
        with self.connection() as conn:
            first, child_id, child_version = self.version(conn)
            self.publish(conn, first, self.run_row(conn, first))
            second, _, _ = self.version(conn)
            self.publish(conn, second, self.run_row(conn, second))
            conn.commit()
            args = dict(user_id=self.user, is_admin=True)
            path = snapshots._version_snapshot_dir(child_id, child_version) / 'source' / 'input_schema.json'
            data = path.read_bytes()
            path.write_text('{}')
            with self.assertRaisesRegex(ValueError, 'workspace_snapshot_hash_mismatch'), conn.transaction():
                skill_service.rollback_skill(conn, self.skill, first['skill_version_id'], **args)
            self.assertEqual(self.pointer(conn), second['skill_version_id'])
            path.write_bytes(data)
            skill_service.rollback_skill(conn, self.skill, first['skill_version_id'], **args)
            self.assertEqual(self.pointer(conn), first['skill_version_id'])

    def test_reservation_counts_child_attempts_and_latches_parent(self):
        """Each object's step spends its own frozen allowance; only the trial's own calls latch the parent."""
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        with self.connection() as conn:
            version, child_id, child_version = self.version(conn)
            parent = self.run_row(conn, version, max_run=45000)
            children = []
            for key in ('first', 'second'):
                child = str(uuid4())
                options = {STEP_KEY: dict(parent_run_id=parent, run_id=child, node_id='review', object_key=key)}
                conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,
                    status,created_at,input_text,parent_run_id,options_json,skill_version_snapshot_json)
                    VALUES(%s,%s,%s,%s,'studio_eval','running',%s,'测试材料',%s,%s,%s)''',
                    (child, child_id, child_version, self.user, utc_now_iso(), parent, dumps_json(options),
                     dumps_json({'_runtime_limits': {'C': 50000}})))
                children.append(child)
        first, second = (SimpleNamespace(source_context={'general_run_id': child}) for child in children)
        parent_target = SimpleNamespace(source_context={'general_run_id': parent})
        payload = dict(messages=[dict(role='user', content='synthetic')], max_tokens=3000)
        with patch('app.core.database.get_conn', self.connection):
            # Together the objects exceed the parent's own 45k; neither is stopped by the other.
            for name in ('a', 'b'):
                charge = runtime_limits.reserve_workspace_trial_attempt(first, payload, f'first-{name}', input_tokens=20000)
                runtime_limits.settle_workspace_trial_attempt(charge, dict(prompt_tokens=21000, completion_tokens=1000))
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                runtime_limits.reserve_workspace_trial_attempt(first, payload, 'first-over', input_tokens=20000)
            runtime_limits.reserve_workspace_trial_attempt(second, payload, 'second-a', input_tokens=20000)
            runtime_limits.reserve_workspace_trial_attempt(parent_target, payload, 'summary', input_tokens=20000)
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                runtime_limits.reserve_workspace_trial_attempt(parent_target, payload, 'summary-over', input_tokens=22000)
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                runtime_limits.reserve_workspace_trial_attempt(second, payload, 'after-latch', input_tokens=1000)
        with self.connection() as conn:
            row = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (parent,)).fetchone()
            pool = json.loads(row['options_json'])[TRIAL_BUDGET_KEY]
            self.assertTrue(pool['stopped'])
            self.assertEqual(pool['exhausted_steps'], [['review', 'first']])
            self.assertEqual({key: value['charged'] for key, value in pool['charges'].items()},
                             {'first-a': 22000, 'first-b': 22000, 'second-a': 23000, 'summary': 23000})

    def test_direct_v2_transport_stops_before_second_send(self):
        import httpx
        from app.llm import registry_runtime
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        with self.connection() as conn:
            version, _, _ = self.version(conn)
            parent = self.run_row(conn, version, max_run=45000)
        target = registry_runtime.ChatCompletionTarget(self.settings, 'general_task', {'general_run_id': parent},
            'offline-model', 'http://127.0.0.1:1/v1', '', 'false')
        response = httpx.Response(200, request=httpx.Request('POST', target.url), json={
            'choices': [{'message': {'content': '已保存'}}],
            'usage': {'prompt_tokens': 22000, 'completion_tokens': 1000},
        })
        messages = [dict(role='user', content='合成样本')]
        with patch('app.core.database.get_conn', self.connection), \
                patch('app.services.material_blocks.run_budget.estimate_tokens', return_value=20000), \
                patch.object(runtime_limits, 'target_run_limits', return_value=dict(S=24000, O=5000, capacity_source='frozen')), \
                patch.object(registry_runtime, 'guarded_post', return_value=response) as send:
            registry_runtime.post_chat_completion_to_target(target, messages=messages, max_tokens=6000, max_attempts=1)
            self.assertEqual(send.call_args.kwargs['json']['max_tokens'], 5000)
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                registry_runtime.post_chat_completion_to_target(target, messages=messages, max_tokens=6000, max_attempts=2)
            self.assertEqual(send.call_count, 1)

    def test_v2_execution_uses_saved_inputs_and_records_exact_proof(self):
        from app.services.authoring_workspace_adapters import ADAPTERS
        from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
        from app.services.workspace_material_binding import trial_binding, validate_trial_launch

        raw = graph([start_node(),
            node('first', 'template_transform', dict(template='第一步 {{value}}', inputs={'value': ref('start', 'question')})),
            node('second', 'template_transform', dict(template='第二步 {{value}}', inputs={'value': ref('first', 'text')})),
            output_node(ref('second', 'text'))], [edge('e1', 'start', 'first'), edge('e2', 'first', 'second'),
                                               edge('e3', 'second', 'out')])
        status, issues, frozen = v2.validate_general_workflow_v2_definition(workflow_definition=raw, freeze_dependencies=True)
        self.assertEqual(status, 'pass', issues)
        declaration = {'adapter': 'synthetic_test_provider'}
        adapter = SimpleNamespace(KEY=declaration['adapter'], freeze_formal_material=lambda *_: None,
            validate_declaration=lambda *_: None, verify_bound_material=lambda *_, **__: '已冻结的原文',
            workflow_inputs=lambda _, __, material: {'question': material},
            validate_preview_material_binding=lambda *_, **__: (True, {}))
        with self.connection() as conn, patch.dict(ADAPTERS, {adapter.KEY: adapter}):
            version_id = skill_service.create_skill_version(conn, self.skill, dict(version_label='双步合成流程',
                runtime_mode='workflow', workflow_definition=frozen, **v2.project_workflow_v2_io_schema(frozen)),
                caller_is_admin=True, _workspace_source={'form_source': {'workspace_root_id': self.root,
                                                                       'workspace_material': declaration}})
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
            run_id = self.run_row(conn, version)
            attempt = dict(run_id=run_id, skill_id=self.skill, version_id=version_id, source_draft_id=str(uuid4()),
                           execution_scope='full', material={'material_id': 'synthetic'})
            workspace = dict(root_id=self.root, adapter_key=adapter.KEY, attempts={'selected': attempt})
            binding = trial_binding(workspace, attempt, attempt['material'], actor_id=self.user, attempt_key='selected', private={})
            with patch('app.services.authoring_workspace_identity.version_root', return_value=dict(
                    owner_user_id=self.user, state='editing', workspace=workspace, attempts=[attempt])):
                launch = dict(skill_id=self.skill, version=version, run_id=run_id, user_id=self.user,
                              run_purpose='studio_eval', reserved_run_id=run_id, input_files=[], supplementary_files=[])
                with self.assertRaisesRegex(ValueError, 'workspace_material_binding_invalid'):
                    validate_trial_launch(conn, {**binding, 'selection_digest': 'changed'}, **launch)
                bound, options = validate_trial_launch(conn, binding, **launch)
                self.assertTrue(bound)
            conn.execute('''UPDATE general_runs SET status='running',skill_version_snapshot_json=%s,
                options_json=%s WHERE run_id=%s''', (dumps_json({KEY: declaration}), dumps_json(options), run_id))
            conn.commit()
            result = execute_general_workflow_v2(conn, parent_skill_id=self.skill, parent_run_id=run_id,
                workflow_definition=frozen, skill_version_id=version_id, evidence_version=version,
                input_text='', user_id=self.user, is_admin=True, run_purpose='studio_eval', safe_mode=False, runtime_file_ids=[],
                workflow_inputs={'question': '错误材料'}, runtime_options={'workflow_v2_test_scope': 'selected_step'},
                conn_factory=self.connection)
            self.assertEqual(result['status'], 'success')
            self.assertEqual(result['output'], '第二步 第一步 已冻结的原文')
            saved = conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',
                                 (run_id,)).fetchone()['skill_version_snapshot_json']
            proof = json.loads(saved)['workflow_v2_proof']
            self.assertEqual((proof['execution_scope'], proof['test_scope'], proof['reused']), ('full', 'full_workflow', []))

    def test_review_rejects_missing_or_wrong_child_and_accepts_branch_skip(self):
        with self.connection() as conn:
            version, _, _ = self.version(conn)
            run_id = self.run_row(conn, version, attach_child=False)
            with self.assertRaisesRegex(ValueError, 'workflow_v2_proof_required'), conn.transaction():
                self.publish(conn, version, run_id)
            child = self.child_row(conn, run_id, self.skill, version['skill_version_id'])

            def trace(status, child_id=None):
                conn.execute('UPDATE general_runs SET workflow_trace_json=%s WHERE run_id=%s', (
                    dumps_json(dict(nodes=[dict(node_id='review', type='skill', status=status, child_run_id=child_id)])),
                    run_id))

            trace('success', child)
            with self.assertRaisesRegex(ValueError, 'workflow_v2_proof_required'), conn.transaction():
                self.publish(conn, version, run_id)
            trace('skipped')
            self.assertTrue(v2._workspace_workflow_has_fresh_lineage(
                conn, run_id, loads_json(version['compiled_dsl_json'], {}), self.user))

    def test_published_child_uses_original_snapshot_after_table_follow(self):
        with self.connection() as conn:
            version, child_id, child_version = self.version(conn, external_child=True)
            root = snapshots._version_snapshot_dir(child_id, child_version)
            original = (root / 'manifest.json').read_bytes()
            self.publish(conn, version, self.run_row(conn, version))
            self.assertEqual(self.pointer(conn), version['skill_version_id'])
            self.assertEqual((root / 'manifest.json').read_bytes(), original)

    def test_two_connections_compete_to_publish_different_trials_of_same_version(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        with self.connection() as conn:
            version, _, _ = self.version(conn)
            runs = [self.run_row(conn, version), self.run_row(conn, version)]
        ready = Barrier(2)

        def publish_selected(run_id):
            with self.connection() as conn:
                conn.execute("SET LOCAL lock_timeout='10s'")
                ready.wait(timeout=10)
                try:
                    self.publish(conn, version, run_id)
                except ValueError as exc:
                    return str(exc)
                return 'published'

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(publish_selected, runs))
        self.assertCountEqual(results, ['published', 'workspace_review_target_changed'])
        with self.connection() as conn:
            self.assertEqual(self.pointer(conn), version['skill_version_id'])
            events = conn.execute('''SELECT payload_json FROM nl_authoring_events
                WHERE event_type='workspace_review_approved' AND skill_version_id=%s''',
                (version['skill_version_id'],)).fetchall()
            self.assertEqual([loads_json(event['payload_json'], {})['run_id'] for event in events],
                             [runs[results.index('published')]])

    def test_record_grandchildren_charge_each_parent_iteration_object(self):
        from app.services.record_per_object_fanout import NODE, PROFILE

        with self.connection() as conn:
            version, skill_id, version_id = self.version(conn)
            parent = self.run_row(conn, version)
            grandchildren = []
            for index, key in enumerate(('loop:0', 'loop:1')):
                child = self.child_row(conn, parent, skill_id, version_id, key=key)
                grandchild = str(uuid4())
                conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,
                    status,created_at,input_text,parent_run_id,options_json)
                    SELECT %s,skill_id,skill_version_id,user_id,run_purpose,'running',created_at,input_text,run_id,options_json
                    FROM general_runs WHERE run_id=%s''', (grandchild, child))
                conn.execute('''INSERT INTO workflow_v2_iteration_items(parent_run_id,iteration_node_id,item_index,
                    child_run_id,profile,item_key,frozen_input_json,status,created_at,updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,'{}','running',%s,%s)''', (child, NODE, index, grandchild, PROFILE, key,
                    utc_now_iso(), utc_now_iso()))
                grandchildren.append(grandchild)
        with patch('app.core.database.get_conn', self.connection):
            for index, child_id in enumerate(grandchildren):
                target = SimpleNamespace(source_context={'general_run_id': child_id})
                reservation = runtime_limits.reserve_workspace_trial_attempt(target, {'max_tokens': 3000},
                    f'attempt-{index}', input_tokens=22000)
                self.assertEqual(reservation[0], parent)
        with self.connection() as conn:
            saved = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (parent,)).fetchone()
            self.assertEqual([charge['step'] for charge in loads_json(saved['options_json'], {})[
                TRIAL_BUDGET_KEY]['charges'].values()], [['review', 'loop:0'], ['review', 'loop:1']])

    def test_saved_version_stream_executes_child_and_allows_exact_review(self):
        import asyncio
        from dataclasses import replace
        from app.api.v1 import skill_test
        from app.services import authoring_workspace_identity as identity
        from app.services import authoring_workspace_service as workspace
        from app.services import general_task_service as tasks, skill_run_service as streaming
        from app.services.authoring_workspace_adapters import ADAPTERS
        from app.services.workspace_material_binding import trial_binding

        declaration = {'adapter': 'synthetic_workflow'}
        adapter = SimpleNamespace(KEY=declaration['adapter'], REVIEW_ON_PUBLISH=True,
            freeze_formal_material=lambda *_: None, validate_declaration=lambda *_: None,
            verify_bound_material=lambda *_, **__: '冻结的样本',
            workflow_inputs=lambda _, __, material: {'question': material},
            freeze_child_material=lambda *_, **__: {'input_files': [], 'supplementary_files': []},
            verify_child_material=lambda *_, **__: True,
            validate_preview_material_binding=lambda *_, **__: (True, {}),
            assess_review=lambda *_: True, accept_runtime_result=lambda result, **_: result,
            project_author_result=lambda *_: None,
            # Like every real adapter, the bound result is read back for readers (and the stream).
            read_material_result=lambda run, *_: dict(output=run.get('output'), output_object=None,
                                                      knowledge_grounding=None),
            author_result_from_readback=lambda _: None)
        approver = str(uuid4())
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.user,))
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES(%s,%s,'test','admin','test','test')""", (approver, approver))
        with patch.dict(ADAPTERS, {adapter.KEY: adapter}), self.connection() as conn, \
                patch.object(workspace, 'get_settings', return_value=replace(
                    self.settings, feature_authoring_workspace_writes=True)), \
                patch.object(streaming, 'get_conn', self.connection), \
                patch('app.services.general_workflow_v2_runtime._default_conn_factory', self.connection), \
                patch.object(tasks, 'get_conn', self.connection), \
                patch('app.core.database.get_conn', self.connection), \
                patch.object(tasks, '_call_llm_raw', return_value='从子步骤交付'), \
                patch.object(tasks, '_call_llm_with_tools', return_value={'content': '从子步骤交付', 'tool_calls': None}):
            version, _, _ = self.version(conn, declaration=declaration)
            version_id = version['skill_version_id']
            run_id = str(uuid4())
            attempt = dict(run_id=run_id, skill_id=self.skill, version_id=version_id, source_draft_id=str(uuid4()),
                           execution_scope='full', material={'material_id': 'synthetic'}, purpose='initial')
            ws = dict(root_id=self.root, skill_id=self.skill, adapter_key=adapter.KEY,
                      attempts={'selected': attempt}, active_attempt_key='selected',
                      current=dict(version_id=version_id, run_id=run_id),
                      review_target=dict(version_id=version_id, run_id=run_id))
            binding = trial_binding(ws, attempt, attempt['material'], actor_id=self.user,
                                    attempt_key='selected', private={})
            actor = SimpleNamespace(user_id=self.user, role='member')
            root = dict(owner_user_id=self.user, state='editing', workspace=ws, attempts=[attempt])
            with patch.object(identity, 'version_root', return_value=root):
                async def finish(options):
                    response = await skill_test.start_saved_version_preview(conn, self.skill, version_id,
                        skill_test.SavedVersionPreviewRequest(inputs={'question': '客户端材料'}, runtime_options=options),
                        current_user=actor, reserved_run_id=run_id, workspace_material_binding=binding)
                    return ''.join([part async for part in response.body_iterator])

                with self.assertRaisesRegex(Exception, 'reference_trial_options_host_owned'):
                    asyncio.run(finish({references.RUN_KEY: {}}))
                frozen, steps = managed_workflow.validate_frozen(conn, version, user_id=self.user)
                unsupported = {key: {**step, 'runtime_mode': 'deep_agent', 'execution_protocol': 'code_block_v1'}
                               for key, step in steps.items()}
                with patch.object(managed_workflow, 'validate_frozen', return_value=(frozen, unsupported)), \
                        self.assertRaisesRegex(Exception, 'workspace_workflow_step_budget_unsupported'):
                    asyncio.run(finish({}))
                self.assertIsNone(conn.execute('SELECT run_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone())
                stream = asyncio.run(finish({}))
                self.assertIn('从子步骤交付', [json.loads(line[2:]) for line in stream.splitlines() if line.startswith('0:')])
                row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(row['status'], 'success')
                self.assertEqual(loads_json(row['skill_version_snapshot_json'], {})['_workspace_root_id'], self.root)
                self.assertEqual(identity.preview_attempt(conn, row), dict(current=True, purpose='initial'))
                receipt = loads_json(row['options_json'], {})[references.RUN_KEY]
                self.assertEqual(receipt['run_id'], run_id)
                with self.assertRaisesRegex(ValueError, 'reference_trial_identity_mismatch'):
                    references.resume_trial(conn, run_id=run_id, skill_id=self.skill, version=version,
                        user_id=approver, is_admin=True, run_purpose='studio_eval', parent_run_id=None,
                        options={references.RUN_KEY: receipt})
                with patch.object(identity, 'allowed_review', side_effect=REAL_ALLOWED_REVIEW):
                    skill_service.publish_version(conn, self.skill, version_id, '离线验收',
                        user_id=approver, is_admin=True, workspace_review_run_id=run_id)
            self.assertEqual(self.pointer(conn), version_id)

    def test_legacy_prompt_preview_rejects_private_step_before_runtime(self):
        import asyncio
        from contextlib import nullcontext
        from fastapi import HTTPException
        from app.api.v1 import skill_test

        with self.connection() as conn:
            _, child_id, child_version = self.version(conn)
            conn.execute("UPDATE skill_versions SET bundle_root_path='synthetic-bundle' WHERE skill_version_id=%s",
                         (child_version,))
            request = skill_test.TestPromptRequest(prompt_template='合成输入', skill_id=child_id,
                skill_version_id=child_version, runtime_mode='deep_agent')
            with patch.object(skill_test, 'get_conn', return_value=nullcontext(conn)), \
                    patch.object(skill_test, '_acquire_test_slot', return_value=True), \
                    patch.object(skill_test, '_release_test_slot') as release, \
                    self.assertRaises(HTTPException) as rejected:
                asyncio.run(skill_test.api_test_prompt(request, user_id=self.user))
            self.assertEqual(rejected.exception.status_code, 404)
            release.assert_called_once_with(self.user)

    def test_packet_transport_admits_frozen_output_and_stops_at_parent_total(self):
        from contextlib import nullcontext
        from dataclasses import replace

        import httpx

        from app.services import general_task_service as tasks
        from app.services import packet_v2_capacity as capacity
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        with self.connection() as conn:
            version, _, _ = self.version(conn)
            parent = self.run_row(conn, version, max_run=45000)
        settings = replace(self.settings, llm_enabled=True, llm_mock_mode=False)
        target = SimpleNamespace(url='http://127.0.0.1:9/v1', api_key='', api_base='http://127.0.0.1:9', model_name='offline-model',
            source_context={'general_run_id': parent}, resolved=None)
        messages = [dict(role='user', content='合成样本')]
        frozen = dict(skill_version_id=version['skill_version_id'], route_identity={}, runtime_config={'model': 'offline-model'},
            capacity_contract=dict(generation_params=dict(max_tokens=16384, temperature=0, top_p=1, thinking='enabled'),
                request_options={}, count_policy=capacity.COUNT_POLICY, margin_policy=capacity.MARGIN_POLICY,
                tokenizer_identity='utf8-byte-upper/v1', chat_template_identity='synthetic', wrapper_token_allowance=64,
                input_budget=24000, output_reserve_tokens=16384))
        response = httpx.Response(200, request=httpx.Request('POST', target.url), json={
            'choices': [{'message': {'content': '{"items":[]}'}, 'finish_reason': 'stop'}],
        })
        with patch('app.core.database.get_conn', self.connection), \
                patch.object(tasks, 'get_settings', return_value=settings), \
                patch('app.services.packet_v2_contract.resolve_target', return_value=target), \
                patch('app.services.packet_v2_input.input_upper', return_value=10084), \
                patch('app.services.per_check_packet_contract.validate_packet_snapshot'), \
                patch('app.services.packet_capacity.transport_slot', side_effect=lambda *_: nullcontext()), \
                patch('app.services.runtime_limits.reserve_packet_attempt', return_value=None), \
                patch('app.services.runtime_limits.settle_packet_attempt'), \
                patch('app.llm.registry_runtime.record_chat_completion_attempt'), \
                patch.object(tasks, 'guarded_post', return_value=response) as send:
            kwargs = dict(source_context=target.source_context, deadline=None, should_stop=None, check=lambda: None)
            tasks._call_packet_v2_json(messages, frozen, **kwargs)
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                tasks._call_packet_v2_json(messages, frozen, **kwargs)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.kwargs['json']['max_tokens'], 16384)
        with self.connection() as conn:
            row = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (parent,)).fetchone()
            pool = loads_json(row['options_json'], {})[TRIAL_BUDGET_KEY]
            self.assertTrue(pool['stopped'])
            self.assertEqual([(charge['charged'], charge['actual']) for charge in pool['charges'].values()],
                             [(26468, False)])

    def test_stream_transport_replay_charges_new_attempt_before_sending(self):
        from dataclasses import replace

        import httpx

        from app.llm import registry_runtime
        from app.services import general_task_service as tasks
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        with self.connection() as conn:
            version, _, _ = self.version(conn)
            parent = self.run_row(conn, version, max_run=45000)
        settings = replace(self.settings, llm_enabled=True, llm_mock_mode=False, llm_retry_attempts=1, model_registry_enabled='true')
        target = registry_runtime.ChatCompletionTarget(settings, 'general_task', {'general_run_id': parent},
            'offline-model', 'http://127.0.0.1:9/v1', '', 'false')
        messages = [dict(role='user', content='合成样本')]
        tools = [dict(type='function', function=dict(name='read', parameters=dict(type='object')))]
        with patch('app.core.database.get_conn', self.connection), \
                patch.object(tasks, 'get_settings', return_value=settings), \
                patch.object(registry_runtime, 'resolve_chat_completion_target', return_value=target), \
                patch.object(registry_runtime, 'record_chat_completion_attempt'), \
                patch('app.services.material_blocks.run_budget.estimate_tokens', return_value=22000), \
                patch.object(tasks, 'guarded_post', side_effect=httpx.ReadTimeout('synthetic timeout')) as send:
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                tasks._call_llm_with_tools(messages, tools, max_tokens=3000, source_context=target.source_context)
            self.assertEqual(send.call_count, 1)
            self.assertTrue(send.call_args.kwargs['json']['stream'])

    def test_delayed_record_batch_preserves_parent_and_managed_child_fingerprint(self):
        from app.services import batch_check_service as batch
        from app.services import patient_record_publish_service as record_publish
        from app.services import workflow_v2_iteration_store as store

        with self.connection() as conn:
            wrapper, skill_id, version_id = self.version(conn)
            run_id = self.run_row(conn, wrapper, attach_child=False)
            step = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
            frozen = dict(skill_id=skill_id, skill_version_id=version_id, workspace_step=True,
                          content_hash=managed_workflow.step_fingerprint(step))
            definition = loads_json(wrapper['compiled_dsl_json'], {})
            definition['nodes'].append(dict(id='check_records', type='iteration', config=dict(body=dict(nodes=[
                dict(id='check_record', config=dict(input_mapping={'record': {'scope': 'iteration'}}))
            ]))))
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s',
                         (dumps_json(definition), wrapper['skill_version_id']))
            marker = dict(preparation_state='pending', refresh_done=True, child=frozen, hashes={'graph': 'fixed'},
                wrapper_content_hash=record_publish.version_fingerprint(wrapper), inputs={},
                workspace_parent=[run_id, 'check_record'])
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                         (dumps_json({'_batch_check': marker}), run_id))
            resource = dict(encounter_id=str(uuid4()), version_id=str(uuid4()))
            item = dict(resource, status='pending', error_code=None, child_run_id=None)
            with patch.object(v2, 'workflow_v2_hashes', return_value=marker['hashes']), \
                    patch.object(batch, 'fixed_batch_child', return_value=frozen), \
                    patch.object(store, 'items', return_value=[item]), \
                    patch.object(store, 'update') as update, \
                    patch.object(batch.launch, 'eligible_child', return_value=step) as eligible, \
                    patch.object(batch.launch, 'create_child', return_value={'run_id': 'child'}) as create, \
                    patch('app.services.patient_record_run_context.source_requirement', return_value=None):
                batch.prepare_submitted_batch(conn, run_id)
            eligible.assert_called_once_with(conn, skill_id=skill_id, version_id=version_id, user_id=self.user,
                                              workspace_parent=(run_id, 'check_record'))
            self.assertEqual(create.call_args.kwargs['workflow_child'], ('check_record', references.digest(resource)))
            self.assertEqual(create.call_args.kwargs['content_hash'], frozen['content_hash'])
            self.assertEqual(update.call_args.kwargs['child_run_id'], 'child')
            saved = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(loads_json(saved['inputs_json'], {})['_batch_check']['preparation_state'], 'ready')

    def test_managed_record_admission_and_execution_use_the_same_frozen_focus(self):
        from app.services import batch_check_service as batch, authoring_workspace_workflow as workspace
        from app.services.encounter_batch_workflow import fixed_batch_definition
        from app.services.workspace_workflow_material import RECORDS

        with self.connection() as conn:
            wrapper, skill_id, version_id = self.version(conn)
            parent = self.run_row(conn, wrapper, attach_child=False)
            conn.execute("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s", (parent,))
            step = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
            frozen = dict(skill_id=skill_id, skill_version_id=version_id, workspace_step=True,
                          content_hash=managed_workflow.step_fingerprint(step))
            graph = fixed_batch_definition({**step, 'input_schema_json': dumps_json({'fields': [
                dict(key='record', label='病历', type='encounter', required=True)]})})
            resource = dict(encounter_id=str(uuid4()), version_id=str(uuid4()))
            declared = dict(kind=RECORDS, requirements=dict(focus=''))
            material = dict(objects=[dict(resource=resource)])
            with patch.object(batch, 'fixed_batch_child', return_value=frozen), \
                    patch.object(batch.launch, 'eligible_child', return_value=step), \
                    patch.object(batch, 'require_readable_selection', return_value=[]), \
                    patch('app.services.patient_record_run_context.source_requirement', return_value=None), \
                    patch('app.services.workspace_material_binding.read_binding', return_value=(workspace, declared, {}, material)):
                original = batch.freeze_batch_if_eligible(conn, parent, graph, {'encounters': [resource]},
                                                          user_id=self.user, admit_only=True)
                self.assertEqual(original['inputs'], {'encounters': [resource], 'focus': ''})
                retry = batch.freeze_batch_if_eligible(conn, parent, graph, {'encounters': [resource], 'focus': ''},
                                                       user_id=self.user, admit_only=True)
                self.assertEqual(retry, original)
