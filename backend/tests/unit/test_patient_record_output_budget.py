"""Bounded catalog delivery, exact receipts, and unchanged Chat projection."""
import json
from contextlib import contextmanager
from unittest.mock import patch
from app.services import patient_record_output_budget as budget, patient_record_tools as chat_tools, patient_record_run_context as contexts
from app.services import patient_record_slim_tools as slim, patient_record_qa_evidence as evidence
from app.services import patient_record_medication_tool as medication
from app.services.patient_record_qa_contract import ToolInput
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from tests.unit.test_patient_record_tool_catalog import CatalogFixture
from tests.unit.test_patient_record_medication_tool import fixture


class OutputBudgetTests(CatalogFixture):
    def call(self, name, args):
        result = catalog.execute_general_tool(None, 'run', name, args)
        self.assertLessEqual(budget.size({'ok': True, **result}), budget.BUDGETS[name])
        self.assertIn(f"第 {result['page']}/{result['page_count']} 页", result['paging_notice'])
        return result

    def collect(self, name, args):
        items = []; pages = []; current = dict(args)
        while True:
            result = self.call(name, current); pages.append(result)
            items.extend(result['items'])
            if not result['has_more']:
                break
            current = {**args, 'cursor': result['next_cursor']}
        return items, pages

    def facts(self, category, count):
        return [dict(occurrence_id=str(i), dimension=category, quality='needs_review',
            fields=dict(name=f'钾{i}' if i % 2 else f'钠{i}', result=str(i), unit='mmol/L',
                        sampling_time='2026-10-01', findings='不在默认字段中' * 500),
            normalized={}, sources=[dict(version_id='v', parse_run_id='p', page_no=1,
                unit_id=f'u{i}', excerpt='原文' * 1000, field_spans={})]) for i in range(count)]

    def test_category_compact_budget_no_duplicate_or_loss_and_filters(self):
        facts = self.facts('lab_result', 190)
        with patch.object(chat_tools.facts, 'list_facts', return_value={'items': facts, 'total': len(facts)}):
            items, pages = self.collect('patient_record_list_records', {'category': 'lab_result'})
            self.assertGreater(len(pages), 1)
            self.assertEqual([i['fact_id'] for i in items], [str(i) for i in range(190)])
            self.assertNotIn('sources', items[0]); self.assertNotIn('findings', items[0]['fields'])
            self.assertEqual(items[0]['pages'], [1])
            filtered, _ = self.collect('patient_record_list_records',
                {'category': 'lab_result', 'fields': ['name', 'result'], 'query': '钾'})
            self.assertEqual(len(filtered), 95)
            self.assertEqual(set(filtered[0]['fields']), {'name', 'result'})
            self.assertFalse(self.receipts)
            with self.assertRaises(Exception):
                self.call('patient_record_list_records', {'category': 'lab_result', 'fields': ['bogus']})

    def test_detail_oversize_fragments_are_lossless_and_deterministic(self):
        facts = self.facts('lab_result', 1); facts[0]['fields']['result'] = '"\\💊\n' * 15000
        with patch.object(chat_tools.facts, 'list_facts', return_value={'items': facts, 'total': 1}):
            args = {'category': 'lab_result', 'detail': True}
            items, pages = self.collect('patient_record_list_records', args)
            decoded = json.loads(''.join(i['json_fragment'] for i in items))
            self.assertEqual(decoded['fields']['result'], facts[0]['fields']['result'])
            self.assertEqual(decoded['sources'][0]['excerpt'], facts[0]['sources'][0]['excerpt'])
            again, _ = self.collect('patient_record_list_records', args)
            self.assertEqual(again, items)
            self.assertTrue(all(p['has_more'] for p in pages[:-1]))

    def test_overview_only_directory_and_counts(self):
        self.ctx['directory']['items'] = [dict(document_id=str(i), document_type='病程', title='病程记录',
            start_page=i, end_page=i + 1, unit_ids=['u' * 200] * 40, raw_text='原文' * 1000) for i in range(90)]
        with patch.object(chat_tools, 'metadata', return_value={'dimensions': {'diagnosis': {'count': 39}}}):
            items, pages = self.collect('patient_record_overview', {})
        self.assertEqual(len(items), 90); self.assertGreater(len(pages), 1)
        self.assertEqual(items[0]['count'], 40)
        self.assertNotIn('unit_ids', items[0]); self.assertNotIn('raw_text', items[0])

    def test_medication_compact_occurrence_counts_and_groups(self):
        with patch.object(medication, 'load_list', return_value=fixture()):
            result = self.call('patient_record_medication_list', {})
            first = result['items'][0]
            self.assertEqual(first['occurrences']['count'], 2)
            self.assertEqual(first['groups'], ['other-group'])
            self.assertNotIn('sources', first['occurrences'])
            self.assertNotIn('field_quality', first)
            self.assertTrue(all(set(v) <= {'count', 'drug_count', 'undetermined_count'}
                                for v in result['partitions'].values()))

    def page(self):
        return dict(page={'status': 'success', 'quality_grade': '较可靠'}, units=[
            dict(unit_id=f'u{i}', page_no=1, full_text=(f'原文{i}💊\n' * 1000 if i == 7 else f'原文{i}。'))
            for i in range(30)])

    def test_page_original_paging_ranges_only_delivered_citable(self):
        page = self.page(); original = [u['full_text'] for u in page['units']]
        parts = {u['unit_id']: [] for u in page['units']}; ranges = {k: [] for k in parts}
        params = {'page_no': 1}
        with patch.object(chat_tools.access, 'page_content', return_value=page):
            while True:
                before = set(self.receipts)
                result = self.call('patient_record_read_original', params)
                self.assertEqual(set(self.receipts) - before,
                                 {i['source']['source_ref'] for i in result['items']})
                for item in result['items']:
                    s = item['source']; uid = s['unit_id']; parts[uid].append(item['text'])
                    ranges[uid].append((s['start'], s['end']))
                    self.assertTrue(evidence.validate_citation(None, self.ctx, s))
                    self.assertFalse(evidence.validate_citation(None, self.ctx, {**s, 'excerpt': '编造原文'}))
                    self.assertFalse(evidence.validate_citation(None, self.ctx, {**s, 'end': s['end'] + 1}))
                    self.assertFalse(evidence.validate_citation(None, self.ctx, {**s, 'unit_id': 'foreign'}))
                if not result['continuation']:
                    break
                # Receipt continuation retains exact page selection without restating parameters.
                params = {'continuation': result['continuation']}
        self.assertEqual([''.join(parts[u['unit_id']]) for u in page['units']], original)
        for values in ranges.values():
            self.assertEqual(values[0][0], 0)
            self.assertTrue(all(a[1] == b[0] for a, b in zip(values, values[1:])))

    def test_unit_range_and_legacy_unit_source_ref(self):
        with patch.object(chat_tools.access, 'page_content', return_value=self.page()):
            result = self.call('patient_record_read_original',
                {'page_no': 1, 'start_unit_id': 'u3', 'end_unit_id': 'u5'})
            self.assertEqual([i['source']['unit_id'] for i in result['items']], ['u3', 'u4', 'u5'])
            one = self.call('patient_record_read_original', {'page_no': 1, 'unit_id': 'u4'})
            self.assertEqual(len(one['items']), 1)
            reread = self.call('patient_record_read_original', {'source_ref': one['items'][0]['source']['source_ref']})
            self.assertEqual(reread['items'][0]['text'], one['items'][0]['text'])
            with self.assertRaises(Exception):
                self.call('patient_record_read_original', {'page_no': 1, 'start_unit_id': 'u5', 'end_unit_id': 'u3'})

    def test_original_json_escaping_page_size_and_legacy_continuation(self):
        text = '\x00"\\💊\n' * 5000
        page = dict(page={'status': 'success', 'quality_grade': '较可靠'},
                    units=[dict(unit_id='unit', page_no=1, full_text=text)])
        with patch.object(chat_tools.access, 'page_content', return_value=page):
            params = {'page_no': 1, 'page_size': 1}; parts = []
            while True:
                result = self.call('patient_record_read_original', params)
                parts.extend(i['text'] for i in result['items'])
                if not result['continuation']: break
                params = {'continuation': result['continuation']}
            self.assertEqual(''.join(parts), text)
            legacy = chat_tools.execute_context_tool(None, self.ctx, {}, {'parse_run_id': 'p'},
                ToolInput(tool='patient_record_read_original', binding_revision=1, page_no=1, unit_id='unit'), 'old-call')
            evidence.mark_returned(None, self.ctx, 'old-call', legacy)
            result = self.call('patient_record_read_original', {'continuation': legacy['continuation']})
            self.assertEqual(result['items'][0]['source']['start'], legacy['items'][0]['source']['end'])

    def test_medication_budget_all_entries_and_detail_fragment_reassembly(self):
        raw = fixture(); template = raw['items'][0]
        raw['items'] = [{**template, 'item_id': str(i), 'dose': str(i)} for i in range(180)]
        raw['partitions']['discharge_medication'] = [str(i) for i in range(180)]
        with patch.object(medication, 'load_list', return_value=raw):
            items, pages = self.collect('patient_record_medication_list', {})
        self.assertGreater(len(pages), 1)
        self.assertEqual([i['dose'] for i in items], [str(i) for i in range(180)])
        self.assertEqual(len({i['entry_id'] for i in items}), 180)

    def test_qa_continuation_only_reads_saved_result_and_rechecks_owner(self):
        # Import before mocking database.fetch_one: lazy imports must not retain
        # that mock in another module after this test exits.
        from app.services import patient_record_sourceqa_service as sourceqa
        raw = dict(qa_run_id='qa', general_run_id='run', status='partial', answer_body='答案' * 10000,
                   facts=[], citations=[], gaps=[])
        first = catalog.page_qa(raw, catalog.QAInput(question='问题'))
        @contextmanager
        def connection():
            yield None
        with patch.object(catalog, 'get_conn', connection), \
             patch.object(contexts, 'start_run_context', return_value=(self.ctx, {}, {})) as start, \
             patch('app.core.database.fetch_one', return_value={'state_json': json.dumps({'result': raw, 'status': 'partial'})}), \
             patch.object(sourceqa, 'execute_general_run') as model:
            second = catalog._execute_qa('run', 'patient_record_qa',
                {'continuation': first['continuation'], 'cursor': first['next_cursor']})
            self.assertEqual(second['page'], 2); model.assert_not_called()
            start.assert_called_with(None, 'run', 'qa')
            start.side_effect = ValueError('foreign receipt')
            with self.assertRaisesRegex(ValueError, 'foreign'):
                catalog._execute_qa('foreign', 'patient_record_qa',
                    {'continuation': first['continuation'], 'cursor': first['next_cursor']})
            model.assert_not_called()

    def test_chat_keeps_full_projection_and_old_receipts(self):
        facts = self.facts('lab_result', 1)
        with patch.object(chat_tools.facts, 'list_facts', return_value={'items': facts, 'total': 1}), \
             patch.object(chat_tools, 'metadata', return_value={}), patch.object(chat_tools, 'annotate_fact_sources'):
            result = chat_tools.execute_context_tool(None, self.ctx, {}, {'parse_run_id': 'p'},
                ToolInput(tool='patient_record_list_records', binding_revision=1, category='lab_result'), 'chat-call')
        self.assertEqual(result['items'][0]['sources'][0]['excerpt'], facts[0]['sources'][0]['excerpt'])
        self.assertIn('findings', result['items'][0]['fields'])
        self.assertFalse(result['items'][0]['sources'][0]['citation_eligible'])

    def test_search_budget_and_no_candidate_receipts(self):
        matches = [dict(page_no=1, unit_id=f'u{i}', representation='full_text',
                       snippet={'match': '检验原文' * 100}, quality_grade='较可靠') for i in range(60)]
        with patch.object(chat_tools.processing, 'page_rows', return_value=[]), \
             patch.object(chat_tools.access, 'scan_search', return_value={
                 'items': matches, 'match_count': 60, 'unsearched_pages': []}):
            items, pages = self.collect('patient_record_search', {'keywords': ['检验']})
        self.assertEqual(len(items), 60); self.assertGreater(len(pages), 1)
        self.assertFalse(self.receipts)

    def test_qa_saved_result_lossless_paging_without_models(self):
        raw = dict(qa_run_id='qa', general_run_id='run', status='partial', answer_body='"答案💊\n' * 8000,
                   facts=[{'text': str(i)} for i in range(100)], citations=[], gaps=[{'reason': '未核实'}])
        args = catalog.QAInput(question='问题'); items = []
        while True:
            page = catalog.page_qa(raw, args)
            self.assertLessEqual(budget.size(page), 8000); items.extend(page['items'])
            if not page['has_more']:
                break
            args = catalog.QAInput(continuation=page['continuation'], cursor=page['next_cursor'])
        rebuilt = []
        for item in items:
            if item.get('kind') == 'json_fragment':
                if item['fragment_index'] == 0:
                    rebuilt.append('')
                rebuilt[-1] += item['json_fragment']
            else:
                rebuilt.append(item)
        rebuilt = [json.loads(i) if isinstance(i, str) else i for i in rebuilt]
        answer = next(i['value'] for i in rebuilt if i['field'] == 'answer_body')
        self.assertEqual(answer, raw['answer_body'])
        self.assertEqual([i['value'] for i in rebuilt if i['field'] == 'facts'], raw['facts'])
