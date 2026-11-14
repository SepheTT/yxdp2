"""Small killable boundary and bounded, fair metadata scans for record jobs."""
from __future__ import annotations
import asyncio
import hashlib
import multiprocessing
import os
import time
from contextlib import contextmanager
from app.core.database import fetch_all, fetch_one

SCAN_LIMIT = 10
JOB_LIMIT = 100


def preparation_lock(conn, version_id, *, kind):
    """Nonblocking job ownership without locking a version used by QA readers.

    Transaction ownership is released on commit/rollback, including child death.
    The namespace is separate from metadata row locks and other job families.
    """
    if conn is None:  # Offline adapters only.
        return True
    key = int.from_bytes(hashlib.sha256(f'record-job:{kind}:{version_id}'.encode()).digest()[:8],
                         'big', signed=True)
    return bool(conn.execute('SELECT pg_try_advisory_xact_lock(%s) AS acquired', (key,)).fetchone()['acquired'])


def scan(conn, sql, params=(), *, key, after='', limit=SCAN_LIMIT):
    # Keyset rotation includes stuck/locked candidates without letting the first
    # page starve later IDs. Each caller keeps its cursor in the arq worker context.
    query = f"SELECT * FROM ({sql}) candidates WHERE {key}>%s ORDER BY {key} LIMIT %s"
    rows = fetch_all(conn, query, (*params, after, limit))
    if not rows and after:
        rows = fetch_all(conn, query, (*params, '', limit))
    return rows


@contextmanager
def dispatch_connection(factory):
    with factory() as conn:
        # Dispatch never waits indefinitely for a DB query or metadata lock.
        conn.execute("SET LOCAL statement_timeout='2s'")
        conn.execute("SET LOCAL lock_timeout='100ms'")
        yield conn


def locked_version(conn, version_id):
    version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s', (version_id,))
    if not version or version['status'] != 'active' or not version['parse_run_id']:
        return None
    # Follow existing parse-run -> version lock order, without queuing behind a peer.
    run = fetch_one(conn, 'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE SKIP LOCKED',
                    (version['parse_run_id'],))
    if not run:
        return None
    return fetch_one(conn, "SELECT * FROM encounter_versions WHERE version_id=%s AND status='active' FOR UPDATE SKIP LOCKED",
                     (version_id,))


async def run_child(target, args, *, seconds, deadline_monotonic=None):
    # Opt-in absolute budget includes spawn and up to ten seconds of reaping.
    # Existing record jobs retain their original post-spawn time envelope.
    hard_deadline = deadline_monotonic
    if hard_deadline is not None and time.monotonic() >= hard_deadline - 10:
        raise TimeoutError('PATIENT_RECORD_CHILD_TIMEOUT')
    process = multiprocessing.get_context('spawn').Process(target=target, args=args)
    # Set libpq's child-only connection check before spawn, including connections
    # opened by interpreter startup hooks. Restore the parent's environment before
    # yielding to the event loop; no heavy task ever runs in an executor thread.
    previous_options = os.environ.get('PGOPTIONS')
    try:
        os.environ['PGOPTIONS'] = (previous_options or '') + ' -c client_connection_check_interval=1s'
        process.start()
    finally:
        if previous_options is None: os.environ.pop('PGOPTIONS', None)
        else: os.environ['PGOPTIONS'] = previous_options
    deadline = (min(hard_deadline - 10, time.monotonic() + seconds)
                if hard_deadline is not None else time.monotonic() + seconds)
    try:
        while process.is_alive():
            if time.monotonic() >= deadline:
                raise TimeoutError('PATIENT_RECORD_CHILD_TIMEOUT')
            await asyncio.sleep(.1)
        if process.exitcode:
            error = RuntimeError('PATIENT_RECORD_CHILD_FAILED')
            error.exitcode = process.exitcode
            raise error
    finally:
        # Never delegate cleanup to an executor thread. Cancellation must finish
        # reaping the child (and therefore its sockets) before this job exits.
        if process.is_alive():
            process.terminate()
        process.join(timeout=5 if hard_deadline is None else min(5, max(0, hard_deadline-time.monotonic())))
        if process.is_alive():
            process.kill()
            process.join(timeout=5 if hard_deadline is None else min(5, max(0, hard_deadline-time.monotonic())))
        if process.is_alive():
            raise RuntimeError('PATIENT_RECORD_CHILD_NOT_REAPED')
        process.close()


async def initialise_dispatch(ctx):
    # arq creates a shallow copy of worker ctx for each cron invocation.
    # A shared nested dictionary retains cursors across those copies.
    ctx['record_dispatch_cursors'] = {}


async def enqueue_scan(ctx, pending, *, cursor, key, function, queue, prefix, **kwargs):
    cursors = ctx.setdefault('record_dispatch_cursors', {})
    after = cursors.get(cursor, '')
    rows = pending(after=after, **kwargs)
    for row in rows:
        await ctx['redis'].enqueue_job(function, row[key], _queue_name=queue, _job_id=prefix+row[key])
    if rows:
        cursors[cursor] = rows[-1][key]
