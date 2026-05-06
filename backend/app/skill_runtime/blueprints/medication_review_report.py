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
    artifact_kind="medication_review_report",
    title="用药点评审查报告",
    description="面向药师审核的用药点评报告初稿，突出问题、依据和建议。",
    sections=[
        section(
            "case_overview",
            "病例与治疗概况",
            BLOCK_STRUCTURED_FIELDS,
            fields=[
                {"key": "diagnoses", "label": "主要诊断"},
                {"key": "current_regimen", "label": "当前治疗方案"},
                {"key": "risk_factors", "label": "重点风险因素"},
            ],
            instructions="概括诊断、当前治疗方案和影响用药合理性的关键风险因素。",
        ),
        section(
            "review_items",
            "用药点评项目",
            BLOCK_TABLE,
            columns=[
                {"key": "item", "label": "点评项目"},
                {"key": "assessment", "label": "评价"},
                {"key": "basis", "label": "依据"},
                {"key": "risk", "label": "风险"},
                {"key": "action", "label": "建议动作"},
            ],
            instructions="围绕适应证、剂量、疗程、相互作用、禁忌、监测项目逐项点评。",
        ),
        section(
            "summary",
            "总体结论",
            BLOCK_NARRATIVE,
            instructions="给出总体合理性判断，并说明必须人工复核的不确定点。",
        ),
        section(
            "recommendations",
            "整改与随访建议",
            BLOCK_RECOMMENDATION_LIST,
            instructions="列出可执行的药物调整、监测、复查、沟通或病历完善建议。",
        ),
    ],
)
