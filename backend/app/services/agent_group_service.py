"""智能体组（mda_agent_groups）：仅创建人可管理；成员为有序 skill_id 列表。

组本身也有展示顺序（sort_order，1..n），列表与其他引用处统一按它展示。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import HTTPException

from app.core.database import execute, fetch_all, fetch_one
from app.schemas.auth import CurrentUser

NORMAL = 0
COLUMNS = "id, name, description, status, type, sort_order, created_at, updated_at"


def _view(row: dict) -> dict:
    return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in row.items()}


def list_groups(conn, user: CurrentUser, *, name: str | None, status: int | None,
                page: int, page_size: int) -> dict:
    where, params = ["g.created_by = %s", "g.deleted_at IS NULL", "g.type = %s"], [user.user_id, NORMAL]
    if (name or "").strip():
        where.append("g.name ILIKE %s")
        params.append(f"%{name.strip()}%")
    if status in (1, 2):
        where.append("g.status = %s")
        params.append(status)
    predicate = " AND ".join(where)
    total = fetch_one(conn, f"SELECT count(*) AS n FROM mda_agent_groups g WHERE {predicate}", tuple(params))["n"]
    last_sort_order = fetch_one(conn, """SELECT COALESCE(MAX(sort_order), 0) AS n FROM mda_agent_groups
        WHERE created_by = %s AND type = %s AND deleted_at IS NULL""", (user.user_id, NORMAL))["n"]
    rows = fetch_all(conn, f"""SELECT {', '.join('g.' + c for c in COLUMNS.split(', '))},
        (SELECT count(*) FROM mda_agent_group_members m WHERE m.group_id = g.id) AS member_count
        FROM mda_agent_groups g WHERE {predicate}
        ORDER BY g.sort_order, g.updated_at DESC, g.id LIMIT %s OFFSET %s""",
                    (*params, page_size, (page - 1) * page_size))
    return {"items": [_view(row) for row in rows], "total": total, "last_sort_order": last_sort_order}


def get_group(conn, user: CurrentUser, group_id: str, *, lock: bool = False) -> dict:
    row = fetch_one(conn, f"""SELECT {COLUMNS} FROM mda_agent_groups
        WHERE id = %s AND created_by = %s AND deleted_at IS NULL{' FOR UPDATE' if lock else ''}""",
                    (group_id, user.user_id))
    if not row:
        raise HTTPException(404, "智能体组不存在")
    members = fetch_all(conn, """SELECT m.agent_id, m.idx, s.skill_name AS name
        FROM mda_agent_group_members m LEFT JOIN skills s ON s.skill_id = m.agent_id
        WHERE m.group_id = %s ORDER BY m.idx, m.agent_id""", (group_id,))
    return {**_view(row), "members": members, "member_count": len(members)}


def _next_sort_order(conn, user: CurrentUser) -> int:
    row = fetch_one(conn, """SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_order
        FROM mda_agent_groups WHERE created_by = %s AND type = %s""", (user.user_id, NORMAL))
    return int((row or {}).get("next_order") or 1)


def save_group(conn, user: CurrentUser, payload: dict[str, Any], group_id: str | None = None) -> dict:
    agent_ids = list(dict.fromkeys(a.strip() for a in payload["agent_ids"] if a and a.strip()))
    fields = (payload["name"].strip(), payload.get("description") or "", payload["status"])
    if not fields[0]:
        raise HTTPException(422, "组名不能为空")
    if group_id:
        get_group(conn, user, group_id, lock=True)
        execute(conn, """UPDATE mda_agent_groups SET name = %s, description = %s, status = %s,
            updated_at = now() WHERE id = %s""", (*fields, group_id))
        execute(conn, "DELETE FROM mda_agent_group_members WHERE group_id = %s", (group_id,))
    else:
        group_id = str(uuid.uuid4())
        execute(conn, """INSERT INTO mda_agent_groups (id, name, description, status, type, sort_order, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (group_id, *fields, NORMAL, _next_sort_order(conn, user), user.user_id))
    for idx, agent_id in enumerate(agent_ids):
        execute(conn, """INSERT INTO mda_agent_group_members (group_id, agent_id, idx, created_by)
            VALUES (%s, %s, %s, %s)""", (group_id, agent_id, idx, user.user_id))
    return get_group(conn, user, group_id)


def _renumber(conn, user: CurrentUser) -> None:
    """Renumber this owner's live groups to 1..n in their displayed order."""
    rows = fetch_all(conn, """SELECT id FROM mda_agent_groups
        WHERE created_by = %s AND type = %s AND deleted_at IS NULL
        ORDER BY sort_order, updated_at DESC, id""", (user.user_id, NORMAL))
    for position, row in enumerate(rows, start=1):
        execute(conn, "UPDATE mda_agent_groups SET sort_order = %s WHERE id = %s", (position, row["id"]))


def move_group(conn, user: CurrentUser, group_id: str, direction: str) -> None:
    """Swap one position with the neighbouring group and renumber this owner's groups 1..n."""
    if direction not in {"up", "down"}:
        raise HTTPException(400, "排序方向不正确")
    get_group(conn, user, group_id, lock=True)
    siblings = fetch_all(conn, """SELECT id FROM mda_agent_groups
        WHERE created_by = %s AND type = %s AND deleted_at IS NULL
        ORDER BY sort_order, updated_at DESC, id""", (user.user_id, NORMAL))
    index = next((i for i, row in enumerate(siblings) if row["id"] == group_id), -1)
    target = index - 1 if direction == "up" else index + 1
    if index < 0 or target < 0 or target >= len(siblings):
        return
    siblings[index], siblings[target] = siblings[target], siblings[index]
    for position, row in enumerate(siblings, start=1):
        execute(conn, "UPDATE mda_agent_groups SET sort_order = %s WHERE id = %s", (position, row["id"]))


def delete_group(conn, user: CurrentUser, group_id: str) -> None:
    get_group(conn, user, group_id, lock=True)
    execute(conn, "UPDATE mda_agent_groups SET deleted_at = now(), updated_at = now() WHERE id = %s", (group_id,))
    _renumber(conn, user)
