import hashlib
import json
from pathlib import Path
import re

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
def unit(name):
    log=(OUT/(name+'.log')).read_text()
    matches=re.findall(r'Ran (\d+) tests? in ([\d.]+)s',log)
    match=matches[-1] if matches else None
    assert match,name+' did not complete'
    failed=re.findall(r'^FAIL: (.+)$',log,re.M)
    errors=re.findall(r'^={20,}\nERROR: (.+)\n-{20,}',log,re.M)
    result=dict(tests=int(match[0]),seconds=float(match[1]),failures=len(failed),errors=len(errors),
        skipped=int(re.findall(r'skipped=(\d+)',log)[-1]) if re.search(r'skipped=(\d+)',log) else 0,
        failure_names=failed,error_names=errors,log=str((OUT/(name+'.log')).relative_to(ROOT)))
    run=OUT/(name+'.json')
    if run.exists():result['process']=json.loads(run.read_text())
    return result
backend=unit('backend-full');main=unit('main-baseline');targeted=unit('backend-targeted-final')
normalize=lambda values:sorted(v.replace('backend.tests.','') for v in values)
assert backend['errors']==0 and backend['failures']==main['failures']==3
assert normalize(backend['failure_names'])==normalize(main['failure_names'])
node=(OUT/'runtime-full.log').read_text()
runtime={k:int(re.search(r'^(?:#|ℹ) '+k+r' (\d+)$',node,re.M)[1]) for k in ('tests','pass','fail','skipped')}
runtime['seconds']=float(re.search(r'^(?:#|ℹ) duration_ms ([\d.]+)',node,re.M)[1])/1000
runtime['entries']=len(json.loads((OUT/'runtime-full.json').read_text())['command'])-3
runtime['build']=json.loads((OUT/'runtime-build.json').read_text())
assert runtime['fail']==0 and runtime['skipped']==0 and runtime['tests']==runtime['pass']
frontend=[json.loads(p.read_text()) for p in sorted(OUT.glob('frontend-*.json'))]
assert all(x['exit']==0 for x in frontend)
snapshot=json.loads((OUT/'source-sha256-before-full.json').read_text())
changed=[name for name,sha in snapshot.items() if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=sha]
assert not changed,changed
field=json.loads((OUT/'field-compare.json').read_text())
assert all(v['supplement_enum_values_subset_of_ordinary'] and v['supplement_shapes_subset_of_ordinary'] for v in field.values())
db_log=(OUT/'backend-isolation/database-connections.log').read_text().splitlines()
assert set(db_log)=={'pharmacy_review_textsupp_round5_test'}
summary=dict(database='pharmacy_review_textsupp_round5_test',backend_full=backend,main_comparison_sha='8a9a0b57dd15a175b899b81723a5692380f7803b',
    main_comparison=main,targeted=targeted,runtime=runtime,frontend=frontend,
    source_snapshot_unchanged=True,source_hashes_file='round5/source-sha256-before-full.json',
    database_connection_log_unique=sorted(set(db_log)),radix_packages=45,radix_npm_ls_exit=0,
    real_artifact_regressions=9,ingress_pg_regressions=1,
    field_compare={s:{'ordinary':v['ordinary']['count'],'with_edits':v['supplement']['count'],'enum_subset':v['supplement_enum_values_subset_of_ordinary'],'shape_subset':v['supplement_shapes_subset_of_ordinary']} for s,v in field.items()},
    discarded_runs=[{'log':'round5/backend-full-superseded.log','reason':'interrupted before final unmappable-text-layer parity fix; not full evidence'},
                    {'log':'round5/backend-full-environment-discarded.log','reason':'clean environment omitted original HOME; toolchain fixture failed preparation; fixed runner environment, single test passed, database recreated and full rerun'}],
    scope=dict(env_and_secrets_files='not read',acceptance_database='not connected or modified',main_stack='not started or stopped',git_commit='not performed',qdrant='production payload writer with substituted JSON HTTP transport; no existing collection touched',browser='not rerun; DOM regressions and real artifact boundaries covered'),verdict='READY')
(ROOT/'tasks/text-supplement-2026-11-04/round5-verification-results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({k:summary[k] for k in ('backend_full','main_comparison','runtime','verdict')},ensure_ascii=False,indent=2))
