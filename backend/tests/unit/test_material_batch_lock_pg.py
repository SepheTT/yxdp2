"""Real multi-connection PG lock regression; synthetic records, no model network."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager
import json
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import patch

import psycopg
from fastapi import HTTPException
from app.services import patient_record_result_contract as gate, patient_record_run_context as contexts
from app.services import patient_record_qa_evidence as evidence, patient_record_slim_tools as slim
from app.services import patient_record_medication_tool as med
from app.services.material_blocks.assembly import DeliverySet, Preparation
from app.services.material_blocks.run_budget import RunBudget, budget_scope
from app.services.material_blocks.runtime import run_record_agent
from app.services.material_blocks.transaction import material_connection_scope, retry_locked
from app.services.patient_record_output_budget import paginate
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from app.services.tool_runtime.registry import RuntimeToolSet
from app.services import general_task_service as tasks
from tests.unit import test_skill_run_encounter_contract as fixture
from tests.unit.test_patient_record_material_blocks import plan, declaration, INPUT


class MaterialBatchLockPG(unittest.TestCase):
    setUpClass = classmethod(fixture.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(fixture.EncounterInputPGContracts.tearDownClass.__func__)
    connection = fixture.EncounterInputPGContracts.connection
    client = fixture.EncounterInputPGContracts.client
    upload = fixture.EncounterInputPGContracts.upload
    encounter = fixture.EncounterInputPGContracts.encounter
    readable = fixture.EncounterInputPGContracts.readable
    raw = fixture.EncounterInputPGContracts.raw
    launch = fixture.EncounterInputPGContracts.launch

    def setUp(self):
        fixture.EncounterInputPGContracts.setUp(self)
        with self.connection() as conn:
            self.run_id = self.launch(conn, False)
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (self.run_id,))
            self.context, _, _ = contexts.start_run_context(conn, self.run_id)

    @contextmanager
    def bounded_connection(self):
        with self.connection() as conn:
            conn.execute("SET LOCAL lock_timeout='800ms'")
            conn.execute("SET LOCAL statement_timeout='3s'")
            yield conn

    def tools(self, conn, run_id=None):
        run = SimpleNamespace(run_id=run_id or self.run_id, user_id=self.owner)
        dispatch = SimpleNamespace(host_conn=conn)
        builders = catalog.tool_catalog({'patient_record_overview', 'patient_record_read_original',
                                         'patient_record_medication_list'})
        return RuntimeToolSet(schemas=[b.schema for b in builders.values()],
            executors={name: b.build_executor(run, dispatch) for name, b in builders.items()})

    def first_gate(self, conn):
        draft = dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')},
                     facts=[], issues=[], ledger=[], gaps=[])
        self.assertEqual(gate.validate_report(conn, self.run_id, draft)['status'], 'success')

    def test_two_readonly_runs_share_freeze_without_an_active_budget(self):
        with self.connection() as setup:
            second_run = self.launch(setup, True)
        with self.bounded_connection() as first, self.bounded_connection() as second:
            # Match startup prefetch: a budget object exists but is not activated.
            # Both sessions keep their freeze and receipt writes uncommitted.
            replies = []
            for conn, run_id in ((first, self.run_id), (second, second_run)):
                with material_connection_scope(conn):
                    context, _, _ = contexts.start_run_context(conn, run_id)
                    prep = Preparation(self.tools(conn, run_id).dispatch, RunBudget(), DeliverySet(context))
                    replies.append(prep.call('patient_record_overview', {}))
            self.assertEqual([r['general_run_id'] for r in replies], [self.run_id, second_run])
            self.assertNotEqual(replies[0]['qa_run_id'], replies[1]['qa_run_id'])
            for conn, run_id in ((first, self.run_id), (second, second_run)):
                rows = conn.execute('SELECT general_run_id FROM patient_record_qa_runs '
                    'WHERE general_run_id=ANY(%s)', ([self.run_id, second_run],)).fetchall()
                self.assertEqual([r['general_run_id'] for r in rows], [run_id])
            with self.connection() as writer:
                writer.execute("SET LOCAL lock_timeout='100ms'")
                actor = contexts.host_user(writer, self.run_id)
                # A revision/status/parse/facts-pointer UPDATE takes NO KEY UPDATE;
                # it must also conflict, not just an explicit FOR UPDATE writer.
                with self.assertRaises(psycopg.errors.LockNotAvailable), writer.transaction():
                    writer.execute('UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s', (self.vid,))
                first.rollback()
                with self.assertRaises(psycopg.errors.LockNotAvailable), writer.transaction():
                    contexts.access.version(writer, self.vid, actor, lock=True)
                second.rollback()
                contexts.access.version(writer, self.vid, actor, lock=True)
                writer.rollback()
        with self.connection() as check:
            self.assertEqual(check.execute('SELECT count(*) AS n FROM patient_record_qa_runs '
                'WHERE general_run_id=ANY(%s)', ([self.run_id, second_run],)).fetchone()['n'], 0)

    def test_secondary_reader_can_share_primary_gate_transaction(self):
        with self.connection() as host:
            self.first_gate(host)
            with self.bounded_connection() as other:
                result = catalog.execute_general_tool(other, self.run_id, 'patient_record_overview', {})
                self.assertEqual(result['general_run_id'], self.run_id)
                other.rollback()
            host.rollback()

    def test_next_batch_read_uses_host_without_committing_or_releasing_freeze(self):
        with self.connection() as host, patch.object(catalog, 'get_conn', self.bounded_connection):
            self.first_gate(host)
            tools = self.tools(host)
            budget = RunBudget()
            with material_connection_scope(host), budget_scope(budget):
                prep = Preparation(tools.dispatch, budget, DeliverySet(self.context))
                self.assertEqual(prep.call('patient_record_overview', {})['general_run_id'], self.run_id)
            with self.bounded_connection() as other:
                self.assertEqual(other.execute('SELECT count(*) AS n FROM patient_record_qa_runs '
                    'WHERE general_run_id=%s', (self.run_id,)).fetchone()['n'], 0)
                with self.assertRaises(psycopg.errors.LockNotAvailable):
                    other.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE', (self.vid,))
            host.rollback()
        with self.connection() as check:
            self.assertEqual(check.execute('SELECT count(*) AS n FROM patient_record_qa_runs '
                'WHERE general_run_id=%s', (self.run_id,)).fetchone()['n'], 0)

    def test_host_read_still_checks_live_actor_and_frozen_revision(self):
        with self.connection() as host, patch.object(catalog, 'get_conn', self.bounded_connection):
            tools = self.tools(host)
            for change, detail in (("UPDATE users SET is_active=false WHERE user_id=%s", 'PATIENT_RECORD_ACTOR_INACTIVE'),
                                   ("UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s", 'PATIENT_RECORD_CONTENT_CHANGED_RETRY')):
                with host.transaction(force_rollback=True), material_connection_scope(host), budget_scope(RunBudget()):
                    host.execute(change, (self.owner if 'users' in change else self.vid,))
                    with self.assertRaises(HTTPException) as caught:
                        tools.dispatch('patient_record_overview', {})
                    self.assertEqual(caught.exception.detail, detail)

    def run_synthetic_batches(self, host, **runtime_options):
        rows = [dict(entry_id=f'entry-{n}', name=f'合成药{n}', dose='1', unit='mg',
            source_role='order', classification='drug', sources=[dict(page_no=1,unit_id=f'unit-{n}')]) for n in range(60)]
        calls, reads = [], []
        def original(conn, ctx, version, parse, args, call_id):
            reads.append(conn.info.backend_pid)
            text = '合成用药 1mg。'
            source = evidence.register(conn, ctx, call_id, unit_id=args.unit_id, page_no=1,
                representation='full_text', start=0, end=len(text), text=text, quality='fixture', citation_eligible=True)
            return dict(items=[dict(text=text, source=source)])
        def model(messages, tools, **kwargs):
            materials = next(json.loads(m['content'])['prepared_materials'] for m in messages
                if m['role']=='user' and 'prepared_materials' in m['content'])
            items = next(m['items'] for m in materials if m['block_id']=='record.medications')
            calls.append([i['entry_id'] for i in items])
            return dict(content=json.dumps(dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')},
                facts=[dict(fact_id=i['fact_id'],dimension=i['dimension'],record_refs=i['record_refs']) for i in items],
                issues=[], gaps=[], ledger=[dict(entry_id=i['entry_id'],verdict='no_concern',reason='合成检查',
                    dimensions={d:dict(verdict='checked',reason='合成检查') for d in gate.MEDICATION_CHECKS}) for i in items])))
        with patch.object(catalog, 'get_conn', self.bounded_connection), \
             patch.object(med, 'material_list', return_value={}), \
             patch.object(med, 'bounded_list', side_effect=lambda data,args,**kw:
                paginate('patient_record_medication_list',rows,dict(ok=True,status='complete'),args.cursor,50)), \
             patch.dict(slim.EXECUTORS, patient_record_read_original=original):
            result, steps = run_record_agent(conn=host,run_id=self.run_id,context=self.context,
                version_meta=dict(skill_config_json=dict(material_plan=plan([declaration('record.medications')],
                    limits=dict(max_prefetch_responses=100))),
                    input_schema_json=INPUT),prompt=gate.report_prompt(self.context),user_input='合成检查',
                tool_set=self.tools(host),registry=None,call_model=model,llm_kwargs={},source_context={},**runtime_options)
        return result, steps, calls, reads

    def test_three_real_pg_material_batches_complete_on_one_connection(self):
        with self.bounded_connection() as host:
            result, steps, calls, reads = self.run_synthetic_batches(host)
            self.assertEqual(result['status'], 'success')
            self.assertEqual([len(c) for c in calls], [24,24,12])
            self.assertEqual(set(reads), {host.info.backend_pid})
            self.assertEqual(len(result['output_object']['facts']), 60)
            self.assertEqual(len(result['output_object']['ledger']), 60)
            self.assertTrue(all(r['verdict']=='no_concern' for r in result['output_object']['ledger']))
            self.assertEqual(host.execute('SHOW lock_timeout').fetchone()['lock_timeout'], '800ms')

    def test_external_lock_timeout_is_explained_and_host_transaction_recovers(self):
        with self.connection() as blocker, self.connection() as host:
            blocker.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE', (self.vid,))
            host.execute("SET LOCAL lock_timeout='5s'")
            before = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, 'PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT'):
                self.run_synthetic_batches(host, started_at=time.monotonic()-898.5)
            self.assertLess(time.monotonic()-before, 3)
            self.assertEqual(host.execute('SELECT 1 AS n').fetchone()['n'], 1)
            self.assertEqual(host.execute('SHOW lock_timeout').fetchone()['lock_timeout'], '5s')
            self.assertEqual(host.execute('SELECT count(*) AS n FROM patient_record_qa_runs '
                'WHERE general_run_id=%s',(self.run_id,)).fetchone()['n'], 0)

    def test_background_intermittent_lock_retries_real_read_and_gate_without_partial_receipts(self):
        from app.services.material_blocks.transaction import validate_report
        for gate_only in (False, True):
            with self.subTest(gate_only=gate_only), self.connection() as host:
                held = threading.Event()
                def background():
                    with self.connection() as writer:
                        # Two checkpoint transactions; the first exceeds 1s.
                        for hold in (1.15, .15):
                            writer.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE', (self.vid,))
                            held.set()
                            time.sleep(hold)
                            writer.commit()
                            time.sleep(.02)
                thread = threading.Thread(target=background, daemon=True)
                thread.start()
                self.assertTrue(held.wait(2))
                host.execute("SET LOCAL lock_timeout='5s'")
                try:
                    with material_connection_scope(host), budget_scope(RunBudget(limits=dict(max_run_seconds=4))):
                        if gate_only:
                            draft = dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')}, facts=[], issues=[], ledger=[], gaps=[])
                            result = validate_report(host, self.run_id, draft)
                        else:
                            result = self.tools(host).dispatch('patient_record_overview', {}).payload
                    self.assertEqual(result['status'] if gate_only else result['ok'], 'success' if gate_only else True)
                    count = host.execute('SELECT count(*) AS n FROM patient_record_qa_runs WHERE general_run_id=%s', (self.run_id,)).fetchone()['n']
                    self.assertEqual(count, 0 if gate_only else 1)
                    self.assertEqual(host.execute('SHOW lock_timeout').fetchone()['lock_timeout'], '5s')
                finally:
                    host.rollback()
                    thread.join(4)
                self.assertFalse(thread.is_alive())

    def test_existing_progress_callback_can_commit_between_database_operations(self):
        with self.connection() as host:
            phases = []
            def progress(phase, payload):
                phases.append(phase)
                host.commit()
            result, _, calls, _ = self.run_synthetic_batches(host, progress=progress)
            self.assertEqual(result['status'], 'success')
            self.assertEqual([len(c) for c in calls], [24,24,12])
            self.assertIn('prepared', phases)

    def test_failed_attempt_receipt_writes_rollback_and_cancel_during_backoff(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel), self.connection() as blocker, self.connection() as host:
                blocker.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE', (self.vid,))
                probes, attempts = [], []
                def cancelled():
                    # Observe attempt failure, then cancel during the backoff.
                    probes.append(time.monotonic())
                    return cancel and len(probes) >= 2
                def operation():
                    attempts.append(1)
                    host.execute('INSERT INTO patient_record_qa_runs(qa_run_id,general_run_id,context_json,created_at) VALUES(%s,%s,%s,NOW())',
                        ('retry-receipt', self.run_id, '{}'))
                    contexts.start_run_context(host, self.run_id, lock=True)
                host.execute("SET LOCAL lock_timeout='5s'")
                before = time.monotonic()
                with patch('app.services.material_blocks.transaction.LOCK_WAIT_MS', 100), \
                     material_connection_scope(host, cancelled), budget_scope(RunBudget(limits=dict(max_run_seconds=.45))):
                    with self.assertRaisesRegex(RuntimeError, '病历正在被系统整理/占用，请稍后重试') as caught:
                        retry_locked(host, operation)
                self.assertIn('cancelled' if cancel else 'time_cap', str(caught.exception))
                self.assertLess(time.monotonic()-before, .35 if cancel else .65)
                self.assertEqual(len(attempts), 1 if cancel else 2)
                self.assertEqual(host.execute('SHOW lock_timeout').fetchone()['lock_timeout'], '5s')
                self.assertEqual(host.execute('SELECT count(*) AS n FROM patient_record_qa_runs WHERE general_run_id=%s', (self.run_id,)).fetchone()['n'], 0)

    def test_idle_host_read_keeps_receipts_uncommitted_until_caller_decides(self):
        with self.connection() as host, patch.object(catalog, 'get_conn', self.bounded_connection):
            self.assertEqual(host.info.transaction_status.name, 'IDLE')
            with material_connection_scope(host), budget_scope(RunBudget()):
                self.tools(host).dispatch('patient_record_overview', {})
            self.assertEqual(host.info.transaction_status.name, 'INTRANS')
            with self.connection() as other:
                self.assertEqual(other.execute('SELECT count(*) AS n FROM patient_record_qa_runs '
                    'WHERE general_run_id=%s',(self.run_id,)).fetchone()['n'], 0)
            host.rollback()

    def test_worker_persists_terminal_failure_even_with_cancel_or_expired_deadline(self):
        for scenario in ('cancel', 'deadline'):
            with self.subTest(scenario=scenario):
                with self.connection() as setup:
                    setup.execute("UPDATE general_runs SET status='queued',cancel_requested_at=NULL,ended_at=NULL WHERE run_id=%s",
                                  (self.run_id,))
                entered = threading.Event()
                def cancel():
                    if entered.wait(3):
                        time.sleep(.2)  # The worker is already inside the lock wait.
                        with self.connection() as conn:
                            conn.execute('UPDATE general_runs SET cancel_requested_at=NOW() WHERE run_id=%s', (self.run_id,))
                canceller = threading.Thread(target=cancel, daemon=True) if scenario=='cancel' else None
                def execute(*args, conn, **kwargs):
                    from app.services.deep_agent_tool_runtime_service import _general_run_cancel_requested
                    entered.set()
                    return self.run_synthetic_batches(conn,
                        cancelled=lambda: _general_run_cancel_requested(conn, self.run_id),
                        started_at=time.monotonic()-899.8 if scenario=='deadline' else None)[0]
                with self.connection() as blocker:
                    blocker.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE', (self.vid,))
                    if canceller:
                        canceller.start()
                    before = time.monotonic()
                    with patch.object(tasks, 'get_conn', self.connection), \
                         patch.object(tasks, '_execute_deep_agent', side_effect=execute):
                        tasks._run_task(self.run_id, {'runtime_mode':'deep_agent'}, self.version)
                    self.assertLess(time.monotonic()-before, .8 if scenario=='deadline' else 3)
                    if canceller:
                        canceller.join(4)
                        self.assertFalse(canceller.is_alive())
                with self.connection() as check:
                    row = check.execute('SELECT status,ended_at,error_text,cancel_requested_at FROM general_runs WHERE run_id=%s',
                                        (self.run_id,)).fetchone()
                    self.assertEqual(row['status'], 'failed')
                    self.assertIsNotNone(row['ended_at'])
                    self.assertIn('PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT', row['error_text'])
                    if scenario=='cancel':
                        self.assertIsNotNone(row['cancel_requested_at'])
