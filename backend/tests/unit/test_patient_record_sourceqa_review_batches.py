"""Capacity and failure isolation with the unchanged independent review contract."""
from tests.support import test_env  # noqa: F401
import copy
import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from app.services import document_source_limited_explanation_service as review
from app.services.patient_record_sourceqa_enhanced import Enhanced
from app.services.source_qa_contract import VERSION
from app.services.source_qa_model_view import VERSION_V1 as MODEL_VIEW  # records stay on v1


def fixture(count=12, source_chars=10, limit=96000):
    sources = {f'S{i}': dict(candidate_id=f'u{i}', chunk_id=f'u{i}', doc_id='doc',
        doc_title='合成材料', page_no=i, paragraph_id=f'p{i}', parse_run_id='parse',
        projection_id='projection', source_type='paragraph', text='源' * source_chars)
        for i in range(1, count*4+2)}
    packet = dict(facts=[dict(source_chunks=[f'u{i}'], fact_id=f'f{i}') for i in range(1,count*4+1)],
        calculations=[dict(source_chunks=[f'u{i}', f'u{i+1}'], status='computed',
            display='42.0 小时（跨 2 个日期）', time_basis='医嘱跨度', fact_id=f'f{i}')
            for i in range(1,count*4,4)])
    sources[f'S{count*4+1}']['_record_fact_packet'] = packet
    # Duplicate carrier must not duplicate audit materials.
    sources['S1']['_record_fact_packet'] = copy.deepcopy(packet)
    body = '\n\n'.join('第%d项 42.0 小时（跨 2 个日期）' % n +
        ''.join(f'[S{i}]' for i in range(n*4+1,n*4+5)) for n in range(count))
    answer = dict(kind='answer', body=body, source_ids=list(sources)[:-1], completeness='answered')
    e = Enhanced(frozen=dict(question='各用了多久？', version=VERSION, max_input_bytes=limit,
        model_view_policy=MODEL_VIEW), resolve_target=None, checkpoint=lambda **kw: None)
    return e, answer, sources


def supported(payload):
    return dict(support_assessment='complete', answer_support='direct', task_completeness='complete',
        applicability_boundary='within_source_scope', segment_reviews=[dict(
            segment_id=s['segment_id'], verdict='supported', evidence_refs=s['evidence_unit_refs'])
            for s in payload['candidate']['segments']])


class Batches(unittest.IsolatedAsyncioTestCase):
    async def test_long_answer_all_segments_and_bound_calculations_reviewed(self):
        e, answer, sources = fixture()
        calls = []
        async def call(role, task, messages, deadline):
            p = json.loads(messages[1]['content']); calls.append(p)
            segs = p['candidate']['segments']
            self.assertLessEqual(len(segs), review.MAX_SEGMENTS)
            self.assertLessEqual(sum(len(s['text']) for s in segs), review.MAX_TOTAL_CHARS)
            refs = {r for s in segs for r in s['evidence_unit_refs']}
            self.assertEqual(refs, {s['citation'] for s in p['evidence']})
            mats = p['record_materials']
            self.assertTrue(mats['platform_calculations'])
            for kind in ('facts','platform_calculations'):
                self.assertEqual(len(mats[kind]), len({json.dumps(r,sort_keys=True) for r in mats[kind]}))
                self.assertTrue(all(set(r['citations']) <= refs for r in mats[kind]))
            self.assertLessEqual(len(json.dumps(messages,ensure_ascii=False).encode()), e.frozen['max_input_bytes'])
            return supported(p)
        with patch.object(e,'call',side_effect=call):
            result = await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual(result['body'],answer['body'])
        self.assertEqual(e.receipt['publication_outcome'],'verified')
        self.assertEqual(len(calls),2)
        self.assertEqual([s['segment_id'] for p in calls for s in p['candidate']['segments']],
                         [f'segment-{i}' for i in range(1,13)])
        self.assertEqual(len(e.receipt['reviews'][-1]['segment_reviews']),12)
        self.assertEqual(e.receipt['publication_issues'],[])

    async def test_failed_batch_retries_only_it_and_marks_only_its_segments(self):
        e, answer, sources = fixture()
        called = []
        async def call(role, task, messages, deadline):
            p=json.loads(messages[1]['content']); ids=[s['segment_id'] for s in p['candidate']['segments']]
            called.append(ids)
            if ids[0]=='segment-7': raise TimeoutError('synthetic batch failure')
            return supported(p)
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual([ids[0] for ids in called],['segment-1','segment-7','segment-7'])
        self.assertEqual(result['body'].count('【未经核实：'),6)
        rows=e.receipt['reviews'][-1]['segment_reviews']
        self.assertEqual([r['verdict'] for r in rows],['supported']*6+['unknown']*6)
        self.assertEqual(e.receipt['publication_outcome'],'published_with_notice')
        self.assertEqual(''.join(r['text'] for r in e.receipt['answer_segments']),answer['body'])

    async def test_total_chars_triggers_batches_even_below_segment_count(self):
        e, answer, sources=fixture(count=4)
        answer['body']='\n\n'.join('字'*1050+f'[S{i}]' for i in range(1,5))
        lengths=[]
        async def call(role,task,messages,deadline):
            p=json.loads(messages[1]['content']); lengths.append(sum(len(s['text']) for s in p['candidate']['segments']))
            return supported(p)
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual(len(lengths),2)
        self.assertTrue(all(n<=review.MAX_TOTAL_CHARS for n in lengths))
        self.assertEqual(result['body'],answer['body'])

    async def test_input_bytes_split_without_truncating_sources(self):
        e, answer, sources=fixture(count=12,source_chars=500,limit=20000)
        sizes=[]
        async def call(role,task,messages,deadline):
            p=json.loads(messages[1]['content']); sizes.append(len(json.dumps(messages,ensure_ascii=False).encode()))
            self.assertTrue(all(s['text']=='源'*500 for s in p['evidence']))
            return supported(p)
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertGreater(len(sizes),2)
        self.assertTrue(all(n<=20000 for n in sizes))
        self.assertEqual(result['body'],answer['body'])

    async def test_short_answer_keeps_one_full_workset_call(self):
        e, answer, sources=fixture(count=1)
        seen=[]
        async def call(role,task,messages,deadline):
            p=json.loads(messages[1]['content']); seen.append(p)
            return supported(p)
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual(len(seen),1)
        self.assertEqual(len(seen[0]['evidence']),len(sources))
        self.assertEqual(result['body'],answer['body'])
        self.assertEqual(e.receipt['semantic_review'],'passed')

    async def test_cancellation_aborts_instead_of_degrading_batch(self):
        e, answer, sources=fixture()
        with patch.object(e,'call',new=AsyncMock(side_effect=ValueError('source_qa_cancelled_or_expired'))):
            with self.assertRaisesRegex(ValueError,'cancelled'):
                await e.finalize(answer,sources,time.monotonic()+30)

    async def test_batch_cannot_use_another_batch_reference(self):
        e, answer, sources=fixture()
        async def call(role,task,messages,deadline):
            p=json.loads(messages[1]['content']); raw=supported(p)
            if p['candidate']['segments'][0]['segment_id']=='segment-7':
                raw['segment_reviews'][0]['evidence_refs']=['S1']
            return raw
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual(result['body'].count('【未经核实：'),6)
        self.assertEqual(e.receipt['publication_outcome'],'published_with_notice')

    async def test_first_batch_failure_does_not_prevent_later_review(self):
        e, answer, sources=fixture()
        seen=[]
        async def call(role,task,messages,deadline):
            p=json.loads(messages[1]['content']); first=p['candidate']['segments'][0]['segment_id']; seen.append(first)
            if first=='segment-1': raise TimeoutError('first batch fails')
            return supported(p)
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual(seen,['segment-1','segment-1','segment-7'])
        self.assertEqual([r['verdict'] for r in e.receipt['reviews'][-1]['segment_reviews']],['unknown']*6+['supported']*6)
        self.assertEqual(result['body'].count('【未经核实：'),6)

    async def test_one_unfit_segment_never_sent_and_other_segment_verified(self):
        e, answer, sources=fixture(count=2,limit=20000)
        sources['S1']['text']='源'*20000
        seen=[]
        async def call(role,task,messages,deadline):
            p=json.loads(messages[1]['content']); seen.append(p['candidate']['segments'][0]['segment_id'])
            return supported(p)
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual(seen,['segment-2'])
        self.assertEqual(result['body'].count('【未经核实：'),1)
        self.assertEqual(e.receipt['review_batches'][0]['status'],'failed')
        self.assertIn('source_qa_input_capacity_exceeded',e.receipt['review_batches'][0]['reason'])

    async def test_all_failed_preserves_unverified_publication_semantics(self):
        e,answer,sources=fixture()
        with patch.object(e,'call',new=AsyncMock(side_effect=TimeoutError('all batches fail'))) as call:
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual(call.await_count,4)
        self.assertEqual(e.receipt['publication_outcome'],'unverified_with_notice')
        self.assertEqual(result['body'],answer['body'])

    async def test_explicit_batch_veto_is_preserved(self):
        e,answer,sources=fixture()
        async def call(role,task,messages,deadline):
            if role=='revision': raise ValueError('revision unavailable')
            p=json.loads(messages[1]['content']); raw=supported(p)
            if p['candidate']['segments'][0]['segment_id']=='segment-7':
                raw.update(support_assessment='unsupported',answer_support='none',task_completeness='not_answered')
                for row in raw['segment_reviews']:row['verdict']='unsupported'
            return raw
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertIsNone(result)
        self.assertEqual(e.receipt['publication_outcome'],'withheld')

    async def test_recheck_batch_failure_marks_only_that_batch(self):
        e,answer,sources=fixture()
        async def call(role,task,messages,deadline):
            if role=='revision': return {k:answer[k] for k in ('kind','body','completeness')}
            p=json.loads(messages[1]['content']); raw=supported(p)
            if role=='semantic_review':
                raw['segment_reviews'][0]['verdict']='unknown';raw['support_assessment']='partial'
            elif p['candidate']['segments'][0]['segment_id']=='segment-7':
                raise TimeoutError('recheck batch fails')
            return raw
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+30)
        self.assertEqual(e.receipt['semantic_review'],'error')
        self.assertEqual(e.receipt['publication_outcome'],'published_with_notice')
        self.assertEqual(result['body'].count('【未经核实：'),6)
