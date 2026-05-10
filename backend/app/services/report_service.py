from __future__ import annotations

from app.core.database import fetch_one, loads_json
from app.services.review_service import (
    export_doctor_markdown,
    export_review_markdown,
    get_review_detail,
)
from app.services.report_export_service import (
    render_table_batch_report_markdown,
    render_table_batch_report_pdf,
    table_batch_report_from_detail,
)


def _table_batch_report_from_run(conn, run_id: str) -> dict | None:
    row = fetch_one(conn, "SELECT analysis_result_json FROM review_runs WHERE run_id = %s", (run_id,))
    if not row:
        return None
    analysis_result = loads_json(row.get("analysis_result_json"), {})
    if not isinstance(analysis_result, dict):
        return None
    return table_batch_report_from_detail({"analysis_result": analysis_result})


def export_report(
    conn,
    run_id: str,
    fmt: str,
    *,
    current_user_id: str = "system",
    current_user_role: str = "admin",
) -> tuple[str | bytes, str]:
    """Export a review report in the given format.

    When the caller is not the owner and not admin, the export is based on
    the shared-safe detail (no case data, no reasoning paths).
    """
    # Get the (possibly shared-safe) detail first
    detail = get_review_detail(
        conn, run_id,
        current_user_id=current_user_id,
        current_user_role=current_user_role,
    )
    if not detail:
        raise ValueError(f"run {run_id} not found or access denied")

    is_shared_safe = detail.get("is_shared_safe", False)
    table_batch_report = table_batch_report_from_detail(detail) or _table_batch_report_from_run(conn, run_id)

    if fmt == "doctor_markdown":
        if table_batch_report:
            return (
                render_table_batch_report_markdown(table_batch_report, shared_safe=bool(is_shared_safe)),
                "text/markdown; charset=utf-8",
            )
        if is_shared_safe:
            # Shared-safe: only headline + counts, no items/markdown
            dr = detail.get("doctor_report") or {}
            headline = dr.get("headline", "")
            counts = dr.get("counts", {})
            text = f"# 分析报告摘要\n\n{headline}\n\n"
            for k, v in counts.items():
                text += f"- {k}: {v}\n"
            text += "\n> 此报告为共享视图，部分详情已隐藏。\n"
            return text, "text/markdown; charset=utf-8"
        text = export_doctor_markdown(conn, run_id)
        return text, "text/markdown; charset=utf-8"

    if fmt == "pdf":
        if table_batch_report:
            return render_table_batch_report_pdf(table_batch_report, shared_safe=bool(is_shared_safe)), "application/pdf"
        raise ValueError("PDF export is not yet implemented. Use 'markdown' or 'doctor_markdown'.")

    if table_batch_report:
        return (
            render_table_batch_report_markdown(table_batch_report, shared_safe=bool(is_shared_safe)),
            "text/markdown; charset=utf-8",
        )

    if is_shared_safe:
        # Shared-safe markdown: findings without case data
        lines = [f"# 共享分析报告 #{run_id[:6]}\n"]
        lines.append(f"**状态**: {detail.get('status', '')}")
        lines.append(f"**结论**: {detail.get('final_outcome', '')}\n")
        for i, f in enumerate(detail.get("findings", []), 1):
            lines.append(f"## 发现 {i}")
            lines.append(f"- 类型: {f.get('finding_type', '')}")
            lines.append(f"- 风险: {f.get('risk_level', '')}")
            lines.append(f"- 建议: {f.get('recommendation', '')}")
            lines.append("")
        lines.append("> 此报告为共享视图，部分详情已隐藏。\n")
        return "\n".join(lines), "text/markdown; charset=utf-8"

    text = export_review_markdown(conn, run_id)
    return text, "text/markdown; charset=utf-8"
