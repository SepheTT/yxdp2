"""Completeness and trust-boundary contracts through the saved workspace hosts."""
from tests.support import test_env  # noqa: F401

import asyncio
from copy import deepcopy
from io import BytesIO
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from openpyxl import load_workbook

from app.mcp import tools as mcp_tools
from app.mcp.identity import McpIdentity
from app.services import authoring_form_service as forms
from app.services import workspace_material_binding as bindings
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.check_result_completion import batch_counts, derive
from app.services.common_result_exit_service import verify_submission
from app.services.skill_result_view_service import run_view
from tests.unit.authoring_workspace_contract_fixtures import CASES
from tests.unit import authoring_workspace_contract_pg as pg
from tests.unit import test_record_writing_deterministic as writing
from tests.unit.test_mcp_upload_file import _FakeMCP


def check_report(text):
    return dict(schema_version='check_items/v1', completion={'expected_pairs': 2}, items=[
        dict(object_id='synthetic-alpha', check_id='same-rule', object_name='合成材料甲', check_label=text,
             conclusion_code='issue', completion_state='checked', reason='合成问题'),
        dict(object_id='synthetic-beta', check_id='same-rule', object_name='合成材料乙', check_label=text,
             conclusion_code='manual_required', completion_state='manual_required', reason='等人工核对'),
    ])


class WorkspaceCoverageContract(pg.FrozenWorkspacePG, unittest.TestCase):
    def coverage_batch(self, key, facts):
        version = None
        if key == 'record-writing':
            host, full = writing.audited(facts['text'], candidate=facts['text'] + '[S1]')
            report = full['output_object']
            version = host.version
        elif key == 'document-file':
            with self.connection() as conn:
                report = self.freeze(conn, key, text=facts['text'], shape=facts['shape']).report
        else:
            report = check_report(facts['text'])
        resolved = derive(report, status='success', version=version)
        self.assertEqual(resolved['state'], 'complete', resolved)
        missing = derive({}, status='success')
        unavailable = derive({}, status='failed')
        pending = derive({}, status='running')
        counts = batch_counts([resolved, missing, unavailable, pending])
        self.assertEqual(counts['total'], facts['batch_size'])
        self.assertEqual(counts['completed'], 1)
        self.assertEqual(counts['incomplete'], 1)
        self.assertEqual(counts['processing'], 1)
        self.assertEqual(counts['coverage_unknown'], 1)
        self.assertFalse(missing['can_claim_clear'])

    def delivered_units(self, key, facts):
        complete_report = check_report(facts['text']) if facts['report_schema'] == 'check_items/v1' else None
        with self.connection() as conn:
            saved = self.freeze(conn, key, text=facts['text'], shape=facts['shape'], report=complete_report,
                                purpose='production_review')
            view = run_view(conn, saved.run, user_id=self.user, role='member')
            self.assertEqual([section['key'] for section in view['sections']],
                             [section['key'] for section in facts['shape']['sections']])
            self.assertEqual(view['sections'][0]['text'], facts['text'])
            if key == 'document-file':
                self.assertTrue(view['sections'][0]['sources'])
                result = dict(output=conn.execute('SELECT output FROM general_runs WHERE run_id=%s',
                    (saved.run,)).fetchone()['output'], output_object=saved.report, trace=saved.trace)
                self.assertTrue(verify_submission(result, run_id=saved.run, version_id=saved.version))
                changed = deepcopy(result)
                changed['output_object']['units'].clear()
                self.assertFalse(verify_submission(changed, run_id=saved.run, version_id=saved.version))
                original_trace = deepcopy(saved.trace)
                grounding = original_trace['knowledge_grounding']['sources']
                self.assertEqual(len(grounding), 2)
                section_sources = [set(section['sources']) for section in view['sections']]
                self.assertTrue(all(section_sources))
                self.assertTrue(section_sources[0].isdisjoint(section_sources[1]))
                original_trace['knowledge_grounding']['sources'] = [
                    value for value in grounding if value['source_ref'] in section_sources[0]]
                conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s',
                             (json.dumps(original_trace), saved.run))
                partial = run_view(conn, saved.run, user_id=self.user, role='member')
                self.assertEqual(partial['sections'][0], view['sections'][0])
                self.assertEqual(partial['sections'][1]['sources'], [])
                self.assertIn('待人工核对', partial['sections'][1]['text'])
                self.assertEqual(partial['result_completion']['state'], 'incomplete')
                conn.rollback()
            if complete_report:
                initial = view['result_completion']
                self.assertEqual((initial['expected'], initial['checked'], initial['manual_count']), (2, 1, 1))
                for damaged in (complete_report['items'][:-1], [complete_report['items'][0]] * 2,
                                complete_report['items'] + [complete_report['items'][0]]):
                    report = {**complete_report, 'items': damaged}
                    checked = derive(report, status='success')
                    self.assertFalse(checked['coverage_known'])
                    self.assertFalse(checked['can_claim_clear'])
        path = f'/api/v1/skill-runs/{saved.run}/result-view/export'
        for client in (self.client(), self.client(self.admin, 'admin')):
            response = client.get(path)
            self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else '')
            book = load_workbook(BytesIO(response.content), read_only=True)
            self.addCleanup(book.close)
            cells = [cell for sheet in book for row in sheet.values for cell in row if cell]
            self.assertTrue(any(facts['text'] in str(cell) for cell in cells), cells)
            self.assertNotIn('技术明细', book.sheetnames)

    def host_owned_inputs(self, key, facts):
        private = {name: {'secret_note': '主机私有字段'} for name in bindings.HOST_KEYS}
        submitted = {'payload': [{'text': facts['public_text'], **private}], **private}
        clean = {'payload': [{'text': facts['public_text']}]}
        self.assertEqual(bindings.public_payload(submitted), clean)
        self.assertEqual(submitted['payload'][0][bindings.KEY], private[bindings.KEY])
        with self.connection() as conn:
            saved = self.freeze(conn, key, text=facts['text'], shape=facts['shape'])
            run = bindings.saved_row(conn, saved.run)
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (saved.version,)).fetchone()
            if key == 'document-file':
                _, _, host, material = bindings.read_binding(conn, run, user_id=self.user, version=version)
                self.assertEqual(material.file_id, saved.primary)
                with self.assertRaisesRegex(ValueError, 'workspace_material_binding_invalid'):
                    bindings.read_binding(conn, {**run, 'parent_run_id': str(uuid4())},
                                          user_id=self.user, version=version)
                with self.assertRaisesRegex(ValueError, 'workspace_material_binding_invalid'):
                    bindings.bind_formal_material(conn, version, {}, run_id=saved.run, user_id=self.user,
                        run_purpose='production_review', parent_run_id=str(uuid4()),
                        input_files=[saved.primary], supplementary_files=[], inputs={'material_file': saved.primary})
                self.assertEqual(host['run_id'], saved.run)
            else:
                self.assertIsNone(bindings.read_binding(conn, run, user_id=self.user, version=version))
            # Save hostile keys only as unrecognized nested run metadata, not as
            # an actual host receipt. All public responses must strip them.
            conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s',
                (json.dumps({**saved.options, 'submitted': submitted}), saved.run))
            conn.commit()
        for role, user in (('member', self.user), ('admin', self.admin)):
            detail = self.client(user, role).get(f'/api/v1/skill-runs/{saved.run}')
            self.assertEqual(detail.status_code, 200, detail.text)
            for name in bindings.HOST_KEYS:
                self.assertNotIn(name, detail.text)
            self.assertNotIn('主机私有字段', detail.text)

    def route_identity(self, key, facts):
        client = self.client()
        form_path = '/api/v1/general-authoring/forms'
        with patch.object(forms, '_owned', wraps=forms._owned) as lookup:
            for bad in facts['invalid_ids']:
                response = client.get(form_path + '/' + bad)
                self.assertEqual(response.status_code, 422, response.text)
            lookup.assert_not_called()
        self.assertEqual(client.get(form_path + '/' + str(uuid4())).status_code, 404)
        legacy_id = 'legacy-' + uuid4().hex
        with self.connection() as conn:
            saved = self.freeze(conn, key, text=facts['text'], shape=facts['shape'],
                                purpose='production_review', run_identifier=legacy_id)
            studio = self.freeze(conn, key, text=facts['text'], shape=facts['shape'])
            self.assertEqual(client.get(form_path + '/' + studio.root).status_code, 200)
            self.assertEqual(self.client(self.other).get(form_path + '/' + studio.root).status_code, 404)
            formal = client.get('/api/v1/general-tasks/' + legacy_id)
            self.assertEqual(formal.status_code, 200, formal.text)
            self.assertIn(facts['text'], formal.text)

            tool = _FakeMCP()
            mcp_tools.register_tools(tool)
            actor = McpIdentity('binding', 'feishu', 'synthetic-external', self.user, 'member', None, 'feishu:synthetic')
            with patch.object(mcp_tools, '_get_conn', return_value=conn),                     patch.object(mcp_tools, 'resolve_identity', return_value=actor),                     patch.object(mcp_tools, 'check_tool_gate', return_value=None),                     patch.object(mcp_tools, 'write_audit_log_safe'), patch('app.core.database.get_pool'):
                token = mcp_tools.mcp_meta_var.set({'im_platform': 'feishu', 'im_user_id': 'synthetic-external',
                    'source_skill': 'general-task', 'tool_name': 'get_general_task_status'})
                try:
                    status = tool.tools['get_general_task_status']
                    response = asyncio.run(status(run_id=legacy_id))
                    self.assertIn(facts['text'], response['output'])
                    for unavailable in (studio.run, str(uuid4())):
                        with self.assertRaises(ValueError) as exc:
                            asyncio.run(status(run_id=unavailable))
                        self.assertEqual(json.loads(str(exc.exception))['error_code'], 'NOT_FOUND')
                finally:
                    mcp_tools.mcp_meta_var.reset(token)


pg.install_cases(WorkspaceCoverageContract, ADAPTERS, CASES, {
    '03': WorkspaceCoverageContract.coverage_batch,
    '06': WorkspaceCoverageContract.delivered_units,
    '10': WorkspaceCoverageContract.host_owned_inputs,
    '11': WorkspaceCoverageContract.route_identity,
})
