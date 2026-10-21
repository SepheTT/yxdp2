"""Platform offline acceptance runner (called by run_platform_acceptance.sh).

ACCEPTANCE_WORKERS (default 4) processes run the manifest in parallel; each one
has its own *_test database (created here, dropped afterwards) and, through
tests.support.test_env, its own private Redis and scratch directories. Test
classes are the unit of distribution, so class/module fixtures and in-class
order behave as in a serial run. ACCEPTANCE_WORKERS=1 runs everything in this
process exactly as before.

ACCEPTANCE_INCLUDE_PERF_GATES=1 also runs perf_gates_manifest.json (wall-clock
gates kept out of the default run).

The last line is always
  平台离线验收：<通过|失败>；执行 N，失败 F，错误 E，跳过 S
and the exit status is 0 only when the run succeeded with nothing skipped.
"""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "scripts/acceptance/offline_manifest.json"
PERF_MANIFEST = ROOT / "scripts/acceptance/perf_gates_manifest.json"
PERF_SWITCH = "ACCEPTANCE_INCLUDE_PERF_GATES"
# Test classes that must not share the machine with other workers: they run
# alone, in one process, after every parallel unit has finished.
SERIAL_CLASSES: tuple[str, ...] = ()


def _flatten(tests):
    for test in tests:
        if isinstance(test, unittest.TestSuite):
            yield from _flatten(test)
        else:
            yield test


def _groups():
    groups = list(json.loads(MANIFEST.read_text()).items())
    perf = list(json.loads(PERF_MANIFEST.read_text()).items())
    return groups, perf, os.environ.get(PERF_SWITCH) == "1"


def build_plan(*, report: bool):
    """Ordered, de-duplicated tests, identical in the parent and every worker."""
    loader = unittest.TestLoader()
    groups, perf, perf_on = _groups()
    seen: set[str] = set()
    plan = []
    for label, modules in groups + (perf if perf_on else []):
        # A test listed by several groups (or reached through several entries) runs once;
        # every group still reports how many of its tests are covered.
        group = list(_flatten(loader.loadTestsFromNames(modules)))
        fresh = [test for test in group if test.id() not in seen]
        seen.update(test.id() for test in fresh)
        shared = len(group) - len(fresh)
        if report:
            print(f'{label}：{len(group)} 项' + (f'（其中 {shared} 项已在前面分组执行）' if shared else ''), flush=True)
        plan.extend(fresh)
    if report and not perf_on:
        for label, modules in perf:
            count = len(list(_flatten(loader.loadTestsFromNames(modules))))
            print(f'{label}：{count} 项（性能门禁，本次未执行；{PERF_SWITCH}=1 打开）', flush=True)
    return plan


def _summary(run, failures, errors, skipped, ok):
    print(f'平台离线验收：{"通过" if ok else "失败"}；执行 {run}，失败 {failures}，错误 {errors}，跳过 {skipped}', flush=True)
    return 0 if ok and not skipped else 1


def run_serial() -> int:
    suite = unittest.TestSuite(build_plan(report=True))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return _summary(result.testsRun, len(result.failures), len(result.errors), len(result.skipped),
                    result.wasSuccessful())


# ---------------------------------------------------------------- parallel --

def _unit_key(test) -> str:
    return f'{type(test).__module__}.{type(test).__qualname__}'


def _worker_dsn(base: str, index: int) -> str:
    """Same server and credentials, database <base name>_w<index>_test (URL form,
    which both psycopg and SQLAlchemy accept)."""
    from urllib.parse import unquote, urlsplit, urlunsplit

    parts = urlsplit(base)
    name = unquote(parts.path.lstrip("/"))
    if parts.scheme not in {"postgresql", "postgres"} or not name.endswith("_test"):
        raise SystemExit("ACCEPTANCE_WORKERS>1 needs TEST_PG_DSN as a postgresql:// URL naming a *_test database")
    return urlunsplit(parts._replace(path=f'/{name[: -len("_test")][:40]}_w{index}_test'))


def _admin(base: str):
    """Worker databases are created and dropped from the base *_test database:
    the test connection guard only admits *_test targets."""
    import psycopg

    return psycopg.connect(base, autocommit=True, connect_timeout=5)


def _recreate_database(base: str, dsn: str, *, create: bool) -> None:
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    name = sql.Identifier(conninfo_to_dict(dsn)["dbname"])
    with _admin(base) as admin:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        if create:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(name))


def _write_json(path: Path, value) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False))
    os.replace(temp, path)


def run_parallel(workers: int) -> int:
    import subprocess
    import tempfile

    plan = build_plan(report=True)
    units: "OrderedDict[str, list[str]]" = OrderedDict()
    for test in plan:
        units.setdefault(_unit_key(test), []).append(test.id())
    serial = [key for key in units if key in SERIAL_CLASSES]
    parallel = sorted((key for key in units if key not in SERIAL_CLASSES), key=lambda key: -len(units[key]))
    planned = {test.id() for test in plan}

    base = os.environ["TEST_PG_DSN"]
    report_root = os.environ.get("TEST_ISOLATION_REPORT_DIR")
    timeout = float(os.environ.get("ACCEPTANCE_TIMEOUT_SECONDS", "5400"))
    work = Path(tempfile.mkdtemp(prefix="platform-acceptance-"))
    dsns = [_worker_dsn(base, index) for index in range(1, workers + 1)]
    procs: list[tuple[int, "subprocess.Popen", Path, Path]] = []

    def queue(name: str, keys: list[str]) -> Path:
        pending = work / name / "pending"
        pending.mkdir(parents=True)
        (work / name / "claimed").mkdir()
        for order, key in enumerate(keys):
            _write_json(pending / f'{order:05d}.json', {"key": key, "ids": units[key]})
        return work / name

    def spawn(index: int, queue_dir: Path, tag: str):
        env = dict(os.environ, TEST_PG_DSN=dsns[index - 1])
        if env.get("AGENT_RUNTIME_TEST_PG_DSN"):
            env["AGENT_RUNTIME_TEST_PG_DSN"] = dsns[index - 1]
        if report_root:
            env["TEST_ISOLATION_REPORT_DIR"] = str(Path(report_root) / f'{tag}')
        log = work / f'{tag}.log'
        result = work / f'{tag}.json'
        with log.open("w") as stream:
            proc = subprocess.Popen([sys.executable, __file__, "--worker", str(queue_dir), str(result)],
                                    env=env, stdout=stream, stderr=subprocess.STDOUT, cwd=ROOT)
        procs.append((index, proc, log, result))

    def wait_all(deadline: float) -> None:
        for _, proc, _, _ in procs:
            try:
                proc.wait(timeout=max(1.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=30)

    started = time.monotonic()
    deadline = started + timeout
    print(f'并行执行：{workers} 个进程，{len(parallel)} 个测试类并行，{len(serial)} 个测试类最后串行', flush=True)
    try:
        for dsn in dsns:
            _recreate_database(base, dsn, create=True)
        parallel_queue = queue("parallel", parallel)
        for index in range(1, workers + 1):
            spawn(index, parallel_queue, f'worker-{index}')
        wait_all(deadline)
        if serial:
            serial_queue = queue("serial", serial)
            spawn(1, serial_queue, "serial")
            wait_all(deadline)
        for _, proc, log, _ in procs:
            sys.stdout.write(log.read_text(errors="replace"))
        sys.stdout.flush()
        run = failures = errors = skipped = unexpected = 0
        completed: list[str] = []
        problems = []
        for index, proc, log, result_path in procs:
            if not result_path.exists():
                problems.append(f'{log.stem} 没有写出结果（退出码 {proc.returncode}）')
                continue
            result = json.loads(result_path.read_text())
            run += result["run"]
            failures += result["failures"]
            errors += result["errors"]
            skipped += result["skipped"]
            unexpected += result["unexpected"]
            completed.extend(result["ids"])
            if not result["finished"]:
                problems.append(f'{log.stem} 中途退出（退出码 {proc.returncode}）')
        duplicated = len(completed) - len(set(completed))
        if duplicated:
            problems.append(f'{duplicated} 项测试被执行了不止一次')
        missing = planned - set(completed)
        if missing:
            print(f'并行执行异常：{len(missing)} 项计划内测试没有执行，例如 {sorted(missing)[:5]}', flush=True)
        for problem in problems:
            print(f'并行执行异常：{problem}', flush=True)
        # Every test that did not run, and every worker-level problem, counts as an error.
        errors += len(missing) + len(problems)
        print(f'并行执行用时 {time.monotonic() - started:.1f} 秒', flush=True)
        ok = not (failures or errors or unexpected)
        return _summary(run, failures, errors, skipped, ok)
    finally:
        for _, proc, _, _ in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=30)
        for dsn in dsns:
            try:
                _recreate_database(base, dsn, create=False)
            except Exception as exc:  # noqa: BLE001 - report, never mask the result
                print(f'并行执行：删除测试库失败：{exc}', file=sys.stderr, flush=True)
        import shutil
        shutil.rmtree(work, ignore_errors=True)


def run_worker(queue_dir: Path, result_path: Path) -> int:
    plan = {test.id(): test for test in build_plan(report=False)}
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner._makeResult()
    ids: list[str] = []
    state = {"run": 0, "failures": 0, "errors": 0, "skipped": 0, "unexpected": 0, "ids": ids,
             "finished": False}

    def save():
        state.update(run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                     skipped=len(result.skipped), unexpected=len(result.unexpectedSuccesses))
        _write_json(result_path, state)

    save()
    started = time.monotonic()
    result.startTestRun()
    pending, claimed = queue_dir / "pending", queue_dir / "claimed"
    for entry in sorted(pending.glob("*.json")):
        target = claimed / f'{os.getpid()}-{entry.name}'
        try:
            os.rename(entry, target)  # atomic claim: exactly one worker wins each unit
        except FileNotFoundError:
            continue
        unit = json.loads(target.read_text())
        tests = [plan[test_id] for test_id in unit["ids"]]
        unit_started = time.monotonic()
        unittest.TestSuite(tests).run(result)
        # Each unit is a complete top-level run (its class and module are torn
        # down at its end); without this the next unit would tear them down again.
        result._previousTestClass = None
        result._moduleSetUpFailed = False
        ids.extend(unit["ids"])
        save()
        print(f'[单元用时] {time.monotonic() - unit_started:7.1f}s {len(tests):4d} 项 {unit["key"]}',
              file=sys.stderr, flush=True)
    result.stopTestRun()
    result.printErrors()
    elapsed = time.monotonic() - started
    runner.stream.writeln(result.separator2)
    runner.stream.writeln(f'Ran {result.testsRun} tests in {elapsed:.3f}s')
    runner.stream.writeln("OK" if result.wasSuccessful() else "FAILED")
    state["finished"] = True
    save()
    return 0 if result.wasSuccessful() else 1


def main() -> int:
    from tests.support import test_env  # noqa: F401  network/DB isolation before app imports

    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        return run_worker(Path(sys.argv[2]), Path(sys.argv[3]))
    workers = int(os.environ.get("ACCEPTANCE_WORKERS", "4"))
    if workers < 1:
        raise SystemExit("ACCEPTANCE_WORKERS must be >= 1")
    return run_serial() if workers == 1 else run_parallel(workers)


if __name__ == "__main__":
    raise SystemExit(main())
