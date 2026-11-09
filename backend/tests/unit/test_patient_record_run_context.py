"""Host identity, fixed snapshot and per-call reauthorization contracts."""
import json
import unittest
from contextlib import ExitStack
from unittest.mock import patch
from fastapi import HTTPException
from app.services import patient_record_run_context as contexts
from app.services import patient_record_qa_evidence as evidence


class RunContextTests(unittest.TestCase):
    def setUp(self):
        self.actor=dict(user_id='owner',role='member',is_active=True,access_profile='standard')
        self.host=dict(user_id='owner')
        self.version=dict(version_id='v',encounter_id='alias',uploaded_by='owner',status='active',
            revision=1,document_id='d',file_id='f',file_sha256='hash',parse_run_id='p',upload_sequence=1,created_at='now')
        self.encounter=dict(encounter_id='e',uploaded_by='owner')
        self.bound=None;self.qas={};self.manifest='manifest'
        stack=ExitStack();self.addCleanup(stack.close)
        stack.enter_context(patch.object(contexts,'fetch_one',side_effect=self.fetch))
        stack.enter_context(patch.object(contexts,'execute',side_effect=self.write))
        stack.enter_context(patch.object(contexts.access,'fetch_one',side_effect=lambda c,sql,p:
            self.version if 'encounter_versions' in sql else self.encounter))
        stack.enter_context(patch.object(contexts.versions,'resolve',return_value='merged'))
        stack.enter_context(patch.object(contexts.processing,'bound_run',side_effect=lambda c,v:{'parse_run_id':v['parse_run_id']}))
        stack.enter_context(patch.object(contexts.processing,'page_rows',return_value=[{'status':'success','artifact_path':'fixture'}]))
        stack.enter_context(patch.object(contexts.chat,'page_manifest',side_effect=lambda *a:self.manifest))
        stack.enter_context(patch.object(contexts.structures,'directory',return_value={'structure_id':'structure','items':[],'document_structure':{'status':'complete'}}))
        stack.enter_context(patch.object(contexts.structures,'current_row',return_value={'structure_id':'structure','status':'complete'}))
        stack.enter_context(patch.object(contexts.facts,'current',return_value={'generation_id':'g1','structure_id':'structure'}))
        stack.enter_context(patch.object(contexts.facts,'current_selection',side_effect=lambda *a,**k: dict(generation=contexts.facts.current(*a))))
        stack.enter_context(patch.object(contexts.facts,'validate_frozen'))

    def fetch(self,c,sql,params):
        if 'FROM general_runs' in sql:return self.host
        if 'FROM users' in sql:return self.actor
        if 'FROM encounter_run_bindings' in sql:return self.bound
        if 'FROM patient_record_qa_runs' in sql:
            qa=self.qas.get(params[0])
            return {'context_json':json.dumps(qa)} if qa and qa['general_run_id']==params[1] else None
        raise AssertionError(sql)

    def write(self,c,sql,params):
        if 'INSERT INTO encounter_run_bindings' in sql:
            self.bound=dict(run_id=params[0],encounter_id=params[1],version_id=params[2],context_json=params[3])
        elif 'INSERT INTO patient_record_qa_runs' in sql:self.qas[params[0]]=json.loads(params[2])
        else:raise AssertionError(sql)

    def bind(self):return contexts.bind_run(None,'run','e','v')

    def test_owner_other_admin_and_live_demotion(self):
        self.bind();contexts.start_run_context(None,'run')
        self.actor.update(user_id='other');self.host['user_id']='other'
        with self.assertRaises(HTTPException):self.bind()
        self.actor['role']='admin';self.bind();contexts.start_run_context(None,'run')
        self.actor['role']='member'
        with self.assertRaises(HTTPException):contexts.start_run_context(None,'run')

    def test_inactive_actor_and_chat_first_revocation(self):
        self.bind()
        for delta in ({'is_active':False},{'is_active':True,'access_profile':'chat_first'}):
            self.actor.update(delta)
            with self.assertRaises(HTTPException):contexts.start_run_context(None,'run')

    def test_void_parse_file_hash_revision_page_and_host_actor_drift(self):
        self.bind()
        for key,value in [('status','voided'),('parse_run_id','other'),('file_sha256','other'),
                          ('document_id','other'),('file_id','other'),('revision',2)]:
            previous=self.version[key];self.version[key]=value
            with self.subTest(key=key),self.assertRaises(HTTPException):contexts.start_run_context(None,'run')
            self.version[key]=previous
        self.manifest='changed'
        with self.assertRaises(HTTPException):contexts.start_run_context(None,'run')
        self.manifest='manifest';self.actor['user_id']='other';self.host['user_id']='other';self.actor['role']='admin'
        with self.assertRaises(HTTPException):contexts.start_run_context(None,'run')

    def test_merge_membership_and_no_readable_pages(self):
        with patch.object(contexts.versions,'resolve',side_effect=['one','two']):
            with self.assertRaises(HTTPException):self.bind()
        with patch.object(contexts.processing,'page_rows',return_value=[]):
            with self.assertRaises(HTTPException):self.bind()

    def test_frozen_directory_generation_and_qa_scope(self):
        self.bind();ctx,_,_=contexts.new_qa_context(None,'run')
        with patch.object(contexts.facts,'current',side_effect=AssertionError('must not follow latest')), \
             patch.object(contexts.structures,'directory',side_effect=AssertionError('must not replace frozen directory')):
            self.assertEqual(contexts.revalidate(None,ctx)[0]['generation_id'],'g1')
        for field in ('version_id','general_run_id','user_id','directory','generation_id'):
            with self.subTest(field=field),self.assertRaises(HTTPException):
                contexts.revalidate(None,{**ctx,field:'forged'})
        with self.assertRaises(HTTPException):contexts.start_run_context(None,'run','foreign-qa')

    def test_receipt_requires_same_general_run_and_qa_run(self):
        record=dict(source_ref='ref',qa_run_id='qa',general_run_id='run',returned_to='owner',
                    start=0,end=4,excerpt='abcd',content_hash=evidence.digest('abcd'),
                    returned=True,citation_eligible=True)
        claim=dict(source_ref='ref',start=1,end=3,excerpt='bc')
        self.assertTrue(evidence.valid_subset(record,claim,qa_run_id='qa',user_id='owner',general_run_id='run'))
        for qa,user,run in [('other','owner','run'),('qa','other','run'),('qa','owner','other'),('qa','owner',None)]:
            self.assertFalse(evidence.valid_subset(record,claim,qa_run_id=qa,user_id=user,general_run_id=run))
        for field in ('qa_run_id','general_run_id','version_id'):
            self.assertFalse(evidence.valid_subset(record,{**claim,field:'forged'},
                qa_run_id='qa',user_id='owner',general_run_id='run'))

    def test_consumer_revalidation_precedes_citation_lookup(self):
        self.bind();ctx,_,_=contexts.new_qa_context(None,'run')
        self.version['status']='voided'
        with patch.object(evidence,'lookup') as lookup:
            with self.assertRaises(HTTPException):evidence.validate_citation(None,ctx,{'source_ref':'x'})
            lookup.assert_not_called()

    def test_continuation_cannot_select_foreign_qa_context(self):
        with patch.object(contexts,'fetch_one',return_value=None):
            with self.assertRaises(HTTPException):contexts.receipt_context(None,'run','foreign-ref')


class VocabularyS3RunContext(RunContextTests):
    def test_run_and_qa_restore_generation_ref_after_current_generation_changes(self):
        from tests.support.vocabulary_s3 import context
        pinned=context()
        with patch.object(contexts.facts,'current',return_value={'generation_id':'g1','structure_id':'structure','snapshot_json':json.dumps({'terminology_context':pinned})}):
            bound=self.bind()
        self.assertEqual(bound['terminology_ref'],pinned['ref'])
        with patch.object(contexts.facts,'current',side_effect=AssertionError('restore must not select latest')):
            qa,_,_=contexts.new_qa_context(None,'run')
            restored,_,_=contexts.start_run_context(None,'run',qa['qa_run_id'])
        self.assertEqual(restored['terminology_ref'],bound['terminology_ref'])
        forged={**restored,'terminology_ref':{'mode':'seed','content_hash':'bad'}}
        with self.assertRaises(HTTPException):contexts.revalidate(None,forged)

    def test_legacy_context_remains_legacy(self):
        from app.services.patient_record_terminology import LEGACY_REF
        self.assertEqual(self.bind()['terminology_ref'],LEGACY_REF)

for name in dir(RunContextTests):
    if name.startswith('test_'):setattr(VocabularyS3RunContext,name,None)
