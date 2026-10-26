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

names=['tests.unit.test_s3_record_index_partial.S3RecordIndexPartialTests.'+n for n in ['test_sourceless_fact_keeps_issue_with_verified_support_as_manual','test_sourceless_fact_does_not_exempt_remaining_prose_from_mention_check','test_four_verified_facts_survive_sourceless_f10','test_delivered_fact_with_empty_model_refs_uses_existing_source_gate','test_wrong_or_undeclared_fact_still_removes_mixed_issue','test_all_sourceless_facts_still_remove_issue','test_stripped_fact_does_not_repair_other_invalid_placeholders','test_delivered_fact_with_unread_sources_is_not_a_sourceless_fact']]
output=io.StringIO()
with patch.object(config.os,'getenv',side_effect=lambda name,default=None:values.get(name,default)), \
     patch.object(config,'_auto_jwt_secret',return_value='synthetic-inert-value'), \
     patch.object(config,'_load_env_file',side_effect=AssertionError('禁止配置文件读取')), \
     contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
    suite=unittest.defaultTestLoader.loadTestsFromNames(names)
    result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)

source=ROOT/'backend/tests/unit/test_record_facts_first_stage4.py'
data=dict(source=str(source.relative_to(ROOT)),source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),additional_source='backend/tests/unit/test_record_calc_yearless_dates.py',additional_source_sha256=hashlib.sha256((ROOT/'backend/tests/unit/test_record_calc_yearless_dates.py').read_bytes()).hexdigest(),
    method='现有合成单测，跳过会启动 Redis/PG 的统一 bootstrap；拒绝全部网络；合成临时文件仅在本工作区；未修改后端或测试源文件',
    source_hashes={n:hashlib.sha256((ROOT/'backend'/Path(*n.split('.')[:3])).with_suffix('.py').read_bytes()).hexdigest() for n in names},
    tests=names,tests_run=result.testsRun,failures=len(result.failures),errors=len(result.errors),
    skipped=len(result.skipped),passed=result.wasSuccessful(),real_model_calls=0,real_database_calls=0,
    failed_tests=[test.id() for test,_ in result.failures+result.errors])
# 失败 traceback 只涉及合成数据，但仍不透传配置或任意输出。
if not result.wasSuccessful():
    data['failure_text']='合成测试失败，详见 failed_tests；不透传任意输出'
(OUT/'sourceless-contract-tests.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(data,ensure_ascii=False))
sys.exit(0 if result.wasSuccessful() else 1)
