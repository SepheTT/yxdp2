import json,subprocess,time
from pathlib import Path
root=Path(__file__).resolve().parents[3]
out=Path(__file__).resolve().parent
results=[]
for i,name in enumerate(json.loads((out/'frontend-references.json').read_text())):
 start=time.monotonic()
 result=subprocess.run(['/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node',str(root/'frontend/node_modules/tsx/dist/cli.mjs'),name],cwd=root/'frontend',capture_output=True,text=True,timeout=90,env={**__import__('os').environ,'NODE_OPTIONS':''})
 (out/f'frontend-reference-{i:02d}.log').write_text(result.stdout+result.stderr)
 results.append({'file':name,'exit_code':result.returncode,'seconds':round(time.monotonic()-start,3)})
 print(name,result.returncode,flush=True)
(out/'frontend-references-summary.json').write_text(json.dumps(results,indent=2))
raise SystemExit(0 if all(x['exit_code']==0 for x in results) else 1)
