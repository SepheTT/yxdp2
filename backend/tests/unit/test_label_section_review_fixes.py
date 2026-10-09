import asyncio
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_retrieval_gateway as g
from app.services import document_label_heading_service as h
from app.services import source_qa_retrieval_policy as p
from app.services.document_version_scope_service import CanonicalDocumentScope


class ReviewFixTests(unittest.TestCase):
    def test_reserve_outside_successful_top_limit_and_failed_or_skipped_ranking(self):
        cs = [{'candidate_id':f'c{i}', 'doc_id':'d', 'retrieval_scores':{'hybrid':i},
               **({'named_document_topic_anchor':True} if i<2 else {})} for i in range(16)]
        ranked = [{**c, '_rerank_score':100-i} for i,c in enumerate(cs[4:])]
        for reason,rank in [(None,ranked), ('unavailable',ranked[:3]), ('retrieval_degraded',[])]:
            with self.subTest(reason=reason):
                result,skipped,basis=p.select_ranking(cs,rank,limit=12,reason=reason,
                    common_reserves=False,policy_version=p.VERSION)
                self.assertEqual([c['candidate_id'] for c in result[:2]], ['c0','c1'])
                self.assertTrue(all('_rerank_score' not in c for c in result[:2]))
                self.assertEqual(len(result),12)
                self.assertEqual(skipped,reason)
                if reason is None:
                    self.assertEqual(result[2:],ranked[:10])
                self.assertEqual(cs[0],result[0])
                self.assertEqual(len(p.admit_objects(result,[{'source_document_id':'d'}],ranking_basis=basis)),5)

    def test_scored_reserve_retains_actual_score_only_on_success(self):
        cs=[{'candidate_id':'c', 'named_document_topic_anchor':True,'retrieval_scores':{'hybrid':1}}]
        ranked=[{**cs[0],'_rerank_score':0.4}]
        self.assertEqual(p.select_ranking(cs,ranked,limit=1)[0],ranked)
        self.assertNotIn('_rerank_score',p.select_ranking(cs,ranked,limit=1,reason='unavailable')[0][0])

    def test_title_majority_and_common_fragment_rejection(self):
        titles={'d':'甲乙丙丁戊己庚辛壬癸指南（2025年版）.pdf'}
        self.assertEqual(g._named_document_fragments('甲乙丙丁戊己庚辛背景',titles),{'d':'甲乙丙丁戊己庚辛'})
        self.assertEqual(g._named_document_fragments('甲乙丙丁戊己庚背景',titles),{})
        self.assertEqual(g._named_document_fragments('专家共识概述',{'d':'临床重症与药学超说明书用药专家共识'}),{})
        self.assertEqual(g._named_document_fragments('艾沙妥昔单抗的适应症',{'d':'艾沙妥昔单抗注射液说明书.pdf'}),{'d':'艾沙妥昔单抗'})

    def test_actual_heading_and_explicit_request_required(self):
        for q in ['背景下如何治疗','概述一下治疗策略','根据说明书概述一下研究']:
            self.assertFalse(g._requested_section_label(q,'背景'))
            self.assertFalse(g._requested_section_label(q,'概述'))
        self.assertTrue(g._requested_section_label('的适应症和禁忌分别是什么','适应症'))
        self.assertTrue(g._requested_section_label('的适应症和禁忌分别是什么','禁忌'))
        s=SimpleNamespace(doc_ids=('d',),canonical_scopes=(CanonicalDocumentScope('d','r','p'),),
                          authoritative_doc_title=lambda d:'仓储设备管理手册')
        with patch.object(g,'fetch_all',side_effect=[[{'doc_id':'d','section_path_json':['维护周期'],'label':'维护周期'},
            {'doc_id':'d','section_path_json':['安全事项'],'label':'安全事项'}],[]]) as fetch:
            g._named_document_topic_hits(None,query='仓储设备管理手册的维护周期和安全事项',scope=s)
            sql,params=fetch.call_args.args[1:]
            self.assertIn('PARTITION BY doc_id,section_path_json::jsonb',sql)
            self.assertIn('LIMIT 4',sql)
            self.assertEqual(len(params[-1]),2)
            self.assertIn("n.node_kind='section'",fetch.call_args_list[0].args[1])

    def test_compound_dosage_form_and_genre_are_presentation_not_subject(self):
        self.assertEqual(g._document_title_stem('阿替利珠单抗注射液皮下注射说明书.pdf'),'阿替利珠单抗')
        self.assertEqual(g._named_document_fragments('阿替利珠单抗禁忌',
            {'d':'阿替利珠单抗注射液皮下注射说明书.pdf'}),{'d':'阿替利珠单抗'})
        self.assertTrue(g._requested_section_label('说明书适应症','适应症'))
        self.assertFalse(g._requested_section_label('说明书概述一下治疗策略','概述'))
        self.assertEqual(g._named_document_fragments('左乙拉西坦注射剂的禁忌',
            {'d':'左乙拉西坦注射剂说明书','e':'左乙拉西坦片及口服溶液说明书'}),{'d':'左乙拉西坦注射剂'})

    def test_two_chapters_keep_slots_after_candidate_score_sort(self):
        cs=[{'candidate_id':f'c{i}','doc_id':'d','parse_run_id':'r','projection_id':'p',
             'named_document_topic_anchor':True,'section_path':[section],
             'retrieval_scores':{'hybrid':0}} for i,section in enumerate(['用法用量','用法用量','适应症','适应症'])]
        self.assertEqual([c['candidate_id'] for c in g.named_topic_reserves(cs)],['c0','c2'])
        result,_,basis=p.select_ranking(cs,[],limit=4,reason='unavailable',policy_version=p.VERSION)
        self.assertEqual([c['candidate_id'] for c in result[:2]],['c0','c2'])
        admitted=p.admit_objects(result,[{'source_document_id':'d'}],ranking_basis=basis)
        self.assertEqual([c['candidate_id'] for c in admitted[:2]],['c0','c2'])

    def test_word_suffix_seen_and_unclosed_enclosure_do_not_hide_next_heading(self):
        for prefix in ['常见','罕见','未见','少见','可见']:
            self.assertEqual([m[1] for m in h.heading_matches(prefix+'【适应症】本品用于患者。')],['适应症'])
        for prefix in ['参见','详见','另见','见']:
            self.assertEqual(h.heading_matches(prefix+'【适应症】。'),[])
        for text in ['（说明未闭合。正文【适应症】用于患者。','“说明未闭合。正文【禁忌】过敏者禁用。']:
            self.assertEqual(len(h.heading_matches(text)),1)
        self.assertEqual(h.heading_matches('（同句未闭合【适应症】'),[])
        # Historical receipts continue to use their frozen rule semantics.
        self.assertEqual(len(h.structural_blocks({'block_id':'b','block_kind':'paragraph','text':'常见【适应症】正文'},strict_context=False)),1)

    def test_fraction_is_page_noise_only_at_page_edge_or_parser_margin(self):
        b={'block_id':'b','block_kind':'paragraph','text':'1/2','page_no':1,'page_order_index':2,'role_hint':'body'}
        self.assertFalse(h.page_number_noise(b))
        self.assertTrue(h.page_number_noise(b,at_page_edge=True))
        for role in ['footer','header']:
            self.assertTrue(h.page_number_noise({**b,'role_hint':role}))
        blocks=[{**b,'block_id':str(i),'page_order_index':i} for i in [1,2,3]]
        spans=h.structural_ir_blocks({'blocks':blocks},repair_reference_headings=True,strict_context=True)
        self.assertEqual([x.get('retrieval_exclusion_reason') for x in spans],['pure_page_number',None,'pure_page_number'])

    def test_request_cache_replays_once_per_exact_triple_and_still_checks_rows(self):
        chunk={'chunk_id':'c','source_unit_id':'u','paragraph_id':'block:b:label-span:0:7','page_no':1,
               'evidence_text':'【适应症】','evidence_text_hash':'hash','chunk_kind':'heading',
               'source_ref':{'unit_kind':'block','label_heading_span':{'policy':h.POLICY}}}
        def row(projection='p',text=None):
            return {**copy.deepcopy(chunk),'kb_chunk_id':'c','doc_id':'d','parse_run_id':'r',
                    'projection_id':projection,'source_unit_type':'unknown',
                    **({'evidence_text':text} if text else {})}
        with patch.object(g,'fetch_one',return_value={'source_document_id':'d','parse_run_id':'r','ruleset_version':'document_structure_rules/v15'}) as db, \
             patch.object(g,'load_document_ir_view',return_value={'document_ir':{}}) as ir, \
             patch('app.services.document_retrieval_projection_repository_service.load_retrieval_projection',return_value={'chunks':[chunk]}) as artifact:
            with g.source_span_read_request():
                for _ in range(2):
                    r=row();g._hydrate_source_span_types(None,[r]);self.assertEqual(r['source_unit_type'],'heading')
                forged=row(text='【禁忌】');g._hydrate_source_span_types(None,[forged]);self.assertEqual(forged['source_unit_type'],'unknown')
                self.assertEqual(artifact.call_count,1)
                g._hydrate_source_span_types(None,[row('other-p')]);self.assertEqual(artifact.call_count,2)
                async def threaded():
                    await asyncio.to_thread(g._hydrate_source_span_types,None,[row()])
                asyncio.run(threaded());self.assertEqual(artifact.call_count,2)
            with g.source_span_read_request():
                g._hydrate_source_span_types(None,[row()])
            self.assertEqual(artifact.call_count,3)
            self.assertEqual(ir.call_count,3)
            self.assertEqual(db.call_count,3)


if __name__=='__main__':unittest.main()
