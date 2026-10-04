"""S5 real PostgreSQL API, human permissions, source ACL and publication."""
from tests.support import test_env  # noqa: F401
import json
import unittest
import uuid
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1.vocabulary import router
from app.schemas.auth import CurrentUser
from app.services import terminology_store as store
from app.services.terminology_vocabulary import match_term, match_key
from tests.unit import test_patient_record_api as fixture

class VocabularyApiPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection
    client = fixture.PatientRecordApiTests.client
    upload = fixture.PatientRecordApiTests.upload

    def setUp(self):
        self.owner, self.other, self.member, self.viewer = [uuid.uuid4().hex for _ in range(4)]
        with self.connection() as conn:
            for uid,role,clinical in [(self.owner,'admin',False),(self.other,'member',True),(self.member,'member',False),(self.viewer,'viewer',True)]:
                conn.execute("INSERT INTO users(user_id,username,password_hash,role,is_clinical_reviewer,created_at,updated_at) VALUES(%s,%s,'synthetic',%s,%s,'now','now')",(uid,uid,role,clinical))
            self.public=store.import_public_seed(conn)
            self.scope=store.create_hospital_scope(conn,hospital_name='合成医院'+uuid.uuid4().hex,approval_basis='合成核对',user_id=self.owner)
        self.own_version=self.upload(self.client(self.other)).json()['data']['version_id']
        self.hidden_version=self.upload(self.client(self.owner,role='admin')).json()['data']['version_id']
        self.cid=self.candidate('院频',[self.own_version,self.hidden_version])

    def api(self,uid=None):
        uid=uid or self.owner
        with self.connection() as conn: row=conn.execute('SELECT * FROM users WHERE user_id=%s',(uid,)).fetchone()
        user=CurrentUser(uid,row['role'],'','test',row.get('access_profile') or 'standard',is_clinical_reviewer=row['is_clinical_reviewer'])
        app=FastAPI(); app.include_router(router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda:user
        def connection():
            with self.connection() as conn: yield conn
        app.dependency_overrides[get_db]=connection
        return TestClient(app,raise_server_exceptions=False)

    def candidate(self,word,versions,dim='frequency',scope=None):
        scope=scope or self.scope['scope_id']; rh=store.content_hash(word); cid=store.content_hash([scope,dim,rh])
        with self.connection() as conn:
            conn.execute("INSERT INTO terminology_candidates(candidate_id,scope_id,dimension,raw_text,raw_hash,match_key,created_at) VALUES(%s,%s,%s,%s,%s,%s,'now')",(cid,scope,dim,word,rh,match_key(word)))
            for v in versions:
                owner=conn.execute('SELECT uploaded_by FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['uploaded_by']
                conn.execute("""INSERT INTO terminology_occurrences(occurrence_key,candidate_id,scope_id,dimension,raw_text,raw_hash,owner_id,source_kind,version_id,source_ref_json,observations_json,created_at)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,'patient_record',%s,%s::jsonb,'[]'::jsonb,'now')""",(uuid.uuid4().hex,cid,scope,dim,word,rh,owner,v,json.dumps(dict(version_id=v,page_no=1,unit_id='synthetic',cell_columns=[1]))))
        return cid

    def review(self,client=None,action='confirm',cid=None,revision=1,scope_revision=1,target='bid'):
        return (client or self.api()).post('/api/v1/vocabulary/candidates/batch',json=dict(items=[dict(candidate_id=cid or self.cid,revision=revision)],action=action,reason='合成药师核对',scope_id=self.scope['scope_id'],scope_revision=scope_revision,concept_id=target))

    def detail(self):
        response=self.api().get('/api/v1/vocabulary/scopes/'+self.scope['scope_id']); self.assertEqual(response.status_code,200,response.text)
        return response.json()['data']

    def publish(self,d=None,client=None):
        d=d or self.detail()
        return (client or self.api()).post('/api/v1/vocabulary/scopes/'+self.scope['scope_id']+'/publish',json=dict(revision=d['revision'],draft_hash=d['draft_hash']))

    def test_permissions(self):
        for uid in [self.member,self.viewer]:
            c=self.api(uid)
            for path in ['/scopes','/candidates','/scopes/'+self.scope['scope_id']]: self.assertEqual(c.get('/api/v1/vocabulary'+path).status_code,403)
            self.assertEqual(self.review(c).status_code,403)
            self.assertEqual(c.put('/api/v1/vocabulary/scopes/'+self.scope['scope_id']+'/draft',json=dict(revision=1,draft=self.scope['draft_json'])).status_code,403)
            self.assertEqual(self.publish(client=c).status_code,403)
        c=self.api(self.other)
        self.assertEqual(c.get('/api/v1/vocabulary/scopes').status_code,200)
        self.assertEqual(c.post('/api/v1/vocabulary/scopes',json=dict(hospital_name='合成新院',approval_basis='核对')).status_code,403)
        self.assertEqual(self.review(c).status_code,200)
        self.assertEqual(self.publish(client=c).status_code,403)
        self.assertEqual(self.publish().status_code,200)

    def test_acl_aggregation_links_hidden_candidate(self):
        hidden=self.candidate('不可见原词',[self.hidden_version]); c=self.api(self.other)
        response=c.get('/api/v1/vocabulary/candidates',params=dict(scope_id=self.scope['scope_id']))
        self.assertEqual(response.headers['Cache-Control'],'private, no-store')
        data=response.json()['data']; self.assertEqual(data['total'],1); self.assertEqual(data['items'][0]['count'],1)
        self.assertNotIn(self.hidden_version,response.text); self.assertNotIn('不可见原词',response.text)
        self.assertIn(self.own_version,data['items'][0]['sources'][0]['href'])
        self.assertEqual(self.review(c,cid=hidden).status_code,404)
        rows=self.api().get('/api/v1/vocabulary/candidates',params=dict(scope_id=self.scope['scope_id'])).json()['data']['items']
        self.assertEqual(next(r for r in rows if r['candidate_id']==self.cid)['count'],2)

    def test_inactive_chat_first_capability_revocation_voided(self):
        for column,value in [('is_active',False),('access_profile','chat_first'),('is_clinical_reviewer',False)]:
            with self.connection() as conn: conn.execute('UPDATE users SET '+column+'=%s WHERE user_id=%s',(value,self.other))
            self.assertEqual(self.api(self.other).get('/api/v1/vocabulary/candidates').status_code,403)
            with self.connection() as conn: conn.execute("UPDATE users SET is_active=true,access_profile='standard',is_clinical_reviewer=true WHERE user_id=%s",(self.other,))
        with self.connection() as conn: conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(self.own_version,))
        self.assertEqual(self.api(self.other).get('/api/v1/vocabulary/candidates',params=dict(scope_id=self.scope['scope_id'])).json()['data']['total'],0)

    def test_confirm_draft_diff_publish_new_version_old_pin(self):
        c=self.api(self.other); self.assertEqual(self.review(c).status_code,200)
        d=self.detail(); self.assertEqual(d['revision'],2); self.assertEqual(d['draft_json']['aliases'][0]['concept_id'],'bid')
        self.assertEqual(next(x for x in d['diff'] if x['text']=='院频')['change'],'added')
        with self.connection() as conn:
            self.assertIsNone(store.get_scope(conn,self.scope['scope_id'])['active_release_id'])
            self.assertEqual(match_term('院频','frequency',self.public)['status'],'unknown')
        response=self.publish(d); self.assertEqual(response.status_code,200,response.text); old_ref=response.json()['data']
        self.assertEqual(self.detail()['diff'],[])
        with self.connection() as conn: self.assertEqual(conn.execute('SELECT status,release_id FROM terminology_candidates WHERE candidate_id=%s',(self.cid,)).fetchone(),dict(status='published',release_id=old_ref['release_id']))
        draft=dict(d['draft_json']); draft['aliases']=[dict(draft['aliases'][0],concept_id='qd')]
        self.assertEqual(c.put('/api/v1/vocabulary/scopes/'+self.scope['scope_id']+'/draft',json=dict(revision=2,draft=draft)).status_code,200)
        delta=self.detail(); self.assertEqual(next(x for x in delta['diff'] if x['text']=='院频')['change'],'changed')
        self.assertEqual(self.publish(delta).status_code,200)
        with self.connection() as conn:
            current=store.load_release(conn,store.get_scope(conn,self.scope['scope_id'])['active_release_id'])
            self.assertEqual(match_term('院频','frequency',current)['concept_id'],'qd')
            self.assertEqual(match_term('院频','frequency',store.resolve_snapshot(conn,old_ref))['concept_id'],'bid')

    def test_atomic_batch_revisions(self):
        second=self.candidate('院频二',[self.own_version]); c=self.api(self.other)
        payload=dict(items=[dict(candidate_id=self.cid,revision=1),dict(candidate_id=second,revision=2)],action='confirm',scope_id=self.scope['scope_id'],scope_revision=1,concept_id='bid',reason='合成核对')
        self.assertEqual(c.post('/api/v1/vocabulary/candidates/batch',json=payload).status_code,409); self.assertEqual(self.detail()['revision'],1)
        payload['items'][1]['revision']=1
        self.assertEqual(c.post('/api/v1/vocabulary/candidates/batch',json=payload).status_code,200)
        self.assertEqual(len(self.detail()['draft_json']['aliases']),2)
        self.assertEqual(self.review(c).status_code,409)

    def test_reject_ambiguous_required_reason(self):
        c=self.api(self.other); self.assertEqual(self.review(c,action='ambiguous').status_code,200)
        row=c.get('/api/v1/vocabulary/candidates',params=dict(scope_id=self.scope['scope_id'])).json()['data']['items'][0]
        self.assertEqual((row['status'],row['decision'],row['revision']),('pending','ambiguous',2))
        self.assertEqual(self.review(c,action='reject',revision=2).status_code,200)
        self.assertEqual(self.detail()['draft_json']['aliases'],[])
        self.assertEqual(self.review(c,revision=3).status_code,409)
        self.assertEqual(c.post('/api/v1/vocabulary/candidates/batch',json=dict(items=[dict(candidate_id=self.cid,revision=3)],action='reject',reason=' ')).status_code,422)

    def test_unknown_unclassified_wrong_dimension_standard_protection(self):
        for word,dim,scope,target in [('未知院词','frequency','unknown-source','bid'),('用法余文','unclassified',None,'bid'),('bid','frequency',None,'qd'),('错误类别','route',None,'bid')]:
            cid=self.candidate(word,[self.own_version],dim,scope)
            self.assertEqual(self.review(self.api(self.other),cid=cid,target=target).status_code,400); self.assertEqual(self.detail()['revision'],1)

    def test_stop_diff_and_preview_cas(self):
        self.assertEqual(self.review().status_code,200); preview=self.detail(); self.assertEqual(self.publish(preview).status_code,200)
        draft=preview['draft_json']; draft['aliases'][0]['active']=False
        self.assertEqual(self.api(self.other).put('/api/v1/vocabulary/scopes/'+self.scope['scope_id']+'/draft',json=dict(revision=2,draft=draft)).status_code,200)
        self.assertEqual(self.publish(preview).status_code,409)
        stopped=self.detail(); self.assertEqual(next(x for x in stopped['diff'] if x['text']=='院频')['change'],'removed')
        self.assertEqual(self.publish(stopped).status_code,200)
        with self.connection() as conn:
            active=store.load_release(conn,store.get_scope(conn,self.scope['scope_id'])['active_release_id']); self.assertEqual(match_term('院频','frequency',active)['status'],'unknown')

    def test_admin_name_mapping_duplicate_cas(self):
        c=self.api(); path='/api/v1/vocabulary/scopes/'+self.scope['scope_id']+'/hospital'
        body=dict(revision=1,hospital_name='改名'+uuid.uuid4().hex,approval_basis='合成名称核对')
        self.assertEqual(self.api(self.other).patch(path,json=body).status_code,403)
        self.assertEqual(c.patch(path,json=body).status_code,200); self.assertEqual(c.patch(path,json=body).status_code,409)
        self.assertEqual(c.post('/api/v1/vocabulary/scopes',json={k:v for k,v in body.items() if k!='revision'}).status_code,409)
        with self.connection() as conn: self.assertEqual(store.get_scope(conn,self.scope['scope_id'])['hospital_name_key'],match_key(body['hospital_name']))

    def test_public_readonly_pagination(self):
        c=self.api(); response=c.get('/api/v1/vocabulary/scopes/public'); self.assertEqual(response.status_code,200,response.text)
        self.assertGreater(len(response.json()['data']['concepts']),0)
        self.assertEqual(c.put('/api/v1/vocabulary/scopes/public/draft',json=dict(revision=1,draft={})).status_code,400)
        self.candidate('第二词',[self.own_version])
        data=c.get('/api/v1/vocabulary/candidates',params=dict(scope_id=self.scope['scope_id'],limit=1,offset=1)).json()['data']
        self.assertEqual((data['total'],len(data['items'])),(2,1))
        self.assertEqual(c.get('/api/v1/vocabulary/candidates?limit=101').status_code,422)

    def test_publish_reconciles_edited_alias_but_never_reject(self):
        self.candidate('未分清的用法余文',[self.own_version],dim='unclassified')
        rejected=self.candidate('拒绝词',[self.own_version])
        self.assertEqual(self.review(action='reject',cid=rejected).status_code,200)
        self.assertEqual(self.review().status_code,200)
        draft=self.detail()['draft_json']
        draft['aliases'][0]['concept_id']='qd'
        draft['aliases'].append(dict(text='拒绝词',dimension='frequency',concept_id='bid',reason='合成医院明确用法'))
        self.assertEqual(self.api().put('/api/v1/vocabulary/scopes/'+self.scope['scope_id']+'/draft',json=dict(revision=2,draft=draft)).status_code,200)
        self.assertEqual(self.publish().status_code,200)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM terminology_candidates WHERE candidate_id=%s',(self.cid,)).fetchone()['status'],'published')
            self.assertEqual(conn.execute('SELECT status FROM terminology_candidates WHERE candidate_id=%s',(rejected,)).fetchone()['status'],'rejected')
        stopped=self.detail(); stopped['draft_json']['aliases'][0]['active']=False
        self.assertEqual(self.api().put('/api/v1/vocabulary/scopes/'+self.scope['scope_id']+'/draft',json=dict(revision=stopped['revision'],draft=stopped['draft_json'])).status_code,200)
        self.assertEqual(self.publish().status_code,200)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM terminology_candidates WHERE candidate_id=%s',(self.cid,)).fetchone()['status'],'pending')

    def test_publish_candidate_failure_rolls_back_pointer_release_and_review(self):
        self.assertEqual(self.review().status_code,200)
        with self.connection() as conn:
            conn.execute("""CREATE FUNCTION s5_publish_failure() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF NEW.status='published' THEN RAISE EXCEPTION 'synthetic publication failure'; END IF; RETURN NEW; END $$""")
            conn.execute('CREATE TRIGGER s5_publish_failure BEFORE UPDATE ON terminology_candidates FOR EACH ROW EXECUTE FUNCTION s5_publish_failure()')
        try:
            self.assertEqual(self.publish().status_code,500)
            with self.connection() as conn:
                self.assertIsNone(store.get_scope(conn,self.scope['scope_id'])['active_release_id'])
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM terminology_releases WHERE scope_id=%s',(self.scope['scope_id'],)).fetchone()['n'],0)
                self.assertEqual(conn.execute('SELECT status FROM terminology_candidates WHERE candidate_id=%s',(self.cid,)).fetchone()['status'],'draft')
        finally:
            with self.connection() as conn:
                conn.execute('DROP TRIGGER s5_publish_failure ON terminology_candidates')
                conn.execute('DROP FUNCTION s5_publish_failure()')
