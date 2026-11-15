"""Patient-only Source QA index/ACL adapter. Never creates a KB document."""
from __future__ import annotations
import hashlib
import json
import time
from contextlib import nullcontext
from app.core.database import fetch_one, fetch_all, execute
from app.schemas.auth import CurrentUser
from app.services import patient_record_access as access, patient_record_chat as chat
from app.services import patient_record_processing as processing
from app.services.source_qa_contract import digest

SCOPE = 'patient_record'
from app.services.patient_record_runtime_source import metadata

IDENTITY_KEYS = ('user_id','session_id','qa_run_id','binding_id','encounter_id','version_id',
                 'revision','version_revision','document_id','parse_run_id','page_manifest','file_sha256','source_kind','source_manifest','source_metadata')
RUN_IDENTITY_KEYS = IDENTITY_KEYS + ('general_run_id','file_id','structure_id','generation_id','directory','manifest_ref','expected_detail_count')


def load_user(conn, user_id):
    row = fetch_one(conn, 'SELECT user_id,role,display_name,access_profile,is_active FROM users WHERE user_id=%s', (user_id,))
    if not row or row['is_active'] is not True:
        raise ValueError('PATIENT_RECORD_ACTOR_INACTIVE')
    return CurrentUser(user_id=row['user_id'], role=row['role'], display_name=row.get('display_name') or '',
                       access_profile=row.get('access_profile') or 'standard', auth_method='source_qa')


def authorize(conn, auth, requested, *, lock=False):
    frozen = auth.patient_record_context if auth.kind == SCOPE else None
    if not frozen or auth.actor_user_id != frozen['user_id']:
        raise ValueError('PATIENT_RECORD_AUTH_REQUIRED')
    if frozen.get('general_run_id'):
        if auth.session_id or auth.persisted_run_id != frozen['general_run_id']:
            raise ValueError('PATIENT_RECORD_AUTH_REQUIRED')
    elif not auth.session_id or auth.session_id != frozen.get('session_id'):
        raise ValueError('PATIENT_RECORD_AUTH_REQUIRED')
    if (requested.all_readable or requested.folder_ids or requested.document_source_run_ids or
        requested.requested_doc_ids != (frozen['document_id'],)):
        raise ValueError('PATIENT_RECORD_EXACT_SCOPE_REQUIRED')
    if frozen.get('general_run_id'):
        from app.services.patient_record_run_context import revalidate
        current, version, run = revalidate(conn,frozen,lock=lock)
    else:
        user = load_user(conn, auth.actor_user_id)
        current, version, run = chat.start_context(conn, auth.session_id, user, frozen['revision'], frozen['qa_run_id'], lock_version=lock)
    keys=RUN_IDENTITY_KEYS if frozen.get('general_run_id') else IDENTITY_KEYS
    if any(current.get(k) != frozen.get(k) for k in keys):
        raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
    if version['status'] != 'active':
        raise ValueError('PATIENT_RECORD_VERSION_VOIDED')
    return current, version, run


def projection(context):
    from app.services.patient_record_sourceqa_chunks import directory_identity
    return ('pr-sourceqa-his-v1:' if context.get('source_kind')=='mda_medcase' else 'pr-sourceqa-v4:') + digest({**{k:context[k] for k in
        ('version_id','version_revision','document_id','parse_run_id','page_manifest','file_sha256')},
        'directory':directory_identity(context.get('directory',{}))})


def load_directory(conn, version, run):
    from app.services import patient_record_structure_storage as structures
    try:
        return structures.directory(conn,version,run)
    except (ValueError,OSError):
        return {'items':[], 'document_structure':{'status':'failed'}}


def index_context(conn, version):
    run = processing.bound_run(conn, version)
    from app.services.patient_record_runtime_source import source_context
    return dict(**{k:v for k,v in source_context(conn,version).items() if k!='page_manifest'},version_id=version['version_id'],version_revision=version['revision'],
                document_id=version['document_id'],parse_run_id=run['parse_run_id'],
                page_manifest=chat.page_manifest(conn,run),file_sha256=version['file_sha256'],
                directory=load_directory(conn,version,run)), run


def page_units(conn, context, version, run, page):
    """Same-document/page fragments, rebuilt from physical units on every read."""
    from app.services.patient_record_sourceqa_chunks import fragments
    from app.services.patient_record_scan_hint import page_handwriting_signal, page_handwriting_hint
    directory=context.get('directory')
    if directory is None:directory=load_directory(conn,version,run)
    if version.get('source_kind')=='mda_medcase':
        if page is not None: raise ValueError('SNAPSHOT_PAGE_INVALID')
        from app.services.patient_record_runtime_source import snapshot_material
        from app.services.patient_record_sourceqa_chunks import snapshot_fragments
        snap,directory=snapshot_material(conn,version)
        projected=snapshot_fragments(snap['units'],context.get('directory') or directory)
        content={'page':{}}
    else:
        content=access.page_content(conn,version,run,page,view='all')
        projected=fragments(content,directory,page)
    # The whole-directory identity is constant across fragments of this read.
    projection_id=projection(context) if projected else None
    units=[]
    for fragment in projected:
        text=fragment['text'];search_text=fragment['search_text']
        identity=dict(doc_id=context['document_id'],parse_run_id=run['parse_run_id'],
            projection_id=projection_id,version_id=context['version_id'],
            record_document_id=fragment['record_document_id'],physical_spans=fragment['physical_spans'],
            annotation_hash=digest(fragment.get('system_annotations', [])))
        if fragment.get('locators'): identity['locators']=fragment['locators']
        cid='prqa:'+digest(identity)
        units.append(dict(**fragment,chunk_id=cid,candidate_id=cid,
            doc_id=context['document_id'],parse_run_id=run['parse_run_id'],projection_id=projection_id,
            version_id=context['version_id'],run_id=run['parse_run_id'],source_scope=SCOPE,
            doc_version=context['version_id'],file_id=version['file_id'],owner_user_id=version['uploaded_by'],
            page_no=page,paragraph_id=cid,
            text_hash=hashlib.sha256(text.encode()).hexdigest(),
            evidence_text_hash='sha256:'+hashlib.sha256(fragment['evidence_text'].encode()).hexdigest(),
            search_text_hash=hashlib.sha256(search_text.encode()).hexdigest(),
            source_type='paragraph',retrieval_tier=SCOPE,structural_ref=None,
            exact_evidence_scope=identity,source_identity=identity,
            page_handwriting_signal=page_handwriting_signal(content['page']),
            handwriting_notice=page_handwriting_hint(content['page']),
            evidence_recognition={'method':fragment['recognition'] or 'text_layer','scan_origin':fragment['scan_origin']},
            reading_status='text_table_no_verified_columns' if fragment['representation']=='table_text' else 'complete_unit',
            is_searchable=True,lifecycle_status='active'))
    return units


def authorize_retrieval_transmission(conn):
    # Existing patient model consent covers one exact chat endpoint only.
    # Trial retrieval endpoints need their own explicit operator allowlist.
    import os
    from app.core.config import get_settings
    from app.core.forbidden_models import assert_api_base_allowed, assert_model_allowed
    from app.services.reranker_settings_service import resolve_reranker_settings
    settings=get_settings()
    assert_model_allowed(settings.embedding_model_name,where='patient_record_sourceqa_retrieval')
    allowed={v.strip().rstrip('/') for v in os.getenv('PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS','').split(',') if v.strip()}
    reranker=resolve_reranker_settings(conn)
    endpoints=[settings.embedding_api_base or settings.llm_api_base,settings.qdrant_url]
    if reranker.reranker_enabled and reranker.reranker_backend=='remote':
        endpoints.append(reranker.reranker_api_base)
    for endpoint in endpoints:
        assert_api_base_allowed(endpoint,where='patient_record_sourceqa_retrieval')
        if not endpoint or endpoint.rstrip('/') not in allowed:
            raise ValueError('PATIENT_RECORD_RETRIEVAL_ENDPOINT_NOT_AUTHORIZED')


def metadata_stamp(conn, version):
    """Cheap publication fence; never loads patient artifacts or snapshot units."""
    if conn is None: return None
    rows=fetch_all(conn,"""SELECT structure_id,input_hash,status,artifact_sha256,
        md5(COALESCE(result_json,'')) AS result_hash FROM patient_record_structures
        WHERE version_id=%s AND parse_run_id=%s ORDER BY structure_id""",
        (version['version_id'],version['parse_run_id']))
    run=processing.bound_run(conn,version)
    return ({k:version.get(k) for k in ('revision','status','parse_run_id','document_id',
                'file_id','file_sha256','uploaded_by','source_kind','source_metadata_json')},
            chat.page_manifest(conn,run),rows)


def build_index(conn, version_id, user, *, lease=None):
    """Caller commits. Qdrant partial writes have no ready pointer and are unusable."""
    from app.core.config import get_settings
    from app.retrieval.pg_fts import upsert_retrieval_chunks
    from app.retrieval.vector_qdrant import upsert_semantic_chunks
    from app.services import patient_record_job_process as jobs
    if not jobs.preparation_lock(conn,version_id,kind='sourceqa'):
        raise ValueError('PATIENT_RECORD_CONTENT_CHANGED_RETRY')
    version=access.version(conn,version_id,user)
    if version['status']!='active':raise ValueError('PATIENT_RECORD_VERSION_VOIDED')
    stamp=metadata_stamp(conn,version)
    context,run=index_context(conn,version)
    if version.get('source_kind')=='mda_medcase' and metadata(version).get('processing_mode')!='full':
        raise ValueError('PATIENT_RECORD_SNAPSHOT_INDEX_REQUIRES_FULL')
    authorize_retrieval_transmission(conn)
    chunks=[]
    if version.get('source_kind')=='mda_medcase': chunks=page_units(conn,context,version,run,None)
    for page in ([] if version.get('source_kind')=='mda_medcase' else processing.page_rows(conn,run['parse_run_id'])):
        if page['status'] in processing.SUCCESS and page.get('artifact_path'):
            chunks.extend(page_units(conn,context,version,run,page['page_no']))
    if not chunks:raise ValueError('PATIENT_RECORD_INDEX_EMPTY')
    if upsert_retrieval_chunks(chunks,raise_on_error=True,conn=conn)!=len(chunks):
        raise ValueError('PATIENT_RECORD_INDEX_LEXICAL_INCOMPLETE')
    if upsert_semantic_chunks(chunks,raise_on_error=True)!=len(chunks):
        raise ValueError('PATIENT_RECORD_INDEX_VECTOR_INCOMPLETE')
    fresh,_=index_context(conn,version)
    if fresh!=context:raise ValueError('PATIENT_RECORD_CONTENT_CHANGED_RETRY')
    # No row lock spans projection, page reads, embeddings or network writes.
    # Parse-run -> version is the existing writer lock order. Recheck only DB
    # metadata here; reloading a HIS artifact would recreate the long lock.
    if conn is not None:
        fetch_one(conn,'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',
                  (run['parse_run_id'],))
    current=access.version(conn,version_id,user,lock=True)
    if current['status']!='active':raise ValueError('PATIENT_RECORD_VERSION_VOIDED')
    if metadata_stamp(conn,current)!=stamp:raise ValueError('PATIENT_RECORD_CONTENT_CHANGED_RETRY')
    if lease is not None:
        owned=fetch_one(conn,"""SELECT version_id FROM patient_record_sourceqa_indexes
            WHERE version_id=%s AND status='running' AND lease_token=%s AND lease_until>%s FOR UPDATE""",
            (version_id,lease['lease_token'],time.time()))
        if not owned:raise ValueError('PATIENT_RECORD_CONTENT_CHANGED_RETRY')
    collection=get_settings().qdrant_collection
    execute(conn,'''INSERT INTO patient_record_sourceqa_indexes(version_id,projection_id,chunk_count,collection_name)
        VALUES(%s,%s,%s,%s) ON CONFLICT(version_id) DO UPDATE SET projection_id=EXCLUDED.projection_id,
        chunk_count=EXCLUDED.chunk_count,collection_name=EXCLUDED.collection_name,created_at=now(),
        status='complete',attempts=0,error_code=NULL,updated_at=now(),lease_token=NULL,lease_until=0''',
        (version_id,projection(context),len(chunks),collection))
    return {'version_id':version_id,'projection_id':projection(context),'chunks':len(chunks),'collection':collection,
        'fallback_pages':sorted({u['page_no'] for u in chunks if u.get('structure_fallback')}),
        'oversized_row_chunks':[u['chunk_id'] for u in chunks if u.get('oversized_row')]}


def index_row(conn, version_id):
    # Startup owns DDL. A pre-migration read must not abort its caller's transaction.
    from psycopg.errors import UndefinedTable
    try:
        with conn.transaction() if conn is not None else nullcontext():
            return fetch_one(conn,'SELECT * FROM patient_record_sourceqa_indexes WHERE version_id=%s',(version_id,))
    except UndefinedTable:
        return None


ERROR_REASONS = {
    'PATIENT_RECORD_RETRIEVAL_ENDPOINT_NOT_AUTHORIZED':'检索端点未获授权',
    'PATIENT_RECORD_INDEX_EMBEDDING_NOT_AUTHORIZED':'向量模型或端点未获授权或已禁用',
    'PATIENT_RECORD_INDEX_ENDPOINT_DISABLED':'检索模型或端点未启用',
    'PATIENT_RECORD_INDEX_VECTOR_NOT_AUTHORIZED':'向量库端点拒绝访问',
    'FORBIDDEN_MODEL_CONFIGURATION':'模型或端点已禁用',
    'PATIENT_RECORD_ACTOR_INACTIVE':'上传者账号已停用',
    'PATIENT_RECORD_INDEX_ACCESS_DENIED':'上传者当前无权访问病历',
    'PATIENT_RECORD_INDEX_EMPTY':'没有可检索的原文片段',
    'PATIENT_RECORD_INDEX_WORKER_INTERRUPTED':'建立任务中断',
    'PATIENT_RECORD_INDEX_STRUCTURE_CHANGED':'建立期间文书目录已变化',
    'PATIENT_RECORD_CONTENT_CHANGED_RETRY':'建立期间原文或目录已变化',
    'STRUCTURE_INPUT_CHANGED':'建立期间目录输入已变化',
    'SNAPSHOT_VERSION_CHANGED':'建立期间原文版本已变化',
    'SNAPSHOT_DIRECTORY_NOT_READY':'文书目录尚未就绪',
    'STRUCTURE_INPUT_NOT_READY':'目录输入尚未就绪',
    'SNAPSHOT_NOT_READY':'原文快照尚未就绪',
    'PATIENT_RECORD_INDEX_EMBEDDING_UNAVAILABLE':'向量模型暂不可用',
    'PATIENT_RECORD_INDEX_VECTOR_INCOMPLETE':'向量索引写入未完成',
    'PATIENT_RECORD_INDEX_LEXICAL_INCOMPLETE':'原文索引写入未完成',
    'PATIENT_RECORD_INDEX_TIMEOUT':'索引建立超时',
    'PATIENT_RECORD_INDEX_IO_UNAVAILABLE':'索引输入或服务暂不可用',
    'PATIENT_RECORD_INDEX_INVALID_INPUT':'索引输入校验失败',
    'PATIENT_RECORD_VERSION_VOIDED':'病历版本已作废',
    'PATIENT_RECORD_PARSE_NOT_FOUND':'病历解析任务不存在',
    'PATIENT_RECORD_NOT_READABLE':'病历原文或目录尚不可读',
    'PATIENT_RECORD_SNAPSHOT_INDEX_REQUIRES_FULL':'原文快照未完成完整导入',
    'STRUCTURE_ARTIFACT_MISSING_OR_CORRUPT':'目录文件缺失或校验失败',
    'STRUCTURE_RAW_COVERAGE_INVALID':'目录原文覆盖校验失败',
    'PAGE_ARTIFACT_MISSING_OR_CORRUPT':'原文页文件缺失或校验失败',
    'SNAPSHOT_DIRECTORY_CORRUPT':'原文目录校验失败',
    'SNAPSHOT_DIRECTORY_COVERAGE_INVALID':'原文目录覆盖校验失败',
    'SNAPSHOT_ORIGINAL_CORRUPT':'原始快照校验失败',
    'SNAPSHOT_NORMALIZED_CORRUPT':'规范化快照校验失败',
    'SNAPSHOT_ARTIFACT_CORRUPT':'快照文件校验失败',
    'SNAPSHOT_UNIT_CORRUPT':'原文单元校验失败',
    'SNAPSHOT_UNIT_MISSING':'原文单元缺失',
    'SNAPSHOT_MANIFEST_CORRUPT':'原文清单校验失败',
}

# Exact literals only, never accept a provider message or an arbitrary code prefix.
# Retry policy is independent of the user-facing explanation taxonomy above.
RETRYABLE_ERRORS = frozenset({
    'PATIENT_RECORD_INDEX_STRUCTURE_CHANGED', 'PATIENT_RECORD_CONTENT_CHANGED_RETRY',
    'STRUCTURE_INPUT_CHANGED', 'SNAPSHOT_VERSION_CHANGED',
    'SNAPSHOT_DIRECTORY_NOT_READY', 'STRUCTURE_INPUT_NOT_READY', 'SNAPSHOT_NOT_READY',
    'PATIENT_RECORD_NOT_READABLE', 'PATIENT_RECORD_INDEX_WORKER_INTERRUPTED',
    'PATIENT_RECORD_INDEX_EMBEDDING_UNAVAILABLE', 'PATIENT_RECORD_INDEX_VECTOR_INCOMPLETE',
    'PATIENT_RECORD_INDEX_LEXICAL_INCOMPLETE', 'PATIENT_RECORD_INDEX_TIMEOUT',
    'PATIENT_RECORD_INDEX_IO_UNAVAILABLE',
})


def safe_error_reason(code):
    return ERROR_REASONS.get(code,'索引建立未完成，需管理员检查后重建')


def index_notice(error):
    error=str(error or '')
    if 'PATIENT_RECORD_INDEX_FAILED:' in error:
        reason=error.split('PATIENT_RECORD_INDEX_FAILED:',1)[1]
        if reason not in {*ERROR_REASONS.values(),safe_error_reason(None)}:
            reason=safe_error_reason(None)
        return '问答索引建立失败：'+reason+'，请联系管理员'
    if any(code in error for code in ('PATIENT_RECORD_INDEX_MISSING_OR_STALE',
        'PATIENT_RECORD_INDEX_BUILDING','PATIENT_RECORD_INDEX_STRUCTURE_CHANGED')):
        return '这份病历的问答索引正在建立或更新，请稍后再问'
    return None


def require_index(conn, context):
    from app.core.config import get_settings
    if 'directory' in context:
        if context.get('source_kind')=='mda_medcase':
            from app.services.patient_record_runtime_source import snapshot_directory_proof
            version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(context['version_id'],))
            current=snapshot_directory_proof(conn,version)
        else:
            current=load_directory(conn,{'version_id':context['version_id']},{'parse_run_id':context['parse_run_id']})
        if projection({**context,'directory':current})!=projection(context):
            raise ValueError('PATIENT_RECORD_INDEX_STRUCTURE_CHANGED')
    row=index_row(conn,context['version_id'])
    if row and row.get('status')=='failed':
        raise ValueError('PATIENT_RECORD_INDEX_FAILED:'+safe_error_reason(row.get('error_code')))
    if row and row.get('status') in {'pending','running'}:
        raise ValueError('PATIENT_RECORD_INDEX_BUILDING')
    if not row or row['projection_id']!=projection(context) or row['collection_name']!=get_settings().qdrant_collection or row['chunk_count']<=0:
        raise ValueError('PATIENT_RECORD_INDEX_MISSING_OR_STALE')
    return row


def bounded_unit(parent, start, end):
    """An exact physical subrange, rebuilt from its canonical parent at publication."""
    from app.services.patient_record_inline_images import render_text
    raw = parent['evidence_text']
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(raw):
        raise ValueError('PATIENT_RECORD_INDEX_CONTENT_MISMATCH')
    unit = dict(parent)
    for key, lo, hi in (('physical_spans', 'start', 'end'), ('locators', 'unit_start', 'unit_end')):
        spans = []
        for span in parent.get(key, []):
            a, b = max(start, span['chunk_start']), min(end, span['chunk_end'])
            if a < b:
                spans.append({**span, lo: span[lo]+a-span['chunk_start'],
                              hi: span[lo]+b-span['chunk_start'],
                              'chunk_start': a-start, 'chunk_end': b-start})
        if key in parent:
            unit[key] = spans
    annotations = [{**a, 'char_offset': a['char_offset']-start}
                   for a in parent.get('system_annotations', []) if start <= a['char_offset'] < end]
    evidence = raw[start:end]
    identity = {**parent['source_identity'], 'physical_spans': unit.get('physical_spans', []),
                'annotation_hash': digest(annotations)}
    if 'locators' in unit:
        identity['locators'] = unit['locators']
    cid = 'prqa:' + digest(identity)
    unit.update(parent_chunk_id=parent['chunk_id'], parent_range=[start, end],
                chunk_id=cid, candidate_id=cid, paragraph_id=cid,
                source_unit_id=(unit.get('locators') or unit['physical_spans'])[0]['unit_id'],
                evidence_text=evidence, text=render_text(evidence, annotations),
                system_annotations=annotations, source_identity=identity, exact_evidence_scope=identity,
                evidence_text_hash='sha256:'+hashlib.sha256(evidence.encode()).hexdigest())
    return unit


def hydrate(conn, context, version, run, hits):
    pages={}
    result=[]
    for hit in hits:
        if (hit.get('source_scope')!=SCOPE or hit.get('doc_id')!=context['document_id'] or
            hit.get('run_id')!=context['parse_run_id'] or hit.get('projection_id')!=projection(context)):
            raise ValueError('PATIENT_RECORD_INDEX_SCOPE_MISMATCH')
        page=hit['page_no']
        if page not in pages:pages[page]={u['chunk_id']:u for u in page_units(conn,context,version,run,page)}
        unit=pages[page].get(hit.get('parent_chunk_id', hit['chunk_id']))
        if unit and hit.get('parent_chunk_id'):
            unit=bounded_unit(unit, *hit['parent_range'])
        if not unit or hit['chunk_id']!=unit['chunk_id'] or hit.get('evidence_text_hash')!=unit['evidence_text_hash'] or any(
                k in hit and hit[k]!=unit.get(k) for k in ('locators','physical_spans','source_identity','source_unit_id','record_document_id')):
            raise ValueError('PATIENT_RECORD_INDEX_CONTENT_MISMATCH')
        result.append({**unit,**{k:hit[k] for k in ('_lexical_score','_semantic_score','_rrf_score','retrieval_score') if k in hit}})
    return result


def search(conn, *, query, authorization_context, requested_scope, candidate_budget=36,
           provider_recall_budget=None, deadline_monotonic=None, query_vector=None,
           semantic_enabled=True, **unused):
    from app.services.document_retrieval_gateway import RetrievedContextBundle
    from app.retrieval.pg_fts import search_retrieval_chunks_fts
    from app.retrieval.vector_qdrant import search_semantic_remote
    from app.retrieval.pg_qdrant_stack import _merge_hybrid_hits
    context,version,run=authorize(conn,authorization_context,requested_scope)
    require_index(conn,context)
    if deadline_monotonic is not None and time.monotonic()>=deadline_monotonic:
        raise ValueError('PATIENT_RECORD_RETRIEVAL_DEADLINE')
    args=dict(source_scope=SCOPE,doc_projection_triples=[(context['document_id'],context['parse_run_id'],projection(context))],
              require_searchable=True,limit=min(provider_recall_budget or 36,100),deadline_monotonic=deadline_monotonic)
    lexical=search_retrieval_chunks_fts(query,conn=conn,prioritize_query_terms=True,query_facet_ranking=True,**args)
    semantic=search_semantic_remote(query=query,query_vector=query_vector,query_vector_is_authoritative=True,**args) if semantic_enabled and query_vector else []
    merged=_merge_hybrid_hits(lexical,semantic,top_k=candidate_budget,rank_only_fusion=True)
    candidates=hydrate(conn,context,version,run,merged)
    keys=RUN_IDENTITY_KEYS if context.get('general_run_id') else IDENTITY_KEYS
    return RetrievedContextBundle(candidates=tuple(candidates),parent_contexts=(),resolved_scope=None,
        trace={'authorization_scope_hash':digest({k:context.get(k) for k in keys}),
               'patient_record_version':context['version_id'],'semantic_enabled':bool(semantic_enabled and query_vector)},
        receipt={'retrieval_status':'complete' if semantic_enabled and query_vector else 'degraded'},
        limitations=() if semantic_enabled and query_vector else ('patient_record_semantic_unavailable',))
