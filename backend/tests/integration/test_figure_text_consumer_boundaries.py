"""Offline SQL consumer guards plus real PostgreSQL read/gateway regressions.

The per-owner tests follow SQL variable dependencies to the shared predicate,
then execute each owner's predicate on TEXT/JSONB legacy/figure refs. They do
not claim to execute every enclosing workflow or its external side effects.
"""
import ast
import copy
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.services.document_figure_text_access import exclude_figure_text_sql
from backend.tests.integration.test_source_qa_figure_text_pg import FigureTextPostgresTests
from app.services import document_retrieval_gateway as gateway
from app.services import document_source_reading_service as reading

ROOT = Path(__file__).parents[2] / 'app'
# Each changed direct consumer has a separately reported regression.
OWNERS = {
 'clause_anchor': ('services/document_retrieval_gateway.py', '_explicit_clause_anchor_hits'),
 'chat_attachment': ('api/v1/chat.py', '_get_kb_parsed_text'),
 'admin_chunk_preview': ('api/v1/kb.py', 'get_kb_document_chunks'),
 'agent_pdf_export': ('services/general_agent_runtime_service.py', '_export_parsed_text_for_pdfs'),
 'read_uploaded': ('services/general_task_service.py', '_exec_read_uploaded'),
 'workflow_extract': ('services/general_workflow_v2_executors.py', '_extract_one_document'),
 'child_grounding': ('services/general_workflow_runtime.py', '_remint_child_grounding'),
 'live_locator': ('services/general_run_knowledge_source_service.py', '_require_live_locator'),
 'parsed_preview': ('services/document_parsed_content_service.py', '_generic_items'),
 'review_preview': ('services/review_evidence_preview_service.py', 'resolve_review_kb_evidence_chunk'),
 'skill_excerpt': ('services/skill_normalizer/source_binder.py', '_load_reference_excerpt'),
 'grounded_chat': ('services/document_grounded_chat_service.py', '_canonical_source_chunk'),
 'source_index_view': ('services/document_source_retrieval_service.py', 'read_current_source_chunks'),
 'trigraph_build': ('retrieval/linearrag/trigraph_builder.py', 'build_trigraph_for_document'),
 'linearrag_passage': ('retrieval/linearrag/passage_retrieval.py', 'retrieve_passages'),
 'distillation_locator': ('services/document_distillation_publish_service.py', '_targeted_source_ref_valid'),
}


def guard_calls(node):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name) and n.func.id == 'exclude_figure_text_sql']


class ConsumerSqlBoundaryTests(unittest.TestCase):
    def check_owner(self, path, owner):
        tree = ast.parse((ROOT / path).read_text())
        fn = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == owner)
        guards = guard_calls(fn)
        self.assertTrue(guards, (path, owner))
        tainted = set()
        # Propagate predicate-bearing local variables, including count/page SQL.
        for _ in range(5):
            for n in ast.walk(fn):
                if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and n.value:
                    if guard_calls(n.value) or any(isinstance(v, ast.Name) and v.id in tainted for v in ast.walk(n.value)):
                        targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                        tainted.update(v.id for t in targets for v in ast.walk(t) if isinstance(v, ast.Name))
        protected = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Name) and n.func.id in {'fetch_all','fetch_one'} and len(n.args)>1
                     and (guard_calls(n.args[1]) or any(isinstance(v,ast.Name) and v.id in tainted for v in ast.walk(n.args[1])))]
        self.assertTrue(protected, 'guard must reach a database query')
        if owner in {'get_kb_document_chunks','_exec_read_uploaded','read_current_source_chunks','_require_live_locator'}:
            self.assertGreaterEqual(len(protected),2, 'count/page or chunk/page must both be protected')
        with psycopg.connect(get_settings().pg_dsn, row_factory=dict_row) as conn:
            for call in guards:
                column = ast.literal_eval(call.args[0])
                alias = column.split('.')[0] if '.' in column else 'fixture'
                predicate = exclude_figure_text_sql(column)
                for datatype in ('text','jsonb'):
                    values = [None, '{}', '{"unit_kind":"figure_node_text"}', '{"unit_kind":"figure_node"}',
                              '{"unit_kind":"table_row"}', '{"unit_kind":"block","text":"figure_node_text"}']
                    if datatype == 'text': values += ['', 'legacy non-JSON']
                    rows = conn.execute(f'''SELECT ord FROM unnest(%s::{datatype}[]) WITH ORDINALITY
                        AS {alias}(source_ref_json,ord) WHERE {predicate} ORDER BY ord''', (values,)).fetchall()
                    self.assertEqual([r['ord'] for r in rows], [n for n in range(1,len(values)+1) if n != 3])
            conn.rollback()

    def test_column_is_not_arbitrary_sql(self):
        with self.assertRaises(ValueError): exclude_figure_text_sql('source_ref_json; SELECT 1')

for name, args in OWNERS.items():
    def run(self, args=args): self.check_owner(*args)
    setattr(ConsumerSqlBoundaryTests, 'test_' + name + '_excludes_only_new_figure_text', run)


class ConsumerReadPostgresTests(unittest.TestCase):
    # Reuse only setup/helpers, without rerunning the imported test class.
    setUp = FigureTextPostgresTests.setUp
    tearDown = FigureTextPostgresTests.tearDown
    add_projection = FigureTextPostgresTests.add_projection
    search = FigureTextPostgresTests.search

    def add_prose(self):
        self.conn.execute("INSERT INTO kb_chunks(kb_chunk_id,doc_id,parse_run_id,projection_id,retrieval_tier,chunk_text,source_ref_json,chunk_order) VALUES ('prose','doc-1','prun-1','drp-fixed','canonical','NORMAL','{}',0)")
        self.conn.execute("UPDATE retrieval_chunks SET file_id='file-1'")
        self.conn.execute("INSERT INTO retrieval_chunks(chunk_id,source_scope,run_id,doc_id,projection_id,file_id,chunk_text,source_ref_json,is_searchable,lifecycle_status) VALUES ('prose','kb','prun-1','doc-1','drp-fixed','file-1','NORMAL','{}',true,'active')")

    def test_grounded_chat_exact_read_rejects_figure_accepts_prose(self):
        from app.services import document_grounded_chat_service as chat
        self.add_prose()
        cid = self.search('缺血性脑卒中史')[0]['chunk_id']
        with patch('app.retrieval.pg_fts.get_retrieval_chunks_table', return_value='pg_temp.retrieval_chunks'):
            args=dict(doc_id='doc-1',run_id='prun-1',projection_id='drp-fixed')
            self.assertIsNone(chat._canonical_source_chunk(self.conn,chunk_id=cid,**args))
            self.assertEqual(chat._canonical_source_chunk(self.conn,chunk_id='prose',**args)['text'],'NORMAL')

    def test_source_index_view_count_and_page_exclude_figure(self):
        from app.services import document_source_retrieval_service as source
        self.add_prose()
        self.conn.execute('ALTER TABLE document_blocks ADD COLUMN order_index int')
        self.conn.execute('CREATE TEMP TABLE document_tables (parse_run_id text,table_id text,order_index int)')
        self.conn.execute('CREATE TEMP TABLE document_table_cells (parse_run_id text,table_id text,row_id text,row_index int)')
        with patch.object(source,'get_retrieval_chunks_table',return_value='pg_temp.retrieval_chunks'):
            result=source.read_current_source_chunks(self.conn,document_id='fixture-document',source_run_id='',source_document_id='doc-1',
                parse_run_id='prun-1',source_file_id='file-1')
        self.assertEqual(result['source_total'],1)
        self.assertNotIn('缺血性脑卒中史',json.dumps(result,ensure_ascii=False))
        self.assertIn('NORMAL',json.dumps(result))

    def test_skill_excerpt_excludes_figure_retains_prose(self):
        from app.services.skill_normalizer.source_binder import _load_reference_excerpt
        self.add_prose()
        self.assertEqual(_load_reference_excerpt(self.conn,'doc-1',None,max_chars=10000),'NORMAL')

    def test_default_ranked_consumers_deny_and_source_qa_opt_in_hydrates(self):
        hits=self.search('缺血性脑卒中史')
        resolved,exact=reading._resolve_bound_canonical_scope(self.conn,context=self.context,authorization_context=self.auth)
        for allow in (False,True):
            with self.subTest(allow=allow), \
                 patch.object(gateway,'resolve_retrieval_scope',return_value=resolved), \
                 patch('app.core.config.get_settings',return_value=SimpleNamespace(feature_linearrag=False)), \
                 patch('app.retrieval.pg_qdrant_stack.search_kb_hybrid',return_value=copy.deepcopy(hits)):
                bundle=gateway.search(self.conn,query='缺血性脑卒中史',authorization_context=self.auth,
                    requested_scope=gateway.RequestedScope(requested_doc_ids=('doc-1',)),
                    semantic_enabled=False,query_embedding_status='disabled',context_token_budget=0,
                    **({'allow_figure_text':True} if allow else {}))
            self.assertEqual(bool(bundle.candidates),allow)
            if allow:self.assertTrue(all(c['source_type']=='figure_text' for c in bundle.candidates))

    def test_clause_anchor_cannot_strip_figure_identity_into_prose(self):
        resolved,exact=reading._resolve_bound_canonical_scope(self.conn,context=self.context,authorization_context=self.auth)
        self.conn.execute("UPDATE kb_chunks SET evidence_text='1.2.3 Figure text' WHERE source_ref_json LIKE '%figure_node_text%'")
        self.add_prose()
        self.conn.execute("UPDATE kb_chunks SET evidence_text='1.2.3 NORMAL' WHERE kb_chunk_id='prose'")
        rows,_=gateway._explicit_clause_anchor_hits(self.conn,query='第 1.2.3 条',scope=resolved,limit=10)
        self.assertEqual([r['chunk_id'] for r in rows],['prose'])

    def test_figure_text_has_no_parent_context_bypass(self):
        chunks=[c for c in self.p['chunks'] if c['source_ref'].get('unit_kind')=='figure_node_text']
        self.assertTrue(chunks)
        self.assertTrue(all(c['semantic_parent_id'] is None for c in chunks))

    def test_dual_layer_forwards_capability_only_on_explicit_opt_in(self):
        from app.services import document_dual_layer_rag_service as dual
        for allow in (False,True):
            with patch.object(dual,'search_documents',return_value=SimpleNamespace(candidates=[])) as search:
                dual._gateway_kb_candidates(self.conn,query='q',scope={'ordinary_kb_doc_ids':['doc-1']},
                    authorization_context=self.auth,provider_recall_budget=36,candidate_budget=12,
                    allow_figure_text=allow)
            self.assertEqual(search.call_args.kwargs.get('allow_figure_text',False),allow)

# Avoid unittest discovering the imported fixture class as additional tests.
del FigureTextPostgresTests
