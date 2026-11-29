"""Common read, export and edit contracts through current PG-backed endpoints."""
from tests.support import test_env  # noqa: F401

from io import BytesIO
import json
from pathlib import Path
import unittest
from uuid import uuid4

from openpyxl import load_workbook
from psycopg.types.json import Jsonb

from app.core.config import get_settings
from app.services.author_result_edits import result_hash
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.object_access_policy import check_object_read_access
from app.services.run_artifact_service import resolve_accessible_artifact_path
from app.services.skill_run_router_service import studio_history_rows
from tests.unit.authoring_workspace_contract_fixtures import CASES
from tests.unit import authoring_workspace_contract_pg as pg


class WorkspaceReadExportContract(pg.FrozenWorkspacePG, unittest.TestCase):
    def current_read(self, key, variant, facts):
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], reference=facts['material'] == 'reference',
                                shape=facts['shape'])
            if facts['material'] == 'source_table':
                # The selected table can also be attached as the form's trial sample.
                conn.execute("UPDATE authoring_form_drafts SET form_json=jsonb_set(form_json,'{assets}',%s) WHERE form_draft_id=%s",
                             (Jsonb([{'file_id': saved.primary, 'role': 'input_sample'}]), saved.root))
                conn.execute("""UPDATE authoring_form_drafts
                    SET assist_json=jsonb_set(assist_json,'{workspace,pending_input_file_ids}',%s)
                    WHERE form_draft_id=%s""", (Jsonb([saved.primary]), saved.root))
        path = f'/api/v1/skill-runs/{saved.run}'
        preview = f'/api/v1/skill-editor/previews/{saved.run}'
        compat = f'/api/v1/general-tasks/{saved.run}'
        owner, admin, peer = self.client(), self.client(self.admin, 'admin'), self.client(self.other)
        workspace_path = f'/api/v1/general-authoring/forms/{saved.root}'
        if facts['material'] == 'source_table':
            response = owner.get(workspace_path)
            self.assertEqual(response.status_code, 200, response.text)
            workspace = response.json()['data']['workspace']
            self.assertIn('primary', workspace['materials'])
            self.assertEqual(workspace['pending_input_file_ids'], [saved.primary])
            self.assertEqual(workspace['adapter_view']['input_sample_id'], saved.primary)
            self.assertEqual(workspace['adapter_view']['selected_files'], {'primary': saved.primary})
            self.assertEqual(workspace['adapter_view']['selected_rows'], {'primary': [2]})
            self.assertTrue(workspace['adapter_view']['ready'])
        for route in (path, path + '/item-reviews', path + '/result-view', preview):
            for client in (owner, admin):
                response = client.get(route)
                self.assertEqual(response.status_code, 200, (route, response.text))
            self.assertEqual(peer.get(route).status_code, 404, route)
        sources = (saved.trace.get('knowledge_grounding') or {}).get('sources', [])
        assert_routes = []
        if sources:
            source_ref = sources[0]['source_ref']
            for parent in (path, compat):
                metadata = owner.get(f'{parent}/knowledge-sources/{source_ref}/meta')
                self.assertEqual(metadata.status_code, 200, metadata.text)
                download = f'{parent}/knowledge-sources/{source_ref}/download'
                content = owner.get(download)
                self.assertEqual(content.status_code, 200, content.text)
                self.assertIn(facts['text'].encode(), content.content)
                assert_routes.extend([f'{parent}/knowledge-sources/{source_ref}/meta', download])
        self.assertEqual(owner.get(compat).status_code, 404)
        self.assertEqual(admin.get(compat).status_code, 404)
        self.assertEqual(admin.get(compat + '/events').status_code, 200)
        self.assertEqual(owner.get(compat + '/events').status_code, 403)
        self.assertEqual(admin.get(path + '/events').status_code, 200)
        self.assertEqual(owner.get(path + '/events').status_code, 403)
        self.assertEqual(peer.get(path + '/events').status_code, 404)

        artifact = Path(get_settings().storage_root) / 'artifacts' / saved.run / 'result.txt'
        artifact.parent.mkdir(parents=True)
        artifact.write_text(facts['text'])
        with self.connection() as conn:
            self.assertEqual(resolve_accessible_artifact_path(conn, run_id=saved.run, artifact_path='result.txt',
                user_id=self.user, role='member').read_text(), facts['text'])
            history_args = dict(skill_id=saved.skill, version_id=saved.version, user_id=self.user, role='member')
            self.assertEqual([row['run_id'] for row in studio_history_rows(conn, **history_args)], [saved.run])
            file_id = saved.reference or saved.primary
            conn.execute("UPDATE files SET owner_user_id=%s,visibility_scope='user' WHERE file_id=%s",
                         (self.other, file_id))
            conn.commit()
            acl = check_object_read_access(conn, table_name='general_runs', id_column='run_id',
                id_value=saved.run, user_id=self.user, role='member', owner_column='user_id')
            self.assertEqual(acl, 'access_denied' if facts['status'] == 403 else 'not_found')
            self.assertFalse(studio_history_rows(conn, **history_args))
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_(RUN_NOT_FOUND|ACCESS_DENIED)'):
                resolve_accessible_artifact_path(conn, run_id=saved.run, artifact_path='result.txt',
                    user_id=self.user, role='member')
        if facts['material'] == 'source_table':
            response = owner.get(workspace_path)
            self.assertEqual(response.status_code, 200, response.text)
            workspace = response.json()['data']['workspace']
            self.assertNotIn('primary', workspace['materials'])
            self.assertEqual(workspace['pending_input_file_ids'], [])
            self.assertEqual(workspace['adapter_view']['selected_files'], {})
            self.assertEqual(workspace['adapter_view']['selected_rows'], {})
            self.assertIsNone(workspace['adapter_view']['input_sample_id'])
            self.assertEqual(response.json()['data']['form']['assets'], [])
            self.assertTrue(workspace['adapter_view']['requirements_confirmed'])
            self.assertFalse(workspace['adapter_view']['ready'])
            self.assertNotIn(saved.primary, response.text)
        for suffix in ('', '/item-reviews', '/result-view', '/result-view/export'):
            response = owner.get(path + suffix)
            self.assertEqual(response.status_code, facts['status'], (suffix, response.text))
            self.assertNotIn(facts['text'], response.text)
        for route in assert_routes:
            response = owner.get(route)
            self.assertEqual(response.status_code, facts['status'], response.text)
            self.assertNotIn(facts['text'], response.text)
        self.assertEqual(owner.get(preview).status_code, 404)
        self.assertEqual(owner.get(compat).status_code, 404)
        denied = owner.patch(path + '/item-reviews', json={'item_key': 'items/0', 'item_hash': '0' * 64,
            'expected_revision': 0, 'status': 'confirmed', 'note': '不得写入'})
        self.assertEqual(denied.status_code, facts['status'], denied.text)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS count FROM result_item_reviews WHERE run_id=%s',
                (saved.run,)).fetchone()['count'], 0)
            if facts['material'] == 'source_table':
                row = conn.execute('SELECT form_json, assist_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                                   (saved.root,)).fetchone()
                self.assertEqual(row['form_json']['assets'][0]['file_id'], saved.primary)
                self.assertIn('primary', row['assist_json']['workspace']['materials'])

    def export_identity(self, key, variant, facts):
        report = None if facts['report_schema'] == 'no_reviews' else {'schema_version': facts['report_schema'], 'items': []}
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], report=report, shape=facts['shape'])
        client = self.client()
        path = f'/api/v1/skill-runs/{saved.run}'
        body = client.get(path + '/result-view')
        reviews = client.get(path + '/item-reviews')
        self.assertEqual((body.status_code, reviews.status_code), (200, 200), (body.text, reviews.text))
        data = body.json()['data']
        self.assertIn('no-store', body.headers['cache-control'])
        self.assertEqual(reviews.json()['data']['total'], 0)
        self.assertEqual(reviews.json()['data']['report_hash'], result_hash(report) if report else None)
        # A managed file with no saved report has no exportable author projection.
        if data.get('kind') == 'sections':
            self.assertEqual(data['item_review_report_hash'], reviews.json()['data']['report_hash'])
            self.assertIn(facts['text'], body.text)
        else:
            self.assertIsNone(report)
            self.assertFalse(data['editable'])

    def immutable_body(self, key, variant, facts):
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'],
                                shape=facts['shape'] if facts['edit_status'] == 200 or key == 'document-file' else None)
            before = conn.execute('SELECT author_result_json,output_object_json,options_json FROM general_runs WHERE run_id=%s',
                                  (saved.run,)).fetchone()
        client = self.client()
        endpoint = f'/api/v1/skill-runs/{saved.run}/result-view'
        response = client.patch(endpoint + '/edits', json={'path': 'sections.body', 'value': '仅修改呈现层',
            'expected_revision': 0, 'request_id': str(uuid4())})
        self.assertEqual(response.status_code, facts['edit_status'], response.text)
        if key == 'document-file':
            with self.connection() as conn:
                conn.execute('''INSERT INTO result_edits(edit_id,run_id,path,before_json,after_json,result_hash,
                    revision,user_id,request_id,created_at) VALUES(%s,%s,'sections.body',%s,%s,%s,1,%s,%s,%s)''',
                    (str(uuid4()), saved.run, json.dumps(facts['text']), json.dumps('遗留的伪正文'),
                     result_hash(json.loads(before['author_result_json'])), self.user, str(uuid4()), '2026-01-01'))
                conn.commit()
            projected = client.get(endpoint).json()['data']
            self.assertEqual(projected['sections'][0]['text'], facts['text'])
            self.assertFalse(projected['editable'])
            export = client.get(endpoint + '/export')
            self.assertEqual(export.status_code, 200)
            with BytesIO(export.content) as stream:
                book = load_workbook(stream)
                content = str(list(book.active.values))
                self.assertIn(facts['text'], content)
                self.assertNotIn('遗留的伪正文', content)
                book.close()
        if facts['edit_status'] == 200:
            self.assertEqual(response.json()['data']['sections'][0]['text'], '仅修改呈现层')
        else:
            self.assertEqual(response.json()['detail'], 'result_not_editable')
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT author_result_json,output_object_json,options_json FROM general_runs WHERE run_id=%s',
                (saved.run,)).fetchone(), before)
            self.assertEqual(conn.execute('SELECT count(*) AS count FROM result_edits WHERE run_id=%s',
                (saved.run,)).fetchone()['count'], int(facts['edit_status'] == 200 or key == 'document-file'))


pg.install_cases(WorkspaceReadExportContract, ADAPTERS, CASES, {
    '01': WorkspaceReadExportContract.current_read,
    '02': WorkspaceReadExportContract.export_identity,
    '07': WorkspaceReadExportContract.immutable_body,
})
