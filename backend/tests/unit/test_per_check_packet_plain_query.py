"""Plain original query data; synthetic values only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest

from app.services.per_check_packet_contract import digest
from app.services.per_check_packet_retrieval import build_packet_query, MAX_QUERY_CHARS


class PlainPacketQuery(unittest.TestCase):
    def test_only_declared_originals_in_fixed_order_without_metadata(self):
        first = dict(scope='object', field_key='raw_a')
        second = dict(scope='related_objects', field_key='raw_b')
        check = dict(source_quote='Ⅰ类\n检查', label='不要标签', instruction='不要流程',
                     focus_fields=[first, second])
        fields = [dict(selector=second, values=[dict(object_id='不要身份', value='不要派生值',
                      originals=[' 原文Ｂ\n', '原文Ｃ'])]),
                  dict(selector=first, values=[' １０ mg\n', ' １０ mg\n']),
                  dict(selector=dict(scope='object', field_key='undeclared'), values=['不要其他项'])]
        refs = [dict(document_name='不要文档', section_path=['不要章节'])]
        before = deepcopy((check, fields, refs))
        built = build_packet_query(check, fields, refs, object_scope=dict(text=' 范围\t原文 '))
        self.assertEqual(built['query'], 'I类 检查 范围 原文 10 mg 原文B 原文C')
        self.assertEqual(built['query_hash'], digest(built['query']))
        self.assertEqual(built['gaps'], [])
        self.assertEqual((check, fields, refs), before)

    def test_label_fallback_and_missing_declared_fields(self):
        selector = dict(scope='object', field_key='raw')
        for quote in (None, '', ' \n\t'):
            built = build_packet_query(dict(source_quote=quote, label=' 后备\n标签 ',
                                      focus_fields=[selector]), [], [])
            self.assertEqual(built['query'], '后备 标签')
            self.assertEqual(built['gaps'], ['packet_field_unavailable'])
        with self.assertRaisesRegex(ValueError, 'packet_selector_unknown'):
            build_packet_query(dict(focus_fields=[selector]), [], [], {})

    def test_structured_raw_values_have_no_keys_or_json_syntax(self):
        selector = dict(scope='object', field_key='raw')
        fields = [dict(selector=selector, values=[dict(untrusted_key=['原值', 10, False, None])])]
        built = build_packet_query(dict(label='检查', focus_fields=[selector]), fields, [])
        self.assertEqual(built['query'], '检查 原值 10 False')

    def test_cap_is_applied_after_unicode_whitespace_normalization(self):
        built = build_packet_query(dict(source_quote='ｘ' * MAX_QUERY_CHARS), [], [])
        self.assertEqual(len(built['query']), MAX_QUERY_CHARS)
        with self.assertRaisesRegex(ValueError, 'packet_query_input_cap'):
            build_packet_query(dict(source_quote='ｘ' * (MAX_QUERY_CHARS + 1)), [], [])
        self.assertEqual(build_packet_query(dict(source_quote='a' + ' ' * 20000 + 'b'), [], [])['query'], 'a b')

    def test_reference_and_instruction_changes_do_not_change_query_hash(self):
        check = dict(source_quote='原文', label='标签', instruction='流程')
        before = build_packet_query(check, [], [dict(document_name='文档甲')])
        after = build_packet_query(dict(check, label='另一标签', instruction='另一流程'), [],
                                   [dict(document_name='文档乙', section_path=['章节'])])
        self.assertEqual(before, after)
