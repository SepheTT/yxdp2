import sys, json, hashlib
from pathlib import Path
import logging
logging.disable(logging.CRITICAL)
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'backend'),str(Path(__file__).resolve().parent)]
from app.core.database import get_conn, fetch_one
from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, search as search_documents
SKILL='2b37e769-dfcf-42e3-8e2c-32dddb510e1c'; DOC='3c5ba92b-8d35-4fab-a53c-bfec1e42d687'
quote_sel='3. 品种选择：Ⅰ类切口是否选用了指南推荐的一代/二代头孢菌素；是否无指征使用了更高级别或联合用药。'
quote_dur='4. 疗程：Ⅰ类切口预防用药是否在术后 24 小时内停药；超过 24 小时（心脏手术等特殊情况可到 48 小时）要指出。'
scope='针对本次住院就诊，逐台手术、逐种围手术期抗菌药物核对以下6项：'
from legacy_query import build_packet_query as legacy
from app.services.per_check_packet_retrieval import build_packet_query
checks=[dict(check_id='selection',label='品种选择',instruction='逐对象依原病历、绑定规范与原技能方法检查品种选择，范围排除给理由和对象原文。',source_quote=quote_sel),
        dict(check_id='duration',label='疗程',instruction='逐对象依原病历、绑定规范与原技能方法检查疗程；缺实际使用时段需人工。',source_quote=quote_dur)]
refs=[dict(document_name='抗菌药物临床应用指导原则（2015年版）.pdf',section_path=[])]
results=[]
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    admin=fetch_one(conn,"SELECT user_id FROM users WHERE username='admin'")['user_id']
    auth=AuthorizationContext(kind='admin_diagnostic',actor_user_id=str(admin))
    for check in checks[1:]:
        for phase,builder in [('before',legacy),('after',build_packet_query),('literal_control',lambda c,*a,**k: dict(query=c['source_quote']+' '+scope,query_hash=hashlib.sha256((c['source_quote']+' '+scope).encode()).hexdigest()))]:
            built=builder(check,[],refs,object_scope=dict(text=scope))
            bundle=search_documents(conn,query=built['query'],authorization_context=auth,
                requested_scope=RequestedScope(requested_doc_ids=(DOC,)),candidate_budget=12,
                context_token_budget=0,allow_linearrag=False,query_title_context=True)
            items=list(bundle.candidates)[:6]
            hits=[]
            for it in items:
                text=it.get('content') or it.get('chunk_text') or it.get('text') or ''
                hits.append(dict(page_no=it.get('page_no'),target_term_hit=('围手术期' in text or '切口' in text),
                    text_hash=hashlib.sha256(text.encode()).hexdigest()))
            row=dict(check_id=check['check_id'],phase=phase,query_hash=built['query_hash'],query_chars=len(built['query']),
                candidate_count=len(bundle.candidates),retrieval_status=bundle.trace.get('retrieval_status'),deadline_exceeded=bundle.trace.get('deadline_exceeded'),elapsed_ms=bundle.trace.get('elapsed_ms'),top_six=hits,target_term_count=sum(h['target_term_hit'] for h in hits))
            results.append(row)
            print(check['check_id'],phase,'pages',','.join(str(h['page_no']) for h in hits),'target_term_count',row['target_term_count'],flush=True)
Path(__file__).with_name('duration-probe.json').write_text(json.dumps(dict(document_id=DOC,candidate_budget=12,query_title_context=True,generative_model_calls=0,results=results),indent=2))
