"""Run standard checks with explicit test isolation and no inherited secrets."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
DSN='postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_textsupp_round6_test'
ENV={'HOME':os.environ['HOME'],'USER':os.environ.get('USER','ryan'),'TMPDIR':os.environ.get('TMPDIR','/tmp'),'PATH':'/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin','TEST_PG_DSN':DSN,
     'PYTHONPYCACHEPREFIX':str(ROOT/'storage/textsupp-round6-pycache'),
     'TEST_ISOLATION_REPORT_DIR':str(OUT/'backend-isolation'),
     'npm_config_cache':str(ROOT/'storage/textsupp-round6-npm-cache'),
     'NODE_OPTIONS':'--require='+str(OUT/'no-local-env.cjs'), 'NEXT_TELEMETRY_DISABLED':'1'}
def run(name,cmd,cwd=ROOT):
    start=time.monotonic()
    with (OUT/(name+'.log')).open('w') as log:
        process=subprocess.Popen(cmd,cwd=cwd,env=ENV,stdout=log,stderr=subprocess.STDOUT)
        (OUT/(name+".pid")).write_text(str(process.pid))
        process.wait()
        result=process
    item=dict(name=name,command=cmd,exit=result.returncode,seconds=round(time.monotonic()-start,3))
    (OUT/(name+'.json')).write_text(json.dumps(item,indent=2)+'\n')
    print(json.dumps(item),flush=True)
    return item
if __name__=='__main__':
    mode=sys.argv[1]
    if mode=='backend':run('backend-full',[str(ROOT/'backend/.venv/bin/python'),'-m','unittest','discover','-s','backend/tests','-p','test_*.py','-v'])
    elif mode=='frontend':
        checks=[('singletons',['node','scripts/check-radix-singletons.mjs']),('types',['node_modules/.bin/tsc','--noEmit']),('positions',['node_modules/.bin/tsx','src/components/library/text-supplement/positions.test.ts']),('editor',['node_modules/.bin/tsx','src/components/library/text-supplement/TextSupplementEditor.dom.test.tsx']),('radix',['node_modules/.bin/tsx','src/components/library/text-supplement/RadixLayers.dom.test.tsx']),('recognition',['node_modules/.bin/tsx','src/lib/evidence-recognition.test.ts']),('library',['npm','run','test:library-document-knowledge']),('document-chat',['npm','run','test:document-grounded-chat']),('pi-chat',['npm','run','test:chat-pi-runtime']),('build',['npm','run','build'])]
        for name,cmd in checks:run('frontend-'+name,cmd,ROOT/'frontend')
    elif mode=='runtime':
        ENV.update(AGENT_RUNTIME_TEST_PG_DSN=DSN,YXDP_TEST_PYTHON=str(OUT/'python-pg'))
        for name,cmd in [('build',['npm','run','build']),('full',['node','--test','--test-concurrency=1']+[str(p.relative_to(ROOT/'agent-runtime')) for p in sorted((ROOT/'agent-runtime/dist/test').glob('*.test.js'))])]:
            if run('runtime-'+name,cmd,ROOT/'agent-runtime')['exit']:sys.exit(1)
    elif mode=='targeted':
        run('backend-targeted-final',[str(ROOT/'backend/.venv/bin/python'),'-m','unittest']+['backend.tests.unit.'+m for m in ('test_text_supplement','test_text_supplement_service','test_text_supplement_pg','test_text_supplement_round3','test_text_supplement_round4','test_text_supplement_round5','test_document_rag_vnext_builders','test_text_supplement_round6')]+['-v'])
    elif mode=='main':
        ENV['YXDP2_GIT_COMMIT']='8a9a0b57dd15a175b899b81723a5692380f7803b'
        run('main-baseline',[str(ROOT/'backend/.venv/bin/python'),'-m','unittest','backend.tests.integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool','backend.tests.unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope','backend.tests.unit.test_startup_ddl_lock_pileup','-v'],ROOT/'storage/textsupp-round6-main')
