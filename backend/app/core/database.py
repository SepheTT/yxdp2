from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import chain
from typing import Any, Callable, Iterable, Optional
from threading import Lock, get_ident

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.core.config import get_settings
from app.core.request_transaction import request_connections

logger = logging.getLogger(__name__)

_pool: ConnectionPool | None = None
_pool_lock = Lock()
RUN_SIDE_LOCK_WAIT_MS = 1000


@dataclass
class _ConnectionLease:
    connection: psycopg.Connection | None
    thread_id: int


_connection_leases: ContextVar[tuple[_ConnectionLease, ...]] = ContextVar('connection_leases', default=())


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads_json(value: Any, default: Any) -> Any:
    """Read stored JSON or an already decoded container from a runtime snapshot."""
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def init_pool() -> ConnectionPool:
    """Initialize the process pool once, including concurrent lazy callers."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            return _pool
        from app.core.execution_settings import run_pool_floor
        settings = get_settings()
        max_size = max(settings.pg_pool_max_size, run_pool_floor())
        _pool = ConnectionPool(
            conninfo=settings.pg_dsn,
            min_size=settings.pg_pool_min_size,
            max_size=max_size,
            kwargs={"row_factory": dict_row},
        )
        logger.info(
            "PG connection pool initialized (min=%d, max=%d)",
            settings.pg_pool_min_size,
            max_size,
        )
        return _pool


def get_pool() -> ConnectionPool:
    """Return the global pool, creating it if needed."""
    return init_pool()


def close_pool() -> None:
    """Close the global pool. Call on shutdown."""
    global _pool
    with _pool_lock:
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
        previous = tuple(lease for lease in _connection_leases.get() if lease.connection is not None)
        lease = _ConnectionLease(conn, get_ident())
        current = (*previous, lease)
        _connection_leases.set(current)
        try:
            yield conn
        finally:
            # A sync context manager can be entered and exited in different
            # Contexts. Invalidate the shared lease in every copied Context.
            lease.connection = None
            if _connection_leases.get() is current:
                _connection_leases.set(previous)


def _thread_leases():
    thread_id = get_ident()
    return (lease for lease in _connection_leases.get() if lease.thread_id == thread_id)


def holds_open_transaction() -> bool:
    """Read libpq state for current pool and request leases without issuing SQL."""
    leased = (lease.connection for lease in _thread_leases())
    return any(conn is not None and conn.info.transaction_status != TransactionStatus.IDLE
               for conn in chain(leased, request_connections()))


def run_read_only_wait_check(check: Callable[[], None]) -> None:
    """Close read transactions that this check opens on existing idle leases."""
    idle = [lease for lease in _thread_leases()
            if (conn := lease.connection) is not None and conn.info.transaction_status == TransactionStatus.IDLE]
    try:
        check()
    finally:
        for lease in idle:
            conn = lease.connection
            if conn is not None and conn.info.transaction_status == TransactionStatus.INTRANS:
                conn.commit()


@contextmanager
def bounded_run_connection(factory=None):
    """Own a run's independent connection with a one-second lock ceiling.

    Unlike SET LOCAL, a session setting survives child/progress commits. This
    wrapper owns commit/rollback, restores the pool's setting, and never wraps
    the caller's main connection. Lock errors propagate to the operation's
    existing best-effort or fail-closed handler; they are never retried here.
    """
    with (factory or get_conn)() as conn:
        # Non-PG adapters are used by offline unit fixtures only.
        if not isinstance(conn, psycopg.Connection):
            yield conn
            return
        row = conn.execute('SHOW lock_timeout').fetchone()
        previous = row['lock_timeout'] if isinstance(row, dict) else row[0]
        conn.execute("SELECT set_config('lock_timeout', %s, false)", (f'{RUN_SIDE_LOCK_WAIT_MS}ms',))
        conn.commit()
        try:
            yield conn
            conn.commit()
        except BaseException as exc:
            if isinstance(exc, psycopg.errors.LockNotAvailable):
                logger.warning('RUN_SIDE_CONNECTION_LOCK_TIMEOUT')
            if not conn.closed:
                conn.rollback()
            raise
        finally:
            if not conn.closed:
                try:
                    conn.execute("SELECT set_config('lock_timeout', %s, false)", (previous,))
                    conn.commit()
                except Exception:
                    # A broken connection must not return to the pool with a
                    # changed setting, nor mask the original operation error.
                    conn.close()
                    logger.warning('RUN_SIDE_CONNECTION_RESET_FAILED')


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
