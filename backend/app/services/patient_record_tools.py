"""Four model-free tools. Transport adapters never duplicate their execution."""
import uuid
from fastapi import HTTPException
from app.core.database import fetch_all
from app.services import patient_record_access as access, patient_record_chat as chat
from app.services import patient_record_processing as processing, patient_record_facts_storage as facts
from app.services import patient_record_search as search, patient_record_qa_evidence as evidence
from app.services.patient_record_qa_contract import ToolInput, DIMENSIONS
from app.services.patient_record_scan_hint import (SCAN_HINT, HANDWRITING_HINT, annotate_fact_sources,
    unit_recognition, unit_scan_origin, page_handwriting_signal, page_scan_origin)


def _origin_notice(scan=False, handwriting=False):
    return '；'.join(text for text, active in ((SCAN_HINT, scan), (HANDWRITING_HINT, handwriting)) if active)


def chunk_end(text, start, budget=8000):
    """UTF-8 bytes are a conservative upper bound for byte-fallback tokenizers.

    No model tokenizer is selected in M1. 8000 bytes never means 8000 Chinese
    characters; preserve code points and return every remaining character.
    """
    end, used=start,0
    while end<len(text) and used+len(text[end].encode('utf-8'))<=budget:
        used+=len(text[end].encode('utf-8')); end+=1
    return end


def metadata(conn,ctx):
    counts={d:{'count':0,'needs_review':0} for d in DIMENSIONS}
    if ctx['generation_id']:
        for row in fetch_all(conn,"""SELECT dimension,count(*) AS count,
            count(*) FILTER(WHERE quality='needs_review') AS needs_review FROM encounter_facts
            WHERE generation_id=%s GROUP BY dimension""",(ctx['generation_id'],)):
            counts[row['dimension']]={k:row[k] for k in ('count','needs_review')}
    return {'dimensions':counts,'classification_status':'published' if ctx['generation_id'] else 'unavailable',
            'has_published':bool(ctx['generation_id']),'generation_id':ctx['generation_id'],**(ctx.get('facts_availability') or {})}


def _patient_record_overview(conn,ctx,version,run,args,call_id):
    from app.services.patient_record_run_context import context_view
    rows=[] if version.get('source_kind')=='mda_medcase' else processing.page_rows(conn,run['parse_run_id'])
    scan_pages=[r['page_no'] for r in rows if page_scan_origin(r)]
    return {'encounter':context_view(conn,ctx,ctx.get('_user')),
            'page_count':None if version.get('source_kind')=='mda_medcase' else len(rows),'directory':ctx['directory'],**metadata(conn,ctx),
            'classification_batch_status':facts.progress(conn,run['parse_run_id']),
            'failed_pages':[r['page_no'] for r in rows if r['status']=='failed'],
            'unfinished_pages':[r['page_no'] for r in rows if r['status'] not in (*processing.SUCCESS,'failed')],
            'low_confidence_pages':[r['page_no'] for r in rows if r['quality_grade']=='低可信度'],
            'needs_review_pages':[r['page_no'] for r in rows if r['quality_grade']=='需核对'],
            'scan_origin_pages':scan_pages,
            'notice':(ctx.get('facts_availability') or {}).get('notice','')+'计数不代表事实完整；未报警也不代表转录完整。'+
                     (SCAN_HINT+'。' if scan_pages else '')}


def _patient_record_list_records(conn,ctx,version,run,args,call_id):
    if args.category not in DIMENSIONS:
        raise HTTPException(422,'PATIENT_RECORD_CATEGORY_REQUIRED')
    meta=metadata(conn,ctx)  # all eight dimensions before category traversal
    if not ctx['generation_id']:
        return {**meta,'status':'classification_unavailable','items':[],'total':None,'next_cursor':None}
    all_items=[]; page=1
    while True:
        batch=facts.list_facts(conn,version,run,args.category,page=page,page_size=200,generation_id=ctx['generation_id'])
        all_items.extend(batch['items'])
        if len(all_items)>=batch['total']: break
        if not batch['items']: raise HTTPException(409,'PATIENT_RECORD_INCOMPLETE_CLASSIFICATION')
        page+=1
    selected=all_items[args.cursor:args.cursor+args.page_size]
    if version.get('source_kind')!='mda_medcase': annotate_fact_sources(conn,ctx['parse_run_id'],selected)
    items=[]
    for fact in selected:
        sources=[]
        for raw in fact['sources']:
            if raw.get('version_id') != ctx['version_id'] or raw.get('parse_run_id') != ctx['parse_run_id']:
                raise HTTPException(409,'PATIENT_RECORD_SOURCE_SCOPE_INVALID')
            text=raw.get('excerpt') or ''
            sources.append(evidence.register(conn,ctx,call_id,unit_id=raw['unit_id'],page_no=raw['page_no'],
                representation='classification_excerpt',start=0,end=len(text),text=text,quality=fact['quality'],
                generation_id=ctx['generation_id'],occurrence_id=fact['occurrence_id'],atom_id=raw.get('atom_id'),
                row_no=raw.get('row_no'),field_spans=raw.get('field_spans'),record_document_id=raw.get('document_id'),
                **({'recognition':'ocr'} if raw.get('recognition') == 'ocr' else {}),
                **({'scan_origin':True} if raw.get('scan_origin') else {}),
                **({'page_handwriting_signal':True} if raw.get('page_handwriting_signal') else {})))
        notice=_origin_notice(any(s.get('scan_origin') for s in fact['sources']),
                              any(s.get('page_handwriting_signal') for s in fact['sources']))
        items.append({**fact,'sources':sources,**({'notice':notice} if notice else {})})
    return {**meta,'status':'complete','items':items,'total':len(all_items),
            'next_cursor':args.cursor+len(items) if args.cursor+len(items)<len(all_items) else None}


def _patient_record_search(conn,ctx,version,run,args,call_id):
    if not args.keywords or any(not word.strip() or len(word)>100 for word in args.keywords):
        raise HTTPException(422,'PATIENT_RECORD_KEYWORDS_INVALID')
    documents={uid:doc for doc in ctx['directory']['items'] for uid in doc['unit_ids']}
    scanned=access.scan_search(conn,version,run,[] if version.get('source_kind')=='mda_medcase' else processing.page_rows(conn,run['parse_run_id']),
                               list(dict.fromkeys(args.keywords)),include_other_text=args.include_other_text,
                               document_by_unit=documents,physical=True,merge_windows=True)
    if version.get('source_kind')=='mda_medcase':
        scanned.update(unsearched_pages=[],match_count=len(scanned['items']))
    selected=scanned['items'][args.cursor:args.cursor+min(args.page_size,100)]
    items=[]
    for match in selected:
        # Only the returned match is registered as a candidate, never as read evidence.
        sources=[]
        for origin in match.get('matches',[match]):
            snippet=origin['snippet']; text=snippet['match']
            sources.append(evidence.register(conn,ctx,call_id,unit_id=origin['unit_id'],page_no=origin['page_no'],
                representation=origin['representation'],start=origin['match_start'],end=origin['match_end'],
                text=text,text_start=origin['match_start'],quality=origin['quality_grade'] or 'snapshot_original',
                record_document_id=(origin.get('document') or {}).get('document_id'),
                match_start=origin['match_start'],match_end=origin['match_end'],
                **({'recognition':'ocr'} if origin.get('recognition') == 'ocr' else {}),
                **({'scan_origin':True} if origin.get('scan_origin') else {}),
                **({'page_handwriting_signal':True} if origin.get('page_handwriting_signal') else {})))
        public_match={key:value for key,value in match.items() if key!='matches'}
        notice=_origin_notice(match.get('scan_origin'),match.get('page_handwriting_signal'))
        items.append({**public_match,'source':sources[0],'sources':sources,
                      **({'notice':notice} if notice else {})})
    return {'status':'partial' if scanned['unsearched_pages'] or scanned.get('completeness',{}).get('status') not in (None,'complete') else 'complete','items':items,
            'total':len(scanned['items']),'match_count':scanned['match_count'],
            'unsearched_pages':scanned['unsearched_pages'], 'completeness':scanned.get('completeness'),
            'next_cursor':args.cursor+len(items) if args.cursor+len(items)<len(scanned['items']) else None,
            'notice':'在本版已查范围内未找到' if not scanned['items'] else None}



def table_header(unit, text, representation):
    """Only actual HTML th rows; never guess a header from visual position."""
    if representation != 'table_text' or unit.get('structure_defect'):
        return ''
    raw = (unit.get('table_ref') or {}).get('raw_structure') or {}
    if not raw.get('html'):
        return ''
    parser = search._Cells()
    parser.feed(raw['html'])
    headers = []
    for row in parser.rows:
        if not any(cell.get('header') for cell in row):
            break
        headers.append(' '.join(cell['text'] for cell in row))
    header = '\n'.join(headers)
    # Oversize headers remain in the lossless main continuation, not truncated.
    return header if text.startswith(header) and len(header.encode('utf-8')) <= 2000 else ''

def physical_table_rows(unit, text, representation, start, end, header):
    """Exact complete HTML rows only; no geometry, snippets or inferred cells."""
    raw=(unit.get('table_ref') or {}).get('raw_structure') or {}
    if representation!='table_text' or unit.get('structure_defect'):
        return []
    if raw.get('html'):
        parser=search._Cells();parser.feed(raw['html']);rows=parser.rows
    elif raw.get('rows'):
        # Native PDF tables also have physical rows. Do not guess which are
        # headers; absent explicit header context still forbids coverage skip.
        rows=[[{'text':str(v) if v is not None else '', 'header':False} for v in row] for row in raw['rows']]
    else:return []
    lines=[' '.join(c['text'] for c in row) for row in rows]
    if '\n'.join(lines)!=text:return []
    result=[];offset=0
    for number,(row,line) in enumerate(zip(rows,lines)):
        stop=offset+len(line)
        if start<=offset<stop<=end and not any(c.get('header') for c in row):
            result.append({'row_no':number,'cells':[c['text'] for c in row],
                'start':offset,'end':min(stop+1,end),'context_supplied':bool(header)})
        offset=stop+1
    return result


def _snapshot_read_original(conn,ctx,version,run,args,call_id,*,byte_budget=8000,max_items=8):
    from app.services.patient_record_runtime_source import snapshot_material
    snap,directory=snapshot_material(conn,version)
    units=snap['units']; by_id={u['unit_id']:u for u in units}
    offset=0; window_end=None
    if args.page_no is not None or args.representation!='full_text':
        raise HTTPException(422,'PATIENT_RECORD_SOURCE_UNSUPPORTED')
    if args.continuation or args.source_ref:
        receipt=evidence.lookup(conn,ctx,args.continuation or args.source_ref)
        if not receipt: raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
        if args.continuation:
            state=receipt.get('snapshot_continuation')
            if not state: raise HTTPException(422,'PATIENT_RECORD_CONTINUATION_INVALID')
            selected,index,offset,window_end=state
        else:
            selected=[receipt['unit_id']];index=0
        if args.unit_id and args.unit_id!=selected[index]: raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
        if args.match_context and not args.continuation:
            # Multi-unit search navigation starts at the literal hit, not a fake page.
            offset,window_end=evidence.match_window(by_id[selected[0]]['full_text'],receipt['match_start'],receipt['match_end'])
    else:
        selected=[u['unit_id'] for u in units if
            (not args.unit_id or u['unit_id']==args.unit_id) and
            (not args.record_document_id or any(n['document_id']==args.record_document_id and u['unit_id'] in n['unit_ids'] for n in directory['items']))]
        if not args.unit_id and not args.record_document_id: raise HTTPException(422,'PATIENT_RECORD_LOCATION_REQUIRED')
        index=0
    if not selected or any(uid not in by_id for uid in selected): raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
    items=[];remaining=byte_budget;continuation=None
    while index<len(selected) and remaining>3 and len(items)<max_items:
        unit=by_id[selected[index]];text=unit['full_text']
        end=chunk_end(text,offset,remaining)
        if window_end is not None:end=min(end,window_end)
        if end<=offset: break
        next_index,next_offset=(index+1,0) if end==(window_end if window_end is not None else len(text)) else (index,end)
        state=[selected,next_index,next_offset,window_end] if next_index<len(selected) else None
        source=evidence.register(conn,ctx,call_id,unit_id=unit['unit_id'],page_no=None,
            representation='full_text',start=offset,end=end,text=text,quality='snapshot_original',citation_eligible=True,
            snapshot_continuation=state,unit_length=len(text))
        visible={k:v for k,v in source.items() if k!='snapshot_continuation'}
        items.append(dict(text=text[offset:end],source=visible,coordinates=None,quality='snapshot_original',
            table_rows=[],table_header='',usage_restrictions=[],notice='静态院内快照；不证明院内资料完整。'))
        continuation=source['source_ref'] if state else None
        remaining-=len(text[offset:end].encode());index,offset=next_index,next_offset
    return dict(status='complete',items=items,continuation=continuation)


def _patient_record_read_original(conn,ctx,version,run,args,call_id):
    if version.get('source_kind')=='mda_medcase': return _snapshot_read_original(conn,ctx,version,run,args,call_id)
    receipt = evidence.lookup(conn,ctx,args.continuation) if args.continuation else None
    if args.record_document_id or (receipt or {}).get('batch_read'):
        # The legacy transport declares the same document locator. Reuse the
        # physical range reader and keep its usual full per-item sources.
        from app.services import patient_record_slim_tools as slim
        from app.services.tool_runtime.patient_record_tool_catalog import OriginalInput
        return slim.read_original(conn,{**ctx,'_full_source_transport':True},version,run,
            OriginalInput.model_validate(args.model_dump()),call_id)
    page,uid,representation,start=args.page_no,args.unit_id,args.representation,0
    provenance={}; page_mode=uid is None; window_source=None; window_end=None
    if args.source_ref or args.continuation:
        source=evidence.lookup(conn,ctx,args.continuation or args.source_ref)
        if not source: raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
        page,uid=source['page_no'],source['unit_id']
        representation=source['representation'] if source['representation'] in {'full_text','table_text'} else 'full_text'
        provenance={k:source.get(k) for k in ('generation_id','occurrence_id','atom_id','row_no','cell_index','record_document_id')}
        page_mode=False
        if args.continuation:
            location=source.get('next_location')
            if not location: raise HTTPException(422,'PATIENT_RECORD_CONTINUATION_INVALID')
            page,uid,representation,start,page_mode=location
            if uid!=source['unit_id']: provenance={}
            window_end=source.get('window_end')
        elif args.match_context:
            if source.get('match_start') is None or source.get('match_end') is None:
                raise HTTPException(422,'PATIENT_RECORD_MATCH_REQUIRED')
            window_source=source
        if args.page_no is not None and args.page_no!=page or args.unit_id and args.unit_id!=uid:
            raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
    if not page: raise HTTPException(422,'PATIENT_RECORD_LOCATION_REQUIRED')
    content=access.page_content(conn,version,run,page,view='all')
    if content['page']['status'] not in processing.SUCCESS:
        raise HTTPException(409,'PATIENT_RECORD_PAGE_UNAVAILABLE')
    units=content['units']
    if uid is not None:
        index=next((i for i,u in enumerate(units) if u['unit_id']==uid),None)
        if index is None: raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
    else: index=0
    if not units:
        return {'items':[],'continuation':None,'status':'empty_page','page_no':page}
    items=[]; remaining=8000; continuation=None
    while index<len(units):
        unit=units[index]
        current_representation=representation if not items else 'full_text'
        if current_representation=='table_text':
            if unit.get('unit_type')!='table': raise HTTPException(422,'PATIENT_RECORD_REPRESENTATION_INVALID')
            text=search.physical_text(unit,'table_text')
        else: text=search.physical_text(unit,'full_text')
        # Default page reads keep the full physical table, including long tables.
        if unit.get('unit_type')=='table' and (not text or text == ((unit.get('table_ref') or {}).get('raw_structure') or {}).get('html')):
            current_representation='table_text'; text=search.physical_text(unit,'table_text')
        current_start=start if not items else 0
        if window_source:
            current_start,window_end=evidence.match_window(text,window_source['match_start'],window_source['match_end'])
        header=table_header(unit,text,current_representation) if current_start else ''
        header_bytes=len(header.encode('utf-8'))
        available=remaining-header_bytes
        end=chunk_end(text,current_start,available) if available>0 else current_start
        if window_end is not None:end=min(end,window_end)
        # Keep a whole next unit for the next call when it cannot fit here.
        if end==current_start and items:
            break
        next_location=None
        if end<(window_end if window_end is not None else len(text)): next_location=[page,unit['unit_id'],current_representation,end,page_mode]
        elif page_mode and index+1<len(units): next_location=[page,units[index+1]['unit_id'],'full_text',0,True]
        header_source=None
        if header:
            header_source=evidence.register(conn,ctx,call_id,unit_id=unit['unit_id'],page_no=page,
                representation=current_representation,start=0,end=len(header),text=text,
                quality=unit.get('quality') or content['page']['quality_grade'],citation_eligible=True,
                **({'recognition':'ocr'} if unit_recognition(unit,content['page'],current_representation,physical=True)=='ocr' else {}),
                **({'scan_origin':True} if unit_scan_origin(unit,content['page'],current_representation,physical=True) else {}),
                **({'page_handwriting_signal':True} if page_handwriting_signal(content['page']) else {}))
        source=evidence.register(conn,ctx,call_id,unit_id=unit['unit_id'],page_no=page,
            representation=current_representation,start=current_start,end=end,text=text,
            quality=unit.get('quality') or content['page']['quality_grade'],
            citation_eligible=True,next_location=next_location,**({'window_end':window_end} if window_end is not None else {}),**(provenance if not items else {}),
            **({'recognition':'ocr'} if unit_recognition(unit,content['page'],current_representation,physical=True)=='ocr' else {}),
            **({'scan_origin':True} if unit_scan_origin(unit,content['page'],current_representation,physical=True) else {}),
            **({'page_handwriting_signal':True} if page_handwriting_signal(content['page']) else {}))
        items.append({'text':text[current_start:end],'source':source,
            'coordinates':unit.get('coordinates'),'structure_defect':unit.get('structure_defect'),
            'quality':(unit.get('quality') or {}).get('page_grade') or content['page']['quality_grade'],
            'table_header':header,'header_source':header_source,
            'table_rows':physical_table_rows(unit,text,current_representation,current_start,end,
                header or table_header(unit,text,current_representation)),
            'adjacent_units':{'previous_unit_id':units[index-1]['unit_id'] if index else None,
                              'next_unit_id':units[index+1]['unit_id'] if index+1<len(units) else None},
            'usage_restrictions':unit.get('usage_restrictions',[]),
            'notice':(SCAN_HINT+'。' if source.get('scan_origin') else '') +
                     (HANDWRITING_HINT+'。' if source.get('page_handwriting_signal') else '') +
                     '请核对原页；表格结构存在风险时不推测错位格子的含义。'})
        continuation=source['source_ref'] if next_location else None
        remaining-=len(text[current_start:end].encode('utf-8'))+header_bytes
        if not page_mode or end<len(text) or remaining<=0: break
        index+=1
    return {'status':'complete','items':items,'continuation':continuation}


_EXECUTORS={fn.__name__[1:]:fn for fn in (_patient_record_overview,_patient_record_list_records,
                                 _patient_record_search,_patient_record_read_original)}


def execute_context_tool(conn,ctx,version,run,args,call_id):
    """Shared algorithm only; consumers own authorization and publication."""
    return _EXECUTORS[args.tool](conn,ctx,version,run,args,call_id)


def execute_tool(conn,session_id,user,args: ToolInput):
    ctx,version,run=chat.start_context(conn,session_id,user,args.binding_revision,args.qa_run_id)
    call_id=str(uuid.uuid4())
    result=execute_context_tool(conn,{**ctx,'_user':user},version,run,args,call_id)
    # Recheck permission, lifecycle and immutable parse/page snapshot before publishing.
    chat.start_context(conn,session_id,user,args.binding_revision,ctx['qa_run_id'])
    evidence.mark_returned(conn,ctx,call_id,result)
    return {**{k:ctx[k] for k in ('source_kind','source_metadata') if k in ctx},**result,'tool':args.tool,'qa_run_id':ctx['qa_run_id'],'tool_call_id':call_id,
            'binding_id':ctx['binding_id'],'binding_revision':ctx['revision'],'request':args.model_dump(),
            'encounter_id':ctx['encounter_id'],'version_id':ctx['version_id'],'parse_run_id':ctx['parse_run_id']}


# Every public entry goes through the same per-call authorization and receipt gate.
def patient_record_overview(conn, session_id, user, **params):
    return execute_tool(conn, session_id, user, ToolInput(**params, tool='patient_record_overview'))


def patient_record_list_records(conn, session_id, user, **params):
    return execute_tool(conn, session_id, user, ToolInput(**params, tool='patient_record_list_records'))


def patient_record_search(conn, session_id, user, **params):
    return execute_tool(conn, session_id, user, ToolInput(**params, tool='patient_record_search'))


def patient_record_read_original(conn, session_id, user, **params):
    return execute_tool(conn, session_id, user, ToolInput(**params, tool='patient_record_read_original'))
