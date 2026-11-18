"""Declared PDF text/cell boundaries with native PDF provenance; no inference."""
from copy import deepcopy
import hashlib
from itertools import groupby

from app.services.patient_record_table_rows import digest, physical_rows
from app.services.patient_record_pdf_table_headers import bind_headers, label
from app.services.patient_record_search import physical_text
from app.services.record_source_raw_entries import SPLIT, partition_text_scopes, validate_projection

SOURCE_TYPE = 'PDF_TEXT_ENTRY'
ADAPTER_VERSION = 'pdf_text_entries/v1'


def text_selection(spec):
    return next((s for s in spec['selections'] if SOURCE_TYPE in s['data_types']), None)


def declared_document_types(spec):
    selection = text_selection(spec)
    if selection is None:
        return set()
    projection = selection.get('raw_projection')
    if not projection:
        raise ValueError('pdf_text_projection_required')
    validate_projection(projection)
    types = set()
    for selector in projection['selectors']:
        if (selector['data_types'] != [SOURCE_TYPE] or not selector.get('data_sources')
                or selector.get('fields') or selector.get('typed_body')):
            raise ValueError('pdf_text_projection_invalid')
        types.update(selector['data_sources'])
    return types


def semantic(value):
    if isinstance(value, dict):
        return {k:semantic(v) for k,v in value.items() if k != 'source_locator'}
    return [semantic(v) for v in value] if isinstance(value, list) else value


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _location(unit, document, representation, text, start=0, end=None, **extra):
    return dict(unit_id=unit['unit_id'], page_no=unit['page_no'], representation=representation,
        char_start=start, char_end=len(text) if end is None else end, source_hash=_hash(text),
        record_document_id=document['document_id'], citation_eligible=False, **extra)


def _columns(table, selector):
    paths = selector.get('table_headers', [])
    if not paths:
        return [], []
    headers = bind_headers(table, dict(field_bindings=dict(value=paths),
        header_labels=selector.get('table_header_labels', [])))
    wanted = {tuple(label(t) for t in path) for path in paths}
    return [c for c,path in enumerate(headers['column_paths'])
        if tuple(label(t) for t in path) in wanted], headers['header_rows']


def _native_spans(parts):
    """Map split coordinates back to physical text, omitting synthetic newlines."""
    spans = []
    offset = 0
    for text, location, verified in parts:
        spans.append((offset, offset + len(text), text, location, verified))
        offset += len(text) + 1

    def locate(start, end):
        for lo, hi, text, location, verified in spans:
            a, b = max(lo, start), min(hi, end)
            if a < b:
                yield (text[a-lo:b-lo], dict(location,
                    char_start=location['char_start'] + a-lo,
                    char_end=location['char_start'] + b-lo), verified)
    return locate


def enumerate_entries(material, spec):
    """Parents cover selected documents; children retain exact unit/cell spans."""
    from app.services.packet_fact_preparation import selected_fields
    selection = text_selection(spec)
    declared = declared_document_types(spec)
    projection = selection['raw_projection']
    docs = sorted((d for d in material['documents'] if d['document_type'] in declared),
        key=lambda d:(d['start_page'],d['document_id']))
    units = {u['unit_id']:u for u in material['units']}
    pages = {p['page_no']:p for p in material['pages']}
    expected_pages = sorted({p for d in docs for p in range(d['start_page'],d['end_page']+1)})
    selected_units = sorted({uid for d in docs for uid in d.get('unit_ids', [])})
    identity = dict(kind='pdf_source_rows',adapter_version=ADAPTER_VERSION,
        **{k:material[k] for k in ('version_id','file_sha256','parse_run_id','structure_id','structure_sha256')},
        declaration_sha256=digest(semantic(spec)),directory_sha256=digest(docs),
        pages=[pages.get(p,dict(page_no=p,status='missing')) for p in expected_pages],
        selected_units=[dict(unit_id=uid,sha256=digest(units[uid]) if uid in units else None)
            for uid in selected_units])
    identity['sha256']=digest(identity)
    gaps, all_rows, target_rows, coverage, decisions, objects = [], [], [], [], [], {}
    def gap(code, **where):
        value=dict(code=code,**where)
        if value not in gaps:gaps.append(value)
    original_ok = bool(material.get('original_verified')) and material.get('status')=='active'
    if not original_ok:gap('original_identity_unverified')
    if not material.get('directory_complete'):gap('directory_incomplete')
    if not docs:gap('declared_documents_unavailable')
    for p in expected_pages:
        page=pages.get(p,{})
        if page.get('status') not in ('success','low_confidence','suspected_blank') or not page.get('artifact_sha256'):
            gap('page_unavailable',page_no=p)
        if not page.get('selected_source'):gap('selected_source_unavailable',page_no=p)
    owners={}
    for doc in docs:
        for uid in doc.get('unit_ids',[]):owners.setdefault(uid,[]).append(doc['document_id'])
    base={k:identity[k] for k in ('version_id','file_sha256','parse_run_id','structure_id','structure_sha256',
        'declaration_sha256','directory_sha256')}
    base['material_sha256']=identity['sha256']
    for order,doc in enumerate(docs):
        selectors=[s for s in projection['selectors'] if doc['document_type'] in s['data_sources']]
        doc_units=[]
        declared_units=doc.get('unit_ids',[])
        for uid in declared_units:
            if uid not in units:
                gap('document_unit_unavailable',record_document_id=doc['document_id'],unit_id=uid);continue
            unit=units[uid]
            if len(owners[uid])!=1:
                gap('unit_multiple_document_owners',unit_id=uid);continue
            if not doc['start_page'] <= unit['page_no'] <= doc['end_page']:
                gap('unit_page_outside_document',unit_id=uid);continue
            doc_units.append(unit)
        doc_units.sort(key=lambda u:(u['page_no'],u.get('order_index',0),u['unit_id']))
        if not doc_units:gap('document_units_unavailable',record_document_id=doc['document_id'])
        parent_sources, source_texts, qualities = [], {}, {}
        for unit in doc_units:
            page=pages.get(unit['page_no'],{})
            selected_ok=bool(page.get('selected_source')) and (unit.get('source') or {}).get('method')==page['selected_source']
            page_ok=page.get('status') in ('success','low_confidence','suspected_blank') and bool(page.get('artifact_sha256'))
            if not selected_ok:gap('selected_source_mismatch',unit_id=unit['unit_id'])
            raw=(unit.get('table_ref') or {}).get('raw_structure') or {}
            rep='table_text' if unit['unit_type']=='table' and (raw.get('rows') or raw.get('html')) else 'full_text'
            text=physical_text(unit,rep)
            source_texts[unit['unit_id']]=(rep,text)
            qualities[unit['unit_id']]=original_ok and selected_ok and page_ok and not unit.get('structure_defect')
            if text:parent_sources.append(_location(unit,doc,rep,text))
        parent_identity=dict(schema_version='pdf-parent-source-identity/v1',**base,
            record_document_id=doc['document_id'],document_type=doc['document_type'],
            sources=deepcopy(parent_sources),text_sha256=digest(''.join(source_texts[u['unit_id']][1] for u in doc_units)))
        parent_id='rsp_'+digest(parent_identity)[:32]
        parent=dict(row_id=parent_id,detail_id='pdf:'+doc['document_id'],data_type=SOURCE_TYPE,
            source_order=order,raw_fields=dict(document_type=doc['document_type'],
                entry_text=''.join(source_texts[u['unit_id']][1] for u in doc_units),recorded_time_raw=None),
            sources=parent_sources,verified=bool(parent_sources) and all(qualities.values()),
            recorded_time_raw=None,pdf_identity=parent_identity)
        all_rows.append(parent)
        pending=[]; document_unknown=False
        def add_scope(parts,selector,*,selected_value=False):
            nonlocal document_unknown
            text='\n'.join(part[0] for part in parts)
            locate=_native_spans(parts)
            scopes=partition_text_scopes(text,selector,selected_value=selected_value)
            for scope in scopes:
                if scope['empty_heading'] and selector.get('empty_heading_document_unknown'):
                    document_unknown=True
                offset=scope['start']
                segments=[]
                cursor=0
                for part in scope['segments']:
                    found=list(locate(offset+part['start'],offset+part['end']))
                    if not found:continue
                    literal=''.join(fragment[0] for fragment in found)
                    sources=[fragment[1] for fragment in found]
                    state,reason=part['state'],part['reason']
                    if state=='candidate_entry' and len(sources)>1:
                        state,reason='unresolved_block','cross_unit_entry_boundary_unconfirmed'
                    if state!='structural_fragment':
                        pending.append((literal,state,sources,reason,all(fragment[2] for fragment in found)))
                    segments.append(dict(part,state=state,reason=reason,start=cursor,
                        end=cursor+len(literal),source_fragments=sources))
                    cursor+=len(literal)
                native=list(locate(scope['start'],scope['end']))
                scope_text=''.join(fragment[0] for fragment in native)
                coverage.append(dict(parent_row_id=parent_id,detail_id=parent['detail_id'],
                    binding='native_pdf_cell' if selected_value else 'native_pdf_unit_heading',
                    declared_object_scope=True,
                    scope_chars=len(scope_text),scope_sha256=digest(scope_text),
                    source_fragments=[fragment[1] for fragment in native],segments=segments,
                    covered_chars=cursor,unexplained_chars=len(scope_text)-cursor))
        def unit_part(unit):
            uid=unit['unit_id']
            rep,text=source_texts[uid]
            return text,_location(unit,doc,rep,text),qualities[uid]

        # An invalid/missing unit cannot certify adjacency. In that case the
        # document already has a coverage gap and we only split individual units.
        prose_starts={}
        if len(doc_units)==len(declared_units) and any(s.get('join_adjacent_text_units') for s in selectors):
            for is_table,group in groupby(doc_units,key=lambda unit:unit['unit_type']=='table'):
                if is_table:continue
                run=list(group)
                prose_starts[run[0]['unit_id']]=[unit_part(unit) for unit in run]
        for unit in doc_units:
            text,location,verified_unit=unit_part(unit)
            for selector in selectors:
                if unit['unit_type']=='table' and selector.get('table_headers'):
                    table=physical_rows(unit)
                    columns,header_rows=_columns(table,selector)
                    if not columns:
                        if not any(path[0] in text for path in selector['table_headers']):
                            continue
                        # A declared table with no proved column cannot certify
                        # that no diagnosis exists. Preserve its original block.
                        if text:
                            pending.append((text,'unresolved_block',[location],'table_header_unbound',False))
                            coverage.append(dict(parent_row_id=parent_id,detail_id=parent['detail_id'],
                                binding='native_pdf_table_unknown',declared_object_scope=True,
                                reason='table_header_unbound',scope_chars=len(text),scope_sha256=digest(text),
                                source_fragments=[deepcopy(location)],segments=[dict(state='unresolved_block',
                                    start=0,end=len(text),reason='table_header_unbound',source_fragments=[deepcopy(location)])],
                                covered_chars=len(text),unexplained_chars=0))
                        continue
                    for physical in table['rows']:
                        if physical['row_no'] in header_rows:continue
                        seen_cells=set()
                        for col in columns:
                            cell=physical['slots'][col] if col<len(physical['slots']) else None
                            if cell is None or not cell['text'].strip():continue
                            key=(cell['row_no'],cell['cell_no'])
                            if key in seen_cells:continue
                            seen_cells.add(key)
                            loc=dict(location,char_start=cell['char_start'],char_end=cell['char_end'],
                                row_no=cell['row_no'],column=col)
                            verified=verified_unit and not table['issues'] and cell['col_span']==1
                            add_scope([(cell['text'],loc,verified)],selector,selected_value=True)
                elif unit['unit_type']!='table':
                    parts=(prose_starts.get(unit['unit_id']) if prose_starts and selector.get('join_adjacent_text_units')
                        else [(text,location,verified_unit)])
                    if parts:add_scope(parts,selector)

        # Assess outside context after all scopes exist, since a scope may own
        # parts of later units in the same document.
        for unit in doc_units:
            text,location,_=unit_part(unit)
            intervals=sorted((s['char_start'],s['char_end']) for c in coverage
                if c['parent_row_id']==parent_id for s in c['source_fragments']
                if s['unit_id']==unit['unit_id'] and s['representation']==location['representation'])
            outside=[];cursor=0
            for lo,hi in intervals:
                if lo>cursor:outside.append((cursor,lo))
                cursor=max(cursor,hi)
            if cursor<len(text):outside.append((cursor,len(text)))
            for lo,hi in outside:
                context_location=dict(location,char_start=lo,char_end=hi)
                coverage.append(dict(parent_row_id=parent_id,detail_id=parent['detail_id'],
                    binding='native_pdf_document_context',reason='outside_declared_scope',declared_object_scope=False,
                    scope_chars=hi-lo,scope_sha256=digest(text[lo:hi]),source_fragments=[context_location],
                    segments=[dict(state='structural_fragment',start=0,end=hi-lo,
                        reason='outside_declared_scope',source_fragments=[context_location])],
                    covered_chars=hi-lo,unexplained_chars=0))
        if document_unknown:
            pending=[(parent['raw_fields']['entry_text'],'unresolved_block',deepcopy(parent_sources),
                'heading_content_cross_unit_unbound',parent['verified'])]
            coverage=[c for c in coverage if c['parent_row_id']!=parent_id]
            for loc in parent_sources:
                size=loc['char_end']-loc['char_start']
                coverage.append(dict(parent_row_id=parent_id,detail_id=parent['detail_id'],
                    binding='native_pdf_document_unknown',reason='heading_content_cross_unit_unbound',
                    declared_object_scope=True,
                    scope_chars=size,scope_sha256=digest(source_texts[loc['unit_id']][1]),source_fragments=[deepcopy(loc)],
                    segments=[dict(state='unresolved_block',start=0,end=size,reason='heading_content_cross_unit_unbound',
                        source_fragments=[deepcopy(loc)])],covered_chars=size,unexplained_chars=0))
        seen=set()
        for text,state,sources,reason,verified in pending:
            raw_identity=dict(schema_version='pdf-raw-source-identity/v1',**base,
                record_document_id=doc['document_id'],parent_identity_sha256=digest(parent_identity),
                split_version=SPLIT,projection_sha256=digest(projection),sources=deepcopy(sources),text_sha256=digest(text))
            rid='rsr_'+digest([raw_identity,state])[:32]
            if rid in seen:continue
            seen.add(rid)
            row=dict(row_id=rid,parent_row_id=parent_id,detail_id=parent['detail_id'],data_type=SOURCE_TYPE,
                source_order=order,raw_fields=dict(entry_text=text,recorded_time_raw=None),sources=sources,
                source_fragments=deepcopy(sources),verified=verified and bool(sources),projection_state=state,
                raw_identity=raw_identity,recorded_time_raw=None)
            target_rows.append(row)
            selected,_,missing,mismatched=selected_fields(row['raw_fields'],selection)
            issues=[] if row['verified'] else ['source_fields_or_original_unverified']
            if state=='unresolved_block':issues.append('raw_entry_boundary_unknown')
            if missing:issues.append('source_field_unknown')
            status='unknown' if issues else 'included'
            decision=dict(row_id=rid,detail_id=row['detail_id'],data_type=SOURCE_TYPE,status=status,
                reason=issues[0] if issues else 'exact_selection',object_id=rid)
            if selected=='excluded' and not issues:
                decision.update(status='excluded',reason='exact_value_not_selected',fields=mismatched)
                decision.pop('object_id')
            else:
                objects[rid]=dict(entry_id=rid,name=text or '未分清的原文范围',source_role='source_row',
                    source_status=status,members=[deepcopy(row)],raw_fields=deepcopy(row['raw_fields']),
                    sources=deepcopy(sources),field_sources=dict(entry_text=deepcopy(sources)),issues=issues)
            decisions.append(decision)
        for item in (c for c in coverage if c['parent_row_id']==parent_id):
            item['scope_id']='rps_'+digest([parent_id,item['binding'],item['source_fragments'],item['scope_sha256']])[:32]
            for segment in item['segments']:
                if segment['state']=='structural_fragment':continue
                matching=[row for row in target_rows if row['parent_row_id']==parent_id
                    and row['projection_state']==segment['state'] and all(any(
                        all(f.get(k)==s.get(k) for k in ('unit_id','page_no','representation','source_hash','record_document_id'))
                        and s['char_start']<=f['char_start']<f['char_end']<=s['char_end'] for s in row['sources'])
                        for f in segment['source_fragments'])]
                if len(matching)!=1:raise ValueError('pdf_text_scope_object_unbound')
                row=matching[0];segment['row_id']=row['row_id']
                row.setdefault('source_scope_ids',[]).append(item['scope_id'])
        # Objects own immutable member copies, including the final scope ledger.
        for row in target_rows:
            if row['parent_row_id']==parent_id and row['row_id'] in objects:
                objects[row['row_id']]['members']=[deepcopy(row)]
    counts={SOURCE_TYPE:dict(total=len(decisions),**{s:sum(d['status']==s for d in decisions)
        for s in ('included','excluded','unknown')})}
    return dict(objects=objects,all_rows=all_rows,target_rows=target_rows,raw_projection_coverage=coverage,
        decisions=decisions,counts=counts,complete=not gaps,coverage_gaps=gaps,identity=identity,
        available_data_types=[SOURCE_TYPE],expected_pages=expected_pages,expected_units=selected_units,
        rows_before_merge=len(objects),objects_after_merge=len(objects))


def validate_parent(child, parent):
    """Validate native PDF ownership without relaxing the separate HIS branch."""
    def require(ok,code):
        if not ok:raise ValueError('raw_source_pdf_'+code)
    raw=child['raw_identity'];identity=parent.get('pdf_identity')
    require(isinstance(identity,dict) and identity.get('schema_version')=='pdf-parent-source-identity/v1',
        'parent_identity_invalid')
    require(parent['row_id']=='rsp_'+digest(identity)[:32] and child['parent_row_id']==parent['row_id'],
        'parent_identity_changed')
    require(child['row_id']=='rsr_'+digest([raw,child.get('projection_state')])[:32], 'child_identity_changed')
    require(raw.get('split_version')==SPLIT and child.get('projection_state') in ('candidate_entry','unresolved_block'),
        'child_identity_invalid')
    require(raw.get('parent_identity_sha256')==digest(identity) and raw.get('record_document_id')==identity['record_document_id']
        and child['detail_id']==parent['detail_id']=='pdf:'+identity['record_document_id']
        and child['data_type']==parent['data_type']==SOURCE_TYPE and child['source_order']==parent['source_order'],
        'parent_ownership_changed')
    require(all(raw.get(k)==identity.get(k) for k in ('version_id','file_sha256','parse_run_id','structure_id',
        'structure_sha256','declaration_sha256','directory_sha256','material_sha256')), 'material_identity_changed')
    require(parent['sources']==identity['sources'] and child['sources']==raw['sources'], 'sources_changed')
    require(digest(parent['raw_fields']['entry_text'])==identity['text_sha256'], 'parent_text_changed')
    require(digest(child['raw_fields']['entry_text'])==raw['text_sha256'], 'text_changed')
    for source in child['sources']:
        lo,hi=source.get('char_start'),source.get('char_end')
        require(type(lo) is int and type(hi) is int and 0<=lo<hi,'range_invalid')
        require(any(all(source.get(k)==p.get(k) for k in ('unit_id','page_no','representation','source_hash','record_document_id'))
            and p['char_start']<=lo<hi<=p['char_end'] for p in parent['sources']), 'fragment_outside_parent')
    require(bool(child['sources']) or not child['verified'] and child['projection_state']=='unresolved_block','source_missing')
