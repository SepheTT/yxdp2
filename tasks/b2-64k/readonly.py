"""Measurement-only connection. Never use a business connection without RO."""
import os
from contextlib import contextmanager
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')


@contextmanager
def database():
    values = {}
    for root in (SOURCE, ROOT):
        for name in ('.env', 'backend/.env'):
            path = root / name
            if path.exists():
                values.update(dotenv_values(path))
    dsn = os.environ.get('PG_DSN') or values.get('PG_DSN')
    if not dsn:
        raise RuntimeError('measurement_dsn_unavailable')
    with psycopg.connect(dsn, row_factory=dict_row,
            options='-c default_transaction_read_only=on -c statement_timeout=30000') as conn:
        assert conn.execute('SHOW default_transaction_read_only').fetchone()['default_transaction_read_only'] == 'on'
        yield conn


def configure():
    """Read server settings without copying secrets to the measurement output."""
    from dotenv import load_dotenv
    load_dotenv(SOURCE / '.env', override=False)
    load_dotenv(SOURCE / 'backend/.env', override=False)
    os.environ['LLM_MOCK_MODE'] = 'true'
    os.environ['PGOPTIONS'] = '-c default_transaction_read_only=on'

