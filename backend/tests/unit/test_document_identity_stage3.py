from tests.support import test_env  # noqa: F401
import unittest
from backend.tests.unit.test_document_identity_extractor import row, chunk
from app.services.document_identity_extractor import extract
from app.services.document_identity_migration_service import duplicate_groups, normalized_title


class Stage3ExtractionTests(unittest.TestCase):
    def test_consensus_containing_label_policy_and_internal_are_candidates_only(self):
        cases=[('超说明书用药专家共识·2025版','consensus'),('部门规章-处方管理办法','policy'),('国家基本药物目录（2026年版）','policy'),('Case 平台样板参考依据','other'),('PPI 表格批量规则筛查参考依据','other')]
        for title, kind in cases:
            r=row();r['doc_title']=title;r['doc_type']='guideline'
            card=extract(r,[chunk(title)])
            self.assertEqual(card['proposed_changes']['doc_type'],kind)
            self.assertEqual(r['doc_type'],'guideline')
            self.assertEqual(card['sections'],[])
            if kind == 'other':self.assertIn('platform_internal_candidate',card['issues'])

    def test_title_filename_years_without_canonical_text_and_conflict(self):
        for title, year in [('抗菌药物指导原则（2015年版）',2015),('13_共识_2021.pdf',2021),('共识2019版',2019)]:
            r=row();r['doc_title']=title;r['doc_type']='consensus'
            card=extract(r,[])
            self.assertEqual(card['publication_year'],year)
            self.assertEqual(card['provenance']['publication_year']['source'],'title')
            self.assertIn('canonical_source_unavailable',card['issues'])
        r=row();r.update(doc_title='示例指南',doc_type='guideline',source_filename='示例_2022.pdf')
        card=extract(r,[chunk('示例指南')])
        self.assertEqual(card['publication_year'],2022)
        self.assertEqual(card['provenance']['publication_year']['source'],'filename')
        card=extract(r,[chunk('示例指南\n出版年：2023')])
        self.assertIsNone(card['publication_year'])
        self.assertIn('title_body_publication_year_conflict',card['issues'])
        r['doc_title']='示例指南2021版'
        self.assertIsNone(extract(r,[])['publication_year'])

    def test_duplicates_are_review_hints_not_merges_and_years_stay_distinct(self):
        rows=[dict(doc_id='a',doc_title='01_指南（2021版）.PDF',file_sha256='h'),dict(doc_id='b',doc_title='指南(2021版)',file_sha256='h'),dict(doc_id='c',doc_title='指南(2022版)',file_sha256='other')]
        self.assertEqual(normalized_title(rows[0]['doc_title']), normalized_title(rows[1]['doc_title']))
        self.assertNotEqual(normalized_title(rows[1]['doc_title']),normalized_title(rows[2]['doc_title']))
        groups=duplicate_groups(rows)
        self.assertEqual(len(groups),2)
        self.assertTrue(all(g['doc_ids']==['a','b'] and g['status']=='pending_review' for g in groups))
