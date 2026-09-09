from __future__ import annotations

import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.agent_controlled_excerpt_contract_service import (
    CONTRACT_VERSION,
    PRIOR_TASK_COMPLETION_CONTRACT_VERSION,
    controlled_contract_policy,
)
from app.services.agent_tool_causal_order_service import (
    AgentToolCausalOrderError,
    causally_ordered_tool_rows,
)
from app.services.agent_controlled_excerpt_tool_service import _prior_results
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_quote_publication_service import (
    _validate_full_unit,
    bind_controlled_excerpt_publication,
)
from app.services.document_source_reading_service import (
    DocumentSourceReadingError,
    ReadingBudget,
    _candidate_from_row,
    prepare_query_read,
    revalidate_publication_excerpts,
)


def _sha(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


class MedicalDocumentEvidenceV11Tests(unittest.TestCase):
    @staticmethod
    def _persisted_nonterminal_result(*, phase: str, marker: str) -> dict:
        budget = {
            "schema_version": "agent-terminal-input-budget-state/v2",
            "current_model_payload_hash": _sha(marker),
            "current_model_input_bytes": 100,
            "cumulative_before_terminal": 100,
            "next_terminal_input_bytes": 200,
            "cumulative_after_terminal": 300,
            "max_cumulative_model_input_bytes": 96_000,
            "read_action_permitted": True,
            "terminal_action_permitted": True,
            "completion_chain_reserved_bytes": 1_000,
            "completion_chain_required_bytes": 500,
            "completion_chain_kind": "select_or_stop",
            "next_read_growth_reserved_bytes": 250,
        }
        budget["state_hash"] = canonical_sha256(budget)
        state = {
            "phase": phase,
            "marker": marker,
            "terminal_input_budget": budget,
        }
        return {
            "contract_version": controlled_contract_policy(CONTRACT_VERSION)[
                "tool_contract_version"
            ],
            "ok": True,
            "status": "ok",
            "phase": phase,
            "terminal": False,
            "allowed_actions": ["select", "stop"],
            "_host_state": state,
            "_host_state_hash": canonical_sha256(state),
        }

    def test_v11_uses_node_entry_sequence_while_v10_contract_remains_frozen(self) -> None:
        self.assertTrue(controlled_contract_policy(CONTRACT_VERSION)["causal_receipt_order"])
        self.assertFalse(
            controlled_contract_policy(PRIOR_TASK_COMPLETION_CONTRACT_VERSION)[
                "causal_receipt_order"
            ]
        )
        captured: dict[str, str] = {}

        def fake_fetch(_conn, query, _params):
            captured["query"] = query
            return [
                {
                    "invocation_id": "later-causal-entry",
                    "causal_entry_seq": 9,
                    "causal_entry_type": "message",
                    "tool_batch_size": 1,
                    "tool_batch_index": 0,
                }
            ]

        with (
            patch(
                "app.services.agent_tool_causal_order_service.get_settings",
                return_value=SimpleNamespace(agent_runtime_pg_schema="agent_runtime"),
            ),
            patch(
                "app.services.agent_tool_causal_order_service.fetch_all",
                side_effect=fake_fetch,
            ),
        ):
            rows = causally_ordered_tool_rows(
                object(), run_id="run-1", attempt_id="attempt-1"
            )
        self.assertEqual("later-causal-entry", rows[0]["invocation_id"])
        self.assertIn("entry.seq", captured["query"])
        self.assertIn("ORDER BY entry.seq", captured["query"])
        self.assertNotIn("ORDER BY invocation.created_at", captured["query"])

    def test_missing_causal_entry_fails_closed(self) -> None:
        with (
            patch(
                "app.services.agent_tool_causal_order_service.get_settings",
                return_value=SimpleNamespace(agent_runtime_pg_schema="agent_runtime"),
            ),
            patch(
                "app.services.agent_tool_causal_order_service.fetch_all",
                return_value=[{
                    "invocation_id": "orphan",
                    "causal_entry_seq": None,
                    "causal_entry_type": None,
                    "tool_batch_size": 1,
                    "tool_batch_index": 0,
                }],
            ),
        ):
            with self.assertRaisesRegex(
                AgentToolCausalOrderError, "agent_tool_causal_order_invalid"
            ):
                causally_ordered_tool_rows(
                    object(), run_id="run-1", attempt_id="attempt-1"
                )

    def test_recovery_keeps_newest_causal_state_when_timestamps_would_disagree(self) -> None:
        older = self._persisted_nonterminal_result(phase="query", marker="older")
        newer = self._persisted_nonterminal_result(phase="read", marker="newer")
        causal_rows = [
            {
                "invocation_id": "older-created-later",
                "status": "succeeded",
                "effect_committed": True,
                "result_json": older,
            },
            {
                "invocation_id": "newer-created-earlier",
                "status": "succeeded",
                "effect_committed": True,
                "result_json": newer,
            },
        ]
        invocation = {
            "run_id": "run-1",
            "attempt_id": "attempt-1",
            "invocation_id": "current",
        }
        with patch(
            "app.services.agent_tool_causal_order_service.causally_ordered_tool_rows",
            return_value=causal_rows,
        ):
            recovered = _prior_results(
                object(), invocation, controlled_contract_policy(CONTRACT_VERSION)
            )
        self.assertEqual(["older", "newer"], [row["_host_state"]["marker"] for row in recovered])
        self.assertEqual("read", recovered[-1]["_host_state"]["phase"])

    def test_verified_table_row_is_readable_and_structural_tampering_is_rejected(self) -> None:
        exact = SimpleNamespace(
            doc_id="doc-1",
            active_parse_run_id="parse-1",
            active_projection_id="projection-1",
            retrieval_tier="canonical",
        )
        # dataclasses.asdict requires a dataclass-shaped instance in production;
        # this fixture mirrors it with the actual contract class fields.
        from app.services.document_version_scope_service import CanonicalDocumentScope

        exact = CanonicalDocumentScope(
            doc_id="doc-1",
            active_parse_run_id="parse-1",
            active_projection_id="projection-1",
            retrieval_tier="canonical",
        )
        text = "表1｜儿童用法｜体重23 kg：每次60 mg，每日2次，疗程5日。｜脚注：仅适用于1岁及以上儿童。"
        structural = {
            "unit_kind": "table_row",
            "table_id": "table-1",
            "row_id": "row-2",
            "cell_ids": ["cell-a", "cell-b"],
            "row_index": 2,
            "page_no": 6,
            "paired_structure_kind": "html",
            "paired_structure_hash": _sha("<table>...</table>"),
            "linearization_hash": _sha(text),
            "structure_hydration_status": "exact",
        }
        context = bind_controlled_excerpt_publication({
            "context_type": "document_source_qa",
            "source_document_id": "doc-1",
            "document_title": "儿童用药指南.pdf",
            "parse_run_id": "parse-1",
            "retrieval_projection_id": "projection-1",
            "source_file_id": "file-1",
            "source_file_sha256": _sha("file"),
            "document_ir_hash": _sha("ir"),
            "medical_evidence_contract": {
                "schema_version": "medical-document-evidence-contract/v1",
                "supported_source_types": ["paragraph", "table_row"],
                "source_explicit_dosage": True,
                "patient_specific_decisions": False,
                "patient_applicability": "not_evaluated",
            },
        })
        row = {
            "kb_chunk_id": "chunk-1",
            "source_unit_id": "unit-1",
            "paragraph_id": "table:table-1:row:row-2:window:1",
            "evidence_text": text,
            "evidence_text_hash": _sha(text),
            "page_no": 6,
            "source_unit_type": "table_row",
            "semantic_parent_id": None,
            "child_order_in_parent": 2,
            "section_path_json": ["用法用量"],
            "structural_ref": structural,
        }
        candidate = _candidate_from_row(
            context=context, exact=exact, row=row, unit_ref="ref-1"
        )
        with patch(
            "app.services.document_source_reading_service._validate_query_receipt"
        ):
            read = prepare_query_read(
                question="23 kg儿童原文剂量是什么？",
                candidates=[candidate], retrieval_meta={}, context=context,
                budget=ReadingBudget(max_total_bytes=24_000, max_actions=7),
                supported_source_types={"paragraph", "table_row"},
            )
        # The query receipt validator is independently covered; use the Host
        # validator directly here to isolate the table publication contract.
        self.assertEqual("table_row", candidate["source_type"])
        self.assertEqual([candidate], read["citeable_units"])
        excerpt = _validate_full_unit(context, candidate)
        self.assertEqual("table_row", excerpt["source_type"])
        tampered = {**candidate, "structural_ref": {**structural, "row_id": "row-3"}}
        with self.assertRaisesRegex(ValueError, "document_source_excerpt_unit_invalid"):
            _validate_full_unit(context, tampered)

    def test_table_row_commit_revalidation_requires_medical_contract(self) -> None:
        from app.services.document_version_scope_service import CanonicalDocumentScope

        text = "表2｜成人剂量｜每次20 mg，每日1次。"
        structural = {
            "unit_kind": "table_row",
            "table_id": "table-2",
            "row_id": "row-1",
            "cell_ids": ["cell-1", "cell-2"],
            "row_index": 1,
            "page_no": 7,
            "paired_structure_kind": "html",
            "paired_structure_hash": _sha("<table>dose</table>"),
            "linearization_hash": _sha(text),
            "structure_hydration_status": "exact",
        }
        base_context = {
            "context_type": "document_source_qa",
            "source_document_id": "doc-2",
            "document_title": "剂量共识.pdf",
            "parse_run_id": "parse-2",
            "retrieval_projection_id": "projection-2",
            "source_file_id": "file-2",
            "source_file_sha256": _sha("file-2"),
            "document_ir_hash": _sha("ir-2"),
        }
        medical_context = {
            **base_context,
            "medical_evidence_contract": {
                "schema_version": "medical-document-evidence-contract/v1",
                "supported_source_types": ["paragraph", "table_row"],
                "source_explicit_dosage": True,
                "patient_specific_decisions": False,
                "patient_applicability": "not_evaluated",
            },
        }
        exact = CanonicalDocumentScope(
            doc_id="doc-2",
            active_parse_run_id="parse-2",
            active_projection_id="projection-2",
            retrieval_tier="canonical",
        )
        row = {
            "kb_chunk_id": "chunk-2",
            "source_unit_id": "unit-2",
            "paragraph_id": "table:table-2:row:row-1:window:1",
            "evidence_text": text,
            "evidence_text_hash": _sha(text),
            "page_no": 7,
            "source_unit_type": "table_row",
            "semantic_parent_id": None,
            "child_order_in_parent": 1,
            "section_path_json": ["成人用法"],
            "structural_ref": structural,
        }
        candidate = _candidate_from_row(
            context=medical_context, exact=exact, row=row, unit_ref="ref-2"
        )
        excerpt = {
            "unit_ref": "ref-2",
            "chunk_id": "chunk-2",
            "source_unit_id": "unit-2",
            "page_no": 7,
            "locator": candidate["paragraph_id"],
            "text": text,
            "content_hash": _sha(text),
            "source_type": "table_row",
            "structural_ref": structural,
        }

        resolved = SimpleNamespace(
            denied_requested_ids=(),
            canonical_scopes=(exact,),
            authorization_scope_hash="scope-2",
            authoritative_doc_title=lambda _doc_id: "剂量共识.pdf",
        )

        def resolve(_conn, _authorization_context, _requested_scope):
            return resolved

        def fetch(_conn, _resolved, _exact, _chunk_ids):
            return [row]

        revalidate_publication_excerpts(
            object(), context=medical_context, authorization_context=object(),
            excerpts=[excerpt], resolve_fn=resolve, fetch_fn=fetch,
        )
        with self.assertRaisesRegex(
            DocumentSourceReadingError, "commit_source_unit_changed"
        ):
            revalidate_publication_excerpts(
                object(), context=base_context, authorization_context=object(),
                excerpts=[excerpt], resolve_fn=resolve, fetch_fn=fetch,
            )


if __name__ == "__main__":
    unittest.main()
