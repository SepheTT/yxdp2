"""Personal categories shared by case management and signed imports."""
from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException

from app.core.database import execute, fetch_all, fetch_one


def identity(conn, user_id: str) -> dict:
    row = fetch_one(conn, """SELECT medcase_platform_user_id::text AS owner, btrim(med_ext_id) AS external_id
        FROM users WHERE user_id=%s AND is_active""", (user_id,))
    if not row:
        raise HTTPException(403, "当前账号未绑定平台用户")
    return row


def validate_categories(conn, owner: str, values: list[UUID]) -> list[str]:
    ids = list(dict.fromkeys(str(value) for value in values))
    if ids:
        rows = fetch_all(conn, """SELECT id FROM medcase_user_categories
            WHERE user_id=%s AND id=ANY(%s::uuid[]) ORDER BY id FOR KEY SHARE""", (owner, ids))
        if len(rows) != len(ids):
            raise HTTPException(404, "分类不存在")
    return ids


def list_categories(conn, owner: str) -> list[dict]:
    return fetch_all(conn, """SELECT id, name, parent_id, sort_order FROM medcase_user_categories
        WHERE user_id=%s ORDER BY sort_order, name, id""", (owner,))


def assign(
    conn, owner: str, medcase_ids: list[str], category_ids: list[UUID], mode: str,
    *, source_category_id: UUID | None = None,
) -> None:
    # Case management already restricts all reads to authenticated standard
    # members/admins. Its read scope is all existing case rows.
    ids = list(dict.fromkeys(medcase_ids))
    execute(conn, "SELECT pg_advisory_xact_lock(hashtextextended(%s, 73921004))", (owner,))
    rows = fetch_all(conn, "SELECT id FROM mda_medcase_info WHERE id=ANY(%s) ORDER BY id FOR KEY SHARE", (ids,))
    if len(rows) != len(ids):
        raise HTTPException(404, "病案不存在或无权访问")
    if mode == "move":
        if source_category_id is None:
            raise HTTPException(422, "请选择要移出的分类")
        if len(category_ids) != 1 or category_ids[0] == source_category_id:
            raise HTTPException(422, "请选择一个不同的目标分类")
        target_id = category_ids[0]
        validate_categories(conn, owner, [source_category_id, target_id])
        execute(conn, """WITH moved AS (
            DELETE FROM medcase_user_category_links
            WHERE user_id=%s AND category_id=%s AND medcase_id=ANY(%s)
            RETURNING user_id, medcase_id
        ) INSERT INTO medcase_user_category_links(user_id, category_id, medcase_id)
        SELECT user_id, %s, medcase_id FROM moved
        ON CONFLICT DO NOTHING""", (owner, source_category_id, ids, target_id))
        return
    categories = validate_categories(conn, owner, category_ids)
    if mode == "replace":
        execute(conn, "DELETE FROM medcase_user_category_links WHERE user_id=%s AND medcase_id=ANY(%s)", (owner, ids))
    if mode == "remove":
        execute(conn, """DELETE FROM medcase_user_category_links
            WHERE user_id=%s AND medcase_id=ANY(%s) AND category_id=ANY(%s::uuid[])""", (owner, ids, categories))
    if categories and mode in {"add", "replace"}:
        execute(conn, """INSERT INTO medcase_user_category_links(user_id, category_id, medcase_id)
            SELECT %s, c, m FROM unnest(%s::uuid[]) c CROSS JOIN unnest(%s::varchar[]) m
            ON CONFLICT DO NOTHING""", (owner, categories, ids))


def attach(conn, owner: str, rows: list[dict]) -> None:
    if not rows:
        return
    links = fetch_all(conn, """SELECT medcase_id, category_id::text AS category_id
        FROM medcase_user_category_links WHERE user_id=%s AND medcase_id=ANY(%s) ORDER BY category_id""",
        (owner, [row["id"] for row in rows]))
    by_id: dict[str, list[str]] = {}
    for link in links:
        by_id.setdefault(link["medcase_id"], []).append(link["category_id"])
    for row in rows:
        row["category_ids"] = by_id.get(row["id"], [])


def category_predicate(value: str, owner: str) -> tuple[str, tuple]:
    if value == "uncategorized":
        return """NOT EXISTS (SELECT 1 FROM medcase_user_category_links l
            WHERE l.user_id=%s AND l.medcase_id=mda_medcase_info.id)""", (owner,)
    try:
        category_id = UUID(value)
    except ValueError as exc:
        raise HTTPException(422, "分类 ID 格式错误") from exc
    return """EXISTS (WITH RECURSIVE branch AS (
        SELECT id FROM medcase_user_categories WHERE user_id=%s AND id=%s
        UNION SELECT c.id FROM medcase_user_categories c JOIN branch b ON c.parent_id=b.id WHERE c.user_id=%s
    ) SELECT 1 FROM medcase_user_category_links l JOIN branch b ON l.category_id=b.id
        WHERE l.user_id=%s AND l.medcase_id=mda_medcase_info.id)""", (owner, category_id, owner, owner)
