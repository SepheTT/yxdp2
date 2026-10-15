"""Shared policy for repository seeds and administrator lifecycle operations.

Classification is based on runtime identity dependencies, never display names.
The current persisted seeds are optional. Default Agent uses synthetic metadata
(agent_default_policy.py), not one of these database rows.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any

from app.core.database import execute, fetch_all, fetch_one


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SeedPolicy:
    # Required seeds must cite an actual runtime lookup by identity here.
    runtime_references: tuple[str, ...] = ()

    @property
    def required(self) -> bool:
        return bool(self.runtime_references)


@lru_cache(maxsize=1)
def seed_policies() -> dict[str, SeedPolicy]:
    # Derive membership from the very definitions startup installs. A new seed
    # automatically receives lifecycle protection, without a second name list.
    from app.services import bootstrap

    codes = {item[0] for item in bootstrap.DEFAULT_SKILLS}
    codes.update(item["skill_code"] for item in bootstrap.SAMPLE_SKILLS)
    for filename in bootstrap.PLATFORM_DEMO_SKILL_FILES:
        try:
            definition = json.loads((bootstrap._DEMO_SKILLS_DIR / filename).read_text(encoding="utf-8"))
            codes.add(definition["skill_code"])
        except Exception as exc:
            logger.warning("bootstrap: skipping demo seed policy %s (%s)", filename, type(exc).__name__)
    codes.add(bootstrap.PPI_SINGLE_AGENTIC_SKILL_CODE)
    return {code: SeedPolicy() for code in codes}


def seed_policy(skill_code: str | None) -> SeedPolicy | None:
    return seed_policies().get(skill_code or "")


def lock_seed_skill(conn: Any, skill_code: str) -> tuple[dict | None, bool]:
    """Hold the lifecycle row lock until the caller's bootstrap transaction ends.

    Unknown definitions passed directly to a seed installer are optional too.
    NULL archived_by is deliberately treated as an administrator decision (#890).
    """
    row = fetch_one(conn, "SELECT * FROM skills WHERE skill_code = %s FOR UPDATE", (skill_code,))
    policy = seed_policy(skill_code) or SeedPolicy()
    skip = bool(row and not policy.required and row.get("status") == "archived"
                and row.get("archived_by") != "system")
    return row, skip


# Candidate content columns; each comparison selects only columns explicitly
# declared by its seed definition. Defaults mirror skill_versions' defaults.
# Publication artifacts, lifecycle/provenance and deployment locators are excluded.
CONTENT_FIELDS = (
    "clinical_intent", "logic_notes", "contraindication_notes",
    "input_schema_json", "output_schema_json", "skill_config_json",
    "section_schema_json", "facts_contract_json", "report_template_json",
    "reasoning_schema_json", "rule_templates_json", "risk_mapping_rules_json",
    "compiled_dsl_json", "pack_format",
    "runtime_mode", "execution_protocol", "agent_policy_json",
    "runtime_adapter", "runtime_bundle_json", "authoring_bundle_json",
    "launch_contract_json", "entry_shell_policy", "output_object_types_json",
    "evidence_convergence_json", "tool_runtime_tools_json", "package_id",
    "method_source_doc_id", "source_doc_ids_json", "method_version", "method_compile_hash",
    "facts_contract_id", "catalog_id", "catalog_version", "catalog_hash", "report_template_id",
    "authoring_meta_json", "asset_source_mode",
)
CONTENT_DEFAULTS = {
    "pack_format": "native_json", "runtime_mode": "default",
    "execution_protocol": "code_block_v1", "entry_shell_policy": "auto",
}


def seed_content_fingerprint(values: dict, *, fields: tuple[str, ...] = CONTENT_FIELDS) -> str:
    content = {}
    for key in fields:
        value = values.get(key, CONTENT_DEFAULTS.get(key))
        if key.endswith("_json") and isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                pass  # A malformed persisted value differs from valid seed JSON.
        if key == "authoring_meta_json" and isinstance(value, dict):
            value = {k: v for k, v in value.items() if k != SEED_MARKER_KEY} or None
        content[key] = _without_locations(value)
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# A version-bound marker is inert to publish gates/readiness/transitions. A
# cloned authoring_meta object on a different version must not confer identity.
SEED_MARKER_KEY = "_platform_seed_version_id"
LOCATION_FIELDS = ("bundle_root_path", "skill_md_path", "snapshot_path", "source_ref", "skill_md_file_id")


def _without_locations(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_locations(v) for k, v in value.items() if k not in LOCATION_FIELDS}
    if isinstance(value, list):
        return [_without_locations(v) for v in value]
    return value


def _relocate_json(current: Any, desired: Any) -> Any:
    """Refresh declared nested locators while preserving all other stored data."""
    if isinstance(current, dict) and isinstance(desired, dict):
        result = dict(current)
        for key, value in desired.items():
            if key in LOCATION_FIELDS:
                result[key] = value
            elif key in current:
                result[key] = _relocate_json(current[key], value)
        return result
    if isinstance(current, list) and isinstance(desired, list) and len(current) == len(desired):
        return [_relocate_json(a, b) for a, b in zip(current, desired)]
    return current


def _seed_metadata(version: dict) -> dict:
    raw = version.get("authoring_meta_json")
    meta = json.loads(raw) if isinstance(raw, str) and raw else raw
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        raise ValueError("seed metadata must be an object")
    return meta


def is_seed_version(version: dict) -> bool:
    try:
        return _seed_metadata(version).get(SEED_MARKER_KEY) == version["skill_version_id"]
    except Exception:
        return False


def _seed_version_order(version: dict) -> tuple[bool, str, str]:
    """Invalid legacy times rank behind dated seed revisions, never forever ahead."""
    timestamp = str(version.get("created_at") or "")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        dated = parsed.tzinfo is not None
        parsed + timedelta(seconds=1)  # Reject values that cannot be advanced.
    except (ValueError, TypeError, OverflowError):
        dated = False
    return dated, timestamp, str(version["skill_version_id"])


def ensure_seed_version(conn: Any, *, skill_id: str, values: dict, now: str, required: bool = False) -> str | None:
    """Upgrade seed-owned content without overriding administrator decisions.

    Caller holds the skill row lock; startup's advisory lock serializes installs.
    No published rows with existing history means the administrator disabled it.
    """
    versions = fetch_all(conn, """SELECT * FROM skill_versions WHERE skill_id = %s
        ORDER BY created_at DESC, skill_version_id DESC""", (skill_id,))
    published = [v for v in versions if v.get("is_published") == 1]
    if versions and not published:
        seeds = [v for v in versions if is_seed_version(v)]
        return str(max(seeds, key=_seed_version_order)["skill_version_id"]) if seeds else None

    # Compare exactly the definition's declared content columns. Inferred publish
    # fields and deployment-local file identities do not imply a code revision.
    fields = tuple(key for key in CONTENT_FIELDS if key in values)
    try:
        fingerprint = seed_content_fingerprint(values, fields=fields)
        definition_meta = _seed_metadata(values)
        json.dumps(definition_meta, allow_nan=False)
    except Exception as exc:
        logger.warning("bootstrap: skipping invalid seed definition %s (%s)", skill_id, type(exc).__name__)
        return None
    migrate_legacy = not any(is_seed_version(v) for v in versions)
    seeds = []
    fingerprints = {}
    seed_ids = {v["skill_version_id"] for v in versions if is_seed_version(v)}
    for version in versions:
        try:
            candidate = seed_content_fingerprint(version, fields=fields)
            marked = is_seed_version(version)
            legacy = migrate_legacy and (
                (values.get("release_note") and version.get("release_note") == values["release_note"])
                or candidate == fingerprint)
            if not (marked or legacy):
                continue
            encoded = None
            if not marked:
                meta = {**_seed_metadata(version), SEED_MARKER_KEY: version["skill_version_id"]}
                encoded = json.dumps(meta, ensure_ascii=False, allow_nan=False)
        except Exception as exc:
            # One malformed historical row must not bring down application startup.
            logger.warning("bootstrap: skipping invalid seed version %s (%s)",
                           version["skill_version_id"], type(exc).__name__)
            continue
        if encoded is not None:
            execute(conn, "UPDATE skill_versions SET authoring_meta_json = %s WHERE skill_version_id = %s",
                    (encoded, version["skill_version_id"]))
        seeds.append(version)
        seed_ids.add(version["skill_version_id"])
        fingerprints[version["skill_version_id"]] = candidate

    latest_seed = max(seeds, key=_seed_version_order) if seeds else None
    if latest_seed and fingerprints[latest_seed["skill_version_id"]] == fingerprint:
        relocation = {key: values[key] for key in LOCATION_FIELDS
                      if key in values and latest_seed.get(key) != values[key]}
        for key in fields:
            if not key.endswith("_json"):
                continue
            stored, declared = latest_seed.get(key), values[key]
            try:
                stored = json.loads(stored) if isinstance(stored, str) else stored
                declared = json.loads(declared) if isinstance(declared, str) else declared
                relocated = _relocate_json(stored, declared)
                if relocated != stored:
                    relocation[key] = json.dumps(relocated, ensure_ascii=False, allow_nan=False)
            except Exception as exc:
                logger.warning("bootstrap: skipping invalid seed locator %s/%s (%s)",
                               latest_seed["skill_version_id"], key, type(exc).__name__)
        if relocation:
            assignments = ", ".join(f"{key} = %s" for key in relocation)
            execute(conn, f"UPDATE skill_versions SET {assignments} WHERE skill_version_id = %s",
                    (*relocation.values(), latest_seed["skill_version_id"]))
        return str(latest_seed["skill_version_id"])

    # ANY published nonseed row establishes administrator ownership, even when
    # an older bootstrap left a newer seed published alongside it. Never repair
    # that historical selection here or demote either published row.
    publish = not any(v["skill_version_id"] not in seed_ids for v in published)
    created_at = now
    if versions:
        try:
            previous = datetime.fromisoformat(str(versions[0]["created_at"]).replace("Z", "+00:00"))
            current = datetime.fromisoformat(now.replace("Z", "+00:00"))
            if previous.tzinfo is not None and current.tzinfo is not None and previous >= current:
                created_at = (previous + timedelta(seconds=1)).isoformat()
        except (ValueError, TypeError, OverflowError):
            created_at = now
    version_id = str(uuid.uuid4())
    label = values.get("version_label", "v1.0.0")
    if versions:
        base_label = f"{label}-seed-{fingerprint[:8]}"
        label = base_label
        used_labels = {v.get("version_label") for v in versions}
        suffix = 2
        while label in used_labels:
            label = f"{base_label}-{suffix}"
            suffix += 1
    meta = {**definition_meta, SEED_MARKER_KEY: version_id}
    payload = {**values, "skill_version_id": version_id, "skill_id": skill_id,
               "version_label": label, "authoring_meta_json": json.dumps(meta, ensure_ascii=False, allow_nan=False),
               "is_published": int(publish), "created_at": created_at}
    if publish:
        execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s AND is_published = 1", (skill_id,))
    columns = ", ".join(payload)
    placeholders = ", ".join(["%s"] * len(payload))
    execute(conn, f"INSERT INTO skill_versions({columns}) VALUES ({placeholders})", tuple(payload.values()))
    return version_id
