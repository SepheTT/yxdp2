"""Deterministic document/page projection of selected physical text, without facts."""
import re
from app.services.patient_record_inline_images import render_text, table_annotations
from app.services.patient_record_search import physical_text, table_rows
from app.services.patient_record_scan_hint import unit_recognition, unit_scan_origin

TARGET = 1000
MAX_CHARS = 1500
FURNITURE = {'page_header','page_footer','header','footer','page_number','watermark'}


def directory_identity(directory):
    result = {k:directory.get(k, [] if k != 'roles' else {}) for k in ('items','roles','failed_pages')}
    from app.services.patient_record_snapshots import canonical_directory_items
    result['items'] = [canonical_directory_items([item])[0] if item.get('source_kind') == 'mda_medcase' else item
                       for item in result['items']]
    return result


def fragments(content, directory, page):
    nodes = directory.get('items', [])
    roles = directory.get('roles', {})
    members = {uid:n for n in nodes for uid in n['unit_ids']}
    for uid, role in roles.items():
        if role.get('role') == 'represented_by' and role.get('unit_id') in members:
            members[uid] = members[role['unit_id']]
    units = sorted((u for u in content['units'] if (u.get('source') or {}).get('method') == content['selected_source']),
                   key=lambda u:(u['order_index'],u['unit_id']))
    local = {members[u['unit_id']]['document_id']:members[u['unit_id']] for u in units if u['unit_id'] in members}
    fallback = dict(document_id=f'unrecognized-page:{page}',document_type='未识别文书',start_page=page,end_page=page)
    assignments = []
    for i,u in enumerate(units):
        parent = members.get(u['unit_id'])
        role = roles.get(u['unit_id'],{}).get('role')
        if parent is None and role in FURNITURE and local:
            nearest = min((j for j,v in enumerate(units) if v['unit_id'] in members),key=lambda j:abs(i-j))
            parent = members[units[nearest]['unit_id']]
        if page in directory.get('failed_pages',[]):parent=None
        assignments.append(parent or fallback)
    groups=[]
    for u,parent in zip(units,assignments):
        rep='table_text' if u['unit_type']=='table' else 'full_text'
        physical={**u,'table_ref':{'raw_structure':(u.get('table_ref') or {}).get('raw_structure',{})}}
        text=physical_text(physical,rep)
        u={**u, '_physical_text_length':len(text or '')}
        if rep=='table_text':
            u['content']={**(u.get('content') or {}), 'inline_images':table_annotations(u,units)}
        if not text or not text.strip():continue
        if not groups or groups[-1][0]['document_id']!=parent['document_id']:groups.append((parent,[]))
        groups[-1][1].append((u,rep,text))
    output=[]
    for parent,group in groups:
        pieces=[]
        for u,rep,text in group:
            # Preserve physical row boundaries even when a cell contains newlines.
            rows=None
            if rep=='table_text':
                raw=(u.get('table_ref') or {}).get('raw_structure') or {}
                if raw.get('rows') and not raw.get('html'):
                    rows=[' '.join(str(v) if v is not None else '' for v in row) for row in raw['rows']]
                elif raw.get('html'):
                    parsed=table_rows({'table_ref':{'raw_structure':raw}})
                    if parsed:rows=[' '.join(cell['text'] for cell in row) for row in parsed]
            lines=(rows if rows is not None and '\n'.join(rows)==text else text.splitlines())
            header_lines=[]
            if rep=='table_text':
                for line in lines[:4]:
                    if header_lines and (re.search(r'\d',line) or len(line)>200):break
                    header_lines.append(line)
            header='\n'.join(header_lines)
            starts=[0]
            if len(text)>TARGET:
                offset=0;begin=0
                for line in ([row+('\n' if i<len(rows)-1 else '') for i,row in enumerate(rows)]
                             if rows is not None and '\n'.join(rows)==text else text.splitlines(keepends=True)):
                    if offset>begin and offset+len(line)-begin>TARGET:
                        starts.append(offset);begin=offset
                    offset+=len(line)
                if rep!='table_text' and len(starts)==1:
                    starts=list(range(0,len(text),TARGET))
            for start,end in zip(starts,starts[1:]+[len(text)]):
                pieces.append((u,rep,text[start:end],start,end,header))
        batches=[];batch=[];size=0
        for piece in pieces:
            length=len(piece[2])
            if batch and size+1+length>MAX_CHARS and not (size<600 and length>MAX_CHARS):
                batches.append(batch);batch=[];size=0
            batch.append(piece);size+=length+(1 if len(batch)>1 else 0)
            if size>=TARGET:
                batches.append(batch);batch=[];size=0
        if batch:
            if batches and sum(len(p[2])+1 for p in batches[-1]+batch)-1<=MAX_CHARS:batches[-1]+=batch
            else:batches.append(batch)
        for batch in batches:
            text='';spans=[];headers=[];restrictions=[];scans=[];recognitions=[];annotations=[]
            for u,rep,value,start,end,header in batch:
                if text:text+='\n'
                pos=len(text);text+=value
                for marker in (u.get('content') or {}).get('inline_images', []):
                    offset=marker['char_offset']
                    if start <= offset < end or offset == end == u['_physical_text_length']:
                        annotations.append({**marker, 'char_offset':pos+offset-start})
                spans.append(dict(unit_id=u['unit_id'],representation=rep,start=start,end=end,
                                  chunk_start=pos,chunk_end=len(text)))
                if header and header not in headers:headers.append(header)
                restrictions.extend(u.get('usage_restrictions') or [])
                scans.append(unit_scan_origin(u,content['page'],rep,physical=True))
                recognitions.append(unit_recognition(u,content['page'],rep,physical=True))
            name=parent.get('title') or {'医嘱单（长期）':'长期医嘱单','医嘱单（临时）':'临时医嘱单'}.get(parent['document_type'],parent['document_type'])
            count=parent['end_page']-parent['start_page']+1
            suffix=f'，本文书第 {page-parent["start_page"]+1}/{count} 页' if count>1 else ''
            title=f'{name}（第 {page} 页{suffix}）'
            display=render_text(text,annotations)
            output.append(dict(text=display,evidence_text=text,system_annotations=annotations,
                search_text='\n'.join([title,*headers,display]),
                doc_title=title,record_document_id=parent['document_id'],document_type=parent['document_type'],
                document_start_page=parent['start_page'],document_end_page=parent['end_page'],
                physical_spans=spans,table_headers=headers,structure_fallback=parent is fallback,
                fallback_reason='missing_or_failed_document_structure' if parent is fallback else None,
                oversized_row=len(text)>MAX_CHARS,source_unit_id=spans[0]['unit_id'],
                representation='table_text' if any(s['representation']=='table_text' for s in spans) else 'full_text',
                order_index=batch[0][0]['order_index'],recognition='ocr' if 'ocr' in recognitions else None,
                scan_origin=any(scans),usage_restrictions=list(dict.fromkeys(restrictions))))
    return output


def snapshot_fragments(units, directory):
    """Batch by frozen document order, retaining every literal unit interval."""
    lookup={u['unit_id']:u for u in units};output=[]
    for doc in directory['items']:
        pieces=[]
        for uid in doc['unit_ids']:
            u=lookup[uid];text=u['full_text']
            for a in range(0,len(text),TARGET):
                b=min(len(text),a+TARGET)
                pieces.append((u,a,b))
        batches=[];batch=[];size=0
        for piece in pieces:
            amount=piece[2]-piece[1]
            if batch and size+1+amount>MAX_CHARS: batches.append(batch);batch=[];size=0
            batch.append(piece);size+=amount+(1 if len(batch)>1 else 0)
        if batch:batches.append(batch)
        for batch in batches:
            text='';locators=[]
            for u,a,b in batch:
                if text:text+='\n'
                pos=len(text);text+=u['full_text'][a:b]
                locators.append(dict(**u['source']['locator'],unit_start=a,unit_end=b,chunk_start=pos,chunk_end=len(text)))
            title=doc.get('title') or doc['document_type']
            output.append(dict(text=text,evidence_text=text,system_annotations=[],search_text=title+'\n'+text,
                doc_title=title,record_document_id=doc['document_id'],document_type=doc['document_type'],
                document_start_page=None,document_end_page=None,physical_spans=[],locators=locators,
                table_headers=[],structure_fallback=False,fallback_reason=None,oversized_row=False,
                source_unit_id=locators[0]['unit_id'],representation='full_text',order_index=batch[0][0]['order_index'],
                recognition=None,scan_origin=False,usage_restrictions=[],source_kind='mda_medcase'))
    return output
