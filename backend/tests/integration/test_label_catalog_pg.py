"""Real persisted purpose/ACL/card freeze and exact gateway reads, disposable schema."""
from tests.support import test_env  # noqa: F401
import json
import os
import threading
import time
import unittest
import uuid
from unittest.mock import patch
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from app.services.material_blocks import label_catalog as cards
from app.services.material_blocks.label_sections import LabelReader
from app.services.document_retrieval_gateway import AuthorizationContext,RequestedScope,resolve_retrieval_scope
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.document_identity_extractor import load_document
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
                identity_card_json jsonb,identity_card_draft_json jsonb,
                default_retrieval_excluded bool NOT NULL DEFAULT false);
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
            CREATE TABLE document_parse_runs(parse_run_id text,source_file_id text,source_file_sha256 text,source_document_id text,ocr_quality_json jsonb);
            CREATE TABLE document_retrieval_projections(source_document_id text,parse_run_id text,projection_id text,projection_hash text);
            CREATE TABLE kb_document_identity_events(doc_id text,after_revision int,action text,actor text,reason text,payload_json jsonb);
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
        registry=HostReceiptRegistry(request_id='rebuilt',run_id='run')
        result=LabelReader(self.conn,'run','actor',registry)(self.row)
        self.assertEqual(result['reason_codes'],[])
        self.assertEqual([h['section_name'] for h in result['results']],['用法用量','儿童用药','禁忌'])
        self.assertEqual(result['selection']['candidates'][0]['card_revision'],2)
        # ContextVar must have reset; ordinary search is still empty after reading.
        self.assertIsNone(cards.purpose_pins(self.conn,'run','actor'))

    def test_deleted_file_is_excluded_from_every_live_channel_despite_stale_flags(self):
        from app.services.library_access_service import resolve_readable_doc_ids_for_skill
        self.freeze()
        self.conn.execute("INSERT INTO skill_kb_bindings VALUES ('s','d',true,'reference')")
        self.conn.execute("UPDATE general_runs SET options_json=%s", (json.dumps(dict(kb_scope=dict(doc_ids=['d']))),))
        self.conn.execute("UPDATE files SET lifecycle_status='deleted'")
        # An unknown identity on a deleted file must not make the live catalogue incomplete.
        self.conn.execute("UPDATE kb_documents SET identity_card_state='pending'")
        self.assertTrue(self.conn.execute('SELECT is_searchable FROM kb_documents').fetchone()['is_searchable'])
        self.assertEqual(cards.inventory(self.conn, 'actor'), [])
        self.assertTrue(cards.catalog_complete(self.conn, 'actor'))
        self.assertEqual(resolve_readable_doc_ids_for_skill(self.conn, user_id='actor', skill_id='s'), [])
        for kind in ('user_chat', 'skill_run'):
            scope = resolve_retrieval_scope(self.conn, AuthorizationContext(kind=kind,
                actor_user_id='actor', persisted_run_id='run' if kind=='skill_run' else None),
                RequestedScope(requested_doc_ids=('d',), all_readable=True))
            self.assertEqual(scope.canonical_scopes, ())
            self.assertEqual(scope.denied_requested_ids, ('d',))
        # Source QA keeps a persisted source-run pin; it must not bypass deletion.
        self.conn.execute('''CREATE TABLE chat_sessions(session_id text,user_id text,document_context_json text);
            ALTER TABLE document_parse_runs ADD COLUMN distillation_run_id text;
            CREATE TABLE distilled_document_versions(version_id text,run_id text);
            INSERT INTO chat_sessions VALUES ('chat','actor','{"source_run_id":"source"}');
            INSERT INTO document_parse_runs(distillation_run_id,source_document_id) VALUES ('source','d');''')
        scope = resolve_retrieval_scope(self.conn, AuthorizationContext(kind='user_chat',
            actor_user_id='actor', session_id='chat'), RequestedScope(document_source_run_ids=('source',)))
        self.assertEqual(scope.document_source_scopes, ())
        self.assertEqual(scope.denied_source_run_ids, ('source',))
        self.assertFalse(self.read()['results'])

    def test_qualified_products_use_same_record_and_generic_tool_selection(self):
        from app.services.tool_runtime import reference_data_tools as tools
        from app.services.patient_record_medication_projection import parse_cell
        for stem, qualifier in [('注射用紫杉醇','白蛋白结合型'), ('注射用某药','冻干型'),
                ('某药注射液','脂质体'), ('某药片','II'), ('复方氨基酸注射液','9AA')]:
            with self.subTest(qualifier=qualifier):
                name = stem + '（' + qualifier + '）'
                card = json.loads(json.dumps(self.doc['card']))
                card['product'].update(generic_name=name, dosage_form=cards.name_form(name)[1])
                self.conn.execute('UPDATE kb_documents SET identity_card_json=%s::jsonb WHERE doc_id=\'d\'', (json.dumps(card),))
                other = json.loads(json.dumps(card))
                other['product']['generic_name'] = stem + '(I)'
                # Clone the fixture metadata; no original read is authorized for this competing card.
                self.conn.execute("DELETE FROM kb_documents WHERE doc_id='other'")
                self.conn.execute('''INSERT INTO kb_documents SELECT 'other',doc_title,doc_type,source_file_id,is_searchable,
                    kb_tier,owner_user_id,department_id,visibility_scope,active_parse_run_id,active_retrieval_projection_id,
                    active_projection_hash,retrieval_tier,lifecycle_identity,lifecycle_hash,version_label,
                    source_version_state,identity_card_state,identity_card_revision,%s::jsonb,NULL,default_retrieval_excluded
                    FROM kb_documents WHERE doc_id='d' ''', (json.dumps(other),))
                self.conn.execute('UPDATE general_runs SET options_json=%s',
                    (json.dumps(dict(kb_scope=dict(doc_ids=[]))),))
                self.row = dict(parse_cell(name + ' 5 mg'), entry_id='a', classification='drug')
                self.freeze()
                result = self.read()
                self.assertEqual(result['reason_codes'], [])
                self.assertEqual(result['matched_doc_ids'], ['d'])
                with patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])):
                    built, _, _ = self.generic_tool()
                    exact = built.dispatch('read_drug_label', dict(name=name, sections=['用法用量'])).payload
                    self.assertTrue(exact['results'])
                    ambiguous = built.dispatch('read_drug_label', dict(name=stem, sections=['用法用量'])).payload
                    self.assertFalse(ambiguous['results'])
                    self.assertIn('needs_product_confirmation', ambiguous['reason_codes'])
                # Restore the declared record entry between iterations.
                self.conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s',
                    (json.dumps(dict(_material_plan_snapshot=dict(plan=self.plan))),))

    def test_record_strength_normalization_freezes_and_reads_original_card(self):
        self.doc['card']['product']['specifications'] = ['10毫克']
        self.conn.execute('UPDATE kb_documents SET identity_card_json=%s::jsonb',
            (json.dumps(self.doc['card']),))
        self.row['specification'] = '10mg'
        self.freeze()
        result = self.read()
        self.assertEqual(result['matched_doc_ids'], ['d'])
        self.assertEqual(result['reason_codes'], [])
        self.assertEqual(result['results'][0]['content'], '【用法用量】每日核对。\n')
        stored = self.conn.execute('SELECT identity_card_json FROM kb_documents').fetchone()
        self.assertEqual(stored['identity_card_json']['product']['specifications'], ['10毫克'])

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
                         "UPDATE files SET file_sha256='changed'", "UPDATE kb_documents SET source_version_state='superseded'"]:
            with self.subTest(mutation=mutation),self.conn.transaction(force_rollback=True):
                self.freeze();self.conn.execute(mutation)
                result=self.read();self.assertEqual(result['results'],[])
                self.assertTrue(set(result['reason_codes']) & {'label_access_denied','label_source_changed'})

    def test_rebuilt_label_relocates_sections_without_reconfirming_or_rewriting_card(self):
        self.freeze()
        original=self.conn.execute("SELECT identity_card_json FROM kb_documents WHERE doc_id='d'").fetchone()['identity_card_json']
        self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='new',active_projection_hash='new-h'")
        self.conn.execute("UPDATE kb_chunks SET projection_id='new',kb_chunk_id='new-c'")
        registry=HostReceiptRegistry(request_id='rebuilt',run_id='run')
        result=LabelReader(self.conn,'run','actor',registry)(self.row)
        self.assertTrue(result['results'])
        self.assertEqual(result['reason_codes'],[])
        self.assertEqual({receipt.projection_id for receipt in registry.receipts},{'new'})
        self.assertEqual(self.conn.execute("SELECT identity_card_json FROM kb_documents WHERE doc_id='d'").fetchone()['identity_card_json'],original)

    def test_missing_rebuilt_slice_is_explicit_and_does_not_revoke_file_confirmation(self):
        self.freeze();self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='empty'")
        result=self.read()
        self.assertEqual(result['results'],[])
        self.assertIn('label_projection_incomplete',result['reason_codes'])
        self.assertEqual(cards.qualifies(load_document(self.conn,'d'),self.conn),None)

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

    def connection(self):
        return psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row,
            options=f'-csearch_path={self.schema} -cstatement_timeout=5000', connect_timeout=2)

    def generic_tool(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
        from tests.unit.test_reference_tool_availability import version
        meta = version('read_drug_label')
        self.conn.execute('ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS execution_protocol text, ADD COLUMN IF NOT EXISTS tool_runtime_tools_json text')
        self.conn.execute('UPDATE skill_versions SET execution_protocol=%s,tool_runtime_tools_json=%s',
            ('tool_runtime_v1', json.dumps(meta['tool_runtime_tools_json'])))
        self.conn.execute("UPDATE general_runs SET skill_version_snapshot_json='{}'")
        dispatch = SandboxDispatchContext(session=None, warnings=[], trace_steps=[], emit=lambda *a, **k: None,
            strategy={}, version_meta=meta, host_conn=self.conn)
        built = _build_tool_runtime_tool_set(run_ctx=RunToolContext(run_id='run', user_id='actor', is_admin=False),
            dispatch_ctx=dispatch, sandbox_available=False)
        return built, dispatch, meta

    def test_generic_tool_no_package_reads_and_authorizes_confirmed_original(self):
        from app.services.tool_runtime import reference_data_tools as tools
        from app.services.check_items_contract import authorize_source
        with patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])):
            built, dispatch, meta = self.generic_tool()
            self.assertIn('read_drug_label', built.executors)
            self.assertEqual(tools.reference_package_warnings(meta, conn=self.conn, actor='actor'), [])
            dispatch.knowledge_receipt_registry.windowed_delivery = True
            payload = built.dispatch('read_drug_label', dict(name=self.row['name'], route='口服', spec='5mg',
                approval_number='国药准字H20250001', sections=['用法用量'])).payload
            [hit] = payload['results']
            self.assertEqual((hit['source'], hit['content']), ('本院说明书', '【用法用量】每日核对。\n'))
            # The run keeps card identities only; anchors are read from the hash-checked live card.
            frozen = cards.load_tool_scope(self.conn, 'run', 'actor')['documents']
            self.assertTrue(frozen and all('sections' not in d['card'] for d in frozen))
            registry = dispatch.knowledge_receipt_registry
            receipt = registry.get(hit['source_ref'])
            self.assertEqual((receipt.channel, receipt.document_id), ('confirmed_label', 'd'))
            source = registry.delivery_windows[hit['source_ref']]['source']
            self.assertIsNone(authorize_source(source, hit['source_ref'], registry=registry, run_id='run',
                context={'user_id':'actor'}, conn=self.conn, delivery=None))
            with self.conn.transaction(force_rollback=True):
                self.conn.execute("UPDATE kb_documents SET kb_tier='personal',owner_user_id='other'")
                self.assertEqual(authorize_source(source, hit['source_ref'], registry=registry, run_id='run',
                    context={'user_id':'actor'}, conn=self.conn, delivery=None), 'check_items_reference_access_or_content_changed')
            self.assertIsNone(cards.purpose_pins(self.conn, 'run', 'actor'))
            self.assertFalse(dispatch.reference_tool_gaps)

    def test_generic_tool_strength_conversion_selects_persisted_original(self):
        from app.services.tool_runtime import reference_data_tools as tools
        self.doc['card']['product']['specifications'] = ['0.25g（按C16H17N3O4S计）']
        self.conn.execute('UPDATE kb_documents SET identity_card_json=%s::jsonb',
            (json.dumps(self.doc['card']),))
        with patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])):
            built, dispatch, _ = self.generic_tool()
            payload = built.dispatch('read_drug_label', dict(name=self.row['name'], spec='250mg',
                sections=['用法用量'])).payload
            [hit] = payload['results']
            self.assertEqual((hit['source'], hit['content']), ('本院说明书', '【用法用量】每日核对。\n'))
            self.assertEqual(dispatch.knowledge_receipt_registry.get(hit['source_ref']).document_id, 'd')

    def test_generic_tool_unreadable_or_unconfirmed_catalogue_is_unavailable(self):
        from app.services.tool_runtime import reference_data_tools as tools
        for mutation in ("identity_card_state='pending'", "source_version_state='superseded'",
                'default_retrieval_excluded=true', "kb_tier='personal',owner_user_id='other'"):
            with self.subTest(mutation=mutation), self.conn.transaction(force_rollback=True), \
                    patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])):
                self.conn.execute('UPDATE kb_documents SET ' + mutation)
                built, dispatch, meta = self.generic_tool()
                self.assertNotIn('read_drug_label', built.executors)
                self.assertIn('已确认本院说明书', dispatch.reference_tool_gaps['read_drug_label']['notice'])
                self.assertTrue(tools.reference_package_warnings(meta, conn=self.conn, actor='actor'))

    def test_generic_tool_live_acl_and_replacement_rechecked_before_original_read(self):
        from app.services.tool_runtime import reference_data_tools as tools
        from app.services import document_retrieval_gateway as gateway
        for mutation in ("kb_tier='personal',owner_user_id='other'", "source_version_state='superseded'", 'identity_card_revision=3'):
            with self.subTest(mutation=mutation), self.conn.transaction(force_rollback=True), \
                    patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])):
                built, dispatch, _ = self.generic_tool()
                self.conn.execute('UPDATE kb_documents SET ' + mutation)
                with patch.object(gateway, 'fetch_evidence', wraps=gateway.fetch_evidence) as fetch:
                    payload = built.dispatch('read_drug_label', dict(name=self.row['name'], sections=['用法用量'])).payload
                self.assertEqual(payload['results'], [])
                self.assertTrue(set(payload['reason_codes']) & {'label_access_denied', 'label_source_changed'})
                fetch.assert_not_called()

    def test_generic_tool_missing_section_does_not_disable_other_hospital_reads(self):
        from app.services.tool_runtime import reference_data_tools as tools
        with patch.object(tools, 'label_package', return_value=(None, ['label_package_unavailable'])):
            built, dispatch, _ = self.generic_tool()
            for name, sections in [('不存在的药片', ['用法用量']), (self.row['name'], ['适应症'])]:
                missing = built.dispatch('read_drug_label', dict(name=name, sections=sections)).payload
                self.assertEqual(missing['results'], [])
                if name == self.row['name']:
                    self.assertIn('label_section_missing:适应症', missing['reason_codes'])
                    self.assertNotIn('label_package_unavailable', missing['reason_codes'])
                else:
                    self.assertIn('label_package_unavailable', missing['reason_codes'])
                self.assertFalse(dispatch.reference_tool_gaps)
            hit = built.dispatch('read_drug_label', dict(name=self.row['name'], sections=['用法用量'])).payload
            self.assertTrue(hit['results'])
            self.assertNotIn('reference_package_short_circuit', hit)

    def test_absence_completeness_is_request_scoped_for_record_and_tool(self):
        from app.services.tool_runtime import reference_data_tools as tools
        # Keep a readable confirmed label so package absence cannot hide the tool.
        self.conn.execute('''INSERT INTO kb_documents SELECT 'pending',doc_title,doc_type,source_file_id,is_searchable,
            kb_tier,owner_user_id,department_id,visibility_scope,active_parse_run_id,active_retrieval_projection_id,
            active_projection_hash,retrieval_tier,lifecycle_identity,lifecycle_hash,version_label,source_version_state,
            'pending',1,NULL,%s::jsonb,default_retrieval_excluded FROM kb_documents WHERE doc_id='d' ''',
            (json.dumps(dict(product=dict(generic_name='无关药片',approval_number='OTHER'))),))
        absent = dict(self.row, name='缺货药片',approval_number='REQUEST')
        # A related draft has the more specific "unconfirmed" refusal.
        # A nameless draft with an unrelated approval does not mask absence.
        for product, expected, complete in [
                (dict(generic_name='无关药片',approval_number='OTHER'), 'no_drug_label', True),
                (dict(generic_name='缺货药注射液',approval_number='OTHER'), 'label_unconfirmed', False),
                (dict(generic_name='无关药片',approval_number='REQUEST'), 'label_unconfirmed', False),
                (dict(approval_number='OTHER'), 'no_drug_label', True)]:
            with self.subTest(product=product), self.conn.transaction(force_rollback=True):
                self.conn.execute("UPDATE kb_documents SET identity_card_draft_json=%s::jsonb WHERE doc_id='pending'",
                    (json.dumps(dict(product=product)),))
                self.assertEqual(cards.catalog_complete(self.conn, 'actor', absent), complete)
                cards.freeze(self.conn,'run','actor',[absent])
                record = LabelReader(self.conn,'run','actor',HostReceiptRegistry(request_id='test',run_id='run'))(absent)
                self.assertEqual(record['reason_codes'],[expected])
                self.assertEqual(record['results'], [])
                with patch.object(tools,'label_package',return_value=(None,['label_package_unavailable'])):
                    built,dispatch,_=self.generic_tool()
                    result=built.dispatch('read_drug_label',dict(name=absent['name'],approval_number='REQUEST',sections=['适应症'])).payload
                self.assertIn(expected,result['reason_codes'])
                self.assertEqual(result['results'], [])
                self.assertFalse(dispatch.reference_tool_gaps)

    def test_generic_tool_scope_never_replaces_record_selections(self):
        self.freeze()
        record_scope = cards.load_scope(self.conn, 'run', 'actor')
        built, _, _ = self.generic_tool()
        # Restore the record declaration changed by the synthetic tool helper.
        self.conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s',
            (json.dumps(dict(_material_plan_snapshot=dict(plan=self.plan))),))
        self.assertEqual(cards.load_scope(self.conn, 'run', 'actor'), record_scope)
        self.assertEqual(self.read()['matched_doc_ids'], ['d'])
        self.assertEqual(LabelReader(self.conn, 'run', 'actor', HostReceiptRegistry(request_id='x', run_id='run'))(
            dict(name='别药'))['reason_codes'], ['label_medication_not_frozen'])

    def test_three_open_run_transactions_read_same_two_cards(self):
        # Distinct runs share two confirmed cards. All readers must finish
        # while every host transaction remains open, including its freeze.
        doc, _, hit = document('d2', name='另药口服溶液',
            text='【用法用量】每日核对。\n【儿童用药】核对体重。\n【禁忌】过敏。')
        for section in doc['card']['sections']:
            for anchor in section['fragments']:
                anchor['chunk_id'] = 'c2'
        self.conn.execute('''INSERT INTO kb_documents SELECT 'd2',doc_title,doc_type,source_file_id,is_searchable,
            kb_tier,owner_user_id,department_id,visibility_scope,active_parse_run_id,active_retrieval_projection_id,
            active_projection_hash,retrieval_tier,lifecycle_identity,lifecycle_hash,version_label,
            source_version_state,identity_card_state,identity_card_revision,%s::jsonb,NULL FROM kb_documents WHERE doc_id='d' ''',
            (json.dumps(doc['card']),))
        self.conn.execute('''INSERT INTO kb_chunks SELECT 'c2','d2',parse_run_id,projection_id,retrieval_tier,
            lifecycle_identity,lifecycle_hash,source_unit_id,page_no,paragraph_id,chunk_order,semantic_parent_id,
            child_order_in_parent,%s,%s,section_path_json,%s,chunk_kind FROM kb_chunks WHERE kb_chunk_id='c' ''',
            (hit['text'],hit['evidence_text_hash'],json.dumps(hit['source_ref'])))
        rows = [self.row, {**self.row, 'name':'另药口服溶液'}]
        runs = ['run-1','run-2','run-3']
        for run in runs:
            self.conn.execute("INSERT INTO general_runs SELECT %s,user_id,status,skill_id,skill_version_id,run_purpose,'{}',inputs_json,skill_version_snapshot_json FROM general_runs WHERE run_id='run'", (run,))
        self.conn.commit()
        start = threading.Barrier(3, timeout=3)
        release = threading.Event()
        finished = [threading.Event() for _ in runs]
        errors, results, pids = [], [], []
        def read(index, run):
            try:
                with self.connection() as conn:
                    pids.append(conn.info.backend_pid)
                    cards.freeze(conn, run, 'actor', rows)
                    reader = LabelReader(conn, run, 'actor', HostReceiptRegistry(request_id=run,run_id=run))
                    start.wait()
                    results.append([reader(row) for row in rows])
                    finished[index].set()
                    if not release.wait(5):
                        raise TimeoutError('host release deadline')
                    conn.rollback()
            except BaseException as exc:
                errors.append(type(exc).__name__)
                finished[index].set()
        threads = [threading.Thread(target=read,args=(i,run),daemon=True) for i,run in enumerate(runs)]
        before = time.monotonic()
        for thread in threads:
            thread.start()
        try:
            for done in finished:
                self.assertTrue(done.wait(3), 'concurrent card read did not finish')
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 3)
            self.assertLess(time.monotonic()-before, 3)
            for pair in results:
                self.assertEqual([r['matched_doc_ids'] for r in pair], [['d'],['d2']])
                for result in pair:
                    self.assertEqual(result['reason_codes'], [])
                    self.assertTrue(result['results'])
            with self.connection() as monitor:
                self.assertEqual(monitor.execute('SELECT pid FROM pg_stat_activity WHERE pid=ANY(%s) AND cardinality(pg_blocking_pids(pid))>0', (pids,)).fetchall(), [])
        finally:
            release.set()
            for thread in threads:
                thread.join(6)
            self.assertTrue(all(not t.is_alive() for t in threads))

    def test_legacy_exclusive_document_lock_has_real_blocker_and_bounded_failure(self):
        self.freeze(); self.conn.commit()
        entered = threading.Event()
        pids, errors = [], []
        def read():
            try:
                with self.connection() as conn:
                    pids.append(conn.info.backend_pid)
                    entered.set()
                    LabelReader(conn,'run','actor',HostReceiptRegistry(request_id='blocked',run_id='run'))(self.row)
            except Exception as exc:
                errors.append(type(exc))
        with self.connection() as owner, self.connection() as monitor:
            load_document(owner, 'd', lock=True)  # Old LabelReader lock, or an administrator edit.
            thread = threading.Thread(target=read, daemon=True)
            before = time.monotonic()
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                deadline = time.monotonic()+.8
                observed = False
                while time.monotonic()<deadline:
                    row = monitor.execute('SELECT wait_event,pg_blocking_pids(pid) AS blockers FROM pg_stat_activity WHERE pid=%s',(pids[0],)).fetchone()
                    monitor.commit()
                    if row and row['wait_event']=='transactionid' and owner.info.backend_pid in row['blockers']:
                        observed = True
                        break
                    time.sleep(.01)
                self.assertTrue(observed, 'missing PostgreSQL transactionid blocker evidence')
                thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(errors, [psycopg.errors.LockNotAvailable])
                self.assertLess(time.monotonic()-before, 3)
            finally:
                owner.rollback()
                thread.join(6)

    def test_read_protects_card_and_file_but_allows_document_fk_writes(self):
        self.conn.execute('ALTER TABLE kb_documents ADD PRIMARY KEY (doc_id)')
        self.conn.execute('CREATE TABLE label_reference(doc_id text REFERENCES kb_documents(doc_id))')
        self.freeze(); self.conn.commit()
        self.assertEqual(self.read()['reason_codes'], [])
        with self.connection() as other:
            other.execute("SET LOCAL lock_timeout='100ms'")
            other.execute("INSERT INTO label_reference VALUES ('d')")
            other.commit()
            for update in ["UPDATE kb_documents SET identity_card_revision=3 WHERE doc_id='d'",
                           "UPDATE kb_documents SET active_retrieval_projection_id='new' WHERE doc_id='d'",
                           "UPDATE kb_documents SET source_version_state='superseded' WHERE doc_id='d'",
                           "UPDATE files SET file_sha256='new' WHERE file_id='f'"]:
                with self.subTest(update=update):
                    other.execute("SET LOCAL lock_timeout='100ms'")
                    with self.assertRaises(psycopg.errors.LockNotAvailable):
                        other.execute(update)
                    other.rollback()
            self.conn.rollback()
            other.execute("UPDATE kb_documents SET identity_card_revision=3 WHERE doc_id='d'")
            other.commit()
        self.assertEqual(self.read()['reason_codes'], ['label_source_changed'])
