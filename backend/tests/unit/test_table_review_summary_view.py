import json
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

    def test_legacy_object_exposes_only_its_own_unchecked_checks(self):
        from app.services.table_review_service import summary_item, summary_view
        full = self.full()
        full['items'][0]['result'] = {'findings': [{'verdict': '需人工'}]}
        full['completion']['items'] = [
            dict(object_id='0', status='manual_required', label='需人工项', reason='已经给出判断'),
            dict(object_id='0', status='not_checked', label='数量', reason='还没有收到结论'),
            dict(object_id='1', status='not_checked', label='另一个对象', reason='未检查'),
        ]
        with patch('app.services.table_review_service.summary', return_value=full):
            item = summary_item(None, 'r', 0, user_id='o')
        self.assertEqual(item['unchecked_checks'], [dict(label='数量', reason='还没有收到结论')])
        self.assertNotIn('unchecked_checks', summary_view(full)['items'][0])
        self.assertNotIn('unchecked_checks', full['items'][0])

    def test_optional_projection_error_is_only_present_when_it_exists(self):
        from app.services.table_review_service import summary_view
        full = self.full()
        full['items'][0]['runtime_limits_error'] = None
        self.assertNotIn('runtime_limits_error',summary_view(full)['items'][0])
        diagnostic = dict(code='completion_projection_failed',exception_type='ValueError')
        full['items'][0]['runtime_limits_error'] = diagnostic
        self.assertEqual(summary_view(full)['items'][0]['runtime_limits_error'],diagnostic)


    def test_confirmed_source_shows_original_headings_and_cells_in_physical_order(self):
        from copy import deepcopy
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from openpyxl import Workbook
        from app.services import table_review_entry_service as entry
        from app.services.table_prescription_material import prepare_table_prescriptions

        with TemporaryDirectory() as temp:
            path = Path(temp) / 'test.xlsx'
            book = Workbook()
            sheet = book.active
            sheet.title = '冻结原表'
            sheet.append(['用法信息', None, '内部列'])
            sheet.merge_cells('A1:B1')
            sheet.append(['频次', '频次', '非映射列'])
            sheet.append([0, '  ', '不属于所查对象'])
            book.save(path)
            mapping = dict(sheet='冻结原表', header_rows=[1, 2], data_start_row=3,
                           column_mapping=dict(column_A='B', column_B='A'))
            marker = {'inputs': {'file': 'source', 'mapping': mapping}}
            frozen = prepare_table_prescriptions(path, file_id='source', **mapping)['objects'][0]

            with patch.object(entry, 'file_path', return_value=path) as resolve:
                source = entry.frozen_source_table(None, marker, frozen, user_id='reader', is_admin=False)
                resolve.assert_called_once_with(None, 'source', 'reader', False)
                self.assertEqual((source['file_id'], source['file_hash'], source['sheet']),
                                 ('source', next(iter(frozen['cell_refs'].values()))['file_hash'], '冻结原表'))
                self.assertEqual([(c['column'], c['field'], [l['text'] for l in c['levels']])
                                  for c in source['columns']], [('A', 'column_B', ['用法信息', '频次']),
                                                               ('B', 'column_A', ['用法信息', '频次'])])
                self.assertEqual([c['levels'][0]['anchor'] for c in source['columns']], ['A1', 'A1'])
                self.assertEqual([(cell['coordinate'], cell['text']) for cell in source['rows'][0]['cells']],
                                 [('A3', '0'), ('B3', '  ')])
                self.assertEqual([(cell['cell_ref'], cell['value']) for cell in source['rows'][0]['cells']],
                                 [('c2', '0'), ('c1', '')])
                self.assertEqual(source['rows'][0]['reference_text'], 'column_A：；column_B：0')
                self.assertNotIn('不属于所查对象', str(source))
                tampered = deepcopy(marker)
                tampered['inputs']['mapping']['sheet'] = '其他工作表'
                self.assertIsNone(entry.frozen_source_table(None, tampered, frozen, user_id='reader', is_admin=False))
                tampered = deepcopy(marker)
                tampered['inputs']['mapping']['column_mapping'] = dict(column_A='A', column_B='B')
                self.assertIsNone(entry.frozen_source_table(None, tampered, frozen, user_id='reader', is_admin=False))
                self.assertIsNone(entry.frozen_source_table(None, marker, {'row_indices': [3]}, user_id='reader', is_admin=False))
                tampered_input = deepcopy(frozen)
                tampered_input['rows'][0]['fields']['column_B'] = '不在原表的文字'
                self.assertIsNone(entry.frozen_source_table(None, marker, tampered_input, user_id='reader', is_admin=False))
                tampered = deepcopy(marker)
                tampered['inputs']['mapping'].pop('header_rows')
                self.assertIsNone(entry.frozen_source_table(None, tampered, frozen, user_id='reader', is_admin=False))
                path.write_bytes(path.read_bytes() + b'changed')
                self.assertIsNone(entry.frozen_source_table(None, marker, frozen, user_id='reader', is_admin=False))
            with patch.object(entry, 'file_path', side_effect=ValueError('revoked')):
                self.assertIsNone(entry.frozen_source_table(None, marker, frozen, user_id='reader', is_admin=False))

    def test_source_lookup_is_lazy_and_never_opens_an_unreadable_batch(self):
        from fastapi import HTTPException
        from app.api.v1.skill_runs import get_table_review_item_endpoint
        from app.schemas.auth import CurrentUser
        from app.services import table_review_entry_service as entry, table_review_service as table

        actor = CurrentUser(user_id='reader', display_name='reader', role='member', auth_method='debug')
        with patch.object(entry, 'frozen_source_table') as source, patch.object(table, 'summary_item', return_value={}), \
                patch.object(table, 'read_access', return_value=(True, 'revoked')):
            get_table_review_item_endpoint('parent', 0, conn=None, current_user=actor)
            with self.assertRaises(HTTPException) as blocked:
                get_table_review_item_endpoint('parent', 0, conn=None, include_source=True, current_user=actor)
            self.assertEqual(blocked.exception.status_code, 403)
            source.assert_not_called()


    def test_table_endpoints_strip_error_code_from_non_admin_payloads(self):
        from app.api.v1.skill_runs import get_table_review_item_endpoint, get_table_review_summary_endpoint
        from app.schemas.auth import CurrentUser
        from app.services import table_review_service

        full = self.full()
        item = full['items'][0]
        item.update(error_code='synthetic_private_code', safe_reason='资料暂时无法读取')
        for role in ('viewer', 'member', 'admin'):
            with self.subTest(role=role), patch.object(table_review_service, 'summary', return_value=full), \
                    patch.object(table_review_service, 'summary_item', return_value=item), \
                    patch.object(table_review_service, 'item_blueprint', return_value=(None, None)):
                actor = CurrentUser(user_id='reader', display_name='reader', role=role, auth_method='debug')
                summary = get_table_review_summary_endpoint('r', conn=None, current_user=actor)['data']['items'][0]
                response = get_table_review_item_endpoint('r', 0, conn=None, current_user=actor)
                detail = json.loads(response.body)['data']
                for result in (summary, detail):
                    self.assertEqual('error_code' in result, role == 'admin')
                    self.assertEqual(result['safe_reason'], '资料暂时无法读取')
                if role == 'admin':
                    self.assertEqual(detail['error_code'], item['error_code'])
                else:
                    for key in ('tool_calls', 'deliveries', 'child_run'):
                        self.assertNotIn(key, detail)
                self.assertEqual(item['error_code'], 'synthetic_private_code')


if __name__ == '__main__':
    unittest.main()
