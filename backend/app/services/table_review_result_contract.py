"""Per-prescription host contract; evidence identity/delivery, not medical truth.

The S3 binding must build deliveries from the actual downstream prompt, after
truncation, using this run's HostReceiptRegistry. Model JSON is never a receipt.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

from app.services.ppi_review_content import load_content

VERDICTS = frozenset({"合理", "不合理", "需人工"})
ASSESSABILITIES = frozenset({"checked", "missing", "not_applicable", "not_checked"})
CLINICAL_FIELDS = frozenset({"diagnoses", "age", "gender"})
DRUG_FIELDS = frozenset({"raw_name", "specification", "quantity", "packaging", "dose",
                         "frequency", "route", "duration", "diluent", "infusion_minutes",
                         "reconstitution_elapsed_hours"})
ALL_DRUG_CHECKS = frozenset({"duplicate", "ddi_clopidogrel", "ddi_other", "diluent_admin"})
ALWAYS_APPLICABLE = frozenset({"indication", "drug_choice", "dose", "frequency", "route", "duration", "duplicate"})
CHECK_FIELDS = frozenset({"check_key", "issue_type", "assessability", "verdict", "reason",
                          "recommendation", "medication_ids", "fact_refs", "basis", "gap_reason",
                          "conflict"})


class TableReviewProtocolError(ValueError):
    """Unusable model envelope is technical failure, not a clinical verdict."""


def _normalized(text: str) -> str:
    return " ".join(text.split())


@dataclass(frozen=True)
class GuidelineDelivery:
    run_id: str
    item_key: str
    registry_id: str
    source_ref: str
    text: str


def bind_guideline_delivery(*, registry, run_id: str, item_key: str,
                            source_ref: str, delivered_text: str,
                            allowed_document_ids: frozenset[str]) -> GuidelineDelivery:
    """Host-only; catalogue entries/parent context cannot extend a receipt."""
    receipt = registry.get(source_ref)
    if (not run_id or not item_key or registry.run_id != run_id or receipt is None
            or receipt.registry_id != registry.registry_id
            or receipt.origin_run_id != run_id or receipt.runtime_owner != "workflow"
            or receipt.document_id not in allowed_document_ids
            or receipt.retrieval_tier != "canonical"
            or not receipt.parse_run_id or not receipt.projection_id
            or not receipt.page_no or not receipt.excerpt
            or receipt.document_name in load_content()["excluded_sources"]):
        raise TableReviewProtocolError("guideline_receipt_identity_invalid")
    if (not isinstance(delivered_text, str) or not delivered_text.strip()
            or _normalized(delivered_text) not in _normalized(receipt.excerpt)):
        raise TableReviewProtocolError("guideline_delivery_outside_receipt")
    return GuidelineDelivery(run_id, item_key, registry.registry_id, source_ref, delivered_text)


def build_judgement_material(prescription: dict) -> dict:
    """Only clinical facts; keep *all* same-prescription medications, no IDs/names of people."""
    refs = {key: deepcopy(ref) for key, ref in prescription["cell_refs"].items()
            if ref["field"] in CLINICAL_FIELDS}
    drugs = []
    for drug in prescription["medications"]:
        drug_refs = {key: deepcopy(ref) for key, ref in drug["cell_refs"].items() if key in DRUG_FIELDS}
        refs.update({ref["ref_id"]: ref for ref in drug_refs.values()})
        drugs.append({"medication_id": drug["medication_id"],
                      "fields": {k: v for k, v in drug["fields"].items() if k in DRUG_FIELDS},
                      "cell_refs": drug_refs, "drug_identity": deepcopy(drug["drug_identity"]),
                      "supply_days": deepcopy(drug["supply_days"])})
    # Coordinates/file identities are necessary for fact binding; all_cells are not delivered.
    return {"item_key": prescription["item_key"],
            "fields": {k: v for k, v in prescription["fields"].items() if k in CLINICAL_FIELDS},
            "medications": drugs, "cell_refs": refs,
            "ppi_medication_ids": list(prescription["ppi_medication_ids"])}


def validate_table_review_result(prescription: dict, model_result: dict, *, run_id: str,
                                 registry, deliveries: tuple[GuidelineDelivery, ...],
                                 allowed_document_ids: frozenset[str]) -> dict:
    """Invalid claims downgrade a check; malformed protocol raises item failure."""
    if prescription["status"] != "ready":
        raise TableReviewProtocolError("prescription_structure_blocked")
    output = {"schema_version": "table-review-result/v1", "run_id": run_id,
              "item_key": prescription["item_key"], "review_kind": "model_preliminary",
              "pharmacist_review_status": "pending", "verdict": None, "assessability": None,
              "checklist_version": load_content()["checklist_version"],
              "medications": deepcopy(prescription["medications"]), "checks": []}
    if not prescription["ppi_medication_ids"]:
        output["execution_status"] = "skipped_no_ppi"
        return output
    if (not isinstance(model_result, dict) or set(model_result) != {"item_key", "checks"}
            or model_result["item_key"] != prescription["item_key"]
            or not isinstance(model_result["checks"], list) or len(model_result["checks"]) > 20):
        raise TableReviewProtocolError("result_envelope_invalid")
    content = load_content()
    keys = {check["check_key"] for check in content["checks"]}
    by_key = {}
    for check in model_result["checks"]:
        if (not isinstance(check, dict) or not set(check) <= CHECK_FIELDS
                or not {"check_key", "issue_type", "assessability", "verdict", "reason",
                         "recommendation", "medication_ids", "fact_refs", "basis"} <= check.keys()
                or any(not isinstance(check[k], str) for k in
                       ("check_key", "issue_type", "assessability", "verdict"))
                or check["check_key"] not in keys or check["check_key"] in by_key
                or check["issue_type"] != check["check_key"]
                or check["assessability"] not in ASSESSABILITIES
                or check["verdict"] not in VERDICTS
                or any(not isinstance(check[k], str) or len(check[k]) > 4000
                       for k in ("reason", "recommendation"))
                or any(not isinstance(check[k], list) or len(check[k]) > 100
                       for k in ("medication_ids", "fact_refs", "basis"))
                or any(not isinstance(mid, str) for mid in check["medication_ids"])
                or any(not isinstance(check.get(k, ""), str) for k in ("gap_reason",))
                or type(check.get("conflict", False)) is not bool):
            raise TableReviewProtocolError("check_protocol_invalid")
        by_key[check["check_key"]] = check
    material = build_judgement_material(prescription)
    facts = material["cell_refs"]
    med_ids = {d["medication_id"] for d in prescription["medications"]}
    ppi_ids = set(prescription["ppi_medication_ids"])
    served = {}
    for delivery in deliveries:
        if not isinstance(delivery, GuidelineDelivery):
            raise TableReviewProtocolError("delivery_must_be_host_bound")
        # Recheck the current host registry rather than trusting a stored object.
        try:
            checked = bind_guideline_delivery(registry=registry, run_id=run_id,
                item_key=prescription["item_key"], source_ref=delivery.source_ref,
                delivered_text=delivery.text, allowed_document_ids=allowed_document_ids)
        except TableReviewProtocolError:
            continue
        if delivery == checked:
            served.setdefault(delivery.source_ref, []).append(delivery.text)
    for specification in content["checks"]:
        key = specification["check_key"]
        candidate = by_key.get(key)
        if candidate is None:
            output["checks"].append({"check_key": key, "issue_type": key,
                "assessability": "not_checked", "verdict": "需人工", "reason": "必要维度未检查",
                "recommendation": "补充该维度判断", "medication_ids": [], "fact_refs": [],
                "basis": [], "gap_reasons": ["required_check_missing"]})
            continue
        reasons = []
        if not candidate["reason"].strip():
            reasons.append("reason_missing")
        ids = set(candidate["medication_ids"])
        if not ids <= med_ids or not ppi_ids <= ids:
            reasons.append("medication_membership_or_coverage_invalid")
        if key in ALL_DRUG_CHECKS and ids != med_ids:
            reasons.append("same_prescription_drugs_not_covered")
        fact_bindings = []
        for claim in candidate["fact_refs"]:
            if not isinstance(claim, dict) or set(claim) != {"ref_id", "quote"}:
                reasons.append("fact_claim_invalid")
                continue
            ref = facts.get(claim["ref_id"]) if isinstance(claim["ref_id"], str) else None
            quote = claim["quote"]
            if (ref is None or not isinstance(quote, str) or not quote.strip()
                    or quote not in ref["value"]):
                reasons.append("fact_not_in_prescription")
            else:
                fact_bindings.append(deepcopy(ref))
        if not fact_bindings:
            reasons.append("fact_binding_missing")
        bound_fields = {r["field"] for r in fact_bindings}
        required_drug_fields = {"dose": "dose", "frequency": "frequency", "route": "route",
                               "drug_choice": "raw_name"}
        if candidate["assessability"] == "checked":
            required_field = required_drug_fields.get(key)
            if required_field:
                for drug in prescription["medications"]:
                    if drug["medication_id"] in ppi_ids:
                        ref = drug["cell_refs"].get(required_field)
                        if not ref or ref["ref_id"] not in {r["ref_id"] for r in fact_bindings}:
                            reasons.append("dimension_fact_binding_missing")
            if key == "pediatric_special" and "age" not in bound_fields:
                reasons.append("age_fact_binding_missing")
        if key in ALL_DRUG_CHECKS:
            bound_ids = {r["ref_id"] for r in fact_bindings}
            if not all(d["cell_refs"]["raw_name"]["ref_id"] in bound_ids
                       for d in prescription["medications"]):
                reasons.append("same_prescription_drug_facts_not_bound")
        if key == "indication":
            if not prescription["fields"].get("diagnoses"):
                reasons.append("diagnosis_missing")
            if candidate["assessability"] == "not_applicable":
                reasons.append("indication_must_be_assessed")
            if candidate["assessability"] == "checked" and not any(r["field"] == "diagnoses" for r in fact_bindings):
                reasons.append("diagnosis_fact_binding_missing")
        basis = []
        for claim in candidate["basis"]:
            if (not isinstance(claim, dict) or set(claim) != {"source_ref", "quote"}
                    or not isinstance(claim["source_ref"], str)
                    or not isinstance(claim["quote"], str) or not claim["quote"].strip()):
                reasons.append("basis_claim_invalid")
                continue
            ref, quote = claim["source_ref"], claim["quote"]
            if not any(_normalized(quote) in _normalized(text) for text in served.get(ref, [])):
                reasons.append("basis_not_delivered_this_item")
                continue
            receipt = registry.get(ref)
            basis.append({"source_ref": ref, "quote": quote,
                          "document_id": receipt.document_id, "document_name": receipt.document_name,
                          "page_no": receipt.page_no, "chunk_id": receipt.chunk_id,
                          "parse_run_id": receipt.parse_run_id, "projection_id": receipt.projection_id,
                          "origin_run_id": receipt.origin_run_id})
        assessment = candidate["assessability"]
        if key in ALWAYS_APPLICABLE and assessment == "not_applicable":
            reasons.append("required_dimension_not_applicable_invalid")
        if assessment == "checked" and not basis:
            reasons.append("依据未核实")
        if assessment in {"missing", "not_checked"}:
            reasons.append(candidate.get("gap_reason") or "necessary_data_or_assessment_missing")
        if assessment == "not_applicable" and candidate["verdict"] != "合理":
            reasons.append("not_applicable_verdict_invalid")
        if candidate.get("conflict"):
            reasons.append("guideline_conflict_requires_manual")
        if key == "duration" and assessment == "checked":
            for drug in prescription["medications"]:
                if drug["medication_id"] in ppi_ids:
                    supply = drug["supply_days"]
                    if supply["status"] != "computed":
                        reasons.append("supply_days_gap:" + supply["reason"])
                    elif not set(supply["input_refs"]) <= {r["ref_id"] for r in fact_bindings}:
                        reasons.append("supply_days_inputs_not_bound")
        checked = {k: deepcopy(v) for k, v in candidate.items() if k not in {"fact_refs", "basis"}}
        checked.update(fact_refs=fact_bindings, basis=basis, gap_reasons=sorted(set(reasons)))
        if reasons:
            checked.update(verdict="需人工", assessability="missing")
            if any(r.startswith("basis_") or r == "依据未核实" for r in reasons):
                checked["reason"] = "依据未核实；" + checked["reason"]
        output["checks"].append(checked)
    verdicts = [check["verdict"] for check in output["checks"]]
    output.update(execution_status="succeeded",
                  verdict="不合理" if "不合理" in verdicts else "需人工" if "需人工" in verdicts else "合理",
                  assessability="missing" if any(c["assessability"] in {"missing", "not_checked"}
                                                 for c in output["checks"]) else "checked")
    return output
