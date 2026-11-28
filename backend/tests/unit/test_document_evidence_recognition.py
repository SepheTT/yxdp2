"""Offline source-status contracts; review verdicts are supplied, not semantic Gold."""
import copy
import json
from pathlib import Path
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_evidence_status_service as status
from app.services import document_source_limited_explanation_service as limited
from app.services import document_source_quote_publication_service as quote
from app.services.agent_controlled_excerpt_tool_service import _public_units
from app.services.agent_controlled_excerpt_contract_service import controlled_contract_policy
from app.services.chat_message_adapter import _controlled_excerpt_from_artifact
from backend.tests.unit.test_document_source_quote_publication_service import _base_context
from backend.tests.unit.test_document_source_reading_service import _medical_context


def fixture():
    return json.loads((Path(__file__).parents[1] / "fixtures/chat_program_recognition_ppi.json").read_text())


def setup(multi=False):
    f = fixture()
    unit, doc = f["unit"], f["document"]
    unit["evidence_recognition"] = status.table_snapshot(unit, f["table"], f["row"], f["cells"])
    owner = {**_base_context(), **doc, "source_document_id": doc["document_id"],
             "library_file_id": doc["source_file_id"], "retrieval_projection_id": doc["projection_id"]}
    context = ({"context_type": quote.SCOPE_CONTEXT_TYPE, "scope_kind": "explicit_comparison",
                "documents": [owner, _base_context()], "document_count": 2, "collection_ids": []} if multi else owner)
    context = quote.bind_controlled_excerpt_publication(context)
    context["medical_evidence_contract"] = _medical_context()["medical_evidence_contract"]
    return context, unit


def publish(multi=False, complete=True, text="程序识别的表格列出了口服奥美拉唑相关适应症；表头及行列关系尚未经人工核验。"):
    context, unit = setup(multi)
    candidate = limited.build_explanation_candidate(question="奥美拉唑的适应症", segments=[{
        "text": text,
        "evidence_refs": [unit["candidate_id"]]}], read_units=[unit])
    review_context = limited.build_isolated_review_context(context=context, question="奥美拉唑的适应症",
        candidate=candidate, read_units=[unit], revision_index=0, include_read_workset=True,
        tool_contract_version="default-agent-controlled-excerpt-tool/v19")
    review = {"candidate_hash": review_context["candidate_hash"], "evidence_hash": review_context["evidence_hash"],
              "support_assessment": "complete", "task_completeness": "complete" if complete else "partial",
              "applicability_boundary": "within_source_scope", "segment_reviews": [{
                  "segment_id": "segment-1", "verdict": "supported", "evidence_refs": [unit["candidate_id"]]}]}
    result = limited.build_limited_explanation_result(context=context, candidate=candidate, review=review,
        selected_candidates=[unit], candidate_count=1, reading_trace={}, review_context=review_context)
    return context, unit, review_context, result


class RecognitionTests(unittest.TestCase):
    def test_snapshot_covers_verified_inherited_cells_without_claiming_human_review(self):
        f = fixture()
        inherited = 'inherited-merged-cell'
        f['unit']['structural_ref']['cell_ids'].append(inherited)
        f['cells'][inherited] = {'text': ''}
        snap = status.table_snapshot(f['unit'], f['table'], f['row'], f['cells'])
        self.assertEqual(f['unit']['structural_ref']['cell_ids'], snap['scope']['cell_ids'])
        self.assertIn(inherited, snap['empty_cell_ids'])
        self.assertEqual('unknown', snap['human_review'])
        status.validate_snapshot(snap, f['unit'], f['document'])
        del f['cells'][inherited]
        with self.assertRaisesRegex(ValueError, 'evidence_recognition_scope_invalid'):
            status.table_snapshot(f['unit'], f['table'], f['row'], f['cells'])

    def test_review_subset_prunes_unused_table_status_and_keeps_supported_notice(self):
        for multi in (False, True):
            with self.subTest(multi=multi):
                context, first = setup(multi)
                second = copy.deepcopy(first)
                second["candidate_id"] = "other-ref"
                second["evidence_recognition"]["empty_cell_ids"] = [second["structural_ref"]["cell_ids"][0]]
                units = [first, second]
                candidate = limited.build_explanation_candidate(question="核对条目", segments=[{
                    "text": "## 资料条目\n\n- 程序识别的内容。", "evidence_refs": [u["candidate_id"] for u in units]}], read_units=units)
                issued = limited.build_isolated_review_context(context=context, question="核对条目",
                    candidate=candidate, read_units=units, revision_index=0, include_read_workset=True)
                review = {"candidate_hash": issued["candidate_hash"], "evidence_hash": issued["evidence_hash"],
                    "support_assessment": "complete", "task_completeness": "complete",
                    "applicability_boundary": "within_source_scope", "segment_reviews": [{
                        "segment_id": "segment-1", "verdict": "supported", "evidence_refs": [first["candidate_id"]]}]}
                result = limited.build_limited_explanation_result(context=context, candidate=candidate,
                    review=review, selected_candidates=units, candidate_count=2, reading_trace={}, review_context=issued)
                publication = result["publication"]
                self.assertEqual("published", quote.validate_controlled_excerpt_result_for_commit(
                    result, context=context)["publication"]["status"])
                self.assertEqual([first["candidate_id"]], [e["unit_ref"] for e in publication["excerpts"]])
                ref = publication["excerpts"][0]["source_ref"]
                self.assertEqual({ref: first["evidence_recognition"]}, publication["evidence_status_by_source_ref"])
                self.assertIn(status.NOTICE, publication["body_markdown"])
                self.assertNotIn("表格引用 2", publication["body_markdown"])
                self.assertEqual(issued["evidence_hash"], publication["review"]["evidence_hash"])

    def test_search_scope_without_top_level_versions_matches_exact_open(self):
        f = fixture()
        unit = f["unit"]
        expected = status.table_snapshot(unit, f["table"], f["row"], f["cells"])
        search = {k: v for k, v in unit.items() if k not in {"parse_run_id", "projection_id"}}
        search["exact_evidence_scope"] = {
            "doc_id": unit["doc_id"], "active_parse_run_id": unit["parse_run_id"],
            "active_projection_id": unit["projection_id"],
        }
        before = copy.deepcopy(search)
        self.assertEqual(expected, status.table_snapshot(search, f["table"], f["row"], f["cells"]))
        self.assertEqual(before, search)

    def test_recognition_scope_missing_or_conflicting_fails_closed(self):
        f = fixture()
        for key, scoped_key in (("doc_id", "doc_id"), ("parse_run_id", "active_parse_run_id"),
                                ("projection_id", "active_projection_id")):
            for mode in ("missing", "conflicting"):
                with self.subTest(key=key, mode=mode):
                    candidate = copy.deepcopy(f["unit"])
                    if mode == "missing":
                        candidate.pop(key)
                        candidate.pop("exact_evidence_scope", None)
                    else:
                        candidate["exact_evidence_scope"] = {scoped_key: "different"}
                    with self.assertRaisesRegex(ValueError, "evidence_recognition_scope_invalid"):
                        status.table_snapshot(candidate, f["table"], f["row"], f["cells"])

    def test_gateway_hydrates_search_candidate_with_scope_only_versions(self):
        from app.services import document_retrieval_gateway as gateway
        f = fixture()
        unit = copy.deepcopy(f["unit"])
        expected = status.table_snapshot(unit, f["table"], f["row"], f["cells"])
        unit["exact_evidence_scope"] = {
            "doc_id": unit["doc_id"], "active_parse_run_id": unit.pop("parse_run_id"),
            "active_projection_id": unit.pop("projection_id"),
        }
        table = {**f["table"], "structure_html": "<table></table>",
                 "structure_html_hash": unit["structural_ref"]["paired_structure_hash"]}
        loaded = {"source_document_id": unit["doc_id"], "document_ir": {
            "tables": [table], "table_rows": [{**f["row"], "table_id": table["table_id"]}],
            "table_cells": [{**cell, "table_id": table["table_id"]} for cell in f["cells"].values()]}}
        candidates = [unit]
        with (patch.object(gateway, "load_document_ir_view", return_value=loaded),
              patch.object(gateway, "build_table_row_context", return_value={
                  "rendered_text": "row", "rendered_text_hash": status.text_hash("row")})):
            gateway._hydrate_structural_refs(object(), candidates)
        self.assertEqual(1, len(candidates))
        self.assertEqual(expected, candidates[0]["evidence_recognition"])
        self.assertNotIn("parse_run_id", candidates[0])

    def _gateway_table_row(self, *, extra_cell=False):
        f = fixture()
        unit = copy.deepcopy(f["unit"])
        unit["structural_ref"].pop("structure_hydration_status", None)
        row = {**f["row"], "table_id": f["table"]["table_id"]}
        cells = list(f["cells"].values())
        if extra_cell:
            extra = {**cells[0], "cell_id": "dcell_extra_not_in_ref"}
            row["cell_ids"] = [*row["cell_ids"], extra["cell_id"]]
            cells.append(extra)
        table = {**f["table"], "structure_html": "<table></table>",
                 "structure_html_hash": unit["structural_ref"]["paired_structure_hash"]}
        loaded = {"source_document_id": unit["doc_id"], "document_ir": {
            "tables": [table], "table_rows": [row],
            "table_cells": [{**cell, "table_id": table["table_id"]} for cell in cells]}}
        return unit, loaded

    def test_gateway_drops_row_with_unprovable_cell_scope_instead_of_failing(self):
        # The stored reference omits a cell which the exact row requires.
        from app.services import document_retrieval_gateway as gateway
        unit, loaded = self._gateway_table_row(extra_cell=True)
        candidates = [unit]
        with (patch.object(gateway, "load_document_ir_view", return_value=loaded),
              patch.object(gateway, "build_table_row_context", return_value={
                  "rendered_text": "row", "rendered_text_hash": status.text_hash("row")})):
            gateway._hydrate_structural_refs(object(), candidates)
        self.assertEqual([], candidates)

    def test_gateway_deadline_drops_unverifiable_row_but_keeps_verified_row(self):
        from app.services import document_retrieval_gateway as gateway
        good, good_ir = self._gateway_table_row()
        bad, bad_ir = self._gateway_table_row(extra_cell=True)
        interrupted = copy.deepcopy(good)
        for unit, name in ((bad, "bad"), (interrupted, "interrupted")):
            unit["chunk_id"] = name
            unit["parse_run_id"] = unit["exact_evidence_scope"]["active_parse_run_id"] = name + "-parse"
        candidates = [good, bad, interrupted]
        with patch.object(gateway, "load_document_ir_view", side_effect=[
            good_ir, bad_ir, gateway._RetrievalDeadlineExceeded("structure_hydration"),
        ]):
            try:
                gateway._hydrate_structural_refs(object(), candidates)
            except gateway._RetrievalDeadlineExceeded:
                gateway._drop_unhydrated_structural_candidates(candidates)
            else:
                self.fail("the final parse must interrupt hydration")
        self.assertEqual([good["chunk_id"]], [unit["chunk_id"] for unit in candidates])
        self.assertEqual("exact", good["structural_ref"]["structure_hydration_status"])
        self.assertIn("evidence_recognition", good)
        self.assertNotIn("structure_raw", good["structural_ref"])
        self.assertNotIn("evidence_recognition", bad)

    def test_gateway_does_not_swallow_unrelated_snapshot_value_error(self):
        from app.services import document_retrieval_gateway as gateway
        unit, loaded = self._gateway_table_row()
        with (patch.object(gateway, "load_document_ir_view", return_value=loaded),
              patch.object(status, "table_snapshot", side_effect=ValueError("unrelated snapshot failure")),
              self.assertRaisesRegex(ValueError, "unrelated snapshot failure")):
            gateway._hydrate_structural_refs(object(), [unit])

    def test_export_keeps_exact_status_note_and_still_checks_message_identity(self):
        from app.api.v1 import chat as api
        from fastapi import HTTPException
        context, _, _, result = publish(text="## 资料结论\n\n- **程序识别**的表格条目。\n- 保留必要限制。")
        publication = result["publication"]
        for same_body in (True, False):
            row = {"content": publication["body_markdown"] if same_body else "changed",
                   "artifact_json": json.dumps({"controlled_excerpt_publication": publication})}
            with (patch.object(api, "get_conn", return_value=nullcontext(object())),
                  patch.object(api, "_require_session_access"),
                  patch.object(api, "fetch_one", return_value=row),
                  patch.object(api, "_controlled_contract_for_message", return_value={"document_context": context}),
                  patch("app.services.document_source_reading_service.revalidate_publication_excerpts")):
                if same_body:
                    response = api.api_export_controlled_publication("s", "m", SimpleNamespace(user_id="u", role="user"))
                    self.assertEqual(publication["body_markdown"].encode(), response.body)
                    self.assertEqual(publication["publication_hash"], response.headers["x-publication-hash"])
                else:
                    with self.assertRaises(HTTPException):
                        api.api_export_controlled_publication("s", "m", SimpleNamespace(user_id="u", role="user"))

    def test_jsonb_key_order_does_not_reassign_row_limitations(self):
        context, unit = setup()
        second = copy.deepcopy(unit)
        second["candidate_id"] = "other-ref"
        second["evidence_recognition"]["empty_cell_ids"] = [second["structural_ref"]["cell_ids"][0]]
        excerpts = [quote._validate_full_unit(context, item) for item in (unit, second)]
        publication = quote._publication(context=context, status="published", excerpts=excerpts)
        reordered = json.loads(json.dumps(publication, sort_keys=True))
        quote._validate_publication(reordered, context=context)
        self.assertEqual(publication["body_markdown"], reordered["body_markdown"])
        self.assertIn("表格引用 2：存在空单元格", reordered["body_markdown"])

    def test_native_fixed_and_composable_tool_loops_accept_qualified_unreviewed_source(self):
        from backend.tests.unit.test_composable_candidate_reference_protocol import CandidateReferenceProtocolTests
        from app.services.agent_controlled_excerpt_contract_service import CONTRACT_VERSION
        from app.services.agent_runtime_contracts import canonical_sha256
        for composable in (False, True):
            f = CandidateReferenceProtocolTests().fixture("default-agent-composable-evidence-model-view/v19")
            context, unit = setup()
            f.base.context = context
            f.contract["document_context"] = context
            f.prior[0]["_host_state"]["read_units"] = [unit]
            f.prior[0]["_host_state_hash"] = canonical_sha256(f.prior[0]["_host_state"])
            frozen = f.invocation["frozen_target_json"]
            if composable:
                frozen["composable_qfo_contract_hash"] = canonical_sha256(f.contract)
            else:
                f.policy = controlled_contract_policy(CONTRACT_VERSION)
                f.contract.update(contract_version=CONTRACT_VERSION, mode=f.policy["mode"])
                frozen.pop("composable_qfo_contract")
                frozen.pop("composable_qfo_contract_hash")
                frozen["composable_qfo_enabled"] = False
                frozen["controlled_publication_contract"] = f.contract
                frozen["controlled_publication_contract_hash"] = canonical_sha256(f.contract)
                frozen["controlled_output_mode"] = "explanation"
                f.prior[0]["_host_state"]["delivery_mode"] = "explanation"
                f.prior[0]["_host_state_hash"] = canonical_sha256(f.prior[0]["_host_state"])
            issued = f.step({"action": "explain", "explanation_segments": [{
                "text": "程序识别的表格列有口服奥美拉唑；结构待人工核验。", "evidence_refs": [unit["candidate_id"]]}]})
            self.assertIn("reviewer_context", issued, issued)
            final = f.review(issued, complete=True)
            self.assertEqual("published", final["publication_result"]["publication"]["status"], final)
            self.assertIn("evidence_status_by_source_ref", final["publication_result"]["publication"])

    def test_original_persisted_unit_reaches_both_model_inputs_and_publication(self):
        for multi in (False, True):
            with self.subTest(multi=multi):
                context, unit, reviewed, result = publish(multi)
                generated = _public_units([unit], controlled_contract_policy("default-agent-composable-evidence-model-view/v19"))[0]
                visible = reviewed["evidence_model_view"]["units"][0]
                self.assertEqual(generated["evidence_recognition"], visible["evidence_recognition"])
                self.assertEqual("untrusted", visible["evidence_recognition"]["matrix_status"])
                self.assertIn("header_binding_unconfirmed", visible["evidence_recognition"]["issue_codes"])
                self.assertIn(status.POLICY, reviewed["system_prompt"])
                for rule in (
                    "do not duplicate that generic notice in the candidate",
                    "absence of a raw-table transcription is not missing support",
                    "Continue rejecting unsupported relationships",
                    "Unless the user explicitly requests transcription or structural explanation",
                ):
                    self.assertNotIn("recognition_policy", visible)
                    self.assertIn(rule, generated["recognition_policy"])
                    self.assertIn(rule, reviewed["system_prompt"])
                self.assertEqual(1, reviewed["review_execution"]["max_attempts"])
                publication = result["publication"]
                self.assertEqual(
                    "document-source-limited-explanation-publication/v" + ("15" if multi else "14"),
                    publication["schema_version"],
                )
                quote._validate_publication(publication, context=context)
                limited.validate_limited_explanation_publication(publication, context=context)
                self.assertEqual(1, publication["body_markdown"].count(status.NOTICE))
                self.assertEqual(unit["text"], publication["excerpts"][0]["text"])
                from app.services.document_source_public_view import publication_view

                self.assertEqual(
                    publication_view(publication),
                    _controlled_excerpt_from_artifact({"controlled_excerpt_publication": publication}),
                )
                plain = copy.deepcopy(unit); plain.pop("evidence_recognition")
                self.assertEqual(quote._validate_full_unit(context, plain)["source_ref"], publication["excerpts"][0]["source_ref"])

    def test_partial_is_still_rejected(self):
        with self.assertRaisesRegex(ValueError, "limited_explanation_not_supported"):
            publish(complete=False)

    def test_known_source_integrity_damage_cannot_support_a_claim_but_other_units_remain_usable(self):
        # Normal Host source-integrity detection, not an invented OCR defect
        # ledger or a claim that the system detects a visually missing plus.
        context, unit = setup()
        damaged = copy.deepcopy(unit)
        damaged["text"] = damaged["text"].replace("+", "-", 1)
        with self.assertRaisesRegex(ValueError, "document_source_excerpt_unit_invalid"):
            quote._validate_full_unit(context, damaged)
        self.assertEqual(unit["text"], quote._validate_full_unit(context, unit)["text"])

    def test_snapshot_drift_fails_commit_even_when_publication_hash_is_recomputed(self):
        from app.services import document_source_reading_service as reading
        from app.services.document_version_scope_service import CanonicalDocumentScope
        context, unit, _, result = publish()
        publication = result["publication"]
        scope = CanonicalDocumentScope(doc_id=unit["doc_id"], active_parse_run_id=unit["parse_run_id"], active_projection_id=unit["projection_id"])
        with (patch.object(reading, "_resolve_bound_canonical_scope", return_value=(object(), scope)),
              patch.object(reading, "_load_rows_by_chunk_ids", return_value={unit["chunk_id"]: {}}),
              patch.object(reading, "_candidate_from_row", return_value=unit)):
            reading.revalidate_publication_excerpts(object(), context=context, authorization_context=object(),
                excerpts=publication["excerpts"], evidence_status_by_source_ref=publication["evidence_status_by_source_ref"])
            changed = copy.deepcopy(publication["evidence_status_by_source_ref"])
            next(iter(changed.values()))["matrix_status"] = "trusted"
            with self.assertRaisesRegex(reading.DocumentSourceReadingError, "commit_source_unit_changed"):
                reading.revalidate_publication_excerpts(object(), context=context, authorization_context=object(),
                    excerpts=publication["excerpts"], evidence_status_by_source_ref=changed)

    def test_full_excerpt_new_version_and_old_core_remain_valid(self):
        for multi in (False, True):
            context, unit = setup(multi)
            excerpt = quote._validate_full_unit(context, unit)
            new = quote._publication(context=context, status="published", excerpts=[excerpt])
            quote._validate_publication(new, context=context)
            self.assertEqual("document-source-excerpt-publication/v" + ("13" if multi else "12"), new["schema_version"])
            core = status.validate_extension(new)
            before = copy.deepcopy(core)
            quote._validate_publication(core, context=context)
            self.assertEqual(before, core)
            self.assertNotIn("evidence_status_by_source_ref", core)

    def test_tamper_identity_review_and_hash_are_rejected(self):
        context, _, _, result = publish()
        original = result["publication"]
        for field, value in (("human_review", "verified"), ("matrix_status", "trusted"), ("review_receipts", ["auto-verified"])):
            changed = copy.deepcopy(original)
            next(iter(changed["evidence_status_by_source_ref"].values()))[field] = value
            with self.assertRaises(ValueError):
                quote._validate_publication(changed, context=context)
        for change in ("version", "row", "human", "missing", "text"):
            changed = copy.deepcopy(original)
            snap = next(iter(changed["evidence_status_by_source_ref"].values()))
            if change == "version": snap["scope"]["parse_run_id"] = "different-version"
            if change == "row": snap["scope"]["row_id"] = "other-row"
            if change == "human": snap["human_review"] = "verified"
            if change == "missing": changed["evidence_status_by_source_ref"] = {}
            if change == "text": changed["excerpts"][0]["text"] += "invented"
            changed["publication_hash"] = status.object_hash({k:v for k,v in changed.items() if k != "publication_hash"})
            with self.assertRaises(ValueError): quote._validate_publication(changed, context=context)
        self.assertEqual(original, result["publication"])

    def test_commit_carries_frozen_snapshot_to_exact_rereader(self):
        context, _, _, result = publish()
        with patch("app.services.document_source_reading_service.revalidate_publication_excerpts") as reader:
            accepted = quote.revalidate_controlled_excerpt_sources_for_commit(object(), result,
                context=context, authorization_context=object())
        self.assertEqual("published", accepted["publication"]["status"])
        self.assertEqual(result["publication"]["evidence_status_by_source_ref"], reader.call_args.kwargs["evidence_status_by_source_ref"])

    def test_empty_cells_are_disclosed_not_filled_or_treated_as_known_errors(self):
        f = fixture(); first = f["row"]["cell_ids"][0]
        f["cells"][first]["text"] = ""
        snap = status.table_snapshot(f["unit"], f["table"], f["row"], f["cells"])
        self.assertEqual([first], snap["empty_cell_ids"])
        self.assertEqual("unknown", snap["human_review"])
        self.assertEqual([], snap["review_receipts"])
        self.assertNotIn("known_error", json.dumps(snap))
        self.assertIn("不能据此补齐符号", status.recognition_note({"ref": snap}))


if __name__ == "__main__": unittest.main()
