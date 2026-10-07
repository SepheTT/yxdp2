"""Offline regressions for #765/#767 preparation budgets and SQL isolation."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.tool_runtime.bound_document_input import BoundDocumentInput
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime.document_delivery import DocumentDelivery, encoded
from app.services.material_blocks.run_budget import estimate_tokens
from tests.unit import test_record_per_object_fanout as fixtures
from app.services import record_per_object_fanout as fanout


class ScopedPreparation(unittest.TestCase):
    def adapter(self):
        a = BoundDocumentInput.__new__(BoundDocumentInput)
        a.conn = None
        a.steps, a.prefetch_messages = [], []
        a.loop_budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=5000))
        a.object_scope = dict(object=dict(entry_id='drug',name='甲药',sources=[dict(page_no=1,unit_id='u')]),
            attempts=[],snapshot=dict(run_id='parent',snapshot_hash='hash'))
        a.context = dict(directory=dict(document_structure=dict(status='complete'),items=[
            dict(document_id=f's{i}',document_type='知情同意书',unit_ids=[f'other{i}']) for i in range(60)]))
        a.registry = HostReceiptRegistry(request_id='child',run_id='child',scope=SCOPE_SKILL_KB)
        a.delivery = DocumentDelivery(a.registry,a.loop_budget,a.steps)
        a.returned = lambda name,payload,args=None:a.delivery.returned(name,payload,args)
        return a

    def test_large_original_is_bounded_with_readback_and_unsent_tail_not_evidence(self):
        a = self.adapter()
        text = '甲药原文' * 12000
        payload = dict(ok=True,items=[dict(text=text,source=dict(general_run_id='child',source_ref='record',page_no=1,unit_id='u',
            start=0,end=len(text),citation_eligible=True))],results=[dict(content=text)],continuation=None,complete=True)
        calls = []
        def dispatch(name,args):
            calls.append((name,deepcopy(args)))
            if name == 'patient_record_search':
                return SimpleNamespace(payload=dict(items=[],next_cursor=None))
            return SimpleNamespace(payload=deepcopy(payload))
        a.dispatch = dispatch
        def tokens():return estimate_tokens(a.loop_budget.payload(a.prefetch_messages,[],{}))
        a._prefetch_scoped_originals(tokens)
        self.assertLess(tokens(),a.loop_budget.max_input / 2)
        visible = [json.loads(m['content']) for m in a.prefetch_messages]
        originals = [i for p in visible for i in p.get('items',[]) if i.get('text')]
        self.assertTrue(originals)
        self.assertLess(len(originals[0]['text']),len(text))
        self.assertTrue(any(p.get('supplement_read') for p in visible))
        a.delivery.input_sent(a.prefetch_messages)
        hi = originals[0]['source']['end']
        self.assertEqual(hi,len(originals[0]['text']))
        self.assertTrue(a.registry.window_allows('record',0,hi))
        self.assertFalse(a.registry.window_allows('record',hi,len(text)))
        self.assertFalse(any(args.get('record_document_id','').startswith('s') for _,args in calls))

    def test_long_unknown_unit_continuation_does_not_read_entire_encounter(self):
        a = self.adapter()
        calls = []
        def dispatch(name,args):
            calls.append((name,dict(args)))
            if name == 'patient_record_search':return SimpleNamespace(payload=dict(items=[]))
            return SimpleNamespace(payload=dict(items=[dict(text='甲药'+'x'*8000,source=dict(general_run_id='child',source_ref='r',
                start=0,end=8002,page_no=1,unit_id='u',citation_eligible=True))],results=[],continuation='next',complete=False))
        a.dispatch = dispatch
        a._prefetch_scoped_originals(lambda:estimate_tokens(a.loop_budget.payload(a.prefetch_messages,[],{})))
        self.assertEqual(sum(1 for name,args in calls if args.get('unit_id')=='u'),1)
        self.assertFalse(any(args.get('continuation') for _,args in calls))
        self.assertIn('next',encoded(a.prefetch_messages))

    def test_known_late_table_row_traverses_only_until_object_window(self):
        a=self.adapter()
        a.object_scope['object']['sources']=[dict(page_no=1,unit_id='u',row_no=2)]
        calls=[]
        def dispatch(name,args):
            calls.append((name,dict(args)))
            if name=='patient_record_search':return SimpleNamespace(payload=dict(items=[]))
            later=bool(args.get('continuation'))
            text='甲药给药 1g' if later else '乙药给药 2g'
            start=100 if later else 0
            return SimpleNamespace(payload=dict(items=[dict(text=text,source=dict(general_run_id='child',
                source_ref='late' if later else 'early',page_no=1,unit_id='u',start=start,end=start+len(text),citation_eligible=True),
                table_rows=[dict(row_no=2 if later else 1,start=start,end=start+len(text))])],results=[],
                continuation='after_target' if later else 'to_target',complete=False))
        a.dispatch=dispatch
        a._prefetch_scoped_originals(lambda:estimate_tokens(a.loop_budget.payload(a.prefetch_messages,[],{})))
        self.assertIn('甲药给药',encoded(a.prefetch_messages))
        self.assertNotIn('乙药给药',encoded(a.prefetch_messages))
        self.assertEqual([args['continuation'] for _,args in calls if 'continuation' in args],['to_target'])
        a.delivery.input_sent(a.prefetch_messages)
        self.assertFalse(a.registry.window_allows('early',0,7))
        self.assertTrue(a.registry.window_allows('late',100,107))


class ObjectSQLIsolationPG(unittest.TestCase):
    # Reuse only the fixture/helpers, without inheriting and duplicating its tests.
    setUpClass = classmethod(fixtures.FanoutEntriesPG.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.FanoutEntriesPG.tearDownClass.__func__)
    connection = fixtures.FanoutEntriesPG.connection
    client = fixtures.FanoutEntriesPG.client
    upload = fixtures.FanoutEntriesPG.upload
    encounter = fixtures.FanoutEntriesPG.encounter
    readable = fixtures.FanoutEntriesPG.readable
    install_original = fixtures.FanoutEntriesPG.install_original
    preview = fixtures.FanoutEntriesPG.preview
    setUp = fixtures.FanoutEntriesPG.setUp
    exercise = fixtures.FanoutEntriesPG.exercise

    def test_sql_preparation_failure_closes_child_and_parent_admits_next_object(self):
        original = BoundDocumentInput._prefetch_scoped_originals
        dispatcher = fanout.dispatch_items
        def prepare(a,tokens):
            if a.object_scope['object']['entry_id']=='o1':
                a.conn.execute('SELECT 1/0')  # Real PG aborted transaction, before any model call.
            return original(a,tokens)
        def serial(items,**kwargs):
            kwargs['concurrency']=1
            return dispatcher(items,**kwargs)
        with patch.object(BoundDocumentInput,'_prefetch_scoped_originals',prepare),patch.object(fanout,'dispatch_items',serial):
            run_id,report=self.exercise('ordinary')
        self.assertNotIn('o1',self.calls)
        self.assertIn('o2',self.calls)
        self.assertEqual(report['completion']['resolved_pairs'],8)
        with self.connection() as c:
            rows=c.execute('SELECT status,error_text,ended_at FROM general_runs WHERE parent_run_id=%s ORDER BY created_at',(run_id,)).fetchall()
            self.assertEqual([r['status'] for r in rows],['success','failed','success'])
            self.assertTrue(all(r['ended_at'] for r in rows))
            self.assertIn('division by zero',rows[1]['error_text'])
            self.assertNotIn('current transaction is aborted',rows[1]['error_text'])

    def test_each_registration_releases_version_lock_and_rolls_back_its_sql_error(self):
        original=BoundDocumentInput.dispatch
        seen=[]
        def dispatch(a,name,args):
            result=original(a,name,args)
            if a.object_scope is not None:
                from psycopg.pq import TransactionStatus
                seen.append(a.conn.info.transaction_status)
                self.assertEqual(a.conn.info.transaction_status,TransactionStatus.IDLE)
            return result
        with patch.object(BoundDocumentInput,'dispatch',dispatch):self.exercise()
        self.assertTrue(seen)

    def test_real_executor_closes_error_before_child_claim(self):
        run_id,_=self.exercise()
        with self.connection() as c:
            item=fanout.store.items(c,run_id)[1]
            parent=c.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            new=fanout.clone_child(c,parent,item)
        with patch('app.services.general_task_service.run_skill_sync',side_effect=RuntimeError('before_claim')):
            with self.assertRaisesRegex(RuntimeError,'before_claim'):fanout.execute_child(new['child_run_id'])
        with self.connection() as c:
            child=c.execute('SELECT status,ended_at,error_text FROM general_runs WHERE run_id=%s',(new['child_run_id'],)).fetchone()
            self.assertEqual(child['status'],'failed')
            self.assertTrue(child['ended_at'])
            self.assertEqual(child['error_text'],'before_claim')

    def test_registration_sql_error_preserves_prior_committed_state(self):
        with self.connection() as c:
            c.execute('CREATE TEMP TABLE registration_prior(value int)')
            c.execute('INSERT INTO registration_prior VALUES(42)')
            a=BoundDocumentInput.__new__(BoundDocumentInput)
            a.conn,a.per_object=c,True
            a._dispatch=lambda name,args:c.execute('SELECT 1/0')
            import psycopg
            with self.assertRaises(psycopg.errors.DivisionByZero):a.dispatch('read_skill_kb_section',{})
            self.assertEqual(c.execute('SELECT value FROM registration_prior').fetchone()['value'],42)

    def test_child_claim_lock_allows_qa_receipt_foreign_key(self):
        from app.services.patient_record_run_context import new_qa_context
        run_id,_=self.exercise()
        with self.connection() as c:
            item=fanout.store.items(c,run_id)[1]
            parent=c.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            child=fanout.clone_child(c,parent,item)['child_run_id']
        with self.connection() as claim, self.connection() as receipt:
            fanout.load_child(claim,child)
            receipt.execute("SET LOCAL lock_timeout='200ms'")
            qa,_,_=new_qa_context(receipt,child)
            self.assertEqual(qa['general_run_id'],child)
            receipt.commit()
            claim.rollback()

    def test_admission_sql_failure_rolls_back_partial_child_and_continues(self):
        original=fanout.store.update_table
        def update(c,item,**kwargs):
            if item['item_key']=='o1' and kwargs.get('retry'):
                c.execute('SELECT 1/0')  # Child and encounter binding inserted, not committed.
            return original(c,item,**kwargs)
        with patch.object(fanout.store,'update_table',update):run_id,report=self.exercise('admission_sql')
        self.assertNotIn('o1',self.calls)
        with self.connection() as c:
            children=c.execute('SELECT status,ended_at FROM general_runs WHERE parent_run_id=%s',(run_id,)).fetchall()
            self.assertEqual(len(children),2)
            self.assertTrue(all(r['status']=='success' and r['ended_at'] for r in children))
            item=fanout.store.items(c,run_id)[1]
            self.assertEqual(item['status'],'failed')
            self.assertIsNone(item['child_run_id'])
            self.assertEqual('workflow_item_failed',item['error_code'])
            self.assertTrue(item['safe_reason'])
            self.assertEqual(report['completion']['host_missing_pairs'],4)
