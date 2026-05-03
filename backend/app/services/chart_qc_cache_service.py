from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.database import dumps_json, execute, fetch_one

_CONSISTENCY_GATE_MAX_AGE_DAYS = 7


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
          catalog_id, catalog_version, catalog_hash, finding_payload_json, report_payload_json,
          created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (cache_key_hash) DO UPDATE SET
          finding_payload_json = EXCLUDED.finding_payload_json,
          report_payload_json = EXCLUDED.report_payload_json,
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
            catalog_id,
            catalog_version,
            catalog_hash,
            dumps_json(finding_payload),
            dumps_json(report_payload) if report_payload is not None else None,
            now,
            now,
        ),
    )
    return key_hash


def load_finding_cache(conn, *, cache_namespace: str, cache_key_material: dict[str, Any]) -> dict[str, Any] | None:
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
    return {
        "cache_key_hash": row["cache_key_hash"],
        "cache_key_material": json.loads(row.get("cache_key_material_json") or "{}"),
        "finding_payload": json.loads(row.get("finding_payload_json") or "null"),
        "report_payload": json.loads(row["report_payload_json"]) if row.get("report_payload_json") else None,
    }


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
    if n_runs < 3:
        raise ValueError("consistency_gate_requires_at_least_three_runs")
    if len(fixtures) < 3:
        raise ValueError("consistency_gate_requires_at_least_three_cases")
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
            dumps_json(case_results),
            bool(diff_zero),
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
           AND n_runs >= 3
           AND case_count >= 3
           AND run_completed_at >= %s
         ORDER BY run_completed_at DESC
         LIMIT 1
        """,
        (skill_version_id, catalog_hash, fixture_set_hash_value, min_completed),
    )
    if not row:
        return None
    deadline = _as_datetime(row.get("cutover_deadline_at"))
    if (
        str(row.get("fixture_quality") or "") == "synthetic_ocr_degraded_proxy"
        and deadline is not None
        and deadline < current
    ):
        return None
    return row


__all__ = [
    "build_l5_finding_cache_material",
    "cache_key_hash",
    "canonical_json",
    "fixture_set_hash",
    "load_finding_cache",
    "load_valid_consistency_gate",
    "record_consistency_gate_run",
    "sha256_hex",
    "upsert_finding_cache",
]
