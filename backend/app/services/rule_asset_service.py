from __future__ import annotations

import csv
import uuid
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.core.storage import require_local_path
from app.services.library_file_service import get_file_or_raise

ALLOWED_RULE_SCOPES = {"case", "general"}
ALLOWED_COLLECTION_STATUSES = {"draft", "published", "archived"}
ALLOWED_CANDIDATE_STATUSES = {"pending", "published", "rejected"}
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
               raw_row_json, mapped_rule_json, review_status, review_note, published_rule_id, created_at, updated_at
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
               severity, rule_card_json, status, owner_user_id, created_at, updated_at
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
    else:
        rows = fetch_all(
            conn,
            """
            SELECT *
            FROM rule_asset_candidate_rows
            WHERE collection_id = %s AND review_status = 'pending'
            ORDER BY created_at ASC
            """,
            (collection_id,),
        )

    published: list[dict[str, Any]] = []
    for row in rows:
        mapped_rule = loads_json(row.get("mapped_rule_json"), {})
        rule_name = _normalize_text(mapped_rule.get("rule_name"))
        capability_type = _normalize_text(mapped_rule.get("capability_type")) or _normalize_text(collection.get("capability_type"))
        severity = _normalize_text(mapped_rule.get("severity"))
        scope = _normalize_scope(mapped_rule.get("scope") or collection.get("scope") or "case")
        judgment_instruction = _normalize_text(((mapped_rule.get("rule_card_json") or {}).get("judgment_instruction")))
        if not rule_name or not capability_type or not severity or not judgment_instruction:
            raise ValueError(f"candidate row not publishable: {row['candidate_row_id']}")

        rule_code = _normalize_text(mapped_rule.get("rule_code")) or None
        rule_card_json = mapped_rule.get("rule_card_json") or {}
        source_trace = mapped_rule.get("source_trace") or {}
        existing_rule_id = str(row.get("published_rule_id") or "").strip() or None

        if not existing_rule_id and rule_code:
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

        if existing_rule_id:
            execute(
                conn,
                """
                UPDATE rule_assets
                SET rule_name = %s,
                    capability_type = %s,
                    scope = %s,
                    severity = %s,
                    rule_card_json = %s,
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
                    "published",
                    collection["owner_user_id"],
                    now,
                    existing_rule_id,
                ),
            )
            rule_id = existing_rule_id
            created_at = None
        else:
            rule_id = str(uuid.uuid4())
            execute(
                conn,
                """
                INSERT INTO rule_assets(
                  rule_id, collection_id, rule_code, rule_name, capability_type, scope,
                  severity, rule_card_json, status, owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    collection["owner_user_id"],
                    now,
                    now,
                ),
            )
            created_at = now

        execute(conn, "DELETE FROM rule_asset_sources WHERE rule_id = %s", (rule_id,))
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
                "owner_user_id": collection["owner_user_id"],
                "created_at": created_at or row.get("created_at") or now,
                "updated_at": now,
                "published_from_candidate_row_id": row["candidate_row_id"],
            }
        )

    if published:
        execute(
            conn,
            "UPDATE rule_collections SET status = %s, updated_at = %s WHERE collection_id = %s",
            ("published", now, collection_id),
        )

    return {
        "collection_id": collection_id,
        "published_count": len(published),
        "rules": published,
    }
