"""Wrapped native sentences on the real catalog/receipt path; synthetic records."""
from tests.support import test_env  # noqa: F401
import copy
from types import SimpleNamespace
from unittest.mock import patch

from app.services import patient_record_slim_tools as slim, patient_record_tools as old
from app.services import patient_record_qa_evidence as evidence, patient_record_result_contract as gate
from app.services.patient_record_line_groups import TextWindow, group_native_lines
from app.services.patient_record_qa_contract import ToolInput
from app.services.material_blocks.assembly import DeliverySet, sent_original
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from app.services.tool_runtime.bound_record_reader import BoundRecordReader
from tests.unit.test_patient_record_tool_catalog import CatalogFixture


class SlimLineGroupsTests(CatalogFixture):
    def setUp(self):
        super().setUp()
        self.page = dict(page=dict(status='success', quality_grade='native'), units=[])
        self.stack.enter_context(patch.object(old.access, 'page_content', return_value=self.page))

    def lines(self, texts):
        units = [dict(unit_id=f'1:blocks:{i}', unit_type='paragraph', page_no=1, order_index=i,
            full_text=t, coordinates=dict(bbox=[42, i*17, 552, i*17+12]),
            source=dict(method='text_layer', collection='blocks')) for i,t in enumerate(texts)]
        self.page['units'] = units
        self.ctx['directory'] = dict(document_structure=dict(status='complete'),
            items=[dict(document_id='doc', unit_ids=[u['unit_id'] for u in units])])
        return units

    def call(self, **args):
        result = catalog.execute_general_tool(None, 'run', 'patient_record_read_original', args)
        from app.services.patient_record_output_budget import check
        check('patient_record_read_original', result)
        return result

    def test_batch_pdf_uses_identical_single_unit_ranges_and_bounded_continuations(self):
        units = self.lines([f'合成文书第{i}条。' for i in range(20)])
        singles = [self.call(page_no=1,unit_id=u['unit_id']) for u in units]
        expected = [(i['source']['unit_id'],i['source']['start'],i['source']['end'],i['text'])
            for p in singles for i in p['items']]
        self.receipts.clear()
        rows, args, count = [], dict(page_no=1,unit_ids=[u['unit_id'] for u in units],page_size=3), 0
        while True:
            payload = self.call(**args); count += 1
            rows.extend(payload['items'])
            for item in payload['items']:
                receipt = self.receipts[item['source']['source_ref']]
                self.assertEqual(receipt['excerpt'],item['text'])
                self.assertTrue(receipt['returned'])
                self.assertEqual(receipt['page_no'],1)
            if not payload['has_more']: break
            args = dict(continuation=payload['continuation'])
            self.assertLess(count,20)
        self.assertEqual([(i['source']['unit_id'],i['source']['start'],i['source']['end'],i['text']) for i in rows],expected)
        self.assertEqual(len(rows),len(self.receipts))
        self.assertLess(count,20)
        self.receipts.clear()
        with self.assertRaises(Exception):
            self.call(page_no=1,unit_ids=[units[0]['unit_id'],'foreign'])
        self.assertFalse(self.receipts)

    def test_batch_pdf_cross_page_sources_keep_their_own_page(self):
        a, b = self.lines(['第一页事实。','第二页事实。'])
        b['page_no'] = 2
        pages = {1:dict(page=self.page['page'],units=[a]),2:dict(page=self.page['page'],units=[b])}
        with patch.object(old.access,'unit_content',side_effect=lambda conn,v,r,uid:pages[1 if uid == a['unit_id'] else 2]), \
             patch.object(old.access,'page_content',side_effect=lambda conn,v,r,page,**kw:pages[page]):
            payload = self.call(unit_ids=[a['unit_id'],b['unit_id']])
        self.assertEqual([i['source']['page_no'] for i in payload['items']],[1,2])
        for item in payload['items']:
            self.assertEqual(slim.full_source(payload,item['source'])['page_no'],item['source']['page_no'])

    def test_pdf_document_id_reads_only_its_frozen_cross_page_range_with_continuation(self):
        units=self.lines(['前一文书。','目标第一条。','目标第二条。','后一文书。'])
        units[2]['page_no']=2; units[3]['page_no']=2
        self.ctx['directory']['items']=[dict(document_id='target',start_page=1,end_page=2,
            unit_ids=[u['unit_id'] for u in units[1:3]])]
        self.ctx['directory']['document_structure']['rebuilding']=True
        pages={1:dict(page=self.page['page'],units=units[:2]),2:dict(page=self.page['page'],units=units[2:])}
        with patch.object(old.access,'page_content',side_effect=lambda conn,v,r,page,**kw:pages[page]):
            first=self.call(record_document_id='target',page_size=1)
            self.assertTrue(first['has_more'])
            second=self.call(continuation=first['continuation'])
        rows=first['items']+second['items']
        self.assertEqual([i['text'] for i in rows],['目标第一条。','目标第二条。'])
        self.assertEqual([i['source']['page_no'] for i in rows],[1,2])
        self.assertFalse(second['has_more'])
        for ident in ['unknown','other-version:target']:
            with self.assertRaises(Exception) as error:
                self.call(record_document_id=ident)
            self.assertEqual(error.exception.status_code,404)

    def test_pdf_document_id_missing_physical_unit_cannot_widen_to_whole_page(self):
        self.lines(['本版原文。'])
        self.ctx['directory']['items']=[dict(document_id='missing',start_page=1,end_page=1,unit_ids=['foreign'])]
        with self.assertRaises(Exception) as error:
            self.call(record_document_id='missing')
        self.assertEqual(error.exception.status_code,404)
        self.assertFalse(self.receipts)

    def test_pdf_document_id_does_not_fill_physical_gaps_with_unselected_units(self):
        units=self.lines(['选定第一段。','未选定的物理单元。','选定第二段。'])
        self.ctx['directory']['items']=[dict(document_id='target',start_page=1,end_page=1,
            unit_ids=[units[0]['unit_id'],units[2]['unit_id']])]
        result=self.call(record_document_id='target')
        self.assertEqual([item['text'] for item in result['items']],['选定第一段。','选定第二段。'])

    def test_legacy_pdf_transport_uses_same_document_locator_and_continuation(self):
        from app.services.patient_record_qa_contract import ToolInput
        units=self.lines(['目标第一条。','目标第二条。','别的文书。'])
        self.ctx['directory']['items']=[dict(document_id='target',start_page=1,end_page=1,unit_ids=[u['unit_id'] for u in units[:2]])]
        first=old._patient_record_read_original(None,self.ctx,{}, {},ToolInput(tool='patient_record_read_original',
            binding_revision=1,record_document_id='target',page_size=1),'legacy-1')
        old.evidence.mark_returned(None,self.ctx,'legacy-1',first)
        second=old._patient_record_read_original(None,self.ctx,{}, {},ToolInput(tool='patient_record_read_original',
            binding_revision=1,continuation=first['continuation']),'legacy-2')
        self.assertEqual([i['text'] for i in first['items']+second['items']],['目标第一条。','目标第二条。'])

    def test_wrapped_sentence_is_one_receipt_and_full_report_verifies(self):
        units = self.lines(['建议予新活素0.5mg 持', '续静脉泵注，监测血压。', '另一句。'])
        payload = self.call(page_no=1)
        self.assertEqual(len(payload['items']), 2)
        item = payload['items'][0]; source = item['source']; text = item['text']
        self.assertEqual(text, ''.join(u['full_text'] for u in units[:2]))
        self.assertEqual(source['representation'], 'sourceqa_fragment')
        self.assertTrue(source['unit_id'].startswith('record-fragment:'))
        self.assertEqual([s['unit_id'] for s in source['physical_spans']], [u['unit_id'] for u in units[:2]])
        self.assertTrue(evidence.validate_citation(None, self.ctx, dict(source_ref=source['source_ref'], excerpt=text)))
        self.assertFalse(evidence.validate_citation(None, self.ctx, dict(source_ref=source['source_ref'], excerpt=text.replace('持','持\n'))))
        delivery = DeliverySet(self.ctx)
        self.assertFalse(delivery.allows(source['source_ref'], 0, len(text)))
        delivery.receive('patient_record_read_original', payload)
        self.assertTrue(delivery.allows(source['source_ref'], 0, len(text)))
        report = dict(encounter_ref=dict(encounter_id='e', version_id='v'), facts=[dict(fact_id='f1',
            dimension='medication', assertion=text, raw_fields=dict(dose='0.5mg', route='持续静脉泵注'),
            record_refs=[dict(source_ref=source['source_ref'], excerpt=text)])], issues=[], gaps=[])
        with patch.object(gate.contexts,'start_run_context',return_value=(self.ctx,{},{})):
            result = gate.validate_report(None, 'run', report, model_delivery=delivery)
        self.assertEqual(result['status'], 'success', result['audit'])
        fact = result['output_object']['facts'][0]
        self.assertEqual(fact['record_evidence_status'], 'verified')
        self.assertEqual(fact['record_refs'][0]['physical_spans'], source['physical_spans'])
        self.assertIn(text, result['output'])

    def test_stored_newline_fragment_still_verifies_only_its_literal_quote_unchanged(self):
        units = self.lines(['左耻骨病', '损切除术'])
        payload = self.call(page_no=1)
        ref = payload['items'][0]['source']['source_ref']
        stored = self.receipts[ref]
        # Model a receipt persisted before separator-free wrapping.
        stored['excerpt'] = '\n'.join(u['full_text'] for u in units)
        stored['end'] = len(stored['excerpt'])
        stored['content_hash'] = evidence.digest(stored['excerpt'])
        stored['physical_spans'][1]['chunk_start'] += 1
        stored['physical_spans'][1]['chunk_end'] += 1
        before = copy.deepcopy(stored)
        self.assertTrue(evidence.validate_citation(None, self.ctx,
            dict(source_ref=ref, excerpt='左耻骨病\n损切除术')))
        self.assertFalse(evidence.validate_citation(None, self.ctx,
            dict(source_ref=ref, excerpt='左耻骨病损切除术')))
        self.assertEqual(stored, before)

    def test_sentence_ends_and_closing_quotes_stop_groups(self):
        for ending in ('。','！','？','；',';','!','?', '：', ':', '。”', '！）', ';\"'):
            with self.subTest(ending=ending):
                units = self.lines(['已结束'+ending, '下一句。'])
                items = self.call(page_no=1)['items']
                self.assertEqual([i['text'] for i in items], [u['full_text'] for u in units])
                self.assertTrue(all('physical_spans' not in i['source'] for i in items))
        self.lines(['未结束，', '继续。'])
        self.assertEqual(len(self.call(page_no=1)['items']), 1)

    def test_short_fields_use_full_page_bounds_even_for_unit_or_range_reads(self):
        units = self.lines(['全宽正文。', '项目名称', '氨基末端脑钠肽前体', '床号:16'])
        for unit, right in zip(units[1:], (74, 127, 232)):
            unit['coordinates']['bbox'][2] = right
        for args in (dict(page_no=1), dict(page_no=1, unit_id=units[1]['unit_id']),
                     dict(page_no=1, start_unit_id=units[1]['unit_id'], end_unit_id=units[2]['unit_id'])):
            with self.subTest(args=args):
                items = self.call(**args)['items']
                self.assertTrue(all('physical_spans' not in i['source'] for i in items))
                self.assertTrue(all('\n' not in i['text'] for i in items))

    def test_missing_coordinates_on_either_line_keep_single_line_receipts(self):
        for index in (0, 1):
            with self.subTest(index=index):
                units = self.lines(['未完', '继续。'])
                units[index].pop('coordinates')
                items = self.call(page_no=1)['items']
                self.assertEqual([i['text'] for i in items], ['未完', '继续。'])
                self.assertTrue(all('physical_spans' not in i['source'] for i in items))

    def test_page_table_document_ocr_and_gaps_are_boundaries(self):
        units = self.lines(['甲', '乙', '表格', '丙', '丁', '戊', '己'])
        units[2].update(unit_type='table', full_text='', table_ref=dict(raw_structure=dict(rows=[['列'], ['值']])))
        units[5]['source']['method'] = 'ocr'
        self.ctx['directory']['items'] = [dict(document_id='a',unit_ids=[u['unit_id'] for u in units[:4]]),
            dict(document_id='b',unit_ids=[u['unit_id'] for u in units[4:]])]
        items = self.call(page_no=1)['items']
        self.assertEqual([i['text'] for i in items], ['甲乙', '列\n值', '丙', '丁', '戊', '己'])
        self.assertEqual(items[1]['source']['representation'], 'table_text')
        self.assertEqual(items[4]['source']['recognition'], 'ocr')
        windows = [TextWindow(1, units[0], '甲', 'full_text',0,1,'a',0),
                   TextWindow(2, units[1], '乙', 'full_text',0,1,'a',1),
                   TextWindow(2, units[3], '丙', 'full_text',0,1,'a',3)]
        self.assertEqual(len(group_native_lines(windows,max_chars=2400)), 3)

    def test_continuation_cursor_resumes_after_group_last_unit(self):
        units = self.lines(['甲未完', '乙结束。', '丙未完', '丁结束。', '戊。'])
        first = self.call(page_no=1, page_size=1)
        receipt = self.receipts[first['continuation']]
        self.assertEqual(receipt['next_location'], [1,units[1]['unit_id'],'full_text',len(units[1]['full_text']),True])
        self.assertEqual(receipt['slim_read']['cursor'], 1)
        second = self.call(continuation=first['continuation'])
        by_cursor = self.call(page_no=1, page_size=1, cursor=first['next_cursor'])
        self.assertEqual(second['items'][0]['text'], '丙未完丁结束。')
        self.assertEqual(by_cursor['items'][0]['text'], second['items'][0]['text'])
        tail = self.call(continuation=second['continuation'])
        self.assertEqual(tail['items'][0]['text'], '戊。')
        self.assertIsNone(tail['continuation'])
        legacy = copy.deepcopy(receipt); legacy.pop('slim_read')
        with patch.object(evidence, 'lookup', return_value=legacy):
            resumed = self.call(continuation=first['continuation'])
        self.assertEqual([i['text'] for i in resumed['items']], ['丙未完丁结束。', '戊。'])

    def test_unit_and_old_line_source_ref_extend_forward_fragment_ref_rereads(self):
        units = self.lines(['前句。', '建议予新活素0.5mg 持', '续静脉泵注。', '后句。'])
        one = self.call(page_no=1, unit_id=units[1]['unit_id'])
        text = '建议予新活素0.5mg 持续静脉泵注。'
        self.assertEqual([i['text'] for i in one['items']], [text])
        reread = self.call(source_ref=one['items'][0]['source']['source_ref'])
        self.assertEqual([i['text'] for i in reread['items']], [text])
        legacy = old.execute_context_tool(None, self.ctx, {}, {'parse_run_id':'p'},
            ToolInput(
                tool='patient_record_read_original',binding_revision=1,page_no=1,unit_id=units[1]['unit_id']), 'old-call')
        evidence.mark_returned(None, self.ctx, 'old-call', legacy)
        ref = legacy['items'][0]['source']['source_ref']
        self.assertTrue(evidence.validate_citation(None,self.ctx,dict(source_ref=ref)))
        self.assertEqual(self.call(source_ref=ref)['items'][0]['text'], text)
        self.assertTrue(evidence.validate_citation(None,self.ctx,dict(source_ref=ref)))

    def test_persisted_slim_line_cursor_resumes_at_physical_boundary(self):
        units = self.lines(['甲未完','乙结束。','丙未完','丁结束。','戊。','己。'])
        for index in (0,1):
            with self.subTest(last_line=index):
                unit = units[index]; text = unit['full_text']
                source = evidence.register(None,self.ctx,'old-call',unit_id=unit['unit_id'],page_no=1,
                    representation='full_text',start=0,end=len(text),text=text,quality='native',citation_eligible=True,
                    slim_read=dict(unit_id=None,start=0,representation='full_text',first=None,last=None,
                        cursor=index+1,window_end=None,page_size=1),
                    next_location=[1,unit['unit_id'],'full_text',len(text),True])
                source['returned'] = True; self.receipts[source['source_ref']] = source
                params = dict(continuation=source['source_ref']); spans=[]
                while True:
                    result = self.call(**params)
                    for item in result['items']:
                        spans.extend(item['source'].get('physical_spans') or [item['source']])
                    if not result['has_more']: break
                    params = dict(continuation=result['continuation'])
                self.assertEqual([s['unit_id'] for s in spans], [u['unit_id'] for u in units[index+1:]])

    def test_match_context_keeps_legacy_single_unit_window(self):
        units = self.lines(['命中之前；建议予新活素0.5mg 持', '续静脉泵注。'])
        text = units[0]['full_text']; start = text.index('新活素')
        source = evidence.register(None,self.ctx,'search',unit_id=units[0]['unit_id'],page_no=1,
            representation='full_text',start=start,end=start+3,text=text,quality='native',
            match_start=start,match_end=start+3)
        source['returned'] = True; self.receipts[source['source_ref']] = source
        result = self.call(source_ref=source['source_ref'],match_context=True)
        lo,hi = evidence.match_window(text,start,start+3)
        self.assertEqual([i['text'] for i in result['items']], [text[lo:hi]])
        self.assertEqual(result['items'][0]['source']['unit_id'],units[0]['unit_id'])

    def test_character_and_metadata_limits_are_lossless(self):
        for texts in (['甲'*1200,'乙'*1200,'丙。'], ['行']*180):
            with self.subTest(lines=len(texts)):
                units = self.lines(texts); params = dict(page_no=1,page_size=1); spans=[]
                while True:
                    result = self.call(**params)
                    for item in result['items']:
                        self.assertLessEqual(len(item['text']),2400)
                        spans.extend(item['source'].get('physical_spans') or [item['source']])
                    if not result['has_more']: break
                    params=dict(continuation=result['continuation'])
                self.assertEqual([s['unit_id'] for s in spans], [u['unit_id'] for u in units])

    def test_bound_and_slim_group_the_same_units_and_spans(self):
        self.lines(['甲未完','乙结束。','丙。','丁未完','戊结束；','己未完','庚结束。'])
        reader = BoundRecordReader(None,SimpleNamespace(run_id='run',user_id='owner',encounter_context=self.ctx))
        with patch.object(reader,'authorize',return_value=(self.ctx,{},dict(parse_run_id='p'))), \
                patch.object(reader,'page',return_value=self.page), \
                patch.object(old.processing,'page_rows',return_value=[dict(page_no=1)]):
            bound = reader.read(dict(page_no=1))
        slim_payload = self.call(page_no=1)
        slim_items = slim_payload['items']
        self.assertEqual([i['text'] for i in bound['items']], [i['text'] for i in slim_items])
        self.assertEqual([i['source'].get('physical_spans') for i in bound['items']],
                         [i['source'].get('physical_spans') for i in slim_items])
        projected = sent_original(dict(text=slim_items[0]['text'],source=slim.full_source(
            slim_payload,slim_items[0]['source'])))
        self.assertEqual(projected['source']['physical_spans'],slim_items[0]['source']['physical_spans'])


class RecordsQueryTermsTests(__import__('unittest').TestCase):
    def test_one_call_matches_any_of_several_names(self):
        ctx = dict(generation_id='g', version_id='v', parse_run_id='p')
        facts = [dict(occurrence_id=f'f{i}', quality='ok', sources=[dict(version_id='v', parse_run_id='p', page_no=None)],
            fields=dict(name=n)) for i, n in enumerate(['血肌酐', '谷丙转氨酶', '血红蛋白'])]
        listed = dict(items=facts, total=len(facts))
        with patch.object(old.facts, 'list_facts', return_value=listed):
            def names(query):
                args = ToolInput(tool='patient_record_list_records', binding_revision=1, category='lab_result', query=query)
                return [i['fields']['name'] for i in slim.records(None, ctx, None, None, args, 'c')['items']]
            self.assertEqual(names(['肌酐', '转氨酶']), ['血肌酐', '谷丙转氨酶'])
            self.assertEqual(names('血红'), ['血红蛋白'])
            self.assertEqual(len(names(None)), 3)
