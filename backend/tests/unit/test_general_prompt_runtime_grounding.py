"""General `prompt` runtime: host receipts, private adoption markers, persistence.

Scope of this file — the three properties the runtime must hold:

1. Identity is host-owned. `search_skill_kb` / `read_reference_file` mint receipts
   from what the host actually served; the model only ever sees the opaque
   `source_ref` and can never contribute a document_id / chunk_id / page.
2. The `[[source:<ref>]]` marker is private. It resolves only against this run's
   registry, and it is deleted from the answer whether it resolved or not.
3. The projection is persisted for every terminal state (success / controlled
   failure / cancellation) in `trace_json.knowledge_grounding`, and read back by
   the detail API — never written into output_artifacts_json and never replacing
   agent_trace_json.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.knowledge_source_projection_service import (
    LOCATOR_KIND_CHUNK,
    LOCATOR_KIND_REFERENCE_FILE,
    REJECT_CROSS_REGISTRY_SOURCE_REF,
    REJECT_UNKNOWN_SOURCE_REF,
    RUNTIME_OWNER_GENERAL_PROMPT,
    SCOPE_SKILL_KB,
    STATUS_NOT_USED,
    STATUS_USED,
    USAGE_CITATION,
    HostReceiptRegistry,
    extract_source_markers,
    project_marker_citations,
)

_GTS = "app.services.general_task_service"


def _registry(run_id: str = "run-1") -> HostReceiptRegistry:
    return HostReceiptRegistry(request_id=run_id, scope=SCOPE_SKILL_KB, run_id=run_id)


def _served(registry: HostReceiptRegistry, **overrides):
    payload = {
        "document_id": "doc-1",
        "document_name": "妊娠期用药指南",
        "usage": USAGE_CITATION,
        "runtime_owner": RUNTIME_OWNER_GENERAL_PROMPT,
        "locator_kind": LOCATOR_KIND_CHUNK,
        "chunk_id": "chunk-1",
        "origin_run_id": registry.run_id,
        "page_no": 12,
        "excerpt": "妊娠期禁用该药。",
    }
    payload.update(overrides)
    registry.record_access(channel="search_skill_kb", status="success")
    return registry.mint(**payload)


def _unified_trace_of(params) -> dict:
    """Pick the unified trace payload out of a persisted UPDATE's params."""
    for value in params:
        if isinstance(value, str) and '"run_type"' in value:
            parsed = json.loads(value)
            if isinstance(parsed, dict) and parsed.get("run_type") == "general":
                return parsed
    raise AssertionError("no unified trace payload in persisted params")


class MarkerContractTests(unittest.TestCase):
    def test_markers_are_removed_and_refs_captured_in_order(self):
        text, refs = extract_source_markers(
            "结论一。[[source:src1-aaa]]\n结论二。 [[source:src2-bbb]] 补充说明。[[source:src1-aaa]]"
        )
        self.assertEqual(refs, ["src1-aaa", "src2-bbb"])
        self.assertEqual(text, "结论一。\n结论二。 补充说明。")
        self.assertNotIn("[[", text)

    def test_adopted_marker_projects_the_host_receipt_not_model_text(self):
        registry = _registry()
        receipt = _served(registry)
        text, grounding, trace = project_marker_citations(
            registry, f"妊娠期禁用。[[source:{receipt.source_ref}]]"
        )
        self.assertEqual(text, "妊娠期禁用。")
        self.assertEqual(grounding["status"], STATUS_USED)
        self.assertEqual(grounding["scope"], SCOPE_SKILL_KB)
        (source,) = grounding["sources"]
        self.assertEqual(source["document_id"], "doc-1")
        self.assertEqual(source["chunk_id"], "chunk-1")
        self.assertEqual(source["page_no"], 12)
        self.assertEqual(source["excerpt"], "妊娠期禁用该药。")
        self.assertEqual(trace["adopted_source_count"], 1)

    def test_forged_marker_adopts_nothing_and_still_disappears(self):
        registry = _registry()
        _served(registry)
        text, grounding, trace = project_marker_citations(
            registry, "结论。[[source:src7-forged]] [[source:not-a-ref]]"
        )
        self.assertEqual(text, "结论。")
        self.assertEqual(grounding["status"], STATUS_NOT_USED)
        self.assertEqual(grounding["sources"], [])
        reasons = {item["reason"] for item in trace["rejected_citations"]}
        self.assertEqual(
            reasons, {REJECT_CROSS_REGISTRY_SOURCE_REF, REJECT_UNKNOWN_SOURCE_REF}
        )

    def test_a_ref_minted_by_another_run_never_resolves_here(self):
        other = _registry("run-other")
        foreign = _served(other)
        mine = _registry("run-mine")
        _served(mine, document_id="doc-9", document_name="本 run 文档", chunk_id="chunk-9")
        text, grounding, trace = project_marker_citations(
            mine, f"结论。[[source:{foreign.source_ref}]]"
        )
        self.assertEqual(text, "结论。")
        self.assertEqual(grounding["sources"], [])
        self.assertEqual(
            [item["reason"] for item in trace["rejected_citations"]],
            [REJECT_CROSS_REGISTRY_SOURCE_REF],
        )


class SearchReceiptTests(unittest.TestCase):
    """`search_skill_kb`: real payload executor + the run's minter."""

    def _run_search(self, hits, registry):
        from app.services.tool_runtime import search_skill_kb_tool as sk
        from app.services.general_task_service import _build_skill_runtime_tools

        conn = MagicMock()
        captured: dict[str, object] = {}
        real_builder = sk.build_search_skill_kb_payload_executor

        def _builder(*args, **kwargs):
            captured["receipt_minter"] = kwargs.get("receipt_minter")
            return real_builder(*args, **kwargs)

        exact_hits = []
        for raw_hit in hits:
            hit = dict(raw_hit)
            hit.setdefault(
                "exact_evidence_scope",
                {
                    "doc_id": str(hit.get("doc_id") or ""),
                    "active_parse_run_id": "parse-1",
                    "active_projection_id": "projection-1",
                    "retrieval_tier": "canonical",
                },
            )
            exact_hits.append(hit)
        bundle = SimpleNamespace(
            candidates=tuple(exact_hits),
            trace={"provider": {"provider": "hybrid"}},
            receipt={"contract_version": "document_retrieval_receipt/v1"},
            limitations=(),
        )
        with patch("app.services.data_table_service.list_skill_data_tables", return_value=[]), \
             patch.object(sk, "_resolve_bound_doc_ids", return_value=["doc-1", "doc-2"]), \
             patch.object(sk, "build_search_skill_kb_payload_executor", side_effect=_builder), \
             patch(f"{_GTS}.fetch_all", return_value=[]), \
             patch("app.services.document_retrieval_gateway.search", return_value=bundle):
            _, executors, _ = _build_skill_runtime_tools(
                conn, "skill-1", receipt_registry=registry
            )
            payload = json.loads(
                executors["search_skill_kb"]({"query": "妊娠 用药"}, _run_id="run-1")
            )
        self.assertIsNotNone(captured["receipt_minter"])
        return payload

    def test_each_hit_mints_a_receipt_and_exposes_only_its_ref(self):
        registry = _registry()
        payload = self._run_search(
            [
                {
                    "doc_id": "doc-1",
                    "doc_title": "妊娠期用药指南",
                    "page_no": 12,
                    "chunk_id": "chunk-1",
                    "source_chunk_id": "chunk-1",
                    "text": "妊娠期禁用该药。",
                    "retrieval_score": 0.9,
                    "_retrieval_mode": "hybrid",
                },
                {
                    "doc_id": "doc-2",
                    "doc_title": "抗菌药物指导原则",
                    "page_no": None,
                    "chunk_id": "chunk-2",
                    "source_chunk_id": "chunk-2",
                    "text": "第二段内容。",
                    "retrieval_score": 0.5,
                    "_retrieval_mode": "hybrid",
                },
            ],
            registry,
        )

        refs = [item["source_ref"] for item in payload["results"]]
        self.assertEqual(refs, [r.source_ref for r in registry.receipts])
        for item in payload["results"]:
            # Internal identity must not ride along to the model.
            self.assertNotIn("doc_id", item)
            self.assertNotIn("document_id", item)
        first = registry.get(refs[0])
        self.assertEqual(
            (first.document_id, first.chunk_id, first.page_no, first.locator_kind),
            ("doc-1", "chunk-1", 12, LOCATOR_KIND_CHUNK),
        )
        self.assertEqual(registry.get(refs[1]).document_id, "doc-2")
        self.assertEqual(registry.access_counts()["success"], 1)

    def test_lifecycle_hits_receive_refs_and_replay_through_marker_audit(self):
        for tier in ("approved_derived", "seed"):
            with self.subTest(tier=tier):
                registry = _registry(run_id=f"run-{tier}")
                payload = self._run_search(
                    [
                        {
                            "doc_id": f"doc-{tier}",
                            "doc_title": f"{tier} source",
                            "chunk_id": f"chunk-{tier}",
                            "text": "可引用依据。",
                            "exact_evidence_scope": {
                                "doc_id": f"doc-{tier}",
                                "lifecycle_identity": f"identity-{tier}",
                                "lifecycle_hash": f"sha256:{tier}",
                                "retrieval_tier": tier,
                            },
                        }
                    ],
                    registry,
                )
                source_ref = payload["results"][0]["source_ref"]
                cleaned, grounding, trace = project_marker_citations(
                    registry, f"依据该条。[[source:{source_ref}]]"
                )
                self.assertEqual(cleaned, "依据该条。")
                self.assertEqual(trace["adopted_source_count"], 1)
                source = grounding["sources"][0]
                self.assertEqual(source["retrieval_tier"], tier)
                self.assertEqual(source["lifecycle_identity"], f"identity-{tier}")
                self.assertEqual(source["lifecycle_hash"], f"sha256:{tier}")
                self.assertIsNone(source["parse_run_id"])
                self.assertIsNone(source["projection_id"])

    def test_hit_without_host_identity_stays_uncitable(self):
        registry = _registry()
        payload = self._run_search(
            [{"doc_id": "", "doc_title": "无身份文档", "chunk_id": "", "text": "x"}],
            registry,
        )
        self.assertNotIn("source_ref", payload["results"][0])
        self.assertEqual(registry.receipts, ())

    def test_empty_and_failed_searches_are_recorded_as_access_not_adoption(self):
        registry = _registry()
        self._run_search([], registry)
        self.assertEqual(registry.access_counts()["empty"], 1)
        self.assertEqual(registry.receipts, ())


class ReferenceFileReceiptTests(unittest.TestCase):
    def _build(self, registry, *, original_path=Path('/kb/abx.pdf'), extractor=None):
        from app.services.general_task_service import _build_skill_runtime_tools
        from app.services.tool_runtime import search_skill_kb_tool as sk

        conn = MagicMock()
        ref_rows = [{
            "file_id": "file-1",
            "original_name": "抗菌药物指导原则.pdf",
            "stored_path": "/kb/abx.pdf",
            "storage_backend": "local",
            "storage_key": "kb/abx.pdf",
            "file_size_bytes": 2048,
            "doc_id": "doc-7",
            "folder_id": None,
        }]
        with patch("app.services.data_table_service.list_skill_data_tables", return_value=[]), \
             patch.object(sk, "_resolve_bound_doc_ids", return_value=[]), \
             patch(f"{_GTS}.fetch_all", return_value=ref_rows), \
             patch("app.core.database.fetch_one", return_value=None), \
             patch(f"{_GTS}.require_local_path", return_value=original_path), \
             patch(
                 "app.services.ingest_service.extract_inline_context",
                 side_effect=extractor, return_value="第 3.2 条：术前预防用药不超过 24 小时。",
             ):
            _, executors, _ = _build_skill_runtime_tools(
                conn, "skill-1", receipt_registry=registry
            )
            return json.loads(executors["read_reference_file"]({"file_id": "file-1"}))

    def test_truncation_fact_survives_the_bounded_tool_preview(self):
        from tempfile import TemporaryDirectory
        from app.services.ingest_service import extract_inline_context

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.md'
            path.write_text('合成原文' * 5000, encoding='utf-8')
            payload = self._build(_registry(), original_path=path, extractor=extract_inline_context)
        preview = json.dumps(payload, ensure_ascii=False)[:500]
        self.assertTrue(preview.startswith('{"truncated": true,'))
        self.assertNotIn('[内容已截断]', preview)
        self.assertTrue(payload['content'].endswith('[内容已截断]'))
        self.assertNotIn('truncated', self._build(_registry()))

    def test_reference_file_receipt_has_no_invented_locator(self):
        registry = _registry()
        payload = self._build(registry)

        receipt = registry.get(payload["source_ref"])
        self.assertEqual(receipt.document_id, "doc-7")
        self.assertEqual(receipt.document_name, "抗菌药物指导原则.pdf")
        self.assertEqual(receipt.locator_kind, LOCATOR_KIND_REFERENCE_FILE)
        self.assertIsNone(receipt.page_no)
        self.assertIsNone(receipt.chunk_id)
        self.assertIsNone(receipt.excerpt)

        _, grounding, _ = project_marker_citations(
            registry, f"依据参考文件。[[source:{payload['source_ref']}]]"
        )
        (source,) = grounding["sources"]
        self.assertEqual(source["locator_kind"], LOCATOR_KIND_REFERENCE_FILE)
        self.assertIsNone(source["page_no"])
        self.assertIsNone(source["excerpt"])

    def test_degraded_reference_returns_safe_text_and_warning_without_raw_read(self):
        registry = _registry()
        with patch(
            "app.services.document_table_page_safety_service.read_degraded_safe_text",
            return_value={
                "state": "degraded",
                "content": "SAFE_ALPHA",
                "parse_run_id": "prun-safe",
                "projection_id": "drp-safe",
                "warnings": [{"code": "table_pages_excluded", "excluded_page_numbers": [2]}],
            },
        ), patch(
            "app.services.ingest_service.extract_inline_context"
        ) as raw_read:
            payload = self._build(registry)

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["content"], "SAFE_ALPHA")
        self.assertEqual(payload["warnings"][0]["excluded_page_numbers"], [2])
        receipt = registry.get(payload["source_ref"])
        self.assertEqual(receipt.parse_run_id, "prun-safe")
        self.assertEqual(receipt.projection_id, "drp-safe")
        _, grounding, _ = project_marker_citations(
            registry, f"依据安全投影。[[source:{payload['source_ref']}]]"
        )
        self.assertEqual(grounding["sources"][0]["document_id"], "doc-7")
        raw_read.assert_not_called()


class ExecuteDefaultProjectionTests(unittest.TestCase):
    """The tool loop: marker contract in, cleaned answer + projection out."""

    TOOLS = [{"type": "function", "function": {"name": "search_skill_kb"}}]

    def _run(self, final_text, registry, *, mint=True):
        from app.services.general_task_service import _execute_default

        prompts: list[str] = []

        def _executor(args, _run_id=None):
            if not mint:
                registry.record_access(channel="search_skill_kb", status="empty")
                return json.dumps({"results": [], "total": 0}, ensure_ascii=False)
            receipt = _served(registry)
            return json.dumps(
                {"results": [{"doc_title": receipt.document_name,
                              "page_no": receipt.page_no,
                              "content": "妊娠期禁用该药。",
                              "source_ref": receipt.source_ref}]},
                ensure_ascii=False,
            )

        calls: list[int] = []

        def _mock_llm(messages, tools, **_kwargs):
            prompts.append(messages[0]["content"])
            calls.append(1)
            if len(calls) == 1:
                return {
                    "content": "",
                    "tool_calls": [{
                        "id": "call-1",
                        "function": {"name": "search_skill_kb",
                                     "arguments": json.dumps({"query": "妊娠"})},
                    }],
                }
            return {"content": final_text, "tool_calls": None}

        with patch(f"{_GTS}._call_llm_with_tools", side_effect=_mock_llm):
            result = _execute_default(
                {"logic_notes": "你是审查助手", "skill_md_path": None},
                "妊娠期能用吗",
                tools=self.TOOLS,
                tool_executors={"search_skill_kb": _executor},
                run_id="run-1",
                receipt_registry=registry,
            )
        return result, prompts[0]

    def test_marker_contract_is_injected_and_the_answer_is_cleaned(self):
        registry = _registry()
        result, system_prompt = self._run(
            "妊娠期禁用。[[source:src1-{token}]]".replace("{token}", registry.registry_token),
            registry,
        )
        self.assertIn("[[source:", system_prompt)
        self.assertEqual(result["output"], "妊娠期禁用。")
        self.assertEqual(result["knowledge_grounding"]["status"], STATUS_USED)
        self.assertEqual(len(result["knowledge_grounding"]["sources"]), 1)
        self.assertIn("knowledge_grounding_audit", result["trace"])
        self.assertIn("tool_calls", result["trace"])

    def test_no_marker_means_no_sources_and_a_normal_success(self):
        registry = _registry()
        result, _ = self._run("妊娠期一般不建议使用。", registry)
        self.assertEqual(result["output"], "妊娠期一般不建议使用。")
        self.assertEqual(result["knowledge_grounding"]["status"], STATUS_NOT_USED)
        self.assertEqual(result["knowledge_grounding"]["sources"], [])
        # The served-but-unadopted receipt survives only in the host trace.
        self.assertEqual(result["trace"]["knowledge_grounding_audit"]["served_source_count"], 1)

    def test_failed_search_reports_unavailable_rather_than_not_used(self):
        registry = _registry()
        result, _ = self._run("未找到依据。", registry, mint=False)
        self.assertEqual(result["knowledge_grounding"]["status"], "unavailable")

    def test_run_without_knowledge_keeps_no_grounding_but_has_host_submission(self):
        from app.services.general_task_service import _execute_default

        registry = _registry()
        with patch(f"{_GTS}._call_llm_raw", return_value="纯模型回答"):
            result = _execute_default(
                {"logic_notes": "你是助手", "skill_md_path": None},
                "问题",
                run_id="run-1",
                receipt_registry=registry,
            )
        self.assertNotIn("knowledge_grounding", result)
        from app.services.common_result_exit_service import verify_submission
        self.assertTrue(verify_submission(result, run_id=registry.run_id))
        self.assertNotIn('knowledge_grounding_audit', result['trace'])

    def test_markers_are_stripped_even_when_no_registry_exists(self):
        from app.services.general_task_service import _execute_default

        with patch(f"{_GTS}._call_llm_raw", return_value="回答。[[source:src1-abc]]"):
            result = _execute_default(
                {"logic_notes": "你是助手", "skill_md_path": None}, "问题", run_id="run-1"
            )
        self.assertEqual(result["output"], "回答。")
        self.assertNotIn("knowledge_grounding", result)


class TracePayloadTests(unittest.TestCase):
    def test_payload_survives_when_grounding_is_its_only_content(self):
        from app.services.trace_view_service import build_general_run_trace_payload

        grounding = {"status": STATUS_USED, "scope": SCOPE_SKILL_KB, "sources": []}
        payload = build_general_run_trace_payload(
            runtime_mode="default", knowledge_grounding=grounding
        )
        self.assertIsNotNone(payload)
        self.assertEqual(payload["knowledge_grounding"], grounding)

    def test_payload_without_grounding_is_unchanged(self):
        from app.services.trace_view_service import build_general_run_trace_payload

        self.assertIsNone(build_general_run_trace_payload(runtime_mode="default"))
        payload = build_general_run_trace_payload(
            runtime_mode="default", agent_trace={"tool_calls": []}
        )
        self.assertNotIn("knowledge_grounding", payload)

    def test_parse_returns_grounding_and_stays_none_for_legacy_rows(self):
        from app.services.trace_view_service import parse_general_run_trace_view

        grounding = {"status": STATUS_USED, "scope": SCOPE_SKILL_KB, "sources": []}
        row = {"trace_json": json.dumps({
            "run_type": "general", "agent_trace": {"x": 1}, "knowledge_grounding": grounding,
        })}
        self.assertEqual(parse_general_run_trace_view(row)[4], grounding)
        legacy = {"trace_json": None, "agent_trace_json": json.dumps({"x": 1})}
        self.assertIsNone(parse_general_run_trace_view(legacy)[4])

    @patch(f"{_GTS}.list_general_run_events", return_value=[])
    @patch(f"{_GTS}.fetch_one")
    def test_get_general_task_surfaces_grounding_only_when_present(self, mock_fetch_one, _events):
        from app.services.general_task_service import get_general_task

        grounding = {"status": STATUS_USED, "scope": SCOPE_SKILL_KB, "sources": []}
        base_row = {
            "run_id": "run-1", "skill_id": "skill-1", "user_id": "user-1",
            "status": "success", "runtime_mode": "default", "created_at": "2026-07-29T00:00:00Z",
        }
        mock_fetch_one.return_value = {
            **base_row,
            "trace_json": json.dumps({"run_type": "general", "knowledge_grounding": grounding}),
        }
        self.assertEqual(get_general_task(MagicMock(), "run-1")["knowledge_grounding"], grounding)

        mock_fetch_one.return_value = {**base_row, "trace_json": json.dumps({"run_type": "general"})}
        self.assertNotIn("knowledge_grounding", get_general_task(MagicMock(), "run-1"))


class TerminalPersistenceTests(unittest.TestCase):
    """Success, controlled failure and cancellation all persist the projection."""

    GROUNDING = {
        "status": STATUS_USED,
        "scope": SCOPE_SKILL_KB,
        "sources": [{"source_ref": "src1-abc", "source_kind": "kb", "document_id": "doc-1",
                     "document_name": "妊娠期用药指南", "chunk_id": "chunk-1", "page_no": 12,
                     "locator_kind": LOCATOR_KIND_CHUNK, "excerpt": "妊娠期禁用该药。",
                     "usage": USAGE_CITATION, "runtime_owner": RUNTIME_OWNER_GENERAL_PROMPT,
                     "origin_run_id": None}],
    }
    VERSION = {
        "skill_id": "skill-1",
        "skill_version_id": "version-1",
        "runtime_mode": "default",
        "logic_notes": "prompt",
        "skill_md_path": None,
    }

    def _result(self, **overrides):
        result = {
            "output": "妊娠期禁用。",
            "artifacts": [],
            "warnings": [],
            "trace": {"tool_calls": [], "knowledge_grounding_audit": {"adopted_source_count": 1}},
            "knowledge_grounding": dict(self.GROUNDING),
        }
        result.update(overrides)
        return result

    def _sync_updates(self, result, *, cancel_requested=False, file_role_context=None):
        from app.services.general_task_service import run_skill_sync

        updates: list[tuple[str, tuple]] = []
        returned_result = {}

        def _fetch_one(_conn, sql, params=None):
            if "cancel_requested_at" in sql:
                return {"status": "cancelled" if cancel_requested else "running",
                        "cancel_requested_at": "t" if cancel_requested else None}
            if "UPDATE general_runs" in sql:
                updates.append((sql, params))
                return {"run_id": "run-1"}
            return None

        with patch(f"{_GTS}._ensure_skill_runs_create_accept"), \
             patch(f"{_GTS}._enrich_version_with_skill_metadata", return_value=self.VERSION), \
             patch(f"{_GTS}._validate_launch_contract_runtime_files"), \
             patch(
                 f"{_GTS}._build_file_role_context",
                 return_value=file_role_context or {"system": "", "data": ""},
             ), \
             patch(f"{_GTS}._build_skill_runtime_tools", return_value=([], {}, [])), \
             patch(f"{_GTS}._execute_default", return_value=result), \
             patch(f"{_GTS}.fetch_one", side_effect=_fetch_one), \
             patch(f"{_GTS}.execute"), \
             patch(f"{_GTS}.append_general_run_event"):
            try:
                returned_result = run_skill_sync(
                    MagicMock(),
                    skill_id="skill-1",
                    version=self.VERSION,
                    input_text="妊娠期能用吗",
                    lifecycle_enforcement="allow_non_active",
                    run_purpose="eval",
                    run_id_override="run-1",
                )
            except Exception as exc:  # controlled failure re-raises after persisting
                self.assertEqual(type(exc).__name__, "_RecordedRunError")
        return updates, returned_result

    def _assert_grounding_persisted(self, updates, expected_status_sql):
        self.assertTrue(updates, "no terminal UPDATE was issued")
        sql, params = updates[-1]
        self.assertIn(expected_status_sql, sql)
        payload = _unified_trace_of(params)
        self.assertEqual(payload["knowledge_grounding"], self.GROUNDING)
        # The projection lives in trace_json only.
        self.assertEqual(payload["agent_trace"]["tool_calls"], [])
        self.assertNotIn("knowledge_grounding", json.dumps(params[0]))

    def test_sync_success_persists_grounding(self):
        updates, _ = self._sync_updates(self._result())
        self._assert_grounding_persisted(updates, "SET status = 'success'")

    def test_sync_result_surfaces_sample_safety_warning(self):
        updates, returned = self._sync_updates(
            self._result(),
            file_role_context={
                "system": "样例上下文",
                "data": "",
                "warnings": [
                    {"code": "table_pages_excluded", "excluded_page_numbers": [2]}
                ],
            },
        )

        self.assertIn("table_pages_excluded", returned["warnings"])
        payload = _unified_trace_of(updates[-1][1])
        self.assertIn("table_pages_excluded", payload["warnings"])

    def test_sync_controlled_failure_persists_grounding(self):
        updates, _ = self._sync_updates(self._result(status="failed", error="runtime failed"))
        self._assert_grounding_persisted(updates, "SET status = 'failed'")

    def test_sync_cancellation_persists_grounding(self):
        updates, _ = self._sync_updates(self._result(), cancel_requested=True)
        self._assert_grounding_persisted(updates, "SET status = 'cancelled'")

    def test_async_worker_persists_grounding(self):
        from app.services.general_task_service import _run_task

        conn = MagicMock()
        conn_context = MagicMock()
        conn_context.__enter__.return_value = conn
        conn_context.__exit__.return_value = False
        run_row = {
            "bound_files_snapshot_json": None,
            "input_files_json": None,
            "user_id": "user-1",
            "caller_is_admin": 0,
            "department_id": None,
            "file_role_context_snapshot": json.dumps(
                {
                    "system": "",
                    "data": "",
                    "warnings": [
                        {
                            "code": "document_source_safety_indeterminate",
                            "excluded_page_numbers": [],
                        }
                    ],
                }
            ),
            "run_purpose": "eval",
            "external_run_id": None,
            "runtime_origin": "internal",
            "skill_status": "draft",
            "skill_archived_at": None,
        }
        updates: list[tuple[str, tuple]] = []

        def _fetch_one(_conn, sql, params=None):
            if sql.strip().startswith("UPDATE general_runs"):
                updates.append((sql, params))
                return {"run_id": "run-1"}
            if "cancel_requested_at" in sql:
                return {"status": "running", "cancel_requested_at": None}
            return run_row

        with patch(f"{_GTS}.get_conn", return_value=conn_context), \
             patch(f"{_GTS}._enrich_version_with_skill_metadata", return_value=self.VERSION), \
             patch(f"{_GTS}._build_skill_runtime_tools", return_value=([], {}, [])), \
             patch(f"{_GTS}._execute_default", return_value=self._result()), \
             patch(f"{_GTS}.fetch_one", side_effect=_fetch_one), \
             patch(f"{_GTS}.append_general_run_event"):
            _run_task("run-1", {"input_text": "妊娠期能用吗", "options": {}}, self.VERSION)

        terminal = [item for item in updates if "SET status = %s" in item[0]]
        self.assertEqual(len(terminal), 1)
        payload = _unified_trace_of(terminal[0][1])
        self.assertEqual(payload["knowledge_grounding"], self.GROUNDING)
        self.assertIn("document_source_safety_indeterminate", payload["warnings"])

    def test_successful_run_with_valid_grounding_returns_it_in_result(self):
        updates, returned = self._sync_updates(self._result())
        self.assertEqual(returned["knowledge_grounding"], self.GROUNDING)

    def test_malformed_grounding_does_not_appear_in_successful_result(self):
        malformed_grounding = {"status": "invalid_status", "scope": SCOPE_SKILL_KB}
        updates, returned = self._sync_updates(
            self._result(knowledge_grounding=malformed_grounding)
        )
        self.assertNotIn("knowledge_grounding", returned)

    def test_valid_status_with_empty_sources_does_not_appear_in_successful_result(self):
        empty_sources_grounding = {"status": STATUS_USED, "scope": SCOPE_SKILL_KB, "sources": []}
        updates, returned = self._sync_updates(
            self._result(knowledge_grounding=empty_sources_grounding)
        )
        self.assertNotIn("knowledge_grounding", returned)


if __name__ == "__main__":
    unittest.main()
