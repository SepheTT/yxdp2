"""R1/R2 regressions: real parent and tool handlers, synthetic storage/provider boundaries."""
import copy
import unittest
from unittest.mock import patch
from app.services import agent_composable_parent_boundary_service as parent
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
from app.services.agent_runtime_contracts import canonical_sha256
from backend.tests.unit import test_composable_delivery_boundary as fixtures

class ParentEvidenceScopeTests(unittest.TestCase):
    request = '根据甲资料回答，随后用已读资料解释乙问题。'
    quote = '用已读资料解释乙问题'

    def fixture(self, request=None, quote=None):
        f=fixtures.DeliveryStateTransitions().fixture(); request=request or self.request; quote=quote or self.quote
        f.invocation.update(tool_name='document_source_quote',host_current_round=1)
        f.invocation['frozen_target_json'].update(execution_request=request,
            composable_parent_boundary_version=parent.CURRENT_VERSION,
            composable_parent_runtime_contract={'max_model_attempts':48})
        local=copy.deepcopy(f.prior[-1]);local.update(local_completion=True,phase='query')
        local['_host_state'].update(request_scope=[0,8],local_task_start_index=0)
        local['_host_state_hash']=canonical_sha256(local['_host_state'])
        rows=[]
        for p in [patch.object(parent,'_rows',side_effect=lambda *a:rows),patch.object(parent,'fetch_all',return_value=[]),
                  patch.object(tool,'_completion_preflight_secret',return_value=b'offline-scope-test'),
                  patch('app.core.database.fetch_one',return_value={'logical_call_id':'logical','source_kind':'agent_runtime_run','source_id':f.invocation['run_id'],'error_kind':None})]:
            p.start();self.addCleanup(p.stop)
        local=parent.attach(object(),f.invocation,local)
        def row(result,identity):return {'invocation_id':identity,'tool_name':'document_source_quote','status':'succeeded','effect_committed':True,'result_json':result}
        rows.append(row(local,f.invocation['invocation_id']))
        f.prior=[local]
        inv=copy.deepcopy(f.invocation);inv.update(invocation_id='decision',host_current_round=2)
        b=local['parent_boundary'];v=inv['host_context'];v.update(schema_version='agent-terminal-input-budget/v4',dispatched_parent_boundary_hash=canonical_sha256(b),dispatched_parent_completion_token=b['completion_token'],dispatched_model_audit_call_id='audit',dispatched_model_logical_call_id='logical');v['context_hash']=canonical_sha256({k:x for k,x in v.items() if k!='context_hash'})
        args={'action':'completion_review','boundary_decision':'continue','continuation':{'kind':'evidence','request_quote':quote,'required_result_refs':[]}}
        f.parent_decision_invocation=copy.deepcopy(inv)
        decision=parent.execute(object(),inv,args);rows.append(row(decision,'decision'))
        f.invocation.update(invocation_id='next',host_current_round=3)
        action={'action':'explain','request_part':quote,'explanation_segments':[{'text':'资料中的完整事实。','evidence_refs':['unit:first']}]}
        f.invocation['args_json']=action
        return f,rows,action

    def test_approved_fragment_enters_candidate_without_query(self):
        f,rows,action=self.fixture()
        parent.enforce(object(),f.invocation)
        result=f.step(action,round_number=3)
        self.assertIn('reviewer_context',result,result)
        self.assertEqual([10,20],result['_host_state']['request_scope'])
        self.assertEqual(1,result['_host_state']['tool_action_count'])
        self.assertEqual(2,result['_host_state']['local_start_parent_round'])
        self.assertEqual(3,result['_host_state']['parent_model_round'])

    def test_complete_clause_still_enters_candidate(self):
        f,rows,action=self.fixture('根据甲资料回答；用已读资料解释乙问题。')
        parent.enforce(object(),f.invocation)
        self.assertIn('reviewer_context',f.step(action,round_number=3))

    def test_unapproved_fragment_and_forged_marker_do_not_grant_scope(self):
        f,rows,action=self.fixture()
        rows.pop()  # no persisted parent decision
        f.invocation['_host_boundary_new_request']=self.quote
        result=f.step(action,round_number=3)
        self.assertNotIn('reviewer_context',result)
        self.assertEqual(0,result['_host_state']['local_start_parent_round'])

    def test_persisted_decision_rechecks_identity_request_and_round(self):
        f,rows,action=self.fixture()
        for field,value in [('run_id','wrong'),('attempt_id','wrong'),('resource_id','wrong'),('subject_user_id','wrong'),('host_current_round',4)]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                parent.enforce(object(),{**f.invocation,field:value})
        inv=copy.deepcopy(f.invocation);inv['frozen_target_json']['execution_request']+='修改'
        with self.assertRaises(ValueError):parent.enforce(object(),inv)
        old=copy.deepcopy(rows[0]);rows[0]['result_json']['parent_boundary']['completion_token']='wrong'
        with self.assertRaises(ValueError):parent.enforce(object(),f.invocation)
        rows[0]=old

    def test_repeated_quote_is_not_resolved_with_first_index(self):
        with self.assertRaisesRegex(ValueError,'request_binding_invalid'):
            self.fixture(self.request+'再'+self.quote+'。')

    def test_closed_goal_substring_cannot_refresh_budget(self):
        f,rows,_=self.fixture(quote='甲资料回答')
        decision=rows[-1]['result_json']
        self.assertTrue(decision['terminal'])
        self.assertEqual([],decision['allowed_actions'])
        self.assertEqual('uncertain',decision['parent_decision']['decision'])
        self.assertEqual('closed_goal_replay',decision['parent_decision']['host_limit_reason'])
        with self.assertRaisesRegex(ValueError,'already_terminal'):
            parent.enforce(object(),f.invocation)
        with self.assertRaisesRegex(ValueError,'closed_goal_replay'):
            parent._evidence_request_span(rows[0]['result_json']['parent_boundary'],'甲资料回答')

    def test_modified_original_request_rejected_at_parent_execute(self):
        f,rows,action=self.fixture()
        decision_row=rows.pop()
        inv=copy.deepcopy(f.parent_decision_invocation)
        inv['frozen_target_json']['execution_request']+='修改'
        with self.assertRaisesRegex(ValueError,'binding_invalid'):
            parent.execute(object(),inv,{'action':'completion_review','boundary_decision':'continue',
                'continuation':decision_row['result_json']['parent_decision']['continuation']})


class ExactTitleScopeTests(unittest.TestCase):
    old='抗血小板药物消化道损伤的预防和治疗中国专家共识'
    new=old+'(2012更新版)'
    def docs(self):return [{'source_document_id':'old','document_title':self.old+'.pdf'},{'source_document_id':'2012','document_title':self.new+'.pdf'}]
    def test_explicit_update_does_not_select_title_prefix(self):
        result=freeze_delivery_requirement('根据《'+self.new+'》，说明推荐意见。',self.docs())
        self.assertEqual(['2012'],result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])

    def test_old_exact_and_explicit_pair(self):
        self.assertEqual(['old'],freeze_delivery_requirement('根据《'+self.old+'》回答',self.docs())['target_document_ids'])
        self.assertEqual(['old','2012'],freeze_delivery_requirement('比较《'+self.old+'》与《'+self.new+'》',self.docs())['target_document_ids'])

    def test_duplicates_and_unknown_do_not_select_unique_identity(self):
        docs=self.docs()+[{'source_document_id':'duplicate','document_title':self.new+'.pdf'}]
        for quoted in [True,False]:
            title='《'+self.new+'》' if quoted else self.new
            self.assertTrue(freeze_delivery_requirement('根据'+title+'回答',docs)['needs_clarification'])
        result=freeze_delivery_requirement('根据《未授权指南》回答',docs)
        self.assertEqual([],result['target_document_ids']);self.assertTrue(result['needs_clarification'])
        result=freeze_delivery_requirement('根据未授权指南回答',docs)
        self.assertEqual([],result['target_document_ids']);self.assertFalse(result['needs_clarification'])

    def test_unquoted_names_use_maximal_occurrences_and_keep_separate_mentions(self):
        for name,expected in [(self.new,['2012']),(self.old,['old']),(self.old+'与'+self.new,['old','2012'])]:
            result=freeze_delivery_requirement('根据'+name+'说明',self.docs())
            self.assertEqual(expected,result['target_document_ids']);self.assertFalse(result['needs_clarification'])

    def test_reference_history_and_topic_change_remain_bounded(self):
        history=[{'role':'user','content':'根据《'+self.new+'》说明'}]
        result=freeze_delivery_requirement('根据该共识继续解释',self.docs(),history)
        self.assertEqual(['2012'],result['target_document_ids']);self.assertFalse(result['needs_clarification'])
        self.assertTrue(freeze_delivery_requirement('根据该共识继续解释',self.docs())['needs_clarification'])
        history.append({'role':'user','content':'写一个会议通知'})
        self.assertTrue(freeze_delivery_requirement('该共识怎么说',self.docs(),history)['needs_clarification'])

    def test_mixed_quoted_names_and_unknown_unquoted_version(self):
        result=freeze_delivery_requirement('比较《'+self.old+'》与'+self.new,self.docs())
        self.assertEqual(['old','2012'],result['target_document_ids'])
        result=freeze_delivery_requirement('根据'+self.old+'(未授权更新版)回答',self.docs())
        self.assertEqual([],result['target_document_ids']);self.assertTrue(result['needs_clarification'])
