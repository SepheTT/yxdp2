"""Real spawn workers and synthetic HTTP: shared repair budget and atomicity."""
from tests.support import test_env  # noqa: F401
import base64
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import multiprocessing
import os
from pathlib import Path
import sys
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import fitz
from pypdf import PdfReader
from app.core.config import get_settings
from app.parsing import vlm_ocr_parser as parser


class OcrTableRepairConcurrencyTests(unittest.TestCase):
    def setUp(self):
        main = sys.modules['__main__']
        if getattr(main, '__file__', None) and not Path(main.__file__).is_file():
            self.enterContext(patch.object(main, '__file__', None))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'synthetic.pdf'
        with fitz.open() as doc:
            for page in range(8):
                doc.new_page().insert_text((30, 30), f'PAGE_{page+1}')
            doc.save(self.path)
        self.state = {'active': 0, 'maximum': 0, 'calls': [], 'finished': [],
                      'delay': .06, 'fail_page': None, 'invalid_page': None,
                      'retry_page': None, 'retry_seen': False, 'await_peak': None}
        state, lock = self.state, threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                pdf = PdfReader(io.BytesIO(base64.b64decode(body['file'].split(',', 1)[1])))
                texts = [p.extract_text().strip() for p in pdf.pages]
                kind = json.loads(self.headers.get('X-Trace-Context', '{}')).get('ocr_call_kind')
                repair = kind == 'table_repair'
                physical = int(texts[0].split('_')[1])
                with lock:
                    state['active'] += 1
                    state['maximum'] = max(state['maximum'], state['active'])
                    state['calls'].append((kind, physical, len(texts)))
                    retry = repair and physical == state['retry_page'] and not state['retry_seen']
                    state['retry_seen'] |= retry
                # Opt-in rendezvous: hold early repair calls until the expected peak is
                # reached so slow worker start-up on a busy machine cannot hide real
                # concurrency. If the code under test allows fewer concurrent calls, the
                # peak never arrives, the wait times out, and the maximum assertion still
                # fails. Primary calls are never held: there is only one per group, so
                # they cannot reach the peak alone, and holding them would only stall
                # every run until the deadline before their repairs could start.
                target = state['await_peak']
                if target and repair:
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        with lock:
                            if state['maximum'] >= target:
                                break
                        time.sleep(.01)
                try:
                    time.sleep(state['delay'] * (4 if repair and physical == 1 else 1))
                    if repair and (physical == state['fail_page'] or retry):
                        self.send_response(503 if retry else 504)
                        self.send_header('Content-Type', 'application/json')
                        self.send_header('Retry-After', '0')
                        self.end_headers()
                        self.wfile.write(json.dumps({'error': {'retryable': bool(retry)}}).encode())
                        return
                    invalid = repair and physical == state['invalid_page']
                    tables = [{'item_id': f'table-{i}', 'page_idx': i, 'type': 'table',
                               'order_index': 0, 'content': {'html':
                               f'<table><tr><td>{text}</td></tr></table>' if repair and not invalid
                               else '<table></table>'}}
                              for i, text in enumerate(texts)]
                    pages = [{'page_idx': i, 'items': [table]} for i, table in enumerate(tables)]
                    response = {'md_results': '\n\n'.join(texts), 'data_info': {'num_pages': len(texts)},
                        'layout_details': [[{'index': 0, 'content': text, 'label': 'text'}] for text in texts],
                        'structured_content': {'schema_version': 'mineru_structured_content/v1',
                            'pagination_trusted': True, 'pages': pages, 'tables': tables}}
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps(response).encode())
                    with lock:
                        state['finished'].append((kind, physical))
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with lock:
                        state['active'] -= 1

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        settings = replace(get_settings(), vlm_ocr_enabled=True, vlm_ocr_internal_token="synthetic",
            vlm_ocr_api_base=f'http://127.0.0.1:{server.server_port}/api/paas/v4',
            vlm_ocr_max_pages=100, vlm_ocr_retry_local_timeout=False)
        self.enterContext(patch.object(parser, 'get_settings', return_value=settings))
        self.enterContext(patch.dict(os.environ, {'VLM_OCR_BATCH_MAX_PAGES': '4',
            'VLM_OCR_BATCH_CONCURRENCY': '3', 'TEST_REDIS_URL': os.environ['REDIS_URL']}))

    def parse(self, **kwargs):
        return parser.parse_pdf_with_vlm(self.path, force_all_pages=True, **kwargs)

    def test_overlapping_groups_share_budget_and_restore_page_order(self):
        self.state['await_peak'] = 3
        result = self.parse(check_cancelled=lambda: None)
        self.assertEqual(self.state['maximum'], 3)
        self.assertEqual(len(self.state['calls']), 10)
        repairs = [p for kind, p in self.state['finished'] if kind == 'table_repair']
        self.assertNotEqual(repairs[0], 1)
        self.assertEqual([p['text'] for p in result.pages], [f'PAGE_{i+1}' for i in range(8)])
        content = result.metadata['structured_content']
        self.assertEqual([p['page_idx'] for p in content['pages']], list(range(8)))
        self.assertEqual([p['page_idx'] for p in content['tables']], list(range(8)))
        events = content['structured_repair_events']
        self.assertEqual([e['page_numbers'] for e in events], [[0, 1, 2, 3], [4, 5, 6, 7]])
        self.assertTrue(all(e['success'] for e in events))
        self.assertTrue(parser._structured_table_contract(content)['valid'])

    def test_concurrency_one_remains_serial(self):
        with patch.dict(os.environ, {'VLM_OCR_BATCH_CONCURRENCY': '1'}):
            result = self.parse(check_cancelled=lambda: None)
        self.assertEqual(self.state['maximum'], 1)
        self.assertEqual(result.ocr_pages, 8)

    def test_concurrency_four_is_shared_across_groups(self):
        self.state['await_peak'] = 4
        with patch.dict(os.environ, {'VLM_OCR_BATCH_CONCURRENCY': '4'}):
            result = self.parse(check_cancelled=lambda: None)
        self.assertEqual(self.state['maximum'], 4)
        self.assertEqual(result.ocr_pages, 8)
        self.assertEqual(len(self.state['calls']), 10)

    def test_cleanup_error_preserves_result_and_releases_all_slots(self):
        budget = threading.BoundedSemaphore(3)
        original_unlink = Path.unlink
        def unlink(path, *args, **kwargs):
            if path.parent.name.startswith('ocr-table-repairs-'):
                raise OSError('synthetic cleanup error')
            return original_unlink(path, *args, **kwargs)
        original_write = parser._write_ocr_batch_pdf
        def write(doc, indices, path):
            if indices == [0]:
                raise ValueError('synthetic prepare error')
            return original_write(doc, indices, path)
        with fitz.open(self.path) as doc, \
             patch.object(parser, '_OCR_REQUEST_BUDGET', budget), \
             patch.object(parser, '_ocr_prepared_batch', return_value=parser._OcrBatchOutput(['repaired'])), \
             patch.object(Path, 'unlink', new=unlink), \
             patch.object(parser, '_write_ocr_batch_pdf', side_effect=write):
            outputs = parser._collect_structured_repairs(doc, list(range(8)), list(range(5)), None)
        self.assertIsInstance(outputs[0], ValueError)
        self.assertTrue(all(outputs[i].texts == ['repaired'] for i in range(1, 5)))
        self.assertTrue(all(budget.acquire(blocking=False) for _ in range(3)))
        self.assertFalse(budget.acquire(blocking=False))
        for _ in range(3):
            budget.release()

    def test_request_failure_keeps_group_and_primary_text(self):
        self.state['fail_page'] = 2
        result = self.parse(check_cancelled=lambda: None)
        self.assertEqual(result.ocr_pages, 8)
        content = result.metadata['structured_content']
        events = content['structured_repair_events']
        self.assertFalse(events[0]['success'])
        self.assertEqual(events[0]['reason'], 'single_page_table_repair_request_failed')
        self.assertTrue(events[1]['success'])
        self.assertTrue(all(t['content']['html'] == '<table></table>' for t in content['tables'][:4]))
        self.assertTrue(all('single-page:' in t['item_id'] for t in content['tables'][4:]))
        self.assertEqual(sum(kind == 'table_repair' and p == 2 for kind, p, _ in self.state['calls']), 1)
        self.assertLessEqual(self.state['maximum'], 3)

    def test_invalid_output_wins_over_later_request_failure_in_original_order(self):
        self.state['invalid_page'], self.state['fail_page'] = 1, 2
        result = self.parse(check_cancelled=lambda: None)
        event = result.metadata['structured_content']['structured_repair_events'][0]
        self.assertFalse(event['success'])
        self.assertEqual(event['reason'], 'single_page_table_repair_failed')
        self.assertEqual(event['retry_page_count'], 4)
        self.assertEqual(event['repair_http_attempt_limit'], 16)

    def test_retry_budget_is_unchanged(self):
        self.state['retry_page'] = 2
        result = self.parse(check_cancelled=lambda: None)
        self.assertTrue(all(e['success'] for e in result.metadata['structured_content']['structured_repair_events']))
        self.assertEqual(sum(kind == 'table_repair' and p == 2 for kind, p, _ in self.state['calls']), 2)
        self.assertEqual(len(self.state['calls']), 11)
        self.assertLessEqual(self.state['maximum'], 3)

    def test_cancel_during_repairs_joins_children_and_removes_pdfs(self):
        self.state['delay'] = .5
        repair_count = lambda: sum(kind == 'table_repair' for kind, _, _ in self.state['calls'])
        def cancelled():
            if repair_count() >= 2:
                raise RuntimeError('cancelled_by_test')
        # Observe only this test's temp root; other processes share the system one.
        private = Path(tempfile.mkdtemp(prefix='ocr-repair-test-'))
        self.addCleanup(shutil.rmtree, private, True)
        with patch.object(tempfile, 'tempdir', str(private)):
            with self.assertRaisesRegex(RuntimeError, 'cancelled_by_test'):
                self.parse(check_cancelled=cancelled)
        self.assertFalse(multiprocessing.active_children())
        self.assertLessEqual(repair_count(), 3)
        self.assertEqual(list(private.glob('ocr-batches-*')), [])
        self.assertEqual(len(list(Path(self.temp.name).iterdir())), 1)

    def test_timeout_during_repairs_joins_children_and_removes_pdfs(self):
        # Core batches (one delay each) finish well inside the deadline even under a
        # loaded parallel suite; a page-1 repair (4x delay) always outlasts it.
        self.state['delay'] = 1.5
        private = Path(tempfile.mkdtemp(prefix='ocr-repair-test-'))
        self.addCleanup(shutil.rmtree, private, True)
        started = time.monotonic()
        # The deadline must outlast worker start-up under a loaded (parallel) suite,
        # or it fires before any repair starts; 2.5s flaked with 4 test processes.
        deadline = 6
        with patch.object(parser, '_OCR_TOTAL_TIMEOUT_SECONDS', deadline), patch.object(tempfile, 'tempdir', str(private)):
            with self.assertRaisesRegex(TimeoutError, 'ocr_parse_total_timeout'):
                self.parse(check_cancelled=lambda: None)
        self.assertTrue(any(kind == 'table_repair' for kind, _, _ in self.state['calls']))
        self.assertLess(time.monotonic() - started, deadline + 2.5)
        self.assertFalse(multiprocessing.active_children())
        self.assertEqual(list(private.glob('ocr-batches-*')), [])

    def test_only_caller_thread_uses_pymupdf(self):
        owner = threading.get_ident()
        original = parser._write_ocr_batch_pdf
        original_open = fitz.open
        def open_doc(*args, **kwargs):
            self.assertEqual(threading.get_ident(), owner)
            return original_open(*args, **kwargs)
        threads = []
        def prepare(*args):
            threads.append(threading.get_ident())
            return original(*args)
        # Direct one-batch path exercises real threaded requests without spawn.
        with patch.dict(os.environ, {'VLM_OCR_BATCH_MAX_PAGES': '8'}), \
             patch.object(parser, '_write_ocr_batch_pdf', side_effect=prepare), \
             patch.object(fitz, 'open', side_effect=open_doc):
            # Force direct repair call, since C>1 normally uses child processes.
            with fitz.open(self.path) as doc:
                output = parser._ocr_batch(doc, list(range(8)), self.path)
        self.assertEqual(threads, [owner] * 9)
        self.assertTrue(parser._structured_table_contract(output.structured_content)['valid'])
        self.assertEqual(self.state['maximum'], 3)
