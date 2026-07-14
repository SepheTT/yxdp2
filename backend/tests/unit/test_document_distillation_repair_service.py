from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.core.database import execute, fetch_one, get_conn
from app.services.document_distillation_repair_service import (
    activate_repair_revision,
    approve_and_activate_repair_revision,
    create_repair_revision,
    create_typed_repair_revision,
    decide_repair_revision,
    repair_review_authorized,
    resolve_remediation_case_after_repairs,
    stage_repair_revision,
    triage_remediation_case,
)
from app.services.document_distillation_pipeline import candidate_item_hash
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
            execute(conn, "INSERT INTO document_distillation_remediation_cases(case_id,run_id,collection_id,chat_session_id,chat_message_id,case_type,triage_action,status,item_ids_json,context_json,note,reported_by,created_at,updated_at) VALUES(%s,'run',%s,'s','m','knowledge_claim_incorrect','knowledge_repair','deferred_for_repair',%s,%s,'','u',%s,%s)", (self.case_id,self.collection_id,json.dumps(["old-item"]),json.dumps({"source_manifest_id":"manifest"}),now,now))
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            for table in ("document_distillation_repair_revisions", "document_distillation_remediation_cases", "chat_messages", "chat_sessions", "knowledge_items", "evidence_capsules", "knowledge_item_collections"):
                execute(conn, f"DELETE FROM {table}")
            conn.commit()

    def _insert_case(self, conn, case_id: str, case_type: str, item_ids: list[str]) -> None:
        now = utc_now_iso()
        execute(conn, "INSERT INTO document_distillation_remediation_cases(case_id,run_id,collection_id,chat_session_id,chat_message_id,case_type,triage_action,status,item_ids_json,context_json,note,reported_by,created_at,updated_at) VALUES(%s,'run',%s,'s','m',%s,'knowledge_repair','deferred_for_repair',%s,%s,'','u',%s,%s)", (case_id,self.collection_id,case_type,json.dumps(item_ids),json.dumps({"source_manifest_id":"manifest"}),now,now))

    def test_deterministic_revision_stages_reviews_and_activates_atomically(self) -> None:
        second_ref = {**self.ref, "source_chunk_id":"chunk-2", "quote_text":"Second exact evidence.", "quote_hash":quote_hash("Second exact evidence.")}
        proposal = {"repair_type":"claim_correction","target_item_id":"old-item","claim_text":"Corrected claim","source_refs":[self.ref, second_ref]}
        with get_conn() as conn:
            first = create_repair_revision(conn, case_id=self.case_id, proposal=proposal, user_id="author")
            second = create_repair_revision(conn, case_id=self.case_id, proposal={**proposal, "source_refs":list(reversed(proposal["source_refs"]))}, user_id="author")
            self.assertEqual(first["repair_revision_id"], second["repair_revision_id"])
            changed = create_repair_revision(conn, case_id=self.case_id, proposal={**proposal, "claim_text":"Semantically changed claim"}, user_id="author")
            self.assertNotEqual(first["repair_revision_id"], changed["repair_revision_id"])
            decide_repair_revision(conn, changed["repair_revision_id"], decision="rejected", user_id="reviewer", note="Use the first revision")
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
            execute(conn, "UPDATE knowledge_items SET quality_flags_json='[]' WHERE item_id='old-item'")
            before_hash = fetch_one(conn, "SELECT content_hash FROM knowledge_item_collections WHERE collection_id=%s", (self.collection_id,))["content_hash"]
            result = activate_repair_revision(conn, first["repair_revision_id"], user_id="reviewer", expected_proposal_hash=first["proposal_hash"], expected_item_hash=replacement["item_hash"], expected_source_refs_hash=replacement["source_refs_hash"])
            self.assertEqual("activated", result["status"])
            replay = activate_repair_revision(conn, first["repair_revision_id"], user_id="reviewer")
            self.assertTrue(replay["idempotent"])
            old = fetch_one(conn, "SELECT stale,quality_flags_json FROM knowledge_items WHERE item_id='old-item'")
            new = fetch_one(conn, "SELECT stale,review_status FROM knowledge_items WHERE item_id=%s", (replacement["item_id"],))
            case = fetch_one(conn, "SELECT status,updated_at FROM document_distillation_remediation_cases WHERE case_id=%s", (self.case_id,))
            self.assertTrue(old["stale"])
            self.assertEqual(replacement["item_id"], json.loads(old["quality_flags_json"])["remediation_superseded_by"])
            self.assertFalse(new["stale"])
            self.assertEqual("approved", new["review_status"])
            self.assertEqual("deferred_for_repair", case["status"])
            resolved = resolve_remediation_case_after_repairs(conn, case_id=self.case_id, run_id="run", user_id="reviewer")
            self.assertEqual("resolved", resolved["status"])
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
            revision = create_repair_revision(conn, case_id="citation-case", proposal={"repair_type":"citation_replacement","target_item_id":"old-item","source_refs":[new_ref]}, user_id="author")
            decide_repair_revision(conn, revision["repair_revision_id"], decision="approved", user_id="reviewer")
            staged = stage_repair_revision(conn, revision["repair_revision_id"], user_id="reviewer")
            replacement = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id=%s", (staged["replacement_item_id"],))
            self.assertNotEqual("old-item", replacement["item_id"])
            self.assertEqual("Old claim", replacement["claim_text"])
            self.assertTrue(replacement["stale"])
            self.assertEqual("corrected-chunk", json.loads(replacement["source_refs_json"])[0]["source_chunk_id"])
            conn.rollback()

    def test_triage_change_freezes_pending_revision_even_if_changed_back(self) -> None:
        proposal = {"repair_type":"claim_correction","target_item_id":"old-item","claim_text":"Corrected claim","source_refs":[self.ref]}
        with get_conn() as conn:
            revision = create_repair_revision(conn, case_id=self.case_id, proposal=proposal, user_id="author")
            triage_remediation_case(conn, case_id=self.case_id, triage_action="retrieval_followup", note="Retrieval issue", user_id="admin")
            triage_remediation_case(conn, case_id=self.case_id, triage_action="knowledge_repair", note="Reconsidered", user_id="admin")
            with self.assertRaisesRegex(ValueError, "remediation_case_no_longer_repairable"):
                decide_repair_revision(conn, revision["repair_revision_id"], decision="approved", user_id="reviewer")
            conn.rollback()

    def test_nonknowledge_triage_writes_no_revision_or_knowledge(self) -> None:
        with get_conn() as conn:
            execute(conn, "UPDATE document_distillation_remediation_cases SET triage_action=NULL,status='reported' WHERE case_id=%s", (self.case_id,))
            before_items = fetch_one(conn, "SELECT COUNT(*) AS n FROM knowledge_items WHERE collection_id=%s", (self.collection_id,))["n"]
            triaged = triage_remediation_case(conn, case_id=self.case_id, triage_action="retrieval_followup", note="Answer wording", user_id="admin")
            self.assertEqual("triaged", triaged["status"])
            self.assertEqual("knowledge_claim_incorrect", triaged["case_type"])
            self.assertEqual(before_items, fetch_one(conn, "SELECT COUNT(*) AS n FROM knowledge_items WHERE collection_id=%s", (self.collection_id,))["n"])
            self.assertEqual(0, fetch_one(conn, "SELECT COUNT(*) AS n FROM document_distillation_repair_revisions WHERE case_id=%s", (self.case_id,))["n"])
            conn.rollback()

    def test_case_completion_rejects_unfinished_or_all_rejected_repairs(self) -> None:
        with get_conn() as conn:
            revision = create_repair_revision(
                conn,
                case_id=self.case_id,
                proposal={"repair_type":"claim_correction","target_item_id":"old-item","claim_text":"Corrected claim","source_refs":[self.ref]},
                user_id="author",
            )
            with self.assertRaisesRegex(ValueError, "remediation_case_has_unfinished_repairs"):
                resolve_remediation_case_after_repairs(conn, case_id=self.case_id, run_id="run", user_id="admin")
            decide_repair_revision(conn, revision["repair_revision_id"], decision="rejected", user_id="reviewer", note="Not valid")
            with self.assertRaisesRegex(ValueError, "remediation_case_has_no_activated_repair"):
                resolve_remediation_case_after_repairs(conn, case_id=self.case_id, run_id="run", user_id="admin")
            self.assertEqual("deferred_for_repair", fetch_one(conn, "SELECT status FROM document_distillation_remediation_cases WHERE case_id=%s", (self.case_id,))["status"])
            conn.rollback()

    def test_retraction_activates_without_replacement_and_requires_explicit_case_completion(self) -> None:
        with get_conn() as conn:
            revision = create_repair_revision(
                conn,
                case_id=self.case_id,
                proposal={"repair_type":"retraction","target_item_id":"old-item"},
                user_id="author",
            )
            decide_repair_revision(conn, revision["repair_revision_id"], decision="approved", user_id="reviewer")
            result = activate_repair_revision(conn, revision["repair_revision_id"], user_id="reviewer")
            self.assertIsNone(result["replacement_item_id"])
            self.assertTrue(fetch_one(conn, "SELECT stale FROM knowledge_items WHERE item_id='old-item'")["stale"])
            self.assertEqual("deferred_for_repair", fetch_one(conn, "SELECT status FROM document_distillation_remediation_cases WHERE case_id=%s", (self.case_id,))["status"])
            self.assertEqual("resolved", resolve_remediation_case_after_repairs(conn, case_id=self.case_id, run_id="run", user_id="reviewer")["status"])
            conn.rollback()

    def test_one_click_activation_keeps_case_open_for_a_second_revision(self) -> None:
        with get_conn() as conn:
            before = fetch_one(conn, "SELECT updated_at FROM document_distillation_remediation_cases WHERE case_id=%s", (self.case_id,))
            first = create_repair_revision(
                conn,
                case_id=self.case_id,
                proposal={"repair_type":"claim_correction","target_item_id":"old-item","claim_text":"Corrected claim","source_refs":[self.ref]},
                user_id="author",
            )
            first_result = approve_and_activate_repair_revision(conn, first["repair_revision_id"], user_id="reviewer")
            self.assertEqual("activated", first_result["status"])
            after_first = fetch_one(conn, "SELECT status,updated_at FROM document_distillation_remediation_cases WHERE case_id=%s", (self.case_id,))
            self.assertEqual("deferred_for_repair", after_first["status"])
            self.assertEqual(before["updated_at"], after_first["updated_at"])

            second_ref = {**self.ref, "source_chunk_id":"omission-chunk", "paragraph_id":"omission-p", "quote_text":"Exact omission evidence.", "quote_hash":quote_hash("Exact omission evidence.")}
            second = create_repair_revision(
                conn,
                case_id=self.case_id,
                proposal={"repair_type":"omission","claim_text":"Additional omitted claim","item_type":"recommendation","subject":{"topic":"monitoring"},"source_refs":[second_ref]},
                user_id="author",
            )
            second_result = approve_and_activate_repair_revision(conn, second["repair_revision_id"], user_id="other-reviewer")
            self.assertEqual("activated", second_result["status"])
            self.assertEqual("resolved", resolve_remediation_case_after_repairs(conn, case_id=self.case_id, run_id="run", user_id="other-reviewer")["status"])
            conn.rollback()

    def test_typed_structural_evidence_is_server_resolved_and_forbidden_roles_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            text = "Verified recommendation paragraph."
            packet = {
                "blocks": [
                    {"block_id":"rec-block","source_doc_id":"doc","source_title":"Guideline","page_no":3,"paragraph_id":"p3","locator":"page:3","source_role":"recommendation","text":text,"raw_text_hash":quote_hash(text)},
                    {"block_id":"bib-block","source_doc_id":"doc","source_title":"Guideline","page_no":9,"paragraph_id":"p9","locator":"page:9","source_role":"bibliography","text":"Reference list","raw_text_hash":quote_hash("Reference list")},
                ]
            }
            (run_dir / "structural_packet.json").write_text(json.dumps(packet), encoding="utf-8")
            (run_dir / "structure_map.json").write_text(json.dumps({"nodes":[{"structure_node_id":"node","status":"accounted","structural_block_ids":["rec-block","bib-block"]}]}), encoding="utf-8")
            (run_dir / "scope_contract.json").write_text(json.dumps({"selected_structure_node_ids":["node"]}), encoding="utf-8")
            with get_conn() as conn:
                revision = create_typed_repair_revision(
                    conn,
                    case_id=self.case_id,
                    payload={"repair_type":"claim_correction","target_item_id":"old-item","claim_text":"Corrected from structural evidence","evidence_selections":[{"kind":"structural_block","structural_block_id":"rec-block"}]},
                    run_dir=run_dir,
                    user_id="author",
                )
                proposal = json.loads(revision["proposal_json"])
                self.assertEqual(text, proposal["source_refs"][0]["quote_text"])
                self.assertEqual(quote_hash(text), proposal["source_refs"][0]["quote_hash"])
                with self.assertRaisesRegex(ValueError, "repair_evidence_role_forbidden"):
                    create_typed_repair_revision(
                        conn,
                        case_id=self.case_id,
                        payload={"repair_type":"claim_correction","target_item_id":"old-item","claim_text":"Unsafe","evidence_selections":[{"kind":"structural_block","structural_block_id":"bib-block"}]},
                        run_dir=run_dir,
                        user_id="author",
                    )
                conn.rollback()

    def test_candidate_evidence_is_reloaded_and_hash_guarded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            run_dir.mkdir()
            text = "Verified recommendation paragraph for a missing item."
            ref = {
                "doc_id": "doc",
                "doc_title": "Guideline",
                "source_chunk_id": "rec-block",
                "page_no": 3,
                "paragraph_id": "p3",
                "section": "3",
                "source_role": "recommendation",
                "quote_text": text,
                "quote_hash": quote_hash(text),
                "owner_type": "recommendation",
                "owner_id": "candidate-1",
                "source_type": "guideline",
            }
            candidate = {
                "item_id": "candidate-1",
                "item_type": "recommendation",
                "subject": {"topic": "monitoring"},
                "claim_text": "A missing reviewed recommendation.",
                "normalized_payload": {},
                "condition_expression": {},
                "required_facts": [],
                "source_refs": [ref],
                "max_execution_class": "support_only",
                "usage_tags": ["source_rag"],
            }
            (run_dir / "source_manifest.json").write_text(json.dumps({"source_id": "doc", "run_id": "run", "artifact_mode": "scope_driven_v1"}), encoding="utf-8")
            (run_dir / "knowledge_item_drafts.json").write_text(json.dumps({"items": [candidate]}), encoding="utf-8")
            for name, payload in (
                ("evidence_capsule_drafts.json", {"capsules": []}),
                ("usage_routing_report.json", {"routes": []}),
                ("reviewer_pack.json", {"items": []}),
            ):
                (run_dir / name).write_text(json.dumps(payload), encoding="utf-8")
            (run_dir / "structural_packet.json").write_text(json.dumps({"blocks": [{"block_id": "rec-block", "source_role": "recommendation", "text": text}]}), encoding="utf-8")
            (run_dir / "structure_map.json").write_text(json.dumps({"nodes": [{"structure_node_id": "node-1", "status": "accounted", "structural_block_ids": ["rec-block"]}]}), encoding="utf-8")
            (run_dir / "scope_contract.json").write_text(json.dumps({"selected_structure_node_ids": ["node-1"]}), encoding="utf-8")
            expected = candidate_item_hash(candidate)
            with get_conn() as conn:
                revision = create_typed_repair_revision(
                    conn,
                    case_id=self.case_id,
                    payload={
                        "repair_type": "omission",
                        "claim_text": candidate["claim_text"],
                        "knowledge_category": "recommendation",
                        "evidence_selections": [{"kind": "candidate_ref", "candidate_item_id": "candidate-1", "expected_candidate_hash": expected}],
                    },
                    run_dir=run_dir,
                    user_id="author",
                )
                self.assertEqual("awaiting_review", revision["status"])
                candidate["claim_text"] = "Drifted candidate statement."
                (run_dir / "knowledge_item_drafts.json").write_text(json.dumps({"items": [candidate]}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "repair_candidate_hash_mismatch"):
                    create_typed_repair_revision(
                        conn,
                        case_id=self.case_id,
                        payload={
                            "repair_type": "omission",
                            "claim_text": candidate["claim_text"],
                            "knowledge_category": "recommendation",
                            "evidence_selections": [{"kind": "candidate_ref", "candidate_item_id": "candidate-1", "expected_candidate_hash": expected}],
                        },
                        run_dir=run_dir,
                        user_id="author",
                    )
                conn.rollback()
