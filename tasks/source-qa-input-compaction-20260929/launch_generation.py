import hashlib,json,os,secrets,subprocess,sys,threading
from pathlib import Path
P=Path(__file__).parent
execute='--execute' in sys.argv
inputs=json.loads((P/'inputs.json').read_text())
items=[];mapping={}
for r in inputs:
 keys=['before','after']
 if secrets.randbelow(2):keys.reverse()
 arms=[{'label':label,'messages':r[key]} for label,key in zip(['X','Y'],keys)]
 mapping[str(r['number'])]=dict(zip(['X','Y'],keys))
 if secrets.randbelow(2):arms.reverse()
 items.append({'number':r['number'],'frozen':r['frozen'],'arms':arms,
  'sources':r['sources'],'traces':r['traces'],'before':r['before']})
if execute:
 with (P/'sealed-mapping.json').open('x') as f:json.dump(mapping,f)
 os.chmod(P/'sealed-mapping.json',0o600)
script='INPUT='+repr({'items':items,'execute':execute})+'\n'+(P/'remote_generate.py').read_text()
compile(script,'isolated-generation','exec')
prefix='generation' if execute else 'production-construction-preflight'
with (P/(prefix+'-started.json')).open('x') as f:
 json.dump({'script_sha256':hashlib.sha256(script.encode()).hexdigest(),
  'preregistration_sha256':hashlib.sha256((P/'preregistered-report.md').read_bytes()).hexdigest(),
  'input_proof_sha256':hashlib.sha256((P/'input-proof.json').read_bytes()).hexdigest(),
  'max_calls':10 if execute else 0,'retry':False},f,indent=2)
with (P/(prefix+'.jsonl')).open('x') as out,(P/(prefix+'.stderr')).open('x') as err:
 proc=subprocess.Popen(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','-i','/Users/ryan/Downloads/id_rsa',
  '-p','22322','root@123.182.124.194','docker','exec','-i','medai-os-prod-backend-1','python','-B','-'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=err,text=True)
 def feed():proc.stdin.write(script);proc.stdin.close()
 thread=threading.Thread(target=feed);thread.start()
 for line in proc.stdout:
  out.write(line);out.flush();os.fsync(out.fileno())
  r=json.loads(line)
  # Keep answers, order and timing hidden until blind review.
  if r['type']=='route':print('route verified',r['number'],r['model'],r['thinking'],flush=True)
  elif r['type']=='result':print('one generation completed',flush=True)
  elif r['type']=='complete':print('generation calls',r['generation_calls'],flush=True)
 thread.join();code=proc.wait()
print('exit',code);raise SystemExit(code)
