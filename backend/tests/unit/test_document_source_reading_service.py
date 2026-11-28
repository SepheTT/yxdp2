"""Fixed-evidence (F) tests for bounded Query/Find/Open reading.

Rows, receipts, authorization scopes, and version changes are constructed
fixtures. These tests prove Host-side contracts only; they do not prove real
database ACLs, retrieval, network SSE, model behavior, or medical semantics.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import document_source_reading_service as service
from app.services.document_version_scope_service import CanonicalDocumentScope


def _context() -> dict:
    return {
        "source_document_id": "doc-1",
        "document_title": "同名指南.pdf",
        "parse_run_id": "parse-1",
        "retrieval_projection_id": "projection-1",
    }


def _medical_context() -> dict:
    return {
        **_context(),
        "medical_evidence_contract": {
            "schema_version": "medical-document-evidence-contract/v2",
            "supported_source_types": ["paragraph", "heading", "table_row"],
            "table_context_schema_version": "document-table-row-context/v1",
            "source_explicit_dosage": True,
            "patient_specific_decisions": False,
            "patient_applicability": "not_evaluated",
        },
    }


def _scope(*, session_id: str = "session-1", parse: str = "parse-1", projection: str = "projection-1", denied: tuple[str, ...] = ()):
    exact = CanonicalDocumentScope(
        doc_id="doc-1",
        active_parse_run_id=parse,
        active_projection_id=projection,
    )

    @dataclass
    class Resolved:
        authorization_scope_hash: str
        canonical_scopes: tuple
        denied_requested_ids: tuple

        def authoritative_doc_title(self, _doc_id: str) -> str:
            return "同名指南.pdf"

    return Resolved(
        authorization_scope_hash="scope:" + session_id,
        canonical_scopes=(exact,),
        denied_requested_ids=denied,
    )


def _resolver(conn, authorization_context, requested_scope):
    del conn, requested_scope
    return _scope(session_id=authorization_context.session_id)


def _row(
    *,
    chunk_id: str = "chunk-1",
    text: str = "成年患者在完成评估后，不建议停药。",
    page_no: int = 2,
    total: int = 1,
    source_unit_type: str = "paragraph",
    chunk_order: int | None = None,
) -> dict:
    return {
        "kb_chunk_id": chunk_id,
        "doc_id": "doc-1",
        "parse_run_id": "parse-1",
        "projection_id": "projection-1",
        "source_unit_id": "source-" + chunk_id,
        "page_no": page_no,
        "paragraph_id": "paragraph-" + chunk_id,
        "semantic_parent_id": "parent-1",
        "child_order_in_parent": page_no,
        "evidence_text": text,
        "evidence_text_hash": service._text_hash(text),
        "total_unit_matches": total,
        "source_unit_type": source_unit_type,
        "chunk_order": page_no if chunk_order is None else chunk_order,
    }


def _candidate(text: str = "完整原文单元") -> dict:
    exact = {
        "doc_id": "doc-1",
        "active_parse_run_id": "parse-1",
        "active_projection_id": "projection-1",
        "retrieval_tier": "canonical",
    }
    return {
        "candidate_id": "query-unit-1",
        "chunk_id": "chunk-1",
        "text": text,
        "source_type": "paragraph",
        "exact_evidence_scope": exact,
        "semantic_parent_id": "parent-1",
    }


def _query_meta(question: str, candidates: list[dict]) -> dict:
    scope_hash = "scope:session-1"
    receipt = {
        "contract_version": service.QUERY_RECEIPT_VERSION,
        "authorization_scope_hash": scope_hash,
        "query_hash": service._hash_payload(question),
        "candidate_ids": [item["chunk_id"] for item in candidates],
        "candidate_scope_hashes": [
            service._hash_payload(item["exact_evidence_scope"])
            for item in candidates
        ],
        "complete": False,
        "context_truncated": False,
        "omitted_parent_ids": [],
        "deadline_exceeded": False,
        "retrieval_status": "complete",
        "limitations": [],
    }
    receipt["receipt_hash"] = service._hash_payload(receipt)
    return {
        "retrieval_status": "complete",
        "authorization_scope_hash": scope_hash,
        "retrieval_receipt": receipt,
    }


class GatewayTableRowReadingTest(unittest.TestCase):
    @contextmanager
    def _gateway_rows(self):
        from app.services import document_retrieval_gateway as gateway

        scope = _scope()
        scope._seal = gateway._RESOLVED_SCOPE_SEAL
        scope._historical_doc_ids = frozenset()
        html = "<table></table>"
        structure_hash = service._text_hash(html)
        table = {"table_id": "table-1", "structure_html": html, "structure_html_hash": structure_hash}
        rows, cells, hits = [], [], []
        for index, cell_count in enumerate((129, 129, 1)):
            row_id = f"row-{index}"
            cell_ids = [f"{row_id}-cell-{i}" for i in range(cell_count)]
            rows.append({"row_id": row_id, "table_id": "table-1", "row_index": index, "cell_ids": cell_ids})
            cells.extend({"cell_id": cell_id, "table_id": "table-1", "row_id": row_id, "text": "命中词"}
                         for cell_id in cell_ids)
            hit = _row(chunk_id=f"chunk-{index}", text="命中词", source_unit_type="table_row", chunk_order=index)
            hit["paragraph_id"] = f"table:table-1:row:{row_id}:window:1"
            hit["source_ref"] = {"unit_kind": "table_row", "page_no": hit["page_no"], "table_id": "table-1",
                                 "row_id": row_id, "cell_ids": cell_ids, "paired_structure_kind": "html",
                                 "paired_structure_hash": structure_hash}
            hits.append(hit)
        ir = {"source_document_id": "doc-1", "document_ir": {
            "tables": [table], "table_rows": rows, "table_cells": cells}}

        missing_ids = set()

        def fetch_all(_conn, sql, params):
            if "SELECT kb_chunk_id,chunk_order FROM kb_chunks" in sql:
                return [{key: hit[key] for key in ("kb_chunk_id", "chunk_order")}
                        for hit in hits if hit["chunk_order"] > params[-2]][:params[-1]]
            if "COUNT(*) OVER() AS total_unit_matches" in sql:
                excluded = params[-3]  # exclusion IDs, exact-layout order key, LIMIT
                matching = [hit for hit in hits if hit["kb_chunk_id"] not in excluded]
                return [{**copy.deepcopy(hit), "total_unit_matches": len(matching)}
                        for hit in matching[:params[-1]]]
            self.assertIn("c.kb_chunk_id=ANY(%s)", sql)
            return [copy.deepcopy(hit) for hit in hits
                    if hit["kb_chunk_id"] in params[0] and hit["kb_chunk_id"] not in missing_ids]

        with (patch.object(gateway, "fetch_all", side_effect=fetch_all),
              patch.object(gateway, "filter_default_doc_ids", return_value=(["doc-1"], {})),
              patch.object(gateway, "load_document_ir_view", return_value=ir)):
            yield gateway, scope, missing_ids

    def test_browse_unverifiable_rows_fall_back_but_missing_exact_row_is_fatal(self) -> None:
        conn = object()
        with self._gateway_rows() as (gateway, scope, missing_ids):
            exact = scope.canonical_scopes[0]
            opened = gateway.open_canonical_children(
                conn, resolved_scope=scope, exact_scope=exact, chunk_ids=["chunk-0", "chunk-2"])
            self.assertEqual(["chunk-2"], [row["kb_chunk_id"] for row in opened])
            good = service._candidate_from_row(context=_medical_context(), exact=exact, row=opened[0], unit_ref="good")
            budget = service.ReadingBudget()
            decision = {}
            kwargs = dict(question="命中词", candidates=[good], retrieval_meta=_query_meta("命中词", [good]),
                          context=_medical_context(), budget=budget, supported_source_types={"table_row"},
                          authorization_context=SimpleNamespace(session_id="session-1"), resolve_fn=lambda *_: scope)
            self.assertIsNone(service.prepare_small_document_query_read(conn, decision=decision, **kwargs))
            self.assertEqual("table_row_context_invalid", decision["rejection_reason"])
            self.assertEqual(0, budget.action_count)
            self.assertEqual(0, budget.consumed_bytes)
            fallback = service.prepare_query_read(conn=conn, **kwargs)
            self.assertEqual(["chunk-2"], [unit["chunk_id"] for unit in fallback["citeable_units"]])
            self.assertIn("evidence_recognition", fallback["citeable_units"][0])

            missing_ids.add("chunk-0")
            with self.assertRaisesRegex(gateway.DocumentRetrievalGatewayError, "canonical_browse_unit_missing"):
                service.prepare_small_document_query_read(conn, **kwargs)

    def test_find_unverifiable_rows_count_as_scanned_and_keep_later_match(self) -> None:
        conn = object()
        with self._gateway_rows() as (_gateway, scope, missing_ids):
            auth = SimpleNamespace(session_id="session-1")
            kwargs = dict(context=_medical_context(), authorization_context=auth,
                          resolve_fn=lambda *_: scope, supported_source_types={"table_row"})
            first = service.find_bound_units(conn, keyword="命中词", budget=service.ReadingBudget(), max_units=1, **kwargs)
            self.assertEqual("unsupported_only", first["status"])
            self.assertEqual(3, first["total_unit_matches"])
            self.assertEqual(1, first["structurally_unusable_unit_count"])
            self.assertEqual(["chunk-0"], first["_scanned_chunk_ids"])
            self.assertEqual([], first["matches"])
            self.assertTrue(first["has_more"])

            second = service.find_bound_units(conn, keyword="命中词", budget=service.ReadingBudget(),
                                             exclude_chunk_ids=first["_scanned_chunk_ids"], **kwargs)
            self.assertEqual("matched", second["status"])
            self.assertEqual(2, second["total_unit_matches"])
            self.assertEqual(1, second["structurally_unusable_unit_count"])
            self.assertEqual(["chunk-1", "chunk-2"], second["_scanned_chunk_ids"])
            self.assertEqual(["chunk-2"], [hit["_host_identity"]["chunk_id"] for hit in second["matches"]])
            self.assertFalse(second["has_more"])
            refs = [hit["open_ref"] for hit in second["matches"]]
            open_kwargs = dict(descriptors=second["matches"], selected_open_refs=refs, **kwargs)
            opened = service.open_bound_units(conn, budget=service.ReadingBudget(), **open_kwargs)
            self.assertEqual(["chunk-2"], [unit["chunk_id"] for unit in opened["complete_units"]])
            missing_ids.add("chunk-2")
            with self.assertRaisesRegex(service.DocumentSourceReadingError, "open_source_unit_missing"):
                service.open_bound_units(conn, budget=service.ReadingBudget(), **open_kwargs)


class QueryReadingFixedEvidenceTest(unittest.TestCase):
    def test_small_bound_document_is_delivered_all_or_nothing_in_projection_order(self) -> None:
        question = "开放时段"
        candidate = _candidate("检索首先命中的段落")
        rows = [
            _row(chunk_id="chunk-a", text="第一段。", page_no=1, chunk_order=0),
            _row(chunk_id="chunk-b", text="第二段。", page_no=1, chunk_order=1),
        ]
        budget = service.ReadingBudget()
        result = service.prepare_small_document_query_read(
            object(),
            question=question,
            candidates=[candidate],
            retrieval_meta=_query_meta(question, [candidate]),
            context=_context(),
            authorization_context=SimpleNamespace(session_id="session-1"),
            budget=budget,
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: copy.deepcopy(rows),
        )
        self.assertIsNotNone(result)
        self.assertEqual("complete_document", result["status"])
        self.assertEqual(["第一段。", "第二段。"], [unit["text"] for unit in result["citeable_units"]])
        self.assertTrue(result["small_document_full_read"])
        self.assertEqual(1, budget.action_count)

    def test_long_or_mixed_document_does_not_masquerade_as_complete(self) -> None:
        question = "定位"
        candidate = _candidate()
        cases = [
            [_row(chunk_id=f"chunk-{index}", page_no=1, chunk_order=index) for index in range(service.MAX_SMALL_DOCUMENT_UNITS + 1)],
            [_row(chunk_id="chunk-a", page_no=1, chunk_order=0), _row(chunk_id="chunk-table", page_no=1, chunk_order=1, source_unit_type="table_row")],
        ]
        for rows in cases:
            budget = service.ReadingBudget()
            result = service.prepare_small_document_query_read(
                object(), question=question, candidates=[candidate],
                retrieval_meta=_query_meta(question, [candidate]),
                context=_context(),
                authorization_context=SimpleNamespace(session_id="session-1"),
                budget=budget, resolve_fn=_resolver,
                fetch_fn=lambda *_args, rows=rows: copy.deepcopy(rows),
            )
            self.assertIsNone(result)
            self.assertEqual(0, budget.action_count)
            self.assertEqual(0, budget.consumed_bytes)

    def test_query_requires_real_shaped_receipt_and_full_unit_bytes(self) -> None:
        question = "定位停药原文"
        candidate = _candidate("不建议停药")
        budget = service.ReadingBudget()
        result = service.prepare_query_read(
            question=question,
            candidates=[candidate],
            retrieval_meta=_query_meta(question, [candidate]),
            context=_context(),
            budget=budget,
        )
        self.assertEqual("ok", result["status"])
        self.assertEqual([candidate], result["citeable_units"])
        self.assertEqual(len("不建议停药".encode("utf-8")), budget.consumed_bytes)

    def test_degraded_query_receipt_requires_explicit_caller_opt_in(self) -> None:
        question = "词法降级结果"
        candidate = _candidate("仍需按权威投影恢复的完整原文")
        meta = _query_meta(question, [candidate])
        meta["retrieval_status"] = "degraded"
        receipt = meta["retrieval_receipt"]
        receipt["retrieval_status"] = "degraded"
        receipt["receipt_hash"] = service._hash_payload(
            {key: value for key, value in receipt.items() if key != "receipt_hash"}
        )

        with self.assertRaisesRegex(
            service.DocumentSourceReadingError, "query_receipt_status_invalid"
        ):
            service.prepare_query_read(
                question=question,
                candidates=[candidate],
                retrieval_meta=meta,
                context=_context(),
                budget=service.ReadingBudget(),
            )

        result = service.prepare_query_read(
            question=question,
            candidates=[candidate],
            retrieval_meta=meta,
            context=_context(),
            budget=service.ReadingBudget(),
            accepted_retrieval_statuses={"complete", "degraded"},
        )
        self.assertEqual("ok", result["status"])
        self.assertEqual([candidate], result["citeable_units"])

    def test_query_receipt_tamper_or_scope_mismatch_fails_closed(self) -> None:
        question = "定位"
        candidate = _candidate()
        attacks = []
        missing = _query_meta(question, [candidate])
        missing.pop("retrieval_receipt")
        attacks.append(missing)
        wrong_query = _query_meta(question, [candidate])
        wrong_query["retrieval_receipt"]["query_hash"] = "sha256:" + "0" * 64
        attacks.append(wrong_query)
        wrong_scope = _query_meta(question, [candidate])
        wrong_scope["retrieval_receipt"]["candidate_scope_hashes"] = [
            "sha256:" + "1" * 64
        ]
        wrong_scope["retrieval_receipt"]["receipt_hash"] = service._hash_payload(
            {
                key: value
                for key, value in wrong_scope["retrieval_receipt"].items()
                if key != "receipt_hash"
            }
        )
        attacks.append(wrong_scope)
        for meta in attacks:
            with self.subTest():
                with self.assertRaises(service.DocumentSourceReadingError):
                    service.prepare_query_read(
                        question=question,
                        candidates=[candidate],
                        retrieval_meta=meta,
                        context=_context(),
                        budget=service.ReadingBudget(),
                    )

    def test_parent_context_remains_bounded_navigation_only(self) -> None:
        question = "前提"
        candidate = _candidate()
        candidate["parent_context"] = {
            "text": "父级前提，但不是证据",
            "context_is_evidence": False,
            "context_truncated": False,
        }
        result = service.prepare_query_read(
            question=question,
            candidates=[candidate],
            retrieval_meta=_query_meta(question, [candidate]),
            context=_context(),
            budget=service.ReadingBudget(),
        )
        nav = result["navigation_contexts"][0]
        self.assertEqual("navigation_only", nav["evidence_role"])
        self.assertFalse(nav["complete_unit"])
        self.assertNotIn("parent_context", result["citeable_units"][0].get("source_identity", {}))

    def test_query_never_truncates_and_relabels_oversized_unit_as_evidence(self) -> None:
        question = "超长"
        candidate = _candidate("A" * (service.MAX_QUERY_BYTES + 1))
        result = service.prepare_query_read(
            question=question,
            candidates=[candidate],
            retrieval_meta=_query_meta(question, [candidate]),
            context=_context(),
            budget=service.ReadingBudget(),
        )
        self.assertEqual([], result["citeable_units"])
        self.assertEqual(1, result["omitted_complete_unit_count"])

    def test_query_rejects_non_paragraph_type_before_model_visibility(self) -> None:
        question = "表格"
        candidate = _candidate("表格行内容")
        candidate["source_type"] = "table_row"
        result = service.prepare_query_read(
            question=question,
            candidates=[candidate],
            retrieval_meta=_query_meta(question, [candidate]),
            context=_context(),
            budget=service.ReadingBudget(),
        )
        self.assertEqual([], result["citeable_units"])
        self.assertEqual(1, result["unsupported_unit_count"])


class FindOpenFixedEvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.auth = SimpleNamespace(session_id="session-1")

    def test_find_returns_navigation_preview_then_open_returns_full_unit(self) -> None:
        row = _row(text="对象：成年患者。前提：完成评估。结论：不建议停药。")
        budget = service.ReadingBudget()
        found = service.find_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            keyword="不建议停药",
            budget=budget,
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(row)],
        )
        self.assertEqual("matched", found["status"])
        self.assertEqual("navigation_only", found["matches"][0]["evidence_role"])
        self.assertFalse(found["matches"][0]["complete_unit"])
        opened = service.open_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            descriptors=found["matches"],
            selected_open_refs=[found["matches"][0]["open_ref"]],
            budget=budget,
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(row)],
        )
        self.assertEqual("opened", opened["status"])
        self.assertEqual(row["evidence_text"], opened["complete_units"][0]["text"])
        self.assertIn("对象：成年患者", opened["complete_units"][0]["text"])

    def test_literal_miss_does_not_assert_absence(self) -> None:
        result = service.find_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            keyword="不存在的字面词",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [],
        )
        self.assertEqual("no_match", result["status"])
        self.assertFalse(result["absence_inference_allowed"])

    def test_find_truncation_and_continuation_state_are_explicit(self) -> None:
        rows = [
            _row(chunk_id=f"chunk-{index}", text=f"命中词 单元 {index}", total=12)
            for index in range(service.MAX_FIND_UNITS + 1)
        ]
        result = service.find_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            keyword="命中词",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: copy.deepcopy(rows),
        )
        self.assertEqual(service.MAX_FIND_UNITS, result["returned_unit_count"])
        self.assertTrue(result["truncated"])
        self.assertTrue(result["has_more"])
        self.assertFalse(result["continuation_available"])

    def test_real_table_row_type_is_not_renamed_to_paragraph(self) -> None:
        row = _row(
            text="表题：停药建议；表格行：人群：儿童；结论：不建议停药",
            source_unit_type="table_row",
        )
        result = service.find_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            keyword="不建议停药",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(row)],
        )
        self.assertEqual("unsupported_only", result["status"])
        self.assertEqual([], result["matches"])
        self.assertEqual(1, result["unsupported_unit_count"])

    def test_find_withholds_unknown_and_keeps_supported_match(self) -> None:
        unsupported = _row(
            chunk_id="chunk-unsupported",
            text="needle in unsupported unit",
            source_unit_type="unknown",
            total=2,
        )
        supported = _row(
            chunk_id="chunk-supported",
            text="needle in table row",
            source_unit_type="table_row",
            total=2,
        )
        result = service.find_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            keyword="needle",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [
                copy.deepcopy(unsupported),
                copy.deepcopy(supported),
            ],
            supported_source_types={"paragraph", "table_row"},
        )

        self.assertEqual("matched", result["status"])
        self.assertEqual(1, result["unsupported_unit_count"])
        self.assertEqual(1, len(result["matches"]))
        self.assertIn("chunk-supported", result["matches"][0]["locator"])

    def test_find_skips_structurally_unusable_table_and_keeps_supported_match(self) -> None:
        unusable = _row(
            chunk_id="chunk-unusable-table",
            text="表格行：奥美拉唑",
            source_unit_type="table_row",
            total=2,
        )
        supported = _row(
            chunk_id="chunk-supported-paragraph",
            text="奥美拉唑可用于胃食管反流病。",
            source_unit_type="paragraph",
            total=2,
        )

        result = service.find_bound_units(
            object(),
            context=_medical_context(),
            authorization_context=self.auth,
            keyword="奥美拉唑",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [
                copy.deepcopy(unusable),
                copy.deepcopy(supported),
            ],
            supported_source_types={"paragraph", "heading", "table_row"},
        )

        self.assertEqual("matched", result["status"])
        self.assertEqual(1, result["returned_unit_count"])
        self.assertEqual(0, result["unsupported_unit_count"])
        self.assertEqual(1, result["structurally_unusable_unit_count"])
        self.assertIn("chunk-supported-paragraph", result["matches"][0]["locator"])

    def test_find_reports_only_structurally_unusable_tables_without_raising(self) -> None:
        unusable = _row(
            chunk_id="chunk-unusable-table",
            text="表格行：奥美拉唑",
            source_unit_type="table_row",
        )

        result = service.find_bound_units(
            object(),
            context=_medical_context(),
            authorization_context=self.auth,
            keyword="奥美拉唑",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(unusable)],
            supported_source_types={"paragraph", "heading", "table_row"},
        )

        self.assertEqual("unsupported_only", result["status"])
        self.assertEqual([], result["matches"])
        self.assertEqual(1, result["structurally_unusable_unit_count"])

    def test_find_lookahead_is_not_an_unprocessed_budget_failure(self) -> None:
        for count in (8, 9):
            for source_type in ("figure", "table_row"):
                with self.subTest(count=count, source_type=source_type):
                    rows = [
                        _row(chunk_id=f"chunk-{i}", text="needle", total=count,
                             source_unit_type=source_type)
                        for i in range(count)
                    ]
                    budget = service.ReadingBudget()
                    result = service.find_bound_units(
                        object(), context=_medical_context(), authorization_context=self.auth,
                        keyword="needle", budget=budget, resolve_fn=_resolver,
                        fetch_fn=lambda *_args: copy.deepcopy(rows),
                        supported_source_types={"paragraph", "heading", "table_row"},
                    )
                    self.assertEqual("unsupported_only", result["status"])
                    self.assertEqual([], result["matches"])
                    self.assertEqual(8, result["unsupported_unit_count"]
                                     + result["structurally_unusable_unit_count"])
                    self.assertEqual(0, budget.consumed_bytes)
                    self.assertEqual(count > 8, result["has_more"])
                    self.assertTrue(result["truncated"])  # Withheld units are still an evidence gap.
                    self.assertFalse(result["continuation_available"])
                    self.assertFalse(result["absence_inference_allowed"])

    def test_find_filtered_window_with_lookahead_is_not_budget_exhaustion(self) -> None:
        # Fixed navigation rows represent a raw match removed by the existing
        # row-context materializer, not a claim about actual SQL retrieval.
        rows = [_row(chunk_id=f"chunk-{i}", text="unrelated", total=9) for i in range(9)]
        result = service.find_bound_units(
            object(), context=_context(), authorization_context=self.auth,
            keyword="needle", budget=service.ReadingBudget(), resolve_fn=_resolver,
            fetch_fn=lambda *_args: copy.deepcopy(rows),
        )
        self.assertEqual("no_match", result["status"])
        self.assertEqual(8, result["filtered_nonmember_match_count"])
        self.assertEqual(0, result["consumed_bytes"])
        self.assertTrue(result["has_more"])
        self.assertFalse(result["absence_inference_allowed"])

    def test_find_budget_failure_requires_a_preview_that_does_not_fit(self) -> None:
        for include_first_match in (False, True):
            with self.subTest(include_first_match=include_first_match):
                rows = [_row(text="needle" + "x" * 30, total=2)]
                if include_first_match:
                    rows.insert(0, _row(chunk_id="first", text="needle", total=2))
                budget = service.ReadingBudget(max_total_bytes=6)
                result = service.find_bound_units(
                    object(), context=_context(), authorization_context=self.auth,
                    keyword="needle", budget=budget, resolve_fn=_resolver,
                    fetch_fn=lambda *_args: copy.deepcopy(rows),
                )
                self.assertEqual("matched" if include_first_match else "budget_exhausted",
                                 result["status"])
                self.assertEqual(int(include_first_match), result["returned_unit_count"])
                self.assertEqual(6 if include_first_match else 0, budget.consumed_bytes)
                self.assertTrue(result["truncated"])

    def test_find_full_valid_window_keeps_matches_and_withholds_lookahead(self) -> None:
        rows = [_row(chunk_id=f"chunk-{i}", text="needle", total=9) for i in range(9)]
        result = service.find_bound_units(
            object(), context=_context(), authorization_context=self.auth,
            keyword="needle", budget=service.ReadingBudget(), resolve_fn=_resolver,
            fetch_fn=lambda *_args: copy.deepcopy(rows),
        )
        self.assertEqual("matched", result["status"])
        self.assertEqual(8, result["returned_unit_count"])
        self.assertEqual(48, result["consumed_bytes"])
        self.assertTrue(result["has_more"])
        self.assertTrue(all(not item["complete_unit"] for item in result["matches"]))

    def test_find_structural_skip_does_not_mask_content_identity_error(self) -> None:
        row = _row(text="needle", source_unit_type="table_row")
        row["evidence_text_hash"] = "tampered"
        with self.assertRaises(service.DocumentSourceReadingError) as caught:
            service.find_bound_units(
                object(), context=_medical_context(), authorization_context=self.auth,
                keyword="needle", budget=service.ReadingBudget(), resolve_fn=_resolver,
                fetch_fn=lambda *_args: [copy.deepcopy(row)],
                supported_source_types={"paragraph", "heading", "table_row"},
            )
        self.assertNotIn(caught.exception.code,
                         {"table_row_context_missing", "table_row_context_invalid"})

    def test_find_lookahead_does_not_poison_mixed_supported_and_omitted_window(self) -> None:
        rows = [_row(chunk_id=f"unusable-{i}", text="needle", total=9,
                     source_unit_type="table_row") for i in range(7)]
        rows += [_row(chunk_id="valid", text="needle", total=9),
                 _row(chunk_id="lookahead", text="needle", total=9)]
        result = service.find_bound_units(
            object(), context=_medical_context(), authorization_context=self.auth,
            keyword="needle", budget=service.ReadingBudget(), resolve_fn=_resolver,
            fetch_fn=lambda *_args: copy.deepcopy(rows),
            supported_source_types={"paragraph", "heading", "table_row"},
        )
        self.assertEqual("matched", result["status"])
        self.assertEqual(7, result["structurally_unusable_unit_count"])
        self.assertEqual(1, result["returned_unit_count"])
        self.assertIn("paragraph-valid", result["matches"][0]["locator"])
        self.assertTrue(result["has_more"])
        self.assertFalse(result["absence_inference_allowed"])

    def test_query_type_is_recovered_from_authoritative_row_before_model(self) -> None:
        row = _row(
            text="表格行：不建议停药",
            source_unit_type="table_row",
        )
        exact = _scope().canonical_scopes[0]
        original = service._candidate_from_row(
            context=_context(),
            exact=exact,
            row=row,
            unit_ref="query-unit-1",
        )
        original["source_type"] = "paragraph"
        question = "定位表格"
        hydrated = service.revalidate_query_candidates_before_model(
            object(),
            question=question,
            retrieval_meta=_query_meta(question, [original]),
            context=_context(),
            authorization_context=self.auth,
            candidates=[original],
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(row)],
        )
        self.assertEqual("table_row", hydrated[0]["source_type"])

    def test_query_rehydration_batches_gateway_reads_without_dropping_candidates(self) -> None:
        exact = _scope().canonical_scopes[0]
        chunk_ids = [f"chunk-{index}" for index in range(12)]
        rows = {
            chunk_id: _row(chunk_id=chunk_id, text=f"完整原文 {index}")
            for index, chunk_id in enumerate(chunk_ids)
        }

        def _open(_conn, *, resolved_scope, exact_scope, chunk_ids):
            self.assertEqual(_scope().authorization_scope_hash, resolved_scope.authorization_scope_hash)
            self.assertEqual(exact, exact_scope)
            return [copy.deepcopy(rows[chunk_id]) for chunk_id in chunk_ids]

        with patch(
            "app.services.document_retrieval_gateway.open_canonical_children",
            side_effect=_open,
        ) as opened:
            hydrated = service._load_rows_by_chunk_ids(
                object(),
                resolved=_scope(),
                exact=exact,
                chunk_ids=chunk_ids,
                fetch_fn=None,
            )

        self.assertEqual(set(chunk_ids), set(hydrated))
        self.assertEqual([8, 4], [len(call.kwargs["chunk_ids"]) for call in opened.call_args_list])

    def test_old_version_permission_revocation_and_cross_session_ref_fail(self) -> None:
        row = _row()
        found = service.find_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            keyword="不建议停药",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(row)],
        )
        ref = found["matches"][0]["open_ref"]
        cases = [
            lambda *_args: _scope(parse="parse-old"),
            lambda *_args: _scope(denied=("doc-1",)),
            lambda _conn, auth, _req: _scope(session_id=auth.session_id),
        ]
        auths = [self.auth, self.auth, SimpleNamespace(session_id="session-2")]
        for resolver, auth in zip(cases, auths):
            with self.subTest(auth=auth.session_id):
                with self.assertRaises(service.DocumentSourceReadingError):
                    service.open_bound_units(
                        object(),
                        context=_context(),
                        authorization_context=auth,
                        descriptors=found["matches"],
                        selected_open_refs=[ref],
                        budget=service.ReadingBudget(),
                        resolve_fn=resolver,
                        fetch_fn=lambda *_args: [copy.deepcopy(row)],
                    )

    def test_content_tamper_and_complete_unit_budget_fail_closed(self) -> None:
        row = _row()
        found = service.find_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            keyword="不建议停药",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(row)],
        )
        tampered = copy.deepcopy(row)
        tampered["evidence_text"] = "建议停药"
        with self.assertRaises(service.DocumentSourceReadingError):
            service.open_bound_units(
                object(),
                context=_context(),
                authorization_context=self.auth,
                descriptors=found["matches"],
                selected_open_refs=[found["matches"][0]["open_ref"]],
                budget=service.ReadingBudget(),
                resolve_fn=_resolver,
                fetch_fn=lambda *_args: [tampered],
            )

        huge = _row(text="A" * (service.MAX_OPEN_BYTES + 1))
        huge_found = service.find_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            keyword="A",
            budget=service.ReadingBudget(),
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(huge)],
        )
        with self.assertRaisesRegex(
            service.DocumentSourceReadingError,
            "open_complete_unit_budget_exhausted",
        ):
            service.open_bound_units(
                object(),
                context=_context(),
                authorization_context=self.auth,
                descriptors=huge_found["matches"],
                selected_open_refs=[huge_found["matches"][0]["open_ref"]],
                budget=service.ReadingBudget(),
                resolve_fn=_resolver,
                fetch_fn=lambda *_args: [copy.deepcopy(huge)],
            )

    def test_commit_revalidation_detects_missing_or_changed_unit(self) -> None:
        row = _row()
        excerpt = {
            "unit_ref": "unit-1",
            "chunk_id": row["kb_chunk_id"],
            "source_unit_id": row["source_unit_id"],
            "page_no": row["page_no"],
            "locator": row["paragraph_id"],
            "text": row["evidence_text"],
            "content_hash": row["evidence_text_hash"],
        }
        service.revalidate_publication_excerpts(
            object(),
            context=_context(),
            authorization_context=self.auth,
            excerpts=[excerpt],
            resolve_fn=_resolver,
            fetch_fn=lambda *_args: [copy.deepcopy(row)],
        )
        with self.assertRaises(service.DocumentSourceReadingError):
            service.revalidate_publication_excerpts(
                object(),
                context=_context(),
                authorization_context=self.auth,
                excerpts=[excerpt],
                resolve_fn=_resolver,
                fetch_fn=lambda *_args: [],
            )


class BoundedBrowseFixedEvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.auth = SimpleNamespace(session_id="session-1")
        self.binding = service.authorization_run_binding_id(self.auth)

    def _start(self, *, resolver=_resolver) -> dict:
        return service.issue_browse_start(
            object(),
            context=_context(),
            authorization_context=self.auth,
            authorization_binding_id=self.binding,
            resolve_fn=resolver,
        )

    def test_browse_follows_projection_order_and_continues_without_truncating_units(self) -> None:
        rows = [
            _row(
                chunk_id=f"chunk-{index}",
                text=f"第 {index} 个完整段落。",
                page_no=1,
                chunk_order=index,
            )
            for index in range(10)
        ]

        def fetch(_conn, _resolved, _exact, after, limit):
            self.assertEqual(service.MAX_BROWSE_UNITS + 1, limit)
            return [copy.deepcopy(row) for row in rows if row["chunk_order"] > after][:limit]

        budget = service.ReadingBudget(max_actions=7)
        start = self._start()
        first = service.browse_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            cursor_descriptors=[start],
            selected_cursor_ref=start["cursor_ref"],
            authorization_binding_id=self.binding,
            budget=budget,
            resolve_fn=_resolver,
            fetch_fn=fetch,
        )
        self.assertEqual(8, first["returned_unit_count"])
        self.assertTrue(first["has_more"])
        self.assertEqual([f"chunk-{index}" for index in range(8)], [item["chunk_id"] for item in first["complete_units"]])
        second = service.browse_bound_units(
            object(),
            context=_context(),
            authorization_context=self.auth,
            cursor_descriptors=[first["next_cursor"]],
            selected_cursor_ref=first["next_cursor"]["cursor_ref"],
            authorization_binding_id=self.binding,
            budget=budget,
            resolve_fn=_resolver,
            fetch_fn=fetch,
        )
        self.assertEqual(["chunk-8", "chunk-9"], [item["chunk_id"] for item in second["complete_units"]])
        self.assertFalse(second["has_more"])
        self.assertIsNone(second["next_cursor"])

    def test_cursor_binds_session_version_and_opaque_position(self) -> None:
        start = self._start()
        attacks = [
            (SimpleNamespace(session_id="session-2"), self.binding, _resolver),
            (self.auth, self.binding, lambda *_args: _scope(parse="parse-old")),
        ]
        for auth, binding, resolver in attacks:
            with self.subTest(auth=auth.session_id):
                with self.assertRaises(service.DocumentSourceReadingError):
                    service.browse_bound_units(
                        object(),
                        context=_context(),
                        authorization_context=auth,
                        cursor_descriptors=[start],
                        selected_cursor_ref=start["cursor_ref"],
                        authorization_binding_id=binding,
                        budget=service.ReadingBudget(max_actions=7),
                        resolve_fn=resolver,
                        fetch_fn=lambda *_args: [],
                    )
        tampered = copy.deepcopy(start)
        tampered["_host_identity"]["after_chunk_order"] = 5
        with self.assertRaisesRegex(service.DocumentSourceReadingError, "browse_cursor_identity_invalid"):
            service.browse_bound_units(
                object(), context=_context(), authorization_context=self.auth,
                cursor_descriptors=[tampered], selected_cursor_ref=start["cursor_ref"],
                authorization_binding_id=self.binding,
                budget=service.ReadingBudget(max_actions=7), resolve_fn=_resolver,
                fetch_fn=lambda *_args: [],
            )

    def test_agent_cursor_cannot_cross_run_or_attempt(self) -> None:
        original = SimpleNamespace(
            kind="agent_run",
            persisted_run_id="run-1",
            attempt_id="attempt-1",
            invocation_id="invoke-1",
            session_id="session-1",
        )
        original_binding = service.authorization_run_binding_id(original)
        start = service.issue_browse_start(
            object(),
            context=_context(),
            authorization_context=original,
            authorization_binding_id=original_binding,
            resolve_fn=_resolver,
        )
        for changed in (
            SimpleNamespace(
                kind="agent_run",
                persisted_run_id="run-2",
                attempt_id="attempt-1",
                invocation_id="invoke-2",
                session_id="session-1",
            ),
            SimpleNamespace(
                kind="agent_run",
                persisted_run_id="run-1",
                attempt_id="attempt-2",
                invocation_id="invoke-2",
                session_id="session-1",
            ),
        ):
            with self.subTest(run=changed.persisted_run_id, attempt=changed.attempt_id):
                with self.assertRaisesRegex(
                    service.DocumentSourceReadingError,
                    "browse_cursor_authorization_invalid",
                ):
                    service.browse_bound_units(
                        object(),
                        context=_context(),
                        authorization_context=changed,
                        cursor_descriptors=[start],
                        selected_cursor_ref=start["cursor_ref"],
                        authorization_binding_id=service.authorization_run_binding_id(changed),
                        budget=service.ReadingBudget(max_actions=7),
                        resolve_fn=_resolver,
                        fetch_fn=lambda *_args: [],
                    )

    def test_unknown_or_oversized_unit_is_reported_without_partial_evidence(self) -> None:
        start = self._start()
        for row, expected_status in (
            (_row(source_unit_type="table_row", chunk_order=0), "unsupported_unit"),
            (_row(text="A" * (service.MAX_BROWSE_BYTES + 1), chunk_order=0), "oversized_unit"),
        ):
            with self.subTest(status=expected_status):
                result = service.browse_bound_units(
                    object(), context=_context(), authorization_context=self.auth,
                    cursor_descriptors=[start], selected_cursor_ref=start["cursor_ref"],
                    authorization_binding_id=self.binding,
                    budget=service.ReadingBudget(max_actions=7), resolve_fn=_resolver,
                    fetch_fn=lambda *_args, row=row: [copy.deepcopy(row)],
                )
                self.assertEqual(expected_status, result["status"])
                self.assertEqual([], result["complete_units"])
                self.assertIsNone(result["next_cursor"])

    def test_non_monotonic_projection_order_fails_closed(self) -> None:
        start = self._start()
        rows = [
            _row(chunk_id="chunk-2", chunk_order=2),
            _row(chunk_id="chunk-1", chunk_order=1),
        ]
        with self.assertRaisesRegex(service.DocumentSourceReadingError, "browse_projection_order_invalid"):
            service.browse_bound_units(
                object(), context=_context(), authorization_context=self.auth,
                cursor_descriptors=[start], selected_cursor_ref=start["cursor_ref"],
                authorization_binding_id=self.binding,
                budget=service.ReadingBudget(max_actions=7), resolve_fn=_resolver,
                fetch_fn=lambda *_args: copy.deepcopy(rows),
            )


if __name__ == "__main__":
    unittest.main()
