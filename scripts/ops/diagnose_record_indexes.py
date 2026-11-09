#!/usr/bin/env python3
"""Reproduce selected index builds, rolling back PostgreSQL (Qdrant may be written).

Only technical IDs, counts, closed codes and source locations are emitted.
Run with the target host's normal application environment; no remote access.
"""
import argparse
import json
import logging
import multiprocessing
import os
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))


def diagnose(version_id, sender):
    logging.disable(logging.CRITICAL)
    # Dependencies can log raw provider errors. Never forward those messages.
    with open(os.devnull, 'w') as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    from app.core.database import get_conn, fetch_one
    from app.services import patient_record_sourceqa_index as index
    from app.services.patient_record_sourceqa_jobs import failure
    result = dict(version_id=version_id)
    started = time.monotonic()
    try:
        with get_conn() as conn:
            try:
                version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s', (version_id,))
                try:
                    context, _ = index.index_context(conn, version)
                    row = index.index_row(conn, version_id)
                    result['projection_changed'] = row['projection_id'] != index.projection(context)
                except Exception:
                    conn.rollback()
                    result['projection_changed'] = None
                user = index.load_user(conn, version['uploaded_by'])
                receipt = index.build_index(conn, version_id, user)
                result.update(outcome='build_succeeded_rolled_back', chunks=receipt['chunks'])
            finally:
                conn.rollback()
    except Exception as exc:
        code, retryable = failure(exc)
        # Capture literal application codes even before the classifier is fixed.
        import re
        known = set()
        for base in ('backend/app/services', 'backend/app/retrieval'):
            for path in (ROOT / base).glob('*.py'):
                known.update(re.findall(r"['\"]((?:PATIENT_RECORD_|SNAPSHOT_|STRUCTURE_|PAGE_ARTIFACT_)[A-Z_]+)['\"]", path.read_text()))
        if type(exc) is ValueError and str(exc) in known:
            code = str(exc)
        locations = []
        tb = exc.__traceback__
        while tb:
            path = Path(tb.tb_frame.f_code.co_filename).resolve()
            if path.is_relative_to(ROOT / 'backend'):
                locations.append(f'{path.relative_to(ROOT)}:{tb.tb_lineno}')
            tb = tb.tb_next
        result.update(outcome='exception', exception_type=type(exc).__name__,
                      error_code=code, retryable=retryable, locations=locations)
    result['seconds'] = round(time.monotonic() - started, 3)
    sender.send(result)
    sender.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='append', required=True)
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    try:
        for version_id in args.version:
            uuid.UUID(version_id)
    except ValueError:
        parser.error('--version must be a technical UUID')
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    from app.core.config import get_settings
    from urllib.parse import urlsplit
    settings = get_settings()
    # This diagnostic is deliberately restricted to local test services.
    if any(urlsplit(url).hostname not in {'localhost', '127.0.0.1', '::1'}
           for url in (settings.pg_dsn, settings.qdrant_url)):
        parser.error('local PostgreSQL and Qdrant required')
    for version_id in dict.fromkeys(args.version):
        receiver, sender = multiprocessing.get_context('spawn').Pipe(duplex=False)
        child = multiprocessing.get_context('spawn').Process(target=diagnose, args=(version_id, sender))
        child.start()
        sender.close()
        if receiver.poll(args.timeout):
            try:
                result = receiver.recv()
            except EOFError:
                result = dict(version_id=version_id, outcome='child_failed')
        else:
            result = dict(version_id=version_id, outcome='timeout', error_code='PATIENT_RECORD_INDEX_WORKER_INTERRUPTED')
        if child.is_alive():
            child.terminate()
        child.join(5)
        if child.is_alive():
            child.kill()
            child.join(5)
        receiver.close()
        print(json.dumps(result), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
