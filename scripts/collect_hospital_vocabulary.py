#!/usr/bin/env python3
"""Inventory persisted inputs. Default dry-run; explicit DSN, actor and manifest.

Manifest: [{"version_id":"…", "generation_id":"…"}, {"table_run_id":"…"}]
No dotenv, init_db, OCR, fact generation, model, alias approval or publication.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))


def output_path(value):
    path = Path(value).expanduser().resolve()
    if path == ROOT or ROOT in path.parents:
        raise argparse.ArgumentTypeError('报告必须写到仓库外')
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', required=True, help='显式 PostgreSQL DSN；不读取 .env')
    parser.add_argument('--user-id', required=True, help='现有 active 用户；沿用来源 ACL')
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=output_path, required=True)
    parser.add_argument('--record-candidates', action='store_true')
    parser.add_argument('--counts-only', action='store_true', help='报告仅汇总，不导出词项/出处')
    args = parser.parse_args(argv)
    import psycopg
    from psycopg.rows import dict_row
    from fastapi import HTTPException
    from app.services.terminology_collection import collect, record
    temporary = None
    try:
        requests = json.loads(args.manifest.read_text())
        if not isinstance(requests, list) or not requests: raise ValueError('inventory_manifest_invalid')
        for r in requests:
            if not isinstance(r, dict): raise ValueError('inventory_manifest_invalid')
            if 'version_id' in r:
                if not {'version_id', 'generation_id'} <= r.keys() or not r.keys() <= {'version_id', 'generation_id', 'parse_run_id'}:
                    raise ValueError('inventory_manifest_invalid')
            elif set(r) != {'table_run_id'}: raise ValueError('inventory_manifest_invalid')
            if not all(isinstance(v, str) and v for v in r.values()): raise ValueError('inventory_manifest_invalid')
        # Serialize output before any database effect; use a private file, never stdout terms.
        with psycopg.connect(args.dsn, row_factory=dict_row, options='-c default_transaction_read_only=on') as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            inventory = collect(conn, requests, args.user_id)
        report = inventory.report(counts_only=args.counts_only)
        report['mode'] = 'record' if args.record_candidates else 'dry-run'
        report['inserted_occurrences'] = 0
        args.output.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=args.output.name + '.', suffix='.tmp', dir=args.output.parent)
        temporary = Path(name)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(report, out, ensure_ascii=False, indent=2)
        if args.record_candidates:
            with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
                conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                report['inserted_occurrences'] = record(conn, inventory, args.user_id)
            with temporary.open('w', encoding='utf-8') as out:
                json.dump(report, out, ensure_ascii=False, indent=2)
        temporary.replace(args.output)
        print(json.dumps({'mode': report['mode'], 'occurrences': report['occurrence_count'],
                          'recognized': report['recognized_count'], 'inserted': report['inserted_occurrences'],
                          'coverage': report['coverage'], 'gap_counts': report['gap_counts']}, ensure_ascii=False))
        return 0
    except HTTPException as exc:
        print('inventory_access_denied:' + str(exc.status_code), file=sys.stderr)
    except Exception:
        # No DSN, server path, source text or SQL parameter disclosure.
        print('inventory_failed: 输入/存储/来源校验失败；未批准或发布任何词项', file=sys.stderr)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
