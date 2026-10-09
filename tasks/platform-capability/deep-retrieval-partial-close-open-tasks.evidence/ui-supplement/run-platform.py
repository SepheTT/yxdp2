"""Serialized offline acceptance using a disposable local test database."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import time

import psycopg
from psycopg import sql
from sqlalchemy import URL

ROOT = Path(__file__).resolve().parents[4]
OUT = Path(__file__).resolve().parent
NAME = "drtasks_ui_20261010_test"

with open("/tmp/yxdp2-test-all.lock", "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    with psycopg.connect(dbname="postgres", user="postgres", autocommit=True) as admin:
        while True:
            count = admin.execute("SELECT count(*) FROM pg_stat_activity").fetchone()[0]
            with (OUT / "test-gate.jsonl").open("a") as log:
                log.write(json.dumps({"at": time.time(), "pg_stat_activity": count}) + "\n")
            print("pg_stat_activity", count, flush=True)
            if count < 45:
                break
            time.sleep(60)
        if admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (NAME,)).fetchone():
            raise RuntimeError("disposable test database unexpectedly exists")
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(NAME)))
        env = {key: value for key, value in os.environ.items() if key in ["PATH", "HOME", "TMPDIR", "LANG", "LC_ALL"]}
        local_user = "postgres"
        test_connection = URL.create("postgresql", database=NAME, username=local_user,
            host="127.0.0.1", password=os.environ.get("PGPASSWORD", local_user)).render_as_string(hide_password=False)
        env.update(TEST_PG_DSN=test_connection, PG_DSN=test_connection,
                   PYTHON_BIN=str(ROOT / "backend/.venv/bin/python"),
                   TEST_ISOLATION_REPORT_DIR=str(OUT / "isolation-platform"))
        started = time.time()
        rc = None
        try:
            with (OUT / "platform.log").open("w") as log:
                proc = subprocess.Popen(["bash", "scripts/acceptance/run_platform_acceptance.sh"],
                    cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                for line in proc.stdout:
                    line = line.replace(test_connection, "[redacted connection]")
                    line = re.sub(r"postgres(?:ql)?://[^\s\"']+", "[redacted connection]", line)
                    log.write(line)
                    log.flush()
                rc = proc.wait()
            (OUT / "platform-exit.json").write_text(json.dumps({"exit_code": rc, "seconds": time.time() - started}) + "\n")
            print("platform exit", rc, flush=True)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(NAME)))
            absent = admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (NAME,)).fetchone() is None
            (OUT / "database-cleanup.json").write_text(json.dumps({"database": NAME, "absent": absent}) + "\n")
            print("disposable test database absent", absent, flush=True)
        raise SystemExit(rc if rc is not None else 1)
