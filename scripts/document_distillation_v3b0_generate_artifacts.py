#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from app.skills_runtime.structured_asset_provenance import quote_hash


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "tasks" / "document-distillation-v3b0-fixtures"
OUT_DIR = ROOT / "tasks" / "document-distillation-v3b0-pilot"

DISTILLATION_STATUS = "hand_authored_contract_only"
DISTILLATION_QUALITY = "not_proven_pipeline"
INGESTION_STATUS = "fixture_only_not_proven"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_uri_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_hash(value: Any) -> str:
    return sha256_uri_text(canonical_json(value))


def write_json(path: Path, payload: dict[str, Any] | list[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def fixture_payloads() -> dict[str, str]:
    return {
        "drug_label_synthetic_v1.md": """# Synthetic Omeprazole Label Excerpt

## Dosage and Administration
Adults with frequent heartburn: omeprazole 20 mg orally once daily before breakfast for 14 days.

## Drug Interactions
Avoid concomitant omeprazole and rilpivirine because gastric pH elevation may decrease rilpivirine exposure.

## Administration
Swallow delayed-release capsules whole. Do not crush or chew the capsules.

## Description
Omeprazole is a proton pump inhibitor that reduces gastric acid secretion.
""",
        "local_policy_synthetic_v1.md": """# Synthetic Hospital Acid Suppression Policy

## Restricted Use
Hospital formulary requires documented failure of first-line antacid therapy before initiating long-course proton pump inhibitor therapy for non-erosive dyspepsia.

## Renal Safety Check
Before high-dose acid suppression lasting more than eight weeks, the prescriber should document a recent renal function review.

## Definitions
Second-line therapy means treatment used after a documented inadequate response or intolerance to first-line therapy.
""",
        "ppi_consensus_structured_sample_v1.json": json.dumps(
            {
                "schema_version": "v3b0_ppi_structured_sample/v1",
                "records": [
                    {
                        "record_id": "ppi_clopidogrel_interaction_support",
                        "item_type": "recommendation",
                        "claim_text": "When clopidogrel is used with a PPI, prefer PPIs with lower CYP2C19 inhibition when clinically appropriate.",
                        "quote_text": "For patients receiving clopidogrel, selection of a PPI with lower CYP2C19 inhibition may be considered when gastroprotection is needed.",
                        "section": "PPI interaction considerations",
                    },
                    {
                        "record_id": "ppi_gastroprotection_bleeding_history",
                        "item_type": "conditional_indication",
                        "claim_text": "A history of upper gastrointestinal bleeding is a risk factor that may support gastroprotection when antithrombotic therapy is used.",
                        "quote_text": "Previous upper gastrointestinal bleeding is listed as a major risk factor when assessing the need for gastroprotection during antithrombotic therapy.",
                        "section": "Gastroprotection risk factors",
                    },
                    {
                        "record_id": "ppi_bibliography_only_screening",
                        "item_type": "evidence_summary",
                        "claim_text": "A screening model was cited but the available text is bibliography-only and should not be treated as direct evidence.",
                        "quote_text": "Gastroenterology 2017;152:706-715. doi:10.1053/j.gastro.2016.11.012.",
                        "section": "References",
                    },
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
    }


def write_fixtures(fixture_dir: Path = FIXTURE_DIR) -> dict[str, Path]:
    fixture_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for filename, text in fixture_payloads().items():
        path = fixture_dir / filename
        path.write_text(text.rstrip() + "\n", encoding="utf-8")
        paths[filename] = path
    return paths


def build_sources(fixture_paths: dict[str, Path]) -> list[dict[str, Any]]:
    sources = [
        {
            "source_id": "drug_label_synthetic_v1",
            "source_doc_type": "drug_label",
            "source_kind": "fixture_markdown",
            "source_path": _rel(fixture_paths["drug_label_synthetic_v1.md"]),
            "source_authority": "v3b0_fixture_drug_label",
            "source_title": "Synthetic Omeprazole Label Excerpt",
            "is_fixture": True,
            "contains_phi": False,
            "license_status": "synthetic_fixture",
            "allowed_for_local_dev": True,
            "ingestion_coverage": INGESTION_STATUS,
            "notes": "Synthetic label-like markdown created for contract validation only.",
        },
        {
            "source_id": "ppi_consensus_structured_sample_v1",
            "source_doc_type": "review_consensus",
            "source_kind": "prestructured_fixture_json",
            "source_path": _rel(fixture_paths["ppi_consensus_structured_sample_v1.json"]),
            "source_authority": "v3b0_ppi_structured_sample",
            "source_title": "PPI Consensus Structured Sample",
            "is_fixture": True,
            "contains_phi": False,
            "license_status": "internal_ok",
            "allowed_for_local_dev": True,
            "ingestion_coverage": INGESTION_STATUS,
            "notes": "Tiny pre-structured PPI sample; not representative of raw guideline ingestion.",
        },
        {
            "source_id": "local_policy_synthetic_v1",
            "source_doc_type": "local_policy",
            "source_kind": "fixture_markdown",
            "source_path": _rel(fixture_paths["local_policy_synthetic_v1.md"]),
            "source_authority": "v3b0_fixture_local_policy",
            "source_title": "Synthetic Hospital Acid Suppression Policy",
            "is_fixture": True,
            "contains_phi": False,
            "license_status": "synthetic_fixture",
            "allowed_for_local_dev": True,
            "ingestion_coverage": INGESTION_STATUS,
            "notes": "Synthetic policy-like markdown created for missing-fact routing validation.",
        },
    ]
    for source in sources:
        raw = (ROOT / source["source_path"]).read_text(encoding="utf-8")
        source["source_sha256"] = sha256_uri_text(raw)
        source["source_manifest_id"] = canonical_hash(
            {
                "source_authority": source["source_authority"],
                "source_sha256": source["source_sha256"],
                "source_kind": source["source_kind"],
                "source_doc_type": source["source_doc_type"],
            }
        )
    return sources


def _source_map(sources: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {source["source_id"]: source for source in sources}


def make_ref(
    *,
    sources: dict[str, dict[str, Any]],
    source_id: str,
    record_id: str,
    owner_type: str,
    section: str,
    paragraph_id: str,
    quote_text: str,
    source_type: str = "fixture_body",
    page_no: int | None = None,
    retrieval_score: float = 1.0,
) -> dict[str, Any]:
    source = sources[source_id]
    return {
        "doc_id": source_id,
        "doc_title": source["source_title"],
        "source_doc_type": source["source_doc_type"],
        "section": section,
        "page_no": page_no,
        "paragraph_id": paragraph_id,
        "source_chunk_id": f"{source_id}::{paragraph_id}",
        "quote_text": quote_text,
        "quote_hash": quote_hash(quote_text),
        "owner_type": owner_type,
        "owner_id": record_id,
        "source_type": source_type,
        "retrieval_score": retrieval_score,
    }


def build_drafts(sources: list[dict[str, Any]]) -> dict[str, Any]:
    by_source = _source_map(sources)

    def ref(**kwargs: Any) -> dict[str, Any]:
        return make_ref(sources=by_source, **kwargs)

    drafts = [
        {
            "source_id": "drug_label_synthetic_v1",
            "record_id": "drug_label_rilpivirine_ddi",
            "item_type": "ddi",
            "claim_text": "Avoid concomitant omeprazole and rilpivirine because gastric pH elevation may decrease rilpivirine exposure.",
            "subject": {"drug_ids": ["omeprazole", "rilpivirine"], "condition_ids": [], "population_ids": [], "free_text_terms": []},
            "normalized_payload": {
                "drug": "rilpivirine",
                "aliases": ["rilpivirine"],
                "severity": "major",
                "mechanism": "gastric_pH_dependent_absorption",
                "ppi_management": "avoid_combination",
            },
            "condition_expression": {},
            "required_facts": ["medications"],
            "source_refs": [
                ref(
                    source_id="drug_label_synthetic_v1",
                    record_id="drug_label_rilpivirine_ddi",
                    owner_type="ddi",
                    section="Drug Interactions",
                    paragraph_id="p2",
                    quote_text="Avoid concomitant omeprazole and rilpivirine because gastric pH elevation may decrease rilpivirine exposure.",
                )
            ],
            "proposed_outlets": ["validator_candidate", "structured_rag"],
            "max_execution_class": "executable",
            "evidence_grade": "label_fixture",
            "alert_level": "high",
        },
        {
            "source_id": "drug_label_synthetic_v1",
            "record_id": "drug_label_adult_dose",
            "item_type": "dose",
            "claim_text": "Adults with frequent heartburn may take omeprazole 20 mg orally once daily before breakfast for 14 days according to the synthetic label fixture.",
            "subject": {"drug_ids": ["omeprazole"], "condition_ids": ["frequent_heartburn"], "population_ids": ["adult"], "free_text_terms": []},
            "normalized_payload": {
                "route": "oral",
                "dose_regimen": {"single_dose": "20 mg", "frequency": "once daily", "duration": "14 days"},
            },
            "condition_expression": {},
            "required_facts": ["drug", "dose", "route", "frequency", "duration"],
            "source_refs": [
                ref(
                    source_id="drug_label_synthetic_v1",
                    record_id="drug_label_adult_dose",
                    owner_type="dose",
                    section="Dosage and Administration",
                    paragraph_id="p1",
                    quote_text="Adults with frequent heartburn: omeprazole 20 mg orally once daily before breakfast for 14 days.",
                )
            ],
            "proposed_outlets": ["validator_candidate", "structured_rag"],
            "max_execution_class": "executable",
            "evidence_grade": "label_fixture",
            "alert_level": "medium",
        },
        {
            "source_id": "drug_label_synthetic_v1",
            "record_id": "drug_label_pump_inhibitor_definition",
            "item_type": "definition",
            "claim_text": "Omeprazole is described as a proton pump inhibitor that reduces gastric acid secretion.",
            "subject": {"drug_ids": ["omeprazole"], "condition_ids": [], "population_ids": [], "free_text_terms": ["proton pump inhibitor"]},
            "normalized_payload": {"term": "proton pump inhibitor", "definition_subject": "omeprazole"},
            "condition_expression": {},
            "required_facts": [],
            "source_refs": [
                ref(
                    source_id="drug_label_synthetic_v1",
                    record_id="drug_label_pump_inhibitor_definition",
                    owner_type="definition",
                    section="Description",
                    paragraph_id="p4",
                    quote_text="Omeprazole is a proton pump inhibitor that reduces gastric acid secretion.",
                )
            ],
            "proposed_outlets": ["source_rag_only", "structured_rag"],
            "max_execution_class": "support_only",
            "evidence_grade": "label_fixture",
            "alert_level": "info",
        },
        {
            "source_id": "ppi_consensus_structured_sample_v1",
            "record_id": "ppi_clopidogrel_interaction_support",
            "item_type": "recommendation",
            "claim_text": "When clopidogrel is used with a PPI, prefer PPIs with lower CYP2C19 inhibition when clinically appropriate.",
            "subject": {"drug_ids": ["clopidogrel", "ppi"], "condition_ids": [], "population_ids": [], "free_text_terms": ["CYP2C19"]},
            "normalized_payload": {"recommendation_type": "ppi_selection", "interacting_drug": "clopidogrel"},
            "condition_expression": {"logic": "all", "signals": [{"fact_ref": "medications", "op": "contains", "value": "clopidogrel"}]},
            "required_facts": ["medications"],
            "source_refs": [
                ref(
                    source_id="ppi_consensus_structured_sample_v1",
                    record_id="ppi_clopidogrel_interaction_support",
                    owner_type="recommendation",
                    section="PPI interaction considerations",
                    paragraph_id="r1",
                    quote_text="For patients receiving clopidogrel, selection of a PPI with lower CYP2C19 inhibition may be considered when gastroprotection is needed.",
                    source_type="prestructured_consensus_sample",
                )
            ],
            "proposed_outlets": ["structured_rag", "checklist_candidate"],
            "max_execution_class": "support_only",
            "evidence_grade": "consensus_fixture",
            "alert_level": "medium",
        },
        {
            "source_id": "ppi_consensus_structured_sample_v1",
            "record_id": "ppi_gastroprotection_bleeding_history",
            "item_type": "conditional_indication",
            "claim_text": "A history of upper gastrointestinal bleeding is a risk factor that may support gastroprotection when antithrombotic therapy is used.",
            "subject": {"drug_ids": ["ppi", "antithrombotic"], "condition_ids": ["upper_gi_bleeding_history"], "population_ids": [], "free_text_terms": []},
            "normalized_payload": {"risk_factor": "upper_gi_bleeding_history", "intervention": "gastroprotection"},
            "condition_expression": {
                "logic": "all",
                "signals": [
                    {"fact_ref": "history.upper_gi_bleeding", "op": "is_true"},
                    {"fact_ref": "medications", "op": "contains_class", "value": "antithrombotic"},
                ],
            },
            "required_facts": ["history.upper_gi_bleeding", "medications"],
            "source_refs": [
                ref(
                    source_id="ppi_consensus_structured_sample_v1",
                    record_id="ppi_gastroprotection_bleeding_history",
                    owner_type="conditional_indication",
                    section="Gastroprotection risk factors",
                    paragraph_id="r2",
                    quote_text="Previous upper gastrointestinal bleeding is listed as a major risk factor when assessing the need for gastroprotection during antithrombotic therapy.",
                    source_type="prestructured_consensus_sample",
                )
            ],
            "proposed_outlets": ["structured_rag", "checklist_candidate", "gap_required_facts"],
            "max_execution_class": "support_only",
            "evidence_grade": "consensus_fixture",
            "alert_level": "medium",
        },
        {
            "source_id": "ppi_consensus_structured_sample_v1",
            "record_id": "ppi_bibliography_only_screening",
            "item_type": "evidence_summary",
            "claim_text": "A screening model was cited but the available text is bibliography-only and should not be treated as direct evidence.",
            "subject": {"drug_ids": ["ppi"], "condition_ids": [], "population_ids": [], "free_text_terms": ["screening model"]},
            "normalized_payload": {"quality_flag": "bibliography_only"},
            "condition_expression": {},
            "required_facts": [],
            "source_refs": [
                ref(
                    source_id="ppi_consensus_structured_sample_v1",
                    record_id="ppi_bibliography_only_screening",
                    owner_type="evidence_summary",
                    section="References",
                    paragraph_id="r3",
                    quote_text="Gastroenterology 2017;152:706-715. doi:10.1053/j.gastro.2016.11.012.",
                    source_type="bibliography",
                    retrieval_score=0.2,
                )
            ],
            "proposed_outlets": ["needs_human_review"],
            "max_execution_class": "support_only",
            "evidence_grade": "bibliography_only",
            "alert_level": "info",
            "quality_flags": ["bibliography_only"],
        },
        {
            "source_id": "local_policy_synthetic_v1",
            "record_id": "policy_second_line_failure_required",
            "item_type": "policy_constraint",
            "claim_text": "Long-course proton pump inhibitor therapy for non-erosive dyspepsia requires documented failure of first-line antacid therapy.",
            "subject": {"drug_ids": ["ppi"], "condition_ids": ["non_erosive_dyspepsia"], "population_ids": [], "free_text_terms": ["second-line therapy"]},
            "normalized_payload": {"constraint_type": "second_line_after_failure", "first_line": "antacid", "target": "long_course_ppi"},
            "condition_expression": {"logic": "all", "signals": [{"fact_ref": "prior_treatment_failure", "op": "is_true"}]},
            "required_facts": ["prior_treatment_failure"],
            "source_refs": [
                ref(
                    source_id="local_policy_synthetic_v1",
                    record_id="policy_second_line_failure_required",
                    owner_type="policy_constraint",
                    section="Restricted Use",
                    paragraph_id="p1",
                    quote_text="Hospital formulary requires documented failure of first-line antacid therapy before initiating long-course proton pump inhibitor therapy for non-erosive dyspepsia.",
                )
            ],
            "proposed_outlets": ["checklist_candidate", "gap_required_facts", "structured_rag"],
            "max_execution_class": "support_only",
            "evidence_grade": "policy_fixture",
            "alert_level": "medium",
        },
        {
            "source_id": "local_policy_synthetic_v1",
            "record_id": "policy_renal_review_required",
            "item_type": "policy_constraint",
            "claim_text": "High-dose acid suppression lasting more than eight weeks should have a recent renal function review documented.",
            "subject": {"drug_ids": ["ppi"], "condition_ids": [], "population_ids": [], "free_text_terms": ["renal function review"]},
            "normalized_payload": {"constraint_type": "requires_recent_lab_review", "lab_domain": "renal_function", "duration_threshold": "8 weeks"},
            "condition_expression": {
                "logic": "all",
                "signals": [
                    {"fact_ref": "duration", "op": "gt", "value": "8 weeks"},
                    {"fact_ref": "labs.renal_function_recent", "op": "is_true"},
                ],
            },
            "required_facts": ["duration", "labs.renal_function_recent"],
            "source_refs": [
                ref(
                    source_id="local_policy_synthetic_v1",
                    record_id="policy_renal_review_required",
                    owner_type="policy_constraint",
                    section="Renal Safety Check",
                    paragraph_id="p2",
                    quote_text="Before high-dose acid suppression lasting more than eight weeks, the prescriber should document a recent renal function review.",
                )
            ],
            "proposed_outlets": ["gap_required_facts", "checklist_candidate"],
            "max_execution_class": "support_only",
            "evidence_grade": "policy_fixture",
            "alert_level": "medium",
        },
        {
            "source_id": "local_policy_synthetic_v1",
            "record_id": "policy_second_line_definition",
            "item_type": "definition",
            "claim_text": "Second-line therapy means treatment used after a documented inadequate response or intolerance to first-line therapy.",
            "subject": {"drug_ids": [], "condition_ids": [], "population_ids": [], "free_text_terms": ["second-line therapy"]},
            "normalized_payload": {"term": "second-line therapy"},
            "condition_expression": {},
            "required_facts": [],
            "source_refs": [
                ref(
                    source_id="local_policy_synthetic_v1",
                    record_id="policy_second_line_definition",
                    owner_type="definition",
                    section="Definitions",
                    paragraph_id="p3",
                    quote_text="Second-line therapy means treatment used after a documented inadequate response or intolerance to first-line therapy.",
                )
            ],
            "proposed_outlets": ["source_rag_only", "structured_rag"],
            "max_execution_class": "support_only",
            "evidence_grade": "policy_fixture",
            "alert_level": "info",
        },
    ]
    return {
        "schema_version": "document_distillation_draft/v1",
        "distillation_status": DISTILLATION_STATUS,
        "distillation_quality": DISTILLATION_QUALITY,
        "distillation_pipeline_run": False,
        "drafts": drafts,
    }


def build_document_profiles(sources: list[dict[str, Any]]) -> dict[str, Any]:
    profile_map = {
        "drug_label_synthetic_v1": {
            "structure": {"has_tables": True, "has_sections": True, "has_page_anchors": False, "has_stable_entry_ids": True},
            "expected_item_types": ["dose", "ddi", "admin", "definition"],
            "default_outlets": ["validator_candidate", "structured_rag"],
            "validator_candidate_policy": "allowed",
        },
        "ppi_consensus_structured_sample_v1": {
            "structure": {"has_tables": False, "has_sections": True, "has_page_anchors": False, "has_stable_entry_ids": True},
            "expected_item_types": ["recommendation", "conditional_indication", "evidence_summary"],
            "default_outlets": ["structured_rag", "checklist_candidate", "needs_human_review"],
            "validator_candidate_policy": "selective",
        },
        "local_policy_synthetic_v1": {
            "structure": {"has_tables": False, "has_sections": True, "has_page_anchors": False, "has_stable_entry_ids": True},
            "expected_item_types": ["policy_constraint", "definition"],
            "default_outlets": ["checklist_candidate", "gap_required_facts", "structured_rag"],
            "validator_candidate_policy": "selective",
        },
    }
    profiles: list[dict[str, Any]] = []
    for source in sources:
        data = dict(profile_map[source["source_id"]])
        profiles.append(
            {
                "source_id": source["source_id"],
                "source_doc_type": source["source_doc_type"],
                "source_kind": source["source_kind"],
                **data,
                "ingestion_quality_status": INGESTION_STATUS,
                "distillation_status": DISTILLATION_STATUS,
                "distillation_quality": DISTILLATION_QUALITY,
            }
        )
    return {"schema_version": "document_profile/v1", "profiles": profiles}


def build_capsules(drafts_payload: dict[str, Any]) -> dict[str, Any]:
    capsules: list[dict[str, Any]] = []
    seen: set[str] = set()
    for draft in drafts_payload["drafts"]:
        for ref in draft.get("source_refs") or []:
            capsule_id = canonical_hash(
                {
                    "source_id": draft["source_id"],
                    "record_id": draft["record_id"],
                    "paragraph_id": ref["paragraph_id"],
                    "quote_hash": ref["quote_hash"],
                }
            )
            if capsule_id in seen:
                continue
            seen.add(capsule_id)
            capsules.append(
                {
                    "capsule_id": capsule_id,
                    "source_id": draft["source_id"],
                    "source_doc_type": ref["source_doc_type"],
                    "source_title": ref["doc_title"],
                    "section": ref["section"],
                    "page_no": ref["page_no"],
                    "paragraph_id": ref["paragraph_id"],
                    "source_chunk_id": ref["source_chunk_id"],
                    "quote_text": ref["quote_text"],
                    "quote_hash": ref["quote_hash"],
                    "owner_type": ref["owner_type"],
                    "owner_id": ref["owner_id"],
                    "source_type": ref["source_type"],
                    "retrieval_score": ref["retrieval_score"],
                    "evidence_grade": draft.get("evidence_grade") or "fixture",
                    "review_status": "pending",
                    "extraction_status": "ok",
                    "artifact_status": "draft",
                }
            )
    return {"schema_version": "evidence_capsule_draft/v1", "capsules": capsules}


def build_items(sources: list[dict[str, Any]], drafts_payload: dict[str, Any]) -> dict[str, Any]:
    by_source = _source_map(sources)
    items: list[dict[str, Any]] = []
    for draft in drafts_payload["drafts"]:
        source = by_source[draft["source_id"]]
        stable = canonical_hash(
            {
                "source_authority": source["source_authority"],
                "source_record_id": draft["record_id"],
                "item_type_hint": draft["item_type"],
            }
        )
        item_id = canonical_hash(
            {
                "source_manifest_id": source["source_manifest_id"],
                "stable_item_key": stable,
                "artifact": "v3b0",
            }
        )
        items.append(
            {
                "item_id": item_id,
                "stable_item_key": stable,
                "source_id": source["source_id"],
                "source_doc_id": source["source_id"],
                "source_doc_type": source["source_doc_type"],
                "source_authority": source["source_authority"],
                "source_manifest_id": source["source_manifest_id"],
                "source_record_id": draft["record_id"],
                "identity_quality": "source_record_id",
                "item_type": draft["item_type"],
                "subject": draft["subject"],
                "claim_text": draft["claim_text"],
                "normalized_payload": draft["normalized_payload"],
                "condition_expression": draft["condition_expression"],
                "required_facts": draft["required_facts"],
                "source_refs": draft["source_refs"],
                "source_refs_hash": canonical_hash(draft["source_refs"]),
                "item_hash": canonical_hash(
                    {
                        "item_type": draft["item_type"],
                        "subject": draft["subject"],
                        "claim_text": draft["claim_text"],
                        "normalized_payload": draft["normalized_payload"],
                        "condition_expression": draft["condition_expression"],
                        "required_facts": draft["required_facts"],
                        "source_refs": draft["source_refs"],
                    }
                ),
                "max_execution_class": draft["max_execution_class"],
                "usage_tags": list(draft["proposed_outlets"]),
                "artifact_status": "draft",
                "review_status": "pending",
                "quality_flags": draft.get("quality_flags", []),
            }
        )
    return {"schema_version": "knowledge_item_draft/v1", "items": items}


def build_routes(items_payload: dict[str, Any]) -> dict[str, Any]:
    routes: list[dict[str, Any]] = []
    for item in items_payload["items"]:
        selected: list[str]
        blocked: list[dict[str, Any]] = []
        hard = False
        if item["item_type"] in {"ddi", "dose"} and item["max_execution_class"] == "executable":
            selected = ["validator_candidate", "structured_rag"]
            hard = True
            blocked.append({"lane": "source_rag_only", "reason": "more_specific_structured_projection_available"})
        elif "bibliography_only" in item.get("quality_flags", []):
            selected = ["needs_human_review"]
            blocked.append({"lane": "structured_rag", "reason": "bibliography_only_quote"})
            blocked.append({"lane": "validator_candidate", "reason": "bibliography_only_quote"})
        elif item["item_type"] == "policy_constraint" and item["required_facts"]:
            selected = ["checklist_candidate", "gap_required_facts", "structured_rag"]
            blocked.append(
                {
                    "lane": "validator_candidate",
                    "reason": "missing_runtime_fact",
                    "missing_facts": item["required_facts"],
                }
            )
        elif item["item_type"] in {"recommendation", "conditional_indication"}:
            selected = ["structured_rag", "checklist_candidate"]
            missing = [fact for fact in item["required_facts"] if "." in fact]
            if missing:
                selected.append("gap_required_facts")
                blocked.append({"lane": "validator_candidate", "reason": "missing_runtime_fact", "missing_facts": missing})
            else:
                blocked.append({"lane": "validator_candidate", "reason": "not_closed_deterministic_rule"})
        elif item["item_type"] == "definition":
            selected = ["source_rag_only", "structured_rag"]
            blocked.append({"lane": "validator_candidate", "reason": "definition_not_rule"})
        else:
            selected = ["gap_capability"]
            blocked.append({"lane": "validator_candidate", "reason": "no_registered_capability"})

        routes.append(
            {
                "item_id": item["item_id"],
                "source_id": item["source_id"],
                "item_type": item["item_type"],
                "selected_lanes": selected,
                "blocked_lanes": blocked,
                "hard_finding_allowed": hard,
            }
        )
    return {"schema_version": "knowledge_usage_routing_report/v1", "routes": routes}


def render_skill_usage_contract() -> str:
    return """# v3b-0 Skill Usage Contract

Status: target contract only. This is not runtime implementation.

## Knowledge Needs Declaration

```json
{
  "skill_id": "sample_medication_review",
  "knowledge_needs": [
    {
      "purpose": "acid_suppression_review",
      "subjects": ["ppi", "drug_label", "gastroprotection", "local_policy"],
      "allowed_outlets": ["validator", "structured_rag", "source_rag", "checklist"],
      "available_facts": ["medications", "dose", "route", "frequency"],
      "hard_finding_requires": ["published_validator_asset"]
    }
  ]
}
```

## Payloads

- Validator assets: closed, signed, published assets only. These may support hard findings.
- Structured knowledge RAG: reviewed knowledge item drafts or future approved support items. These provide context, not hard findings.
- Source RAG: original source passages or evidence tokens. These ground answers but do not make hard findings by themselves.
- Checklist/candidate: prompts to inspect missing facts or uncertain applicability.
- Gap: explicit missing fact or missing capability.

## Current Runtime Gap

The existing evidence-token KB examples (`search-kb-evidence-token-demo-v1` and
`authoring-trial-drug-label-kb-qa-v1`) demonstrate KB search and platform-owned
evidence expansion. They do not implement structured knowledge RAG or a
`knowledge_needs` resolver.

The current PPI deterministic engine does not cleanly present all
checklist/candidate/insufficient_info lanes. v3b-2 must implement that result
surface before these lanes can be shown as first-class runtime outputs.

## Hard Finding Rule

RAG, checklist, candidate, and reasoning context cannot produce a hard finding.
Hard findings require a published validator asset and evidence binding.
"""


def render_gap_report(routes_payload: dict[str, Any]) -> str:
    missing_fact_routes = [
        route
        for route in routes_payload["routes"]
        if "gap_required_facts" in route.get("selected_lanes", [])
    ]
    return f"""# v3b-0 Gap Report

## Missing Source Rights

No real licensed source is used. All v3b-0 sources are fixtures or pre-structured internal samples.

## Missing Ingestion Coverage

`ingestion_quality_status`: `{INGESTION_STATUS}`

Raw PDF/table ingestion is not proven in v3b-0.

## Missing Distillation Coverage

`distillation_status`: `{DISTILLATION_STATUS}`
`distillation_quality`: `{DISTILLATION_QUALITY}`
`distillation_pipeline_run`: `false`

The artifact pack uses hand-authored drafts to validate contract shape and routing behavior. It does not prove real narrative/source text to knowledge item extraction.

## Missing Source Refs

No v3b-0 accepted item is missing a fixture source ref. Bibliography-only evidence is routed to human review.

## Missing Runtime Facts

{len(missing_fact_routes)} routes require facts not guaranteed by the current sample skill contract.

## Missing Capability / Projection

- No structured knowledge RAG projection exists yet.
- No `knowledge_needs` resolver exists yet.
- No generic multi-document adapter exists yet.

## Missing Result Surface Support

Checklist, candidate, gap, and explicit insufficient-info lanes need v3b-2 runtime result-surface work before production use.
"""


def render_ingestion_quality_report() -> str:
    return f"""# v3b-0 Ingestion Quality Report

status: {INGESTION_STATUS}
raw_pdf_tested: false
table_extraction_tested: false
page_anchor_quality: not_tested
quote_reconstruction_quality: not_tested
source_locator_stability: not_tested
next_gate: ingestion-0 or v3b-1 real PDF/table spike

This run uses fixtures and one pre-structured PPI sample. It does not prove raw
PDF parsing, OCR, table extraction, page anchoring, or locator stability.
"""


def render_closeout(
    sources: list[dict[str, Any]],
    drafts_payload: dict[str, Any],
    routes_payload: dict[str, Any],
) -> str:
    source_type_counts = Counter(source["source_doc_type"] for source in sources)
    item_type_counts = Counter(draft["item_type"] for draft in drafts_payload["drafts"])
    lane_counts = Counter(lane for route in routes_payload["routes"] for lane in route["selected_lanes"])
    ppi_count = sum(1 for source in sources if "ppi" in source["source_id"])

    return f"""# v3b-0 Closeout

## Scope

This run is artifact-first and fixture-driven. It does not write DB rows, patch source JSON, publish rules, bind skills, or index RAG documents.

## Source Families

```json
{json.dumps(dict(source_type_counts), ensure_ascii=False, indent=2, sort_keys=True)}
```

PPI sample count: `{ppi_count}`

S1 and S3 are synthetic fixtures. S2 is a pre-structured PPI JSON sample. This proves contract and routing shape only, not real multi-document distillation quality.

## Item Counts

```json
{json.dumps(dict(item_type_counts), ensure_ascii=False, indent=2, sort_keys=True)}
```

## Routing Lane Counts

```json
{json.dumps(dict(lane_counts), ensure_ascii=False, indent=2, sort_keys=True)}
```

## Coverage Status

ingestion_status: {INGESTION_STATUS}
distillation_status: {DISTILLATION_STATUS}
distillation_quality: {DISTILLATION_QUALITY}
distillation_pipeline_run: false

The three-sample run proves contract/routing shape, not real multi-document distillation quality.

## Side Effects

db_writes=false
source_json_modified=false
rule_assets_written=0
rule_collections_written=0

## Next Recommended Phase

Choose one after review:

- `ingestion-0` if real PDF/table extraction is the biggest uncertainty.
- `distillation-0` if real narrative-to-item extraction is the biggest uncertainty.
- `v3b-1` if structured RAG projection is the next highest value.
"""


def build_source_manifest(sources: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": "document_distillation_v3b0_source_manifest/v1",
        "sources": sources,
    }


def build_all_artifacts(root: Path = ROOT, fixture_dir: Path = FIXTURE_DIR, out_dir: Path = OUT_DIR) -> dict[str, Any]:
    fixture_paths = write_fixtures(fixture_dir)
    sources = build_sources(fixture_paths)
    source_manifest = build_source_manifest(sources)
    profiles = build_document_profiles(sources)
    drafts = build_drafts(sources)
    capsules = build_capsules(drafts)
    items = build_items(sources, drafts)
    routes = build_routes(items)

    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(out_dir / "source_manifest.json", source_manifest)
    write_json(out_dir / "document_profiles.json", profiles)
    write_json(out_dir / "distillation_drafts.json", drafts)
    write_json(out_dir / "evidence_capsule_drafts.json", capsules)
    write_json(out_dir / "knowledge_item_drafts.json", items)
    write_json(out_dir / "usage_routing_report.json", routes)
    (out_dir / "skill_usage_contract.md").write_text(render_skill_usage_contract(), encoding="utf-8")
    (out_dir / "gap_report.md").write_text(render_gap_report(routes), encoding="utf-8")
    (out_dir / "ingestion_quality_report.md").write_text(render_ingestion_quality_report(), encoding="utf-8")
    (out_dir / "closeout.md").write_text(render_closeout(sources, drafts, routes), encoding="utf-8")

    validate_artifact_pack(out_dir)
    return {
        "out_dir": str(out_dir),
        "source_count": len(sources),
        "draft_count": len(drafts["drafts"]),
        "item_count": len(items["items"]),
        "route_count": len(routes["routes"]),
    }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_artifact_pack(out_dir: Path = OUT_DIR) -> None:
    required = [
        "source_manifest.json",
        "document_profiles.json",
        "distillation_drafts.json",
        "evidence_capsule_drafts.json",
        "knowledge_item_drafts.json",
        "usage_routing_report.json",
        "skill_usage_contract.md",
        "gap_report.md",
        "ingestion_quality_report.md",
        "closeout.md",
    ]
    for filename in required:
        if not (out_dir / filename).exists():
            raise AssertionError(f"missing artifact: {filename}")

    manifest = _load_json(out_dir / "source_manifest.json")
    profiles = _load_json(out_dir / "document_profiles.json")
    drafts = _load_json(out_dir / "distillation_drafts.json")
    capsules = _load_json(out_dir / "evidence_capsule_drafts.json")
    items = _load_json(out_dir / "knowledge_item_drafts.json")
    routes = _load_json(out_dir / "usage_routing_report.json")
    closeout = (out_dir / "closeout.md").read_text(encoding="utf-8")
    ingestion_report = (out_dir / "ingestion_quality_report.md").read_text(encoding="utf-8")
    gap_report = (out_dir / "gap_report.md").read_text(encoding="utf-8")

    sources = manifest["sources"]
    if len(sources) != 3:
        raise AssertionError("v3b-0 must contain exactly three source families")
    if sum(1 for source in sources if "ppi" in source["source_id"]) > 1:
        raise AssertionError("PPI source count must be <= 1")
    if any(source.get("contains_phi") for source in sources):
        raise AssertionError("PHI sources are not allowed")
    if any(source.get("license_status") == "unknown_blocked" for source in sources):
        raise AssertionError("unknown source license must block v3b-0")
    if any(source.get("ingestion_coverage") != INGESTION_STATUS for source in sources):
        raise AssertionError("fixture sources must not claim real ingestion coverage")

    for profile in profiles["profiles"]:
        if profile.get("ingestion_quality_status") != INGESTION_STATUS:
            raise AssertionError("profile ingestion quality must be fixture-only not proven")
        if profile.get("distillation_status") != DISTILLATION_STATUS:
            raise AssertionError("profile distillation status missing")
        if profile.get("distillation_quality") != DISTILLATION_QUALITY:
            raise AssertionError("profile distillation quality missing")

    if drafts.get("distillation_status") != DISTILLATION_STATUS:
        raise AssertionError("distillation draft status missing")
    if drafts.get("distillation_quality") != DISTILLATION_QUALITY:
        raise AssertionError("distillation draft quality missing")
    if drafts.get("distillation_pipeline_run") is not False:
        raise AssertionError("v3b-0 must not claim a real distillation pipeline run")
    if len(drafts["drafts"]) < 8:
        raise AssertionError("v3b-0 requires at least 8 draft items")

    draft_by_key = {(draft["source_id"], draft["record_id"]): draft for draft in drafts["drafts"]}
    item_types = {draft["item_type"] for draft in drafts["drafts"]}
    if "policy_constraint" not in item_types:
        raise AssertionError("policy_constraint sample missing")
    if not ({"ddi", "dose"} & item_types):
        raise AssertionError("validator-candidate DDI/dose sample missing")
    if not ({"conditional_indication", "recommendation"} & item_types):
        raise AssertionError("guideline/consensus support sample missing")

    for capsule in capsules["capsules"]:
        if capsule["quote_hash"] != quote_hash(capsule["quote_text"]):
            raise AssertionError(f"bad quote hash for capsule {capsule['capsule_id']}")
        key = (capsule["source_id"], capsule["owner_id"])
        if key not in draft_by_key:
            raise AssertionError("capsule owner does not map to a draft")

    stable_keys = [item["stable_item_key"] for item in items["items"]]
    if len(stable_keys) != len(set(stable_keys)):
        raise AssertionError("stable item keys must be unique")
    if any(item["review_status"] != "pending" for item in items["items"]):
        raise AssertionError("v3b-0 items must remain pending")
    if any(item.get("artifact_status") != "draft" for item in items["items"]):
        raise AssertionError("v3b-0 items must remain draft artifacts")
    if any(item["review_status"] == "draft" for item in items["items"]):
        raise AssertionError("review_status=draft is not DB-compatible")
    for item in items["items"]:
        if item["source_refs_hash"] != canonical_hash(item["source_refs"]):
            raise AssertionError(f"bad source_refs_hash for item {item['item_id']}")
        if item["max_execution_class"] == "support_only":
            route = next(route for route in routes["routes"] if route["item_id"] == item["item_id"])
            if route.get("hard_finding_allowed"):
                raise AssertionError("support_only item leaked hard_finding_allowed=true")

    route_item_ids = {route["item_id"] for route in routes["routes"]}
    item_ids = {item["item_id"] for item in items["items"]}
    if route_item_ids != item_ids:
        raise AssertionError("every item must have exactly one route")
    selected_lanes = {lane for route in routes["routes"] for lane in route["selected_lanes"]}
    for lane in ("validator_candidate", "structured_rag", "checklist_candidate", "gap_required_facts", "needs_human_review"):
        if lane not in selected_lanes:
            raise AssertionError(f"required route lane missing: {lane}")
    for route in routes["routes"]:
        if route.get("hard_finding_allowed") and "validator_candidate" not in route["selected_lanes"]:
            raise AssertionError("hard_finding_allowed requires validator_candidate lane")

    if "fixture_only_not_proven" not in ingestion_report:
        raise AssertionError("ingestion report must be fixture_only_not_proven")
    if "distillation_status" not in gap_report or DISTILLATION_QUALITY not in gap_report:
        raise AssertionError("gap report must include distillation coverage")
    if "distillation pipeline proven" in closeout.lower():
        raise AssertionError("closeout must not claim distillation pipeline proven")
    for text in (
        "db_writes=false",
        "source_json_modified=false",
        "rule_assets_written=0",
        f"distillation_status: {DISTILLATION_STATUS}",
        f"distillation_quality: {DISTILLATION_QUALITY}",
        "not real multi-document distillation quality",
    ):
        if text not in closeout:
            raise AssertionError(f"closeout missing required statement: {text}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate v3b-0 document distillation artifact pack.")
    parser.add_argument("--fixture-dir", type=Path, default=FIXTURE_DIR)
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()

    if args.validate_only:
        validate_artifact_pack(args.out_dir)
        return 0
    summary = build_all_artifacts(ROOT, args.fixture_dir, args.out_dir)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
