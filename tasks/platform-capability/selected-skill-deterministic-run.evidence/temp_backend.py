"""Validation-only executor ownership and hard HTTP budget; production gates unchanged."""
import asyncio
import json
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit
import httpx
from app.main import app
from app.services import agent_default_tool_executor_service as executor
app.state.startup_complete = True
OUT = Path(__file__).resolve().parent
lock = Lock()
counts = json.loads((OUT/'live-http-budget.json').read_text()) if (OUT/'live-http-budget.json').exists() else {'sent': 0, 'limit': 60, 'models': []}
original_send = httpx.Client.send
original_async_send = httpx.AsyncClient.send

def count(request):
    host = urlsplit(str(request.url)).hostname
    if host in ('localhost', '127.0.0.1', '::1'): return
    with lock:
        if counts['sent'] >= counts['limit']: raise RuntimeError('selected_skill_live_http_budget_exhausted')
        model = None
        try: model = json.loads(request.content).get('model')
        except Exception: pass
        counts['sent'] += 1
        if model and model not in counts['models']: counts['models'].append(model)
        (OUT/'live-http-budget.json').write_text(json.dumps(counts, ensure_ascii=False, indent=2))

def send(client, request, *args, **kwargs):
    count(request)
    return original_send(client, request, *args, **kwargs)
async def async_send(client, request, *args, **kwargs):
    count(request)
    return await original_async_send(client, request, *args, **kwargs)
httpx.Client.send = send
httpx.AsyncClient.send = async_send

async def enqueue(invocation_id):
    # Same executor/claim/dispatch/receipt functions, immediate known schema owner.
    await asyncio.to_thread(executor.execute_agent_runtime_tool_job_sync, invocation_id,
                            worker_id='selectrun-workspace-executor', dispatcher=executor._dispatch)
    return True
executor.enqueue_agent_runtime_tool_job = enqueue
