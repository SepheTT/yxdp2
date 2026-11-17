"""Step 1: synthetic frozen encounter documents, no model or patient fixtures."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import HTTPException

from tests.unit import test_patient_record_run_context as context_fixture
from app.services.tool_runtime import bound_record_reader as adapter
from app.services.tool_runtime import read_skill_kb_section_tool as generic
from app.services.material_blocks import skill_input


class BoundRecordReaderTests(context_fixture.RunContextTests):
    def setUp(self):
        super().setUp()
        self.bind()
        self.context, _, _ = adapter.contexts.start_run_context(None, 'run')
        self.context['directory'] = dict(document_structure={'status':'complete'}, items=[
            dict(document_id=f's:{i}', title=f'合成文书{i}', document_type='record',
                 start_page=i+1, end_page=i+1, unit_ids=[f'u{i+1}']) for i in range(3)])
        self.bound['context_json'] = json.dumps(self.context)
        self.pages = {i: dict(page=dict(status='text_ready', quality_grade='需核对'), units=[
            dict(unit_id=f'u{i}', unit_type='text', order_index=0, full_text=f'合成物理页{i}原文。',
                 source={'method':'text_layer'}, quality={}, usage_restrictions=[])]) for i in range(1,4)}
        # Use statuses understood by the domain owner.
        for page in self.pages.values():
            page['page']['status'] = next(iter(adapter.processing.SUCCESS))
        self.stack = self.enterContext(__import__('contextlib').ExitStack())
        self.stack.enter_context(patch.object(adapter.processing, 'page_rows', return_value=[
            dict(page_no=i, status=next(iter(adapter.processing.SUCCESS)), artifact_path='synthetic') for i in self.pages]))
        self.stack.enter_context(patch.object(adapter.access, 'page_content', side_effect=lambda c,v,r,p,**k:copy.deepcopy(self.pages[p])))
        self.stack.enter_context(patch.object(adapter.evidence, 'execute'))
        self.reader = adapter.BoundRecordReader(None, SimpleNamespace(run_id='run', user_id='owner', encounter_context=self.context))
        self.call = generic.build_read_skill_kb_section_tool(None, receipt_minter=lambda _:self.fail('record cannot mint KB evidence'),
            record_reader=self.reader).build_executor(SimpleNamespace(), SimpleNamespace())

    def test_hierarchy_pagination_has_no_gaps_duplicates_or_evidence(self):
        for level, expected in [('documents',1), ('sections',3), ('pages',3)]:
            cursor, all_items = 0, []
            while True:
                payload = self.call(dict(source_kind='record', operation='directory', level=level, cursor=cursor, page_size=1)).payload
                self.assertEqual(payload['total'], expected)
                self.assertFalse(payload['citation_eligible'])
                all_items += payload['items']
                if payload['complete']:
                    self.assertIsNone(payload['next_cursor']); break
                cursor = payload['next_cursor']
            self.assertEqual(len(all_items), expected)
            self.assertEqual(len({json.dumps(i,sort_keys=True) for i in all_items}), expected)
            self.assertNotIn('source_ref', json.dumps(all_items))
        units = self.reader.directory(dict(level='units', page_no=2, record_document_id='s:1'))
        self.assertEqual([u['unit_id'] for u in units['items']], ['u2'])
        self.assertIn('/pages/2.png', units['items'][0]['page_url'])

    def test_section_continuation_returns_exact_contiguous_physical_text(self):
        payload = self.call(dict(source_kind='record', record_document_id='s:1', max_chars=2)).payload
        text = ''; ranges = []; first_token = payload['continuation']
        while True:
            text += ''.join(i['content'] for i in payload['results'])
            ranges.extend((i['delivered_start'], i['delivered_end']) for i in payload['results'])
            self.assertTrue(all(i['page_no']==2 and i['unit_id']=='u2' for i in payload['results']))
            self.assertTrue(all(i['record_document_id']=='s:1' for i in payload['results']))
            self.assertTrue(all(i['source_role']=='object' for i in payload['results']))
            self.assertTrue(all(i['source']['returned'] for i in payload['items']))
            if payload['complete']: break
            payload = self.call(dict(source_kind='record', continuation=payload['continuation'], max_chars=2)).payload
        self.assertEqual(text, self.pages[2]['units'][0]['full_text'])
        self.assertEqual(ranges[0][0],0)
        self.assertTrue(all(a[1]==b[0] for a,b in zip(ranges,ranges[1:])))
        with self.assertRaises(ValueError):
            self.reader.read(dict(continuation=first_token))

    def test_cross_identity_and_locator_rejected_before_receipts(self):
        with patch.object(adapter.evidence, 'register') as mint:
            for args in [dict(document_id='other',page_no=1),dict(encounter_id='other',page_no=1),
                         dict(version_id='other',page_no=1),dict(general_run_id='other',page_no=1),
                         dict(record_document_id='foreign:0'),dict(page_no=1,unit_id='u2'),dict(page_no=999)]:
                with self.subTest(args=args), self.assertRaises(HTTPException):self.reader.read(args)
            mint.assert_not_called()

    def test_cross_run_cursor_and_conflicting_continuation_rejected(self):
        first = self.reader.read(dict(page_no=1,max_chars=1))
        other = adapter.BoundRecordReader(None, SimpleNamespace(run_id='run',user_id='owner',encounter_context=self.context))
        with self.assertRaises(ValueError):other.read(dict(continuation=first['continuation']))
        with self.assertRaises(ValueError):self.reader.read(dict(continuation=first['continuation'],page_no=2))
        self.reader.run_id = 'other-run'
        with self.assertRaises(HTTPException):self.reader.read(dict(continuation=first['continuation']))

    def test_every_continuation_rechecks_permissions_void_and_content(self):
        first = self.reader.read(dict(page_no=1,max_chars=1))
        for target, key, value in [(self.version,'status','voided'),(self.version,'revision',2),
                (self.version,'file_sha256','changed'),(self.version,'parse_run_id','other'),
                (self.actor,'access_profile','chat_first'),(self.actor,'is_active',False)]:
            previous=target[key];target[key]=value
            with self.subTest(key=key), patch.object(adapter.evidence,'register') as mint:
                with self.assertRaises(HTTPException):self.reader.read(dict(continuation=first['continuation']))
                mint.assert_not_called()
            target[key]=previous

    def test_physical_fallback_and_missing_structure_units_are_explicit(self):
        self.context['directory']['document_structure']['status']='partial'
        self.bound['context_json']=json.dumps(self.context)
        self.reader.snapshot=copy.deepcopy(self.context)
        self.assertEqual(self.reader.directory(dict(level='sections'))['total'],0)
        self.assertEqual(self.reader.directory(dict(level='pages'))['reading_mode'],'physical_pages')
        self.assertEqual(self.reader.read(dict(page_no=3))['results'][0]['page_no'],3)
        with self.assertRaises(HTTPException):self.reader.read(dict(record_document_id='s:2'))
        self.context['directory']['document_structure']['status']='complete'
        self.context['directory']['items'][0]['unit_ids'].append('missing')
        self.bound['context_json']=json.dumps(self.context);self.reader.snapshot=copy.deepcopy(self.context)
        with self.assertRaisesRegex(ValueError,'structure_units_unavailable'):self.reader.read(dict(record_document_id='s:0'))

    def test_table_rows_columns_offsets_and_original_page_survive(self):
        unit = self.pages[2]['units'][0]
        unit.update(unit_type='table', full_text='', table_ref={'raw_structure':{'rows':[['药名','剂量'],['合成药','5mg']]}})
        payload = self.reader.read(dict(page_no=2,representation='table_text'))
        item=payload['items'][0]
        self.assertEqual(item['text'],'药名 剂量\n合成药 5mg')
        self.assertEqual(item['table_rows'][1]['cells'],['合成药','5mg'])
        self.assertEqual(item['table_rows'][1]['row_no'],1)
        self.assertEqual(item['source']['unit_id'],'u2')
        self.assertEqual(item['source']['original_page_url'],item['page_url'])
        self.assertNotIn('projection_id',json.dumps(payload))
        partial=self.reader.read(dict(page_no=2,representation='table_text',max_chars=2))
        self.assertNotIn('5mg',json.dumps(partial,ensure_ascii=False))
        self.assertNotIn('raw_structure',json.dumps(partial))
        unit['table_ref']['raw_structure']={'html':'<table><tr><th>药名</th><th>剂量</th></tr><tr><td>合成药</td><td>5mg</td></tr></table>'}
        first=self.reader.read(dict(page_no=2,representation='table_text',max_chars=5))
        tail=self.reader.read(dict(continuation=first['continuation']))
        self.assertFalse(tail['items'][0]['table_rows'][0]['context_supplied'])

    def test_default_table_representation_excludes_serialized_structure(self):
        for raw,text in [(dict(rows=[['用药甲','5mg']]),'用药甲 5mg'),
                (dict(html='<table><tr><td>检验乙</td><td>5</td></tr></table>'),'检验乙 5')]:
            unit=self.pages[2]['units'][0]
            unit.update(unit_type='table',full_text=raw.get('html') or json.dumps(raw),
                table_ref=dict(raw_structure=raw))
            payload=self.reader.read(dict(page_no=2))
            self.assertEqual(payload['items'][0]['text'],text)
            self.assertEqual(payload['items'][0]['source']['representation'],'table_text')
            self.assertNotIn('raw_structure',json.dumps(payload))
        unit.update(full_text='收费丙 20元')
        payload=self.reader.read(dict(page_no=2))
        self.assertEqual(payload['items'][0]['text'],'收费丙 20元')
        self.assertEqual(payload['items'][0]['source']['representation'],'full_text')

    def test_default_empty_table_full_text_continues_past_500_unicode_rows(self):
        rows=[['对象','结果']]+[[f'项目{i}',f'{i}💊检验收费'] for i in range(620)]
        text='\n'.join(' '.join(row) for row in rows)
        unit=self.pages[2]['units'][0]
        unit.update(unit_type='table',full_text='',table_ref=dict(raw_structure=dict(rows=rows)))
        args=dict(page_no=2,max_chars=137);parts=[];cursor=0
        while True:
            payload=self.reader.read(args)
            for item in payload['items']:
                source=item['source']
                self.assertEqual(source['representation'],'table_text')
                self.assertEqual((source['start'],source['end']),(cursor,cursor+len(item['text'])))
                cursor=source['end'];parts.append(item['text'])
            if payload['complete']:break
            args=dict(continuation=payload['continuation'],max_chars=137)
        self.assertEqual(''.join(parts),text)
        self.assertEqual(cursor,len(text))
        self.assertIn('项目619',parts[-1])

    def test_reference_locator_cannot_be_used_as_record_identity(self):
        for key, value in [('source_chunk_id','kb-id'),('document_name','指南'),('section_path',['儿科'])]:
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'reference_locator_invalid'):
                self.reader.read({key:value,'page_no':1})

    def test_reauthorization_after_read_prevents_partial_receipt_publication(self):
        original=adapter.contexts.new_qa_context
        def revoke(*args,**kwargs):
            self.version['status']='voided'
            return original(*args,**kwargs)
        with patch.object(adapter.contexts,'new_qa_context',side_effect=revoke), patch.object(adapter.evidence,'register') as mint:
            with self.assertRaises(HTTPException):self.reader.read(dict(page_no=1))
            mint.assert_not_called()

    def native_lines(self, texts, page_no=1):
        units = [dict(unit_id=f'{page_no}:blocks:{i}', unit_type='paragraph', order_index=i,
            full_text=text, source=dict(method='text_layer', collection='blocks'),
            coordinates=dict(bbox=[0, i*10, 100, i*10+10]), quality={'page_grade':'native'},
            usage_restrictions=[]) for i, text in enumerate(texts)]
        self.pages[page_no]['units'] = units
        self.context['directory']['items'][page_no-1]['unit_ids'] = [u['unit_id'] for u in units]
        self.bound['context_json'] = json.dumps(self.context)
        self.reader.snapshot = copy.deepcopy(self.context)
        return units

    def test_joined_sentence_is_one_literal_receipt_and_survives_delivery_report_and_restore(self):
        from app.services import patient_record_result_contract as gate
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        from app.services.tool_runtime.document_delivery import DocumentDelivery
        from app.services.tool_runtime.bound_document_input import BoundDocumentInput
        from app.services.tool_loop_budget import ToolLoopBudget
        units = self.native_lines(['建议予新活素0.5mg 持', '续静脉泵注，监测血压。'])
        text = ''.join(u['full_text'] for u in units)
        registry = HostReceiptRegistry(request_id='run', run_id='run', scope='skill_kb')
        registry.windowed_delivery = True
        self.reader.registry = registry
        payload = self.reader.read(dict(page_no=1))
        self.assertEqual(len(payload['items']), 1)
        item = payload['items'][0]
        source = item['source']
        ref = source['source_ref']
        self.assertEqual(item['text'], text)
        self.assertEqual(source['representation'], 'sourceqa_fragment')
        split = len(units[0]['full_text'])
        self.assertEqual(source['physical_spans'], [
            dict(unit_id=units[0]['unit_id'], representation='full_text', start=0, end=split,
                 chunk_start=0, chunk_end=split),
            dict(unit_id=units[1]['unit_id'], representation='full_text', start=0, end=len(units[1]['full_text']),
                 chunk_start=split, chunk_end=len(text))])
        self.assertEqual(payload['results'][0]['physical_spans'], source['physical_spans'])
        self.assertIsNone(item['coordinates'])
        receipt = copy.deepcopy(registry.delivery_windows[ref]['source'])
        claim = dict(source_ref=ref, excerpt=text)
        kwargs = dict(qa_run_id=source['qa_run_id'], user_id='owner', general_run_id='run')
        self.assertTrue(adapter.evidence.valid_subset(receipt, claim, **kwargs))
        self.assertIsNone(adapter.evidence.resolve_excerpt(receipt,
            dict(source_ref=ref, excerpt=text.replace('持', '持\n')), **kwargs)[0])
        delivery = DocumentDelivery(registry, ToolLoopBudget(SimpleNamespace()), [])
        coverage = BoundDocumentInput.__new__(BoundDocumentInput)
        coverage.delivery, coverage.context = delivery, self.context
        locations = [dict(page_no=1, unit_id=u['unit_id'], start=0, end=len(u['full_text'])) for u in units]
        delivery.returned('read_skill_kb_section', payload)
        self.assertFalse(delivery.allows(ref, 0, len(text)))
        self.assertFalse(coverage._location_delivered(locations[0]))
        prefix = dict(results=[dict(source_ref=ref, content=text[:split], delivered_start=0)])
        delivery.input_sent([dict(role='tool', content=json.dumps(prefix))])
        self.assertTrue(delivery.allows(ref, 0, split))
        self.assertFalse(delivery.allows(ref, 0, len(text)))
        self.assertTrue(coverage._location_delivered(locations[0]))
        self.assertFalse(coverage._location_delivered(locations[1]))
        delivery.input_sent([dict(role='tool', content=json.dumps(payload))])
        self.assertTrue(delivery.allows(ref, 0, len(text)))
        self.assertTrue(coverage._location_delivered(locations[1]))
        report = dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')},
            facts=[dict(fact_id='f1', dimension='medication', assertion=text,
                raw_fields=dict(dose='0.5mg', route='持续静脉泵注'), record_refs=[claim])], issues=[], gaps=[])
        restored = HostReceiptRegistry(request_id='replay', run_id='run', scope='skill_kb')
        restored.restore_delivery_windows(json.loads(json.dumps(registry.export_delivery_windows())))
        for host in (registry, restored):
            with self.subTest(restored=host is restored), \
                    patch.object(gate.contexts, 'receipt_context', return_value=(self.qas[source['qa_run_id']], {}, {})), \
                    patch.object(gate.evidence, 'lookup', return_value=json.loads(json.dumps(receipt))):
                observer = DocumentDelivery(host, ToolLoopBudget(SimpleNamespace()), [])
                result = gate.validate_report(None, 'run', json.dumps(report), host, model_delivery=observer)
                self.assertEqual(result['status'], 'success', result['audit'])
                fact = result['output_object']['facts'][0]
                self.assertEqual(fact['record_evidence_status'], 'verified')
                self.assertEqual(fact['model_text_status'], 'verified')
                self.assertEqual(fact['assertion'], text)
                self.assertEqual(fact['record_refs'][0]['physical_spans'], source['physical_spans'])
                self.assertIn('原文：第 1 页', result['output'])
                self.assertIn('引文：'+text, result['output'])

    def test_groups_stop_at_pages_documents_tables_and_nonconsecutive_units(self):
        units = self.native_lines(['甲', '乙', '表格', '丙', '丁', '戊'])
        units[2].update(unit_type='table', full_text='', table_ref={'raw_structure':{'rows':[['列'], ['值']]}})
        self.native_lines(['另一页'], page_no=2)
        self.context['directory']['items'][0]['unit_ids'] = [u['unit_id'] for u in units[:-1]]
        self.context['directory']['items'].append(dict(document_id='other', start_page=1, end_page=1,
            unit_ids=[units[-1]['unit_id']]))
        self.bound['context_json'] = json.dumps(self.context)
        self.reader.snapshot = copy.deepcopy(self.context)
        with patch.object(self.reader, 'selection', return_value=[(1,u['unit_id']) for u in units]+[(2,'2:blocks:0')]):
            items = self.reader.read({})['items']
        self.assertEqual([i['text'] for i in items], ['甲乙', '列\n值', '丙丁', '戊', '另一页'])
        self.assertEqual(items[1]['source']['unit_id'], units[2]['unit_id'])
        self.assertNotIn('physical_spans', items[1]['source'])
        self.assertEqual(items[1]['table_rows'][1]['cells'], ['值'])
        with patch.object(self.reader, 'selection', return_value=[(1,units[i]['unit_id']) for i in (0,3)]):
            self.assertEqual(len(self.reader.read({})['items']), 2)

    def test_more_than_eight_lines_fit_the_character_budget(self):
        units = self.native_lines([f'原文{i}' for i in range(20)])
        text = ''.join(u['full_text'] for u in units)
        payload = self.reader.read(dict(page_no=1, max_chars=len(text)))
        self.assertTrue(payload['complete'])
        self.assertEqual(payload['delivered_chars'], len(text))
        self.assertEqual(payload['items'][0]['text'], text)
        self.assertEqual(len(payload['items'][0]['source']['physical_spans']), 20)
        # Layout OCR blocks retain their individual receipts, without the old cap.
        for unit in units:
            unit['source']['method'] = 'ocr'
        payload = self.reader.read(dict(page_no=1))
        self.assertTrue(payload['complete'])
        self.assertEqual(len(payload['items']), 20)
        self.assertTrue(all('physical_spans' not in i['source'] for i in payload['items']))

    def test_short_fields_use_full_page_bounds_in_selection_and_continuation(self):
        units = self.native_lines(['全宽正文。', '项目名称', '氨基末端脑钠肽前体', '床号:16'])
        for unit, right in zip(units[1:], (30, 50, 40)):
            unit['coordinates']['bbox'][2] = right
        selection = [(1, u['unit_id']) for u in units[1:3]]
        with patch.object(self.reader, 'selection', return_value=selection):
            items = self.reader.read({})['items']
        self.assertEqual([i['text'] for i in items], ['项目名称', '氨基末端脑钠肽前体'])
        first = self.reader.read(dict(page_no=1, max_chars=len(units[0]['full_text'])))
        tail = self.reader.read(dict(continuation=first['continuation']))
        self.assertEqual([i['text'] for i in tail['items']], [u['full_text'] for u in units[1:]])
        self.assertTrue(all('physical_spans' not in i['source'] for i in tail['items']))

    def test_missing_coordinates_on_either_line_keep_single_line_receipts(self):
        for index in (0, 1):
            with self.subTest(index=index):
                units = self.native_lines(['未完', '继续。'])
                units[index].pop('coordinates')
                items = self.reader.read(dict(page_no=1))['items']
                self.assertEqual([i['text'] for i in items], ['未完', '继续。'])
                self.assertTrue(all('physical_spans' not in i['source'] for i in items))

    def test_unknown_documents_group_within_page_but_snapshot_units_are_not_joined(self):
        units = self.native_lines(['甲', '乙'])
        self.context['directory']['document_structure']['status'] = 'partial'
        self.bound['context_json'] = json.dumps(self.context)
        self.reader.snapshot = copy.deepcopy(self.context)
        self.assertEqual(len(self.reader.read(dict(page_no=1))['items']), 1)
        context = {**self.context, 'source_kind':'mda_medcase'}
        qa = {**context, 'qa_run_id':'snapshot-qa'}
        with patch.object(self.reader, 'authorize', return_value=(context, {}, {})), \
                patch.object(self.reader, 'selection', return_value=[(None, u['unit_id']) for u in units]), \
                patch.object(adapter.access, 'unit_content', return_value=dict(units=units)), \
                patch.object(adapter.contexts, 'new_qa_context', return_value=(qa, {}, {})), \
                patch.object(adapter.contexts, 'revalidate'), \
                patch('app.services.patient_record_runtime_source.receipt_provenance',
                      return_value={'locator':{'kind':'snapshot_detail'}}):
            items = self.reader.read({})['items']
        self.assertEqual([i['text'] for i in items], ['甲', '乙'])
        self.assertTrue(all('physical_spans' not in i['source'] for i in items))
        self.assertTrue(all(i['source']['page_no'] is None for i in items))
        self.assertTrue(all(i['source']['locator'] == {'kind':'snapshot_detail'} for i in items))

    def test_budget_counts_only_text_and_continuation_keeps_physical_offsets(self):
        self.native_lines(['abcd', 'efgh', 'ijkl'])
        first = self.reader.read(dict(page_no=1, max_chars=7))
        self.assertEqual(first['items'][0]['text'], 'abcdefg')
        self.assertEqual(first['delivered_chars'], 7)
        tail = self.reader.read(dict(continuation=first['continuation'], max_chars=7))
        self.assertTrue(tail['complete'])
        self.assertEqual(tail['items'][0]['text'], 'hijkl')
        self.assertEqual(tail['items'][0]['source']['physical_spans'][0]['start'], 3)
        first = self.reader.read(dict(page_no=1, max_chars=5))
        self.assertEqual(first['items'][0]['text'], 'abcde')
        self.assertEqual(self.reader.read(dict(continuation=first['continuation']))['items'][0]['text'], 'fghijkl')

    def test_old_single_unit_receipt_keeps_offsets_and_verifies(self):
        self.native_lines(['旧单元原文'])
        source = self.reader.read(dict(page_no=1, unit_id='1:blocks:0'))['items'][0]['source']
        self.assertEqual((source['unit_id'], source['representation']), ('1:blocks:0', 'full_text'))
        self.assertNotIn('physical_spans', source)
        restored = json.loads(json.dumps(source))
        self.assertTrue(adapter.evidence.valid_subset(restored, dict(source_ref=source['source_ref']),
            qa_run_id=source['qa_run_id'], user_id='owner', general_run_id='run'))


class CompatibilityTests(unittest.TestCase):
    def test_explicit_new_contract_preserved_and_old_schema_unchanged(self):
        from app.services.material_blocks.templates import normalize_material_config
        schema={'fields':[dict(key='record',type='encounter',required=True)]}
        old=copy.deepcopy(generic.SCHEMA)
        self.assertTrue(skill_input.enabled(dict(skill_config_json={'record_reading_contract':adapter.CONTRACT})))
        self.assertTrue(skill_input.enabled(dict(skill_config_json={'record_reading_contract':'skill_loop_v1'})))
        self.assertFalse(skill_input.enabled(dict(skill_config_json={})))
        self.assertEqual(normalize_material_config({'record_reading_contract':adapter.CONTRACT},schema,new_version=True)['record_reading_contract'],adapter.CONTRACT)
        self.assertNotIn('source_kind',generic.build_read_skill_kb_section_tool(None,receipt_minter=lambda _:None).schema['function']['parameters']['properties'])
        self.assertEqual(generic.SCHEMA,old)

    def test_generic_object_delivery_uses_old_report_observer_without_reference_pollution(self):
        from app.services.material_blocks.assembly import DeliverySet
        from app.services.patient_record_output_budget import encoded
        reader=skill_input.RecordSkillInput.__new__(skill_input.RecordSkillInput)
        reader.delivery=DeliverySet({});reader.sent_hashes=set();reader.pending={};reader.steps=[];reader._supplement_sources=[]
        payload=dict(ok=True,source_kind='record',items=[dict(text='合成原文',source=dict(source_ref='r',start=0,end=4))],
                     results=[dict(content='合成原文',source_ref='r')])
        reader.returned('read_skill_kb_section',payload)
        self.assertFalse(reader.delivery.ranges)
        reader.input_sent([dict(role='tool',content=encoded(payload))])
        self.assertEqual(reader.delivery.ranges,{'r':[(0,4)]})
        self.assertFalse(reader.delivery.kb_content)
        self.assertEqual(reader._supplement_sources,[payload['items'][0]['source']])


class BoundRecordReaderPG(unittest.TestCase):
    from tests.unit import test_record_skill_input as _fixture
    _base = _fixture.RecordSkillInputPG
    setUpClass = classmethod(_base.setUpClass.__func__)
    tearDownClass = classmethod(_base.tearDownClass.__func__)
    connection = _base.connection
    client = _base.client
    upload = _base.upload
    encounter = _base.encounter
    readable = _base.readable
    setUp = _base.setUp
    raw = _base.raw
    launch = _base.launch
    install_original = _base.install_original

    def test_registered_generic_tools_read_exact_record_and_reject_other_run_and_void(self):
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
        from app.services.material_blocks.transaction import material_connection_scope
        self.version['skill_config_json']=json.dumps({'record_reading_contract':adapter.CONTRACT})
        with self.connection() as conn:
            self.install_original(conn)
            run_id=self.launch(conn,False)
            context,_,_=adapter.contexts.start_run_context(conn,run_id)
            ctx=RunToolContext.from_run(run_id=run_id,user_id=self.owner,encounter_context=context)
            dispatch=SandboxDispatchContext(None,[],[],lambda *_a,**_kw:None,{},self.version,host_conn=conn)
            tools=runtime._build_tool_runtime_tool_set(run_ctx=ctx,dispatch_ctx=dispatch,sandbox_available=False)
            schema=next(s for s in tools.schemas if s['function']['name']==generic.NAME)
            self.assertIn('source_kind',schema['function']['parameters']['properties'])
            before=conn.execute('SELECT count(*) AS n FROM patient_record_returned_sources').fetchone()['n']
            with material_connection_scope(conn):
                directory=tools.dispatch(generic.NAME,dict(source_kind='record',operation='directory',level='pages')).payload
                self.assertTrue(directory['complete'])
                self.assertEqual(directory['total'],1)
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM patient_record_returned_sources').fetchone()['n'],before)
                first=tools.dispatch(generic.NAME,dict(source_kind='record',page_no=1,max_chars=3)).payload
                self.assertEqual(first['results'][0]['content'],'合成病')
                token=first['continuation']
                text=first['results'][0]['content']
                while token:
                    p=tools.dispatch(generic.NAME,dict(source_kind='record',continuation=token,max_chars=3)).payload
                    text+=''.join(r['content'] for r in p['results']);token=p['continuation']
                self.assertEqual(text,'合成病历原文：用药信息待核对。')
                self.assertFalse(dispatch.knowledge_receipt_registry.receipts)
                source=first['items'][0]['source']
                bound,_,_=adapter.contexts.receipt_context(conn,run_id,source['source_ref'])
                self.assertTrue(adapter.evidence.validate_citation(conn,bound,{'source_ref':source['source_ref']}))
                other=self.launch(conn,False)
                with self.assertRaises(HTTPException):adapter.contexts.receipt_context(conn,other,source['source_ref'])
                search_payload=tools.dispatch('search_skill_kb',dict(source_kind='record',query='合成',page_size=1)).payload
                self.assertTrue(search_payload.get('ok'),search_payload)
                self.assertEqual(search_payload['source_kind'],'record')
                self.assertFalse(search_payload['citation_eligible'])
                self.assertFalse(dispatch.knowledge_receipt_registry.receipts)
                conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(context['version_id'],))
                with self.assertRaises(HTTPException):tools.dispatch(generic.NAME,dict(source_kind='record',page_no=1))
            conn.rollback()
