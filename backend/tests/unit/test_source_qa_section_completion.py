"""Following-context completion uses the existing checked reader and budgets."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from app.services import document_source_reading_service as reading
from backend.tests.unit.test_document_source_reading_service import _context, _scope, _resolver, _row, _query_meta

class SectionCompletionTests(unittest.TestCase):
    def read(self, texts, *, seeds=(0,), sections=None, total=24000, pages=None, source_ids=None, headings=()):
        sections = sections or ['适应症']*len(texts)
        rows = [{**_row(chunk_id=f'c{i}', text=text, chunk_order=i, page_no=pages[i] if pages else 1 if i==0 else 2,
                        source_unit_type='heading' if i in headings else 'paragraph'),
                 'section_path_json':sections[i] if isinstance(sections[i],list) else [sections[i]],
                 'semantic_parent_id':f'p{i}'} for i,text in enumerate(texts)]
        if source_ids:
            for row,source_id in zip(rows,source_ids):row['source_unit_id']=source_id
        cs = [reading._candidate_from_row(context=_context(), exact=_scope().canonical_scopes[0], row=rows[i], unit_ref=f'c{i}') for i in seeds]
        budget = reading.ReadingBudget(max_total_bytes=total)
        with patch('app.services.document_retrieval_gateway.browse_canonical_children',
                   side_effect=lambda conn, **kw: rows[kw['after_chunk_order']+1:kw['after_chunk_order']+1+kw['limit']]):
            result = reading.prepare_query_read(conn=None,question='用途',candidates=cs,
                retrieval_meta=_query_meta('用途',cs),context=_context(),authorization_context=SimpleNamespace(session_id='session-1'),
                budget=budget,resolve_fn=_resolver,fetch_fn=lambda *args:[r for r in rows if r['kb_chunk_id'] in args[-1]],
                include_following_context=True,complete_intro_context=True,supported_source_types={'paragraph','heading'})
        return result,budget

    def test_heading_and_intro_get_list_until_section_boundary(self):
        for intro in ['【适应症】','本品适用于:','本品适用于：']:
            r,b=self.read([intro,'- 第一条。','- 第二条。','每日一次。'],sections=['适应症']*3+['用法用量'])
            self.assertEqual(len(r['citeable_units']),3)
            self.assertEqual(r['following_context']['stop_reason'],'section_boundary')
            self.assertEqual(b.action_count,1)
            self.assertEqual(b.consumed_bytes,sum(len(u['text'].encode()) for u in r['citeable_units']))

    def test_intro_reads_through_sub_sections_until_next_label_section(self):
        # 【孕妇及哺乳期妇女用药】 妊娠： then sub-headed paragraphs, then 【儿童用药】.
        top = '孕妇及哺乳期妇女用药'
        r,_=self.read(['妊娠：','风险总结：','可对胎儿造成损害。','临床考虑：','考虑替代药物治疗。','【儿童用药】'],
                      sections=[[top],[top,'风险总结：'],[top,'风险总结：'],[top,'临床考虑：'],[top,'临床考虑：'],['儿童用药']],
                      headings=(1,3,5))
        self.assertEqual([u['text'] for u in r['citeable_units']],
                         ['妊娠：','风险总结：','可对胎儿造成损害。','临床考虑：','考虑替代药物治疗。'])
        self.assertEqual(r['following_context']['stop_reason'],'section_boundary')
        # From a sub-section anchor, its sibling sub-section is a boundary.
        r,_=self.read(['风险总结：','可对胎儿造成损害。','临床考虑：'],
                      sections=[[top,'风险总结：'],[top,'风险总结：'],[top,'临床考虑：']], headings=(0,2))
        self.assertEqual([u['text'] for u in r['citeable_units']],['风险总结：','可对胎儿造成损害。'])

    def test_cross_page_sentence_stops_when_complete(self):
        r,_=self.read(['既往接受过一种','免疫调节剂和一种抗体','的成人患者。','其他完整段落。'])
        self.assertEqual([u['text'] for u in r['citeable_units']],['既往接受过一种','免疫调节剂和一种抗体','的成人患者。'])
        self.assertEqual(r['following_context']['stop_reason'],'sentence_complete')

    def test_complete_sentence_does_not_trigger_optional_window(self):
        r,_=self.read(['完整原文。','其他原文。'])
        self.assertEqual(len(r['citeable_units']),1)
        self.assertNotIn('following_context',r)

    def test_unpunctuated_body_with_no_boundary_is_not_a_truncated_sentence(self):
        r,_=self.read(['研究背景','其他完整原文。'],pages=[1,1])
        self.assertEqual(len(r['citeable_units']),1)
        self.assertNotIn('following_context',r)
        r,_=self.read(['研究背景','其他章节。'],sections=['背景','概述'])
        self.assertNotIn('following_context',r)

    def test_split_source_block_window_completes_on_same_page(self):
        r,_=self.read(['本段只交付句子前半','以及句子结尾。'],pages=[1,1],source_ids=['same','same'])
        self.assertEqual(len(r['citeable_units']),2)
        self.assertEqual(r['following_context']['stop_reason'],'sentence_complete')

    def test_multiple_anchors_share_atom_limit_and_byte_budget(self):
        r,b=self.read(['标题：']+['列表。']*12,seeds=(0,1,2,3,4))
        self.assertLessEqual(len(r['citeable_units']),8)
        self.assertEqual(len({u['chunk_id'] for u in r['citeable_units']}),len(r['citeable_units']))
        r,b=self.read(['标题：','很长的第一条。'],total=len('标题：'.encode()))
        self.assertEqual(len(r['citeable_units']),1)
        self.assertEqual(r['following_context']['stop_reason'],'byte_limit')

if __name__=='__main__':unittest.main()
