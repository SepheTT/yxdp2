"""Prove the restored helpers and profile dispatch without untracked gate assets."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
export = Path(tempfile.mkdtemp(prefix='yxdp2-b2-i2-clean-'))
with tempfile.TemporaryFile() as archive:
    subprocess.run(['git', 'archive', '--format=tar', 'HEAD', 'backend',
                    'tasks/b2-runtime', 'tasks/b2-bridge', 'tasks/b1-authoring',
                    'scripts/labels', 'scripts/ddi', 'frontend/package.json',
                    '00_READ_FIRST_FOR_CODER_CLAUDE.md', 'AGENTS.md'],
                   cwd=ROOT, stdout=archive, check=True)
    archive.seek(0)
    with tarfile.open(fileobj=archive) as files:
        members = files.getmembers()
        if any(Path(m.name).is_absolute() or '..' in Path(m.name).parts or m.issym() or m.islnk() for m in members):
            raise ValueError('unsafe_tracked_archive_member')
        files.extractall(export, members=members)
sources = list(dict.fromkeys((HERE.parent / 'source-files.txt').read_text().splitlines()
                            + (HERE / 'source-files.txt').read_text().splitlines()))
for name in sources:
    target = export / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / name, target)
modules = (HERE / 'clean-modules.txt').read_text().splitlines()
env = dict(os.environ, PYTHONPATH=str(export / 'backend'),
           PYTHONPYCACHEPREFIX='/tmp/yxdp2-b2-i2-clean-pycache',
           TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/b2_i2_clean_test',
           TEST_ISOLATION_REPORT_DIR=str(HERE / 'clean-isolation'))
for key in ('B1_BURDEN_EVIDENCE_PATH', 'B2_JUNCTION1_EVIDENCE'):
    env.pop(key, None)
assert not any((export / name).exists() for name in ('.env', 'backend/.env', '.git', 'tasks/b2-runtime/gate'))
with (HERE / 'clean-tests.log').open('w') as log:
    result = subprocess.run([sys.executable, '-m', 'unittest', *modules, '-v'],
                            cwd=export, env=env, stdout=log, stderr=subprocess.STDOUT)
receipt = dict(export_path=str(export), exit_code=result.returncode, selections=modules,
               source_base=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
               overlay_sha256={name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in sources},
               test_count=re.findall(r'^Ran (\d+) tests? in ', (HERE / 'clean-tests.log').read_text(), re.M),
               no_local_dotenv_git_or_gate_assets=True)
(HERE / 'clean-receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps(dict(export=str(export), exit_code=result.returncode)))
raise SystemExit(result.returncode)
