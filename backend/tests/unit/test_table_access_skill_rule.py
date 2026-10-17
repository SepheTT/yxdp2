"""A table batch whose items cite the skill's own rules stays readable; only KB documents need KB access."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from app.services import table_review_service as service
from app.services.general_workflow_v2_service import DependencyUnavailable

VERSION = 'version-1'


def run_with(source_refs):
    item = dict(result_json=json.dumps(dict(child_run=dict(skill_version_id=VERSION, source_refs=source_refs))))
    marker = dict(kind='user_table_review/v1', inputs={}, material_hash='h', sources=[])
    resolver = mock.Mock()
    resolver._readable_document.side_effect = lambda doc_id: (
        {} if doc_id == 'kb-doc' else (_ for _ in ()).throw(DependencyUnavailable('workflow_knowledge_unreadable', doc_id)))
    with mock.patch.object(service, 'marker_for', return_value=(dict(user_id='u1'), marker)), \
            mock.patch.object(service.store, 'items', return_value=[item]), \
            mock.patch.object(service, 'digest', return_value='h'), \
            mock.patch('app.services.user_table_review.read_material', return_value={}), \
            mock.patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(user_id='u1', role='member')), \
            mock.patch('app.services.general_workflow_v2_service.DbDependencyResolver', return_value=resolver):
        return service.read_access(object(), 'run-1', 'u1'), resolver


class TableAccessSkillRuleTests(unittest.TestCase):
    def test_the_run_versions_own_rules_are_not_checked_as_kb_documents(self):
        (has_marker, error), resolver = run_with([dict(document_id='kb-doc'), dict(document_id=f'skill_rule:{VERSION}')])
        self.assertEqual((has_marker, error), (True, None))
        resolver._readable_document.assert_called_once_with('kb-doc')

    def test_rules_of_another_version_or_an_unreadable_kb_document_still_deny(self):
        for refs in ([dict(document_id='skill_rule:other-version')], [dict(document_id='gone-doc')]):
            with self.subTest(refs=refs):
                self.assertEqual(run_with(refs)[0], (True, 'TABLE_REVIEW_ACCESS_DENIED'))


if __name__ == '__main__':
    unittest.main()
