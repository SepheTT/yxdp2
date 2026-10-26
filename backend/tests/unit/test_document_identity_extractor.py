from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch
from app.services.document_identity_extractor import extract, anchors
from app.services.document_retrieval_projection_service import chunk_text_hash


def row():
    return dict(doc_id='d', doc_title='注射用头孢噻肟钠说明书', doc_type='paper', file_sha256='file',
        active_parse_run_id='p', active_retrieval_projection_id='r', active_projection_hash='h')


def chunk(text, start=0, unit='u', page=1, cid='c'):
    return dict(text=text, source_ref={'char_start':start,'char_end':start+len(text), 'source_unit_id':unit, 'page_no':page}, source_unit_id=unit,
        page_no=page, chunk_id=cid, evidence_text_hash=chunk_text_hash(text))


class ExtractorTests(unittest.TestCase):
    def test_reuse_key_covers_every_metadata_input_and_extraction_mode(self):
        base = row()
        before = extract(base, [])['extraction_key']
        self.assertEqual(extract(dict(base), [])['extraction_key'], before)
        for field, value in [('doc_type','drug_label'), ('doc_title','资料'),
                ('source_filename','2026.pdf'), ('version_label','v2'), ('effective_date','2026-10-26'),
                ('active_parse_run_id','p2'), ('active_retrieval_projection_id','r2'),
                ('active_projection_hash','h2'), ('file_sha256','f2')]:
            with self.subTest(field=field):
                self.assertNotEqual(extract({**base, field:value}, [])['extraction_key'], before)

    def test_product_is_verbatim_and_glued_headings_keep_exact_anchors(self):
        text='【药品名称】通用名称：注射用头孢噻肟钠\n商品名：示例\n【规格】2.0g 【用法用量】成人静脉给药。\n【儿童用药】需遵医嘱。\n【生产企业】企业名称：甲厂\n【批准文号】国药准字H20250001\n修订日期：2025年1月2日'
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

    def test_real_hash_format_overlap_and_multiline_heading(self):
        a='【药品名称】通用名称：盐酸示例注射液\n【用 法\n用 量】成人'
        b=a[-6:]+'静脉给药。\n【儿童用药】遵医嘱。'
        hits=[chunk(a,start=0),chunk(b,start=len(a)-6,cid='c2')]
        card=extract(row(),hits)
        dose=next(s for s in card['sections'] if s['section_name']=='用法用量')
        self.assertEqual(dose['state'],'ready')
        self.assertEqual(dose['reason_codes'],[])
        byid={h['chunk_id']:h for h in hits}
        for f in dose['fragments']:
            h=byid[f['chunk_id']]
            base=h['source_ref']['char_start']
            self.assertTrue(0 <= f['char_start']-base < f['char_end']-base <= len(h['text']))
            self.assertEqual(f['evidence_text_hash'],chunk_text_hash(h['text']))
        self.assertEqual(dose['fragments'][1]['char_start'],len(a))

    def test_locator_failures_have_specific_codes_and_never_partial_ready(self):
        mutations=[('anchor_evidence_hash_mismatch',{'evidence_text_hash':'sha256:wrong'}),
                   ('anchor_identity_missing',{'page_no':None}),
                   ('anchor_identity_mismatch',{'projection_id':'other'}),
                   ('anchor_source_ref_invalid',{'source_ref':'not-json'}),
                   ('anchor_char_range_invalid',{'source_ref':{'char_start':-1,'char_end':9}}),
                   ('anchor_identity_mismatch',{'source_ref':{'char_start':0,'char_end':10,'source_unit_id':'wrong'}})]
        for reason,changes in mutations:
            with self.subTest(reason=reason, changes=changes):
                bad=chunk('【用法用量】成人给药');bad.update(changes)
                card=extract(row(),[bad])
                dose=next(s for s in card['sections'] if s['section_name']=='用法用量')
                self.assertEqual(dose['state'],'unlocatable')
                self.assertEqual(dose['reason_codes'],[reason])
                self.assertEqual(dose['fragments'],[])
        good=chunk('【用法用量】跨页');bad=chunk('续页',unit='v',page=2,cid='c2');bad['evidence_text_hash']='wrong'
        self.assertEqual(extract(row(),[good,bad])['sections'][0]['fragments'],[])

    def test_real_product_prefix_strength_and_original_provenance(self):
        text=('【药品名称】通用名称：复方盐酸示例片\n【规格】2.0 g；100 mg（5 ml）/瓶\n'
              '【上市许可持有人】企业名称：甲公司\n【生产企业】企业名称：乙工厂\n'
              '【批准文号】100mg（5ml）/瓶：国药准字 SJ20250001\n')
        card=extract(row(),[chunk(text)])
        self.assertEqual(card['product']['marketing_authorization_holder'],'甲公司')
        self.assertEqual(card['product']['manufacturer'],'乙工厂')
        self.assertEqual(card['product']['approval_number'],'国药准字SJ20250001')
        self.assertEqual(card['product']['specifications'],['2.0g','100mg(5ml)/瓶'])
        f=card['provenance']['product.approval_number'][0]
        self.assertIn('100mg',text[f['char_start']:f['char_end']])
        f=card['provenance']['product.marketing_authorization_holder'][0]
        self.assertEqual(text[f['char_start']:f['char_end']],'企业名称：甲公司')

    def test_uncertain_products_remain_empty(self):
        text=('【药品名称】通用名称：示例片\n【批准文号】国药准字H20250001、国药准字H20250002\n'
              '【上市许可持有人】企业名称：甲公司\n名称：乙公司\n【规格】详见外包装')
        card=extract(row(),[chunk(text)])
        self.assertIsNone(card['product']['approval_number'])
        self.assertEqual(card['product']['specifications'],[])
        self.assertIn('ambiguous_approval_number',card['issues'])
        self.assertIn('invalid_specifications',card['issues'])
        self.assertIsNone(card['product']['manufacturer'])
        self.assertIsNone(card['product']['marketing_authorization_holder'])
        self.assertIn('ambiguous_marketing_authorization_holder',card['issues'])

    def test_labels_do_not_take_adverse_effects_or_comparator_drugs_as_tags(self):
        text=('【药品名称】通用名称：盐酸示例片\n【适应症】用于2型糖尿病。适应症、不适、如果症、直至疾病。\n'
              '【不良反应】高血压、心力衰竭，合用阿司匹林和奥美拉唑。')
        card=extract(row(),[chunk(text)])
        self.assertEqual(card['diseases'],['2型糖尿病'])
        self.assertEqual(card['drugs'],['盐酸示例片'])
        for field in ('diseases','drugs'):
            for name in card[field]:
                f=card['provenance'][field+'.'+name][0]
                self.assertIn(name,text[f['char_start']:f['char_end']])

    def test_no_indication_or_name_section_means_no_label_tags(self):
        card=extract(row(),[chunk('【不良反应】高血压，合用阿司匹林。')])
        self.assertEqual(card['diseases'],[])
        self.assertEqual(card['drugs'],[])
        self.assertIn('diseases_unknown',card['issues'])

    def test_guideline_title_abstract_scope_only_and_substrings_removed(self):
        r=row();r.update(doc_type='guideline',doc_title='2型糖尿病诊疗指南（2025版）')
        front='2型糖尿病诊疗指南（2025版）\n摘要：2型糖尿病及糖尿病、阿司匹林。\n关键词：糖尿病\n1 引言\n肾炎、冠心病、奥美拉唑。'
        card=extract(r,[chunk(front),chunk('高血压、高血脂、阿司匹林。',page=3,unit='v',cid='c2')])
        self.assertEqual(card['diseases'],['2型糖尿病'])
        self.assertEqual(card['drugs'],['阿司匹林'])
        self.assertEqual(card['publication_year'],2025)

    def test_tag_limits_and_unknown_title_never_use_body_ner(self):
        r=row();r.update(doc_type='guideline',doc_title='示例指南')
        text=('示例指南\n摘要：高血压、冠心病、心力衰竭、心房颤动、心肌梗死、心绞痛、动脉粥样硬化、主动脉夹层、主动脉瘤、肺动脉高压、心肌病、糖尿病、痛风。'
              '\n关键词：疾病\n正文 高血压')
        card=extract(r,[chunk(text)])
        self.assertEqual(len(card['diseases']),10)
        self.assertIn('diseases_candidates_truncated',card['issues'])
        card=extract(r,[chunk('正文：高血压，阿司匹林。')])
        self.assertEqual(card['diseases'],[])
        self.assertEqual(card['drugs'],[])

    def test_publication_front_matter_ambiguity_and_references(self):
        r=row();r.update(doc_type='guideline',doc_title='示例指南')
        text='示例指南\n出版年：2025\n出版社：示例出版社\n参考文献\n出版年：2018'
        card=extract(r,[chunk(text)])
        self.assertEqual(card['publication_year'],2025)
        self.assertEqual(card['publisher'],'示例出版社')
        card=extract(r,[chunk('示例指南\nCopyright 2025\n出版年：2024')])
        self.assertIsNone(card['publication_year'])
        self.assertIn('ambiguous_publication_year',card['issues'])
        card=extract(r,[chunk('示例指南\n参考文献\n发表年份：2020')])
        self.assertIsNone(card['publication_year'])
        self.assertIsNone(card['publisher'])

    def test_multi_strength_approvals_and_multiple_producers_are_not_single_values(self):
        text=('【批准文号】100mg/瓶：国药准字H20250001\n200mg/瓶：国药准字H20250002\n'
              '【生产企业】企业名称：甲厂\n名称：乙厂\n【成份】本品活性成份：示例盐\n化学名称：合成测试名称')
        card=extract(row(),[chunk(text)])
        self.assertIsNone(card['product']['approval_number'])
        self.assertIn('ambiguous_approval_number',card['issues'])
        self.assertIsNone(card['product']['manufacturer'])
        self.assertIn('ambiguous_manufacturer',card['issues'])
        self.assertEqual(card['product']['ingredient_qualifier'],'本品活性成份：示例盐')

    def test_spaced_brackets_share_the_splitter_product_boundaries(self):
        card=extract(row(),[chunk('[药 品 名 称]通用名称：示例片\n[规 格]2.0g\n[批 准 文 号]国药准字 H20250001\n[用 法 用 量]遵医嘱')])
        self.assertEqual(card['product']['generic_name'],'示例片')
        self.assertEqual(card['product']['specifications'],['2.0g'])
        self.assertEqual(card['product']['approval_number'],'国药准字H20250001')
        self.assertEqual(next(s for s in card['sections'] if s['section_name']=='用法用量')['state'],'ready')
