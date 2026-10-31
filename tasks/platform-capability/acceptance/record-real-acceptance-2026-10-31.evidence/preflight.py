"""Capture whitelist provenance; isolated stale check cannot read sensitive files."""
import hashlib
import json
import subprocess
import reproof as r
from finalize_evidence import processes


def main():
    items = processes()
    assert all(x['cwd_matches'] for x in items)
    r.dump('processes-before.json', items)
    old = r.OUT.with_name('record-real-acceptance-2026-10-30.evidence')
    paths = json.loads((old / 'runtime-code-before.json').read_text())
    r.dump('runtime-code-before.json', {p: hashlib.sha256(
        (r.ROOT / 'backend/app/services' / p).read_bytes()).hexdigest() for p in paths})
    protected = ['backend/app/services/runtime_capability_acceptance.json']
    dirty = subprocess.check_output(['git', 'diff', '--name-only', 'HEAD'], cwd=r.ROOT, text=True).splitlines()
    protected += dirty
    r.dump('protected-before.json', {p: hashlib.sha256((r.ROOT / p).read_bytes()).hexdigest()
                                    for p in sorted(set(protected))})
    code = '''
import json, runpy, sys
from unittest.mock import patch
sys.path.insert(0, 'backend')
from app.core import config
def blocked(*args, **kwargs):
    raise RuntimeError('sensitive file helper forbidden during static acceptance check')
with patch.object(config, '_load_env_file', side_effect=blocked), patch.object(config, '_auto_jwt_secret', side_effect=blocked):
    runpy.run_path('/Users/ryan/.yxdp2/ops/stale_acceptance.py', run_name='__main__')
    from app.services import runtime_capability_catalog_service as catalog
    from dataclasses import replace
    s = replace(config.get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True, feature_general_workflow_v2=True)
    with patch.object(catalog, 'get_settings', return_value=s):
        data = catalog.build_runtime_capability_catalog(None, role='admin', include_resources=False)
    wanted = json.loads(sys.argv[1])
    print(json.dumps({b['id']: b['implementation_hash'] for e in data['entries'] for b in e['bindings'] if b['id'] in wanted}, sort_keys=True))
'''
    result = subprocess.run([str(r.ROOT / 'backend/.venv/bin/python'), '-c', code, json.dumps(r.BINDINGS)],
        cwd=r.ROOT, env={'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1',
        'YXDP2_TEST_MODE': '1', 'JWT_SECRET': 'synthetic-non-auth-acceptance-1031-only',
        'LLM_MOCK_MODE': 'true'}, capture_output=True, text=True)
    if result.returncode:
        # Traceback contains code locations only; never forward arbitrary subprocess output.
        raise RuntimeError('isolated stale check failed; exit=' + str(result.returncode))
    lines = result.stdout.strip().splitlines()
    stale = lines[0].split()
    computed = json.loads(lines[-1])
    live = json.loads((r.OUT / 'snapshot-before.json').read_text())
    matches = {b: computed[b] == live['bindings'][b]['implementation_hash'] for b in r.BINDINGS}
    assert all(matches.values())
    assert set(stale) == set(r.BINDINGS)
    r.dump('stale-check.json', dict(stale_bindings=stale, local_implementation_hashes=computed,
        live_hash_matches=matches, isolated_test_mode=True, synthetic_non_auth_secret=True,
        env_file_loader_raises=True, automatic_secret_reader_raises=True))
    status, _ = r.api('/health')
    assert status == 200
    r.dump('health-before.json', dict(http=status))
    print(json.dumps(dict(processes=len(items), stale_count=len(stale), local_hashes_match_live=all(matches.values()), health=status)))


if __name__ == '__main__':
    main()
