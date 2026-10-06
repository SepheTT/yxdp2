from tests.support import test_env  # noqa: F401
import hashlib
import unittest
from unittest.mock import patch
from app.services.document_identity_extractor import extract, anchors


def row():
    return dict(doc_id='d', doc_title='注射用头孢噻肟钠说明书', doc_type='paper', file_sha256='file',
        active_parse_run_id='p', active_retrieval_projection_id='r', active_projection_hash='h')


def chunk(text, start=0, unit='u', page=1, cid='c'):
    return dict(text=text, source_ref={'char_start':start,'char_end':start+len(text)}, source_unit_id=unit,
        page_no=page, chunk_id=cid, evidence_text_hash=hashlib.sha256(text.encode()).hexdigest())


class ExtractorTests(unittest.TestCase):
    def test_product_is_verbatim_and_glued_headings_keep_exact_anchors(self):
        text='【药品名称】通用名称：注射用头孢噻肟钠\n商品名：示例\n【规格】2.0g 【用法用量】成人静脉给药。\n【儿童用药】需遵医嘱。\n【生产企业】企业名称：甲厂\n【批准文号】国药准字H000\n修订日期：2025年1月2日'
        with patch('app.retrieval.linearrag.medical_ner._optional_spacy_ner', side_effect=AssertionError('must stay deterministic')):
            card=extract(row(), [chunk(text)])
        self.assertEqual(card['proposed_changes']['doc_type'], 'drug_label')
        self.assertEqual(card['product']['generic_name'], '注射用头孢噻肟钠')
        self.assertEqual(card['product']['dosage_form'], '注射用')
        self.assertEqual(card['product']['manufacturer'], '甲厂')
        self.assertEqual(card['product']['specifications'], ['2.0g'])
        self.assertEqual(card['product']['revision_date'], '2025年1月2日')
        self.assertIsNone(card['publication_year'])
        dose=next(s for s in card['sections'] if s['section_name']=='用法用量')
        self.assertEqual(dose['state'], 'ready')
        f=dose['fragments'][0]
        self.assertTrue(text[f['char_start']:f['char_end']].startswith('【用法用量】'))
        self.assertEqual(next(s for s in card['sections'] if s['section_name']=='禁忌')['state'], 'missing')

    def test_cross_page_fragments_are_offsets_in_each_source_unit(self):
        a='【用法用量】跨页章节'; b='继续。\n【儿童用药】儿童段'
        card=extract(row(), [chunk(a,start=10),chunk(b,start=30,unit='v',page=2,cid='c2')])
        dose=next(s for s in card['sections'] if s['section_name']=='用法用量')
        self.assertEqual([f['page_no'] for f in dose['fragments']], [1,2])
        self.assertEqual([f['char_start'] for f in dose['fragments']], [10,30])

    def test_unreliable_order_and_corrupt_hash_are_not_ready(self):
        a=chunk('【用法用量】一',start=0)
        b=chunk('二',start=99,cid='c2')
        card=extract(row(),[a,b])
        self.assertIn('label_order_unreliable',card['issues'])
        self.assertTrue(all(s['state']=='unlocatable' for s in card['sections']))
        a['evidence_text_hash']='wrong'
        card=extract(row(),[a])
        self.assertEqual(card['sections'][0]['state'],'unlocatable')

    def test_missing_source_no_guess_and_english_population_not_pediatric(self):
        r=row();r['active_parse_run_id']=None
        self.assertEqual(extract(r,[])['issues'],['canonical_source_unavailable'])
        card=extract(row(),[chunk('DOSAGE AND ADMINISTRATION\nTake daily\nUSE IN SPECIFIC POPULATIONS\nPopulation notes')])
        self.assertEqual(next(s for s in card['sections'] if s['section_name']=='儿童用药')['state'],'missing')
        self.assertIsNone(card['product']['manufacturer'])

    def test_ambiguity_stays_unknown_and_salt_is_not_collapsed(self):
        text='【药品名称】通用名称：复方盐酸某药片\n【生产企业】企业名称：甲厂\n企业名称：乙厂\n【规格】5mg；10mg'
        card=extract(row(),[chunk(text)])
        self.assertEqual(card['product']['generic_name'],'复方盐酸某药片')
        self.assertIsNone(card['product']['manufacturer'])
        self.assertIn('ambiguous_manufacturer',card['issues'])
        self.assertEqual(card['product']['specifications'],['5mg','10mg'])
