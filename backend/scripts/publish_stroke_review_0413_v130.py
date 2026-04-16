from __future__ import annotations

import argparse
import json
import uuid
from typing import Any

from app.core.database import dumps_json, execute, fetch_one, get_conn, loads_json, utc_now_iso
from app.schemas.reviews import CreateReviewRequest, RuntimeOptions
from app.services.clinical_method_bundle_service import (
    CLINICAL_CASE_RUNTIME_ADAPTER,
    build_clinical_method_bundle,
)
from app.services.review_service import create_review
from app.services.skill_service import create_skill_version, publish_version


SKILL_ID = "d84fdbc3-f37b-40a2-8a30-735b718497aa"
BLUEPRINT_PATH = (
    "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/clinical-skill-sources/"
    "stroke-review-0413-v1.3.0-blueprint.md"
)
DEFAULT_OWNER_USER_ID = "0e4039da-86f6-4705-8017-c33d7a84a8d7"
DEFAULT_CASE_ID = "db7a9621-b72b-48f5-b381-73ad5eaf9474"
DEFAULT_TEST_FILE_ID = "39db8719-e6d0-4318-8a43-d895a0791b00"


def _summary_unit(
    *,
    unit_id: str,
    unit_name: str,
    task_template: str,
    policy_notes: str,
    section_selectors: list[dict[str, Any]],
    fact_selectors: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "unit_id": unit_id,
        "unit_name": unit_name,
        "unit_type": "summary",
        "task_template": task_template,
        "policy_notes": policy_notes,
        "section_selectors": section_selectors,
        "fact_selectors": fact_selectors,
        "completion_policy": {
            "min_output_sections": 3,
            # Reuse existing quote-enforcement path for summary documents.
            "all_checkpoints_required": True,
        },
    }


def _review_unit(
    *,
    unit_id: str,
    unit_name: str,
    task_template: str,
    policy_notes: str,
    section_selectors: list[dict[str, Any]],
    fact_selectors: list[dict[str, Any]],
    checkpoint_id: str,
    checkpoint_text: str,
    severity: str = "不合理",
) -> dict[str, Any]:
    return {
        "unit_id": unit_id,
        "unit_name": unit_name,
        "unit_type": "review",
        "task_template": task_template,
        "policy_notes": policy_notes,
        "section_selectors": section_selectors,
        "fact_selectors": fact_selectors,
        "checkpoints": [
            {
                "id": checkpoint_id,
                "check": checkpoint_text,
                "severity": severity,
            }
        ],
        "completion_policy": {
            "all_checkpoints_required": True,
            "allow_insufficient_info": True,
            "missing_evidence_action": "downgrade_to_insufficient",
        },
    }


def _section_selectors(*roles: str, required: bool = True) -> list[dict[str, Any]]:
    return [{"by": "semantic_role", "values": list(roles), "required": required}]


def _fact(path: str, *, alias: str, required: bool = False) -> dict[str, Any]:
    return {"path": path, "alias": alias, "required": required}


def _load_prev_structured_context(conn: Any) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT clinical_intent, logic_notes, section_schema_json, facts_contract_json,
               report_template_json, authoring_meta_json, reasoning_schema_json
        FROM skill_versions
        WHERE skill_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (SKILL_ID,),
    )
    if not row:
        raise RuntimeError("sample skill not found")
    return {
        "section_schema": loads_json(row.get("section_schema_json"), None),
        "facts_contract": loads_json(row.get("facts_contract_json"), None),
        "report_template": loads_json(row.get("report_template_json"), None),
    }


def _build_reasoning_schema() -> dict[str, Any]:
    common_stroke_sections = [
        {
            "by": "semantic_role",
            "values": [
                "orders",
                "daily_progress_note",
                "medication_adjustment",
                "discharge_summary",
            ],
            "required": True,
        },
        {
            "by": "semantic_role",
            "values": [
                "stroke_assessment",
                "diagnostic_report",
                "imaging_report",
                "consultation_note",
                "nursing_note",
            ],
            "required": False,
        },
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

    return {
        "reasoning_units": [
            _summary_unit(
                unit_id="stroke0413_v13_inpatient_summary",
                unit_name="住院期卒中与抗栓主线摘要",
                task_template=(
                    "请写一份给临床医生看的专业摘要，不要直接下行动建议。"
                    "你要总结三件事：1）病例目前更符合哪类卒中和血管背景；2）住院期抗栓主线是什么、为何这样安排；"
                    "3）强化抗栓或桥接阶段在临床上是否可解释。"
                    "输出 JSON，title 简洁，summary 用 1-2 句总结，sections 至少 3 段，建议使用这些 heading："
                    "『卒中与血管背景』『住院期抗栓主线』『当前总体判断』。"
                    "每段都必须基于病历原文，不要写泛泛指南套话。"
                ),
                policy_notes=(
                    "这是一条『叙述型』单元，不是问题清单。目标是让医生看到系统对住院期主线的理解。"
                    "如果主线总体可解释，应明确写出“当前主线总体可解释”；"
                    "如果存在不确定，也要说清不确定集中在哪个转折节点，而不是泛化成全局信息不足。"
                ),
                section_selectors=common_stroke_sections,
                fact_selectors=common_stroke_facts,
            ),
            _summary_unit(
                unit_id="stroke0413_v13_bleed_summary",
                unit_name="出血事件与再平衡摘要",
                task_template=(
                    "请写一份给临床医生看的专业摘要，概括出血事件发生后的药物处理链条。"
                    "输出 JSON，sections 至少 3 段，建议使用『出血事件』『停药与保护』『恢复计划现状』三个 heading。"
                    "重点写清：出血线索、是否及时停高风险抗栓、是否给予 PPI/保护、是否已经提出恢复抗栓和随访计划。"
                ),
                policy_notes=(
                    "这是一条『叙述型』单元。若恢复方向已经存在，但时间窗/稳定标准不具体，"
                    "摘要里要明确写出“方向已有，但执行标准尚不具体”，不要简单说信息不足。"
                ),
                section_selectors=[
                    {
                        "by": "semantic_role",
                        "values": [
                            "daily_progress_note",
                            "medication_adjustment",
                            "orders",
                            "discharge_summary",
                            "nursing_note",
                        ],
                        "required": True,
                    }
                ],
                fact_selectors=[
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
                ],
            ),
            _summary_unit(
                unit_id="stroke0413_v13_secondary_prevention_summary",
                unit_name="调脂与出院二级预防摘要",
                task_template=(
                    "请写一份给临床医生看的专业摘要，总结调脂主线和出院二级预防闭环。"
                    "输出 JSON，sections 至少 3 段，建议使用『调脂主线』『出院带药』『随访与监测』三个 heading。"
                    "要说明目前二级预防是完整、部分完整，还是仍需补充。"
                ),
                policy_notes=(
                    "这是一条『叙述型』单元。重点是把当前二级预防走到了哪一步说清楚。"
                    "如果患者已在用高强度他汀或联合强化，不要机械写成不足；"
                    "如果仅仅缺少复查时间或门诊责任，则写成闭环不够具体。"
                ),
                section_selectors=[
                    {
                        "by": "semantic_role",
                        "values": [
                            "orders",
                            "daily_progress_note",
                            "discharge_summary",
                            "consultation_note",
                            "diagnostic_report",
                        ],
                        "required": True,
                    }
                ],
                fact_selectors=[
                    _fact("patient_facts.medications", alias="medications", required=True),
                    _fact("patient_facts.discharge_medications", alias="discharge_medications"),
                    _fact("patient_facts.followup_plan", alias="followup_plan"),
                    _fact("patient_facts.discharge_plan_summary", alias="discharge_plan_summary"),
                    _fact("patient_facts.lab_results", alias="lab_results"),
                    _fact("patient_facts.diagnoses", alias="diagnoses"),
                ],
            ),
            _review_unit(
                unit_id="stroke0413_v13_antithrombotic_mainline_action",
                unit_name="住院期抗栓主线与关键转折节点",
                task_template=(
                    "请只判断一个问题：住院期抗栓主线和主要转折节点是否需要行动项。"
                    "若整体方向与卒中类型/血管背景匹配，而且强化到口服或停药转折在临床上可解释，则判 [pass]；"
                    "若整体方向基本对，但关键转折节点（如强化后何时降阶、何时转回口服、为什么此时停用或撤除某方案）"
                    "写得过于模糊，已经影响执行，则判 [needs_plan]；"
                    "只有当主线明显错误时才判 [issue]；"
                    "只有在连主线方向都无法判断时才判 [insufficient]。"
                ),
                policy_notes=(
                    "不要因为缺少 CHA2DS2-VASc、CYP2C19、完整房颤筛查等边缘信息，就把整个抗栓主线打成 insufficient。"
                    "这条检查点问的是『方向和关键转折是否站得住』。如果方向可解释，就应给 pass 或 needs_plan。"
                ),
                section_selectors=common_stroke_sections,
                fact_selectors=common_stroke_facts,
                checkpoint_id="AT-01",
                checkpoint_text="住院期抗栓主线与主要转折节点是否与卒中类型、血管背景和住院期病程相匹配，并达到可执行程度",
                severity="不合理",
            ),
            _review_unit(
                unit_id="stroke0413_v13_intensive_bridge_action",
                unit_name="强化抗栓/桥接与监测降阶",
                task_template=(
                    "请只在病例真实出现替罗非班、桥接抗栓、支架相关强化抗栓、或高风险抗栓叠加时作出判断。"
                    "若根本没有这类场景，判 [na]。"
                    "若强化方案有明确临床理由，且监测和降阶路径清楚，判 [pass]；"
                    "若理由基本可解释，但监测/降阶节点写得不具体，判 [needs_plan]；"
                    "若明显无理由叠加，或出现出血后仍维持高危组合，判 [issue]。"
                ),
                policy_notes=(
                    "不要把“加强抗血小板”几个字本身就当成错误。"
                    "重点看：是否存在真实高缺血背景、介入背景、术后背景或症状波动；"
                    "其次看：是否同步看到了监测和降阶。"
                ),
                section_selectors=[
                    {
                        "by": "semantic_role",
                        "values": [
                            "orders",
                            "daily_progress_note",
                            "medication_adjustment",
                            "consultation_note",
                            "discharge_summary",
                        ],
                        "required": True,
                    }
                ],
                fact_selectors=common_stroke_facts,
                checkpoint_id="AT-02",
                checkpoint_text="若病例存在强化抗栓或桥接方案，该方案是否具有明确临床理由，并具备监测与降阶节点",
                severity="需关注",
            ),
            _review_unit(
                unit_id="stroke0413_v13_bleed_rebalance_action",
                unit_name="出血后停-治-评估-再启动闭环",
                task_template=(
                    "请判断出血后再平衡是否需要行动项。"
                    "若病例没有真实出血事件，判 [na]。"
                    "若已经及时停高风险抗栓、给予 PPI/保护、并明确了恢复抗栓的责任门诊、复评监测和时间窗/门槛，判 [pass]；"
                    "若恢复方向已经存在，但时间窗、稳定标准或责任链条不够具体，判 [needs_plan]；"
                    "只有当出现出血却未及时停高风险抗栓，或完全没有保护与恢复思路时，才判 [issue]。"
                ),
                policy_notes=(
                    "活动性出血阶段未把抗血小板带出院，不应机械判 issue。"
                    "真正要看的，是有没有把患者从『出血处理中』带回『未来可恢复卒中二级预防』这条路上。"
                ),
                section_selectors=[
                    {
                        "by": "semantic_role",
                        "values": [
                            "daily_progress_note",
                            "medication_adjustment",
                            "orders",
                            "discharge_summary",
                            "nursing_note",
                        ],
                        "required": True,
                    }
                ],
                fact_selectors=[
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
                ],
                checkpoint_id="BL-01",
                checkpoint_text="若已发生实质性出血，是否形成了可执行的停药-保护-评估-恢复抗栓闭环，并明确了责任门诊、监测和恢复标准",
                severity="不合理",
            ),
            _review_unit(
                unit_id="stroke0413_v13_secondary_prevention_action",
                unit_name="调脂与出院二级预防闭环",
                task_template=(
                    "请只判断调脂与出院二级预防闭环是否需要行动项。"
                    "若调脂主线已经站住，且出院后继续用药、监测和门诊随访安排基本完整，判 [pass]；"
                    "若方向对，但复查时间、强化条件、门诊责任或出院后补药路径不够具体，判 [needs_plan]；"
                    "若缺血性卒中二级预防明显不足、缺少合理解释且无后续闭环，判 [issue]；"
                    "只有在连当前是否已建立调脂/二级预防主线都无法判断时，才判 [insufficient]。"
                ),
                policy_notes=(
                    "不要因为出院带药列表在活动性出血阶段暂时不完整，就机械判 issue。"
                    "如果病例已经明确写了『稳定后补齐抗血小板、降脂、降压』并有随访监测，"
                    "但时间窗或责任链条不具体，更接近 needs_plan。"
                ),
                section_selectors=[
                    {
                        "by": "semantic_role",
                        "values": [
                            "orders",
                            "daily_progress_note",
                            "discharge_summary",
                            "consultation_note",
                            "diagnostic_report",
                        ],
                        "required": True,
                    }
                ],
                fact_selectors=[
                    _fact("patient_facts.medications", alias="medications", required=True),
                    _fact("patient_facts.discharge_medications", alias="discharge_medications"),
                    _fact("patient_facts.followup_plan", alias="followup_plan"),
                    _fact("patient_facts.discharge_plan_summary", alias="discharge_plan_summary"),
                    _fact("patient_facts.lab_results", alias="lab_results"),
                    _fact("patient_facts.diagnoses", alias="diagnoses"),
                ],
                checkpoint_id="LP-01",
                checkpoint_text="调脂主线及出院后二级预防闭环是否已经建立，并达到可执行程度",
                severity="需关注",
            ),
        ]
    }


def publish_v130(*, validate_case_id: str | None = None, owner_user_id: str = DEFAULT_OWNER_USER_ID) -> tuple[str, str | None]:
    with get_conn() as conn:
        ctx = _load_prev_structured_context(conn)
        clinical_intent = (
            "用于缺血性卒中住院病例药学点评，先给出住院期主线、出血再平衡、调脂与出院闭环的临床摘要，"
            "再只对真正需要动作的环节生成行动项 finding。"
        )
        logic_notes = (
            "本版按医生自然点评路径重写，不把『临床主线理解』和『动作项』混在一起。"
            "先用 summary 单元把住院期抗栓、出血再平衡、调脂与出院闭环讲清楚，"
            "再用 review 单元只输出需要行动的点。"
            "对方向已存在但时间窗/责任链/稳定标准不具体者优先判 needs_plan；"
            "只有主线明显错误时才判 issue；"
            "只有方向本身无法判断时才允许 insufficient。"
        )
        authoring_meta = {
            "source_skill_id": "921b266a-8752-4c95-b221-8de9dcff0369",
            "strategy": "stroke_review_0413_clinical_demo_v130_summary_plus_action",
            "notes": (
                "v1.3.0 将医生式临床摘要层和行动项层分开表达。"
                "summary 单元负责说明病例主线和当前判断，review 单元只承载 needs_plan/issue。"
                "这仍然是当前示范 skill 的实现方式，不代表平台 future authoring 的上限。"
            ),
            "kb_strategy": "curated_ischemic_docs_only",
            "demo_template": True,
            "demo_target_user": "clinician_author",
            "sample_template": True,
            "sample_template_goal": "doctor_facing_clinical_blueprint",
            "design_principles": [
                "clinical_first",
                "doctor_natural_review_path",
                "summary_plus_action_split",
                "actionable_findings_only",
                "avoid_low_value_insufficient",
            ],
            "clinical_blueprint": [
                "卒中类型/病因线索与住院期抗栓总方向",
                "强化抗栓/桥接的理由、监测与降阶",
                "出血后的停-治-评估-再启动再平衡",
                "调脂与动脉粥样硬化二级预防",
                "出院带药与门诊责任闭环",
            ],
            "blueprint_source_path": BLUEPRINT_PATH,
        }
        reasoning_schema = _build_reasoning_schema()
        runtime_bundle = build_clinical_method_bundle(
            review_type="stroke_medication_review",
            capability_type="evaluate",
            clinical_intent=clinical_intent,
            logic_notes=logic_notes,
            section_schema=ctx["section_schema"],
            facts_contract=ctx["facts_contract"],
            report_template=ctx["report_template"],
            authoring_meta=authoring_meta,
            reasoning_schema=reasoning_schema,
            source="clinical_skill_source_v130",
            runtime_adapter=CLINICAL_CASE_RUNTIME_ADAPTER,
        )
        payload = {
            "version_label": "v1.3.0",
            "clinical_intent": clinical_intent,
            "logic_notes": logic_notes,
            "section_schema": ctx["section_schema"],
            "facts_contract": ctx["facts_contract"],
            "report_template": ctx["report_template"],
            "authoring_meta": authoring_meta,
            "reasoning_schema": reasoning_schema,
            "runtime_adapter": CLINICAL_CASE_RUNTIME_ADAPTER,
            "runtime_bundle": runtime_bundle,
            "launch_contract": {
                "mode": "job",
                "entry_label": "开始分析",
                "result_surface": "review_detail",
                "supports_inline_edit": False,
                "export_formats": [],
                "history_mode": "runs",
            },
        }
        version_id = create_skill_version(conn, SKILL_ID, payload)
        execute(
            conn,
            """
            INSERT INTO sandbox_runs(
              sandbox_run_id, skill_version_id, test_file_id, kb_snapshot_id,
              run_mode, passed, response_json, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                version_id,
                DEFAULT_TEST_FILE_ID,
                None,
                "clinical_skill_source",
                1,
                dumps_json({"source": "publish_stroke_review_0413_v130", "validated": "authoring_bundle_reviewed"}),
                utc_now_iso(),
            ),
        )
        publish_version(conn, SKILL_ID, version_id, "clinical blueprint v1.3.0")
        conn.commit()

        run_id = None
        if validate_case_id:
            payload = CreateReviewRequest(
                case_name="卒中用药点评0413 v1.3.0 validation",
                patient_id_masked="validation",
                file_ids=[],
                review_types=["stroke_medication_review"],
                runtime_options=RuntimeOptions(selected_skill_ids=[SKILL_ID]),
            )
            run_id, _ = create_review(
                conn,
                payload,
                user_id=owner_user_id,
                case_id_override=validate_case_id,
            )
            conn.commit()
        return version_id, run_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish 卒中用药点评0413 v1.3.0")
    parser.add_argument("--validate-case-id", default=None)
    parser.add_argument("--owner-user-id", default=DEFAULT_OWNER_USER_ID)
    args = parser.parse_args()
    version_id, run_id = publish_v130(
        validate_case_id=args.validate_case_id,
        owner_user_id=args.owner_user_id,
    )
    print(json.dumps({"skill_id": SKILL_ID, "version_label": "v1.3.0", "version_id": version_id, "run_id": run_id}, ensure_ascii=False))


if __name__ == "__main__":
    main()
