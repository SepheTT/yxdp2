"""Creation-assistant regressions; only synthetic assets and isolated PostgreSQL."""
from tests.support import test_env  # noqa: F401
import os
import unittest
from unittest.mock import patch


class AuthoringSelectionTests(unittest.TestCase):
    def test_confirmed_resources_cannot_be_dropped_by_candidate(self):
        from app.services.general_authoring_service import _session_draft_payload
        session = {'session_id': 's', 'operation': 'create', 'brief': {'choices': {}},
                   'resources': [{'file_id': 'guide', 'role': 'reference'}],
                   'current_valid_snapshot': {'resources': []}}
        self.assertEqual(_session_draft_payload(session)['resources'], session['resources'])

    def test_unbindable_reference_identifies_file_and_reason(self):
        from app.services.general_authoring_service import _resolve_resources
        row = dict(file_id='f', original_name='内部样例', source_channel='skill_md',
                   doc_id='d', doc_type='guideline', is_searchable=True, index_status='success')
        with patch('app.services.general_authoring_service.fetch_one', return_value=row):
            with self.assertRaisesRegex(ValueError, '内部样例.*正式知识库'):
                _resolve_resources(None, resources=[{'file_id': 'f', 'role': 'reference'}], user_id='u', is_admin=False)

    def test_table_without_existing_reviewer_has_one_authoring_route(self):
        from app.services.skill_brief import make_brief, build_table_reviewer_candidate, choice_errors
        from tests.unit.test_authoring_batch_wiring import batch_catalog
        cat = batch_catalog()
        cat['entries'].append({'id':'input.file','version':1,'selectable':True,'bindings':[
            {'id':'file-input','availability':{'available':True},'selectable_as':['workflow_v2.start_input.fields']}]})
        for kind in ('table_prepare','table_review_result','llm'):
            cat['nodes'].append({'type':kind,'selectable':True})
        ch = dict(object='table',source='runtime',result='json',multiple_steps=False,batch_child=None)
        brief = make_brief('逐行审核，不估算；无依据需人工。', ch, cat)
        self.assertEqual(brief['platform_gaps'], [])
        self.assertEqual(brief['route']['object_type'], 'skill')
        brief['confirmation'] = {'content_hash':brief['content_hash'],'brief_revision':1}
        with self.assertRaisesRegex(ValueError, '逐项检查清单'):
            build_table_reviewer_candidate({'brief':brief, 'resources':[]})
        brief['table_checks'] = [dict(check_id='review',label='审核',instruction='逐行审核，不估算；无依据需人工。')]
        candidate = build_table_reviewer_candidate({'brief':brief, 'resources':[]})
        contract = candidate['skill_spec']['output_schema']['result_contract']
        self.assertEqual((contract['kind'], contract['schema_version']), ('table_review_report', 'check_items/v1'))
        self.assertEqual(choice_errors(brief, candidate), [])
        self.assertEqual(candidate['skill_spec']['execution_protocol'], 'tool_runtime_v1')
        self.assertIn(brief['raw_text'], candidate['skill_spec']['system_prompt'])

from tests.unit import test_table_authoring_draft as draft_fixture
REQUIREMENTS = draft_fixture.REQUIREMENTS
from tests.unit.test_general_authoring_session import _store
import json
import uuid
from app.services import general_authoring_session_service as sessions


class AuthoringGapsPG(unittest.TestCase):
    setUpClass = classmethod(draft_fixture.ConfirmedDraftPG.setUpClass.__func__)
    tearDownClass = classmethod(draft_fixture.ConfirmedDraftPG.tearDownClass.__func__)
    connection = draft_fixture.ConfirmedDraftPG.connection
    setUp = draft_fixture.ConfirmedDraftPG.setUp
    create_confirm_apply = draft_fixture.ConfirmedDraftPG.create_confirm_apply

    def guide(self, conn, *, source='library_upload', doc_type='guideline', name='合成指南'):
        fid, did = uuid.uuid4().hex, uuid.uuid4().hex
        conn.execute('''INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,
            file_size_bytes,source_channel,created_at,owner_user_id,visibility_scope,storage_status)
            VALUES(%s,%s,'/tmp/synthetic',%s,%s,20,%s,'test',%s,'user','available')''', (fid,name,fid,fid,source,self.user))
        conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','test')", (did,))
        conn.execute('''INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,source_channel,
            upload_status,parse_status,index_status,is_searchable,created_at)
            VALUES(%s,%s,%s,%s,%s,'success','success','success',true,'test')''', (did,name,doc_type,fid,source))
        return fid, did

    def test_formal_picker_filters_before_count_and_page_without_filename_rules(self):
        from app.services.library_file_service import list_library_files
        from app.services.kb_service import get_selectable_kb
        with self.connection() as conn:
            good, did = self.guide(conn, name='SKILL.md')  # names do not define eligibility
            excluded = [self.guide(conn, source=src, name='指南.pdf')[0] for src in
                ('skill_md', 'system_seed', 'chat_artifact', 'skill_package', 'legacy')]
            excluded += [self.guide(conn, doc_type='other', name='待审表格.xlsx')[0]]
            # Storage probes are not classification and must not write/check local paths here.
            with patch('app.services.library_file_service.refresh_storage_status_for_rows', side_effect=lambda c,r:r):
                result = list_library_files(conn, user_id=self.user, is_admin=False, reference_documents_only=True, page_size=1)
            self.assertEqual(result['total'], 1)
            self.assertEqual([f['file_id'] for f in result['items']], [good])
            offered = {d['doc_id'] for d in get_selectable_kb(conn, 'unused')}
            self.assertIn(did, offered)
            self.assertTrue(all(conn.execute('SELECT doc_id FROM kb_documents WHERE source_file_id=%s',(fid,)).fetchone()['doc_id'] not in offered for fid in excluded))
            self.assertTrue(set(excluded).isdisjoint(f['file_id'] for f in result['items']))

    def test_actual_bind_readback_recovery_duplicate_and_revise_preservation(self):
        from app.services.general_authoring_service import _bind_resources
        with self.connection() as conn:
            fid, did = self.guide(conn)
            generated, applied, row = self.create_confirm_apply(conn, 'question', source='bound', resources=[{'file_id':fid,'role':'reference'}])
            self.assertEqual(applied['bound_resources'], [{'doc_id':did,'display_name':'合成指南'}])
            recovered = sessions.get_session(conn, session_id=applied['session_id'], user_id=self.user, store=self.store)
            self.assertEqual(recovered['bound_resources'], applied['bound_resources'])
            _bind_resources(conn, skill_id=row['skill_id'], draft={'resources':generated['resources']}, user_id=self.user, is_admin=True)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_kb_bindings WHERE skill_id=%s', (row['skill_id'],)).fetchone()['n'], 1)
            payload=dict(request_id=uuid.uuid4().hex,object_type='skill',operation='revise',
                base=dict(skill_id=row['skill_id'],version_id=row['skill_version_id']))
            conn.execute('UPDATE skill_kb_bindings SET binding_role=NULL WHERE skill_id=%s',(row['skill_id'],));conn.commit()
            revision_store=_store()
            revised=sessions.create_session(conn,payload=payload,user_id=self.user,is_admin=True,store=revision_store)
            self.assertEqual(revised['resources'][0]['doc_id'],did)
            self.assertEqual(revised['resource_mode'],'inherited_readonly')
            applied_revise=sessions.apply_session(conn,session_id=revised['session_id'],expected_revision=1,apply_request_id=uuid.uuid4().hex,
                user_id=self.user,is_admin=True,store=revision_store)
            self.assertEqual(applied_revise['bound_resources'],applied['bound_resources'])
            with self.assertRaisesRegex(sessions.AuthoringError,'resource_change_requires_new_object'):
                sessions.create_session(conn,payload={**payload,'resources':[{'file_id':fid,'role':'reference'}]},user_id=self.user,is_admin=True,store=_store())

    def test_runtime_input_does_not_drop_explicit_reference_selections(self):
        with self.connection() as conn:
            fid, did = self.guide(conn)
            _, applied, row = self.create_confirm_apply(conn, 'question', source='runtime', resources=[{'file_id':fid,'role':'reference'}])
            self.assertEqual(applied['bound_resources'][0]['doc_id'],did)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_kb_bindings WHERE skill_id=%s',(row['skill_id'],)).fetchone()['n'],1)

    def test_reference_revocation_before_apply_leaves_no_partial_skill(self):
        from app.services.general_authoring_service import apply_session_candidate, ResourceBindingError
        with self.connection() as conn:
            fid, did = self.guide(conn)
            # Confirmed ordinary builder makes the actual candidate; no model involved.
            from app.services.skill_brief import make_brief, build_question_candidate, bind_requirements
            choices=dict(object='question', source='bound', result='text', multiple_steps=False)
            b=make_brief('按资料回答，缺依据需人工。',choices,sessions._brief_catalog(conn,user_id=self.user,is_admin=True),resources=[{'file_id':fid,'role':'reference'}])
            b['confirmation']={'content_hash':b['content_hash'],'brief_revision':1}
            from app.services.general_authoring_service import _resolve_resources
            resources=_resolve_resources(conn,resources=[{'file_id':fid,'role':'reference'}],user_id=self.user,is_admin=True)
            session=dict(session_id='gas_'+uuid.uuid4().hex, request_id=uuid.uuid4().hex,object_type='skill',operation='create',brief=b,resources=resources)
            session['current_valid_snapshot']=bind_requirements(build_question_candidate(session),b)
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s",(fid,));conn.commit()
            before=conn.execute('SELECT count(*) AS n FROM skills').fetchone()['n']
            with self.assertRaisesRegex(ResourceBindingError,'合成指南.*归档'):
                apply_session_candidate(conn,session=session,user_id=self.user,is_admin=True)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skills').fetchone()['n'],before)

    def create_table_reviewer(self, conn):
        fid, did = self.guide(conn)
        session=sessions.create_session(conn,payload=dict(request_id=uuid.uuid4().hex,object_type='skill',operation='create',description=REQUIREMENTS + '保留用户原文。' * 1200,
            brief_choices=dict(object='table',source='bound',result='json',multiple_steps=False,batch_child=None),resources=[{'file_id':fid,'role':'reference'}]),
            user_id=self.user,is_admin=True,store=self.store)
        self.assertFalse(session['brief']['platform_gaps'])
        lines = session['brief']['raw_text'].splitlines()
        numbered_quotes, shared_quotes = lines[1:9], [lines[0], lines[-1]]
        self.model.call_structured_exact.return_value = (dict(turn_type='checks', checks=[
            dict(label=f'审核{i}', instruction=quote, source_quote=quote)
            for i, quote in enumerate(numbered_quotes, 1)], shared_source_quotes=shared_quotes), {})
        reviewed=sessions.confirm_brief(conn,session_id=session['session_id'],payload=dict(expected_revision=0,expected_brief_revision=1,
            content_hash=session['brief']['content_hash'],turn_id=uuid.uuid4().hex),user_id=self.user,is_admin=True,store=self.store,llm_client=self.model)
        self.assertEqual(reviewed['revision'],0)
        self.assertEqual([c['source_quote'] for c in reviewed['brief']['table_checks']], numbered_quotes)
        self.assertTrue(all(c['supplemental_source_quotes'] == shared_quotes for c in reviewed['brief']['table_checks']))
        generated=sessions.confirm_brief(conn,session_id=session['session_id'],payload=dict(expected_revision=0,expected_brief_revision=2,
            content_hash=reviewed['brief']['content_hash'],turn_id=uuid.uuid4().hex),user_id=self.user,is_admin=True,store=self.store,llm_client=self.model)
        self.assertEqual(generated['revision'],1,generated.get('turn_validation'))
        applied=sessions.apply_session(conn,session_id=session['session_id'],expected_revision=1,apply_request_id=uuid.uuid4().hex,
            brief_review_hash=generated['coverage']['candidate_hash'],user_id=self.user,is_admin=True,store=self.store)
        result=applied['apply_result'];sid,vid=result['skill_id'],result['skill_version_id']
        return sid, vid, did

    def test_one_brief_creates_reviewer_then_exact_batch_at_publish_idempotently(self):
        from app.services import skill_service, user_table_review
        from app.services.authoring_table_batch_service import materialize_table_batch_after_publish
        with self.connection() as conn:
            sid, vid, did = self.create_table_reviewer(conn)
            with self.assertRaisesRegex(ValueError,'not_published'):
                materialize_table_batch_after_publish(conn,skill_id=sid,version_id=vid)
            skill_service.publish_version(conn,sid,vid,None,user_id=self.user,is_admin=True)
            meta=json.loads(conn.execute('SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(vid,)).fetchone()['authoring_meta_json'])
            entry=meta['table_batch_entry']
            wrapper=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(entry['skill_version_id'],)).fetchone()
            graph=json.loads(wrapper['compiled_dsl_json'])
            self.assertTrue(user_table_review.qualified_definition(graph))
            self.assertTrue(wrapper['is_published'])
            self.assertLess(len(graph['nodes'][2]['config']['body']['nodes'][0]['config']['template']), 1000)
            self.assertEqual(wrapper['validation_result'],'pass')
            child=graph['frozen_dependencies']['skills']['judge']
            self.assertEqual((child['skill_id'],child['skill_version_id']),(sid,vid))
            self.assertTrue(conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(vid,)).fetchone()['is_published'])
            self.assertEqual(conn.execute('SELECT doc_id FROM skill_kb_bindings WHERE skill_id=%s',(sid,)).fetchone()['doc_id'],did)
            self.assertEqual(materialize_table_batch_after_publish(conn,skill_id=sid,version_id=vid),entry)
            self.model.chat_tools_exact.assert_not_called()


    def test_revised_table_reviewer_publish_versions_original_exact_batch(self):
        from app.services import skill_service, user_table_review
        from app.services.authoring_table_batch_service import materialize_table_batch_after_publish
        for published_base in (False, True):
            with self.subTest(published_base=published_base), self.connection() as conn:
                sid, base_vid, did = self.create_table_reviewer(conn)
                if published_base:
                    skill_service.publish_version(conn,sid,base_vid,None,user_id=self.user,is_admin=True)
                before = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(base_vid,)).fetchone()
                revision_store = _store()
                revised = sessions.create_session(conn,payload=dict(request_id=uuid.uuid4().hex,
                    object_type='skill',operation='revise',base=dict(skill_id=sid,version_id=base_vid)),
                    user_id=self.user,is_admin=True,store=revision_store)
                candidate = revised['current']
                candidate['skill_spec']['system_prompt'] += '\n完成一项即保存，再查下一项。'
                edited = sessions.submit_candidate(conn,session_id=revised['session_id'],expected_revision=1,
                    candidate=candidate,user_id=self.user,is_admin=True,store=revision_store)
                applied = sessions.apply_session(conn,session_id=revised['session_id'],expected_revision=edited['revision'],
                    apply_request_id=uuid.uuid4().hex,user_id=self.user,is_admin=True,store=revision_store)
                vid = applied['apply_result']['skill_version_id']
                row = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(vid,)).fetchone()
                meta = json.loads(row['authoring_meta_json'])
                self.assertEqual(meta['table_batch_intent'], {'draft_id':revised['session_id']+'_table', 'base_version_id':base_vid})
                self.assertNotIn('table_batch_entry',meta)
                self.assertFalse(row['is_published'])
                with self.assertRaisesRegex(ValueError,'not_published'):
                    materialize_table_batch_after_publish(conn,skill_id=sid,version_id=vid)
                self.assertEqual(conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                    (base_vid,)).fetchone(),before)
                skill_service.publish_version(conn,sid,vid,None,user_id=self.user,is_admin=True)
                entry = json.loads(conn.execute('SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(vid,)).fetchone()['authoring_meta_json'])['table_batch_entry']
                self.assertEqual(entry['single_version_id'], vid)
                if published_base:
                    original_entry = json.loads(before['authoring_meta_json'])['table_batch_entry']
                    self.assertEqual(entry['skill_id'], original_entry['skill_id'])
                    self.assertNotEqual(entry['skill_version_id'], original_entry['skill_version_id'])
                wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(entry['skill_version_id'],)).fetchone()
                graph = json.loads(wrapper['compiled_dsl_json'])
                self.assertTrue(user_table_review.qualified_definition(graph))
                # First shell or a follow of the published one: either way it is the platform's shell and follows.
                self.assertTrue(wrapper['is_published'])
                child = graph['frozen_dependencies']['skills']['judge']
                self.assertEqual((child['skill_id'],child['skill_version_id']),(sid,vid))
                self.assertEqual(materialize_table_batch_after_publish(conn,skill_id=sid,version_id=vid),entry)
                after = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(base_vid,)).fetchone()
                self.assertFalse(after['is_published'])
                self.assertEqual({k:v for k,v in after.items() if k != 'is_published'},
                                 {k:v for k,v in before.items() if k != 'is_published'})
                self.assertEqual(conn.execute('SELECT doc_id FROM skill_kb_bindings WHERE skill_id=%s',(sid,)).fetchone()['doc_id'],did)

    def test_revised_ordinary_skill_does_not_gain_table_batch_intent(self):
        with self.connection() as conn:
            _, _, base = self.create_confirm_apply(conn,'question')
            revision_store = _store()
            revised = sessions.create_session(conn,payload=dict(request_id=uuid.uuid4().hex,
                object_type='skill',operation='revise',base=dict(skill_id=base['skill_id'],version_id=base['skill_version_id'])),
                user_id=self.user,is_admin=True,store=revision_store)
            applied = sessions.apply_session(conn,session_id=revised['session_id'],expected_revision=1,
                apply_request_id=uuid.uuid4().hex,user_id=self.user,is_admin=True,store=revision_store)
            meta = json.loads(conn.execute('SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                (applied['apply_result']['skill_version_id'],)).fetchone()['authoring_meta_json'])
            self.assertNotIn('table_batch_intent',meta)

    def test_revision_removing_table_contract_drops_batch_intent(self):
        with self.connection() as conn:
            sid, base_vid, _ = self.create_table_reviewer(conn)
            revision_store = _store()
            revised = sessions.create_session(conn,payload=dict(request_id=uuid.uuid4().hex,
                object_type='skill',operation='revise',base=dict(skill_id=sid,version_id=base_vid)),
                user_id=self.user,is_admin=True,store=revision_store)
            candidate = revised['current']
            candidate['skill_spec']['output_schema']['result_contract'] = {
                'kind':'text','description':'仅输出用户要求的文字'}
            edited = sessions.submit_candidate(conn,session_id=revised['session_id'],expected_revision=1,
                candidate=candidate,user_id=self.user,is_admin=True,store=revision_store)
            applied = sessions.apply_session(conn,session_id=revised['session_id'],expected_revision=edited['revision'],
                apply_request_id=uuid.uuid4().hex,user_id=self.user,is_admin=True,store=revision_store)
            row = conn.execute('SELECT authoring_meta_json,skill_config_json FROM skill_versions WHERE skill_version_id=%s',
                (applied['apply_result']['skill_version_id'],)).fetchone()
            self.assertNotIn('table_batch_intent',json.loads(row['authoring_meta_json']))
            self.assertNotIn('table_review_contract',json.loads(row['skill_config_json']))
            self.assertNotIn('check_runner',json.loads(row['skill_config_json']))


class AuthoringResourceBoundaryTests(unittest.TestCase):
    def test_confirmed_candidate_may_not_remove_one_selected_document(self):
        from app.services.general_authoring_session_service import _authorized_subset, AuthoringError
        resources=[{'file_id':'a','role':'reference'},{'file_id':'b','role':'reference'}]
        with self.assertRaisesRegex(AuthoringError,'candidate_invalid'):
            _authorized_subset({'brief':{'content_hash':'confirmed'},'resources':resources},resources[:1])

    def test_named_binding_failure_survives_api_response(self):
        from fastapi import HTTPException
        from app.api.v1.general_authoring import _raise_session_error
        from app.services.general_authoring_service import ResourceBindingError
        message='资料“合成指南”无法绑定：尚未完成知识库索引。'
        with self.assertRaises(HTTPException) as caught:
            _raise_session_error(ResourceBindingError(message))
        self.assertEqual(caught.exception.status_code,422)
        self.assertEqual(caught.exception.detail,message)

    def test_index_and_permission_failures_name_the_selected_resource(self):
        from app.services.general_authoring_service import _resolve_resources, ResourceBindingError
        row=dict(file_id='f',doc_id='d',original_name='合成指南',source_channel='library_upload',doc_type='guideline',is_searchable=False,index_status='failed')
        with patch('app.services.general_authoring_service.fetch_one',return_value=row), \
             patch('app.services.document_identity_extractor.load_document',return_value=row):
            result = _resolve_resources(None,resources=[{'file_id':'f','role':'reference'}],user_id='u',is_admin=False)
            self.assertFalse(result[0]['readable'])
            self.assertIn('合成指南', result[0]['warnings'][0])
            self.assertIn('索引', result[0]['warnings'][0])
        with patch('app.services.general_authoring_service.fetch_one',return_value=None), self.assertRaisesRegex(ResourceBindingError,'已选指南.*无权'):
            _resolve_resources(None,resources=[{'file_id':'f','role':'reference','display_name':'已选指南'}],user_id='u',is_admin=False)
