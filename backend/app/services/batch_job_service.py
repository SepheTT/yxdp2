"""病案批量智能体任务：创建、控制与查询。执行由 batch_job_worker 推进。"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from app.core.database import execute, fetch_all, fetch_one
from app.core.log import get_logger
from app.schemas.auth import CurrentUser
from app.services import agent_group_service as groups
from app.services.agent_task_service import _encounter_field_key, _load_runnable_version

logger = get_logger(__name__)

ACTIVE = ("待处理", "运行中", "已暂停")
MAX_ITEMS = 10000
TEMPORARY_GROUP = 100
JOB_SELECT = """SELECT j.id, j.job_name, j.status, j.group_id, j.group_name, j.concurrency, j.total_count,
    j.success_count, j.failed_count, j.skipped_count, j.progress, j.scheduled_at, j.is_scheduled,
    j.started_at, j.completed_at, j.error_msg, j.created_at, j.updated_at,
    (SELECT count(*) FROM batch_job_patients p WHERE p.job_id=j.id) AS summary_total,
    (SELECT count(*) FROM batch_job_patients p WHERE p.job_id=j.id AND p.status='已完成') AS summary_done,
    (SELECT count(*) FROM batch_job_patients p WHERE p.job_id=j.id AND p.status='失败') AS summary_failed,
    (SELECT count(*) FROM batch_job_patients p WHERE p.job_id=j.id AND p.status='已跳过') AS summary_skipped,
    COALESCE(GREATEST(0, EXTRACT(EPOCH FROM (COALESCE(j.completed_at, now()) - j.started_at)))::integer, 0) AS duration
    FROM batch_jobs j"""


def uid() -> str:
    return str(uuid.uuid4())


def _view(row: dict) -> dict:
    def plain(v):
        if isinstance(v, (date, datetime)):
            return v.isoformat()
        if isinstance(v, Decimal):
            return float(v)
        return v
    return {k: plain(v) for k, v in row.items()}


def owned_job(conn, user: CurrentUser, job_id: str, *, lock: bool = False) -> dict:
    query = "SELECT j.* FROM batch_jobs j" if lock else JOB_SELECT
    job = fetch_one(conn, query + " WHERE j.id=%s AND j.created_by=%s" + (" FOR UPDATE" if lock else ""),
                    (job_id, user.user_id))
    if not job:
        raise HTTPException(404, "任务不存在")
    return _view(job)


def _medcase_skills(conn, user: CurrentUser, skill_ids: list[str]) -> list[dict]:
    """Same runnable + single-encounter-input checks the executor applies per item."""
    agents = []
    for skill_id in skill_ids:
        row = fetch_one(conn, "SELECT skill_name FROM skills WHERE skill_id=%s", (skill_id,))
        name = row["skill_name"] if row else skill_id
        try:
            version = _load_runnable_version(conn, skill_id=skill_id, skill_version_id=None,
                                             user_id=user.user_id, is_admin=user.is_admin)
            _encounter_field_key(version)
        except ValueError as exc:
            reason = "不接收病案输入" if str(exc) == "agent_task_skill_not_encounter" else f"当前不可运行（{exc}）"
            raise HTTPException(422, f"智能体「{name}」{reason}") from exc
        agents.append({"id": skill_id, "name": name, "version": version})
    return agents


def record_blocks(conn, user: CurrentUser, states: dict, agents: list[dict]) -> list[dict]:
    """Which (病案, 智能体) pairs the mainline launch gate would refuse, with its own message.

    Uses the same checks the run launch applies (record source vs. the skill's
    declared input, classification facts readiness). Batch items launch without a
    pre-run refresh, so the source check runs with ``refreshable=False``.
    """
    from app.services.patient_record_run_context import source_requirement, version_prerequisite

    blocks = []
    for agent in agents:
        version = agent.get("version") or {}
        for case_id, state in states.items():
            version_id = (state or {}).get("version_id")
            if not version_id:
                continue
            try:
                block = (source_requirement(conn, version, [version_id], user_id=user.user_id, refreshable=False)
                         or version_prerequisite(version, conn=conn, record_version_ids=[version_id],
                                                 user_id=user.user_id))
            except HTTPException:
                block = None  # Unreadable records keep the per-item handling at launch.
            if block:
                blocks.append({"medcase_id": case_id, "agent_id": agent["id"], "agent_name": agent["name"],
                               "code": block.get("code"), "message": block.get("message") or "该病历暂不能由这个智能体运行"})
    return blocks


def _job_targets(conn, user: CurrentUser, payload: dict[str, Any]) -> tuple[list[dict], list[dict], dict]:
    """Shared by precheck and create: selected patients, runnable agents, read states."""
    if bool(payload.get("agent_id")) == bool(payload.get("group_id")):
        raise HTTPException(422, "请选择一个智能体或一个智能体组")
    medcase_ids = list(dict.fromkeys(payload["medcase_ids"]))
    patients = fetch_all(conn, "SELECT id, patient_name, mc_code, patient_code FROM mda_medcase_info WHERE id = ANY(%s)",
                         (medcase_ids,))
    if len(patients) != len(medcase_ids):
        raise HTTPException(404, "部分病案不存在")
    from app.services.medcase_read_state import read_states
    states = read_states(conn, user.user_id, medcase_ids)
    patients.sort(key=lambda p: medcase_ids.index(p["id"]))
    return patients, medcase_ids, states


def _job_agents(conn, user: CurrentUser, payload: dict[str, Any], *, lock: bool = False) -> tuple[list[dict], dict | None]:
    """Shared by precheck and create: the runnable agents, and the group when one was chosen."""
    if payload.get("agent_id"):
        return _medcase_skills(conn, user, [payload["agent_id"]]), None
    group = groups.get_group(conn, user, payload["group_id"], lock=lock)
    if group["status"] != 1 or not group["members"]:
        raise HTTPException(422, "请选择启用且包含成员的智能体组")
    return _medcase_skills(conn, user, [m["agent_id"] for m in group["members"]]), group


def _check_item_count(patients: list[dict], agents: list[dict]) -> int:
    total = len(patients) * len(agents)
    if total > MAX_ITEMS:
        raise HTTPException(422, f"任务明细不能超过 {MAX_ITEMS} 条")
    return total


def precheck_job(conn, user: CurrentUser, payload: dict[str, Any]) -> dict:
    """Before submit, the same read-only checks as create: refusals raise the same errors;
    pairs that cannot run and records not yet read are listed so the dialog can mark them."""
    patients, medcase_ids, states = _job_targets(conn, user, payload)
    agents, _ = _job_agents(conn, user, payload)
    _check_item_count(patients, agents)
    unread = [case_id for case_id in medcase_ids if not states.get(case_id, {}).get("version_id")]
    return {"blocked": record_blocks(conn, user, states, agents), "unread_ids": unread}


def create_job(conn, user: CurrentUser, payload: dict[str, Any]) -> dict:
    request_id = payload.pop("request_id")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    execute(conn, "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{user.user_id}:{request_id}",))
    previous = fetch_one(conn, "SELECT id, request_hash FROM batch_jobs WHERE created_by=%s AND request_id=%s",
                         (user.user_id, request_id))
    if previous:
        if previous["request_hash"] != digest:
            raise HTTPException(409, "同一提交标识的参数不一致")
        return owned_job(conn, user, previous["id"])
    patients, medcase_ids, states = _job_targets(conn, user, payload)
    unread_count = sum(not states.get(case_id, {}).get("version_id") for case_id in medcase_ids)
    if unread_count:
        raise HTTPException(409, f"所选病案中有 {unread_count} 份尚未成功读入，请读入并等待整理完成后再提交")
    agents, group = _job_agents(conn, user, payload, lock=True)
    total = _check_item_count(patients, agents)
    if group is None:
        group_id, group_name = uid(), agents[0]["name"]
        execute(conn, """INSERT INTO mda_agent_groups (id, name, status, type, created_by)
            VALUES (%s, %s, 1, %s, %s)""", (group_id, group_name[:255], TEMPORARY_GROUP, user.user_id))
        execute(conn, """INSERT INTO mda_agent_group_members (group_id, agent_id, idx, created_by)
            VALUES (%s, %s, 0, %s)""", (group_id, agents[0]["id"], user.user_id))
    else:
        group_id, group_name = group["id"], group["name"]
    job_id = uid()
    execute(conn, """INSERT INTO batch_jobs (id, job_name, group_id, group_name, patient_ids, concurrency,
        total_count, scheduled_at, is_scheduled, created_by, request_id, request_hash)
        VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s)""",
            (job_id, payload["job_name"].strip(), group_id, group_name, json.dumps(medcase_ids),
             payload["concurrency"], total, payload.get("scheduled_at"), payload.get("scheduled_at") is not None,
             user.user_id, request_id, digest))
    # Pairs the launch gate would refuse are recorded as not run, with the gate's own
    # message, instead of being dispatched only to fail later.
    blocked = {(b["medcase_id"], b["agent_id"]): b["message"] for b in record_blocks(conn, user, states, agents)}
    for patient in patients:
        code = patient.get("mc_code") or patient.get("patient_code")
        execute(conn, """INSERT INTO batch_job_patients (id, job_id, patient_id, patient_name, patient_code, report_id)
            VALUES (%s, %s, %s, %s, %s, %s)""", (uid(), job_id, patient["id"], patient.get("patient_name"), code, uid()))
        for idx, agent in enumerate(agents):
            reason = blocked.get((patient["id"], agent["id"]))
            execute(conn, """INSERT INTO batch_job_items (id, job_id, patient_id, patient_name, patient_code,
                agent_id, agent_name, idx, status, error_msg, completed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s THEN now() END)""",
                    (uid(), job_id, patient["id"], patient.get("patient_name"), code, agent["id"], agent["name"], idx,
                     "已跳过" if reason else "待处理", f"未运行：{reason}" if reason else None, bool(reason)))
    if blocked:
        refresh_counts(conn, job_id)
    logger.info("批量任务已创建 job=%s 病案=%d 智能体=%d 明细=%d", job_id, len(patients), len(agents), total)
    return owned_job(conn, user, job_id)


def refresh_counts(conn, job_id: str) -> None:
    execute(conn, """UPDATE batch_jobs j SET success_count=c.ok, failed_count=c.failed, skipped_count=c.skipped,
        progress=round(100.0*(c.ok+c.failed+c.skipped)/GREATEST(j.total_count,1), 2), updated_at=now()
        FROM (SELECT count(*) FILTER (WHERE status='已完成') AS ok, count(*) FILTER (WHERE status='失败') AS failed,
              count(*) FILTER (WHERE status='已跳过') AS skipped FROM batch_job_items WHERE job_id=%s) c
        WHERE j.id=%s""", (job_id, job_id))


TRANSITIONS = {"pause": (("运行中",), "已暂停"), "continue": (("已暂停",), "运行中"),
               "stop": (ACTIVE, "已停止")}


def control_job(conn, user: CurrentUser, job_id: str, action: str) -> dict:
    if action not in TRANSITIONS:
        raise HTTPException(404, "操作不存在")
    job = owned_job(conn, user, job_id, lock=True)
    allowed, target = TRANSITIONS[action]
    if job["status"] != target and job["status"] not in allowed:
        raise HTTPException(409, "当前任务状态不允许此操作")
    execute(conn, """UPDATE batch_jobs SET status=%s, updated_at=now(),
        completed_at=CASE WHEN %s='已停止' THEN now() ELSE completed_at END WHERE id=%s""", (target, target, job_id))
    logger.info("批量任务人工操作 job=%s action=%s status=%s", job_id, action, target)
    if action == "stop":
        for table in ("batch_job_items", "batch_job_summary_nodes"):
            extra = ", execution_token=NULL, lease_until=NULL" if table == "batch_job_summary_nodes" else ""
            execute(conn, f"""UPDATE {table} SET status='已跳过', completed_at=now(), error_msg='用户停止'{extra}
                WHERE job_id=%s AND status IN ('待处理','运行中')""", (job_id,))
        execute(conn, """UPDATE batch_job_patients SET status='已跳过', completed_at=now(), error_msg='用户停止'
            WHERE job_id=%s AND status IN ('待处理','运行中')""", (job_id,))
    refresh_counts(conn, job_id)
    return owned_job(conn, user, job_id)


def _filters(user: CurrentUser, filters: dict) -> tuple[str, list]:
    clauses, params = ["j.created_by=%s"], [user.user_id]
    for name in ("job_name", "group_name"):
        if (filters.get(name) or "").strip():
            clauses.append(f"j.{name} ILIKE %s")
            params.append(f"%{filters[name].strip()}%")
    for name in ("status", "is_scheduled"):
        if filters.get(name) not in (None, ""):
            clauses.append(f"j.{name}=%s")
            params.append(filters[name])
    for field in ("created", "started", "completed", "scheduled"):
        for suffix, op in (("from", ">="), ("to", "<=")):
            if filters.get(f"{field}_{suffix}"):
                clauses.append(f"j.{field}_at {op} %s")
                params.append(filters[f"{field}_{suffix}"])
    return " AND ".join(clauses), params


def list_jobs(conn, user: CurrentUser, filters: dict, *, page: int, page_size: int) -> dict:
    where, params = _filters(user, filters)
    total = fetch_one(conn, f"SELECT count(*) AS n FROM batch_jobs j WHERE {where}", tuple(params))["n"]
    rows = fetch_all(conn, f"{JOB_SELECT} WHERE {where} ORDER BY j.created_at DESC, j.id LIMIT %s OFFSET %s",
                     (*params, page_size, (page - 1) * page_size))
    return {"items": [_view(r) for r in rows], "total": total}


def statistics(conn, user: CurrentUser, filters: dict) -> dict:
    where, params = _filters(user, filters)
    rows = fetch_all(conn, f"SELECT j.status, count(*) AS n FROM batch_jobs j WHERE {where} GROUP BY j.status",
                     tuple(params))
    return {r["status"]: r["n"] for r in rows}


REPORT_SELECT = """
    SELECT r.id, r.title, r.created_at, r.job_id, r.mcid, j.job_name,
           p.id AS patient_record_id, p.patient_name, p.patient_code,
           (SELECT i.agent_name FROM batch_job_items i
             WHERE i.job_id=r.job_id AND i.patient_id=p.patient_id AND i.result_id IS NOT NULL
             ORDER BY i.idx LIMIT 1) AS agent_name
    FROM mda_medcase_result r
    JOIN batch_jobs j ON j.id=r.job_id
    LEFT JOIN batch_job_patients p ON p.report_id=r.id
    WHERE r.report_kind='summary'
"""


def recent_reports(conn, user: CurrentUser, *, limit: int = 5) -> dict:
    """最近的分析报告：只读当前用户自己发起的批量任务产生的综合报告。"""
    rows = fetch_all(conn, REPORT_SELECT + " AND j.created_by=%s ORDER BY r.created_at DESC, r.id LIMIT %s",
                     (user.user_id, limit))
    return {"items": [_view(r) for r in rows]}


def report_count(conn, user: CurrentUser, *, day: date | None = None) -> dict:
    """报告计数；给 day 时按上海时区的自然日统计。"""
    where, params = ["r.report_kind='summary'", "j.created_by=%s"], [user.user_id]
    if day is not None:
        where.append("(r.created_at AT TIME ZONE 'Asia/Shanghai')::date = %s")
        params.append(day)
    row = fetch_one(conn, f"SELECT count(*) AS n FROM mda_medcase_result r JOIN batch_jobs j ON j.id=r.job_id "
                          f"WHERE {' AND '.join(where)}", tuple(params))
    return {"count": int((row or {}).get("n") or 0), "date": day.isoformat() if day else None}


def children(conn, user: CurrentUser, job_id: str, table: str, *, page: int, page_size: int) -> dict:
    owned_job(conn, user, job_id)
    order = "patient_id, idx, id" if table == "batch_job_items" else "patient_id, id"
    total = fetch_one(conn, f"SELECT count(*) AS n FROM {table} WHERE job_id=%s", (job_id,))["n"]
    rows = fetch_all(conn, f"SELECT * FROM {table} WHERE job_id=%s ORDER BY {order} LIMIT %s OFFSET %s",
                     (job_id, page_size, (page - 1) * page_size))
    return {"items": [_view(r) for r in rows], "total": total}


def patient_report(conn, user: CurrentUser, job_id: str, patient_record_id: str) -> dict:
    owned_job(conn, user, job_id)
    row = fetch_one(conn, """SELECT r.id, r.title, r.content, r.created_at, r.sources_json FROM batch_job_patients p
        JOIN mda_medcase_result r ON r.id=p.report_id AND r.job_id=p.job_id
        WHERE p.job_id=%s AND p.id=%s""", (job_id, patient_record_id))
    if not row:
        raise HTTPException(404, "报告不存在")
    from app.services.hospital_report_access import reader_report
    # 与报告详情同一道读取关口：任一出处当前读者无权查看时，整份正文不返回。
    row = reader_report(conn, user, row)
    row.pop("sources_json", None)
    return _view(row)
