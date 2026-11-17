"""Capacity and failure isolation with the unchanged independent review contract."""
from tests.support import test_env  # noqa: F401
import copy
import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from app.services import document_source_limited_explanation_service as review
from app.services.patient_record_sourceqa_enhanced import (
    Enhanced, _candidate_from_answer_body, normalize_review_completeness,
    writing_segments, writing_review_messages)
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


class WritingHelpers(unittest.TestCase):
    def test_completion_derivation_is_shared_idempotent_and_does_not_repair_illegal_support(self):
        mapping = dict(direct='complete', partial='partial', none='not_answered', unknown='unknown')
        for support, completeness in mapping.items():
            with self.subTest(support=support):
                raw = dict(answer_support=support, task_completeness='redundant_mismatch',
                    segment_reviews=[dict(verdict='partial')])
                expected = copy.deepcopy(raw)
                expected['task_completeness'] = completeness
                self.assertEqual(normalize_review_completeness(raw, role='semantic_review'),
                    [dict(role='semantic_review', task_completeness=['redundant_mismatch', completeness])])
                self.assertEqual(raw, expected)
                self.assertEqual(normalize_review_completeness(raw, role='semantic_review'), [])
        for support in ('invented', None, [], {}):
            raw = dict(answer_support=support, task_completeness='unchanged')
            before = copy.deepcopy(raw)
            self.assertEqual(normalize_review_completeness(raw, role='semantic_review'), [])
            self.assertEqual(raw, before)

    def test_single_s_parser_keeps_unknown_suffix_with_the_claim_and_never_inherits(self):
        for marker in ('Q1','X2','S0','Sother',''):
            body='原文改写。[S1]['+marker+']下一句无引用。'
            rows=writing_segments(body)
            self.assertEqual(rows[0]['text'],'原文改写。[S1]['+marker+']')
            self.assertEqual(rows[0]['evidence_refs'],['S1'])
            self.assertEqual(rows[0]['missing_check_ids'],[])
            self.assertEqual(rows[1]['evidence_refs'],[])
            self.assertEqual(''.join(r['text'] for r in rows),body)
            with self.assertRaisesRegex(ValueError,'unknown_citation'):
                writing_review_messages('核对',rows[:1],{'S1':dict(source_kind='record',text='原文')})

    def test_s_proof_is_explicit_host_role_and_default_sourceqa_is_unchanged(self):
        rows=writing_segments('目标日期尚未见记载。[S2]')
        self.assertEqual(rows[0]['evidence_refs'],['S2'])
        self.assertEqual(rows[0]['missing_check_ids'],[])  # Parsing does not grant a proof role.
        rows[0].update(evidence_refs=[],missing_check_ids=['S2'])
        proof=dict(source_kind='proof',text='完整范围回执数据')
        _,_,evidence,messages=writing_review_messages('核支持关系',rows,{'S2':proof})
        self.assertEqual(evidence[0]['citation'],'S2')
        self.assertEqual(evidence[0]['source_kind'],'proof')
        self.assertNotIn('[Q',messages[0]['content'])
        self.assertEqual(json.loads(messages[1]['content'])['candidate']['segments'][0]['evidence_unit_refs'],['S2'])
        default=_candidate_from_answer_body('已有[S1]\n\n无引用尾段')
        self.assertEqual(default['segments'][-1]['evidence_unit_refs'],['S1'])

    def test_opt_in_local_binding_preserves_every_character_without_tail_inheritance(self):
        body = '## 任意标题\n\n无引用前句。原文改写。[S1]无引用尾句。\n- 多分句，条件与建议；均属同条。[S2][S3]\n'
        rows = writing_segments(body, ['任意标题'])
        self.assertEqual(''.join(r['text'] for r in rows), body)
        cursor = 0
        for r in rows:
            self.assertEqual((r['start'],r['end']),(cursor,cursor+len(r['text'])))
            self.assertEqual(body[r['start']:r['end']],r['text']); cursor=r['end']
        claims = [r for r in rows if r['kind']=='claim']
        self.assertEqual([r['evidence_refs'] for r in claims],[[],['S1'],[],['S2','S3']])
        self.assertEqual(rows[0]['section_title'],'任意标题')
        # Existing SourceQA callers retain their established default behaviour.
        default = _candidate_from_answer_body('已有[S1]\n\n无引用尾段')
        self.assertEqual(default['segments'][-1]['evidence_unit_refs'],['S1'])
        self.assertIn('无引用尾段',default['segments'][-1]['text'])

    def test_factual_headings_no_refs_and_oversized_items_are_not_hidden_or_hard_split(self):
        body = '# 有事实的标题[S2]\n'+'字'*1400+'[S1]\n只有核查候选。[S3]'
        rows = writing_segments(body, ['作者标题'])
        self.assertEqual(rows[0]['kind'],'claim')
        self.assertEqual(rows[1]['text'],'字'*1400+'[S1]\n')
        self.assertEqual(rows[-1]['missing_check_ids'],[])
        self.assertEqual(rows[-1]['evidence_refs'],['S3'])
        self.assertEqual(''.join(r['text'] for r in rows),body)

    def test_pure_request_uses_shared_candidate_exact_full_evidence_and_local_ids(self):
        rows = [r for r in writing_segments('甲。[S1]\n乙。[S2]') if r['kind']=='claim']
        rows[0]['segment_id']='segment-28'; rows[1]['segment_id']='segment-30'
        sources={'S1':dict(source_kind='record',text='完整'+('原'*2000),source_ref='real-1'),
            'S2':dict(source_kind='reference',text='另一完整出处',source_ref='real-2')}
        frozen=copy.deepcopy((rows,sources))
        candidate, evidence_hash, evidence, messages=writing_review_messages('核支持关系',rows,sources)
        self.assertEqual([s['segment_id'] for s in candidate['segments']],['segment-1','segment-2'])
        p=json.loads(messages[1]['content'])
        self.assertEqual(p['candidate'],candidate); self.assertEqual(p['evidence_hash'],evidence_hash)
        self.assertEqual(evidence[0]['text'],sources['S1']['text'])
        self.assertEqual((rows,sources),frozen)
        raw=dict(supported(p),candidate_hash=candidate['candidate_hash'],evidence_hash=evidence_hash)
        checked=review._validated_review(candidate,raw,workset_refs=set(sources),answer_support_boundary=True)
        self.assertEqual(checked['source_integrity'],'host_revalidated')
        for broken in ([dict(text='无引用',evidence_refs=[],missing_check_ids=[])],
            [dict(text='超出'+('字'*1300),evidence_refs=['S1'],missing_check_ids=[])]):
            with self.assertRaises(ValueError):writing_review_messages('核对',broken,sources)

    def test_writing_requests_sourceqa_four_values_with_optional_explanations(self):
        rows=writing_segments('已有状态。[S1]')
        _,_,_,messages=writing_review_messages('核对',rows,{'S1':dict(source_kind='record',text='已有状态。')})
        system=messages[0]['content']
        self.assertIn('verdict:supported/unsupported/conflict/unknown',system)
        self.assertIn('可选issues数组沿用SourceQA说明格式：{segment_id,reason,missing_evidence}',system)
        self.assertIn('可选diagnostics数组',system)
        self.assertIn('不得为填说明猜分类、改变verdict或补造字段',system)
        self.assertNotIn('object_mismatch须',system)


class Batches(unittest.IsolatedAsyncioTestCase):
    async def test_default_sourceqa_keeps_review_and_normalization_receipt_shapes(self):
        for completeness in ('complete', 'partial'):
            with self.subTest(completeness=completeness):
                e, answer, sources = fixture(count=1)
                prepared = e._review_messages(_candidate_from_answer_body(answer['body']), sources, 'semantic_review')
                candidate, evidence_hash, workset, messages = prepared
                raw = supported(json.loads(messages[1]['content']))
                raw.update(candidate_hash='model-echo', evidence_hash='model-echo', task_completeness=completeness)
                before = copy.deepcopy(raw)
                expected = dict(raw, candidate_hash=candidate['candidate_hash'], evidence_hash=evidence_hash,
                    task_completeness='complete')
                checked = review._validated_review(candidate, expected,
                    workset_refs=set(workset), answer_support_boundary=True)
                with patch.object(e, 'call', new=AsyncMock(return_value=raw)), \
                        patch.object(e, 'record_materials', return_value=None):
                    self.assertTrue(await e._assess_candidate(prepared, time.monotonic()+30, 'semantic_review'))
                self.assertEqual(e.receipt['reviews'], [checked])
                self.assertEqual(e.receipt['review_issues'], [[]])
                if completeness == 'partial':
                    self.assertEqual(e.receipt['verdict_normalizations'],
                        [dict(role='semantic_review', task_completeness=['partial', 'complete'])])
                else:
                    self.assertNotIn('verdict_normalizations', e.receipt)
                self.assertEqual(raw, before)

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
