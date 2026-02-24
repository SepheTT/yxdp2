from __future__ import annotations

from collections.abc import Generator

import psycopg

from app.core.database import get_pool


def get_db() -> Generator[psycopg.Connection, None, None]:
    from psycopg.rows import dict_row

    with get_pool().connection() as conn:
        conn.row_factory = dict_row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
