"""Adopted sources survive the public detail boundary, without repairing input."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest

from app.services.knowledge_source_projection_service import (
    HostReceiptRegistry, project_receipt_refs_with_usage, verify_persisted_source_receipt_seal,
)
from app.services.skill_run_router_service import _normalize_general_run_detail


class SkillRunGroundingDetailTests(unittest.TestCase):
    def test_valid_host_projection_reaches_only_the_top_level_unchanged(self):
        registry = HostReceiptRegistry(request_id='run', run_id='run')
        receipt = registry.mint(document_id='doc', document_name='合成依据', chunk_id='chunk',
            page_no=7, excerpt='本次已采用的原文', origin_run_id='run',
            runtime_owner='tool_runtime', usage='citation')
        grounding = project_receipt_refs_with_usage(registry, [receipt.source_ref], usage='citation')
        before = deepcopy(grounding)
        result = _normalize_general_run_detail(dict(run_id='run', status='success',
            output='已核对正文', knowledge_grounding=grounding), None)
        self.assertEqual(result['knowledge_grounding'], before)
        self.assertEqual(grounding, before)
        self.assertTrue(verify_persisted_source_receipt_seal(result['knowledge_grounding']['sources'][0]))
        self.assertNotIn('knowledge_grounding', result['analysis_result'])
        self.assertIsNone(result['trace'])

    def test_missing_grounding_remains_absent(self):
        result = _normalize_general_run_detail(dict(run_id='run', status='success'), None)
        self.assertNotIn('knowledge_grounding', result)

    def test_invalid_grounding_is_not_forwarded_or_repaired(self):
        for value in (None, {}, {'status':'used', 'scope':'skill_kb', 'sources':[{'document_id':'doc'}]}):
            with self.subTest(value=value):
                before = deepcopy(value)
                result = _normalize_general_run_detail(dict(run_id='run', status='success',
                    knowledge_grounding=value), None)
                self.assertNotIn('knowledge_grounding', result)
                self.assertEqual(value, before)
