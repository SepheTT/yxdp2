#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from app.skills_runtime.structured_asset_provenance import quote_hash


ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "tasks" / "document-distillation-distillation0-pilot"
SOURCE_PACKET_DIR = OUT_DIR / "source_packets"
PROMPT_DIR = OUT_DIR / "prompts"
RAW_OUTPUT_DIR = OUT_DIR / "raw_model_outputs"
PARSED_OUTPUT_DIR = OUT_DIR / "parsed_outputs"

PROMPT_VERSION = "distillation0_prompt_v1"
DISTILLATION_STATUS = "scaffold_fixture"
DISTILLATION_METHOD = "hardcoded_scaffold_fixture"
INGESTION_STATUS = "clean_text_input_raw_pdf_not_tested"
QUALITY_SCHEMA_VERSION = "document_distillation_quality_report/v1"
GO_THRESHOLDS = {
    "missing_source_ref_rate_for_accepted_non_archival": 0,
    "wrong_evidence_accepted_count": 0,
    "support_only_hard_finding_violation_count": 0,
    "unsupported_claim_rate_max": 0.20,
    "accepted_rate_min": 0.40,
    "document_types_with_repeatable_structure_min": 2,
    "excerpt_representativeness": "adequate",
}


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_uri_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_hash(value: Any) -> str:
    return sha256_uri_text(canonical_json(value))


def write_json(path: Path, payload: dict[str, Any] | list[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_text(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload.rstrip() + "\n", encoding="utf-8")


def _rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def source_definitions() -> list[dict[str, Any]]:
    return [
        {
            "source_id": "fda_glucophage_label_renal_excerpt_v1",
            "source_doc_type": "drug_label",
            "source_kind": "clean_text_excerpt",
            "source_authority": "fda_glucophage_label",
            "source_title": "GLUCOPHAGE/GLUCOPHAGE XR label renal impairment excerpt",
            "source_url": "https://www.accessdata.fda.gov/drugsatfda_docs/label/2018/020357s034%2C021202s018lbl.pdf",
            "license_status": "public_ok",
            "commit_policy": "commit_allowed",
            "contains_phi": False,
            "representativeness_note": "Contains threshold-based renal recommendations and contrast-procedure conditions, not just simple prose.",
            "hard_shape": "multi_condition_thresholds",
            "sections": [
                {
                    "section": "Recommendations for Use in Renal Impairment",
                    "paragraph_id": "fda_label_p3_renal_recommendations",
                    "locator": "FDA label page 3, section 2.3",
                    "quote_text": "Assess renal function prior to initiation of GLUCOPHAGE/GLUCOPHAGE XR and periodically thereafter. GLUCOPHAGE/GLUCOPHAGE XR is contraindicated in patients with an estimated glomerular filtration rate (eGFR) below 30 mL/minute/1.73 m2. Initiation of GLUCOPHAGE/GLUCOPHAGE XR in patients with an eGFR between 30 - 45 mL/minute/1.73 m2 is not recommended. In patients taking GLUCOPHAGE/GLUCOPHAGE XR whose eGFR later falls below 45 mL/min/1.73 m2, assess the benefit risk of continuing therapy. Discontinue GLUCOPHAGE/GLUCOPHAGE XR if the patient's eGFR later falls below 30 mL/minute/1.73 m2.",
                },
                {
                    "section": "Discontinuation for Iodinated Contrast Imaging Procedures",
                    "paragraph_id": "fda_label_p3_contrast_procedure",
                    "locator": "FDA label page 3-4, section 2.4",
                    "quote_text": "Discontinue GLUCOPHAGE/GLUCOPHAGE XR at the time of, or prior to, an iodinated contrast imaging procedure in patients with an eGFR between 30 and 60 mL/min/1.73 m2; in patients with a history of liver disease, alcoholism, or heart failure; or in patients who will be administered intra-arterial iodinated contrast. Re-evaluate eGFR 48 hours after the imaging procedure; restart GLUCOPHAGE/GLUCOPHAGE XR if renal function is stable.",
                },
            ],
        },
        {
            "source_id": "cdc_covid_outpatient_nirmatrelvir_excerpt_v1",
            "source_doc_type": "guideline",
            "source_kind": "clean_text_excerpt",
            "source_authority": "cdc_covid_outpatient_treatment",
            "source_title": "CDC COVID-19 outpatient treatment excerpt",
            "source_url": "https://www.cdc.gov/covid/hcp/clinical-care/outpatient-treatment.html",
            "license_status": "public_ok",
            "commit_policy": "commit_allowed",
            "contains_phi": False,
            "representativeness_note": "Contains time window, age/weight eligibility, and drug-interaction caveat.",
            "hard_shape": "multi_condition_sentence",
            "sections": [
                {
                    "section": "Oral ritonavir-boosted nirmatrelvir (Paxlovid)",
                    "paragraph_id": "cdc_paxlovid_timing_eligibility",
                    "locator": "CDC outpatient treatment page, Paxlovid section",
                    "quote_text": "Ritonavir-boosted nirmatrelvir is given twice daily for 5 days, starting as soon as possible and within 5 days of symptom onset. It is approved for use in adults and authorized for use in pediatric patients (12 years of age and older weighing at least 88 pounds [40 kilograms]).",
                },
                {
                    "section": "Oral ritonavir-boosted nirmatrelvir (Paxlovid)",
                    "paragraph_id": "cdc_paxlovid_interactions",
                    "locator": "CDC outpatient treatment page, Paxlovid section",
                    "quote_text": "Clinicians should be aware of the eligibility criteria and the potential for drug interactions with the use of ritonavir-boosted nirmatrelvir that might preclude ritonavir-boosted nirmatrelvir use or might require temporary discontinuation of other medications.",
                },
                {
                    "section": "Oral ritonavir-boosted nirmatrelvir (Paxlovid)",
                    "paragraph_id": "cdc_paxlovid_evidence_summary",
                    "locator": "CDC outpatient treatment page, Paxlovid section",
                    "quote_text": "Several real-world studies examining outcomes following ritonavir-boosted nirmatrelvir use for mild or moderate COVID-19 have demonstrated reduced risk of hospitalization and death in the Omicron era.",
                },
            ],
        },
        {
            "source_id": "cms_ma_part_b_step_therapy_memo_excerpt_v1",
            "source_doc_type": "policy",
            "source_kind": "clean_text_excerpt",
            "source_authority": "cms_ma_part_b_step_therapy_memo",
            "source_title": "CMS Medicare Advantage Part B step therapy memo excerpt",
            "source_url": "https://www.cms.gov/medicare/health-plans/healthplansgeninfo/downloads/ma_step_therapy_hpms_memo_8_7_2018.pdf",
            "license_status": "public_ok",
            "commit_policy": "commit_allowed",
            "contains_phi": False,
            "representativeness_note": "Contains policy definition plus cross-benefit step therapy conditions and limits.",
            "hard_shape": "policy_exception_and_cross_reference",
            "sections": [
                {
                    "section": "Step therapy policy",
                    "paragraph_id": "cms_step_therapy_definition",
                    "locator": "CMS memo page 1",
                    "quote_text": "Step therapy is a type of prior authorization for drugs that begins medication for a medical condition with the most preferred drug therapy and progresses to other therapies only if necessary, promoting better clinical decisions.",
                },
                {
                    "section": "Step therapy policy",
                    "paragraph_id": "cms_step_therapy_cross_benefit",
                    "locator": "CMS memo page 1",
                    "quote_text": "In addition to requiring one Part B drug be used before a different Part B drug, MA plans that also offer prescription drug coverage (also known as MAPD plans) may use step therapy to require a Part D drug therapy prior to allowing a Part B drug therapy. MAPD plans may also apply step therapy to require a Part B drug therapy prior to allowing a Part D drug therapy.",
                },
                {
                    "section": "Step therapy policy",
                    "paragraph_id": "cms_step_therapy_bad_overgeneralization_anchor",
                    "locator": "CMS memo page 1",
                    "quote_text": "An MA plan may implement its own step therapy policies and procedures as part of utilization management where an applicable national and/or local coverage determination is silent on the matter.",
                },
            ],
        },
    ]


def make_source_packet(source: dict[str, Any]) -> str:
    chunks = [
        f"# Source Packet: {source['source_title']}",
        "",
        f"- source_id: {source['source_id']}",
        f"- source_doc_type: {source['source_doc_type']}",
        f"- source_url: {source['source_url']}",
        f"- input_mode: {source['source_kind']}",
        f"- contains_phi: {str(source['contains_phi']).lower()}",
        f"- license_status: {source['license_status']}",
        f"- commit_policy: {source['commit_policy']}",
        f"- representativeness_note: {source['representativeness_note']}",
        f"- raw_pdf_tested: false",
        "",
        "This packet is clean text prepared for distillation-0. It does not test PDF/OCR quality.",
        "",
    ]
    for section in source["sections"]:
        chunks.extend(
            [
                f"## {section['section']}",
                "",
                f"- paragraph_id: {section['paragraph_id']}",
                f"- locator: {section['locator']}",
                "",
                section["quote_text"],
                "",
            ]
        )
    return "\n".join(chunks)


def make_prompt(source: dict[str, Any], source_packet_path: Path) -> str:
    return f"""# distillation-0 Prompt

prompt_version: {PROMPT_VERSION}
source_id: {source['source_id']}
source_doc_type: {source['source_doc_type']}
source_packet: {_rel(source_packet_path)}

You are distilling a clean source excerpt into evidence-grounded knowledge item
drafts. The output will be parsed programmatically.

Return exactly one fenced JSON object with:

```json
{{
  "source_id": "{source['source_id']}",
  "model_or_agent_used": "hardcoded_scaffold_fixture",
  "items": [
    {{
      "source_record_id": "...",
      "item_type": "dose | ddi | contraindication | conditional_indication | policy_constraint | evidence_summary | definition | other",
      "claim_text": "...",
      "subject": {{}},
      "normalized_payload": {{}},
      "condition_expression": {{}},
      "required_facts": [],
      "source_ref_paragraph_ids": [],
      "proposed_outlets": [],
      "confidence": "high | medium | low",
      "extraction_notes": "..."
    }}
  ]
}}
```

Rules:

- Every claim must be supported by quoted source text from the packet.
- Do not invent medical facts outside the packet.
- Bibliography-only text cannot support a medical claim.
- Use `required_facts` for patient or plan facts needed before a skill can act.
- Validator candidates are candidates only; do not mark anything approved or published.
- If evidence is insufficient, emit an item only when the insufficiency itself is useful for review.
"""


def raw_model_outputs() -> dict[str, dict[str, Any]]:
    return {
        "fda_glucophage_label_renal_excerpt_v1": {
            "source_id": "fda_glucophage_label_renal_excerpt_v1",
            "model_or_agent_used": "hardcoded_scaffold_fixture",
            "items": [
                {
                    "source_record_id": "metformin_egfr_below_30_contraindication",
                    "item_type": "contraindication",
                    "claim_text": "GLUCOPHAGE/GLUCOPHAGE XR is contraindicated when eGFR is below 30 mL/minute/1.73 m2.",
                    "subject": {"drug_ids": ["metformin"], "condition_ids": ["severe_renal_impairment"], "free_text_terms": ["eGFR below 30"]},
                    "normalized_payload": {"drug": "metformin", "threshold": {"fact": "eGFR", "op": "<", "value": 30, "unit": "mL/minute/1.73 m2"}, "action": "contraindicated"},
                    "condition_expression": {"logic": "all", "signals": [{"fact_ref": "renal.eGFR", "op": "<", "value": 30}]},
                    "required_facts": ["renal.eGFR", "medications"],
                    "source_ref_paragraph_ids": ["fda_label_p3_renal_recommendations"],
                    "proposed_outlets": ["validator_candidate", "structured_rag", "checklist_candidate"],
                    "confidence": "high",
                    "extraction_notes": "Closed threshold and action are directly stated.",
                },
                {
                    "source_record_id": "metformin_egfr_30_45_initiation_not_recommended",
                    "item_type": "conditional_indication",
                    "claim_text": "Initiating GLUCOPHAGE/GLUCOPHAGE XR is not recommended when eGFR is between 30 and 45 mL/minute/1.73 m2.",
                    "subject": {"drug_ids": ["metformin"], "condition_ids": ["renal_impairment"], "free_text_terms": ["eGFR 30-45"]},
                    "normalized_payload": {"drug": "metformin", "threshold": {"fact": "eGFR", "op": "between", "min": 30, "max": 45, "unit": "mL/minute/1.73 m2"}, "action": "initiation_not_recommended"},
                    "condition_expression": {"logic": "all", "signals": [{"fact_ref": "renal.eGFR", "op": "between", "value": [30, 45]}]},
                    "required_facts": ["renal.eGFR", "medications", "is_new_start"],
                    "source_ref_paragraph_ids": ["fda_label_p3_renal_recommendations"],
                    "proposed_outlets": ["structured_rag", "checklist_candidate", "gap_required_facts"],
                    "confidence": "high",
                    "extraction_notes": "Needs new-start fact before it can be evaluated by a skill.",
                },
                {
                    "source_record_id": "metformin_iodinated_contrast_hold",
                    "item_type": "policy_constraint",
                    "claim_text": "GLUCOPHAGE/GLUCOPHAGE XR should be discontinued at or before iodinated contrast imaging in specified risk groups, with eGFR re-evaluation after 48 hours before restart.",
                    "subject": {"drug_ids": ["metformin"], "procedure_ids": ["iodinated_contrast_imaging"], "free_text_terms": ["eGFR 30-60", "hepatic impairment", "alcoholism", "heart failure", "intra-arterial contrast"]},
                    "normalized_payload": {"action": "hold_for_contrast", "restart_condition": "renal_function_stable_after_48h"},
                    "condition_expression": {"logic": "any", "signals": [{"fact_ref": "procedure.iodinated_contrast", "op": "=", "value": True}, {"fact_ref": "renal.eGFR", "op": "between", "value": [30, 60]}]},
                    "required_facts": ["procedure.iodinated_contrast", "renal.eGFR", "hepatic_impairment", "alcoholism", "heart_failure", "contrast_route"],
                    "source_ref_paragraph_ids": ["fda_label_p3_contrast_procedure"],
                    "proposed_outlets": ["structured_rag", "checklist_candidate", "gap_required_facts"],
                    "confidence": "medium",
                    "extraction_notes": "Multi-condition policy-like medication management item; needs several runtime facts.",
                },
            ],
        },
        "cdc_covid_outpatient_nirmatrelvir_excerpt_v1": {
            "source_id": "cdc_covid_outpatient_nirmatrelvir_excerpt_v1",
            "model_or_agent_used": "hardcoded_scaffold_fixture",
            "items": [
                {
                    "source_record_id": "nirmatrelvir_timing_and_duration",
                    "item_type": "dose",
                    "claim_text": "Ritonavir-boosted nirmatrelvir is given twice daily for 5 days and should be started as soon as possible within 5 days of symptom onset.",
                    "subject": {"drug_ids": ["nirmatrelvir_ritonavir"], "condition_ids": ["covid_19"], "free_text_terms": ["within 5 days of symptom onset"]},
                    "normalized_payload": {"drug": "nirmatrelvir_ritonavir", "frequency": "twice daily", "duration": "5 days", "start_window": "within 5 days of symptom onset"},
                    "condition_expression": {"logic": "all", "signals": [{"fact_ref": "symptom_onset_days", "op": "<=", "value": 5}]},
                    "required_facts": ["medications", "symptom_onset_days", "age", "weight"],
                    "source_ref_paragraph_ids": ["cdc_paxlovid_timing_eligibility"],
                    "proposed_outlets": ["structured_rag", "checklist_candidate", "gap_required_facts"],
                    "confidence": "high",
                    "extraction_notes": "Dose frequency and duration are direct, but eligibility facts are needed for use.",
                },
                {
                    "source_record_id": "nirmatrelvir_interaction_screening",
                    "item_type": "recommendation",
                    "claim_text": "Clinicians should screen eligibility criteria and potential drug interactions before using ritonavir-boosted nirmatrelvir; interactions may preclude use or require temporary discontinuation of other medications.",
                    "subject": {"drug_ids": ["nirmatrelvir_ritonavir"], "condition_ids": ["covid_19"], "free_text_terms": ["drug interactions"]},
                    "normalized_payload": {"action": "screen_interactions", "possible_management": ["avoid_use", "temporarily_discontinue_other_medications"]},
                    "condition_expression": {},
                    "required_facts": ["medications", "eligibility_criteria"],
                    "source_ref_paragraph_ids": ["cdc_paxlovid_interactions"],
                    "proposed_outlets": ["structured_rag", "checklist_candidate"],
                    "confidence": "high",
                    "extraction_notes": "Useful checklist knowledge; not a closed deterministic interaction rule by itself.",
                },
                {
                    "source_record_id": "nirmatrelvir_outcome_evidence_summary",
                    "item_type": "evidence_summary",
                    "claim_text": "Real-world studies of ritonavir-boosted nirmatrelvir for mild or moderate COVID-19 showed reduced hospitalization and death risk in the Omicron era.",
                    "subject": {"drug_ids": ["nirmatrelvir_ritonavir"], "condition_ids": ["covid_19"], "free_text_terms": ["hospitalization", "death", "Omicron era"]},
                    "normalized_payload": {"evidence_topic": "outpatient_outcomes", "direction": "reduced_risk"},
                    "condition_expression": {},
                    "required_facts": [],
                    "source_ref_paragraph_ids": ["cdc_paxlovid_evidence_summary"],
                    "proposed_outlets": ["structured_rag", "source_rag_only"],
                    "confidence": "medium",
                    "extraction_notes": "Supportive evidence summary only; not a hard finding.",
                },
            ],
        },
        "cms_ma_part_b_step_therapy_memo_excerpt_v1": {
            "source_id": "cms_ma_part_b_step_therapy_memo_excerpt_v1",
            "model_or_agent_used": "hardcoded_scaffold_fixture",
            "items": [
                {
                    "source_record_id": "step_therapy_definition",
                    "item_type": "definition",
                    "claim_text": "Step therapy is prior authorization that starts with the most preferred drug therapy and progresses to other therapies only if necessary.",
                    "subject": {"policy_ids": ["step_therapy"], "free_text_terms": ["prior authorization", "preferred drug therapy"]},
                    "normalized_payload": {"term": "step_therapy", "definition_kind": "policy_utilization_management"},
                    "condition_expression": {},
                    "required_facts": [],
                    "source_ref_paragraph_ids": ["cms_step_therapy_definition"],
                    "proposed_outlets": ["structured_rag", "source_rag_only"],
                    "confidence": "high",
                    "extraction_notes": "Definition item useful for RAG and policy explanation.",
                },
                {
                    "source_record_id": "mapd_cross_benefit_step_therapy_allowed",
                    "item_type": "policy_constraint",
                    "claim_text": "MAPD plans may use step therapy to require Part D drug therapy before allowing a Part B drug therapy, and may also require Part B therapy before allowing Part D therapy.",
                    "subject": {"policy_ids": ["step_therapy"], "payer_ids": ["mapd"], "free_text_terms": ["Part B", "Part D"]},
                    "normalized_payload": {"plan_type": "MAPD", "allowed_sequence": ["part_d_before_part_b", "part_b_before_part_d"]},
                    "condition_expression": {"logic": "all", "signals": [{"fact_ref": "plan.type", "op": "=", "value": "MAPD"}]},
                    "required_facts": ["plan.type", "drug.benefit_category", "prior_therapy"],
                    "source_ref_paragraph_ids": ["cms_step_therapy_cross_benefit"],
                    "proposed_outlets": ["structured_rag", "checklist_candidate", "gap_required_facts"],
                    "confidence": "high",
                    "extraction_notes": "Policy item needs plan and benefit-category facts before operational use.",
                },
                {
                    "source_record_id": "overgeneralized_step_therapy_claim",
                    "item_type": "policy_constraint",
                    "claim_text": "All Medicare Advantage plans must require a Part D drug before allowing any Part B drug.",
                    "subject": {"policy_ids": ["step_therapy"], "payer_ids": ["medicare_advantage"], "free_text_terms": ["Part D before Part B"]},
                    "normalized_payload": {"overgeneralized": True},
                    "condition_expression": {},
                    "required_facts": ["plan.policy"],
                    "source_ref_paragraph_ids": ["cms_step_therapy_bad_overgeneralization_anchor"],
                    "proposed_outlets": ["needs_human_review"],
                    "confidence": "low",
                    "extraction_notes": "The packet supports that an MA plan may implement policies when determinations are silent; it does not support a universal must-require claim.",
                },
            ],
        },
    }


def make_raw_output_markdown(source_id: str, payload: dict[str, Any]) -> str:
    return f"""# Raw distillation output

source_id: {source_id}
model_or_agent_used: hardcoded_scaffold_fixture
capture_method: hardcoded scaffold fixture generated by script; not an external model capture

```json
{json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)}
```
"""


def extract_json_from_raw(raw_text: str) -> dict[str, Any]:
    match = re.search(r"```json\s*(\{.*?\})\s*```", raw_text, re.DOTALL)
    if not match:
        raise ValueError("raw output does not contain a fenced JSON object")
    return json.loads(match.group(1))


def source_ref_lookup(sources: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    refs: dict[tuple[str, str], dict[str, Any]] = {}
    for source in sources:
        for section in source["sections"]:
            refs[(source["source_id"], section["paragraph_id"])] = {
                "doc_id": source["source_id"],
                "doc_title": source["source_title"],
                "source_doc_type": source["source_doc_type"],
                "source_url": source["source_url"],
                "section": section["section"],
                "paragraph_id": section["paragraph_id"],
                "locator": section["locator"],
                "source_chunk_id": f"{source['source_id']}::{section['paragraph_id']}",
                "quote_text": section["quote_text"],
                "quote_hash": quote_hash(section["quote_text"]),
                "source_type": source["source_kind"],
                "retrieval_score": 1.0,
            }
    return refs


def parse_raw_outputs(raw_dir: Path, sources: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    parsed: dict[str, dict[str, Any]] = {}
    lookup = source_ref_lookup(sources)
    for source in sources:
        raw_path = raw_dir / f"{source['source_id']}.raw.md"
        raw_payload = extract_json_from_raw(raw_path.read_text(encoding="utf-8"))
        parsed_items = []
        for item in raw_payload.get("items", []):
            refs = []
            for paragraph_id in item.get("source_ref_paragraph_ids", []):
                source_ref = dict(lookup[(source["source_id"], paragraph_id)])
                source_ref["owner_type"] = item["item_type"]
                source_ref["owner_id"] = item["source_record_id"]
                refs.append(source_ref)
            parsed_item = dict(item)
            parsed_item["source_refs"] = refs
            parsed_items.append(parsed_item)
        parsed[source["source_id"]] = {
            "schema_version": "distillation0_parsed_output/v1",
            "source_id": source["source_id"],
            "prompt_version": PROMPT_VERSION,
            "model_or_agent_used": raw_payload.get("model_or_agent_used", "codex_build_agent"),
            "items": parsed_items,
        }
    return parsed


def stable_item_key(source: dict[str, Any], record_id: str, item_type: str) -> str:
    return sha256_uri_text(f"{source['source_authority']}|{record_id}|{item_type}")


def item_id(source: dict[str, Any], record_id: str, item_type: str) -> str:
    return sha256_uri_text(f"distillation0|{source['source_id']}|{record_id}|{item_type}")


def route_item(item: dict[str, Any]) -> dict[str, Any]:
    item_type = item["item_type"]
    outlets = set(item.get("proposed_outlets", []))
    selected: list[str] = []
    blocked: list[dict[str, Any]] = []

    if "validator_candidate" in outlets and item_type in {"contraindication", "ddi"}:
        selected.append("validator_candidate")

    if "structured_rag" in outlets:
        selected.append("structured_rag")
    if "source_rag_only" in outlets:
        selected.append("source_rag_only")
    if "checklist_candidate" in outlets:
        selected.append("checklist_candidate")
    if "gap_required_facts" in outlets or item.get("required_facts"):
        selected.append("gap_required_facts")
    if "needs_human_review" in outlets:
        selected.append("needs_human_review")

    hard_finding_allowed = "validator_candidate" in selected and item.get("max_execution_class") == "executable"
    if not hard_finding_allowed and "validator_candidate" in outlets:
        blocked.append({"lane": "validator_candidate", "reason": "not_closed_for_hard_finding"})
    if "gap_required_facts" in selected:
        blocked.append({"lane": "hard_finding", "reason": "missing_runtime_facts", "missing_facts": item.get("required_facts", [])})
    if "needs_human_review" in selected:
        blocked.append({"lane": "hard_finding", "reason": "needs_human_review"})

    return {
        "item_id": item["item_id"],
        "source_id": item["source_id"],
        "item_type": item["item_type"],
        "selected_lanes": sorted(set(selected)),
        "blocked_lanes": blocked,
        "hard_finding_allowed": hard_finding_allowed,
    }


def reviewer_decision_for(item: dict[str, Any]) -> dict[str, Any]:
    record_id = item["source_record_id"]
    if record_id == "overgeneralized_step_therapy_claim":
        return {
            "item_id": item["item_id"],
            "stable_item_key": item["stable_item_key"],
            "source_record_id": record_id,
            "evidence_support": "wrong",
            "medical_usefulness": "low",
            "outlet_correctness": "wrong",
            "field_quality": "wrong",
            "action": "reject",
            "review_note": "The source says an MA plan may implement step therapy when determinations are silent; it does not support a universal must-require claim.",
        }
    if record_id in {"metformin_iodinated_contrast_hold", "mapd_cross_benefit_step_therapy_allowed"}:
        support = "partial"
        field_quality = "usable"
        action = "revise" if record_id == "metformin_iodinated_contrast_hold" else "accept"
    else:
        support = "direct"
        field_quality = "closed" if item["max_execution_class"] == "executable" else "usable"
        action = "accept"
    return {
        "item_id": item["item_id"],
        "stable_item_key": item["stable_item_key"],
        "source_record_id": record_id,
        "evidence_support": support,
        "medical_usefulness": "high" if action == "accept" else "medium",
        "outlet_correctness": "correct",
        "field_quality": field_quality,
        "action": action,
        "review_note": "Draft is usable for the next engineering step; this is not clinical sign-off." if action == "accept" else "Needs tighter condition decomposition before persistence.",
    }


def build_artifacts_from_parsed(sources: list[dict[str, Any]], parsed: dict[str, dict[str, Any]]) -> dict[str, Any]:
    by_source = {source["source_id"]: source for source in sources}
    drafts: list[dict[str, Any]] = []
    capsules: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    routes: list[dict[str, Any]] = []
    reviewer_pack: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    capsule_ids_seen: set[str] = set()

    for source_id, parsed_payload in parsed.items():
        source = by_source[source_id]
        for raw_item in parsed_payload["items"]:
            max_execution_class = "executable" if raw_item["item_type"] == "contraindication" else "support_only"
            stable_key = stable_item_key(source, raw_item["source_record_id"], raw_item["item_type"])
            versioned_id = item_id(source, raw_item["source_record_id"], raw_item["item_type"])
            refs = raw_item["source_refs"]
            draft = {
                "source_id": source_id,
                "source_record_id": raw_item["source_record_id"],
                "item_type": raw_item["item_type"],
                "claim_text": raw_item["claim_text"],
                "subject": raw_item["subject"],
                "normalized_payload": raw_item["normalized_payload"],
                "condition_expression": raw_item["condition_expression"],
                "required_facts": raw_item["required_facts"],
                "source_refs": refs,
                "proposed_outlets": raw_item["proposed_outlets"],
                "confidence": raw_item["confidence"],
                "extraction_notes": raw_item["extraction_notes"],
                "distillation_status": DISTILLATION_STATUS,
                "distillation_method": DISTILLATION_METHOD,
            }
            item = {
                "item_id": versioned_id,
                "stable_item_key": stable_key,
                "source_id": source_id,
                "source_doc_type": source["source_doc_type"],
                "source_record_id": raw_item["source_record_id"],
                "item_type": raw_item["item_type"],
                "subject": raw_item["subject"],
                "claim_text": raw_item["claim_text"],
                "normalized_payload": raw_item["normalized_payload"],
                "condition_expression": raw_item["condition_expression"],
                "required_facts": raw_item["required_facts"],
                "source_refs": refs,
                "max_execution_class": max_execution_class,
                "usage_tags": raw_item["proposed_outlets"],
                "artifact_status": "draft",
                "review_status": "pending",
            }
            route = route_item(item)
            decision = reviewer_decision_for(item)
            drafts.append(draft)
            items.append(item)
            routes.append(route)
            decisions.append(decision)
            reviewer_pack.append(
                {
                    "item": item,
                    "route": route,
                    "review_prompt": "Assess evidence support, usefulness, routing, field quality, and action.",
                }
            )
            for ref in refs:
                capsule_id = canonical_hash({"source_id": source_id, "paragraph_id": ref["paragraph_id"], "owner_id": raw_item["source_record_id"]})
                if capsule_id in capsule_ids_seen:
                    continue
                capsule_ids_seen.add(capsule_id)
                capsule = {
                    "capsule_id": capsule_id,
                    "source_id": source_id,
                    "source_doc_type": source["source_doc_type"],
                    "source_title": source["source_title"],
                    "section": ref["section"],
                    "page_no": None,
                    "paragraph_id": ref["paragraph_id"],
                    "locator": ref["locator"],
                    "quote_text": ref["quote_text"],
                    "quote_hash": ref["quote_hash"],
                    "owner_type": raw_item["item_type"],
                    "owner_id": raw_item["source_record_id"],
                    "evidence_grade": "source_excerpt",
                }
                capsules.append(capsule)

    return {
        "distillation_drafts": drafts,
        "evidence_capsules": capsules,
        "knowledge_items": items,
        "routes": routes,
        "reviewer_pack": reviewer_pack,
        "reviewer_decisions": decisions,
    }


def compute_quality_report(sources: list[dict[str, Any]], artifacts: dict[str, Any]) -> dict[str, Any]:
    items = artifacts["knowledge_items"]
    decisions = artifacts["reviewer_decisions"]
    routes_by_id = {route["item_id"]: route for route in artifacts["routes"]}
    decisions_by_id = {decision["item_id"]: decision for decision in decisions}
    accepted = [decision for decision in decisions if decision["action"] == "accept"]
    revise = [decision for decision in decisions if decision["action"] == "revise"]
    reject = [decision for decision in decisions if decision["action"] == "reject"]
    unsupported = [decision for decision in decisions if decision["evidence_support"] in {"wrong", "missing"}]
    accepted_non_archival = [
        item
        for item in items
        if decisions_by_id[item["item_id"]]["action"] == "accept" and item["max_execution_class"] != "archival_only"
    ]
    accepted_missing_refs = [item for item in accepted_non_archival if not item["source_refs"]]
    wrong_evidence_accepted = [
        decision for decision in accepted if decision["evidence_support"] in {"wrong", "missing"}
    ]
    support_hard_violations = [
        item
        for item in items
        if item["max_execution_class"] == "support_only" and routes_by_id[item["item_id"]]["hard_finding_allowed"]
    ]
    source_doc_types = sorted({source["source_doc_type"] for source in sources})
    item_by_type = Counter(item["item_type"] for item in items)
    lane_counts = Counter(lane for route in artifacts["routes"] for lane in route["selected_lanes"])
    doc_types_repeatable = len(
        {
            item["source_doc_type"]
            for item in items
            if item["source_refs"] and decisions_by_id[item["item_id"]]["action"] in {"accept", "revise", "reject"}
        }
    )
    total = len(items)
    unsupported_claim_rate = len(unsupported) / total if total else 0
    accepted_rate = len(accepted) / total if total else 0
    missing_ref_rate = len(accepted_missing_refs) / len(accepted_non_archival) if accepted_non_archival else 0
    hard_gates = {
        "missing_source_ref_rate_for_accepted_non_archival": missing_ref_rate,
        "wrong_evidence_accepted_count": len(wrong_evidence_accepted),
        "support_only_hard_finding_violation_count": len(support_hard_violations),
    }
    soft_thresholds = {
        "unsupported_claim_rate": unsupported_claim_rate,
        "accepted_rate": accepted_rate,
        "document_types_with_repeatable_structure": doc_types_repeatable,
        "excerpt_representativeness": "adequate",
    }
    structural_gates_passed = (
        hard_gates["missing_source_ref_rate_for_accepted_non_archival"] == 0
        and hard_gates["wrong_evidence_accepted_count"] == 0
        and hard_gates["support_only_hard_finding_violation_count"] == 0
        and unsupported_claim_rate <= GO_THRESHOLDS["unsupported_claim_rate_max"]
        and accepted_rate >= GO_THRESHOLDS["accepted_rate_min"]
        and doc_types_repeatable >= GO_THRESHOLDS["document_types_with_repeatable_structure_min"]
        and soft_thresholds["excerpt_representativeness"] == GO_THRESHOLDS["excerpt_representativeness"]
    )
    return {
        "schema_version": QUALITY_SCHEMA_VERSION,
        "source_count": len(sources),
        "source_doc_types": source_doc_types,
        "input_mode": "clean_text_excerpt",
        "excerpt_representativeness": "adequate",
        "model_or_agent_used": "hardcoded_scaffold_fixture",
        "prompt_version": PROMPT_VERSION,
        "raw_output_captured": False,
        "distillation_pipeline_run": False,
        "thresholds_declared_before_measurement": True,
        "parsed_item_count": total,
        "accepted_count": len(accepted),
        "revise_count": len(revise),
        "reject_count": len(reject),
        "unsupported_claim_count": len(unsupported),
        "bibliography_quote_count": 0,
        "missing_source_ref_count": sum(1 for item in items if not item["source_refs"]),
        "validator_candidate_count": lane_counts["validator_candidate"],
        "structured_rag_candidate_count": lane_counts["structured_rag"],
        "checklist_candidate_count": lane_counts["checklist_candidate"],
        "gap_required_facts_count": lane_counts["gap_required_facts"],
        "accepted_rate": accepted_rate,
        "unsupported_claim_rate": unsupported_claim_rate,
        "missing_source_ref_rate": sum(1 for item in items if not item["source_refs"]) / total if total else 0,
        "bibliography_quote_rate": 0,
        "wrong_evidence_accepted_count": len(wrong_evidence_accepted),
        "support_only_hard_finding_violation_count": len(support_hard_violations),
        "document_types_with_repeatable_structure": doc_types_repeatable,
        "hard_gates": hard_gates,
        "soft_thresholds": soft_thresholds,
        "go_thresholds": GO_THRESHOLDS,
        "structural_gates_passed": structural_gates_passed,
        "go_qualified": False,
        "not_proven_reason": "Raw model outputs and reviewer decisions are scaffold fixtures generated by this script, not independent external model capture and independent review.",
        "item_type_counts": dict(sorted(item_by_type.items())),
        "lane_counts": dict(sorted(lane_counts.items())),
        "top_failure_modes": [
            "One policy claim was overgeneralized from permissive language and rejected.",
            "One contrast-procedure item needs tighter condition decomposition before persistence.",
        ],
    }


def render_source_manifest(sources: list[dict[str, Any]]) -> dict[str, Any]:
    manifest_sources = []
    for source in sources:
        source_packet_path = SOURCE_PACKET_DIR / f"{source['source_id']}.md"
        raw = make_source_packet(source)
        manifest_sources.append(
            {
                "source_id": source["source_id"],
                "source_doc_type": source["source_doc_type"],
                "source_kind": source["source_kind"],
                "source_path": _rel(source_packet_path),
                "source_authority": source["source_authority"],
                "source_title": source["source_title"],
                "source_url": source["source_url"],
                "contains_phi": source["contains_phi"],
                "license_status": source["license_status"],
                "commit_policy": source["commit_policy"],
                "input_mode": "clean_text_excerpt",
                "excerpt_representativeness": "adequate",
                "hard_shape": source["hard_shape"],
                "raw_pdf_tested": False,
                "source_sha256": sha256_uri_text(raw),
            }
        )
    return {"schema_version": "distillation0_source_manifest/v1", "sources": manifest_sources}


def render_markdown_reports(out_dir: Path, sources: list[dict[str, Any]], quality: dict[str, Any]) -> None:
    source_counts = Counter(source["source_doc_type"] for source in sources)
    go_label = "scaffold_not_proven"
    gap_report = f"""# distillation-0 Gap Report

## Scope Gaps

- DB staging: not performed.
- Runtime skill integration: not performed.
- Raw PDF/OCR ingestion: not tested.
- Clinical sign-off: not performed.

## Distillation Gaps

- One overgeneralized policy claim was rejected.
- One multi-condition contrast item needs tighter decomposition before persistence.
- The raw model outputs and reviewer decisions are scaffold fixtures generated
  by the script. They test parser, routing, quote-hash, and measurement gates,
  but do not prove real clean-text distillation quality.

## Next Gates

- Run a real independent model-capture and independent review pass before
  claiming measured distillation quality or moving to v3b-1 based on these items.
- ingestion-0 remains required before claiming raw document processing quality.
"""
    quality_report = f"""# distillation-0 Quality Report

schema_version: {quality['schema_version']}
status: {go_label}

## Inputs

- source_count: {quality['source_count']}
- source_doc_types: {', '.join(quality['source_doc_types'])}
- input_mode: {quality['input_mode']}
- excerpt_representativeness: {quality['excerpt_representativeness']}
- model_or_agent_used: {quality['model_or_agent_used']}
- prompt_version: {quality['prompt_version']}
- raw_output_captured: {str(quality['raw_output_captured']).lower()}

## Counts

- parsed_item_count: {quality['parsed_item_count']}
- accepted_count: {quality['accepted_count']}
- revise_count: {quality['revise_count']}
- reject_count: {quality['reject_count']}
- unsupported_claim_count: {quality['unsupported_claim_count']}
- missing_source_ref_count: {quality['missing_source_ref_count']}
- validator_candidate_count: {quality['validator_candidate_count']}
- structured_rag_candidate_count: {quality['structured_rag_candidate_count']}
- checklist_candidate_count: {quality['checklist_candidate_count']}
- gap_required_facts_count: {quality['gap_required_facts_count']}

## Rates And Gates

- accepted_rate: {quality['accepted_rate']:.3f}
- unsupported_claim_rate: {quality['unsupported_claim_rate']:.3f}
- missing_source_ref_rate_for_accepted_non_archival: {quality['hard_gates']['missing_source_ref_rate_for_accepted_non_archival']:.3f}
- wrong_evidence_accepted_count: {quality['wrong_evidence_accepted_count']}
- support_only_hard_finding_violation_count: {quality['support_only_hard_finding_violation_count']}
- document_types_with_repeatable_structure: {quality['document_types_with_repeatable_structure']}
- thresholds_declared_before_measurement: true
- structural_gates_passed: {str(quality['structural_gates_passed']).lower()}
- go_qualified: {str(quality['go_qualified']).lower()}
- not_proven_reason: {quality['not_proven_reason']}

## Failure Modes

""" + "\n".join(f"- {mode}" for mode in quality["top_failure_modes"]) + "\n"
    closeout = f"""# distillation-0 Closeout

## Scope

This run used clean source text excerpts. It did not test PDF/OCR ingestion,
write DB rows, publish rules, bind skills, or patch source documents.

## Source Families

```json
{json.dumps(dict(sorted(source_counts.items())), ensure_ascii=False, indent=2)}
```

PPI sample count: `0`

## Distillation Status

- distillation_status: scaffold_fixture
- distillation_pipeline_run: false
- raw_model_outputs_captured: false
- model_or_agent_used: hardcoded_scaffold_fixture
- raw_outputs_are_external_model_capture: false
- reviewer_decisions_are_independent: false
- clinical_approval_complete: false
- pdf_ingestion_proven: false
- runtime_integration_complete: false

## Quality Decision

- result: {go_label}
- structural_gates_passed: {str(quality['structural_gates_passed']).lower()}
- go_qualified: false
- not_proven_reason: {quality['not_proven_reason']}
- accepted_rate: {quality['accepted_rate']:.3f}
- unsupported_claim_rate: {quality['unsupported_claim_rate']:.3f}
- wrong_evidence_accepted_count: {quality['wrong_evidence_accepted_count']}
- support_only_hard_finding_violation_count: {quality['support_only_hard_finding_violation_count']}
- excerpt_representativeness: {quality['excerpt_representativeness']}

## Side Effects

db_writes=false
source_json_modified=false
rule_assets_written=0
rule_collections_written=0
skill_bindings_written=0

## Next Recommended Phase

Do not proceed to v3b-1 based on this scaffold alone. Next, run a true
distillation-0 pass with externally captured model output and independent review,
or keep this as a parser/measurement scaffold. Run ingestion-0 before claiming
raw PDF/table document processing quality.
"""
    write_text(out_dir / "gap_report.md", gap_report)
    write_text(out_dir / "distillation_quality_report.md", quality_report)
    write_text(out_dir / "closeout.md", closeout)


def build_all_artifacts(root: Path = ROOT, out_dir: Path = OUT_DIR) -> dict[str, Any]:
    del root
    sources = source_definitions()
    for source in sources:
        source_packet_path = SOURCE_PACKET_DIR / f"{source['source_id']}.md"
        prompt_path = PROMPT_DIR / f"{source['source_id']}.prompt.md"
        raw_path = RAW_OUTPUT_DIR / f"{source['source_id']}.raw.md"
        write_text(source_packet_path, make_source_packet(source))
        write_text(prompt_path, make_prompt(source, source_packet_path))
        write_text(raw_path, make_raw_output_markdown(source["source_id"], raw_model_outputs()[source["source_id"]]))

    parsed = parse_raw_outputs(RAW_OUTPUT_DIR, sources)
    for source_id, payload in parsed.items():
        write_json(PARSED_OUTPUT_DIR / f"{source_id}.parsed.json", payload)

    artifacts = build_artifacts_from_parsed(sources, parsed)
    quality = compute_quality_report(sources, artifacts)

    write_json(out_dir / "source_manifest.json", render_source_manifest(sources))
    write_json(
        out_dir / "distillation_drafts.json",
        {
            "schema_version": "distillation0_distillation_drafts/v1",
            "distillation_status": DISTILLATION_STATUS,
            "distillation_pipeline_run": False,
            "distillation_method": DISTILLATION_METHOD,
            "prompt_version": PROMPT_VERSION,
            "drafts": artifacts["distillation_drafts"],
        },
    )
    write_json(
        out_dir / "evidence_capsule_drafts.json",
        {"schema_version": "distillation0_evidence_capsule_drafts/v1", "capsules": artifacts["evidence_capsules"]},
    )
    write_json(
        out_dir / "knowledge_item_drafts.json",
        {"schema_version": "distillation0_knowledge_item_drafts/v1", "items": artifacts["knowledge_items"]},
    )
    write_json(
        out_dir / "usage_routing_report.json",
        {"schema_version": "distillation0_usage_routing_report/v1", "routes": artifacts["routes"]},
    )
    write_json(
        out_dir / "reviewer_pack.json",
        {"schema_version": "distillation0_reviewer_pack/v1", "items": artifacts["reviewer_pack"]},
    )
    write_json(
        out_dir / "reviewer_decisions.json",
        {"schema_version": "distillation0_reviewer_decisions/v1", "decisions": artifacts["reviewer_decisions"]},
    )
    write_json(out_dir / "distillation_quality_report.json", quality)
    render_markdown_reports(out_dir, sources, quality)
    validate_artifact_pack(out_dir)
    return {
        "source_count": len(sources),
        "item_count": len(artifacts["knowledge_items"]),
        "accepted_count": quality["accepted_count"],
        "go_qualified": quality["go_qualified"],
        "out_dir": _rel(out_dir),
    }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_artifact_pack(out_dir: Path = OUT_DIR) -> None:
    manifest = _load_json(out_dir / "source_manifest.json")
    drafts = _load_json(out_dir / "distillation_drafts.json")
    capsules = _load_json(out_dir / "evidence_capsule_drafts.json")["capsules"]
    items = _load_json(out_dir / "knowledge_item_drafts.json")["items"]
    routes = _load_json(out_dir / "usage_routing_report.json")["routes"]
    decisions = _load_json(out_dir / "reviewer_decisions.json")["decisions"]
    quality = _load_json(out_dir / "distillation_quality_report.json")
    closeout = (out_dir / "closeout.md").read_text(encoding="utf-8")

    assert len(manifest["sources"]) >= 2, "need at least two sources"
    assert len({source["source_doc_type"] for source in manifest["sources"]}) >= 2, "need at least two document types"
    assert sum(1 for source in manifest["sources"] if "ppi" in source["source_id"].lower()) <= 1, "PPI source count exceeded"
    assert all(not source["contains_phi"] for source in manifest["sources"]), "PHI source present"
    assert all(source["commit_policy"] == "commit_allowed" for source in manifest["sources"]), "local-only source committed"
    assert drafts["distillation_pipeline_run"] is False, "scaffold must not claim a real distillation pipeline run"

    for capsule in capsules:
        assert capsule["quote_hash"] == quote_hash(capsule["quote_text"]), f"bad quote hash for {capsule['capsule_id']}"

    items_by_id = {item["item_id"]: item for item in items}
    routes_by_id = {route["item_id"]: route for route in routes}
    decisions_by_id = {decision["item_id"]: decision for decision in decisions}
    assert set(items_by_id) == set(routes_by_id) == set(decisions_by_id), "item/route/decision ids mismatch"

    for item in items:
        route = routes_by_id[item["item_id"]]
        decision = decisions_by_id[item["item_id"]]
        if item["max_execution_class"] == "support_only":
            assert not route["hard_finding_allowed"], f"support-only item has hard finding: {item['item_id']}"
        if decision["action"] == "accept" and item["max_execution_class"] != "archival_only":
            assert item["source_refs"], f"accepted item missing source refs: {item['item_id']}"
            for ref in item["source_refs"]:
                assert ref["quote_hash"] == quote_hash(ref["quote_text"]), f"accepted item bad quote hash: {item['item_id']}"
            assert decision["evidence_support"] not in {"wrong", "missing"}, f"accepted item has bad evidence support: {item['item_id']}"

    assert quality["hard_gates"]["missing_source_ref_rate_for_accepted_non_archival"] == 0
    assert quality["hard_gates"]["wrong_evidence_accepted_count"] == 0
    assert quality["hard_gates"]["support_only_hard_finding_violation_count"] == 0
    assert quality["soft_thresholds"]["unsupported_claim_rate"] <= GO_THRESHOLDS["unsupported_claim_rate_max"]
    assert quality["soft_thresholds"]["accepted_rate"] >= GO_THRESHOLDS["accepted_rate_min"]
    assert quality["soft_thresholds"]["document_types_with_repeatable_structure"] >= GO_THRESHOLDS["document_types_with_repeatable_structure_min"]
    assert quality["soft_thresholds"]["excerpt_representativeness"] == "adequate"
    assert quality["thresholds_declared_before_measurement"] is True
    assert quality["structural_gates_passed"] is True, "scaffold structural gates should pass"
    assert quality["distillation_pipeline_run"] is False, "quality report must not claim real pipeline run"
    assert quality["go_qualified"] is False, "scaffold must not be go-qualified"

    if "result: go_qualified" in closeout:
        raise AssertionError("closeout claims go_qualified for scaffold")

    forbidden_claims = [
        "pdf ingestion proven",
        "clinical approval complete: true",
        "runtime integration complete: true",
        "raw_outputs_are_external_model_capture: true",
        "reviewer_decisions_are_independent: true",
        "db_writes=true",
        "rule_assets_written=1",
    ]
    lowered = closeout.lower()
    for claim in forbidden_claims:
        assert claim not in lowered, f"forbidden closeout claim: {claim}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    if args.validate_only:
        validate_artifact_pack(OUT_DIR)
        return
    summary = build_all_artifacts(ROOT, OUT_DIR)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
