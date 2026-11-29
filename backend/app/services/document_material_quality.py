"""Exact document identity and coverage shared by file and section readers."""
from dataclasses import asdict
import hashlib

from app.core.database import fetch_one, loads_json
from app.services.skill_brief import digest


def identity(conn, exact):
    row = fetch_one(conn, '''SELECT r.document_ir_hash,p.projection_identity_hash,p.projection_hash,
        p.structure_annotation_id,a.annotation_identity_hash,a.annotation_hash
        FROM document_parse_runs r JOIN document_retrieval_projections p ON p.parse_run_id=r.parse_run_id
        LEFT JOIN document_structure_annotations a ON a.annotation_id=p.structure_annotation_id
        WHERE r.parse_run_id=%s AND p.projection_id=%s''', (exact.active_parse_run_id, exact.active_projection_id))
    if not row:
        raise ValueError('document_material_identity_missing')
    return dict(exact=asdict(exact), **row)


def original_unit_coverage(raw, units):
    """Separate explicit projection policy exclusions from unread originals.

    A table ID does not prove coverage of its backing blocks; those remain gaps
    unless the activated projection maps them directly.
    """
    from app.services.document_retrieval_projection_service import EXCLUDED_BLOCK_ROLES
    mapped = {loads_json(u.get('source_ref_json'), {}).get(k)
              for u in units for k in ('block_id', 'table_id')}
    missing, excluded = [], []
    for unit in raw:
        if unit['unit_id'] in mapped:
            continue
        role = str(unit.get('role_hint') or '').strip().lower()
        if unit.get('unit_kind') == 'block' and role in EXCLUDED_BLOCK_ROLES:
            excluded.append({**unit, 'reason': 'projection_policy_role_excluded:' + role})
        else:
            missing.append(unit)
    return missing, excluded


def excluded_document_pages(conn, exact):
    from app.services.document_ocr_quality import EXCLUDED_PAGES, unreliable_pages

    row = fetch_one(conn, '''SELECT r.ocr_quality_json,p.stats_json
        FROM document_parse_runs r JOIN document_retrieval_projections p USING(parse_run_id)
        WHERE r.parse_run_id=%s AND p.projection_id=%s''',
        (exact.active_parse_run_id, exact.active_projection_id)) or {}
    quality = loads_json(row.get('ocr_quality_json'), {})
    stats = loads_json(row.get('stats_json'), {}) or {}
    return set(unreliable_pages(quality)) | set(stats.get(EXCLUDED_PAGES) or [])


def unavailable_page_gaps(conn, *, user_id, is_admin, file_id, doc_id):
    """Read only the failure receipt for an exact file with no served projection."""
    from app.core.storage import require_local_path
    from app.services.document_ocr_quality import UNRELIABLE, source_replacement_notice, unreliable_pages
    from app.services.library_access_service import resolve_readable_doc_ids
    from app.services.object_access_policy import check_object_read_access

    if doc_id not in resolve_readable_doc_ids(conn, user_id=user_id, is_admin=is_admin,
            requested_doc_ids=[doc_id], only_ocr_unavailable=True):
        return []
    if check_object_read_access(conn, table_name='files', id_column='file_id', id_value=file_id,
            user_id=user_id, role='admin' if is_admin else 'member'):
        return []
    source = fetch_one(conn, '''SELECT f.*, d.doc_title, r.parse_run_id, r.document_ir_hash, r.ocr_quality_json
        FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
        JOIN document_parse_runs r ON r.parse_run_id=d.latest_parse_run_id AND r.source_document_id=d.doc_id
        WHERE d.doc_id=%s AND d.source_file_id=%s AND d.is_searchable IS FALSE
          AND d.active_retrieval_projection_id IS NULL AND f.lifecycle_status='active'
          AND r.source_file_sha256=f.file_sha256 AND r.ocr_quality_json->>'outcome'=%s
          AND NULLIF(r.document_ir_hash,'') IS NOT NULL''', (doc_id, file_id, UNRELIABLE))
    if not source:
        return []
    try:
        hasher = hashlib.sha256()
        with require_local_path(source).open('rb') as file:
            for data in iter(lambda: file.read(1024 * 1024), b''):
                hasher.update(data)
    except (ValueError, OSError):
        return []
    if hasher.hexdigest() != source['file_sha256']:
        return []
    quality = loads_json(source['ocr_quality_json'], {})
    snapshot = dict(exact=dict(doc_id=doc_id, active_projection_id=None, active_parse_run_id=source['parse_run_id']),
        document_ir_hash=source['document_ir_hash'], file_id=file_id, file_sha256=source['file_sha256'],
        ocr_quality_hash=digest(quality))
    name = source['doc_title'] or source['original_name']
    return [dict(document_id=doc_id, document_name=name, page_no=page, reason='ocr_page_unreliable',
        notice=source_replacement_notice(name, [page]), identity=snapshot) for page in unreliable_pages(quality)]
