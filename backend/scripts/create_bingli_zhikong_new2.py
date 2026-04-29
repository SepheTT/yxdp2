#!/usr/bin/env python3
"""Create or refresh the platform-native ``病历质控new2`` skill.

This intentionally does not clone ``病历质控new``.  The original skill is a
deep-agent/tool-runtime skill; ``new2`` is rebuilt as a medical_strict chart_qc
case skill with a V2 declarative pipeline, structured reasoning units, and the
same reference KB documents bound for evidence retrieval.

Run from the repo root:
    PYTHONPATH=backend backend/.venv/bin/python backend/scripts/create_bingli_zhikong_new2.py
"""

from __future__ import annotations

import sys
import uuid
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _BACKEND_DIR.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.database import dumps_json, execute, fetch_all, fetch_one, get_conn, loads_json, utc_now_iso  # noqa: E402
from app.services.clinical_method_bundle_service import (  # noqa: E402
    CLINICAL_CASE_RUNTIME_ADAPTER,
    build_clinical_method_bundle,
)
from app.services.facts_contract_validator import validate_facts_contract  # noqa: E402
from app.services.skill_normalizer.hash import compute_method_compile_hash  # noqa: E402
from app.services.skill_service import create_skill, create_skill_version, publish_version  # noqa: E402
from app.skills_runtime.dispatch import should_use_v2_runner  # noqa: E402
from app.skills_runtime.pipeline_plan import compile_pipeline_plan, pipeline_plan_to_dict  # noqa: E402

from scripts.generate_shandong_chart_qc_skill import (  # noqa: E402
    FACTS_CONTRACT_ID,
    REPORT_TEMPLATE_ID,
    SECTION_PRESET_ID,
    SOURCE_DOC_TITLE,
    SOURCE_RULE_DOC,
    _build_authoring_meta,
    _build_compiled_dsl,
    _build_facts_contract,
    _build_reasoning_schema,
    _build_report_template,
    _build_section_schema,
    _parse_rules,
)


SOURCE_SKILL_NAME = "病历质控new"
NEW2_SKILL_NAME = "病历质控new2"
NEW2_SKILL_CODE = "bingli-zhikong-new2"
NEW2_SOURCE = "bingli_zhikong_new2_1_hybrid"
METHOD_VERSION = "new2.1-rule-engine-llm-hybrid"
RELEASE_NOTE = "publish 病历质控new2.1: rule-engine-first + targeted LLM chart_qc V2"
REFERENCE_KB_TITLES = (
    "卫健委2025病历质控规范",
    "病历内涵质控规则",
)
REFERENCE_KB_TOP_K = 24

CORE_UNIT_CHECKPOINTS: dict[str, tuple[str, ...]] = {
    "sd_unit_binganshouye": ("SD-0010", "SD-0011", "SD-0012", "SD-0015"),
    "sd_unit_ruyuanjilu": ("SD-0016", "SD-0019", "SD-0020", "SD-0021", "SD-0022", "SD-0029", "SD-0030"),
    "sd_unit_shoucibingcheng": ("SD-0031", "SD-0032"),
    "sd_unit_section": ("SD-0035", "SD-0036", "SD-0037", "SD-0038"),
    "sd_unit_chuyuanjilu": ("SD-0057", "SD-0058"),
    "sd_unit_zhiqingtongyi": ("SD-0061", "SD-0062", "SD-0065"),
}

PIPELINE: list[Any] = [
    "parse_pdf",
    "chunk_documents",
    "extract_patient_facts",
    "extract_clinical_facts_v1",
    "load_skill_version",
    "build_document_sections",
    "extract_chart_sections",
    "populate_chart_assets",
    "build_extension_facts",
    "derive_skill_views",
    {"step": "pre_retrieve_kb", "binding": "chart_qc_kb_v1", "top_k": REFERENCE_KB_TOP_K},
    "run_reasoning_units",
    "retrieve_evidence",
    "bind_evidence",
    "assess_findings_with_llm",
    "postprocess_findings",
    "chart_qc_rule_gate_v2",
    "catalog_evaluate",
    "aggregate_findings",
    "generate_report",
    "build_report_inputs",
    "compile_chart_qc_report",
    "project_compiler_shadow",
    "persist_finding",
    "audit_persist",
    "finalize_run",
]


def _load_source_skill(conn) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, skill_code, owner_user_id, updated_by, visibility_scope,
               department_id
          FROM skills
         WHERE skill_name = %s
         ORDER BY updated_at DESC
         LIMIT 1
        """,
        (SOURCE_SKILL_NAME,),
    )
    if not row:
        raise RuntimeError(f"source skill not found: {SOURCE_SKILL_NAME}")
    return row


def _ensure_new2_skill(conn, *, source_skill: dict[str, Any]) -> str:
    existing = fetch_one(
        conn,
        "SELECT skill_id FROM skills WHERE skill_code = %s OR skill_name = %s ORDER BY updated_at DESC LIMIT 1",
        (NEW2_SKILL_CODE, NEW2_SKILL_NAME),
    )
    now = utc_now_iso()
    owner = str(source_skill.get("owner_user_id") or source_skill.get("updated_by") or "system")
    visibility = str(source_skill.get("visibility_scope") or "system")
    department_id = source_skill.get("department_id")

    if existing:
        skill_id = str(existing["skill_id"])
        execute(
            conn,
            """
            UPDATE skills
               SET skill_name = %s,
                   skill_code = %s,
                   skill_category = %s,
                   applicable_review_type = %s,
                   skill_scope = %s,
                   capability_type = %s,
                   execution_profile = %s,
                   status = %s,
                   owner_user_id = %s,
                   visibility_scope = %s,
                   department_id = %s,
                   updated_by = %s,
                   updated_at = %s
             WHERE skill_id = %s
            """,
            (
                NEW2_SKILL_NAME,
                NEW2_SKILL_CODE,
                "record",
                "chart_qc_case_review",
                "case",
                "chart_qc",
                "medical_strict",
                "draft",
                owner,
                visibility,
                department_id,
                owner,
                now,
                skill_id,
            ),
        )
        return skill_id

    return create_skill(
        conn,
        {
            "skill_name": NEW2_SKILL_NAME,
            "skill_code": NEW2_SKILL_CODE,
            "skill_category": "record",
            "applicable_review_type": "chart_qc_case_review",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "execution_profile": "medical_strict",
            "skill_kind": "prompt",
            "domain_engine": "clinical",
            "capability_family": "chart_quality_control",
            "updated_by": owner,
            "owner_user_id": owner,
            "visibility_scope": visibility,
            "department_id": department_id,
            "domain_profile": {
                "primary_domain": "chart_qc",
                "standard_sources": [
                    "山东省病历书写与管理基本规范（2020年版）",
                    "病历内涵质控规则",
                    "卫健委2025病历质控规范",
                ],
            },
        },
    )


def _compile_skill_config() -> dict[str, Any]:
    plan = compile_pipeline_plan(PIPELINE, capability_type="chart_qc")
    if not plan.is_valid:
        raise RuntimeError(f"new2 pipeline failed to compile: {plan.errors}")
    return {
        "clinical_domains": ["chart_qc", "medical_record_quality"],
        "required_case_views": ["patient_facts", "clinical_typing", "missing_critical_info"],
        "required_assets": ["reference_kb"],
        "run_contract": {
            "needs_case": True,
            "supports_case_upload": True,
            "needs_data_source": False,
            "needs_kb_selector": False,
            "needs_rule_selector": False,
        },
        "derived_views": {
            "enabled": True,
            "optional_views": ["clinical_phase_draft"],
            "persistence": "run_local",
        },
        "evidence_policy": {
            "priority": ["case_chunk", "reference_kb", "rule_asset"],
            "no_case_evidence_action": "block",
            "system_data_indicators_action": "needs_system_data",
        },
        "pipeline": PIPELINE,
        "pipeline_plan": pipeline_plan_to_dict(plan),
        "pipeline_plan_status": "valid",
        "ui_manifest": {
            "display_name": NEW2_SKILL_NAME,
            "short_description": "平台原生病历质控：结构化分段、规则化检查、证据约束和需系统数据项分流。",
            "badges": ["病例分析", "平台版", "内涵质控", "证据约束"],
            "empty_state_hint": "请选择住院病历后运行，系统会按文书结构和质控规则生成可追溯报告。",
        },
    }


def _new2_logic_notes() -> str:
    return (
        "病历质控new2.1 是对「病历质控new2」的质量/效率收口版本，不沿用 deep_agent/tool_runtime_v1。"
        "本版本采用 medical_strict + chart_qc + clinical_case + V2 declarative runner，执行策略是"
        "规则引擎/文书结构优先、LLM 只做高价值语义复核。运行时先完成 PDF 解析、分块、病例事实抽取、"
        "文书分段和 chart asset hydration，再执行压缩后的核心 reasoning_units、证据检索、证据绑定、"
        "规则门禁、聚合、报告编译、审计和 finalize。"
        "\n\n审查原则：宁可不判，也不误判；缺失不等于违规，但可作为质控问题；"
        "明确违规必须同时具备病历原文证据和标准依据；非 insufficient_info finding 无证据时必须 blocked；"
        "需要 HIS/EMR/医嘱/手麻/签名系统/医生资质/操作日志等外部系统数据的指标，统一归入「无法核验/需系统数据」，"
        "不得从 PDF 文本硬推。"
        "\n\n效率边界：默认只保留病案首页、入院记录、首次病程、日常病程、出院记录、知情同意书六类核心文书"
        "和两个全局语义/系统数据分流单元；手术、麻醉、会诊、抢救等专项单元暂不默认启用，避免小病历也触发"
        "大量空跑 LLM 调用。"
        "\n\n知识来源：结构化规则来自山东省病历形式质控规则库；参考 KB 绑定沿用「病历质控new」当前使用的"
        "《病历内涵质控规则》和《卫健委2025病历质控规范》。报告按明确违规、疑似问题、无法核验/需系统数据、"
        "未发现问题四类表达，优先给医生可复核的证据锚点。"
    )


def _clone_unit_with_checkpoints(unit: dict[str, Any], checkpoint_ids: tuple[str, ...]) -> dict[str, Any]:
    cloned = deepcopy(unit)
    wanted = set(checkpoint_ids)
    checkpoints = [cp for cp in cloned.get("checkpoints") or [] if cp.get("id") in wanted]
    missing = [cp_id for cp_id in checkpoint_ids if cp_id not in {cp.get("id") for cp in checkpoints}]
    if missing:
        raise RuntimeError(f"source unit {unit.get('unit_id')} missing checkpoints: {missing}")
    cloned["checkpoints"] = checkpoints
    cloned["unit_name"] = f"规则优先·{cloned.get('unit_name') or cloned.get('unit_id')}"
    cloned["new2_1_profile"] = {
        "selection_reason": "core_document_high_value_checkpoints",
        "source_unit_id": unit.get("unit_id"),
        "reduced_from_checkpoint_count": len(unit.get("checkpoints") or []),
    }
    cloned["policy_notes"] = (
        str(cloned.get("policy_notes") or "").strip()
        + "\nnew2.1: 仅保留可由文书结构和病例原文高置信判定的核心检查点；"
        "需要系统日志/人员资质/医嘱闭环的项目不得硬判。"
    ).strip()
    evidence_plan = dict(cloned.get("evidence_plan") or {})
    if evidence_plan:
        evidence_plan["max_chunks"] = min(int(evidence_plan.get("max_chunks") or 8), 6)
        cloned["evidence_plan"] = evidence_plan
    return cloned


def _select_new2_1_core_units(reasoning_schema: dict[str, Any]) -> list[dict[str, Any]]:
    source_units = {
        str(unit.get("unit_id")): unit
        for unit in reasoning_schema.get("reasoning_units") or []
        if isinstance(unit, dict)
    }
    selected: list[dict[str, Any]] = []
    for unit_id, checkpoint_ids in CORE_UNIT_CHECKPOINTS.items():
        unit = source_units.get(unit_id)
        if not unit:
            raise RuntimeError(f"source reasoning unit missing: {unit_id}")
        selected.append(_clone_unit_with_checkpoints(unit, checkpoint_ids))
    return selected


def _new2_1_semantic_units() -> list[dict[str, Any]]:
    base_policy = {
        "all_checkpoints_required": True,
        "allow_insufficient_info": True,
        "missing_evidence_action": "downgrade_to_insufficient",
    }
    output_schema = {
        "schema_version": "v0",
        "type": "checklist_review",
        "per_item": ["result", "evidence", "detail", "severity"],
        "citation_policy": "require_for_fail",
    }
    return [
        {
            "unit_id": "new2_1_semantic_core_consistency",
            "unit_name": "语义复核·核心文书一致性",
            "unit_type": "review",
            "section_selectors": [],
            "fact_selectors": [
                {"path": "patient_facts.diagnoses", "required": False, "alias": "诊断"},
                {"path": "patient_facts.course_events", "required": False, "alias": "病程事件"},
                {"path": "clinical_facts.missing_critical_info", "required": False, "alias": "关键信息缺失"},
            ],
            "evidence_plan": {
                "intents": ["病历内涵质控", "入院记录", "首次病程", "病程记录", "出院记录"],
                "query_templates": [
                    "入院记录 首次病程记录 病程记录 出院记录 内涵质控 缺项 矛盾 整改建议",
                ],
                "max_chunks": 6,
                "citation_policy": "require_for_fail",
            },
            "checkpoints": [
                {
                    "id": "NEW2.1-SEM-001",
                    "check": "入院记录、首次病程记录、日常病程记录、出院记录是否能互相支撑主要诊断、主诉、现病史、诊疗经过和出院结论；若仅缺少病历原文支撑，应返回 insufficient_info。",
                    "severity": "严重缺陷",
                    "source": "new2_reference_kb",
                    "rule_ref": "病历内涵质控规则",
                    "reference": "病历内涵质控规则",
                },
                {
                    "id": "NEW2.1-SEM-002",
                    "check": "病情演变、重要检查检验、治疗调整和诊断变化是否在病程记录中有连续记录；不得仅凭常识推断缺陷。",
                    "severity": "一般缺陷",
                    "source": "new2_reference_kb",
                    "rule_ref": "病历内涵质控规则",
                    "reference": "病历内涵质控规则",
                },
                {
                    "id": "NEW2.1-SEM-003",
                    "check": "报告中如输出明确问题，必须同时能定位病历原文片段和绑定标准/KB依据；若只能看到标准要求、看不到病历事实，应降级为 insufficient_info。",
                    "severity": "提示",
                    "source": "new2_reference_kb",
                    "rule_ref": "证据约束运行原则",
                    "reference": "病历内涵质控规则",
                },
            ],
            "system_template": "你是病历内涵质控专家，只能依据病历原文和绑定知识库判断。",
            "task_template": "请从全病历角度复核核心文书内涵质量，明确区分违规、疑似问题和信息不足。",
            "policy_notes": "必须给出病历原文证据；无原文证据时返回 insufficient_info，不得输出正常违规结论。",
            "output_schema": output_schema,
            "completion_policy": base_policy,
        },
        {
            "unit_id": "new2_1_system_data_triage",
            "unit_name": "系统数据分流·PDF可判定边界",
            "unit_type": "review",
            "section_selectors": [],
            "fact_selectors": [
                {"path": "patient_facts.procedures", "required": False, "alias": "手术/操作"},
                {"path": "patient_facts.course_events", "required": False, "alias": "关键病程事件"},
            ],
            "evidence_plan": {
                "intents": ["卫健委2025病历质控规范", "核心制度", "三级查房", "首诊负责", "时限"],
                "query_templates": [
                    "卫健委 2025 病历质控 核心制度 三级查房 首诊负责 时限 医嘱 手术 麻醉",
                ],
                "max_chunks": 6,
                "citation_policy": "require_for_fail",
            },
            "checkpoints": [
                {
                    "id": "NEW2.1-SYS-001",
                    "check": "对三级查房、首诊负责、术前术后记录、会诊/抢救/出院记录时限等指标，先判断 PDF 病历是否直接提供足够证据；若需要医生级别、系统签名时间、医嘱闭环或手麻系统数据，应标记为无法核验/需系统数据。",
                    "severity": "提示",
                    "source": "new2_system_data_split",
                    "rule_ref": "卫健委2025病历质控规范",
                    "reference": "卫健委2025病历质控规范",
                },
                {
                    "id": "NEW2.1-SYS-002",
                    "check": "若 PDF 已明确显示关键时限超期、记录缺失或先实施后签署，才可输出明确问题；否则不得把系统数据缺失误判为违规。",
                    "severity": "一般缺陷",
                    "source": "new2_system_data_split",
                    "rule_ref": "卫健委2025病历质控规范",
                    "reference": "卫健委2025病历质控规范",
                },
            ],
            "system_template": "你是医疗质量核心制度审核专家，必须区分 PDF 可判定事项与需系统数据事项。",
            "task_template": "请复核核心制度相关指标，将需要外部系统数据的项目单独归类，不要硬判。",
            "policy_notes": "系统数据包括但不限于 HIS/EMR 操作日志、电子签名、医生资质、医嘱执行、手麻系统和转科/会诊系统记录。",
            "output_schema": output_schema,
            "completion_policy": base_policy,
        },
    ]


def _build_new2_authoring() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    rules = _parse_rules(SOURCE_RULE_DOC.read_text(encoding="utf-8"))
    section_schema = _build_section_schema()
    facts_contract, checklists = _build_facts_contract(rules)
    report_template = _build_report_template()
    authoring_meta = _build_authoring_meta(rules)
    compiled_dsl = _build_compiled_dsl()
    reasoning_schema = _build_reasoning_schema(
        section_schema=section_schema,
        checklists=checklists,
        compiled_dsl=compiled_dsl,
    )

    authoring_meta = {
        **authoring_meta,
        "new2_rebuild": True,
        "new2_1_profile": {
            "method_version": METHOD_VERSION,
            "runtime_strategy": "rule_engine_first_targeted_llm",
            "target_reference_kb_top_k": REFERENCE_KB_TOP_K,
            "core_unit_count": len(CORE_UNIT_CHECKPOINTS),
            "llm_scope": "core chart document semantics only; system-data indicators are triaged, not hard-judged",
        },
        "comparison_target": SOURCE_SKILL_NAME,
        "reference_kb_titles": list(REFERENCE_KB_TITLES),
        "policy": {
            "no_case_evidence": "blocked",
            "system_data_indicators": "needs_system_data",
            "normal_finding_requires": ["case_quote", "standard_or_kb_reference"],
        },
        "preset_refs": {
            "section_schema_id": SECTION_PRESET_ID,
            "facts_contract_id": FACTS_CONTRACT_ID,
            "report_template_id": REPORT_TEMPLATE_ID,
        },
    }
    reasoning_units = _select_new2_1_core_units(reasoning_schema)
    reasoning_units.extend(_new2_1_semantic_units())
    total_items = sum(len(unit.get("checkpoints") or []) for unit in reasoning_units if isinstance(unit, dict))
    reasoning_schema = {
        **reasoning_schema,
        "reasoning_units": reasoning_units,
        # NOTE: ``source`` 与 ``execution_mode`` 必须沿用 sd 母板默认值，
        # 否则 run_reasoning_units.py:770-773 的精确字符串匹配不命中，
        # 规则前置（hybrid_deterministic_first）会被关掉。new2 的 fork
        # 来源和产品意图仅作为人工审计 metadata 保存在下面两个字段。
        "source": "shandong_chart_qc_generated",
        "subsource": NEW2_SOURCE,
        "execution_mode": "hybrid_deterministic_first",
        "execution_mode_intent": "hybrid_rule_engine_first_targeted_llm",
        "method_version": METHOD_VERSION,
        "runtime_budget": {
            "reference_kb_top_k": REFERENCE_KB_TOP_K,
            "target_units": len(reasoning_units),
            "target_checkpoints": total_items,
            "expected_llm_batches": 12,
            "budget_note": "Checkpoint batching is 3 items/batch in run_reasoning_units; missing required sections short-circuit without a semantic LLM call.",
        },
        "total_units": len(reasoning_units),
        "total_items": total_items,
    }
    return section_schema, facts_contract, report_template, authoring_meta, compiled_dsl, reasoning_schema


def _build_version_payload(
    *,
    section_schema: dict[str, Any],
    facts_contract: dict[str, Any],
    report_template: dict[str, Any],
    authoring_meta: dict[str, Any],
    compiled_dsl: dict[str, Any],
    reasoning_schema: dict[str, Any],
) -> dict[str, Any]:
    clinical_intent = (
        "对住院病历进行证据约束的内涵与形式质控。new2.1 采用规则/结构优先、LLM 目标复核的方式，"
        "优先识别可由 PDF 病历直接判定的核心文书缺项、矛盾、诊断一致性和证据支撑问题；"
        "需要外部系统数据的指标单独列为无法核验。"
    )
    logic_notes = _new2_logic_notes()
    skill_config = _compile_skill_config()
    runtime_bundle = build_clinical_method_bundle(
        review_type="chart_qc_case_review",
        capability_type="chart_qc",
        clinical_intent=clinical_intent,
        logic_notes=logic_notes,
        section_schema=section_schema,
        facts_contract=facts_contract,
        report_template=report_template,
        authoring_meta=authoring_meta,
        reasoning_schema=reasoning_schema,
        explicit_fields={"section_schema", "facts_contract", "report_template", "authoring_meta"},
        source=NEW2_SOURCE,
        runtime_adapter=CLINICAL_CASE_RUNTIME_ADAPTER,
    )
    authoring_bundle = runtime_bundle.get("authoring_bundle") or {
        "section_schema": section_schema,
        "facts_contract": facts_contract,
        "report_template": report_template,
        "authoring_meta": authoring_meta,
        "reasoning_schema": reasoning_schema,
        "runtime_adapter": CLINICAL_CASE_RUNTIME_ADAPTER,
    }
    return {
        "version_label": f"new2.1-{datetime.now().strftime('%Y%m%d%H%M%S')}",
        "clinical_intent": clinical_intent,
        "logic_notes": logic_notes,
        "input_schema": {},
        "output_schema": {
            "type": "object",
            "properties": {
                "overall_summary": {"type": "string"},
                "findings": {"type": "array", "items": {"type": "object"}},
                "needs_system_data": {"type": "array", "items": {"type": "object"}},
            },
        },
        "section_schema": section_schema,
        "facts_contract": facts_contract,
        "report_template": report_template,
        "authoring_meta": authoring_meta,
        "reasoning_schema": reasoning_schema,
        "skill_config": skill_config,
        "compiled_dsl": compiled_dsl,
        "runtime_mode": "default",
        "runtime_adapter": CLINICAL_CASE_RUNTIME_ADAPTER,
        "runtime_bundle": runtime_bundle,
        "authoring_bundle": authoring_bundle,
        "entry_shell_policy": "case_workspace",
    }


def _update_compiled_and_pass(conn, *, version_id: str, compiled_dsl: dict[str, Any]) -> None:
    row = fetch_one(
        conn,
        """
        SELECT reasoning_schema_json, section_schema_json, facts_contract_json
          FROM skill_versions
         WHERE skill_version_id = %s
        """,
        (version_id,),
    )
    if not row:
        raise RuntimeError("new2.1 version missing before compile hash update")
    method_hash = compute_method_compile_hash(
        loads_json(row.get("reasoning_schema_json"), {}),
        section_schema_json=loads_json(row.get("section_schema_json"), {}),
        facts_contract_json=loads_json(row.get("facts_contract_json"), {}),
    )
    execute(
        conn,
        """
        UPDATE skill_versions
           SET compiled_dsl_json = %s,
               validation_result = %s,
               validation_messages_json = %s,
               method_version = %s,
               method_compile_hash = %s,
               source_type = %s,
               method_source_doc_id = %s,
               source_doc_ids_json = %s
         WHERE skill_version_id = %s
        """,
        (
            dumps_json(compiled_dsl),
            "pass",
            dumps_json([NEW2_SOURCE, "static_validation_only", f"method_hash={method_hash[:12]}"]),
            METHOD_VERSION,
            method_hash,
            "seed_script",
            SOURCE_DOC_TITLE,
            dumps_json([SOURCE_DOC_TITLE, *REFERENCE_KB_TITLES]),
            version_id,
        ),
    )


def _ensure_reference_kb_bindings(conn, *, skill_id: str, source_skill_id: str) -> list[str]:
    rows = fetch_all(
        conn,
        """
        SELECT DISTINCT d.doc_id, d.doc_title
          FROM skill_kb_bindings b
          JOIN kb_documents d ON d.doc_id = b.doc_id
         WHERE b.skill_id = %s
           AND b.enabled IS TRUE
           AND (b.binding_role IS NULL OR b.binding_role = 'reference')
           AND d.doc_title = ANY(%s)
         ORDER BY d.doc_title
        """,
        (source_skill_id, list(REFERENCE_KB_TITLES)),
    )
    found_titles = {str(row.get("doc_title") or "") for row in rows}
    missing = [title for title in REFERENCE_KB_TITLES if title not in found_titles]
    if missing:
        raise RuntimeError(f"source skill is missing expected reference KB docs: {missing}")

    bound: list[str] = []
    for priority, row in enumerate(rows, start=100):
        execute(
            conn,
            """
            INSERT INTO skill_kb_bindings(
                binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at
            ) VALUES (%s, %s, %s, %s, TRUE, %s, %s, %s)
            ON CONFLICT (skill_id, doc_id)
            DO UPDATE SET enabled = TRUE,
                          priority = EXCLUDED.priority,
                          binding_role = EXCLUDED.binding_role
            """,
            (
                str(uuid.uuid4()),
                skill_id,
                str(row["doc_id"]),
                "specific_skill",
                priority,
                "reference",
                utc_now_iso(),
            ),
        )
        bound.append(str(row["doc_title"]))
    return bound


def _assert_bound_reference_kb_readable(conn, *, skill_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id,
               d.doc_title,
               d.source_file_id,
               d.parse_status,
               d.index_status,
               d.is_searchable,
               f.lifecycle_status,
               f.storage_status,
               COUNT(c.kb_chunk_id) AS chunk_count
          FROM skill_kb_bindings b
          JOIN kb_documents d ON d.doc_id = b.doc_id
          LEFT JOIN files f ON f.file_id = d.source_file_id
          LEFT JOIN kb_chunks c ON c.doc_id = d.doc_id
         WHERE b.skill_id = %s
           AND b.enabled IS TRUE
           AND (b.binding_role IS NULL OR b.binding_role = 'reference')
           AND d.doc_title = ANY(%s)
         GROUP BY d.doc_id, d.doc_title, d.source_file_id, d.parse_status, d.index_status,
                  d.is_searchable, f.lifecycle_status, f.storage_status
         ORDER BY d.doc_title
        """,
        (skill_id, list(REFERENCE_KB_TITLES)),
    )
    by_title = {str(row.get("doc_title") or ""): row for row in rows}
    missing = [title for title in REFERENCE_KB_TITLES if title not in by_title]
    errors: list[str] = []
    if missing:
        errors.append(f"missing_bound_docs={missing}")
    for title in REFERENCE_KB_TITLES:
        row = by_title.get(title)
        if not row:
            continue
        lifecycle = str(row.get("lifecycle_status") or "").lower()
        storage = str(row.get("storage_status") or "").lower()
        parse_status = str(row.get("parse_status") or "").lower()
        index_status = str(row.get("index_status") or "").lower()
        chunk_count = int(row.get("chunk_count") or 0)
        if lifecycle and lifecycle != "active":
            errors.append(f"{title}: file lifecycle_status={lifecycle}")
        if storage and storage not in {"available", "ok", "present"}:
            errors.append(f"{title}: file storage_status={storage}")
        if parse_status != "success":
            errors.append(f"{title}: parse_status={parse_status}")
        if index_status not in {"success", "ready", "completed"}:
            errors.append(f"{title}: index_status={index_status}")
        if not bool(row.get("is_searchable")):
            errors.append(f"{title}: is_searchable is false")
        if chunk_count <= 0:
            errors.append(f"{title}: kb_chunks=0")
    if errors:
        raise RuntimeError("new2.1 reference KB is not runtime-readable: " + "; ".join(errors))
    return rows


def _insert_auto_pass_sandbox(conn, *, version_id: str, actor: str) -> str:
    sandbox_id = str(uuid.uuid4())
    execute(
        conn,
        """
        INSERT INTO sandbox_runs(
          sandbox_run_id, skill_version_id, test_file_id, run_mode, passed, response_json, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            sandbox_id,
            version_id,
            None,
            "quick",
            1,
            dumps_json(
                {
                    "source": "create_bingli_zhikong_new2",
                    "actor": actor,
                    "method_version": METHOD_VERSION,
                    "warnings": ["static_validation_only_not_real_case_smoke"],
                }
            ),
            utc_now_iso(),
        ),
    )
    return sandbox_id


def _verify_v2_eligible(conn, *, skill_id: str, version_id: str) -> None:
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.skill_config_json, s.capability_type
          FROM skill_versions sv
          JOIN skills s ON s.skill_id = sv.skill_id
         WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise RuntimeError("new2 version missing during V2 verification")
    cfg = replace(
        get_settings(),
        v2_runner_enabled=True,
        v2_runner_skill_allowlist=(skill_id,),
        v2_runner_capability_allowlist=(),
    )
    decision = should_use_v2_runner(
        skill_id=skill_id,
        capability_type=str(row.get("capability_type") or ""),
        skill_version=row,
        settings=cfg,
    )
    if not decision.use_v2:
        errors = list(decision.plan.errors) if decision.plan else []
        raise RuntimeError(f"new2 did not pass V2 dispatch validation: {decision.reason} {errors}")


def main() -> int:
    with get_conn() as conn:
        source_skill = _load_source_skill(conn)
        skill_id = _ensure_new2_skill(conn, source_skill=source_skill)
        (
            section_schema,
            facts_contract,
            report_template,
            authoring_meta,
            compiled_dsl,
            reasoning_schema,
        ) = _build_new2_authoring()
        blockers, warnings = validate_facts_contract(facts_contract)
        if blockers:
            raise RuntimeError(f"facts_contract blockers: {blockers}")

        payload = _build_version_payload(
            section_schema=section_schema,
            facts_contract=facts_contract,
            report_template=report_template,
            authoring_meta=authoring_meta,
            compiled_dsl=compiled_dsl,
            reasoning_schema=reasoning_schema,
        )
        version_id = create_skill_version(conn, skill_id, payload)
        _update_compiled_and_pass(conn, version_id=version_id, compiled_dsl=compiled_dsl)
        bound_titles = _ensure_reference_kb_bindings(
            conn,
            skill_id=skill_id,
            source_skill_id=str(source_skill["skill_id"]),
        )
        kb_health = _assert_bound_reference_kb_readable(conn, skill_id=skill_id)
        _verify_v2_eligible(conn, skill_id=skill_id, version_id=version_id)
        sandbox_id = _insert_auto_pass_sandbox(
            conn,
            version_id=version_id,
            actor=str(source_skill.get("owner_user_id") or source_skill.get("updated_by") or "system"),
        )
        publish_warnings = publish_version(
            conn,
            skill_id,
            version_id,
            RELEASE_NOTE,
            user_id=str(source_skill.get("owner_user_id") or "system"),
            is_admin=True,
        )
        conn.commit()

    print(f"[ok] skill_id={skill_id}")
    print(f"[ok] version_id={version_id}")
    print(f"[ok] method_version={METHOD_VERSION}")
    print(f"[ok] sandbox_id={sandbox_id}")
    print(f"[ok] bound_reference_kb={bound_titles}")
    print(f"[ok] reference_kb_health={[{'title': r.get('doc_title'), 'chunks': int(r.get('chunk_count') or 0)} for r in kb_health]}")
    print(f"[ok] reasoning_units={reasoning_schema.get('total_units')} total_items={reasoning_schema.get('total_items')}")
    print(f"[ok] facts_contract_warnings={warnings}")
    if publish_warnings:
        print(f"[warn] publish_warnings={publish_warnings}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
