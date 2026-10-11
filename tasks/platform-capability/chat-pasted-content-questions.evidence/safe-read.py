import sys,re
from pathlib import Path
for name in sys.argv[1:]:
 path,_,span=name.partition("::")
 if Path(path).name.startswith(".env") or "secrets" in Path(path).parts: raise SystemExit("forbidden path")
 bounds=span.split("-") if span else []
 lo=int(bounds[0]) if bounds else 1; hi=int(bounds[-1]) if bounds else 10**9
 print("FILE",path)
 for i,line in enumerate(Path(path).read_text().splitlines(),1):
  if lo<=i<=hi and not re.search(r"(?i)(key|token|secret|password|dsn|postgres(?:ql)?://|redis://|api_base|base_url|studio_pass|姓名|患者编号|住院号)",line): print(f"{i}: {line}")
