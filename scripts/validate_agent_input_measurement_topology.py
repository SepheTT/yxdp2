"""Exercise worker -> backend -> real Node in isolated local containers.

Requires existing backend/Node images (no image pull/build) and Docker. Creates
only uniquely named test containers/network, with a disposable PostgreSQL DB.
No host ports, production credentials, live sessions or model calls are used.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import time
import uuid


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-image", default="yxdp2-phase6d-backend-contract-smoke:latest")
    parser.add_argument("--node-image", default="medai-agent-runtime:phase6-validation")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    prefix = "measurement-test-" + uuid.uuid4().hex[:10]
    names = {name: f"{prefix}-{name}" for name in ("pg", "backend", "node", "worker")}
    python_token, node_token = "p" * 40, "n" * 40
    created: list[str] = []
    network_created = False
    report: dict = {"schema_version": "input-measurement-topology-validation/v1", "checks": {}}

    def docker(*parts: str, check=True) -> str:
        result = subprocess.run(["docker", *parts], text=True, capture_output=True, timeout=45)
        if check and result.returncode:
            raise RuntimeError(f"docker {parts[0]} failed: {result.stderr or result.stdout}")
        return result.stdout.strip()

    def start(name: str, *parts: str) -> None:
        created.append(names[name])
        docker("run", "--pull=never", "-d", "--name", names[name], *parts)

    def ready(name: str, command: list[str]) -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                docker("exec", names[name], *command)
                return
            except RuntimeError:
                time.sleep(0.25)
        raise RuntimeError(f"{name} not ready: {docker('logs', names[name], check=False)}")

    with tempfile.TemporaryDirectory(prefix=prefix) as directory:
        scratch = Path(directory)
        (scratch / "api.py").write_text(
            "from fastapi import FastAPI\nfrom app.api.internal.agent_runtime import router\n"
            "app = FastAPI()\napp.include_router(router)\n")
        # Reuse the committed measurement fixture and the real calculation;
        # do not fabricate a successful measurement HTTP response.
        (scratch / "seed.mjs").write_text('''
import { readFileSync, writeFileSync } from "node:fs";
import { canonicalSha256 } from "/app/agent-runtime/dist/contracts.js";
import { compactActiveControlledToolHistory, projectControlledGeneratorRequest } from "/app/agent-runtime/dist/runtime/isolated-review-context.js";
import { measureControlledNextInput } from "/app/agent-runtime/dist/runtime/controlled-input-measurement.js";
import { createPostgresTestDatabase } from "/app/agent-runtime/dist/test/postgres-test-utils.js";
const source = readFileSync("/app/agent-runtime/dist/test/controlled-input-measurement.test.js", "utf8");
const fixture = source.slice(source.indexOf("function fixture()"), source.indexOf("\\ntest("));
const f = new Function("canonicalSha256", "compactActiveControlledToolHistory", "projectControlledGeneratorRequest", "bytes", fixture + "\\nreturn fixture();")(
  canonicalSha256, compactActiveControlledToolHistory, projectControlledGeneratorRequest, v => Buffer.byteLength(JSON.stringify(v), "utf8"));
const db = await createPostgresTestDatabase({schema: "agent_runtime"});
await db.pool.query("INSERT INTO agent_runtime.agent_sessions(session_id,created_at_ms,storage_version,next_seq) VALUES ('session',1,1,5)");
await db.pool.query("INSERT INTO agent_runtime.agent_operation_index(session_id,operation_id,run_id,attempt_id,engine_state,snapshot,updated_seq) VALUES ('session','operation','run','attempt','running','{}',1)");
await db.pool.query("INSERT INTO agent_runtime.agent_entries(session_id,id,seq,timestamp_ms,entry_type,payload) VALUES ('session','assistant',2,3,'message',$1)", [JSON.stringify(f.assistant)]);
await db.pool.query("INSERT INTO agent_runtime.agent_registers(session_id,namespace,register_key,value,seq) VALUES ('session','fact.custom','yxdp.model-input-budget/run',$1,3),('session','op.state','operation',$2,4)", [JSON.stringify(f.snapshot.fact),JSON.stringify(f.snapshot.state)]);
writeFileSync("/tmp/validation/fixture.json", JSON.stringify({input: f.input, expected: measureControlledNextInput("run", f.input, f.snapshot)}));
await db.pool.end();
''')
        (scratch / "probe.py").write_text('''
import json, sys, httpx
from pathlib import Path
from app.services.agent_controlled_excerpt_tool_service import _measure_next_input, AgentControlledExcerptToolError
from app.services.agent_input_measurement_client import AgentInputMeasurementClient, AgentInputMeasurementError
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient, AgentRuntimeNodeError
f = json.loads(Path('/tmp/validation/fixture.json').read_text())
i = f['input']
invocation = {'run_id': 'run', 'attempt_id': i['attempt_id'], 'invocation_id': i['invocation_id']}
if sys.argv[1] == 'positive':
    direct = AgentRuntimeNodeClient(timeout_seconds=1)
    try:
        direct.measure_next_input('run', i)
        raise AssertionError('worker unexpectedly reached its own loopback Node')
    except AgentRuntimeNodeError as exc:
        assert exc.code == 'agent_runtime_node_unreachable'
    finally:
        direct.close()
    measured = _measure_next_input(invocation, i['public_result'], i)
    assert measured == f['expected']
    c = AgentInputMeasurementClient()
    try:
        c.measure_next_input('run', {**i, 'invocation_id': 'stale'})
        raise AssertionError('stale identity accepted')
    except AgentInputMeasurementError as exc:
        assert exc.code == 'agent_runtime_input_measurement_invocation_mismatch', exc.code
    finally:
        c.close()
    r = httpx.post('http://backend:8000/internal/agent-runtime/v1/runs/run/measure-next-input', json=i, trust_env=False)
    assert r.status_code == 401
    print(json.dumps({'worker_direct_node_unreachable': True, 'relay_exact_receipt': True,
        'input_bytes': measured['input_bytes'], 'identity_rejected': True, 'unauthenticated_rejected': True}))
else:
    try:
        _measure_next_input(invocation, i['public_result'], i)
        raise AssertionError('stopped Node yielded success')
    except AgentControlledExcerptToolError as exc:
        assert exc.code == 'agent_controlled_input_measurement_unavailable'
        assert exc.details == {'measurement_error_code': 'agent_runtime_node_unreachable'}
        print(json.dumps({'stopped_node_is_typed_failure': True}))
''')
        try:
            docker("network", "create", "--internal", prefix)
            network_created = True
            start("pg", "--network", prefix, "--network-alias", "pg", "--tmpfs", "/var/lib/postgresql/data",
                  "-e", "POSTGRES_PASSWORD=test-only", "-e", "POSTGRES_DB=agent_runtime_test", "postgres:16-alpine")
            ready("pg", ["pg_isready", "-U", "postgres"])
            python_common = ["--network", prefix, "-e", "PYTHONPATH=/app:/tmp/validation",
                "-e", "AGENT_RUNTIME_PYTHON_GATEWAY_URL=http://backend:8000",
                "-e", f"AGENT_RUNTIME_PYTHON_SERVICE_TOKEN={python_token}",
                "-e", f"AGENT_RUNTIME_NODE_SERVICE_TOKEN={node_token}", "-e", "JWT_SECRET=local-topology-test-only-secret",
                "-e", "AGENT_RUNTIME_ENABLED=true", "-e", "LLM_MOCK_MODE=true",
                "-e", "AGENT_RUNTIME_GRANT_DERIVATION_KEY=local-topology-test-derivation-key-12345",
                "-e", "PG_DSN=postgresql://postgres:test-only@pg:5432/agent_runtime_test"]
            # docker cp works with remote/VM daemons too; bind mounts can silently
            # point at empty guest paths when the worktree is in host /private/tmp.
            for role in ("backend", "worker"):
                start(role, *python_common, "--network-alias", role, args.backend_image,
                      "python", "-c", "import time; time.sleep(600)")
                docker("cp", str(root / "backend" / "app"), f"{names[role]}:/app/")
                docker("exec", names[role], "python", "-c", "import os; os.makedirs('/tmp/validation', exist_ok=True)")
                docker("cp", str(scratch) + "/.", f"{names[role]}:/tmp/validation")
            docker("exec", names["backend"], "python", "-c", "from app.core.database_pg import init_pg_tables; init_pg_tables()")
            docker("exec", "-d", names["backend"], "python", "-m", "uvicorn", "api:app",
                   "--host", "0.0.0.0", "--port", "8000")
            ready("backend", ["python", "-c", "import httpx; assert httpx.get('http://127.0.0.1:8000/openapi.json').status_code == 200"])
            start("node", "--network", f"container:{names['backend']}", "--entrypoint", "node",
                  "-e", "NODE_ENV=test", "-e", "AGENT_RUNTIME_ENABLED=true",
                  "-e", f"AGENT_RUNTIME_SERVICE_TOKEN={node_token}",
                  "-e", "AGENT_RUNTIME_PYTHON_GATEWAY_URL=http://127.0.0.1:8000",
                  "-e", f"AGENT_RUNTIME_PYTHON_SERVICE_TOKEN={python_token}",
                  "-e", "AGENT_RUNTIME_PG_DSN=postgresql://postgres:test-only@pg:5432/agent_runtime_test",
                  args.node_image, "-e", "setInterval(()=>{}, 60000)")
            docker("cp", str(root / "agent-runtime" / "dist"), f"{names['node']}:/app/agent-runtime/")
            docker("cp", str((root / "agent-runtime" / "node_modules").resolve()) + "/.", f"{names['node']}:/app/agent-runtime/node_modules")
            docker("cp", str(root / "backend" / "app" / "contracts"), f"{names['node']}:/app/")
            docker("exec", names["node"], "node", "-e", "require('fs').mkdirSync('/tmp/validation', {recursive:true})")
            docker("cp", str(scratch) + "/.", f"{names['node']}:/tmp/validation")
            docker("exec", "-e", "AGENT_RUNTIME_TEST_PG_DSN=postgresql://postgres:test-only@pg:5432/agent_runtime_test",
                   names["node"], "node", "/tmp/validation/seed.mjs")
            docker("cp", f"{names['node']}:/tmp/validation/fixture.json", str(scratch / "fixture.json"))
            for role in ("worker", "backend"):
                docker("cp", str(scratch / "fixture.json"), f"{names[role]}:/tmp/validation/fixture.json")
            docker("exec", "-d", names["node"], "node", "dist/server.js")
            ready("backend", ["python", "-c", "import httpx; assert httpx.get('http://127.0.0.1:8091/readyz').status_code == 200"])
            report["checks"].update(json.loads(docker("exec", names["worker"], "python", "/tmp/validation/probe.py", "positive")))
            # Stop only our fixture's Node, never an existing service.
            docker("stop", "--time", "2", names["node"])
            report["checks"].update(json.loads(docker("exec", names["worker"], "python", "/tmp/validation/probe.py", "negative")))
            report["passed"] = True
        except Exception:
            print(docker("logs", names["node"], check=False), flush=True)
            print(docker("exec", names["backend"], "python", "-c",
                "import json,httpx,os; f=json.load(open('/tmp/validation/fixture.json')); "
                "r=httpx.post('http://127.0.0.1:8091/internal/v1/runs/run/measure-next-input', "
                "headers={'Authorization':'Bearer '+os.environ['AGENT_RUNTIME_NODE_SERVICE_TOKEN']},json=f['input']); "
                "print(r.status_code, r.text)", check=False), flush=True)
            raise
        finally:
            for name in reversed(created):
                docker("rm", "-f", name, check=False)
            if network_created:
                docker("network", "rm", prefix, check=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
