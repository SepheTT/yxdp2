#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.external.projection import INTERNAL_RESULT_PROJECTION_DENYLIST
from app.external.worker import run_once
from app.services.external_skill_exposure_admin_service import (
    ExternalExposureAdminError,
    create_admin_exposure,
    rotate_admin_exposure_key,
)
from app.services.external_skill_facade_admin_service import ensure_facade_user
from app.services.external_skill_facade_admin_runtime_service import inspect_external_skill_run
from app.services.library_file_service import list_library_files


DEFAULT_EXTERNAL_SKILL_ID = "insurance_appeal.v1"
DEFAULT_INPUT_TEXT = "请基于上传材料生成医保申诉要点。"


class SmokeFailure(RuntimeError):
    pass


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _find_insurance_appeal_version(conn: Any) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_name, s.capability_type, s.execution_profile,
               sv.skill_version_id, sv.version_label, sv.runtime_mode,
               sv.runtime_status, sv.bundle_status, ei.interface_json
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        JOIN skill_version_external_interfaces ei ON ei.skill_version_id = sv.skill_version_id
        WHERE s.capability_type = 'insurance_appeal'
          AND COALESCE(sv.is_published, 0) = 1
          AND sv.runtime_status = 'ready'
          AND sv.bundle_status = 'ready'
          AND ei.schema_version = 'external-interface/v1'
        ORDER BY sv.created_at DESC
        LIMIT 1
        """,
    )
    if not row:
        raise SmokeFailure("医保申诉 external interface metadata is missing or not ready")
    interface = row.get("interface_json")
    if isinstance(interface, str):
        interface = json.loads(interface)
    if not isinstance(interface, dict) or interface.get("domain_shape") != "general_task":
        raise SmokeFailure("医保申诉 external interface is not a general_task contract")
    if interface.get("file_count", {}).get("max") != 5:
        raise SmokeFailure("医保申诉 external interface must support max 5 files")
    return dict(row)


def _ensure_tenant(conn: Any, *, tenant_id: str, tenant_name: str) -> None:
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO external_tenants(tenant_id, tenant_name, status, metadata_json, created_at, updated_at)
        VALUES (%s, %s, 'active', '{}', %s, %s)
        ON CONFLICT (tenant_id) DO UPDATE
        SET tenant_name = EXCLUDED.tenant_name,
            status = 'active',
            updated_at = EXCLUDED.updated_at
        """,
        (tenant_id, tenant_name, now, now),
    )


def _ensure_system_install(conn: Any, *, skill_id: str, skill_version_id: str) -> None:
    listing = fetch_one(
        conn,
        """
        SELECT listing_id
        FROM skill_market_listings
        WHERE skill_id = %s
        ORDER BY published_at DESC NULLS LAST, created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    if not listing:
        raise SmokeFailure("No skill_market_listings row exists for 医保申诉; publish/list the skill before smoke")
    now = utc_now_iso()
    existing = fetch_one(
        conn,
        """
        SELECT install_id
        FROM skill_installs
        WHERE user_id = 'system'
          AND installed_skill_id = %s
        LIMIT 1
        """,
        (skill_id,),
    )
    if existing:
        execute(
            conn,
            """
            UPDATE skill_installs
            SET installed_version_id = %s,
                status = 'active',
                updated_at = %s
            WHERE install_id = %s
            """,
            (skill_version_id, now, existing["install_id"]),
        )
    else:
        execute(
            conn,
            """
            INSERT INTO skill_installs(
                install_id, user_id, listing_id, installed_skill_id,
                installed_version_id, pin_version, status, installed_at, updated_at
            )
            VALUES (%s, 'system', %s, %s, %s, false, 'active', %s, %s)
            """,
            (str(uuid.uuid4()), listing["listing_id"], skill_id, skill_version_id, now, now),
        )


def _create_or_reuse_exposure(
    conn: Any,
    *,
    tenant_id: str,
    external_skill_id: str,
    skill: dict[str, Any],
    actor_user_id: str,
    require_plain_key: bool = False,
) -> tuple[dict[str, Any], str]:
    existing = _load_active_exposure(conn, tenant_id=tenant_id, external_skill_id=external_skill_id)
    if existing:
        if str(existing.get("skill_id")) != str(skill["skill_id"]) or str(existing.get("skill_version_id")) != str(
            skill["skill_version_id"]
        ):
            raise SmokeFailure(
                "Active exposure exists for insurance_appeal.v1 but points at a different skill/version"
            )
        if not require_plain_key:
            return existing, ""
        rotated = rotate_admin_exposure_key(conn, str(existing["exposure_id"]), actor_user_id=actor_user_id)
        return rotated["exposure"], str(rotated["api_key"]["plain_key"])

    payload = {
        "tenant_id": tenant_id,
        "skill_id": skill["skill_id"],
        "skill_version_id": skill["skill_version_id"],
        "external_skill_id": external_skill_id,
        "display_name": "医保申诉",
        "file_policy": {
            "max_files": 5,
            "allowed_content_types": ["application/pdf"],
            "max_file_size_bytes": 50 * 1024 * 1024,
        },
    }
    try:
        created = create_admin_exposure(conn, payload, actor_user_id=actor_user_id)
        plain_key = str((created.get("api_key") or {}).get("plain_key") or "")
        if plain_key or not require_plain_key:
            return created["exposure"], plain_key
        rotated = rotate_admin_exposure_key(
            conn,
            str(created["exposure"]["exposure_id"]),
            actor_user_id=actor_user_id,
        )
        return rotated["exposure"], str(rotated["api_key"]["plain_key"])
    except ExternalExposureAdminError as exc:
        if exc.code != "EXTERNAL_SKILL_ID_COLLISION":
            raise
    row = _load_active_exposure(conn, tenant_id=tenant_id, external_skill_id=external_skill_id)
    if not row:
        raise SmokeFailure("Exposure collision exists but no active exposure can be reused")
    if not require_plain_key:
        return row, ""
    rotated = rotate_admin_exposure_key(conn, str(row["exposure_id"]), actor_user_id=actor_user_id)
    return rotated["exposure"], str(rotated["api_key"]["plain_key"])


def _load_active_exposure(conn: Any, *, tenant_id: str, external_skill_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT exposure_id, external_skill_id, skill_id, skill_version_id
        FROM external_skill_exposures
        WHERE tenant_id = %s
          AND external_skill_id = %s
          AND status = 'active'
        LIMIT 1
        """,
        (tenant_id, external_skill_id),
    )
    return dict(row) if row else None


def build_multipart_body(
    *,
    request_payload: dict[str, Any],
    file_field: str,
    filename: str,
    data: bytes,
) -> tuple[bytes, str]:
    boundary = f"----external-smoke-{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    def add_text(name: str, value: str) -> None:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")

    def add_file(name: str, file_name: str, payload: bytes) -> None:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{name}"; filename="{file_name}"\r\n'
                "Content-Type: application/pdf\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(payload)
        chunks.append(b"\r\n")

    add_text("request", _json_dumps(request_payload))
    add_file(file_field, filename, data)
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _http_json(url: str, *, api_key: str, timeout_seconds: int) -> dict[str, Any]:
    req = urlrequest.Request(url, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urlrequest.urlopen(req, timeout=timeout_seconds) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        raise SmokeFailure(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from exc
    except URLError as exc:
        raise SmokeFailure(f"HTTP request failed: {exc}") from exc


def _http_multipart_json(
    url: str,
    *,
    api_key: str,
    idempotency_key: str,
    request_payload: dict[str, Any],
    pdf_path: Path,
    timeout_seconds: int,
) -> dict[str, Any]:
    data = pdf_path.read_bytes()
    if not data.startswith(b"%PDF"):
        raise SmokeFailure(f"{pdf_path} does not start with PDF magic bytes")
    body, content_type = build_multipart_body(
        request_payload=request_payload,
        file_field="case_1",
        filename=pdf_path.name,
        data=data,
    )
    req = urlrequest.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Idempotency-Key": idempotency_key,
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
        },
    )
    try:
        with urlrequest.urlopen(req, timeout=timeout_seconds) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        raise SmokeFailure(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from exc
    except URLError as exc:
        raise SmokeFailure(f"HTTP request failed: {exc}") from exc


def contains_internal_result_key(value: Any) -> bool:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in INTERNAL_RESULT_PROJECTION_DENYLIST or str(key).startswith("_"):
                return True
            if contains_internal_result_key(nested):
                return True
    elif isinstance(value, list):
        return any(contains_internal_result_key(item) for item in value)
    return False


def _verify_terminal_invariants(conn: Any, *, external_run_id: str, facade_user_id: str) -> dict[str, Any]:
    run_row = fetch_one(
        conn,
        """
        SELECT status, result_json, error_json, internal_run_ref_json
        FROM external_skill_runs
        WHERE external_run_id = %s
        """,
        (external_run_id,),
    )
    if not run_row:
        raise SmokeFailure("external run row disappeared")
    result = json.loads(run_row["result_json"]) if run_row.get("result_json") else None
    if result is not None and contains_internal_result_key(result):
        raise SmokeFailure("external result leaked an internal id/storage key")
    internal_ref = json.loads(run_row.get("internal_run_ref_json") or "{}")
    general_run_id = internal_ref.get("run_id") if internal_ref.get("kind") == "general_run" else None
    if not general_run_id:
        raise SmokeFailure("external run did not create a general_run internal ref")
    general = fetch_one(
        conn,
        """
        SELECT run_id, external_run_id, runtime_origin, input_files_json, user_id
        FROM general_runs
        WHERE run_id = %s
        """,
        (general_run_id,),
    )
    if not general or general.get("external_run_id") != external_run_id:
        raise SmokeFailure("general_runs reverse link mismatch")
    if general.get("runtime_origin") != "external_facade":
        raise SmokeFailure("general_run runtime_origin is not external_facade")
    input_files = json.loads(general.get("input_files_json") or "[]")
    if not input_files:
        raise SmokeFailure("general_runs.input_files_json is empty")
    library = list_library_files(conn, user_id=facade_user_id, page_size=100)
    visible_ids = {item.get("file_id") for item in library.get("items", [])}
    if any(file_id in visible_ids for file_id in input_files):
        raise SmokeFailure("ordinary library list exposed external_facade imported files")
    inspect = inspect_external_skill_run(conn, external_run_id)
    if not inspect.get("artifacts"):
        raise SmokeFailure("admin inspect did not return artifact diagnostics")
    return {
        "status": run_row.get("status"),
        "general_run_id": general_run_id,
        "input_file_count": len(input_files),
        "library_hidden": True,
        "admin_artifact_count": len(inspect.get("artifacts") or []),
    }


def run_smoke(args: argparse.Namespace) -> dict[str, Any]:
    pdf_path = Path(args.pdf).resolve(strict=True)
    facade_user_id = f"external_facade:{args.tenant_id}"
    with get_conn() as conn:
        skill = _find_insurance_appeal_version(conn)
        if args.setup:
            _ensure_tenant(conn, tenant_id=args.tenant_id, tenant_name=args.tenant_name)
            ensure_facade_user(conn, tenant_id=args.tenant_id, department=args.department, is_active=True)
            _ensure_system_install(conn, skill_id=str(skill["skill_id"]), skill_version_id=str(skill["skill_version_id"]))
            conn.commit()
        exposure, api_key = _create_or_reuse_exposure(
            conn,
            tenant_id=args.tenant_id,
            external_skill_id=args.external_skill_id,
            skill=skill,
            actor_user_id=facade_user_id,
            require_plain_key=args.confirm_real_run,
        )
        conn.commit()

    if not args.confirm_real_run:
        return {
            "ready": True,
            "dry_run": True,
            "message": "setup/exposure checks passed; rerun with --confirm-real-run to create an external run",
            "exposure_id": exposure["exposure_id"],
            "external_skill_id": exposure["external_skill_id"],
        }

    if not api_key:
        raise SmokeFailure("real smoke requires a newly displayed tenant API key; rerun with --setup")

    request_payload = {
        "external_skill_id": args.external_skill_id,
        "input": {"input_text": args.input_text},
        "options": {"mode": "production", "client_reference_id": args.client_reference_id},
    }
    created = _http_multipart_json(
        f"{args.base_url.rstrip('/')}/external/skill-runs",
        api_key=api_key,
        idempotency_key=args.idempotency_key,
        request_payload=request_payload,
        pdf_path=pdf_path,
        timeout_seconds=args.http_timeout_seconds,
    )
    external_run_id = str(created["external_run_id"])
    worker_id = f"external-smoke:{uuid.uuid4()}"
    terminal: dict[str, Any] | None = None
    deadline = time.time() + args.poll_timeout_seconds
    while time.time() < deadline:
        with get_conn() as conn:
            run_once(conn, worker_id=worker_id, iteration=1, reconcile_every=1)
        terminal = _http_json(
            f"{args.base_url.rstrip('/')}/external/skill-runs/{external_run_id}",
            api_key=api_key,
            timeout_seconds=args.http_timeout_seconds,
        )
        if terminal.get("status") in {"succeeded", "failed", "cancelled"}:
            break
        time.sleep(args.poll_interval_seconds)
    if not terminal or terminal.get("status") not in {"succeeded", "failed", "cancelled"}:
        raise SmokeFailure("external run did not reach terminal state before timeout")
    with get_conn() as conn:
        invariants = _verify_terminal_invariants(
            conn,
            external_run_id=external_run_id,
            facade_user_id=facade_user_id,
        )
    return {
        "ready": True,
        "dry_run": False,
        "external_run_id": external_run_id,
        "terminal_status": terminal.get("status"),
        "invariants": invariants,
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the insurance_appeal.v1 external facade smoke.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--tenant-id", default="hospital-a")
    parser.add_argument("--tenant-name", default="Hospital A")
    parser.add_argument("--department", default="external")
    parser.add_argument("--external-skill-id", default=DEFAULT_EXTERNAL_SKILL_ID)
    parser.add_argument("--input-text", default=DEFAULT_INPUT_TEXT)
    parser.add_argument("--client-reference-id", default="insurance-appeal-smoke")
    parser.add_argument("--idempotency-key", default=f"insurance-appeal-smoke-{uuid.uuid4()}")
    parser.add_argument(
        "--pdf",
        default=str(Path(__file__).resolve().parents[1] / "tests/fixtures/external_facade/insurance_appeal_smoke.pdf"),
    )
    parser.add_argument("--setup", action="store_true", help="Create/update dev tenant, facade user, and system install.")
    parser.add_argument("--confirm-real-run", action="store_true", help="Actually create a run and consume model/worker capacity.")
    parser.add_argument("--http-timeout-seconds", type=int, default=300)
    parser.add_argument("--poll-timeout-seconds", type=int, default=600)
    parser.add_argument("--poll-interval-seconds", type=float, default=2.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        result = run_smoke(args)
    except Exception as exc:
        print(_json_dumps({"ok": False, "error": str(exc)}))
        return 1
    print(_json_dumps({"ok": True, **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
