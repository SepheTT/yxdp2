"""Snapshot runtime provenance, verified against immutable originals; PDF stays unchanged."""
import json
import time
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import RLock
from urllib.parse import quote

from fastapi import HTTPException

from app.core.database import fetch_one

# A capability owned by one execute_run, never keyed globally by a patient/version.
_QA_SESSION = ContextVar('record_qa_validation_session', default=None)
_FULL_VALIDATION = ContextVar('record_qa_full_validation', default=False)


@contextmanager
def full_validation():
    token = _FULL_VALIDATION.set(True)
    try:
        yield
    finally:
        _FULL_VALIDATION.reset(token)


@contextmanager
def qa_validation_session(frozen):
    session = SnapshotSession(frozen) if frozen['patient_record_context'].get('source_kind') == 'mda_medcase' else None
    token = _QA_SESSION.set(session)
    try:
        yield session
    finally:
        # to_thread may outlive a cancelled await. Its copied context must not
        # keep an authorized capability alive after the owner has exited.
        if session is not None:
            session.closed = True
        _QA_SESSION.reset(token)


def scoped_session():
    session = _QA_SESSION.get()
    if session is not None and session.closed:
        raise ValueError('PATIENT_RECORD_QA_SESSION_CLOSED')
    return session


def active_session():
    session = scoped_session()
    if _FULL_VALIDATION.get():
        return None
    if session is None:
        from app.services.patient_record_bound_snapshot import active
        session = active()
    return session


def record_metric(name, seconds=0, **values):
    session = _QA_SESSION.get()
    if session is None:
        from app.services.patient_record_bound_snapshot import active
        session = active()
    if session is not None:
        with session.mutex:
            metric = session.metrics.setdefault(name, dict(count=0, seconds=0))
            metric['count'] += 1
            metric['seconds'] += seconds
            if name == 'preparation':
                metric.setdefault('attempts', []).append(dict(seconds=seconds, **values))
                for key in ('responses','prepared_chars','original_pages','original_chars'):
                    metric[key] = metric.get(key, 0) + values.pop(key, 0)
            metric.update(values)


class SnapshotSession:
    def __init__(self, frozen):
        self.context = deepcopy(frozen['patient_record_context'])
        self.frozen_hash = frozen['hash']
        self.closed = False
        self.mutex = RLock()
        self.metrics = {}
        self.baseline = self.canonical = self.owned = self.source = None
        self.index_identity = None

    def _stamp(self, conn, version):
        from app.services.patient_record_processing import bound_run
        from app.core.storage import require_local_path
        run = bound_run(conn, version)
        asset = fetch_one(conn, 'SELECT stored_path,storage_backend,storage_key FROM files WHERE file_id=%s', (version['file_id'],))
        if not asset:
            raise ValueError('SNAPSHOT_ORIGINAL_CORRUPT')
        paths = json.loads(run['artifact_paths_json'] or '{}')
        structure = fetch_one(conn, "SELECT structure_id,version_id,parse_run_id,input_hash,status,"
            "artifact_path,artifact_sha256,result_json,state_json FROM patient_record_structures "
            "WHERE structure_id=%s AND version_id=%s AND parse_run_id=%s",
            (self.context.get('structure_id'), version['version_id'], run['parse_run_id']))
        if not structure or structure['status'] != 'complete':
            raise ValueError('PATIENT_RECORD_INDEX_STRUCTURE_CHANGED')
        generation = None
        if self.context.get('generation_id'):
            generation = fetch_one(conn, "SELECT generation_id,version_id,parse_run_id,structure_id,input_hash,status,"
                "coverage_json, snapshot_json::jsonb->'terminology_context' AS terminology_context "
                "FROM encounter_fact_generations WHERE generation_id=%s", (self.context['generation_id'],))
            if not generation or any(generation[k] != self.context[k] for k in ('generation_id','version_id','parse_run_id','structure_id')):
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            coverage = generation['coverage_json']
            coverage = json.loads(coverage) if isinstance(coverage, str) else coverage or {}
            if not (generation['status'] == 'published' or generation['status'] == 'superseded'
                    and generation['terminology_context'] is not None and 'units' in coverage):
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            # A legitimately superseded *pinned* generation is still usable.
            generation = {k:v for k,v in generation.items() if k not in ('status','coverage_json')}
        files = [require_local_path({**version, **asset}), Path(paths['normalized']['path']),
                 Path(paths['manifest']['path']), Path(structure['artifact_path'])]
        stats = []
        for path in files:
            st = path.stat()
            stats.append((str(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
        return dict(version={k:version.get(k) for k in ('version_id','encounter_id','revision','status','document_id',
            'file_id','file_sha256','parse_run_id','source_kind','source_metadata_json','uploaded_by')},
            run={k:run.get(k) for k in ('parse_run_id','parse_status','parse_strategy','parser_backend','artifact_paths_json',
                'source_document_id','source_file_id','source_file_sha256')}, asset=dict(asset),
            structure=dict(structure), generation=generation, files=stats)

    def _initialize(self, conn, version):
        """Initialize private material while holding the session mutex."""
        if self.closed:
            raise ValueError('PATIENT_RECORD_QA_SESSION_CLOSED')
        if version['version_id'] != self.context['version_id']:
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        if self.canonical is not None:
            return
        started = time.monotonic()
        try:
            before = self._stamp(conn, version)
            snap, directory = _load_material(conn, version)
            after = self._stamp(conn, version)
            if before != after:
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            owned = deepcopy(snap)
            _bind_owners(owned, directory)
            if self.closed:
                raise ValueError('PATIENT_RECORD_QA_SESSION_CLOSED')
            # Publish the capability only after all validation succeeded.
            self.baseline, self.canonical, self.owned = after, (snap, directory), (owned, directory)
        finally:
            record_metric('initial_full_validation', time.monotonic()-started)

    def material(self, conn, version, *, canonical=False):
        with self.mutex:
            self._initialize(conn, version)
            result = deepcopy(self.canonical if canonical else self.owned)
            if self.closed:
                raise ValueError('PATIENT_RECORD_QA_SESSION_CLOSED')
            return result

    def check(self, conn, frozen, current, version):
        started = time.monotonic()
        try:
            if self.closed or frozen['hash'] != self.frozen_hash or frozen['patient_record_context'] != self.context:
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            keys = ('generation_id','structure_id','terminology_ref','file_id','manifest_ref','expected_detail_count','directory')
            if any(current.get(k) != self.context.get(k) for k in keys):
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            if self.baseline is None or self._stamp(conn, version) != self.baseline:
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        finally:
            record_metric('light_check', time.monotonic()-started)

    def check_index(self, row):
        identity = {k:row.get(k) for k in ('projection_id','collection_name','chunk_count')}
        if self.index_identity is None:
            self.index_identity = identity
        elif identity != self.index_identity:
            raise ValueError('PATIENT_RECORD_INDEX_MISSING_OR_STALE')


def canonical_snapshot(conn, version):
    """Medication's exact comparisons need units before directory ownership is added."""
    session = active_session()
    return session.material(conn, version, canonical=True) if session is not None else None


def metadata(version):
    raw=version['source_metadata_json']
    return json.loads(raw) if isinstance(raw,str) else raw


SOURCE_KEYS = ('source_kind', 'source_manifest', 'source_metadata', 'manifest_ref', 'expected_detail_count')


def _load_material(conn, version):
    from app.services.patient_record_snapshots import load_snapshot, snapshot_directory
    started = time.monotonic()
    try:
        snap = load_snapshot(conn, version)
        directory = snapshot_directory(conn, version, snap)
    finally:
        record_metric('full_material_validation', time.monotonic()-started)
    if not snap['units'] or directory['document_structure']['status'] != 'complete':
        raise ValueError('PATIENT_RECORD_NOT_READABLE')
    return snap, directory


def _bind_owners(snap, directory):
    owners = {uid:d for d in directory['items'] for uid in d['unit_ids']}
    for unit in snap['units']:
        unit['source']['locator']['record_document_id'] = owners[unit['unit_id']]['document_id']


def snapshot_material(conn, version):
    session = active_session()
    if session is not None:
        return session.material(conn, version)
    snap, directory = _load_material(conn, version)
    _bind_owners(snap, directory)
    return snap, directory


def snapshot_directory_proof(conn, version):
    session = active_session()
    if session is not None and session.canonical is not None:
        return deepcopy(session.canonical[1])
    return snapshot_material(conn, version)[1]


def _source_projection(snapshot):
    return dict(manifest_ref=snapshot['units'][0]['source']['locator']['manifest_sha256'],
        expected_detail_count=len(snapshot['payload'].data))


def source_context(conn, version, *, _readable_projection=None):
    if version.get('source_kind') != 'mda_medcase': return {}
    session = active_session()
    if session is not None and session.source is not None:
        if version['version_id'] != session.context['version_id']:
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        return deepcopy(session.source)
    if _readable_projection is None:
        snap, _ = snapshot_material(conn, version)
        _readable_projection = _source_projection(snap)
    from app.services.patient_record_processing import bound_run
    run = bound_run(conn, version)
    paths = json.loads(run['artifact_paths_json'])
    meta = metadata(version)
    result = dict(source_kind='mda_medcase', source_manifest=paths['manifest']['sha256'],
        manifest_ref=_readable_projection['manifest_ref'],expected_detail_count=_readable_projection['expected_detail_count'],
        source_metadata=dict(read_at=meta['source'].get('source_read_completed_at'),imported_at=meta.get('imported_at'),
            processing_mode=meta.get('processing_mode'),business_as_of=meta['source'].get('business_as_of'),
            as_of_basis=meta['source'].get('as_of_basis'),completeness=meta['source'].get('completeness'),
            notice='静态院内快照；读取时间不代表业务截至时间，医院资料完整性未建立。'),
        page_manifest=paths['manifest']['sha256'])
    if session is not None:
        session.source = deepcopy(result)
    return result


def require_readable(conn, version, run, *, source_projection=False):
    readable_projection = None
    if version.get('source_kind') == 'mda_medcase':
        try:
            from app.services.patient_record_bound_snapshot import active
            session = active()
            if session is not None:
                session.ensure(conn, version)
                if source_projection:
                    readable_projection = _source_projection(session.canonical[0])
            else:
                snap, _ = snapshot_material(conn, version)
                if source_projection:
                    readable_projection = _source_projection(snap)
        except (ValueError,OSError,KeyError,TypeError) as exc:
            raise HTTPException(409,'PATIENT_RECORD_NOT_READABLE') from exc
    else:
        from app.services import patient_record_processing as processing
        if not any(p['status'] in processing.SUCCESS and p.get('artifact_path')
                   for p in processing.page_rows(conn,run['parse_run_id'])):
            raise HTTPException(409,'PATIENT_RECORD_NOT_READABLE')
    return readable_projection


def replay_url(locator):
    return '/api/v1/patient-records/versions/' + quote(locator['version_id'], safe='') + '/snapshot/details/' + quote(locator['detail_id'], safe='')


def receipt_provenance(conn, context, unit_id, start, end, excerpt, representation, provenance, *, citable):
    from app.services import patient_record_access as access
    from app.services.patient_record_run_context import load_user
    version = access.version(conn, context['version_id'], load_user(conn, context['user_id']))
    from app.services.patient_record_bound_snapshot import active
    session = active()
    snap, directory = (session.receipt_material(conn,version,unit_id,provenance)
        if session is not None else snapshot_material(conn, version))
    if snap['parse_run_id'] != context['parse_run_id']:
        raise ValueError('PATIENT_RECORD_SOURCE_SCOPE_INVALID')
    units = {u['unit_id']:u for u in snap['units']}
    details = {d['id']:d for d in snap['payload'].data} if snap.get('payload') else {}
    return snapshot_receipt_provenance(unit_id, start, end, excerpt, representation,
        provenance, units, details, citable=citable)


def snapshot_receipt_provenance(unit_id, start, end, excerpt, representation, provenance, units, details, *, citable):
    # The caller first checks the run binding and the involved unit revisions.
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
