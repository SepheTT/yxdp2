"""Validation-only guard: cap real external HTTP attempts across isolated processes."""
import fcntl, json, os
from pathlib import Path
import httpx

def reserve(request):
    if request.url.host in {'127.0.0.1', 'localhost', '::1'}:
        return
    path=Path(os.environ['AGENT_MODEL_EVALUATION_CAPTURE_DIR']).parent/'external-attempt-count.json'
    with path.open('a+') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX)
        handle.seek(0)
        state=json.loads(handle.read() or '{"attempts":0,"blocked":0}')
        allowed=state['attempts']<10
        state['attempts' if allowed else 'blocked']+=1
        handle.seek(0);handle.truncate();json.dump(state,handle);handle.flush()
    if not allowed:
        raise RuntimeError('validation real-call limit reached')

sync_send=httpx.Client.send
async_send=httpx.AsyncClient.send

def send(self,request,*args,**kwargs):
    reserve(request)
    return sync_send(self,request,*args,**kwargs)

async def async_send_capped(self,request,*args,**kwargs):
    reserve(request)
    return await async_send(self,request,*args,**kwargs)

httpx.Client.send=send
httpx.AsyncClient.send=async_send_capped
