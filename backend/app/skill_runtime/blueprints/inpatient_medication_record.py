from __future__ import annotations

from app.skill_runtime.blueprints._common import (
    BLOCK_NARRATIVE,
    BLOCK_RECOMMENDATION_LIST,
    BLOCK_STRUCTURED_FIELDS,
    BLOCK_TABLE,
    blueprint,
    section,
)

BLUEPRINT = blueprint(
    artifact_kind="inpatient_medication_record",
    title="住院药历",
    description="根据住院病历生成药师可审核的结构化住院药历初稿。",
    sections=[
        section(
            "patient_summary",
            "患者基本信息与入院概况",
            BLOCK_STRUCTURED_FIELDS,
            fields=[
                {"key": "patient_name", "label": "姓名"},
                {"key": "age", "label": "年龄"},
                {"key": "sex", "label": "性别"},
                {"key": "diagnoses", "label": "主要诊断"},
                {"key": "allergies", "label": "过敏史"},
                {"key": "chief_complaint", "label": "主诉/入院原因"},
            ],
            instructions="从病历中抽取患者基本信息、主要诊断、过敏史和入院概况；缺失信息写未在病历中明确体现。",
        ),
        section(
            "medication_timeline",
            "住院用药时间轴",
            BLOCK_TABLE,
            columns=[
                {"key": "time", "label": "时间"},
                {"key": "medication", "label": "药物/治疗"},
                {"key": "dose_route", "label": "剂量与给药途径"},
                {"key": "purpose", "label": "用药目的"},
                {"key": "change_reason", "label": "调整原因"},
            ],
            instructions="按时间顺序整理住院期间关键用药、剂量、给药途径、目的和调整原因。",
        ),
        section(
            "therapy_assessment",
            "药物治疗分析",
            BLOCK_NARRATIVE,
            instructions="围绕治疗目标、疗效、安全性、肝肾功能、相互作用和重点监测指标生成药物治疗分析。",
        ),
        section(
            "discharge_plan",
            "出院用药与随访建议",
            BLOCK_RECOMMENDATION_LIST,
            instructions="生成出院带药、生活管理、复查监测、随访和患者教育建议，必须标出需要医生复核的内容。",
        ),
    ],
)
