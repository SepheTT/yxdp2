from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from app.core.database import fetch_all
from app.services.skill_normalizer.registry import method_run_assertion_review_types

_BUDGET_VERSION = 1
# Phase 4+ soft gates every registry review type that opts into
# method_run_assertion. Phase 8 can open selected domain variants without
# broadening the gate to all aliases.
_SOFT_GATE_METHOD_TYPES = set(method_run_assertion_review_types())


@dataclass(frozen=True)
class BudgetCategory:
    category: str
    label: str
    counted_tasks: tuple[str, ...]
    max_logical_calls: Optional[int] = None
    max_attempts: Optional[int] = None


_BUDGET_CATEGORIES: tuple[BudgetCategory, ...] = (
    BudgetCategory(
        category="preprocessing",
        label="预处理",
        counted_tasks=("extract_patient_facts", "extract_segment_facts"),
    ),
    BudgetCategory(
        category="reasoning",
        label="推理",
        counted_tasks=(
            "skill_reasoning",
            "run_reasoning_units",
            "assess_medication_finding",
            "rerank_evidence",
            "strategy_review",
        ),
        max_logical_calls=20,
        max_attempts=30,
    ),
    BudgetCategory(
        category="reporting",
        label="报告",
        counted_tasks=("generate_report",),
        max_logical_calls=3,
        max_attempts=5,
    ),
    BudgetCategory(
        category="uncategorized",
        label="未归类",
        counted_tasks=(),
    ),
)

_CATEGORY_BY_TASK = {
    task_name: category.category
    for category in _BUDGET_CATEGORIES
    for task_name in category.counted_tasks
}
_CATEGORY_META = {category.category: category for category in _BUDGET_CATEGORIES}


def _zero_counter() -> dict[str, int]:
    return {
        "logical_call_count": 0,
        "attempt_count": 0,
        "retry_inflation": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "error_attempt_count": 0,
    }


def _empty_category_payload(category: BudgetCategory) -> dict[str, Any]:
    return {
        "category": category.category,
        "label": category.label,
        "counted_tasks": list(category.counted_tasks),
        "max_logical_calls": category.max_logical_calls,
        "max_attempts": category.max_attempts,
        "budget_exceeded": False,
        **_zero_counter(),
        "task_names": [],
        "exceeded_limits": [],
    }


def empty_llm_budget_actual() -> dict[str, Any]:
    return {
        "budget_version": _BUDGET_VERSION,
        "source": "llm_call_audit",
        "budget_exceeded": False,
        **_zero_counter(),
        "categories": [_empty_category_payload(category) for category in _BUDGET_CATEGORIES],
        "task_breakdown": [],
        "exceeded_limits": [],
    }


def _category_for_task(task_name: str) -> str:
    return _CATEGORY_BY_TASK.get(task_name, "uncategorized")


def aggregate_llm_budget_for_run(conn, *, run_id: str) -> dict[str, Any]:
    rows = fetch_all(
        conn,
        """
        SELECT
          task_name,
          COUNT(DISTINCT logical_call_id) AS logical_call_count,
          COUNT(*) AS attempt_count,
          COALESCE(SUM(COALESCE(prompt_tokens, 0)), 0) AS prompt_tokens,
          COALESCE(SUM(COALESCE(completion_tokens, 0)), 0) AS completion_tokens,
          COUNT(*) FILTER (
            WHERE COALESCE(status_code, 200) >= 400
               OR COALESCE(error_kind, '') <> ''
          ) AS error_attempt_count
        FROM llm_call_audit
        WHERE run_id = %s
           OR (source_kind = 'review_run' AND source_id = %s)
           OR qc_run_id IN (SELECT qc_run_id FROM qc_run WHERE review_run_id = %s)
           OR (
             source_kind = 'qc_run'
             AND source_id IN (SELECT qc_run_id FROM qc_run WHERE review_run_id = %s)
           )
        GROUP BY task_name
        ORDER BY task_name
        """,
        (run_id, run_id, run_id, run_id),
    )

    summary = empty_llm_budget_actual()
    categories = {
        item["category"]: item
        for item in summary["categories"]
    }
    task_breakdown: list[dict[str, Any]] = []

    for row in rows:
        task_name = str(row.get("task_name") or "unknown")
        category_name = _category_for_task(task_name)
        category = categories[category_name]
        logical_call_count = int(row.get("logical_call_count") or 0)
        attempt_count = int(row.get("attempt_count") or 0)
        retry_inflation = max(0, attempt_count - logical_call_count)
        prompt_tokens = int(row.get("prompt_tokens") or 0)
        completion_tokens = int(row.get("completion_tokens") or 0)
        total_tokens = prompt_tokens + completion_tokens
        error_attempt_count = int(row.get("error_attempt_count") or 0)

        item = {
            "task_name": task_name,
            "category": category_name,
            "category_label": _CATEGORY_META[category_name].label,
            "logical_call_count": logical_call_count,
            "attempt_count": attempt_count,
            "retry_inflation": retry_inflation,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "error_attempt_count": error_attempt_count,
        }
        task_breakdown.append(item)

        for key in (
            "logical_call_count",
            "attempt_count",
            "retry_inflation",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "error_attempt_count",
        ):
            summary[key] += item[key]
            category[key] += item[key]
        category["task_names"].append(task_name)

    summary["task_breakdown"] = task_breakdown
    return summary


def _limit_issue(
    *,
    category: str,
    label: str,
    metric: str,
    actual: int,
    limit: int,
) -> dict[str, Any]:
    return {
        "code": f"{category}_{metric}_budget_exceeded",
        "category": category,
        "category_label": label,
        "metric": metric,
        "actual": actual,
        "limit": limit,
        "message": f"{label}超过当前模型调用预算",
    }


def apply_llm_budget_soft_gate(budget: dict[str, Any], *, method_type: Optional[str]) -> dict[str, Any]:
    """Mark budget overruns for soft-gated method types; mutates ``budget``."""
    method = str(method_type or "").strip()
    budget["budget_exceeded"] = False
    budget["exceeded_limits"] = []

    categories = budget.get("categories")
    if not isinstance(categories, list):
        return budget

    for category in categories:
        if not isinstance(category, dict):
            continue
        category["budget_exceeded"] = False
        category["exceeded_limits"] = []

    if method not in _SOFT_GATE_METHOD_TYPES:
        return budget

    for category in categories:
        if not isinstance(category, dict):
            continue
        category_name = str(category.get("category") or "uncategorized")
        label = str(category.get("label") or category_name)
        issues: list[dict[str, Any]] = []

        max_logical_calls = category.get("max_logical_calls")
        if max_logical_calls is not None:
            actual = int(category.get("logical_call_count") or 0)
            limit = int(max_logical_calls)
            if actual > limit:
                issues.append(
                    _limit_issue(
                        category=category_name,
                        label=label,
                        metric="logical_call_count",
                        actual=actual,
                        limit=limit,
                    )
                )

        max_attempts = category.get("max_attempts")
        if max_attempts is not None:
            actual = int(category.get("attempt_count") or 0)
            limit = int(max_attempts)
            if actual > limit:
                issues.append(
                    _limit_issue(
                        category=category_name,
                        label=label,
                        metric="attempt_count",
                        actual=actual,
                        limit=limit,
                    )
                )

        if issues:
            category["budget_exceeded"] = True
            category["exceeded_limits"] = issues
            budget["exceeded_limits"].extend(issues)

    budget["budget_exceeded"] = bool(budget["exceeded_limits"])
    return budget


def estimate_llm_budget_for_method(method_type: Optional[str]) -> dict[str, Optional[int]]:
    method = str(method_type or "").strip()
    if method in {"medication_analysis_case_review", "stroke_medication_review", "followup_plan"}:
        return {
            "preprocessing_calls": 1,
            "reasoning_calls": 1,
            "reporting_calls": 0,
        }
    if method == "chart_qc_case_review":
        return {
            "preprocessing_calls": 1,
            "reasoning_calls": 1,
            "reporting_calls": 0,
        }
    if method == "insurance_appeal":
        return {
            "preprocessing_calls": 1,
            "reasoning_calls": 2,
            "reporting_calls": 1,
        }
    return {
        "preprocessing_calls": None,
        "reasoning_calls": None,
        "reporting_calls": None,
    }


__all__ = [
    "aggregate_llm_budget_for_run",
    "apply_llm_budget_soft_gate",
    "empty_llm_budget_actual",
    "estimate_llm_budget_for_method",
]
