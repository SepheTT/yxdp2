"""Execute a supplied Python runner, exposing only fixed status lines."""
import hashlib, json, re, subprocess, sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
name=sys.argv[1]
if name not in ('query_probe.py','run_real_s4.py','analyze_results.py','delivery_quality.py','run-status.py','duration_probe.py','final_state.py'):
    raise SystemExit('runner_not_allowed')
command=['/Users/ryan/Documents/dev/vscodeprjs/yxdp2/scripts/dev/run-with-local-env.sh',
         '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python',str(HERE/name)]
h=hashlib.sha256();count=0
process=subprocess.Popen(command,cwd=HERE.parents[2],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
for raw in process.stdout:
    h.update(raw);count+=len(raw)
    line=raw.decode(errors='replace').strip()
    if re.fullmatch(r'(selection|duration) (before|after) pages [0-9,None]+ target_term_count [0-6]',line) or re.fullmatch(r'final_state_saved|s4_status [a-z_]+ calls [0-9]+ sealed_packets [0-9]+|delivery_projection_saved|real_acceptance_finished|real_runner_stopped [A-Za-z_]+ [A-Za-z_]*|comparison_saved runs [0-9]+ forms_identical (True|False)|comparison_stopped [A-Za-z_]+',line):
        print(line,flush=True)
rc=process.wait()
(HERE/(name.replace('.py','')+'-exec.json')).write_text(json.dumps(dict(exit_code=rc,output_bytes=count,output_hash=h.hexdigest())))
print('runner_exit',rc,flush=True)
sys.exit(rc)
