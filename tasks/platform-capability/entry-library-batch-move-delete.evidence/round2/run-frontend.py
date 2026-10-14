import concurrent.futures, json, re, subprocess
from pathlib import Path
out = Path(__file__).resolve().parent
root = out.parents[3]
frontend = root / 'frontend'
files = json.loads((out / 'referenced-frontend-tests.json').read_text())
logdir = out / 'frontend-logs'
logdir.mkdir(exist_ok=True)
def run(name):
    try:
        result = subprocess.run(['node', str(frontend / 'node_modules/tsx/dist/cli.mjs'), name], cwd=frontend, capture_output=True, text=True, timeout=100)
        output = result.stdout + result.stderr
        # Do not retain credential/connection/source-environment lines from failing static assertions.
        output = '\n'.join(line for line in output.splitlines() if not re.search(r'(DSN|TOKEN|SECRET|PASSWORD|postgresql:|redis:|\.env)', line, re.I))
        (logdir / (name.replace('/', '__') + '.log')).write_text(output)
        return dict(file=name, exit_code=result.returncode)
    except subprocess.TimeoutExpired:
        return dict(file=name, exit_code=124)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    results = []
    for item in pool.map(run, files):
        results.append(item)
        print(item['file'], item['exit_code'], flush=True)
        (out / 'referenced-frontend-results.json').write_text(json.dumps(results, indent=2))
summary = dict(files=len(results), passed=sum(r['exit_code']==0 for r in results), failed=sum(r['exit_code']!=0 for r in results))
(out / 'frontend-summary.json').write_text(json.dumps(summary, indent=2))
print(summary, flush=True)
raise SystemExit(0 if not summary['failed'] else 1)
