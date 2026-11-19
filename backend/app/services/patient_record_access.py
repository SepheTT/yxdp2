"""Shared patient-record authorization and hash-checked page reads.

The HTTP API retains its presentation/pagination; tools reuse these primitives.
"""
from __future__ import annotations
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from fastapi import HTTPException
from app.core.database import fetch_one, fetch_all
from app.core.private_file_sources import patient_source_pair
from app.schemas.auth import CurrentUser
from app.services import patient_record_versions as versioning
from app.services.object_access_policy import build_object_read_where


def require_reader(user):
    if user.access_profile == 'chat_first' or user.role not in {'viewer','member','admin'}:
        raise HTTPException(403, 'patient records are unavailable for this user')


def read_where(*, user_id, role, table_alias):
    """One live uploader-department rule for records, lists and attached runs."""
    return build_object_read_where(user_id=user_id, role=role, department=None,
        table_alias=table_alias, owner_column='uploaded_by', department_from_owner=True)


def can_manage(row, user):
    return user.role in {'member', 'admin'} and (user.is_admin or row['uploaded_by'] == user.user_id)


def _readable(conn, row, user, *, table, id_column):
    if not row:
        return False
    if user.is_admin or row['uploaded_by'] == user.user_id:
        return True
    clause, params = read_where(user_id=user.user_id, role=user.role, table_alias='record')
    allowed = fetch_one(conn, f'SELECT EXISTS (SELECT 1 FROM {table} record '
        f'WHERE record.{id_column}=%s AND {clause}) AS allowed', (row[id_column], *params))
    return bool(allowed and allowed.get('allowed'))


def version(conn, version_id: str, user: CurrentUser, *, lock: bool = False, shared_lock: bool = False) -> dict:
    require_reader(user)
    # Readers freeze all version fields too: KEY SHARE would allow status,
    # revision, parse and facts-pointer updates. Writers keep FOR UPDATE.
    lock_clause = (" FOR SHARE OF v" if shared_lock else " FOR UPDATE OF v") if lock else ""
    row = fetch_one(conn, f"""
        SELECT v.*, f.original_name, f.file_size_bytes, f.storage_backend,
               f.storage_key, f.stored_path, f.source_channel, d.owner_kind
        FROM encounter_versions v
        JOIN documents d ON d.document_id = v.document_id
        JOIN files f ON f.file_id = v.file_id
        WHERE v.version_id = %s AND d.owner_kind = 'encounter'
          AND {patient_source_pair()}
    """ + lock_clause, (version_id,))
    if not _readable(conn, row, user, table='encounter_versions', id_column='version_id'):
        raise HTTPException(404, "PATIENT_RECORD_VERSION_NOT_FOUND")
    return row

def encounter(conn, encounter_id: str, user: CurrentUser, *, lock: bool = False) -> dict:
    require_reader(user)
    if lock:
        initial = encounter(conn, encounter_id, user)
        versioning.lock_owner(conn, initial['uploaded_by'])
    row = fetch_one(conn, "SELECT * FROM encounters WHERE encounter_id=%s" +
                    (" FOR UPDATE" if lock else ""), (encounter_id,))
    if not _readable(conn, row, user, table='encounters', id_column='encounter_id'):
        raise HTTPException(404, "PATIENT_RECORD_ENCOUNTER_NOT_FOUND")
    return row

def manage_version(conn, version_id, user, *, lock=False):
    row = version(conn, version_id, user, lock=lock)
    if not can_manage(row, user):
        raise HTTPException(404, 'PATIENT_RECORD_VERSION_NOT_FOUND')
    return row


def manage_encounter(conn, encounter_id, user, *, lock=False):
    row = encounter(conn, encounter_id, user)
    if not can_manage(row, user):
        raise HTTPException(404, 'PATIENT_RECORD_ENCOUNTER_NOT_FOUND')
    return encounter(conn, encounter_id, user, lock=True) if lock else row


def parse_binding(conn, version_id, user, parse_run_id=None, *, manage=False):
    from app.services import patient_record_processing as processing
    selected = (manage_version if manage else version)(conn, version_id, user)
    try:
        return selected, processing.bound_run(conn, selected, parse_run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc

def page_view(row):
    return {**{key:row[key] for key in ('parse_run_id','page_no','status','recognition_method',
            'quality_grade','failure_reason','attempts','updated_at')},
            'quality_signals':json.loads(row['quality_signals_json']),
            'quality_reasons':json.loads(row['quality_reasons_json']),
            'geometry':json.loads(row['geometry_json']) if row['geometry_json'] else None}

def page_content(conn, version, run, page_no, view='reading', version_id=None):
    from app.services import patient_record_processing as processing
    version_id = version_id or version.get('version_id')
    row = fetch_one(conn,'SELECT * FROM document_parse_pages WHERE parse_run_id=%s AND page_no=%s',
                    (run['parse_run_id'],page_no))
    if not row:
        raise HTTPException(404,'PAGE_NOT_FOUND')
    transcript = None
    if row['status'] in processing.SUCCESS and not row['artifact_path']:
        raise HTTPException(409, 'PAGE_ARTIFACT_MISSING_OR_CORRUPT')
    if row['artifact_path']:
        try:
            path = Path(row['artifact_path'])
            if processing.file_hash(path)!=row['artifact_sha256']:
                raise ValueError('hash mismatch')
            transcript = json.loads(path.read_text())
            if row['raw_response_path'] and processing.file_hash(Path(row['raw_response_path']))!=row['raw_response_sha256']:
                raise ValueError('response hash mismatch')
        except (OSError,ValueError) as exc:
            raise HTTPException(409,'PAGE_ARTIFACT_MISSING_OR_CORRUPT') from exc
        # Server paths are not client-provided source references.
        transcript.pop('raw_response_artifacts',None)
        transcript.pop('previous_artifact',None)
    rows = fetch_all(conn,'SELECT * FROM document_content_units WHERE parse_run_id=%s AND page_no=%s ORDER BY order_index,unit_id',
                     (run['parse_run_id'],page_no))
    from app.services.patient_record_reading import page_reading_view
    units=[]
    for unit in rows:
        item = {k:v for k,v in unit.items() if not k.endswith('_json')}
        item.update({k[:-5]:json.loads(v) for k,v in unit.items() if k.endswith('_json')})
        item['source'].update(version_id=version_id,parse_run_id=run['parse_run_id'])
        units.append(item)
    if transcript is not None:
        # Backfill leaves historical artifacts immutable; presentation reads the new hint.
        inline=[s for s in json.loads(row['quality_signals_json']) if s.get('code')=='inline_handwriting']
        transcript['quality_signals']=[s for s in transcript.get('quality_signals', [])
                                       if s.get('code')!='inline_handwriting']+inline
    return {'version_id':version_id,'parse_run_id':run['parse_run_id'],
            'voided':version['status']=='voided', 'page':page_view(row),
            'transcript':transcript, **page_reading_view(transcript, units, view=view, include_inline_images=True)}


def scan_search(conn, version, run, rows, keywords, *, include_other_text=False,
                strict=False, reader=None, document_by_unit=None, physical=False,
                merge_windows=False, allowed_unit_ids=None):
    """Scan ALL pages once for a keyword batch. Old API uses strict errors."""
    if version.get('source_kind')=='mda_medcase':
        return scan_snapshot(conn,version,run,keywords,strict=strict)
    from app.services import patient_record_search as search
    from app.services.patient_record_scan_hint import unit_recognition, unit_scan_origin, page_handwriting_signal
    reader = reader or page_content
    items, unsearched = [], []
    for row in sorted(rows, key=lambda r: r['page_no']):
        if row['status'] in {'failed', 'pending', 'running', 'retry_pending'}:
            unsearched.append({'page_no':row['page_no'], 'error':row['status']})
            continue
        try:
            content = (reader(conn, version, run, row['page_no'], view='all') if physical
                       else reader(conn, version, run, row['page_no']))
        except HTTPException as exc:
            if strict:
                raise
            unsearched.append({'page_no':row['page_no'], 'error':str(exc.detail)})
            continue
        if physical:
            units = content['units']
            if not include_other_text:
                units = [u for u in units if u.get('source',{}).get('method') == content.get('selected_source')]
        else:
            units = content['units'] + (content.get('other_text', []) if include_other_text else [])
        if allowed_unit_ids is not None:
            units = [u for u in units if u['unit_id'] in allowed_unit_ids]
        for keyword in keywords:
            for unit in units:
                representation, _ = search.search_representation(unit, keyword, physical=physical)
                for match in search.find_matches([unit], keyword, physical=physical):
                    items.append({**match, 'keyword':keyword, 'representation':representation,
                                  'recognition':unit_recognition(unit, content['page'], representation, physical=physical),
                                  'scan_origin':unit_scan_origin(unit, content['page'], representation, physical=physical),
                                  'page_handwriting_signal':page_handwriting_signal(content['page']),
                                  'document':(document_by_unit or {}).get(match['unit_id']),
                                  'quality_grade':content['page']['quality_grade'],
                                  **({'_text':search.physical_text(unit,representation)} if merge_windows else {})})
    if not merge_windows:
        return {'items':items,'unsearched_pages':unsearched}
    hit_count=len(items)
    groups={}
    for match in items:
        key=(match['page_no'],match['unit_id'],match['representation'])
        groups.setdefault(key,[]).append(match)
    merged=[]
    for group in groups.values():
        group.sort(key=lambda item:item['match_start'])
        current=None
        for match in group:
            text=match['_text']
            window_start=max(0,match['match_start']-35)
            window_end=min(len(text),match['match_end']+35)
            if current and window_start<=current['_window_end']:
                current['match_end']=max(current['match_end'],match['match_end'])
                current['_window_end']=max(current['_window_end'],window_end)
                current['hit_count']+=1
                if match['keyword'] not in current['keywords']:
                    current['keywords'].append(match['keyword'])
            else:
                if current: merged.append(current)
                current={**match,'keywords':[match['keyword']],'hit_count':1,
                         '_window_start':window_start,'_window_end':window_end}
        if current: merged.append(current)
    merged.sort(key=lambda item:(item['page_no'],item['match_start'],item['unit_id']))
    for match in merged:
        text=match.pop('_text')
        start=match.pop('_window_start');end=match.pop('_window_end')
        match['snippet']={'before':text[start:match['match_start']],
                          'match':text[match['match_start']:match['match_end']],
                          'after':text[match['match_end']:end]}
    # Compare the displayed text, never inferred coordinates. Keep each physical
    # location so a merged search result can still be opened and cited precisely.
    def normalized(match):
        snippet=match['snippet']
        return ''.join(unicodedata.normalize('NFKC',
            snippet['before']+snippet['match']+snippet['after']).split())
    coalesced=[]
    for match in merged:
        match['matches']=[{k:v for k,v in match.items() if k!='matches'}]
        value=normalized(match)
        duplicate=next((item for item in coalesced
            if item['page_no']==match['page_no'] and value
            and any(origin['unit_id']!=match['unit_id'] and
                    (value in normalized(origin) or normalized(origin) in value)
                    for origin in item['matches'])),None)
        if duplicate is None:
            coalesced.append(match)
            continue
        replace_display=len(value)>len(normalized(duplicate))
        if replace_display:
            duplicate['matches']=match['matches']+duplicate['matches']
        else:
            duplicate['matches'].extend(match['matches'])
        duplicate['hit_count']+=match['hit_count']
        duplicate['keywords']=list(dict.fromkeys(duplicate['keywords']+match['keywords']))
        if replace_display:
            for key in ('unit_id','representation','match_start','match_end','snippet',
                        'document','quality_grade','can_highlight','keyword','recognition','scan_origin',
                        'page_handwriting_signal'):
                duplicate[key]=match[key]
    return {'items':coalesced,'match_count':hit_count,'unsearched_pages':unsearched}


def snapshot_unit_excerpt(conn, version, run, unit_id, *, start, end, sha256):
    """Fetch the exact, previously checked range of one frozen HIS unit."""
    if (start is None or end is None or not isinstance(sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not 0 <= start < end <= 2_147_483_647 or end - start > 12_000):
        raise HTTPException(422, 'PATIENT_RECORD_EXCERPT_RANGE_INVALID')
    if version.get('source_kind') != 'mda_medcase':
        raise HTTPException(422, 'PATIENT_RECORD_SOURCE_UNSUPPORTED')
    if run['parse_status'] != 'success':
        raise HTTPException(409, 'PATIENT_RECORD_EXCERPT_CHANGED')
    row = fetch_one(conn, """SELECT substr(full_text, %s, %s) AS text,
               source_json::jsonb->'locator' AS locator
        FROM document_content_units WHERE parse_run_id=%s AND unit_id=%s""",
        (start + 1, end - start, run['parse_run_id'], unit_id))
    if row is None:
        raise HTTPException(404, 'UNIT_NOT_FOUND')
    locator, text = row['locator'], row['text']
    try:
        manifest = json.loads(run.get('artifact_paths_json') or '{}')['manifest']['sha256']
    except (KeyError, TypeError, ValueError):
        raise HTTPException(409, 'PATIENT_RECORD_EXCERPT_CHANGED') from None
    if (not isinstance(locator, dict) or locator.get('kind') != 'snapshot_detail'
            or locator.get('version_id') != version['version_id']
            or locator.get('parse_run_id') != run['parse_run_id']
            or locator.get('snapshot_sha256') != version['file_sha256']
            or not manifest or locator.get('manifest_sha256') != manifest
            or text is None or len(text) != end - start or hashlib.sha256(text.encode()).hexdigest() != sha256):
        raise HTTPException(409, 'PATIENT_RECORD_EXCERPT_CHANGED')
    return dict(text=text, unit_id=unit_id, start=start, end=end)


def writing_excerpt_reader(conn, user_id):
    """Read sealed writing locators using the same authorization and range check as the original view."""
    from functools import lru_cache
    from app.services.patient_record_run_context import load_user

    @lru_cache(maxsize=1)
    def actor():
        return load_user(conn, user_id)

    @lru_cache(maxsize=4)
    def binding(version_id, parse_run_id):
        return parse_binding(conn, version_id, actor(), parse_run_id)

    @lru_cache(maxsize=256)
    def snapshot(version_id, parse_run_id, unit_id, start, end, sha256):
        try:
            version, run = binding(version_id, parse_run_id)
            return snapshot_unit_excerpt(conn, version, run, unit_id, start=start, end=end, sha256=sha256)['text']
        except HTTPException:
            return None

    def read(source):
        if source.get('checkpoint_locator_only'):
            return snapshot(*(source.get(key) for key in (
                'version_id', 'parse_run_id', 'unit_id', 'start', 'end', 'excerpt_sha256')))
        return source.get('excerpt') or source.get('quote')

    return read


def saved_writing_excerpt_reader(conn, user_id, report):
    from app.services.material_blocks.record_writing import writing_checkpoint_present

    writing = report.get('record_writing') if isinstance(report, dict) else None
    if isinstance(writing, dict) and writing_checkpoint_present(writing):
        return writing_excerpt_reader(conn, user_id)
    return None


def unit_content(conn, version, run, unit_id):
    if version.get('source_kind')=='mda_medcase':
        from app.services.patient_record_snapshots import unit_content as read
        try: return read(conn,version,unit_id)
        except LookupError as exc: raise HTTPException(404,'SNAPSHOT_UNIT_NOT_FOUND') from exc
        except (OSError,ValueError,KeyError,TypeError) as exc: raise HTTPException(409,'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT') from exc
    row=fetch_one(conn,'SELECT page_no FROM document_content_units WHERE parse_run_id=%s AND unit_id=%s',(run['parse_run_id'],unit_id))
    if not row: raise HTTPException(404,'UNIT_NOT_FOUND')
    content=page_content(conn,version,run,row['page_no'],view='all')
    content['units']=[u for u in content['units'] if u['unit_id']==unit_id]
    return content


def scan_snapshot(conn,version,run,keywords,*,strict=False):
    from app.services.patient_record_snapshots import load_snapshot,snapshot_directory,read_original
    from app.services.patient_record_search import find_snapshot_matches,completeness
    if run['parse_status']!='success':
        try: count=len(read_original(version).data)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            if strict: raise HTTPException(409,'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT') from exc
            count=None
        return {'items':[],'completeness':{'source_kind':'mda_medcase','status':'empty' if count==0 else 'not_ready',
            'directory_complete':False,'unsearched_details':count,'empty_source':count==0,'failed_pages':0,'processing_pages':0}}
    try:
        snap=load_snapshot(conn,version); directory=snapshot_directory(conn,version,snap,include_display=True)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        if strict: raise HTTPException(409,'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT') from exc
        return {'items':[],'completeness':{'source_kind':'mda_medcase','status':'partial','directory_complete':False,
            'unsearched_details':None,'empty_source':False,'failed_pages':0,'processing_pages':0}}
    documents={uid:n for n in directory['items'] for uid in n['unit_ids']}
    items=[]
    lookup={u['unit_id']:u for u in snap['units']}
    for keyword in keywords:
        for match in find_snapshot_matches(snap['units'],keyword):
            unit=lookup[match['unit_id']];node=documents.get(unit['unit_id'])
            locators=[{**loc,'record_document_id':documents[loc['unit_id']]['document_id'] if loc['unit_id'] in documents else None} for loc in match['locators']]
            items.append({**match,'source_kind':'mda_medcase','quality_grade':None,
                'locator':{**unit['source']['locator'],'record_document_id':node['document_id'] if node else None},
                'locators':locators,'document':node,'detail_title':(node.get('detail_labels',{}).get(unit['source']['locator']['detail_id'],{}).get('title') if node else None),
                'detail_date':(node.get('detail_labels',{}).get(unit['source']['locator']['detail_id'],{}).get('date') if node else None),
                'detail_ordinal':(node['detail_ids'].index(unit['source']['locator']['detail_id'])+1 if node else None),
                'can_highlight':True})
    return {'items':items,'completeness':completeness([],directory['document_structure'],manifest=snap['manifest'])}
