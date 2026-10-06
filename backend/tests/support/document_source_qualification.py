"""Current-source fixture for tests that mock retrieval/ACL, not source lineage.

Source lifecycle, races, missing rows and historical authorization are exercised
against real PG in test_document_source_version_pg. Never install in test_env.
"""
from unittest.mock import patch


def mock_current_sources(test):
    def current(conn, ids, **kwargs):
        return list(dict.fromkeys(ids)), {}
    for target in ('app.services.document_source_version_service.filter_default_doc_ids',
                   'app.services.document_retrieval_gateway.filter_default_doc_ids'):
        owner = patch(target, side_effect=current)
        owner.start(); test.addCleanup(owner.stop)
    owner = patch('app.services.document_retrieval_gateway.persisted_history_doc_ids', return_value=frozenset())
    owner.start(); test.addCleanup(owner.stop)
