from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import yaml

from app.core.database import dumps_json, execute, utc_now_iso
from app.services.rule_asset_service import ALLOWED_RULE_SCOPES


PPI_RULE_COLLECTION_ID = "ppi_prescription_review_v1"
PPI_RULE_COLLECTION_NAME = "PPI prescription review rules v1"
PPI_RULE_ASSET_DATA_DIR = (
    Path(__file__).resolve().parents[1]
    / "skills_runtime"
    / "prescription_review_engine"
    / "data"
)


def load_ppi_rule_asset_specs(data_dir: Path | None = None) -> list[dict[str, Any]]:
    root = data_dir or PPI_RULE_ASSET_DATA_DIR
    specs: list[dict[str, Any]] = []
    for path in sorted(root.glob("ppi_*.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if payload.get("asset_schema_version") != "ppi_rule_assets_v1":
            raise ValueError(f"unsupported PPI rule asset schema in {path.name}")
        rules = payload.get("rules") or []
        if not isinstance(rules, list):
            raise ValueError(f"rules must be a list in {path.name}")
        for raw in rules:
            if not isinstance(raw, dict):
                raise ValueError(f"invalid rule row in {path.name}")
            spec = dict(raw)
            spec["_source_file"] = path.name
            _validate_rule_spec(spec, path.name)
            specs.append(spec)
    return specs


def bootstrap_ppi_rule_assets(
    conn: Any,
    *,
    kb_doc_id_by_key: Optional[dict[str, str]] = None,
    owner_user_id: str = "system",
    strict_sources: bool = False,
) -> dict[str, Any]:
    """Upsert the PPI V1 rule collection and rule cards.

    ``kb_doc_id_by_key`` is intentionally explicit: PR2 must not guess which
    uploaded hospital guideline file is the source of truth.
    """
    specs = load_ppi_rule_asset_specs()
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO rule_collections(
          collection_id, collection_name, capability_type, scope, description,
          status, owner_user_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (collection_id) DO UPDATE SET
          collection_name = EXCLUDED.collection_name,
          capability_type = EXCLUDED.capability_type,
          scope = EXCLUDED.scope,
          description = EXCLUDED.description,
          status = EXCLUDED.status,
          owner_user_id = EXCLUDED.owner_user_id,
          updated_at = EXCLUDED.updated_at
        """,
        (
            PPI_RULE_COLLECTION_ID,
            PPI_RULE_COLLECTION_NAME,
            "medication_analysis",
            "case",
            "Deterministic PPI prescription-review rule cards for the table-batch Pilot.",
            "published",
            owner_user_id,
            now,
            now,
        ),
    )

    source_mapping = kb_doc_id_by_key if kb_doc_id_by_key is not None else None
    upserted = 0
    linked_sources = 0
    for spec in specs:
        rule_id = str(spec["rule_id"])
        rule_card = _rule_card_json(spec)
        execute(
            conn,
            """
            INSERT INTO rule_assets(
              rule_id, collection_id, rule_code, rule_name, capability_type, scope,
              severity, rule_card_json, status, owner_user_id, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (rule_id) DO UPDATE SET
              collection_id = EXCLUDED.collection_id,
              rule_code = EXCLUDED.rule_code,
              rule_name = EXCLUDED.rule_name,
              capability_type = EXCLUDED.capability_type,
              scope = EXCLUDED.scope,
              severity = EXCLUDED.severity,
              rule_card_json = EXCLUDED.rule_card_json,
              status = EXCLUDED.status,
              owner_user_id = EXCLUDED.owner_user_id,
              updated_at = EXCLUDED.updated_at
            """,
            (
                rule_id,
                PPI_RULE_COLLECTION_ID,
                str(spec["rule_code"]),
                str(spec["rule_name"]),
                str(spec["capability_type"]),
                str(spec["scope"]),
                str(spec["severity"]),
                dumps_json(rule_card),
                "published",
                owner_user_id,
                now,
                now,
            ),
        )
        upserted += 1
        if source_mapping is not None:
            linked_sources += _replace_rule_sources(conn, spec, source_mapping, now=now, strict=strict_sources)

    return {
        "collection_id": PPI_RULE_COLLECTION_ID,
        "rule_count": upserted,
        "linked_source_count": linked_sources,
        "strict_sources": strict_sources,
    }


def _replace_rule_sources(
    conn: Any,
    spec: dict[str, Any],
    kb_doc_id_by_key: dict[str, str],
    *,
    now: str,
    strict: bool,
) -> int:
    rule_id = str(spec["rule_id"])
    keys = _kb_doc_keys(spec)
    source_rows = [
        (key, str(kb_doc_id_by_key.get(key) or "").strip())
        for key in keys
        if str(kb_doc_id_by_key.get(key) or "").strip()
    ]
    if strict and not source_rows:
        raise ValueError(f"PPI rule {rule_id} has no mapped kb_doc_id")

    execute(
        conn,
        """
        DELETE FROM rule_asset_sources
        WHERE rule_id = %s
          AND source_id LIKE %s
          AND source_trace_json LIKE %s
        """,
        (rule_id, f"{rule_id}:%", '%"source_kind"%kb_doc_key%'),
    )
    inserted = 0
    for key, kb_doc_id in source_rows:
        execute(
            conn,
            """
            INSERT INTO rule_asset_sources(
              source_id, rule_id, source_file_id, kb_doc_id, source_sheet_name, source_row_number,
              source_text, source_trace_json, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (source_id) DO UPDATE SET
              kb_doc_id = EXCLUDED.kb_doc_id,
              source_text = EXCLUDED.source_text,
              source_trace_json = EXCLUDED.source_trace_json
            """,
            (
                f"{rule_id}:{key}",
                rule_id,
                None,
                kb_doc_id,
                None,
                None,
                str(spec.get("source_text") or ""),
                dumps_json(
                    {
                        "source_kind": "kb_doc_key",
                        "kb_doc_key": key,
                        "source_file": spec.get("_source_file"),
                        "seed": True,
                    }
                ),
                now,
            ),
        )
        inserted += 1
    return inserted


def _rule_card_json(spec: dict[str, Any]) -> dict[str, Any]:
    omitted = {"rule_id", "rule_code", "rule_name", "capability_type", "scope", "severity", "_source_file"}
    payload = {key: value for key, value in spec.items() if key not in omitted}
    payload.update(
        {
            "rule_asset_schema_version": "ppi_rule_assets_v1",
            "source_file": spec.get("_source_file"),
        }
    )
    return payload


def _validate_rule_spec(spec: dict[str, Any], source_name: str) -> None:
    required = ("rule_id", "rule_code", "rule_name", "capability_type", "scope", "severity", "applies_to")
    missing = [key for key in required if not str(spec.get(key) or "").strip()]
    if missing:
        raise ValueError(f"{source_name} rule missing required fields: {', '.join(missing)}")
    if str(spec["scope"]) not in ALLOWED_RULE_SCOPES:
        raise ValueError(f"{source_name} rule {spec['rule_id']} has invalid scope {spec['scope']!r}")
    applies_to = spec.get("applies_to") or {}
    if not isinstance(applies_to, dict):
        raise ValueError(f"{source_name} rule {spec['rule_id']} applies_to must be an object")
    review_types = applies_to.get("review_types") or []
    if "ppi_medication_review" not in review_types:
        raise ValueError(f"{source_name} rule {spec['rule_id']} must apply to ppi_medication_review")
    if str(spec.get("capability_type") or "") != "medication_analysis":
        raise ValueError(f"{source_name} rule {spec['rule_id']} must use capability_type medication_analysis")


def _kb_doc_keys(spec: dict[str, Any]) -> list[str]:
    evidence_requirements = spec.get("evidence_requirements") or {}
    raw = evidence_requirements.get("kb_doc_keys") if isinstance(evidence_requirements, dict) else []
    if not isinstance(raw, list):
        return []
    return [str(item or "").strip() for item in raw if str(item or "").strip()]
