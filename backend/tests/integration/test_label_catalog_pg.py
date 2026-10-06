"""Real persisted purpose/ACL/card freeze and exact gateway reads, disposable schema."""
from tests.support import test_env  # noqa: F401
import json
import os
import unittest
import uuid
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from app.services.material_blocks import label_catalog as cards
from app.services.material_blocks.label_sections import LabelReader
from app.services.document_retrieval_gateway import AuthorizationContext,RequestedScope,resolve_retrieval_scope
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from tests.unit.test_label_catalog import document


class CatalogPg(unittest.TestCase):
    def setUp(self):
        self.conn=psycopg.connect(os.environ['TEST_PG_DSN'],row_factory=dict_row)
        self.schema='label_catalog_'+uuid.uuid4().hex
        self.conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.conn.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
        self.conn.execute('''CREATE TABLE users(user_id text,role text,is_active bool,department text,display_name text,access_profile text);
            CREATE TABLE files(file_id text,file_sha256 text,lifecycle_status text);
            CREATE TABLE kb_documents(doc_id text,doc_title text,doc_type text,source_file_id text,is_searchable bool,
                kb_tier text,owner_user_id text,department_id text,visibility_scope text,
                active_parse_run_id text,active_retrieval_projection_id text,active_projection_hash text,
                retrieval_tier text,lifecycle_identity text,lifecycle_hash text,version_label text,
                source_version_state text,identity_card_state text,identity_card_revision int,
                identity_card_json jsonb,identity_card_draft_json jsonb);
            CREATE TABLE system_settings(setting_key text,setting_value_json text);
            CREATE TABLE general_runs(run_id text,user_id text,status text,skill_id text,skill_version_id text,run_purpose text,
                options_json text,inputs_json text,skill_version_snapshot_json text);
            CREATE TABLE skill_versions(skill_version_id text,skill_id text,is_published int);
            CREATE TABLE skill_kb_bindings(skill_id text,doc_id text,enabled bool,binding_role text);
            CREATE TABLE kb_chunks(kb_chunk_id text,doc_id text,parse_run_id text,projection_id text,retrieval_tier text,
                lifecycle_identity text,lifecycle_hash text,source_unit_id text,page_no int,paragraph_id text,chunk_order int,
                semantic_parent_id text,child_order_in_parent int,evidence_text text,evidence_text_hash text,section_path_json text,
                source_ref_json text,chunk_kind text);
            CREATE TABLE document_blocks(parse_run_id text,block_id text,block_kind text,role_hint text);
            CREATE TABLE document_tables(parse_run_id text,table_id text);
            CREATE TABLE document_table_cells(parse_run_id text,table_id text,row_id text);
            CREATE TABLE document_figures(parse_run_id text,figure_id text);
            INSERT INTO users VALUES ('actor','member',true,NULL,'Actor','standard');
            INSERT INTO files VALUES ('f','f','active');
            INSERT INTO skill_versions VALUES ('v','s',1);''')
        self.doc,self.live,self.hit=document(text='【用法用量】每日核对。\n【儿童用药】核对体重。\n【禁忌】过敏。')
        self.conn.execute('''INSERT INTO kb_documents VALUES ('d','opaque','drug_label','f',true,'system','actor',NULL,'system',
            'p','r','h','canonical',NULL,NULL,'v1','current','confirmed',2,%s::jsonb,NULL)''',(json.dumps(self.doc['card']),))
        self.plan=dict(medication_kb_lookup=True)
        self.conn.execute('''INSERT INTO general_runs VALUES ('run','actor','running','s','v','production_review',%s,'{}',%s)''',
            (json.dumps(dict(kb_scope=dict(doc_ids=[]))),json.dumps(dict(_material_plan_snapshot=dict(plan=self.plan)))))
        h=self.hit
        self.conn.execute('''INSERT INTO kb_chunks VALUES ('c','d','p','r','canonical',NULL,NULL,'u',1,'opaque',0,NULL,0,%s,%s,'[]',%s,'body')''',
            (h['text'],h['evidence_text_hash'],json.dumps(h['source_ref'])))
        self.row=dict(name='某药口服溶液',manufacturer='甲厂',specification='5mg',entry_id='a',classification='drug')
        self.conn.commit()

    def tearDown(self):
        self.conn.rollback()
        self.conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.conn.commit();self.conn.close()

    def freeze(self):cards.freeze(self.conn,'run','actor',[self.row])
    def read(self):return LabelReader(self.conn,'run','actor',HostReceiptRegistry(request_id='test',run_id='run'))(self.row)

    def test_unbound_label_reads_only_under_host_purpose(self):
        self.freeze()
        scope=resolve_retrieval_scope(self.conn,AuthorizationContext(kind='skill_run',actor_user_id='actor',persisted_run_id='run'),RequestedScope(all_readable=True))
        self.assertEqual(scope.canonical_scopes,())
        result=self.read()
        self.assertEqual(result['reason_codes'],[])
        self.assertEqual([h['section_name'] for h in result['results']],['用法用量','儿童用药','禁忌'])
        self.assertEqual(result['selection']['candidates'][0]['card_revision'],2)
        # ContextVar must have reset; ordinary search is still empty after reading.
        self.assertIsNone(cards.purpose_pins(self.conn,'run','actor'))

    def test_projected_identity_without_order_strength_freezes_and_reads(self):
        self.row.pop('manufacturer'); self.row.pop('specification')
        self.row['name_raw'] = '未结构化原始跨度'
        self.freeze()
        scope = cards.load_scope(self.conn, 'run', 'actor')
        self.assertEqual(len(scope['documents']), 1)
        result = self.read()
        self.assertEqual(result['matched_doc_ids'], ['d'])
        self.assertEqual(result['reason_codes'], [])
        self.assertNotIn('manufacturer', self.row)
        self.assertNotIn('specification', self.row)

    def test_default_excluded_label_never_enters_frozen_scope(self):
        self.conn.execute('ALTER TABLE kb_documents ADD COLUMN default_retrieval_excluded bool DEFAULT false')
        self.conn.execute('UPDATE kb_documents SET default_retrieval_excluded=true')
        self.freeze()
        self.assertEqual(cards.load_scope(self.conn, 'run', 'actor')['documents'], [])
        result = self.read()
        self.assertEqual(result['results'], [])
        self.assertEqual(result['reason_codes'], ['source_default_excluded'])

    def test_scope_frozen_once_and_new_medication_not_authorized(self):
        self.freeze();before=cards.load_scope(self.conn,'run','actor')
        cards.freeze(self.conn,'run','actor',[dict(name='别药')])
        self.assertEqual(before,cards.load_scope(self.conn,'run','actor'))
        self.assertNotIn('content',json.dumps(before))
        self.assertEqual(LabelReader(self.conn,'run','actor',HostReceiptRegistry(request_id='x',run_id='run'))(dict(name='别药'))['reason_codes'],['label_medication_not_frozen'])

    def test_acl_revocation_revision_and_source_drift_fail_closed(self):
        for mutation in ["UPDATE kb_documents SET kb_tier='personal',owner_user_id='other'", "UPDATE kb_documents SET identity_card_revision=3",
                         "UPDATE kb_documents SET active_retrieval_projection_id='new'", "UPDATE kb_documents SET source_version_state='superseded'"]:
            with self.subTest(mutation=mutation),self.conn.transaction(force_rollback=True):
                self.freeze();self.conn.execute(mutation)
                result=self.read();self.assertEqual(result['results'],[])
                self.assertTrue(set(result['reason_codes']) & {'label_access_denied','label_source_changed'})

    def test_unconfirmed_switch_is_visible_and_never_authorizes_originals(self):
        self.conn.execute("UPDATE kb_documents SET identity_card_state='pending',identity_card_draft_json=identity_card_json,identity_card_json=NULL")
        for preview in (False,True):
            with self.subTest(preview=preview),self.conn.transaction(force_rollback=True):
                self.conn.execute('INSERT INTO system_settings VALUES (%s,%s)',('drug_label_transition_v1',json.dumps(dict(unconfirmed_preview=preview))))
                self.freeze();scope=cards.load_scope(self.conn,'run','actor')
                self.assertEqual(scope['documents'],[])
                result=self.read();self.assertEqual(result['reason_codes'],['label_unconfirmed']);self.assertEqual(result['results'],[])
                self.assertEqual(bool(result['selection']['candidates']),preview)
                self.assertEqual(result['selection']['transition']['unconfirmed_preview'],preview)

    def test_non_declared_wrong_actor_and_terminal_runs_cannot_freeze(self):
        for field,value in [('status','success'),('user_id','other'),('skill_version_snapshot_json','{}')]:
            with self.subTest(field=field),self.conn.transaction(force_rollback=True):
                self.conn.execute(sql.SQL('UPDATE general_runs SET {}=%s').format(sql.Identifier(field)),(value,))
                self.freeze()
                with self.assertRaisesRegex(ValueError,'label_catalog_scope_unavailable'):cards.load_scope(self.conn,'run','actor')

    def test_hospital_preference_is_persisted_and_exact(self):
        self.row.pop('manufacturer');self.row.pop('specification')
        self.conn.execute("INSERT INTO system_settings VALUES ('drug_label_transition_v1',%s)",(json.dumps(dict(hospital_id='here')),))
        pref=dict(hospital_id='here',doc_id='d',card_revision=2,card_hash=self.doc['card_hash'],source_snapshot=self.doc['source_snapshot'])
        self.conn.execute("INSERT INTO system_settings VALUES ('drug_label_preferences_v1',%s)",(json.dumps(dict(revision=3,products={'p':pref})),))
        self.freeze();result=self.read()
        self.assertEqual(result['selection']['selection_reason'],'hospital_preferred_product')
        self.assertEqual(result['selection']['preferences_revision'],3)
