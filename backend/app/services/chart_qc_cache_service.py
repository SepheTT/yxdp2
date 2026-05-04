from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.database import dumps_json, execute, fetch_one
from app.services.review_access_policy import check_review_read_access
from app.services.review_evidence_preview_service import record_review_document_access

_CONSISTENCY_GATE_MAX_AGE_DAYS = 7
_CONSISTENCY_GATE_MIN_RUNS_PER_CASE = 5
_OCR_PROXY_CUTOVER_WARNING_DAYS = 14


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(value: str | bytes) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def cache_key_hash(namespace: str, material: dict[str, Any]) -> str:
    payload = {"namespace": str(namespace or "").strip(), "material": material}
    return sha256_hex(canonical_json(payload))


def fixture_set_hash(fixtures: list[dict[str, str]]) -> str:
    items = []
    for fixture in fixtures:
        fixture_id = str(fixture.get("fixture_id") or "").strip()
        content_hash = str(fixture.get("fixture_content_hash") or "").strip()
        if not fixture_id or not content_hash:
            raise ValueError("fixture_set_hash_requires_fixture_id_and_content_hash")
        items.append({"fixture_id": fixture_id, "fixture_content_hash": content_hash})
    return sha256_hex(canonical_json(sorted(items, key=lambda item: item["fixture_id"])))


def build_l5_finding_cache_material(
    *,
    case_version: str,
    method_version: str,
    file_sha256: str,
    method_compile_hash: str,
    catalog_hash: str | None = None,
) -> dict[str, str | None]:
    return {
        "case_version": str(case_version or "").strip(),
        "method_version": str(method_version or "").strip(),
        "file_sha256": str(file_sha256 or "").strip(),
        "method_compile_hash": str(method_compile_hash or "").strip(),
        "catalog_hash": str(catalog_hash or "").strip() or None,
    }


def upsert_finding_cache(
    conn,
    *,
    cache_namespace: str,
    cache_key_material: dict[str, Any],
    skill_version_id: str | None,
    case_version: str | None,
    method_version: str | None,
    file_sha256: str | None,
    method_compile_hash: str,
    facts_contract_id: str | None,
    catalog_id: str | None,
    catalog_version: str | None,
    catalog_hash: str | None,
    finding_payload: dict[str, Any] | list[Any],
    report_payload: dict[str, Any] | None = None,
) -> str:
    key_hash = cache_key_hash(cache_namespace, cache_key_material)
    now = datetime.now(timezone.utc)
    execute(
        conn,
        """
        INSERT INTO chart_qc_finding_cache(
          cache_key_hash, cache_namespace, cache_key_material_json, skill_version_id,
          case_version, method_version, file_sha256, method_compile_hash,
          facts_contract_id, catalog_id, catalog_version, catalog_hash, finding_payload_json,
          report_payload_json, created_at, updated_at, last_accessed_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (cache_key_hash) DO UPDATE SET
          finding_payload_json = EXCLUDED.finding_payload_json,
          report_payload_json = EXCLUDED.report_payload_json,
          facts_contract_id = EXCLUDED.facts_contract_id,
          updated_at = EXCLUDED.updated_at
        """,
        (
            key_hash,
            cache_namespace,
            canonical_json(cache_key_material),
            skill_version_id,
            case_version,
            method_version,
            file_sha256,
            method_compile_hash,
            facts_contract_id,
            catalog_id,
            catalog_version,
            catalog_hash,
            dumps_json(finding_payload),
            dumps_json(report_payload) if report_payload is not None else None,
            now,
            now,
            now,
        ),
    )
    return key_hash


def load_finding_cache(
    conn,
    *,
    cache_namespace: str,
    cache_key_material: dict[str, Any],
    run_id: str,
    user_id: str,
    role: str,
    department: str | None = None,
    is_department_head: bool = False,
    im_subject: str | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any] | None:
    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
        im_subject=im_subject,
    )
    if acl_error:
        raise PermissionError(f"review_access_denied:{acl_error}")

    key_hash = cache_key_hash(cache_namespace, cache_key_material)
    row = fetch_one(
        conn,
        """
        SELECT cache_key_hash, finding_payload_json, report_payload_json, cache_key_material_json
          FROM chart_qc_finding_cache
         WHERE cache_key_hash = %s
        """,
        (key_hash,),
    )
    if not row:
        return None
    execute(
        conn,
        "UPDATE chart_qc_finding_cache SET last_accessed_at = %s WHERE cache_key_hash = %s",
        (datetime.now(timezone.utc), key_hash),
    )
    record_review_document_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        source_kind="chart_qc_finding_cache",
        source_id=row["cache_key_hash"],
        access_type="finding_cache_hit",
        client_ip=client_ip,
        user_agent=user_agent,
    )
    return {
        "cache_key_hash": row["cache_key_hash"],
        "cache_key_material": json.loads(row.get("cache_key_material_json") or "{}"),
        "finding_payload": json.loads(row.get("finding_payload_json") or "null"),
        "report_payload": json.loads(row["report_payload_json"]) if row.get("report_payload_json") else None,
    }


def _normalize_consistency_case_results(
    fixtures: list[dict[str, str]],
    case_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    fixture_ids = [str(fixture.get("fixture_id") or "").strip() for fixture in fixtures]
    expected = {fixture_id for fixture_id in fixture_ids if fixture_id}
    if len(expected) != len(fixture_ids):
        raise ValueError("consistency_gate_requires_unique_fixture_ids")
    if len(expected) < 3:
        raise ValueError("consistency_gate_requires_at_least_three_cases")
    if not isinstance(case_results, list):
        raise ValueError("consistency_gate_case_results_must_be_list")

    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for result in case_results:
        if not isinstance(result, dict):
            raise ValueError("consistency_gate_case_result_must_be_mapping")
        fixture_id = str(result.get("fixture_id") or "").strip()
        if fixture_id not in expected:
            raise ValueError("consistency_gate_case_result_unknown_fixture")
        if fixture_id in seen:
            raise ValueError("consistency_gate_case_result_duplicate_fixture")
        try:
            n_runs = int(result.get("n_runs") or 0)
        except (TypeError, ValueError):
            n_runs = 0
        if n_runs < _CONSISTENCY_GATE_MIN_RUNS_PER_CASE:
            raise ValueError("consistency_gate_requires_five_runs_per_case")
        if result.get("diff_zero") is not True:
            raise ValueError("consistency_gate_requires_diff_zero_per_case")
        run_ids = result.get("run_ids") or []
        if not isinstance(run_ids, list) or len(run_ids) < n_runs:
            raise ValueError("consistency_gate_requires_run_ids_per_case")
        seen.add(fixture_id)
        normalized.append(
            {
                **result,
                "fixture_id": fixture_id,
                "n_runs": n_runs,
                "diff_zero": True,
                "run_ids": [str(run_id) for run_id in run_ids],
            }
        )

    missing = expected - seen
    if missing:
        raise ValueError("consistency_gate_case_results_missing_fixture")
    return sorted(normalized, key=lambda item: item["fixture_id"])


def _case_results_pass(case_results: Any) -> bool:
    if isinstance(case_results, str):
        try:
            case_results = json.loads(case_results)
        except (TypeError, ValueError, json.JSONDecodeError):
            return False
    if not isinstance(case_results, list) or len(case_results) < 3:
        return False
    seen: set[str] = set()
    for result in case_results:
        if not isinstance(result, dict):
            return False
        fixture_id = str(result.get("fixture_id") or "").strip()
        if not fixture_id or fixture_id in seen:
            return False
        seen.add(fixture_id)
        try:
            n_runs = int(result.get("n_runs") or 0)
        except (TypeError, ValueError):
            return False
        if n_runs < _CONSISTENCY_GATE_MIN_RUNS_PER_CASE:
            return False
        if result.get("diff_zero") is not True:
            return False
        run_ids = result.get("run_ids") or []
        if not isinstance(run_ids, list) or len(run_ids) < n_runs:
            return False
    return True


def record_consistency_gate_run(
    conn,
    *,
    skill_version_id: str,
    catalog_hash: str | None,
    facts_contract_hash: str | None,
    fixtures: list[dict[str, str]],
    n_runs: int,
    case_results: list[dict[str, Any]],
    diff_zero: bool,
    ran_by: str | None,
    fixture_quality: str | None = None,
    cutover_deadline_at: datetime | None = None,
    run_started_at: datetime | None = None,
    run_completed_at: datetime | None = None,
) -> str:
    if n_runs < _CONSISTENCY_GATE_MIN_RUNS_PER_CASE:
        raise ValueError("consistency_gate_requires_five_runs_per_case")
    if len(fixtures) < 3:
        raise ValueError("consistency_gate_requires_at_least_three_cases")
    normalized_case_results = _normalize_consistency_case_results(fixtures, case_results)
    gate_run_id = f"cqcg_{uuid.uuid4().hex}"
    now = datetime.now(timezone.utc)
    started = run_started_at or now
    completed = run_completed_at or now
    execute(
        conn,
        """
        INSERT INTO chart_qc_consistency_gate_runs(
          gate_run_id, skill_version_id, catalog_hash, facts_contract_hash, fixture_set_hash,
          n_runs, case_count, case_results_json, diff_zero, run_started_at, run_completed_at,
          ran_by, fixture_quality, cutover_deadline_at, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            gate_run_id,
            skill_version_id,
            catalog_hash,
            facts_contract_hash,
            fixture_set_hash(fixtures),
            n_runs,
            len(fixtures),
            dumps_json(normalized_case_results),
            bool(diff_zero) and _case_results_pass(normalized_case_results),
            started,
            completed,
            ran_by,
            fixture_quality,
            cutover_deadline_at,
            now,
        ),
    )
    return gate_run_id


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def load_valid_consistency_gate(
    conn,
    *,
    skill_version_id: str,
    catalog_hash: str | None,
    fixture_set_hash_value: str,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    current = now or datetime.now(timezone.utc)
    min_completed = current - timedelta(days=_CONSISTENCY_GATE_MAX_AGE_DAYS)
    row = fetch_one(
        conn,
        """
        SELECT *
          FROM chart_qc_consistency_gate_runs
         WHERE skill_version_id = %s
           AND COALESCE(catalog_hash, '') = COALESCE(%s, '')
           AND fixture_set_hash = %s
           AND diff_zero = TRUE
           AND n_runs >= 5
           AND case_count >= 3
           AND run_completed_at >= %s
         ORDER BY run_completed_at DESC
         LIMIT 1
        """,
        (skill_version_id, catalog_hash, fixture_set_hash_value, min_completed),
    )
    if not row:
        return None
    if not _case_results_pass(row.get("case_results_json")):
        return None
    deadline = _as_datetime(row.get("cutover_deadline_at"))
    if (
        str(row.get("fixture_quality") or "") == "synthetic_ocr_degraded_proxy"
        and deadline is not None
        and deadline < current
    ):
        return None
    return row


def list_ocr_proxy_cutover_warnings(
    conn,
    *,
    now: datetime | None = None,
    skill_version_id: str | None = None,
) -> list[dict[str, Any]]:
    current = now or datetime.now(timezone.utc)
    warning_deadline = current + timedelta(days=_OCR_PROXY_CUTOVER_WARNING_DAYS)
    where = [
        "fixture_quality = 'synthetic_ocr_degraded_proxy'",
        "cutover_deadline_at IS NOT NULL",
        "cutover_deadline_at >= %s",
        "cutover_deadline_at <= %s",
    ]
    params: list[Any] = [current, warning_deadline]
    if skill_version_id:
        where.append("skill_version_id = %s")
        params.append(skill_version_id)
    rows = conn.execute(
        f"""
        SELECT gate_run_id, skill_version_id, fixture_set_hash, cutover_deadline_at
          FROM chart_qc_consistency_gate_runs
         WHERE {" AND ".join(where)}
         ORDER BY cutover_deadline_at ASC
        """,
        tuple(params),
    ).fetchall()
    return [dict(row) for row in rows]


__all__ = [
    "build_l5_finding_cache_material",
    "cache_key_hash",
    "canonical_json",
    "fixture_set_hash",
    "load_finding_cache",
    "load_valid_consistency_gate",
    "list_ocr_proxy_cutover_warnings",
    "record_consistency_gate_run",
    "sha256_hex",
    "upsert_finding_cache",
]
