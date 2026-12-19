"""Authorization and freshness rules of the general-run knowledge source resolver.

Serving document bytes is a stronger act than displaying a citation, so the
resolver must not accept the grounding projection as an authorization token.
These tests pin the chain that stands between a `source_ref` and a file: the run
ACL, exact membership in that run's own persisted payload, the origin-run ACL,
the caller's *current* readable document set, the live locator, and the backing
file. Each link is failed on its own, and the success path proves the metadata
carries no filesystem path.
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
    LOCATOR_KIND_CHUNK,
    RUNTIME_OWNER_GENERAL_PROMPT,
    SCOPE_SYSTEM_KB,
    USAGE_CITATION,
    USAGE_FORMAL_EVIDENCE,
    HostReceiptRegistry,
    project_receipt_refs_with_usage,
    seal_persisted_source_receipt,
)

_RUN_ID = "run-1"
_ORIGIN_RUN_ID = "run-child"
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
        "runtime_owner": "general_prompt",
        "origin_run_id": None,
    }
    entry.update(overrides)
    if entry["locator_kind"] == "reference_file":
        entry["evidence_text_hash"] = None
    return seal_persisted_source_receipt(entry)


def _trace_json(*sources: dict, status: str = "used") -> str:
    return json.dumps(
        {
            "trace_version": "phase1",
            "run_type": "general",
            "runtime_mode": "prompt",
            "knowledge_grounding": {
                "status": status,
                "scope": "system_kb",
                "sources": list(sources),
            },
        },
        ensure_ascii=False,
    )


class _FakeDb:
    """Minimal SQL-shape-aware stand-in for the psycopg helpers."""

    def __init__(self) -> None:
        self.runs: dict[str, str] = {}
        self.docs: dict[str, dict] = {}
        self.chunks: list[dict] = []
        self.files: dict[str, dict] = {}
        self.parses: dict[str, dict] = {}
        self.projections: dict[str, dict] = {}

    def fetch_one(self, _conn, sql: str, params=()):  # noqa: ANN001 - test double
        if "FROM general_runs" in sql:
            trace_json = self.runs.get(params[0])
            return {"trace_json": trace_json} if params[0] in self.runs else None
        if "FROM kb_documents" in sql:
            return self.docs.get(params[0])
        if "FROM kb_chunks" in sql:
            return self._match_chunk(sql, params)
        if "FROM document_parse_runs" in sql:
            return self.parses.get(params[0]) if params[1] == _DOC_ID else None
        if "FROM files" in sql:
            return self.files.get(params[0])
        if "FROM document_retrieval_projections" in sql:
            row = self.projections.get(params[0])
            ok = (row and row["source_document_id"] == params[1] and row["parse_run_id"] == params[2]
                  and row["status"] == "superseded" and row.get("activated_at"))
            return {"?column?": 1} if ok else None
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


class GeneralRunKnowledgeSourceResolverTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.file_path = Path(self._tmp.name) / "stored.pdf"
        self.file_path.write_bytes(b"%PDF-1.7 fixture")

        self.db = _FakeDb()
        self.db.runs[_RUN_ID] = _trace_json(_source())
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

        self.acl: dict[str, str | None] = {_RUN_ID: None, _ORIGIN_RUN_ID: None}
        self.readable_docs = [_DOC_ID]
        self.readable_calls: list[dict] = []

        def _check_access(_conn, *, id_value, **_kwargs):  # noqa: ANN001 - test double
            return self.acl.get(id_value, "not_found")

        def _readable(_conn, *, user_id, is_admin=False):  # noqa: ANN001 - test double
            self.readable_calls.append({"user_id": user_id, "is_admin": is_admin})
            return list(self.readable_docs)

        for target, replacement in (
            ("fetch_one", self.db.fetch_one),
            ("check_object_read_access", _check_access),
            ("resolve_readable_doc_ids", _readable),
            ("require_local_path", lambda _row: self.file_path),
        ):
            patcher = patch.object(svc, target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        # The shared "was this version live" check reads the same fake registry.
        live = patch("app.services.document_version_scope_service.fetch_one", self.db.fetch_one)
        live.start()
        self.addCleanup(live.stop)

    def _resolve(self, *, source_ref: str = _SOURCE_REF, role: str = "member"):
        return svc.resolve_general_run_knowledge_source(
            object(),
            run_id=_RUN_ID,
            source_ref=source_ref,
            user_id="user-1",
            role=role,
        )

    def _assert_error(self, expected_code: str, **kwargs):
        with self.assertRaises(ValueError) as ctx:
            self._resolve(**kwargs)
        self.assertEqual(str(ctx.exception), expected_code)

    def _set_lifecycle_source(self, tier: str) -> None:
        identity = f"identity-{tier}"
        digest = f"sha256:{tier}"
        self.db.runs[_RUN_ID] = _trace_json(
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

    def test_expired_process_keeps_openable_source_and_same_file_bytes(self):
        from app.services.run_process_retention import compact_trace
        before = self._resolve()
        trace = json.loads(self.db.runs[_RUN_ID])
        trace['agent_trace'] = {'steps': [{'messages': ['disposable process']}], 'evidence_floor': {'findings': []}}
        self.db.runs[_RUN_ID] = json.dumps(compact_trace(trace))
        after = self._resolve()
        self.assertEqual(after.to_meta(), before.to_meta())
        self.assertEqual(after.file_path.read_bytes(), before.file_path.read_bytes())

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
        # No metadata value may expose where the file lives.
        path_text = str(self.file_path)
        for value in meta.values():
            self.assertNotIn(str(self.file_path.parent), str(value))
            self.assertNotEqual(str(value), path_text)

    def test_canonical_typed_receipt_replays_the_exact_pair_and_tier(self):
        self.db.runs[_RUN_ID] = _trace_json(
            _source(
                retrieval_tier="canonical",
                lifecycle_identity=None,
                lifecycle_hash=None,
            )
        )
        self.assertEqual(self._resolve().document_id, _DOC_ID)

    def test_formal_evidence_usage_upgrade_replays_through_general_resolver(self):
        registry = HostReceiptRegistry(
            request_id=_RUN_ID,
            scope=SCOPE_SYSTEM_KB,
            run_id=_RUN_ID,
        )
        receipt = registry.mint(
            document_id=_DOC_ID,
            document_name="PPI 临床应用指导原则",
            usage=USAGE_CITATION,
            runtime_owner=RUNTIME_OWNER_GENERAL_PROMPT,
            locator_kind=LOCATOR_KIND_CHUNK,
            chunk_id="chunk-1",
            page_no=3,
            exact_evidence_scope={
                "retrieval_tier": "canonical",
                "doc_id": _DOC_ID,
                "active_parse_run_id": _PARSE_RUN_ID,
                "active_projection_id": _PROJECTION_ID,
            },
            excerpt="质子泵抑制剂的适应症……",
            evidence_text_hash=_EVIDENCE_HASH,
        )
        upgraded = project_receipt_refs_with_usage(
            registry,
            [receipt.source_ref],
            usage=USAGE_FORMAL_EVIDENCE,
        )
        self.db.runs[_RUN_ID] = _trace_json(*upgraded["sources"])

        resolved = self._resolve(source_ref=receipt.source_ref)
        self.assertEqual(resolved.document_id, _DOC_ID)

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
                self.db.runs[_RUN_ID] = _trace_json(tampered)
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
                self.db.runs[_RUN_ID] = _trace_json(tampered)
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

    def test_approved_derived_and_seed_receipts_replay_exact_lifecycle_scope(self):
        for tier in ("approved_derived", "seed"):
            with self.subTest(tier=tier):
                self._set_lifecycle_source(tier)
                self.assertEqual(self._resolve().document_id, _DOC_ID)

    def test_lifecycle_receipt_tier_identity_and_hash_drift_each_fail_closed(self):
        mutations = (
            {"retrieval_tier": "seed"},
            {"lifecycle_identity": "identity-forged"},
            {"lifecycle_hash": "sha256:forged"},
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                self._set_lifecycle_source("approved_derived")
                source = _source(
                    parse_run_id=None,
                    projection_id=None,
                    retrieval_tier="approved_derived",
                    lifecycle_identity="identity-approved_derived",
                    lifecycle_hash="sha256:approved_derived",
                )
                source.update(mutation)
                self.db.runs[_RUN_ID] = _trace_json(source)
                self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_mixed_canonical_and_lifecycle_receipt_is_not_replayable(self):
        self.db.runs[_RUN_ID] = _trace_json(
            _source(
                retrieval_tier="seed",
                lifecycle_identity="revision-1",
                lifecycle_hash="sha256:seed",
            )
        )
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_non_pdf_source_is_download_only(self):
        self.db.files[_FILE_ID]["original_name"] = "指导原则.docx"
        resolved = self._resolve()
        self.assertEqual(resolved.preview_supported, "download")
        self.assertEqual(
            resolved.content_type,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_reference_file_locator_needs_no_chunk_row(self):
        self.db.runs[_RUN_ID] = _trace_json(
            _source(
                locator_kind="reference_file", chunk_id=None, page_no=None, excerpt=None
            )
        )
        self.db.chunks.clear()
        self.assertEqual(self._resolve().document_id, _DOC_ID)

    def test_admin_role_is_passed_through_to_the_readable_doc_resolver(self):
        self._resolve(role="admin")
        self.assertEqual(self.readable_calls[-1], {"user_id": "user-1", "is_admin": True})

    # -- run ACL -----------------------------------------------------------

    def test_missing_run_is_not_found(self):
        self.acl[_RUN_ID] = "not_found"
        self._assert_error(svc.ERR_RUN_NOT_FOUND)

    def test_run_the_caller_cannot_read_is_denied(self):
        self.acl[_RUN_ID] = "access_denied"
        self._assert_error(svc.ERR_RUN_ACCESS_DENIED)

    # -- membership --------------------------------------------------------

    def test_source_ref_not_served_by_this_run_is_not_found(self):
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND, source_ref="src9-other")

    def test_ambiguous_source_ref_is_refused_rather_than_disambiguated(self):
        self.db.runs[_RUN_ID] = _trace_json(
            _source(),
            _source(document_id="doc-2", chunk_id="chunk-2"),
        )
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_run_without_persisted_grounding_serves_nothing(self):
        self.db.runs[_RUN_ID] = json.dumps({"trace_version": "phase1", "run_type": "general"})
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_grounding_payload_failing_the_frozen_schema_serves_nothing(self):
        # status=used with an empty source list violates the frozen contract; an
        # undisplayable payload must not be openable either.
        self.db.runs[_RUN_ID] = _trace_json(status="used")
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_model_authored_extra_key_invalidates_the_payload(self):
        self.db.runs[_RUN_ID] = _trace_json(_source(injected_path="/etc/passwd"))
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND)

    def test_blank_source_ref_is_not_found(self):
        self._assert_error(svc.ERR_SOURCE_NOT_FOUND, source_ref="   ")

    # -- origin run ACL ----------------------------------------------------

    def test_inherited_source_requires_the_origin_run_acl(self):
        self.db.runs[_RUN_ID] = _trace_json(_source(origin_run_id=_ORIGIN_RUN_ID))
        self.acl[_ORIGIN_RUN_ID] = "access_denied"
        self._assert_error(svc.ERR_SOURCE_ACCESS_DENIED)

    def test_missing_origin_run_is_masked_as_access_denied(self):
        self.db.runs[_RUN_ID] = _trace_json(_source(origin_run_id="run-vanished"))
        self._assert_error(svc.ERR_SOURCE_ACCESS_DENIED)

    def test_inherited_source_passes_when_the_origin_run_is_readable(self):
        self.db.runs[_RUN_ID] = _trace_json(_source(origin_run_id=_ORIGIN_RUN_ID))
        self.assertEqual(self._resolve().source_ref, _SOURCE_REF)

    # -- document readability ---------------------------------------------

    def test_document_outside_the_current_readable_set_is_denied(self):
        self.readable_docs = ["doc-other"]
        self._assert_error(svc.ERR_SOURCE_ACCESS_DENIED)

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

    def _rebuilt(self, *, activated_at):
        # A rebuild made projection-2 active; the cited one is now superseded.
        self.db.projections[_PROJECTION_ID] = dict(source_document_id=_DOC_ID, parse_run_id=_PARSE_RUN_ID,
                                                   status="superseded", activated_at=activated_at)
        self.db.docs[_DOC_ID]["active_retrieval_projection_id"] = "projection-2"

    def test_a_version_superseded_by_a_rebuild_still_opens_what_the_answer_cited(self):
        self._rebuilt(activated_at="2026-09-23T00:00:00+00:00")
        resolved = self._resolve()
        self.assertEqual(resolved.document_id, _DOC_ID)

    def test_a_superseded_version_that_never_went_live_is_unavailable(self):
        self._rebuilt(activated_at=None)
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_superseded_projection_is_unavailable_when_not_registered(self):
        self.db.docs[_DOC_ID]["active_retrieval_projection_id"] = "projection-2"
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_tampered_receipt_projection_is_unavailable(self):
        self.db.runs[_RUN_ID] = _trace_json(_source(projection_id="projection-forged"))
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_legacy_receipt_without_pair_fails_closed(self):
        legacy = _source()
        for key in (
            "parse_run_id",
            "projection_id",
            "retrieval_tier",
            "lifecycle_identity",
            "lifecycle_hash",
            "evidence_text_hash",
            "receipt_seal_version",
            "receipt_seal",
        ):
            legacy.pop(key)
        self.db.runs[_RUN_ID] = _trace_json(legacy)
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_page_locator_no_longer_present_is_unavailable(self):
        self.db.runs[_RUN_ID] = _trace_json(
            _source(locator_kind="page", chunk_id=None, page_no=99)
        )
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_page_locator_still_present_resolves(self):
        self.db.runs[_RUN_ID] = _trace_json(
            _source(locator_kind="page", chunk_id=None, page_no=3)
        )
        self.assertEqual(self._resolve().document_id, _DOC_ID)

    # -- backing file ------------------------------------------------------

    def test_document_without_a_backing_file_is_unavailable(self):
        self.db.docs[_DOC_ID]["source_file_id"] = None
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_non_active_backing_file_is_unavailable(self):
        self.db.files[_FILE_ID]["lifecycle_status"] = "deleted"
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_unresolvable_storage_reference_is_unavailable(self):
        def _raise(_row):
            raise svc.FileResolverError("VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT")

        with patch.object(svc, "require_local_path", _raise):
            self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_file_missing_on_disk_is_unavailable(self):
        self.file_path.unlink()
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_canonical_original_requires_a_file_digest(self):
        self.db.files[_FILE_ID]["file_sha256"] = ""
        self._assert_error(svc.ERR_SOURCE_UNAVAILABLE)

    def test_display_name_falls_back_to_the_document_title_not_the_storage_key(self):
        self.db.files[_FILE_ID]["original_name"] = ""
        resolved = self._resolve()
        self.assertEqual(resolved.original_name, "PPI 临床应用指导原则")

    def test_path_shaped_original_name_is_reduced_to_its_basename(self):
        self.db.files[_FILE_ID]["original_name"] = "../../etc/ppi.pdf"
        self.assertEqual(self._resolve().original_name, "PPI 临床应用指导原则.pdf")


class KnowledgeSourceHttpMappingTest(unittest.TestCase):
    """The endpoint layer must not turn a closed failure into an open one.

    Only the run ACL may distinguish "no such run" from "not yours"; every
    source-level failure collapses to one 403 or one 404 so the response cannot
    be used to probe which runs, documents or locators exist.
    """

    def _map(self, code: str):
        from fastapi import HTTPException

        from app.api.v1 import general_tasks as api

        def _raise(*_args, **_kwargs):
            raise ValueError(code)

        from app.schemas.auth import CurrentUser

        user = CurrentUser(
            user_id="user-1", role="member", display_name="U", auth_method="test"
        )
        with patch.object(api, "resolve_general_run_knowledge_source", _raise):
            with self.assertRaises(HTTPException) as ctx:
                api._resolve_knowledge_source(
                    object(), run_id=_RUN_ID, source_ref=_SOURCE_REF, current_user=user
                )
        return ctx.exception

    def test_run_not_found_maps_to_404(self):
        self.assertEqual(self._map(svc.ERR_RUN_NOT_FOUND).status_code, 404)

    def test_run_access_denied_maps_to_403(self):
        self.assertEqual(self._map(svc.ERR_RUN_ACCESS_DENIED).status_code, 403)

    def test_source_access_denied_maps_to_403(self):
        self.assertEqual(self._map(svc.ERR_SOURCE_ACCESS_DENIED).status_code, 403)

    def test_source_not_found_and_unavailable_are_the_same_404(self):
        not_found = self._map(svc.ERR_SOURCE_NOT_FOUND)
        unavailable = self._map(svc.ERR_SOURCE_UNAVAILABLE)
        self.assertEqual(not_found.status_code, 404)
        self.assertEqual(unavailable.status_code, 404)
        self.assertEqual(not_found.detail, unavailable.detail)


def _min_role(dependency) -> str | None:
    """The role a `require_role(...)` dependency enforces, read off its closure."""
    code = getattr(dependency, "__code__", None)
    cells = getattr(dependency, "__closure__", None)
    if code is None or not cells:
        return None
    closure = dict(zip(code.co_freevars, (cell.cell_contents for cell in cells)))
    value = closure.get("min_role")
    return value if isinstance(value, str) else None


class SkillRunsKnowledgeSourceMirrorTest(unittest.TestCase):
    """The unified `/skill-runs` mirror must add no reach of its own.

    It serves general runs through the same resolver and the same mapping as the
    deprecated `/general-tasks` route, and a case run id must die on that
    resolver's run ACL — never fall through to the review document resolver,
    which answers for a different table under a different policy.
    """

    def setUp(self) -> None:
        from app.api.v1 import general_tasks as general_api
        from app.api.v1 import skill_runs as skill_runs_api
        from app.schemas.auth import CurrentUser

        self.general_api = general_api
        self.api = skill_runs_api
        self.user = CurrentUser(
            user_id="user-1", role="member", display_name="U", auth_method="test"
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
            etag='"kb-src1-abc123-aaaaaaaaaaaa"',
            content_length=self.file_path.stat().st_size,
            file_path=self.file_path,
        )

        # Any touch of the review preview path is a failure, not a fallback.
        self.review_calls: list[str] = []

        def _review_tripwire(name):
            def _call(*_args, **_kwargs):
                self.review_calls.append(name)
                raise AssertionError(f"review resolver {name} must not be reached")

            return _call

        for target in (
            "resolve_review_document_source",
            "resolve_review_kb_evidence_chunk",
            "record_review_document_access",
        ):
            self.assertFalse(hasattr(skill_runs_api, target), "retired review source resolver must be absent")

    def _patch_resolver(self, *, returns=None, raises: str | None = None):
        """Patch the one resolver both routes call, recording its kwargs."""
        calls: list[dict] = []

        def _resolve(_conn, **kwargs):
            calls.append(kwargs)
            if raises is not None:
                raise ValueError(raises)
            return returns

        patcher = patch.object(
            self.general_api, "resolve_general_run_knowledge_source", _resolve
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def _meta(self, *, run_id: str = _RUN_ID, source_ref: str = _SOURCE_REF, user=None):
        from fastapi import Response

        response = Response()
        payload = self.api.get_general_skill_run_knowledge_source_meta_endpoint(
            run_id=run_id,
            source_ref=source_ref,
            response=response,
            conn=object(),
            current_user=user or self.user,
        )
        return payload, response

    def _download(self, *, run_id: str = _RUN_ID, source_ref: str = _SOURCE_REF, user=None):
        return self.api.download_general_skill_run_knowledge_source_endpoint(
            run_id=run_id,
            source_ref=source_ref,
            conn=object(),
            current_user=user or self.user,
        )

    # -- success parity ----------------------------------------------------

    def test_meta_serves_the_resolver_payload_with_preview_cache_headers(self):
        self._patch_resolver(returns=self.resolved)

        payload, response = self._meta()

        self.assertEqual(payload["data"], self.resolved.to_meta())
        self.assertNotIn("file_path", payload["data"])
        self.assertEqual(response.headers["ETag"], self.resolved.etag)
        self.assertEqual(response.headers["Cache-Control"], "private, no-cache")
        # The mirror is the successor, so it must not advertise itself deprecated.
        self.assertNotIn("Deprecation", response.headers)

    def test_download_headers_match_the_general_tasks_route(self):
        self._patch_resolver(returns=self.resolved)

        mirror = self._download()
        legacy = self.general_api.download_knowledge_source_endpoint(
            run_id=_RUN_ID,
            source_ref=_SOURCE_REF,
            conn=object(),
            current_user=self.user,
        )

        self.assertEqual(str(mirror.path), str(self.file_path))
        self.assertEqual(mirror.media_type, "application/pdf")
        for header in ("content-disposition", "etag", "cache-control"):
            self.assertEqual(mirror.headers[header], legacy.headers[header])
        self.assertIn("filename*=UTF-8''", mirror.headers["content-disposition"])

    # -- error mapping parity ---------------------------------------------

    def test_every_error_code_maps_exactly_as_it_does_on_general_tasks(self):
        from fastapi import HTTPException

        for code, expected_status in (
            (svc.ERR_RUN_NOT_FOUND, 404),
            (svc.ERR_RUN_ACCESS_DENIED, 403),
            (svc.ERR_SOURCE_ACCESS_DENIED, 403),
            (svc.ERR_SOURCE_NOT_FOUND, 404),
            (svc.ERR_SOURCE_UNAVAILABLE, 404),
        ):
            with self.subTest(code=code):
                with patch.object(
                    self.general_api,
                    "resolve_general_run_knowledge_source",
                    self._raiser(code),
                ):
                    mirror = self._expect_http_error(self._meta)
                    download = self._expect_http_error(self._download)
                    legacy = self._expect_http_error(
                        lambda: self.general_api.get_knowledge_source_meta_endpoint(
                            run_id=_RUN_ID,
                            source_ref=_SOURCE_REF,
                            response=self._bare_response(),
                            conn=object(),
                            current_user=self.user,
                        )
                    )
                self.assertEqual(mirror.status_code, expected_status)
                self.assertEqual((mirror.status_code, mirror.detail),
                                 (legacy.status_code, legacy.detail))
                self.assertEqual((download.status_code, download.detail),
                                 (legacy.status_code, legacy.detail))
                self.assertIsInstance(mirror, HTTPException)

    @staticmethod
    def _raiser(code: str):
        def _raise(*_args, **_kwargs):
            raise ValueError(code)

        return _raise

    @staticmethod
    def _bare_response():
        from fastapi import Response

        return Response()

    def _expect_http_error(self, call):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            call()
        return ctx.exception

    # -- case runs cannot cross over --------------------------------------

    def test_case_run_is_closed_by_the_general_run_acl_not_the_review_path(self):
        # A case run has no `general_runs` row, which is exactly what the
        # resolver reports as ERR_RUN_NOT_FOUND.
        calls = self._patch_resolver(raises=svc.ERR_RUN_NOT_FOUND)

        for call in (self._meta, self._download):
            with self.subTest(endpoint=call.__name__):
                exc = self._expect_http_error(
                    lambda: call(run_id="case-run-1", source_ref="src-case")
                )
                self.assertEqual(exc.status_code, 404)

        self.assertEqual([c["run_id"] for c in calls], ["case-run-1", "case-run-1"])
        self.assertEqual(self.review_calls, [])

    def test_the_mirror_never_calls_the_review_document_resolver_on_success(self):
        self._patch_resolver(returns=self.resolved)

        self._meta()
        self._download()

        self.assertEqual(self.review_calls, [])

    # -- caller identity ---------------------------------------------------

    def test_the_calling_user_and_role_are_handed_to_the_resolver_verbatim(self):
        from app.schemas.auth import CurrentUser

        calls = self._patch_resolver(returns=self.resolved)
        admin = CurrentUser(
            user_id="admin-9", role="admin", display_name="A", auth_method="test"
        )

        self._meta()
        self._download(user=admin, run_id="run-2", source_ref="src-2")

        self.assertEqual(
            calls,
            [
                {
                    "run_id": _RUN_ID,
                    "source_ref": _SOURCE_REF,
                    "user_id": "user-1",
                    "role": "member",
                },
                {
                    "run_id": "run-2",
                    "source_ref": "src-2",
                    "user_id": "admin-9",
                    "role": "admin",
                },
            ],
        )

    # -- wiring ------------------------------------------------------------

    def test_routes_are_registered_under_skill_runs_for_viewers(self):
        routes = {
            route.path: route
            for route in self.api.router.routes
            if "knowledge-sources" in route.path
        }
        self.assertEqual(
            set(routes),
            {
                "/skill-runs/{run_id}/knowledge-sources/{source_ref}/meta",
                "/skill-runs/{run_id}/knowledge-sources/{source_ref}/download",
                "/skill-runs/{run_id}/knowledge-sources/{source_ref}/citation-visuals",
                "/skill-runs/{run_id}/knowledge-sources/{source_ref}/citation-visuals/{image_id}",
            },
        )
        for path, route in routes.items():
            with self.subTest(path=path):
                self.assertEqual(set(route.methods), {"GET"})
                deps = route.dependant.dependencies
                self.assertIn(
                    "_require_general_engine", [dep.call.__name__ for dep in deps]
                )
                self.assertEqual([_min_role(dep.call) for dep in deps if _min_role(dep.call)],
                                 ["viewer"])


if __name__ == "__main__":
    unittest.main()
