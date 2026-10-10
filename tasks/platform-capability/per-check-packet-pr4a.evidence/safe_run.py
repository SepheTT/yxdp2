import subprocess,sys,json,hashlib,re
from pathlib import Path
HERE=Path(__file__).resolve().parent
name=sys.argv[1]
assert name in ("inventory.py","run_tests.py","run_real_s4.py","final_state.py","context_preflight.py","saved_diagnostics.py")
cmd=["/Users/ryan/Documents/dev/vscodeprjs/yxdp2/scripts/dev/run-with-local-env.sh","/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python",str(HERE/name),*sys.argv[2:]]
p=subprocess.Popen(cmd,cwd=HERE.parents[2],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
h=hashlib.sha256();count=0
for raw in p.stdout:
 h.update(raw);count+=len(raw)
 line=raw.decode(errors="replace").strip()
 if re.fullmatch(r"inventory_saved|context_preflight_saved|saved_diagnostics_saved|pg_stat_activity [0-9]+|(?:before|focused|platform) exit [0-9]+|real_acceptance_finished|real_runner_stopped [A-Za-z_]+ [A-Za-z_]*|final_state_saved|final_state_failed [A-Za-z_]+",line):print(line,flush=True)
rc=p.wait()
HERE.joinpath(name.replace(".py","")+"-exec.json").write_text(json.dumps(dict(exit_code=rc,output_bytes=count,output_hash=h.hexdigest())))
print("runner_exit",rc,flush=True)
sys.exit(rc)
