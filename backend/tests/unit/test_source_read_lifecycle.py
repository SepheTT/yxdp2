import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from app.services import agent_default_tool_executor_service as executor

class OriginalRegressionTests(unittest.TestCase):
 def test_expired_started_source_lease_is_not_reclaimed(self):
  now=datetime.now(timezone.utc)
  row={'invocation_id':'i','run_id':'r','attempt_id':'a','binding_attempt_id':'a','host_attempt_id':'a','state':'running','lease_expires_at':now-timedelta(seconds=1),'deadline_at':now+timedelta(seconds=30),'started_at':now-timedelta(seconds=2),'cancel_requested_at':None,'tool_name':'document_source_quote','args_json':{'action':'query'},'replay_policy':'safe','frozen_target_json':{'source_read_lifecycle_policy':'source-read-lifecycle/v1'}}
  with patch.object(executor,'_load_job',return_value=row),patch.object(executor,'get_tool_receipt',return_value=None),patch.object(executor,'fetch_one',return_value={'invocation_id':'i'}),patch.object(executor,'_suspend_job_and_block_host') as block:
   self.assertIsNone(executor.claim_agent_runtime_tool_job(object(),invocation_id='i',worker_id='competitor',now=now))
   self.assertEqual('agent_source_read_consumption_unknown',block.call_args.kwargs['error_code'])

from app.services import source_read_lifecycle_service as life
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.document_source_reading_service import ReadingBudget
from backend.tests.unit.test_composable_tool_execution_failure import ComposableToolExecutionFailureTests
from backend.tests.unit.test_source_continuation_freeze import accept, host_freeze
from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions

class ConsumptionTests(unittest.TestCase):
    def setUp(self):
        self.fixture=ComposableToolExecutionFailureTests();self.fixture.setUp()
        self.row=self.fixture.invocation
        self.row["tool_name"]="document_source_quote"
        self.row['frozen_target_json'][life.KEY]=life.VERSION
        self.tracker=life.Consumption(self.row,'worker')
        self.row['_host_source_read_tracker']=self.tracker

    def test_failure_keeps_current_cumulative_not_prior_twice(self):
        budget=ReadingBudget(consumed_bytes=100,action_count=2)
        self.tracker.bind_budget(budget);budget.begin();budget.consume(73,per_call_remaining=1000)
        self.tracker.complete=True
        result=self.fixture.failure()
        self.assertEqual(result['_host_state']['reading_budget'],{'action_count':3,'consumed_bytes':173})
        self.assertEqual(result['_host_source_read_consumption']['delta'],{'action_count':1,'consumed_bytes':73})
        self.assertNotIn('read_units',result['_host_state'])
        self.assertEqual(set(),tool._expected_actions([result],self.fixture.f.policy,current_round=4))

    def test_scoped_partial_and_merge_count_once(self):
        token=life.CURRENT.set(self.tracker)
        try:
            root=ReadingBudget(consumed_bytes=100,action_count=2);life.bind_budget(root);root.begin()
            child=tool._scoped_budget(root);child.begin();child.consume(73,per_call_remaining=1000)
            self.assertEqual(self.tracker.snapshot()['cumulative'],{'action_count':3,'consumed_bytes':173})
            self.assertEqual('partial_unknown',self.tracker.snapshot()['status'])
            tool._merge_scoped_budget(root,child)
            self.assertEqual(173,self.tracker.snapshot()['cumulative']['consumed_bytes'])
        finally:life.CURRENT.reset(token)

    def test_measurement_failure_preserves_tracker(self):
        def measured(conn,inv):
            b=ReadingBudget();life.bind_budget(b);b.begin();b.consume(73,per_call_remaining=1000);life.read_complete()
            raise tool.AgentControlledExcerptToolError('agent_controlled_input_measurement_unavailable')
        with patch.object(tool,'_execute_controlled_excerpt_tool',side_effect=measured):
            result=tool._execute_with_measurement_failure(object(),self.row)
        self.assertFalse(result['ok']);self.assertEqual('known',self.tracker.snapshot()['status'])
        self.assertEqual(73,self.fixture.failure()['_host_state']['reading_budget']['consumed_bytes'])
        self.assertIsNone(life.CURRENT.get())

    def test_unknown_not_zero_and_payload_cannot_forge_tracker(self):
        self.assertIsNone(self.tracker.snapshot()['cumulative'])
        self.assertEqual('unknown',self.tracker.snapshot()['status'])
        self.assertIsNone(life.carrier({**self.row,'_host_source_read_tracker':{'cumulative':{'action_count':0}}}))
        self.assertIsNone(life.carrier({**self.row,'run_id':'other'}))

    def test_actual_accept_and_host_share_lifecycle_both_conditions(self):
        for flag in (False,True):
            frozen=host_freeze(accept(flag),DeliveryStateTransitions().fixture().contract)['frozen_target_json']
            self.assertEqual(life.VERSION,frozen[life.KEY])
        self.assertFalse(life.selected({}))
        with self.assertRaises(ValueError):life.selected({life.KEY:'future'})
        for action in ('explain','review','stop'):
            self.assertFalse(life.protected({**self.row,'args_json':{'action':action}}))
        self.assertFalse(life.protected({**self.row,'tool_name':'run_skill'}))

    def test_timestamp_offset_is_same_execution(self):
        now=datetime.now(timezone.utc)
        self.row['started_at']=now
        tracker=life.Consumption(self.row,'worker')
        self.assertTrue(tracker.matches({**self.row,'started_at':now.astimezone(timezone(timedelta(hours=8)))}))
        self.assertFalse(tracker.matches({**self.row,'started_at':now+timedelta(microseconds=1)}))

    def test_expiry_keeps_unknown_without_zero_receipt(self):
        now=datetime.now(timezone.utc)
        row={**self.row,'state':'running','started_at':now-timedelta(seconds=5),'deadline_at':now-timedelta(seconds=1),
             'binding_attempt_id':self.row['attempt_id'],'host_attempt_id':self.row['attempt_id']}
        with patch.object(executor,'_load_job',return_value=row),patch.object(executor,'_late_read_is_discardable',return_value=True),patch.object(executor,'get_tool_receipt',return_value=None),patch.object(executor,'_suspend_job_and_block_host') as block,patch.object(executor,'write_tool_receipt') as receipt:
            executor.expire_safe_read_tool(object(),invocation_id=str(row['invocation_id']),now=now)
        receipt.assert_not_called();self.assertEqual(life.UNKNOWN,block.call_args.kwargs['error_code'])

    def test_claim_old_non_source_active_lease_and_receipt_first(self):
        now=datetime.now(timezone.utc)
        row={**self.row,'state':'running','started_at':now-timedelta(seconds=5),'deadline_at':now+timedelta(seconds=20),'lease_expires_at':now-timedelta(seconds=1),
             'binding_attempt_id':self.row['attempt_id'],'host_attempt_id':self.row['attempt_id'],'replay_policy':'safe'}
        for modified,should_claim in (({'frozen_target_json':{}},True),({'tool_name':'list_skills'},True),({'started_at':None,'state':'accepted'},True),({'lease_expires_at':now+timedelta(seconds=2)},False)):
            with patch.object(executor,'_load_job',return_value={**row,**modified}),patch.object(executor,'get_tool_receipt',return_value=None),patch.object(executor,'fetch_one',return_value={'invocation_id':'i'}),patch.object(executor,'_suspend_job_and_block_host') as block:
                result=executor.claim_agent_runtime_tool_job(object(),invocation_id='i',worker_id='w',now=now)
                self.assertEqual(should_claim,result is not None);block.assert_not_called()
        with patch.object(executor,'_load_job',return_value=row),patch.object(executor,'get_tool_receipt',return_value={'receipt_id':'existing'}),patch.object(executor,'fetch_one'),patch.object(executor,'_suspend_job_and_block_host') as block:
            self.assertIsNone(executor.claim_agent_runtime_tool_job(object(),invocation_id='i',worker_id='w',now=now));block.assert_not_called()


def load_tests(loader, tests, pattern):
    suite=unittest.TestSuite()
    for cls in (OriginalRegressionTests,ConsumptionTests):suite.addTests(loader.loadTestsFromTestCase(cls))
    return suite
