"""Run a verification command with credential-bearing diagnostics filtered before storage."""
import re
import subprocess
import sys
from pathlib import Path

def clean(line):
    line=re.sub(r'(?i)(postgres(?:ql)?(?:\+psycopg)?|redis|https?)://[^\s/@]+:[^\s/@]*@',r'\1://[redacted]@',line)
    return re.sub(r'(?i)((?:password|api_key|secret|access_token)\s*[=:]\s*)[^\s,;]+',r'\1[redacted]',line)

if __name__=='__main__':
    log=Path(sys.argv[1])
    with log.open('w') as output:
        proc=subprocess.Popen(sys.argv[2:],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        for line in proc.stdout:
            text=clean(line);output.write(text);output.flush();print(text,end='',flush=True)
        code=proc.wait()
    raise SystemExit(code)
