"""EX-014: a structurally readable table does not prove input sufficiency."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TableCompletenessTests(unittest.TestCase):
    @patch('app.services.user_table_review.read_material')
    def test_unrelated_columns_never_claim_semantic_completeness(self, read):
        from app.services.table_review_entry_service import preview
        # Objects from unrelated domains exercise the same platform behavior.
        for fields in ({'错误列甲': 'x'}, {'收费编号': 'x'}, {'检验批号': 'x'}):
            with self.subTest(fields=fields):
                read.return_value = dict(structure_preview={'objects': 1, 'rows': 1},
                    objects=[dict(row_indices=[2], group_key='', gaps=[], rows=[dict(row=2, fields=fields)])])
                result = preview(None, file_id='synthetic', mapping={}, user_id='synthetic')
                self.assertTrue(result['ready'])  # Structure only; not sufficient input.
                self.assertEqual(result['column_requirements_status'], 'not_declared')
                self.assertIn('尚未核对所需信息是否齐全', result['input_completeness_notice'])


if __name__ == '__main__':
    unittest.main()
