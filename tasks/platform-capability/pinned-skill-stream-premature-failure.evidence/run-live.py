"""Same product HTTP routes against an isolated ASGI instance and empty DB.
Only model registry configuration is copied in memory; no production skill/data writes.
"""
import os, sys, json, time, threading, subprocess, uuid, tempfile, socket
from urllib.parse import quote
from pathlib import Path
from dataclasses import replace
import psycopg, httpx
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from app.core.config import get_settings
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
base = get_settings()
parts = conninfo_to_dict(base.pg_dsn); source = base.pg_dsn
parts['dbname'] = 'postgres'; admin = make_conninfo(**parts)
name = 'pinnedstream_live_' + uuid.uuid4().hex[:10]
parts['dbname'] = name
target = 'postgresql://' + quote(parts.get('user','postgres')) + ':' + quote(parts.get('password','')) + '@' + parts.get('host','127.0.0.1') + ':' + parts.get('port','5432') + '/' + name
summary = {'actor_role': 'member', 'transport': 'product HTTP routes / isolated ASGI', 'model_request_limit': 20}
redis_process = None; created = False
prior_count=json.loads((OUT/'live-summary.json').read_text()).get('total_real_model_requests',0) if (OUT/'live-summary.json').exists() else 0
model_calls = []; lock = threading.Lock()
original_send = httpx.Client.send
original_async_send = httpx.AsyncClient.send

def count_request(request):
    if request.url.host in {'testserver', '127.0.0.1', 'localhost', '::1'}: return
    with lock:
        if prior_count + len(model_calls) >= 20: raise RuntimeError('live model request limit reached')
        model_calls.append({'number': len(model_calls)+1, 'path_kind': 'chat' if 'completions' in request.url.path else 'other'})
    (OUT/'live-request-count.json').write_text(json.dumps({'count':prior_count+len(model_calls),'limit':20}))

def send(self, request, *args, **kwargs):
    count_request(request); return original_send(self,request,*args,**kwargs)
async def async_send(self,request,*args,**kwargs):
    count_request(request); return await original_async_send(self,request,*args,**kwargs)

try:
    with psycopg.connect(admin,autocommit=True) as conn:
        count=conn.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
        if count>=45: raise RuntimeError('database capacity preflight failed')
        summary['pg_stat_activity']=count
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    created=True
    with tempfile.TemporaryDirectory(prefix='pinnedstream-live-') as temp:
        port=6437
        with socket.socket() as sock:
            if sock.connect_ex(('127.0.0.1',port))==0: raise RuntimeError('isolated redis port occupied')
        redis_process=subprocess.Popen(['/opt/homebrew/bin/redis-server','--bind','127.0.0.1','--port',str(port),'--save','','--appendonly','no'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        os.environ.update(PG_DSN=target, REDIS_URL='redis://127.0.0.1:6437/13', STORAGE_ROOT=temp,
            PG_POOL_MIN_SIZE='1', PG_POOL_MAX_SIZE='3', LLM_MOCK_MODE='false')
        import redis
        for _ in range(50):
            try:
                redis.Redis(host='127.0.0.1',port=port).ping();break
            except redis.ConnectionError: time.sleep(.1)
        get_settings.cache_clear()
        from app.core.database_pg import init_pg_tables
        init_pg_tables()
        # Existing registry route, technical health/qualification rows only. Never patient documents.
        tables=['llm_provider','llm_model_registry','llm_task_routing','llm_config_version','llm_capability_health','llm_config_snapshot']
        from app.core.forbidden_models import assert_api_base_allowed, assert_model_allowed
        with psycopg.connect(source,row_factory=dict_row) as src, psycopg.connect(target,row_factory=dict_row) as dst:
            from app.core.database_pg import metadata
            from psycopg.types.json import Jsonb
            for table in tables:
                rows=src.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(table))).fetchall()
                if table=='llm_provider':
                    for row in rows: assert_api_base_allowed(row['api_base'], where='isolated_validation')
                if table=='llm_model_registry':
                    for row in rows: assert_model_allowed(row['model_name'], where='isolated_validation')
                dst.execute(sql.SQL('DELETE FROM {}').format(sql.Identifier(table)))
                for row in rows:
                    columns=list(row)
                    values=[Jsonb(value) if isinstance(value,(dict,list)) else value for value in row.values()]
                    dst.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(sql.Identifier(table),sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(sql.Placeholder() for _ in columns)),values)
            from app.services.auth_service import create_user
            actor=create_user(dst,username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS'],role='member',display_name='合成验证用户')
        from app.main import app
        app.state.startup_complete=True
        # If a domain task is invoked, claim immediately with this worktree's executor.
        import asyncio
        from app.services import agent_default_tool_executor_service as executor
        async def enqueue(invocation_id):
            await asyncio.to_thread(executor.execute_agent_runtime_tool_job_sync,invocation_id,
                worker_id='pinnedstream-bound-executor',dispatcher=executor._dispatch)
            return True
        executor.enqueue_agent_runtime_tool_job=enqueue
        httpx.Client.send=send; httpx.AsyncClient.send=async_send
        from fastapi.testclient import TestClient
        captures=[]
        class CaptureStream:
            async def __call__(self, scope, receive, send):
                started=time.monotonic()
                async def capture(message):
                    if scope.get('path','').endswith('/messages') and message['type']=='http.response.body':
                        body=message.get('body',b'').decode('utf-8')
                        if body: captures.append({'at_ms':round((time.monotonic()-started)*1000), 'body':body})
                    await send(message)
                await app(scope,receive,capture)
        client=TestClient(CaptureStream(),raise_server_exceptions=False)
        def data(response, stage):
            if not response.is_success:
                summary['failed_stage']=stage; summary['http_status']=response.status_code
                # Store only the code, never full API/error/model or credential bodies.
                body=response.json(); detail=body.get('detail') if isinstance(body,dict) else None
                if isinstance(detail,str) and len(detail)<120 and all(c.isalnum() or c in '_ -' for c in detail): summary['error_code']=detail
                raise RuntimeError(stage+' failed')
            value=response.json();return value.get('data',value)
        auth=data(client.post('/api/v1/auth/login',json={'username':os.environ['STUDIO_USER'],'password':os.environ['STUDIO_PASS']}),'login')
        client.headers['Authorization']='Bearer '+(auth.get('access_token') or auth.get('token'))
        form={'mode':'ability','name':'合成验证药历生成','processing':'material','purpose':'按合成病例整理药历，供软件验证',
            'input':'上传一份病例文件（PDF、Word 或文本），或直接粘贴病历文字',
            'steps':'先读取全部输入材料，再按九个栏目整理；缺失内容标注未提供，不补充年份。',
            'output':'九个栏目：来源标记、主诉、现病史、既往史、用药、检查、评估、建议、缺失信息。需要可下载的 Word 文件。来源标记必须保留材料中原有验证编号。',
            'checks':'','basis':'','notes':'本轮只用合成材料','assets':[],'basis_file_ids':[]}
        draft=data(client.post('/api/v1/general-authoring/forms',json={'create_request_id':str(uuid.uuid4()),'form':form}),'create')
        fid=draft['form_draft_id'];rev=draft['revision']
        prepared=data(client.post(f'/api/v1/general-authoring/forms/{fid}/prepare',json={'expected_revision':rev}),'prepare')
        result=data(client.post(f'/api/v1/general-authoring/forms/{fid}/generate',json={'expected_revision':rev,'prepared_hash':prepared['prepared_hash'],'checks_review_hash':prepared['checks_review_hash']}),'generate')
        sid,vid=result['skill_id'],result['version_id']; summary.update(skill_id=sid,version_id=vid)
        preview=client.post(f'/api/v1/skill-editor/{sid}/versions/{vid}/preview-stream',json={'inputs':{'input':'【合成病例】验证编号 TRIAL-184。模拟成人，上腹不适，病例未提供具体年份。'},'input_files':[]})
        if not preview.is_success: raise RuntimeError('preview HTTP failed')
        with psycopg.connect(target,row_factory=dict_row) as conn:
            trial=conn.execute("SELECT run_id,status,output FROM general_runs WHERE skill_id=%s AND run_purpose='studio_eval' ORDER BY created_at DESC",(sid,)).fetchone()
        summary['trial_status']=trial['status']; assert trial['status']=='success'
        current=data(client.get(f'/api/v1/general-authoring/forms/{fid}'),'restore')
        data(client.put(f'/api/v1/general-authoring/forms/{fid}',json={'expected_revision':current['revision'],'form':form,'preview_run_id':trial['run_id']}),'link-preview')
        data(client.post(f'/api/v1/skills/{sid}/publish',json={'version_id':vid,'release_note':'合成验证'}),'publish')
        session=data(client.post('/api/v1/chat/pinned-sessions/resolve',json={'skill_id':sid}),'pinned-session')
        chatid=session['session_id'];summary['session_id']=chatid
        # Same multipart library upload as ChatView. The marker is absent from the message/prompt.
        synthetic='【合成病例，仅用于软件验证】\n验证编号 FILE-739-UNIQUE。成年模拟病例，上腹不适三日。既往史未提供，病例未写年份。模拟用药：合成药物A，剂量未提供。'
        upload=data(client.post('/api/v1/library/files/upload',files=[('files',('synthetic-case.txt',synthetic.encode(),'text/plain'))],data={'library_category':'my_files','visibility_scope':'user','upload_origin':'chat'}),'upload')
        fileid=upload['files'][0]['file_id'];summary['file_id']=fileid
        response=client.post(f'/api/v1/chat/sessions/{chatid}/messages',json={'content':'根据上传的合成病例生成药历','file_ids':[fileid],'client_message_id':str(uuid.uuid4())})
        if not response.is_success: raise RuntimeError('chat HTTP failed')
        with psycopg.connect(target,row_factory=dict_row) as conn:
            run=conn.execute("SELECT run_id,status,output,agent_trace_json,input_files_json FROM general_runs WHERE skill_id=%s AND run_purpose='pinned_skill_chat' ORDER BY created_at DESC",(sid,)).fetchone()
            messages=conn.execute('SELECT role,content FROM chat_messages WHERE session_id=%s ORDER BY seq',(chatid,)).fetchall()
        if not run: raise RuntimeError('chat run missing')
        output=run['output'] or ''; trace=json.loads(run['agent_trace_json'] or '{}')
        summary.update(chat_run_id=run['run_id'],chat_status=run['status'],file_marker_in_output='FILE-739-UNIQUE' in output,
            read_uploaded_file_in_trace='read_uploaded_file' in json.dumps(trace),attachment_frozen=fileid in json.loads(run['input_files_json'] or '[]'),
            final_message_has_marker=any(m['role']=='assistant' and 'FILE-739-UNIQUE' in (m['content'] or '') for m in messages))
        (OUT/'synthetic-case.txt').write_text(synthetic);(OUT/'synthetic-output.md').write_text(output)
        assert run['status']=='success' and summary['file_marker_in_output'] and summary['read_uploaded_file_in_trace'] and summary['final_message_has_marker']
        # Full ordered event sequence; internal metadata omitted by explicit public field allowlists.
        wire=[]
        for capture in captures:
            for line in capture['body'].splitlines():
                kind, sep, raw=line.partition(':')
                if not sep: continue
                obj=json.loads(raw)
                if kind=='9': obj={k:obj[k] for k in ('toolCallId','toolName','args') if k in obj}
                if kind=='2':
                    safe=[]
                    for part in obj:
                        if part.get('type')=='run_progress':
                            part={k:part[k] for k in ('type','toolCallId','runId') if k in part}|{'events':[{k:e[k] for k in ('seq','event_type','status','label','created_at') if k in e} for e in part.get('events',[])]}
                        elif part.get('type')!='keepalive': part={'type':part.get('type')}
                        safe.append(part)
                    obj=safe
                if kind=='a':
                    parsed=json.loads(obj['result'])
                    obj={'toolCallId':obj['toolCallId'],'result':json.dumps({k:parsed[k] for k in ('run_id','status','output','output_type','error','error_code') if k in parsed},ensure_ascii=False)}
                wire.append({'at_ms':capture['at_ms'],'line':kind+':'+json.dumps(obj,ensure_ascii=False)})
        (OUT/'stream-events.json').write_text(json.dumps(wire,ensure_ascii=False,indent=2))
        summary['stream_lines']=len(wire)
        summary['stream_has_finish']=any(x['line'].startswith('d:') for x in wire)
        summary['result']='passed'
except Exception as exc:
    summary['result']='failed';summary['exception_type']=type(exc).__name__
    import traceback
    frame=traceback.extract_tb(exc.__traceback__)[-1]
    summary['exception_location']={'file':Path(frame.filename).name,'line':frame.lineno,'function':frame.name}
finally:
    summary['real_model_requests']=len(model_calls)
    summary['total_real_model_requests']=prior_count+len(model_calls)
    from app.core.database import close_pool
    close_pool()
    from app.core.database_pg import get_engine
    if get_engine.cache_info().currsize: get_engine().dispose();get_engine.cache_clear()
    if redis_process is not None: redis_process.terminate();redis_process.wait(timeout=10)
    if created:
        with psycopg.connect(admin,autocommit=True) as conn:
            conn.execute('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s',(name,))
            conn.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
    summary['isolated_database_deleted']=created
    (OUT/'live-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print(json.dumps(summary,ensure_ascii=False))
