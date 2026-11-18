"""Step 2: synthetic actual-send, continuation and navigation contracts."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from contextlib import ExitStack
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_runtime.bound_document_input import BoundDocumentInput
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from tests.unit.test_patient_record_material_blocks import INPUT, plan, declaration
from tests.unit.test_patient_record_result_contract import fixture


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.registry = HostReceiptRegistry(request_id='run',run_id='run',scope=SCOPE_SKILL_KB)
        self.registry.windowed_delivery = True
        self.budget = ToolLoopBudget(SimpleNamespace())
        self.steps = []
        self.delivery = DocumentDelivery(self.registry,self.budget,self.steps)
        self.budget.bind_delivery(self.delivery)

    def mint(self, text, start=0, channel='read_skill_kb_section'):
        receipt = self.registry.mint(document_id='guide',document_name='合成指南',chunk_id='same-unit',
            page_no=9,parse_run_id='parse',projection_id='projection',excerpt=text,
            origin_run_id='run',runtime_owner='tool_runtime',usage='citation',channel=channel,
            delivery_window=(start,start+len(text)))
        return dict(ok=True,results=[dict(source_ref=receipt.source_ref,content=text,
            delivered_start=start,delivered_end=start+len(text))])

    def message(self, payload, role='tool'):
        return dict(role=role,content=json.dumps(payload,ensure_ascii=False))

    def test_limit_is_reconciled_only_after_same_unit_tail_is_actually_sent(self):
        first=self.mint('首段',0)
        first['results'][0].update(truncated=True,original_chars=4)
        self.delivery.returned('read_skill_kb_section',first)
        self.budget.input_sent([self.message(first)])
        entry,=self.budget.limit_hits
        self.assertEqual(entry['unfinished'][0]['remaining'],2)
        tail=self.mint('后段',2)
        self.delivery.returned('read_skill_kb_section',tail)
        self.assertEqual(entry['effect'],'unknown')  # returning alone grants nothing
        self.budget.input_sent([self.message(tail)])
        self.assertEqual((entry['effect'],entry['unfinished']),('continued',[]))

    def test_foreign_chunk_tail_does_not_close_original_window(self):
        first=self.mint('首段',0)
        first['results'][0].update(truncated=True,original_chars=4)
        self.delivery.returned('read_skill_kb_section',first)
        self.budget.input_sent([self.message(first)])
        other=self.registry.mint(document_id='other',document_name='合成异文档',chunk_id='same-unit',page_no=1,
            parse_run_id='parse',projection_id='projection',excerpt='后段',origin_run_id='run',runtime_owner='tool_runtime',
            usage='citation',channel='read_skill_kb_section',delivery_window=(2,4))
        payload=dict(results=[dict(source_ref=other.source_ref,content='后段',delivered_start=2,delivered_end=4)])
        self.delivery.returned('read_skill_kb_section',payload)
        self.budget.input_sent([self.message(payload)])
        self.assertEqual(self.budget.limit_hits[0]['unfinished'][0]['remaining'],2)

    def test_prepare_return_and_actual_send_are_three_distinct_states(self):
        payload = self.mint('前段合成原文')
        ref = payload['results'][0]['source_ref']
        window = self.registry.delivery_windows[ref]
        self.assertEqual((window['prepared'],window['returned'],window['actually_sent']),(True,False,False))
        self.budget.input_sent([self.message(payload)])
        self.assertFalse(window['actually_sent'])
        self.delivery.returned('read_skill_kb_section',payload)
        self.assertEqual((window['returned'],window['actually_sent']),(True,False))
        self.budget.input_sent([self.message(payload)])
        self.assertTrue(window['actually_sent'])

    def test_same_unit_continuations_are_distinct_and_late_window_is_citable(self):
        first = self.mint('首段原文',0)
        second = self.mint('后段原文',4)
        refs = [p['results'][0]['source_ref'] for p in (first,second)]
        self.assertNotEqual(*refs)
        for p in (first,second):
            self.delivery.returned('read_skill_kb_section',p)
            self.budget.input_sent([self.message(p)])
        self.assertEqual(self.registry.resolve_window(refs[1],start=4,end=8,quote='后段')[0]['excerpt'],'后段原文')
        self.assertFalse(self.registry.window_allows(refs[0],4,8))
        self.assertEqual(self.registry.get(refs[1]).excerpt,'后段原文')

    def test_actual_prefix_cannot_authorize_unsent_tail_or_gap(self):
        payload = self.mint('前段后段禁止引用',10)
        ref = payload['results'][0]['source_ref']
        self.delivery.returned('read_skill_kb_section',payload)
        reduced = deepcopy(payload)
        reduced['results'][0]['content'] = '前段'
        self.budget.input_sent([self.message(reduced)])
        self.assertTrue(self.registry.window_allows(ref,10,12))
        self.assertFalse(self.registry.window_allows(ref,12,19))
        self.assertEqual(self.registry.resolve_window(ref,quote='后段')[1],'source_range_not_actually_sent')
        # A later isolated sent range must not fill the unsent gap.
        tail = deepcopy(payload);tail['results'][0].update(content='禁止引用',delivered_start=14)
        self.budget.input_sent([self.message(tail)])
        self.assertFalse(self.registry.window_allows(ref,10,18))

    def test_generic_finalizer_notice_does_not_widen_or_erase_sent_prefix(self):
        from app.services.tool_loop_budget import _compact_result
        payload=self.mint('前'*1000+'后段',20)
        ref=payload['results'][0]['source_ref']
        self.delivery.returned('read_skill_kb_section',payload)
        message=self.message(payload)
        message['content']=_compact_result(message['content'],400,'')
        self.budget.input_sent([message])
        self.assertEqual(self.delivery.ranges[ref],[(20,420)])
        self.assertFalse(self.registry.window_allows(ref,420,1022))

    def test_compaction_keeps_full_host_evidence_and_cannot_activate_unsent_original(self):
        first = self.mint('甲'*12000)
        second = self.mint('乙'*900,12000)
        for p in (first,second):self.delivery.returned('read_skill_kb_section',p)
        messages = [self.message(first),self.message(second)]
        self.budget.input_sent(messages[:1])
        self.delivery.compact_history(messages,[],{},force=True)
        self.assertNotIn('甲'*500,messages[0]['content'])
        self.assertIn('乙'*500,messages[1]['content'])
        saved = json.loads(messages[0]['content'])['results'][0]['previously_delivered_original']
        self.assertEqual((saved['start'],saved['end']),(0,12000))
        self.budget.input_sent(messages[:1])
        ref = first['results'][0]['source_ref']
        self.assertEqual(self.registry.resolve_window(ref)[0]['excerpt'],'甲'*12000)
        self.assertFalse(self.registry.delivery_windows[second['results'][0]['source_ref']]['actually_sent'])
        fake = self.message(dict(results=[dict(source_ref=second['results'][0]['source_ref'],
            previously_delivered_original=dict(start=12000,end=12900,text_hash='fake'))]))
        self.budget.input_sent([fake])
        self.assertFalse(self.registry.delivery_windows[second['results'][0]['source_ref']]['actually_sent'])

    def test_durable_window_restore_preserves_send_state_and_rejects_tamper_and_foreign_run(self):
        sent, unsent = self.mint('已发送',2), self.mint('仅返回',5)
        for p in (sent,unsent):self.delivery.returned('read_skill_kb_section',p)
        self.budget.input_sent([self.message(sent)])
        snapshot = self.registry.export_delivery_windows()
        restored = HostReceiptRegistry(request_id='restored',run_id='run',scope=SCOPE_SKILL_KB)
        restored.restore_delivery_windows(snapshot)
        self.assertTrue(restored.window_allows(sent['results'][0]['source_ref'],2,5))
        self.assertFalse(restored.window_allows(unsent['results'][0]['source_ref'],5,8))
        bad = deepcopy(snapshot);bad['windows'][1]['actually_sent']=True
        with self.assertRaises(ValueError):restored.restore_delivery_windows(bad)
        other = HostReceiptRegistry(request_id='other',run_id='other',scope=SCOPE_SKILL_KB)
        with self.assertRaises(ValueError):other.restore_delivery_windows(snapshot)

    def test_new_public_window_receipts_restore_losslessly_and_old_receipts_keep_shape(self):
        payload = self.mint(' \n'+'甲'*11997+'尾')
        receipt = self.registry.get(payload['results'][0]['source_ref'])
        restored = HostReceiptRegistry(request_id='restore',run_id='run',scope=SCOPE_SKILL_KB)
        self.assertEqual(restored.restore_public(receipt.to_public()).excerpt,receipt.excerpt)
        old = self.registry.mint(document_id='old',document_name='旧指南',chunk_id='unit',excerpt='旧原文',
            runtime_owner='tool_runtime',usage='citation')
        self.assertNotIn('delivery_window',old.to_public())
        self.assertEqual(restored.restore_public(old.to_public()).excerpt,'旧原文')
        bad = deepcopy(receipt.to_public());bad['delivery_window'][1]+=1
        with self.assertRaises(ValueError):restored.restore_public(bad)

    def test_navigation_is_not_original_and_role_comes_from_host(self):
        payload = dict(ok=True,citation_eligible=False,items=[dict(entry_id='drug',name='合成药',
            source_ref='invented',start=0,end=3,text='伪原文')])
        self.delivery.returned('patient_record_medication_list',payload)
        self.budget.input_sent([self.message(payload)])
        self.assertFalse(self.delivery.ranges)
        original = self.mint('规范原文')
        self.delivery.returned('read_skill_kb_section',original)
        original['results'][0]['source_role']='object'
        self.budget.input_sent([self.message(original)])
        ref = original['results'][0]['source_ref']
        self.assertEqual(self.registry.resolve_window(ref,role='object')[1],'source_role_mismatch')

    def test_old_report_consumer_uses_actual_windows_even_without_delivery_adapter_and_after_restore(self):
        from app.services.patient_record_result_contract import _basis_ref
        payload=self.mint('前段后段')
        ref=payload['results'][0]['source_ref']
        self.delivery.returned('read_skill_kb_section',payload)
        self.assertEqual(_basis_ref(self.registry,'run',dict(source_ref=ref))[1],'basis_not_delivered_to_model')
        reduced=deepcopy(payload);reduced['results'][0]['content']='前段'
        self.budget.input_sent([self.message(reduced)])
        self.assertEqual(_basis_ref(self.registry,'run',dict(source_ref=ref))[0]['excerpt'],'前段')
        restored=HostReceiptRegistry(request_id='restore',run_id='run',scope=SCOPE_SKILL_KB)
        restored.windowed_delivery=True
        restored.restore_delivery_windows(self.registry.export_delivery_windows())
        self.assertEqual(_basis_ref(restored,'run',dict(source_ref=ref))[0]['excerpt'],'前段')


class BoundInputTests(unittest.TestCase):
    def setUp(self):
        self.context,self.source,self.registry,_ = fixture()
        self.calls = []
        self.context['directory'] = dict(items=[])

    def make(self, count, *, frozen=None, limits=None, material_plan=None):
        rows = [dict(entry_id=f'm{i}',name=f'合成药{i}',source_role='order',classification='drug',
            sources=[]) for i in range(count)]
        def dispatch(name,args):
            self.calls.append((name,args))
            payload = dict(ok=True,source_kind='record',**{k:self.context[k] for k in
                ('general_run_id','encounter_id','version_id','parse_run_id')})
            if name == 'patient_record_medication_list':
                cursor=args.get('cursor',0);end=min(cursor+3,count)
                payload.update(items=rows[cursor:end],next_cursor=end if end<count else None,
                    has_more=end<count,total=count,status='partial')
            else:
                payload.update(items=[],total=0,complete=True,next_cursor=None,citation_eligible=False)
            return ToolDispatchResult(payload)
        names = ('patient_record_medication_list','read_skill_kb_section')
        tool_set = RuntimeToolSet(schemas=[dict(type='function',function=dict(name=n,
            parameters=dict(type='object',properties={}))) for n in names],
            executors={n:(lambda a,n=n:dispatch(n,a)) for n in names})
        budget=ToolLoopBudget(SimpleNamespace())
        version=dict(input_schema=INPUT,skill_config_json={'record_reading_contract':'bound_document_v1'})
        if limits:
            version['skill_config_json']['material_plan']=plan(limits=limits)
        if material_plan is not None:
            version['skill_config_json']['material_plan']=material_plan
        if frozen:
            from app.services.runtime_limits import apply_budget
            version['_runtime_limits']=frozen
            apply_budget(budget,frozen)
        input_adapter=BoundDocumentInput(conn=None,run_id='run',context=self.context,
            version=version,
            registry=self.registry,tool_set=tool_set,loop_budget=budget,prompt='核对',user_input='合成')
        return input_adapter

    def test_packet_enumeration_trace_and_snapshot_commit_to_all_decisions(self):
        from app.services.check_items_contract import declaration as item_declaration, digest, validate_snapshot
        from app.services.per_check_packet_contract import validate_packet_snapshot
        from app.services.structured_table_result_service import TableRowAccumulator
        from tests.support.packet_v2 import frozen, version

        skill = version()
        options = frozen(skill, compact_coverage=True)
        self.assertEqual(options.get('coverage_projection'), 'source_enumeration_summary/v1')
        legacy = {k: deepcopy(v) for k, v in options.items()
            if k not in ('coverage_projection', 'packet_spec_hash', 'snapshot_hash')}
        legacy['packet_spec_hash'] = digest({k: v for k, v in legacy.items() if k != 'run_id'})
        legacy['snapshot_hash'] = digest(legacy)
        self.assertNotEqual(legacy['packet_spec_hash'], options['packet_spec_hash'])
        for snapshot in (legacy, options):
            validate_packet_snapshot(snapshot, run_id=snapshot['run_id'], version_id=snapshot['skill_version_id'])
        with self.assertRaisesRegex(ValueError, 'packet_snapshot_identity_invalid'):
            validate_packet_snapshot(dict(options, coverage_projection='changed'), run_id=options['run_id'],
                version_id=options['skill_version_id'])
        unknown = dict(legacy, coverage_projection='unsupported/v1')
        unknown['packet_spec_hash'] = digest({k: v for k, v in unknown.items()
            if k not in ('run_id', 'packet_spec_hash', 'snapshot_hash')})
        unknown['snapshot_hash'] = digest({k: v for k, v in unknown.items() if k != 'snapshot_hash'})
        with self.assertRaisesRegex(ValueError, 'packet_coverage_projection_invalid'):
            validate_packet_snapshot(unknown, run_id=options['run_id'], version_id=options['skill_version_id'])

        decisions = [dict(row_id='original', status='unknown', reason='source_field_unknown'),
            dict(row_id='other', status='excluded', reason='source_type_not_selected'),
            dict(row_id='filtered', status='excluded', reason='exact_value_not_selected', fields=['名称'])]
        counts = dict(SYNTHETIC=dict(total=3, included=0, excluded=2, unknown=1))
        enumeration = dict(objects={'original': dict(entry_id='original', name='合成项', sources=[], source_status='unknown')},
            all_rows=[], complete=True, identity=dict(kind='source_only'), decisions=decisions, counts=counts)
        projections = []
        self.context['structure_id'] = 'synthetic-structure'
        for snapshot in (legacy, options):
            with patch('app.services.patient_record_snapshots.bound_source_rows', return_value=(enumeration, {})):
                reader = BoundDocumentInput(conn=None, run_id='run', context=self.context,
                    version=dict(skill, _packet_snapshot=snapshot), registry=self.registry,
                    tool_set=RuntimeToolSet(schemas=[], executors={}), loop_budget=ToolLoopBudget(SimpleNamespace()),
                    prompt='核对', user_input='合成')
            acc = TableRowAccumulator(run_id='run', item_contract=item_declaration(skill))
            acc.bind_items(reader, snapshot['skill_version_id'])
            validate_snapshot(acc.item_snapshot)
            coverage = acc.item_snapshot['source_enumeration']
            trace, = [s for s in reader.steps if s.get('step') == 'record_source_rows_enumeration']
            self.assertEqual({k: v for k, v in trace.items() if k != 'step'}, coverage)
            self.assertEqual(coverage['counts'], counts)
            self.assertEqual(reader.source_enumeration['decisions'], decisions)
            self.assertEqual(acc.item_snapshot['object_ids'], ['original'])
            projections.append(coverage)

        self.assertEqual(projections[0]['decisions'], decisions)
        self.assertNotIn('decisions', projections[1])
        self.assertEqual(projections[1]['decisions_summary'], dict(count=3, ordered_sha256=digest(decisions),
            reason_counts=dict(source_field_unknown=1, source_type_not_selected=1, exact_value_not_selected=1),
            status_counts=dict(unknown=1, excluded=2)))

    def test_new_budget_delivers_all_61_plus_medications(self):
        from app.services.runtime_limits import derive_budget
        frozen=derive_budget(dict(S=100000,O=16384,capacity_source='fixture'),route='record',checks=[])
        for count in (61,84):
            with self.subTest(count=count):
                reader=self.make(count,frozen=frozen)
                self.assertEqual(len(reader.delivery.expected),count)
                reader.loop_budget.input_sent(reader.messages())
                self.assertEqual(reader.delivery.navigation_sent,set(reader.delivery.expected))
                self.assertEqual(reader.loop_budget.frozen_limits['object_count'],count)
                self.assertLessEqual(reader.loop_budget.max_seconds,432000)

    def finish_empty(self, reader):
        from app.services import patient_record_result_contract as gate
        draft=dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')},
            facts=[],issues=[],ledger=[],notes=[],gaps=[])
        with patch.object(gate.contexts,'start_run_context',return_value=(self.context,{},{})), \
             patch.object(gate.contexts,'receipt_context',return_value=(self.context,{},{})):
            return reader.finish(draft)['output_object']

    def test_real_constructor_can_finish_without_legacy_material_initialization(self):
        reader=self.make(0)
        self.assertEqual(reader.requested_object_ids,set())
        self.assertIsNone(reader.loop_budget.max_attempts)
        report=self.finish_empty(reader)
        self.assertEqual(report['material_coverage']['expected_count'],0)
        self.assertEqual(report['medication_navigation_delivery']['expected_count'],0)
        self.assertTrue(any(s.get('step')=='document_delivery_snapshot' for s in reader.steps))

    def test_real_constructor_records_detailed_requests_but_keeps_catalogue_navigation_separate(self):
        reader=self.make(1,material_plan=plan([declaration('record.diagnoses')]))
        payload=dict(ok=True,category='procedure',status='complete',has_more=False,next_cursor=None,
            items=[dict(fact_id='procedure-1',fields={'name':'合成对象'},
                sources=[dict(page_no=99,unit_id='unread',start=0,end=4)])])
        reader.returned('patient_record_list_records',payload,dict(category='procedure',detail=False))
        self.assertEqual(reader.requested_object_ids,set())
        coverage=self.finish_empty(reader)['material_coverage']
        # Both the constructor's medication and this catalogue object remain
        # enumerated facts; navigation alone makes neither a required delivery.
        self.assertEqual((coverage['expected_count'],coverage['pending_count']),(2,2))
        self.assertEqual(len(coverage['objects']),2)
        self.assertEqual((coverage['required_expected_count'],coverage['required_delivered_count'],
            coverage['required_pending_count']),(0,0,0))
        self.assertTrue(all(obj['required_delivery'] is False for obj in coverage['objects']))
        reader.returned('patient_record_list_records',payload,dict(category='procedure',detail=True))
        self.assertEqual(reader.requested_object_ids,{('record.procedures','procedures_procedure-1')})
        report=self.finish_empty(reader)
        coverage=report['material_coverage']
        self.assertEqual((coverage['expected_count'],coverage['pending_count']),(2,2))
        self.assertEqual((coverage['required_expected_count'],coverage['required_delivered_count'],
            coverage['required_pending_count']),(1,0,1))
        self.assertEqual({(obj['block_id'],obj['object_id']) for obj in coverage['objects']
            if obj['required_delivery']},{('record.procedures','procedures_procedure-1')})
        self.assertEqual(report['analysis_completion'],'not_completed')
        self.assertTrue(coverage['interrupted'])
        self.assertTrue(any(g['code']=='coverage_incomplete' and
            '尚未形成有已交付病历原文' in g.get('detail','') for g in report['gaps']))
        from app.services.check_result_completion import derive
        self.assertEqual(derive(report,status='success')['state'],'incomplete')
        self.assertIsNone(reader.loop_budget.max_attempts)
        # Existing navigation uses an entry-id map key. A detailed re-request
        # must reuse its frozen object rather than add a second object-id key.
        reader.returned('patient_record_medication_list',dict(ok=True,status='complete',has_more=False,
            items=[dict(entry_id='m0',name='合成药0',sources=[])]),dict(detail=True))
        self.assertEqual(len([o for o in reader.preparation.enumerated_objects.values()
            if o.get('entry_id')=='m0']),1)
        self.assertIn(('record.medications','m_m0'),reader.requested_object_ids)
        coverage=self.finish_empty(reader)['material_coverage']
        self.assertEqual((coverage['expected_count'],coverage['required_expected_count'],
            coverage['required_pending_count']),(2,2,2))
        self.assertEqual(len(coverage['objects']),2)

    def test_real_constructor_completes_verified_actually_sent_objects(self):
        from app.services import patient_record_result_contract as gate
        from app.services.check_result_completion import derive
        for kind,label in (('medication','用药'),('charge','收费'),('lab','检验')):
            with self.subTest(kind=kind):
                self.context,self.source,self.registry,_ = fixture()
                self.context['directory'] = dict(items=[])
                reader=self.make(1,material_plan=plan([declaration('record.diagnoses')]))
                text=f'合成{label}对象原文。'
                source=dict(self.source,source_ref=f'record-{kind}',excerpt=text,
                    end=len(text),unit_id=f'unit-{kind}',unit_length=len(text),
                    content_hash=gate.evidence.digest(text))
                catalogue=dict(ok=True,category='procedure',status='complete',has_more=False,next_cursor=None,
                    items=[dict(fact_id='procedure-1',fields={'name':f'合成{label}对象'},
                        sources=[dict(page_no=source['page_no'],unit_id=source['unit_id'],start=0,end=len(text))])])
                reader.returned('patient_record_list_records',catalogue,dict(category='procedure',detail=False))
                self.assertEqual(reader.requested_object_ids,set())
                reader.returned('patient_record_list_records',catalogue,dict(category='procedure',detail=True))
                self.assertEqual(reader.requested_object_ids,{('record.procedures','procedures_procedure-1')})
                pending=self.finish_empty(reader)['material_coverage']
                self.assertEqual((pending['expected_count'],pending['pending_count']),(2,2))
                self.assertEqual((pending['required_expected_count'],pending['required_delivered_count'],
                    pending['required_pending_count']),(1,0,1))
                payload=dict(ok=True,source_kind='record',**{k:self.context[k] for k in
                    ('general_run_id','encounter_id','version_id','parse_run_id')},
                    items=[dict(text=text,source=source)],has_more=False)
                reader.returned('patient_record_read_original',payload)
                window=self.registry.delivery_windows[source['source_ref']]
                self.assertFalse(window['actually_sent'])
                reader.loop_budget.input_sent([*reader.messages(),
                    dict(role='tool',content=json.dumps(payload,ensure_ascii=False))])
                self.assertTrue(window['actually_sent'])
                self.assertEqual(window['source']['source_role'],'object')
                self.assertTrue(reader.delivery.allows(source['source_ref'],0,len(text)))
                draft=dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')},
                    facts=[dict(fact_id='verified-object',dimension='other',
                        record_refs=[dict(source_ref=source['source_ref'],excerpt=text)])],
                    issues=[],ledger=[],notes=[],gaps=[])
                with patch.object(gate.contexts,'start_run_context',return_value=(self.context,{},{})), \
                     patch.object(gate.contexts,'receipt_context',return_value=(self.context,{},{})), \
                     patch.object(gate.evidence,'lookup',return_value=source):
                    result=reader.finish(draft)
                self.assertEqual(result['status'],'success',result['audit'])
                self.assertEqual(result['audit']['rejections'],[])
                report=result['output_object']
                self.assertEqual(report['facts'][0]['record_evidence_status'],'verified')
                self.assertEqual(report['facts'][0]['record_refs'][0]['source_ref'],source['source_ref'])
                self.assertEqual(report['facts'][0]['record_refs'][0]['excerpt'],text)
                self.assertEqual(report['analysis_completion'],'completed')
                coverage=report['material_coverage']
                self.assertFalse(coverage['interrupted'])
                self.assertEqual((coverage['expected_count'],coverage['delivered_count'],coverage['pending_count']),(2,1,1))
                self.assertEqual((coverage['required_expected_count'],coverage['required_delivered_count'],
                    coverage['required_pending_count']),(1,1,0))
                self.assertEqual({(obj['block_id'],obj['object_id'],obj['delivery_status'])
                    for obj in coverage['objects'] if obj['required_delivery']},
                    {('record.procedures','procedures_procedure-1','delivered')})
                self.assertTrue(any(obj['entry_id']=='m0' and obj['delivery_status']=='not_delivered'
                    and obj['required_delivery'] is False for obj in coverage['navigation_objects']))
                self.assertFalse(any(g['code']=='coverage_incomplete' and
                    '尚未形成有已交付病历原文' in g.get('detail','') for g in report['gaps']))
                projection=derive(report,status='success')
                self.assertNotEqual(projection['state'],'incomplete')
                print(json.dumps(dict(event='bound_document_positive_control',kind=kind,
                    analysis_completion=report['analysis_completion'],
                    required_expected=coverage['required_expected_count'],
                    required_delivered=coverage['required_delivered_count'],
                    navigation_pending=coverage['pending_count'],interrupted=coverage['interrupted'],
                    gaps=report['gaps'],projection=projection),ensure_ascii=False))

    def test_large_schema_declaration_keeps_legacy_caps(self):
        reader=self.make(8,limits=dict(max_prompt_tokens=2000000,
            max_total_prompt_tokens=12000000,max_run_seconds=432600))
        self.assertEqual((reader.loop_budget.max_input,reader.loop_budget.max_total_input,
            reader.loop_budget.max_seconds),(48000,360000,900))

    def test_s1_s4_navigation_is_sent_100_percent_page_by_page_with_one_observer(self):
        for count in (21,8):
            with self.subTest(count=count):
                reader=self.make(count)
                self.assertEqual(len(reader.delivery.expected),count)
                self.assertFalse(reader.delivery.navigation_sent)
                self.assertFalse(reader.delivery.ranges)
                reader.loop_budget.input_sent(reader.messages())
                self.assertEqual(reader.delivery.navigation_sent,set(reader.delivery.expected))
                self.assertFalse(reader.delivery.ranges)
                self.assertEqual(sum(len(p['items']) for p in reader.delivery.medications),count)

    def test_record_attempt_caps_are_removed_but_input_total_time_caps_remain(self):
        reader=self.make(8);budget=reader.loop_budget
        self.assertEqual(budget.max_input,48000)
        self.assertEqual(budget.max_total_input,360000)
        self.assertIsNone(budget.max_attempts)
        for _ in range(12):budget.reserve_attempt(budget.payload([],[],{}))
        self.assertIsNone(budget.stop_reason([],[],{}))
        budget.total_input=360000
        self.assertEqual(budget.stop_reason([],[],{}),'cumulative_input_cap')
        budget.total_input=0
        budget.clock=lambda:budget.started+budget.max_seconds-budget.reserve_seconds+1
        self.assertEqual(budget.stop_reason([],[],{}),'time_cap')

    def test_shared_observer_composes_with_existing_consumer(self):
        budget=ToolLoopBudget(SimpleNamespace());seen=[]
        budget.input_observer=lambda messages:seen.append(messages)
        delivery=DocumentDelivery(self.registry,budget,[])
        budget.bind_delivery(delivery)
        budget.input_sent([])
        self.assertEqual(seen,[[]])

    def test_index_read_alias_routes_to_common_record_reader(self):
        reader=self.make(1)
        reader.preparation.enumerated_objects[('record.medications','m0')]['locations']=[dict(page_no=1,unit_id='u')]
        reader.dispatch('patient_record_read_original',dict(read_ref='m_m0'))
        self.assertEqual(self.calls[-1],('read_skill_kb_section',dict(source_kind='record',page_no=1,unit_id='u')))


class BoundDeliveryPG(unittest.TestCase):
    from tests.unit.test_bound_record_reader import BoundRecordReaderPG as _base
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

    def test_actual_native_loop_late_continuation_and_durable_old_report_exit(self):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        from app.services import skill_run_service as streams
        from app.services.patient_record_run_context import start_run_context
        from app.services.tool_runtime.run_tool_context import RunToolContext
        self.version['skill_config_json']=json.dumps({'record_reading_contract':'bound_document_v1'})
        with self.connection() as conn:
            self.install_original(conn)
            conn.execute("UPDATE document_content_units SET full_text=%s WHERE unit_id='1:blocks:0'",
                         ('合成用药信息待核对。'*300,))
            run_id=self.launch(conn,False)
            conn.execute("UPDATE general_runs SET status='running',started_at=NOW() WHERE run_id=%s",(run_id,))
            context,_,_=start_run_context(conn,run_id)
            real_build=runtime._build_tool_runtime_tool_set
            def build(**kwargs):
                tools=real_build(**kwargs)
                tools.executors['patient_record_medication_list']=lambda args:ToolDispatchResult(dict(
                    ok=True,**{k:context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                    items=[],total=0,next_cursor=None,status='complete'))
                return tools
            seen=[];late_ref=None
            def model(messages,tools,**kwargs):
                nonlocal late_ref
                seen.append(deepcopy(messages))
                reads=[json.loads(m['content']) for m in messages if m.get('role')=='tool']
                if len(reads)>=9:
                    source=reads[-1]['items'][0]['source'];late_ref=source['source_ref']
                    return dict(content=json.dumps(dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},
                        facts=[dict(fact_id='late',dimension='medication',record_refs=[dict(source_ref=late_ref)])],
                        issues=[],ledger=[],notes=[],gaps=[])))
                args=dict(source_kind='record',max_chars=200)
                if reads:args['continuation']=reads[-1]['continuation']
                else:args['page_no']=1
                return dict(content='',tool_calls=[dict(id=f'call{len(reads)}',type='function',
                    function=dict(name='read_skill_kb_section',arguments=json.dumps(args)))])
            with patch.object(runtime,'_build_tool_runtime_tool_set',side_effect=build), \
                 patch.object(tasks,'_call_llm_with_tools',side_effect=model):
                result=runtime.run_tool_runtime_agent(run_id=run_id,system_prompt='核对',user_input='合成检查',
                    bound_files=[],agent_policy={'max_steps':20},version_meta=self.version,host_conn=conn,
                    run_tool_context=RunToolContext.from_run(run_id=run_id,user_id=self.owner,encounter_context=context))
            self.assertEqual(result['status'],'success',result)
            self.assertEqual(len(seen),10)
            self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'],'verified')
            self.assertEqual(result['output_object']['facts'][0]['record_refs'][0]['source_ref'],late_ref)
            self.assertEqual(result['output_object']['clinical_review_status'],'pending_pharmacist_review')
            conn.commit()
        with patch.object(streams,'get_conn',self.connection):
            streams._update_run_success(run_id,result,runtime_mode='deep_agent')
        with self.connection() as conn:
            row=conn.execute('SELECT agent_trace_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            trace=json.loads(row['agent_trace_json'])
            snapshot=next(s for s in trace['steps'] if s.get('step')=='document_delivery_snapshot')
            restore=HostReceiptRegistry(request_id='restore',run_id=run_id,scope=SCOPE_SKILL_KB)
            restore.restore_delivery_windows({k:v for k,v in snapshot.items() if k!='step'})
            self.assertEqual(restore.resolve_window(late_ref)[0]['excerpt'],('合成用药信息待核对。'*300)[1600:1800])
