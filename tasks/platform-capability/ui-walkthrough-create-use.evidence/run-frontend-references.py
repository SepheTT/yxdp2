import json,subprocess,time
from pathlib import Path
root=Path(__file__).resolve().parents[3]
out=Path(__file__).resolve().parent
results=[]
for i,name in enumerate(json.loads((out/'frontend-references.json').read_text())):
 start=time.monotonic()
 result=subprocess.run([str(root/'frontend/node_modules/.bin/tsx'),name],cwd=root/'frontend',capture_output=True,text=True,timeout=90)
 (out/f'frontend-reference-{i:02d}.log').write_text(result.stdout+result.stderr)
 results.append({'file':name,'exit_code':result.returncode,'seconds':round(time.monotonic()-start,3)})
 print(name,result.returncode,flush=True)
(out/'frontend-references-summary.json').write_text(json.dumps(results,indent=2))
raise SystemExit(0 if all(x['exit_code']==0 for x in results) else 1)
