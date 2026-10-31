"""Rules lifecycle using the existing isolated PG/Redis authoring harness. No model calls."""
from tests.support import test_env  # noqa: F401
import json
import tempfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
import unittest
from uuid import uuid4

from tests.unit import test_authoring_form_compile_pg as harness
from app.schemas.authoring_form import AuthoringFormInput, DecisionQuestion
from app.schemas.decision import Decision
from app.services import authoring_form_service as forms
from app.services import decision_rules_lifecycle as lifecycle
from app.services.decision_rules import rules_hash
from app.services.skill_snapshot_service import create_version_snapshot

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'decision_rules'


class DecisionLifecyclePGTests(unittest.TestCase):
    setUpClass = classmethod(harness.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(harness.FormCompilePGTests.tearDownClass.__func__)
    connection = harness.FormCompilePGTests.connection
    setUp = harness.FormCompilePGTests.setUp
    create = harness.FormCompilePGTests.create
    prepare = harness.FormCompilePGTests.prepare
    generate = harness.FormCompilePGTests.generate
    row = harness.FormCompilePGTests.row

    def fixture(self, name='a_drug_selection'):
        return Decision.model_validate(json.loads((FIXTURES / (name + '.json')).read_text()))

    def save(self, draft, decision=None, questions=()):
        with self.connection() as conn:
            return forms.save_decision(conn, form_draft_id=draft['form_draft_id'], user_id=self.user,
                expected_revision=draft['revision'], decision=decision or self.fixture(), questions=list(questions))

    def confirm(self, draft):
        with self.connection() as conn:
            for chapter in draft['decision_chapters'] if all(q['status'] == 'answered' for q in draft['form'].get('questions', [])) else []:
                draft = forms.review_decision_chapter(conn, form_draft_id=draft['form_draft_id'], user_id=self.user,
                    expected_revision=draft['revision'], chapter_id=chapter['id'], content_hash=chapter['content_hash'], reviewed=True)
            return forms.confirm_decision(conn, form_draft_id=draft['form_draft_id'], user_id=self.user,
                expected_revision=draft['revision'], rules_hash=draft['decision_hash'])

    def test_user_fields_compiled_to_saved_version_and_text_run_inputs_persist(self):
        from app.services import general_task_service as tasks
        from app.services.decision_runtime_service import DecisionSession
        rule = lifecycle.data(self.fixture())
        rule['inputs'][-1].update(source='user_field', binding='request.purpose', evidence='user_value')
        draft = self.confirm(self.save(self.create(), decision=Decision.model_validate(rule)))
        result = self.generate(draft, self.prepare(draft))
        version = self.row(result)
        field = next(f for f in json.loads(version['input_schema_json'])['fields'] if f.get('decision_input'))
        self.assertEqual(field['key'], 'request.purpose')
        values = {field['key']: 'introduce', 'input': '合成实际材料'}
        with self.connection() as conn:
            conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (result['skill_id'],))
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (result['version_id'],))
            with patch.object(tasks, '_assert_skill_active_published'), patch.object(tasks, 'resolve_runtime_policy', return_value=dict(can_run=True, version=version)):
                run = tasks._create_general_task_internal(conn, dict(skill_id=result['skill_id'], general_input=values),
                    user_id=self.user, is_admin=True, skill_version_id=result['version_id'], defer_execution=True)
            saved = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run['run_id'],)).fetchone()
        inputs = json.loads(saved['inputs_json'])
        self.assertEqual(inputs['general_input'], values)
        session = DecisionSession(version, run_id=run['run_id'], run_inputs=inputs)
        self.assertEqual(session._binding(session.rules['inputs'][-1])['value'], 'introduce')

    def test_70d43910_drug_structure_draft_confirm_compile_snapshot_readback(self):
        draft = self.save(self.create(), questions=[DecisionQuestion(id='q-source',rule_id='efficacy',question='标准来源？',
            quote='按给定评分标准',status='answered',answer='PR1合成验收标准')])
        blocked = self.prepare(draft)
        self.assertTrue(blocked['issues'])
        self.assertIsNone(blocked['candidate'])
        draft = self.confirm(draft)
        self.assertTrue(draft['decision_confirmed'])
        prepared = self.prepare(draft)
        self.assertFalse(prepared['issues'], prepared)
        result = self.generate(draft, prepared)
        row = self.row(result)
        root = Path(row['bundle_root_path'])
        canonical = lifecycle.canonical_json(lifecycle.data(self.fixture())).encode()
        self.assertEqual((root / lifecycle.RULE_PATH).read_bytes(), canonical)
        self.assertNotIn('decision/v1', (root / 'SKILL.md').read_text())
        self.assertEqual(json.loads(row['output_schema_json'])['decision_rules']['sha256'], draft['decision_hash'])
        self.assertEqual(lifecycle.read_bundle_rules(row), lifecycle.data(self.fixture()))
        with self.connection() as conn:
            create_version_snapshot(conn, result['skill_id'], result['version_id'])
            actual = lifecycle.read_version_rules(conn, skill_id=result['skill_id'], version_id=result['version_id'])
        self.assertEqual(actual, lifecycle.data(self.fixture()))
        self.assertEqual(rules_hash(actual), draft['decision_hash'])
        # Local export/import retains the exact canonical bytes and declaration.
        from app.services.content_release_service import download_general_skill_bundle
        from app.services.local_skill_package_service import import_local_skill_package, materialize_local_skill_package, LocalPackageUpload
        with self.connection() as conn:
            archive, checksum = download_general_skill_bundle(conn, result['skill_id'], result['version_id'])
            imported = import_local_skill_package(conn, owner_user_id=self.user, files=[LocalPackageUpload('rules-roundtrip.zip', archive)])
            installed = materialize_local_skill_package(conn, package_id=imported['package_id'], owner_user_id=self.user, is_admin=True,
                creation_overrides={'clinical_intent':'单药临床综合评价'})
        self.assertEqual(lifecycle.read_bundle_rules(self.row(installed)), actual)
        # An imported published version uses the existing preserved-runtime editor.
        with self.connection() as conn:
            create_version_snapshot(conn,installed['skill_id'],installed['version_id'])
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s',(installed['version_id'],))
            imported_form=forms.reopen_version_form(conn,skill_id=installed['skill_id'],version_id=installed['version_id'],
                create_request_id=str(uuid4()),user_id=self.user,is_admin=True)
        imported_form=self.save(imported_form,decision=self.fixture().model_copy(update={'title':'导入后的规则修改'}))
        imported_form=self.confirm(imported_form)
        try:
            imported_result=self.generate(imported_form,self.prepare(imported_form))
        except harness.sessions.AuthoringError as exc:
            self.fail(str(exc.detail))
        self.assertEqual(lifecycle.read_bundle_rules(self.row(imported_result))['title'],'导入后的规则修改')
        # Published edit must restore the snapshot and request a new confirmation.
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (result['version_id'],))
            reopened = forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=str(uuid4()), user_id=self.user, is_admin=True)
        self.assertFalse(reopened['decision_confirmed'])
        self.assertEqual(reopened['decision_hash'], draft['decision_hash'])
        self.assertEqual(reopened['form']['questions'],draft['form']['questions'])
        from app.services.content_release_service import _portable_general_skill
        from app.services.content_deployment_service import _materialize_general_skill
        with self.connection() as conn:
            portable = _portable_general_skill(conn, dict(skill_id=result['skill_id'],skill_version_id=result['version_id']),
                knowledge=[],bindings=[],exported_at='2026-10-29T00:00:00Z')
            # An isolated target namespace in the same test schema: vacate the
            # source names after export, keeping the source version/files intact.
            conn.execute("UPDATE skills SET skill_name=skill_name||'-source-'||skill_id,skill_code=skill_code||'_source' WHERE skill_name=%s", (draft['form']['name'],))
            manifest=dict(source_environment_key='source-test',target_environment_key='target-test',assets=[portable.manifest])
            with tempfile.TemporaryDirectory() as temp:
                stage=Path(temp)
                for rel,payload in portable.files.items():
                    path=stage/rel
                    path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_bytes(payload)
                refs=_materialize_general_skill(conn,deployment_id=str(uuid4()),item=dict(asset_key=portable.manifest['asset_key'],
                    content_hash=portable.manifest['content_hash']),asset=portable.manifest,manifest=manifest,staging_root=stage,
                    created_by=self.user,managed=None,item_refs=[])
                target=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],)).fetchone()
                self.assertEqual(lifecycle.read_bundle_rules(target),actual)
                self.assertFalse(lifecycle.publish_gate(conn,target)['ready'])
                create_version_snapshot(conn,refs['skill_id'],refs['skill_version_id'])
                self.assertEqual(lifecycle.read_version_rules(conn,skill_id=refs['skill_id'],version_id=refs['skill_version_id']),actual)
        # Mutable bundle changes do not change historical reads.
        (root / lifecycle.RULE_PATH).write_text('{}')
        with self.connection() as conn:
            self.assertEqual(lifecycle.read_version_rules(conn, skill_id=result['skill_id'], version_id=result['version_id']), actual)
            with self.assertRaisesRegex(ValueError,'找不到'):
                lifecycle.read_version_rules(conn,skill_id=result['skill_id'],version_id=str(uuid4()))
            from app.services.skill_snapshot_service import _version_snapshot_dir
            frozen_file=_version_snapshot_dir(result['skill_id'],result['version_id'])/'bundle'/lifecycle.RULE_PATH
            frozen_file.write_text('{}')
            with self.assertRaisesRegex(ValueError,'已改变'):
                lifecycle.read_version_rules(conn,skill_id=result['skill_id'],version_id=result['version_id'])

    def test_questions_skips_revision_and_confirmation_invalidation(self):
        q = DecisionQuestion(id='q1', rule_id='efficacy', question='选哪档？', quote='作者原话', options=['低', '高'])
        draft = self.save(self.create(), questions=[q])
        with self.assertRaises(forms.AuthoringFormError):
            self.confirm(draft)
        with self.connection() as conn:
            skipped = forms.answer_decision_question(conn, form_draft_id=draft['form_draft_id'], question_id='q1', user_id=self.user,
                expected_revision=draft['revision'], status='skipped')
        with self.assertRaises(forms.AuthoringFormError):
            self.confirm(skipped)
        with self.connection() as conn:
            answered = forms.answer_decision_question(conn, form_draft_id=draft['form_draft_id'], question_id='q1', user_id=self.user,
                expected_revision=skipped['revision'], status='answered', answer='低')
        confirmed = self.confirm(answered)
        with self.assertRaises(forms.AuthoringFormError) as ctx:
            self.confirm(answered)
        self.assertEqual(ctx.exception.status_code, 409)
        changed = self.save(confirmed, questions=[q.model_copy(update={'question': '重新问'})])
        self.assertFalse(changed['decision_confirmed'])
        self.assertNotIn('generation', changed)
        with self.connection() as conn:
            bad = forms.update_form(conn, form_draft_id=changed['form_draft_id'], user_id=self.user, expected_revision=changed['revision'],
                form=AuthoringFormInput.model_validate({**changed['form'], 'decision_confirmation': confirmed['form']['decision_confirmation']}))
        self.assertFalse(bad['decision_confirmed'])

    def test_semantic_errors_are_saved_and_block_confirmation(self):
        draft = self.save(self.create(), decision=self.fixture('renal_gap'))
        self.assertFalse(draft['decision_validation']['valid'])
        self.assertTrue(draft['decision_validation']['errors'])
        with self.assertRaises(forms.AuthoringFormError):
            self.confirm(draft)

    def test_rule_edit_invalidates_prepared_trial_and_changes_file(self):
        draft = self.confirm(self.save(self.create()))
        prepared = self.prepare(draft)
        result = self.generate(draft, prepared)
        with self.connection() as conn:
            conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                (harness.forms.Jsonb({'trial_rounds':[{'version_id':result['version_id'],'runs':[{'run_id':'old','verdict':'right'}]}]}), draft['form_draft_id']))
        rule = self.fixture().model_copy(update={'title': '改过的展示标题也必须确认'})
        changed = self.save(draft, decision=rule)
        self.assertTrue(changed['assist']['trial_rounds'][0]['runs'][0]['stale'])
        self.assertFalse(changed['decision_confirmed'])
        changed = self.confirm(changed)
        new_prepared = self.prepare(changed)
        new_result = self.generate(changed, new_prepared)
        self.assertNotEqual(result['version_id'], new_result['version_id'])
        self.assertEqual(lifecycle.read_bundle_rules(self.row(new_result))['title'], rule.title)
        self.assertEqual(lifecycle.read_bundle_rules(self.row(result))['title'], self.fixture().title)

    def test_publish_gate_current_trial_examples_and_server_hash_binding(self):
        from app.services import authoring_assist_store as assist
        from app.services.skill_service import publish_version
        from app.core.database import utc_now_iso
        from psycopg.types.json import Jsonb
        draft = self.confirm(self.save(self.create()))
        result = self.generate(draft, self.prepare(draft))
        version = self.row(result)
        sid, vid, rid = result['skill_id'], result['version_id'], str(uuid4())
        from app.services.decision_runtime_service import DecisionSession
        from app.services.common_result_exit_service import submit_result
        from tests.unit.test_decision_rules import a_facts
        session = DecisionSession(version, run_id=rid, original_text='试跑材料')
        facts = a_facts()
        for fact in facts.values(): fact['sources'] = [dict(source_ref='run_input')]
        session.submit(dict(inputs=facts))
        host = submit_result(dict(output='补充说明'), version=version, original_input='试跑材料', run_id=rid, decision_session=session)
        proof = host['trace']['decision_trial']
        host_trace = dict(host['trace'], decision_trial=proof)
        with self.connection() as conn:
            initial = lifecycle.publish_gate(conn, version)
            self.assertFalse(initial['ready'])
            with self.assertRaisesRegex(ValueError, '实际材料'):
                publish_version(conn, sid, vid, None, user_id=self.user, is_admin=True)
        with self.connection() as conn:
            from app.services.skill_reference_scope_service import freeze
            options = {}
            docs, _ = freeze(conn, skill_id=sid, version=version, user_id=self.user, is_admin=True,
                run_purpose='studio_eval', options=options, run_id=rid)
            options['kb_scope'] = dict(doc_ids=docs, collection_ids=[])
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,inputs_json,status,
                run_purpose,created_at,trace_json,output,output_object_json,options_json) VALUES(%s,%s,%s,%s,'试跑材料',%s,'success','studio_eval',%s,%s,%s,%s,%s)''',
                (rid,sid,vid,self.user,json.dumps({'input':'试跑材料'}),utc_now_iso(),json.dumps(host_trace),host['output'],json.dumps(host['output_object']),json.dumps(options)))
        with self.connection() as conn, patch('app.services.patient_record_run_access.bound_run_read_access', return_value=(True,None)):
            saved = assist.save_trial_rounds(conn, form_draft_id=draft['form_draft_id'], user_id=self.user,
                rounds=[dict(version_id=vid, runs=[dict(run_id=rid,verdict='right',rules_hash='forged')])])
            self.assertEqual(saved['trial_rounds'][0]['runs'][0]['rules_hash'], draft['decision_hash'])
            self.assertTrue(lifecycle.publish_gate(conn, version)['ready'])
            altered = deepcopy(options); altered['_reference_trial']['basis_hash'] = 'old-scope'
            conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s', (json.dumps(altered),rid))
            self.assertFalse(lifecycle.publish_gate(conn, version)['ready'])
            conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s', (json.dumps(options),rid))
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s', (json.dumps({'conclusion':'强推荐'}),rid))
            self.assertFalse(lifecycle.publish_gate(conn, version)['ready'])
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s', (json.dumps(host_trace),rid))
            eid = str(uuid4())
            conn.execute('''INSERT INTO authoring_examples(example_id,skill_id,owner_user_id,label,input_json,expected_json,source_run_id)
                VALUES(%s,%s,%s,'对照',%s,%s,%s)''', (eid,sid,self.user,Jsonb({'input':'试跑材料'}),Jsonb({'conclusion':'不选用'}),rid))
            gate = lifecycle.publish_gate(conn, version)
            self.assertFalse(gate['ready'])
            self.assertEqual(gate['mismatched_example_ids'], [eid])
            conn.execute('UPDATE authoring_examples SET expected_json=%s WHERE example_id=%s',(Jsonb({'conclusion':'强推荐'}),eid))
            self.assertTrue(lifecycle.publish_gate(conn, version)['ready'])
            mutated = {**version,'logic_notes':'修改后的候选'}
            self.assertFalse(lifecycle.publish_gate(conn, mutated)['ready'])
            conn.execute('UPDATE general_runs SET status=\'running\' WHERE run_id=%s',(rid,))
            self.assertFalse(lifecycle.publish_gate(conn, version)['ready'])
            conn.execute('UPDATE general_runs SET status=\'success\' WHERE run_id=%s',(rid,))
            publish_version(conn, sid, vid, '规则门禁通过', user_id=self.user, is_admin=True)
        self.assertTrue(self.row(result)['is_published'])

    def test_draft_decision_api_transport_revision_owner_and_validation(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        app=FastAPI()
        app.include_router(router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda: CurrentUser(self.user,'admin','test','test','standard')
        def connect():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db]=connect
        client=TestClient(app)
        draft=self.create()
        url='/api/v1/general-authoring/forms/'+draft['form_draft_id']+'/decision'
        response=client.put(url,json=dict(expected_revision=draft['revision'],decision=lifecycle.data(self.fixture()),
            questions=[dict(id='q',path='conclusion',question='用哪个标准？',quote='按既定标准')]))
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()['data']
        self.assertIn('hints',data['decision_validation'])
        bad=client.post(url+'/confirm',json=dict(expected_revision=data['revision'],rules_hash=data['decision_hash']))
        self.assertEqual(bad.status_code,422)
        skipped=client.put(url+'/questions/q',json=dict(expected_revision=data['revision'],status='skipped'))
        self.assertEqual(skipped.status_code,200,skipped.text)
        self.assertEqual(client.put(url+'/questions/q',json=dict(expected_revision=data['revision'],status='answered',answer='标准一')).status_code,409)
        answered=client.put(url+'/questions/q',json=dict(expected_revision=skipped.json()['data']['revision'],status='answered',answer='标准一'))
        self.assertEqual(answered.status_code,200,answered.text)
        reviewed=answered.json()['data']
        self.assertEqual(client.post(url+'/confirm',json=dict(expected_revision=reviewed['revision'],rules_hash=data['decision_hash'])).status_code,422)
        for chapter in reviewed['decision_chapters']:
            response=client.put(url+'/chapter-review',json=dict(expected_revision=reviewed['revision'],chapter_id=chapter['id'],content_hash=chapter['content_hash'],reviewed=True))
            self.assertEqual(response.status_code,200,response.text)
            reviewed=response.json()['data']
        confirmed=client.post(url+'/confirm',json=dict(expected_revision=reviewed['revision'],rules_hash=data['decision_hash']))
        self.assertEqual(confirmed.status_code,200,confirmed.text)
        self.assertTrue(confirmed.json()['data']['decision_confirmed'])
        self.assertEqual(client.put(url,json=dict(expected_revision=-1)).status_code,422)
        app.dependency_overrides[get_current_user]=lambda: CurrentUser('another-user','member','test','test','standard')
        self.assertEqual(client.put(url,json=dict(expected_revision=0,decision=lifecycle.data(self.fixture()))).status_code,404)

    def test_removing_rules_removes_only_new_candidate_rule_file(self):
        draft=self.confirm(self.save(self.create()))
        first=self.generate(draft,self.prepare(draft))
        with self.connection() as conn:
            changed=forms.save_decision(conn,form_draft_id=draft['form_draft_id'],user_id=self.user,
                expected_revision=draft['revision'],decision=None,questions=[])
        second=self.generate(changed,self.prepare(changed))
        new=self.row(second)
        self.assertIsNone(lifecycle.declaration(new))
        self.assertFalse((Path(new['bundle_root_path'])/lifecycle.RULE_PATH).exists())
        self.assertTrue((Path(self.row(first)['bundle_root_path'])/lifecycle.RULE_PATH).is_file())
