import unittest
from unittest.mock import patch
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
from app.services.chat_service import derive_local_chat_title
class ReleaseCandidateTests(unittest.TestCase):
    def setUp(self):
        self.docs=[{'source_document_id':'a','document_title':'设备制度.pdf'},
                   {'source_document_id':'b','document_title':'设备制度(2026版).pdf'}]
    def test_selected_set(self):
        v=freeze_delivery_requirement('依据所选资料，说明归还时间。',self.docs,selected_document_ids=['a','b'])
        self.assertEqual(v['target_document_ids'],['a','b']); self.assertFalse(v['needs_clarification'])
    def test_no_selection_not_readable_scope(self):
        for ids in (None,[]):
            self.assertTrue(freeze_delivery_requirement('依据所选资料回答',self.docs,selected_document_ids=ids)['needs_clarification'])
    def test_explicit_missing_not_rescued(self):
        v=freeze_delivery_requirement('依据所选资料以及《完全不同的资料》回答',self.docs,selected_document_ids=['a'])
        self.assertTrue(v['needs_clarification'])
    def test_version_conflict(self):
        self.assertTrue(freeze_delivery_requirement('依据《设备制度(2025版)》回答',self.docs,selected_document_ids=['a'])['needs_clarification'])
    def test_unavailable_not_admitted(self):
        v=freeze_delivery_requirement('依据所选资料回答',self.docs,selected_document_ids=['invalid'])
        self.assertEqual(v['target_document_ids'],[]);self.assertTrue(v['needs_clarification'])
    def test_title_deterministic(self):
        self.assertEqual(derive_local_chat_title('  你好\n 世界。 '),'你好 世界')
        self.assertEqual(len(derive_local_chat_title('字'*60)),20)
        self.assertEqual(derive_local_chat_title(''),'新对话')
