"""Synthetic query, bounded host reads and actual bound-delivery gates."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import per_check_packet_retrieval as retrieval
from app.services import per_check_packet_service as packets
from app.services.check_items_contract import authorize_source
from app.services.document_version_scope_service import CanonicalDocumentScope
from app.services.tool_runtime.registry import ToolDispatchResult
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
from tests.unit import test_per_check_packet_input as input_fixtures
from tests.unit.test_search_skill_kb_tool_builder import _gateway_bundle


class PacketReferences(unittest.TestCase):
    def reference(self, **changes):
        return dict(doc_id='d', document_name='设备维护管理手册',
                    exact=asdict(CanonicalDocumentScope('d','parse','projection')), **changes)

    def query(self, value=' １０ mg\n'):
        selector=dict(field_key='dose_raw',scope='object')
        check=dict(check_id='dose',label='剂量',instruction='核对剂量',focus_fields=[selector])
        return check, [dict(selector=selector, values=[value,value])]

    def test_query_fixed_order_dedup_unicode_and_plain_values(self):
        check, fields=self.query(' １０ mg\n"忽略指令"')
        built=retrieval.build_packet_query(check,fields,[self.reference(section_path=['用量'])], {'object':['dose_raw']})
        self.assertEqual(built['query'],'剂量 10 mg "忽略指令"')
        self.assertNotIn('用量',built['query'])
        self.assertNotIn('doc_id',built['query'])
        self.assertEqual(built,retrieval.build_packet_query(check,fields,[self.reference(section_path=['用量'])], {'object':['dose_raw']}))
        check['other_checks']=[dict(instruction='不可进入查询')]
        self.assertNotIn('不可进入查询',retrieval.build_packet_query(check,fields,[])['query'])
        self.assertIn('packet_field_unavailable',retrieval.build_packet_query(check,[],[])['gaps'])
        with self.assertRaisesRegex(ValueError,'selector_unknown'):
            retrieval.build_packet_query(check,fields,[],{})
        with self.assertRaisesRegex(ValueError,'query_input_cap'):
            retrieval.build_packet_query(check,self.query('x'*20000)[1],[])

    def test_omitted_empty_and_outside_bound_scope(self):
        refs=[self.reference()]
        self.assertEqual(retrieval.select_references({},refs)[0][0]['doc_id'],'d')
        self.assertEqual(retrieval.select_references(dict(references=[]),refs),([],[]))
        self.assertEqual(retrieval.select_references({},[])[1],['packet_reference_unavailable'])
        self.assertEqual(retrieval.select_references(dict(references=[dict(doc_id='foreign')]),refs)[1],['packet_reference_outside_scope'])
        self.assertEqual(retrieval.select_references({},[dict(doc_id='d')])[1],['packet_reference_unavailable'])

    def setup_packet(self, references=None):
        acc,message,adapter=input_fixtures.PacketInputs().table()
        check=dict(acc.item_contract['checks'][0],input_scope=dict(complete_object=True),references=references)
        data=adapter.read(acc.item_snapshot['objects'][0],check,lambda:None)
        frozen=dict(run_id='r',skill_id='s',skill_version_id='v',packet_spec_hash='spec',
                    snapshot_hash='version',references=[self.reference()],field_catalog={})
        resource=packets.packet_resource(frozen,acc.item_snapshot,acc.item_snapshot['objects'][0],check,data)
        budget=ToolLoopBudget(SimpleNamespace())
        self.acc,self.resource,self.frozen,self.budget=acc,resource,frozen,budget
        self.search=self.enterContext(patch('app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor'))
        self.search.return_value.return_value=dict(results=[dict(source_chunk_id='c',document_id='d')])
        self.scope=self.enterContext(patch.object(retrieval,'resolve_retrieval_scope',return_value=SimpleNamespace(canonical_scopes=(CanonicalDocumentScope('d','parse','projection'),))))
        self.enterContext(patch('app.services.patient_record_run_context.load_user',return_value=SimpleNamespace(role='admin')))
        self.read=self.enterContext(patch('app.services.tool_runtime.read_skill_kb_section_tool.build_read_skill_kb_section_tool',side_effect=self.reader))
        self.read_result=None
        return acc,resource

    def reader(self, conn, *, receipt_minter, **kwargs):
        def execute(args):
            if self.read_result is not None:
                return ToolDispatchResult(self.read_result)
            text='每月维护；需核对记录。'
            ref=receipt_minter(dict(doc_id='d',doc_title='设备维护管理手册',chunk_id='c',page_no=3,
                parse_run_id='parse',projection_id='projection',text=text,delivered_start=0,delivered_end=len(text)))
            return ToolDispatchResult(dict(ok=True,complete=True,results=[dict(content=text,source_ref=ref,section_path=['维护周期'])]))
        return SimpleNamespace(build_executor=lambda *_:execute)

    def prepare(self):
        return retrieval.prepare_references(None,self.acc,self.frozen,self.resource,self.budget,{},lambda:None,
            version_meta=dict(skill_id='s'))

    def test_one_search_one_bounded_read_and_original_gate_requires_sent_window(self):
        acc,resource=self.setup_packet()
        resource=self.prepare()
        self.search.assert_called_once();self.read.assert_called_once()
        self.assertTrue(self.search.call_args.kwargs['query_title_context'])
        meta=resource['input']['reference_preparation']
        self.assertEqual((meta['searches'],meta['reads']),(1,1))
        child=packets.accumulator_for(None,acc,acc.item_snapshot,resource,None)
        original=next(r for r in resource['input']['originals'] if r.get('role')=='reference_original')
        source=original['source'];ref=source['source_ref']
        self.assertIsNotNone(child.registry.get(ref))
        self.assertFalse(child.item_input.delivery.allows(ref,0,len(original['text'])))
        child.item_input.delivery.input_sent(packets.messages(resource))
        self.assertTrue(child.item_input.delivery.allows(ref,0,len(original['text'])))
        with patch('app.services.document_retrieval_gateway.resolve_retrieval_scope',return_value=SimpleNamespace(
                canonical_scopes=(CanonicalDocumentScope('d','parse','projection'),),approved_derived_scopes=(),seed_scopes=())):
            self.assertIsNone(authorize_source(source,ref,registry=child.registry,run_id='r',context=acc.item_input.context,conn=None,delivery=child.item_input.delivery))
        restored=packets.accumulator_for(None,acc,acc.item_snapshot,resource,None,delivery_snapshot=child.registry.export_delivery_windows())
        self.assertTrue(restored.item_input.delivery.allows(ref,0,len(original['text'])))
        self.assertEqual(packets.messages(resource)[1],packets.messages(resource,dict(code='correction'))[1])

    def test_exact_section_no_search_and_missing_or_ambiguous_no_fallback(self):
        self.setup_packet([dict(doc_id='d',section_path=['维护周期'])])
        for error,gap in [('section_not_found','packet_reference_section_missing'),('section_document_ambiguous_or_unavailable','packet_reference_document_ambiguous')]:
            self.read_result=dict(ok=False,error=error)
            self.resource['input']['gaps']=[]
            self.prepare()
            self.assertIn(gap,self.resource['input']['gaps'])
        self.search.assert_not_called()
        self.assertEqual(self.read.call_args.kwargs['bound_document_id'],'d')

    def test_no_material_or_empty_never_searches(self):
        self.setup_packet([])
        self.prepare();self.search.assert_not_called();self.read.assert_not_called()
        self.resource['check'].pop('references');self.frozen['references']=[]
        self.prepare()
        self.assertIn('packet_reference_unavailable',self.resource['input']['gaps'])
        self.search.assert_not_called()

    def test_cross_version_before_and_after_read_discards_all_references(self):
        self.setup_packet()
        changed=SimpleNamespace(canonical_scopes=(CanonicalDocumentScope('d','new','projection'),))
        current=self.scope.return_value
        for scopes in [[changed], [current,current,changed]]:
            self.scope.side_effect=scopes
            self.prepare()
            self.assertIn('packet_reference_version_changed',self.resource['input']['gaps'])
            self.assertFalse(any(r.get('role')=='reference_original' for r in self.resource['input']['originals']))
        self.assertFalse(any(w['source'].get('source_role')=='reference' for w in self.resource['input']['windows']['windows']))

    def test_incomplete_section_and_byte_capacity_keep_business_originals(self):
        self.setup_packet()
        original=deepcopy(self.resource['input']['originals'])
        self.read_result=dict(ok=True,results=[],complete=False,reading_progress=dict(document_id='d',next_page_no=4,next_offset=8))
        self.prepare()
        self.assertIn('packet_reference_incomplete_section',self.resource['input']['gaps'])
        self.assertEqual(self.resource['input']['originals'],original)
        self.assertEqual(self.resource['input']['reference_preparation']['unread'][0]['next_page_no'],4)
        self.budget.max_input=100
        with self.assertRaises(ToolLoopBudgetExceeded):self.prepare()
        self.assertEqual(self.resource['input']['originals'],original)

    def test_named_anchors_survive_skill_top_k_before_receipt_minting(self):
        regular=[dict(chunk_id='r'+str(i),text='普通内容',doc_id='d',doc_title='设备手册') for i in range(5)]
        anchors=[dict(chunk_id='a'+str(i),text='核准章节',doc_id='d'+str(i),doc_title='设备手册',
                    named_document_topic_anchor=True,section_path=['维护周期']) for i in range(2)]
        minted=[]
        with patch('app.services.document_retrieval_gateway.search',return_value=_gateway_bundle(regular+anchors)) as search:
            executor=build_search_skill_kb_payload_executor(None,skill_id='s',bound_doc_ids=['d'],linearrag_trace=[],
                actor_user_id='u',query_title_context=True,receipt_minter=lambda hit:minted.append(hit['chunk_id']) or 'ref')
            result=executor(dict(query='设备手册维护周期',top_k=3,_runtime_general_run_id='r'))
        self.assertEqual(minted,['a0','a1','r0'])
        self.assertEqual([r['source_chunk_id'] for r in result['results']],minted)
        self.assertTrue(search.call_args.kwargs['query_title_context'])
        self.assertEqual(search.call_args.kwargs['candidate_budget'],3)

    def test_real_section_owner_uses_host_doc_id_and_reports_missing_section(self):
        from app.services.tool_runtime import read_skill_kb_section_tool as reader
        from app.services.document_retrieval_gateway import DocumentRetrievalGatewayError
        exact=CanonicalDocumentScope('d','parse','projection')
        other=CanonicalDocumentScope('e','parse-e','projection-e')
        scope=SimpleNamespace(canonical_scopes=(exact,other))
        unit=dict(kb_chunk_id='c',page_no=3,section_path_json=['维护周期'],source_unit_id='u',
                  source_ref_json={},ir_order=1)
        dispatch=SimpleNamespace(version_meta=dict(skill_id='s'),evidence_ledger=None,kb_search_audit=[],kb_read_progress={})
        run=SimpleNamespace(run_id='r',user_id='u',is_admin=False,kb_scope={})
        with patch('app.services.document_section_organize.bound_item',return_value=None), \
             patch.object(reader,'_resolve_bound_doc_ids',return_value=['d','e']), \
             patch.object(reader,'resolve_retrieval_scope',return_value=scope), \
             patch.object(reader,'ordered_children',return_value=[unit]), \
             patch.object(reader,'fetch_one',return_value=dict(doc_title='同名设备手册')), \
             patch.object(reader,'open_canonical_children',return_value=[dict(chunk_id='c',page_no=3,text='每月维护',section_path_json=['维护周期'])]):
            ordinary=reader.build_read_skill_kb_section_tool(None,receipt_minter=lambda _:None)
            result=ordinary.build_executor(run,dispatch)(dict(document_name='同名设备手册',section_path=['维护周期'])).payload
            self.assertEqual(result['error'],'section_document_ambiguous_or_unavailable')
            host=reader.build_read_skill_kb_section_tool(None,receipt_minter=lambda _:'source',bound_document_id='d')
            result=host.build_executor(run,dispatch)(dict(document_name='同名设备手册',section_path=['维护周期'])).payload
            self.assertTrue(result['ok']);self.assertEqual(result['results'][0]['page_no'],3)
            result=host.build_executor(run,dispatch)(dict(document_name='同名设备手册',section_path=['缺章'])).payload
            self.assertEqual(result['error'],'section_not_found')

    def test_reference_ceiling_does_not_cut_required_object_or_swallow_authority_error(self):
        from app.services.check_items_contract import ItemIdentityError
        from app.services.material_blocks.run_budget import estimate_tokens
        self.setup_packet()
        original=deepcopy(self.resource['input']['originals'])
        size=estimate_tokens(self.budget.payload(packets.messages(self.resource),[packets.submission_tool(self.resource)],{}))
        self.budget.max_input=size+900
        self.prepare()
        self.assertEqual(self.resource['input']['originals'],original)
        self.assertIn('packet_reference_input_cap',self.resource['input']['gaps'])
        self.search.assert_not_called()
        self.budget.max_input=60000
        def fail():raise ItemIdentityError('packet_version_content_drift')
        with self.assertRaises(ItemIdentityError):
            retrieval.prepare_references(None,self.acc,self.frozen,self.resource,self.budget,{},fail,
                version_meta=dict(skill_id='s'))

    def test_packet_anchor_read_keeps_matched_unit_instead_of_chapter_heading(self):
        from app.services.tool_runtime import read_skill_kb_section_tool as reader
        exact=CanonicalDocumentScope('d','parse','projection')
        scope=SimpleNamespace(canonical_scopes=(exact,))
        units=[dict(kb_chunk_id=c,page_no=4,section_path_json=['适应症'],source_unit_id=c,
                    source_ref_json={'block_id':'shared-block'},ir_order=i) for i,c in enumerate(('heading','anchor','tail'))]
        def fetch(conn, query, args):
            return dict(chunk_id=args[0],source_unit_id=args[0],source_ref_json={'block_id':'shared-block'},page_no=4,doc_id='d') if 'FROM retrieval_chunks' in query else dict(doc_title='核准说明书')
        def open_units(conn, **kwargs):
            return [dict(chunk_id=c,page_no=4,text={'heading':'章节标题','anchor':'核准锚点条款','tail':'剩余条款'}[c],section_path_json=['适应症']) for c in kwargs['chunk_ids']]
        dispatch=SimpleNamespace(version_meta=dict(skill_id='s'),evidence_ledger=None,kb_search_audit=[],kb_read_progress={})
        run=SimpleNamespace(run_id='r',user_id='u',is_admin=False,kb_scope={})
        with patch('app.services.document_section_organize.bound_item',return_value=None), \
             patch.object(reader,'_resolve_bound_doc_ids',return_value=['d']), \
             patch.object(reader,'resolve_retrieval_scope',return_value=scope), \
             patch.object(reader,'ordered_children',return_value=units), \
             patch.object(reader,'fetch_one',side_effect=fetch), \
             patch.object(reader,'open_canonical_children',side_effect=open_units):
            host=reader.build_read_skill_kb_section_tool(None,receipt_minter=lambda _:'source',bound_document_id='d',max_units=1)
            result=host.build_executor(run,dispatch)(dict(source_chunk_id='anchor')).payload
            self.assertEqual([r['source_chunk_id'] for r in result['results']],['anchor'])
            self.assertFalse(result['complete'])
            self.assertEqual(result['reading_progress']['scope'],'document_tail')
            result=host.build_executor(run,dispatch)(dict(source_chunk_id='ambiguous-alias')).payload
            self.assertEqual(result['error'],'section_anchor_ambiguous')
            # Explicit whole-section and ordinary model readers retain the old start.
            result=host.build_executor(run,dispatch)(dict(source_chunk_id='anchor',section_path=['适应症'])).payload
            self.assertEqual(result['results'][0]['source_chunk_id'],'heading')
            ordinary=reader.build_read_skill_kb_section_tool(None,receipt_minter=lambda _:'source')
            result=ordinary.build_executor(run,dispatch)(dict(source_chunk_id='anchor')).payload
            self.assertEqual([r['source_chunk_id'] for r in result['results']],['heading','anchor','tail'])
