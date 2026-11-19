"""Synthetic-only reversible background, membership and delivery contracts."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests.support.packet_v2 import row, frozen, snapshot, preparation
from app.services import packet_v2_background as bg, packet_v2_input as inputs
from app.services import packet_v2_required_sources as required
from app.services.check_items_contract import digest, ItemIdentityError


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        # These cases exercise the compact forms; production uses them only
        # when the plain page does not fit (see test_plain_page_kept_when_it_fits).
        patcher = patch.object(inputs, 'plain_fits', return_value=False)
        patcher.start(); self.addCleanup(patcher.stop)

    def test_plain_page_kept_when_it_fits(self):
        patch.stopall()
        _,f,s,p=self.fixture()
        request=inputs.request(f,s,p,[('o1','c1')])
        self.assertEqual(request['manifest']['schema_version'],'sent_manifest/v1')
        self.assertIsInstance(json.loads(request['messages'][1]['content'])['background_do_not_answer'],list)
        self.assertEqual(request['manifest'].get('background_encoding'),'original/v1')

    def fixture(self, n=32):
        rows = [row(i) for i in range(1,n+1)]
        f,s,p = frozen(modern=True),snapshot(rows),preparation(rows)
        for i,m in enumerate(p['materials'][:-1]):
            m['object_ids'] = [rows[i]['row_id']]
            m['text'] = '重复的标题\r\n编号：00012\r\n空字段：\r\n值: 01.000\n说明：否定\n续行\n'
            m['source']['end'] = len(m['text'])
        return rows,f,s,p

    def test_exact_text_and_metadata_roundtrip(self):
        texts = ['', '单行原文', '标题\n甲：\n乙: 00001\n丙: null\n丁：None\n',
            '标题\r\n甲:  01.00\r\n乙: \t\n续行\r\n', '甲: 0\n甲: 00\n', '甲:\n乙:\n']
        public = [dict(ref=f'E{i:04d}',kind='background_row',basis_roles=['background'],
            object_ids=['internal-long-id'],text=t) for i,t in enumerate(texts,1)]
        encoded = bg.encode(public)
        self.assertEqual(bg.dumps(encoded).count('"basis_roles"'),1)
        self.assertEqual(encoded['common'],dict(kind='background_row',basis_roles=['background']))
        decoded = [p for p,_ in bg.decode(encoded)]
        self.assertEqual([p['text'] for p in decoded],texts)
        self.assertTrue(all('object_ids' not in p for p in decoded))
        self.assertEqual([p['ref'] for p in decoded],[p['ref'] for p in public])
        self.assertEqual([p for p,_ in bg.decode(bg.encode(public,templates=False))],decoded)

    def test_manifest_proves_shared_parts_and_exact_source_ranges(self):
        rows,f,s,p = self.fixture()
        request = inputs.request(f,s,p,[('o1','c1')])
        manifest = request['manifest']
        self.assertEqual(manifest['schema_version'],'sent_manifest/v2')
        self.assertEqual(inputs.validate_manifest(manifest),request['messages'])
        body = json.loads(request['messages'][1]['content'])
        decoded = dict((v['ref'],v) for v,_ in bg.publics(body))
        for ref,m in manifest['host_map'].items():
            self.assertEqual(decoded[ref]['text'],m['text'])
            self.assertEqual(m['source']['end']-m['source']['start'],len(m['text'])) if m.get('source') else None
        self.assertEqual(body['target_materials'][0]['object_ids'],['o1'])
        self.assertEqual(body['target_materials'][0]['text'],p['materials'][0]['text'])
        self.assertTrue(any(len(e['fragments'])==3 for e in manifest['entries']))
        self.assertNotIn('"o2"',request['messages'][1]['content'])
        self.assertEqual(manifest['host_map']['E0002']['object_ids'],['o2'])

    def test_tampering_shared_title_value_role_range_and_unproved_extra_row_rejected(self):
        _,f,s,p = self.fixture()
        req = inputs.request(f,s,p,[('o1','c1')])
        def resign(m):
            m['manifest_hash'] = digest({k:v for k,v in m.items() if k!='manifest_hash'})
        for mode in ('shared','value','role','range','extra','eligible','version'):
            with self.subTest(mode=mode):
                m = deepcopy(req['manifest']);messages=json.loads(m['serialized_messages']);body=json.loads(messages[1]['content'])
                group=body['background_do_not_answer']['groups'][0]
                if mode=='shared':group['text_parts'][0]+='改变'
                elif mode=='value':group['rows'][0][1]='改变'
                elif mode=='role':body['background_do_not_answer']['common']['basis_roles']=['object_original']
                elif mode=='extra':group['rows'].append(['E9999',*group['rows'][0][1:]])
                elif mode=='range':m['entries'][1]['fragments'][0]['start']+=1
                elif mode=='eligible':m['host_map']['E0002']['source']['citation_eligible']=False
                elif mode=='version':m['schema_version']='sent_manifest/v99'
                messages[1]['content']=bg.dumps(body);m['serialized_messages']=bg.dumps(messages);m['messages_hash']=digest(m['serialized_messages']);resign(m)
                with self.assertRaises((ItemIdentityError,KeyError,TypeError)):inputs.validate_manifest(m)

    def test_original_fallback_and_frozen_counter_selects_final_messages(self):
        _,f,s,p=self.fixture(2)
        request=inputs.request(f,s,p,[('o1','c1')])
        self.assertEqual(request['manifest']['schema_version'],'sent_manifest/v1')
        self.assertIsInstance(json.loads(request['messages'][1]['content'])['background_do_not_answer'],list)
        # A route-specific frozen counter can prefer the original even if bytes
        # are shorter. Distinct wire candidates and the winning receipt use that owner.
        _,f,s,p=self.fixture()
        from app.services.packet_v2_capacity import count_request
        seen=[]
        def counter(frozen_value,messages):
            result=count_request(frozen_value,messages);seen.append(deepcopy(messages))
            if isinstance(json.loads(messages[1]['content'])['background_do_not_answer'],dict):
                result['input_upper_tokens']+=100000
            return result
        with patch('app.services.packet_v2_capacity.count_request',side_effect=counter):
            request=inputs.request(f,s,p,[('o1','c1')])
        # With no varying timestamps, the two template forms emit the same
        # bytes. The counter runs once for the original and each distinct form.
        self.assertEqual(len(seen), 3)
        self.assertEqual(len({digest(messages) for messages in seen}), len(seen))
        self.assertEqual(request['messages'],seen[0])
        self.assertEqual(request['capacity_receipt'],count_request(f,seen[0]))

    def test_old_snapshot_stays_original_new_snapshot_is_versioned(self):
        rows,f,s,p=self.fixture()
        old=frozen()
        a=inputs.request(old,s,p,[('o1','c1')]);b=inputs.request(f,s,p,[('o1','c1')])
        self.assertEqual(a['manifest']['schema_version'],'sent_manifest/v1')
        self.assertNotIn('required_sources',a['manifest'])
        self.assertEqual(b['manifest']['background_encoding'],bg.ENCODING)
        from app.services.packet_v2_contract import bound_content
        self.assertNotIn('background_encoding',bound_content(old))
        self.assertEqual(bound_content(f)['background_encoding'],bg.ENCODING)
        self.assertEqual(inputs.validate_manifest(a['manifest']),a['messages'])

    def test_historical_v1_manifest_retains_selection_order_and_exact_hash(self):
        _,_,s,p=self.fixture(4)
        req=inputs.request(frozen(),s,p,[('o2','c1')],round_index=1)
        manifest=req['manifest']
        self.assertEqual([e['ref'] for e in manifest['entries']],list(manifest['host_map']))
        # Rebuild with the original contiguous-object v1 receipt algorithm.
        body=json.loads(req['messages'][1]['content'])
        decoded={m['ref']:m for m,_ in bg.publics(body)}
        entries=[]
        for ref,material in manifest['host_map'].items():
            text=bg.dumps(decoded[ref]);start=req['messages'][1]['content'].find(text)
            entries.append(dict(ref=ref,message_index=1,start=start,end=start+len(text),
                serialized_hash=digest(text),material_hash=digest(material)))
        rebuilt=dict(schema_version='sent_manifest/v1',messages_hash=digest(bg.dumps(req['messages'])),
            serialized_messages=bg.dumps(req['messages']),entries=entries,host_map=manifest['host_map'],round_index=1,
            target_pairs=[['o2','c1']])
        self.assertEqual(digest(rebuilt),manifest['manifest_hash'])

    def test_page_union_and_repair_preserve_required_members_without_other_targets(self):
        rows,f,s,p=self.fixture(4)
        # Two targets have distinct required backgrounds. A third target is not
        # an implicit background; identical text at another location stays distinct.
        selected=required.select(dict(objects=[dict(object_id=r['row_id'],members=[r]) for r in rows]),{})
        selected['by_object']['o1']['row_ids'].append('o3')
        selected['by_object']['o1']['reasons']['o3']=['dependency']
        selected['by_object']['o2']['row_ids'].append('o3')
        selected['by_object']['o2']['reasons']['o3']=['dependency']
        p['required_sources']=selected
        a=inputs.request(f,s,p,[('o1','c1'),('o2','c1')])
        mapping=a['manifest']['host_map']
        self.assertEqual([m['object_ids'] for m in mapping.values() if m['kind']=='source_row'],[['o1'],['o2'],['o3']])
        b=inputs.request(f,s,p,[('o1','c1')],round_index=1,repairs=[])
        self.assertEqual([m['object_ids'] for m in b['manifest']['host_map'].values() if m['kind']=='source_row'],[['o1'],['o3']])
        # With no background/dependency, only the current target enters.
        p['required_sources']=required.select(dict(objects=[dict(object_id=r['row_id'],members=[r]) for r in rows]),{})
        c=inputs.request(f,s,p,[('o1','c1')])
        self.assertEqual(sum(m['kind']=='source_row' for m in c['manifest']['host_map'].values()),1)

    def test_missing_or_partial_required_span_cannot_claim_delivery(self):
        _,f,s,p=self.fixture(3)
        for mode in ('missing','partial','read_incomplete'):
            with self.subTest(mode=mode):
                copy=deepcopy(p)
                if mode=='missing':copy['materials'].pop(1)
                elif mode=='partial':copy['materials'][1]['source']['end']=1
                else:copy['required_sources']['by_object']['o1']['complete']=False
                with self.assertRaises(ItemIdentityError):inputs.request(f,s,copy,[('o1','c1')])

    def test_background_gap_affects_every_dependent_object_not_only_related_detail(self):
        rows=[row(1),row(2)]
        for r in rows:r['raw_fields']['detail_id']=r['detail_id']
        f=frozen(modern=True);f['fact_preparation']['source_sets'][0]['association_fields']=['detail_id']
        s=snapshot(rows);p=preparation(rows)
        host=SimpleNamespace(item_input=SimpleNamespace(conn=None,source_enumeration=dict(all_rows=rows,complete=True)))
        with patch.object(inputs,'read_source_rows',return_value=(p['materials'][:1],[dict(row_id='o2',code='packet_source_read_failed')])),\
             patch('app.services.per_check_packet_record_context.RecordContext'),\
             patch('app.services.per_check_packet_retrieval.prepare_v2_references',return_value=([],[])):
            actual=inputs.prepare(host,f,s,lambda:None)
        self.assertEqual({(g['object_id'],g['check_id']) for g in actual['pair_input_gaps']},
            {(oid,cid) for oid in ('o1','o2') for cid in ('c1','c2','c3')})
        self.assertEqual(actual['coverage']['originals']['read_source_rows'],['o1'])
        self.assertEqual(actual['required_sources']['by_object']['o1']['missing_source_rows'],['o2'])
        self.assertTrue(actual['scope']['o1']['excluded_check_ids'])
        self.assertEqual(actual['host_pairs'],{})
        plan=inputs.pages(f,s,actual,input_cap=180000)
        self.assertEqual(len(plan['blocked_pairs']),6)
        self.assertEqual(plan['pages'],[])

    def test_reconstructed_background_remains_citable_only_by_delivered_e_number(self):
        from app.services import packet_layered_evidence as evidence
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        _,f,s,p=self.fixture()
        req=inputs.request(f,s,p,[('o1','c1')])
        registry=HostReceiptRegistry(request_id='synthetic-run',scope=SCOPE_SKILL_KB,run_id='synthetic-run')
        for material in req['manifest']['host_map'].values():
            source=material.get('source')
            if source:
                registry.prepare_window(source['source_ref'],start=source['start'],end=source['end'],text=material['text'],source=source)
                registry.return_window(source['source_ref'])
        acc=SimpleNamespace(registry=registry,run_id='synthetic-run',item_snapshot=s,
            item_input=SimpleNamespace(packet_sent_requests=set(),conn=None,context={},delivery=None))
        changed=deepcopy(req['messages']);changed[1]['content']+=' '
        with self.assertRaises(ItemIdentityError):evidence.mark_sent(acc,req,changed)
        self.assertFalse(acc.item_input.packet_sent_requests)
        evidence.mark_sent(acc,req,req['messages'])
        with patch('app.services.check_items_contract.authorize_source',return_value=None):
            basis,rejected,warnings=evidence.evidence(acc,[dict(ref='e-2',role='background',quote=p['materials'][1]['text'])],
                'o1','c1',req)
            self.assertEqual(rejected,[]);self.assertEqual(warnings,[])
            self.assertEqual(basis[0]['wire_ref'],'E0002')
            self.assertEqual(basis[0]['source_ref'],p['materials'][1]['source']['source_ref'])
            for ref,role in [('E9999','background'),('o2','background'),('E0002','object_original')]:
                accepted,rejected,_=evidence.evidence(acc,[dict(ref=ref,role=role,quote='合成')],'o1','c1',req)
                self.assertEqual(accepted,[]);self.assertTrue(rejected)

    def test_calculation_operands_still_point_to_delivered_background(self):
        _,f,s,p=self.fixture()
        receipt=dict(operation='multiply',operation_version='v1',result=2,status='verified',unit=None,time_role='snapshot',
            coverage_complete=True,unknown_reasons=[],operands=[dict(kind='verified_field',value=1,sources=[dict(row_id='o2')])])
        p['materials'].append(dict(kind='calculation',text='host receipt',object_ids=['o1'],check_ids=['c1'],calculation=receipt))
        req=inputs.request(f,s,p,[('o1','c1')])
        body=json.loads(req['messages'][1]['content'])
        public=next(m for m in body['materials'] if m['kind']=='calculation')
        projection=json.loads(public['text'])
        self.assertEqual(projection['operands'][0]['evidence_refs'],['E0002'])
        self.assertNotIn('"o2"',public['text'])
        self.assertIn('E0002',req['manifest']['host_map'])
        inputs.validate_manifest(req['manifest'])

    def test_unread_target_does_not_block_an_independent_target_or_shrink_denominator(self):
        rows=[row(1),row(2)];f=frozen(modern=True);s=snapshot(rows);p=preparation(rows)
        f['fact_preparation'].update(source_sets=[],scope_annotation=None)
        host=SimpleNamespace(item_input=SimpleNamespace(conn=None,source_enumeration=dict(all_rows=rows,complete=True)))
        with patch.object(inputs,'read_source_rows',return_value=(p['materials'][:1],[])),\
             patch('app.services.per_check_packet_record_context.RecordContext'),\
             patch('app.services.per_check_packet_retrieval.prepare_v2_references',return_value=([],[])):
            actual=inputs.prepare(host,f,s,lambda:None)
        plan=inputs.pages(f,s,actual,input_cap=180000)
        self.assertEqual(len(plan['blocked_pairs']),3)
        self.assertEqual(len(plan['pages']),1)
        self.assertEqual(plan['pages'][0]['target_pairs'],[['o1','c1'],['o1','c2'],['o1','c3']])
        self.assertEqual(len(s['object_ids'])*len(s['check_ids']),6)
        self.assertEqual(sum(m['kind']=='source_row' for m in plan['pages'][0]['request']['manifest']['host_map'].values()),1)

    def test_cached_unit_failure_is_assigned_to_all_rows_using_it(self):
        rows=[row(1),row(2)];rows[1]['sources']=deepcopy(rows[0]['sources'])
        host=SimpleNamespace(dispatch=lambda *a:SimpleNamespace(payload=dict(ok=False)),returned=lambda *a:None)
        _,gaps=inputs.read_source_rows(host,rows,lambda:None)
        self.assertEqual({g['row_id'] for g in gaps if g['code']=='packet_source_read_failed'},{'o1','o2'})


if __name__=='__main__':unittest.main()
