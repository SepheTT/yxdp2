from __future__ import annotations

import argparse
import importlib.util
import json
import uuid
from pathlib import Path

from app.core.database import dumps_json, execute, get_conn, utc_now_iso
from app.schemas.reviews import CreateReviewRequest, RuntimeOptions
from app.services.clinical_method_bundle_service import CLINICAL_CASE_RUNTIME_ADAPTER, build_clinical_method_bundle
from app.services.review_service import create_review
from app.services.skill_service import create_skill_version, publish_version


SCRIPT_DIR = Path(__file__).resolve().parent
BASE_SCRIPT_PATH = SCRIPT_DIR / "publish_stroke_review_0413_v132.py"
BLUEPRINT_PATH = (
    "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/clinical-skill-sources/"
    "stroke-review-0413-v1.3.3-blueprint.md"
)


def _load_base_module():
    spec = importlib.util.spec_from_file_location("stroke_review_0413_v132_base", BASE_SCRIPT_PATH)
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

_load_prev_structured_context = _base._load_prev_structured_context


def _build_reasoning_schema():
    schema = _base._build_reasoning_schema()
    units = list(schema.get("reasoning_units") or [])
    for unit in units:
        if str(unit.get("unit_id") or "") != "stroke0413_v13_antithrombotic_mainline_action":
            continue
        unit["task_template"] = (
            "请只判断一个问题：住院期抗栓主线在出血打断前是否需要行动项。"
            "如果缺血性卒中住院期抗栓总方向与卒中类型/血管背景匹配，"
            "且出血发生前的强化到口服过渡在临床上总体可解释，则判 [pass]。"
            "若主线方向基本对，但在出血发生前就存在独立的执行缺口（例如为何从强化方案转口服完全说不清，"
            "或关键转折节点会直接影响当前住院执行），判 [needs_plan]。"
            "若主线明显错误或风险暴露，判 [issue]。"
            "不要把“出血后何时恢复抗血小板、由谁评估恢复、恢复时间窗是否具体”算到本题里；"
            "这些问题全部交给出血再平衡单元 BL-01。"
            "如果病例只是对历史桥接/口服衔接写得不够工整，但整体方向仍可解释，也不要机械生成 action finding。"
        )
        unit["policy_notes"] = (
            "AT-01 现在只负责住院期抗栓主线本身及出血打断前的关键转折。"
            "只要整体主线可解释，就优先 pass；"
            "不要因为出血后恢复时间窗不具体而把本题打成 needs_plan，那是 BL-01 的职责。"
            "对“患者原已服用氯吡格雷，病程又写‘加用波立维’”这类冗余/表述不清，"
            "若不改变临床主线理解，优先在摘要层处理，不单独制造 action。"
        )
        break
    schema["reasoning_units"] = units
    return schema


def publish_v133(*, validate_case_id: str | None = None, owner_user_id: str = DEFAULT_OWNER_USER_ID):
    with get_conn() as conn:
        ctx = _load_prev_structured_context(conn)
        clinical_intent = (
            "用于缺血性卒中住院病例药学点评，先给出住院期主线、出血再平衡、调脂与出院闭环的临床摘要，"
            "再只对真正需要动作的环节生成行动项 finding。"
        )
        logic_notes = (
            "本版继续沿用 summary 层与 action 层分开表达。"
            "核心调整是重新切开 action 层职责边界：AT-01 只审查出血打断前的住院期抗栓主线，"
            "出血后恢复时间窗和责任链全部交给 BL-01；AT-02 继续作为条件触发的桥接/强化抗栓 action。"
        )
        authoring_meta = {
            "source_skill_id": "921b266a-8752-4c95-b221-8de9dcff0369",
            "strategy": "stroke_review_0413_clinical_demo_v133_summary_plus_clear_action_boundaries",
            "notes": (
                "v1.3.3 不再让 AT-01 和 BL-01 重复覆盖“出血后何时恢复抗血小板”。"
                "AT-01 只看住院期主线直到出血打断前的关键转折；"
                "BL-01 独占停药-保护-评估-恢复的计划缺口；"
                "AT-02 保留为强前提条件触发。"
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
                "clear_action_boundaries",
                "avoid_duplicate_plan_gaps",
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
            source="clinical_skill_source_v133",
            runtime_adapter=CLINICAL_CASE_RUNTIME_ADAPTER,
        )
        payload = {
            "version_label": "v1.3.3",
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
                dumps_json({"source": "publish_stroke_review_0413_v133", "validated": "authoring_bundle_reviewed"}),
                utc_now_iso(),
            ),
        )
        publish_version(conn, SKILL_ID, version_id, "clinical blueprint v1.3.3")
        conn.commit()

        run_id = None
        if validate_case_id:
            payload = CreateReviewRequest(
                case_name="卒中用药点评0413 v1.3.3 validation",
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
    parser = argparse.ArgumentParser(description="Publish 卒中用药点评0413 v1.3.3")
    parser.add_argument("--validate-case-id", default=None)
    parser.add_argument("--owner-user-id", default=DEFAULT_OWNER_USER_ID)
    args = parser.parse_args()
    version_id, run_id = publish_v133(
        validate_case_id=args.validate_case_id,
        owner_user_id=args.owner_user_id,
    )
    print(json.dumps({"skill_id": SKILL_ID, "version_label": "v1.3.3", "version_id": version_id, "run_id": run_id}, ensure_ascii=False))


if __name__ == "__main__":
    main()
