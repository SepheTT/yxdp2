from __future__ import annotations

import hashlib
import json
import copy
from typing import Any

from app.core.database import fetch_one
from app.graph.state import GraphState
from app.services.chart_document_subtype_classifier import classify_chart_document_subtype


def _stable_id(prefix: str, *parts: Any) -> str:
    raw = "|".join(str(part or "") for part in parts)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"{prefix}-{digest}"


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _display_name(file_item: dict[str, Any]) -> str:
    for key in ("original_name", "file_name", "name"):
        value = _clean(file_item.get(key))
        if value:
            return value
    stored_path = _clean(file_item.get("stored_path"))
    if stored_path:
        return stored_path.rstrip("/").rsplit("/", 1)[-1]
    return ""


def _page_count_by_storage_file(parsed_pages: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for page in parsed_pages:
        if not isinstance(page, dict):
            continue
        storage_file_id = _clean(page.get("file_id"))
        if not storage_file_id:
            continue
        try:
            page_no = int(page.get("page_no") or 0)
        except (TypeError, ValueError):
            page_no = 0
        if page_no <= 0:
            continue
        counts[storage_file_id] = max(counts.get(storage_file_id, 0), page_no)
    return counts


def _is_ocr_text_source(text_source: str) -> bool:
    normalized = text_source.lower()
    return "ocr" in normalized or normalized in {"vlm", "adaptive_vlm", "paddle"}


def _upsert_pdf_pages(
    conn: Any,
    parsed_pages: list[dict[str, Any]],
    *,
    source_file_id_by_storage_file: dict[str, str],
) -> None:
    for page in parsed_pages:
        if not isinstance(page, dict):
            continue
        storage_file_id = _clean(page.get("file_id"))
        source_file_id = source_file_id_by_storage_file.get(storage_file_id)
        if not source_file_id:
            continue
        try:
            page_number = int(page.get("page_no") or 0)
        except (TypeError, ValueError):
            continue
        text = str(page.get("text") or "")
        if page_number <= 0 or not text:
            continue
        text_source = _clean(page.get("source")) or "unknown"
        raw_text = None if _is_ocr_text_source(text_source) else text
        ocr_text = text if _is_ocr_text_source(text_source) else None
        fetch_one(
            conn,
            """
            INSERT INTO pdf_page(
              pdf_page_id, source_file_id, page_number,
              raw_text, ocr_text, text_source
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (source_file_id, page_number) DO UPDATE SET
              raw_text = EXCLUDED.raw_text,
              ocr_text = EXCLUDED.ocr_text,
              text_source = EXCLUDED.text_source
            RETURNING pdf_page_id
            """,
            (
                _stable_id("pdfp", source_file_id, page_number),
                source_file_id,
                page_number,
                raw_text,
                ocr_text,
                text_source,
            ),
        )


def _section_pages(section_file: dict[str, Any]) -> list[int]:
    pages: list[int] = []
    for raw in section_file.get("pages") or []:
        try:
            page_no = int(raw)
        except (TypeError, ValueError):
            continue
        if page_no > 0:
            pages.append(page_no)
    return sorted(set(pages)) or [1]


def _section_ids(section_file: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    index = section_file.get("index")
    try:
        index_text = str(int(index))
    except (TypeError, ValueError):
        index_text = _clean(index)
    section_type = _clean(section_file.get("section_type"))
    if section_type and index_text:
        ids.append(f"{section_type}#{index_text}")
    if index_text:
        ids.append(index_text)
    explicit = _clean(section_file.get("section_id"))
    if explicit:
        ids.append(explicit)
    deduped: list[str] = []
    for value in ids:
        if value and value not in deduped:
            deduped.append(value)
    return deduped


def _first_storage_file_id(
    section_file: dict[str, Any],
    storage_file_ids: list[str],
) -> str:
    for key in ("storage_file_id", "file_id", "source_file_id"):
        value = _clean(section_file.get(key))
        if value:
            return value
    if len(storage_file_ids) == 1:
        return storage_file_ids[0]
    return storage_file_ids[0] if storage_file_ids else ""


def _normalize_title(section_file: dict[str, Any]) -> str:
    for key in ("normalized_title", "document_title", "title", "instance_name", "section_type"):
        value = _clean(section_file.get(key))
        if value:
            return value
    index = _clean(section_file.get("index"))
    return f"section_{index or '0'}"


def _build_classifier_input(section_file: dict[str, Any], normalized_title: str) -> dict[str, Any]:
    document: dict[str, Any] = {
        "normalized_title": normalized_title,
        "document_type": _clean(section_file.get("section_type")),
        "section_type": _clean(section_file.get("section_type")),
        "instance_name": _clean(section_file.get("instance_name")),
        "checklist_category": _clean(section_file.get("checklist_category")),
    }
    text = str(section_file.get("text") or "")
    if text:
        document["text_preview"] = text[:1200]
    return {key: value for key, value in document.items() if value}


def _source_file_payloads(state: GraphState) -> list[dict[str, Any]]:
    parsed_pages = [page for page in (state.get("parsed_pages") or []) if isinstance(page, dict)]
    page_counts = _page_count_by_storage_file(parsed_pages)
    payloads: list[dict[str, Any]] = []
    seen: set[str] = set()
    for file_item in state.get("files") or []:
        if not isinstance(file_item, dict):
            continue
        storage_file_id = _clean(file_item.get("file_id"))
        if not storage_file_id or storage_file_id in seen:
            continue
        seen.add(storage_file_id)
        payloads.append(
            {
                "source_file_id": _stable_id("sf", storage_file_id),
                "storage_file_id": storage_file_id,
                "display_name": _display_name(file_item),
                "mime_type": _clean(file_item.get("mime_type")) or None,
                "page_count": page_counts.get(storage_file_id),
            }
        )
    return payloads


def _chart_document_payloads(
    state: GraphState,
    *,
    source_file_id_by_storage_file: dict[str, str],
) -> list[dict[str, Any]]:
    storage_file_ids = list(source_file_id_by_storage_file.keys())
    documents: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int, int, str]] = set()
    bundles = state.get("document_sections_bundle") or {}
    for review_type, bundle in bundles.items():
        if not isinstance(bundle, dict):
            continue
        for section_file in bundle.get("section_files") or []:
            if not isinstance(section_file, dict):
                continue
            storage_file_id = _first_storage_file_id(section_file, storage_file_ids)
            source_file_id = source_file_id_by_storage_file.get(storage_file_id)
            if not source_file_id:
                continue
            pages = _section_pages(section_file)
            start_page = min(pages)
            end_page = max(pages)
            normalized_title = _normalize_title(section_file)
            instance_key = (source_file_id, start_page, end_page, normalized_title)
            if instance_key in seen_keys:
                continue
            seen_keys.add(instance_key)
            text = str(section_file.get("text") or "")
            text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None
            classifier_input = _build_classifier_input(section_file, normalized_title)
            subtype = classify_chart_document_subtype(classifier_input)
            chart_document_id = _stable_id(
                "cdoc",
                source_file_id,
                start_page,
                end_page,
                normalized_title,
            )
            documents.append(
                {
                    "review_type": str(review_type),
                    "chart_document_id": chart_document_id,
                    "source_file_id": source_file_id,
                    "storage_file_id": storage_file_id,
                    "normalized_title": normalized_title,
                    "document_type": _clean(section_file.get("section_type")) or None,
                    "start_page": start_page,
                    "end_page": end_page,
                    "issued_at": None,
                    "page_spans": [{"page": page_no} for page_no in pages],
                    "text_hash": text_hash,
                    "section_ids": _section_ids(section_file),
                    "section_text": text,
                    "section_type": _clean(section_file.get("section_type")) or None,
                    "classifier_input": classifier_input,
                    "subtype": subtype,
                }
            )
    return documents


def build_chart_asset_payloads(state: GraphState) -> dict[str, list[dict[str, Any]]]:
    source_files = _source_file_payloads(state)
    source_file_id_by_storage_file = {
        str(item["storage_file_id"]): str(item["source_file_id"])
        for item in source_files
    }
    documents = _chart_document_payloads(
        state,
        source_file_id_by_storage_file=source_file_id_by_storage_file,
    )
    return {"source_files": source_files, "chart_documents": documents}


def _upsert_source_file(conn: Any, payload: dict[str, Any]) -> str:
    row = fetch_one(
        conn,
        """
        INSERT INTO source_file(
          source_file_id, storage_file_id, display_name, mime_type, page_count
        ) VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (storage_file_id) DO UPDATE SET
          display_name = EXCLUDED.display_name,
          mime_type = COALESCE(EXCLUDED.mime_type, source_file.mime_type),
          page_count = EXCLUDED.page_count
        RETURNING source_file_id
        """,
        (
            payload["source_file_id"],
            payload["storage_file_id"],
            payload.get("display_name") or "",
            payload.get("mime_type"),
            payload.get("page_count"),
        ),
    )
    return str((row or {}).get("source_file_id") or payload["source_file_id"])


def _upsert_chart_document(conn: Any, payload: dict[str, Any]) -> str:
    row = fetch_one(
        conn,
        """
        INSERT INTO chart_document(
          chart_document_id, source_file_id, normalized_title, document_type,
          start_page, end_page, issued_at, page_spans, text_hash
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
        ON CONFLICT ON CONSTRAINT uq_chart_document_instance DO UPDATE SET
          document_type = EXCLUDED.document_type,
          issued_at = EXCLUDED.issued_at,
          page_spans = EXCLUDED.page_spans,
          text_hash = EXCLUDED.text_hash
        RETURNING chart_document_id
        """,
        (
            payload["chart_document_id"],
            payload["source_file_id"],
            payload["normalized_title"],
            payload.get("document_type"),
            payload["start_page"],
            payload["end_page"],
            payload.get("issued_at"),
            json.dumps(payload.get("page_spans") or [], ensure_ascii=False),
            payload.get("text_hash"),
        ),
    )
    return str((row or {}).get("chart_document_id") or payload["chart_document_id"])


def _upsert_document_subtype_audit(conn: Any, payload: dict[str, Any]) -> str:
    subtype = payload.get("subtype") if isinstance(payload.get("subtype"), dict) else {}
    subtype_audit_id = _stable_id("dsa", payload["chart_document_id"])
    row = fetch_one(
        conn,
        """
        INSERT INTO document_subtype_audit(
          subtype_audit_id, chart_document_id, rule_based_subtype, llm_subtype,
          final_subtype, decision_source, audit_payload
        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (chart_document_id) DO UPDATE SET
          rule_based_subtype = EXCLUDED.rule_based_subtype,
          llm_subtype = EXCLUDED.llm_subtype,
          final_subtype = EXCLUDED.final_subtype,
          decision_source = EXCLUDED.decision_source,
          audit_payload = EXCLUDED.audit_payload
        RETURNING subtype_audit_id
        """,
        (
            subtype_audit_id,
            payload["chart_document_id"],
            subtype.get("rule_based_subtype"),
            subtype.get("llm_subtype"),
            subtype.get("final_subtype"),
            subtype.get("decision_source"),
            json.dumps(subtype.get("audit_payload") or {}, ensure_ascii=False),
        ),
    )
    return str((row or {}).get("subtype_audit_id") or subtype_audit_id)


def _upsert_chart_section(conn: Any, payload: dict[str, Any]) -> str | None:
    section_ids = [str(item or "").strip() for item in payload.get("section_ids") or [] if str(item or "").strip()]
    chart_document_id = _clean(payload.get("chart_document_id"))
    if not chart_document_id:
        return None
    primary_section_id = section_ids[0] if section_ids else f"{chart_document_id}#0"
    try:
        section_order = int(str(primary_section_id).rsplit("#", 1)[-1])
    except (TypeError, ValueError):
        section_order = 0
    chart_section_id = _stable_id("csec", chart_document_id, primary_section_id)
    row = fetch_one(
        conn,
        """
        INSERT INTO chart_section(
          chart_section_id, chart_document_id, section_order, section_title,
          section_type, page_spans, section_text
        ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
        ON CONFLICT (chart_section_id) DO UPDATE SET
          chart_document_id = EXCLUDED.chart_document_id,
          section_order = EXCLUDED.section_order,
          section_title = EXCLUDED.section_title,
          section_type = EXCLUDED.section_type,
          page_spans = EXCLUDED.page_spans,
          section_text = EXCLUDED.section_text
        RETURNING chart_section_id
        """,
        (
            chart_section_id,
            chart_document_id,
            section_order,
            _clean(payload.get("normalized_title")),
            _clean(payload.get("section_type")) or None,
            json.dumps(payload.get("page_spans") or [], ensure_ascii=False),
            payload.get("section_text"),
        ),
    )
    return str((row or {}).get("chart_section_id") or chart_section_id)


def _build_context(documents: list[dict[str, Any]]) -> dict[str, Any]:
    by_finding_id: dict[str, str] = {}
    by_section_id: dict[str, str] = {}
    by_chart_document_id: dict[str, str] = {}
    by_source_file_candidates: dict[str, set[str]] = {}
    chart_document_id_by_section_id: dict[str, str] = {}
    chart_section_id_by_section_id: dict[str, str] = {}
    source_file_id_by_section_id: dict[str, str] = {}

    for document in documents:
        subtype = _clean((document.get("subtype") or {}).get("final_subtype"))
        chart_document_id = _clean(document.get("chart_document_id"))
        chart_section_id = _clean(document.get("chart_section_id"))
        source_file_id = _clean(document.get("source_file_id"))
        if chart_document_id and subtype:
            by_chart_document_id[chart_document_id] = subtype
        if source_file_id and subtype:
            by_source_file_candidates.setdefault(source_file_id, set()).add(subtype)
        for section_id in document.get("section_ids") or []:
            section_id_text = _clean(section_id)
            if not section_id_text:
                continue
            if subtype:
                by_section_id[section_id_text] = subtype
            if chart_document_id:
                chart_document_id_by_section_id[section_id_text] = chart_document_id
            if chart_section_id:
                chart_section_id_by_section_id[section_id_text] = chart_section_id
            if source_file_id:
                source_file_id_by_section_id[section_id_text] = source_file_id

    by_source_file_id = {
        source_file_id: next(iter(subtypes))
        for source_file_id, subtypes in by_source_file_candidates.items()
        if len(subtypes) == 1
    }
    return {
        "document_subtype_by_finding_id": by_finding_id,
        "document_subtype_by_section_id": by_section_id,
        "document_subtype_by_chart_document_id": by_chart_document_id,
        "document_subtype_by_source_file_id": by_source_file_id,
        "chart_document_id_by_section_id": chart_document_id_by_section_id,
        "chart_section_id_by_section_id": chart_section_id_by_section_id,
        "source_file_id_by_section_id": source_file_id_by_section_id,
    }


def _merge_context(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing or {})
    for key, value in incoming.items():
        if isinstance(value, dict):
            current = merged.get(key)
            next_map = dict(current) if isinstance(current, dict) else {}
            next_map.update(value)
            merged[key] = next_map
        else:
            merged[key] = value
    return merged


def populate_chart_assets(conn: Any, state: GraphState) -> GraphState:
    payloads = build_chart_asset_payloads(state)
    source_file_id_by_planned_id: dict[str, str] = {}
    for source_file in payloads["source_files"]:
        persisted_id = _upsert_source_file(conn, source_file)
        source_file_id_by_planned_id[str(source_file["source_file_id"])] = persisted_id
        source_file["source_file_id"] = persisted_id
    _upsert_pdf_pages(
        conn,
        [page for page in (state.get("parsed_pages") or []) if isinstance(page, dict)],
        source_file_id_by_storage_file={
            str(item["storage_file_id"]): str(item["source_file_id"])
            for item in payloads["source_files"]
        },
    )

    persisted_documents: list[dict[str, Any]] = []
    for document in payloads["chart_documents"]:
        planned_source_file_id = str(document.get("source_file_id") or "")
        actual_source_file_id = source_file_id_by_planned_id.get(
            planned_source_file_id,
            planned_source_file_id,
        )
        if actual_source_file_id != planned_source_file_id:
            document["chart_document_id"] = _stable_id(
                "cdoc",
                actual_source_file_id,
                document["start_page"],
                document["end_page"],
                document["normalized_title"],
            )
        document["source_file_id"] = actual_source_file_id
        persisted_chart_document_id = _upsert_chart_document(conn, document)
        document["chart_document_id"] = persisted_chart_document_id
        persisted_chart_section_id = _upsert_chart_section(conn, document)
        if persisted_chart_section_id:
            document["chart_section_id"] = persisted_chart_section_id
        _upsert_document_subtype_audit(conn, document)
        persisted_documents.append(document)

    state["qc_verifier_context"] = _merge_context(
        dict(state.get("qc_verifier_context") or {}),
        _build_context(persisted_documents),
    )
    state["chart_assets"] = {
        "source_files": copy.deepcopy(payloads["source_files"]),
        "chart_documents": copy.deepcopy(persisted_documents),
        "subtype_audit_by_chart_document_id": _subtype_audit_by_chart_document_id(persisted_documents),
        "context": copy.deepcopy(state["qc_verifier_context"]),
    }
    return state


def _subtype_audit_by_chart_document_id(documents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    audit_by_doc: dict[str, dict[str, Any]] = {}
    for document in documents:
        chart_document_id = _clean(document.get("chart_document_id"))
        if not chart_document_id:
            continue
        subtype = document.get("subtype") if isinstance(document.get("subtype"), dict) else {}
        audit_by_doc[chart_document_id] = {
            "rule_based_subtype": subtype.get("rule_based_subtype"),
            "llm_subtype": subtype.get("llm_subtype"),
            "final_subtype": subtype.get("final_subtype"),
            "decision_source": subtype.get("decision_source"),
            "audit_payload": copy.deepcopy(subtype.get("audit_payload") or {}),
        }
    return audit_by_doc
