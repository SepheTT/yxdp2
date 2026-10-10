import os, sys, subprocess, time, json, fcntl, re, hashlib
from pathlib import Path
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg import sql
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'backend'))
from app.core.config import get_settings
OUT=Path(__file__).resolve().parent
parts=conninfo_to_dict(get_settings().pg_dsn)
parts['dbname']='postgres'
name='packet_headers_context_20261011_test'
mode=sys.argv[1]
SUFFIX=os.environ.get('PACKPLAIN_LOG_SUFFIX','')
mode_name=mode+SUFFIX
with psycopg.connect(make_conninfo(**parts),autocommit=True) as admin:
 if mode=='cleanup':
  admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
  exists=admin.execute('SELECT count(*) FROM pg_database WHERE datname=%s',(name,)).fetchone()[0]
  (OUT/'database-cleanup.json').write_text(json.dumps({'database':name,'exists':bool(exists)}))
  print('test database removed:',not exists);sys.exit()
 with open('/tmp/yxdp2-test-all.lock','w') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  while True:
   count=admin.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
   with (OUT/'test-gate.jsonl').open('a') as log:log.write(json.dumps({'at':time.time(),'mode':mode,'pg_stat_activity':count})+'\n')
   print('pg_stat_activity',count,flush=True)
   if count<45:break
   time.sleep(60)
  if not admin.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone():admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
  parts['dbname']=name
  env={k:v for k,v in os.environ.items() if k in ['PATH','HOME','TMPDIR','LANG','LC_ALL']}
  from urllib.parse import quote
  test_dsn='postgresql://'+quote(parts.get('user',''),safe='')+':'+quote(parts.get('password',''),safe='')+'@'+parts['host']+':'+parts.get('port','5432')+'/'+name
  env.update(TEST_PG_DSN=test_dsn,PG_DSN=test_dsn,PYTHON_BIN=sys.executable,PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',TEST_ISOLATION_REPORT_DIR=str(OUT/('isolation-'+mode)))
  if mode=='before':cmd=[sys.executable,'-m','unittest','tests.unit.test_per_check_packet_table_headers_context_query','-v']
  elif mode=='focused':cmd=[sys.executable,'-m','unittest',*["tests.unit."+m for m in [
   'test_per_check_packet_table_headers_context_query','test_per_check_packet_issue_gate','test_per_check_packet_record_context','test_per_check_packet_record_context_pg','test_per_check_packet_plain_query','test_per_check_packet_pr3b','test_per_check_packet_retrieval','test_per_check_packet_contract','test_per_check_packet_shape_object_basis','test_per_check_packet_executor','test_per_check_packet_input',
   'test_search_skill_kb_tool_builder','test_document_named_topic_retrieval','test_document_retrieval_boundary','test_label_section_review_fixes','test_record_skill_kb_delivery',
   'test_per_object_scope_service','test_per_check_packet_pg','test_per_check_packet_table_pg']],'-v']
  elif mode=='platform':cmd=['bash','scripts/acceptance/run_platform_acceptance.sh']
  else:raise ValueError('unknown mode')
  sensitive=[v for k,v in os.environ.items() if any(x in k for x in ['KEY','TOKEN','SECRET','PASSWORD','DSN']) and v]
  sensitive += [env['TEST_PG_DSN'],env['PG_DSN']]
  frozen_files=['backend/app/services/'+n for n in ['per_check_packet_service.py','per_check_packet_input.py','per_check_packet_retrieval.py','per_check_packet_contract.py','check_items_contract.py','structured_table_result_service.py','general_task_service.py','skill_run_service.py','tool_runtime/search_skill_kb_tool.py','tool_runtime/read_skill_kb_section_tool.py']]
  frozen_files += ['backend/tests/unit/'+n for n in ['test_per_check_packet_plain_query.py','test_per_check_packet_pr3b.py','test_per_check_packet_retrieval.py','test_per_check_packet_input.py','test_per_check_packet_shape_object_basis.py']]
  frozen_files += ['scripts/acceptance/offline_manifest.json']
  frozen_files += ['backend/app/services/per_check_packet_record_context.py',
  'backend/tests/unit/test_per_check_packet_record_context.py',
  'backend/tests/unit/test_per_check_packet_record_context_pg.py']
  frozen_files += ['backend/tests/unit/test_per_check_packet_issue_gate.py','backend/tests/unit/test_per_check_packet_table_headers_context_query.py','backend/app/services/per_object_scope_service.py','backend/app/services/tool_runtime/bound_record_reader.py']
  hashes={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in frozen_files}
  (OUT/(mode_name+'-source-hashes.json')).write_text(json.dumps(hashes,indent=2))
  started=time.time()
  with (OUT/(mode_name+'.log')).open('w') as log:
   proc=subprocess.Popen(cmd,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
   for line in proc.stdout:
    for value in sensitive:line=line.replace(value,'[redacted]')
    line=re.sub(r'postgres(?:ql)?://[^\s]+','[redacted connection]',line)
    match=re.match(r'^(test_[A-Za-z0-9_]+) \((tests\.[A-Za-z0-9_.]+)\)',line)
    status=re.search(r'\.\.\. (ok|ERROR|FAIL|skipped)',line)
    if match:
     safe=match.group(1)+' ('+match.group(2)+') ... '+(status.group(1) if status else 'observed')+'\n'
    elif re.fullmatch(r'Ran [0-9]+ tests in [0-9.]+s\s*|OK(?: \(skipped=[0-9]+\))?\s*|FAILED \([a-z=0-9, ]+\)\s*',line):safe=line
    elif re.fullmatch(r'\u5e73\u53f0\u79bb\u7ebf\u9a8c\u6536\uff1a(\u901a\u8fc7|\u5931\u8d25)\uff1b\u6267\u884c [0-9]+\uff0c\u5931\u8d25 [0-9]+\uff0c\u9519\u8bef [0-9]+\uff0c\u8df3\u8fc7 [0-9]+\s*',line):safe=line
    elif re.match(r'^\s*File "[^"]+", line [0-9]+',line):safe=line.split(', in ')[0]+'\n'
    elif re.match(r'^[A-Za-z]+Error:',line):safe=line.split(':')[0]+'\n'
    else:safe='detail_sha256='+hashlib.sha256(line.encode()).hexdigest()+'\n'
    log.write(safe);log.flush()
   rc=proc.wait()
  (OUT/(mode_name+'-exit.json')).write_text(json.dumps({'exit_code':rc,'seconds':time.time()-started}))
  admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
  exists=admin.execute('SELECT count(*) FROM pg_database WHERE datname=%s',(name,)).fetchone()[0]
  (OUT/(mode_name+'-cleanup.json')).write_text(json.dumps({'database_exists':bool(exists)}))
  print(mode,'exit',rc,flush=True);sys.exit(rc)
