import subprocess,sys,json,hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent
p=subprocess.run(['/Users/ryan/Documents/dev/vscodeprjs/yxdp2/scripts/dev/run-with-local-env.sh','/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python',str(HERE/sys.argv[1]),*sys.argv[2:]],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,cwd=HERE.parents[2])
result=dict(exit_code=p.returncode,output_bytes=len(p.stdout),output_hash=hashlib.sha256(p.stdout).hexdigest())
(HERE/(Path(sys.argv[1]).stem+'-exec.json')).write_text(json.dumps(result))
import re
for line in p.stdout.decode(errors='replace').splitlines():
 if re.match(r'^\s*File "[^"\n]+", line [0-9]+',line):
  print(line.split(', in ')[0])
 if re.match(r'^[A-Za-z]+Error:',line):print(line.split(':')[0])
print(json.dumps(result))
sys.exit(p.returncode)
