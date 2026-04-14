"""Chinese clinical term → system identifier mappings.

These are deterministic, code-level aliases. The *source of truth* for
identifiers is the live runtime contract:

  - section semantic_roles: `chart_platform/presets/sections/*.json`
  - fact paths: what `extract_patient_facts` / `extract_clinical_facts` actually
    put on `GraphState.patient_facts` / `clinical_decision_facts`.

Extending a mapping is OK; inventing a new role or fact_path just to make a
blueprint compile is NOT — it produces schemas that compile clean but never
match anything at runtime.

See `tests/unit/test_blueprint_compiler.py::TestMappingConsistency` for the
drift guards.
"""
from __future__ import annotations

# Chinese section name → semantic_role (must exist in current section preset)
SECTION_NAME_MAP: dict[str, str] = {
    "医嘱单": "orders",
    "病程记录": "daily_progress_note",
    "出院小结": "discharge_summary",
    "出院记录": "discharge_summary",
    "护理记录": "nursing_note",
    # In the current preset, imaging/lab reports are both folded into
    # "检查检验报告" → diagnostic_report. Retargeting, not inventing.
    "影像报告": "diagnostic_report",
    "检验报告": "diagnostic_report",
    "检查检验报告": "diagnostic_report",
    "入院记录": "admission_record",
}

# Chinese fact name → dotted fact path (must match real extractor output)
FACT_NAME_MAP: dict[str, str] = {
    # patient_facts keys produced by extract_patient_facts._merge_segment_facts
    # plus the derived medication_timeline assembled at the end of extraction.
    "用药清单": "patient_facts.medications",
    "用药时间线": "patient_facts.medication_timeline",
    "用药变更记录": "patient_facts.medication_changes",
    "诊断列表": "patient_facts.diagnoses",
    "手术/操作记录": "patient_facts.procedures",
    "不良事件": "patient_facts.adverse_events",
    "检验结果": "patient_facts.lab_results",
    "随访计划": "patient_facts.followup_plan",
    "出院带药": "patient_facts.discharge_medications",
    # clinical_typing fields from extract_clinical_facts_v1._build_clinical_typing
    "卒中分型": "clinical_facts.clinical_typing.stroke_type",
    "房颤状态": "clinical_facts.clinical_typing.af_present",
    "消化道出血事件": "clinical_facts.clinical_typing.gi_bleeding_event",
}
