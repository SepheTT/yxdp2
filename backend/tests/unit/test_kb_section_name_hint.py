"""Pure offline: a document_name that matches no bound document names the readable ones."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.tool_runtime import read_skill_kb_section_tool as tool


class SectionNameHintTests(unittest.TestCase):
    def read(self, args):
        exact = [SimpleNamespace(doc_id='d1'), SimpleNamespace(doc_id='d2')]
        titles = {'d1': '指导原则.pdf', 'd2': '专家共识.pdf'}
        run_ctx = SimpleNamespace(run_id='run', user_id='u', is_admin=False, kb_scope=None)
        dispatch = SimpleNamespace(version_meta={'skill_id': 'skill'}, kb_read_progress={}, kb_search_audit=[])
        executor = tool.build_read_skill_kb_section_tool(None, receipt_minter=None).build_executor(run_ctx, dispatch)
        with patch('app.services.document_section_organize.bound_item', return_value=None), \
             patch.object(tool, '_resolve_bound_doc_ids', return_value=['d1', 'd2']), \
             patch.object(tool, 'resolve_retrieval_scope', return_value=SimpleNamespace(canonical_scopes=exact)), \
             patch.object(tool, 'fetch_one', side_effect=lambda conn, sql, params: {'doc_title': titles[params[0]]}):
            return executor(args).payload

    def test_unknown_name_lists_bound_documents(self):
        payload = self.read({'document_name': '处方点评工作表', 'page_no': 1})
        self.assertEqual(payload['error'], 'section_document_ambiguous_or_unavailable')
        self.assertEqual(payload['available_documents'], ['指导原则.pdf', '专家共识.pdf'])
        self.assertIn('检查对象本身不是绑定资料', payload['notice'])

    def test_schema_states_exact_title(self):
        self.assertIn('document_name须与绑定资料标题完全一致', tool.SCHEMA['function']['description'])


if __name__ == '__main__':
    unittest.main()
