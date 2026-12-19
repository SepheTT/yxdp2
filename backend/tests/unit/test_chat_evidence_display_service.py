import copy
import json
import hashlib
from pathlib import Path
import random
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from app.services import chat_evidence_display_service as service
from app.services.chat_message_adapter import core_to_ui_messages


FIXTURE = Path(__file__).parents[1] / "fixtures/chat_evidence_reading_lprd.json"


def fixture():
    value = json.loads(FIXTURE.read_text())
    resources = {}
    for entry in value["resources"]:
        resources[tuple(entry["identity"])] = ({
            "_chunks": {x["chunk_id"]: x for x in entry["chunks"]},
            "_parents": {x["semantic_parent_id"]: x for x in entry["parents"]},
        }, entry["ir"])
    return value, resources


class EvidenceOrganizationTests(unittest.TestCase):
    def setUp(self):
        self.data, self.resources = fixture()
        self.pub = self.data["publication"]

    def project(self):
        return service.organize_publication(self.pub, self.data["message_id"], self.resources)

    def test_original_four_groups_exact_nine_refs_and_continuation(self):
        before = copy.deepcopy(self.pub)
        output = self.project()
        self.assertEqual(output, self.data["expected"])
        self.assertEqual([g["label"] for g in output["groups"]], ["小节 6.3.2", "小节 6.3.4", "小节 6.3.5", "小节 6.3.6"])
        self.assertEqual([len(g["items"]) for g in output["groups"]], [1, 2, 3, 3])
        self.assertEqual(output["groups"][2]["items"][-1]["relation"], "continuation")
        self.assertEqual(output["groups"][3]["items"][-1]["relation"], "continuous")
        self.assertEqual({e["source_ref"] for e in self.pub["excerpts"]}, {e["source_ref"] for g in output["groups"] for e in g["items"]})
        self.assertEqual(before, self.pub)
        self.assertNotIn('"text"', json.dumps(output))

    def test_shuffle_stability(self):
        expected = self.project()
        for seed in range(12):
            random.Random(seed).shuffle(self.pub["excerpts"])
            self.assertEqual(self.project(), expected)

    def test_table_sort_uses_original_row_not_window_ordinal(self):
        chunks = [{"page_no": 3, "page_order_index": 4, "unit_index": window, "window_index": window,
                   "source_ref": {"unit_kind": "table_row", "row_index": row}}
                  for row, window in [(4, 1), (1, 2), (2, 1), (1, 1)]]
        ordered = sorted(chunks, key=service._position)
        self.assertEqual([(x["source_ref"]["row_index"], x["window_index"]) for x in ordered], [(1, 1), (1, 2), (2, 1), (4, 1)])

    def test_missing_middle_fragment_does_not_claim_continuation(self):
        projection = next(iter(self.resources.values()))[0]
        for chunk in projection["_chunks"].values():
            receipt = chunk.get("source_ref", {}).get("source_boundary_receipt", {})
            if receipt.get("fragment_count") == 2:
                receipt["fragment_count"] = 3
        for block in next(iter(self.resources.values()))[1]["blocks"]:
            if block.get("source_boundary_receipt", {}).get("fragment_count") == 2:
                block["source_boundary_receipt"]["fragment_count"] = 3
        self.assertNotIn("continuation", [e["relation"] for g in self.project()["groups"] for e in g["items"]])

    def test_missing_window_marks_gap(self):
        projection = next(iter(self.resources.values()))[0]
        for chunk in projection["_chunks"].values():
            if chunk.get("window_index") == 2:
                chunk["char_start"] += 5
                chunk["source_ref"]["char_start"] += 5
                chunk["evidence_text"] = chunk["evidence_text"][5:]
                chunk["evidence_text_hash"] = "sha256:" + hashlib.sha256(chunk["evidence_text"].encode()).hexdigest()
                excerpt = next(e for e in self.pub["excerpts"] if e["chunk_id"] == chunk["chunk_id"])
                excerpt["text"] = chunk["evidence_text"]
                excerpt["content_hash"] = chunk["evidence_text_hash"]
        self.assertEqual(self.project()["groups"][3]["items"][-1]["relation"], "gap")

    def test_uncited_middle_unit_marks_gap_without_adding_text(self):
        self.pub["excerpts"] = [e for e in self.pub["excerpts"] if e["page_no"] != 11 or e["source_unit_id"] != "dsu_98bb56d3ce124f517f8f621e37a958ca"]
        output = self.project()
        self.assertEqual(output["groups"][2]["items"][-1]["relation"], "gap")
        self.assertEqual(sum(len(g["items"]) for g in output["groups"]), 8)

    def test_conflicting_parent_falls_back_locally(self):
        projection = next(iter(self.resources.values()))[0]
        chunk = projection["_chunks"][self.pub["excerpts"][0]["chunk_id"]]
        chunk["child_order_in_parent"] = 999
        output = self.project()
        self.assertEqual(sum(g["kind"] == "fallback" for g in output["groups"]), 1)
        self.assertEqual(sum(len(g["items"]) for g in output["groups"]), 9)

    def test_conflicting_column_order_cannot_be_sorted_by_reference_hash(self):
        chunks = next(iter(self.resources.values()))[0]["_chunks"]
        first = chunks[self.pub["excerpts"][0]["chunk_id"]]
        other = chunks[self.pub["excerpts"][1]["chunk_id"]]
        other["page_no"] = first["page_no"]
        other["page_order_index"] = first["page_order_index"]
        block = next(b for b in next(iter(self.resources.values()))[1]["blocks"] if b["block_id"] == other["source_ref"]["block_id"])
        block["page_order_index"] = first["page_order_index"]
        self.assertEqual(sum(g["kind"] == "fallback" for g in self.project()["groups"]), 2)

    def test_exact_source_hash_failure_is_local(self):
        self.pub["excerpts"][0]["content_hash"] = "tampered"
        self.assertEqual(sum(g["kind"] == "fallback" for g in self.project()["groups"]), 1)

    def _source_chunk_fixture(self):
        excerpt = self.pub["excerpts"][0]
        document = excerpt["document"]
        projection, ir = self.resources[service.document_key(document)]
        chunk = projection["_chunks"][excerpt["chunk_id"]]
        return excerpt, document, projection, ir, chunk

    def test_source_chunk_accepts_matching_source_item_id(self):
        excerpt, document, projection, ir, chunk = self._source_chunk_fixture()
        self.assertTrue(chunk["source_ref"]["source_item_id"])
        self.assertIs(service._source_chunk(excerpt, document, projection, ir), chunk)

    def test_source_chunk_accepts_missing_source_item_id(self):
        excerpt, document, projection, ir, chunk = self._source_chunk_fixture()
        del chunk["source_ref"]["source_item_id"]
        self.assertIs(service._source_chunk(excerpt, document, projection, ir), chunk)

    def test_source_chunk_rejects_forged_source_item_id(self):
        excerpt, document, projection, ir, chunk = self._source_chunk_fixture()
        chunk["source_ref"]["source_item_id"] = "forged"
        with self.assertRaisesRegex(ValueError, "^source_structure_replay_mismatch$"):
            service._source_chunk(excerpt, document, projection, ir)

    def test_different_version_same_title_same_text_cannot_merge(self):
        extra = copy.deepcopy(self.pub["excerpts"][0])
        extra["source_ref"] = "different-source"
        extra["document"]["parse_run_id"] = "different-parse"
        self.pub["excerpts"].append(extra)
        output = self.project()
        self.assertEqual(len(output["groups"]), 5)
        self.assertEqual(output["groups"][-1]["kind"], "fallback")

    def test_no_resources_keeps_all_refs_without_metadata(self):
        self.resources = {}
        output = self.project()
        self.assertEqual(len(output["groups"]), 9)
        self.assertTrue(all(g["kind"] == "fallback" for g in output["groups"]))

    def test_multi_publication_rows_do_not_merge_into_other_assistant(self):
        # Existing adapter shape validation is covered separately. Isolate ownership here.
        pub = {**self.pub, "body_markdown": "published"}
        rows = [{"message_id": name, "role": "assistant", "content": name, "message_type": "text"}
                for name in ["before", "owner", "after"]]
        rows[1]["artifact_json"] = {"composable_evidence_publications": [pub]}
        display = {**self.project(), "message_id": "owner"}
        with patch("app.services.chat_message_adapter._controlled_excerpts_from_artifact", side_effect=lambda x: [pub] if x else []):
            output = core_to_ui_messages(rows, evidence_display_lookup={"owner": [display, self.project()]})
        self.assertEqual([m["id"] for m in output], ["before", "owner", "after"])
        self.assertNotIn("evidenceDisplay", output[0])
        self.assertEqual(output[1]["evidenceDisplay"], [display])

    def test_acl_batch_is_restricted_to_requested_ids(self):
        from app.services.library_access_service import resolve_readable_doc_ids
        with patch("app.services.library_access_service.fetch_all", return_value=[]) as query:
            resolve_readable_doc_ids(object(), user_id="reader", is_admin=True, requested_doc_ids=["one", "one", "two"])
        sql, args = query.call_args.args[1:]
        self.assertIn("d.doc_id = ANY(%s)", sql)
        self.assertEqual(args[-1], ["one", "two"])
        with patch("app.services.library_access_service.fetch_all") as query:
            self.assertEqual(resolve_readable_doc_ids(object(), user_id="reader", requested_doc_ids=[]), [])
            query.assert_not_called()

    def test_loader_uses_persisted_owner_not_missing_core_runtime_ref_and_reuses_artifacts(self):
        self.pub["status"] = "published"
        document = self.pub["excerpts"][0]["document"]
        rows = [{"message_id": mid, "role": "assistant", "artifact_json": {}} for mid in ["one", "two"]]
        contract = {"chat_session_id": "session", "document_context": {}}
        record = {"projection_id": document["projection_id"], "parse_run_id": document["parse_run_id"], "source_document_id": document["document_id"]}
        def query(conn, sql, args):
            if "FROM chat_messages" in sql:
                self.assertIn("m.session_id=%s AND m.message_id=ANY(%s)", sql)
                return [{"message_id": row["message_id"], "frozen_target_json": {}} for row in rows]
            return [record]
        with ExitStack() as stack:
            stack.enter_context(patch("app.services.chat_message_adapter._controlled_excerpts_from_artifact", return_value=[self.pub]))
            stack.enter_context(patch("app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract", return_value=None))
            stack.enter_context(patch("app.services.agent_controlled_excerpt_contract_service._validate_contract", return_value=contract))
            stack.enter_context(patch.object(service, "_validate_publication"))
            stack.enter_context(patch.object(service, "fetch_all", side_effect=query))
            acl = stack.enter_context(patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=[document["document_id"]]))
            ir = stack.enter_context(patch("app.services.document_ir_repository_service.load_document_ir_view", return_value={"document_ir": {
                "ir_hash": document["document_ir_hash"], "source_file_sha256": document["source_file_sha256"],
                "source_id": document["document_id"], "parse_run_id": document["parse_run_id"]}}))
            projection = stack.enter_context(patch("app.services.document_retrieval_projection_repository_service.load_retrieval_projection", side_effect=ValueError("artifact_hash_mismatch")))
            result = service.build_evidence_display_lookup(object(), rows, session_id="session", user_id="reader")
            self.assertEqual(set(result), {"one", "two"})
            self.assertEqual(ir.call_count, 1)
            self.assertEqual(projection.call_count, 1)
            self.assertTrue(all(g["kind"] == "fallback" for pubs in result.values() for p in pubs for g in p["groups"]))
            ir.reset_mock(); projection.reset_mock(); acl.return_value = []
            result = service.build_evidence_display_lookup(object(), rows, session_id="session", user_id="revoked")
            self.assertEqual(set(result), {"one", "two"})
            ir.assert_not_called(); projection.assert_not_called()

    def test_malformed_optional_artifact_does_not_break_ui(self):
        result = service.build_evidence_display_lookup(object(), [{"role": "assistant", "artifact_json": {"document_grounded_answer": "bad"}}], session_id="s", user_id="u")
        self.assertEqual(result, {})


if __name__ == "__main__":
    unittest.main()
