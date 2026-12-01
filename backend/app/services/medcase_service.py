"""病案主数据（mda_medcase_info）列表、新建、删除，以及病案智能体页读取的明细（mda_medcase_data）。"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any

from fastapi import HTTPException

from app.core.database import execute, fetch_all, fetch_one
from app.schemas.auth import CurrentUser
from app.schemas.patient_record_snapshots import decode_json
from app.services import medcase_categories, medcase_read_state, patient_record_his_structured
from app.services.patient_record_his_mapping import ORDER_SOURCES, map_order
from app.services.patient_record_snapshots import SOURCE_TYPES

VISIT_TYPES = {1, 2}
SORTABLE = {"patient_code", "patient_name", "visit_type", "visit_number", "visit_date",
            "created_at", "updated_at", "userid", "note", "mc_code"}
COLUMNS = ("id, userid, platform_user_id, instid, patient_code, patient_name, visit_type, "
           "visit_number, visit_date, created_at, updated_at, note, mc_code")
FIELD_LIMITS = {"patient_code": 50, "patient_name": 100, "visit_number": 100, "note": 100, "mc_code": 40}
# V_* rows are the per-day expansion of a long-term order (see patient_record_his_mapping.attach_daily_rows).
TYPE_LABELS = {
    "AUXILIARY_EXAMINATION": "辅助检查", "BASIC_INFO": "基本信息", "CHIEF_COMPLAINT": "主诉",
    "DISCHARGE_INFO": "出院情况", "FAMILY_HISTORY": "家族史", "MARITAL_OBSTETRIC_HISTORY": "婚育史",
    "PAST_MEDICAL_HISTORY": "既往史", "PERSONAL_HISTORY": "个人史", "PHYSICAL_EXAMINATION": "体格检查",
    "PRELIMINARY_DIAGNOSIS": "初步诊断", "PRESENT_ILLNESS_HISTORY": "现病史", "TREATMENT_PLAN": "诊疗计划",
    "COURSE_INFO": "病程记录", "LAB_ITEM": "检验项目", "MEDICATION": "药品", "TREATMENT": "诊疗",
    "V_MEDICATION": "药品（每日）", "V_TREATMENT": "诊疗（每日）", "CASE_INFO": "病案摘要",
}
DETAIL_PREVIEW_CHARS = 240
SUMMARY_ORDER = "(data_source = 'SUMMARY') DESC, id"
CLINICAL_PAGE_SIZE = 20
ORDER_GROUP_PAGE_SIZE = 7
ORDER_SOURCE_TIME = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:[T ]([0-9]{2}):([0-9]{2})"
    r"(?::([0-9]{2})(?:\.([0-9]+))?)?(?:Z|[+-]([0-9]{2}):([0-9]{2}))?)?$"
)
CLINICAL_FILTERS = {
    "orders": {"all", "longterm", "temporary"},
    "diagnosis": {"all", "primary", "other"},
    "labs": {"all", "abnormal"},
    "course": {"all", "progress", "admission"},
}
ABNORMAL_FLAGS = {"high", "low", "abnormal", "h", "l", "↑", "↓", "高", "低", "偏高", "偏低", "异常", "阳性", "+", "阳性(+)"}


def _plain(row: dict) -> dict:
    return {k: (v.isoformat() if isinstance(v, (date, datetime)) else str(v) if isinstance(v, uuid.UUID) else v)
            for k, v in row.items()}


def _view(row: dict, user: CurrentUser, owner: str | None = None) -> dict:
    out = _plain(row)
    platform_owner = out.get("platform_user_id")
    allowed = user.is_admin or (
        platform_owner == owner if platform_owner and owner else user.user_id == out.get("userid")
    )
    out["can_edit"] = out["can_delete"] = allowed
    return out


def _trim(value: Any, limit: int) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text[:limit] or None


def _platform_uid(conn, user_id: str) -> str | None:
    row = fetch_one(conn, "SELECT medcase_platform_user_id::text AS owner FROM users WHERE user_id=%s", (user_id,))
    return row["owner"] if row else None


def _case_info_predicate(filters: dict) -> tuple[str, list]:
    clauses, params = [], []
    gender = filters.get("gender")
    gender_text = "CASE WHEN jsonb_typeof(summary->'gender') = 'string' THEN btrim(summary->>'gender') END"
    if gender == "无":
        clauses.append(f"COALESCE(NULLIF({gender_text}, ''), '无') = '无'")
    elif gender in {"男", "女"}:
        clauses.append(f"{gender_text} = %s")
        params.append(gender)
    age = "btrim(summary->>'age')"
    for key, comparison in (("age_min", ">="), ("age_max", "<=")):
        if filters.get(key) is not None:
            clauses.append(f"""(CASE WHEN {age} ~ '^[+]?[0-9]+([.][0-9]+)?([eE][+-]?[0-9]+)?$'
                AND pg_input_is_valid({age}, 'numeric') THEN ({age})::numeric END) {comparison} %s""")
            params.append(filters[key])
    for key in ("department", "diagnosis"):
        if value := (filters.get(key) or "").strip():
            clauses.append(f"jsonb_typeof(summary->'{key}') = 'string' AND summary->>'{key}' ILIKE %s")
            params.append(f"%{value}%")
    admission = filters.get("admission")
    if admission in {"inpatient", "discharged"}:
        # Only an explicit discharge field establishes a stay's current status.
        clauses.append("visit_type = 2 AND summary ? 'discharge_date'")
        empty = "NULLIF(btrim(summary->>'discharge_date'), '') IS NULL"
        clauses.append(empty if admission == "inpatient" else f"NOT ({empty})")
    if not clauses:
        return "", params

    # Match the same selected CASE_INFO and the same legacy JSON encodings as the list projection.
    return f"""EXISTS (SELECT 1 FROM (SELECT (
        SELECT data_json FROM mda_medcase_data
        WHERE mcid = mda_medcase_info.id AND data_type = 'CASE_INFO'
        ORDER BY {SUMMARY_ORDER} LIMIT 1
    ) AS raw) selected
    CROSS JOIN LATERAL (SELECT CASE WHEN jsonb_typeof(raw) = 'string'
        AND pg_input_is_valid(raw #>> '{{}}', 'jsonb') THEN (raw #>> '{{}}')::jsonb ELSE raw END AS decoded) first_pass
    CROSS JOIN LATERAL (SELECT CASE WHEN jsonb_typeof(decoded) = 'string'
        AND pg_input_is_valid(decoded #>> '{{}}', 'jsonb') THEN (decoded #>> '{{}}')::jsonb ELSE decoded END AS summary) case_info
    WHERE {" AND ".join(clauses)})""", params


def _page_by_read_status(conn, user_id, predicate, params, ordering, read_status, offset, page_size):
    page_states = {}
    total = 0
    # The availability check also checks the local snapshot artifacts. Filter
    # in bounded groups, retaining only the states that belong to this page.
    with conn.cursor(name="medcase_read_status_filter") as cursor:
        cursor.execute(f"SELECT id FROM mda_medcase_info WHERE {predicate} ORDER BY {ordering}", tuple(params))
        while rows := cursor.fetchmany(200):
            ids = [row["id"] for row in rows]
            states = medcase_read_state.read_states(conn, user_id, ids, include_detail_count=False)
            for case_id in ids:
                state = states.get(case_id)
                if state is None or not medcase_read_state.matches_filter(state, read_status):
                    continue
                if offset <= total < offset + page_size:
                    page_states[case_id] = state
                total += 1
    rows = fetch_all(conn, f"""SELECT {COLUMNS},
        (SELECT count(*) FROM mda_medcase_data d WHERE d.mcid=i.id) AS read_detail_count
        FROM mda_medcase_info i WHERE i.id=ANY(%s)""",
                     (list(page_states),)) if page_states else []
    by_id = {}
    for row in rows:
        page_states[row["id"]]["detail_count"] = row.pop("read_detail_count")
        by_id[row["id"]] = row
    return [by_id[case_id] for case_id in page_states if case_id in by_id], total, page_states


def list_medcases(conn, user: CurrentUser, filters: dict, *, page: int, page_size: int,
                  order_by: str, order_dir: str) -> dict:
    require_medcase_reader(user)
    where, params = [], []
    owner = _platform_uid(conn, user.user_id)
    if query := (filters.get("q") or "").strip():
        where.append("(" + " OR ".join(f"{key} ILIKE %s" for key in
                     ("patient_name", "patient_code", "visit_number", "mc_code")) + ")")
        params.extend([f"%{query}%"] * 4)
    if filters.get("admission") == "outpatient":
        where.append("visit_type = 1")
    category = filters.get("category_id")
    if category and category != "all":
        clause, values = medcase_categories.category_predicate(category, owner or "")
        where.append(clause)
        params.extend(values)
    for key in ("patient_code", "patient_name", "visit_number", "mc_code"):
        if (filters.get(key) or "").strip():
            where.append(f"{key} ILIKE %s")
            params.append(f"%{filters[key].strip()}%")
    if filters.get("visit_type") in VISIT_TYPES:
        where.append("visit_type = %s")
        params.append(filters["visit_type"])
    for key, clause in (("created_from", "created_at >= %s::date"),
                        ("created_to", "created_at < %s::date + 1"),
                        ("visit_from", "visit_date >= %s::date"),
                        ("visit_to", "visit_date <= %s::date")):
        if filters.get(key):
            where.append(clause)
            params.append(filters[key])
    summary_predicate, summary_params = _case_info_predicate(filters)
    if summary_predicate:
        where.append(summary_predicate)
        params.extend(summary_params)
    predicate = " AND ".join(where) or "TRUE"
    column = order_by if order_by in SORTABLE else "created_at"
    direction = "ASC" if order_dir.lower() == "asc" else "DESC"
    ordering = f"{column} {direction} NULLS LAST, id"
    offset = (page - 1) * page_size
    page_states = None
    if read_status := filters.get("read_status"):
        rows, total, page_states = _page_by_read_status(
            conn, user.user_id, predicate, params, ordering, read_status, offset, page_size,
        )
    else:
        total = fetch_one(conn, f"SELECT count(*) AS n FROM mda_medcase_info WHERE {predicate}", tuple(params))["n"]
        rows = fetch_all(conn, f"""SELECT {COLUMNS} FROM mda_medcase_info WHERE {predicate}
            ORDER BY {ordering} LIMIT %s OFFSET %s""", (*params, page_size, offset))
    items = [_view(row, user, owner) for row in rows]
    medcase_categories.attach(conn, owner or "", items)
    if items:
        read_states = (page_states if page_states is not None else
                       medcase_read_state.read_states(conn, user.user_id, [item["id"] for item in items]))
        summaries = fetch_all(conn, f"""SELECT DISTINCT ON (mcid) mcid, data_json
            FROM mda_medcase_data WHERE mcid = ANY(%s) AND data_type = 'CASE_INFO'
            ORDER BY mcid, {SUMMARY_ORDER}""", ([item["id"] for item in items],))
        by_id = {row["mcid"]: decode_json(row["data_json"])[0] or {} for row in summaries}
        for item in items:
            item["read_state"] = read_states.get(item["id"])
            summary = by_id.get(item["id"], {})
            item.update({key: _clinical_text(summary.get(key)) for key in ("gender", "department", "diagnosis")})
            age = summary.get("age")
            item["age"] = age if type(age) in (int, float) else _clinical_text(age)
            item["bed_number"] = _clinical_text(summary.get("bed_number"))
            item["admission_status"] = ("outpatient" if item.get("visit_type") == 1 else
                ("discharged" if _clinical_text(summary.get("discharge_date")) else "inpatient")
                if item.get("visit_type") == 2 and "discharge_date" in summary else None)
    return {"items": items, "total": total}


def _get(conn, medcase_id: str) -> dict | None:
    return fetch_one(conn, f"SELECT {COLUMNS} FROM mda_medcase_info WHERE id = %s", (medcase_id,))


def _writable(conn, user: CurrentUser, medcase_id: str) -> dict:
    row = _get(conn, medcase_id)
    if not row:
        raise HTTPException(404, "病案不存在")
    if not _view(row, user, _platform_uid(conn, user.user_id))["can_edit"]:
        raise HTTPException(403, "无权修改该病案")
    return row


def create_medcase(conn, user: CurrentUser, payload: dict) -> dict:
    medcase_id = str(uuid.uuid4())
    owner = _platform_uid(conn, user.user_id)
    values = {key: _trim(payload.get(key), limit) for key, limit in FIELD_LIMITS.items()}
    execute(conn, """INSERT INTO mda_medcase_info (id, userid, platform_user_id, patient_code, patient_name,
        visit_type, visit_number, visit_date, note, mc_code, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now())""",
            (medcase_id, user.user_id[:40], owner, values["patient_code"],
             values["patient_name"], payload.get("visit_type") or 1, values["visit_number"],
             payload.get("visit_date"), values["note"], values["mc_code"]))
    category_ids = payload.get("category_ids") or []
    if category_ids:
        if not owner:
            raise HTTPException(403, "当前账号未绑定平台用户")
        medcase_categories.assign(conn, owner, [medcase_id], category_ids, "add")
    return {**_view(_get(conn, medcase_id), user, owner), "category_ids": list(dict.fromkeys(map(str, category_ids)))}


def delete_medcase(conn, user: CurrentUser, medcase_id: str) -> None:
    _writable(conn, user, medcase_id)
    execute(conn, "DELETE FROM mda_medcase_info WHERE id = %s", (medcase_id,))


def can_read_medcases(user: CurrentUser) -> bool:
    """Single medcase read rule (user decision 2026-11-30: every hospital member
    may see every case). Used by the list, every detail read and manual reads, so
    the three entry points cannot drift apart. Same audience as /patient-records
    writers: member or admin, never chat_first."""
    return user.role in {"member", "admin"} and user.access_profile != "chat_first"


def require_medcase_reader(user: CurrentUser) -> None:
    if not can_read_medcases(user):
        raise HTTPException(403, "无权查看病案")


def _readable(conn, user: CurrentUser, medcase_id: str) -> dict:
    require_medcase_reader(user)
    row = _get(conn, medcase_id)
    if not row:
        raise HTTPException(404, "病案不存在")
    return row


def _labelled(row: dict) -> dict:
    out = _plain(row)
    out["source_label"] = SOURCE_TYPES.get(row["data_source"], row["data_source"])
    out["type_label"] = TYPE_LABELS.get(row["data_type"], row["data_type"])
    return out


def medcase_workspace(conn, user: CurrentUser, medcase_id: str) -> dict:
    """Header, detail categories and this user's latest readable copy in the patient-record centre."""
    row = _readable(conn, user, medcase_id)
    counts = fetch_all(conn, """SELECT data_source, count(*) AS n FROM mda_medcase_data
        WHERE mcid = %s GROUP BY data_source ORDER BY data_source""", (medcase_id,))
    summary = fetch_one(conn, """SELECT data_json FROM mda_medcase_data
        WHERE mcid = %s AND data_source = 'SUMMARY' AND data_type = 'CASE_INFO' ORDER BY id LIMIT 1""", (medcase_id,))
    record = medcase_read_state.read_states(conn, user.user_id, [medcase_id]).get(medcase_id)
    if record is None:
        raise HTTPException(404, "病案不存在")
    summary_json = (summary or {}).get("data_json")
    return {
        "medcase": {**_view(row, user, _platform_uid(conn, user.user_id)), "read_state": record},
        "summary": summary_json if isinstance(summary_json, dict) else None,
        "categories": [{"key": c["data_source"], "label": SOURCE_TYPES.get(c["data_source"], c["data_source"]),
                        "count": c["n"]} for c in counts],
        "record": {"version_id": record["version_id"], "encounter_id": record["encounter_id"],
                   "last_read_at": record.get("last_read_at")},
    }


def list_medcase_details(conn, user: CurrentUser, medcase_id: str, *, category: str | None, keyword: str | None,
                         visit_date: str | None, offset: int, limit: int) -> dict:
    _readable(conn, user, medcase_id)
    where, params = ["mcid = %s"], [medcase_id]
    if category:
        where.append("data_source = %s")
        params.append(category)
    if (keyword or "").strip():
        where.append("data_content ILIKE %s")
        params.append(f"%{keyword.strip()}%")
    if visit_date:
        where.append("visit_date = %s::date")
        params.append(visit_date)
    predicate = " AND ".join(where)
    total = fetch_one(conn, f"SELECT count(*) AS n FROM mda_medcase_data WHERE {predicate}", tuple(params))["n"]
    rows = fetch_all(conn, f"""SELECT id, data_source, data_type, visit_date,
        left(data_content, {DETAIL_PREVIEW_CHARS}) AS preview FROM mda_medcase_data WHERE {predicate}
        ORDER BY visit_date DESC NULLS LAST, id LIMIT %s OFFSET %s""", (*params, limit, offset))
    return {"items": [_labelled(row) for row in rows], "total": total}


def get_medcase_detail(conn, user: CurrentUser, medcase_id: str, detail_id: str) -> dict:
    _readable(conn, user, medcase_id)
    row = fetch_one(conn, """SELECT id, data_source, data_type, visit_date, keywords, data_json, data_content,
        header_content, reference_source FROM mda_medcase_data WHERE mcid = %s AND id = %s""", (medcase_id, detail_id))
    if not row:
        raise HTTPException(404, "明细不存在")
    return _labelled(row)


def _clinical_text(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def _lab_fields(raw: dict) -> dict:
    keys = {
        "name": "item_name", "result": "item_value", "unit": "item_unit",
        "reference_range": "reference_range", "abnormal_flag": "abnormal_flag", "report_time": "report_time",
    }
    return {field: str(raw[key]).strip() for field, key in keys.items()
            if type(raw.get(key)) in (str, int, float) and str(raw[key]).strip()}


# 检验行里只描述送检的字段与正文标签；出现其他任何字段或正文行都不能确认“只有送检信息”。
LAB_RESULT_KEYS = ("item_name", "item_name_raw", "item_value", "item_unit", "reference_range", "abnormal_flag",
                   "item_code", "content")
LAB_SUBMISSION_LABELS = {"标本类型", "检验时间", "报告时间", "送检时间", "采样时间", "采集时间", "报告号", "报告单号",
                         "申请单号", "条码号", "标本号"}
_CONTENT_LABEL = re.compile(r"^[-*•]?\s*([^:：]{1,20})[:：]")


def _lab_submission_only(decoded: Any, status: str, content: Any) -> bool:
    """True only when both the JSON and the text carry nothing but submission metadata."""
    if status != "decoded_object" or not isinstance(decoded, dict):
        return False
    if any(type(decoded.get(key)) in (str, int, float) and str(decoded[key]).strip() for key in LAB_RESULT_KEYS):
        return False
    for line in str(content or "").splitlines():
        line = line.strip()
        if not line:
            continue
        label = _CONTENT_LABEL.match(line)
        if not label or label.group(1).strip() not in LAB_SUBMISSION_LABELS:
            return False
    return True


def _clinical_items(row: dict, tab: str, filter_key: str) -> list[dict]:
    base = _plain({
        "detail_id": row["id"], "visit_date": row["visit_date"],
        "data_source": row["data_source"], "data_type": row["data_type"],
        "source_label": SOURCE_TYPES.get(row["data_source"], row["data_source"]),
        "type_label": TYPE_LABELS.get(row["data_type"], row["data_type"]),
    })
    if tab == "course":
        return [{**base, "fields": {"name": SOURCE_TYPES.get(row["data_source"], row["data_source"]),
                                    "preview": row["data_content"]}}]

    decoded, status = decode_json(row["data_json"])
    detail = {**row, "data_json": decoded, "decode_status": status}
    if tab == "orders":
        order = map_order(detail)
        return [{**base, "fields": {**order["fields"], "order_type": order["order_type"]}}]
    if tab == "labs":
        fields = _lab_fields(decoded or {})
        needs_review = not fields.get("name") and not fields.get("result")
        if needs_review and _lab_submission_only(decoded, status, row.get("data_content")):
            # 院内导出里有只带送检信息（报告号、送检时间、标本）的检验行，正文与结构化字段都没有
            # 项目和结果，不作为一行空白显示；条数在 empty_lab_rows 里告诉页面。
            return []
        flag = fields.get("abnormal_flag", "").lower()
        # 整理不出项目或结果的行保留原文入口并标待核；它可能是异常结果，“仅异常”里也列出，除非已明确标为正常。
        if filter_key == "abnormal" and flag not in ABNORMAL_FLAGS and not (needs_review and not flag):
            return []
        return [{**base, "fields": fields, **({"needs_review": True} if needs_review else {})}]

    category = {"primary": "主要诊断", "other": "其他诊断"}.get(filter_key)
    return [{**base, "fields": item["fields"]}
            for item in patient_record_his_structured.map_detail(detail)
            if item["dimension"] == "diagnosis" and (category is None or item["fields"].get("category") == category)]


def _order_start_key(item: dict) -> tuple:
    """Source calendar date/time only; preserve raw display values and timezone dates."""
    fields = item["fields"]
    keys = ("event_time_raw", "execution_date", "start_time", "order_start_date") if "临时" in fields.get("order_type", "") else (
        "start_time", "order_start_date", "event_time_raw", "execution_date")
    value = next((fields[key].strip() for key in keys if isinstance(fields.get(key), str) and fields[key].strip()), "")
    match = ORDER_SOURCE_TIME.fullmatch(value)
    if match:
        year, month, day, hour, minute, second, fraction, zone_hour, zone_minute = match.groups()
        try:
            calendar_date = date(int(year), int(month), int(day)).isoformat()
            if (int(hour or 0) <= 23 and int(minute or 0) <= 59 and int(second or 0) <= 59
                    and int(zone_hour or 0) <= 23 and int(zone_minute or 0) <= 59):
                return (0, calendar_date, f"{hour or '00'}:{minute or '00'}:{second or '00'}.{(fraction or '').rstrip('0')}")
        except ValueError:
            pass
    return (1, "", "")


def list_clinical_details(conn, user: CurrentUser, medcase_id: str, *, tab: str, filter_key: str, page: int,
                          group_by: str | None = None) -> dict:
    _readable(conn, user, medcase_id)
    if group_by is not None and (group_by != "start_date" or tab != "orders"):
        raise HTTPException(422, "仅医嘱支持按开始日期分组")
    if filter_key not in CLINICAL_FILTERS[tab]:
        raise HTTPException(422, "该页签不支持此筛选条件")

    if tab == "orders":
        sources = {"longterm": ("LONGTERM_ORDER",), "temporary": ("TEMPORARY_ORDER",)}.get(filter_key, ORDER_SOURCES)
        condition, params = "data_source = ANY(%s) AND data_type = 'MEDICATION'", (list(sources),)
    elif tab == "labs":
        condition, params = "data_source = 'LABORATORY_REPORT' AND data_type = 'LAB_ITEM'", ()
    elif tab == "course":
        sources = {"progress": ["COURSE_RECORD"], "admission": ["ADMISSION_RECORD"]}.get(
            filter_key, sorted(patient_record_his_structured.NARRATIVE))
        condition, params = "data_source = ANY(%s)", (sources,)
    elif filter_key == "all":
        sources = sorted({"CASE_COVER", *patient_record_his_structured.NARRATIVE})
        condition, params = "(data_source = ANY(%s) OR data_type = 'CASE_INFO')", (sources,)
    else:
        condition, params = "data_source = 'CASE_COVER'", ()

    predicate = f"mcid = %s AND {condition}"
    params = (medcase_id, *params)
    content = {
        "course": f"left(data_content, {DETAIL_PREVIEW_CHARS}) AS data_content",
    }.get(tab, "data_content")
    raw_json = "NULL AS data_json" if tab == "course" else "data_json"
    query = f"""SELECT id, data_source, data_type, visit_date, {raw_json}, {content}
        FROM mda_medcase_data WHERE {predicate} ORDER BY visit_date DESC NULLS LAST, id"""
    if group_by == "start_date":
        items = [item for row in fetch_all(conn, query, params) for item in _clinical_items(row, tab, filter_key)]
        items.sort(key=_order_start_key)
        groups: list[list[dict]] = []
        previous = None
        for item in items:
            key = _order_start_key(item)[:2]
            if key != previous:
                groups.append([])
                previous = key
            groups[-1].append(item)
        offset = (page - 1) * ORDER_GROUP_PAGE_SIZE
        return {"items": [item for group in groups[offset:offset + ORDER_GROUP_PAGE_SIZE] for item in group],
                "total": len(items), "total_groups": len(groups), "page_size": ORDER_GROUP_PAGE_SIZE}
    offset = (page - 1) * CLINICAL_PAGE_SIZE
    if tab == "labs":
        rows = fetch_all(conn, query, params)
        items = [item for row in rows for item in _clinical_items(row, tab, filter_key)]
        empty = sum(1 for row in rows if not _clinical_items(row, tab, "all"))
        return {"items": items[offset:offset + CLINICAL_PAGE_SIZE], "total": len(items), "empty_lab_rows": empty}
    if tab == "diagnosis":
        items = [item for row in fetch_all(conn, query, params) for item in _clinical_items(row, tab, filter_key)]
        return {"items": items[offset:offset + CLINICAL_PAGE_SIZE], "total": len(items)}

    total = fetch_one(conn, f"SELECT count(*) AS n FROM mda_medcase_data WHERE {predicate}", params)["n"]
    rows = fetch_all(conn, query + " LIMIT %s OFFSET %s", (*params, CLINICAL_PAGE_SIZE, offset))
    return {"items": [item for row in rows for item in _clinical_items(row, tab, filter_key)], "total": total}
