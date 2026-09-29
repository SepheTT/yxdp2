"""Main-chat Source QA (source-qa/v2) A/B without the pi runtime.

Uses the product functions the chat API uses (create_session, accept_context,
accept_turn, run_source_qa_job); only the pi session provisioning is skipped
(runtime_session_id is a placeholder, Source QA never talks to pi).
Run with PYTHONPATH=<worktree>/backend and the isolated dev-env variables.
Usage: python kb_sourceqa_direct.py <label> <out.json>
"""
import asyncio, json, sys, time, uuid
from app.core.database import get_conn, execute, fetch_one, loads_json
from app.services.chat_service import create_session
from app.services import source_qa_service as sq
from app.services.agent_runtime_chat_adapter import accept_turn

ADMIN = '3313ca4f-1c91-465e-bacd-7eec3b949dff'
QUESTIONS = [
    '“患者入院8小时内查房率”的计算公式是什么？它的分母定义是怎么写的？两处是否一致？',
    '这份通知是哪天发布的？文件要求多久把信息同步到省医疗管理监测系统一次？',
    '“患者入院48小时内转科率”的纳入标准和排除标准分别是什么？',
]
label, out_path = sys.argv[1], sys.argv[2]
results = []
for q in QUESTIONS:
    started = time.time()
    with get_conn() as conn:
        session = create_session(conn, user_id=ADMIN, title=f'KB AB {label}', runtime_kind='pi_v1', session_type='chat')
        sid = session['session_id']
        execute(conn, "UPDATE chat_sessions SET runtime_lifecycle_state='open' WHERE session_id=%s", (sid,))
        session = fetch_one(conn, "SELECT * FROM chat_sessions WHERE session_id=%s", (sid,))
        frozen = sq.accept_context(conn, session=session, actor=ADMIN, is_admin=True, question=q, scope={})
        # Placeholder pi binding (FK only); Source QA never contacts the runtime.
        runtime_sid = f'ab-{uuid.uuid4()}'
        execute(conn, """INSERT INTO agent_session_bindings(session_id,request_id,subject_user_id,department_id,
                         resource_kind,resource_id,runtime_profile,state,activated_at)
                         VALUES (%s,%s,%s,'none','chat_session',%s,'default_agent_v1','active',now())""",
                (runtime_sid, runtime_sid, ADMIN, sid))
        turn = accept_turn(conn, chat_session_id=sid, runtime_session_id=runtime_sid,
                           client_message_id=f'kbab-{uuid.uuid4().hex[:12]}', content=q,
                           dispatch_context={'caller_role': 'admin', 'kb_scope': {}, 'answer_mode': 'source_qa',
                                             'source_qa': frozen, 'execution_request': q})
        conn.commit()
    asyncio.run(sq.run_source_qa_job({}, str(turn['turn_id'])))
    with get_conn() as conn:
        row = fetch_one(conn, "SELECT state, dispatch_context_json FROM chat_agent_turns WHERE turn_id=%s", (turn['turn_id'],))
        ctx = row['dispatch_context_json'] if isinstance(row['dispatch_context_json'], dict) else loads_json(row['dispatch_context_json'])
        res = (ctx.get('source_qa_execution') or {}).get('result') or {}
        docs = [d.get('title') or d.get('doc_title') for d in (frozen.get('context') or {}).get('documents', [])]
    results.append({'question': q, 'seconds': round(time.time() - started), 'turn_state': row['state'],
                    'status': res.get('status'), 'completeness': res.get('completeness'), 'error': res.get('error'),
                    'body': res.get('body'), 'source_ids': res.get('source_ids'), 'calls': res.get('calls'),
                    'scope_docs': docs[:10]})
    print(label, res.get('status'), res.get('completeness'), round(time.time() - started), 's', flush=True)
json.dump(results, open(out_path, 'w'), ensure_ascii=False, indent=1)
