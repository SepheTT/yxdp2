"""Chinese clinical term → system identifier mappings.

These are deterministic, code-level mappings — not LLM-generated.
Extend as new section types or fact paths are added to the platform.
"""
from __future__ import annotations

# Chinese section name → semantic_role
SECTION_NAME_MAP: dict[str, str] = {
    "医嘱单": "orders",
    "病程记录": "daily_progress_note",
    "用药调整记录": "medication_adjustment",
    "出院小结": "discharge_summary",
    "出院记录": "discharge_summary",
    "护理记录": "nursing_note",
    "卒中评估": "stroke_assessment",
    "影像报告": "imaging_report",
    "会诊记录": "consultation_note",
    "不良事件记录": "adverse_event_summary",
    "检验报告": "lab_report",
    "检查检验报告": "diagnostic_report",
    "入院记录": "admission_record",
}

# Chinese fact name → dotted fact path
FACT_NAME_MAP: dict[str, str] = {
    "用药清单": "patient_facts.medications",
    "用药时间线": "patient_facts.medication_timeline",
    "用药变更记录": "patient_facts.medication_changes",
    "卒中分型": "clinical_facts.clinical_typing.stroke_type",
    "房颤状态": "clinical_facts.clinical_typing.af_present",
    "消化道出血事件": "clinical_facts.clinical_typing.gi_bleeding_event",
    "诊断列表": "patient_facts.diagnoses",
    "手术/操作记录": "patient_facts.procedures",
    "不良事件": "patient_facts.adverse_events",
    "检验结果": "patient_facts.lab_results",
    "随访计划": "patient_facts.followup_plan",
    "出院计划": "patient_facts.discharge_plan_summary",
    "出院带药": "patient_facts.discharge_medications",
    "并发症": "patient_facts.complications",
}
