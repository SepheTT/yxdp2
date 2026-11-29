"""PG persistence and HTTP helpers for synthetic frozen workspace runs."""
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
from app.schemas.auth import CurrentUser
from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_service as forms
from app.services import authoring_runtime_bridge as bridge
from app.services import authoring_workspace_checking as checking
from app.services import authoring_workspace_document as document
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_table as table
from app.services import general_authoring_service as apply_owner
from app.services import skill_reference_scope_service as refs
from app.services import skill_run_router_service as run_router
from app.services import workspace_material_binding as bindings
from app.services.authoring_form_assembler import form_candidate_hash
from app.services.authoring_light import DEFAULTS
from app.services.tool_runtime.ordinary_file_authoring import FileRuntime, READ
from tests.unit import test_authoring_form_compile_pg as fixture


def install_cases(test_class, adapters, cases, groups):
    declared = {(key, variant) for key, adapter in adapters.items()
                for variant in getattr(adapter, 'WORKSPACE_CONTRACT_VARIANTS', (None,))}
    if declared != set(cases):
        raise AssertionError(f'workspace fixture pairs: expected {declared!r}, got {set(cases)!r}')

    def method(check, key, facts):
        def test(self):
            check(self, key, deepcopy(facts))
        return test

    for key, variant in sorted(declared, key=lambda pair: (pair[0], pair[1] or '')):
        for group, check in groups.items():
            setattr(test_class, f'test_{group}_{key}/{variant or "default"}', method(check, key, cases[key, variant][group]))


class FrozenWorkspacePG:
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection

    def setUp(self):
        fixture.FormCompilePGTests.setUp(self)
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

    def reference_file(self, conn):
        file_id = self.asset('reference.md', '合成参考原文。'.encode())
        doc_id = str(uuid4())
        conn.execute("""INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,owner_user_id,
            index_status,is_searchable,created_at,upload_status,parse_status)
            VALUES(%s,%s,'合成参考','guideline','library_upload',%s,'success',true,'test','success','success')""",
                     (doc_id, file_id, self.user))
        return file_id, doc_id

    def document_output(self, conn, opened, *, run_id, version_id, shape):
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
        else:
            payload = {'rows': [dict(cells={field['key']: cite['quote'] for field in shape['fields']},
                                     citations=[cite]) for cite in citations]}
        self.assertEqual(runtime.submit(payload)['needs_review'], 0)
        result = runtime.finish()
        result['trace']['knowledge_grounding'] = result['knowledge_grounding']
        return result

    def freeze(self, conn, key, *, text, report=None, shape=None, reference=False, purpose='studio_eval', run_identifier=None):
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
        version_columns = {'logic_notes': text, 'output_schema_json': '{}'}
        run_options = {}
        input_files = []
        primary_id = None
        trace = {}
        body = text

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
            checkpoint = dict(body=text, original_digest=refs.digest(text), display={}, declarations={},
                core_rules=[dict(key=name, core_answer=answer) for name, answer in DEFAULTS.items()],
                general_policy_binding={}, platform_policy_binding={}, metadata_hash=refs.digest(text))
            source_metadata['workspace_checkpoint'] = checkpoint
            candidate = dict(resources=[dict(file_id=source_file[0], role='reference')] if reference else [],
                skill_spec=dict(system_prompt=text, bundle_files=[dict(path=bridge.RULES_PATH, content=text)]))
            source['candidate_hash'] = form_candidate_hash(candidate)
            marker = dict(generation_key='frozen', checkpoint_id='frozen', checkpoint_hash=bridge.effective_checkpoint_hash(checkpoint))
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
            owner_user_id,updated_by,created_at,updated_at)
            VALUES(%s,'合成合同',%s,'general','general','published',%s,%s,'test','test')""",
            (skill_id, apply_owner._stable_skill_code(session_id), self.user, self.user))
        members = [refs.member(conn, source_file[1], binding_scope='full')] if reference else []
        basis_source = dict(source, skill_id=skill_id, version_id=version_id) if key == checking.KEY else source
        basis = dict(schema_version=refs.SCHEMA, hash=refs.scope_hash(members), members=members, source=basis_source, baseline={})
        meta = dict(form_source=source, general_authoring_draft_id=session_id, reference_basis=basis)
        conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,logic_notes,output_schema_json,
            authoring_meta_json,is_published,created_at)
            VALUES(%s,%s,'1',%s,%s,%s,0,'test')""",
            (version_id, skill_id, version_columns['logic_notes'], version_columns['output_schema_json'], json.dumps(meta)))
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
                               reference=source_file[0] if reference else None, primary=primary_id, options=run_options, trace=trace, report=report, shape=shape, request_key=request_key)
