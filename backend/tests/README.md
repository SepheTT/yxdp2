# Backend test isolation

Run from the repository root with the backend environment's Python:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
PYTHONPATH=backend backend/.venv/bin/python -m unittest backend.tests.unit.test_test_env_bootstrap
```

In a non-primary worktree, set `PYTHONPATH=<worktree>/backend` to the absolute
backend path. The package entrypoint imports `from tests.support ...`; a
relative path from another checkout can resolve the wrong `tests` package.

Both entrypoints load `tests.support.test_env` before application modules. It
ignores root/backend `.env`, uses a temporary storage root and a private Redis
process, disables live model routes, blocks non-loopback network destinations
and the running application's Redis/Qdrant ports, and initializes a local-only
PostgreSQL test database. By default that database is `pharmacy_review_test`.
Set `TEST_PG_DSN` to another loopback `*_test` database when necessary; a
production database name or remote host is rejected before any test runs.

Other entrypoints skip that bootstrap: running a test file directly
(`python backend/tests/unit/test_x.py`) or discovering from a subdirectory
(`-m unittest discover -s backend/tests/unit`, or `cd backend/tests/unit`).
Their settings would be the development ones (database `pharmacy_review`, the
running Redis, `~/.yxdp2/storage`), so `get_settings()` raises in any
unittest/pytest run that has not loaded `tests.support.test_env`.

The bootstrap may connect once to the local `postgres` maintenance database to
create the test database. It never copies application data. Set
`TEST_ISOLATION_REPORT_DIR` to retain database-connection and rejected-network
logs. Tests that require seeded business records must create their fixtures or
skip explicitly; they must not query `pharmacy_review`.
