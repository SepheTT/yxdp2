import io
import logging
from pathlib import Path
import unittest

import httpx
import yaml

from app.services.agent_runtime_node_client import AgentRuntimeNodeClient, AgentRuntimeNodeError


class PollingLogNoiseTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.handler = logging.StreamHandler(self.output)
        self.loggers = [logging.getLogger('httpx'), logging.getLogger('app.services.agent_runtime_node_client')]
        self.levels = [item.level for item in self.loggers]
        self.filters = [list(item.filters) for item in self.loggers]
        for item in self.loggers:
            item.setLevel(logging.INFO)
            item.addHandler(self.handler)

    def tearDown(self):
        for item, level, filters in zip(self.loggers, self.levels, self.filters):
            item.removeHandler(self.handler)
            item.setLevel(level)
            item.filters[:] = filters

    def client(self, handler):
        return AgentRuntimeNodeClient(base_url='http://poll-test.invalid', service_token='x' * 32,
                                      client=httpx.Client(transport=httpx.MockTransport(handler)))

    def test_successful_polling_silent_including_stream(self):
        client = self.client(lambda request: httpx.Response(200, json={}))
        try:
            client.lookup_run('run')
            client.events('run', after_seq=17)
            client.live_events('run')
            self.assertEqual(self.output.getvalue(), '')
        finally:
            client.close()

    def test_non_polling_and_other_targets_remain_visible(self):
        client = self.client(lambda request: httpx.Response(200, json={}))
        try:
            client.create_session(session_id='session')
            client.lookup_session('session')
            with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200))) as other:
                other.get('http://other.invalid/internal/v1/runs/run/events')
            self.assertEqual(self.output.getvalue().count('HTTP Request:'), 3)
        finally:
            client.close()

    def test_non_2xx_logged_including_redirect_and_live(self):
        for status in (302, 401, 404, 500, 503):
            for live in (False, True):
                with self.subTest(status=status, live=live):
                    self.output.seek(0); self.output.truncate()
                    client = self.client(lambda request: httpx.Response(status, json={}))
                    try:
                        try:
                            client.live_events('run') if live else client.events('run')
                        except AgentRuntimeNodeError:
                            pass
                        self.assertIn(f'status={status}', self.output.getvalue())
                        self.assertIn('HTTP Request:', self.output.getvalue())
                    finally:
                        client.close()

    def test_request_failures_logged_without_exception_text(self):
        for error in (httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError,
                      httpx.TooManyRedirects, httpx.InvalidURL, RuntimeError):
            for live in (False, True):
                with self.subTest(error=error.__name__, live=live):
                    self.output.seek(0); self.output.truncate()
                    def fail(request):
                        if issubclass(error, httpx.RequestError):
                            raise error('private-transport-detail', request=request)
                        raise error('private-transport-detail')
                    client = self.client(fail)
                    try:
                        with self.assertRaises((AgentRuntimeNodeError, httpx.HTTPError, httpx.InvalidURL, RuntimeError)):
                            client.live_events('run') if live else client.events('run', after_seq=17)
                        output = self.output.getvalue()
                        self.assertIn('error_type=' + error.__name__, output)
                        self.assertNotIn('private-transport-detail', output)
                        self.assertNotIn('after_seq', output)
                    finally:
                        client.close()

    def test_response_decoding_failure_logged_after_success_receipt(self):
        for live in (False, True):
            with self.subTest(live=live):
                self.output.seek(0); self.output.truncate()
                client = self.client(lambda request: httpx.Response(
                    200, headers={'Content-Encoding': 'gzip'}, stream=httpx.ByteStream(b'invalid gzip')))
                try:
                    with self.assertRaises(httpx.DecodingError):
                        client.live_events('run') if live else client.events('run')
                    self.assertIn('error_type=DecodingError', self.output.getvalue())
                    self.assertNotIn('HTTP Request:', self.output.getvalue())
                finally:
                    client.close()

    def test_invalid_success_response_logged(self):
        for response in (httpx.Response(200, text='invalid-json'), httpx.Response(200, json=[])):
            self.output.seek(0); self.output.truncate()
            client = self.client(lambda request: response)
            try:
                with self.assertRaises(AgentRuntimeNodeError):
                    client.events('run')
                self.assertIn('agent_runtime_request_failed', self.output.getvalue())
            finally:
                client.close()

    def test_filter_idempotent_and_unknown_formats_fail_open(self):
        from app.services.agent_runtime_node_client import SuccessfulPollingFilter
        first = self.client(lambda request: httpx.Response(200, json={}))
        second = self.client(lambda request: httpx.Response(200, json={}))
        try:
            filters = [f for f in self.loggers[0].filters if isinstance(f, SuccessfulPollingFilter)
                       and f.base_url == 'http://poll-test.invalid']
            self.assertEqual(len(filters), 1)
            self.loggers[0].info('different format')
            self.loggers[0].warning('HTTP Request: %s %s "%s %d %s"', 'GET',
                                    'http://poll-test.invalid/internal/v1/runs/run/events', 'HTTP/1.1', 200, 'OK')
            self.assertIn('different format', self.output.getvalue())
            self.assertIn('HTTP Request:', self.output.getvalue())
        finally:
            first.close(); second.close()

    def test_production_log_retention_shared_by_both_services(self):
        root = Path(__file__).resolve().parents[3]
        compose = yaml.safe_load((root / 'docker-compose.prod.yml').read_text())
        expected = {'driver': 'json-file', 'options': {'max-size': '50m', 'max-file': '5'}}
        for service in ('backend', 'agent-runtime'):
            self.assertEqual(compose['services'][service]['logging'], expected)
