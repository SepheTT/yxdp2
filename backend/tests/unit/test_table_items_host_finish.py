"""Bounded table termination preserves evidence and correction ownership."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from tests.unit import test_table_check_items as fixture_module
from app.services.structured_table_result_service import TableRowAccumulator


class HostFinishTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.TableItems()
        self.fixture.setUp()
        self.acc = self.fixture.acc

    def test_complete_frozen_pairs_can_finish_without_model_ack(self):
        self.fixture.append([self.fixture.row(), self.fixture.row('c1'), self.fixture.row('c2')])
        self.assertTrue(self.acc.can_finish_items())
        report = self.fixture.finish()['output_object']
        self.assertEqual(report['completion']['resolved_pairs'], 3)

    def test_missing_or_foreign_pair_cannot_replace_denominator(self):
        self.fixture.append([self.fixture.row(), self.fixture.row('c1')])
        self.assertFalse(self.acc.can_finish_items())
        self.acc.item_rows['one', 'foreign'] = deepcopy(self.acc.item_rows['one', 'c0'])
        self.assertFalse(self.acc.can_finish_items())

    def test_pending_evidence_correction_must_get_its_existing_opportunity(self):
        self.fixture.append([self.fixture.row(basis=[]), self.fixture.row('c1'), self.fixture.row('c2')])
        self.assertTrue(self.acc.item_correction_pending)
        self.assertFalse(self.acc.can_finish_items())
        self.fixture.append([self.fixture.row()])
        self.assertTrue(self.acc.can_finish_items())
        self.assertEqual(self.fixture.finish()['output_object']['items'][0]['conclusion_code'], 'no_concern')

    def test_final_source_drift_still_fails_after_host_finish_eligibility(self):
        self.fixture.append([self.fixture.row(), self.fixture.row('c1'), self.fixture.row('c2')])
        self.assertTrue(self.acc.can_finish_items())
        self.fixture.obj['rows'][0]['fields']['剂量'] = '999mg'
        with self.assertRaisesRegex(Exception, 'input_changed'):
            self.fixture.finish()

    def test_unbounded_table_and_record_contract_do_not_auto_finish(self):
        self.assertFalse(TableRowAccumulator().can_finish_items())
        self.acc.item_contract['object_collection'] = 'record_orders'
        self.assertFalse(self.acc.can_finish_items())
