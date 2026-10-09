import os
os.environ['YXDP2_TEST_MODE']='1'
os.environ['LLM_MOCK_MODE']='true'
import builtins
builtins._yxdp2_test_mode=True
import io,json,logging,threading,time,subprocess
from http.server import HTTPServer,BaseHTTPRequestHandler
from pathlib import Path
import httpx
from rich.console import Console
from rich.logging import RichHandler
from app.services.agent_runtime_node_client import SuccessfulPollingFilter
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(b'{}')
    def log_message(self,*args): pass
server=HTTPServer(('127.0.0.1',0),Handler)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
url='http://127.0.0.1:'+str(server.server_port)
before=io.StringIO();after=io.StringIO()
handlers=[]
for out in (before,after):
    h=RichHandler(console=Console(file=out,width=80,color_system=None),show_path=False)
    handlers.append(h)
handlers[1].addFilter(SuccessfulPollingFilter(url))
log=logging.getLogger('httpx');log.setLevel(logging.INFO)
for h in handlers:log.addHandler(h)
entries=[];start=time.monotonic();n=0
try:
    with httpx.Client(timeout=2,trust_env=False) as c:
        while time.monotonic()-start<60:
            for path in ('/internal/v1/runs/local-session-run','/internal/v1/runs/local-session-run/events?after_seq=0'):
                t=time.monotonic();r=c.get(url+path);r.raise_for_status()
                entries.append({'event':'agent_runtime_http','request_id':str(n),'run_id':'local-session-run','method':'GET','route':path.split('?')[0],'status':r.status_code,'duration_ms':(time.monotonic()-t)*1000})
                n+=1
            time.sleep(0.05)
finally:
    for h in handlers:log.removeHandler(h)
    server.shutdown();server.server_close();thread.join()
root=Path(__file__).resolve().parents[3]
js="""import {writeHttpRequestLog} from './agent-runtime/dist/http-request-log.js';
let input=''; for await(const chunk of process.stdin) input+=chunk;
let before=0, after=0, beforeBytes=0, afterBytes=0;
for(const entry of JSON.parse(input)) { before++;beforeBytes+=Buffer.byteLength(JSON.stringify({...entry,duration_ms:Math.round(entry.duration_ms)})+'\\n');writeHttpRequestLog(entry,line=>{after++;afterBytes+=Buffer.byteLength(line);}); }
console.log(JSON.stringify({before_lines:before,after_lines:after,before_bytes:beforeBytes,after_bytes:afterBytes}));"""
r=subprocess.run(['/opt/homebrew/opt/node@22/bin/node','--input-type=module','-e',js],input=json.dumps(entries),text=True,capture_output=True,cwd=root,check=True)
result={'kind':'isolated_loopback_HTTP_poll_session_same_requests_shadow_before_after','duration_seconds':round(time.monotonic()-start,2),'requests':n,'backend':{'before_lines':len(before.getvalue().splitlines()),'after_lines':len(after.getvalue().splitlines()),'before_bytes':len(before.getvalue().encode()),'after_bytes':len(after.getvalue().encode())},'agent_runtime':json.loads(r.stdout),'max_request_duration_ms':round(max(e['duration_ms'] for e in entries),2),'existing_services_restarted':False,'production_traffic_measurement':False}
(root/'tasks/evidence/polling-log-noise/minute-comparison.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result))
