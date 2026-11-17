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
RUN_ID = 'synthetic-writing-options-launch'


class DispatchReached(BaseException):
    """Stop the actual sync owner without inventing a saved result."""


def launch_version():
    # Persistence-only fixture: no source execution or record parsing is needed
    # to test the writing version's saved options. The writing declaration and
    # author shape remain real; the bundle gate uses this synthetic asset path.
    version = writing_version()
    version.update(skill_id='synthetic-writing-skill', skill_version_id='synthetic-writing-version',
        runtime_mode='deep_agent', runtime_status='ready', is_published=1,
        bundle_root_path='/synthetic-unread-writing-bundle', input_schema=dict(fields=[]))
    return version


class WritingLaunchOptionsTests(unittest.TestCase):
    def boundaries(self, stack, *, saved_options=None):
        conn = MagicMock()
        version = launch_version()
        skill = dict(skill_id=version['skill_id'], skill_name='合成写作',
            execution_profile='general_flexible', status='published', archived_at=None)
        saved = dict(run_id=RUN_ID, options_json=json.dumps(saved_options or {}),
            inputs_json=json.dumps(dict(input_text='合成输入')),
            skill_version_snapshot_json=json.dumps(tasks.build_skill_version_snapshot(version)))
        writes = []
        def fetch(_conn, sql, params=()):
            normalized = ' '.join(sql.split())
            if 'FROM general_runs' in normalized:
                return deepcopy(saved)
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

    def test_queued_launch_persists_false_true_and_explicit_default_in_both_snapshots(self):
        for incoming, expected in (({OPTION: False}, False), ({OPTION: True}, True), ({}, True)):
            with self.subTest(incoming=incoming), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack)
                executor = stack.enter_context(patch.object(tasks._EXECUTOR, 'submit'))
                result = tasks.create_general_task(conn, dict(skill_id=skill['skill_id'],
                    input_text='合成输入', options=deepcopy(incoming)), user_id='system', is_admin=True)
                self.assertEqual(result['run_id'], RUN_ID)
                self.assert_choice(*self.inserted_options(writes), expected)
                executor.assert_called_once()
                self.assertIs(executor.call_args.args[0], tasks._run_task)
                no_model.assert_not_called()

    def test_stream_launch_persists_false_true_and_explicit_default_before_generator_runs(self):
        for incoming, expected in (({OPTION: False}, False), ({OPTION: True}, True), ({}, True)):
            with self.subTest(incoming=incoming), ExitStack() as stack:
                conn, version, skill, writes, no_model = self.boundaries(stack)
                run_id, generator = asyncio.run(streams.stream_skill_run(conn, skill, version,
                    user_id='system', is_admin=True, inputs=dict(input='合成输入'),
                    runtime_options=deepcopy(incoming)))
                self.assertEqual(run_id, RUN_ID)
                self.assert_choice(*self.inserted_options(writes), expected)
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
                self.assert_choice(*self.updated_options(writes), expected)
                execute.assert_called_once()
                self.assertIs(execute.call_args.kwargs['runtime_options'][OPTION], expected)
                no_model.assert_not_called()


if __name__ == '__main__':
    unittest.main()
