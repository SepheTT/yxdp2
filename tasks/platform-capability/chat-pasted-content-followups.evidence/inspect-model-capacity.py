import json
from pathlib import Path
from app.core.database import get_conn
from app.services.agent_model_gateway_service import _resolve_current
out=Path(__file__).resolve().parent
record=json.loads(Path('.codex-out/pastefollow/after/long-tail.json').read_text())
# Resolve the exact existing session; report only capacity metadata.
run=record['turns'][0]['runtime_run_id']
from app.core.database import fetch_one
with get_conn() as conn:
    host=fetch_one(conn,'SELECT runtime_session_id,frozen_target_json FROM agent_host_runs WHERE runtime_run_id=%s',(run,))
    resolved,_,qualified=_resolve_current(conn,'default_agent_turn_v1',session_id=host['runtime_session_id'])
    capacity=getattr(resolved,'model_capacity',None)
    result={'qualified':qualified,'model_name':resolved.model_name,'registry_capacity':capacity,'frozen_capacity':host['frozen_target_json'].get('model_capacity'),'parent_request_byte_limit':host['frozen_target_json']['composable_parent_runtime_contract']['max_single_model_input_bytes']}
(out/'model-capacity.json').write_text(json.dumps(result,indent=2,ensure_ascii=False))
print('capacity_metadata_saved',bool(capacity),'parent_byte_limit',result['parent_request_byte_limit'])
