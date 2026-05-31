from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_pool: ConnectionPool | None = None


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


def init_pool() -> ConnectionPool:
    """Create the global connection pool. Call once at startup."""
    global _pool
    settings = get_settings()
    _pool = ConnectionPool(
        conninfo=settings.pg_dsn,
        min_size=settings.pg_pool_min_size,
        max_size=settings.pg_pool_max_size,
        kwargs={"row_factory": dict_row},
    )
    logger.info(
        "PG connection pool initialized (min=%d, max=%d)",
        settings.pg_pool_min_size,
        settings.pg_pool_max_size,
    )
    return _pool


def get_pool() -> ConnectionPool:
    """Return the global pool, creating it if needed."""
    global _pool
    if _pool is None:
        init_pool()
    return _pool  # type: ignore[return-value]


def close_pool() -> None:
    """Close the global pool. Call on shutdown."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
        logger.info("PG connection pool closed")


def init_db() -> None:
    settings = get_settings()
    settings.storage_root.mkdir(parents=True, exist_ok=True)
    settings.external_artifact_root.mkdir(parents=True, exist_ok=True)
    settings.skill_asset_repo_root.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.parsed_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)

    from app.core.database_pg import init_pg_tables
    init_pg_tables()


@contextmanager
def get_conn() -> Iterable[psycopg.Connection]:
    """Get a connection from the pool.

    timeout: max seconds to wait for a free connection from the pool
    (connection *acquisition* timeout, not statement execution timeout).
    """
    pool_acquire_timeout = get_settings().pg_timeout_seconds
    with get_pool().connection(timeout=pool_acquire_timeout) as conn:
        conn.row_factory = dict_row
        yield conn


def fetch_all(conn, query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def fetch_one(conn, query: str, params: tuple[Any, ...] = ()) -> Optional[dict[str, Any]]:
    row = conn.execute(query, params).fetchone()
    return dict(row) if row is not None else None


def execute(conn, query: str, params: tuple[Any, ...] = ()) -> None:
    conn.execute(query, params)


def executemany(conn, query: str, params: list[tuple[Any, ...]]) -> int:
    with conn.cursor() as cur:
        cur.executemany(query, params)
        try:
            return int(cur.rowcount or 0)
        except Exception:
            return 0
