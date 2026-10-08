"""Python counterpart of postgres-test-utils.ts; no business DSN fallback."""

import os
from urllib.parse import parse_qsl, unquote, urlsplit

HINT = (
    "Set AGENT_RUNTIME_TEST_PG_DSN=postgresql://<user>:<password>@127.0.0.1:5432/agent_runtime_test "
    "(a dedicated *_test database); PG_DSN is never used."
)


def get_postgres_test_dsn(environment=None):
    environment = os.environ if environment is None else environment
    dsn = environment.get("AGENT_RUNTIME_TEST_PG_DSN")
    if not dsn or not dsn.strip():
        raise RuntimeError(f"agent_runtime_test_pg_dsn_required: {HINT}")
    try:
        parts = urlsplit(dsn)
        database = unquote(parts.path[1:])
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        if (
            parts.scheme not in {"postgresql", "postgres"}
            or not parts.hostname or parts.fragment
            or len(database) <= 5 or not database.endswith("_test") or "/" in database
            or any(ord(character) < 32 or ord(character) == 127 for character in database)
            or "database" in query or "dbname" in query
        ):
            raise ValueError("invalid")
    except (ValueError, TypeError):
        raise RuntimeError(f"agent_runtime_test_pg_dsn_invalid: {HINT}") from None
    return dsn
