"""Unit tests for the Default Agent readable-KB scope resolver.

Uses a SQL-shape-aware fake fetch_all/fetch_one plus a patched
resolve_readable_doc_ids so the resolver's own allow-list / narrowing /
document-context logic is tested without a real database. The source_channel
fixture mirrors the live DB distribution (library_upload/api/distillation are
formal; chat_upload/legacy/harness_stage1_demo/user_uploaded_flowchart are not).
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services import default_agent_kb_scope_service as svc  # noqa: E402


# ── Fixture: docs + backing files (channels mirror live DB) ──
DOCS: dict[str, dict] = {
    # formal channels
    "lib-1": {"doc_title": "库上传指南", "index_status": "success",
              "source_channel": "library_upload", "source_file_id": "f-lib-1", "is_searchable": True},
    "api-1": {"doc_title": "API 导入", "index_status": "success",
              "source_channel": "api", "source_file_id": "f-api-1", "is_searchable": True},
    # system KB repair assets keep doc_channel=api but backing file channel marks
    # the seed/repair provenance; they are formal system knowledge.
    "repair-1": {"doc_title": "系统修复规则", "index_status": "success",
                 "source_channel": "api", "source_file_id": "f-repair-1", "is_searchable": True},
    # virtual distilled doc: no backing file
    "distill-1": {"doc_title": "妊娠用药蒸馏", "index_status": "success",
                  "source_channel": "distillation", "source_file_id": None, "is_searchable": True},
    "distill-2": {"doc_title": "妊娠用药蒸馏", "index_status": "success",
                  "source_channel": "distillation", "source_file_id": None, "is_searchable": True},
    # doc_channel is already formal; a future/unknown backing-file provenance
    # should not silently exclude the doc.
    "future-file-1": {"doc_title": "未来导入来源", "index_status": "success",
                      "source_channel": "api", "source_file_id": "f-future-1", "is_searchable": True},
    "dup-old": {"doc_title": "重复指南旧版", "index_status": "success",
                "source_channel": "library_upload", "source_file_id": "f-dup-old", "is_searchable": True},
    "dup-new": {"doc_title": "重复指南新版", "index_status": "success",
                "source_channel": "library_upload", "source_file_id": "f-dup-new", "is_searchable": True},
    "dup-empty-new": {"doc_title": "重复指南空壳新版", "index_status": "success",
                      "source_channel": "library_upload", "source_file_id": "f-dup-empty-new", "is_searchable": True},
    # non-formal channels (must be withheld from default scope)
    "chat-1": {"doc_title": "临时上传报告", "index_status": "success",
               "source_channel": "chat_upload", "source_file_id": "f-chat-1", "is_searchable": True},
    "legacy-1": {"doc_title": "旧库", "index_status": "success",
                 "source_channel": "legacy", "source_file_id": "f-legacy-1", "is_searchable": True},
    "harness-1": {"doc_title": "演示夹具", "index_status": "success",
                  "source_channel": "harness_stage1_demo", "source_file_id": "f-harness-1", "is_searchable": True},
    "flow-1": {"doc_title": "流程图", "index_status": "success",
               "source_channel": "user_uploaded_flowchart", "source_file_id": "f-flow-1", "is_searchable": True},
    # doc channel formal but backing file non-formal → withheld via file channel
    "mismatch-1": {"doc_title": "错配来源", "index_status": "success",
                   "source_channel": "library_upload", "source_file_id": "f-ext-1", "is_searchable": True},
    # readable but not yet indexed
    "pending-1": {"doc_title": "索引中", "index_status": "pending",
                  "source_channel": "kb_upload", "source_file_id": "f-pending-1", "is_searchable": True},
}
FILE_CHANNEL = {
    "f-lib-1": "library_upload", "f-api-1": "api", "f-chat-1": "chat_upload",
    "f-legacy-1": "legacy", "f-harness-1": "harness_stage1_demo",
    "f-flow-1": "user_uploaded_flowchart", "f-ext-1": "external_facade",
    "f-pending-1": "kb_upload", "f-repair-1": "system_kb_repair",
    "f-future-1": "future_ingest_repair",
    "f-dup-old": "library_upload", "f-dup-new": "library_upload",
    "f-dup-empty-new": "library_upload",
}
FILE_SHA = {
    "f-dup-old": "sha256:same", "f-dup-new": "sha256:same",
    "f-dup-empty-new": "sha256:same",
}
CREATED_AT = {
    "dup-old": "2026-01-01T00:00:00+00:00",
    "dup-new": "2026-02-01T00:00:00+00:00",
    "dup-empty-new": "2026-03-01T00:00:00+00:00",
}
CHUNK_COUNTS = {"dup-old": 20, "dup-new": 30, "dup-empty-new": 0}
FILE_FOLDER = {"f-lib-1": "col-A", "f-api-1": "col-A", "f-chat-1": "col-chat"}

# per-test toggles
DOC_CONTEXT_COLUMN_EXISTS = [True]
SESSIONS: dict[str, str | None] = {}


def _fake_fetch_all(conn, sql: str, params: tuple):
    sql_l = " ".join(sql.split()).lower()
    ids = list(params[0]) if params else []
    if "count(*) from retrieval_chunks" in sql_l:
        out = []
        for d in ids:
            doc = DOCS.get(d)
            if not doc:
                continue
            fid = doc.get("source_file_id")
            out.append({
                "doc_id": d,
                "file_sha256": FILE_SHA.get(fid),
                "doc_created_at": CREATED_AT.get(d, "2025-01-01T00:00:00+00:00"),
                "file_created_at": CREATED_AT.get(d, "2025-01-01T00:00:00+00:00"),
                "chunk_count": CHUNK_COUNTS.get(d, 1),
            })
        return out
    if "d.source_file_id = any(%s)" in sql_l:
        return [{"doc_id": d} for d, doc in DOCS.items()
                if doc.get("source_file_id") in ids and doc.get("is_searchable")]
    if "f.folder_id = any(%s)" in sql_l:
        out = []
        for d, doc in DOCS.items():
            fid = doc.get("source_file_id")
            if fid and FILE_FOLDER.get(fid) in ids and doc.get("is_searchable"):
                out.append({"doc_id": d})
        return out
    if "d.index_status" in sql_l and "left join files" in sql_l:
        out = []
        for d in ids:
            doc = DOCS.get(d)
            if not doc:
                continue
            fid = doc.get("source_file_id")
            out.append({"doc_id": d, "doc_title": doc["doc_title"], "index_status": doc["index_status"],
                        "doc_channel": doc["source_channel"], "file_channel": FILE_CHANNEL.get(fid) if fid else None})
        return out
    if "from kb_documents" in sql_l and "lower(doc_title)" in sql_l:
        explicit_ids = set(params[0] or [])
        titles = set(params[1] or [])
        channels = set(params[2] or [])
        out = []
        for d, doc in DOCS.items():
            if not doc.get("is_searchable") or doc.get("index_status") != "success":
                continue
            if d in explicit_ids or (
                str(doc.get("doc_title") or "").lower() in titles
                and str(doc.get("source_channel") or "").lower() in channels
            ):
                out.append({"doc_id": d, "doc_title": doc["doc_title"]})
        return out
    if "select doc_id, doc_title from kb_documents" in sql_l:
        return [{"doc_id": d, "doc_title": DOCS[d]["doc_title"]} for d in ids if d in DOCS]
    return []


def _fake_fetch_one(conn, sql: str, params: tuple = ()):
    sql_l = " ".join(sql.split()).lower()
    if "information_schema.columns" in sql_l:
        return {"present": 1} if DOC_CONTEXT_COLUMN_EXISTS[0] else None
    if "document_context_json from chat_sessions" in sql_l:
        return {"document_context_json": SESSIONS.get(params[0])}
    return None


class _ResolverTestBase(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        DOC_CONTEXT_COLUMN_EXISTS[0] = True
        SESSIONS.clear()
        self._fa = patch.object(svc, "fetch_all", side_effect=_fake_fetch_all)
        self._fo = patch.object(svc, "fetch_one", side_effect=_fake_fetch_one)
        self._fa.start()
        self._fo.start()

    def tearDown(self):
        self._fa.stop()
        self._fo.stop()

    def _resolve(self, readable, **kwargs):
        with patch.object(svc, "resolve_readable_doc_ids", return_value=list(readable)):
            return svc.resolve_default_agent_kb_doc_ids(
                self.conn, user_id="u1", is_admin=False, **kwargs
            )


class TestDefaultScopeAllowlist(_ResolverTestBase):
    def test_keeps_only_formal_channels_and_buckets_the_rest(self):
        readable = ["lib-1", "api-1", "repair-1", "distill-1", "chat-1", "legacy-1",
                    "harness-1", "flow-1", "mismatch-1"]
        doc_ids, summary = self._resolve(readable)
        self.assertEqual(summary["mode"], svc.MODE_ALL_READABLE_FORMAL_KB)
        self.assertEqual(set(doc_ids), {"lib-1", "api-1", "repair-1", "distill-1"})
        counts = summary["excluded_reason_counts"]
        # non-formal channels are withheld and reported by channel name
        self.assertEqual(counts.get("chat_upload"), 1)
        self.assertEqual(counts.get("legacy"), 1)
        self.assertEqual(counts.get("harness_stage1_demo"), 1)      # test/harness leak blocked
        self.assertEqual(counts.get("user_uploaded_flowchart"), 1)  # ad-hoc leak blocked
        self.assertEqual(counts.get("external_facade"), 1)          # mismatch-1 via file channel

    def test_virtual_distilled_without_backing_file_is_kept(self):
        doc_ids, summary = self._resolve(["distill-1"])
        self.assertEqual(summary["mode"], svc.MODE_ALL_READABLE_FORMAL_KB)
        self.assertEqual(doc_ids, ["distill-1"])

    def test_unknown_backing_file_channel_does_not_exclude_formal_doc(self):
        doc_ids, summary = self._resolve(["future-file-1"])
        self.assertEqual(summary["mode"], svc.MODE_ALL_READABLE_FORMAL_KB)
        self.assertEqual(doc_ids, ["future-file-1"])
        self.assertNotIn("future_ingest_repair", summary["excluded_reason_counts"])

    def test_not_indexed_bucketed(self):
        doc_ids, summary = self._resolve(["lib-1", "pending-1"])
        self.assertEqual(set(doc_ids), {"lib-1"})
        self.assertEqual(summary["excluded_reason_counts"].get("not_indexed"), 1)

    def test_no_readable_docs(self):
        doc_ids, summary = self._resolve([])
        self.assertEqual(doc_ids, [])
        self.assertEqual(summary["mode"], svc.MODE_NO_READABLE_KB)

    def test_only_non_formal_docs_yields_no_readable(self):
        doc_ids, summary = self._resolve(["chat-1", "harness-1"])
        self.assertEqual(doc_ids, [])
        self.assertEqual(summary["mode"], svc.MODE_NO_READABLE_KB)
        self.assertEqual(summary["excluded_reason_counts"].get("chat_upload"), 1)
        self.assertEqual(summary["excluded_reason_counts"].get("harness_stage1_demo"), 1)

    def test_duplicate_file_sha_keeps_newest_doc_that_has_real_chunks(self):
        doc_ids, summary = self._resolve(["dup-old", "dup-new", "dup-empty-new"])

        self.assertEqual(doc_ids, ["dup-new"])
        self.assertEqual(summary["excluded_reason_counts"].get("duplicate_source_sha"), 2)

    def test_missing_sha_is_not_collapsed_with_other_missing_sha_docs(self):
        doc_ids, _summary = self._resolve(["lib-1", "api-1"])

        self.assertEqual(doc_ids, ["lib-1", "api-1"])


class TestExplicitScope(_ResolverTestBase):
    def test_explicit_doc_ids_narrow_and_intersect_readable(self):
        doc_ids, summary = self._resolve(["lib-1", "api-1"], kb_scope={"doc_ids": ["api-1"]})
        self.assertEqual(summary["mode"], svc.MODE_EXPLICIT_DOCS)
        self.assertEqual(doc_ids, ["api-1"])

    def test_explicit_doc_not_readable_dropped_no_fallback(self):
        doc_ids, summary = self._resolve(["lib-1"], kb_scope={"doc_ids": ["api-1"]})
        self.assertEqual(doc_ids, [])
        self.assertEqual(summary["mode"], svc.MODE_NO_READABLE_KB)
        self.assertEqual(summary["excluded_reason_counts"].get("explicit_scope_unreadable"), 1)

    def test_referenced_chat_upload_can_enter_via_runtime_file_ids(self):
        doc_ids, summary = self._resolve(["lib-1", "chat-1"], runtime_file_ids=["f-chat-1"])
        self.assertEqual(summary["mode"], svc.MODE_EXPLICIT_DOCS)
        self.assertEqual(doc_ids, ["chat-1"])

    def test_collection_ids_narrow_to_folder_docs(self):
        doc_ids, summary = self._resolve(["lib-1", "api-1", "distill-1"], kb_scope={"collection_ids": ["col-A"]})
        self.assertEqual(summary["mode"], svc.MODE_EXPLICIT_DOCS)
        self.assertEqual(set(doc_ids), {"lib-1", "api-1"})

    def test_explicit_scope_bypasses_formal_channel_filter(self):
        doc_ids, summary = self._resolve(["harness-1"], kb_scope={"doc_ids": ["harness-1"]})
        self.assertEqual(summary["mode"], svc.MODE_EXPLICIT_DOCS)
        self.assertEqual(doc_ids, ["harness-1"])


class TestDocumentBoundSession(_ResolverTestBase):
    def test_document_bound_session_suppresses_full_kb(self):
        SESSIONS["sess-doc"] = json.dumps(
            {"context_type": "distilled_document_validation", "document_id": "doc_abc"}
        )
        doc_ids, summary = self._resolve(["lib-1", "api-1"], chat_session_id="sess-doc")
        self.assertEqual(doc_ids, [])
        self.assertEqual(summary["mode"], svc.MODE_DOCUMENT_CONTEXT_SESSION)

    def test_document_bound_session_maps_to_readable_distilled_kb_by_title(self):
        SESSIONS["sess-doc"] = json.dumps(
            {
                "context_type": "distilled_document_validation",
                "document_id": "doc_abc",
                "document_title": "妊娠用药蒸馏",
            }
        )
        doc_ids, summary = self._resolve(["lib-1", "distill-1"], chat_session_id="sess-doc")
        self.assertEqual(doc_ids, ["distill-1"])
        self.assertEqual(summary["mode"], svc.MODE_DOCUMENT_CONTEXT_KB_DOCS)

    def test_explicit_kb_doc_id_does_not_expand_through_same_title(self):
        SESSIONS["sess-exact"] = json.dumps(
            {
                "context_type": "distilled_document_validation",
                "kb_doc_id": "distill-1",
                "document_title": "妊娠用药蒸馏",
            }
        )
        doc_ids, summary = self._resolve(["distill-1", "distill-2"], chat_session_id="sess-exact")
        self.assertEqual(["distill-1"], doc_ids)
        self.assertEqual(svc.MODE_DOCUMENT_CONTEXT_KB_DOCS, summary["mode"])

    def test_document_set_qa_shape_also_suppresses_full_kb(self):
        SESSIONS["sess-set"] = json.dumps(
            {"context_type": "distilled_document_set_qa", "documents": [{"document_id": "doc_abc"}]}
        )
        doc_ids, summary = self._resolve(["lib-1"], chat_session_id="sess-set")
        self.assertEqual(doc_ids, [])
        self.assertEqual(summary["mode"], svc.MODE_DOCUMENT_CONTEXT_SESSION)

    def test_non_document_session_still_searches_full_kb(self):
        SESSIONS["sess-plain"] = None
        doc_ids, summary = self._resolve(["lib-1"], chat_session_id="sess-plain")
        self.assertEqual(doc_ids, ["lib-1"])
        self.assertEqual(summary["mode"], svc.MODE_ALL_READABLE_FORMAL_KB)

    def test_explicit_reference_overrides_document_binding(self):
        SESSIONS["sess-doc"] = json.dumps({"context_type": "distilled_document_validation", "document_id": "x"})
        doc_ids, summary = self._resolve(
            ["lib-1", "api-1"], chat_session_id="sess-doc", kb_scope={"doc_ids": ["lib-1"]}
        )
        self.assertEqual(doc_ids, ["lib-1"])
        self.assertEqual(summary["mode"], svc.MODE_EXPLICIT_DOCS)

    def test_missing_column_is_tolerated(self):
        DOC_CONTEXT_COLUMN_EXISTS[0] = False
        SESSIONS["sess-doc"] = json.dumps({"context_type": "distilled_document_validation", "document_id": "x"})
        doc_ids, summary = self._resolve(["lib-1"], chat_session_id="sess-doc")
        # Column absent → cannot detect binding → normal full-KB behavior, no crash
        self.assertEqual(doc_ids, ["lib-1"])
        self.assertEqual(summary["mode"], svc.MODE_ALL_READABLE_FORMAL_KB)

    def test_document_context_read_error_rolls_back_and_fails_closed(self):
        def _raising_fetch_one(conn, sql: str, params: tuple = ()):
            sql_l = " ".join(sql.split()).lower()
            if "information_schema.columns" in sql_l:
                return {"present": 1}
            if "document_context_json from chat_sessions" in sql_l:
                raise psycopg.OperationalError("simulated transaction-aborting read")
            return None

        with self.assertLogs(svc.logger, level="WARNING") as logs, \
             patch.object(svc, "resolve_readable_doc_ids", return_value=["lib-1"]), \
             patch.object(svc, "fetch_one", side_effect=_raising_fetch_one):
            doc_ids, summary = svc.resolve_default_agent_kb_doc_ids(
                self.conn, user_id="u1", is_admin=False, chat_session_id="sess-doc"
            )

        self.conn.rollback.assert_called()
        self.assertTrue(any("document_context_json read failed" in msg for msg in logs.output))
        self.assertEqual(doc_ids, [])
        self.assertEqual(summary["mode"], svc.MODE_DOCUMENT_CONTEXT_SESSION)
        self.assertEqual(summary["excluded_reason_counts"].get("document_context_read_failed"), 1)

    def test_document_context_column_probe_error_fails_closed(self):
        def _raising_fetch_one(conn, sql: str, params: tuple = ()):
            sql_l = " ".join(sql.split()).lower()
            if "information_schema.columns" in sql_l:
                raise psycopg.OperationalError("simulated probe outage")
            return None

        with self.assertLogs(svc.logger, level="WARNING") as logs, \
             patch.object(svc, "resolve_readable_doc_ids", return_value=["lib-1"]), \
             patch.object(svc, "fetch_one", side_effect=_raising_fetch_one):
            doc_ids, summary = svc.resolve_default_agent_kb_doc_ids(
                self.conn, user_id="u1", is_admin=False, chat_session_id="sess-doc"
            )

        self.conn.rollback.assert_called()
        self.assertTrue(any("column probe failed" in msg for msg in logs.output))
        self.assertEqual(doc_ids, [])
        self.assertEqual(summary["mode"], svc.MODE_DOCUMENT_CONTEXT_SESSION)
        self.assertEqual(summary["excluded_reason_counts"].get("document_context_read_failed"), 1)

    def test_unexpected_document_context_probe_error_is_not_silent_fallback(self):
        def _raising_fetch_one(conn, sql: str, params: tuple = ()):
            sql_l = " ".join(sql.split()).lower()
            if "information_schema.columns" in sql_l:
                raise RuntimeError("programming bug")
            return None

        with self.assertLogs(svc.logger, level="WARNING") as logs, \
             patch.object(svc, "resolve_readable_doc_ids", return_value=["lib-1"]), \
             patch.object(svc, "fetch_one", side_effect=_raising_fetch_one), \
             self.assertRaises(RuntimeError):
            svc.resolve_default_agent_kb_doc_ids(
                self.conn, user_id="u1", is_admin=False, chat_session_id="sess-doc"
            )
        self.conn.rollback.assert_called()
        self.assertTrue(any("unexpected document_context_json column probe failure" in msg for msg in logs.output))


class TestPermissionBoundary(_ResolverTestBase):
    def test_delegates_to_readable_resolver(self):
        with patch.object(svc, "resolve_readable_doc_ids", return_value=[]) as mock_readable:
            doc_ids, summary = svc.resolve_default_agent_kb_doc_ids(
                self.conn, user_id="nobody", is_admin=False, kb_scope={"doc_ids": ["lib-1", "api-1"]}
            )
        mock_readable.assert_called_once()
        self.assertEqual(doc_ids, [])
        self.assertEqual(summary["mode"], svc.MODE_NO_READABLE_KB)

    def test_admin_range_flows_through(self):
        with patch.object(svc, "resolve_readable_doc_ids", return_value=["lib-1", "api-1"]) as mock_readable:
            doc_ids, summary = svc.resolve_default_agent_kb_doc_ids(
                self.conn, user_id="admin", is_admin=True
            )
        self.assertTrue(mock_readable.call_args.kwargs["is_admin"])
        self.assertEqual(set(doc_ids), {"lib-1", "api-1"})
        self.assertEqual(summary["mode"], svc.MODE_ALL_READABLE_FORMAL_KB)


if __name__ == "__main__":
    unittest.main()
