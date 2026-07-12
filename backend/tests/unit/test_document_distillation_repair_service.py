from __future__ import annotations

import json
import unittest

from app.core.database import execute, fetch_one, get_conn
from app.services.document_distillation_repair_service import activate_repair_revision, create_repair_revision, decide_repair_revision, repair_review_authorized, stage_repair_revision
from app.services.knowledge_item_service import _preserve_existing_item_review_state, _upsert_capsule, _upsert_item, apply_knowledge_item_review_decisions, build_approved_source_grounding_candidates, compute_item_hash, compute_knowledge_staging_collection_hash_v3a1b1, utc_now_iso
from app.skills_runtime.structured_asset_provenance import quote_hash
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


class DocumentDistillationRepairServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_document_repair")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def setUp(self) -> None:
        now = utc_now_iso()
        self.collection_id = "repair-collection"
        self.case_id = "repair-case"
        self.ref = {"doc_id": "doc", "doc_title": "Guideline", "source_chunk_id": "chunk", "quote_text": "Exact evidence text.", "quote_hash": quote_hash("Exact evidence text."), "owner_type": "recommendation", "owner_id": "record", "paragraph_id": "p1", "source_type": "guideline"}
        with get_conn() as conn:
            execute(conn, "INSERT INTO knowledge_item_collections(collection_id,collection_name,domain,knowledge_scope,source_summary_json,status,stale,owner_user_id,created_at,updated_at) VALUES(%s,'Repair','pharmacy','document_distillation',%s,'in_review',false,'system',%s,%s)", (self.collection_id, json.dumps({"source_manifest_id": "manifest", "source_authority": "authority"}), now, now))
            _upsert_capsule(conn, {"capsule_id":"old-cap","collection_id":self.collection_id,"source_doc_id":"doc","source_doc_type":"guideline","source_title":"Guideline","page_no":1,"section":"S","source_chunk_id":"chunk","quote_text":self.ref["quote_text"],"quote_hash":self.ref["quote_hash"],"owner_type":"recommendation","owner_id":"record","paragraph_id":"p1","source_type":"guideline","retrieval_score":None,"evidence_grade":None,"detected_topics_json":"[]","extraction_status":"ok","review_status":"approved","quality_flags_json":"{}","created_at":now,"updated_at":now})
            item = {"item_id":"old-item","collection_id":self.collection_id,"source_doc_id":"doc","source_authority":"authority","source_manifest_id":"manifest","source_record_id":"record","stable_item_key":"stable","identity_quality":"source_record_id","domain":"pharmacy","knowledge_scope":"document_distillation","source_doc_type":"guideline","evidence_capsule_ids_json":json.dumps(["old-cap"]),"item_type":"recommendation","subject_json":"{}","claim_text":"Old claim","normalized_payload_json":"{}","applicability_json":"{}","condition_expression_json":"{}","required_facts_json":"[]","evidence_grade":None,"alert_level":None,"source_refs_json":json.dumps([self.ref]),"source_refs_hash":"sha256:oldrefs","max_execution_class":"support_only","usage_tags_json":"[]","runtime_projection_json":"{}","capability_match_json":"{}","intended_consumers_json":"[]","review_status":"approved","quality_flags_json":"{}","normalization_status":"partial","stale":False,"created_at":now,"updated_at":now}
            item["item_hash"] = compute_item_hash(item)
            _upsert_item(conn, item)
            execute(conn, "INSERT INTO chat_sessions(session_id,title,user_id,status,created_at,updated_at) VALUES('s','s','u','active',%s,%s)", (now,now))
            execute(conn, "INSERT INTO chat_messages(message_id,session_id,seq,role,message_type,content,created_at) VALUES('m','s',1,'assistant','text','x',%s)", (now,))
            execute(conn, "INSERT INTO document_distillation_remediation_cases(case_id,run_id,collection_id,chat_session_id,chat_message_id,case_type,status,item_ids_json,context_json,note,reported_by,created_at,updated_at) VALUES(%s,'run',%s,'s','m','knowledge_claim_incorrect','reported',%s,%s,'','u',%s,%s)", (self.case_id,self.collection_id,json.dumps(["old-item"]),json.dumps({"source_manifest_id":"manifest"}),now,now))
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            for table in ("document_distillation_repair_revisions", "document_distillation_remediation_cases", "chat_messages", "chat_sessions", "knowledge_items", "evidence_capsules", "knowledge_item_collections"):
                execute(conn, f"DELETE FROM {table}")
            conn.commit()

    def _insert_case(self, conn, case_id: str, case_type: str, item_ids: list[str]) -> None:
        now = utc_now_iso()
        execute(conn, "INSERT INTO document_distillation_remediation_cases(case_id,run_id,collection_id,chat_session_id,chat_message_id,case_type,status,item_ids_json,context_json,note,reported_by,created_at,updated_at) VALUES(%s,'run',%s,'s','m',%s,'reported',%s,%s,'','u',%s,%s)", (case_id,self.collection_id,case_type,json.dumps(item_ids),json.dumps({"source_manifest_id":"manifest"}),now,now))

    def test_deterministic_revision_stages_reviews_and_activates_atomically(self) -> None:
        second_ref = {**self.ref, "source_chunk_id":"chunk-2", "quote_text":"Second exact evidence.", "quote_hash":quote_hash("Second exact evidence.")}
        proposal = {"repair_type":"claim_repair","claim_text":"Corrected claim","source_refs":[self.ref, second_ref]}
        with get_conn() as conn:
            first = create_repair_revision(conn, case_id=self.case_id, proposal=proposal, user_id="author")
            second = create_repair_revision(conn, case_id=self.case_id, proposal={**proposal, "source_refs":list(reversed(proposal["source_refs"]))}, user_id="author")
            self.assertEqual(first["repair_revision_id"], second["repair_revision_id"])
            changed = create_repair_revision(conn, case_id=self.case_id, proposal={**proposal, "claim_text":"Semantically changed claim"}, user_id="author")
            self.assertNotEqual(first["repair_revision_id"], changed["repair_revision_id"])
            with self.assertRaisesRegex(ValueError, "repair_reviewer_not_independent"):
                decide_repair_revision(conn, first["repair_revision_id"], decision="approved", user_id="author")
            decide_repair_revision(conn, first["repair_revision_id"], decision="approved", user_id="reviewer")
            staged = stage_repair_revision(conn, first["repair_revision_id"], user_id="reviewer")
            replacement = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id=%s", (staged["replacement_item_id"],))
            self.assertTrue(replacement["stale"])
            self.assertTrue(repair_review_authorized(conn, replacement))
            self.assertFalse(repair_review_authorized(conn, {**replacement, "item_id":"other-item"}))
            self.assertFalse(repair_review_authorized(conn, {**replacement, "collection_id":"other-collection"}))
            self.assertFalse(repair_review_authorized(conn, {**replacement, "stable_item_key":"other-stable-key"}))
            forged = dict(replacement); forged["quality_flags_json"] = json.dumps({"repair_revision_id":changed["repair_revision_id"]})
            execute(conn, "UPDATE knowledge_items SET quality_flags_json=%s WHERE item_id=%s", (forged["quality_flags_json"], replacement["item_id"]))
            blocked = apply_knowledge_item_review_decisions(conn, {"collection_id":self.collection_id,"source_manifest_id":"manifest","decisions":[{"item_id":replacement["item_id"],"decision":"approved"}]}, dry_run=True)
            self.assertEqual("item_stale", blocked["blocked"][0]["reason"])
            execute(conn, "UPDATE knowledge_items SET quality_flags_json=%s WHERE item_id=%s", (replacement["quality_flags_json"], replacement["item_id"]))
            approved = apply_knowledge_item_review_decisions(conn, {"collection_id":self.collection_id,"source_manifest_id":"manifest","decisions":[{"item_id":replacement["item_id"],"decision":"approved"}]}, dry_run=False)
            self.assertEqual(1, approved["applied_count"])
            before_candidates = build_approved_source_grounding_candidates(conn, self.collection_id, query="", limit=10)
            self.assertNotIn(replacement["item_id"], {row["item_id"] for row in before_candidates})
            execute(conn, "UPDATE knowledge_items SET claim_text='drifted' WHERE item_id=%s", (replacement["item_id"],))
            with self.assertRaisesRegex(ValueError, "repair_item_hash_mismatch"):
                activate_repair_revision(conn, first["repair_revision_id"], user_id="reviewer")
            execute(conn, "UPDATE knowledge_items SET claim_text='Corrected claim' WHERE item_id=%s", (replacement["item_id"],))
            before_hash = fetch_one(conn, "SELECT content_hash FROM knowledge_item_collections WHERE collection_id=%s", (self.collection_id,))["content_hash"]
            result = activate_repair_revision(conn, first["repair_revision_id"], user_id="reviewer", expected_proposal_hash=first["proposal_hash"], expected_item_hash=replacement["item_hash"], expected_source_refs_hash=replacement["source_refs_hash"])
            self.assertEqual("activated", result["status"])
            replay = activate_repair_revision(conn, first["repair_revision_id"], user_id="reviewer")
            self.assertTrue(replay["idempotent"])
            old = fetch_one(conn, "SELECT stale FROM knowledge_items WHERE item_id='old-item'")
            new = fetch_one(conn, "SELECT stale,review_status FROM knowledge_items WHERE item_id=%s", (replacement["item_id"],))
            case = fetch_one(conn, "SELECT status FROM document_distillation_remediation_cases WHERE case_id=%s", (self.case_id,))
            self.assertTrue(old["stale"])
            self.assertFalse(new["stale"])
            self.assertEqual("approved", new["review_status"])
            self.assertEqual("resolved", case["status"])
            base_reimport_row = {"review_status":"pending", "stale":False}
            _preserve_existing_item_review_state(base_reimport_row, {"review_status":"approved", "stale":old["stale"]})
            self.assertEqual({"review_status":"approved", "stale":True}, base_reimport_row)
            self.assertNotEqual(before_hash, result["content_hash"])
            rows = conn.execute("SELECT * FROM knowledge_items WHERE collection_id=%s ORDER BY item_id", (self.collection_id,)).fetchall()
            capsules = conn.execute("SELECT * FROM evidence_capsules WHERE collection_id=%s ORDER BY capsule_id", (self.collection_id,)).fetchall()
            summary = json.loads(fetch_one(conn, "SELECT source_summary_json FROM knowledge_item_collections WHERE collection_id=%s", (self.collection_id,))["source_summary_json"])
            self.assertEqual(result["content_hash"], compute_knowledge_staging_collection_hash_v3a1b1(summary, [dict(row) for row in capsules], [dict(row) for row in rows]))
            after_candidates = build_approved_source_grounding_candidates(conn, self.collection_id, query="", limit=10)
            self.assertIn(replacement["item_id"], {row["item_id"] for row in after_candidates})
            self.assertNotIn("old-item", {row["item_id"] for row in after_candidates})
            with self.assertRaises(Exception):
                with conn.transaction():
                    execute(conn, "UPDATE knowledge_items SET stale=false WHERE item_id='old-item'")
            conn.rollback()
        with get_conn() as conn:
            old = fetch_one(conn, "SELECT stale FROM knowledge_items WHERE item_id='old-item'")
            replacement = fetch_one(conn, "SELECT item_id FROM knowledge_items WHERE item_id LIKE 'workbench_item_%%'")
            revision = fetch_one(conn, "SELECT repair_revision_id FROM document_distillation_repair_revisions WHERE case_id=%s", (self.case_id,))
            self.assertFalse(old["stale"])
            self.assertIsNone(replacement)
            self.assertIsNone(revision)

    def test_omission_derives_source_anchored_key_and_cannot_supersede_existing_item(self) -> None:
        with get_conn() as conn:
            self._insert_case(conn, "missing-case", "missing_knowledge", [])
            revision = create_repair_revision(conn, case_id="missing-case", proposal={"repair_type":"omission","claim_text":"Missing claim","item_type":"recommendation","source_refs":[self.ref]}, user_id="author")
            self.assertTrue(revision["target_stable_item_key"].startswith("repair_stable_"))
            decide_repair_revision(conn, revision["repair_revision_id"], decision="approved", user_id="reviewer")
            staged = stage_repair_revision(conn, revision["repair_revision_id"], user_id="reviewer")
            replacement = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id=%s", (staged["replacement_item_id"],))
            apply_knowledge_item_review_decisions(conn, {"collection_id":self.collection_id,"source_manifest_id":"manifest","decisions":[{"item_id":replacement["item_id"],"decision":"approved"}]}, dry_run=False)
            execute(conn, "UPDATE knowledge_items SET stable_item_key=%s WHERE item_id='old-item'", (revision["target_stable_item_key"],))
            with self.assertRaisesRegex(ValueError, "repair_omission_stable_key_collision"):
                activate_repair_revision(conn, revision["repair_revision_id"], user_id="reviewer")
            conn.rollback()

    def test_citation_repair_is_a_reviewed_replacement_not_an_in_place_mutation(self) -> None:
        with get_conn() as conn:
            self._insert_case(conn, "citation-case", "citation_mismatch", ["old-item"])
            new_ref = {**self.ref, "source_chunk_id":"corrected-chunk", "quote_text":"Corrected exact evidence.", "quote_hash":quote_hash("Corrected exact evidence.")}
            revision = create_repair_revision(conn, case_id="citation-case", proposal={"repair_type":"citation_repair","source_refs":[new_ref]}, user_id="author")
            decide_repair_revision(conn, revision["repair_revision_id"], decision="approved", user_id="reviewer")
            staged = stage_repair_revision(conn, revision["repair_revision_id"], user_id="reviewer")
            replacement = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id=%s", (staged["replacement_item_id"],))
            self.assertNotEqual("old-item", replacement["item_id"])
            self.assertEqual("Old claim", replacement["claim_text"])
            self.assertTrue(replacement["stale"])
            self.assertEqual("corrected-chunk", json.loads(replacement["source_refs_json"])[0]["source_chunk_id"])
            conn.rollback()
