#!/usr/bin/env bash
set -euo pipefail
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-nomatch
python3 - <<'COMMIT_PY'
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

EXPECTED = {'agent-runtime/dist/providers/yxdp-python-tool-gateway.d.ts': '839986f14b3b5541a597d5b03dfead274d64428084f95c455536f107ee0edcdc', 'agent-runtime/dist/providers/yxdp-python-tool-gateway.js': '1921f9f4c8d9ddd26266ba6f0ca63073115527e8f117666d2644af7509580595', 'agent-runtime/dist/providers/yxdp-python-tool-gateway.js.map': '1f8a2d08bf8eb8f19d19ddaf627237a0d549ba8f4239a12af031ba0e112b70b3', 'agent-runtime/dist/runtime/agent-runtime.js': '5be17036370699eaa89463601b8c6aa0babdf40dd43fde92f805c839bdefab69', 'agent-runtime/dist/runtime/agent-runtime.js.map': 'eea5d2038d119c8c63b9a34c6e4c20e4e3c3eacc4d1008104f5db91ae175de0e', 'agent-runtime/dist/runtime/default-agent-local-tools.d.ts': '80731f7f5cfe4fb066c956ac3166230458f20a51dde2a083a45f11221172322d', 'agent-runtime/dist/runtime/default-agent-local-tools.js': '5c1c7338e82f85a3659bf8277dfd1d5011ec3c97c017315a77a2428862557856', 'agent-runtime/dist/runtime/default-agent-local-tools.js.map': '34da174ef5abbc9f7ebd0841d1ce36fcc361f980ae38533cb0649538ef2cda61', 'agent-runtime/dist/test/material-prepare-tools.test.d.ts': '8e609bb71c20b858c77f0e9f90bb1319db8477b13f9f965f1a1e18524bf50881', 'agent-runtime/dist/test/material-prepare-tools.test.js': 'ef060ec91c5aaff4648dee9995bfa13684451ccdf4a438c31b5a1a1ae18db6f2', 'agent-runtime/dist/test/material-prepare-tools.test.js.map': '5d038eb82d01b0c5906a45570ee15a9b9459821f2fa88f89b3fd664582a6d9d3', 'backend/tests/unit/test_agent_default_policy.py': '94f755fdbeec99433cbb300e199d704995530048b99a115ea91d93a00da071bb', 'backend/tests/unit/test_chat_material_prepare.py': 'a492b894e86dbe5f8440355ee85346d9ed3fc9a2914543af11c3da584bf20365', 'tasks/chat-composer-redesign-2026-11-06/no-match-fix-report.md': '4a013e85103bbe716b6c77ddafed97faee174b3324a91927eb1c3c13d848b739'}
BASELINE = '933970a79694d0ed08136ff124be71aad94b9acc'
SCRIPT = 'tasks/chat-composer-redesign-2026-11-06/finish-no-match-regression-commit.sh'
ROOT = Path.cwd()
PYTHON = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python')

def git(*args):
    return subprocess.check_output(['git', *args], text=True).strip()

def verify():
    if git('branch', '--show-current') != 'fix/composer-no-match' or git('rev-parse', 'HEAD') != BASELINE:
        raise SystemExit('Branch or HEAD changed; review before committing.')
    changed = set(git('diff', 'HEAD', '--name-only').splitlines())
    changed.update(git('ls-files', '--others', '--exclude-standard').splitlines())
    if changed != set(EXPECTED) | {SCRIPT}:
        raise SystemExit('Change list drifted; nothing committed: ' + repr(sorted(changed)))
    for name, digest in EXPECTED.items():
        if hashlib.sha256(Path(name).read_bytes()).hexdigest() != digest:
            raise SystemExit('File changed after verification: ' + name)

verify()
if not PYTHON.is_file():
    raise SystemExit('The verified test interpreter is unavailable.')
# Never inherit production credentials or load environment files.
env = {
    'PATH': '/opt/homebrew/opt/node@22/bin:' + str(PYTHON.parent) + ':/opt/homebrew/bin:/usr/bin:/bin',
    'TMPDIR': '/tmp', 'YXDP2_TEST_MODE': '1', 'LLM_MOCK_MODE': 'true',
    'MODEL_REGISTRY_ENABLED': 'false', 'JWT_SECRET': 'isolated-nomatch-test-secret',
    'PG_DSN': 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test',
    'TEST_PG_DSN': 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test',
    'AGENT_RUNTIME_TEST_PG_DSN': 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test',
    'YXDP_TEST_PYTHON': str(PYTHON), 'PHASE6_CAPACITY_PYTHON_EXECUTABLE': str(PYTHON),
    'PYTHONPATH': str(ROOT / 'backend') + ':' + str(ROOT),
    'PYTHONPYCACHEPREFIX': '/tmp/yxdp2-nomatch-regression-pycache',
}

def run(args, cwd=ROOT):
    subprocess.run(args, cwd=cwd, env=env, check=True)

link = ROOT / 'backend/.venv'
owned_link = not link.exists() and not link.is_symlink()
if owned_link:
    link.symlink_to(PYTHON.parent.parent, target_is_directory=True)
try:
    run([str(PYTHON), '-m', 'unittest',
         'backend.tests.unit.test_agent_default_policy',
         'backend.tests.unit.test_chat_material_prepare',
         'backend.tests.unit.test_chat_skill_recommendations', '-v'])
    run([str(PYTHON), '-m', 'unittest', 'backend.tests.integration.test_agent_runtime_phase6_pg', '-v'])
    runtime = ROOT / 'agent-runtime'
    run(['node', 'node_modules/typescript/bin/tsc', '-p', 'tsconfig.json', '--noEmit'], runtime)
    with tempfile.TemporaryDirectory(prefix='yxdp2-nomatch-npm-') as config:
        user_config = Path(config) / 'userconfig'
        global_config = Path(config) / 'globalconfig'
        user_config.touch()
        global_config.touch()
        run(['npm', '--userconfig=' + str(user_config), '--globalconfig=' + str(global_config),
             '--cache=/tmp/yxdp2-nomatch-npm-cache', 'run', 'build'], runtime)
    run(['node', '--test', '--test-concurrency=1', *map(str, sorted((runtime / 'dist/test').glob('*.test.js')))], runtime)
finally:
    if owned_link and link.is_symlink() and link.readlink() == PYTHON.parent.parent:
        link.unlink()

verify()
subprocess.run(['git', 'diff', '--check'], check=True)
subprocess.run(['git', 'add', '--all', '--', *EXPECTED, SCRIPT], check=True)
subprocess.run(['git', 'diff', '--cached', '--check'], check=True)
message = """fix: align material preparation regression coverage and runtime build

Separate selected-skill execution from material-only discovery in the policy fixture.
Preserve target/context assertions and reject requested/default execution before DB access.
Include source-matched runtime dist and the new material preparation test artifacts.

Validation: required backend modules, standalone PostgreSQL and full Node tests ran before this commit.
Claude-Session: https://claude.ai/code/session_01JzGGBY7bYRDihkgFmKJPfW
"""
subprocess.run(['git', 'commit', '--file=-'], input=message, text=True, check=True)
print(git('log', '-1', '--format=%H%n%B'))
COMMIT_PY
