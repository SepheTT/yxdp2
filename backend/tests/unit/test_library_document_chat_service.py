from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.api.v1 import library as library_api
from app.schemas.auth import CurrentUser
from app.services import document_distillation_lifecycle_service as lifecycle
from app.services import document_source_quote_publication_service as quote_publication
from app.services import library_document_chat_service as service


def _ready_row() -> dict:
    return {
        "file_id": "file-1",
        "original_name": "guideline.pdf",
        "file_sha256": "sha256:file",
        "lifecycle_status": "active",
        "doc_id": "doc-1",
        "doc_title": "Old title",
        "index_status": "success",
        "is_searchable": True,
        "availability_state": "ready",
        "active_parse_run_id": "parse-1",
        "active_retrieval_projection_id": "projection-1",
        "retrieval_tier": "canonical",
        "parse_status": "success",
        "document_ir_hash": "sha256:ir",
        "parse_source_file_id": "file-1",
        "parse_source_file_sha256": "sha256:file",
        "projection_status": "active",
        "chunk_count": 3,
    }


class LibraryDocumentChatServiceTest(unittest.TestCase):
    def _fetch_all(self, calls: list[str], row: dict):
        def fake(_conn, sql, _params):
            calls.append(sql)
            if "GROUP BY doc_id,run_id,projection_id" in sql:
                return [{
                    "doc_id": "doc-1",
                    "run_id": "parse-1",
                    "projection_id": "projection-1",
                    "chunk_count": 3,
                }]
            return [dict(row)]

        return fake

    def test_summary_uses_canonical_state_and_structure_limits(self) -> None:
        calls: list[str] = []
        with (
            patch.object(service, "fetch_all", side_effect=self._fetch_all(calls, _ready_row())),
            patch.object(service, "resolve_readable_doc_ids", return_value=["doc-1"]) as readable,
            patch.object(service, "batch_structure_limitations", return_value={"parse-1": ["source_boundary_unresolved"]}) as limitations,
            patch.object(service, "get_retrieval_chunks_table", return_value="retrieval_chunks"),
        ):
            result = service.build_library_document_source_qa_summaries(
                object(), ["file-1"], user_id="admin-1", is_admin=True,
            )

        self.assertEqual("available_with_limits", result["file-1"]["state"])
        self.assertEqual("structure_limits_present", result["file-1"]["reason"])
        self.assertEqual(["source_boundary_unresolved"], result["file-1"]["limitations"])
        readable.assert_called_once()
        limitations.assert_called_once_with(unittest.mock.ANY, ["parse-1"])
        self.assertEqual(2, len(calls))

    def test_file_visibility_does_not_override_kb_acl(self) -> None:
        calls: list[str] = []
        with (
            patch.object(service, "fetch_all", side_effect=self._fetch_all(calls, _ready_row())),
            patch.object(service, "fetch_one", return_value={"file_id": "file-1"}),
            patch.object(service, "resolve_readable_doc_ids", return_value=[]),
            patch.object(service, "batch_structure_limitations", return_value={}),
            patch.object(service, "get_retrieval_chunks_table", return_value="retrieval_chunks"),
        ):
            summary = service.build_library_document_source_qa_summaries(
                object(), ["file-1"], user_id="admin-1", is_admin=True,
            )["file-1"]
            with self.assertRaisesRegex(ValueError, "DOCUMENT_SOURCE_QA_FORBIDDEN"):
                service.resolve_library_document_chat_context(
                    object(), file_id="file-1", user_id="admin-1", is_admin=True,
                )

        self.assertEqual("failed", summary["state"])
        self.assertEqual("document_not_readable", summary["reason"])

    def test_chat_context_pins_exact_active_projection_under_row_lock(self) -> None:
        calls: list[str] = []
        with (
            patch.object(service, "fetch_all", side_effect=self._fetch_all(calls, _ready_row())),
            patch.object(service, "fetch_one", return_value={"file_id": "file-1"}),
            patch.object(service, "resolve_readable_doc_ids", return_value=["doc-1"]),
            patch.object(service, "batch_structure_limitations", return_value={}),
            patch.object(service, "get_retrieval_chunks_table", return_value="retrieval_chunks"),
        ):
            context = service.resolve_library_document_chat_context(
                object(), file_id="file-1", user_id="admin-1", is_admin=True,
            )

        self.assertEqual("library_document", context["source_owner_type"])
        self.assertEqual("doc-1", context["document_id"])
        self.assertEqual("doc-1", context["source_document_id"])
        self.assertEqual("parse-1", context["parse_run_id"])
        self.assertEqual("projection-1", context["retrieval_projection_id"])
        self.assertEqual("file-1", context["library_file_id"])
        self.assertIn("JOIN kb_documents", calls[0])
        self.assertNotIn("LEFT JOIN kb_documents", calls[0])
        self.assertIn("FOR SHARE OF f,d,p,rp", calls[0])
        self.assertNotIn(quote_publication.BINDING_KEY, context)

    def test_server_binds_experiment_only_when_explicitly_requested_and_enabled(self) -> None:
        calls: list[str] = []
        with (
            patch.object(service, "fetch_all", side_effect=self._fetch_all(calls, _ready_row())),
            patch.object(service, "fetch_one", return_value={"file_id": "file-1"}),
            patch.object(service, "resolve_readable_doc_ids", return_value=["doc-1"]),
            patch.object(service, "batch_structure_limitations", return_value={}),
            patch.object(service, "get_retrieval_chunks_table", return_value="retrieval_chunks"),
            patch(
                "app.core.config.get_settings",
                return_value=SimpleNamespace(
                    document_source_quote_experiment_enabled=True
                ),
            ),
        ):
            context = service.resolve_library_document_chat_context(
                object(),
                file_id="file-1",
                user_id="admin-1",
                is_admin=True,
                bind_controlled_excerpt_experiment=True,
            )

        self.assertEqual(
            "bound",
            quote_publication.controlled_excerpt_binding_state(context),
        )

    def test_explicit_binding_fails_when_server_experiment_is_disabled(self) -> None:
        calls: list[str] = []
        with (
            patch.object(service, "fetch_all", side_effect=self._fetch_all(calls, _ready_row())),
            patch.object(service, "fetch_one", return_value={"file_id": "file-1"}),
            patch.object(service, "resolve_readable_doc_ids", return_value=["doc-1"]),
            patch.object(service, "batch_structure_limitations", return_value={}),
            patch.object(service, "get_retrieval_chunks_table", return_value="retrieval_chunks"),
            patch(
                "app.core.config.get_settings",
                return_value=SimpleNamespace(
                    document_source_quote_experiment_enabled=False
                ),
            ),
        ):
            with self.assertRaisesRegex(
                ValueError,
                "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_DISABLED",
            ):
                service.resolve_library_document_chat_context(
                    object(),
                    file_id="file-1",
                    user_id="admin-1",
                    is_admin=True,
                    bind_controlled_excerpt_experiment=True,
                )

    def test_existing_file_with_incomplete_active_identity_is_not_ready(self) -> None:
        with (
            patch.object(service, "fetch_one", return_value={"file_id": "file-1"}),
            patch.object(service, "fetch_all", return_value=[]),
        ):
            with self.assertRaisesRegex(ValueError, "DOCUMENT_SOURCE_QA_NOT_READY"):
                service.resolve_library_document_chat_context(
                    object(), file_id="file-1", user_id="admin-1", is_admin=True,
                )

    def test_processing_state_is_not_answerable(self) -> None:
        row = _ready_row()
        row.update({"availability_state": "processing", "index_status": "processing"})
        calls: list[str] = []
        with (
            patch.object(service, "fetch_all", side_effect=self._fetch_all(calls, row)),
            patch.object(service, "resolve_readable_doc_ids", return_value=["doc-1"]),
            patch.object(service, "batch_structure_limitations", return_value={}),
            patch.object(service, "get_retrieval_chunks_table", return_value="retrieval_chunks"),
        ):
            result = service.build_library_document_source_qa_summaries(
                object(), ["file-1"], user_id="admin-1", is_admin=True,
            )["file-1"]
        self.assertEqual("processing", result["state"])
        self.assertEqual("document_processing", result["reason"])

    def test_partial_parse_is_rejected_with_accurate_reason(self) -> None:
        row = _ready_row()
        row["parse_status"] = "partial"
        calls: list[str] = []
        with (
            patch.object(service, "fetch_all", side_effect=self._fetch_all(calls, row)),
            patch.object(service, "resolve_readable_doc_ids", return_value=["doc-1"]),
            patch.object(service, "batch_structure_limitations", return_value={}),
            patch.object(service, "get_retrieval_chunks_table", return_value="retrieval_chunks"),
        ):
            result = service.build_library_document_source_qa_summaries(
                object(), ["file-1"], user_id="admin-1", is_admin=True,
            )["file-1"]

        self.assertEqual("failed", result["state"])
        self.assertEqual("parse_not_complete", result["reason"])


class LibraryDocumentPinnedContextTest(unittest.TestCase):
    def _context(self) -> dict:
        return {
            "context_type": "document_source_qa",
            "source_owner_type": "library_document",
            "library_file_id": "file-1",
            "document_id": "doc-1",
            "source_document_id": "doc-1",
            "parse_run_id": "parse-1",
            "retrieval_projection_id": "projection-1",
            "document_ir_hash": "sha256:ir",
            "source_file_id": "file-1",
            "source_file_sha256": "sha256:file",
        }

    def test_library_context_revalidates_without_distilled_document(self) -> None:
        resolved = {
            "document_id": "doc-1",
            "source_kind": "canonical",
            "source_scope": "kb",
            "parse_run_id": "parse-1",
            "source_document_id": "doc-1",
            "retrieval_projection_id": "projection-1",
            "document_ir_hash": "sha256:ir",
            "source_file_id": "file-1",
            "source_file_sha256": "sha256:file",
            "parse_status": "success",
            "source_index_status": "ready",
            "source_chunk_count": 3,
            "canonical_source_ready": True,
        }
        with (
            patch.object(lifecycle, "fetch_one", return_value={"document_ir_hash": "sha256:ir"}),
            patch.object(lifecycle, "_source_parse_context", return_value=resolved),
            patch.object(lifecycle, "get_document") as get_document,
        ):
            actual = lifecycle.validate_pinned_source_context(object(), self._context())
        get_document.assert_not_called()
        self.assertEqual("library_document", actual["source_owner_type"])
        self.assertEqual("file-1", actual["library_file_id"])

    def test_library_context_is_rejected_by_document_set_contract(self) -> None:
        with self.assertRaisesRegex(ValueError, "document_set_context_invalid"):
            lifecycle.document_set_entry_type(self._context())

    def test_projection_drift_fails_closed(self) -> None:
        resolved = {
            "document_id": "doc-1",
            "source_kind": "canonical",
            "source_scope": "kb",
            "parse_run_id": "parse-1",
            "source_document_id": "doc-1",
            "retrieval_projection_id": "projection-2",
            "document_ir_hash": "sha256:ir",
            "source_file_id": "file-1",
            "source_file_sha256": "sha256:file",
            "parse_status": "success",
            "source_index_status": "ready",
            "source_chunk_count": 3,
            "canonical_source_ready": True,
        }
        with (
            patch.object(lifecycle, "fetch_one", return_value={"document_ir_hash": "sha256:ir"}),
            patch.object(lifecycle, "_source_parse_context", return_value=resolved),
        ):
            with self.assertRaisesRegex(ValueError, "document_source_context_mismatch"):
                lifecycle.validate_pinned_source_context(object(), self._context())


class LibraryDocumentChatRouteTest(unittest.TestCase):
    def _user(self) -> CurrentUser:
        return CurrentUser(
            user_id="admin-1",
            role="admin",
            display_name="Admin",
            auth_method="jwt",
        )

    def test_route_uses_file_identity_and_server_owned_context(self) -> None:
        from app.services.document_composable_chat_service import bind_document_context
        context = {
            "document_title": "guideline.pdf",
            "context_type": "document_source_qa", "source_owner_type": "library_document",
            "library_file_id": "file-1", "source_file_id": "file-1",
            "document_id": "doc-1",
            "source_document_id": "doc-1", "source_file_sha256": "file-hash", "document_ir_hash": "ir-hash",
            "parse_run_id": "parse-1",
            "retrieval_projection_id": "projection-1",
        }
        with (
            patch.object(library_api, "get_file_or_raise") as get_file,
            patch.object(library_api, "resolve_library_document_chat_context", return_value=context) as resolve,
            patch.object(library_api, "create_session", return_value={"session_id": "session-1", "runtime_kind": "pi_v1"}) as create,
            patch("app.services.document_composable_chat_service.require_available"),
            patch("app.services.agent_runtime_node_client.AgentRuntimeNodeClient"),
            patch("app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding") as provision,
        ):
            response = library_api.create_library_document_chat_session(
                "file-1",
                library_api.CreateLibraryDocumentChatBody(),
                conn=MagicMock(),
                current_user=self._user(),
            )
        get_file.assert_called_once()
        resolve.assert_called_once_with(
            unittest.mock.ANY,
            file_id="file-1",
            user_id="admin-1",
            is_admin=True,
            bind_controlled_excerpt_experiment=False,
        )
        self.assertEqual(bind_document_context(context), create.call_args.kwargs["document_context"])
        self.assertEqual("pi_v1", create.call_args.kwargs["runtime_kind"])
        provision.assert_called_once()
        self.assertEqual("session-1", response["data"]["session_id"])

    def test_member_asks_with_own_visibility(self) -> None:
        member = CurrentUser(user_id="member-1", role="member", display_name="Member", auth_method="jwt")
        with (
            patch.object(library_api, "get_file_or_raise") as get_file,
            patch.object(library_api, "resolve_library_document_chat_context", return_value={"document_title": "a.pdf"}) as resolve,
            patch.object(library_api, "create_session", return_value={"session_id": "s-2", "runtime_kind": "legacy"}),
            patch("app.services.document_composable_chat_service.require_available"),
            patch("app.services.document_composable_chat_service.bind_document_context", side_effect=lambda c: c),
        ):
            library_api.create_library_document_chat_session(
                "file-1", library_api.CreateLibraryDocumentChatBody(), conn=MagicMock(), current_user=member,
            )
        self.assertFalse(get_file.call_args.kwargs["is_admin"])
        self.assertFalse(resolve.call_args.kwargs["is_admin"])
        with self.assertRaises(HTTPException) as raised:
            library_api.create_library_document_chat_session(
                "file-1", library_api.CreateLibraryDocumentChatBody(controlled_excerpt_experiment=True),
                conn=MagicMock(), current_user=member,
            )
        self.assertEqual(403, raised.exception.status_code)

    def test_not_ready_maps_to_conflict(self) -> None:
        with (
            patch.object(library_api, "get_file_or_raise"),
            patch.object(
                library_api,
                "resolve_library_document_chat_context",
                side_effect=ValueError("DOCUMENT_SOURCE_QA_NOT_READY"),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                library_api.create_library_document_chat_session(
                    "file-1",
                    library_api.CreateLibraryDocumentChatBody(),
                    conn=object(),
                    current_user=self._user(),
                )
        self.assertEqual(409, raised.exception.status_code)
        self.assertEqual("DOCUMENT_SOURCE_QA_NOT_READY", raised.exception.detail)

    def test_forbidden_maps_to_forbidden(self) -> None:
        with (
            patch.object(library_api, "get_file_or_raise"),
            patch.object(
                library_api,
                "resolve_library_document_chat_context",
                side_effect=ValueError("DOCUMENT_SOURCE_QA_FORBIDDEN"),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                library_api.create_library_document_chat_session(
                    "file-1",
                    library_api.CreateLibraryDocumentChatBody(),
                    conn=object(),
                    current_user=self._user(),
                )
        self.assertEqual(403, raised.exception.status_code)
        self.assertEqual("DOCUMENT_SOURCE_QA_FORBIDDEN", raised.exception.detail)

    def test_disabled_experiment_maps_to_service_unavailable(self) -> None:
        with (
            patch.object(library_api, "get_file_or_raise"),
            patch.object(
                library_api,
                "resolve_library_document_chat_context",
                side_effect=ValueError(
                    "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_DISABLED"
                ),
            ) as resolve,
        ):
            with self.assertRaises(HTTPException) as raised:
                library_api.create_library_document_chat_session(
                    "file-1",
                    library_api.CreateLibraryDocumentChatBody(
                        controlled_excerpt_experiment=True
                    ),
                    conn=object(),
                    current_user=self._user(),
                )
        self.assertEqual(503, raised.exception.status_code)
        self.assertEqual(
            "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_DISABLED",
            raised.exception.detail,
        )
        self.assertTrue(
            resolve.call_args.kwargs["bind_controlled_excerpt_experiment"]
        )

    def test_controlled_route_persists_native_session_contract(self) -> None:
        context = {
            "document_title": "source.txt",
            "document_id": "doc-1",
            "parse_run_id": "parse-1",
            "retrieval_projection_id": "projection-1",
        }
        contract = {
            "mode": "controlled_document_evidence_delivery",
            "contract_version": "default-agent-document-limited-explanation/v6",
        }
        conn = MagicMock()
        with (
            patch.object(library_api, "get_file_or_raise"),
            patch.object(
                library_api,
                "resolve_library_document_chat_context",
                return_value=context,
            ),
            patch.object(
                library_api,
                "create_session",
                return_value={"session_id": "session-1", "runtime_kind": "pi_v1"},
            ),
            patch(
                "app.services.agent_controlled_excerpt_contract_service."
                "enroll_controlled_publication_contract",
                return_value=contract,
            ) as enroll,
            patch(
                "app.services.agent_runtime_node_client.AgentRuntimeNodeClient"
            ) as node_client,
            patch(
                "app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding"
            ) as ensure_binding,
        ):
            response = library_api.create_library_document_chat_session(
                "file-1",
                library_api.CreateLibraryDocumentChatBody(
                    controlled_excerpt_experiment=True
                ),
                conn=conn,
                current_user=self._user(),
            )

        enroll.assert_called_once_with(
            unittest.mock.ANY,
            chat_session_id="session-1",
            actor_user_id="admin-1",
            file_id="file-1",
            is_admin=True,
        )
        ensure_binding.assert_called_once()
        conn.commit.assert_called_once()
        node_client.return_value.close.assert_called_once()
        self.assertEqual(
            "default-agent-document-limited-explanation/v6",
            response["data"]["controlled_publication_contract_version"],
        )

    def test_missing_file_maps_to_not_found(self) -> None:
        with patch.object(
            library_api,
            "get_file_or_raise",
            side_effect=ValueError("FILE_NOT_FOUND"),
        ):
            with self.assertRaises(HTTPException) as raised:
                library_api.create_library_document_chat_session(
                    "file-1",
                    library_api.CreateLibraryDocumentChatBody(),
                    conn=object(),
                    current_user=self._user(),
                )
        self.assertEqual(404, raised.exception.status_code)
        self.assertEqual("FILE_NOT_FOUND", raised.exception.detail)


if __name__ == "__main__":
    unittest.main()
