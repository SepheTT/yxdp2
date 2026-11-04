"""Dispatch cost, fair rotation, nonblocking ownership and real child teardown."""
from tests.support import test_env  # noqa: F401
import asyncio
import multiprocessing
import os
import sys
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import AsyncMock, MagicMock, patch
from app.core.database import get_conn
from app.services import patient_record_job_process as boundary
from app.services import patient_record_facts_storage as facts
from app.services import patient_record_sourceqa_jobs as sourceqa
from app.services import patient_record_structure_storage as structure
from app.services import patient_record_processing as processing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'support'))
from record_dispatch_child import blocked_child, fail_child
from tests.unit import test_patient_record_facts_storage as fixture


class DispatchTests(unittest.TestCase):
    def test_facts_database_scan_failure_does_not_skip_other_scans_or_leak_text(self):
        from psycopg.errors import QueryCanceled, LockNotAvailable, UndefinedTable
        from psycopg import OperationalError
        for error in (QueryCanceled,LockNotAvailable,OperationalError,UndefinedTable):
            for failed_index in range(3):
                with self.subTest(error=error.__name__,failed_index=failed_index):
                    outcomes=[None,None,None];outcomes[failed_index]=error('private diagnostic')
                    with patch.object(boundary,'enqueue_scan',new=AsyncMock(side_effect=outcomes)) as scan, \
                         patch.object(facts.logging,'getLogger') as logger:
                        asyncio.run(facts.dispatch({}))
                    self.assertEqual(scan.call_count,3)
                    self.assertEqual([call.args[1] for call in scan.call_args_list],
                                     [facts.pending_versions,facts.pending_narrative_versions,facts.pending])
                    if error is UndefinedTable:logger.assert_not_called()
                    else:
                        logger.return_value.warning.assert_called_once()
                        self.assertNotIn('private diagnostic',str(logger.return_value.warning.call_args))

    def test_scans_never_load_units_snapshots_or_take_locks(self):
        for module, scans in ((facts,[facts.pending_versions,facts.pending_narrative_versions,facts.pending]),
                              (sourceqa,[sourceqa.pending,lambda:sourceqa.pending(full=True)]),
                              (structure,[structure.pending_versions,structure.pending]),
                              (processing,[processing.pending_parse_versions,processing.pending_batches])):
            with self.subTest(module=module.__name__), patch.object(module,'get_conn',return_value=MagicMock()), \
                 patch.object(boundary,'fetch_all',return_value=[]) as read, \
                 patch.object(module,'fetch_one',side_effect=AssertionError('heavy read or lock')), \
                 patch.object(module,'execute',side_effect=AssertionError('dispatch write')):
                for scan in scans: scan()
                for call in read.call_args_list:
                    sql=call.args[1]
                    self.assertNotIn('document_content_units',sql)
                    self.assertNotIn('snapshot_json',sql)
                    self.assertNotIn('FOR UPDATE',sql)
                    self.assertIn('LIMIT %s',sql)
                # No dynamic scheduling/artifact reads can escape these traps.

    def test_stuck_first_page_does_not_starve_later_ids(self):
        ids=[f'v{i:03}' for i in range(27)]
        seen=[]
        def read(conn,sql,params):
            after,limit=params[-2:]
            return [{'version_id':v} for v in ids if v>after][:limit]
        def pending(**kw):
            return boundary.scan(None,'SELECT version_id FROM versions',key='version_id',**kw)
        async def rounds():
            worker_ctx={'redis':AsyncMock()}
            await boundary.initialise_dispatch(worker_ctx)
            # Candidates intentionally never disappear; _job_id may already exist.
            worker_ctx['redis'].enqueue_job.side_effect=lambda fn,vid,**kw:seen.append(vid)
            for _ in range(4):
                await boundary.enqueue_scan({**worker_ctx},pending,cursor='after',key='version_id',function='prepare',
                    queue='test',prefix='prepare:')
        with patch.object(boundary,'fetch_all',side_effect=read): asyncio.run(rounds())
        self.assertEqual(set(seen),set(ids))
        self.assertEqual(seen[:27],ids)
        self.assertEqual(seen[27:37],ids[:10])

    def test_dispatch_only_enqueues_and_rotates_all_four_paths(self):
        for module,dispatch,scans in ((facts,facts.dispatch,['pending_versions','pending_narrative_versions','pending']),
                (sourceqa,sourceqa.dispatch,['pending']),
                (structure,structure.dispatch,['pending_versions','pending']),
                (processing,processing.dispatch_batches,['pending_parse_versions','pending_batches'])):
            with self.subTest(module=module.__name__), patch.object(module,'get_conn',return_value=MagicMock()), \
                 patch.object(boundary,'fetch_all',return_value=[]) as read, \
                 patch.object(boundary,'run_child',side_effect=AssertionError('dispatch spawned heavy work')):
                asyncio.run(dispatch({'redis':AsyncMock()}))
                self.assertEqual(read.call_count,len(scans))

    def test_real_sql_rotation_includes_stuck_rows_beyond_limit(self):
        ids=[f'v{i:03}' for i in range(27)]
        with get_conn() as conn:
            conn.execute('CREATE TEMP TABLE record_dispatch_candidates(version_id text PRIMARY KEY) ON COMMIT DROP')
            for vid in ids: conn.execute('INSERT INTO record_dispatch_candidates VALUES(%s)',(vid,))
            after='';seen=[]
            for _ in range(4):
                rows=boundary.scan(conn,'SELECT version_id FROM record_dispatch_candidates',key='version_id',after=after)
                seen.extend(r['version_id'] for r in rows)
                after=rows[-1]['version_id']
            self.assertEqual(seen[:27],ids)
            self.assertEqual(seen[27:],ids[:10])
            conn.commit()

    def test_duplicate_his_structure_preparation_skips_snapshot_load(self):
        version={'version_id':'v','parse_run_id':'p','source_kind':'mda_medcase'}
        with patch.object(structure,'get_conn',return_value=MagicMock()), \
             patch.object(boundary,'locked_version',return_value=version), \
             patch.object(structure,'current_row',return_value={'state_json':'{"ruleset":"mda-directory/v1"}','status':'complete'}), \
             patch.object(structure,'schedule',side_effect=AssertionError('duplicate HIS snapshot read')):
            structure.prepare_structure('v')



class OwnershipTests(fixture.FactStorageTests):
    def test_schedule_second_connection_skips_locked_version(self):
        v,run,sid=self.create()
        self.drain(sid)
        with self.connection() as holder:
            holder.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE',(v,))
            with patch.object(facts,'schedule',side_effect=AssertionError('busy version was scheduled')), \
                 patch.object(structure,'schedule',side_effect=AssertionError('busy version was scheduled')), \
                 patch.object(sourceqa,'schedule_version',side_effect=AssertionError('busy version was scheduled')):
                started=time.monotonic()
                facts.prepare_facts(v)
                structure.prepare_structure(v)
                sourceqa.prepare_index(v)
                self.assertLess(time.monotonic()-started,1)

    def test_preparation_duplicate_rechecks_without_loading_manifest(self):
        v,run,gid=self.create_facts()
        with patch.object(facts,'manifest',side_effect=AssertionError('duplicate reloaded snapshot')):
            facts.prepare_facts(v)

    def test_more_than_scan_limit_versions_eventually_prepare_and_publish(self):
        versions=[]
        # Real isolated DB, real manifest/build_work/storage and fact publication;
        # only the existing synthetic structure/model responses are replayed.
        with patch.object(facts,'schedule_version',side_effect=RuntimeError('deferred to dispatcher')):
            for _ in range(boundary.SCAN_LIMIT+2):
                v,run,sid=self.create()
                self.assertEqual(self.drain(sid)['status'],'complete')
                versions.append(v)
        after='';handled=set()
        for _ in range(4):
            rows=facts.pending_versions(after=after)
            if not rows: break
            after=rows[-1]['version_id']
            for row in rows:
                facts.prepare_facts(row['version_id'])
                with self.connection() as conn:
                    generation=conn.execute('SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s',
                                            (row['version_id'],)).fetchone()
                self.assertIsNotNone(generation)
                self.assertEqual(self.drain_facts(generation['generation_id'])['status'],'published')
                handled.add(row['version_id'])
        self.assertTrue(set(versions)<=handled)

    def test_sourceqa_busy_after_claim_is_retryable_without_consumed_attempt(self):
        v,run,gid=self.create_facts()
        with patch.object(sourceqa,'get_conn',self.connection):
            job=sourceqa.claim(v)
            self.assertIsNotNone(job)
            with self.connection() as holder:
                holder.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE',(v,))
                with patch.object(sourceqa,'claim',return_value=job), \
                     patch.object(sourceqa.index,'build_index',side_effect=AssertionError('busy version was built')):
                    sourceqa.process_index(v)
            with self.connection() as conn:
                row=conn.execute('SELECT status,attempts FROM patient_record_sourceqa_indexes WHERE version_id=%s',(v,)).fetchone()
                self.assertEqual(row,{'status':'pending','attempts':0})

    def test_generation_claim_skips_locked_row(self):
        v,run,gid=self.create_facts()
        with self.connection() as holder:
            holder.execute('SELECT generation_id FROM encounter_fact_generations WHERE generation_id=%s FOR UPDATE',(gid,))
            started=time.monotonic()
            self.assertIsNone(facts.claim(gid))
            self.assertLess(time.monotonic()-started,1)

# Do not inherit the entire fact regression suite a second time.
for name in dir(fixture.FactStorageTests):
    if name.startswith('test_'): setattr(OwnershipTests,name,None)
# Restore this class's own methods, which do not overlap inherited names.


class ChildTests(unittest.TestCase):
    def assert_dead(self,pid,application_name):
        with self.assertRaises(ProcessLookupError): os.kill(pid,0)
        deadline=time.monotonic()+5
        while True:
            with get_conn() as conn:
                count=conn.execute('SELECT count(*) AS n FROM pg_stat_activity WHERE application_name=%s',
                                  (application_name,)).fetchone()['n']
                conn.commit()
            if count==0 or time.monotonic()>deadline: break
            time.sleep(.05)
        self.assertEqual(count,0)

    def child_case(self,cancel=False):
        name='record-dispatch-test-'+uuid.uuid4().hex
        with tempfile.TemporaryDirectory() as root:
            marker=Path(root)/'pid'
            with get_conn() as conn: conn.execute('SELECT 1');conn.commit()
            before={t.ident for t in threading.enumerate()}
            async def run():
                task=asyncio.create_task(boundary.run_child(blocked_child,(str(marker),name),seconds=3))
                for _ in range(250):
                    if marker.exists(): break
                    if task.done(): await task
                    await asyncio.sleep(.01)
                self.assertTrue(marker.exists(),'child did not acquire its DB connection')
                pid=int(marker.read_text())
                if cancel: task.cancel()
                with self.assertRaises(asyncio.CancelledError if cancel else TimeoutError): await task
                return pid
            # A killed test child must not bootstrap another private Redis server.
            # This fixture retains the test DB settings and skips secret-file loading.
            with patch.dict(os.environ,{'YXDP2_TEST_MODE':'record_dispatch_fixture'}):
                pid=asyncio.run(run())
            self.assert_dead(pid,name)
            self.assertEqual({t.ident for t in threading.enumerate()},before)
            self.assertEqual(multiprocessing.active_children(),[])

    def test_real_timeout_reaps_child_threads_and_connections(self): self.child_case()
    def test_real_cancel_reaps_child_threads_and_connections(self): self.child_case(cancel=True)

    def test_nonzero_child_exit_is_not_success(self):
        with patch.dict(os.environ,{'YXDP2_TEST_MODE':'record_dispatch_fixture'}), \
             self.assertRaisesRegex(RuntimeError,'PATIENT_RECORD_CHILD_FAILED'):
            asyncio.run(boundary.run_child(fail_child,(),seconds=3))

    def test_terminate_resistant_child_is_killed_and_joined(self):
        child=MagicMock()
        child.is_alive.side_effect=[True,True,True,False]
        with patch.object(boundary.multiprocessing,'get_context') as context:
            context.return_value.Process.return_value=child
            with self.assertRaises(TimeoutError):
                asyncio.run(boundary.run_child(fail_child,(),seconds=0))
        child.terminate.assert_called_once();child.kill.assert_called_once()
        self.assertEqual(child.join.call_count,2);child.close.assert_called_once()
