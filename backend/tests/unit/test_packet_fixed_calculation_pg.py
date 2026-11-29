"""Synthetic PostgreSQL integration using the real saved-version packet entry."""
from tests.support import test_env  # noqa: F401
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import general_task_service as tasks, per_check_packet_service as packets, packet_v2_input as inputs
from app.services.packet_v2_input import validate_manifest
from tests.support.packet_v2 import LOC, TEXT
from tests.unit import test_packet_source_fields_pg as fixtures, test_packet_v2_publish_proof_pg as publish_fixtures
from tests.unit.test_fixed_calculation import condition, expand, item, plan, rule, segment, select, slot, source_slot, summary


class FixedPacketPG(unittest.TestCase):
    setUpClass = classmethod(fixtures.SourceFieldsPG.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.SourceFieldsPG.tearDownClass.__func__)
    setUp = fixtures.SourceFieldsPG.setUp
    connection = fixtures.SourceFieldsPG.connection
    client = fixtures.SourceFieldsPG.client
    upload = fixtures.SourceFieldsPG.upload
    encounter = fixtures.SourceFieldsPG.encounter
    readable = fixtures.SourceFieldsPG.readable
    install_original = fixtures.SourceFieldsPG.install_original
    preview = fixtures.SourceFieldsPG.preview
    create_version = fixtures.SourceFieldsPG.create_version
    seed = fixtures.SourceFieldsPG.seed
    read = fixtures.SourceFieldsPG.read
    freeze = fixtures.SourceFieldsPG.freeze
    confirm = fixtures.SourceFieldsPG.confirm
    set_rows = fixtures.SourceFieldsPG.set_rows
    model = fixtures.SourceFieldsPG.model
    exercise = fixtures.SourceFieldsPG.exercise

    def configure_calculation(self, *, dose='0.5'):
        values = dict(drug_name='合成品种', route='A', order_start_date='2026-01-01', order_end_date='2026-01-02',
                      dose=dose, frequency='QD')
        text = '\n'.join(f'{k}：{values[v]}' for k, v in (
            ('药品名称','drug_name'),('给药途径','route'),('医嘱开始日期','order_start_date'),
            ('医嘱结束日期','order_end_date'),('剂量','dose'),('给药频次','frequency'))) + '\n备注：合成'
        self.set_rows(2, fields=values, text=text)
        prep = self.content['skill_config']['material_plan']['fact_preparation']
        prep.pop('scope_annotation', None)
        prep['source_sets'][0].pop('exact_names_ref', None)
        prep['source_sets'][0]['field_value_sets'] = {}
        src_id = prep['source_sets'][0]['id']
        slots = source_slot('rows', name=slot('drug_name'), kind=slot('data_source'),
                             start=slot('order_start_date','date',role='start'), end=slot('order_end_date','date',role='end'),
                             dose=slot('dose_number','decimal'), unit=slot('dose_unit','unit'),
                             freq=slot('frequency','coefficient'))
        slots['source_scope_ref'] = src_id
        declaration = plan(select(rule('target', condition('name','contains','合成'), category='合成'),
                                      name='selected'), expand('selected'), segment(),
                      summary(item('dose','segments','sum_daily',value_field='dose',unit='mg',
                                   coefficient_field='freq',coefficients={'QD':'1'}),groups=['category']),
                      sources=[slots])
        for delivered in declaration['deliveries']:
            delivered['check_ids'] = ['c2'] if delivered['projection']=='summary' else ['c1']
        declaration['author_rules'] = {'rule': dict(quote=TEXT, source_locator=LOC)}
        prep['calculation_plan'] = declaration
        self.content['skill_config']['packet_execution']['object_unit'] = 'calculation_segment'

    def test_read_prepare_adopt_recover(self):
        self.configure_calculation()
        original_model = self.model

        def provider(messages, tools, **kwargs):
            base = original_model(messages, tools, **kwargs)
            body = json.loads(messages[1]['content'])
            values = json.loads(base['content'])
            self.assertTrue(any(m['kind']=='calculation' for m in body['materials']))
            self.assertNotIn('rs_',messages[1]['content'])
            for entry in values['items']:
                if entry['check_id'] == 'c1':
                    proof = next(m for m in body['materials'] if m['kind']=='calculation'
                        and 'c1' in m['check_ids'] and 'daily_sources' in json.loads(m['text'])['result'])
                    entry['basis'].append(dict(ref=proof['ref'], role='calculation', quote=''))
            return dict(base,content=json.dumps(values, ensure_ascii=False))

        self.create_version()
        with patch.object(self,'model',side_effect=provider):
            parent, report, ledger = self.exercise(resume=True)
        self.assertEqual(len(ledger),1)
        self.assertEqual(report['completion']['model_pairs'],2)
        self.assertEqual(report['completion']['uncompleted_pairs'],1)
        self.assertEqual(report['completion']['expected_pairs'],3)
        skipped = next(r for r in report['items'] if r['check_id']=='c2')
        self.assertEqual(skipped['conclusion_code'],'not_checked')
        adopted = next(r for r in report['items'] if r['check_id']=='c1')
        self.assertTrue(any(b.get('calculation_result') for b in adopted['basis']))
        resource = json.loads(ledger[0]['frozen_input_json'])
        validate_manifest(resource['request']['manifest'])
        from io import BytesIO
        from openpyxl import load_workbook
        from app.services.table_review_export_service import check_items_workbook_bytes
        book = load_workbook(BytesIO(check_items_workbook_bytes(report, technical=False)))
        self.assertIn('计算结果', book.sheetnames)
        calculated = list(book['计算结果'].values)
        self.assertTrue(any(row[2]=='日期记录' for row in calculated[1:]))
        self.assertNotIn('rs_', str(calculated))
        self.assertFalse(any('日期记录' in str(row) for row in book['原文依据'].values))
        admission = json.loads(parent['options_json'])['_packet_v2_plan']['fixed_admission']
        self.assertEqual(admission['pages'], [resource['request']['capacity_receipt']])
        self.assertEqual(admission['estimated_calls'], 2)
        self.assertEqual(admission['coverage_hash'], report['coverage_snapshot']['snapshot_hash'])
        from app.services.skill_result_view_service import member_result_view, workspace_packet_view
        for projection in (member_result_view(report), workspace_packet_view({'output_object':report})):
            self.assertEqual(projection['completion']['expected_pairs'], 3)
            self.assertEqual(projection['preparation_coverage']['fixed_calculation'],
                             dict(pending_objects=1, pending_pairs=1))
            self.assertNotIn('required_sources', json.dumps(projection))
            self.assertNotIn('calculation_plan', json.dumps(projection))


    def test_cancel_before_and_after_page_plan_keeps_same_frozen_denominator(self):
        from app.services.general_run_lifecycle_service import request_cancel_intent

        self.configure_calculation()
        self.create_version()
        starting_requests = len(self.requests)

        def stop_during_projection(frozen, materials):
            if not stopped:
                with self.connection() as conn:
                    request_cancel_intent(conn, frozen['run_id'], source='user')
                stopped.append(True)
            return build_materials(frozen, materials)

        stopped = []
        build_materials = inputs._request_materials
        with patch.object(inputs, '_request_materials', side_effect=stop_during_projection):
            before, report, ledger = self.exercise()
        self.assertEqual(stopped, [True])
        self.assertEqual(len(self.requests), starting_requests)
        self.assertEqual(before['status'], 'cancelled')
        self.assertEqual(ledger, [])
        self.assertNotIn('_packet_v2_plan', json.loads(before['options_json']))
        self.assertEqual(report['completion']['uncompleted_pairs'], 3)
        self.assertEqual(report['preparation_coverage']['fixed_calculation']['gaps'][0]['check_id'], 'c2')
        self.check_terminal_projection(before, report, model_pairs=0)
        with self.connection() as conn:
            conn.execute("""UPDATE general_runs SET output=NULL,output_object_json=NULL,
                options_json=(options_json::jsonb - '_packet_v2_preparation')::text WHERE run_id=%s""", (before['run_id'],))
        read = self.http.get('/api/v1/skill-editor/previews/' + before['run_id'])
        self.assertEqual(read.status_code, 200, read.text)
        restored = read.json()['output_object']
        self.assertEqual(restored['completion']['expected_pairs'], 3)
        self.assertEqual(restored['completion']['uncompleted_pairs'], 3)
        self.assertEqual(restored['coverage_snapshot']['snapshot_hash'], report['coverage_snapshot']['snapshot_hash'])
        with self.connection() as conn:
            self.assertIsNone(conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',
                                          (before['run_id'],)).fetchone()['output_object_json'])

        self.mode = 'cancel_follow'
        after, report, ledger = self.exercise()
        self.assertEqual(after['status'], 'cancelled')
        self.assertEqual(len(ledger), 1)
        self.check_terminal_projection(after, report, model_pairs=1)

    def check_terminal_projection(self, parent, live, *, model_pairs):
        transient = {**parent, 'output': None, 'output_object_json': None}
        with self.connection() as conn:
            restored = packets.project_terminal_v2_result(conn, transient)
        report = json.loads(restored['output_object_json'])
        self.assertEqual(report['completion']['expected_pairs'], 3)
        self.assertEqual(report['completion']['model_pairs'], model_pairs)
        self.assertEqual(report['completion']['uncompleted_pairs'], 3-model_pairs)
        self.assertEqual(report['coverage_snapshot']['snapshot_hash'], live['coverage_snapshot']['snapshot_hash'])
        self.assertEqual(report['preparation_coverage']['fixed_calculation'],
                         live['preparation_coverage']['fixed_calculation'])
        stale = json.loads(parent['options_json'])
        stale['_packet_fixed_coverage'] = 'changed'
        with self.connection() as conn:
            rejected = packets.project_terminal_v2_result(conn, {**transient, 'options_json':json.dumps(stale)})
        self.assertIsNone(rejected['output_object_json'])

    def test_pending_catalog_blocks_member_on_normal_create_or_launch(self):
        self.configure_calculation()
        self.create_version()
        from app.schemas.auth import CurrentUser
        from app.api.deps import get_current_user
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
        # The fixture's HTTP dependency follows the same actor as the ACL row.
        self.http.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            self.owner, 'member', 'fixture', 'fixture', 'standard')
        with patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('provider must not run')):
            denied = self.preview(self.version_id)
        self.assertGreaterEqual(denied.status_code, 400)

    def test_preflight_limit_stops_before_any_model_dispatch(self):
        self.configure_calculation()
        self.create_version()
        with patch('app.services.packet_capacity.FIXED_INPUT_LIMIT', 1):
            parent, report, ledger = self.exercise()
        self.assertEqual(self.requests, [])
        self.assertEqual(ledger, [])
        self.assertEqual(report['completion']['expected_pairs'], 3)
        self.assertEqual(report['completion']['uncompleted_pairs'], 3)
        self.assertEqual(report['completion']['stop_reason'], 'packet_fixed_preflight_capacity')
        self.assertNotIn('_packet_v2_plan', json.loads(parent['options_json']))

    def test_atomic_parent_reservations_include_first_followup_and_transport_retries(self):
        from app.services import runtime_limits
        from app.services.packet_v2_capacity import count_request, payload_for
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        self.configure_calculation()
        self.create_version()
        parent, _, _ = self.exercise()
        frozen = json.loads(parent['options_json'])['_packet_execution']
        target = SimpleNamespace(source_context={'general_run_id':parent['run_id']})
        for body_chars, expected in ((100, 10), (80_000, 3)):
            with self.subTest(body_chars=body_chars):
                # Different payloads model independent pages and a within-page repair.
                attempts = [([dict(role='system', content='synthetic'),
                    dict(role='user', content=str(i) + 'z' * body_chars)], f'synthetic-attempt-{i}')
                    for i in range(12)]

                def reserve(entry, barrier):
                    messages, attempt = entry
                    count = count_request(frozen, messages)
                    barrier.wait(timeout=15)
                    try:
                        reservation = runtime_limits.reserve_packet_attempt(
                            target, payload_for(frozen, messages), attempt, count_receipt=count)
                    except ToolLoopBudgetExceeded as exc:
                        self.assertEqual(exc.reason, 'packet_fixed_attempt_capacity')
                        return False
                    # Even an explicitly rejected transport charged input before it sent.
                    runtime_limits.settle_packet_attempt(reservation, outcome='rejected')
                    return True

                # Reuse the isolated test run, with a pristine persisted pool per case.
                with self.connection() as conn:
                    conn.execute("""UPDATE general_runs SET options_json=jsonb_set(
                        options_json::jsonb,'{_runtime_input_pool,packet_attempts}','{}')::text
                        WHERE run_id=%s""", (parent['run_id'],))
                with patch('app.core.database.get_conn', self.connection):
                    with ThreadPoolExecutor(max_workers=2) as workers:
                        admitted = []
                        for start in range(0, len(attempts), 2):
                            barrier = Barrier(2)
                            pair = [workers.submit(reserve, entry, barrier) for entry in attempts[start:start+2]]
                            admitted.extend(future.result(timeout=15) for future in pair)
                self.assertEqual(sum(admitted), expected)
                with self.connection() as conn:
                    row = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',
                                       (parent['run_id'],)).fetchone()
                options = json.loads(row['options_json'])
                charged = options['_runtime_input_pool']['packet_attempts']
                self.assertEqual(len(charged), expected)
                self.assertLessEqual(sum(a['count_receipt']['input_upper_tokens'] for a in charged.values()), 300_000)


    def test_publish_proof_replays_exact_source_and_requires_each_sent_request_hash(self):
        from app.llm.registry_runtime import request_hash
        from app.services.packet_v2_capacity import payload_for
        from app.services.patient_record_publish_service import trial_proof

        self.configure_calculation(dose='0.5 mg')
        self.create_version()
        self.parent, report, ledger = self.exercise()
        self.rid = self.parent['run_id']
        self.assertEqual(report['completion']['status'], 'complete')
        page, = ledger
        resource = json.loads(page['frozen_input_json'])
        exact_hash = request_hash(payload_for(resource['frozen'], resource['request']['messages']))
        with self.connection() as conn:
            self.assertFalse(packets.real_trial_audits(conn, self.parent))
            publish_fixtures.PacketV2PublishProofPG.add_audit(self, conn, page)
            self.assertFalse(packets.real_trial_audits(conn, self.parent))
            conn.execute('UPDATE llm_call_audit SET request_hash=%s WHERE run_id=%s', (exact_hash, self.rid))
            self.assertTrue(packets.real_trial_audits(conn, self.parent))
            _, proof = trial_proof(conn, self.sid, self.version_id, self.rid, lock=False)
            fixed = report['coverage_snapshot']['fixed_calculation']
            self.assertEqual({key:proof[key] for key in ('plan_hash','receipt_hash')},
                             {key:fixed[key] for key in ('plan_hash','receipt_hash')})
