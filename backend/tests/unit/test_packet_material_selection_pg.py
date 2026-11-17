"""The shared preparation engine in an isolated PG schema, model stub only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.unit import test_packet_v2_pg as fixture
from tests.support.packet_material_selection import fixture as selection_fixture, response
from tests.support.packet_material_selection import selection_frozen
from app.services import packet_narrative_runtime as runtime, packet_material_selection as selection
from app.services import workflow_v2_iteration_store as store, per_check_packet_service as packets
from app.services.tool_loop_budget import ToolLoopBudget, ACTIVE_TOOL_LOOP_BUDGET


class SelectionRuntimePG(unittest.TestCase):
    setUpClass=classmethod(fixture.PacketV2PG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.PacketV2PG.tearDownClass.__func__)
    connection=fixture.PacketV2PG.connection
    client=fixture.PacketV2PG.client
    upload=fixture.PacketV2PG.upload
    encounter=fixture.PacketV2PG.encounter
    readable=fixture.PacketV2PG.readable
    install_original=fixture.PacketV2PG.install_original
    preview=fixture.PacketV2PG.preview
    create_version=fixture.PacketV2PG.create_version
    seed=fixture.PacketV2PG.seed
    read=fixture.PacketV2PG.read
    freeze=fixture.PacketV2PG.freeze
    confirm=fixture.PacketV2PG.confirm
    set_rows=fixture.PacketV2PG.set_rows
    setUp=fixture.PacketV2PG.setUp
    model=fixture.PacketV2PG.model
    exercise=fixture.PacketV2PG.exercise

    def enable_selection(self):
        f=selection_frozen()
        cfg=self.content['skill_config']
        cfg['packet_runtime']['background_selection']=deepcopy(f['runtime_config']['background_selection'])
        cfg['background_selection']=deepcopy(f['background_selection'])
        # Keep each synthetic original independently protected; sharing is
        # tested explicitly rather than protecting the entire fixture by name.
        cfg['material_plan']['fact_preparation']['source_sets'][0]['association_fields']=['detail_id']
        from tests.support.packet_v2 import ROUTE
        target=SimpleNamespace(**ROUTE,model_capacity=dict(accepted_input_tokens=180000,effective_input_tokens=180000,
            output_tokens=32768,source='synthetic-approved',packet_v2=deepcopy(f['capacity_contract']['approved_policy'])))
        self.enterContext(patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=target))
        self.create_version()

    def test_packet_prepares_once_all_objects_share_selection_and_repair_is_frozen(self):
        self.enable_selection();self.mode='partial';calls=[]
        original=self.model
        def model(messages,tools,**kwargs):
            if kwargs.get('source_context',{}).get('stage') != selection.KIND:
                return original(messages,tools,**kwargs)
            budget=ACTIVE_TOOL_LOOP_BUDGET.get();budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
            body=json.loads(messages[1]['content']);calls.append(body)
            self.assertEqual(len(body['objects']),5)
            decisions=[dict(id=r['id'],decision='need_original' if r['attributes']['amount']==3 else
                'keep' if r['attributes']['amount']==2 else 'exclude',reason='合成用途') for r in body['candidates']]
            return response(dict(candidates=body['candidates']),decisions)
        with patch.object(self,'model',side_effect=model):parent,report,ledger=self.exercise(resume=True)
        self.assertEqual(len(calls),1)
        self.assertEqual(report['completion']['model_pairs'],15)
        self.assertEqual(report['preparation_coverage']['background_selection']['kept_unresolved'],1)
        self.assertEqual(report['preparation_coverage']['background_delivery']['unread_count'],0)
        for item in ledger:
            resource=json.loads(item['frozen_input_json']);req=resource['request']
            expected=set(req['manifest']['required_sources']['rows'])
            actual={rid for m in req['manifest']['host_map'].values() if m['kind']=='source_row' for rid in m['object_ids']}
            self.assertEqual(expected,actual)
            for record in json.loads(item['attempts_json'])[-1].get('packet_responses',[]):
                sent=record['checkpoint']['submission']['output_object']['request']
                self.assertEqual(sent['manifest']['background_selection_hash'],req['manifest']['background_selection_hash'])
        detail=self.http.get('/api/v1/skill-editor/previews/'+parent['run_id'])
        self.assertEqual(detail.status_code,200,detail.text)
        self.assertEqual(detail.json()['output_object']['preparation_coverage'],report['preparation_coverage'])

    def test_selection_cancel_stops_reads_and_preserves_uncompleted_denominator(self):
        self.enable_selection();calls=[]
        def cancel(messages,tools,**kwargs):
            calls.append(kwargs['source_context']['stage'])
            raise InterruptedError('cancelled')
        with patch.object(self,'model',side_effect=cancel):parent,report,ledger=self.exercise()
        self.assertEqual(calls,[selection.KIND])
        self.assertEqual(report['completion']['uncompleted_pairs'],15)
        self.assertEqual(report['completion']['stop_reason'],'cancelled')
        self.assertEqual(ledger,[])
        self.assertFalse(report['preparation_coverage']['originals']['complete'])

    def test_no_background_categories_make_no_selection_call_or_progress_stage(self):
        self.enable_selection()
        cfg=self.content['skill_config']
        cfg['background_selection']['candidate_source_set_refs']=[]
        cfg['material_plan']['fact_preparation']['source_sets']=[]
        cfg['material_plan']['fact_preparation'].pop('scope_annotation',None)
        cfg['packet_runtime'].pop('background_selection')
        self.create_version()
        parent,report,_=self.exercise()
        self.assertEqual(report['completion']['model_pairs'],15)
        self.assertNotIn('selection_ref',report)
        detail=self.http.get('/api/v1/skill-editor/previews/'+parent['run_id']).json()
        self.assertNotIn('background_select',[s['code'] for s in detail['packet_progress']['stages']])

    def parent(self):
        with patch.object(packets,'dispatch_items',return_value=None):
            result=self.preview(self.version_id)
        self.assertEqual(result.status_code,200,result.text)
        return result.headers['X-Run-Id']

    def run_selection(self,run_id,*,model=None,check=lambda:None):
        f,s,sets=selection_fixture(70)
        f.update(run_id=run_id,skill_version_id=self.version_id)
        context=dict(user_id=self.owner,encounter_id=self.eid,version_id=self.vid)
        rows={r['row_id']:r for source_set in sets.values() for r in source_set['members']}
        host=SimpleNamespace(run_id=run_id,item_input=SimpleNamespace(context=context,
            source_enumeration=dict(all_rows=deepcopy(list(rows.values())),complete=True)))
        def stub(messages,tools,**kwargs):
            b=ACTIVE_TOOL_LOOP_BUDGET.get()
            b.reserve_attempt(b.payload(messages,tools,kwargs));b.input_sent(messages)
            body=json.loads(messages[1]['content'])
            self.assertEqual(kwargs['source_context']['stage'],selection.KIND)
            self.assertEqual(kwargs['packet_v2_snapshot']['stage'],selection.KIND)
            self.calls.append(body)
            return response(dict(candidates=body['candidates']))
        with self.connection() as conn:
            return runtime.prepare(conn,host,f,s,dict(source_sets=sets),ToolLoopBudget(SimpleNamespace()),
                model or stub,{},check,kind=selection.KIND)

    def test_kind_is_signed_cache_isolated_and_raw_response_replayed(self):
        self.calls=[]
        first=self.run_selection(self.parent())
        count=len(self.calls);key=first['selection_ref']['preparation_key']
        self.assertGreater(count,1)
        again=self.run_selection(self.parent())
        self.assertEqual(len(self.calls),count)
        self.assertEqual(again['selection_ref']['preparation_key'],key)
        self.assertEqual(again['selection_ref']['new_calls'],0)
        with self.connection() as conn:
            rows=store.narrative_items(conn,key)
        for item in rows:
            resource=json.loads(item['frozen_input_json'])
            self.assertEqual(resource['segment']['preparation_kind'],selection.KIND)
            original=dict(preparation_key=key,plan_hash=resource['plan_hash'],preparation_kind=selection.KIND,
                segment_id=resource['segment']['segment_id'],attempt=item['attempt'])
            checkpoint=json.loads(item['attempts_json'])[-1]['narrative_response']
            replay=runtime.replay_checkpoint(resource['segment'],checkpoint,original,version_id=self.version_id)
            self.assertEqual(replay['preparation_kind'],selection.KIND)
            del original['preparation_kind']
            with self.assertRaisesRegex(ValueError,'seal_invalid'):
                runtime.replay_checkpoint(resource['segment'],checkpoint,original,version_id=self.version_id)

    def test_sent_unknown_is_never_resent_but_all_candidates_are_retained(self):
        self.calls=[]
        def unknown(messages,tools,**kwargs):
            ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(messages)
            self.calls.append(1)
            raise TimeoutError('synthetic sent unknown')
        first=self.run_selection(self.parent(),model=unknown)
        count=len(self.calls)
        again=self.run_selection(self.parent())
        self.assertEqual(len(self.calls),count)
        self.assertFalse(again['selection_result']['complete'])
        self.assertEqual(again['selection_result']['excluded_row_ids'],[])
        self.assertEqual(again['selection_result']['kept_unresolved'],70)
        with self.connection() as conn:rows=store.narrative_items(conn,first['selection_ref']['preparation_key'])
        self.assertTrue(all(r['attempt']==1 for r in rows))

    def test_cancel_before_send_recovers_only_unattempted_segments(self):
        self.calls=[];fired=[]
        def cancel(messages,tools,**kwargs):
            fired.append(1)
            raise InterruptedError('cancelled')
        first=self.run_selection(self.parent(),model=cancel)
        self.assertEqual(first['selection_ref']['stop_reason'],'cancelled')
        self.assertFalse(first['selection_result']['complete'])
        again=self.run_selection(self.parent())
        self.assertTrue(again['selection_result']['complete'])
        self.assertEqual(len(fired),1)
        self.assertGreater(len(self.calls),1)
        with self.connection() as conn:rows=store.narrative_items(conn,again['selection_ref']['preparation_key'])
        self.assertEqual(rows[0]['attempt'],2)

    def test_frozen_plan_drift_is_rejected(self):
        self.calls=[];first=self.run_selection(self.parent());count=len(self.calls)
        with self.connection() as conn:
            conn.execute("UPDATE record_narrative_preparations SET plan_json='{}' WHERE preparation_key=%s",
                (first['selection_ref']['preparation_key'],))
        with self.assertRaisesRegex(ValueError,'plan_identity_conflict'):self.run_selection(self.parent())
        self.assertEqual(len(self.calls),count)
