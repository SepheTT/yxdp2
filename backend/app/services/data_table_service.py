from __future__ import annotations

import csv
import hashlib
import json
import logging
import re
import uuid
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, fetch_one, utc_now_iso
from app.core.storage import resolve_file_reference_path

logger = logging.getLogger(__name__)

MAX_TABLE_NAME_LEN = 63
MAX_QUERY_ROWS = 200
_FORBIDDEN_SQL_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "GRANT",
    "COPY",
    "EXECUTE",
)


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _sanitize_table_name(skill_id: str, file_id: str, sheet_name: str | None = None) -> str:
    """Generate a deterministic, collision-resistant PG table name.

    Uses file_id instead of original_name so same-name files do not collide.
    """
    prefix = f"sdt_{str(skill_id)[:8]}"
    file_hash = hashlib.md5(str(file_id).encode("utf-8")).hexdigest()[:8]
    name = f"{prefix}__f_{file_hash}"
    if sheet_name:
        sheet_hash = hashlib.md5(str(sheet_name).encode("utf-8")).hexdigest()[:6]
        name += f"__s_{sheet_hash}"
    return name.lower()[:MAX_TABLE_NAME_LEN]


def _sanitize_headers(raw_headers: list[str]) -> list[str]:
    """Normalize headers so they are safe, non-empty, and unique."""
    sanitized: list[str] = []
    for idx, header in enumerate(raw_headers):
        value = re.sub(r"\s+", "_", str(header or "").strip())
        value = value.replace('"', "")
        value = re.sub(r"[^\w\u4e00-\u9fff]", "_", value)
        value = re.sub(r"_+", "_", value).strip("_")
        if not value:
            value = f"col_{idx}"
        sanitized.append(value)

    seen: dict[str, int] = {}
    unique_headers: list[str] = []
    for header in sanitized:
        key = header.lower()
        if key in seen:
            seen[key] += 1
            unique_headers.append(f"{header}_{seen[key]}")
        else:
            seen[key] = 1
            unique_headers.append(header)
    return unique_headers


def _resolve_import_path(file_ref: str | dict[str, Any]) -> Path:
    return resolve_file_reference_path(file_ref)


def _import_single_table(
    conn: Any,
    *,
    skill_id: str,
    file_id: str,
    pg_table: str,
    original_name: str,
    headers: list[str],
    rows: list[list[str]],
    sheet_name: str | None = None,
    owner_user_id: str = "default",
) -> dict[str, Any]:
    if not headers:
        raise ValueError("表头为空，无法导入")

    table_sql = _quote_ident(pg_table)
    column_sql = ", ".join(f"{_quote_ident(header)} TEXT" for header in headers)
    insert_columns = ", ".join(_quote_ident(header) for header in headers)
    placeholders = ", ".join(["%s"] * len(headers))
    insert_sql = f"INSERT INTO {table_sql} ({insert_columns}) VALUES ({placeholders})"

    conn.execute(f"DROP TABLE IF EXISTS {table_sql}")
    conn.execute(f"CREATE TABLE {table_sql} ({column_sql})")

    for row in rows:
        padded = (list(row) + [""] * len(headers))[: len(headers)]
        conn.execute(insert_sql, tuple(padded))

    table_id = str(uuid.uuid4())
    now = utc_now_iso()
    conn.execute(
        "DELETE FROM skill_data_tables WHERE skill_id = %s AND pg_table_name = %s",
        (skill_id, pg_table),
    )
    conn.execute(
        """
        INSERT INTO skill_data_tables
          (table_id, skill_id, source_file_id, pg_table_name, original_name,
           sheet_name, column_names, row_count, enabled, owner_user_id, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            table_id,
            skill_id,
            file_id,
            pg_table,
            original_name,
            sheet_name,
            json.dumps(headers, ensure_ascii=False),
            len(rows),
            True,
            owner_user_id,
            now,
            now,
        ),
    )
    return {
        "table_id": table_id,
        "pg_table_name": pg_table,
        "sheet_name": sheet_name,
        "column_names": headers,
        "row_count": len(rows),
        "original_name": original_name,
    }


def import_csv_as_table(
    conn: Any,
    skill_id: str,
    file_id: str,
    stored_path: str | dict[str, Any],
    original_name: str,
    *,
    owner_user_id: str = "default",
) -> list[dict[str, Any]]:
    path = _resolve_import_path(stored_path)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","

    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        raw_headers = next(reader, None)
        if raw_headers is None:
            raise ValueError(f"{original_name} 为空文件，无法导入")
        headers = _sanitize_headers([str(value) if value is not None else "" for value in raw_headers])
        rows = [[str(value) if value is not None else "" for value in row] for row in reader]

    pg_table = _sanitize_table_name(skill_id, file_id)
    conn.execute("SAVEPOINT import_csv_as_table")
    try:
        result = _import_single_table(
            conn,
            skill_id=skill_id,
            file_id=file_id,
            pg_table=pg_table,
            original_name=original_name,
            headers=headers,
            rows=rows,
            owner_user_id=owner_user_id,
        )
        conn.execute("RELEASE SAVEPOINT import_csv_as_table")
        return [result]
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT import_csv_as_table")
        raise


def import_excel_as_table(
    conn: Any,
    skill_id: str,
    file_id: str,
    stored_path: str | dict[str, Any],
    original_name: str,
    *,
    owner_user_id: str = "default",
) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    workbook = load_workbook(str(_resolve_import_path(stored_path)), read_only=True, data_only=True)
    results: list[dict[str, Any]] = []
    try:
        for index, worksheet in enumerate(workbook.worksheets):
            rows_iter = worksheet.iter_rows(values_only=True)
            header_row = next(rows_iter, None)
            if header_row is None:
                continue

            headers = _sanitize_headers(
                [str(value) if value is not None else "" for value in header_row]
            )
            rows = [
                [str(value) if value is not None else "" for value in row]
                for row in rows_iter
                if any(value is not None and str(value).strip() for value in row)
            ]
            if not rows:
                continue

            savepoint = f"import_excel_sheet_{index}"
            pg_table = _sanitize_table_name(skill_id, file_id, worksheet.title)
            conn.execute(f"SAVEPOINT {savepoint}")
            try:
                result = _import_single_table(
                    conn,
                    skill_id=skill_id,
                    file_id=file_id,
                    pg_table=pg_table,
                    original_name=original_name,
                    headers=headers,
                    rows=rows,
                    sheet_name=worksheet.title,
                    owner_user_id=owner_user_id,
                )
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
                results.append(result)
            except Exception:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                logger.warning(
                    "Failed to import sheet %s from %s",
                    worksheet.title,
                    original_name,
                    exc_info=True,
                )
        return results
    finally:
        workbook.close()


def list_skill_data_tables(conn: Any, skill_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT table_id, skill_id, source_file_id, pg_table_name, original_name,
               sheet_name, column_names, row_count, enabled, owner_user_id,
               created_at, updated_at
        FROM skill_data_tables
        WHERE skill_id = %s AND enabled = TRUE
        ORDER BY created_at ASC, pg_table_name ASC
        """,
        (skill_id,),
    )
    tables: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["column_names"] = json.loads(item.get("column_names") or "[]")
        except (TypeError, ValueError):
            item["column_names"] = []
        tables.append(item)
    return tables


def _extract_table_candidates(sql: str) -> tuple[set[str], set[str]]:
    from_join_ids: set[str] = set()
    cte_aliases: set[str] = set()

    for match in re.finditer(r'(?:FROM|JOIN)\s+(?:"([^"]+)"|([a-zA-Z_]\w*))', sql, re.IGNORECASE):
        candidate = match.group(1) or match.group(2)
        if candidate:
            from_join_ids.add(candidate)

    for match in re.finditer(r"\b(sdt_\w+)\b", sql, re.IGNORECASE):
        from_join_ids.add(match.group(1))

    for match in re.finditer(r"\bWITH\s+(\w+)\s+AS\b", sql, re.IGNORECASE):
        cte_aliases.add(match.group(1))
    for match in re.finditer(r",\s*(\w+)\s+AS\s*\(", sql, re.IGNORECASE):
        cte_aliases.add(match.group(1))

    return from_join_ids, cte_aliases


def query_data_table(
    conn: Any,
    skill_id: str,
    sql: str,
    *,
    max_rows: int = MAX_QUERY_ROWS,
    run_id: str | None = None,
) -> dict[str, Any]:
    sql_stripped = str(sql or "").strip()
    if not sql_stripped:
        raise ValueError("SQL 不能为空")
    if ";" in sql_stripped.rstrip(";"):
        raise ValueError("只允许单条 SQL 查询")

    sql_stripped = sql_stripped.rstrip(";").strip()
    sql_upper = re.sub(r"\s+", " ", sql_stripped.upper())
    if not (sql_upper.startswith("SELECT") or sql_upper.startswith("WITH")):
        raise ValueError("只允许 SELECT 查询")
    for keyword in _FORBIDDEN_SQL_KEYWORDS:
        if re.search(rf"\b{keyword}\b", sql_upper):
            raise ValueError(f"禁止使用 {keyword}")

    allowed_rows = fetch_all(
        conn,
        """
        SELECT table_id, pg_table_name
        FROM skill_data_tables
        WHERE skill_id = %s AND enabled = TRUE
        """,
        (skill_id,),
    )
    allowed = {str(row["pg_table_name"]): str(row["table_id"]) for row in allowed_rows}
    if not allowed:
        raise ValueError("该技能未绑定任何数据表")

    from_join_ids, cte_aliases = _extract_table_candidates(sql_stripped)
    referenced_sdt = {name for name in from_join_ids if name.lower().startswith("sdt_")}
    non_sdt = {name for name in from_join_ids if name not in referenced_sdt and name not in cte_aliases}

    if not referenced_sdt:
        raise ValueError(f"SQL 未引用任何数据表（sdt_ 前缀）。可用: {list(allowed.keys())}")

    unauthorized = referenced_sdt - set(allowed.keys())
    if unauthorized:
        raise ValueError(f"无权访问表: {sorted(unauthorized)}。可用: {list(allowed.keys())}")

    if non_sdt:
        raise ValueError(f"SQL 引用了非数据表标识符: {sorted(non_sdt)}。只能查询绑定数据表。")

    if "LIMIT" not in sql_upper:
        sql_stripped = f"{sql_stripped} LIMIT {max(1, min(max_rows, MAX_QUERY_ROWS))}"

    success = False
    error_message = None
    rows: list[dict[str, Any]] = []
    try:
        result = conn.execute(sql_stripped).fetchall()
        rows = [dict(row) for row in result]
        success = True
    except Exception as exc:  # noqa: BLE001
        error_message = str(exc)

    try:
        table_ids = [allowed[name] for name in sorted(referenced_sdt) if name in allowed]
        conn.execute(
            """
            INSERT INTO data_table_query_log
              (query_id, run_id, skill_id, table_ids, sql_query, row_count,
               success, error_message, executed_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                run_id,
                skill_id,
                json.dumps(table_ids, ensure_ascii=False),
                sql_stripped,
                len(rows),
                success,
                error_message,
                utc_now_iso(),
            ),
        )
    except Exception:
        logger.warning("Failed to write query audit log for skill %s", skill_id, exc_info=True)

    if success:
        return {"success": True, "rows": rows, "row_count": len(rows)}
    return {"success": False, "error": error_message, "rows": [], "row_count": 0}


def delete_skill_data_tables(conn: Any, skill_id: str) -> int:
    tables = fetch_all(
        conn,
        "SELECT table_id, pg_table_name FROM skill_data_tables WHERE skill_id = %s",
        (skill_id,),
    )
    conn.execute("DELETE FROM data_table_query_log WHERE skill_id = %s", (skill_id,))

    for table in tables:
        shared = fetch_one(conn, "SELECT table_id FROM skill_data_tables WHERE pg_table_name=%s AND skill_id<>%s LIMIT 1",
                           (table['pg_table_name'], skill_id))
        if shared:
            raise ValueError('无法删除：其他能力仍在使用这张数据表')
        conn.execute(f"DROP TABLE IF EXISTS {_quote_ident(table['pg_table_name'])}")

    conn.execute("DELETE FROM skill_data_tables WHERE skill_id = %s", (skill_id,))
    return len(tables)
