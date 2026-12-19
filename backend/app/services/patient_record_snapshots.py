"""Read colleague-owned rows; freeze private versions and fenced transcription jobs.

Deterministic transcription and directory; downstream full processing uses existing jobs.
"""
from __future__ import annotations
import asyncio
import base64
from copy import deepcopy
from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import uuid

from fastapi import HTTPException
from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, loads_json, utc_now_iso, get_conn
from app.core.private_file_sources import PATIENT_RECORD_SNAPSHOT
from app.core.storage import build_storage_key, get_storage, require_local_path
from app.services.upload_service import register_stored_file
from app.schemas.patient_record_snapshots import (
    MAPPING_VERSION, SEGMENT_VERSION, SnapshotPayload, SourceLocator, normalized_rows,
)
from app.services.patient_record_processing import file_hash, LEASE_SECONDS

STRATEGY = 'snapshot_transcription/v1'
MAX_ATTEMPTS = 3


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def json_rows(value):
    """Freeze SQL scalar types in their lossless textual representation."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {k:json_rows(v) for k,v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_rows(v) for v in value]
    return value


def normalize_payload(raw, started, completed):
    raw = json_rows(raw)
    info, data = normalized_rows(raw)
    return SnapshotPayload.model_validate({
        'source': {'inst_id':info['inst_id'], 'source_record_key':info['id'], 'mc_code':info['mc_code'],
                   'source_read_started_at':started, 'source_read_completed_at':completed},
        'info':info, 'data':data, 'raw':raw})


def visit_calendar_date(value):
    """Use a complete calendar day; never infer one from a partial timestamp."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'([0-9]{4})(?:([-./])([0-9]{1,2})\2([0-9]{1,2})|年([0-9]{1,2})月([0-9]{1,2})日)', value.strip())
    if not match:
        return None
    try:
        return date(int(match[1]), int(match[3] or match[5]), int(match[4] or match[6]))
    except ValueError:
        return None


def _single_admission_date(values):
    days = {day for value in values if (day := visit_calendar_date(value)) is not None}
    return days.pop().isoformat() if len(days) == 1 else None


def snapshot_visit_date(payload):
    """Freeze the source header's visit day, or the unique structured admission day."""
    visit = visit_calendar_date(payload.info.get('visit_date'))
    return visit.isoformat() if visit else _single_admission_date(
        detail['data_json'].get('admission_date') for detail in payload.data
        if detail['data_source'] == 'SUMMARY' and detail['data_type'] == 'CASE_INFO'
        and isinstance(detail.get('data_json'), dict))


def list_source_records(conn, actor_id, *, role='member', mc_code=None, visit_date=None, limit=50, offset=0):
    from app.services.patient_record_access import read_where

    where, params = [], []
    if mc_code:
        where.append('i.mc_code=%s'); params.append(mc_code)
    if visit_date:
        where.append('i.visit_date=%s'); params.append(visit_date)
    predicate = ' AND '.join(where) or 'TRUE'
    total = fetch_one(conn, 'SELECT count(*) AS n FROM mda_medcase_info i WHERE '+predicate, tuple(params))['n']
    version_acl, version_args = read_where(user_id=actor_id, role=role, table_alias='v')
    encounter_acl, encounter_args = read_where(user_id=actor_id, role=role, table_alias='e')
    rows = fetch_all(conn, f"""SELECT i.id AS source_record_id,i.mc_code,i.visit_type,i.visit_date,
        (SELECT count(*) FROM mda_medcase_data d WHERE d.mcid=i.id) AS detail_count,
        COALESCE((SELECT max(s.source_identity_json->>'read_completed_at')
            FROM patient_record_snapshot_imports s WHERE s.actor_id=%s AND s.version_id IS NOT NULL
            AND s.source_identity_json->>'source_record_key'=i.id
            AND s.source_identity_json->>'inst_id'=i.instid),latest.read_at) AS last_read_at,
        latest.version_id AS last_version_id, latest.encounter_id AS last_encounter_id,
        CASE WHEN latest.version_id IS NOT NULL THEN 'readable'
             WHEN EXISTS (
                SELECT 1 FROM patient_record_snapshot_imports s
                JOIN encounter_versions v ON v.version_id=s.version_id AND v.uploaded_by=s.actor_id
                JOIN documents doc ON doc.document_id=v.document_id AND doc.owner_kind='encounter'
                JOIN files f ON f.file_id=v.file_id AND f.source_channel='patient_record_snapshot'
                LEFT JOIN encounters e ON e.encounter_id=v.encounter_id AND e.uploaded_by=s.actor_id
                WHERE (v.encounter_id IS NULL OR e.encounter_id IS NOT NULL) AND s.status='succeeded' AND v.status='active' AND v.source_kind='mda_medcase'
                  AND s.source_identity_json->>'inst_id'=i.instid
                  AND s.source_identity_json->>'source_record_key'=i.id
             ) THEN 'restricted' ELSE 'unread' END AS read_state
        FROM mda_medcase_info i
        LEFT JOIN LATERAL (
            SELECT v.version_id,v.encounter_id,s.source_identity_json->>'read_completed_at' AS read_at
            FROM patient_record_snapshot_imports s
            JOIN encounter_versions v ON v.version_id=s.version_id AND v.uploaded_by=s.actor_id
            JOIN documents doc ON doc.document_id=v.document_id AND doc.owner_kind='encounter'
            JOIN files f ON f.file_id=v.file_id AND f.source_channel='patient_record_snapshot'
            LEFT JOIN encounters e ON e.encounter_id=v.encounter_id AND e.uploaded_by=s.actor_id
            WHERE v.status='active' AND v.source_kind='mda_medcase'
              AND s.source_identity_json->>'source_record_key'=i.id
              AND s.source_identity_json->>'inst_id'=i.instid
              AND (v.uploaded_by=%s OR s.status='succeeded')
              AND {version_acl}
              AND ((v.encounter_id IS NULL AND (%s OR v.uploaded_by=%s))
                   OR (e.encounter_id IS NOT NULL AND {encounter_acl}))
            ORDER BY (v.uploaded_by=%s) DESC, read_at DESC NULLS LAST, s.started_at DESC,s.operation_id DESC LIMIT 1
        ) latest ON TRUE
        WHERE {predicate}
        ORDER BY i.visit_date DESC NULLS LAST,i.id LIMIT %s OFFSET %s""",
        (actor_id, actor_id, *version_args, role=='admin', actor_id, *encounter_args, actor_id, *params, limit, offset))
    if rows:
        from app.services.patient_record_his_structured import cover_diagnosis_bindings, json_field, labelled
        summaries = fetch_all(conn, """SELECT mcid, data_source, data_json, data_content
            FROM mda_medcase_data
            WHERE mcid=ANY(%s)
              AND ((data_source='SUMMARY' AND data_type='CASE_INFO') OR data_source='CASE_COVER')""",
            ([row['source_record_id'] for row in rows],))
        fields = {
            'department': ('department', ('科室', '入院科室')),
            'diagnosis': ('diagnosis', ('诊断', '出院诊断')),
        }
        by_record = {}
        for summary in summaries:
            if not summary['data_content']:
                continue
            known = by_record.setdefault(summary['mcid'], {})
            if summary['data_source'] == 'CASE_COVER':
                primary = labelled(summary, '主要诊断')
                if primary and not re.search(r'[:：]', primary[0]):
                    span = primary[1]
                    diagnosis = cover_diagnosis_bindings(summary['data_content'], span['detail_start'], span['detail_end'])
                    if diagnosis:
                        known.setdefault('primary_diagnosis', set()).add(diagnosis['name'][0].strip())
                continue
            raw = loads_json(summary.get('data_json'), {})
            if not isinstance(raw, dict):
                continue
            detail = {**summary, 'data_json': raw}
            for key, (raw_key, labels) in fields.items():
                match = json_field(detail, raw_key, labels)
                if match:
                    known.setdefault(key, set()).add(match[0].strip())
        for row in rows:
            for key, values in by_record.get(row['source_record_id'], {}).items():
                if len(values) == 1:
                    row[key] = next(iter(values))
    return {'items':json_rows(rows),'total':total}


def read_source(conn, source_id, *, before_read=None):
    """Own a complete read-only transaction; do not OR mcid with chart number."""
    conn.commit()
    try:
        execute(conn, 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        started = utc_now_iso()
        if before_read is not None:
            before_read(conn)
        row = fetch_one(conn, 'SELECT to_jsonb(i) AS row FROM mda_medcase_info i WHERE id=%s', (source_id,))
        info = row['row'] if row else None
        if not info:
            raise HTTPException(404, 'HIS_SOURCE_NOT_FOUND')
        rows = [r['row'] for r in fetch_all(conn, 'SELECT to_jsonb(d) AS row FROM mda_medcase_data d WHERE mcid=%s ORDER BY id', (info['id'],))]
        completed = utc_now_iso()
        raw = json_rows({'info':info,'data':rows})
        conn.commit()
        return raw, started, completed
    except Exception:
        conn.rollback()
        raise


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = encode(value).encode()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.snapshot-')
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(payload); out.flush(); os.fsync(out.fileno())
        if file_hash(tmp) != hashlib.sha256(payload).hexdigest():
            raise ValueError('SNAPSHOT_HASH_MISMATCH')
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return hashlib.sha256(payload).hexdigest()


def record_import_attempt(conn, actor_id, source_id, key):
    operation = str(uuid.uuid4())
    execute(conn, """INSERT INTO patient_record_snapshot_imports
        (operation_id,actor_id,idempotency_key,started_at,status,source_identity_json)
        VALUES(%s,%s,%s,%s,'started',%s::jsonb) ON CONFLICT(actor_id,idempotency_key) DO NOTHING""",
        (operation, actor_id, key, utc_now_iso(), encode({'source_record_key':source_id})))
    conn.commit()  # failed version transactions cannot erase this attempt
    row = fetch_one(conn, 'SELECT * FROM patient_record_snapshot_imports WHERE actor_id=%s AND idempotency_key=%s', (actor_id,key))
    conn.commit()
    if row['source_identity_json']['source_record_key'] != source_id:
        raise HTTPException(409, 'IDEMPOTENCY_KEY_REUSED')
    return row


def _reusable_snapshot(conn, version):
    """Hospital auto-read only: an active same-content version is reused only if
    it is readable or still has a real operation that can finish it."""
    if version["status"] != "active":
        return True
    parse = fetch_one(conn, "SELECT parse_status FROM document_parse_runs WHERE parse_run_id=%s",
                      (version["parse_run_id"],))
    if parse and parse["parse_status"] == "success":
        if version["source_metadata_json"].get("detail_count") == 0:
            return True
        # Same readability rule the record list uses; it needs the stored file
        # columns, so read the version joined with its file row.
        from app.services.patient_record_versions import list_processing_view
        row = fetch_one(conn, """SELECT v.*, f.stored_path, f.storage_backend, f.storage_key
            FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s""",
                        (version["version_id"],))
        return bool(row) and bool(list_processing_view(conn, row)["recognition"].get("is_readable"))
    return bool(parse and fetch_one(conn, """SELECT 1 FROM patient_record_snapshot_imports
        WHERE version_id=%s AND actor_id=%s AND status IN ('queued','running','failed') LIMIT 1""",
        (version["version_id"], version["uploaded_by"])))


def import_snapshot(conn, actor_id, source_id, key, *, expected_source=None, before_read=None,
                    require_recoverable_reuse=False):
    # expected_source/before_read/require_recoverable_reuse are hospital auto-read
    # hooks; with their defaults the import is exactly the mainline path.
    if not key.strip() or len(key)>200:
        raise HTTPException(422, 'INVALID_IDEMPOTENCY_KEY')
    op = record_import_attempt(conn, actor_id, source_id, key.strip())
    saved = None
    try:
        raw, started, completed = (read_source(conn, source_id, before_read=before_read)
                                   if before_read is not None else read_source(conn, source_id))
        if expected_source is not None:
            if (raw['info'].get('instid'), raw['info'].get('mc_code')) != expected_source:
                raise HTTPException(409, 'AUTO_READ_SOURCE_CONFLICT')
            if not raw['data']:
                raise HTTPException(425, 'AUTO_READ_SOURCE_EMPTY')
        raw_hash = digest(raw)  # timestamps describing our read are excluded
        # Capture even rejected row sets: retries of an operation must use the same input.
        attempt = fetch_one(conn, 'SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s FOR UPDATE', (op['operation_id'],))
        if attempt['request_hash'] and attempt['request_hash'] != raw_hash:
            raise HTTPException(409, 'IDEMPOTENCY_KEY_REUSED')
        execute(conn, 'UPDATE patient_record_snapshot_imports SET request_hash=%s WHERE operation_id=%s', (raw_hash,op['operation_id']))
        conn.commit()
        payload = normalize_payload(raw, started, completed)
        identity = {'kind':'mda_medcase','inst_id':payload.source.inst_id,'source_record_key':source_id}
        # Serialize all reads of this source by this owner, including different keys.
        lock = int.from_bytes(hashlib.sha256(encode([actor_id,identity]).encode()).digest()[:8], 'big', signed=True)
        execute(conn, 'SELECT pg_advisory_xact_lock(%s)', (lock,))
        identity['read_completed_at']=completed
        op = fetch_one(conn, 'SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s FOR UPDATE', (op['operation_id'],))
        if op['request_hash'] and op['request_hash'] != raw_hash:
            raise HTTPException(409, 'IDEMPOTENCY_KEY_REUSED')
        if op['version_id']:
            # Retry never restores voided versions or creates another outbox.
            conn.commit()
            return operation_view(conn, op['operation_id'], actor_id)
        latest = fetch_one(conn, """SELECT * FROM encounter_versions WHERE uploaded_by=%s AND source_kind='mda_medcase'
            AND source_metadata_json->'source'->>'inst_id'=%s
            AND source_metadata_json->'source'->>'source_record_key'=%s
            ORDER BY created_at DESC,version_id DESC LIMIT 1""", (actor_id,payload.source.inst_id,source_id))
        from app.services.patient_record_his_mapping import MAPPING_VERSION as FACT_MAPPING_VERSION
        metadata = {'source':payload.source.model_dump(), 'raw_sha256':raw_hash,
                    'mapping_version':MAPPING_VERSION,'segment_version':SEGMENT_VERSION,
                    'fact_mapping_version':FACT_MAPPING_VERSION,
                    'processing_mode':'full','directory_types_version':'mda-source-types/v3','imported_at':utc_now_iso(),
                    'detail_count':len(payload.data), 'visit_date':snapshot_visit_date(payload)}
        if (latest and latest['source_metadata_json']['raw_sha256'] == raw_hash
                and latest['source_metadata_json'].get('directory_types_version') == metadata['directory_types_version']
                and (not require_recoverable_reuse or _reusable_snapshot(conn, latest))):
            version_id = latest['version_id']
            execute(conn, """UPDATE patient_record_snapshot_imports SET request_hash=%s,source_identity_json=%s::jsonb,
                version_id=%s,status='succeeded',completed_at=%s,error_code=NULL WHERE operation_id=%s""",
                (raw_hash,encode(identity),version_id,completed,op['operation_id']))
        else:
            version_id, document_id, file_id, run_id = [str(uuid.uuid4()) for _ in range(4)]
            storage_key = build_storage_key('patient_record_snapshots', version_id, 'original.json')
            saved = get_storage().local_path(storage_key)
            original_hash = atomic_json(saved, raw)
            metadata.update(snapshot_sha256=original_hash,normalized_sha256=digest(payload.model_dump()))
            now = utc_now_iso()
            register_stored_file(
                conn, file_id=file_id, storage_key=storage_key, original_name='hospital-record.json',
                file_sha256=original_hash, file_size_bytes=saved.stat().st_size,
                user_id=actor_id, owner_user_id=actor_id, source_channel=PATIENT_RECORD_SNAPSHOT,
                visibility_scope='user', created_at=now,
            )
            execute(conn, "INSERT INTO documents(document_id,owner_kind,created_by,created_at) VALUES(%s,'encounter',%s,%s)", (document_id,actor_id,now))
            execute(conn, """INSERT INTO encounter_versions(version_id,document_id,file_id,file_sha256,uploaded_by,
                upload_sequence,idempotency_key,created_at,source_kind,source_metadata_json)
                VALUES(%s,%s,%s,%s,%s,1,%s,%s,'mda_medcase',%s::jsonb)""",
                (version_id,document_id,file_id,original_hash,actor_id,'his:'+op['operation_id'],now,encode(metadata)))
            execute(conn, """INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,source_file_sha256,
                parse_strategy,parser_backend,parse_status,created_by,created_at,updated_at)
                VALUES(%s,%s,%s,%s,%s,'mda_snapshot_v1','queued',%s,%s,%s)""",
                (run_id,document_id,file_id,original_hash,STRATEGY,actor_id,now,now))
            execute(conn,'UPDATE encounter_versions SET parse_run_id=%s WHERE version_id=%s', (run_id,version_id))
            from app.services.patient_record_identity import snapshot_candidates
            result = snapshot_candidates(payload,version_id,original_hash)
            execute(conn,"""INSERT INTO encounter_identity_tasks(version_id,status,result_json,updated_at)
                VALUES(%s,%s,%s,%s)""", (version_id,result['status'],encode(result),now))
            execute(conn,"""UPDATE patient_record_snapshot_imports SET request_hash=%s,source_identity_json=%s::jsonb,
                version_id=%s,status='queued',completed_at=%s,error_code=NULL WHERE operation_id=%s""",
                (raw_hash,encode(identity),version_id,completed,op['operation_id']))
        conn.commit()
        saved = None  # committed assets must survive a subsequent response-read failure
        return operation_view(conn,op['operation_id'],actor_id)
    except Exception as exc:
        conn.rollback()
        if saved:
            saved.unlink(missing_ok=True)
        code = exc.detail if isinstance(exc,HTTPException) else 'HIS_READ_FAILED'
        # A conflicting retry must never overwrite a live/successful operation.
        if code != 'IDEMPOTENCY_KEY_REUSED':
            execute(conn,"""UPDATE patient_record_snapshot_imports SET status='failed',error_code=%s,completed_at=%s
                WHERE operation_id=%s AND version_id IS NULL AND status IN ('started','failed')""", (code,utc_now_iso(),op['operation_id']))
        conn.commit()
        if isinstance(exc,HTTPException):
            raise
        raise HTTPException(422,'HIS_READ_FAILED') from exc


def operation_view(conn, operation_id, actor_id, *, admin=False):
    row = fetch_one(conn,'SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s', (operation_id,))
    if not row or (not admin and row['actor_id'] != actor_id):
        raise HTTPException(404,'SNAPSHOT_OPERATION_NOT_FOUND')
    return {k:row[k] for k in ('operation_id','status','error_code','version_id','started_at','completed_at','attempts')}


def read_original(version):
    path = require_local_path(version)
    if file_hash(path) != version['file_sha256']:
        raise ValueError('SNAPSHOT_ORIGINAL_CORRUPT')
    raw = json.loads(path.read_text())
    meta = version['source_metadata_json']
    if digest(raw) != meta['raw_sha256']:
        raise ValueError('SNAPSHOT_ORIGINAL_CORRUPT')
    source = meta['source']
    payload = normalize_payload(raw,source['source_read_started_at'],source['source_read_completed_at'])
    if digest(payload.model_dump()) != meta['normalized_sha256']:
        raise ValueError('SNAPSHOT_NORMALIZED_CORRUPT')
    return payload


def segments(text, limit=4000):
    """Keep all code points, including whitespace and paragraph delimiters."""
    start = 0
    while start < len(text):
        end = min(start+limit,len(text))
        if end<len(text):
            boundary = text.rfind('\n',start,end)
            if boundary>=start:
                end=boundary+1
        yield start,end,text[start:end]
        start=end


DIRECTORY_RULESET = "mda-directory/v1"
DIRECTORY_RULESETS = {'mda-source-types/v3':'mda-directory/v3'}
SOURCE_TYPES = {"ADMISSION_RECORD":"入院记录", "CASE_COVER":"病案首页",
                "COURSE_RECORD":"日常病程记录", "LONGTERM_ORDER":"医嘱单（长期）",
                "TEMPORARY_ORDER":"医嘱单（临时）", "SUMMARY":"病案摘要",
                "DISCHARGE_RECORD":"出院记录", "LABORATORY_REPORT":"检验报告",
                "ULTRASOUND_REPORT":"超声报告", "CASE_INFO":"病案摘要"}
LEGACY_SOURCE_TYPES={k:SOURCE_TYPES[k] for k in ('ADMISSION_RECORD','CASE_COVER','COURSE_RECORD','LONGTERM_ORDER','TEMPORARY_ORDER')}
CATEGORY_SOURCES = {"ADMISSION_RECORD", "LONGTERM_ORDER", "TEMPORARY_ORDER"}
_WRITING_NAVIGATION_SOURCES = frozenset({'SUMMARY', 'CASE_INFO'})
_WRITING_BASE_ORDERS = {
    'LONGTERM_ORDER': ('LONGTERM_ORDER_BASE', '长期医嘱（只看药品和治疗）'),
    'TEMPORARY_ORDER': ('TEMPORARY_ORDER_BASE', '临时医嘱（只看药品和治疗）'),
}


def writing_source_options():
    """Ordinary original categories and verified base-order subsets for authoring."""
    return [dict(id=code, label=label) for code, label in SOURCE_TYPES.items()
        if code not in _WRITING_NAVIGATION_SOURCES] + [
        dict(id=code, label=label) for code, label in _WRITING_BASE_ORDERS.values()]


# Row categories an author may list by date, as "data_source:data_type" ids of the
# description's structured rows. Only display words live here; the first batch
# opens these three, more open by adding a label (the selection core is generic).
_WRITING_SLICE_LABELS = {
    'LONGTERM_ORDER:MEDICATION': '长期医嘱里的用药',
    'TEMPORARY_ORDER:MEDICATION': '临时医嘱里的用药',
    'LONGTERM_ORDER:V_MEDICATION': '每日用药执行记录',
}


def writing_slice_source_options():
    """Structured-row categories (``data_source:data_type``) open for author date slices."""
    value = json.loads((Path(__file__).resolve().parents[1] / 'assets' / 'record_source_description.json').read_text())
    described = {f'{source}:{entry["data_type"]}' for entry in value['entries']
        if entry['representation'] == 'structured_row' for source in entry['data_sources']}
    return [dict(id=key, label=label) for key, label in _WRITING_SLICE_LABELS.items() if key in described]


def writing_unit_source_selectors(manifest):
    """Use the description provenance and per-unit mappings verified by full_read."""
    proof = manifest.get('source_proof') or {}
    if (manifest['identity'].get('source_kind') != 'mda_medcase'
            or not manifest['manifest_complete'] or manifest['gaps']
            or not proof.get('source_description_version') or not proof.get('source_description_sha256')):
        return
    for unit in manifest['units']:
        code, representation = unit.get('data_source'), unit.get('representation')
        if (not unit['chars'] or unit.get('navigation_only') or code not in SOURCE_TYPES
                or code in _WRITING_NAVIGATION_SOURCES or not representation):
            continue
        if (code in _WRITING_BASE_ORDERS and representation == 'structured_row'
                and unit.get('data_type') in ('MEDICATION', 'TREATMENT')):
            yield unit['unit_id'], (code, _WRITING_BASE_ORDERS[code][0])
        else:
            yield unit['unit_id'], (code,)


def authoring_bridge_sources(conn, *, user_id, is_admin):
    """Read inspected source metadata, without reading anyone's record data.

    The asset is the R1 inspection's structural projection. It grants no data
    access; candidate enumeration still authorizes the exact sample version.
    """
    value = json.loads((Path(__file__).resolve().parents[1] / 'assets' / 'record_source_description.json').read_text())
    from app.services.authoring_runtime_bridge import fail
    entries = value['entries']
    if any(SOURCE_TYPES.get(code) not in entry['document_types']
            for entry in entries for code in entry['data_sources']):
        fail('bridge_source_descriptor_changed', '来源目录已变化，需要重新核准逐条记录范围。草稿已保留。', 503)
    narrative = sorted({d for e in entries if e['representation'] == 'free_text' for d in e['document_types']})
    if any(e['representation'] != 'free_text' and set(e['document_types']) & set(narrative) for e in entries):
        fail('bridge_narrative_scope_unavailable', '当前目录不能单独区分已核正文，草稿已保留。', 503)
    from app.services.patient_record_structure import TYPES as PDF_DOCUMENT_TYPES
    pdf_narrative = [kind for kind in [*narrative, '手术记录', '麻醉记录', '麻醉小结'] if kind in PDF_DOCUMENT_TYPES]
    groups = {}
    for entry in entries:
        if entry['representation'] == 'free_text':
            continue
        key = entry['name_field'] or entry['data_type']
        group = groups.setdefault(key, dict(id=key, label=value['source_labels'][key], data_types=[],
            name_field=entry['name_field'], object_unit='source_row', unit_label='原始记录',
            target_supported=bool(entry['name_field']), row_unit=value['row_unit'], description_version=value['version']))
        group['data_types'].append(entry['data_type'])
    for data_type, label in value['source_labels'].items():
        if data_type in groups:
            continue
        matches = [e for e in entries if e['data_type'] == data_type]
        if (len(matches) != 1 or matches[0]['representation'] != 'structured_row'
                or not matches[0]['name_field']):
            fail('bridge_source_descriptor_changed', '来源目录已变化，需要重新核准逐条记录范围。草稿已保留。', 503)
        groups[data_type] = dict(groups[matches[0]['name_field']], id=data_type,
            label=label, data_types=[data_type])
    for source_id, metadata in value.get('source_target_metadata', {}).items():
        if (source_id not in groups or set(metadata) - {'target_supported', 'target_fields'}
                or 'target_supported' in metadata and not isinstance(metadata['target_supported'], bool)):
            fail('bridge_source_descriptor_changed', '来源目录已变化，需要重新核准逐条记录范围。草稿已保留。', 503)
        for field, spec in metadata.get('target_fields', {}).items():
            known = spec.get('known_values')
            if (not field or set(spec) != {'label', 'known_values'} or not spec['label']
                    or not isinstance(known, list) or not known or any(not isinstance(v, str) or not v for v in known)
                    or len(known) != len(set(known))):
                fail('bridge_source_descriptor_changed', '来源字段已变化，需要重新核准范围。草稿已保留。', 503)
        groups[source_id].update(deepcopy(metadata))
    for source in value.get('raw_entry_sources', []):
        from app.services.record_source_raw_entries import validate_projection
        validate_projection(source['raw_projection'])
        if (source['id'] in groups or source.get('background_supported') is not False
                or not set(source['data_types']) <= {entry['data_type'] for entry in entries}):
            fail('bridge_source_descriptor_changed', '来源目录已变化，需要重新核准逐条记录范围。', 503)
        groups[source['id']] = dict(deepcopy(source), object_unit='source_row', name_field='entry_text',
            target_supported=True, description_version=value['version'])
    if value.get('pdf_source'):
        pdf = deepcopy(value['pdf_source'])
        from app.services.patient_record_pdf_source_rows import validate_mappings
        validate_mappings(pdf['pdf_tables'])
        groups[pdf['id']] = dict(pdf, target_supported=True, object_unit='source_row',
            description_version=value['version'])
    for pdf in value.get('pdf_text_sources', []):
        from app.services.patient_record_pdf_text_entries import declared_document_types
        declared_document_types(dict(selections=[dict(data_types=pdf['data_types'],
            raw_projection=pdf['raw_projection'])]))
        if pdf['id'] in groups or pdf.get('source_kind') != 'pdf' or pdf.get('background_supported') is not False:
            fail('bridge_source_descriptor_changed', '来源目录已变化，需要重新核准逐条记录范围。', 503)
        groups[pdf['id']] = dict(deepcopy(pdf), target_supported=True, object_unit='source_row',
            description_version=value['version'])
    return dict(version=value['version'], source_kind=value['source_kind'], sources=list(groups.values()),
        description_sha256=value['description_sha256'], directory_types_versions=value['directory_types_versions'],
        entries=entries, unknown_type_policy=value['unknown_type_policy'],
        narrative_scope=dict(version=value['version'], document_types=narrative, pdf_document_types=pdf_narrative,
            verified_free_text_data_types=value['verified_free_text_data_types']),
        default_background_source_ids=[])


def classification_date_bindings():
    """Explicit adapter roles, frozen once; replay never reads the live asset."""
    raw = (Path(__file__).resolve().parents[1] / 'assets' / 'record_material_capabilities.json').read_bytes()
    return dict(asset_hash=hashlib.sha256(raw).hexdigest(), date_bindings=json.loads(raw)['date_bindings'])


def source_field_projection(data_types):
    """Freeze only explicit source-description bindings used by this run."""
    value = json.loads((Path(__file__).resolve().parents[1] / 'assets' / 'record_source_description.json').read_text())
    bindings = {key:deepcopy(fields) for key, fields in value.get('source_field_projection', {}).items()
        if key in data_types}
    if not bindings:
        return None
    from app.services.packet_source_fields import SCHEMA, validate_projection
    projection = dict(schema_version=SCHEMA, description_sha256=value['description_sha256'], bindings=bindings)
    validate_projection(projection)
    return projection



def authoring_material_capabilities(capabilities):
    """Inspected classification bindings, without changing historical bridge bytes."""
    raw = (Path(__file__).resolve().parents[1] / 'assets' / 'record_material_capabilities.json').read_bytes()
    asset = json.loads(raw)
    sources = {source['id']: deepcopy(asset['sources'][source['id']])
        for source in capabilities['sources'] if source['id'] in asset['sources']}
    return dict(schema_version=asset['schema_version'], asset_hash=hashlib.sha256(raw).hexdigest(), sources=sources)


def validate_bridge_source_scope(snapshot, version):
    """Reject uninspected types/representations instead of extending R1 by guess.

    Called only for this bridge, before candidates or runtime preparation. It
    verifies structural source semantics, never judges an authored conclusion.
    """
    descriptor = authoring_bridge_sources(None, user_id=None, is_admin=False)
    if not bridge_directory_supported(version, descriptor):
        raise ValueError('record_source_description_mapping_unverified')
    entries = {e['data_type']:e for e in descriptor['entries']}
    for detail in snapshot['payload'].data:
        entry = entries.get(detail['data_type'])
        fields = detail.get('data_json')
        if (not entry or detail['data_source'] not in entry['data_sources']
                or entry['representation'] == 'free_text' and (not isinstance(fields, dict)
                    or fields.get('content') != detail['data_content'])):
            raise ValueError('record_source_description_range_unverified')


def bridge_directory_supported(version, descriptor=None):
    """Whether this import's type directory is one the inspected description covers."""
    descriptor = descriptor or authoring_bridge_sources(None, user_id=None, is_admin=False)
    return directory_version(version) in descriptor['directory_types_versions']


def directory_version(version):
    metadata = version.get('source_metadata_json') or {}
    if isinstance(metadata, str): metadata = json.loads(metadata)
    return metadata.get('directory_types_version')


def directory_ruleset(version):
    return DIRECTORY_RULESETS.get(directory_version(version),DIRECTORY_RULESET)


def document_group(payload, detail):
    code = detail['data_source']
    if code in CATEGORY_SOURCES:
        return ()
    if code in ('LABORATORY_REPORT', 'ULTRASOUND_REPORT'):
        header = payload.raw['data'][detail['source_order']].get('header_content') or None
        return (detail['visit_date'] or None, header)
    return (detail['source_order'],)


def ordered_details(payload, version):
    codes = list(dict.fromkeys(d['data_source'] for d in payload.data))
    if directory_version(version) == 'mda-source-types/v3':
        return sorted(payload.data, key=lambda d:(codes.index(d['data_source']),
            tuple((v is None, v if v is not None else '') for v in document_group(payload,d)), d['source_order']))
    return sorted(payload.data, key=lambda d:(codes.index(d['data_source']), d['source_order']))


def build_units(payload, version):
    units=[]
    for detail in ordered_details(payload, version):
        safe_id=base64.urlsafe_b64encode(detail['id'].encode()).decode().rstrip('=')
        for index,(start,end,text) in enumerate(segments(detail['data_content'])):
            uid=f'detail:{safe_id}:{index}'
            locator={'kind':'snapshot_detail','version_id':version['version_id'],'parse_run_id':version['parse_run_id'],
                     'snapshot_sha256':version['file_sha256'],'detail_id':detail['id'],'unit_id':uid,
                     'segment_index':index,'field':'data_content','start':0,'end':len(text),'detail_start':start,'detail_end':end}
            units.append({'unit_id':uid,'order_index':len(units),'unit_type':'text','full_text':text,
                          'page_no':None,'coordinates':None,'table_ref':None,
                          'source':{'method':'snapshot_text','locator':locator},
                          'content':{**{k:detail[k] for k in ('data_source','data_type','visit_date','source_order','decode_status')},
                                     'raw_metadata':{k:v for k,v in payload.raw['data'][detail['source_order']].items()
                                                     if k not in ('data_content','data_json','embedding')},
                                     'data_json':detail['data_json']}})
    return units


def build_manifest(payload, version, units):
    details=[]
    from collections import defaultdict
    by_detail=defaultdict(list)
    for u in units:by_detail[u['source']['locator']['detail_id']].append(u)
    for detail in payload.data:
        selected=by_detail[detail['id']]
        if ''.join(u['full_text'] for u in selected)!=detail['data_content']:
            raise ValueError('SNAPSHOT_COVERAGE_INVALID')
        details.append({'detail_id':detail['id'],'source_order':detail['source_order'],
                        'status':'transcribed' if selected else 'empty','text_sha256':hashlib.sha256(detail['data_content'].encode()).hexdigest(),
                        'decode_status':detail['decode_status'],'unit_ids':[u['unit_id'] for u in selected]})
    # Manifest does not embed its own hash; persisted units carry the artifact hash.
    return {'schema_version':'mda-manifest/v1','mapping_version':MAPPING_VERSION,'segment_version':SEGMENT_VERSION,
            'version_id':version['version_id'],'parse_run_id':version['parse_run_id'],'snapshot_sha256':version['file_sha256'],
            'completeness':payload.source.completeness,'detail_count':len(details),'unit_count':len(units),
            'empty_count':sum(d['status']=='empty' for d in details),'unreadable_count':0,'details':details,
            'units':[{'unit_id':u['unit_id'],'order_index':u['order_index'],
                      'text_sha256':hashlib.sha256(u['full_text'].encode()).hexdigest(),'locator':u['source']['locator'].copy()} for u in units]}


def pending_snapshots(conn):
    now=time.time()
    expired=fetch_all(conn,"SELECT * FROM patient_record_snapshot_imports WHERE status='running' AND lease_until<%s FOR UPDATE", (now,))
    for op in expired:
        exhausted=op['attempts']>=MAX_ATTEMPTS
        execute(conn,"""UPDATE patient_record_snapshot_imports SET status=%s,lease_token=NULL,error_code='SNAPSHOT_WORKER_INTERRUPTED'
            WHERE operation_id=%s""", ('failed' if exhausted else 'queued',op['operation_id']))
        if exhausted:
            execute(conn,"UPDATE document_parse_runs SET parse_status='failed',updated_at=%s WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)", (utc_now_iso(),op['version_id']))
    return fetch_all(conn,"SELECT operation_id FROM patient_record_snapshot_imports WHERE status='queued' ORDER BY started_at LIMIT 100")


def claim(conn, operation_id):
    return fetch_one(conn,"""UPDATE patient_record_snapshot_imports SET status='running',attempts=attempts+1,
        lease_token=%s,lease_until=%s,error_code=NULL WHERE operation_id=%s AND status='queued' AND attempts<%s RETURNING *""",
        (uuid.uuid4().hex,time.time()+LEASE_SECONDS,operation_id,MAX_ATTEMPTS))


def process_snapshot(conn, job, version, payload):
    units=build_units(payload,version)
    manifest=build_manifest(payload,version,units)
    # Lease-specific artifacts: an expired worker cannot replace published files.
    root=get_settings().storage_root/'patient_record_snapshots'/version['version_id']/job['lease_token']
    normalized=root/'normalized.json'; manifest_path=root/'manifest.json'
    normalized_hash=atomic_json(normalized,payload.model_dump()); manifest_hash=atomic_json(manifest_path,manifest)
    current=fetch_one(conn,"""SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s
        AND status='running' AND lease_token=%s AND lease_until>%s FOR UPDATE""", (job['operation_id'],job['lease_token'],time.time()))
    if not current:
        return False
    live=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE', (version['version_id'],))
    if (live['status']!='active' or live['source_kind']!='mda_medcase'
            or any(live[k]!=version[k] for k in ('file_sha256','parse_run_id','document_id','file_id'))):
        raise ValueError('SNAPSHOT_VERSION_CHANGED')
    read_original(version)  # check the private original again at publication
    with conn.cursor() as cursor:
        with cursor.copy("""COPY document_content_units(parse_run_id,unit_id,page_no,order_index,unit_type,full_text,
            table_ref_json,coordinates_json,quality_json,usage_restrictions_json,source_json,content_json) FROM STDIN""") as writer:
            for unit in units:
                unit['source']['locator']['manifest_sha256']=manifest_hash
                unit['source']['locator']=SourceLocator.model_validate(unit['source']['locator']).model_dump()
                writer.write_row((version['parse_run_id'],unit['unit_id'],None,unit['order_index'],unit['unit_type'],unit['full_text'],
                    None,None,'{}','[]',encode(unit['source']),encode(unit['content'])))
    paths={'normalized':{'path':str(normalized),'sha256':normalized_hash},'manifest':{'path':str(manifest_path),'sha256':manifest_hash},
           'summary':{k:manifest[k] for k in ('detail_count','unit_count','empty_count')}}
    execute(conn,"""UPDATE document_parse_runs SET parse_status='success',artifact_paths_json=%s,updated_at=%s
        WHERE parse_run_id=%s""", (encode(paths),utc_now_iso(),version['parse_run_id']))
    publish_directory(conn, {**version, **live}, load_snapshot(conn, {**version, **live}))
    if live['encounter_id']:
        from app.services.patient_record_versions import refresh_local
        refresh_local(conn, live['encounter_id'])
    published=fetch_one(conn,"""UPDATE patient_record_snapshot_imports SET status='succeeded',completed_at=%s,lease_token=NULL,error_code=NULL
        WHERE operation_id=%s AND lease_token=%s AND status='running' AND lease_until>%s RETURNING operation_id""",
        (utc_now_iso(),job['operation_id'],job['lease_token'],time.time()))
    if not published:
        raise ValueError('SNAPSHOT_LEASE_EXPIRED')

    return True


def run_snapshot_sync(operation_id):
    with get_conn() as conn:
        job=claim(conn,operation_id)
        if not job:
            return
        execute(conn,"UPDATE document_parse_runs SET parse_status='running',updated_at=%s WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)",(utc_now_iso(),job['version_id']))
        conn.commit()
        try:
            version=fetch_one(conn,"""SELECT v.*,f.stored_path,f.storage_backend,f.storage_key FROM encounter_versions v
                JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s AND v.source_kind='mda_medcase'
                AND f.source_channel=%s""", (job['version_id'],PATIENT_RECORD_SNAPSHOT))
            payload=read_original(version)
            conn.commit()
            process_snapshot(conn,job,version,payload)
            conn.commit()
            from app.services.patient_record_facts_storage import schedule_version
            try:
                schedule_version(conn,version['version_id'])
                conn.commit()
            except Exception:
                conn.rollback()
                import logging
                logging.getLogger(__name__).warning('HIS_FACT_SCHEDULE_DEFERRED')
        except Exception:
            conn.rollback()
            exhausted=job['attempts']>=MAX_ATTEMPTS
            row=fetch_one(conn,"""UPDATE patient_record_snapshot_imports SET status=%s,error_code='SNAPSHOT_TRANSCRIPTION_FAILED',
                lease_token=NULL,completed_at=%s WHERE operation_id=%s AND status='running' AND lease_token=%s AND lease_until>%s RETURNING version_id""",
                ('failed' if exhausted else 'queued',utc_now_iso(),operation_id,job['lease_token'],time.time()))
            if row and exhausted:
                execute(conn,"UPDATE document_parse_runs SET parse_status='failed',updated_at=%s WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)",(utc_now_iso(),row['version_id']))
            conn.commit()


async def run_snapshot(ctx, operation_id):
    from app.services.patient_record_job_process import run_child
    await run_child(run_snapshot_sync,(operation_id,),seconds=ctx.get('record_job_seconds',900))


async def dispatch_snapshots(ctx):
    def pending():
        with get_conn() as conn:
            rows=pending_snapshots(conn); conn.commit(); return rows
    for row in await asyncio.to_thread(pending):
        await ctx['redis'].enqueue_job('run_snapshot',row['operation_id'],_queue_name='arq:patient_record_parse',_job_id='snapshot:'+row['operation_id'])


def retry_snapshot(conn,operation_id,actor_id,*,admin=False):
    operation_view(conn,operation_id,actor_id,admin=admin)
    op=fetch_one(conn,'SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s FOR UPDATE',(operation_id,))
    if op['status']!='failed' or not op['version_id']:
        raise HTTPException(409,'SNAPSHOT_RETRY_NOT_AVAILABLE')
    version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE',(op['version_id'],))
    if version['status']!='active':
        raise HTTPException(409,'SNAPSHOT_VERSION_VOIDED')
    execute(conn,"UPDATE patient_record_snapshot_imports SET status='queued',attempts=0,error_code=NULL,completed_at=NULL WHERE operation_id=%s",(operation_id,))
    execute(conn,"UPDATE document_parse_runs SET parse_status='queued',updated_at=%s WHERE parse_run_id=%s",(utc_now_iso(),version['parse_run_id']))
    return operation_view(conn,operation_id,actor_id,admin=admin)


def presentation_structure(conn, version, run):
    """The completed directory bound to the persisted snapshot manifest, without reading artifacts."""
    paths=json.loads(run['artifact_paths_json'] or '{}')
    if run['parse_status']!='success' or not paths.get('manifest',{}).get('sha256'):
        return None
    input_hash=digest({'snapshot':version['file_sha256'],'manifest':paths['manifest']['sha256'],
                       'ruleset':directory_ruleset(version),'mapping':MAPPING_VERSION,'segments':SEGMENT_VERSION})
    return fetch_one(conn,"""SELECT structure_id,status,artifact_path,result_json::json->'coverage' AS coverage
        FROM patient_record_structures WHERE version_id=%s AND parse_run_id=%s
        AND input_hash=%s AND status='complete'""",
        (version['version_id'],run['parse_run_id'],input_hash))


def version_visit_date(conn, version):
    """Project a day from this authorized version without opening the original."""
    if version.get('source_kind') != 'mda_medcase':
        return None
    metadata = version.get('source_metadata_json') or {}
    if 'visit_date' in metadata:
        visit = visit_calendar_date(metadata['visit_date'])
        return visit.isoformat() if visit else None

    # Existing imports did not persist header dates. The matching published
    # directory identifies the CASE_INFO unit without scanning daily details.
    from app.services.patient_record_processing import bound_run
    try:
        run = bound_run(conn, version)
        structure = presentation_structure(conn, version, run)
        if not structure:
            return None
        manifest = json.loads(run['artifact_paths_json'])['manifest']['sha256']
    except (TypeError, KeyError, ValueError):
        return None
    rows = fetch_all(conn, """SELECT u.content_json::json->'data_json'->>'admission_date' AS admission_date
        FROM patient_record_structures s
        CROSS JOIN LATERAL json_array_elements(s.result_json::json->'items') AS node(item)
        JOIN document_content_units u ON u.parse_run_id=s.parse_run_id AND u.unit_id=node.item->'unit_ids'->>0
        WHERE s.structure_id=%s AND s.parse_run_id=%s AND node.item->>'source_code'='SUMMARY'
          AND u.content_json::json->>'data_source'='SUMMARY' AND u.content_json::json->>'data_type'='CASE_INFO'
          AND u.source_json::json->'locator'->>'version_id'=%s
          AND u.source_json::json->'locator'->>'snapshot_sha256'=%s
          AND u.source_json::json->'locator'->>'manifest_sha256'=%s""",
        (structure['structure_id'], run['parse_run_id'], version['version_id'], version['file_sha256'], manifest))
    return _single_admission_date(row['admission_date'] for row in rows)


def snapshot_detail_count(version, paths, coverage):
    metadata = version.get('source_metadata_json') or {}
    return (paths.get('summary') or {}).get('detail_count', metadata.get('detail_count', coverage.get('detail_count')))


def presentation_summary(conn, version, run):
    """Persisted display status, not an integrity check or runtime admission.

    Legacy rows obtain counts from the published directory's small coverage
    projection in SQL. No original, manifest, units or directory artifact is read.
    Actual content reads continue to use load_snapshot/snapshot_readiness.
    """
    paths=json.loads(run['artifact_paths_json'] or '{}')
    summary=paths.get('summary') or {}
    directory={'status':'waiting'}
    coverage={}
    row=presentation_structure(conn,version,run)
    if row:
        coverage=row['coverage'] or {}
        directory={'status':'complete','label':'整理文书目录','completed_windows':1,'total_windows':1}
    count=snapshot_detail_count(version, paths, coverage)
    unit_count=summary.get('unit_count',coverage.get('covered'))
    if unit_count is None and run['parse_status']=='success':
        unit_count=fetch_one(conn,'SELECT count(*) AS n FROM document_content_units WHERE parse_run_id=%s',
                             (run['parse_run_id'],))['n']
    return {'total_details':count,'unit_count':unit_count or 0,'document_structure':directory,
            'is_readable':directory['status']=='complete' and bool(coverage.get('covered'))}


def version_presentation_summary(conn, version):
    from app.services.patient_record_processing import bound_run
    try:
        run=bound_run(conn,version)
    except ValueError:
        return None
    return presentation_summary(conn,version,run)


def progress(conn,run):
    version=fetch_one(conn,'SELECT version_id,file_sha256,source_metadata_json FROM encounter_versions WHERE parse_run_id=%s',(run['parse_run_id'],))
    op=fetch_one(conn,"SELECT operation_id,status,error_code FROM patient_record_snapshot_imports WHERE version_id=%s AND request_hash IS NOT NULL ORDER BY started_at LIMIT 1",(version['version_id'],))
    summary=presentation_summary(conn,version,run)
    count=summary['total_details']; complete=run['parse_status']=='success'
    directory=summary['document_structure']; readable=summary['is_readable']
    from app.services.patient_record_facts_storage import progress as facts_progress
    return {'source_kind':'mda_medcase','parse_run_id':run['parse_run_id'],
            **({'total_details':count,'processed_details':count if complete else 0,'empty_source':count==0} if count is not None else {}),
            'unit_count':summary['unit_count'] if complete else 0,
            'total_pages':0,'processed_pages':0,'success_pages':0,'failed_pages':0,'pending_pages':0,
            'low_confidence_pages':0,'needs_review_pages':0,'suspected_blank_pages':0,
            'operation_id':op['operation_id'] if op else None,'operation_status':op['status'] if op else None,'error_code':op['error_code'] if op else None,
            'read_at':version['source_metadata_json']['source']['source_read_completed_at'],
            'recognition_status':'complete' if complete or run['parse_status']=='failed' else 'running',
            'document_structure':directory,'facts':facts_progress(conn,run['parse_run_id']),
            'stage':'empty' if count==0 else 'readable' if readable else 'transcribed' if complete else 'failed' if run['parse_status']=='failed' else 'received',
            'updated_at':run['updated_at'],'is_readable':readable}


def build_directory(payload, version, units, structure_id):
    """Category groups are navigation, never a claim of a signed document instance.

    Legacy batch-1 units retain their frozen order: separated runs of a category
    stay separate. New transcriptions group sources before assigning order_index.
    """
    from app.services.patient_record_structure import validate_coverage
    metadata=version.get('source_metadata_json') or {}
    if isinstance(metadata,str):metadata=json.loads(metadata)
    v3 = metadata.get('directory_types_version') == 'mda-source-types/v3'
    source_types=SOURCE_TYPES if v3 or metadata.get('directory_types_version')=='mda-source-types/v2' else LEGACY_SOURCE_TYPES
    by_detail = {d['id']:d for d in payload.data}
    unit_ids_by_detail = {}
    for unit in units:
        unit_ids_by_detail.setdefault(unit['source']['locator']['detail_id'], []).append(unit['unit_id'])
    ordered_ids = list(unit_ids_by_detail)
    ordered_ids += [d['id'] for d in payload.data if d['id'] not in unit_ids_by_detail]
    if v3:
        ordered_ids = [d['id'] for d in ordered_details(payload,version)]
    nodes=[]; previous_group=None
    for did in ordered_ids:
        detail=by_detail[did]; code=detail['data_source']
        ids=list(unit_ids_by_detail.get(did, ()))
        group = (code, document_group(payload,detail)) if v3 else None
        if nodes and ((v3 and group == previous_group) or
                      (not v3 and code in CATEGORY_SOURCES and nodes[-1]['source_code']==code)):
            node=nodes[-1]; node['unit_ids']+=ids; node['detail_ids'].append(did)
            node['end_unit_id']=node['unit_ids'][-1] if node['unit_ids'] else None
        else:
            node={'document_id':structure_id+':'+str(len(nodes)), 'source_kind':'mda_medcase',
                  'document_type':source_types.get(code,'未识别'), 'source_code':code,
                  'group_kind':'category' if code in CATEGORY_SOURCES else 'detail',
                  'date_raw':None if code in CATEGORY_SOURCES else detail['visit_date'],
                  'order_index':len(nodes), 'detail_ids':[did], 'unit_ids':ids,
                  'start_unit_id':ids[0] if ids else None,'end_unit_id':ids[-1] if ids else None,
                  'start_page':None,'end_page':None,'boundary_status':'确定','boundary_source':'source_rows',
                  'type_status':'确定' if code in source_types else '待核对'}
            nodes.append(node)
        previous_group = group
    if v3:
        for node in nodes:
            node['start_unit_id'] = node['unit_ids'][0] if node['unit_ids'] else None
            node['title'] = node['document_type'] + (' ' + str(node['date_raw']) if node['date_raw'] else '')
            node['detail_count'] = len(node['detail_ids'])
    coverage=validate_coverage(units,{},nodes,source_kind='mda_medcase')
    actual=[did for n in nodes for did in n['detail_ids']]
    if len(actual)!=len(by_detail) or set(actual)!=set(by_detail):
        raise ValueError('SNAPSHOT_DIRECTORY_COVERAGE_INVALID')
    coverage.update(detail_count=len(actual),empty_count=sum(not d['data_content'] for d in payload.data))
    return {'items':nodes,'coverage':coverage,'failed_pages':[], 'roles':{}}


def load_snapshot(conn, version):
    """Recompute against original bytes and compare every stored unit and artifact.

    No count-only or DB-status-only readiness; a missing unit rejects the read.
    Batch-1 manifests are verified in their own frozen reading order.
    """
    from app.services.patient_record_processing import bound_run
    run=bound_run(conn,version)
    if not version.get('stored_path') and not version.get('storage_key'):
        asset=fetch_one(conn,'SELECT stored_path,storage_backend,storage_key FROM files WHERE file_id=%s',(version['file_id'],))
        if not asset: raise ValueError('SNAPSHOT_ORIGINAL_CORRUPT')
        version={**version,**asset}
    if run['parse_status']!='success': raise ValueError('SNAPSHOT_NOT_READY')
    payload=read_original(version)
    paths=json.loads(run['artifact_paths_json'] or '{}')
    artifacts={}
    for name in ('normalized','manifest'):
        item=paths[name]; path=Path(item['path'])
        if file_hash(path)!=item['sha256']: raise ValueError('SNAPSHOT_ARTIFACT_CORRUPT')
        artifacts[name]=json.loads(path.read_text())
    if artifacts['normalized']!=payload.model_dump(): raise ValueError('SNAPSHOT_NORMALIZED_CORRUPT')
    from app.services.patient_record_bound_snapshot import active
    session = active()
    columns = '*,xmin::text AS row_revision' if session is not None else '*'
    rows=fetch_all(conn,f'SELECT {columns} FROM document_content_units WHERE parse_run_id=%s ORDER BY order_index,unit_id',(run['parse_run_id'],))
    expected={u['unit_id']:u for u in build_units(payload,version)}
    units=[]
    for index,row in enumerate(rows):
        item={k:row[k] for k in ('unit_id','order_index','unit_type','full_text','page_no')}
        item.update({k:json.loads(row[k+'_json']) if row[k+'_json'] is not None else None
                     for k in ('source','content','coordinates','table_ref')})
        original=expected.pop(item['unit_id'],None)
        if original is None or item['order_index']!=index: raise ValueError('SNAPSHOT_UNIT_CORRUPT')
        original['order_index']=index
        original['source']['locator']=SourceLocator.model_validate({**original['source']['locator'],
                                            'manifest_sha256':paths['manifest']['sha256']}).model_dump()
        if item!=original: raise ValueError('SNAPSHOT_UNIT_CORRUPT')
        units.append(item)
    if expected: raise ValueError('SNAPSHOT_UNIT_MISSING')
    rebuilt=build_manifest(payload,version,[{**u,'source':{'method':'snapshot_text','locator':{
        k:v for k,v in u['source']['locator'].items() if k not in ('manifest_sha256','record_document_id','json_pointer')}}} for u in units])
    if rebuilt!=artifacts['manifest']: raise ValueError('SNAPSHOT_MANIFEST_CORRUPT')
    if session is not None:
        session.unit_revisions = {row['unit_id']:row['row_revision'] for row in rows}
    input_hash=digest({'snapshot':version['file_sha256'],'manifest':paths['manifest']['sha256'],
                       'ruleset':directory_ruleset(version),'mapping':MAPPING_VERSION,'segments':SEGMENT_VERSION})
    return {'version_id':version['version_id'],'parse_run_id':run['parse_run_id'],
            'input_hash':input_hash,'units':units,'manifest':artifacts['manifest'],'payload':payload}


def publish_directory(conn, version, snapshot):
    """Same transaction as transcription; artifacts immutable and lease-specific."""
    existing=fetch_one(conn,"""SELECT structure_id FROM patient_record_structures
        WHERE version_id=%s AND parse_run_id=%s AND input_hash=%s FOR UPDATE""",
        (version['version_id'],version['parse_run_id'],snapshot['input_hash']))
    sid=existing['structure_id'] if existing else uuid.uuid4().hex
    result=build_directory(snapshot['payload'],version,snapshot['units'],sid)
    artifact={k:v for k,v in snapshot.items() if k!='payload'}
    artifact['directory']=result
    root=get_settings().storage_root/'patient_record_snapshots'/version['version_id']/'directories'/sid
    path=root/'directory.json'; sha=atomic_json(path,artifact)
    now=utc_now_iso()
    execute(conn,"""INSERT INTO patient_record_structures(structure_id,version_id,parse_run_id,input_hash,status,
        state_json,result_json,artifact_path,artifact_sha256,created_at,updated_at)
        VALUES(%s,%s,%s,%s,'complete',%s,%s,%s,%s,%s,%s)
        ON CONFLICT(version_id,parse_run_id,input_hash) DO UPDATE SET
            status='complete',state_json=EXCLUDED.state_json,result_json=EXCLUDED.result_json,
            artifact_path=EXCLUDED.artifact_path,artifact_sha256=EXCLUDED.artifact_sha256,
            attempts=0,lease_token=NULL,lease_until=0,error_code=NULL,updated_at=EXCLUDED.updated_at
        WHERE patient_record_structures.status<>'complete'""",
        (sid,version['version_id'],version['parse_run_id'],snapshot['input_hash'],
         encode({'ruleset':directory_ruleset(version),'complete':True}),encode(result),str(path),sha,now,now))
    from app.services.patient_record_structure_storage import supersede_others
    supersede_others(conn,version['version_id'],version['parse_run_id'],sid)


def detail_label(detail):
    fields=detail.get('data_json') or {}
    fields=fields if isinstance(fields,dict) else {}
    def readable_title(value):
        if not isinstance(value, str):
            return None
        value = value.strip(' \r\n\t#-*')
        # A literal bracket in a clinical heading is fine. Drop complete JSON arrays.
        if value.startswith('['):
            try:
                if isinstance(json.loads(value), list):
                    return None
            except ValueError:
                pass
        value = value.splitlines()[0].strip() if value else ''
        if not value or re.search(r'[{}｛｝]|^"[a-zA-Z_][\w.-]*"\s*:|^[a-z][a-z0-9]*(?:[_.][a-z0-9]+)+\s*[:：]', value):
            return None
        return value[:80]

    content = detail['data_content']
    name = fields.get('drug_name')
    title = (readable_title(name) if isinstance(name, str) and name in content else None) or readable_title(content)
    date = detail.get('visit_date') or fields.get('execution_date') or fields.get('order_start_date')
    return dict(title=title or ('空明细' if not content.strip() else '原文'),
                date=readable_title(str(date)) if date is not None else None)



def canonical_directory_items(items):
    """Exclude only known presentation metadata; retain every integrity field.

    Used for historical generations that froze detail_labels during batch 4.
    Unknown fields deliberately remain part of the strict comparison.
    """
    return [{k:v for k,v in item.items() if k!='detail_labels'} for item in items]


def snapshot_directory(conn, version, snapshot=None, *, include_display=False):
    """Verify and return the canonical directory; display enrichment is opt-in."""
    from app.services.patient_record_structure_storage import read_artifact
    snapshot=snapshot or load_snapshot(conn,version)
    row=fetch_one(conn,"""SELECT * FROM patient_record_structures WHERE version_id=%s AND parse_run_id=%s
        AND input_hash=%s AND status='complete'""",(version['version_id'],version['parse_run_id'],snapshot['input_hash']))
    if not row: return {'items':[],'total':0,'coverage':None,'document_structure':{'status':'waiting'}}
    artifact=read_artifact(row)
    expected={k:v for k,v in snapshot.items() if k!='payload'}
    result=build_directory(snapshot['payload'],version,snapshot['units'],row['structure_id'])
    stored_result=json.loads(row['result_json'])
    metadata=version.get('source_metadata_json') or {}
    if isinstance(metadata,str):metadata=json.loads(metadata)
    # Early v2 imports froze the new type names before the metadata marker
    # existed. Accept only an exact reconstruction from that known type table;
    # never waive type, boundary, unit, source or artifact equality checks.
    if not metadata.get('directory_types_version') and result!=stored_result:
        marked={**version,'source_metadata_json':{**metadata,'directory_types_version':'mda-source-types/v2'}}
        candidate=build_directory(snapshot['payload'],marked,snapshot['units'],row['structure_id'])
        if candidate==stored_result and candidate==artifact.get('directory'):
            result=candidate
    expected['directory']=result
    if artifact!=expected or stored_result!=result or json.loads(row['state_json']).get('ruleset')!=directory_ruleset(version):
        raise ValueError('SNAPSHOT_DIRECTORY_CORRUPT')
    if include_display:
        labels={d['id']:detail_label(d) for d in snapshot['payload'].data}
        result={**result,'items':[dict(n,detail_labels={did:labels[did] for did in n['detail_ids']}) for n in result['items']]}
    return {**result,'total':len(result['items']),'document_structure':{'status':'complete',
            'label':'整理文书目录','completed_windows':1,'total_windows':1}}


def snapshot_readiness(conn, version):
    if version.get('source_kind')!='mda_medcase': return False
    try:
        snap=load_snapshot(conn,version)
        return bool(snap['units']) and snapshot_directory(conn,version,snap)['document_structure']['status']=='complete'
    except (OSError,ValueError,KeyError,TypeError):
        return False


def unit_content(conn, version, unit_id):
    from app.services.patient_record_bound_snapshot import active
    session = active()
    if session is not None:
        return session.unit_content(conn, version, unit_id)
    snapshot=load_snapshot(conn,version); directory=snapshot_directory(conn,version,snapshot)
    unit=next((u for u in snapshot['units'] if u['unit_id']==unit_id),None)
    if not unit: raise LookupError('SNAPSHOT_UNIT_NOT_FOUND')
    node=next((n for n in directory['items'] if unit_id in n['unit_ids']),None)
    if not node: raise ValueError('SNAPSHOT_DIRECTORY_NOT_READY')
    from app.services.patient_record_reading import snapshot_reading_view
    return snapshot_reading_view(version, snapshot, [unit], node)


def detail_original(conn, version, detail_id):
    snapshot=load_snapshot(conn,version); directory=snapshot_directory(conn,version,snapshot)
    detail=next((d for d in snapshot['payload'].data if d['id']==detail_id),None)
    if not detail: raise LookupError('SNAPSHOT_DETAIL_NOT_FOUND')
    node=next((n for n in directory['items'] if detail_id in n['detail_ids']),None)
    if not node: raise ValueError('SNAPSHOT_DIRECTORY_NOT_READY')
    from app.services.patient_record_reading import snapshot_reading_view
    units=[u for u in snapshot['units'] if u['source']['locator']['detail_id']==detail_id]
    return {**snapshot_reading_view(version,snapshot,units,node), 'detail_id':detail_id,
            'data_content':detail['data_content'], 'data_json':detail['data_json'],
            'decode_status':detail['decode_status'], 'raw':snapshot['payload'].raw['data'][detail['source_order']],
            'status':'transcribed' if units else 'empty'}


def enumerate_source_rows(snapshot, directory, declaration, *, source_field_projection=None):
    """A1 source enumeration, narrowed to exact filters and individual HIS rows.

    Unknown selected rows remain objects. Association never merges the denominator.
    The caller supplies an artifact-verified snapshot from snapshot_material.
    """
    from copy import deepcopy
    from app.services.packet_fact_preparation import SourceRows, selected_fields
    spec = SourceRows.model_validate(declaration).model_dump()
    manifest = snapshot['manifest']
    identity = {k:manifest[k] for k in ('version_id', 'parse_run_id', 'snapshot_sha256')}
    identity['manifest_sha256'] = next((u['source']['locator']['manifest_sha256'] for u in snapshot['units']), None)
    owners = {uid:d for d in directory['items'] for uid in d['unit_ids']}
    units = {}
    for u in snapshot['units']:
        units.setdefault(u['source']['locator']['detail_id'], []).append(u)
    selections = {t:s for s in spec['selections'] for t in s['data_types']}
    objects, decisions, all_rows, counts = {}, [], [], {}
    raw_enabled = any(s.get('raw_projection') for s in spec['selections'])
    target_rows, raw_coverage = [], []
    ordered = sorted(snapshot['payload'].data, key=lambda d:(not bool(d.get('visit_date')), d.get('visit_date') or '', d['source_order']))
    for detail in ordered:
        typ, did = detail['data_type'], detail['id']
        tally = counts.setdefault(typ, dict(total=0, included=0, excluded=0, unknown=0))
        tally['total'] += 1
        raw = detail.get('data_json')
        decoded_object = detail.get('decode_status') == 'decoded_object' and isinstance(raw, dict)
        verified = decoded_object
        envelope_conflicts = set()
        raw = deepcopy(raw) if isinstance(raw, dict) else {}
        # Envelope fields are verified originals too, kept distinct from data_json.
        fields = dict(raw)
        for key, value in dict(data_type=typ, data_source=detail.get('data_source'), visit_date=detail.get('visit_date')).items():
            if key not in fields:
                fields[key] = value
            elif fields[key] != value:
                envelope_conflicts.add(key)
                verified = False
        row_id = 'rs_' + digest([identity, did])[:32]
        sources = [dict(page_no=None, unit_id=u['unit_id'], char_start=0, char_end=len(u['full_text']),
            locator=dict(u['source']['locator'], record_document_id=owners[u['unit_id']]['document_id']),
            detail_id=did, source_date=detail.get('visit_date'), citation_eligible=False) for u in units.get(did, [])]
        row = dict(row_id=row_id, detail_id=did, data_type=typ, source_order=detail['source_order'],
            raw_fields=fields, sources=sources, verified=verified and bool(sources))
        if raw_enabled:
            # Raw entry time has no verified cross-detail owner in this source.
            row['recorded_time_raw'] = None
            for source in sources:
                source.update(recorded_time_raw=None, source_date=None)
        if source_field_projection is not None:
            from app.services.packet_source_fields import project_row
            projected = project_row(detail, snapshot['payload'].raw['data'][detail['source_order']], source_field_projection)
            if projected is not None:
                row['source_fields'] = projected
        all_rows.append(row)
        selection = selections.get(typ)
        if selection and selection.get('raw_projection'):
            from app.services.record_source_raw_entries import project_detail
            projected = project_detail(snapshot, directory, detail, row, selection['raw_projection'])
            if not projected['coverage']:
                declared=any(typ in selector['data_types'] and (not selector.get('data_sources') or detail.get('data_source') in selector.get('data_sources'))
                    for selector in selection['raw_projection']['selectors'])
                chars=sum(loc['char_end']-loc['char_start'] for loc in row['sources'])
                projected['coverage']=[dict(detail_id=did,reason='no_explicit_scope' if declared else 'raw_source_not_declared',
                    scope_chars=0 if declared else chars,covered_chars=0,unexplained_chars=0 if declared else chars,
                    source_fragments=deepcopy(row['sources']),segments=[] if declared else
                        [dict(state='uncovered_scope',reason='raw_source_not_declared',start=0,end=chars)])]
            target_rows.extend(deepcopy(projected['rows']))
            raw_coverage.extend(deepcopy(projected['coverage']))
            tally['total'] += len(projected['rows'])-1
            for child in projected['rows']:
                cid, child_fields = child['row_id'], deepcopy(child['raw_fields'])
                state, _, missing, mismatched = selected_fields(child_fields, selection)
                issues = ([] if child.get('verified') else ['source_fields_or_original_unverified'])
                if child['projection_state'] == 'unresolved_block':
                    issues.append('raw_entry_boundary_unknown')
                if missing:
                    issues.append('source_field_unknown')
                if state == 'excluded' and not issues:
                    tally['excluded'] += 1
                    decisions.append(dict(detail_id=did,row_id=cid,data_type=typ,status='excluded',
                        reason='exact_value_not_selected',fields=mismatched))
                    continue
                state = 'unknown' if issues else 'included'
                tally[state] += 1
                decisions.append(dict(detail_id=did,row_id=cid,data_type=typ,status=state,
                    reason=issues[0] if issues else 'exact_selection',object_id=cid))
                objects[cid] = dict(entry_id=cid,name=child_fields['entry_text'],source_role='source_row',
                    source_status=state,members=[deepcopy(child)],raw_fields=child_fields,
                    sources=deepcopy(child['sources']),field_sources={'entry_text':deepcopy(child['sources'])},issues=issues)
            continue
        decision = dict(detail_id=did, row_id=row_id, data_type=typ, status='excluded', reason='source_type_not_selected')
        decisions.append(decision)
        if selection is None:
            tally['excluded'] += 1
            continue
        state, _, missing, mismatched = selected_fields(fields, selection)
        name = fields.get(selection.get('name_field'))
        selected_field_names = set(selection.get('field_value_sets') or {})
        # Decoded selector fields can prove exclusion despite an unused date
        # conflict. Source identity and selected-field conflicts remain unknown.
        if (decoded_object and not (envelope_conflicts & ({'data_type', 'data_source'} | selected_field_names))
                and state == 'excluded' and not missing and mismatched
                and not selection.get('exact_names')
                and set(mismatched) <= selected_field_names):
            decision.update(reason='exact_value_not_selected', fields=mismatched)
            tally['excluded'] += 1
            continue
        issues = ([] if row['verified'] else ['source_fields_or_original_unverified'])
        if selection.get('name_field') and (not isinstance(name, str) or not name.strip()):
            issues.append('source_name_missing')
        if state == 'unknown':
            issues.append('source_field_unknown')
        if state == 'excluded' and not issues:
            decision.update(reason='exact_value_not_selected', fields=mismatched)
            tally['excluded'] += 1
            continue
        state = 'unknown' if issues else 'included'
        tally[state] += 1
        decision.update(status=state, reason=issues[0] if issues else 'exact_selection', object_id=row_id)
        field_sources = {k:deepcopy(sources) for k, v in fields.items() if v is not None and v != ''}
        obj = dict(entry_id=row_id, name=name if isinstance(name, str) and name.strip() else '未识别来源条目',
            source_role='source_row', source_status=state, members=[deepcopy(row)], raw_fields=fields,
            sources=sources, field_sources=field_sources, issues=issues)
        obj.update({k:deepcopy(v) for k, v in fields.items() if k not in obj})
        objects[row_id] = obj
    result = dict(objects=objects, all_rows=all_rows, complete=not any(c.get('reason')=='raw_source_not_declared' for c in raw_coverage), identity=dict(kind='source_only', **identity),
        counts=counts, decisions=decisions, rows_before_merge=len(objects), objects_after_merge=len(objects))
    if raw_enabled:
        result.update(target_rows=target_rows,raw_projection_coverage=raw_coverage)
    return result


def bound_source_rows(conn, context, declaration, *, inspected_scope=False, source_field_projection=None,
                      fixed_snapshot=None, checkpoint=None):
    from app.services.patient_record_run_context import revalidate
    _, version, _ = revalidate(conn, context)
    if fixed_snapshot is not None:
        from app.services.packet_fixed_calculation import source_binding
        if version.get('source_kind') != 'mda_medcase':
            raise ValueError('packet_fixed_calculation_requires_mda')
        if context.get('fixed_calculation_binding') != source_binding(context, fixed_snapshot):
            raise ValueError('packet_fixed_calculation_source_binding_changed')
    if version.get('source_kind') == 'pdf':
        from app.services.patient_record_pdf_source_rows import load_declared_material, enumerate_declared_source_rows, supported
        from app.services.packet_fact_preparation import SourceRows
        spec = SourceRows.model_validate(declaration).model_dump()
        if not supported(spec):
            raise ValueError('record_source_rows_requires_snapshot')
        snapshot = load_declared_material(conn, version, spec)
        if (snapshot['parse_run_id'] != context['parse_run_id']
                or snapshot['structure_id'] != context['structure_id']):
            raise ValueError('record_source_rows_identity_changed')
        return enumerate_declared_source_rows(snapshot, spec,
            expected_identity=context.get('source_rows_identity')), snapshot
    if version.get('source_kind') != 'mda_medcase':
        raise ValueError('record_source_rows_requires_snapshot')
    from app.services.patient_record_runtime_source import snapshot_material
    snapshot, directory = snapshot_material(conn, version)
    if inspected_scope:
        validate_bridge_source_scope(snapshot, version)
    if (snapshot['parse_run_id'] != context['parse_run_id']
            or any(not d['document_id'].startswith(context['structure_id'] + ':') for d in directory['items'])
            or any(u['source']['locator']['manifest_sha256'] != context['manifest_ref'] for u in snapshot['units'])):
        raise ValueError('record_source_rows_identity_changed')
    enumeration = enumerate_source_rows(snapshot, directory, declaration, source_field_projection=source_field_projection)
    if fixed_snapshot is not None:
        from app.services.packet_fixed_calculation import prepare
        fixed = prepare(enumeration, snapshot, fixed_snapshot, checkpoint or (lambda: None))
        enumeration['objects'] = fixed['objects']
        enumeration['objects_after_merge'] = len(fixed['objects'])
        enumeration['fixed_calculation'] = fixed
    return enumeration, snapshot
