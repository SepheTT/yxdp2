"""Two-step chain through the real workflow executor: what the second step receives and what readers get back."""
from tests.support import test_env  # noqa: F401

import asyncio
from copy import deepcopy
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.core.database import dumps_json, fetch_one, loads_json, utc_now_iso
from app.schemas.auth import CurrentUser
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_workflow as workflow
from app.services import general_task_service as tasks
from app.services import managed_workflow, workspace_material_binding as bindings
from app.services import skill_run_service as runner
from app.services import skill_service
from app.services import workspace_workflow_chain as chains
from app.services import workspace_workflow_material as materials
from app.services import workspace_workflow_result as results
from app.services import skill_reference_scope_service as refs
from app.services.common_result_exit_service import submit_result
from app.services.runtime_limits import freeze_version
from app.api.v1 import skill_test, skills
from tests.unit import authoring_workspace_contract_pg as pg
from tests.unit.authoring_workspace_contract_fixtures import CASES

FACTS = CASES['fixed-workflow', materials.CHAIN]['01']
REAL_RUN_SKILL_SYNC = tasks.run_skill_sync
GOOD = '合成可核对的第二步段落。'
# Default conclusion words make the real evidence floor audit (and keep) this text.
RAW = '合成依据对不上的第二步原答：该药禁用于孕妇，不推荐使用'


class ChainExecutionPG(pg.FrozenWorkspacePG, unittest.TestCase):
    """Drives ``execute_general_workflow_v2``; only the two step children's model work is synthetic."""

    def setUp(self):
        super().setUp()
        self.received = []
        self.revoked_ref = None
        self.revoke_on_run = False
        self.include_raw = False

    def tamper_receipt(self, trace):
        """Break one first-step receipt seal; the main file itself stays readable."""
        sources = trace['knowledge_grounding']['sources']
        self.assertGreaterEqual(len(sources), 2, 'the synthetic file must give two cited entries')
        source = sources[-1]
        source['receipt_seal'] = '0' * len(source['receipt_seal'])
        self.revoked_ref = source['source_ref']
        return source['excerpt']

    def fake_child(self, conn, *, skill_id, version, general_input, run_id_override, parent_run_id=None,
                   run_purpose='studio_eval', options_override=None, runtime_file_ids=(), **rest):
        if parent_run_id is None:
            # The parent run itself (stream entry) goes through the real task runner.
            return REAL_RUN_SKILL_SYNC(conn, skill_id=skill_id, version=version, general_input=general_input,
                run_id_override=run_id_override, run_purpose=run_purpose, options_override=options_override,
                runtime_file_ids=runtime_file_ids, **rest)
        node = options_override['workflow_node_id']
        self.received.append((node, deepcopy(general_input), list(runtime_file_ids)))
        child, options = run_id_override, {}
        bindings.bind_child_material(conn, version, options, run_id=child, user_id=self.user,
            run_purpose=run_purpose, parent_run_id=parent_run_id, node_id=node, object_key='root',
            inputs=general_input, input_files=list(runtime_file_ids))
        if node == materials.CHAIN_READER:
            file_id = general_input[materials.CHAIN_FILE_FIELD]
            from app.services import authoring_workspace_document as document
            opened = document.files.open_material(conn, file_id=file_id, user_id=self.user)
            shape = loads_json(version['output_schema_json'], {})['author_shape']
            sealed = self.document_output(conn, opened, run_id=child, version_id=version['skill_version_id'], shape=shape)
            if self.revoke_on_run:
                self.revoked_text = self.tamper_receipt(sealed['trace'])
            snapshot = {bindings.KEY: bindings.declaration(version), '_runtime_limits': freeze_version(conn, version)}
            inputs, files = general_input, [file_id]
        else:
            handoff = json.loads(general_input[materials.CHAIN_HANDOFF_FIELD])
            basis = next(iter(handoff['units'][0]['cells'].values()))
            second = {'paragraphs': [{'text': GOOD, 'basis': basis}] + (
                [{'text': RAW, 'basis': '第一步没有交出的编造依据'}] if self.include_raw else [])}
            # The real common exit: evidence floor audit, then the seal.
            sealed = submit_result(dict(output=json.dumps(second, ensure_ascii=False), output_object=second),
                version=version, original_input=general_input, sources=[], run_id=child)
            snapshot = {'_runtime_limits': freeze_version(conn, version)}
            inputs, files = general_input, []
        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
            input_text,created_at,parent_run_id,options_json,inputs_json,input_files_json,output,output_object_json,
            trace_json,skill_version_snapshot_json) VALUES(%s,%s,%s,%s,%s,'success','',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (child, skill_id, version['skill_version_id'], self.user, run_purpose, utc_now_iso(), parent_run_id,
             dumps_json(options), dumps_json(inputs), dumps_json(files), sealed['output'],
             dumps_json(sealed['output_object']), dumps_json(sealed['trace']), dumps_json(snapshot)))
        return dict(sealed, run_id=child, status='success', run_purpose=run_purpose)

    def deliver_workflow(self, conn, run_id, text, *, incomplete=False):
        """Run the saved chain through the real executor and persist it as the task runner does."""
        from app.services.general_workflow_v2_runtime import execute_general_workflow_v2

        run = bindings.saved_row(conn, run_id)
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (run['skill_version_id'],))
        _, _, binding, selection = bindings.read_binding(conn, run, user_id=self.user, version=version)
        graph, steps = managed_workflow.validate_frozen(conn, version, user_id=self.user)
        conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (run_id,))
        conn.commit()
        with patch.object(tasks, 'run_skill_sync', side_effect=self.fake_child), \
                patch('app.services.general_workflow_v2_runtime._default_conn_factory', self.connection), \
                patch('app.core.database.get_conn', self.connection):
            result = execute_general_workflow_v2(conn, parent_skill_id=version['skill_id'], parent_run_id=run_id,
                workflow_definition=graph, skill_version_id=version['skill_version_id'], evidence_version=version,
                input_text='', user_id=self.user, is_admin=False, run_purpose=run['run_purpose'], safe_mode=False,
                runtime_file_ids=[selection['objects'][0]['file_id']], runtime_options={},
                conn_factory=self.connection)
        self.assertEqual(result['status'], 'success', result.get('error'))
        result = workflow.accept_runtime_result(result, version=version, run_id=run_id, original_input={})
        author = workflow.project_author_result(version, result)
        from app.services.trace_view_service import build_general_run_trace_payload
        # Persisted with the same unified trace payload the task runner writes.
        unified = build_general_run_trace_payload(runtime_mode='workflow', result=result, version=version,
            status='success', run_id=run_id, agent_trace=result.get('trace'), workflow_trace=result['workflow_trace'],
            knowledge_grounding=result.get('knowledge_grounding'))
        conn.execute("""UPDATE general_runs SET status='success',ended_at=%s,output=%s,output_object_json=%s,
            trace_json=%s,workflow_trace_json=%s,author_result_json=%s WHERE run_id=%s""",
            (utc_now_iso(), result['output'], dumps_json(result['output_object']), dumps_json(unified),
             dumps_json(result['workflow_trace']), dumps_json(author) if author else None, run_id))
        conn.commit()
        child = next(node['child_run_id'] for node in result['workflow_trace']['nodes']
                     if node['node_id'] == materials.CHAIN_READER)
        return SimpleNamespace(run=run_id, skill=version['skill_id'], version=version['skill_version_id'],
            source=refs.meta(version)['form_source']['form_draft_id'], selection=selection, binding=binding,
            graph=graph, step=steps[graph['frozen_dependencies']['skills'][materials.CHAIN_READER]['skill_version_id']],
            node=materials.CHAIN_READER, object_key='root', child=child)

    def handed(self, run_index=-1):
        handoffs = [json.loads(inputs[materials.CHAIN_HANDOFF_FIELD]) for node, inputs, _ in self.received
                    if node == materials.CHAIN_WRITER]
        return handoffs[run_index]

    def test_second_step_receives_only_entries_the_first_step_reader_verifies(self):
        self.revoke_on_run = self.include_raw = True
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.CHAIN, FACTS, incomplete=True)
            raw = fetch_one(conn, 'SELECT output FROM general_runs WHERE run_id=%s', (saved.child,))['output']
        self.assertIn(self.revoked_text, raw)  # the child's own output still carries the broken entry
        handoff = self.handed()
        delivered = json.dumps(handoff, ensure_ascii=False)
        self.assertNotIn(self.revoked_text, delivered)
        self.assertEqual(len(handoff['units']), 1)
        # The writer saw no file, and what it received is exactly the verified entry of the readback.
        self.assertEqual([files for node, _, files in self.received if node == materials.CHAIN_WRITER], [[]])
        first, second = saved.preview['workspace_result']['report']['steps']
        self.assertEqual([row['state'] for row in first['rows']], ['verified', 'manual_required'])
        self.assertEqual([item['state'] for item in second['paragraphs']], ['verified', 'manual_required'])

    def assert_readers_withhold(self, run_id):
        with self.connection() as conn:
            trace = fetch_one(conn, 'SELECT workflow_trace_json,run_purpose FROM general_runs WHERE run_id=%s', (run_id,))
            self.assertIn(RAW, trace['workflow_trace_json'])  # the saved trace still holds the raw answer
            writer = next(node['child_run_id'] for node in json.loads(trace['workflow_trace_json'])['nodes']
                          if node['node_id'] == materials.CHAIN_WRITER)
            saved_writer = fetch_one(conn, 'SELECT output,trace_json FROM general_runs WHERE run_id=%s', (writer,))
            self.assertIn(RAW, saved_writer['output'])
            # The real evidence floor audited the unchecked paragraph and kept its original text.
            floor = json.loads(saved_writer['trace_json'])['evidence_floor']
            self.assertTrue(floor['findings'])
            self.assertIn(RAW, floor['original_output'])
            if trace['run_purpose'] == 'studio_eval':
                preview = skill_test._project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=False)
                text = json.dumps(preview, ensure_ascii=False, default=str)
                self.assertNotIn(RAW, text)
                self.assertIn(GOOD, text)
                self.assertTrue(preview['workflow_trace']['nodes'])
            else:
                # The MCP status tool reads runs through get_general_task + public_payload.
                for target in (run_id, writer):
                    task = bindings.public_payload(tasks.get_general_task(conn, target, reader_user_id=self.user))
                    text = json.dumps(task, ensure_ascii=False, default=str)
                    self.assertNotIn(RAW, text, target)
                    self.assertIn(GOOD, text, target)
        owner = self.client()
        checked = 0
        for target in (run_id, writer):
            for route in (f'/api/v1/skill-runs/{target}', f'/api/v1/skill-runs/{target}/result-view',
                          f'/api/v1/skill-editor/previews/{target}', f'/api/v1/general-tasks/{target}'):
                response = owner.get(route)
                self.assertNotIn(RAW, response.text, route)
                checked += response.status_code == 200
        self.assertGreater(checked, 0)

    def test_readers_never_get_withheld_second_step_text(self):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.CHAIN, FACTS)
            self.publish_workflow(conn, saved)
        self.include_raw = True
        with self.connection() as conn:
            trial = self.freeze_workflow(conn, materials.CHAIN, FACTS, incomplete=True)
        self.assert_readers_withhold(trial.run)
        formal = self.launch_workflow(saved)
        with self.connection() as conn:
            self.deliver_workflow(conn, formal, FACTS['text'])
        self.assert_readers_withhold(formal)

    def test_streamed_trial_sends_only_the_checked_readback(self):
        from app.services import skill_run_service as streaming

        self.include_raw = True
        actor = CurrentUser(self.user, 'member', '合成作者', 'offline')
        with self.connection() as conn:
            reserved = self.freeze_workflow(conn, materials.CHAIN, FACTS, reserve_only=True, legacy_chain=True)
            conn.commit()

            async def run():
                response, run_id = await workspace.start_attempt(conn, actor=actor, **reserved.request)
                return run_id, ''.join([part async for part in response.body_iterator])

            with patch.object(tasks, 'run_skill_sync', side_effect=self.fake_child), \
                    patch.object(streaming, 'get_conn', self.connection), patch.object(tasks, 'get_conn', self.connection), \
                    patch('app.services.general_workflow_v2_runtime._default_conn_factory', self.connection), \
                    patch('app.core.database.get_conn', self.connection):
                run_id, stream = asyncio.run(run())
        deltas = ''.join(json.loads(line[2:]) for line in stream.splitlines() if line.startswith('0:'))
        self.assertNotIn(RAW, stream)
        self.assertNotIn(RAW, deltas)
        self.assertIn(GOOD, deltas)
        self.assertEqual(json.loads(deltas)['kind'], results.CHAIN_PROFILE)
        # The task runner persisted the run; every reader route of it withholds the raw answer too.
        self.assert_readers_withhold(run_id)

    def test_published_v1_chain_can_be_reactivated_with_its_original_source(self):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.CHAIN, FACTS, legacy_chain=True)
            self.publish_workflow(conn, saved)
            query = 'SELECT * FROM skill_versions WHERE skill_version_id=%s'
            published = fetch_one(conn, query, (saved.version,))
            declared = bindings.declaration(published)
            self.assertEqual(chains.profile(declared['requirements']), chains.PROFILE_V1)
            self.assertEqual(declared['author_hash'], refs.digest(saved.original))
            self.assertEqual(published['logic_notes'], saved.original)

        with self.client(self.admin, 'admin') as http:
            http.app.include_router(skills.router, prefix='/api/v1')
            response = http.post(f'/api/v1/skills/{saved.skill}/rollback', json={'target_version': saved.version})
        self.assertEqual(response.status_code, 200, response.text)
        with self.connection() as conn:
            restored = fetch_one(conn, query, (saved.version,))
            self.assertEqual(restored['is_published'], 1)
            self.assertEqual(bindings.declaration(restored), declared)

    def test_real_trial_passes_unread_location_to_writer_and_keeps_local_conclusion(self):
        from docx import Document
        from docx.oxml import OxmlElement
        from app.services import skill_run_service as streaming

        source = Document()
        quote = '第一条可核对原文。'
        source.add_paragraph(quote)
        source.add_paragraph().add_run()._element.append(OxmlElement('w:drawing'))
        data = BytesIO()
        source.save(data)
        file_id = self.asset('mixed-chain.docx', data.getvalue())
        actor = CurrentUser(self.user, 'member', '合成作者', 'offline')
        calls = []

        def model(messages, tools, **kwargs):
            if any(tool['function']['name'] == 'submit_file_result' for tool in tools):
                calls.append('reader')
                delivered = next(json.loads(message['content']) for message in messages if message['role'] == 'tool')
                window = next(item for item in delivered['windows'] if quote in item['text'])
                citations = [dict(source_ref=window['source_ref'], start=window['start'], end=window['end'], quote=window['text'])]
                rows = [dict(cells={f'field_{i}': window['text'] for i in range(1, len(FACTS['shape']['columns'])+1)},
                             citations=citations)]
                return dict(content='', tool_calls=[dict(id='submit', type='function', function=dict(
                    name='submit_file_result', arguments=json.dumps({'rows': rows}, ensure_ascii=False)))])
            calls.append('writer')
            prompt = json.dumps(messages, ensure_ascii=False)
            self.assertIn('known_gaps', prompt)
            self.assertIn('原文第 2 处', prompt)
            paragraphs = [dict(text=GOOD, basis=quote), dict(text='全文没有其他内容。', basis=quote)]
            return dict(content=json.dumps({'paragraphs': paragraphs}, ensure_ascii=False), tool_calls=[])

        async def launch(conn, request):
            response, run_id = await workspace.start_attempt(conn, actor=actor, **request)
            stream = ''.join([part async for part in response.body_iterator])
            return run_id, stream

        with self.connection() as conn, patch.object(self, 'workflow_material', return_value={'file_id': file_id}), \
                patch.object(tasks, '_call_llm_with_tools', side_effect=model), \
                patch.object(streaming, 'get_conn', self.connection), patch.object(tasks, 'get_conn', self.connection), \
                patch('app.services.general_workflow_v2_runtime._default_conn_factory', self.connection), \
                patch('app.core.database.get_conn', self.connection):
            reserved = self.freeze_workflow(conn, materials.CHAIN, FACTS, reserve_only=True)
            conn.commit()
            run_id, stream = asyncio.run(launch(conn, reserved.request))
        self.assertEqual(calls, ['reader', 'writer'], stream[:800])
        response = self.client().get(f'/api/v1/skill-editor/previews/{run_id}')
        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()['workspace_result']['report']
        self.assertEqual(report['completion']['status'], 'complete')
        local, global_claim = report['steps'][1]['paragraphs']
        self.assertEqual((local['state'], local['text']), ('verified', GOOD))
        self.assertEqual(global_claim['state'], 'manual_required')
        self.assertIsNone(global_claim['text'])
        self.assertIn('原文第 2 处', global_claim['reason'])

    def test_reused_first_step_hands_on_only_what_still_verifies(self):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.CHAIN, FACTS)
            self.assertEqual(len(self.handed()['units']), 2)
            # Afterwards one receipt of the base run's first step stops verifying.
            row = fetch_one(conn, 'SELECT trace_json FROM general_runs WHERE run_id=%s', (saved.child,))
            trace = json.loads(row['trace_json'])
            revoked = self.tamper_receipt(trace)
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s', (dumps_json(trace), saved.child))
            conn.commit()
            identity = dict(user_id=self.user, is_admin=False)
            base = dict(run_id=saved.run, version_id=saved.version)
            _, state, _ = workspace._owned(conn, saved.root, self.user)
            unit = workflow.project_preview(saved.run, saved.preview)[1]
            workspace.update_workspace(conn, root_id=saved.root, **identity,
                expected_workspace_revision=state['workspace_revision'], feedback_run_id=saved.run,
                marks=[dict(mark_id=str(uuid4()), run_id=saved.run, unit_id=unit['unit_id'],
                            unit_digest=unit['unit_digest'], text='只重跑第二步')])
            _, state, _ = workspace._owned(conn, saved.root, self.user)
            impact = workspace.revision_impact(conn, state, workflow, base, **identity)
            args = dict(root_id=saved.root, base_version_id=saved.version, base_run_id=saved.run,
                        expected_workspace_revision=state['workspace_revision'], purpose='revision',
                        request_key=str(uuid4()), expected_impact_digest=impact['impact_digest'])
            attempt = workspace.reserve_attempt(conn, **args, **identity)
            self.assertEqual(set(attempt['revision_plan']['reuse']), {materials.CHAIN_READER})
            actor = CurrentUser(self.user, 'member', '合成作者', 'offline')
            response, run_id = asyncio.run(workspace.start_attempt(conn, actor=actor, **args))
            self.assertEqual(response.status_code, 200)
            self.deliver_workflow(conn, run_id, FACTS['text'])
        self.assertEqual([node for node, _, _ in self.received][-1], materials.CHAIN_WRITER)
        self.assertNotIn(materials.CHAIN_READER, [node for node, _, _ in self.received[3:]])
        handoff = self.handed()
        self.assertEqual(len(handoff['units']), 1)
        self.assertNotIn(revoked, json.dumps(handoff, ensure_ascii=False))

    def test_saved_export_needs_the_step_results_it_was_rendered_from(self):
        from app.services.run_artifact_service import resolve_accessible_artifact_path

        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.CHAIN, FACTS)
        exported = self.client().get(f'/api/v1/skill-runs/{saved.run}/result-view/export')
        self.assertEqual(exported.status_code, 200, exported.text)
        with self.connection() as conn:
            artifacts = loads_json(fetch_one(conn, 'SELECT output_artifacts_json FROM general_runs WHERE run_id=%s',
                                             (saved.run,))['output_artifacts_json'], [])
            path = artifacts[-1]['path']
            read = lambda: resolve_accessible_artifact_path(conn, run_id=saved.run, artifact_path=path,
                                                            user_id=self.user, role='member').read_bytes()
            self.assertEqual(read(), exported.content)
            # The main file keeps its owner and version; only a first-step receipt stops verifying.
            row = fetch_one(conn, 'SELECT trace_json FROM general_runs WHERE run_id=%s', (saved.child,))
            trace = json.loads(row['trace_json'])
            self.tamper_receipt(trace)
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s', (dumps_json(trace), saved.child))
            conn.commit()
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                read()

    def test_formal_run_page_offers_the_library_material_the_chain_declared(self):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.CHAIN, FACTS)
            self.publish_workflow(conn, saved)
            config = runner.get_run_config_v2(conn, saved.skill, user_id=self.user, is_admin=False)
        self.assertTrue(config['can_run'], config.get('block_reason'))
        policy = config['material_policy']
        self.assertEqual((policy['source'], policy['field'], policy['required']), ('library', 'material', True))
        self.assertIn('.pdf', policy['extensions'])
        # The declared field is the published graph's own start field.
        start = next(node for node in saved.graph['nodes'] if node['id'] == 'start')
        self.assertEqual([field['key'] for field in start['config']['fields']], [policy['field']])
        # The library file the page offers is what the formal launch accepts.
        run_id = self.launch_workflow(saved)
        with self.connection() as conn:
            _, _, _, material = bindings.read_binding(conn, bindings.saved_row(conn, run_id), user_id=self.user)
        self.assertEqual(material['objects'][0]['file_id'], saved.material['file_id'])


if __name__ == '__main__':
    unittest.main()


class SectionFormalMaterialPG(pg.FrozenWorkspacePG, unittest.TestCase):
    """Section workflows offer their main PDF on the formal run page under the graph's own start field."""

    def published(self, *, material_field=True):
        from app.services import document_section_organize as sections

        real = sections.definition
        with patch.object(workflow.sections, 'definition',
                          side_effect=lambda *a, **k: real(*a, **{**k, 'material_field': material_field})), \
                self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.SECTIONS, CASES['fixed-workflow', materials.SECTIONS]['01'])
            self.publish_workflow(conn, saved)
            config = runner.get_run_config_v2(conn, saved.skill, user_id=self.user, is_admin=False)
        return saved, config

    def frozen_material(self, run_id):
        with self.connection() as conn:
            _, _, _, material = bindings.read_binding(conn, bindings.saved_row(conn, run_id), user_id=self.user)
        return material['manifest']['file_id']

    def test_policy_field_is_the_start_field_and_the_library_pdf_launches(self):
        saved, config = self.published()
        self.assertTrue(config['can_run'], config.get('block_reason'))
        policy = config['material_policy']
        self.assertEqual((policy['source'], policy['required'], policy['extensions']), ('library', True, ['.pdf']))
        start = next(node for node in saved.graph['nodes'] if node['id'] == 'start')
        self.assertIn(policy['field'], [field['key'] for field in start['config']['fields'] if field['type'] == 'file'])
        self.assertIn(policy['field'], [field['key'] for field in config['input_schema']['fields']])
        run_id = self.launch_workflow(saved, inputs={policy['field']: saved.material['file_id']})
        self.assertEqual(self.frozen_material(run_id), saved.material['file_id'])
        # A different file named in the field than the run file is refused.
        with patch.object(tasks, '_EXECUTOR'):
            refused = self.client().post('/api/v1/skill-runs', json={
                'skill_id': saved.skill, 'skill_version_id': saved.version,
                'general_input': {policy['field']: 'another-file'}, 'input_files': [saved.material['file_id']],
                'runtime_options': {'options': {}}})
        self.assertNotEqual(refused.status_code, 200)

    def test_a_published_version_frozen_without_the_field_still_launches_from_the_run_file(self):
        saved, config = self.published(material_field=False)
        start = next(node for node in saved.graph['nodes'] if node['id'] == 'start')
        self.assertNotIn(config['material_policy']['field'], [field['key'] for field in start['config']['fields']])
        self.assertTrue(config['can_run'], config.get('block_reason'))
        run_id = self.launch_workflow(saved)
        self.assertEqual(self.frozen_material(run_id), saved.material['file_id'])


class ChainEarlyStopExportPG(pg.FrozenWorkspacePG, unittest.TestCase):
    def test_excel_names_the_step_that_was_not_delivered(self):
        from io import BytesIO
        from openpyxl import load_workbook

        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.CHAIN, FACTS, incomplete=True)
        exported = self.client().get(f'/api/v1/skill-runs/{saved.run}/result-view/export')
        self.assertEqual(exported.status_code, 200, exported.text)
        book = load_workbook(BytesIO(exported.content), read_only=True)
        try:
            cells = [str(value) for sheet in book for row in sheet.values for value in row if value is not None]
        finally:
            book.close()
        self.assertTrue(any('本次未交付' in cell for cell in cells), cells)
