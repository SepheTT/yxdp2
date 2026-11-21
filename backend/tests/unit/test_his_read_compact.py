from contextlib import nullcontext
"""Compact HIS model views, lossless ranges and host-only provenance recovery."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from tests.unit.test_patient_record_tool_catalog import CatalogFixture
from tests.unit import test_record_skill_input as record
from tests.support.his_facts import snapshot, detail
from app.services import patient_record_slim_tools as slim, patient_record_runtime_source as runtime
from app.services import patient_record_run_context as contexts, patient_record_qa_evidence as evidence
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from app.services.material_blocks.assembly import Preparation, DeliverySet, assemble
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.skill_input import RecordSkillInput, RECORD_CONTEXT_WINDOW_NOTICE
from app.services.patient_record_output_budget import size, BUDGETS, ENVELOPE_RESERVE


class HisReadCompactTests(CatalogFixture):
    def setUp(self):
        super().setUp()
        self.snapshot_material = self.stack.enter_context(patch.object(runtime, 'snapshot_material'))
        self.stack.enter_context(patch('app.services.patient_record_access.version', return_value={}))
        self.stack.enter_context(patch.object(contexts, 'load_user', return_value=SimpleNamespace(user_id='owner')))
        self.set_snapshot(*(dict(detail(str(i)), data_content='医嘱甲药 1 mg；😀\n'*6) for i in range(90)))

    def set_snapshot(self, *rows):
        self.frozen = snapshot(*rows)
        self.snap = dict(parse_run_id='p', units=self.frozen['units'], payload=SimpleNamespace(data=self.frozen['details']))
        self.directory = dict(items=self.frozen['documents'])
        self.ctx.update(source_kind='mda_medcase', generation_id=None, directory=self.directory)
        self.snapshot_material.return_value = self.snap, self.directory
        self.doc = self.directory['items'][0]['document_id']

    def read(self, **args):
        return catalog.execute_general_tool(None, 'run', 'patient_record_read_original', args)

    def test_snapshot_range_replay_and_exact_continuation_receipts(self):
        self.set_snapshot(*(dict(detail(str(i)), data_content='合' * (2200 if i == 42 else 160))
                            for i in range(1, 63)))
        ids = self.directory['items'][0]['unit_ids']
        self.assertEqual(len(ids), 62)
        pages = self.collect(record_document_id=self.doc, start_unit_id=ids[41], end_unit_id=ids[61])
        self.assertEqual(pages[0]['items'][0]['source']['unit_id'], ids[41])
        self.assertTrue(pages[0]['has_more'])
        self.assertFalse(pages[-1]['has_more'])
        self.assertTrue(all(p['record_document_id'] == self.doc for p in pages))
        rows = [i for p in pages for i in p['items']]
        self.assertEqual(list(dict.fromkeys(i['source']['unit_id'] for i in rows)), ids[41:62])
        self.assertEqual(set(self.receipts), {i['source']['source_ref'] for i in rows})
        cursor_by_unit = dict.fromkeys(ids[41:62], 0)
        lengths = {u['unit_id']: len(u['full_text']) for u in self.snap['units'][41:62]}
        for item in rows:
            source = item['source']
            uid = source['unit_id']
            self.assertEqual(source['start'], cursor_by_unit[uid])
            cursor_by_unit[uid] = source['end']
            claim = {**source, 'excerpt': item['text']}
            self.assertTrue(evidence.validate_citation(None, self.ctx, claim))
            self.assertFalse(evidence.validate_citation(None, self.ctx, {**claim, 'end': source['end'] + 1}))
            self.assertFalse(evidence.validate_citation(None, self.ctx, {**claim, 'excerpt': '非原文'}))
            self.assertFalse(evidence.validate_citation(None, self.ctx, {**claim, 'unit_id': ids[40]}))
        self.assertEqual(cursor_by_unit, lengths)
        tail = pages[0]['items'][-1]['source']
        saved = self.receipts[pages[0]['continuation']]['snapshot_continuation']
        next_source = pages[1]['items'][0]['source']
        self.assertEqual(pages[0]['continuation'], tail['source_ref'])
        self.assertEqual(saved, [ids[41:62], ids[41:62].index(next_source['unit_id']), next_source['start'], None])

    def test_snapshot_range_continuation_stops_before_document_end(self):
        self.set_snapshot(*(dict(detail(str(i)), data_content='合' * 350) for i in range(1, 63)))
        ids = self.directory['items'][0]['unit_ids']
        self.assertEqual(len(ids), 62)
        pages = self.collect(record_document_id=self.doc, start_unit_id=ids[29], end_unit_id=ids[49])
        self.assertGreater(len(pages), 1)
        self.assertTrue(all(page['has_more'] for page in pages[:-1]))
        self.assertFalse(pages[-1]['has_more'])
        self.assertIsNone(pages[-1]['continuation'])
        rows = [item for page in pages for item in page['items']]
        delivered = [item['source']['unit_id'] for item in rows]
        self.assertEqual(list(dict.fromkeys(delivered)), ids[29:50])
        self.assertTrue(set(delivered).isdisjoint(ids[50:]))
        self.assertEqual(set(self.receipts), {item['source']['source_ref'] for item in rows})
        for item in rows:
            claim = {**item['source'], 'excerpt': item['text']}
            self.assertTrue(evidence.validate_citation(None, self.ctx, claim))
            self.assertFalse(evidence.validate_citation(None, self.ctx, {**claim, 'unit_id': ids[50]}))

    def test_snapshot_ranges_follow_directory_order_and_default_to_document_edges(self):
        self.set_snapshot(*(detail(str(i)) for i in range(5)), detail('another', source='TEMPORARY_ORDER'))
        ids = self.directory['items'][0]['unit_ids']
        self.snap['units'].reverse()  # The requested range follows the directory, even if storage order differs.
        for doc in ({}, {'record_document_id': self.doc}):
            for selection, expected in (
                ({'start_unit_id': ids[1], 'end_unit_id': ids[3]}, ids[1:4]),
                ({'start_unit_id': ids[2], 'end_unit_id': ids[2]}, ids[2:3]),
                ({'start_unit_id': ids[2]}, ids[2:]),
                ({'end_unit_id': ids[2]}, ids[:3]),
            ):
                with self.subTest(document_given=bool(doc), selection=selection):
                    payload = self.read(**doc, **selection)
                    self.assertEqual([i['source']['unit_id'] for i in payload['items']], expected)
                    self.assertEqual(payload['record_document_id'], self.doc)
                    self.assertIsNone(payload['continuation'])

    def test_snapshot_invalid_range_never_registers_or_activates_receipts(self):
        from app.services.tool_runtime.bound_document_input import correctable_record_error
        self.set_snapshot(detail('a'), detail('b'), detail('c', source='TEMPORARY_ORDER'))
        first, last = self.directory['items'][0]['unit_ids']
        foreign, = self.directory['items'][1]['unit_ids']
        ref = self.read(unit_id=first)['items'][0]['source']['source_ref']
        invalid = 'PATIENT_RECORD_UNIT_RANGE_INVALID'
        missing = 'PATIENT_RECORD_SOURCE_INVALID'
        cases = [
            (422, invalid, dict(record_document_id=self.doc, start_unit_id=foreign)),
            (422, invalid, dict(record_document_id=self.doc, end_unit_id=foreign)),
            (422, invalid, dict(start_unit_id=first, end_unit_id=foreign)),
            (422, invalid, dict(start_unit_id=last, end_unit_id=first)),
            (404, missing, dict(start_unit_id='missing', end_unit_id=last)),
            (404, missing, dict(start_unit_id=first, end_unit_id='missing')),
        ]
        for key, value in [('unit_id', first), ('continuation', ref), ('source_ref', ref)]:
            cases.append((422, invalid, {'start_unit_id': first, key: value}))
        for key in ('continuation', 'source_ref'):
            cases.append((404, missing, {'start_unit_id': first, key: 'expired'}))
        cases.append((422, 'PATIENT_RECORD_UNIT_IDS_EXCLUSIVE', dict(start_unit_id=first, unit_ids=[first])))
        original_receipts = copy.deepcopy(self.receipts)
        adapter = SimpleNamespace(conn=None, context=self.ctx)
        with patch.object(evidence, 'register', wraps=evidence.register) as register, \
             patch.object(evidence, 'mark_returned', wraps=evidence.mark_returned) as activate:
            for status, error, args in cases:
                with self.subTest(args=args):
                    expired = 'expired' in args.values()
                    contexts.receipt_context.side_effect = HTTPException(404, missing) if expired else None
                    register.reset_mock()
                    activate.reset_mock()
                    with self.assertRaises(HTTPException) as caught:
                        self.read(**args)
                    self.assertEqual((caught.exception.status_code, caught.exception.detail), (status, error))
                    if expired:
                        payload = correctable_record_error(adapter, 'patient_record_read_original', args,
                                                           caught.exception).payload
                        self.assertEqual((payload['retryable'], payload['reason']), (True, missing))
                        self.assertIn('record_document_id', payload['notice'])
                        self.assertNotIn('页码', payload['notice'])
                        if 'continuation' in args:
                            self.assertIn('请去掉失效的 continuation', payload['notice'])
                    register.assert_not_called()
                    activate.assert_not_called()
                    self.assertTrue(self.receipts == original_receipts)

    def test_snapshot_same_range_read_for_three_material_types(self):
        self.set_snapshot(detail('medication'),
            dict(detail('billing', typ='BILLING_ITEM', source='BILLING'), data_content='合成医保收费项目'),
            dict(detail('lab', typ='LAB_ITEM', source='LABORATORY_REPORT'), data_content='合成检验结果'))
        self.assertEqual(len(self.directory['items']), 3)
        for document in self.directory['items']:
            with self.subTest(source=document['source_code']):
                uid, = document['unit_ids']
                page = self.read(record_document_id=document['document_id'], start_unit_id=uid, end_unit_id=uid)
                self.assertEqual([i['source']['unit_id'] for i in page['items']], [uid])
                self.assertTrue(evidence.validate_citation(None, self.ctx, page['items'][0]['source']))

    def test_snapshot_argument_corrections_use_snapshot_locators(self):
        from app.services.tool_runtime.bound_document_input import correctable_record_error
        first, last = self.directory['items'][0]['unit_ids'][:2]
        ref = self.read(unit_id=first)['items'][0]['source']['source_ref']
        adapter = SimpleNamespace(conn=None, context=self.ctx)
        for args, reason in (
            ({'page_no': 1}, 'PATIENT_RECORD_SOURCE_UNSUPPORTED'),
            ({'record_document_id': self.doc, 'start_unit_id': last, 'end_unit_id': first},
             'PATIENT_RECORD_UNIT_RANGE_INVALID'),
            ({'continuation': ref}, 'PATIENT_RECORD_CONTINUATION_INVALID'),
            ({'continuation': 'expired'}, 'PATIENT_RECORD_SOURCE_INVALID'),
            ({'unit_id': 'missing'}, 'PATIENT_RECORD_SOURCE_INVALID'),
        ):
            with self.subTest(reason=reason, params=tuple(args)):
                with self.assertRaises(HTTPException) as caught:
                    self.read(**args)
                payload = correctable_record_error(adapter, 'patient_record_read_original', args, caught.exception).payload
                self.assertEqual((payload['ok'], payload['retryable'], payload['citation_eligible'], payload['reason']),
                                 (False, True, False, reason))
                self.assertNotIn('页码', payload['notice'])
                for locator in ('unit_id', 'unit_ids', 'start_unit_id', 'end_unit_id', 'record_document_id', 'continuation'):
                    self.assertIn(locator, payload['notice'])

    def test_pdf_argument_corrections_keep_page_guidance(self):
        from app.services.tool_runtime.bound_document_input import correctable_record_error
        adapter = SimpleNamespace(conn=None, context={**self.ctx, 'source_kind': 'pdf'})
        for reason, hint in (
            ('PATIENT_RECORD_PAGE_ARGUMENT_INVALID', '先查目录确认物理页码和单元ID'),
            ('PATIENT_RECORD_UNIT_RANGE_INVALID', '先查目录确认物理页码和单元ID'),
            ('PATIENT_RECORD_CONTINUATION_INVALID', '去掉 continuation 并按页码重新读取'),
        ):
            with self.subTest(reason=reason):
                payload = correctable_record_error(adapter, 'patient_record_read_original', {},
                                                   HTTPException(422, reason)).payload
                self.assertIn(hint, payload['notice'])

    def test_batch_units_use_single_read_receipt_coordinates_and_same_budget(self):
        selected = self.snap['units'][:20]
        singles = [self.read(unit_id=u['unit_id']) for u in selected]
        expected = [(i['source']['unit_id'],i['source']['start'],i['source']['end'],i['text'])
            for p in singles for i in p['items']]
        self.receipts.clear()
        batches = self.collect(unit_ids=[u['unit_id'] for u in selected])
        actual = [(i['source']['unit_id'],i['source']['start'],i['source']['end'],i['text'])
            for p in batches for i in p['items']]
        # The final unit of a packed page can be split by the shared size cap;
        # the original intervals must still reconstruct each single read.
        for uid,a,b,text in expected:
            pieces = [r for r in actual if r[0] == uid]
            self.assertEqual(''.join(r[3] for r in pieces),text)
            self.assertEqual((pieces[0][1],pieces[-1][2]),(a,b))
            self.assertTrue(all(left[2] == right[1] for left,right in zip(pieces,pieces[1:])))
        self.assertLess(len(batches),len(singles))
        self.assertEqual(len(self.receipts),len(actual))
        for receipt in self.receipts.values():
            self.assertTrue(receipt['returned'])
            self.assertEqual(receipt['version_id'],'v')
        self.receipts.clear()
        with self.assertRaises(HTTPException):
            self.read(unit_ids=[selected[0]['unit_id'],'foreign-unit'])
        self.assertFalse(self.receipts)
        with self.assertRaises(Exception):
            self.read(unit_ids=[u['unit_id'] for u in self.snap['units'][:21]])

    def collect(self, **args):
        payloads = []
        while True:
            payload = self.read(**args); payloads.append(payload)
            self.assertLessEqual(size(dict(ok=True, **payload)), BUDGETS[payload['tool']])
            self.assertLessEqual(size({k:v for k,v in payload.items() if k not in
                ('tool','qa_run_id','tool_call_id','general_run_id','encounter_id','version_id','parse_run_id')}),
                payload.get('output_budget', BUDGETS[payload['tool']])-ENVELOPE_RESERVE)
            if not payload['continuation']: break
            args = dict(continuation=payload['continuation'])
            self.assertLess(len(payloads), 200)
        return payloads

    def assert_lossless(self, payloads):
        rows = [i for p in payloads for i in p['items']]
        for u in self.snap['units']:
            parts = [i for i in rows if i['source']['unit_id'] == u['unit_id']]
            self.assertEqual(''.join(i['text'] for i in parts), u['full_text'])
            cursor = 0
            for i in parts:
                self.assertEqual(i['source']['start'], cursor)
                cursor = i['source']['end']
            self.assertEqual(cursor, len(u['full_text']))
        self.assertEqual(set(self.receipts), {i['source']['source_ref'] for i in rows})
        for p in payloads:
            for i in p['items']:
                s = i['source']; r = self.receipts[s['source_ref']]
                self.assertTrue(r['returned'])
                self.assertEqual(r['tool_call_id'], p['tool_call_id'])
                self.assertEqual(r['excerpt'], i['text'])
                self.assertTrue({'locator','original_source_url','content_hash','snapshot_continuation'} <= r.keys())
                self.assertEqual(set(s) - {'unit_length'}, {'source_ref','unit_id','start','end','source_date'})
                self.assertEqual(s['source_date'], '2026-01-01')
                self.assertEqual('unit_length' in s, s['start'] != 0 or s['end'] != r['unit_length'])

    def test_many_units_bounded_compact_and_only_delivered_receipts(self):
        payloads = self.collect(record_document_id=self.doc)
        self.assertLess(len(payloads), 10)
        self.assertGreater(len(payloads[0]['items']), 1)
        self.assert_lossless(payloads)
        self.assertTrue(all(p['quality']=='snapshot_original' and p['citation_eligible'] and
                            p['record_document_id']==self.doc for p in payloads))

    def test_long_escaped_unicode_ranges_and_small_budget_are_lossless(self):
        self.snap['units'][:] = self.snap['units'][:1]
        u = self.snap['units'][0];u['full_text'] = '\x00"\\😀中\n'*1800
        self.directory['items'][0]['unit_ids'] = [u['unit_id']]
        with patch.dict(BUDGETS, patient_record_read_original=2600):
            payloads = self.collect(record_document_id=self.doc)
        self.assertGreater(len(payloads), 2)
        self.assert_lossless(payloads)

    def test_legacy_snapshot_continuation_and_match_window(self):
        from app.services.patient_record_qa_contract import ToolInput
        from app.services import patient_record_tools as old
        legacy = old._snapshot_read_original(None, self.ctx, {}, {},
            ToolInput(tool='patient_record_read_original', binding_revision=1, record_document_id=self.doc),
            'legacy', byte_budget=1800, max_items=1)
        evidence.mark_returned(None, self.ctx, 'legacy', legacy)
        resumed = self.collect(continuation=legacy['continuation'])
        self.assertEqual(resumed[0]['items'][0]['source']['unit_id'], self.snap['units'][1]['unit_id'])
        self.assertEqual(sum(len(i['text']) for p in resumed for i in p['items']),
                         sum(len(u['full_text']) for u in self.snap['units'][1:]))
        u = self.snap['units'][0];u['full_text'] = '前言。前句。目标药。后句。末句。'
        r = evidence.register(None, self.ctx, 'search', unit_id=u['unit_id'], page_no=None,
            representation='full_text', start=6, end=9, text=u['full_text'], quality='snapshot_original',
            match_start=6, match_end=9)
        self.receipts[r['source_ref']]['returned'] = True
        p = self.read(source_ref=r['source_ref'], match_context=True)
        lo, hi = evidence.match_window(u['full_text'],6,9)
        self.assertEqual(''.join(i['text'] for i in p['items']),u['full_text'][lo:hi])

    def test_overview_counts_no_unit_or_detail_lists_or_fragments(self):
        p = catalog.execute_general_tool(None, 'run', 'patient_record_overview', {})
        self.assertEqual(len(p['items']), 1)
        self.assertEqual(p['items'][0]['count'],90)
        self.assertFalse({'unit_ids','detail_ids','kind'} & p['items'][0].keys())
        self.assertLess(size(p),4000)

    def test_full_source_merges_response_identity_without_database(self):
        p = self.read(unit_id=self.snap['units'][0]['unit_id'])
        s = p['items'][0]['source']
        full = slim.full_source(p, s)
        receipt = self.receipts[s['source_ref']]
        for k in ('version_id','parse_run_id','encounter_id','general_run_id','qa_run_id','tool_call_id','unit_id','start','end'):
            self.assertEqual(full[k], receipt[k])
        self.assertEqual((full['page_no'], full['source_kind'], full['citation_eligible']), (None, 'mda_medcase', True))
        # Host provenance (locator/URLs) stays server-side; citation checks resolve it from the receipt.
        self.assertFalse({'locator','original_source_url','snapshot_continuation'} & full.keys())

    def test_original_pages_reads_document_and_obeys_max_packages(self):
        calls = []
        def dispatch(name, args):
            calls.append((name, dict(args)))
            return catalog.execute_general_tool(None,'run',name,args)
        delivery = DeliverySet(self.ctx);delivery.skill_defined_scope=True
        prep = Preparation(dispatch, RunBudget(), delivery)
        with nullcontext():
            packet = assemble(prep, BLOCKS['record.original_pages'],
                dict(document_types=[self.directory['items'][0]['document_type']],max_packages=1), 120000)
        reads = [a for n,a in calls if n=='patient_record_read_original']
        self.assertEqual(reads,[{'record_document_id':self.doc}])
        self.assertTrue(any(g['code']=='original_partial' for g in packet['gaps']))
        nav = next(iter(prep.navigation_pages.values()))
        self.assertEqual(nav['locations'],[{'record_document_id':self.doc}])
        reader = object.__new__(RecordSkillInput); reader.context=self.ctx
        reader.materials=[packet]; reader.delivery=delivery;reader._supplement_sources=[]
        self.assertFalse(reader._location_delivered(nav['locations'][0]))
        remaining = self.collect(continuation=next(s['snapshot_continuation'] and s['source_ref']
            for s in reversed(list(self.receipts.values())) if s.get('snapshot_continuation')))
        reader._supplement_sources = [self.receipts[i['source']['source_ref']] for p in remaining for i in p['items']]
        delivery.activate([packet])
        self.assertTrue(reader._location_delivered(nav['locations'][0]))
        reader._supplement_sources[-1] = dict(reader._supplement_sources[-1], end=1)
        self.assertFalse(reader._location_delivered(nav['locations'][0]))
        from app.services.tool_runtime.registry import ToolDispatchResult
        reader.preparation=prep; reader.conn=None; reader.cancelled=lambda:False
        reader.delivery.facts_first=False
        reader.tool_set=SimpleNamespace(dispatch=lambda n,a:ToolDispatchResult(dispatch(n,a)))
        payload=reader.dispatch('patient_record_read_original',dict(read_ref=nav['object_id'])).payload
        self.assertTrue(payload['items'])
        self.assertEqual(calls[-1],('patient_record_read_original',{'record_document_id':self.doc}))


class HisSupplementTests(unittest.TestCase):
    setUp = record.RecordSkillInputTests.setUp
    make = record.RecordSkillInputTests.make
    dispatch = record.RecordSkillInputTests.dispatch

    def test_actual_supplement_counts_locator_location_by_unit(self):
        reader = self.make()
        self.source.update(page_no=None, source_kind='mda_medcase',
            locator=dict(kind='snapshot_detail', detail_id='server-owned'))
        payload = dict(ok=True, tool='patient_record_read_original', source_kind='mda_medcase', citation_eligible=True,
            **{k:self.context[k] for k in ('qa_run_id','general_run_id','encounter_id','version_id','parse_run_id')},
            items=[dict(text=self.source['excerpt'], source=dict(source_ref='record', unit_id='unit',
                start=0, end=self.source['end']))])
        reader.returned('patient_record_read_original', payload)
        reader.input_sent([dict(role='tool', content=json.dumps(payload))])
        loc = {k:self.source[k] for k in ('page_no','unit_id','version_id','parse_run_id','locator')}
        # unit_id names the detail segment within this version/parse; no locator round trip is needed.
        self.assertTrue(reader._location_delivered(loc))
        self.assertFalse(reader._location_delivered(dict(loc, unit_id='other')))
        self.assertFalse(reader._location_delivered(dict(loc, version_id='other')))

    def test_document_delivery_windows_carry_response_identity(self):
        from app.services.tool_runtime.document_delivery import DocumentDelivery
        reader = self.make()
        payload = dict(tool='patient_record_read_original', source_kind='mda_medcase', citation_eligible=True,
            **{k:self.context[k] for k in ('qa_run_id','general_run_id','encounter_id','version_id','parse_run_id')},
            items=[dict(text=self.source['excerpt'], source=dict(source_ref='record', unit_id='unit',
                start=0, end=self.source['end']))])
        delivery = DocumentDelivery(self.registry, reader.loop_budget, [])
        # No host connection: windows never need a database round trip.
        delivery.returned('patient_record_read_original', payload)
        full = self.registry.delivery_windows['record']['source']
        for k in ('version_id','parse_run_id','encounter_id','unit_id'):
            self.assertEqual(full[k], payload.get(k, 'unit'))
        self.assertIsNone(full['page_no'])
        self.assertFalse(delivery.allows('record',0,self.source['end']))
        delivery.input_sent([dict(role='tool',content=json.dumps(payload))])
        self.assertTrue(delivery.allows('record',0,self.source['end']))

    def test_findings_and_context_window_keep_his_delivery_reference(self):
        reader = self.make(findings_enabled=True)
        reader.conn = object()
        text = '合成医嘱甲药 1 mg；' * 1000
        self.source.update(page_no=None, source_kind='mda_medcase', excerpt=text,
            end=len(text), unit_length=len(text), content_hash=evidence.digest(text),
            locator=dict(kind='snapshot_detail'), locators=[])
        payload = dict(ok=True, tool='patient_record_read_original', source_kind='mda_medcase',
            **{k:self.context[k] for k in ('qa_run_id','general_run_id','encounter_id','version_id','parse_run_id')},
            items=[dict(text=text, source=dict(source_ref='record', unit_id='unit',start=0,end=len(text)))])
        reader.returned('patient_record_read_original',payload)
        messages = [dict(role='tool',content=json.dumps(payload,ensure_ascii=False))]
        reader.input_sent(messages)
        self.enterContext(patch('app.services.patient_record_result_contract._record_ref',return_value=(self.source,None)))
        finding = reader.record_finding(dict(label='合成用药',status='supported',source_ref='record',quote='甲药 1 mg'))
        self.assertTrue(finding['ok'],finding)
        reader.returned('record_finding',finding)
        messages.append(dict(role='tool',content=json.dumps(finding,ensure_ascii=False)))
        reader.input_sent(messages)
        latest = copy.deepcopy(messages[-1])
        before = copy.deepcopy(reader.delivery.ranges)
        reader.loop_budget.max_input = 4000
        reader.compact_history(messages,[],{},force=True)
        compact = json.loads(messages[0]['content'])
        self.assertEqual(compact,dict(tool='patient_record_read_original',notice=RECORD_CONTEXT_WINDOW_NOTICE))
        self.assertEqual(messages[-1],latest)
        self.assertEqual(reader.delivery.ranges,before)
        self.assertTrue(reader.record_finding(dict(label='合成用药',status='supported',source_ref='record',quote='甲药 1 mg'))['ok'])


class HisBasisProvenanceTests(unittest.TestCase):
    def test_accepted_compact_basis_takes_verified_receipt_provenance(self):
        from app.services import check_items_contract as items
        locator = dict(kind='snapshot_detail', version_id='v', parse_run_id='p', snapshot_sha256='s',
                       manifest_sha256='m', detail_id='d', unit_id='detail:ZA:0', record_document_id='doc')
        receipt = dict(source_kind='mda_medcase', unit_id='detail:ZA:0', page_no=None, locator=locator, locators=[],
                       original_source_url='/snapshot/details/d', original_source_urls=[], source_date='2026-01-01',
                       record_document_id='doc', excerpt='x')
        compact = dict(source_ref='r', unit_id='detail:ZA:0', page_no=None, start=0, end=1)
        self.assertNotEqual(items.source_location(compact), items.source_location(receipt))
        with patch('app.services.patient_record_result_contract._record_ref', return_value=(receipt, None)):
            restored = dict(compact, **items.snapshot_provenance(None, 'run', 'r', None))
        self.assertEqual(items.source_location(restored), items.source_location(receipt))
        self.assertEqual(restored['original_source_url'], '/snapshot/details/d')
        # A failed or non-snapshot receipt adds nothing.
        with patch('app.services.patient_record_result_contract._record_ref', return_value=(None, 'invalid_record_ref')):
            self.assertEqual(items.snapshot_provenance(None, 'run', 'r', None), {})
