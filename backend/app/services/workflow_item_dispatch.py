"""One bounded admission loop for item workflows; adapters own durable truth.

A timeout only requests cancellation and releases admission after a grace period.
It never changes a child run's lifecycle. Persistence/control errors stop admission;
business failures are persisted and returned by the adapter as completed items.
"""
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import time


class _ContextExecutor(ThreadPoolExecutor):
    def submit(self, fn, /, *args, **kwargs):
        # A Context cannot be entered concurrently: copy for EVERY submission,
        # including recovery admissions and adapters submitting multiple jobs.
        return super().submit(copy_context().run, fn, *args, **kwargs)


@dataclass
class ItemTask:
    key: object
    data: object
    future: object = None
    started_at: float = field(default_factory=time.monotonic)
    cancel_at: float | None = None
    timeout_seconds: float | None = None


def dispatch_items(items, *, concurrency, start, observe, cancel, check,
                   tick=lambda: None, timeout_seconds=None, grace_seconds=10,
                   poll_seconds=0.05, on_item_error=None):
    """start(item,pool) -> ItemTask/None; observe(task) -> persisted completion.

    start must skip durable successes and reject live overlapping attempts.
    check runs before EVERY admission, including cached/skipped items.
    cancel must be idempotent and preserve unfinished children for recovery.
    on_item_error(item, exception, task=None) durably closes a failed object. It runs outside
    the isolation boundary: failure to persist, and parent check/tick/cancel
    failures still stop admission. No child error-code classification is used.
    """
    items = list(items)
    pending = iter(items)
    active = {}
    exhausted = False
    pool = _ContextExecutor(max_workers=max(1, len(items)))

    def drain(stopping=False):
        for key, task in list(active.items()):
            try:
                completed = observe(task, stopping)
            except Exception as exc:
                if on_item_error is None:
                    raise
                on_item_error(task.data, exc, task=task)
                completed = True
            if completed:
                del active[key]

    try:
        while active or not exhausted:
            check()
            drain()
            tick()
            now = time.monotonic()
            for key, task in list(active.items()):
                allowance = task.timeout_seconds if task.timeout_seconds is not None else timeout_seconds
                if allowance is not None and now - task.started_at >= allowance:
                    if task.cancel_at is None:
                        if cancel(task, True) is False:
                            continue  # Fresh durable budget still permits execution.
                        task.cancel_at = now
                    if now - task.cancel_at >= grace_seconds:
                        del active[key]  # adapter ledger retains unfinished truth
            while len(active) < max(1, concurrency) and not exhausted:
                check()
                item = next(pending, None)
                if item is None:
                    exhausted = True
                    break
                try:
                    task = start(item, pool)
                except Exception as exc:
                    if on_item_error is None:
                        raise
                    on_item_error(item, exc)
                    task = None
                if task is not None:
                    if task.key in active:
                        raise RuntimeError('workflow_item_identity_conflict')
                    active[task.key] = task
            if active:
                time.sleep(poll_seconds)
    except BaseException:
        # Signal ALL children before draining any. Never wait indefinitely for
        # an executor which ignores cancellation; no speculative terminal state.
        cancel_error = None
        for task in active.values():
            try:
                cancel(task, False)
            except Exception as exc:
                cancel_error = exc  # still signal the other children
        if cancel_error is not None:
            raise cancel_error
        until = time.monotonic() + grace_seconds
        while active and time.monotonic() < until:
            drain(True)
            tick()
            if active:
                time.sleep(poll_seconds)
        raise
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def remaining_budget(seconds, started_at):
    """Seconds left from the caller's recorded start.

    The caller owns the clock. A table review restarts it on resume and budgets
    only unfinished objects (bounded by the per-object attempt cap and the
    janitor's resume cap); an encounter batch measures from the run's own
    started_at, which every start resets; other callers keep their original start.
    """
    from datetime import datetime, timezone
    try:
        started = datetime.fromisoformat(started_at)
        elapsed = max(0, (datetime.now(timezone.utc) - started).total_seconds())
    except (ValueError, TypeError):
        elapsed = 0
    return max(0, seconds - elapsed)
