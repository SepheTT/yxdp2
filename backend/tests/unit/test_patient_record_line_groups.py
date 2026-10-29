"""Geometry, rather than absent punctuation alone, identifies printed wraps."""
import copy
import unittest

from app.services.patient_record_line_groups import (
    TextWindow, group_native_lines, joined_fragment, native_page_bounds)


class NativeLineGroupsTests(unittest.TestCase):
    def windows(self, texts, boxes, *, page_units=None):
        units = [dict(unit_id=f'1:blocks:{i}', unit_type='paragraph', full_text=text,
            source=dict(method='text_layer', collection='blocks'),
            coordinates=dict(bbox=box) if box is not None else None)
            for i, (text, box) in enumerate(zip(texts, boxes))]
        bounds = native_page_bounds(units if page_units is None else page_units)
        return [TextWindow(1, u, u['full_text'], 'full_text', 0, len(u['full_text']),
            'record', i, bounds) for i, u in enumerate(units)]

    def groups(self, windows, max_chars=2400):
        return [[w.text for w in group] for group in group_native_lines(windows, max_chars=max_chars)]

    def test_full_width_narrative_joins_short_continuation(self):
        windows = self.windows(['平日口服', '“沙库巴曲缬沙坦”。'],
            [[42, 0, 552.8, 12], [40, 17, 180, 29]])
        self.assertEqual(self.groups(windows), [['平日口服', '“沙库巴曲缬沙坦”。']])

    def test_short_lab_fields_and_right_aligned_fields_stay_separate(self):
        texts = ['报告单', '条码号:326032143964', '姓  名: 合成', '项目名称',
                 '氨基末端脑钠肽前体', '单位', 'pg/mL', '备注：']
        boxes = [[154, 0, 442, 18], [460, 20, 546, 30], [28, 35, 104, 46],
                 [29, 50, 74, 61], [28, 65, 127, 76], [504, 50, 526, 61],
                 [505, 65, 535, 77], [29, 90, 60, 100]]
        self.assertEqual(self.groups(self.windows(texts, boxes)), [[t] for t in texts])

    def test_sentence_final_punctuation_stops_full_width_line(self):
        windows = self.windows(['这一句结束。', '下一行'], [[42, 0, 552, 12], [42, 17, 552, 29]])
        self.assertEqual(self.groups(windows), [['这一句结束。'], ['下一行']])

    def test_missing_or_invalid_coordinates_on_either_line_do_not_join(self):
        for missing in (None, [], [0, 0, 100], [0, 0, float('nan'), 12], [42, 0, 552, 0]):
            for index in (0, 1):
                with self.subTest(bbox=missing, index=index):
                    boxes = [[42, 0, 552, 12], [42, 17, 552, 29]]
                    boxes[index] = missing
                    windows = self.windows(['未完', '继续'], boxes)
                    self.assertEqual(self.groups(windows), [['未完'], ['继续']])

    def test_two_line_height_tolerance_boundary(self):
        for right, joins in ((528, True), (527.9, False)):
            with self.subTest(right=right):
                windows = self.windows(['未完', '继续。'], [[42, 0, right, 12], [42, 17, 552, 29]])
                self.assertEqual(len(self.groups(windows)), 1 if joins else 2)

    def test_indented_next_line_does_not_continue_body(self):
        windows = self.windows(['正文未完', '签名'], [[42, 0, 552, 12], [440, 17, 490, 29]])
        self.assertEqual(len(self.groups(windows)), 2)

    def test_page_bounds_exclude_ocr_and_tables_and_use_whole_page(self):
        page = self.windows(['全文。', '短字段', '值'],
            [[42, 0, 552, 12], [42, 17, 127, 29], [42, 34, 100, 46]])
        units = [copy.deepcopy(w.unit) for w in page]
        for kind in ('ocr', 'table'):
            extra = copy.deepcopy(units[0])
            extra['coordinates']['bbox'] = [0, 0, 590, 12]
            if kind == 'ocr':
                extra['source']['method'] = 'ocr'
            else:
                extra['unit_type'] = 'table'
            units.append(extra)
        self.assertEqual(native_page_bounds(units), (42, 552))
        selected = self.windows(['短字段', '值'], [[42, 17, 127, 29], [42, 34, 100, 46]], page_units=units)
        self.assertEqual(self.groups(selected), [['短字段'], ['值']])

    def test_character_cap_still_applies_to_real_wraps(self):
        windows = self.windows(['abcd', 'efgh'], [[42, 0, 552, 12], [42, 17, 552, 29]])
        self.assertEqual(len(self.groups(windows, max_chars=7)), 2)
        self.assertEqual(len(self.groups(windows, max_chars=8)), 1)

    def test_missing_page_bounds_do_not_invent_a_column_from_selected_lines(self):
        windows = self.windows(['字段', '值'], [[42, 0, 127, 12], [42, 17, 100, 29]])
        for window in windows:
            window.page_bounds = None
        self.assertEqual(self.groups(windows), [['字段'], ['值']])

    def test_joined_fragment_has_contiguous_exact_physical_spans(self):
        windows = self.windows(['左耻骨病', '损切除术'],
            [[42, 0, 552, 12], [42, 17, 90, 29]])
        windows[0].text = '前文左耻骨病'
        windows[0].start = 2
        windows[0].end = len(windows[0].text)
        _, text, _, lo, hi, source = joined_fragment(windows)
        self.assertEqual((text, lo, hi), ('左耻骨病损切除术', 0, 8))
        spans = source['physical_spans']
        self.assertEqual(spans[1]['chunk_start'], spans[0]['chunk_end'])
        for window, span in zip(windows, spans):
            self.assertEqual(text[span['chunk_start']:span['chunk_end']],
                window.text[span['start']:span['end']])
