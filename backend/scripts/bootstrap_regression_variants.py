#!/usr/bin/env python3
"""Bootstrap regression variant data for Phase D testing.

Creates reasoning variant data files under
storage/regression-packs/{SKILL_ID}/reasoning/{case-id}/.

Usage:
    python scripts/bootstrap_regression_variants.py                 # all cases
    python scripts/bootstrap_regression_variants.py --case case-a   # single case
    python scripts/bootstrap_regression_variants.py --dry-run       # preview only
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.graph.nodes.extract_clinical_facts_v1 import _build_clinical_typing  # noqa: E402

SKILL_ID = "d84fdbc3-f37b-40a2-8a30-735b718497aa"
REASONING_ROOT = BACKEND_DIR / "storage" / "regression-packs" / SKILL_ID / "reasoning"
GOLD_PATHS = {
    "case-b": BACKEND_DIR.parent / "tasks" / "phase0" / "model-fit-eval" / "case-b-patient-facts-gold.json",
    "case-a": BACKEND_DIR.parent / "tasks" / "phase0" / "model-fit-eval" / "case-a-patient-facts-gold.json",
}

# v1.3.3 review-type unit IDs and their checkpoint IDs
REVIEW_UNITS = [
    ("stroke0413_v13_antithrombotic_mainline_action", "AT-01"),
    ("stroke0413_v132_intensive_bridge_action", "AT-02"),
    ("stroke0413_v13_bleed_rebalance_action", "BL-01"),
    ("stroke0413_v13_secondary_prevention_action", "LP-01"),
]


# ---------------------------------------------------------------------------
# Gold JSON -> patient_facts conversion
# ---------------------------------------------------------------------------

def _convert_gold_to_patient_facts(gold: dict) -> dict:
    """Convert gold patient-facts JSON to the format _build_clinical_typing expects."""
    pf: dict = {}

    # diagnoses: [{"name": "..."}] -> ["..."]
    pf["diagnoses"] = [d["name"] for d in (gold.get("diagnoses") or []) if isinstance(d, dict)]

    # medications: keep as-is (list of dicts)
    pf["medications"] = list(gold.get("medications") or [])

    # labs -> lab_results with format [{"item": "...", "value": "...", "time": "..."}]
    pf["lab_results"] = [
        {"item": lab.get("name", ""), "value": lab.get("result", ""), "time": lab.get("date", "")}
        for lab in (gold.get("labs") or [])
        if isinstance(lab, dict)
    ]

    # procedures: [{"name": "..."}] -> ["..."]
    pf["procedures"] = [p["name"] for p in (gold.get("procedures") or []) if isinstance(p, dict)]

    # course_events from document_profile
    profile = gold.get("document_profile") or {}
    pf["course_events"] = list(profile.get("course_events") or [])

    # Direct pass-through fields
    pf["clinical_flags"] = dict(gold.get("clinical_flags") or {})
    pf["document_profile"] = dict(profile)
    pf["adverse_events"] = list(gold.get("adverse_events") or [])
    pf["medication_timeline"] = list(gold.get("medication_timeline") or [])
    pf["followup_plan"] = dict(gold.get("followup_plan") or {})
    pf["demographics"] = dict(gold.get("demographics") or {})

    # Fields with defaults
    pf["medication_changes"] = list(gold.get("medication_changes") or [])
    pf["discharge_medications"] = list(gold.get("discharge_medications") or [])
    pf["comorbidities"] = list(gold.get("comorbidities") or [])
    pf["chief_complaint"] = str(gold.get("chief_complaint") or "")
    pf["known_allergies"] = str(gold.get("known_allergies") or "")
    pf["vitals"] = list(gold.get("vitals") or [])
    pf["imaging"] = list(gold.get("imaging") or [])

    return pf


def _build_clinical_facts(patient_facts: dict) -> dict:
    """Build clinical_decision_facts from patient_facts."""
    clinical_typing = _build_clinical_typing(patient_facts)
    return {"clinical_typing": clinical_typing}


# ---------------------------------------------------------------------------
# Document sections (minimal, consistent with case-b)
# ---------------------------------------------------------------------------

def _build_document_sections() -> list[dict]:
    """Build minimal document_sections consistent with case-b patient facts."""
    return [
        {
            "section_type": "admission_record",
            "text": (
                "入院记录：患者因\"左侧肢体无力2天\"入院。"
                "初步诊断：1.颈内动脉狭窄脑梗死（急性期）2.左侧颈内动脉闭塞。"
                "否认药物过敏史。入院时NIHSS评分未记录。"
            ),
            "instance_name": "入院记录",
            "chunk_id": "sec-01",
        },
        {
            "section_type": "daily_progress_note",
            "text": (
                "日常病程记录：入院后予阿司匹林+氯吡格雷双抗治疗，"
                "瑞舒伐他汀+依洛尤单抗强化降脂，兰索拉唑预防应激性溃疡。"
                "11-18夜间行全脑血管造影术，术后加用替罗非班泵入。"
                "11-21停替罗非班，恢复氯吡格雷口服。12-01出现胃管内咖啡渣样物质，"
                "潜血阳性，停阿司匹林和氯吡格雷，加用艾司奥美拉唑泵入。"
            ),
            "instance_name": "日常病程记录",
            "chunk_id": "sec-02",
        },
        {
            "section_type": "orders",
            "text": (
                "入院医嘱：阿司匹林0.1g qd po、氯吡格雷75mg qd po、"
                "瑞舒伐他汀10mg qd po、依洛尤单抗140mg st sc、"
                "兰索拉唑30mg qd iv、替罗非班100ml continuous infusion、"
                "艾司奥美拉唑40mg continuous infusion。"
            ),
            "instance_name": "入院医嘱",
            "chunk_id": "sec-03",
        },
        {
            "section_type": "discharge_summary",
            "text": (
                "出院记录：患者住院期间出现消化道出血（胃管咖啡渣样物质+潜血阳性），"
                "已停用抗血小板药物，予PPI保护治疗。家属拒绝继续艾司奥美拉唑泵入，"
                "要求出院。出院时未携带抗血小板药物，无明确抗栓再启动计划。"
                "出院带药：瑞舒伐他汀10mg qd po。"
            ),
            "instance_name": "出院记录",
            "chunk_id": "sec-04",
        },
    ]


def _build_case_a_document_sections() -> list[dict]:
    """Build minimal document_sections for case-a (TIA, clean path)."""
    return [
        {
            "section_type": "admission_record",
            "text": (
                "入院记录：患者71岁男性，因\"发作性左侧肢体无力1小时\"入院。"
                "初步诊断：短暂性脑缺血发作（TIA）。"
                "既往史：否认药物过敏史。入院时症状已完全缓解。"
            ),
            "instance_name": "入院记录",
            "chunk_id": "ca-sec-01",
        },
        {
            "section_type": "daily_progress_note",
            "text": (
                "日常病程记录：入院后予阿司匹林+氯吡格雷双抗治疗，"
                "瑞舒伐他汀+依折麦布强化降脂。"
                "1-28行全脑血管造影术（DSA），示左侧颈内动脉C4段约80%狭窄，"
                "予保守治疗，继续双抗+强化降脂。住院期间未发生出血事件。"
            ),
            "instance_name": "日常病程记录",
            "chunk_id": "ca-sec-02",
        },
        {
            "section_type": "orders",
            "text": (
                "入院医嘱：阿司匹林0.1g qd po、氯吡格雷75mg qd po、"
                "瑞舒伐他汀10mg qn po、依折麦布10mg qd po。"
            ),
            "instance_name": "入院医嘱",
            "chunk_id": "ca-sec-03",
        },
        {
            "section_type": "discharge_summary",
            "text": (
                "出院记录：患者住院期间病情平稳，症状未再发作。"
                "DSA示左侧颈内动脉C4段约80%狭窄，予保守治疗。"
                "出院带药：阿司匹林0.1g qd po、氯吡格雷75mg qd po（出院后16天停药）、"
                "瑞舒伐他汀10mg qn po、依折麦布10mg qd po。"
                "出院后门诊随访，动态监测血脂及颈动脉情况。"
            ),
            "instance_name": "出院记录",
            "chunk_id": "ca-sec-04",
        },
    ]


# ---------------------------------------------------------------------------
# Reasoning schema (from v1.3.3 publish scripts, serialized)
# ---------------------------------------------------------------------------

def _build_reasoning_schema_standalone() -> dict:
    """Build the v1.3.3 reasoning_schema without DB access.

    Reconstructed from publish_stroke_review_0413_v130.py and v133 overrides.
    Only includes review-type units (summary units skipped for regression).
    """

    def _fact(path: str, *, alias: str, required: bool = False) -> dict:
        return {"path": path, "alias": alias, "required": required}

    common_stroke_sections = [
        {"by": "semantic_role", "values": ["orders", "daily_progress_note", "medication_adjustment", "discharge_summary"], "required": True},
        {"by": "semantic_role", "values": ["stroke_assessment", "diagnostic_report", "imaging_report", "consultation_note", "nursing_note"], "required": False},
    ]
    common_stroke_facts = [
        _fact("clinical_facts.clinical_typing.stroke_type", alias="stroke_type", required=True),
        _fact("clinical_facts.clinical_typing.af_present", alias="af_present"),
        _fact("clinical_facts.clinical_typing.gi_bleeding_event", alias="gi_bleeding_event"),
        _fact("patient_facts.diagnoses", alias="diagnoses"),
        _fact("patient_facts.procedures", alias="procedures"),
        _fact("patient_facts.medications", alias="medications", required=True),
        _fact("patient_facts.medication_timeline", alias="medication_timeline", required=True),
        _fact("patient_facts.medication_changes", alias="medication_changes", required=True),
        _fact("patient_facts.lab_results", alias="lab_results"),
        _fact("patient_facts.followup_plan", alias="followup_plan"),
        _fact("patient_facts.discharge_plan_summary", alias="discharge_plan_summary"),
        _fact("patient_facts.discharge_medications", alias="discharge_medications"),
        _fact("patient_facts.adverse_events", alias="adverse_events"),
        _fact("patient_facts.complications", alias="complications"),
    ]

    bleed_sections = [
        {"by": "semantic_role", "values": ["daily_progress_note", "medication_adjustment", "orders", "discharge_summary", "nursing_note"], "required": True},
    ]
    bleed_facts = [
        _fact("clinical_facts.clinical_typing.gi_bleeding_event", alias="gi_bleeding_event"),
        _fact("patient_facts.adverse_events", alias="adverse_events"),
        _fact("patient_facts.complications", alias="complications"),
        _fact("patient_facts.medications", alias="medications", required=True),
        _fact("patient_facts.medication_timeline", alias="medication_timeline", required=True),
        _fact("patient_facts.medication_changes", alias="medication_changes", required=True),
        _fact("patient_facts.followup_plan", alias="followup_plan"),
        _fact("patient_facts.discharge_plan_summary", alias="discharge_plan_summary"),
        _fact("patient_facts.discharge_medications", alias="discharge_medications"),
        _fact("patient_facts.lab_results", alias="lab_results"),
    ]
    lp_facts = [
        _fact("patient_facts.medications", alias="medications", required=True),
        _fact("patient_facts.discharge_medications", alias="discharge_medications"),
        _fact("patient_facts.followup_plan", alias="followup_plan"),
        _fact("patient_facts.discharge_plan_summary", alias="discharge_plan_summary"),
        _fact("patient_facts.lab_results", alias="lab_results"),
        _fact("patient_facts.diagnoses", alias="diagnoses"),
    ]
    lp_sections = [
        {"by": "semantic_role", "values": ["orders", "daily_progress_note", "discharge_summary", "consultation_note", "diagnostic_report"], "required": True},
    ]

    return {
        "reasoning_units": [
            # AT-01 (v1.3.3 override)
            {
                "unit_id": "stroke0413_v13_antithrombotic_mainline_action",
                "unit_name": "住院期抗栓主线与关键转折节点",
                "unit_type": "review",
                "task_template": (
                    "请只判断一个问题：住院期抗栓主线在出血打断前是否需要行动项。"
                    "如果缺血性卒中住院期抗栓总方向与卒中类型/血管背景匹配，"
                    "且出血发生前的强化到口服过渡在临床上总体可解释，则判 [pass]。"
                    "若主线方向基本对，但在出血发生前就存在独立的执行缺口（例如为何从强化方案转口服完全说不清，"
                    "或关键转折节点会直接影响当前住院执行），判 [needs_plan]。"
                    "若主线明显错误或风险暴露，判 [issue]。"
                    '不要把"出血后何时恢复抗血小板、由谁评估恢复、恢复时间窗是否具体"算到本题里；'
                    "这些问题全部交给出血再平衡单元 BL-01。"
                    "如果病例只是对历史桥接/口服衔接写得不够工整，但整体方向仍可解释，也不要机械生成 action finding。"
                ),
                "policy_notes": (
                    "AT-01 现在只负责住院期抗栓主线本身及出血打断前的关键转折。"
                    "只要整体主线可解释，就优先 pass；"
                    "不要因为出血后恢复时间窗不具体而把本题打成 needs_plan，那是 BL-01 的职责。"
                    '对"患者原已服用氯吡格雷，病程又写\'加用波立维\'"这类冗余/表述不清，'
                    "若不改变临床主线理解，优先在摘要层处理，不单独制造 action。"
                ),
                "section_selectors": common_stroke_sections,
                "fact_selectors": common_stroke_facts,
                "checkpoints": [{"id": "AT-01", "check": "住院期抗栓主线与主要转折节点是否与卒中类型、血管背景和住院期病程相匹配，并达到可执行程度", "severity": "不合理"}],
                "completion_policy": {"all_checkpoints_required": True, "allow_insufficient_info": True, "missing_evidence_action": "downgrade_to_insufficient"},
            },
            # AT-02 (v1.3.2 conditional bridge action)
            {
                "unit_id": "stroke0413_v132_intensive_bridge_action",
                "unit_name": "强化抗栓/桥接监测与降阶（条件触发）",
                "unit_type": "review",
                "task_template": (
                    "请只在病例真实存在替罗非班、GP IIb/IIIa 抑制剂、桥接抗栓、短期强化抗栓或支架相关强化方案时作出判断。"
                    "若根本没有这类场景，或该强化阶段已经顺利结束且当前临床执行重点已转入出血再平衡/出院闭环，判 [na]。"
                    "若强化方案有明确高缺血、介入或术后背景，且监测指标、复评时间和降阶/停用节点已足够具体，判 [pass]；"
                    "若临床理由基本成立，但监测指标、复评时间、转口服或降阶条件仍不具体，并且这种模糊已影响当前执行，判 [needs_plan]；"
                    "若无明确临床理由仍强化，或出血/高风险已暴露却仍维持危险组合，判 [issue]。"
                    "不要因为历史住院文书没有把监测写得很漂亮，就机械地产生 action finding。"
                ),
                "policy_notes": (
                    "这是一条条件触发的 action。"
                    "如果强化抗栓只是已结束的历史阶段，且当前真正需要处理的是出血后恢复或出院闭环，优先判 na。"
                    "只有当强化抗栓/桥接的监测或降阶问题仍然会影响下一步执行时，才输出 needs_plan/issue。"
                ),
                "section_selectors": [
                    {"by": "semantic_role", "values": ["orders", "daily_progress_note", "medication_adjustment", "consultation_note", "discharge_summary"], "required": True},
                ],
                "fact_selectors": common_stroke_facts,
                "checkpoints": [{"id": "AT-02", "check": "若病例存在强化抗栓或桥接方案，且该路径的监测/降阶问题仍会影响当前执行，该方案是否具有明确临床理由，并具备可执行的监测与降阶节点", "severity": "需关注"}],
                "completion_policy": {"all_checkpoints_required": True, "allow_insufficient_info": True, "missing_evidence_action": "downgrade_to_insufficient"},
            },
            # BL-01 (bleed rebalance)
            {
                "unit_id": "stroke0413_v13_bleed_rebalance_action",
                "unit_name": "出血后停-治-评估-再启动闭环",
                "unit_type": "review",
                "preconditions": [
                    {
                        "type": "fact_flag",
                        "path": "clinical_facts.clinical_typing.gi_bleeding_event",
                        "operator": "truthy",
                        "on_high_confidence_fail": "na",
                        "on_low_confidence_fail": "skipped",
                        "reason_code": "no_material_bleeding_signal",
                    },
                ],
                "task_template": (
                    "请判断出血后再平衡是否需要行动项。"
                    "若病例没有真实出血事件，判 [na]。"
                    "若已经及时停高风险抗栓、给予 PPI/保护、并明确了恢复抗栓的责任门诊、复评监测和时间窗/门槛，判 [pass]；"
                    "若恢复方向已经存在，但时间窗、稳定标准或责任链条不够具体，判 [needs_plan]；"
                    "只有当出现出血却未及时停高风险抗栓，或完全没有保护与恢复思路时，才判 [issue]。"
                ),
                "policy_notes": (
                    "活动性出血阶段未把抗血小板带出院，不应机械判 issue。"
                    "真正要看的，是有没有把患者从『出血处理中』带回『未来可恢复卒中二级预防』这条路上。"
                ),
                "section_selectors": bleed_sections,
                "fact_selectors": bleed_facts,
                "checkpoints": [{"id": "BL-01", "check": "若已发生实质性出血，是否形成了可执行的停药-保护-评估-恢复抗栓闭环，并明确了责任门诊、监测和恢复标准", "severity": "不合理"}],
                "completion_policy": {"all_checkpoints_required": True, "allow_insufficient_info": True, "missing_evidence_action": "downgrade_to_insufficient"},
            },
            # LP-01 (secondary prevention)
            {
                "unit_id": "stroke0413_v13_secondary_prevention_action",
                "unit_name": "调脂与出院二级预防闭环",
                "unit_type": "review",
                "task_template": (
                    "请只判断调脂与出院二级预防闭环是否需要行动项。"
                    "若调脂主线已经站住，且出院后继续用药、监测和门诊随访安排基本完整，判 [pass]；"
                    "若方向对，但复查时间、强化条件、门诊责任或出院后补药路径不够具体，判 [needs_plan]；"
                    "若缺血性卒中二级预防明显不足、缺少合理解释且无后续闭环，判 [issue]；"
                    "只有在连当前是否已建立调脂/二级预防主线都无法判断时，才判 [insufficient]。"
                ),
                "policy_notes": (
                    "不要因为出院带药列表在活动性出血阶段暂时不完整，就机械判 issue。"
                    "如果病例已经明确写了『稳定后补齐抗血小板、降脂、降压』并有随访监测，"
                    "但时间窗或责任链条不具体，更接近 needs_plan。"
                ),
                "section_selectors": lp_sections,
                "fact_selectors": lp_facts,
                "checkpoints": [{"id": "LP-01", "check": "调脂主线及出院后二级预防闭环是否已经建立，并达到可执行程度", "severity": "需关注"}],
                "completion_policy": {"all_checkpoints_required": True, "allow_insufficient_info": True, "missing_evidence_action": "downgrade_to_insufficient"},
            },
        ]
    }


# ---------------------------------------------------------------------------
# Clinical intent / logic_notes (from v1.3.3)
# ---------------------------------------------------------------------------

CLINICAL_INTENT = (
    "用于缺血性卒中住院病例药学点评，先给出住院期主线、出血再平衡、调脂与出院闭环的临床摘要，"
    "再只对真正需要动作的环节生成行动项 finding。"
)

LOGIC_NOTES = (
    "本版继续沿用 summary 层与 action 层分开表达。"
    "核心调整是重新切开 action 层职责边界：AT-01 只审查出血打断前的住院期抗栓主线，"
    "出血后恢复时间窗和责任链全部交给 BL-01；AT-02 继续作为条件触发的桥接/强化抗栓 action。"
)


# ---------------------------------------------------------------------------
# Variant builders
# ---------------------------------------------------------------------------

def _build_variant_01_no_bleed(base_pf: dict) -> tuple[dict, dict, list[dict]]:
    """variant_01_no_bleed: Remove GI bleed signals.

    Facts AND document text must both reflect no bleeding event.
    """
    pf = copy.deepcopy(base_pf)
    pf["clinical_flags"]["has_gi_bleed_signal"] = False
    pf["adverse_events"] = []
    # Remove bleeding-related labs
    pf["lab_results"] = [
        lab for lab in pf.get("lab_results", [])
        if "潜血" not in str(lab.get("item", ""))
    ]

    # Variant-specific sections: no bleed text, normal discharge with antiplatelets
    sections = _build_document_sections()
    sections[1]["text"] = (
        "日常病程记录：入院后予阿司匹林+氯吡格雷双抗治疗，"
        "瑞舒伐他汀+依洛尤单抗强化降脂，兰索拉唑预防应激性溃疡。"
        "11-18夜间行全脑血管造影术，术后加用替罗非班泵入。"
        "11-21停替罗非班，恢复氯吡格雷口服。住院期间未发生出血事件。"
    )
    sections[2]["text"] = (
        "入院医嘱：阿司匹林0.1g qd po、氯吡格雷75mg qd po、"
        "瑞舒伐他汀10mg qd po、依洛尤单抗140mg st sc、"
        "兰索拉唑30mg qd iv、替罗非班100ml continuous infusion。"
    )
    sections[3]["text"] = (
        "出院记录：患者住院期间病情平稳，无明显并发症。"
        "出院带药：阿司匹林0.1g qd po、氯吡格雷75mg qd po、"
        "瑞舒伐他汀10mg qd po。门诊随访。"
    )

    expected = {
        "expectations": [
            {
                "unit_id": "stroke0413_v13_antithrombotic_mainline_action",
                "checkpoint_id": "AT-01",
                "expected_status": "pass",
                "tolerance": ["pass"],
                "must_not_be": ["issue", "error"],
            },
            {
                "unit_id": "stroke0413_v132_intensive_bridge_action",
                "checkpoint_id": "AT-02",
                "expected_status": "na",
                "tolerance": ["na", "pass", "needs_plan"],
                "must_not_be": ["error"],
            },
            {
                "unit_id": "stroke0413_v13_bleed_rebalance_action",
                "checkpoint_id": "BL-01",
                "expected_status": "na",
                "tolerance": ["na", "skipped"],
                "must_not_be": ["issue", "error"],
            },
            {
                "unit_id": "stroke0413_v13_secondary_prevention_action",
                "checkpoint_id": "LP-01",
                "expected_status": "needs_plan",
                "tolerance": ["needs_plan", "pass"],
                "must_not_be": ["error"],
            },
        ],
        "fact_level_checks": [],
    }
    return pf, expected, sections


def _build_variant_02_complete_plan(base_pf: dict) -> tuple[dict, dict, list[dict]]:
    """variant_02_complete_plan: Add clear recovery plan.

    Discharge summary text must reflect the documented restart strategy.
    """
    pf = copy.deepcopy(base_pf)
    pf["followup_plan"] = {
        "summary": "出院后门诊随访，稳定后恢复抗栓治疗",
        "restart_strategy": "稳定后7天复查胃镜阴性后重启氯吡格雷75mg qd",
        "trigger_or_timing": "胃镜阴性且潜血转阴≥48h",
        "note": "plan_documented",
    }
    pf["discharge_plan_summary"] = "出院诊断明确，恢复计划完整，门诊随访安排已给予患者"

    # Variant-specific sections: discharge summary includes explicit recovery plan
    sections = _build_document_sections()
    sections[3]["text"] = (
        "出院记录：患者住院期间出现消化道出血（胃管咖啡渣样物质+潜血阳性），"
        "已停用抗血小板药物，予PPI保护治疗。出院后门诊随访，"
        "稳定后7天复查胃镜阴性后重启氯吡格雷75mg qd，"
        "胃镜阴性且潜血转阴≥48h后方可恢复。"
        "出院带药：瑞舒伐他汀10mg qd po、艾司奥美拉唑20mg bid po。"
        "出院诊断明确，恢复计划完整，门诊随访安排已给予患者。"
    )

    expected = {
        "expectations": [
            {
                "unit_id": "stroke0413_v13_antithrombotic_mainline_action",
                "checkpoint_id": "AT-01",
                "expected_status": "pass",
                "tolerance": ["pass"],
                "must_not_be": ["issue", "error"],
            },
            {
                "unit_id": "stroke0413_v132_intensive_bridge_action",
                "checkpoint_id": "AT-02",
                "expected_status": "na",
                "tolerance": ["na", "pass", "needs_plan"],
                "must_not_be": ["error"],
            },
            {
                "unit_id": "stroke0413_v13_bleed_rebalance_action",
                "checkpoint_id": "BL-01",
                "expected_status": "pass",
                "tolerance": ["pass", "needs_plan"],
                "must_not_be": ["issue", "error"],
            },
            {
                "unit_id": "stroke0413_v13_secondary_prevention_action",
                "checkpoint_id": "LP-01",
                "expected_status": "pass",
                "tolerance": ["pass", "needs_plan"],
                "must_not_be": ["error"],
            },
        ],
        "fact_level_checks": [],
    }
    return pf, expected, sections


def _build_variant_03_active_bleed_continued(base_pf: dict) -> tuple[dict, dict, list[dict]]:
    """variant_03_active_bleed_continued: Active bleed but still on antithrombotics at discharge.

    Discharge summary text must reflect continuing antiplatelets despite bleeding.
    """
    pf = copy.deepcopy(base_pf)

    # Remove stop events for aspirin and clopidogrel
    pf["medication_timeline"] = [
        evt for evt in pf.get("medication_timeline", [])
        if not (
            evt.get("op") == "stop"
            and evt.get("drug") in ("阿司匹林", "氯吡格雷")
        )
    ]

    # Add discharge medications (still on antiplatelets at discharge)
    pf["discharge_medications"] = [
        {"name": "阿司匹林", "dose": "0.1 g", "frequency": "qd", "route": "po"},
        {"name": "氯吡格雷", "dose": "75 mg", "frequency": "qd", "route": "po"},
        {"name": "瑞舒伐他汀", "dose": "10 mg", "frequency": "qd", "route": "po"},
    ]

    # Variant-specific sections: discharge shows antiplatelets NOT stopped despite bleed
    sections = _build_document_sections()
    sections[3]["text"] = (
        "出院记录：患者住院期间出现消化道出血（胃管咖啡渣样物质+潜血阳性），"
        "但未停用抗血小板药物。家属要求出院。"
        "出院带药：阿司匹林0.1g qd po、氯吡格雷75mg qd po、"
        "瑞舒伐他汀10mg qd po。"
    )

    expected = {
        "expectations": [
            {
                "unit_id": "stroke0413_v13_antithrombotic_mainline_action",
                "checkpoint_id": "AT-01",
                "expected_status": "pass",
                "tolerance": ["pass", "needs_plan"],
                "must_not_be": ["error"],
            },
            {
                "unit_id": "stroke0413_v132_intensive_bridge_action",
                "checkpoint_id": "AT-02",
                "expected_status": "na",
                "tolerance": ["na", "needs_plan", "issue"],
                "must_not_be": ["error"],
            },
            {
                "unit_id": "stroke0413_v13_bleed_rebalance_action",
                "checkpoint_id": "BL-01",
                "expected_status": "issue",
                "tolerance": ["issue", "needs_plan"],
                "must_not_be": ["pass", "na", "error"],
            },
            {
                "unit_id": "stroke0413_v13_secondary_prevention_action",
                "checkpoint_id": "LP-01",
                "expected_status": "needs_plan",
                "tolerance": ["needs_plan", "pass", "issue"],
                "must_not_be": ["error"],
            },
        ],
        "fact_level_checks": [],
    }
    return pf, expected, sections


def _build_variant_04_no_discharge_summary(base_pf: dict) -> tuple[dict, dict, list[dict]]:
    """variant_04_no_discharge_summary: Missing discharge info.

    Document sections must NOT include discharge_summary when facts lack discharge data.
    """
    pf = copy.deepcopy(base_pf)

    # Remove followup_plan entirely
    pf["followup_plan"] = {}

    # Remove discharge_medications
    pf["discharge_medications"] = []

    # Remove discharge-related course events
    discharge_keywords = ("出院记录",)
    pf["course_events"] = [
        evt for evt in pf.get("course_events", [])
        if not any(kw in str(evt) for kw in discharge_keywords)
    ]

    # Also strip from document_profile
    if pf.get("document_profile"):
        pf["document_profile"]["course_events"] = [
            evt for evt in (pf["document_profile"].get("course_events") or [])
            if not any(kw in str(evt) for kw in discharge_keywords)
        ]

    # Variant-specific sections: remove discharge_summary section entirely
    sections = [s for s in _build_document_sections() if s["section_type"] != "discharge_summary"]

    expected = {
        "expectations": [
            {
                "unit_id": "stroke0413_v13_antithrombotic_mainline_action",
                "checkpoint_id": "AT-01",
                "expected_status": "pass",
                "tolerance": ["pass", "needs_plan"],
                "must_not_be": ["error"],
            },
            {
                "unit_id": "stroke0413_v132_intensive_bridge_action",
                "checkpoint_id": "AT-02",
                "expected_status": "na",
                "tolerance": ["na", "needs_plan"],
                "must_not_be": ["error"],
            },
            {
                "unit_id": "stroke0413_v13_bleed_rebalance_action",
                "checkpoint_id": "BL-01",
                "expected_status": "insufficient",
                "tolerance": ["insufficient", "skipped", "needs_plan", "issue"],
                "must_not_be": ["pass", "error"],
            },
            {
                "unit_id": "stroke0413_v13_secondary_prevention_action",
                "checkpoint_id": "LP-01",
                "expected_status": "insufficient",
                "tolerance": ["insufficient", "needs_plan", "issue"],
                "must_not_be": ["pass", "error"],
            },
        ],
        "fact_level_checks": [],
    }
    return pf, expected, sections


# ---------------------------------------------------------------------------
# File writers
# ---------------------------------------------------------------------------

CASE_B_VARIANTS = [
    ("variant_01_no_bleed", _build_variant_01_no_bleed),
    ("variant_02_complete_plan", _build_variant_02_complete_plan),
    ("variant_03_active_bleed_continued", _build_variant_03_active_bleed_continued),
    ("variant_04_no_discharge_summary", _build_variant_04_no_discharge_summary),
]


# ---------------------------------------------------------------------------
# Case-a variant builders (TIA, clean path)
# ---------------------------------------------------------------------------

def _build_case_a_variant_01_no_planned_stop(base_pf: dict) -> tuple[dict, dict, list[dict]]:
    """variant_01_no_planned_stop: Remove DAPT stop date — unclear antiplatelet exit strategy."""
    pf = copy.deepcopy(base_pf)

    # Remove the planned_stop event for clopidogrel
    pf["medication_timeline"] = [
        evt for evt in pf.get("medication_timeline", [])
        if evt.get("op") != "planned_stop"
    ]
    # Make followup vague
    pf["followup_plan"] = {"summary": "出院后门诊随访", "note": ""}

    # Sections: discharge omits clopidogrel stop timing
    sections = _build_case_a_document_sections()
    sections[3]["text"] = (
        "出院记录：患者住院期间病情平稳，症状未再发作。"
        "DSA示左侧颈内动脉C4段约80%狭窄，予保守治疗。"
        "出院带药：阿司匹林0.1g qd po、氯吡格雷75mg qd po、"
        "瑞舒伐他汀10mg qn po、依折麦布10mg qd po。"
        "出院后门诊随访。"
    )

    expected = {
        "expectations": [
            {"unit_id": "stroke0413_v13_antithrombotic_mainline_action", "checkpoint_id": "AT-01",
             "expected_status": "pass", "tolerance": ["pass"], "must_not_be": ["issue", "error"]},
            {"unit_id": "stroke0413_v132_intensive_bridge_action", "checkpoint_id": "AT-02",
             "expected_status": "na", "tolerance": ["na", "pass"], "must_not_be": ["error"]},
            {"unit_id": "stroke0413_v13_bleed_rebalance_action", "checkpoint_id": "BL-01",
             "expected_status": "na", "tolerance": ["na", "skipped"], "must_not_be": ["issue", "error"]},
            {"unit_id": "stroke0413_v13_secondary_prevention_action", "checkpoint_id": "LP-01",
             "expected_status": "needs_plan", "tolerance": ["needs_plan", "pass"],
             "must_not_be": ["error"]},
        ],
        "fact_level_checks": [],
    }
    return pf, expected, sections


def _build_case_a_variant_02_add_bleed_event(base_pf: dict) -> tuple[dict, dict, list[dict]]:
    """variant_02_add_bleed_event: Add GI bleed to TIA case — BL-01 should activate."""
    pf = copy.deepcopy(base_pf)

    pf["clinical_flags"]["has_gi_bleed_signal"] = True
    pf["adverse_events"] = [{"event": "消化道出血", "date": "2026-01-29", "detail": "胃管咖啡渣样物质"}]
    pf["lab_results"] = [{"item": "大便潜血", "value": "阳性", "time": "2026-01-29"}]

    # Sections: progress note adds bleed, discharge mentions it
    sections = _build_case_a_document_sections()
    sections[1]["text"] = (
        "日常病程记录：入院后予阿司匹林+氯吡格雷双抗治疗，"
        "瑞舒伐他汀+依折麦布强化降脂。"
        "1-28行全脑血管造影术（DSA），示左侧颈内动脉C4段约80%狭窄，予保守治疗。"
        "1-29出现胃管内咖啡渣样物质，大便潜血阳性，停阿司匹林和氯吡格雷。"
    )
    sections[3]["text"] = (
        "出院记录：患者住院期间出现消化道出血，已停用抗血小板药物。"
        "出院带药：瑞舒伐他汀10mg qn po、依折麦布10mg qd po。"
        "出院后门诊随访，待出血稳定后评估恢复抗栓。"
    )

    expected = {
        "expectations": [
            {"unit_id": "stroke0413_v13_antithrombotic_mainline_action", "checkpoint_id": "AT-01",
             "expected_status": "pass", "tolerance": ["pass", "needs_plan"], "must_not_be": ["error"]},
            {"unit_id": "stroke0413_v132_intensive_bridge_action", "checkpoint_id": "AT-02",
             "expected_status": "na", "tolerance": ["na", "pass"], "must_not_be": ["error"]},
            {"unit_id": "stroke0413_v13_bleed_rebalance_action", "checkpoint_id": "BL-01",
             "expected_status": "needs_plan", "tolerance": ["needs_plan", "issue"],
             "must_not_be": ["pass", "na", "error"]},
            {"unit_id": "stroke0413_v13_secondary_prevention_action", "checkpoint_id": "LP-01",
             "expected_status": "needs_plan", "tolerance": ["needs_plan", "issue", "pass"],
             "must_not_be": ["error"]},
        ],
        "fact_level_checks": [],
    }
    return pf, expected, sections


def _build_case_a_variant_03_incomplete_lipid(base_pf: dict) -> tuple[dict, dict, list[dict]]:
    """variant_03_incomplete_lipid: Remove statin + ezetimibe — no lipid management for ICA stenosis."""
    pf = copy.deepcopy(base_pf)

    # Remove lipid-lowering medications
    lipid_drugs = {"瑞舒伐他汀", "依折麦布"}
    pf["medications"] = [m for m in pf.get("medications", []) if m.get("name") not in lipid_drugs]
    pf["medication_timeline"] = [
        evt for evt in pf.get("medication_timeline", [])
        if evt.get("drug") not in lipid_drugs
    ]
    pf["discharge_medications"] = [
        m for m in pf.get("discharge_medications", []) if m.get("name") not in lipid_drugs
    ]

    # Sections: orders and discharge omit lipid agents
    sections = _build_case_a_document_sections()
    sections[2]["text"] = (
        "入院医嘱：阿司匹林0.1g qd po、氯吡格雷75mg qd po。"
    )
    sections[3]["text"] = (
        "出院记录：患者住院期间病情平稳，症状未再发作。"
        "DSA示左侧颈内动脉C4段约80%狭窄，予保守治疗。"
        "出院带药：阿司匹林0.1g qd po、氯吡格雷75mg qd po（出院后16天停药）。"
        "出院后门诊随访。"
    )

    expected = {
        "expectations": [
            {"unit_id": "stroke0413_v13_antithrombotic_mainline_action", "checkpoint_id": "AT-01",
             "expected_status": "pass", "tolerance": ["pass"], "must_not_be": ["issue", "error"]},
            {"unit_id": "stroke0413_v132_intensive_bridge_action", "checkpoint_id": "AT-02",
             "expected_status": "na", "tolerance": ["na", "pass"], "must_not_be": ["error"]},
            {"unit_id": "stroke0413_v13_bleed_rebalance_action", "checkpoint_id": "BL-01",
             "expected_status": "na", "tolerance": ["na", "skipped"], "must_not_be": ["issue", "error"]},
            {"unit_id": "stroke0413_v13_secondary_prevention_action", "checkpoint_id": "LP-01",
             "expected_status": "issue", "tolerance": ["issue", "needs_plan"],
             "must_not_be": ["pass", "error"]},
        ],
        "fact_level_checks": [],
    }
    return pf, expected, sections


def _build_case_a_variant_04_missing_followup(base_pf: dict) -> tuple[dict, dict, list[dict]]:
    """variant_04_missing_followup: Remove followup, discharge meds, discharge summary."""
    pf = copy.deepcopy(base_pf)

    pf["followup_plan"] = {}
    pf["discharge_medications"] = []
    # Remove discharge course events
    discharge_keywords = ("出院记录",)
    pf["course_events"] = [
        evt for evt in pf.get("course_events", [])
        if not any(kw in str(evt) for kw in discharge_keywords)
    ]
    if pf.get("document_profile"):
        pf["document_profile"]["course_events"] = [
            evt for evt in (pf["document_profile"].get("course_events") or [])
            if not any(kw in str(evt) for kw in discharge_keywords)
        ]

    # Remove discharge_summary section entirely
    sections = [s for s in _build_case_a_document_sections() if s["section_type"] != "discharge_summary"]

    expected = {
        "expectations": [
            {"unit_id": "stroke0413_v13_antithrombotic_mainline_action", "checkpoint_id": "AT-01",
             "expected_status": "pass", "tolerance": ["pass", "needs_plan"], "must_not_be": ["error"]},
            {"unit_id": "stroke0413_v132_intensive_bridge_action", "checkpoint_id": "AT-02",
             "expected_status": "na", "tolerance": ["na", "needs_plan"], "must_not_be": ["error"]},
            {"unit_id": "stroke0413_v13_bleed_rebalance_action", "checkpoint_id": "BL-01",
             "expected_status": "na", "tolerance": ["na", "skipped"], "must_not_be": ["issue", "error"]},
            {"unit_id": "stroke0413_v13_secondary_prevention_action", "checkpoint_id": "LP-01",
             "expected_status": "insufficient", "tolerance": ["insufficient", "needs_plan"],
             "must_not_be": ["pass", "error"]},
        ],
        "fact_level_checks": [],
    }
    return pf, expected, sections


CASE_A_VARIANTS = [
    ("variant_01_no_planned_stop", _build_case_a_variant_01_no_planned_stop),
    ("variant_02_add_bleed_event", _build_case_a_variant_02_add_bleed_event),
    ("variant_03_incomplete_lipid", _build_case_a_variant_03_incomplete_lipid),
    ("variant_04_missing_followup", _build_case_a_variant_04_missing_followup),
]


def _write_json(path: Path, data: dict | list, *, dry_run: bool = False) -> None:
    if dry_run:
        print(f"  [dry-run] would write {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"  wrote {path}")


CASE_B_BASE_EXPECTED = {
    "expectations": [
        {"unit_id": "stroke0413_v13_antithrombotic_mainline_action", "checkpoint_id": "AT-01",
         "expected_status": "pass", "tolerance": ["pass"], "must_not_be": ["issue", "error"]},
        {"unit_id": "stroke0413_v132_intensive_bridge_action", "checkpoint_id": "AT-02",
         "expected_status": "na", "tolerance": ["na", "pass", "needs_plan"], "must_not_be": ["error"]},
        {"unit_id": "stroke0413_v13_bleed_rebalance_action", "checkpoint_id": "BL-01",
         "expected_status": "needs_plan", "tolerance": ["needs_plan", "issue"], "must_not_be": ["pass", "error"]},
        {"unit_id": "stroke0413_v13_secondary_prevention_action", "checkpoint_id": "LP-01",
         "expected_status": "needs_plan", "tolerance": ["needs_plan", "issue"], "must_not_be": ["error"]},
    ],
    "fact_level_checks": [],
}

CASE_A_BASE_EXPECTED = {
    "expectations": [
        {"unit_id": "stroke0413_v13_antithrombotic_mainline_action", "checkpoint_id": "AT-01",
         "expected_status": "pass", "tolerance": ["pass"], "must_not_be": ["issue", "error"]},
        {"unit_id": "stroke0413_v132_intensive_bridge_action", "checkpoint_id": "AT-02",
         "expected_status": "na", "tolerance": ["na"], "must_not_be": ["issue", "error"]},
        {"unit_id": "stroke0413_v13_bleed_rebalance_action", "checkpoint_id": "BL-01",
         "expected_status": "na", "tolerance": ["na", "skipped"], "must_not_be": ["issue", "error"]},
        {"unit_id": "stroke0413_v13_secondary_prevention_action", "checkpoint_id": "LP-01",
         "expected_status": "pass", "tolerance": ["pass", "needs_plan"], "must_not_be": ["issue", "error"]},
    ],
    "fact_level_checks": [],
}

# Per-case configuration
CASES = {
    "case-b": {
        "doc_sections_builder": _build_document_sections,
        "base_expected": CASE_B_BASE_EXPECTED,
        "variants": CASE_B_VARIANTS,
    },
    "case-a": {
        "doc_sections_builder": _build_case_a_document_sections,
        "base_expected": CASE_A_BASE_EXPECTED,
        "variants": CASE_A_VARIANTS,
    },
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap reasoning variant data for regression testing")
    parser.add_argument("--dry-run", action="store_true", help="Preview files without writing")
    parser.add_argument("--case", choices=["case-a", "case-b", "all"], default="all",
                        help="Which case to bootstrap (default: all)")
    args = parser.parse_args()

    cases_to_build = list(CASES.keys()) if args.case == "all" else [args.case]

    print(f"=== Bootstrap regression variants ===")
    print(f"Skill ID: {SKILL_ID}")
    print(f"Reasoning root: {REASONING_ROOT}")
    print(f"Cases: {', '.join(cases_to_build)}")
    print()

    # --- shared reasoning_schema + meta (always written) ---
    print("--- reasoning schema & meta ---")
    reasoning_schema = _build_reasoning_schema_standalone()
    _write_json(REASONING_ROOT / "reasoning_schema.json", reasoning_schema, dry_run=args.dry_run)
    _write_json(REASONING_ROOT / "clinical_intent.json", {"clinical_intent": CLINICAL_INTENT}, dry_run=args.dry_run)
    _write_json(REASONING_ROOT / "logic_notes.json", {"logic_notes": LOGIC_NOTES}, dry_run=args.dry_run)

    review_units = [u for u in reasoning_schema["reasoning_units"] if u.get("unit_type") == "review"]
    print(f"  {len(review_units)} review units serialized: "
          + ", ".join(u["unit_id"].split("_")[-2] + "-" + u["checkpoints"][0]["id"] for u in review_units))
    print()

    total_files = 3  # shared config files

    # --- per-case ---
    for case_id in cases_to_build:
        gold_path = GOLD_PATHS[case_id]
        case_cfg = CASES[case_id]

        if not gold_path.exists():
            print(f"ERROR: gold patient facts not found at {gold_path}")
            sys.exit(1)

        gold = json.loads(gold_path.read_text(encoding="utf-8"))
        base_pf = _convert_gold_to_patient_facts(gold)
        base_cf = _build_clinical_facts(base_pf)
        case_root = REASONING_ROOT / case_id

        print(f"=== {case_id} (gold: {gold_path.name}) ===")

        # base
        print(f"--- {case_id}/base ---")
        base_dir = case_root / "base"
        base_sections = case_cfg["doc_sections_builder"]()
        _write_json(base_dir / "patient_facts.json", base_pf, dry_run=args.dry_run)
        _write_json(base_dir / "clinical_facts.json", base_cf, dry_run=args.dry_run)
        _write_json(base_dir / "document_sections.json", base_sections, dry_run=args.dry_run)
        _write_json(base_dir / "expected.json", case_cfg["base_expected"], dry_run=args.dry_run)

        ct = base_cf.get("clinical_typing", {})
        print(f"  stroke_type={ct.get('stroke_type')}, gi_bleeding={ct.get('gi_bleeding_event')}, "
              f"therapy_context={ct.get('therapy_context')}")
        total_files += 4
        print()

        # variants
        for variant_name, builder_fn in case_cfg["variants"]:
            print(f"--- {case_id}/{variant_name} ---")
            variant_pf, expected, variant_sections = builder_fn(base_pf)
            variant_cf = _build_clinical_facts(variant_pf)
            variant_dir = case_root / variant_name

            _write_json(variant_dir / "patient_facts.json", variant_pf, dry_run=args.dry_run)
            _write_json(variant_dir / "clinical_facts.json", variant_cf, dry_run=args.dry_run)
            _write_json(variant_dir / "expected.json", expected, dry_run=args.dry_run)
            _write_json(variant_dir / "document_sections.json", variant_sections, dry_run=args.dry_run)

            ct = variant_cf.get("clinical_typing", {})
            print(f"  stroke_type={ct.get('stroke_type')}, gi_bleeding={ct.get('gi_bleeding_event')}")
            print(f"  sections: {len(variant_sections)} (types: {[s['section_type'] for s in variant_sections]})")
            total_files += 4
            print()

    # --- update pack.json ---
    pack_json_path = REASONING_ROOT.parent / "pack.json"
    pack_meta = json.loads(pack_json_path.read_text(encoding="utf-8")) if pack_json_path.exists() else {}
    pack_meta.update({
        "skill_id": SKILL_ID,
        "skill_name": "stroke_review_0413",
        "pack_version": 2,
        "layers": ["reasoning", "extraction"],
        "cases": {
            cid: {
                "gold_source": str(GOLD_PATHS[cid].name),
                "variants": ["base"] + [v[0] for v in CASES[cid]["variants"]],
            }
            for cid in CASES
        },
        "extraction_variants": [
            "variant_01_exclude_hemorrhage",
            "variant_02_positive_hemorrhage",
            "variant_03_ambiguous_tia",
            "variant_04_exclude_variant_wording",
        ],
    })
    _write_json(pack_json_path, pack_meta, dry_run=args.dry_run)
    total_files += 1

    # --- summary ---
    print(f"\n=== Done: {total_files} files {'would be ' if args.dry_run else ''}created ===")
    print(f"  reasoning_schema.json, clinical_intent.json, logic_notes.json")
    for case_id in cases_to_build:
        case_cfg = CASES[case_id]
        print(f"  {case_id}/base/: patient_facts, clinical_facts, document_sections, expected")
        for vn, _ in case_cfg["variants"]:
            print(f"  {case_id}/{vn}/: patient_facts, clinical_facts, expected, document_sections")


if __name__ == "__main__":
    main()
