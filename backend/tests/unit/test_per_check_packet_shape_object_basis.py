"""Real failure containers and row ownership, with synthetic clinical text only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import json
import unittest
from app.services import per_check_packet_service as packets
from app.services.per_check_packet_input import PacketInput
from app.services.check_items_contract import object_basis_present, resolve_item_basis, digest
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.tool_runtime.registry import ToolDispatchResult
from tests.unit import test_per_check_packet_executor as fixtures
from unittest.mock import patch


class ShapeAndObjectBasis(unittest.TestCase):
    def resource(self):
        return fixtures.PacketExecutorTests().resource()

    def response(self, args):
        return dict(finish_reason='tool_calls',tool_calls=[dict(function=dict(
            name='append_table_rows',arguments=json.dumps(args,ensure_ascii=False)))])

    def malformed_rows(self, args):
        row=args['rows'][0]
        # Observed structure: [{"cells":{...}, {"basis":[...]}] (unclosed row).
        return '[{"cells":'+json.dumps(row['cells'])+', '+json.dumps(dict(basis=row['basis']))+']'

    def test_real_miswrapped_rows_preserve_values_and_other_damage_gets_specific_feedback(self):
        resource=self.resource();args=packets.example_submission(resource)
        wrapped=dict(args,rows='\n'+self.malformed_rows(args)+'\n')
        self.assertEqual(packets.parse(self.response(wrapped),resource),args)
        bad=dict(args,rows=self.malformed_rows(args)[:-1])
        with self.assertRaises(packets.PacketSubmissionError) as caught:
            packets.parse(self.response(bad),resource)
        feedback=caught.exception.feedback
        issue=feedback['issues'][0]
        self.assertEqual(issue['field'],'rows')
        self.assertEqual(issue['actual'],'serialized_rows_invalid_json_check_cells_basis_nesting')
        self.assertNotIn('资料不足',json.dumps(feedback,ensure_ascii=False))
        self.assertIn('cells',packets.messages(resource,feedback)[-1]['content'])
        self.assertEqual(packets.parse(self.response(args),resource),args)

    def test_lossless_serialized_rows_and_columns_order_preserve_all_values(self):
        resource=self.resource();args=packets.example_submission(resource)
        value=dict(args,columns=list(reversed(args['columns'])),rows=json.dumps(args['rows']))
        self.assertEqual(packets.parse(self.response(value),resource),args)

    def test_wrong_identity_check_enum_truncation_and_multiple_rows_still_rejected(self):
        resource=self.resource();args=packets.example_submission(resource)
        for key,value in [('object_id','foreign'),('check_id','foreign'),('conclusion_code','foreign')]:
            bad=deepcopy(args);bad['rows'][0]['cells'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                packets.parse(self.response(dict(bad,rows=json.dumps(bad['rows']))),resource)
            with self.assertRaises(ValueError):
                packets.parse(self.response(dict(bad,rows=self.malformed_rows(bad))),resource)
        for bad in [dict(args,rows=args['rows']*2),dict(args,rows=[dict(cells=args['rows'][0]['cells']),dict(basis=[],extra=True)]),dict(args,extra=True)]:
            with self.assertRaises(ValueError):packets.parse(self.response(bad),resource)
        with self.assertRaises(ValueError):packets.parse(dict(self.response(args),finish_reason='length'),resource)

    def record_adapter(self):
        registry=HostReceiptRegistry(request_id='r',scope=SCOPE_SKILL_KB,run_id='r');registry.windowed_delivery=True
        text='合成甲剂量\n合成乙剂量\n';cut=text.index('合成乙')
        rows=[dict(row_no=1,start=0,end=cut),dict(row_no=2,start=cut,end=len(text))]
        def source(n):return dict(unit_id='u',page_no=1,row_no=n)
        objects=[dict(object_id='a',name='合成甲',sources=[source(1)]),dict(object_id='b',name='合成乙',sources=[source(2)])]
        expected={o['object_id']:dict(entry_id=o['object_id'],sources=o['sources'],groups=['g'],
            field_sources=dict(dose_raw=deepcopy(o['sources'])),dose_raw='合成剂量') for o in objects}
        snapshot=dict(object_collection='medication_entries',object_ids=['a','b'],objects=objects)
        src=dict(source_ref='ref',source_kind='record',source_role='object',general_run_id='r',
            unit_id='u',page_no=1,start=0,end=len(text),table_rows=rows)
        def dispatch(*args):
            if 'ref' not in registry.delivery_windows:
                registry.prepare_window('ref',start=0,end=len(text),text=text,source=src);registry.return_window('ref')
            return ToolDispatchResult(dict(items=[dict(text=text,source=src,table_rows=rows)]))
        host=SimpleNamespace(conn=None,cancelled=lambda:False,loop_budget=ToolLoopBudget(SimpleNamespace()),
            delivery=SimpleNamespace(expected=expected),registry=registry,dispatch=dispatch,returned=lambda *a:None)
        return PacketInput(SimpleNamespace(item_input=host,item_snapshot=snapshot,run_id='r')),registry,text,rows

    def test_real_reader_sends_target_only_then_ownership_false_positive_and_true_positive(self):
        adapter,_,text,rows=self.record_adapter()
        check=dict(input_scope=dict(complete_object=True),references=[],focus_fields=[])
        data=adapter.read(adapter.snapshot['objects'][0],check,lambda:None)
        self.assertEqual([r['text'] for r in data['originals']],[text[:rows[0]['end']]])
        # Resolve the delivered own row, then check ownership with the unchanged
        # parent snapshot. A separately delivered foreign row must still fail.
        registry=HostReceiptRegistry(request_id='r',scope=SCOPE_SKILL_KB,run_id='r');registry.windowed_delivery=True
        registry.restore_delivery_windows(data['windows'])
        window=registry.delivery_windows['ref'];window.update(actually_sent=True,sent_ranges=[(0,len(text))])
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            own,bad=resolve_item_basis([dict(source_ref='ref',quote=text[:rows[0]['end']])],registry=registry,
                run_id='r',context={},conn=None,delivery=None,source_ranges={'ref':[(0,rows[0]['end'])]})
            foreign,_=resolve_item_basis([dict(source_ref='ref',quote=text[rows[1]['start']:])],registry=registry,
                run_id='r',context={},conn=None,delivery=None)
        self.assertFalse(bad);self.assertEqual(len(own),1);self.assertEqual(len(foreign),1)
        self.assertTrue(object_basis_present(adapter.snapshot,'a',own,registry,parent_snapshot=adapter.snapshot))
        self.assertFalse(object_basis_present(adapter.snapshot,'a',foreign,registry,parent_snapshot=adapter.snapshot))
        from app.services.structured_table_result_service import TableRowAccumulator
        resource=self.resource();check=resource['check']
        cells=dict(packets.example_submission(resource)['rows'][0]['cells'],object_id='a',
            conclusion_code='not_applicable',conclusion='不适用',reason='【不适用】合成检查项不适用')
        for quote,expected_gap in [(text[:rows[0]['end']],False),(text[rows[1]['start']:],True)]:
            acc=TableRowAccumulator(registry=registry,run_id='r',item_contract=dict(
                object_collection='medication_entries',checks=[check]))
            acc.item_snapshot=dict(adapter.snapshot,checks=[check],check_ids=[check['check_id']])
            acc.item_snapshot['snapshot_hash']=digest(acc.item_snapshot)
            acc.item_input=SimpleNamespace(conn=None,context={},delivery=None,input_gaps=[],
                object_scope=dict(snapshot=adapter.snapshot))
            acc.item_revalidate=lambda:None
            args=dict(columns=packets.COLUMNS,start_row=0,rows=[dict(cells=cells,basis=[dict(source_ref='ref',quote=quote)])])
            with patch('app.services.check_items_contract.authorize_source',return_value=None):
                receipt=acc._append_items(args)
            self.assertTrue(receipt['ok'])
            item=acc.item_rows['a',check['check_id']]
            self.assertEqual('object_original_not_for_object' in item['gap_reasons'],expected_gap)

    def test_real_reader_field_selection_does_not_expand_to_expected_entry(self):
        adapter,_,text,rows=self.record_adapter()
        expected=adapter.host.delivery.expected['a']
        expected['sources'] += adapter.host.delivery.expected['b']['sources']
        check=dict(input_scope=dict(complete_object=False),references=[],focus_fields=[dict(field_key='dose_raw',scope='object')])
        data=adapter.read(adapter.snapshot['objects'][0],check,lambda:None)
        self.assertTrue(data['originals'])
        self.assertTrue(all(r['text']==text[:rows[0]['end']] for r in data['originals']))
