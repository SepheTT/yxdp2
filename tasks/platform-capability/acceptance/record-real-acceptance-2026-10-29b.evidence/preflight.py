"""隔离配置后执行用户指定的过期检查；无凭据、无配置文件读取。"""
import safety
import contextlib
import dataclasses
import hashlib
import io
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
OUT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'backend'))

def guard(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)):
        path = str(args[0]).lower()
        if any(part.startswith('.env') or ('secret' in part and Path(path).suffix not in ('.py', '.pyc')) or part in ('credentials', 'tokens')
               for part in Path(path).parts):
            raise PermissionError('本次取证禁止读取敏感文件')

sys.addaudithook(guard)

@dataclasses.dataclass(frozen=True)
class CatalogOnlySettings:
    feature_general_engine: bool = True
    deep_agent_tool_runtime_enabled: bool = True
    feature_general_workflow_v2: bool = True
    patient_record_facts_enabled: bool = False

from app.core import config
stream = io.StringIO()
script = Path('/Users/ryan/.yxdp2/ops/stale_acceptance.py')
with patch.object(config, 'get_settings', return_value=CatalogOnlySettings()), \
     patch.object(config, '_auto_jwt_secret', return_value='synthetic-inert-value'), \
     patch.object(config, '_load_env_file', side_effect=AssertionError('禁止真实配置加载')), \
     contextlib.redirect_stdout(stream):
    runpy.run_path(str(script), run_name='__main__')
    from app.services import runtime_capability_catalog_service as catalog
    checked=catalog.build_runtime_capability_catalog(None,role='admin',include_resources=False)
bindings = stream.getvalue().strip().split()
result = dict(script=str(script), script_sha256=hashlib.sha256(script.read_bytes()).hexdigest(),
              method='原脚本；get_settings 替换为三个目录开关和事实开关的内存数据类，未调用真实配置加载；敏感文件读取审计门禁开启；指纹另与真实 API 核对',
              stale_bindings=bindings, stale_count=len(bindings), raw_stdout=stream.getvalue())
snapshot=OUT/'snapshot-before.json'
if snapshot.exists():
    live=json.loads(snapshot.read_text())
    local={b['id']:b['implementation_hash'] for e in checked['entries'] for b in e['bindings'] if b['id'] in live['bindings']}
    result['all_binding_hashes_match_live_api']=all(local[k]==live['bindings'][k]['implementation_hash'] for k in live['bindings'])
    assert result['all_binding_hashes_match_live_api']
(OUT/(sys.argv[1] if len(sys.argv)>1 else 'stale-before.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
print(json.dumps(result, ensure_ascii=False))
