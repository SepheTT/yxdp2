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

    def version(self, conn):
        step_source = dict(parent_skill_id=self.skill, root_id=self.root)
        child_id = _create_skill_record(conn, draft=dict(draft_id=str(uuid4()), display_name='内部步骤'),
                                        user_id=self.user, skill_kind='prompt')
        child_version = skill_service.create_skill_version(conn, child_id, dict(version_label='草稿',
            input_schema={'fields': [dict(key='text', label='内容', type='text', required=True)]}),
            caller_is_admin=True, _workspace_source={'workflow_step_source': step_source})
        raw = graph([start_node(), node('review', 'skill', dict(skill_id=child_id, skill_version_id=child_version,
            input_mapping={'text': ref('start', 'question')})), output_node(ref('review', 'text'))],
            [edge('start_review', 'start', 'review'), edge('review_output', 'review', 'out')])
        resolver = v2.DbDependencyResolver(conn, user_id=self.user, is_admin=False, skill_id=self.skill,
                                           workspace_root_id=self.root)
        status, issues, frozen = v2.validate_general_workflow_v2_definition(conn, workflow_definition=raw,
            user_id=self.user, freeze_dependencies=True, dependency_resolver=resolver)
        self.assertEqual(status, 'pass', issues)
        self.assertFalse(frozen['frozen_dependencies']['skills']['review']['published_at_freeze'])
        basis = dict(schema_version=references.SCHEMA, members=[], hash=references.scope_hash([]),
                     baseline=references.baseline(conn, self.skill), source={})
        version_id = skill_service.create_skill_version(conn, self.skill, dict(version_label=str(uuid4()),
            runtime_mode='workflow', workflow_definition=frozen, **v2.project_workflow_v2_io_schema(frozen)),
            caller_is_admin=True, _workspace_source={'form_source': {'workspace_root_id': self.root},
                                                    'reference_basis': basis})
        version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
        return version, child_id, child_version

    def run_row(self, conn, version, scope='full', reused=None):
        run_id = str(uuid4())
        proof = _proof(loads_json(version['compiled_dsl_json'], {}), execution_scope=scope, reused=reused or [])
        options = {KEY: dict(run_id=run_id), TRIAL_BUDGET_KEY: runtime_limits.new_workspace_trial_budget()}
        now = utc_now_iso()
        conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
            created_at,ended_at,input_text,skill_version_snapshot_json,options_json,workflow_trace_json)
            VALUES(%s,%s,%s,%s,'studio_eval','success',%s,%s,'测试材料',%s,%s,%s)''', (run_id, self.skill,
            version['skill_version_id'], self.user, now, now, dumps_json({'workflow_v2_proof': proof}),
            dumps_json(options), dumps_json({'nodes': [{'node_id': 'review', 'status': 'success'}]})))
        return run_id

    def publish(self, conn, version, run_id):
        return skill_service.publish_version(conn, self.skill, version['skill_version_id'], '离线验收',
            user_id=self.user, is_admin=True, workspace_review_run_id=run_id)

    def pointer(self, conn):
        row = conn.execute('SELECT skill_version_id FROM skill_versions WHERE skill_id=%s AND is_published=1',
                           (self.skill,)).fetchone()
        return row['skill_version_id'] if row else None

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
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        with self.connection() as conn:
            version, child_id, child_version = self.version(conn)
            parent = self.run_row(conn, version)
            child = str(uuid4())
            options = {STEP_KEY: dict(parent_run_id=parent, run_id=child, node_id='review', object_key='object')}
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,
                status,created_at,input_text,parent_run_id,options_json) VALUES(%s,%s,%s,%s,'studio_eval','running',%s,'测试材料',%s,%s)''',
                (child, child_id, child_version, self.user, utc_now_iso(), parent, dumps_json(options)))
        target = SimpleNamespace(source_context={'general_run_id': child})
        payload = dict(messages=[dict(role='user', content='synthetic')], max_tokens=3000)
        with patch('app.core.database.get_conn', self.connection):
            first = runtime_limits.reserve_workspace_trial_attempt(target, payload, 'first', input_tokens=22000)
            runtime_limits.settle_workspace_trial_attempt(first, dict(prompt_tokens=21000, completion_tokens=1000))
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                runtime_limits.reserve_workspace_trial_attempt(target, payload, 'blocked', input_tokens=22000)
            parent_target = SimpleNamespace(source_context={'general_run_id': parent})
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                runtime_limits.reserve_workspace_trial_attempt(parent_target, payload, 'summary')
        with self.connection() as conn:
            row = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (parent,)).fetchone()
            pool = json.loads(row['options_json'])[TRIAL_BUDGET_KEY]
            self.assertTrue(pool['stopped'])
            self.assertEqual({key: value['charged'] for key, value in pool['charges'].items()}, {'first': 22000})

    def test_direct_v2_transport_stops_before_second_send(self):
        import httpx
        from app.llm import registry_runtime
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        with self.connection() as conn:
            version, _, _ = self.version(conn)
            parent = self.run_row(conn, version)
        target = registry_runtime.ChatCompletionTarget(self.settings, 'general_task', {'general_run_id': parent},
            'offline-model', 'http://127.0.0.1:1/v1', '', 'false')
        response = httpx.Response(200, request=httpx.Request('POST', target.url), json={
            'choices': [{'message': {'content': '已保存'}}],
            'usage': {'prompt_tokens': 22000, 'completion_tokens': 1000},
        })
        messages = [dict(role='user', content='合成样本')]
        with patch('app.core.database.get_conn', self.connection), \
                patch('app.services.material_blocks.run_budget.estimate_tokens', return_value=22000), \
                patch.object(registry_runtime, 'guarded_post', return_value=response) as send:
            registry_runtime.post_chat_completion_to_target(target, messages=messages, max_tokens=6000, max_attempts=1)
            self.assertEqual(send.call_args.kwargs['json']['max_tokens'], 3000)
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
