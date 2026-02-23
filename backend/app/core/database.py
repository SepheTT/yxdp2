from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads_json(value: Optional[str], default: Any) -> Any:
    if value is None:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def init_db() -> None:
    settings = get_settings()
    settings.storage_root.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.parsed_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)

    from app.core.database_pg import init_pg_tables
    init_pg_tables()


@contextmanager
def get_conn() -> Iterable[psycopg.Connection]:
    settings = get_settings()
    conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)
    try:
        yield conn
    finally:
        conn.close()


def fetch_all(conn, query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def fetch_one(conn, query: str, params: tuple[Any, ...] = ()) -> Optional[dict[str, Any]]:
    row = conn.execute(query, params).fetchone()
    return dict(row) if row is not None else None


def execute(conn, query: str, params: tuple[Any, ...] = ()) -> None:
    conn.execute(query, params)


def executemany(conn, query: str, params: list[tuple[Any, ...]]) -> None:
    conn.executemany(query, params)
