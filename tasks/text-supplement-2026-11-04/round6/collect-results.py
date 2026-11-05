import hashlib
import json
from pathlib import Path
import re

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
def unit(name):
    log=(OUT/(name+'.log')).read_text()
    matches=re.findall(r'Ran (\d+) tests? in ([\d.]+)s',log)
    assert matches,name+' did not complete'
    match=matches[-1]
    failed=re.findall(r'^FAIL: (.+)$',log,re.M)
    errors=re.findall(r'^={20,}\nERROR: (.+)\n-{20,}',log,re.M)
    item=dict(tests=int(match[0]),seconds=float(match[1]),failures=len(failed),errors=len(errors),
        skipped=int(re.findall(r'skipped=(\d+)',log)[-1]) if re.search(r'skipped=(\d+)',log) else 0,
        failure_names=failed,error_names=errors,log=str((OUT/(name+'.log')).relative_to(ROOT)))
    receipt=OUT/(name+'.json')
    if receipt.exists():item['process']=json.loads(receipt.read_text())
    return item

if __name__=='__main__':
    backend=unit('backend-full');main=unit('main-baseline');targeted=unit('backend-targeted-final')
    normalize=lambda values:sorted(v.replace('backend.tests.','') for v in values)
    assert backend['errors']==0 and backend['failures']==main['failures']==3
    assert normalize(backend['failure_names'])==normalize(main['failure_names'])
    assert targeted['failures']==targeted['errors']==targeted['skipped']==0
    frontend=[json.loads(p.read_text()) for p in sorted(OUT.glob('frontend-*.json'))]
    assert len(frontend)==10 and all(x['exit']==0 for x in frontend)
    snapshot=json.loads((OUT/'source-sha256-before-full.json').read_text())
    changed=[name for name,sha in snapshot.items() if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=sha]
    assert changed==['backend/tests/unit/test_text_supplement_round5.py'],changed
    db_logs=list((OUT/'backend-isolation').glob('*database-connections.log'))
    databases=sorted({line for p in db_logs for line in p.read_text().splitlines()})
    assert databases==['pharmacy_review_textsupp_round6_test'],databases
    summary=dict(database='pharmacy_review_textsupp_round6_test',backend_full=backend,
        main_comparison_sha=(OUT/'main-archive-sha.txt').read_text().strip(),main_comparison=main,
        targeted=targeted,frontend=frontend,runtime=dict(status='not_required',reason='no agent-runtime changes in round6'),
        production_sources_unchanged_since_full_launch=True,
        test_only_changes_after_full_launch=changed,
        test_only_changes_validation='final targeted modules include stronger full-unit publication, commit validation and exact-window receipt assertions',
        database_connection_log_unique=databases,
        source_hashes_file='round6/source-sha256-before-full.json',
        discarded_full_runs=[dict(log='round6/backend-full-superseded.log',reason='interrupted before shared gateway failure mapping; no result count used')],
        scope=dict(env_and_secrets_files='not read',acceptance_databases_and_storage='not connected or modified',
            main_stack='not started or stopped',git_commit='not performed',qdrant='HTTP stub only; no existing collection touched',
            browser='DOM regressions; no new live model/browser acceptance claimed'),verdict='READY')
    final_hashes={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in snapshot}
    (OUT/'source-sha256-final.json').write_text(json.dumps(final_hashes,indent=2)+'\n')
    (ROOT/'tasks/text-supplement-2026-11-04/round6-verification-results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:summary[k] for k in ('backend_full','main_comparison','targeted','verdict')},ensure_ascii=False,indent=2))
