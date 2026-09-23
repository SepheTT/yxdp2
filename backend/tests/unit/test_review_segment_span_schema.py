"""Schema eligibility is not entailment: keep all diagnostic sources visible."""
import copy
import json
import unittest
from jsonschema import Draft202012Validator
from app.services import document_source_json_review_service as wire
from app.services import document_source_limited_explanation_service as review
from backend.tests.unit import test_composable_delivery_boundary as fixtures
from app.services.agent_runtime_contracts import canonical_sha256
from types import SimpleNamespace

class SegmentSpanSchemaTests(unittest.TestCase):
    def fixture(self, two=False):
        f=fixtures.DeliveryStateTransitions().fixture()
        f.contract['document_context']['delivery_requirement']['bounded_status_policy']='host-owned-notice/v2'
        f.invocation['frozen_target_json']['composable_qfo_contract_hash']=canonical_sha256(f.contract)
        state=f.prior[0]['_host_state']
        state['read_units'].append(f.second)
        f.prior[0]['_host_state_hash']=canonical_sha256(state)
        segments=[{'text':'资料中的完整事实。','evidence_refs':['unit:first']}]
        if two:segments.append({'text':'另一个独立事实。','evidence_refs':['unit:second']})
        out=f.step({'action':'explain','explanation_segments':segments},extra_patches={'get_settings':SimpleNamespace(document_source_quote_experiment_enabled=True,default_agent_json_review_enabled=True)})
        from backend.tests.unit.test_chat_review_recovery import bind_dispatch
        bind_dispatch(f,out['reviewer_context'])
        self.execution_fixture=f
        return out['reviewer_context']

    def response(self, ctx, spans, verdict='supported'):
        return {'action':'review','answer_support':'direct','applicability_boundary':'within_source_scope',
                'segment_checks':[{'verdict':verdict,'support_basis':'source_text','source_span_ids':spans}]}

    def test_supported_enum_matches_frozen_segment_not_entire_workset(self):
        ctx=self.fixture(); _, mapping=wire.source_positions(ctx)
        refs=ctx['candidate']['segments'][0]['evidence_unit_refs']
        allowed=[k for k,v in mapping.items() if v['unit_ref'] in refs]
        outside=[k for k,v in mapping.items() if v['unit_ref'] not in refs]
        self.assertTrue(outside,'fixture needs a distinct diagnostic unit')
        validator=Draft202012Validator(ctx['json_review']['response_schema'])
        self.assertTrue(validator.is_valid(self.response(ctx,allowed[:1])))
        self.assertFalse(validator.is_valid(self.response(ctx,outside[:1])))
        for verdict in ('unsupported','unknown','conflict'):
            self.assertTrue(validator.is_valid(self.response(ctx,[],verdict)))
            self.assertTrue(validator.is_valid(self.response(ctx,outside[:1],verdict)))

    def test_context_preserved_and_bad_span_identity_binding_rejected(self):
        ctx=self.fixture();view=ctx['json_review']['source_view'];self.assertEqual(len(view['units']),len(ctx['evidence']['units']))
        for full, public in zip(ctx['evidence']['units'],view['units']):
            self.assertEqual(full['text'],''.join(x['text'] for x in public['text_spans']))
        action=self.response(ctx,['u1s1']);good={'action':'review','review_json':json.dumps(action)}
        wire.bind_json_review(ctx,good,dispatched_review_context_hash=ctx['review_context_hash'])
        for change in ('span','segment','context_hash','text','version'):
            bad=copy.deepcopy(ctx);a=copy.deepcopy(action);dispatch=ctx['review_context_hash']
            if change=='span':a['segment_checks'][0]['source_span_ids']=['missing']
            if change=='segment':a['segment_checks'][0]['segment_id']='segment-2'
            if change=='context_hash':dispatch='sha256:'+'0'*64
            if change=='text':bad['candidate']['segments'][0]['text']+='changed'
            if change=='version':bad['json_review']['schema_version']='unknown-version'
            with self.subTest(change=change),self.assertRaises(ValueError):
                wire.bind_json_review(bad,{'action':'review','review_json':json.dumps(a)},dispatched_review_context_hash=dispatch)

    def test_old_frozen_v3_stays_valid_without_silent_schema_rewrite(self):
        ctx=self.fixture();ctx['json_review']=wire._contract(ctx)
        ctx['review_context_hash']=review._object_hash({k:v for k,v in ctx.items() if k!='review_context_hash'})
        before=copy.deepcopy(ctx)
        wire.bind_json_review(ctx,{'action':'review','review_json':json.dumps(self.response(ctx,['u1s1']))},dispatched_review_context_hash=ctx['review_context_hash'])
        self.assertEqual(before,ctx)

    def test_position_specific_refs_and_negative_decision_binding(self):
        ctx=self.fixture(two=True)
        action=self.response(ctx,['u1s1'])
        action['segment_checks'].append({'verdict':'supported','support_basis':'source_text','source_span_ids':['u2s1']})
        val=Draft202012Validator(ctx['json_review']['response_schema'])
        self.assertTrue(val.is_valid(action))
        action['segment_checks'].reverse()
        self.assertFalse(val.is_valid(action))
        for row in action['segment_checks']:row['verdict']='unknown'
        action['answer_support']='unknown'
        bound=wire.bind_json_review(ctx,{'action':'review','review_json':json.dumps(action)},dispatched_review_context_hash=ctx['review_context_hash'])
        checked=review.validate_isolated_review_response(ctx,{k:v for k,v in bound.items() if k!='action'})
        self.assertFalse(review.review_allows_publication(checked))

    def test_outside_support_is_rejected_by_host_without_losing_native_revision(self):
        ctx=self.fixture()
        action=self.response(ctx,['u2s1'])
        self.assertFalse(Draft202012Validator(ctx['json_review']['response_schema']).is_valid(action))
        raw=json.dumps(action)
        bound=wire.bind_json_review(ctx,{'action':'review','review_json':raw},dispatched_review_context_hash=ctx['review_context_hash'])
        with self.assertRaises(review.ReviewUnboundSegmentRefsError):
            review.validate_isolated_review_response(ctx,{k:v for k,v in bound.items() if k!='action'})
        result=self.execution_fixture.step({'action':'review','review_json':raw})
        self.assertEqual('candidate_rejected_revision_available',result['status'])
        self.assertEqual('supported_refs_not_bound_to_segment',result['revision_guidance']['review_protocol_error']['kind'])
        self.assertNotIn('publication_result',result)
        self.assertEqual(['unit:first'],result['rejected_candidate']['cited_unit_refs'])
