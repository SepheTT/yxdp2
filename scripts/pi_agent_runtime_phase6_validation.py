#!/usr/bin/env python3
"""Deterministic Phase-6 validation entrypoint.

Profiles intentionally invoke isolated fixtures; this script never changes the
product selector or creates a public canary assignment.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import re
import shutil
import selectors
import signal
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
REPORT_ROOT = ROOT / "tasks" / "validation-artifacts" / "agent-runtime-phase6"
CAPACITY_PROFILE_TIMEOUT_SECONDS = 120.0
CAPACITY_TIMEOUT_FIXTURE_SECONDS = 8.0
CAPACITY_TIMEOUT_FIXTURE_HOLD_MS = 30_000

PROFILE_TESTS = {
    "lifecycle": [
        "backend.tests.integration.test_agent_runtime_phase6_migration",
        "backend.tests.integration.test_agent_runtime_phase6_pg",
        "backend.tests.unit.test_agent_runtime_phase6_host_policy",
        "backend.tests.unit.test_default_agent_model_governance",
    ],
    "default-agent": [
        "backend.tests.unit.test_agent_runtime_phase6_host_policy",
        "backend.tests.unit.test_default_agent_model_governance",
        "backend.tests.unit.test_agent_default_policy",
    ],
    "chat-adapter": [
        "backend.tests.unit.test_agent_runtime_phase6_chat_adapter",
    ],
}



def _test_pg_dsn(environment) -> str:
    """Only a dedicated *_test database; never PG_DSN (it is the business DB)."""
    from urllib.parse import urlparse, unquote
    dsn = (environment.get("AGENT_RUNTIME_TEST_PG_DSN") or "").strip()
    database = unquote(urlparse(dsn).path.lstrip("/")) if dsn else ""
    if not database.endswith("_test") or "/" in database:
        raise SystemExit("AGENT_RUNTIME_TEST_PG_DSN must point to a dedicated *_test database; PG_DSN is never used")
    return dsn

def _remaining_seconds(deadline: float) -> float:
    return max(0.001, deadline - time.monotonic())


def _node_version(node: Path, *, deadline: float) -> str | None:
    try:
        return subprocess.check_output(
            [str(node), "--version"],
            text=True,
            timeout=_remaining_seconds(deadline),
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _exact_node_toolchain(*, deadline: float) -> tuple[Path, Path] | None:
    candidates: list[Path] = []
    explicit = os.environ.get("AGENT_RUNTIME_TOOLCHAIN_DIR")
    if explicit:
        candidates.append(Path(explicit))
    candidates.append(ROOT / "third_party" / "node" / "22.19.0-npm-10.9.3")
    resolved = shutil.which("node")
    if resolved:
        candidates.append(Path(resolved).parent.parent)
    for root in candidates:
        node = root / "bin" / "node"
        npm = root / "bin" / "npm"
        if _node_version(node, deadline=deadline) == "v22.19.0" and npm.is_file():
            return node, npm
    return None


def _capacity_command(
    environment: dict[str, str],
    *,
    deadline: float,
    container_name: str,
) -> tuple[list[str] | None, str | None]:
    toolchain = _exact_node_toolchain(deadline=deadline)
    if toolchain is not None:
        node, npm = toolchain
        environment["PATH"] = f"{node.parent}:{environment.get('PATH', '')}"
        return [
            str(npm), "run", "build", "--silent",
        ], str(node)

    docker = shutil.which("docker")
    image = "node:22.19.0-bookworm-slim"
    if docker is None:
        return None, None
    try:
        inspected = subprocess.run(
            [docker, "image", "inspect", image],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=_remaining_seconds(deadline),
        )
    except subprocess.TimeoutExpired:
        return None, None
    if inspected.returncode != 0:
        return None, None
    container_dsn = _test_pg_dsn(environment).replace("@127.0.0.1:", "@host.docker.internal:").replace("@localhost:", "@host.docker.internal:")
    command = [
        docker, "run", "--rm",
        "--name", container_name,
        "-e", f"AGENT_RUNTIME_TEST_PG_DSN={container_dsn}",
        "-e", "PHASE6_CAPACITY_PYTHON_GATEWAY_URL=" + environment[
            "PHASE6_CAPACITY_PYTHON_GATEWAY_URL"
        ].replace("127.0.0.1", "host.docker.internal"),
        "-e", f"PHASE6_CAPACITY_RUNS_SCHEMA={environment['PHASE6_CAPACITY_RUNS_SCHEMA']}",
        "-e", f"PHASE6_CAPACITY_LOAD_SCHEMA={environment['PHASE6_CAPACITY_LOAD_SCHEMA']}",
        "-e", (
            "PHASE6_CAPACITY_TIMEOUT_FIXTURE_HOLD_MS="
            f"{environment.get('PHASE6_CAPACITY_TIMEOUT_FIXTURE_HOLD_MS', '0')}"
        ),
        "-v", f"{ROOT}:/workspace",
        "-w", "/workspace/agent-runtime",
        image,
        "bash", "-lc",
        "npm run build --silent && node --test dist/test/agent-runtime-phase6-capacity.test.js",
    ]
    return command, "docker:node:22.19.0"


def _run_capacity_process(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = process.communicate()
        raise subprocess.TimeoutExpired(command, timeout, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _start_capacity_gateway(
    environment: dict[str, str],
    *,
    deadline: float,
) -> tuple[subprocess.Popen[str] | None, str | None, str | None]:
    fixture = ROOT / "agent-runtime" / "src" / "test" / "fixtures" / "phase6-capacity-python-gateway.py"
    process = subprocess.Popen(
        [sys.executable, str(fixture)],
        cwd=ROOT,
        env={
            **environment,
            "PHASE6_CAPACITY_PG_DSN": _test_pg_dsn(environment),
        },
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    selector = selectors.DefaultSelector()
    if process.stdout is None:
        process.terminate()
        return None, None, "capacity_gateway_stdout_unavailable"
    selector.register(process.stdout, selectors.EVENT_READ)
    startup_deadline = min(deadline, time.monotonic() + 60)
    line = ""
    while time.monotonic() < startup_deadline and process.poll() is None:
        if selector.select(timeout=min(0.25, _remaining_seconds(startup_deadline))):
            line = process.stdout.readline().strip()
            if line:
                break
    selector.close()
    match = re.fullmatch(r"PHASE6_CAPACITY_GATEWAY=(http://127\.0\.0\.1:\d+) SCHEMA=([a-z0-9_]+)", line)
    if match is None:
        process.terminate()
        try:
            _, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            _, stderr = process.communicate()
        return None, None, (stderr.strip() or line or "capacity_gateway_start_timeout")[-2000:]
    return process, match.group(1), match.group(2)


def _stop_capacity_gateway(process: subprocess.Popen[str]) -> tuple[bool, str]:
    process.terminate()
    try:
        _, stderr = process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        _, stderr = process.communicate()
        return False, (stderr.strip() or "capacity_gateway_cleanup_timeout")[-2000:]
    return process.returncode == 0, stderr.strip()[-2000:]


def _cleanup_capacity_container(container_name: str, runtime: str | None) -> tuple[bool, str]:
    if runtime != "docker:node:22.19.0":
        return True, ""
    docker = shutil.which("docker")
    if docker is None:
        return False, "docker_unavailable_during_cleanup"
    details: list[str] = []
    try:
        removed = subprocess.run(
            [docker, "rm", "-f", container_name],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=15,
        )
        if removed.stdout.strip():
            details.append(removed.stdout.strip())
        if removed.stderr.strip() and "No such container" not in removed.stderr:
            details.append(removed.stderr.strip())
        inspected = subprocess.run(
            [docker, "container", "inspect", container_name],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=5,
        )
        inspect_stderr = inspected.stderr.strip()
        no_such_messages = {
            f"Error response from daemon: No such container: {container_name}",
            f"Error response from daemon: No such object: {container_name}",
            f"Error: No such container: {container_name}",
            f"Error: No such object: {container_name}",
        }
        inspect_lines = [line.strip() for line in inspect_stderr.splitlines() if line.strip()]
        if (
            inspected.returncode == 1
            and len(inspect_lines) == 1
            and inspect_lines[0] in no_such_messages
        ):
            return True, "\n".join(details)[-2000:]
        if inspected.returncode == 0:
            details.append(f"container_still_present:{container_name}")
        else:
            details.append(
                f"container_inspect_failed:rc={inspected.returncode}:"
                f"{inspect_stderr or inspected.stdout.strip() or 'unknown_error'}"
            )
        return False, "\n".join(details)[-2000:]
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{type(exc).__name__}: {exc}"[-2000:]


def _cleanup_capacity_schemas(
    environment: dict[str, str],
    owned_schemas: list[str],
) -> tuple[bool, list[str], str]:
    expected = re.compile(r"agent_phase6_capacity_(?:runs|load|py)_[0-9a-f]{32}")
    if len(owned_schemas) != 3 or any(expected.fullmatch(name) is None for name in owned_schemas):
        return False, [], "agent_runtime_capacity_owned_schema_invalid"
    try:
        import psycopg
        from psycopg import sql

        dsn = _test_pg_dsn(environment)
        with psycopg.connect(dsn, connect_timeout=3, autocommit=True) as conn:
            conn.execute("SET lock_timeout='5s'")
            conn.execute("SET statement_timeout='15s'")
            for schema in owned_schemas:
                conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
            rows = conn.execute(
                """SELECT schema_name FROM information_schema.schemata
                     WHERE schema_name = ANY(%s) ORDER BY schema_name""",
                (owned_schemas,),
            ).fetchall()
        residue = [str(row[0]) for row in rows]
        return len(residue) == 0, residue, ""
    except Exception as exc:
        return False, [], f"{type(exc).__name__}: {exc}"[-2000:]


def _finalize_capacity_resources(
    *,
    gateway_process: subprocess.Popen[str] | None,
    environment: dict[str, str],
    owned_schemas: list[str],
    runtime: str | None,
    container_name: str,
) -> dict[str, object]:
    container_absent, container_detail = _cleanup_capacity_container(container_name, runtime)
    gateway_stopped = True
    gateway_detail = ""
    if gateway_process is not None:
        gateway_stopped, gateway_detail = _stop_capacity_gateway(gateway_process)
    schemas_cleaned, schema_residue, schema_detail = _cleanup_capacity_schemas(
        environment,
        owned_schemas,
    )
    verified = container_absent and gateway_stopped and schemas_cleaned and not schema_residue
    return {
        "verified": verified,
        "container_name": container_name,
        "container_absent": container_absent,
        "gateway_stopped": gateway_stopped,
        "schemas_cleaned": schemas_cleaned,
        "schema_residue": schema_residue,
        "schema_residue_count": len(schema_residue) if schemas_cleaned else None,
        **({"container_detail": container_detail} if container_detail else {}),
        **({"gateway_detail": gateway_detail} if gateway_detail else {}),
        **({"schema_cleanup_detail": schema_detail} if schema_detail else {}),
    }


def _tap_counts(output: str) -> dict[str, int | None]:
    def value(label: str) -> int | None:
        match = re.search(rf"^# {label}\s+(\d+)\s*$", output, re.MULTILINE)
        return int(match.group(1)) if match else None

    return {
        "tests": value("tests"),
        "passed": value("pass"),
        "failed": value("fail"),
        "skipped": value("skipped"),
    }


def _write_report(report_dir: Path, profile: str, report: dict) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    target = report_dir / f"{profile}.json"
    target.write_text(
        json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=[*PROFILE_TESTS, "capacity"], required=True)
    parser.add_argument("--mode", choices=["isolated"], default="isolated")
    parser.add_argument("--report-dir", type=Path, default=REPORT_ROOT)
    args = parser.parse_args()

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT / "backend")
    environment["PYTHONPYCACHEPREFIX"] = "/tmp/pycache"
    if args.profile == "capacity":
        timeout_fixture = environment.get("PHASE6_CAPACITY_TIMEOUT_CLEANUP_FIXTURE") == "1"
        profile_timeout_seconds = (
            CAPACITY_TIMEOUT_FIXTURE_SECONDS if timeout_fixture else CAPACITY_PROFILE_TIMEOUT_SECONDS
        )
        run_token = uuid.uuid4().hex
        owned_schemas = [
            f"agent_phase6_capacity_runs_{run_token}",
            f"agent_phase6_capacity_load_{run_token}",
            f"agent_phase6_capacity_py_{run_token}",
        ]
        environment["PHASE6_CAPACITY_RUNS_SCHEMA"] = owned_schemas[0]
        environment["PHASE6_CAPACITY_LOAD_SCHEMA"] = owned_schemas[1]
        environment["PHASE6_CAPACITY_PYTHON_SCHEMA"] = owned_schemas[2]
        if timeout_fixture:
            environment["PHASE6_CAPACITY_TIMEOUT_FIXTURE_HOLD_MS"] = str(
                CAPACITY_TIMEOUT_FIXTURE_HOLD_MS
            )
        else:
            environment.pop("PHASE6_CAPACITY_TIMEOUT_FIXTURE_HOLD_MS", None)
        container_name = f"yxdp2-phase6-capacity-{run_token[:12]}"
        profile_started = time.monotonic()
        profile_deadline = profile_started + profile_timeout_seconds
        gateway_process, gateway_url, gateway_schema = _start_capacity_gateway(
            environment,
            deadline=profile_deadline,
        )
        if gateway_process is None or gateway_url is None:
            cleanup = _finalize_capacity_resources(
                gateway_process=None,
                environment=environment,
                owned_schemas=owned_schemas,
                runtime=None,
                container_name=container_name,
            )
            profile_elapsed_ms = (time.monotonic() - profile_started) * 1000
            report = {
                "schema_version": "agent-runtime.phase6.validation/v1",
                "profile": args.profile,
                "mode": args.mode,
                "status": "blocked",
                "error_code": "agent_runtime_capacity_python_gateway_unavailable",
                "detail": gateway_schema,
                "profile_timeout_seconds": profile_timeout_seconds,
                "profile_elapsed_ms": profile_elapsed_ms,
                "timeout_cleanup_fixture": timeout_fixture,
                "owned_schemas": owned_schemas,
                "schema_residue_count": cleanup["schema_residue_count"],
                "cleanup_verified": cleanup["verified"],
                "resource_cleanup": cleanup,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            }
            target = _write_report(args.report_dir, args.profile, report)
            print(f"phase6_validation profile={args.profile} status=blocked report={target}")
            return 2
        environment["PHASE6_CAPACITY_PYTHON_GATEWAY_URL"] = gateway_url
        command, runtime = _capacity_command(
            environment,
            deadline=profile_deadline,
            container_name=container_name,
        )
        if command is None:
            cleanup = _finalize_capacity_resources(
                gateway_process=gateway_process,
                environment=environment,
                owned_schemas=owned_schemas,
                runtime=runtime,
                container_name=container_name,
            )
            profile_elapsed_ms = (time.monotonic() - profile_started) * 1000
            timed_out = profile_elapsed_ms > profile_timeout_seconds * 1000
            report = {
                "schema_version": "agent-runtime.phase6.validation/v1",
                "profile": args.profile,
                "mode": args.mode,
                "status": "failed" if timed_out else "blocked",
                "error_code": (
                    "agent_runtime_capacity_timeout"
                    if timed_out else "agent_runtime_node_22_19_0_unavailable"
                ),
                "gateway_schema": gateway_schema,
                "profile_timeout_seconds": profile_timeout_seconds,
                "profile_elapsed_ms": profile_elapsed_ms,
                "timeout_cleanup_fixture": timeout_fixture,
                "owned_schemas": owned_schemas,
                "schema_residue_count": cleanup["schema_residue_count"],
                "cleanup_verified": cleanup["verified"],
                "resource_cleanup": cleanup,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            }
            target = _write_report(args.report_dir, args.profile, report)
            print(f"phase6_validation profile={args.profile} status={report['status']} report={target}")
            return 1 if timed_out else 2
        completed: subprocess.CompletedProcess[str] | None = None
        try:
            if runtime != "docker:node:22.19.0":
                build = _run_capacity_process(
                    command,
                    cwd=ROOT / "agent-runtime",
                    environment=environment,
                    timeout=_remaining_seconds(profile_deadline),
                )
                if build.returncode == 0:
                    command = [
                        runtime or "node", "--test",
                        "dist/test/agent-runtime-phase6-capacity.test.js",
                    ]
                else:
                    completed = build
            if completed is None:
                completed = _run_capacity_process(
                    command,
                    cwd=ROOT if runtime == "docker:node:22.19.0" else ROOT / "agent-runtime",
                    environment=environment,
                    timeout=_remaining_seconds(profile_deadline),
                )
        except subprocess.TimeoutExpired as exc:
            cleanup = _finalize_capacity_resources(
                gateway_process=gateway_process,
                environment=environment,
                owned_schemas=owned_schemas,
                runtime=runtime,
                container_name=container_name,
            )
            profile_elapsed_ms = (time.monotonic() - profile_started) * 1000
            timeout_stdout = exc.stdout if isinstance(exc.stdout, str) else ""
            timeout_stderr = exc.stderr if isinstance(exc.stderr, str) else ""
            fixture_ready = (
                f"PHASE6_CAPACITY_LOAD_SCHEMA_READY={owned_schemas[1]}" in timeout_stdout
            )
            report = {
                "schema_version": "agent-runtime.phase6.validation/v1",
                "profile": args.profile,
                "mode": args.mode,
                "status": "failed",
                "error_code": "agent_runtime_capacity_timeout",
                "runtime": runtime,
                "profile_timeout_seconds": profile_timeout_seconds,
                "profile_elapsed_ms": profile_elapsed_ms,
                "gateway_schema": gateway_schema,
                "timeout_cleanup_fixture": timeout_fixture,
                "timeout_fixture_load_schema_ready": fixture_ready,
                "owned_schemas": owned_schemas,
                "schema_residue_count": cleanup["schema_residue_count"],
                "cleanup_verified": cleanup["verified"],
                "resource_cleanup": cleanup,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            }
            target = _write_report(args.report_dir, args.profile, report)
            if timeout_stdout:
                sys.stdout.write(timeout_stdout)
            if timeout_stderr:
                sys.stderr.write(timeout_stderr)
            print(f"phase6_validation profile={args.profile} status=failed report={target}")
            return 1
        if completed is None:
            raise RuntimeError("agent_runtime_capacity_process_missing")
        cleanup = _finalize_capacity_resources(
            gateway_process=gateway_process,
            environment=environment,
            owned_schemas=owned_schemas,
            runtime=runtime,
            container_name=container_name,
        )
        profile_elapsed_ms = (time.monotonic() - profile_started) * 1000
        output = completed.stdout + "\n" + completed.stderr
        marker = re.search(r"PHASE6_CAPACITY_RESULT=(\{[^\n]+\})", output)
        tap = _tap_counts(output)
        exact_tap = tap == {"tests": 2, "passed": 2, "failed": 0, "skipped": 0}
        status = "passed" if (
            completed.returncode == 0
            and marker is not None
            and exact_tap
            and gateway_schema == owned_schemas[2]
            and cleanup["verified"]
            and profile_elapsed_ms <= profile_timeout_seconds * 1000
            and not timeout_fixture
        ) else "failed"
        capacity = json.loads(marker.group(1)) if marker else None
        report = {
            "schema_version": "agent-runtime.phase6.validation/v1",
            "profile": args.profile,
            "mode": args.mode,
            "status": status,
            "exit_code": completed.returncode,
            "runtime": runtime,
            "gateway_schema": gateway_schema,
            "profile_timeout_seconds": profile_timeout_seconds,
            "profile_elapsed_ms": profile_elapsed_ms,
            "tap": tap,
            "timeout_cleanup_fixture": timeout_fixture,
            "owned_schemas": owned_schemas,
            "schema_residue_count": cleanup["schema_residue_count"],
            "cleanup_verified": cleanup["verified"],
            "resource_cleanup": cleanup,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "capacity": capacity,
        }
        target = _write_report(args.report_dir, args.profile, report)
        sys.stdout.write(completed.stdout)
        sys.stderr.write(completed.stderr)
        print(f"phase6_validation profile={args.profile} status={status} report={target}")
        return 0 if status == "passed" else 1

    command = [sys.executable, "-m", "unittest", *PROFILE_TESTS[args.profile], "-v"]
    completed = subprocess.run(command, cwd=ROOT, env=environment, text=True, capture_output=True)
    output = completed.stdout + "\n" + completed.stderr
    skipped = re.search(r"OK \(skipped=(\d+)\)", output)
    status = "passed" if completed.returncode == 0 and (skipped is None or int(skipped.group(1)) == 0) else "failed"
    report = {
        "schema_version": "agent-runtime.phase6.validation/v1",
        "profile": args.profile,
        "mode": args.mode,
        "status": status,
        "exit_code": completed.returncode,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "tests": PROFILE_TESTS[args.profile],
    }
    target = _write_report(args.report_dir, args.profile, report)
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    print(f"phase6_validation profile={args.profile} status={report['status']} report={target}")
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
