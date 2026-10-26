"""A table batch publishes its items' own floors; the parent never re-matches them."""
from tests.support import test_env  # noqa: F401
import json
from unittest import TestCase

from app.services.common_result_exit_service import submit_result
from app.services.user_table_review import batch_floor


def _report(verdict, gaps=()):
    finding = dict(check_label='适应证审查', conclusion='诊断无适应证', verdict=verdict,
                   reason='【问题提示】诊断不在说明书适应证内[[r_8c3c964990]]', basis=[],
                   gap_reasons=list(gaps), floor_verdict='需人工' if gaps else '已核对依据')
    return dict(item_index=0, status='success', result=dict(
        verdict=verdict, findings=[finding],
        check_items_report=dict(schema_version='check_items/v1', overall_verdict=verdict)))


def _batch(reports, floor):
    output_object = dict(reports=reports, batch_status='all_succeeded')
    result = dict(status='success', output_object=output_object,
                  output=json.dumps(output_object, ensure_ascii=False))
    if floor:
        result['trace'] = {'evidence_floor': batch_floor(reports)}
    return result


class TableBatchFloorTests(TestCase):
    def test_parent_exit_keeps_sealed_item_verdicts(self):
        reports = [_report('合理'), _report('不合理')]
        # Without the projected floor the parent re-audits the batch and stamps every item.
        stamped = submit_result(_batch(reports, floor=False), version={}, run_id='parent')
        self.assertIn('【需人工】', stamped['output'])
        submitted = submit_result(_batch(reports, floor=True), version={}, run_id='parent')
        self.assertEqual(json.loads(submitted['output'])['reports'], reports)
        self.assertEqual(submitted['output_object']['reports'], reports)
        self.assertFalse(submitted['trace']['evidence_floor']['needs_manual'])

    def test_item_gaps_and_failed_items_remain_manual(self):
        self.assertTrue(batch_floor([_report('需人工', ['citation_rejected'])])['needs_manual'])
        self.assertTrue(batch_floor([_report('合理'), dict(item_index=1, status='failed')])['needs_manual'])
