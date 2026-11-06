"""EX-005: an explicit file scope accepts separately written product fields."""
import unittest
from app.services.agent_composable_delivery_service import freeze_delivery_requirement


class ExplicitLabelIdentity(unittest.TestCase):
    DOCS = [dict(source_document_id='levo', document_title='左氧氟沙星片-浙江普洛康裕制药有限公司-0.5g.pdf'),
        dict(source_document_id='riva', document_title='利伐沙班片-深圳信立泰药业股份有限公司-10mg.pdf'),
        dict(source_document_id='other', document_title='利伐沙班片-其他制药有限公司-10mg.pdf')]

    def test_selected_file_with_adjacent_maker_and_strength(self):
        for question, target in [
            ('请按说明书回答左氧氟沙星片（浙江普洛康裕制药有限公司0.5g）的适应症有哪些？给出处。', 'levo'),
            ('利伐沙班片（深圳信立泰药业股份有限公司10mg）的剂量？', 'riva'),
            ('依据《利伐沙班片（深圳信立泰药业股份有限公司，10 mg）》回答', 'riva'),
            ('利伐沙班片（深圳信立泰药业股份有限公司-10mg）的剂量？', 'riva')]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, self.DOCS, selected_document_ids=[target])
                self.assertFalse(result['needs_clarification'], result)
                self.assertEqual(result['target_document_ids'], [target])

    def test_explicit_conflicts_still_require_clarification(self):
        for question in ['利伐沙班片（其他制药有限公司10mg）的剂量？',
                         '利伐沙班片（深圳信立泰药业股份有限公司5mg）的剂量？']:
            result = freeze_delivery_requirement(question, self.DOCS, selected_document_ids=['riva'])
            self.assertTrue(result['needs_clarification'], result)
            self.assertEqual(result['target_document_ids'], [])

    def test_strength_is_a_field_not_a_substring(self):
        result = freeze_delivery_requirement('利伐沙班片（深圳信立泰药业股份有限公司，10mg）的剂量？',
            [dict(source_document_id='d', document_title='利伐沙班片-深圳信立泰药业股份有限公司-110mg.pdf')], selected_document_ids=['d'])
        self.assertTrue(result['needs_clarification'], result)
