"""Contract-derived capacity: a legal final revision must fit without extra attempts."""
import copy
import unittest
from unittest.mock import patch
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import document_source_limited_explanation_service as explanation
from app.services.agent_controlled_excerpt_contract_service import controlled_contract_policy


class CandidateCapacityTests(unittest.TestCase):
    def fixture(self):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        return DeliveryStateTransitions().fixture()

    def test_costs_match_actual_built_execution_for_all_composable_contracts(self):
        from app.services.agent_controlled_excerpt_contract_service import (
            COMPOSABLE_COMPLETION_LOOP_CONTRACT_VERSION, COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION,
            COMPOSABLE_REFERENCE_CONTRACT_VERSION, COMPOSABLE_REVIEW_RETURN_CONTRACT_VERSION,
            COMPOSABLE_MODEL_VIEW_CONTRACT_VERSION, COMPOSABLE_ANSWER_SUPPORT_CONTRACT_VERSION,
            COMPOSABLE_JOINED_READING_CONTRACT_VERSION, COMPOSABLE_REVIEW_DECISIONS_CONTRACT_VERSION,
            COMPOSABLE_REVIEW_RECOVERY_CONTRACT_VERSION, COMPOSABLE_DELIVERY_CONTRACT_VERSION)
        f=self.fixture()
        candidate=explanation.build_explanation_candidate(question='说明原文',
            segments=[{'text':f.first['text'],'evidence_refs':['unit:first']}],read_units=[f.first])
        for version in (COMPOSABLE_COMPLETION_LOOP_CONTRACT_VERSION,COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION,
                       COMPOSABLE_REFERENCE_CONTRACT_VERSION,COMPOSABLE_REVIEW_RETURN_CONTRACT_VERSION,
                       COMPOSABLE_MODEL_VIEW_CONTRACT_VERSION,COMPOSABLE_ANSWER_SUPPORT_CONTRACT_VERSION,
                       COMPOSABLE_JOINED_READING_CONTRACT_VERSION,COMPOSABLE_REVIEW_DECISIONS_CONTRACT_VERSION,
                       COMPOSABLE_REVIEW_RECOVERY_CONTRACT_VERSION,COMPOSABLE_DELIVERY_CONTRACT_VERSION):
            with self.subTest(version=version):
                policy=controlled_contract_policy(version)
                context=explanation.build_isolated_review_context(context=f.base.context,question='说明原文',candidate=candidate,
                    read_units=[f.first],revision_index=0,include_read_workset=True,tool_contract_version=policy['tool_contract_version'])
                attempts=context['review_execution']['max_attempts']
                costs=tool._completion_action_costs({'delivery_mode':'explanation'},policy)
                self.assertEqual(attempts+1,costs['revise'][1])
                self.assertEqual(attempts,costs['review'][1])
                if attempts==2:
                    recovering={'pending_review_context':context,'pending_review_start_parent_round':7,'parent_model_round':8}
                    self.assertEqual(1,tool._completion_action_costs(recovering,policy)['review'][1])

    def test_last_two_local_calls_revise_and_review_entire_candidate(self):
        from backend.tests.unit.test_chat_review_recovery import bind_dispatch
        f=self.fixture()
        draft=f.step({'action':'explain','explanation_segments':[
            {'text':'原文所支持的说明。','evidence_refs':['unit:first']},
            {'text':'该患者确定适用。','evidence_refs':['unit:first']}]})
        bind_dispatch(f,draft['reviewer_context'])
        rejected=f.step({'action':'review','answer_support':'partial','segment_verdicts':['supported','unsupported'],
            'segment_support_bases':['source_text','source_text'],'applicability_boundary':'within_source_scope'},round_number=14)
        self.assertIn('revise',rejected['allowed_actions']);self.assertNotIn('publication_result',rejected)
        revised=f.step({'action':'revise','base_candidate_hash':draft['candidate']['candidate_hash'],
            'explanation_segments':[{'text':f.first['text'],'evidence_refs':['unit:first']}]},round_number=15)
        self.assertEqual(1,revised['completion_loop']['budget']['remaining_local_models'])
        self.assertEqual(['review','stop'],revised['allowed_actions'])
        self.assertNotEqual(draft['candidate']['candidate_hash'],revised['candidate']['candidate_hash'])
        self.assertEqual(revised['candidate'],revised['reviewer_context']['candidate'])
        bind_dispatch(f,revised['reviewer_context'])
        published=f.step({'action':'review','answer_support':'direct','segment_verdicts':['supported'],
            'segment_support_bases':['source_text'],'applicability_boundary':'within_source_scope'},round_number=16)
        self.assertEqual('published',published['publication_result']['publication']['status'])
        self.assertNotIn('该患者确定适用',published['publication_result']['publication']['body_markdown'])

    def test_excerpt_chain_does_not_reserve_explanation_review(self):
        f=self.fixture();state={'delivery_mode':'excerpt'}
        costs=tool._completion_action_costs(state,f.policy)
        self.assertEqual((2,2,1),costs['query']);self.assertEqual((3,3,2),costs['find'])
        self.assertEqual((2,2,1),costs['read'])

    def test_native_boundary_reserve_is_parent_only_and_no_round_reset(self):
        from app.services.agent_composable_parent_boundary_service import VERSION
        f=self.fixture();f.invocation['frozen_target_json']['composable_parent_boundary_version']=VERSION
        self.assertEqual(1,tool._parent_finish_reserve(f.invocation))
        state=copy.deepcopy(f.prior[0]['_host_state']);state.update(parent_model_round=14,parent_finish_model_reserve=1)
        budget=tool._completion_loop_budget(state,f.policy)
        self.assertEqual(2,budget['remaining_local_models']);self.assertEqual(34,budget['remaining_parent_models'])
        self.assertEqual(1,budget['parent_finish_model_reserve'])
        # A failed parameter response still occupies round 15 without a tool effect.
        self.assertEqual(1,tool._completion_loop_budget(state,f.policy,current_round=15)['remaining_local_models'])
        actions=tool._allowed_actions_for_state('read',{**state,'parent_model_round':15},f.policy)
        self.assertNotIn('explain',actions);self.assertNotIn('query',actions)
