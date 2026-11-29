"""Private patient-record upload versions and lifecycle API (M1.2/M1.5)."""
from __future__ import annotations

import hashlib
import json
import math
import uuid
from pathlib import Path
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db, require_role
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.core.config import get_settings
from app.core.private_file_sources import PATIENT_RECORD_UPLOAD, patient_source_pair
from app.core.storage import FileResolverError, StorageKeyError, require_local_path
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import patient_record_identity as identity
from app.services import patient_record_versions as versioning
from app.services.upload_service import UPLOAD_CHUNK_SIZE, save_uploaded_files


from app.services.patient_record_access import (
    version as _version, encounter as _encounter, parse_binding as _parse_binding,
    manage_version as _manage_version, manage_encounter as _manage_encounter,
    read_where as _read_where, can_manage,
    page_view as _page_view, page_content as _page_content_data,
)


router = APIRouter(prefix="/patient-records", tags=["patient-records"])
SOURCE_CHANNEL = PATIENT_RECORD_UPLOAD
PRIVATE_HEADERS = {"Cache-Control": "private, no-store"}


def _reader(response: Response, user: CurrentUser = Depends(require_role("viewer"))) -> CurrentUser:
    if user.access_profile == "chat_first":
        raise HTTPException(403, "patient records are unavailable for chat_first")
    response.headers["Cache-Control"] = "private, no-store"
    return user


def _writer(user: CurrentUser = Depends(_reader)) -> CurrentUser:
    if user.role not in {"member", "admin"}:
        raise HTTPException(403, "requires member role")
    return user


def _scope(user: CurrentUser, uploaded_by: str | None) -> str | None:
    if uploaded_by and not user.is_admin and uploaded_by != user.user_id:
        raise HTTPException(403, "uploader filter requires administrator")
    return uploaded_by








def _version_view(row: dict, *, page_count: int | None = None, conn=None, default_id=None, list_view=False) -> dict:
    result = {
        "version_id": row["version_id"], "encounter_id": row["encounter_id"],
        "document_id": row["document_id"], "uploaded_by": row["uploaded_by"],
        "uploader_name": row.get("uploader_name"),
        "upload_sequence": row["upload_sequence"], "original_name": row.get("original_name"),
        "file_size_bytes": row.get("file_size_bytes"), "file_sha256": row["file_sha256"],
        "created_at": row["created_at"], "status": row["status"],
        "voided": row["status"] == "voided", "revision": row["revision"],
        "parse_run_id": row.get("parse_run_id"),
        "processing_status": "awaiting_identity_confirmation" if row["encounter_id"] is None else "received",
    }
    result['source_kind'] = row.get('source_kind','pdf')
    if result['source_kind']=='mda_medcase':
        meta=row['source_metadata_json']
        result.update(page_count=None, is_readable=False, read_at=meta['source']['source_read_completed_at'],
                      processing_mode=meta['processing_mode'],
                      source_record_number=meta['source'].get('mc_code'))
    if 'layer2_readable' in row:
        result['is_readable'] = bool(row['layer2_readable'])
    if conn is not None and list_view:
        # The centre reads readiness and unbound/voided upload metadata, not progress.
        if row['encounter_id']:
            result['resolved_encounter_id'] = versioning.resolve(conn, row['encounter_id'])
        result['is_valid'] = row['status'] == 'active'
        result['processing'] = versioning.list_processing_view(conn, row)
        result['processing_status'] = result['processing']['recognition']['status']
        if result['source_kind'] == 'mda_medcase':
            result['is_readable'] = result['processing']['recognition'].get('is_readable', False)
        return result
    if conn is not None:
        if row['encounter_id']:
            resolved = versioning.resolve(conn, row['encounter_id'])
            if default_id is None:
                default_id = versioning.selection(versioning.versions(conn, resolved, row['uploaded_by']))['default_readable_version_id']
            result['resolved_encounter_id'] = resolved
        result['is_default'] = row['version_id'] == default_id
        result['is_valid'] = row['status'] == 'active'
        result['processing'] = versioning.processing_view(conn, row)
        result['processing_status'] = result['processing']['recognition']['status']
        if row.get('source_kind')=='mda_medcase':
            result['is_readable']=result['processing']['recognition'].get('is_readable',False)
        if row["encounter_id"]:
            result["identifier_summary"] = identity.identifier_summary(conn, version_id=row["version_id"])
        else:
            result["identity_candidates"] = identity.identity_state(conn, row["version_id"])
    if page_count is not None:
        result["page_count"] = page_count
    return result


def _path(row: dict) -> Path:
    try:
        path = require_local_path(row)
    except (FileNotFoundError, FileResolverError, StorageKeyError, ValueError) as exc:
        raise HTTPException(404, "PATIENT_RECORD_ORIGINAL_MISSING") from exc
    if not path.is_file():
        raise HTTPException(404, "PATIENT_RECORD_ORIGINAL_MISSING")
    return path


def _require_pdf(row):
    if row.get('source_kind','pdf')!='pdf':
        raise HTTPException(422,'PATIENT_RECORD_SOURCE_UNSUPPORTED')


def _page_count(path: Path) -> int:
    import fitz

    try:
        with fitz.open(str(path)) as pdf:
            if not pdf.is_pdf or len(pdf) < 1:
                raise ValueError("invalid PDF")
            return len(pdf)
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(422, "INVALID_PDF") from exc


def _encounter_view(conn, row: dict, *, list_view=False, visit_date_versions=None) -> dict:
    resolved = versioning.resolve(conn, row['encounter_id'])
    target = fetch_one(conn, 'SELECT * FROM encounters WHERE encounter_id=%s', (resolved,))
    if not target or target['uploaded_by'] != row['uploaded_by']:
        raise HTTPException(409, 'ENCOUNTER_OWNER_CONFLICT')
    rows = versioning.versions(conn, resolved, row['uploaded_by'])
    locations = {'hospital_values': [], 'source_values': []} if list_view else _encounter_location_values(conn, resolved, row['uploaded_by'], header_from=target)
    identifiers = fetch_all(conn, """SELECT identifier_id,identifier_type,raw_value,encounter_id,source_version_id
        FROM encounter_identifiers WHERE encounter_id=ANY(%s) ORDER BY confirmed_at,identifier_id""",
        (versioning.members(conn, resolved),))
    active = sum(v['status'] == 'active' for v in rows)
    selected = versioning.selection(rows)
    default = next((v for v in rows if v['version_id']==selected['default_readable_version_id']), None)
    shown_version = default or next((v for v in reversed(rows) if v['status'] == 'active'), None)
    default_run_ready = False
    if default:
        try:
            if list_view:
                default_run_ready = versioning.list_processing_view(conn, default)['classification']['run_ready']
            else:
                from app.services.patient_record_facts_storage import run_ready
                from app.services.patient_record_processing import bound_run
                default_run_ready = bool(run_ready(conn, default, bound_run(conn, default)))
        except (ValueError, OSError):
            pass
    if (visit_date_versions is not None and default and default.get('source_kind') == 'mda_medcase'
            and not (target['encounter_time'] or '').strip()):
        visit_date_versions[row['encounter_id']] = default
    return {
        'encounter_id': row['encounter_id'], 'resolved_encounter_id': resolved,
        'redirect_required': resolved != row['encounter_id'],
        'uploaded_by': row['uploaded_by'], 'uploader_name': row.get('uploader_name'),
        'hospital': target['hospital'] or next(iter(locations['hospital_values']), None),
        'source': target['source'] or next(iter(locations['source_values']), None),
        **locations,
        'identifier_summary': identifiers, 'display_summary': target['display_summary'],
        'encounter_time': target['encounter_time'], 'created_at': row['created_at'],
        'revision': row['revision'], 'resolved_revision': target['revision'],
        **selected, 'default_run_ready': default_run_ready,
        'default_empty_source': bool((shown_version or {}).get('empty_source')),
        'version_count': len(rows), 'active_version_count': active,
        'voided_version_count': len(rows)-active, 'voided': active == 0,
    }


def _project_picker_visit_dates(conn, views, versions):
    if not versions:
        return
    from app.services.patient_record_snapshots import version_visit_date
    for view in views:
        if (version := versions.get(view['encounter_id'])) is not None:
            view['default_visit_date'] = version_visit_date(conn, version)


def _encounter_location_values(conn, encounter_id: str, owner: str, *, header_from=None) -> dict:
    """Read confirmed locations from active versions across the merge family."""
    result = {'hospital_values': [], 'source_values': []}
    imported_codes = set()
    independently_confirmed = {key: set() for key in result}
    fallback_codes = set()
    fallback_confirmed = {key: set() for key in result}
    confirmations = versioning.confirmations(conn, encounter_id, owner,
                                              include_voided_initial=header_from is not None)
    for confirmation in confirmations:
        is_fallback = confirmation['version_status'] == 'voided'
        codes = fallback_codes if is_fallback else imported_codes
        independent = fallback_confirmed if is_fallback else independently_confirmed
        for value in json.loads(confirmation['confirmed_values_json']):
            key = f"{value['field']}_values"
            if key not in result:
                continue
            text = value['value'].strip()
            if not text:
                continue
            if not is_fallback and text not in result[key]:
                result[key].append(text)
            if header_from is None:
                continue
            source_ref = value.get('source_ref') or {}
            locator = source_ref.get('locator') or {}
            if (source_ref.get('source') == 'mda_medcase' and locator.get('json_pointer') == '/info/instid'
                    and not value.get('manual')):
                codes.add(text)
            elif value.get('manual') or source_ref:
                independent[key].add(text)
    if header_from is not None:
        # A fallback copy of an imported code carries no independent provenance.
        all_imported_codes = imported_codes | fallback_codes
        visible = {}
        for field in ('hospital', 'source'):
            key = f'{field}_values'
            if result[key]:
                visible[field] = [text for text in result[key] if
                                  text not in imported_codes or text in independently_confirmed[key]]
            else:
                text = (header_from.get(field) or '').strip()
                visible[field] = [text] if text and (text in fallback_confirmed[key] or
                                                    text not in all_imported_codes) else []
        hospitals = visible['hospital']
        sources = [text for text in visible['source'] if text not in hospitals]
        result['header_location'] = ' / '.join(filter(None, ('、'.join(hospitals), '、'.join(sources))))
    return result


@router.post("/uploads")
def upload_record(
    file: UploadFile = File(...),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    key = idempotency_key.strip()
    if not key or len(key) > 200:
        raise HTTPException(422, "INVALID_IDEMPOTENCY_KEY")
    if Path(file.filename or "").suffix.lower() != ".pdf":
        raise HTTPException(422, "PDF_REQUIRED")
    # Transaction-scoped lock serializes retries before either request writes a file.
    digest = hashlib.sha256((user.user_id + "\0" + key).encode()).digest()
    lock_id = int.from_bytes(digest[:8], "big", signed=True)
    execute(conn, "SELECT pg_advisory_xact_lock(%s)", (lock_id,))
    existing = fetch_one(conn, "SELECT version_id,file_sha256 FROM encounter_versions "
                         "WHERE uploaded_by=%s AND idempotency_key=%s", (user.user_id, key))
    if existing:
        sha = hashlib.sha256()
        size = 0
        while chunk := file.file.read(UPLOAD_CHUNK_SIZE):
            size += len(chunk)
            if size > get_settings().patient_record_max_file_size_bytes:
                raise HTTPException(413, "FILE_TOO_LARGE")
            sha.update(chunk)
        if sha.hexdigest() != existing["file_sha256"]:
            raise HTTPException(409, "IDEMPOTENCY_KEY_REUSED")
        row = _version(conn, existing["version_id"], user)
        return ok({**_version_view(row, conn=conn, page_count=_page_count(_path(row))),
                   "idempotency_key": key})

    saved_path: Path | None = None
    try:
        result = save_uploaded_files(
            conn, files=[file], user_id=user.user_id, owner_user_id=user.user_id,
            visibility_scope="user", source_channel=SOURCE_CHANNEL, skip_dedup=False,
            check_extension=True,
        )
        file_row = result.uploaded[0]
        saved_path = require_local_path(file_row)
        page_count = _page_count(saved_path)
        document_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(conn, "INSERT INTO documents(document_id,owner_kind,created_by,created_at) "
                "VALUES(%s,'encounter',%s,%s)", (document_id, user.user_id, now))
        execute(conn, """INSERT INTO encounter_versions(
            version_id, encounter_id, document_id, file_id, file_sha256,
            uploaded_by, upload_sequence, idempotency_key, status, revision, created_at)
            VALUES(%s,NULL,%s,%s,%s,%s,1,%s,'active',1,%s)""",
            (version_id, document_id, file_row["file_id"], file_row["file_sha256"],
             user.user_id, key, now))
        identity.schedule_identity(conn, version_id)
        from app.services.patient_record_processing import schedule_parse
        schedule_parse(conn, version_id, page_count)
        conn.commit()
    except ValueError as exc:
        conn.rollback()
        if saved_path is not None:
            saved_path.unlink(missing_ok=True)
        message = str(exc)
        if message.startswith("FILE_TOO_LARGE:"):
            raise HTTPException(413, "FILE_TOO_LARGE") from exc
        raise HTTPException(422, message) from exc
    except Exception:
        conn.rollback()
        if saved_path is not None:
            saved_path.unlink(missing_ok=True)
        raise
    row = _version(conn, version_id, user)
    return ok({**_version_view(row, conn=conn, page_count=page_count), "idempotency_key": key})


@router.get("/versions")
def list_versions(
    status: Literal["active", "voided"] = "active", uploaded_by: str | None = None,
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    user: CurrentUser = Depends(_reader), conn=Depends(get_db),
):
    owner = _scope(user, uploaded_by)
    where = "v.status=%s AND d.owner_kind='encounter' AND " + patient_source_pair()
    acl, acl_params = _read_where(user_id=user.user_id, role=user.role, table_alias="v")
    where += " AND " + acl
    params: list = [status, *acl_params]
    if owner:
        where += " AND v.uploaded_by=%s"
        params.append(owner)
    total = fetch_one(conn, "SELECT count(*) AS n FROM encounter_versions v JOIN documents d "
                      "ON d.document_id=v.document_id JOIN files f ON f.file_id=v.file_id WHERE " + where,
                      tuple(params))["n"]
    rows = fetch_all(conn, "SELECT v.*,f.original_name,f.file_size_bytes,f.stored_path,f.storage_backend,f.storage_key,"
                     "COALESCE(NULLIF(uploader.display_name,''),uploader.username,v.uploaded_by) AS uploader_name FROM encounter_versions v "
                     "JOIN documents d ON d.document_id=v.document_id JOIN files f ON f.file_id=v.file_id "
                     "LEFT JOIN users uploader ON uploader.user_id=v.uploaded_by WHERE "
                     + where + " ORDER BY v.created_at DESC,v.version_id DESC LIMIT %s OFFSET %s",
                     tuple(params + [limit, offset]))
    return ok({"items": [_version_view(row, conn=conn, list_view=True) for row in rows], "total": total})


@router.get("/versions/{version_id}")
def get_version(version_id: str, user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services.patient_record_visit_summary import for_versions

    row = _version(conn, version_id, user)
    view = _version_view(row, conn=conn, page_count=_page_count(_path(row)) if row.get("source_kind","pdf")=="pdf" else None)
    view['visit_summary'] = for_versions(conn, [version_id]).get(version_id, {})
    return ok(view)


@router.get("/versions/{version_id}/original")
def download_original(version_id: str, user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    row = _version(conn, version_id, user)
    headers = {**PRIVATE_HEADERS, "X-Patient-Record-Voided": str(row["status"] == "voided").lower()}
    if row.get('source_kind')=='mda_medcase':
        if not user.is_admin:
            raise HTTPException(403, 'PATIENT_RECORD_ORIGINAL_ADMIN_ONLY')
        from app.services.patient_record_snapshots import read_original
        try: read_original(row)
        except (OSError,ValueError): raise HTTPException(409,'SNAPSHOT_ORIGINAL_CORRUPT')
    return FileResponse(_path(row), media_type="application/json" if row.get('source_kind')=='mda_medcase' else "application/pdf", filename=row["original_name"],
                        headers=headers)


@router.get("/versions/{version_id}/pages/{page_no}.png")
def render_page(version_id: str, page_no: int, user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    row = _version(conn, version_id, user)
    _require_pdf(row)
    if page_no < 1:
        raise HTTPException(404, "PAGE_NOT_FOUND")
    import fitz

    try:
        with fitz.open(str(_path(row))) as pdf:
            if page_no > len(pdf):
                raise HTTPException(404, "PAGE_NOT_FOUND")
            payload = pdf[page_no - 1].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False).tobytes("png")
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(422, "INVALID_PDF") from exc
    return Response(payload, media_type="image/png", headers={
        **PRIVATE_HEADERS, "X-Patient-Record-Voided": str(row["status"] == "voided").lower()})


@router.get("/encounters")
def list_encounters(
    status: Literal["active", "voided"] = "active", uploaded_by: str | None = None,
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    q: str = Query('', max_length=200),
    number_type: Literal['medical_record_no'] | None = None,
    encounter_time_from: date | None = None, encounter_time_to: date | None = None,
    ready_only: bool = False, skill_id: str | None = None,
    ran: Literal['yes', 'no'] | None = None, ids_only: bool = False,
    user: CurrentUser = Depends(_reader), conn=Depends(get_db),
):
    if ran and not skill_id:
        raise HTTPException(422, 'SKILL_ID_REQUIRED_FOR_RAN')
    if encounter_time_from and encounter_time_to and encounter_time_from > encounter_time_to:
        raise HTTPException(422, 'ENCOUNTER_TIME_RANGE_INVALID')
    owner = _scope(user, uploaded_by)
    where = "EXISTS" if status == "active" else "NOT EXISTS"
    condition = f"""NOT EXISTS (SELECT 1 FROM encounter_merges m WHERE m.source_encounter_id=e.encounter_id)
        AND {where} (WITH RECURSIVE family(encounter_id) AS (
            SELECT e.encounter_id UNION SELECT m.source_encounter_id FROM encounter_merges m
            JOIN family f ON m.target_encounter_id=f.encounter_id)
            SELECT 1 FROM encounter_versions v WHERE v.encounter_id IN (SELECT encounter_id FROM family)
            AND v.uploaded_by=e.uploaded_by AND v.status='active')"""
    acl, params = _read_where(user_id=user.user_id, role=user.role, table_alias="e")
    condition += " AND " + acl
    if owner:
        condition += " AND e.uploaded_by=%s"
        params.append(owner)
    if q.strip():
        literal = '%' + q.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        condition += """ AND EXISTS (
            WITH RECURSIVE family(encounter_id) AS (SELECT e.encounter_id UNION
                SELECT m.source_encounter_id FROM encounter_merges m JOIN family f ON m.target_encounter_id=f.encounter_id)
            SELECT 1 FROM encounter_identifiers i WHERE i.encounter_id IN (SELECT encounter_id FROM family)
            AND i.raw_value ILIKE %s AND """
        params.append(literal)
        if number_type:
            condition += 'i.identifier_type=%s)'
            params.append(number_type)
        else:
            condition += "i.identifier_type IN ('medical_record_no','inpatient_no','outpatient_no'))"
    filter_by_visit_date = bool(skill_id and (encounter_time_from or encounter_time_to))
    if (encounter_time_from or encounter_time_to) and not filter_by_visit_date:
        # Text dates include ISO dates and historical Chinese dates. Validate the
        # calendar before make_date: malformed dates must miss, never abort a list.
        normalized_date = """(SELECT CASE
            WHEN p[1]::int BETWEEN 1 AND 9999 AND p[2]::int BETWEEN 1 AND 12 THEN
                CASE WHEN p[3]::int BETWEEN 1 AND EXTRACT(DAY FROM
                    (make_date(p[1]::int,p[2]::int,1) + INTERVAL '1 month - 1 day'))
                    THEN make_date(p[1]::int,p[2]::int,p[3]::int) END
            END FROM regexp_match(
                replace(replace(replace(btrim(e.encounter_time),'年','-'),'月','-'),'日',''),
                '^([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})$') AS p)"""
        for operator, value in (('>=', encounter_time_from), ('<=', encounter_time_to)):
            if value:
                condition += f" AND {normalized_date} {operator} %s::date"
                params.append(value.isoformat())
    extended = bool(ready_only or skill_id or ids_only)
    if not extended:
        total = fetch_one(conn, "SELECT count(*) AS n FROM encounters e WHERE " + condition, tuple(params))["n"]
        rows = fetch_all(conn, "SELECT e.*,COALESCE(NULLIF(uploader.display_name,''),uploader.username,e.uploaded_by) AS uploader_name "
                         "FROM encounters e LEFT JOIN users uploader ON uploader.user_id=e.uploaded_by WHERE " + condition +
                         " ORDER BY e.created_at DESC,e.encounter_id DESC LIMIT %s OFFSET %s",
                         tuple(params + [limit, offset]))
        items = [_encounter_view(conn, row, list_view=True) for row in rows]
        _project_browse_summaries(conn, items)
        return ok({"items": items, "total": total})
    # Readiness uses the same projection as the record centre.
    # Apply them before paging/capping, otherwise “all” silently misses records.
    rows = fetch_all(conn, "SELECT e.*,COALESCE(NULLIF(uploader.display_name,''),uploader.username,e.uploaded_by) AS uploader_name "
                         "FROM encounters e LEFT JOIN users uploader ON uploader.user_id=e.uploaded_by WHERE " + condition +
                     " ORDER BY e.created_at DESC,e.encounter_id DESC", tuple(params))
    visit_date_versions = {} if skill_id and (not ids_only or filter_by_visit_date) else None
    views = [_encounter_view(conn, row, list_view=True, visit_date_versions=visit_date_versions) for row in rows]
    if filter_by_visit_date:
        from app.services.patient_record_snapshots import visit_calendar_date
        _project_picker_visit_dates(conn, views, visit_date_versions)
        def is_in_visit_range(view):
            confirmed = (view.get('encounter_time') or '').strip()
            day = visit_calendar_date(confirmed or view.get('default_visit_date'))
            return day is not None and (not encounter_time_from or day >= encounter_time_from) and (
                not encounter_time_to or day <= encounter_time_to)
        views = [view for view in views if is_in_visit_range(view)]
    if ran:
        from app.services.patient_record_run_access import latest_encounter_runs
        membership = latest_encounter_runs(conn, [view['encounter_id'] for view in views],
            skill_id=skill_id, user_id=user.user_id, include_reports=False)
        for view in views:
            view['latest_skill_run'] = membership.get(view['encounter_id'])
    result = _select_encounters(views, ready_only=ready_only, ran=ran,
                                ids_only=ids_only, limit=limit, offset=offset)
    # Filters/counts need existence only. Decode saved reports for the visible page,
    # never for every matching encounter (or for an ids-only selection).
    if skill_id and not ids_only:
        if not filter_by_visit_date:
            _project_picker_visit_dates(conn, result['items'], visit_date_versions)
        from app.services.patient_record_run_access import latest_encounter_runs
        latest_runs = latest_encounter_runs(conn, [view['encounter_id'] for view in result['items']],
                                            skill_id=skill_id, user_id=user.user_id)
        for view in result['items']:
            latest_run = latest_runs.get(view['encounter_id'])
            if latest_run:
                _present_encounter_run(latest_run)
            view['latest_skill_run'] = latest_run
    result['organizing_count'] = sum(not view['default_run_ready'] for view in views)
    if not ids_only:
        _project_browse_summaries(conn, result['items'])
    return ok(result)


def _project_browse_summaries(conn, items):
    from app.services.patient_record_visit_summary import for_versions

    summaries = for_versions(conn, [item.get('default_readable_version_id') for item in items])
    for item in items:
        item.update(display_summary=None, hospital=None, source=None, hospital_values=[], source_values=[],
                    visit_summary=summaries.get(item.get('default_readable_version_id'), {}))
        item['identifier_summary'] = [
            value for value in item.get('identifier_summary', [])
            if value['identifier_type'] in {'medical_record_no', 'inpatient_no', 'outpatient_no'}
        ]


@router.get("/encounters/{encounter_id}")
def get_encounter(encounter_id: str, user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    row = _encounter(conn, encounter_id, user)
    return ok(_encounter_view(conn, row))


@router.get("/encounters/{encounter_id}/versions")
def encounter_versions(
    encounter_id: str, status: Literal["active", "voided"] | None = None,
    user: CurrentUser = Depends(_reader), conn=Depends(get_db),
):
    encounter = _encounter(conn, encounter_id, user)
    resolved = versioning.resolve(conn, encounter_id)
    rows = versioning.versions(conn, resolved, encounter['uploaded_by'])
    default = versioning.selection(rows)['default_readable_version_id']
    rows = [r for r in rows if status is None or r['status'] == status]
    from app.services.patient_record_snapshots import version_visit_date
    from app.services.patient_record_visit_summary import for_versions

    summaries = for_versions(conn, [row['version_id'] for row in rows])
    items = [_version_view(row, conn=conn, default_id=default) for row in rows]
    for item, row in zip(items, rows):
        item['visit_summary'] = summaries.get(row['version_id'], {})
        if row.get('source_kind') == 'mda_medcase' and row['status'] == 'active':
            item['visit_date'] = version_visit_date(conn, row)
    return ok({'items': items,
               'total': len(rows), 'resolved_encounter_id': resolved})


@router.get('/encounters/{encounter_id}/read-version')
def resolve_read_version(encounter_id: str, version_id: str | None = None,
                         user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    encounter = _encounter(conn, encounter_id, user)
    resolved = versioning.resolve(conn, encounter_id)
    rows = versioning.versions(conn, resolved, encounter['uploaded_by'])
    selected = version_id or versioning.selection(rows)['default_readable_version_id']
    if not selected:
        raise HTTPException(409, 'NO_READABLE_VERSION')
    if selected not in {r['version_id'] for r in rows}:
        raise HTTPException(404, 'PATIENT_RECORD_VERSION_NOT_FOUND')
    row = _version(conn, selected, user)
    return ok({'encounter_id': encounter_id, 'resolved_encounter_id': resolved,
               'redirect_required': resolved != encounter_id, 'version_id': row['version_id'],
               'voided': row['status'] == 'voided',
               'content_base_url': f'/api/v1/patient-records/versions/{selected}'})


@router.get('/encounters/{encounter_id}/runs')
def encounter_runs(encounter_id: str, version_id: str | None = None, skill_id: str | None = None,
                   latest: bool = False,
                   limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                   user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    """Runs on this record; latest=true gives each skill's newest run with how many runs it has."""
    from app.services.patient_record_run_access import formal_bound_runs_where
    encounter = _encounter(conn, encounter_id, user)
    family = versioning.members(conn, versioning.resolve(conn, encounter_id))
    formal, params = formal_bound_runs_where(user_id=user.user_id, conn=conn)
    condition = f"b.encounter_id=ANY(%s) AND {formal}"
    params = [family, *params]
    if version_id:
        version = _version(conn, version_id, user)
        if version['encounter_id'] not in family:
            raise HTTPException(404, 'PATIENT_RECORD_VERSION_NOT_FOUND')
        condition += ' AND b.version_id=%s'
        params.append(version_id)
    if skill_id:
        condition += ' AND gr.skill_id=%s'
        params.append(skill_id)
    base = '''FROM encounter_run_bindings b JOIN general_runs gr ON gr.run_id=b.run_id
        JOIN encounter_versions v ON v.version_id=b.version_id
        JOIN skill_versions sv ON sv.skill_version_id=gr.skill_version_id
        JOIN skills s ON s.skill_id=gr.skill_id'''
    from app.services.skill_run_router_service import RUN_CONCLUSION_SQL
    columns = f'''gr.run_id,gr.status,gr.created_at,gr.ended_at,gr.cancel_requested_at,
        gr.skill_id,gr.skill_version_id,s.skill_name,sv.version_label,
        b.encounter_id,b.version_id,v.upload_sequence,v.status AS record_version_status,gr.output_object_json,gr.options_json,gr.skill_version_snapshot_json,
        ({RUN_CONCLUSION_SQL}) AS conclusion'''
    if latest:
        # Newest run per skill, paged by skill; the rest stays behind "历史 N 次".
        ranked = f'''SELECT {columns}, count(*) OVER (PARTITION BY gr.skill_id) AS history_count,
            row_number() OVER (PARTITION BY gr.skill_id ORDER BY gr.created_at DESC, gr.run_id DESC) AS rank
            {base} WHERE {condition}'''
        total = fetch_one(conn, f'SELECT count(*) AS n FROM ({ranked}) r WHERE r.rank=1', tuple(params))['n']
        rows = fetch_all(conn, f'''SELECT * FROM ({ranked}) r WHERE r.rank=1
            ORDER BY r.created_at DESC, r.run_id DESC LIMIT %s OFFSET %s''', tuple([*params, limit, offset]))
        for row in rows:
            row.pop('rank', None)
    else:
        total = fetch_one(conn, f'SELECT count(*) AS n {base} WHERE {condition}', tuple(params))['n']
        rows = fetch_all(conn, f'''SELECT {columns}
            {base} WHERE {condition} ORDER BY gr.created_at DESC,gr.run_id DESC LIMIT %s OFFSET %s''',
            tuple([*params, limit, offset]))
    from app.services.published_version_display import published_version_numbers
    from app.services.saved_run_status import read_authorized_run_status_facts
    numbers = published_version_numbers(conn, list({row['skill_id'] for row in rows}))
    facts = read_authorized_run_status_facts(conn, [row['run_id'] for row in rows])
    for row in rows:
        row['published_version_number'] = numbers.get(row['skill_version_id'])
        row['result_status_facts'] = facts.get(row['run_id'])
        _present_encounter_run(row)
    return ok({'items': rows, 'total': total})


def _merge_candidates(conn, row):
    eid, owner = row['encounter_id'], row['uploaded_by']
    if versioning.resolve(conn, eid) != eid:
        raise HTTPException(409, 'ENCOUNTER_ALREADY_MERGED')
    left = versioning.confirmations(conn, eid, owner)
    if not left:
        return {'items': [], 'hints': []}
    targets = fetch_all(conn, """SELECT * FROM encounters e WHERE uploaded_by=%s AND encounter_id<>%s
        AND NOT EXISTS (SELECT 1 FROM encounter_merges m WHERE m.source_encounter_id=e.encounter_id)
        ORDER BY created_at,encounter_id""", (owner, eid))
    items, hints = [], []
    for target in targets:
        match = versioning.match_identity(left, versioning.confirmations(conn, target['encounter_id'], owner))
        if not match['evidence']:
            continue
        locations = _encounter_location_values(conn, target['encounter_id'], owner)
        entry = {'encounter_id': target['encounter_id'], 'revision': target['revision'],
                 'source_revision': row['revision'],
                 'hospital': target['hospital'] or next(iter(locations['hospital_values']), None),
                 'source': target['source'] or next(iter(locations['source_values']), None),
                 **locations, 'display_summary': target['display_summary'], **match}
        (items if match['can_merge'] else hints).append(entry)
    return {'items': items, 'hints': hints}


@router.get('/encounters/{encounter_id}/merge-candidates')
def merge_candidates(encounter_id: str, user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    return ok(_merge_candidates(conn, _manage_encounter(conn, encounter_id, user)))


class MergeBody(BaseModel):
    target_encounter_id: str = Field(min_length=1)
    source_revision: int = Field(ge=1)
    target_revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)


@router.post('/encounters/{encounter_id}/merge')
def merge_encounters(encounter_id: str, body: MergeBody,
                     user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    # Authorize both IDs before returning identity/revision information.
    source = _manage_encounter(conn, encounter_id, user)
    target = _manage_encounter(conn, body.target_encounter_id, user)
    if source['uploaded_by'] != target['uploaded_by']:
        raise HTTPException(409, 'ENCOUNTER_OWNER_CONFLICT')
    if not body.reason.strip():
        raise HTTPException(422, 'MERGE_REASON_REQUIRED')
    versioning.lock_owner(conn, source['uploaded_by'])
    locked = {eid: _manage_encounter(conn, eid, user, lock=True)
              for eid in sorted({encounter_id, body.target_encounter_id})}
    source, target = locked[encounter_id], locked[body.target_encounter_id]
    if source['uploaded_by'] != target['uploaded_by']:
        raise HTTPException(409, 'ENCOUNTER_OWNER_CONFLICT')
    if source['revision'] != body.source_revision or target['revision'] != body.target_revision:
        raise HTTPException(409, 'REVISION_CONFLICT')
    if encounter_id == body.target_encounter_id or versioning.resolve(conn, encounter_id) != encounter_id or versioning.resolve(conn, body.target_encounter_id) != body.target_encounter_id:
        raise HTTPException(409, 'ENCOUNTER_MERGE_CYCLE_OR_ALREADY_MERGED')
    match = versioning.match_identity(versioning.confirmations(conn, encounter_id, source['uploaded_by']),
                                     versioning.confirmations(conn, body.target_encounter_id, target['uploaded_by']))
    if not match['can_merge']:
        raise HTTPException(409, 'ENCOUNTER_IDENTITY_OR_STATUS_CONFLICT')
    merge_id, now = str(uuid.uuid4()), utc_now_iso()
    execute(conn, """INSERT INTO encounter_merges(merge_id,source_encounter_id,target_encounter_id,
        confirmed_by,reason,source_revision,target_revision,confirmation_basis_json,created_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (merge_id, encounter_id, body.target_encounter_id, user.user_id, body.reason.strip(),
         body.source_revision, body.target_revision, json.dumps(match, ensure_ascii=False), now))
    execute(conn, 'UPDATE encounters SET revision=revision+1 WHERE encounter_id=ANY(%s)',
            ([encounter_id, body.target_encounter_id],))
    return ok({'merge_id': merge_id, 'source_encounter_id': encounter_id,
               'target_encounter_id': body.target_encounter_id, 'created_at': now,
               'source_revision': source['revision']+1, 'target_revision': target['revision']+1,
               'target': _encounter_view(conn, _manage_encounter(conn, body.target_encounter_id, user))})


class RevisionBody(BaseModel):
    revision: int = Field(ge=1)


def _record_event(conn, *, encounter_id: str | None, version_id: str | None,
                  affected: list[str], action: str, actor_id: str, before: dict, after: dict):
    execute(conn, """INSERT INTO encounter_lifecycle_events(
        event_id,encounter_id,target_version_id,affected_version_ids_json,action,
        actor_id,created_at,before_state_json,after_state_json)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (str(uuid.uuid4()), encounter_id, version_id, json.dumps(affected), action,
         actor_id, utc_now_iso(), json.dumps(before), json.dumps(after)))


def _refresh_pointers(conn, encounter_id: str):
    versioning.refresh_local(conn, encounter_id)
    root = versioning.resolve(conn, encounter_id)
    if root != encounter_id:
        execute(conn, 'UPDATE encounters SET revision=revision+1 WHERE encounter_id=%s', (root,))


def _set_version_status(conn, version_id: str, body: RevisionBody, user: CurrentUser, action: str):
    # Lock the parent before the child, matching whole-encounter operations.
    initial = _manage_version(conn, version_id, user)
    if initial["encounter_id"]:
        encounter = _manage_encounter(conn, initial["encounter_id"], user, lock=True)
        if encounter["uploaded_by"] != initial["uploaded_by"]:
            raise HTTPException(409, "ENCOUNTER_OWNER_CONFLICT")
    row = _manage_version(conn, version_id, user, lock=True)
    if row["encounter_id"] != initial["encounter_id"]:
        raise HTTPException(409, "ENCOUNTER_CHANGED")
    if row["revision"] != body.revision:
        raise HTTPException(409, "REVISION_CONFLICT")
    target = "voided" if action == "void" else "active"
    if row["status"] == target:
        raise HTTPException(409, "STATUS_UNCHANGED")
    execute(conn, "UPDATE encounter_versions SET status=%s,revision=revision+1 WHERE version_id=%s",
            (target, version_id))
    if row["encounter_id"]:
        _refresh_pointers(conn, row["encounter_id"])
    _record_event(conn, encounter_id=row["encounter_id"], version_id=version_id,
                  affected=[version_id], action=action, actor_id=user.user_id,
                  before={version_id: {"status": row["status"], "revision": row["revision"]}},
                  after={version_id: {"status": target, "revision": row["revision"] + 1}})
    # State, pointers and audit are atomic. Commit before building the response;
    # lifecycle writes never depend on processing or artifact recomputation.
    conn.commit()
    result=_version_view({**row, 'status':target, 'revision':row['revision']+1})
    result['is_valid']=target=='active'
    return ok(result)


@router.post("/versions/{version_id}/void")
def void_version(version_id: str, body: RevisionBody, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return _set_version_status(conn, version_id, body, user, "void")


@router.post("/versions/{version_id}/restore")
def restore_version(version_id: str, body: RevisionBody, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return _set_version_status(conn, version_id, body, user, "restore")


@router.post("/encounters/{encounter_id}/void")
def void_encounter(encounter_id: str, body: RevisionBody, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    row = _manage_encounter(conn, encounter_id, user, lock=True)
    if row["revision"] != body.revision:
        raise HTTPException(409, "REVISION_CONFLICT")
    if versioning.resolve(conn, encounter_id) != encounter_id:
        raise HTTPException(409, 'ENCOUNTER_ALREADY_MERGED')
    member_ids = versioning.members(conn, encounter_id)
    versions = fetch_all(conn, """SELECT version_id,status,revision FROM encounter_versions
        WHERE encounter_id=ANY(%s) AND uploaded_by=%s AND status='active'
        ORDER BY encounter_id,upload_sequence FOR UPDATE""", (member_ids, row['uploaded_by']))
    if not versions:
        raise HTTPException(409, "NO_ACTIVE_VERSIONS")
    ids = [v["version_id"] for v in versions]
    execute(conn, "UPDATE encounter_versions SET status='voided',revision=revision+1 "
            "WHERE encounter_id=ANY(%s) AND uploaded_by=%s AND status='active'",
            (member_ids, row['uploaded_by']))
    for member_id in member_ids:
        versioning.refresh_local(conn, member_id)
    _record_event(conn, encounter_id=encounter_id, version_id=None, affected=ids,
                  action="void", actor_id=user.user_id,
                  before={v["version_id"]: {"status": v["status"], "revision": v["revision"]} for v in versions},
                  after={v["version_id"]: {"status": "voided", "revision": v["revision"] + 1} for v in versions})
    return ok(_encounter_view(conn, _manage_encounter(conn, encounter_id, user)))


@router.get('/versions/{version_id}/identity-candidates')
def identity_candidates(version_id: str, user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    row = _manage_version(conn, version_id, user)
    return ok({**identity.identity_state(conn, version_id), 'revision': row['revision'],
               'config': identity.identity_config(conn)})


@router.post('/versions/{version_id}/identity-matches')
def identity_matches(version_id: str, body: identity.ConfirmationBody,
                     user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    row = _manage_version(conn, version_id, user)
    if row['status'] != 'active' or row['revision'] != body.revision:
        raise HTTPException(409, 'REVISION_OR_STATUS_CONFLICT')
    config = identity.identity_config(conn)
    return ok({'items': identity.matching_encounters(conn, row['uploaded_by'], body.values, config),
               'config_version': config['config_version']})


@router.post('/versions/{version_id}/identity-confirmation')
def confirm_identity(version_id: str, body: identity.ConfirmationBody,
                     user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    initial = _manage_version(conn, version_id, user)
    versioning.lock_owner(conn, initial['uploaded_by'])
    # Parent first, as in lifecycle writes. The lock serializes version numbering,
    # append/void races and target revision checks.
    target = None
    if body.action == 'append':
        if not body.encounter_id or body.encounter_revision is None:
            raise HTTPException(422, 'TARGET_AND_REVISION_REQUIRED')
        target = _manage_encounter(conn, body.encounter_id, user, lock=True)
        if versioning.resolve(conn, body.encounter_id) != body.encounter_id:
            raise HTTPException(409, 'ENCOUNTER_ALREADY_MERGED')
        if target['uploaded_by'] != initial['uploaded_by']:
            raise HTTPException(409, 'ENCOUNTER_OWNER_CONFLICT')
        active = any(v['status'] == 'active' for v in versioning.versions(conn, target['encounter_id'], target['uploaded_by']))
        if not active or target['revision'] != body.encounter_revision:
            raise HTTPException(409, 'TARGET_REVISION_OR_STATUS_CONFLICT')
    elif body.encounter_id or body.encounter_revision is not None:
        raise HTTPException(422, 'NEW_ENCOUNTER_MUST_NOT_HAVE_TARGET')
    row = _manage_version(conn, version_id, user, lock=True)
    if row['revision'] != body.revision or row['status'] != 'active' or row['encounter_id'] is not None:
        raise HTTPException(409, 'REVISION_OR_IDENTITY_CONFLICT')
    if row.get('source_kind')=='mda_medcase':
        from app.services.patient_record_snapshots import read_original
        try: read_original(row)
        except (OSError,ValueError): raise HTTPException(409,'SNAPSHOT_ORIGINAL_CORRUPT')
    candidates = identity.identity_state(conn, version_id)['candidates']
    by_id = {v['candidate_id']: v for v in candidates}
    confirmed = []
    for value in body.values:
        if not value.value.strip():
            raise HTTPException(422, 'EMPTY_IDENTITY_VALUE')
        candidate = by_id.get(value.candidate_id) if value.candidate_id else None
        if value.candidate_id and (not candidate or candidate['field'] != value.field):
            raise HTTPException(422, 'INVALID_CANDIDATE_REFERENCE')
        modified = not candidate or value.value != candidate['value']
        if modified and not (body.modification_basis or '').strip():
            raise HTTPException(422, 'MODIFICATION_BASIS_REQUIRED')
        confirmed.append({**value.model_dump(), 'manual': modified, 'source_ref': candidate})
    if not any(v.field in identity.NUMBER_FIELDS for v in body.values):
        raise HTTPException(422, 'IDENTIFIER_REQUIRED')
    for field in ('hospital', 'source', 'name', 'admission_date', 'admission_count'):
        if len({v.value for v in body.values if v.field == field}) > 1:
            raise HTTPException(422, 'SELECT_ONE_' + field.upper())
    config = identity.identity_config(conn)
    matches = identity.matching_encounters(conn, row['uploaded_by'], body.values, config)
    if target and not any(m['encounter_id'] == target['encounter_id'] and not m['conflicts']
                          and m['matched_by'] != 'medical_record_no_only' for m in matches):
        raise HTTPException(409, 'ENCOUNTER_IDENTITY_OR_STATUS_CONFLICT')
    values = {v.field: v.value for v in body.values}
    now = utc_now_iso()
    if target:
        eid = target['encounter_id']
        sequence = fetch_one(conn, 'SELECT COALESCE(MAX(upload_sequence),0)+1 AS n FROM encounter_versions WHERE encounter_id=%s', (eid,))['n']
    else:
        eid, sequence = str(uuid.uuid4()), 1
        execute(conn, """INSERT INTO encounters(encounter_id,uploaded_by,hospital,source,display_summary,encounter_time,created_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s)""", (eid, row['uploaded_by'], values.get('hospital'), values.get('source'),
                                            values.get('name'), values.get('admission_date'), now))
    execute(conn, """UPDATE encounter_versions SET encounter_id=%s,upload_sequence=%s,revision=revision+1
        WHERE version_id=%s""", (eid, sequence, version_id))
    for value in confirmed:
        if value['field'] not in identity.NUMBER_FIELDS | {'admission_count', 'admission_date'}:
            continue
        execute(conn, """INSERT INTO encounter_identifiers(identifier_id,encounter_id,identifier_type,raw_value,
            normalized_value,source,source_version_id,source_ref_json,confirmed_by,confirmed_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (str(uuid.uuid4()), eid, value['field'], value['value'], identity.normalize(value['field'], value['value']),
             'manual' if value['manual'] else 'candidate', version_id, json.dumps(value['source_ref'], ensure_ascii=False), user.user_id, now))
    execute(conn, """INSERT INTO encounter_identity_confirmations(confirmation_id,version_id,candidates_json,
        confirmed_values_json,modification_basis,config_version,match_result_json,confirmed_by,confirmed_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (str(uuid.uuid4()), version_id, json.dumps(candidates, ensure_ascii=False), json.dumps(confirmed, ensure_ascii=False),
         body.modification_basis, config['config_version'], json.dumps({'action': body.action, 'selected_encounter_id': eid,
         'suggestions': matches, 'config': config}), user.user_id, now))
    _refresh_pointers(conn, eid)
    return ok(_version_view(_manage_version(conn, version_id, user), conn=conn))


# M2-B: upload-version-bound reads. A supplied run is validated, never substituted.

@router.post('/versions/{version_id}/prerun-refresh')
def prerun_refresh(version_id: str, user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services.patient_record_prerun_refresh import refresh
    selected = _version(conn, version_id, user)
    if selected['status'] != 'active':
        raise HTTPException(409, 'PATIENT_RECORD_VERSION_VOIDED')
    return JSONResponse(ok(refresh(selected, user)), headers=PRIVATE_HEADERS)



@router.get('/versions/{version_id}/progress')
def parse_progress(version_id: str, parse_run_id: str | None = None,
                   user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services import patient_record_processing as processing
    version, run = _parse_binding(conn, version_id, user, parse_run_id)
    try: progress=processing.progress(conn,run)
    except (OSError,ValueError,KeyError):
        if version.get('source_kind')!='mda_medcase': raise
        raise HTTPException(409,'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT')
    return ok({'version_id':version_id, 'voided':version['status']=='voided', **progress})





@router.get('/versions/{version_id}/pages')
def parse_pages(version_id: str, parse_run_id: str | None = None,
                filter: Literal['all','failed','low_confidence'] = 'all',
                limit: int = Query(200,ge=1,le=500), offset: int = Query(0,ge=0),
                user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services import patient_record_processing as processing
    version, run = _parse_binding(conn,version_id,user,parse_run_id)
    _require_pdf(version)
    rows = processing.page_rows(conn,run['parse_run_id'])
    if filter!='all':
        rows = [r for r in rows if r['status']==filter]
    return ok({'version_id':version_id,'parse_run_id':run['parse_run_id'],'voided':version['status']=='voided',
               'items':[_page_view(r) for r in rows[offset:offset+limit]],'total':len(rows)})





@router.get('/versions/{version_id}/pages/{page_no}/content')
def page_content(version_id: str,page_no: int,parse_run_id: str | None = None,
                 view: Literal['reading','all'] = 'reading',
                 user: CurrentUser = Depends(_reader),conn=Depends(get_db)):
    version,run = _parse_binding(conn,version_id,user,parse_run_id)
    _require_pdf(version)
    return ok(_page_content_data(conn, version, run, page_no, view, version_id))


@router.get('/versions/{version_id}/search')
def search_version(version_id: str, q: str = Query(..., min_length=1, max_length=100),
                   page: int = Query(1, ge=1), include_other_text: bool = False,
                   user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services import patient_record_processing as processing
    from app.services import patient_record_structure_storage as structures
    from app.services import patient_record_search as search
    version, run = _parse_binding(conn, version_id, user)
    if version.get('source_kind')=='mda_medcase':
        from app.services.patient_record_access import scan_search
        result=scan_search(conn,version,run,[],[q],strict=True)
        size=20
        return ok({'source_kind':'mda_medcase','version_id':version_id,'query':q,'page':page,'page_size':size,
                   'total':len(result['items']),'items':result['items'][(page-1)*size:page*size],
                   'completeness':result['completeness']})
    _require_pdf(version)
    rows = processing.page_rows(conn, run['parse_run_id'])
    try:
        directory = structures.directory(conn, version, run)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    document_by_unit = {uid: {key: doc[key] for key in ('document_id','document_type','start_page','end_page')}
                        for doc in directory['items'] for uid in doc['unit_ids']}
    from app.services.patient_record_access import scan_search
    result = scan_search(conn, version, run, rows, [q], include_other_text=include_other_text,
                         strict=True, reader=_page_content_data, document_by_unit=document_by_unit)
    matches = [{k:v for k,v in item.items() if k not in {'keyword','representation'}}
               for item in result['items']]
    size = 20
    return ok({'version_id':version_id, 'query':q, 'page':page, 'page_size':size,
               'total':len(matches), 'items':matches[(page-1)*size:page*size],
               'completeness':search.completeness(rows, directory['document_structure'])})


@router.get('/versions/{version_id}/pages/{page_no}/crop.png')
def table_crop(version_id: str, page_no: int, unit_id: str, bbox: str | None = None,
               user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from io import BytesIO
    import fitz
    from PIL import Image
    version, run = _parse_binding(conn, version_id, user)
    _require_pdf(version)
    content = _page_content_data(conn, version, run, page_no)
    unit = next((item for item in content['units'] if item['unit_id']==unit_id
                 and item['page_no']==page_no and item['unit_type']=='table'), None)
    coords = (unit or {}).get('coordinates') or {}
    box = coords.get('visual_bbox')
    geometry = coords.get('geometry') or {}
    if not coords.get('can_highlight') or not isinstance(box, list) or len(box)!=4:
        raise HTTPException(422, 'TABLE_REGION_UNAVAILABLE')
    try:
        x0,y0,x1,y1 = [float(value) for value in box]
        width,height = float(geometry['display_width']),float(geometry['display_height'])
        if not all(math.isfinite(value) for value in (x0,y0,x1,y1,width,height)) or not (
                0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError('out of bounds')
        if bbox is not None and [float(value) for value in bbox.split(',')] != [x0,y0,x1,y1]:
            raise ValueError('not the stored region')
    except (KeyError, ValueError, TypeError):
        raise HTTPException(422, 'TABLE_REGION_UNAVAILABLE')
    with fitz.open(str(_path(version))) as pdf:
        if page_no < 1 or page_no > len(pdf):
            raise HTTPException(404, 'PAGE_NOT_FOUND')
        source_page = pdf[page_no-1]
        if abs(source_page.rect.width-width)>1 or abs(source_page.rect.height-height)>1:
            raise HTTPException(422, 'TABLE_REGION_UNAVAILABLE')
        image = Image.open(BytesIO(source_page.get_pixmap(matrix=fitz.Matrix(2,2), alpha=False).tobytes('png')))
        clipped = image.crop((round(x0*2),round(y0*2),round(x1*2),round(y1*2)))
        output = BytesIO(); clipped.save(output, format='PNG')
    return Response(output.getvalue(), media_type='image/png', headers=PRIVATE_HEADERS)


class RetryPagesBody(BaseModel):
    page_numbers: list[int] = Field(min_length=1,max_length=500)
    parse_run_id: str | None = None


@router.post('/versions/{version_id}/retry')
def retry_parse_pages(version_id: str,body: RetryPagesBody,
                      user: CurrentUser = Depends(_writer),conn=Depends(get_db)):
    from app.services import patient_record_processing as processing
    version,run = _parse_binding(conn,version_id,user,body.parse_run_id,manage=True)
    _require_pdf(version)
    try:
        changed = processing.retry_pages(conn,run['parse_run_id'],sorted(set(body.page_numbers)))
    except ValueError as exc:
        raise HTTPException(404,str(exc)) from exc
    return ok({'version_id':version_id,'parse_run_id':run['parse_run_id'],'scheduled_pages':changed})


@router.get('/versions/{version_id}/documents')
def document_directory(version_id: str, parse_run_id: str | None = None,
                       user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services import patient_record_structure_storage as structures
    version, run = _parse_binding(conn, version_id, user, parse_run_id)
    try:
        result = structures.directory(conn, version, run, include_display=True)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        raise HTTPException(409, 'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT' if version.get('source_kind')=='mda_medcase' else str(exc)) from exc
    return ok({'version_id':version_id, 'parse_run_id':run['parse_run_id'],
               'voided':version['status']=='voided', **result})


@router.get('/versions/{version_id}/documents/{document_id}')
def read_patient_document(version_id: str, document_id: str, parse_run_id: str | None = None,
                          user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services import patient_record_structure_storage as structures
    from app.services.patient_record_reading import public_snapshot_reading
    version, run = _parse_binding(conn, version_id, user, parse_run_id)
    try:
        result = public_snapshot_reading(structures.document_content(conn, version, run, document_id), is_admin=user.is_admin)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (OSError,ValueError,KeyError,TypeError) as exc:
        raise HTTPException(409, 'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT' if version.get('source_kind')=='mda_medcase' else str(exc)) from exc
    return ok({'version_id':version_id, 'parse_run_id':run['parse_run_id'],
               'voided':version['status']=='voided', **result})


@router.get('/versions/{version_id}/facts/summary')
def fact_summary(version_id: str, parse_run_id: str | None = None,
                 user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services import patient_record_facts_storage as facts
    version, run = _parse_binding(conn, version_id, user, parse_run_id)
    try:
        result=facts.summary(conn,version,run)
        if not can_manage(version, user): result['can_organize_narrative']=False
        return ok({'version_id':version_id,'parse_run_id':run['parse_run_id'],
                   'voided':version['status']=='voided',**result})
    except ValueError as exc:
        if version.get('source_kind')=='mda_medcase': raise HTTPException(409,'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT') from exc
        raise


@router.get('/versions/{version_id}/facts')
def read_facts(version_id: str, dimension: str | None = None, page: int = Query(1,ge=1),
               needs_review_only: bool = False, page_size: int = Query(50,ge=1,le=200),
               parse_run_id: str | None = None, user: CurrentUser = Depends(_reader),conn=Depends(get_db)):
    from app.services import patient_record_facts_storage as facts
    from app.services.patient_record_fact_schema import DIMENSIONS
    version, run = _parse_binding(conn, version_id, user, parse_run_id)
    if dimension is not None and dimension not in DIMENSIONS: raise HTTPException(422,'FACT_DIMENSION_INVALID')
    from app.services.patient_record_scan_hint import annotate_fact_sources
    try:
        if version.get('source_kind')=='mda_medcase':
            from app.services.patient_record_snapshots import load_snapshot, snapshot_directory
            frozen=load_snapshot(conn,version);snapshot_directory(conn,version,frozen)
        result = facts.list_facts(conn,version,run,dimension,page,needs_review_only,page_size)
    except ValueError as exc:
        if version.get('source_kind')=='mda_medcase': raise HTTPException(409,'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT') from exc
        raise
    if version.get('source_kind')!='mda_medcase': annotate_fact_sources(conn,run['parse_run_id'],result['items'])
    return ok({'version_id':version_id,'parse_run_id':run['parse_run_id'],'voided':version['status']=='voided',
               **result})


@router.post('/versions/{version_id}/facts/organize-narrative')
def organize_patient_narrative(version_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    from app.services.patient_record_facts_storage import organize_narrative, PAUSED
    version = _manage_version(conn, version_id, user, lock=True)
    try:
        result = organize_narrative(conn, version)
        conn.commit()
        return ok(result)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        conn.rollback()
        if str(exc) == PAUSED: raise HTTPException(409, PAUSED) from exc
        raise HTTPException(409, 'PATIENT_RECORD_NARRATIVE_NOT_READY') from exc


@router.post('/versions/{version_id}/facts/resume')
def resume_patient_facts(version_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    from app.services.patient_record_facts_storage import resume_quota
    version, run = _parse_binding(conn, version_id, user, None, manage=True)
    _require_pdf(version)
    try: return ok(resume_quota(conn, version, run))
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc


@router.get("/runs/{run_id}/drafts")
def report_drafts(run_id: str, user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services.material_blocks.drafts import read
    from fastapi.responses import JSONResponse
    return JSONResponse(ok({'run_id':run_id,'drafts':read(conn,run_id,user.user_id)}), headers=PRIVATE_HEADERS)


class HisRecordsQueryBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mc_code: str | None = Field(None,max_length=40)
    visit_date: date | None = None
    limit: int = Field(50,ge=1,le=200)
    offset: int = Field(0,ge=0)


class HisRecordReadBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_record_id: str = Field(min_length=1,max_length=40)


# Selection/filter values stay out of access-log URLs; neither route accepts rows.
@router.post('/his-records/query')
def list_his_records(body: HisRecordsQueryBody,
                     user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    from app.services.patient_record_snapshots import list_source_records
    return ok(list_source_records(conn,user.user_id,role=user.role,mc_code=body.mc_code,visit_date=body.visit_date,
                                  limit=body.limit,offset=body.offset))


@router.post('/his-records/read')
def read_his_record(body: HisRecordReadBody, idempotency_key: str = Header(...,alias='Idempotency-Key'),
                    user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    from app.services.patient_record_snapshots import import_snapshot
    result=import_snapshot(conn,user.user_id,body.source_record_id,idempotency_key)
    existing=_version(conn,result['version_id'],user)
    if existing.get('parse_run_id'):
        parse=fetch_one(conn,'SELECT parse_status FROM document_parse_runs WHERE parse_run_id=%s',(existing['parse_run_id'],))
        if parse and parse['parse_status']=='success':
            from app.services.patient_record_facts_storage import schedule_version
            schedule_version(conn,result['version_id'])
            conn.commit()
    result['version']=_version_view(_version(conn,result['version_id'],user),conn=conn)
    return ok(result)


@router.get('/snapshot-imports/{operation_id}')
def get_snapshot_import(operation_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    from app.services.patient_record_snapshots import operation_view
    return ok(operation_view(conn,operation_id,user.user_id,admin=user.is_admin))


@router.post('/snapshot-imports/{operation_id}/retry')
def retry_snapshot_import(operation_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    from app.services.patient_record_snapshots import retry_snapshot
    return ok(retry_snapshot(conn,operation_id,user.user_id,admin=user.is_admin))


@router.get('/versions/{version_id}/identity-source/{candidate_id}')
def snapshot_identity_source(version_id: str,candidate_id: str,
                             user: CurrentUser = Depends(_reader),conn=Depends(get_db)):
    from app.services.patient_record_snapshots import read_original
    row=_version(conn,version_id,user)
    if row.get('source_kind')!='mda_medcase':
        raise HTTPException(422,'PATIENT_RECORD_SOURCE_UNSUPPORTED')
    candidate=next((c for c in identity.identity_state(conn,version_id)['candidates'] if c['candidate_id']==candidate_id),None)
    if not candidate:
        raise HTTPException(404,'IDENTITY_SOURCE_NOT_FOUND')
    try:
        payload=read_original(row)
        column=candidate['locator']['json_pointer'].removeprefix('/info/')
        value=payload.raw['info'][column]
        if str(value)!=candidate['value']:
            raise ValueError('SNAPSHOT_IDENTITY_CHANGED')
    except (OSError,ValueError,KeyError):
        raise HTTPException(409,'SNAPSHOT_ORIGINAL_CORRUPT')
    return ok({'version_id':version_id,'json_pointer':candidate['locator']['json_pointer'],'value':value,
               'snapshot_sha256':row['file_sha256'],'voided':row['status']=='voided'})


@router.get('/versions/{version_id}/snapshot/details/{detail_id:path}')
def snapshot_detail(version_id: str, detail_id: str, parse_run_id: str | None = None,
                    user: CurrentUser = Depends(_reader), conn=Depends(get_db)):
    from app.services.patient_record_reading import public_snapshot_reading
    from app.services.patient_record_snapshots import detail_original
    version,run=_parse_binding(conn,version_id,user,parse_run_id)
    if version.get('source_kind')!='mda_medcase': raise HTTPException(422,'PATIENT_RECORD_SOURCE_UNSUPPORTED')
    try: return ok(public_snapshot_reading(detail_original(conn,version,detail_id), is_admin=user.is_admin))
    except LookupError as exc: raise HTTPException(404,'SNAPSHOT_DETAIL_NOT_FOUND') from exc
    except (OSError,ValueError,KeyError,TypeError) as exc: raise HTTPException(409,'SNAPSHOT_ARTIFACT_MISSING_OR_CORRUPT') from exc


@router.get('/versions/{version_id}/units/{unit_id}/content')
def unit_content(version_id: str, unit_id: str, parse_run_id: str | None = None,
                 user: CurrentUser = Depends(_reader), conn=Depends(get_db), *,
                 excerpt_start: int | None = None, excerpt_end: int | None = None,
                 excerpt_sha256: str | None = None):
    from app.services.patient_record_access import snapshot_unit_excerpt, unit_content as read_unit
    version,run=_parse_binding(conn,version_id,user,parse_run_id)
    if any(value is not None for value in (excerpt_start, excerpt_end, excerpt_sha256)):
        if not parse_run_id:
            raise HTTPException(422, 'PATIENT_RECORD_EXCERPT_PARSE_REQUIRED')
        return ok(snapshot_unit_excerpt(conn, version, run, unit_id,
            start=excerpt_start, end=excerpt_end, sha256=excerpt_sha256))
    from app.services.patient_record_reading import public_snapshot_reading
    return ok(public_snapshot_reading(read_unit(conn,version,run,unit_id), is_admin=user.is_admin))


def _present_encounter_run(row):
    report = json.loads(row.pop('output_object_json') or '{}')
    from app.services.runtime_limit_visibility import safe_for_saved_run as for_saved_run, safe_list_summary as list_summary
    c = for_saved_run(dict(row, output_object=report), error_target=row)
    row.pop('options_json', None)
    row.pop('skill_version_snapshot_json', None)
    if not isinstance(report, dict):
        report = {}
    for key in ('record_evidence_status', 'basis_status'):
        row[key] = report.get(key)
    from app.services.result_display import issue_count
    row['issue_count'] = issue_count(report) if report else None
    row['clinical_review_status'] = report.get('clinical_review_status')
    row['report_status'] = 'partial' if report.get('record_evidence_status') == 'partial' else row['status']
    if c:
        row['result_completion'] = list_summary(c)


def _select_encounters(views, *, ready_only, ran, ids_only, limit, offset):
    def matches(view):
        return (not ready_only or view['default_run_ready']) and (
            not ran or bool(view.get('latest_skill_run')) == (ran == 'yes'))
    matches = [view for view in views if matches(view)]
    selectable = [view for view in matches if view['default_run_ready'] and view.get('default_readable_version_id')]
    if ids_only:
        items = [dict(encounter_id=view['encounter_id'], version_id=view['default_readable_version_id'])
                 for view in selectable[:300]]
        return dict(items=items, total=len(matches), selectable_count=len(selectable), returned_count=len(items))
    items = matches[offset:offset+limit]
    return dict(items=items, total=len(matches), selectable_count=len(selectable), returned_count=len(items))
