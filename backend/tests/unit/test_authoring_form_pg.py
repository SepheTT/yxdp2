"""Isolated PG CRUD, migration and API contracts; no private fixtures/models."""
from tests.support import test_env  # noqa: F401

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import replace
import os
import time
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError

from app.api.deps import get_current_user, get_db
from app.api.v1.general_authoring import router
from app.core import database_pg as db
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_service as forms

# Generic draft-store behaviour runs on a form kind that is still editable in the old
# entry. Independent single-file (material) drafts are retired and read-only.
EDITABLE = {'processing': 'encounter'}


class AuthoringTransferSchemaTests(unittest.TestCase):
    # Mark writable prose. IDs, generated suggestions/snapshots and the fixed
    # batch's host-owned cards are outside the editable text surface.
    non_prose = {'basis_file_ids', 'assets', 'suggestion', 'cards', 'confirmed_original_text',
                 'child_skill_id', 'child_version_id', 'unsupported_reason'}

    def marked(self, schema, marks):
        definitions = schema.get('$defs', {})

        def sample(node, path):
            if '$ref' in node:
                return sample(definitions[node['$ref'].split('/')[-1]], path)
            if 'const' in node:
                return node['const']
            if 'enum' in node:
                return node['enum'][0]
            if 'anyOf' in node:
                return sample(next(item for item in node['anyOf'] if item.get('type') != 'null'), path)
            if 'properties' in node:
                return {key: sample(value, (*path, key)) for key, value in node['properties'].items()
                        if key not in self.non_prose}
            if node.get('type') == 'array':
                return [sample(node['items'], (*path, 'item'))]
            if node.get('type') == 'string':
                if node.get('pattern'):
                    return 'sample'
                marker = f'《字样{len(marks):03d}》'
                marks[marker] = '.'.join(path)
                return marker
            return node.get('default', 0)

        return sample(schema, ())

    def assert_transfer(self, raw, route, markers):
        from unittest.mock import Mock
        from app.services import workflow_form_service as workflow

        row = {'form_json': raw, 'state': 'editing', 'revision': 0}
        with patch.object(forms, '_owned', return_value=row), patch.object(
            forms, 'create_form', return_value={'form_draft_id': 'synthetic-child'}
        ) as create:
            if route == 'child':
                with patch.object(workflow, 'fetch_one', return_value=row):
                    workflow.create_return_context(Mock(), form_draft_id='synthetic', expected_revision=0,
                        request_id='request', step_id='batch_single', user_id='member')
            else:
                forms.switch_creation_route(object(), form_draft_id='synthetic', expected_revision=0, route=route, user_id='member')
        fields = create.call_args.kwargs
        target = fields['form']
        # Only visible author prose and notices count, never generated or
        # structured metadata that the destination editor cannot show.
        visible = str([target.name, target.authoring_entry.original_text,
            *(getattr(target, key) for key in forms.COMMON_AUTHORING_SECTIONS), fields.get('_creation_notices')])
        self.assertEqual({path: mark for mark, path in markers.items() if mark not in visible}, {})

    def test_c4_batch_schema_text_markers_on_both_single_draft_entries(self):
        from app.schemas.authoring_form import WorkflowFormInput
        marks = {}
        raw = self.marked(WorkflowFormInput.model_json_schema(), marks)
        # original_text on the batch plan is used only for pre-entry drafts.
        # The current input uses the entry instead of its historical snapshot.
        legacy_original = raw['batch_plan']['original_text']
        del marks[legacy_original]
        raw['cards'] = {'schema_version': 'workflow_cards/v1', 'form_revision': 0,
                        'steps': [{'step_id': 'batch_single', 'description': '旧卡片中的工作'}]}
        for route in ('single', 'child'):
            with self.subTest(route=route, entry='current'):
                self.assert_transfer(raw, route, marks)
        del marks[raw.pop('authoring_entry')['original_text']]
        marks[legacy_original] = 'batch_plan.original_text'
        for route in ('single', 'child'):
            with self.subTest(route=route, entry='legacy'):
                self.assert_transfer(raw, route, marks)

        # A full target column still carries the extra text in the top notice.
        raw['purpose'] = raw['purpose'] + '字' * (262144 - len(raw['purpose']))
        for route in ('single', 'child'):
            with self.subTest(route=route, entry='full_purpose'):
                self.assert_transfer(raw, route, marks)


class AuthoringFormPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ['TEST_PG_DSN']
        test_env.validate_test_pg_dsn(cls.dsn)
        cls.schema = 'authoring_form_' + uuid4().hex
        cls.url = cls.dsn.replace('postgresql://', 'postgresql+psycopg://', 1)
        cls.admin_engine = create_engine(cls.url)
        with cls.admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {cls.schema}'))
        cls._schema_cleaned = False
        cls.addClassCleanup(AuthoringFormPGTests.tearDownClass.__func__, cls)
        cls.engine = create_engine(cls.url, connect_args={'options': f'-csearch_path={cls.schema}'})
        with patch.object(db, 'get_engine', return_value=cls.engine), patch.object(
            db, 'get_settings', return_value=replace(get_settings(), pg_schema=cls.schema)
        ):
            db.init_pg_tables()

    @classmethod
    def tearDownClass(cls):
        if cls.__dict__.get("_schema_cleaned", False):
            return
        if engine := getattr(cls, "engine", None):
            engine.dispose()
        # Bounded cleanup like the other full-schema fixtures; private schema only.
        with cls.admin_engine.connect() as conn:
            names = conn.execute(text('SELECT tablename FROM pg_tables WHERE schemaname=:s'), {'s': cls.schema}).scalars().all()
        for name in names:
            with cls.admin_engine.begin() as conn:
                conn.execute(text(f'DROP TABLE "{cls.schema}"."{name}" CASCADE'))
        with cls.admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{cls.schema}" CASCADE'))
        cls.admin_engine.dispose()
        cls._schema_cleaned = True

    def setUp(self):
        self.owner = 'form-owner-' + uuid4().hex
        self.other = 'form-other-' + uuid4().hex
        self.request_id = str(uuid4())
        for uid in (self.owner, self.other):
            with self.connection() as conn:
                conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'test','member','2026-10-09T00:00:00Z','2026-10-09T00:00:00Z')", (uid, uid))
        self.guards = ExitStack()
        self.addCleanup(self.guards.close)
        for target in ('app.services.general_authoring_session_service.create_session',
                       'app.services.general_authoring_session_service.run_turn',
                       'app.services.general_authoring_service.apply_session_candidate',
                       'app.services.general_authoring_session_service.authoring_readiness'):
            self.guards.enter_context(patch(target, side_effect=AssertionError('PR1 must not generate or check model readiness')))

    def connection(self):
        return psycopg.connect(self.dsn, options=f'-csearch_path={self.schema}', row_factory=dict_row)

    def client(self, user=None, role='member'):
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(user or self.owner, role, 'test', 'test', 'standard')
        def connect():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = connect
        return TestClient(app, raise_server_exceptions=True)

    def create(self, form=None, client=None, request_id=None):
        response = (client or self.client()).post('/api/v1/general-authoring/forms', json={
            'create_request_id': request_id or self.request_id, 'form': form or {}})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def test_adopt_record_questionnaire_only_updates_the_owner_current_revision(self):
        raw = '  核对登记信息，\r\n保留原始出处。  '
        sample, basis = self.file(), self.file(formal=True)
        draft = self.create({'name': '合成检查', 'assets': [{'file_id': sample, 'role': 'input_sample'}],
                             'basis_file_ids': [basis], 'authoring_entry': {'original_text': raw, 'route': None},
                             'creation_intent': {'kind': 'checking'}})
        path = self.path(draft)
        url = path + '/record-questionnaire'
        payload = {'expected_revision': draft['revision']}
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime') as approval:
            self.assertEqual(self.client(self.other).post(url, json=payload).status_code, 404)
            wrong = self.client().post(url, json={'expected_revision': draft['revision'] + 1})
            self.assertEqual(wrong.status_code, 409, wrong.text)
            self.assertEqual(wrong.json()['detail'], 'form_revision_conflict')
            approval.assert_not_called()
            result = self.client().post(url, json=payload)
            self.assertEqual(result.status_code, 200, result.text)
            approval.assert_called_once()
        converted = result.json()['data']
        self.assertEqual(converted['form_draft_id'], draft['form_draft_id'])
        self.assertEqual(converted['revision'], draft['revision'] + 1)
        self.assertEqual(converted['authoring_flow'], 'questions_v1')
        self.assertEqual(converted['form']['processing'], 'encounter')
        self.assertEqual(converted['form']['name'], '合成检查')
        self.assertEqual(converted['form']['basis_file_ids'], [basis])
        self.assertEqual(converted['form']['assets'], [{'file_id': sample, 'role': 'input_sample'}])
        self.assertEqual(converted['form']['authoring_questions']['original_requirement'], raw)
        self.assertTrue(converted['questionnaire']['record_core_defaults'])
        self.assertEqual(self.client().get(path).json()['data'], converted)
        self.assertEqual(self.create(), converted)
        listing = self.client().get('/api/v1/general-authoring/forms').json()['data']
        self.assertEqual(listing['total'], 1)

    def test_mistaken_batch_seeds_same_record_draft_and_switches_without_duplicates(self):
        source = '检查一次住院病历。\n判断单位：一份合成记录。\n检查项：\n1.核对范围甲\n2.核对范围乙\n只列问题和需要人工的项。'
        details = {'purpose': '检查一次住院病历。', 'checks': '检查项：\n1.核对范围甲\n2.核对范围乙',
                   'output': '只列问题和需要人工的项。'}
        draft = self.create({**details, 'name': '合成退件检查', 'processing': 'encounter',
            'creation_intent': {'kind': 'checking'}, 'authoring_entry': {
                'original_text': source, 'route': None, 'suggestion': {
                    'processing': 'table', 'multi_step': True,
                    'task_intent': {'kind': 'checking', 'source_quotes': ['检查一次住院病历。']},
                    'batch_plan': {'object_kind': 'encounter', 'child_query': '核对范围甲',
                                   'summary_requirement': details['output']}}}})
        path = self.path(draft)
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime'):
            adopted = self.client().post(path + '/record-questionnaire', json={'expected_revision': draft['revision']})
        self.assertEqual(adopted.status_code, 200, adopted.text)
        row = adopted.json()['data']
        self.assertEqual(row['form_draft_id'], draft['form_draft_id'])
        self.assertEqual(row['creation_seed']['entry']['original_text'], source)
        self.assertEqual(row['creation_seed']['sections']['output'], details['output'])
        self.assertEqual(row['questionnaire']['supplements'][-1]['text'], details['output'])
        self.assertEqual([a['label'] for a in row['questionnaire']['core_questions'][0]['core_answer']['aspects']],
                         ['1.核对范围甲', '2.核对范围乙'])
        payload = {'expected_revision': row['revision'], 'route': 'batch'}
        self.assertEqual(self.client(self.other).post(path + '/creation-route', json=payload).status_code, 404)
        batch = self.client().post(path + '/creation-route', json=payload)
        self.assertEqual(batch.status_code, 200, batch.text)
        child = batch.json()['data']
        self.assertEqual(child['form']['batch_plan']['object_kind'], 'encounter')
        self.assertFalse(any(child['form'][key] for key in forms.COMMON_AUTHORING_SECTIONS))
        self.assertEqual(child['form']['batch_plan']['summary_requirement'], '')
        self.assertEqual(child['form']['authoring_entry']['original_text'], source)
        self.assertIsNone(child['form']['authoring_entry']['route'])
        self.assertEqual(child['creation_notices']['questionnaire_source_draft_id'], draft['form_draft_id'])
        source_before = self.client().get(path).json()['data']
        confirmed = self.client().put(self.path(child), json={'expected_revision': child['revision'],
            'form': {**child['form'], **details, 'authoring_entry': {**child['form']['authoring_entry'], 'route': 'batch'},
                     'batch_plan': {**child['form']['batch_plan'], 'child_query': '核对范围甲',
                         'summary_requirement': details['output'], 'confirmed': True}}})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        child = confirmed.json()['data']
        self.assertEqual(child['form']['batch_plan']['confirmed_original_text'], source)
        new_original = '作者修订的原话'
        edited = self.client().put(self.path(child), json={'expected_revision': child['revision'],
            'form': {**child['form'], 'name': '往返后名称', 'basis': '作者补的依据文字', 'notes': '作者补的说明',
                     'input': '编辑后的材料范围', 'output': '列出单份问题',
                     'authoring_entry': {**child['form']['authoring_entry'], 'original_text': new_original}}})
        self.assertEqual(edited.status_code, 200, edited.text)
        child = edited.json()['data']
        self.assertFalse(child['form']['batch_plan']['confirmed'])
        self.assertEqual(child['form']['batch_plan']['confirmed_original_text'], source)
        self.assertEqual(child['form']['batch_plan']['original_text'], source)
        checked = self.client().put(self.path(child), json={'expected_revision': child['revision'],
            'form': {**child['form'], 'batch_plan': {**child['form']['batch_plan'], 'confirmed': True}}})
        self.assertEqual(checked.status_code, 200, checked.text)
        child = checked.json()['data']
        self.assertTrue(child['form']['batch_plan']['confirmed'])
        self.assertEqual(child['form']['batch_plan']['confirmed_original_text'], new_original)
        self.assertEqual(child['form']['batch_plan']['summary_requirement'], details['output'])
        batch_before = self.client().get(self.path(child)).json()['data']
        back = self.switch(child, 'single')
        self.assertNotIn('authoring_questions', {k for k, v in back['form'].items() if v is not None})
        self.assertEqual(back['form']['authoring_entry']['original_text'], new_original)
        self.assertEqual(back['form']['basis'], '作者补的依据文字')
        self.assertEqual(back['form']['notes'], '作者补的说明')
        self.assertEqual(back['form']['input'], '编辑后的材料范围')
        self.assertEqual(back['form']['output'], '列出单份问题')
        self.assertTrue(back['creation_notices']['batch_summary_kept'])
        self.assertEqual(self.client().get(path).json()['data'], source_before)
        self.assertEqual(self.client().get(self.path(child)).json()['data'], batch_before)

    def switch(self, draft, route):
        response = self.client().post(self.path(draft) + '/creation-route',
            json={'expected_revision': draft['revision'], 'route': route})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def test_route_always_creates_a_draft_without_modifying_either_existing_draft(self):
        source = self.create({'name': '单份草稿', 'processing': 'encounter', 'checks': '共同检查'})
        batch = self.switch(source, 'batch')
        def edit(draft, checks):
            response = self.client().put(self.path(draft), json={'expected_revision': draft['revision'],
                'form': {**draft['form'], 'checks': checks}})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['data']

        source = edit(source, '共同检查\n单份增加甲')
        batch = edit(batch, '共同检查\n批量增加乙')
        saved = self.client().put(self.path(batch), json={'expected_revision': batch['revision'],
            'form': {**batch['form'], 'output': '仅在每份结果中列出处页码'}})
        self.assertEqual(saved.status_code, 200, saved.text)
        batch = saved.json()['data']
        with self.connection() as conn:
            before = conn.execute('SELECT * FROM authoring_form_drafts WHERE form_draft_id IN (%s,%s) ORDER BY form_draft_id',
                                  (source['form_draft_id'], batch['form_draft_id'])).fetchall()
        derived = self.switch(batch, 'single')
        self.assertNotIn(derived['form_draft_id'], {source['form_draft_id'], batch['form_draft_id']})
        self.assertEqual(derived['form']['checks'], '共同检查\n批量增加乙')
        edited = self.client().put(self.path(derived), json={'expected_revision': derived['revision'],
            'form': {**derived['form'], 'notes': '只改这一份的备注'}})
        self.assertEqual(edited.status_code, 200, edited.text)
        again = self.switch(edited.json()['data'], 'batch')
        self.assertNotIn(again['form_draft_id'], {source['form_draft_id'], batch['form_draft_id'], derived['form_draft_id']})
        self.assertEqual((again['form']['checks'], again['form']['notes'], again['form']['output']),
                         ('共同检查\n批量增加乙', '只改这一份的备注', '仅在每份结果中列出处页码'))
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT * FROM authoring_form_drafts WHERE form_draft_id IN (%s,%s) ORDER BY form_draft_id',
                                          (source['form_draft_id'], batch['form_draft_id'])).fetchall(), before)

    def test_batch_child_keeps_canonical_text_and_name_without_summary_gate(self):
        output = '每份列问题，整批汇总问题数。'
        steps = '最后整批汇总问题数。'
        original = output + '\n' + steps
        source = self.create({'name': '单份草稿', 'processing': 'encounter', 'output': output, 'steps': steps,
            'authoring_entry': {'original_text': original, 'route': 'encounter', 'suggestion': {
                'processing': 'encounter', 'multi_step': True, 'batch_plan': {'object_kind': 'encounter',
                    'child_query': '逐行核对甲', 'summary_requirement': '整批汇总问题数。'}}}})
        batch = self.switch(source, 'batch')
        path = self.path(batch)

        def child(draft):
            result = self.client().post(path + '/workflow-return-context', json={'expected_revision': draft['revision'],
                'request_id': str(uuid4()), 'step_id': 'batch_single'})
            self.assertEqual(result.status_code, 200, result.text)
            return self.client().get('/api/v1/general-authoring/forms/' + result.json()['data']['child_form_draft_id']).json()['data']

        first = child(batch)
        revised = self.client().put(path, json={'expected_revision': batch['revision'], 'form': {
            **batch['form'], 'batch_plan': {**batch['form']['batch_plan'],
                'child_query': '逐行核对乙', 'summary_requirement': '仅父稿保存全局趋势。'}}})
        self.assertEqual(revised.status_code, 200, revised.text)
        second = child(revised.json()['data'])
        self.assertEqual(second['form']['purpose'], '逐行核对乙')
        self.assertEqual(first['form']['purpose'], '逐行核对甲')
        for draft in (first, second):
            self.assertEqual(draft['name'], '单份草稿')
            self.assertEqual((draft['form']['steps'], draft['form']['output'], draft['form']['authoring_entry']['original_text']),
                             (steps, output, original))
        self.assertEqual(second['creation_notices']['batch_summary_candidate'], '仅父稿保存全局趋势。')
        self.assertNotIn('仅父稿保存全局趋势。', second['form']['output'])
        self.assertEqual(self.client().get(self.path(first)).json()['data'], first)

    def test_c5_questionnaire_transfer_copies_only_original_name_and_readable_references(self):
        from psycopg.types.json import Jsonb

        kept, revoked = self.file(formal=True), self.file(formal=True)
        original = '  核对合成记录。\n保留原话。  '
        source = self.create({'name': '合成检查', 'processing': 'encounter', 'basis_file_ids': [kept, revoked],
            'assets': [{'file_id': self.file(), 'role': 'input_sample'}],
            'creation_intent': {'kind': 'checking'}, 'authoring_entry': {'original_text': original, 'route': None}})
        path = self.path(source)
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime'):
            opened = self.client().post(path + '/record-questionnaire', json={'expected_revision': 0})
        self.assertEqual(opened.status_code, 200, opened.text)
        draft = opened.json()['data']
        secret = '仅限合成授权范围的条款原文'
        inactive = '概括性说明可以证明已登记'
        with self.connection() as conn:
            row = conn.execute('SELECT form_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                               (draft['form_draft_id'],)).fetchone()['form_json']
            question = row['authoring_questions']
            question['core_answers']['C4'] = {'key': 'C4', 'facts': '问卷回答正文',
                'overview': 'unused', 'limit': inactive}
            question['supplements']['T2'] = '问卷独有例外'
            # The source picker saves the exact clause in both text and sources.
            question['answers']['synthetic'] = {'text': secret, 'requested_disposition': 'source', 'sources': [
                {'kind': 'source_text', 'fragment': secret, 'original_text': secret, 'file_id': revoked}]}
            row['author_shape'] = {'kind': 'sections', 'sections': [{'key': 'result', 'title': '问卷独有章节'}]}
            conn.execute('UPDATE authoring_form_drafts SET form_json=%s WHERE form_draft_id=%s',
                         (Jsonb(row), draft['form_draft_id']))
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (revoked,))
        for route in ('batch', 'single'):
            with self.subTest(route=route):
                target = self.switch(draft, route)
                reopened = self.client().get(self.path(target)).json()['data']
                self.assertEqual(reopened['form']['authoring_entry']['original_text'], original)
                self.assertEqual(reopened['form']['name'], '合成检查')
                self.assertEqual(reopened['form']['basis_file_ids'], [kept])
                for lost in (secret, inactive, '问卷回答正文', '问卷独有例外', '问卷独有章节', revoked):
                    with self.subTest(omitted=lost):
                        self.assertNotIn(lost, str(reopened))
                self.assertEqual(reopened['form']['assets'], [])
                self.assertFalse(any(reopened['form'][k] for k in forms.COMMON_AUTHORING_SECTIONS))
                self.assertFalse(reopened['form']['authoring_entry'].get('suggestion'))
                self.assertEqual(reopened['creation_notices'], {'questionnaire_source_draft_id': draft['form_draft_id']})
        self.assertEqual(self.client(self.other).get(path).status_code, 404)
        with self.connection() as conn:
            restored = conn.execute('SELECT form_json, revision FROM authoring_form_drafts WHERE form_draft_id=%s',
                                    (draft['form_draft_id'],)).fetchone()
        self.assertEqual((restored['form_json'], restored['revision']), (row, draft['revision']))

    def test_c4_selected_work_survives_both_single_draft_entries_with_existing_purpose(self):
        source = self.create({'name': '批量核对', 'processing': 'encounter', 'purpose': '保留作者原有用途'})
        batch = self.switch(source, 'batch')
        path = self.path(batch)
        query = '逐份核对签字日期'
        updated = self.client().put(path, json={'expected_revision': batch['revision'],
            'form': {**batch['form'], 'batch_plan': {**batch['form']['batch_plan'], 'child_query': query}}})
        self.assertEqual(updated.status_code, 200, updated.text)
        batch = updated.json()['data']
        single = self.switch(batch, 'single')
        context = self.client().post(path + '/workflow-return-context', json={'expected_revision': batch['revision'],
            'request_id': str(uuid4()), 'step_id': 'batch_single'})
        self.assertEqual(context.status_code, 200, context.text)
        child = self.client().get('/api/v1/general-authoring/forms/' + context.json()['data']['child_form_draft_id']).json()['data']
        for target in (single, child):
            with self.subTest(target=target['form_draft_id']):
                self.assertIn('保留作者原有用途', target['form']['purpose'])
                self.assertIn(query, target['form']['purpose'])
        self.assertEqual(self.client().get(path).json()['data']['form']['purpose'], '保留作者原有用途')

    def test_record_adoption_leaves_unit_blank_and_rejects_oversized_scope(self):
        original = '按整份病历判断，不要逐一检查每次手术。'
        def prepared(text, checks=''):
            return self.create({'name': '合成检查', 'processing': 'encounter', 'checks': checks,
                'creation_intent': {'kind': 'checking'}, 'authoring_entry': {'original_text': text,
                    'suggestion': {'processing': 'encounter', 'multi_step': False,
                                   'task_intent': {'kind': 'checking', 'source_quotes': [original]}}}},
                request_id=str(uuid4()))
        with self.subTest(section='negated_unit'):
            draft = prepared(original, original)
            with patch('app.services.packet_v2_contract.authoring_bridge_runtime'):
                adopted = self.client().post(self.path(draft) + '/record-questionnaire', json={'expected_revision': 0})
            self.assertEqual(adopted.status_code, 200, adopted.text)
            answers = adopted.json()['data']['questionnaire']['core_questions']
            self.assertEqual(next(r['core_answer']['unit'] for r in answers if r['key'] == 'C2'), '')

        checks = '\n'.join(f'核对事项{i}' for i in range(101))
        draft = prepared(original + '\n' + checks, checks)
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime'):
            refused = self.client().post(self.path(draft) + '/record-questionnaire', json={'expected_revision': 0})
        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertEqual(refused.json()['detail'], 'record_questionnaire_checks_capacity')
        saved = self.client().get(self.path(draft)).json()['data']
        self.assertEqual(saved['form']['checks'], checks)

    def test_switch_does_not_copy_projected_reference_titles(self):
        file_id = self.file(formal=True)
        original = '按所选资料核对记录。'
        draft = self.create({'name': '合成检查', 'purpose': original, 'processing': 'encounter', 'basis_file_ids': [file_id],
            'creation_intent': {'kind': 'checking'},
            'authoring_entry': {'original_text': original, 'suggestion': {'processing': 'encounter',
                'multi_step': False, 'task_intent': {'kind': 'checking', 'source_quotes': [original]}}}})
        path = self.path(draft)
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime'):
            adopted = self.client().post(path + '/record-questionnaire', json={'expected_revision': 0})
        self.assertEqual(adopted.status_code, 200, adopted.text)
        with self.connection() as conn:
            conn.execute("UPDATE authoring_form_drafts SET form_json=jsonb_set(form_json, '{basis}', to_jsonb(%s::text)) WHERE form_draft_id=%s",
                         ('仅平台生成的资料标题', draft['form_draft_id']))
        result = self.client().post(path + '/creation-route', json={'expected_revision': 1, 'route': 'batch'})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['data']['form']['basis'], '')
        self.assertEqual(result.json()['data']['form']['basis_file_ids'], [file_id])
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (file_id,))
        for page in (path, self.path(result.json()['data'])):
            response = self.client().get(page)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn('仅平台生成的资料标题', response.text)

    def test_cached_review_candidates_follow_current_file_access(self):
        from app.services.authoring_assist_store import save_review
        visible = self.file(formal=True)
        revoked = self.file(formal=True)
        draft = self.create({**EDITABLE, 'purpose': '作者在原文写下的已知指南'})
        with self.connection() as conn:
            saved = save_review(conn, form_draft_id=draft['form_draft_id'], user_id=self.owner, revision=0,
                review=dict(status='done', questions=[dict(key='q')], documents=[dict(name='作者点名的指南',
                    candidates=[dict(name='仍可读取', file_id=visible), dict(name='隐藏的候选标题', file_id=revoked)])]))
        path = self.path(draft)
        before = self.client().get(path)
        self.assertIn(revoked, before.text)
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (revoked,))
        after = self.client().get(path)
        choice = self.client().put(path + '/assist/choice', json={
            'key': 'q', 'choice': 'skip', 'review_at': saved['review']['at']})
        for response in (after, choice):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(revoked, response.text)
            self.assertNotIn('隐藏的候选标题', response.text)
            self.assertIn(visible, response.text)
        self.assertIn('作者在原文写下的已知指南', after.text)

    def test_adoption_rejects_substantive_archived_or_unavailable_inputs(self):
        source = {'creation_intent': {'kind': 'checking'},
                  'authoring_entry': {'original_text': '核对登记信息', 'route': None}}
        for fields, host_data in [
            ({'purpose': '后续人工补充内容'}, {}),
            ({}, {'assist_json': '{"review": {}}'}),
            ({}, {'generation_json': '{"generations": [{"source_revision": 0}] }'}),
        ]:
            with self.subTest(fields=fields, host_data=host_data):
                draft = self.create({**source, **fields}, request_id=str(uuid4()))
                for column in ('assist_json', 'generation_json'):
                    if column in host_data:
                        with self.connection() as conn:
                            conn.execute(f'UPDATE authoring_form_drafts SET {column}=%s::jsonb WHERE form_draft_id=%s',
                                         (host_data[column], draft['form_draft_id']))
                with patch('app.services.packet_v2_contract.authoring_bridge_runtime') as approval:
                    response = self.client().post(self.path(draft) + '/record-questionnaire', json={'expected_revision': draft['revision']})
                    approval.assert_not_called()
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()['detail'], 'record_questionnaire_adoption_not_applicable')
                with self.connection() as conn:
                    row = conn.execute('SELECT form_json, revision FROM authoring_form_drafts WHERE form_draft_id=%s',
                                       (draft['form_draft_id'],)).fetchone()
                    self.assertEqual(row['form_json'], draft['form'])
                    self.assertEqual(row['revision'], draft['revision'])

        basis = self.file(formal=True)
        draft = self.create({**source, 'basis_file_ids': [basis]})
        path = self.path(draft)
        payload = {'expected_revision': draft['revision']}
        marker = {'schema_version': 'authoring_questions/v3', 'original_requirement': '核对登记信息'}
        response = self.client().put(path, json={**payload, 'form': {'authoring_questions': marker}})
        self.assertEqual(response.json()['detail'], 'questionnaire_new_draft_required')
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime',
                   side_effect=forms.AuthoringFormError('bridge_runtime_approval_required', 503)):
            response = self.client().post(path + '/record-questionnaire', json=payload)
            self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.client().get(path).json()['data'], draft)
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (basis,))
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime'):
            response = self.client().post(path + '/record-questionnaire', json=payload)
            self.assertEqual(response.json()['detail'], 'form_file_not_accessible')
        self.assertEqual(self.client().delete(path + '?expected_revision=0').status_code, 200)
        response = self.client().post(path + '/record-questionnaire', json={'expected_revision': 1})
        self.assertEqual(response.json()['detail'], 'form_archived')

    def path(self, draft):
        return '/api/v1/general-authoring/forms/' + draft['form_draft_id']

    def file(self, owner=None, scope='user', source='library_upload', lifecycle='active', formal=False):
        file_id = str(uuid4())
        with self.connection() as conn:
            conn.execute('''INSERT INTO files(file_id,original_name,stored_path,created_at,owner_user_id,
                visibility_scope,source_channel,lifecycle_status,storage_key,file_sha256,file_size_bytes)
                VALUES(%s,'sample.bin','/not/read/by/save','2026-10-09T00:00:00Z',%s,%s,%s,%s,%s,'fixture-sha',3)''',
                (file_id, owner or self.owner, scope, source, lifecycle, "samples/" + file_id + ".bin"))
            if formal:
                conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
                    owner_user_id,index_status,is_searchable,created_at,upload_status,parse_status) VALUES(%s,%s,'formal','guideline',%s,%s,'pending',false,'2026-10-09T00:00:00Z','success','pending')''',
                    (str(uuid4()), file_id, source, owner or self.owner))
        return file_id

    def test_partial_save_roundtrip_cross_connection_and_no_business_records(self):
        raw = '  中文\r\n\r\n```\n abc\n```\n '
        saved = self.create({**EDITABLE, 'purpose': raw, 'notes': ''})
        response = self.client().get(self.path(saved))
        self.assertEqual(response.json()['data'], saved)
        self.assertEqual(saved['form']['purpose'], raw)
        self.assertEqual(saved['form']['input'], '')
        self.assertEqual(saved['form']['name'], '未命名能力')
        for table in ('skills', 'skill_versions', 'authoring_drafts'):
            with self.connection() as conn:
                self.assertEqual(conn.execute(f'SELECT count(*) AS n FROM {table}').fetchone()['n'], 0)

    def test_entry_words_refresh_list_retry_and_revision(self):
        raw = '  合成工作要求\r\n不要漏掉否定与例外。 '
        d = self.create({'authoring_entry': {'original_text': raw, 'route': None}})
        self.assertEqual(self.client().get(self.path(d)).json()['data']['form']['authoring_entry']['original_text'], raw)
        items = self.client().get('/api/v1/general-authoring/forms').json()['data']['items']
        self.assertTrue(next(item for item in items if item['form_draft_id'] == d['form_draft_id'])['entry_pending'])
        updated = {**d['form'], 'processing': 'encounter', 'authoring_entry': {
            'original_text': raw, 'route': 'encounter', 'suggestion': {'processing': 'encounter', 'multi_step': False}}}
        result = self.client().put(self.path(d), json={'expected_revision': d['revision'], 'form': updated})
        self.assertEqual(result.status_code, 200, result.text)
        saved = result.json()['data']
        self.assertEqual(saved['form']['authoring_entry']['original_text'], raw)
        self.assertNotIn('authoring_questions', saved['form'])
        self.assertEqual(self.client().put(self.path(d), json={'expected_revision': d['revision'], 'form': updated}).status_code, 409)
        self.assertEqual(self.client(self.other).get(self.path(d)).status_code, 404)
        self.assertEqual(self.client().get(self.path(d)).json()['data']['revision'], saved['revision'])

    def test_post_retry_returns_same_id_after_edit_without_overwrite(self):
        saved = self.create({**EDITABLE, 'purpose': 'first'})
        form = saved['form'] | {'purpose': 'edited'}
        updated = self.client().put(self.path(saved), json={'expected_revision': 0, 'form': form}).json()['data']
        retry = self.create({'purpose': 'retry should not overwrite'})
        self.assertEqual(retry, updated)
        self.assertEqual(retry['revision'], 1)

    def test_unnamed_workflow_roundtrip_keeps_blank_input_and_list_display_name(self):
        saved = self.create({'mode': 'workflow', 'name': '', 'cards': {
            'schema_version': 'workflow_cards/v1', 'form_revision': 0,
            'start_fields': [], 'steps': [], 'output_fields': []}})
        self.assertEqual(saved['form']['name'], '')
        self.assertEqual(saved['name'], '未命名流程')
        listed = self.client().get('/api/v1/general-authoring/forms').json()['data']['items']
        self.assertEqual(listed[0]['name'], '未命名流程')
        self.assertEqual(self.client().get(self.path(saved)).json()['data']['form']['name'], '')

    def test_concurrent_create_same_request_is_unique(self):
        barrier = Barrier(2)
        def create(_):
            with self.connection() as conn:
                barrier.wait(timeout=5)
                return forms.create_form(conn, create_request_id=self.request_id, form=AuthoringFormInput(), user_id=self.owner)
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(create, range(2)))
        self.assertEqual(rows[0]['form_draft_id'], rows[1]['form_draft_id'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM authoring_form_drafts WHERE owner_user_id=%s', (self.owner,)).fetchone()['n'], 1)

    def test_same_request_id_different_owner_is_independent(self):
        a = self.create()
        b = self.create(client=self.client(self.other))
        self.assertNotEqual(a['form_draft_id'], b['form_draft_id'])

    def test_owner_only_read_write_archive_including_admin(self):
        saved = self.create()
        for role in ('member', 'admin'):
            client = self.client(self.other, role)
            for response in (client.get(self.path(saved)),
                             client.put(self.path(saved), json={'expected_revision': 0, 'form': {}}),
                             client.delete(self.path(saved) + '?expected_revision=0')):
                self.assertEqual(response.status_code, 404)
            self.assertEqual(client.get('/api/v1/general-authoring/forms').json()['data']['total'], 0)

    def test_unknown_and_malformed_ids(self):
        client = self.client()
        path = '/api/v1/general-authoring/forms/'
        unknown_id = uuid4()
        self.assertEqual(client.get(path + str(unknown_id)).status_code, 404)
        with patch.object(forms, '_owned', wraps=forms._owned) as owned:
            for malformed in ('not-a-uuid', unknown_id.hex + '-'):
                self.assertEqual(client.get(path + malformed).status_code, 422)
            owned.assert_not_called()

    def test_viewer_cannot_use_any_crud(self):
        saved = self.create()
        client = self.client(role='viewer')
        responses = [client.get('/api/v1/general-authoring/forms'), client.get(self.path(saved)),
                     client.post('/api/v1/general-authoring/forms', json={'create_request_id': self.request_id}),
                     client.put(self.path(saved), json={'expected_revision': 0, 'form': {}}),
                     client.delete(self.path(saved) + '?expected_revision=0')]
        self.assertEqual([r.status_code for r in responses], [403] * 5)

    def test_conflict_preserves_saved_text_and_retry_with_fresh_revision(self):
        saved = self.create({**EDITABLE, 'purpose': 'before'})
        a = self.client().put(self.path(saved), json={'expected_revision': 0, 'form': {**EDITABLE, 'purpose': 'winner'}})
        self.assertEqual(a.status_code, 200)
        conflict = self.client().put(self.path(saved), json={'expected_revision': 0, 'form': {**EDITABLE, 'purpose': 'loser'}})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()['detail'], 'form_revision_conflict')
        self.assertEqual(self.client().get(self.path(saved)).json()['data']['form']['purpose'], 'winner')
        retry = self.client().put(self.path(saved), json={'expected_revision': 1, 'form': {**EDITABLE, 'purpose': 'next'}})
        self.assertEqual(retry.json()['data']['revision'], 2)

    def test_concurrent_cas_one_winner(self):
        saved = self.create()
        barrier = Barrier(2)
        def update(i):
            with self.connection() as conn:
                barrier.wait(timeout=5)
                try:
                    return forms.update_form(conn, form_draft_id=saved['form_draft_id'], expected_revision=0,
                                             form=AuthoringFormInput(**EDITABLE, purpose=str(i)), user_id=self.owner)['revision']
                except forms.AuthoringFormError as exc:
                    return exc.status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(update, range(2))), [1, 409])

    def test_put_cannot_write_host_fields_or_invalid_text(self):
        saved = self.create({**EDITABLE, 'purpose': 'keep'})
        for body in ({'expected_revision': 0, 'form': {}, 'generation_json': {'skill_id': 'forged'}},
                     {'expected_revision': 0, 'form': {'state': 'published'}},
                     {'expected_revision': 0, 'form': {'purpose': 'x' * 262145}},
                     {'expected_revision': 0, 'form': {'purpose': 'before\x00after'}},
                     {'expected_revision': 0, 'form': {'purpose': None}}):
            self.assertEqual(self.client().put(self.path(saved), json=body).status_code, 422)
        self.assertEqual(self.client().get(self.path(saved)).json()['data'], saved)

    def test_assets_save_binary_and_unready_basis_and_remove_only_unbinds(self):
        sample = self.file()
        basis = self.file(formal=True)
        saved = self.create({'assets': [{'file_id': sample, 'role': 'input_sample'}], 'basis_file_ids': [basis]})
        self.assertEqual(saved['form']['basis_file_ids'], [basis])
        response = self.client().put(self.path(saved), json={'expected_revision': 0, 'form': {}})
        self.assertEqual(response.status_code, 200)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT lifecycle_status FROM files WHERE file_id=%s', (sample,)).fetchone()['lifecycle_status'], 'active')
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_kb_bindings').fetchone()['n'], 0)

    def test_file_acl_archived_missing_private_sources_and_nonreference(self):
        forbidden = [str(uuid4()), self.file(owner=self.other), self.file(lifecycle='archived'), self.file(lifecycle='deleted')]
        forbidden += [self.file(source=s) for s in ('sentinel', 'external_facade', 'patient_record_upload', 'patient_record_snapshot')]
        for file_id in forbidden:
            with self.subTest(file_id=file_id):
                response = self.client().post('/api/v1/general-authoring/forms', json={
                    'create_request_id': str(uuid4()), 'form': {'assets': [{'file_id': file_id, 'role': 'reference'}]}})
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()['detail'], 'form_file_not_accessible')
        response = self.client().post('/api/v1/general-authoring/forms', json={
            'create_request_id': str(uuid4()), 'form': {'basis_file_ids': [self.file()]}})
        self.assertEqual(response.json()['detail'], 'form_basis_not_reference')

    def test_shared_and_system_files_use_library_acl(self):
        for scope in ('shared', 'system'):
            file_id = self.file(owner='system', scope=scope)
            saved = self.create({'assets': [{'file_id': file_id, 'role': 'template'}]}, request_id=str(uuid4()))
            self.assertEqual(saved['form']['assets'][0]['file_id'], file_id)

    def test_department_shared_file_acl_is_not_global_sharing(self):
        file_id = self.file(owner=self.other, scope='shared')
        with self.connection() as conn:
            conn.execute("UPDATE users SET department='dept-a' WHERE user_id=%s", (self.owner,))
            conn.execute("UPDATE files SET department_id='dept-a' WHERE file_id=%s", (file_id,))
        saved = self.create({'assets': [{'file_id': file_id, 'role': 'reference'}]})
        with self.connection() as conn:
            conn.execute("UPDATE files SET department_id='dept-b' WHERE file_id=%s", (file_id,))
        failed = self.client().put(self.path(saved), json={'expected_revision': 0, 'form': saved['form']})
        self.assertEqual(failed.status_code, 422)

    def test_update_rechecks_acl_and_failed_save_does_not_mutate(self):
        file_id = self.file()
        saved = self.create({'assets': [{'file_id': file_id, 'role': 'script'}]})
        with self.connection() as conn:
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, file_id))
        failed = self.client().put(self.path(saved), json={'expected_revision': 0, 'form': saved['form']})
        self.assertEqual(failed.status_code, 422)
        self.assertEqual(self.client().get(self.path(saved)).json()['data'], saved)
        # POST retry is a read of the committed identity, not a new save.
        self.assertEqual(self.create(), saved)

    def test_input_change_keeps_host_anchor_but_returns_to_editing(self):
        saved = self.create()
        anchor = {'source_revision': 0, 'session_id': 'host-only', 'apply_request_id': 'host-only'}
        from psycopg.types.json import Jsonb
        with self.connection() as conn:
            conn.execute("UPDATE authoring_form_drafts SET state='applied',generation_json=%s WHERE form_draft_id=%s",
                         (Jsonb(anchor), saved['form_draft_id']))
        changed = self.client().put(self.path(saved), json={'expected_revision': 0, 'form': {**EDITABLE, 'purpose': 'changed'}}).json()['data']
        self.assertEqual(changed['state'], 'editing')
        self.assertNotIn('generation_json', changed)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                                          (saved['form_draft_id'],)).fetchone()['generation_json'], anchor)

    def test_list_paginates_owner_summaries_and_filters_finished(self):
        saved = [self.create({**EDITABLE, 'name': '识别名称', 'purpose': 'secret text'}, request_id=str(uuid4())) for _ in range(4)]
        with self.connection() as conn:
            conn.execute("""UPDATE authoring_form_drafts SET form_json=jsonb_set(form_json, '{processing}', '"table"')
                WHERE form_draft_id=ANY(%s)""", ([item['form_draft_id'] for item in saved],))
            conn.execute("UPDATE authoring_form_drafts SET state='published' WHERE form_draft_id=%s", (saved[0]['form_draft_id'],))
        self.client().delete(self.path(saved[1]) + '?expected_revision=0')
        first = self.client().get('/api/v1/general-authoring/forms?page_size=1').json()['data']
        second = self.client().get('/api/v1/general-authoring/forms?page_size=1&page=2').json()['data']
        self.assertEqual(first['items'][0]['name'], '识别名称')
        self.assertEqual(first['items'][0]['processing'], 'table')
        self.assertNotIn('secret text', str(first))
        self.assertEqual(first['total'], 2)
        self.assertEqual(len(first['items']), 1)
        self.assertNotEqual(first['items'][0]['form_draft_id'], second['items'][0]['form_draft_id'])
        self.assertEqual(set(first['items'][0]), {'form_draft_id', 'schema_version', 'revision', 'state', 'created_at', 'updated_at', 'name', 'processing', 'mode', 'waiting_for_rule_package', 'rule_package_wait_stale'})
        for query in ('page=0', 'page_size=101', 'page_size=0'):
            self.assertEqual(self.client().get('/api/v1/general-authoring/forms?' + query).status_code, 422)

    def test_retired_table_entry_reads_legacy_and_rejects_writes(self):
        client = self.client()
        invalid = client.post('/api/v1/general-authoring/forms', json={
            'create_request_id': str(uuid4()), 'form': {'processing': 'table', 'purpose': '核对数量'}})
        self.assertEqual(invalid.status_code, 409)
        saved = self.create({**EDITABLE, 'purpose': '核对数量'})
        with self.connection() as conn:
            conn.execute("""UPDATE authoring_form_drafts SET form_json=jsonb_set(form_json, '{processing}', '"table"')
                WHERE form_draft_id=%s""", (saved['form_draft_id'],))
        detail = client.get(self.path(saved)).json()['data']
        self.assertTrue(detail['legacy_authoring_read_only'])
        self.assertEqual(detail['form']['purpose'], '核对数量')
        changed = client.put(self.path(saved), json={'expected_revision': 0, 'form': {'purpose': '替换'}})
        self.assertEqual(changed.status_code, 409)

    def test_archive_cas_preserves_data_files_and_blocks_edits(self):
        file_id = self.file()
        saved = self.create({**EDITABLE, 'purpose': 'retained', 'assets': [{'file_id': file_id, 'role': 'readme'}]})
        self.assertEqual(self.client().delete(self.path(saved) + '?expected_revision=2').status_code, 409)
        response = self.client().delete(self.path(saved) + '?expected_revision=0')
        self.assertEqual(response.status_code, 200)
        archived = response.json()['data']
        self.assertEqual(archived['state'], 'archived')
        self.assertEqual(archived['form'], saved['form'])
        self.assertEqual(self.client().get(self.path(saved)).json()['data'], archived)
        self.assertEqual(self.client().put(self.path(saved), json={'expected_revision': 1, 'form': {}}).status_code, 409)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT lifecycle_status FROM files WHERE file_id=%s', (file_id,)).fetchone()['lifecycle_status'], 'active')

    def test_schema_on_existing_platform_is_additive_and_repeat_sends_no_ddl(self):
        # Reconstruct an existing platform schema predating PR1 in this private fixture.
        with self.engine.begin() as conn:
            conn.execute(text('DROP TABLE authoring_form_drafts'))
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM users').fetchone()['n']
        with self.startup(self.engine):
            db.init_pg_tables()
        self.assert_schema_shape(self.engine)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM users').fetchone()['n'], before)
        self.assert_repeat_no_ddl(self.engine)

    def test_schema_on_empty_pg_schema_and_repair_missing_index(self):
        schema = 'authoring_form_empty_' + uuid4().hex
        with self.admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_engine(self.url, connect_args={'options': f'-csearch_path={schema}'})
        try:
            with self.startup(engine), ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(lambda _: db.init_pg_tables(), range(2)))
            self.assert_schema_shape(engine)
            with engine.connect() as conn:
                names = conn.execute(text('SELECT tablename FROM pg_tables WHERE schemaname=current_schema()')).scalars().all()
                self.assertIn('authoring_form_drafts', names)
                self.assertIn('users', names)
            self.assert_repeat_no_ddl(engine)
            with engine.begin() as conn:
                conn.execute(text('DROP INDEX idx_authoring_form_owner_state_updated'))
            with self.startup(engine):
                db.init_pg_tables()
            self.assert_repeat_no_ddl(engine)
        finally:
            engine.dispose()
            with self.admin_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    @contextmanager
    def startup(self, engine):
        with engine.connect() as conn:
            schema = conn.execute(text('SELECT current_schema()')).scalar_one()
        with patch.object(db, 'get_engine', return_value=engine), patch.object(
            db, 'get_settings', return_value=replace(get_settings(), pg_schema=schema)
        ):
            yield

    def test_form_missing_index_defers_and_stops_dependent_startup_work(self):
        with self.engine.begin() as conn:
            conn.execute(text('DROP INDEX idx_authoring_form_owner_state_updated'))
        try:
            with self.engine.begin() as held:
                held.execute(text('LOCK TABLE authoring_form_drafts IN ACCESS EXCLUSIVE MODE'))
                with self.startup(self.engine), patch.object(db, '_ensure_terminology_storage') as downstream:
                    with self.assertLogs(db.logger, level='WARNING') as logs:
                        started = time.monotonic()
                        db.init_pg_tables()
                    self.assertLess(time.monotonic() - started, 2)
                    downstream.assert_not_called()
                message = '\n'.join(logs.output)
                self.assertIn('SCHEMA_MIGRATION_DEFERRED', message)
                self.assertIn('250ms', message)
                self.assertIn('idx_authoring_form_owner_state_updated', message)
                with self.engine.connect() as conn:
                    self.assertFalse(db._schema_object_exists(conn, 'index', 'authoring_form_drafts',
                                                             'idx_authoring_form_owner_state_updated'))
            with self.startup(self.engine):
                db.init_pg_tables()
            self.assert_repeat_no_ddl(self.engine)
        finally:
            with self.startup(self.engine):
                db.init_pg_tables()

    def test_form_creation_waits_for_unified_startup_owner(self):
        with self.engine.begin() as conn:
            conn.execute(text('DROP TABLE authoring_form_drafts'))
        try:
            with db._startup_schema_connection(self.engine) as owner:
                owner.execute(text('SELECT 1'))
                with self.startup(self.engine), self.assertLogs(db.logger, level='WARNING') as logs:
                    db.init_pg_tables()
                self.assertIn('SCHEMA_MIGRATION_DEFERRED', '\n'.join(logs.output))
                with self.engine.connect() as conn:
                    self.assertIsNone(conn.execute(text("SELECT to_regclass('authoring_form_drafts')")).scalar())
            with self.startup(self.engine):
                db.init_pg_tables()
            self.assert_schema_shape(self.engine)
        finally:
            with self.startup(self.engine):
                db.init_pg_tables()

    def assert_repeat_no_ddl(self, engine):
        statements = []
        def record(_conn, _cursor, sql, _params, _ctx, _many):
            statements.append(sql.upper().strip())
        event.listen(engine, 'before_cursor_execute', record)
        try:
            # An existing table locked by another transaction must not cause DDL
            # or a lock wait merely to check its presence.
            with engine.begin() as held:
                held.execute(text('LOCK TABLE authoring_form_drafts IN ACCESS EXCLUSIVE MODE'))
                with self.startup(engine):
                    db.init_pg_tables()
                    db.init_pg_tables()
        finally:
            event.remove(engine, 'before_cursor_execute', record)
        # This PR's zero-DDL contract covers the form table and its indexes.
        # Unrelated legacy startup migrations remain covered by #805 tests.
        ddl = [s for s in statements if s.startswith(('CREATE ', 'ALTER ', 'DROP '))
               and ('AUTHORING_FORM_DRAFTS' in s or 'IDX_AUTHORING_FORM_OWNER_STATE_UPDATED' in s)]
        self.assertEqual(ddl, [])
        # Even completed schemas use #805's single session-level owner.
        owners = [s for s in statements if 'PG_ADVISORY_LOCK(' in s]
        self.assertEqual(len(owners), 2)
        self.assertFalse(any('PG_ADVISORY_XACT_LOCK' in s for s in statements))

    def assert_schema_shape(self, engine):
        from sqlalchemy import inspect
        columns = {c['name']: c for c in inspect(engine).get_columns('authoring_form_drafts')}
        self.assertEqual(set(columns), {'form_draft_id', 'owner_user_id', 'create_request_id', 'schema_version',
                                       'revision', 'form_json', 'generation_json', 'assist_json', 'state', 'created_at', 'updated_at'})
        self.assertEqual(str(columns['form_draft_id']['type']), 'UUID')
        self.assertEqual(str(columns['form_json']['type']), 'JSONB')
        self.assertEqual(str(columns['generation_json']['type']), 'JSONB')
        # The assistant's notes beside the form: optional, never part of it.
        self.assertEqual((str(columns['assist_json']['type']), columns['assist_json']['nullable']), ('JSONB', True))
        self.assertEqual(columns['revision']['default'], '0')
        self.assertIn('editing', columns['state']['default'])
        self.assertIn('authoring_form_v1', columns['schema_version']['default'])
        self.assertTrue(columns['generation_json']['nullable'])
        self.assertTrue(columns['created_at']['type'].timezone)
        with engine.begin() as conn:
            row = conn.execute(text('''INSERT INTO authoring_form_drafts(form_draft_id,owner_user_id,create_request_id)
                VALUES(:id,'schema-check',:request) RETURNING *'''), {'id': str(uuid4()), 'request': str(uuid4())}).mappings().one()
            self.assertEqual(row['form_json'], {})
            self.assertEqual(row['revision'], 0)
            self.assertIsNone(row['generation_json'])
            self.assertIsNotNone(row['created_at'])
            for assignment in ("revision=-1", "state='forged'"):
                with self.assertRaises(IntegrityError), conn.begin_nested():
                    conn.execute(text(f'UPDATE authoring_form_drafts SET {assignment}'))
        self.assertIn('idx_authoring_form_owner_state_updated', {i['name'] for i in inspect(engine).get_indexes('authoring_form_drafts')})
