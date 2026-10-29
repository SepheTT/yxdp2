"""按原样保存相关单测stdout/stderr；隔离测试库与敏感文件门禁。"""
import sys
from pathlib import Path
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[4];OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'backend'))
def guard(event,args):
 if event=='open' and isinstance(args[0],(str,bytes)):
  p=Path(str(args[0]));parts=[x.lower() for x in p.parts]
  if any(x.startswith('.env') or x in ('secrets','credentials','tokens','token','key','keys') or ('secret' in x and p.suffix not in ('.py','.pyc')) for x in parts):raise PermissionError('禁止敏感文件访问')
sys.addaudithook(guard)
import os
os.environ["JWT_SECRET"]="synthetic-acceptance-test-jwt-value-not-a-credential"
import unittest,json,time,contextlib
modules=['test_runtime_capability_catalog','test_runtime_capability_catalog_acceptance','test_record_skill_path','test_record_skill_input','test_patient_record_material_compute','test_patient_record_material_blocks','test_patient_record_reading','test_patient_record_result_contract','test_patient_record_templates','test_patient_record_tool_catalog','test_general_skill_kb_section_and_repeat','test_decision_runtime']
if len(sys.argv)>1:modules=sys.argv[1:]
label='registration-unit-tests' if len(sys.argv)>1 else 'unit-tests'
start=time.time()
with (OUT/(label+'.log')).open('w') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
 suite=unittest.defaultTestLoader.loadTestsFromNames(['tests.unit.'+m for m in modules])
 result=unittest.TextTestRunner(stream=log,verbosity=2).run(suite)
summary=dict(modules=modules,tests_run=result.testsRun,failures=len(result.failures),errors=len(result.errors),skipped=len(result.skipped),successful=result.wasSuccessful(),elapsed_seconds=round(time.time()-start,3),raw_log_ref=str((OUT/(label+'.log')).relative_to(ROOT)))
(OUT/(label+'.json')).write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(summary,ensure_ascii=False))
sys.exit(0 if result.wasSuccessful() else 1)
