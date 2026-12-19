"""Public synthetic release fixtures; isolated PostgreSQL, no runtime/model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch, MagicMock

from app.core.config import get_settings
from app.core.database import get_conn, fetch_one, fetch_all, dumps_json
from app.services import content_deployment_service as service
# Load the real identity owner before other tests temporarily mock database
# imports; this PG fixture must never retain an import-time mock from F5.
from app.services import authoring_reference_scope as reference_scope_owner
from app.services.content_release_service import _general_configuration, _write_deterministic_zip
from app.services.content_release_contract import ContentReleaseError, build_manifest, build_checksums, canonical_json_bytes, sha256_uri
from app.services.general_skill_release_codec import general_skill_content_hash, GENERAL_SKILL_CAPABILITY
from app.services.skill_service import create_skill, create_skill_version
from app.services.local_skill_package_service import import_local_skill_package, LocalPackageUpload
from app.services.skill_package_service import get_skill_package
from tests.unit.test_general_skill_release_codec import bridge_form_source, fixture


class GeneralInstallUnitTests(unittest.TestCase):
    def test_record_child_track_retains_its_existing_binding_authority(self):
        from app.services.skill_reference_scope_service import supports_trial, uses_child_reference_scope
        version=dict(runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',
            skill_config={'record_reading_contract':'bound_document_items_per_object_v1'})
        self.assertTrue(uses_child_reference_scope(version))
        self.assertFalse(supports_trial(version))
        self.assertTrue(supports_trial({**version,'skill_config':{}}))

    def candidate(self, rows, **metadata):
        with patch.object(service, 'fetch_all', return_value=rows):
            return service._general_document_candidate(None, dict(source_sha256=sha256_uri(b'x'), doc_title='title', doc_type='other', **metadata), 'admin')

    def test_personal_original_never_grants_system_access(self):
        for owner in ('admin', 'other'):
            self.assertIsNone(self.candidate([dict(file_lifecycle='active', file_scope='user', file_owner=owner)]))

    def test_archived_original_not_reused(self):
        self.assertIsNone(self.candidate([dict(file_lifecycle='archived', file_scope='system')]))

    def test_unreadable_system_original_blocks(self):
        with self.assertRaisesRegex(ContentReleaseError, 'file_unreadable'):
            self.candidate([dict(file_lifecycle='active', file_scope='system', stored_path='/does-not-exist')])

    def test_semantics_and_failed_state_and_ambiguity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'file'; path.write_bytes(b'x')
            row = dict(file_lifecycle='active', file_scope='system', stored_path=str(path), doc_id='doc',
                visibility_scope='system', kb_tier='system', doc_title='title', doc_type='other')
            self.assertIsNone(self.candidate([{**row, 'doc_title':'other-title'}]))
            self.assertIsNone(self.candidate([{**row, 'visibility_scope':'user'}]))
            with self.assertRaisesRegex(ContentReleaseError, 'reuse_ambiguous'):
                self.candidate([row, {**row, 'doc_id':'second'}])
            with self.assertRaisesRegex(ContentReleaseError, 'index_failed'):
                self.candidate([{**row, 'index_status':'failed'}])

    def test_full_capability_available_after_pr4(self):
        self.assertIn(GENERAL_SKILL_CAPABILITY, service.CONTENT_RELEASE_SCHEMA_CAPABILITIES)

    def test_source_identity_includes_environment_not_version(self):
        asset = dict(source_identity=dict(skill_id='s', skill_version_id='v'))
        self.assertNotEqual(service._general_source_identity(dict(source_environment_key='a'), asset),
                            service._general_source_identity(dict(source_environment_key='b'), asset))

    def test_target_refs_hash_mismatch(self):
        with self.assertRaisesRegex(ContentReleaseError, 'hash_mismatch'):
            service._check_general_target(None, dict(content_hash='a'), dict(content_projection_hash='b'))

    def test_install_stages_binding_semantics_without_changing_live_binding(self):
        conn = MagicMock()
        refs = dict(skill_id='s', skill_version_id='v', document_map={'kb:a':'d'}, source_payload=dict(bindings=[dict(asset_key='kb:a',role='reference',scope='specific_skill',enabled=False,priority=2)]))
        from app.services import skill_reference_scope_service as scopes
        m = dict(doc_id='d',file_id='f',identity='hash',binding_role='reference',binding_scope='specific_skill',enabled=False,priority=2)
        with patch.object(service, '_renew_content_install_lease_or_raise'), patch.object(service,'fetch_one',return_value={}), \
             patch.object(scopes,'member',return_value=m), patch.object(scopes,'baseline',return_value=dict(version_id=None,members=[],hash=scopes.scope_hash([]))), \
             patch.object(service,'_check_general_target'), patch('app.services.kb_service.bind_existing_doc') as bind:
            service._rebuild_general_skill_kb_bindings(conn,deployment_id='i',generation=1,owner_token='o',item_refs=[(dict(family='general_skill',asset_key='skill:s'),refs)])
        bind.assert_not_called()
        self.assertFalse(any('UPDATE skill_kb_bindings' in call.args[0] for call in conn.execute.call_args_list))

    def test_missing_source_identity_fails_closed(self):
        for source in ({}, {'skill_id':'s'}, {'skill_id':'','skill_version_id':'v'}):
            with self.assertRaisesRegex(ContentReleaseError,'source_identity_required'):
                service._general_source_identity({'source_environment_key':'source'}, {'source_identity':source})
            with self.assertRaisesRegex(ContentReleaseError,'source_identity_required'):
                service._check_general_upgrade(None, {'source_environment_key':'source'}, {'source_identity':source}, fixture(), None)


class PackageConfigurationConflictTests(unittest.TestCase):
    """Pure comparison between skill.pkg.json and the exported version row."""
    META={'declared_patterns':[],'detected_patterns':['reviewer'],'detected_at':'2026-12-12'}

    def check(self, package, version):
        return service._package_configuration_conflict(package, version)

    def test_host_skill_meta_ignored_without_decision_rules(self):
        schema={'result_contract':'check_items/v1'}
        self.assertIsNone(self.check({'output_schema':schema},{'output_schema':dict(schema,skill_meta=self.META)}))

    def test_native_json_default_against_deep_agent_bundle_allowed(self):
        self.assertIsNone(self.check({'pack_format':'deep_agent_bundle'},{'pack_format':'native_json'}))

    def test_real_conflicts_still_reported(self):
        schema={'result_contract':'check_items/v1'}
        cases=[
            ({'output_schema':dict(schema,skill_meta={'declared_patterns':[]})},{'output_schema':dict(schema,skill_meta=self.META)},'output_schema'),
            ({'output_schema':schema},{'output_schema':dict(schema,skill_meta=dict(self.META,declared_patterns=['reviewer']))},'output_schema'),
            ({'output_schema':schema},{'output_schema':{'result_contract':'other','skill_meta':self.META}},'output_schema'),
            ({'pack_format':'general_workflow_v2'},{'pack_format':'native_json'},'pack_format'),
            ({'pack_format':'unknown_format'},{'pack_format':'native_json'},'pack_format'),
            ({'pack_format':'deep_agent_bundle'},{'pack_format':'prompt_md'},'pack_format'),
            ({'pack_format':'native_json'},{'pack_format':'deep_agent_bundle'},'pack_format'),
            ({'runtime_mode':'default'},{'runtime_mode':'deep_agent'},'runtime_mode'),
        ]
        for package,version,key in cases:
            with self.subTest(package=package):
                self.assertEqual(self.check(package,version),key)

    def test_keys_absent_from_version_are_not_compared(self):
        self.assertIsNone(self.check({'bundle_only':'x'},{'runtime_mode':'deep_agent'}))


class GeneralInstallPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_env.validate_test_pg_dsn(os.environ['TEST_PG_DSN'])
        from tests.support.pg_temp_schema import set_up_temp_pg_schema
        set_up_temp_pg_schema(cls, prefix="cr_general")
        with get_conn() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,display_name,role,is_active,created_at,updated_at)
                VALUES('pr3-owner','pr3-owner','fixture','Fixture','admin',TRUE,'2026-10-09','2026-10-09') ON CONFLICT(user_id) DO NOTHING""")
            conn.commit()

    def setUp(self):
        self.context=get_conn(); self.conn=self.context.__enter__()
        self.addCleanup(self.context.__exit__,None,None,None)
        self.directory=tempfile.TemporaryDirectory(); self.addCleanup(self.directory.cleanup)
        self.root=Path(self.directory.name)
        self.target='pr3-'+uuid.uuid4().hex
        self.source_skill='source-'+uuid.uuid4().hex
        settings=get_settings()
        from dataclasses import replace
        self.settings=replace(settings, content_environment_key=self.target, feature_general_engine=True, deep_agent_tool_runtime_enabled=True)
        for owner in ['app.services.runtime_capability_catalog_service.get_settings','app.services.skill_service.get_settings']:
            flag_patch=patch(owner,return_value=self.settings);flag_patch.start();self.addCleanup(flag_patch.stop)
        self.setting_patch=patch.object(service,'get_settings',return_value=self.settings); self.setting_patch.start(); self.addCleanup(self.setting_patch.stop)
        self.payload=self.make_payload()
        self.documents=[]
        self.bundle={}
        self.addCleanup(self.conn.rollback)
        self.addCleanup(self.release_fence)

    def release_fence(self):
        self.conn.rollback()
        self.conn.execute("DELETE FROM system_settings WHERE setting_key='content_release_write_fence'")
        self.conn.commit()

    def make_payload(self, deep=False, version_updates=None):
        p=fixture(); p['skill'].update(skill_code='pr3_'+uuid.uuid4().hex, skill_name='fixture_'+uuid.uuid4().hex,
            skill_category='general',applicable_review_type='general_task',skill_scope='general')
        v=p['version']; v['runtime_mode']='deep_agent' if deep else 'default'; v['runtime_adapter']='deep_agent' if deep else None
        v['execution_protocol']='tool_runtime_v1' if deep else 'code_block_v1'
        v['tool_runtime_tools']=['search_skill_kb'] if deep else []
        if deep:
            p['skill']['skill_kind']='package'
            package=import_local_skill_package(self.conn,owner_user_id='pr3-owner',files=[LocalPackageUpload(filename='SKILL.md',content=b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\n---\n\nOriginal content.')])
            pkg=get_skill_package(self.conn,package['package_id'],owner_user_id='pr3-owner',is_admin=True)
            v.update(package_id=package['package_id'],bundle_root_path=pkg['bundle_root_path'])
        v.update(deepcopy(version_updates or {}))
        sid=create_skill(self.conn,p['skill']); vid=create_skill_version(self.conn,sid,v,caller_is_admin=True)
        row=fetch_one(self.conn,"SELECT row_to_json(s) AS skill,row_to_json(v) AS version FROM skills s JOIN skill_versions v ON v.skill_id=s.skill_id WHERE v.skill_version_id=%s",(vid,))
        p['skill'],p['version']=_general_configuration(row['skill'],row['version'])
        self.conn.rollback()  # Source-only fixture never persists to target inventory.
        return p

    def knowledge(self, data=None, title='Public document'):
        data=data or ('public original '+self.target).encode()
        key='kb:'+uuid.uuid4().hex; prefix='payload/'+key.replace(':','-')
        metadata=dict(schema_version='yxdp2_uploaded_knowledge_asset/v1',asset_key=key,source_doc_id='source-'+key,
            doc_title=title,doc_type='other',version_label=None,effective_date=None,original_name='original.txt',
            source_sha256=sha256_uri(data),source_size_bytes=len(data),target_scope=dict(visibility_scope='system',kb_tier='system'),retrieval_probe={'query':title})
        files={prefix+'/asset.json':canonical_json_bytes(metadata),prefix+'/original.txt':data}
        digest=sha256_uri(canonical_json_bytes(metadata)+b"\n"+data)
        asset=dict(asset_type='knowledge',asset_key=key,family='uploaded_knowledge',content_hash=digest,required=True,
                   dependencies=[],payload_prefix=prefix,source_identity={'doc_id':'source-'+key,'file_sha256':sha256_uri(data)})
        self.documents.append((asset,files,metadata))
        self.payload['dependencies'].append(dict(asset_key=key,family='uploaded_knowledge',content_hash=digest,source_refs={'doc_id':'source-'+key}))
        self.payload['bindings'].append(dict(asset_key=key,role='reference',scope='specific_skill',enabled=False,priority=3))
        self.payload['version']['skill_config']['kb_scope']={'doc_ids':['source-'+key],'collection_ids':[]}
        return metadata

    def archive(self, *, source='source-a', based_on=None):
        p=deepcopy(self.payload)
        p['bundle_files']=[dict(path=k,size_bytes=len(v),sha256=sha256_uri(v)) for k,v in sorted(self.bundle.items())]
        batch_asset=None;batch_files={}
        if getattr(self,'batch_required',False):
            p['dependencies'] = [d for d in p['dependencies'] if d['family'] != 'general_workflow_v2']
            from app.services.user_table_review import definition
            from app.services.general_skill_release_codec import general_skill_judge_content_hash,project_general_batch_content
            batch_key='skill:'+p['skill']['skill_code']+'_batch'
            p['dependencies'].append(dict(asset_key=batch_key,family='general_workflow_v2',content_hash=sha256_uri(b'pending'),source_refs={'skill_id':'source-batch','skill_version_id':'source-batch-version'}))
            p['version']['authoring_meta'].update(table_batch_intent={'draft_id':'source-draft'},table_batch_entry={'skill_id':'source-batch','skill_version_id':'source-batch-version'})
            graph=definition('public instructions',reviewer={'skill_id':self.source_skill,'skill_version_id':'source-version'})
            skill={**p['skill'],'skill_code':p['skill']['skill_code']+'_batch','skill_name':p['skill']['skill_name']+' batch','skill_kind':'workflow'}
            version=deepcopy(p['version']);version.update(runtime_mode='workflow',runtime_adapter='workflow')
            for key in ('table_batch_intent','table_batch_entry'):version['authoring_meta'].pop(key,None)
            batch=dict(projection_version='general_batch_content/v1',skill=skill,version=version,editable_definition=graph,
                judge_dependency={'asset_key':'skill:'+p['skill']['skill_code'],'content_hash':general_skill_judge_content_hash(p)})
            digest=sha256_uri(canonical_json_bytes(project_general_batch_content(batch)))
            batch.update(content_hash=digest,schema_version='yxdp2_workflow_v2_asset/v1')
            p['dependencies'][-1]['content_hash']=digest
            batch_asset=dict(asset_type='workflow',asset_key=batch_key,family='general_workflow_v2',content_hash=digest,required=True,
                dependencies=['skill:'+p['skill']['skill_code']],payload_prefix='payload/batch',source_identity={'skill_id':'source-batch','skill_version_id':'source-batch-version'})
            batch_files={'payload/batch/workflow.json':canonical_json_bytes(batch)}
        p['content_hash']=general_skill_content_hash(p)
        key='skill:'+p['skill']['skill_code']; prefix='payload/general'
        asset=dict(asset_type='skill',asset_key=key,family='general_skill',content_hash=p['content_hash'],required=True,
            dependencies=[d['asset_key'] for d in p['dependencies']],payload_prefix=prefix,source_identity={'skill_id':self.source_skill,'skill_version_id':'source-version'})
        files={prefix+'/asset.json':canonical_json_bytes(p),prefix+'/source-provenance.json':b'{}'}
        files.update({prefix+'/bundle/'+k:v for k,v in self.bundle.items()})
        assets=[asset]
        if batch_asset:assets.append(batch_asset);files.update(batch_files)
        for a,f,m in self.documents: assets.append(a); files.update(f)
        entries=[dict(path=k,size_bytes=len(v),sha256=sha256_uri(v)) for k,v in sorted(files.items())]
        manifest=build_manifest(release_id=str(uuid.uuid4()),source_environment_key=source,target_environment_key=self.target,
            created_at='2026-10-09',target_git_commit_sha=service.current_build_git_commit(),target_schema_capabilities=['content_release_v1',GENERAL_SKILL_CAPABILITY],
            assets=assets,files=entries,based_on=based_on)
        files.update({'manifest.json':canonical_json_bytes(manifest),'CHECKSUMS.json':canonical_json_bytes(build_checksums(entries))})
        path=self.root/(manifest['release_id']+'.zip');_write_deterministic_zip(path,files)
        self.payload=p;self.manifest=manifest;self.asset=asset
        return path

    def upload(self, path=None):
        dep=service.create_content_deployment_from_archive(self.conn,incoming_path=path or self.archive(),created_by='pr3-owner')
        self.conn.commit()
        return dep['deployment_id']

    def preflight(self, dep, backup=None):
        with patch('app.services.knowledge_ocr_policy_service.cutover_allowed',return_value=True):
            result=service.preflight_content_deployment(self.conn,dep,backup_receipt=backup)
        self.conn.commit();return result

    def install(self, dep):
        with patch('app.services.kb_service.enqueue_canonical_ingest'),patch('app.services.kb_service._sync_enqueue'):
            return service.install_content_deployment(self.conn,dep,maintenance_confirmed=True)

    def test_batch_report_requirement_archive_import_roundtrip(self):
        expected = {'requirement': '分号多值拆开计数；按科室统计'}
        self.payload['version']['output_schema']['batch_report'] = expected
        path = self.archive(); dep = self.upload(path)
        pre = self.preflight(dep); self.assertEqual(pre['status'], 'preflight_passed', pre)
        result = self.install(dep); self.assertEqual(result['status'], 'validation_required', result)
        refs = result['items'][0]['target_refs']
        version = fetch_one(self.conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))
        self.assertEqual(json.loads(version['output_schema_json'])['batch_report'], expected)
        service._check_general_target(self.conn, self.asset, refs)

    def test_bridge_export_install_roundtrip_preserves_marker_and_packet_config(self):
        from tests.unit.test_content_release_general_export import GeneralExportTests, snapshot
        from tests.support.packet_v2 import version as packet_version
        from app.services import content_release_service as exporter
        v2 = packet_version()
        updates = {field: v2[field] for field in ('input_schema', 'output_schema', 'skill_config', 'logic_notes')}
        updates['authoring_meta'] = dict(fixture()['version']['authoring_meta'],
            evidence_required=True, form_source=bridge_form_source())
        source = self.make_payload(deep=True, version_updates=updates)
        helper = GeneralExportTests()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        helper.skill = dict(source['skill'], skill_id='source-skill')
        helper.version = {key + '_json' if isinstance(value, (dict, list)) else key:
            dumps_json(value) if isinstance(value, (dict, list)) else value
            for key, value in source['version'].items()}
        helper.version.update(skill_id='source-skill', skill_version_id='source-version', is_published=1)
        packet = deepcopy(source['version']['skill_config'])
        snapshot(helper.root, helper.skill, helper.version, {'SKILL.md':
            b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\n---\n\nOriginal content.'})
        row = dict(export_id='bridge-release', created_at='2026-10-09', source_env='source', target_env=self.target,
            git_commit_sha=service.current_build_git_commit(), items_json=dumps_json([helper.selection]),
            result_json=dumps_json({'target_schema_capabilities': ['content_release_v1', GENERAL_SKILL_CAPABILITY]}))
        exported = exporter._serialize_release(None, row)
        entries = dict(exported['files'], **{'manifest.json': canonical_json_bytes(exported['manifest']),
            'CHECKSUMS.json': canonical_json_bytes(build_checksums(exported['file_entries']))})
        path = self.root / 'bridge-export.zip'
        _write_deterministic_zip(path, entries)
        dep = self.upload(path)
        self.assertEqual(self.preflight(dep)['status'], 'preflight_passed')
        result = self.install(dep)
        self.assertEqual(result['status'], 'validation_required', result)
        item = result['items'][0]
        refs = item['target_refs']
        version = fetch_one(self.conn, 'SELECT authoring_meta_json,authoring_bundle_json,skill_config_json FROM skill_versions WHERE skill_version_id=%s',
                            (refs['skill_version_id'],))
        for target_meta in (json.loads(version['authoring_meta_json']), json.loads(version['authoring_bundle_json'])['authoring_meta']):
            source = target_meta['form_source']
            self.assertEqual(source['runtime_bridge'], {'schema_version': 'authoring_runtime_bridge/v1'})
            self.assertNotIn('session_id', source)
        self.assertEqual(json.loads(version['skill_config_json']), packet)
        service._check_general_target(self.conn, item, refs)

    def packet_reference_fixture(self, originals=None):
        """Real export codec/snapshot, synthetic source, target-only PG writes."""
        from tests.support.packet_v2 import version as packet_version
        from tests.unit.test_content_release_general_export import GeneralExportTests, snapshot
        from app.services import content_release_service as exporter
        from app.services.content_release_service import ContentAssetPayload
        scopes = reference_scope_owner
        v = packet_version()
        self.payload = self.make_payload(deep=True, version_updates={
            **{k: v[k] for k in ('input_schema', 'output_schema', 'skill_config', 'logic_notes')},
            'authoring_meta': dict(evidence_required=True)})
        self.originals = originals or ['合成用药：按原始标准检查。', '合成收费：保留全部依据。', '合成检验：逐字核对范围。']
        self.knowledge(data=('\n'.join(self.originals)+'\n'+self.target).encode(), title='合成跨环境资料')
        source_doc = self.payload['dependencies'][0]['source_refs']['doc_id']
        self.source_scope = scopes.freeze(dict(file_id='source-file', file_hash='a'*64,
            document_ir_hash='source-ir', projection_identity_hash='source-projection-identity',
            projection_hash='source-projection-hash', exact=dict(doc_id=source_doc,
                active_parse_run_id='source-parse', active_projection_id='source-projection', retrieval_tier='canonical')),
            [dict(chunk_id=f'source-chunk-{i}', unit_id=f'source-unit-{i}', start=0, end=len(text),
                text_hash=scopes.text_hash(text), page_no=i+1, order=i) for i, text in enumerate(self.originals)], '合成范围',
            clauses=[dict(title=f'条款{i}', pages=[i+1], chunk_ids=[f'source-chunk-{i}']) for i in range(3)])
        for check in self.payload['version']['output_schema']['result_contract']['checks']:
            check['references'] = [dict(doc_id=source_doc, confirmed_scope=deepcopy(self.source_scope))]
            self.payload['version']['skill_config']['judgement_policy']['checks'][check['check_id']]['reference_refs'] = [source_doc]
        self.payload['bindings'][0]['enabled'] = True
        helper = GeneralExportTests(); helper.setUp(); self.addCleanup(helper.doCleanups)
        helper.skill = dict(self.payload['skill'], skill_id='source-skill')
        helper.version = {k+'_json' if isinstance(value, (dict,list)) else k:
            dumps_json(value) if isinstance(value, (dict,list)) else value for k,value in self.payload['version'].items()}
        helper.version.update(skill_id='source-skill', skill_version_id='source-version', is_published=1)
        self.bundle = {'SKILL.md': b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\n---\n\nOriginal content.'}
        snapshot(helper.root, helper.skill, helper.version, self.bundle)
        knowledge = [ContentAssetPayload(manifest=a, files=f) for a,f,_ in self.documents]
        originals = {self.source_scope['scope_hash']:{r['chunk_id']:text
            for r,text in zip(self.source_scope['ranges'], self.originals)}}
        # This fixture has no source DB: only the source exact-read owner is
        # stubbed. Target installation, relocation and evidence reads are real.
        with patch.object(exporter, '_packet_reference_texts', return_value=originals):
            exported = exporter._portable_general_skill(None, helper.selection, knowledge=knowledge,
                bindings=self.payload['bindings'], exported_at='fixture')
        self.payload = json.loads(exported.files[exported.manifest['payload_prefix']+'/asset.json'])
        # Existing archive fixture builds/signs the exported exact payload and dependencies.
        dep = self.upload(); self.assertEqual(self.preflight(dep)['status'], 'preflight_passed')
        installed = self.install(dep); self.assertEqual(installed['status'], 'indexing', installed)
        return dep, installed

    def activate_packet_projection(self, installed, texts=None, pages=None):
        """Canonical target projection with all local IDs distinct from the source."""
        knowledge = next(i for i in installed['items'] if i['family']=='uploaded_knowledge')['target_refs']
        did, fid = knowledge['kb_doc_id'], knowledge['file_id']
        parse, projection = [uuid.uuid4().hex for _ in range(2)]
        self.conn.execute('''INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,
            source_file_sha256,document_ir_hash,parse_strategy,parse_status,created_by,created_at,updated_at)
            VALUES(%s,%s,%s,'synthetic','target-ir','fast','success','pr3-owner','test','test')''', (parse,did,fid))
        self.conn.execute('''INSERT INTO document_structure_annotations(annotation_id,source_document_id,parse_run_id,
            document_ir_hash,schema_version,ruleset_version,annotation_identity_hash,status,created_at,updated_at)
            VALUES(%s,%s,%s,'target-ir','v3','synthetic',%s,'verified','test','test')''', (projection,did,parse,projection))
        self.conn.execute('''INSERT INTO document_retrieval_projections(projection_id,source_document_id,parse_run_id,
            structure_annotation_id,schema_version,projection_identity_hash,projection_hash,status,write_token,created_at,updated_at)
            VALUES(%s,%s,%s,%s,'v3','target-identity','target-projection-hash','active','synthetic','test','test')''', (projection,did,parse,projection))
        self.conn.execute("UPDATE kb_documents SET active_parse_run_id=%s,active_retrieval_projection_id=%s,retrieval_tier='canonical',index_status='success',is_searchable=TRUE,availability_state='ready' WHERE doc_id=%s", (parse,projection,did))
        self.conn.execute("UPDATE document_ingest_requests SET request_status='success' WHERE source_document_id=%s", (did,))
        # The queue is stubbed by this fixture; no ingest request was submitted.
        # Publish the completed target state through the legacy no-request path.
        knowledge.pop('ingest_request_id', None)
        self.conn.execute('UPDATE content_deployment_items SET target_refs_json=%s WHERE import_id=%s AND family=\'uploaded_knowledge\'',
            (dumps_json(knowledge), installed['deployment_id']))
        for i,text in enumerate(texts if texts is not None else self.originals):
            page = pages[i] if pages is not None else i+1
            unit,chunk = [uuid.uuid4().hex for _ in range(2)]
            ref = dumps_json(dict(unit_kind='block',block_id=unit))
            self.conn.execute('''INSERT INTO document_blocks(document_block_id,parse_run_id,block_id,page_no,
                order_index,block_kind,text_hash,block_hash) VALUES(%s,%s,%s,%s,%s,'paragraph','synthetic','synthetic')''', (unit,parse,unit,page,i))
            self.conn.execute('''INSERT INTO kb_chunks(kb_chunk_id,doc_id,chunk_order,page_no,paragraph_id,chunk_text,
                evidence_text,created_at,parse_run_id,projection_id,source_unit_id,source_ref_json,retrieval_tier)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'test',%s,%s,%s,%s,'canonical')''', (chunk,did,i,page,unit,text,text,parse,projection,unit,ref))
        self.conn.commit()

    def reconcile_packet(self, dep, installed):
        doc = next(i for i in installed['items'] if i['family']=='uploaded_knowledge')['target_refs']['kb_doc_id']
        # Search transport is unrelated; identity resolution and canonical reads are real PG.
        bundle = type('Bundle', (), dict(candidates=[{'doc_id':doc}], trace={'retrieval_status':'complete'},receipt={}))()
        with patch('app.services.document_retrieval_gateway.search', return_value=bundle):
            result = service.reconcile_content_deployment(self.conn, dep, generation=1)
        self.conn.commit()
        return result

    def test_packet_reference_export_install_freeze_and_original_readback(self):
        from dataclasses import asdict
        from types import SimpleNamespace
        from app.services.per_check_packet_contract import freeze_packet_version
        from app.services.packet_v2_capacity import freeze_capacity
        from tests.support.packet_v2 import ROUTE, CAPACITY
        from app.services import authoring_reference_scope as scopes
        from app.services.document_version_scope_service import CanonicalDocumentScope
        from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope, open_canonical_children
        from app.services.tool_runtime.read_skill_kb_section_tool import ordered_children
        dep, installed = self.packet_reference_fixture()
        before=deepcopy(next(i for i in installed['items'] if i['family']=='general_skill')['target_refs'])
        waiting=self.reconcile_packet(dep,installed)
        self.assertEqual(waiting['status'],'indexing')
        row=fetch_one(self.conn,'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',(before['skill_version_id'],))
        self.assertEqual(json.loads(row['output_schema_json'])['result_contract']['checks'][0]['references'][0]['confirmed_scope'],self.source_scope)
        self.activate_packet_projection(installed)
        result = self.reconcile_packet(dep, installed)
        self.assertEqual(result['status'], 'validation_required', result)
        item = next(i for i in result['items'] if i['family']=='general_skill'); refs=item['target_refs']
        row=fetch_one(self.conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))
        version=_general_configuration(self.payload['skill'], row)[1];version.update(skill_id=refs['skill_id'],skill_version_id=refs['skill_version_id'],bundle_root_path=row['bundle_root_path'])
        doc=next(iter(refs['document_map'].values()))
        resolved=resolve_retrieval_scope(self.conn,AuthorizationContext(kind='content_validation',deployment_id=dep,generation=1,owner_token=f'content-reconcile:{dep}:1'),RequestedScope(requested_doc_ids=(doc,)))
        exact=resolved.canonical_scopes[0]
        route=dict(**ROUTE,capacity_contract=freeze_capacity(SimpleNamespace(model_capacity=deepcopy(CAPACITY)),version['skill_config']['packet_runtime']))
        frozen=freeze_packet_version(version,run_id='synthetic-freeze',content_hash=item['content_hash'],
            references=[dict(doc_id=doc,document_name='合成跨环境资料',exact=asdict(exact))], route_identity=route)
        scope=frozen['checks'][0]['references'][0]['confirmed_scope']
        scopes.validate_current(self.conn, exact, scope, ordered_children(self.conn,exact))
        self.assertNotEqual(scope['identity'], self.source_scope['identity'])
        self.assertNotEqual(scope['scope_hash'], self.source_scope['scope_hash'])
        self.assertEqual(scope['identity']['exact'], asdict(exact))
        self.assertTrue(all(r['chunk_id'] not in {s['chunk_id'] for s in self.source_scope['ranges']} for r in scope['ranges']))
        hits=open_canonical_children(self.conn,resolved_scope=resolved,exact_scope=exact,chunk_ids=[r['chunk_id'] for r in scope['ranges']])
        self.assertEqual([h['text'] for h in hits], self.originals)
        # The actual runtime reader must also accept the target scope and return
        # every original through continuations, with real trial ACLs in PG.
        from app.services import skill_reference_scope_service as references
        from app.services.tool_runtime.read_skill_kb_section_tool import build_read_skill_kb_section_tool
        from app.services.tool_runtime.run_tool_context import RunToolContext
        run_id=uuid.uuid4().hex;options={}
        docs,_=references.freeze(self.conn,skill_id=refs['skill_id'],version=row,user_id='pr3-owner',is_admin=True,
            run_purpose='studio_eval',options=options,run_id=run_id)
        options['kb_scope']={'doc_ids':docs}
        self.conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,
            status,options_json,created_at,run_purpose) VALUES(%s,%s,%s,'pr3-owner','','running',%s,'test','studio_eval')''',
            (run_id,refs['skill_id'],refs['skill_version_id'],dumps_json(options)))
        reader=build_read_skill_kb_section_tool(self.conn,bound_document_id=doc,confirmed_reference_scope=scope,
            receipt_minter=lambda hit:'synthetic-'+hit['chunk_id'])
        dispatch=SimpleNamespace(version_meta=row,evidence_ledger=None,kb_read_progress={},kb_search_audit=[])
        read=reader.build_executor(RunToolContext.from_run(run_id=run_id,user_id='pr3-owner',is_admin=True,kb_scope=options['kb_scope']),dispatch)
        args=dict(document_name='合成跨环境资料',max_chars=9);returned={}
        for _ in range(100):
            payload=read(args).payload;self.assertTrue(payload['ok'],payload)
            for hit in payload['results']:
                cid=hit['source_chunk_id'];returned[cid]=returned.get(cid,'')+hit['content']
            if not payload['continuation']:break
            args=dict(continuation=payload['continuation'],max_chars=9)
        self.assertEqual([returned[r['chunk_id']] for r in scope['ranges']],self.originals)
        self.assertEqual(payload['reading_progress']['scope'],'confirmed_reference_scope')
        self.assertEqual(scope['clauses'][0]['chunk_ids'], [scope['ranges'][0]['chunk_id']])
        self.assertEqual(frozen['judgement_policy']['checks']['c1']['reference_refs'],[doc])
        service._check_general_target(self.conn,item,refs)
        self.assertEqual(general_skill_content_hash(service._general_target_payload(self.conn,refs)), item['content_hash'])
        # Next release projects the actual target configuration, never the source payload.
        row=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        next_payload=deepcopy(self.payload);next_payload['version']=_general_configuration(self.payload['skill'],row)[1]
        next_payload['dependencies'][0]['source_refs']={'doc_id':doc}
        from app.services.content_release_service import _packet_reference_texts
        next_payload['reference_texts'] = _packet_reference_texts(self.conn, next_payload['version'])
        self.assertEqual(general_skill_content_hash(next_payload),item['content_hash'])
        again=self.reconcile_packet(dep,installed)
        again_refs=next(i for i in again['items'] if i['family']=='general_skill')['target_refs']
        self.assertFalse(again_refs['packet_references_pending'])
        self.assertEqual(again_refs['skill_version_id'],refs['skill_version_id'])

    def test_packet_marker_relocation_retains_import_identity_and_reexport_uses_target_bytes(self):
        from app.services.content_release_service import _packet_reference_texts, _general_configuration
        source = [r'合成用药：$12 \text{mg}^{a}$ 或 $24 \text{mg}^{b}$',
                  r'合成收费：\mathrm{Q}_{2}≥3元。', r'合成检验：\mathbf{R}\leqslant 4。']
        target = [r'合成用药：$12 \text{mg}^{a} \text{或} 24 \text{mg}^{b}$',
                  r'合成收费：Q_2\geqslant 3元。', '合成检验：R≤4。']
        dep,installed = self.packet_reference_fixture(source)
        self.activate_packet_projection(installed, target)
        result = self.reconcile_packet(dep, installed)
        self.assertEqual(result['status'], 'validation_required', result)
        item = next(i for i in result['items'] if i['family']=='general_skill')
        refs = item['target_refs']
        service._check_general_target(self.conn, item, refs)
        row = fetch_one(self.conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))
        config = _general_configuration(self.payload['skill'], row)[1]
        witness = _packet_reference_texts(self.conn, config)
        self.assertEqual(list(next(iter(witness.values())).values()), target)
        exported = deepcopy(self.payload); exported['version'] = config
        doc = next(iter(refs['document_map'].values()))
        exported['dependencies'][0]['source_refs'] = {'doc_id':doc}
        exported['reference_texts'] = witness
        self.assertNotEqual(general_skill_content_hash(exported), item['content_hash'])
        # Persisted target edits cannot be hidden by reverse projection.
        scope = config['output_schema']['result_contract']['checks'][0]['references'][0]['confirmed_scope']
        scope['title'] = '未经授权的范围变化'
        self.conn.execute('UPDATE skill_versions SET output_schema_json=%s WHERE skill_version_id=%s',
            (dumps_json(config['output_schema']), refs['skill_version_id']))
        with self.assertRaisesRegex(ContentReleaseError, 'reference_target_drift'):
            service._check_general_target(self.conn, item, refs)
        self.conn.rollback()
        # Even if identity metadata was left unchanged, raw byte drift fails.
        target_scope = next(iter(refs['packet_reference_targets'].values()))
        cid = target_scope['ranges'][0]['chunk_id']
        self.conn.execute("UPDATE kb_chunks SET evidence_text=replace(evidence_text,'12','13') WHERE kb_chunk_id=%s", (cid,))
        with self.assertRaisesRegex(ContentReleaseError, 'current_text_invalid'):
            service._check_general_target(self.conn, item, refs)

    def test_packet_missing_saved_target_mapping_is_rejected(self):
        dep,installed = self.packet_reference_fixture()
        self.activate_packet_projection(installed)
        result = self.reconcile_packet(dep, installed)
        item = next(i for i in result['items'] if i['family']=='general_skill')
        refs = deepcopy(item['target_refs']); refs.pop('packet_reference_targets')
        with self.assertRaisesRegex(ContentReleaseError, 'reference_target_drift'):
            service._check_general_target(self.conn, item, refs)

    def test_packet_reference_ambiguous_text_fails_during_install(self):
        dep,installed=self.packet_reference_fixture()
        # Both duplicates must be in the source page's allowed ±1 window.
        self.activate_packet_projection(installed,[*self.originals[:2],'插入的另一段',self.originals[2],self.originals[2]], pages=[1,2,3,4,4])
        result=self.reconcile_packet(dep,installed)
        self.assertEqual(result['status'],'install_failed',result)
        self.assertEqual(result['error_code'],'general_skill_reference_range_ambiguous')
        self.assertFalse(service.get_content_write_fence(self.conn)['active'])

    def test_packet_reference_changed_text_fails_during_install_and_releases_fence(self):
        dep, installed = self.packet_reference_fixture()
        self.activate_packet_projection(installed, [self.originals[0], '另一段原文', self.originals[2]])
        result=self.reconcile_packet(dep,installed)
        self.assertEqual(result['status'],'install_failed',result)
        self.assertEqual(result['error_code'],'general_skill_reference_range_not_found')
        self.assertFalse(result['maintenance']['write_fence_active'])
        self.assertFalse(service.get_content_write_fence(self.conn)['active'])

    def test_default_install_roundtrip_replay_unpublished(self):
        path=self.archive();dep=self.upload(path)
        pre=self.preflight(dep);self.assertEqual(pre['status'],'preflight_passed',pre)
        result=self.install(dep); self.assertEqual(result['status'],'validation_required',result)
        refs=result['items'][0]['target_refs'];self.assertEqual(refs['install_stage'],'content_verified')
        self.assertEqual(service._check_general_target(self.conn,self.asset,refs),None)
        v=fetch_one(self.conn,'SELECT is_published,runtime_status,source_type FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        self.assertEqual(v['is_published'],0);self.assertEqual(v['source_type'],'content_release')
        again=service.create_content_deployment_from_archive(self.conn,incoming_path=path,created_by='pr3-owner')
        self.assertEqual(again['deployment_id'],dep);self.assertEqual(again['items'][0]['target_refs']['skill_version_id'],refs['skill_version_id'])

    def test_deep_bundle_binary_exact(self):
        self.payload=self.make_payload(deep=True)
        self.bundle={'SKILL.md':b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\n---\n\nOriginal content.', 'references/public.bin':b'\x00\xff\x01'}
        dep=self.upload();pre=self.preflight(dep);self.assertEqual(pre['status'],'preflight_passed',pre)
        result=self.install(dep);self.assertEqual(result['status'],'validation_required',result)
        refs=result['items'][0]['target_refs'];service._check_general_target(self.conn,self.asset,refs)
        row=fetch_one(self.conn,'SELECT bundle_root_path FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        self.assertEqual((Path(row['bundle_root_path'])/'references/public.bin').read_bytes(),b'\x00\xff\x01')

    def test_knowledge_first_bindings_and_enqueue_failure_retry(self):
        self.knowledge();dep=self.upload();pre=self.preflight(dep);self.assertEqual(pre['status'],'preflight_passed',pre)
        with patch('app.services.kb_service.enqueue_canonical_ingest',side_effect=RuntimeError('queue unavailable')):
            failed=service.install_content_deployment(self.conn,dep,maintenance_confirmed=True)
        self.assertEqual(failed['status'],'install_failed',failed);self.assertEqual(failed['error_code'],'content_kb_enqueue_failed')
        original={i['asset_key']:i['target_refs'] for i in failed['items']}
        retried=self.install(dep);self.assertEqual(retried['status'],'indexing',retried)
        for i in retried['items']:
            self.assertEqual(i['target_refs'].get('skill_version_id'),original[i['asset_key']].get('skill_version_id'))
            self.assertEqual(i['target_refs'].get('kb_doc_id'),original[i['asset_key']].get('kb_doc_id'))
        self.assertEqual(retried['job_generation'],2)
        binding=fetch_one(self.conn,'SELECT * FROM skill_kb_bindings WHERE skill_id=%s',(original[self.asset['asset_key']]['skill_id'],))
        self.assertIsNone(binding)
        from app.services.skill_reference_scope_service import candidate
        version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(original[self.asset['asset_key']]['skill_version_id'],))
        self.assertFalse(candidate(version)['members'][0]['enabled']);self.assertEqual(candidate(version)['members'][0]['priority'],3)
        self.assertEqual(service.reconcile_content_deployment(self.conn,dep,generation=1)['status'],'stale_generation_ignored')
        self.assertEqual(service.reconcile_content_deployment(self.conn,dep,generation=2,owner_token='wrong')['status'],'stale_owner_ignored')

    def test_unmanaged_same_name_and_code_block(self):
        create_skill(self.conn,self.payload['skill']);self.conn.commit()
        dep=self.upload();result=self.preflight(dep)
        self.assertEqual(result['status'],'preflight_failed');self.assertIn('unmanaged_asset_key_collision',[b['code'] for b in result['blockers']])

    def test_package_configuration_conflict_retains_failed_journal(self):
        self.payload=self.make_payload(deep=True);self.bundle={'SKILL.md':b'# Original','skill.pkg.json':canonical_json_bytes({'runtime_mode':'default'})}
        dep=self.upload();self.preflight(dep);result=self.install(dep)
        self.assertEqual(result['status'],'install_failed');self.assertEqual(result['error_code'],'general_skill_package_configuration_conflict')
        self.assertFalse(result['items'][0]['target_refs'])

    def install_with_package_config(self, package_config, version_updates=None):
        # Patch the exported version row directly: that row is what install compares.
        self.payload=self.make_payload(deep=True);self.payload['version'].update(deepcopy(version_updates or {}))
        self.bundle={'SKILL.md':b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\n---\n\nOriginal content.',
                     'skill.pkg.json':canonical_json_bytes(package_config(self.payload['version']))}
        packages=fetch_one(self.conn,'SELECT count(*) AS n FROM skill_packages')['n']
        dep=self.upload();pre=self.preflight(dep);self.assertEqual(pre['status'],'preflight_passed',pre)
        return self.install(dep),packages

    def assert_package_conflict(self, result, packages, key):
        self.assertEqual(result['status'],'install_failed',result)
        self.assertEqual(result['error_code'],'general_skill_package_configuration_conflict')
        self.assertEqual(result['error_detail'],key)
        self.assertFalse(result['items'][0]['target_refs'])
        self.assertEqual(fetch_one(self.conn,'SELECT count(*) AS n FROM skill_packages')['n'],packages)
        self.assertIsNone(fetch_one(self.conn,'SELECT skill_id FROM skills WHERE skill_code=%s',(self.payload['skill']['skill_code'],)))

    def test_package_config_host_skill_meta_and_default_pack_format_install(self):
        meta={'declared_patterns':[],'detected_patterns':['reviewer'],'detected_at':'2026-12-12'}
        schema={'result_contract':{'checks':['A','B']}}
        result,_=self.install_with_package_config(
            lambda v:{'pack_format':'deep_agent_bundle','runtime_mode':v['runtime_mode'],'execution_protocol':v['execution_protocol'],'output_schema':schema},
            version_updates={'output_schema':dict(schema,skill_meta=meta)})
        self.assertEqual(self.payload['version']['pack_format'],'native_json')
        self.assertEqual(result['status'],'validation_required',result)
        refs=result['items'][0]['target_refs']
        row=fetch_one(self.conn,"""SELECT v.pack_format,v.output_schema_json,p.pack_format AS package_format FROM skill_versions v
            JOIN skill_packages p ON p.package_id=v.package_id WHERE v.skill_version_id=%s""",(refs['skill_version_id'],))
        self.assertEqual(row['pack_format'],'native_json');self.assertEqual(row['package_format'],'deep_agent_bundle')
        self.assertIn('skill_meta',json.loads(row['output_schema_json']))

    CONFLICT_META={'declared_patterns':[],'detected_patterns':['reviewer']}
    CONFLICT_SCHEMA={'result_contract':{'checks':['A','B']}}

    def check_real_conflict(self, package_config, updates, key):
        result,packages=self.install_with_package_config(package_config,updates)
        self.assert_package_conflict(result,packages,key)

    def test_package_conflict_native_json_vs_general_workflow_v2(self):
        self.check_real_conflict(lambda v:{'pack_format':'general_workflow_v2'},None,'pack_format')

    def test_package_conflict_native_json_vs_unknown_format(self):
        self.check_real_conflict(lambda v:{'pack_format':'mystery_format'},None,'pack_format')

    def test_package_conflict_explicit_formats_differ(self):
        self.check_real_conflict(lambda v:{'pack_format':'deep_agent_bundle'},{'pack_format':'prompt_md'},'pack_format')

    def test_package_conflict_package_declares_other_skill_meta(self):
        schema,meta=self.CONFLICT_SCHEMA,self.CONFLICT_META
        self.check_real_conflict(lambda v:{'output_schema':dict(schema,skill_meta={'declared_patterns':[]})},{'output_schema':dict(schema,skill_meta=meta)},'output_schema')

    def test_package_conflict_declared_patterns_not_empty(self):
        schema,meta=self.CONFLICT_SCHEMA,self.CONFLICT_META
        self.check_real_conflict(lambda v:{'output_schema':schema},{'output_schema':dict(schema,skill_meta=dict(meta,declared_patterns=['reviewer']))},'output_schema')

    def test_package_conflict_other_output_schema_key(self):
        schema,meta=self.CONFLICT_SCHEMA,self.CONFLICT_META
        self.check_real_conflict(lambda v:{'output_schema':dict(schema,result_contract={'checks':['C']})},{'output_schema':dict(schema,skill_meta=meta)},'output_schema')

    def test_package_conflict_runtime_mode(self):
        self.check_real_conflict(lambda v:{'runtime_mode':'default'},None,'runtime_mode')

    def managed_baseline(self, result):
        """Synthetic prior activation fixture only, never invokes publish/runtime."""
        dep=result['deployment_id'];receipt={'receipt_id':'fixture-receipt'}
        raw=fetch_one(self.conn,'SELECT result_json FROM skill_asset_imports WHERE import_id=%s',(dep,))
        data=json.loads(raw['result_json']);data['receipt']=receipt
        self.conn.execute("UPDATE skill_asset_imports SET is_current=TRUE,status='activated',result_json=%s WHERE import_id=%s",(dumps_json(data),dep))
        for item in result['items']:
            refs=item['target_refs']
            if refs.get('skill_version_id'):
                from app.services import skill_reference_scope_service as scopes
                version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
                value=scopes.meta(version)
                if scopes.candidate(version) is not None:
                    value['reference_basis']['source'].pop('pending_readiness',None)
                    version['authoring_meta_json']=dumps_json(value)
                    self.conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s', (dumps_json(value),refs['skill_version_id']))
                    scopes.publish(self.conn,skill_id=refs['skill_id'],version=version,user_id='pr3-owner',is_admin=True)
                self.conn.execute("UPDATE skill_versions SET is_published=1,runtime_status='ready' WHERE skill_version_id=%s",(refs['skill_version_id'],))
            self.conn.execute("""INSERT INTO content_managed_assets(target_environment_key,asset_type,asset_key,current_content_hash,target_refs_json,
                managed_release_id,managed_desired_state_hash,last_import_id,lifecycle_state,row_version,created_at,updated_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'active',1,'fixture','fixture')""",
                (self.target,item['asset_type'],item['asset_key'],item['content_hash'],dumps_json(refs),result['release_id'],result['desired_state_hash'],dep))
        self.conn.commit()
        self.release_fence()
        self.base=dict(desired_state_hash=result['desired_state_hash'],receipt_id='fixture-receipt')
        self.backup=dict(status='verified',target_environment_key=self.target,backup_id='fixture-backup',manifest_hash=sha256_uri(b'backup'),
            current_release_id=result['release_id'],current_desired_state_hash=result['desired_state_hash'],current_receipt_id='fixture-receipt')
        self.conn.commit()

    def baseline(self, knowledge=False):
        if knowledge:self.knowledge()
        dep=self.upload();pre=self.preflight(dep);self.assertEqual(pre['status'],'preflight_passed',pre)
        result=self.install(dep);self.assertIn(result['status'],('validation_required','indexing'),result)
        self.managed_baseline(result);return result

    def test_same_source_upgrade_preserves_old_version(self):
        old=self.baseline();oldref=old['items'][0]['target_refs']
        self.payload['version']['logic_notes']+='\nNew immutable version.'
        dep=self.upload(self.archive(based_on=self.base));pre=self.preflight(dep,self.backup)
        self.assertEqual(pre['status'],'preflight_passed',pre)
        new=self.install(dep);self.assertEqual(new['status'],'validation_required',new)
        newref=new['items'][0]['target_refs']
        self.assertEqual(oldref['skill_id'],newref['skill_id']);self.assertNotEqual(oldref['skill_version_id'],newref['skill_version_id'])
        self.assertEqual(fetch_one(self.conn,'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(oldref['skill_version_id'],))['is_published'],1)
        self.assertEqual(newref['before_refs']['skill_version_id'],oldref['skill_version_id'])

    def test_same_source_same_hash_reuses_exact_version(self):
        old=self.baseline();dep=self.upload(self.archive(based_on=self.base))
        pre=self.preflight(dep,self.backup);self.assertEqual(pre['status'],'preflight_passed',pre)
        new=self.install(dep);self.assertEqual(new['status'],'validation_required',new)
        self.assertEqual(new['items'][0]['target_refs']['skill_version_id'],old['items'][0]['target_refs']['skill_version_id'])
        self.assertTrue(new['items'][0]['target_refs']['unchanged'])

    def test_different_source_environment_rejected(self):
        self.baseline();dep=self.upload(self.archive(source='source-b',based_on=self.base))
        pre=self.preflight(dep,self.backup)
        self.assertIn('general_skill_source_identity_mismatch',[b['code'] for b in pre['blockers']])

    def test_same_source_rename_cannot_evade_managed_identity(self):
        self.baseline();self.payload['skill'].update(skill_name='renamed',skill_code='renamed_'+uuid.uuid4().hex)
        # Complete desired state omission is an independent blocker; exercise source check directly.
        with self.assertRaisesRegex(ContentReleaseError,'source_collision'):
            service._check_general_upgrade(self.conn,self.manifest,self.asset,self.payload,None)

    def test_binding_change_upgrade_is_staged_until_publication(self):
        old=self.baseline(knowledge=True)
        self.payload['bindings'][0]['priority']=4
        dep=self.upload(self.archive(based_on=self.base));pre=self.preflight(dep,self.backup)
        self.assertEqual(pre['status'],'preflight_passed',pre)
        staged=self.install(dep)
        self.assertIn(staged['status'],('indexing','validation_required'),staged)
        oldref=next(i['target_refs'] for i in old['items'] if i['family']=='general_skill')
        binding=fetch_one(self.conn,'SELECT priority FROM skill_kb_bindings WHERE skill_id=%s',(oldref['skill_id'],))
        self.assertEqual(binding['priority'],3)

    def test_target_content_drift_and_ready_requirement(self):
        old=self.baseline();ref=old['items'][0]['target_refs']
        self.conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s",(ref['skill_version_id'],));self.conn.commit()
        dep=self.upload(self.archive(based_on=self.base));pre=self.preflight(dep,self.backup)
        self.assertIn('general_skill_managed_version_not_ready',[b['code'] for b in pre['blockers']])
        self.conn.execute("UPDATE skill_versions SET is_published=1,runtime_status='ready',logic_notes='tampered' WHERE skill_version_id=%s",(ref['skill_version_id'],));self.conn.commit()
        pre=self.preflight(dep,self.backup)
        self.assertIn('general_skill_target_content_drift',[b['code'] for b in pre['blockers']])

    def test_reused_managed_asset_defaults_to_retention(self):
        old=self.baseline()
        self.conn.execute("""INSERT INTO content_managed_assets(target_environment_key,asset_type,asset_key,current_content_hash,target_refs_json,managed_release_id,managed_desired_state_hash,last_import_id,lifecycle_state,created_at,updated_at)
            VALUES(%s,'knowledge','kb:must-keep',%s,%s,'fixture',%s,%s,'active','fixture','fixture')""",(self.target,sha256_uri(b'keep'),dumps_json({'reused':True}),sha256_uri(b'base'),old['deployment_id']));self.conn.commit()
        dep=self.upload(self.archive(based_on=self.base));pre=self.preflight(dep,self.backup)
        self.assertEqual(pre['status'], 'preflight_passed', pre['blockers'])
        self.assertTrue(next(r for r in pre['removals'] if r['asset_key'] == 'kb:must-keep')['retain_by_default'])

    def existing_document(self, metadata, *, personal=False, ready=True):
        from app.services.upload_service import register_copied_file, create_pending_kb_document
        path=self.root/'reuse.txt';path.write_bytes(self.documents[-1][1][self.documents[-1][0]['payload_prefix']+'/original.txt'])
        file=register_copied_file(self.conn,source_path=path,original_name='reuse.txt',user_id='pr3-owner',source_channel='library',
            owner_user_id='pr3-owner',visibility_scope='user' if personal else 'system')
        doc=create_pending_kb_document(self.conn,file_record=file,doc_type='other',kb_tier='personal' if personal else 'system')
        self.conn.execute("UPDATE kb_documents SET doc_title=%s,index_status=%s,is_searchable=%s,availability_state=%s WHERE doc_id=%s",
            (metadata['doc_title'],'success' if ready else 'pending',ready,'ready' if ready else 'pending',doc['doc_id']))
        self.conn.commit();return file,doc

    def test_same_hash_ready_doc_reused_without_mutation_or_enqueue(self):
        metadata=self.knowledge();file,doc=self.existing_document(metadata)
        before=fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(doc['doc_id'],))
        dep=self.upload();self.preflight(dep)
        with patch('app.services.kb_service.enqueue_canonical_ingest') as enqueue,patch('app.services.kb_service._sync_enqueue'):
            result=service.install_content_deployment(self.conn,dep,maintenance_confirmed=True)
        self.assertEqual(result['status'],'indexing',result);enqueue.assert_not_called()
        ref=next(i['target_refs'] for i in result['items'] if i['family']=='uploaded_knowledge')
        self.assertEqual(ref['kb_doc_id'],doc['doc_id']);self.assertTrue(ref['reused']);self.assertFalse(ref['owned_by_deployment'])
        self.assertEqual(before,fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(doc['doc_id'],)))
        service._check_general_knowledge_refs(self.conn,ref)
        # Simulate restarted reconciler with deterministic scoped candidates.
        with patch('app.services.document_retrieval_gateway.search',return_value=type('Bundle',(),dict(candidates=[{'doc_id':doc['doc_id']}],trace={'retrieval_status':'complete'},receipt={}))()):
            reconciled=service.reconcile_content_deployment(self.conn,dep,generation=1)
        self.assertEqual(reconciled['status'],'validation_required',reconciled)

    def test_personal_doc_unchanged_separate_system_copy(self):
        metadata=self.knowledge();file,doc=self.existing_document(metadata,personal=True)
        before=fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(doc['doc_id'],))
        dep=self.upload();self.preflight(dep);result=self.install(dep)
        self.assertEqual(result['status'],'indexing',result)
        refs=next(i['target_refs'] for i in result['items'] if i['family']=='uploaded_knowledge')
        self.assertNotEqual(refs['file_id'],file['file_id']);self.assertNotEqual(refs['kb_doc_id'],doc['doc_id'])
        self.assertEqual(before,fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(doc['doc_id'],)))

    def test_reused_original_drift_blocks_reconciler(self):
        metadata=self.knowledge();file,doc=self.existing_document(metadata)
        dep=self.upload();self.preflight(dep);self.install(dep)
        Path(file['stored_path']).write_bytes(b'changed')
        result=service.reconcile_content_deployment(self.conn,dep,generation=1)
        self.assertEqual(result['status'],'install_failed');self.assertEqual(result['error_code'],'general_knowledge_target_file_drift')

    def test_file_landed_db_create_failure_retains_journal_and_retry(self):
        self.payload=self.make_payload(deep=True);self.bundle={'SKILL.md':b'# public exact content'}
        self.knowledge();dep=self.upload();self.preflight(dep)
        from app.services.local_skill_package_service import persist_skill_package_files
        landed=[]
        def persist(pid,files):
            root=persist_skill_package_files(pid,files);landed.append(root);return root
        with patch('app.services.local_skill_package_service.persist_skill_package_files',side_effect=persist),patch('app.services.skill_service.create_skill_version',side_effect=RuntimeError('injected DB save failure')):
            failed=service.install_content_deployment(self.conn,dep,maintenance_confirmed=True)
        self.assertEqual(failed['status'],'install_failed',failed);self.assertTrue(landed[0].is_dir())
        knowledge=next(i for i in failed['items'] if i['family']=='uploaded_knowledge');self.assertTrue(knowledge['target_refs']['kb_doc_id'])
        self.assertFalse(next(i for i in failed['items'] if i['family']=='general_skill')['target_refs'])
        retried=self.install(dep);self.assertEqual(retried['status'],'indexing',retried)
        self.assertEqual(knowledge['target_refs']['kb_doc_id'],next(i for i in retried['items'] if i['family']=='uploaded_knowledge')['target_refs']['kb_doc_id'])

    def test_unvalidated_activation_and_restore_are_rejected(self):
        dep=self.upload();self.preflight(dep);self.install(dep)
        for operation,code in [(service.activate_content_deployment,'activation_state_invalid'),(service.prepare_content_restore_handoff,'restore_handoff_state_invalid')]:
            with self.assertRaisesRegex(ContentReleaseError,code):operation(self.conn,dep)

    def test_file_only_reuse_formal_ensure_enqueued(self):
        metadata=self.knowledge()
        from app.services.upload_service import register_copied_file
        source=self.root/'raw.txt';source.write_bytes(self.documents[0][1][self.documents[0][0]['payload_prefix']+'/original.txt'])
        file=register_copied_file(self.conn,source_path=source,original_name='raw.txt',user_id='pr3-owner',owner_user_id='pr3-owner',
            visibility_scope='system',source_channel='library');self.conn.commit()
        dep=self.upload();self.preflight(dep)
        with patch('app.services.kb_service.enqueue_canonical_ingest') as enqueue,patch('app.services.kb_service._sync_enqueue'):
            result=service.install_content_deployment(self.conn,dep,maintenance_confirmed=True)
        self.assertEqual(result['status'],'indexing',result)
        refs=next(i['target_refs'] for i in result['items'] if i['family']=='uploaded_knowledge')
        self.assertEqual(refs['file_id'],file['file_id']);self.assertTrue(refs['reused'])
        self.assertEqual(enqueue.call_args.kwargs['operation_kind'],'ensure')

    def test_same_hash_metadata_conflict_separate_logical_document(self):
        metadata=self.knowledge();file,doc=self.existing_document(metadata)
        self.conn.execute("UPDATE kb_documents SET doc_title='Other semantic identity' WHERE doc_id=%s",(doc['doc_id'],));self.conn.commit()
        dep=self.upload();self.preflight(dep);result=self.install(dep)
        self.assertEqual(result['status'],'indexing',result)
        refs=next(i['target_refs'] for i in result['items'] if i['family']=='uploaded_knowledge')
        self.assertNotEqual(refs['kb_doc_id'],doc['doc_id'])
        self.assertEqual(fetch_one(self.conn,'SELECT doc_title FROM kb_documents WHERE doc_id=%s',(doc['doc_id'],))['doc_title'],'Other semantic identity')

    def test_same_name_different_code_unmanaged_blocks(self):
        create_skill(self.conn,{**self.payload['skill'],'skill_code':'other_'+uuid.uuid4().hex});self.conn.commit()
        dep=self.upload();result=self.preflight(dep)
        self.assertIn('unmanaged_asset_key_collision',[b['code'] for b in result['blockers']])

    def test_target_ref_pair_mismatch(self):
        dep=self.upload();self.preflight(dep);result=self.install(dep)
        ref=result['items'][0]['target_refs'];ref['skill_id']='wrong-skill'
        self.assertFalse(service._staged_target_refs_exist(self.conn,self.asset,ref))

    def test_partial_commit_reconcile_enqueue_failure_reuses_every_ref(self):
        self.knowledge();dep=self.upload();self.preflight(dep)
        with patch('app.services.kb_service.enqueue_canonical_ingest'),patch('app.services.kb_service._sync_enqueue',side_effect=RuntimeError('lost reconcile receipt')):
            failed=service.install_content_deployment(self.conn,dep,maintenance_confirmed=True)
        self.assertEqual(failed['error_code'],'content_reconcile_enqueue_failed')
        retried=self.install(dep);self.assertEqual(retried['status'],'indexing',retried)
        self.assertEqual([i['target_refs'].get('kb_doc_id') for i in failed['items']],[i['target_refs'].get('kb_doc_id') for i in retried['items']])
        self.assertEqual([i['target_refs'].get('skill_version_id') for i in failed['items']],[i['target_refs'].get('skill_version_id') for i in retried['items']])

    def test_batch_remains_pending_without_source_ids_in_target_config(self):
        self.batch_required=True
        dep=self.upload();pre=self.preflight(dep);self.assertEqual(pre['status'],'preflight_passed',pre)
        result=self.install(dep);self.assertEqual(result['status'],'validation_required',result)
        general=next(i for i in result['items'] if i['family']=='general_skill')
        batch=next(i for i in result['items'] if i['family']=='general_workflow_v2')
        self.assertEqual(batch['target_refs']['install_stage'],'awaiting_single_publish');self.assertNotIn('skill_version_id',batch['target_refs'])
        row=fetch_one(self.conn,'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(general['target_refs']['skill_version_id'],))
        meta=json.loads(row['authoring_meta_json']);self.assertNotIn('table_batch_entry',meta);self.assertNotIn('table_batch_intent',meta)
        service._check_general_target(self.conn,general,general['target_refs'])

    def test_two_logical_bindings_cannot_collapse_into_one_target(self):
        data=('same bytes '+self.target).encode();self.knowledge(data=data);self.knowledge(data=data)
        dep=self.upload();self.preflight(dep);result=self.install(dep)
        self.assertEqual(result['status'],'install_failed',result)
        self.assertEqual(result['error_code'],'general_skill_binding_duplicate_target')
        self.assertFalse(next(i['target_refs'] for i in result['items'] if i['family']=='general_skill'))

    def test_active_run_blocks_upgrade(self):
        self.baseline();self.payload['version']['logic_notes']+=' new'
        from app.core.database import fetch_one as actual_fetch
        def fetch(conn,sql,params=None):
            if "FROM general_runs" in sql:return {'exists':1}
            return actual_fetch(conn,sql,params)
        dep=self.upload(self.archive(based_on=self.base))
        with patch.object(service,'fetch_one',side_effect=fetch):pre=self.preflight(dep,self.backup)
        self.assertIn('general_skill_active_run',[b['code'] for b in pre['blockers']])

    def test_ref_hash_mismatch_while_version_saved_rejected(self):
        dep=self.upload();self.preflight(dep);result=self.install(dep)
        ref=result['items'][0]['target_refs'];ref.update(content_projection_hash=sha256_uri(b'wrong'),install_stage='version_saved')
        self.assertFalse(service._staged_target_refs_exist(self.conn,self.asset,ref))

    def test_knowledge_logical_hash_not_only_transport_hash(self):
        self.knowledge();self.documents[0][0]['content_hash']=sha256_uri(b'false logical hash')
        self.payload['dependencies'][0]['content_hash']=self.documents[0][0]['content_hash']
        dep=self.upload();pre=self.preflight(dep)
        self.assertIn('general_knowledge_content_hash_mismatch',[b['code'] for b in pre['blockers']])
        self.assertEqual(pre['job_generation'],0)

    def test_legacy_managed_knowledge_without_hash_audit_fails_closed(self):
        old=self.baseline(knowledge=True)
        item=next(i for i in old['items'] if i['family']=='uploaded_knowledge')
        refs=item['target_refs'];refs.pop('knowledge_metadata')
        self.conn.execute('UPDATE content_managed_assets SET target_refs_json=%s WHERE target_environment_key=%s AND asset_key=%s',
                          (dumps_json(refs),self.target,item['asset_key']));self.conn.commit()
        dep=self.upload(self.archive(based_on=self.base));pre=self.preflight(dep,self.backup)
        self.assertIn('general_knowledge_managed_metadata_missing',[b['code'] for b in pre['blockers']])
