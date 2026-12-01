"""运行报告正文：把一次运行已核对的结果整理成报告页认的正文与引用来源。

批量任务用它把单项结果转存报告表；对话与运行流也用它，好让读者在对话里看到的
正文与「保存到报告表」的那一份是同一份。正文由 hospital_summary_report 按主线结果拼接。
"""
from __future__ import annotations

from typing import Any

from app.core.database import fetch_all

REPORT_BODY_COLUMNS = "output, author_result_json, agent_trace_json, trace_json, output_object_json, skill_version_snapshot_json"


def report_text_and_sources(conn: Any, run_id: str, fallback_text: str = "",
                            *, row: dict | None = None, user_id: str | None = None,
                            role: str | None = None) -> tuple[str, dict]:
    """正文 + 引用来源映射（S 编号）。未给读者时按运行发起人读取。``row`` 仅为兼容旧调用保留。"""
    from app.services.hospital_summary_report import run_report

    return run_report(conn, run_id, user_id=user_id, role=role, fallback_text=fallback_text)


def report_rows_by_run(conn: Any, run_ids: list[str]) -> dict[str, dict]:
    """一次取多轮运行的报告素材，供历史列表按同一口径拼正文。"""
    ids = [str(run_id) for run_id in run_ids if run_id]
    if not ids:
        return {}
    rows = fetch_all(conn, "SELECT run_id, " + REPORT_BODY_COLUMNS
                     + " FROM general_runs WHERE run_id = ANY(%s)", (ids,))
    return {str(row["run_id"]): row for row in rows}
