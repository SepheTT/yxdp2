"""compact_view: deliver_originals runs send prepared original rows grouped by page."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.material_blocks import compact_view as CV
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.patient_record_qa_evidence import digest
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit import test_record_declared_originals as declared_fixtures
from tests.unit.test_patient_record_material_blocks import declaration


def host_rows(reader):
    return [r for m in reader.materials for key in ('items', 'originals') for r in m.get(key, [])
            if isinstance(r, dict) and isinstance(r.get('text'), str) and isinstance(r.get('source'), dict)]


def sent_packets(reader):
    message = reader.loop_budget.view([reader.message()])[0]
    return json.loads(message['content'])['prepared_materials']


class CompactViewTests(declared_fixtures.DeclaredOriginalsTests):
    # Reuse the declared-originals fixture without re-running its tests here.
    def test_default_declaration_stays_navigation_only_and_block_cap_unchanged(self): pass
    def test_declared_pages_are_sent_traced_and_citable(self): pass
    def test_document_types_share_one_code_path(self): pass
    def test_over_budget_trims_tail_with_gap_and_pending_pages_stay_readable(self): pass
    def test_block_full_stops_reading_and_lists_unread_pages(self): pass
    def test_his_document_is_read_by_record_document_id(self): pass
    def test_unfinished_page_pending_read_resumes_by_continuation(self): pass
    def test_trimmed_page_keeps_page_locator_not_continuation(self): pass
    def test_undeclared_non_facts_first_run_keeps_main_delivery_ranges(self): pass

    def test_undeclared_run_has_no_view_and_payload_is_unchanged(self):
        self.add_document('费用清单', 4, 5)
        reader = self.make([declaration('record.original_pages', dict(document_types=['费用清单']), key='nav')])
        self.assertIsNone(reader.compact_view)
        self.assertIsNone(reader.loop_budget.message_view)
        messages = [dict(role='user', content='x'), reader.message()]
        self.assertIs(reader.loop_budget.view(messages), messages)
        self.assertIs(reader.loop_budget.payload(messages, [], {})['messages'], messages)
        self.assertNotIn('model_view_message_chars',
                         next(s for s in reader.steps if s['step'] == 'record_initial_input_composition'))

    def test_view_groups_rows_by_page_and_is_lossless(self):
        self.add_document('费用清单', 4, 6, lines=4)
        reader = self.make([self.fee()])
        host_before = reader.message()['content']
        packets = sent_packets(reader)
        fee = next(p for p in packets if 'line_format' in p)
        self.assertEqual([page['page_no'] for page in fee['items']], [4, 5, 6])
        self.assertTrue(all(len(line) == 2 and line[0].startswith('r-') for page in fee['items'] for line in page['lines']))
        # Host state is untouched; the view is only what is sent.
        self.assertEqual(reader.message()['content'], host_before)
        declared = next(m for m in reader.materials if reader._declared(m))
        self.assertEqual([CV.visible(r) for r in declared['items']], CV.expand(fee['items']))
        dropped = ('unit_id', 'unit_length', 'version_id', 'parse_run_id', 'citation_eligible')
        self.assertFalse(any(f'"{k}"' in json.dumps(fee, ensure_ascii=False) for k in dropped))
        host = estimate_tokens(ToolLoopBudget(SimpleNamespace()).payload([reader.message()], [], {}))
        sent = estimate_tokens(reader.loop_budget.payload([reader.message()], [], {}))
        self.assertLess(sent, host)
        composition = next(s for s in reader.steps if s['step'] == 'record_initial_input_composition')
        self.assertLess(composition['model_view_message_chars'], composition['model_message_chars'])

    def test_irregular_rows_keep_start_end_and_extras(self):
        source = dict(source_ref='r1', start=7, end=12, page_no=3, unit_id='u', citation_eligible=True)
        rows = [dict(text='甲乙丙丁戊', source=dict(source)),
                dict(text='abc', source=dict(source, source_ref='r2', start=0, end=9), quality='low',
                     usage_restrictions=['handwritten']),
                dict(text='院内', source=dict(source, source_ref='r3', start=0, end=2, page_no=None,
                     locator=dict(record_document_id='d', detail_id='a')), structure_defect='table_split')]
        view = CV.packet(dict(block_id='record.original_pages', items=rows))
        lines = [line for page in view['items'] for line in page['lines']]
        self.assertEqual(lines[0], ['r1', 7, '甲乙丙丁戊'])
        self.assertEqual(lines[1][:4], ['r2', 0, 9, 'abc'])
        self.assertEqual(lines[2][-1]['locator']['detail_id'], 'a')
        self.assertNotIn('page_no', view['items'][-1])
        self.assertEqual(view['items'][1]['quality'], 'low')
        self.assertEqual([CV.visible(r) for r in rows], CV.expand(json.loads(json.dumps(view['items']))))
        # Unknown fields or non-citable rows are never viewed.
        odd = dict(items=[dict(rows[0], extra=1)])
        self.assertIs(CV.packet(odd), odd)
        material = dict(items=[dict(rows[0], source=dict(source, citation_eligible=False))])
        self.assertIs(CV.packet(material), material)

    def test_view_is_cached_and_idempotent(self):
        self.add_document('费用清单', 4, 5)
        reader = self.make([self.fee()])
        messages = [dict(role='system', content='s'), reader.message()]
        once = reader.loop_budget.view(messages)
        self.assertIsNot(once, messages)
        self.assertIs(once[0], messages[0])
        self.assertIs(reader.loop_budget.view(once), once)
        self.assertEqual(reader.loop_budget.view(messages), once)
        self.assertIn(messages[1]['content'], reader.compact_view.cache)
        self.assertEqual(reader.loop_budget.payload([], [], {})['messages'], [])

    def test_mismatch_falls_back_to_full_form_with_one_event(self):
        self.add_document('费用清单', 4, 5)
        reader = self.make([self.fee()])
        reader.compact_view.cache.clear()
        real = CV._pages
        def lossy(rows, receipts):
            pages = real(rows, receipts)
            pages[0]['delivered' if receipts else 'lines'].pop()
            return pages
        messages = [reader.message()]
        with patch.object(CV, '_pages', lossy):
            self.assertIs(reader.loop_budget.view(messages), messages)
            reader.compact_view.cache.clear()
            self.assertIs(reader.loop_budget.view(messages), messages)
        events = [s for s in reader.steps if s['step'] == 'record_compact_view_fallback']
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['sent'], 'full_form')

    def test_view_error_falls_back_to_full_form_and_run_continues(self):
        # P2-3: any fault while building the view (here a receipt notice that is
        # a list) sends the full form with one event instead of failing the run.
        self.add_document('费用清单', 4, 5)
        reader = self.make([self.fee()])
        source = dict(source_ref='r1', start=0, end=4, page_no=4, citation_eligible=True)
        receipt = dict(source_ref='r1', start=0, end=4, page_no=4, notice=['a', 'b'])
        content = json.dumps(dict(prepared_materials=[dict(block_id='record.original_pages',
            items=[dict(source=source, previously_delivered_original=receipt)])]), ensure_ascii=False)
        messages = [dict(role='user', content=content)]
        self.assertIs(reader.loop_budget.view(messages), messages)
        self.assertIs(reader.loop_budget.view(messages), messages)
        payload = reader.loop_budget.payload(messages, [], {})
        self.assertEqual(payload['messages'][0]['content'], content)
        events = [s for s in reader.steps if s['step'] == 'record_compact_view_fallback']
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]['sent'], events[0]['reason']), ('full_form', 'view_error:TypeError'))
        # Any other unexpected fault takes the same path.
        reader.compact_view.cache.clear()
        with patch.object(CV, 'packet', side_effect=RuntimeError('boom')):
            host = [reader.message()]
            self.assertIs(reader.loop_budget.view(host), host)
        self.assertEqual([s['reason'] for s in reader.steps if s['step'] == 'record_compact_view_fallback'][-1],
                         'view_error:RuntimeError')

    def test_delivery_registers_from_host_messages_and_citations_are_unchanged(self):
        self.add_document('入院记录', 1, 1)
        self.add_document('费用清单', 4, 5)
        reports = []
        line = self.pages[5][1]
        draft = dict(encounter_ref={k: self.context[k] for k in ('encounter_id', 'version_id')}, issues=[], notes=[],
                     ledger=[], gaps=[], facts=[
                         dict(fact_id='f1', dimension='fee', record_refs=[dict(source_ref=line['source_ref'])]),
                         dict(fact_id='f2', dimension='fee', record_refs=[dict(source_ref='r-1-0')]),
                         dict(fact_id='f3', dimension='fee', record_refs=[dict(source_ref=line['source_ref'],
                              subrange=dict(start=0, end=line['end'] + 5))]),
                         dict(fact_id='f4', dimension='fee', record_refs=[dict(source_ref='forged-ref')])])
        for disabled in (False, True):
            self.setUp(); self.add_document('入院记录', 1, 1); self.add_document('费用清单', 4, 5)
            with patch.object(CV, 'packet', lambda m: m) if disabled else patch.object(CV, 'CACHE_SIZE', 64):
                reader = self.make([declaration('record.original_pages', dict(document_types=['入院记录']), key='admission'), self.fee()])
                messages = [reader.message()]
                sent = reader.loop_budget.view(messages)
                self.assertEqual(sent is messages, disabled)
                # The transport observer is given host messages; the view is never registered.
                reader.input_sent(messages)
                step = next(s for s in reader.steps if s['step'] == 'material_model_delivery')
                finding = reader.dispatch('record_finding', dict(label='x', status='supported',
                    source_ref='forged-ref', quote='项')).payload
                result = reader.finish(json.dumps(draft, ensure_ascii=False))
            reports.append((sorted((r['source_ref'], r['start'], r['end']) for r in step['record_ranges']),
                            finding.get('error_code'), result['status'],
                            json.dumps(result['output_object'].get('facts'), ensure_ascii=False, sort_keys=True),
                            json.dumps(result['audit'].get('rejections'), ensure_ascii=False, sort_keys=True)))
        self.assertEqual(reports[0], reports[1])
        self.assertEqual(reports[0][1], 'finding_source_not_delivered')
        self.assertTrue(reports[0][0])

    def test_history_receipts_are_smaller_in_the_view_and_compaction_still_runs(self):
        self.add_document('费用清单', 4, 9, lines=8, width=60)
        reader = self.make([self.fee()])
        reader.findings_enabled = False
        messages = [dict(role='system', content='system'), dict(role='user', content='check'), reader.message()]
        reader.input_sent(messages)
        budget = reader.loop_budget
        before = estimate_tokens(budget.payload(messages, [], {}))
        budget.message_compactor(messages, [], {}, force=True)
        after = estimate_tokens(budget.payload(messages, [], {}))
        step = next(s for s in reader.steps if s['step'] == 'record_context_compaction')
        self.assertEqual((step['input_tokens_before'], step['input_tokens_after']), (before, after))
        self.assertLess(after, before)
        packets = json.loads(budget.view(messages)[-1]['content'])['prepared_materials']
        fee = next(p for p in packets if 'delivered_format' in p)
        self.assertTrue(all(len(line) == 3 for page in fee['items'] for line in page['delivered']))
        host = json.loads(messages[-1]['content'])['prepared_materials']
        receipts = next(m for m in host if m['items'] and 'previously_delivered_original' in m['items'][0])
        self.assertEqual([CV.visible(r) for r in receipts['items']], CV.expand(fee['items']))

    def test_finalize_sends_view_and_registers_host_messages(self):
        budget = ToolLoopBudget(SimpleNamespace())
        view = CV.CompactView([])
        budget.message_view = view.messages
        text = '收费第1页第0行'
        host = dict(role='user', content=json.dumps(dict(prepared_materials=[dict(block_id='record.original_pages',
            items=[dict(text=text, source=dict(source_ref='r', start=0, end=len(text), page_no=1, unit_id='u',
                                               citation_eligible=True))])]),
            ensure_ascii=False))
        seen, observed = [], []
        budget.input_observer = observed.append
        def call_model(messages, tools, **kwargs):
            seen.append(copy.deepcopy(messages))
            return dict(content='{"ok":true}', finish_reason='stop')
        result = budget.finalize([dict(role='system', content='s'), host], call_model=call_model, kwargs={}, reason='max_steps')
        self.assertEqual(result['output'], '{"ok":true}')
        self.assertIn('"lines"', seen[0][1]['content'])
        self.assertEqual(observed[0][1]['content'], host['content'])


if __name__ == '__main__':
    unittest.main()
