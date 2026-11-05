"""Offline PostgreSQL lexical/read/admission/reread chain using temporary tables.

IR repository IO is substituted with the sanitized immutable fixture. All SQL,
FTS, ACL, projection, gateway hydration, reader and Source QA code are real.
"""
import copy
import json
import unittest
from unittest.mock import patch

from backend.tests.integration import test_source_qa_parent_siblings_pg as setup
from backend.tests.unit.test_source_qa_figure_text import fixture, build, POLICY
from app.services import document_retrieval_gateway as gateway
from app.services import document_source_reading_service as reading
from app.services import source_qa_service as qa
from app.services import source_qa_contract as contract
from app.retrieval import pg_fts


class FigureTextPostgresTests(unittest.TestCase):
    def setUp(self):
        setup.ParentSiblingPostgresTests.setUp(self)
        self.conn.execute("""CREATE TEMP TABLE document_figure_structure_reviews (
            review_id text,figure_id text,graph_hash text,decision text,reviewer_user_id text,
            reviewed_at timestamptz,parse_run_id text)""")
        self.ir=fixture()
        self.p=build(self.ir,POLICY)
        self.conn.execute("UPDATE kb_documents SET doc_id='doc-1',active_parse_run_id='prun-1',active_retrieval_projection_id='drp-fixed'")
        self.context.update(source_document_id='doc-1',parse_run_id='prun-1',
                            retrieval_projection_id='drp-fixed',figure_text_policy=POLICY)
        self.frozen=contract.freeze(question='既往缺血性卒中合并高血压、糖尿病患者的LDL-C的目标值是多少？',
            actor='fixture-user',session_id='fixture-session',context={'documents':[self.context]},history=[],scope={})
        self.patch=patch.object(gateway,'load_document_ir_view',return_value={'source_document_id':'doc-1','document_ir':self.ir})
        self.patch.start();self.addCleanup(self.patch.stop)
        self.conn.execute("""CREATE TEMP TABLE retrieval_chunks (
            chunk_id text,source_scope text,run_id text,case_id text,case_version int,
            doc_id text,doc_title text,doc_version text,page_no int,paragraph_id text,file_id text,
            chunk_text text,evidence_text text,search_text text,text_hash text,evidence_text_hash text,
            search_text_hash text,projection_id text,structure_annotation_id text,source_unit_id text,
            semantic_parent_id text,child_order_in_parent int,window_index int,window_count int,
            section_path_json jsonb,structure_source_kind text,source_ref_json jsonb,retrieval_tier text,
            lifecycle_identity text,lifecycle_hash text,updated_at timestamptz DEFAULT now(),
            chunk_tsv tsvector,is_searchable boolean,lifecycle_status text,
            lexical_analyzer_version text,lexical_body_in_search boolean)""")
        self.add_projection(self.p)

    def tearDown(self):
        self.conn.rollback()

    def add_projection(self,p):
        for c in p['chunks']:
            if c['chunk_kind']!='figure_node':continue
            self.conn.execute("""INSERT INTO kb_chunks
                (kb_chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,source_unit_id,page_no,
                 paragraph_id,chunk_order,evidence_text,evidence_text_hash,section_path_json,source_ref_json,chunk_kind,chunk_text)
                VALUES (%s,'doc-1','prun-1','drp-fixed','canonical',%s,%s,%s,%s,%s,%s,'[]',%s,'figure_node',%s)""",
                (c['chunk_id'],c['source_unit_id'],c['page_no'],c['paragraph_id'],c['chunk_order'],c['text'],
                 c['text_hash'],json.dumps(c['source_ref']),c['text']))
            self.conn.execute("""INSERT INTO retrieval_chunks
                (chunk_id,source_scope,run_id,doc_id,doc_title,page_no,paragraph_id,chunk_text,evidence_text,
                 search_text,text_hash,evidence_text_hash,search_text_hash,projection_id,source_unit_id,
                 window_index,window_count,section_path_json,source_ref_json,retrieval_tier,chunk_tsv,is_searchable,lifecycle_status)
                VALUES (%s,'kb','prun-1','doc-1','Fixture CAP guideline',%s,%s,%s,%s,%s,%s,%s,%s,'drp-fixed',
                        %s,%s,%s,'[]',%s,'canonical',to_tsvector('simple',%s),true,'active')""",
                (c['chunk_id'],c['page_no'],c['paragraph_id'],c['text'],c['text'],c['search_text'],c['text_hash'],
                 c['text_hash'],c['search_text_hash'],c['source_unit_id'],c['window_index'],c['window_count'],
                 json.dumps(c['source_ref']),c['lexical_text']))

    def search(self,q):
        with patch.object(pg_fts,'_table_name',return_value='pg_temp.retrieval_chunks'):
            return pg_fts.search_retrieval_chunks_fts(q,source_scope='kb',conn=self.conn,
                doc_projection_triples=[('doc-1','prun-1','drp-fixed')],require_searchable=True)

    def read(self, *, budget=None, allowed=None, service=False, frozen=None):
        hits=self.search('缺血性脑卒中史');self.assertTrue(hits)
        resolved,exact=reading._resolve_bound_canonical_scope(self.conn,context=self.context,authorization_context=self.auth)
        candidates=gateway._validated_candidates(hits,resolved,allow_figure_text=True)
        gateway._hydrate_structural_refs(self.conn,candidates)
        gateway._freeze_public_structural_refs(candidates)
        self.assertTrue(candidates)
        self.assertTrue(all(c['source_type']=='figure_text' for c in candidates))
        # Exact Open independently binds the same lexical hit.
        rows=gateway.open_canonical_children(self.conn,resolved_scope=resolved,exact_scope=exact,
                                             chunk_ids=[hits[0]['chunk_id']])
        self.assertTrue(rows)
        from app.services.document_dual_layer_rag_service import _normalize_hit
        seed=_normalize_hit(candidates[0], tier='source_document')
        receipt={'contract_version':reading.QUERY_RECEIPT_VERSION,
                 'authorization_scope_hash':resolved.authorization_scope_hash,
                 'query_hash':reading._hash_payload(self.frozen['question']),
                 'candidate_ids':[seed['chunk_id']],
                 'candidate_scope_hashes':[reading._hash_payload(seed['exact_evidence_scope'])],
                 'retrieval_status':'complete','omitted_parent_ids':[]}
        receipt['receipt_hash']=reading._hash_payload(receipt)
        meta={'retrieval_status':'complete','authorization_scope_hash':resolved.authorization_scope_hash,
              'retrieval_receipt':receipt}
        if service:
            import time
            from contextlib import nullcontext
            with patch.object(qa,'get_conn',return_value=nullcontext(self.conn)), \
                 patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs',return_value=({}, {'strategy':'existing_kb'})), \
                 patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',return_value=([seed],meta)) as retrieve:
                units,trace=qa._retrieve(frozen or self.frozen,self.frozen['question'],reading.ReadingBudget(),
                                        time.monotonic()+30,lambda:None)
                self.assertEqual(retrieve.call_args.kwargs.get('allow_figure_text',False),
                                 (frozen or self.frozen).get('figure_text_policy')==POLICY)
                return {'citeable_units':units,'trace':trace}
        verified=reading.revalidate_query_candidates_before_model(self.conn,context=self.context,
            authorization_context=self.auth,question=self.frozen['question'],candidates=[seed],retrieval_meta=meta)
        return reading.prepare_query_read(conn=self.conn,context=self.context,authorization_context=self.auth,
            question=self.frozen['question'],candidates=verified,retrieval_meta=meta,
            budget=budget or reading.ReadingBudget(),supported_source_types=allowed or {'paragraph','heading','table_row','figure_text'})

    def test_lexical_query_read_admission_model_view_and_final_reread(self):
        self.assertTrue(self.search(self.frozen['question']))
        read=self.read();sources={};qa.admit_units(self.frozen,sources,read['citeable_units'])
        self.assertTrue(sources)
        visible=qa.model_sources(sources,contract.VERSION)
        text=''.join(v['text'] for v in visible)
        for word in ['缺血性脑卒中史','严重 ASCVD 事件','≥2个高危因素','5 糖尿病','6 高血压']:
            self.assertIn(word,text)
        self.assertNotIn('INVENTED_VISUAL_ORDER',json.dumps(visible))
        qa.revalidate(self.conn,self.frozen,sources)
        self.assertIn(
            "图中文字，请对照原图；不包含图中连线或路径。", contract.source_recognition_notice(sources, list(sources))
        )
        self.assertTrue(all(u['page_no']==7 and u['structural_ref']['node_id']=='node-1' for u in sources.values()))
        result={'status':'success','body':'来源文字 [S1]','completeness':'partial','source_ids':['S1']}
        expanded=contract.display_result(version=contract.VERSION,turn_id='fixture',result=result,sources=sources,frozen=self.frozen)
        self.assertIn('node-1',json.dumps(expanded))

    def test_old_requests_and_other_tools_cannot_admit_figure_text(self):
        read=self.read();old=copy.deepcopy(self.frozen);old.pop('figure_text_policy')
        old['context']['documents'][0].pop('figure_text_policy')
        old.pop('hash');old['hash']=contract.digest(old)
        contract.validate_frozen(old)
        with self.assertRaisesRegex(ValueError,'figure_text_policy_required'):
            qa.admit_units(old,{},read['citeable_units'])
        hidden=self.read(allowed={'paragraph','heading','table_row'})
        self.assertEqual(hidden['citeable_units'],[])

    def test_new_request_service_wiring_and_old_request_isolation(self):
        before=copy.deepcopy(self.frozen)
        self.assertTrue(self.read(service=True)['citeable_units'])
        self.assertEqual(self.frozen,before)
        old=copy.deepcopy(self.frozen);old.pop('figure_text_policy');old.pop('hash');old['hash']=contract.digest(old)
        self.assertEqual(self.read(service=True,frozen=old)['citeable_units'],[])

    def test_final_reread_rejects_stale_projection_and_revoked_acl(self):
        read=self.read();sources={};qa.admit_units(self.frozen,sources,read['citeable_units'])
        self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='new-version'")
        with self.assertRaisesRegex(ValueError,'version_changed'):qa.revalidate(self.conn,self.frozen,sources)
        self.conn.execute("UPDATE kb_documents SET active_retrieval_projection_id='drp-fixed'")
        self.conn.execute("UPDATE chat_sessions SET user_id='another-user'")
        with self.assertRaises(ValueError):qa.revalidate(self.conn,self.frozen,sources)

    def test_budget_never_returns_truncated_quote(self):
        read=self.read(budget=reading.ReadingBudget(max_total_bytes=20))
        self.assertEqual(read['citeable_units'],[])
        self.assertGreater(read['omitted_complete_unit_count'],0)

    def test_final_reread_rejects_changed_row(self):
        read=self.read();sources={};qa.admit_units(self.frozen,sources,read['citeable_units'])
        self.conn.execute("UPDATE kb_chunks SET evidence_text='changed'")
        with self.assertRaises(ValueError):qa.revalidate(self.conn,self.frozen,sources)

    def test_final_reread_rejects_later_figure_rejection(self):
        read=self.read();sources={};qa.admit_units(self.frozen,sources,read['citeable_units'])
        self.conn.execute("""INSERT INTO document_figure_structure_reviews VALUES
            ('rejected-review','fig-1',%s,'rejected','fixture-user',now(),'prun-1')""",(self.ir['figures'][0]['graph_hash'],))
        with self.assertRaises(ValueError):qa.revalidate(self.conn,self.frozen,sources)

    def test_long_node_windows_remain_exact_and_partial_is_marked(self):
        from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
        from backend.tests.unit.test_source_qa_figure_text import _annotation
        # Force multiple windows in the existing bounded tokenizer, without changing runtime caps.
        self.conn.execute('DELETE FROM kb_chunks');self.conn.execute('DELETE FROM retrieval_chunks')
        self.p=build_document_retrieval_projection_v3(self.ir,_annotation(self.ir),source_document_id='doc-1',
            parse_run_id='prun-1',projection_id='drp-fixed',embedding_identity={'model':'fixture','revision':'fixture','dimension':8},
            figure_text_policy=POLICY,child_max_tokens=150,token_overlap=20)
        self.add_projection(self.p)
        read=self.read();self.assertGreater(len(read['citeable_units']),1)
        self.assertTrue(all(u['reading_status']=='figure_node_not_fully_read' for u in read['citeable_units']))
        sources={};qa.admit_units(self.frozen,sources,read['citeable_units']);qa.revalidate(self.conn,self.frozen,sources)
        visible=qa.model_sources(sources,contract.VERSION)
        self.assertTrue(all(not v['figure_text']['complete_node'] for v in visible))
        self.assertTrue(any('5 糖尿病' in v['text'] and '6 高血压' in v['text'] for v in visible))
