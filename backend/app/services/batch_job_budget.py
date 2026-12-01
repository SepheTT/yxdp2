"""院内批量智能体任务的整批用量上限（模型 tokens）。

复用主线已有的两样东西，不另起一套计量：
- 已用量：与 ``run_model_usage`` 同一口径（llm_call_audit 里该运行及其子运行的
  prompt+completion tokens）。
- 单份额度：每次运行启动时冻结在快照里的 ``_runtime_limits.C``；还没启动的单项按
  主线默认单步额度 ``WORKSPACE_TRIAL_STEP_DEFAULT_TOKENS`` 预留。

派发新单项前要求：已用 + 运行中单项尚未用完的冻结额度 + 新单项预留 ≤ 上限。
运行中的单项还可能用掉预留时先等；没有运行中的单项仍放不下，剩余单项记为
“未运行（超出本批用量上限）”，不记失败。患者综合汇总节点不在此计量内
（单节点输入上限 ``SUMMARY_MAX_INPUT_CHARS``、输出 4096 tokens，且其调用审计不带任务编号）。
"""
from __future__ import annotations

import os

from app.core.database import fetch_all
from app.services.runtime_limits import WORKSPACE_TRIAL_STEP_DEFAULT_TOKENS, _snapshot_step_allowance

ENV_NAME = "HOSPITAL_BATCH_JOB_TOKEN_LIMIT"
ITEM_RESERVE_TOKENS = WORKSPACE_TRIAL_STEP_DEFAULT_TOKENS
# 默认按 50 份“单人单技能”默认冻结额度推算（360k × 50 = 1800 万 tokens），院内可用部署配置改。
DEFAULT_ITEMS = 50
DEFAULT_TOKEN_LIMIT = ITEM_RESERVE_TOKENS * DEFAULT_ITEMS
OVER_BUDGET_MESSAGE = "未运行（超出本批用量上限）"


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
        SELECT i.status, coalesce(u.tokens, 0) AS used, r.skill_version_snapshot_json AS snapshot
        FROM batch_job_items i
        LEFT JOIN used u ON u.root = i.result_id
        LEFT JOIN general_runs r ON r.run_id = i.result_id
        WHERE i.job_id=%s AND (i.result_id IS NOT NULL OR i.status='运行中')""", (job_id, job_id))
    from app.core.database import loads_json

    used = reserved = running = 0
    for row in rows:
        spent = int(row["used"] or 0)
        used += spent
        if row["status"] == "运行中":
            running += 1
            allowance = (_snapshot_step_allowance(loads_json(row["snapshot"], {}))
                         if row["snapshot"] else ITEM_RESERVE_TOKENS)
            reserved += max(0, allowance - spent)
    return {"used": used, "reserved": reserved, "running": running}


def admission(conn, job_id: str, *, limit: int | None = None) -> tuple[int, bool]:
    """How many new items may start now, and whether the rest can never fit.

    Returns ``(slots, exhausted)``; ``exhausted`` is True only when nothing is
    running and not even one more item fits.
    """
    limit = token_limit() if limit is None else limit
    usage = job_usage(conn, job_id)
    free = limit - usage["used"] - usage["reserved"]
    slots = max(0, free // ITEM_RESERVE_TOKENS)
    return slots, slots == 0 and usage["running"] == 0
