from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch
from app.services.per_check_packet_input import PacketInput, staged_registry
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.check_items_contract import bind_table_input, declaration
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit.test_table_check_items import version, obj
from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB

class PacketInputs(unittest.TestCase):
    def table(self):
        budget=ToolLoopBudget(SimpleNamespace())
        acc=TableRowAccumulator(run_id='r',item_contract=declaration(version(2)))
        message=bind_table_input(acc,obj(),conn=None,user_id='actor',budget=budget,steps=[],version_id='v')
        return acc,message,PacketInput(acc,message)

    def test_scope_sent_bytes_never_grant_a_new_packet(self):
        acc,message,adapter=self.table()
        acc.item_input.delivery.input_sent([message])
        check=dict(acc.item_contract['checks'][0],input_scope=dict(complete_object=True),references=[])
        data=adapter.read(acc.item_snapshot['objects'][0],check,lambda:None)
        staged=staged_registry('r',list(acc.registry.delivery_windows.values()))
        self.assertTrue(all(not w['actually_sent'] and not w['sent_ranges'] for w in staged.delivery_windows.values()))
        self.assertTrue(all(not w['actually_sent'] for w in data['windows']['windows']))

    def test_declared_table_field_values_only_and_missing_field_explicit(self):
        acc,message,adapter=self.table()
        check=dict(acc.item_contract['checks'][0],input_scope=dict(complete_object=True),references=[],
            focus_fields=[dict(field_key='剂量',scope='object')])
        data=adapter.read(acc.item_snapshot['objects'][0],check,lambda:None)
        self.assertEqual(data['fields'][0]['values'],['10mg','20mg'])
        self.assertEqual(data['gaps'],[])
        field_only=deepcopy(check);field_only['input_scope']['complete_object']=False
        limited=adapter.read(acc.item_snapshot['objects'][0],field_only,lambda:None)
        self.assertEqual(limited['originals'],[])
        self.assertEqual(limited['fields'][0]['values'],['10mg','20mg'])
        self.assertIn('packet_field_original_unavailable',limited['gaps'])
        self.assertEqual(limited['windows']['windows'],[])
        check['focus_fields'][0]['field_key']='不存在'
        self.assertIn('packet_field_unavailable',adapter.read(acc.item_snapshot['objects'][0],check,lambda:None)['gaps'])

    def test_explicit_empty_reference_does_not_inherit_or_search(self):
        acc,message,adapter=self.table()
        check=dict(acc.item_contract['checks'][0],input_scope=dict(complete_object=True),references=[])
        data=adapter.read(acc.item_snapshot['objects'][0],check,lambda:None)
        self.assertNotIn('packet_reference_preparation_pending',data['gaps'])
        del check['references']
        self.assertNotIn('packet_reference_preparation_pending',adapter.read(acc.item_snapshot['objects'][0],check,lambda:None)['gaps'])

    def test_medication_related_fields_only_from_declared_group_sources(self):
        registry=HostReceiptRegistry(request_id='r',scope=SCOPE_SKILL_KB,run_id='r');registry.windowed_delivery=True
        def entry(oid,group):return dict(entry_id=oid,groups=[group],sources=[dict(unit_id=oid,page_no=1,row_no=1)],
            field_sources=dict(dose_raw=[dict(unit_id=oid,page_no=1,row_no=1)]),dose_raw='原剂量')
        expected={oid:entry(oid,group) for oid,group in [('target','g'),('related','g'),('other','h')]}
        snapshot=dict(object_collection='medication_entries',object_ids=list(expected),objects=[dict(object_id=oid,sources=e['sources']) for oid,e in expected.items()])
        host=SimpleNamespace(conn=None,run_id='r',registry=registry,delivery=SimpleNamespace(expected=expected))
        acc=SimpleNamespace(item_input=host,item_snapshot=snapshot,run_id='r')
        adapter=PacketInput(acc)
        seen=[]
        def read(host,snapshot,check):
            values=[]
            for oid in snapshot['object_ids']:
                seen.append(oid)
                source=dict(source_ref=oid,source_kind='record',source_role='object',general_run_id='r',start=0,end=3)
                if oid not in registry.delivery_windows:
                    registry.prepare_window(oid,start=0,end=3,text='合成行',source=source);registry.return_window(oid)
                values.append(dict(object_id=oid,rows=[dict(text='合成行',source=source)]))
            return values,{}
        check=dict(input_scope=dict(complete_object=True),references=[],focus_fields=[dict(field_key='dose_raw',scope='related_objects')])
        with patch('app.services.per_object_scope_service.original_rows',side_effect=read):data=adapter.read(snapshot['objects'][0],check,lambda:None)
        self.assertEqual(seen,['target','related'])
        self.assertEqual(data['fields'][0]['values'][0]['object_id'],'related')
        self.assertNotIn('other',json.dumps(data))
        field_only=dict(input_scope=dict(complete_object=False),references=[],focus_fields=[])
        seen.clear()
        with patch('app.services.per_object_scope_service.original_rows',side_effect=read):
            limited=adapter.read(snapshot['objects'][0],field_only,lambda:None)
        self.assertEqual(seen,[]);self.assertEqual(limited['originals'],[])
        self.assertIn('packet_object_original_incomplete',limited['gaps'])

    def test_unknown_record_context_field_is_a_gap_without_synthetic_original(self):
        acc,message,adapter=self.table()
        check=dict(input_scope=dict(complete_object=True),references=[],focus_fields=[dict(field_key='任意上下文',scope='context')])
        data=adapter.read(acc.item_snapshot['objects'][0],check,lambda:None)
        self.assertEqual(data['gaps'],['packet_field_unavailable'])
