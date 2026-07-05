from __future__ import annotations

import copy
import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from app.core.database import execute, fetch_one, utc_now_iso
from app.skills_runtime.prescription_review_engine.facts import (
    CLINICAL_DICTIONARY_FILES,
    load_builtin_clinical_dictionaries,
)


PPI_REVIEW_TYPE = "ppi_medication_review"


def canonical_asset_content_hash(*, rules: dict[str, dict[str, Any]], dictionaries: dict[str, Any]) -> str:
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


def dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def minimal_asset_rule(rule_id: str = "asset_ppi_has_drug_class_v1", *, op: str = "has_drug_class") -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "rule_code": rule_id.upper(),
        "rule_name": "Asset PPI rule",
        "capability_type": "medication_analysis",
        "scope": "case",
        "severity": "high",
        "dimension": "indication",
        "runtime_enabled": True,
        "emits_finding": True,
        "rule_group": "asset_rule",
        "finding_suffix": "asset_hit",
        "focus_terms": ["PPI"],
        "evidence_fields": ["medications.raw_name"],
        "evaluation": {
            "logic": "all",
            "conditions": [
                {
                    "op": op,
                    "args": {"drug_class": "PPI"},
                }
            ],
        },
        "recommendation": {
            "action": "review_asset_rule",
            "text": "请按资产规则复核 PPI 用药。",
        },
        "source_refs": [
            {
                "doc_id": "asset-source-doc",
                "source_chunk_id": "asset-source-chunk",
                "quote_text": "PPI guideline source quote",
                "quote_hash": hashlib.sha256("PPI guideline source quote".encode("utf-8")).hexdigest(),
            }
        ],
    }


def builtin_dictionaries_with_virtual_ppi_alias(alias: str = "虚拟PPI") -> dict[str, Any]:
    dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
    classes = dictionaries["drug_classes"].setdefault("classes", {})
    ppi = classes.setdefault("PPI", {})
    ppi.setdefault("canonical_aliases", {})[alias] = alias
    dictionaries["drug_master"].setdefault("entries", []).append(
        {
            "entry_id": f"asset_virtual_ppi_{uuid.uuid4().hex[:8]}",
            "canonical_name": alias,
            "generic_name": alias,
            "aliases": [alias],
            "class_id": "PPI",
        }
    )
    return dictionaries


def legacy_ppi_asset_payload_from_state(
    state: dict[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Convert the exact legacy PPI runtime inputs for a state into asset payloads."""
    from app.skills_runtime.prescription_review_engine.engine import (
        _clinical_dictionaries_from_state,
        _state_rule_specs,
    )

    runtime_state = copy.deepcopy(state or {})
    rules = copy.deepcopy(_state_rule_specs(runtime_state))
    dictionaries = copy.deepcopy(_clinical_dictionaries_from_state(runtime_state))
    missing = sorted(key for key in CLINICAL_DICTIONARY_FILES if key not in dictionaries)
    if missing:
        raise AssertionError(f"legacy clinical dictionary keyset incomplete: {missing}")
    for rule_id, rule_card in rules.items():
        if str(rule_card.get("rule_id") or rule_card.get("id") or "") != str(rule_id):
            raise AssertionError(f"legacy rule id mismatch: {rule_id}")
    return rules, dictionaries


def ppi_patient_state(raw_name: str = "奥美拉唑肠溶胶囊") -> dict[str, Any]:
    return {
        "review_types": [PPI_REVIEW_TYPE],
        "runtime_adapter": "clinical_prescription_json",
        "table_patient_facts": [
            {
                "patient_id": "asset-patient-1",
                "patient_key": "asset-patient-1",
                "patient_name": "测试患者",
                "diagnoses": ["头痛"],
                "prescriptions": [
                    {
                        "prescription_id": "asset-rx-1",
                        "raw_name": raw_name,
                        "drug_name": raw_name,
                        "source_row_idx": 2,
                        "normalized": {},
                        "cell_evidence": {
                            "medications.raw_name": {
                                "source_id": "asset-rx-1:medications.raw_name",
                                "source_kind": "case",
                                "source_scope": "case",
                                "text": raw_name,
                                "page_no": None,
                                "paragraph_id": None,
                            }
                        },
                    }
                ],
            }
        ],
    }


class AssetV1aDbFixture:
    def __init__(self, suffix: str | None = None) -> None:
        self.suffix = suffix or uuid.uuid4().hex
        self.user_id = f"asset-user-{self.suffix}"
        self.skill_id = f"asset-skill-{self.suffix}"
        self.skill_code = f"asset_skill_{self.suffix}"
        self.version_id = f"asset-version-{self.suffix}"
        self.collection_ids: set[str] = set()
        self.doc_ids: set[str] = set()
        self.file_ids: set[str] = set()

    def seed_skill(
        self,
        conn,
        *,
        review_type: str = PPI_REVIEW_TYPE,
        asset_source_mode: str | None = "asset",
        is_published: int = 1,
        compiled_dsl: dict[str, Any] | None = None,
        version_id: str | None = None,
    ) -> str:
        now = utc_now_iso()
        version_id = version_id or self.version_id
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category,
              applicable_review_type, status, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                self.skill_id,
                "Asset v1a test skill",
                self.skill_code,
                "test",
                review_type,
                "published",
                now,
                now,
            ),
        )
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, compiled_dsl_json,
              validation_result, is_published, asset_source_mode, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                self.skill_id,
                "v1",
                dumps_json(compiled_dsl if compiled_dsl is not None else {"rules": []}),
                "ok",
                is_published,
                asset_source_mode,
                now,
            ),
        )
        return version_id

    def seed_asset(
        self,
        conn,
        *,
        collection_id: str | None = None,
        rules: dict[str, dict[str, Any]] | None = None,
        dictionaries: dict[str, Any] | None = None,
        collection_status: str = "published",
        signed: bool = True,
        bind_to_skill: bool = True,
        link_identity: bool = True,
        content_hash: str | None = None,
        stale: bool = False,
    ) -> str:
        from app.services.knowledge_asset_service import bind_asset_to_skill, register_asset_identity

        now = utc_now_iso()
        collection_id = collection_id or f"asset-collection-{uuid.uuid4().hex}"
        rules = rules or {"asset_ppi_has_drug_class_v1": minimal_asset_rule("asset_ppi_has_drug_class_v1")}
        dictionaries = dictionaries or copy.deepcopy(load_builtin_clinical_dictionaries())
        expected_hash = canonical_asset_content_hash(rules=rules, dictionaries=dictionaries)
        content_hash = content_hash if content_hash is not None else expected_hash

        execute(
            conn,
            """
            INSERT INTO rule_collections(
              collection_id, collection_name, capability_type, scope, description,
              status, version, content_hash, signed_by, signed_at, stale,
              clinical_dictionaries_json, owner_user_id, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                collection_id,
                "Asset v1a collection",
                "medication_analysis",
                "case",
                None,
                collection_status,
                "1",
                content_hash,
                self.user_id if signed else None,
                datetime.now(timezone.utc) if signed else None,
                stale,
                dumps_json(dictionaries),
                self.user_id,
                now,
                now,
            ),
        )
        self.collection_ids.add(collection_id)

        asset_doc_id = None
        if link_identity:
            asset_doc_id = register_asset_identity(
                conn,
                collection_id=collection_id,
                title=f"Asset v1a {collection_id}",
                kb_tier="system",
                owner_user_id=self.user_id,
            )
            self.doc_ids.add(asset_doc_id)
            source_file_id = fetch_one(
                conn,
                "SELECT source_file_id FROM kb_documents WHERE doc_id = %s",
                (asset_doc_id,),
            )["source_file_id"]
            self.file_ids.add(source_file_id)

        for rule_id, rule_card in rules.items():
            execute(
                conn,
                """
                INSERT INTO rule_assets(
                  rule_id, collection_id, rule_code, rule_name, capability_type,
                  scope, severity, rule_card_json, status, evidence_grade,
                  alert_level, owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    rule_id,
                    collection_id,
                    rule_card.get("rule_code"),
                    rule_card.get("rule_name") or rule_id,
                    rule_card.get("capability_type") or "medication_analysis",
                    rule_card.get("scope") or "case",
                    rule_card.get("severity") or "medium",
                    dumps_json(rule_card),
                    "published",
                    rule_card.get("evidence_grade"),
                    rule_card.get("alert_level"),
                    self.user_id,
                    now,
                    now,
                ),
            )

        if bind_to_skill and asset_doc_id:
            bind_asset_to_skill(conn, skill_id=self.skill_id, asset_doc_id=asset_doc_id)
        return collection_id

    def cleanup(self, conn) -> None:
        execute(conn, "DELETE FROM skill_kb_bindings WHERE skill_id = %s", (self.skill_id,))
        if self.collection_ids:
            execute(
                conn,
                "DELETE FROM rule_asset_sources WHERE rule_id IN (SELECT rule_id FROM rule_assets WHERE collection_id = ANY(%s))",
                (list(self.collection_ids),),
            )
            execute(conn, "DELETE FROM rule_assets WHERE collection_id = ANY(%s)", (list(self.collection_ids),))
            execute(conn, "DELETE FROM rule_collections WHERE collection_id = ANY(%s)", (list(self.collection_ids),))
        if self.doc_ids:
            execute(conn, "DELETE FROM kb_documents WHERE doc_id = ANY(%s)", (list(self.doc_ids),))
        if self.file_ids:
            execute(conn, "DELETE FROM files WHERE file_id = ANY(%s)", (list(self.file_ids),))
        execute(conn, "DELETE FROM skill_versions WHERE skill_id = %s", (self.skill_id,))
        execute(conn, "DELETE FROM skills WHERE skill_id = %s", (self.skill_id,))
