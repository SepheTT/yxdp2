"""Fail-closed process defaults installed before application imports in unittest.

This is intentionally test-only: production startup never imports this module.
"""

from __future__ import annotations

import atexit
import builtins
import ipaddress
import os
import socket
import shutil
import tempfile
import sys
from pathlib import Path


DEFAULT_TEST_PG_DSN = "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test"
LIVE_REDIS_PORT = 6379
LIVE_QDRANT_PORT = 6333


def _loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def assert_loopback_target(address: object) -> None:
    """Reject DNS and non-loopback network destinations before connecting."""
    if not isinstance(address, tuple) or not address or not _loopback_host(str(address[0])):
        raise OSError(f"test network isolation rejected destination: {address!r}")


def validate_test_pg_dsn(dsn: str) -> bool:
    from psycopg.conninfo import conninfo_to_dict

    try:
        parts = conninfo_to_dict(dsn)
    except Exception as exc:
        raise ValueError("invalid test PostgreSQL DSN") from exc
    host = str(parts.get("host") or "")
    dbname = str(parts.get("dbname") or "")
    if not _loopback_host(host) or not dbname.endswith("_test") or dbname == "pharmacy_review":
        raise ValueError(
            f"test PostgreSQL requires a loopback host and a *_test database; refused database "
            f"{dbname or '<unspecified>'!r} on host {host or '<unspecified>'!r}"
        )
    return True


def validate_test_redis_url(url: str) -> bool:
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    if parts.scheme != "redis" or not _loopback_host(parts.hostname or ""):
        raise ValueError("test Redis requires a loopback redis:// URL")
    if parts.port == LIVE_REDIS_PORT:
        raise ValueError("test Redis must not use the running application port")
    if not parts.path.removeprefix("/").isdigit() or int(parts.path[1:]) == 0:
        raise ValueError("test Redis must use an explicit nonzero database")
    return True


def _guard_network() -> None:
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo
    original_gethostbyname = socket.gethostbyname
    original_gethostbyname_ex = socket.gethostbyname_ex
    original_sendto = socket.socket.sendto

    def check(address: object, family: int) -> None:
        if family != socket.AF_UNIX:
            try:
                assert_loopback_target(address)
                if isinstance(address, tuple) and len(address) > 1 and int(address[1]) in {
                    LIVE_REDIS_PORT, LIVE_QDRANT_PORT
                }:
                    raise OSError(f"test network isolation rejected application port: {address!r}")
            except OSError:
                with open(os.environ["YXDP2_TEST_NETWORK_LOG"], "a", encoding="utf-8") as log:
                    log.write(repr(address) + "\n")
                raise

    def connect(sock: socket.socket, address: object):
        check(address, sock.family)
        return original_connect(sock, address)

    def connect_ex(sock: socket.socket, address: object):
        check(address, sock.family)
        return original_connect_ex(sock, address)

    def sendto(sock: socket.socket, data, *args):
        if args:
            check(args[-1], sock.family)
        return original_sendto(sock, data, *args)

    def getaddrinfo(host, port, *args, **kwargs):
        check((host, port), socket.AF_INET)
        return original_getaddrinfo(host, port, *args, **kwargs)

    def gethostbyname(host):
        check((host, 0), socket.AF_INET)
        return original_gethostbyname(host)

    def gethostbyname_ex(host):
        check((host, 0), socket.AF_INET)
        return original_gethostbyname_ex(host)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.socket.sendto = sendto
    socket.getaddrinfo = getaddrinfo
    socket.gethostbyname = gethostbyname
    socket.gethostbyname_ex = gethostbyname_ex


def _guard_postgres() -> None:
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    original = psycopg.Connection.connect
    original_async = psycopg.AsyncConnection.connect

    def checked_conninfo(conninfo, kwargs):
        parts = conninfo_to_dict(conninfo or os.environ["PG_DSN"])
        for name in ("host", "dbname", "port"):
            if kwargs.get(name) is not None:
                parts[name] = kwargs[name]
        from psycopg.conninfo import make_conninfo

        validate_test_pg_dsn(make_conninfo(**parts))
        with open(os.environ["YXDP2_TEST_DB_LOG"], "a", encoding="utf-8") as log:
            log.write(str(parts["dbname"]) + "\n")

    def checked_connect(conninfo="", **kwargs):
        checked_conninfo(conninfo, kwargs)
        return original(conninfo, **kwargs)

    async def checked_async_connect(_cls, conninfo="", **kwargs):
        checked_conninfo(conninfo, kwargs)
        return await original_async(conninfo, **kwargs)

    psycopg.Connection.connect = classmethod(lambda cls, conninfo="", **kwargs: checked_connect(conninfo, **kwargs))
    psycopg.AsyncConnection.connect = classmethod(checked_async_connect)
    psycopg.connect = checked_connect


def _ensure_test_database(dsn: str) -> None:
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    parts = conninfo_to_dict(dsn)
    dbname = parts["dbname"]
    try:
        # Existing test databases need no connection to the maintenance DB.
        with psycopg.connect(dsn, connect_timeout=2):
            return
    except (psycopg.errors.InvalidCatalogName, psycopg.OperationalError):
        # libpq can report a startup FATAL (missing database) as OperationalError
        # without a SQLSTATE. Verify absence instead of guessing from error text.
        parts["dbname"] = "postgres"
        with psycopg.connect(make_conninfo(**parts), autocommit=True, connect_timeout=2) as admin:
            if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)).fetchone() is not None:
                raise  # An existing database's connection failure is not repairable here.
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))


def bootstrap() -> None:
    if getattr(builtins, "_yxdp2_test_bootstrap_done", False):
        return
    dsn = os.environ.get("TEST_PG_DSN") or DEFAULT_TEST_PG_DSN
    validate_test_pg_dsn(dsn)
    # PG-backed suites read TEST_PG_DSN directly; without this default a full
    # discover run errors in their setUpClass and they never actually execute.
    os.environ["TEST_PG_DSN"] = dsn

    # An ignored .env is insufficient when the developer shell exports live
    # asset paths and opt-in feature flags. Tests own their scenarios; restore
    # these settings to code defaults before any app or frontend subprocess.
    external_config = {
        "LABEL_LIBRARY_PACKAGE", "CHECK_RUNNER_LABEL_PACKAGE",
        "DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED", "DEFAULT_AGENT_JSON_REVIEW_ENABLED",
        "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED", "KNOWLEDGE_DOCUMENT_VISUAL_MODE",
    }
    for key in tuple(os.environ):
        if key in external_config or key.startswith("NEXT_PUBLIC_"):
            os.environ.pop(key, None)
    # DOM subprocesses must not use api.ts's live localhost:8000 fallback.
    # Tests mock fetch/API methods; an omitted mock fails against a closed port.
    isolated_api = "http://127.0.0.1:1/api/v1"
    os.environ["NEXT_PUBLIC_API_BASE_URL"] = isolated_api
    os.environ["API_INTERNAL_URL"] = isolated_api

    # The existing isolated-Redis fixture owns a private loopback process and
    # its cleanup.  Never share the application's Redis instance, even on DB 15.
    redis_url = os.environ.get("TEST_REDIS_URL")
    if redis_url:
        validate_test_redis_url(redis_url)
    else:
        from .isolated_redis import IsolatedRedis

        private_redis = IsolatedRedis(prefix="yxdp2-suite-redis-")
        redis_url = f"redis://127.0.0.1:{private_redis.start()}/15"

    root = Path(tempfile.mkdtemp(prefix="yxdp2-backend-test-"))
    # Per-process scratch space; set TEST_ISOLATION_REPORT_DIR to keep reports (tests/README.md).
    atexit.register(shutil.rmtree, root, True)
    report_dir = Path(os.environ.get("TEST_ISOLATION_REPORT_DIR") or root)
    report_dir.mkdir(parents=True, exist_ok=True)
    backend_dir = Path(__file__).resolve().parents[2]
    support_dir = Path(__file__).resolve().parent
    repo_dir = backend_dir.parent
    for local_path in (repo_dir, backend_dir):
        if str(local_path) not in sys.path:
            sys.path.insert(0, str(local_path))
    existing_paths = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    os.environ["PYTHONPATH"] = os.pathsep.join(
        str(path) for path in (support_dir, backend_dir, repo_dir, *existing_paths) if str(path)
    )
    os.environ["YXDP2_TEST_MODE"] = "1"
    builtins._yxdp2_test_mode = True
    os.environ["PG_DSN"] = dsn
    os.environ["REDIS_URL"] = redis_url
    os.environ["QDRANT_URL"] = ""
    os.environ["QDRANT_COLLECTION"] = "yxdp2_test_chunks"
    os.environ["STORAGE_ROOT"] = str(root / "storage")
    os.environ["EXTERNAL_ARTIFACT_ROOT"] = str(root / "external_artifacts")
    os.environ["SKILL_ASSET_REPO_ROOT"] = str(root / "skill_assets")
    os.environ["QC_LLM_TRACE_DIR"] = str(root / "llm_traces")
    os.environ["LLM_EVALUATION_CAPTURE_DIR"] = str(root / "captures")
    os.environ["SANDBOX_STAGED_DIR"] = str(root / "sandbox_staged")
    os.environ["SANDBOX_HOST_STORAGE_ROOT"] = str(root / "storage")
    os.environ["LLM_MOCK_MODE"] = "true"
    os.environ["MODEL_REGISTRY_ENABLED"] = "false"
    os.environ["RERANKER_ENABLED"] = "false"
    # Route tests exercise Skill Studio endpoints without inheriting local .env.
    os.environ["FEATURE_SKILL_STUDIO"] = "true"
    # Existing record tests cover extraction; the paused path has its own tests.
    os.environ["PATIENT_RECORD_FACTS_ENABLED"] = "true"
    # Record QA engine follows the code default; tests that need another engine patch it.
    os.environ.pop("PATIENT_RECORD_QA_ENGINE", None)
    os.environ["STUDIO_TOKEN_SECRET"] = "isolated-test-studio-secret"
    # Legacy queue tests use unscoped job IDs. The Redis server itself is private
    # to this test process; namespace-specific tests set their own runtime ID.
    os.environ["DOCUMENT_DISTILLATION_RUNTIME_ID"] = ""
    os.environ["YXDP2_TEST_NETWORK_LOG"] = str(report_dir / "nonlocal-attempts.log")
    os.environ["YXDP2_TEST_DB_LOG"] = str(report_dir / "database-connections.log")
    Path(os.environ["YXDP2_TEST_NETWORK_LOG"]).touch()
    Path(os.environ["YXDP2_TEST_DB_LOG"]).touch()
    for key in tuple(os.environ):
        if key in {
            "OPENAI_BASE_URL", "OPENAI_API_KEY", "LLM_API_BASE", "LLM_API_KEY",
            "QDRANT_API_KEY", "SETTINGS_ENCRYPTION_KEY", "VLM_OCR_INTERNAL_TOKEN",
        } or (
            key.startswith(("EMBEDDING_", "RERANKER_", "MINERU_", "OCR_", "VLM_", "WEB_SEARCH_"))
            and (key.endswith(("_API_BASE", "_API_KEY", "_URL", "_ENDPOINT")))
        ):
            os.environ.pop(key, None)

    _guard_network()
    _ensure_test_database(dsn)
    _guard_postgres()
    # Application settings refuse to load in a unittest/pytest run without this marker.
    builtins._yxdp2_test_isolated = True
    from app.core.database import init_db

    init_db()
    builtins._yxdp2_test_bootstrap_env = {
        key: os.environ[key]
        for key in ("YXDP2_TEST_MODE", "LLM_MOCK_MODE", "PG_DSN", "REDIS_URL", "STORAGE_ROOT")
    }
    builtins._yxdp2_test_bootstrap_env["external_config_keys_present"] = sorted(
        key for key in os.environ if key in external_config or (
            key.startswith("NEXT_PUBLIC_") and key != "NEXT_PUBLIC_API_BASE_URL")
    )
    builtins._yxdp2_test_bootstrap_env["frontend_api_base"] = isolated_api
    builtins._yxdp2_test_bootstrap_done = True


bootstrap()
