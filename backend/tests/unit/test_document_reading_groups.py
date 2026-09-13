"""Deterministic source/view contracts; not a model or medical quality test."""
import copy
import json
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from app.services.document_distillation_scope import canonical_hash
from app.services.document_reading_group_service import (
    READING_GROUP_POLICY, build_reading_groups, joined_model_units, text_hash, validate_reading_groups,
)
from app.services.document_retrieval_projection_service import (
    build_document_retrieval_projection_v3, validate_document_retrieval_projection_v3, _projection_v3_hash_payload,
)
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services import document_source_reading_service as reading
from backend.tests.unit.test_document_source_reading_service import _resolver, _scope, _query_meta
from backend.tests.unit.test_document_source_quote_publication_service import _base_context
from app.services.document_source_quote_publication_service import bind_controlled_excerpt_publication


def source_fixture():
    blocks = []
    for index, text in enumerate(("如果完成评估仍有异常，还", "应进一步检查。😀"), 1):
        receipt = {"status": "verified", "repair_contract_version": "source_fragment_repair/v2",
                   "repair_kind": "page_continuation", "fragment_index": index, "fragment_count": 2,
                   "source_fragment_coverage_status": "complete", "source_file_sha256": "f" * 64,
                   "source_item_parser_text_hash": text_hash("完整解析项"), "parser_text_hash": text_hash(text),
                   "page_no": index, "bbox": [1, 2, 3, 4], "source_heading_label": None,
                   "source_heading_label_kind": None}
        blocks.append({"block_id": f"b{index}", "page_no": index, "page_order_index": 1, "order_index": index,
                       "text": text, "text_hash": text_hash(text), "block_hash": canonical_hash([index, text]),
                       "block_kind": "paragraph", "role_hint": "body", "source_item_id": "item-1",
                       "bbox": receipt["bbox"], "source_boundary_status": "verified", "source_boundary_receipt": receipt})
    ir = {"schema_version": "document_ir/v3", "source_id": "doc-1", "parse_run_id": "parse-1",
          "source_file_sha256": "f" * 64, "blocks": blocks, "tables": [], "table_rows": [], "table_cells": [], "figures": []}
    ir["ir_hash"] = canonical_hash(ir)
    annotation = build_document_structure_annotation(ir, source_document_id="doc-1", parse_run_id="parse-1", annotation_id="annotation-1")
    projection = build_document_retrieval_projection_v3(ir, annotation, source_document_id="doc-1", parse_run_id="parse-1",
        projection_id="projection-1", embedding_identity={"model": "test", "revision": "v1", "dimension": 8})
    return ir, annotation, projection


def model_units(projection):
    group = projection["reading_groups"][0]
    return [{"unit_ref": "ref-" + chunk["chunk_id"], "page_no": chunk["page_no"], "locator": chunk["paragraph_id"],
             "text": chunk["evidence_text"], "reading_group": group, "reading_group_chunk_id": chunk["chunk_id"]}
            for chunk in projection["chunks"]]


def reading_fixture():
    ir, _, projection = source_fixture()
    context = bind_controlled_excerpt_publication({**_base_context(), "document_title": "同名指南.pdf",
        "source_file_sha256": ir["source_file_sha256"], "document_ir_hash": ir["ir_hash"]})
    rows = [{"kb_chunk_id": c["chunk_id"], "source_unit_type": "paragraph", **c} for c in projection["chunks"]]
    rows = [{**r, "evidence_text": r["text"]} for r in rows]
    return ir, projection, context, rows


def native_review_fixture():
    from app.services.document_source_limited_explanation_service import build_explanation_candidate, build_isolated_review_context
    ir, projection, context, rows = reading_fixture()
    exact = _scope().canonical_scopes[0]
    units = [reading._candidate_from_row(context=context, exact=exact, row=row, unit_ref=f"unit-{i}") for i, row in enumerate(rows, 1)]
    for unit in units:
        unit["reading_group"] = projection["reading_groups"][0]
    candidate = build_explanation_candidate(question="评估后怎样处理？", segments=[{
        "text": "完成评估仍有异常时，应进一步检查。", "evidence_refs": [u["candidate_id"] for u in units]}], read_units=units)
    review = build_isolated_review_context(context=context, question="评估后怎样处理？", candidate=candidate,
        read_units=units, revision_index=0, include_read_workset=True, tool_contract_version="default-agent-controlled-excerpt-tool/v21")
    return review, units


class ReadingGroupAccessTest(unittest.TestCase):
    def setUp(self):
        self.ir, self.projection, self.context, self.rows = reading_fixture()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("app.core.database.fetch_one", return_value={"source_document_id": "doc-1", "parse_run_id": "parse-1"}))
        self.stack.enter_context(patch("app.services.document_ir_repository_service.load_document_ir_view", return_value={"document_ir": self.ir}))
        self.load_projection = self.stack.enter_context(patch("app.services.document_retrieval_projection_repository_service.load_retrieval_projection", return_value=self.projection))
        self.stack.enter_context(patch("app.services.document_retrieval_gateway.open_canonical_children",
            side_effect=lambda conn, *, resolved_scope, exact_scope, chunk_ids: self.fetch(conn, resolved_scope, exact_scope, chunk_ids)))
        self.auth = SimpleNamespace(session_id="session-1")

    def fetch(self, _conn, _resolved, _exact, ids):
        return copy.deepcopy([r for r in self.rows if r["kb_chunk_id"] in ids])

    def seed(self, index):
        return reading._candidate_from_row(context=self.context, exact=_scope().canonical_scopes[0], row=self.rows[index], unit_ref="seed")

    def query(self, indexes, budget=None, max_units=5):
        seeds = [self.seed(i) for i in indexes]
        return reading.prepare_query_read(conn=object(), authorization_context=self.auth, context=self.context,
            question="评估", candidates=seeds, retrieval_meta=_query_meta("评估", seeds), budget=budget or reading.ReadingBudget(),
            resolve_fn=_resolver, fetch_fn=self.fetch, max_units=max_units)

    def test_either_hit_returns_same_group_and_double_hit_is_not_duplicated(self):
        results = [self.query(indexes)["citeable_units"] for indexes in ([0], [1], [0, 1])]
        for units in results:
            self.assertEqual([u["text"] for u in units], [r["text"] for r in self.rows])
            self.assertEqual(len(units), 2)
            self.assertTrue(all("reading_group" in u for u in units))

    def test_actual_postgres_text_source_ref_uses_same_group_path(self):
        expected = self.query([1])["citeable_units"]
        for row in self.rows:
            row["source_ref"] = json.dumps(row["source_ref"], ensure_ascii=False)
        actual = self.query([1])["citeable_units"]
        self.assertEqual(actual, expected)
        for bad in ("broken-json", "[]", [], {"source_boundary_receipt": "broken"}):
            self.rows[0]["source_ref"] = bad
            with self.subTest(value=bad), self.assertRaisesRegex(ValueError, "open_source_ref_invalid"):
                self.seed(0)

    def test_atom_count_and_byte_budget_are_not_bypassed(self):
        self.assertEqual(self.query([0], max_units=1)["citeable_units"], [])
        total = sum(len(r["text"].encode()) for r in self.rows)
        short = self.query([1], reading.ReadingBudget(max_total_bytes=total - 1))
        self.assertEqual(short["citeable_units"], [])
        self.assertTrue(short["group_not_fully_read"])
        exact = self.query([1], reading.ReadingBudget(max_total_bytes=total))
        self.assertEqual(exact["consumed_bytes"], total)
        self.assertEqual(len(exact["citeable_units"]), 2)

    def test_missing_or_changed_peer_fails_closed(self):
        self.rows[1]["evidence_text"] = "篡改"
        with self.assertRaisesRegex(ValueError, "open_source_unit_invalid"):
            self.query([0])
        self.rows.pop()
        with self.assertRaisesRegex(ValueError, "reading_group_member_missing"):
            self.query([0])

    def test_acl_version_and_ir_changes_cannot_use_cached_members(self):
        for reason, scope in (("reading_permission_denied", _scope(denied=("doc-1",))), ("reading_version_changed", _scope(projection="changed"))):
            with self.subTest(reason=reason), patch.object(reading, "_resolve_bound_canonical_scope", side_effect=reading.DocumentSourceReadingError(reason)):
                with self.assertRaisesRegex(ValueError, reason):
                    self.query([0])
        self.context["document_ir_hash"] = "different"
        with self.assertRaisesRegex(ValueError, "reading_group_source_identity_invalid"):
            self.query([0])

    def test_open_both_refs_charges_group_once(self):
        scope = _scope()
        descriptors = []
        for row in self.rows:
            payload = reading._open_ref_payload(exact_scope=scope.canonical_scopes[0], scope_hash=scope.authorization_scope_hash,
                session_id="session-1", row=row)
            descriptors.append({"open_ref": reading._hash_payload(payload), "_host_identity": payload})
        for indexes in ([0], [1], [0, 1]):
            result = reading.open_bound_units(object(), context=self.context, authorization_context=self.auth,
                descriptors=descriptors, selected_open_refs=[descriptors[i]["open_ref"] for i in indexes], budget=reading.ReadingBudget(),
                resolve_fn=_resolver, fetch_fn=self.fetch)
            self.assertEqual(len(result["complete_units"]), 2)
            self.assertEqual(result["consumed_bytes"], sum(len(r["text"].encode()) for r in self.rows))

    def test_frozen_read_relation_is_rechecked(self):
        units = self.query([0])["citeable_units"]
        for i, u in enumerate(units): u["candidate_id"] = f"unit-{i}"
        reread = reading.revalidate_selected_query_units(object(), context=self.context, authorization_context=self.auth,
            selected_candidates=units, resolve_fn=_resolver, fetch_fn=self.fetch)
        self.assertEqual([u["candidate_id"] for u in reread], [u["candidate_id"] for u in units])
        units = copy.deepcopy(units)
        units[0]["reading_group"]["members"][0]["char_end"] += 1
        with self.assertRaisesRegex(ValueError, "reading_group_changed_after_delivery"):
            reading.revalidate_selected_query_units(object(), context=self.context, authorization_context=self.auth,
                selected_candidates=units, resolve_fn=_resolver, fetch_fn=self.fetch)

    def test_small_document_read_attaches_group_without_changing_count(self):
        seed = self.seed(1)
        result = reading.prepare_small_document_query_read(object(), context=self.context, authorization_context=self.auth,
            question="评估", candidates=[seed], retrieval_meta=_query_meta("评估", [seed]), budget=reading.ReadingBudget(),
            resolve_fn=_resolver, fetch_fn=lambda *_: self.rows)
        self.assertTrue(result["small_document_full_read"])
        self.assertEqual(len(result["citeable_units"]), 2)
        self.assertTrue(all(u.get("reading_group") for u in result["citeable_units"]))

    def test_browse_from_right_member_recovers_left_with_exact_source_binding(self):
        auth = SimpleNamespace(kind="user", actor_user_id="user-1", session_id="session-1", persisted_run_id="run-1")
        binding = reading.authorization_run_binding_id(auth)
        payload = reading._browse_cursor_payload(context=self.context, exact=_scope().canonical_scopes[0],
            authorization_binding_id=binding, after_chunk_order=0)
        descriptor = {"cursor_ref": reading._hash_payload(payload), "_host_identity": payload}
        result = reading.browse_bound_units(object(), context=self.context, authorization_context=auth,
            cursor_descriptors=[descriptor], selected_cursor_ref=descriptor["cursor_ref"], authorization_binding_id=binding,
            budget=reading.ReadingBudget(), resolve_fn=_resolver, fetch_fn=lambda *_: self.rows[1:])
        self.assertEqual([u["page_no"] for u in result["complete_units"]], [1, 2])

    def test_anchor_reads_group_once_in_both_directions(self):
        auth = SimpleNamespace(kind="user", actor_user_id="user-1", session_id="session-1", persisted_run_id="run-1")
        binding = reading.authorization_run_binding_id(auth)
        scope = _scope()
        payload = reading._open_ref_payload(exact_scope=scope.canonical_scopes[0], scope_hash=scope.authorization_scope_hash,
            session_id=binding, row=self.rows[1])
        descriptor = reading.issue_anchor_window(context=self.context,
            descriptor={"open_ref": reading._hash_payload(payload), "_host_identity": payload}, authorization_binding_id=binding)
        def browse(conn, *, resolved_scope, exact_scope, limit, after_chunk_order=-1, before_chunk_order=None):
            return [r for r in self.rows if (r["chunk_order"] < before_chunk_order if before_chunk_order is not None else r["chunk_order"] > after_chunk_order)][:limit]
        result = reading.browse_anchor_window(object(), context=self.context, authorization_context=auth,
            descriptor=descriptor, selected_cursor_ref=descriptor["cursor_ref"], authorization_binding_id=binding,
            budget=reading.ReadingBudget(), resolve_fn=_resolver, fetch_fn=self.fetch, browse_fn=browse)
        self.assertEqual([u["page_no"] for u in result["complete_units"]], [1, 2])
        self.assertEqual(result["consumed_bytes"], sum(len(r["text"].encode()) for r in self.rows))


class ReadingGroupTest(unittest.TestCase):
    def test_new_projection_build_and_ir_replay(self):
        ir, annotation, projection = source_fixture()
        self.assertEqual(projection["chunk_policy"]["reading_group_policy"], READING_GROUP_POLICY)
        self.assertEqual(len(projection["reading_groups"]), 1)
        validate_document_retrieval_projection_v3(projection, document_ir=ir, structure_annotation=annotation)

    def test_reject_unproved_or_incomplete_families(self):
        _, _, source = source_fixture()
        for case in ("missing", "reverse", "duplicate", "heading", "file", "source_hash", "page", "text", "window", "table", "other_document", "intervening_unit"):
            with self.subTest(case=case):
                p = copy.deepcopy(source)
                c = p["chunks"][-1]
                r = c["source_ref"]["source_boundary_receipt"]
                if case == "missing": p["chunks"].pop()
                elif case == "reverse": p["chunks"].reverse()
                elif case == "duplicate": p["chunks"][-1] = copy.deepcopy(p["chunks"][0])
                elif case == "heading": r["source_heading_label"] = "2"
                elif case == "file": r["source_file_sha256"] = "x" * 64
                elif case == "source_hash": r["source_item_parser_text_hash"] = text_hash("different")
                elif case == "page": c["page_no"] += 1
                elif case == "text": c["evidence_text"] += "invented"
                elif case == "window": c["window_count"] = 2
                elif case == "table": c["chunk_kind"] = "table_row"
                elif case == "intervening_unit": c["chunk_order"] += 1
                else: c["doc_id"] = "other"
                self.assertEqual(build_reading_groups(p), [])

    def test_tampered_group_cannot_be_resigned_as_projection(self):
        _, _, p = source_fixture()
        p["reading_groups"][0]["members"][0]["char_end"] += 1
        p["projection_hash"] = canonical_hash(_projection_v3_hash_payload(p))
        with self.assertRaisesRegex(ValueError, "reading_group_membership"):
            validate_document_retrieval_projection_v3(p)

    def test_parser_item_id_reuse_is_not_a_shared_source(self):
        _, _, p = source_fixture()
        other = copy.deepcopy(p["chunks"][0])
        other["chunk_id"] = "independent"
        other["source_ref"]["source_boundary_receipt"].pop("source_item_parser_text_hash")
        other["source_ref"]["source_boundary_receipt"]["fragment_count"] = 1
        p["chunks"].append(other)
        groups = build_reading_groups(p)
        self.assertEqual(len(groups), 1)
        self.assertNotIn("independent", [m["chunk_id"] for m in groups[0]["members"]])

    def test_ir_receipt_is_authority_not_relabelled_chunk(self):
        ir, _, p = source_fixture()
        ir["blocks"][1]["source_item_id"] = "different"
        with self.assertRaisesRegex(ValueError, "reading_group_ir_replay"):
            validate_reading_groups(p, document_ir=ir)

    def test_view_roundtrip_and_no_duplicate_text(self):
        _, _, p = source_fixture()
        units = model_units(p)
        view = joined_model_units(units)
        reading = view[0]["reading_unit"]
        self.assertFalse(reading["citable"])
        self.assertEqual(reading["text"], "".join(u["text"] for u in units))
        self.assertEqual(reading["human_review_status"], "not_established")
        for original, visible in zip(units, view):
            location = visible["text_location"]
            self.assertNotIn("text", visible)
            self.assertEqual(reading["text"][location["char_start"]:location["char_end"]], original["text"])
        self.assertEqual(sum("reading_unit" in u for u in view), 1)

    def test_repair_signature_preserves_relation_but_ignores_new_projection_ids(self):
        from app.services.canonical_ingest_service import _projection_content_signature
        ir, annotation, first = source_fixture()
        second = build_document_retrieval_projection_v3(ir, annotation, source_document_id="doc-1",
            parse_run_id="parse-1", projection_id="projection-2", embedding_identity=first["embedding_identity"])
        self.assertNotEqual(first["reading_groups"][0]["group_id"], second["reading_groups"][0]["group_id"])
        self.assertEqual(_projection_content_signature(first), _projection_content_signature(second))
        second["reading_groups"][0]["members"][0]["receipt_hash"] = "changed"
        self.assertNotEqual(_projection_content_signature(first), _projection_content_signature(second))

    def test_partial_group_is_explicit_not_synthesized(self):
        _, _, p = source_fixture()
        units = model_units(p)[1:]
        view = joined_model_units(units)
        self.assertEqual(view[0]["text"], units[0]["text"])
        self.assertEqual(view[0]["reading_status"], "group_not_fully_read")
        self.assertNotIn("reading_unit", view[0])

    def test_complete_group_clears_previous_partial_read_status(self):
        _, _, projection = source_fixture()
        units = model_units(projection)
        units[0]["reading_status"] = "group_not_fully_read"
        self.assertTrue(all("reading_status" not in u for u in joined_model_units(units)))

    def test_generator_and_reviewer_share_exact_text_and_source_spans(self):
        from app.services.agent_controlled_excerpt_tool_service import _public_units
        review, units = native_review_fixture()
        visible = _public_units(units, {"medical_document_evidence": True,
            "complete_evidence_model_view": True, "joined_reading_groups": True})
        reviewed = review["evidence_model_view"]["units"]
        for generator, reviewer in zip(visible, reviewed):
            for key in ("reading_unit", "text_location", "text", "unit_ref", "page_no", "locator"):
                self.assertEqual(generator.get(key), reviewer.get(key), key)

    def test_view_rejects_member_text_location_and_binding_changes(self):
        _, _, p = source_fixture()
        for field, value in (("text", "different"), ("page_no", 20), ("locator", "other")):
            units = model_units(p)
            units[1][field] = value
            with self.assertRaisesRegex(ValueError, "reading_group_source_span"):
                joined_model_units(units)


if __name__ == "__main__":
    unittest.main()
