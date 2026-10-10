"""Packet-only query, host citation identity, common prefix and proven wrappers."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch
from app.services import per_check_packet_service as packets
from app.services import per_check_packet_retrieval as retrieval
from app.services.check_items_contract import resolve_item_basis
from tests.unit import test_per_check_packet_executor as fixtures
from tests.unit import test_per_check_packet_shape_object_basis as shape_fixtures


class PacketPR3b(unittest.TestCase):
    def resource(self):
        return fixtures.PacketExecutorTests().resource()

    def response(self,args):
        return dict(finish_reason='tool_calls',tool_calls=[dict(function=dict(
            name='append_table_rows',arguments=json.dumps(args,ensure_ascii=False)))])

    def test_query_uses_only_check_quote_and_declared_scope_as_exact_data(self):
        check=dict(label='选择',instruction='核对',source_quote='Ⅰ类\n  原文',focus_fields=[])
        scope=dict(text='对象范围\n  原文',unrelated='不得进入')
        data=json.loads(retrieval.build_packet_query(check,[],[],object_scope=scope)['query'])
        self.assertEqual(data['source_quote'],check['source_quote'])
        self.assertEqual(data['object_scope_text'],scope['text'])
        self.assertNotIn('unrelated',data)
        self.assertNotIn('object_scope_text',json.loads(retrieval.build_packet_query(check,[],[])['query']))
        with self.assertRaisesRegex(ValueError,'query_input_cap'):
            retrieval.build_packet_query(dict(check,source_quote='x'*20000),[],[])

    def test_common_prompt_and_tool_prefix_across_different_objects_checks(self):
        a=self.resource();a['shared_instructions']='共同说明：逐项核验'
        b=deepcopy(a);b['object']['object_id']='other';b['check']['check_id']='other-check'
        b['check']['instruction']='其他检查';b['input']['originals']=[dict(text='其他原文')]
        self.assertEqual(packets.submission_tool(a),packets.submission_tool(b))
        self.assertEqual(packets.messages(a)[0],packets.messages(b)[0])
        self.assertIn(a['shared_instructions'],packets.messages(a)[0]['content'])
        wire=lambda r:json.dumps(dict(tools=[packets.submission_tool(r)],messages=packets.messages(r)),ensure_ascii=False).encode()
        prefix=os.path.commonprefix([wire(a),wire(b)])
        self.assertGreater(len(prefix),2000)
        self.assertLess(len(prefix),min(len(wire(a)),len(wire(b))))
        self.assertNotIn('page_no',packets.submission_tool(a)['function']['parameters']['properties']['rows']['items']['properties']['basis']['items']['properties'])

    def test_proven_split_row_normalized_without_value_or_identity_changes(self):
        r=self.resource();args=packets.example_submission(r)
        args['rows'][0]['basis']=[dict(source_ref='ref',quote='逐字合成原文')]
        split=[dict(cells=args['rows'][0]['cells']),dict(basis=args['rows'][0]['basis'])]
        for rows in (split,json.dumps(split)):
            self.assertEqual(packets.parse(self.response(dict(args,rows=rows)),r),args)
        for rows in (args['rows']*2,split+split,[dict(split[0],extra=1),split[1]],list(reversed(split))):
            with self.assertRaises(packets.PacketSubmissionError):
                packets.parse(self.response(dict(args,rows=rows)),r)
        wrong=deepcopy(split);wrong[0]['cells']['object_id']='foreign'
        with self.assertRaises(packets.PacketSubmissionError):packets.parse(self.response(dict(args,rows=wrong)),r)

    def basis_fixture(self):
        adapter,registry,text,rows=shape_fixtures.ShapeAndObjectBasis().record_adapter()
        # Real window owner; test only domain authorization, never byte admission.
        src=dict(source_ref='ref',source_kind='record',source_role='object',general_run_id='r',unit_id='u',page_no=7)
        registry.prepare_window('ref',start=0,end=len(text),text=text,source=src)
        registry.return_window('ref')
        return adapter,registry,text,rows

    def test_host_page_and_exact_offsets_but_old_nonpacket_page_check_unchanged(self):
        _,registry,text,rows=self.basis_fixture()
        registry.delivery_windows['ref'].update(actually_sent=True,sent_ranges=[(0,rows[0]['end'])])
        claim=dict(source_ref='ref',quote='合成甲剂量',page_no=999)
        kwargs=dict(registry=registry,run_id='r',context=dict(table_ref=True),conn=None,delivery=None)
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            accepted,bad=resolve_item_basis([claim],packet_scope=True,**kwargs)
            self.assertFalse(bad);self.assertEqual(accepted[0]['page_no'],7)
            self.assertEqual((accepted[0]['start'],accepted[0]['end']),(0,len(claim['quote'])))
            self.assertEqual(resolve_item_basis([claim],**kwargs)[1][0]['code'],'source_page_mismatch')
            no_page=dict(source_ref='ref',quote=claim['quote'])
            self.assertEqual(resolve_item_basis([no_page],packet_scope=True,**kwargs)[0][0]['page_no'],7)

    def test_fake_quote_wrong_window_unsent_and_cross_object_still_rejected(self):
        adapter,registry,text,rows=self.basis_fixture()
        kwargs=dict(registry=registry,run_id='r',context=dict(table_ref=True),conn=None,delivery=None,packet_scope=True)
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            for claim in [dict(source_ref='other',quote='合成甲剂量'),dict(source_ref='ref',quote='合成甲剂量')]:
                self.assertFalse(resolve_item_basis([claim],**kwargs)[0])
            registry.delivery_windows['ref'].update(actually_sent=True,sent_ranges=[(0,len(text))])
            for quote in ('伪造原文','合成 甲剂量',text[rows[1]['start']:]):
                accepted,bad=resolve_item_basis([dict(source_ref='ref',quote=quote)],source_ranges={'ref':[(0,rows[0]['end'])]},**kwargs)
                self.assertFalse(accepted);self.assertTrue(bad)
            # If a foreign window was sent independently, existing ownership gate still rejects it.
            from app.services.check_items_contract import object_basis_present
            foreign,_=resolve_item_basis([dict(source_ref='ref',quote=text[rows[1]['start']:])],**kwargs)
            self.assertFalse(object_basis_present(adapter.snapshot,'a',foreign,registry,parent_snapshot=adapter.snapshot))
