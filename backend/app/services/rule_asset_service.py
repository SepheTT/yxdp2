from __future__ import annotations

import csv
import uuid
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.core.storage import require_local_path
from app.services.library_file_service import get_file_or_raise
from app.services.knowledge_asset_service import register_asset_identity
from app.skills_runtime.prescription_review_engine.asset_loader import compute_asset_content_hash
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES
from app.skills_runtime.structured_asset_provenance import quote_hash

ALLOWED_RULE_SCOPES = {"case", "general"}
ALLOWED_COLLECTION_STATUSES = {"draft", "in_review", "signed", "published", "archived", "deprecated"}
ALLOWED_CANDIDATE_STATUSES = {"pending", "approved", "published", "rejected"}
ALLOWED_REQUIRED_VIEWS = {"patient_facts", "clinical_typing", "missing_critical_info"}


def _normalize_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _normalize_scope(value: Any, *, default: str = "case") -> str:
    normalized = _normalize_text(value).lower()
    if not normalized:
        return default
    if normalized not in ALLOWED_RULE_SCOPES:
        raise ValueError(f"invalid scope: {value}")
    return normalized


def _split_multi_value(value: Any) -> list[str]:
    if isinstance(value, list):
        items = [str(item or "").strip() for item in value]
    else:
        text = str(value or "")
        items = []
        for raw in text.replace("；", ",").replace(";", ",").replace("、", ",").replace("|", ",").split(","):
            item = raw.strip()
            if item:
                items.append(item)

    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _risk_level_from_severity(severity: str) -> str:
    normalized = _normalize_text(severity).upper()
    if normalized in {"A", "HIGH", "严重", "高"}:
        return "high"
    if normalized in {"B", "MEDIUM", "中", "中等"}:
        return "medium"
    return "low"


def _source_ref_hash_matches(quote: str, expected_hash: str) -> bool:
    expected = _normalize_text(expected_hash)
    if expected.startswith("sha256:"):
        expected = expected.split(":", 1)[1]
    actual = quote_hash(quote)
    if actual.startswith("sha256:"):
        actual = actual.split(":", 1)[1]
    return bool(quote) and bool(expected) and actual == expected


def _validate_source_ref_quote_hashes(rule_id: str, rule_card: dict[str, Any]) -> None:
    refs = rule_card.get("source_refs") if isinstance(rule_card.get("source_refs"), list) else []
    for index, source_ref in enumerate(refs, start=1):
        if not isinstance(source_ref, dict):
            continue
        quote = _normalize_text(source_ref.get("quote_text") or source_ref.get("text") or source_ref.get("source_text"))
        expected_hash = _normalize_text(source_ref.get("quote_hash"))
        if quote and expected_hash and not _source_ref_hash_matches(quote, expected_hash):
            chunk_id = _normalize_text(source_ref.get("source_chunk_id") or source_ref.get("chunk_id")) or str(index)
            raise ValueError(f"SOURCE_REF_QUOTE_HASH_MISMATCH:{rule_id}:{chunk_id}")


def _require_owner(row: dict[str, Any] | None, *, user_id: str, is_admin: bool) -> dict[str, Any]:
    if not row:
        raise ValueError("RULE_COLLECTION_NOT_FOUND")
    if is_admin:
        return row
    if str(row.get("owner_user_id") or "") != user_id:
        raise PermissionError("RULE_COLLECTION_FORBIDDEN")
    return row


def _parse_csv_rows(path: Path, *, delimiter: str) -> list[tuple[str | None, int, dict[str, str]]]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        if not reader.fieldnames:
            return []
        rows: list[tuple[str | None, int, dict[str, str]]] = []
        for row_index, row in enumerate(reader, start=2):
            normalized = {str(key or "").strip(): str(value or "").strip() for key, value in (row or {}).items()}
            if any(value for value in normalized.values()):
                rows.append((None, row_index, normalized))
        return rows


def _parse_excel_rows(path: Path, *, sheet_name: str | None = None) -> list[tuple[str | None, int, dict[str, str]]]:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path), read_only=True, data_only=True)
    rows: list[tuple[str | None, int, dict[str, str]]] = []
    try:
        worksheets = workbook.worksheets
        if sheet_name:
            worksheets = [ws for ws in worksheets if ws.title == sheet_name]
            if not worksheets:
                raise ValueError(f"sheet not found: {sheet_name}")

        for worksheet in worksheets:
            rows_iter = worksheet.iter_rows(values_only=True)
            header_row = next(rows_iter, None)
            if not header_row:
                continue
            headers = [str(value or "").strip() for value in header_row]
            if not any(headers):
                continue
            for row_index, row in enumerate(rows_iter, start=2):
                normalized = {
                    headers[col_index]: str(value or "").strip()
                    for col_index, value in enumerate(row[: len(headers)])
                    if str(headers[col_index] or "").strip()
                }
                if any(value for value in normalized.values()):
                    rows.append((worksheet.title, row_index, normalized))
        return rows
    finally:
        workbook.close()


def _load_candidate_file_rows(file_row: dict[str, Any], *, sheet_name: str | None = None) -> list[tuple[str | None, int, dict[str, str]]]:
    path = require_local_path(file_row)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return _parse_csv_rows(path, delimiter=",")
    if suffix == ".tsv":
        return _parse_csv_rows(path, delimiter="\t")
    if suffix == ".xlsx":
        return _parse_excel_rows(path, sheet_name=sheet_name)
    raise ValueError(f"unsupported rule candidate file type: {suffix or 'unknown'}")


def _mapped_value(row: dict[str, str], column_mapping: dict[str, str], defaults: dict[str, Any], key: str) -> Any:
    column_name = _normalize_text(column_mapping.get(key))
    if column_name:
        return row.get(column_name, "")
    return defaults.get(key)


def _build_mapped_rule(
    row: dict[str, str],
    *,
    file_row: dict[str, Any],
    sheet_name: str | None,
    row_number: int,
    column_mapping: dict[str, str],
    defaults: dict[str, Any],
) -> dict[str, Any]:
    rule_code = _normalize_text(_mapped_value(row, column_mapping, defaults, "rule_code"))
    rule_name = _normalize_text(_mapped_value(row, column_mapping, defaults, "rule_name"))
    capability_type = _normalize_text(_mapped_value(row, column_mapping, defaults, "capability_type"))
    severity = _normalize_text(_mapped_value(row, column_mapping, defaults, "severity"))
    scope = _normalize_scope(_mapped_value(row, column_mapping, defaults, "scope") or defaults.get("scope") or "case")

    clinical_domains = _split_multi_value(_mapped_value(row, column_mapping, defaults, "clinical_domains"))
    case_kinds = _split_multi_value(_mapped_value(row, column_mapping, defaults, "case_kinds"))
    capability_types = _split_multi_value(_mapped_value(row, column_mapping, defaults, "capability_types") or capability_type)
    required_views = [
        item for item in _split_multi_value(_mapped_value(row, column_mapping, defaults, "required_views"))
        if item in ALLOWED_REQUIRED_VIEWS
    ]
    trigger_hints = _split_multi_value(_mapped_value(row, column_mapping, defaults, "trigger_hints"))
    judgment_instruction = _normalize_text(_mapped_value(row, column_mapping, defaults, "judgment_instruction"))
    explanation_template = _normalize_text(_mapped_value(row, column_mapping, defaults, "explanation_template"))
    output_title = _normalize_text(_mapped_value(row, column_mapping, defaults, "output_title") or rule_name)
    output_finding_type = _normalize_text(_mapped_value(row, column_mapping, defaults, "output_finding_type") or "issue").lower() or "issue"
    output_risk_level = _normalize_text(
        _mapped_value(row, column_mapping, defaults, "output_risk_level") or _risk_level_from_severity(severity)
    ).lower() or _risk_level_from_severity(severity)

    source_trace = {
        "source_type": "file_row",
        "file_id": file_row.get("file_id"),
        "original_name": file_row.get("original_name"),
        "sheet_name": sheet_name,
        "row_number": row_number,
        "raw_row": row,
    }

    return {
        "rule_code": rule_code,
        "rule_name": rule_name,
        "capability_type": capability_type,
        "severity": severity,
        "scope": scope,
        "rule_card_json": {
            "applies_to": {
                "capability_types": capability_types,
                "clinical_domains": clinical_domains,
                "case_kinds": case_kinds,
            },
            "required_views": required_views,
            "trigger_hints": trigger_hints,
            "judgment_instruction": judgment_instruction,
            "output_template": {
                "finding_type": output_finding_type,
                "title": output_title,
                "risk_level": output_risk_level,
            },
            "explanation_template": explanation_template,
        },
        "source_trace": source_trace,
    }


def _serialize_candidate_row(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["raw_row"] = loads_json(item.pop("raw_row_json", None), {})
    item["mapped_rule"] = loads_json(item.pop("mapped_rule_json", None), {})
    return item


def _serialize_rule_asset(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["rule_card_json"] = loads_json(item.get("rule_card_json"), {})
    return item


def _dictionary_missing_keys(dictionaries: Any) -> list[str]:
    if not isinstance(dictionaries, dict):
        return sorted(CLINICAL_DICTIONARY_FILES)
    return sorted(key for key in CLINICAL_DICTIONARY_FILES if key not in dictionaries)


def _canonical_rule_id(mapped_rule: dict[str, Any], fallback: str | None = None) -> str:
    rule_card = mapped_rule.get("rule_card_json") if isinstance(mapped_rule.get("rule_card_json"), dict) else {}
    return (
        _normalize_text(rule_card.get("rule_id") or rule_card.get("id"))
        or _normalize_text(mapped_rule.get("rule_id"))
        or _normalize_text(fallback)
    )


def _next_asset_version(current_version: Any, *, same_content: bool) -> str:
    current = _normalize_text(current_version)
    if same_content and current:
        return current
    if not current:
        return "1"
    try:
        return str(int(current) + 1)
    except ValueError:
        return "1"


def _published_rule_payload(conn: Any, collection_id: str) -> dict[str, dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT rule_id, rule_card_json
        FROM rule_assets
        WHERE collection_id = %s AND status = 'published'
        ORDER BY rule_id ASC
        """,
        (collection_id,),
    )
    rules: dict[str, dict[str, Any]] = {}
    for row in rows:
        rule_id = _normalize_text(row.get("rule_id"))
        card = loads_json(row.get("rule_card_json"), {})
        if rule_id and isinstance(card, dict):
            rules[rule_id] = card
    return rules


def create_rule_collection(
    conn: Any,
    *,
    collection_name: str,
    capability_type: str | None,
    scope: str,
    description: str | None,
    user_id: str,
) -> dict[str, Any]:
    now = utc_now_iso()
    collection_id = str(uuid.uuid4())
    normalized_scope = _normalize_scope(scope)
    execute(
        conn,
        """
        INSERT INTO rule_collections(
          collection_id, collection_name, capability_type, scope, description,
          status, owner_user_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            collection_id,
            _normalize_text(collection_name),
            _normalize_text(capability_type) or None,
            normalized_scope,
            _normalize_text(description) or None,
            "draft",
            user_id,
            now,
            now,
        ),
    )
    return {
        "collection_id": collection_id,
        "collection_name": _normalize_text(collection_name),
        "capability_type": _normalize_text(capability_type) or None,
        "scope": normalized_scope,
        "description": _normalize_text(description) or None,
        "status": "draft",
        "owner_user_id": user_id,
        "created_at": now,
        "updated_at": now,
    }


def list_rule_collections(conn: Any, *, user_id: str, is_admin: bool) -> list[dict[str, Any]]:
    params: tuple[Any, ...] = ()
    where_sql = ""
    if not is_admin:
        where_sql = "WHERE rc.owner_user_id = %s"
        params = (user_id,)

    rows = fetch_all(
        conn,
        f"""
        SELECT rc.collection_id, rc.collection_name, rc.capability_type, rc.scope, rc.description,
               rc.status, rc.owner_user_id, rc.created_at, rc.updated_at,
               (SELECT COUNT(1) FROM rule_asset_candidate_rows car WHERE car.collection_id = rc.collection_id) AS candidate_count,
               (SELECT COUNT(1) FROM rule_assets ra WHERE ra.collection_id = rc.collection_id AND ra.status = 'published') AS published_rule_count
        FROM rule_collections rc
        {where_sql}
        ORDER BY rc.created_at DESC
        """,
        params,
    )
    return [dict(row) for row in rows]


def list_runtime_rule_collections(conn: Any, *, user_id: str, is_admin: bool) -> list[dict[str, Any]]:
    owner_filter = "" if is_admin else " AND owner_user_id = %s"
    return fetch_all(
        conn,
        f"""SELECT collection_id, collection_name, capability_type, scope, description, status
            FROM rule_collections WHERE scope = 'case' AND status = 'published'{owner_filter}
            ORDER BY created_at DESC, collection_id""",
        () if is_admin else (user_id,),
    )


def get_rule_collection_detail(conn: Any, collection_id: str, *, user_id: str, is_admin: bool) -> dict[str, Any]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    _require_owner(collection, user_id=user_id, is_admin=is_admin)
    assert collection is not None
    return {
        "collection": dict(collection),
        "candidate_rows": list_rule_candidate_rows(conn, collection_id, user_id=user_id, is_admin=is_admin),
        "rules": list_rule_assets(conn, collection_id, user_id=user_id, is_admin=is_admin),
    }


def list_rule_candidate_rows(conn: Any, collection_id: str, *, user_id: str, is_admin: bool) -> list[dict[str, Any]]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    _require_owner(collection, user_id=user_id, is_admin=is_admin)
    rows = fetch_all(
        conn,
        """
        SELECT candidate_row_id, collection_id, source_file_id, source_sheet_name, source_row_number,
               raw_row_json, mapped_rule_json, review_status, review_note, reviewer_user_id,
               reviewed_at, published_rule_id, created_at, updated_at
        FROM rule_asset_candidate_rows
        WHERE collection_id = %s
        ORDER BY created_at ASC, source_sheet_name ASC NULLS FIRST, source_row_number ASC NULLS FIRST
        """,
        (collection_id,),
    )
    return [_serialize_candidate_row(row) for row in rows]


def list_rule_assets(conn: Any, collection_id: str, *, user_id: str, is_admin: bool) -> list[dict[str, Any]]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    _require_owner(collection, user_id=user_id, is_admin=is_admin)
    rows = fetch_all(
        conn,
        """
        SELECT rule_id, collection_id, rule_code, rule_name, capability_type, scope,
               severity, rule_card_json, status, evidence_grade, alert_level,
               owner_user_id, created_at, updated_at
        FROM rule_assets
        WHERE collection_id = %s
        ORDER BY created_at ASC, rule_name ASC
        """,
        (collection_id,),
    )
    return [_serialize_rule_asset(row) for row in rows]


def import_candidate(
    conn: Any,
    collection_id: str,
    *,
    rules: list[dict[str, Any]],
    dictionaries: dict[str, Any],
    source_traces: dict[str, Any] | None = None,
) -> dict[str, Any]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    if not collection:
        raise ValueError("RULE_COLLECTION_NOT_FOUND")
    now = utc_now_iso()
    source_traces = source_traces or {}
    execute(
        conn,
        """
        UPDATE rule_collections
        SET draft_dictionaries_json = %s,
            updated_at = %s
        WHERE collection_id = %s
        """,
        (dumps_json(dictionaries), now, collection_id),
    )

    imported: list[dict[str, Any]] = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        rule_id = _normalize_text(rule.get("rule_id") or rule.get("id"))
        if not rule_id:
            raise ValueError("rule_id_missing")
        mapped_rule = {
            "rule_code": _normalize_text(rule.get("rule_code")) or rule_id,
            "rule_name": _normalize_text(rule.get("rule_name")) or rule_id,
            "capability_type": _normalize_text(rule.get("capability_type")) or _normalize_text(collection.get("capability_type")),
            "scope": _normalize_scope(rule.get("scope") or collection.get("scope") or "case"),
            "severity": _normalize_text(rule.get("severity")) or "medium",
            "evidence_grade": _normalize_text(rule.get("evidence_grade")) or None,
            "alert_level": _normalize_text(rule.get("alert_level")) or None,
            "rule_card_json": rule,
            "source_trace": source_traces.get(rule_id) or {"source_refs": rule.get("source_refs") or []},
        }
        candidate_row_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO rule_asset_candidate_rows(
              candidate_row_id, collection_id, source_file_id, source_sheet_name, source_row_number,
              raw_row_json, mapped_rule_json, review_status, review_note, published_rule_id, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                candidate_row_id,
                collection_id,
                None,
                None,
                None,
                dumps_json(rule),
                dumps_json(mapped_rule),
                "pending",
                None,
                None,
                now,
                now,
            ),
        )
        imported.append(
            {
                "candidate_row_id": candidate_row_id,
                "collection_id": collection_id,
                "raw_row": rule,
                "mapped_rule": mapped_rule,
                "review_status": "pending",
                "created_at": now,
                "updated_at": now,
            }
        )
    return {
        "collection_id": collection_id,
        "imported_count": len(imported),
        "candidate_rows": imported,
    }


def import_rule_candidate_file(
    conn: Any,
    collection_id: str,
    *,
    file_id: str,
    sheet_name: str | None,
    column_mapping: dict[str, str],
    defaults: dict[str, Any],
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    _require_owner(collection, user_id=user_id, is_admin=is_admin)
    file_row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    rows = _load_candidate_file_rows(file_row, sheet_name=sheet_name)
    now = utc_now_iso()

    imported: list[dict[str, Any]] = []
    for source_sheet_name, row_number, raw_row in rows:
        mapped_rule = _build_mapped_rule(
            raw_row,
            file_row=file_row,
            sheet_name=source_sheet_name,
            row_number=row_number,
            column_mapping=column_mapping,
            defaults=defaults,
        )
        candidate_row_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO rule_asset_candidate_rows(
              candidate_row_id, collection_id, source_file_id, source_sheet_name, source_row_number,
              raw_row_json, mapped_rule_json, review_status, review_note, published_rule_id, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                candidate_row_id,
                collection_id,
                file_id,
                source_sheet_name,
                row_number,
                dumps_json(raw_row),
                dumps_json(mapped_rule),
                "pending",
                None,
                None,
                now,
                now,
            ),
        )
        imported.append(
            {
                "candidate_row_id": candidate_row_id,
                "collection_id": collection_id,
                "source_file_id": file_id,
                "source_sheet_name": source_sheet_name,
                "source_row_number": row_number,
                "raw_row": raw_row,
                "mapped_rule": mapped_rule,
                "review_status": "pending",
                "review_note": None,
                "published_rule_id": None,
                "created_at": now,
                "updated_at": now,
            }
        )

    return {
        "collection_id": collection_id,
        "file_id": file_id,
        "sheet_name": sheet_name,
        "imported_count": len(imported),
        "candidate_rows": imported,
    }


def review_rule_candidate_rows(
    conn: Any,
    collection_id: str,
    *,
    candidate_row_ids: list[str],
    review_status: str,
    review_note: str | None,
    reviewer_user_id: str,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    _require_owner(collection, user_id=user_id, is_admin=is_admin)

    normalized_status = _normalize_text(review_status).lower()
    if normalized_status not in {"approved", "rejected"}:
        raise ValueError("INVALID_REVIEW_STATUS")
    clean_ids = [str(item).strip() for item in candidate_row_ids if str(item).strip()]
    if not clean_ids:
        raise ValueError("CANDIDATE_ROW_IDS_REQUIRED")

    rows = fetch_all(
        conn,
        """
        SELECT candidate_row_id, review_status
        FROM rule_asset_candidate_rows
        WHERE collection_id = %s AND candidate_row_id = ANY(%s)
        ORDER BY created_at ASC
        """,
        (collection_id, clean_ids),
    )
    found_ids = {str(row["candidate_row_id"]) for row in rows}
    missing_ids = sorted(set(clean_ids) - found_ids)
    if missing_ids:
        raise ValueError(f"CANDIDATE_ROWS_NOT_FOUND:{','.join(missing_ids)}")
    published_ids = [str(row["candidate_row_id"]) for row in rows if row.get("review_status") == "published"]
    if published_ids:
        raise ValueError(f"CANDIDATE_ROWS_ALREADY_PUBLISHED:{','.join(published_ids)}")

    now = utc_now_iso()
    execute(
        conn,
        """
        UPDATE rule_asset_candidate_rows
        SET review_status = %s,
            review_note = %s,
            reviewer_user_id = %s,
            reviewed_at = %s,
            updated_at = %s
        WHERE collection_id = %s AND candidate_row_id = ANY(%s)
        """,
        (
            normalized_status,
            _normalize_text(review_note) or None,
            reviewer_user_id,
            now,
            now,
            collection_id,
            clean_ids,
        ),
    )
    return {
        "collection_id": collection_id,
        "review_status": normalized_status,
        "reviewed_count": len(rows),
        "candidate_row_ids": clean_ids,
        "reviewer_user_id": reviewer_user_id,
        "reviewed_at": now,
    }


def sign_rule_collection(
    conn: Any,
    collection_id: str,
    *,
    reviewer_user_id: str,
    is_clinical_reviewer: bool,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    collection = _require_owner(collection, user_id=user_id, is_admin=is_admin)
    if not is_clinical_reviewer:
        raise PermissionError("CLINICAL_REVIEWER_REQUIRED")

    pending = fetch_one(
        conn,
        """
        SELECT COUNT(1) AS count
        FROM rule_asset_candidate_rows
        WHERE collection_id = %s AND review_status = 'pending'
        """,
        (collection_id,),
    )
    if int((pending or {}).get("count") or 0) > 0:
        raise ValueError("CANDIDATE_ROWS_PENDING")

    now = utc_now_iso()
    execute(
        conn,
        """
        UPDATE rule_collections
        SET status = %s,
            signed_by = %s,
            signed_at = %s,
            updated_at = %s
        WHERE collection_id = %s
        """,
        ("signed", reviewer_user_id, now, now, collection_id),
    )
    return {
        "collection_id": collection_id,
        "status": "signed",
        "signed_by": reviewer_user_id,
        "signed_at": now,
        "owner_user_id": collection["owner_user_id"],
    }


def publish_rule_candidates(
    conn: Any,
    collection_id: str,
    *,
    candidate_row_ids: list[str],
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    collection = _require_owner(collection, user_id=user_id, is_admin=is_admin)
    now = utc_now_iso()

    clean_ids = [str(item).strip() for item in candidate_row_ids if str(item).strip()]
    if clean_ids:
        rows = fetch_all(
            conn,
            """
            SELECT *
            FROM rule_asset_candidate_rows
            WHERE collection_id = %s AND candidate_row_id = ANY(%s)
            ORDER BY created_at ASC
            """,
            (collection_id, clean_ids),
        )
        found_ids = {str(row["candidate_row_id"]) for row in rows}
        missing_ids = sorted(set(clean_ids) - found_ids)
        if missing_ids:
            raise ValueError(f"CANDIDATE_ROWS_NOT_FOUND:{','.join(missing_ids)}")
    else:
        rows = fetch_all(
            conn,
            """
            SELECT *
            FROM rule_asset_candidate_rows
            WHERE collection_id = %s AND review_status = 'approved'
            ORDER BY created_at ASC
            """,
            (collection_id,),
        )

    actionable_rows = [row for row in rows if row.get("review_status") == "approved"]
    if clean_ids:
        invalid_rows = [
            str(row["candidate_row_id"])
            for row in rows
            if row.get("review_status") not in {"approved", "published"}
        ]
        if invalid_rows:
            raise ValueError(f"CANDIDATE_ROWS_NOT_APPROVED:{','.join(invalid_rows)}")

    status = _normalize_text(collection.get("status")).lower()
    if status != "signed":
        if not (status == "published" and not actionable_rows):
            raise ValueError("RULE_COLLECTION_NOT_SIGNED")

    dictionaries = loads_json(collection.get("draft_dictionaries_json"), {})
    if not dictionaries and collection.get("clinical_dictionaries_json"):
        dictionaries = loads_json(collection.get("clinical_dictionaries_json"), {})
    missing_dictionary_keys = _dictionary_missing_keys(dictionaries)
    if missing_dictionary_keys:
        raise ValueError(f"ASSET_DICTIONARIES_INCOMPLETE:{','.join(missing_dictionary_keys)}")

    published: list[dict[str, Any]] = []
    for row in actionable_rows:
        mapped_rule = loads_json(row.get("mapped_rule_json"), {})
        rule_name = _normalize_text(mapped_rule.get("rule_name"))
        capability_type = _normalize_text(mapped_rule.get("capability_type")) or _normalize_text(collection.get("capability_type"))
        severity = _normalize_text(mapped_rule.get("severity"))
        scope = _normalize_scope(mapped_rule.get("scope") or collection.get("scope") or "case")
        judgment_instruction = _normalize_text(((mapped_rule.get("rule_card_json") or {}).get("judgment_instruction")))
        rule_card_json = mapped_rule.get("rule_card_json") or {}
        has_structured_evaluation = bool((rule_card_json.get("evaluation") or {}).get("conditions"))
        if not rule_name or not capability_type or not severity or not (judgment_instruction or has_structured_evaluation):
            raise ValueError(f"candidate row not publishable: {row['candidate_row_id']}")

        rule_code = _normalize_text(mapped_rule.get("rule_code")) or None
        evidence_grade = _normalize_text(rule_card_json.get("evidence_grade") or mapped_rule.get("evidence_grade")) or None
        alert_level = _normalize_text(rule_card_json.get("alert_level") or mapped_rule.get("alert_level")) or None
        if has_structured_evaluation and (not evidence_grade or not alert_level):
            raise ValueError(f"candidate row missing evidence contract: {row['candidate_row_id']}")
        card_rule_id = _normalize_text(rule_card_json.get("rule_id") or rule_card_json.get("id"))
        target_rule_id = _canonical_rule_id(mapped_rule)
        if not target_rule_id:
            target_rule_id = str(uuid.uuid4())
            rule_card_json = dict(rule_card_json)
            rule_card_json["rule_id"] = target_rule_id
        source_trace = mapped_rule.get("source_trace") or {}
        existing_rule_id = target_rule_id
        _validate_source_ref_quote_hashes(existing_rule_id, rule_card_json)

        existing = fetch_one(conn, "SELECT rule_id FROM rule_assets WHERE rule_id = %s", (target_rule_id,))
        if not existing and not card_rule_id and rule_code:
            existing = fetch_one(
                conn,
                """
                SELECT rule_id
                FROM rule_assets
                WHERE collection_id = %s AND rule_code = %s
                ORDER BY created_at ASC
                LIMIT 1
                """,
                (collection_id, rule_code),
            )
            if existing:
                existing_rule_id = existing["rule_id"]
                rule_card_json = dict(rule_card_json)
                rule_card_json["rule_id"] = existing_rule_id

        if existing:
            execute(
                conn,
                """
                UPDATE rule_assets
                SET rule_name = %s,
                    capability_type = %s,
                    scope = %s,
                    severity = %s,
                    rule_card_json = %s,
                    evidence_grade = %s,
                    alert_level = %s,
                    status = %s,
                    owner_user_id = %s,
                    updated_at = %s
                WHERE rule_id = %s
                """,
                (
                    rule_name,
                    capability_type,
                    scope,
                    severity,
                    dumps_json(rule_card_json),
                    evidence_grade,
                    alert_level,
                    "published",
                    collection["owner_user_id"],
                    now,
                    existing_rule_id,
                ),
            )
            rule_id = existing_rule_id
            created_at = None
        else:
            rule_id = existing_rule_id
            execute(
                conn,
                """
                INSERT INTO rule_assets(
                  rule_id, collection_id, rule_code, rule_name, capability_type, scope,
                  severity, rule_card_json, status, evidence_grade, alert_level,
                  owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    rule_id,
                    collection_id,
                    rule_code,
                    rule_name,
                    capability_type,
                    scope,
                    severity,
                    dumps_json(rule_card_json),
                    "published",
                    evidence_grade,
                    alert_level,
                    collection["owner_user_id"],
                    now,
                    now,
                ),
            )
            created_at = now

        execute(conn, "DELETE FROM rule_asset_sources WHERE rule_id = %s", (rule_id,))
        source_refs = rule_card_json.get("source_refs") if isinstance(rule_card_json.get("source_refs"), list) else []
        if source_refs:
            for index, source_ref in enumerate(source_refs, start=1):
                if not isinstance(source_ref, dict):
                    continue
                kb_doc_id = _normalize_text(source_ref.get("doc_id") or source_ref.get("kb_doc_id")) or None
                if kb_doc_id and not fetch_one(conn, "SELECT doc_id FROM kb_documents WHERE doc_id = %s", (kb_doc_id,)):
                    raise ValueError(f"SOURCE_DOC_NOT_FOUND:{kb_doc_id}")
                trace = dict(source_ref)
                trace.setdefault("source_trace", source_trace)
                trace.setdefault("source_ref_index", index)
                execute(
                    conn,
                    """
                    INSERT INTO rule_asset_sources(
                      source_id, rule_id, source_file_id, kb_doc_id, source_sheet_name, source_row_number,
                      source_text, source_trace_json, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(uuid.uuid4()),
                        rule_id,
                        row.get("source_file_id"),
                        kb_doc_id,
                        row.get("source_sheet_name"),
                        row.get("source_row_number"),
                        _normalize_text(source_ref.get("quote_text") or source_ref.get("text") or source_ref.get("source_text")),
                        dumps_json(trace),
                        now,
                    ),
                )
        else:
            execute(
                conn,
                """
                INSERT INTO rule_asset_sources(
                  source_id, rule_id, source_file_id, kb_doc_id, source_sheet_name, source_row_number,
                  source_text, source_trace_json, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    rule_id,
                    row.get("source_file_id"),
                    None,
                    row.get("source_sheet_name"),
                    row.get("source_row_number"),
                    _normalize_text(" | ".join(str(value or "") for value in (loads_json(row.get("raw_row_json"), {}) or {}).values())),
                    dumps_json(source_trace),
                    now,
                ),
            )
        execute(
            conn,
            """
            UPDATE rule_asset_candidate_rows
            SET review_status = %s,
                published_rule_id = %s,
                updated_at = %s
            WHERE candidate_row_id = %s
            """,
            ("published", rule_id, now, row["candidate_row_id"]),
        )

        published.append(
            {
                "rule_id": rule_id,
                "collection_id": collection_id,
                "rule_code": rule_code,
                "rule_name": rule_name,
                "capability_type": capability_type,
                "scope": scope,
                "severity": severity,
                "rule_card_json": rule_card_json,
                "status": "published",
                "evidence_grade": evidence_grade,
                "alert_level": alert_level,
                "owner_user_id": collection["owner_user_id"],
                "created_at": created_at or row.get("created_at") or now,
                "updated_at": now,
                "published_from_candidate_row_id": row["candidate_row_id"],
            }
        )

    rules_payload = _published_rule_payload(conn, collection_id)
    if not rules_payload:
        raise ValueError("NO_PUBLISHED_RULES")
    for rule_id, rule_card in rules_payload.items():
        _validate_source_ref_quote_hashes(rule_id, rule_card)
    content_hash = compute_asset_content_hash(rules=rules_payload, dictionaries=dictionaries)
    same_content = bool(_normalize_text(collection.get("content_hash")) == content_hash)
    version = _next_asset_version(collection.get("version"), same_content=same_content)
    asset_doc_id = register_asset_identity(
        conn,
        collection_id=collection_id,
        title=_normalize_text(collection.get("collection_name")) or collection_id,
        kb_tier="system",
        owner_user_id=collection["owner_user_id"],
    )
    execute(
        conn,
        """
        UPDATE rule_collections
        SET status = %s,
            version = %s,
            content_hash = %s,
            clinical_dictionaries_json = %s,
            updated_at = %s
        WHERE collection_id = %s
        """,
        ("published", version, content_hash, dumps_json(dictionaries), now, collection_id),
    )

    return {
        "collection_id": collection_id,
        "published_count": len(published),
        "asset_doc_id": asset_doc_id,
        "version": version,
        "content_hash": content_hash,
        "rules": published,
    }
