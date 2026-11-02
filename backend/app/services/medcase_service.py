"""病案主数据（mda_medcase_info）列表与增删改。"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from fastapi import HTTPException

from app.core.database import execute, fetch_all, fetch_one
from app.schemas.auth import CurrentUser

VISIT_TYPES = {1, 2}
SORTABLE = {"patient_code", "patient_name", "visit_type", "visit_number", "visit_date",
            "created_at", "updated_at", "userid", "note", "mc_code"}
COLUMNS = ("id, userid, platform_user_id, instid, patient_code, patient_name, visit_type, "
           "visit_number, visit_date, created_at, updated_at, note, mc_code")
FIELD_LIMITS = {"patient_code": 50, "patient_name": 100, "visit_number": 100, "note": 100, "mc_code": 40}


def _view(row: dict, user: CurrentUser) -> dict:
    out = {k: (v.isoformat() if isinstance(v, (date, datetime)) else str(v) if isinstance(v, uuid.UUID) else v)
           for k, v in row.items()}
    allowed = user.is_admin or user.user_id in (out.get("userid"), out.get("platform_user_id"))
    out["can_edit"] = out["can_delete"] = allowed
    return out


def _trim(value: Any, limit: int) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text[:limit] or None


def _platform_uid(user_id: str) -> str | None:
    try:
        return str(uuid.UUID(user_id))
    except ValueError:
        return None


def list_medcases(conn, user: CurrentUser, filters: dict, *, page: int, page_size: int,
                  order_by: str, order_dir: str) -> dict:
    where, params = [], []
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
    predicate = " AND ".join(where) or "TRUE"
    column = order_by if order_by in SORTABLE else "created_at"
    direction = "ASC" if order_dir.lower() == "asc" else "DESC"
    total = fetch_one(conn, f"SELECT count(*) AS n FROM mda_medcase_info WHERE {predicate}", tuple(params))["n"]
    rows = fetch_all(conn, f"""SELECT {COLUMNS} FROM mda_medcase_info WHERE {predicate}
        ORDER BY {column} {direction} NULLS LAST, id LIMIT %s OFFSET %s""",
                     (*params, page_size, (page - 1) * page_size))
    return {"items": [_view(row, user) for row in rows], "total": total}


def _get(conn, medcase_id: str) -> dict | None:
    return fetch_one(conn, f"SELECT {COLUMNS} FROM mda_medcase_info WHERE id = %s", (medcase_id,))


def _writable(conn, user: CurrentUser, medcase_id: str) -> dict:
    row = _get(conn, medcase_id)
    if not row:
        raise HTTPException(404, "病案不存在")
    if not _view(row, user)["can_edit"]:
        raise HTTPException(403, "无权修改该病案")
    return row


def create_medcase(conn, user: CurrentUser, payload: dict) -> dict:
    medcase_id = str(uuid.uuid4())
    values = {key: _trim(payload.get(key), limit) for key, limit in FIELD_LIMITS.items()}
    execute(conn, """INSERT INTO mda_medcase_info (id, userid, platform_user_id, patient_code, patient_name,
        visit_type, visit_number, visit_date, note, mc_code, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now())""",
            (medcase_id, user.user_id[:40], _platform_uid(user.user_id), values["patient_code"],
             values["patient_name"], payload.get("visit_type") or 1, values["visit_number"],
             payload.get("visit_date"), values["note"], values["mc_code"]))
    return _view(_get(conn, medcase_id), user)


def update_medcase(conn, user: CurrentUser, medcase_id: str, payload: dict) -> dict:
    _writable(conn, user, medcase_id)
    assignments, params = ["updated_at = now()"], []
    for key, value in payload.items():
        assignments.append(f"{key} = %s")
        params.append(_trim(value, FIELD_LIMITS[key]) if key in FIELD_LIMITS else value)
    execute(conn, f"UPDATE mda_medcase_info SET {', '.join(assignments)} WHERE id = %s", (*params, medcase_id))
    return _view(_get(conn, medcase_id), user)


def delete_medcase(conn, user: CurrentUser, medcase_id: str) -> None:
    _writable(conn, user, medcase_id)
    execute(conn, "DELETE FROM mda_medcase_info WHERE id = %s", (medcase_id,))
