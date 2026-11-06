"""BIN-PR4: formal publish/export/offline import in isolated PostgreSQL."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

from app.core.config import get_settings
from app.core.database import get_conn, dumps_json
from app.services import skill_service, skill_snapshot_service as snapshots
from app.services import content_release_service as releases
from app.services import content_deployment_service as deployments
from app.services import authoring_bundle_asset_service as assets
from app.services import skill_resources_service as resources
from app.services.content_release_contract import build_manifest, build_checksums, canonical_json_bytes, sha256_uri
from tests.support.binary_bundle_fixture import binary_bundle_fixture
from tests.unit import test_authoring_binary_inheritance_pg as inherit
from tests.unit import test_content_general_install as install


class PublishConsistencyPGTests(unittest.TestCase):
    setUpClass = classmethod(inherit.BinaryInheritancePGTests.setUpClass.__func__)
    tearDownClass = classmethod(inherit.BinaryInheritancePGTests.tearDownClass.__func__)
    connection = inherit.BinaryInheritancePGTests.connection
    baseline = inherit.BinaryInheritancePGTests.baseline
    edited = inherit.BinaryInheritancePGTests.edited
    apply = inherit.BinaryInheritancePGTests.apply

    def setUp(self):
        inherit.BinaryInheritancePGTests.setUp(self)
        self.files = binary_bundle_fixture()

    def result(self):
        from uuid import uuid4
        self.user = 'binary-' + uuid4().hex
        applied = self.apply(self.edited(self.baseline()))
        self.sid = applied['apply_result']['skill_id']; self.vid = applied['apply_result']['skill_version_id']
        with self.connection() as conn:
            self.row = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.vid,)).fetchone()
        self.root = Path(self.row['bundle_root_path'])
        return self.row

    def publish(self):
        with self.connection() as conn:
            return skill_service.publish_version(conn,self.sid,self.vid,'BIN-PR4 fixture',user_id=self.user,is_admin=True)

    def test_formal_publish_exact_snapshot_and_two_version_resources(self):
        self.result(); self.publish()
        manifest=snapshots.get_version_snapshot(self.sid,self.vid)
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.vid,)).fetchone()
            self.assertEqual(row['bundle_root_path'],manifest['bundle_root_path']);self.assertEqual(row['is_published'],1)
            self.assertEqual(row['snapshot_digest'],manifest['content_digest'])
            for vid in (self.base['version_id'],self.vid):
                view=resources.get_skill_resources(conn,self.sid,viewer_user_id=self.user,role='admin',version_id=vid)
                group=next(g for g in view['groups'] if g['kind']=='package_file')
                self.assertEqual(group['state'],'ready');self.assertEqual(view['version']['skill_version_id'],vid)
                by_path={i['path']:i for i in group['items']}
                self.assertEqual(by_path['images/d.png']['sha256'],hashlib.sha256(self.files['images/d.png']).hexdigest())
            with self.assertRaises(resources.SkillResourcesError):
                resources.get_skill_resources(conn,self.sid,viewer_user_id='other',role='member',version_id=self.vid)
        self.assertEqual((self.old_root/'images/d.png').read_bytes(),self.files['images/d.png'])

    def test_formal_publish_draft_tamper_rolls_back(self):
        for change in ('missing','extra','changed'):
            with self.subTest(change=change):
                self.result(); p=self.root/'images/d.png'
                if change=='missing': p.unlink()
                elif change=='extra': (self.root/'extra.txt').write_bytes(b'extra')
                else: p.write_bytes(b'changed')
                with self.assertRaises(ValueError): self.publish()
                with self.connection() as conn:
                    self.assertEqual(conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(self.vid,)).fetchone()['is_published'],0)
                self.assertIsNone(snapshots.get_version_snapshot(self.sid,self.vid))

    def test_failed_new_publish_preserves_old_published_pointer_and_snapshot(self):
        from app.services import general_authoring_session_service as sessions
        self.result();sid=self.sid;old_vid=self.vid
        with self.connection() as conn:
            skill_service.publish_version(conn,sid,old_vid,'old fixture',user_id=self.user,is_admin=True)
        old_snapshot=snapshots.get_version_snapshot(sid,old_vid)
        with self.connection() as conn:
            session=sessions.create_session(conn,payload=dict(object_type='skill',operation='revise',request_id='revise-published-fixture',base={'skill_id':sid,'version_id':old_vid}),user_id=self.user,is_admin=True,store=self.store)
        result=self.apply(self.edited(session))['apply_result'];new_vid=result['skill_version_id']
        with self.connection() as conn:
            row=conn.execute('SELECT bundle_root_path FROM skill_versions WHERE skill_version_id=%s',(new_vid,)).fetchone()
        (Path(row['bundle_root_path'])/'images/d.png').write_bytes(b'changed')
        with self.assertRaises(ValueError), self.connection() as conn:
            skill_service.publish_version(conn,sid,new_vid,'bad fixture',user_id=self.user,is_admin=True)
        with self.connection() as conn:
            published=conn.execute('SELECT skill_version_id FROM skill_versions WHERE skill_id=%s AND is_published=1',(sid,)).fetchall()
        self.assertEqual([v['skill_version_id'] for v in published],[old_vid])
        self.assertEqual((Path(old_snapshot['bundle_root_path'])/'images/d.png').read_bytes(),self.files['images/d.png'])

    def test_attachment_only_snapshot_exception_is_fatal_and_publish_rollback(self):
        self.result()
        with patch.object(snapshots,'create_version_snapshot',side_effect=OSError('fixture copy failure')):
            with self.assertRaisesRegex(ValueError,'bundle snapshot failed'):self.publish()
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(self.vid,)).fetchone()['is_published'],0)
        self.publish()

    def test_existing_damaged_snapshot_publish_fails_without_recreation(self):
        self.result()
        with self.connection() as conn: manifest=snapshots.create_version_snapshot(conn,self.sid,self.vid)
        p=Path(manifest['bundle_root_path'])/'images/d.png';p.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'bundle snapshot failed'):self.publish()
        self.assertEqual(p.read_bytes(),b'corrupt')
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(self.vid,)).fetchone()['is_published'],0)

    def test_formal_content_export_zip_paths_bytes_and_hashes(self):
        self.result();self.publish()
        with self.connection() as conn:
            released=releases.create_content_release(conn,source_environment_key='binpr4-source',target_environment_key='binpr4-target', target_git_commit_sha=deployments.current_build_git_commit(),target_schema_capabilities=['content_release_v1','content_release_general_skills_v1'], selections=[dict(family='general_skill',skill_id=self.sid,skill_version_id=self.vid)],created_by=self.user)
            rid=released.get('release_id',released.get('export_id'))
            checked=releases.preflight_content_release(conn,rid)
            self.assertEqual(checked['status'],'preflight_passed',checked)
            result=releases.export_content_release(conn,rid)
            export=conn.execute('SELECT * FROM skill_asset_exports WHERE export_id=%s',(rid,)).fetchone()
        path=Path(json.loads(export['result_json'])['archive_path'])
        with zipfile.ZipFile(path) as z:
            manifest=json.loads(z.read('manifest.json')); asset=manifest['assets'][0]
            payload=json.loads(z.read(asset['payload_prefix']+'/asset.json'))
            facts=json.loads(self.row['authoring_meta_json'])['bundle_assets']['result_files']
            for fact in facts:
                data=z.read(asset['payload_prefix']+'/bundle/'+fact['path'])
                self.assertEqual((len(data),hashlib.sha256(data).hexdigest()),(fact['size_bytes'],fact['sha256']))
            self.assertEqual({f['path'] for f in payload['bundle_files']},{f['path'] for f in facts})
        evidence=os.environ.get('BINPR4_EVIDENCE_DIR')
        if evidence:
            output=Path(evidence);output.mkdir(parents=True,exist_ok=True)
            (output/'fixture-chain.json').write_text(json.dumps(dict(skill_id=self.sid,version_id=self.vid,package_id=self.row['package_id'],release_id=rid,archive_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),files=facts),indent=2))
            # Keep a public exact immutable bundle for the separate real sandbox read.
            import shutil
            source=snapshots.get_version_snapshot(self.sid,self.vid)['bundle_root_path']
            shutil.copytree(source,output/'published-bundle',dirs_exist_ok=True)


class OfflineImportConsistencyPGTests(unittest.TestCase):
    setUpClass = classmethod(install.GeneralInstallPGTests.setUpClass.__func__)
    setUp = install.GeneralInstallPGTests.setUp
    release_fence = install.GeneralInstallPGTests.release_fence
    make_payload = install.GeneralInstallPGTests.make_payload
    archive = install.GeneralInstallPGTests.archive
    upload = install.GeneralInstallPGTests.upload
    preflight = install.GeneralInstallPGTests.preflight
    install = install.GeneralInstallPGTests.install

    def test_source_file_disconnected_target_rebuilds_facts_and_replay(self):
        self.payload=self.make_payload(deep=True)
        self.bundle=binary_bundle_fixture('tool_runtime_v1')
        from tests.support.binary_bundle_fixture import write_bundle
        root=self.root.resolve()/'source';write_bundle(root,self.bundle)
        meta=assets.rebuild_imported_bundle_assets(root,skill_id=self.source_skill,version_id='source-v')
        meta['result_files'][0]['source_file_id']='source-file-disconnected'
        meta['operations']=[dict(operation_id='source-operation',action='add',path=meta['result_files'][0]['path'],file_id='source-file-disconnected',actor='source-user',revision=1)]
        self.payload['version']['authoring_meta']['bundle_assets']=meta
        self.payload['version']['authoring_meta']['form_source']=dict(assembler_version='authoring-form-assembler/v1',processing='material',choices={},source_text='Public form content',table_checks=[],form_draft_id='source-form',confirmed=True,external_assets=[{'file_id':'source-file-disconnected'}])
        archive=self.archive()
        import shutil
        shutil.rmtree(root)  # Target must only use archive bytes.
        with patch('app.services.library_file_service.get_file_or_raise',side_effect=AssertionError('source file consulted')):
            dep=self.upload(archive);pre=self.preflight(dep);self.assertEqual(pre['status'],'preflight_passed',pre)
            result=self.install(dep);self.assertEqual(result['status'],'validation_required',result)
            refs=result['items'][0]['target_refs']
            deployments._check_general_target(self.conn,self.asset,refs)
            row=self.conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],)).fetchone()
            saved_meta=json.loads(row['authoring_meta_json'])
            self.assertEqual(saved_meta['form_source'],dict(assembler_version='authoring-form-assembler/v1',processing='material',choices={},source_text='Public form content',table_checks=[]))
            target_meta=saved_meta['bundle_assets']
            assets.verify_result_bundle(Path(row['bundle_root_path']),target_meta)
            self.assertEqual(target_meta['baseline']['skill_id'],refs['skill_id'])
            self.assertEqual(target_meta['baseline']['version_id'],refs['skill_version_id'])
            self.assertEqual(target_meta['operations'],[])
            self.assertNotIn('source-file-disconnected',json.dumps(target_meta))
            for p,b in self.bundle.items():self.assertEqual((Path(row['bundle_root_path'])/p).read_bytes(),b)
            again=deployments.create_content_deployment_from_archive(self.conn,incoming_path=archive,created_by='pr3-owner')
            self.assertEqual(again['items'][0]['target_refs']['skill_version_id'],refs['skill_version_id'])


class FormExportConsistencyPGTests(unittest.TestCase):
    from tests.unit.test_authoring_form_compile_pg import FormCompilePGTests as _fixture
    setUpClass = classmethod(_fixture.setUpClass.__func__)
    tearDownClass = classmethod(_fixture.tearDownClass.__func__)
    connection = _fixture.connection
    setUp = _fixture.setUp
    create = _fixture.create
    prepare = _fixture.prepare
    generate = _fixture.generate
    asset = _fixture.asset
    row = _fixture.row

    def test_real_form_export_target_install_hashes_replay_and_business_drift(self):
        from app.schemas.authoring_form import FormAsset
        files=binary_bundle_fixture()
        uploads=[('input.xlsx',files['assets/templates/a.xlsx'],'input_sample'),
                 ('output.docx',files['assets/templates/b.docx'],'output_sample'),
                 ('template.png',files['images/d.png'],'template'),
                 ('reference.pdf',files['references/c.pdf'],'reference')]
        draft=self.create(assets=[FormAsset(file_id=self.asset(name,data),role=role) for name,data,role in uploads])
        def offline_preflight(conn, version_id, version):
            # Match the existing preflight's persisted readiness side effect.
            conn.execute("UPDATE skill_versions SET runtime_status='ready',runtime_error_text=NULL WHERE skill_version_id=%s",(version_id,))
            return 'ready',None
        with patch.object(skill_service,'_run_deep_agent_preflight',side_effect=offline_preflight):
            result=self.generate(draft,self.prepare(draft))
            row=self.row(result)
            with self.connection() as conn:
                skill_service.publish_version(conn,result['skill_id'],result['version_id'],'public fixture',user_id=self.user,is_admin=True)
                export=releases.create_content_release(conn,source_environment_key='binpr4-form',target_environment_key='binpr4-form-target',target_git_commit_sha=deployments.current_build_git_commit(),target_schema_capabilities=['content_release_v1','content_release_general_skills_v1'],selections=[dict(family='general_skill',skill_id=result['skill_id'],skill_version_id=result['version_id'])],created_by=self.user)
                checked=releases.preflight_content_release(conn,export['release_id'])
                self.assertEqual(checked['status'],'preflight_passed',checked)
                done=releases.export_content_release(conn,export['release_id'])
                self.assertEqual(done['status'],'exported')
                archive=releases.content_release_download_path(conn,export['release_id'])
        meta=json.loads(row['authoring_meta_json'])
        self.assertIn('form_source',meta)
        self.assertEqual(len([f for f in meta['bundle_assets']['result_files'] if f.get('source_file_id')]),4)

        source_ids=[f['source_file_id'] for f in meta['bundle_assets']['result_files'] if f.get('source_file_id')]
        from tests.unit.test_patient_record_api import PatientRecordApiTests
        target_fixture=type('FormTargetFixture',(PatientRecordApiTests,),{})
        self.addCleanup(target_fixture.doClassCleanups)
        target_fixture.setUpClass()
        target_settings=replace(get_settings(),content_environment_key='binpr4-form-target',feature_general_engine=True,deep_agent_tool_runtime_enabled=True)
        with target_fixture.connection(target_fixture) as target, patch.object(deployments,'get_settings',return_value=target_settings), patch.object(skill_service,'get_settings',return_value=target_settings), patch('app.services.runtime_capability_catalog_service.get_settings',return_value=target_settings), patch('app.services.library_file_service.get_file_or_raise',side_effect=AssertionError('source file consulted')):
            target.execute("""INSERT INTO users(user_id,username,password_hash,display_name,role,is_active,created_at,updated_at)
                VALUES('pr3-owner','pr3-owner','fixture','Fixture','admin',TRUE,'2026-10-09','2026-10-09')""");target.commit()
            self.assertEqual(target.execute('SELECT count(*) AS n FROM files WHERE file_id=ANY(%s)',(source_ids,)).fetchone()['n'],0)
            deployment=deployments.create_content_deployment_from_archive(target,incoming_path=archive,created_by='pr3-owner');target.commit()
            try:
                with patch('app.services.knowledge_ocr_policy_service.cutover_allowed',return_value=True):
                    pre=deployments.preflight_content_deployment(target,deployment['deployment_id'])
                target.commit();self.assertEqual(pre['status'],'preflight_passed',pre)
                with patch.object(skill_service,'_run_deep_agent_preflight',return_value=('ready',None)):
                    imported=deployments.install_content_deployment(target,deployment['deployment_id'],maintenance_confirmed=True)
                self.assertEqual(imported['status'],'validation_required',imported)
                refs=next(i['target_refs'] for i in imported['items'] if i['family']=='general_skill')
                saved=target.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],)).fetchone()
                saved_meta=json.loads(saved['authoring_meta_json'])
                for fid in source_ids:self.assertNotIn(fid,json.dumps(saved_meta))
                assets.verify_result_bundle(Path(saved['bundle_root_path']),saved_meta['bundle_assets'])
                self.assertEqual(saved_meta['bundle_assets']['result_digest'],meta['bundle_assets']['result_digest'])
                self.assertEqual(saved_meta['bundle_assets']['baseline']['version_id'],refs['skill_version_id'])
                from app.services.general_skill_release_codec import general_skill_content_hash
                self.assertEqual(general_skill_content_hash(deployments._general_target_payload(target,refs)),refs['content_projection_hash'])
                with zipfile.ZipFile(archive) as z:
                    manifest=json.loads(z.read('manifest.json'))
                    source_asset=next(a for a in manifest['assets'] if a['family']=='general_skill')
                    payload=json.loads(z.read(source_asset['payload_prefix']+'/asset.json'))
                    self.assertEqual(payload['content_hash'],refs['content_projection_hash'])
                    for fact in payload['bundle_files']:
                        original=z.read(source_asset['payload_prefix']+'/bundle/'+fact['path'])
                        actual=(Path(saved['bundle_root_path'])/fact['path']).read_bytes()
                        self.assertEqual(actual,original)
                        self.assertEqual('sha256:'+hashlib.sha256(actual).hexdigest(),fact['sha256'])
                target.commit()
                again=deployments.create_content_deployment_from_archive(target,incoming_path=archive,created_by='pr3-owner')
                self.assertEqual(again['deployment_id'],deployment['deployment_id'])
                replay=again  # Completed install resumes through the existing upload receipt.
                self.assertEqual(replay['status'],'validation_required',replay)
                self.assertEqual(next(i['target_refs']['skill_version_id'] for i in replay['items'] if i['family']=='general_skill'),refs['skill_version_id'])
                self.assertEqual(target.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(refs['skill_id'],)).fetchone()['n'],1)
                # All fields beyond the three implicit defaults remain protected.
                for column,value in [('logic_notes',saved['logic_notes']+' tampered'),
                                     ('skill_config_json',json.dumps({**json.loads(saved['skill_config_json']),'table_review_contract':'tampered'})),
                                     ('authoring_meta_json',json.dumps({**saved_meta,'evidence_required':not saved_meta.get('evidence_required',False)}))]:
                    with self.subTest(column=column):
                        target.execute('UPDATE skill_versions SET '+column+'=%s WHERE skill_version_id=%s',(value,refs['skill_version_id']))
                        with self.assertRaisesRegex(deployments.ContentReleaseError,'general_skill_target_content_drift'):
                            deployments._check_general_target(target,source_asset,refs)
                        target.execute('UPDATE skill_versions SET '+column+'=%s WHERE skill_version_id=%s',(saved[column],refs['skill_version_id']))
            finally:
                target.rollback();target.execute("DELETE FROM system_settings WHERE setting_key='content_release_write_fence'");target.commit()

    def test_real_table_form_requires_published_batch_before_export(self):
        from functools import partial
        self.create = partial(self.create, 'table')
        # A batch shell that is not exactly the platform's own stays unpublished on first publish.
        # Export must still wait for that exact batch's normal publish gate.
        with patch('app.services.general_workflow_v2_service._first_table_shell_source', return_value=None), \
                self.assertRaisesRegex(deployments.ContentReleaseError,'skill_version_not_published'):
            self.test_real_form_export_target_install_hashes_replay_and_business_drift()
