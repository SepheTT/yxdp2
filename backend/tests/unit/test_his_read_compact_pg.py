"""Isolated PG verifies compact receipt activation and all host consumers."""
import json

from tests.support.his_snapshot import SnapshotPGBase
from tests.unit import test_his_snapshot_runtime_pg as runtime_fixtures
from app.services import patient_record_run_context as contexts, patient_record_qa_evidence as evidence
from app.services.tool_runtime.patient_record_tool_catalog import execute_general_tool
from app.services.material_blocks.assembly import Preparation, DeliverySet, assemble
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.run_budget import RunBudget
from app.services.tool_runtime.document_delivery import DocumentDelivery
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.check_items_contract import authorize_source


class HisReadCompactPGTests(SnapshotPGBase):
    read = runtime_fixtures.RuntimePG.read
    freeze = runtime_fixtures.RuntimePG.freeze
    confirm = runtime_fixtures.RuntimePG.confirm

    def test_real_receipts_hydration_authorization_and_document_prefetch(self):
        raw = self.seed(empty=True)
        with self.connection() as c:
            for n in range(90):
                c.execute("INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,visit_date) VALUES(%s,%s,'TEMPORARY_ORDER','TEXT',%s,'2026-01-01')",
                    (str(n), raw, '合成医嘱甲药 1 mg；😀\n'*6))
        v = self.freeze(self.read(raw)); eid = self.confirm(v['version_id']); run = self.source_only_run()
        with self.connection() as c:
            context = contexts.bind_run(c, run, eid, v['version_id'])
        with self.connection() as c:
            doc = context['directory']['items'][0]
            p = execute_general_tool(c,run,'patient_record_read_original',dict(record_document_id=doc['document_id']))
            refs = [i['source']['source_ref'] for i in p['items']]
            receipts = [json.loads(r['payload_json']) for r in c.execute(
                'SELECT payload_json FROM patient_record_returned_sources WHERE source_ref=ANY(%s)',(refs,)).fetchall()]
            self.assertGreater(len(receipts),1)
            self.assertTrue(all(r['returned'] and r['tool_call_id']==p['tool_call_id'] for r in receipts))
            # A staged receipt from another call must not activate through this
            # response, even when its QA run and source_ref are known.
            ctx,_,_ = contexts.receipt_context(c,run,refs[0])
            staged = evidence.register(c,ctx,'other-call',unit_id=receipts[0]['unit_id'],page_no=None,
                representation='full_text',start=0,end=1,text=receipts[0]['excerpt'],quality='snapshot_original',citation_eligible=True)
            evidence.mark_returned(c,ctx,p['tool_call_id'],dict(p,items=[dict(source={'source_ref':staged['source_ref']})]))
            self.assertIsNone(evidence.lookup(c,ctx,staged['source_ref']))
            registry = HostReceiptRegistry(request_id=run,run_id=run,scope=SCOPE_SKILL_KB)
            registry.windowed_delivery = True
            delivery = DocumentDelivery(registry,None,[])
            delivery.returned('patient_record_read_original',p)
            delivery.input_sent([dict(role='tool',content=json.dumps(p))])
            for ref in refs:
                source = registry.delivery_windows[ref]['source']
                # Windows carry no host provenance; authorization resolves the receipt itself.
                self.assertNotIn('locator', source)
                self.assertIsNone(authorize_source(source,ref,registry=registry,run_id=run,context=context,conn=c,delivery=delivery))
            # Any provenance a window does carry must match the receipt.
            from app.services.check_items_contract import ItemIdentityError
            forged = dict(registry.delivery_windows[refs[0]]['source'], locator={'fake':True})
            with self.assertRaises(ItemIdentityError):
                authorize_source(forged,refs[0],registry=registry,run_id=run,context=context,conn=c,delivery=delivery)
            calls = []
            def dispatch(name,args):
                calls.append((name,args))
                return execute_general_tool(c,run,name,args)
            prepared = Preparation(dispatch,RunBudget(),DeliverySet(context))
            prepared.sent_originals = True
            packet = assemble(prepared,BLOCKS['record.original_pages'],dict(document_types=[doc['document_type']],max_packages=20),150000)
            reads = [a for n,a in calls if n=='patient_record_read_original']
            self.assertEqual(reads[0],dict(record_document_id=doc['document_id']))
            self.assertTrue(all(set(a)=={'continuation'} for a in reads[1:]))
            self.assertFalse(any(g['code']=='original_partial' for g in packet['gaps']))
            self.assertEqual(sum(len(i['text']) for i in packet['items']),90*len('合成医嘱甲药 1 mg；😀\n'*6))
