"""Export tracked HEAD + the explicit I1 source overlay, then run bounded tests.

No Git staging/commits. No other untracked files, .env, artifacts or worktrees
are copied. The export's missing .git also prevents local approval inheritance.
"""
from pathlib import Path
import json
import hashlib
import shutil
import subprocess
import tarfile
import tempfile
import os

ROOT = Path(__file__).resolve().parents[2]
python = '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
export = Path(tempfile.mkdtemp(prefix='yxdp2-b2-i1-clean-'))
with tempfile.TemporaryFile() as archive:
    subprocess.run(['git', 'archive', '--format=tar', 'HEAD', 'backend', 'tasks/b2-runtime',
                    'tasks/b2-bridge', 'tasks/b1-authoring', 'scripts/labels', 'scripts/ddi', 'frontend/package.json', '00_READ_FIRST_FOR_CODER_CLAUDE.md', 'AGENTS.md'],
                   cwd=ROOT, stdout=archive, check=True)
    archive.seek(0)
    with tarfile.open(fileobj=archive) as files:
        members = files.getmembers()
        if any(Path(m.name).is_absolute() or '..' in Path(m.name).parts or m.issym() or m.islnk() for m in members):
            raise ValueError('unsafe_tracked_archive_member')
        files.extractall(export, members=members)
sources = (ROOT/'tasks/b2-int/source-files.txt').read_text().splitlines()
for name in sources:
    target = export/name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT/name, target)
modules = (ROOT/'tasks/b2-int/clean-modules.txt').read_text().splitlines()
env = dict(os.environ, PYTHONPATH=str(export/'backend'),
    PYTHONPYCACHEPREFIX='/tmp/yxdp2-b2-int-clean-pycache',
    TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/b2_i1_clean_test',
    TEST_ISOLATION_REPORT_DIR=str(ROOT/'tasks/b2-int/clean-isolation'))
with (ROOT/'tasks/b2-int/clean-tests.log').open('w') as log:
    result = subprocess.run([python, '-m', 'unittest', *modules, '-v'], cwd=export,
                            env=env, stdout=log, stderr=subprocess.STDOUT)
receipt = dict(export_path=str(export), source_base=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
    overlay_sha256={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in sources},
    overlay_files=sources, no_local_dotenv_or_private_artifacts=True, modules=modules, exit_code=result.returncode)
(ROOT/'tasks/b2-int/clean-receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(dict(export=str(export),exit_code=result.returncode)))
raise SystemExit(result.returncode)
