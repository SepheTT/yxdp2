"""Related library component regressions, with credential-safe evidence."""
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
tests = sorted((FRONTEND / "src/components/library").glob("*.test.ts*"))
results = []
(EVIDENCE / "frontend-logs").mkdir(exist_ok=True)
for test in tests:
    name = str(test.relative_to(FRONTEND))
    try:
        run = subprocess.run([str(FRONTEND / "node_modules/.bin/tsx"), name],
                             cwd=FRONTEND, capture_output=True, text=True, timeout=90)
        output, code = run.stdout + run.stderr, run.returncode
    except subprocess.TimeoutExpired:
        output, code = "Test timed out after 90 seconds\n", 124
    output = "\n".join("[sensitive output omitted]" if re.search(
        r"(?i)://|password|api_key|token|secret|dsn", line) else line for line in output.splitlines()) + "\n"
    (EVIDENCE / "frontend-logs" / (test.name + ".log")).write_text(output)
    results.append({"test": name, "exit_code": code})
    print(name, "PASS" if code == 0 else "FAIL", flush=True)
(EVIDENCE / "frontend-summary.json").write_text(json.dumps({
    "executed": len(results), "passed": sum(r["exit_code"] == 0 for r in results),
    "failed": sum(r["exit_code"] != 0 for r in results), "results": results}, indent=2) + "\n")
raise SystemExit(0 if all(r["exit_code"] == 0 for r in results) else 1)
