"""Authorization and freshness rules of the *normal chat* knowledge source route.

Opening a cited source from an ordinary chat answer serves document bytes, so the
persisted `knowledge_grounding` receipt is a pointer and never an authorization
token. These tests pin the chain that stands between a `source_ref` and a file:

* exact session ownership at the API layer — `_require_session_owner`, so an
  admin who is not the owner is refused, unlike the artifact-read routes;
* exact membership in the payload of the one `chat_messages` row addressed by
  `(session_id, message_id)`, matched on `source_ref` only — no document id,
  chunk id or page from the request is honoured;
* the caller's *current* readable document set, the live locator, the live
  backing file.

They also pin that this route is not the DocumentGroundedAnswer document-sources
route: it never touches that resolver or a session's document context.
"""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import general_run_knowledge_source_service as svc
from app.services.knowledge_source_projection_service import (
    seal_persisted_source_receipt,
)

_SESSION_ID = "sess-1"
_OTHER_SESSION_ID = "sess-2"
_MESSAGE_ID = "msg-1"
_DOC_ID = "doc-1"
_FILE_ID = "file-1"
_SOURCE_REF = "src1-abc123"
_SHA = hashlib.sha256(b"%PDF-1.7 fixture").hexdigest()
_PARSE_RUN_ID = "parse-1"
_PROJECTION_ID = "projection-1"
_EVIDENCE_HASH = "e" * 64


def _source(**overrides) -> dict:
    """One server-sealed grounding source entry, as minted in production."""
    entry = {
        "source_ref": _SOURCE_REF,
        "source_kind": "kb",
        "document_id": _DOC_ID,
        "document_name": "PPI 临床应用指导原则",
        "chunk_id": "chunk-1",
        "page_no": 3,
        "parse_run_id": _PARSE_RUN_ID,
        "projection_id": _PROJECTION_ID,
        "retrieval_tier": "canonical",
        "lifecycle_identity": None,
        "lifecycle_hash": None,
        "locator_kind": "chunk",
        "excerpt": "质子泵抑制剂的适应症……",
        "evidence_text_hash": _EVIDENCE_HASH,
        "usage": "citation",
        "runtime_owner": "chat",
        "origin_run_id": None,
    }
    entry.update(overrides)
    if entry["locator_kind"] == "reference_file":
        entry["evidence_text_hash"] = None
    return seal_persisted_source_receipt(entry)


def _artifact_json(*sources: dict, status: str = "used", **extra) -> str:
    payload = {
        "knowledge_grounding": {
            "status": status,
            "scope": "system_kb",
            "sources": list(sources),
        }
    }
    payload.update(extra)
    return json.dumps(payload, ensure_ascii=False)


class _FakeDb:
    """Minimal SQL-shape-aware stand-in for the psycopg helpers."""

    def __init__(self) -> None:
        # keyed by (session_id, message_id) — the resolver must address both
        self.messages: dict[tuple[str, str], str | None] = {}
        self.docs: dict[str, dict] = {}
        self.chunks: list[dict] = []
        self.files: dict[str, dict] = {}
        self.parses: dict[str, dict] = {}
        self.message_queries: list[tuple[str, tuple]] = []

    def fetch_one(self, _conn, sql: str, params=()):  # noqa: ANN001 - test double
        if "FROM chat_messages" in sql:
            self.message_queries.append((sql, tuple(params)))
            key = (params[1], params[0])  # (session_id, message_id)
            if key not in self.messages:
                return None
            return {"artifact_json": self.messages[key]}
        if "FROM kb_documents" in sql:
            return self.docs.get(params[0])
        if "FROM kb_chunks" in sql:
            return self._match_chunk(sql, params)
        if "FROM document_parse_runs" in sql:
            return self.parses.get(params[0]) if params[1] == _DOC_ID else None
        if "FROM files" in sql:
            return self.files.get(params[0])
        raise AssertionError(f"unexpected query: {sql}")

    def _match_chunk(self, sql: str, params):  # noqa: ANN001 - test double
        if "kb_chunk_id = %s" in sql:
            chunk_id, doc_id = params[0], params[1]
            if "lifecycle_identity = %s" in sql:
                tier, identity, digest = params[2], params[3], params[4]
                page_no = params[5] if len(params) > 5 else None
                for row in self.chunks:
                    if row["kb_chunk_id"] != chunk_id or row["doc_id"] != doc_id:
                        continue
                    if row.get("retrieval_tier") != tier:
                        continue
                    if row.get("lifecycle_identity") != identity:
                        continue
                    if row.get("lifecycle_hash") != digest:
                        continue
                    if row.get("parse_run_id") is not None or row.get("projection_id") is not None:
                        continue
                    if page_no is not None and row.get("page_no") != page_no:
                        continue
                    if "evidence_text_hash = %s" in sql and row.get(
                        "evidence_text_hash"
                    ) != params[-1]:
                        continue
                    return {"evidence_text_hash": row.get("evidence_text_hash")}
                return None
            parse_run_id, projection_id = params[2], params[3]
            next_index = 4
            if "retrieval_tier = %s" in sql:
                if params[next_index] != "canonical":
                    return None
                next_index += 1
            page_no = params[next_index] if len(params) > next_index else None
            for row in self.chunks:
                if row["kb_chunk_id"] != chunk_id or row["doc_id"] != doc_id:
                    continue
                if row.get("parse_run_id") != parse_run_id:
                    continue
                if row.get("projection_id") != projection_id:
                    continue
                if page_no is not None and row.get("page_no") != page_no:
                    continue
                if "evidence_text_hash = %s" in sql and row.get(
                    "evidence_text_hash"
                ) != params[-1]:
                    continue
                return {"evidence_text_hash": row.get("evidence_text_hash")}
            return None
        if "lifecycle_identity = %s" in sql:
            doc_id, page_no, tier, identity, digest = params[:5]
            for row in self.chunks:
                if (
                    row["doc_id"] == doc_id
                    and row.get("page_no") == page_no
                    and row.get("retrieval_tier") == tier
                    and row.get("lifecycle_identity") == identity
                    and row.get("lifecycle_hash") == digest
                    and row.get("parse_run_id") is None
                    and row.get("projection_id") is None
                ):
                    if "evidence_text_hash = %s" in sql and row.get(
                        "evidence_text_hash"
                    ) != params[-1]:
                        continue
                    return {"evidence_text_hash": row.get("evidence_text_hash")}
            return None
        doc_id, page_no, parse_run_id, projection_id = params[:4]
        expected_tier = params[4] if len(params) > 4 else None
        for row in self.chunks:
            if (
                row["doc_id"] == doc_id
                and row.get("page_no") == page_no
                and row.get("parse_run_id") == parse_run_id
                and row.get("projection_id") == projection_id
                and (expected_tier is None or row.get("retrieval_tier") == expected_tier)
            ):
                if "evidence_text_hash = %s" in sql and row.get(
                    "evidence_text_hash"
                ) != params[-1]:
                    continue
                return {"evidence_text_hash": row.get("evidence_text_hash")}
        return None


class ChatMessageKnowledgeSourceResolverTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.file_path = Path(self._tmp.name) / "stored.pdf"
        self.file_path.write_bytes(b"%PDF-1.7 fixture")

        self.db = _FakeDb()
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(_source())
        self.db.docs[_DOC_ID] = {
            "doc_id": _DOC_ID,
            "doc_title": "PPI 临床应用指导原则",
            "source_file_id": _FILE_ID,
            "active_parse_run_id": _PARSE_RUN_ID,
            "active_retrieval_projection_id": _PROJECTION_ID,
            "retrieval_tier": "canonical",
            "lifecycle_identity": None,
            "lifecycle_hash": None,
        }
        self.db.chunks.append(
            {
                "kb_chunk_id": "chunk-1",
                "doc_id": _DOC_ID,
                "page_no": 3,
                "parse_run_id": _PARSE_RUN_ID,
                "projection_id": _PROJECTION_ID,
                "retrieval_tier": "canonical",
                "lifecycle_identity": None,
                "lifecycle_hash": None,
                "evidence_text_hash": _EVIDENCE_HASH,
            }
        )
        self.db.parses[_PARSE_RUN_ID] = {"source_file_id": _FILE_ID, "source_file_sha256": _SHA, "document_ir_hash": "ir"}
        self.db.files[_FILE_ID] = {
            "file_id": _FILE_ID,
            "original_name": "PPI 指导原则.pdf",
            "storage_backend": "local",
            "storage_key": "kb/2026/ppi.pdf",
            "stored_path": None,
            "file_sha256": _SHA,
            "file_size_bytes": self.file_path.stat().st_size,
            "lifecycle_status": "active",
        }

        self.readable_docs = [_DOC_ID]
        self.readable_calls: list[dict] = []
        # A session/run ACL call from this resolver would mean it is authorizing
        # session access itself, which is the API layer's job.
        self.acl_calls: list[dict] = []

        def _readable(_conn, *, user_id, is_admin=False):  # noqa: ANN001 - test double
            self.readable_calls.append({"user_id": user_id, "is_admin": is_admin})
            return list(self.readable_docs)

        def _check_access(_conn, **kwargs):  # noqa: ANN001 - test double
            self.acl_calls.append(kwargs)
            raise AssertionError("chat resolver must not perform object ACL checks")

        for target, replacement in (
            ("fetch_one", self.db.fetch_one),
            ("resolve_readable_doc_ids", _readable),
            ("check_object_read_access", _check_access),
            ("require_local_path", lambda _row: self.file_path),
        ):
            patcher = patch.object(svc, target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _resolve(
        self,
        *,
        session_id: str = _SESSION_ID,
        message_id: str = _MESSAGE_ID,
        source_ref: str = _SOURCE_REF,
        is_admin: bool = False,
    ):
        return svc.resolve_chat_message_knowledge_source(
            object(), session_id, message_id, source_ref, "user-1", is_admin
        )

    def _assert_error(self, expected_code: str, **kwargs):
        with self.assertRaises(ValueError) as ctx:
            self._resolve(**kwargs)
        self.assertEqual(str(ctx.exception), expected_code)

    def _set_lifecycle_source(self, tier: str) -> None:
        identity = f"identity-{tier}"
        digest = f"sha256:{tier}"
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(
                parse_run_id=None,
                projection_id=None,
                retrieval_tier=tier,
                lifecycle_identity=identity,
                lifecycle_hash=digest,
            )
        )
        self.db.docs[_DOC_ID].update(
            {
                "active_parse_run_id": None,
                "active_retrieval_projection_id": None,
                "retrieval_tier": tier,
                "lifecycle_identity": identity,
                "lifecycle_hash": digest,
            }
        )
        self.db.chunks[0].update(
            {
                "parse_run_id": None,
                "projection_id": None,
                "retrieval_tier": tier,
                "lifecycle_identity": identity,
                "lifecycle_hash": digest,
            }
        )

    # -- success -----------------------------------------------------------

    def test_resolves_verified_source_and_meta_hides_filesystem_path(self):
        resolved = self._resolve()

        self.assertEqual(resolved.file_path, self.file_path)
        self.assertEqual(resolved.file_id, _FILE_ID)
        self.assertEqual(resolved.file_sha256, _SHA)
        meta = resolved.to_meta()
        self.assertEqual(
            meta,
            {
                "source_kind": "kb",
                "source_id": _DOC_ID,
                "original_name": "PPI 临床应用指导原则.pdf",
                "content_type": "application/pdf",
                "preview_supported": "pdf",
                "etag": f'"kb-{_SOURCE_REF}-{_SHA[:12]}"',
                "content_length": self.file_path.stat().st_size,
            },
        )
        path_text = str(self.file_path)
        for value in meta.values():
            self.assertNotIn(str(self.file_path.parent), str(value))
            self.assertNotEqual(str(value), path_text)

    def test_canonical_and_lifecycle_receipts_replay_in_chat_history(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(
                retrieval_tier="canonical",
                lifecycle_identity=None,
                lifecycle_hash=None,
            )
        )
        self.assertEqual(self._resolve().document_id, _DOC_ID)
        for tier in ("approved_derived", "seed"):
            with self.subTest(tier=tier):
                self._set_lifecycle_source(tier)
                self.assertEqual(self._resolve().document_id, _DOC_ID)

    def test_same_pair_real_chunk_or_excerpt_substitution_breaks_the_seal(self):
        self.db.chunks.append(
            {
                **self.db.chunks[0],
                "kb_chunk_id": "chunk-2",
                "evidence_text_hash": "f" * 64,
            }
        )
        for mutation in (
            {
                "chunk_id": "chunk-2",
                "excerpt": "同一页的另一段真实原文",
                "evidence_text_hash": "f" * 64,
            },
            {"excerpt": "只改持久化摘录"},
        ):
            with self.subTest(mutation=mutation):
                tampered = _source()
                tampered.update(mutation)
                self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(tampered)
                self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_source_ref_scope_page_and_document_name_tamper_fail_closed(self):
        mutations = (
            ({"source_ref": "src2-forged"}, "src2-forged"),
            ({"projection_id": "projection-2"}, _SOURCE_REF),
            ({"page_no": 4}, _SOURCE_REF),
            ({"document_name": "伪造标题.pdf"}, _SOURCE_REF),
        )
        for mutation, requested_ref in mutations:
            with self.subTest(mutation=mutation):
                tampered = _source()
                tampered.update(mutation)
                self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(tampered)
                self._assert_error(
                    svc.ERR_SOURCE_UNAVAILABLE,
                    source_ref=requested_ref,
                )

    def test_live_evidence_hash_drift_is_unavailable(self):
        self.db.chunks[0]["evidence_text_hash"] = "f" * 64
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_rename_hydrates_current_title_without_changing_locator_identity(self):
        self.db.docs[_DOC_ID]["doc_title"] = "当前权威标题"
        resolved = self._resolve()
        self.assertEqual(resolved.source_ref, _SOURCE_REF)
        self.assertEqual(resolved.document_id, _DOC_ID)
        self.assertEqual(resolved.document_name, "当前权威标题.pdf")
        self.assertEqual(resolved.to_meta()["original_name"], "当前权威标题.pdf")

    def test_lifecycle_hash_tamper_and_mixed_scope_are_rejected(self):
        self._set_lifecycle_source("seed")
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(
                parse_run_id=None,
                projection_id=None,
                retrieval_tier="seed",
                lifecycle_identity="identity-seed",
                lifecycle_hash="sha256:forged",
            )
        )
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(
                retrieval_tier="seed",
                lifecycle_identity="identity-seed",
                lifecycle_hash="sha256:seed",
            )
        )
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_only_artifact_json_of_the_addressed_row_is_read(self):
        self._resolve()

        sql, params = self.db.message_queries[0]
        self.assertIn("SELECT artifact_json", sql)
        self.assertIn("message_id = %s", sql)
        self.assertIn("session_id = %s", sql)
        self.assertEqual(params, (_MESSAGE_ID, _SESSION_ID))
        # One row lookup, and no session/run ACL query of its own.
        self.assertEqual(len(self.db.message_queries), 1)
        self.assertEqual(self.acl_calls, [])

    def test_admin_flag_is_passed_through_to_the_readable_doc_resolver(self):
        self._resolve(is_admin=True)
        self.assertEqual(self.readable_calls[-1], {"user_id": "user-1", "is_admin": True})

    def test_grounding_alongside_a_real_artifact_still_resolves(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(), markdown_artifact={"title": "报告"}
        )
        self.assertEqual(self._resolve().document_id, _DOC_ID)

    # -- exact message membership -----------------------------------------

    def test_unknown_message_is_message_not_found(self):
        self._assert_error(svc.ERR_MESSAGE_NOT_FOUND, message_id="msg-nope")

    def test_message_of_another_session_cannot_be_opened_through_this_session(self):
        # The same message id exists, but under a session the owner check did not
        # cover, so pairing it with this session must resolve to nothing.
        self.db.messages[(_OTHER_SESSION_ID, "msg-9")] = _artifact_json(_source())
        self._assert_error(svc.ERR_MESSAGE_NOT_FOUND, message_id="msg-9")

    def test_blank_session_or_message_id_is_message_not_found(self):
        self._assert_error(svc.ERR_MESSAGE_NOT_FOUND, session_id="  ")
        self._assert_error(svc.ERR_MESSAGE_NOT_FOUND, message_id="")

    def test_source_ref_not_cited_by_this_message_is_not_found(self):
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND, source_ref="src9-other")

    def test_ambiguous_source_ref_is_refused_rather_than_disambiguated(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(), _source(document_id="doc-2", chunk_id="chunk-2")
        )
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_blank_and_oversized_source_ref_are_not_found(self):
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND, source_ref="   ")
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND, source_ref="s" * 121)

    # -- schema / missing grounding ---------------------------------------

    def test_message_without_grounding_serves_nothing(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = json.dumps(
            {"markdown_artifact": {"title": "报告"}}, ensure_ascii=False
        )
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_message_without_any_artifact_serves_nothing(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = None
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_unparseable_artifact_json_serves_nothing(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = "{not json"
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_payload_failing_the_frozen_schema_serves_nothing(self):
        # status=used with no sources violates the frozen contract; a payload that
        # cannot be displayed must not be openable either.
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(status="used")
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_model_authored_extra_key_invalidates_the_payload(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(injected_path="/etc/passwd")
        )
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_legacy_unsealed_receipt_is_display_valid_but_not_openable(self):
        from app.services.chat_artifact_service import validate_knowledge_grounding

        legacy = _source()
        for key in (
            "retrieval_tier",
            "lifecycle_identity",
            "lifecycle_hash",
            "evidence_text_hash",
            "receipt_seal_version",
            "receipt_seal",
        ):
            legacy.pop(key)
        payload = {
            "status": "used",
            "scope": "system_kb",
            "sources": [legacy],
        }
        self.assertIs(validate_knowledge_grounding(payload), payload)
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(legacy)
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    # -- current KB permission --------------------------------------------

    def test_document_outside_the_current_readable_set_is_denied(self):
        self.readable_docs = ["doc-other"]
        self._assert_error(svc.ERR_SOURCE_ACCESS_DENIED)

    def test_admin_readable_set_still_gates_the_document(self):
        self.readable_docs = []
        self._assert_error(svc.ERR_SOURCE_ACCESS_DENIED, is_admin=True)

    def test_deleted_document_row_is_unavailable(self):
        self.db.docs.clear()
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    # -- stale locator -----------------------------------------------------

    def test_chunk_locator_no_longer_in_the_document_is_unavailable(self):
        self.db.chunks[0]["doc_id"] = "doc-2"
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_chunk_locator_moved_to_another_page_is_unavailable(self):
        self.db.chunks[0]["page_no"] = 4
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_page_locator_no_longer_present_is_unavailable(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(locator_kind="page", chunk_id=None, page_no=99)
        )
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_reference_file_locator_needs_no_chunk_row(self):
        self.db.messages[(_SESSION_ID, _MESSAGE_ID)] = _artifact_json(
            _source(locator_kind="reference_file", chunk_id=None, page_no=None, excerpt=None)
        )
        self.db.chunks.clear()
        self.assertEqual(self._resolve().document_id, _DOC_ID)

    # -- backing file ------------------------------------------------------

    def test_document_without_a_backing_file_is_unavailable(self):
        self.db.docs[_DOC_ID]["source_file_id"] = None
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_non_active_backing_file_is_unavailable(self):
        self.db.files[_FILE_ID]["lifecycle_status"] = "deleted"
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_file_missing_on_disk_is_unavailable(self):
        self.file_path.unlink()
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_unresolvable_storage_reference_is_unavailable(self):
        def _raise(_row):
            raise svc.FileResolverError("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT")

        with patch.object(svc, "require_local_path", _raise):
            self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)


class ChatKnowledgeSourceEndpointTest(unittest.TestCase):
    """The endpoints must check ownership before the resolver sees the session,
    and must not leak which messages, documents or locators exist."""

    def setUp(self) -> None:
        from app.api.v1 import chat as chat_api
        from app.schemas.auth import CurrentUser

        self.api = chat_api
        self.user = CurrentUser(
            user_id="user-1", role="member", display_name="U", auth_method="test"
        )
        self.admin = CurrentUser(
            user_id="admin-9", role="admin", display_name="A", auth_method="test"
        )

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.file_path = Path(self._tmp.name) / "stored.pdf"
        self.file_path.write_bytes(b"%PDF-1.7 fixture")
        self.resolved = svc.ResolvedKnowledgeSource(
            source_ref=_SOURCE_REF,
            document_id=_DOC_ID,
            document_name="PPI 临床应用指导原则",
            original_name="PPI 指导原则.pdf",
            content_type="application/pdf",
            preview_supported=svc.PREVIEW_PDF,
            etag='"kb-src1-abc123-bbbbbbbbbbbb"',
            content_length=self.file_path.stat().st_size,
            file_path=self.file_path,
        )

        # Session rows the owner check reads, and a no-op connection.
        self.sessions = {_SESSION_ID: {"session_id": _SESSION_ID, "user_id": "user-1"}}

        class _Conn:
            def rollback(self) -> None:
                pass

            def commit(self) -> None:
                pass

        class _ConnCtx:
            def __enter__(_self):  # noqa: N805 - test double
                return _Conn()

            def __exit__(_self, *_a):  # noqa: N805 - test double
                return False

        for target, replacement in (
            ("get_conn", lambda: _ConnCtx()),
            ("get_session", lambda _conn, sid: self.sessions.get(sid)),
        ):
            patcher = patch.object(chat_api, target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

        # Any touch of the DocumentGroundedAnswer source path is a failure here.
        self.document_route_calls: list[str] = []

        def _tripwire(name):
            def _call(*_args, **_kwargs):
                self.document_route_calls.append(name)
                raise AssertionError(f"{name} must not be reached")

            return _call

        for target in ("load_document_answer_source", "_document_context"):
            patcher = patch.object(chat_api, target, _tripwire(target))
            patcher.start()
            self.addCleanup(patcher.stop)

    def _patch_resolver(self, *, returns=None, raises: str | None = None):
        calls: list[tuple] = []

        def _resolve(_conn, *args):
            calls.append(args)
            if raises is not None:
                raise ValueError(raises)
            return returns

        patcher = patch.object(self.api, "resolve_chat_message_knowledge_source", _resolve)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def _meta(self, *, session_id: str = _SESSION_ID, user=None):
        from fastapi import Response

        response = Response()
        payload = self.api.api_get_chat_knowledge_source_meta(
            session_id=session_id,
            message_id=_MESSAGE_ID,
            source_ref=_SOURCE_REF,
            response=response,
            current_user=user or self.user,
        )
        return payload, response

    def _download(self, *, session_id: str = _SESSION_ID, user=None):
        return self.api.api_download_chat_knowledge_source(
            session_id=session_id,
            message_id=_MESSAGE_ID,
            source_ref=_SOURCE_REF,
            current_user=user or self.user,
        )

    def _expect_http_error(self, call):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            call()
        return ctx.exception

    # -- success -----------------------------------------------------------

    def test_meta_serves_the_resolver_payload_without_a_path(self):
        self._patch_resolver(returns=self.resolved)

        payload, response = self._meta()

        self.assertEqual(payload, self.resolved.to_meta())
        self.assertNotIn("file_path", payload)
        self.assertNotIn(str(self.file_path.parent), json.dumps(payload, ensure_ascii=False))
        self.assertEqual(response.headers["etag"], self.resolved.etag)
        self.assertEqual(response.headers["cache-control"], "private, no-cache")

    def test_download_streams_only_the_resolved_path(self):
        self._patch_resolver(returns=self.resolved)

        result = self._download()

        self.assertEqual(str(result.path), str(self.file_path))
        self.assertEqual(result.media_type, "application/pdf")
        self.assertEqual(result.headers["etag"], self.resolved.etag)
        self.assertEqual(result.headers["cache-control"], "private, no-cache")
        self.assertIn("filename*=UTF-8''", result.headers["content-disposition"])

    def test_owner_identity_and_role_reach_the_resolver_verbatim(self):
        calls = self._patch_resolver(returns=self.resolved)
        self.sessions["sess-admin"] = {"session_id": "sess-admin", "user_id": "admin-9"}

        self._meta()
        self._download(session_id="sess-admin", user=self.admin)

        self.assertEqual(
            calls,
            [
                (_SESSION_ID, _MESSAGE_ID, _SOURCE_REF, "user-1", False),
                ("sess-admin", _MESSAGE_ID, _SOURCE_REF, "admin-9", True),
            ],
        )

    # -- ownership ---------------------------------------------------------

    def test_non_owner_is_403_and_the_resolver_never_sees_the_session(self):
        calls = self._patch_resolver(returns=self.resolved)
        other = type(self.user)(
            user_id="user-2", role="member", display_name="O", auth_method="test"
        )

        for call in (self._meta, self._download):
            with self.subTest(endpoint=call.__name__):
                exc = self._expect_http_error(lambda: call(user=other))
                self.assertEqual(exc.status_code, 403)
        self.assertEqual(calls, [])

    def test_admin_who_is_not_the_owner_is_still_403(self):
        # Unlike the artifact-read routes, role does not widen this one.
        calls = self._patch_resolver(returns=self.resolved)

        for call in (self._meta, self._download):
            with self.subTest(endpoint=call.__name__):
                exc = self._expect_http_error(lambda: call(user=self.admin))
                self.assertEqual(exc.status_code, 403)
        self.assertEqual(calls, [])

    def test_unknown_session_is_404_before_the_resolver_runs(self):
        calls = self._patch_resolver(returns=self.resolved)

        exc = self._expect_http_error(lambda: self._meta(session_id="sess-nope"))

        self.assertEqual(exc.status_code, 404)
        self.assertEqual(calls, [])

    def test_the_endpoint_helper_checks_ownership_with_the_owner_only_guard(self):
        # Pinned deliberately: `_require_session_access` would let any admin open
        # another user's cited documents.
        seen: list[tuple] = []

        def _owner(conn, session_id, user_id):
            seen.append((session_id, user_id))
            return self.sessions[session_id]

        def _access(*_args, **_kwargs):
            raise AssertionError("_require_session_access must not be used here")

        self._patch_resolver(returns=self.resolved)
        with patch.object(self.api, "_require_session_owner", _owner), patch.object(
            self.api, "_require_session_access", _access
        ):
            self._meta()
            self._download()

        self.assertEqual(seen, [(_SESSION_ID, "user-1"), (_SESSION_ID, "user-1")])

    # -- error mapping -----------------------------------------------------

    def test_source_access_denied_maps_to_403(self):
        self._patch_resolver(raises=svc.ERR_SOURCE_ACCESS_DENIED)
        for call in (self._meta, self._download):
            with self.subTest(endpoint=call.__name__):
                self.assertEqual(self._expect_http_error(call).status_code, 403)

    def test_every_other_failure_is_one_indistinguishable_404(self):
        details = set()
        for code in (
            svc.ERR_MESSAGE_NOT_FOUND,
            svc.ERR_SOURCE_NOT_FOUND,
            svc.ERR_SOURCE_UNAVAILABLE,
        ):
            with self.subTest(code=code):
                self._patch_resolver(raises=code)
                exc = self._expect_http_error(self._meta)
                self.assertEqual(exc.status_code, 404)
                details.add(exc.detail)
        self.assertEqual(len(details), 1)

    # -- route distinction from DocumentGroundedAnswer ---------------------

    def test_routes_are_registered_beside_but_apart_from_document_sources(self):
        paths = {
            route.path: set(route.methods)
            for route in self.api.router.routes
            if "knowledge-sources" in route.path or "document-sources" in route.path
        }
        self.assertEqual(
            paths,
            {
                "/chat/sessions/{session_id}/messages/{message_id}/knowledge-sources/{source_ref}/meta": {"GET"},
                "/chat/sessions/{session_id}/messages/{message_id}/knowledge-sources/{source_ref}/download": {"GET"},
                "/chat/sessions/{session_id}/messages/{message_id}/document-sources/{source_key}": {"GET"},
                "/chat/sessions/{session_id}/messages/{message_id}/document-sources/{source_key}/citation-visuals": {"GET"},
                "/chat/sessions/{session_id}/messages/{message_id}/document-sources/{source_key}/citation-visuals/{image_id}": {"GET"},
                "/chat/sessions/{session_id}/messages/{message_id}/knowledge-sources/{source_ref}/citation-visuals": {"GET"},
                "/chat/sessions/{session_id}/messages/{message_id}/knowledge-sources/{source_ref}/citation-visuals/{image_id}": {"GET"},
            },
        )

    def test_neither_endpoint_consults_the_document_grounded_answer_path(self):
        self._patch_resolver(returns=self.resolved)

        self._meta()
        self._download()

        self.assertEqual(self.document_route_calls, [])

    def test_the_service_resolver_is_not_the_document_answer_source_loader(self):
        # Same message id, two different acts: this route resolves KB grounding
        # receipts, the document-sources route resolves distillation sources.
        self.assertIsNot(
            svc.resolve_chat_message_knowledge_source,
            self.api.load_document_answer_source,
        )


if __name__ == "__main__":
    unittest.main()
