"""Planned material reads and report gates share the host's freeze transaction."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar

from psycopg.errors import LockNotAvailable

HOST_CONNECTION = ContextVar('patient_record_material_host_connection', default=None)
LOCK_WAIT_MS = 1000


@contextmanager
def material_connection_scope(conn):
    """Select the host connection without owning its transaction lifecycle."""
    token = HOST_CONNECTION.set(conn)
    try:
        yield
    finally:
        HOST_CONNECTION.reset(token)


@contextmanager
def bounded_lock_wait(conn):
    if conn is None:
        yield
        return
    try:
        from app.services.material_blocks.run_budget import ACTIVE
        budget = ACTIVE.get()
        wait_ms = LOCK_WAIT_MS
        if budget is not None:
            # Final omission/report checks must still run after budget expiry,
            # but must not obtain a new one-second grace period for a lock.
            remaining = budget.limits['max_run_seconds'] - (budget.clock()-budget.started)
            wait_ms = max(1, min(wait_ms, int(remaining*1000)))
        # A savepoint isolates a timed-out statement without committing the
        # caller's writes or releasing its frozen-version lock. Successful
        # receipts stay in the caller's transaction. Do not keep this
        # savepoint across progress callbacks, which may commit that caller.
        # SHOW starts the caller's implicit transaction even immediately
        # after a progress commit. Otherwise transaction() on an IDLE
        # connection would commit a new top-level transaction on exit.
        previous = conn.execute('SHOW lock_timeout').fetchone()['lock_timeout']
        with conn.transaction():
            conn.execute("SELECT set_config('lock_timeout', %s, true)", (f'{wait_ms}ms',))
            yield
            conn.execute("SELECT set_config('lock_timeout', %s, true)", (previous,))
    except LockNotAvailable as exc:
        # Fail this encounter check, never turn a failed freeze into evidence
        # or a successful omission report. No patient text in the error.
        raise RuntimeError('PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT: '
                           '病历检查等待数据库锁超时（上限1秒，且受剩余运行预算约束）；'
                           '本项失败，请待并发事务结束后重试') from exc


def validate_report(conn, *args, **kwargs):
    from app.services import patient_record_result_contract as gate
    with bounded_lock_wait(conn) if HOST_CONNECTION.get() is conn else nullcontext():
        return gate.validate_report(conn, *args, **kwargs)
