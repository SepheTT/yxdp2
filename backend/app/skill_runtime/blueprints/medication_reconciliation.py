from __future__ import annotations

from app.skill_runtime.blueprints._common import (
    BLOCK_NARRATIVE,
    BLOCK_RECOMMENDATION_LIST,
    BLOCK_TABLE,
    blueprint,
    section,
)

BLUEPRINT = blueprint(
    artifact_kind="medication_reconciliation",
    title="用药重整",
    description="对入院前、住院中和出院用药进行比对，生成药物差异和处理建议。",
    sections=[
        section(
            "medication_sources",
            "用药来源与可信度",
            BLOCK_TABLE,
            columns=[
                {"key": "source", "label": "来源"},
                {"key": "medication_info", "label": "用药信息"},
                {"key": "confidence", "label": "可信度"},
                {"key": "note", "label": "备注"},
            ],
            instructions="整理病历中入院前、医嘱、出院带药等用药来源及其可信度。",
        ),
        section(
            "reconciliation_differences",
            "用药差异清单",
            BLOCK_TABLE,
            columns=[
                {"key": "medication", "label": "药物"},
                {"key": "before_admission", "label": "入院前"},
                {"key": "in_hospital", "label": "住院中"},
                {"key": "discharge", "label": "出院"},
                {"key": "difference", "label": "差异"},
                {"key": "action", "label": "处理建议"},
            ],
            instructions="比对用药持续、停用、新增、剂量变化、重复用药等差异。",
        ),
        section(
            "risk_review",
            "重整风险提示",
            BLOCK_NARRATIVE,
            instructions="说明遗漏、重复、剂量不一致、相互作用、依从性风险等重点。",
        ),
        section(
            "follow_up_actions",
            "沟通与随访动作",
            BLOCK_RECOMMENDATION_LIST,
            instructions="列出需要药师、医生、护士或患者确认的动作。",
        ),
    ],
)
