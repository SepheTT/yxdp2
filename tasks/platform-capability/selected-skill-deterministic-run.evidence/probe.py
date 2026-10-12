import os,json,httpx
from app.core.database import get_conn,fetch_one
from pathlib import Path
out=Path(__file__).parent
sid=json.loads((out/'live-submitted.json').read_text())[0]['session_id']
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 row=fetch_one(c,"SELECT frozen_target_json FROM agent_host_runs WHERE frozen_target_json->>'chat_session_id'=%s",(sid,))
 if row: print('frozen timeouts',[(x['name'],x['timeout_ms']) for x in row['frozen_target_json']['tool_specs'] if x['name']=='run_skill'])
from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
print('Node profile default timeouts',[(x['name'],x['timeout_ms']) for x in get_default_agent_tool_specs() if x['name']=='run_skill'])
with httpx.Client(timeout=15) as cl:
 r=cl.post('http://127.0.0.1:8037/api/v1/auth/login',json={'username':os.environ['STUDIO_USER'],'password':os.environ['STUDIO_PASS']});r.raise_for_status()
 cl.headers['Authorization']='Bearer '+(r.json().get('data') or r.json())['access_token']
 r=cl.post(f'http://127.0.0.1:8037/api/v1/chat/sessions/{sid}/cancel');print('isolated cancellation status',r.status_code)
