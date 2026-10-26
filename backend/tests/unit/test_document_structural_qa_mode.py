from __future__ import annotations

import copy
import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.document_grounded_chat_service import (
    V2_ANSWER_MAX_BYTES,
    _attach_structural_shadow_audit,
    _finalize_public_structural_answer,
    _project_public_structural_answer,
    _structural_source_identity_hash,
    _validate_structural_answer_for_admission,
    _v2_answer_byte_size,
    build_document_grounded_answer,
    build_multi_document_grounded_answer,
)
from app.services.document_structure_contract import CELL_SOURCE_VALUE, TABLE_MATRIX_SAFE
from app.services.document_structural_qa_adapter import (
    _flow_root_source,
    _flow_source,
    _receipt_record,
    _table_source,
)
from app.services.document_structural_receipt_service import (
    issue_structural_lookup_receipt,
    issue_structural_receipt,
    structural_result,
)

from backend.tests.unit.test_document_grounded_chat_service import (
    _TEST_ACTOR_USER_ID,
    _TEST_SESSION_ID,
    _preview_test_candidate,
    _trusted_chat_conn,
)


def _scope(
    *,
    doc_id: str = "doc-1",
    parse_run_id: str = "parse-1",
    suffix: str = "1",
) -> dict[str, str]:
    return {
        "source_document_id": doc_id,
        "parse_run_id": parse_run_id,
        "document_ir_hash": f"sha256:ir-{suffix}",
        "structure_annotation_id": f"annotation-{suffix}",
        "annotation_hash": f"sha256:annotation-{suffix}",
        "projection_id": f"projection-{suffix}",
    }


def _active(ir: dict[str, object], scope: dict[str, str] | None = None) -> dict[str, object]:
    return {
        "document_ir": ir,
        "structure_annotation": {},
        "retrieval_projection": {"chunks": []},
        "exact_document_scope": dict(scope or _scope()),
    }


def _table_artifact(
    rows: list[str],
    column: str,
    *,
    doc_id: str = "doc-1",
    parse_run_id: str = "parse-1",
    suffix: str = "1",
) -> tuple[dict[str, object], dict[str, object]]:
    slots: list[dict[str, object]] = [
        {"slot_id": "axis", "origin_cell_id": "axis", "row_index": 1, "column_index": 1, "slot_kind": "origin", "cell_value_state": CELL_SOURCE_VALUE, "text": "对象"},
        {"slot_id": "column", "origin_cell_id": "column", "row_index": 1, "column_index": 2, "slot_kind": "origin", "cell_value_state": CELL_SOURCE_VALUE, "text": column},
    ]
    for index, row in enumerate(rows, start=2):
        slots.extend([
            {"slot_id": f"row-{index}", "origin_cell_id": f"row-{index}", "row_index": index, "column_index": 1, "slot_kind": "origin", "cell_value_state": CELL_SOURCE_VALUE, "text": row},
            {"slot_id": f"value-{index}", "origin_cell_id": f"value-{index}", "row_index": index, "column_index": 2, "slot_kind": "origin", "cell_value_state": CELL_SOURCE_VALUE, "text": "值" if len(rows) == 1 else "有"},
        ])
    table = {
        "table_id": f"table-{suffix}",
        "matrix_status": TABLE_MATRIX_SAFE,
        "slot_map_hash": "sha256:slot-map",
        "header_rows_json": [1],
        "caption": ["测试表"],
        "footnote": [],
        "page_no": 1,
        "slot_map": slots,
    }
    ir = {
        "source_id": doc_id,
        "parse_run_id": parse_run_id,
        "ir_hash": f"sha256:ir-{suffix}",
        "tables": [table],
        "figures": [],
        "figure_nodes": [],
        "figure_edges": [],
    }
    return ir, table


def _table_lookup(
    row: str,
    column: str,
    *,
    unit_id: str = "table-unit",
    doc_id: str = "doc-1",
    parse_run_id: str = "parse-1",
    suffix: str = "1",
) -> dict[str, object]:
    del unit_id
    scope = _scope(doc_id=doc_id, parse_run_id=parse_run_id, suffix=suffix)
    ir, table = _table_artifact(
        [row],
        column,
        doc_id=doc_id,
        parse_run_id=parse_run_id,
        suffix=suffix,
    )
    source = _table_source(
        ir=ir,
        table=table,
        row_label=row,
        column_label=column,
        slot=table["slot_map"][3],
        claim_kind="table_value",
    )
    record = _receipt_record(source, scope)
    unit_id = str(record["unit_id"])
    receipt = issue_structural_lookup_receipt(
        kind="table",
        exact_document_scope=scope,
        anchor_identity={"table_ids": [f"table-{suffix}"], "figure_ids": []},
        predicate={"operation": "exact_structural_lookup"},
        returned_unit_ids=[unit_id],
        unit_hashes={unit_id: str(record["evidence_text_hash"])},
    )
    result = structural_result(receipt=receipt, records=[record])
    return {
        "contract_version": "document_structure_answer/v1",
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": f"测试表：{row} × {column} = 值。",
        "answer_markdown": f"测试表：{row} × {column} = 值。",
        "retrieval_path": "table_deterministic_adapter",
        "raw_block_matches": [record],
        "structural_result": result,
        "structural_receipt": receipt,
        "_test_active": _active(ir, scope),
    }


def _table_exhaustive() -> dict[str, object]:
    rows = [f"项目{index}" for index in (1, 2, 3)]
    ir, table = _table_artifact(rows, "状态列")
    records = []
    for index, row in enumerate(rows, start=2):
        source = _table_source(
            ir=ir,
            table=table,
            row_label=row,
            column_label="状态列",
            slot=table["slot_map"][2 + (index - 2) * 2 + 1],
            claim_kind="table_comparison",
        )
        records.append(_receipt_record(source, _scope()))
    ids = [str(item["unit_id"]) for item in records]
    receipt = issue_structural_receipt(
        kind="table",
        exact_document_scope=_scope(),
        anchor_identity={"table_ids": ["table-1"], "figure_ids": []},
        predicate={"operation": "table_column_scan"},
        expected_unit_ids=ids,
        returned_unit_ids=ids,
        unit_hashes={str(item["unit_id"]): str(item["evidence_text_hash"]) for item in records},
        traversal_ledger=[{"unit_id": unit_id, "state": "returned"} for unit_id in ids],
    )
    result = structural_result(receipt=receipt, records=records)
    return {
        "contract_version": "document_structure_answer/v1",
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": "测试表状态列的全部项目：项目1、项目2、项目3。",
        "answer_markdown": "测试表状态列的全部项目：项目1、项目2、项目3。",
        "retrieval_path": "table_deterministic_adapter",
        "raw_block_matches": records,
        "structural_result": result,
        "structural_receipt": receipt,
        "_test_active": _active(ir),
    }


def _flow_root() -> dict[str, object]:
    figure = {"figure_id": "figure-1", "graph_hash": "sha256:graph", "caption": ["测试流程"], "page_no": 1}
    root = {"figure_id": "figure-1", "node_id": "root", "text": "步骤甲"}
    target = {"figure_id": "figure-1", "node_id": "next", "text": "步骤乙"}
    edge = {"figure_id": "figure-1", "edge_id": "edge-1", "from_node_id": "root", "to_node_id": "next", "condition_label": ""}
    ir = {
        "source_id": "doc-1",
        "parse_run_id": "parse-1",
        "ir_hash": "sha256:ir-1",
        "tables": [],
        "figures": [figure],
        "figure_nodes": [root, target],
        "figure_edges": [edge],
    }
    source = _flow_root_source(ir=ir, figure=figure, root=root)
    record = _receipt_record(source, _scope())
    unit_id = str(record["unit_id"])
    receipt = issue_structural_lookup_receipt(
        kind="flow",
        exact_document_scope=_scope(),
        anchor_identity={"table_ids": [], "figure_ids": ["figure-1"]},
        predicate={"operation": "exact_structural_lookup"},
        returned_unit_ids=[unit_id],
        unit_hashes={unit_id: str(record["evidence_text_hash"])},
    )
    result = structural_result(receipt=receipt, records=[record])
    return {
        "contract_version": "document_structure_answer/v1",
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": "流程图的起始步骤：步骤甲。",
        "answer_markdown": "流程图的起始步骤：步骤甲。",
        "retrieval_path": "flow_deterministic_adapter",
        "raw_block_matches": [record],
        "structural_result": result,
        "structural_receipt": receipt,
        "_test_active": _active(ir),
    }


def _flow_edge() -> dict[str, object]:
    figure = {"figure_id": "figure-1", "graph_hash": "sha256:graph", "caption": ["测试流程"], "page_no": 1}
    root = {"figure_id": "figure-1", "node_id": "root", "text": "步骤甲"}
    target = {"figure_id": "figure-1", "node_id": "next", "text": "步骤乙"}
    edge = {"figure_id": "figure-1", "edge_id": "edge-1", "from_node_id": "root", "to_node_id": "next", "condition_label": "满足条件"}
    ir = {
        "source_id": "doc-1",
        "parse_run_id": "parse-1",
        "ir_hash": "sha256:ir-1",
        "tables": [],
        "figures": [figure],
        "figure_nodes": [root, target],
        "figure_edges": [edge],
    }
    source = _flow_source(
        ir=ir,
        figure=figure,
        edge=edge,
        nodes={"root": root, "next": target},
    )
    record = _receipt_record(source, _scope())
    unit_id = str(record["unit_id"])
    receipt = issue_structural_receipt(
        kind="flow",
        exact_document_scope=_scope(),
        anchor_identity={"table_ids": [], "figure_ids": ["figure-1"]},
        predicate={"operation": "accepted_graph_outgoing_edges"},
        expected_unit_ids=[unit_id],
        returned_unit_ids=[unit_id],
        unit_hashes={unit_id: str(record["evidence_text_hash"])},
    )
    result = structural_result(receipt=receipt, records=[record])
    return {
        "contract_version": "document_structure_answer/v1",
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": "步骤甲的下一步是步骤乙。",
        "answer_markdown": "步骤甲的下一步是步骤乙。",
        "retrieval_path": "flow_deterministic_adapter",
        "raw_block_matches": [record],
        "structural_result": result,
        "structural_receipt": receipt,
        "_test_active": _active(ir),
    }


def _flow_chain(
    edge_ids: list[str],
    *,
    operation: str,
    duplicate_root_text: bool = False,
) -> dict[str, object]:
    figure = {
        "figure_id": "figure-1",
        "graph_hash": "sha256:graph",
        "caption": ["测试流程"],
        "page_no": 1,
    }
    nodes = [
        {"figure_id": "figure-1", "node_id": "root", "text": "步骤甲"},
        {"figure_id": "figure-1", "node_id": "middle", "text": "步骤乙"},
        {"figure_id": "figure-1", "node_id": "end", "text": "步骤丙"},
        {
            "figure_id": "figure-1",
            "node_id": "other",
            "text": "步骤甲" if duplicate_root_text else "步骤丁",
        },
    ]
    edges = [
        {
            "figure_id": "figure-1",
            "edge_id": "edge-1",
            "from_node_id": "root",
            "to_node_id": "middle",
            "condition_label": "",
        },
        {
            "figure_id": "figure-1",
            "edge_id": "edge-2",
            "from_node_id": "middle",
            "to_node_id": "end",
            "condition_label": "",
        },
        {
            "figure_id": "figure-1",
            "edge_id": "edge-3",
            "from_node_id": "other",
            "to_node_id": "end",
            "condition_label": "",
        },
    ]
    ir = {
        "source_id": "doc-1",
        "parse_run_id": "parse-1",
        "ir_hash": "sha256:ir-1",
        "tables": [],
        "figures": [figure],
        "figure_nodes": nodes,
        "figure_edges": edges,
    }
    nodes_by_id = {str(node["node_id"]): node for node in nodes}
    edges_by_id = {str(edge["edge_id"]): edge for edge in edges}
    records = [
        _receipt_record(
            _flow_source(
                ir=ir,
                figure=figure,
                edge=edges_by_id[edge_id],
                nodes=nodes_by_id,
            ),
            _scope(),
        )
        for edge_id in edge_ids
    ]
    unit_ids = [str(record["unit_id"]) for record in records]
    receipt = issue_structural_receipt(
        kind="flow",
        exact_document_scope=_scope(),
        anchor_identity={"table_ids": [], "figure_ids": ["figure-1"]},
        predicate={"operation": operation},
        expected_unit_ids=unit_ids,
        returned_unit_ids=unit_ids,
        unit_hashes={
            str(record["unit_id"]): str(record["evidence_text_hash"])
            for record in records
        },
        traversal_ledger=[
            {"unit_id": unit_id, "state": "returned"}
            for unit_id in unit_ids
        ],
    )
    return {
        "contract_version": "document_structure_answer/v1",
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": "已核验流程关系。",
        "answer_markdown": "已核验流程关系。",
        "retrieval_path": "flow_deterministic_adapter",
        "raw_block_matches": records,
        "structural_result": structural_result(receipt=receipt, records=records),
        "structural_receipt": receipt,
        "_test_active": _active(ir),
    }


def _prose_none() -> dict[str, object]:
    return {
        "answer_status": "not_found_in_document",
        "answerability": "none",
        "answer_text": "",
        "selected_candidates": [],
        "retrieval_mode": "lexical_only",
        "reranker_applied": False,
        "retrieval_meta": {
            "retrieved_candidate_count": 8,
            "visible_candidate_count": 8,
            "support_reason_codes": ["model_returned_no_support"],
        },
    }


def _settings(
    *,
    preview: bool = False,
    prose_response_mode: str = "legacy",
) -> SimpleNamespace:
    return SimpleNamespace(
        document_rag_related_evidence_preview_enabled=preview,
        document_rag_related_evidence_preview_max_items=3,
        document_rag_related_evidence_preview_max_chars=600,
        document_rag_prose_response_mode=prose_response_mode,
    )


class StructuralQaModeTests(unittest.TestCase):
    _PUBLIC_STRUCTURAL_TOP_LEVEL = {
        "contract_version",
        "answer_status",
        "answerability",
        "answer_text",
        "answer_markdown",
        "evidence_tier",
        "clarifying_question",
        "missing_information",
        "absence_proven",
        "answer_interpretation",
        "limitations",
        "safe_actions",
        "retrieval_path",
        "retrieval_mode",
        "reranker_applied",
        "routing_trace",
        "knowledge_citations",
        "raw_block_matches",
    }
    _FORBIDDEN_PUBLIC_KEYS = {
        "structural_result",
        "structural_receipt",
        "structural_answer",
        "_structural_execution",
        "structural_binding",
        "complete",
        "records",
        "receipt",
        "anchor_identity",
        "predicate",
        "traversal_ledger",
        "unit_hashes",
        "exact_document_scope",
        "expected",
        "returned",
        "empty_observed",
        "unknown_unparsed",
        "partial",
        "missing",
        "source_document_id",
        "parse_run_id",
        "projection_id",
        "document_ir_hash",
        "structure_annotation_id",
        "annotation_hash",
        "table_id",
        "slot_id",
        "origin_cell_id",
        "slot_map_hash",
        "figure_id",
        "graph_hash",
        "edge_id",
        "from_node_id",
        "to_node_id",
        "root_node_id",
        "unit_id",
        "chunk_id",
        "evidence_text",
        "quote_text",
        "matched_excerpt",
        "source_text",
        "raw_text_hash",
        "evidence_text_hash",
        "locator",
        "paragraph_id",
        "row_label",
        "column_label",
        "caption",
        "condition_label",
    }

    def _assert_public_structural_answer(
        self,
        answer: dict[str, object],
        *,
        internal_texts: tuple[str, ...],
    ) -> None:
        self.assertEqual("direct", answer["answerability"])
        self.assertLessEqual(set(answer), self._PUBLIC_STRUCTURAL_TOP_LEVEL)

        def walk(value: object) -> None:
            if isinstance(value, dict):
                self.assertFalse(
                    self._FORBIDDEN_PUBLIC_KEYS.intersection(value),
                    self._FORBIDDEN_PUBLIC_KEYS.intersection(value),
                )
                for nested in value.values():
                    walk(nested)
            elif isinstance(value, list):
                for nested in value:
                    walk(nested)

        walk(answer)
        scrubbed = copy.deepcopy(answer)
        scrubbed.pop("answer_text", None)
        scrubbed.pop("answer_markdown", None)
        encoded = json.dumps(
            scrubbed,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        for text in internal_texts:
            self.assertNotIn(text, encoded)
        for source in answer.get("raw_block_matches") or []:
            self.assertLessEqual(
                set(source),
                {
                    "source_key",
                    "source_kind",
                    "trust_label",
                    "document_id",
                    "file_id",
                    "page_no",
                    "source_identity_hash",
                    "structural_binding_hash",
                },
            )
            self.assertRegex(str(source["source_key"]), r"^structure_[0-9a-f]{32}$")
            self.assertRegex(
                str(source["source_identity_hash"]),
                r"^sha256:[0-9a-f]{64}$",
            )
            self.assertRegex(
                str(source["structural_binding_hash"]),
                r"^sha256:[0-9a-f]{64}$",
            )

    def _admit(self, question: str, proposed: dict[str, object]) -> dict[str, object]:
        runtime_proposed = copy.deepcopy(proposed)
        active = runtime_proposed.pop("_test_active", None)
        with patch(
            "app.services.document_structural_qa_adapter._load_active_structural_artifacts",
            return_value=(active, None),
        ), patch(
            "app.services.document_structural_qa_adapter._latest_graph_reviews",
            return_value={"figure-1": {"decision": "accepted", "graph_hash": "sha256:graph"}},
        ), patch(
            "app.services.document_structural_qa_adapter._graph_matches_accepted_review",
            return_value=True,
        ):
            return _validate_structural_answer_for_admission(
                _trusted_chat_conn(),
                question=question,
                answer=runtime_proposed,
                document_contexts=[{"source_document_id": "doc-1", "parse_run_id": "parse-1"}],
            )

    def _build(
        self,
        *,
        mode: str,
        question: str,
        proposed: dict[str, object],
        rag_result: dict[str, object] | None = None,
        rag_side_effect: object | None = None,
        preview: bool = False,
        prose_response_mode: str = "legacy",
    ) -> tuple[dict[str, object], object]:
        runtime_proposed = copy.deepcopy(proposed)
        active = runtime_proposed.pop("_test_active", None)
        with patch(
            "app.services.document_grounded_chat_service._require_direct_document_access"
        ), patch(
            "app.services.document_grounded_chat_service._structural_qa_mode",
            return_value=mode,
        ), patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_settings(
                preview=preview,
                prose_response_mode=prose_response_mode,
            ),
        ), patch(
            "app.services.document_grounded_chat_service.is_flow_visual_question",
            return_value=False,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=runtime_proposed,
        ) as resolver, patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=None,
        ), patch(
            "app.services.document_structural_qa_adapter._load_active_structural_artifacts",
            return_value=(active, None),
        ), patch(
            "app.services.document_structural_qa_adapter._latest_graph_reviews",
            return_value={"figure-1": {"decision": "accepted", "graph_hash": "sha256:graph"}},
        ), patch(
            "app.services.document_structural_qa_adapter._graph_matches_accepted_review",
            return_value=True,
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value=None if rag_side_effect is not None else (rag_result or _prose_none()),
            side_effect=rag_side_effect,
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {
                    "source_document_id": "doc-1",
                    "parse_run_id": "parse-1",
                    "document_id": "public-doc-1",
                    "source_file_id": "public-file-1",
                },
                question,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        return answer, resolver

    def _build_multi(
        self,
        *,
        mode: str,
        question: str,
        proposals: dict[str, dict[str, object] | None],
        rag_result: dict[str, object] | None = None,
        documents: list[object] | None = None,
        access_side_effect: object | None = None,
    ) -> tuple[dict[str, object], object, object]:
        runtime_proposals: dict[str, dict[str, object] | None] = {}
        active_by_doc: dict[str, dict[str, object]] = {}
        for doc_id, proposed in proposals.items():
            if proposed is None:
                runtime_proposals[doc_id] = None
                continue
            runtime = copy.deepcopy(proposed)
            active = runtime.pop("_test_active", None)
            runtime_proposals[doc_id] = runtime
            if active is not None:
                active_by_doc[doc_id] = active

        selected_documents = documents or [
            {
                "source_document_id": doc_id,
                "parse_run_id": f"parse-{index}",
                "document_id": f"public-doc-{index}",
                "source_file_id": f"public-file-{index}",
                "document_title": f"文档{index}",
            }
            for index, doc_id in enumerate(proposals, start=1)
        ]

        def resolve(_conn: object, document: dict[str, object], _question: str) -> dict[str, object] | None:
            return runtime_proposals[str(document.get("source_document_id") or "")]

        def active(_conn: object, document: dict[str, object]) -> tuple[dict[str, object] | None, None]:
            return active_by_doc.get(str(document.get("source_document_id") or "")), None

        with patch(
            "app.services.document_grounded_chat_service._require_direct_document_access",
            side_effect=access_side_effect,
        ) as access, patch(
            "app.services.document_grounded_chat_service._structural_qa_mode",
            return_value=mode,
        ), patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_settings(),
        ), patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            side_effect=resolve,
        ) as resolver, patch(
            "app.services.document_structural_qa_adapter._load_active_structural_artifacts",
            side_effect=active,
        ), patch(
            "app.services.document_structural_qa_adapter._latest_graph_reviews",
            return_value={},
        ), patch(
            "app.services.document_grounded_chat_service.resolve_canonical_source_scope",
            side_effect=lambda _conn, run_ids: ([], list(run_ids)),
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value=rag_result or _prose_none(),
        ) as rag:
            self._last_multi_access = access
            self._last_multi_resolver = resolver
            self._last_multi_rag = rag
            answer = build_multi_document_grounded_answer(
                _trusted_chat_conn(),
                {
                    "context_type": "distilled_document_set_qa",
                    "documents": selected_documents,
                },
                question,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        return answer, resolver, rag

    def test_off_never_calls_resolver_and_records_disabled_trace(self) -> None:
        answer, resolver = self._build(
            mode="off",
            question="表格中对象甲行的维度乙列是什么？",
            proposed=_table_lookup("对象甲", "维度乙"),
        )
        resolver.assert_not_called()
        self.assertEqual("none", answer["answerability"])
        self.assertEqual("disabled", answer["routing_trace"]["structural_disposition"])
        self.assertEqual("structural_qa_disabled", answer["routing_trace"]["structural_reason"])
        self.assertNotIn("structural_shadow_audit", answer)

    def test_shadow_never_publishes_proposed_direct_or_citation(self) -> None:
        proposed = _table_lookup("发热", "流感")
        answer, resolver = self._build(
            mode="shadow",
            question="儿童出现发热后应该使用哪种抗流感病毒药物和剂量？",
            proposed=proposed,
        )
        resolver.assert_called_once()
        self.assertEqual("none", answer["answerability"])
        self.assertEqual([], answer.get("raw_block_matches"))
        self.assertEqual("prose_rag", answer["routing_trace"]["final_route"])
        audit = answer["structural_shadow_audit"]
        self.assertEqual("direct", audit["proposed_answerability"])
        self.assertEqual("rejected", audit["disposition"])
        self.assertEqual("implicit_structural_direct_not_terminal", audit["reason"])
        self.assertTrue(audit["source_identity_hashes"])
        self.assertNotIn("发热", repr(audit))
        self.assertNotIn("流感", repr(audit))

    def test_active_exact_d2_regression_discards_wrong_cell(self) -> None:
        answer, resolver = self._build(
            mode="active",
            question="儿童出现发热后应该使用哪种抗流感病毒药物和剂量？",
            proposed=_table_lookup("发热", "流感"),
        )
        resolver.assert_called_once()
        self.assertEqual("none", answer["answerability"])
        self.assertEqual("rejected", answer["routing_trace"]["structural_disposition"])
        self.assertEqual("implicit_structural_direct_not_terminal", answer["routing_trace"]["structural_reason"])
        self.assertEqual("prose_rag", answer["routing_trace"]["final_route"])
        self.assertEqual([], answer.get("raw_block_matches"))
        self.assertNotIn("table-unit", repr(answer))

    def test_active_d2_stays_non_direct_in_evidence_only_mode(self) -> None:
        evidence_result = {
            **_prose_none(),
            "decision_status": "ok",
            "answer_status": "evidence_review_required",
            "answer_interpretation": "related_evidence_only",
            "limitations": [
                "generative_answer_disabled",
                "evidence_requires_user_review",
            ],
            "safe_actions": ["review_related_evidence"],
            "routing_trace": {
                "prose_response_mode": "evidence_only",
                "answerability_model_attempted": False,
                "answerability_call_count": 0,
                "structured_retry_count": 0,
            },
        }
        answer, resolver = self._build(
            mode="active",
            question="儿童出现发热后应该使用哪种抗流感病毒药物和剂量？",
            proposed=_table_lookup("发热", "流感"),
            rag_result=evidence_result,
            prose_response_mode="evidence_only",
        )

        resolver.assert_called_once()
        self.assertEqual(answer["answer_status"], "evidence_review_required")
        self.assertEqual(answer["answerability"], "none")
        self.assertEqual(answer["knowledge_citations"], [])
        self.assertEqual(answer["raw_block_matches"], [])
        self.assertNotIn("table-unit", repr(answer))

    def test_two_explicit_table_scalars_remain_terminal_in_active(self) -> None:
        cases = [
            ("请读取表格中对象甲行的维度乙列单元格。", "对象甲", "维度乙"),
            ("表内对象丙行和指标丁列的值是什么？", "对象丙", "指标丁"),
        ]
        for question, row, column in cases:
            with self.subTest(question=question):
                self.assertEqual(
                    ("terminal", "explicit_table_scalar_receipt_bound"),
                    (
                        self._admit(question, _table_lookup(row, column))["disposition"],
                        self._admit(question, _table_lookup(row, column))["reason"],
                    ),
                )

    def test_active_structural_direct_precedes_evidence_only_prose_mode(self) -> None:
        proposed = _table_lookup("对象甲", "维度乙")
        answer, resolver = self._build(
            mode="active",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposed=proposed,
            prose_response_mode="evidence_only",
            rag_side_effect=AssertionError(
                "active structural direct must not enter prose retrieval"
            ),
        )

        resolver.assert_called_once()
        self.assertEqual(answer["answer_status"], proposed["answer_status"])
        self.assertEqual(answer["answerability"], "direct")
        self.assertEqual(answer["answer_text"], proposed["answer_text"])
        self.assertNotEqual(answer["answer_status"], "evidence_review_required")

    def test_explicit_table_exhaustive_requires_closed_predicate_scope(self) -> None:
        answer = _table_exhaustive()
        self.assertEqual(
            ("terminal", "explicit_table_exhaustive_receipt_bound"),
            (
                self._admit("请列出表格中状态列的所有项目。", answer)["disposition"],
                self._admit("请列出表格中状态列的所有项目。", answer)["reason"],
            ),
        )
        broken = copy.deepcopy(answer)
        broken["structural_receipt"]["complete"] = False
        self.assertEqual(
            "rejected",
            self._admit("请列出表格中状态列的所有项目。", broken)["disposition"],
        )

    def test_explicit_flow_root_remains_terminal_in_active(self) -> None:
        self.assertEqual(
            ("terminal", "explicit_flow_root_receipt_bound"),
            (
                self._admit("这张流程图的第一步是什么？", _flow_root())["disposition"],
                self._admit("这张流程图的第一步是什么？", _flow_root())["reason"],
            ),
        )

    def test_flow_outgoing_and_unique_path_bind_exact_question_nodes(self) -> None:
        outgoing = self._admit(
            "流程图中步骤甲的下一步是什么？",
            _flow_chain(
                ["edge-1"],
                operation="accepted_graph_outgoing_edges",
            ),
        )
        self.assertEqual("admitted_terminal", outgoing["status"])
        self.assertEqual(
            "explicit_flow_exhaustive_receipt_bound",
            outgoing["reason"],
        )

        path = self._admit(
            "流程图中从步骤甲到步骤丙的路径是什么？",
            _flow_chain(
                ["edge-1", "edge-2"],
                operation="accepted_graph_unique_path",
            ),
        )
        self.assertEqual("admitted_terminal", path["status"])
        self.assertEqual(
            "explicit_flow_exhaustive_receipt_bound",
            path["reason"],
        )

    def test_active_table_and_flow_answers_use_safe_public_projection(self) -> None:
        cases = [
            (
                "table_scalar_one",
                "请读取表格中对象甲行的维度乙列单元格。",
                _table_lookup("对象甲", "维度乙"),
                ("测试表", "对象甲", "维度乙", "单元格：值"),
                1,
            ),
            (
                "table_scalar_two",
                "表内对象丙行和指标丁列的值是什么？",
                _table_lookup("对象丙", "指标丁"),
                ("测试表", "对象丙", "指标丁", "单元格：值"),
                1,
            ),
            (
                "table_exhaustive",
                "请列出表格中状态列的所有项目。",
                _table_exhaustive(),
                ("测试表", "状态列", "项目1", "项目2", "项目3"),
                3,
            ),
            (
                "flow_root",
                "这张流程图的第一步是什么？",
                _flow_root(),
                ("测试流程", "步骤甲", "步骤乙"),
                1,
            ),
            (
                "flow_outgoing",
                "流程图中步骤甲的下一步是什么？",
                _flow_chain(
                    ["edge-1"],
                    operation="accepted_graph_outgoing_edges",
                ),
                ("测试流程", "步骤甲", "步骤乙"),
                1,
            ),
            (
                "flow_unique_path",
                "流程图中从步骤甲到步骤丙的路径是什么？",
                _flow_chain(
                    ["edge-1", "edge-2"],
                    operation="accepted_graph_unique_path",
                ),
                ("测试流程", "步骤甲", "步骤乙", "步骤丙"),
                2,
            ),
        ]
        formal_fields = (
            "answer_status",
            "answerability",
            "answer_text",
            "answer_markdown",
            "retrieval_path",
        )
        for name, question, proposed, internal_texts, expected_sources in cases:
            with self.subTest(name=name):
                answer, resolver = self._build(
                    mode="active",
                    question=question,
                    proposed=proposed,
                )
                resolver.assert_called_once()
                for field in formal_fields:
                    self.assertEqual(proposed.get(field), answer.get(field))
                self.assertEqual(expected_sources, len(answer["raw_block_matches"]))
                self.assertEqual([], answer["knowledge_citations"])
                for source in answer["raw_block_matches"]:
                    self.assertEqual("public-doc-1", source.get("document_id"))
                    self.assertEqual("public-file-1", source.get("file_id"))
                    self.assertEqual(1, source.get("page_no"))
                self._assert_public_structural_answer(
                    answer,
                    internal_texts=internal_texts,
                )

    def test_public_source_hash_is_stable_distinct_and_canonical(self) -> None:
        table_admission = self._admit(
            "请读取表格中对象甲行的维度乙列单元格。",
            _table_lookup("对象甲", "维度乙"),
        )
        root_admission = self._admit(
            "这张流程图的第一步是什么？",
            _flow_root(),
        )
        edge_admission = self._admit(
            "流程图中步骤甲的下一步是什么？",
            _flow_chain(
                ["edge-1"],
                operation="accepted_graph_outgoing_edges",
            ),
        )
        validated_answers = [
            table_admission["answer"],
            root_admission["answer"],
            edge_admission["answer"],
        ]
        projected_hashes: list[str] = []
        for validated in validated_answers:
            self.assertIsInstance(validated, dict)
            context = {
                "source_document_id": "doc-1",
                "parse_run_id": "parse-1",
                "document_id": "public-doc-1",
                "source_file_id": "public-file-1",
            }
            first = _project_public_structural_answer(
                validated_answer=validated,
                document_contexts=[context],
            )
            second = _project_public_structural_answer(
                validated_answer=validated,
                document_contexts=[context],
            )
            self.assertEqual(first["raw_block_matches"], second["raw_block_matches"])
            source = first["raw_block_matches"][0]
            record = validated["structural_result"]["records"][0]
            self.assertEqual(
                record["structural_binding_hash"],
                source["structural_binding_hash"],
            )
            self.assertEqual(
                _structural_source_identity_hash(record),
                source["source_identity_hash"],
            )
            projected_hashes.append(str(source["source_identity_hash"]))
        self.assertEqual(3, len(set(projected_hashes)))

        without_public_owner = _project_public_structural_answer(
            validated_answer=validated_answers[0],
            document_contexts=[
                {
                    "source_document_id": "doc-1",
                    "parse_run_id": "parse-1",
                }
            ],
        )["raw_block_matches"][0]
        self.assertNotIn("document_id", without_public_owner)
        self.assertNotIn("file_id", without_public_owner)

        canonical_record = copy.deepcopy(
            validated_answers[0]["structural_result"]["records"][0]
        )
        original_hash = _structural_source_identity_hash(canonical_record)
        canonical_record["slot_id"] = "different-slot"
        self.assertNotEqual(
            original_hash,
            _structural_source_identity_hash(canonical_record),
        )

    def test_public_projection_drops_server_internals_and_bounds_sources(self) -> None:
        admission = self._admit(
            "请读取表格中对象甲行的维度乙列单元格。",
            _table_lookup("对象甲", "维度乙"),
        )
        validated = copy.deepcopy(admission["answer"])
        context = {
            "source_document_id": "doc-1",
            "parse_run_id": "parse-1",
            "document_id": "public-doc-1",
            "source_file_id": "public-file-1",
        }
        validated["structural_result"]["server_only_padding"] = (
            "内部结构原文" * 100_000
        )
        compact = _project_public_structural_answer(
            validated_answer=validated,
            document_contexts=[context],
        )
        self.assertNotIn("内部结构原文", json.dumps(compact, ensure_ascii=False))
        self.assertLess(_v2_answer_byte_size(compact), V2_ANSWER_MAX_BYTES)

        exact_input = copy.deepcopy(admission["answer"])
        exact_input["answer_text"] = ""
        small = _project_public_structural_answer(
            validated_answer=exact_input,
            document_contexts=[context],
        )
        exact_input["answer_text"] = "x" * (
            V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(small)
        )
        exact = _project_public_structural_answer(
            validated_answer=exact_input,
            document_contexts=[context],
        )
        self.assertEqual(V2_ANSWER_MAX_BYTES, _v2_answer_byte_size(exact))
        self.assertEqual(1, len(exact["raw_block_matches"]))
        self.assertEqual("direct", exact["answerability"])

        overflow_input = copy.deepcopy(exact_input)
        overflow_input["answer_text"] += "x"
        overflow = _project_public_structural_answer(
            validated_answer=overflow_input,
            document_contexts=[context],
        )
        self.assertEqual([], overflow["raw_block_matches"])
        self.assertEqual(overflow_input["answer_text"], overflow["answer_text"])
        self.assertEqual("direct", overflow["answerability"])
        self.assertLessEqual(_v2_answer_byte_size(overflow), V2_ANSWER_MAX_BYTES)

    def test_single_active_finalizer_enforces_trace_inclusive_boundary(self) -> None:
        question = "请读取表格中对象甲行的维度乙列单元格。"
        public_context = {
            "source_document_id": "doc-1",
            "parse_run_id": "parse-1",
            "document_id": "public-doc-1",
            "source_file_id": "public-file-1",
        }

        pre_trace_exact = _table_lookup("对象甲", "维度乙")
        pre_trace_exact["answer_text"] = ""
        admission = self._admit(question, pre_trace_exact)
        validated = copy.deepcopy(admission["answer"])
        projected = _project_public_structural_answer(
            validated_answer=validated,
            document_contexts=[public_context],
        )
        padding = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(projected)
        self.assertGreater(padding, 0)
        pre_trace_exact["answer_text"] = "x" * padding
        admission = self._admit(question, pre_trace_exact)
        projected = _project_public_structural_answer(
            validated_answer=admission["answer"],
            document_contexts=[public_context],
        )
        self.assertEqual(V2_ANSWER_MAX_BYTES, _v2_answer_byte_size(projected))

        bounded, _ = self._build(
            mode="active",
            question=question,
            proposed=pre_trace_exact,
        )
        self.assertLessEqual(_v2_answer_byte_size(bounded), V2_ANSWER_MAX_BYTES)
        self.assertEqual("direct", bounded["answerability"])
        self.assertEqual("answered", bounded["answer_status"])
        self.assertEqual(pre_trace_exact["answer_text"], bounded["answer_text"])
        self.assertEqual([], bounded["raw_block_matches"])
        self.assertEqual([], bounded["knowledge_citations"])
        self.assertNotEqual("evidence_validation_failed", bounded["answer_status"])

        final_exact = _table_lookup("对象甲", "维度乙")
        final_exact["answer_text"] = ""
        baseline, _ = self._build(
            mode="active",
            question=question,
            proposed=final_exact,
        )
        final_exact["answer_text"] = "x" * (
            V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(baseline)
        )
        exact, _ = self._build(
            mode="active",
            question=question,
            proposed=final_exact,
        )
        self.assertEqual(V2_ANSWER_MAX_BYTES, _v2_answer_byte_size(exact))
        self.assertEqual(1, len(exact["raw_block_matches"]))
        self.assertIn("routing_trace", exact)

        source_overflow = copy.deepcopy(final_exact)
        source_overflow["answer_text"] += "x"
        source_dropped, _ = self._build(
            mode="active",
            question=question,
            proposed=source_overflow,
        )
        self.assertLessEqual(
            _v2_answer_byte_size(source_dropped),
            V2_ANSWER_MAX_BYTES,
        )
        self.assertEqual(source_overflow["answer_text"], source_dropped["answer_text"])
        self.assertEqual([], source_dropped["raw_block_matches"])
        self.assertEqual([], source_dropped["knowledge_citations"])
        self.assertIn("routing_trace", source_dropped)
        self.assertEqual("direct", source_dropped["answerability"])
        self.assertEqual("answered", source_dropped["answer_status"])

    def test_structural_finalizer_drops_trace_then_fails_closed_for_body_overflow(self) -> None:
        admission = self._admit(
            "请读取表格中对象甲行的维度乙列单元格。",
            _table_lookup("对象甲", "维度乙"),
        )
        projected = _project_public_structural_answer(
            validated_answer=admission["answer"],
            document_contexts=[
                {
                    "source_document_id": "doc-1",
                    "parse_run_id": "parse-1",
                    "document_id": "public-doc-1",
                    "source_file_id": "public-file-1",
                }
            ],
        )
        original_text = projected["answer_text"]
        trace_dropped = _finalize_public_structural_answer(
            projected,
            routing_updates={"final_route": "x" * V2_ANSWER_MAX_BYTES},
        )
        self.assertEqual(original_text, trace_dropped["answer_text"])
        self.assertEqual("direct", trace_dropped["answerability"])
        self.assertEqual("answered", trace_dropped["answer_status"])
        self.assertEqual([], trace_dropped["raw_block_matches"])
        self.assertEqual([], trace_dropped["knowledge_citations"])
        self.assertNotIn("routing_trace", trace_dropped)
        self.assertLessEqual(
            _v2_answer_byte_size(trace_dropped),
            V2_ANSWER_MAX_BYTES,
        )

        oversized_body = copy.deepcopy(projected)
        oversized_body["answer_text"] = "x" * (V2_ANSWER_MAX_BYTES + 1)
        rejected = _finalize_public_structural_answer(
            oversized_body,
            routing_updates={"final_route": "structural"},
        )
        self.assertEqual(
            "structural_public_payload_too_large",
            rejected["answer_status"],
        )
        self.assertEqual("none", rejected["answerability"])
        self.assertEqual([], rejected["raw_block_matches"])
        self.assertNotIn("routing_trace", rejected)
        self.assertLessEqual(_v2_answer_byte_size(rejected), V2_ANSWER_MAX_BYTES)

    def test_multi_active_finalizer_enforces_trace_inclusive_boundary(self) -> None:
        question = "请读取表格中对象甲行的维度乙列单元格。"
        public_context = {
            "source_document_id": "doc-1",
            "parse_run_id": "parse-1",
            "document_id": "public-doc-1",
            "source_file_id": "public-file-1",
        }
        pre_trace_exact = _table_lookup("对象甲", "维度乙")
        pre_trace_exact["answer_text"] = ""
        admission = self._admit(question, pre_trace_exact)
        projected = _project_public_structural_answer(
            validated_answer=admission["answer"],
            document_contexts=[public_context],
        )
        pre_trace_exact["answer_text"] = "x" * (
            V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(projected)
        )
        bounded, resolver, rag = self._build_multi(
            mode="active",
            question=question,
            proposals={"doc-1": pre_trace_exact, "doc-2": None},
        )
        self.assertEqual(2, resolver.call_count)
        rag.assert_not_called()
        self.assertLessEqual(_v2_answer_byte_size(bounded), V2_ANSWER_MAX_BYTES)
        self.assertEqual("direct", bounded["answerability"])
        self.assertEqual("answered", bounded["answer_status"])
        self.assertEqual(pre_trace_exact["answer_text"], bounded["answer_text"])
        self.assertEqual([], bounded["raw_block_matches"])
        self.assertEqual([], bounded["knowledge_citations"])

        final_exact = _table_lookup("对象甲", "维度乙")
        final_exact["answer_text"] = ""
        baseline, _, _ = self._build_multi(
            mode="active",
            question=question,
            proposals={"doc-1": final_exact, "doc-2": None},
        )
        final_exact["answer_text"] = "x" * (
            V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(baseline)
        )
        exact, _, _ = self._build_multi(
            mode="active",
            question=question,
            proposals={"doc-1": final_exact, "doc-2": None},
        )
        self.assertEqual(V2_ANSWER_MAX_BYTES, _v2_answer_byte_size(exact))
        self.assertEqual(1, len(exact["raw_block_matches"]))
        self.assertIn("routing_trace", exact)

        source_overflow = copy.deepcopy(final_exact)
        source_overflow["answer_text"] += "x"
        source_dropped, _, _ = self._build_multi(
            mode="active",
            question=question,
            proposals={"doc-1": source_overflow, "doc-2": None},
        )
        self.assertLessEqual(
            _v2_answer_byte_size(source_dropped),
            V2_ANSWER_MAX_BYTES,
        )
        self.assertEqual(source_overflow["answer_text"], source_dropped["answer_text"])
        self.assertEqual([], source_dropped["raw_block_matches"])
        self.assertEqual([], source_dropped["knowledge_citations"])
        self.assertIn("routing_trace", source_dropped)
        self.assertEqual("direct", source_dropped["answerability"])
        self.assertEqual("answered", source_dropped["answer_status"])

    def test_wrong_but_valid_outgoing_edge_and_ambiguous_anchor_fail_closed(self) -> None:
        proposed = _flow_chain(
            ["edge-2"],
            operation="accepted_graph_outgoing_edges",
        )
        wrong_edge = self._admit("流程图中步骤甲的下一步是什么？", proposed)
        self.assertEqual("rejected", wrong_edge["status"])
        self.assertEqual("structural_flow_anchor_not_bound", wrong_edge["reason"])
        public, _ = self._build(
            mode="active",
            question="流程图中步骤甲的下一步是什么？",
            proposed=proposed,
        )
        self.assertNotEqual("direct", public["answerability"])
        self.assertEqual([], public.get("raw_block_matches"))
        self.assertEqual("prose_rag", public["routing_trace"]["final_route"])

        ambiguous = self._admit(
            "流程图中步骤甲的下一步是什么？",
            _flow_chain(
                ["edge-1"],
                operation="accepted_graph_outgoing_edges",
                duplicate_root_text=True,
            ),
        )
        self.assertEqual("rejected", ambiguous["status"])
        self.assertEqual("structural_flow_anchor_ambiguous", ambiguous["reason"])

    def test_unique_path_order_continuity_and_endpoint_mismatch_fail_closed(self) -> None:
        cases = [
            (
                "reversed",
                "流程图中从步骤甲到步骤丙的路径是什么？",
                ["edge-2", "edge-1"],
                "structural_flow_path_order_mismatch",
            ),
            (
                "disconnected",
                "流程图中从步骤甲到步骤丙的路径是什么？",
                ["edge-1", "edge-3"],
                "structural_flow_path_order_mismatch",
            ),
            (
                "wrong_start",
                "流程图中从步骤乙到步骤丙的路径是什么？",
                ["edge-1", "edge-2"],
                "structural_flow_path_start_mismatch",
            ),
            (
                "wrong_end",
                "流程图中从步骤甲到步骤乙的路径是什么？",
                ["edge-1", "edge-2"],
                "structural_flow_path_end_mismatch",
            ),
        ]
        for name, question, edge_ids, reason in cases:
            with self.subTest(name=name):
                admission = self._admit(
                    question,
                    _flow_chain(
                        edge_ids,
                        operation="accepted_graph_unique_path",
                    ),
                )
                self.assertEqual("rejected", admission["status"])
                self.assertEqual(reason, admission["reason"])

    def test_flow_root_rejects_conflicting_non_root_question_anchor(self) -> None:
        admission = self._admit(
            "流程图中步骤乙的第一步是什么？",
            _flow_root(),
        )
        self.assertEqual("rejected", admission["status"])
        self.assertEqual("structural_flow_anchor_not_bound", admission["reason"])

    def test_unreviewed_structural_limitation_never_becomes_direct(self) -> None:
        proposed = {
            "contract_version": "document_structure_answer/v1",
            "answer_status": "needs_clarification",
            "answerability": "needs_clarification",
            "retrieval_path": "flow_structural_fail_closed",
            "raw_block_matches": [],
        }
        answer, _ = self._build(
            mode="active",
            question="这张流程图的第一步是什么？",
            proposed=proposed,
        )
        self.assertEqual("needs_clarification", answer["answerability"])
        self.assertNotEqual("direct", answer["answerability"])
        self.assertEqual([], answer.get("raw_block_matches"))

    def test_missing_returned_record_is_rejected_by_validator_and_active_route(self) -> None:
        proposed = _table_exhaustive()
        proposed["structural_result"]["records"] = proposed["structural_result"]["records"][:2]
        admission = self._admit("请列出表格中状态列的所有项目。", proposed)
        self.assertEqual("rejected", admission["status"])
        self.assertEqual("structural_result_record_coverage_mismatch", admission["reason"])
        answer, _ = self._build(
            mode="active",
            question="请列出表格中状态列的所有项目。",
            proposed=proposed,
        )
        self.assertNotEqual("direct", answer["answerability"])
        self.assertEqual([], answer.get("raw_block_matches"))

    def test_tampered_table_and_flow_bindings_fail_closed(self) -> None:
        table = _table_lookup("真实对象", "真实维度")
        table["structural_result"]["records"][0]["structural_binding"]["row_label"] = "声明对象"
        table_admission = self._admit("请读取表格中声明对象行的真实维度列单元格。", table)
        self.assertEqual("rejected", table_admission["status"])
        self.assertEqual("structural_binding_replay_mismatch", table_admission["reason"])
        table_answer, _ = self._build(
            mode="active",
            question="请读取表格中声明对象行的真实维度列单元格。",
            proposed=table,
        )
        self.assertNotEqual("direct", table_answer["answerability"])
        self.assertEqual([], table_answer.get("raw_block_matches"))

        missing_hash = _table_lookup("真实对象", "真实维度")
        missing_hash["structural_result"]["records"][0].pop("structural_binding_hash")
        self.assertEqual(
            "structural_binding_replay_mismatch",
            self._admit("请读取表格中真实对象行的真实维度列单元格。", missing_hash)["reason"],
        )

        wrong_hash = _table_lookup("真实对象", "真实维度")
        wrong_hash["structural_result"]["records"][0]["structural_binding_hash"] = "sha256:tampered"
        self.assertEqual(
            "structural_binding_replay_mismatch",
            self._admit("请读取表格中真实对象行的真实维度列单元格。", wrong_hash)["reason"],
        )

        flow = _flow_root()
        flow["structural_result"]["records"][0]["structural_binding"]["root_node_id"] = "next"
        flow_admission = self._admit("这张流程图的第一步是什么？", flow)
        self.assertEqual("rejected", flow_admission["status"])
        self.assertEqual("structural_binding_replay_mismatch", flow_admission["reason"])

        flow_edge = _flow_edge()
        flow_edge["structural_result"]["records"][0]["structural_binding"]["edge_id"] = "edge-other"
        edge_admission = self._admit("流程图中步骤甲的下一步是什么？", flow_edge)
        self.assertEqual("rejected", edge_admission["status"])
        self.assertEqual("structural_binding_replay_mismatch", edge_admission["reason"])

        wrong_from = _flow_edge()
        wrong_from["structural_result"]["records"][0]["from_node_id"] = "next"
        wrong_from_admission = self._admit(
            "流程图中步骤甲的下一步是什么？",
            wrong_from,
        )
        self.assertEqual("rejected", wrong_from_admission["status"])
        self.assertEqual(
            "structural_binding_replay_mismatch",
            wrong_from_admission["reason"],
        )

        forged_text = _flow_edge()
        record = forged_text["structural_result"]["records"][0]
        forged_quote = "伪造步骤甲 --[满足条件]--> 步骤乙"
        forged_hash = "sha256:" + hashlib.sha256(
            forged_quote.encode("utf-8")
        ).hexdigest()
        for key in ("evidence_text", "quote_text", "matched_excerpt"):
            record[key] = forged_quote
        record["raw_text_hash"] = forged_hash
        record["evidence_text_hash"] = forged_hash
        unit_id = str(record["unit_id"])
        forged_receipt = issue_structural_receipt(
            kind="flow",
            exact_document_scope=_scope(),
            anchor_identity={"table_ids": [], "figure_ids": ["figure-1"]},
            predicate={"operation": "accepted_graph_outgoing_edges"},
            expected_unit_ids=[unit_id],
            returned_unit_ids=[unit_id],
            unit_hashes={unit_id: forged_hash},
        )
        forged_text["structural_receipt"] = forged_receipt
        forged_text["structural_result"] = structural_result(
            receipt=forged_receipt,
            records=[record],
        )
        forged_admission = self._admit(
            "流程图中步骤甲的下一步是什么？",
            forged_text,
        )
        self.assertEqual("rejected", forged_admission["status"])
        self.assertEqual("structural_source_replay_failed", forged_admission["reason"])

    def test_receipt_duplicate_unknown_and_scope_drift_fail_closed(self) -> None:
        baseline = _table_exhaustive()
        other = _table_lookup("其他对象", "其他维度")
        receipt_drift = copy.deepcopy(baseline)
        receipt_drift["structural_result"]["receipt"] = other["structural_receipt"]
        self.assertEqual(
            "structural_result_receipt_mismatch",
            self._admit("请列出表格中状态列的所有项目。", receipt_drift)["reason"],
        )

        duplicate = copy.deepcopy(baseline)
        duplicate["structural_result"]["records"].append(
            copy.deepcopy(duplicate["structural_result"]["records"][0])
        )
        self.assertEqual(
            "structural_result_invalid",
            self._admit("请列出表格中状态列的所有项目。", duplicate)["reason"],
        )

        unknown = copy.deepcopy(baseline)
        extra = copy.deepcopy(unknown["structural_result"]["records"][0])
        extra["unit_id"] = "unknown-unit"
        extra["source_key"] = "unknown-unit"
        unknown["structural_result"]["records"].append(extra)
        self.assertEqual(
            "structural_result_invalid",
            self._admit("请列出表格中状态列的所有项目。", unknown)["reason"],
        )

        scope_drift = copy.deepcopy(baseline)
        scope_drift["structural_result"]["records"][0]["projection_id"] = "projection-other"
        self.assertEqual(
            "structural_result_invalid",
            self._admit("请列出表格中状态列的所有项目。", scope_drift)["reason"],
        )

    def test_shadow_audit_is_dropped_whole_at_payload_boundary(self) -> None:
        base = {"answerability": "none", "padding": ""}
        fixed = _v2_answer_byte_size(base)
        base["padding"] = "x" * (V2_ANSWER_MAX_BYTES - fixed)
        while _v2_answer_byte_size(base) < V2_ANSWER_MAX_BYTES:
            base["padding"] += "x"
        while _v2_answer_byte_size(base) > V2_ANSWER_MAX_BYTES:
            base["padding"] = base["padding"][:-1]
        self.assertEqual(V2_ANSWER_MAX_BYTES, _v2_answer_byte_size(base))
        result = _attach_structural_shadow_audit(
            base,
            proposed=_table_lookup("对象甲", "维度乙"),
            disposition="terminal",
            reason="explicit_table_scalar_receipt_bound",
        )
        self.assertIs(result, base)
        self.assertNotIn("structural_shadow_audit", result)

    def test_single_shadow_is_semantically_identical_to_off(self) -> None:
        proposed = _table_lookup("对象甲", "维度乙")
        off, _ = self._build(
            mode="off",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposed=proposed,
        )
        shadow, _ = self._build(
            mode="shadow",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposed=proposed,
        )
        shadow.pop("structural_shadow_audit", None)
        for item in (off, shadow):
            item["routing_trace"]["structural_disposition"] = "normalized"
            item["routing_trace"]["structural_reason"] = "normalized"
        self.assertEqual(
            json.dumps(off, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            json.dumps(shadow, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        )

    def test_shadow_does_not_change_related_preview(self) -> None:
        def run_rag(_conn: object, **kwargs: object) -> dict[str, object]:
            runtime = kwargs["related_evidence_context"]
            assert isinstance(runtime, dict)
            runtime.update({
                "winning_candidates": [_preview_test_candidate()],
                "resolved_claim_count": 0,
            })
            return _prose_none()

        proposed = _table_lookup("对象甲", "维度乙")
        shadow, _ = self._build(
            mode="shadow",
            question="普通正文问题",
            proposed=proposed,
            rag_side_effect=run_rag,
            preview=True,
        )
        self.assertEqual("none", shadow["answerability"])
        self.assertGreater(len(shadow.get("related_evidence") or []), 0)
        self.assertNotIn("table-unit", repr(shadow.get("related_evidence") or []))
        self.assertIn("structural_shadow_audit", shadow)

    def test_multi_off_skips_all_resolvers_and_records_disabled_trace(self) -> None:
        answer, resolver, rag = self._build_multi(
            mode="off",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={
                "doc-1": _table_lookup("对象甲", "维度乙"),
                "doc-2": _table_lookup("对象甲", "维度乙", doc_id="doc-2", parse_run_id="parse-2", suffix="2"),
            },
        )
        resolver.assert_not_called()
        rag.assert_called_once()
        self.assertEqual("none", answer["answerability"])
        self.assertEqual("disabled", answer["routing_trace"]["structural_disposition"])
        self.assertEqual("structural_qa_disabled", answer["routing_trace"]["structural_reason"])
        self.assertNotIn("structural_shadow_audit", answer)

    def test_multi_shadow_is_semantically_identical_and_audit_has_no_text(self) -> None:
        proposals = {
            "doc-1": _table_lookup("对象甲", "维度乙"),
            "doc-2": None,
        }
        off, _, _ = self._build_multi(
            mode="off",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals=proposals,
        )
        shadow, resolver, rag = self._build_multi(
            mode="shadow",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals=proposals,
        )
        self.assertEqual(2, resolver.call_count)
        rag.assert_called_once()
        audit = shadow["structural_shadow_audit"]
        self.assertEqual(2, audit["attempted_document_count"])
        self.assertNotIn("对象甲", repr(audit))
        self.assertNotIn("维度乙", repr(audit))
        self.assertNotIn("单元格", repr(audit))
        off_compare = copy.deepcopy(off)
        shadow_compare = copy.deepcopy(shadow)
        shadow_compare.pop("structural_shadow_audit", None)
        for item in (off_compare, shadow_compare):
            item["routing_trace"]["structural_disposition"] = "normalized"
            item["routing_trace"]["structural_reason"] = "normalized"
        self.assertEqual(off_compare, shadow_compare)

    def test_multi_shadow_invalid_proposal_has_no_validated_source_hashes(self) -> None:
        tampered = _table_lookup("对象甲", "维度乙")
        tampered["structural_result"]["records"][0]["structural_binding"]["row_label"] = "伪造对象"
        shadow, _, rag = self._build_multi(
            mode="shadow",
            question="请读取表格中伪造对象行的维度乙列单元格。",
            proposals={"doc-1": tampered},
        )
        rag.assert_called_once()
        entry = shadow["structural_shadow_audit"]["documents"][0]
        self.assertEqual("invalid", entry["validation_status"])
        self.assertEqual([], entry["source_identity_hashes"])
        self.assertEqual("structural_binding_replay_mismatch", entry["reason"])

    def test_multi_shadow_ledger_covers_every_selected_context_without_text(self) -> None:
        documents: list[object] = [
            {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
            {"source_run_id": "legacy-run-1"},
            {"kb_doc_id": "distilled-1", "version_id": "version-1"},
        ]
        shadow, resolver, rag = self._build_multi(
            mode="shadow",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={"doc-1": _table_lookup("对象甲", "维度乙")},
            documents=documents,
        )
        resolver.assert_called_once()
        rag.assert_called_once()
        audit = shadow["structural_shadow_audit"]
        self.assertEqual(3, audit["selected_document_count"])
        self.assertEqual(3, audit["ledger_entry_count"])
        self.assertEqual(1, audit["attempted_document_count"])
        self.assertEqual(2, audit["not_attempted_document_count"])
        self.assertEqual(3, len(audit["documents"]))
        self.assertEqual(
            ["exact_canonical", "legacy_document_source", "distilled_or_approved"],
            [item["context_class"] for item in audit["documents"]],
        )
        self.assertEqual(
            ["attempted", "not_attempted", "not_attempted"],
            [item["attempt_status"] for item in audit["documents"]],
        )
        self.assertEqual(
            "multi_document_structural_coverage_incomplete",
            shadow["routing_trace"]["structural_reason"],
        )
        self.assertNotIn("对象甲", repr(audit))
        self.assertNotIn("维度乙", repr(audit))
        access_kwargs = self._last_multi_access.call_args.kwargs
        self.assertIn("doc-1", access_kwargs["requested_doc_ids"])
        self.assertIn("distilled-1", access_kwargs["requested_doc_ids"])
        self.assertEqual(["legacy-run-1"], access_kwargs["requested_source_run_ids"])

    def test_multi_active_unique_winner_uses_one_replayed_owner(self) -> None:
        answer, resolver, rag = self._build_multi(
            mode="active",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={"doc-1": _table_lookup("对象甲", "维度乙"), "doc-2": None},
        )
        self.assertEqual(2, resolver.call_count)
        rag.assert_not_called()
        self.assertEqual("direct", answer["answerability"])
        self.assertEqual("structural", answer["routing_trace"]["final_route"])
        self.assertEqual(1, len(answer["raw_block_matches"]))
        self.assertEqual(
            "public-doc-1",
            answer["raw_block_matches"][0]["document_id"],
        )
        self.assertEqual(
            "public-file-1",
            answer["raw_block_matches"][0]["file_id"],
        )
        self._assert_public_structural_answer(
            answer,
            internal_texts=("测试表", "对象甲", "维度乙", "单元格：值"),
        )

    def test_multi_active_mixed_contexts_never_publish_structural_winner(self) -> None:
        mixed_cases = [
            (
                "legacy",
                {"source_run_id": "legacy-run-1"},
                "multi_document_structural_coverage_incomplete",
            ),
            (
                "distilled",
                {"kb_doc_id": "distilled-1", "version_id": "version-1"},
                "multi_document_structural_coverage_incomplete",
            ),
            (
                "missing_lifecycle",
                {"source_document_id": "doc-missing-parse"},
                "multi_document_structural_coverage_incomplete",
            ),
        ]
        for name, mixed_document, expected_reason in mixed_cases:
            with self.subTest(name=name):
                answer, resolver, rag = self._build_multi(
                    mode="active",
                    question="请读取表格中对象甲行的维度乙列单元格。",
                    proposals={"doc-1": _table_lookup("对象甲", "维度乙")},
                    documents=[
                        {
                            "source_document_id": "doc-1",
                            "parse_run_id": "parse-1",
                        },
                        mixed_document,
                    ],
                )
                resolver.assert_called_once()
                rag.assert_called_once()
                self.assertEqual("none", answer["answerability"])
                self.assertEqual("prose_rag", answer["routing_trace"]["final_route"])
                self.assertEqual(
                    "rejected",
                    answer["routing_trace"]["structural_disposition"],
                )
                self.assertEqual(
                    expected_reason,
                    answer["routing_trace"]["structural_reason"],
                )
                self.assertEqual([], answer.get("raw_block_matches"))

    def test_multi_duplicate_exact_owner_is_recorded_and_blocks_direct(self) -> None:
        answer, resolver, rag = self._build_multi(
            mode="active",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={"doc-1": _table_lookup("对象甲", "维度乙")},
            documents=[
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
            ],
        )
        resolver.assert_called_once()
        rag.assert_called_once()
        self.assertEqual("none", answer["answerability"])
        self.assertEqual(
            "multi_document_structural_duplicate_owner",
            answer["routing_trace"]["structural_reason"],
        )
        self.assertEqual("prose_rag", answer["routing_trace"]["final_route"])

        shadow, _, _ = self._build_multi(
            mode="shadow",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={"doc-1": _table_lookup("对象甲", "维度乙")},
            documents=[
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
            ],
        )
        audit = shadow["structural_shadow_audit"]
        self.assertEqual(2, audit["ledger_entry_count"])
        self.assertEqual(1, audit["attempted_document_count"])
        self.assertEqual(1, audit["not_attempted_document_count"])
        self.assertEqual("duplicate_exact_owner", audit["documents"][1]["context_class"])

    def test_multi_acl_failure_stops_before_any_structural_resolver(self) -> None:
        with self.assertRaisesRegex(PermissionError, "selected_acl_denied"):
            self._build_multi(
                mode="active",
                question="请读取表格中对象甲行的维度乙列单元格。",
                proposals={"doc-1": _table_lookup("对象甲", "维度乙")},
                documents=[
                    {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                    {"kb_doc_id": "distilled-1", "version_id": "version-1"},
                ],
                access_side_effect=PermissionError("selected_acl_denied"),
            )
        self._last_multi_resolver.assert_not_called()
        self._last_multi_rag.assert_not_called()

    def test_multi_active_two_winners_and_owner_mismatch_fall_through_prose(self) -> None:
        two_winners, resolver, rag = self._build_multi(
            mode="active",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={
                "doc-1": _table_lookup("对象甲", "维度乙"),
                "doc-2": _table_lookup("对象甲", "维度乙", doc_id="doc-2", parse_run_id="parse-2", suffix="2"),
            },
        )
        self.assertEqual(2, resolver.call_count)
        rag.assert_called_once()
        self.assertEqual("none", two_winners["answerability"])
        self.assertEqual("multi_document_structural_ambiguous", two_winners["routing_trace"]["structural_reason"])

        limitation = {
            "contract_version": "document_structure_answer/v1",
            "answer_status": "needs_clarification",
            "answerability": "needs_clarification",
            "retrieval_path": "table_structural_fail_closed",
            "raw_block_matches": [],
        }
        merge_unsupported, _, merge_rag = self._build_multi(
            mode="active",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={"doc-1": _table_lookup("对象甲", "维度乙"), "doc-2": limitation},
        )
        merge_rag.assert_called_once()
        self.assertEqual("multi_document_structural_merge_unsupported", merge_unsupported["routing_trace"]["structural_reason"])

        rejected = _table_lookup(
            "对象甲",
            "维度乙",
            doc_id="doc-2",
            parse_run_id="parse-2",
            suffix="2",
        )
        rejected["structural_result"]["records"][0]["structural_binding"][
            "row_label"
        ] = "篡改对象"
        rejected_answer, _, rejected_rag = self._build_multi(
            mode="active",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={
                "doc-1": _table_lookup("对象甲", "维度乙"),
                "doc-2": rejected,
            },
        )
        rejected_rag.assert_called_once()
        self.assertEqual("none", rejected_answer["answerability"])
        self.assertEqual(
            "multi_document_structural_merge_unsupported",
            rejected_answer["routing_trace"]["structural_reason"],
        )

        wrong_owner = _table_lookup("对象甲", "维度乙")
        mismatch, _, mismatch_rag = self._build_multi(
            mode="active",
            question="请读取表格中对象甲行的维度乙列单元格。",
            proposals={"doc-2": wrong_owner},
        )
        mismatch_rag.assert_called_once()
        self.assertEqual("none", mismatch["answerability"])
        self.assertEqual("structural_source_replay_failed", mismatch["routing_trace"]["structural_reason"])

    def test_multi_shadow_audit_drops_whole_at_exact_payload_boundary(self) -> None:
        base = {"contract_version": "default_agent_kb_decision_v2", "answerability": "none", "padding": ""}
        # Each ASCII "x" adds exactly one byte to the serialized answer, so size
        # the padding in one step instead of re-serializing once per character.
        base["padding"] = "x" * (V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(base))
        self.assertEqual(V2_ANSWER_MAX_BYTES, _v2_answer_byte_size(base))
        from app.services.document_grounded_chat_service import _attach_multi_structural_shadow_audit
        result = _attach_multi_structural_shadow_audit(
            base,
            entries=[{
                "document_identity_hash": "sha256:test",
                "attempted": True,
                "validation_status": "valid",
                "proposed_answerability": "direct",
                "retrieval_path": "table_deterministic_adapter",
                "disposition": "terminal",
                "reason": "explicit_table_scalar_receipt_bound",
                "source_identity_hashes": ["sha256:source"],
            }],
        )
        self.assertIs(result, base)
        self.assertNotIn("structural_shadow_audit", result)

    def test_multi_shadow_audit_drops_whole_above_document_limit(self) -> None:
        from app.services.document_grounded_chat_service import (
            MULTI_STRUCTURAL_SHADOW_MAX_DOCUMENTS,
            _attach_multi_structural_shadow_audit,
        )

        base = {"answerability": "none"}
        entries = [
            {
                "selected_index": index,
                "document_identity_hash": f"sha256:{index}",
                "context_class": "invalid_or_unsupported_context",
                "attempted": False,
                "attempt_status": "not_attempted",
                "validation_status": "not_attempted",
                "reason": "structural_context_unsupported",
            }
            for index in range(MULTI_STRUCTURAL_SHADOW_MAX_DOCUMENTS + 1)
        ]
        result = _attach_multi_structural_shadow_audit(base, entries=entries)
        self.assertIs(result, base)
        self.assertNotIn("structural_shadow_audit", result)


if __name__ == "__main__":
    unittest.main()
