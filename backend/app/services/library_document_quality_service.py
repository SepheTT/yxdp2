"""Library quality work is a projection of existing signals, never a safety override."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from app.core.database import fetch_all, utc_now_iso
from app.services.document_file_identity_service import confirmed_sql

KEY_PREFIX = 'library_quality_review:'
# Explicit existing actionable warnings only. Ordinary recognition notices and
# excluded_unit_count (which includes headers/footers) are not quality tasks.
WARNING_ISSUES = {
    'page_content_missing': ('missing_body', '正文有缺页', '部分原页未识别出内容，请对照原件补录或重新识别。', 'supplement', False),
    'table_structure_unverified': ('table_structure', '表格行列待核对', '部分表格的行列关系尚不确定，请对照原件核对。', 'content', True),
    'table_pages_excluded': ('table_excluded', '部分表格暂不能使用', '部分表格未通过原文核对，请检查表格并按原件修正。', 'content', True),
    'invalid_table_units_excluded': ('table_excluded', '部分表格暂不能使用', '部分表格未通过原文核对，请检查表格并按原件修正。', 'content', True),
    'ocr_not_authorized': ('recognition_incomplete', '部分内容尚未完成识别核对', '部分内容尚未完成识别核对，请检查原件并按需重新识别。', 'reprocess', True),
    'text_layer_unmappable_ocr_unverified': ('recognition_incomplete', '部分原文待核对', '部分原文与识别结果尚未核对，请检查原件并重新识别。', 'content', True),
}


def _json(value, default):
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def summarize(row: dict, receipt: dict | None = None) -> dict:
    issues = {}

    def add(code, title, description, action, reviewable=False):
        issues[code] = dict(code=code, title=title, description=description,
                            action=action, reviewable=reviewable)

    if row.get('doc_id'):
        if row.get('identity_needs_review'):
            add('identity', '资料身份待核对', '请对照原件确认资料名称和关键身份字段。', 'identity')
        if row.get('document_identity_conflict'):
            add('identity_conflict', '文件名与原件主体不一致', '文件名与现有识别结果中的主体不同，请查看原件并校对身份、修正文件名。', 'identity')
        if row.get('parse_status') == 'failed' or row.get('index_status') == 'failed' or row.get('latest_ingest_request_status') == 'failed':
            add('recognition_failed', '上次处理未成功', '上次识别或入库没有完成，请重新识别；已有可用内容仍按原有规则提供。', 'reprocess')
        for warning in _json(row.get('ingest_warning_codes_json'), []):
            if warning in WARNING_ISSUES:
                add(*WARNING_ISSUES[warning])
        if int(row.get('parse_failed_pages') or 0) > 0:
            add(*WARNING_ISSUES['page_content_missing'])
        if row.get('parse_status') == 'success' and row.get('active_chunk_count') == 0:
            add('empty_body', '没有可用正文', '已有识别结果没有可用正文，请查看原件并重新识别。', 'reprocess')
    ordered = [issues[key] for key in sorted(issues)]
    version = {key: row.get(key) for key in (
        'file_id', 'file_sha256', 'active_parse_run_id', 'active_retrieval_projection_id',
        'identity_card_revision', 'latest_ingest_request_id',
    )}
    fingerprint = hashlib.sha256(json.dumps(dict(version=version, issues=ordered), sort_keys=True,
        ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    reviewable = bool(ordered) and all(issue['reviewable'] for issue in ordered)
    reviewed = bool(reviewable and receipt and receipt.get('fingerprint') == fingerprint)
    state = ('not_applicable' if not row.get('doc_id') else
             'clear' if not ordered else 'reviewed_with_limits' if reviewed else 'needs_attention')
    return dict(state=state, issues=ordered, fingerprint=fingerprint,
                can_mark_reviewed=reviewable and not reviewed,
                reviewed_at=receipt.get('reviewed_at') if reviewed else None)


def load_quality_rows(conn, file_ids: list[str]) -> list[dict]:
    """Caller supplies readable file IDs; metadata query never selects body text."""
    if not file_ids:
        return []
    rows = [dict(row) for row in fetch_all(conn, f'''
        SELECT f.file_id,f.original_name,f.file_sha256,d.doc_id,d.parse_status,d.index_status,
               d.parse_failed_pages,d.ingest_warning_codes_json,d.identity_card_revision,
               d.active_parse_run_id,d.active_retrieval_projection_id,p.chunk_count AS active_chunk_count,
               ir.request_id AS latest_ingest_request_id,ir.request_status AS latest_ingest_request_status,
               ((d.doc_type='drug_label' OR d.identity_card_draft_json->'proposed_changes'->>'doc_type'='drug_label'
                   OR d.identity_card_json IS NOT NULL) AND NOT {confirmed_sql('d', 'f')}) AS identity_needs_review
        FROM files f LEFT JOIN kb_documents d ON d.source_file_id=f.file_id
        LEFT JOIN document_retrieval_projections p ON p.projection_id=d.active_retrieval_projection_id
        LEFT JOIN LATERAL (SELECT request_id,request_status FROM document_ingest_requests
            WHERE source_document_id=d.doc_id ORDER BY created_at DESC,request_id DESC LIMIT 1) ir ON TRUE
        WHERE f.file_id=ANY(%s)''', (file_ids,))]
    # Reuse the existing bounded active-source detector; no new content rule.
    from app.services.file_subject_conflict_service import attach_subject_conflicts
    attach_subject_conflicts(conn, rows)
    return rows


def quality_summaries(conn, file_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not file_ids:
        return {}
    receipts = {}
    for stored in fetch_all(conn, 'SELECT setting_key,setting_value_json FROM system_settings WHERE setting_key=ANY(%s)',
                            ([KEY_PREFIX + file_id for file_id in file_ids],)):
        receipts[stored['setting_key'][len(KEY_PREFIX):]] = _json(stored['setting_value_json'], {})
    return {row['file_id']: summarize(row, receipts.get(row['file_id'])) for row in load_quality_rows(conn, file_ids)}


def mark_reviewed(conn, *, file_id: str, actor: str, fingerprint: str) -> dict:
    """ACL is enforced by API. Hold source pointers until the receipt is written."""
    fetch_all(conn, 'SELECT file_id FROM files WHERE file_id=%s FOR UPDATE', (file_id,))
    fetch_all(conn, 'SELECT doc_id FROM kb_documents WHERE source_file_id=%s FOR SHARE', (file_id,))
    rows = load_quality_rows(conn, [file_id])
    if not rows:
        raise ValueError('FILE_NOT_FOUND')
    current = summarize(rows[0])
    if current['fingerprint'] != fingerprint:
        raise ValueError('QUALITY_VERSION_CHANGED')
    if not current['can_mark_reviewed']:
        raise ValueError('QUALITY_REPAIR_REQUIRED')
    now = utc_now_iso()
    receipt = dict(fingerprint=fingerprint, reviewed_by=actor, reviewed_at=now)
    conn.execute('''INSERT INTO system_settings(setting_key,setting_value_json,updated_at,updated_by)
        VALUES (%s,%s,%s,%s) ON CONFLICT(setting_key) DO UPDATE
        SET setting_value_json=EXCLUDED.setting_value_json,updated_at=EXCLUDED.updated_at,updated_by=EXCLUDED.updated_by''',
        (KEY_PREFIX + file_id, json.dumps(receipt, ensure_ascii=False), now, actor))
    return summarize(rows[0], receipt)
