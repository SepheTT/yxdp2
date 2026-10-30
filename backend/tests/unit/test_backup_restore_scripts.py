"""Run shell functions with synthetic files/command doubles; never run Docker."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.unit.test_document_deployment_closeout import shell_function, run_shell, ROOT


class BackupRestoreScriptsTests(unittest.TestCase):
    def test_shell_syntax(self):
        for path in ('scripts/backup.sh', 'scripts/restore.sh', 'scripts/lib/backup-restore-compose.sh'):
            result = subprocess.run(['bash', '-n', str(ROOT / path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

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
