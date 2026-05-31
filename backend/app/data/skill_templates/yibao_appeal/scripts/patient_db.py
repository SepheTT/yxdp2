#!/usr/bin/env python3
from __future__ import annotations
import sqlite3


def get_encounter(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT * FROM encounter LIMIT 1").fetchone()
    return dict(row) if row else {}


def get_demographics(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT gender, age FROM patient LIMIT 1").fetchone()
    if not row:
        return {"gender": None, "age": None}
    age = row["age"]
    return {"gender": row["gender"], "age": int(age) if age is not None else None}


def _patient_row(conn: sqlite3.Connection) -> dict:
    try:
        row = conn.execute("SELECT * FROM patient LIMIT 1").fetchone()
    except sqlite3.DatabaseError:
        return {}
    return dict(row) if row else {}


def iter_billed_items(conn: sqlite3.Connection) -> list[dict]:
    """按 mi_code 去重的计费项（剔除退费）。不在此处做价格比较，价格按 fee-line 单独取。"""
    rows = conn.execute(
        """
        SELECT mi_code, MIN(item_name) AS item_name, COUNT(*) AS line_count
        FROM fee_item
        WHERE mi_code IS NOT NULL AND mi_code != '' AND COALESCE(refund_flag, 0) = 0
        GROUP BY mi_code
        """
    ).fetchall()
    return [dict(r) for r in rows]


def daily_count(conn: sqlite3.Connection, mi_code: str) -> dict[str, int]:
    """当日收费行数（COUNT(*)，去退费，单表不 JOIN）。"""
    rows = conn.execute(
        """
        SELECT substr(occurrence_time, 1, 10) AS d, COUNT(*) AS cnt
        FROM fee_item
        WHERE mi_code = ? AND COALESCE(refund_flag, 0) = 0
        GROUP BY substr(occurrence_time, 1, 10)
        """,
        (mi_code,),
    ).fetchall()
    return {r["d"]: r["cnt"] for r in rows if r["d"]}


def over_limit_lines(conn: sqlite3.Connection, mi_code: str, limit: float) -> list[dict]:
    """fee-line 粒度：返回单价超过 limit 的收费行（去退费）。"""
    rows = conn.execute(
        """
        SELECT fee_item_id, item_name, unit_price, occurrence_time
        FROM fee_item
        WHERE mi_code = ? AND COALESCE(refund_flag, 0) = 0 AND unit_price > ? + 1e-6
        ORDER BY unit_price DESC
        """,
        (mi_code, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def count_lines(conn: sqlite3.Connection, mi_code: str, day: str | None = None) -> int:
    """该 mi_code 计费行数（去退费）；day 给定则按当日，否则整次就诊总计。"""
    if day:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM fee_item WHERE mi_code = ? "
            "AND substr(occurrence_time,1,10) = ? AND COALESCE(refund_flag,0)=0",
            (mi_code, day),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM fee_item WHERE mi_code = ? AND COALESCE(refund_flag,0)=0",
            (mi_code,),
        ).fetchone()
    return int(row["c"]) if row else 0


def fee_item_ids(conn: sqlite3.Connection, mi_code: str, day: str | None = None) -> list[str]:
    """该 mi_code 的实际收费行 ID（fee_item.fee_item_id，去退费）；day 给定则限当日。"""
    if day:
        rows = conn.execute(
            "SELECT fee_item_id FROM fee_item WHERE mi_code=? AND substr(occurrence_time,1,10)=? "
            "AND COALESCE(refund_flag,0)=0 ORDER BY fee_item_id", (mi_code, day)).fetchall()
    else:
        rows = conn.execute(
            "SELECT fee_item_id FROM fee_item WHERE mi_code=? AND COALESCE(refund_flag,0)=0 "
            "ORDER BY fee_item_id", (mi_code,)).fetchall()
    return [r["fee_item_id"] for r in rows]


def fee_lines_for_item_names(conn: sqlite3.Connection, item_names: list[str], day: str | None = None) -> list[dict]:
    """按项目名称召回收费行（去退费），用于组合型通知点的收费事实对账。"""
    out: list[dict] = []
    seen: set[str] = set()
    for name in item_names:
        if not name:
            continue
        if day:
            rows = conn.execute(
                """
                SELECT fee_item_id, mi_code, item_name, unit_price, quantity, amount, occurrence_time
                FROM fee_item
                WHERE item_name LIKE ? AND substr(occurrence_time,1,10)=? AND COALESCE(refund_flag,0)=0
                ORDER BY occurrence_time, fee_item_id
                """,
                (f"%{name}%", day),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT fee_item_id, mi_code, item_name, unit_price, quantity, amount, occurrence_time
                FROM fee_item
                WHERE item_name LIKE ? AND COALESCE(refund_flag,0)=0
                ORDER BY occurrence_time, fee_item_id
                """,
                (f"%{name}%",),
            ).fetchall()
        for r in rows:
            fid = r["fee_item_id"]
            if fid in seen:
                continue
            seen.add(fid)
            out.append(dict(r))
    return out


def evidence_for_item(conn: sqlite3.Connection, mi_code: str, keywords: list[str], limit: int = 20) -> list[dict]:
    name_row = conn.execute("SELECT item_name FROM fee_item WHERE mi_code = ? LIMIT 1", (mi_code,)).fetchone()
    terms = list(dict.fromkeys([t for t in keywords if t] + ([name_row["item_name"]] if name_row else [])))
    results, seen = [], set()
    for term in terms:
        for r in conn.execute(
            "SELECT evidence_id, chunk_type, chunk_title, chunk_text, source_table "
            "FROM evidence_chunk WHERE chunk_text LIKE ? LIMIT ?", (f"%{term}%", limit),
        ).fetchall():
            if r["evidence_id"] in seen:
                continue
            seen.add(r["evidence_id"])
            results.append(dict(r))
            if len(results) >= limit:
                return results
    return results


def evidence_for_item_names(conn: sqlite3.Connection, item_names: list[str], limit: int = 20) -> list[dict]:
    """按项目名称从 evidence_chunk 召回证据，供组合收费对账点使用。"""
    results, seen = [], set()
    for name in item_names:
        if not name:
            continue
        for r in conn.execute(
            "SELECT evidence_id, chunk_type, chunk_title, chunk_text, source_table "
            "FROM evidence_chunk WHERE chunk_text LIKE ? LIMIT ?",
            (f"%{name}%", limit),
        ).fetchall():
            if r["evidence_id"] in seen:
                continue
            seen.add(r["evidence_id"])
            results.append(dict(r))
            if len(results) >= limit:
                return results
    return results


def evidence_record(row: dict, *, source: str | None = None) -> dict:
    return {
        "evidence_id": row.get("evidence_id"),
        "evidence_type": row.get("chunk_type") or row.get("evidence_type"),
        "excerpt": row.get("chunk_text") or row.get("excerpt") or "",
        "location": row.get("chunk_title") or row.get("location"),
        "source_table": row.get("source_table"),
        "source": source or row.get("source"),
        "metadata": {
            "chunk_title": row.get("chunk_title"),
            "source_table": row.get("source_table"),
        },
    }


def evidence_records_for_item(conn: sqlite3.Connection, mi_code: str, keywords: list[str], limit: int = 20) -> list[dict]:
    return [evidence_record(row, source="reconciliation") for row in evidence_for_item(conn, mi_code, keywords, limit)]


def evidence_records_for_item_names(conn: sqlite3.Connection, item_names: list[str], limit: int = 20) -> list[dict]:
    return [evidence_record(row, source="reconciliation") for row in evidence_for_item_names(conn, item_names, limit)]


def demographic_evidence_records(conn: sqlite3.Connection, limit: int = 3) -> list[dict]:
    """Return deterministic age/gender evidence, preferring bound evidence_chunk text.

    Some ENC exports contain age only in the patient table, not as a document
    chunk. In that case emit one structured evidence record that validators can
    check against patient demographics without pretending it came from text.
    """
    patient = _patient_row(conn)
    age = patient.get("age")
    gender = patient.get("gender")
    birth_date = patient.get("birth_date")
    terms = []
    if age is not None:
        terms.extend([f"{age}岁", f"年龄：{age}", f"年龄 {age}", str(age)])
    if birth_date:
        terms.append(str(birth_date).split(" ")[0])
    terms.extend(["年龄", "出生日期"])
    results: list[dict] = []
    seen: set[str] = set()
    for term in terms:
        if not term:
            continue
        for row in conn.execute(
            "SELECT evidence_id, chunk_type, chunk_title, chunk_text, source_table "
            "FROM evidence_chunk WHERE chunk_text LIKE ? LIMIT ?",
            (f"%{term}%", limit),
        ).fetchall():
            eid = row["evidence_id"]
            if eid in seen:
                continue
            seen.add(eid)
            results.append(evidence_record(dict(row), source="reconciliation"))
            if len(results) >= limit:
                return results
    parts = []
    if gender:
        parts.append(f"患者性别：{gender}")
    if age is not None:
        parts.append(f"患者年龄：{int(age)}岁")
    if birth_date:
        parts.append(f"出生日期：{str(birth_date).split(' ')[0]}")
    if not parts:
        return []
    return [{
        "evidence_id": "STRUCT-PATIENT-DEMOGRAPHICS",
        "evidence_type": "structured_patient_demographics",
        "excerpt": "；".join(parts),
        "location": "patient",
        "source_table": "patient",
        "source": "structured_patient_demographics",
        "metadata": {
            "age": int(age) if age is not None else None,
            "gender": gender,
            "birth_date": str(birth_date).split(" ")[0] if birth_date else None,
        },
    }]
