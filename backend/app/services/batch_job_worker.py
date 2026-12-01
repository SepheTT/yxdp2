"""批量任务调度：arq 定时节拍推进状态，单项交给 skill 运行，患者综合报告直接拼接单项结果。

数据库是任务真源。每个节拍在 advisory lock 下：回收单项运行结果 → 生成患者综合报告并推进任务完结 →
按并发派发新单项。综合报告按技能分节拼接各单项已核对的结果（hospital_summary_report），不调用模型。
"""
from __future__ import annotations

import asyncio
import json

from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.core.log import get_logger
from app.services.batch_job_service import refresh_counts, uid
from app.services.run_report_service import report_text_and_sources as _report_text_and_sources

logger = get_logger(__name__)
DISPATCH_LOCK = 73921002
GLOBAL_LIMIT = 10
SUBMIT_STALE_SECONDS = 300
SUBMIT_ERRORS = {
    "agent_task_hospital_case_required": "病案缺少病案编码",
    "agent_task_hospital_case_not_found": "病历未导入（病案号 {code}），请先在病历中心导入该病案",
    "agent_task_hospital_case_not_visible": "该病案已有病历，但当前账号看不到（病案号 {code}）；请用上传该病历的账号或管理员提交",
    "agent_task_hospital_case_ambiguous": "该病案号对应多次就诊（病案号 {code}），无法自动确定病历",
    "agent_task_hospital_case_not_readable": "病历尚未处理完成（病案号 {code}）",
    "agent_task_medcase_not_ready": "病案尚未成功读入，待整理完成后可重新提交",
    "agent_task_skill_not_encounter": "该智能体不接收病案输入",
    "agent_task_user_unavailable": "提交人账号不可用",
    "PATIENT_RECORD_SKILL_ROUTE_MISSING": "病历运行模型没有可用的模型服务，请在模型设置里启用对应服务，或把病历运行模型改成已启用的模型",
    "PATIENT_RECORD_SKILL_ROUTE_AMBIGUOUS": "病历运行模型配置了不止一处，请在模型设置里只保留一个",
    "PATIENT_RECORD_SKILL_MODEL_MISMATCH": "病历运行模型与当前配置不一致，请在模型设置里重新选择",
    "PATIENT_RECORD_MODEL_MISMATCH": "病历运行模型与当前配置不一致，请在模型设置里重新选择",
    "PATIENT_RECORD_QWEN_NOT_REGISTERED": "病历运行模型还没有登记到任何已启用的模型服务",
}


def submit_error(code: str, hospital_case_id: str | None = None) -> str:
    template = SUBMIT_ERRORS.get(code)
    if not template:
        return f"智能体当前不可运行（{code}）"
    return template.replace("{code}", str(hospital_case_id or "").strip() or "未填")


def _store_item_report(conn, item: dict, text: str) -> None:
    """单项运行完成后把正文转存报告表；报告页只读 mda_medcase_result。

    id 取运行编号：重复收集幂等，也让「运行详情」直接指向 general_runs。
    """
    title = f"{item.get('agent_name') or '智能体'}报告"[:50]
    # 引用来源映射来自该 run 的 author_result.refs（平台整理时记录，非模型在版式里写的）。
    # 报告正文用 [S1] 这类统一标记，refs 用 S1 前缀重编，供报告页渲染可点击引用。
    result_text, sources = _report_text_and_sources(conn, item["result_id"], text)
    execute(conn, """INSERT INTO mda_medcase_result (id, mcid, agent_id, report_kind, title, content_size,
        content, status, created_by, job_id, job_item_id, kg, sources_json)
        VALUES (%s, %s, %s, 'item', %s, %s, %s, 0, %s, %s, %s, '[]'::jsonb, %s::jsonb)
        ON CONFLICT (id) DO NOTHING""",
            (item["result_id"], item["patient_id"], item["agent_id"], title, len(result_text), result_text,
             (item.get("created_by") or "")[:40], item["job_id"], item["id"], json.dumps(sources, ensure_ascii=False)))


def _collect_runs(conn) -> set[str]:
    """Write back finished skill runs; return the job ids that changed."""
    from app.services.agent_task_service import get_agent_task_result

    touched = set()
    execute(conn, f"""UPDATE batch_job_items SET status='失败', error_msg='提交中断，未取得运行编号',
        completed_at=now(), updated_at=now() WHERE status='运行中' AND result_id IS NULL
        AND started_at < now() - interval '{SUBMIT_STALE_SECONDS} seconds'""")
    rows = fetch_all(conn, """SELECT i.id, i.job_id, i.patient_id, i.agent_id, i.agent_name, i.result_id,
            j.created_by FROM batch_job_items i
        JOIN batch_jobs j ON j.id=i.job_id
        WHERE i.status='运行中' AND i.result_id IS NOT NULL AND j.status IN ('运行中','已暂停')""")
    for item in rows:
        try:
            result = get_agent_task_result(run_id=item["result_id"], reader_user_id=item["created_by"])
        except ValueError as exc:
            result = {"status": "failed", "error_code": str(exc)}
        if result["status"] == "running":
            continue
        ok = result["status"] == "success" and bool(result.get("final_text"))
        error = None if ok else ("运行成功但没有输出内容" if result["status"] == "success"
                                 else f"运行失败（{result.get('error_code') or result['status']}）")
        execute(conn, """UPDATE batch_job_items SET status=%s, error_msg=%s, completed_at=now(), updated_at=now(),
            duration=EXTRACT(EPOCH FROM (now()-started_at))::integer WHERE id=%s AND status='运行中'""",
                ("已完成" if ok else "失败", error, item["id"]))
        if ok:
            _store_item_report(conn, item, result["final_text"])
        touched.add(item["job_id"])
    for job_id in touched:
        refresh_counts(conn, job_id)
    return touched


def _advance_patient(conn, patient: dict, job: dict) -> None:
    """单项全部结束后生成患者综合报告：有一份单项结果就出，失败的单项在报告里写明原因。"""
    from app.services.hospital_summary_report import NoReadableResult, patient_summary

    # 旧调度留下的模型汇总节点：现在直接拼接单项结果，推进该患者时一并终结并清租约。
    execute(conn, """UPDATE batch_job_summary_nodes SET status='已跳过', completed_at=now(), updated_at=now(),
        error_msg='综合报告已改为直接拼接单项结果', execution_token=NULL, lease_until=NULL
        WHERE patient_record_id=%s AND status IN ('待处理','运行中')""", (patient["id"],))
    try:
        built = patient_summary(conn, job, patient)
    except NoReadableResult:
        execute(conn, """UPDATE batch_job_patients SET status='失败', error_msg='单项结果都无法读取或未通过核对，未生成综合报告',
            completed_at=now() WHERE id=%s""", (patient["id"],))
        return
    except Exception:
        logger.exception("患者综合报告生成失败 job=%s patient=%s", job["id"], patient["patient_id"])
        execute(conn, """UPDATE batch_job_patients SET status='失败', error_msg='综合报告生成失败，请查看单项报告',
            completed_at=now() WHERE id=%s""", (patient["id"],))
        return
    if built is None:
        execute(conn, """UPDATE batch_job_patients SET status='已跳过', error_msg='没有完成的单项，未生成综合报告',
            completed_at=now() WHERE id=%s""", (patient["id"],))
        return
    content, sources = built
    execute(conn, """INSERT INTO mda_medcase_result (id, mcid, agent_id, report_kind, title, content_size,
        content, status, created_by, job_id, job_item_id, kg, sources_json)
        VALUES (%s, %s, 'all', 'summary', %s, %s, %s, 0, %s, %s, 'all', '[]'::jsonb, %s::jsonb)
        ON CONFLICT (id) DO NOTHING""",
            (patient["report_id"], patient["patient_id"], (job["group_name"] + "-总结报告")[:50], len(content),
             content, job["created_by"][:40], job["id"], json.dumps(sources, ensure_ascii=False)))
    execute(conn, "UPDATE batch_job_patients SET status='已完成', completed_at=now() WHERE id=%s", (patient["id"],))


def _final_status(conn, job_id: str, counts: dict, summary_failed: int) -> tuple[str, str | None]:
    """Finished job status: “未运行” when nothing ran (not a failure), “失败” only when runs failed."""
    from app.services.batch_job_budget import OVER_BUDGET_MESSAGE

    if counts["success_count"]:
        if counts["failed_count"] or summary_failed or counts.get("skipped_count"):
            return "部分完成", "部分单项未运行或失败，请查看明细"
        return "已完成", None
    if counts["failed_count"] or summary_failed:
        return "失败", "单项运行失败，请查看明细"
    over_budget = fetch_one(conn, """SELECT count(*) AS n FROM batch_job_items WHERE job_id=%s AND status='已跳过'
        AND error_msg=%s""", (job_id, OVER_BUDGET_MESSAGE))["n"]
    if over_budget and over_budget == counts.get("skipped_count"):
        return "未运行", "全部单项未运行（超出本批用量上限）"
    return "未运行", "全部单项未运行，请查看明细中的原因"


def _advance_job(conn, job: dict) -> None:
    for patient in fetch_all(conn, """SELECT p.* FROM batch_job_patients p
            WHERE p.job_id=%s AND p.status IN ('待处理','运行中')
            AND NOT EXISTS (SELECT 1 FROM batch_job_items i WHERE i.job_id=p.job_id AND i.patient_id=p.patient_id
                            AND i.status IN ('待处理','运行中'))
            ORDER BY p.id LIMIT 100""", (job["id"],)):
        _advance_patient(conn, patient, job)
    refresh_counts(conn, job["id"])
    if fetch_one(conn, "SELECT count(*) AS n FROM batch_job_patients WHERE job_id=%s AND status IN ('待处理','运行中')",
                 (job["id"],))["n"]:
        return
    current = fetch_one(conn, "SELECT success_count, failed_count, skipped_count FROM batch_jobs WHERE id=%s",
                        (job["id"],))
    summary_failed = fetch_one(conn, "SELECT count(*) AS n FROM batch_job_patients WHERE job_id=%s AND status='失败'",
                               (job["id"],))["n"]
    status, message = _final_status(conn, job["id"], current, summary_failed)
    execute(conn, "UPDATE batch_jobs SET status=%s, completed_at=now(), updated_at=now(), error_msg=%s WHERE id=%s",
            (status, message, job["id"]))
    logger.info("分段任务结束 job=%s status=%s 成功=%s 失败=%s",
                job["id"], status, current["success_count"], current["failed_count"])


def _running(conn, job_id: str | None = None) -> int:
    clause, params = (" AND job_id=%s", (job_id,)) if job_id else ("", ())
    return fetch_one(conn, "SELECT count(*) AS n FROM batch_job_items WHERE status='运行中'" + clause, params)["n"]


def _submit(conn, item: dict, job: dict, token_cap: int | None = None) -> None:
    from app.services.agent_task_service import submit_agent_task

    execute(conn, "UPDATE batch_job_items SET status='运行中', started_at=now(), updated_at=now() WHERE id=%s",
            (item["id"],))
    conn.commit()
    try:
        role = (fetch_one(conn, "SELECT role FROM users WHERE user_id=%s", (job["created_by"],)) or {}).get("role")
        created = submit_agent_task(user_id=job["created_by"], user_role=role or "member",
                                    skill_id=item["agent_id"], hospital_case_id=item["patient_code"],
                                    medcase_id=item["patient_id"], token_cap=token_cap)
        execute(conn, "UPDATE batch_job_items SET result_id=%s, updated_at=now() WHERE id=%s",
                (created["run_id"], item["id"]))
    except ValueError as exc:
        reason = getattr(exc, "message", None) or submit_error(str(exc), item.get("patient_code"))
        execute(conn, """UPDATE batch_job_items SET status='失败', error_msg=%s, completed_at=now(), updated_at=now(),
            duration=0 WHERE id=%s""", (reason, item["id"]))
        logger.warning("批量任务提交单项失败 job=%s patient=%s agent=%s 代码=%s 原因=%s",
                       job["id"], item["patient_id"], item.get("agent_name"), exc, reason)
    conn.commit()


def _dispatch(conn, job: dict, capacity: int) -> None:
    """Start pending items in order while each one's frozen allowance fits the job's token limit.

    Each started run is capped at the allowance it reserved (see batch_job_budget). An item
    that does not fit waits while running items may release balance; with nothing running
    it can never fit and is recorded as not run, and later (smaller) items are still tried.
    """
    from app.services import batch_job_budget as budget

    limit = budget.token_limit()
    started = 0
    skipped = False
    for item in fetch_all(conn, """SELECT * FROM batch_job_items WHERE job_id=%s AND status='待处理'
            ORDER BY created_at, idx, id LIMIT 200""", (job["id"],)):
        if started >= capacity:
            break
        allowance = budget.item_allowance(conn, job, item)
        decision = budget.admit(conn, job["id"], allowance, limit=limit)
        if decision == "wait":
            break
        if decision == "skip":
            execute(conn, """UPDATE batch_job_items SET status='已跳过', error_msg=%s, completed_at=now(),
                updated_at=now() WHERE id=%s AND status='待处理'""", (budget.OVER_BUDGET_MESSAGE, item["id"]))
            conn.commit()
            skipped = True
            continue
        _submit(conn, item, job, token_cap=allowance)
        started += 1
    if skipped:
        logger.warning("批量任务有单项超出整批用量上限，未运行 job=%s", job["id"])


def tick() -> None:
    """One serialized scheduler pass."""
    with get_conn() as conn:
        if not fetch_one(conn, "SELECT pg_try_advisory_lock(%s) AS ok", (DISPATCH_LOCK,))["ok"]:
            conn.rollback()
            return
        try:
            _collect_runs(conn)
            conn.commit()
            jobs = fetch_all(conn, """SELECT * FROM batch_jobs WHERE status IN ('待处理','运行中')
                AND (scheduled_at IS NULL OR scheduled_at <= now()) ORDER BY updated_at, created_at, id LIMIT 50""")
            for job in jobs:
                execute(conn, "UPDATE batch_jobs SET status='运行中', started_at=COALESCE(started_at, now()) WHERE id=%s",
                        (job["id"],))
                _advance_job(conn, job)
                conn.commit()
                if fetch_one(conn, "SELECT status FROM batch_jobs WHERE id=%s", (job["id"],))["status"] != "运行中":
                    continue
                capacity = min(job["concurrency"] - _running(conn, job["id"]), GLOBAL_LIMIT - _running(conn))
                if capacity > 0:
                    _dispatch(conn, job, capacity)
                    refresh_counts(conn, job["id"])
                    conn.commit()
        finally:
            conn.rollback()
            execute(conn, "SELECT pg_advisory_unlock(%s)", (DISPATCH_LOCK,))
            conn.commit()


async def dispatch_batch_jobs(ctx) -> None:
    await asyncio.to_thread(tick)
