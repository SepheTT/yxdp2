"""Synthetic scaling and real-PG drift/receipt checks; no model calls."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from contextvars import copy_context
from copy import deepcopy
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from app.services import patient_record_bound_snapshot as bound
from app.services import patient_record_runtime_source as runtime
from app.services import patient_record_snapshots as snapshots
from app.services import patient_record_run_context as contexts
from app.services import patient_record_qa_evidence as evidence
from app.services import patient_record_access as access
from app.services.tool_runtime.bound_record_reader import BoundRecordReader
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from tests.support.his_snapshot import SnapshotPGBase
from tests.unit import test_his_snapshot_runtime_pg as fixture


class WatchedUnits(list):
    visited = 0

    def __iter__(self):
        for item in super().__iter__():
            type(self).visited += 1
            yield item


class BoundSnapshotScaling(unittest.TestCase):
    def exercise(self, size, reads):
        units = WatchedUnits(dict(unit_id=f'u{i}',full_text='合成原文😀；否定、更正均保留。',unit_type='text',
            source=dict(method='snapshot_text',locator=dict(unit_id=f'u{i}',detail_id=f'd{i}',version_id='v',record_document_id='s:0')))
            for i in range(size))
        directory = dict(items=[dict(document_id='s:0',unit_ids=[u['unit_id'] for u in units])],document_structure=dict(status='complete'))
        context = dict(source_kind='mda_medcase',general_run_id='r',user_id='u',encounter_id='e',version_id='v',
            parse_run_id='p',document_id='d',structure_id='s',directory=directory)
        version = dict(version_id='v',source_kind='mda_medcase',parse_run_id='p',status='active')
        snap = dict(units=units,parse_run_id='p',payload=SimpleNamespace(data=[dict(id=f'd{i}',visit_date=None) for i in range(size)]))
        registry = HostReceiptRegistry(request_id='r',run_id='r')
        reader = BoundRecordReader(None,SimpleNamespace(run_id='r',user_id='u',encounter_context=context),registry)
        with ExitStack() as stack:
            load = stack.enter_context(patch.object(runtime,'_load_material',return_value=(snap,directory)))
            stack.enter_context(patch.object(bound.BoundSnapshotSession,'_stamp',return_value={'stable':True}))
            stack.enter_context(patch.object(bound,'fetch_one',return_value=dict(row_revision='1')))
            stack.enter_context(patch.object(contexts,'revalidate',return_value=(context,version,{})))
            stack.enter_context(patch.object(contexts,'new_qa_context',return_value=(dict(context,qa_run_id='q'),version,{})))
            stack.enter_context(patch.object(runtime,'fetch_one',return_value=version))
            stack.enter_context(patch.object(access,'version',return_value=version))
            stack.enter_context(patch.object(contexts,'load_user',return_value=SimpleNamespace(user_id='u')))
            stack.enter_context(patch.object(evidence,'execute'))
            session = stack.enter_context(bound.reading_session(context))
            session.ensure(None,version)
            session.unit_revisions = {u['unit_id']:'1' for u in units}
            # Initial verification/indexing may visit N units. Subsequent reads
            # must visit only their selected unit, irrespective of N or R.
            WatchedUnits.visited = 0
            start = time.process_time()
            for i in range(reads):
                response = reader.read(dict(source_kind='record',unit_id=f'u{i%size}'))
                self.assertEqual(response['items'][0]['text'],'合成原文😀；否定、更正均保留。')
                source = response['items'][0]['source']
                self.assertTrue(source['returned'])
                self.assertEqual((source['start'],source['end']),(0,len(response['items'][0]['text'])))
            elapsed = time.process_time()-start
            self.assertEqual(WatchedUnits.visited,0, 'per-read whole-record scan/copy')
            self.assertEqual(load.call_count,1)
            self.assertEqual(len(registry.delivery_windows),reads)
        return elapsed

    def test_large_record_read_count_times_cost_has_no_record_size_multiplier(self):
        small = self.exercise(200,100)
        large = self.exercise(4000,100)
        twice = self.exercise(4000,200)
        # Operation-count assertion above is deterministic. These generous CPU
        # bounds additionally catch expensive work outside the watched array.
        self.assertLess(large,max(.02,small)*4)
        self.assertLess(twice,max(.02,large)*4)

    def test_capability_closes_even_in_a_copied_context(self):
        with bound.reading_session(dict(source_kind='mda_medcase',version_id='v')) as session:
            copied = copy_context()
            self.assertIs(bound.active(),session)
        self.assertTrue(session.closed)
        self.assertIsNone(bound.active())
        with self.assertRaisesRegex(ValueError,'SESSION_CLOSED'):
            copied.run(bound.active)


class BoundSnapshotPG(SnapshotPGBase):
    read = fixture.RuntimePG.read
    freeze = fixture.RuntimePG.freeze
    confirm = fixture.RuntimePG.confirm
    record = fixture.RuntimePG.record
    bound = fixture.RuntimePG.bound
    host_run = fixture.RuntimePG.host_run

    def setup_reader(self, conn, context, run_id):
        registry = HostReceiptRegistry(request_id=run_id,run_id=run_id)
        return BoundRecordReader(conn,SimpleNamespace(run_id=run_id,user_id=self.owner,encounter_context=context),registry),registry

    def test_cold_context_validates_once_per_call_and_still_rejects_original_drift(self):
        _,version,eid = self.record('合成原文😀；否定和更正保留。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn, patch.object(snapshots,'load_snapshot',wraps=snapshots.load_snapshot) as full:
            for invocation in range(2):
                with self.subTest(invocation=invocation):
                    before = full.call_count
                    restored,_,_ = contexts.start_run_context(conn,run_id)
                    self.assertEqual(restored,context)
                    self.assertEqual(full.call_count-before,1)
            row = conn.execute('SELECT stored_path FROM files WHERE file_id=%s',(version['file_id'],)).fetchone()
            original_path = Path(row['stored_path'])
            original = original_path.read_bytes()
            try:
                original_path.write_bytes(original+b' ')
                with patch.object(evidence,'register') as mint:
                    with self.assertRaises(HTTPException):
                        contexts.start_run_context(conn,run_id)
                    mint.assert_not_called()
            finally:
                original_path.write_bytes(original)

    def test_full_validation_once_and_unicode_continuations_keep_receipt_semantics(self):
        _,version,eid = self.record('合成😀；否定与更正。'*40)
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn, bound.reading_session(context) as session, \
                patch.object(snapshots,'load_snapshot',wraps=snapshots.load_snapshot) as full:
            reader,registry = self.setup_reader(conn,context,run_id)
            args = dict(record_document_id=context['directory']['items'][0]['document_id'],max_chars=17)
            text, previous = '',0
            while True:
                payload = reader.read(args)
                for item in payload['items']:
                    source = item['source']
                    self.assertTrue(source['returned'])
                    self.assertTrue(source['citation_eligible'])
                    self.assertIsNone(registry.resolve_window(source['source_ref'],start=source['start'],end=source['end'])[0])
                    registry.return_window(source['source_ref'])
                    registry.send_window(source['source_ref'],source['start'],item['text'])
                    self.assertIsNotNone(registry.resolve_window(source['source_ref'],start=source['start'],end=source['end'])[0])
                    self.assertEqual(source['start'],previous)
                    self.assertTrue(evidence.validate_citation(conn,dict(context,qa_run_id=source['qa_run_id']),source))
                    self.assertFalse(evidence.validate_citation(conn,dict(context,qa_run_id=source['qa_run_id']),dict(source,excerpt='伪造')))
                    previous = source['end']
                    text += item['text']
                if not payload['continuation']:
                    break
                args = dict(continuation=payload['continuation'],max_chars=17)
            self.assertEqual(text,'合成😀；否定与更正。'*40)
            self.assertEqual(full.call_count,1)
            self.assertEqual(session.metrics['initial_full_validation']['count'],1)
        self.assertTrue(session.closed)

    def test_optimized_and_uncached_readers_return_identical_source_bytes_and_identity(self):
        _,version,eid = self.record('合成😀；否定、更正与时间均保留。'*3)
        run_id,context = self.bound(version,eid,source_only=True)
        def collect(conn):
            reader,_ = self.setup_reader(conn,context,run_id)
            args = dict(record_document_id=context['directory']['items'][0]['document_id'],max_chars=13)
            items = []
            while True:
                payload = reader.read(args)
                for item in payload['items']:
                    item = deepcopy(item)
                    for key in ('source_ref','qa_run_id','tool_call_id','returned_at'):
                        item['source'].pop(key,None)
                    items.append(item)
                if not payload['continuation']:
                    return items
                args = dict(continuation=payload['continuation'],max_chars=13)
        with self.connection() as conn:
            original = collect(conn)
            with bound.reading_session(context):
                optimized = collect(conn)
        self.assertEqual(original,optimized)

    def test_live_drift_rejects_next_read_before_receipt_registration(self):
        _,version,eid = self.record('合成原文😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        cases = [
            ("UPDATE users SET is_active=false WHERE user_id=%s",(self.owner,)),
            ("UPDATE users SET access_profile='chat_first' WHERE user_id=%s",(self.owner,)),
            ("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(version['version_id'],)),
            ("UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s",(version['version_id'],)),
            ("UPDATE patient_record_structures SET result_json='{}' WHERE structure_id=%s",(context['structure_id'],)),
            ("UPDATE document_content_units SET full_text=overlay(full_text placing '伪' from 1 for 1) WHERE parse_run_id=%s",(version['parse_run_id'],)),
            ("UPDATE encounter_run_bindings SET context_json=jsonb_set(context_json::jsonb,'{manifest_ref}','\"changed\"')::text WHERE run_id=%s",(run_id,)),
        ]
        for sql,params in cases:
            with self.subTest(sql=sql),self.connection() as conn,bound.reading_session(context):
                reader,_ = self.setup_reader(conn,context,run_id)
                args = dict(record_document_id=context['directory']['items'][0]['document_id'],max_chars=2)
                payload = reader.read(args)
                conn.commit()
                # A savepoint mutation is visible to this live read, and is
                # rolled back after the assertion so cases remain independent.
                try:
                    conn.execute('SAVEPOINT drift')
                    conn.execute(sql,params)
                    with patch.object(evidence,'register',wraps=evidence.register) as register:
                        with self.assertRaises((ValueError,HTTPException)):
                            reader.read(dict(continuation=payload['continuation'],max_chars=2))
                        register.assert_not_called()
                finally:
                    conn.execute('ROLLBACK TO SAVEPOINT drift')

    def test_artifact_drift_rejected_and_failed_initial_validation_mints_nothing(self):
        _,version,eid = self.record('合成😀。')
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn:
            row = conn.execute('SELECT artifact_path FROM patient_record_structures WHERE structure_id=%s',(context['structure_id'],)).fetchone()
        path = Path(row['artifact_path']); original = path.read_bytes()
        with self.connection() as conn,bound.reading_session(context):
            reader,_ = self.setup_reader(conn,context,run_id)
            reader.read(dict(unit_id=next(iter(context['directory']['items'][0]['unit_ids']))))
            try:
                path.write_bytes(original+b' ')
                with patch.object(evidence,'register') as mint:
                    with self.assertRaises((ValueError,HTTPException)):
                        reader.read(dict(unit_id=context['directory']['items'][0]['unit_ids'][0]))
                    mint.assert_not_called()
            finally:
                path.write_bytes(original)
        try:
            path.write_bytes(b'{}')
            with self.connection() as conn,bound.reading_session(context) as session:
                reader,_ = self.setup_reader(conn,context,run_id)
                with patch.object(evidence,'register') as mint:
                    with self.assertRaises((ValueError,HTTPException)):
                        reader.read(dict(unit_id=context['directory']['items'][0]['unit_ids'][0]))
                    mint.assert_not_called()
                self.assertIsNone(session.units)
        finally:
            path.write_bytes(original)
