"""Snapshot runtime provenance, verified against immutable originals; PDF stays unchanged."""
import json
from urllib.parse import quote
from fastapi import HTTPException

def metadata(version):
    raw=version['source_metadata_json']
    return json.loads(raw) if isinstance(raw,str) else raw


SOURCE_KEYS = ('source_kind', 'source_manifest', 'source_metadata', 'manifest_ref', 'expected_detail_count')


def snapshot_material(conn, version):
    from app.services.patient_record_snapshots import load_snapshot, snapshot_directory
    snap = load_snapshot(conn, version)
    directory = snapshot_directory(conn, version, snap)
    if not snap['units'] or directory['document_structure']['status'] != 'complete':
        raise ValueError('PATIENT_RECORD_NOT_READABLE')
    owners = {uid:d for d in directory['items'] for uid in d['unit_ids']}
    for unit in snap['units']:
        unit['source']['locator']['record_document_id'] = owners[unit['unit_id']]['document_id']
    return snap, directory


def source_context(conn, version):
    if version.get('source_kind') != 'mda_medcase': return {}
    snap, _ = snapshot_material(conn, version)
    from app.services.patient_record_processing import bound_run
    run = bound_run(conn, version)
    paths = json.loads(run['artifact_paths_json'])
    meta = metadata(version)
    return dict(source_kind='mda_medcase', source_manifest=paths['manifest']['sha256'],
        manifest_ref=snap['units'][0]['source']['locator']['manifest_sha256'],expected_detail_count=len(snap['payload'].data),
        source_metadata=dict(read_at=meta['source'].get('source_read_completed_at'),imported_at=meta.get('imported_at'),
            processing_mode=meta.get('processing_mode'),business_as_of=meta['source'].get('business_as_of'),
            as_of_basis=meta['source'].get('as_of_basis'),completeness=meta['source'].get('completeness'),
            notice='静态院内快照；读取时间不代表业务截至时间，医院资料完整性未建立。'),
        page_manifest=paths['manifest']['sha256'])


def require_readable(conn, version, run):
    if version.get('source_kind') == 'mda_medcase':
        try: snapshot_material(conn, version)
        except (ValueError,OSError,KeyError,TypeError) as exc:
            raise HTTPException(409,'PATIENT_RECORD_NOT_READABLE') from exc
    else:
        from app.services import patient_record_processing as processing
        if not any(p['status'] in processing.SUCCESS and p.get('artifact_path')
                   for p in processing.page_rows(conn,run['parse_run_id'])):
            raise HTTPException(409,'PATIENT_RECORD_NOT_READABLE')


def replay_url(locator):
    return '/api/v1/patient-records/versions/' + quote(locator['version_id'], safe='') + '/snapshot/details/' + quote(locator['detail_id'], safe='')


def receipt_provenance(conn, context, unit_id, start, end, excerpt, representation, provenance, *, citable):
    from app.services import patient_record_access as access
    from app.services.patient_record_run_context import load_user
    version = access.version(conn, context['version_id'], load_user(conn, context['user_id']))
    snap, directory = snapshot_material(conn, version)
    if snap['parse_run_id'] != context['parse_run_id']:
        raise ValueError('PATIENT_RECORD_SOURCE_SCOPE_INVALID')
    units = {u['unit_id']:u for u in snap['units']}
    if representation == 'sourceqa_fragment':
        locators = provenance.get('locators')
        if not isinstance(locators,list) or not locators: raise ValueError('SNAPSHOT_LOCATORS_REQUIRED')
        previous = 0
        for loc in locators:
            u = units.get(loc.get('unit_id'))
            base = u['source']['locator'] if u else {}
            if any(loc.get(k) != v for k,v in base.items()): raise ValueError('SNAPSHOT_LOCATOR_INVALID')
            a,b = loc.get('chunk_start'),loc.get('chunk_end')
            if type(a) is not int or type(b) is not int or not previous <= a < b:
                raise ValueError('SNAPSHOT_FRAGMENT_RANGE_INVALID')
            previous=b
        # Full fragment ranges are mapped into the literal unit intervals.
        assembled=''
        for loc in locators:
            if assembled: assembled+='\n'
            u=units[loc['unit_id']]
            a,b=loc.get('unit_start',0),loc.get('unit_end',len(u['full_text']))
            if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(u['full_text']):
                raise ValueError('SNAPSHOT_FRAGMENT_RANGE_INVALID')
            if loc['chunk_start'] != len(assembled): raise ValueError('SNAPSHOT_FRAGMENT_RANGE_INVALID')
            assembled += u['full_text'][a:b]
            if loc['chunk_end'] != len(assembled): raise ValueError('SNAPSHOT_FRAGMENT_RANGE_INVALID')
        if not 0 <= start < end <= len(assembled) or assembled[start:end] != excerpt:
            raise ValueError('SNAPSHOT_EXCERPT_INVALID')
        urls=list(dict.fromkeys(replay_url(l) for l in locators))
        result=dict(locators=locators,original_source_url=urls[0],original_source_urls=urls,locator=None)
    else:
        u=units.get(unit_id)
        if not u: raise ValueError('SNAPSHOT_UNIT_NOT_FOUND')
        loc=u['source']['locator']
        if citable and (representation != 'full_text' or not 0 <= start < end <= len(u['full_text']) or u['full_text'][start:end] != excerpt):
            raise ValueError('SNAPSHOT_EXCERPT_INVALID')
        result=dict(locator=loc,locators=[],original_source_url=replay_url(loc),original_source_urls=[replay_url(loc)])
    for k in ('locator','locators','original_source_url','original_source_urls'):
        if k in provenance and provenance[k] != result[k]: raise ValueError('SNAPSHOT_LOCATOR_INVALID')
    loc=result['locator'] or result['locators'][0]
    if provenance.get('record_document_id') not in (None,loc['record_document_id']):
        raise ValueError('SNAPSHOT_LOCATOR_INVALID')
    details={d['id']:d for d in snap['payload'].data} if snap.get('payload') else {}
    dates=list(dict.fromkeys(details[l['detail_id']]['visit_date'] for l in (result['locators'] or [loc]) if l['detail_id'] in details and details[l['detail_id']]['visit_date']))
    return dict(**result,source_kind='mda_medcase',original_page_url=None,record_document_id=loc['record_document_id'],source_date=dates[0] if len(dates)==1 else None)


def resolved_locations(record, start, end):
    """All intersected original intervals, excluding inserted separators."""
    if record.get('source_kind') != 'mda_medcase': return {}
    spans=record.get('locators') or []
    if not spans:
        loc=record['locator']
        spans=[dict(**loc,unit_start=0,unit_end=loc['detail_end']-loc['detail_start'],chunk_start=0,
                    chunk_end=loc['detail_end']-loc['detail_start'])]
    locations=[]
    for loc in spans:
        a,b=max(start,loc['chunk_start']),min(end,loc['chunk_end'])
        if a < b:
            offset=loc['detail_start']+loc['unit_start']
            locations.append(dict(locator={k:v for k,v in loc.items() if k not in ('unit_start','unit_end','chunk_start','chunk_end')},
                start=offset+a-loc['chunk_start'],end=offset+b-loc['chunk_start'],original_source_url=replay_url(loc)))
    return dict(original_locations=locations)


def location_text(source):
    if source.get('source_kind') == 'mda_medcase' or (source.get('locator') or {}).get('kind') == 'snapshot_detail':
        loc=source.get('locator') or next(iter(source.get('locators') or []),{})
        date=source.get('source_date') or loc.get('source_date')
        return '院内明细' + (' · '+str(date) if date else '')
    return '第 ' + str(source.get('page_no','?')) + ' 页'
