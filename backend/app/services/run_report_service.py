"""运行报告正文：把一次运行的作者结果整理成报告页认的正文与引用来源。

批量任务用它把单项结果转存报告表；对话与运行流也用它，好让读者在对话里看到的
正文与「保存到报告表」的那一份是同一份。整理不出来时退回运行自己的原文。
"""
from __future__ import annotations

import json
from typing import Any

from app.core.database import fetch_all, fetch_one

REPORT_BODY_COLUMNS = "output, author_result_json, agent_trace_json, trace_json, output_object_json, skill_version_snapshot_json"


def report_text_and_sources(conn: Any, run_id: str, fallback_text: str = "",
                            *, row: dict | None = None) -> tuple[str, dict]:
    """正文 + 引用来源映射。引用由平台基于 author_result 机器附加（S 编号）。"""
    from app.services.hospital_report_helpers import (failure_text, report_text_with_sources,
                                                    version_shape, with_ledger_sources)

    row = fetch_one(conn, "SELECT " + REPORT_BODY_COLUMNS + " FROM general_runs WHERE run_id=%s",
                    (run_id,)) if row is None else row
    if row and row.get("author_result_json"):
        delivered_basis = None
        try:
            for key in ("agent_trace_json", "trace_json"):
                trace = json.loads(row.get(key) or "{}")
                if trace.get("delivered_basis"):
                    delivered_basis = trace["delivered_basis"]
                    break
        except (ValueError, TypeError):
            pass
        from app.core.database import loads_json
        authored = with_ledger_sources(loads_json(row['author_result_json'], {}),
            loads_json(row.get('output_object_json'), {}))
        text, sources = report_text_with_sources(authored, delivered_basis=delivered_basis)
        if text:
            return text, sources
    # No saved arrangement: a version that declared its own shape still must not
    # show the host's generic report. Keep the declared format and say the
    # execution/arrangement did not produce content.
    from app.core.database import loads_json
    try:
        shape = version_shape(loads_json((row or {}).get('skill_version_snapshot_json'), {}))
    except Exception:
        shape = None
    if shape is not None:
        return failure_text(shape), {}
    return fallback_text, {}


def report_rows_by_run(conn: Any, run_ids: list[str]) -> dict[str, dict]:
    """一次取多轮运行的报告素材，供历史列表按同一口径拼正文。"""
    ids = [str(run_id) for run_id in run_ids if run_id]
    if not ids:
        return {}
    rows = fetch_all(conn, "SELECT run_id, " + REPORT_BODY_COLUMNS
                     + " FROM general_runs WHERE run_id = ANY(%s)", (ids,))
    return {str(row["run_id"]): row for row in rows}
