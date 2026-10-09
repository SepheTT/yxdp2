"""Q07: authoritative expired/discarded safe-read receipt, never late evidence."""
from tests.support import test_env  # noqa: F401
import copy
from datetime import datetime, timedelta, timezone
import json
import os, shutil, subprocess
from pathlib import Path
import unittest
from unittest.mock import patch
from backend.tests.unit import test_composable_tool_execution_failure as fixtures
from app.services import agent_controlled_excerpt_tool_service as qfo
from app.services import agent_default_tool_executor_service as executor
from app.services.agent_tool_result_projection_service import normalize_public_tool_result_control
from app.services.agent_runtime_contracts import canonical_sha256

class DeadlineCloseoutTests(unittest.TestCase):
    def setUp(self):
        f = fixtures.ComposableToolExecutionFailureTests(); f.setUp()
        self.inv = copy.deepcopy(f.invocation)
        self.policy = f.f.policy
        self.inv['args_json'] = {'action':'explain'}
        self.inv['frozen_target_json']['composable_parent_boundary_version'] = 'default-agent-composable-parent-boundary/v2'
        self.inv['frozen_target_json']['tool_specs'] = [{'name':'document_source_quote','replay_policy':'safe','max_effect':'read'}]
        self.inv['tool_name'] = 'document_source_quote'
        self.inv['replay_policy'] = 'safe'
        self.prior = copy.deepcopy(f.f.prior)

    def discard(self, error):
        captured = {}
        def write(conn, **kw):
            captured.update(kw)
            return {'result':kw['result'], 'status':kw['status']}
        with patch.object(qfo,'_prior_results',return_value=self.prior), patch.object(executor,'write_tool_receipt',side_effect=write), patch.object(executor,'fetch_one'):
            receipt = executor._discard_invalid_snapshot(object(),row=self.inv,invocation_id=str(self.inv['invocation_id']),
                error_code=error,execution_timing={'deadline_overrun_ms':136},completed_at=datetime.now(timezone.utc))
        return receipt, captured

    def test_q07_cancel_settlement_and_worker_late_return_both_close(self):
        for error in ('agent_tool_deadline_expired','agent_tool_deadline_expired_after_dispatch'):
            with self.subTest(error=error):
                receipt,captured = self.discard(error)
                result=json.loads(json.dumps(receipt['result']))
                self.assertEqual('failed',receipt['status'])
                self.assertFalse(captured['effect_committed'])
                self.assertFalse(captured['termination_eligible'])
                self.assertTrue(result['discarded_after_execution'])
                self.assertTrue(result['terminal'])
                self.assertEqual('terminate',normalize_public_tool_result_control(result)['control'])
                self.assertEqual('',result['output'])
                self.assertIn('超时',result['parent_unfinished_status'])
                self.assertIn('不表示',result['parent_unfinished_status'])
                self.assertEqual([],result['allowed_actions'])
                self.assertNotIn('units',result)
                self.assertNotIn('read_units',result['_host_state'])
                self.assertEqual(self.prior[-1]['_host_state']['reading_budget'],result['_host_state']['reading_budget'])
                self.assertEqual(canonical_sha256(result['_host_state']),result['_host_state_hash'])
                row={'invocation_id':self.inv['invocation_id'],'status':'failed','effect_committed':False,
                    'error_code':error,'evidence_refs':[],'artifact_refs':[],'result_json':result}
                self.assertTrue(qfo._is_failed_local_task(row,self.inv,self.policy))
                row['result_json']['units']=[{'text':'late unreviewed answer'}]
                self.assertFalse(qfo._is_failed_local_task(row,self.inv,self.policy))

    def test_other_failure_and_legacy_parent_remain_local(self):
        r,_=self.discard('agent_host_tool_snapshot_stale')
        self.assertFalse(r['result']['terminal'])
        self.inv['frozen_target_json'].pop('composable_parent_boundary_version')
        r,_=self.discard('agent_tool_deadline_expired')
        self.assertFalse(r['result']['terminal'])

class DeadlineFinalizerTests(unittest.TestCase):
    setUp = DeadlineCloseoutTests.setUp
    discard = DeadlineCloseoutTests.discard
    # Exercise the production finalizer with only durable storage/ACL fixtures.
    def test_finalizer_preserves_qualified_parts_and_reports_technical_failure(self):
        import hashlib
        from app.services import agent_default_finalizer_service as finalizer
        from app.services.agent_runtime_contracts import canonical_domain_hash
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        for has_qualified in (False, True):
            with self.subTest(has_qualified=has_qualified):
                failed, _ = self.discard('agent_tool_deadline_expired')
                rows=[{'tool_name':'document_source_quote','receipt_id':'failed-receipt',
                    'result_json':failed['result'],'invocation_id':'failed-invocation','status':'failed',
                    'error_code':'agent_tool_deadline_expired',
                    'effect_committed':False,'termination_eligible':False,'evidence_refs':[],'artifact_refs':[]}]
                if has_qualified:
                    rows.insert(0,{'tool_name':'document_source_quote','receipt_id':'reviewed-receipt',
                        'result_json':{'local_completion':True,'phase':'review','publication_result':{'publication':{
                            'status':'published','body_markdown':'已通过独立复核的部分结果。','publication_hash':'reviewed-hash',
                            'mode':'controlled_limited_source_explanation','review':{'answer_support':'direct'},
                            'sources':[{'source_ref':'verified-source'}]}}},
                        'invocation_id':'reviewed-invocation','status':'succeeded','effect_committed':True,
                        'evidence_refs':['verified-source'],'artifact_refs':[]})
                contract=self.inv['frozen_target_json']['composable_qfo_contract']
                contract=copy.deepcopy(contract)
                contract['document_context']['delivery_requirement']={'schema_version':'composable-delivery-requirement/v1'}
                host={'attempt_id':self.inv['attempt_id'],'runtime_profile':'default_agent_v1','run_state':'active',
                    'session_state':'active','state':'active','chat_session_id':self.inv['resource_id'],
                    'frozen_target_json':{'composable_qfo_contract':contract,'composable_qfo_contract_hash':canonical_sha256(contract)}}
                body={'schema_version':'agent-runtime.v1','request_id':'q07-finalize','request_hash':'',
                    'attempt_id':self.inv['attempt_id'],'candidate_text':'','candidate_text_hash':hashlib.sha256(b'').hexdigest(),
                    'tool_receipt_refs':[r['receipt_id'] for r in rows],'model_receipt_refs':['generator-1']}
                body['request_hash']=canonical_domain_hash('assistant_finalization_request_hash',body)
                def fetch(conn,sql,params=()):
                    if 'SELECT host.*' in sql:return host
                    if 'INSERT INTO assistant_finalization_receipts' in sql:
                        names=['receipt_id','request_id','request_hash','run_id','attempt_id','finalization_kind',
                            'final_text','final_text_hash','artifact_projection_json','evidence_refs','tool_receipt_refs','model_receipt_refs','created_at']
                        result=dict(zip(names,params))
                        for key in names[8:12]:result[key]=json.loads(result[key])
                        return result
                    return None
                from contextlib import ExitStack
                with ExitStack() as stack:
                    stack.enter_context(patch.object(finalizer,'fetch_one',side_effect=fetch))
                    stack.enter_context(patch.object(finalizer,'_tool_rows',return_value=rows))
                    stack.enter_context(patch.object(finalizer,'_model_refs',return_value=(['generator-1'],True)))
                    stack.enter_context(patch.object(finalizer,'_host_registry',return_value=(HostReceiptRegistry(request_id='q07',scope='system_kb',run_id=self.inv['run_id']),[])))
                    stack.enter_context(patch.object(finalizer,'_artifact_projection',return_value={}))
                    stack.enter_context(patch.object(finalizer,'capability_status_for_finalization',return_value=None))
                    # Source identity enforcement is a separate tested owner; no late evidence fixture is supplied.
                    validate=stack.enter_context(patch('app.services.document_source_quote_publication_service.validate_controlled_excerpt_result_for_commit',side_effect=lambda result,**kw:result))
                    revalidate=stack.enter_context(patch('app.services.document_source_quote_publication_service.revalidate_controlled_excerpt_sources_for_commit',side_effect=lambda conn,result,**kw:result))
                    stack.enter_context(patch('app.services.agent_composable_delivery_service.bound_delivery_verdict',return_value=('required','incomplete')))
                    result=finalizer.finalize_default_agent_assistant(object(),run_id=self.inv['run_id'],body=body,allow_default_agent=True)
                self.assertEqual(len(rows),validate.call_count)
                self.assertEqual(len(rows),revalidate.call_count)
                self.assertIn('超时',result['final_text'])
                self.assertNotIn('原文检索未完成',result['final_text'])
                self.assertEqual('partial' if has_qualified else 'execution_failed',result['artifact_projection_json']['composable_response_parts']['answer_outcome'])
                self.assertEqual(['verified-source'] if has_qualified else [],result['evidence_refs'])
                if has_qualified:self.assertIn('已通过独立复核的部分结果。',result['final_text'])

class DeadlineNodeAcceptanceTests(unittest.TestCase):
    def test_compiled_host_closeout_without_model_retry(self):
        node=os.environ.get('AGENT_RUNTIME_TEST_NODE_BIN') or shutil.which('node')
        self.assertTrue(node, 'Node is required; no skipped acceptance')
        root=Path(__file__).resolve().parents[3]
        r=subprocess.run([node,'--test','dist/test/deep-retrieval-deadline-closeout.test.js'],
            cwd=root/'agent-runtime',env=os.environ.copy(),text=True,capture_output=True,timeout=60)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertRegex(r.stdout,r'(?m)^(#|ℹ) fail 0$')
        self.assertRegex(r.stdout,r'(?m)^(#|ℹ) skipped 0$')

if __name__=='__main__':unittest.main()
