"""A warning about two explicit subjects, never an identity rewrite or deletion."""
import re
from pathlib import PurePath
from app.core.database import fetch_all


def subject_conflict(filename, text):
    # Require a named subject in the source, not a guess from ordinary prose.
    matches = re.findall(r'(?:通用名称|通用名|标题|主题)\s*[:：]\s*([^\n【]{2,100})', text)
    if not matches:
        matches = re.findall(r'(?m)^\s*(?:#{1,3}\s*)?([^\n【]{2,60}?)说明书\s*$', text)
    subjects = list(dict.fromkeys(m.strip() for m in matches))
    if len(subjects) != 1:
        return None
    body = subjects[0]
    name = re.split(r'[-—_]', PurePath(filename).stem, maxsplit=1)[0]
    def key(value):
        return re.sub(r'[\W_]+', '', value.replace('说明书','')).casefold()
    a, b = key(name), key(body)
    if len(a) < 2 or len(b) < 2 or a.isdigit() or re.fullmatch(r'[a-f0-9]{24,}', a) or a in b or b in a:
        return None
    return dict(code='filename_body_subject_conflict', filename=filename, filename_subject=name, body_subject=body,
        message=f'文件名与正文识别出的主体不一致：文件名“{name}”，正文“{body}”。请核对原件身份后使用；可在文件详情查看原文并联系资料负责人。')


def attach_subject_conflicts(conn, items):
    ids = list(dict.fromkeys(str(i['file_id']) for i in items if i.get('doc_id') and i.get('file_id')))
    if not ids:
        return
    # Current parse/projection only. At most three front-page units per file;
    # stale identities and unrelated historical versions cannot create a warning.
    rows = fetch_all(conn, '''SELECT d.source_file_id AS file_id,c.evidence_text
        FROM kb_documents d CROSS JOIN LATERAL (
            SELECT evidence_text FROM kb_chunks k WHERE k.doc_id=d.doc_id
              AND k.parse_run_id=d.active_parse_run_id AND k.projection_id=d.active_retrieval_projection_id
              AND k.page_no<=2 ORDER BY k.page_no,k.chunk_order LIMIT 3
        ) c WHERE d.source_file_id=ANY(%s)''', (ids,))
    texts = {}
    for row in rows:
        texts.setdefault(str(row['file_id']), []).append(str(row.get('evidence_text') or '')[:6000])
    for item in items:
        item['document_identity_conflict'] = subject_conflict(item.get('original_name') or '', '\n'.join(texts.get(str(item.get('file_id')), [])))
