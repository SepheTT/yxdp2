"""Planned material reads and report gates share the host's freeze transaction."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import time

from psycopg.errors import LockNotAvailable
from app.core.database import RUN_SIDE_LOCK_WAIT_MS

HOST_CONNECTION = ContextVar('patient_record_material_host_connection', default=None)
CANCELLED = ContextVar('patient_record_material_cancelled', default=lambda: False)
LOCK_WAIT_MS = RUN_SIDE_LOCK_WAIT_MS


@contextmanager
def material_connection_scope(conn, cancelled=None, *, budget=None):
    """Select the host connection without owning its transaction lifecycle."""
    token = HOST_CONNECTION.set(conn)
    cancel_token = CANCELLED.set(cancelled) if cancelled is not None else None
    try:
        with budget.activate() if budget is not None else nullcontext():
            yield
    finally:
        HOST_CONNECTION.reset(token)
        if cancel_token is not None:
            CANCELLED.reset(cancel_token)


def _lock_budget():
    # Generic bound readers have a ToolLoopBudget, not a material model-call
    # envelope. Use that exact clock/deadline; never create a fresh allowance.
    from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
    from app.services.material_blocks.run_budget import ACTIVE
    loop = ACTIVE_TOOL_LOOP_BUDGET.get()
    if loop is not None:
        return loop, loop.remaining
    material = ACTIVE.get()
    return material, lambda: (material.limits['max_run_seconds'] -
        (material.clock()-material.started)) if material is not None else 0


@contextmanager
def bounded_lock_wait(conn):
    if conn is None:
        yield
        return
    try:
        budget, remaining_seconds = _lock_budget()
        wait_ms = LOCK_WAIT_MS
        if budget is not None:
            # Final omission/report checks must still run after budget expiry,
            # but must not obtain a new one-second grace period for a lock.
            remaining = remaining_seconds()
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
    except LockNotAvailable:
        raise  # The operation wrapper retries after the savepoint rolls back.


def retry_locked(conn, operation):
    """Retry only DB operations, never model calls or the caller's transaction.

    Each failed attempt rolls back all receipt writes in its savepoint. The
    original run clock is shared by batches; backoff is cancel-aware. Without
    an active run budget there is no authority to keep retrying indefinitely.
    """
    budget, remaining = _lock_budget()
    attempt = 0
    last_error = None
    def stop_reason():
        if CANCELLED.get()():
            return 'cancelled'
        if remaining() <= 0:
            return 'time_cap' if budget else 'no_run_budget'
        return None
    while True:
        if attempt:
            reason = stop_reason()
            if reason:
                raise RuntimeError('PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT: '
                    '病历正在被系统整理/占用，请稍后重试；'
                    f'本项未完成（{reason}；锁等待尝试{attempt}次）') from last_error
        try:
            with bounded_lock_wait(conn):
                return operation()
        except LockNotAvailable as exc:
            last_error = exc
            attempt += 1
        # Bounded exponential backoff, polling cancellation also during sleep.
        until = time.monotonic() + min(.1 * 2**min(attempt-1, 4), 1., max(0, remaining()))
        while time.monotonic() < until and not stop_reason():
            time.sleep(min(.05, max(0, until-time.monotonic())))


def validate_report(conn, *args, **kwargs):
    from app.services import patient_record_result_contract as gate
    if conn is not None and HOST_CONNECTION.get() is conn:
        return retry_locked(conn, lambda: gate.validate_report(conn, *args, **kwargs))
    return gate.validate_report(conn, *args, **kwargs)
