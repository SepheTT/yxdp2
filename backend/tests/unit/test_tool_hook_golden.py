from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.deep_agent_tool_runtime_service import (  # noqa: E402
    _build_sandbox_tool_catalog,
    _sandbox_tool_specs,
    _tool_args_for_observability,
    _tool_result_preview_json,
    _tool_runtime_event_display_payload,
    _tool_runtime_progress_display,
)
from app.services.default_agent_constants import (  # noqa: E402
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
)
from app.services.tool_runtime.case_context_tool import (  # noqa: E402
    READ_CASE_CONTEXT_TOOL_NAME,
    build_read_case_context_runtime_tool,
)
from app.services.tool_runtime.file_tools import (  # noqa: E402
    QUERY_SQLITE_READONLY_TOOL_NAME,
    VALIDATE_JSON_SCHEMA_TOOL_NAME,
    build_file_tool_catalog,
    build_file_tool_specs,
)
from app.services.tool_runtime.network_tools import (  # noqa: E402
    WEB_FETCH_TOOL_NAME,
    WEB_SEARCH_TOOL_NAME,
    build_network_tool_catalog,
    build_network_tool_specs,
)
from app.services.tool_runtime.orchestration_tools import (  # noqa: E402
    build_orchestration_tool_catalog,
    build_orchestration_tool_specs,
)
from app.services.tool_runtime.registry import (  # noqa: E402
    Realm,
    ToolSpec,
    build_runtime_tool_set,
)
from app.services.tool_runtime.rich_artifact_tools import (  # noqa: E402
    CREATE_RICH_ARTIFACT_TOOL_NAME,
    build_rich_artifact_tool_catalog,
    build_rich_artifact_tool_specs,
)
from app.services.tool_runtime.rich_document_draft_tools import (  # noqa: E402
    UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME,
    build_rich_document_draft_tool_catalog,
    build_rich_document_draft_tool_specs,
)
from app.services.tool_runtime.run_tool_context import RunToolContext  # noqa: E402
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext  # noqa: E402
from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool  # noqa: E402


def _expects_tool_set(func) -> bool:
    return next(iter(inspect.signature(func).parameters), "") == "tool_set"


def _dispatch_ctx() -> SandboxDispatchContext:
    ctx = SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta={
            "skill_id": DEFAULT_AGENT_SKILL_ID,
            "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
        },
    )
    ctx.host_conn = object()
    ctx.network_tools_enabled = True
    return ctx


def _run_ctx() -> RunToolContext:
    return RunToolContext(
        run_id="r1",
        user_id="u1",
        is_admin=False,
        case_context_snapshot={"schema_version": "case_context_snapshot_v1", "source": "synthetic_eval"},
    )


def _make_tool_set():
    dispatch_ctx = _dispatch_ctx()
    run_ctx = _run_ctx()
    specs = list(_sandbox_tool_specs())
    catalog = dict(_build_sandbox_tool_catalog())
    specs.extend(build_rich_artifact_tool_specs())
    catalog.update(build_rich_artifact_tool_catalog())
    specs.extend(build_rich_document_draft_tool_specs())
    catalog.update(build_rich_document_draft_tool_catalog())

    case_builder = build_read_case_context_runtime_tool(run_ctx.case_context_snapshot or {})
    specs.append(
        ToolSpec(
            name=READ_CASE_CONTEXT_TOOL_NAME,
            realm=Realm.HOST_CONTEXT,
            access="read",
            side_effect=False,
            mints_evidence=False,
            required_context=("case_context_snapshot",),
        )
    )
    catalog[READ_CASE_CONTEXT_TOOL_NAME] = case_builder

    search_builder = build_search_skill_kb_runtime_tool(
        None,
        skill_id="skill1",
        user_id="u1",
        is_admin=False,
        kb_scope=None,
        linearrag_trace=[],
        bound_doc_ids=["doc1"],
    )
    assert search_builder is not None
    specs.append(
        ToolSpec(
            name="search_skill_kb",
            realm=Realm.HOST_DB,
            access="read",
            side_effect=False,
            mints_evidence=True,
            required_context=("user_id", "is_admin"),
        )
    )
    catalog["search_skill_kb"] = search_builder

    specs.extend(build_network_tool_specs(web_search_enabled=True))
    catalog.update(build_network_tool_catalog(web_search_enabled=True))
    specs.extend(build_file_tool_specs(sqlite_tools_enabled=True, validation_tools_enabled=True))
    catalog.update(build_file_tool_catalog(sqlite_tools_enabled=True, validation_tools_enabled=True))
    specs.extend(build_orchestration_tool_specs())
    catalog.update(build_orchestration_tool_catalog())

    return build_runtime_tool_set(specs, catalog, run_ctx=run_ctx, dispatch_ctx=dispatch_ctx)


def _call_args(tool_name: str, args: dict) -> dict:
    if _expects_tool_set(_tool_args_for_observability):
        return _tool_args_for_observability(_make_tool_set(), tool_name, args)
    return _tool_args_for_observability(tool_name, args)


def _call_result(tool_name: str, payload: dict) -> str:
    if _expects_tool_set(_tool_result_preview_json):
        return _tool_result_preview_json(_make_tool_set(), tool_name, payload)
    return _tool_result_preview_json(tool_name, payload)


def _call_display(tool_name: str, args: dict, payload: dict | None = None) -> dict:
    if _expects_tool_set(_tool_runtime_progress_display):
        return _tool_runtime_progress_display(_make_tool_set(), tool_name, args, payload)
    return _tool_runtime_progress_display(tool_name, args, payload)


def _call_event_display(
    tool_name: str,
    args: dict,
    payload: dict | None = None,
    *,
    suffix: str = "",
) -> dict:
    if _expects_tool_set(_tool_runtime_event_display_payload):
        return _tool_runtime_event_display_payload(_make_tool_set(), tool_name, args, payload, suffix=suffix)
    return _tool_runtime_event_display_payload(tool_name, args, payload, suffix=suffix)


ARGS_CASES = [
    (
        "create_rich_artifact",
        CREATE_RICH_ARTIFACT_TOOL_NAME,
        {
            "artifact_type": "table",
            "title": "T",
            "fallback_markdown": "M" * 12,
            "file_content": "F" * 7,
            "table": {"columns": ["a"], "rows": [{"a": 1}, {"a": 2}]},
        },
        {
            "artifact_type": "table",
            "title": "T",
            "fallback_markdown": {"chars": 12},
            "file_content": {"chars": 7},
            "table": {"columns": ["a"], "rows": {"row_count": 2}},
        },
    ),
    (
        "update_rich_document_draft",
        UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME,
        {"action": "append", "markdown_delta": "D" * 9, "title": "Draft"},
        {"action": "append", "markdown_delta": {"chars": 9}, "title": "Draft"},
    ),
    (
        "write_file",
        "write_file",
        {"path": "/output/report.md", "content": "C" * 11, "append": False},
        {"path": "/output/report.md", "content": {"chars": 11}, "append": False},
    ),
    (
        "execute_command",
        "execute_command",
        {"command": "x" * 501, "timeout_seconds": 30},
        {"command": "x" * 500, "command_chars": 501, "command_truncated": True, "timeout_seconds": 30},
    ),
    (
        "query_sqlite_readonly",
        QUERY_SQLITE_READONLY_TOOL_NAME,
        {"path": "/input/case.sqlite", "sql": "S" * 201, "max_rows": 5},
        {"path": "/input/case.sqlite", "sql": "S" * 200, "sql_chars": 201, "sql_truncated": True, "max_rows": 5},
    ),
    (
        "else_passthrough",
        "run_skill",
        {"skill_id": "s1", "skill_name": "Name"},
        {"skill_id": "s1", "skill_name": "Name"},
    ),
]


RESULT_CASES = [
    (
        "read_case_context",
        READ_CASE_CONTEXT_TOOL_NAME,
        {
            "ok": True,
            "section": "all",
            "schema_version": "case_context_snapshot_v1",
            "source": "runtime",
            "context": {"a": "SECRET"},
            "warnings": ["w"],
        },
        '{"ok": true, "tool": "read_case_context", "section": "all", "schema_version": "case_context_snapshot_v1", "source": "runtime", "context_redacted": true, "patient_context_keys": [], "patient_fact_keys": [], "clinical_fact_keys": [], "doc_count": 0}',
    ),
    (
        "web_fetch_ok",
        WEB_FETCH_TOOL_NAME,
        {
            "ok": True,
            "url": "https://example.com/a",
            "final_url": "https://example.com/a",
            "status_code": 200,
            "content_type": "text/html",
            "truncated": False,
            "fetched_at": "2026-07-03T00:00:00Z",
            "text": "hello world",
            "title": "Example",
        },
        '{"ok": true, "tool": "web_fetch", "url": "https://example.com/a", "final_url": "https://example.com/a", "status_code": 200, "content_type": "text/html", "truncated": false, "fetched_at": "2026-07-03T00:00:00Z", "text_chars": 11, "title": "Example"}',
    ),
    (
        "web_search_ok",
        WEB_SEARCH_TOOL_NAME,
        {"ok": True, "query": "ppi", "results": [{"title": "A", "snippet": "secret"}], "fetched_at": "now"},
        '{"ok": true, "tool": "web_search", "query": "ppi", "result_count": 1, "fetched_at": "now"}',
    ),
    (
        "search_skill_kb",
        "search_skill_kb",
        {
            "ok": True,
            "total": 1,
            "results": [{"doc_title": "Guide", "page_no": 2, "content": "K" * 20, "score": 0.5, "evidence_token_id": "ev1"}],
        },
        '{"ok": true, "total": 1, "results": [{"doc_title": "Guide", "page_no": 2, "content": {"chars": 20}, "score": 0.5, "evidence_token_id": "ev1"}]}',
    ),
    (
        "query_sqlite_ok",
        QUERY_SQLITE_READONLY_TOOL_NAME,
        {"ok": True, "columns": ["a"], "rows": [{"a": "secret"}], "row_count": 1, "truncated": False},
        '{"ok": true, "columns": ["a"], "row_count": 1, "truncated": false}',
    ),
    (
        "validate_json_schema",
        VALIDATE_JSON_SCHEMA_TOOL_NAME,
        {
            "ok": False,
            "error": "schema_error",
            "message": "bad",
            "error_count": 2,
            "errors": [{"path": "$.a", "message": "bad a"}, {"path": "$.b", "message": "bad b"}],
            "secret": "x",
        },
        '{"ok": false, "error": "schema_error", "message": "bad", "error_count": 2, "error_paths": ["$.a", "$.b"]}',
    ),
    (
        "update_rich_document_draft",
        UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME,
        {"ok": True, "content": "SECRET", "markdown_delta": "DELTA", "artifact_path": "/output/d.md", "title": "Doc"},
        '{"ok": true, "artifact_path": "/output/d.md", "title": "Doc"}',
    ),
    (
        "query_sqlite_error",
        QUERY_SQLITE_READONLY_TOOL_NAME,
        {"ok": False, "error": "bad_sql", "message": "no", "rows": [{"secret": "x"}]},
        '{"ok": false, "error": "bad_sql", "message": "no"}',
    ),
    (
        "web_fetch_error",
        WEB_FETCH_TOOL_NAME,
        {
            "ok": False,
            "url": "http://127.0.0.1",
            "error": "url_safety",
            "reason": "private",
            "safety_summary": "blocked",
            "detail": "detail text",
            "text": "SECRET",
        },
        '{"ok": false, "tool": "web_fetch", "url": "http://127.0.0.1", "final_url": null, "status_code": null, "content_type": null, "truncated": null, "fetched_at": null, "error": "url_safety", "reason": "private", "safety_summary": "blocked", "detail": "detail text"}',
    ),
    (
        "else_truncated",
        "unknown_tool",
        {"text": "z" * 900},
        '{"text": "' + ("z" * 790),
    ),
]


DISPLAY_STARTED_CASES = [
    ("execute_command", "execute_command", {"command": "python3 /skill/scripts/validate_result.py /output/result.json"}, None, {"display_title": "校验输出结果", "display_summary": "result.json"}),
    ("read_file", "read_file", {"path": "/output/result.json", "offset": 10, "max_chars": 20}, None, {"display_title": "读取文件", "display_summary": "result.json · 从第 10 字符继续读取 · 最多 20 字符"}),
    ("write_file", "write_file", {"path": "/output/report.md", "append": True}, None, {"display_title": "写入结果文件", "display_summary": "report.md · 追加内容"}),
    ("create_rich_artifact", CREATE_RICH_ARTIFACT_TOOL_NAME, {"artifact_type": "table", "title": "Table", "fallback_path": "/output/table.md"}, None, {"display_title": "创建 Artifact", "display_summary": "Table · table · table.md"}),
    ("update_rich_document_draft", UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME, {"action": "append", "title": "Doc", "output_path": "/output/doc.md"}, None, {"display_title": "更新文档草稿", "display_summary": "Doc · doc.md · append"}),
    ("list_files", "list_files", {"path": "/output"}, None, {"display_title": "列出文件", "display_summary": "结果文件目录"}),
    ("read_case_context", READ_CASE_CONTEXT_TOOL_NAME, {}, None, {"display_title": "读取病例上下文", "display_summary": "读取结构化病例事实"}),
    ("search_skill_kb", "search_skill_kb", {}, None, {"display_title": "检索知识库", "display_summary": "查找可引用的知识库线索"}),
    ("web_fetch", WEB_FETCH_TOOL_NAME, {"url": "https://example.com"}, None, {"display_title": "读取网页", "display_summary": "https://example.com"}),
    ("web_search", WEB_SEARCH_TOOL_NAME, {"query": "ppi"}, None, {"display_title": "搜索网页", "display_summary": "ppi"}),
    ("query_sqlite_readonly", QUERY_SQLITE_READONLY_TOOL_NAME, {"path": "/input/case.sqlite"}, None, {"display_title": "查询 SQLite", "display_summary": "case.sqlite"}),
    ("validate_json_schema", VALIDATE_JSON_SCHEMA_TOOL_NAME, {"data_path": "/output/result.json"}, None, {"display_title": "校验 JSON", "display_summary": "result.json"}),
    ("list_skills", "list_skills", {"keyword": "PPI"}, None, {"display_title": "查找合适的能力", "display_summary": "查找可用能力 · PPI"}),
    ("run_skill", "run_skill", {"skill_name": "BMI"}, None, {"display_title": "调用子技能", "display_summary": "BMI"}),
    ("fallback", "unknown_tool", {}, None, {"display_title": "调用工具：unknown_tool"}),
]


DISPLAY_STATUS_CASES = [
    ("web_fetch_ok", WEB_FETCH_TOOL_NAME, {"url": "https://example.com"}, {"ok": True, "final_url": "https://example.com", "title": "Example Domain", "content_type": "text/html"}, {"display_title": "读取网页", "display_summary": "Example Domain · text/html"}),
    ("web_fetch_error", WEB_FETCH_TOOL_NAME, {"url": "http://127.0.0.1"}, {"ok": False, "url": "http://127.0.0.1", "safety_summary": "DNS 解析到非公网地址"}, {"display_title": "网页无法读取", "display_summary": "DNS 解析到非公网地址 · http://127.0.0.1"}),
    ("web_search_not_configured", WEB_SEARCH_TOOL_NAME, {"query": "ppi"}, {"ok": False, "error": "web_search_not_configured", "query": "ppi"}, {"display_title": "网页搜索不可用", "display_summary": "网页搜索尚未配置"}),
    ("web_search_error", WEB_SEARCH_TOOL_NAME, {"query": "ppi"}, {"ok": False, "error": "provider_error", "reason": "timeout"}, {"display_title": "网页搜索不可用", "display_summary": "ppi"}),
    ("web_search_success", WEB_SEARCH_TOOL_NAME, {"query": "ppi"}, {"ok": True, "results": [{}, {}]}, {"display_title": "搜索网页", "display_summary": "找到 2 条公开资料"}),
    ("sqlite_error", QUERY_SQLITE_READONLY_TOOL_NAME, {"path": "/input/case.sqlite"}, {"ok": False, "error": "readonly_violation"}, {"display_title": "SQLite 查询不可用", "display_summary": "readonly_violation"}),
    ("sqlite_row_count", QUERY_SQLITE_READONLY_TOOL_NAME, {"path": "/input/case.sqlite"}, {"ok": True, "row_count": 2}, {"display_title": "查询 SQLite", "display_summary": "case.sqlite · 2 行"}),
    ("sqlite_fallback", QUERY_SQLITE_READONLY_TOOL_NAME, {"path": "/input/case.sqlite"}, {"ok": True}, {"display_title": "查询 SQLite", "display_summary": "case.sqlite"}),
    ("validate_error_count", VALIDATE_JSON_SCHEMA_TOOL_NAME, {"data_path": "/output/result.json"}, {"ok": False, "error_count": 3}, {"display_title": "校验 JSON 未通过", "display_summary": "result.json · 3 个错误"}),
    ("validate_error_generic", VALIDATE_JSON_SCHEMA_TOOL_NAME, {"data_path": "/output/result.json"}, {"ok": False, "error": "schema_missing"}, {"display_title": "校验 JSON 不可用", "display_summary": "schema_missing"}),
    ("validate_success", VALIDATE_JSON_SCHEMA_TOOL_NAME, {"data_path": "/output/result.json"}, {"ok": True}, {"display_title": "校验 JSON", "display_summary": "result.json"}),
    ("list_skills_repeat", "list_skills", {}, {"ok": False, "code": "list_skills_repeat_limit", "display_summary": "请从已有候选中选择"}, {"display_title": "已找到候选能力", "display_summary": "请从已有候选中选择"}),
    ("list_skills_total", "list_skills", {"keyword": "ppi"}, {"ok": True, "total": 3}, {"display_title": "已找到可用能力", "display_summary": "找到 3 个可用能力"}),
    ("list_skills_default", "list_skills", {"keyword": "ppi"}, {"ok": True}, {"display_title": "查找合适的能力", "display_summary": "查找可用能力 · ppi"}),
]


SUFFIX_CASES = [
    ("list_skills_repeat_suffix_suppressed", "list_skills", {}, {"ok": False, "code": "list_skills_repeat_limit", "display_summary": "请从已有候选中选择"}, "失败", {"display_title": "已找到候选能力", "display_summary": "请从已有候选中选择"}),
    ("list_skills_total_suffix_suppressed", "list_skills", {"keyword": "ppi"}, {"ok": True, "total": 3}, "完成", {"display_title": "已找到可用能力", "display_summary": "找到 3 个可用能力"}),
    ("execute_suffix_added", "execute_command", {"command": "python3 /skill/scripts/validate_result.py /output/result.json"}, {"ok": True}, "完成", {"display_title": "校验输出结果完成", "display_summary": "result.json"}),
]


AUTO_BOOTSTRAP_CASES = [
    ("started", "write_file", {"path": "/output/result.html"}, None, "", {"display_title": "写入结果文件", "display_summary": "result.html · 写入内容"}),
    (
        "finished",
        "write_file",
        {"path": "/output/result.html"},
        {"ok": True, "path": "/output/result.html", "auto_bootstrap": True, "duration_ms": 1},
        "完成",
        {"display_title": "写入结果文件完成", "display_summary": "result.html · 写入内容"},
    ),
]


class TestToolHookGolden(unittest.TestCase):
    def test_golden_case_count(self):
        total = (
            len(ARGS_CASES)
            + len(RESULT_CASES)
            + len(DISPLAY_STARTED_CASES)
            + len(DISPLAY_STATUS_CASES)
            + len(SUFFIX_CASES)
            + len(AUTO_BOOTSTRAP_CASES)
        )
        self.assertEqual(total, 50)

    def test_args_golden(self):
        for name, tool_name, args, expected in ARGS_CASES:
            with self.subTest(name=name):
                self.assertEqual(_call_args(tool_name, args), expected)

    def test_result_preview_golden(self):
        for name, tool_name, payload, expected in RESULT_CASES:
            with self.subTest(name=name):
                self.assertEqual(_call_result(tool_name, payload), expected)

    def test_display_started_golden(self):
        for name, tool_name, args, payload, expected in DISPLAY_STARTED_CASES:
            with self.subTest(name=name):
                self.assertEqual(_call_display(tool_name, args, payload), expected)

    def test_display_status_golden(self):
        for name, tool_name, args, payload, expected in DISPLAY_STATUS_CASES:
            with self.subTest(name=name):
                self.assertEqual(_call_display(tool_name, args, payload), expected)

    def test_suffix_golden(self):
        for name, tool_name, args, payload, suffix, expected in SUFFIX_CASES:
            with self.subTest(name=name):
                actual = _call_event_display(tool_name, args, payload, suffix=suffix)
                self.assertEqual(actual, expected)
                self.assertNotIn("suppress_suffix", actual)

    def test_auto_bootstrap_golden(self):
        for name, tool_name, args, payload, suffix, expected in AUTO_BOOTSTRAP_CASES:
            with self.subTest(name=name):
                self.assertEqual(_call_event_display(tool_name, args, payload, suffix=suffix), expected)


if __name__ == "__main__":
    unittest.main()
