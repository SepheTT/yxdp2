"""Synthetic context originals; no clinical thresholds or private records."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

from app.services import per_check_packet_contract as contract
from app.services.check_items_contract import resolve_item_basis, digest
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.per_check_packet_input import staged_registry


def selector(**source):
    return dict(field_key='context_field', scope='context', record_source={
        'document_types':['Synthetic note'], 'keywords':['Target'], **source})


class RecordContextTests(unittest.TestCase):
    def owner(self, docs=None, text='Target: synthetic value', max_input=5000):
        self.registry = HostReceiptRegistry(request_id='r', scope=SCOPE_SKILL_KB, run_id='r')
        self.registry.windowed_delivery = True
        self.calls = []
        self.docs = docs if docs is not None else [dict(document_id='d', document_type='Synthetic note', unit_ids=['u'])]
        self.text = text
        def dispatch(name, args):
            self.calls.append(deepcopy(args))
            src = dict(source_ref='ref', source_kind='record', source_role='object',
                general_run_id='r', encounter_id='e', version_id='v', parse_run_id='p',
                page_no=4, unit_id='u', record_document_id='d', start=0, end=len(self.text), citation_eligible=True)
            self.registry.prepare_window('ref', start=0, end=len(self.text), text=self.text, source=src)
            return SimpleNamespace(payload=dict(ok=True, complete=True, continuation=None,
                items=[dict(text=self.text, source=src)]))
        host=SimpleNamespace(context=dict(directory=dict(document_structure=dict(status='complete'),items=self.docs)),
            registry=self.registry,dispatch=dispatch,returned=lambda n,p,a:self.registry.return_window('ref'))
        budget=ToolLoopBudget(SimpleNamespace());budget.max_input=max_input
        from app.services.per_check_packet_record_context import RecordContext
        return RecordContext(host),budget

    def test_declaration_strict_context_only(self):
        valid=selector()
        self.assertEqual(contract.FieldSelector.model_validate(valid).model_dump(),valid)
        for bad in [dict(valid,scope='object'),dict(valid,field_key=' '),
                    selector(keywords=[]),selector(document_types=[' ']),selector(keywords=['Target','Target']),
                    selector(unknown='x'),selector(association_keywords=['Event']),
                    selector(association_document_types=['Synthetic note'],association_keywords=[])]:
            with self.subTest(),self.assertRaises(ValueError):contract.FieldSelector.model_validate(bad)
        from tests.unit.test_per_check_packet_contract import version
        v=version();check=v['output_schema']['result_contract']['checks'][0]
        check['input_scope']['fields']=[valid]
        with self.assertRaisesRegex(ValueError,'packet_record_context_requires_record_adapter'):
            contract.validate_packet_declaration(v)
        v['output_schema']['result_contract'].update(object_collection='medication_entries',kind='patient_record_report')
        v['skill_config'].pop('table_review_contract')
        v['skill_config']['record_reading_contract']='bound_document_items_per_object_v1'
        check['assessed_basis_roles']=['object_original','reference_original']
        check.pop('no_concern_basis_roles',None)
        # A source-bound context must not become a guide query field.
        check['focus_fields']=[valid]
        with self.assertRaisesRegex(ValueError,'packet_record_context_input_scope_required'):
            contract.validate_packet_declaration(v)

    def test_read_once_across_checks_and_objects(self):
        owner,budget=self.owner()
        first=owner.prepare(selector(),lambda:None)
        for _ in range(4):self.assertEqual(owner.prepare(selector(),lambda:None),first)
        other=selector();other['field_key']='second'
        owner.prepare(other,lambda:None)
        self.assertEqual(len(self.calls),1)
        self.assertTrue(first['originals'])
        self.assertFalse(any(w['actually_sent'] for w in self.registry.delivery_windows.values()))
        resource=self.resource()
        resource['check']['input_scope']['fields']=[selector(),other]
        owner.append(resource,budget,{},lambda:None)
        rows=[r for r in resource['input']['originals'] if r.get('context_field')]
        self.assertEqual(len(rows),1)
        self.assertEqual([m['delivered_chars'] for m in resource['input']['record_context']],[len(self.text)]*2)
        self.assertEqual(len(self.calls),1)

    def test_missing_and_document_ambiguity_and_multi_association(self):
        for docs,sel,code in [([],selector(),'packet_context_document_missing'),
            ([dict(document_id=str(n),document_type='Synthetic note',unit_ids=['u']) for n in range(2)],selector(),'packet_context_document_ambiguous'),
            ([dict(document_id='d',document_type='Synthetic note',unit_ids=['u']),
              *[dict(document_id=str(n),document_type='Associated note',unit_ids=[]) for n in range(2)]],
             selector(association_document_types=['Associated note']),'packet_context_association_ambiguous')]:
            owner,_=self.owner(docs)
            if code == 'packet_context_document_ambiguous':
                owner.document=lambda doc,authority: ([dict(text='Target: value',
                    source=dict(source_ref=doc['document_id'],start=0,end=13))],None)
            value=owner.prepare(sel,lambda:None)
            self.assertEqual(value['gap'],code);self.assertEqual(value['originals'],[]);self.assertEqual(self.calls,[])
        owner,_=self.owner(text='Unrelated synthetic data')
        self.assertEqual(owner.prepare(selector(),lambda:None)['gap'],'packet_context_field_missing')

    def test_repeated_event_anchor_in_single_document_is_not_correspondence(self):
        sel=selector(association_document_types=['Synthetic note'],association_keywords=['Event:'])
        for text,code in [('Event: A Target: one Event: B Target: two','packet_context_association_ambiguous'),
                          ('Target: unrelated','packet_context_association_missing'),
                          ('Event: A Target: one',None)]:
            owner,_=self.owner(text=text)
            result=owner.prepare(sel,lambda:None)
            self.assertEqual(result['gap'],code)
            self.assertEqual(bool(result['originals']),code is None)
            self.assertEqual(len(self.calls),1)

    def resource(self):
        from tests.unit.test_per_check_packet_shape_object_basis import ShapeAndObjectBasis
        r=ShapeAndObjectBasis().resource()
        r['check']['input_scope']['fields']=[selector()]
        r['input']['windows']=staged_registry('r',[]).export_delivery_windows()
        return r

    def test_capacity_and_actual_sent_and_unseen_quote_rejection(self):
        tail='TailIdentifier: original withheld segment.'
        owner,budget=self.owner(text='Target: '+('synthetic '*4000)+tail,max_input=10000)
        r=self.resource()
        owner.append(r,budget,{},lambda:None)
        meta=r['input']['record_context'][0]
        self.assertEqual(meta['gap'],'packet_context_input_cap')
        rows=[x for x in r['input']['originals'] if x.get('context_field')]
        self.assertTrue(rows);self.assertLess(len(rows[0]['text']),len(self.text))
        registry=staged_registry('r',r['input']['windows']['windows'])
        delivery=DocumentDelivery(registry,None,[])
        from app.services.per_check_packet_service import messages
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            basis=[dict(source_ref='ref',quote='Target:')]
            got,bad=resolve_item_basis(basis,registry=registry,run_id='r',context={},conn=None,delivery=delivery)
            self.assertFalse(got);self.assertTrue(bad)
            delivery.input_sent(messages(r))
            got,bad=resolve_item_basis(basis,registry=registry,run_id='r',context={},conn=None,delivery=delivery)
            self.assertTrue(got);self.assertFalse(bad)
            got,bad=resolve_item_basis([dict(source_ref='ref',quote=tail)],
                registry=registry,run_id='r',context={},conn=None,delivery=delivery)
            self.assertFalse(got);self.assertTrue(bad)
            self.assertEqual(bad[0]['code'],'quote_not_actually_sent')

    def test_owner_identity_and_quality_fail_closed(self):
        owner,_=self.owner()
        owner.host.context['directory']['document_structure']['status']='partial'
        self.assertEqual(owner.prepare(selector(),lambda:None)['gap'],'packet_context_directory_incomplete')
        owner,_=self.owner()
        original=owner.host.dispatch
        def untrusted(*args):
            response=original(*args);response.payload['items'][0]['source']['citation_eligible']=False
            return response
        owner.host.dispatch=untrusted
        self.assertEqual(owner.prepare(selector(),lambda:None)['gap'],'packet_context_original_unreliable')

    def test_wrong_document_and_cross_patient_identity_are_fatal(self):
        from app.services.check_items_contract import ItemIdentityError
        for key,value in [('record_document_id','foreign'),('unit_id','foreign'),('encounter_id','foreign')]:
            owner,_=self.owner();owner.host.context['encounter_id']='e'
            dispatch=owner.host.dispatch
            def foreign(*args):
                response=dispatch(*args);response.payload['items'][0]['source'][key]=value
                return response
            owner.host.dispatch=foreign
            with self.subTest(key=key),self.assertRaises(ItemIdentityError):owner.prepare(selector(),lambda:None)

    def test_owner_eligible_ocr_text_is_not_rejected_by_a_new_recognition_policy(self):
        owner,_=self.owner();dispatch=owner.host.dispatch
        def ocr(*args):
            response=dispatch(*args)
            response.payload['items'][0]['source']['recognition']='ocr'
            return response
        owner.host.dispatch=ocr
        result=owner.prepare(selector(),lambda:None)
        self.assertIsNone(result['gap']);self.assertTrue(result['originals'])

    def test_author_priority_and_keyword_missing_use_existing_next_document(self):
        docs=[dict(document_id='first',document_type='First',unit_ids=['a']),
              dict(document_id='second',document_type='Second',unit_ids=['b'])]
        owner,_=self.owner(docs)
        def document(doc,authority):
            return [dict(text='Target: value' if doc['document_id']=='second' else 'Unrelated',
                source=dict(source_ref=doc['document_id'],start=0,end=13))],None
        owner.document=document
        value=owner.prepare(selector(document_types=['First','Second']),lambda:None)
        self.assertIsNone(value['gap']);self.assertEqual(value['document_type'],'Second')

    def test_same_type_only_one_literal_match_is_not_document_ambiguity(self):
        docs=[dict(document_id=str(n),document_type='Synthetic note',unit_ids=[str(n)]) for n in range(3)]
        owner,_=self.owner(docs)
        seen=[]
        def document(doc,authority):
            seen.append(doc['document_id'])
            return [dict(text='Target: value' if doc['document_id']=='1' else 'Unrelated',
                source=dict(source_ref=doc['document_id'],start=0,end=13))],None
        owner.document=document
        result=owner.prepare(selector(),lambda:None)
        self.assertIsNone(result['gap']);self.assertEqual(result['originals'][0]['source']['source_ref'],'1')
        self.assertEqual(seen,['0','1','2'])

    def test_delivery_restore_preserves_only_sent_context_ranges(self):
        owner,budget=self.owner()
        r=self.resource();owner.append(r,budget,{},lambda:None)
        registry=staged_registry('r',r['input']['windows']['windows'])
        delivery=DocumentDelivery(registry,None,[])
        from app.services.per_check_packet_service import messages
        delivery.input_sent(messages(r))
        frozen=registry.export_delivery_windows()
        restored=staged_registry('r',frozen['windows'])
        restored.restore_delivery_windows(frozen)
        self.assertEqual(restored.export_delivery_windows(),frozen)
        self.assertEqual(len(self.calls),1)
