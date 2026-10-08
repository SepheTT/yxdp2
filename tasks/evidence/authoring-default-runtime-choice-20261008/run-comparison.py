"""Interleave revisions to reduce timing confounds; never record health."""
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[3]
evidence = Path(__file__).resolve().parent
for i in range(1, 6):
    for label, source in [('before', Path('/tmp/yxdp2-authoring-0342b3a6a')), ('after', root)]:
        name = f'{label}-{i:02}'
        output = evidence / f'{name}.json'
        if output.exists() and output.stat().st_size:
            continue
        print(f'Running {name}', flush=True)
        with output.open('w') as out, (evidence / f'{name}.stderr.log').open('w') as err:
            proc = subprocess.run([sys.executable, str(evidence / 'run-case-readonly.py'),
                '--source-root', str(source), '--label', name], stdout=out, stderr=err,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        if proc.returncode:
            print(f'{name}: process failed ({proc.returncode})', flush=True)
            raise SystemExit(proc.returncode)
        result = json.loads(output.read_text())
        print(f'{name}: passed={result["passed"]}; choices={result["runtime_choices"]}; '
              f'rounds={len(result["model_rounds"])}; {result["elapsed_seconds"]}s', flush=True)
