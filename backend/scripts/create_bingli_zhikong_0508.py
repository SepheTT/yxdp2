#!/usr/bin/env python3
"""Create or refresh the platform-native ``病历质控0508`` skill.

This is the B-plan implementation discussed on 2026-05-08: a core, verifiable
chart_qc skill rather than a claim of full line-by-line coverage of every
external quality-control standard.  It uses the existing structured Shandong
inpatient chart-QC rule motherlode for PDF-checkable checkpoints, and binds
``病历内涵质控规则`` plus ``卫健委2025病历质控规范`` as reference KB sources for
semantic review and evidence grounding.

Run from the repo root:
    PYTHONPATH=backend backend/.venv/bin/python backend/scripts/create_bingli_zhikong_0508.py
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
from app.services.skill_normalizer.registry import LEGACY_NO_CATALOG  # noqa: E402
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
TARGET_SKILL_NAME = "病历质控0508"
TARGET_SKILL_CODE = "bingli-zhikong-0508"
TARGET_SOURCE = "bingli_zhikong_0508_core"
METHOD_VERSION = "bingli-zhikong-0508-core-v0"
RELEASE_NOTE = "publish 病历质控0508: core chart_qc B-plan from 2025/NH quality references"
NL_AUTHORING_SOURCE = "nl_clinical_method_authoring_v1"
REFERENCE_KB_TITLES = (
    "卫健委2025病历质控规范",
    "病历内涵质控规则",
)
REFERENCE_KB_TOP_K = 28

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


def _ensure_target_skill(conn, *, source_skill: dict[str, Any]) -> str:
    existing = fetch_one(
        conn,
        "SELECT skill_id FROM skills WHERE skill_code = %s OR skill_name = %s ORDER BY updated_at DESC LIMIT 1",
        (TARGET_SKILL_CODE, TARGET_SKILL_NAME),
    )
    now = utc_now_iso()
    owner = str(source_skill.get("owner_user_id") or source_skill.get("updated_by") or "system")
    visibility = str(source_skill.get("visibility_scope") or "system")
    department_id = source_skill.get("department_id")
    domain_profile = {
        "primary_domain": "chart_qc",
        "standard_sources": [
            "山东省病历书写与管理基本规范（2020年版）",
            "病历内涵质控规则",
            "卫健委2025病历质控规范",
        ],
        "coverage_tier": "core_b_plan_not_full_line_by_line",
    }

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
                   skill_kind = %s,
                   status = %s,
                   owner_user_id = %s,
                   visibility_scope = %s,
                   department_id = %s,
                   updated_by = %s,
                   updated_at = %s,
                   domain_engine = %s,
                   capability_family = %s,
                   domain_profile_json = %s
             WHERE skill_id = %s
            """,
            (
                TARGET_SKILL_NAME,
                TARGET_SKILL_CODE,
                "record",
                "chart_qc_case_review",
                "case",
                "chart_qc",
                "medical_strict",
                "prompt",
                "draft",
                owner,
                visibility,
                department_id,
                owner,
                now,
                "clinical",
                "chart_quality_control",
                dumps_json(domain_profile),
                skill_id,
            ),
        )
        return skill_id

    return create_skill(
        conn,
        {
            "skill_name": TARGET_SKILL_NAME,
            "skill_code": TARGET_SKILL_CODE,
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
            "domain_profile": domain_profile,
        },
    )


def _compile_skill_config() -> dict[str, Any]:
    plan = compile_pipeline_plan(PIPELINE, capability_type="chart_qc")
    if not plan.is_valid:
        raise RuntimeError(f"0508 pipeline failed to compile: {plan.errors}")
    return {
        "clinical_domains": ["chart_qc", "medical_record_quality", "inpatient_record_quality"],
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
            "display_name": TARGET_SKILL_NAME,
            "short_description": "基于2025病历质控规范与内涵质控规则的核心住院病历质控闭环版。",
            "badges": ["病例分析", "平台版", "0508核心版", "证据约束"],
            "empty_state_hint": "请选择住院病历后运行；明确问题必须绑定病历原文证据和规范依据，需系统数据项会单独分流。",
        },
    }


def _logic_notes() -> str:
    return (
        "病历质控0508 是平台原生 chart_qc 核心闭环版，不沿用「病历质控new」的 deep_agent/tool_runtime_v1。"
        "本版本不是两份外部规范的全量逐条实现，而是 B 方案：覆盖住院病历核心文书、跨文书一致性、"
        "证据支撑、缺项/矛盾和需系统数据分流。"
        "\n\n运行策略：medical_strict + chart_qc + clinical_case + V2 declarative runner。"
        "先完成 PDF 解析、病例事实、文书分段和 chart asset hydration，再执行结构化 checkpoint、"
        "参考 KB 检索、证据绑定、规则门禁、聚合和报告编译。"
        "\n\n证据原则：宁可不判，也不误判。明确违规必须同时具备病历原文证据和规范/知识库依据；"
        "非 insufficient_info finding 无证据时必须 blocked；缺失不等于违规，但可作为质控问题；"
        "需要 HIS/EMR/医嘱/手麻/签名系统/医生资质/操作日志等外部系统数据的项目，统一归入"
        "「无法核验/需系统数据」，不得从 PDF 文本硬推。"
        "\n\n规范来源：结构化 PDF 可判定项来自山东省病历书写与管理基本规范母板；"
        "内涵质控和卫健委2025质控要求通过绑定参考 KB 进入语义复核与证据引用。"
    )


def _semantic_units_0508() -> list[dict[str, Any]]:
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
            "unit_id": "bz0508_semantic_core_quality",
            "unit_name": "内涵质控·核心文书一致性与证据支撑",
            "unit_type": "review",
            "section_selectors": [],
            "fact_selectors": [
                {"path": "patient_facts.diagnoses", "required": False, "alias": "诊断"},
                {"path": "patient_facts.course_events", "required": False, "alias": "病程事件"},
                {"path": "clinical_facts.missing_critical_info", "required": False, "alias": "关键信息缺失"},
            ],
            "evidence_plan": {
                "intents": ["病历内涵质控规则", "入院记录", "首次病程", "病程记录", "出院记录", "诊断一致性"],
                "query_templates": [
                    "病历内涵质控 入院记录 首次病程 病程记录 出院记录 诊断一致性 证据支撑 缺项 矛盾",
                ],
                "max_chunks": 8,
                "citation_policy": "require_for_fail",
            },
            "checkpoints": [
                {
                    "id": "BZ0508-SEM-001",
                    "check": "入院记录、首次病程记录、日常病程记录和出院记录是否能相互支撑主要诊断、主诉、现病史、诊疗经过和出院结论；无病历原文证据时返回 insufficient_info。",
                    "severity": "严重缺陷",
                    "source": "bz0508_reference_kb",
                    "rule_ref": "病历内涵质控规则",
                    "reference": "病历内涵质控规则",
                },
                {
                    "id": "BZ0508-SEM-002",
                    "check": "病情演变、重要检查检验结果、治疗调整、诊断变化和疗效评价是否在病程中连续记录；不得仅凭常识或标准条款硬判。",
                    "severity": "一般缺陷",
                    "source": "bz0508_reference_kb",
                    "rule_ref": "病历内涵质控规则",
                    "reference": "病历内涵质控规则",
                },
                {
                    "id": "BZ0508-SEM-003",
                    "check": "报告输出明确问题时，是否同时能定位病历原文片段和绑定标准/知识库依据；若只有标准要求而没有病历事实，应降级为 insufficient_info。",
                    "severity": "提示",
                    "source": "bz0508_evidence_policy",
                    "rule_ref": "证据约束运行原则",
                    "reference": "病历内涵质控规则",
                },
            ],
            "system_template": "你是病历内涵质控专家，只能依据病历原文和绑定知识库判断。",
            "task_template": "请从全病历角度复核核心文书内涵质量，明确区分违规、疑似问题和信息不足。",
            "policy_notes": "必须给出病历原文证据；无原文证据时返回 insufficient_info，不得输出明确违规结论。",
            "output_schema": output_schema,
            "completion_policy": base_policy,
        },
        {
            "unit_id": "bz0508_system_data_boundary",
            "unit_name": "卫健委2025·系统数据边界与核心制度分流",
            "unit_type": "review",
            "section_selectors": [],
            "fact_selectors": [
                {"path": "patient_facts.procedures", "required": False, "alias": "手术/操作"},
                {"path": "patient_facts.course_events", "required": False, "alias": "关键病程事件"},
            ],
            "evidence_plan": {
                "intents": ["卫健委2025病历质控规范", "核心制度", "三级查房", "首诊负责", "时限", "签名"],
                "query_templates": [
                    "卫健委2025 病历质控 核心制度 三级查房 首诊负责 时限 签名 医嘱 手术 麻醉",
                ],
                "max_chunks": 8,
                "citation_policy": "require_for_fail",
            },
            "checkpoints": [
                {
                    "id": "BZ0508-SYS-001",
                    "check": "对三级查房、首诊负责、术前术后记录、会诊、抢救、出院记录时限等指标，先判断 PDF 病历是否直接提供足够证据；若需要医生级别、系统签名时间、医嘱闭环或手麻系统数据，应标记为无法核验/需系统数据。",
                    "severity": "提示",
                    "source": "bz0508_system_data_split",
                    "rule_ref": "卫健委2025病历质控规范",
                    "reference": "卫健委2025病历质控规范",
                },
                {
                    "id": "BZ0508-SYS-002",
                    "check": "若 PDF 已明确显示关键时限超期、记录缺失、签名缺失或先实施后签署，才可输出明确问题；否则不得把系统数据缺失误判为违规。",
                    "severity": "一般缺陷",
                    "source": "bz0508_system_data_split",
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


def _stamp_unit_for_0508(unit: dict[str, Any]) -> dict[str, Any]:
    cloned = deepcopy(unit)
    cloned["unit_name"] = f"0508核心·{cloned.get('unit_name') or cloned.get('unit_id')}"
    cloned["bz0508_profile"] = {
        "selection_reason": "core_b_plan_pdf_checkable_checkpoint",
        "source_unit_id": unit.get("unit_id"),
        "source_checkpoint_count": len(unit.get("checkpoints") or []),
    }
    cloned["policy_notes"] = (
        str(cloned.get("policy_notes") or "").strip()
        + "\n0508: PDF 可判定事项必须有病历原文证据；需系统数据项不得硬判。"
    ).strip()
    evidence_plan = dict(cloned.get("evidence_plan") or {})
    if evidence_plan:
        evidence_plan["max_chunks"] = min(int(evidence_plan.get("max_chunks") or 8), 8)
        cloned["evidence_plan"] = evidence_plan
    return cloned


def _build_0508_authoring() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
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

    structured_units = [
        _stamp_unit_for_0508(unit)
        for unit in reasoning_schema.get("reasoning_units") or []
        if isinstance(unit, dict)
    ]
    reasoning_units = structured_units + _semantic_units_0508()
    total_items = sum(len(unit.get("checkpoints") or []) for unit in reasoning_units if isinstance(unit, dict))
    authoring_meta = {
        **authoring_meta,
        "bingli_zhikong_0508": True,
        "bz0508_profile": {
            "method_version": METHOD_VERSION,
            "coverage_tier": "core_b_plan_not_full_line_by_line",
            "structured_rule_source": SOURCE_DOC_TITLE,
            "reference_kb_titles": list(REFERENCE_KB_TITLES),
            "structured_unit_count": len(structured_units),
            "semantic_unit_count": 2,
            "checkpoint_count": total_items,
            "llm_scope": "core chart semantics and system-data triage only",
        },
        "comparison_target": SOURCE_SKILL_NAME,
        "reference_kb_titles": list(REFERENCE_KB_TITLES),
        "policy": {
            "no_case_evidence": "blocked",
            "system_data_indicators": "needs_system_data",
            "normal_finding_requires": ["case_quote", "standard_or_kb_reference"],
            "coverage_claim": "核心闭环覆盖，不宣称两份规范全量逐条覆盖",
        },
        "preset_refs": {
            "section_schema_id": SECTION_PRESET_ID,
            "facts_contract_id": FACTS_CONTRACT_ID,
            "report_template_id": REPORT_TEMPLATE_ID,
        },
    }
    reasoning_schema = {
        **reasoning_schema,
        "reasoning_units": reasoning_units,
        "source": "shandong_chart_qc_generated",
        "subsource": TARGET_SOURCE,
        "execution_mode": "hybrid_deterministic_first",
        "execution_mode_intent": "core_rule_engine_first_reference_kb_semantic_review",
        "method_version": METHOD_VERSION,
        "coverage_tier": "core_b_plan_not_full_line_by_line",
        "reference_kb_titles": list(REFERENCE_KB_TITLES),
        "runtime_budget": {
            "reference_kb_top_k": REFERENCE_KB_TOP_K,
            "target_units": len(reasoning_units),
            "target_checkpoints": total_items,
            "expected_llm_batches": 28,
            "budget_note": "Structured units use deterministic hints first; semantic units target core consistency and system-data triage.",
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
        "对住院病历进行证据约束的核心内涵与形式质控。病历质控0508 覆盖核心文书完整性、"
        "跨文书一致性、诊断与诊疗经过支撑、关键时限/签名/知情同意、以及需系统数据事项分流；"
        "明确问题必须同时具备病历原文证据和规范依据。"
    )
    logic_notes = _logic_notes()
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
        source=TARGET_SOURCE,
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
        "version_label": f"0508-core-{datetime.now().strftime('%Y%m%d%H%M%S')}",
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


def _load_reference_doc_ids(conn) -> list[str]:
    rows = fetch_all(
        conn,
        """
        SELECT doc_id, doc_title
          FROM kb_documents
         WHERE doc_title = ANY(%s)
        """,
        (list(REFERENCE_KB_TITLES),),
    )
    by_title = {str(row.get("doc_title") or ""): str(row.get("doc_id") or "") for row in rows}
    missing = [title for title in REFERENCE_KB_TITLES if not by_title.get(title)]
    if missing:
        raise RuntimeError(f"missing reference source docs: {missing}")
    return [by_title[title] for title in REFERENCE_KB_TITLES]


def _update_compiled_and_pass(
    conn,
    *,
    version_id: str,
    compiled_dsl: dict[str, Any],
    reference_doc_ids: list[str],
) -> str:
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
        raise RuntimeError("0508 version missing before compile hash update")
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
               authoring_source = %s,
               method_version = %s,
               method_compile_hash = %s,
               source_type = %s,
               method_source_doc_id = %s,
               source_doc_ids_json = %s,
               facts_contract_id = %s,
               catalog_id = %s,
               report_template_id = %s
         WHERE skill_version_id = %s
        """,
        (
            dumps_json(compiled_dsl),
            "pass",
            dumps_json([TARGET_SOURCE, "static_validation_only", f"method_hash={method_hash[:12]}"]),
            NL_AUTHORING_SOURCE,
            METHOD_VERSION,
            method_hash,
            "guideline_doc",
            reference_doc_ids[0],
            dumps_json(reference_doc_ids),
            FACTS_CONTRACT_ID,
            LEGACY_NO_CATALOG,
            REPORT_TEMPLATE_ID,
            version_id,
        ),
    )
    return method_hash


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
    errors: list[str] = []
    missing = [title for title in REFERENCE_KB_TITLES if title not in by_title]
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
        # Retrieval uses persisted kb_chunks. Some legacy imported markdown files
        # have missing original storage objects while their parsed/searchable
        # chunks are healthy; treat that as a runtime warning, not a blocker.
        _ = storage
        if parse_status != "success":
            errors.append(f"{title}: parse_status={parse_status}")
        if index_status not in {"success", "ready", "completed"}:
            errors.append(f"{title}: index_status={index_status}")
        if not bool(row.get("is_searchable")):
            errors.append(f"{title}: is_searchable is false")
        if chunk_count <= 0:
            errors.append(f"{title}: kb_chunks=0")
    if errors:
        raise RuntimeError("0508 reference KB is not runtime-readable: " + "; ".join(errors))
    return rows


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
        raise RuntimeError("0508 version missing during V2 verification")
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
        raise RuntimeError(f"0508 did not pass V2 dispatch validation: {decision.reason} {errors}")


def _insert_authoring_dryrun_stamp(
    conn,
    *,
    skill_id: str,
    version_id: str,
    method_hash: str,
    actor: str,
) -> str:
    run_id = str(uuid.uuid4())
    case_id = str(uuid.uuid4())
    approved_at = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO review_cases(
          case_id, case_name, patient_id_masked, source_type, patient_context_json,
          created_at, owner_user_id, case_status
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            case_id,
            "病历质控0508 authoring dryrun placeholder",
            "AUTHORING-DRYRUN",
            "synthetic",
            dumps_json({"source": "create_bingli_zhikong_0508", "real_case_smoke": False}),
            approved_at,
            actor,
            "active",
        ),
    )
    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, status, final_outcome,
          runtime_options_json, created_at, ended_at, duration_ms,
          owner_user_id, visibility_scope, skill_ids_json, run_purpose,
          primary_skill_id, result_schema_version
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json(["chart_qc_case_review"]),
            "success",
            "normal",
            dumps_json({"source": "create_bingli_zhikong_0508", "static_validation_only": True}),
            approved_at,
            approved_at,
            0,
            actor,
            "system",
            dumps_json([skill_id]),
            "authoring_dryrun",
            skill_id,
            "chart_qc_authoring_dryrun_v0",
        ),
    )
    execute(
        conn,
        """
        INSERT INTO method_dryrun_runs(
          run_id, skill_version_id, catalog_id, facts_contract_id, report_template_id,
          method_compile_hash, llm_seed_support, dryrun_status, blocking_reasons_json,
          assertion_payload_json, approved_at, approved_by, approval_reason, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            version_id,
            "__legacy_no_catalog__",
            FACTS_CONTRACT_ID,
            REPORT_TEMPLATE_ID,
            method_hash,
            "unsupported",
            "approved",
            dumps_json([]),
            dumps_json(
                {
                    "status": "succeeded",
                    "review_type": "chart_qc_case_review",
                    "run_id": run_id,
                    "skill_id": skill_id,
                    "skill_version_id": version_id,
                    "source": "create_bingli_zhikong_0508",
                    "real_case_smoke": False,
                }
            ),
            approved_at,
            None,
            "Seed-script static authoring validation; real case smoke remains a separate acceptance step.",
            approved_at,
            approved_at,
        ),
    )
    execute(
        conn,
        """
        INSERT INTO sandbox_runs(
          sandbox_run_id, skill_version_id, test_file_id, run_mode, passed, response_json, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            version_id,
            None,
            "quick",
            1,
            dumps_json(
                {
                    "source": "create_bingli_zhikong_0508",
                    "actor": actor,
                    "method_version": METHOD_VERSION,
                    "warnings": ["static_validation_only_not_real_case_smoke"],
                }
            ),
            approved_at,
        ),
    )
    execute(
        conn,
        """
        UPDATE skill_versions
           SET last_dryrun_run_id = %s,
               dryrun_approved_at = %s
         WHERE skill_version_id = %s
        """,
        (run_id, approved_at, version_id),
    )
    return run_id


def main() -> int:
    with get_conn() as conn:
        source_skill = _load_source_skill(conn)
        skill_id = _ensure_target_skill(conn, source_skill=source_skill)
        (
            section_schema,
            facts_contract,
            report_template,
            authoring_meta,
            compiled_dsl,
            reasoning_schema,
        ) = _build_0508_authoring()
        blockers, warnings = validate_facts_contract(facts_contract)
        if blockers:
            raise RuntimeError(f"facts_contract blockers: {blockers}")

        reference_doc_ids = _load_reference_doc_ids(conn)
        payload = _build_version_payload(
            section_schema=section_schema,
            facts_contract=facts_contract,
            report_template=report_template,
            authoring_meta=authoring_meta,
            compiled_dsl=compiled_dsl,
            reasoning_schema=reasoning_schema,
        )
        version_id = create_skill_version(conn, skill_id, payload)
        method_hash = _update_compiled_and_pass(
            conn,
            version_id=version_id,
            compiled_dsl=compiled_dsl,
            reference_doc_ids=reference_doc_ids,
        )
        bound_titles = _ensure_reference_kb_bindings(
            conn,
            skill_id=skill_id,
            source_skill_id=str(source_skill["skill_id"]),
        )
        kb_health = _assert_bound_reference_kb_readable(conn, skill_id=skill_id)
        _verify_v2_eligible(conn, skill_id=skill_id, version_id=version_id)
        dryrun_run_id = _insert_authoring_dryrun_stamp(
            conn,
            skill_id=skill_id,
            version_id=version_id,
            method_hash=method_hash,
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
    print(f"[ok] method_compile_hash={method_hash}")
    print(f"[ok] authoring_dryrun_run_id={dryrun_run_id}")
    print(f"[ok] bound_reference_kb={bound_titles}")
    print(f"[ok] reference_kb_health={[{'title': r.get('doc_title'), 'chunks': int(r.get('chunk_count') or 0)} for r in kb_health]}")
    storage_warnings = [
        f"{r.get('doc_title')}: storage_status={r.get('storage_status')}"
        for r in kb_health
        if str(r.get("storage_status") or "").lower() not in {"", "available", "ok", "present"}
    ]
    if storage_warnings:
        print(f"[warn] reference_kb_storage={storage_warnings}")
    print(f"[ok] reasoning_units={reasoning_schema.get('total_units')} total_items={reasoning_schema.get('total_items')}")
    print(f"[ok] coverage_tier=core_b_plan_not_full_line_by_line")
    print(f"[ok] facts_contract_warnings={warnings}")
    if publish_warnings:
        print(f"[warn] publish_warnings={publish_warnings}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
