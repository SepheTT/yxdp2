"""现有合成单测的无基础设施执行器：全部网络拒绝，临时文件仅在本工作区。"""
import safety
import builtins
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[4]
OUT=Path(__file__).resolve().parent
scratch=OUT/'synthetic-scratch'
scratch.mkdir(exist_ok=True)
tempfile.tempdir=str(scratch)
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/'backend'))

def audit(event,args):
    if event in ('socket.connect','socket.getaddrinfo','socket.sendto'):
        raise RuntimeError('合成测试禁止网络调用')
    if event=='open' and isinstance(args[0],(str,bytes)):
        p=Path(str(args[0]))
        if any(x.startswith('.env') or ('secret' in x.lower() and p.suffix not in ('.py','.pyc')) for x in p.parts):
            raise PermissionError('合成测试禁止敏感文件读取')
        mode=args[1]
        flags=args[2]
        writing=(isinstance(mode,str) and any(x in mode for x in 'wax+')) or (isinstance(flags,int) and flags & 3)
        if writing and not p.resolve().is_relative_to(ROOT):
            raise PermissionError('合成测试写入必须位于工作区')
sys.addaudithook(audit)

# 原统一 test_env 会启动 Redis 并初始化测试数据库。本任务只执行不需要它们的
# 合成用例，故提供空 bootstrap；测试方法、运行循环、交付和结果合同保持原样。
for name,path in [('tests',ROOT/'backend/tests'),('tests.support',ROOT/'backend/tests/support')]:
    module=types.ModuleType(name);module.__path__=[str(path)];sys.modules[name]=module
sys.modules['tests.support.test_env']=types.ModuleType('tests.support.test_env')
builtins._yxdp2_test_mode=True
builtins._yxdp2_test_isolated=True

from app.core import config
values=dict(YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',LLM_MODEL_NAME='qwen3.8-27b',
    LLM_API_BASE='http://127.0.0.1:8000/synthetic-never-called',
    STORAGE_ROOT=str(scratch/'storage'),SKILL_ASSET_REPO_ROOT=str(scratch/'assets'),
    EXTERNAL_ARTIFACT_ROOT=str(scratch/'artifacts'),MODEL_REGISTRY_ENABLED='false',
    ALLOW_UNSAFE_REPO_STORAGE='true',PATIENT_RECORD_FACTS_ENABLED='true')

names=[
 'test_missing_gaps_is_filled_by_host_but_missing_issues_still_rejected',
 'test_missing_encounter_ref_is_filled_by_host_but_a_different_one_is_rejected',
 'test_structural_errors_still_block',
 'test_other_report_shapes_remain_strict_with_malformed_gaps',
 'test_invalid_foreign_and_not_delivered',
 'test_mixed_receipts_negative_and_annotations_preserved',
]
output=io.StringIO()
with patch.object(config.os,'getenv',side_effect=lambda name,default=None:values.get(name,default)), \
     patch.object(config,'_auto_jwt_secret',return_value='synthetic-inert-value'), \
     patch.object(config,'_load_env_file',side_effect=AssertionError('禁止配置文件读取')), \
     contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
    suite=unittest.defaultTestLoader.loadTestsFromNames([
        'tests.unit.test_patient_record_result_contract.PatientRecordResultContracts.'+n for n in names])
    from tests.unit.test_patient_record_result_contract import PatientRecordResultContracts
    class GapBoundaryTests(PatientRecordResultContracts):
        def test_missing_facts_rejected(self):
            self.report.pop('facts')
            self.assertNotEqual(self.validate()['status'],'success')
            self.report.pop('gaps')
            self.assertNotEqual(self.validate()['status'],'success')
        def test_missing_gaps_matches_explicit_empty(self):
            expected=self.validate()
            self.report.pop('gaps')
            actual=self.validate()
            self.assertEqual(actual['output_object'],expected['output_object'])
            self.assertEqual(actual['audit']['warnings'],expected['audit']['warnings']+['gaps_filled_by_host'])
    suite.addTest(GapBoundaryTests('test_missing_facts_rejected'))
    suite.addTest(GapBoundaryTests('test_missing_gaps_matches_explicit_empty'))
    result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)

source=ROOT/'backend/tests/unit/test_patient_record_result_contract.py'
data=dict(source=str(source.relative_to(ROOT)),source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
    method='现有合成单测，跳过会启动 Redis/PG 的统一 bootstrap；拒绝全部网络；合成临时文件仅在本工作区；未修改后端或测试源文件',
    tests=names+['GapBoundaryTests.test_missing_facts_rejected','GapBoundaryTests.test_missing_gaps_matches_explicit_empty'],tests_run=result.testsRun,failures=len(result.failures),errors=len(result.errors),
    skipped=len(result.skipped),passed=result.wasSuccessful(),real_model_calls=0,real_database_calls=0,
    failed_tests=[test.id() for test,_ in result.failures+result.errors])
# 失败 traceback 只涉及合成数据，但仍不透传配置或任意输出。
if not result.wasSuccessful():
    data['failure_text']='合成测试失败，详见 failed_tests；不透传任意输出'
(OUT/'gaps-tests.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(data,ensure_ascii=False))
sys.exit(0 if result.wasSuccessful() else 1)
