"""Server-issued exact ranges and conservative table-row coverage."""
import hashlib
import json
import uuid
from app.core.database import execute, fetch_one, utc_now_iso


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def table_row_covered(key, cells, sources, *, context_supplied=False):
    if len(key) != 4 or key[3] is None or not context_supplied:
        return False
    normalize = lambda value: ' '.join(str(value).split())
    values = [normalize(value) for source in sources
              if tuple(source.get(k) for k in ('version_id','parse_run_id','unit_id','row_no')) == tuple(key)
              for value in (source.get('field_spans') or {}).values() if isinstance(value, str)]
    nonempty = [normalize(cell) for cell in cells if normalize(cell)]
    # Exact normalized cell values: substring matching could mistake 10 for 100.
    return bool(nonempty) and all(cell in values for cell in nonempty)


def valid_subset(record, claim, *, qa_run_id, user_id, general_run_id=None):
    if not record or not record.get('returned') or not record.get('citation_eligible'):
        return False
    if record['qa_run_id'] != qa_run_id or record['returned_to'] != user_id:
        return False
    if record.get('general_run_id') != general_run_id:
        return False
    for key in ('source_ref','qa_run_id','general_run_id','tool_call_id','encounter_id','version_id','parse_run_id',
                'page_no','unit_id','representation','row_no','cell_index','generation_id','occurrence_id','atom_id',
                'upload_document_id','record_document_id','original_page_url','content_hash','returned_to',
                'recognition','scan_origin','page_handwriting_signal','source_kind','locator','locators',
                'original_source_url','original_source_urls','physical_spans'):
        if key in claim and claim[key] != record.get(key):
            return False
    start, end = claim.get('start',record['start']), claim.get('end',record['end'])
    if type(start) is not int or type(end) is not int or not record['start'] <= start < end <= record['end']:
        return False
    text = record['excerpt']
    if digest(text) != record['content_hash']:
        return False
    return claim.get('excerpt', text[start-record['start']:end-record['start']]) == text[start-record['start']:end-record['start']]


def resolve_excerpt(record, claim, *, qa_run_id, user_id, general_run_id=None):
    """Resolve a unique literal excerpt, never repair an arbitrary wrong range.

    Models sometimes copy the enclosing returned range instead of calculating
    substring offsets. Only that envelope (or omitted offsets) is recoverable.
    Receipt identity/hash/eligibility still pass the original strict validator.
    No whitespace, Unicode, numbers, or assertion normalization is performed.
    """
    if valid_subset(record, claim, qa_run_id=qa_run_id, user_id=user_id,general_run_id=general_run_id):
        return {**claim, 'start':claim.get('start',record['start']),
                'end':claim.get('end',record['end'])}, 'exact_range'
    if not record or not claim.get('excerpt'):
        return None, 'missing_receipt_or_excerpt'
    envelope={**claim,'start':record['start'],'end':record['end'],'excerpt':record['excerpt']}
    if not valid_subset(record,envelope,qa_run_id=qa_run_id,user_id=user_id,general_run_id=general_run_id):
        return None, 'receipt_identity_hash_or_eligibility'
    if any(claim.get(k) is not None and claim[k]!=record[k] for k in ('start','end')):
        return None, 'incorrect_explicit_range'
    text=record['excerpt'];excerpt=claim['excerpt'];offset=text.find(excerpt)
    if offset<0:return None, 'excerpt_not_literal'
    if text.find(excerpt,offset+1)>=0:return None, 'ambiguous_excerpt'
    resolved={**claim,'start':record['start']+offset,'end':record['start']+offset+len(excerpt)}
    if not valid_subset(record,resolved,qa_run_id=qa_run_id,user_id=user_id,general_run_id=general_run_id):
        return None, 'resolved_range_invalid'
    return resolved, 'unique_literal_in_returned_envelope'


def match_window(text, start, end):
    """Whole hit lines/clauses plus one neighboring clause on either side.

    Never clip a long clause: its assertion may precede the literal hit. Table
    headers are returned separately by read_original as authenticated receipts.
    """
    import re
    boundaries=[0]+[m.end() for m in re.finditer(r'[\n。；;]+',text)]+[len(text)]
    left=max(i for i,b in enumerate(boundaries) if b<=start)
    right=next((i for i,b in enumerate(boundaries) if b>=end),len(boundaries)-1)
    return boundaries[max(0,left-1)],boundaries[min(len(boundaries)-1,right+1)]


def register(conn, context, tool_call_id, *, unit_id, page_no, representation, start, end,
             text, quality, citation_eligible=False, text_start=0, **provenance):
    excerpt = text[start-text_start:end-text_start]
    if context.get('source_kind') == 'mda_medcase':
        if page_no is not None: raise ValueError('SNAPSHOT_PAGE_INVALID')
        from app.services.patient_record_runtime_source import receipt_provenance
        provenance.update(receipt_provenance(conn,context,unit_id,start,end,excerpt,representation,provenance,citable=citation_eligible))
    source = {**provenance, 'source_ref':str(uuid.uuid4()), 'qa_run_id':context['qa_run_id'],
              'tool_call_id':tool_call_id, 'encounter_id':context['encounter_id'],
              'version_id':context['version_id'], 'parse_run_id':context['parse_run_id'],
              'upload_document_id':context['document_id'], 'page_no':page_no, 'unit_id':unit_id,
              'representation':representation, 'start':start, 'end':end, 'excerpt':excerpt,
              'quality':quality, 'original_page_url':None if context.get('source_kind')=='mda_medcase' else f"/api/v1/patient-records/versions/{context['version_id']}/pages/{page_no}.png",
              'returned_to':context['user_id'], 'content_hash':digest(excerpt),
              'citation_eligible':citation_eligible, 'returned':False, 'returned_at':utc_now_iso()}
    if context.get('general_run_id'):
        source['general_run_id']=context['general_run_id']
    execute(conn, '''INSERT INTO patient_record_returned_sources(source_ref,qa_run_id,payload_json)
                    VALUES(%s,%s,%s)''', (source['source_ref'],context['qa_run_id'],json.dumps(source,ensure_ascii=False)))
    return source


def lookup(conn, context, source_ref):
    row=fetch_one(conn, 'SELECT payload_json FROM patient_record_returned_sources WHERE source_ref=%s AND qa_run_id=%s',
                  (source_ref,context['qa_run_id']))
    if not row:
        return None
    source=json.loads(row['payload_json'])
    if any(source.get(k)!=context.get(k) for k in ('qa_run_id','general_run_id','version_id','parse_run_id','encounter_id')):
        return None
    if not source.get('returned') or source['returned_to'] != context['user_id']:
        return None
    return source


def validate_citation(conn, context, claim, user=None):
    # Public validator rechecks the live binding; a stored receipt alone cannot
    # authorize publication after a void, permission revocation or parse change.
    from app.services.patient_record_run_context import revalidate
    revalidate(conn,context,user,lock=True)
    record=lookup(conn,context,claim.get('source_ref'))
    if context.get('source_kind')=='mda_medcase' and record:
        from app.services.patient_record_runtime_source import receipt_provenance
        try:
            checked=receipt_provenance(conn,context,record['unit_id'],record['start'],record['end'],record['excerpt'],record['representation'],record,citable=True)
            if any(record.get(k)!=v for k,v in checked.items()): return False
        except (ValueError,KeyError,TypeError,OSError): return False
    return valid_subset(record,claim,qa_run_id=context['qa_run_id'],user_id=context['user_id'],
                        general_run_id=context.get('general_run_id'))



def mark_returned(conn,context,tool_call_id,result):
    """Activate only receipts included in a successfully gated tool result.

    A caller catching a failed tool and committing its transaction cannot turn
    merely staged content into evidence that was returned to the caller.
    """
    refs=[];compact=[]
    # A compact source carries only source_ref; the response states the call
    # identity once, and SQL rechecks that each receipt belongs to this call.
    owned=(isinstance(result,dict) and result.get('tool_call_id')==tool_call_id
           and result.get('qa_run_id')==context['qa_run_id']
           and result.get('general_run_id')==context.get('general_run_id'))
    def visit(value):
        if isinstance(value,dict):
            if (value.get('tool_call_id')==tool_call_id and value.get('source_ref')
                    and (not context.get('general_run_id') or (
                        value.get('qa_run_id')==context['qa_run_id']
                        and value.get('general_run_id')==context['general_run_id']
                        and value.get('returned_to')==context['user_id']))):
                value['returned']=True
                refs.append(value['source_ref'])
            elif owned and 'tool_call_id' not in value and isinstance(value.get('source_ref'),str):
                compact.append(value['source_ref'])
            for child in value.values():visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
    visit(result)
    if refs:
        execute(conn,"""UPDATE patient_record_returned_sources SET payload_json=
            (payload_json::jsonb || '{"returned":true}'::jsonb)::text
            WHERE qa_run_id=%s AND source_ref=ANY(%s)""",(context['qa_run_id'],refs))
    if compact:
        execute(conn,"""UPDATE patient_record_returned_sources SET payload_json=
            (payload_json::jsonb || '{"returned":true}'::jsonb)::text
            WHERE qa_run_id=%s AND source_ref=ANY(%s) AND payload_json::jsonb->>'tool_call_id'=%s
              AND payload_json::jsonb->>'returned_to'=%s""",
            (context['qa_run_id'],compact,tool_call_id,context['user_id']))
