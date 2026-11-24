"""One execution's verified snapshot and indexed original reads.

The cached bytes are private to this capability. Live ACL/version checks stay
with the existing context owner; metadata, row revisions and local file stats
fence every read. A later execution must validate the complete snapshot again.
"""
import json
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from types import SimpleNamespace

from app.core.database import fetch_all, fetch_one
from app.services.patient_record_runtime_source import SnapshotSession

_SESSION = ContextVar('bound_snapshot_read_session', default=None)
_BINDING_STAMP_KEYS = ('run_id', 'encounter_id', 'version_id', 'row_revision')


def _immutable_error(*args, **kwargs):
    raise TypeError('bound_snapshot_context_immutable')


class _FrozenDict(dict):
    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _immutable_error

    def __deepcopy__(self, memo):
        return self


class _FrozenList(list):
    __setitem__ = __delitem__ = append = extend = insert = pop = remove = clear = reverse = sort = __iadd__ = __imul__ = _immutable_error

    def __deepcopy__(self, memo):
        return self


def _immutable(value):
    if isinstance(value, (_FrozenDict, _FrozenList)):
        return value
    if isinstance(value, dict):
        return _FrozenDict({key:_immutable(child) for key,child in value.items()})
    if isinstance(value, list):
        return _FrozenList(_immutable(child) for child in value)
    return value


def frozen_context(context):
    """Only this execution's fully compared, private immutable context is shared."""
    session = active()
    return session.private_context(context) if session is not None else deepcopy(context)


def active():
    from app.services.patient_record_runtime_source import _FULL_VALIDATION
    if _FULL_VALIDATION.get():
        return None
    session = _SESSION.get()
    if session is not None and session.closed:
        raise ValueError('PATIENT_RECORD_READ_SESSION_CLOSED')
    return session


@contextmanager
def reading_session(context, *, reuse=False):
    current = active() if reuse and context is not None else None
    if current is not None and context is current.context:
        yield current
        return
    session = BoundSnapshotSession(context) if context and context.get('source_kind') == 'mda_medcase' else None
    token = _SESSION.set(session)
    try:
        yield session
    finally:
        if session is not None:
            session.closed = True
        _SESSION.reset(token)


@contextmanager
def launch_reading_session(conn, run_id):
    """Seed a packet run from the persisted binding before the live start gate."""
    row = fetch_one(conn, """SELECT b.*, b.xmin::text AS row_revision FROM encounter_run_bindings b
        JOIN encounter_versions v ON v.version_id=b.version_id
        WHERE b.run_id=%s AND v.source_kind='mda_medcase'""", (run_id,))
    if row is None:
        yield None
        return
    with reading_session(json.loads(row['context_json'])) as session:
        if session is not None:
            # A single row read pins the JSON and its revision together. The live
            # start gate still checks the revision, user and every source fence.
            session.binding_row = dict(row, validated_context=session.context)
            session.binding_stamp = {key: row[key] for key in _BINDING_STAMP_KEYS}
        yield session


class BoundSnapshotSession(SnapshotSession):
    def __init__(self, context):
        super().__init__(dict(patient_record_context=context, hash=None))
        self.context = _immutable(self.context)
        self.units = self.owners = self.details = None
        self.unit_revisions = {}
        self.binding_row = self.binding_stamp = None
        self.qa_rows = {}
        self.qa_invalid = False
        self.on_proof_reuse_failure = None

    def owns_context(self, context):
        return context is self.context or any(context is row['context'] for row in self.qa_rows.values())

    def private_context(self, context):
        if self.closed or self.qa_invalid:
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        if self.owns_context(context):
            return context
        if context.get('qa_run_id') or any(context.get(k) != v for k,v in self.context.items()):
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        return self.context

    def qa_context(self, conn, run_id, qa_run_id=None):
        """The row must still exist after commit/rollback; memory grants nothing."""
        if self.closed or self.qa_invalid or run_id != self.context['general_run_id']:
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        cached = self.qa_rows.get(conn)
        if cached is None or qa_run_id is not None and cached['context']['qa_run_id'] != qa_run_id:
            return None
        stamp = fetch_one(conn, '''SELECT qa_run_id,general_run_id,xmin::text AS row_revision
            FROM patient_record_qa_runs WHERE qa_run_id=%s AND general_run_id=%s''',
            (cached['context']['qa_run_id'], run_id))
        if stamp != cached['stamp']:
            self.qa_invalid = True
            raise ValueError('PATIENT_RECORD_QA_CONTEXT_CHANGED')
        return cached['context']

    def remember_qa(self, conn, context):
        import json
        row = fetch_one(conn, '''SELECT qa_run_id,general_run_id,context_json,xmin::text AS row_revision
            FROM patient_record_qa_runs WHERE qa_run_id=%s AND general_run_id=%s''',
            (context['qa_run_id'], context['general_run_id']))
        if not row or json.loads(row['context_json']) != context:
            self.qa_invalid = True
            raise ValueError('PATIENT_RECORD_QA_CONTEXT_CHANGED')
        private = _immutable(context)
        self.qa_rows[conn] = dict(context=private, stamp={key:row[key]
            for key in ('qa_run_id','general_run_id','row_revision')})
        return private

    def binding(self, conn, run_id):
        if run_id != self.context['general_run_id']:
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        query = 'SELECT run_id,encounter_id,version_id,xmin::text AS row_revision FROM encounter_run_bindings WHERE run_id=%s'
        stamp = fetch_one(conn, query, (run_id,))
        if self.binding_row is None:
            row = fetch_one(conn, 'SELECT * FROM encounter_run_bindings WHERE run_id=%s', (run_id,))
            if not row or stamp != fetch_one(conn, query, (run_id,)):
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            current = json.loads(row['context_json'])
            if any(current.get(k) != v for k,v in self.context.items() if k != 'qa_run_id'):
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            self.binding_row = dict(row, validated_context=self.context)
            self.binding_stamp = stamp
        elif stamp != self.binding_stamp:
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        return self.binding_row

    def _stamp(self, conn, version):
        # Keep the #1325 version/parse/file fencing, but compare row revisions
        # instead of transferring the entire structure result on every read.
        # Any UPDATE changes xmin, including updates to large JSON columns.
        from app.services.patient_record_processing import bound_run
        from app.core.storage import require_local_path
        import json
        from pathlib import Path
        run = bound_run(conn, version)
        asset = fetch_one(conn, 'SELECT stored_path,storage_backend,storage_key FROM files WHERE file_id=%s', (version['file_id'],))
        structure = fetch_one(conn, "SELECT structure_id,version_id,parse_run_id,input_hash,status,artifact_path,artifact_sha256,"
            "xmin::text AS row_revision FROM patient_record_structures WHERE structure_id=%s AND version_id=%s AND parse_run_id=%s",
            (self.context['structure_id'],version['version_id'],run['parse_run_id']))
        if not asset or not structure or structure['status'] != 'complete':
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        generation = None
        if self.context.get('generation_id'):
            generation = fetch_one(conn, "SELECT generation_id,version_id,parse_run_id,structure_id,input_hash,status,"
                "xmin::text AS row_revision FROM encounter_fact_generations WHERE generation_id=%s", (self.context['generation_id'],))
            if not generation or generation['status'] not in ('published','superseded') or any(
                    generation[k] != self.context[k] for k in ('generation_id','version_id','parse_run_id','structure_id')):
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            # Existing frozen-context semantics permit a pinned generation to
            # become superseded. Its lifecycle is checked by validate_frozen.
            generation = {k:v for k,v in generation.items() if k not in ('status','row_revision')}
        paths = json.loads(run['artifact_paths_json'])
        files = [require_local_path({**version, **asset}), Path(paths['normalized']['path']),
            Path(paths['manifest']['path']), Path(structure['artifact_path'])]
        stats = []
        for path in files:
            st = path.stat()
            stats.append((str(path),st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns))
        return dict(version={k:version.get(k) for k in ('version_id','encounter_id','revision','status','document_id',
            'file_id','file_sha256','parse_run_id','source_kind','source_metadata_json','uploaded_by')},
            run={k:run.get(k) for k in ('parse_run_id','parse_status','parse_strategy','parser_backend','artifact_paths_json',
                'source_document_id','source_file_id','source_file_sha256')},asset=asset,structure=structure,generation=generation,files=stats)

    def ensure(self, conn, version):
        with self.mutex:
            if self.closed or version['version_id'] != self.context['version_id']:
                raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
            if self.units is None:
                # The inherited initializer verifies original/normalized/manifest,
                # all stored units and the directory, bracketed by live stamps.
                self._initialize(conn, version)
                snap, directory = self.owned
                if directory != self.context['directory']:
                    raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
                units = {u['unit_id']:u for u in snap['units']}
                owners = {uid:d for d in directory['items'] for uid in d['unit_ids']}
                details = {d['id']:d for d in snap['payload'].data}
                if self.closed:
                    raise ValueError('PATIENT_RECORD_READ_SESSION_CLOSED')
                self.units, self.owners, self.details = units, owners, details

    def check_bound(self, conn, context, version):
        self.ensure(conn, version)
        if (self.qa_invalid or context.get('general_run_id') != self.context['general_run_id']
                or not self.owns_context(context) and any(context.get(k) != self.context.get(k) for k in self.context)
                or self._stamp(conn, version) != self.baseline):
            raise ValueError('PATIENT_RECORD_SCOPE_CHANGED')
        if self.on_proof_reuse_failure is not None:
            # The old proof read verified every unit, including units without receipts.
            revisions = {row['unit_id']: row['row_revision'] for row in fetch_all(conn,
                '''SELECT unit_id,xmin::text AS row_revision FROM document_content_units
                   WHERE parse_run_id=%s''', (self.context['parse_run_id'],))}
            if revisions != self.unit_revisions:
                raise ValueError('SNAPSHOT_UNIT_CORRUPT')

    def selection(self, conn, version, section, unit_id):
        self.ensure(conn, version)
        if unit_id:
            return [(None,unit_id)] if unit_id in self.units and (not section or self.owners[unit_id]['document_id'] == section['document_id']) else []
        return [(None,uid) for uid in section['unit_ids']]

    def unit_content(self, conn, version, unit_id):
        unit = self.unit(conn, version, unit_id)
        from app.services.patient_record_reading import snapshot_reading_view
        return snapshot_reading_view(version, {}, [unit], deepcopy(self.owners[unit_id]))

    def unit(self, conn, version, unit_id):
        self.ensure(conn, version)
        if unit_id not in self.units:
            raise LookupError('SNAPSHOT_UNIT_NOT_FOUND')
        self.check_unit(conn, unit_id)
        return deepcopy(self.units[unit_id])

    def check_unit(self, conn, unit_id):
        row = fetch_one(conn, 'SELECT xmin::text AS row_revision FROM document_content_units WHERE parse_run_id=%s AND unit_id=%s',
            (self.context['parse_run_id'], unit_id))
        if not row or row['row_revision'] != self.unit_revisions.get(unit_id):
            raise ValueError('SNAPSHOT_UNIT_CORRUPT')

    def check_units(self, conn, unit_ids):
        if not unit_ids:
            return
        revisions = {row['unit_id']:row['row_revision'] for row in fetch_all(conn,
            '''SELECT unit_id,xmin::text AS row_revision FROM document_content_units
               WHERE parse_run_id=%s AND unit_id=ANY(%s)''', (self.context['parse_run_id'], list(unit_ids)))}
        if any(uid not in revisions or revisions[uid] != self.unit_revisions.get(uid) for uid in unit_ids):
            raise ValueError('SNAPSHOT_UNIT_CORRUPT')

    def receipt_material(self, conn, version, unit_id, provenance):
        self.ensure(conn, version)
        ids = [loc.get('unit_id') for loc in provenance.get('locators') or []] or [unit_id]
        units = [self.units[uid] for uid in ids if uid in self.units]
        for unit in units:
            self.check_unit(conn, unit['unit_id'])
        details = {u['source']['locator']['detail_id'] for u in units}
        return dict(parse_run_id=self.context['parse_run_id'], units=deepcopy(units),
            payload=SimpleNamespace(data=[deepcopy(self.details[d]) for d in details if d in self.details])), None
