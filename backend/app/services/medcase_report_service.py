"""病案智能体报告：批量任务产生的单项结果与患者综合报告统一列表、详情。

两类报告都只存 mda_medcase_result，用 report_kind 区分：
- summary（患者综合报告）由 batch_job_worker 汇总节点写入；
- item（单项智能体报告）在单项运行完成时转存，正文就是 general_runs.output，id 即运行编号。
两类报告都按任务创建人隔离，管理员可查看全部。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from app.core.database import execute, fetch_all, fetch_one
from app.schemas.auth import CurrentUser

SORTABLE = {"mc_code", "patient_name", "title", "created_at", "created_by", "created_by_name", "agent_name"}
REPORT_KINDS = {"summary", "item"}

# 病案号/姓名按 mcid 回查病案：主键命中优先，其次按病案号匹配（历史数据 mcid 存的是病案号）。
_PATIENT_JOIN = """
    LEFT JOIN LATERAL (
        SELECT id, patient_name, mc_code, patient_code
        FROM mda_medcase_info
        WHERE id = r.mcid OR (NULLIF(mc_code, '') IS NOT NULL AND mc_code = r.mcid)
        ORDER BY CASE WHEN id = r.mcid THEN 0 ELSE 1 END
        LIMIT 1
    ) mi ON true
    LEFT JOIN skills s ON s.skill_id = r.agent_id
    LEFT JOIN users cu ON cu.user_id = r.created_by
"""


def _plain(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _view(row: dict) -> dict:
    return {key: _plain(value) for key, value in row.items()}


def _scope(user: CurrentUser, column: str, mine: bool) -> tuple[str, list]:
    """非管理员只看自己发起的任务；管理员默认看全部，勾选「我的」后同样只看自己。"""
    if mine or not user.is_admin:
        return f"{column} = %s", [user.user_id]
    return "TRUE", []


def _agent_name() -> str:
    """智能体展示名：优先技能配置的显示名，再退技能名，最后退存下来的标识。"""
    return ("COALESCE(NULLIF(s.agent_product_profile_json->>'display_name',''), s.skill_name, "
            "NULLIF(r.agent_id,''), '智能体报告')")


def _columns(content: bool = False) -> str:
    extra = ",\n               r.content, r.reviewed_content, r.sources_json" if content else ""
    # created_at 是无时区列（写入时 now() 按会话时区落成本地墙钟）；读取时按同一时区反解回
    # 带时区的时刻，页面才能按北京时间正确显示，两类报告口径一致。
    return f"""r.id, r.report_kind, r.mcid,
               COALESCE(NULLIF(mi.mc_code, ''), NULLIF(mi.patient_code, ''), r.mcid) AS mc_code,
               mi.patient_name, r.title, r.agent_id,
               CASE WHEN r.report_kind = 'summary' AND r.agent_id = 'all' THEN '患者综合报告'
                    ELSE {_agent_name()} END AS agent_name,
               s.agent_product_profile_json->>'short_description' AS agent_description,
               r.content_size, r.status, r.remark, r.created_by,
               COALESCE(NULLIF(cu.display_name, ''), NULLIF(cu.username, ''), r.created_by) AS created_by_name,
               r.job_id, r.job_item_id,
               r.created_at AT TIME ZONE current_setting('TimeZone') AS created_at,
               CASE WHEN r.report_kind = 'item' THEN r.id END AS result_id{extra}"""


def _reports_cte(user: CurrentUser, filters: dict) -> tuple[str, list]:
    where, params = _scope(user, "r.created_by", bool(filters.get("mine")))
    if medcase_id := (filters.get("medcase_id") or "").strip():
        where += " AND mi.id = %s"
        params.append(medcase_id)
    sql = f"""
    WITH reports AS (
        SELECT {_columns()}
        FROM mda_medcase_result r
        {_PATIENT_JOIN}
        WHERE {where}
    )
    """
    return sql, params


def _filters(filters: dict) -> tuple[str, list]:
    where, params = [], []
    if (filters.get("mcid") or "").strip():
        value = f"%{filters['mcid'].strip()}%"
        where.append("(t.mcid ILIKE %s OR COALESCE(t.mc_code, '') ILIKE %s)")
        params.extend([value, value])
    for key in ("title", "agent_name", "remark"):
        if (filters.get(key) or "").strip():
            where.append(f"t.{key} ILIKE %s")
            params.append(f"%{filters[key].strip()}%")
    for key in ("job_id", "job_item_id"):
        if (filters.get(key) or "").strip():
            where.append(f"t.{key} = %s")
            params.append(filters[key].strip())
    for key, operator in (("created_from", ">="), ("created_to", None)):
        value = (filters.get(key) or "").strip()
        if not value:
            continue
        if len(value) == 10:
            if operator:
                where.append("t.created_at >= %s::date")
            else:
                where.append("t.created_at < %s::date + 1")
        else:
            where.append(f"t.created_at {'>=' if operator else '<='} %s::timestamp")
        params.append(value)
    return (" AND ".join(where) or "TRUE"), params


def list_reports(conn, user: CurrentUser, filters: dict, *, page: int, page_size: int,
                 order_by: str = "created_at", order_dir: str = "desc") -> dict:
    cte, cte_params = _reports_cte(user, filters)
    where, filter_params = _filters(filters)
    params = [*cte_params, *filter_params]
    total = fetch_one(conn, f"{cte} SELECT count(*) AS n FROM reports t WHERE {where}", tuple(params))["n"]
    column = order_by if order_by in SORTABLE else "created_at"
    direction = "ASC" if str(order_dir).lower() == "asc" else "DESC"
    rows = fetch_all(
        conn,
        f"{cte} SELECT t.* FROM reports t WHERE {where}"
        f" ORDER BY t.{column} {direction} NULLS LAST, t.id LIMIT %s OFFSET %s",
        (*params, page_size, (page - 1) * page_size),
    )
    return {"items": [_view(row) for row in rows], "total": int(total or 0)}


def _without_forced_delivery_sources(row, sources, candidates, trace):
    """Read-only removal of the former, machine-generated delivery-only appendix.

    A source used by body text, reviewed text, or a saved judgement is retained.
    Unrecognizable historical formats remain untouched.
    """
    content = str(row.get('content') or '')
    automatic = re.search(r'(?m)^## 参考依据（本次交付的指南片段）[ \t]*\n'
        r'本次检查已交付以下指南片段，供核对判定依据：\n'
        r'(?P<ids>(?:\[S[0-9]+\][ \t]*)+)\n*', content)
    appendix = re.search(r'(?m)^## 引用原文[ \t]*$', content)
    if not automatic or not appendix or automatic.end() > appendix.start():
        return row, sources
    adopted = {r.get('source_ref') for r in candidates.values() if isinstance(r, dict)}
    delivered = {r.get('source_ref') for r in trace.get('delivered_basis', []) if isinstance(r, dict)}
    body = content[:automatic.start()] + content[automatic.end():appendix.start()]
    protected = set(re.findall(r'\bS[0-9]+\b', body + str(row.get('reviewed_content') or '')))
    removed = {key for key in re.findall(r'\[(S[0-9]+)\]', automatic['ids'])
        if key not in protected and isinstance(sources.get(key), dict)
        and sources[key].get('source_kind') == 'kb'
        and sources[key].get('source_ref') in delivered
        and sources[key].get('source_ref') not in adopted}
    if not removed:
        return row, sources
    kept = [key for key in re.findall(r'\[(S[0-9]+)\]', automatic['ids']) if key not in removed]
    # The automatic section itself is not retained as a list of citations: its
    # remaining sources are already associated with the judgement elsewhere.
    replacement = automatic[0].replace(automatic['ids'], ' '.join('[' + key + ']' for key in kept)) if kept else ''
    content = content[:automatic.start()] + replacement + content[automatic.end():]
    for key in removed:
        content = re.sub(r'(?m)^\[' + re.escape(key) + r'\][^\n]*\n[\s\S]*?(?=^\[S[0-9]+\]|\Z)', '', content)
    return {**row, 'content': content, 'sources_json': {key: ref for key, ref in sources.items() if key not in removed}}, {
        key: ref for key, ref in sources.items() if key not in removed}


def _author_shape_failure(row: dict, run: dict) -> str | None:
    """The report body when a shaped skill's arrangement failed.

    The report page must never show the host's generic report for a version
    that declared its own output shape. A stored body that already carries
    every declared section title is left untouched, so this is idempotent for
    both a successful arrangement and an already-rendered failure.
    """
    if row.get('report_kind') != 'item':
        return None
    from app.core.database import loads_json
    from app.schemas.author_shape import AuthorShape
    from app.services.hospital_report_helpers import failure_text, version_shape
    authored = loads_json(run.get('author_result_json'), None)
    try:
        if isinstance(authored, dict) and authored.get('shape'):
            if authored.get('organized') is not False and authored.get('state') != 'not_organized':
                return None
            shape = AuthorShape.model_validate(authored['shape'])
        else:
            shape = version_shape(loads_json(run.get('skill_version_snapshot_json'), {}))
            if shape is None:
                return None
    except Exception:
        return None
    content = str(row.get('content') or '')
    if all(f'## {section.title}' in content for section in shape.sections):
        return None
    identity = authored.get('record_identity') if isinstance(authored, dict) else None
    if not isinstance(identity, dict):
        for line in content.splitlines():
            if line.strip().startswith('患者信息：'):
                identity = dict(label=line.strip())
                break
    from app.services.hospital_report_helpers import with_record_identity
    return with_record_identity(failure_text(shape), identity)


def _with_missing_run_sources(conn, user: CurrentUser, row: dict) -> dict:
    """Append consulted KB sources to an item snapshot, without rewriting either saved text.

    Only the read projection of AI content receives the appendix. Reviewed text,
    persisted source numbers and the saved report itself remain untouched.
    """
    if row.get('report_kind') != 'item':
        return row
    raw = row.get('sources_json') or {}
    try:
        sources = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (ValueError, TypeError):
        return row
    if not isinstance(sources, dict):
        return row
    # Report ownership does not grant access to another user's underlying run.
    run = fetch_one(conn, 'SELECT user_id,agent_trace_json,author_result_json,skill_version_snapshot_json '
                         'FROM general_runs WHERE run_id=%s', (row['id'],))
    if not run or (not user.is_admin and run.get('user_id') != user.user_id):
        return row
    failure = _author_shape_failure(row, run)
    if failure is not None:
        return {**row, 'content': failure, 'content_size': len(failure), 'sources_json': {}}
    from app.services.run_report_service import report_text_and_sources
    # 候选出处按当前读者读取：读者已无权查看的资料不会补进来。
    _, candidates = report_text_and_sources(conn, row['id'], user_id=user.user_id, role=user.role)
    try:
        trace = run.get('agent_trace_json') or {}
        trace = json.loads(trace) if isinstance(trace, str) else trace
        if not isinstance(trace, dict):
            trace = {}
    except (ValueError, TypeError):
        trace = {}
    row, sources = _without_forced_delivery_sources(row, sources, candidates, trace)
    seen = {ref.get('source_ref') for ref in sources.values() if isinstance(ref, dict) and ref.get('source_ref')}
    # Reserve numbers also present in an edited body, even if a historical source map lacks them.
    numbers = [int(n) for n in re.findall(r'\bS([0-9]+)\b',
        ' '.join([*sources, str(row.get('content') or ''), str(row.get('reviewed_content') or '')]))]
    next_number = max(numbers, default=0) + 1
    appendix, entries = [], []
    for ref in candidates.values():
        if not isinstance(ref, dict) or ref.get('source_kind') != 'kb' or not ref.get('source_ref'):
            continue
        if ref['source_ref'] in seen or not (ref.get('quote') or ref.get('excerpt')):
            continue
        seen.add(ref['source_ref'])
        key = f'S{next_number}'
        next_number += 1
        sources[key] = dict(ref)
        where = ref.get('document_name') or '参考资料'
        if ref.get('page_no'):
            where += f" 第{ref['page_no']}页"
        status = '依据已核对' if ref.get('basis_status') == 'verified' else '未通过依据核对，需人工核实'
        appendix.append(f'- {where}：{status}。[{key}]')
        quote = str(ref.get('quote') or ref.get('excerpt')).strip()
        quote = re.sub(r'(?m)^(#+)', r'//\1', quote)
        entries.append(f'[{key}] 查阅资料（{where}；{status}）\n{quote}')
    if not appendix:
        # Old runs may record delivery metadata without retaining the served text.
        # State that gap; never reconstruct historical quotes from today's KB.
        try:
            trace = run.get('agent_trace_json') or {}
            trace = json.loads(trace) if isinstance(trace, str) else trace
            delivered = any(s.get('step') == 'material_tool_return'
                and s.get('tool') in ('search_skill_kb', 'read_skill_kb_section')
                and s.get('model_visible_count', 0) > 0 for s in trace.get('steps', []))
        except (ValueError, TypeError, AttributeError):
            delivered = False
        missing = '本次查阅过知识库，但当时未保存可展示的原文回执；需重新运行获取原文引用。'
        if delivered and not trace.get('delivered_basis') and not any(isinstance(s, dict) and s.get('source_kind') == 'kb' for s in sources.values()):
            content = str(row.get('content') or '')
            if missing not in content:
                at = re.search(r'(?m)^## 引用原文[ \t]*$', content)
                index = at.start() if at else len(content)
                content = content[:index] + '\n\n## 本次查阅资料\n\n' + missing + '\n\n' + content[index:]
            return {**row, 'content': content}
        return row
    content = str(row.get('content') or '')
    notice = '\n\n## 本次查阅资料\n\n以下资料为本次查阅记录，不表示结论已由这些原文验证。\n\n' + '\n'.join(appendix)
    # ReportMarkdown makes clickable cards only from its single trailing appendix.
    headings = list(re.finditer(r'(?m)^## 引用原文[ \t]*$', content))
    if headings:
        at = headings[-1].start()
        content = content[:at] + notice + '\n\n' + content[at:]
    else:
        content += notice + '\n\n## 引用原文'
    content += '\n\n' + '\n\n'.join(entries)
    return {**row, 'content': content, 'sources_json': sources}


def get_report(conn, user: CurrentUser, report_id: str, kind: str | None = None) -> dict:
    """按 id 读取报告正文；给了类型就只查该类型，没给则按主键直接命中。"""
    kind = kind if kind in REPORT_KINDS else None
    sql = f"SELECT {_columns(content=True)} FROM mda_medcase_result r {_PATIENT_JOIN} WHERE r.id = %s"
    params: list = [report_id]
    if kind:
        sql += " AND r.report_kind = %s"
        params.append(kind)
    row = fetch_one(conn, sql, tuple(params))
    if not row:
        raise HTTPException(404, "报告不存在")
    if not user.is_admin and str(row.get("created_by") or "") != user.user_id:
        raise HTTPException(404, "报告不存在")
    from app.services.hospital_report_access import reader_report, withheld
    # 已保存的原文按当前读者现查权限：任一出处无权或无法判定时，整份正文、审核稿与引用来源都不返回。
    # 先按已保存的出处判定：补算出处或格式回退可能清空出处表，不能借此绕过对审核稿的权限判定。
    if withheld(conn, user, row):
        return _view(reader_report(conn, user, row))
    return _view(reader_report(conn, user, _with_missing_run_sources(conn, user, row)))


def review_report(conn, user: CurrentUser, report_id: str, *, content: str, publish: bool,
                  kind: str | None = None) -> dict:
    """药师审核：把改过的正文存进 reviewed_content，发布时状态置为已审核。

    正文（content）始终保留 AI 原文，审核内容另存一列，两版都能看。
    """
    kind = kind if kind in REPORT_KINDS else None
    sql = "SELECT id, created_by, report_kind, sources_json FROM mda_medcase_result WHERE id = %s"
    params: list = [report_id]
    if kind:
        sql += " AND report_kind = %s"
        params.append(kind)
    row = fetch_one(conn, sql, tuple(params))
    if not row:
        raise HTTPException(404, "报告不存在")
    if not user.is_admin and str(row.get("created_by") or "") != user.user_id:
        raise HTTPException(404, "报告不存在")
    from app.services.hospital_report_access import WITHHELD, withheld
    # 看不到原文的读者也不能改审核稿，否则会把提示语存成定稿。
    if withheld(conn, user, row):
        raise HTTPException(403, WITHHELD)
    text = str(content or "").strip()
    if not text:
        raise HTTPException(422, "审核内容不能为空")
    execute(conn, "UPDATE mda_medcase_result SET reviewed_content = %s, status = %s, updated_at = now() "
                  "WHERE id = %s", (text, 1 if publish else 0, report_id))
    return get_report(conn, user, report_id, row.get("report_kind") if not kind else kind)


def update_remark(conn, user: CurrentUser, report_id: str, *, remark: str,
                  kind: str | None = None) -> dict:
    """报告页表格行内编辑备注：只改 remark，不动正文和审核状态；发起人或管理员可改。"""
    kind = kind if kind in REPORT_KINDS else None
    sql = "SELECT id, created_by, report_kind, sources_json FROM mda_medcase_result WHERE id = %s"
    params: list = [report_id]
    if kind:
        sql += " AND report_kind = %s"
        params.append(kind)
    row = fetch_one(conn, sql, tuple(params))
    if not row:
        raise HTTPException(404, "报告不存在")
    if not user.is_admin and str(row.get("created_by") or "") != user.user_id:
        raise HTTPException(404, "报告不存在")
    from app.services.hospital_report_access import WITHHELD, withheld
    # 看不到原文的读者也不能改审核稿，否则会把提示语存成定稿。
    if withheld(conn, user, row):
        raise HTTPException(403, WITHHELD)
    text = str(remark or "").strip()
    execute(conn, "UPDATE mda_medcase_result SET remark = %s, updated_at = now() WHERE id = %s",
            (text, report_id))
    return {"id": report_id, "remark": text}


_SAVEABLE_STATUSES = {"success", "succeeded", "done", "partial_failed"}


def _report_mcid(conn, run_id: str) -> str:
    """报告表认人的值：优先病案主键，其次病案号，最后退回病历编号。"""
    binding = fetch_one(conn, "SELECT encounter_id FROM encounter_run_bindings WHERE run_id = %s", (run_id,))
    encounter_id = str((binding or {}).get("encounter_id") or "").strip()
    if not encounter_id:
        return ""
    identified = fetch_one(
        conn,
        """SELECT normalized_value FROM encounter_identifiers
            WHERE encounter_id = %s AND identifier_type = 'medical_record_no'
            ORDER BY (confirmed_at IS NOT NULL) DESC, confirmed_at DESC NULLS LAST LIMIT 1""",
        (encounter_id,),
    )
    mc_code = str((identified or {}).get("normalized_value") or "").strip()
    if not mc_code:
        return encounter_id
    medcase = fetch_one(conn, "SELECT id FROM mda_medcase_info WHERE mc_code = %s LIMIT 1", (mc_code,))
    return str((medcase or {}).get("id") or mc_code)


def save_from_run(conn, user: CurrentUser, run_id: str) -> dict:
    """把一次运行已经跑出来的正文存成单项报告（对话里的「保存报告」）。

    正文口径与运行流回放一致：能整理成作者结果就用整理后的正文和引用，否则用运行原文。
    id 取运行编号，重复点击幂等；正文只存不覆盖。
    """
    from app.services.run_report_service import report_text_and_sources
    from app.services.skill_run_router_service import SkillRunRouteError, get_skill_run_progress

    run_id = str(run_id or "").strip()
    if not run_id:
        raise HTTPException(422, "缺少运行编号")
    existing = fetch_one(conn, "SELECT id FROM mda_medcase_result WHERE id = %s", (run_id,))
    if existing:
        return {"saved": False, "report_id": run_id, "report_kind": "item"}
    try:
        progress = get_skill_run_progress(
            conn, run_id, after_seq=0, user_id=user.user_id, role=user.role,
            department=user.department, is_department_head=user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if str(progress.get("status") or "").lower() not in _SAVEABLE_STATUSES:
        raise HTTPException(422, "运行还没成功结束，没有可保存的报告")
    run = fetch_one(conn, "SELECT output, author_result_json, agent_trace_json, trace_json, output_object_json, skill_id "
                          "FROM general_runs WHERE run_id = %s", (run_id,)) or {}
    text, sources = report_text_and_sources(conn, run_id, str(run.get("output") or ""), row=run,
                                            user_id=user.user_id, role=user.role)
    text = str(text or "").strip()
    if not text:
        raise HTTPException(422, "这次运行没有报告正文")
    skill = fetch_one(conn, "SELECT skill_name FROM skills WHERE skill_id = %s", (run.get("skill_id"),)) or {}
    title = (str(skill.get("skill_name") or "智能体") + "报告")[:50]
    mcid = _report_mcid(conn, run_id)
    execute(conn, """INSERT INTO mda_medcase_result (id, mcid, agent_id, report_kind, title, content_size,
        content, status, created_by, job_id, job_item_id, kg, sources_json)
        VALUES (%s, %s, %s, 'item', %s, %s, %s, 0, %s, '', '', '[]'::jsonb, %s::jsonb)
        ON CONFLICT (id) DO NOTHING""",
            (run_id, mcid, str(run.get("skill_id") or ""), title, len(text), text,
             str(user.user_id or "")[:40], json.dumps(sources, ensure_ascii=False)))
    saved = fetch_one(conn, "SELECT id FROM mda_medcase_result WHERE id = %s", (run_id,)) is not None
    return {"saved": saved, "report_id": run_id, "report_kind": "item", "title": title, "mcid": mcid}


def delete_report(conn, user: CurrentUser, report_id: str, kind: str | None = None) -> None:
    """删除报告（AI 原文和药师审核内容一起删，不可恢复）；只有发起人或管理员可删。

    报告只是任务结果的展示副本，单项报告的正文还留在运行记录（general_runs）里，
    所以这里只删报告行，不动 batch_jobs / batch_job_items 的任务历史。
    """
    kind = kind if kind in REPORT_KINDS else None
    sql = "SELECT id, created_by FROM mda_medcase_result WHERE id = %s"
    params: list = [report_id]
    if kind:
        sql += " AND report_kind = %s"
        params.append(kind)
    row = fetch_one(conn, sql, tuple(params))
    if not row:
        raise HTTPException(404, "报告不存在")
    if not user.is_admin and str(row.get("created_by") or "") != user.user_id:
        raise HTTPException(404, "报告不存在")
    execute(conn, "DELETE FROM mda_medcase_result WHERE id = %s", (report_id,))
