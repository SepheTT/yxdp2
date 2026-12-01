"""S5 ACL/projection contracts in the guarded random *_test schema only."""
from tests.support import test_env  # noqa: F401
import json
import copy
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from fastapi import HTTPException
from openpyxl import load_workbook
from app.services import batch_check_service as batch, workflow_v2_iteration_store as store
from app.services.batch_check_export_service import export_batch
from app.services.object_access_policy import check_object_read_access
from app.services.skill_run_router_service import get_skill_run_detail
from tests.unit import test_batch_check_s3s4_pg as fixture
from tests.unit.test_batch_check_export import report


class BatchSummaryPG(unittest.TestCase):
    setUpClass = classmethod(fixture.BatchLedgerPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.BatchLedgerPG.tearDownClass.__func__)
    connection = fixture.BatchLedgerPG.connection
    def client(self, *args, **kwargs):
        client = fixture.BatchLedgerPG.client(self, *args, **kwargs)
        from app.api.v1.skill_runs import router
        client.app.include_router(router, prefix='/api/v1')
        return client
    upload = fixture.BatchLedgerPG.upload
    encounter = fixture.BatchLedgerPG.encounter
    readable = fixture.BatchLedgerPG.readable
    raw = fixture.BatchLedgerPG.raw
    def setUp(self):
        fixture.BatchLedgerPG.setUp(self)
        # These reports exercise a medication ledger. Freeze that same plan in
        # this summary-only fixture; the shared original-page fixture has none.
        from tests.unit.test_patient_record_material_blocks import plan
        from app.services import general_workflow_v2_service as v2
        from app.services.encounter_batch_workflow import fixed_batch_definition
        self.version['skill_config_json'] = json.dumps({'material_plan': plan()})
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            conn.execute('UPDATE skill_versions SET skill_config_json=%s WHERE skill_version_id=%s',
                (self.version['skill_config_json'], self.svid))
            _, _, self.definition = v2.compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version), user_id=self.owner,
                is_admin=False, freeze_dependencies=True)
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s',
                (json.dumps(self.definition), self.wrapper_id))
            self.wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.wrapper_id,)).fetchone()
        # SQL fixtures stand for an already accepted published single. D1 now
        # rechecks this prerequisite; rejection itself is covered separately.
        self.enterContext(patch('app.services.patient_record_publish_service.assert_encounter_publish_ready'))
    freeze = fixture.BatchLedgerPG.freeze

    def test_saved_version_preview_freezes_record_batch_before_stream_execution(self):
        import asyncio
        from app.services import skill_run_service as streams
        from app.services import general_task_service as tasks
        resources = [self.raw()['record'], dict(zip(('encounter_id','version_id'), self.readable()))]
        with self.connection() as conn:
            conn.execute("UPDATE skills SET visibility_scope='user' WHERE skill_id=%s", (self.sid,))
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.wrapper_id,))
            skill = conn.execute('SELECT * FROM skills WHERE skill_id=%s', (self.sid,)).fetchone()
            wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.wrapper_id,)).fetchone()
            with patch.object(tasks, '_execute_deep_agent') as model:
                rid, stream = asyncio.run(streams.stream_skill_run(conn, skill, wrapper, user_id=self.owner,
                    is_admin=False, inputs={'encounters':resources,'focus':''}, run_purpose='studio_eval',
                    lifecycle_enforcement='allow_non_active'))
                parent = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
                self.assertIn('_batch_check', json.loads(parent['inputs_json']))
                ledger = store.items(conn, rid)
                self.assertEqual(len(ledger), len(resources))
                self.assertEqual([{k:r[k] for k in ('encounter_id','version_id')} for r in ledger], resources)
                for row in ledger:
                    child = conn.execute('SELECT skill_version_id,status FROM general_runs WHERE run_id=%s', (row['child_run_id'],)).fetchone()
                    self.assertEqual(child['skill_version_id'], self.svid)
                    self.assertEqual(child['status'], 'queued')
                model.assert_not_called()
            child_ids = [r['child_run_id'] for r in ledger]
        async def consume():
            return [chunk async for chunk in stream]
        with patch.object(streams, 'get_conn', self.connection), patch.object(tasks, 'get_conn', self.connection), \
             patch('app.services.general_workflow_v2_runtime.get_conn', self.connection), \
             patch.object(tasks, '_execute_deep_agent', return_value={'status':'success','output':'fixture',
                 'output_object':{'analysis_completion':'partial','issues':[]},'patient_record_report_active':True,'artifacts':[]}), \
             patch('app.services.batch_report_service.ensure_batch_report'):
            asyncio.run(consume())
        with self.connection() as conn:
            parent = conn.execute('SELECT inputs_json,status FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            self.assertIn('_batch_check',json.loads(parent['inputs_json']),'sync stream handoff must retain the host-frozen batch')
            self.assertEqual([r['child_run_id'] for r in store.items(conn,rid)],child_ids)
            children = conn.execute('SELECT status,error_text,error_stage FROM general_runs WHERE parent_run_id=%s',(rid,)).fetchall()
            self.assertEqual([r['status'] for r in store.items(conn,rid)],['success','success'],children)

    def save_reports(self, count=3):
        self.freeze(count=count)
        with self.connection() as conn:
            rows = store.items(conn, self.parent)
            for index, row in enumerate(rows):
                saved = report(['completed', 'partial', 'not_completed'][index], 'not_applicable' if index == 0 else 'complete')
                saved['encounter_ref'] = {k: row[k] for k in ('encounter_id', 'version_id')}
                conn.execute("UPDATE general_runs SET status='success',output_object_json=%s WHERE run_id=%s", (json.dumps(saved), row['child_run_id']))
                store.update(conn, row, status='success')
        return rows

    def test_trial_budget_stop_keeps_verified_fragments_in_saved_batch_readback(self):
        rows = self.save_reports()
        item = rows[-1]
        with self.connection() as conn:
            child = conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',
                (item['child_run_id'],)).fetchone()
            saved = json.loads(child['output_object_json'])
            saved['material_coverage']['stop_reason'] = 'budget_exhausted'
            source = dict(version_id=item['version_id'], source_ref='saved-source', excerpt='合成原文片段。')
            saved['facts'] = [dict(fact_id='saved_finding_1', assertion=source['excerpt'], review_status='needs_manual',
                record_evidence_status='verified', record_refs=[source]),
                dict(fact_id='unverified', review_status='needs_manual', record_evidence_status='unverified', record_refs=[source]),
                dict(fact_id='wrong-version', review_status='needs_manual', record_evidence_status='verified',
                     record_refs=[dict(source, version_id='other-version')])]
            conn.execute("UPDATE general_runs SET run_purpose='studio_eval',output_object_json=%s WHERE run_id=%s",
                (json.dumps(saved), item['child_run_id']))
            readback = batch.summary(conn, self.parent, user_id=self.owner)['items'][-1]
        self.assertEqual(readback['status'], 'not_completed')
        self.assertIn('建议先选一份内容较少的病历试跑', readback['safe_reason'])
        self.assertEqual(readback['partial_findings'], [dict(fact_id='saved_finding_1',
            sources=[dict(source, record_evidence_status='verified')])])

    def _hosted_batch(self, conn, rows):
        from app.services import managed_workflow, workspace_material_binding as bindings
        from app.services import workspace_workflow_material as materials
        from app.services.authoring_workspace_workflow import KEY
        from app.services.general_workflow_v2_service import workflow_v2_hashes
        from app.services.skill_reference_scope_service import digest

        resources = [{key: row[key] for key in ('encounter_id', 'version_id')} for row in rows]
        selection = materials.record_selection(conn, resources, user_id=self.owner)
        declaration = dict(adapter=KEY, kind=materials.RECORDS, requirements={'focus': ''}, author_hash='fixture')
        root_id = str(uuid4())
        conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                     (json.dumps({'form_source': {'workspace_root_id': root_id, 'workspace_material': declaration}}),
                      self.wrapper_id))
        binding = dict(schema_version='workspace_material_binding/v1', adapter=KEY, purpose='studio_eval',
            run_id=self.parent, actor_id=self.owner, skill_id=self.sid, version_id=self.wrapper_id, root_id=root_id,
            private={'selection': selection}, workflow_hashes=workflow_v2_hashes(self.definition))
        conn.execute("""UPDATE general_runs SET status='success',run_purpose='studio_eval',runtime_mode='workflow',
            options_json=%s,skill_version_snapshot_json=%s WHERE run_id=%s""",
            (json.dumps({bindings.KEY: binding}), json.dumps({bindings.KEY: declaration}), self.parent))
        for row, item in zip(rows, selection['objects']):
            claim = dict(run_id=row['child_run_id'], parent_run_id=self.parent, actor_id=self.owner,
                skill_id=self.sid, version_id=self.svid, purpose='studio_eval', node_id='check_record',
                object_key=item['item_key'], parent_binding_digest=digest(binding),
                selection=dict(item_hash=digest(item), input_files=[], supplementary_files=[]))
            child = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (row['child_run_id'],)).fetchone()
            options = {**json.loads(child['options_json'] or '{}'), bindings.STEP_KEY: claim}
            conn.execute("UPDATE general_runs SET options_json=%s,run_purpose='studio_eval' WHERE run_id=%s",
                         (json.dumps(options), row['child_run_id']))
        # The fixture's legacy child Version has no workspace publication
        # metadata. Exercise the real parent, object, context and seal checks.
        self.enterContext(patch.object(managed_workflow, 'load_step', return_value=self.version))
        return selection, binding

    def test_record_source_drift_is_masked_in_batch_detail_result_items_and_xlsx(self):
        from app.services import workspace_workflow_material as materials
        from app.services.patient_record_run_context import load_user

        rows = self.save_reports(count=2)
        labels = ('仍有效的合成问题', '旧解析的合成问题')
        with self.connection() as conn:
            selection, _ = self._hosted_batch(conn, rows)
            for row, label in zip(rows, labels):
                saved = report()
                saved.update(encounter_ref={key: row[key] for key in ('encounter_id', 'version_id')},
                    ledger_missing_entries=[], ledger=[{'entry_id': 'checked', 'verdict': 'no_concern'}],
                    material_coverage={'expected_complete': True, 'expected_count': 1,
                                       'delivered_count': 1, 'pending_count': 0})
                saved['issues'][0]['problem'] = label
                conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                             (json.dumps(saved), row['child_run_id']))
        base = f'/api/v1/skill-runs/{self.parent}'
        with self.client() as client:
            prior = client.get(base + '/result-view/items')
            self.assertEqual(prior.status_code, 200, prior.text)
            self.assertTrue(all(label in prior.text for label in labels), prior.text)
        with self.connection() as conn:
            item = selection['objects'][1]
            prior_parse, new_parse = item['identity']['parse_run_id'], str(uuid4())
            conn.execute('''INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,
                source_file_sha256,parse_strategy,parse_status,created_by,created_at,updated_at)
                SELECT %s,source_document_id,source_file_id,source_file_sha256,parse_strategy,parse_status,
                       created_by,created_at,updated_at FROM document_parse_runs WHERE parse_run_id=%s''',
                (new_parse, prior_parse))
            conn.execute('''INSERT INTO document_parse_pages(parse_run_id,page_no,status,artifact_path,artifact_sha256,
                raw_response_sha256,updated_at) SELECT %s,page_no,status,artifact_path,artifact_sha256,
                'new-parse-output',updated_at FROM document_parse_pages WHERE parse_run_id=%s''', (new_parse, prior_parse))
            conn.execute('UPDATE encounter_versions SET parse_run_id=%s WHERE version_id=%s',
                         (new_parse, rows[1]['version_id']))
            actor = load_user(conn, self.owner)
            live = materials._record_identity(conn, item['resource'], actor)
            self.assertEqual(live['parse_run_id'], new_parse)
            self.assertNotEqual(live['structure_id'], item['identity']['structure_id'])
            self.assertNotEqual(live['page_manifest_hash'], item['identity']['page_manifest_hash'])
            self.assertEqual(live['version_revision'], item['identity']['version_revision'])
            self.assertTrue(batch.item_record_readable(conn, rows[1], actor, self.owner))
        with self.client() as client, patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
            for path in ('', '/batch-check', '/result-view/items', '/result-view/export', '/batch-check/export'):
                response = client.get(base + path)
                self.assertEqual(response.status_code, 200, (path, response.text[:500]))
                exported = path.endswith('/export')
                if exported:
                    book = load_workbook(BytesIO(response.content))
                    rendered = str([list(sheet.values) for sheet in book])
                else:
                    rendered = response.text
                self.assertIn(labels[0], rendered, path)
                self.assertNotIn(labels[1], rendered, path)
                self.assertNotIn(rows[1]['child_run_id'], rendered, path)
                self.assertIn('病历不可查看', rendered, path)

    def test_saved_record_excel_requires_original_atomic_reuse_receipt(self):
        from app.services.skill_reference_scope_service import digest
        from app.services.batch_export_presentation import register_export
        from app.services.common_result_exit_service import seal_submission
        from app.services.patient_record_run_context import load_user
        from app.services.run_artifact_service import resolve_accessible_artifact_path
        from app.services import workspace_material_binding as bindings, workspace_workflow_result as results

        rows = self.save_reports(count=2)
        with self.connection() as conn:
            selection, binding = self._hosted_batch(conn, rows)
            row = rows[0]
            child = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (row['child_run_id'],)).fetchone()
            output = report()
            output.update(encounter_ref=selection['objects'][0]['resource'], ledger_missing_entries=[],
                ledger=[{'entry_id': 'fixture', 'verdict': 'checked_ok'}],
                material_coverage={'expected_complete': True}, issues=[])
            output['summary_notes'] = [{'text': '沿用的唯一内容'}]
            sealed = seal_submission(dict(output='原始原子结果', output_object=output, trace={}), run_id=child['run_id'],
                version=self.version, original_input=json.loads(child['inputs_json']))
            conn.execute('UPDATE general_runs SET output=%s, output_object_json=%s,trace_json=%s WHERE run_id=%s',
                         (sealed['output'], json.dumps(output), json.dumps(sealed['trace']), child['run_id']))
            child = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (child['run_id'],)).fetchone()
            receipt = results._receipt(child)
            current = str(uuid4())
            partial = dict(binding, run_id=current, private=dict(binding['private'], execution_scope='partial',
                revision_plan={'reuse': {selection['objects'][0]['item_key']: receipt}}))
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,
                runtime_mode,run_purpose,options_json,inputs_json,skill_version_snapshot_json)
                SELECT %s,skill_id,skill_version_id,user_id,input_text,status,created_at,runtime_mode,run_purpose,
                    %s,inputs_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s""",
                (current, json.dumps({bindings.KEY: partial}), self.parent))
            store.insert(conn, current, 0, selection['objects'][0]['resource'], reuse=receipt)
            fresh, source_id = str(uuid4()), rows[1]['child_run_id']
            fresh_item = selection['objects'][1]
            child_options = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (source_id,)).fetchone()
            options = json.loads(child_options['options_json'])
            options[bindings.STEP_KEY].update(run_id=fresh, parent_run_id=current, parent_binding_digest=digest(partial))
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,
                runtime_mode,run_purpose,options_json,inputs_json,output_object_json,skill_version_snapshot_json,parent_run_id)
                SELECT %s,skill_id,skill_version_id,user_id,input_text,status,created_at,runtime_mode,run_purpose,
                    %s,inputs_json,output_object_json,skill_version_snapshot_json,%s FROM general_runs WHERE run_id=%s''',
                (fresh, json.dumps(options), current, source_id))
            frozen = conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',
                                  (source_id,)).fetchone()
            conn.execute('''INSERT INTO encounter_run_bindings(run_id,encounter_id,version_id,context_json,created_at)
                SELECT %s,encounter_id,version_id,%s,created_at FROM encounter_run_bindings WHERE run_id=%s''',
                (fresh, json.dumps(dict(json.loads(frozen['context_json']), general_run_id=fresh)), source_id))
            store.insert(conn, current, 1, fresh_item['resource'], child_run_id=fresh)
            store.update(conn, store.items(conn, current)[1], status='success')
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.other,))
            projection = batch.summary(conn, current, user_id=self.owner)
            self.assertTrue(projection['items'][0].get('reused'), projection['items'][0])
            data = export_batch(conn, current, user_id=self.owner, role='member')
            path = register_export(conn, current, data, user_id=self.owner, role='member')
            rel = f"exports/{path.name}"
            workbook = str(list(load_workbook(BytesIO(data))['逐份汇总'].values))
            self.assertIn(child['run_id'], workbook)
            self.assertIn('沿用的唯一内容', workbook)
            self.assertEqual(batch.batch_parent_access(conn, current, self.other), (True, None))
            other_actor = load_user(conn, self.other)
            self.assertTrue(all(batch.item_record_readable(conn, item, other_actor, self.other)
                                for item in store.items(conn, current)))
            for reader, role in ((self.other, 'admin'), (self.owner, 'member')):
                download = lambda: resolve_accessible_artifact_path(conn, run_id=current, artifact_path=rel,
                                                                     user_id=reader, role=role)
                if reader == self.owner:
                    self.assertEqual(download().read_bytes(), data)
                    conn.execute("UPDATE general_runs SET output='changed' WHERE run_id=%s", (child['run_id'],))
                with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                    download()

    def test_partial_record_revocation_removes_only_feedback_with_unavailable_context(self):
        from psycopg.types.json import Jsonb
        from app.services import authoring_workspace_service as workspace, authoring_workspace_workflow as workflow
        from app.services.workspace_workflow_result import from_preview

        rows = self.save_reports(count=2)
        with self.connection() as conn:
            _, binding = self._hosted_batch(conn, rows)

            def preview(*_, **__):
                report = batch.summary(conn, self.parent, user_id=self.owner)
                return dict(run_id=self.parent, status='success', workspace_result=from_preview({'output_object': report}))

            units = workflow.project_preview(self.parent, preview())
            a, b = (dict(mark_id=str(index), run_id=self.parent, unit_id=unit['unit_id'],
                         unit_digest=unit['unit_digest'], text=text)
                    for index, (unit, text) in enumerate(zip(units, ('保留的合成标记', '撤权的合成标记'))))
            global_mark = dict(mark_id='whole', run_id=self.parent, unit_id=None,
                unit_digest=workspace.result_digest(self.parent, units), text='整份合成引用')
            refs = []
            for key, marks in (('allowed', [a]), ('hidden', [b]), ('mixed', [a, b]), ('whole', [global_mark])):
                source = f"general_authoring:trial_diagnosis:{binding['root_id']}:{key}"
                conn.execute('''INSERT INTO llm_call_audit(audit_call_id,logical_call_id,source_kind,source_id,user_id,run_id,
                    task_name,capability,provider_id,provider_name,api_base_fingerprint,model_id,model_alias,model_name,
                    config_version,generation_params_json)
                    VALUES(%s,%s,'sandbox',%s,%s,%s,'trial_diagnosis','chat','fixture','fixture','fixture',
                           'fixture','fixture','fixture',1,%s)''',
                    (str(uuid4()), key, source, self.owner, self.parent,
                     Jsonb({'workspace_diagnosis_response': {'text': f'audit-{key}'}})))
                refs.append(dict(source_id=source, mark_ids=[mark['mark_id'] for mark in marks],
                                 base_version_id=self.wrapper_id,
                                 **({'object_scoped': True} if key != 'allowed' else {})))
            ws = dict(root_id=binding['root_id'], adapter_key=workflow.KEY, workspace_revision=1,
                current=None, active_attempt_key=None, shape=None, review_target=None, materials={},
                attempts={'saved': dict(run_id=self.parent, version_id=self.wrapper_id, skill_id=self.sid,
                                        sequence=1, purpose='initial')},
                feedback={self.parent: dict(marks=[a, b, global_mark],
                    changes=[dict(mark_id=b['mark_id'], after='撤权的合成建议')], diagnosis_audit_refs=refs)})
            row = {'form_json': {'assets': []}, 'assist_json': {'workspace': ws}}
            with patch.object(workspace, '_preview', side_effect=preview), \
                    patch.object(workspace, '_partial_revision_bases', return_value={}):
                before, _ = workspace.project_workspace(conn, row, user_id=self.owner, is_admin=False, advance=False)
                self.assertEqual(len(before['feedback'][self.parent]['diagnoses']), 4)
                conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s',
                             (self.other, rows[1]['encounter_id']))
                after, _ = workspace.project_workspace(conn, row, user_id=self.owner, is_admin=False, advance=False)
            shown = after['feedback'][self.parent]
            self.assertEqual(shown['marks'], [a])
            self.assertEqual(shown['changes'], [])
            self.assertEqual([call['raw_response'] for call in shown['diagnoses']], [{'text': 'audit-allowed'}])
            self.assertEqual(len(after['views'][self.parent]['units']), 1)

    def test_export_uses_registered_validated_file_and_existing_download_gate(self):
        from app.services.batch_export_presentation import register_export
        from app.services.run_artifact_service import resolve_accessible_artifact_path
        self.save_reports()
        with self.connection() as conn:
            before = conn.execute('SELECT output_object_json,status FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()
            data = export_batch(conn, self.parent, user_id=self.owner)
            path = register_export(conn, self.parent, data, user_id=self.owner, role='member')
            self.assertEqual(path.read_bytes(), data)
            indexed = conn.execute('SELECT output_artifacts_json,output_object_json,status FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()
            artifacts = json.loads(indexed['output_artifacts_json'])
            self.assertEqual(len(artifacts), 1)
            self.assertEqual(resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=artifacts[0]['path'],
                user_id=self.owner, role='member'), path)
            self.assertEqual(indexed['output_object_json'], before['output_object_json'])
            self.assertEqual(indexed['status'], before['status'])
            with patch('app.services.batch_check_service.batch_read_access', return_value=(True, 'BATCH_RECORD_ACCESS_DENIED')):
                with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                    resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=artifacts[0]['path'], user_id=self.owner, role='member')
            register_export(conn, self.parent, data, user_id=self.owner, role='member')
            self.assertEqual(len(json.loads(conn.execute('SELECT output_artifacts_json FROM general_runs WHERE run_id=%s',
                (self.parent,)).fetchone()['output_artifacts_json'])), 1)
            with self.assertRaisesRegex(ValueError, 'INVALID_ARTIFACT_PATH'):
                resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path='../private', user_id=self.owner, role='member')

    def test_fresh_connection_reconstructs_and_xlsx_matches_canonical(self):
        self.save_reports()
        with self.connection() as conn:
            # Even with a stale parent snapshot, only the ledger/reports are used.
            conn.execute("UPDATE general_runs SET output_object_json='{}' WHERE run_id=%s", (self.parent,))
            projection = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertEqual([i['status'] for i in projection['items']], ['success', 'partial', 'not_completed'])
            self.assertEqual(projection['counts']['total'], 3)
            self.assertEqual(projection['counts']['issue_count'], 3)
            self.assertEqual(projection['counts']['blocked_issue_count'], 3)
            self.assertEqual(projection['counts']['not_checked_count'], 4)
            self.assertEqual(projection['counts']['ledger_not_applicable'], 1)
            excel = load_workbook(BytesIO(export_batch(conn, self.parent, user_id=self.owner)))
            self.assertEqual(excel['逐份汇总'].max_row, 4)
            self.assertEqual(excel['逐份汇总']['G2'].value, projection['items'][0]['report_url'])
            self.assertEqual(excel['逐份汇总']['Q2'].value.count('blocked detail'), 1)
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
                detail = get_skill_run_detail(conn, self.parent, user_id=self.owner, role='member', department=None, is_department_head=False)
            from app.services.skill_result_view_service import result_reader_view
            self.assertEqual(detail['analysis_result']['batch_check_summary'], result_reader_view(projection, role='member'))

    def test_historical_na_report_counts_separately_from_real_unchecked_report(self):
        rows = self.save_reports()
        with self.connection() as conn:
            for row, verdict, count in [(rows[0], 'not_applicable', 21), (rows[2], 'not_checked', 16)]:
                saved = report('not_completed')
                saved.update(encounter_ref={k: row[k] for k in ('encounter_id', 'version_id')}, issues=[],
                    ledger=[dict(entry_id=str(i), verdict=verdict) for i in range(count)], ledger_missing_entries=[],
                    material_coverage=dict(expected_count=count, delivered_count=count if verdict == 'not_applicable' else 0,
                        pending_count=0 if verdict == 'not_applicable' else count, expected_complete=verdict == 'not_applicable'))
                conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s', (json.dumps(saved), row['child_run_id']))
            result = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertEqual([r['status'] for r in result['items']], ['not_applicable', 'partial', 'not_completed'])
            self.assertEqual((result['counts']['not_applicable'], result['counts']['not_completed'], result['counts']['success']), (1, 1, 0))
            self.assertEqual(sum(result['counts'][key] for key in ('success', 'not_applicable', 'partial', 'not_completed', 'failed', 'not_run')), 3)
            excel = load_workbook(BytesIO(export_batch(conn, self.parent, user_id=self.owner)))
            self.assertEqual(excel['逐份汇总']['E2'].value, '无相关用药/不适用（检查已完成）')
            self.assertEqual(excel['逐份汇总']['E4'].value, '未完成')
            self.assertEqual(excel['逐份汇总']['J4'].value, 16)

    def test_missing_kb_warning_checks_reviewers_and_publish_requires_admin(self):
        from app.services import skill_service as skills
        with self.connection() as conn:
            self.assertTrue(skills._should_warn_missing_kb_bindings(self.skill, self.wrapper, conn=conn))
            changed = copy.deepcopy(self.definition)
            changed['nodes'][1]['config']['max_concurrency'] = 2
            self.assertTrue(skills._should_warn_missing_kb_bindings(self.skill,
                {**self.wrapper, 'compiled_dsl_json': json.dumps(changed)}, conn=conn))
            self.assertTrue(skills._should_warn_missing_kb_bindings(self.skill,
                {**self.wrapper, 'compiled_dsl_json': '{}'}, conn=conn))
            self.assertTrue(skills._should_warn_missing_kb_bindings(self.skill,
                {**self.version, 'runtime_mode': 'deep_agent', 'tool_runtime_tools_json': json.dumps({'enabled_tools': ['search_skill_kb']})}, conn=conn))
            with self.assertRaisesRegex(ValueError, 'batch_flow_owner_required'):
                skills.publish_version(conn, self.sid, self.wrapper_id, None, user_id=self.owner, is_admin=False)

    def test_revoked_one_record_is_shown_unavailable_without_its_content(self):
        rows = self.save_reports()
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, rows[1]['encounter_id']))
            conn.commit()
        with self.connection() as conn:
            result = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertEqual([i['status'] for i in result['items']], ['success', 'failed', 'not_completed'])
            hidden = result['items'][1]
            self.assertEqual(hidden['error_code'], 'workflow_batch_record_unavailable')
            self.assertTrue(hidden['safe_reason'])
            self.assertIsNone(hidden['report_url'])
            self.assertIsNone(hidden['issue_count'])
            self.assertEqual(hidden['issues'], [])
            self.assertEqual(hidden['record_identity'], {})
            self.assertNotIn('blocked detail', json.dumps(hidden, ensure_ascii=False))
            self.assertEqual(result['counts']['failed'], 1)
            self.assertEqual(result['counts']['issue_count'], 2)
            excel = load_workbook(BytesIO(export_batch(conn, self.parent, user_id=self.owner)))
            self.assertEqual(excel['逐份汇总'].max_row, 4)
            # The revoked record's own child report stays closed.
            self.assertIsNotNone(check_object_read_access(conn, table_name='general_runs', id_column='run_id',
                id_value=rows[1]['child_run_id'], user_id=self.owner, role='member', owner_column='user_id'))
            self.assertIsNone(check_object_read_access(conn, table_name='general_runs', id_column='run_id',
                id_value=self.parent, user_id=self.owner, role='member', owner_column='user_id'))
        with self.client() as client, patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
            for path in [f'/skill-runs/{self.parent}', f'/skill-runs/{self.parent}/batch-check',
                         f'/skill-runs/{self.parent}/batch-check/export']:
                response = client.get('/api/v1' + path)
                self.assertEqual(response.status_code, 200, path)
            body = client.get(f'/api/v1/skill-runs/{self.parent}/batch-check').json()['data']
            self.assertEqual(body['items'][1]['error_code'], 'workflow_batch_record_unavailable')
            self.assertEqual(sum('blocked detail' in json.dumps(i) for i in body['items']), 2)
            response = client.get(f"/api/v1/skill-runs/{rows[1]['child_run_id']}")
            self.assertEqual(response.status_code, 403, response.text)
            self.assertNotIn('blocked detail', response.text)

    def test_parent_detail_events_progress_carry_nothing_of_a_revoked_record(self):
        """The real batch coordinator writes the parent while every record is readable; revoke afterwards."""
        from app.schemas.skill_runs import BatchCheckCreateRequest
        from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
        from app.services import general_task_service as tasks, general_workflow_v2_service as v2
        from app.core.database import dumps_json
        import uuid
        resources = [self.raw()['record']] + [dict(zip(('encounter_id', 'version_id'), self.readable())) for _ in range(2)]
        def child(child_id, *args, **kwargs):
            with self.connection() as conn:
                ref = conn.execute('SELECT encounter_id,version_id FROM encounter_run_bindings WHERE run_id=%s', (child_id,)).fetchone()
            value = report('completed')
            value['encounter_ref'] = dict(ref)
            value['issues'][0]['problem'] = 'LEAKMARK-issue-' + ref['version_id']
            return {'status': 'success', 'output': 'LEAKMARK-output-' + ref['version_id'], 'output_object': value,
                    'patient_record_report_active': True, 'artifacts': []}
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.wrapper_id,))
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            conn.commit()
            payload = BatchCheckCreateRequest(skill_id=self.sid, skill_version_id=self.svid, encounters=resources, trial=True)
            parent = batch.create_batch(conn, payload, user_id=self.owner)['run_id']
            conn.commit()
            with patch.object(v2, 'require_workflow_v2_enabled'), patch.object(tasks, '_execute_deep_agent', side_effect=child):
                result = execute_general_workflow_v2(conn, parent_skill_id=self.sid, workflow_definition=self.definition,
                    input_text='', user_id=self.owner, is_admin=True, parent_run_id=parent, safe_mode=False,
                    runtime_file_ids=[], skill_version_id=self.wrapper_id, version_is_published=False,
                    run_purpose='studio_eval', workflow_inputs={'encounters': resources, 'focus': ''},
                    conn_factory=self.connection)
            self.assertTrue(result['batch_check_active'])
            rows = store.items(conn, parent)
            self.assertEqual([r['status'] for r in rows], ['success'] * 3)
            hidden, shown = rows[1]['version_id'], rows[0]['version_id']
            # Everything the completion step can persist on the parent row comes from this result.
            self.assertNotIn('LEAKMARK', json.dumps(result, default=str, ensure_ascii=False))
            conn.execute("""UPDATE general_runs SET status='success',output=%s,output_object_json=%s,
                workflow_trace_json=%s,trace_json=%s WHERE run_id=%s""",
                (result['output'] if isinstance(result['output'], str) else dumps_json(result['output']),
                 dumps_json(result['output_object']), dumps_json(result['workflow_trace']),
                 dumps_json({'agent_trace': result.get('trace') or {}, 'workflow_trace': result['workflow_trace']}), parent))
            conn.execute("""INSERT INTO encounter_identity_confirmations(confirmation_id,version_id,candidates_json,
                confirmed_values_json,config_version,match_result_json,confirmed_by,confirmed_at)
                VALUES(%s,%s,'[]',%s,'t','{}',%s,'2026-10-21')""", (str(uuid.uuid4()), hidden,
                json.dumps([{'field': 'medical_record_no', 'value': 'LEAKMARK-label'}]), self.owner))
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
            # Read it back as a formal batch so /events (production runs only) is reachable too.
            conn.execute("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s", (parent,))
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, rows[1]['encounter_id']))
            conn.commit()
            stored = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (parent,)).fetchone()
            events = conn.execute('SELECT * FROM general_run_events WHERE run_id=%s', (parent,)).fetchall()
            self.assertTrue(events)
            self.assertNotIn('LEAKMARK', json.dumps([dict(stored), *map(dict, events)], default=str, ensure_ascii=False))
        with self.client() as client, patch('app.services.skill_run_router_service._ensure_general_engine_enabled'), \
                patch('app.services.skill_run_router_service.check_run_technical_access', return_value=True):
            bodies = {}
            for name in ['', '/progress', '/events', '/batch-check']:
                response = client.get(f'/api/v1/skill-runs/{parent}{name}')
                self.assertEqual(response.status_code, 200, name)
                bodies[name] = response.text
        for name, text in bodies.items():
            self.assertNotIn('LEAKMARK-label', text, name)
            self.assertNotIn('LEAKMARK-issue-' + hidden, text, name)
            self.assertNotIn('LEAKMARK-output-' + hidden, text, name)
        # Readable siblings are still projected with their own issue text.
        self.assertIn('LEAKMARK-issue-' + shown, bodies['/batch-check'])
        self.assertIn('LEAKMARK-issue-' + shown, bodies[''])
        self.assertIn('workflow_batch_record_unavailable', bodies['/batch-check'])

    def test_record_unavailable_at_launch_is_listed_not_denying_the_batch(self):
        resources = [self.raw()['record'], dict(zip(('encounter_id', 'version_id'), self.readable()))]
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, resources[1]['encounter_id']))
            conn.commit()
        self.freeze(resources=resources)
        with self.connection() as conn:
            result = batch.summary(conn, self.parent, user_id=self.owner)
        self.assertEqual([i['status'] for i in result['items']], ['not_run', 'failed'])
        self.assertEqual(result['items'][1]['error_code'], 'workflow_batch_record_unavailable')
        self.assertEqual(result['counts']['total'], 2)

    def test_snapshot_artifact_still_requires_every_record_readable(self):
        from app.services.batch_export_presentation import register_export
        from app.services.run_artifact_service import resolve_accessible_artifact_path
        rows = self.save_reports()
        with self.connection() as conn:
            data = export_batch(conn, self.parent, user_id=self.owner)
            register_export(conn, self.parent, data, user_id=self.owner, role='member')
            path = json.loads(conn.execute('SELECT output_artifacts_json FROM general_runs WHERE run_id=%s',
                (self.parent,)).fetchone()['output_artifacts_json'])[0]['path']
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, rows[1]['encounter_id']))
            # A snapshot taken while the record was readable may hold its content.
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=path, user_id=self.owner, role='member')

    def test_authorized_blueprint_package_and_analysis_are_revoked_as_a_pair(self):
        from datetime import datetime, timezone
        from app.api.v1 import chat
        from app.schemas.report_blueprint import Prose, default_blueprint
        from app.services import batch_report_service as reports, general_task_service as tasks
        from tests.unit.test_report_blueprint import unzip

        rows = self.save_reports(2)
        blueprint = default_blueprint()
        blueprint.batch.parts.append(Prose(kind='prose', id='analysis', title='分析', requirement='说明后续做法。'))
        with self.connection() as conn:
            conn.execute("""UPDATE general_runs SET status='success',ended_at=%s,
                skill_version_snapshot_json=jsonb_set(COALESCE(skill_version_snapshot_json,'{}')::jsonb,
                    '{output_schema}',%s::jsonb)::text WHERE run_id=%s""",
                (datetime.now(timezone.utc).isoformat(), json.dumps({'report_blueprint': blueprint.model_dump(mode='json')}),
                 self.parent))
        base = f'/api/v1/skill-runs/{self.parent}/batch-report'
        response = dict(content=json.dumps({'sentences': [{'text': '建议复核原始资料。', 'group': ''}]}))
        with self.client() as client, patch.object(reports, 'get_conn', self.connection), \
                patch.object(chat, 'get_conn', self.connection), patch.object(reports, 'enqueue_report', AsyncMock()), \
                patch.object(tasks, '_call_llm_with_tools', return_value=response) as model:
            client.app.include_router(chat.router, prefix='/api/v1')
            paths = []
            for _ in range(2):
                self.assertEqual(client.post(base).status_code, 200)
                reports.run_report(self.parent)
                result = client.get(base).json()['data']
                self.assertEqual(result['status'], 'done', result)
                paths = [f'/api/v1/chat/artifacts/{self.parent}/' + result[key] for key in ('docx_path', 'xlsx_path')]
                word, workbook = [client.get(path) for path in paths]
                self.assertEqual((word.status_code, workbook.status_code), (200, 200))
                self.assertIn('建议复核原始资料'.encode(), unzip(word.content)['word/document.xml'])
                self.assertIn('完整检查台账', load_workbook(BytesIO(workbook.content)).sheetnames)
            self.assertEqual(model.call_count, 2)
            with self.client(self.other) as reader:
                self.assertEqual(reader.post(base).status_code, 403)
            with self.connection() as conn:
                conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, rows[1]['encounter_id']))
            for path in [base, *paths]:
                self.assertEqual(client.get(path).status_code, 403)
            self.assertEqual(client.post(base).status_code, 403)
            self.assertEqual(model.call_count, 2)

    def test_parent_never_uses_shared_general_acl(self):
        self.save_reports()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET visibility_scope='shared',department_id=NULL WHERE run_id=%s", (self.parent,))
            with self.assertRaises(HTTPException): batch.summary(conn, self.parent, user_id=self.other)
            self.assertEqual(check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=self.parent,
                user_id=self.other, role='member', owner_column='user_id'), 'BATCH_RECORD_ACCESS_DENIED')

    def test_live_disabled_actor_denied(self):
        self.save_reports()
        with self.connection() as conn:
            conn.execute('UPDATE users SET is_active=FALSE WHERE user_id=%s', (self.owner,))
            with self.assertRaises(HTTPException): batch.summary(conn, self.parent, user_id=self.owner)

    def test_pending_and_failure_do_not_disappear_or_claim_zero(self):
        self.freeze()
        with self.connection() as conn:
            rows = store.items(conn, self.parent)
            store.update(conn, rows[1], status='failed', error_code='workflow_batch_child_failed')
            result = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertEqual([i['status'] for i in result['items']], ['not_run', 'failed', 'not_run'])
            self.assertEqual(result['counts']['counts_unknown'], 3)
            self.assertTrue(result['unfinished'])

    def test_export_private_no_store_and_live_search(self):
        self.save_reports()
        with self.client() as client:
            response = client.get(f'/api/v1/skill-runs/{self.parent}/batch-check/export')
            self.assertEqual(response.status_code, 200, response.text[:100] if response.status_code != 200 else '')
            self.assertEqual(response.headers['cache-control'], 'private, no-store')
            self.assertEqual(load_workbook(BytesIO(response.content))['逐份汇总'].max_row, 4)
            self.assertEqual(client.get('/api/v1/patient-records/encounters?q=nonexistent').json()['data']['total'], 0)

    def test_admin_trial_allows_unpublished_wrapper_but_formal_and_draft_child_are_denied(self):
        from app.schemas.skill_runs import BatchCheckCreateRequest
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.wrapper_id,))
            with self.assertRaises(HTTPException): batch.available_wrapper(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner)
            with self.assertRaises(HTTPException): batch.available_wrapper(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner, trial=True)
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            conn.commit()
        with self.connection() as conn:
            selected = batch.available_wrapper(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner, trial=True)
            self.assertEqual(selected['skill_version_id'], self.wrapper_id)
            payload = BatchCheckCreateRequest(skill_id=self.sid, skill_version_id=self.svid, encounters=[self.raw()['record']], trial=True)
            created = batch.create_batch(conn, payload, user_id=self.owner)
            parent = conn.execute('SELECT run_purpose,inputs_json FROM general_runs WHERE run_id=%s', (created['run_id'],)).fetchone()
            self.assertEqual(parent['run_purpose'], 'studio_eval')
            self.assertFalse(json.loads(parent['inputs_json'])['_batch_check']['wrapper_published_at_launch'])
            self.assertEqual(len(store.items(conn, created['run_id'])), 1)
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
                detail = get_skill_run_detail(conn, created['run_id'], user_id=self.owner, role='admin', department=None, is_department_head=False)
            self.assertEqual(detail['analysis_result']['batch_check_summary']['counts']['not_run'], 1)
            # The trial follows the same V2 ledger coordinator (fake child only).
            from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
            from app.services import general_task_service as tasks, general_workflow_v2_service as v2
            def saved(child_id, *args, **kwargs):
                value = report('partial')
                value['encounter_ref'] = self.raw()['record']
                return {'status': 'success', 'output': 'synthetic', 'output_object': value,
                        'patient_record_report_active': True, 'artifacts': []}
            conn.commit()
            with patch.object(v2, 'require_workflow_v2_enabled'), patch.object(tasks, '_execute_deep_agent', side_effect=saved):
                result = execute_general_workflow_v2(conn, parent_skill_id=self.sid, workflow_definition=self.definition,
                    input_text='', user_id=self.owner, is_admin=True, parent_run_id=created['run_id'], safe_mode=False,
                    runtime_file_ids=[], skill_version_id=self.wrapper_id, version_is_published=False,
                    run_purpose='studio_eval', workflow_inputs={'encounters': [self.raw()['record']], 'focus': ''},
                    conn_factory=self.connection)
            self.assertTrue(result['batch_check_active'])
            self.assertEqual(store.items(conn, created['run_id'])[0]['status'], 'success')
            self.assertEqual(batch.summary(conn, created['run_id'], user_id=self.owner)['counts']['partial'], 1)
            from app.services.skill_run_router_service import get_skill_run_progress, cancel_skill_run
            import asyncio
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
                progress = get_skill_run_progress(conn, created['run_id'], user_id=self.owner, role='admin', department=None, is_department_head=False, after_seq=0)
                self.assertEqual(progress['run_id'], created['run_id'])
                cancelled = asyncio.run(cancel_skill_run(conn, created['run_id'], user_id=self.owner, role='admin', department=None, is_department_head=False))
                self.assertEqual(cancelled['status'], 'cancelled')
            # An unpublished child still cannot enter either formal or trial composition.
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.svid,))
            with self.assertRaises((HTTPException, ValueError)):
                batch.available_wrapper(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner, trial=True)
