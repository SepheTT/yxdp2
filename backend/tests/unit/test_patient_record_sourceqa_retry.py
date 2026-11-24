"""Retry taxonomy plus isolated PostgreSQL scheduling and operator boundaries."""
from tests.support import test_env  # noqa: F401
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import logging
import tempfile
import unittest
from unittest.mock import patch

from app.services import patient_record_sourceqa_jobs as jobs
from app.services import patient_record_sourceqa_index as index
from tests.unit import test_patient_record_facts_storage as fixture
from tests.unit import test_patient_record_sourceqa_auto_index as auto_index
from scripts.ops import requeue_failed_record_indexes as ops


class ErrorClassification(unittest.TestCase):
    def test_specific_closed_codes_and_retryability(self):
        cases = {
            'PATIENT_RECORD_INDEX_STRUCTURE_CHANGED': True,
            'STRUCTURE_INPUT_CHANGED': True,
            'SNAPSHOT_VERSION_CHANGED': True,
            'SNAPSHOT_DIRECTORY_NOT_READY': True,
            'PATIENT_RECORD_CONTENT_CHANGED_RETRY': True,
            'PATIENT_RECORD_INDEX_EMBEDDING_UNAVAILABLE': True,
            'PATIENT_RECORD_INDEX_VECTOR_INCOMPLETE': True,
            'PATIENT_RECORD_INDEX_LEXICAL_INCOMPLETE': True,
            'PATIENT_RECORD_INDEX_WORKER_INTERRUPTED': True,
            'PATIENT_RECORD_RETRIEVAL_ENDPOINT_NOT_AUTHORIZED': False,
            'PATIENT_RECORD_INDEX_EMPTY': False,
            'SNAPSHOT_DIRECTORY_CORRUPT': False,
            'STRUCTURE_ARTIFACT_MISSING_OR_CORRUPT': False,
        }
        for code, retryable in cases.items():
            with self.subTest(code=code):
                self.assertEqual(jobs.failure(ValueError(code)), (code, retryable))

    def test_unknown_values_and_provider_messages_never_persist(self):
        for message in ('https://provider.example/?key=secret', 'patient text',
                        'PATIENT_RECORD_INDEX_STRUCTURE_CHANGED: secret',
                        'PATIENT_RECORD_INDEX_UNKNOWN_SECRET'):
            self.assertEqual(jobs.failure(ValueError(message)), ('PATIENT_RECORD_INDEX_INVALID_INPUT', False))
        self.assertEqual(jobs.failure(PermissionError('secret')), ('PATIENT_RECORD_INDEX_ACCESS_DENIED', False))
        self.assertEqual(jobs.failure(ConnectionError('secret')), ('PATIENT_RECORD_INDEX_IO_UNAVAILABLE', True))
        self.assertEqual(jobs.failure(TimeoutError('secret')), ('PATIENT_RECORD_INDEX_TIMEOUT', True))

    def test_changed_content_and_interruptions_spend_bounded_attempts(self):
        for code in ('PATIENT_RECORD_INDEX_STRUCTURE_CHANGED', 'STRUCTURE_INPUT_CHANGED',
                     'SNAPSHOT_DIRECTORY_NOT_READY', 'PATIENT_RECORD_CONTENT_CHANGED_RETRY',
                     'PATIENT_RECORD_INDEX_EMBEDDING_UNAVAILABLE', 'PATIENT_RECORD_INDEX_WORKER_INTERRUPTED'):
            for attempt in range(1, jobs.ATTEMPTS + 1):
                with self.subTest(code=code, attempt=attempt):
                    _, _, write = auto_index.Work().run_job(ValueError(code), attempt)
                    status, stored_code, _, _ = write.call_args.args[2]
                    self.assertEqual(status, 'pending' if attempt < jobs.ATTEMPTS else 'failed')
                    self.assertEqual(stored_code, code)

    def test_execute_requires_exact_uuid_allowlist_before_connecting(self):
        for args in (['--execute'], ['--execute', '--version', '*'], ['--version', 'private text']):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit), patch.object(ops, 'inspect_failed') as scan:
                ops.main(args)
            scan.assert_not_called()


class RetryPostgres(fixture.FactStorageTests):
    def setUp(self):
        super().setUp()
        temporary = tempfile.TemporaryDirectory(prefix='record-index-retry-')
        self.addCleanup(temporary.cleanup)
        env = patch.dict('os.environ', DOCUMENT_IR_STORAGE_ROOT=temporary.name)
        env.start(); self.addCleanup(env.stop)
        self.previous_logging_disable = logging.root.manager.disable
        self.addCleanup(logging.disable, self.previous_logging_disable)
        patcher = patch.object(jobs, 'get_conn', self.connection)
        patcher.start(); self.addCleanup(patcher.stop)

    def failed(self, *, attempts=3, code='PATIENT_RECORD_INDEX_BUILD_FAILED', changed=False):
        version, run, _ = self.create_facts()
        with self.connection() as conn:
            conn.execute("""UPDATE patient_record_sourceqa_indexes SET status='failed',attempts=%s,
                error_code=%s,projection_id=CASE WHEN %s THEN 'old' ELSE projection_id END,
                updated_at=now()-interval '1 hour' WHERE version_id=%s""", (attempts, code, changed, version))
        return version

    def row(self, version):
        with self.connection() as conn:
            return index.index_row(conn, version)

    def candidates(self, *, full=False):
        found = []
        after = ''
        while True:
            page = [r['version_id'] for r in jobs.pending(full=full, after=after)]
            if not page or (after and page[0] <= after):
                return found
            found.extend(page)
            after = page[-1]

    def test_unreadable_preparation_creates_failed_row_then_fast_scan_waits_for_structure(self):
        version, _, _ = self.create_facts()
        with self.connection() as conn:
            conn.execute('DELETE FROM patient_record_sourceqa_indexes WHERE version_id=%s', (version,))
        self.assertIn(version, self.candidates())
        with patch.object(index, 'index_context', side_effect=ValueError('PATIENT_RECORD_NOT_READABLE')):
            jobs.prepare_index(version)
        row = self.row(version)
        self.assertEqual((row['status'], row['error_code'], row['chunk_count'], row['attempts']),
                         ('failed', 'PATIENT_RECORD_NOT_READABLE', 0, 0))
        self.assertEqual(row['projection_id'], 'pr-sourceqa-prepare-failed')
        self.assertNotIn(version, self.candidates())
        self.assertIn(version, self.candidates(full=True))
        self.assertIsNone(jobs.claim(version))

        # Material can be repaired without changing the record or parse identity.
        with self.connection() as conn:
            conn.execute("""UPDATE patient_record_structures SET updated_at=
                (SELECT (updated_at + interval '1 second')::text FROM patient_record_sourceqa_indexes WHERE version_id=%s)
                WHERE version_id=%s""", (version, version))
        self.assertIn(version, self.candidates())
        jobs.prepare_index(version)
        rebuilt = self.row(version)
        self.assertEqual((rebuilt['status'], rebuilt['error_code'], rebuilt['attempts']), ('pending', None, 0))
        self.assertNotEqual(rebuilt['projection_id'], row['projection_id'])
        self.assertEqual(jobs.claim(version)['attempts'], 1)

    def test_unreadable_preparation_updates_existing_pending_row_only_after_recheck(self):
        version, _, _ = self.create_facts()
        with self.connection() as conn:
            conn.execute("""UPDATE patient_record_sourceqa_indexes SET attempts=2,
                lease_token='synthetic', lease_until=1 WHERE version_id=%s""", (version,))
        with patch.object(index, 'index_context', side_effect=TimeoutError('synthetic timeout')):
            with self.assertRaises(TimeoutError):
                jobs.prepare_index(version)
        pending_row = self.row(version)
        self.assertEqual((pending_row['status'], pending_row['attempts']), ('pending', 2))
        with patch.object(index, 'index_context', side_effect=ValueError('PATIENT_RECORD_NOT_READABLE')):
            jobs.prepare_index(version)
        failed = self.row(version)
        self.assertEqual((failed['status'], failed['lease_token'], failed['lease_until']), ('failed', None, 0))
        self.assertNotIn(version, self.candidates())

    def test_terminal_preparation_preserves_complete_index_until_structure_is_newer(self):
        version, _, _ = self.create_facts()
        with self.connection() as conn:
            conn.execute("""UPDATE patient_record_sourceqa_indexes
                SET status='complete',chunk_count=1,updated_at=now() WHERE version_id=%s""", (version,))
        before = self.row(version)
        self.assertIn(version, self.candidates(full=True))
        with patch.object(index, 'index_context', side_effect=ValueError('SNAPSHOT_UNIT_CORRUPT')):
            jobs.prepare_index(version)
            self.assertEqual(self.row(version), before)
            with self.connection() as conn:
                conn.execute("""UPDATE patient_record_sourceqa_indexes
                    SET updated_at=now()-interval '1 hour' WHERE version_id=%s""", (version,))
            self.assertIn(version, self.candidates())
            jobs.prepare_index(version)
        failed = self.row(version)
        self.assertEqual((failed['status'], failed['error_code']), ('failed', 'SNAPSHOT_UNIT_CORRUPT'))
        self.assertNotIn(version, self.candidates())

    def test_hourly_prepare_leaves_current_failed_placeholder_timestamp(self):
        version, _, _ = self.create_facts()
        with patch.object(index, 'index_context', side_effect=ValueError('PATIENT_RECORD_NOT_READABLE')):
            jobs.prepare_index(version)
            receipt = self.row(version)
            self.assertEqual(receipt['status'], 'failed')
            self.assertIn(version, self.candidates(full=True))
            jobs.prepare_index(version)
            self.assertEqual(self.row(version), receipt)
            with self.connection() as conn:
                conn.execute("""UPDATE patient_record_sourceqa_indexes
                    SET updated_at=now()-interval '1 hour' WHERE version_id=%s""", (version,))
            self.assertIn(version, self.candidates())
            jobs.prepare_index(version)
        self.assertGreater(self.row(version)['updated_at'], receipt['updated_at'])
        self.assertNotIn(version, self.candidates())

    def test_scan_and_prepare_changed_failure_resets_budget_including_access_failure(self):
        for code in ('PATIENT_RECORD_INDEX_BUILD_FAILED', 'PATIENT_RECORD_RETRIEVAL_ENDPOINT_NOT_AUTHORIZED'):
            version = self.failed(changed=True, code=code)
            self.assertIn(version, self.candidates())
            jobs.prepare_index(version)
            row = self.row(version)
            self.assertEqual((row['status'], row['attempts'], row['error_code']), ('pending', 0, None))
            self.assertNotEqual(row['projection_id'], 'old')

    def test_unchanged_failure_stays_terminal_even_if_structure_timestamp_or_collection_changes(self):
        version = self.failed()
        before = self.row(version)
        with self.connection() as conn:
            conn.execute("UPDATE patient_record_sourceqa_indexes SET collection_name='old' WHERE version_id=%s", (version,))
        for full in (False, True):
            self.assertIn(version, self.candidates(full=full))
            jobs.prepare_index(version)
            row = self.row(version)
            self.assertEqual((row['status'], row['attempts'], row['updated_at']),
                             ('failed', 3, before['updated_at']))

    def test_hourly_scan_detects_changed_version_without_new_structure_timestamp(self):
        version = self.failed()
        with self.connection() as conn:
            conn.execute('UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s', (version,))
            conn.execute('UPDATE patient_record_sourceqa_indexes SET updated_at=now() WHERE version_id=%s', (version,))
        self.assertNotIn(version, self.candidates())
        self.assertIn(version, self.candidates(full=True))
        jobs.prepare_index(version)
        self.assertEqual(self.row(version)['status'], 'pending')

    def test_interrupted_failed_row_preserves_remaining_budget(self):
        for attempt in (1, 2, 3):
            version = self.failed(attempts=attempt, code='PATIENT_RECORD_INDEX_WORKER_INTERRUPTED')
            # Older structure: only the interruption predicate can select it.
            with self.connection() as conn:
                conn.execute('UPDATE patient_record_sourceqa_indexes SET updated_at=now() WHERE version_id=%s', (version,))
            selected = self.candidates()
            self.assertEqual(version in selected, attempt < jobs.ATTEMPTS)
            jobs.prepare_index(version)
            row = self.row(version)
            self.assertEqual(row['attempts'], attempt)
            self.assertEqual(row['status'], 'pending' if attempt < jobs.ATTEMPTS else 'failed')

    def test_expired_running_lease_obeys_limit_and_old_owner_cannot_claim(self):
        for attempt in (1, 2, 3):
            version = self.failed(attempts=attempt)
            with self.connection() as conn:
                conn.execute("""UPDATE patient_record_sourceqa_indexes SET status='running',
                    lease_token='old',lease_until=0 WHERE version_id=%s""", (version,))
            jobs.prepare_index(version)
            row = self.row(version)
            self.assertEqual(row['status'], 'pending' if attempt < jobs.ATTEMPTS else 'failed')
            self.assertEqual(row['attempts'], attempt)
            claim = jobs.claim(version)
            if attempt < jobs.ATTEMPTS:
                self.assertEqual(claim['attempts'], attempt+1)
                self.assertNotEqual(claim['lease_token'], 'old')
            else:
                self.assertIsNone(claim)

    def run_ops(self, args):
        from app.core import database
        output = io.StringIO()
        with patch.object(database, 'get_conn', self.connection), redirect_stdout(output):
            self.assertEqual(ops.main(args), 0)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_dry_run_writes_nothing_and_only_emits_safe_metadata(self):
        version = self.failed(code='unsafe patient text https://secret')
        before = self.row(version)
        data = self.run_ops([])  # default invocation lists all failed rows, read-only
        self.assertEqual(self.row(version), before)
        self.assertGreaterEqual(data[0]['count'], 1)
        self.assertNotIn('unsafe', json.dumps(data))
        self.assertNotIn('_snapshot', json.dumps(data))
        self.assertFalse(next(r for r in data[0]['rows'] if r['version_id'] == version)['projection_changed'])

    def test_execute_only_selected_failed_rows_and_clear_lease(self):
        selected = self.failed()
        unselected = self.failed()
        complete = self.failed()
        pending = self.failed()
        with self.connection() as conn:
            conn.execute("UPDATE patient_record_sourceqa_indexes SET status='complete' WHERE version_id=%s", (complete,))
            conn.execute("UPDATE patient_record_sourceqa_indexes SET status='pending' WHERE version_id=%s", (pending,))
        untouched = {v:self.row(v) for v in (unselected, complete, pending)}
        data = self.run_ops(['--execute', '--version', selected, '--version', complete, '--version', pending])
        self.assertEqual(data[-1], dict(selected=3, requeued=1, skipped=2))
        row = self.row(selected)
        self.assertEqual((row['status'], row['attempts'], row['error_code'], row['lease_token'], row['lease_until']),
                         ('pending', 0, None, None, 0))
        for version, before in untouched.items():
            self.assertEqual(self.row(version), before)

    def test_operator_cas_rejects_changed_status_or_input(self):
        for change in ('status', 'input'):
            version = self.failed()
            with self.connection() as conn:
                item = ops.inspect_failed(conn, [version])[0]
            with self.connection() as conn:
                if change == 'status':
                    conn.execute("UPDATE patient_record_sourceqa_indexes SET status='complete' WHERE version_id=%s", (version,))
                else:
                    conn.execute('UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s', (version,))
            with self.connection() as conn:
                self.assertFalse(ops.requeue(conn, item))


for name in dir(fixture.FactStorageTests):
    if name.startswith('test_'):
        setattr(RetryPostgres, name, None)
