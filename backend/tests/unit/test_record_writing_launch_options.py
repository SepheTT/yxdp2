"""Real writing launch owners, synthetic SQL/asset boundaries, no execution.

This checks persistence wiring rather than calling the new freezing helper.
Queued work is never submitted to a real executor, streaming generators are
not consumed, and sync stops at its executor boundary before any model call.
"""
from tests.support import test_env  # noqa: F401

import asyncio
from contextlib import ExitStack, nullcontext
from copy import deepcopy
import json
import re
from unittest.mock import MagicMock, Mock, patch
import unittest

from app.services import general_task_service as tasks
from app.services import skill_run_service as streams
from tests.unit.test_record_writing import version as writing_version


OPTION = 'record_writing_optional_missing_check'
MODE = 'record_writing_generation_mode'
SEMANTIC = 'record_writing_semantic_review'
DEFAULTS = {MODE: 'sections', OPTION: False, SEMANTIC: False}
RUN_ID = 'synthetic-writing-options-launch'


class DispatchReached(BaseException):
    """Stop the actual sync owner without inventing a saved result."""


def launch_version():
    # Persistence-only fixture: no source execution or record parsing is needed
    # to test the writing version's saved options. The complete writing
    # declaration remains real; record binding itself is an isolated boundary.
    version = writing_version()
    version.update(skill_id='synthetic-writing-skill', skill_version_id='synthetic-writing-version',
        runtime_mode='deep_agent', runtime_status='ready', is_published=1,
        bundle_root_path='/synthetic-unread-writing-bundle')
    return version


class WritingLaunchOptionsTests(unittest.TestCase):
    def boundaries(self, stack, *, saved_options=None, existing=True):
        conn = MagicMock()
        version = launch_version()
        skill = dict(skill_id=version['skill_id'], skill_name='合成写作',
            execution_profile='general_flexible', status='published', archived_at=None)
        stack.enter_context(patch('app.services.patient_record_publish_service.version_fingerprint',
            return_value='synthetic-unread-bundle-hash'))
        saved = dict(run_id=RUN_ID, options_json=json.dumps(saved_options or {}),
            inputs_json=json.dumps(dict(input_text='合成输入')),
            skill_version_snapshot_json=json.dumps(tasks.build_skill_version_snapshot(version)))
        writes = []
        def fetch(_conn, sql, params=()):
            normalized = ' '.join(sql.split())
            if 'FROM general_runs' in normalized:
                return deepcopy(saved) if existing else None
            if 'FROM skills' in normalized:
                return deepcopy(skill)
            if 'FROM skill_data_tables' in normalized:
                return None
            self.fail('unexpected SQL read: ' + normalized)
        def execute(_conn, sql, params=()):
            self.assertIs(_conn, conn)
            self.assertEqual(sql.count('%s'), len(params))
            self.assertRegex(' '.join(sql.split()), r'^(INSERT INTO|UPDATE) general_runs\b')
            writes.append((sql, deepcopy(params)))
        for module in (tasks, streams):
            stack.enter_context(patch.object(module, 'fetch_one', side_effect=fetch))
            stack.enter_context(patch.object(module, 'execute', side_effect=execute))
        stack.enter_context(patch.object(tasks, '_ensure_skill_runs_create_accept'))
        stack.enter_context(patch.object(tasks, '_validate_launch_contract_runtime_files'))
        stack.enter_context(patch.object(tasks, '_build_file_role_context', return_value={}))
        stack.enter_context(patch.object(tasks, '_resolve_runtime_files', return_value=[]))
        stack.enter_context(patch.object(tasks, '_enrich_version_with_skill_metadata', side_effect=lambda c, v, **kw: v))
        stack.enter_context(patch.object(tasks, 'resolve_runtime_policy', return_value=dict(
            can_run=True, skill=skill, version=version)))
        stack.enter_context(patch.object(tasks, 'append_general_run_event'))
        stack.enter_context(patch.object(tasks, 'run_heartbeat_sync', return_value=nullcontext()))
        stack.enter_context(patch.object(tasks.uuid, 'uuid4', return_value=RUN_ID))
        stack.enter_context(patch('app.services.general_agent_runtime_service.resolve_bound_files', return_value=[]))
        stack.enter_context(patch('app.services.patient_record_skill_input.parse_input', return_value=({}, None)))
        stack.enter_context(patch('app.services.skill_reference_scope_service.freeze', return_value=([], [])))
        stack.enter_context(patch('app.services.runtime_limits.freeze_version', return_value=dict(
            S=111616, O=16384, C=360000, T=900)))
        stack.enter_context(patch.object(streams, 'resolve_eligible_version_bindings', return_value=[]))
        no_model = stack.enter_context(patch.object(tasks, '_call_llm_with_tools',
            side_effect=AssertionError('launch called a model')))
        return conn, version, skill, writes, no_model

    def inserted_options(self, writes):
        inserts = [(sql, params) for sql, params in writes if 'INSERT INTO general_runs' in sql]
        self.assertEqual(len(inserts), 1, writes)
        sql, params = inserts[0]
        # These are the actual two launch owners' stable bound columns, also
        # asserted by the existing KB-scope streaming persistence test.
        self.assertIn('input_text, input_files_json, options_json', ' '.join(sql.split()))
        self.assertIn('skill_snapshot_json, skill_version_snapshot_json, inputs_json', ' '.join(sql.split()))
        return json.loads(params[6]), json.loads(params[9])

    def updated_options(self, writes):
        updates = [(sql, params) for sql, params in writes if 'options_json = %s' in sql]
        self.assertEqual(len(updates), 1, writes)
        sql, params = updates[0]
        assignments = re.split(r',\s*(?=[a-z_]+\s*=)', ' '.join(sql.split()).split(' SET ', 1)[1].split(' WHERE ', 1)[0])
        index, bound = 0, {}
        for assignment in assignments:
            column, expression = assignment.split('=', 1)
            count = expression.count('%s')
            if count:
                bound[column.strip()] = params[index]
            index += count
        self.assertEqual(params[-1], RUN_ID)
        return json.loads(bound['options_json']), json.loads(bound['inputs_json'])

    def assert_choice(self, options, inputs, expected):
        self.assertIs(options[OPTION], expected)
        self.assertIs(inputs['options'][OPTION], expected)
        self.assertEqual(inputs['options'], options)

    def launch(self, stack, entry, conn, skill, version, options):
        if entry == 'queued':
            stack.enter_context(patch.object(tasks._EXECUTOR, 'submit'))
            tasks.create_general_task(conn, dict(skill_id=skill['skill_id'],
                input_text='合成输入', options=deepcopy(options)), user_id='system', is_admin=True)
        elif entry == 'stream':
            _, generator = asyncio.run(streams.stream_skill_run(conn, skill, version,
                user_id='system', is_admin=True, inputs=dict(input='合成输入'),
                runtime_options=deepcopy(options)))
            asyncio.run(generator.aclose())
        else:
            stack.enter_context(patch.object(tasks, '_execute_deep_agent', side_effect=DispatchReached))
            with self.assertRaises(DispatchReached):
                tasks.run_skill_sync(conn, skill_id=skill['skill_id'], version=version,
                    input_text='合成输入', lifecycle_enforcement='active_published',
                    run_purpose='production_review', user_id='system', is_admin=True,
                    options_override=deepcopy(options))

    def test_three_launch_owners_keep_explicit_modes_and_booleans_and_reject_invalid_before_write(self):
        overrides = {MODE: 'whole', OPTION: True, SEMANTIC: True}
        for entry in ('queued', 'stream', 'sync'):
            with self.subTest(entry=entry), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack, existing=False)
                self.launch(stack, entry, conn, skill, version, overrides)
                options, inputs = self.inserted_options(writes)
                self.assertEqual({k: options[k] for k in DEFAULTS}, overrides)
                self.assertEqual(inputs['options'], options)
                no_model.assert_not_called()
            for invalid, error in (({MODE: 'other'}, 'writing_generation_mode_invalid'),
                    ({MODE: None}, 'writing_generation_mode_invalid'),
                    ({OPTION: 'false'}, 'writing_optional_missing_check_invalid'),
                    ({OPTION: 0}, 'writing_optional_missing_check_invalid'),
                    ({SEMANTIC: 'false'}, 'writing_semantic_review_invalid'),
                    ({SEMANTIC: 0}, 'writing_semantic_review_invalid')):
                with self.subTest(entry=entry, invalid=invalid), ExitStack() as stack:
                    conn, version, skill, writes, no_model = self.boundaries(stack, existing=False)
                    with self.assertRaisesRegex(ValueError, error):
                        self.launch(stack, entry, conn, skill, version, invalid)
                    self.assertEqual(writes, [])
                    no_model.assert_not_called()

    def test_three_non_writing_launch_owners_do_not_inject_writing_options(self):
        for entry in ('queued', 'stream', 'sync'):
            with self.subTest(entry=entry), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack, existing=False)
                version['skill_config'] = {}
                self.launch(stack, entry, conn, skill, version, {})
                options, inputs = self.inserted_options(writes)
                self.assertTrue(set(DEFAULTS).isdisjoint(options))
                self.assertEqual(inputs['options'], options)
                no_model.assert_not_called()

    def test_queued_launch_persists_false_true_and_explicit_default_in_both_snapshots(self):
        for incoming, expected in (({OPTION: False}, False), ({OPTION: True}, True), ({}, False)):
            with self.subTest(incoming=incoming), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack)
                executor = stack.enter_context(patch.object(tasks._EXECUTOR, 'submit'))
                result = tasks.create_general_task(conn, dict(skill_id=skill['skill_id'],
                    input_text='合成输入', options=deepcopy(incoming)), user_id='system', is_admin=True)
                self.assertEqual(result['run_id'], RUN_ID)
                self.assert_choice(*self.inserted_options(writes), expected)
                self.assertEqual(self.inserted_options(writes)[0][MODE], 'sections')
                self.assertIs(self.inserted_options(writes)[0][SEMANTIC], False)
                executor.assert_called_once()
                self.assertIs(executor.call_args.args[0], tasks._run_task)
                no_model.assert_not_called()

    def test_stream_launch_persists_false_true_and_explicit_default_before_generator_runs(self):
        cases = [(purpose, incoming, expected) for purpose in ('production_review', 'studio_eval')
            for incoming, expected in (({OPTION: False}, False), ({OPTION: True}, True), ({}, False))]
        for purpose, incoming, expected in cases:
            with self.subTest(purpose=purpose, incoming=incoming), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack)
                run_id, generator = asyncio.run(streams.stream_skill_run(conn, skill, version,
                    user_id='system', is_admin=True, inputs=dict(input='合成输入'),
                    runtime_options=deepcopy(incoming), run_purpose=purpose,
                    lifecycle_enforcement='allow_non_active' if purpose == 'studio_eval' else 'active_published'))
                self.assertEqual(run_id, RUN_ID)
                self.assert_choice(*self.inserted_options(writes), expected)
                self.assertEqual(self.inserted_options(writes)[0][MODE], 'sections')
                self.assertIs(self.inserted_options(writes)[0][SEMANTIC], False)
                # Closing an unstarted generator does not execute its body.
                asyncio.run(generator.aclose())
                no_model.assert_not_called()

    def test_sync_existing_run_restores_saved_false_true_or_default_before_actual_update(self):
        for saved, memory, expected in (({OPTION: False}, True, False),
                ({OPTION: True}, False, True), ({}, False, True)):
            with self.subTest(saved=saved, memory=memory), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack, saved_options=saved)
                execute = stack.enter_context(patch.object(tasks, '_execute_deep_agent', side_effect=DispatchReached))
                with self.assertRaises(DispatchReached):
                    tasks.run_skill_sync(conn, skill_id=skill['skill_id'], version=version,
                        input_text='合成输入', lifecycle_enforcement='active_published',
                        run_purpose='production_review', user_id='system', is_admin=True,
                        run_id_override=RUN_ID, options_override={OPTION: memory})
                options, inputs = self.updated_options(writes)
                self.assertIs(options.get(OPTION, True), expected)
                self.assertEqual(OPTION in options, OPTION in saved)
                self.assertEqual(inputs['options'], options)
                execute.assert_called_once()
                self.assertIs(execute.call_args.kwargs['runtime_options'].get(OPTION, True), expected)
                no_model.assert_not_called()

    def test_workflow_internal_child_and_sync_new_run_persist_all_three_defaults(self):
        for entry in ('workflow_internal', 'sync_new'):
            with self.subTest(entry=entry), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack, existing=False)
                if entry == 'workflow_internal':
                    executor = stack.enter_context(patch.object(tasks._EXECUTOR, 'submit'))
                    result = tasks._create_general_task_internal(conn,
                        dict(skill_id=skill['skill_id'], input_text='合成输入'),
                        user_id='system', is_admin=True, parent_run_id='synthetic-parent',
                        defer_execution=True)
                    self.assertEqual(result['run_id'], RUN_ID)
                    executor.assert_not_called()
                else:
                    dispatch = stack.enter_context(patch.object(tasks, '_execute_deep_agent', side_effect=DispatchReached))
                    with self.assertRaises(DispatchReached):
                        tasks.run_skill_sync(conn, skill_id=skill['skill_id'], version=version,
                            input_text='合成输入', lifecycle_enforcement='active_published',
                            run_purpose='production_review', user_id='system', is_admin=True)
                    dispatch.assert_called_once()
                    self.assertEqual({k: dispatch.call_args.kwargs['runtime_options'][k] for k in DEFAULTS}, DEFAULTS)
                options, inputs = self.inserted_options(writes)
                self.assertEqual({k: options[k] for k in DEFAULTS}, DEFAULTS)
                self.assertEqual(inputs['options'], options)
                no_model.assert_not_called()

    def test_sync_existing_run_keeps_saved_values_and_missing_keys_before_update_and_dispatch(self):
        overrides = {MODE: 'whole', OPTION: True, SEMANTIC: True}
        for saved in ({}, DEFAULTS, overrides, {MODE: 'whole'}, {SEMANTIC: True}):
            with self.subTest(saved=saved), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack, saved_options=saved)
                dispatch = stack.enter_context(patch.object(tasks, '_execute_deep_agent', side_effect=DispatchReached))
                with self.assertRaises(DispatchReached):
                    tasks.run_skill_sync(conn, skill_id=skill['skill_id'], version=version,
                        input_text='合成输入', lifecycle_enforcement='active_published',
                        run_purpose='production_review', user_id='system', is_admin=True,
                        run_id_override=RUN_ID, options_override=deepcopy(overrides))
                options, inputs = self.updated_options(writes)
                self.assertEqual({k: options[k] for k in DEFAULTS if k in options}, saved)
                self.assertEqual(inputs['options'], options)
                self.assertEqual(dispatch.call_args.kwargs['runtime_options'], options)
                no_model.assert_not_called()


if __name__ == '__main__':
    unittest.main()
