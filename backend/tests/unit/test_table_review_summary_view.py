import unittest
from unittest.mock import patch


class TableReviewSummaryViewTests(unittest.TestCase):
    def full(self):
        report = dict(overall_verdict='不合理', items=[dict(reason='合成原因' * 100)], evidence_floor=dict(findings=['x'] * 50))
        item = dict(item_index=0, item_key='k', group_key='组1', row_indices=[2, 3], rows=[{'名称': '甲'}], cell_refs={'c1': {}},
                    status='不合理', execution_status='success', attempt=1, error_code=None, safe_reason=None, gaps=[],
                    result=dict(findings=[{}] * 9, check_items_report=report, check_items=[{}] * 9),
                    tool_calls=[{'tool': 'search'}], deliveries=[],
                    child_run=dict(run_id='child', skill_id='s', skill_version_id='v', check_items_report=report, evidence_floor={}))
        return dict(kind='user_table_review/v1', run_id='r', status='success', counts={'total': 1, '不合理': 1},
                    completion=dict(notice='已给出结论 9/9 项', status='complete', items=[{}] * 9), unfinished=False,
                    owner_user_id='o', items=[item])

    def test_list_carries_headers_only(self):
        from app.services.table_review_service import summary_view
        view = summary_view(self.full())
        self.assertEqual(view['items'], [dict(item_index=0, item_key='k', group_key='组1', row_indices=[2, 3], status='不合理',
            execution_status='success', attempt=1, error_code=None, safe_reason=None, verdict='不合理',
            child_run=dict(run_id='child', skill_id='s', skill_version_id='v'))])
        self.assertEqual(view['completion'], dict(notice='已给出结论 9/9 项', status='complete'))
        self.assertEqual((view['counts'], view['owner_user_id'], view['status']), ({'total': 1, '不合理': 1}, 'o', 'success'))

    def test_retry_eligibility_and_block_explanation_survive_the_public_summary(self):
        from app.services.table_review_service import summary_view
        full=self.full()
        full['items'][0].update(retry_available=False,retry_block_reason='资料太多')
        item=summary_view(full)['items'][0]
        self.assertFalse(item['retry_available'])
        self.assertEqual(item['retry_block_reason'],'资料太多')
        self.assertNotIn('result',item)
        full['items'][0].update(retry_available=True,retry_block_reason=None)
        self.assertTrue(summary_view(full)['items'][0]['retry_available'])

    def test_one_object_returns_its_full_saved_item(self):
        from fastapi import HTTPException
        from app.services import table_review_service
        full = self.full()
        with patch.object(table_review_service, 'summary', return_value=full):
            self.assertIs(table_review_service.summary_item(None, 'r', 0, user_id='o'), full['items'][0])
            with self.assertRaises(HTTPException) as caught:
                table_review_service.summary_item(None, 'r', 5, user_id='o')
        self.assertEqual(caught.exception.status_code, 404)

    def test_optional_projection_error_is_only_present_when_it_exists(self):
        from app.services.table_review_service import summary_view
        full = self.full()
        full['items'][0]['runtime_limits_error'] = None
        self.assertNotIn('runtime_limits_error',summary_view(full)['items'][0])
        diagnostic = dict(code='completion_projection_failed',exception_type='ValueError')
        full['items'][0]['runtime_limits_error'] = diagnostic
        self.assertEqual(summary_view(full)['items'][0]['runtime_limits_error'],diagnostic)


if __name__ == '__main__':
    unittest.main()
