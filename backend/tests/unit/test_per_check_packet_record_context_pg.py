"""Synthetic PG packet/receipt/seal and recovery with shared record context."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest.mock import patch
from app.services.per_check_packet_record_context import RecordContext
from app.services.tool_runtime.bound_record_reader import BoundRecordReader
from app.services import workflow_v2_iteration_store as store
from tests.unit import test_per_check_packet_pg as fixtures


class RecordContextPG(unittest.TestCase):
    setUpClass = classmethod(fixtures.PacketPG.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.PacketPG.tearDownClass.__func__)
    connection = fixtures.PacketPG.connection
    client = fixtures.PacketPG.client
    upload = fixtures.PacketPG.upload
    encounter = fixtures.PacketPG.encounter
    readable = fixtures.PacketPG.readable
    install_original = fixtures.PacketPG.install_original
    preview = fixtures.PacketPG.preview
    create_version = fixtures.PacketPG.create_version
    exercise = fixtures.PacketPG.exercise
    model = fixtures.PacketPG.model

    def setUp(self):
        fixtures.PacketPG.setUp(self)
        for c in self.content['output_schema']['result_contract']['checks']:
            c['input_scope']['fields']=[dict(field_key='shared_context',scope='context',
                record_source=dict(document_types=['Synthetic'],keywords=['合成病历原文']))]
        self.create_version()

    def test_shared_context_real_receipt_sent_sealed_and_restore_without_read_or_model(self):
        # Only the synthetic directory fixture is injected. Dispatch, bound
        # original reading, receipt registration, delivery and reauthorization
        # remain their real production owners.
        doc=dict(document_id='synthetic-document',document_type='Synthetic',unit_ids=['1:blocks:0'],start_page=1,end_page=1)
        reads=[]
        document=RecordContext.document
        def observed(owner,*args):
            reads.append(args[0]['document_id']);return document(owner,*args)
        with patch.object(BoundRecordReader,'sections',return_value=[doc]),patch.object(RecordContext,'document',observed):
            rid,report,parent=self.exercise(resume=True)
        self.assertEqual(reads,['synthetic-document'])
        self.assertEqual(len(self.calls),12)
        with self.connection() as conn:
            packets=store.packet_items(conn,rid)
        self.assertEqual(len(packets),12)
        self.assertEqual(sum(json.loads(p['frozen_input_json'])['input']['record_context'][0]['logical_preparations'] for p in packets),1)
        self.assertTrue(all(json.loads(p['result_json'])['delivery']['windows'] for p in packets))
        for p in packets:
            frozen=json.loads(p['frozen_input_json'])
            context=frozen['input']['record_context'][0]
            self.assertIsNone(context['gap'])
            delivery=json.loads(p['result_json'])['delivery']['windows']
            self.assertTrue(all(w['actually_sent'] for w in delivery if w['source_ref'] in context['source_refs']))
