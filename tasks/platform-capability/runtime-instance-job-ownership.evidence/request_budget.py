import fcntl
import json
import os
from pathlib import Path
import httpx

# Count actual outbound HTTP attempts without capturing requests or credentials.
BUDGET = Path(os.environ['RTI_BUDGET_FILE'])
def reserve(request):
    model_path = request.url.path.endswith(('/chat/completions', '/embeddings', '/rerank'))
    if request.method != 'POST' or (not model_path and request.url.host in ('127.0.0.1', 'localhost', '::1')):
        return
    with BUDGET.open('r+') as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        data = json.load(file)
        if data['requests'] >= 30:
            raise RuntimeError('runtime_ownership_real_request_budget_exhausted')
        data['requests'] += 1
        kind = 'chat' if request.url.path.endswith('/chat/completions') else 'other_model_http'
        data[kind] = data.get(kind, 0) + 1
        file.seek(0)
        json.dump(data, file)
        file.truncate()

sync_send, async_send = httpx.Client.send, httpx.AsyncClient.send
def counted_send(self, request, *args, **kwargs):
    reserve(request)
    return sync_send(self, request, *args, **kwargs)
async def counted_async_send(self, request, *args, **kwargs):
    reserve(request)
    return await async_send(self, request, *args, **kwargs)
httpx.Client.send, httpx.AsyncClient.send = counted_send, counted_async_send

