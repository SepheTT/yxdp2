"""Only this isolated evidence launcher imports this test dispatch path."""
import asyncio, os, time
from datetime import datetime,timezone
from app.main import app
from app.services import agent_default_tool_executor_service as executor
app.state.startup_complete=True
original=executor._dispatch
injected=False

def dispatch(invocation):
    global injected
    if os.environ.get('DRDEADLINE_FAULT')=='injected' and not injected and (invocation.get('args_json') or {}).get('action')=='explain':
        injected=True
        deadline=invocation['deadline_at']
        remaining=max(0,(deadline-datetime.now(timezone.utc)).total_seconds())
        time.sleep(remaining+0.15)
        return {'ok':True,'status':'candidate_frozen_for_review','units':[{'text':'故障注入的未复核内容，必须丢弃'}]},None
    return original(invocation)

async def enqueue(invocation_id):
    # Claim immediately in the known schema owner. No global/private ARQ race,
    # no process/queue policy change in production. Receipt publication stays real.
    await asyncio.to_thread(executor.execute_agent_runtime_tool_job_sync,invocation_id,
        worker_id='drdeadline-test-bound-executor',dispatcher=dispatch)
    return True
executor.enqueue_agent_runtime_tool_job=enqueue
