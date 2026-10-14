"""Current HIS mappings reuse bounded dispatch and leased generations; PDF stays put."""
from tests.support import test_env  # noqa: F401
import asyncio
import json
import uuid
from unittest.mock import AsyncMock, patch
from tests.unit import test_his_snapshot_facts_pg as legacy
from tests.unit.test_his_structured_facts import row
from tests.support.his_facts import detail, CATALOG
from app.services import patient_record_facts_storage as store, patient_record_facts as facts
from app.services import patient_record_job_process as jobs
from app.services.patient_record_his_mapping import MAPPING_VERSION
from app.services.patient_record_medication_service import medication_list_for_scope


class MappingUpgradePGTests(legacy.HisFactsPGTests):
    from tests.unit.test_patient_record_p2m1_pg import PatientRecordM1PGTests
    host_run=PatientRecordM1PGTests.host_run

    def candidate_ids(self):
        return {r['version_id'] for r in store.pending_versions()}

    def queued(self, v):
        store.prepare_facts(v['version_id'])
        with self.connection() as c:
            return c.execute("SELECT * FROM encounter_fact_generations WHERE version_id=%s AND state_json::jsonb->>'mapping_version'=%s",(v['version_id'],MAPPING_VERSION)).fetchone()

    def pinned(self, v, g):
        with self.connection() as c:
            c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            c.execute('SET LOCAL default_transaction_read_only=on')
            return medication_list_for_scope(c,self.scope(v,g),CATALOG,computed_at='fixed')

    def test_v1_upgrades_to_current_mapping_zero_calls_and_frozen_read_is_identical(self):
        _,v,gid=self.create(detail('m'),row('CASE_COVER','BASIC_INFO','主要诊断：合成诊断 D12.3\n药物过敏：无\n手术及操作名称\n2026-01-02 合成手术 2级 择期 合成人员 I/甲 全麻 合成人员',id='c') | {'visit_date':'2026-01-01'})
        old=self.drain(gid);before=self.pinned(v,old)
        from app.services import patient_record_run_context as contexts, patient_record_chat as chat
        from types import SimpleNamespace
        run_id=self.host_run(self.owner)
        with self.connection() as c:
            contexts.bind_run(c,run_id,v['encounter_id'],v['version_id'])
            frozen_context,_,_=contexts.new_qa_context(c,run_id)
            session=str(uuid.uuid4());actor=contexts.load_user(c,self.owner)
            c.execute("INSERT INTO chat_sessions(session_id,user_id,title,session_type,created_at,updated_at) VALUES(%s,%s,'fixture','patient_record','fixture','fixture')",(session,self.owner))
            chat.bind(c,session,actor,SimpleNamespace(encounter_id=v['encounter_id'],version_id=v['version_id'],revision=0))
            frozen_chat,_,_=chat.start_context(c,session,actor,1)
        with self.connection() as c:
            run=store.parsing.bound_run(c,v)
            old_items=store.list_facts(c,v,run,generation_id=gid)
        self.assertIn(v['version_id'],self.candidate_ids())
        with patch.object(store,'manifest',side_effect=AssertionError('preparation loaded snapshot')):
            queued=self.queued(v)
        self.assertEqual(queued['status'],'pending')
        self.assertEqual(queued['snapshot_json'],'{}')
        self.assertNotIn(v['version_id'],self.candidate_ids())
        self.assertEqual(self.queued(v)['generation_id'],queued['generation_id'])
        store.process_step(queued['generation_id'])
        with self.connection() as c:
            new=c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(queued['generation_id'],)).fetchone()
            live=c.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()
            self.assertEqual(new['status'],'published')
            self.assertEqual(json.loads(new['snapshot_json'])['mapping_version'],MAPPING_VERSION)
            self.assertEqual(json.loads(new['coverage_json'])['model_calls'],0)
            self.assertEqual(live['current_fact_generation_id'],new['generation_id'])
            self.assertEqual(live['source_metadata_json'],v['source_metadata_json'])
            self.assertEqual(live['revision'],v['revision'])
            retained=c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            self.assertEqual(retained['status'],'superseded')
            for key in ('snapshot_json','input_hash','coverage_json','failures_json'):
                self.assertEqual(retained[key],old[key])
            self.assertEqual(store.list_facts(c,live,run,generation_id=gid),old_items)
            # Old v1 manifest verification must use its pinned mapping, even
            # when the version never recorded an explicit old mapping marker.
            meta=dict(live['source_metadata_json']);meta.pop('fact_mapping_version',None)
            _,digest,_=store.manifest(c,{**live,'source_metadata_json':meta},pinned=json.loads(old['snapshot_json']))
            self.assertEqual(digest,old['input_hash'])
            counts={r['dimension']:r['n'] for r in c.execute('SELECT dimension,count(*) n FROM encounter_facts WHERE generation_id=%s GROUP BY dimension',(new['generation_id'],))}
            self.assertEqual(counts['diagnosis'],1);self.assertEqual(counts['procedure'],1)
            self.assertEqual(c.execute('SELECT count(*) n FROM encounter_fact_work_items WHERE generation_id=%s',(new['generation_id'],)).fetchone()['n'],0)
        self.assertEqual(self.pinned(v,old),before)
        with self.connection() as c:
            restored,_,_=contexts.start_run_context(c,run_id,frozen_context['qa_run_id'])
            self.assertEqual(restored,frozen_context)
            self.assertEqual(restored['generation_id'],gid)
            restored_chat,_,_=chat.start_context(c,session,actor,1,frozen_chat['qa_run_id'])
            self.assertEqual(restored_chat,frozen_chat)
            self.assertEqual(restored_chat['generation_id'],gid)
        self.assertNotIn(v['version_id'],self.candidate_ids())

    def test_published_v2_ignores_global_ruleset_changes(self):
        _,v,gid=self.create(detail('m'));self.drain(gid)
        with self.connection() as c:
            c.execute("UPDATE encounter_versions SET source_metadata_json=jsonb_set(source_metadata_json,'{fact_mapping_version}',%s::jsonb) WHERE version_id=%s",(json.dumps(MAPPING_VERSION),v['version_id']))
            live=c.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()
            new=store.schedule(c,live)
        with patch.object(facts,'RULESET','patient_record_facts/unrelated-pdf-change'):
            self.assertNotIn(v['version_id'],self.candidate_ids())
            with patch.object(store,'schedule',side_effect=AssertionError('v2 scheduled twice')):store.prepare_facts(v['version_id'])
        self.assertNotEqual(new,gid)

    def test_pdf_with_existing_ruleset_is_not_selected_for_his_mapping(self):
        _,v,gid=self.create(detail('m'));self.drain(gid)
        with self.connection() as c:
            # This fixture changes only the discriminator; selection must not
            # inspect source content or infer HIS from old generation payloads.
            c.execute("UPDATE encounter_versions SET source_kind='pdf' WHERE version_id=%s",(v['version_id'],))
        self.assertNotIn(v['version_id'],self.candidate_ids())
        with patch.object(store,'schedule',side_effect=AssertionError('PDF rerun')):store.prepare_facts(v['version_id'])

    def test_mapping_failure_retries_three_times_without_recreating_generation(self):
        _,v,gid=self.create(detail('m'));self.drain(gid);queued=self.queued(v)
        with patch.object(store,'manifest',side_effect=RuntimeError('synthetic mapping failure')):
            for attempt in range(1,4):
                store.process_step(queued['generation_id'])
                with self.connection() as c:
                    g=c.execute('SELECT status,attempts FROM encounter_fact_generations WHERE generation_id=%s',(queued['generation_id'],)).fetchone()
                self.assertEqual(g,{'status':'failed' if attempt==3 else 'pending','attempts':attempt})
        self.assertEqual(self.queued(v)['generation_id'],queued['generation_id'])
        self.assertNotIn(queued['generation_id'],{r['generation_id'] for r in store.pending()})
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'],gid)

    def test_mapping_publication_rolls_back_on_error_and_expired_lease(self):
        _,v,gid=self.create(detail('m'));self.drain(gid);queued=self.queued(v)
        from app.services import patient_record_his_facts_publish as publisher
        real=publisher.publish
        def fail(*args):real(*args);raise RuntimeError('synthetic publication failure')
        with patch.object(publisher,'publish',side_effect=fail):store.process_step(queued['generation_id'])
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'],gid)
            self.assertEqual(c.execute('SELECT count(*) n FROM encounter_fact_sources WHERE generation_id=%s',(queued['generation_id'],)).fetchone()['n'],0)
        # Freeze claim at time 0; expire only after deterministic publication.
        with patch.object(store.time,'time',side_effect=[0,0,0,10**12,10**12]):store.process_step(queued['generation_id'])
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'],gid)
            self.assertEqual(c.execute('SELECT snapshot_json FROM encounter_fact_generations WHERE generation_id=%s',(queued['generation_id'],)).fetchone()['snapshot_json'],'{}')

    def test_large_preparation_and_execution_keep_id_only_child_boundary(self):
        _,v,gid=self.create(detail('m'));self.drain(gid)
        async def run():
            with patch.object(jobs,'run_child',new_callable=AsyncMock) as child:
                await store.run_schedule_facts({},v['version_id'])
                child.assert_awaited_once_with(store.prepare_facts,(v['version_id'],),seconds=store.JOB_SECONDS)
                child.reset_mock()
                await store.run_facts({},'large-generation')
                child.assert_awaited_once_with(store.process_step,('large-generation',),seconds=store.JOB_SECONDS)
        asyncio.run(run())


for name in dir(legacy.HisFactsPGTests):
    if name.startswith('test_') and name not in MappingUpgradePGTests.__dict__:setattr(MappingUpgradePGTests,name,None)
