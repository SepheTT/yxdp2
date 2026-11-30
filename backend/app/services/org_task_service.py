"""协作任务中心业务服务（任务 → 执行人 → 产物）。

状态机（英文码入库，中文只在界面展示）::

    执行人维度（org_task_assignees.status）
        待接收 pending --启动--> 进行中 in_progress --提交产物--> 待确认 submitted
        待确认 submitted --验收通过--> 已完成 completed
        待确认 submitted --驳回--> 进行中 in_progress（可再次提交）

    任务维度（org_tasks.status）由执行人状态聚合
        全部 completed → completed；任一 submitted → submitted；
        任一 in_progress 或已有人 completed（未全完）→ in_progress；
        否则 pending；创建人取消后固定 cancelled。

本仓库没有组织模型：候选执行人＝全部启用用户（含本人）；org_id 一律留空。
"""
from __future__ import annotations

import uuid

from fastapi import HTTPException

from app.core.database import execute, fetch_all, fetch_one

OPEN_TASK_STATUSES = ("pending", "in_progress", "submitted")
ASSIGNEE_STATUSES = ("pending", "in_progress", "submitted", "completed")
TASK_STATUSES = ("pending", "in_progress", "submitted", "completed", "cancelled")
MAX_ASSIGNEES = 50


def uid() -> str:
    return str(uuid.uuid4())


def _member(row: dict, *, user_id: str) -> dict:
    return {
        "user_id": row["user_id"],
        "name": row.get("display_name") or row.get("username"),
        "avatar_url": None,
        "hospital": None,
        "department": row.get("department"),
        "title": None,
        "role": row.get("role"),
        "org_ids": [],
        "org_names": [],
        "is_self": row["user_id"] == user_id,
    }


def candidate_members(conn, *, user_id: str, keyword: str = "") -> list[dict]:
    """可指派执行人：全部启用用户；关键字按姓名/账号过滤（本人始终排在前面）。"""
    clause, params = "is_active IS TRUE", []
    text = (keyword or "").strip()
    if text:
        clause += " AND (COALESCE(display_name,'') ILIKE %s OR username ILIKE %s)"
        params += [f"%{text}%", f"%{text}%"]
    rows = fetch_all(
        conn,
        f"SELECT user_id, username, display_name, role, department FROM users WHERE {clause} "
        "ORDER BY user_id = %s DESC, COALESCE(display_name, username)",
        (*params, user_id),
    )
    return [_member(row, user_id=user_id) for row in rows]


def _validate_assignees(conn, assignee_ids: list[str]) -> list[str]:
    wanted = list(dict.fromkeys(str(item or "").strip() for item in assignee_ids))
    if not wanted or any(not item for item in wanted):
        raise HTTPException(422, "请选择执行人")
    if len(wanted) > MAX_ASSIGNEES:
        raise HTTPException(422, f"执行人最多 {MAX_ASSIGNEES} 人")
    rows = fetch_all(conn, "SELECT user_id FROM users WHERE is_active IS TRUE AND user_id = ANY(%s)", (wanted,))
    known = {row["user_id"] for row in rows}
    if any(item not in known for item in wanted):
        raise HTTPException(422, "执行人不存在或账号已停用")
    return wanted


TASK_SELECT = """
    SELECT t.id, t.org_id, t.title, t.content, t.status, t.priority, t.creator_id, t.due_at,
           t.assignee_total, t.assignee_done, t.submission_total, t.created_at, t.updated_at,
           t.completed_at, t.last_activity_at, u.display_name AS creator_name
    FROM org_tasks t LEFT JOIN users u ON u.user_id = t.creator_id
"""


def _visible_task(conn, task_id: str, user_id: str) -> dict:
    task = fetch_one(conn, TASK_SELECT + " WHERE t.id=%s", (task_id,))
    if not task:
        raise HTTPException(404, "任务不存在")
    if task["creator_id"] == user_id:
        return task
    if not _assignee_row(conn, task_id, user_id):
        raise HTTPException(403, "无权访问该任务")
    return task


def _assignee_row(conn, task_id: str, user_id: str) -> dict | None:
    return fetch_one(conn, "SELECT * FROM org_task_assignees WHERE task_id=%s AND assignee_id=%s",
                     (task_id, user_id))


def aggregate_status(buckets: dict[str, int], current: str | None) -> str:
    """任务状态只由执行人状态聚合；已取消是终态，不参与聚合。"""
    if current == "cancelled":
        return "cancelled"
    total = sum(buckets.values())
    done = buckets.get("completed", 0)
    if total and done == total:
        return "completed"
    if buckets.get("submitted"):
        return "submitted"
    if buckets.get("in_progress") or done:
        return "in_progress"
    return "pending"


def recompute_task_status(conn, task_id: str) -> str:
    buckets = {
        row["status"]: int(row["n"])
        for row in fetch_all(
            conn, "SELECT status, count(*) AS n FROM org_task_assignees WHERE task_id=%s GROUP BY status",
            (task_id,),
        )
    }
    submitted = fetch_one(conn, "SELECT count(*) AS n FROM org_task_submissions WHERE task_id=%s", (task_id,))
    current = fetch_one(conn, "SELECT status FROM org_tasks WHERE id=%s", (task_id,))
    status = aggregate_status(buckets, (current or {}).get("status"))
    execute(
        conn,
        """UPDATE org_tasks SET status=%s, assignee_total=%s, assignee_done=%s, submission_total=%s,
               last_activity_at=now(), updated_at=now(),
               completed_at=CASE WHEN %s='completed' THEN COALESCE(completed_at, now()) ELSE NULL END
           WHERE id=%s""",
        (status, sum(buckets.values()), buckets.get("completed", 0), int((submitted or {}).get("n") or 0),
         status, task_id),
    )
    return status


def create_task(conn, *, user_id: str, title: str, content: str = "", assignee_ids: list[str],
                due_at=None) -> dict:
    clean_title = str(title or "").strip()
    if not clean_title:
        raise HTTPException(422, "任务标题不能为空")
    members = _validate_assignees(conn, assignee_ids)
    task_id = uid()
    execute(
        conn,
        """INSERT INTO org_tasks (id, org_id, title, content, status, priority, creator_id, due_at,
               assignee_total, last_activity_at)
           VALUES (%s, NULL, %s, %s, 'pending', 1, %s, %s, %s, now())""",
        (task_id, clean_title[:255], str(content or ""), user_id, due_at, len(members)),
    )
    for member in members:
        execute(
            conn,
            """INSERT INTO org_task_assignees (id, task_id, assignee_id, assignee_org_id, status)
               VALUES (%s, %s, %s, NULL, 'pending')""",
            (uid(), task_id, member),
        )
    recompute_task_status(conn, task_id)
    return task_detail(conn, task_id=task_id, user_id=user_id)


def task_detail(conn, *, task_id: str, user_id: str) -> dict:
    task = _visible_task(conn, task_id, user_id)
    assignees = fetch_all(
        conn,
        """SELECT a.id, a.assignee_id, a.status, a.submission_count, a.accepted_at,
                  a.last_submitted_at, a.completed_at, u.display_name AS name, u.department
           FROM org_task_assignees a LEFT JOIN users u ON u.user_id = a.assignee_id
           WHERE a.task_id=%s ORDER BY a.created_at, a.assignee_id""",
        (task_id,),
    )
    for assignee in assignees:
        assignee["avatar_url"] = None
        assignee["hospital"] = None
    submissions = fetch_all(
        conn,
        """SELECT s.id, s.task_id, s.assignee_id, s.version, s.content, s.attachments,
                  s.review_status, s.review_comment, s.reviewed_by, s.reviewed_at, s.created_at,
                  u.display_name AS assignee_name
           FROM org_task_submissions s LEFT JOIN users u ON u.user_id = s.assignee_id
           WHERE s.task_id=%s ORDER BY s.created_at DESC, s.version DESC""",
        (task_id,),
    )
    for submission in submissions:
        submission["attachments"] = _attachments(submission.get("attachments"))

    mine = next((item for item in assignees if item["assignee_id"] == user_id), None)
    is_creator = task["creator_id"] == user_id
    open_task = task["status"] in OPEN_TASK_STATUSES
    return {
        "task": task,
        "assignees": assignees,
        "submissions": submissions,
        "my": mine,
        "can": {
            "accept": bool(mine) and open_task and mine["status"] == "pending",
            "submit": bool(mine) and open_task and mine["status"] != "completed",
            "review": bool(is_creator) and open_task
            and any(item["review_status"] == "pending" for item in submissions),
            "cancel": bool(is_creator) and open_task,
        },
    }


def _attachments(value) -> list[dict]:
    if isinstance(value, list):
        items = value
    elif isinstance(value, str):
        import json

        try:
            items = json.loads(value)
        except ValueError:
            items = []
    else:
        items = []
    return [
        {"name": str(item.get("name") or ""), "url": str(item.get("url") or ""),
         "size": int(item.get("size") or 0)}
        for item in items if isinstance(item, dict)
    ]


ASSIGNED_LIST_SQL = """
    SELECT t.id, t.title, t.content, t.status, t.priority, t.org_id, t.creator_id, t.due_at,
           t.assignee_total, t.assignee_done, t.submission_total, t.created_at, t.updated_at,
           t.completed_at, u.display_name AS creator_name,
           a.status AS my_status, a.submission_count AS my_submission_count,
           (a.status <> 'completed' AND t.due_at IS NOT NULL AND t.due_at < now()) AS is_overdue
    FROM org_task_assignees a JOIN org_tasks t ON t.id = a.task_id
    LEFT JOIN users u ON u.user_id = t.creator_id
"""
CREATED_LIST_SQL = """
    SELECT t.id, t.title, t.content, t.status, t.priority, t.org_id, t.creator_id, t.due_at,
           t.assignee_total, t.assignee_done, t.submission_total, t.created_at, t.updated_at,
           t.completed_at, u.display_name AS creator_name,
           (SELECT count(*) FROM org_task_assignees a2 WHERE a2.task_id=t.id AND a2.status='submitted')
               AS pending_review_count,
           (t.status IN ('pending','in_progress','submitted') AND t.due_at IS NOT NULL AND t.due_at < now())
               AS is_overdue
    FROM org_tasks t LEFT JOIN users u ON u.user_id = t.creator_id
"""
LIST_ORDER = """
    ORDER BY CASE WHEN t.status IN ('pending','in_progress','submitted') THEN 0 ELSE 1 END,
             (t.due_at IS NULL), t.due_at ASC, t.updated_at DESC
"""


def list_tasks(conn, *, user_id: str, scope: str = "assigned", status: str | None = None,
               keyword: str = "", offset: int = 0, limit: int = 20) -> tuple[list[dict], int]:
    if scope not in ("assigned", "created"):
        raise HTTPException(422, "任务范围参数无效")
    allowed = ASSIGNEE_STATUSES if scope == "assigned" else TASK_STATUSES
    if status and status not in allowed:
        raise HTTPException(422, "状态筛选值无效")
    if scope == "assigned":
        conditions, params = ["a.assignee_id=%s"], [user_id]
        status_column = "a.status"
        base = ASSIGNED_LIST_SQL
        count_base = "SELECT count(*) AS n FROM org_task_assignees a JOIN org_tasks t ON t.id=a.task_id"
    else:
        conditions, params = ["t.creator_id=%s"], [user_id]
        status_column = "t.status"
        base = CREATED_LIST_SQL
        count_base = "SELECT count(*) AS n FROM org_tasks t"
    if status:
        conditions.append(f"{status_column}=%s")
        params.append(status)
    text = (keyword or "").strip()
    if text:
        conditions.append("(t.title ILIKE %s OR t.content ILIKE %s)")
        params += [f"%{text}%", f"%{text}%"]
    where = " WHERE " + " AND ".join(conditions)
    items = fetch_all(conn, base + where + LIST_ORDER + " LIMIT %s OFFSET %s", (*params, limit, offset))
    total = fetch_one(conn, count_base + where, tuple(params))
    return items, int((total or {}).get("n") or 0)


def task_stats(conn, *, user_id: str, scope: str = "assigned") -> dict:
    if scope not in ("assigned", "created"):
        raise HTTPException(422, "任务范围参数无效")
    if scope == "assigned":
        status_rows = fetch_all(
            conn, "SELECT status, count(*) AS n FROM org_task_assignees WHERE assignee_id=%s GROUP BY status",
            (user_id,))
        overdue = fetch_one(
            conn,
            """SELECT count(*) AS n FROM org_task_assignees a JOIN org_tasks t ON t.id=a.task_id
               WHERE a.assignee_id=%s AND a.status<>'completed' AND t.due_at IS NOT NULL AND t.due_at < now()""",
            (user_id,))
        pending_review = None
    else:
        status_rows = fetch_all(
            conn, "SELECT status, count(*) AS n FROM org_tasks WHERE creator_id=%s GROUP BY status", (user_id,))
        overdue = fetch_one(
            conn,
            """SELECT count(*) AS n FROM org_tasks WHERE creator_id=%s
               AND status IN ('pending','in_progress','submitted')
               AND due_at IS NOT NULL AND due_at < now()""",
            (user_id,))
        pending_review = fetch_one(
            conn,
            """SELECT count(*) AS n FROM org_task_assignees a JOIN org_tasks t ON t.id=a.task_id
               WHERE t.creator_id=%s AND a.status='submitted'""",
            (user_id,))
    buckets = {row["status"]: int(row["n"]) for row in status_rows}
    stats = {key: 0 for key in TASK_STATUSES}
    stats.update({key: value for key, value in buckets.items() if key in stats})
    stats["total"] = sum(buckets.values())
    stats["overdue"] = int((overdue or {}).get("n") or 0)
    stats["pending_review"] = int((pending_review or {}).get("n") or 0)
    return stats


def accept_task(conn, *, task_id: str, user_id: str) -> dict:
    task = _visible_task(conn, task_id, user_id)
    if task["status"] == "cancelled":
        raise HTTPException(400, "任务已取消，无法启动")
    mine = _assignee_row(conn, task_id, user_id)
    if not mine:
        raise HTTPException(403, "只有执行人可以启动")
    if mine["status"] != "pending":
        raise HTTPException(400, "任务已开始处理，无需重复启动")
    execute(conn, """UPDATE org_task_assignees SET status='in_progress', accepted_at=now(), updated_at=now()
                     WHERE id=%s""", (mine["id"],))
    recompute_task_status(conn, task_id)
    return task_detail(conn, task_id=task_id, user_id=user_id)


def submit_artifact(conn, *, task_id: str, user_id: str, content: str = "",
                    attachments: list[dict] | None = None) -> dict:
    import json

    task = _visible_task(conn, task_id, user_id)
    if task["status"] == "cancelled":
        raise HTTPException(400, "任务已取消，无法提交产物")
    mine = _assignee_row(conn, task_id, user_id)
    if not mine:
        raise HTTPException(403, "只有执行人可以提交产物")
    if mine["status"] == "completed":
        raise HTTPException(400, "任务已验收完成，无需再次提交")
    clean = str(content or "").strip()
    files = _attachments(attachments or [])
    if not clean and not files:
        raise HTTPException(422, "请填写产物说明或上传产物文件")
    version = int(mine["submission_count"]) + 1
    execute(
        conn,
        """INSERT INTO org_task_submissions (id, task_id, assignee_id, version, content, attachments, review_status)
           VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'pending')""",
        (uid(), task_id, user_id, version, clean, json.dumps(files, ensure_ascii=False)),
    )
    execute(
        conn,
        """UPDATE org_task_assignees SET status='submitted', submission_count=%s, last_submitted_at=now(),
               accepted_at=COALESCE(accepted_at, now()), updated_at=now() WHERE id=%s""",
        (version, mine["id"]),
    )
    recompute_task_status(conn, task_id)
    return task_detail(conn, task_id=task_id, user_id=user_id)


def review_submission(conn, *, task_id: str, submission_id: str, user_id: str,
                      action: str, comment: str = "") -> dict:
    task = _visible_task(conn, task_id, user_id)
    if task["creator_id"] != user_id:
        raise HTTPException(403, "只有任务创建人可以验收产物")
    if task["status"] == "cancelled":
        raise HTTPException(400, "任务已取消，无法验收")
    submission = fetch_one(conn, "SELECT * FROM org_task_submissions WHERE id=%s AND task_id=%s",
                           (submission_id, task_id))
    if not submission:
        raise HTTPException(404, "产物记录不存在")
    if submission["review_status"] != "pending":
        raise HTTPException(400, "该产物已验收，无需重复操作")
    if action not in ("approve", "reject"):
        raise HTTPException(422, "验收动作无效")
    clean = str(comment or "").strip()
    if action == "reject" and not clean:
        raise HTTPException(422, "驳回时必须填写原因")
    approved = action == "approve"
    execute(
        conn,
        """UPDATE org_task_submissions SET review_status=%s, review_comment=%s, reviewed_by=%s, reviewed_at=now()
           WHERE id=%s""",
        ("approved" if approved else "rejected", clean, user_id, submission_id),
    )
    execute(
        conn,
        """UPDATE org_task_assignees SET status=%s,
               completed_at=CASE WHEN %s='completed' THEN now() ELSE NULL END, updated_at=now()
           WHERE task_id=%s AND assignee_id=%s""",
        ("completed" if approved else "in_progress", "completed" if approved else "in_progress",
         task_id, submission["assignee_id"]),
    )
    recompute_task_status(conn, task_id)
    return task_detail(conn, task_id=task_id, user_id=user_id)


def cancel_task(conn, *, task_id: str, user_id: str) -> dict:
    task = _visible_task(conn, task_id, user_id)
    if task["creator_id"] != user_id:
        raise HTTPException(403, "只有任务创建人可以取消任务")
    if task["status"] == "completed":
        raise HTTPException(400, "已完成的任务不能取消")
    if task["status"] == "cancelled":
        raise HTTPException(400, "任务已取消")
    execute(conn, "UPDATE org_tasks SET status='cancelled', updated_at=now() WHERE id=%s", (task_id,))
    return task_detail(conn, task_id=task_id, user_id=user_id)
