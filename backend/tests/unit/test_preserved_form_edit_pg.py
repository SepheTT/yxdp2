"""Imported (non-form) versions edited through the form keep their exact runtime configuration."""
from tests.support import test_env  # noqa: F401

import json
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_service as forms
from app.services import capability_library_service as library
from app.services.authoring_form_assembler import behavior_meta, split_prose
from app.services.local_skill_package_service import (
    LocalPackageUpload, import_local_skill_package, materialize_local_skill_package,
)
from tests.unit import test_authoring_form_compile_pg as fixture

PACKAGES = Path(__file__).resolve().parents[1] / 'fixtures' / 'imported_skill_packages'
# Everything a run reads besides the prose, files and bindings.
# Only prose, files, provenance and per-version status may differ; every other
# column (all a run, launch or publish reads) must be the original's own bytes.
CHANGED = {'skill_version_id', 'version_label', 'logic_notes', 'authoring_meta_json', 'is_published',
           'default_agent_auto_select_enabled', 'release_note', 'package_id', 'bundle_root_path', 'skill_md_path',
           'skill_md_file_id', 'runtime_status', 'runtime_error_text', 'bundle_status', 'snapshot_digest',
           'snapshot_path', 'last_dryrun_run_id', 'dryrun_approved_at', 'created_at'}


def kept(row):
    return {k: v for k, v in row.items() if k not in CHANGED}
EDITED = '\n\n补充：结果最后加一行“以上为自动整理，请人工核对”。\n'


def bundle_files(row):
    root = Path(row['bundle_root_path'])
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}


class PreservedFormEditPGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    setUp = fixture.FormCompilePGTests.setUp
    prepare = fixture.FormCompilePGTests.prepare
    generate = fixture.FormCompilePGTests.generate
    row = fixture.FormCompilePGTests.row
    asset = fixture.FormCompilePGTests.asset

    def test_failed_first_generation_can_prepare_and_generate_again_on_same_draft(self):
        from app.services import general_authoring_session_service as sessions
        from app.services import authoring_form_compile_service as compile
        original = self.import_package('plain_md')
        before = self.row(original)
        draft = self.reopen(original)
        prepared = self.prepare(draft)
        with patch.object(sessions, 'create_session', side_effect=sessions.AuthoringError('route_unavailable')):
            with self.assertRaises(sessions.AuthoringError):
                self.generate(draft, prepared)
        # Real users edit the failed draft and retry: the previous revision has no version.
        saved = self.save(draft, body=draft['form']['body'] + EDITED)
        again = self.prepare(saved)
        self.assertFalse(again['issues'], again['issues'])
        with self.connection() as conn:
            generation = compile._generation(forms._owned(conn, saved['form_draft_id'], self.user), saved['revision'])
        self.assertEqual(generation['base'], original)
        self.assertFalse(generation.get('rebind_basis', False))
        result = self.generate(saved, again)
        self.assertEqual(result['skill_id'], original['skill_id'])
        self.assertNotEqual(result['version_id'], original['version_id'])
        self.assertEqual(kept(self.row(result)), kept(before))
        self.assertEqual(self.row(original), before)

    def import_package(self, name, replace=None):
        root = PACKAGES / name
        contents = {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}
        contents.update(replace or {})
        files = [LocalPackageUpload(filename=Path(path).name, relative_path=path, content=data) for path, data in contents.items()]
        with self.connection() as conn:
            package = import_local_skill_package(conn, owner_user_id=self.user, files=files)
            result = materialize_local_skill_package(conn, package_id=package['package_id'], owner_user_id=self.user, is_admin=True)
            conn.commit()
        return {'skill_id': str(result['skill_id']), 'version_id': str(result['version_id'])}

    def reopen(self, version, request_id=None, user_id=None):
        with self.connection() as conn:
            return forms.reopen_version_form(conn, skill_id=version['skill_id'], version_id=version['version_id'],
                                             create_request_id=request_id or str(uuid4()),
                                             user_id=user_id or self.user, is_admin=True)

    def save(self, draft, **changes):
        form = AuthoringFormInput(**{**draft['form'], **changes})
        with self.connection() as conn:
            return forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                                     form=form, user_id=self.user)

    def editor(self, version):
        with self.connection() as conn:
            return library.get_capability_editor(conn, skill_id=version['skill_id'], version_id=version['version_id'],
                                                 subject={'user_id': self.user, 'role': 'member'})

    def skill_row(self, version):
        with self.connection() as conn:
            return conn.execute('SELECT * FROM skills WHERE skill_id=%s', (version['skill_id'],)).fetchone()

    def assert_same_behaviour(self, original, result):
        """The four authoring-marker decisions follow the original version, not the new form provenance."""
        from app.services.general_task_service import _build_system_prompt, _validate_general_authoring_result_contract
        from app.services.launch_contract_service import infer_launch_contract
        from app.services.skill_run_service import _requires_authoring_result_contract
        old, new = self.row(original), self.row(result)
        twin = {**old, 'logic_notes': new['logic_notes'] + '  \n'}
        padded = {**new, 'logic_notes': new['logic_notes'] + '  \n'}
        # 1. output post-processing; 2. prompt whitespace
        self.assertEqual(_requires_authoring_result_contract(new), _requires_authoring_result_contract(old))
        for output in ('', '结果'):
            outcomes = []
            for version in (old, new):
                try:
                    _validate_general_authoring_result_contract(version, {'output': output})
                    outcomes.append('ok')
                except ValueError as exc:
                    outcomes.append(str(exc))
            self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(_build_system_prompt(padded), _build_system_prompt(twin))
        # 4. text input file upload
        skill = self.skill_row(result)
        self.assertEqual({k: v for k, v in infer_launch_contract(skill=skill, version=new).items()},
                         {k: v for k, v in infer_launch_contract(skill=skill, version=old).items()})
        # 3. Legacy tracks retain warning semantics. The new reference contract
        # blocks a failed preflight and can publish after a successful retry.
        from app.services import skill_service
        from app.services.skill_reference_scope_service import candidate
        if candidate(new) is not None:
            with patch.object(skill_service,'_run_deep_agent_preflight',return_value=('failed','offline')):
                with self.assertRaisesRegex(ValueError,'preflight failed'),self.connection() as conn:
                    skill_service.publish_version(conn,result['skill_id'],result['version_id'],None,user_id=self.user,is_admin=True)
            self.assertFalse(self.row(result)['is_published'])
            with self.connection() as conn,patch.object(skill_service,'_run_deep_agent_preflight',return_value=('ready',None)):
                skill_service.publish_version(conn,result['skill_id'],result['version_id'],None,user_id=self.user,is_admin=True)
            self.assertTrue(self.row(result)['is_published'])
            return
        with self.connection() as conn, patch.object(skill_service, '_run_deep_agent_preflight', return_value=('failed', 'offline')):
            warnings = skill_service.publish_version(conn, result['skill_id'], result['version_id'], None,
                                                     user_id=self.user, is_admin=True)
            conn.commit()
        if old['runtime_mode'] == 'deep_agent':
            self.assertTrue(any('preflight' in w for w in warnings), warnings)
        self.assertEqual(self.row(result)['is_published'], 1)

    def edit_once(self, name, replace=None):
        original = self.import_package(name, replace)
        before = self.row(original)
        before_files = bundle_files(before)
        # The library no longer offers editing an imported body (retirement batch 3); the kept
        # fork machinery below is reached only with the old-way freeze lifted.
        self.assertEqual(self.editor(original), {
            'editor_kind': 'none', 'editor_url': None, 'blocked_reason': 'imported_read_only',
            'trial_import_version_id': original['version_id'],
        })
        draft = self.reopen(original)
        head, body = split_prose(before['logic_notes'])
        self.assertTrue(head.startswith('---'))
        self.assertEqual(draft['form']['body'], body)
        self.assertEqual(draft['preserved_runtime']['runtime_mode'], before['runtime_mode'])
        self.assertEqual(self.reopen(original)['form_draft_id'], draft['form_draft_id'])  # resumed, not copied
        saved = self.save(draft, body=body + EDITED)
        prepared = self.prepare(saved)
        self.assertFalse(prepared['issues'], prepared['issues'])
        self.assertEqual(prepared['preview']['skill_md'], head + body + EDITED)
        result = self.generate(saved, prepared)
        self.assertEqual(result['skill_id'], original['skill_id'])
        self.assertNotEqual(result['version_id'], original['version_id'])
        after = self.row(result)
        self.assertEqual(kept(after), kept(before))
        self.assertEqual(after['logic_notes'], head + body + EDITED)
        self.assertEqual(split_prose(after['logic_notes'])[0], head)
        files = bundle_files(after)
        self.assertEqual(files.pop('SKILL.md'), (head + body + EDITED).encode())
        self.assertEqual(Path(after['skill_md_path']).read_bytes(), (head + body + EDITED).encode())
        before_files.pop('SKILL.md')
        self.assertEqual(files, before_files)
        self.assertEqual(self.row(original), before)  # the original version is never touched
        meta = json.loads(after['authoring_meta_json'])
        self.assertEqual(meta['form_source']['preserved_runtime']['version_id'], original['version_id'])
        # The new version reopens through the ordinary form path, still as one prose text.
        self.assertEqual(self.editor(result)['blocked_reason'], 'legacy_authoring_read_only')
        again = self.reopen(result)
        self.assertEqual(again['form_draft_id'], draft['form_draft_id'])
        self.assertIn('preserved_runtime', again)
        return original, result

    def test_plain_markdown_default_runtime_is_kept(self):
        original, result = self.edit_once('plain_md')
        self.assertEqual(self.row(result)['runtime_mode'], 'default')
        self.assert_same_behaviour(original, result)

    def test_references_package_keeps_bundle_and_runtime(self):
        original, result = self.edit_once('with_references')
        self.assertEqual(self.row(result)['runtime_mode'], 'deep_agent')
        self.assertIn('references/通知格式.md', bundle_files(self.row(result)))
        self.assert_same_behaviour(original, result)

    def test_scripts_package_keeps_declared_tools_schemas_and_script_policy(self):
        original, result = self.edit_once('with_scripts')
        row = self.row(result)
        self.assertEqual(json.loads(row['tool_runtime_tools_json'])['enabled_tools'], ['search_skill_kb'])
        self.assertEqual(json.loads(row['input_schema_json'])['fields'][0]['key'], 'text')
        self.assertTrue(json.loads(row['agent_policy_json'])['allow_code_execution'])
        self.assertEqual(bundle_files(row)['skill.pkg.json'], (PACKAGES / 'with_scripts' / 'skill.pkg.json').read_bytes())
        self.assert_same_behaviour(original, result)

    def test_second_edit_and_admin_fork_stay_on_the_kept_runtime(self):
        original, first = self.edit_once('with_scripts')
        draft = self.reopen(first)
        saved = self.save(draft, body=draft['form']['body'] + '第二次修改\n')
        second = self.generate(saved, self.prepare(saved))
        self.assertNotIn(second['version_id'], (original['version_id'], first['version_id']))
        self.assertEqual(kept(self.row(second)), kept(self.row(original)))
        self.assertTrue(self.row(second)['logic_notes'].endswith('第二次修改\n'))
        with self.connection() as conn:
            conn.execute('''INSERT INTO users SELECT (jsonb_populate_record(NULL::users, to_jsonb(u)
                || jsonb_build_object('user_id','other-admin'::text,'username','other-admin'::text,'email',NULL,'role','admin'))).*
                FROM users u WHERE user_id=%s ON CONFLICT DO NOTHING''', (self.user,))
            conn.commit()
        fork = self.reopen(second, user_id='other-admin')
        self.assertNotEqual(fork['form_draft_id'], draft['form_draft_id'])
        self.assertEqual(fork['preserved_runtime']['runtime_mode'], 'deep_agent')

    def test_partial_package_policy_imports_and_edits_with_manifest_unchanged(self):
        manifest = json.loads((PACKAGES / 'with_scripts' / 'skill.pkg.json').read_text())
        manifest['agent_policy'] = {'max_steps': 20}
        raw = json.dumps(manifest, ensure_ascii=False).encode()
        original, result = self.edit_once('with_scripts', {'skill.pkg.json': raw})
        self.assertEqual(json.loads(self.row(original)['agent_policy_json'])['max_steps'], 20)
        self.assertEqual(bundle_files(self.row(result))['skill.pkg.json'], raw)
        # A declared value the importer would not have stored still conflicts.
        from app.services.authoring_bundle_asset_service import BundleAssetError, _controls
        files = {**bundle_files(self.row(original)), 'skill.pkg.json': json.dumps({**manifest, 'agent_policy': {'max_steps': 21}}).encode()}
        with self.assertRaisesRegex(BundleAssetError, 'asset_manifest_conflict'):
            from app.services.general_authoring_session_service import version_declarations
            _controls(files, version_declarations(self.row(original)))

    def test_first_edit_deletes_and_replaces_inherited_files_without_touching_original(self):
        from app.schemas.authoring_form import FormAsset
        original = self.import_package('with_scripts')
        before = self.row(original)
        before_files = bundle_files(before)
        draft = self.reopen(original)
        inherited = {f['path']: f for f in draft['preserved_runtime']['files']}
        self.assertEqual(set(inherited), {'scripts/count_text.py'})
        target = inherited['scripts/count_text.py']
        new_script = self.asset('count_text.py', b'print("new")\n')
        replaced = self.save(draft, assets=[FormAsset(file_id=new_script, role='script')], asset_operations=[dict(
            operation_id='replace-1', action='replace', file_id=new_script, target_ref=target['asset_ref'],
            before_sha256=target['sha256'], confirmed=True)])
        result = self.generate(replaced, self.prepare(replaced))
        self.assertEqual(bundle_files(self.row(result))['scripts/count_text.py'], b'print("new")\n')
        other = self.reopen(self.import_package('with_references'))
        ref = other['preserved_runtime']['files'][0]
        deleted = self.save(other, asset_operations=[dict(operation_id='delete-1', action='delete', target_ref=ref['asset_ref'],
                                                         before_sha256=ref['sha256'], confirmed=True)])
        gone = self.generate(deleted, self.prepare(deleted))
        self.assertNotIn(ref['path'], bundle_files(self.row(gone)))
        self.assertEqual(self.row(original), before)
        self.assertEqual(bundle_files(before), before_files)

    def test_content_release_projection_keeps_the_original_run_behaviour(self):
        from app.services.general_skill_release_codec import project_form_source
        from app.services.skill_run_service import _requires_authoring_result_contract
        original, result = self.edit_once('plain_md')
        meta = json.loads(self.row(result)['authoring_meta_json'])
        exported = {**meta, 'form_source': project_form_source(meta['form_source'])}  # export payload
        installed = {**exported, 'form_source': project_form_source(exported['form_source'])}  # target install
        self.assertEqual(installed['form_source']['preserved_runtime'], {'schema_version': None})
        self.assertEqual(behavior_meta(installed), behavior_meta(meta))
        target = {**self.row(result), 'authoring_meta_json': json.dumps(installed)}
        self.assertEqual(_requires_authoring_result_contract(target), _requires_authoring_result_contract(self.row(original)))

    def test_default_runtime_refuses_attachments_instead_of_upgrading(self):
        from app.schemas.authoring_form import FormAsset
        draft = self.reopen(self.import_package('plain_md'))
        empty = self.prepare(self.save(draft, body=' '))
        self.assertEqual([i['code'] for i in empty['issues']], ['form_preserved_body_required'])
        with_file = self.save(self.reopen(self.import_package('plain_md')),
                              assets=[FormAsset(file_id=self.asset('附录.md', '附录'.encode()), role='reference')])
        prepared = self.prepare(with_file)
        self.assertEqual([i['code'] for i in prepared['issues']], ['form_preserved_assets_unsupported'])
        self.assertIsNone(prepared['candidate'])

    def test_deep_runtime_adds_an_attachment_and_inherits_the_rest(self):
        from app.schemas.authoring_form import FormAsset
        original = self.import_package('with_references')
        draft = self.reopen(original)
        saved = self.save(draft, assets=[FormAsset(file_id=self.asset('示例.md', '示例'.encode()), role='reference')])
        result = self.generate(saved, self.prepare(saved))
        files = bundle_files(self.row(result))
        self.assertEqual(files['references/示例.md'], '示例'.encode())
        self.assertEqual(files['references/通知格式.md'], (PACKAGES / 'with_references' / 'references' / '通知格式.md').read_bytes())
        self.assertEqual(kept(self.row(result)), kept(self.row(original)))

    def test_confirmed_shape_migrates_a_kept_runtime_and_changes_nothing_else(self):
        from app.services import authoring_assist_service as assist
        shape = {'version': 1, 'kind': 'row', 'show': 'all', 'sections': [],
                 'conclusion': {'label': '结论', 'options': ['未见问题', '有问题']},
                 'fields': [{'key': 'f1', 'type': 'cited_text', 'label': '存在问题', 'multi': False,
                             'options': [], 'allow_empty': True}]}
        original = self.import_package('with_references')
        draft = self.reopen(original)
        with self.connection() as conn:
            saved = assist.confirm_form_shape(conn, form_draft_id=draft['form_draft_id'],
                                              expected_revision=draft['revision'], shape=shape, user_id=self.user)
            conn.commit()
        result = self.generate(saved, self.prepare(saved))
        before, after = self.row(original), self.row(result)
        schema = json.loads(after['output_schema_json'])
        self.assertEqual(schema['author_shape']['conclusion']['options'], ['未见问题', '有问题'])
        self.assertEqual({k: v for k, v in schema.items() if k != 'author_shape'},
                         {k: v for k, v in json.loads(before['output_schema_json']).items() if k != 'author_shape'})
        self.assertEqual({k: v for k, v in kept(after).items() if k != 'output_schema_json'},
                         {k: v for k, v in kept(before).items() if k != 'output_schema_json'})
        self.assertEqual(split_prose(after['logic_notes']), split_prose(before['logic_notes']))

    def test_published_medication_review_shape_edit_keeps_original_runtime_bytes(self):
        from copy import deepcopy
        from app.services import authoring_assist_service as assist
        from app.services import authoring_form_compile_service as compile
        from app.services import general_authoring_session_service as sessions
        from app.services.authoring_form_assembler import form_candidate_hash
        from app.services.material_blocks.templates import INPUT, TEMPLATES

        shape = {'kind': 'row', 'conclusion': {'label': '结论', 'options': ['未见问题', '有问题']},
                 'fields': [{'key': 'f1', 'type': 'cited_text', 'label': '存在问题'}]}
        for has_lookup in (False, True):
            with self.subTest(medication_kb_lookup=has_lookup):
                template = TEMPLATES[0]
                plan = template.default_plan()
                plan['blocks'] = [b for b in plan['blocks'] if b['block'] != 'knowledge.topic_search']
                if not has_lookup:
                    plan.pop('medication_kb_lookup', None)
                manifest = dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
                    evidence_required=True, input_schema=deepcopy(INPUT),
                    template=template.reference(), material_plan=plan)
                original = self.import_package('with_references', {
                    'skill.pkg.json': json.dumps(manifest, ensure_ascii=False).encode()})
                # Published legacy fixture; bypass only publication setup, never the form/apply path.
                with self.connection() as conn:
                    conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s',
                                 (original['version_id'],))
                    conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (original['skill_id'],))
                before = self.row(original)
                before_files = bundle_files(before)
                config = json.loads(before['skill_config_json'])
                self.assertEqual(config['material_plan'], plan)
                draft = self.reopen(original)
                with self.connection() as conn:
                    saved = assist.confirm_form_shape(conn, form_draft_id=draft['form_draft_id'],
                        expected_revision=draft['revision'], shape=shape, user_id=self.user)
                prepared = self.prepare(saved)
                self.assertFalse(prepared['issues'], prepared['issues'])
                result = self.generate(saved, prepared)
                after = self.row(result)
                self.assertEqual(result['skill_id'], original['skill_id'])
                self.assertNotEqual(result['version_id'], original['version_id'])
                self.assertFalse(after['is_published'])
                self.assertEqual({k: v for k, v in kept(after).items() if k != 'output_schema_json'},
                                 {k: v for k, v in kept(before).items() if k != 'output_schema_json'})
                self.assertEqual(json.loads(after['output_schema_json']),
                                 {**json.loads(before['output_schema_json']),
                                  'author_shape': saved['form']['author_shape']})
                self.assertEqual(after['skill_config_json'], before['skill_config_json'])
                self.assertEqual(after['logic_notes'], before['logic_notes'])
                self.assertEqual(self.row(original), before)
                files = bundle_files(after)
                self.assertEqual(files['SKILL.md'], before_files['SKILL.md'])
                self.assertEqual(files['references/通知格式.md'], before_files['references/通知格式.md'])
                self.assertEqual(files['skill.pkg.json'], before_files['skill.pkg.json'])
                self.assertEqual(set(files), set(before_files))
                self.assertEqual(bundle_files(before), before_files)

                # The prepared review candidate and the accepted snapshot share one canonical hash.
                canonical = deepcopy(prepared['candidate'])
                self.assertEqual(sessions.validate_skill_candidate(canonical, inherited_bundle=True), [])
                self.assertEqual(canonical, prepared['candidate'])
                with self.connection() as conn:
                    generation = compile._generation(forms._owned(conn, saved['form_draft_id'], self.user), saved['revision'])
                session = self.store.get_session(user_id=self.user, session_id=generation['session_id'])
                self.assertEqual(form_candidate_hash(generation['candidate']), session['form_source']['candidate_hash'])
                self.assertEqual(form_candidate_hash(session['current_valid_snapshot']), session['form_source']['candidate_hash'])
                self.assertEqual(self.generate(saved, prepared), result)

    def test_other_published_runtime_keeps_its_reference_change_protection(self):
        original = self.import_package('with_references')
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s',(original['version_id'],))
            conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s",(original['skill_id'],))
        draft = self.reopen(original)
        self.assertEqual(draft['form']['basis_file_ids'], [])
        fid=self.asset('依据.md','正式依据'.encode())
        with self.connection() as conn:
            conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,owner_user_id,
                index_status,is_searchable,created_at,upload_status,parse_status) VALUES(%s,%s,'正式依据','guideline','library_upload',%s,
                'success',true,'test','success','success')''',(str(uuid4()),fid,self.user))
        saved=self.save(draft,basis_file_ids=[fid]);prepared=self.prepare(saved)
        with self.assertRaisesRegex(ValueError,'reference_change_runtime_unsupported'):
            self.generate(saved,prepared)
        with self.connection() as conn:
            self.assertEqual(forms.bound_basis_file_ids(conn,original['skill_id']),[])

    def test_managed_and_workflow_versions_keep_their_editors(self):
        original = self.import_package('plain_md')
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s",
                         ('{"content_release":{"schema_version":"content_release_general_install/v1"}}', original['version_id']))
            conn.commit()
        self.assertEqual(self.editor(original)['blocked_reason'], 'content_release_managed')
        with self.assertRaisesRegex(forms.AuthoringFormError, 'content_release_managed'):
            self.reopen(original)
        other = self.import_package('with_references')
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_mode='workflow' WHERE skill_version_id=%s", (other['version_id'],))
            conn.commit()
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_version_source_unavailable'):
            self.reopen(other)

    def test_behavior_meta_only_rewrites_preserved_form_versions(self):
        plain = {'schema_version': 'general_authoring_apply_v1', 'form_source': {'form_draft_id': 'f', 'processing': 'material'}}
        self.assertIs(behavior_meta(plain), plain)
        self.assertEqual(behavior_meta({'schema_version': 'general_authoring_apply_v1', 'evidence_required': True,
                                        'form_source': {'form_draft_id': 'f', 'preserved_runtime': {'schema_version': None}}}),
                         {'evidence_required': True})
        kept = {'schema_version': 'general_authoring_apply_v1', 'form_source': {'preserved_runtime': {'schema_version': 'general_authoring_apply_v1'}}}
        self.assertEqual(behavior_meta(kept), {'schema_version': 'general_authoring_apply_v1'})


if __name__ == '__main__':
    unittest.main()
