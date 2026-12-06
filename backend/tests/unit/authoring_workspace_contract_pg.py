"""PG persistence and HTTP helpers for synthetic frozen workspace runs."""
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.api.deps import get_current_user, get_db
from app.api.v1 import general_authoring, general_tasks, skill_runs, skill_test
from app.core.config import get_settings
from app.core.database import dumps_json, fetch_one, loads_json, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.authoring_form import AuthoringFormInput
from app.schemas.runtime_capability_catalog import AcceptanceIndex, AcceptanceRef
from app.services import authoring_form_service as forms
from app.services import authoring_runtime_bridge as bridge
from app.services import authoring_workspace_calculation as calculation
from app.services import authoring_workspace_checking as checking
from app.services import authoring_workspace_document as document
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_table as table
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_workflow as workflow
from app.services import batch_check_service as batch
from app.services import general_authoring_service as apply_owner
from app.services import general_task_service as tasks
from app.services import packet_v2_contract as packet_v2
from app.services import runtime_capability_catalog_service as catalog
from app.services import patient_record_snapshots as record_snapshots
from app.services import patient_record_structure_storage as structure_storage
from app.services.patient_record_snapshots import authoring_bridge_sources
from app.services import skill_reference_scope_service as refs
from app.services import skill_run_router_service as run_router
from app.services import workspace_material_binding as bindings
from app.services import managed_workflow, skill_service, skill_snapshot_service as snapshots
from app.services import workflow_v2_iteration_store as ledger
from app.services import workspace_workflow_chain as chains
from app.services import workspace_workflow_material as materials
from app.services.common_result_exit_service import seal_submission
from app.services.general_workflow_v2_service import record_workflow_v2_run_proof, workflow_v2_hashes
from app.services.knowledge_source_projection_service import (
    CitationValidation, HostReceiptRegistry, project_knowledge_grounding,
)
from app.services.runtime_limits import freeze_version
from app.services.authoring_form_assembler import form_candidate_hash
from app.services.authoring_light import DEFAULTS
from app.services.per_check_packet_contract import object_value, validate_packet_declaration
from app.services.tool_runtime.ordinary_file_authoring import FileRuntime, READ
from tests.support.b2_configuration import CAPACITY
from tests.unit.authoring_workspace_contract_fixtures import CHAIN_FIRST, CHAIN_SECOND, CHAIN_V2_CASES
from tests.unit import test_authoring_form_compile_pg as fixture
from tests.unit import test_document_organize_route as legacy_sections
from tests.unit import test_patient_record_api as record_api
from tests.unit import test_patient_record_p2m1_pg as record_fixture
from tests.unit.test_authoring_runtime_bridge import checkpoint, confirmation


# Author quotes for each confirmed calculation role, kept literally in the rules.
CALCULATION_QUOTES = dict(scope='纳入合成品种。', time='从开始当天算到结束当天。',
                          group='同品种同剂型的连续记录合并后逐段检查。', dose='用原文单位和频次算每日剂量。')


# Original orders of one HIS snapshot. The first carries an exact unit and
# both dates; the second has an alias name and a bare-number dose, so its
# scope and daily dose stay gaps; the third is a derived execution-day row
# with the same name, outside the confirmed original-order source.
CALCULATION_LABELS = (('药品名称', 'drug_name'), ('给药途径', 'route'), ('医嘱开始日期', 'order_start_date'),
                      ('医嘱结束日期', 'order_end_date'), ('剂量', 'dose'), ('给药频次', 'frequency'))
CALCULATION_ROWS = (
    dict(data_source='LONGTERM_ORDER', data_type='MEDICATION', fields=dict(
        drug_name='合成品种', route='A', order_start_date='2026-01-01', order_end_date='2026-01-02',
        dose='0.5 mg', frequency='QD')),
    dict(data_source='LONGTERM_ORDER', data_type='MEDICATION', fields=dict(
        drug_name='合成别名', route='A', order_start_date='2026-01-03', order_end_date='2026-01-03',
        dose='0.5', frequency='QD')),
    dict(data_source='LONGTERM_ORDER', data_type='V_MEDICATION', fields=dict(
        drug_name='合成品种', route='A', order_start_date='2026-01-04', order_end_date='2026-01-04',
        dose='0.5 mg', frequency='QD')),
)


def install_cases(test_class, adapters, cases, groups):
    declared = {(key, variant) for key, adapter in adapters.items()
                for variant in getattr(adapter, 'WORKSPACE_CONTRACT_VARIANTS', (None,))}
    if declared != set(cases):
        raise AssertionError(f'workspace fixture pairs: expected {declared!r}, got {set(cases)!r}')

    def method(check, key, variant, facts):
        def test(self):
            check(self, key, variant, deepcopy(facts))
        return test

    for key, variant in sorted(declared, key=lambda pair: (pair[0], pair[1] or '')):
        for group, check in groups.items():
            setattr(test_class, f'test_{group}_{key}/{variant or "default"}',
                    method(check, key, variant, cases[key, variant][group]))
            if (key, variant) == (workflow.KEY, materials.CHAIN) and group in CHAIN_V2_CASES:
                setattr(test_class, f'test_{group}_{key}/step_chain-v2',
                        method(check, key, variant, CHAIN_V2_CASES[group]))


def chain_steps(texts):
    return [dict(text=text, source='private', input='previous_result' if index else 'main_file')
            for index, text in enumerate(texts)]


def confirmed_chain_steps(texts, columns):
    steps = [dict(text=text, source='private') for text in texts]
    steps[0]['columns'] = columns
    return steps


class FrozenWorkspacePG:
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    encounter = record_api.PatientRecordApiTests.encounter

    def setUp(self):
        fixture.FormCompilePGTests.setUp(self)
        self.owner = self.user
        self.other = 'workspace-peer-' + uuid4().hex
        self.admin = 'workspace-admin-' + uuid4().hex
        self.department = '合成部门'
        self.actor = SimpleNamespace(user_id=self.user, role='member', is_admin=False)
        self.settings = replace(self.settings, feature_skill_studio=True)
        for module in (general_tasks, skill_test, skill_runs, run_router):
            self.enterContext(patch.object(module, 'get_settings', return_value=self.settings))

        self.enterContext(patch.object(workspace, 'get_settings', return_value=replace(
            get_settings(), feature_authoring_workspace_writes=True)))
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='member', department=%s WHERE user_id=%s", (self.department, self.user))
            for uid, role in ((self.other, 'member'), (self.admin, 'admin')):
                conn.execute("""INSERT INTO users(user_id,username,password_hash,role,department,created_at,updated_at)
                    VALUES(%s,%s,'offline',%s,%s,'test','test')""", (uid, uid, role, self.department))

    def client(self, user_id=None, role='member'):
        app = FastAPI()
        for router in (general_authoring.router, skill_runs.router, general_tasks.router, skill_test.router):
            app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id or self.user, role, 'Workspace contract', 'offline', 'standard')

        def db():
            with self.connection() as conn:
                yield conn

        app.dependency_overrides[get_db] = db
        return TestClient(app)

    def asset(self, name, data):
        file_id = str(uuid4())
        storage = Path(get_settings().storage_root)
        path = storage / 'uploads' / f'{file_id}-{name}'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        with self.connection() as conn:
            conn.execute('''INSERT INTO files(file_id,original_name,stored_path,created_at,owner_user_id,
                visibility_scope,source_channel,lifecycle_status,storage_backend,storage_key,file_sha256,file_size_bytes)
                VALUES(%s,%s,%s,'test',%s,'user','library_upload','active','local',%s,%s,%s)''',
                (file_id, name, str(path), self.user, str(path.relative_to(storage)), sha256(data).hexdigest(), len(data)))
        return file_id

    def upload(self):
        client = record_api.PatientRecordApiTests.client(self)
        return record_api.PatientRecordApiTests.upload(self, client)

    def record(self):
        encounter, version = record_fixture.PatientRecordM1PGTests.readable(self, for_run=True)
        return {'encounter_id': encounter, 'version_id': version}

    def mda_record(self, *, extra_rows=()):
        """A frozen HIS snapshot whose original orders carry the calculation facts."""
        info_id = uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO mda_medcase_info(id,instid,mc_code,patient_name,visit_type,visit_number,visit_date)
                VALUES(%s,'synthetic',%s,'合成',2,%s,'2026-01-01')""", (info_id, uuid4().hex[:8], uuid4().hex[:8]))
            for row in (*CALCULATION_ROWS, *extra_rows):
                fields = row['fields']
                text = row.get('text') or '\n'.join(f'{label}：{fields[key]}' for label, key in CALCULATION_LABELS if key in fields)
                conn.execute("""INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json,visit_date)
                    VALUES(%s,%s,%s,%s,%s,%s::jsonb,'2026-01-01')""",
                    (uuid4().hex, info_id, row['data_source'], row['data_type'], text, json.dumps(fields, ensure_ascii=False)))
        api = record_api.PatientRecordApiTests.client(self)
        read = api.post('/api/v1/patient-records/his-records/read', json={'source_record_id': info_id},
                        headers={'Idempotency-Key': uuid4().hex})
        self.assertEqual(read.status_code, 200, read.text)
        result = read.json()['data']
        with self.connection() as conn:
            job = record_snapshots.claim(conn, result['operation_id'])
            conn.commit()
            version = conn.execute("""SELECT v.*,f.stored_path,f.storage_backend,f.storage_key FROM encounter_versions v
                JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s""", (result['version_id'],)).fetchone()
            original = record_snapshots.read_original(version)
            conn.commit()
            with patch.object(structure_storage, 'call_model', side_effect=AssertionError('model forbidden')):
                self.assertTrue(record_snapshots.process_snapshot(conn, job, version, original))
            conn.commit()
        base = f'/api/v1/patient-records/versions/{result["version_id"]}'
        candidate = next(c for c in api.get(base + '/identity-candidates').json()['data']['candidates']
                         if c['field'] == 'medical_record_no')
        confirmed = api.post(base + '/identity-confirmation', json={'revision': 1, 'action': 'new', 'values': [
            {'field': candidate['field'], 'value': candidate['value'], 'candidate_id': candidate['candidate_id']}]})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        return {'encounter_id': confirmed.json()['data']['encounter_id'], 'version_id': result['version_id']}

    def reference_file(self, conn):
        file_id = self.asset('reference.md', '合成参考原文。'.encode())
        doc_id = str(uuid4())
        conn.execute("""INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,owner_user_id,
            index_status,is_searchable,created_at,upload_status,parse_status)
            VALUES(%s,%s,'合成参考','guideline','library_upload',%s,'success',true,'test','success','success')""",
                     (doc_id, file_id, self.user))
        return file_id, doc_id

    def document_output(self, conn, opened, *, run_id, version_id, shape, unverified_sentence=None):
        material = opened.manifest()

        def check_access():
            self.assertEqual(document.files.open_material(conn, file_id=opened.file_id,
                                                         user_id=self.user).manifest(), material)

        runtime = FileRuntime(opened, material, version={'skill_version_id': version_id,
            'output_schema': {'author_shape': shape}}, run_id=run_id, check_access=check_access)
        packet = runtime.read_next({})
        runtime.returned(READ, packet, {})
        runtime.observer.input_sent([{'role': 'tool', 'content': json.dumps(packet)}])
        windows = packet['windows']
        citations = [dict(source_ref=window['source_ref'], quote=window['text']) for window in windows]
        if shape['kind'] == 'sections':
            payload = {'sections': [dict(key=section['key'], paragraphs=[dict(sentences=[
                dict(text=cite['quote'], citations=[cite])])])
                for section, cite in zip(shape['sections'], citations, strict=True)]}
            if unverified_sentence:
                payload['sections'][0]['paragraphs'][0]['sentences'].append(
                    dict(text=unverified_sentence, citations=[dict(citations[0], quote=unverified_sentence)]))
        else:
            payload = {'rows': [dict(cells={field['key']: cite['quote'] for field in shape['fields']},
                                     citations=[cite]) for cite in citations]}
        self.assertEqual(runtime.submit(payload)['needs_review'], int(bool(unverified_sentence)))
        result = runtime.finish()
        result['trace']['knowledge_grounding'] = result['knowledge_grounding']
        return result

    def workflow_material(self, conn, mode):
        if mode == materials.TABLE:
            from app.services.table_review_entry_service import file_path, inspect_table
            data = ('处方号,药品,用法\n' f'A{uuid4().hex[:4]},合成甲药,每日一次\n' f'B{uuid4().hex[:4]},合成乙药,每日两次\n').encode()
            file_id = self.asset('table-source.csv', data)
            mapping = inspect_table(Path(file_path(conn, file_id, self.user, False)))['mapping']
            return {'file_id': file_id, 'mapping': mapping}
        if mode == materials.RECORDS:
            return {'encounters': [self.record(), self.record()]}
        if mode == materials.CHAIN:
            text = '合成第一条原文要点。\n\n合成第二条原文要点。'
            return {'file_id': self.asset('chain-source.txt', (text + uuid4().hex[:4]).encode())}
        file_id = self.asset('section-source.pdf', self.pdf)
        doc_id = str(uuid4())
        conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','test')", (doc_id,))
        conn.execute("""INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
            owner_user_id,kb_tier,index_status,is_searchable,created_at,upload_status,parse_status)
            VALUES(%s,%s,'合成主资料','guideline','library_upload',%s,'personal','success',true,'test','success','success')""",
            (doc_id, file_id, self.user))
        # Separate the two pages into two segments and keep each page's raw excerpt.
        legacy_sections.canonical_pages(conn, file_id, doc_id, user_id=self.user,
                                        texts=['合成第一段原文。' * 500, '合成第二段原文。' * 500], page_start=1)
        return {'file_id': file_id}

    def workflow_record_step(self, conn):
        skill = apply_owner._create_skill_record(conn, draft=dict(draft_id=str(uuid4()), display_name='合成登记检查'),
                                                 user_id=self.user, skill_kind='prompt')
        bundle = Path(get_settings().storage_root) / 'bundles' / skill
        bundle.mkdir(parents=True)
        (bundle / 'SKILL.md').write_text('逐份检查登记内容。', encoding='utf-8')
        version = skill_service.create_skill_version(conn, skill, dict(version_label='冻结检查步骤',
            runtime_mode='deep_agent', execution_protocol='tool_runtime_v1', bundle_root_path=str(bundle),
            authoring_meta={'evidence_required': True},
            skill_config={'template': {'id': 'check_one_record', 'version': 1, 'variant': 'general_record_check'}},
            input_schema={'fields': [{'key': 'encounter', 'label': '登记资料', 'type': 'encounter', 'required': True}]}),
            caller_is_admin=True, caller_user_id=self.user)
        conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (skill,))
        conn.execute("UPDATE skill_versions SET is_published=1,runtime_status='ready' WHERE skill_version_id=%s", (version,))
        snapshots.create_version_snapshot(conn, skill, version)
        return {'skill_id': skill, 'version_id': version, 'summary_kind': 'coverage', 'use_saved_scope': True}

    def workflow_table_step(self, conn, *, name='合成逐行审核', output_schema=None, input_schema=None,
                            protocol='tool_runtime_v1'):
        """A published single-text reviewer with an author shape: the table batch can run and summarise it."""
        skill = apply_owner._create_skill_record(conn, draft=dict(draft_id=str(uuid4()), display_name=name),
                                                 user_id=self.user, skill_kind='prompt')
        bundle = Path(get_settings().storage_root) / 'bundles' / skill
        bundle.mkdir(parents=True)
        (bundle / 'SKILL.md').write_text('逐行审核处方内容。', encoding='utf-8')
        shape = {'version': 1, 'kind': 'row', 'conclusion': {'label': '结论', 'options': ['合理', '不合理']},
                 'fields': [{'key': 'reason', 'label': '理由', 'type': 'cited_text'}]}
        version = skill_service.create_skill_version(conn, skill, dict(version_label='冻结审核步骤',
            runtime_mode='deep_agent', execution_protocol=protocol, bundle_root_path=str(bundle),
            input_schema=input_schema or {'fields': [{'key': 'input', 'label': '审核对象', 'type': 'text', 'required': True}]},
            output_schema={'author_shape': shape} if output_schema is None else output_schema),
            caller_is_admin=True, caller_user_id=self.user)
        conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (skill,))
        conn.execute("UPDATE skill_versions SET is_published=1,runtime_status='ready' WHERE skill_version_id=%s", (version,))
        snapshots.create_version_snapshot(conn, skill, version)
        return {'skill_id': skill, 'version_id': version, 'grouping': 'row'}

    def freeze_workflow(self, conn, mode, facts, *, reserve_only=False, incomplete=False, legacy_chain=False):
        actor = CurrentUser(self.user, 'member', '合成作者', 'offline')
        identity = dict(user_id=self.user, is_admin=False)
        material = self.workflow_material(conn, mode)
        if mode == materials.RECORDS:
            self.enterContext(patch('app.services.patient_record_models.resolve_skill_run_model',
                return_value=SimpleNamespace(model_name='synthetic-approved-runtime', model_id='offline',
                                             config_version=1, model_capacity=CAPACITY)))
            focus, summary = '逐份读取登记内容。', '汇总检查覆盖。'
            original = focus + summary
            proposal = dict(processing='encounter', batch_plan=dict(
                object_kind='encounter', child_query=focus, summary_requirement=summary))
            requirements = self.workflow_record_step(conn)
        elif mode == materials.TABLE:
            original = '逐行检查处方表。汇总每行结论。'
            proposal = dict(processing='table', multi_step=True, batch_plan=dict(
                object_kind='table', grouping='row', summary_requirement='汇总每行结论。'))
            requirements = self.workflow_table_step(conn)
        elif mode == materials.CHAIN:
            step_quotes = facts['shape'].get('step_quotes')
            quotes = step_quotes or (CHAIN_FIRST, CHAIN_SECOND)
            original = ''.join(quotes)
            proposal = dict(processing='material', multi_step=True, step_chain=dict(
                steps=chain_steps(quotes)))
            requirements = {'steps': confirmed_chain_steps(quotes, facts['shape']['columns'])}
        else:
            original = '对同一份资料逐段整理。栏目：摘要、页码。'
            proposal = dict(processing='document', material_organization=dict(kind=mode, quote='逐段整理'))
            requirements = {'columns': facts['shape']['columns']}
        form = AuthoringFormInput(name='合成工作流', authoring_entry={'original_text': original})
        draft = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=form, **identity)
        root = draft['form_draft_id']
        conn.commit()

        def action(name, revision, payload):
            return actions.execute_action(conn, root_id=root, action=name, request_id=str(uuid4()),
                expected_workspace_revision=revision, base=None, payload=payload, **identity)

        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
            identified = action('identify', 0, {})['draft']['workspace']
        self.assertEqual(identified['adapter_key'], workflow.KEY)
        action('confirm_workflow_requirements', 1, requirements)
        if legacy_chain:
            row, ws, _ = workspace._owned(conn, root, self.user)
            ws['adapter_draft']['requirements'] = dict(steps=[
                dict(text=quotes[0], columns=facts['shape']['columns']), dict(text=quotes[1])])
            workspace._write(conn, row, ws)
            conn.commit()
        inspected = action('inspect_workflow_material', 2, material)['result']
        self.assertEqual(len(inspected['objects']), 1 if mode == materials.CHAIN else 2)
        action('confirm_workflow_material', 2, dict(material, slot='primary', selection_digest=inspected['selection_digest']))
        request = dict(root_id=root, request_key=str(uuid4()), expected_workspace_revision=3, purpose='initial')
        if reserve_only:
            attempt = workspace.reserve_attempt(conn, **request, **identity)
            attempt = workspace._prepare_version(conn, root, request['request_key'], attempt, **identity)
            return SimpleNamespace(root=root, run=attempt['run_id'], skill=attempt['skill_id'],
                version=attempt['version_id'], source=attempt['source_draft_id'], request=request, original=original)

        response, run_id = asyncio.run(workspace.start_attempt(conn, actor=actor, **request))
        self.assertEqual(response.status_code, 200)
        result = self.deliver_workflow(conn, run_id, facts['text'], incomplete=incomplete)
        self.assertEqual(result.selection['kind'], mode)
        if mode == materials.TABLE and not incomplete:
            self.confirm_table_summary(conn, run_id)
        preview = skill_test._project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=False)
        workspace._advance(conn, root, request['request_key'], preview, **identity, reviewable=not incomplete)
        conn.commit()
        return SimpleNamespace(**vars(result), root=root, request=request, original=original, material=material,
                               text=facts['text'], preview=preview)

    def deliver_workflow(self, conn, run_id, text, *, incomplete=False):
        run = bindings.saved_row(conn, run_id)
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (run['skill_version_id'],))
        _, declared, binding, selection = bindings.read_binding(conn, run, user_id=self.user, version=version)
        mode = declared['kind']
        self.assertEqual(mode, selection['kind'])
        graph, steps = managed_workflow.validate_frozen(conn, version, user_id=self.user)
        if mode == materials.CHAIN:
            return self.deliver_chain(conn, run, version, binding, selection, graph, steps, text, incomplete=incomplete)
        if mode == materials.TABLE:
            return self.deliver_table(conn, run, version, binding, selection, graph, steps, text, incomplete=incomplete)
        if mode == materials.SECTIONS:
            node = 'organize'
            ctx = SimpleNamespace(conn_factory=self.connection, parent_run_id=run_id, workspace_material=selection,
                workspace_binding=binding, workflow_inputs={}, manifest=graph['frozen_dependencies'],
                deadline=float('inf'), user_id=self.user)
            conn.commit()
            materials.sections.prepare(ctx)
        else:
            node = 'check_record'
            batch.prepare_submitted_batch(conn, run_id)
        step = steps[graph['frozen_dependencies']['skills'][node]['skill_version_id']]
        nodes = []
        for index, row in enumerate(ledger.items(conn, run_id)):
            item = selection['objects'][index]
            if loads_json(row['result_json'], {}).get('reuse'):
                self.assertEqual(row['status'], 'success')
                self.assertIsNone(row['child_run_id'])
            elif incomplete and index == 1:
                ledger.update(conn, row, status='failed', commit=False)
                if row['child_run_id']:
                    conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (row['child_run_id'],))
            elif mode == materials.SECTIONS:
                child = self.freeze_section_result(conn, run, step, row, item, text, index)
                nodes.append(dict(node_id=node, type='skill', iteration_index=index, status='success', child_run_id=child))
            else:
                child = row['child_run_id']
                self.assertIsNotNone(child, row.get('error_code'))
                body = text if index == 0 else '合成独立第二份。'
                report = dict(analysis_completion='completed', ledger_status='not_applicable',
                              issues=[dict(issue_id='synthetic', problem=body)], encounter_ref=item['resource'])
                child_row = bindings.saved_row(conn, child)
                submitted = seal_submission(dict(output=body, output_object=report, trace={}),
                    run_id=child, version=step, original_input=loads_json(child_row['inputs_json'], {}))
                conn.execute("""UPDATE general_runs SET status='success',output=%s,output_object_json=%s,trace_json=%s
                    WHERE run_id=%s""", (body, dumps_json(report), dumps_json(submitted['trace']), child))
                ledger.update(conn, row, status='success', commit=False)

        if mode == materials.RECORDS:
            nodes.append(dict(node_id='check_records', type='iteration', status='success', item_count=len(selection['objects'])))
        conn.execute("""UPDATE general_runs SET status='success',ended_at=%s,output=%s,workflow_trace_json=%s
            WHERE run_id=%s""", (utc_now_iso(), '不可直接使用的合成父正文', dumps_json({'nodes': nodes}), run_id))
        if run['run_purpose'] == 'studio_eval':
            record_workflow_v2_run_proof(conn, run_id=run_id, manifest=graph['frozen_dependencies'],
                hashes=workflow_v2_hashes(graph), run_purpose='studio_eval', external_write_test_mode='real',
                execution_scope=binding['private']['execution_scope'],
                reused=list((binding['private'].get('revision_plan') or {}).get('reuse', {})))
        conn.commit()
        return SimpleNamespace(run=run_id, skill=version['skill_id'], version=version['skill_version_id'],
            source=refs.meta(version)['form_source']['form_draft_id'], selection=selection, binding=binding,
            graph=graph, step=step, node=node, object_key=selection['objects'][0]['item_key'])

    def confirm_table_summary(self, conn, run_id):
        """The author generates and confirms this trial's summary, as the publish proof requires."""
        from app.services import batch_report_service as reports, general_task_service as tasks

        async def queued(*_args, **_kwargs):
            return None

        with patch.object(reports, 'enqueue_report', queued), patch.object(reports, 'get_conn', self.connection), \
                patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('default summary called a model')) as model:
            reports.request_report(conn, run_id, user_id=self.user, role='member')
            reports.run_report(run_id)
            confirmed = reports.confirm_report(conn, run_id, user_id=self.user, role='member')
        model.assert_not_called()
        self.assertEqual(confirmed['report_kind'], 'blueprint')
        self.assertTrue(confirmed['docx_path'].endswith('.docx'), confirmed)
        self.assertTrue(confirmed['xlsx_path'].endswith('.xlsx'), confirmed)
        self.assertTrue(confirmed['confirmed'], confirmed)
        conn.commit()

    def deliver_table(self, conn, run, version, binding, selection, graph, steps, text, *, incomplete=False):
        """The table runtime prepares the frozen groups; each group's reviewer child is a bound, sealed run."""
        from app.services import user_table_review as table_runtime

        run_id = run['run_id']
        step = steps[graph['frozen_dependencies']['skills']['judge']['skill_version_id']]
        conn.commit()
        ctx = SimpleNamespace(conn_factory=self.connection, parent_run_id=run_id, runtime_options={},
            manifest=graph['frozen_dependencies'], evidence_version=version, user_table_definition=graph,
            user_id=self.user)
        prepared = table_runtime.prepare(ctx, workflow.workflow_inputs(bindings.declaration(version), binding, selection))
        items = prepared.outputs['items'].value
        nodes, reports = [], []
        for index, row in enumerate(ledger.items(conn, run_id)):
            if incomplete and index == 1:
                ledger.update_table(conn, row, status='failed', error_code='workflow_table_item_failed',
                                    safe_reason='合成未完成', commit=False)
                reports.append({'item_index': index, 'status': 'failed'})
                continue
            body = text if index == 0 else '合成独立第二行。'
            # As the executor writes it: the reviewer child is bound to this parent's exact group.
            child, options = str(uuid4()), {bindings.LEGACY_KEY: dict(parent_run_id=run_id, item_key=row['item_key'])}
            inputs = {'input': items[index]['material']}
            bindings.bind_child_material(conn, step, options, run_id=child, user_id=self.user,
                run_purpose=run['run_purpose'], parent_run_id=run_id, node_id='judge',
                object_key=row['item_key'], inputs=inputs, input_files=[])
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
                input_text,created_at,ended_at,parent_run_id,options_json,inputs_json,output)
                VALUES(%s,%s,%s,%s,%s,'success','',%s,%s,%s,%s,%s,%s)""",
                (child, step['skill_id'], step['skill_version_id'], self.user, run['run_purpose'], utc_now_iso(),
                 utc_now_iso(), run_id, dumps_json(options), dumps_json(inputs), body))
            result = {'item_key': row['item_key'], 'verdict': '不合理', 'findings': [
                {'verdict': '不合理', 'reason': body, 'basis': []}]}
            saved = {'result': result, 'tool_calls': [], 'deliveries': [],
                     'child_run': {'run_id': child, 'skill_id': step['skill_id'],
                                   'skill_version_id': step['skill_version_id'], 'status': 'success'}}
            ledger.update_table(conn, row, status='success', result=saved, commit=False)
            nodes.append(dict(node_id='judge', type='skill', iteration_index=index, status='success', child_run_id=child))
            reports.append({'item_index': index, 'status': 'success', **saved})
        nodes.append(dict(node_id='review_objects', type='iteration', status='failed' if incomplete else 'success',
                          item_count=len(items)))
        status = 'failed' if incomplete else 'success'
        conn.execute("""UPDATE general_runs SET status=%s,ended_at=%s,output=%s,output_object_json=%s,workflow_trace_json=%s
            WHERE run_id=%s""", (status, utc_now_iso(), '不可直接使用的合成父正文',
            dumps_json({'reports': reports, 'batch_status': 'all_succeeded'}), dumps_json({'nodes': nodes}), run_id))
        if run['run_purpose'] == 'studio_eval':
            record_workflow_v2_run_proof(conn, run_id=run_id, manifest=graph['frozen_dependencies'],
                hashes=workflow_v2_hashes(graph), run_purpose='studio_eval', external_write_test_mode='real',
                execution_scope=binding['private']['execution_scope'], reused=[])
        conn.commit()
        return SimpleNamespace(run=run_id, skill=version['skill_id'], version=version['skill_version_id'],
            source=refs.meta(version)['form_source']['form_draft_id'], selection=selection, binding=binding,
            graph=graph, step=step, node='judge', object_key=selection['objects'][0]['item_key'])

    def deliver_chain(self, conn, run, version, binding, selection, graph, steps, text, *, incomplete=False):
        """Freeze a checked file reader followed by the declared writer children."""
        run_id, node = run['run_id'], materials.CHAIN_READER
        step = steps[graph['frozen_dependencies']['skills'][node]['skill_version_id']]
        reuse = ((binding['private'].get('revision_plan') or {}).get('reuse') or {}).get(node)
        file_id = selection['objects'][0]['file_id']
        if reuse:
            child = reuse['child_run_id']
        else:
            child = str(uuid4())
            options = {}
            bindings.bind_child_material(conn, step, options, run_id=child, user_id=self.user,
                run_purpose=run['run_purpose'], parent_run_id=run_id, node_id=node, object_key='root',
                inputs={materials.CHAIN_FILE_FIELD: file_id}, input_files=[file_id])
            opened = document.files.open_material(conn, file_id=file_id, user_id=self.user)
            shape = json.loads(step['output_schema_json'])['author_shape']
            sealed = self.document_output(conn, opened, run_id=child, version_id=step['skill_version_id'], shape=shape)
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
                input_text,created_at,parent_run_id,options_json,inputs_json,input_files_json,output,output_object_json,
                trace_json,skill_version_snapshot_json)
                VALUES(%s,%s,%s,%s,%s,'success','',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (child, step['skill_id'], step['skill_version_id'], self.user, run['run_purpose'], utc_now_iso(),
                 run_id, dumps_json(options), dumps_json({materials.CHAIN_FILE_FIELD: file_id}), dumps_json([file_id]),
                 sealed['output'], dumps_json(sealed['output_object']), dumps_json(sealed['trace']),
                 dumps_json({bindings.KEY: bindings.declaration(step), '_runtime_limits': freeze_version(conn, step)})))
        first = conn.execute('SELECT output,output_object_json FROM general_runs WHERE run_id=%s', (child,)).fetchone()
        quote = next(iter(json.loads(first['output_object_json'])['units'][0]['cells'].values()))
        nodes = [dict(node_id=node, type='skill', status='success', child_run_id=child, **({'reused': True} if reuse else {}))]
        status = 'failed' if incomplete else 'success'
        requirements = bindings.declaration(version)['requirements']
        checked_handoff = chains.is_v2(requirements)
        written_result = {}
        if not incomplete:
            previous_node, previous_child = node, child
            for step_config in chains.steps(requirements)[1:]:
                writer_node = step_config['node']
                writer = steps[graph['frozen_dependencies']['skills'][writer_node]['skill_version_id']]
                writer_child, options = str(uuid4()), {}
                handoff_text = first['output']
                if checked_handoff:
                    handoff_text = workflow.step_handoff(conn, binding, selection, node_id=previous_node,
                        child_run_id=previous_child, user_id=self.user)['text']
                handoff = {materials.CHAIN_HANDOFF_FIELD: handoff_text}
                bindings.bind_child_material(conn, writer, options, run_id=writer_child, user_id=self.user,
                    run_purpose=run['run_purpose'], parent_run_id=run_id, node_id=writer_node,
                    object_key='root', inputs=handoff, input_files=[])
                written_result = {'paragraphs': [{'text': text, 'basis': quote}]}
                written = seal_submission(
                    dict(output=json.dumps(written_result, ensure_ascii=False), output_object=written_result, trace={}),
                    run_id=writer_child, version=writer, original_input=handoff)
                conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
                    input_text,created_at,parent_run_id,options_json,inputs_json,output,output_object_json,trace_json,
                    skill_version_snapshot_json)
                    VALUES(%s,%s,%s,%s,%s,'success','',%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (writer_child, writer['skill_id'], writer['skill_version_id'], self.user, run['run_purpose'],
                     utc_now_iso(), run_id, dumps_json(options), dumps_json(handoff), written['output'],
                     dumps_json(written_result), dumps_json(written['trace']),
                     dumps_json({'_runtime_limits': freeze_version(conn, writer)})))
                nodes.append(dict(node_id=writer_node, type='skill', status='success', child_run_id=writer_child))
                previous_node, previous_child, quote = writer_node, writer_child, text
        result = dict(status=status, output='', output_object={} if incomplete else {
            chains.output_key(requirements): json.dumps(written_result, ensure_ascii=False)})
        result = workflow.accept_runtime_result(result, version=version, run_id=run_id, original_input={})
        author = workflow.project_author_result(version, result) if not incomplete else None
        conn.execute("""UPDATE general_runs SET status=%s,ended_at=%s,output=%s,output_object_json=%s,trace_json=%s,
            workflow_trace_json=%s,author_result_json=%s WHERE run_id=%s""",
            (status, utc_now_iso(), result['output'], dumps_json(result['output_object']), dumps_json(result.get('trace') or {}),
             dumps_json({'nodes': nodes}), dumps_json(author) if author else None, run_id))
        if run['run_purpose'] == 'studio_eval':
            record_workflow_v2_run_proof(conn, run_id=run_id, manifest=graph['frozen_dependencies'],
                hashes=workflow_v2_hashes(graph), run_purpose='studio_eval', external_write_test_mode='real',
                execution_scope=binding['private']['execution_scope'],
                reused=list((binding['private'].get('revision_plan') or {}).get('reuse', {})))
        conn.commit()
        return SimpleNamespace(run=run_id, skill=version['skill_id'], version=version['skill_version_id'],
            source=refs.meta(version)['form_source']['form_draft_id'], selection=selection, binding=binding,
            graph=graph, step=step, node=node, object_key='root', child=child)

    def workflow_first_child(self, conn, run_id):
        rows = ledger.items(conn, run_id)
        if rows and rows[0]['profile'] == 'user_table_review/v1':
            return json.loads(rows[0]['result_json'])['child_run']['run_id']
        if rows:
            return rows[0]['child_run_id']
        trace = conn.execute('SELECT workflow_trace_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        return next(node['child_run_id'] for node in json.loads(trace['workflow_trace_json'])['nodes']
                    if node['node_id'] == materials.CHAIN_READER)

    def revoke_workflow_material(self, conn, saved, *, index=None):
        if saved.selection['kind'] in (materials.SECTIONS, materials.CHAIN, materials.TABLE):
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s',
                         (self.other, saved.material['file_id']))
        else:
            conn.execute("UPDATE users SET department='独立合成部门' WHERE user_id=%s", (self.other,))
            records = saved.material['encounters'] if index is None else [saved.material['encounters'][index]]
            for record in records:
                conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s',
                             (self.other, record['encounter_id']))
                conn.execute('UPDATE encounter_versions SET uploaded_by=%s WHERE version_id=%s',
                             (self.other, record['version_id']))
        conn.commit()

    def publish_workflow(self, conn, saved):
        from app.services.authoring_workspace_identity import review_readiness

        _, ws, _ = workspace._owned(conn, saved.root, self.user)
        workspace.update_workspace(conn, root_id=saved.root, user_id=self.user,
            expected_workspace_revision=ws['workspace_revision'], review_run_id=saved.run)
        version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (saved.version,)).fetchone()
        reviewed = review_readiness(conn, version)
        skill_service.publish_version(conn, saved.skill, saved.version, '合成离线发布',
                                     user_id=self.admin, is_admin=True, workspace_review_run_id=saved.run,
                                     workspace_review_digest=reviewed['review_digest'])
        conn.commit()

    def launch_workflow(self, saved, *, inputs=None, options=None):
        material = saved.material
        selection = ({'material': material['file_id']} if saved.selection['kind'] == materials.CHAIN
                     else {'file': material['file_id'], 'mapping': json.dumps(saved.selection['mapping'], ensure_ascii=False)}
                     if saved.selection['kind'] == materials.TABLE
                     else {} if 'file_id' in material else material)
        with patch.object(tasks, '_EXECUTOR') as executor:
            response = self.client().post('/api/v1/skill-runs', json={
                'skill_id': saved.skill, 'skill_version_id': saved.version,
                'general_input': {**selection, **(inputs or {})},
                'input_files': [material['file_id']] if 'file_id' in material else [],
                'runtime_options': {'options': options or {}},
            })
        self.assertEqual(response.status_code, 200, response.text)
        run_id = response.json()['data']['run_id']
        executor.submit.assert_called_once()
        self.assertEqual(executor.submit.call_args.args[1], run_id)
        return run_id

    def freeze_section_result(self, conn, parent, step, row, item, text, index):
        child = str(uuid4())
        options = {'_document_section': item}
        purpose = parent['run_purpose']
        bindings.bind_child_material(conn, step, options, run_id=child, user_id=self.user, run_purpose=purpose,
            parent_run_id=parent['run_id'], node_id='organize', object_key=item['item_key'], inputs={}, input_files=[])
        span = item['primary'][0]
        canonical = fetch_one(conn, 'SELECT * FROM kb_chunks WHERE kb_chunk_id=%s', (span['chunk_id'],))
        receipts = HostReceiptRegistry(request_id=child, scope='skill_kb', run_id=child)
        receipt = receipts.mint(document_id=canonical['doc_id'], document_name=item['document_name'],
            chunk_id=canonical['kb_chunk_id'], page_no=canonical['page_no'], parse_run_id=canonical['parse_run_id'],
            projection_id=canonical['projection_id'], evidence_text_hash=canonical['evidence_text_hash'],
            excerpt=canonical['evidence_text'][span['start']:span['start'] + 8], usage='citation',
            runtime_owner='tool_runtime', origin_run_id=child)
        grounding = project_knowledge_grounding(receipts, CitationValidation(accepted=(receipt,)))
        source, = grounding['sources']
        table = dict(columns=['摘要', '页码'], rows=[dict(cells={'摘要': text if index == 0 else '合成独立第二段。',
            '页码': str(item['pages'][0])}, status='已核对依据', review_reasons=[],
            basis=[{**source, 'quote': source['excerpt']}])],
            section=dict(item_key=item['item_key']), completion=dict(status='complete'))
        trace = {'knowledge_grounding': grounding}
        result = seal_submission(dict(output=text, output_object=table, trace=trace), run_id=child,
                                 version=step, original_input={})
        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,run_purpose,status,
            input_text,created_at,parent_run_id,options_json,inputs_json,output,output_object_json,trace_json,
            skill_version_snapshot_json)
            VALUES(%s,%s,%s,%s,%s,'success','',%s,%s,%s,'{}',%s,%s,%s,%s)""",
            (child, step['skill_id'], step['skill_version_id'], self.user, purpose, utc_now_iso(), parent['run_id'],
             dumps_json(options), result['output'], dumps_json(result['output_object']), dumps_json(result['trace']),
             dumps_json({'_runtime_limits': freeze_version(conn, step)})))
        ledger.update_table(conn, row, status='success', result={'child_run': {'run_id': child}}, commit=False)
        conn.execute('UPDATE workflow_v2_iteration_items SET child_run_id=%s WHERE parent_run_id=%s AND item_index=%s',
                     (child, parent['run_id'], row['item_index']))
        return child

    def freeze(self, conn, key, *, text, variant, report=None, shape=None, reference=False, purpose='studio_eval', run_identifier=None):
        """Install the saved JSON written by the hosts; all subsequent reads use real owners."""
        root_id, source_id, request_key, session_id, skill_id, version_id, run_id = [str(uuid4()) for _ in range(7)]
        run_id = run_identifier or run_id
        source_file = self.reference_file(conn) if reference else None
        form = AuthoringFormInput(name='合成合同', basis_file_ids=[source_file[0]] if reference else [],
                                  authoring_entry={'original_text': text, 'route': 'material'})
        attempt = dict(purpose='initial', source_draft_id=source_id, skill_id=skill_id, version_id=version_id,
                       run_id=run_id, sequence=0, shape={}, expected_workspace_revision=0,
                       request_digest=refs.digest([0, 'initial', None, None]))
        ws = dict(root_id=root_id, adapter_key=key, skill_id=skill_id, attempts={request_key: attempt},
                  workspace_revision=1, materials={}, feedback={}, active_attempt_key=request_key, shape=shape, review_target=None,
                  current={'run_id': run_id, 'version_id': version_id})
        source_metadata = {}
        version_columns = dict(logic_notes=text, output_schema_json='{}', input_schema_json='{}',
                               skill_config_json='{}', runtime_mode='default', execution_protocol='tool_runtime_v1',
                               bundle_root_path=None, runtime_adapter=None)
        run_options = {}
        input_files = []
        primary_id = None
        trace = {}
        body = text
        encounter = None

        if key == document.KEY:
            material_text = text + ('\n\n第二个独立原文。' if len(shape.get('sections', [])) == 2 else '')
            primary_id = self.asset('source.txt', material_text.encode())
            form, confirmed = document.prepare_form(form, shape)
            source_metadata.update(document._source(form, confirmed, 'per_run', None))
            version_columns['output_schema_json'] = json.dumps({'author_shape': confirmed})
            declared = source_metadata['workspace_material']
            version_material = {'form_source': {'workspace_material': declared}}
            version = dict(skill_id=skill_id, skill_version_id=version_id, authoring_meta_json=json.dumps(version_material))
            # Freeze the file bytes using the production ordinary-file owner.
            opened = document.files.open_material(conn, file_id=primary_id, user_id=self.user)
            sealed = self.document_output(conn, opened, run_id=run_id, version_id=version_id, shape=confirmed)
            body, report, trace = sealed['output'], sealed['output_object'], sealed['trace']
            material = dict(adapter_key=key, material_id=primary_id,
                            material_revision=opened.manifest()['material_revision'], source_kind='file')
            attempt.update(shape=confirmed, material=material)
            ws['materials']['primary'] = material
            if purpose == 'studio_eval':
                package = document.preview_launch_kwargs(
                    ws, attempt, material, user_id=self.user)['workspace_material_binding']
                _, run_options = document.validate_preview_material_binding(conn, ws, attempt, package,
                    user_id=self.user, input_files=[], supplementary_files=[])
            else:
                bindings.bind_formal_material(conn, version, run_options, run_id=run_id,
                    user_id=self.user, run_purpose=purpose, input_files=[primary_id], supplementary_files=[],
                    inputs={'material_file': primary_id})

        if key == table.KEY:
            primary_id = self.asset('rows.csv', '编号,测量值\nA,7\nB,9\n'.encode())
            conn.execute("UPDATE files SET visibility_scope='shared' WHERE file_id=%s", (primary_id,))
            policy = table.InputPolicy(grouping='row', check_fields={'measurement': ['测量值']}).model_dump(
                mode='json', exclude_none=True)
            mapping = table.confirmed_mapping(dict(sheet='CSV', header_rows=[1], data_start_row=2,
                column_mapping={'测量值': 'B'}), policy)
            prepared = table._read(conn, primary_id, mapping, self.user)
            obj = prepared['objects'][0]
            receipt = dict(file_id=primary_id, file_hash=prepared['file_hash'], mapping=mapping,
                           rows=obj['row_indices'], object_hash=table.digest(obj), policy_hash=table.digest(policy))
            selection = table._save_selection(ws, receipt, 'primary')
            attempt.update(material=selection, shape={'policy': policy})
            if purpose == 'studio_eval':
                run_options[bindings.LEGACY_KEY] = table._legacy_trial_binding(ws, attempt, selection)
            checklist = dict(author_hash=refs.digest(text), checks=[], policy=policy)
            source_metadata['confirmed_checklist'] = checklist
            version_columns.update(output_schema_json=json.dumps({table.POLICY_KEY: policy}),
                                   logic_notes=table.effective_author_text(text, checklist))

        raw = form.model_dump(mode='json')
        source = dict(workspace_root_id=root_id, form_draft_id=source_id, source_revision=0, source_hash=refs.digest(raw))
        generation = dict(source_revision=0, source_hash=source['source_hash'], source_form=raw,
                          session_id=session_id, started=True)
        if key == document.KEY:
            source['workspace_material'] = source_metadata['workspace_material']
        if key == table.KEY:
            source['confirmed_checklist_hash'] = refs.digest(source_metadata['confirmed_checklist'])
            generation['checks'] = source_metadata['confirmed_checklist']['checks']
        if key == checking.KEY:
            caps = authoring_bridge_sources(conn, user_id=self.user, is_admin=False)
            caps['packet_runtime'] = dict(packet_v2.approved_generation_defaults(CAPACITY['packet_v2']['authoring_defaults']),
                                          model='synthetic-approved-runtime')
            declarations = {}
            if variant == 'calculation_segment':
                authored, confirmed, declarations, encounter = self.calculation_confirmation(conn, caps)
            else:
                authored = checkpoint('laboratory')
                confirmed = confirmation(authored, 'laboratory', columns=False)
                pdf_source = next(source for source in caps['sources'] if source.get('source_kind') == 'pdf'
                                  and source.get('pdf_tables'))
                confirmed['target']['source_id'] = pdf_source['id']
                confirmed['background_source_ids'] = []
                confirmed.update(object_unit=variant, capabilities_hash=bridge.capabilities_hash(caps))
            compiled = bridge.compile_bridge(authored, confirmed, caps, name=form.name)
            spec = compiled['candidate']['skill_spec']
            bundle = Path(get_settings().storage_root) / 'bundles' / version_id
            for file in spec['bundle_files']:
                path = bundle / file['path']
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(file['content'], encoding='utf-8')
            version_columns.update(logic_notes=spec['system_prompt'], output_schema_json=json.dumps(spec['output_schema']),
                                   input_schema_json=json.dumps(spec['input_schema']), runtime_mode=spec['runtime_mode'],
                                   execution_protocol=spec['execution_protocol'],
                                   bundle_root_path=str(bundle),
                                   runtime_adapter=spec['runtime_mode'],
                                   skill_config_json=json.dumps(apply_owner._draft_skill_config(compiled['candidate'])))
            saved_checkpoint = dict(body=text, original_digest=refs.digest(text), display={}, declarations=declarations,
                core_rules=[dict(key=name, core_answer=answer) for name, answer in DEFAULTS.items()],
                general_policy_binding={}, platform_policy_binding={}, metadata_hash=refs.digest(text))
            source_metadata['workspace_checkpoint'] = saved_checkpoint
            candidate = {**compiled['candidate'], 'resources': [dict(file_id=source_file[0], role='reference')]
                         if reference else []}
            source['candidate_hash'] = form_candidate_hash(candidate)
            marker = dict(generation_key='frozen', checkpoint_id='frozen', checkpoint_hash=bridge.effective_checkpoint_hash(saved_checkpoint))
            source['runtime_bridge'] = marker
            generation.update(bridge_version=bridge.VERSION, bridge_source=source, candidate=candidate, **marker)

        for draft_id, assist, saved in (
            (root_id, {'workspace': ws}, {}),
            (source_id, {'workspace_source': {'root_id': root_id, 'request_key': request_key}},
             dict(source_metadata, generations=[generation])),
        ):
            conn.execute("""INSERT INTO authoring_form_drafts
                (form_draft_id,owner_user_id,create_request_id,schema_version,form_json,generation_json,assist_json)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (draft_id, self.user, str(uuid4()), forms.FORM_SCHEMA_VERSION, Jsonb(raw), Jsonb(saved), Jsonb(assist)))
        conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,
            owner_user_id,updated_by,execution_profile,skill_scope,created_at,updated_at)
            VALUES(%s,'合成合同',%s,'general','general','published',%s,%s,'general_flexible','general','test','test')""",
            (skill_id, apply_owner._stable_skill_code(session_id), self.user, self.user))
        members = [refs.member(conn, source_file[1], binding_scope='full')] if reference else []
        basis_source = dict(source, skill_id=skill_id, version_id=version_id) if key == checking.KEY else source
        basis = dict(schema_version=refs.SCHEMA, hash=refs.scope_hash(members), members=members, source=basis_source, baseline={})
        meta = dict(form_source=source, general_authoring_draft_id=session_id, reference_basis=basis, evidence_required=True)
        conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,logic_notes,output_schema_json,
            input_schema_json,skill_config_json,runtime_mode,execution_protocol,bundle_root_path,runtime_adapter,
            authoring_meta_json,is_published,runtime_status,created_at)
            VALUES(%(version_id)s,%(skill_id)s,'1',%(logic_notes)s,%(output_schema_json)s,%(input_schema_json)s,
                %(skill_config_json)s,%(runtime_mode)s,%(execution_protocol)s,%(bundle_root_path)s,%(runtime_adapter)s,
                %(authoring_meta_json)s,0,'ready','test')""",
            dict(version_columns, version_id=version_id, skill_id=skill_id, authoring_meta_json=json.dumps(meta)))
        if variant is not None:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
            self.assert_frozen_object_unit(validate_packet_declaration(version), variant,
                                           execution=object_value(version, 'skill_config').get('packet_execution'))
            if variant == 'calculation_segment':
                self.assert_calculation_facts(calculation.material_preview(
                    conn, authored, caps, confirmed, user_id=self.user, is_admin=False)['fixed'])
        snapshot = dict(_workspace_root_id=root_id) if purpose == 'studio_eval' else {}
        if key == document.KEY:
            snapshot[bindings.KEY] = source_metadata['workspace_material']
        if purpose == 'studio_eval':
            run_options.update(kb_scope={'doc_ids': [entry['doc_id'] for entry in members]})
            run_options[refs.RUN_KEY] = dict(schema_version=refs.SCHEMA, run_id=run_id, skill_id=skill_id,
                version_id=version_id, user_id=self.user, basis_hash=basis['hash'], source=basis_source)
        author_result = ({'shape': shape, 'state': 'done',
            'sections': {section['key']: text for section in shape.get('sections', [])}} if shape else None)
        if key == document.KEY:
            author_result = document.project_author_result({'output_schema': {'author_shape': confirmed}}, sealed)
        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
            created_at,output,run_purpose,output_object_json,author_result_json,options_json,skill_version_snapshot_json,
            input_files_json,department_id,visibility_scope,trace_json)
            VALUES(%s,%s,%s,%s,'','success','2026-01-01T00:00:00Z',%s,%s,%s,%s,%s,%s,%s,%s,'shared',%s)""",
            (run_id, skill_id, version_id, self.user, body, purpose, json.dumps(report) if report is not None else None,
             json.dumps(author_result) if author_result is not None else None, json.dumps(run_options), json.dumps(snapshot), json.dumps(input_files), self.department, json.dumps(trace)))
        conn.commit()
        return SimpleNamespace(run=run_id, skill=skill_id, version=version_id, root=root_id, source=source_id,
                               reference=source_file[0] if reference else None, primary=primary_id, options=run_options, trace=trace, report=report, shape=shape, request_key=request_key,
                               encounter=encounter)

    def calculation_confirmation(self, conn, caps):
        """Confirm fixed calculation through the production author-choice compiler."""
        sample = self.mda_record()
        authored = checkpoint('medication')
        for row in authored['core_rules']:
            if row['key'] == 'C4':
                for answer in (row.get('core_answer'), row.get('effective_answer')):
                    if answer:
                        answer.update(facts=calculation.SUPPORTED_FACTS, overview='unused', limit='')
        quotes = dict(CALCULATION_QUOTES)
        authored['body_text'] += '\n' + '\n'.join(quotes.values())
        declarations = dict(independent=False, quotes={}, object_unit='calculation_segment', calculation_quotes=quotes)
        authored['declarations'] = declarations
        source = next(s for s in bridge.source_map(caps).values()
                      if calculation.eligible(s) and s['data_types'] == ['MEDICATION'])
        aspects = bridge.core_answers(authored)['C1']['aspects']
        choices = calculation.Choices(source_id=source['id'], sample_version_id=sample['version_id'],
            include=[dict(name='合成品种', group='合成品种', form='合成剂型')], unmatched='pending',
            start='same_day', temporary='execution', include_end=True, use_discharge=False, gap_days=0,
            same_day='count_each', day_count_aspects=[aspects[-1]['id']],
            daily_dose=dict(aspect=aspects[0]['id'], unit='mg', frequencies={'QD': '1'}))
        confirmed = calculation.make_confirmation(authored, caps, choices,
            dict(ok='no_concern', issue='issue', manual='manual_required'))
        return authored, confirmed, declarations, sample

    def assert_calculation_facts(self, fixed):
        """The model-free trial of the confirmed plan over the fixture's original orders."""
        exact, alias, derived = (row['fields'] for row in CALCULATION_ROWS)
        self.assertCountEqual([(row['data_type'], row['raw_fields']['drug_name']) for row in fixed['source_rows']],
                         [('MEDICATION', alias['drug_name']), ('MEDICATION', exact['drug_name'])])
        objects = {obj['source_status']: obj for obj in fixed['objects'].values()}
        self.assertEqual(set(objects), {'included', 'unknown'})
        segment, pending = objects['included'], objects['unknown']
        self.assertEqual(segment['issues'], [])
        self.assertIn(f"{exact['order_start_date']} 至 {exact['order_end_date']}", segment['name'])
        member, = segment['members']
        self.assertEqual({key: member['raw_fields'][key] for key in exact}, exact)
        self.assertTrue(member['verified'])
        self.assertTrue(all(source['locator']['kind'] == 'snapshot_detail' for source in member['sources']))
        self.assertEqual(pending['issues'], ['unconfirmed_scope'])
        gap, = pending['members']
        self.assertEqual(gap['raw_fields']['dose'], alias['dose'])
        steps = fixed['receipt']['core_receipt']['steps']
        for step, item in (('days-count', 'days'), ('dose-by-day', 'dose')):
            self.assertIn({'code': 'aggregate_scope_incomplete', 'item_id': item, 'row_ids': [gap['row_id']]},
                          steps[step]['issues'])
        members = [m['raw_fields'] for obj in fixed['objects'].values() for m in obj['members']]
        self.assertNotIn(derived['order_start_date'], [fields['order_start_date'] for fields in members])

    def pending_packet_capabilities(self, config):
        """Exact packet bindings this version uses that the deployed catalog does not offer members."""
        try:
            catalog.assert_packet_v2_catalog_selection(config)
        except ValueError as error:
            return sorted(str(error).split('; '))
        return []

    def scoped_catalog_approval(self, config):
        """Deployed acceptance plus a process-local passed proof for each binding still pending.

        Never mutates deployed acceptance; hashes come from this current tree.
        """
        pending = {code.removeprefix('packet_v2_capability_unavailable:') for code in self.pending_packet_capabilities(config)}
        policy, deployed = catalog._load_catalog_metadata()
        with patch.object(catalog, '_catalog_hash', wraps=catalog._catalog_hash) as hashes:
            admin = catalog.build_runtime_capability_catalog(role='admin', include_resources=False)
        deps = next(call.args[0]['dependencies'] for call in hashes.call_args_list if 'entry' in call.args[0])
        proofs = [AcceptanceRef(record_id='SYNTHETIC-CONTRACT:' + binding['id'], kind='real_data',
            entry_ref=catalog.binding_entry_ref(entry, binding), binding_ref=binding['id'], status='passed',
            code_revision='SYNTHETIC-NOT-ACCEPTANCE', implementation_hash=binding['implementation_hash'],
            dependencies=deps, dataset_ref='tests/fixtures/synthetic', protocol_ref='tests/fixtures/synthetic',
            result_ref='tests/fixtures/synthetic', result_hash='0' * 64, approved_by='SYNTHETIC-TEST-ONLY',
            approved_at='2026-11-09T00:00:00Z')
            for entry in admin['entries'] if entry['id'] in pending for binding in entry['bindings']]
        self.assertEqual({proof.entry_ref.id for proof in proofs}, pending)
        index = AcceptanceIndex(schema_version=deployed.schema_version, records=[*deployed.records, *proofs])
        return patch.object(catalog, '_load_catalog_metadata', return_value=(policy, index))

    def assert_frozen_object_unit(self, declaration, variant, *, execution):
        # Original-row runtime declarations identify the unit by their
        # collection. A new unit must be explicit, even on that collection.
        # The unit is frozen in the packet execution spec, not the contract.
        self.assertIsNotNone(declaration, 'missing frozen runtime declaration')
        self.assertIsInstance(execution, dict, 'missing frozen packet execution')
        unit = execution.get('object_unit')
        if unit is None and declaration['object_collection'] == 'record_source_rows':
            unit = 'source_row'
        self.assertEqual(unit, variant, 'frozen runtime object_unit')
