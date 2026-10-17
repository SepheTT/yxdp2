"""An earlier answer still shows the source version it cited after a rebuild superseded it."""
from tests.support import test_env  # noqa: F401
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_source_reading_service as reading
from app.services import source_qa_service
from app.services.document_version_scope_service import CanonicalDocumentScope
from backend.tests.unit.test_document_source_reading_service import _context, _scope

AUTH = SimpleNamespace(kind="user_chat", session_id="session-1", actor_user_id="user-1")
LIVE = "app.services.document_version_scope_service.was_live_projection"


def resolve(scope):
    return lambda conn, authorization_context, requested_scope: scope


class CitedVersionScopeTests(unittest.TestCase):
    def bound(self, scope, **kwargs):
        return reading._resolve_bound_canonical_scope(None, context=_context(), authorization_context=AUTH,
                                                      resolve_fn=resolve(scope), **kwargs)

    def test_answering_still_requires_the_current_version(self):
        with patch(LIVE, return_value=True), self.assertRaisesRegex(ValueError, "reading_version_changed"):
            self.bound(_scope(projection="projection-2"))

    def test_a_cited_version_that_was_live_is_read_as_cited(self):
        with patch(LIVE, return_value=True) as live:
            _, exact = self.bound(_scope(projection="projection-2"), cited_version=True)
        self.assertEqual(exact, CanonicalDocumentScope("doc-1", "parse-1", "projection-1"))
        self.assertEqual(live.call_args.args[1:], ("doc-1", "parse-1", "projection-1"))

    def test_a_cited_version_that_never_went_live_stays_closed(self):
        with patch(LIVE, return_value=False), self.assertRaisesRegex(ValueError, "reading_version_changed"):
            self.bound(_scope(projection="projection-2"), cited_version=True)

    def test_lost_permission_closes_before_any_version_check(self):
        with patch(LIVE, return_value=True) as live, self.assertRaisesRegex(ValueError, "reading_permission_denied"):
            self.bound(_scope(projection="projection-2", denied=("doc-1",)), cited_version=True)
        live.assert_not_called()


class CitedChildrenGatewayTests(unittest.TestCase):
    def test_an_unsealed_scope_cannot_open_a_cited_version(self):
        from app.services.document_retrieval_gateway import DocumentRetrievalGatewayError, open_cited_children
        forged = SimpleNamespace(_seal=object(), canonical_scopes=(CanonicalDocumentScope("doc-1", "parse-2", "projection-2"),),
                                 _historical_doc_ids=frozenset())
        with patch(LIVE, return_value=True), self.assertRaisesRegex(DocumentRetrievalGatewayError, "untrusted_resolved_scope"):
            open_cited_children(None, resolved_scope=forged, cited_scope=CanonicalDocumentScope("doc-1", "parse-1", "projection-1"),
                                chunk_ids=["chunk-1"])


class ViewRevalidationTests(unittest.TestCase):
    def test_viewing_a_source_reads_with_the_cited_version_allowed(self):
        with patch.object(source_qa_service, "revalidate") as strict:
            source_qa_service.revalidate_for_view(None, {}, {"doc_id": "doc-1"})
        self.assertEqual(strict.call_args.kwargs, {"cited_version": True})


if __name__ == "__main__":
    unittest.main()
