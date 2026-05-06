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
    artifact_kind="treatment_plan_assessment",
    title="治疗方案综合评估",
    description="围绕疗效、安全性、个体化适配和优化方向生成治疗方案综合评估。",
    sections=[
        section(
            "clinical_context",
            "临床背景",
            BLOCK_STRUCTURED_FIELDS,
            fields=[
                {"key": "diagnoses", "label": "诊断"},
                {"key": "therapeutic_goals", "label": "治疗目标"},
                {"key": "key_labs", "label": "关键检验"},
                {"key": "organ_function", "label": "肝肾功能"},
            ],
            instructions="总结诊断、治疗目标、关键检验指标和肝肾功能等个体化背景。",
        ),
        section(
            "plan_assessment",
            "方案合理性评价",
            BLOCK_TABLE,
            columns=[
                {"key": "dimension", "label": "评价维度"},
                {"key": "current_status", "label": "当前情况"},
                {"key": "assessment", "label": "评价"},
                {"key": "risk_or_gap", "label": "风险/缺口"},
            ],
            instructions="按疗效、安全性、中西医结合、费用与可及性、个体化适配等维度评价。",
        ),
        section(
            "optimization_options",
            "优化方向",
            BLOCK_RECOMMENDATION_LIST,
            instructions="提出需要医生复核的治疗优化、检查项目、预警信息和沟通建议。",
        ),
        section(
            "explanation",
            "专业说明",
            BLOCK_NARRATIVE,
            instructions="用专业但清晰的语言解释主要判断链路和人工复核重点。",
        ),
    ],
)
