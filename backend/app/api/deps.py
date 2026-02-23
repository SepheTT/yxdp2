from __future__ import annotations

from collections.abc import Generator

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings


def get_db() -> Generator[psycopg.Connection, None, None]:
    settings = get_settings()
    conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
