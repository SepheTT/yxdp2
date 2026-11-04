"""Reference delivery readiness, independent of product/section classification.

Unavailable material is a saved gap, never authority to bypass a reader's ACL.
"""
from app.core.database import fetch_all, fetch_one

REASONS = {
    'reference_file_unavailable': '原文件缺失或无法读取',
    'reference_index_not_ready': '尚未完成知识库索引',
    'reference_no_active_chunks': '没有可读取的激活原文切片',
    'reference_access_denied': '文件不存在、已归档或当前账号无权访问',
    'source_superseded': '资料已被新版本替代',
    'source_staged': '资料版本尚未启用',
    'source_default_excluded': '资料已排除默认检索',
}


def gap(row, code):
    return dict(doc_id=row.get('doc_id'), file_id=row.get('source_file_id') or row.get('file_id'),
        display_name=row.get('original_name') or row.get('doc_title') or row.get('doc_id') or row.get('file_id'),
        reason_code=code, reason=REASONS[code])


def unavailable(conn, row):
    """Caller has already authorized the file. No heading/identity-card gate."""
    from app.services.document_source_version_service import eligibility_reason
    from app.core.storage import require_local_path
    code = eligibility_reason(row)
    if code:
        return gap(row, code) if code in REASONS else dict(gap(row, 'reference_index_not_ready'), reason='资料版本当前不可用')
    if not row.get('is_searchable') or row.get('index_status') != 'success':
        return gap(row, 'reference_index_not_ready')
    if row.get('source_file_id'):
        try:
            path = require_local_path(row)
            with path.open('rb') as stream:
                stream.read(1)
        except (OSError, ValueError):
            return gap(row, 'reference_file_unavailable')
    if not row.get('active_parse_run_id') or not row.get('active_retrieval_projection_id') or not fetch_one(conn, '''
        SELECT 1 FROM kb_chunks WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s
        AND length(COALESCE(evidence_text,''))>0 LIMIT 1''',
        (row.get('doc_id'), row.get('active_parse_run_id'), row.get('active_retrieval_projection_id'))):
        return gap(row, 'reference_no_active_chunks')
    return None


def notice(entries):
    return '；'.join(f'资料“{r["display_name"]}”不可用：{r["reason"]}' for r in entries)


def freeze_bound_gaps(conn, *, skill_id, user_id, is_admin):
    from app.services.library_access_service import resolve_readable_doc_ids
    rows = fetch_all(conn, '''SELECT d.*, f.original_name, f.stored_path,
        f.storage_backend, f.storage_key, f.lifecycle_status
        FROM skill_kb_bindings b JOIN kb_documents d ON d.doc_id=b.doc_id
        LEFT JOIN files f ON f.file_id=d.source_file_id WHERE b.skill_id=%s
        AND b.enabled=TRUE AND COALESCE(b.binding_role,'reference')='reference' ''', (skill_id,))
    readable = set(resolve_readable_doc_ids(conn, user_id=user_id, is_admin=is_admin,
        requested_doc_ids=[r['doc_id'] for r in rows]))
    result = []
    for row in rows:
        if row.get('is_searchable') and row.get('index_status') == 'success' and row['doc_id'] not in readable:
            missing = gap(dict(doc_id=row['doc_id'], source_file_id=row.get('source_file_id'),
                doc_title='已绑定资料 ' + row['doc_id'][:8]), 'reference_access_denied')
        else:
            missing = unavailable(conn, row)
        if missing:
            result.append(missing)
    return result


def prompt(entries):
    if not entries:
        return ''
    return ('\n宿主在运行发起时已核对资料可用性：' + notice(entries) +
        '。继续完成其他可核对的内容；涉及这些资料且没有其他已核对依据的判断必须标为“待人工核对”，'
        '逐项写明缺口原因，不得据此声称已核对、无问题或全部完成。\n')
