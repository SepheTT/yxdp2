from __future__ import annotations

from typing import Any

from app.core.database import fetch_one
from app.services.review_evidence_preview_service import record_review_document_access


class FindingEvidenceAnchorError(Exception):
    def __init__(self, status_code: int, detail: dict[str, Any]) -> None:
        super().__init__(str(detail.get("error") or "finding_evidence_anchor_error"))
        self.status_code = status_code
        self.detail = detail


def _excerpt(text: str | None, quote: str | None, *, radius: int = 240) -> str:
    raw = " ".join(str(text or "").split())
    needle = " ".join(str(quote or "").split())
    if not raw:
        return needle
    if needle and needle in raw:
        pos = raw.find(needle)
        start = max(0, pos - radius)
        end = min(len(raw), pos + len(needle) + radius)
        return raw[start:end].strip()
    return needle


def _record_anchor_access(
    conn,
    *,
    run_id: str,
    user_id: str,
    source_kind: str,
    source_id: str,
    access_type: str = "finding_evidence_anchor",
    client_ip: str | None = None,
    user_agent: str | None = None,
    evidence_id: str | None = None,
    source_chunk_id: str | None = None,
    requested_page_no: int | None = None,
) -> None:
    record_review_document_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        source_kind=source_kind,
        source_id=source_id,
        access_type=access_type,
        client_ip=client_ip,
        user_agent=user_agent,
        evidence_id=evidence_id,
        source_chunk_id=source_chunk_id,
        requested_page_no=requested_page_no,
    )


def get_finding_evidence_anchor(
    conn,
    *,
    run_id: str,
    finding_id: str,
    user_id: str,
    evidence_id: str | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    where = ["f.run_id = %s", "f.finding_id = %s"]
    params: list[Any] = [run_id, finding_id]
    if evidence_id:
        where.append("ev.evidence_id = %s")
        params.append(evidence_id)
    row = fetch_one(
        conn,
        f"""
        SELECT
          f.finding_id,
          ev.evidence_id,
          ev.source_kind,
          ev.source_scope,
          ev.source_id,
          ev.source_chunk_id,
          ev.source_parse_run_id,
          ev.page_no,
          ev.paragraph_id,
          ev.quote_text,
          ev.chart_document_id,
          ev.chart_section_id,
          cd.source_file_id,
          cd.normalized_title,
          cd.document_type,
          cd.start_page,
          cd.end_page,
          cs.section_title,
          cs.section_type,
          cs.section_text,
          pp.raw_text,
          pp.ocr_text,
          pp.text_source
        FROM evidence_links ev
        JOIN findings f ON f.finding_id = ev.finding_id
        LEFT JOIN chart_document cd ON cd.chart_document_id = ev.chart_document_id
        LEFT JOIN chart_section cs ON cs.chart_section_id = ev.chart_section_id
        LEFT JOIN pdf_page pp
          ON pp.source_file_id = cd.source_file_id
         AND pp.page_number = ev.page_no
        WHERE {" AND ".join(where)}
        ORDER BY ev.page_no NULLS LAST, ev.created_at ASC
        LIMIT 1
        """,
        tuple(params),
    )
    if not row:
        _record_anchor_access(
            conn,
            run_id=run_id,
            user_id=user_id,
            source_kind="case",
            source_id=finding_id,
            client_ip=client_ip,
            user_agent=user_agent,
            evidence_id=evidence_id,
        )
        raise FindingEvidenceAnchorError(
            404,
            {
                "error": "finding_evidence_anchor_not_found",
                "finding_id": finding_id,
                "evidence_id": evidence_id,
            },
        )

    source_kind = str(row.get("source_kind") or row.get("source_scope") or "case").strip() or "case"
    source_id = (
        str(row.get("chart_section_id") or "").strip()
        or str(row.get("chart_document_id") or "").strip()
        or str(row.get("source_id") or "").strip()
        or finding_id
    )
    page_no = row.get("page_no")
    quote_text = str(row.get("quote_text") or "")
    section_text = str(row.get("section_text") or "")
    page_text = str(row.get("raw_text") or row.get("ocr_text") or "")
    context_text = _excerpt(section_text or page_text, quote_text)

    _record_anchor_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        source_kind=source_kind,
        source_id=source_id,
        client_ip=client_ip,
        user_agent=user_agent,
        evidence_id=str(row.get("evidence_id") or ""),
        source_chunk_id=row.get("source_chunk_id"),
        requested_page_no=int(page_no) if page_no is not None else None,
    )

    return {
        "run_id": run_id,
        "finding_id": finding_id,
        "evidence_id": str(row.get("evidence_id") or ""),
        "source_kind": source_kind,
        "source_id": source_id,
        "source_chunk_id": row.get("source_chunk_id"),
        # D11: the anchor payload identifies the exact parse version; a KB
        # evidence written before the convergence carries NULL and is read by
        # chunk id alone (legacy branch).
        "source_parse_run_id": row.get("source_parse_run_id"),
        "page_no": page_no,
        "paragraph_id": row.get("paragraph_id"),
        "quote_text": quote_text,
        "context_text": context_text,
        "document": {
            "chart_document_id": row.get("chart_document_id"),
            "chart_section_id": row.get("chart_section_id"),
            "source_file_id": row.get("source_file_id"),
            "title": row.get("normalized_title"),
            "document_type": row.get("document_type"),
            "start_page": row.get("start_page"),
            "end_page": row.get("end_page"),
            "section_title": row.get("section_title"),
            "section_type": row.get("section_type"),
            "text_source": row.get("text_source"),
        },
    }


__all__ = ["FindingEvidenceAnchorError", "get_finding_evidence_anchor"]
