import json,hashlib
from pathlib import Path
from app.core.database import get_conn,fetch_one
out=Path(__file__).parent
results=json.loads((out/'live-results.json').read_text())
ppi=next(x for x in results if x['tag']=='PPI-selected')
origin=next(x for x in results if x['tag']=='PPI-discovery')['turn']['runtime_run_id']
case=Path('/private/tmp/claude-501/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/adf39573-044a-4822-8b18-bd9f12d6dab4/scratchpad/synthetic-case.txt').read_text()
with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 child=fetch_one(conn,'SELECT status,inputs_json,options_json FROM general_runs WHERE run_id=%s',(ppi['children'][0]['run_id'],))
 host=fetch_one(conn,'SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id=%s',(origin,))
 inputs=json.loads(child['inputs_json']) if isinstance(child['inputs_json'],str) else child['inputs_json']
 options=json.loads(child['options_json']) if isinstance(child['options_json'],str) else child['options_json']
 frozen=host['frozen_target_json']
 proof={'original_collector_exact_input_check':ppi['pass'],'existing_pinned_input_wrapper_preserved':inputs['input_text']!=case and case in inputs['input_text'],
  'host_frozen_request_matches_synthetic_case':frozen['execution_request']==case,'dedicated_original_user_request_matches_synthetic_case':options['original_user_request']==case,
  'parent_agent_lineage_preserved':options.get('parent_agent_run_id')==origin,'selected_skill_status':child['status'],
  'scope':'existing dedicated continuation regression; A/B exact original request checked separately',
  'synthetic_case_sha256':hashlib.sha256(case.encode()).hexdigest()}
 proof['regression_pass']=all([proof['host_frozen_request_matches_synthetic_case'],proof['dedicated_original_user_request_matches_synthetic_case'],proof['parent_agent_lineage_preserved'],case in inputs['input_text'],child['status']=='success'])
 (out/'ppi-regression-proof.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
 print('PPI original route regression',proof['regression_pass'])
