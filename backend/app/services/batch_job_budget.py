"""院内批量智能体任务的整批用量上限（模型 tokens，输入＋输出）。

复用主线已有的东西，不另起一套计量：
- 已用量：与 ``run_model_usage`` 同一口径（llm_call_audit 里该运行及其子运行的
  prompt+completion tokens）。
- 单项额度：派发前按主线 runtime_limits 为该技能、该病历冻结的额度计算
  （``freeze_version`` + ``record_text_budget``，与启动时 ``freeze_bound_record_limits``
  同一公式），并作为运行的硬上限传入（``RUN_TOKEN_CAP_OPTION``）。不预测运行实际会用
  多少：运行中单项一律按这个硬上限占用余额，而运行侧每一处额度重算（逐对象病历识别出
  对象后放宽、数据包总池、多步流程总池）都取 min(重算值, 硬上限)，即“预留多少，最多
  就只能用多少”；超出时该项按主线额度用尽结束。

派发新单项前要求：已用 + 运行中单项尚未用完的冻结额度 + 新单项额度 ≤ 上限。
放不下时，有运行中的单项（可能释放余额）就等待；没有运行中的单项，该单项记为
“未运行（超出本批用量上限）”，不记失败，再看后面的单项。患者综合报告直接拼接
单项结果，不调用模型。
"""
from __future__ import annotations

import os

from app.core.database import fetch_all
from app.core.log import get_logger
from app.services.runtime_limits import RUN_TOKEN_CAP_OPTION, WORKSPACE_TRIAL_STEP_DEFAULT_TOKENS, _snapshot_step_allowance

ENV_NAME = "HOSPITAL_BATCH_JOB_TOKEN_LIMIT"
ITEM_RESERVE_TOKENS = WORKSPACE_TRIAL_STEP_DEFAULT_TOKENS
# 默认按 50 份“单人单技能”默认冻结额度推算（360k × 50 = 1800 万 tokens），院内可用部署配置改。
DEFAULT_ITEMS = 50
DEFAULT_TOKEN_LIMIT = ITEM_RESERVE_TOKENS * DEFAULT_ITEMS
OVER_BUDGET_MESSAGE = "未运行（超出本批用量上限）"
logger = get_logger(__name__)


def token_limit() -> int:
    from app.core.config import get_settings

    get_settings()  # loads .env into the process environment
    raw = str(os.getenv(ENV_NAME, "") or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_TOKEN_LIMIT
    return value if value > 0 else DEFAULT_TOKEN_LIMIT


def job_usage(conn, job_id: str) -> dict[str, int]:
    """Tokens the job's item runs have used, and what running items may still use.

    Same audit predicate as ``run_model_usage``, summed over every item run tree
    in one query instead of one query per item.
    """
    rows = fetch_all(conn, """
        WITH RECURSIVE tree(root, run_id) AS (
            SELECT i.result_id, i.result_id FROM batch_job_items i
            WHERE i.job_id=%s AND i.result_id IS NOT NULL
            UNION SELECT tree.root, g.run_id FROM general_runs g JOIN tree ON g.parent_run_id = tree.run_id
        ),
        used AS (
            SELECT tree.root, coalesce(sum(a.prompt_tokens), 0) + coalesce(sum(a.completion_tokens), 0) AS tokens
            FROM tree JOIN llm_call_audit a
              ON (a.run_id = tree.run_id
                  AND (a.source_kind = 'general_run'
                       OR (a.source_kind = 'unknown' AND a.source_id = a.run_id AND a.task_name = 'generate_report')))
              OR (a.source_kind = 'general_run' AND a.run_id IS NULL AND a.source_id = tree.run_id)
            GROUP BY tree.root
        )
        SELECT i.status, coalesce(u.tokens, 0) AS used, r.skill_version_snapshot_json AS snapshot,
               r.options_json AS options
        FROM batch_job_items i
        LEFT JOIN used u ON u.root = i.result_id
        LEFT JOIN general_runs r ON r.run_id = i.result_id
        WHERE i.job_id=%s AND (i.result_id IS NOT NULL OR i.status='运行中')""", (job_id, job_id))
    used = reserved = running = 0
    for row in rows:
        spent = int(row["used"] or 0)
        used += spent
        if row["status"] == "运行中":
            running += 1
            reserved += max(0, reserved_allowance(row) - spent)
    return {"used": used, "reserved": reserved, "running": running}


def reserved_allowance(row: dict) -> int:
    """What one running item holds: the hard cap its run was launched with.

    The run's own budget may be recomputed after launch (a per-object record run
    widens it once it knows its objects), but every such recompute is bounded by
    this cap, so holding the cap is holding the most the run can use. Runs
    launched without a cap fall back to their frozen snapshot allowance.
    """
    from app.core.database import loads_json

    cap = (loads_json(row.get("options"), {}) or {}).get(RUN_TOKEN_CAP_OPTION) if row.get("options") else None
    if type(cap) is int and cap > 0:
        return cap
    return _snapshot_step_allowance(loads_json(row["snapshot"], {})) if row.get("snapshot") else ITEM_RESERVE_TOKENS


def item_allowance(conn, job: dict, item: dict) -> int:
    """Total tokens this item's run is frozen with, computed before launch.

    Same mainline path as the launch freeze: the skill's frozen budget, widened by
    the bound record's text size. When it cannot be computed (the launch itself
    will then report why), the default single-step allowance is reserved; the
    run is capped at whatever is reserved either way.
    """
    try:
        with conn.transaction():  # a failed read must not abort the scheduler's transaction
            allowance = _frozen_allowance(conn, job, item)
    except Exception:  # noqa: BLE001 - the launch reports the real reason
        logger.warning("批量单项额度无法预先计算，按默认额度占用 job=%s item=%s", job.get("id"), item.get("id"))
        return ITEM_RESERVE_TOKENS
    return allowance if type(allowance) is int and allowance > 0 else ITEM_RESERVE_TOKENS


def _frozen_allowance(conn, job: dict, item: dict):
    from app.services.agent_task_service import _load_runnable_version
    from app.services.medcase_read_state import read_states
    from app.services.patient_record_run_context import authorized_version, load_user
    from app.services.runtime_limits import freeze_version, record_text_budget, record_text_chars

    user = load_user(conn, job["created_by"])
    version = _load_runnable_version(conn, skill_id=item["agent_id"], skill_version_id=None,
                                     user_id=user.user_id, is_admin=user.role == "admin")
    frozen = freeze_version(conn, dict(version), record=True)
    state = read_states(conn, user.user_id, [item["patient_id"]]).get(item["patient_id"]) or {}
    if state.get("version_id"):
        _, run = authorized_version(conn, state["encounter_id"], state["version_id"], user, lock=False)
        chars = record_text_chars(conn, run["parse_run_id"])
        if chars is not None:
            frozen = record_text_budget(frozen, {"record_text_chars": chars})
    return frozen.get("C")


def admit(conn, job_id: str, allowance: int, *, limit: int | None = None) -> str:
    """``run`` when the item's allowance fits the remaining balance now; otherwise
    ``wait`` while running items may still release balance, else ``skip``."""
    limit = token_limit() if limit is None else limit
    usage = job_usage(conn, job_id)
    if usage["used"] + usage["reserved"] + allowance <= limit:
        return "run"
    return "wait" if usage["running"] else "skip"
