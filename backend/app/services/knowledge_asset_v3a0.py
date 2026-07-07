from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.skills_runtime.prescription_review_engine.asset_loader import compute_asset_content_hash
from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from app.skills_runtime.structured_asset_provenance import quote_hash


ALLOWED_ITEM_TYPES = {
    "ddi",
    "conditional_indication",
    "recommendation",
    "evidence_summary",
    "definition",
}
ALLOWED_MAX_EXECUTION_CLASSES = {
    "executable",
    "support_only",
    "conflict_pending",
    "archival_only",
}
SUPPORTED_SIGNAL_OPS = {"exists", "contains", "equals", "in", "unsupported"}
DEFERRED_SIGNAL_OPS = {"gt", "gte", "lt", "lte", "between", "regex"}
ENGINE_REQUIRED_DDI_FIELDS = {
    "drug",
    "aliases",
    "severity",
    "mechanism",
    "ppi_management",
    "monitoring",
    "anchor_ppis",
    "applies_class_wide",
}


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class AssetProjection:
    rules: dict[str, dict[str, Any]]
    dictionaries: dict[str, Any]
    content_hash: str

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "collection_id": "knowledge-asset-v3a0-fixture",
            "version": "v3a0",
            "content_hash": self.content_hash,
            "rules": self.rules,
            "dictionaries": self.dictionaries,
            "warnings": [],
        }


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def source_ref_complete(ref: dict[str, Any]) -> bool:
    quote = _text(ref.get("quote_text"))
    return bool(
        _text(ref.get("doc_id"))
        and _text(ref.get("source_chunk_id"))
        and quote
        and _text(ref.get("quote_hash")) == quote_hash(quote)
    )


def source_refs_complete(item: dict[str, Any]) -> bool:
    for ref in item.get("source_refs") or []:
        if not isinstance(ref, dict):
            continue
        if source_ref_complete(ref):
            return True
    return False


def validate_knowledge_item_fixture(item: dict[str, Any]) -> ValidationResult:
    result = ValidationResult()
    item_id = _text(item.get("item_id"))
    item_type = _text(item.get("item_type"))
    usage_tags = item.get("usage_tags")
    max_execution_class = _text(item.get("max_execution_class"))

    if not item_id:
        result.errors.append("item_id_missing")
    if item_type not in ALLOWED_ITEM_TYPES:
        result.errors.append(f"item_type_unsupported:{item_type or '<missing>'}")
    if max_execution_class not in ALLOWED_MAX_EXECUTION_CLASSES:
        result.errors.append(f"max_execution_class_unsupported:{item_id or '<missing>'}:{max_execution_class or '<missing>'}")
    if not isinstance(usage_tags, list) or not [_text(tag) for tag in usage_tags if _text(tag)]:
        result.errors.append("usage_tags_missing")

    usage_tag_set = {_text(tag) for tag in usage_tags or []}
    wants_validator = "validator" in usage_tag_set or max_execution_class == "executable"
    needs_source_ref = wants_validator or bool({"structured_rag", "source_rag", "definition"} & usage_tag_set)
    if needs_source_ref and not source_refs_complete(item):
        result.errors.append(f"source_refs_incomplete:{item_id or '<missing>'}")

    if item_type == "ddi":
        projection = ddi_engine_projection(item)
        if not _text(projection.get("drug")):
            result.errors.append(f"ddi_engine_drug_missing:{item_id or '<missing>'}")
        missing = sorted(key for key in ENGINE_REQUIRED_DDI_FIELDS if key not in projection)
        if missing:
            result.warnings.append(f"ddi_engine_projection_partial:{item_id or '<missing>'}:{','.join(missing)}")

    signals = _condition_signals(item)
    for index, signal in enumerate(signals):
        fact_ref = _text(signal.get("fact_ref"))
        op = _text(signal.get("op"))
        if not fact_ref:
            result.errors.append(f"condition_signal_fact_ref_missing:{item_id or '<missing>'}:{index}")
        if op not in SUPPORTED_SIGNAL_OPS and op not in DEFERRED_SIGNAL_OPS:
            result.errors.append(f"condition_signal_op_unknown:{item_id or '<missing>'}:{op or '<missing>'}")
        if wants_validator and op in DEFERRED_SIGNAL_OPS:
            result.errors.append(f"condition_signal_op_not_v3a0_validator:{item_id or '<missing>'}:{op}")

    return result


def ddi_engine_projection(item: dict[str, Any]) -> dict[str, Any]:
    payload = item.get("normalized_payload") if isinstance(item.get("normalized_payload"), dict) else {}
    projection = payload.get("engine_projection") if isinstance(payload.get("engine_projection"), dict) else payload
    return projection if isinstance(projection, dict) else {}


def project_ddi_item_to_asset(item: dict[str, Any]) -> AssetProjection:
    validation = validate_knowledge_item_fixture(item)
    if not validation.ok:
        raise ValueError(";".join(validation.errors))
    if _text(item.get("item_type")) != "ddi":
        raise ValueError("only_ddi_items_can_project_to_ddi_asset")

    entry = _ddi_catalog_entry(item)
    dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
    catalog = dictionaries.setdefault("ddi_catalog", {})
    entries = catalog.setdefault("interacting_drugs", [])
    if not isinstance(entries, list):
        raise ValueError("ddi_catalog_interacting_drugs_not_list")
    entries.append(entry)

    rule = _ddi_rule_card(item, entry)
    rules = {rule["rule_id"]: rule}
    content_hash = compute_asset_content_hash(rules=rules, dictionaries=dictionaries)
    return AssetProjection(rules=rules, dictionaries=dictionaries, content_hash=content_hash)


def route_item_for_consumer(item: dict[str, Any], consumer_inventory: dict[str, Any]) -> dict[str, Any]:
    available = {_text(value) for value in consumer_inventory.get("available_facts") or [] if _text(value)}
    required = [_text(value) for value in item.get("required_facts") or [] if _text(value)]
    usage_tags = {_text(value) for value in item.get("usage_tags") or [] if _text(value)}
    max_execution_class = _text(item.get("max_execution_class"))
    missing = [fact for fact in required if fact not in available]
    unsupported_ops = sorted(
        {
            _text(signal.get("op"))
            for signal in _condition_signals(item)
            if _text(signal.get("op")) in DEFERRED_SIGNAL_OPS or _text(signal.get("op")) == "unsupported"
        }
    )

    if missing or unsupported_ops:
        return {
            "item_id": _text(item.get("item_id")),
            "consumer_execution": "fact_gap",
            "result_surface": "checklist_or_insufficient_info",
            "missing_facts": missing,
            "unsupported_ops": unsupported_ops,
            "can_emit_hard_finding": False,
        }

    if max_execution_class == "executable" and "validator" in usage_tags:
        return {
            "item_id": _text(item.get("item_id")),
            "consumer_execution": "hard_rule",
            "result_surface": "hard_finding",
            "missing_facts": [],
            "unsupported_ops": [],
            "can_emit_hard_finding": True,
        }

    if "structured_rag" in usage_tags or "source_rag" in usage_tags:
        return {
            "item_id": _text(item.get("item_id")),
            "consumer_execution": "source_rag",
            "result_surface": "grounded_answer",
            "missing_facts": [],
            "unsupported_ops": [],
            "can_emit_hard_finding": False,
        }

    return {
        "item_id": _text(item.get("item_id")),
        "consumer_execution": "material_only",
        "result_surface": "none",
        "missing_facts": [],
        "unsupported_ops": [],
        "can_emit_hard_finding": False,
    }


def build_source_rag_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for item in items:
        usage_tags = {_text(tag) for tag in item.get("usage_tags") or []}
        if not ({"structured_rag", "source_rag", "definition"} & usage_tags):
            continue
        for ref in item.get("source_refs") or []:
            if not isinstance(ref, dict):
                continue
            quote = _text(ref.get("quote_text"))
            if not quote or not source_ref_complete(ref):
                continue
            candidates.append(
                {
                    "item_id": _text(item.get("item_id")),
                    "item_type": _text(item.get("item_type")),
                    "doc_id": _text(ref.get("doc_id")),
                    "source_chunk_id": _text(ref.get("source_chunk_id")),
                    "page_no": ref.get("page_no") if isinstance(ref.get("page_no"), int) else None,
                    "section": _text(ref.get("section")),
                    "quote_text": quote,
                    "quote_hash": _text(ref.get("quote_hash")),
                    "usage_tags": sorted(usage_tags),
                }
            )
    return candidates


def build_ppi_clopidogrel_state() -> dict[str, Any]:
    return {
        "review_types": ["ppi_medication_review"],
        "runtime_adapter": "clinical_prescription_json",
        "table_patient_facts": [
            {
                "patient_id": "v3a0-patient-1",
                "patient_key": "v3a0-patient-1",
                "patient_name": "fixture patient",
                "diagnoses": ["coronary artery disease"],
                "prescriptions": [
                    _rx("v3a0-rx-ppi", "奥美拉唑肠溶胶囊"),
                    _rx("v3a0-rx-clopidogrel", "氯吡格雷片"),
                ],
            }
        ],
    }


def run_direct_ddi_engine_needle(item: dict[str, Any]) -> dict[str, Any]:
    projection = project_ddi_item_to_asset(item)
    state = build_ppi_clopidogrel_state()
    state["asset_rule_source"] = projection.to_state_dict()
    findings, summary = run_ppi_rule_engine(state)
    return {
        "finding_count": len(findings),
        "rule_ids": [finding.get("rule_id") for finding in findings],
        "findings": findings,
        "summary": summary,
        "content_hash": projection.content_hash,
    }


def _ddi_catalog_entry(item: dict[str, Any]) -> dict[str, Any]:
    projection = ddi_engine_projection(item)
    source_refs = copy.deepcopy(item.get("source_refs") or [])
    aliases = [_text(value) for value in projection.get("aliases") or [] if _text(value)]
    drug = _text(projection.get("drug"))
    if drug and drug not in aliases:
        aliases.insert(0, drug)
    return {
        "drug": drug,
        "aliases": aliases,
        "severity": _text(projection.get("severity") or "medium"),
        "mechanism": _text(projection.get("mechanism")),
        "ppi_management": _text(projection.get("ppi_management")),
        "monitoring": _text(projection.get("monitoring")),
        "anchor_ppis": [_text(value) for value in projection.get("anchor_ppis") or [] if _text(value)],
        "applies_class_wide": bool(projection.get("applies_class_wide")),
        "source_refs": source_refs,
    }


def _ddi_rule_card(item: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    item_id = _text(item.get("item_id"))
    aliases = [_text(value) for value in entry.get("aliases") or [] if _text(value)]
    return {
        "rule_id": f"v3a0_{item_id}_rule",
        "rule_code": f"V3A0-DDI-{item_id}",
        "rule_name": _text(item.get("title")) or "v3a0 DDI fixture",
        "capability_type": "medication_analysis",
        "scope": "case",
        "severity": _text(entry.get("severity") or "medium"),
        "dimension": "ddi",
        "runtime_enabled": True,
        "emits_finding": True,
        "rule_group": "ddi_pair_hit",
        "finding_suffix": item_id,
        "focus_terms": sorted(set(["PPI", "DDI", *aliases])),
        "evidence_fields": ["medications.raw_name", "diagnoses"],
        "evaluation": {
            "logic": "all",
            "conditions": [
                {
                    "op": "ddi_pair_in_catalog",
                    "args": {
                        "anchor_drug_class": "PPI",
                        "interacting_drugs": aliases,
                    },
                }
            ],
        },
        "evidence_grade": _text(item.get("evidence_grade") or "fixture"),
        "alert_level": _text(item.get("alert_level") or "warning"),
        "recommendation": {
            "action": "verify_interaction_management",
            "text": _text(item.get("recommendation"))
            or _text(entry.get("ppi_management"))
            or "Review this PPI interaction before accepting the prescription.",
        },
        "source_refs": copy.deepcopy(item.get("source_refs") or []),
    }


def _condition_signals(item: dict[str, Any]) -> list[dict[str, Any]]:
    expression = item.get("condition_expression")
    if not isinstance(expression, dict):
        return []
    signals = expression.get("signals")
    return [signal for signal in signals if isinstance(signal, dict)] if isinstance(signals, list) else []


def _rx(prescription_id: str, raw_name: str) -> dict[str, Any]:
    return {
        "prescription_id": prescription_id,
        "raw_name": raw_name,
        "drug_name": raw_name,
        "source_row_idx": 2,
        "normalized": {},
        "cell_evidence": {
            "medications.raw_name": {
                "source_id": f"{prescription_id}:medications.raw_name",
                "source_kind": "case",
                "source_scope": "case",
                "text": raw_name,
                "page_no": None,
                "paragraph_id": None,
            }
        },
    }


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()
