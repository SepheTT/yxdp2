from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from app.core.database import fetch_all, loads_json
from app.skills_runtime.prescription_review_engine.engine import validate_rule_pack_operator_specs
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES


class AssetLoadError(RuntimeError):
    """Raised when an asset-mode skill cannot load a signed published asset."""


@dataclass(frozen=True)
class AssetRuleSource:
    collection_id: str
    version: str
    content_hash: str
    rules: dict[str, dict[str, Any]]
    dictionaries: dict[str, Any]
    warnings: tuple[str, ...] = ()

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "collection_id": self.collection_id,
            "version": self.version,
            "content_hash": self.content_hash,
            "rules": self.rules,
            "dictionaries": self.dictionaries,
            "warnings": list(self.warnings),
        }

    def audit_source(self) -> dict[str, str]:
        return {
            "collection_id": self.collection_id,
            "version": self.version,
            "content_hash": self.content_hash,
        }


def compute_asset_content_hash(*, rules: dict[str, dict[str, Any]], dictionaries: dict[str, Any]) -> str:
    payload = {
        "rules": rules,
        "dictionaries": dictionaries,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _dictionary_missing_keys(dictionaries: Any) -> list[str]:
    if not isinstance(dictionaries, dict):
        return sorted(CLINICAL_DICTIONARY_FILES)
    return sorted(key for key in CLINICAL_DICTIONARY_FILES if key not in dictionaries)


def _load_bound_asset_collections(conn, skill_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT rc.*
        FROM skill_kb_bindings b
        JOIN rule_collections rc ON rc.asset_doc_id = b.doc_id
        WHERE b.skill_id = %s
          AND b.enabled IS TRUE
          AND b.binding_role = 'asset'
          AND rc.asset_doc_id IS NOT NULL
        ORDER BY rc.collection_id ASC
        """,
        (skill_id,),
    )


def _normalize_rules(conn, collection_id: str) -> dict[str, dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT rule_id, rule_card_json
        FROM rule_assets
        WHERE collection_id = %s AND status = 'published'
        ORDER BY rule_id ASC
        """,
        (collection_id,),
    )
    rules: dict[str, dict[str, Any]] = {}
    for row in rows:
        row_rule_id = str(row.get("rule_id") or "").strip()
        card = loads_json(row.get("rule_card_json"), {})
        if not row_rule_id or not isinstance(card, dict):
            raise AssetLoadError(f"asset_rule_invalid:{row_rule_id or '<missing>'}")
        card_rule_id = str(card.get("rule_id") or card.get("id") or "").strip()
        if row_rule_id != card_rule_id:
            raise AssetLoadError(f"asset_rule_id_mismatch:{row_rule_id}:{card_rule_id or '<missing>'}")
        if row_rule_id in rules:
            raise AssetLoadError(f"asset_rule_duplicate:{row_rule_id}")
        rules[row_rule_id] = card
    if not rules:
        raise AssetLoadError(f"asset_rules_empty:{collection_id}")
    try:
        validate_rule_pack_operator_specs(rules)
    except ValueError as exc:
        raise AssetLoadError(str(exc)) from exc
    return rules


def load_published_asset_for_skill(conn, skill_id: str) -> AssetRuleSource:
    collections = _load_bound_asset_collections(conn, skill_id)
    if len(collections) != 1:
        ids = [str(row.get("collection_id") or "") for row in collections]
        raise AssetLoadError(f"expected_exactly_one_asset_binding:{len(collections)}:{','.join(ids)}")

    collection = collections[0]
    collection_id = str(collection.get("collection_id") or "").strip()
    if (
        str(collection.get("status") or "").strip() != "published"
        or not str(collection.get("signed_by") or "").strip()
        or collection.get("signed_at") is None
    ):
        raise AssetLoadError(f"asset_collection_not_published_or_signed:{collection_id}")

    version = str(collection.get("version") or "").strip()
    expected_hash = str(collection.get("content_hash") or "").strip()
    if not version:
        raise AssetLoadError(f"asset_version_missing:{collection_id}")
    if not expected_hash:
        raise AssetLoadError(f"asset_content_hash_missing:{collection_id}")

    dictionaries = loads_json(collection.get("clinical_dictionaries_json"), {})
    missing = _dictionary_missing_keys(dictionaries)
    if missing:
        raise AssetLoadError(f"asset_dictionaries_missing_keys:{collection_id}:{','.join(missing)}")

    rules = _normalize_rules(conn, collection_id)
    actual_hash = compute_asset_content_hash(rules=rules, dictionaries=dictionaries)
    if actual_hash != expected_hash:
        raise AssetLoadError(f"asset_content_hash_mismatch:{collection_id}:{expected_hash}:{actual_hash}")

    warnings: tuple[str, ...] = ()
    if bool(collection.get("stale")):
        warnings = ("asset_collection_stale",)
    return AssetRuleSource(
        collection_id=collection_id,
        version=version,
        content_hash=actual_hash,
        rules=rules,
        dictionaries=dictionaries,
        warnings=warnings,
    )
