"""One-time local quality projection update. No settings, .env, OCR or models.

PYTHONPATH=backend python -m app.services.patient_record_coverage_backfill \
  --dsn <explicit-dsn> --parse-run-id <id> --original <pdf> [--apply]
Dry-run by default. Original artifacts and content units are immutable.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import fitz

from app.services.patient_record_coverage import coverage_signal, render_coverage_image, apply_coverage_grade, VERSION


def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def backfill(conn, run_id, original, *, apply=False):
    # Same run lock as the publisher; terminal rows only, no stale-worker writes.
    lock = ' FOR UPDATE' if apply else ''
    run = conn.execute("SELECT * FROM document_parse_runs WHERE parse_run_id=%s" + lock, (run_id,)).fetchone()
    if not run or run['parse_strategy'] != 'complete_transcription':
        raise ValueError('COMPLETE_TRANSCRIPTION_RUN_REQUIRED')
    if _hash(original) != run['source_file_sha256']:
        raise ValueError('ORIGINAL_HASH_MISMATCH')
    rows = conn.execute('SELECT * FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no' + lock, (run_id,)).fetchall()
    if any(r['status'] not in ('success','low_confidence','suspected_blank','failed') for r in rows):
        raise ValueError('PARSE_RUN_NOT_TERMINAL')
    results = []
    with fitz.open(original) as pdf:
        for row in rows:
            if not row['artifact_path']:
                results.append({'page_no':row['page_no'],'skipped':'no_transcript'})
                continue
            signals = json.loads(row['quality_signals_json'])
            if any(s.get('code') == 'uncovered_content' and s.get('rule_version') == VERSION for s in signals):
                results.append({'page_no':row['page_no'],'skipped':'already_assessed'})
                continue
            path = Path(row['artifact_path'])
            if _hash(path) != row['artifact_sha256']:
                raise ValueError('PAGE_ARTIFACT_HASH_MISMATCH')
            transcript = json.loads(path.read_text())
            if transcript['page_no'] != row['page_no'] or transcript['file_hash'] != run['source_file_sha256']:
                raise ValueError('PAGE_SOURCE_MISMATCH')
            signal = coverage_signal(render_coverage_image(pdf[row['page_no']-1]), transcript)
            grade, reasons, signals = apply_coverage_grade(row['quality_grade'], json.loads(row['quality_reasons_json']), signals, signal)
            if apply:
                conn.execute('''UPDATE document_parse_pages SET quality_grade=%s, quality_reasons_json=%s,
                    quality_signals_json=%s, updated_at=%s WHERE parse_run_id=%s AND page_no=%s''',
                    (grade,json.dumps(reasons,ensure_ascii=False),json.dumps(signals,ensure_ascii=False),
                     datetime.now(timezone.utc).isoformat(),run_id,row['page_no']))
            results.append({'page_no':row['page_no'],'triggered':signal['triggered'],'quality_grade':grade,
                            'regions':signal['value']['regions']})
    return {'applied':apply,'parse_run_id':run_id,'pages':results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', required=True)
    parser.add_argument('--parse-run-id', required=True)
    parser.add_argument('--original', required=True, type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        if not args.apply:
            conn.read_only = True
        result = backfill(conn,args.parse_run_id,args.original,apply=args.apply)
        if not args.apply:
            conn.rollback()
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
