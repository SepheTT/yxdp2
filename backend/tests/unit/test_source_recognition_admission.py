import copy
import json
import time
import unittest
from unittest.mock import MagicMock, patch

from app.services import document_evidence_status_service as status
from app.services import source_qa_contract as qa
from backend.tests.unit.test_document_evidence_recognition import publish


def paragraph_publication():
    from app.services import document_source_reading_service as reader
    from app.services import document_source_quote_publication_service as quote
    from backend.tests.unit.test_document_source_reading_service import _medical_context, _row, _scope
    from backend.tests.unit.test_document_source_quote_publication_service import _base_context

    context = quote.bind_controlled_excerpt_publication({**_base_context(), **_medical_context()})
    row = _row()
    row["source_ref"] = {
        "source_boundary_receipt": {
            "contract_version": "mineru_source_bound/v1",
            "quality_issues": ["source_pdf_bbox_text_mismatch"],
        }
    }
    unit = reader._raw_candidate_from_row(context=context, exact=_scope().canonical_scopes[0], row=row, unit_ref="ref")
    excerpt = quote._validate_full_unit(context, unit)
    publication = quote._publication(context=context, status="published", excerpts=[excerpt])
    quote._validate_publication(publication, context=context)
    return context, unit, publication


class RecognitionAdmissionTests(unittest.TestCase):
    def test_reader_model_and_publication_preserve_program_recognition(self):
        from app.services.source_qa_service import model_sources
        from app.services.chat_message_adapter import _controlled_excerpt_from_artifact

        _, unit, publication = paragraph_publication()
        self.assertEqual(unit["evidence_recognition"]["schema_version"], status.BLOCK_SCHEMA)
        self.assertEqual(publication["schema_version"], "document-source-excerpt-publication/v12")
        visible = model_sources({"S1": unit}, qa.VERSION)[0]
        from app.services.document_source_public_view import recognition_view, publication_view

        self.assertEqual(visible["evidence_recognition"], recognition_view(unit["evidence_recognition"]))
        self.assertIn("Unreviewed", visible["recognition_policy"])
        self.assertEqual(
            publication_view(publication),
            _controlled_excerpt_from_artifact({"controlled_excerpt_publication": publication}),
        )

    def test_source_qa_finish_persists_notice_for_history_copy_and_export(self):
        from app.services import source_qa_service as service
        from app.services.chat_message_adapter import core_to_ui_messages

        _, unit, _ = paragraph_publication()
        for legacy in (False, True):
            frozen = qa.freeze(question="q", actor="u", session_id="s", context={}, history=[], scope={})
            if legacy:
                frozen.pop("recognition_policy")
                frozen.pop("hash")
                frozen["hash"] = qa.digest(frozen)
            row = {
                "state": "running",
                "chat_session_id": "s",
                "client_message_id": "m",
                "runtime_session_id": "r",
                "dispatch_context_json": {
                    "runtime_run_id": "r",
                    "source_qa": frozen,
                    "source_qa_execution": {"token": "t", "sources": {"S1": unit}, "deadline_epoch": time.time() + 60},
                },
            }
            cm = MagicMock()
            cm.__enter__.return_value = MagicMock()
            with patch.object(service, "get_conn", return_value=cm), patch.object(
                service, "fetch_one", side_effect=[row, {"user_id": "u", "runtime_lifecycle_state": "open"}]
            ), patch.object(service, "revalidate"), patch.object(service, "execute"), patch(
                "app.services.agent_runtime_chat_adapter._insert_message"
            ) as insert:
                service.finish("t", "t", {"body": "事实[S1]", "source_ids": ["S1"], "completeness": "answered"})
            message = insert.call_args_list[-1].kwargs
            history = core_to_ui_messages([{**message, "message_type": "text"}])[0]
            self.assertEqual(message["content"], history["content"])
            self.assertEqual(status.NOTICE in message["content"], not legacy)
            self.assertEqual("recognition_notice" in history["sourceQa"]["sources"]["S1"], not legacy)
            self.assertNotIn(unit["text"], json.dumps(history["sourceQa"]))

    def snapshot(self, unit, doc):
        candidate = {
            "doc_id": doc["document_id"],
            "parse_run_id": doc["parse_run_id"],
            "projection_id": doc["projection_id"],
            "chunk_id": unit["chunk_id"],
            "evidence_text_hash": unit["content_hash"],
        }
        return status.block_snapshot(candidate, {"quality_issues": ["source_pdf_bbox_text_mismatch"]})

    def test_block_snapshot_is_bound_to_exact_source_not_human_approval(self):
        doc = {"document_id": "d", "parse_run_id": "p", "projection_id": "v"}
        unit = {"chunk_id": "c", "content_hash": "sha256:content"}
        snapshot = self.snapshot(unit, doc)
        status.validate_snapshot(snapshot, unit, doc)
        for mutate in (
            lambda v: v.update(human_review="verified"),
            lambda v: v.update(schema_version="document-evidence-recognition/v3"),
            lambda v: v.update(source_proof={"segments": []}),
            lambda v: v["scope"].update(parse_run_id="other"),
            lambda v: v["scope"].update(content_hash="wrong"),
        ):
            bad = copy.deepcopy(snapshot)
            mutate(bad)
            with self.assertRaises(ValueError):
                status.validate_snapshot(bad, unit, doc)

    def test_new_publication_binds_block_notice_and_legacy_is_unchanged(self):
        _, _, _, result = publish()
        publication = result["publication"]
        original = copy.deepcopy(publication)
        core = status.validate_extension(publication)
        unit = core["excerpts"][0]
        # Use the real publication core to exercise version, hash and source
        # scope validation; semantic review is outside this mechanical test.
        unit.pop("structural_ref", None)
        unit["source_type"] = "paragraph"
        statuses = {unit["source_ref"]: self.snapshot(unit, core["document"])}
        extended = status.extend_publication(core, statuses)
        self.assertEqual(extended["schema_version"], "document-source-limited-explanation-publication/v14")
        self.assertIn("引用 1：PDF", extended["body_markdown"])
        restored = status.validate_extension(extended)
        self.assertEqual(restored["body_markdown"], core["body_markdown"])
        self.assertEqual(publication, original)
        extended["evidence_status_by_source_ref"][unit["source_ref"]]["human_review"] = "verified"
        with self.assertRaises(ValueError):
            status.validate_extension(extended)

    def test_source_qa_notice_uses_only_cited_units_and_old_turn_is_not_relabelled(self):
        frozen = qa.freeze(question="q", actor="u", session_id="s", context={}, history=[], scope={})
        sources = {
            "S1": {
                "text": "source",
                "evidence_recognition": {
                    "schema_version": status.BLOCK_SCHEMA,
                    "issue_codes": ["source_pdf_bbox_text_mismatch"],
                },
            },
            "S2": {"text": "unused"},
        }
        note = qa.source_recognition_notice(sources, ["S1"])
        self.assertIn(status.NOTICE, note)
        self.assertIn("[S1]", note)
        self.assertNotIn("[S2]", note)
        result = {"status": "success", "source_ids": ["S1"]}
        current = qa.display_result(version=qa.VERSION, turn_id="t", result=result, sources=sources, frozen=frozen)
        self.assertIn("recognition_notice", current["sources"]["S1"])
        old = dict(frozen)
        old.pop("recognition_policy")
        old.pop("hash")
        old["hash"] = qa.digest(old)
        historical = qa.display_result(version=qa.VERSION, turn_id="t", result=result, sources=sources, frozen=old)
        self.assertNotIn("recognition_notice", historical["sources"]["S1"])
        self.assertEqual(qa.source_recognition_notice(sources, []), "")
