import unittest
"""Offline replay of synthetic prescriptions; no model or application DB."""
from tests.support import test_env  # noqa: F401
import gzip
import json
from pathlib import Path
from unittest import TestCase

from app.services import user_table_review as table

FIXTURE = Path(__file__).parents[1] / 'fixtures/table-basis-record-replay.json.gz'


class TableBasisEvidenceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.replay = json.loads(gzip.decompress(FIXTURE.read_bytes()))

    def replay_item(self, index, text=None):
        row = self.replay['items'][index]
        return table.extract_child_result(row['frozen_input_json'], text or row['child_output'],
            row['result_json']['child_run'], table.DEFAULT_RESULT_FORMAT)

    def test_item_zero_duplicate_is_bound_to_own_drug_cells(self):
        result = self.replay_item(0)
        self.assertEqual(result['verdict'], '不合理')
        finding = result['findings'][1]
        self.assertEqual(finding['verdict'], '不合理')
        drugs = {(b['row'], b['column_name'], b['value']) for b in finding['basis']
                 if b.get('kind') == 'record' and b['column_name'] == '通用名称'}
        self.assertEqual(drugs, {(5, '通用名称', '奥美拉唑肠溶胶囊'), (6, '通用名称', '泮托拉唑钠肠溶片')})
        self.assertFalse(any(b.get('kind') != 'record' for b in finding['basis']))
        self.assertFalse(any(b.get('kind') != 'record' for b in result['findings'][0]['basis']))

    def test_item_one_indication_uses_diagnosis_and_only_its_cited_documents(self):
        result = self.replay_item(1)
        self.assertEqual(result['verdict'], '不合理')
        finding = result['findings'][0]
        self.assertEqual(finding['verdict'], '不合理')
        diagnoses = [b for b in finding['basis'] if b.get('kind') == 'record' and b['column_name'] == '诊断']
        self.assertTrue(diagnoses)
        self.assertEqual({b['row'] for b in diagnoses}, {8, 9, 10})
        self.assertTrue(all('急性上呼吸道感染；过敏性鼻炎' in b['value'] for b in diagnoses))
        self.assertTrue(all(b['document_name'] == '咽喉反流性疾病诊断与治疗专家共识.pdf'
                            and b['page_no'] in (5, 10)
                            for b in finding['basis'] if b.get('kind') != 'record'))

    def test_fake_document_page_quote_or_marker_cannot_be_excused_by_record(self):
        original = self.replay['items'][0]['child_output']
        for citation in ('依据：《伪造资料.pdf》第9页原文：“不存在的工具原文”',
                         '依据：《咽喉反流性疾病诊断与治疗专家共识.pdf》第999页',
                         '依据：《咽喉反流性疾病诊断与治疗专家共识.pdf》第10页原文：“不存在的工具原文”',
                         '依据原文：不存在的工具原文', '[[source:foreign-object]]'):
            text = original.replace('3. 剂量和频次：', citation + '\n\n3. 剂量和频次：')
            result = self.replay_item(0, text)
            self.assertEqual(result['verdict'], '需人工', citation)
            self.assertEqual(result['findings'][1]['verdict'], '需人工', citation)

    def test_bare_filename_and_page_are_checked_with_the_same_receipt_gate(self):
        source = dict(source_ref='s', document_id='d', document_name='规范.pdf', page_no=2, excerpt='价格应为三元')
        child = dict(run_id='child', status='success', source_refs=[source])
        obj = dict(item_key='one', rows=[dict(row=2, fields={'名称': '样品甲'})])
        for title, page, expected in [('规范.pdf', 2, '不合理'), ('规范.pdf', 99, '需人工'), ('伪造.pdf', 2, '需人工')]:
            text = f'总体结论：不合理\n1. 核查：不合理\n理由：样品甲有问题\n来源：{title} 第{page}页\n原文：价格应为三元'
            result = table.extract_child_result(obj, text, child, table.DEFAULT_RESULT_FORMAT)
            self.assertEqual(result['verdict'], expected)

    def test_inline_facts_unit_spacing_and_absence_descriptions(self):
        obj = dict(item_key='one', rows=[dict(row=9, fields={'名称': '产品甲组件', '单次': '20 mg', '频率': 'bid'})])
        child = dict(run_id='child', status='success', source_refs=[])
        text = ('总体结论：不合理\n1. 核查：不合理。产品甲组件单次20mg，bid。'
                '依据：本次未能真实返回《缺失资料.pdf》原文；据对象判断。')
        result = table.extract_child_result(obj, text, child, table.DEFAULT_RESULT_FORMAT)
        self.assertEqual(result['verdict'], '不合理')
        self.assertEqual({b['column_name'] for b in result['findings'][0]['basis']}, {'名称', '单次', '频率'})
        self.assertEqual(result['findings'][0]['rejected_citations'], [])

    def test_offline_script_uses_replay_and_rejects_cross_child_receipts(self):
        from copy import deepcopy
        from scripts.replay_table_basis import replay
        data = deepcopy(self.replay)
        result = replay(data)
        self.assertEqual(result['total'], 50)
        self.assertEqual([r['after'] for r in result['items'][:2]], ['不合理', '不合理'])
        self.assertEqual(result['after']['failed'], 4)
        data['items'][0]['result_json']['child_run']['source_refs'][0]['origin_run_id'] = 'foreign'
        with self.assertRaisesRegex(ValueError, 'foreign child'):
            replay(data)

    def test_uncited_sources_are_never_assigned_and_quote_selects_one_passage(self):
        sources = [dict(source_ref='a', document_id='d', document_name='规范.pdf', page_no=2, excerpt='价格应为三元'),
                   dict(source_ref='b', document_id='d', document_name='规范.pdf', page_no=2, excerpt='另一个无关片段')]
        child = dict(run_id='child', status='success', source_refs=sources)
        obj = dict(item_key='one', rows=[dict(row=2, fields={'价格': '4.00', '名称': '样品甲'})])
        text = '总体结论：不合理\n1. 金额：不合理\n理由：价格为4，与要求不符\n2. 名称：合理\n理由：样品甲正确'
        result = table.extract_child_result(obj, text, child, table.DEFAULT_RESULT_FORMAT)
        self.assertEqual(result['verdict'], '不合理')
        self.assertEqual(result['findings'][0]['basis'][0]['value'], '4.00')
        self.assertTrue(all(b['kind'] == 'record' for f in result['findings'] for b in f['basis']))
        text = text.replace('2. 名称：', '依据：《规范.pdf》第2页\n原文：价格应为三元\n2. 名称：')
        result = table.extract_child_result(obj, text, child, table.DEFAULT_RESULT_FORMAT)
        self.assertEqual([b['source_ref'] for b in result['findings'][0]['basis'] if b.get('kind') != 'record'], ['a'])

    def test_record_match_is_local_and_excludes_headings_sources_and_bare_numbers(self):
        obj = dict(item_key='one', rows=[dict(row=2, fields={'名称': '样品甲', '数量': '1'})])
        child = dict(run_id='child', status='success', source_refs=[])
        for reason in ('没有可匹配事实', '另一个样品错误', '来源：样品甲', '建议增加1个检查'):
            result = table.extract_child_result(obj, '总体结论：不合理\n1. 核查：不合理\n'+reason,
                                                child, table.DEFAULT_RESULT_FORMAT)
            self.assertEqual(result['verdict'], '需人工', reason)
            self.assertEqual(result['findings'][0]['basis'], [])

    def test_overall_conclusion_and_failed_child_remain_authoritative(self):
        obj = dict(item_key='one', rows=[dict(row=2, fields={'名称': '样品甲'})])
        child = dict(run_id='child', status='success', source_refs=[])
        for conclusion in ('合理', '需人工', '不合理'):
            result = table.extract_child_result(obj, f'总体结论：{conclusion}\n1. 核查：不合理\n理由：样品甲存在问题',
                                                child, table.DEFAULT_RESULT_FORMAT)
            self.assertEqual(result['verdict'], conclusion)
        child['status'] = 'failed'
        self.assertEqual(table.extract_child_result(obj, '总体结论：不合理\n理由：样品甲有问题',
                                                   child, table.DEFAULT_RESULT_FORMAT)['verdict'], '需人工')


class CitationNormalizationRealCases(unittest.TestCase):
    """Real formal run 2ea11e99 (2026-10-08): genuine quotes were rejected."""

    def src(self, name, page, excerpt):
        return dict(source_ref='s1', document_id='d1', document_name=name, page_no=page, excerpt=excerpt)

    def test_superscript_markup_and_subscript_match(self):
        from app.services.table_finding_evidence import child_basis
        excerpt = ('6. 应用 PPI 预防消化道损伤: 在随机对照临床试验中, PPI 可使双联抗血小板治疗患者消化道出血减少 87%^{[57]}。'
                   'PPI 是预防抗血小板药物相关消化道损伤的首选药物, 优于米索前列醇等黏膜保护剂和H_{2}RA^{[50]}。')
        text = ('依据：《抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf》第3页：“在随机对照临床试验中, PPI 可使双联抗血小板治疗患者消化道出血减少 87%[57]。'
                'PPI 是预防抗血小板药物相关消化道损伤的首选药物, 优于米索前列醇等黏膜保护剂和H2RA[50]。”')
        basis, rejected = child_basis(text, [self.src('抗血小板药物消化道损伤的预防和治疗中国专家共识(2012更新版).pdf', 3, excerpt)], 'c1')
        self.assertEqual(rejected, [])
        self.assertEqual(len(basis), 1)

    def test_bare_short_title_mention_is_not_a_rejected_citation(self):
        from app.services.table_finding_evidence import child_basis
        excerpt = '第十九条 处方一般不得超过7日用量；急诊处方一般不得超过3日用量。'
        text = ('理由：虽然14天超过《处方管理办法》一般门诊7日用量的表述，但本院口径另有规定。\n'
                '依据：《部门规章-处方管理办法.pdf》第8页：“第十九条 处方一般不得超过7日用量；急诊处方一般不得超过3日用量”')
        basis, rejected = child_basis(text, [self.src('部门规章-处方管理办法.pdf', 8, excerpt)], 'c1')
        self.assertEqual(rejected, [])
        self.assertEqual(len(basis), 1)

    def test_short_title_with_page_matches_full_file_name(self):
        from app.services.table_finding_evidence import child_basis
        excerpt = '第十九条 处方一般不得超过7日用量。'
        basis, rejected = child_basis('依据：《处方管理办法》第8页：“处方一般不得超过7日用量”',
                                      [self.src('部门规章-处方管理办法.pdf', 8, excerpt)], 'c1')
        self.assertEqual(rejected, [])
        self.assertEqual(len(basis), 1)

    def test_fabricated_quote_still_rejected(self):
        from app.services.table_finding_evidence import child_basis
        basis, rejected = child_basis('依据：《部门规章-处方管理办法.pdf》第8页：“处方一律不得超过3日用量”',
                                      [self.src('部门规章-处方管理办法.pdf', 8, '第十九条 处方一般不得超过7日用量。')], 'c1')
        self.assertTrue(rejected)
        self.assertEqual(basis, [])


class TolerantQuoteMatchRealCases(unittest.TestCase):
    """Real live acceptance run cc4c7218 (2026-10-08)."""

    def test_enumerator_dropped_quote_is_supported(self):
        from app.services.table_finding_evidence import _quote_supported
        excerpt = '审核指标: 禁忌；审核内容: (1)对兰索拉唑过敏者禁用;(2)禁与人类免疫缺陷病毒蛋白酶抑制药(如阿扎那韦、奈非那韦)同时服用'
        self.assertTrue(_quote_supported('对兰索拉唑过敏者禁用;禁与人类免疫缺陷病毒蛋白酶抑制药(如阿扎那韦、奈非那韦)同时服用', excerpt))

    def test_unicode_superscript_unit_is_supported(self):
        from app.services.table_finding_evidence import _quote_supported
        excerpt = '肝功能异常: 重度肝功能损害(Child Pugh C级)者应考虑减量,推荐口服剂量为 15 mg·d^{-1}；肾功能异常: 针剂无需调整剂量'
        self.assertTrue(_quote_supported('肝功能异常: 重度肝功能损害(Child Pugh C级)者应考虑减量,推荐口服剂量为 15 mg·d⁻¹；肾功能异常: 针剂无需调整剂量', excerpt))

    def test_changed_number_is_rejected(self):
        from app.services.table_finding_evidence import _quote_supported
        excerpt = '第十九条 处方一般不得超过7日用量；急诊处方一般不得超过3日用量'
        self.assertFalse(_quote_supported('处方一般不得超过14日用量；急诊处方一般不得超过3日用量', excerpt))

    def test_fabricated_sentence_is_rejected(self):
        from app.services.table_finding_evidence import _quote_supported
        excerpt = '第十九条 处方一般不得超过7日用量；急诊处方一般不得超过3日用量'
        self.assertFalse(_quote_supported('门诊处方一律禁止开具超过7日用量的质子泵抑制剂', excerpt))
