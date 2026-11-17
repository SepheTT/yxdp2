"""Joined native PDF context keeps physical document and receipt boundaries."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
from types import SimpleNamespace
import unittest

from app.services.check_items_contract import ItemIdentityError
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.patient_record_line_groups import TextWindow, group_native_lines, joined_fragment
from app.services.per_check_packet_record_context import RecordContext


def fixture(*, joined=True, cross_document=False, trusted_change=None, payload_change=None):
    texts = ['合成原文前半', '合成原文后半'] if joined else ['合成完整原文']
    units = [dict(unit_id=f'1:blocks:{i}', unit_type='paragraph', full_text=text,
        source=dict(method='text_layer', collection='blocks'),
        coordinates=dict(bbox=[0,i*10,100,i*10+10]), quality={'page_grade':'native'},
        usage_restrictions=[]) for i,text in enumerate(texts)]
    windows = [TextWindow(1,u,u['full_text'],'full_text',0,len(u['full_text']),'doc',i,
        page_bounds=(0,100)) for i,u in enumerate(units)]
    groups = group_native_lines(windows, max_chars=12000)
    assert len(groups) == 1
    unit, text, representation, start, end, physical = joined_fragment(groups[0])
    doc = dict(document_id='doc', document_type='Synthetic note', start_page=1,
        end_page=1, unit_ids=[u['unit_id'] for u in units])
    docs = [doc]
    if cross_document:
        doc['unit_ids'] = [units[0]['unit_id']]
        docs.append(dict(document_id='other-doc',document_type='Other note',start_page=1,
            end_page=1,unit_ids=[units[1]['unit_id']]))
    context = dict(general_run_id='r',encounter_id='e',version_id='v',parse_run_id='p',user_id='owner',
        document_id='upload',source_kind='pdf',
        directory=dict(document_structure=dict(status='complete'),items=docs))
    # This is the same source shape that BoundRecordReader constructs around
    # joined_fragment, without its database-backed evidence registration.
    source = dict(source_ref='record-ref',qa_run_id='qa',tool_call_id='call',
        general_run_id='r',encounter_id='e',version_id='v',parse_run_id='p',
        upload_document_id='upload',record_document_id='doc',page_no=1,
        unit_id=unit['unit_id'],representation=representation,start=start,end=end,
        content_hash=hashlib.sha256(text[start:end].encode()).hexdigest(),
        citation_eligible=True,quality={'page_grade':'native'},returned_to='owner',
        returned=True,excerpt=text[start:end],**physical)
    item = dict(text=text[start:end],source=source,coordinates=unit.get('coordinates'),
        table_header='',table_rows=[],structure_defect=None,usage_restrictions=[])
    if trusted_change:
        trusted_change(item)
    registry = HostReceiptRegistry(request_id='r',scope=SCOPE_SKILL_KB,run_id='r')
    registry.windowed_delivery = True
    # BoundRecordReader retains these host-only fields in its registry source;
    # the model-facing source does not contain them or the complete excerpt.
    registry.prepare_window(source['source_ref'],start=source['start'],end=source['end'],
        text=item['text'],source=dict(deepcopy(source),source_kind='record',source_role='object',
            coordinates=item['coordinates'],table_rows=item['table_rows']))
    source.pop('excerpt')
    served = deepcopy(item)
    if payload_change:
        payload_change(served)
    calls = []
    def dispatch(name,args):
        calls.append((name,deepcopy(args)))
        return SimpleNamespace(payload=dict(ok=True,complete=True,continuation=None,items=[deepcopy(served)]))
    def returned(name,payload,args):
        registry.return_window(source['source_ref'])
    owner = RecordContext(SimpleNamespace(context=context,registry=registry,
        dispatch=dispatch,returned=returned,source_rows=True))
    return owner,doc,units,item,calls


def selector():
    return dict(field_key='context',scope='context',record_source=dict(mode='all_hits',
        document_types=['Synthetic note'],keywords=['合成']))


class PdfContextTests(unittest.TestCase):
    def test_real_joined_fragment_reads_same_document_and_counts_two_physical_units(self):
        owner,doc,units,item,calls = fixture()
        self.assertTrue(item['source']['unit_id'].startswith('record-fragment:'))
        self.assertNotIn(item['source']['unit_id'],doc['unit_ids'])
        self.assertEqual([s['unit_id'] for s in item['source']['physical_spans']],doc['unit_ids'])
        result = owner.prepare(selector(),lambda:None,full_scope=True)
        self.assertIsNone(result['gap'])
        self.assertEqual(result['coverage'],dict(candidate_documents=1,read_documents=1,
            expected_units=2,read_units=2,matched_originals=1,complete=True))
        self.assertEqual(result['originals'][0]['text'],''.join(u['full_text'] for u in units))
        self.assertEqual(result['originals'][0]['source'],item['source'])
        self.assertEqual(len(calls),1)
        self.assertFalse(owner.host.registry.delivery_windows['record-ref']['actually_sent'])

    def test_joined_fragment_cannot_cross_authoritative_document_units(self):
        owner,doc,_,_,_ = fixture(cross_document=True)
        with self.assertRaises(ItemIdentityError):
            owner.document(doc,lambda:None)

    def test_wrong_record_document_id_is_rejected_even_in_original_receipt(self):
        owner,doc,_,_,_ = fixture(trusted_change=lambda i:i['source'].update(record_document_id='other-doc'))
        with self.assertRaises(ItemIdentityError):
            owner.document(doc,lambda:None)

    def test_wrong_version_is_rejected_even_in_original_receipt(self):
        owner,doc,_,_,_ = fixture(trusted_change=lambda i:i['source'].update(version_id='foreign-version'))
        with self.assertRaises(ItemIdentityError):
            owner.document(doc,lambda:None)

    def test_omitting_payload_version_cannot_hide_a_foreign_receipt(self):
        owner,doc,_,_,_ = fixture(
            trusted_change=lambda i:i['source'].update(version_id='foreign-version'),
            payload_change=lambda i:i['source'].pop('version_id'))
        with self.assertRaises(ItemIdentityError):
            owner.document(doc,lambda:None)

    def test_physical_chunk_intervals_must_cover_fragment_contiguously(self):
        def break_chunk(item,delta):
            span = item['source']['physical_spans'][1]
            span['chunk_start'] += delta
            span['chunk_end'] += delta
        for delta in (-1,1):
            with self.subTest(delta=delta):
                owner,doc,_,_,_ = fixture(trusted_change=lambda i:break_chunk(i,delta))
                with self.assertRaises(ItemIdentityError):
                    owner.document(doc,lambda:None)

    def test_payload_physical_metadata_must_match_original_registry_receipt(self):
        def forge(item):
            # Both units belong to the same document and all interval lengths
            # remain valid; only the original registry can detect this swap.
            spans = item['source']['physical_spans']
            spans[0]['unit_id'],spans[1]['unit_id'] = spans[1]['unit_id'],spans[0]['unit_id']
        owner,doc,_,_,_ = fixture(payload_change=forge)
        with self.assertRaises(ItemIdentityError):
            owner.document(doc,lambda:None)

    def test_ordinary_unit_keeps_existing_read_and_single_unit_coverage(self):
        owner,doc,units,item,_ = fixture(joined=False)
        self.assertEqual(item['source']['unit_id'],units[0]['unit_id'])
        self.assertNotIn('physical_spans',item['source'])
        result = owner.prepare(selector(),lambda:None,full_scope=True)
        self.assertIsNone(result['gap'])
        self.assertEqual(result['coverage']['expected_units'],1)
        self.assertEqual(result['coverage']['read_units'],1)
        self.assertTrue(result['coverage']['complete'])
        self.assertEqual(result['originals'][0]['source'],item['source'])


if __name__ == '__main__':
    unittest.main()
