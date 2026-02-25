from __future__ import annotations

from app.services.review_service import export_doctor_markdown, export_review_markdown


def export_report(conn, run_id: str, fmt: str) -> tuple[str, str]:
    if fmt == "doctor_markdown":
        text = export_doctor_markdown(conn, run_id)
        return text, "text/markdown; charset=utf-8"

    if fmt == "pdf":
        raise ValueError("PDF export is not yet implemented. Use 'markdown' or 'doctor_markdown'.")
    text = export_review_markdown(conn, run_id)
    return text, "text/markdown; charset=utf-8"
