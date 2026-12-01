"""院内已保存报告的读取投影：按当前读者重新核对每条引用原文能否查看。

报告生成时原文同时写进正文附录（``## 引用原文``）和 ``sources_json``。之后读者可能失去
病历或资料的读取权限，所以每次读取都按当前读者现查一次：无权查看的出处，引用卡、附录与
审核稿里的原文都换成“无权查看该原文”。只改读取结果，不改已保存的报告行，不迁移旧数据。

核对口径沿用主线：病历走 ``patient_record_access``（上传人/科室规则），资料库文档走
``resolve_readable_doc_ids``，本院受限资料走 ``read_library_file``（与报告来源打开时同一关口）。
没有任何对象标识的出处（技能规则、数据包、计算依据）不指向受保护对象，原样保留。
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException

from app.schemas.auth import CurrentUser

DENIED = '无权查看该原文'
RECORD_KINDS = {'record', 'record_fact', 'mda_medcase'}
LIBRARY_KINDS = {'kb', 'reference'}
# 原文较短时（如“口服”）可能与正文其他文字同形，只替换足够长的原文副本。
MIN_COPY_LENGTH = 8
_APPENDIX = re.compile(r'(?m)^## 引用原文[ \t]*$')
_ENTRY = re.compile(r'(?m)^(?=\[S[0-9]+\])')
_HEADER = re.compile(r'\[(S[0-9]+)\][^\n]*')


def _protected_object(source: dict) -> tuple[str, str] | None:
    """出处指向的受保护对象：(种类, 编号)；不指向任何对象时返回 None。"""
    if source.get('library_file_id'):
        return 'library_file', str(source['library_file_id'])
    if source.get('document_id'):
        return 'document', str(source['document_id'])
    kind = str(source.get('source_kind') or '')
    if kind in LIBRARY_KINDS:
        return None
    locator = source.get('locator') if isinstance(source.get('locator'), dict) else {}
    version_id = source.get('version_id') or locator.get('version_id')
    if kind in RECORD_KINDS or version_id or source.get('unit_id'):
        if version_id:
            return 'record_version', str(version_id)
        if source.get('encounter_id'):
            return 'encounter', str(source['encounter_id'])
    return None


def _can_read(conn, user: CurrentUser, target: tuple[str, str]) -> bool:
    kind, object_id = target
    try:
        if kind == 'library_file':
            from app.api.reference_source_access import read_library_file
            read_library_file(conn, file_id=object_id, user_id=user.user_id, is_admin=False, reference_source=True)
            return True
        if kind == 'document':
            from app.services.library_access_service import resolve_readable_doc_ids
            return object_id in set(resolve_readable_doc_ids(conn, user_id=user.user_id, is_admin=False,
                                                             requested_doc_ids=[object_id]) or [])
        from app.services import patient_record_access
        if kind == 'record_version':
            patient_record_access.version(conn, object_id, user)
        else:
            patient_record_access.encounter(conn, object_id, user)
        return True
    except HTTPException:
        return False


def denied_sources(conn, user: CurrentUser, sources: dict) -> set[str]:
    """当前读者无权查看原文的出处编号。管理员可读全部。"""
    if user.is_admin or not isinstance(sources, dict):
        return set()
    cache: dict[tuple[str, str], bool] = {}
    denied = set()
    for key, source in sources.items():
        if not isinstance(source, dict):
            continue
        if source.get('access_denied'):
            denied.add(key)
            continue
        target = _protected_object(source)
        if target is None:
            continue
        if target not in cache:
            cache[target] = _can_read(conn, user, target)
        if not cache[target]:
            denied.add(key)
    return denied


def _mask_text(text: Any, denied: set[str], quotes: list[str]) -> Any:
    if not isinstance(text, str) or not text:
        return text
    heads = list(_APPENDIX.finditer(text))
    body, tail = (text[:heads[-1].end()], text[heads[-1].end():]) if heads else (text, '')
    for quote in quotes:
        body = body.replace(quote, DENIED)
    parts = []
    for part in _ENTRY.split(tail):
        header = _HEADER.match(part)
        if header and header[1] in denied:
            ending = '\n\n' if part.endswith('\n\n') else '\n' if part.endswith('\n') else ''
            part = f'[{header[1]}] 原文\n{DENIED}{ending}'
        parts.append(part)
    return body + ''.join(parts)


def reader_report(conn, user: CurrentUser, row: dict, *, sources_key: str = 'sources_json') -> dict:
    """返回按当前读者处理后的报告行副本（正文、审核稿、引用来源）。"""
    from app.core.database import loads_json

    raw = row.get(sources_key)
    sources = loads_json(raw, {}) if isinstance(raw, str) else raw
    if not isinstance(sources, dict) or not sources:
        return row
    denied = denied_sources(conn, user, sources)
    if not denied:
        return row
    quotes = []
    for key in denied:
        quote = str((sources.get(key) or {}).get('quote') or (sources.get(key) or {}).get('excerpt') or '').strip()
        if len(quote) >= MIN_COPY_LENGTH and quote != DENIED:
            quotes += [quote, re.sub(r'(?m)^(#+)', r'//\1', quote)]
    quotes = sorted(dict.fromkeys(quotes), key=len, reverse=True)
    masked = {key: ({'source_kind': (value or {}).get('source_kind'), 'quote': DENIED, 'access_denied': True}
                    if key in denied else value) for key, value in sources.items()}
    result = {**row, sources_key: masked}
    for column in ('content', 'reviewed_content'):
        if column in row:
            result[column] = _mask_text(row[column], denied, quotes)
    if 'content_size' in row and isinstance(result.get('content'), str):
        result['content_size'] = len(result['content'])
    return result
