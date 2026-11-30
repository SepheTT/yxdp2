"""Actual HIS/API/packet ledger/rebuild in a private PG schema, no model network."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import json
import os
import unittest

from tests.support.packet_v2 import version, ROUTE, CAPACITY
from tests.support.his_snapshot import SnapshotPGBase
from tests.unit import test_per_check_packet_pg as fixture
from tests.unit import test_his_snapshot_reading_pg as reading
from app.services import per_check_packet_service as packets, general_task_service as tasks
from app.services import workflow_v2_iteration_store as store
from app.services.check_items_contract import validate_saved
from app.services.common_result_exit_service import verify_submission


class PacketV2PG(unittest.TestCase):
    setUpClass=classmethod(fixture.PacketPG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.PacketPG.tearDownClass.__func__)
    connection=fixture.PacketPG.connection
    client=fixture.PacketPG.client
    upload=fixture.PacketPG.upload
    encounter=fixture.PacketPG.encounter
    readable=fixture.PacketPG.readable
    install_original=fixture.PacketPG.install_original
    preview=fixture.PacketPG.preview
    create_version=fixture.PacketPG.create_version
    seed=SnapshotPGBase.seed
    read=reading.SnapshotReadingPGTests.read
    freeze=reading.SnapshotReadingPGTests.freeze
    confirm=reading.SnapshotReadingPGTests.confirm

    def setUp(self):
        fixture.PacketPG.setUp(self)
        self.mode=None;self.requests=[]
        target=SimpleNamespace(**ROUTE, model_capacity=deepcopy(CAPACITY))
        self.enterContext(patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=target))
        self.source=self.seed(body='合成原行，字段均为测试值。')
        self.set_rows(5)
        v=version()
        v['input_schema']=deepcopy(self.content['input_schema'])
        self.content.update({k:deepcopy(v[k]) for k in ('skill_config','output_schema','logic_notes')})
        self.content['skill_config']['packet_runtime']['concurrency']=1
        self.content['output_schema']['result_contract']['source_rows']['selections'][0]['data_types']=['MEDICATION']
        self.content['skill_config']['material_plan']['fact_preparation']['source_sets'][0]['data_types']=['MEDICATION']
        self.create_version()

    def set_rows(self,n,*,data_source='LONGTERM_ORDER',data_type='MEDICATION',fields=None,text='合成原行'):
        with self.connection() as conn:
            conn.execute('DELETE FROM mda_medcase_data WHERE mcid=%s',(self.source,))
            for i in range(n):
                values=dict(name='甲',date='2026-01-01',kind='x',amount=i+1)
                values.update(fields or {})
                conn.execute('''INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json,visit_date)
                    VALUES(%s,%s,%s,%s,%s,%s::jsonb,'2026-01-01')''',
                    (uuid4().hex,self.source,data_source,data_type,text+' '+str(i+1),json.dumps(values)))
        record=self.freeze(self.read(self.source));self.vid=record['version_id'];self.eid=self.confirm(self.vid)

    def model(self,messages,tools,**kwargs):
        from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
        self.assertEqual(tools,[]);self.assertFalse(kwargs['force_tool'])
        self.assertEqual(kwargs['packet_v2_snapshot']['runtime_config']['temperature'],.3)
        budget=ACTIVE_TOOL_LOOP_BUDGET.get();budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
        body=json.loads(messages[1]['content'])
        pairs=[(t['object_id'],c['check_id']) for t in body['targets'] for c in t['checks']]
        self.requests.append(deepcopy(pairs))
        if self.mode == 'budget' and len(self.requests) == 2:
            from app.services.tool_loop_budget import ToolLoopBudgetExceeded
            raise ToolLoopBudgetExceeded('total_token_cap')
        if self.mode in ('cancel_follow','fail_follow') and len(self.requests)==2:
            if self.mode=='cancel_follow':
                with self.connection() as conn:
                    conn.execute('UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s',(kwargs['source_context']['general_run_id'],))
                raise InterruptedError('cancelled')
            raise RuntimeError('synthetic_followup_failure')
        if self.mode=='invalid':return dict(content='{"items":[',finish_reason='stop')
        if self.mode=='truncated':return dict(content='{"items":[]}',finish_reason='length')
        if self.mode=='missing':return dict(content='{"items":[]}',finish_reason='stop')
        if self.mode in ('cancel_follow','fail_follow','partial') and len(self.requests)==1:pairs=pairs[:1]
        originals=body['target_materials']
        answers=[]
        for oid,cid in pairs:
            material=next(m for m in originals if oid in m['object_ids'])
            if self.mode == 'gate_contract':
                rule=next(m for m in body['materials'] if m['kind']=='local_rule' and cid in m['check_ids'])
                answers.append(dict(object_id=oid,check_id=cid,label='issue',scope_code='applicable',reason='合成结论',recommendation='',
                    basis=[dict(ref=material['ref'],role='object_original',quote=material['text']),
                        dict(ref=rule['ref'],role='reference_original',quote=rule['text'])]))
                continue
            answers.append(dict(object_id=oid,check_id=cid,label='正常',scope_code='applicable',reason='合成结论',recommendation='',
                basis=[dict(ref=material['ref'],role='object_original',quote=material['text'])]))
        return dict(content=json.dumps({'items':answers},ensure_ascii=False),finish_reason='stop',usage=dict(prompt_tokens=100,completion_tokens=100))

    def exercise(self,resume=False):
        with patch('app.services.patient_record_medication_tool.material_list',side_effect=AssertionError('classification projection forbidden')), \
             patch.object(tasks,'_call_llm_with_tools',side_effect=self.model):
            response=self.preview(self.version_id)
            self.assertEqual(response.status_code,200,response.text)
            rid=response.headers['X-Run-Id']
            with self.connection() as conn:
                parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
                report=json.loads(parent['output_object_json'] or '{}')
                self.assertIn('items',report,parent.get('error_text'))
                validate_saved(report)
                ledger=store.packet_items(conn,rid)
            if resume:
                calls=len(self.requests)
                with self.connection() as conn,patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)):
                    packets.continue_parent(conn,rid,user_id=self.owner)
                self.assertEqual(len(self.requests),calls)
                with self.connection() as conn:parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
                report=json.loads(parent['output_object_json'])
            return parent,report,ledger

    def test_real_his_to_page_ledger_report_readback_and_resume(self):
        with patch('app.services.patient_record_models.resolve_skill_run_model',side_effect=AssertionError('v2 must not inherit ordinary record route')):
            parent,report,ledger=self.exercise(resume=True)
        self.assertEqual(len(ledger),2)
        self.assertEqual(report['completion']['expected_pairs'],15)
        self.assertEqual(report['completion']['model_pairs'],15)
        self.assertEqual(report['completion']['uncompleted_pairs'],0)
        self.assertEqual(report['packet_execution']['expected_packets'],2)
        self.assertEqual([len(r) for r in self.requests],[9,6])
        self.assertTrue(all(i['policy_notice'] for i in report['items']))
        for page in ledger:
            saved=json.loads(page['result_json']);resource=json.loads(page['frozen_input_json'])
            self.assertTrue(verify_submission(saved['submission'],run_id=parent['run_id'],version_id=self.version_id,
                original_input=packets.packet_seal_input(page,resource),check_input=True))
        detail=self.http.get('/api/v1/skill-editor/previews/'+parent['run_id'])
        self.assertEqual(detail.status_code,200,detail.text)
        output=detail.json()['output_object']
        self.assertEqual(output['completion'],report['completion'])
        self.assertEqual(output['items'],report['items'])

    def test_explicit_continue_accepts_a_new_preview_stop_not_the_previous_one(self):
        from app.api.v1.skill_test import _cancel_saved_version_preview_run
        from app.services.general_run_cancel_service import intent_requested
        from app.services.packet_v2_transport import check_stop

        parent, _, _ = self.exercise()
        run_id = parent['run_id']
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='queued' WHERE run_id=%s", (run_id,))
            conn.commit()
            stopped = _cancel_saved_version_preview_run(conn, run_id, user_id=self.owner, is_admin=True)
            self.assertEqual(stopped['status'], 'cancelled')
            self.assertTrue(intent_requested(conn, run_id))
            with patch.object(tasks._EXECUTOR, 'submit') as submit:
                continued = packets.continue_parent(conn, run_id, user_id=self.owner)
            self.assertEqual(continued['status'], 'queued')
            submit.assert_called_once()
            check_stop(conn, run_id)

        with self.connection() as host, self.connection() as stop:
            host.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
            requested = _cancel_saved_version_preview_run(stop, run_id, user_id=self.owner, is_admin=True)
            self.assertTrue(requested['cancel_requested'])
            self.assertFalse(requested['cancelled'])
            with self.assertRaisesRegex(InterruptedError, 'cancelled'):
                check_stop(host, run_id)

    def test_reference_package_partial_delivery_and_same_version_replay(self):
        from app.services.skill_result_view_service import workspace_packet_view
        from tests.support.packet_v2 import LOC
        from tests.unit.test_reference_data_tools import label_package

        self.set_rows(1, fields={'name': '合成药片'})
        self.content['tool_runtime_tools'] = ['read_drug_label']
        preparation = self.content['skill_config']['material_plan']['fact_preparation']
        preparation['reference_lookups'] = [dict(id='lookup-1', adapter='drug-label', matching_policy='exact/v1',
            field_bindings={'name': 'name'}, sections=['适应症', '用法用量', '禁忌'], check_ids=['c1'],
            standalone_check_ids=['c1'], source_locator=LOC)]
        self.create_version()
        capacity = deepcopy(CAPACITY)
        capacity.update(accepted_input_tokens=98304, effective_input_tokens=98304)
        capacity['packet_v2'].update(context_window_tokens=131072, engineering_input_cap=98304)
        self.enterContext(patch('app.services.llm_registry_service.resolve_provider_for_model_name',
            return_value=SimpleNamespace(**ROUTE, model_capacity=capacity)))
        requests = []
        reply = self.model

        def response(messages, tools, **kwargs):
            result = reply(messages, tools, **kwargs)
            body = json.loads(messages[1]['content'])
            requests.append(body)
            standard = next(m for m in body['materials'] if m['kind'] == 'reference')
            rows = json.loads(result['content'])['items']
            item = next(r for r in rows if r['check_id'] == 'c1')
            item['basis'].append(dict(ref=standard['ref'], role='reference_original', quote=standard['text']))
            return dict(result, content=json.dumps({'items': rows}, ensure_ascii=False))

        self.model = response
        with TemporaryDirectory() as first, TemporaryDirectory() as second:
            initial = label_package(Path(first), dose_text='原' * 5000)
            replacement = label_package(Path(second), dose_text='修改后的合成原文')
            with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(initial), 'CHECK_RUNNER_LABEL_PACKAGE': ''}):
                parent, report, _ = self.exercise()
            run_id = parent['run_id']
            checks = {c['check_id']: c for t in requests[0]['targets'] for c in t['checks']}
            self.assertEqual(checks['c1']['reference_gaps'][0]['sections_missing'], ['用法用量', '禁忌'])
            self.assertNotIn('reference_gaps', checks['c2'])
            self.assertEqual(report['items'][0]['adoption_status'], 'adopted')
            self.assertEqual(report['items'][0]['conclusion_code'], 'no_concern')

            with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(replacement), 'CHECK_RUNNER_LABEL_PACKAGE': ''}):
                detail = self.http.get('/api/v1/skill-editor/previews/' + run_id)
                self.assertEqual(detail.status_code, 200, detail.text)
                self.assertEqual(detail.json()['output_object']['items'][0]['adoption_status'], 'adopted')
                projected = workspace_packet_view(detail.json())
                self.assertEqual(projected['items'][0]['conclusion_code'], 'no_concern')
                lookup, = projected['preparation_coverage']['reference_lookups']
                self.assertEqual(lookup['check_ids'], ['c1'])
                gap, = lookup['identities']
                self.assertEqual(gap['sections_missing'], ['用法用量', '禁忌'])
                self.assertEqual(gap['object_ids'], [projected['items'][0]['object_id']])
                self.assertIn('未取得章节：禁忌', gap['notice'])
                self.assertTrue(gap['review_entry']['href'])
                with self.connection() as conn, patch.object(tasks._EXECUTOR, 'submit', side_effect=lambda fn, *a: fn(*a)):
                    packets.continue_parent(conn, run_id, user_id=self.owner)
                with self.connection() as conn:
                    current = conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                rebuilt = json.loads(current['output_object_json'])
                validate_saved(rebuilt)
                items = {i['check_id']: i for i in rebuilt['items']}
                self.assertEqual(items['c1']['adoption_status'], 'rejected')
                self.assertEqual(items['c1']['conclusion_code'], 'not_checked')
                self.assertEqual(items['c2']['adoption_status'], 'adopted')
            self.assertEqual(len(requests), 1)

    def test_old_invalid_reference_declaration_does_not_block_other_checks_at_launch(self):
        from tests.support.packet_v2 import LOC

        self.set_rows(1, fields={'name': '合成药片'})
        self.content['tool_runtime_tools'] = ['read_drug_label']
        preparation = self.content['skill_config']['material_plan']['fact_preparation']
        declaration = dict(id='lookup-1', adapter='drug-label', matching_policy='exact/v1',
            field_bindings={'name': 'name'}, sections=['用法用量'], check_ids=['c1'],
            standalone_check_ids=[], source_locator=LOC)
        preparation['reference_lookups'] = [declaration]
        self.create_version()
        declaration.update(field_bindings={'route': 'name'}, sections=['不存在的章节'])
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET skill_config_json=%s WHERE skill_version_id=%s',
                         (json.dumps(self.content['skill_config']), self.version_id))
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': '', 'CHECK_RUNNER_LABEL_PACKAGE': ''}):
            _, report, _ = self.exercise()
        items = {i['check_id']: i for i in report['items']}
        self.assertEqual(items['c1']['conclusion_code'], 'not_checked')
        self.assertEqual(items['c2']['adoption_status'], 'adopted')
        note = report['preparation_coverage']['reference_lookups'][0]['identities'][0]
        self.assertEqual(note['reasons'], ['reference_lookup_declaration_invalid'])
        self.assertEqual([cid for call in self.requests for _, cid in call], ['c2', 'c3'])

    def test_studio_preview_continue_checks_catalog_for_member_owner(self):
        from fastapi import HTTPException

        parent, _, _ = self.exercise()
        run_id = parent['run_id']
        self.assertEqual(parent['run_purpose'], 'studio_eval')
        with self.connection() as conn, patch.object(tasks._EXECUTOR, 'submit') as submit, \
                patch('app.services.runtime_capability_catalog_service.assert_packet_v2_catalog_selection',
                      autospec=True) as select:
            self.assertEqual(packets.continue_parent(conn, run_id, user_id=self.owner)['status'], 'queued')
            select.assert_not_called()
            submit.assert_called_once()
            submit.reset_mock()

            conn.execute("UPDATE general_runs SET status='cancelled' WHERE run_id=%s", (run_id,))
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
            conn.commit()
            select.return_value = True
            with self.assertRaises(HTTPException) as non_owner:
                packets.continue_parent(conn, run_id, user_id=self.other)
            self.assertEqual((non_owner.exception.status_code, non_owner.exception.detail),
                             (403, 'PACKET_PARENT_ACCESS_DENIED'))
            select.assert_not_called()

            for refusal in (False, ValueError('packet_v2_capability_unavailable:guarantee.per_check_packet')):
                with self.subTest(refusal=refusal):
                    select.return_value = False
                    select.side_effect = refusal if isinstance(refusal, ValueError) else None
                    with self.assertRaises(HTTPException) as denied:
                        packets.continue_parent(conn, run_id, user_id=self.owner)
                    self.assertEqual((denied.exception.status_code, denied.exception.detail),
                                     (403, 'PACKET_ADMIN_TRIAL_REQUIRED'))
            submit.assert_not_called()
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s',
                                          (run_id,)).fetchone()['status'], 'cancelled')

            select.reset_mock()
            select.side_effect = None
            select.return_value = True
            self.assertEqual(packets.continue_parent(conn, run_id, user_id=self.owner)['status'], 'queued')
            select.assert_called_once_with(json.loads(self.version['skill_config_json']))
            submit.assert_called_once()

    def test_tolerant_duplicates_and_extra_basis_fields_survive_signed_checkpoint_rebuild(self):
        from app.services.packet_v2_contract import OUTPUT_PARSE_POLICY
        self.set_rows(2)
        original = self.model
        def model(*args, **kwargs):
            response = original(*args, **kwargs)
            body = json.loads(response['content'])
            body['items'][1]['basis'][0]['comment'] = '合成备注'
            wire = json.dumps(body,ensure_ascii=False)
            quote = '"quote": ' + json.dumps(body['items'][0]['basis'][0]['quote'],ensure_ascii=False)
            response['content'] = wire.replace(quote,quote+', '+quote,1)
            return response
        with patch.object(self,'model',side_effect=model):
            parent,report,ledger = self.exercise(resume=True)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(report['completion']['model_pairs'],6)
        self.assertEqual(report['coverage_snapshot']['packet_v2']['output_parse_policy'],OUTPUT_PARSE_POLICY)
        warnings = [w['code'] for i in report['items'] for w in i['evidence_warnings']]
        self.assertIn('packet_duplicate_json_key_ignored',warnings)
        self.assertIn('basis_extra_fields_ignored',warnings)
        with self.connection() as conn:
            binding = conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',
                (parent['run_id'],)).fetchone()
            host = SimpleNamespace(run_id=parent['run_id'],item_snapshot=report['coverage_snapshot'],
                item_contract=self.content['output_schema']['result_contract'],
                item_input=SimpleNamespace(context=json.loads(binding['context_json'])))
            rows,_ = packets._adopt_v2(conn,host,report['coverage_snapshot'],ledger[0])
        sealed = json.loads(ledger[0]['result_json'])['submission']['output_object']['items']
        self.assertEqual(list(rows.values()),sealed)

    def test_conflicting_duplicate_repairs_only_one_item_and_preserves_siblings_on_resume(self):
        self.set_rows(2)
        original = self.model
        def model(*args, **kwargs):
            response = original(*args, **kwargs)
            if len(self.requests) == 1:
                body = json.loads(response['content'])
                quote = '"quote": ' + json.dumps(body['items'][0]['basis'][0]['quote'],ensure_ascii=False)
                response['content'] = response['content'].replace(quote,quote+', "quote": "另一合成片段"',1)
            return response
        with patch.object(self,'model',side_effect=model):
            _,report,_ = self.exercise(resume=True)
        self.assertEqual([len(r) for r in self.requests],[6,1])
        self.assertEqual(report['completion']['model_pairs'],6)
        repaired = [i for i in report['items'] if i.get('prior_answers')]
        self.assertEqual(len(repaired),1)
        self.assertEqual((repaired[0]['object_id'],repaired[0]['check_id']),self.requests[1][0])
        self.assertEqual(repaired[0]['prior_answers'][0]['format_errors'],['packet_duplicate_json_key_conflict'])
        self.assertTrue(repaired[0]['prior_answers'][0]['parse_diagnostics'])
        self.assertEqual(len({i['request_id'] for i in report['items'] if not i.get('prior_answers')}),1)

    def test_25_objects_four_checks_freeze_scaled_time_and_recover_the_same_snapshot(self):
        from app.services.runtime_limits import freeze_packet_record_time_budget, apply_budget
        from app.services.tool_loop_budget import ToolLoopBudget, ACTIVE_TOOL_LOOP_BUDGET
        self.set_rows(25)
        v = version(4)
        self.content.update({k:deepcopy(v[k]) for k in ('skill_config','output_schema','logic_notes')})
        self.content['skill_config']['packet_runtime']['concurrency'] = 4
        self.content['output_schema']['result_contract']['source_rows']['selections'][0]['data_types'] = ['MEDICATION']
        self.content['skill_config']['material_plan']['fact_preparation']['source_sets'][0]['data_types'] = ['MEDICATION']
        self.create_version()
        seen = []
        original = self.model
        def model(*args,**kwargs):
            budget = ACTIVE_TOOL_LOOP_BUDGET.get()
            seen.append((budget.max_seconds,budget.frozen_limits['object_count']))
            return original(*args,**kwargs)
        with patch.object(self,'model',side_effect=model):
            parent,report,_ = self.exercise(resume=True)
        self.assertEqual((report['completion']['expected_pairs'],report['completion']['model_pairs']),(100,100))
        frozen = json.loads(parent['skill_version_snapshot_json'])['_runtime_limits']
        self.assertEqual((frozen['object_count'],frozen['concurrency'],frozen['T']),(25,4,6900))
        self.assertEqual(frozen['C'],self.content['skill_config']['packet_runtime']['total_token_limit'])
        self.assertTrue(seen)
        self.assertTrue(all(seconds > 6000 and objects == 25 for seconds,objects in seen))
        with self.connection() as conn:
            self.assertEqual(freeze_packet_record_time_budget(conn,parent['run_id'],objects=1),frozen)
            saved = conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',
                (parent['run_id'],)).fetchone()
        self.assertEqual(json.loads(saved['skill_version_snapshot_json'])['_runtime_limits'],frozen)
        loop = ToolLoopBudget(SimpleNamespace())
        apply_budget(loop,frozen)
        self.assertEqual(loop.max_seconds,6300)

    def test_execution_owns_one_full_snapshot_validation_and_closes_it(self):
        from app.services import patient_record_bound_snapshot as bound
        from app.services import patient_record_snapshots as snapshots
        sessions,loads = [],[]
        original = snapshots.load_snapshot
        def observed(*args,**kwargs):
            session = bound.active()
            if session is not None:
                sessions.append(session);loads.append(1)
            return original(*args,**kwargs)
        with patch.object(snapshots,'load_snapshot',side_effect=observed):
            _,report,_ = self.exercise()
        self.assertEqual(len(loads),1)
        self.assertEqual(report['completion']['expected_pairs'],15)
        self.assertEqual(report['completion']['model_pairs'],15)
        self.assertTrue(sessions[0].closed)
        self.assertIsNone(bound.active())

    def test_one_followup_only_for_missing_and_first_answers_not_reasked(self):
        self.set_rows(2);self.mode='partial'
        _,report,_=self.exercise()
        self.assertEqual([len(r) for r in self.requests],[6,5])
        self.assertNotIn(self.requests[0][0],self.requests[1])
        self.assertEqual(report['completion']['model_pairs'],6)

    def test_gate_contract_saved_readback_requalification_and_checkpoint_rebuild(self):
        self.mode='gate_contract'
        parent,report,ledger=self.exercise()
        self.assertEqual(report['completion']['model_pairs'],15)
        for item in report['items']:
            self.assertEqual(item['normalized_label'],'issue')
            self.assertEqual(item['adoption_status'],'adopted')
            self.assertEqual(item['raw_answer']['basis'][1]['role'],'reference_original')
            self.assertEqual(item['basis'][1]['role'],'local_rule_original')
            self.assertEqual(item['rule_refs'],['rule_one'])
            self.assertEqual(item['reference_refs'],[])
            self.assertIn('evidence_role_overridden',[w['code'] for w in item['evidence_warnings']])
            self.assertNotIn('reference_original_basis_missing',[w['code'] for w in item['evidence_warnings']])
        detail=self.http.get('/api/v1/skill-editor/previews/'+parent['run_id'])
        self.assertEqual(detail.status_code,200,detail.text)
        self.assertEqual(detail.json()['output_object']['items'],report['items'])
        calls=len(self.requests)
        with self.connection() as conn,patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)):
            packets.continue_parent(conn,parent['run_id'],user_id=self.owner)
        self.assertEqual(len(self.requests),calls)
        with self.connection() as conn:
            rebuilt=json.loads(conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(parent['run_id'],)).fetchone()['output_object_json'])
        self.assertEqual(rebuilt['completion'],report['completion'])
        self.assertEqual(rebuilt['items'],report['items'])
        self.assertEqual(rebuilt['evidence_floor'],report['evidence_floor'])
        validate_saved(rebuilt)

    def test_gate_preflight_clock_starts_only_for_a_wholly_unattempted_case(self):
        from tests.support import b2_gate as gate
        with patch.object(packets,'dispatch_items',return_value=None):
            preview=self.preview(self.version_id)
        self.assertEqual(preview.status_code,200)
        rid=preview.headers['X-Run-Id']
        with self.connection() as conn:
            before=json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['options_json'])
        result=gate.start_unattempted_case_clock(self.connection,rid)
        with self.connection() as conn:
            after=json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['options_json'])
        expected=deepcopy(before);expected['_packet_parent_started_at']=result['execution_started_at']
        self.assertEqual(after,expected)
        self.assertEqual(result['previous'],before['_packet_parent_started_at'])
        with self.connection() as conn:
            conn.execute('UPDATE workflow_v2_iteration_items SET attempt=1 WHERE parent_run_id=%s',(rid,))
        with self.assertRaisesRegex(ValueError,'already_attempted_or_not_pending'):
            gate.start_unattempted_case_clock(self.connection,rid)
        with self.connection() as conn:
            unchanged=json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['options_json'])
        self.assertEqual(unchanged,after)

    def test_missing_twice_stays_execution_uncompleted(self):
        self.set_rows(2);self.mode='missing'
        _,report,ledger=self.exercise()
        self.assertEqual(len(self.requests),2)
        self.assertEqual(report['completion']['uncompleted_pairs'],6)
        self.assertEqual(report['completion']['clinical_manual_pairs'],0)
        self.assertEqual(len(json.loads(ledger[0]['attempts_json'])[-1]['packet_responses']),2)

    def test_illegal_json_reasks_once_then_keeps_gap_on_resume(self):
        self.set_rows(2)
        self.mode='invalid'
        _,report,ledger=self.exercise(resume=True)
        self.assertEqual(len(self.requests),2)
        self.assertEqual(self.requests[0],self.requests[1])
        self.assertEqual(report['completion']['uncompleted_pairs'],6)
        self.assertEqual(ledger[0]['error_code'],'packet_invalid_json')
        history = json.loads(ledger[0]['attempts_json'])[-1]['packet_responses']
        self.assertEqual([r['response']['content'] for r in history], ['{"items":['] * 2)

    def test_truncated_page_reasks_all_targets_for_three_source_domains_and_rebuilds(self):
        domains=[('LONGTERM_ORDER','MEDICATION','drug_name',dict(drug_name='甲',dose='1 mg',route='口服'),'合成药品原行 剂量1 mg','length'),
            ('FEE_DETAIL','CHARGE_ITEM','charge_name',dict(charge_name='甲',quantity=2,unit_price=3.5,insurance_code='合成码'),'合成收费原行 数量2 单价3.5','max_tokens'),
            ('LABORATORY_REPORT','LAB_ITEM','item_name',dict(item_name='甲',item_value='7.2',item_unit='mmol/L'),'合成检验原行 结果7.2 mmol/L','length')]
        original=self.model
        for source,typ,name_field,fields,text,finish in domains:
            with self.subTest(data_type=typ):
                self.requests=[]
                self.set_rows(2,data_source=source,data_type=typ,fields=fields,text=text)
                contract=self.content['output_schema']['result_contract']['source_rows']['selections'][0]
                contract.update(data_types=[typ],name_field=name_field)
                prep=self.content['skill_config']['material_plan']['fact_preparation']['source_sets'][0]
                prep.update(data_types=[typ],name_field=name_field)
                self.create_version()
                delivered=[];request_ids=[]
                def model(messages,tools,**kwargs):
                    response=original(messages,tools,**kwargs)
                    delivered.append(json.loads(messages[1]['content']))
                    request_ids.append(kwargs['source_context']['packet_request_id'])
                    if len(self.requests)==1:
                        # Even a complete-looking first row is never recovered
                        # from a provider-declared truncated response.
                        response['finish_reason']=finish
                    return response
                with patch.object(self,'model',side_effect=model):
                    parent,report,ledger=self.exercise(resume=True)
                self.assertEqual([len(r) for r in self.requests],[6,6])
                self.assertEqual(self.requests[0],self.requests[1])
                self.assertEqual(report['completion']['model_pairs'],6)
                self.assertEqual(report['completion']['uncompleted_pairs'],0)
                self.assertEqual((report['completion']['automatic_pairs'],report['completion']['expected_pairs']),(6,6))
                self.assertEqual({i['request_id'] for i in report['items']},
                    {request_ids[1]})
                self.assertTrue(all(text in material['text'] for material in delivered[0]['target_materials']))
                snapshot=report['coverage_snapshot']
                self.assertEqual({m['data_type'] for o in snapshot['objects'] for m in o['members']},{typ})
                self.assertTrue(all(o['raw_fields'][name_field]=='甲' for o in snapshot['objects']))
                history=json.loads(ledger[0]['attempts_json'])[-1]
                self.assertEqual((ledger[0]['attempt'],history['logical_calls']),(1,2))
                self.assertEqual([r['round'] for r in history['packet_responses']],[0,1])
                self.assertIsNone(ledger[0]['error_code'])
                with self.connection() as conn:
                    binding=conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',
                        (parent['run_id'],)).fetchone()
                    host=SimpleNamespace(run_id=parent['run_id'],item_snapshot=snapshot,
                        item_contract=self.content['output_schema']['result_contract'],
                        item_input=SimpleNamespace(context=json.loads(binding['context_json'])))
                    rows,_=packets._adopt_v2(conn,host,snapshot,ledger[0])
                self.assertEqual(list(rows.values()),json.loads(ledger[0]['result_json'])['submission']['output_object']['items'])
                detail=self.http.get('/api/v1/skill-editor/previews/'+parent['run_id'])
                self.assertEqual(detail.status_code,200,detail.text)
                self.assertEqual(detail.json()['output_object']['items'],report['items'])

    def test_twice_truncated_has_two_logical_calls_and_no_adopted_rows(self):
        self.set_rows(2);self.mode='truncated'
        _,report,ledger=self.exercise(resume=True)
        self.assertEqual([len(r) for r in self.requests],[6,6])
        self.assertEqual(report['completion']['model_pairs'],0)
        self.assertEqual(report['completion']['uncompleted_pairs'],6)
        self.assertEqual((report['completion']['automatic_pairs'],report['completion']['expected_pairs']),(0,6))
        self.assertTrue(all(i['origin']=='host_missing' for i in report['items']))
        history=json.loads(ledger[0]['attempts_json'])[-1]
        self.assertEqual((ledger[0]['attempt'],history['logical_calls']),(1,2))
        self.assertEqual(len(history['packet_responses']),2)
        self.assertEqual(ledger[0]['error_code'],'output_truncated')
        self.assertEqual(json.loads(ledger[0]['result_json'])['submission']['output_object']['items'],[])

    def test_truncation_followup_checkpoint_recovers_crash_before_progress(self):
        self.set_rows(2)
        original=self.model;save=store.save_packet_progress
        def model(*args,**kwargs):
            response=original(*args,**kwargs)
            if len(self.requests)==1:response['finish_reason']='length'
            return response
        def progress(*args,**kwargs):
            if len(self.requests)==2:raise RuntimeError('synthetic crash after followup checkpoint')
            return save(*args,**kwargs)
        with patch.object(self,'model',side_effect=model),patch.object(store,'save_packet_progress',side_effect=progress):
            _,report,ledger=self.exercise(resume=True)
        self.assertEqual(len(self.requests),2)
        self.assertEqual(report['completion']['model_pairs'],6)
        self.assertEqual(report['completion']['uncompleted_pairs'],0)
        self.assertEqual(json.loads(ledger[0]['result_json'])['submission']['output_object']['items'],[])
        self.assertEqual(len(json.loads(ledger[0]['attempts_json'])[-1]['packet_responses']),2)

    def test_truncated_followup_preserves_first_complete_rows(self):
        self.set_rows(2);self.mode='partial'
        original=self.model
        def model(*args,**kwargs):
            response=original(*args,**kwargs)
            if len(self.requests)==2:response['finish_reason']='max_tokens'
            return response
        with patch.object(self,'model',side_effect=model):
            _,report,ledger=self.exercise(resume=True)
        self.assertEqual([len(r) for r in self.requests],[6,5])
        self.assertEqual(report['completion']['model_pairs'],1)
        self.assertEqual(report['completion']['uncompleted_pairs'],5)
        self.assertEqual(ledger[0]['error_code'],'output_truncated')
        self.assertEqual((report['completion']['automatic_pairs'],report['completion']['expected_pairs']),(1,6))
        sealed=json.loads(ledger[0]['result_json'])['submission']['output_object']['items']
        self.assertEqual([(i['object_id'],i['check_id']) for i in sealed],self.requests[0][:1])

    def test_truncation_followup_respects_existing_attempt_cap(self):
        self.set_rows(2)
        original=self.model
        def model(*args,**kwargs):
            from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
            budget=ACTIVE_TOOL_LOOP_BUDGET.get()
            budget.max_attempts=1
            response=original(*args,**kwargs)
            response['finish_reason']='length'
            return response
        with patch.object(self,'model',side_effect=model):
            _,report,ledger=self.exercise(resume=True)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(report['completion']['model_pairs'],0)
        self.assertEqual(report['completion']['uncompleted_pairs'],6)
        self.assertEqual(ledger[0]['error_code'],'model_attempt_cap')
        history=json.loads(ledger[0]['attempts_json'])[-1]
        self.assertEqual(history['logical_calls'],2)
        self.assertEqual(len(history['packet_responses']),1)

    def test_truncation_followup_respects_persistent_token_pool_before_sending(self):
        from app.services import runtime_limits as limits
        from app.services.packet_v2_capacity import count_request
        self.set_rows(2)
        self.content['skill_config']['packet_runtime']['total_token_limit']=100000
        self.create_version()
        original=self.model;pool_attempts=[]
        def model(messages,tools,**kwargs):
            target=SimpleNamespace(source_context=kwargs['source_context'])
            receipt=count_request(kwargs['packet_v2_snapshot'],messages)
            reservation=limits.reserve_packet_attempt(target,dict(messages=messages,max_tokens=kwargs['max_tokens']),
                uuid4().hex,count_receipt=receipt)
            pool_attempts.append(reservation)
            response=original(messages,tools,**kwargs)
            response['usage']=dict(prompt_tokens=100000-kwargs['max_tokens'],completion_tokens=kwargs['max_tokens'])
            limits.settle_packet_attempt(reservation,response['usage'],outcome='success')
            # The synthetic first usage consumes the frozen allowance. The
            # real persistent reserve rejects the second request before send.
            response['finish_reason']='length'
            return response
        with patch('app.core.database.get_conn',self.connection),patch.object(self,'model',side_effect=model):
            parent,report,ledger=self.exercise(resume=True)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(len(pool_attempts),1)
        self.assertEqual(report['completion']['model_pairs'],0)
        self.assertEqual(report['completion']['uncompleted_pairs'],6)
        self.assertEqual(ledger[0]['error_code'],'total_token_cap')
        options=json.loads(parent['options_json']);pool=options['_runtime_input_pool']
        self.assertEqual(len(pool['packet_attempts']),1)
        self.assertEqual(limits.packet_occupancy(pool),dict(known=100000,unknown=0,inflight=0))
        self.assertEqual(options['_packet_budget_last_block']['reason'],'remaining_tokens_insufficient')

    def test_cancel_in_followup_preserves_signed_first_answer(self):
        self.set_rows(2);self.mode='cancel_follow'
        parent,report,ledger=self.exercise()
        self.assertEqual(report['completion']['model_pairs'],1)
        self.assertEqual(report['completion']['uncompleted_pairs'],5)
        self.assertEqual(len(json.loads(ledger[0]['result_json'])['submission']['output_object']['items']),1)
        self.assertEqual(parent['status'],'cancelled')

    def test_cancel_during_new_packet_planning_seals_unchecked_without_freezing_pages(self):
        from app.services import packet_v2_input as inputs
        from app.services.general_run_lifecycle_service import request_cancel_intent

        request_materials = inputs._request_materials
        cancelled = []

        def stop_during_projection(frozen, materials):
            if not cancelled:
                with self.connection() as conn:
                    request_cancel_intent(conn, frozen['run_id'], source='time_budget')
                cancelled.append(True)
            return request_materials(frozen, materials)

        with patch.object(inputs, '_request_materials', side_effect=stop_during_projection):
            parent, report, ledger = self.exercise()
        self.assertEqual(cancelled, [True])
        self.assertEqual(self.requests, [])
        self.assertEqual(report['completion']['uncompleted_pairs'], 15)
        self.assertEqual(report['completion']['model_pairs'], 0)
        self.assertEqual(report['completion']['stop_reason'], 'time_cap')
        self.assertEqual(parent['status'], 'cancelled')
        self.assertIsNotNone(parent['cancel_requested_at'])
        options = json.loads(parent['options_json'])
        self.assertEqual(options['_cancel_source'], 'time_budget')
        self.assertFalse('_packet_v2_plan' in options)
        self.assertEqual(ledger, [])

    def test_cancel_during_new_planning_keeps_known_capacity_blocks(self):
        from app.services.general_run_lifecycle_service import request_cancel_intent

        blocked = []

        def stop_after_classification(conn, host, frozen, snapshot, prepared, *_args, **_kwargs):
            blocked.append(dict(object_id=snapshot['object_ids'][0], check_id=snapshot['check_ids'][0],
                code='packet_single_object_capacity_blocked'))
            with self.connection() as stop_conn:
                request_cancel_intent(stop_conn, host.run_id, source='time_budget')
            return {**prepared, 'classification_blocked_pairs':blocked}

        with patch.object(packets, '_prepare_v2_classifications', side_effect=stop_after_classification):
            parent, report, ledger = self.exercise()
        self.assertEqual(parent['status'], 'cancelled')
        self.assertEqual(ledger, [])
        self.assertEqual(report['blocked_pairs'], blocked)
        first = report['items'][0]
        self.assertEqual(first['execution_errors'], ['packet_single_object_capacity_blocked'])
        self.assertEqual(report['completion']['uncompleted_pairs'], 15)

    def test_cancel_during_new_planning_cannot_deliver_a_changed_version(self):
        from app.services import packet_v2_input as inputs
        from app.services.general_run_lifecycle_service import request_cancel_intent

        request_materials = inputs._request_materials
        stopped = []

        def revoke_version_during_projection(frozen, materials):
            if not stopped:
                with self.connection() as conn:
                    conn.execute('UPDATE skill_versions SET logic_notes=%s WHERE skill_version_id=%s',
                        ('已变更的合成声明', frozen['skill_version_id']))
                    request_cancel_intent(conn, frozen['run_id'], source='user')
                stopped.append(True)
            return request_materials(frozen, materials)

        with patch.object(inputs, '_request_materials', side_effect=revoke_version_during_projection), \
                patch.object(tasks, '_call_llm_with_tools', side_effect=self.model), \
                patch.object(packets, '_seal_v2_result', wraps=packets._seal_v2_result) as sealed, \
                self.assertLogs('app.services.skill_run_service', level='ERROR') as errors:
            response = self.preview(self.version_id)
        sealed.assert_not_called()
        self.assertTrue(any('packet_version_content_drift' in entry for entry in errors.output))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(stopped, [True])
        self.assertEqual(self.requests, [])
        rid = response.headers['X-Run-Id']
        with self.connection() as conn:
            run = conn.execute('SELECT output_object_json, error_text FROM general_runs WHERE run_id=%s',
                (rid,)).fetchone()
        self.assertEqual(run['error_text'], 'user_stop')
        self.assertIsNone(run['output_object_json'])

    def test_failed_followup_keeps_first_and_resume_does_not_replay(self):
        self.set_rows(2);self.mode='fail_follow'
        _,report,_=self.exercise(resume=True)
        self.assertEqual(report['completion']['model_pairs'],1)
        self.assertEqual(report['completion']['uncompleted_pairs'],5)

    def test_all_host_excluded_has_zero_calls_and_not_applicable(self):
        self.set_rows(1)
        prep=self.content['skill_config']['material_plan']['fact_preparation']
        prep['scope_annotation']['excluded_check_ids_by_shape']['verified_single_member']=['c1','c2','c3']
        self.create_version()
        _,report,ledger=self.exercise()
        self.assertEqual(len(self.requests),0);self.assertEqual(len(ledger),0)
        self.assertEqual(report['overall_verdict'],'不适用')
        self.assertEqual(report['completion']['host_pairs'],3)

    def test_budget_limit_keeps_completed_page_and_names_remaining_uncompleted(self):
        self.mode='budget'
        _,report,_=self.exercise()
        self.assertEqual(report['completion']['model_pairs'],9)
        self.assertEqual(report['completion']['uncompleted_pairs'],6)
        self.assertEqual(report['completion']['clinical_manual_pairs'],0)
        self.assertTrue(all(i['reason']=='预算到限，未完成' for i in report['items'] if i['execution_status']=='uncompleted'))

    def test_signed_response_checkpoint_recovers_crash_before_progress_without_http_replay(self):
        self.set_rows(2)
        with patch.object(store,'save_packet_progress',side_effect=RuntimeError('synthetic crash after response checkpoint')):
            _,report,ledger=self.exercise(resume=True)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(report['completion']['model_pairs'],6)
        history=json.loads(ledger[0]['attempts_json'])[-1]
        self.assertIn('checkpoint',history['packet_responses'][0])

    def test_p1_4_fatal_transport_stops_run_and_keeps_first_answer(self):
        import httpx
        from app.llm.provider_quota import ProviderQuotaExhausted
        errors=[('packet_auth_rejected',httpx.HTTPStatusError('safe',request=httpx.Request('POST','http://127.0.0.1:9'),response=httpx.Response(401))),
            ('provider_quota_exhausted',ProviderQuotaExhausted('insufficient_quota',429)),
            ('packet_context_length_rejected',httpx.HTTPStatusError('safe',request=httpx.Request('POST','http://127.0.0.1:9'),response=httpx.Response(400,json={'error':{'code':'context_length_exceeded'}})))]
        original=self.model
        for expected,error in errors:
            self.requests=[];self.mode='partial'
            calls=[]
            def send(*a,**kw):
                calls.append(1)
                if len(calls)==2:raise error
                return original(*a,**kw)
            with patch.object(self,'model',side_effect=send):parent,report,ledger=self.exercise()
            self.assertEqual(len(calls),2)
            self.assertEqual(report['completion']['model_pairs'],1)
            self.assertEqual(report['completion']['uncompleted_pairs'],14)
            self.assertEqual(report['completion']['stop_reason'],expected)
            self.assertTrue(all(i['gap_reasons'] for i in report['items'] if i['execution_status']=='uncompleted'))
            with self.connection() as conn:
                options=json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(parent['run_id'],)).fetchone()['options_json'])
            self.assertEqual(options['_packet_v2_stop_reason'],expected)

    def test_exhausted_page_429_keeps_prior_page_and_unchecked_rows(self):
        from dataclasses import replace
        import httpx
        from app.core.config import get_settings

        transport=tasks._call_llm_with_tools
        first_page=self.model
        def model(messages, tools, **kwargs):
            if not self.requests:
                return first_page(messages,tools,**kwargs)
            return transport(messages,tools,**kwargs)

        def resolve(_frozen, *, run_id, source_context, settings):
            return SimpleNamespace(model_name=ROUTE['model_name'], resolved=None,
                source_context=source_context, api_key='', api_base='http://127.0.0.1:9',
                url='http://127.0.0.1:9/v1/chat/completions')

        def response():
            return httpx.Response(429,text='Too Many Requests',headers={'Retry-After':'0'},
                request=httpx.Request('POST','http://127.0.0.1:9'))

        with (patch.object(self,'model',side_effect=model),
              patch('app.core.database.get_conn',self.connection),
              patch('app.services.packet_v2_contract.resolve_target',side_effect=resolve),
              patch('app.llm.registry_runtime.record_chat_completion_attempt'),
              patch.object(tasks,'get_settings',return_value=replace(get_settings(),llm_enabled=True,llm_mock_mode=False)),
              patch.object(tasks,'guarded_post',side_effect=lambda *a,**kw:response()) as sender):
            parent,report,ledger=self.exercise()
        self.assertEqual(sender.call_count,3)
        self.assertEqual(parent['status'],'success')
        self.assertEqual(report['completion']['status'],'partial')
        self.assertEqual(report['completion']['model_pairs'],9)
        self.assertEqual(report['completion']['uncompleted_pairs'],6)
        self.assertEqual(ledger[-1]['error_code'],'packet_transport_or_processing_failed')
        self.assertIsNone(report['completion']['stop_reason'])

    def test_pending_page_resume_rejects_route_capacity_drift_without_http(self):
        from dataclasses import replace
        from app.core.config import get_settings
        with patch.object(packets,'dispatch_items',return_value=None):
            preview=self.preview(self.version_id)
        self.assertEqual(preview.status_code,200)
        rid=preview.headers['X-Run-Id']
        changed=SimpleNamespace(**ROUTE,model_capacity=deepcopy(CAPACITY))
        changed.model_capacity['packet_v2']['context_window_tokens']=65536
        with self.connection() as conn:
            old=json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['options_json'])['_packet_execution']
        with patch('app.core.database.get_conn',self.connection),patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=changed),patch.object(tasks,'get_settings',return_value=replace(get_settings(),llm_enabled=True,llm_mock_mode=False)),patch.object(tasks,'guarded_post',side_effect=AssertionError('drift must stop before HTTP')) as http,patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*args:fn(*args)):
            with self.connection() as conn:packets.continue_parent(conn,rid,user_id=self.owner)
        self.assertEqual(http.call_count,0)
        with self.connection() as conn:parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        options=json.loads(parent['options_json']);report=json.loads(parent['output_object_json'])
        self.assertEqual(options['_packet_execution'],old)
        self.assertEqual(report['completion']['stop_reason'],'packet_frozen_capacity_changed')
        self.assertEqual(report['completion']['uncompleted_pairs'],15)
        self.assertEqual(len(options['_runtime_input_pool']['packet_attempts']),0)

    def test_required_material_over_capacity_is_uncompleted_without_sending(self):
        target=SimpleNamespace(**ROUTE,model_capacity=deepcopy(CAPACITY))
        target.model_capacity['packet_v2']['engineering_input_cap']=100
        with patch('app.services.llm_registry_service.resolve_provider_for_model_name',return_value=target):
            _,report,ledger=self.exercise()
        self.assertEqual(self.requests,[]);self.assertEqual(ledger,[])
        self.assertEqual(report['completion']['uncompleted_pairs'],15)
        self.assertIsNone(report['completion']['stop_reason'])
        self.assertEqual(len(report['blocked_pairs']),15)
        self.assertTrue(all(i['reason']=='必需材料超出本次容量，未完成' for i in report['items']))

    def test_deduplicated_storage_expiry_keeps_exact_signed_results(self):
        from app.services import packet_storage, run_process_retention as retention
        from app.core.database import dumps_json
        parent, report, ledger = self.exercise(resume=True)
        rid=parent['run_id']
        with self.connection() as conn:
            raw=conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index',(rid,)).fetchall()
            shared=packet_storage.load_shared(conn,rid)
            self.assertTrue(shared)
            for stored, full in zip(raw,ledger):
                frozen=json.loads(stored['frozen_input_json'])
                self.assertNotIn('preparation',frozen)
                self.assertNotIn('windows',frozen)
                self.assertNotIn('frozen',frozen)
                hydrated=packet_storage.hydrate_row(conn,stored,shared)
                for column in ('frozen_input_json','attempts_json','result_json'):
                    self.assertEqual(hydrated[column],full[column])
            original=[json.loads(item['result_json']) for item in ledger]
            original_wire=[json.loads(item['frozen_input_json'])['request']['messages'] for item in ledger]
            from app.services.patient_record_run_context import new_qa_context
            qa_context, _, _ = new_qa_context(conn, rid)
            qa_id = qa_context['qa_run_id']
            qa_before = conn.execute('SELECT context_json FROM patient_record_qa_runs WHERE qa_run_id=%s',(qa_id,)).fetchone()['context_json']
            conn.execute('UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s',
                (dumps_json(dict(recent=['process'],source_qa_context={'messages':['process']},result={'answer':'合成回答'})),qa_id))
            conn.execute('INSERT INTO patient_record_returned_sources(source_ref,qa_run_id,payload_json) VALUES(%s,%s,%s)',
                ('retention-'+qa_id,qa_id,dumps_json({'quote':'合成原文'})))
            conn.execute("UPDATE general_runs SET created_at='2020-01-01T00:00:00+00:00',ended_at='2020-01-01T00:00:00+00:00' WHERE run_id=%s",(rid,))
            conn.commit()
            retention.save_settings(conn,enabled=True,days=90,exclude_run_ids=[],updated_by='test')
            result=retention.purge_process_data(conn)
            self.assertEqual(result['cleared'],1,result)
            cleared=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            evidence=json.loads(cleared['packet_shared_json'])
            self.assertEqual(evidence['storage'],'packet_evidence/v1')
            self.assertNotIn('preparation',evidence)
            self.assertNotIn('frozen_key_order',evidence)
            self.assertEqual(cleared['output_object_json'],parent['output_object_json'])
            qa_after=conn.execute('SELECT context_json,state_json FROM patient_record_qa_runs WHERE qa_run_id=%s',(qa_id,)).fetchone()
            self.assertEqual(qa_after['context_json'],qa_before)
            self.assertEqual(json.loads(qa_after['state_json']),{'result':{'answer':'合成回答'}})
            self.assertEqual(json.loads(conn.execute('SELECT payload_json FROM patient_record_returned_sources WHERE qa_run_id=%s',(qa_id,)).fetchone()['payload_json']),{'quote':'合成原文'})
            after=store.packet_items(conn,rid)
            for stored, old, full in zip(after,original,ledger):
                self.assertEqual(stored['attempts_json'],'[]')
                self.assertEqual(json.loads(stored['result_json']),old)
                self.assertTrue(verify_submission(old['submission'],run_id=rid,version_id=self.version_id,
                    original_input=packets.packet_seal_input(full,json.loads(full['frozen_input_json'])),check_input=True))
            conn.execute('UPDATE general_runs SET packet_shared_json=NULL WHERE run_id=%s',(rid,))
            with self.assertRaises(ValueError): store.packet_items(conn,rid)
            damaged={**evidence,'hash':'tampered'}
            conn.execute('UPDATE general_runs SET packet_shared_json=%s WHERE run_id=%s',(dumps_json(damaged),rid))
            with self.assertRaises(ValueError): store.packet_items(conn,rid)
            conn.execute('UPDATE general_runs SET packet_shared_json=%s WHERE run_id=%s',(cleared['packet_shared_json'],rid));conn.commit()
            with self.assertRaisesRegex(Exception,'过程明细'): packets.continue_parent(conn,rid,user_id=self.owner)
        detail=self.http.get('/api/v1/skill-editor/previews/'+rid)
        self.assertEqual(detail.status_code,200,detail.text)
        self.assertEqual(detail.json()['output_object']['items'],report['items'])
        self.assertTrue(all(original_wire))
