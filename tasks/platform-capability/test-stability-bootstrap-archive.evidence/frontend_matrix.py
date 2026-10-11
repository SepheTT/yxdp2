"""Serial local/CI-major DOM checks, through the real Python wrapper."""
import json
import os
from pathlib import Path
import subprocess
import sys

from run_checks import redact

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
DEPS = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules')
LINK = ROOT / 'frontend/node_modules'


def main():
    assert LINK.is_symlink() and LINK.resolve() == DEPS
    results = []
    try:
        for major, node_dir in [(20, '/tmp/yxdp2-teststab-node20/node_modules/.bin'),
                                (25, '/opt/homebrew/opt/node@25/bin')]:
            for linked in (True, False):
                if LINK.is_symlink():
                    LINK.unlink()
                if linked:
                    LINK.symlink_to(DEPS, target_is_directory=True)
                label = f'node{major}-' + ('linked' if linked else 'nodepath')
                env = dict(os.environ, PATH=node_dir + ':' + os.environ['PATH'],
                           TZ='Asia/Shanghai' if linked else 'UTC',
                           LANG='zh_CN.UTF-8' if linked else 'en_US.UTF-8',
                           FRONTEND_TEST_NODE_MODULES=str(DEPS))
                version = subprocess.check_output(['node', '--version'], env=env, text=True).strip()
                # The wrapper checks the DOM test's >0 count, all-pass and zero-skips.
                run = subprocess.run([sys.executable, '-m', 'unittest',
                    'tests.unit.test_ability_details.AbilityDetailsFrontendTests', '-v'],
                    cwd=ROOT, env=env, capture_output=True, text=True, timeout=90)
                (OUT / (label + '.log')).write_text(''.join(redact(line) for line in (run.stdout + run.stderr).splitlines(keepends=True)))
                results.append(dict(label=label, node=version, linked=linked,
                                    timezone=env['TZ'], language=env['LANG'], exit_code=run.returncode))
                print(json.dumps(results[-1]), flush=True)
    finally:
        if LINK.is_symlink():
            LINK.unlink()
        LINK.symlink_to(DEPS, target_is_directory=True)
        (OUT / 'frontend-matrix.json').write_text(json.dumps(results, indent=2) + '\n')
    return 0 if len(results) == 4 and all(row['exit_code'] == 0 for row in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
