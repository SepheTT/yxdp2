"""院内已保存报告的读取关口：当前读者对任一出处无权（或无法判定）时，整份报告不给原文。

报告生成时原文同时写进正文、附录（``## 引用原文``）、审核稿和 ``sources_json``，结论句本身也可能
复述原文，逐段替换无法保证不漏。所以按出处逐条现查当前读者的权限，只要有一条无权查看，或出处
指向资料/病历却缺少可核对的编号（无法判定），这位读者看到的正文、审核稿、引用来源都不返回，
只留报告元数据和一句说明。只改读取结果，不改已保存的报告行，不迁移旧数据。

核对口径沿用主线：病历走 ``patient_record_access``（上传人/科室规则），资料库文档走
``resolve_readable_doc_ids``，本院受限资料走 ``read_library_file``（与报告来源打开时同一关口）。
技能规则、计算依据、技能版本自带的依据资料与数据包不指向受保护对象（与主线结果页同一口径），
不需要鉴权；说不清指向什么的出处一律按无法判定处理。
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.schemas.auth import CurrentUser

WITHHELD = '这份报告引用了你当前无权查看的资料，请联系报告创建人或管理员。'
RECORD_KINDS = {'record', 'record_fact', 'mda_medcase', 'patient_record', 'pdf'}
RECORD_ROLES = {'object_original', 'background'}
LIBRARY_KINDS = {'kb', 'reference'}
# 不指向受保护对象的出处：技能规则、计算依据，以及技能版本自带的依据资料与数据包（主线结果页对能看
# 运行的读者同样直接展示，只有本院受限资料 provider='hospital' 要现查）。
PUBLIC_KINDS = {'skill_rule', 'proof', 'calculation'}
PUBLIC_ROLES = {'local_rule_original', 'calculation', 'reference_original'}
UNDECIDABLE = ('undecidable', '')


def _protected_object(source: dict) -> tuple[str, str] | None:
    """出处指向的受保护对象 (种类, 编号)；确定不指向对象时 None；其余无法判定时 UNDECIDABLE。"""
    if source.get('library_file_id'):
        return 'library_file', str(source['library_file_id'])
    if source.get('document_id'):
        return 'document', str(source['document_id'])
    kind, role = str(source.get('source_kind') or ''), str(source.get('role') or '')
    locator = source.get('locator') if isinstance(source.get('locator'), dict) else {}
    version_id = source.get('version_id') or locator.get('version_id')
    if kind in RECORD_KINDS or role in RECORD_ROLES or version_id or source.get('unit_id'):
        if version_id:
            return 'record_version', str(version_id)
        if source.get('encounter_id'):
            return 'encounter', str(source['encounter_id'])
        return UNDECIDABLE
    if source.get('provider') == 'hospital' or kind in LIBRARY_KINDS:
        return UNDECIDABLE  # 本院资料或资料库文档，却没有可核对的文件/文档编号
    if kind in PUBLIC_KINDS or role in PUBLIC_ROLES:
        return None
    return UNDECIDABLE


def _can_read(conn, user: CurrentUser, target: tuple[str, str]) -> bool:
    if target == UNDECIDABLE:
        return False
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


def can_read_all(conn, user: CurrentUser, sources: Any) -> bool:
    """当前读者能否查看报告引用的全部原文。管理员可读全部。"""
    if user.is_admin or not sources:
        return True
    if not isinstance(sources, dict):
        return False  # 出处表损坏，无法判定
    cache: dict[tuple[str, str], bool] = {}
    for source in sources.values():
        if not isinstance(source, dict):
            return False  # 出处条目缺失或损坏，无法判定
        if source.get('access_denied'):
            return False
        target = _protected_object(source)
        if target is None:
            continue
        if target not in cache:
            cache[target] = _can_read(conn, user, target)
        if not cache[target]:
            return False
    return True


def withheld(conn, user: CurrentUser, row: dict, *, sources_key: str = 'sources_json') -> bool:
    """这份报告对当前读者是否整份不给原文。"""
    from app.core.database import loads_json

    raw = row.get(sources_key)
    return not can_read_all(conn, user, loads_json(raw, {}) if isinstance(raw, str) else raw)


def reader_report(conn, user: CurrentUser, row: dict, *, sources_key: str = 'sources_json') -> dict:
    """当前读者能看的报告行：全部出处可读时原样返回，否则只留元数据和一句说明。"""
    if not withheld(conn, user, row, sources_key=sources_key):
        return row
    result = {**row, 'content': WITHHELD, 'access_withheld': True}
    if sources_key in row:
        result[sources_key] = {}
    if 'reviewed_content' in row:
        result['reviewed_content'] = None
    if 'content_size' in row:
        result['content_size'] = len(WITHHELD)
    return result
