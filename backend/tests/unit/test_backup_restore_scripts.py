"""Run shell functions with synthetic files/command doubles; never run Docker."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.unit.test_document_deployment_closeout import shell_function, run_shell, ROOT


class BackupRestoreScriptsTests(unittest.TestCase):
    def run_backup(self, root, failure=''):
        """Run the real main/pipefail; replace service calls, never run Docker."""
        script = (ROOT / 'scripts/backup.sh').read_text().splitlines()[1] + '\n'
        script += shell_function('scripts/backup.sh', 'main') + '''
parse_args() { :; }
ensure_prereqs() { :; }
load_env() { :; }
ensure_directories() { :; }
cleanup_on_exit() { :; }
wait_for_service_state() { :; }
stop_application_layer() { :; }
start_application_layer() { touch "$ROOT_DIR/restarted"; }
cleanup_old_backups() { :; }
backup_qdrant() { :; }
backup_redis() { :; }
write_manifest() { touch "$1/manifest.json"; }
compose() {
  if [[ "$*" == *'pg_dump -h 127.0.0.1 -U postgres pharmacy_review' ]]; then
    cat "$ROOT_DIR/input.sql"
    [[ "$FAIL_COMMAND" != pg_dump ]]
  fi
}
tar() {
  if [[ "$FAIL_COMMAND" == tar ]]; then
    printf partial-tar
    return 22
  fi
  command tar "$@"
}
gzip() {
  # Both streams must explicitly request the fast level and still be real gzip.
  [[ "$*" == -1 ]] || return 97
  local count=0
  [[ ! -f "$ROOT_DIR/gzip-calls" ]] || read -r count < "$ROOT_DIR/gzip-calls"
  count=$((count + 1))
  printf '%s\\n' "$count" > "$ROOT_DIR/gzip-calls"
  if [[ "$FAIL_COMMAND" == "gzip-$count" ]]; then
    cat >/dev/null
    return 23
  fi
  command gzip "$@"
}
main
'''
        return run_shell(script, ROOT_DIR=str(root), STORAGE_HOST_PATH=str(root / 'custom storage'),
                         BACKUP_TRACK_FILE=str(root / 'last-backup'), CONTENT_STATE_RECEIPT='',
                         POSTGRES_PASSWORD='synthetic', DB_ONLY='false', FAIL_COMMAND=failure)

    def backup_fixture(self, root):
        (root / 'input.sql').write_bytes(b'-- frozen SQL\nSELECT 1;\n')
        storage = root / 'custom storage'
        (storage / 'new-namespace/empty directory').mkdir(parents=True)
        (storage / '.hidden').write_bytes(b'hidden')
        (storage / 'new-namespace/file with spaces').write_bytes(b'content')
        (storage / 'link').symlink_to('new-namespace/file with spaces')
        os.link(storage / '.hidden', storage / 'hardlink')
        return storage

    def test_fast_gzip_streams_are_readable_by_existing_restore_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.backup_fixture(root)
            result = self.run_backup(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            backup = Path((root / 'last-backup').read_text().strip())
            sql = subprocess.run(['gunzip', '-c', str(backup / 'postgres.sql.gz')], capture_output=True)
            self.assertEqual(sql.returncode, 0, sql.stderr)
            self.assertEqual(sql.stdout, (root / 'input.sql').read_bytes())
            for name in ('postgres.sql.gz', 'storage.tar.gz'):
                checked = subprocess.run(['gzip', '-t', str(backup / name)], capture_output=True)
                self.assertEqual(checked.returncode, 0, checked.stderr)
            source = shell_function('scripts/restore.sh', 'main')
            start = source.index('  if [[ -f "$RESTORE_DIR/storage.tar.gz" ]]')
            block = source[start:source.index('\n  fi', start) + len('\n  fi')]
            destination = root / 'restored storage'
            destination.mkdir()
            (destination / 'stale').write_text('remove')
            restored = run_shell(shell_function('scripts/restore.sh', 'clear_storage_paths') + '\n' + block,
                                 ROOT_DIR=str(root / 'project'), RESTORE_DIR=str(backup),
                                 STORAGE_HOST_PATH=str(destination))
            self.assertEqual(restored.returncode, 0, restored.stderr)
            self.assertFalse((destination / 'stale').exists())
            self.assertTrue((destination / 'new-namespace/empty directory').is_dir())
            self.assertEqual((destination / '.hidden').read_bytes(), b'hidden')
            self.assertEqual((destination / 'new-namespace/file with spaces').read_bytes(), b'content')
            self.assertEqual(os.readlink(destination / 'link'), 'new-namespace/file with spaces')
            self.assertEqual((destination / '.hidden').stat().st_ino, (destination / 'hardlink').stat().st_ino)
            self.assertFalse((destination / 'custom storage').exists())

    def test_compression_pipeline_failures_never_publish_success(self):
        for failure in ('pg_dump', 'tar', 'gzip-1', 'gzip-2'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                self.backup_fixture(root)
                result = self.run_backup(root, failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((root / 'last-backup').exists())
                self.assertFalse(list(root.glob('backups/*/manifest.json')))
                self.assertFalse((root / 'restarted').exists())
                self.assertNotIn('备份完成', result.stdout)

    def test_gzip_rejects_truncated_stream_and_bad_crc(self):
        compressed = gzip.compress(b'frozen backup content\n' * 10, compresslevel=1)
        bad_crc = bytearray(compressed)
        bad_crc[-8] ^= 1
        for name, data in (('truncated', compressed[:-4]), ('bad-crc', bad_crc)):
            with self.subTest(kind=name), tempfile.TemporaryDirectory() as temp:
                archive = Path(temp) / 'backup.gz'
                archive.write_bytes(data)
                result = subprocess.run(['gzip', '-t', str(archive)], capture_output=True)
                self.assertNotEqual(result.returncode, 0)

    def test_shell_syntax(self):
        for path in ('scripts/backup.sh', 'scripts/restore.sh', 'scripts/lib/backup-restore-compose.sh'):
            result = subprocess.run(['bash', '-n', str(ROOT / path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_qdrant_backup_cleans_snapshot_after_download_attempt(self):
        source = shell_function('scripts/backup.sh', 'backup_qdrant')
        source = source.replace('Path("/backup")', 'Path(os.environ["SNAPSHOT_BACKUP_ROOT"])')
        script = source + '''
compose() { { cat "$QDRANT_STUB"; cat; } | "$TEST_PYTHON" -; }
backup_qdrant "$SNAPSHOT_BACKUP_ROOT"
'''
        stub = '''
import http.client
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import urllib.request

def urlopen(req, timeout):
    print(req.method, req.selector)
    failure = os.environ['QDRANT_FAILURE']
    if req.selector == '/collections':
        result = {'collections': [{'name': 'documents'}]}
    elif req.method == 'POST':
        result = {'name': 'daily snapshot.snapshot', **json.loads(os.environ['QDRANT_SNAPSHOT_META'])}
    elif req.method == 'GET':
        if failure in ('download', 'both'):
            raise OSError('synthetic download failure')
        if failure == 'truncated':
            socket = SimpleNamespace(makefile=lambda *args: io.BytesIO(
                b'HTTP/1.1 200 OK\\r\\nContent-Length: 10\\r\\n\\r\\nabc'))
            response = http.client.HTTPResponse(socket)
            response.begin()
            return response
        return io.BytesIO(b'snapshot bytes')
    else:
        assert req.method == 'DELETE'
        file = Path(os.environ['SNAPSHOT_BACKUP_ROOT']) / 'documents/daily snapshot.snapshot'
        if failure not in ('download', 'both'):
            assert file.read_bytes() == (b'abc' if failure == 'truncated' else b'snapshot bytes')
        if failure in ('delete', 'both'):
            raise OSError('synthetic delete failure')
        result = True
    return io.BytesIO(json.dumps({'result': result}).encode())

urllib.request.urlopen = urlopen
'''
        metadata = {'size': len(b'snapshot bytes'), 'checksum': 'fake-checksum'}
        cases = [
            ('none', metadata, None),
            ('delete', metadata, None),
            ('download', metadata, 'OSError: synthetic download failure'),
            ('both', metadata, 'OSError: synthetic download failure'),
            ('truncated', {'size': 10}, 'size mismatch: expected 10, got 3'),
            ('checksum_ok', {'checksum': hashlib.sha256(b'snapshot bytes').hexdigest()}, None),
            ('checksum_mismatch', {'checksum': 'fake-checksum'}, 'checksum mismatch'),
            ('no_metadata', {}, None),
        ]
        for failure, snapshot_meta, expected_error in cases:
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                stub_file = root / 'qdrant-stub.py'
                stub_file.write_text(stub)
                backup = root / 'backup'
                result = run_shell(script, QDRANT_STUB=str(stub_file), TEST_PYTHON=sys.executable,
                                   SNAPSHOT_BACKUP_ROOT=str(backup), QDRANT_FAILURE=failure,
                                   QDRANT_SNAPSHOT_META=json.dumps(snapshot_meta))
                snapshot = '/collections/documents/snapshots/daily%20snapshot.snapshot'
                self.assertEqual(result.stdout.splitlines(), [
                    'GET /collections', 'POST /collections/documents/snapshots?wait=true',
                    f'GET {snapshot}', f'DELETE {snapshot}?wait=true',
                ])
                if failure in ('delete', 'both'):
                    self.assertIn('synthetic delete failure', result.stderr)
                else:
                    self.assertNotIn('synthetic delete failure', result.stderr)
                manifest = backup / 'manifest.json'
                if expected_error:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertTrue(result.stderr.rstrip().endswith(expected_error), result.stderr)
                    self.assertFalse(manifest.exists())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(manifest.read_text()), {'documents': {
                        'snapshot_name': 'daily snapshot.snapshot',
                        'relative_path': 'documents/daily snapshot.snapshot',
                        'checksum': snapshot_meta.get('checksum'),
                    }})

    def test_qdrant_cleanup_nested_tree_preserves_only_root_readme(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            qdrant = root / 'infra/qdrant'
            (qdrant / 'storage/collection/segments/nested').mkdir(parents=True)
            (qdrant / 'README.md').write_text('keep')
            (qdrant / 'storage/collection/README.md').write_text('runtime')
            (qdrant / 'storage/collection/segments/nested/data').write_text('synthetic')
            # Exceed find's exec batching limit: the old recursive traversal
            # removes an ancestor before visiting its remaining descendants.
            for index in range(1800):
                (qdrant / 'storage/collection/segments/nested' / (str(index) + 'x' * 210)).write_text('synthetic')
            (qdrant / 'snapshot').write_text('synthetic')
            (qdrant / '.hidden').mkdir()
            (qdrant / 'link').symlink_to(root, target_is_directory=True)
            result = run_shell(shell_function('scripts/restore.sh', 'clear_qdrant_runtime') +
                               '\nclear_qdrant_runtime\n', ROOT_DIR=temp)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([p.name for p in qdrant.iterdir()], ['README.md'])
            self.assertEqual((qdrant / 'README.md').read_text(), 'keep')

    def compose(self, override=None):
        script = '''
source "$LIBRARY"
docker() { python3 - "$@" <<'PY'
import json, os, sys
print(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd()}))
PY
}
compose up -d 'service with spaces'
'''
        with tempfile.TemporaryDirectory() as temp:
            temp = str(Path(temp).resolve())
            env = dict(ROOT_DIR=temp, COMPOSE_FILE=temp + '/docker-compose.prod.yml',
                       ENV_FILE=temp + '/synthetic-production-file',
                       LIBRARY=str(ROOT / 'scripts/lib/backup-restore-compose.sh'))
            if override is not None:
                env['MEDAI_COMPOSE_ARGS'] = override
            result = run_shell(script, **env)
            if result.returncode:
                return result, None
            return result, json.loads(result.stdout)

    def test_default_compose_argv_is_unchanged(self):
        for override in (None, ''):
            result, payload = self.compose(override)
            self.assertEqual(result.returncode, 0, result.stderr)
            root = payload['cwd']
            self.assertEqual(payload['argv'], ['compose', '-f', root + '/docker-compose.prod.yml',
                '--env-file', root + '/synthetic-production-file', 'up', '-d', 'service with spaces'])

    def test_compose_project_profile_and_ordered_overrides(self):
        args = "-p medai-os-prod --profile agent-runtime -f docker-compose.prod.yml -f docker-compose.reranker-local.yml -f 'releases/test release/compose.patient-record.override.yml' -f releases/test/compose.images.override.yml"
        result, payload = self.compose(args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(payload['argv'][:13], ['compose', '-p', 'medai-os-prod', '--profile', 'agent-runtime',
            '-f', 'docker-compose.prod.yml', '-f', 'docker-compose.reranker-local.yml',
            '-f', 'releases/test release/compose.patient-record.override.yml', '-f',
            'releases/test/compose.images.override.yml'])

    def test_compose_does_not_execute_shell_expansion(self):
        result, payload = self.compose("-f '$(exit 91)' -p '`exit 92`'")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(payload['argv'][2:6], ['$(exit 91)', '-p', '`exit 92`', '--env-file'])

    def test_compose_bad_quoting_and_multiline_fail_before_docker(self):
        for value in ("-f 'unterminated", "-f 'multi\nline'", '   '):
            result, payload = self.compose(value)
            self.assertNotEqual(result.returncode, 0)
            self.assertIsNone(payload)
            self.assertIn('MEDAI_COMPOSE_ARGS', result.stderr)

    def record_worker_lists(self, compose_body):
        helper = shell_function('scripts/lib/backup-restore-compose.sh', 'record_worker_services')
        out = {}
        for path, name in (('scripts/backup.sh', 'application_layer_services'),
                           ('scripts/backup.sh', 'runtime_services'), ('scripts/restore.sh', 'runtime_services')):
            result = run_shell('compose() { ' + compose_body + ' }\n' + helper + '\n' + shell_function(path, name)
                               + '\n' + name)
            self.assertEqual(result.returncode, 0, result.stderr)
            out[(path, name)] = result.stdout.split()
        return out

    def test_record_workers_join_stop_and_start_lists_when_defined(self):
        defined = "[[ \"$*\" == 'config --services' ]] && printf '%s\\n' backend worker patient-record-worker patient-record-facts-worker;"
        for services in self.record_worker_lists(defined).values():
            self.assertIn('patient-record-worker', services)
            self.assertIn('patient-record-facts-worker', services)
        for body in ("printf '%s\\n' backend worker;", 'return 1;'):
            for services in self.record_worker_lists(body).values():
                self.assertNotIn('patient-record-worker', services)
                self.assertIn('worker', services)

    def test_both_scripts_source_the_same_compose_owner(self):
        for path in ('scripts/backup.sh', 'scripts/restore.sh'):
            source = (ROOT / path).read_text()
            self.assertIn('source "$ROOT_DIR/scripts/lib/backup-restore-compose.sh"', source)
            self.assertNotIn('compose() {', source)
        # Release packaging already copies all shell libraries.
        self.assertIn('cp "$ROOT_DIR/scripts/lib/"*.sh', (ROOT / 'scripts/build.sh').read_text())

    def health(self, succeeds):
        return run_shell(shell_function('scripts/restore.sh', 'wait_for_public_health') + '''
attempts=0
curl() {
  attempts=$((attempts + 1))
  [[ "$*" == *'--connect-timeout 2 --max-time 5 http://synthetic/health'* ]] || exit 98
  [[ "$SUCCEEDS" == true && "$attempts" -ge 3 ]]
}
sleep() { SECONDS=$((SECONDS + 60)); }
wait_for_public_health http://synthetic
printf 'ready after %s attempts\n' "$attempts"
'''.replace('SECONDS + 60', 'SECONDS + 30' if succeeds else 'SECONDS + 60'),
                         SUCCEEDS='true' if succeeds else 'false')

    def test_nginx_transient_reset_retries_until_ready(self):
        result = self.health(True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('ready after 3 attempts', result.stdout)

    def test_nginx_readiness_has_a_deadline(self):
        result = self.health(False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('120', result.stderr)
        self.assertNotIn('ready after', result.stdout)

    def test_restore_result_is_written_after_retried_health(self):
        main = shell_function('scripts/restore.sh', 'main')
        wait = shell_function('scripts/restore.sh', 'wait_for_public_health')
        with tempfile.TemporaryDirectory() as temp:
            script = main + '\n' + wait + '''
parse_args() { :; }
ensure_prereqs() { :; }
load_env() { :; }
resolve_backup_dir() { :; }
detect_image_tag_from_manifest() { :; }
compose() { :; }
clear_qdrant_runtime() { :; }
wait_for_service_state() { :; }
restore_postgres() { :; }
restore_qdrant() { :; }
start_application_layer() { :; }
attempts=0
curl() { attempts=$((attempts + 1)); [[ "$attempts" -ge 3 ]]; }
sleep() { SECONDS=$((SECONDS + 30)); }
run_acceptance_gates() { wait_for_public_health http://synthetic; }
write_content_restore_result() {
  [[ "${1:-}" == preflight ]] && return 0
  printf '{"status":"success"}\n' > "$RESTORE_DIR/restore-result.json"
}
main
'''
            result = run_shell(script, RESTORE_DIR=temp, BACKUP_TRACK_FILE=temp + '/last-backup')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads((Path(temp) / 'restore-result.json').read_text())['status'], 'success')
