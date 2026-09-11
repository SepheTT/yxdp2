from __future__ import annotations

import copy
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.agent_controlled_excerpt_contract_service import (
    CONTRACT_VERSION,
    PRIOR_MEDICAL_CONTRACT_VERSION,
    controlled_contract_policy,
)
from app.services.agent_controlled_excerpt_tool_service import _aggregate_find_results
from app.services.document_retrieval_projection_service import build_table_row_context
from app.services.document_source_quote_publication_service import (
    _validate_full_unit,
    bind_controlled_excerpt_publication,
    controlled_scope_documents,
)
from app.services.document_source_reading_service import (
    DocumentSourceReadingError,
    ReadingBudget,
    _candidate_from_row,
    _raw_candidate_from_row,
    _materialize_structured_source_context,
    find_bound_units,
    prepare_query_read,
    revalidate_query_candidates_before_model,
)
from app.services.document_version_scope_service import CanonicalDocumentScope


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _context() -> dict:
    return bind_controlled_excerpt_publication(
        {
            "context_type": "document_source_qa",
            "source_document_id": "doc-1",
            "document_title": "结构化医学资料.pdf",
            "parse_run_id": "parse-1",
            "retrieval_projection_id": "projection-1",
            "source_file_id": "file-1",
            "source_file_sha256": _sha("file"),
            "document_ir_hash": _sha("ir"),
            "medical_evidence_contract": {
                "schema_version": "medical-document-evidence-contract/v2",
                "supported_source_types": ["paragraph", "heading", "table_row"],
                "table_context_schema_version": "document-table-row-context/v1",
                "source_explicit_dosage": True,
                "patient_specific_decisions": False,
                "patient_applicability": "not_evaluated",
            },
        }
    )


def _exact() -> CanonicalDocumentScope:
    return CanonicalDocumentScope(
        doc_id="doc-1",
        active_parse_run_id="parse-1",
        active_projection_id="projection-1",
        retrieval_tier="canonical",
    )


def _cell(cell_id: str, row: int, column: int, text: str, label: str) -> dict:
    return {
        "cell_id": cell_id,
        "row_index": row,
        "column_index": column,
        "rowspan": 1,
        "colspan": 1,
        "is_header": False,
        "text": text,
        "header_path_json": [{"axis": "column", "cell_id": f"h-{column}", "text": label}],
    }


def _structured_table_row() -> dict:
    raw = "旧投影行：对象甲；条件完整。"
    rendered = "表题：示例表\n目标表格行：对象: 甲；条件: 完整"
    return {
        "kb_chunk_id": "chunk-table",
        "source_unit_id": "unit-table",
        "paragraph_id": "table:table-1:row:row-1:window:1",
        "evidence_text": raw,
        "evidence_text_hash": _sha(raw),
        "page_no": 3,
        "source_unit_type": "table_row",
        "semantic_parent_id": None,
        "child_order_in_parent": 1,
        "section_path_json": [],
        "structural_ref": {
            "unit_kind": "table_row",
            "table_id": "table-1",
            "row_id": "row-1",
            "cell_ids": ["cell-1", "cell-2"],
            "row_index": 1,
            "paired_structure_kind": "html",
            "paired_structure_hash": _sha("<table/>"),
            "linearization_hash": _sha(raw),
            "structure_hydration_status": "exact",
        },
        "table_context": {
            "schema_version": "document-table-row-context/v1",
            "rendered_text": rendered,
            "rendered_text_hash": _sha(rendered),
            "target_row_id": "row-1",
            "context_row_ids": [],
            "component_cell_ids": ["cell-1", "cell-2"],
            "merged_inherited_cell_ids": [],
            "linked_footnote_indices": [],
            "relation_status": "explicit_row_and_headers_only",
        },
    }


class MedicalStructureEvidenceV12Tests(unittest.TestCase):
    def test_contract_upgrade_is_versioned_and_v11_remains_frozen(self) -> None:
        current = controlled_contract_policy(CONTRACT_VERSION)
        prior = controlled_contract_policy(PRIOR_MEDICAL_CONTRACT_VERSION)
        self.assertEqual("default-agent-controlled-excerpt-tool/v12", current["tool_contract_version"])
        self.assertEqual(["paragraph", "heading", "table_row"], current["supported_source_types"])
        self.assertTrue(current["structured_table_context"])
        self.assertEqual("default-agent-controlled-excerpt-tool/v11", prior["tool_contract_version"])
        self.assertEqual(["paragraph", "table_row"], prior["supported_source_types"])
        self.assertFalse(prior["structured_table_context"])

    def test_complete_heading_clause_can_be_read_and_published_without_renaming(self) -> None:
        text = "6.3.3 共识意见：症状消失后应逐渐减量至停药。"
        row = {
            "kb_chunk_id": "chunk-heading",
            "source_unit_id": "unit-heading",
            "paragraph_id": "block:block-heading:window:1",
            "evidence_text": text,
            "evidence_text_hash": _sha(text),
            "page_no": 11,
            "source_unit_type": "heading",
            "semantic_parent_id": None,
            "child_order_in_parent": 1,
            "section_path_json": ["6.3.3"],
        }
        candidate = _candidate_from_row(
            context=_context(), exact=_exact(), row=row, unit_ref="ref-heading"
        )
        self.assertEqual("heading", candidate["source_type"])
        with patch("app.services.document_source_reading_service._validate_query_receipt"):
            read = prepare_query_read(
                question="原文如何表述？",
                candidates=[candidate], retrieval_meta={}, context=_context(),
                budget=ReadingBudget(max_total_bytes=24_000, max_actions=7),
                supported_source_types={"paragraph", "heading", "table_row"},
            )
        # Receipt shape/provenance is separately covered; this test focuses on
        # the post-verification type and publication contract.
        self.assertEqual("heading", read["citeable_units"][0]["source_type"])
        excerpt = _validate_full_unit(_context(), candidate)
        self.assertEqual("heading", excerpt["source_type"])
        self.assertEqual(text, excerpt["text"])

    def test_table_context_is_bounded_uncertain_and_footnotes_keep_scope(self) -> None:
        table = {
            "table_id": "table-1",
            "caption": ["示例表"],
            "footnote": [
                "注:^{a}仅适用于带 a 标记的项目",
                "注：所有数值均应结合完整表格条件读取",
            ],
            "slot_map": [],
        }
        rows = [
            {"table_id": "table-1", "row_id": "row-group", "row_index": 2, "cell_ids": ["g1", "g2"]},
            {"table_id": "table-1", "row_id": "row-target", "row_index": 3, "cell_ids": ["t1", "t2", "t3", "t4"]},
            {"table_id": "table-1", "row_id": "row-note", "row_index": 4, "cell_ids": ["n1", "n2", "n3", "n4"]},
        ]
        cells = {
            "g1": _cell("g1", 2, 1, "成人组", "人群"),
            "g2": _cell("g2", 2, 2, "", "条件"),
            "t1": _cell("t1", 3, 1, "对象甲", "对象"),
            "t2": _cell("t2", 3, 2, "条件一", "条件"),
            "t3": _cell("t3", 3, 3, "10 mg", "剂量"),
            "t4": _cell("t4", 3, 4, "每日一次", "频次"),
            "n1": _cell("n1", 4, 1, "对象乙a", "对象"),
            "n2": _cell("n2", 4, 2, "条件二", "条件"),
            "n3": _cell("n3", 4, 3, "20 mg", "剂量"),
            "n4": _cell("n4", 4, 4, "每日两次", "频次"),
        }
        target = build_table_row_context(table, rows[1], rows, cells)
        self.assertIn("成人组", target["rendered_text"])
        self.assertIn("关系尚不能确定", target["rendered_text"])
        self.assertNotIn("仅适用于带 a 标记", target["rendered_text"])
        self.assertIn("整表原文限制", target["rendered_text"])
        self.assertIn("所有数值均应结合完整表格条件读取", target["rendered_text"])
        self.assertEqual([], target["linked_footnote_indices"])
        self.assertEqual([2], target["whole_table_footnote_indices"])
        self.assertEqual("position_only", target["relation_status"])
        display = target["display"]
        self.assertEqual("document-table-row-display/v1", display["schema_version"])
        self.assertEqual(["示例表"], display["captions"])
        self.assertIn(
            {"label": "剂量", "value": "10 mg"},
            display["target_row"]["cells"],
        )
        self.assertEqual("position_only", display["context_rows"][0]["relationship"])
        self.assertEqual(
            ["注：所有数值均应结合完整表格条件读取"],
            display["whole_table_footnotes"],
        )
        linked = build_table_row_context(table, rows[2], rows, cells)
        self.assertIn("仅适用于带 a 标记", linked["rendered_text"])
        self.assertEqual([1], linked["linked_footnote_indices"])

    def test_bounded_uncertain_region_can_include_group_label_four_rows_above(self) -> None:
        table = {"table_id": "table-1", "caption": ["分组表"], "footnote": [], "slot_map": []}
        rows = [
            {"table_id": "table-1", "row_id": "group", "row_index": 2, "cell_ids": ["g1"]},
            {"table_id": "table-1", "row_id": "r3", "row_index": 3, "cell_ids": ["r3a", "r3b", "r3c", "r3d"]},
            {"table_id": "table-1", "row_id": "r4", "row_index": 4, "cell_ids": ["r4a", "r4b", "r4c", "r4d"]},
            {"table_id": "table-1", "row_id": "r5", "row_index": 5, "cell_ids": ["r5a", "r5b", "r5c", "r5d"]},
            {"table_id": "table-1", "row_id": "target", "row_index": 6, "cell_ids": ["t1", "t2", "t3", "t4"]},
        ]
        cells = {"g1": _cell("g1", 2, 1, "儿童组", "人群")}
        for prefix, row_index in (("r3", 3), ("r4", 4), ("r5", 5), ("t", 6)):
            for column in range(1, 5):
                cell_id = f"{prefix}{column}"
                cells[cell_id] = _cell(cell_id, row_index, column, f"{prefix}-{column}", f"列{column}")
        result = build_table_row_context(table, rows[-1], rows, cells)
        self.assertIn("儿童组", result["rendered_text"])
        self.assertEqual(["group", "r3", "r4", "r5"], result["context_row_ids"])
        self.assertEqual("bounded_position_region", result["context_scope"])
        self.assertEqual("position_only", result["relation_status"])

    def test_slot_map_rowspan_and_multilevel_headers_are_authoritative_context(self) -> None:
        drug = _cell("drug", 3, 1, "奥司他韦", "药物 > 名称")
        drug["rowspan"] = 4
        form = _cell("form", 5, 2, "胶囊", "药物 > 剂型")
        form["rowspan"] = 3
        target_cells = {
            "weight": _cell("weight", 6, 3, ">23~40 kg", "年龄"),
            "dose": _cell("dose", 6, 4, "60 mg/次", "治疗 > 剂量"),
            "frequency": _cell("frequency", 6, 5, "2次/d", "治疗 > 次数"),
            "course": _cell("course", 6, 6, "5d", "治疗 > 推荐疗程"),
        }
        cells = {"drug": drug, "form": form, **target_cells}
        table = {
            "table_id": "table-1",
            "caption": ["抗流感病毒药物用法、用量及疗程"],
            "footnote": [],
            "slot_map": [
                {"row_index": 6, "cell_value_state": "merged_inherited", "origin_cell_id": "drug"},
                {"row_index": 6, "cell_value_state": "merged_inherited", "origin_cell_id": "form"},
            ],
        }
        row = {"table_id": "table-1", "row_id": "target", "row_index": 6, "cell_ids": list(target_cells)}
        result = build_table_row_context(table, row, [row], cells)
        self.assertIn("奥司他韦", result["rendered_text"])
        self.assertIn("胶囊", result["rendered_text"])
        self.assertIn("治疗 > 剂量", result["rendered_text"])
        self.assertEqual(["drug", "form"], result["merged_inherited_cell_ids"])
        self.assertIn("h-4", result["component_cell_ids"])
        self.assertEqual("matrix_inheritance_not_semantically_validated", result["relation_status"])

    def test_find_does_not_expose_an_unlinked_table_note_as_row_context(self) -> None:
        raw = "目标表格行：对象甲；表注：仅适用于对象乙"
        rendered = "表题：示例表\n目标表格行：对象：甲"
        row = {
            "kb_chunk_id": "chunk-table",
            "source_unit_id": "unit-table",
            "paragraph_id": "table:table-1:row:row-1:window:1",
            "evidence_text": raw,
            "evidence_text_hash": _sha(raw),
            "page_no": 3,
            "source_unit_type": "table_row",
            "semantic_parent_id": None,
            "child_order_in_parent": 1,
            "section_path_json": [],
            "total_unit_matches": 1,
            "structural_ref": {
                "unit_kind": "table_row",
                "table_id": "table-1",
                "row_id": "row-1",
                "cell_ids": ["cell-1"],
                "row_index": 1,
                "paired_structure_kind": "html",
                "paired_structure_hash": _sha("<table/>"),
                "linearization_hash": _sha(raw),
                "structure_hydration_status": "exact",
            },
            "table_context": {
                "schema_version": "document-table-row-context/v1",
                "rendered_text": rendered,
                "rendered_text_hash": _sha(rendered),
                "target_row_id": "row-1",
                "context_row_ids": [],
                "component_cell_ids": ["cell-1"],
                "merged_inherited_cell_ids": [],
                "linked_footnote_indices": [],
                "relation_status": "explicit_row_and_headers_only",
            },
        }
        resolved = SimpleNamespace(authorization_scope_hash="scope-1")
        with patch(
            "app.services.document_source_reading_service._resolve_bound_canonical_scope",
            return_value=(resolved, _exact()),
        ):
            found = find_bound_units(
                object(),
                context=_context(),
                authorization_context=SimpleNamespace(session_id="session-1"),
                keyword="仅适用于对象乙",
                budget=ReadingBudget(max_total_bytes=24_000, max_actions=7),
                fetch_fn=lambda *_args: [copy.deepcopy(row)],
                supported_source_types={"paragraph", "heading", "table_row"},
            )
        self.assertEqual("no_match", found["status"])
        self.assertEqual([], found["matches"])
        self.assertEqual(1, found["filtered_nonmember_match_count"])
        self.assertFalse(found["absence_inference_allowed"])

    def test_v2_table_unit_materializes_composite_hash_and_rejects_tampering(self) -> None:
        raw = "旧投影行：错误地附了整表脚注。"
        rendered = "表题：示例表\n目标表格行：对象: 甲；条件: 完整"
        table_context = {
            "schema_version": "document-table-row-context/v1",
            "rendered_text": rendered,
            "rendered_text_hash": _sha(rendered),
            "target_row_id": "row-1",
            "context_row_ids": [],
            "component_cell_ids": ["cell-1", "cell-2"],
            "merged_inherited_cell_ids": [],
            "linked_footnote_indices": [],
            "relation_status": "explicit_row_and_headers_only",
        }
        structural = {
            "unit_kind": "table_row",
            "table_id": "table-1",
            "row_id": "row-1",
            "cell_ids": ["cell-1", "cell-2"],
            "row_index": 1,
            "paired_structure_kind": "html",
            "paired_structure_hash": _sha("<table/>"),
            "linearization_hash": _sha(raw),
            "structure_hydration_status": "exact",
        }
        row = {
            "kb_chunk_id": "chunk-table",
            "source_unit_id": "unit-table",
            "paragraph_id": "table:table-1:row:row-1:window:1",
            "evidence_text": raw,
            "evidence_text_hash": _sha(raw),
            "page_no": 3,
            "source_unit_type": "table_row",
            "semantic_parent_id": None,
            "child_order_in_parent": 1,
            "section_path_json": [],
            "structural_ref": structural,
            "table_context": table_context,
        }
        candidate = _candidate_from_row(
            context=_context(), exact=_exact(), row=row, unit_ref="ref-table"
        )
        self.assertEqual(rendered, candidate["text"])
        self.assertEqual(_sha(rendered), candidate["evidence_text_hash"])
        self.assertEqual(
            _sha(rendered),
            candidate["structural_ref"]["table_context_binding"]["rendered_text_hash"],
        )
        self.assertEqual(
            candidate,
            _materialize_structured_source_context(_context(), copy.deepcopy(candidate)),
        )
        _validate_full_unit(_context(), candidate)
        tampered = copy.deepcopy(candidate)
        tampered["structural_ref"]["table_context_binding"]["context_row_ids"] = ["forged"]
        tampered["source_identity"]["structural_ref"] = copy.deepcopy(tampered["structural_ref"])
        # Even a coherently changed public structure must not keep the old
        # source ref at commit/re-read; the unit validator at least enforces the
        # Host-built hash and exact table target before that re-read.
        _validate_full_unit(_context(), tampered)
        tampered_hash = copy.deepcopy(candidate)
        tampered_hash["structural_ref"]["table_context_binding"]["rendered_text_hash"] = _sha("forged")
        tampered_hash["source_identity"]["structural_ref"] = copy.deepcopy(tampered_hash["structural_ref"])
        with self.assertRaisesRegex(ValueError, "document_source_excerpt_unit_invalid"):
            _validate_full_unit(_context(), tampered_hash)

    def test_query_without_temporary_table_context_uses_authoritative_read_assembly(self) -> None:
        row = _structured_table_row()
        original = _raw_candidate_from_row(
            context=_context(), exact=_exact(), row=row, unit_ref="query-ref"
        )
        # Retrieval candidates have not yet been assigned a Host publication
        # ref.  Extra retrieval-only metadata is likewise not projection
        # identity and must not create a false source-change failure.
        original.pop("candidate_id")
        original["retrieval_score"] = 0.875
        original.pop("table_context", None)
        with (
            patch("app.services.document_source_reading_service._validate_query_receipt"),
            patch(
                "app.services.document_source_reading_service._resolve_bound_canonical_scope",
                return_value=(SimpleNamespace(authorization_scope_hash="scope-1"), _exact()),
            ),
        ):
            hydrated = revalidate_query_candidates_before_model(
                object(),
                question="对象甲的完整条件是什么？",
                retrieval_meta={},
                context=_context(),
                authorization_context=SimpleNamespace(session_id="session-1"),
                candidates=[original],
                fetch_fn=lambda *_args: [copy.deepcopy(row)],
            )
        self.assertEqual(1, len(hydrated))
        self.assertEqual(row["table_context"]["rendered_text"], hydrated[0]["text"])
        self.assertEqual(row["evidence_text"], hydrated[0]["projection_evidence_text"])
        self.assertEqual(row["evidence_text_hash"], hydrated[0]["projection_evidence_text_hash"])

    def test_query_empty_provider_structural_ref_is_not_a_structure_claim(self) -> None:
        row = _structured_table_row()
        row["source_unit_type"] = "paragraph"
        row.pop("structural_ref", None)
        row.pop("table_context", None)
        original = _raw_candidate_from_row(
            context=_context(), exact=_exact(), row=row, unit_ref=""
        )
        original["structural_ref"] = {}
        original["source_identity"]["structural_ref"] = {}
        with (
            patch("app.services.document_source_reading_service._validate_query_receipt"),
            patch(
                "app.services.document_source_reading_service._resolve_bound_canonical_scope",
                return_value=(SimpleNamespace(authorization_scope_hash="scope-1"), _exact()),
            ),
        ):
            hydrated = revalidate_query_candidates_before_model(
                object(),
                question="定位普通段落",
                retrieval_meta={},
                context=_context(),
                authorization_context=SimpleNamespace(session_id="session-1"),
                candidates=[original],
                fetch_fn=lambda *_args: [copy.deepcopy(row)],
            )
        self.assertEqual("paragraph", hydrated[0]["source_type"])
        self.assertNotIn("structural_ref", hydrated[0])

    def test_query_authoritative_assembly_still_rejects_raw_projection_change(self) -> None:
        row = _structured_table_row()
        original = _raw_candidate_from_row(
            context=_context(), exact=_exact(), row=row, unit_ref="query-ref"
        )
        original.pop("table_context", None)
        changed = "被替换的原始投影行"
        original["text"] = changed
        original["evidence_text_hash"] = _sha(changed)
        original["source_identity"]["evidence_text_hash"] = _sha(changed)
        with (
            patch("app.services.document_source_reading_service._validate_query_receipt"),
            patch(
                "app.services.document_source_reading_service._resolve_bound_canonical_scope",
                return_value=(SimpleNamespace(authorization_scope_hash="scope-1"), _exact()),
            ),
            self.assertRaisesRegex(DocumentSourceReadingError, "query_candidate_changed"),
        ):
            revalidate_query_candidates_before_model(
                object(),
                question="对象甲的完整条件是什么？",
                retrieval_meta={},
                context=_context(),
                authorization_context=SimpleNamespace(session_id="session-1"),
                candidates=[original],
                fetch_fn=lambda *_args: [copy.deepcopy(row)],
            )

    def test_multi_document_members_inherit_the_frozen_medical_contract(self) -> None:
        first = _context()
        second = {
            **_context(),
            "source_document_id": "doc-2",
            "document_title": "另一份结构化医学资料.pdf",
            "parse_run_id": "parse-2",
            "retrieval_projection_id": "projection-2",
            "source_file_id": "file-2",
            "source_file_sha256": _sha("file-2"),
            "document_ir_hash": _sha("ir-2"),
        }
        medical = first["medical_evidence_contract"]
        first.pop("medical_evidence_contract")
        second.pop("medical_evidence_contract")
        scope = bind_controlled_excerpt_publication({
            "context_type": "controlled_document_scope_qa",
            "scope_kind": "knowledge_base",
            "documents": [first, second],
            "document_count": 2,
            "collection_ids": [],
            "medical_evidence_contract": medical,
            "controlled_retrieval_policy": {
                "schema_version": "controlled-document-retrieval-policy/v1",
                "strategy": "lexical_only",
                "semantic_external_authorized": False,
            },
        })
        projected = controlled_scope_documents(scope)
        self.assertEqual([medical, medical], [item["medical_evidence_contract"] for item in projected])

    def test_multi_document_find_preserves_unsupported_and_budget_states(self) -> None:
        unsupported = _aggregate_find_results(
            [
                {"status": "no_match", "matches": [], "total_unit_matches": 0},
                {"status": "unsupported_only", "matches": [], "unsupported_unit_count": 2, "total_unit_matches": 2},
            ]
        )
        self.assertEqual("unsupported_only", unsupported["status"])
        self.assertEqual(2, unsupported["unsupported_unit_count"])
        exhausted = _aggregate_find_results(
            [{"status": "unsupported_only", "matches": []}, {"status": "budget_exhausted", "matches": []}]
        )
        self.assertEqual("budget_exhausted", exhausted["status"])

    def test_multi_document_find_keeps_valid_matches_and_sums_structural_omissions(self) -> None:
        result = _aggregate_find_results(
            [
                {
                    "status": "unsupported_only",
                    "matches": [],
                    "structurally_unusable_unit_count": 3,
                    "total_unit_matches": 3,
                },
                {
                    "status": "matched",
                    "matches": [{"open_ref": "open:valid"}],
                    "structurally_unusable_unit_count": 1,
                    "total_unit_matches": 2,
                },
            ]
        )

        self.assertEqual("matched", result["status"])
        self.assertEqual([{"open_ref": "open:valid"}], result["matches"])
        self.assertEqual(4, result["structurally_unusable_unit_count"])
        self.assertEqual(5, result["total_unit_matches"])


if __name__ == "__main__":
    unittest.main()
