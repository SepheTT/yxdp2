"""record.original_pages deliver_originals: declared pages are sent in facts-first input."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest

from app.services.material_blocks.contracts import validate_plan
from app.services.material_blocks.registry import BLOCKS, DELIVER_ORIGINALS_MAX_CHARS
from app.services.patient_record_qa_evidence import digest
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.material_blocks.skill_input import RecordSkillInput, CONTRACT
from types import SimpleNamespace
from tests.unit import test_record_skill_input as fixtures
from tests.unit.test_patient_record_material_blocks import INPUT, plan, declaration

NAMES = ('patient_record_overview', 'patient_record_medication_list', 'patient_record_list_records',
         'patient_record_read_original', 'search_skill_kb')


class DeclaredOriginalsTests(unittest.TestCase):
    setUp_base = fixtures.RecordSkillInputTests.setUp

    def setUp(self):
        self.setUp_base()
        self.documents = []
        # page_no -> list of line sources; record_document_id -> HIS units
        self.pages = {}
        self.his = {}

    def add_document(self, kind, first, last, *, lines=3, width=20):
        self.documents.append(dict(document_id=f'doc-{len(self.documents)}', type=kind,
                                   start_page=first, end_page=last, source_kind='pdf'))
        for page in range(first, last + 1):
            rows = []
            for n in range(lines):
                text = f'{kind}第{page}页第{n}行' + '项' * width
                ref = f'r-{page}-{n}'
                source = dict(self.source, source_ref=ref, page_no=page, unit_id=f'u{page}-{n}', excerpt=text,
                              start=0, end=len(text), unit_length=len(text), content_hash=digest(text))
                self.sources[ref] = source
                rows.append(source)
            self.pages[page] = rows

    def add_his(self, kind, text):
        doc_id = f'his-{len(self.documents)}'
        self.documents.append(dict(document_id=doc_id, record_document_id=doc_id, type=kind, source_kind='mda_medcase'))
        ref = f'r-{doc_id}'
        source = dict(self.source, source_ref=ref, page_no=None, unit_id=f'{doc_id}-u',
                      locator=dict(kind='snapshot_detail', record_document_id=doc_id, detail_id='a'),
                      excerpt=text, start=0, end=len(text), unit_length=len(text), content_hash=digest(text))
        self.sources[ref] = source
        self.his[doc_id] = [source]

    def dispatch(self, name, args):
        self.calls.append((name, copy.deepcopy(args)))
        payload = dict(ok=True, **{k: self.context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')})
        if name == 'patient_record_overview':
            payload.update(items=self.documents, total=len(self.documents), has_more=False)
        elif name == 'patient_record_read_original':
            rows = self.his.get(args.get('record_document_id')) if args.get('record_document_id') else self.pages.get(args.get('page_no'), [])
            if args.get('unit_id'):
                rows = [s for s in self.sources.values() if s['unit_id'] == args['unit_id']]
            payload.update(items=[dict(text=s['excerpt'], source=copy.deepcopy(s)) for s in rows or []], has_more=False)
        elif name == 'patient_record_list_records':
            payload.update(items=self.rows.get(args['category'], []), has_more=False)
        elif name == 'patient_record_medication_list':
            payload.update(items=[], has_more=False)
        elif name == 'search_skill_kb':
            payload.update(results=[])
        return ToolDispatchResult(payload)

    def make(self, blocks, *, capacity=None, findings_enabled=True):
        tool_set = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
            parameters=dict(type='object', properties={}))) for n in NAMES],
            executors={n: (lambda args, n=n: self.dispatch(n, args)) for n in NAMES})
        material_plan = plan(blocks, ledger_mode='not_applicable')
        version = dict(input_schema=INPUT, material_inputs={}, skill_config_json={
            'record_reading_contract': CONTRACT, 'material_plan': material_plan})
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=48000))
        if capacity is not None:
            from app.services.runtime_limits import apply_budget, derive_budget
            apply_budget(budget, derive_budget(dict(S=capacity, O=16384, capacity_source='fixture'), route='record', checks=[]))
        return RecordSkillInput(conn=None, run_id='run', context=self.context, version=version, tool_set=tool_set,
            registry=self.registry, loop_budget=budget, prompt='system', user_input='check', findings_enabled=findings_enabled)

    @staticmethod
    def fee(kind='费用清单', **kw):
        return declaration('record.original_pages', dict(document_types=[kind], deliver_originals=True), key='declared', **kw)

    def delivery_step(self, reader):
        reader.input_sent([reader.message()])
        return next(s for s in reader.steps if s['step'] == 'material_model_delivery')

    def test_default_declaration_stays_navigation_only_and_block_cap_unchanged(self):
        self.add_document('费用清单', 4, 5)
        reader = self.make([declaration('record.original_pages', dict(document_types=['费用清单']), key='admission')])
        self.assertFalse(any(name == 'patient_record_read_original' for name, _ in self.calls))
        material = reader.materials[0]
        self.assertEqual(material['items'], [])
        self.assertIn('original_navigation_only', [g['code'] for g in material['gaps']])
        self.assertEqual(self.delivery_step(reader)['record_ranges'], [])
        self.assertFalse(reader.preparation.declared_originals)
        # P1-3: the Block default and an undeclared plan keep the 16000 cap.
        self.assertEqual(BLOCKS['record.original_pages'].max_chars, 16000)
        over = plan([declaration('record.original_pages', dict(document_types=['费用清单']), max_chars=20000)], ledger_mode='not_applicable')
        with self.assertRaisesRegex(ValueError, 'block_budget'):
            validate_plan(over, INPUT)
        declared = plan([self.fee(max_chars=DELIVER_ORIGINALS_MAX_CHARS)], ledger_mode='not_applicable')
        self.assertEqual(validate_plan(declared, INPUT)['blocks'][0]['max_chars'], DELIVER_ORIGINALS_MAX_CHARS)
        with self.assertRaisesRegex(ValueError, 'block_budget'):
            validate_plan(plan([self.fee(max_chars=DELIVER_ORIGINALS_MAX_CHARS + 1)], ledger_mode='not_applicable'), INPUT)

    def test_declared_pages_are_sent_traced_and_citable(self):
        self.add_document('入院记录', 1, 1)
        self.add_document('费用清单', 4, 5)
        reader = self.make([declaration('record.original_pages', dict(document_types=['入院记录']), key='admission'), self.fee()])
        read_pages = sorted(a['page_no'] for n, a in self.calls if n == 'patient_record_read_original')
        self.assertEqual(read_pages, [4, 5])
        step = self.delivery_step(reader)
        sent = {r['source_ref'] for r in step['record_ranges']}
        self.assertEqual(sent, {s['source_ref'] for p in (4, 5) for s in self.pages[p]})
        self.assertTrue(all(reader.delivery.allows(r['source_ref'], r['start'], r['end']) for r in step['record_ranges']))
        self.assertFalse(reader.delivery.allows('r-1-0', 0, 5))
        # The model may cite a declared page without reading it again.
        line = self.pages[5][1]
        ok = reader.dispatch('record_finding', dict(label='收费行', status='supported',
            source_ref=line['source_ref'], quote=line['excerpt'][:8])).payload
        self.assertTrue(ok['ok'], ok)
        refused = reader.dispatch('record_finding', dict(label='入院', status='supported',
            source_ref='r-1-0', quote=self.pages[1][0]['excerpt'][:6])).payload
        self.assertEqual(refused['error_code'], 'finding_source_not_delivered')
        # Coverage counts the delivered PDF objects; nothing is pending.
        declared = next(m for m in reader.materials if reader._declared(m))
        self.assertNotIn('pending_reads', declared['coverage'])
        self.assertTrue(all(reader._object_delivered(o) for o in reader.preparation.enumerated_objects.values()))

    def test_document_types_share_one_code_path(self):
        for kind in ('医嘱单', '检验报告', '费用清单'):
            with self.subTest(kind=kind):
                self.setUp()
                self.add_document('医嘱单', 2, 3)
                self.add_document('检验报告', 6, 6)
                self.add_document('费用清单', 8, 9)
                expected = {'医嘱单': [2, 3], '检验报告': [6], '费用清单': [8, 9]}[kind]
                reader = self.make([self.fee(kind)])
                pages = sorted({r['source_ref'].split('-')[1] for r in self.delivery_step(reader)['record_ranges']}, key=int)
                self.assertEqual([int(p) for p in pages], expected)

    def test_trimmed_fragment_coverage_follows_all_physical_ranges_on_reread(self):
        self.add_document('费用清单', 4, 4, lines=3)
        physical = self.pages[4]
        text = ''.join(row['excerpt'] for row in physical)
        spans = []
        cursor = 0
        for row in physical:
            end = cursor + len(row['excerpt'])
            spans.append(dict(unit_id=row['unit_id'], start=row['start'], end=row['end'],
                              chunk_start=cursor, chunk_end=end))
            cursor = end
        prepared = dict(physical[0], source_ref='prepared-fragment', unit_id='record-fragment:prepare',
                        excerpt=text, end=len(text), unit_length=len(text), content_hash=digest(text),
                        physical_spans=spans)
        self.sources[prepared['source_ref']] = prepared
        self.pages[4] = [prepared]
        reader = self.make([self.fee()])
        obj, = reader.preparation.enumerated_objects.values()
        self.assertFalse(reader._object_delivered(obj))

        # Send only the first two units from the new read, with a fresh receipt.
        name = 'patient_record_read_original'
        head = dict(prepared, source_ref='reread-fragment', unit_id='record-fragment:reread',
                    excerpt=text[:spans[1]['chunk_end']], end=spans[1]['chunk_end'],
                    physical_spans=spans[:2])
        head.update(unit_length=head['end'], content_hash=digest(head['excerpt']))
        self.sources[head['source_ref']] = head
        for row, covered in ((head, False), (physical[-1], True)):
            args = dict(page_no=4, unit_id=row['unit_id'])
            payload = reader.dispatch(name, args).payload
            self.assertTrue(payload['ok'])
            reader.returned(name, payload, args)
            reader.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
            self.assertTrue(reader.delivery.allows(row['source_ref'], row['start'], row['end']))
            self.assertEqual(reader._object_delivered(obj), covered)
        self.assertFalse(reader.delivery.allows(prepared['source_ref'], 0, len(text)))

    def test_over_budget_trims_tail_with_gap_and_pending_pages_stay_readable(self):
        self.add_document('费用清单', 10, 21, lines=6, width=400)
        reader = self.make([self.fee()], capacity=20000)
        declared = next(m for m in reader.materials if reader._declared(m))
        codes = {g['code'] for g in declared['gaps']}
        self.assertTrue(codes & {'first_input_budget', 'block_budget'}, codes)
        self.assertEqual(reader.input_mode, 'summary')
        self.assertTrue(declared['items'], 'declared packet is trimmed, never withheld whole')
        self.assertNotIn(declared, reader.withheld_materials)
        step = self.delivery_step(reader)
        sent_pages = {self.sources[r['source_ref']]['page_no'] for r in step['record_ranges']}
        pending = [r['page_no'] for r in declared['coverage']['pending_reads']]
        self.assertTrue(pending)
        self.assertEqual(len(pending), len(set(pending)), 'one pending entry per page')
        self.assertIn(21, pending)
        self.assertTrue(set(range(10, 22)) - sent_pages <= set(pending))
        payload = reader.dispatch('patient_record_read_original', dict(page_no=pending[-1])).payload
        self.assertTrue(payload['items'])
        # Within the half-line threshold that the catalogue mode uses.
        mode = next(s for s in reader.steps if s['step'] == 'record_input_mode')
        self.assertLessEqual(mode['estimated_tokens']['declared_trimmed'], mode['threshold_tokens'])

    def test_block_full_stops_reading_and_lists_unread_pages(self):
        self.add_document('费用清单', 30, 49, lines=4, width=300)
        reader = self.make([self.fee(max_chars=8000)], capacity=200000)
        read_pages = [a['page_no'] for n, a in self.calls if n == 'patient_record_read_original']
        self.assertLess(len(read_pages), 20)
        declared = next(m for m in reader.materials if reader._declared(m))
        unread = [g for g in declared['gaps'] if g.get('pages_unread')]
        self.assertEqual(unread[0]['pages_unread'], 20 - len(read_pages))
        pending = [r['page_no'] for r in declared['coverage']['pending_reads']]
        self.assertIn(49, pending)

    def test_his_document_is_read_by_record_document_id(self):
        self.add_his('费用清单', '院内费用明细合成文本一行')
        reader = self.make([self.fee()])
        reads = [a for n, a in self.calls if n == 'patient_record_read_original']
        self.assertEqual(reads, [dict(record_document_id=self.documents[0]['record_document_id'])])
        step = self.delivery_step(reader)
        self.assertEqual([r['source_ref'] for r in step['record_ranges']], ['r-' + self.documents[0]['record_document_id']])

    def test_unfinished_page_pending_read_resumes_by_continuation(self):
        # P2-1: a read page whose first two packets went out but has a tail
        # lists the receipt continuation, not its page from the top.
        self.add_document('费用清单', 4, 5, lines=5)
        package, real = 2, self.dispatch
        def paged(name, args):
            if name != 'patient_record_read_original':
                return real(name, args)
            self.calls.append((name, copy.deepcopy(args)))
            if args.get('continuation'):
                page, index = self.cursor[args['continuation']]
            else:
                page, index = args['page_no'], 0
            rows = self.pages[page][index:index + package]
            more = index + package < len(self.pages[page])
            token = rows[-1]['source_ref'] if more else None
            if token:
                self.cursor[token] = (page, index + package)
            payload = dict(ok=True, **{k: self.context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
                           items=[dict(text=s['excerpt'], source=copy.deepcopy(s)) for s in rows],
                           has_more=more, continuation=token)
            return ToolDispatchResult(payload)
        self.cursor, self.dispatch = {}, paged
        reader = self.make([self.fee()])
        declared = next(m for m in reader.materials if reader._declared(m))
        self.assertIn('original_partial', [g['code'] for g in declared['gaps']])
        pending = declared['coverage']['pending_reads']
        # Rows 0-3 of each page were sent (2 packets x 2 rows); row 4 is the tail.
        self.assertEqual(pending, [dict(continuation='r-4-3'), dict(continuation='r-5-3')])
        tail = reader.dispatch('patient_record_read_original', pending[0]).payload
        self.assertEqual([i['source']['source_ref'] for i in tail['items']], ['r-4-4'])

    def test_trimmed_page_keeps_page_locator_not_continuation(self):
        # A page whose own rows were trimmed is re-read by page, from the top.
        self.add_document('费用清单', 10, 21, lines=6, width=400)
        reader = self.make([self.fee()], capacity=20000)
        declared = next(m for m in reader.materials if reader._declared(m))
        self.assertTrue(all('page_no' in r and 'continuation' not in r for r in declared['coverage']['pending_reads']))

    def test_undeclared_non_facts_first_run_keeps_main_delivery_ranges(self):
        # P2-2: without deliver_originals, a run lacking skill_loop_v1 keeps the
        # main-branch trace: PDF original_pages rows are not record_ranges and
        # do not enter delivery coordinates.
        self.add_document('入院记录', 1, 2)
        reader = self.make([declaration('record.original_pages', dict(document_types=['入院记录']), key='admission')])
        reader.delivery.facts_first = False
        material = reader.materials[0]
        material['items'] = [dict(text=s['excerpt'], source={k: s[k] for k in ('source_ref', 'start', 'end', 'page_no', 'unit_id')})
                             for p in (1, 2) for s in self.pages[p]]
        self.assertFalse(reader._declared(material))
        reader.input_sent([reader.message()])
        step = next(s for s in reader.steps if s['step'] == 'material_model_delivery')
        self.assertEqual(step['record_ranges'], [])
        self.assertEqual(reader._coordinates(reader.delivery)[0], [])

    # Declared runs: catalogue page rows name their locator, never a page_ hash.
    def catalogue_rows(self, reader):
        return [row for page in reader.record_index_pages for row in page['items']]

    def read_schema(self, reader):
        return next(s for s in reader.tool_set.schemas if s['function']['name'] == 'patient_record_read_original')

    def test_declared_page_rows_use_locator_and_drop_unused_read_ref(self):
        self.add_document('费用清单', 4, 5, lines=6, width=400)
        self.add_document('入院记录', 7, 7)
        self.add_his('费用清单', '院内费用明细合成文本一行')
        reader = self.make([self.fee(max_chars=4000), declaration('record.original_pages', dict(document_types=['入院记录']), key='admission')])
        self.assertIsNotNone(reader.compact_view)
        rows = self.catalogue_rows(reader)
        self.assertTrue(rows)
        self.assertTrue(all('read_ref' not in r and 'read_ref' not in r['read_args'] for r in rows), rows)
        args = [r['read_args'] for r in rows]
        self.assertIn(dict(page_no=5), args)
        self.assertIn(dict(page_no=7), args)
        self.assertIn(dict(record_document_id=self.documents[-1]['record_document_id']), args)
        message = reader.message()['content']
        import re
        self.assertEqual(re.findall(r'page_[0-9a-f]{20}', message), [])
        self.assertNotIn('read_ref', message)
        self.assertIn('目录 read_args', message)
        # No catalogue row uses read_ref, so the parameter leaves the schema.
        self.assertNotIn('read_ref', json.dumps(self.read_schema(reader), ensure_ascii=False))
        for row in rows:
            payload = reader.dispatch('patient_record_read_original', row['read_args']).payload
            self.assertTrue(payload['ok'] and payload['items'], row)
        # Same locator the old read_ref resolved to.
        nav = {o['object_id']: o for o in reader.index_snapshot}
        from app.services.material_blocks.record_index import page_locator
        self.assertEqual(sorted(map(json.dumps, args)), sorted(json.dumps(page_locator(o)) for o in nav.values()))

    def test_other_block_rows_keep_read_ref_and_schema(self):
        self.add_document('费用清单', 4, 4)
        self.rows['diagnosis'] = []
        reader = self.make([self.fee(), declaration('record.diagnoses')])
        reader.preparation.enumerated_objects[('record.diagnoses', 'diagnoses_d1')] = dict(
            block_id='record.diagnoses', object_id='diagnoses_d1', locations=[dict(page_no=1)], record_refs=[])
        from app.services.material_blocks.record_index import catalogue
        page_rows = catalogue(reader.index_objects(), page_args=True)['items']
        diag = next(r for r in page_rows if r['block'] == 'record.diagnoses')
        self.assertEqual(diag['read_args'], dict(read_ref='diagnoses_d1'))
        self.assertEqual(next(r for r in page_rows if r['block'] == 'record.original_pages')['read_args'], dict(page_no=4))
        # A run built with that object in its snapshot keeps the schema parameter.
        self.setUp()
        self.add_document('费用清单', 4, 4)
        from app.services.material_blocks import skill_input as SI
        original = SI.RecordSkillInput.index_objects
        def with_diag(this):
            return original(this) + [dict(block_id='record.diagnoses', object_id='diagnoses_d1', locations=[dict(page_no=1)], record_refs=[])]
        SI.RecordSkillInput.index_objects = with_diag
        try:
            reader = self.make([self.fee()])
        finally:
            SI.RecordSkillInput.index_objects = original
        self.assertIn('read_ref', self.read_schema(reader)['function']['parameters']['properties'])
        self.assertIn('目录 read_args', reader.message()['content'])

    def test_undeclared_run_keeps_page_read_ref(self):
        self.add_document('入院记录', 1, 2)
        reader = self.make([declaration('record.original_pages', dict(document_types=['入院记录']), key='admission')])
        self.assertIsNone(reader.compact_view)
        rows = self.catalogue_rows(reader)
        self.assertTrue(rows and all(r['read_ref'].startswith('page_') and r['read_args'] == dict(read_ref=r['read_ref']) for r in rows))
        self.assertIn('read_ref', self.read_schema(reader)['function']['parameters']['properties'])

    # Declared runs: re-reading a page the first packet sent in full.
    def page_reads(self):
        return [a for n, a in self.calls if n == 'patient_record_read_original']

    def test_reread_of_fully_sent_page_returns_notice_and_citation_still_verifies(self):
        self.add_document('费用清单', 4, 5)
        self.add_his('费用清单', '院内费用明细合成文本一行')
        reader = self.make([self.fee()])
        before = len(self.page_reads())
        # Prefetch is not affected: nothing is suppressed before the first send.
        self.assertIsNone(reader.first_full_pages)
        self.delivery_step(reader)
        his = self.documents[-1]['record_document_id']
        self.assertEqual(reader.first_full_pages, {json.dumps(dict(page_no=4)): dict(page_no=4),
            json.dumps(dict(page_no=5)): dict(page_no=5), json.dumps(dict(record_document_id=his), ensure_ascii=False): dict(record_document_id=his)})
        first = reader.dispatch('patient_record_read_original', dict(page_no=5)).payload
        again = reader.dispatch('patient_record_read_original', dict(page_no=5)).payload
        self.assertEqual(first, again, 'the same notice every time, never an error')
        self.assertIs(first['ok'], True)
        self.assertEqual(first['reread_suppressed'], dict(page_no=5, reason='first_packet_complete'))
        self.assertIn('prepared_materials', first['notice'])
        self.assertIn('页 5', first['notice'])
        self.assertNotIn('items', first)
        self.assertEqual(set(first), {'ok', 'reread_suppressed', 'citation_eligible', 'notice'})
        doc = reader.dispatch('patient_record_read_original', dict(record_document_id=his)).payload
        self.assertEqual(doc['reread_suppressed'], dict(record_document_id=his, reason='first_packet_complete'))
        full_text = reader.dispatch('patient_record_read_original', dict(page_no=4, representation='full_text')).payload
        self.assertIn('reread_suppressed', full_text)
        self.assertEqual(len(self.page_reads()), before, 'no read reached the record tool')
        steps = [s for s in reader.steps if s['step'] == 'reread_suppressed']
        self.assertEqual(steps, [dict(step='reread_suppressed', page_no=5, reason='first_packet_complete')] * 2
            + [dict(step='reread_suppressed', record_document_id=his, reason='first_packet_complete'),
               dict(step='reread_suppressed', page_no=4, reason='first_packet_complete')])
        # Delivery is unchanged: a first-packet row still verifies after the notice.
        line = self.pages[5][2]
        reader.input_sent([reader.message(), dict(role='tool', content=json.dumps(first, ensure_ascii=False))])
        ok = reader.dispatch('record_finding', dict(label='收费行', status='supported',
            source_ref=line['source_ref'], quote=line['excerpt'][:8])).payload
        self.assertTrue(ok['ok'], ok)
        # Any other locator shape reads as before.
        for args in (dict(page_no=5, unit_id='u5-0'), dict(unit_id='u5-1'), dict(page_no=5, representation='table_text')):
            payload = reader.dispatch('patient_record_read_original', args).payload
            self.assertNotIn('reread_suppressed', payload, args)
            self.assertTrue(payload['items'], args)

    def paged_pages(self, *, package=2, fail_continuation=False):
        real = self.dispatch
        def paged(name, args):
            if name != 'patient_record_read_original':
                return real(name, args)
            self.calls.append((name, copy.deepcopy(args)))
            if args.get('continuation') and fail_continuation and self.fail:
                return ToolDispatchResult(dict(ok=False, error_code='CONTINUATION_EXPIRED'))
            page, index = (self.cursor[args['continuation']] if args.get('continuation') else (args['page_no'], 0))
            rows = self.pages[page][index:index + package]
            more = index + package < len(self.pages[page])
            token = rows[-1]['source_ref'] if more else None
            if token:
                self.cursor[token] = (page, index + package)
            return ToolDispatchResult(dict(ok=True, tool='patient_record_read_original',
                **{k: self.context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
                items=[dict(text=s['excerpt'], source=copy.deepcopy(s)) for s in rows], has_more=more, continuation=token))
        self.cursor, self.fail, self.dispatch = {}, False, paged

    def send_read(self, reader, args):
        # The loop: dispatch, register the return, then the next request sends it.
        payload = reader.dispatch('patient_record_read_original', dict(args)).payload
        reader.returned('patient_record_read_original', payload, args)
        reader.input_sent([reader.message(), dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
        return payload

    def test_partially_sent_page_reread_returns_only_unsent_rows_then_notice(self):
        # Rows 0-3 of each page went out in the first packet (2 packets x 2
        # rows); rows 4-6 are the tail, two further packets.
        self.add_document('费用清单', 4, 5, lines=7)
        self.paged_pages()
        reader = self.make([self.fee()])
        self.delivery_step(reader)
        self.assertEqual(reader.first_full_pages, {})
        self.assertEqual(reader.first_partial_pages[json.dumps(dict(page_no=4))],
                         dict(location=dict(page_no=4), continuation='r-4-3', rows=4))
        self.assertFalse(reader.delivery.allows('r-4-4', 0, 5))
        first = self.send_read(reader, dict(page_no=4))
        self.assertEqual([i['source']['source_ref'] for i in first['items']], ['r-4-4', 'r-4-5'])
        self.assertEqual(first['reread_redirected'], dict(page_no=4, reason='first_packet_partial',
                                                          first_packet_rows=4, skipped_packets=0))
        self.assertIn('前 4 行', first['first_packet_notice'])
        self.assertEqual(self.calls[-1], ('patient_record_read_original', dict(continuation='r-4-3')))
        # Ordinary receipt and delivery: the sent tail rows become citable.
        line = self.pages[4][5]
        self.assertTrue(reader.delivery.allows(line['source_ref'], 0, len(line['excerpt'])))
        ok = reader.dispatch('record_finding', dict(label='收费行', status='supported',
            source_ref=line['source_ref'], quote=line['excerpt'][:8])).payload
        self.assertTrue(ok['ok'], ok)
        unsent = self.pages[4][6]
        refused = reader.dispatch('record_finding', dict(label='尾行', status='supported',
            source_ref=unsent['source_ref'], quote=unsent['excerpt'][:8])).payload
        self.assertEqual(refused['error_code'], 'finding_source_not_delivered')
        # Next whole-page read skips the delivered packet and returns the rest.
        second = self.send_read(reader, dict(page_no=4))
        self.assertEqual([i['source']['source_ref'] for i in second['items']], ['r-4-6'])
        self.assertEqual(second['reread_redirected']['skipped_packets'], 1)
        # Every row delivered: a short notice, the same each time, no error.
        third = reader.dispatch('patient_record_read_original', dict(page_no=4)).payload
        again = reader.dispatch('patient_record_read_original', dict(page_no=4)).payload
        self.assertEqual(third, again)
        self.assertEqual(third['reread_suppressed'], dict(page_no=4, reason='all_rows_delivered'))
        self.assertNotIn('items', third)
        steps = [(s['step'], s.get('page_no'), s['reason']) for s in reader.steps if s['step'] in ('reread_redirected', 'reread_suppressed')]
        self.assertEqual(steps, [('reread_redirected', 4, 'first_packet_partial')] * 2
                         + [('reread_suppressed', 4, 'all_rows_delivered')] * 2)
        # Page 5 is untouched by page 4's reads; other locators read as before.
        self.assertEqual([i['source']['source_ref'] for i in reader.dispatch(
            'patient_record_read_original', dict(page_no=5)).payload['items']], ['r-5-4', 'r-5-5'])
        top = reader.dispatch('patient_record_read_original', dict(page_no=4, unit_id='u4-0')).payload
        self.assertNotIn('reread_redirected', top)

    def test_tail_continuation_model_read_counts_as_delivered(self):
        # The model resumed by continuation itself: the page is complete.
        self.add_document('费用清单', 4, 4, lines=5)
        self.paged_pages()
        reader = self.make([self.fee()])
        self.delivery_step(reader)
        self.send_read(reader, dict(continuation='r-4-3'))
        payload = reader.dispatch('patient_record_read_original', dict(page_no=4)).payload
        self.assertEqual(payload['reread_suppressed'], dict(page_no=4, reason='all_rows_delivered'))

    def test_unresolvable_tail_reads_page_as_before(self):
        self.add_document('费用清单', 4, 4, lines=5)
        self.paged_pages(fail_continuation=True)
        reader = self.make([self.fee()])
        self.delivery_step(reader)
        self.fail = True
        payload = reader.dispatch('patient_record_read_original', dict(page_no=4)).payload
        self.assertNotIn('reread_redirected', payload)
        self.assertEqual([i['source']['source_ref'] for i in payload['items']], ['r-4-0', 'r-4-1'])

    def loop_read(self, reader, messages, args, n):
        # The runtime loop shape: assistant call, tool message, then the next request.
        payload = reader.dispatch('patient_record_read_original', dict(args)).payload
        reader.returned('patient_record_read_original', payload, args)
        cid = f'call-{n}'
        messages.append(dict(role='assistant', content='', tool_calls=[dict(id=cid, type='function',
            function=dict(name='patient_record_read_original', arguments=json.dumps(args)))]))
        messages.append(dict(role='tool', tool_call_id=cid, content=json.dumps(payload, ensure_ascii=False)))
        reader.input_sent(messages)
        return payload

    def test_reclaimed_tail_result_rereads_page_from_top(self):
        # Review probe A: tail rows delivered by a tool result that the findings
        # context window then evicts are no longer visible; the whole page reads again.
        self.add_document('费用清单', 4, 4, lines=7, width=400)
        self.paged_pages()
        reader = self.make([self.fee()])
        messages = [dict(role='system', content='system'), dict(role='user', content='check'), reader.message()]
        reader.input_sent(messages)
        first = self.loop_read(reader, messages, dict(page_no=4), 1)
        self.assertEqual([i['source']['source_ref'] for i in first['items']], ['r-4-4', 'r-4-5'])
        from app.services.material_blocks.run_budget import estimate_tokens
        size = estimate_tokens(reader.loop_budget.payload(messages, reader.tool_set.schemas, {}))
        reader.loop_budget.max_input = size - 200
        reader.compact_history(messages, reader.tool_set.schemas, {}, force=True)
        reader.loop_budget.max_input = 48000
        self.assertNotIn(self.pages[4][4]['excerpt'][:12], json.dumps(messages, ensure_ascii=False))
        self.assertTrue(reader.original_results_reclaimed)
        again = reader.dispatch('patient_record_read_original', dict(page_no=4)).payload
        self.assertNotIn('reread_redirected', again)
        self.assertNotIn('reread_suppressed', again)
        self.assertEqual([i['source']['source_ref'] for i in again['items']], ['r-4-0', 'r-4-1'])

    def test_reclaimed_receipt_in_history_compaction_rereads_page_from_top(self):
        # Runs without findings: a tail result turned into a receipt has the same effect.
        self.add_document('费用清单', 4, 4, lines=7, width=400)
        self.paged_pages()
        reader = self.make([self.fee()], findings_enabled=False)
        messages = [dict(role='system', content='system'), dict(role='user', content='check'), reader.message()]
        reader.input_sent(messages)
        self.loop_read(reader, messages, dict(page_no=4), 1)
        tail = messages[-1]['content']
        reader.compact_history(messages, reader.tool_set.schemas, {}, force=True)
        self.assertNotEqual(messages[-1]['content'], tail)
        self.assertIn('previously_delivered_original', messages[-1]['content'])
        self.assertTrue(reader.original_results_reclaimed)
        again = reader.dispatch('patient_record_read_original', dict(page_no=4)).payload
        self.assertEqual([i['source']['source_ref'] for i in again['items']], ['r-4-0', 'r-4-1'])

    def test_his_partial_document_advances_and_closes(self):
        # Review probe B: real snapshot rows carry no page_no and no locator.
        doc_id = 'his-0'
        self.documents.append(dict(document_id=doc_id, record_document_id=doc_id, type='费用清单', source_kind='mda_medcase'))
        units = []
        for n in range(6):
            text = f'院内费用明细第{n}行' + '项' * 30
            src = dict(self.source, source_ref=f'h-{n}', page_no=None, unit_id=f'{doc_id}-u{n}', excerpt=text,
                       start=0, end=len(text), unit_length=len(text))
            src.pop('locator', None)
            self.sources[src['source_ref']] = src
            units.append(src)
        self.context = dict(self.context)
        directory = dict(self.context.get('directory') or {})
        directory['items'] = [*directory.get('items', []), dict(document_id=doc_id, unit_ids=[u['unit_id'] for u in units])]
        self.context['directory'] = directory
        real, cursor = self.dispatch, {}
        def paged(name, args):
            if name != 'patient_record_read_original':
                return real(name, args)
            self.calls.append((name, copy.deepcopy(args)))
            index = cursor[args['continuation']] if args.get('continuation') else 0
            rows = units[index:index + 1]
            more = index + 1 < len(units)
            token = rows[-1]['source_ref'] if more else None
            if token:
                cursor[token] = index + 1
            compact = lambda s: {k: s[k] for k in ('source_ref', 'unit_id', 'start', 'end')}
            return ToolDispatchResult(dict(ok=True, tool='patient_record_read_original', source_kind='mda_medcase',
                quality='snapshot_original', citation_eligible=True, record_document_id=doc_id,
                **{k: self.context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
                items=[dict(text=s['excerpt'], source=compact(s)) for s in rows], has_more=more, continuation=token))
        self.dispatch = paged
        reader = self.make([self.fee()])
        messages = [dict(role='system', content='system'), dict(role='user', content='check'), reader.message()]
        reader.input_sent(messages)
        self.assertIn(json.dumps(dict(record_document_id=doc_id)), reader.first_partial_pages)
        sent = reader.first_partial_pages[json.dumps(dict(record_document_id=doc_id))]['rows']
        seen = []
        for n in range(6 - sent):
            payload = self.loop_read(reader, messages, dict(record_document_id=doc_id), n)
            seen.append(([i['source']['source_ref'] for i in payload['items']], payload['reread_redirected']['skipped_packets']))
        self.assertEqual(seen, [([f'h-{k}'], k - sent) for k in range(sent, 6)])
        done = self.loop_read(reader, messages, dict(record_document_id=doc_id), 9)
        self.assertEqual(done['reread_suppressed'], dict(record_document_id=doc_id, reason='all_rows_delivered'))

    def test_notice_registers_no_delivery_step(self):
        self.add_document('费用清单', 4, 4)
        reader = self.make([self.fee()])
        messages = [dict(role='system', content='system'), dict(role='user', content='check'), reader.message()]
        reader.input_sent(messages)
        ranges, steps = copy.deepcopy(reader.delivery.ranges), len(reader.steps)
        payload = self.loop_read(reader, messages, dict(page_no=4), 1)
        self.assertIn('reread_suppressed', payload)
        self.assertEqual(reader.delivery.ranges, ranges)
        self.assertEqual([s['step'] for s in reader.steps[steps:]], ['reread_suppressed', 'material_tool_return'])

    def test_compacted_first_packet_partial_page_reads_as_before(self):
        self.add_document('费用清单', 4, 6, lines=5, width=400)
        self.paged_pages()
        reader = self.make([self.fee()], findings_enabled=False)
        messages = [dict(role='system', content='system'), dict(role='user', content='check'), reader.message()]
        reader.input_sent(messages)
        self.assertTrue(reader.first_partial_pages)
        reader.compact_history(messages, reader.tool_set.schemas, {}, force=True)
        self.assertTrue(reader.first_packet_compacted)
        payload = reader.dispatch('patient_record_read_original', dict(page_no=4)).payload
        self.assertNotIn('reread_redirected', payload)
        self.assertEqual([i['source']['source_ref'] for i in payload['items']], ['r-4-0', 'r-4-1'])

    def test_trimmed_page_reads_as_before(self):
        self.add_document('费用清单', 10, 21, lines=6, width=400)
        reader = self.make([self.fee()], capacity=20000)
        step = self.delivery_step(reader)
        declared = next(m for m in reader.materials if reader._declared(m))
        pending = [r['page_no'] for r in declared['coverage']['pending_reads']]
        sent_pages = {self.sources[r['source_ref']]['page_no'] for r in step['record_ranges']}
        self.assertTrue(set(json.dumps(dict(page_no=p)) for p in sent_pages - set(pending)) >= set(reader.first_full_pages))
        for page in pending:
            payload = reader.dispatch('patient_record_read_original', dict(page_no=page)).payload
            self.assertNotIn('reread_suppressed', payload)
            self.assertTrue(payload['items'])

    def test_undeclared_run_rereads_return_original(self):
        self.add_document('入院记录', 1, 2)
        reader = self.make([declaration('record.original_pages', dict(document_types=['入院记录']), key='admission')])
        self.delivery_step(reader)
        self.assertIsNone(reader.first_full_pages)
        payload = reader.dispatch('patient_record_read_original', dict(page_no=1)).payload
        self.assertTrue(payload['items'])
        self.assertFalse([s for s in reader.steps if s['step'] == 'reread_suppressed'])

    def test_compacted_first_packet_rereads_return_original(self):
        # History compaction (runs without findings) turns first-packet rows
        # into receipts; from then on a whole-page read returns the text again.
        self.add_document('费用清单', 4, 6, lines=4, width=400)
        reader = self.make([self.fee()], findings_enabled=False)
        messages = [dict(role='system', content='system'), dict(role='user', content='check'), reader.message()]
        reader.input_sent(messages)
        self.assertIn('reread_suppressed', reader.dispatch('patient_record_read_original', dict(page_no=4)).payload)
        reader.compact_history(messages, reader.tool_set.schemas, {}, force=True)
        self.assertTrue(reader.first_packet_compacted)
        self.assertIn('previously_delivered_original', messages[-1]['content'])
        payload = reader.dispatch('patient_record_read_original', dict(page_no=4)).payload
        self.assertNotIn('reread_suppressed', payload)
        self.assertEqual([i['source']['source_ref'] for i in payload['items']], [s['source_ref'] for s in self.pages[4]])

    def test_findings_runs_never_compact_the_first_packet(self):
        # The findings context window reclaims tool results only.
        self.add_document('费用清单', 4, 6, lines=4, width=400)
        reader = self.make([self.fee()])
        messages = [dict(role='system', content='system'), dict(role='user', content='check'), reader.message()]
        reader.input_sent(messages)
        first = messages[-1]['content']
        reader.compact_history(messages, reader.tool_set.schemas, {}, force=True)
        self.assertEqual(messages[2]['content'], first)
        self.assertFalse(reader.first_packet_compacted)
        self.assertIn('reread_suppressed', reader.dispatch('patient_record_read_original', dict(page_no=4)).payload)


if __name__ == '__main__':
    unittest.main()
