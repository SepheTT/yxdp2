from __future__ import annotations

import copy
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.document_grounded_chat_service import (
    V2_ANSWER_MAX_BYTES,
    _attach_structural_shadow_audit,
    _structural_disposition,
    _v2_answer_byte_size,
    build_document_grounded_answer,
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


def _scope() -> dict[str, str]:
    return {
        "source_document_id": "doc-1",
        "parse_run_id": "parse-1",
        "document_ir_hash": "sha256:ir",
        "structure_annotation_id": "annotation-1",
        "annotation_hash": "sha256:annotation",
        "projection_id": "projection-1",
    }


def _record(
    unit_id: str,
    evidence: str,
    *,
    unit_kind: str,
    binding: dict[str, str],
) -> dict[str, object]:
    evidence_hash = "sha256:" + hashlib.sha256(evidence.encode("utf-8")).hexdigest()
    return {
        **_scope(),
        "unit_id": unit_id,
        "source_key": unit_id,
        "unit_kind": unit_kind,
        "evidence_text": evidence,
        "quote_text": evidence,
        "matched_excerpt": evidence,
        "evidence_text_hash": evidence_hash,
        "raw_text_hash": evidence_hash,
        "structural_binding": binding,
    }


def _table_lookup(row: str, column: str, *, unit_id: str = "table-unit") -> dict[str, object]:
    evidence = f"表题：测试表\n行：{row}\n列：{column}\n单元格：值"
    record = _record(
        unit_id,
        evidence,
        unit_kind="table_slot",
        binding={
            "source_kind": "table",
            "caption": "测试表",
            "row_label": row,
            "column_label": column,
        },
    )
    receipt = issue_structural_lookup_receipt(
        kind="table",
        exact_document_scope=_scope(),
        anchor_identity={"table_ids": ["table-1"], "figure_ids": []},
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
    }


def _table_exhaustive() -> dict[str, object]:
    records = [
        _record(
            f"table-row-{index}",
            f"表题：测试表\n行：项目{index}\n列：状态列\n单元格：有",
            unit_kind="table_slot",
            binding={
                "source_kind": "table",
                "caption": "测试表",
                "row_label": f"项目{index}",
                "column_label": "状态列",
            },
        )
        for index in (1, 2, 3)
    ]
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
    }


def _flow_root() -> dict[str, object]:
    record = _record(
        "flow-root",
        "流程图起始步骤：步骤甲",
        unit_kind="figure_root",
        binding={
            "source_kind": "flow",
            "figure_caption": "测试流程",
            "root_node": "步骤甲",
            "edge_relation": "flow_root",
        },
    )
    receipt = issue_structural_lookup_receipt(
        kind="flow",
        exact_document_scope=_scope(),
        anchor_identity={"table_ids": [], "figure_ids": ["figure-1"]},
        predicate={"operation": "exact_structural_lookup"},
        returned_unit_ids=["flow-root"],
        unit_hashes={"flow-root": str(record["evidence_text_hash"])},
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


def _settings(*, preview: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        document_rag_related_evidence_preview_enabled=preview,
        document_rag_related_evidence_preview_max_items=3,
        document_rag_related_evidence_preview_max_chars=600,
    )


class StructuralQaModeTests(unittest.TestCase):
    def _build(
        self,
        *,
        mode: str,
        question: str,
        proposed: dict[str, object],
        rag_result: dict[str, object] | None = None,
        rag_side_effect: object | None = None,
        preview: bool = False,
    ) -> tuple[dict[str, object], object]:
        with patch(
            "app.services.document_grounded_chat_service._require_direct_document_access"
        ), patch(
            "app.services.document_grounded_chat_service._structural_qa_mode",
            return_value=mode,
        ), patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_settings(preview=preview),
        ), patch(
            "app.services.document_grounded_chat_service.is_flow_visual_question",
            return_value=False,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=proposed,
        ) as resolver, patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value=None if rag_side_effect is not None else (rag_result or _prose_none()),
            side_effect=rag_side_effect,
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                question,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        return answer, resolver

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

    def test_two_explicit_table_scalars_remain_terminal_in_active(self) -> None:
        cases = [
            ("请读取表格中对象甲行的维度乙列单元格。", "对象甲", "维度乙"),
            ("表内对象丙行和指标丁列的值是什么？", "对象丙", "指标丁"),
        ]
        for question, row, column in cases:
            with self.subTest(question=question):
                self.assertEqual(
                    ("terminal", "explicit_table_scalar_receipt_bound"),
                    _structural_disposition(question, _table_lookup(row, column)),
                )

    def test_explicit_table_exhaustive_requires_closed_predicate_scope(self) -> None:
        answer = _table_exhaustive()
        self.assertEqual(
            ("terminal", "explicit_table_exhaustive_receipt_bound"),
            _structural_disposition("请列出表格中状态列的所有项目。", answer),
        )
        broken = copy.deepcopy(answer)
        broken["structural_receipt"]["complete"] = False
        self.assertEqual("rejected", _structural_disposition("请列出表格中状态列的所有项目。", broken)[0])

    def test_explicit_flow_root_remains_terminal_in_active(self) -> None:
        self.assertEqual(
            ("terminal", "explicit_flow_root_receipt_bound"),
            _structural_disposition("这张流程图的第一步是什么？", _flow_root()),
        )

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

    def test_shadow_audit_is_dropped_whole_at_payload_boundary(self) -> None:
        base = {"answerability": "none", "padding": ""}
        fixed = _v2_answer_byte_size(base)
        base["padding"] = "x" * (V2_ANSWER_MAX_BYTES - 1 - fixed)
        while _v2_answer_byte_size(base) < V2_ANSWER_MAX_BYTES - 1:
            base["padding"] += "x"
        while _v2_answer_byte_size(base) > V2_ANSWER_MAX_BYTES - 1:
            base["padding"] = base["padding"][:-1]
        self.assertEqual(V2_ANSWER_MAX_BYTES - 1, _v2_answer_byte_size(base))
        result = _attach_structural_shadow_audit(
            base,
            proposed=_table_lookup("对象甲", "维度乙"),
            disposition="terminal",
            reason="explicit_table_scalar_receipt_bound",
        )
        self.assertIs(result, base)
        self.assertNotIn("structural_shadow_audit", result)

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


if __name__ == "__main__":
    unittest.main()
