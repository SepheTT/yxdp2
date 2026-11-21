from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch
from app.services.document_identity_extractor import extract, anchors, clean_product
from app.services import document_identity_service
from app.services.document_retrieval_projection_service import chunk_text_hash


def row():
    return dict(doc_id='d', doc_title='注射用头孢噻肟钠说明书', doc_type='paper', file_sha256='file',
        active_parse_run_id='p', active_retrieval_projection_id='r', active_projection_hash='h')


def chunk(text, start=0, unit='u', page=1, cid='c'):
    return dict(text=text, source_ref={'char_start':start,'char_end':start+len(text), 'source_unit_id':unit, 'page_no':page,
        'window_count':1}, source_unit_id=unit, page_no=page, chunk_id=cid, evidence_text_hash=chunk_text_hash(text))


class ExtractorTests(unittest.TestCase):
    def test_activation_keeps_legacy_draft_consumers_without_read_only_enrichment(self):
        from app.services import label_qa_source_service as qa_labels
        from app.services.material_blocks import label_catalog
        sample = dict(row(), doc_type="drug_label", identity_card_revision=2)
        windows = [chunk("通用名称：头孞噻肟钠注射液", cid="one"),
                   chunk("【生产企业】某厂", cid="next", start=999)]
        legacy = extract(sample, windows)
        self.assertEqual(legacy["extractor_version"], "document_identity/v8")
        self.assertIsNone(legacy["product"]["generic_name"])
        self.assertTrue(extract(sample, windows, read_only_enrichment=True)["product"]["generic_name"])
        writes = []
        def extract_on_activation(conn, doc_id, **kwargs):
            writes.append(document_identity_service.generate_candidate(conn, doc_id, row=sample))
        with patch.object(document_identity_service, "load_document", return_value=sample), \
             patch.object(document_identity_service, "protected_from_automatic_extraction", return_value=False), \
             patch.object(document_identity_service, "mutate", side_effect=extract_on_activation), \
             patch("app.services.document_identity_extractor.load_identity_windows", return_value=windows), \
             patch("app.core.config.get_settings", return_value=type("Settings", (), {
                 "source_qa_field_identity_enabled": False})()):
            from unittest.mock import MagicMock
            document_identity_service.refresh_after_activation(MagicMock(), "d")
        after, = writes
        self.assertEqual(after["extraction_key"], legacy["extraction_key"])
        self.assertEqual(after["product"], legacy["product"])
        for draft in (legacy, after):
            with patch.object(qa_labels, "fetch_all", return_value=[{**sample, "identity_card_draft_json": draft}]), \
                 patch.object(label_catalog, "qualifies", return_value="label_unconfirmed"):
                self.assertEqual(qa_labels._hospital_sources(None, [{"doc_id": "d", "text": "原文"}], ["用法用量"]),
                                 (set(), {}))
            self.assertTrue(label_catalog.identities_complete([{"product": draft["product"]}],
                                                               {"name": "头孞噻肟钠注射液"}))

    def test_order_failure_recovers_only_hash_verified_explicit_fields(self):
        a = chunk(r'通用名称：\omega-3 示例乳剂' + '\n商品名：样品\n【规格】\n\n10mg\n【批准文号】国药准字H20250001',
                  cid='explicit')
        b = chunk('【生产企业】甲厂\n【上市许可持有人】甲持有人', start=1000, cid='second')
        c = chunk('名称：乙厂\n【规格】', start=2000, cid='bare')
        d = chunk('99mg\n【生产企业】伪造厂家', start=3000, cid='wrong-hash')
        d['evidence_text_hash'] = 'wrong'
        e = chunk('【生产企业】不可完整验证的厂家', start=4000, cid='multiple')
        e['source_ref']['window_count'] = 2
        card = extract(row(), [a, b, c, d, e], read_only_enrichment=True)
        self.assertIn('label_order_unreliable', card['issues'])
        self.assertTrue(all(section['state'] == 'unlocatable' for section in card['sections']))
        self.assertEqual(card['product']['manufacturer'], '甲厂')
        self.assertEqual(card['product']['marketing_authorization_holder'], '甲持有人')
        self.assertEqual(card['product']['approval_number'], '国药准字H20250001')
        self.assertEqual(card['product']['brand_name'], '样品')
        self.assertEqual(card['product']['specifications'], ['10mg'])
        self.assertIn(r'\omega-3', card['product_original']['generic_name'])
        self.assertEqual(card['product_comparison']['generic_name'], 'ω-3 示例乳剂')
        without_strength = chunk('【规格】', cid='empty')
        not_adjacent = chunk('10mg\n名称：甲厂', cid='another', start=999)
        other = extract(row(), [without_strength, not_adjacent], read_only_enrichment=True)
        self.assertEqual(other['product']['specifications'], [])
        self.assertIsNone(other['product']['manufacturer'])

    def test_order_failure_with_disagreeing_windows_marks_field_ambiguous(self):
        fragments = [chunk('【生产企业】甲厂', cid='first'),
                     chunk('【生产企业】乙厂', cid='second', start=999)]
        card = extract(row(), fragments, read_only_enrichment=True)
        self.assertIsNone(card['product']['manufacturer'])
        self.assertIn('ambiguous_manufacturer', card['issues'])

    def test_automatic_extraction_protects_manual_actions_and_rename_invalidates_only_title_basis(self):
        sample = dict(row(), identity_card_revision=2, source_filename='新名字.pdf')
        old = {'filename_at_extraction': '旧名字.pdf', 'provenance': {
            'product.generic_name': {'source': 'filename', 'value': '旧名字.pdf'},
            'product.manufacturer': [{'page_no': 1}], 'product.approval_number': {'manual_basis': '已核'}}}
        self.assertEqual(document_identity_service.stale_filename_fields(old, sample), ['product.generic_name'])
        with patch.object(document_identity_service, 'load_document', return_value=sample), \
                patch.object(document_identity_service, 'fetch_one', side_effect=[None, {'exists': 1}]) as query, \
                patch.object(document_identity_service, 'view', return_value={'revision': 2}), \
                patch.object(document_identity_service, 'generate_candidate') as generate:
            state = document_identity_service.mutate(None, 'd', action='extract', actor='system',
                                                       expected_revision=2, operation_id='extract')
        self.assertEqual(state['revision'], 2)
        for event in ('precheck', 'batch_doc_type', 'edit'):
            self.assertIn(event, query.call_args.args[1])
        generate.assert_not_called()
        sample['identity_card_draft_json'] = old
        with patch.object(document_identity_service, 'load_document', return_value=sample), \
                patch.object(document_identity_service, 'fetch_one', return_value=None), \
                patch.object(document_identity_service, 'file_matches', return_value=True):
            with self.assertRaisesRegex(document_identity_service.IdentityError, 'IDENTITY_FILENAME_CHANGED'):
                document_identity_service.mutate(None, 'd', action='confirm', actor='admin',
                                                 expected_revision=2, operation_id='confirm', reason='核对')

    def test_real_multi_strength_fields_preserve_all_readable_items(self):
        cases = (
            ('1c7127f5', [
                r'0.75g(C_{25}H_{27}N_{9}O_{8}S_{2}0.5g与C_{8}H_{11}NO_{5}S0.25g)',
                r'1.5g\left(\mathrm{C}_{25}\mathrm{H}_{27}\mathrm{N}_{9}\mathrm{O}_{8}\mathrm{S}_{2}\right.1.0g 与C_{8}H_{11}NO_{5}S0.5g',
                r'3.0g(C_{25}H_{27}N_{9}O_{8}S_{2}2.0g与C_{8}H_{11}NO_{5}S1.0g)',
            ], [
                '0.75g(C₂₅H₂₇N₉O₈S₂0.5g与C₈H₁₁NO₅S0.25g)',
                '1.5g(C₂₅H₂₇N₉O₈S₂1.0g 与C₈H₁₁NO₅S0.5g',
                '3.0g(C₂₅H₂₇N₉O₈S₂2.0g与C₈H₁₁NO₅S1.0g)',
            ]),
            ('f35ccaa4', [
                r'10ml:门冬氨酸钾1.712g(按C_{4}H_{6}KNO_{4}计)',
                r'{20}\mathrm{{ml}}:门冬氨酸钾3.424g(按{\mathrm{C}}_{4}{\mathrm{H}}_{6}{\mathrm{{KNO}}}_{4}计)',
            ], [
                '10ml:门冬氨酸钾1.712g(按C₄H₆KNO₄计)',
                '20ml:门冬氨酸钾3.424g(按C₄H₆KNO₄计)',
            ]),
        )
        for doc_id, items, expected in cases:
            for separator in ('\n', '；'):
                with self.subTest(doc_id=doc_id, separator=separator):
                    raw = separator.join(items)
                    self.assertEqual(clean_product('specifications', raw), expected)
                    text = '【规格】'+raw+'\n【生产企业】甲厂'
                    card = extract(row(), [chunk(text)])
                    self.assertEqual(card['product']['specifications'], expected)
                    anchor = card['provenance']['product.specifications'][0]
                    self.assertEqual(text[anchor['char_start']:anchor['char_end']].strip(), raw)

    def test_formula_residue_skips_only_its_item_in_either_order(self):
        bad_items = (r'10mg(\unknown{abc})', r'10mg(\frac{1}{2})',
                     r'10mg(\mathrm{C_{14})', r'10mg(C_{})', r'10mg(C_ {})',
                     '10mg images/415993de873b99b4f08b905658e92b5d6e50c57ba98e85d405e97d8d26664510.jpg',
                     r'10mg(C_{2 2})', r'10mg(x^{1 0})')
        for bad in bad_items:
            for separator in ('\n', ';'):
                for items in ((bad, '5mg'), ('5mg', bad)):
                    with self.subTest(items=items, separator=separator):
                        raw = separator.join(items)
                        self.assertIsNone(clean_product('specifications', bad))
                        self.assertEqual(clean_product('specifications', raw), ['5mg'])
                        card = extract(row(), [chunk('【规格】'+raw+'\n【生产企业】甲厂')])
                        self.assertEqual(card['product']['specifications'], ['5mg'])

    def test_chapter_pollution_still_rejects_field_even_on_an_unclean_formula(self):
        for pollution in ('国药准字H20250001', '企业名称：某厂', '地址：某地', '电话：123',
                          '适应症：示例', '用法：每日一次', '<b>10mg</b>', '见外包装'):
            for items in (('5mg', r'10mg(\unknown{abc}) '+pollution),
                          (r'10mg(\unknown{abc}) '+pollution, '5mg')):
                with self.subTest(items=items):
                    raw = ';'.join(items)
                    self.assertIsNone(clean_product('specifications', raw))
                    card = extract(row(), [chunk('【规格】'+raw+'\n【生产企业】甲厂')])
                    self.assertEqual(card['product']['specifications'], [])
                    self.assertIn('invalid_specifications', card['issues'])

    def test_ocr_semicolon_only_after_known_product_labels_and_keeps_source(self):
        for separator in (';', '；'):
            with self.subTest(separator=separator):
                text = ('【药品名称】通用名称'+separator+'盐酸甲氧氯普胺注射液\n商品名'+separator+'示例\n'
                        '【生产企业】企业名称'+separator+'上海禾丰制药有限公司\n'
                        '【上市许可持有人】上市许可持有人'+separator+'示例公司\n【规格】2ml:10mg')
                card = extract(row(), [chunk(text)])
                self.assertEqual(card['product']['manufacturer'], '上海禾丰制药有限公司')
                self.assertEqual(card['product']['marketing_authorization_holder'], '示例公司')
                self.assertEqual(card['product']['generic_name'], '盐酸甲氧氯普胺注射液')
                self.assertEqual(card['product']['brand_name'], '示例')
                self.assertEqual(card['product']['specifications'], ['2ml:10mg'])
                anchor = card['provenance']['product.manufacturer'][0]
                self.assertEqual(text[anchor['char_start']:anchor['char_end']],
                                 '企业名称'+separator+'上海禾丰制药有限公司')
        for label in ('企业名称', '生产企业', '名称', '上市许可持有人', '通用名称', '商品名称', '商品名'):
            self.assertEqual(clean_product('manufacturer', label+'；示例公司'), '示例公司')
        self.assertEqual(clean_product('manufacturer', '示例；公司'), '示例；公司')

    def test_common_strengths_and_ocr_line_wraps(self):
        cases = {
            '2ml:10mg': ['2ml:10mg'], '1ml：25mg': ['1ml：25mg'],
            '5ml:37.5mg（按 C14H22ClN3O2 计）': ['5ml:37.5mg(按 C14H22ClN3O2 计)'],
            '0.5g': ['0.5g'], '10mg×24片': ['10mg×24片'],
            '2ml:10mg\n（按C14H22ClN3O2计）': ['2ml:10mg(按C14H22ClN3O2计)'],
            '5ml:37.5mg（按 C14H22ClN3O2\n计）': ['5ml:37.5mg(按 C14H22ClN3O2 计)'],
            '2ml：\n10mg': ['2ml：10mg'],
            '0.5g\n\n1g；': ['0.5g', '1g'],
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(clean_product('specifications', raw), expected)
                card = extract(row(), [chunk('【规格】'+raw+'\n【生产企业】甲厂')])
                self.assertEqual(card['product']['specifications'], expected)
                self.assertNotIn('invalid_specifications', card['issues'])

    def test_narrative_and_other_fields_are_not_strengths(self):
        for raw in ('详见外包装', '2ml:10mg\n地址：某地', '2ml:10mg 国药准字H20250001',
                    '2ml:10mg；企业名称：某厂',
                    '2ml:10mg\n按医嘱使用', '<b>2ml:10mg</b>', '5mg\n规格如下'):
            with self.subTest(raw=raw):
                self.assertIsNone(clean_product('specifications', raw))

    def test_real_ocr_specification_samples_keep_original_anchors(self):
        cases = {
            r'2 \mathrm{ml}: 10 \mathrm{mg}': ['2ml:10mg'],
            r'20\mu \mathrm{g}(9000\mathrm{U})': ['20μg(9000U)'],
            r'乌美溴铵（以乌美铵计）62.5\mug 与三苯乙酸维兰特罗（以维兰特罗计）25\mu g':
                ['乌美溴铵(以乌美铵计)62.5μg 与三苯乙酸维兰特罗(以维兰特罗计)25μg'],
            '50万单位': ['50万单位'], '50万U': ['50万U'], '50万IU': ['50万IU'],
            r'$2 \rm{~ m L}: 10 \text{mg}$': ['2mL:10mg'],
            r'0.5\mathrm{g}（按 $C_{10}H_{20}FN_{3}O_{4}$计）': ['0.5g(按 C₁₀H₂₀FN₃O₄计)'],
            r'10\mathrm{mg}/\mathrm{mL}（按 C^{14}H_{22}ClN_{3}O_{2}计）': ['10mg/mL(按 C¹⁴H₂₂ClN₃O₂计)'],
            r'2ml:10mg(按 $C_{14}H_{22}ClN_{3}O_{2}$计)'+'\n表格行：':
                ['2ml:10mg(按 C₁₄H₂₂ClN₃O₂计)'],
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(clean_product('specifications', raw), expected)
                text = '【规格】'+raw+'\n【生产企业】企业名称；上海禾丰制药有限公司'
                card = extract(row(), [chunk(text)])
                self.assertEqual(card['product']['specifications'], expected)
                self.assertNotIn('invalid_specifications', card['issues'])
                anchor = card['provenance']['product.specifications'][0]
                self.assertEqual(text[anchor['char_start']:anchor['char_end']].strip(), raw)

    def test_compound_preparation_and_legacy_narrative_behavior_are_preserved(self):
        compound = '本品为复方制剂，每袋含：聚乙二醇 4000 64g，硫酸钠 5.7g，氯化钠 1.46g'
        self.assertEqual(clean_product('specifications', compound), [compound])
        # Roll back the unapproved opening-word filter, including its former negatives.
        for raw in ('每次10mg，每日两次', '本品含10mg，用于治疗', '每日5mg', '一次10mg', '口服5mg'):
            with self.subTest(raw=raw):
                self.assertEqual(clean_product('specifications', raw), [raw])

    def test_only_empty_platform_table_markers_are_ignored(self):
        for marker in ('表格行：', '表题：', '表注：'):
            with self.subTest(marker=marker):
                self.assertEqual(clean_product('specifications', '2ml:10mg\n'+marker), ['2ml:10mg'])
                self.assertEqual(clean_product('specifications', '2ml:10mg\n'+marker+'50mg'),
                                 ['2ml:10mg', marker+'50mg'])
                self.assertIsNone(clean_product('specifications', '2ml:10mg\n'+marker+'不含规格单位'))
                self.assertIsNone(clean_product('specifications', marker))

    def test_swallowed_sections_and_pollution_still_reject_the_entire_specification(self):
        for raw in ('50mg\n米格列醇每次于正餐开始时服用，需遵医嘱',
                    r'0.5g（按C_{10}H_{20}FN_{3}O_{4}计'+'\n1. 医院获得性肺炎',
                    '2ml:10mg\n表格行：\n1. 医院获得性肺炎',
                    r'2\mathrm{ml}:10\mathrm{mg}'+'\n用法用量：每次10mg',
                    r'2\mathrm{ml}:10\mathrm{mg} > 5mg',
                    r'2\mathrm{ml}:10\mathrm{mg} < 5mg'):
            with self.subTest(raw=raw):
                self.assertIsNone(clean_product('specifications', raw))
                card = extract(row(), [chunk('【规格】'+raw+'\n【生产企业】甲厂')])
                self.assertEqual(card['product']['specifications'], [])
                self.assertIn('invalid_specifications', card['issues'])

    def test_formula_scripts_nested_wrappers_and_quantities_preserve_source_meaning(self):
        cases = {
            r'1.35 \times 10^{8}IU(3.0mg):1.0ml': ['1.35 × 10⁸IU(3.0mg):1.0ml'],
            r'10^{8}IU': ['10⁸IU'],
            r'10^8IU': ['10⁸IU'],
            r'10^{-1}g': ['10⁻¹g'],
            r'10^{−1}g': ['10⁻¹g'],
            r'0.75g(C_{25}H_{27}N_{9}O_{8}S_{2}0.5g)': ['0.75g(C₂₅H₂₇N₉O₈S₂0.5g)'],
            r'2ml:10mg(按\mathrm{C_{14}H_{22}ClN_3O_2 \cdot HCl}计)':
                ['2ml:10mg(按C₁₄H₂₂ClN₃O₂ · HCl计)'],
            r'按\mathrm{C_{14}H_{26}N_4O_{11}P_2}计(1)2ml:10mg':
                ['按C₁₄H₂₆N₄O₁₁P₂计(1)2ml:10mg'],
            r'2\mathrm{\text{ml}}:10\rm{\mathrm{mg}}': ['2ml:10mg'],
            r'10mg(C_{max}, x^{max})': ['10mg(C_(max), x^(max))'],
            r'10mg(C_12, x^-2, x^{+3}, x^{1.5})': ['10mg(C₁₂, x⁻², x⁺³, x^(1.5))'],
            r'5\%（\sim 10mg, \geq 2mg, \leq 20mg, \pm 1mg）':
                ['5%(～ 10mg, ≥ 2mg, ≤ 20mg, ± 1mg)'],
            r'10mg(\ge 2mg, \le 20mg)': ['10mg(≥ 2mg, ≤ 20mg)'],
            '5mg(按C_{14}H_{22}\nN_3O_2计)': ['5mg(按C₁₄H₂₂N₃O₂计)'],
            '10mg({C14})': ['10mg(C14)'],
            r'10mg({C}_{14}, x^ {8}, C_ {max})': ['10mg(C₁₄, x⁸, C_(max))'],
            r'{10}mg\left[10^{-1}g\right]': ['10mg[10⁻¹g]'],
            '0.1g(以C₂₀H₂₁N₂NaO₇S·4H₂O计)。': ['0.1g(以C₂₀H₂₁N₂NaO₇S·4H₂O计)。'],
            '按C₁₆H₂₃N₆O₆S^(·)计,500mg。': ['按C₁₆H₂₃N₆O₆S^(·)计,500mg。'],
            '按C₂₀H₂₀N₁/D_(x)计(1)1mg(2)2mg(3)5mg': ['按C₂₀H₂₀N₁/D_(x)计(1)1mg(2)2mg(3)5mg'],
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(clean_product('specifications', raw), expected)
                text = '【规格】'+raw+'\n【生产企业】甲厂'
                card = extract(row(), [chunk(text)])
                self.assertEqual(card['product']['specifications'], expected)
                anchor = card['provenance']['product.specifications'][0]
                self.assertEqual(text[anchor['char_start']:anchor['char_end']].strip(), raw)

    def test_unresolved_formula_markup_rejects_single_item_field(self):
        cases = (r'10mg(\unknown{abc})', r'10mg(\frac{1}{2})', r'10mg(\mathrm{C_{14})',
                 r'10mg(\unhandled)', r'10mg(C_{})')
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertIsNone(clean_product('specifications', raw))
                card = extract(row(), [chunk('【规格】'+raw+'\n【生产企业】甲厂')])
                self.assertEqual(card['product']['specifications'], [])
                self.assertIn('invalid_specifications', card['issues'])

    def test_ocr_image_path_residue_rejects_single_item_field(self):
        cases = (
            r'2 0 0 \mathrm{mg} (\text {按} \mathrm{C} _ {2 2} \mathrm{H} _ {1 7} \mathrm{F} _ {2} \mathrm{N} _ {5} \mathrm{OS} \text {计})lateximages/82db9be3ee593e58c05ee5c5',
            '10mg(C₁₉H₁₉N₃O₅S)lateximages/048348bebb8d14f02faff8e13f7541a56e7a07ea4ad4c2cf2ed413d2d3e6a2b8.jpg',
            '10mg images/415993de873b99b4f08b905658e92b5d6e50c57ba98e85d405e97d8d26664510.jpg',
            '10mg lateximages/82db9be3ee593e58c05ee5c5',
        )
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertIsNone(clean_product('specifications', raw))
                card = extract(row(), [chunk('【规格】'+raw+'\n【生产企业】甲厂')])
                self.assertEqual(card['product']['specifications'], [])
                self.assertIn('invalid_specifications', card['issues'])

    def test_ocr_split_numeric_scripts_reject_without_guessing_digits(self):
        for raw in (r'10mg(C_{2 2})', r'10mg(x^{1 0})',
                    '10mg(C_(2 2), x^(1 0))', '10mg(C_{1 7})'):
            with self.subTest(raw=raw):
                self.assertIsNone(clean_product('specifications', raw))
                card = extract(row(), [chunk('【规格】'+raw+'\n【生产企业】甲厂')])
                self.assertEqual(card['product']['specifications'], [])
                self.assertIn('invalid_specifications', card['issues'])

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
