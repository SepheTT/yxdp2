"""Exact required-unit windows: operation counts and unchanged physical spans."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from contextvars import copy_context

from app.services import packet_v2_input as packets
from app.services import patient_record_run_context as contexts
from app.services import patient_record_access as access
from app.services import patient_record_runtime_source as runtime
from app.services import patient_record_qa_evidence as evidence
from app.services.tool_runtime import bound_record_reader as readers
from app.services.tool_runtime.bound_document_input import BoundDocumentInput
from app.services.check_items_contract import ItemIdentityError
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services import patient_record_bound_snapshot as bound
from tests.support.his_snapshot import SnapshotPGBase
from tests.unit import test_his_snapshot_runtime_pg as pg_fixture
import json


@contextmanager
def fixture(texts, *, run_id='r'):
    units = {uid:dict(unit_id=uid, full_text=text, unit_type='text',
        source=dict(method='snapshot_text', locator=dict(unit_id=uid))) for uid,text in texts.items()}
    context = dict(source_kind='mda_medcase', general_run_id=run_id,user_id='u',encounter_id='e',
        version_id='v',parse_run_id='p',document_id='d',directory=dict(
            document_structure=dict(status='complete'),items=[dict(document_id='s:0',unit_ids=list(units))]))
    registry = HostReceiptRegistry(request_id=run_id,run_id=run_id)
    conn = object()
    reader = readers.BoundRecordReader(conn,SimpleNamespace(run_id=run_id,user_id='u',encounter_context=context),registry)
    calls, visited = [], []
    def unit_content(c,v,r,uid):
        visited.append(uid)
        return dict(units=[deepcopy(units[uid])])
    def dispatch(name,args):
        calls.append(deepcopy(args))
        return SimpleNamespace(payload=reader.read(args))
    def returned(name,payload,args):
        for item in payload.get('items',[]):
            registry.return_window(item['source']['source_ref'])
    host = SimpleNamespace(conn=conn,run_id=run_id,context=context,registry=registry,
        dispatch=dispatch,returned=returned)
    with ExitStack() as stack:
        stack.enter_context(patch.object(contexts,'revalidate',return_value=(context,{},{})))
        stack.enter_context(patch.object(contexts,'new_qa_context',return_value=(dict(context,qa_run_id='q'),{},{})))
        stack.enter_context(patch.object(access,'unit_content',side_effect=unit_content))
        stack.enter_context(patch.object(runtime,'snapshot_material',return_value=(dict(units=list(units.values())),context['directory'])))
        stack.enter_context(patch.object(runtime,'receipt_provenance',return_value={}))
        stack.enter_context(patch.object(evidence,'execute'))
        yield host,reader,calls,visited


def rows(texts, ids=None, domain='MEDICATION'):
    return [dict(row_id='row:'+uid,data_type=domain,sources=[dict(unit_id=uid,page_no=None,
        record_document_id='s:0',char_start=0,char_end=len(texts[uid]))]) for uid in ids or texts]


class RequiredUnitWindows(unittest.TestCase):
    def test_partial_document_window_reads_only_required_units_once(self):
        texts = dict(a='用药甲😀；否定保留。', unwanted='禁止读取的原文', b='收费乙；更正保留。')
        with fixture(texts) as (host,reader,calls,visited):
            materials,gaps = packets.read_source_rows(host,rows(texts,['a','b','a']),lambda:None)
        self.assertEqual(gaps,[])
        self.assertEqual([m['text'] for m in materials],[texts['a'],texts['b'],texts['a']])
        self.assertEqual(visited,['a','b'])
        self.assertEqual(len(calls),1,'one existing 12K dispatch must cover this exact partial-doc set')

    def test_long_unit_slices_unicode_empty_and_object_domains(self):
        texts = dict(a='短😀', empty='', long='检验😀更正；'*5000, tail='尾部原文。')
        for domain in ('MEDICATION','CHARGE','LABORATORY'):
            with self.subTest(domain=domain),fixture(texts) as (host,reader,calls,visited):
                materials,gaps = packets.read_source_rows(host,rows(texts,domain=domain),lambda:None)
                self.assertEqual(gaps,[])
                self.assertEqual(''.join(m['text'] for m in materials),''.join(texts.values()))
                spans=[(m['source']['start'],m['source']['end']) for m in materials if m['source']['unit_id']=='long']
                self.assertEqual(spans,[(0,12000),(12000,24000),(24000,len(texts['long']))])
                self.assertNotIn('empty',[m['source']['unit_id'] for m in materials])
                self.assertLess(len(calls),6)

    def test_native_window_stages_receipts_together_and_stops_before_activation(self):
        texts = dict(a='合成计费。', b='合成用药。', c='合成检验。')
        with fixture(texts) as (host, reader, _, _):
            units = {uid:dict(unit_id=uid, full_text=text, unit_type='text', source=dict(locator=dict(
                detail_id=uid, version_id='v', record_document_id='s:0'))) for uid, text in texts.items()}
            session = SimpleNamespace(
                context=host.context, units=units, owners={uid:dict(document_id='s:0') for uid in units},
                details={}, unit_revisions={uid:'1' for uid in units},
                ensure=lambda *_:None, unit=lambda conn, version, uid:deepcopy(units[uid]),
                check_units=lambda *_:None, owns_context=lambda _:True)
            authority_calls = 0
            def authority():
                nonlocal authority_calls
                authority_calls += 1
                if authority_calls == 2:
                    raise ToolLoopBudgetExceeded('time_cap')
            selected = [(uid, 'full_text', None) for uid in texts]
            with (patch.object(bound, 'active', return_value=session), patch.object(evidence, 'execute') as singleton,
                    patch.object(evidence, 'fetch_one', return_value={'receipt_count':3}) as sql,
                    readers.required_unit_window(host, selected, authority) as window,
                    self.assertRaisesRegex(ToolLoopBudgetExceeded, 'time_cap')):
                try:
                    reader.read(dict(unit_id='a'))
                finally:
                    self.assertEqual(window.index, 0)
            singleton.assert_not_called()
            self.assertEqual(sql.call_count, 1)
            _, query, params = sql.call_args.args
            self.assertIn('unit.xmin::text IS DISTINCT FROM expected.revision', query)
            self.assertEqual(params[:3], (list(texts), ['1'] * 3, 'p'))
            receipts = [json.loads(raw) for raw in params[-1]]
            self.assertEqual([r['excerpt'] for r in receipts], list(texts.values()))
            self.assertEqual([r['locator']['detail_id'] for r in receipts], list(texts))
            self.assertTrue(all(not r['returned'] for r in receipts))
            self.assertFalse(host.registry.delivery_windows)

    def test_private_cursor_is_bound_to_scope_connection_run_and_registry(self):
        texts = dict(a='甲'*13000,b='乙')
        with fixture(texts) as (host,reader,calls,visited):
            ordinary = reader.read(dict(unit_id='a',max_chars=1))['continuation']
            with readers.required_unit_window(host,(('a','full_text',None),('b','full_text',None)),lambda:None):
                first = reader.read(dict(unit_id='a'))
                token = first['continuation']
                copied = copy_context()
                for field,value in (('conn',object()),('run_id','foreign'),('registry',HostReceiptRegistry(request_id='x',run_id='x'))):
                    original = getattr(reader,field)
                    setattr(reader,field,value)
                    if field == 'run_id':
                        host.context['general_run_id']=value
                    try:
                        with self.subTest(field=field),self.assertRaisesRegex(ValueError,'scope_invalid'):
                            reader.read(dict(continuation=token))
                        adapter=SimpleNamespace(conn=host.conn,context=host.context,
                            _dispatch=lambda name,args:reader.read(args))
                        with self.assertRaisesRegex(ItemIdentityError,'scope_invalid'):
                            BoundDocumentInput._dispatch_correctable(adapter,'read_skill_kb_section',
                                dict(source_kind='record',continuation=token))
                    finally:
                        setattr(reader,field,original)
                        if field == 'run_id':
                            host.context['general_run_id']=original
                with self.assertRaisesRegex(ValueError,'cursor_invalid'):
                    reader.read(dict(continuation=ordinary))
            self.assertIn(ordinary,reader.cursors)
            self.assertNotIn(token,reader.cursors)
            with self.assertRaisesRegex(ValueError,'scope_invalid'):
                copied.run(reader.read,dict(continuation=token))
            with self.assertRaisesRegex(ValueError,'cursor_unknown'):
                reader.read(dict(continuation=token))

    def test_public_arguments_cannot_expand_the_private_selection(self):
        with fixture(dict(a='甲',b='乙')) as (host,reader,calls,visited):
            for args in (dict(unit_id='b'),dict(unit_id='a',unit_ids=['a','b']),
                         dict(unit_id='a',required_window=['a','b']),dict(unit_id='a',record_document_id='s:0')):
                with self.subTest(args=args),readers.required_unit_window(host,(('a','full_text',None),),lambda:None):
                    with patch.object(evidence,'register') as mint,self.assertRaisesRegex(ValueError,'selection_invalid'):
                        reader.read(args)
                    mint.assert_not_called()
            with readers.required_unit_window(host,(('a','full_text',1),),lambda:None):
                with self.assertRaisesRegex(ValueError,'record_snapshot_page_invalid'):
                    reader.read(dict(unit_id='a',page_no=1))

    def test_stop_during_registration_never_activates_the_current_window(self):
        for reason in ('cancelled','time_cap'):
            texts = dict(a='甲'*12000,b='乙')
            stopped = [False]
            def authority():
                if stopped[0]:
                    raise InterruptedError(reason) if reason == 'cancelled' else ToolLoopBudgetExceeded(reason)
            with self.subTest(reason=reason),fixture(texts) as (host,reader,calls,visited), \
                    readers.required_unit_window(host,(('a','full_text',None),('b','full_text',None)),authority) as cap:
                first = reader.read(dict(unit_id='a'))
                self.assertTrue(first['items'][0]['source']['returned'])
                complete = cap.index
                register = evidence.register
                staged = []
                def interrupted(*a,**kw):
                    source = register(*a,**kw)
                    staged.append(source)
                    stopped[0] = True
                    return source
                with patch.object(evidence,'register',side_effect=interrupted), \
                        patch.object(evidence,'mark_returned',wraps=evidence.mark_returned) as returned:
                    with self.assertRaisesRegex((InterruptedError,ToolLoopBudgetExceeded),reason):
                        reader.read(dict(continuation=first['continuation']))
                    returned.assert_not_called()
                self.assertEqual(cap.index,complete)
                self.assertTrue(staged)
                self.assertFalse(any(s['returned'] for s in staged))
                self.assertEqual(len(host.registry.delivery_windows),1)

    def test_correctable_unit_failure_falls_back_without_losing_later_units(self):
        texts = dict(a='甲',bad='坏',b='乙')
        with fixture(texts) as (host,reader,calls,visited):
            original = host.dispatch
            def dispatch(name,args):
                if args.get('unit_id') == 'bad' or readers._REQUIRED_WINDOW.get() is not None:
                    calls.append(deepcopy(args))
                    return SimpleNamespace(payload=dict(ok=False,error='record_tool_arguments_invalid'))
                return original(name,args)
            host.dispatch = dispatch
            materials,gaps = packets.read_source_rows(host,rows(texts),lambda:None)
            self.assertEqual([m['text'] for m in materials],['甲','乙'])
            self.assertEqual({g['row_id'] for g in gaps},{'row:bad'})
            self.assertEqual({g['code'] for g in gaps},{'packet_source_read_failed','packet_source_range_incomplete'})

    def test_correctable_continuation_keeps_completed_cache_and_retries_unfinished_units(self):
        texts=dict(a='甲'*12000,b='乙',c='丙')
        with fixture(texts) as (host,reader,calls,visited):
            original=host.dispatch
            failed=[False]
            def dispatch(name,args):
                if args.get('continuation') and not failed[0]:
                    failed[0]=True
                    calls.append(deepcopy(args))
                    return SimpleNamespace(payload=dict(ok=False,error='record_tool_arguments_invalid'))
                return original(name,args)
            host.dispatch=dispatch
            materials,gaps=packets.read_source_rows(host,rows(texts),lambda:None)
            self.assertEqual(gaps,[])
            self.assertEqual([m['text'] for m in materials],list(texts.values()))
            self.assertEqual([args.get('unit_id') for args in calls if not args.get('continuation')],['a','b','c'])
            self.assertEqual(len(host.registry.delivery_windows),3)
            self.assertEqual(reader.cursors,{})


class RequiredUnitWindowsPG(SnapshotPGBase):
    read = pg_fixture.RuntimePG.read
    freeze = pg_fixture.RuntimePG.freeze
    confirm = pg_fixture.RuntimePG.confirm
    record = pg_fixture.RuntimePG.record
    bound = pg_fixture.RuntimePG.bound
    host_run = pg_fixture.RuntimePG.host_run

    def test_real_session_missing_unit_is_correctable_and_keeps_valid_neighbors(self):
        _,version,eid = self.record('合成😀更正。'*3000)
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context) as session:
            registry=HostReceiptRegistry(request_id=run_id,run_id=run_id)
            reader=readers.BoundRecordReader(conn,SimpleNamespace(run_id=run_id,user_id=self.owner,encounter_context=context),registry)
            reader.authorize()
            ids=list(session.units)
            selected={ids[0]:session.units[ids[0]]['full_text'],'missing':'x',ids[-1]:session.units[ids[-1]]['full_text']}
            source_rows=rows(selected)
            for row in source_rows:
                row['sources'][0]['record_document_id']=context['directory']['items'][0]['document_id']
            adapter=SimpleNamespace(conn=conn,context=context,
                _dispatch=lambda name,args:SimpleNamespace(payload=reader.read(args)))
            host=SimpleNamespace(conn=conn,run_id=run_id,context=context,registry=registry,
                dispatch=lambda name,args:BoundDocumentInput._dispatch_correctable(adapter,name,args),
                returned=lambda *args:None)
            materials,gaps=packets.read_source_rows(host,source_rows,lambda:contexts.revalidate(conn,context))
            self.assertEqual([m['text'] for m in materials],[selected[ids[0]],selected[ids[-1]]])
            self.assertEqual({g['row_id'] for g in gaps},{'row:missing'})
            self.assertEqual({g['code'] for g in gaps},{'packet_source_read_failed','packet_source_range_incomplete'})
            self.assertEqual({w['source']['unit_id'] for w in registry.delivery_windows.values()},{ids[0],ids[-1]})
            self.assertEqual(reader.cursors,{})

    def test_real_receipts_cover_exact_partial_document_and_survive_commit(self):
        _,version,eid = self.record('合成😀；否定与更正。'*3000)
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context) as session:
            reader = readers.BoundRecordReader(conn,SimpleNamespace(run_id=run_id,user_id=self.owner,encounter_context=context),
                HostReceiptRegistry(request_id=run_id,run_id=run_id))
            reader.authorize()
            ids = list(session.units)
            self.assertGreater(len(ids),2)
            required = ids[::2]
            texts = {uid:session.units[uid]['full_text'] for uid in required}
            source_rows = rows(texts)
            for row in source_rows:
                row['sources'][0]['record_document_id'] = session.owners[row['sources'][0]['unit_id']]['document_id']
            calls=[]
            def dispatch(name,args):
                calls.append(args)
                return SimpleNamespace(payload=reader.read(args))
            def returned(name,payload,args):
                for item in payload.get('items',[]):
                    reader.registry.return_window(item['source']['source_ref'])
            host = SimpleNamespace(conn=conn,run_id=run_id,context=context,registry=reader.registry,
                dispatch=dispatch,returned=returned)
            materials,gaps = packets.read_source_rows(host,source_rows,lambda:contexts.revalidate(conn,context))
            self.assertEqual(gaps,[])
            self.assertEqual(''.join(m['text'] for m in materials),''.join(texts.values()))
            conn.commit()
            stored = [json.loads(r['payload_json']) for r in conn.execute(
                'SELECT payload_json FROM patient_record_returned_sources WHERE qa_run_id=%s',
                (next(iter(reader.registry.delivery_windows.values()))['source']['qa_run_id'],)).fetchall()]
            self.assertEqual({r['unit_id'] for r in stored},set(required))
            self.assertTrue(all(r['returned'] for r in stored))
            receipts={r['source_ref']:r for r in stored}
            for material in materials:
                source=material['source']
                # Host material uses generic source_kind=record. The domain
                # validator consumes its original persisted MDA receipt.
                receipt=receipts[source['source_ref']]
                for key in ('unit_id','representation','record_document_id','start','end','locator'):
                    self.assertEqual(source[key],receipt[key])
                self.assertEqual(material['text'],receipt['excerpt'])
                self.assertTrue(evidence.validate_citation(conn,dict(context,qa_run_id=receipt['qa_run_id']),receipt))
                self.assertIsNone(reader.registry.resolve_window(source['source_ref'],start=source['start'],end=source['end'])[0])
                reader.registry.send_window(source['source_ref'],source['start'],material['text'])
                self.assertIsNotNone(reader.registry.resolve_window(source['source_ref'],start=source['start'],end=source['end'])[0])
            self.assertLess(len(calls),len(required))
            self.assertEqual(reader.cursors,{})

    def test_writing_reuses_bounded_windows_and_keeps_exact_physical_scope(self):
        from app.services.material_blocks import record_writing
        from tests.unit.test_record_writing import version as writing_version

        raw = self.seed(empty=True)
        with self.connection() as conn:
            with conn.cursor() as cursor:
                cursor.executemany('''INSERT INTO mda_medcase_data
                    (id,mcid,data_source,data_type,data_content,data_json,visit_date)
                    VALUES (%s,%s,'LONGTERM_ORDER','MEDICATION',%s,'{}'::jsonb,'2026-01-01')''',
                    [(f'writing-window-fixture-{i}',raw,f'合成原文 {i}。😀') for i in range(132)])
        record = self.freeze(self.read(raw))
        run_id, context = self.bound(record, self.confirm(record['version_id']), source_only=True)
        with self.connection() as conn, bound.reading_session(context) as session:
            registry = HostReceiptRegistry(request_id=run_id,run_id=run_id)
            host = record_writing.RecordWriting(conn=conn,run_ctx=SimpleNamespace(
                run_id=run_id,user_id=self.owner,encounter_context=context),version=writing_version(),
                tool_set=SimpleNamespace(schemas=[],executors={}),registry=registry,
                budget=ToolLoopBudget(SimpleNamespace()),prompt='合成原文',user_input='',
                call_model=lambda **_: self.fail('not a model test'),kwargs={},
                cancelled=lambda:False,max_steps=30)
            with patch.object(host.reader,'read',wraps=host.reader.read) as read, patch.object(host,'save'):
                host.prepare()
            expected = [(u['unit_id'],0,u['chars'],session.units[u['unit_id']]['full_text'])
                for u in host.manifest['units'] if u['chars']]
            actual = [(o['source']['unit_id'],o['source']['start'],o['source']['end'],o['text']) for o in host.originals]
            self.assertGreater(len(expected),128)
            self.assertEqual(actual, expected)
            self.assertEqual(host.coverage.summary()['acquired_chars'],host.manifest['total_chars'])
            self.assertTrue(all(w['returned'] and not w['actually_sent'] for w in registry.delivery_windows.values()))
            self.assertLess(read.call_count, len(expected))
            self.assertEqual(host.reader.cursors,{})

    def test_real_batch_cannot_stage_if_a_unit_changes_before_insert(self):
        raw = self.seed(empty=True)
        with self.connection() as conn, conn.cursor() as cursor:
            cursor.executemany("""INSERT INTO mda_medcase_data
                (id,mcid,data_source,data_type,data_content,data_json)
                VALUES (%s,%s,'LONGTERM_ORDER','MEDICATION',%s,'{}'::jsonb)""",
                [(f'stage-drift-{index}', raw, f'合成记录 {index}。') for index in range(3)])
        record = self.freeze(self.read(raw))
        run_id, context = self.bound(record, self.confirm(record['version_id']), source_only=True)
        with self.connection() as conn, bound.reading_session(context) as session:
            registry = HostReceiptRegistry(request_id=run_id, run_id=run_id)
            reader = readers.BoundRecordReader(conn, SimpleNamespace(
                run_id=run_id, user_id=self.owner, encounter_context=context), registry)
            reader.authorize()
            unit_ids = list(session.units)
            self.assertGreaterEqual(len(unit_ids), 3)
            selected = [(uid, 'full_text', None) for uid in unit_ids]
            host = SimpleNamespace(conn=conn, run_id=run_id, registry=registry)
            stage = evidence.stage_snapshot_receipts

            def change_then_stage(*args):
                with self.connection() as other:
                    other.execute("SET LOCAL lock_timeout='1s'")
                    other.execute("""UPDATE document_content_units SET full_text=full_text
                        WHERE parse_run_id=%s AND unit_id=%s""", (context['parse_run_id'], unit_ids[-1]))
                return stage(*args)

            with (readers.required_unit_window(host, selected, lambda:contexts.revalidate(conn, context)) as window,
                    patch.object(evidence, 'stage_snapshot_receipts', side_effect=change_then_stage),
                    self.assertRaisesRegex(ValueError, 'SNAPSHOT_UNIT_CORRUPT')):
                try:
                    reader.read(dict(unit_id=unit_ids[0]))
                finally:
                    self.assertEqual(window.index, 0)
            self.assertFalse(registry.delivery_windows)
            row = conn.execute("""SELECT count(*) AS n FROM patient_record_returned_sources s
                JOIN patient_record_qa_runs q USING (qa_run_id) WHERE q.general_run_id=%s""", (run_id,)).fetchone()
            self.assertEqual(row['n'], 0)

    def test_real_stop_during_register_keeps_previous_commit_and_new_receipt_staged(self):
        _,version,eid = self.record('合成😀；保留原文。'*4000)
        run_id,context = self.bound(version,eid,source_only=True)
        with self.connection() as conn,bound.reading_session(context) as session:
            registry=HostReceiptRegistry(request_id=run_id,run_id=run_id)
            reader=readers.BoundRecordReader(conn,SimpleNamespace(run_id=run_id,user_id=self.owner,encounter_context=context),registry)
            reader.authorize()
            selected=tuple((uid,'full_text',None) for uid in session.units)
            host=SimpleNamespace(conn=conn,run_id=run_id,registry=registry)
            stopped=[False]
            def authority():
                if stopped[0]:
                    raise ToolLoopBudgetExceeded('time_cap')
                contexts.revalidate(conn,context)
            with readers.required_unit_window(host,selected,authority) as cap:
                first=reader.read(dict(unit_id=selected[0][0]))
                self.assertTrue(first['continuation'])
                conn.commit()
                count=cap.index
                def stop_after_write(write):
                    def interrupt(*args, **kw):
                        result = write(*args, **kw)
                        stopped[0] = True
                        return result
                    return interrupt
                with (patch.object(evidence, 'register', side_effect=stop_after_write(evidence.register)),
                        patch.object(evidence, 'stage_snapshot_receipts', side_effect=stop_after_write(evidence.stage_snapshot_receipts)),
                        self.assertRaisesRegex(ToolLoopBudgetExceeded, 'time_cap')):
                    reader.read(dict(continuation=first['continuation']))
                self.assertEqual(cap.index,count)
                conn.commit()
                stored=[json.loads(r['payload_json']) for r in conn.execute(
                    'SELECT payload_json FROM patient_record_returned_sources WHERE qa_run_id=%s',(first['qa_run_id'],)).fetchall()]
                self.assertEqual(sum(bool(r['returned']) for r in stored),len(first['items']))
                self.assertTrue(any(not r['returned'] for r in stored))
            self.assertEqual(reader.cursors,{})


if __name__ == '__main__':
    unittest.main()
