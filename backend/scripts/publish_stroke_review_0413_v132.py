from __future__ import annotations

import argparse
import importlib.util
import json
import uuid
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, execute, get_conn, utc_now_iso
from app.schemas.reviews import CreateReviewRequest, RuntimeOptions
from app.services.clinical_method_bundle_service import CLINICAL_CASE_RUNTIME_ADAPTER, build_clinical_method_bundle
from app.services.review_service import create_review
from app.services.skill_service import create_skill_version, publish_version


SCRIPT_DIR = Path(__file__).resolve().parent
BASE_SCRIPT_PATH = SCRIPT_DIR / "publish_stroke_review_0413_v131.py"
BLUEPRINT_PATH = (
    "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/clinical-skill-sources/"
    "stroke-review-0413-v1.3.2-blueprint.md"
)


def _load_base_module():
    spec = importlib.util.spec_from_file_location("stroke_review_0413_v131_base", BASE_SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"unable to load base script: {BASE_SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_base = _load_base_module()

SKILL_ID = _base.SKILL_ID
DEFAULT_OWNER_USER_ID = _base.DEFAULT_OWNER_USER_ID
DEFAULT_CASE_ID = _base.DEFAULT_CASE_ID
DEFAULT_TEST_FILE_ID = _base.DEFAULT_TEST_FILE_ID

_review_unit = _base._review_unit
_load_prev_structured_context = _base._load_prev_structured_context


def _build_reasoning_schema() -> dict[str, Any]:
    schema = _base._build_reasoning_schema()
    units = list(schema.get("reasoning_units") or [])
    at01_idx = next(
        (idx for idx, unit in enumerate(units) if str(unit.get("unit_id") or "") == "stroke0413_v13_antithrombotic_mainline_action"),
        -1,
    )
    if at01_idx < 0:
        raise RuntimeError("AT-01 unit not found in base schema")

    conditional_at02 = _review_unit(
        unit_id="stroke0413_v132_intensive_bridge_action",
        unit_name="强化抗栓/桥接监测与降阶（条件触发）",
        task_template=(
            "请只在病例真实存在替罗非班、GP IIb/IIIa 抑制剂、桥接抗栓、短期强化抗栓或支架相关强化方案时作出判断。"
            "若根本没有这类场景，或该强化阶段已经顺利结束且当前临床执行重点已转入出血再平衡/出院闭环，判 [na]。"
            "若强化方案有明确高缺血、介入或术后背景，且监测指标、复评时间和降阶/停用节点已足够具体，判 [pass]；"
            "若临床理由基本成立，但监测指标、复评时间、转口服或降阶条件仍不具体，并且这种模糊已影响当前执行，判 [needs_plan]；"
            "若无明确临床理由仍强化，或出血/高风险已暴露却仍维持危险组合，判 [issue]。"
            "不要因为历史住院文书没有把监测写得很漂亮，就机械地产生 action finding。"
        ),
        policy_notes=(
            "这是一条条件触发的 action。"
            "如果强化抗栓只是已结束的历史阶段，且当前真正需要处理的是出血后恢复或出院闭环，优先判 na。"
            "只有当强化抗栓/桥接的监测或降阶问题仍然会影响下一步执行时，才输出 needs_plan/issue。"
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
        fact_selectors=[
            {"path": "clinical_facts.clinical_typing.stroke_type", "alias": "stroke_type", "required": True},
            {"path": "clinical_facts.clinical_typing.af_present", "alias": "af_present", "required": False},
            {"path": "clinical_facts.clinical_typing.gi_bleeding_event", "alias": "gi_bleeding_event", "required": False},
            {"path": "patient_facts.diagnoses", "alias": "diagnoses", "required": False},
            {"path": "patient_facts.procedures", "alias": "procedures", "required": False},
            {"path": "patient_facts.medications", "alias": "medications", "required": True},
            {"path": "patient_facts.medication_timeline", "alias": "medication_timeline", "required": True},
            {"path": "patient_facts.medication_changes", "alias": "medication_changes", "required": True},
            {"path": "patient_facts.lab_results", "alias": "lab_results", "required": False},
            {"path": "patient_facts.followup_plan", "alias": "followup_plan", "required": False},
            {"path": "patient_facts.discharge_plan_summary", "alias": "discharge_plan_summary", "required": False},
            {"path": "patient_facts.discharge_medications", "alias": "discharge_medications", "required": False},
            {"path": "patient_facts.adverse_events", "alias": "adverse_events", "required": False},
            {"path": "patient_facts.complications", "alias": "complications", "required": False},
        ],
        checkpoint_id="AT-02",
        checkpoint_text="若病例存在强化抗栓或桥接方案，且该路径的监测/降阶问题仍会影响当前执行，该方案是否具有明确临床理由，并具备可执行的监测与降阶节点",
        severity="需关注",
    )
    units.insert(at01_idx + 1, conditional_at02)
    schema["reasoning_units"] = units
    return schema


def publish_v132(*, validate_case_id: str | None = None, owner_user_id: str = DEFAULT_OWNER_USER_ID) -> tuple[str, str | None]:
    with get_conn() as conn:
        ctx = _load_prev_structured_context(conn)
        clinical_intent = (
            "用于缺血性卒中住院病例药学点评，先给出住院期主线、出血再平衡、调脂与出院闭环的临床摘要，"
            "再只对真正需要动作的环节生成行动项 finding。"
        )
        logic_notes = (
            "本版继续沿用医生自然点评路径，保留 summary 层与 action 层分开表达。"
            "新增一条条件触发的强化抗栓/桥接 action：只有在监测或降阶节点仍会影响当前执行时才输出。"
            "对于历史上已顺利结束、且当前重点已转入出血再平衡或出院闭环的桥接阶段，优先在摘要层说明，不再单独制造 action。"
        )
        authoring_meta = {
            "source_skill_id": "921b266a-8752-4c95-b221-8de9dcff0369",
            "strategy": "stroke_review_0413_clinical_demo_v132_summary_plus_conditional_bridge_action",
            "notes": (
                "v1.3.2 在 v1.3.1 的基础上恢复 AT-02，但改成条件触发。"
                "目标不是恢复高噪声的替罗非班文书挑刺，而是保留真正会影响执行的强化抗栓/桥接监测与降阶问题。"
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
                "conditional_bridge_action",
                "actionable_findings_only",
            ],
            "clinical_blueprint": [
                "卒中类型/病因线索与住院期抗栓总方向",
                "强化抗栓/桥接的理由、监测与降阶（条件触发 action）",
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
            source="clinical_skill_source_v132",
            runtime_adapter=CLINICAL_CASE_RUNTIME_ADAPTER,
        )
        payload = {
            "version_label": "v1.3.2",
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
                dumps_json({"source": "publish_stroke_review_0413_v132", "validated": "authoring_bundle_reviewed"}),
                utc_now_iso(),
            ),
        )
        publish_version(conn, SKILL_ID, version_id, "clinical blueprint v1.3.2")
        conn.commit()

        run_id = None
        if validate_case_id:
            payload = CreateReviewRequest(
                case_name="卒中用药点评0413 v1.3.2 validation",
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
    parser = argparse.ArgumentParser(description="Publish 卒中用药点评0413 v1.3.2")
    parser.add_argument("--validate-case-id", default=None)
    parser.add_argument("--owner-user-id", default=DEFAULT_OWNER_USER_ID)
    args = parser.parse_args()
    version_id, run_id = publish_v132(
        validate_case_id=args.validate_case_id,
        owner_user_id=args.owner_user_id,
    )
    print(json.dumps({"skill_id": SKILL_ID, "version_label": "v1.3.2", "version_id": version_id, "run_id": run_id}, ensure_ascii=False))


if __name__ == "__main__":
    main()
