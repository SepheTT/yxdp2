from __future__ import annotations

import json


def json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def skill_row() -> dict[str, object]:
    return {
        "skill_id": "skill-1",
        "skill_name": "CAP Review",
        "skill_code": "cap_review",
        "skill_kind": "package",
        "skill_category": "record",
        "applicable_review_type": "medication_analysis_case_review",
        "capability_type": "medication_analysis",
        "execution_profile": "medical_strict",
        "domain_engine": "clinical",
    }


def version_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "skill_version_id": "ver-1",
        "skill_id": "skill-1",
        "version_label": "v1",
        "clinical_intent": "Review medication safety",
        "logic_notes": "Use guideline evidence",
        "input_schema_json": json_text({"skill_scope": "case"}),
        "output_schema_json": json_text({"result_type": "clinical_review_findings"}),
        "skill_config_json": json_text({"pipeline": ["extract_patient_facts", "run_reasoning_units"]}),
        "section_schema_json": json_text({"schema_id": "inpatient_cn_base_v1"}),
        "facts_contract_json": json_text({"contract_id": "generic_clinical_facts_contract_v1"}),
        "report_template_json": json_text({"template_id": "medication_analysis_v1"}),
        "authoring_meta_json": json_text({"author": "unit-test"}),
        "reasoning_schema_json": json_text({"reasoning_units": [{"unit_id": "u1"}]}),
        "compiled_dsl_json": json_text({"source": "compiler"}),
        "runtime_bundle_json": None,
        "authoring_bundle_json": None,
        "launch_contract_json": None,
        "runtime_adapter": "clinical_case",
        "runtime_mode": "default",
        "execution_protocol": "code_block_v1",
        "is_published": 1,
        "method_version": "cap-v1",
        "method_compile_hash": "sha256:compile",
        "snapshot_digest": "sha256:snapshot",
        "source_doc_ids_json": json_text(["doc-1"]),
    }
    row.update(overrides)
    return row
