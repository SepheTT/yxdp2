import unittest
from app.services.source_qa_progress import retrieval_notice

class RetrievalNoticeTests(unittest.TestCase):
    def test_timeout_unavailable_and_other_are_distinct(self):
        cases=[({'retrieval_status':'degraded','ranking_degraded':True,'lexical_deadline_exceeded':True,'reranker_skipped_reason':'retrieval_degraded'},'full_text_timeout','全文检索超时'),
               ({'retrieval_status':'complete','ranking_degraded':True,'reranker_skipped_reason':'unavailable'},'ranking_unavailable','资料排序暂时不可用'),
               ({'retrieval_status':'degraded','ranking_degraded':True},'other','部分检索未完成')]
        for meta,reason,text in cases:
            n=retrieval_notice(meta)
            self.assertEqual(n['reason'],reason)
            self.assertIn(text,n['text'])
        self.assertIsNone(retrieval_notice({'retrieval_status':'complete'}))

if __name__=='__main__':unittest.main()
