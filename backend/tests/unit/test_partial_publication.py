"""Offline release contract: valid partial is revised then visibly published."""
import copy
import json
import time
import unittest
from unittest.mock import MagicMock, patch
from app.services import document_source_limited_explanation_service as service
from app.services.patient_record_sourceqa_enhanced import Enhanced
from backend.tests.unit import test_document_source_limited_explanation_service as fixtures
from backend.tests.unit.test_document_source_quote_publication_service import _bound_context
from backend.tests.unit.test_patient_record_sourceqa_enhanced_runtime import unit

class PublicationPolicy(unittest.TestCase):
    def review(self, **changes):
        fixture = fixtures.LimitedExplanationFixedEvidenceTests()
        candidate, units = fixture._candidate()
        issued, raw = fixture._review_v3(candidate, units)
        raw.update(changes)
        return service.validate_isolated_review_response(issued, raw)

    def test_three_outcomes_and_all_partial_axes(self):
        self.assertEqual(service.review_publication_outcome(self.review()), 'verified')
        from backend.tests.unit.test_partial_publication_fix1 import LegacyPublicationCompatibility, legacy_function
        from backend.tests.unit import test_chat_answer_support_boundary as boundary
        legacy_builder = legacy_function('legacy_builder.py', service, 'build_limited_explanation_result')
        fixture = fixtures.LimitedExplanationFixedEvidenceTests()
        candidate, units = fixture._candidate()
        issued, raw = fixture._review_v3(candidate, units)
        args = dict(context=_bound_context(), candidate=candidate, review=raw,
                    selected_candidates=units, candidate_count=len(units),
                    reading_trace={}, review_context=issued)
        self.assertEqual(service.build_limited_explanation_result(**args), legacy_builder(**args))
        def partial_step():
            f, _, review = boundary.AnswerSupportBoundaryTests().fixture()
            review.update(answer_support='partial', task_completeness='partial')
            return f.step(review)
        expected = LegacyPublicationCompatibility().legacy(partial_step)
        actual = partial_step()
        self.assertEqual(actual['publication_result'], expected['publication_result'])
        self.assertEqual(set(actual), set(expected))
        self.assertEqual(actual['publication_result']['publication']['status'], 'published')
        self.assertEqual(service.review_publication_outcome(actual['publication_result']['publication']['review']),
                         'verified')
        self.assertNotIn('publication_outcome', actual['publication_result']['publication'])
        self.assertEqual(service.review_publication_outcome(self.review(support_assessment='partial')),
                         'published_with_notice')
        self.assertEqual(service.review_publication_outcome(self.review(task_completeness='partial')),
                         'withheld')
        for changes in [{'support_assessment':v} for v in ['unsupported','conflict','unknown']] + [
            {'applicability_boundary':'overreaches_source_scope'}, {'task_completeness':'not_answered'}]:
            self.assertEqual(service.review_publication_outcome(self.review(**changes)), 'withheld')

    def test_no_supported_content_is_withheld(self):
        checked=self.review(support_assessment='partial')
        checked['segment_reviews'][0]['verdict']='unsupported'
        self.assertEqual(service.review_publication_outcome(checked),'withheld')
        self.assertEqual(service.review_publication_outcome({}),'withheld')

    def test_publish_replay_and_tampering(self):
        fixture=fixtures.LimitedExplanationFixedEvidenceTests(); candidate,units=fixture._candidate()
        candidate=service.build_explanation_candidate(question='q',segments=[
            {'text':'有依据的第一段','evidence_refs':['unit-1']},
            {'text':'保留尚未核实的第二段','evidence_refs':['unit-2']}],read_units=units)
        issued,raw=fixture._review_v3(candidate,units,support='partial')
        raw['segment_reviews']=[{'segment_id':'segment-1','verdict':'supported','evidence_refs':['unit-1']},
                                {'segment_id':'segment-2','verdict':'unknown','evidence_refs':[]}]
        result=service.build_limited_explanation_result(context=_bound_context(),candidate=candidate,review=raw,
            selected_candidates=units,candidate_count=2,reading_trace={},review_context=issued)
        from app.services.document_source_quote_publication_service import validate_controlled_excerpt_result_for_commit
        self.assertEqual(validate_controlled_excerpt_result_for_commit(result,context=_bound_context())['publication']['status'],'published')
        publication=json.loads(json.dumps(result['publication']))
        self.assertEqual(publication['publication_outcome'],'published_with_notice')
        self.assertTrue(publication['publication_issues'])
        self.assertIn('保留尚未核实的第二段',publication['body_markdown'])
        self.assertIn('部分内容未经核实',publication['body_markdown'])
        service.validate_limited_explanation_publication(publication,context=_bound_context())
        forged=copy.deepcopy(publication); forged['publication_issues']=[]
        forged['publication_hash']=service._object_hash({k:v for k,v in forged.items() if k!='publication_hash'})
        with self.assertRaises(ValueError): service.validate_limited_explanation_publication(forged,context=_bound_context())

class PatientRevision(unittest.IsolatedAsyncioTestCase):
    async def path(self, verdict='partial', invalid=False, second='partial', local_verdict=None, invalid_second=False, body=None):
        runtime=Enhanced(frozen={'question':'q','version':'source-qa/v2','max_input_bytes':96000},resolve_target=MagicMock(),checkpoint=MagicMock())
        calls=[]
        body=body or '第一段[S1]\n\n第二段[S1]'
        async def call(role,task,messages,deadline):
            calls.append(role)
            if role=='revision': return {'kind':'answer','body':body,'completeness':'answered'}
            payload=json.loads(messages[1]['content']); candidate=payload['candidate']
            support=verdict if role=='semantic_review' else second
            return dict(candidate_hash=candidate['candidate_hash'],evidence_hash=payload['evidence_hash'],
                support_assessment=support,answer_support='bad' if invalid or invalid_second and role=='semantic_recheck' else 'direct',task_completeness='complete',
                applicability_boundary='within_source_scope',segment_reviews=[
                    dict(segment_id=s['segment_id'],verdict=local_verdict if local_verdict and i==1 else 'supported',evidence_refs=['S1']) for i,s in enumerate(candidate['segments'])],
                **({'issues':[{'segment_id':'segment-2','reason':'审核指出该段与原文不符','missing_evidence':'缺少支持该段时间的记录'}]} if local_verdict else {}))
        with patch.object(runtime,'call',side_effect=call):
            result=await runtime.finalize({'body':body,'source_ids':['S1'],'completeness':'answered'}, {'S1':unit('原文')},time.monotonic()+30)
        return runtime,result,calls

    async def test_partial_revised_then_published_and_segments_preserved(self):
        runtime,result,calls=await self.path()
        self.assertEqual(calls,['semantic_review','revision','semantic_recheck'])
        self.assertEqual(runtime.receipt['publication_outcome'],'published_with_notice')
        self.assertEqual(result['body'],'第一段[S1]\n\n第二段[S1]')
        self.assertEqual(len(runtime.receipt['answer_segments']),2)
        self.assertTrue(runtime.receipt['publication_issues'])

    async def test_revision_complete_and_initial_complete(self):
        runtime,result,calls=await self.path(second='complete')
        self.assertEqual(runtime.receipt['publication_outcome'],'verified')
        self.assertEqual(runtime.receipt['publication_issues'],[])
        runtime,result,calls=await self.path(verdict='complete')
        self.assertEqual(calls,['semantic_review'])

    async def test_invalid_review_retries_then_unverified(self):
        runtime,result,calls=await self.path(invalid=True)
        self.assertIsNotNone(result)
        self.assertEqual(runtime.receipt['publication_outcome'],'unverified_with_notice')
        self.assertEqual(calls,['semantic_review','semantic_review'])
        self.assertIn('answer_support_invalid',runtime.receipt['review_failures'][0]['reason'])

    async def test_overall_conflict_still_withheld(self):
        runtime,result,calls=await self.path(verdict='conflict',second='conflict')
        self.assertIsNone(result)
        self.assertEqual(runtime.receipt['publication_outcome'],'withheld')

    async def test_disputed_paragraph_is_preserved_with_specific_reviewer_issues(self):
        for verdict in ('unknown',):
            runtime,result,calls=await self.path(local_verdict=verdict)
            self.assertEqual(runtime.receipt['publication_outcome'],'published_with_notice')
            issue=next(i for i in runtime.receipt['publication_issues'] if i['segment_id']=='segment-2')
            self.assertEqual(issue['verdict'],verdict)
            self.assertEqual(issue['reason'],'审核指出该段与原文不符')
            self.assertEqual(issue['missing_evidence'],'缺少支持该段时间的记录')
            self.assertIn('第二段[S1]',result['body'])

    async def test_disputed_paragraph_publishes_with_notice_intact(self):
        for verdict in ('unsupported', 'conflict'):
            with self.subTest(verdict=verdict):
                runtime, result, calls = await self.path(local_verdict=verdict)
                self.assertIsNotNone(result)
                self.assertEqual(runtime.receipt['publication_outcome'], 'published_with_notice')
                self.assertIn('第一段[S1]', result['body'])
                self.assertIn('第二段[S1]', result['body'])
                if verdict == 'unsupported':
                    self.assertIn('【未经核实：审核指出该段与原文不符】', result['body'])
                self.assertEqual(len(runtime.receipt['answer_segments']), 2)
                self.assertEqual(calls, ['semantic_review', 'revision', 'semantic_recheck'])

    async def test_invalid_recheck_falls_back_to_initial_partial(self):
        runtime,result,calls=await self.path(invalid_second=True)
        self.assertIsNotNone(result)
        self.assertEqual(runtime.receipt['publication_outcome'],'published_with_notice')
        self.assertEqual(len(runtime.receipt['answer_segments']),2)
        self.assertEqual(calls[-2:],['semantic_recheck','semantic_recheck'])

    async def test_paragraph_slices_preserve_leading_trailing_whitespace(self):
        body='\n\n第一段[S1]\n \n第二段[S1]\n\n  '
        runtime,result,calls=await self.path(body=body)
        self.assertEqual(''.join(s['text'] for s in runtime.receipt['answer_segments']),body)


class ChatRevision(unittest.TestCase):
    def test_json_partial_revises_once_then_publishes_with_notice(self):
        from backend.tests.unit import test_document_source_json_review as json_fixture
        from backend.tests.unit.test_chat_review_recovery import bind_dispatch
        from types import SimpleNamespace
        f = json_fixture.fixtures.CandidateReferenceProtocolTests().fixture(json_fixture.VERSION)
        candidate = f.step({'action':'explain', 'explanation_segments':[
            {'text':'已有依据的事实。', 'evidence_refs':['unit:first']},
            {'text':'仍待核实的事实。', 'evidence_refs':['unit:first']}],
        }, extra_patches={'get_settings':SimpleNamespace(document_source_quote_experiment_enabled=True,
                                                       default_agent_json_review_enabled=True)})
        bind_dispatch(f, candidate['reviewer_context'])
        action=json_fixture.decision()
        action['segment_checks'].append({'source_span_ids':[], 'verdict':'unknown'})
        bound = json_fixture.service.bind_json_review(candidate['reviewer_context'],
            json_fixture.carrier(action), dispatched_review_context_hash=candidate['reviewer_context']['review_context_hash'])
        self.assertEqual(bound['support_assessment'], 'partial')
        rejected=f.step(json_fixture.carrier(action))
        self.assertEqual(rejected['status'],'candidate_rejected_revision_available')
        self.assertNotIn('publication_result',rejected)
        revised=f.step({'action':'revise','base_candidate_hash':candidate['candidate']['candidate_hash'],
                       'explanation_segments':[{'text':'修订后已有依据的事实。','evidence_refs':['unit:first']},
                                               {'text':'仍待核实的事实。','evidence_refs':['unit:first']}]})
        self.assertIn('reviewer_context',revised)
        bind_dispatch(f,revised['reviewer_context'])
        rebound = json_fixture.service.bind_json_review(revised['reviewer_context'],
            json_fixture.carrier(action), dispatched_review_context_hash=revised['reviewer_context']['review_context_hash'])
        self.assertEqual(rebound['support_assessment'], 'partial')
        published=f.step(json_fixture.carrier(action))
        self.assertEqual(published['publication_outcome'],'published_with_notice')
        self.assertEqual(published['publication_issues'],published['publication_result']['publication']['publication_issues'])
        self.assertNotIn('revise',published['allowed_actions'])

    def test_patient_history_persists_notices_and_segments(self):
        from app.services import patient_record_qa_store as store
        result={'engine':'source_qa','answer_body':'全文','publication_outcome':'published_with_notice',
                'publication_issues':[{'segment_id':'segment-1','reason':'缺证','missing_evidence':'缺原始记录'}],
                'answer_segments':[{'segment_id':'segment-1','text':'全文'}]}
        state={'status':'partial','result':result,'message_id':'m'}
        with patch.object(store,'execute') as execute:
            store.write_terminal(object(),'r',state)
        self.assertEqual(json.loads(execute.call_args.args[2][1]),result)
