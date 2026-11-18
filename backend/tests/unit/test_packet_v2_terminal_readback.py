"""Terminal packet readback uses durable signed answers, never a model or DB write."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from contextlib import ExitStack, contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import patch
import json
import unittest
import psycopg

from fastapi import HTTPException
from tests.support.packet_v2 import version, frozen, snapshot, preparation, row, answer
from app.services import per_check_packet_service as packets, packet_v2_input as inputs
from app.services import packet_layered_evidence as layered, packet_v2_codec as codec
from app.services.check_items_contract import digest, validate_saved, declaration
from app.services.common_result_exit_service import verify_submission
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.patient_record_publish_service import version_fingerprint
from app.core.database import dumps_json, loads_json


class TerminalReadbackTests(unittest.TestCase):
    def setUp(self):
        self.conn = SimpleNamespace(commit=lambda: self.fail('readback committed'),
            rollback=lambda: self.fail('readback rolled back'))
        self.enterContext(patch('app.services.knowledge_source_projection_service._receipt_seal_secret',
            return_value=b'synthetic-terminal-readback-secret'))
        self.enterContext(patch('app.services.check_items_contract.authorize_source', return_value=None))
        self.revalidate = self.enterContext(patch('app.services.patient_record_run_context.revalidate', return_value=(None, {}, None)))
        self.v = version()
        domain_type = getattr(self, 'domain_type', 'SYNTHETIC')
        self.v['output_schema']['result_contract']['source_rows']['selections'][0]['data_types'] = [domain_type]
        self.v['skill_config']['material_plan']['fact_preparation']['source_sets'][0]['data_types'] = [domain_type]
        self.f = frozen(self.v)
        self.f['content_hash'] = version_fingerprint(self.v)
        self.f['packet_spec_hash'] = digest({k:v for k,v in self.f.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        self.f['snapshot_hash'] = digest({k:v for k,v in self.f.items() if k != 'snapshot_hash'})
        self.rows = [row(i) for i in range(1, 6)]
        for source_row in self.rows:
            source_row['data_type'] = domain_type
            source_row['raw_fields']['source_type'] = domain_type
        original = snapshot(self.rows, self.v)
        self.context = dict(general_run_id=self.f['run_id'], user_id='synthetic-owner',
            encounter_id='synthetic-encounter', version_id='synthetic-record', structure_id='synthetic-structure')
        self.enumeration = dict(objects={o['object_id']:dict(entry_id=o['object_id'], **{k:v for k,v in o.items() if k != 'object_id'})
            for o in original['objects']}, all_rows=self.rows, complete=True,
            identity=dict(kind='source_only', parse_run_id='synthetic-parse'), decisions=[], counts={})
        for obj in self.enumeration['objects'].values():
            obj['name'] = getattr(self, 'domain_label', '合成对象')
        self.p = preparation(self.rows)
        for material in self.p['materials']:
            if material['kind'] == 'source_row':
                material['text'] = domain_type + ':' + material['text']
                material['source']['end'] = len(material['text'])
        self.registry = packets.staged_registry(self.f['run_id'], [dict(source_ref=m['source']['source_ref'],
            start=m['source']['start'], end=m['source']['end'], text=m['text'], source=m['source'])
            for m in self.p['materials'] if m.get('source')])
        record_input = SimpleNamespace(conn=self.conn, context=self.context, registry=self.registry,
            delivery=SimpleNamespace(expected=self.enumeration['objects'], expected_complete=True),
            source_rows=True, source_enumeration=self.enumeration, version=dict(_packet_snapshot=self.f))
        self.host = TableRowAccumulator(run_id=self.f['run_id'], item_contract=declaration(self.v))
        self.host.bind_items(record_input, self.f['skill_version_id'])
        self.s = self.host.item_snapshot
        self.p['host_pairs'] = []
        cached = dict(coverage_hash=self.s['snapshot_hash'], preparation=self.p,
            windows=self.registry.export_delivery_windows())
        cached['hash'] = digest(cached)
        self.ledger = []
        plan = inputs.pages(self.f, self.s, dict(self.p, host_pairs={}), input_cap=self.f['capacity_contract']['input_budget'])
        for index, page in enumerate(plan['pages']):
            identity = dict(run_id=self.f['run_id'], version_id=self.f['skill_version_id'], page_index=index,
                packet_spec_hash=self.f['packet_spec_hash'], target_pairs_hash=digest(page['target_pairs']),
                object_generation=self.s['object_generation'])
            resource = dict(identity=identity, item_key=digest(identity), target_pairs=page['target_pairs'],
                request=page['request'], frozen=self.f, preparation=self.p, windows=cached['windows'],
                parent_coverage_hash=self.s['snapshot_hash'], version_snapshot_hash=self.f['snapshot_hash'])
            resource['packet_hash'] = digest(resource)
            item = dict(parent_run_id=self.f['run_id'], iteration_node_id=packets.NODE, item_index=index,
                profile='per_check_packet/v2', item_key=resource['item_key'], status='success' if index == 0 else 'running',
                attempt=1, frozen_input_json=dumps_json(resource), result_json=None, attempts_json='[]', error_code=None)
            acc = packets._v2_accumulator(self.conn, self.host, self.s, resource, None)
            acc.item_revalidate = lambda:None  # Synthetic fixture creation, before the run exists.
            acc.item_input.packet_request = page['request']
            acc.item_input.packet_requests[page['request']['request_id']] = page['request']
            layered.mark_sent(acc, page['request'], page['request']['messages'])
            targets = page['target_pairs'] if index == 0 else page['target_pairs'][:1]
            answers = []
            for oid,cid in targets:
                ref, material = next((ref,m) for ref,m in page['request']['manifest']['host_map'].items()
                    if m['kind'] == 'source_row' and oid in m['object_ids'])
                answers.append(answer(oid,cid,basis=[dict(ref=ref, role='object_original', quote=material['text'])]))
            response = dict(content=json.dumps(dict(items=answers), ensure_ascii=False), finish_reason='stop')
            checkpoint = packets._v2_response_checkpoint(item, resource, acc, page['request'], response, 0)
            item['attempts_json'] = dumps_json([dict(attempt=1, logical_calls=1,
                packet_responses=[dict(round=0, response=response, checkpoint=checkpoint)])])
            if index == 0:
                for raw in answers:
                    self.assertTrue(acc._append_items(codec.submission(raw, start_row=len(acc.item_rows)))['ok'])
                item['result_json'] = dumps_json(packets._v2_seal(item, resource, acc))
            self.ledger.append(item)
        identity = dict(preparation_hash=cached['hash'], coverage_hash=self.s['snapshot_hash'],
            version_snapshot_hash=self.f['snapshot_hash'], input_cap=self.f['capacity_contract']['input_budget'],
            page_hashes=[loads_json(i['frozen_input_json'], {})['packet_hash'] for i in self.ledger],
            blocked_hash=digest(plan['blocked_pairs']))
        identity['plan_hash'] = digest(identity)
        self.parent = dict(run_id=self.f['run_id'], skill_id=self.v['skill_id'], skill_version_id=self.f['skill_version_id'],
            user_id='synthetic-owner', status='failed', run_purpose='production_review', output='', output_object_json=None,
            created_at='2026-11-14T00:00:00+00:00',
            inputs_json=dumps_json(dict(record='synthetic-record')), error_text='stream_error', error_stage='execution',
            cancel_requested_at=None, skill_version_snapshot_json=dumps_json(dict(packet_execution=dict(mode='per_check_packet/v2'))),
            options_json=dumps_json(dict(_packet_execution=self.f, _packet_run_input_hash=digest(dict(record='synthetic-record')),
                _packet_v2_preparation=cached, _packet_v2_plan=identity, _packet_v2_blocked=plan['blocked_pairs'])))
        self.enterContext(patch.object(packets.store, 'packet_items', return_value=self.ledger))
        def bound_source_rows(conn, context, declaration, **kwargs):
            self.revalidate(conn, context)
            return self.enumeration, {}
        self.enterContext(patch('app.services.patient_record_snapshots.bound_source_rows', side_effect=bound_source_rows))
        self.enterContext(patch.object(packets, 'fetch_one', side_effect=self.fetch))
        self.enterContext(patch('app.services.packet_storage.fetch_one', side_effect=self.fetch))
        self.enterContext(patch.object(packets, 'execute', side_effect=AssertionError('readback wrote SQL')))

    def fetch(self, conn, sql, params=()):
        self.assertFalse(any(w in sql.upper() for w in ('UPDATE ', 'INSERT ', 'DELETE ', 'FOR UPDATE')))
        if 'FROM skill_versions' in sql:
            return self.v
        if 'FROM encounter_run_bindings' in sql:
            return dict(context_json=dumps_json(self.context))
        if 'FROM general_runs' in sql:
            return self.parent
        self.fail('unexpected read query: ' + sql)

    def project(self):
        return packets.project_terminal_v2_result(self.conn, self.parent)

    def test_shape_retry_uses_same_pairs_and_replays_both_signed_responses(self):
        from app.services import packet_v2_transport
        from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET, ToolLoopBudget

        seed = self.ledger[0]
        resource = loads_json(seed['frozen_input_json'], {})
        answer_rows = json.loads(loads_json(seed['attempts_json'], [])[-1]['packet_responses'][0]['response']['content'])['items']
        for replies, complete in (([{'response': {'items': answer_rows}}], True),
                ([{'answers': answer_rows}, answer_rows], True),
                ([{'answers': answer_rows}, {'answers': answer_rows}], False)):
            with self.subTest(attempts=len(replies), complete=complete):
                ledger_item = dict(seed, status='running', attempts_json='[]', result_json=None)
                history, sent = [], []
                def model(messages, tools, **kwargs):
                    ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(messages)
                    sent.append(deepcopy(messages))
                    return dict(content=json.dumps(replies[len(sent)-1]), finish_reason='stop')

                def save_attempt(conn, item, response, *, round_index, checkpoint):
                    history.append(dict(round=round_index, response=response, checkpoint=checkpoint))
                    ledger_item['attempts_json'] = dumps_json([dict(packet_responses=history)])

                def finish(conn, item, *, result, error_code):
                    ledger_item.update(status='success', result_json=dumps_json(result), error_code=error_code)

                conn = SimpleNamespace(commit=lambda:None, rollback=lambda:None)
                with ExitStack() as stack:
                    stack.enter_context(patch.object(packets, 'get_conn', return_value=nullcontext(conn)))
                    stack.enter_context(patch.object(packets, 'authority'))
                    stack.enter_context(patch.object(packet_v2_transport, 'check_stop'))
                    stack.enter_context(patch.object(packets.store, 'claim_packet', return_value=ledger_item))
                    stack.enter_context(patch.object(packets.store, 'packet_row', return_value=ledger_item))
                    stack.enter_context(patch.object(packets.store, 'begin_packet_call', side_effect=range(len(replies))))
                    stack.enter_context(patch.object(packets.store, 'save_packet_attempt', side_effect=save_attempt))
                    stack.enter_context(patch.object(packets.store, 'save_packet_progress', return_value=ledger_item))
                    stack.enter_context(patch.object(packets.store, 'finish_packet', side_effect=finish))
                    packets._execute_v2_page(ledger_item, self.host, self.s, ToolLoopBudget(SimpleNamespace()),
                        model, {})
                    restored, _ = packets._adopt_v2(conn, self.host, self.s, ledger_item)
                self.assertEqual(len(sent), len(replies))
                self.assertEqual([json.loads(r['response']['content']) for r in history], replies)
                if len(sent) == 2:
                    self.assertEqual(sent[0][1], sent[1][1])
                    self.assertIn('上次的检查答复结构不正确', sent[1][0]['content'])
                self.assertEqual(ledger_item['error_code'], None if complete else 'packet_answer_shape_invalid')
                self.assertEqual(set(restored), {tuple(p) for p in resource['target_pairs']} if complete else set())

    def test_failed_and_cancelled_recover_sealed_and_response_only_answers_without_writes(self):
        for status in ('failed', 'cancelled'):
            with self.subTest(status=status):
                self.parent['status'] = status
                before = deepcopy(self.parent)
                projected = self.project()
                self.assertEqual(self.parent, before)
                self.assertEqual(projected['status'], status)
                self.assertEqual(projected['error_text'], 'stream_error')
                report = loads_json(projected['output_object_json'], {})
                validate_saved(report)
                self.assertEqual((report['completion']['expected_pairs'], report['completion']['model_pairs'],
                    report['completion']['uncompleted_pairs']), (15,10,5))
                self.assertEqual(report['completion']['status'], 'partial')
                self.assertTrue(verify_submission(dict(output=projected['output'], output_object=report,
                    trace=loads_json(projected['trace_json'], {})), run_id=self.f['run_id'], version_id=self.f['skill_version_id'],
                    original_input=loads_json(self.parent['inputs_json'], {}), check_input=True))

    def test_other_statuses_and_existing_parent_output_are_untouched(self):
        for changes in (dict(status='running'), dict(status='success'), dict(output='saved'),
                dict(output_object_json='{}'), dict(output_object_json='{"items":[]}')):
            with self.subTest(changes=changes):
                self.parent.update(changes)
                before = deepcopy(self.parent)
                self.assertEqual(self.project(), before)
                self.parent.update(status='failed', output='', output_object_json=None)

    def test_signature_input_coverage_plan_and_version_drift_never_adopt(self):
        base_parent, base_ledger = deepcopy(self.parent), deepcopy(self.ledger)
        for kind in ('signature','input','coverage','plan','version'):
            with self.subTest(kind=kind):
                self.parent = deepcopy(base_parent)
                self.ledger[:] = deepcopy(base_ledger)
                if kind == 'signature':
                    history = loads_json(self.ledger[1]['attempts_json'], [])
                    history[0]['packet_responses'][0]['checkpoint']['submission']['trace']['result_submission']['seal'] = 'forged'
                    self.ledger[1]['attempts_json'] = dumps_json(history)
                elif kind == 'input': self.parent['inputs_json'] = '{}'
                else:
                    options = loads_json(self.parent['options_json'], {})
                    if kind == 'coverage': options['_packet_v2_preparation']['coverage_hash'] = 'other'
                    elif kind == 'plan': options['_packet_v2_plan']['page_hashes'] = []
                    else: options['_packet_execution']['content_hash'] = 'other'
                    self.parent['options_json'] = dumps_json(options)
                projected = self.project()
                if kind == 'signature':
                    self.assertEqual(loads_json(projected['output_object_json'], {})['completion']['model_pairs'], 9)
                else:
                    self.assertFalse(projected.get('output_object_json'))

    def test_revoked_record_or_citation_acl_never_adopts(self):
        self.revalidate.side_effect = HTTPException(403, 'access_denied')
        self.assertFalse(self.project().get('output_object_json'))
        self.revalidate.side_effect = None
        def citation_acl(source, ref, **kwargs):
            if ref == 'r4':
                raise ValueError('source_access_denied')
        with patch('app.services.check_items_contract.authorize_source', side_effect=citation_acl):
            report = loads_json(self.project()['output_object_json'], {})
            self.assertEqual(report['completion']['model_pairs'], 9)

    def test_seal_without_response_checkpoint_does_not_hide_valid_siblings(self):
        self.ledger[0]['attempts_json'] = '[]'
        report = loads_json(self.project()['output_object_json'], {})
        self.assertEqual(report['completion']['model_pairs'], 1)

    def test_record_access_revoked_after_a_qualified_page_blocks_the_whole_projection(self):
        original = packets._adopt_v2
        qualified_before_revocation = []
        def adopt(*args, **kwargs):
            saved, floor = original(*args, **kwargs)
            qualified_before_revocation.append(len(saved))
            self.revalidate.side_effect = HTTPException(403, 'access_denied')
            return saved, floor
        with patch.object(packets, '_adopt_v2', side_effect=adopt):
            projected = self.project()
        self.assertEqual(qualified_before_revocation, [9])
        self.assertIsNone(projected['output_object_json'])
        self.assertEqual(projected['output'], '')

    def test_mid_dispatch_connection_loss_then_readback_preserves_completed_page(self):
        from app.services.tool_loop_budget import ToolLoopBudget
        self.parent['status'] = 'running'
        self.parent['started_at'] = '2026-11-14T00:00:00+00:00'
        options = loads_json(self.parent['options_json'], {})
        options['_packet_parent_started_at'] = self.parent['started_at']
        self.parent['options_json'] = dumps_json(options)
        self.ledger[1].update(status='pending', attempt=0, attempts_json='[]')
        budget = ToolLoopBudget(SimpleNamespace())
        with patch.object(packets.store, 'executor_lock', return_value=nullcontext(True)), \
                patch('app.services.runtime_limits.freeze_packet_pool'), \
                patch.object(packets, 'dispatch_items', side_effect=psycopg.OperationalError('synthetic connection closed')), \
                patch('app.services.packet_v2_transport.check_stop'), \
                self.assertRaises(psycopg.OperationalError):
            packets._run_v2(self.host, self.v, budget=budget,
                call_model=lambda *a,**k:self.fail('unexpected model call'), kwargs={},
                original_input=loads_json(self.parent['inputs_json'], {}), progress=lambda **k:None)
        self.assertIsNone(self.parent['output_object_json'])
        self.parent['status'] = 'failed'
        projected = self.project()
        report = loads_json(projected['output_object_json'], {})
        self.assertEqual((report['completion']['model_pairs'], report['completion']['uncompleted_pairs']), (9,6))
        self.assertEqual(projected['status'], 'failed')

    def test_normal_execution_and_terminal_readback_share_report_assembly(self):
        from app.services.tool_loop_budget import ToolLoopBudget
        self.parent.update(status='running', started_at='2026-11-14T00:00:00+00:00')
        options = loads_json(self.parent['options_json'], {})
        options['_packet_parent_started_at'] = self.parent['started_at']
        self.parent['options_json'] = dumps_json(options)
        self.ledger[1]['status'] = 'success'
        with patch.object(packets.store, 'executor_lock', return_value=nullcontext(True)), \
                patch('app.services.runtime_limits.freeze_packet_pool'), \
                patch('app.services.packet_v2_progress.mark_stage'):
            executed = packets._run_v2(self.host, self.v, budget=ToolLoopBudget(SimpleNamespace()),
                call_model=lambda *a,**k:self.fail('unexpected model call'), kwargs={},
                original_input=loads_json(self.parent['inputs_json'], {}), progress=lambda **k:None)
        self.parent['status'] = 'failed'
        recovered = loads_json(self.project()['output_object_json'], {})
        for key in ('items', 'evidence_floor', 'packet_execution', 'preparation_coverage', 'scope_annotations'):
            self.assertEqual(recovered[key], executed['output_object'][key])

    def test_general_and_preview_readers_only_schedule_without_reconstructing(self):
        from app.services import general_task_service as tasks
        from app.services import packet_result_recovery_service as recovery
        from app.api.v1 import skill_test
        self.enterContext(patch.object(packets, 'project_terminal_v2_result', side_effect=AssertionError('GET rebuilt')))
        schedule = self.enterContext(patch.object(recovery, 'schedule_terminal_packet_recovery', return_value=True))
        self.enterContext(patch.object(recovery, '_connection', side_effect=AssertionError('GET opened another connection')))
        with patch.object(tasks, 'fetch_one', return_value=self.parent), \
                patch.object(tasks, 'list_general_run_events', return_value=[]):
            detail = tasks.get_general_task(self.conn, self.f['run_id'])
        self.assertIsNone(detail['output_object'])
        self.assertEqual(detail['status'], 'failed')
        self.assertFalse((detail.get('result_completion') or {}).get('can_claim_clear'))
        self.assertIn('正在保存', detail['warnings'][-1])
        self.parent['run_purpose'] = 'studio_eval'
        with patch.object(skill_test, 'fetch_one', return_value=self.parent), \
                patch('app.services.patient_record_run_access.bound_run_read_access', return_value=(True, None)), \
                patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='admin')), \
                patch('app.services.packet_v2_progress.read_progress', return_value=None), \
                patch('app.services.workflow_result_completion.project_saved', return_value=None):
            preview = skill_test._project_saved_version_preview(self.conn, self.f['run_id'],
                user_id='synthetic-owner', is_admin=False)
        self.assertEqual(preview['output_object'], detail['output_object'])
        self.assertEqual(preview['status'], 'failed')
        self.assertFalse((preview.get('result_completion') or {}).get('can_claim_clear'))
        self.assertEqual(schedule.call_count, 2)
        self.assertIn('正在保存', preview['warnings'][-1])

    def test_readback_enters_and_closes_the_existing_request_snapshot_session(self):
        from app.services import patient_record_bound_snapshot as bound
        sessions = []
        # Enable the actual capability, but keep source data synthetic. The
        # separate existing scaling suite verifies its xmin/stat/source gates.
        self.context['source_kind'] = 'mda_medcase'
        reader = self.enterContext(patch('app.services.patient_record_snapshots.bound_source_rows'))
        def source_rows(conn, context, declaration, **kwargs):
            self.assertIs(bound.active(), sessions[-1])
            self.assertFalse(sessions[-1].closed)
            if mode == 'denied':
                raise ValueError('synthetic_scope_changed')
            if mode == 'db_error':
                raise psycopg.OperationalError('synthetic connection closed')
            return self.enumeration, {}
        reader.side_effect = source_rows
        original = bound.reading_session
        @contextmanager
        def observed(context):
            with original(context) as session:
                sessions.append(session)
                yield session
        for mode in ('success', 'denied', 'db_error'):
            with self.subTest(mode=mode), patch.object(bound, 'reading_session', side_effect=observed):
                if mode == 'db_error':
                    with self.assertRaises(psycopg.OperationalError): self.project()
                else:
                    projected = self.project()
                    if mode == 'success':
                        self.assertEqual(loads_json(projected['output_object_json'], {})['completion']['model_pairs'], 10)
                    else:
                        self.assertIsNone(projected['output_object_json'])
                self.assertTrue(sessions[-1].closed)
                self.assertIsNone(bound.active())
        self.assertEqual(len(sessions), 3)

    def test_object_names_do_not_change_recovery_policy(self):
        for domain_type, label in (('MEDICATION', '合成用药'), ('CHARGE', '合成收费'), ('LABORATORY', '合成检验')):
            with self.subTest(label=label):
                case = TerminalReadbackTests()
                case.domain_label = label
                case.domain_type = domain_type
                try:
                    case.setUp()
                    report = loads_json(case.project()['output_object_json'], {})
                    self.assertEqual((report['completion']['model_pairs'], report['completion']['uncompleted_pairs']), (10,5))
                    self.assertTrue(all(i['object_name'] == label for i in report['items']))
                finally:
                    case.doCleanups()
