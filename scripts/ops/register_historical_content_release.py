#!/usr/bin/env python3
"""Inspect or register one historical content archive on the source machine."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys


_TARGET_READER = """
import http.client
import json
import logging
from urllib.parse import quote
from app.core.config import get_settings
from app.core.database import get_conn
from app.services.auth_service import create_jwt

logging.disable(logging.CRITICAL)
env = target["env"]
actor = target["actor"]
if get_settings().content_environment_key != env:
    raise RuntimeError("unexpected target environment")
with get_conn() as conn:
    conn.execute("SET TRANSACTION READ ONLY")
    user = conn.execute(
        "SELECT role,display_name FROM users WHERE user_id=%s AND is_active IS TRUE",
        (actor,),
    ).fetchone()
if not user or user["role"] != "admin":
    raise RuntimeError("target admin required")
token = create_jwt(actor, "admin", user["display_name"] or "")

def read(path):
    client = http.client.HTTPConnection("127.0.0.1", 8000, timeout=20)
    try:
        client.request("GET", path, headers={"Authorization": "Bearer " + token, "X-Forwarded-Proto": "https"})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError("target read refused")
        return json.loads(response.read())
    finally:
        client.close()

root = "/api/v1/skill-assets"
state_path = root + "/content-environments/" + quote(env, safe="") + "/state-receipt"
receipt = read(state_path)
deployment_id = receipt.get("deployment_id")
if not isinstance(deployment_id, str) or not deployment_id:
    raise RuntimeError("missing target deployment")
deployment = read(root + "/content-deployments/" + quote(deployment_id, safe=""))
if read(state_path) != receipt:
    raise RuntimeError("target head moved during observation")
keys = ("deployment_id", "release_id", "target_environment_key", "status", "is_current",
        "manifest_hash", "desired_state_hash", "archive_sha256")
print(json.dumps({"receipt": receipt, "deployment": {key: deployment.get(key) for key in keys}}))
"""


def _read_target(args: argparse.Namespace) -> dict:
    target = {"env": args.target_env, "actor": args.target_admin_id}
    remote = (
        'test "$(hostname)" = ' + shlex.quote(args.target_hostname) + " && "
        + shlex.join(["docker", "exec", "-i", "-w", "/app", args.target_container, "python", "-B", "-"])
    )
    command = [
        "ssh", "-i", str(args.ssh_identity), "-p", str(args.ssh_port),
        "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=12", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=4",
        "--", args.ssh_host, remote,
    ]
    code = f"target = {target!r}\n{_TARGET_READER}"
    response = subprocess.run(command, input=code, capture_output=True, text=True, timeout=90, check=True)
    return json.loads(response.stdout)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--source-env", required=True)
    parser.add_argument("--source-env-file", type=Path, action="append", default=[])
    parser.add_argument("--target-env", required=True)
    parser.add_argument("--operator", required=True, help="Source operator recorded in release audit")
    parser.add_argument("--ssh-host", required=True, help="Existing trusted SSH management destination")
    parser.add_argument("--ssh-port", type=int, required=True)
    parser.add_argument("--ssh-identity", type=Path, required=True)
    parser.add_argument("--target-hostname", required=True, help="Expected hostname of the trusted target")
    parser.add_argument("--target-container", default="medai-os-prod-backend-1")
    parser.add_argument("--target-admin-id", required=True, help="Existing target administrator user ID")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = parser.parse_args()

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from psycopg.rows import dict_row
    from urllib.parse import quote

    from app.core.config import _load_env_file, get_settings
    from app.core.database import utc_now_iso
    from app.services.content_release_history_service import register_historical_content_release
    from app.services.content_release_contract import ContentReleaseError

    try:
        for env_file in args.source_env_file:
            if not env_file.is_file():
                raise ContentReleaseError("historical_source_env_file_missing")
            _load_env_file(env_file)
        settings = get_settings()
        if settings.content_environment_key != args.source_env or args.source_env == args.target_env:
            raise ContentReleaseError("historical_environment_mismatch")
        dsn = conninfo_to_dict(settings.pg_dsn)
        local_hosts = ("127.0.0.1", "::1", "localhost")
        if dsn.get("host") not in local_hosts or dsn.get("hostaddr", dsn["host"]) not in local_hosts:
            raise ContentReleaseError("historical_source_database_not_local")
        observed = _read_target(args)
        queried_at = utc_now_iso()
        address = (
            f"ssh://{args.ssh_host}:{args.ssh_port} {args.target_hostname} "
            f"GET /api/v1/skill-assets/content-environments/{quote(args.target_env, safe='')}/state-receipt"
        )
        with psycopg.connect(settings.pg_dsn, row_factory=dict_row, connect_timeout=8) as conn:
            conn.execute(
                "SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ ONLY"
                if args.dry_run else "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"
            )
            report = register_historical_content_release(
                conn, archive_path=args.archive, evidence_path=args.evidence,
                receipt=observed["receipt"], deployment=observed["deployment"],
                source_environment_key=args.source_env, target_environment_key=args.target_env,
                operator=args.operator, queried_address=address, queried_at=queried_at,
                dry_run=args.dry_run,
            )
            if args.dry_run:
                conn.rollback()
            else:
                conn.commit()
    except ContentReleaseError as exc:
        print(json.dumps({"ok": False, "error": exc.code}), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, psycopg.Error, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__}), file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **report}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
