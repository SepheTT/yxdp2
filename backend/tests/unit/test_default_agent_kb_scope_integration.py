"""Integration smoke: real resolver + real search_skill_kb builder + real wiring.

Only the DB access layer (resolve_readable_doc_ids + fetch_all inside the
resolver) and the retrieval executor are faked. This exercises the authentic
``_build_tool_runtime_tool_set`` → ``resolve_default_agent_retrieval_scope`` →
``build_search_skill_kb_runtime_tool`` path and asserts the trace-facing scope
summary for the plan's acceptance scenarios.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services import default_agent_kb_scope_service as scope_svc  # noqa: E402
from app.services.default_agent_constants import (  # noqa: E402
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
)
from app.services.tool_runtime.run_tool_context import RunToolContext  # noqa: E402
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext  # noqa: E402


# ── minimal KB fixture ──
DOCS = {
    # formal kb_upload doc, readable, NOT bound to the default agent skill
    "guide-1": {"doc_title": "抗菌药指南", "index_status": "success",
                "source_channel": "kb_upload", "source_file_id": "f-guide-1", "is_searchable": True},
    # virtual distilled doc — no backing file
    "distill-1": {"doc_title": "妊娠用药蒸馏", "index_status": "success",
                  "source_channel": "distillation", "source_file_id": None, "is_searchable": True},
    # chat upload — excluded by default, may enter via explicit reference
    "chat-1": {"doc_title": "临时上传", "index_status": "success",
               "source_channel": "chat_upload", "source_file_id": "f-chat-1", "is_searchable": True},
}
FILE_CHANNEL = {"f-guide-1": "kb_upload", "f-chat-1": "chat_upload"}


def _fake_fetch_all(conn, sql: str, params: tuple = ()):
    sql_l = " ".join(sql.split()).lower()
    ids = list(params[0]) if params else []
    if "d.source_file_id = any(%s)" in sql_l:
        return [
            {"doc_id": d}
            for d, doc in DOCS.items()
            if doc["source_file_id"] in ids and doc["is_searchable"]
        ]
    if "d.index_status" in sql_l and "left join files" in sql_l:
        out = []
        for d in ids:
            doc = DOCS.get(d)
            if not doc:
                continue
            fid = doc["source_file_id"]
            out.append({
                "doc_id": d, "doc_title": doc["doc_title"], "index_status": doc["index_status"],
                "doc_channel": doc["source_channel"], "file_channel": FILE_CHANNEL.get(fid) if fid else None,
            })
        return out
    if "from kb_documents" in sql_l and "lower(doc_title)" in sql_l:
        explicit_ids = set(params[0] or [])
        titles = set(params[1] or [])
        channels = set(params[2] or [])
        out = []
        for d, doc in DOCS.items():
            if not doc["is_searchable"]:
                continue
            if d in explicit_ids or (
                str(doc["doc_title"]).lower() in titles
                and str(doc["source_channel"]).lower() in channels
            ):
                out.append({"doc_id": d, "doc_title": doc["doc_title"]})
        return out
    if "select doc_id, doc_title from kb_documents" in sql_l:
        return [{"doc_id": d, "doc_title": DOCS[d]["doc_title"]} for d in ids if d in DOCS]
    if "select doc_id,source_channel from kb_documents" in sql_l:
        return [
            {"doc_id": d, "source_channel": DOCS[d]["source_channel"]}
            for d in ids
            if d in DOCS
        ]
    if "from distilled_document_versions" in sql_l:
        return []
    return []


def _canonical() -> str:
    return json.dumps(
        {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        ensure_ascii=False,
    )


def _dispatch_ctx(version_meta: dict) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(), warnings=[], trace_steps=[], emit=lambda *a, **k: None,
        strategy={}, version_meta=version_meta, host_conn=object(),
    )


def _default_agent_meta() -> dict:
    return {
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
        "tool_runtime_tools_json": _canonical(),
    }


class TestDefaultAgentKbScopeIntegration(unittest.TestCase):
    def _build(self, readable, *, version_meta, run_ctx, sessions=None):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        sessions = sessions or {}

        def _fake_fetch_one(conn, sql, params=()):
            sql_l = " ".join(sql.split()).lower()
            if "information_schema.columns" in sql_l:
                return {"present": 1}
            if "document_context_json from chat_sessions" in sql_l:
                return {"document_context_json": sessions.get(params[0])}
            return None

        ctx = _dispatch_ctx(version_meta)
        captured: dict = {}
        real_builder = __import__(
            "app.services.tool_runtime.search_skill_kb_tool",
            fromlist=["build_search_skill_kb_runtime_tool"],
        ).build_search_skill_kb_runtime_tool

        def _spy_builder(conn, **kwargs):
            captured["bound_doc_ids"] = kwargs.get("bound_doc_ids")
            captured["dual_layer_scope"] = kwargs.get("dual_layer_scope")
            return real_builder(conn, **kwargs)

        with patch.object(scope_svc, "resolve_readable_doc_ids", return_value=list(readable)), \
             patch.object(scope_svc, "fetch_all", side_effect=_fake_fetch_all), \
             patch.object(scope_svc, "fetch_one", side_effect=_fake_fetch_one), \
             patch(
                 "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
                 side_effect=_spy_builder,
             ), \
             patch(
                 "app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor",
                 return_value=lambda args: {"results": [], "total": 0},
             ):
            tool_set = _build_tool_runtime_tool_set(run_ctx=run_ctx, dispatch_ctx=ctx)
        return tool_set, ctx, captured

    def test_unbound_formal_kb_is_searchable_in_default_chat(self):
        # smoke #1 + #5: an unbound kb_upload doc AND a virtual distilled doc
        # both become searchable in ordinary Default Agent chat.
        tool_set, ctx, captured = self._build(
            ["guide-1", "distill-1"],
            version_meta=_default_agent_meta(),
            run_ctx=RunToolContext(run_id="r", user_id="u1", is_admin=False),
        )
        self.assertIn("search_skill_kb", tool_set.executors)
        self.assertEqual(set(captured["bound_doc_ids"]), {"guide-1", "distill-1"})
        self.assertEqual(ctx.default_agent_kb_scope["mode"], "all_readable_formal_kb")
        self.assertEqual(ctx.default_agent_kb_scope["doc_count"], 2)

    def test_chat_upload_excluded_by_default(self):
        # smoke #4a: chat upload does not enter the default all-readable scope.
        tool_set, ctx, captured = self._build(
            ["guide-1", "chat-1"],
            version_meta=_default_agent_meta(),
            run_ctx=RunToolContext(run_id="r", user_id="u1", is_admin=False),
        )
        self.assertEqual(captured["bound_doc_ids"], ["guide-1"])
        self.assertEqual(ctx.default_agent_kb_scope["excluded_reason_counts"].get("chat_upload"), 1)

    def test_document_session_narrows_to_explicit_doc(self):
        # smoke #3 + acceptance mode=explicit_docs: explicit kb_scope narrows.
        tool_set, ctx, captured = self._build(
            ["guide-1", "distill-1"],
            version_meta=_default_agent_meta(),
            run_ctx=RunToolContext(run_id="r", user_id="u1", is_admin=False,
                                   kb_scope={"doc_ids": ["guide-1"]}),
        )
        self.assertEqual(captured["bound_doc_ids"], ["guide-1"])
        self.assertEqual(ctx.default_agent_kb_scope["mode"], "explicit_docs")
        self.assertEqual(ctx.default_agent_kb_scope["doc_count"], 1)

    def test_referenced_chat_upload_enters_via_explicit_kb_scope(self):
        # smoke #4b: referencing the chat upload's doc (chat.py passes it as
        # kb_scope.doc_ids) lets it into an explicit_docs scope.
        tool_set, ctx, captured = self._build(
            ["guide-1", "chat-1"],
            version_meta=_default_agent_meta(),
            run_ctx=RunToolContext(run_id="r", user_id="u1", is_admin=False,
                                   kb_scope={"doc_ids": ["chat-1"]}),
        )
        self.assertEqual(captured["bound_doc_ids"], ["chat-1"])
        self.assertEqual(ctx.default_agent_kb_scope["mode"], "explicit_docs")

    def test_document_bound_session_suppresses_full_kb_search(self):
        # smoke #3 (real shape): a distilled-document QA session must NOT degrade
        # to a full-KB search. chat_session_id flows via audit_source_context.
        import json as _json
        ctx_json = _json.dumps({"context_type": "distilled_document_set_qa",
                                "documents": [{"document_id": "doc_c72b19df86e3f895d63218edfe8b78f1"}]})
        tool_set, ctx, captured = self._build(
            ["guide-1", "distill-1"],
            version_meta=_default_agent_meta(),
            run_ctx=RunToolContext(run_id="r", user_id="u1", is_admin=False,
                                   audit_source_context={"chat_session_id": "sess-doc"}),
            sessions={"sess-doc": ctx_json},
        )
        # empty bound_doc_ids → search tool hidden, no full-KB pollution
        self.assertEqual(captured["bound_doc_ids"], [])
        self.assertNotIn("search_skill_kb", tool_set.executors)
        self.assertEqual(ctx.default_agent_kb_scope["mode"], "document_context_session")

    def test_document_bound_session_maps_to_distilled_kb_doc_when_available(self):
        import json as _json
        ctx_json = _json.dumps({"context_type": "distilled_document_validation",
                                "document_id": "doc_c72b19df86e3f895d63218edfe8b78f1",
                                "document_title": "妊娠用药蒸馏"})
        tool_set, ctx, captured = self._build(
            ["guide-1", "distill-1"],
            version_meta=_default_agent_meta(),
            run_ctx=RunToolContext(run_id="r", user_id="u1", is_admin=False,
                                   audit_source_context={"chat_session_id": "sess-doc"}),
            sessions={"sess-doc": ctx_json},
        )
        self.assertEqual(captured["bound_doc_ids"], ["distill-1"])
        self.assertIn("search_skill_kb", tool_set.executors)
        self.assertEqual(ctx.default_agent_kb_scope["mode"], "document_context_kb_docs")

    def test_normal_skill_unaffected_uses_binding_table(self):
        # smoke #2 + acceptance: a normal skill never touches the resolver; its
        # search_skill_kb resolves through skill_kb_bindings as before.
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        ctx = _dispatch_ctx({"skill_id": "sk-normal", "tool_runtime_tools_json": _canonical()})
        with patch(
            "app.services.deep_agent_tool_runtime_service.resolve_default_agent_retrieval_scope",
        ) as mock_resolve, patch(
            "app.services.library_access_service.resolve_readable_doc_ids_for_skill",
            return_value=[],  # no bindings → tool hidden, exactly as today
        ):
            tool_set = _build_tool_runtime_tool_set(
                run_ctx=RunToolContext(run_id="r", user_id="u1", is_admin=False),
                dispatch_ctx=ctx,
            )
        mock_resolve.assert_not_called()
        self.assertNotIn("search_skill_kb", tool_set.executors)
        self.assertIsNone(ctx.default_agent_kb_scope)


if __name__ == "__main__":
    unittest.main()
