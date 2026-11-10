#!/usr/bin/env python3
"""Offline unittest runner: affected selection, timed module shards, explicit quarantine.

The coordinator never imports the app. Only workers bootstrap tests.support.test_env.
Reports deliberately contain test identities and failures, never connection strings.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import signal
import subprocess
import sys
import time
import traceback
import unittest
import uuid
from pathlib import Path

from affected_tests import ROOT, backend_modules, build_plan, changed_files, frontend_commands, git

HERE = Path(__file__).resolve().parent
QUARANTINE = HERE / "test_quarantine.json"
TIMINGS = HERE / "test_timings.json"
BAD = {"failed", "error", "unexpected_success"}
EXTERNAL_TEST_CONFIG = {
    "LABEL_LIBRARY_PACKAGE", "CHECK_RUNNER_LABEL_PACKAGE",
    "DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED", "DEFAULT_AGENT_JSON_REVIEW_ENABLED",
    "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED", "KNOWLEDGE_DOCUMENT_VISUAL_MODE",
}


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from flatten(test)
        else:
            yield test


def canonical(test_id: str) -> str:
    for prefix in ("backend.tests.", "tests."):
        test_id = test_id.removeprefix(prefix)
    return test_id


def identity(test) -> str:
    # Some fixtures use self.id as business data, shadowing TestCase.id().
    if isinstance(test, unittest.case._SubTest):
        return canonical(unittest.TestCase.id(test.test_case) + " " + test._subDescription())
    return canonical(unittest.TestCase.id(test) if isinstance(test, unittest.TestCase) else test.id())


def quarantine_entries() -> dict[str, dict]:
    data = json.loads(QUARANTINE.read_text())
    entries = {}
    for entry in data["tests"]:
        if set(("id", "file", "reason", "owner", "since", "condition", "failure_contains")) - entry.keys():
            raise ValueError("incomplete quarantine entry")
        patterns = entry["failure_contains"]
        if (entry["id"] in entries or not isinstance(patterns, list) or not patterns
                or not all(isinstance(pattern, str) and pattern.strip() for pattern in patterns)):
            raise ValueError("duplicate or unbounded quarantine entry")
        expected_file = "backend/tests/" + entry["id"].rsplit(".", 2)[0].replace(".", "/") + ".py"
        if entry["file"] != expected_file or not (ROOT / expected_file).is_file():
            raise ValueError("quarantine file/test ID mismatch")
        if entry.get("expected_status", "failed") not in {"failed", "error"}:
            raise ValueError("invalid quarantine failure status")
        entries[entry["id"]] = entry
    return entries


def quarantine_matches(event: dict, entry: dict | None) -> bool:
    messages = event.get("failure_messages", [])
    return bool(entry and event["status"] == entry.get("expected_status", "failed")
                and messages and all(any(expected in message for expected in entry["failure_contains"])
                    for message in messages))


class RecordedResult(unittest.TextTestResult):
    def __init__(self, *args, event_stream=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.events = []
        self.current = None
        self.started = 0.0
        self.event_stream = event_stream
        self.module_seconds = {}

    def startTest(self, test):
        self.current = dict(id=identity(test), status="passed", details=[], failure_messages=[], seconds=0)
        self.started = time.monotonic()
        super().startTest(test)

    def record(self, test, status, detail=None, err=None):
        if self.current is not None and identity(test) == self.current["id"]:
            event = self.current
        else:
            # A module/class fixture failure has no startTest/stopTest pair.
            event = dict(id=identity(test), status=status, details=[], failure_messages=[], seconds=0,
                         fixture=True, subtest=isinstance(test, unittest.case._SubTest))
            self.events.append(event)
        event["status"] = status
        if detail:
            event["details"].append(detail)
        if err is not None:
            # Match the terminal exception, not an older exception in a chain
            # or source code quoted by a traceback frame.
            event["failure_messages"].append("".join(traceback.format_exception_only(err[0], err[1])))

    def addError(self, test, err):
        self.record(test, "error", self._exc_info_to_string(err, test), err)
        super().addError(test, err)

    def addFailure(self, test, err):
        self.record(test, "failed", self._exc_info_to_string(err, test), err)
        super().addFailure(test, err)

    def addSkip(self, test, reason):
        self.record(test, "skipped", reason)
        super().addSkip(test, reason)

    def addExpectedFailure(self, test, err):
        self.record(test, "expected_failure")
        super().addExpectedFailure(test, err)

    def addUnexpectedSuccess(self, test):
        self.record(test, "unexpected_success")
        super().addUnexpectedSuccess(test)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            status = "failed" if issubclass(err[0], test.failureException) else "error"
            self.record(test, status, str(subtest) + "\n" + self._exc_info_to_string(err, test), err)
        super().addSubTest(test, subtest, err)

    def stopTest(self, test):
        if self.current is not None:
            self.current["seconds"] = round(time.monotonic() - self.started, 6)
            self.events.append(self.current)
            if self.event_stream is not None:
                self.event_stream.write(json.dumps(self.current, ensure_ascii=False) + "\n")
                self.event_stream.flush()
            self.current = None
        super().stopTest(test)


class TimedModuleSuite(unittest.TestSuite):
    def __init__(self, module, tests):
        super().__init__(tests)
        self.module = module

    def run(self, result, debug=False):
        started = time.monotonic()
        try:
            return super().run(result, debug)
        finally:
            result.module_seconds[self.module] = round(time.monotonic() - started, 6)


def worker(plan_path: Path, output: Path) -> int:
    started = time.monotonic()
    sys.path.insert(0, str(ROOT / "backend"))
    import tests  # noqa: F401 -- isolation MUST precede all application imports

    plan = json.loads(plan_path.read_text())
    entries = quarantine_entries()
    loader = unittest.TestLoader()
    # Same module ordering and loader as discover, without importing other shards.
    sys.path.insert(0, str(ROOT / "backend/tests"))
    groups = []
    expected = []
    for module in plan["modules"]:
        all_tests = list(flatten(loader.loadTestsFromName(module)))
        selected = [test for test in all_tests
                    if (identity(test) in entries) == (plan["lane"] == "quarantine")]
        expected.extend(identity(test) for test in selected)
        groups.append(TimedModuleSuite(module, selected))
    write_json(output.with_suffix(".planned.json"), expected)
    from functools import partial
    with output.with_suffix(".events.jsonl").open("w") as progress:
        result = unittest.TextTestRunner(verbosity=2, resultclass=partial(RecordedResult, event_stream=progress)).run(unittest.TestSuite(groups))
    completed = [e["id"] for e in result.events if not e.get("fixture")]
    # Class/module skips account for the tests inside that fixture explicitly.
    for event in list(result.events):
        if event.get("fixture") and not event.get("subtest") and event["status"] == "skipped":
            fixture = canonical(event["id"].split("(", 1)[-1].removesuffix(")"))
            for test_id in expected:
                if test_id not in completed and test_id.startswith(fixture + "."):
                    result.events.append(dict(id=test_id, status="skipped", details=event["details"], seconds=0))
                    completed.append(test_id)
    missing = list((collections.Counter(expected) - collections.Counter(completed)).elements())
    extra = list((collections.Counter(completed) - collections.Counter(expected)).elements())
    from psycopg.conninfo import conninfo_to_dict
    from urllib.parse import urlsplit

    redis = urlsplit(os.environ["REDIS_URL"])
    write_json(output, dict(lane=plan["lane"], modules=plan["modules"], planned=expected,
        events=result.events, missing=missing, extra=extra, tests=result.testsRun,
        seconds=round(time.monotonic() - started, 3),
        module_seconds=result.module_seconds,
        database=conninfo_to_dict(os.environ["TEST_PG_DSN"])["dbname"],
        redis_port=redis.port, redis_database=int(redis.path[1:]),
        isolation_dir=os.environ["TEST_ISOLATION_REPORT_DIR"],
        successful=result.wasSuccessful() and not missing and not extra))
    return 0 if result.wasSuccessful() and not missing and not extra else 1


def shards(modules: list[str], workers: int) -> list[list[str]]:
    history = json.loads(TIMINGS.read_text()).get("modules", {}) if TIMINGS.exists() else {}
    buckets = [[] for _ in range(min(workers, max(1, len(modules))))]
    loads = [0.0] * len(buckets)
    for module in sorted(modules, key=lambda m: (-history.get(m, 1.0), m)):
        index = min(range(len(buckets)), key=lambda i: (loads[i], i))
        buckets[index].append(module)
        loads[index] += history.get(module, 1.0)
    # Do not shuffle fixtures within a shard; matches serial discover order.
    return [sorted(bucket) for bucket in buckets]


def isolated_env(database: str, isolation: Path) -> dict[str, str]:
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    from urllib.parse import quote

    # Explicit test server settings only. Never read a development .env.
    base = os.environ.get("TEST_PG_DSN", "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test")
    parts = conninfo_to_dict(base)
    import ipaddress
    host = parts.get("host", "")
    if host != "localhost" and (not host or not ipaddress.ip_address(host).is_loopback):
        raise ValueError("test server must be loopback")
    if not parts.get("dbname", "").endswith("_test"):
        raise ValueError("TEST_PG_DSN must name a *_test database")
    if not database.startswith("yxdp2_suite_") or not database.endswith("_test"):
        raise ValueError("runner can only own its generated *_test databases")
    # URL DSNs are also consumed by SQLAlchemy, Node, and older schema fixtures.
    auth = quote(parts.get("user", "postgres"), safe="")
    if "password" in parts:
        auth += ":" + quote(parts["password"], safe="")
    dsn_host = "[" + host + "]" if ":" in host else host
    dsn = f"postgresql://{auth}@{dsn_host}:{parts.get('port', '5432')}/{database}"
    # Drop inherited search_path, service, and per-run schema/namespace overrides.
    env = {k: v for k, v in os.environ.items() if k not in {
        "PG_DSN", "PG_SCHEMA", "PGOPTIONS", "PGSERVICE", "PGDATABASE", "TEST_REDIS_URL",
        "AGENT_RUNTIME_PG_SCHEMA", "AGENT_RUNTIME_TEST_PG_DSN", "PRP_REAL_EVIDENCE_DIR",
        "PRP_REPO_FIXTURES_DIR", "LABEL_LIBRARY_PACKAGE", "CHECK_RUNNER_LABEL_PACKAGE"}}
    env.update(TEST_PG_DSN=dsn, AGENT_RUNTIME_TEST_PG_DSN=dsn,
        YXDP2_TEST_MODE="1", LLM_MOCK_MODE="true", MODEL_REGISTRY_ENABLED="false",
        PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(ROOT / "backend") + os.pathsep + str(ROOT),
        TEST_ISOLATION_REPORT_DIR=str(isolation), FRONTEND_TEST_NODE_MODULES=str(ROOT / "frontend/node_modules"),
        PYTHON_BIN=sys.executable)
    # These are endpoint/secret names, not their values. Child settings also scrub them.
    for key in list(env):
        if (key.endswith(("API_KEY", "API_BASE", "BASE_URL")) or key.startswith("NEXT_PUBLIC_")
                or key in EXTERNAL_TEST_CONFIG | {"SETTINGS_ENCRYPTION_KEY"}):
            env.pop(key, None)
    return env


def drop_owned_database(env: dict[str, str], name: str, wait_seconds: float = 30) -> None:
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    parts = conninfo_to_dict(env["TEST_PG_DSN"])
    if parts["dbname"] != name or not name.startswith("yxdp2_suite_") or not name.endswith("_test"):
        raise ValueError("refused to drop an unowned database")
    parts["dbname"] = "postgres"
    with psycopg.connect(make_conninfo(**parts), autocommit=True, connect_timeout=5) as conn:
        # Worker exit and PostgreSQL session exit are separate events (child
        # clients can finish later). Synchronize on the actual release before
        # issuing DROP once; never retry schema initialization or kill clients.
        deadline = time.monotonic() + wait_seconds
        while conn.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = %s", (name,)).fetchone()[0]:
            if time.monotonic() >= deadline:
                raise TimeoutError("owned test database still has sessions: " + name)
            time.sleep(0.25)
        # Never FORCE or terminate another process's connection.
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


def run_backend(plan: dict, workers: int, report_dir: Path, timeout: float) -> dict:
    started = time.monotonic()
    token = time.strftime("%m%d%H%M%S") + "_" + uuid.uuid4().hex[:8]
    processes = []
    cleanup_errors = []
    entries = quarantine_entries()
    selected_modules = set(plan["modules"])
    isolated_modules = sorted({entry.rsplit(".", 2)[0] for entry in entries
                               if entry.rsplit(".", 2)[0] in selected_modules})
    work = [("active", group) for group in shards(plan["modules"], workers) if group]
    if isolated_modules:
        work.append(("quarantine", isolated_modules))
    try:
        for index, (lane, modules) in enumerate(work):
            # Explicit --report-dir can be reused; never consume an old worker
            # receipt or mix two executions' isolation logs after a crash.
            tag = f"{lane}-{index + 1}-{token}"
            database = f"yxdp2_suite_{token}_{index + 1}_test"
            output = report_dir / (tag + ".json")
            plan_path = report_dir / (tag + ".plan.json")
            write_json(plan_path, dict(lane=lane, modules=modules))
            env = isolated_env(database, report_dir / tag / "isolation")
            with (report_dir / (tag + ".log")).open("w") as stream:
                proc = subprocess.Popen([sys.executable, "-B", __file__, "worker", str(plan_path), str(output)],
                    cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
            processes.append((proc, output, env, database))
        deadline = time.monotonic() + timeout
        while any(proc.poll() is None for proc, *_ in processes):
            if time.monotonic() >= deadline:
                raise TimeoutError("test workers exceeded timeout")
            time.sleep(0.25)
        results = []
        problems = []
        for proc, output, env, database in processes:
            if not output.exists():
                problems.append(f"{output.stem}: no result, exit={proc.returncode}; see log")
                continue
            result = json.loads(output.read_text())
            results.append(result)
            if result["missing"] or result["extra"]:
                problems.append(f"{output.stem}: missing={result['missing']}; extra={result['extra']}")
            if proc.returncode != 0 and not any(e["status"] in BAD for e in result["events"]):
                problems.append(f"{output.stem}: abnormal exit={proc.returncode}")
        active = [e for result in results if result["lane"] == "active" for e in result["events"]]
        quarantined = [e for result in results if result["lane"] == "quarantine" for e in result["events"]]
        for event in quarantined:
            entry = entries.get(event["id"])
            event["quarantine"] = entry
            if event["status"] in BAD | {"expected_failure"} and not quarantine_matches(event, entry):
                problems.append("quarantine failure changed: " + event["id"])
        expected_quarantine = {entry for entry in entries if entry.rsplit(".", 2)[0] in selected_modules}
        observed_quarantine = {event["id"] for event in quarantined}
        if expected_quarantine - observed_quarantine:
            problems.append("quarantine test IDs not found: " + str(sorted(expected_quarantine - observed_quarantine)))
        failures = [e for e in active if e["status"] in BAD]
        return dict(seconds=round(time.monotonic() - started, 3), results=results,
            active_counts=dict(collections.Counter(e["status"] for e in active if not e.get("fixture"))),
            active_subtest_skips=sum(bool(e.get("subtest")) and e["status"] == "skipped" for e in active),
            quarantine_counts=dict(collections.Counter(e["status"] for e in quarantined if not e.get("fixture"))),
            failures=failures, quarantine=quarantined, problems=problems,
            successful=not failures and not problems, cleanup_errors=cleanup_errors)
    finally:
        for proc, *_ in processes:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
        for proc, output, env, database in processes:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            try:
                drop_owned_database(env, database)
            except Exception as exc:
                cleanup_errors.append(f"{database}: {type(exc).__name__}")


def run_commands(plan: dict, report_dir: Path) -> list[dict]:
    commands = list(plan["frontend_commands"])
    if plan["typecheck"]:
        commands.append(dict(argv=["node", "node_modules/typescript/bin/tsc", "--noEmit", "--incremental", "false"], script="typecheck"))
    results = []
    # No build/server/start commands. No frontend file writes (tsc incremental off).
    env = dict(os.environ, PATH=str(ROOT / "frontend/node_modules/.bin") + os.pathsep + os.environ.get("PATH", ""),
               LLM_MOCK_MODE="true", MODEL_REGISTRY_ENABLED="false", NEXT_TELEMETRY_DISABLED="1")
    for key in list(env):
        if key.startswith("NEXT_PUBLIC_") or key in EXTERNAL_TEST_CONFIG:
            env.pop(key, None)
        elif key.endswith(("API_KEY", "API_BASE", "BASE_URL")):
            env.pop(key, None)
    env.update(NEXT_PUBLIC_API_BASE_URL="http://127.0.0.1:1/api/v1", API_INTERNAL_URL="http://127.0.0.1:1/api/v1")
    for index, command in enumerate(commands):
        started = time.monotonic()
        log = report_dir / f"frontend-{index + 1}.log"
        with log.open("w") as stream:
            try:
                result = subprocess.run(command["argv"], cwd=ROOT / "frontend", env=env,
                    stdout=stream, stderr=subprocess.STDOUT, timeout=300)
                code = result.returncode
            except (OSError, subprocess.TimeoutExpired) as exc:
                stream.write(type(exc).__name__ + ": " + str(exc) + "\n")
                code = 124
        results.append(dict(**command, code=code, seconds=round(time.monotonic()-started,3), log=str(log)))
    if plan["agent_runtime"]:
        results.append(check_runtime_dist(report_dir))
    return results


def check_runtime_dist(report_dir: Path) -> dict:
    """Retain the existing dist gate, compiling only into the report directory."""
    import filecmp
    started = time.monotonic()
    output = report_dir / ("agent-runtime-dist-" + uuid.uuid4().hex[:8])
    log = report_dir / "agent-runtime-dist.log"
    argv = ["node", "node_modules/typescript/bin/tsc", "-p", "tsconfig.json", "--outDir", str(output)]
    with log.open("w") as stream:
        try:
            code = subprocess.run(argv, cwd=ROOT / "agent-runtime", stdout=stream,
                                  stderr=subprocess.STDOUT, timeout=180).returncode
            if not code:
                committed = ROOT / "agent-runtime/dist"
                files = lambda p: {str(f.relative_to(p)) for f in p.rglob("*") if f.is_file()}
                expected, actual = files(committed), files(output)
                differences = sorted(expected ^ actual)
                for relative in sorted(expected & actual):
                    left, right = committed / relative, output / relative
                    if relative.endswith(".map"):
                        a, b = json.loads(left.read_text()), json.loads(right.read_text())
                        # Moving outDir changes only source-map relative paths.
                        for data in (a, b):
                            data["sources"] = [p[p.index("src/"):] if "src/" in p else p for p in data["sources"]]
                        equal = a == b
                    else:
                        equal = filecmp.cmp(left, right, shallow=False)
                    if not equal:
                        differences.append(relative)
                if differences:
                    stream.write("dist differs from source compilation:\n" + "\n".join(differences) + "\n")
                    code = 1
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            stream.write(type(exc).__name__ + "\n")
            code = 124
    return dict(argv=argv, script="agent-runtime:dist-consistency", code=code,
                seconds=round(time.monotonic()-started,3), log=str(log))


def compare(left: Path, right: Path) -> int:
    def signatures(path):
        data = json.loads(path.read_text())
        values = collections.defaultdict(list)
        test_ids = set()
        for result in data["backend"]["results"]:
            for event in result["events"]:
                if not event.get("fixture"):
                    test_ids.add((result["lane"], event["id"]))
                # Include class/module and subtest skips too; their reasons
                # are part of the serial/parallel acceptance contract.
                values[(result["lane"], event["id"])].append((event["status"], event["details"] if event["status"] == "skipped" else []))
        return values, len(test_ids)
    (a, tests_left), (b, tests_right) = signatures(left), signatures(right)
    differences = [dict(lane=key[0], id=key[1], left=a.get(key), right=b.get(key))
                   for key in sorted(a.keys() | b.keys()) if a.get(key) != b.get(key)]
    output = right.with_name("comparison.json")
    write_json(output, dict(left=str(left), right=str(right), tests_left=tests_left, tests_right=tests_right,
                            records_left=len(a), records_right=len(b),
                            events_left=sum(map(len, a.values())), events_right=sum(map(len, b.values())),
                            differences=differences, identical=not differences))
    print(f"串并行逐项比较：{tests_left} / {tests_right} 测试，{len(a)} / {len(b)} 记录；差异 {len(differences)}；{output}")
    return int(bool(differences))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for name in ("full", "affected"):
        command = commands.add_parser(name)
        if name == "affected":
            command.add_argument("base", nargs="?", default="origin/main")
            command.add_argument("--head", help="historical selection; ignores dirty working tree")
        command.add_argument("--workers", type=int, default=4)
        command.add_argument("--report-dir", type=Path)
        command.add_argument("--dry-run", action="store_true")
        command.add_argument("--backend-only", action="store_true", help="diagnostic backend timing; NOT a deployment gate")
        command.add_argument("--timeout", type=float, default=7200)
    child = commands.add_parser("worker")
    child.add_argument("plan", type=Path)
    child.add_argument("output", type=Path)
    comparison = commands.add_parser("compare")
    comparison.add_argument("left", type=Path)
    comparison.add_argument("right", type=Path)
    args = parser.parse_args()
    if args.mode == "worker":
        return worker(args.plan, args.output)
    if args.mode == "compare":
        return compare(args.left, args.right)
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f"test runner interrupted by signal {signum}")
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    if not 1 <= args.workers <= 16:
        parser.error("--workers must be between 1 and 16")
    started = time.monotonic()
    if args.mode == "full":
        front = frontend_commands()
        seen = set()
        frontend = []
        for name, values in front.items():
            for argv in values:
                if tuple(argv) not in seen:
                    seen.add(tuple(argv)); frontend.append(dict(argv=argv, script=name))
        plan = dict(changed=[], full=True, modules=backend_modules(), reasons={"all": ["explicit full"]},
                    frontend_commands=frontend, frontend_scripts=list(front), typecheck=True, agent_runtime=True)
    else:
        plan = build_plan(changed_files(args.base, args.head))
    report_dir = (args.report_dir or Path.home() / ".yxdp2/logs/tests" /
                  (time.strftime("%Y%m%d-%H%M%S") + "-" + args.mode + "-" + uuid.uuid4().hex[:6])).resolve()
    report_dir.mkdir(parents=True, exist_ok=True)
    write_json(report_dir / "selection.json", plan)
    print(f"选择：后端 {len(plan['modules'])} 个模块，前端 {len(plan['frontend_commands'])} 条命令；" +
          f"{'全量' if plan['full'] else '受影响 + 冒烟'}；原因见 {report_dir / 'selection.json'}", flush=True)
    if args.dry_run:
        return 0
    try:
        backend = run_backend(plan, args.workers, report_dir, args.timeout)
        frontend = [] if args.backend_only else run_commands(plan, report_dir)
    except (Exception, KeyboardInterrupt) as exc:
        write_json(report_dir / "summary.json", dict(schema="test-speedup/v1", successful=False,
            revision=git("rev-parse", "HEAD").strip(), mode=args.mode, workers=args.workers,
            backend_only=args.backend_only, seconds=round(time.monotonic()-started,3),
            problems=[type(exc).__name__], backend=dict(results=[])))
        print(f"测试未完成：{type(exc).__name__}；{report_dir / 'summary.json'}", flush=True)
        return 1
    successful = backend["successful"] and not backend["cleanup_errors"] and all(c["code"] == 0 for c in frontend)
    summary = dict(schema="test-speedup/v1", revision=git("rev-parse", "HEAD").strip(),
        mode=args.mode, workers=args.workers, backend_only=args.backend_only,
        seconds=round(time.monotonic()-started,3), backend=backend, frontend=frontend, successful=successful)
    write_json(report_dir / "summary.json", summary)
    print(f"后端有效项：{backend['active_counts']}；隔离项单独执行：{backend['quarantine_counts']}；" +
          f"前端失败 {sum(c['code'] != 0 for c in frontend)}；耗时 {summary['seconds']} 秒；" +
          f"{'PASS' if successful else 'FAIL'}；{report_dir / 'summary.json'}", flush=True)
    return 0 if successful else 1


if __name__ == "__main__":
    raise SystemExit(main())
