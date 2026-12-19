"""Round 1: replay adopted citations across real commit/read boundaries.

Every row lives in connection-local temporary tables in the guarded test DB.
Only the model/Node completion boundary is simulated.
"""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
import uuid
from unittest.mock import MagicMock, patch

import fitz
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from fastapi import HTTPException, Response

from app.api.v1 import chat, skill_runs
from app.core.config import get_settings
from app.core import database
from app.schemas.auth import CurrentUser
from app.services import (
    agent_runtime_chat_adapter as adapter,
    agent_controlled_excerpt_contract_service as contracts,
    chat_service, document_grounded_chat_service as grounded,
    document_source_quote_publication_service as publication,
    document_source_reading_service as reading,
    general_task_service as tasks, source_qa_service as qa,
    source_qa_contract as qa_contract, system_settings_service,
)
from app.services.document_retrieval_gateway import AuthorizationContext, open_canonical_children
from app.services.knowledge_source_projection_service import (
    HostReceiptRegistry, project_receipt_refs_with_usage, verify_persisted_source_receipt_seal,
)
from app.services.agent_default_finalizer_service import render_composable_response_text

OWNER = "crop-owner"
OTHER = "crop-other"
STAMP = "2026-12-19T00:00:00Z"
SESSION = "crop-session"


class CitationScanReadbackTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row, connect_timeout=3)
        self.addCleanup(self.conn.close)
        # Clone schema (not rows/FKs). Temp relations survive product commits and
        # disappear on close. Never write any application/test-suite shared rows.
        for name in (
            "users", "files", "kb_documents", "kb_chunks", "document_blocks",
            "document_parse_runs", "document_retrieval_projections",
            "chat_sessions", "chat_messages", "chat_agent_turns", "skills",
            "skill_versions", "skill_installs", "general_runs", "general_run_events",
            "agent_host_runs", "review_runs", "system_settings", "document_tables", "document_figures",
            "document_figure_structure_reviews", "document_table_cells",
        ):
            ident = sql.Identifier(name)
            self.conn.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE public.{} INCLUDING DEFAULTS)")
                              .format(ident, ident))
        # Reuse the real run readback view definition against isolated temp rows.
        definition = self.conn.execute("SELECT pg_get_viewdef('public.skill_runs_view'::regclass,true) AS definition").fetchone()["definition"]
        self.conn.execute("CREATE TEMP VIEW skill_runs_view AS " + definition.replace("public.", ""))
        self.conn.execute("CREATE TEMP VIEW production_skill_runs_view AS SELECT * FROM skill_runs_view WHERE run_purpose='production_review'")
        self.conn.execute("CREATE UNIQUE INDEX ON general_run_events(run_id,seq)")
        self.conn.execute("""CREATE TEMP TABLE retrieval_chunks (chunk_id text, doc_id text, run_id text,
            projection_id text, page_no integer, paragraph_id text, chunk_text text, source_scope text,
            is_searchable boolean, lifecycle_status text, source_ref_json text)""")
        for user in (OWNER, OTHER):
            self.conn.execute("INSERT INTO users(user_id,username,password_hash,created_at,updated_at) VALUES (%s,%s,'fixture',%s,%s)",
                              (user, user, STAMP, STAMP))
        self.session(SESSION)
        self.session("other-session", OTHER)
        self.session("same-owner-session")
        self.actor = CurrentUser(user_id=OWNER, role="member", display_name=OWNER, auth_method="test")
        self.other = CurrentUser(user_id=OTHER, role="member", display_name=OTHER, auth_method="test")
        self.admin = CurrentUser(user_id=OTHER, role="admin", display_name=OTHER, auth_method="test")
        storage = Path(get_settings().storage_root)
        storage.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=storage)
        self.addCleanup(tmp.cleanup)
        self.storage = storage
        self.root = Path(tmp.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for module in (chat, adapter, qa, tasks, database, system_settings_service):
            self.stack.enter_context(patch.object(module, "get_conn", side_effect=lambda: nullcontext(self.conn)))
        self.stack.enter_context(patch("app.retrieval.pg_fts._schema_name", return_value="pg_temp"))
        # Prevent even incidental secondary DB connections from leaving the fixture.
        self.stack.enter_context(patch.object(system_settings_service, "_qwen36_thinking_cache", {}))
        self.pool_guard = self.stack.enter_context(patch.object(database, "get_pool", side_effect=AssertionError("fixture connection required")))
        self.addCleanup(self.pool_guard.assert_not_called)
        self.context = self.document("A", "drug", ("Only 4 hours.", "Dose 20-50 ml.", "No charge."))
        self.units = [self.add_unit(self.context, n, page, value)
                      for n, page, value in ((0, 1, "Only 4 hours."), (1, 1, "Dose 20-50 ml."), (2, 2, "No charge."))]

    def session(self, session, owner=OWNER):
        self.conn.execute("INSERT INTO chat_sessions(session_id,user_id,runtime_kind,created_at,updated_at) VALUES (%s,%s,'pi_v1',%s,%s)",
                          (session, owner, STAMP, STAMP))

    def pdf(self, file_id, texts):
        path = self.root / f"{file_id}.pdf"
        with fitz.open() as pdf:
            for text in (("\n".join(texts[:2]), *texts[2:]) if len(texts) > 1 else texts):
                page = pdf.new_page()
                page.insert_text((72, 72), text)
            pdf.save(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.conn.execute("""INSERT INTO files(file_id,original_name,storage_key,stored_path,file_sha256,file_size_bytes,
                          owner_user_id,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                          (file_id, path.name, str(path.relative_to(self.storage)), str(path), digest, path.stat().st_size, OWNER, STAMP))
        return path, digest

    def document(self, version, doc_id, texts, *, existing_file=None):
        parse = f"{doc_id}-{version}-parse"
        projection = f"{doc_id}-{version}-projection"
        file_id = existing_file or f"{doc_id}-{version}-file"
        if existing_file:
            row = self.conn.execute("SELECT file_sha256 FROM files WHERE file_id=%s", (file_id,)).fetchone()
            digest = row["file_sha256"]
        else:
            _, digest = self.pdf(file_id, texts)
        title = f"{doc_id}.pdf"
        self.conn.execute("UPDATE files SET original_name=%s WHERE file_id=%s", (title, file_id))
        ir_hash = "sha256:" + hashlib.sha256(parse.encode()).hexdigest()
        self.conn.execute("""INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,source_file_sha256,
                          parse_strategy,parse_status,document_ir_hash,created_by,created_at,updated_at)
                          VALUES (%s,%s,%s,%s,'fixture','success',%s,%s,%s,%s)""",
                          (parse, doc_id, file_id, digest, ir_hash, OWNER, STAMP, STAMP))
        self.conn.execute("""INSERT INTO document_retrieval_projections(projection_id,source_document_id,parse_run_id,
                          structure_annotation_id,schema_version,projection_identity_hash,status,write_token,created_at,updated_at,activated_at)
                          VALUES (%s,%s,%s,'annotation','fixture','identity','active','write',%s,%s,%s)""",
                          (projection, doc_id, parse, STAMP, STAMP, STAMP))
        if version == "A":
            self.conn.execute("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,
                              upload_status,parse_status,index_status,created_at,is_searchable,kb_tier,owner_user_id,
                              active_parse_run_id,active_retrieval_projection_id,retrieval_tier,availability_state)
                              VALUES (%s,%s,'guideline',%s,'success','success','success',%s,true,'personal',%s,%s,%s,'canonical','ready')""",
                              (doc_id, title, file_id, STAMP, OWNER, parse, projection))
        else:
            self.conn.execute("""UPDATE document_retrieval_projections SET status='superseded',superseded_at=%s
                              WHERE source_document_id=%s AND projection_id<>%s AND status='active'""", (STAMP, doc_id, projection))
            self.conn.execute("""UPDATE kb_documents SET source_file_id=%s,active_parse_run_id=%s,
                              active_retrieval_projection_id=%s WHERE doc_id=%s""", (file_id, parse, projection, doc_id))
        return {"context_type": "document_source_qa", "source_owner_type": "library_document",
                "document_id": doc_id, "source_document_id": doc_id, "document_title": title,
                "source_title": title, "library_file_id": file_id, "source_file_id": file_id,
                "source_file_sha256": digest, "document_ir_hash": ir_hash,
                "parse_run_id": parse, "retrieval_projection_id": projection}

    def add_unit(self, context, n, page, value, *, block=None):
        doc = context["document_id"]
        parse = context["parse_run_id"]
        projection = context["retrieval_projection_id"]
        chunk = f"{parse}-chunk-{n}"
        block = block or f"{parse}-block-{n}"
        paragraph = f"block:{block}:window:{n}"
        with fitz.open(self.root / f'{context["source_file_id"]}.pdf') as pdf:
            physical_page = pdf[page-1]
            matches = physical_page.search_for(value)
            self.assertEqual(1, len(matches))
            bbox = [round(v * 1000 / dimension, 3) for v, dimension in zip(matches[0],
                (physical_page.rect.width, physical_page.rect.height) * 2)]
        source_ref = {"unit_kind": "block", "block_id": block, "source_unit_id": block, "page_no": page,
                      "bbox": bbox, "char_start": 0, "char_end": len(value), "window_index": 1, "window_count": 1}
        if not self.conn.execute("SELECT 1 FROM document_blocks WHERE parse_run_id=%s AND block_id=%s",
                                 (parse, block)).fetchone():
            # The gateway joins by block identity to classify paragraph/heading.
            self.conn.execute("""INSERT INTO document_blocks(document_block_id,parse_run_id,block_id,block_kind,
                              page_no,order_index,text_hash,block_hash,source_ref_json) VALUES (%s,%s,%s,'paragraph',%s,%s,%s,%s,%s)""",
                              (block, parse, block, page, n, reading._text_hash(value), reading._text_hash(value), json.dumps(source_ref)))
        self.conn.execute("""INSERT INTO kb_chunks(kb_chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,
                          source_unit_id,page_no,paragraph_id,chunk_order,semantic_parent_id,child_order_in_parent,
                          evidence_text,evidence_text_hash,section_path_json,source_ref_json,chunk_kind,chunk_text,created_at)
                          VALUES (%s,%s,%s,%s,'canonical',%s,%s,%s,%s,%s,%s,%s,%s,'[]',%s,'body',%s,%s)""",
                          (chunk, doc, parse, projection, block, page, paragraph, n, f"{parse}-parent", n,
                           value, reading._text_hash(value), json.dumps(source_ref), value, STAMP))
        self.conn.execute("""INSERT INTO retrieval_chunks VALUES (%s,%s,%s,%s,%s,%s,%s,'kb',true,'active','{}')""",
                          (chunk, doc, parse, projection, page, paragraph, value))
        auth = AuthorizationContext(kind="user_chat", actor_user_id=OWNER, session_id=SESSION)
        resolved, exact = reading._resolve_bound_canonical_scope(self.conn, context=context, authorization_context=auth)
        row = open_canonical_children(self.conn, resolved_scope=resolved, exact_scope=exact, chunk_ids=[chunk])[0]
        return reading._candidate_from_row(context=context, exact=exact, row=row, unit_ref=f"unit-{chunk}")

    def turn(self, turn_id, context, session=SESSION):
        self.conn.execute("""INSERT INTO chat_agent_turns(turn_id,chat_session_id,client_message_id,message_hash,
                          dispatch_context_json,runtime_session_id,runtime_run_id,user_message_id,state)
                          VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s,'running')""",
                          (turn_id, session, turn_id, "0"*64, json.dumps(context), "runtime-"+session,
                           "agent_run_"+turn_id, "request-"+turn_id))

    def commit_chat(self, key, artifact, body, session=SESSION):
        self.turn(key, {}, session)
        completion = {"seq": 5, "qualified_final_text": body,
                      "finalization": {"artifact_projection_json": artifact}}
        # A frozen, qualified host completion replaces Node/model execution.
        # project_terminal_turn still owns message JSON, atomic inserts/commit,
        # terminal state and idempotent readback.
        with patch.object(adapter, "_all_committed_messages", return_value=(1, [])), \
             patch.object(adapter, "_qualified_default_agent_projection", return_value=(completion, {}, "")):
            result = adapter.project_terminal_turn(turn_id=key, lookup={"terminal_outcome": "succeeded"}, node=MagicMock())
        self.assertEqual(result["status"], "success")
        row = self.conn.execute("SELECT * FROM chat_messages WHERE session_id=%s AND runtime_ref_id=%s",
                                (session, f"run:agent_run_{key}:final")).fetchone()
        self.assertEqual(body, row["content"])
        self.assertEqual(artifact, {k: json.loads(row["artifact_json"])[k] for k in artifact})
        return row["message_id"]

    def grounding(self, units, *, owner="chat", run=None, label=False):
        registry = HostReceiptRegistry(request_id=run or str(uuid.uuid4()), run_id=run)
        refs = []
        for unit in units:
            receipt = registry.mint(document_id=unit["doc_id"], document_name=unit["doc_title"],
                                    chunk_id=unit["chunk_id"], page_no=unit["page_no"], excerpt=unit["text"],
                                    runtime_owner=owner, usage="citation", origin_run_id=run,
                                    exact_evidence_scope=unit["exact_evidence_scope"],
                                    evidence_text_hash=unit["evidence_text_hash"], delivery_window=(0, len(unit["text"])))
            refs.append(receipt.source_ref)
        # This delivered source was not adopted. Its ref must not survive.
        rejected = registry.mint(document_id="other-doc", document_name="unused.pdf", chunk_id="unused",
                                 runtime_owner=owner, usage="citation", excerpt="unused", origin_run_id=run)
        if label:
            refs.insert(0, registry.mint(document_id="label:pkg-v1:fixture", document_name="Synthetic label",
                                        chunk_id="fixture#instructions", runtime_owner=owner, usage="citation",
                                        excerpt="Instructions", origin_run_id=run).source_ref)
        result = project_receipt_refs_with_usage(registry, [*refs, "forged-ref"], usage="citation")
        self.assertEqual([s["source_ref"] for s in result["sources"]], refs)
        for source in result["sources"]:
            self.assertTrue(verify_persisted_source_receipt_seal(source))
            self.assertNotIn("delivery_window", source)
            self.assertNotIn("sent_ranges", source)
        return result, rejected.source_ref

    def history_artifact(self, message, session=SESSION):
        # Read the same core rows used by GET /sessions/{id}; the UI adapter is
        # also checked for actual per-message grounding in ordinary Chat.
        row = next(r for r in chat_service.get_session_messages_core(self.conn, session) if r["message_id"] == message)
        return json.loads(row["artifact_json"])

    def assert_http(self, status, fn, *args, **kwargs):
        with self.assertRaises(HTTPException) as caught:
            fn(*args, **kwargs)
        self.assertEqual(status, caught.exception.status_code, str(caught.exception.detail))

    def chat_bytes(self, message, ref, *, session=SESSION, user=None):
        user = user or self.actor
        meta = chat.api_get_chat_knowledge_source_meta(session, message, ref, Response(), current_user=user)
        response = chat.api_download_chat_knowledge_source(session, message, ref, current_user=user)
        data = Path(response.path).read_bytes()
        self.assertEqual(response.media_type, "application/pdf")
        self.assertEqual(len(data), meta["content_length"])
        self.assertEqual(hashlib.sha256(data).hexdigest(), response.headers["X-Source-File-Sha256"])
        self.assertNotIn(str(self.root), json.dumps(meta))
        return data

    def assert_chat_denied(self, status, message, ref, *, session=SESSION, user=None):
        user = user or self.actor
        self.assert_http(status, chat.api_get_chat_knowledge_source_meta, session, message, ref, Response(), current_user=user)
        self.assert_http(status, chat.api_download_chat_knowledge_source, session, message, ref, current_user=user)

    def test_chat_commit_readback_exact_owner_adoption_and_history(self):
        grounding, rejected = self.grounding(self.units[:1])
        message = self.commit_chat("chat-1", {"knowledge_grounding": grounding}, "Question answered.")
        saved = self.history_artifact(message)["knowledge_grounding"]
        self.assertEqual(grounding, saved)
        ui = chat_service.build_session_ui_messages(self.conn, SESSION)
        self.assertTrue(any(m.get("knowledgeGrounding") == saved for m in ui))
        ref = saved["sources"][0]["source_ref"]
        a = self.chat_bytes(message, ref)
        self.assertEqual(self.context["source_file_sha256"], hashlib.sha256(a).hexdigest())
        for bad_ref in (rejected, "forged-ref", self.context["document_id"]):
            self.assert_chat_denied(404, message, bad_ref)
        self.assert_chat_denied(404, message, ref, session="same-owner-session")
        for user in (self.other, self.admin):
            self.assert_chat_denied(403, message, ref, user=user)
        other_grounding, _ = self.grounding(self.units[1:2])
        other_message = self.commit_chat("chat-2", {"knowledge_grounding": other_grounding}, "Another answer.")
        self.assert_chat_denied(404, other_message, ref)
        self.assert_chat_denied(404, message, other_grounding["sources"][0]["source_ref"])
        self.conn.execute("UPDATE kb_documents SET doc_title='Renamed' WHERE doc_id='drug'")
        self.conn.commit()
        self.assertEqual(a, self.chat_bytes(message, ref))  # This entry permits a title-only rename.
        self.conn.execute("UPDATE kb_documents SET owner_user_id=%s WHERE doc_id='drug'", (OTHER,))
        self.conn.commit()
        self.assert_chat_denied(403, message, ref)
        self.conn.execute("UPDATE kb_documents SET owner_user_id=%s WHERE doc_id='drug'", (OWNER,))
        self.conn.execute("UPDATE files SET lifecycle_status='deleted' WHERE file_id=%s", (self.context["source_file_id"],))
        self.conn.commit()
        self.assert_chat_denied(403, message, ref)
        self.conn.execute("UPDATE files SET lifecycle_status='active' WHERE file_id=%s", (self.context["source_file_id"],))
        self.document("B", "drug", (), existing_file=self.context["source_file_id"])
        self.conn.commit()
        self.assertEqual(a, self.chat_bytes(message, ref))
        # A superseded projection must really have been activated.
        self.conn.execute("UPDATE document_retrieval_projections SET activated_at=NULL WHERE projection_id=%s",
                          (self.context["retrieval_projection_id"],))
        self.conn.commit()
        self.assert_chat_denied(404, message, ref)
        self.conn.execute("UPDATE document_retrieval_projections SET activated_at=%s WHERE projection_id=%s",
                          (STAMP, self.context["retrieval_projection_id"]))
        self.conn.execute("UPDATE kb_chunks SET evidence_text_hash='changed' WHERE kb_chunk_id=%s", (self.units[0]["chunk_id"],))
        self.conn.commit()
        self.assert_chat_denied(404, message, ref)
        self.conn.execute("UPDATE kb_chunks SET evidence_text_hash=%s WHERE kb_chunk_id=%s",
                          (self.units[0]["evidence_text_hash"], self.units[0]["chunk_id"]))
        self.conn.commit()
        self.assertEqual(a, self.chat_bytes(message, ref))
        tampered = self.history_artifact(message)
        tampered["knowledge_grounding"]["sources"][0]["page_no"] = 2
        self.conn.execute("UPDATE chat_messages SET artifact_json=%s WHERE message_id=%s", (json.dumps(tampered), message))
        self.conn.commit()
        self.assert_chat_denied(404, message, ref)

    def test_chat_historical_current_file_bug_round2(self):
        grounding, _ = self.grounding(self.units[:1])
        message = self.commit_chat("old-byte-chat", {"knowledge_grounding": grounding}, "Original.")
        ref = self.history_artifact(message)["knowledge_grounding"]["sources"][0]["source_ref"]
        a = self.chat_bytes(message, ref)
        self.document("C", "drug", ("Replacement PDF",))
        self.conn.commit()
        self.assertEqual(hashlib.sha256(a).hexdigest(), hashlib.sha256(self.chat_bytes(message, ref)).hexdigest(),
                         "Round 2: meta/download must resolve the cited A file from parse_run_id")

    def commit_source_qa(self, turn_id="qa-1"):
        frozen = qa_contract.freeze(question="How long?", actor=OWNER, session_id=SESSION,
                                    context={"documents": [self.context]}, history=[], scope={})
        sources = {}
        qa.admit_units(frozen, sources, self.units[:2])
        self.turn(turn_id, {"source_qa": frozen, "runtime_run_id": "agent_run_" + turn_id,
                            "source_qa_execution": {"token": "finish", "deadline_epoch": time.time()+60,
                                                    "sources": sources, "stage": "answering"}})
        qa.finish(turn_id, "finish", {"body": "Only 4 hours. [S1]", "source_ids": ["S1"], "completeness": "complete"})
        turn, _ = qa.load_turn(turn_id)
        state = qa_contract.object_value(turn["dispatch_context_json"])["source_qa_execution"]
        self.assertEqual("terminal", turn["state"])
        self.assertEqual(["S1"], state["result"]["source_ids"])
        self.assertEqual(["S1", "S2"], list(state["sources"]))
        self.assertEqual(["S1"], self.history_artifact(state["result"]["message_id"])["source_qa"]["source_ids"])
        return frozen, sources

    def test_source_qa_commit_and_historical_versions(self):
        frozen, sources = self.commit_source_qa()
        read = chat.api_source_qa_source
        def source():
            return read(SESSION, "qa-1", "S1", current_user=self.actor)
        baseline = source()
        self.assertEqual({"text", "title", "page", "locator"}, set(baseline))
        self.assertEqual(self.units[0]["text"], baseline["text"])
        self.assert_http(404, read, SESSION, "qa-1", "S2", current_user=self.actor)
        self.assert_http(404, read, "same-owner-session", "qa-1", "S1", current_user=self.actor)
        for user in (self.other, self.admin):
            self.assert_http(403, read, SESSION, "qa-1", "S1", current_user=user)
        self.document("B", "drug", (), existing_file=self.context["source_file_id"])
        self.assertEqual(baseline, source())
        with self.assertRaisesRegex(ValueError, "reading_version_changed"):
            qa.revalidate(self.conn, frozen, sources)
        self.document("C", "drug", ("Replacement",))
        self.assertEqual(baseline, source())
        for column, value, old, status in (
            ("doc_title", "Changed", self.context["document_title"], 409),
            ("owner_user_id", OTHER, OWNER, 403),
        ):
            self.conn.execute(sql.SQL("UPDATE kb_documents SET {}=%s WHERE doc_id='drug'").format(sql.Identifier(column)), (value,))
            self.assert_http(status, source)
            self.conn.execute(sql.SQL("UPDATE kb_documents SET {}=%s WHERE doc_id='drug'").format(sql.Identifier(column)), (old,))
            self.assertEqual(baseline, source())
        self.conn.execute("UPDATE document_retrieval_projections SET activated_at=NULL WHERE projection_id=%s",
                          (self.context["retrieval_projection_id"],))
        self.assert_http(409, source)
        self.conn.execute("UPDATE document_retrieval_projections SET activated_at=%s WHERE projection_id=%s",
                          (STAMP, self.context["retrieval_projection_id"]))
        self.assertEqual(baseline, source())
        self.conn.execute("UPDATE kb_chunks SET page_no=2 WHERE kb_chunk_id=%s", (self.units[0]["chunk_id"],))
        self.assert_http(409, source)
        self.conn.execute("UPDATE kb_chunks SET page_no=1 WHERE kb_chunk_id=%s", (self.units[0]["chunk_id"],))
        self.assertEqual(baseline, source())
        self.conn.execute("UPDATE files SET lifecycle_status='deleted' WHERE file_id=%s", (self.context["source_file_id"],))
        # The Source QA endpoint still serves verified old text when the old
        # backing file has gone and the new document is readable. R2 image and
        # full-page rights are independent, and cannot inherit this grant.
        self.assertEqual(baseline, source())
        self.conn.execute("UPDATE kb_chunks SET evidence_text='Altered' WHERE kb_chunk_id=%s",
                          (self.units[0]["chunk_id"],))
        self.assert_http(409, source)

    def controlled_contract(self):
        settings = replace(get_settings(), document_source_quote_experiment_enabled=True)
        with patch("app.core.config.get_settings", return_value=settings), patch.object(contracts, "get_settings", return_value=settings):
            contract = contracts.enroll_controlled_publication_contract(self.conn, chat_session_id=SESSION,
                actor_user_id=OWNER, file_id=self.context["source_file_id"], is_admin=False)
        self.conn.commit()
        self.assertEqual(contract, contracts.load_controlled_publication_contract(self.conn, chat_session_id=SESSION, actor_user_id=OWNER))
        return contract["document_context"]

    def build_publication(self, ctx, unit):
        trace = publication._new_reading_trace()
        trace.update(contract_version="document-source-reading-trace/v2",
                     model_call_limit=publication.NATIVE_BOUNDED_MAX_MODEL_CALLS,
                     model_input_token_limit=publication.NATIVE_MODEL_INPUT_TOKEN_LIMIT)
        result = publication.build_controlled_excerpt_result_from_units(
            context=ctx, selected_candidates=[unit], candidate_count=1, reading_trace=trace)
        guarded = publication.revalidate_controlled_excerpt_sources_for_commit(
            self.conn, result, context=ctx, authorization_context=AuthorizationContext(
                kind="user_chat", actor_user_id=OWNER, session_id=SESSION))
        self.assertEqual(publication.STATUS_PUBLISHED, guarded["publication"]["status"], guarded["retrieval_meta"])
        return guarded["publication"]

    def test_controlled_publications_commit_export_and_distinct_identity(self):
        ctx = self.controlled_contract()
        a, b = [self.build_publication(ctx, unit) for unit in self.units[:2]]
        message = self.commit_chat("excerpt-standalone", {"controlled_excerpt_publication": a}, a["body_markdown"])
        saved = self.history_artifact(message)
        self.assertNotIn("document_grounded_answer", saved)
        self.assertEqual(a, saved["controlled_excerpt_publication"])
        export = chat.api_export_controlled_publication
        response = export(SESSION, message, current_user=self.actor)
        self.assertEqual(a["body_markdown"], response.body.decode())
        self.assertEqual(a["publication_hash"], response.headers["X-Publication-Hash"])
        body = render_composable_response_text(ordinary_text="", publications=[a,b], failed_local_qfo_count=0)
        combined = self.commit_chat("excerpt-combined", {"composable_evidence_publications": [a,b],
            "controlled_excerpt_publication": b,
            "composable_response_parts": {"publication_hashes": [a["publication_hash"], b["publication_hash"]],
                                          "ordinary": None, "failed_local_qfo_count": 0}}, body)
        saved = self.history_artifact(combined)
        self.assertEqual(b, saved["controlled_excerpt_publication"])
        ui = chat_service.build_session_ui_messages(self.conn, SESSION)
        standalone_ui = next(m for m in ui if m.get("controlledExcerptMessageId") == message)
        combined_ui = next(m for m in ui if m.get("controlledExcerptMessageId") == combined)
        self.assertEqual([a["publication_hash"]], [p["publication_hash"] for p in standalone_ui["controlledExcerptPublications"]])
        self.assertEqual([a["publication_hash"], b["publication_hash"]],
                         [p["publication_hash"] for p in combined_ui["controlledExcerptPublications"]])
        pairs = [(p["publication_hash"], e["source_ref"]) for p in saved["composable_evidence_publications"] for e in p["excerpts"]]
        self.assertEqual(2, len(set(pairs)))
        self.assertNotIn((a["publication_hash"], b["excerpts"][0]["source_ref"]), pairs)
        self.assertNotIn((b["publication_hash"], b["excerpts"][0]["source_ref"]),
                         [(a["publication_hash"], e["source_ref"]) for e in a["excerpts"]])
        response = export(SESSION, combined, current_user=self.actor)
        self.assertEqual("2", response.headers["X-Publication-Count"])
        self.assertEqual(a["body_markdown"] + "\n\n---\n\n" + b["body_markdown"], response.body.decode())
        self.assert_http(404, export, "same-owner-session", combined, current_user=self.actor)
        self.assert_http(403, export, SESSION, combined, current_user=self.other)
        self.assertNotIn((b["publication_hash"], b["excerpts"][0]["source_ref"]),
                         [(p["publication_hash"], e["source_ref"]) for p in [self.history_artifact(message)["controlled_excerpt_publication"]]
                          for e in p["excerpts"]])
        # A corrupted publication cannot be exported, even though its text is unchanged.
        altered = json.loads(json.dumps(saved))
        altered["composable_evidence_publications"][0]["publication_hash"] = "sha256:" + "0" * 64
        self.conn.execute("UPDATE chat_messages SET artifact_json=%s WHERE message_id=%s", (json.dumps(altered), combined))
        self.assert_http(409, export, SESSION, combined, current_user=self.actor)
        self.conn.execute("UPDATE chat_messages SET artifact_json=%s WHERE message_id=%s", (json.dumps(saved), combined))
        old_combined = response.body
        # A later activation (supplement, repair, re-projection) supersedes A.
        # The committed answers keep opening exactly the A text they cited.
        self.document("B", "drug", (), existing_file=self.context["source_file_id"])
        self.assertEqual(old_combined, export(SESSION, combined, current_user=self.actor).body)
        self.assertEqual(a["body_markdown"], export(SESSION, message, current_user=self.actor).body.decode())
        # A new answer is still committed only against the active version.
        stale = publication.revalidate_controlled_excerpt_sources_for_commit(
            self.conn, {**publication.build_controlled_excerpt_result_from_units(
                context=ctx, selected_candidates=[self.units[0]], candidate_count=1,
                reading_trace={**publication._new_reading_trace(), "contract_version": "document-source-reading-trace/v2",
                               "model_call_limit": publication.NATIVE_BOUNDED_MAX_MODEL_CALLS,
                               "model_input_token_limit": publication.NATIVE_MODEL_INPUT_TOKEN_LIMIT})},
            context=ctx, authorization_context=AuthorizationContext(kind="user_chat", actor_user_id=OWNER, session_id=SESSION))
        self.assertNotEqual(publication.STATUS_PUBLISHED, stale["publication"]["status"])
        self.assertEqual("reading_version_changed", stale["retrieval_meta"]["failure_kind"])
        self.document("C", "drug", ("Replacement",))
        self.assertEqual(old_combined, export(SESSION, combined, current_user=self.actor).body)
        self.assertEqual(a["body_markdown"], export(SESSION, message, current_user=self.actor).body.decode())
        # Safeguards: the cited version must really have been activated, the
        # current ACL still applies, and the cited text must be unchanged.
        projection = self.context["retrieval_projection_id"]
        self.conn.execute("UPDATE document_retrieval_projections SET activated_at=NULL WHERE projection_id=%s", (projection,))
        self.assert_http(409, export, SESSION, message, current_user=self.actor)
        self.conn.execute("UPDATE document_retrieval_projections SET activated_at=%s WHERE projection_id=%s", (STAMP, projection))
        self.conn.execute("UPDATE document_retrieval_projections SET status='failed' WHERE projection_id=%s", (projection,))
        self.assert_http(409, export, SESSION, message, current_user=self.actor)
        self.conn.execute("UPDATE document_retrieval_projections SET status='superseded' WHERE projection_id=%s", (projection,))
        self.conn.execute("UPDATE kb_documents SET owner_user_id=%s WHERE doc_id='drug'", (OTHER,))
        self.assert_http(409, export, SESSION, message, current_user=self.actor)
        self.conn.execute("UPDATE kb_documents SET owner_user_id=%s WHERE doc_id='drug'", (OWNER,))
        self.conn.execute("UPDATE kb_chunks SET evidence_text='Altered' WHERE kb_chunk_id=%s", (self.units[0]["chunk_id"],))
        self.assert_http(409, export, SESSION, message, current_user=self.actor)
        self.conn.execute("UPDATE kb_chunks SET evidence_text=%s WHERE kb_chunk_id=%s", (self.units[0]["text"], self.units[0]["chunk_id"]))
        self.assertEqual(a["body_markdown"], export(SESSION, message, current_user=self.actor).body.decode())

    def commit_skill(self, run_id, units):
        grounding, unused = self.grounding(units, owner="general_prompt", run=run_id, label=True)
        from app.services.evidence_floor_service import apply_evidence_floor
        selected = grounding["sources"][2 if len(units) > 1 else 1]
        output = f'1. 核对项：不合理\n依据：《{selected["document_name"]}》第{selected["page_no"]}页\n原文：{selected["excerpt"]}'
        frozen = apply_evidence_floor({"output": output, "artifacts": [], "warnings": [],
            "trace": {"tool_calls": [], "knowledge_grounding_audit": {"adopted_source_count": len(grounding["sources"])}},
            "knowledge_grounding": grounding}, sources=grounding["sources"], run_id=run_id)
        self.assertIn(selected["source_ref"], [b["source_ref"] for finding in frozen["trace"]["evidence_floor"]["findings"]
                                              for b in finding["basis"]])
        version = {"skill_id": "crop-skill", "skill_version_id": "crop-version", "runtime_mode": "default",
                   "logic_notes": "fixture", "skill_md_path": None}
        # Model and tool orchestration boundary only. Real run insert, terminal update,
        # trace projection, receipt seal and read paths remain live.
        with ExitStack() as stack:
            stack.enter_context(patch.object(tasks, "run_heartbeat_sync", return_value=nullcontext()))
            stack.enter_context(patch("app.services.batch_report_service.ensure_batch_report"))
            for name, value in (
                ("_ensure_skill_runs_create_accept", None),
                ("_enrich_version_with_skill_metadata", version),
                ("_validate_launch_contract_runtime_files", None),
                ("_build_file_role_context", {"system": "", "data": ""}),
                ("_build_skill_runtime_tools", ([], {}, [])),
                ("_execute_default", frozen),
            ):
                stack.enter_context(patch.object(tasks, name, return_value=value))
            result = tasks.run_skill_sync(self.conn, skill_id="crop-skill", version=version, input_text="Fixture",
                lifecycle_enforcement="allow_non_active", run_purpose="production_review", user_id=OWNER,
                run_id_override=run_id)
        self.assertEqual(grounding, result["knowledge_grounding"])
        self.conn.commit()
        return result, unused

    def skill_bytes(self, run_id, ref, user=None):
        user = user or self.actor
        meta = skill_runs.get_general_skill_run_knowledge_source_meta_endpoint(run_id, ref, Response(),
            conn=self.conn, current_user=user)["data"]
        response = skill_runs.download_general_skill_run_knowledge_source_endpoint(run_id, ref, conn=self.conn, current_user=user)
        data = Path(response.path).read_bytes()
        self.assertEqual(len(data), meta["content_length"])
        self.assertEqual(hashlib.sha256(data).hexdigest(), response.headers["X-Source-File-Sha256"])
        return data

    def assert_skill_denied(self, status, run_id, ref, *, user=None):
        user = user or self.actor
        self.assert_http(status, skill_runs.get_general_skill_run_knowledge_source_meta_endpoint, run_id, ref,
                         Response(), conn=self.conn, current_user=user)
        self.assert_http(status, skill_runs.download_general_skill_run_knowledge_source_endpoint, run_id, ref,
                         conn=self.conn, current_user=user)

    def test_skill_real_run_and_chat_history_mixed_sources(self):
        fee = self.document("A", "fee", ("Fee 12.",))
        lab = self.document("A", "lab", ("pH >= 6.",))
        same_block = self.add_unit(self.context, 3, 1, "Only 4 hours.", block=self.units[0]["source_unit_id"])
        units = [*self.units, same_block, self.add_unit(fee, 0, 1, "Fee 12."), self.add_unit(lab, 0, 1, "pH >= 6.")]
        result, unused = self.commit_skill("mixed-run", units)
        detail = tasks.get_general_task(self.conn, "mixed-run", reader_user_id=OWNER)
        sources = detail["knowledge_grounding"]["sources"]
        self.assertEqual(result["knowledge_grounding"], detail["knowledge_grounding"])
        self.assertEqual(7, len({s["source_ref"] for s in sources}))
        self.assertTrue(sources[0]["document_id"].startswith("label:"))
        from app.services.chat_inline_artifact_service import build_skill_tool_result
        payload = build_skill_tool_result("Fixture", result)
        chat_service.append_message(self.conn, SESSION, "assistant", "", "tool_call",
                                    tool_call_id="skill-call", tool_name="run_skill", tool_args_json="{}")
        chat_service.append_message(self.conn, SESSION, "assistant", json.dumps(payload), "tool_result",
                                    tool_call_id="skill-call", tool_name="run_skill", tool_result_json=json.dumps(payload))
        ui = chat_service.build_session_ui_messages(self.conn, SESSION)
        reloaded = [json.loads(part["toolInvocation"]["result"]) for message in ui for part in message["parts"]
                    if part.get("type") == "tool-invocation" and part["toolInvocation"]["toolName"] == "run_skill"]
        self.assertEqual([payload], reloaded)
        self.assertEqual(sources, reloaded[0]["knowledge_grounding"]["sources"])
        with patch("app.services.skill_run_router_service.get_settings",
                   return_value=replace(get_settings(), feature_general_engine=True)):
            response = skill_runs.get_skill_run_endpoint("mixed-run", conn=self.conn, current_user=self.actor)
        api_detail = json.loads(response.body)["data"]
        self.assertEqual(sources, api_detail["knowledge_grounding"]["sources"])
        self.assertEqual(sources, payload["knowledge_grounding"]["sources"])
        basis_ref = sources[2]["source_ref"]
        for floor in (api_detail["analysis_result"]["evidence_floor"], reloaded[0]["evidence_floor"]):
            basis = [b["source_ref"] for finding in floor["findings"] for b in finding["basis"]]
            self.assertIn(basis_ref, basis)
        # Compare the fixed canonical block positions behind the actual persisted receipt refs.
        locations = []
        for source in sources[1:]:
            row = self.conn.execute("SELECT source_ref_json FROM kb_chunks WHERE kb_chunk_id=%s", (source["chunk_id"],)).fetchone()
            location = json.loads(row["source_ref_json"])
            locations.append((source["document_id"], location["page_no"], location["block_id"], location["bbox"]))
        self.assertEqual(locations[0], locations[3])
        self.assertEqual(locations[0][:2], locations[1][:2])
        self.assertNotEqual(locations[0][3], locations[1][3])
        self.assertEqual((1,2), (locations[0][1],locations[2][1]))
        self.assertEqual({"drug", "fee", "lab"}, {location[0] for location in locations})
        # Test all six actual PDF refs, without grouping, truncation, or label shortcuts.
        for source, unit in zip(sources[1:], units):
            with self.subTest(ref=source["source_ref"]):
                self.assertEqual(unit["chunk_id"], source["chunk_id"])
                self.assertEqual(unit["page_no"], source["page_no"])
                self.assertEqual(unit["doc_id"], source["document_id"])
                context = {c["document_id"]: c for c in (self.context, fee, lab)}[unit["doc_id"]]
                self.assertEqual(context["source_file_sha256"],
                                 hashlib.sha256(self.skill_bytes("mixed-run", source["source_ref"])).hexdigest())
        for bad in (unused, "forged-ref"):
            self.assert_skill_denied(404, "mixed-run", bad)
        self.assert_skill_denied(403, "mixed-run", sources[0]["source_ref"])
        self.assert_skill_denied(403, "mixed-run", sources[1]["source_ref"], user=self.other)
        other_run, _ = self.commit_skill("other-run", self.units[1:2])
        self.assert_skill_denied(404, "other-run", sources[1]["source_ref"])
        self.assert_skill_denied(404, "mixed-run", other_run["knowledge_grounding"]["sources"][1]["source_ref"])
        ref = sources[1]["source_ref"]
        a = self.skill_bytes("mixed-run", ref)
        self.document("B", "drug", (), existing_file=self.context["source_file_id"])
        self.assertEqual(a, self.skill_bytes("mixed-run", ref))
        self.conn.execute("UPDATE kb_documents SET owner_user_id=%s WHERE doc_id='drug'", (OTHER,))
        self.assert_skill_denied(403, "mixed-run", ref)
        self.conn.execute("UPDATE kb_documents SET owner_user_id=%s WHERE doc_id='drug'", (OWNER,))
        self.conn.execute("UPDATE document_retrieval_projections SET activated_at=NULL WHERE projection_id=%s",
                          (self.context["retrieval_projection_id"],))
        self.assert_skill_denied(404, "mixed-run", ref)
        self.conn.execute("UPDATE document_retrieval_projections SET activated_at=%s WHERE projection_id=%s",
                          (STAMP, self.context["retrieval_projection_id"]))
        self.conn.execute("UPDATE kb_chunks SET page_no=2 WHERE kb_chunk_id=%s", (self.units[0]["chunk_id"],))
        self.assert_skill_denied(404, "mixed-run", ref)
        self.conn.execute("UPDATE kb_chunks SET page_no=1 WHERE kb_chunk_id=%s", (self.units[0]["chunk_id"],))
        self.conn.execute("UPDATE files SET lifecycle_status='deleted' WHERE file_id=%s", (self.context["source_file_id"],))
        self.assert_skill_denied(403, "mixed-run", ref)

    def test_skill_historical_current_file_bug_round2(self):
        result, _ = self.commit_skill("historical-run", self.units[:1])
        ref = result["knowledge_grounding"]["sources"][1]["source_ref"]
        a = self.skill_bytes("historical-run", ref)
        self.document("B", "drug", (), existing_file=self.context["source_file_id"])
        self.assertEqual(a, self.skill_bytes("historical-run", ref))
        self.document("C", "drug", ("Replacement PDF",))
        self.assertEqual(hashlib.sha256(a).hexdigest(), hashlib.sha256(self.skill_bytes("historical-run", ref)).hexdigest())

    def test_pinned_document_real_source_key_readback(self):
        from backend.tests.unit.test_document_grounded_chat_service import _v2_result
        self.canonical_location_artifacts()
        self.conn.execute("UPDATE chat_sessions SET document_context_json=%s WHERE session_id=%s",
                          (json.dumps(self.context), SESSION))
        candidate = {**self.units[0], "source_bucket": "ordinary_kb"}
        claim = {"question_unit_id": "q1", "text": candidate["text"],
                 "supports": [{"candidate_id": candidate["candidate_id"], "exact_quote": candidate["text"]}]}
        answer = grounded.project_v2_document_answer(_v2_result(resolved=[claim], candidates=[candidate]),
                                                      document_contexts=[self.context])
        self.assertEqual("possible_distillation_gap", answer["answer_status"])
        self.assertEqual(1, len(answer["raw_block_matches"]))
        message = self.commit_chat("pinned", {"document_grounded_answer": answer}, answer["answer_markdown"])
        saved = self.history_artifact(message)["document_grounded_answer"]
        key = saved["raw_block_matches"][0]["source_key"]
        read = chat.api_get_document_answer_source
        original = read(SESSION, message, key, current_user=self.actor)
        self.assertEqual(candidate["text"], original["source_text"])
        self.assertEqual(candidate["page_no"], original["page_no"])
        self.assertEqual(key, original["source_key"])
        location = chat.api_document_citation_original
        args = (SESSION, message, key)
        self.assert_original(location, args)
        self.assert_http(403, location, *args, 'meta', current_user=self.other)
        self.assert_http(404, read, SESSION, message, "raw_" + "0"*32, current_user=self.actor)
        self.assert_http(403, read, SESSION, message, key, current_user=self.other)
        other_message = self.commit_chat("pinned-other", {"knowledge_grounding": self.grounding(self.units[1:2])[0]}, "Another result.")
        self.assert_http(409, read, SESSION, other_message, key, current_user=self.actor)
        self.document("B", "drug", (), existing_file=self.context["source_file_id"])
        self.conn.commit()
        self.assert_http(400, read, SESSION, message, key, current_user=self.actor)
        self.assert_http(400, location, *args, "download", current_user=self.actor)
        self.document("C", "drug", ("Replacement",))
        self.conn.commit()
        self.assert_http(400, read, SESSION, message, key, current_user=self.actor)

    def canonical_location_artifacts(self, context=None):
        """Replace fixture-only projection IDs with genuine immutable v3 artifacts."""
        from app.services.document_distillation_scope import canonical_hash
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
        from app.services.document_retrieval_projection_repository_service import persist_retrieval_projection
        from app.services.document_ir_repository_service import DOCUMENT_IR_FILE

        ctx = context or self.context
        parse = ctx['parse_run_id']
        projection = ctx['retrieval_projection_id']
        rows = self.conn.execute('SELECT * FROM kb_chunks WHERE parse_run_id=%s ORDER BY chunk_order', (parse,)).fetchall()
        blocks = []
        for i, row in enumerate(rows, 1):
            ref = json.loads(row['source_ref_json'])
            blocks.append({'block_id': ref['block_id'], 'block_kind': 'paragraph', 'role_hint': 'body',
                           'page_no': row['page_no'], 'order_index': i, 'page_order_index': i,
                           'text': row['evidence_text'], 'bbox': ref['bbox'],
                           'bbox_space': 'page_image_normalized_1000/v1'})
        ir = {'schema_version': 'document_ir/v3', 'source_id': ctx['document_id'], 'parse_run_id': parse,
              'source_file_sha256': ctx['source_file_sha256'], 'page_semantics': 'physical_page', 'blocks': blocks,
              'tables': [], 'table_rows': [], 'table_cells': [], 'figures': []}
        ir['ir_hash'] = canonical_hash(ir)
        annotation = build_document_structure_annotation(ir, source_document_id=ctx['document_id'],
                                                        parse_run_id=parse, annotation_id='annotation')
        proj = build_document_retrieval_projection_v3(ir, annotation, source_document_id=ctx['document_id'],
            parse_run_id=parse, projection_id=projection, file_id=ctx['source_file_id'], doc_title=ctx['document_title'],
            embedding_identity={'model': 'test', 'revision': 'v1', 'dimension': 8})
        saved = persist_retrieval_projection(proj, projection_write_token='fixture', storage_root=self.root)['record']
        ir_path = self.root / (parse + "-" + DOCUMENT_IR_FILE)
        ir_path.write_text(json.dumps(ir, ensure_ascii=False))
        ctx['document_ir_hash'] = ir['ir_hash']
        paths = {'files': {DOCUMENT_IR_FILE: str(ir_path)}, 'hashes': {DOCUMENT_IR_FILE: canonical_hash(ir)}}
        self.conn.execute('UPDATE document_parse_runs SET document_ir_hash=%s,artifact_paths_json=%s WHERE parse_run_id=%s',
                          (ir['ir_hash'], json.dumps(paths), parse))
        self.conn.execute('''UPDATE document_retrieval_projections SET schema_version=%s,projection_identity_hash=%s,
                          projection_hash=%s,artifact_path=%s WHERE projection_id=%s''',
                          (saved['schema_version'], saved['projection_identity_hash'], saved['projection_hash'], saved['artifact_path'], projection))
        units = []
        for row in rows:
            chunk = next(c for c in proj['chunks'] if c['source_ref'].get('block_id') == json.loads(row['source_ref_json'])['block_id'] and c['evidence_text'] == row['evidence_text'])
            self.conn.execute('''UPDATE kb_chunks SET kb_chunk_id=%s,source_unit_id=%s,paragraph_id=%s,source_ref_json=%s,
                              evidence_text_hash=%s WHERE kb_chunk_id=%s''',
                              (chunk['chunk_id'], chunk['source_unit_id'], chunk['paragraph_id'], json.dumps(chunk['source_ref']),
                               chunk['evidence_text_hash'], row['kb_chunk_id']))
            self.conn.execute('UPDATE retrieval_chunks SET chunk_id=%s,paragraph_id=%s WHERE chunk_id=%s',
                              (chunk['chunk_id'], chunk['paragraph_id'], row['kb_chunk_id']))
        auth = AuthorizationContext(kind='user_chat', actor_user_id=OWNER, session_id=SESSION)
        resolved, exact = reading._resolve_bound_canonical_scope(self.conn, context=ctx, authorization_context=auth)
        for old in rows:
            chunk = next(c for c in proj['chunks'] if c['source_ref'].get('block_id') == json.loads(old['source_ref_json'])['block_id'] and c['evidence_text'] == old['evidence_text'])
            row = open_canonical_children(self.conn, resolved_scope=resolved, exact_scope=exact, chunk_ids=[chunk['chunk_id']])[0]
            units.append(reading._candidate_from_row(context=ctx, exact=exact, row=row, unit_ref='unit-'+chunk['chunk_id']))
        self.units = units
        self.conn.commit()
        return ir_path

    def assert_original(self, fn, args, *, suggest_review=True):
        metadata = fn(*args, 'meta', current_user=self.actor)
        result = fn(*args, 'citation-location', current_user=self.actor)
        self.assertEqual(metadata['citation_location'], result['citation_location'])
        self.assertEqual(metadata['citation_location'], fn(*args, 'citation-location', current_user=self.actor,
                                                           geometry_only=True)['citation_location'])
        self.assertEqual(suggest_review, result['suggest_review'])
        self.assertTrue(result['citation_location']['pages'][0]['boxes'])
        file = fn(*args, 'download', current_user=self.actor)
        self.assertEqual('application/pdf', file.media_type)
        self.assertEqual(result['citation_location']['source_file_sha256'], hashlib.sha256(Path(file.path).read_bytes()).hexdigest())
        self.assertEqual(result['citation_location']['source_file_sha256'], file.headers['X-Source-File-Sha256'])
        return result

    def persist_table_version(self, ctx, ir):
        from app.services.document_distillation_scope import canonical_hash
        from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields
        from app.services.document_parse_orchestrator_service import persist_document_ir_rows
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
        from app.services.document_retrieval_projection_repository_service import persist_retrieval_projection
        from app.services.document_ir_repository_service import DOCUMENT_IR_FILE

        doc, parse, projection = ctx['document_id'], ctx['parse_run_id'], ctx['retrieval_projection_id']
        ir = rebuild_document_ir_derived_fields({**ir, 'source_id': doc, 'source_document_id': doc,
            'parse_run_id': parse, 'source_file_sha256': ctx['source_file_sha256']})
        annotation = build_document_structure_annotation(ir, source_document_id=doc, parse_run_id=parse,
                                                        annotation_id='annotation')
        proj = build_document_retrieval_projection_v3(ir, annotation, source_document_id=doc, parse_run_id=parse,
            projection_id=projection, file_id=ctx['source_file_id'], doc_title=ctx['document_title'],
            embedding_identity={'model': 'test', 'revision': 'v1', 'dimension': 8})
        saved = persist_retrieval_projection(proj, projection_write_token='fixture', storage_root=self.root)['record']
        ir_path = self.root / (parse + '-' + DOCUMENT_IR_FILE)
        ir_path.write_text(json.dumps(ir, ensure_ascii=False))
        ctx['document_ir_hash'] = ir['ir_hash']
        paths = {'files': {DOCUMENT_IR_FILE: str(ir_path)}, 'hashes': {DOCUMENT_IR_FILE: canonical_hash(ir)}}
        self.conn.execute('UPDATE document_parse_runs SET document_ir_hash=%s,artifact_paths_json=%s WHERE parse_run_id=%s',
                          (ir['ir_hash'], json.dumps(paths), parse))
        self.conn.execute('''UPDATE document_retrieval_projections SET schema_version=%s,projection_identity_hash=%s,
                          projection_hash=%s,artifact_path=%s WHERE projection_id=%s''',
                          (saved['schema_version'], saved['projection_identity_hash'], saved['projection_hash'], saved['artifact_path'], projection))
        persist_document_ir_rows(self.conn, parse_run_id=parse, document_ir=ir, coverage_ledger={})
        for chunk in proj['chunks']:
            self.conn.execute('''INSERT INTO kb_chunks(kb_chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,
                source_unit_id,page_no,paragraph_id,chunk_order,semantic_parent_id,child_order_in_parent,
                evidence_text,evidence_text_hash,section_path_json,source_ref_json,chunk_kind,chunk_text,created_at)
                VALUES (%s,%s,%s,%s,'canonical',%s,%s,%s,%s,%s,%s,%s,%s,'[]',%s,%s,%s,%s)''',
                (chunk['chunk_id'], doc, parse, projection, chunk['source_unit_id'], chunk['page_no'],
                 chunk['paragraph_id'], chunk['chunk_order'], chunk['semantic_parent_id'], chunk['child_order_in_parent'],
                 chunk['evidence_text'], chunk['evidence_text_hash'], json.dumps(chunk['source_ref']),
                 chunk['chunk_kind'], chunk['evidence_text'], STAMP))
            self.conn.execute("INSERT INTO retrieval_chunks VALUES (%s,%s,%s,%s,%s,%s,%s,'kb',true,'active','{}')",
                              (chunk['chunk_id'], doc, parse, projection, chunk['page_no'],
                               chunk['paragraph_id'], chunk['evidence_text']))
        self.conn.commit()
        return next(c for c in proj['chunks'] if c['source_ref'].get('row_index') == 4
                    and c['source_ref'].get('unit_kind') == 'table_row')

    def test_ordinary_controlled_table_original_after_cell_text_repair(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        from app.services.document_distillation_scope import sha256_uri
        from app.services.document_mineru_ir_service import assign_table_header_paths
        from app.services.document_structure_contract import apply_table_matrix_contract
        from app.services.document_table_cell_text_repair import asset_hash
        from backend.tests.unit.test_table_cell_text_repair import fixture

        # An actual PDF, two immutable versions of the same source, and the
        # regular ordinary-turn owner contract. Only generation is simulated.
        old_ir = fixture(bbox=False)
        first = self.document('A', 'table-fixture', ('Inventory', 'Quantity m2', 'Inventory Quantity m2'))
        old_chunk = self.persist_table_version(first, old_ir)

        def publish(ctx, chunk, key):
            settings = replace(get_settings(), document_source_quote_experiment_enabled=True,
                               default_agent_composable_qfo_enabled=True)
            with patch.object(contracts, 'get_settings', return_value=settings):
                contract = contracts.build_composable_qfo_contract(self.conn, chat_session_id=SESSION,
                    actor_user_id=OWNER, is_admin=False, kb_scope={'doc_ids': [ctx['document_id']]})
            self.assertIsNotNone(contract)
            scope = contract['document_context']
            doc = {**scope['documents'][0], 'medical_evidence_contract': scope['medical_evidence_contract']}
            auth = AuthorizationContext(kind='user_chat', actor_user_id=OWNER, session_id=SESSION)
            resolved, exact = reading._resolve_bound_canonical_scope(self.conn, context=doc, authorization_context=auth)
            row = open_canonical_children(self.conn, resolved_scope=resolved, exact_scope=exact,
                                          chunk_ids=[chunk['chunk_id']])[0]
            unit = reading._candidate_from_row(context=doc, exact=exact, row=row, unit_ref='unit-' + chunk['chunk_id'])
            self.assertEqual(chunk['evidence_text_hash'], unit['projection_evidence_text_hash'])
            self.assertNotEqual(chunk['evidence_text_hash'], unit['evidence_text_hash'])
            result = self.build_publication(scope, unit)
            frozen = {'composable_qfo_contract': contract, 'composable_qfo_contract_hash': canonical_sha256(contract)}
            self.conn.execute('''INSERT INTO agent_host_runs(runtime_run_id,runtime_session_id,attempt_id,
                capability_state_json,capability_state_hash,orchestration_state_json,orchestration_state_hash,
                runtime_counters_json,runtime_counters_hash,frozen_target_json,frozen_target_hash)
                VALUES (%s,%s,'fixture','{}','fixture','{}','fixture','{}','fixture',%s::jsonb,%s)''',
                ('agent_run_' + key, 'runtime-' + SESSION, json.dumps(frozen), canonical_sha256(frozen)))
            body = result['body_markdown']
            message = self.commit_chat(key, {'controlled_excerpt_publication': result}, body)
            return (SESSION, message, result['publication_hash'], result['excerpts'][0]['source_ref']), result['excerpts'][0]

        fn = chat.api_controlled_citation_original
        old_args, old_excerpt = publish(first, old_chunk, 'table-before-correction')
        old_location = self.assert_original(fn, old_args)
        # Change a cell's literal and regenerate the matrix, row IDs, HTML and
        # exact projection as the cell-text repair does for a new version.
        repaired = deepcopy(old_ir)
        table = repaired['tables'][0]
        target = next(c for c in repaired['table_cells'] if c['cell_id'] == 'table1-4-1')
        target['text'] = 'Quantity m²'
        target['text_hash'] = sha256_uri(target['text'])
        table['header_rows_json'] = assign_table_header_paths(repaired['table_cells'])
        apply_table_matrix_contract(table, repaired['table_cells'])
        table['repair_hash'] = sha256_uri('cell correction')
        table['table_asset_hash'] = asset_hash(table, repaired['table_cells'])
        second = self.document('B', 'table-fixture', (), existing_file=first['source_file_id'])
        new_chunk = self.persist_table_version(second, repaired)
        new_args, new_excerpt = publish(second, new_chunk, 'table-after-correction')
        self.assertIn('Quantity m3', old_excerpt['text'])
        self.assertIn('Quantity m²', new_excerpt['text'])
        self.assertNotEqual(old_excerpt['content_hash'], new_excerpt['content_hash'])
        self.assertNotEqual(old_chunk['source_ref']['row_id'], new_chunk['source_ref']['row_id'])
        # The answer committed before the repair keeps opening the version it
        # cited (old cell text), exactly as before; the new answer opens B.
        self.assertEqual(old_location, self.assert_original(fn, new_args))
        self.assertEqual(old_location, self.assert_original(fn, old_args))
        for action in ('meta', 'download', 'citation-location'):
            self.assert_http(403, fn, *new_args, action, current_user=self.other)
            self.assert_http(403, fn, *old_args, action, current_user=self.other)
            self.assert_http(404, fn, *new_args[:2], *old_args[2:], action, current_user=self.actor)
        # A live P1 row changed behind the immutable projection remains denied;
        # the untouched cited A row still opens.
        self.conn.execute('UPDATE kb_chunks SET evidence_text=%s WHERE kb_chunk_id=%s', ('tampered', new_chunk['chunk_id']))
        self.conn.commit()
        self.assert_http(409, fn, *new_args, 'meta', current_user=self.actor)
        self.assertEqual(old_location, self.assert_original(fn, old_args))
        self.conn.execute('UPDATE kb_chunks SET evidence_text=%s WHERE kb_chunk_id=%s', ('tampered', old_chunk['chunk_id']))
        self.conn.commit()
        self.assert_http(409, fn, *old_args, 'meta', current_user=self.actor)

    def test_controlled_exact_pair_and_text_only_file_denial(self):
        self.canonical_location_artifacts()
        ctx = self.controlled_contract()
        a, b = [self.build_publication(ctx, unit) for unit in self.units[:2]]
        fn = chat.api_controlled_citation_original
        standalone = self.commit_chat('hl-controlled-alone', {'controlled_excerpt_publication': a}, a['body_markdown'])
        standalone_args = (SESSION, standalone, a['publication_hash'], a['excerpts'][0]['source_ref'])
        standalone_result = self.assert_original(fn, standalone_args)
        body = render_composable_response_text(ordinary_text='', publications=[a,b], failed_local_qfo_count=0)
        message = self.commit_chat('hl-controlled', {'composable_evidence_publications': [a,b],
            'controlled_excerpt_publication': b, 'composable_response_parts': {
            'publication_hashes': [a['publication_hash'], b['publication_hash']], 'ordinary': None, 'failed_local_qfo_count': 0}}, body)
        args = (SESSION, message, a['publication_hash'], a['excerpts'][0]['source_ref'])
        self.assertEqual(standalone_result, self.assert_original(fn, args))
        self.assert_original(fn, (SESSION, message, b['publication_hash'], b['excerpts'][0]['source_ref']))
        for action in ('meta', 'download', 'citation-location'):
            self.assert_http(404, fn, SESSION, standalone, b['publication_hash'], b['excerpts'][0]['source_ref'], action, current_user=self.actor)
            self.assert_http(404, fn, SESSION, message, a['publication_hash'], b['excerpts'][0]['source_ref'], action, current_user=self.actor)
            self.assert_http(403, fn, *args, action, current_user=self.other)
        self.conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (OTHER,self.context['source_file_id']))
        self.conn.commit()
        self.assertEqual(a['body_markdown']+'\n\n---\n\n'+b['body_markdown'], chat.api_export_controlled_publication(SESSION,message,current_user=self.actor).body.decode())
        for action in ('meta', 'download'):
            self.assert_http(404, fn, *args, action, current_user=self.actor)
        self.assertIsNone(fn(*args, 'citation-location', current_user=self.actor)['citation_location'])
        self.assertIsNone(fn(*args, 'citation-location', current_user=self.actor, geometry_only=True)['citation_location'])

    def test_historical_chat_location_and_original_identity(self):
        ir_path = self.canonical_location_artifacts()
        grounding, _ = self.grounding(self.units[:1])
        message = self.commit_chat('hl-history', {'knowledge_grounding': grounding}, 'Original.')
        ref = grounding['sources'][0]['source_ref']
        args = (SESSION, message, ref)
        fn = chat.api_chat_knowledge_citation_location
        first = fn(*args, current_user=self.actor)
        self.assertTrue(first['citation_location']['pages'][0]['boxes'])
        a = self.chat_bytes(message, ref)
        for version in ('B','C'):
            self.document(version, 'drug', ('Replacement PDF',) if version == 'C' else (),
                          **({'existing_file': self.context['source_file_id']} if version == 'B' else {}))
            self.conn.commit()
            self.assertEqual(first, fn(*args, current_user=self.actor))
            self.assertEqual(a, self.chat_bytes(message, ref))
        old_ir = ir_path.read_bytes()
        ir_path.write_bytes(b'{}')
        self.assertIsNone(fn(*args, current_user=self.actor)['citation_location'])
        ir_path.write_bytes(old_ir)
        self.assertEqual(first, fn(*args, current_user=self.actor))
        self.assert_http(403, fn, *args, current_user=self.other)
        self.assert_http(403, fn, *args, current_user=self.other, geometry_only=True)
        path = self.root / f"{self.context['source_file_id']}.pdf"
        data = path.read_bytes()
        path.write_bytes(data+b'corrupted')
        self.assert_chat_denied(404, message, ref)
        self.assert_http(404, fn, *args, current_user=self.actor)
        path.write_bytes(data)
        self.conn.execute("UPDATE files SET lifecycle_status='deleted' WHERE file_id=%s", (self.context['source_file_id'],))
        self.conn.commit()
        self.assert_chat_denied(404, message, ref)
        self.assert_http(404, fn, *args, current_user=self.actor)

    def test_source_qa_original_lifecycle_and_all_resource_rejections(self):
        self.canonical_location_artifacts()
        self.commit_source_qa()
        fn = chat.api_source_qa_citation_original
        args = (SESSION, 'qa-1', 'S1')
        first = self.assert_original(fn, args)
        self.document('C','drug',('Replacement PDF',))
        self.conn.commit()
        self.assertEqual(first, self.assert_original(fn, args))
        def reject_all(status):
            self.assert_http(status, chat.api_source_qa_source, *args, current_user=self.actor)
            for action in ('meta', 'download', 'citation-location'):
                self.assert_http(status, fn, *args, action, current_user=self.actor)
        for table, column, value, original, key, identity, status in (
            ('kb_documents','doc_title','Changed title',self.context['document_title'],'doc_id','drug',409),
            ('kb_documents','owner_user_id',OTHER,OWNER,'doc_id','drug',403),
            ('document_retrieval_projections','activated_at',None,STAMP,'projection_id',self.context['retrieval_projection_id'],409),
            ('kb_chunks','page_no',2,1,'kb_chunk_id',self.units[0]['chunk_id'],409),
            ('kb_chunks','evidence_text','Changed text',self.units[0]['text'],'kb_chunk_id',self.units[0]['chunk_id'],409),
        ):
            update = sql.SQL('UPDATE {} SET {}=%s WHERE {}=%s').format(sql.Identifier(table),sql.Identifier(column),sql.Identifier(key))
            self.conn.execute(update,(value,identity)); self.conn.commit()
            reject_all(status)
            self.conn.execute(update,(original,identity)); self.conn.commit()
            self.assertEqual(first, self.assert_original(fn, args))
        for action in ('meta','download','citation-location'):
            self.assert_http(404, fn, SESSION, 'qa-1', 'S2', action, current_user=self.actor)
            self.assert_http(403, fn, *args, action, current_user=self.other)
            self.assert_http(404, fn, 'same-owner-session', 'qa-1', 'S1', action, current_user=self.actor)
        self.conn.execute("UPDATE files SET lifecycle_status='deleted' WHERE file_id=%s",(self.context['source_file_id'],))
        self.conn.commit()
        self.assertEqual(self.units[0]['text'],chat.api_source_qa_source(*args,current_user=self.actor)['text'])
        for action in ('meta','download'):
            self.assert_http(404, fn, *args, action, current_user=self.actor)
        self.assertIsNone(fn(*args, 'citation-location', current_user=self.actor)['citation_location'])

    def test_skill_location_by_exact_ref_drug_fee_lab(self):
        self.add_unit(self.context, 3, 1, "Only 4 hours.")
        self.canonical_location_artifacts()
        units = list(self.units)
        for doc, text in (('fee','Fee 12.'), ('lab','pH >= 6.')):
            context = self.document('A',doc,(text,))
            self.add_unit(context,0,1,text)
            self.canonical_location_artifacts(context)
            units.extend(self.units)
        self.units = units
        result, unused = self.commit_skill('hl-run', units)
        refs = result['knowledge_grounding']['sources']
        fn = skill_runs.get_run_citation_location
        locations = [fn('hl-run', ref['source_ref'], current_user=self.actor) for ref in refs[1:]]
        pages = [result['citation_location']['pages'][0] for result in locations]
        self.assertEqual([1,1,2,1,1,1],[p['page_no'] for p in pages])
        self.assertTrue(all(p['boxes'] for p in pages))
        self.assertEqual(pages[0],pages[3])
        self.assertEqual({'drug','fee','lab'}, {ref['document_id'] for ref in refs[1:]})
        from app.services.chat_inline_artifact_service import build_skill_tool_result
        payload = build_skill_tool_result('Fixture', result)
        self.assertEqual(refs,payload['knowledge_grounding']['sources'])
        original = self.skill_bytes('hl-run', refs[1]['source_ref'])
        self.document('C','drug',('Replacement PDF',))
        self.conn.commit()
        self.assertEqual(locations[0],fn('hl-run',refs[1]['source_ref'],current_user=self.actor))
        self.assertEqual(original,self.skill_bytes('hl-run',refs[1]['source_ref']))
        self.assert_http(404,fn,'hl-run',unused,current_user=self.actor)
        self.assert_http(404,fn,'hl-run',unused,current_user=self.actor,geometry_only=True)

    def test_all_three_owners_old_and_new_original_after_reparse_and_replacement(self):
        self.canonical_location_artifacts()
        from app.api.v1 import general_tasks

        def create(key):
            grounding, _ = self.grounding(self.units[:1])
            message = self.commit_chat('version-chat-' + key, {'knowledge_grounding': grounding}, 'Original.')
            chat_ref = grounding['sources'][0]['source_ref']
            run_id = 'version-run-' + key
            run, _ = self.commit_skill(run_id, self.units[:1])
            skill_ref = run['knowledge_grounding']['sources'][1]['source_ref']
            turn = 'version-qa-' + key
            self.commit_source_qa(turn)
            return message, chat_ref, run_id, skill_ref, turn

        def snapshot(keys, *, suggest_review=True):
            message, chat_ref, run_id, skill_ref, turn = keys
            previews = [chat.api_chat_knowledge_citation_location(SESSION, message, chat_ref, current_user=self.actor, geometry_only=True),
                        skill_runs.get_run_citation_location(run_id, skill_ref, current_user=self.actor, geometry_only=True),
                        general_tasks.get_run_citation_location(run_id, skill_ref, current_user=self.actor, geometry_only=True)]
            chat_location = chat.api_chat_knowledge_citation_location(SESSION, message, chat_ref, current_user=self.actor)
            run_location = skill_runs.get_run_citation_location(run_id, skill_ref, current_user=self.actor)
            self.assertEqual(run_location, general_tasks.get_run_citation_location(run_id, skill_ref, current_user=self.actor))
            qa_location = self.assert_original(chat.api_source_qa_citation_original, (SESSION, turn, 'S1'), suggest_review=suggest_review)
            for result in (chat_location, run_location, qa_location):
                self.assertTrue(result['citation_location']['pages'][0]['boxes'])
                self.assertEqual(chat_location, result)
            for preview in previews:
                self.assertEqual(chat_location['citation_location'], preview['citation_location'])
            self.assertEqual(self.chat_bytes(message, chat_ref), self.skill_bytes(run_id, skill_ref))
            return chat_location

        old = create('A')
        original = snapshot(old)
        self.document('B', 'drug', (), existing_file=self.context['source_file_id'])
        self.conn.commit()
        self.assertEqual(original, snapshot(old))
        self.context = self.document('C', 'drug', ('Replacement PDF\nOnly 4 hours.', 'Replacement condition.'))
        self.add_unit(self.context, 0, 1, 'Only 4 hours.')
        self.add_unit(self.context, 1, 1, 'Replacement condition.')
        self.canonical_location_artifacts()
        new = create('C')
        replacement = snapshot(new, suggest_review=False)
        self.assertNotEqual(original['citation_location']['source_file_sha256'], replacement['citation_location']['source_file_sha256'])
        self.assertNotEqual(original['citation_location']['pages'][0]['boxes'], replacement['citation_location']['pages'][0]['boxes'])
        self.assertEqual(original, snapshot(old))
