"""Run synthetic regression on a disposable database in the existing local PG."""
import ast
import json
import os
from pathlib import Path
import re
import sys
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parent


class SafeOutput:
    def __init__(self, stream):
        self.stream = stream
        self.pending = ""

    def write(self, value):
        self.pending += value
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            if re.search(r"(?i)://|password|api_key|token|secret|dsn", line):
                line = "[sensitive output omitted]"
            self.stream.write(line + "\n")
        return len(value)

    def flush(self):
        self.stream.flush()


def main():
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    from sqlalchemy.engine import URL

    sys.stdout, sys.stderr = SafeOutput(sys.stdout), SafeOutput(sys.stderr)
    # Evaluate only the bootstrap's default literal; never load local env files.
    tree = ast.parse((ROOT / "backend/tests/support/test_env.py").read_text())
    default = next(ast.literal_eval(node.value) for node in tree.body
                   if isinstance(node, ast.Assign)
                   and any(isinstance(target, ast.Name) and target.id == "DEFAULT_TEST_PG_DSN"
                           for target in node.targets))
    parts = conninfo_to_dict(default)
    parts.update(host="127.0.0.1", port="5432", dbname="postgres")
    mode = sys.argv[1]
    name = "yxdp2_libbatch_round3_" + uuid.uuid4().hex + "_test"
    summary = {"host": "127.0.0.1", "port": 5432, "database": name,
               "created": False, "dropped": False, "mode": mode}
    exit_code = 1
    with psycopg.connect(make_conninfo(**parts), autocommit=True, connect_timeout=3) as admin:
        try:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            summary["created"] = True
            parts["dbname"] = name
            os.environ["TEST_PG_DSN"] = URL.create(
                "postgresql", username=parts.get("user"), password=parts.get("password"),
                host=parts["host"], port=int(parts["port"]), database=name).render_as_string(hide_password=False)
            os.environ["YXDP2_TEST_MODE"] = "1"
            os.environ["TEST_ISOLATION_REPORT_DIR"] = str(EVIDENCE / ("isolation-" + mode))
            sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
            from tests.support import test_env  # noqa: F401

            modules = sys.argv[2:]
            if mode == "referenced":
                modules = json.loads((EVIDENCE / "referenced-backend-modules.json").read_text())
            if mode == "baseline":
                import subprocess
                import types
                source = subprocess.check_output(
                    ["git", "show", "HEAD:backend/tests/unit/test_library_batch_move_delete_pg.py"], cwd=ROOT, text=True)
                original = types.ModuleType("libbatch_baseline")
                exec(compile(source, "HEAD:test_library_batch_move_delete_pg.py", "exec"), original.__dict__)
                suite = unittest.defaultTestLoader.loadTestsFromModule(original)
            else:
                suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            summary.update(executed=result.testsRun, failures=len(result.failures),
                           errors=len(result.errors), skipped=len(result.skipped), modules=modules)
            exit_code = 0 if result.wasSuccessful() and not result.skipped else 1
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            summary["dropped"] = admin.execute(
                "SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone() is None
            (EVIDENCE / (mode + "-summary.json")).write_text(json.dumps(summary, indent=2) + "\n")
            print(json.dumps(summary, ensure_ascii=False), flush=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
