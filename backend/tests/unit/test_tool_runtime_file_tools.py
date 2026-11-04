from __future__ import annotations

import importlib.util
import json
import shlex
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.file_tools import (  # noqa: E402
    QUERY_SQLITE_READONLY_TOOL_NAME,
    VALIDATE_JSON_SCHEMA_TOOL_NAME,
    build_file_tool_catalog,
)
from app.services.tool_runtime.run_tool_context import RunToolContext  # noqa: E402
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext  # noqa: E402


def _load_helper_module():
    path = Path(__file__).resolve().parents[2] / "app" / "services" / "tool_runtime" / "assets" / "tool_runtime_helper.py"
    spec = importlib.util.spec_from_file_location("tool_runtime_helper_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class FakeSandboxSession:
    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.helper_write_count = 0
        self.request_payloads: list[dict] = []
        self.response_read_max_chars: list[int] = []

    def write_text_file(self, path: str, content: str, *, append: bool = False):
        if path.startswith("/work/.yxdp2_tool_runtime_helper_"):
            self.helper_write_count += 1
        if path.startswith("/work/.yxdp2_tool_request_"):
            self.request_payloads.append(json.loads(content))
        if append:
            self.files[path] = self.files.get(path, "") + content
        else:
            self.files[path] = content
        return True, ""

    def read_text_file(self, path: str, max_chars: int = 12000, offset: int = 0):
        if path.startswith("/work/.yxdp2_tool_response_"):
            self.response_read_max_chars.append(max_chars)
        if path not in self.files:
            return False, f"file not found: {path}"
        return True, self.files[path][offset:offset + max_chars]

    def execute_command(self, command: str, timeout: int = 30):
        parts = shlex.split(command)
        if parts and parts[0] == "python3":
            request_path = parts[2]
            response_path = parts[3]
            request = json.loads(self.files[request_path])
            self.files[response_path] = json.dumps(
                {
                    "ok": True,
                    "operation": request.get("operation"),
                    "columns": ["n"],
                    "rows": [[1]],
                    "row_count": 1,
                    "truncated": False,
                }
            )
            return 0, "", ""
        if parts[:2] == ["rm", "-f"]:
            for path in parts[2:]:
                self.files.pop(path, None)
            return 0, "", ""
        return 127, "", "unexpected command"


def _dispatch_ctx(session: FakeSandboxSession) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=session,
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta={},
    )


class TestToolRuntimeFileTools(unittest.TestCase):
    def test_default_sandbox_packages_include_jsonschema(self):
        from app.services.sandbox_package_metadata import DEFAULT_PYTHON_PACKAGES

        self.assertIn("jsonschema", DEFAULT_PYTHON_PACKAGES)

    def test_file_tool_wrapper_overwrites_helper_each_call_and_reads_large_response(self):
        session = FakeSandboxSession()
        catalog = build_file_tool_catalog(sqlite_tools_enabled=True, validation_tools_enabled=False)
        executor = catalog[QUERY_SQLITE_READONLY_TOOL_NAME].build_executor(
            RunToolContext(run_id="r1", user_id="u1", is_admin=False),
            _dispatch_ctx(session),
        )

        first = executor({"path": "/input/case.sqlite", "sql": "SELECT 1"})
        second = executor({"path": "/input/case.sqlite", "sql": "SELECT 1"})

        self.assertTrue(first.payload["ok"])
        self.assertTrue(second.payload["ok"])
        self.assertEqual(session.helper_write_count, 2)
        self.assertTrue(session.response_read_max_chars)
        self.assertTrue(all(value == 256 * 1024 for value in session.response_read_max_chars))

    def test_validation_tool_arguments_cannot_override_operation_to_sqlite(self):
        session = FakeSandboxSession()
        catalog = build_file_tool_catalog(sqlite_tools_enabled=False, validation_tools_enabled=True)
        executor = catalog[VALIDATE_JSON_SCHEMA_TOOL_NAME].build_executor(
            RunToolContext(run_id="r1", user_id="u1", is_admin=False),
            _dispatch_ctx(session),
        )

        result = executor({
            "operation": QUERY_SQLITE_READONLY_TOOL_NAME,
            "path": "/input/case.sqlite",
            "sql": "SELECT 1",
            "data_path": "/output/result.json",
            "schema_path": "/skill/schema.json",
        })

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["operation"], VALIDATE_JSON_SCHEMA_TOOL_NAME)
        self.assertEqual(session.request_payloads[-1]["operation"], VALIDATE_JSON_SCHEMA_TOOL_NAME)
        self.assertNotIn("path", session.request_payloads[-1])
        self.assertNotIn("sql", session.request_payloads[-1])

    def test_sqlite_tool_arguments_cannot_override_operation_to_validation(self):
        session = FakeSandboxSession()
        catalog = build_file_tool_catalog(sqlite_tools_enabled=True, validation_tools_enabled=False)
        executor = catalog[QUERY_SQLITE_READONLY_TOOL_NAME].build_executor(
            RunToolContext(run_id="r1", user_id="u1", is_admin=False),
            _dispatch_ctx(session),
        )

        result = executor({
            "operation": VALIDATE_JSON_SCHEMA_TOOL_NAME,
            "data_path": "/output/result.json",
            "schema_path": "/skill/schema.json",
            "path": "/input/case.sqlite",
            "sql": "SELECT 1",
        })

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["operation"], QUERY_SQLITE_READONLY_TOOL_NAME)
        self.assertEqual(session.request_payloads[-1]["operation"], QUERY_SQLITE_READONLY_TOOL_NAME)
        self.assertNotIn("data_path", session.request_payloads[-1])
        self.assertNotIn("schema_path", session.request_payloads[-1])

    def test_helper_query_sqlite_readonly_success_and_truncation(self):
        helper = _load_helper_module()
        with tempfile.TemporaryDirectory() as tmp:
            old_read_roots = helper.READ_ROOTS
            old_write_roots = helper.WRITE_ROOTS
            helper.READ_ROOTS = (tmp,)
            helper.WRITE_ROOTS = (tmp,)
            try:
                db_path = Path(tmp) / "case.sqlite"
                conn = sqlite3.connect(db_path)
                conn.execute("CREATE TABLE fee_items (item_code TEXT, amount REAL)")
                conn.executemany("INSERT INTO fee_items VALUES (?, ?)", [("A001", 120.0), ("B002", 80.0)])
                conn.commit()
                conn.close()

                payload = helper._query_sqlite_readonly(
                    {
                        "path": str(db_path),
                        "sql": "SELECT item_code, amount FROM fee_items ORDER BY amount DESC",
                        "max_rows": 1,
                    }
                )
            finally:
                helper.READ_ROOTS = old_read_roots
                helper.WRITE_ROOTS = old_write_roots

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["columns"], ["item_code", "amount"])
        self.assertEqual(payload["rows"], [["A001", 120.0]])
        self.assertEqual(payload["row_count"], 1)
        self.assertTrue(payload["truncated"])
        from app.services.runtime_limit_visibility import sqlite_delivery_hits
        entry,=sqlite_delivery_hits(payload)
        self.assertEqual(entry['limit_key'],'sqlite.rows')
        self.assertFalse(entry['unfinished'][0]['known'])
        self.assertIsNone(entry['unfinished'][0]['remaining'])
        self.assertEqual(entry['unfinished'][0]['scope_ref']['scope'],'query_result')

    def test_sqlite_field_and_response_windows_keep_distinct_visible_counts(self):
        from app.services.runtime_limit_visibility import sqlite_delivery_hits
        helper = _load_helper_module()
        with tempfile.TemporaryDirectory() as tmp:
            helper.READ_ROOTS = helper.WRITE_ROOTS = (tmp,)
            path = Path(tmp) / 'synthetic.sqlite'
            with sqlite3.connect(path) as conn:
                conn.execute('CREATE TABLE synthetic (value TEXT)')
                conn.executemany('INSERT INTO synthetic VALUES (?)', [('abcdef',), ('z',)])
            payload = helper._query_sqlite_readonly(dict(path=str(path),sql='SELECT value FROM synthetic ORDER BY rowid',
                max_rows=2,max_field_chars=3))
        entry,=sqlite_delivery_hits(payload)
        self.assertEqual((entry['limit_key'],entry['effective_value']),('sqlite.field_chars',3))
        self.assertEqual(entry['unfinished'][0]['remaining'],1)
        self.assertEqual(payload['row_count'],2)
        self.assertFalse(payload['delivery']['has_more_rows'])
        helper.MAX_RESPONSE_CHARS=500
        response=helper._fit_response(dict(ok=True,columns=['value'],rows=[['x'*1000],['y'*1000]],row_count=2))
        self.assertLessEqual(len(json.dumps(response,ensure_ascii=False,sort_keys=True)),500)
        entry,=sqlite_delivery_hits(response)
        self.assertEqual(entry['limit_key'],'sqlite.response_chars')
        self.assertEqual(entry['unfinished'][0]['remaining'],2-response['row_count'])
        # No host-side hit is invented merely from a query's SQL LIMIT.
        self.assertEqual(sqlite_delivery_hits(dict(ok=True,rows=[[1]],row_count=1)),[])

    def test_helper_queries_non_immutable_sqlite_from_readonly_input_snapshot(self):
        helper = _load_helper_module()
        with tempfile.TemporaryDirectory() as input_tmp, tempfile.TemporaryDirectory() as work_tmp:
            input_dir = Path(input_tmp)
            work_dir = Path(work_tmp)
            db_path = input_dir / "case.sqlite"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE fee_items (item_code TEXT, amount REAL)")
            conn.execute("INSERT INTO fee_items VALUES ('A001', 120.0)")
            conn.commit()
            conn.close()

            old_read_roots = helper.READ_ROOTS
            old_write_roots = helper.WRITE_ROOTS
            helper.READ_ROOTS = (str(input_dir),)
            helper.WRITE_ROOTS = (str(work_dir),)
            input_dir.chmod(0o555)
            try:
                payload = helper._query_sqlite_readonly(
                    {
                        "path": str(db_path),
                        "sql": "SELECT count(*) AS n FROM fee_items",
                    }
                )
            finally:
                input_dir.chmod(0o755)
                helper.READ_ROOTS = old_read_roots
                helper.WRITE_ROOTS = old_write_roots
            snapshots_left = list(work_dir.glob(".yxdp2_tool_sqlite_snapshot_*"))

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["columns"], ["n"])
        self.assertEqual(payload["rows"], [[1]])
        self.assertFalse(snapshots_left)

    def test_helper_rejects_writes_recursive_cte_and_unsafe_functions(self):
        helper = _load_helper_module()
        with tempfile.TemporaryDirectory() as tmp:
            old_read_roots = helper.READ_ROOTS
            old_write_roots = helper.WRITE_ROOTS
            helper.READ_ROOTS = (tmp,)
            helper.WRITE_ROOTS = (tmp,)
            db_path = Path(tmp) / "case.sqlite"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE fee_items (item_code TEXT)")
            conn.commit()
            conn.close()
            try:
                cases = [
                    ("UPDATE fee_items SET item_code = 'X'", "readonly_sql_required"),
                    ("WITH RECURSIVE n(x) AS (SELECT 1) SELECT x FROM n", "recursive_cte_not_supported"),
                    ("SELECT randomblob(8)", "readonly_sql_required"),
                ]
                for sql, code in cases:
                    with self.subTest(sql=sql):
                        with self.assertRaises(helper.ToolError) as ctx:
                            helper._query_sqlite_readonly({"path": str(db_path), "sql": sql})
                        self.assertEqual(ctx.exception.code, code)
            finally:
                helper.READ_ROOTS = old_read_roots
                helper.WRITE_ROOTS = old_write_roots

    def test_helper_validate_json_schema_when_dependency_is_available(self):
        try:
            import jsonschema  # noqa: F401
        except Exception:
            self.skipTest("jsonschema is not installed in the backend test environment")
        helper = _load_helper_module()
        with tempfile.TemporaryDirectory() as tmp:
            old_roots = helper.READ_ROOTS
            helper.READ_ROOTS = (tmp,)
            try:
                data_path = Path(tmp) / "result.json"
                schema_path = Path(tmp) / "schema.json"
                data_path.write_text(json.dumps({"findings": [{"evidence": []}]}), encoding="utf-8")
                schema_path.write_text(
                    json.dumps(
                        {
                            "type": "object",
                            "properties": {
                                "findings": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {"evidence": {"type": "array", "minItems": 1}},
                                        "required": ["evidence"],
                                    },
                                }
                            },
                            "required": ["findings"],
                        }
                    ),
                    encoding="utf-8",
                )

                payload = helper._validate_json_schema(
                    {"data_path": str(data_path), "schema_path": str(schema_path)}
                )
            finally:
                helper.READ_ROOTS = old_roots

        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_count"], 1)
        self.assertEqual(payload["errors"][0]["path"], "$.findings[0].evidence")


if __name__ == "__main__":
    unittest.main()
