"""Synthetic scheduling and HTTP stream regressions; no live model calls."""
import json
import queue
import socket
import threading
import time
import unittest
from contextlib import ExitStack, closing
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from app.core.execution_settings import batch_concurrency, stream_content_idle_seconds, stream_tool_args_idle_seconds
from app.llm.content_stream import ContentIdleTimeout, content_lines


def event(delta, finish=None):
    return 'data: ' + json.dumps({'choices': [{'delta': delta, 'finish_reason': finish}]})


class FakeResponse:
    status_code = 200

    def __init__(self, events, *, stall=False):
        self.events = events
        self.stall = stall
        self.closed = threading.Event()
        self.reader_done = threading.Event()
        # Like a real connection, only a socket shutdown wakes a blocked read; a
        # close from another thread does not.
        self.interrupted = threading.Event()
        self._sock, peer = socket.socketpair()
        stream = SimpleNamespace(get_extra_info=lambda name: self._sock if name == 'socket' else None)
        self.extensions = {'network_stream': stream}

        def watch():
            try:
                while peer.recv(1):
                    pass
            except OSError:
                pass
            self.interrupted.set()
            peer.close()
        threading.Thread(target=watch, daemon=True).start()

    def iter_lines(self):
        try:
            for delay, line in self.events:
                if self.interrupted.wait(delay):
                    return
                yield line
            if self.stall:
                self.interrupted.wait(1)
        finally:
            self.reader_done.set()

    @property
    def text(self):
        raise AssertionError('buffered response access is forbidden')

    def raise_for_status(self):
        pass

    def close(self):
        self.closed.set()
        self._sock.close()


class ScriptedStream:
    """Advance logical arrival time only when the consumer requests the next item.

    The real reader thread must put that item before get returns. Wall-clock
    waits only guard against a broken fixture; they never decide stream expiry.
    Socket interruption and blocked reads are covered separately by FakeResponse.
    """
    def __init__(self, events, *, stall=False):
        self.events = list(events)
        self.delays = iter([delay for delay, _ in self.events] + ([] if stall else [0]))
        self.now = 1000.0
        self.inbox = queue.Queue()
        self.permit = threading.Semaphore(0)
        self.aborted = threading.Event()
        self.closed = threading.Event()
        self.reader_done = threading.Event()

    def monotonic(self):
        return self.now

    def put(self, item, timeout):
        self.inbox.put(item, timeout=5)

    def get(self, timeout):
        delay = next(self.delays, float('inf'))
        if delay >= timeout:
            self.now += timeout
            raise queue.Empty
        self.now += delay
        self.permit.release()
        return self.inbox.get(timeout=5)

    def iter_lines(self):
        try:
            for line in [line for _, line in self.events] + [None]:
                if not self.permit.acquire(timeout=5):
                    raise AssertionError('consumer did not request the next scripted arrival')
                if self.aborted.is_set() or line is None:
                    return
                yield line
        finally:
            self.reader_done.set()

    def interrupt(self, response):
        assert response is self
        self.aborted.set()
        self.permit.release()

    def close(self):
        self.closed.set()


class BatchSettingsTests(unittest.TestCase):
    def test_default_and_shared_setting(self):
        from app.services import batch_check_service as record, user_table_review as table
        from app.services.general_workflow_v2_registry import MAX_ITERATION_CONCURRENCY
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(batch_concurrency(), 6)
            self.assertIs(record.batch_concurrency, table.batch_concurrency)
            self.assertEqual(record.batch_concurrency(), 6)
            self.assertEqual(table.definition('user')['nodes'][2]['config']['max_concurrency'], 6)
            self.assertEqual(MAX_ITERATION_CONCURRENCY, 8)

    def test_override_and_explicit_graph_values(self):
        from app.services import user_table_review as table
        with patch.dict('os.environ', {'BATCH_CONCURRENCY': '8'}):
            self.assertEqual(batch_concurrency(), 8)
            self.assertEqual(table.definition('user')['nodes'][2]['config']['max_concurrency'], 8)
            for value in range(1, 9):
                graph = table.definition('user', max_concurrency=value)
                self.assertEqual(graph['nodes'][2]['config']['max_concurrency'], value)
                self.assertTrue(table.qualified_definition(graph))
        for value in (0, 9, True, '6'):
            graph = table.definition('user', max_concurrency=value)
            self.assertFalse(table.qualified_definition(graph))

    def test_invalid_configuration_rejected(self):
        for raw in ('0', '9', '-1', 'bad', '1.5', ''):
            with self.subTest(value=raw), patch.dict('os.environ', {'BATCH_CONCURRENCY': raw}):
                with self.assertRaises(ValueError):
                    batch_concurrency()

    def test_stream_idle_setting(self):
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(stream_content_idle_seconds(), 20)
        with patch.dict('os.environ', {'LLM_STREAM_CONTENT_IDLE_SECONDS': '2.5'}):
            self.assertEqual(stream_content_idle_seconds(), 2.5)
        for raw in ('0', '-1', 'nan', 'inf', 'bad'):
            with patch.dict('os.environ', {'LLM_STREAM_CONTENT_IDLE_SECONDS': raw}):
                with self.assertRaises(ValueError):
                    stream_content_idle_seconds()

    def test_stream_tool_args_idle_setting(self):
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(stream_tool_args_idle_seconds(), 120)
        with patch.dict('os.environ', {'LLM_STREAM_TOOL_ARGS_IDLE_SECONDS': '45'}):
            self.assertEqual(stream_tool_args_idle_seconds(), 45)
        for raw in ('0', '-1', 'nan', 'inf', 'bad'):
            with patch.dict('os.environ', {'LLM_STREAM_TOOL_ARGS_IDLE_SECONDS': raw}):
                with self.assertRaises(ValueError):
                    stream_tool_args_idle_seconds()

    def test_worker_capacity_uses_same_setting(self):
        # Inspect the assignment without importing/starting an ARQ worker.
        import ast
        from pathlib import Path
        tree = ast.parse((Path(__file__).parents[2] / 'app/worker.py').read_text())
        worker = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'WorkerSettings')
        assignment = next(n for n in worker.body if isinstance(n, ast.Assign)
                          and any(isinstance(t, ast.Name) and t.id == 'max_jobs' for t in n.targets))
        self.assertTrue(isinstance(assignment.value, ast.Call)
                        and assignment.value.func.id == 'batch_concurrency', 'worker.py: max_jobs')

    def test_dispatch_really_admits_six_threads(self):
        from app.services.workflow_item_dispatch import ItemTask, dispatch_items
        gate = threading.Barrier(6)
        entered = []
        def work(index):
            entered.append(index)
            gate.wait(timeout=2)
        def start(index, pool):
            return ItemTask(index, index, pool.submit(work, index))
        def observe(task, stopping=False):
            if not task.future.done():
                return False
            task.future.result()
            return True
        with patch.dict('os.environ', {}, clear=True):
            dispatch_items(range(6), concurrency=batch_concurrency(), start=start,
                           observe=observe, cancel=lambda *_: None, check=lambda: None)
        self.assertEqual(sorted(entered), list(range(6)))


class ContentStreamTests(unittest.TestCase):
    def read(self, response, idle=.05, tool_idle=None):
        metrics = {}
        with closing(content_lines(response, idle_seconds=idle, tool_idle_seconds=tool_idle,
                                   started=time.monotonic(), metrics=metrics)) as lines:
            result = list(lines)
        return result, metrics

    def scripted(self, events, *, stall=False, idle=.05, tool_idle=None, total=None, metrics=None):
        from app.llm import content_stream as stream
        response = ScriptedStream(events, stall=stall)
        metrics = {} if metrics is None else metrics
        with patch.object(stream, 'time', response), \
                patch.object(stream, 'queue', SimpleNamespace(Queue=lambda **_: response,
                                                            Empty=queue.Empty, Full=queue.Full)), \
                patch.object(stream, '_interrupt', side_effect=response.interrupt), \
                closing(content_lines(response, idle_seconds=idle, tool_idle_seconds=tool_idle,
                                      started=response.now, metrics=metrics,
                                      deadline=None if total is None else response.now + total)) as lines:
            try:
                return list(lines), metrics
            finally:
                lines.close()
                self.scripted_elapsed = response.now - 1000.0
                self.assertTrue(response.closed.is_set())
                self.assertTrue(response.reader_done.is_set())

    def test_blocked_read_is_aborted(self):
        response = FakeResponse([(0, event({'content': 'x'}))], stall=True)
        with self.assertRaises(ContentIdleTimeout):
            self.read(response)
        self.assertTrue(response.closed.is_set())
        self.assertTrue(response.reader_done.wait(.5))

    def test_heartbeats_and_empty_deltas_do_not_reset_deadline(self):
        events = [(0, event({'content': 'x'}))] + \
            [(.01, line) for line in (': ping', 'data: {}', event({}),
                                      'data: heartbeat', ': ping', ': ping', ': ping')]
        with self.assertRaisesRegex(ContentIdleTimeout, 'llm_stream_content_idle_timeout'):
            self.scripted(events)
        self.assertLess(self.scripted_elapsed, .3)

    def test_normal_stream_longer_than_idle_total_succeeds(self):
        lines, metrics = self.scripted([(.015, event({'content': 'x'})) for _ in range(8)] +
                                       [(0, 'data: [DONE]')])
        self.assertEqual(len(lines), 9)
        self.assertIsNotNone(metrics['first_content_ms'])
        self.assertGreaterEqual(metrics['max_content_gap_ms'], 10)

    def test_reasoning_and_arguments_are_content(self):
        lines, metrics = self.scripted([(.015, event(delta)) for delta in (
            {'reasoning_content': 'thinking'}, {'reasoning': 'more'},
            {'tool_calls': [{'id': 'call', 'function': {'name': 'test'}}]},
            {'tool_calls': [{'function': {'arguments': '{'}}]},
            {'tool_calls': [{'function': {'arguments': '}'}}]},
        )])
        self.assertEqual(len(lines), 5)
        self.assertIsNotNone(metrics['first_content_ms'])
        self.assertLess(metrics['first_content_ms'], 20)
        self.assertGreaterEqual(metrics['max_content_gap_ms'], 10)
        self.assertLess(metrics['max_content_gap_ms'], 20)

    def test_held_tool_arguments_wait_for_the_tool_limit(self):
        # Observed provider behaviour: reasoning streams, the call name arrives,
        # then the whole argument string comes after a long silent gap.
        lines, metrics = self.scripted([
            (0, event({'reasoning_content': 'thinking'})),
            (.01, event({'tool_calls': [{'id': 'call', 'function': {'name': 'submit'}}]})),
            (.15, event({'tool_calls': [{'function': {'arguments': '{"items": []}'}}]})),
            (0, 'data: [DONE]'),
        ], idle=.05, tool_idle=.5)
        self.assertEqual(len(lines), 4)
        self.assertGreaterEqual(metrics['max_content_gap_ms'], 140)

    def test_tool_limit_still_cuts_a_stalled_call(self):
        response = FakeResponse([(0, event({'tool_calls': [{'id': 'call', 'function': {'name': 'submit'}}]}))],
                                stall=True)
        started = time.monotonic()
        with self.assertRaises(ContentIdleTimeout):
            self.read(response, idle=.05, tool_idle=.2)
        self.assertGreaterEqual(time.monotonic() - started, .19)
        self.assertTrue(response.closed.is_set())

    def test_text_gap_keeps_the_short_limit_before_any_tool_call(self):
        with self.assertRaisesRegex(ContentIdleTimeout, 'llm_stream_content_idle_timeout'):
            self.scripted([(0, event({'reasoning_content': 'thinking'})),
                           (.15, event({'tool_calls': [{'id': 'call', 'function': {'name': 'submit'}}]}))],
                          idle=.05, tool_idle=.5)

    def test_an_overall_deadline_ends_a_stream_that_keeps_sending(self):
        with self.assertRaises(ContentIdleTimeout) as caught:
            self.scripted([(.02, event({'content': 'x'}))] * 100, idle=1, total=.2)
        self.assertEqual(str(caught.exception), 'llm_stream_deadline')
        self.assertLess(self.scripted_elapsed, 1)

    def test_no_first_content_also_times_out(self):
        metrics = {}
        with self.assertRaisesRegex(ContentIdleTimeout, 'llm_stream_content_idle_timeout'):
            self.scripted([(.01, ': ping')] * 10, metrics=metrics)
        self.assertIsNone(metrics['first_content_ms'])

    def test_audit_metrics_include_stalled_interval(self):
        metrics = {}
        with self.assertRaisesRegex(ContentIdleTimeout, 'llm_stream_content_idle_timeout'):
            self.scripted([(.005, event({'content': 'x'}))], stall=True, metrics=metrics)
        self.assertIsNotNone(metrics['first_content_ms'])
        self.assertGreaterEqual(metrics['max_content_gap_ms'], 49)

    def test_guarded_post_really_leaves_body_unread(self):
        from app.llm.provider_quota import guarded_post
        class Body(httpx.SyncByteStream):
            read = False
            def __iter__(self):
                self.read = True
                yield b'data: [DONE]\n'
        body = Body()
        transport = httpx.MockTransport(lambda req: httpx.Response(200, stream=body))
        with httpx.Client(transport=transport) as client, patch('app.llm.provider_quota.circuit', return_value=Mock()):
            response = guarded_post(client, 'https://provider.invalid/test', settings=SimpleNamespace(), stream=True)
            self.assertFalse(body.read)
            self.assertEqual(list(response.iter_lines()), ['data: [DONE]'])
            response.close()

    def test_stream_transport_preserves_quota_gate_and_closes_error(self):
        from app.llm.provider_quota import guarded_post, ProviderQuotaExhausted
        response = httpx.Response(402, json={'error': {'code': 'insufficient_quota'}})
        transport = httpx.MockTransport(lambda req: response)
        breaker = Mock()
        with httpx.Client(transport=transport) as client, patch('app.llm.provider_quota.circuit', return_value=breaker):
            with self.assertRaises(ProviderQuotaExhausted):
                guarded_post(client, 'https://provider.invalid/test', settings=SimpleNamespace(), stream=True)
        breaker.trip.assert_called_once()
        self.assertTrue(response.is_closed)

    def test_timeout_retries_immediately_and_audits_each_attempt(self):
        from app.services import general_task_service as svc
        stalled = FakeResponse([(0, event({'content': 'partial'}))], stall=True)
        normal = FakeResponse([(0, event({'content': 'done'}, 'stop')), (0, 'data: [DONE]')])
        settings = SimpleNamespace(llm_enabled=True, llm_mock_mode=False, llm_api_key='fixture',
            llm_temperature=.1, llm_top_p=.9, llm_max_tokens=1024, llm_reasoning_split=False,
            llm_enable_thinking=False, llm_retry_attempts=1, llm_retry_backoff_seconds=3,
            llm_timeout_seconds=90)
        target = SimpleNamespace(model_name='fixture', url='https://provider.invalid/test', api_key='',
                                 qwen36_thinking_mode='off', qwen36_thinking_source='test')
        with ExitStack() as stack:
            stack.enter_context(patch.dict('os.environ', {'LLM_STREAM_CONTENT_IDLE_SECONDS': '.05'}))
            stack.enter_context(patch.object(svc, 'get_settings', return_value=settings))
            stack.enter_context(patch('app.llm.registry_runtime.resolve_chat_completion_target', return_value=target))
            audit = stack.enter_context(patch('app.llm.registry_runtime.record_chat_completion_attempt'))
            post = stack.enter_context(patch.object(svc, 'guarded_post', side_effect=[stalled, normal]))
            started = time.monotonic()
            result = svc._call_llm_with_tools([{'role': 'user', 'content': 'fixture'}],
                                              [{'type': 'function', 'function': {'name': 'test'}}])
        self.assertEqual(result['content'], 'done')
        self.assertEqual(post.call_count, 2)
        self.assertLess(time.monotonic() - started, 1)
        self.assertTrue(stalled.closed.is_set())
        self.assertEqual(audit.call_count, 2)
        first, second = [call.kwargs for call in audit.call_args_list]
        self.assertIsInstance(first['error'], ContentIdleTimeout)
        self.assertIsNone(second['error'])
        self.assertEqual([first['retry_index'], second['retry_index']], [0, 1])
        self.assertEqual(first['logical_call_id'], second['logical_call_id'])
        self.assertGreaterEqual(first['generation_params']['stream_timing']['max_content_gap_ms'], 49)
        self.assertIsNotNone(second['generation_params']['stream_timing']['first_content_ms'])


class UpstreamTruncationTests(unittest.TestCase):
    def test_missing_finish_and_incomplete_arguments_use_small_batch_recovery(self):
        from app.services.general_task_service import _parse_stream_tool_response
        from app.services.tool_call_protocol import ToolCallProtocolError, build_tool_call_protocol_nudge
        for finish in (None, ''):
            text = event({'tool_calls': [{'id': 'call', 'function': {
                'name': 'append_table_rows', 'arguments': '{"rows":['}}]}, finish) + '\ndata: [DONE]'
            with self.assertRaises(ToolCallProtocolError) as caught:
                _parse_stream_tool_response(text, strip_think=False)
            self.assertEqual(caught.exception.reason_code, 'tool_call_incomplete_finish_reason')
            self.assertIn('分多次提交', build_tool_call_protocol_nudge(caught.exception))

    def test_invalid_json_without_truncation_signal_keeps_original_reason(self):
        from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response
        for args, finish, done in (('{bad}', None, True), ('{"x":', 'tool_calls', True),
                                   ('{"x":', None, False)):
            with self.assertRaises(ToolCallProtocolError) as caught:
                validate_tool_call_response({'finish_reason': finish, 'sse_done_seen': done,
                    'tool_calls': [{'id': 'call', 'function': {'name': 'test', 'arguments': args}}]})
            self.assertEqual(caught.exception.reason_code, 'tool_call_arguments_invalid_json')

    def test_complete_arguments_with_empty_finish_still_succeed(self):
        from app.services.tool_call_protocol import validate_tool_call_response
        result = validate_tool_call_response({'finish_reason': None, 'sse_done_seen': True,
            'tool_calls': [{'id': 'call', 'function': {'name': 'test', 'arguments': '{}'}}]})
        self.assertEqual(result['parsed_tool_args'], [{}])
