"""Drug labels named as "<product>（<maker or brand>）" for uploads titled "<product>-<maker>-<strength>"."""
import unittest

from app.services.agent_composable_delivery_service import clarification_text, freeze_delivery_requirement

LIBRARY = {
    'warfarin': '华法林钠片-上海上药信谊药厂有限公司-2.5mg.pdf',
    'amox': '阿莫西林胶囊-石药集团-0.25g.pdf',
    'amoxclav': '阿莫西林克拉维酸钾胶囊-某制药有限公司-0.375g.pdf',
    'calcitriol': '骨化三醇软胶囊-四川国为制药有限公司-0.25ug.pdf',
    'alfacalcidol': '阿法骨化醇软胶囊-依安凡-0.25ug.pdf',
    'peg': '长松聚乙二醇4000散-重庆华森制药股份有限公司-10g.pdf',
    'pegiii': '复方聚乙二醇电解质散(III)山东鲁盛制药有限公司-73.59g.pdf',
    'zopiclone': '佐匹克隆-广东华润顺峰药业有限公司7.5mg.pdf',
    'anisodamine': '氢溴酸山莶苷碱片-成一制药-5mg.pdf',
    'ningmi1': '宁泌泰胶囊-贵阳新天药业有限公司-0.38g.pdf',
    'ningmi2': '宁泌泰胶囊-贵阳新天药业股份有限公司-0.38g.pdf',
    'guideline': '指导原则-抗菌药物临床应用指导原则（2015年版）.pdf',
    'paclitaxel': '注射用紫杉醇（白蛋白结合型）-齐鲁制药（海南）-100mg.pdf',
    'peg-other': '聚乙二醇4000散-博福益普生（天津）制药有限公司-10g.pdf',
}
DOCS = [{'source_document_id': k, 'document_title': v} for k, v in LIBRARY.items()]


class LabelTargetLockTests(unittest.TestCase):
    QUESTION = '请写出依折麦布片（湖南方盛制药）的执行标准、批准文号和有效期。'
    DOC = {'source_document_id': '285fb7ec', 'document_title': '依折麦布片-湖南方盛制药股份有限公司-10mg.pdf'}
    TYPO = {'source_document_id': 'c6bad0d3', 'document_title': '依拆麦布片-湖南方盛制药股份有限公司-10mg.pdf'}

    @classmethod
    def large_scope(cls):
        # Target is last: exercise the whole authorized scope, beyond 1000.
        return [dict(source_document_id=f'other-{i}', document_title=(
            f'样品{i}片-测试制药有限公司-10mg.pdf' if i % 2 else f'资料{i}临床指南.pdf'))
            for i in range(1180)] + [dict(cls.DOC)]

    def test_original_question_and_unique_name_variants(self):
        for question in [self.QUESTION, '请写出依折麦布（湖南方盛制药）的有效期。',
                         '请写出依折麦布的有效期。', '湖南方盛制药的依折麦布片的有效期？',
                         '请写出湖南方盛制药依折麦布片的有效期。',
                         '告诉我依折麦布片的有效期。', '帮我查一下依折麦布片的有效期。',
                         '给出依折麦布片的有效期。', '查一下依折麦布片的有效期。',
                         '写一下依折麦布片的有效期。', '帮我看看依折麦布片的有效期。',
                         '依折麦布片的有效期。', '我想知道湖南方盛制药的依折麦布片的有效期。',
                         '湖南方盛的依折麦布的有效期？', '请写出《依折麦布（湖南方盛制药）》的有效期。']:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, [self.DOC, self.TYPO])
                self.assertEqual(['285fb7ec'], result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])

    def test_large_scope_and_history_do_not_hide_current_name(self):
        result = freeze_delivery_requirement(self.QUESTION, self.large_scope(), [
            {'role': 'user', 'content': '依折麦布片说明书中【禁忌】列出了哪些禁用情形？'},
            {'role': 'assistant', 'content': '上一轮回答'},
        ])
        self.assertEqual(['285fb7ec'], result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])
        self.assertEqual('explanation', result['mode'])

    def test_maker_before_product_filters_other_makers(self):
        other = {'source_document_id': 'other-maker', 'document_title': '依折麦布片-其他制药有限公司-10mg.pdf'}
        for question in ['湖南方盛制药的依折麦布片的有效期？', '湖南方盛制药依折麦布的有效期？',
                         '我想知道湖南方盛制药的依折麦布片的有效期？',
                         '帮我看看湖南方盛的依折麦布的有效期？']:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, [other, self.DOC])
                self.assertEqual(['285fb7ec'], result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])

    def test_omitted_form_does_not_choose_between_makers_or_forms(self):
        for title, question in [
            ('依折麦布片-其他制药有限公司-10mg.pdf', '依折麦布的有效期？'),
            ('依折麦布胶囊-湖南方盛制药股份有限公司-10mg.pdf', '依折麦布（湖南方盛制药）的有效期？'),
        ]:
            with self.subTest(title=title):
                result = freeze_delivery_requirement(question, [self.DOC, dict(source_document_id='other', document_title=title)])
                self.assertEqual([], result['target_document_ids'])
                self.assertTrue(result['needs_clarification'])
                self.assertEqual({'285fb7ec', 'other'}, {c['document_id'] for c in result['title_candidates']})

    def test_exact_product_without_maker_keeps_existing_multi_source_scope(self):
        other = dict(source_document_id='other', document_title='依折麦布片-其他制药有限公司-10mg.pdf')
        result = freeze_delivery_requirement('依折麦布片的有效期？', [self.DOC, other])
        self.assertEqual(['285fb7ec', 'other'], result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])

    def test_conflicting_makers_do_not_fall_back_to_available_label(self):
        for question in ['依折麦布片（其他制药）的有效期？', '其他制药的依折麦布片有效期？',
                         '其他制药的依折麦布的有效期？',
                         '我想知道其他制药有限公司的依折麦布片的有效期？',
                         '湖南方盛制药的依折麦布片（其他制药）的有效期？']:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, [self.DOC])
                self.assertEqual([], result['target_document_ids'])
                self.assertTrue(result['needs_clarification'])

    def test_typo_and_longer_drug_names_are_not_fuzzy_matches(self):
        for question, docs in [(self.QUESTION, [self.TYPO]),
                               ('请写出依折麦布胶囊的有效期。', [self.DOC])]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, docs)
                self.assertEqual([], result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])


class ProductBoundaryVocabularyTests(unittest.TestCase):
    NACL = dict(source_document_id='nacl', document_title='氯化钠注射液-某药业-10ml.pdf')
    GLUCOSE_NACL = dict(source_document_id='glucose-nacl', document_title='葡萄糖氯化钠注射液-某药业-10ml.pdf')

    def assert_targets(self, question, docs, expected, **kwargs):
        result = freeze_delivery_requirement(question, docs, **kwargs)
        self.assertEqual(expected, result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])

    def test_maximal_product_wins_and_separate_plain_mention_survives(self):
        docs = [self.NACL, self.GLUCOSE_NACL]
        self.assert_targets('告诉我葡萄糖氯化钠注射液的规格？', docs, ['glucose-nacl'])
        self.assert_targets('氯化钠注射液的规格？', docs, ['nacl'])
        self.assert_targets('葡萄糖氯化钠注射液和氯化钠注射液的规格？', docs, ['nacl', 'glucose-nacl'])

    def test_unknown_chemical_component_is_not_plain_saline(self):
        for question in ['葡萄糖氯化钠注射液的规格？', '请介绍葡萄糖氯化钠注射液（某药业）的用法？',
                         '告诉我麦芽糖氯化钠注射液的规格？']:
            with self.subTest(question=question):
                self.assert_targets(question, [self.NACL], [])
        self.assert_targets('告诉我氯化钠注射液的规格？', [self.NACL], ['nacl'])
        # This bounded heuristic cannot distinguish an unpunctuated condition
        # from a chemical component. Fix the conservative false rejection too.
        self.assert_targets('低血糖依折麦布片能用吗？', [LabelTargetLockTests.DOC], [])

    def test_components_are_learned_across_products_and_dosage_forms(self):
        # P's stem ends in Q's stem, while neither complete product suffix does.
        docs = [dict(source_document_id='base', document_title='某乙胶囊-厂家制药.pdf'),
                dict(source_document_id='compound', document_title='复方某乙片-厂家制药.pdf'),
                LabelTargetLockTests.DOC]
        for name in ['依折麦布片', '依折麦布（湖南方盛制药）']:
            with self.subTest(name=name):
                self.assert_targets(f'请写出复方{name}的有效期。', docs, [])
                self.assert_targets(f'请写出{name}的有效期。', docs, ['285fb7ec'])
        self.assert_targets('复方某乙片的有效期？', docs, ['compound'])

    def test_full_product_suffix_teaches_a_component(self):
        docs = [dict(source_document_id='plain', document_title='某乙片-厂家制药.pdf'),
                dict(source_document_id='long', document_title='甲乙某乙片-厂家制药.pdf'),
                LabelTargetLockTests.DOC]
        self.assert_targets('甲乙依折麦布片的有效期？', docs, [])

    def test_salt_and_ester_components_come_from_title_morphology(self):
        from app.services.agent_composable_delivery_service import _product_prefixes
        products = {'盐酸氨溴索片', '马来酸氯苯那敏片', '醋酸酯某乙片', '氯化钠注射液'}
        prefixes = _product_prefixes(products)
        self.assertTrue({'盐酸', '马来酸', '醋酸酯'} <= set(prefixes))
        self.assertNotIn('硫酸', prefixes)
        docs = [self.NACL] + [dict(source_document_id=p, document_title=p + '-厂家制药.pdf') for p in products]
        for prefix in ['盐酸', '马来酸', '醋酸酯']:
            with self.subTest(prefix=prefix):
                self.assert_targets(prefix + '氯化钠注射液的规格？', docs, [])

    def test_unselected_or_unreadable_titles_cannot_teach_components(self):
        doc = LabelTargetLockTests.DOC
        witness = dict(source_document_id='long', document_title='甲乙依折麦布片-厂家制药.pdf')
        question = '甲乙依折麦布片的有效期？'
        self.assert_targets(question, [doc], ['285fb7ec'], title_aliases={witness['document_title']: ['unreadable']})
        self.assert_targets(question, [doc, witness], ['285fb7ec'], selected_document_ids=['285fb7ec'])

    def test_unlearned_nonchemical_prefix_risk_is_explicit(self):
        # No lexical evidence distinguishes these from arbitrary request prose.
        # Do not bring back the verb whitelist to make them pass by accident.
        for question, doc, expected in [
            ('请问浓氯化钠注射液的规格？', self.NACL, ['nacl']),
            ('请写出复方依折麦布片的有效期。', LabelTargetLockTests.DOC, ['285fb7ec']),
            ('请写出复方依折麦布（湖南方盛制药）的有效期。', LabelTargetLockTests.DOC, ['285fb7ec']),
        ]:
            with self.subTest(question=question):
                self.assert_targets(question, [doc], expected)
        # The same prefix is rejected once another scoped pair teaches it.
        docs = [self.NACL, dict(source_document_id='plain', document_title='某某乙片-厂家制药.pdf'),
                dict(source_document_id='concentrated', document_title='浓某某乙片-厂家制药.pdf')]
        self.assert_targets('请问浓氯化钠注射液的规格？', docs, [])


def resolve(question, selected=None):
    return freeze_delivery_requirement(question, DOCS, selected_document_ids=selected)


class QuotedLabelTitleTests(unittest.TestCase):
    def test_product_with_maker_or_brand_resolves_to_that_label(self):
        for question, expected in [
            ('请依据《华法林钠片（上药信谊）》说明书回答：性状？', ['warfarin']),
            ('请依据《骨化三醇软胶囊（四川国为）》说明书回答：阿法骨化醇软胶囊的适应症有哪些？', ['calcitriol']),
            ('请依据《聚乙二醇4000散（长松，重庆华森）》说明书回答：剂量？', ['peg']),
            ('请依据《佐匹克隆片（华润顺峰）》说明书回答：贮藏？', ['zopiclone']),
            ('请依据《注射用紫杉醇（白蛋白结合型）（齐鲁制药（海南））》回答', ['paclitaxel']),
        ]:
            with self.subTest(question=question):
                result = resolve(question)
                self.assertEqual(expected, result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])

    def test_named_maker_never_resolves_to_another_makers_label(self):
        result = resolve('请依据《阿莫西林胶囊（联邦制药）》说明书回答：疗程？')
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])
        self.assertEqual(['阿莫西林胶囊（联邦制药）'], result['unmatched_titles'])
        self.assertEqual(['amox'], [c['document_id'] for c in result['title_candidates']])

    def test_missing_label_says_it_was_not_answered(self):
        result = resolve('请依据《雷贝拉唑钠肠溶片（湖南九典）》说明书回答：剂量？')
        self.assertTrue(result['needs_clarification'])
        text = clarification_text('不能唯一对应', result)
        self.assertTrue(text.startswith('本次没有作答：可用资料里没有找到《雷贝拉唑钠肠溶片（湖南九典）》'))
        self.assertNotIn('不能唯一对应', text)

    def test_unrecognized_qualifier_never_picks_a_label(self):
        # "联邦" may be a maker abbreviation, "信谊牌"/"简化版" a brand or edition:
        # nothing proves which label is meant, so none is silently chosen.
        for question in ['请依据《阿莫西林胶囊（联邦）》回答：贮藏？', '请依据《华法林钠片（上药信谊，信谊牌）》回答']:
            with self.subTest(question=question):
                result = resolve(question)
                self.assertEqual([], result['target_document_ids'])
                self.assertTrue(result['needs_clarification'])
        # Unquoted, the mention still names the product: its labels, never the whole library.
        for question, expected in [('阿莫西林胶囊（联邦）的贮藏条件？', ['amox']), ('华法林钠片（简化版）的性状？', ['warfarin']),
                                   ('华法林钠片（上药信谊·信谊牌，2.5mg）的性状？', ['warfarin']),
                                   ('该华法林钠片（简化版）说明书收载了【禁忌】吗？', ['warfarin'])]:
            with self.subTest(question=question):
                result = resolve(question)
                self.assertEqual(expected, result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])
        # A carried qualifier still narrows: another strength is not this label.
        self.assertEqual([], resolve('华法林钠片（简化版，10mg）的性状？')['target_document_ids'])
        self.assertTrue(resolve('阿莫西林胶囊（某某制药）的贮藏？')['needs_clarification'])
        self.assertEqual([], resolve('佐匹克隆片（好睡牌）的贮藏？')['target_document_ids'])

    def test_brand_prefix_needs_a_confirming_qualifier(self):
        # Unqualified, the name means the plain product, never the 长松 brand.
        self.assertEqual(['peg-other'], resolve('依据《聚乙二醇4000散》回答')['target_document_ids'])

    def test_selected_label_with_misspelled_title_is_reported_not_guessed(self):
        result = resolve('请依据《氢溴酸山莨菪碱片（成一制药）》说明书判断该说法。', ['anisodamine'])
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])
        self.assertTrue(clarification_text('', result).startswith('本次没有作答：所选资料里没有找到'))

    def test_versioned_guideline_still_needs_its_exact_title(self):
        result = resolve('依据《抗菌药物临床应用指导原则（2016年版）》回答')
        self.assertTrue(result['needs_clarification'])
        self.assertEqual([], result['target_document_ids'])


class GenericNameAliasTests(unittest.TestCase):
    def test_aliases_are_read_from_the_label_name_lines(self):
        from unittest.mock import patch
        from app.services.agent_composable_delivery_service import label_title_aliases
        rows = [{'doc_id': 'anisodamine', 'chunk_text': '通用名：氢溴酸山莨菪碱片'},
                {'doc_id': 'mihu', 'chunk_text': '商品名称：慷彼申'},
                {'doc_id': 'amox', 'chunk_text': '通用名称：阿莫西林胶囊\n英文名称：Amoxicillin'}]
        docs = [{'source_document_id': 'anisodamine', 'document_title': '氢溴酸山莶苷碱片-成一制药-5mg.pdf'},
                {'source_document_id': 'mihu', 'document_title': '米曲菌胰酶片-Nordmark Pharma GmbH-244mg.pdf'},
                {'source_document_id': 'amox', 'document_title': '阿莫西林胶囊-石药集团-0.25g.pdf'}]
        with patch('app.core.database.fetch_all', return_value=rows):
            aliases, labels = label_title_aliases(object(), docs)
        self.assertEqual({'anisodamine', 'amox'}, labels)
        self.assertEqual({'氢溴酸山莨菪碱片-成一制药-5mg': ['anisodamine'],
                          '米曲菌胰酶片-慷彼申-nordmarkpharmagmbh-244mg': ['mihu']}, aliases)
        result = freeze_delivery_requirement('请依据《氢溴酸山莨菪碱片（成一制药）》判断', docs[:1],
                                             selected_document_ids=['anisodamine'], title_aliases=aliases)
        self.assertEqual(['anisodamine'], result['target_document_ids'])

    def test_label_text_generic_name_resolves_a_misspelled_upload(self):
        aliases = {'吲哚布芬片-杭州中美华东制药有限公司-0.2g': ['indobufen']}
        docs = DOCS + [{'source_document_id': 'indobufen', 'document_title': '引哚布芬片-杭州中美华东制药有限公司-0.2g.pdf'},
                       {'source_document_id': 'other', 'document_title': '吲哚布芬片-江苏兴悦药业有限公司-0.2g.pdf'}]
        for question, expected in [('吲哚布芬片（杭州中美华东）的禁忌？', ['indobufen']),
                                   ('请依据《吲哚布芬片（杭州中美华东）》回答', ['indobufen']),
                                   ('吲哚布芬片的禁忌有哪些？', ['indobufen', 'other'])]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, docs, title_aliases=aliases)
                self.assertEqual(sorted(expected), sorted(result['target_document_ids']))
                self.assertFalse(result['needs_clarification'])

    def test_alias_of_an_unreadable_document_is_ignored(self):
        result = freeze_delivery_requirement('吲哚布芬片（杭州中美华东）的禁忌？', DOCS,
                                             title_aliases={'吲哚布芬片-杭州中美华东制药有限公司-0.2g': ['gone']})
        self.assertEqual([], result['target_document_ids'])


class UnquotedProductMentionTests(unittest.TestCase):
    def test_product_name_narrows_to_its_label(self):
        for question, expected in [
            ('阿莫西林胶囊说明书中对成人及儿童的疗程有哪些要求？', ['amox']),
            ('肾小球滤过率小于10ml/min的患者以及血液透析患者，阿莫西林胶囊分别如何给药？', ['amox']),
            ('华法林钠片（上药信谊）的性状是什么？', ['warfarin']),
            ('聚乙二醇4000散（长松，重庆华森）的适应症是什么？', ['peg']),
            ('复方聚乙二醇电解质散(III)（山东鲁盛）的禁忌有哪些？', ['pegiii']),
            ('佐匹克隆片（华润顺峰）的贮藏条件是什么？', ['zopiclone']),
            ('注射用紫杉醇(白蛋白结合型)（齐鲁制药(海南)）的适应症是什么？', ['paclitaxel']),
            ('注射用紫杉醇（白蛋白结合型）的规格？', ['paclitaxel']),
        ]:
            with self.subTest(question=question):
                result = resolve(question)
                self.assertEqual(expected, result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])

    def test_longer_product_is_not_its_substring(self):
        self.assertEqual(['amoxclav'], resolve('阿莫西林克拉维酸钾胶囊的用法？')['target_document_ids'])

    def test_all_makers_without_a_named_maker(self):
        result = resolve('宁泌泰胶囊的禁忌有哪些？')
        self.assertEqual(['ningmi1', 'ningmi2'], result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])

    def test_unconfirmed_brand_or_no_product_keeps_whole_scope(self):
        self.assertEqual(['peg-other'], resolve('聚乙二醇4000散的适应症？')['target_document_ids'])
        for question in ['左氧氟沙星与QT间期？', '某某胶囊（成人）的贮藏？']:
            with self.subTest(question=question):
                result = resolve(question)
                self.assertEqual([], result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])

    def test_named_maker_without_its_label_asks_instead_of_using_another_maker(self):
        result = resolve('阿莫西林胶囊（联邦制药）的贮藏？')
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])
        self.assertEqual(['amox'], [c['document_id'] for c in result['title_candidates']])

    def test_question_words_in_parentheses_are_not_makers(self):
        result = resolve('阿莫西林胶囊（成人）的用量？')
        self.assertEqual(['amox'], result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])

    def test_guideline_requests_are_not_narrowed_to_labels(self):
        self.assertEqual([], resolve('根据指南，阿莫西林胶囊用于儿童的剂量？')['target_document_ids'])

    def test_quoted_source_wins_over_the_product_asked_about(self):
        result = resolve('请依据《骨化三醇软胶囊（四川国为）》说明书回答：阿法骨化醇软胶囊的适应症有哪些？')
        self.assertEqual(['calcitriol'], result['target_document_ids'])

    def test_label_reference_without_antecedent_keeps_scope(self):
        result = freeze_delivery_requirement('请依据该说明书判断该说法是否成立。', DOCS, [])
        self.assertEqual([], result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])

    def test_deictic_label_reference_uses_previous_product(self):
        result = freeze_delivery_requirement('该说明书的核准日期是什么？', DOCS,
                                             [{'role': 'user', 'content': '华法林钠片（上药信谊）的性状是什么？'}])
        self.assertEqual(['warfarin'], result['target_document_ids'])



class StrictMatchingTests(unittest.TestCase):
    DOCS = [{'source_document_id': k, 'document_title': v} for k, v in {
        'nacl': '氯化钠注射液-某药业-10ml.pdf', 'nacl10': '浓氯化钠注射液-某药业-10ml.pdf',
        'peg': '长松聚乙二醇4000散-重庆华森制药股份有限公司-10g.pdf',
        'mihu': '米曲菌胰酶片-Nordmark Pharma GmbH-244mg.pdf',
    }.items()]

    def test_natural_question_wording_before_a_product_still_counts(self):
        self.assertEqual(['amox'], resolve('简述阿莫西林胶囊的疗程')['target_document_ids'])
        result = resolve('请介绍阿莫西林胶囊（联邦制药）的贮藏条件')
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])

    def test_a_drug_name_prefix_is_not_a_brand(self):
        for question in ['请依据《氯化钠注射液（某药业）》回答', '氯化钠注射液（某药业）的规格？']:
            with self.subTest(question=question):
                self.assertEqual(['nacl'], freeze_delivery_requirement(question, self.DOCS)['target_document_ids'])
        # Unknown chemical components still reject; unlearned nonchemical
        # components are covered explicitly in ProductBoundaryVocabularyTests.
        result = freeze_delivery_requirement('请介绍葡萄糖氯化钠注射液（某药业）的用法用量？', [self.DOCS[0]])
        self.assertEqual([], result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])

    def test_every_qualifier_must_match_the_same_label(self):
        self.assertEqual(['peg'], freeze_delivery_requirement('请依据《聚乙二醇4000散（长松，重庆华森）》回答', self.DOCS)['target_document_ids'])
        result = freeze_delivery_requirement('请依据《聚乙二醇4000散（长松，联邦制药）》回答', self.DOCS)
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])

    def test_brand_from_label_text_confirms_the_label(self):
        aliases = {'米曲菌胰酶片-慷彼申-nordmarkpharmagmbh-244mg': ['mihu']}
        result = freeze_delivery_requirement('请依据《米曲菌胰酶片（慷彼申）》说明书回答：一次几片？', self.DOCS, title_aliases=aliases)
        self.assertEqual(['mihu'], result['target_document_ids'])

    def test_selected_label_is_not_confirmed_by_maker_alone(self):
        for name in ['头孢克肟胶囊（石药集团）', '阿莫西林颗粒（石药集团）']:
            result = freeze_delivery_requirement(f'请依据《{name}》说明书回答', DOCS, selected_document_ids=['amox'])
            self.assertEqual([], result['target_document_ids'])
        nacl = [{'source_document_id': 'nacl', 'document_title': '氯化钠注射液-某药业-10ml.pdf'}]
        result = freeze_delivery_requirement('请依据《氯化钾注射液（某药业）》说明书回答', nacl, selected_document_ids=['nacl'])
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])





class LabelWithUnlistedDosageFormTests(unittest.TestCase):
    DOCS = DOCS + [{'source_document_id': 'xzl', 'document_title': '复方鲜竹沥液-江西南昌济生制药有限公司-20ml.pdf'},
                   {'source_document_id': 'kfx', 'document_title': '康复新液-湖南科伦制药有限公司-100ml.pdf'}]

    def test_label_identified_by_its_generic_name_line_narrows_scope(self):
        for question, expected in [('请依据说明书完整列举复方鲜竹沥液的处方药味与辅料', ['xzl']),
                                   ('复方鲜竹沥液（济生）的辅料是什么？', ['xzl']),
                                   ('请依据《复方鲜竹沥液（江西南昌济生）》回答：辅料有哪些？', ['xzl'])]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, self.DOCS, label_document_ids={'xzl', 'kfx', 'amox'})
                self.assertEqual(expected, result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])

    def test_without_a_generic_name_line_the_title_alone_does_not_make_a_label(self):
        result = freeze_delivery_requirement('复方鲜竹沥液的辅料是什么？', self.DOCS)
        self.assertEqual([], result['target_document_ids'])


class ScopeR3RealQuestionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import json
        from pathlib import Path
        cls.fixture = json.loads((Path(__file__).parents[1] / 'fixtures/source_qa_scope_real.json').read_text())
        cls.docs = cls.fixture['documents']

    def assert_scope(self, question, prefixes, clarification=False, **kwargs):
        result = freeze_delivery_requirement(question, self.docs, **kwargs)
        self.assertEqual(set(prefixes), {i[:8] for i in result['target_document_ids']})
        self.assertEqual(clarification, result['needs_clarification'])
        return result

    def test_real_original_questions_and_frozen_selection(self):
        expected = {'F05': ['020b71f6'], 'F06': ['6f63cee7'], 'F11': ['a3c55d06'],
            'F13': ['a088a171'], 'F14': ['e37b87a6']}
        for case in self.fixture['cases']:
            with self.subTest(case=case['case'], seq=case['seq']):
                if case['case'] == 'F06' and case['seq'] == 21:
                    selected = case['selected_document_ids']
                    result = self.assert_scope(case['question'], [], selected_document_ids=selected)
                    self.assertEqual(['6f63cee7'], [d['source_document_id'][:8] for d in self.docs if d['source_document_id'] in selected])
                elif case['case'] in expected:
                    self.assert_scope(case['question'], expected[case['case']])
                elif case['case'] == 'F08':
                    self.assert_scope(case['question'], ['569e3eaa'] if case['seq'] == 37 else ['569e3eaa', '4ef59b4a', 'eed5bd79'])
                elif case['case'] == 'B2':
                    self.assert_scope(case['question'], ['020b71f6', '3756cbf2'] if case['seq'] < 4 else
                        ['020b71f6', '3756cbf2', '9e9213c0', '7776ee2d', 'e4e62d36'])
                elif case['case'] in {'G2', 'G3'}:
                    self.assert_scope(case['question'], ['020b71f6', '3756cbf2', '9e9213c0', '7776ee2d', 'e4e62d36'])
                else:
                    self.assert_scope(case['question'], [] if case['seq'] == 73 else ['140d9619'], case['seq'] == 73)

    def test_g4_clarification_names_multiple_matches_and_preserves_original_case(self):
        case = next(c for c in self.fixture['cases'] if c['case'] == 'G4' and c['seq'] == 73)
        result = freeze_delivery_requirement(case['question'], self.docs)
        message = clarification_text('', result)
        self.assertIn('《维生素B6》对应到多份资料', message)
        self.assertNotIn('没有找到', message)
        self.assertNotIn('维生素b6', message)

    def test_delimited_maker_strength_and_restatement_only_narrow(self):
        for name in ['注射用苯唑西林钠-瑞阳制药-0.5g', '注射用苯唑西林钠—瑞阳制药—0.5g',
                     '注射用苯唑西林钠–瑞阳制药–0.5g', '注射用苯唑西林钠/瑞阳制药/0.5g',
                     '注射用苯唑西林钠（瑞阳制药）', '注射用苯唑西林钠(瑞阳制药/0.5g)', '瑞阳制药的注射用苯唑西林钠',
                     '瑞阳制药生产的注射用苯唑西林钠', '《注射用苯唑西林钠说明书》（瑞阳制药，0.5g规格）']:
            with self.subTest(name=name):
                result = self.assert_scope(name + '\n注射用苯唑西林钠禁忌有哪些？', ['9e9213c0'])
                self.assertEqual('source-identity-intersection/v1', result['source_reference_policy'])
                self.assertTrue(result['source_references'])
                self.assertNotIn('content_locators', result)

    def test_comparing_question_fields_does_not_expand_a_broader_restatement(self):
        self.assert_scope('注射用苯唑西林钠-倍特药业-0.5g\n分别说明注射用苯唑西林钠(倍特药业)的禁忌和用法', ['020b71f6'])

    def test_maker_without_strength_keeps_every_matching_strength(self):
        for question in ['注射用苯唑西林钠（倍特药业）的禁忌有哪些？',
                         '倍特药业的注射用苯唑西林钠禁忌有哪些？',
                         '注射用苯唑西林钠-倍特药业\n禁忌有哪些？',
                         '《注射用苯唑西林钠说明书》（倍特药业）的禁忌有哪些？']:
            with self.subTest(question=question):
                self.assert_scope(question, ['020b71f6', '3756cbf2'])

    def test_same_title_different_content_versions_still_require_clarification(self):
        doc = next(d for d in self.docs if d['source_document_id'].startswith('020b71f6'))
        duplicate = dict(doc, source_document_id='other-version', source_file_sha256='different-content')
        for question in ['注射用苯唑西林钠-倍特药业-0.5g\n禁忌有哪些？',
                         '注射用苯唑西林钠（倍特药业）的禁忌有哪些？']:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, [doc, duplicate])
                self.assertTrue(result['needs_clarification'])

    def test_metoclopramide_without_maker_keeps_both_labels(self):
        self.assert_scope('盐酸甲氧氯普胺注射液的静脉给药注意事项？', ['879a5c27', '3fb79318'])

    def test_qualified_identity_conflicts_do_not_fall_back_to_generic_product(self):
        for question in ['注射用苯唑西林钠-不存在制药-0.5g\n禁忌？',
                         '注射用苯唑西林钠（不存在制药）的禁忌有哪些？',
                         '注射用苯唑西林钠（倍特药业，2g）的禁忌有哪些？',
                         '注射用苯唑西林钠-瑞阳制药-1g\n禁忌？',
                         '注射用苯唑西林钠-倍特药业-0.5g（瑞阳制药）禁忌？']:
            with self.subTest(question=question):
                self.assert_scope(question, [], True)

    def test_independent_explicit_sources_are_kept_in_comparisons(self):
        self.assert_scope('比较注射用苯唑西林钠-倍特药业-0.5g与注射用苯唑西林钠-瑞阳制药-0.5g的禁忌',
                          ['020b71f6', '9e9213c0'])

    def test_internal_quote_does_not_hide_unknown_second_source(self):
        docs = [dict(source_document_id='a', document_title='甲指南.pdf'),
                dict(source_document_id='b', document_title='乙指南.pdf')]
        for question, expected, clarify in [
            ('根据《甲指南》中的《表题略有不同》回答', ['a'], False),
            ('根据《甲指南》比较《不存在指南》', ['a'], True),
            ('根据《不存在指南》回答', [], True),
            ('根据《不存在指南》比较《乙指南》', ['b'], True),
            ('根据《甲指南》中的《乙指南》回答', ['a', 'b'], False),
        ]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, docs)
                self.assertEqual(expected, result['target_document_ids'])
                self.assertEqual(clarify, result['needs_clarification'])
                if not clarify:
                    self.assertNotIn('unmatched_titles', result)

    def test_selected_set_is_upper_bound_until_all_sources_are_requested(self):
        docs = [dict(source_document_id='a', document_title='甲指南.pdf'),
                dict(source_document_id='b', document_title='乙指南.pdf')]
        for question, expected in [('根据所选资料中的《甲指南》回答', ['a']),
                                   ('比较全部所选资料和《甲指南》', ['a', 'b'])]:
            result = freeze_delivery_requirement(question, docs, selected_document_ids=['a', 'b'])
            self.assertEqual(expected, result['target_document_ids'])

    def test_strength_concentration_and_nested_product_parentheses_remain_distinct(self):
        docs = [dict(source_document_id=str(i), document_title=f'某某注射液-甲制药-{strength}.pdf')
                for i, strength in enumerate(['10mg', '110mg', '10mg/ml', '10mg/2ml'])]
        for strength, expected in [('10mg', '0'), ('10mg/ml', '2'), ('10mg/2ml', '3')]:
            with self.subTest(strength=strength):
                result = freeze_delivery_requirement(f'某某注射液/甲制药/{strength}\n用法？', docs)
                self.assertEqual([expected], result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])


if __name__ == '__main__':
    unittest.main()
