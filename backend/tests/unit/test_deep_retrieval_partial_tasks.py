"""Q11 persisted receipt/message/task shape, through the actual completion verifier."""
import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import agent_completion_service as completion


class PartialTasksTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads((Path(__file__).parents[1] / 'fixtures' /
                                   'deep_retrieval_partial_tasks.json').read_text())
        self.finalizer = self.fixture['finalizers'][0]
        self.tools = self.fixture['tools']
        self.tasks = self.fixture['task_state']
        self.message = {'role': 'assistant', 'stopReason': 'stop',
                        'content': [{'type': 'text', 'text': self.finalizer['final_text']}]}

    def verify(self):
        f = self.finalizer
        body = {'run_id': self.fixture['run_id'], 'verification_id': 'q11-verify',
                'request_hash': 'a' * 64, 'tool_receipt_refs': f['tool_receipt_refs'],
                'model_receipt_refs': f['model_receipt_refs'],
                'business_refs': [f"assistant_finalization:{f['receipt_id']}", 'entry:q11-final']}
        def one(conn, query, params=()):
            if 'SELECT host.*' in query:
                return {**self.fixture['host'], 'runtime_profile': 'default_agent_v1',
                        'resource_kind': 'chat_session', 'state': 'finalizing',
                        'run_state': 'active', 'session_state': 'active'}
            if '.agent_entries' in query: return {'message': self.message}
            if '.agent_registers' in query: return copy.deepcopy(self.tasks)
            if 'INSERT INTO completion_receipts' in query:
                return dict(zip(['completion_receipt_id','verification_id','request_hash',
                                 'run_id','qualified','tool_receipt_refs','model_receipt_refs',
                                 'business_refs','validation_refs','failure_codes','created_at'], params),
                            completion_kind='default_agent_turn_v1')
            if 'UPDATE agent_host_runs' in query: return {'runtime_run_id': body['run_id']}
            return None
        def all_rows(conn, query, params=()):
            return [f] if 'assistant_finalization_receipts' in query else self.tools
        with patch.object(completion, 'get_settings', return_value=SimpleNamespace(agent_runtime_pg_schema='agent_runtime')), \
             patch.object(completion, 'fetch_one', side_effect=one), \
             patch.object(completion, 'fetch_all', side_effect=all_rows), \
             patch.object(completion, '_payload', side_effect=lambda row: {
                 **row, **{key: json.loads(row[key]) for key in
                 ['validation_refs','failure_codes','tool_receipt_refs','model_receipt_refs','business_refs']}}):
            return completion._verify_default_agent_completion(
                object(), body=body, now=datetime.now(timezone.utc), allow_default_agent=True)

    def test_q11_partial_with_and_without_task_list(self):
        original = copy.deepcopy(self.tasks)
        for tasks in [original, None]:
            with self.subTest(tasks=tasks is not None):
                self.tasks = tasks
                receipt = self.verify()
                self.assertTrue(receipt['qualified'], receipt['failure_codes'])
                if tasks is not None:
                    self.assertTrue(any(ref.startswith('host_source_finalization:') for ref in receipt['validation_refs']))
                self.assertEqual(tasks, self.tasks)
        self.assertEqual('in_progress', original['value']['tasks'][0]['status'])

    def test_ordinary_completion_and_partial_label_alone_keep_task_gate(self):
        for kind, ordinary in [('generic_citation_audit', None),
                               ('default_agent_composable_evidence_v2', {'text': '模型自报完成'})]:
            with self.subTest(kind=kind):
                self.finalizer['finalization_kind'] = kind
                self.finalizer['artifact_projection_json']['composable_response_parts']['ordinary'] = ordinary
                self.assertIn('completion_default_tasks_open', self.verify()['failure_codes'])

    def test_missing_disclosure_and_untrusted_terminal_do_not_exempt(self):
        base_tools = copy.deepcopy(self.tools)
        base_finalizer = copy.deepcopy(self.finalizer)
        for change in ['notice', 'not_terminal', 'failed', 'effect', 'eligible', 'reason', 'wrong_tool', 'not_last']:
            with self.subTest(change=change):
                self.tools = copy.deepcopy(base_tools)
                self.finalizer = copy.deepcopy(base_finalizer)
                row = self.tools[-1]
                if change == 'notice':
                    text = self.finalizer['final_text'].replace(row['result_json']['parent_unfinished_status'], '')
                    self.finalizer['final_text'] = text
                    self.finalizer['final_text_hash'] = hashlib.sha256(text.encode()).hexdigest()
                    self.message['content'][0]['text'] = text
                elif change == 'not_terminal': row['result_json']['terminal'] = False
                elif change == 'failed': row['status'] = 'failed'
                elif change == 'effect': row['effect_committed'] = False
                elif change == 'eligible': row['termination_eligible'] = False
                elif change == 'reason': row['result_json']['terminal_reason'] = 'ordinary_stop'
                elif change == 'wrong_tool': row['tool_name'] = 'web_search'
                elif change == 'not_last': self.tools.append({**row, 'receipt_id': None})
                self.assertIn('completion_default_tasks_open', self.verify()['failure_codes'])

    def test_existing_source_failure_and_no_excerpt_closeouts_preserve_open_tasks(self):
        from app.services.agent_default_finalizer_service import render_composable_response_text
        for outcome in ['execution_failed', 'insufficient_evidence']:
            with self.subTest(outcome=outcome):
                projection = self.finalizer['artifact_projection_json']
                projection['composable_evidence_publications'] = []
                parts = projection['composable_response_parts']
                parts.update(answer_outcome=outcome, publication_hashes=[],
                             failed_local_qfo_count=1 if outcome == 'execution_failed' else 0)
                self.finalizer['finalization_kind'] = 'default_agent_composable_evidence_unavailable_v2'
                text = render_composable_response_text(ordinary_text='', publications=[],
                                                       failed_local_qfo_count=parts['failed_local_qfo_count'])
                self.finalizer['final_text'] = text
                self.finalizer['final_text_hash'] = hashlib.sha256(text.encode()).hexdigest()
                self.message['content'][0]['text'] = text
                self.tools[-1]['result_json'].update(status='no_qualified_excerpt',
                    terminal_reason='default_agent_composable_evidence_unavailable_v1')
                receipt = self.verify()
                self.assertTrue(receipt['qualified'], receipt['failure_codes'])
                self.assertEqual('in_progress', self.tasks['value']['tasks'][0]['status'])

    def test_parent_budget_capacity_and_uncertainty_share_host_disclosure_gate(self):
        from app.services.agent_composable_parent_boundary_service import UNFINISHED
        row = self.tools[-1]
        original_notice = row['result_json']['parent_unfinished_status']
        text = self.finalizer['final_text'].replace(original_notice, UNFINISHED)
        self.finalizer['final_text'] = text
        self.finalizer['final_text_hash'] = hashlib.sha256(text.encode()).hexdigest()
        self.message['content'][0]['text'] = text
        row['result_json']['parent_unfinished_status'] = UNFINISHED
        for reason in ['parent_capacity_reserved', 'dependency_not_delivered', 'input_budget_exhausted', None]:
            with self.subTest(reason=reason):
                row['result_json']['parent_decision']['host_limit_reason'] = reason
                self.assertTrue(self.verify()['qualified'])

    def test_parent_deliver_without_unfinished_notice_is_host_closeout(self):
        # Second real Q11 shape: completion_review deliver terminates the turn
        # with partial (or full) support; no refusal notice is appended.
        base_tools = copy.deepcopy(self.tools)
        base_finalizer = copy.deepcopy(self.finalizer)
        for outcome in ['partial', 'success']:
            with self.subTest(outcome=outcome):
                self.tools = copy.deepcopy(base_tools)
                self.finalizer = copy.deepcopy(base_finalizer)
                row = self.tools[-1]
                notice = row['result_json'].pop('parent_unfinished_status')
                text = self.finalizer['final_text']
                self.assertTrue(text.endswith('\n\n' + notice))
                text = text[:-len('\n\n' + notice)]
                self.finalizer['final_text'] = text
                self.finalizer['final_text_hash'] = hashlib.sha256(text.encode()).hexdigest()
                self.message['content'][0]['text'] = text
                self.finalizer['artifact_projection_json']['composable_response_parts']['answer_outcome'] = outcome
                receipt = self.verify()
                self.assertTrue(receipt['qualified'], receipt['failure_codes'])
                self.assertTrue(any(ref.startswith('host_source_finalization:') for ref in receipt['validation_refs']))
                self.assertEqual('in_progress', self.tasks['value']['tasks'][0]['status'])

    def _deadline_shape(self, *, discarded=True):
        from app.services.agent_controlled_excerpt_tool_service import COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON
        from app.services.agent_default_finalizer_service import render_composable_response_text
        row = self.tools[-1]
        projection = self.finalizer['artifact_projection_json']
        pubs = projection['composable_evidence_publications']
        visible = copy.deepcopy(pubs)
        pubs.append(dict(copy.deepcopy(pubs[-1]), publication_hash='sha256:' + 'd' * 64))
        notice = ('本次资料工具超时，查证与复核未能完成；已通过复核的结果（如有）已保留，'
                  '其余内容尚未核实。这不表示资料中没有相关依据。')
        row.update(status='failed', error_code='agent_tool_deadline_expired',
                   effect_committed=False, termination_eligible=False)
        row['result_json'].update(terminal=True, control='terminate', output='',
            terminal_reason=COMPOSABLE_EVIDENCE_RESULT_TERMINAL_REASON,
            discarded_after_execution=discarded, local_completion=True, parent_unfinished_status=notice,
            publication_result={'publication': {'publication_hash': 'sha256:' + 'd' * 64}})
        text = '\n\n'.join(x for x in (render_composable_response_text(ordinary_text='', publications=visible), notice) if x)
        self.finalizer['final_text'] = text
        self.finalizer['final_text_hash'] = hashlib.sha256(text.encode()).hexdigest()
        self.message['content'][0]['text'] = text

    def test_deadline_closeout_with_open_tasks_is_host_closeout(self):
        # #859 deadline closeout ends the turn before the model can update tasks.
        self._deadline_shape()
        receipt = self.verify()
        self.assertTrue(receipt['qualified'], receipt['failure_codes'])
        self.assertTrue(any(ref.startswith('host_source_finalization:') for ref in receipt['validation_refs']))
        self.assertEqual('in_progress', self.tasks['value']['tasks'][0]['status'])

    def test_failed_tool_not_in_deadline_closeout_shape_keeps_task_gate(self):
        self._deadline_shape(discarded=False)
        self.assertIn('completion_default_tasks_open', self.verify()['failure_codes'])

    def test_clarification_closeout_with_open_tasks_is_host_closeout(self):
        # Q12 shape: the Host asks which source to use and terminates the turn
        # right after the model created/updated its task list.
        row = self.tools[-1]
        notice = row['result_json'].pop('parent_unfinished_status')
        text = self.finalizer['final_text']
        text = text[:-len('\n\n' + notice)]
        self.finalizer['final_text'] = text
        self.finalizer['final_text_hash'] = hashlib.sha256(text.encode()).hexdigest()
        self.message['content'][0]['text'] = text
        self.finalizer['artifact_projection_json']['composable_response_parts']['answer_outcome'] = 'needs_clarification'
        receipt = self.verify()
        self.assertTrue(receipt['qualified'], receipt['failure_codes'])
        self.assertEqual('in_progress', self.tasks['value']['tasks'][0]['status'])

    def test_malformed_task_state_is_not_a_host_closeout(self):
        for tasks in [None, {}, [None], [{'status': 'unknown'}]]:
            with self.subTest(tasks=tasks):
                self.tasks = {'value': {'tasks': tasks}}
                self.assertIn('completion_default_tasks_open', self.verify()['failure_codes'])

    def test_message_or_finalization_hash_failure_still_blocks(self):
        self.finalizer['final_text_hash'] = '0' * 64
        self.assertIn('completion_default_finalization_hash_mismatch', self.verify()['failure_codes'])


if __name__ == '__main__':
    unittest.main()
