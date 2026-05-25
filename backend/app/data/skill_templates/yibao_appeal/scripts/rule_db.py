#!/usr/bin/env python3
from __future__ import annotations
import sqlite3
from appeal_utils import NATIONAL_REGION, parse_price_limit, to_float


def applicable_rules(conn: sqlite3.Connection, mi_code: str, region: str) -> list[dict]:
    """规则适用性：市级(region) + 全国(000000) 并取（全国规则普适）。"""
    rows = conn.execute(
        """
        SELECT id, medical_item_code, medical_item_name, rule_name, violation_type,
               rule_content, basis, violation_message, region_code, ref_rule_id, status
        FROM medical_item_rule
        WHERE medical_item_code = ? AND status = 1 AND region_code IN (?, ?)
        ORDER BY (region_code = ?) DESC, violation_type ASC, id ASC
        """,
        (mi_code, region, NATIONAL_REGION, region),
    ).fetchall()
    return [dict(r) for r in rows]


def item_meta(conn: sqlite3.Connection, mi_code: str, region: str | None = None) -> dict | None:
    """item_code 非唯一：确定性选取——市级优先，再按 level3_price ASC、item_name 稳定排序取首条。"""
    rows = conn.execute(
        """
        SELECT item_code, item_name, surcharge_type, level3_price, level2_price,
               level1_price, pricing_unit, region_code
        FROM medical_item WHERE item_code = ? AND status = 1
        ORDER BY (region_code = ?) DESC,
                 (level3_price IS NULL), level3_price ASC, item_name ASC
        """,
        (mi_code, region or ""),
    ).fetchall()
    return dict(rows[0]) if rows else None


def surcharge_types(conn: sqlite3.Connection, mi_code: str) -> set[int]:
    """该 item_code 所有有效变体的 surcharge_type 集合（item_code 非唯一）。"""
    rows = conn.execute(
        "SELECT DISTINCT surcharge_type FROM medical_item WHERE item_code = ? AND status = 1",
        (mi_code,),
    ).fetchall()
    return {int(r[0]) for r in rows if r[0] is not None}


def price_limit_for(rule: dict, conn: sqlite3.Connection, mi_code: str, region: str | None = None) -> float | None:
    """优先 rule_content 限价，回落确定性 item_meta.level3_price。"""
    limit = parse_price_limit(rule.get("rule_content"))
    if limit is not None:
        return limit
    meta = item_meta(conn, mi_code, region)
    return to_float(meta.get("level3_price")) if meta else None
