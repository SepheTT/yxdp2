"""Real PG transactions in a disposable schema within TEST_PG_DSN only."""
from tests.support import test_env  # noqa: F401
import concurrent.futures
import json
import os
import unittest
import uuid
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects.postgresql import dialect
from app.core.database_pg import migrate_document_identity_cards, kb_document_identity_events
from app.services.document_identity_extractor import load_document, load_identity_windows
from app.services.document_identity_service import mutate, view, IdentityError
from backend.tests.unit.test_document_identity_extractor import chunk


class Adapter:
    def __init__(self,conn): self.conn=conn
    def execute(self,statement): return self.conn.execute(str(statement))


class IdentityPgTests(unittest.TestCase):
    def setUp(self):
        self.schema='identity_'+uuid.uuid4().hex
        self.conn=psycopg.connect(os.environ['TEST_PG_DSN'],row_factory=dict_row)
        self.conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.conn.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
        self.conn.execute('''CREATE TABLE files(file_id text PRIMARY KEY,file_sha256 text);
            CREATE TABLE kb_documents(doc_id text PRIMARY KEY,source_file_id text,doc_title text,doc_type text,
            version_label text,effective_date text,active_parse_run_id text,active_retrieval_projection_id text,active_projection_hash text);
            CREATE TABLE kb_chunks(kb_chunk_id text,doc_id text,parse_run_id text,projection_id text,evidence_text text,
                source_ref_json text,source_unit_id text,page_no int,evidence_text_hash text,chunk_order int);
            CREATE TABLE system_settings(setting_key text PRIMARY KEY,setting_value_json text,updated_at text,updated_by text);
            CREATE TABLE document_parse_runs(parse_run_id text,source_file_id text,source_file_sha256 text);
            CREATE TABLE document_retrieval_projections(source_document_id text,parse_run_id text,projection_id text,projection_hash text);
            INSERT INTO files VALUES ('f','hash');
            INSERT INTO kb_documents VALUES ('d','f','某药片说明书','paper',NULL,NULL,'p','r','h');''')
        self.before=self.conn.execute('SELECT * FROM kb_documents').fetchone()
        migrate_document_identity_cards(Adapter(self.conn))
        migrate_document_identity_cards(Adapter(self.conn))
        self.conn.execute(str(CreateTable(kb_document_identity_events).compile(dialect=dialect())))
        c=chunk('【药品名称】通用名称：某药片\n【规格】5mg\n【生产企业】企业名称：甲厂\n【用法用量】每日一次')
        self.conn.execute('INSERT INTO kb_chunks VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
            ('c','d','p','r',c['text'],json.dumps(c['source_ref']),'u',1,c['evidence_text_hash'],0))
        self.conn.commit()

    def tearDown(self):
        self.conn.rollback()
        self.conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.conn.commit();self.conn.close()

    def act(self,action,**kw):
        rev=view(self.conn,'d')['revision']
        actor=kw.pop('actor','admin')
        with self.conn.transaction():
            return mutate(self.conn,'d',action=action,actor=actor,expected_revision=rev,
                operation_id=uuid.uuid4().hex,reason='核对原文',**kw)

    def test_identity_windows_filter_only_the_frozen_document_version(self):
        self.conn.execute("""INSERT INTO kb_chunks
            SELECT 'archived',doc_id,parse_run_id,'archived',evidence_text,source_ref_json,
                   source_unit_id,page_no,evidence_text_hash,chunk_order
              FROM kb_chunks WHERE kb_chunk_id='c'""")
        resolved = [load_document(self.conn, 'd')]
        windows = load_identity_windows(self.conn, resolved, pattern='通用名称', chunk_ids=['c', 'archived'])
        self.assertEqual([window['chunk_id'] for window in windows], ['c'])
        self.assertEqual(load_identity_windows(self.conn, resolved, chunk_ids=['archived']), [])
        self.assertEqual(load_identity_windows(self.conn, resolved, chunk_ids=[]), [])

    def test_product_cleanup_preview_reads_only_and_reports_field_diff(self):
        from scripts.ops.preview_identity_product_cleanup import preview
        self.act('extract')
        self.conn.execute("UPDATE kb_documents SET doc_type='drug_label',identity_card_draft_json=jsonb_set(identity_card_draft_json,'{product,manufacturer}','\"企业名称；甲厂\"')")
        before = self.conn.execute('SELECT * FROM kb_documents').fetchone()
        events = self.conn.execute('SELECT count(*) AS n FROM kb_document_identity_events').fetchone()['n']
        self.conn.commit()
        with self.conn.transaction():
            self.conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            result = preview(self.conn)
            self.assertEqual(result['changed_documents'], 1)
            self.assertEqual(result['changed_fields'], {'manufacturer': 1})
            self.assertEqual(result['documents'][0]['fields'], [dict(field='manufacturer', old='企业名称；甲厂', new='甲厂')])
            self.assertEqual(result['database_writes'], 0)
            # A real PostgreSQL read-only transaction enforces the safety claim.
            with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction), self.conn.transaction():
                self.conn.execute("UPDATE kb_documents SET doc_title='forbidden'")
        self.assertEqual(self.conn.execute('SELECT * FROM kb_documents').fetchone(), before)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM kb_document_identity_events').fetchone()['n'], events)

    def test_product_cleanup_preview_protects_manual_and_confirmed_cards(self):
        from scripts.ops.preview_identity_product_cleanup import preview
        self.act('extract')
        self.act('edit', patch={'product': {'manufacturer': '人工厂家'}})
        self.conn.execute("UPDATE kb_documents SET doc_type='drug_label'")
        self.conn.commit()
        with self.conn.transaction():
            self.conn.execute('SET TRANSACTION READ ONLY')
            result = preview(self.conn)
            self.assertEqual(result['changed_documents'], 0)
            self.assertEqual(result['skipped'], [dict(doc_id='d', reason='manual_edit_protected')])
        self.act('confirm')
        self.conn.commit()
        with self.conn.transaction():
            self.conn.execute('SET TRANSACTION READ ONLY')
            result = preview(self.conn)
            self.assertEqual(result['changed_documents'], 0)
            self.assertEqual(result['skipped'], [dict(doc_id='d', reason='confirmed_or_formal_card_protected')])

    def test_product_cleanup_preview_requires_read_only_transaction(self):
        from scripts.ops.preview_identity_product_cleanup import preview
        with self.assertRaisesRegex(ValueError, 'READ_ONLY_TRANSACTION_REQUIRED'):
            preview(self.conn)

    def test_product_cleanup_preview_compares_unconfirmed_formal_needs_review_separately(self):
        from scripts.ops.preview_identity_product_cleanup import preview
        self.act('extract')
        self.conn.execute("""UPDATE kb_documents SET doc_type='drug_label',
            identity_card_json=jsonb_set(identity_card_draft_json,'{product,manufacturer}','"企业名称；甲厂"'),
            identity_card_draft_json=NULL,identity_card_state='needs_review'""")
        before = self.conn.execute('SELECT * FROM kb_documents').fetchone()
        self.conn.commit()
        with self.conn.transaction():
            self.conn.execute('SET TRANSACTION READ ONLY')
            result = preview(self.conn)
            self.assertEqual(result['comparison_counts'], {'formal_needs_review': 1})
            self.assertEqual(result['compared_documents'], 1)
            self.assertEqual(result['changed_documents'], 1)
            self.assertEqual(result['skipped'], [])
            change = result['formal_needs_review'][0]
            self.assertEqual(change, result['documents'][0])
            self.assertEqual(change['compared_card'], 'formal')
            self.assertEqual(change['fields'], [dict(field='manufacturer', old='企业名称；甲厂', new='甲厂')])
        self.assertEqual(self.conn.execute('SELECT * FROM kb_documents').fetchone(), before)
        # Match the UI: if a draft exists, compare that currently displayed value.
        self.conn.execute("""UPDATE kb_documents SET identity_card_draft_json=
            jsonb_set(identity_card_json,'{product,manufacturer}','"待核对厂家"')""")
        self.conn.commit()
        with self.conn.transaction():
            self.conn.execute('SET TRANSACTION READ ONLY')
            change = preview(self.conn)['formal_needs_review'][0]
            self.assertEqual(change['compared_card'], 'draft')
            self.assertEqual(change['fields'][0]['old'], '待核对厂家')

    def test_product_cleanup_formal_needs_review_keeps_all_human_guards(self):
        from scripts.ops.preview_identity_product_cleanup import preview
        self.act('extract')
        base = self.conn.execute('SELECT identity_card_draft_json AS card FROM kb_documents').fetchone()['card']
        cases = [('confirmed', 'confirmed', None, None), ('confirmer', 'needs_review', 'reviewer', None),
                 ('confirmed_at', 'needs_review', None, '2026-11-11T00:00:00Z'),
                 ('formal_basis', 'needs_review', None, None), ('draft_basis', 'needs_review', None, None)]
        for label, state, actor, at in cases:
            with self.subTest(guard=label):
                card = json.loads(json.dumps(base))
                draft = None
                if label == 'formal_basis':
                    card['provenance']['product.manufacturer'] = {'manual_basis': '人工核对'}
                if label == 'draft_basis':
                    draft = json.loads(json.dumps(base))
                    draft['provenance']['product.manufacturer'] = {'manual_basis': '人工核对'}
                self.conn.execute('''UPDATE kb_documents SET doc_type='drug_label',identity_card_state=%s,
                    identity_confirmed_by=%s,identity_confirmed_at=%s,identity_card_json=%s::jsonb,
                    identity_card_draft_json=%s::jsonb''',
                    (state, actor, at, json.dumps(card), json.dumps(draft) if draft else None))
                self.conn.commit()
                with self.conn.transaction():
                    self.conn.execute('SET TRANSACTION READ ONLY')
                    result = preview(self.conn)
                    self.assertEqual(result['compared_documents'], 0)
                    self.assertEqual(result['formal_needs_review'], [])
                    self.assertEqual(len(result['skipped']), 1)
        # An edit event protects the whole document even without a manual_basis.
        self.act('edit', patch={'product': {'manufacturer': '人工厂家'}})
        self.conn.execute("""UPDATE kb_documents SET identity_card_draft_json=
            identity_card_draft_json-'provenance'""")
        self.conn.commit()
        with self.conn.transaction():
            self.conn.execute('SET TRANSACTION READ ONLY')
            result = preview(self.conn)
            self.assertEqual(result['compared_documents'], 0)
            self.assertEqual(result['skipped'], [dict(doc_id='d', reason='manual_edit_protected')])

    def test_legacy_same_file_system_review_recovers_without_rewriting_and_human_edit_does_not(self):
        self.act('extract'); self.act('confirm')
        self.conn.execute("INSERT INTO document_parse_runs VALUES ('p','f','hash')")
        self.conn.execute("INSERT INTO document_retrieval_projections VALUES ('d','p','r','h')")
        self.conn.execute("UPDATE kb_documents SET identity_card_json=jsonb_set(identity_card_json,'{source_snapshot}',(identity_card_json->'source_snapshot')-'source_file_id')")
        before=self.conn.execute("SELECT identity_card_json FROM kb_documents WHERE doc_id='d'").fetchone()['identity_card_json']
        self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='new-r',active_projection_hash='new-h'")
        # Persist the legacy activation receipt. New activation no longer
        # replaces a draft around a previously confirmed identity.
        from app.services.document_identity_extractor import generate_candidate
        from app.services.document_identity_service import _event
        row = load_document(self.conn, 'd')
        candidate = generate_candidate(self.conn, 'd', row=row)
        _event(self.conn, row, operation_id=uuid.uuid4().hex, action='extract', actor='system',
               reason='canonical activation', request_hash='legacy', after=candidate)
        self.conn.execute("""UPDATE kb_documents SET identity_card_draft_json=%s::jsonb,
            identity_card_state='needs_review',identity_card_revision=identity_card_revision+1 WHERE doc_id='d'""",
            (json.dumps(candidate, ensure_ascii=False),))
        self.assertEqual(view(self.conn,'d')['state'],'confirmed')
        self.assertEqual(self.conn.execute("SELECT identity_card_state FROM kb_documents WHERE doc_id='d'").fetchone()['identity_card_state'],'needs_review')
        self.assertEqual(self.conn.execute("SELECT identity_card_json FROM kb_documents WHERE doc_id='d'").fetchone()['identity_card_json'],before)
        self.act('preference',preferences_revision=0,hospital_id='hospital-a')
        self.assertEqual(view(self.conn,'d')['state'],'confirmed')
        with self.conn.transaction(force_rollback=True):
            self.conn.execute("UPDATE kb_documents SET identity_card_revision=identity_card_revision+1 WHERE doc_id='d'")
            self.assertEqual(view(self.conn,'d')['state'],'needs_review')
        edited = self.act('edit',patch={'publisher':'人工修改'})
        rev=edited['revision']
        mutate(self.conn,'d',action='extract',actor='system',expected_revision=rev,
            operation_id=uuid.uuid4().hex,reason='canonical activation')
        preserved = view(self.conn,'d')
        self.assertEqual(preserved['state'],'needs_review')
        self.assertEqual(preserved['revision'],rev)
        self.assertEqual(preserved['draft'],edited['draft'])

    def test_changed_file_never_recovers_legacy_confirmation(self):
        self.act('extract'); self.act('confirm')
        self.conn.execute("INSERT INTO document_parse_runs VALUES ('p','f','hash')")
        self.conn.execute("INSERT INTO document_retrieval_projections VALUES ('d','p','r','h')")
        self.conn.execute("UPDATE files SET file_sha256='changed'")
        self.assertEqual(view(self.conn,'d')['state'],'needs_review')

    def test_confirmed_metadata_can_be_edited_after_rebuild_without_reextracting(self):
        self.act('extract');self.act('confirm')
        self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='new-r'")
        value=self.act('edit',patch={'publisher':'人工核对的出版者'})
        self.assertEqual(value['state'],'needs_review')
        self.assertEqual(value['draft']['publisher'],'人工核对的出版者')

    def test_additive_schema_leaves_existing_columns_unchanged(self):
        after=self.conn.execute('SELECT * FROM kb_documents').fetchone()
        self.assertEqual({k:after[k] for k in self.before},self.before)
        self.assertEqual(after['identity_card_revision'],0)
        self.assertIsNone(after['identity_card_json'])
        self.assertIsNone(after['document_family_key'])
        self.assertEqual(after['source_version_state'],'current')

    def test_precheck_confirm_and_preferences_are_distinct_audited_actions(self):
        self.act('extract')
        self.assertEqual(view(self.conn,'d')['formal']['doc_type'],'paper')
        pre=self.act('precheck',reviewer_kind='claude_delegate',uncertainties=['厂家待药剂科确认'])
        self.assertIsNone(pre['card'])
        self.assertEqual(pre['draft']['precheck']['label'],'Claude 代核')
        self.assertEqual(pre['draft']['precheck']['actor'],'admin')
        v=self.act('confirm',actor='pharmacist')
        self.assertEqual(v['formal']['doc_type'],'drug_label')
        self.assertEqual(v['confirmed_by'],'pharmacist')
        self.assertEqual(v['card']['precheck']['actor'],'admin')
        self.assertEqual(v['card']['precheck']['uncertainties'],['厂家待药剂科确认'])
        self.act('preference',preferences_revision=0,hospital_id='hospital-a')
        v=view(self.conn,'d');self.assertEqual(v['preferences']['revision'],1)
        self.assertEqual(len(v['preferences']['products']),1)
        with self.assertRaisesRegex(IdentityError,'PREFERENCES_REVISION_CONFLICT'):
            self.act('preference',preferences_revision=0,hospital_id='hospital-a')
        self.act('preference',preferences_revision=1,hospital_id='hospital-a',enabled=False)
        self.assertEqual(view(self.conn,'d')['preferences']['products'],{})
        self.assertEqual([e['action'] for e in view(self.conn,'d')['events']],['preference','preference','confirm','precheck','extract'])

    def test_cas_dedup_and_operation_binding(self):
        kw=dict(action='extract',actor='admin',expected_revision=0,operation_id='op')
        mutate(self.conn,'d',**kw)
        mutate(self.conn,'d',**kw)
        self.assertEqual(view(self.conn,'d')['revision'],1)
        self.act('extract');self.assertEqual(view(self.conn,'d')['revision'],1)
        with self.assertRaisesRegex(IdentityError,'IDENTITY_REVISION_CONFLICT'):
            mutate(self.conn,'d',action='confirm',actor='admin',expected_revision=0,operation_id='x',reason='checked')
        with self.assertRaisesRegex(IdentityError,'IDENTITY_OPERATION_CONFLICT'):
            mutate(self.conn,'d',**{**kw,'actor':'another-admin'})
        self.assertEqual(len(view(self.conn,'d')['events']),1)

    def test_source_drift_rejects_stale_confirmation_and_keeps_confirmed_values(self):
        self.act('extract');self.act('confirm')
        old=view(self.conn,'d')['card']
        self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='new' WHERE doc_id='d'")
        self.assertEqual(view(self.conn,'d')['state'],'confirmed')
        self.act('extract')
        self.assertEqual(view(self.conn,'d')['card'],old)
        self.conn.execute("UPDATE files SET file_sha256='changed'")
        with self.assertRaisesRegex(IdentityError,'IDENTITY_SOURCE_CHANGED'):
            self.act('confirm')
        self.assertEqual(view(self.conn,'d')['confirmed_by'],'admin')

    def test_edit_preserves_anchors_and_invalidates_precheck(self):
        self.act('extract');self.act('precheck',reviewer_kind='claude_delegate')
        before=view(self.conn,'d')['draft']['sections']
        v=self.act('edit',patch={'product':{'manufacturer':'乙厂'}})
        self.assertNotIn('precheck',v['draft'])
        self.assertEqual(v['draft']['sections'],before)
        with self.assertRaisesRegex(IdentityError,'INVALID_IDENTITY_PATCH'):
            self.act('edit',patch={'source_snapshot':{}})
        self.assertEqual(view(self.conn,'d')['formal']['doc_type'],'paper')
        self.assertEqual(v['draft']['provenance']['product.manufacturer']['actor'],'admin')

    def test_two_connections_only_one_revision_wins(self):
        self.act('extract');self.conn.commit()
        rev=view(self.conn,'d')['revision'];self.conn.commit()
        def worker(n):
            with psycopg.connect(os.environ['TEST_PG_DSN'],row_factory=dict_row) as conn:
                conn.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
                try:
                    mutate(conn,'d',action='confirm',actor=f'admin-{n}',expected_revision=rev,
                        operation_id=f'confirm-{n}',reason='核对')
                    return 'ok'
                except IdentityError as exc:
                    return str(exc)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(worker,[1,2]))
        self.assertCountEqual(results,['ok','IDENTITY_REVISION_CONFLICT'])
        self.assertEqual(len(view(self.conn,'d')['events']),2)

    def test_revisiting_source_pair_reuses_candidate_without_duplicate_extraction(self):
        self.conn.execute("UPDATE kb_documents SET doc_type='drug_label'")
        self.act('extract'); self.act('confirm')
        self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='new' WHERE doc_id='d'")
        self.act('extract')
        self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='r' WHERE doc_id='d'")
        v=self.act('extract')
        self.assertEqual(v['draft']['source_snapshot']['projection_id'],'r')
        self.assertEqual([e['action'] for e in v['events']].count('extract'),2)
        self.assertEqual(v['events'][0]['action'],'extract_reuse')
        self.act('confirm')

    def test_batch_type_change_reextracts_sections_and_retains_confirmed_history(self):
        from app.services.library_doc_type_service import change_file_doc_type
        self.conn.execute("ALTER TABLE files ADD COLUMN lifecycle_status text DEFAULT 'active'")
        self.conn.execute("UPDATE kb_documents SET doc_type='other',doc_title='不带类型的文件名'")
        first=self.act('extract')
        self.assertEqual(first['draft']['sections'],[])
        self.act('precheck')
        change_file_doc_type(self.conn,file_id='f',doc_type='drug_label',actor='admin',is_admin=True,
            batch_id=str(uuid.uuid4()),reason='纠正分类')
        self.assertIsNone(view(self.conn,'d')['draft'])
        new=self.act('extract')
        self.assertTrue(any(s['state']=='ready' and s['section_name']=='用法用量' for s in new['draft']['sections']))
        self.assertNotIn('precheck',new['draft'])
        self.assertNotEqual(first['draft']['extraction_key'],new['draft']['extraction_key'])
        self.assertEqual(self.act('extract')['revision'],new['revision'])
        self.act('confirm')
        confirmed=self.conn.execute("SELECT identity_card_json FROM kb_documents WHERE doc_id='d'").fetchone()['identity_card_json']
        change_file_doc_type(self.conn,file_id='f',doc_type='other',actor='admin',is_admin=True,
            batch_id=str(uuid.uuid4()),reason='纠正分类')
        v=view(self.conn,'d')
        self.assertEqual({k:value for k,value in v['card'].items() if k != 'proposed_changes'},confirmed)
        self.assertEqual(v['state'],'needs_review')
        self.assertIsNone(v['draft'])
        restored=self.act('extract')
        self.assertEqual(restored['draft']['sections'],[])
        self.assertEqual(restored['events'][0]['action'],'extract_reuse')

    def test_legacy_extraction_event_cannot_reuse_wrong_mode(self):
        from app.services.document_identity_extractor import digest, EXTRACTOR_VERSION
        self.conn.execute("UPDATE kb_documents SET doc_type='other',doc_title='不带类型的文件名'")
        first=self.act('extract')
        legacy=digest(['d',first['source_snapshot'],EXTRACTOR_VERSION])
        self.conn.execute("UPDATE kb_document_identity_events SET payload_json=jsonb_set(payload_json,'{extraction_key}',to_jsonb(%s::text))",(legacy,))
        self.conn.execute("UPDATE kb_documents SET doc_type='drug_label'")
        v=self.act('extract')
        self.assertTrue(v['draft']['sections'])
        self.assertEqual(v['events'][0]['action'],'extract')

    def test_missing_fields_may_confirm_but_cannot_set_hospital_preference(self):
        self.act('extract');self.act('edit',patch={'product':{'manufacturer':None}});self.act('confirm')
        self.assertIn('missing_manufacturer',view(self.conn,'d')['card']['issues'])
        with self.assertRaisesRegex(IdentityError,'EXACT_PRODUCT_FIELDS_REQUIRED'):
            self.act('preference',preferences_revision=0,hospital_id='hospital-a')

    def test_view_does_not_leak_other_documents_hospital_products(self):
        self.conn.execute("INSERT INTO system_settings VALUES ('drug_label_preferences_v1',%s,'now','admin')", (json.dumps({'revision':3,'products':{'private':{'doc_id':'hidden','manufacturer':'secret'},'own':{'doc_id':'d','hospital_id':'here'}}}),))
        prefs=view(self.conn,'d')['preferences']
        self.assertEqual(prefs['revision'],3)
        self.assertEqual(list(prefs['products']),['own'])

    def test_readonly_candidate_cli_does_not_persist_or_confirm(self):
        import importlib.util
        from pathlib import Path
        from unittest.mock import patch
        from psycopg.conninfo import make_conninfo
        self.conn.commit()
        before=self.conn.execute('SELECT * FROM kb_documents').fetchone()
        output=Path('.codex-out')/('candidate-test-'+uuid.uuid4().hex+'.json')
        spec=importlib.util.spec_from_file_location('identity_preview_script',Path(__file__).resolve().parents[3]/'scripts'/'document_identity_candidates.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        dsn=make_conninfo(os.environ['TEST_PG_DSN'],options='-csearch_path='+self.schema)
        try:
            with patch('sys.argv',['preview','--dsn',dsn,'--expected-count','1','--output',str(output)]),patch('app.core.config._load_env_file',side_effect=AssertionError('must not read .env')):
                module.main()
            result=json.loads(output.read_text())
            self.assertTrue(result['read_only']);self.assertEqual(result['confirmed'],0)
            self.assertEqual(result['total'],1)
            self.assertEqual(self.conn.execute('SELECT * FROM kb_documents').fetchone(),before)
            self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM kb_document_identity_events').fetchone()['n'],0)
        finally:
            output.unlink(missing_ok=True)

    def test_confirmed_card_has_one_formal_owner_and_can_open_revision_draft(self):
        self.act('extract');self.act('confirm')
        stored=self.conn.execute("SELECT identity_card_json FROM kb_documents WHERE doc_id='d'").fetchone()['identity_card_json']
        self.assertNotIn('proposed_changes',stored)
        before=view(self.conn,'d')['card']
        self.act('edit')
        v=view(self.conn,'d')
        self.assertEqual(v['card'],before)
        self.assertIsNotNone(v['draft'])
        self.assertEqual(v['state'],'needs_review')
        self.act('edit',patch={'proposed_changes':{'version_label':'v2'},'product':{'manufacturer':'乙厂'}})
        self.assertEqual(view(self.conn,'d')['formal']['version_label'],None)
        self.act('confirm')
        self.assertEqual(view(self.conn,'d')['formal']['version_label'],'v2')
