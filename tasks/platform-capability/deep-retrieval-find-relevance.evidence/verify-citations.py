"""Verify exported publication citations against exact persisted canonical rows."""
import json
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
OUT=Path(__file__).resolve().parent
results=[]
with psycopg.connect(get_settings().pg_dsn,row_factory=dict_row,options='-c default_transaction_read_only=on') as conn:
    for q in ['Q05','Q06','Q07','Q09']:
        x=json.loads((OUT/(q+'-live.json')).read_text())
        publication=next((t['result_json']['publication_result']['publication'] for t in x['tools']
                         if (t['result_json'].get('publication_result') or {}).get('publication',{}).get('sources')),None)
        checked=[]
        if publication:
            for excerpt in publication['excerpts']:
                source=next(s for s in publication['sources'] if s['source_ref']==excerpt['source_ref'])
                row=conn.execute('SELECT doc_id,parse_run_id,projection_id,page_no,evidence_text,evidence_text_hash FROM kb_chunks WHERE kb_chunk_id=%s',(excerpt['chunk_id'],)).fetchone()
                checks={'document':row['doc_id']==source['document_id'],'parse':row['parse_run_id']==source['parse_run_id'],
                        'projection':row['projection_id']==source['projection_id'],'page':row['page_no']==source['page_no'],
                        'text':row['evidence_text']==excerpt['text'],'hash':row['evidence_text_hash']==excerpt['content_hash']}
                if source['source_type']=='table_row':
                    from app.services.document_ir_repository_service import load_document_ir_view
                    from app.services.document_retrieval_projection_service import build_table_row_context
                    ir=load_document_ir_view(conn,source['parse_run_id'])['document_ir']
                    ref=excerpt['structural_ref']
                    table=next(t for t in ir['tables'] if t['table_id']==ref['table_id'])
                    target=next(r for r in ir['table_rows'] if r['row_id']==ref['row_id'])
                    context=build_table_row_context(table,target,[r for r in ir['table_rows'] if r['table_id']==ref['table_id']],{c['cell_id']:c for c in ir['table_cells']})
                    checks['text']=context['rendered_text']==excerpt['text']
                    checks['hash']=context['rendered_text_hash']==excerpt['content_hash']
                    checks['table_context']=ref['table_context_binding']=={k:v for k,v in context.items() if k!='rendered_text'}
                    checks['structure']=table['structure_html_hash']==ref['paired_structure_hash']
                checked.append({'document_id':source['document_id'],'document_title':source['document_title'],'page':source['page_no'],
                    'chunk_id':excerpt['chunk_id'],'text':excerpt['text'],'checks':checks})
        results.append({'case':q,'has_final_answer':bool(x['answer']),'citations':checked,'all_exact':bool(checked) and all(all(c['checks'].values()) for c in checked)})
    sessions=conn.execute('SELECT session_id FROM agent_runtime_drfind_20261010.agent_sessions ORDER BY session_id').fetchall()
    results.append({'isolated_schema':'agent_runtime_drfind_20261010','session_count':len(sessions),'exported_session_count':4})
(OUT/'citation-verification.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
print([(r.get('case'),r.get('all_exact'),len(r.get('citations') or [])) for r in results if 'case' in r])
