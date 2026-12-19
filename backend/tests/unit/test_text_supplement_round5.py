"""Real acceptance MinerU artifacts through projection, PG, vector JSON and delivery.

Only the model/embedding provider and Qdrant HTTP transport are substituted.
All IR, edit positions, native PDF geometry, SQL writes/readers and evidence gates
are the production shapes. No application/acceptance database is used.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from sqlalchemy.dialects import postgresql
from app.core.database_pg import kb_chunks
from app.retrieval import pg_fts, vector_qdrant
from app.services import canonical_ingest_service as ingest
from app.services import document_retrieval_projection_service as projection
from app.services import text_supplement_service as service
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.document_ir_repository_service import persist_document_ir
from app.services.document_retrieval_projection_repository_service import persist_retrieval_projection
from app.services.document_retrieval_gateway import _hydrate_structural_refs
from app.services.document_evidence_status_service import block_snapshot
from app.services.document_source_limited_explanation_service import model_evidence_unit_view
from app.services.document_source_public_view import neutral_note
from app.services.source_qa_contract import parse_answer
from app.services.text_supplement_contract import (
    apply_operations, canonical_hash, MANIFEST_KEY, normalize_comparison_regions,
    source_bbox_from_page_image, page_image_bbox, retrieval_source_boundary, SupplementError,
)
from backend.tests.unit.test_text_supplement_round4 import assert_clean, shape

FIXTURES = Path(__file__).parents[1] / 'fixtures/text_supplement/round5-real'
SAMPLES = ('M32', 'M25', 'M24', 'M36')


def real(sample, edited):
    ir = json.loads((FIXTURES / f'{sample}-ir.json').read_text())
    info = json.loads((FIXTURES / f'{sample}-edits.json').read_text())
    if edited:
        ops = copy.deepcopy(info['operations'])
        for op in ops:
            normalize_comparison_regions(op)
            spec = op['confirmation_receipt']['render_spec']
            image = dict(render_spec=spec, pdf_rotation=spec['pdf_rotation'])
            op['source_bbox'] = source_bbox_from_page_image(op['comparison_regions'][0]['bbox'], image)
            op['source_page_size'] = spec['unrotated_page_size']
        ir = apply_operations(ir, ops, pdf_geometry={int(k):v for k,v in info['pdf_geometry'].items()})
        ir['ir_hash'] = canonical_hash({k:v for k,v in ir.items() if k != 'ir_hash'})
    annotation = build_document_structure_annotation(ir, source_document_id=ir['source_id'],
        parse_run_id=ir['parse_run_id'], annotation_id='round5-' + sample + ('-edited' if edited else '-raw'))
    proj = projection.build_document_retrieval_projection_v3(ir, annotation,
        source_document_id=ir['source_id'], parse_run_id=ir['parse_run_id'],
        projection_id='round5-' + sample + ('-edited' if edited else '-raw'),
        embedding_identity={'model':'fixture','revision':'r','dimension':8})
    projection.validate_document_retrieval_projection_v3(proj, document_ir=ir, structure_annotation=annotation)
    return ir, annotation, proj


class RealProjectionTests(unittest.TestCase):
    def test_all_four_original_uploads_build_and_validate_with_split_headings(self):
        provenance = json.loads((FIXTURES / 'provenance.json').read_text())
        for sample in SAMPLES:
            with self.subTest(sample=sample):
                meta = next(x for x in provenance if x['sample'] == sample)
                self.assertEqual(hashlib.sha256((FIXTURES / f'{sample}-ir.json').read_bytes()).hexdigest(), meta['ir_sha256'])
                ir, _, p = real(sample, False)
                split = [c for c in p['chunks'] if c['source_ref'].get('label_heading_span')]
                self.assertTrue(split)
                blocks = {b['block_id']:b for b in ir['blocks']}
                for c in split:
                    b = blocks[c['source_ref']['block_id']]
                    self.assertEqual(c['source_ref']['source_boundary_receipt'], retrieval_source_boundary(b))

    def test_real_body_key_sets_and_value_distributions_match_in_chunks_host_and_model(self):
        report = {}
        for sample in SAMPLES:
            with self.subTest(sample=sample):
                ir, _, p = real(sample, True)
                blocks = {b['block_id']:b for b in ir['blocks']}
                groups = {'ordinary':[], 'supplement':[]}
                for c in p['chunks']:
                    ref = c['source_ref']
                    if ref.get('unit_kind') != 'block' or ref.get('source_boundary_receipt',{}).get('contract_version') != 'mineru_source_bound/v1': continue
                    b = blocks[ref['block_id']]
                    status = block_snapshot(c, ref['source_boundary_receipt'])
                    model = model_evidence_unit_view(dict(unit_ref='S1', text=c['evidence_text'], source_type='paragraph', evidence_recognition=status))
                    groups['supplement' if b.get('text_supplement_segments') else 'ordinary'].append((ref,status,model))
                normal, fixed = groups.values()
                self.assertTrue(normal); self.assertTrue(fixed)
                # Structural spans are optional for either source; compare like-shaped ordinary units.
                def delivery_shape(ref):
                    fields = {k: v for k, v in ref.items() if k != 'source_item_id'}
                    fields['source_boundary_receipt'] = {
                        k: v for k, v in ref['source_boundary_receipt'].items() if k != 'source_item_id'
                    }
                    return shape(fields)

                for ref,status,model in fixed:
                    self.assertIn(delivery_shape(ref), [delivery_shape(x[0]) for x in normal])
                    for field in ('unit_kind','block_kind','role_hint','source_fragment_coverage_status'):
                        self.assertIn(ref[field], [x[0][field] for x in normal],field)
                    for field in ('status','reason','contract_version','bbox_space','source_fragment_coverage_status','verifier_engine','quality_issues'):
                        self.assertIn(ref['source_boundary_receipt'][field], [x[0]['source_boundary_receipt'][field] for x in normal], field)
                    self.assertTrue(all(type(v) is float and v.is_integer() for v in ref['bbox']))
                    for field in ('origin','human_review','text_layer_verified','issue_codes','schema_version'):
                        if field in status: self.assertIn(status[field], [x[1].get(field) for x in normal],field)
                    self.assertIn(model['evidence_recognition'], [x[2]['evidence_recognition'] for x in normal])
                    self.assertEqual(neutral_note({'S1':status}), neutral_note({'S1':normal[0][1]}))
                assert_clean(self,[x for values in groups.values() for triple in values for x in triple])
                report[sample] = {k:{'count':len(v),'quality_issues':sorted({json.dumps(x[0]['source_boundary_receipt']['quality_issues']) for x in v}),
                    'bbox_spaces':sorted({x[0]['source_boundary_receipt']['bbox_space'] for x in v}),
                    'statuses':sorted({x[0]['source_boundary_receipt']['status'] for x in v})} for k,v in groups.items()}
        self.assertEqual(len(report),4)

    def test_integer_grid_survives_vector_float_and_json_roundtrips(self):
        p = {'bbox_space':'page_image_normalized_1000/v1','comparison_regions':[{'bbox':[371.74047657271285,452.47,489.95,580.17]}]}
        normalize_comparison_regions(p)
        self.assertEqual(p['comparison_regions'][0]['bbox'],[371.0,452.0,490.0,581.0])
        for v in p['comparison_regions'][0]['bbox']:
            self.assertEqual(v,struct.unpack('f',struct.pack('f',v))[0])
        self.assertEqual(p,json.loads(json.dumps(p)))
        normalize_comparison_regions(p)
        self.assertEqual(p['comparison_regions'][0]['bbox'],[371.0,452.0,490.0,581.0])

    def test_real_page_transform_inverse_including_non_square_pdf_rotations(self):
        for rotation in (0,90,180,270):
            w,h = (1200,800) if rotation % 180 else (800,1200)
            image = dict(pdf_rotation=rotation,width_px=w,height_px=h,
                render_spec=dict(page_rect=[0,0,w/2,h/2],scale=2,unrotated_page_size=[400,600]))
            source = dict(bbox=[10.,20.,100.,40.],bbox_space='mineru_normalized_1000',source_page_size=[400,600])
            display,_ = page_image_bbox(source,image)
            self.assertEqual(source_bbox_from_page_image(display,image),source['bbox'])
        self.assertEqual(source_bbox_from_page_image([960.,10.,980.,100.],dict(pdf_rotation=90,render_spec={'unrotated_page_size':[400,600]})),[10.,20.,100.,40.])

    def test_text_layer_quality_uses_same_ocr_rule_with_and_without_native_text(self):
        from app.services.document_mineru_ir_service import source_bound_quality_issues
        geometry = dict(words=[dict(bbox=[10.,10.,90.,40.],text='hello',block_no=0,line_no=0,word_no=0)],source_page_text_hash='h',verifier_engine='fixture')
        args=dict(parser_text='hello',page_no=1,bbox=[0.,0.,100.,100.],source_file_sha256='f')
        self.assertEqual(source_bound_quality_issues(**args,page_geometry=geometry),[])
        self.assertEqual(source_bound_quality_issues(**args,page_geometry={'words':[]}),['source_pdf_bbox_text_unavailable'])
        self.assertTrue(source_bound_quality_issues(**{**args,'parser_text':'different'},page_geometry=geometry))
        self.assertEqual(source_bound_quality_issues(**args,page_geometry={**geometry,'text_layer_unmappable':True}),['text_layer_unmappable'])


class RealRoundTripPgTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['TEST_PG_DSN'],row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        columns = ','.join('"'+c.name+'" '+c.type.compile(dialect=postgresql.dialect())+(' PRIMARY KEY' if c.primary_key else '') for c in kb_chunks.columns)
        self.conn.execute('CREATE TEMP TABLE kb_chunks ('+columns+')')
        for definition in (
            'kb_documents(doc_id text,source_version_state text,default_retrieval_excluded boolean,source_channel text,index_status text,is_searchable boolean)',
            'document_structure_repairs(source_document_id text,repair_kind text)',
            'document_parse_runs(parse_run_id text,source_document_id text,document_ir_hash text,artifact_paths_json text,ocr_quality_json jsonb)',
            'document_retrieval_projections(projection_id text,source_document_id text,parse_run_id text,artifact_path text,activated_at text)',
            'text_supplement_drafts(doc_id text,draft_id text,revision integer,payload_hash text)',
            'text_supplement_events(doc_id text,subject_id text,event_kind text,payload_json text)',
        ): self.conn.execute('CREATE TEMP TABLE '+definition)
        text_cols='source_scope run_id case_id doc_id doc_title doc_version paragraph_id chunk_text visibility_scope owner_user_id file_id folder_id lifecycle_status text_hash projection_write_token projection_id structure_annotation_id source_unit_id semantic_parent_id evidence_text search_text evidence_text_hash search_text_hash structure_source_kind retrieval_tier lifecycle_identity lifecycle_hash lexical_analyzer_version'.split()
        int_cols='case_version page_no child_order_in_parent window_index window_count'.split()
        self.conn.execute('CREATE TEMP TABLE retrieval_chunks(chunk_id text PRIMARY KEY,'+','.join(x+' text' for x in text_cols)+','+','.join(x+' integer' for x in int_cols)+',chunk_tsv tsvector,created_at timestamptz,updated_at timestamptz,is_searchable boolean,source_ref_json jsonb,section_path_json jsonb,lexical_body_in_search boolean DEFAULT true)')

    def pipeline(self,sample):
        from app.services.tool_runtime.kb_citation_audit import audit_kb_citations
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        ir,annotation,p = real(sample,True); doc,run,proj=ir['source_id'],ir['parse_run_id'],p['projection_id']
        with patch('app.services.document_ir_repository_service.repository_root',return_value=Path(self.tmp.name)/'ir'):
            paths=persist_document_ir(source_document_id=doc,parse_run_id=run,projection_write_token='token',manifest={},source_packet={},document_ir=ir)
        self.conn.execute('INSERT INTO document_parse_runs(parse_run_id,source_document_id,document_ir_hash,artifact_paths_json) VALUES(%s,%s,%s,%s)',(run,doc,ir['ir_hash'],json.dumps(paths['artifact_paths'])))
        saved=persist_retrieval_projection(p,projection_write_token='token',storage_root=Path(self.tmp.name)/'projection')
        self.conn.execute('INSERT INTO document_retrieval_projections VALUES(%s,%s,%s,%s,%s)',(proj,doc,run,saved['record']['artifact_path'],'now'))
        self.conn.execute("INSERT INTO kb_documents VALUES(%s,'current',FALSE,'upload','success',TRUE)",(doc,))
        self.conn.execute('INSERT INTO document_structure_repairs VALUES(%s,\'text_supplement\')',(doc,))
        for op in ir[MANIFEST_KEY]:
            self.conn.execute('INSERT INTO text_supplement_drafts VALUES(%s,%s,%s,%s)',(doc,op['draft_id'],op['revision'],op['confirmation_receipt']['payload_hash']))
            self.conn.execute('INSERT INTO text_supplement_events VALUES(%s,%s,\'confirm\',%s)',(doc,op['draft_id'],json.dumps(op['confirmation_receipt'])))
        ingest._stage_local_chunks_v3(self.conn,doc_id=doc,parse_run_id=run,projection=p,write_token='token')
        payloads=ingest._retrieval_payloads_v3(p,write_token='token')
        with patch.object(pg_fts,'_table_name',return_value='pg_temp.retrieval_chunks'):
            self.assertEqual(pg_fts.upsert_retrieval_chunks(payloads,conn=self.conn,raise_on_error=True),len(p['chunks']))
        vector_rows=[]
        def http(method,url,payload):
            # Actual vector payload serializer is JSON (not float32 vectors).
            for point in json.loads(json.dumps(payload))['points']: vector_rows.append(point['payload'])
            return 200,{}
        with patch.object(vector_qdrant,'_get_embed_dim',return_value=8),patch.object(vector_qdrant,'embed_texts_with_diagnostics',side_effect=lambda texts, **kwargs: ([[1.]*8 for _ in texts],'remote_ok',{})),patch.object(vector_qdrant,'_qdrant_request',side_effect=http):
            self.assertEqual(vector_qdrant._upsert_qdrant_points('http://fixture','fixture',payloads,raise_on_error=True),len(payloads))
        with patch('app.retrieval.vector_qdrant.scroll_qdrant_chunk_identities_by_run',return_value=vector_rows),patch('app.core.config.get_settings',return_value=SimpleNamespace(vector_backend='qdrant',qdrant_url='http://fixture')),patch.object(pg_fts,'_table_name',return_value='pg_temp.retrieval_chunks'):
            parity=ingest._verify_three_way_v3(self.conn,doc_id=doc,parse_run_id=run,projection=p,write_token='token')
            self.assertEqual(parity['qdrant_count'],len(p['chunks']))
        stored=self.conn.execute('SELECT * FROM retrieval_chunks').fetchall()
        by_id={c['chunk_id']:c for c in p['chunks']}; candidates=[]
        for row in stored:
            c=by_id[row['chunk_id']]
            self.assertEqual(row['evidence_text'],c['evidence_text']);self.assertEqual(row['search_text'],c['search_text'])
            if c['source_ref'].get('unit_kind')!='block':continue
            candidates.append({**c,'evidence_text':row['evidence_text'],'text':row['evidence_text'],'source_ref':row['source_ref_json'],
                'source_type':'paragraph','exact_evidence_scope':dict(doc_id=doc,active_parse_run_id=run,active_projection_id=proj)})
        # Exercise the production lexical reader too, including trailing newlines.
        targets=[c for c in candidates if c['evidence_text'] != c['evidence_text'].strip()] or candidates[:1]
        for c in targets:
            with patch.object(pg_fts,'_table_name',return_value='pg_temp.retrieval_chunks'):
                hits=pg_fts.search_retrieval_chunks_fts(c['evidence_text'].strip()[:8],source_scope='kb',conn=self.conn,
                    doc_projection_triples=[(doc,run,proj)],limit=1000)
            hit=next(h for h in hits if h['chunk_id']==c['chunk_id'])
            self.assertEqual(hit['evidence_text'],c['evidence_text'])
        # Real semantic READ conversion and hybrid selection, rather than a
        # writer-only JSON round trip. ACL is frozen; all retrieval/body gates run.
        from app.services import document_retrieval_gateway as gateway
        from app.services.document_version_scope_service import CanonicalDocumentScope, DocumentVersionScope
        from app.retrieval import reranker
        exact = CanonicalDocumentScope(doc,run,proj)
        scope = gateway.ResolvedRetrievalScope('round6','admin_diagnostic','admin',(exact,),(),(),(),(),(),
            _version_scope=DocumentVersionScope(canonical_scopes=(exact,),canonical_pairs=((doc,run),)),
            _display_metadata=(gateway._DocumentDisplayMetadata(doc,sample),),_seal=gateway._RESOLVED_SCOPE_SEAL)
        settings = SimpleNamespace(vector_backend='qdrant',qdrant_url='http://fixture',qdrant_collection='fixture',
            embedding_dim=8,feature_linearrag=False,reranker_enabled=True,reranker_backend='local')
        self.conn.execute("UPDATE retrieval_chunks SET is_searchable=TRUE,lifecycle_status='active'")
        served = []
        for target in targets:
            payload = next(x for x in vector_rows if x['chunk_id']==target['chunk_id'])
            self.assertEqual(payload['text'],target['evidence_text'])
            # A miss in the lexical channel makes the semantic candidate itself
            # survive fusion, so a lexical duplicate cannot hide a broken reader.
            for query in ('仅语义边界未出现词', target['evidence_text'].strip()[:8]):
                with patch('app.core.config.get_settings',return_value=settings), \
                     patch.object(vector_qdrant,'get_settings',return_value=settings), \
                     patch.object(vector_qdrant,'_embed',return_value=[1.]*8), \
                     patch.object(vector_qdrant,'_qdrant_request',return_value=(200,{'result':[{'score':100.,'payload':payload}]})) as http_read, \
                     patch.object(pg_fts,'_table_name',return_value='pg_temp.retrieval_chunks'), \
                     patch.object(gateway,'resolve_retrieval_scope',return_value=scope), \
                     patch.object(gateway,'filter_default_doc_ids',return_value=([doc],{})):
                    bundle = gateway.search(self.conn,query=query,
                        authorization_context=gateway.AuthorizationContext(kind='admin_diagnostic',actor_user_id='admin'),
                        requested_scope=gateway.RequestedScope(requested_doc_ids=(doc,)),
                        candidate_budget=36,context_token_budget=0,allow_linearrag=False,
                        deadline_monotonic=time.monotonic()+15)
                self.assertTrue(http_read.called)
                hit = next(c for c in bundle.candidates if c['chunk_id']==target['chunk_id'])
                self.assertEqual(hit['evidence_text'],target['evidence_text'])
                self.assertEqual(hit['text'],target['evidence_text'])
                self.assertEqual(hit['_semantic_score'],100.)
                if query == '仅语义边界未出现词': self.assertEqual(hit['_lexical_score'],0.)
                else: self.assertGreater(hit['_lexical_score'],0.,str(bundle.trace))
                scorer = SimpleNamespace(compute_score=lambda pairs,**kw: [0.9]*len(pairs))
                with patch.object(reranker,'_get_reranker',return_value=scorer):
                    ranked = reranker.rerank(query,[hit],runtime_settings=settings)
                self.assertEqual(ranked[0]['evidence_text'],target['evidence_text'])
                _hydrate_structural_refs(self.conn,ranked)
                from app.services.document_dual_layer_rag_service import _normalize_hit
                from app.services import document_source_quote_publication_service as publication
                context=publication.bind_controlled_excerpt_publication(dict(
                    context_type='document_source_qa',source_document_id=doc,document_title=sample,
                    parse_run_id=run,retrieval_projection_id=proj,source_file_id='fixture-file',
                    source_file_sha256=ir['source_file_sha256'],document_ir_hash=ir['ir_hash']))
                normalized=_normalize_hit(ranked[0],tier='source_document')
                result=publication.build_controlled_excerpt_result_from_units(context=context,
                    selected_candidates=[normalized],candidate_count=1,reading_trace={})
                publication.validate_controlled_excerpt_result_for_commit(result,context=context)
                self.assertEqual(result['publication']['excerpts'][0]['text'],target['evidence_text'])
                served.extend(ranked)
        _hydrate_structural_refs(self.conn,candidates)
        registry=HostReceiptRegistry(request_id='round5',run_id='run')
        for c in [*candidates,*served]:
            receipt=registry.mint(document_id=doc,document_name=sample,usage='formal_evidence',runtime_owner='tool_runtime',origin_run_id='run',chunk_id=c['chunk_id'],page_no=c['page_no'],parse_run_id=run,projection_id=proj,excerpt=c['evidence_text'],evidence_text_hash=c['evidence_text_hash'],delivery_window=(0,len(c['evidence_text'])))
            self.assertEqual(receipt.excerpt,c['evidence_text'])
            quote=f'依据：《{sample}》第{c["page_no"]}页；原文："{c["evidence_text"]}"'
            self.assertTrue(audit_kb_citations(quote,[],registry=registry).verified)
        answer=parse_answer(json.dumps(dict(kind='answer',body='根据原文 [S1]',completeness='answered')),{'S1':candidates[0]},transport_complete=True)
        self.assertEqual(answer['source_ids'],['S1'])
        assert_clean(self,candidates)
        # Byte changes, even whitespace with a matching forged hash, still fail.
        for field,value in [('evidence_text',candidates[0]['evidence_text']+'\n'),('page_no',999),('projection_id','other')]:
            bad=copy.deepcopy(candidates); bad[0][field]=value
            if field == 'evidence_text':
                bad[0]['evidence_text_hash']=projection.chunk_text_hash(value)
            with self.assertRaises(ValueError): _hydrate_structural_refs(self.conn,bad)
        bad=copy.deepcopy(candidates);bad[0]['source_ref']['char_end']+=1
        with self.assertRaises(ValueError):_hydrate_structural_refs(self.conn,bad)
        self.conn.execute("UPDATE text_supplement_events SET payload_json='{}'")
        with self.assertRaisesRegex(ValueError,'reading_source_identity_invalid'):_hydrate_structural_refs(self.conn,copy.deepcopy(candidates))

    def test_m32_real_ir_pg_vector_parity_and_qa_delivery(self):self.pipeline('M32')
    def test_m25_real_ir_pg_vector_parity_and_qa_delivery(self):self.pipeline('M25')
    def test_m24_real_ir_pg_vector_parity_and_qa_delivery(self):self.pipeline('M24')
    def test_m36_real_ir_pg_vector_parity_and_qa_delivery(self):self.pipeline('M36')
