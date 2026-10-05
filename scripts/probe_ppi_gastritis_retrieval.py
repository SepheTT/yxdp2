#!/usr/bin/env python3
"""Read-only run10 probe: top-five locations, actual literal deliveries, no prose.

Default: real local canonical/lexical gateway, no embeddings or reranker.
--hybrid: explicitly opt into the configured embedding/retrieval services;
run this via an authorized environment wrapper, never a generative model.
No env-file reads, production writes, patient exports, or response replay here.
"""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

os.environ['YXDP2_TEST_MODE']='1'
os.environ.setdefault('JWT_SECRET','synthetic-readonly-ppi-gastritis')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--run-id',default='0db35a46-71e7-4f47-bf7a-e29116a85637')
parser.add_argument('--hybrid',action='store_true')
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
if not args.hybrid:
    os.environ['RERANKER_ENABLED']='false'

import psycopg
from psycopg.rows import dict_row
from app.services.document_retrieval_gateway import AuthorizationContext,RequestedScope,search
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.ppi_review_workflow import retrieval_query_groups
from app.services.ppi_review_content import clinical_policy_facts,load_content
from app.services.ppi_io_control import required_policy_evidence,retrieve_policy_evidence,policy_evidence_delivered,host_conclusion_drafts
from app.services.table_review_result_contract import render_guideline_passages,bind_guideline_delivery

with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review',options='-c default_transaction_read_only=on',row_factory=dict_row) as conn:
    conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
    run=conn.execute('SELECT user_id,inputs_json FROM general_runs WHERE run_id=%s',(args.run_id,)).fetchone()
    marker=json.loads(run['inputs_json'])['_table_review']
    docs=tuple(s['doc_id'] for s in marker['sources'])
    rows=conn.execute('SELECT frozen_input_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index',(args.run_id,)).fetchall()
    prescriptions=[json.loads(r['frozen_input_json']) for r in rows]
    prescriptions=[p for p in prescriptions if '胃炎' in p['fields'].get('diagnoses','')]
    @contextmanager
    def connection(): yield conn
    report={'mode':'hybrid' if args.hybrid else 'lexical_only','run_id':args.run_id,'queries':{},'items':[]}
    for p in prescriptions:
        serial=int(p['fields']['serial']); facts=clinical_policy_facts(p,'v6')
        qids=[]
        for q,_ in retrieval_query_groups(p,'',content_version='v6'):
            qid=sha256(q.encode()).hexdigest()[:16]; qids.append(qid)
            if qid in report['queries']: continue
            try:
                bundle=search(conn,query=q,authorization_context=AuthorizationContext(kind='skill_run',actor_user_id=run['user_id'],persisted_run_id=args.run_id),requested_scope=RequestedScope(requested_doc_ids=docs),semantic_enabled=args.hybrid)
                report['queries'][qid]={'status':(bundle.receipt or {}).get('retrieval_status'),
                    'top5':[{'document_id':h.get('doc_id'),'document_name':h.get('doc_title'),'page':h.get('page_no'),'chunk_id':h.get('kb_chunk_id') or h.get('chunk_id')} for h in bundle.candidates[:5]],
                    'table16_1_top5':any((h.get('kb_chunk_id') or h.get('chunk_id'))=='kbc_b6ef7a1915f7c7a4360abf6748dc428468a7fe6a' for h in bundle.candidates[:5])}
            except Exception as exc:
                report['queries'][qid]={'status':'unavailable','error_type':type(exc).__name__,'top5':[]}
        registry=HostReceiptRegistry(request_id='readonly-gastritis-probe-'+str(serial),run_id=args.run_id)
        ctx=SimpleNamespace(conn_factory=connection,user_id=run['user_id'],parent_run_id=args.run_id,registry=registry)
        entries=required_policy_evidence(facts,load_content('v6')); hits=[]
        for e in entries:
            if e['document_id'] in docs: hits.extend(retrieve_policy_evidence(ctx,e))
        passages,_=render_guideline_passages(registry=registry,run_id=args.run_id,item_key=p['item_key'],hits=hits,allowed_document_ids=frozenset(docs),max_chars=60000)
        served={}
        for passage in passages:
            d=bind_guideline_delivery(registry=registry,run_id=args.run_id,item_key=p['item_key'],source_ref=passage['source_ref'],delivered_text=passage['excerpt'],allowed_document_ids=frozenset(docs),citation_id=passage['citation_id'])
            served.setdefault(d.source_ref,[]).append((d.text,registry.get(d.source_ref).document_id))
        current=[dict(v,document_id=registry.get(v['source_ref']).document_id) for v in passages]
        draft=host_conclusion_drafts(p,load_content('v6'),facts,served).get('indication')
        report['items'].append({'serial':serial,'query_ids':qids,
            'clause_delivery':{e['id']:policy_evidence_delivered(current,e) for e in entries},
            'indication_host_draft':draft['verdict'] if draft else 'model_owned',
            'delivered_locations':[{'document_id':registry.get(v['source_ref']).document_id,'document_name':v['document_name'],'page':v['page_no']} for v in passages]})
    report['summary']={'prescriptions':len(prescriptions),'unique_queries':len(report['queries']),
        'table16_1_delivered':sum(i['clause_delivery'].get('gastritis_indication',False) for i in report['items']),
        'all_required_clauses_delivered':sum(all(i['clause_delivery'].values()) for i in report['items'])}
args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(report['summary'],ensure_ascii=False))
