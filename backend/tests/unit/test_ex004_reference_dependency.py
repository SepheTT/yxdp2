from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import MagicMock, patch
from app.services import general_authoring_session_service as service


class ReferenceDependencyTests(unittest.TestCase):
    def organize(self, raw):
        model = MagicMock()
        model.call_structured_exact.return_value = (dict(turn_type='checks', checks=[dict(
            label='按所选原文核对', instruction=raw, source_quote=raw,
            no_concern_basis_roles=['object_original','reference_original'],
            no_concern_requires_tools=['read_drug_label'])]), {})
        with patch.object(service,'_assert_route_stable',return_value={}), patch.dict('os.environ',{'CHECK_RUNNER_AUTHORING':'0'}):
            return service.organize_checks(None,dict(session_id='s'),raw=raw,user_id='u',
                bound_reference_file_ids=['pdf'],llm_client=model), model

    def test_pdf_does_not_imply_structured_package_dependency(self):
        checks, model = self.organize('按照所选资料原文核对适用条件')
        self.assertNotIn('no_concern_requires_tools',checks[0])
        self.assertIn('reference_original',checks[0]['no_concern_basis_roles'])
        self.assertTrue(model.call_structured_exact.call_args.kwargs['context']['bound_reference_file_ids'])

    def test_explicit_structured_source_requirement_is_retained(self):
        checks, _ = self.organize('必须使用结构化说明书库 read_drug_label 核对')
        self.assertEqual(checks[0]['no_concern_requires_tools'],['read_drug_label'])
