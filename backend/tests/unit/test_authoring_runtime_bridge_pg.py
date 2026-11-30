"""Serial private-schema PG + private Redis; real session/apply/version owners.

Source descriptors and v2 validators are read-only runtime fixtures, not an
integrated runtime/admission claim. No model transport or business DB access.
"""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4
import redis

from app.core.config import get_settings
from app.services import authoring_form_service as forms, authoring_runtime_bridge as bridge
from app.services import general_authoring_session_service as sessions, general_authoring_service as apply_owner
from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore
from backend.tests.unit import test_authoring_form_pg as base
from backend.tests.unit import test_authoring_light_pg as light_pg
from backend.tests.unit.test_authoring_runtime_bridge import FIX,ROOT,runtime_reference


class BridgePGTests(unittest.TestCase):
    setUpClass=classmethod(base.AuthoringFormPGTests.setUpClass.__func__)
    tearDownClass=classmethod(base.AuthoringFormPGTests.tearDownClass.__func__)
    connection=base.AuthoringFormPGTests.connection
    file=base.AuthoringFormPGTests.file
    path=base.AuthoringFormPGTests.path
    create=light_pg.AuthoringLightPGTests.create
    row=light_pg.AuthoringLightPGTests.row
    confirm=light_pg.AuthoringLightPGTests.confirm
    populated=light_pg.AuthoringLightPGTests.populated
    confirmed=light_pg.AuthoringLightPGTests.confirmed
    complete=light_pg.AuthoringLightPGTests.complete
    edit=light_pg.AuthoringLightPGTests.edit
    confirm_payload=light_pg.AuthoringLightPGTests.confirm_payload

    def client(self,user=None,role='admin'):
        return base.AuthoringFormPGTests.client(self,user,role)

    def setUp(self):
        import app
        self.assertEqual(Path(app.__file__).resolve(),ROOT/'backend/app/__init__.py')
        base.AuthoringFormPGTests.setUp(self)
        self.guards.close()
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.owner,))
        self.guards=ExitStack();self.addCleanup(self.guards.close)
        self.guards.enter_context(runtime_reference())
        self.caps=FIX['capabilities']()
        self.guards.enter_context(patch.object(bridge,'load_capabilities',side_effect=lambda *a,**k:deepcopy(self.caps)))
        self.settings=replace(get_settings(),feature_general_engine=True,feature_general_workflow_v2=True,deep_agent_tool_runtime_enabled=True)
        for module in ('app.core.config','app.services.runtime_capability_catalog_service'):
            self.guards.enter_context(patch(module+'.get_settings',return_value=self.settings))
        for owner in (sessions,apply_owner):self.guards.enter_context(patch.object(owner,'_runtime_model_ready',return_value=True))
        for target in ('app.llm.client.LLMClient.call_structured','app.llm.client.LLMClient.call_structured_exact',
                       'app.services.general_authoring_session_service._resolve_route','app.services.general_authoring_session_service.organize_checks',
                       'app.services.general_authoring_session_service.route_is_available','app.services.general_authoring_session_service.run_turn'):
            self.guards.enter_context(patch(target,side_effect=AssertionError('bridge must never call a creation model')))
        self.store=GeneralAuthoringDraftStore(redis.Redis.from_url(os.environ['REDIS_URL'],decode_responses=True))
        self.synthetic_sample_ids=set()
        self.real_sample_reader=bridge.read_sample
        self.guards.enter_context(patch.object(bridge,'read_sample',side_effect=self.sample))

    def sample(self,conn,*,version_id,source,user_id,is_admin,names=None,selection=None):
        """Only registered synthetic versions replace the private-record reader."""
        if version_id not in self.synthetic_sample_ids:
            return self.real_sample_reader(conn,version_id=version_id,source=source,user_id=user_id,
                is_admin=is_admin,names=names,selection=selection)
        from types import SimpleNamespace
        from app.services.patient_record_snapshots import enumerate_source_rows
        loc=dict(path='logic_notes',start=0,end=1,text_hash='a'*64)
        selection=selection or dict(data_types=source['data_types'],name_field=source['name_field'],source_locator=loc)
        row=dict(id='synthetic-detail',data_type=source['data_types'][0],data_source='synthetic',
            visit_date='2026-01-01',source_order=0,data_json={source['name_field']:'合成样例记录'},decode_status='decoded_object')
        snapshot=dict(manifest=dict(version_id=version_id,parse_run_id='synthetic',snapshot_sha256='synthetic'),
            payload=SimpleNamespace(data=[row]),units=[dict(unit_id='synthetic-unit',full_text='合成原文',
                source=dict(locator=dict(detail_id=row['id'],manifest_sha256='synthetic-manifest')))])
        result=enumerate_source_rows(snapshot,dict(items=[dict(document_id='synthetic:one',unit_ids=['synthetic-unit'])]),dict(selections=[selection]))
        result['sample']=dict(version_id=version_id,encounter_id='synthetic',label='合成样例')
        return result

    def drafted(self,domain='medication'):
        from app.services import authoring_light as light
        d=self.create()
        form=deepcopy(d['form']);form['processing']='encounter' if domain=='medication' else 'material'
        d=self.edit(d,[dict(action='light_material',text='record' if domain=='medication' else 'report')]+[dict(action='core_answer',core_answer=a) for a in FIX['answers'](domain).values()],form=form)
        self.assertEqual(d['processing'],'encounter' if domain=='medication' else 'material')
        for key in light.ORDER:d=self.confirm(d,key)
        return self.complete(d)[0]

    def choices(self,d,domain='medication',source_id=None):
        from app.services import authoring_target_scope as target_owner
        r=self.client().get(self.path(d)+'/bridge');self.assertEqual(r.status_code,200,r.text)
        data=r.json()['data']
        supported={s['id'] for s in data['sources'] if s['target_supported']}
        source_id=source_id or ('orders' if 'orders' in supported and domain=='medication' else
            'results' if 'results' in supported else 'drug_name')
        def advice(conn,checkpoint,capabilities,**kwargs):
            return target_owner.proposal(checkpoint,capabilities,dict(status='suggested',source_id=source_id,
                field_values={},author_quote=bridge.core_answers(checkpoint)['C2']['range'],unsupported_conditions=[],
                nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None))
        with patch.object(target_owner,'make_suggestion',side_effect=advice):
            response=self.client().post(self.path(d)+'/bridge/target-suggestions',json=dict(expected_revision=d['revision'],
                expected_bridge_revision=data['bridge_revision'],request_id=str(uuid4())))
            self.assertEqual(response.status_code,200,response.text)
        data=response.json()['data'];c=data['suggestions']
        # Course-note columns are added by the author when standards are their own rules.
        c['columns']=c['columns'] or [dict(id=bridge.stable_id('column',a['id']),title=a['label']+'相关记载',
            purpose='整理与'+a['label']+'有关的记载、时间和更正。',aspect_ids=[a['id']]) for a in data['aspects']]
        vid=str(uuid4());self.synthetic_sample_ids.add(vid)
        c['target']['sample_version_ids']=[vid]
        c.update(background_source_ids=[s['id'] for s in data['sources'] if s['id'] in ('orders','results')],
            background_mode='all',label_categories=dict(ok='no_concern',issue='issue',manual='manual_required'),object_unit='source_row')
        payload=dict(expected_revision=d['revision'],expected_bridge_revision=data['bridge_revision'],request_id=str(uuid4()),confirmation=c)
        return payload

    def frozen_legacy(self,d,payload):
        """Seed an already-started historical receipt, then use real recovery/apply.

        Legacy creation is closed. This fixture models state persisted before
        that change; it is not a production compatibility switch.
        """
        c=payload['confirmation']
        authored=self.choices(d,source_id=c['target']['source_id'])
        target=authored['confirmation']['target']
        if c['target']['sample_version_ids']:
            target['sample_version_ids']=list(c['target']['sample_version_ids'])
        authored['confirmation']=dict(deepcopy(c),target=target)
        self.save(d,authored);prepared=self.prepare(d)
        with self.connection() as conn:
            row,cp,caps=bridge._owned_context(conn,d['form_draft_id'],user_id=self.owner,is_admin=True)
            compiled=bridge.compile_bridge(cp,c,caps,name=row['form_json']['name'])
            self.assertEqual(sessions.validate_skill_candidate(compiled['candidate'],inherited_bundle=True,canonicalize=True),[])
            state=row['generation_json'];g=state['generations'][-1]
            samples=bridge.validate_samples(conn,c,caps,user_id=self.owner,is_admin=True)
            chash=bridge.digest(bridge.effective_confirmation(c,cp))
            g.update(generation_key=compiled['generation_key'],candidate=compiled['candidate'],confirmation=deepcopy(c),
                confirmation_hash=chash,samples=samples,started=True,
                checks=compiled['candidate']['skill_spec']['output_schema']['result_contract']['checks'],
                checks_review_hash=bridge.digest(dict(checkpoint=compiled['checkpoint_hash'],confirmation=c)),
                prepared_hash=bridge.digest(dict(key=compiled['generation_key'],fixture='already-started-legacy')))
            from app.schemas.authoring_form import AuthoringFormInput
            from app.services import authoring_form_compile_service as compile_owner
            bundle,summary,external=compile_owner.freeze_form_assets(conn,AuthoringFormInput.model_validate(row['form_json']),
                g,compiled['candidate'],previous=None,user_id=self.owner,is_admin=True)
            g.update(bundle_asset_state=bundle,bundle_assets=summary,external_assets=external,
                preview=dict(body=compiled['candidate']['skill_spec']['system_prompt'],
                    bundle_files=compiled['candidate']['skill_spec']['bundle_files']))
            g.pop('target_suggestion',None)
            state['runtime_bridge'].update(confirmation=deepcopy(c),confirmation_hash=chash,samples=samples)
            state['runtime_bridge']['receipts'][payload['request_id']]=dict(payload_hash=bridge.digest(payload),revision=state['runtime_bridge']['revision'])
            from psycopg.types.json import Jsonb
            conn.execute('UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s',(Jsonb(state),d['form_draft_id']))
        return self.client().get(self.path(d)+'/bridge').json()['data']

    def save(self,d,payload,status=200):
        r=self.client().put(self.path(d)+'/bridge',json=payload);self.assertEqual(r.status_code,status,r.text)
        return r.json()['data'] if status==200 else r

    def prepare(self,d,status=200):
        r=self.client().post(self.path(d)+'/prepare',json=dict(expected_revision=d['revision']))
        self.assertEqual(r.status_code,status,r.text)
        return r.json()['data'] if status==200 else r

    def generate(self,d,p,status=None):
        from app.services.authoring_form_compile_service import generate_form
        with self.connection() as conn:
            try:
                return generate_form(conn,form_draft_id=d['form_draft_id'],expected_revision=d['revision'],prepared_hash=p['prepared_hash'],
                    checks_review_hash=p['checks_review_hash'],user_id=self.owner,is_admin=True,store=self.store)
            except sessions.AuthoringError as exc:
                self.fail(str(exc.detail))

    def inspected_capabilities(self):
        from app.services.patient_record_snapshots import authoring_bridge_sources
        caps = authoring_bridge_sources(None, user_id=self.owner, is_admin=True)
        caps['packet_runtime'] = deepcopy(self.caps['packet_runtime'])
        return caps

    def test_single_type_names_preview_and_frozen_version_keep_complete_background(self):
        from types import SimpleNamespace
        from app.services.patient_record_snapshots import enumerate_source_rows
        self.caps = self.inspected_capabilities()
        d = self.drafted(); payload = self.choices(d,source_id='MEDICATION'); vid = str(uuid4())
        payload['confirmation'].update(background_source_ids=['CASE_INFO', 'drug_name'])
        payload['confirmation']['target'].update(source_id='MEDICATION', mode='exact_names',
            exact_names=['合成基础名称'], sample_version_ids=[vid])
        payload['confirmation']['target'].pop('scope_proposal_hash')
        details, units = [], []
        for i, (typ, code, name) in enumerate([
            ('MEDICATION', 'LONGTERM_ORDER', '合成基础名称'),
            ('MEDICATION', 'TEMPORARY_ORDER', '合成基础名称'),
            ('V_MEDICATION', 'LONGTERM_ORDER', '合成基础名称'),
            ('V_MEDICATION', 'LONGTERM_ORDER', '仅按天展开的名称')]):
            did, uid = 'detail-' + str(i), 'unit-' + str(i)
            details.append(dict(id=did, data_type=typ, data_source=code, visit_date='2026-01-01',
                source_order=i, data_json=dict(drug_name=name), decode_status='decoded_object'))
            units.append(dict(unit_id=uid, full_text='合成原文' + str(i),
                source=dict(locator=dict(detail_id=did, manifest_sha256='manifest'))))
        snapshot = dict(manifest=dict(version_id=vid, parse_run_id='synthetic', snapshot_sha256='synthetic'),
            units=units, payload=SimpleNamespace(data=details))
        directory = dict(items=[dict(document_id='structure:one', unit_ids=[u['unit_id'] for u in units])])
        version = dict(encounter_id='synthetic', source_kind='mda_medcase',
            source_metadata_json=dict(directory_types_version='mda-source-types/v3'))
        with patch('app.services.patient_record_access.version', return_value=version), \
             patch('app.services.patient_record_run_context.authorized_version', return_value=(version, {})), \
             patch('app.services.patient_record_runtime_source.snapshot_material', return_value=(snapshot, directory)), \
             patch('app.services.patient_record_report_presentation.record_identity', return_value=dict(label='合成样例')):
            listed = self.client().get(self.path(d) + '/bridge/candidates', params=dict(source_id='MEDICATION', version_id=vid))
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json()['data']['items'], [dict(name='合成基础名称', count=2)])
            bad = deepcopy(payload)
            bad['confirmation']['target']['exact_names'] = ['仅按天展开的名称']
            denied = self.client().post(self.path(d)+'/bridge/preview',json=dict(expected_revision=d['revision'],confirmation=bad['confirmation']))
            self.assertEqual(denied.status_code,422,denied.text)
            self.assertEqual(denied.json()['detail']['code'], 'bridge_name_not_in_sample')
            preview = self.client().post(self.path(d) + '/bridge/preview', json=dict(
                expected_revision=d['revision'], confirmation=payload['confirmation']))
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual({k: preview.json()['data'][k] for k in ('object_count', 'item_count', 'background_count')},
                dict(object_count=2, item_count=4, background_count=2))
            self.frozen_legacy(d, payload)
            prepared = self.prepare(d); result = self.generate(d, prepared)
        with self.connection() as conn:
            baseline = sessions.project_baseline_snapshot(conn, skill_id=result['skill_id'],
                version_id=result['version_id'], user_id=self.owner, is_admin=True)
        spec = baseline['snapshot']['skill_spec']
        self.assertEqual(spec['output_schema']['result_contract'],
            prepared['candidate']['skill_spec']['output_schema']['result_contract'])
        rows = spec['output_schema']['result_contract']['source_rows']
        self.assertEqual([s['data_types'] for s in rows['selections']], [['MEDICATION']])
        self.assertEqual(rows['selections'][0]['name_field'], 'drug_name')
        self.assertEqual([s['data_types'] for s in spec['material_plan']['fact_preparation']['source_sets']],
            [['CASE_INFO'], ['MEDICATION', 'V_MEDICATION']])
        self.assertEqual(spec['background_selection']['mode'], 'all')
        enumerated = enumerate_source_rows(snapshot, directory, rows)
        self.assertEqual(len(enumerated['objects']), 2)
        self.assertEqual({m['data_type'] for o in enumerated['objects'].values() for m in o['members']}, {'MEDICATION'})

    def test_added_source_invalidates_draft_but_keeps_published_version_reopen_and_saved_result(self):
        from app.api.v1 import skill_test
        self.caps = self.inspected_capabilities()
        new_caps = deepcopy(self.caps)
        self.caps['sources'] = [s for s in self.caps['sources'] if s['id'] != 'MEDICATION']
        d = self.drafted(); payload = self.choices(d,source_id='drug_name')
        payload['confirmation']['background_source_ids'] = ['CASE_INFO', 'drug_name']
        saved = self.save(d, payload)
        prepared = self.prepare(d); result = self.generate(d, prepared)
        run_id = self.trial_row(result)
        report = dict(schema_version='synthetic-saved-result/v1', items=[dict(reason='旧结果原文')])
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s', (json.dumps(report), run_id))
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (result['version_id'],))
            frozen = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],)).fetchone()
            old_baseline = sessions.project_baseline_snapshot(conn, skill_id=result['skill_id'],
                version_id=result['version_id'], user_id=self.owner, is_admin=True)
        self.caps = new_caps
        self.assertNotEqual(saved['confirmation']['capabilities_hash'], bridge.capabilities_hash(self.caps))
        data = self.client().get(self.path(d) + '/bridge').json()['data']
        self.assertFalse(data['confirmation_current'])
        self.assertEqual(data['stale_reason'], 'bridge_source_changed')
        self.assertEqual(data['confirmation'], saved['confirmation'])
        self.assertIsNone(data['generation'])
        self.prepare(d, status=409)
        with self.connection() as conn:
            baseline = sessions.project_baseline_snapshot(conn, skill_id=result['skill_id'],
                version_id=result['version_id'], user_id=self.owner, is_admin=True)
            self.assertEqual(baseline, old_baseline)
            reopened = forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=str(uuid4()), user_id=self.owner, is_admin=True)
            self.assertEqual(reopened['form']['authoring_questions'], d['form']['authoring_questions'])
            self.assertEqual(reopened['runtime_bridge']['generations'][0]['apply_result']['version_id'], result['version_id'])
            self.assertIsNone(reopened['authoring_checkpoint'])  # Published versions fork an editable draft.
            self.assertEqual(conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                (result['version_id'],)).fetchone(), frozen)
        client = self.client(); client.app.include_router(skill_test.router, prefix='/api/v1')
        readback = client.get('/api/v1/skill-editor/previews/' + run_id)
        self.assertEqual(readback.status_code, 200, readback.text)
        self.assertEqual(readback.json()['output_object'], report)
        self.assertEqual(readback.json()['skill_version_id'], result['version_id'])
        # Reconfirm current metadata explicitly; keep the original mixed category.
        payload=self.choices(d,source_id='drug_name')
        payload['confirmation']['background_source_ids']=['CASE_INFO','drug_name']
        self.save(d, payload)
        refreshed = self.prepare(d)
        self.assertEqual(refreshed['candidate']['skill_spec']['output_schema']['result_contract']['source_rows']['selections'][0]['data_types'],
            ['MEDICATION', 'V_MEDICATION'])

    def test_two_complete_b1_drafts_apply_reopen_exact_unpublished_declarations(self):
        for domain in ('medication','laboratory'):
            with self.subTest(domain=domain):
                d=self.drafted(domain);payload=self.choices(d,domain);saved=self.save(d,payload)
                self.assertEqual(self.client().get(self.path(d)+'/bridge').json()['data']['confirmation'],saved['confirmation'])
                p=self.prepare(d);result=self.generate(d,p)
                self.assertEqual(result,self.generate(d,p))
                self.assertTrue(result['runtime_bridge']['trial']['endpoint'].endswith('/preview-stream'))
                with self.connection() as conn:
                    version=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(result['version_id'],)).fetchone()
                    self.assertFalse(version['is_published'])
                    self.assertEqual(json.loads(version['output_schema_json'])['result_contract'],p['candidate']['skill_spec']['output_schema']['result_contract'])
                    config=json.loads(version['skill_config_json'])
                    for field in ('packet_runtime','answer_contract','judgement_policy','packet_execution','local_rules'):
                        self.assertEqual(config[field],p['candidate']['skill_spec'][field])
                    baseline=sessions.project_baseline_snapshot(conn,skill_id=result['skill_id'],version_id=result['version_id'],user_id=self.owner,is_admin=True)
                    self.assertEqual(baseline['snapshot']['skill_spec']['output_schema']['result_contract'],p['candidate']['skill_spec']['output_schema']['result_contract'])
                    for field in ('packet_runtime','answer_contract','judgement_policy','packet_execution','local_rules'):
                        self.assertEqual(baseline['snapshot']['skill_spec'][field],config[field])
                    self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(result['skill_id'],)).fetchone()['n'],1)
                    self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE skill_id=%s',(result['skill_id'],)).fetchone()['n'],0)
                    reopened=forms.reopen_version_form(conn,skill_id=result['skill_id'],version_id=result['version_id'],create_request_id=str(uuid4()),user_id=self.owner,is_admin=True)
                    self.assertEqual(reopened['authoring_checkpoint']['checkpoint_id'],d['authoring_checkpoint']['checkpoint_id'])

    def test_new_proposal_defaults_to_full_background_through_save_and_generation(self):
        d=self.drafted()
        data=self.client().get(self.path(d)+'/bridge').json()['data']
        self.assertNotIn('background_mode',data['suggestions'])
        payload=self.choices(d);payload['confirmation'].pop('background_mode')
        saved=self.save(d,payload)
        self.assertNotIn('background_mode',saved['confirmation'])
        self.assertEqual(self.client().get(self.path(d)+'/bridge').json()['data']['confirmation'],saved['confirmation'])
        with self.connection() as conn:
            row=conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',(d['form_draft_id'],)).fetchone()
            self.assertEqual(row['generation_json']['runtime_bridge']['confirmation_hash'],
                bridge.digest(bridge.effective_confirmation(payload['confirmation'],d['authoring_checkpoint'])))
        prepared=self.prepare(d)
        self.assertNotIn('background_selection',prepared['candidate']['skill_spec'])
        result=self.generate(d,prepared)
        with self.connection() as conn:
            version=conn.execute('SELECT skill_config_json FROM skill_versions WHERE skill_version_id=%s',(result['version_id'],)).fetchone()
            self.assertNotIn('background_selection',json.loads(version['skill_config_json']))

    def test_relevant_confirmation_refresh_generation_and_version_baseline_keep_selection(self):
        self.caps['packet_runtime']['background_selection']=dict(thinking='disabled',max_tokens=8192,output_reserve_tokens=8192)
        d=self.drafted();payload=self.choices(d);payload['confirmation']['background_mode']='author_relevant'
        saved=self.save(d,payload)
        self.assertEqual(self.client().get(self.path(d)+'/bridge').json()['data']['confirmation'],saved['confirmation'])
        with self.connection() as conn:
            row=conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',(d['form_draft_id'],)).fetchone()
            state=row['generation_json']['runtime_bridge']
            self.assertEqual(state['confirmation_hash'],bridge.digest(bridge.effective_confirmation(saved['confirmation'],d['authoring_checkpoint'])))
        prepared=self.prepare(d);result=self.generate(d,prepared)
        with self.connection() as conn:
            version=conn.execute('SELECT skill_config_json FROM skill_versions WHERE skill_version_id=%s',(result['version_id'],)).fetchone()
            config=json.loads(version['skill_config_json'])
            self.assertEqual(config['background_selection'],prepared['candidate']['skill_spec']['background_selection'])
            baseline=sessions.project_baseline_snapshot(conn,skill_id=result['skill_id'],version_id=result['version_id'],user_id=self.owner,is_admin=True)
            self.assertEqual(baseline['snapshot']['skill_spec']['background_selection'],config['background_selection'])

    def test_member_generate_exposes_pending_original_gate_then_accepts_five_scoped_proofs(self):
        from app.schemas.runtime_capability_catalog import AcceptanceIndex, LocalAcceptanceScope
        from app.services import runtime_capability_catalog_service as catalog
        from tests.unit.test_runtime_capability_catalog_acceptance import CatalogAcceptanceTests
        fixture = CatalogAcceptanceTests(); fixture.setUp(); self.addCleanup(fixture.doCleanups)
        scope = LocalAcceptanceScope(environment='local_isolated', git_branch='b2/integration-20261110',
            worktree=str(ROOT), pg_database='yxdp2_b2_accept', storage_root='/tmp/synthetic-i3-scope')
        records = [r.model_copy(update={'approval_scope':scope}) if r.entry_ref.variant=='per_check_packet_v2' else r
                   for r in fixture.proofs() if r.binding_ref != 'material.record.original_pages:material_plan']
        pending = [r.model_copy(update={'status':'pending','approved_by':None,'approved_at':None})
                   if r.binding_ref=='material.record.original_pages:per_check_packet/v2' else r for r in records]
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
        member = self.client(role='member')
        for domain in ('medication', 'laboratory'):
            with self.subTest(domain=domain), patch.object(catalog, '_local_approval_context', return_value=scope.model_dump()):
                with patch.object(catalog, '_load_catalog_metadata', return_value=(fixture.policy,
                        AcceptanceIndex(schema_version='runtime_capability_acceptance_v1', records=pending))):
                    d=self.drafted(domain);self.save(d,self.choices(d,domain))
                    p=member.post(self.path(d)+'/prepare',json=dict(expected_revision=d['revision']))
                    self.assertEqual(p.status_code,200,p.text)
                    prepared=p.json()['data']
                    payload={k:prepared[k] for k in ('prepared_hash','checks_review_hash')}
                    response=member.post(self.path(d)+'/generate',json=dict(payload,expected_revision=d['revision']))
                    self.assertEqual(response.status_code,422,response.text)
                    self.assertEqual(response.json()['detail'],dict(code='candidate_invalid',
                        blocking=['material_block_unavailable:record.original_pages']))
                    self.assertEqual(member.get(self.path(d)+'/bridge').json()['data']['confirmation']['target']['source_id'],
                        'orders' if domain=='medication' else 'results')
                with patch.object(catalog, '_load_catalog_metadata', return_value=(fixture.policy,
                        AcceptanceIndex(schema_version='runtime_capability_acceptance_v1', records=records))):
                    p=member.post(self.path(d)+'/prepare',json=dict(expected_revision=d['revision']))
                    self.assertEqual(p.status_code,200,p.text)
                    payload={k:p.json()['data'][k] for k in ('prepared_hash','checks_review_hash')}
                    response=member.post(self.path(d)+'/generate',json=dict(payload,expected_revision=d['revision']))
                    self.assertEqual(response.status_code,200,response.text)
                    version_id=response.json()['data']['version_id']
                    with self.connection() as conn:
                        v=conn.execute('SELECT skill_config_json,is_published FROM skill_versions WHERE skill_version_id=%s',(version_id,)).fetchone()
                        self.assertEqual(json.loads(v['skill_config_json'])['packet_execution']['mode'],'per_check_packet/v2')
                        self.assertFalse(v['is_published'])
                        self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE skill_version_id=%s',(version_id,)).fetchone()['n'],0)

    def test_cas_duplicate_conflict_incomplete_and_cross_owner(self):
        d=self.drafted();payload=self.choices(d)
        first=self.save(d,payload);self.assertEqual(first,self.save(d,payload))
        changed=deepcopy(payload);changed['confirmation']['columns']=[]
        self.save(d,changed,status=409)
        stale={**payload,'request_id':str(uuid4())};self.save(d,stale,status=409)
        incomplete=deepcopy(payload);incomplete.update(expected_bridge_revision=first['bridge_revision'],request_id=str(uuid4()))
        incomplete['confirmation']['label_categories']={}
        self.save(d,incomplete);self.prepare(d,status=422)
        for role in ('member','admin'):
            r=self.client(self.other,role).get(self.path(d)+'/bridge');self.assertEqual(r.status_code,404,r.text)

    def test_effective_edit_invalidates_new_generation_keeps_saved_version(self):
        d=self.drafted();payload=self.choices(d);self.save(d,payload);p=self.prepare(d);result=self.generate(d,p)
        a=deepcopy(self.row(d,'C2')['core_answer']);a['range']='作者明确修改了要检查的范围。'
        edited=self.edit(d,[dict(action='core_answer',core_answer=a)])
        self.prepare(edited,status=409)
        with self.assertRaises(forms.AuthoringFormError):self.generate(edited,p)
        with self.connection() as conn:
            version=conn.execute('SELECT skill_config_json FROM skill_versions WHERE skill_version_id=%s',(result['version_id'],)).fetchone()
            self.assertEqual(json.loads(version['skill_config_json'])['answer_contract'],p['candidate']['skill_spec']['answer_contract'])
        edited=self.confirm(edited,'C2');edited=self.confirm(edited,'C3')
        # Only invalidated questions need confirmation; complete supports bridge history.
        for q in edited['questionnaire']['core_questions']:
            if q['status'] not in ('confirmed','confirmed_not_applicable'):edited=self.confirm(edited,q['key'])
        edited,_=self.complete(edited)
        self.assertNotEqual(edited['authoring_checkpoint']['checkpoint_id'],d['authoring_checkpoint']['checkpoint_id'])
        new=self.choices(edited);self.save(edited,new);p2=self.prepare(edited);r2=self.generate(edited,p2)
        self.assertEqual(result['skill_id'],r2['skill_id']);self.assertNotEqual(result['version_id'],r2['version_id'])

    def test_name_acl_and_source_change_rechecked_before_duplicate_generation(self):
        d=self.drafted();payload=self.choices(d);vid=str(uuid4())
        payload['confirmation']['target']['sample_version_ids']=[vid]
        rows=dict(identity=dict(version_id=vid,hash='one'),all_rows=[dict(data_type='SYNTHETIC_ORDER',raw_fields=dict(name='样例名称'),verified=True)],
            decisions=[dict(row_id='synthetic-row',data_type='SYNTHETIC_ORDER',status='included',reason='exact_selection')],
            sample=dict(version_id=vid,encounter_id='synthetic',label='合成样例'))
        with patch.object(bridge,'read_sample',return_value=rows):
            self.save(d,payload);p=self.prepare(d);result=self.generate(d,p)
        with patch.object(bridge,'read_sample',side_effect=forms.AuthoringFormError('sample_access_denied',404)):
            with self.assertRaises(forms.AuthoringFormError):self.generate(d,p)
            self.save(d,payload,status=404)
        with patch.object(bridge,'read_sample',return_value={**rows,'identity':dict(version_id=vid,hash='changed')}):
            with self.assertRaises(forms.AuthoringFormError):self.generate(d,p)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(result['skill_id'],)).fetchone()['n'],1)

    def test_committed_version_recovers_after_lost_final_receipt_and_redis_expiry(self):
        from app.services import authoring_form_compile_service as owner
        d=self.drafted();self.save(d,self.choices(d));p=self.prepare(d)
        original=owner._persist
        def lose_receipt(conn,**kwargs):
            if kwargs['generation'].get('apply_result'):
                raise ConnectionError('synthetic lost response after commit')
            return original(conn,**kwargs)
        with patch.object(owner,'_persist',side_effect=lose_receipt),self.assertRaises(ConnectionError):self.generate(d,p)
        reopened=self.client().get(self.path(d)).json()['data']
        recovered=reopened['runtime_bridge']['generation']['apply_result']
        self.assertIsNotNone(recovered)
        with self.connection() as conn:
            g=conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',(d['form_draft_id'],)).fetchone()['generation_json']['generations'][0]
            self.store._redis().delete(self.store.session_key(g['session_id']))
        result=self.generate(d,p)
        self.assertEqual(result['version_id'],recovered['version_id'])
        with self.connection() as conn:self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(result['skill_id'],)).fetchone()['n'],1)

    def _remove_pending_bridge_job(self, draft_id):
        with self.connection() as conn:
            conn.execute("""UPDATE authoring_form_drafts
                SET generation_json = generation_json - 'bridge_generation_job'
                WHERE form_draft_id=%s AND owner_user_id=%s
                  AND generation_json #>> '{bridge_generation_job,status}' IN ('queued', 'running')""",
                (draft_id, self.owner))

    @contextmanager
    def _bridge_jobs_for(self, draft_id):
        from app.services import authoring_bridge_generation_service as jobs
        pending_jobs = jobs.pending_jobs

        def own_pending_jobs():
            return [row for row in pending_jobs()
                    if str(row['form_draft_id']) == draft_id and row['owner_user_id'] == self.owner]

        with patch.object(jobs, 'get_conn', self.connection), patch.object(jobs, 'pending_jobs', own_pending_jobs):
            yield jobs

    def test_generation_requests_rejoin_activity_and_read_committed_version(self):
        import asyncio
        from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
        from threading import Event

        from arq import create_pool
        from arq.constants import job_key_prefix
        from arq.worker import Worker
        from app.services.sandbox_arq_utils import get_arq_redis_settings

        d = self.drafted()
        draft_id = d['form_draft_id']
        self.addCleanup(self._remove_pending_bridge_job, draft_id)
        saved = self.save(d, self.choices(d))
        path = self.path(d) + '/bridge/generation'
        payload = dict(expected_revision=d['revision'], expected_bridge_revision=saved['bridge_revision'])
        self.assertIsNone(self.client().get(path).json().get('data'))
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: self.client().post(path, json=payload), range(2)))
        for response in responses:
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()['data'], {'status': 'queued', 'source_revision': d['revision']})
        self.assertEqual(self.client().get(path).json()['data']['status'], 'queued')
        self.assertEqual(self.client(user=self.other).get(path).status_code, 404)

        from app.services import authoring_form_compile_service as compiler
        with self._bridge_jobs_for(draft_id) as jobs:
            pending = jobs.pending_jobs()
            self.assertEqual(len(pending), 1)
            job_id = pending[0]['job_id']
            arq_job_id = 'authoring-bridge:' + job_id
            queue_name = 'test-queue:' + arq_job_id
            original = compiler._persist
            prepare = bridge.prepare_bridge
            entered_prepare = Future()
            resume = Event()
            timeout = 60

            async def consume():
                pool = await create_pool(get_arq_redis_settings(), default_queue_name=queue_name)
                worker = Worker([jobs.run_authoring_bridge_generation], redis_pool=pool, burst=True,
                    queue_name=queue_name, poll_delay=.01, handle_signals=False, keep_result=0)
                try:
                    await jobs.dispatch_authoring_bridge_generations({'redis': pool})
                    await jobs.dispatch_authoring_bridge_generations({'redis': pool})
                    self.assertEqual(await pool.zrange(queue_name, 0, -1), [arq_job_id.encode()])
                    await worker.async_run()
                    self.assertEqual(worker.jobs_complete, 1)
                finally:
                    try:
                        await pool.delete(queue_name, job_key_prefix + arq_job_id)
                    finally:
                        await worker.close()

            def wait_in_prepare(conn, **kwargs):
                entered_prepare.set_result(None)  # The draft row lock is held until resume.
                self.assertTrue(resume.wait(4 * timeout), 'test did not release bridge preparation')
                return prepare(conn, **kwargs)

            def lose_receipt(conn, **kwargs):
                if kwargs['generation'].get('apply_result'):
                    raise ConnectionError('synthetic disconnect after formal version commit')
                return original(conn, **kwargs)

            with patch.object(compiler, '_persist', side_effect=lose_receipt), patch.object(bridge, 'prepare_bridge', side_effect=wait_in_prepare), ThreadPoolExecutor(max_workers=2) as pool:
                worker = pool.submit(lambda: asyncio.run(consume()))
                try:
                    done, _ = wait((entered_prepare, worker), timeout=timeout, return_when=FIRST_COMPLETED)
                    if worker in done:
                        worker.result()
                    self.assertIn(entered_prepare, done, 'bridge worker did not enter preparation')
                    status = pool.submit(lambda: self.client().get(path)).result(timeout=timeout)
                    self.assertEqual(status.json()['data']['phase'], 'preparing')
                    repeated = pool.submit(lambda: self.client().post(path, json=payload)).result(timeout=timeout)
                    self.assertEqual(repeated.json()['data'], status.json()['data'])
                    pool.submit(jobs.execute_job, draft_id, job_id, self.owner).result(timeout=timeout)
                    self.assertEqual(bridge.prepare_bridge.call_count, 1)
                finally:
                    resume.set()
                worker.result(timeout=timeout)
            self.assertEqual(jobs.pending_jobs(), [])
        with patch.object(bridge, 'prepare_bridge', side_effect=AssertionError('completed result must not prepare again')):
            completed = self.client().get(path).json()['data']
            self.assertEqual(completed['status'], 'succeeded')
            retry = self.client().post(path, json=payload)
            self.assertEqual(retry.status_code, 202, retry.text)
            self.assertEqual(retry.json()['data'], completed)
        result = completed['apply_result']
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',
                (result['skill_id'],)).fetchone()['n'], 1)

    def test_queued_bridge_generation_never_uses_choices_changed_before_worker_claim(self):
        d = self.drafted()
        draft_id = d['form_draft_id']
        self.addCleanup(self._remove_pending_bridge_job, draft_id)
        payload = self.choices(d)
        saved = self.save(d, payload)
        path = self.path(d) + '/bridge/generation'
        request = dict(expected_revision=d['revision'], expected_bridge_revision=saved['bridge_revision'])
        self.assertEqual(self.client().post(path, json=request).status_code, 202)
        payload.update(expected_bridge_revision=saved['bridge_revision'], request_id=str(uuid4()))
        payload['confirmation']['label_categories'] = {}
        changed = self.save(d, payload)
        request['expected_bridge_revision'] = changed['bridge_revision']
        response = self.client().post(path, json=request)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()['detail']['code'], 'bridge_other_generation_pending')
        self.assertIsNone(self.client().get(path).json()['data'])
        with self._bridge_jobs_for(draft_id) as jobs, patch.object(bridge, 'prepare_bridge') as prepare:
            pending = jobs.pending_jobs()
            self.assertEqual(len(pending), 1)
            jobs.execute_job(draft_id, pending[0]['job_id'], self.owner)
            prepare.assert_not_called()
            self.assertEqual(jobs.pending_jobs(), [])

    def test_pending_optional_writing_keeps_generation_and_double_complete_does_not_duplicate(self):
        d = self.drafted()
        draft_id = d['form_draft_id']
        self.addCleanup(self._remove_pending_bridge_job, draft_id)
        self.save(d, self.choices(d))
        result = self.generate(d, self.prepare(d))
        edited=self.edit(d,[dict(action='supplement',topic='T2',text='还没有采用的可选新写法。')])
        self.assertEqual(edited['authoring_checkpoint']['checkpoint_id'],d['authoring_checkpoint']['checkpoint_id'])
        path = self.path(edited) + '/bridge/generation'
        payload = dict(expected_revision=edited['revision'], expected_bridge_revision=edited['runtime_bridge']['bridge_revision'])
        self.assertEqual(self.client().post(path, json=payload).json()['data']['status'], 'queued')
        with self._bridge_jobs_for(draft_id) as jobs:
            pending = jobs.pending_jobs()
            self.assertEqual(len(pending), 1)
            jobs.execute_job(draft_id, pending[0]['job_id'], self.owner)
            self.assertEqual(jobs.pending_jobs(), [])
        recovered = self.client().get(path).json()['data']
        self.assertEqual(recovered['status'], 'succeeded')
        self.assertEqual(recovered['apply_result']['version_id'], result['version_id'])
        self.assertEqual(self.client().post(path, json=payload).json()['data'], recovered)
        repeated=self.generate(edited,self.prepare(edited))
        self.assertEqual(repeated['version_id'],result['version_id'])
        completed,_=self.complete(edited)
        again=self.generate(completed,self.prepare(completed))
        self.assertEqual(again['version_id'],result['version_id'])

    def test_real_reference_withdrawal_and_ambiguous_use_guard(self):
        fid=self.file(formal=True);a=FIX['answers']('medication')
        a['C3']['standards'][0].update(mode='combined',parts=['reference','own'],file_ids=[fid])
        d=self.complete(self.confirmed(basis=[fid],answers=a))[0]
        payload=self.choices(d);saved=self.save(d,payload);self.prepare(d,status=422)
        payload.update(expected_bridge_revision=saved['bridge_revision'],request_id=str(uuid4()))
        payload['confirmation']['reference_roles']=[dict(aspect_id='aspect:0',file_id=fid,role='supplement')]
        self.save(d,payload);p=self.prepare(d);result=self.generate(d,p)
        self.assertTrue(p['notices'])
        with self.connection() as conn:conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s",(fid,))
        with self.assertRaises(forms.AuthoringFormError):self.generate(d,p)
        with self.connection() as conn:self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(result['skill_id'],)).fetchone()['n'],1)

    def test_reference_scope_save_reload_two_versions_and_reconfirmation_on_drift(self):
        from app.services import authoring_reference_scope as reference_owner
        from tests.unit.test_authoring_reference_scope import proposal_fixture
        fid=self.file(formal=True);a=FIX['answers']('medication')
        a['C3']['standards'][0].update(mode='combined',parts=['reference','own'],file_ids=[fid])
        d=self.complete(self.confirmed(basis=[fid],answers=a))[0]
        with self.connection() as conn:
            doc=conn.execute('SELECT doc_id FROM kb_documents WHERE source_file_id=%s',(fid,)).fetchone()['doc_id']
        proposal=proposal_fixture(fid,doc)
        with patch.object(reference_owner,'propose',side_effect=lambda *args,**kwargs:deepcopy(proposal)):
            payload=self.choices(d)
            payload['confirmation']['reference_roles']=[dict(aspect_id='aspect:0',file_id=fid,role='standard')]
            saved=self.save(d,payload)
            self.assertEqual(saved['confirmation']['reference_scope'],payload['confirmation']['reference_scope'])
            reopened=self.client().get(self.path(d)+'/bridge').json()['data']
            self.assertEqual(reopened['confirmation'],saved['confirmation'])
            first=self.generate(d,self.prepare(d))
            with self.connection() as conn:
                original=conn.execute('SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',(first['version_id'],)).fetchone()['output_schema_json']
            payload.update(expected_bridge_revision=saved['bridge_revision'],request_id=str(uuid4()))
            payload['confirmation']['reference_scope']['selected_ids'].append(proposal['entries'][1]['id'])
            payload['confirmation']['reference_scope']['by_aspect']['aspect:0'].append(proposal['entries'][1]['id'])
            saved=self.save(d,payload)
            second=self.generate(d,self.prepare(d))
            self.assertNotEqual(first['version_id'],second['version_id'])
            with self.connection() as conn:
                self.assertEqual(conn.execute('SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',(first['version_id'],)).fetchone()['output_schema_json'],original)
                newer=json.loads(conn.execute('SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',(second['version_id'],)).fetchone()['output_schema_json'])
            old=json.loads(original)['result_contract']['checks'][0]['references'][0]['confirmed_scope']
            new=newer['result_contract']['checks'][0]['references'][0]['confirmed_scope']
            self.assertNotEqual(old['scope_hash'],new['scope_hash'])
            proposal['proposal_hash']='e'*64
            stale=self.client().get(self.path(d)+'/bridge').json()['data']
            self.assertFalse(stale['confirmation_current'])
            self.assertEqual(stale['stale_reason'],'bridge_reference_scope_changed')
            payload.update(expected_bridge_revision=saved['bridge_revision'],request_id=str(uuid4()))
            response=self.save(d,payload,status=409)
            self.assertIn('重新确认',response.text)
            self.prepare(d,status=409)

    def test_reference_suggestions_are_explicit_cached_saved_and_version_bound(self):
        from app.services import authoring_reference_scope as owner
        from tests.unit.test_authoring_reference_scope import proposal_fixture
        fid=self.file(formal=True);answers=FIX['answers']('medication')
        answers['C3']['standards'][0].update(mode='combined',parts=['reference','own'],file_ids=[fid])
        d=self.complete(self.confirmed(basis=[fid],answers=answers))[0]
        with self.connection() as conn:
            doc=conn.execute('SELECT doc_id FROM kb_documents WHERE source_file_id=%s',(fid,)).fetchone()['doc_id']
        catalog=proposal_fixture(fid,doc)
        result=dict(schema_version=owner.ALGORITHM,catalog_hash=catalog['catalog_hash'],aspects=deepcopy(catalog['aspects']),model_calls=1)
        result['aspects'][0]['possible']=[dict(id=catalog['entries'][1]['id'],reason='需作者核对',dependency='exception')]
        result['hash']=owner.digest(result)
        catalog.update(status='not_suggested',selected_ids=[],aspect_files={'aspect:0':[fid],'aspect:1':[]})
        catalog.pop('aspects')
        with patch.object(owner,'propose',side_effect=lambda *a,**k:deepcopy(catalog)), \
             patch.object(owner,'make_suggestions',return_value=result) as suggest:
            data=self.client().get(self.path(d)+'/bridge').json()['data']
            self.assertEqual(data['reference_scope_proposal']['status'],'not_suggested')
            self.assertNotIn('reference_scope',data['suggestions']);suggest.assert_not_called()
            payload=dict(expected_revision=d['revision'],expected_bridge_revision=data['bridge_revision'],request_id=str(uuid4()))
            url=self.path(d)+'/bridge/reference-suggestions'
            self.assertEqual(self.client(user=self.other).post(url,json=payload).status_code,404)
            bad={**payload,'expected_bridge_revision':data['bridge_revision']+1}
            self.assertEqual(self.client().post(url,json=bad).status_code,409);suggest.assert_not_called()
            response=self.client().post(url,json=payload);self.assertEqual(response.status_code,200,response.text)
            suggested=response.json()['data'];self.assertEqual(suggest.call_count,1)
            self.assertEqual(suggested['reference_scope_proposal']['status'],'suggested')
            self.assertEqual(suggested['suggestions']['reference_scope']['selected_ids'],[catalog['entries'][0]['id']])
            # Lost-response retries (even with the old bridge revision) reuse the exact result.
            again=self.client().post(url,json=payload);self.assertEqual(again.status_code,200,again.text)
            self.assertEqual(again.json()['data']['reference_scope_proposal'],suggested['reference_scope_proposal'])
            self.assertEqual(suggest.call_count,1)
            choices=self.choices(d);choices['confirmation']['reference_roles']=[dict(aspect_id='aspect:0',file_id=fid,role='standard')]
            saved=self.save(d,choices);generated=self.generate(d,self.prepare(d))
            self.assertEqual(self.client().get(self.path(d)+'/bridge').json()['data']['confirmation'],saved['confirmation'])
            self.assertEqual(suggest.call_count,1)
            with self.connection() as conn:
                row=conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',(d['form_draft_id'],)).fetchone()
                state=row['generation_json'];state=json.loads(state) if isinstance(state,str) else state
                frozen=next(g for g in state['generations'] if (g.get('apply_result') or {}).get('version_id')==generated['version_id'])
                self.assertEqual(frozen['reference_suggestion'],result)
            catalog.update(catalog_hash='f'*64,proposal_hash='f'*64)
            changed=self.client().get(self.path(d)+'/bridge').json()['data']
            self.assertEqual(changed['reference_scope_proposal']['status'],'outdated')
            self.assertFalse(changed['confirmation_current']);self.prepare(d,status=409)
            self.assertEqual(suggest.call_count,1)
            with patch.object(owner,'propose',side_effect=ValueError('reference_scope_reconfirmation_required')):
                unavailable=self.client().post(url,json={**payload,'expected_bridge_revision':saved['bridge_revision']})
                self.assertEqual(unavailable.status_code,409,unavailable.text)
                self.assertIn('重新查看原文',unavailable.text);self.assertEqual(suggest.call_count,1)

    def test_saved_version_preview_dispatches_exact_version_and_rejects_other_owner(self):
        from app.api.v1 import skill_test
        from unittest.mock import AsyncMock
        d=self.drafted('laboratory');self.save(d,self.choices(d,'laboratory'));result=self.generate(d,self.prepare(d))
        async def events():
            yield 'data: [DONE]\n\n'
        boundary=AsyncMock(return_value=('synthetic-preview',events()))
        client=self.client();client.app.include_router(skill_test.router,prefix='/api/v1')
        payload=dict(inputs=dict(encounter=dict(encounter_id='synthetic-encounter',version_id='synthetic-record-version')))
        with patch('app.services.skill_run_service.stream_skill_run',boundary):
            response=client.post(result['runtime_bridge']['trial']['endpoint'],json=payload)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(boundary.call_args.args[2]['skill_version_id'],result['version_id'])
            self.assertEqual(boundary.call_args.kwargs['inputs'],payload['inputs'])
            self.assertEqual(boundary.call_args.kwargs['run_purpose'],'studio_eval')
            other=self.client(self.other,'member');other.app.include_router(skill_test.router,prefix='/api/v1')
            denied=other.post(result['runtime_bridge']['trial']['endpoint'],json=payload)
            self.assertEqual(denied.status_code,404,denied.text)
            self.assertEqual(boundary.call_count,1)

    def test_real_enumerator_candidates_preview_unknown_rows_and_exact_names(self):
        from types import SimpleNamespace
        d=self.drafted();payload=self.choices(d);vid=str(uuid4())
        details=[];units=[]
        for i,(typ,fields) in enumerate([('SYNTHETIC_ORDER',dict(name='名称甲')),('SYNTHETIC_ORDER',dict(name='名称甲')),('SYNTHETIC_ORDER',dict(name='名称乙')),('SYNTHETIC_ORDER',dict(other='缺名称')),('SYNTHETIC_RESULT',dict(item='背景项目'))]):
            did='detail-'+str(i);uid='unit-'+str(i)
            details.append(dict(id=did,data_type=typ,data_source='synthetic',visit_date='2026-01-01',source_order=i,data_json=fields,decode_status='decoded_object'))
            units.append(dict(unit_id=uid,full_text='合成原文'+str(i),source=dict(locator=dict(detail_id=did,manifest_sha256='manifest'))))
        snapshot=dict(manifest=dict(version_id=vid,parse_run_id='synthetic-parse',snapshot_sha256='synthetic-hash'),units=units,payload=SimpleNamespace(data=details))
        directory=dict(items=[dict(document_id='structure:one',unit_ids=[u['unit_id'] for u in units])])
        version=dict(encounter_id='synthetic-encounter',source_kind='mda_medcase')
        with patch('app.services.patient_record_access.version',return_value=version),patch('app.services.patient_record_run_context.authorized_version',return_value=(version,{})),patch('app.services.patient_record_runtime_source.snapshot_material',return_value=(snapshot,directory)):
            listed=self.client().get(self.path(d)+'/bridge/candidates',params=dict(source_id='orders',version_id=vid,search='名称甲',page_size=1))
            self.assertEqual(listed.status_code,200,listed.text)
            self.assertEqual(listed.json()['data']['items'],[dict(name='名称甲',count=2)])
            self.assertEqual(listed.json()['data']['unknown_rows'],1)
            payload['confirmation']['target'].update(mode='exact_names',exact_names=['名称甲'],sample_version_ids=[vid])
            payload['confirmation']['target'].pop('scope_proposal_hash')
            preview=self.client().post(self.path(d)+'/bridge/preview',json=dict(expected_revision=d['revision'],confirmation=payload['confirmation']))
            self.assertEqual(preview.status_code,200,preview.text)
            self.assertEqual({k:preview.json()['data'][k] for k in ('object_count','check_count','item_count','background_count','unknown_count')},dict(object_count=3,check_count=2,item_count=6,background_count=2,unknown_count=1))
            self.assertEqual([o['background_count'] for o in preview.json()['data']['objects']],[4,4,4])
            historical=self.frozen_legacy(d,payload)
            # The literal variant did not occur in the sample; no fuzzy expansion.
            bad=deepcopy(payload);bad.update(expected_bridge_revision=historical['bridge_revision'],request_id=str(uuid4()));bad['confirmation']['target']['exact_names']=['名称甲的别名']
            self.save(d,bad,status=422)
        denied=self.client().get(self.path(d)+'/bridge/candidates',params=dict(source_id='orders',version_id=str(uuid4())))
        self.assertEqual(denied.status_code,404,denied.text)

    def test_forged_or_stripped_questionnaire_provenance_does_not_open_sessions(self):
        d=self.drafted()
        base=dict(object_type='skill',operation='create',request_id=str(uuid4()))
        for source in (dict(form_draft_id=d['form_draft_id'],confirmed=True),dict(form_draft_id=d['form_draft_id'],confirmed=True,runtime_bridge=dict(schema_version=bridge.VERSION,generation_key='forged'))):
            with self.connection() as conn,self.assertRaises(forms.AuthoringFormError):
                sessions.create_session(conn,payload=base,user_id=self.owner,is_admin=True,form_source=source,form_session_id='forged',store=self.store)
        self.assertIn(self.client().put(self.path(d)+'/assist/trial-rounds',json={}).status_code,(404,405,409))  # retired route (batch 3)
        legacy=self.client().post(self.path(d)+'/prepare',json=dict(expected_revision=d['revision'],retry_checks=True))
        self.assertEqual(legacy.status_code,422,legacy.text)

    def test_runtime_readiness_and_missing_approved_profile_cannot_be_bypassed(self):
        d=self.drafted();self.save(d,self.choices(d));p=self.prepare(d)
        with patch.object(apply_owner,'_runtime_model_ready',return_value=False),self.connection() as conn:
            from app.services.authoring_form_compile_service import generate_form
            with self.assertRaises(sessions.AuthoringError):
                generate_form(conn,form_draft_id=d['form_draft_id'],expected_revision=d['revision'],prepared_hash=p['prepared_hash'],checks_review_hash=p['checks_review_hash'],user_id=self.owner,is_admin=True,store=self.store)
        with self.connection() as conn:self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions v JOIN skills s ON s.skill_id=v.skill_id WHERE s.owner_user_id=%s',(self.owner,)).fetchone()['n'],0)
        self.assertTrue(self.generate(d,p)['version_id'])
        self.caps['packet_runtime']=None
        other=self.drafted('laboratory');self.save(other,self.choices(other,'laboratory'));response=self.prepare(other,status=503)
        self.assertEqual(response.json()['detail']['code'],'bridge_runtime_profile_unavailable')

    def test_retry_old_failed_confirmation_after_another_success_revises_one_skill(self):
        from app.services.authoring_form_compile_service import generate_form
        d=self.drafted();a=self.choices(d);saved=self.save(d,a);p=self.prepare(d)
        with patch.object(apply_owner,'_runtime_model_ready',return_value=False),self.connection() as conn,self.assertRaises(sessions.AuthoringError):
            generate_form(conn,form_draft_id=d['form_draft_id'],expected_revision=d['revision'],prepared_hash=p['prepared_hash'],checks_review_hash=p['checks_review_hash'],user_id=self.owner,is_admin=True,store=self.store)
        b=deepcopy(a);b.update(expected_bridge_revision=saved['bridge_revision'],request_id=str(uuid4()));b['confirmation']['columns']=[]
        saved_b=self.save(d,b);first=self.generate(d,self.prepare(d))
        a.update(expected_bridge_revision=saved_b['bridge_revision'],request_id=str(uuid4()))
        self.save(d,a);second=self.generate(d,self.prepare(d))
        self.assertEqual(first['skill_id'],second['skill_id']);self.assertNotEqual(first['version_id'],second['version_id'])
        self.assertEqual(self.generate(d,self.prepare(d))['version_id'],second['version_id'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skills WHERE owner_user_id=%s',(self.owner,)).fetchone()['n'],1)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(first['skill_id'],)).fetchone()['n'],2)

    def test_stale_capabilities_get_new_suggestions_and_preserve_old_confirmation(self):
        d=self.drafted();payload=self.choices(d);saved=self.save(d,payload)
        self.caps['narrative_scope']['document_types']=['新核定的病程类别']
        response=self.client().get(self.path(d)+'/bridge');self.assertEqual(response.status_code,200,response.text)
        data=response.json()['data'];self.assertFalse(data['confirmation_current'])
        self.assertEqual(data['confirmation'],saved['confirmation'])
        self.assertNotEqual(data['suggestions']['capabilities_hash'],data['confirmation']['capabilities_hash'])
        self.assertIsNone(data['generation'])
        changed=self.client().get(self.path(d)+'/bridge',params=dict(source_id='results')).json()['data']
        self.assertEqual(changed['suggestions']['target']['source_id'],'results')
        self.assertEqual(changed['confirmation'],saved['confirmation'])

    def trial_row(self,result,*,user=None,purpose='studio_eval',created='2026-11-09T00:00:00Z'):
        run_id=str(uuid4())
        with self.connection() as conn:
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,run_purpose)
                VALUES(%s,%s,%s,%s,'synthetic input','success',%s,%s)''',(run_id,result['skill_id'],result['version_id'],user or self.owner,created,purpose))
        return run_id

    def test_version_history_and_trial_recovery_are_bound_to_exact_saved_generation(self):
        d=self.drafted();a=self.choices(d);state=self.save(d,a);p=self.prepare(d);first=self.generate(d,p)
        b=deepcopy(a);b.update(expected_bridge_revision=state['bridge_revision'],request_id=str(uuid4()));b['confirmation']['columns']=[]
        self.save(d,b);second=self.generate(d,self.prepare(d))
        self.assertEqual((first['version_number'],second['version_number']),(1,2))
        one=self.trial_row(first,created='2026-11-09T01:00:00Z');two=self.trial_row(first,created='2026-11-09T02:00:00Z')
        # Persisted runs are discoverable even when the stream disconnected before PUT.
        current=self.client().get(self.path(d)).json()['data']
        histories={g['version_number']:g for g in current['runtime_bridge']['generations']}
        self.assertEqual(histories[1]['preview_run_ids'],[one,two]);self.assertEqual(histories[1]['preview_run_id'],two)
        self.assertEqual(histories[1]['confirmation'],a['confirmation'])
        self.assertEqual(len(histories[1]['summary']['columns']),2);self.assertEqual(histories[2]['summary']['columns'],[])
        self.assertTrue(histories[1]['created_at']);self.assertTrue(histories[2]['current'])
        response=self.client().put(self.path(d),json=dict(expected_revision=d['revision'],form=current['form'],preview_run_id=one))
        self.assertEqual(response.status_code,200,response.text)
        with self.connection() as conn:
            stored=conn.execute('SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',(d['form_draft_id'],)).fetchone()['generation_json']
            target=next(g for g in stored['generations'] if g.get('apply_result',{}).get('version_id')==first['version_id'])
            self.assertIn(one,target['preview_run_ids'])
        for invalid in (self.trial_row(first,user=self.other),self.trial_row(first,purpose='production_review')):
            denied=self.client().put(self.path(d),json=dict(expected_revision=d['revision'],form=current['form'],preview_run_id=invalid))
            self.assertEqual(denied.status_code,422,denied.text)
        with patch('app.services.patient_record_run_access.bound_run_read_access',return_value=(True,'access_denied')):
            denied=self.client().put(self.path(d),json=dict(expected_revision=d['revision'],form=current['form'],preview_run_id=one))
            self.assertEqual(denied.status_code,403,denied.text)

    def test_all_retained_names_survive_refresh_but_never_filter_or_create_a_version(self):
        d=self.drafted();a=self.choices(d)
        a['confirmation']['target'].update(mode='all',exact_names=['未启用的旧名称'],sample_version_ids=[])
        a['confirmation']['target'].pop('scope_proposal_hash')
        state=self.frozen_legacy(d,a);p=self.prepare(d);first=self.generate(d,p)
        self.assertEqual(self.client().get(self.path(d)+'/bridge').json()['data']['confirmation']['target']['exact_names'],['未启用的旧名称'])
        b=deepcopy(a);b.update(expected_bridge_revision=state['bridge_revision'],request_id=str(uuid4()));b['confirmation']['target']['exact_names']=['其他保留名称']
        rejected=self.save(d,b,status=422)
        self.assertEqual(rejected.json()['detail']['code'],'bridge_target_scope_required')
        legacy=bridge.compile_bridge(d['authoring_checkpoint'],b['confirmation'],self.caps,name=d['form']['name'])
        self.assertEqual(legacy['generation_key'],p['generation_key'])
        self.assertEqual(self.generate(d,self.prepare(d))['version_id'],first['version_id'])
        self.assertNotIn('exact_names',p['candidate']['skill_spec']['output_schema']['result_contract']['source_rows']['selections'][0])
