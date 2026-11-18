from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from app.services import result_item_review_service as reviews


class ItemEnumerationTests(unittest.TestCase):
    def test_three_contracts_and_rejected_packet(self):
        report = dict(schema_version='check_items/v1', items=[
            dict(object_id='o', check_id='c', conclusion_code='issue', reason='原因', basis=[dict(quote='原句')]),
            dict(object_id='o', check_id='n', conclusion_code='no_concern')])
        before = deepcopy(report)
        items = reviews.enumerate_items(report)
        self.assertEqual([i['item_key'] for i in items], ['items/0'])
        changed = deepcopy(report); changed['items'][0]['basis'][0]['quote'] = '新原句'
        self.assertNotEqual(items[0]['item_hash'], reviews.enumerate_items(changed)[0]['item_hash'])
        self.assertEqual(report, before)
        report['evidence_policy'] = 'layered_evidence/v1'
        self.assertEqual(reviews.enumerate_items(report), [])
        report['items'][0].update(adoption_status='adopted', execution_status='completed', normalized_label='issue')
        self.assertEqual(len(reviews.enumerate_items(report)), 1)
        self.assertEqual(len(reviews.enumerate_items(dict(schema_version='check_runner/v1', cells=[dict(code='issue')]))), 1)
        legacy = dict(encounter_ref={'version_id':'v'}, issues=[dict(issue_id='I1', problem='问题'),
            dict(issue_id='I2', problem='已阻断', record_evidence_status='blocked')], ledger=[
            dict(verdict='issue:I1'), dict(verdict='class_confirmation_required', name='类别')])
        self.assertEqual([i['item_key'] for i in reviews.enumerate_items(legacy)], ['issues/0', 'ledger/1'])

    def test_old_table_without_child_and_fixed_statuses(self):
        raw = dict(result=dict(findings=[dict(verdict='不合理', reason='问题'), dict(verdict='需人工', reason='缺材料'),
            dict(verdict='合理')]))
        entries = reviews.enumerate_items(reviews.table_report(raw), prefix='table/4/')
        self.assertEqual([i['item_key'] for i in entries], ['table/4/findings/0', 'table/4/findings/1'])
        self.assertEqual(list(reviews.STATUS_LABELS.values()), ['待处理', '已确认问题', '不是问题', '已处理'])

    def test_stale_status_is_not_applied_and_history_remains(self):
        item = reviews.enumerate_items(dict(schema_version='check_items/v1', items=[dict(conclusion_code='issue')]))[0]
        history = [dict(item_key=item['item_key'], item_hash='old', status='resolved', revision=1,
            note='已处理', user_id='u', user_label='复核人', created_at='2026-11-18')]
        value = reviews.project([item], history, editable=False)
        self.assertEqual(value['pending_count'], 1)
        self.assertEqual(value['items'][0]['status'], 'pending')
        self.assertEqual(value['items'][0]['revision'], 1)
        self.assertEqual(value['items'][0]['history'][0]['current_result'], False)

    def test_table_findings_with_text_child_use_the_parent_report(self):
        import json
        item=dict(profile='user_table_review/v1',item_index=3,
            result_json=json.dumps(dict(result=dict(findings=[dict(verdict='不合理',reason='问题')]))))
        run,index,entries=reviews.batch_scope('parent',item,dict(run_id='child',output_object_json='{}'))
        self.assertEqual((run,index),('parent',3))
        self.assertEqual(entries[0]['item_key'],'table/3/findings/0')

    def test_structured_table_uses_the_same_child_scope_as_single_report(self):
        import json
        report=dict(schema_version='check_items/v1',items=[dict(conclusion_code='manual_required')])
        item=dict(profile='user_table_review/v1',item_index=3,result_json=json.dumps(dict(result=dict(check_items_report=report))))
        run,index,entries=reviews.batch_scope('parent',item,dict(run_id='child',output_object_json=json.dumps(report)))
        self.assertEqual((run,index),('child',None))
        self.assertEqual(entries,reviews.enumerate_items(report))


if __name__ == '__main__':
    unittest.main()
