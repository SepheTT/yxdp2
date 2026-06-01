#!/usr/bin/env python3
from __future__ import annotations
import re
import sqlite3
import unicodedata


_GRADE_STYLE = {
    "1": ("一", "1", "I"),
    "2": ("二", "2", "II"),
    "3": ("三", "3", "III"),
    "4": ("四", "4", "IV"),
}
_GRADE_MARKER_TO_KEY = {
    "一": "1", "1": "1", "Ⅰ": "1", "I": "1", "ⅰ": "1", "i": "1",
    "二": "2", "2": "2", "Ⅱ": "2", "II": "2", "ⅱ": "2", "ii": "2",
    "三": "3", "3": "3", "Ⅲ": "3", "III": "3", "ⅲ": "3", "iii": "3",
    "四": "4", "4": "4", "Ⅳ": "4", "IV": "4", "ⅳ": "4", "iv": "4",
}
_GRADE_MARKER_RE = re.compile(
    "(" + "|".join(sorted((re.escape(k) for k in _GRADE_MARKER_TO_KEY), key=len, reverse=True)) + ")"
    r"(?=(?:级|类|型|度|期))"
)


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (table_name,),
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    if not _table_exists(conn, table_name):
        return set()
    return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}


def _q(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _first_col(cols: set[str], names: tuple[str, ...]) -> str | None:
    for name in names:
        if name in cols:
            return name
    return None


def item_name_variants(value: str | None, *, limit: int = 12) -> list[str]:
    """Return conservative name variants for matching exported medical item text.

    The goal is not to enumerate every possible character. We normalize common
    Unicode presentation forms, then expand only grade markers that are common in
    medical item names, e.g. Ⅰ级/I级/1级/一级.
    """
    raw = str(value or "").strip()
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()

    def add(text: str | None) -> None:
        item = str(text or "").strip()
        if not item or item in seen or len(out) >= limit:
            return
        seen.add(item)
        out.append(item)

    add(raw)
    add(unicodedata.normalize("NFKC", raw))
    for seed in list(out):
        compact = re.sub(r"\s+", "", seed)
        add(compact)

    seeds = list(out)
    for seed in seeds:
        def repl(style_index: int):
            def _inner(match: re.Match[str]) -> str:
                key = _GRADE_MARKER_TO_KEY.get(match.group(1), _GRADE_MARKER_TO_KEY.get(match.group(1).upper()))
                if not key:
                    return match.group(1)
                return _GRADE_STYLE[key][style_index]
            return _inner

        for style_index in range(3):
            add(_GRADE_MARKER_RE.sub(repl(style_index), seed))
    return out


def item_name_like_sql(column: str, item_name: str | None) -> tuple[str, list[str]]:
    variants = item_name_variants(item_name)
    if not variants:
        return "1=0", []
    return "(" + " OR ".join(f"{column} LIKE ?" for _ in variants) + ")", [f"%{item}%" for item in variants]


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


def iter_order_items(conn: sqlite3.Connection) -> list[dict]:
    """按 mi_code 去重的医嘱药品/项目，用于未落费用但已开具的药品争议点。"""
    cols = _columns(conn, "order_item")
    if not cols:
        return []
    code_col = _first_col(cols, ("mi_code", "item_code", "drug_code", "medical_item_code", "code"))
    name_col = _first_col(cols, ("item_name", "mi_name", "drug_name", "order_name", "name"))
    if not code_col or not name_col:
        return []
    status_col = _first_col(cols, ("status", "order_status", "order_state"))
    cancel_filter = ""
    if status_col:
        cancel_filter = (
            f" AND COALESCE({_q(status_col)}, '') NOT LIKE '%取消%'"
            f" AND COALESCE({_q(status_col)}, '') NOT LIKE '%作废%'"
            f" AND COALESCE({_q(status_col)}, '') NOT LIKE '%停%'"
        )
    rows = conn.execute(
        f"""
        SELECT {_q(code_col)} AS mi_code, MIN({_q(name_col)}) AS item_name, COUNT(*) AS line_count
        FROM order_item
        WHERE {_q(code_col)} IS NOT NULL AND {_q(code_col)} != ''
          AND {_q(name_col)} IS NOT NULL AND {_q(name_col)} != ''
          {cancel_filter}
        GROUP BY {_q(code_col)}
        """
    ).fetchall()
    return [dict(r) | {"source_table": "order_item"} for r in rows]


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
        where, params = item_name_like_sql("item_name", name)
        if day:
            rows = conn.execute(
                f"""
                SELECT fee_item_id, mi_code, item_name, unit_price, quantity, amount, occurrence_time
                FROM fee_item
                WHERE {where} AND substr(occurrence_time,1,10)=? AND COALESCE(refund_flag,0)=0
                ORDER BY occurrence_time, fee_item_id
                """,
                (*params, day),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""
                SELECT fee_item_id, mi_code, item_name, unit_price, quantity, amount, occurrence_time
                FROM fee_item
                WHERE {where} AND COALESCE(refund_flag,0)=0
                ORDER BY occurrence_time, fee_item_id
                """,
                tuple(params),
            ).fetchall()
        for r in rows:
            fid = r["fee_item_id"]
            if fid in seen:
                continue
            seen.add(fid)
            out.append(dict(r))
    return out


def _amount(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _fee_line_select_columns(cols: set[str]) -> str:
    parts = []
    for name in ("fee_item_id", "mi_code", "item_name", "unit_price", "quantity", "amount", "occurrence_time", "refund_flag"):
        parts.append(f"{_q(name)} AS {name}" if name in cols else f"NULL AS {name}")
    return ", ".join(parts)


def fee_amount_summary(
    conn: sqlite3.Connection,
    item_name_or_code: str,
    *,
    by: str = "name",
    day: str | None = None,
) -> dict:
    """Return signed fee summary without filtering refunds/reversals."""
    target = str(item_name_or_code or "").strip()
    cols = _columns(conn, "fee_item")
    if not target or not cols:
        return {
            "target": target,
            "match_by": by,
            "line_count": 0,
            "positive_count": 0,
            "negative_count": 0,
            "positive_amount": 0.0,
            "negative_amount": 0.0,
            "net_amount": 0.0,
            "reversal_status": "unknown" if not cols else "not_found",
            "dates": [],
            "positive_dates": [],
            "negative_dates": [],
            "fee_item_ids": [],
            "positive_fee_item_ids": [],
            "negative_fee_item_ids": [],
            "sample_lines": [],
        }

    select_cols = _fee_line_select_columns(cols)
    params: list[object]
    if by == "mi_code":
        where = "mi_code = ?"
        params = [target]
    else:
        where, params = item_name_like_sql("item_name", target)
    if day:
        where += " AND substr(occurrence_time,1,10) = ?"
        params.append(day)
    rows = [
        dict(row)
        for row in conn.execute(
            f"""
            SELECT {select_cols}
            FROM fee_item
            WHERE {where}
            ORDER BY occurrence_time, fee_item_id
            """,
            tuple(params),
        ).fetchall()
    ]

    positive = [row for row in rows if _amount(row.get("amount")) > 0]
    negative = [row for row in rows if _amount(row.get("amount")) < 0]
    positive_amount = sum(_amount(row.get("amount")) for row in positive)
    negative_amount = sum(_amount(row.get("amount")) for row in negative)
    net_amount = positive_amount + negative_amount
    dates = sorted({str(row.get("occurrence_time") or "")[:10] for row in rows if row.get("occurrence_time")})
    positive_dates = sorted({str(row.get("occurrence_time") or "")[:10] for row in positive if row.get("occurrence_time")})
    negative_dates = sorted({str(row.get("occurrence_time") or "")[:10] for row in negative if row.get("occurrence_time")})
    if rows and positive_amount > 0 and abs(net_amount) <= 1e-6:
        reversal_status = "fully_reversed"
    elif rows and negative:
        reversal_status = "partially_reversed"
    elif rows:
        reversal_status = "not_reversed"
    else:
        reversal_status = "not_found"

    def ids(items: list[dict]) -> list[str]:
        return [str(row.get("fee_item_id") or "") for row in items if row.get("fee_item_id")]

    return {
        "target": target,
        "match_by": by,
        "line_count": len(rows),
        "positive_count": len(positive),
        "negative_count": len(negative),
        "positive_amount": round(positive_amount, 6),
        "negative_amount": round(negative_amount, 6),
        "net_amount": round(net_amount, 6),
        "reversal_status": reversal_status,
        "dates": dates,
        "positive_dates": positive_dates,
        "negative_dates": negative_dates,
        "fee_item_ids": ids(rows),
        "positive_fee_item_ids": ids(positive),
        "negative_fee_item_ids": ids(negative),
        "sample_lines": [
            {
                "fee_item_id": row.get("fee_item_id"),
                "mi_code": row.get("mi_code"),
                "item_name": row.get("item_name"),
                "amount": row.get("amount"),
                "occurrence_time": row.get("occurrence_time"),
            }
            for row in rows[:8]
        ],
    }


def overlap_summary_for_items(conn: sqlite3.Connection, item_names: list[str], *, day: str | None = None) -> dict:
    """Summarize same-day positive overlaps and per-item signed amounts."""
    clean_names = [str(name or "").strip() for name in item_names if str(name or "").strip()]
    item_summaries = [fee_amount_summary(conn, name, by="name", day=day) for name in clean_names]
    if item_summaries:
        positive_sets = [set(item.get("positive_dates") or []) for item in item_summaries]
        overlap_dates = sorted(set.intersection(*positive_sets)) if all(positive_sets) else []
    else:
        overlap_dates = []
    return {
        "items": item_summaries,
        "overlap_dates": overlap_dates,
        "has_positive_overlap": bool(overlap_dates),
        "all_net_zero": bool(item_summaries) and all(abs(_amount(item.get("net_amount"))) <= 1e-6 for item in item_summaries),
    }


def order_lines_for_item_name(conn: sqlite3.Connection, item_name: str, limit: int = 20) -> list[dict]:
    """按药品/项目名召回医嘱行。不同 ENC 导出字段名会有差异，这里做保守字段探测。"""
    name = str(item_name or "").strip()
    cols = _columns(conn, "order_item")
    if not name or not cols:
        return []
    id_col = _first_col(cols, ("order_item_id", "order_id", "id"))
    code_col = _first_col(cols, ("mi_code", "item_code", "drug_code", "medical_item_code", "code"))
    name_cols = [
        col
        for col in ("item_name", "mi_name", "drug_name", "order_name", "name")
        if col in cols
    ]
    time_col = _first_col(cols, ("order_time", "ordered_at", "start_time", "created_at"))
    status_col = _first_col(cols, ("status", "order_status", "order_state"))
    if not name_cols:
        return []

    select_parts = []
    select_parts.append(f"{_q(id_col)} AS order_item_id" if id_col else "rowid AS order_item_id")
    select_parts.append(f"{_q(code_col)} AS mi_code" if code_col else "NULL AS mi_code")
    select_parts.append(f"{_q(name_cols[0])} AS item_name")
    select_parts.append(f"{_q(time_col)} AS order_time" if time_col else "NULL AS order_time")
    select_parts.append(f"{_q(status_col)} AS status" if status_col else "NULL AS status")
    variants = item_name_variants(name)
    where = " OR ".join(f"{_q(col)} LIKE ?" for col in name_cols for _ in variants)
    params = [f"%{variant}%" for _col in name_cols for variant in variants]
    rows = conn.execute(
        f"""
        SELECT {", ".join(select_parts)}
        FROM order_item
        WHERE ({where})
        ORDER BY order_item_id
        LIMIT ?
        """,
        (*params, int(limit)),
    ).fetchall()
    out: list[dict] = []
    for row in rows:
        item = dict(row)
        status = str(item.get("status") or "")
        if any(token in status for token in ("取消", "作废", "停")):
            continue
        out.append(item)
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
        where, params = item_name_like_sql("chunk_text", name)
        for r in conn.execute(
            "SELECT evidence_id, chunk_type, chunk_title, chunk_text, source_table "
            f"FROM evidence_chunk WHERE {where} LIMIT ?",
            (*params, limit),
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
