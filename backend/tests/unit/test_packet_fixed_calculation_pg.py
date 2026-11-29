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

    def test_calculation_export_without_model_citation_and_live_record_revocation(self):
        from io import BytesIO
        from urllib.parse import parse_qs, urlparse
        from openpyxl import load_workbook
        from app.api.v1.skill_runs import router
        from app.services.skill_result_view_service import member_result_view

        self.configure_calculation(dose='0.5 mg')
        self.create_version()
        parent, report, _ = self.exercise()
        self.assertFalse(any(basis['role'] == 'calculation' for item in report['items'] for basis in item['basis']))
        calculation = member_result_view(report)['calculation_segments']
        obj, = calculation['objects']
        summary = next(output['value'] for output in obj['outputs'] if output['value'].get('items'))
        original_urls = [obj['member_urls'][i] for i in summary['daily_member_indices']['2026-01-01']]
        self.assertEqual(len(set(original_urls)), 2)
        self.assertNotIn('rs_', json.dumps(calculation))
        client = self.client(self.owner)
        client.app.include_router(router, prefix='/api/v1')
        run_url = '/api/v1/skill-runs/' + parent['run_id']
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s", (parent['run_id'],))
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
            conn.execute("UPDATE users SET department='fixture-shared' WHERE user_id IN (%s,%s)",
                         (self.owner, self.other))
            conn.execute("UPDATE encounter_versions SET uploaded_by=%s WHERE version_id=%s", (self.other, self.vid))
        response = client.get(run_url)
        self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else '')
        self.assertEqual(response.json()['data']['analysis_result']['patient_record_report_view']['calculation_segments'],
                         calculation)
        exported = client.get(run_url + '/result-view/export')
        self.assertEqual(exported.status_code, 200, exported.text if exported.status_code != 200 else '')
        rows = list(load_workbook(BytesIO(exported.content))['计算结果'].values)
        dose = next(row for row in rows if row[2:4] == ('逐日剂量', '2026-01-01'))
        self.assertEqual(dose[4:6], ('1', 'mg'))
        self.assertEqual(dose[6].splitlines(), original_urls)
        self.assertNotIn('rs_', str(rows))
        for url in original_urls:
            loc = {key: values[0] for key, values in parse_qs(urlparse(url).query).items()}
            detail = f"/api/v1/patient-records/versions/{loc['version']}/snapshot/details/{loc['detail']}"
            self.assertEqual(client.get(detail, params={'parse_run_id': loc['parse']}).status_code, 200)
        with self.connection() as conn:
            conn.execute("UPDATE users SET department='fixture-revoked' WHERE user_id=%s", (self.owner,))
        self.assertEqual(client.get(run_url).status_code, 403)
        self.assertEqual(client.get(run_url + '/result-view/export').status_code, 403)
        self.assertIn(client.get(detail, params={'parse_run_id':loc['parse']}).status_code, (403, 404))

    def test_zero_segment_report_keeps_scoped_original_name_and_rule(self):
        self.configure_calculation(dose='0.5 mg')
        select_step = self.content['skill_config']['material_plan']['fact_preparation']['calculation_plan']['steps'][0]
        select_step['params']['rules'][0]['all_of'] = [condition('name', 'eq', '合成')]
        self.create_version()
        _, report, ledger = self.exercise()
        self.assertFalse(ledger)
        from app.services.skill_result_view_service import member_result_view, workspace_packet_view
        for view in (member_result_view(report), workspace_packet_view({'output_object': report})):
            calculation = view['calculation_segments']
            self.assertEqual(calculation['objects'], [])
            scope = calculation['empty_scope']
            self.assertEqual(scope['counts'], dict(include=0, exclude=2, pending=0))
            self.assertEqual(scope['examples'][0]['name'], '合成品种')
            self.assertEqual(scope['examples'][0]['matched'], [])
            self.assertEqual(scope['rules'][0]['conditions'], [dict(field='name', op='eq', value='合成')])
            self.assertNotIn('rs_', json.dumps(calculation))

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

    def test_implicit_entire_input_narrative_rejected_at_declaration(self):
        from app.services.per_check_packet_contract import validate_packet_declaration

        self.configure_calculation()
        checks = self.content['output_schema']['result_contract']['checks']
        checks[0]['input_scope']['fields'] = [
            dict(field_key='body', scope='context', record_source={'mode': 'entire_input'})]
        with self.assertRaisesRegex(ValueError, 'packet_fixed_calculation_narrative_unsupported'):
            validate_packet_declaration(self.content)

    def test_summary_operands_are_visible_in_member_view_and_both_exports(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from app.services.batch_check_export_service import workbook_bytes
        from app.services.batch_check_service import project_item
        from app.services.skill_result_view_service import member_result_view, workspace_packet_view
        from app.services.table_review_export_service import check_items_workbook_bytes

        self.configure_calculation(dose='0.5 mg')
        base_model = self.model

        def provider(messages, tools, **kwargs):
            base = base_model(messages, tools, **kwargs)
            body = json.loads(messages[1]['content'])
            answer = json.loads(base['content'])
            summary_ref = next(m['ref'] for m in body['materials'] if m['kind'] == 'calculation'
                               and 'items' in json.loads(m['text'])['result'])
            for entry in answer['items']:
                if entry['check_id'] == 'c2':
                    entry['basis'].append(dict(ref=summary_ref, role='calculation', quote=''))
            return dict(base, content=json.dumps(answer, ensure_ascii=False))

        self.create_version()
        with patch.object(self, 'model', side_effect=provider):
            parent, report, _ = self.exercise()
        expected = set()
        for view in (member_result_view(report), workspace_packet_view({'output_object': report})):
            item = next(i for i in view['items'] if i['check_id'] == 'c2')
            calc = next(b for b in item['basis'] if b['role'] == 'calculation')
            self.assertEqual(calc['calculation_result']['items']['dose']['value'], '2')
            dose_pieces = [b for b in calc['calculation_witnesses'] if b['quote'] == '0.5']
            self.assertEqual(len({b['unit_id'] for b in dose_pieces}), 2)
            self.assertTrue(all(b['end'] - b['start'] == 3 for b in dose_pieces))
            expected = {f"{b['unit_id']}:{b['start']}–{b['end']}" for b in dose_pieces}

        projected = project_item(dict(item_index=0, child_run_id=parent['run_id'], status='success',
            **report['encounter_ref']), parent, report)
        batch = dict(items=[projected], counts={}, status='success', unfinished=False)
        for content, prefix in ((check_items_workbook_bytes(report, technical=False), ''),
                                (workbook_bytes(batch, technical=False), '1-')):
            book = load_workbook(BytesIO(content))
            self.assertIn(prefix + '计算结果', book.sheetnames)
            rows = list(book[prefix + '原文依据'].values)
            columns = {key: i for i, key in enumerate(rows[0])}
            self.assertEqual({row[columns['来源位置']] for row in rows[1:] if row[columns['原文']] == '0.5'},
                             expected)

    def test_worker_rejects_drift_before_recording_start_and_keeps_bound_hash(self):
        from app.services.check_items_contract import digest

        self.configure_calculation()
        self.create_version()
        payload = dict(skill_id=self.sid, general_input=dict(encounter=dict(encounter_id=self.eid, version_id=self.vid)))
        with self.connection() as conn, patch.object(tasks, '_assert_skill_active_published'), \
                patch.object(tasks, 'resolve_runtime_policy',
                             return_value=dict(can_run=True, skill=self.skill, version=self.version)), \
                patch('app.services.runtime_capability_catalog_service.assert_packet_v2_catalog_selection',
                      return_value=True):
            queued = tasks._create_general_task_internal(conn, payload, user_id=self.owner, is_admin=True,
                skill_version_id=self.version_id, defer_execution=True)
            rid = queued['run_id']
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
            bound_hash = json.loads(row['options_json'])['_packet_run_input_hash']
            original = json.loads(row['inputs_json'])
            self.assertEqual(bound_hash, digest(original))
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                         (json.dumps(dict(original, input_text='已变化')), rid))
            conn.commit()
        with patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('provider must not run')) as model:
            tasks._run_task(rid, payload, self.version)
        model.assert_not_called()
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
        self.assertEqual(row['status'], 'failed')
        self.assertEqual(row['error_text'], 'packet_run_input_drift')
        self.assertIsNone(row['started_at'])
        options = json.loads(row['options_json'])
        self.assertEqual(options['_packet_run_input_hash'], bound_hash)
        self.assertNotIn('_packet_parent_started_at', options)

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
