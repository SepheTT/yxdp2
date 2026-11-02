"""Synthetic exact-quote boundary failures, no patient text/model/DB."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest.mock import patch

from app.services import patient_record_result_contract as gate
from app.services.deep_agent_tool_runtime_service import _tool_result_preview_json
from tests.unit import test_record_findings_self_stop as finding_fixture


class RejectionDiagnosticsTests(unittest.TestCase):
    setUp = finding_fixture.RecordFindingTests.setUp
    dispatch = finding_fixture.RecordFindingTests.dispatch
    sent_tool = finding_fixture.RecordFindingTests.sent_tool
    original = finding_fixture.RecordFindingTests.original
    make = finding_fixture.RecordFindingTests.make
    ready = finding_fixture.RecordFindingTests.ready
    finding = finding_fixture.RecordFindingTests.finding

    def source_patch(self, reader, *, quote, text='甲乙丙丁戊己', ranges=((100,103),)):
        reader.delivery.ranges['record'] = list(ranges)
        return patch.object(gate, '_record_ref', return_value=(dict(excerpt=text,start=100,page_no=7), None))

    def test_literal_quote_crossing_continuation_boundary_rejected_then_read_repairs(self):
        reader, _ = self.ready()
        with self.source_patch(reader, quote='丙丁'):
            a = self.finding(reader, quote='丙丁')
            self.assertEqual(a['error_code'], 'finding_quote_not_delivered')
            self.assertIn('第7页', a['error'])
            self.assertIn('[100,103)', a['error'])
            self.assertTrue(self.finding(reader, quote='甲乙')['ok'])
            self.assertEqual(len(reader.findings), 1)
            b = self.finding(reader, quote='丙丁')
            self.assertTrue(b['repeated_rejection'])
            self.assertIn('重新读取该页', b['error'])
            self.assertIn('需人工', b['error'])
            reader.delivery.ranges['record'].append((103,106))
            self.assertTrue(self.finding(reader, quote='丙丁')['ok'], 'adjacent fully delivered windows may join')

    def test_delivery_gap_cannot_be_joined_and_only_whitespace_is_normalized(self):
        reader, _ = self.ready()
        with self.source_patch(reader, quote='乙丙丁戊', ranges=((100,102),(104,106))):
            self.assertEqual(self.finding(reader, quote='乙丙丁戊')['error_code'], 'finding_quote_not_delivered')
        for quote in ('甲，乙',):
            with self.subTest(quote=quote), self.source_patch(reader, quote=quote, text='甲 乙', ranges=((100,103),)):
                self.assertEqual(self.finding(reader, quote=quote)['error_code'], 'finding_quote_not_literal')
                self.assertTrue(self.finding(reader, quote='甲 乙')['ok'])
        for quote in ('甲乙','甲\t乙','甲\u3000乙','甲\n乙'):
            with self.subTest(quote=quote), self.source_patch(reader,quote=quote,text='甲 乙',ranges=((100,103),)):
                finding = self.finding(reader,quote=quote)['findings'][0]
                self.assertEqual(finding['quote'],'甲 乙')
                self.assertEqual(finding['subrange'],dict(start=100,end=103))

    def test_missing_receipt_and_unverifiable_receipt_are_distinct(self):
        reader, _ = self.ready()
        reader.delivery.ranges.clear()
        self.assertEqual(self.finding(reader)['error_code'], 'finding_source_not_delivered')
        reader.delivery.ranges['record'] = [(0,10)]
        with patch.object(gate, '_record_ref', return_value=(None,'candidate_not_citable')):
            self.assertEqual(self.finding(reader)['error_code'], 'finding_source_unverifiable')

    def test_same_page_continuation_with_new_source_ref_does_not_extend_old_receipt(self):
        reader, _ = self.ready()
        reader.delivery.ranges.update(record=[(0,3)], continuation=[(3,6)])
        sources = dict(record=dict(excerpt='甲乙丙', start=0, page_no=7),
            continuation=dict(excerpt='丁戊己', start=3, page_no=7))
        with patch.object(gate, '_record_ref', side_effect=lambda conn, run_id, args: (sources[args['source_ref']], None)):
            refusal = self.finding(reader, quote='丙丁')
            self.assertEqual(refusal['error_code'], 'finding_quote_not_literal')
            self.assertIn('同页续读', refusal['error'])
            self.assertTrue(self.finding(reader, quote='乙丙')['ok'])
            self.assertTrue(self.finding(reader, quote='丁戊', source_ref='continuation')['ok'])

    def test_failed_result_preview_has_actionable_code_without_quote_note_or_label(self):
        reader, _ = self.ready()
        with self.source_patch(reader, quote='保密合成摘录'):
            payload = self.finding(reader, label='保密合成标签', quote='保密合成摘录', note='保密合成笔记')
        preview = _tool_result_preview_json(reader.tool_set, 'record_finding', payload)
        parsed = json.loads(preview)
        self.assertEqual(parsed['error_code'], 'finding_quote_not_literal')
        self.assertNotIn('diagnostic', parsed)
        for private in ('保密合成摘录','保密合成笔记','保密合成标签'):
            self.assertNotIn(private, preview)
            self.assertNotIn(private, json.dumps(reader.steps, ensure_ascii=False))
        # Observe the real post-dispatch hook too: a bad source_ref can itself
        # contain arbitrary model text and must never leak through its old path.
        args = dict(label='合成条件',status='supported',source_ref='合成受保护来源原文',quote='合成摘录')
        payload = reader.dispatch('record_finding',args).payload
        reader.returned('record_finding',payload,args)
        self.assertEqual(reader.steps[-1]['args'],dict(parameter_names=sorted(args)))
        self.assertNotIn('合成受保护来源原文',json.dumps(reader.steps,ensure_ascii=False))


    def test_non_literal_quote_gets_nearest_delivered_original_only_in_model_message(self):
        reader, _ = self.ready()
        with self.source_patch(reader, quote='甲，乙', text='甲 乙', ranges=((100,103),)):
            refusal = self.finding(reader, quote='甲，乙')
            self.assertIn('最接近的逐字片段是“甲 乙”', refusal['error'])
            self.assertNotIn('甲 乙', refusal['diagnostic'])
            preview = _tool_result_preview_json(reader.tool_set, 'record_finding', refusal)
            self.assertNotIn('甲 乙', preview)
            self.assertNotIn('甲 乙', json.dumps(reader.steps, ensure_ascii=False))
            self.assertTrue(self.finding(reader, quote='甲 乙')['ok'])
        text = '患者术后第3天开始口服奥美拉唑20mg'
        with self.source_patch(reader, quote='', text=text, ranges=((100,100+len(text)),)):
            self.assertIn('“天开始口服奥美拉唑”', self.finding(reader, quote='术后第三天开始口服奥美拉唑')['error'])
            self.assertNotIn('最接近', self.finding(reader, quote='既往无消化道出血史')['error'])

    def test_nearest_snippet_never_reaches_outside_delivered_interval(self):
        reader, _ = self.ready()
        with self.source_patch(reader, quote='', text='甲乙丙丁戊己', ranges=((100,103),)):
            refusal = self.finding(reader, quote='丁、戊、己')
            self.assertEqual(refusal['error_code'], 'finding_quote_not_literal')
            self.assertNotIn('最接近', refusal['error'])


if __name__ == '__main__':
    unittest.main()
