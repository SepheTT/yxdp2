import subprocess,sys,time,os
from pathlib import Path
root=Path(__file__).resolve().parents[3]
p=subprocess.Popen([sys.executable,str(root/'agent-runtime/src/test/fixtures/phase6-capacity-python-gateway.py')],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,cwd=root)
try:
 out,_=p.communicate(timeout=35)
 print(out)
finally:
 if p.poll() is None:
  p.terminate()
  out,_=p.communicate(timeout=15)
  print(out)
 print('fixture exit',p.returncode)
