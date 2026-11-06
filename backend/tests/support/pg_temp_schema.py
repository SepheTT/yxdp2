from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import uuid
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg import sql

from app.core.database import close_pool, init_db


DEFAULT_PG_DSN = os.environ.get("PG_DSN", DEFAULT_TEST_PG_DSN)


def dsn_with_search_path(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = parse_qsl(parts.query, keep_blank_values=True)
    # Duplicate URL keys become a tuple in SQLAlchemy's connect arguments.
    # Keep one libpq options string; PostgreSQL applies the last search_path.
    options = [value for key, value in query if key == "options"]
    query = [(key, value) for key, value in query if key != "options"]
    query.append(("options", " ".join([*options, f"-csearch_path={schema}"])))
    # libpq decodes %20 as a space but treats form-encoded '+' literally.
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(query, quote_via=quote), parts.fragment))


def clear_runtime_caches() -> None:
    from app.core import database, database_pg
    from app.core.config import get_settings

    database.close_pool()
    get_settings.cache_clear()
    database_pg.get_engine.cache_clear()


def set_up_temp_pg_schema(cls: type, *, prefix: str) -> None:
    if cls.__dict__.get("_temp_pg_schema_active", False):
        return
    cls.schema = f"{prefix}_{uuid.uuid4().hex[:12]}"
    cls._orig_pg_dsn = os.environ.get("PG_DSN")
    cls._base_pg_dsn = cls._orig_pg_dsn or DEFAULT_PG_DSN
    with psycopg.connect(cls._base_pg_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
    cls._temp_pg_schema_active = True
    cls.addClassCleanup(tear_down_temp_pg_schema, cls)
    os.environ["PG_DSN"] = dsn_with_search_path(cls._base_pg_dsn, cls.schema)
    clear_runtime_caches()
    init_db()


def tear_down_temp_pg_schema(cls: type) -> None:
    if not cls.__dict__.get("_temp_pg_schema_active", False):
        return
    close_pool()
    clear_runtime_caches()
    if getattr(cls, "_orig_pg_dsn", None) is None:
        os.environ.pop("PG_DSN", None)
    else:
        os.environ["PG_DSN"] = cls._orig_pg_dsn
    clear_runtime_caches()
    with psycopg.connect(cls._base_pg_dsn, autocommit=True) as conn:
        # Full platform schemas contain hundreds of tables. Release locks after
        # each table so concurrent suites do not exhaust PostgreSQL's lock table.
        tables = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname=%s", (cls.schema,)).fetchall()
        for (table,) in tables:
            conn.execute(sql.SQL("DROP TABLE IF EXISTS {}.{} CASCADE").format(
                sql.Identifier(cls.schema), sql.Identifier(table)))
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(cls.schema)))
    cls._temp_pg_schema_active = False
