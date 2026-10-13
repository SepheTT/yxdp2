from __future__ import annotations

import json
import logging
import os
import uuid
import copy
import hashlib
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.retrieval.pg_fts import ensure_pg_schema, get_retrieval_chunks_table
from app.services.ppi_rule_asset_bootstrap import bootstrap_ppi_rule_assets
from app.services.skill_normalizer.publish_gate import assert_child_completion_contract

logger = logging.getLogger(__name__)

DEFAULT_SKILLS = [
    ("stroke-med-v1", "脑卒中点评", "stroke_medication_review"),
    ("pneumonia-med-v1", "肺炎点评", "pneumonia_medication_review"),
    ("ppi-med-v1", "PPI点评", "ppi_medication_review"),
    ("abx-med-v1", "抗菌药点评", "antibiotic_medication_review"),
]

SEED_MEDICATION_ANALYSIS_REVIEW_TYPE = "medication_analysis_case_review"
SEED_CHART_QC_REVIEW_TYPE = "chart_qc_case_review"
SEED_PHARMA_EDUCATION_REVIEW_TYPE = "pharma_education_case_review"

SAMPLE_SKILLS = [
    {
        "skill_code": "sample-case-medication-analysis-v1",
        "skill_name": "全量用药分析（样板）",
        "skill_category": "drug",
        "applicable_review_type": SEED_MEDICATION_ANALYSIS_REVIEW_TYPE,
        "skill_scope": "case",
        "capability_type": "pharma_analysis",
        "execution_profile": "medical_strict",
        "clinical_intent": "对病例当前用药做总览，结合诊断、检验和风险线索给出证据约束下的重点问题。",
        "logic_notes": "V1 样板：依赖 patient_facts、clinical_facts_v1 和 reference_kb；V1.5 可消费 run-local derived views。",
        "input_schema": {},
        "output_schema": {
            "type": "object",
            "properties": {
                "overall_summary": {"type": "string"},
                "findings": {"type": "array", "items": {"type": "object"}},
            },
        },
        "skill_config": {
            "clinical_domains": ["medication_review"],
            "required_case_views": ["patient_facts", "clinical_typing", "missing_critical_info"],
            "required_assets": ["reference_kb"],
            "run_contract": {
                "needs_case": True,
                "supports_case_upload": True,
                "needs_data_source": False,
                "needs_kb_selector": True,
                "needs_rule_selector": False,
            },
            "derived_views": {
                "enabled": True,
                "optional_views": [
                    "medication_timeline_draft",
                    "risk_event_draft",
                    "clinical_phase_draft",
                ],
                "persistence": "run_local",
            },
            "evidence_policy": {
                "priority": ["case_chunk", "reference_kb", "rule_asset"],
            },
            "pipeline": [
                "parse_pdf",
                "chunk_documents",
                "extract_patient_facts",
                "extract_clinical_facts_v1",
                "load_skill_version",
                "build_document_sections",
                "extract_chart_sections",
                "build_extension_facts",
                "derive_skill_views",
                {"step": "pre_retrieve_kb", "binding": "pharma_kb_v1", "top_k": 30},
                "llm_reason",
                "retrieve_evidence",
                "bind_evidence",
                "assess_findings_with_llm",
                "postprocess_findings",
                "catalog_evaluate",
                "aggregate_findings",
                "generate_report",
                "persist_finding",
                "audit_persist",
                "finalize_run",
            ],
            "ui_manifest": {
                "display_name": "全量用药分析",
                "short_description": "结合病例事实和参考知识给出高风险用药问题分析。",
                "badges": ["病例分析", "需要知识库", "AI 归纳结果"],
                "empty_state_hint": "请选择病例后运行，平台会自动装载基础病例事实和参考知识。",
            },
        },
        "compiled_dsl": {
            "domain_profile": {
                "primary_domain": "pharma_analysis",
                "required_topics": ["用药", "适应证", "禁忌证", "剂量", "疗程", "检验"],
                "medication_classes": ["当前用药", "高风险药物"],
                "evidence_intents": ["用药总览", "高风险问题", "调整建议"],
                "confidence": 0.65,
            },
            "rules": [
                {
                    "rule_id": "seed_medication_overview",
                    "checkpoint": "梳理当前用药与诊断、检验和风险之间的主要问题",
                    "condition": "结合病例当前用药、诊断、检验和病程线索，识别需要人工复核的高风险用药问题。",
                    "action": "输出问题点、触发条件、推理链路、证据段落和建议动作。",
                    "emits_finding": True,
                    "severity": "medium",
                    "rule_type": "decision",
                    "retrieval_query_template": "用药 适应证 禁忌证 剂量 疗程 检验 风险 指南 推荐",
                }
            ],
        },
        "entry_shell_policy": "case_workspace",
    },
    {
        "skill_code": "sample-case-pharma-education-v1",
        "skill_name": "用药教育卡（样板）",
        "skill_category": "drug",
        "applicable_review_type": SEED_PHARMA_EDUCATION_REVIEW_TYPE,
        "skill_scope": "case",
        "capability_type": "pharma_education",
        "execution_profile": "medical_strict",
        "clinical_intent": "基于病例诊断、当前用药和参考知识生成面向患者/医生沟通的用药教育要点。",
        "logic_notes": "V1 样板：先走 case skill 通路输出结构化 artifact 草稿；后续 PR 接 review_artifact 持久化。",
        "input_schema": {},
        "output_schema": {
            "type": "object",
            "properties": {
                "artifact_kind": {"type": "string"},
                "title": {"type": "string"},
                "sections": {"type": "array", "items": {"type": "object"}},
            },
        },
        "skill_config": {
            "clinical_domains": ["pharma_education"],
            "required_case_views": ["patient_facts", "clinical_typing", "missing_critical_info"],
            "required_assets": ["reference_kb"],
            "run_contract": {
                "needs_case": True,
                "supports_case_upload": True,
                "needs_data_source": False,
                "needs_kb_selector": True,
                "needs_rule_selector": False,
            },
            "derived_views": {
                "enabled": True,
                "optional_views": ["medication_timeline_draft", "clinical_phase_draft"],
                "persistence": "run_local",
            },
            "evidence_policy": {
                "priority": ["case_chunk", "reference_kb"],
            },
            "artifact_contract": {
                "emits_artifact": True,
                "artifact_kind": "pharma_education_card",
                "template_id": "seed-pharma-education-card-v1",
            },
            "pipeline": [
                "parse_pdf",
                "chunk_documents",
                "extract_patient_facts",
                "extract_clinical_facts_v1",
                "load_skill_version",
                "build_document_sections",
                "extract_chart_sections",
                "build_extension_facts",
                "derive_skill_views",
                {"step": "pre_retrieve_kb", "binding": "pharma_kb_v1", "top_k": 30},
                "run_reasoning_units",
                "catalog_evaluate",
                "generate_report",
                "persist_artifact",
                "audit_persist",
                "finalize_run",
            ],
            "ui_manifest": {
                "display_name": "用药教育卡",
                "short_description": "根据病例和知识库生成可审阅的用药教育要点。",
                "badges": ["病例分析", "教育材料", "需要知识库"],
                "empty_state_hint": "请选择病例后运行，平台会生成教育卡草稿供医生审核。",
            },
        },
        "compiled_dsl": {
            "domain_profile": {
                "primary_domain": "pharma_education",
                "required_topics": ["用药教育", "注意事项", "不良反应", "复诊提醒"],
                "evidence_intents": ["教育要点", "风险提示", "随访建议"],
                "confidence": 0.65,
            },
            "artifact": {
                "artifact_kind": "pharma_education_card",
                "sections": [
                    {"section_id": "medication_purpose", "title": "为什么用这些药"},
                    {"section_id": "safety_tips", "title": "用药安全提醒"},
                    {"section_id": "follow_up", "title": "复诊与监测"},
                ],
            },
            "rules": [
                {
                    "rule_id": "seed_pharma_education_card",
                    "checkpoint": "生成病例相关的用药教育要点",
                    "condition": "结合病例诊断、当前用药、检验风险和参考知识，生成患者可理解的教育内容。",
                    "action": "输出教育卡标题、分段内容、证据来源和需要医生复核的提示。",
                    "emits_artifact": True,
                    "severity": "low",
                    "rule_type": "artifact",
                    "retrieval_query_template": "用药教育 注意事项 不良反应 复诊 监测 患者宣教",
                }
            ],
        },
        "entry_shell_policy": "case_workspace",
    },
    {
        "skill_code": "sample-case-chart-qc-v1",
        "skill_name": "病历质控（样板）",
        "skill_category": "record",
        "applicable_review_type": SEED_CHART_QC_REVIEW_TYPE,
        "skill_scope": "case",
        "capability_type": "chart_qc",
        "execution_profile": "medical_strict",
        "clinical_intent": "检查病例缺项、矛盾和规范性问题，并给出规则来源与规范依据。",
        "logic_notes": "V1 样板：依赖 patient_facts、clinical_facts_v1、rule_assets 和 reference_kb。",
        "input_schema": {},
        "output_schema": {
            "type": "object",
            "properties": {
                "overall_summary": {"type": "string"},
                "findings": {"type": "array", "items": {"type": "object"}},
            },
        },
        "skill_config": {
            "clinical_domains": ["chart_qc"],
            "required_case_views": ["patient_facts", "clinical_typing", "missing_critical_info"],
            "required_assets": ["rule_assets", "reference_kb"],
            "run_contract": {
                "needs_case": True,
                "supports_case_upload": True,
                "needs_data_source": False,
                "needs_kb_selector": True,
                "needs_rule_selector": True,
            },
            "derived_views": {
                "enabled": True,
                "optional_views": ["clinical_phase_draft"],
                "persistence": "run_local",
            },
            "evidence_policy": {
                "priority": ["rule_asset", "case_chunk", "reference_kb"],
            },
            "pipeline": [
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
                {"step": "pre_retrieve_kb", "binding": "chart_qc_kb_v1", "top_k": 30},
                "llm_reason",
                "retrieve_evidence",
                "bind_evidence",
                "assess_findings_with_llm",
                "postprocess_findings",
                "chart_qc_rule_gate_v2",
                "catalog_evaluate",
                "aggregate_findings",
                # V1 wiring (graph/workflow.py edges 330-334) is
                # aggregate_findings -> generate_report -> build_report_inputs
                # -> compile_chart_qc_report -> project_compiler_shadow ->
                # finalize. generate_report writes state.report (including
                # fallback findings + blocked-aware summary) which the
                # downstream compile/projection consume; running the shadow
                # before generate_report would write qc_projection_manifest /
                # qc_finding rows against pre-report state and diverge from V1.
                "generate_report",
                "build_report_inputs",
                "compile_chart_qc_report",
                "project_compiler_shadow",
                "persist_finding",
                "audit_persist",
                "finalize_run",
            ],
            "ui_manifest": {
                "display_name": "病历质控",
                "short_description": "检查病历缺项、矛盾和规范性问题。",
                "badges": ["病例分析", "规则驱动", "需要知识库"],
                "empty_state_hint": "请选择病例并指定规则集，平台会自动装载规则卡和参考知识。",
            },
        },
        "compiled_dsl": {
            "domain_profile": {
                "primary_domain": "chart_qc",
                "required_topics": ["病历完整性", "主诉", "现病史", "过敏史", "文书规范"],
                "evidence_intents": ["文书完整性", "规范性问题"],
                "confidence": 0.7,
            },
            "rules": [
                {
                    "rule_id": "seed_chart_qc_overview",
                    "checkpoint": "检查病历关键信息缺项、矛盾和规范性问题",
                    "condition": "结合病例文书与结构化事实，识别需要人工复核的缺项、冲突和规范性问题。",
                    "action": "输出缺项、冲突、证据依据和建议动作。",
                    "emits_finding": True,
                    "severity": "medium",
                    "rule_type": "decision",
                    "retrieval_query_template": "病历 完整性 主诉 现病史 过敏史 文书 规范 记录",
                },
                {
                    "rule_id": "seed_chart_qc_allergy_history",
                    "checkpoint": "检查过敏史是否完整记录",
                    "condition": "若入院记录、首次病程或医嘱说明中缺少明确过敏史，标记为需人工复核。",
                    "action": "指出过敏史缺失位置，并建议补录过敏史或明确记录无过敏史。",
                    "emits_finding": True,
                    "severity": "medium",
                    "rule_type": "decision",
                    "retrieval_query_template": "病历 过敏史 缺失 入院记录 病程记录",
                },
                {
                    "rule_id": "seed_chart_qc_present_illness",
                    "checkpoint": "检查现病史和病程记录是否过于简略",
                    "condition": "若主诉、现病史或病程记录无法支持当前诊疗经过，标记为需人工复核。",
                    "action": "说明现病史/病程记录缺失的关键要点，并建议补充病情演变与诊疗经过。",
                    "emits_finding": True,
                    "severity": "medium",
                    "rule_type": "decision",
                    "retrieval_query_template": "病历 现病史 病程记录 简略 缺项 规范",
                },
            ],
        },
        "entry_shell_policy": "case_workspace",
    },
    {
        "skill_code": "sample-general-directory-query-v1",
        "skill_name": "通讯录查询（样板）",
        "skill_category": "general",
        "applicable_review_type": "general_task",
        "skill_scope": "general",
        "capability_type": "directory_query",
        "execution_profile": "general_flexible",
        "clinical_intent": "查询医院通讯录、科室电话和联系人信息。",
        "logic_notes": "V1 样板：依赖 skill_data_tables，证明 general + data_source 路径可用。",
        "input_schema": {
            "source": "inline_form",
            "fields": [
                {
                    "key": "query",
                    "label": "查询问题",
                    "type": "textarea",
                    "required": True,
                    "placeholder": "帮我查神经内科护士站电话",
                }
            ],
        },
        "output_schema": {
            "type": "object",
            "properties": {
                "results": {"type": "array", "items": {"type": "object"}},
                "summary": {"type": "string"},
            },
        },
        "skill_config": {
            "required_case_views": [],
            "required_assets": ["data_source"],
            "run_contract": {
                "needs_case": False,
                "supports_case_upload": False,
                "needs_data_source": True,
                "needs_kb_selector": False,
                "needs_rule_selector": False,
            },
            "derived_views": {
                "enabled": False,
                "optional_views": [],
                "persistence": "run_local",
            },
            "evidence_policy": {
                "priority": ["data_source"],
            },
            "ui_manifest": {
                "display_name": "通讯录查询",
                "short_description": "查询医院通讯录、科室电话和联系人信息。",
                "badges": ["数据查询", "需要数据表"],
                "empty_state_hint": "请选择通讯录数据表后再运行。",
            },
        },
        "compiled_dsl": {"rules": []},
        "entry_shell_policy": "chat",
    },
]

SEED_REFERENCE_DOC_ID = "seed-case-platform-reference-kb"
SEED_REFERENCE_CHUNK_ID = "seed-case-platform-reference-kb::chunk-1"
SEED_PPI_REFERENCE_DOC_ID = "seed-ppi-prescription-review-reference-kb"
SEED_PPI_REFERENCE_CHUNK_ID = "seed-ppi-prescription-review-reference-kb::chunk-1"
SEED_REFERENCE_LIFECYCLE_IDENTITY = "case-platform-reference/schema-v1"
SEED_PPI_REFERENCE_LIFECYCLE_IDENTITY = "ppi-prescription-review-reference/schema-v1"
SEED_REFERENCE_TEXT = (
    "样板参考依据：用药分析需结合当前用药、适应证、禁忌证、剂量、疗程和检验结果综合判断；"
    "用药教育需结合诊断、当前用药、不良反应和复诊监测要点生成可审阅材料；"
    "病历质控需检查主诉、现病史、过敏史和关键文书完整性，并明确需人工复核项。"
)
SEED_PPI_REFERENCE_TEXT = (
    "PPI 表格批量规则筛查参考依据：质子泵抑制剂 PPI 与 P-CAB 同属抑酸用药复核场景；"
    "奥美拉唑、艾司奥美拉唑、埃索美拉唑、泮托拉唑、兰索拉唑、雷贝拉唑等药品名称用于重复用药维度匹配；"
    "氯吡格雷、华法林、地高辛与 PPI 同用时进入相互作用维度复核；"
    "剂量、频次、给药途径、疗程、适应证、胃食管反流、消化性溃疡、幽门螺杆菌、上消化道出血、应激性溃疡预防用于事实完整性复核；"
    "高龄、儿童、妊娠、哺乳、肝功能不全、肾功能不全用于特殊人群和器官功能维度复核。"
)
SEED_REFERENCE_LIFECYCLE_HASH = "sha256:" + hashlib.sha256(
    SEED_REFERENCE_TEXT.encode("utf-8")
).hexdigest()
SEED_PPI_REFERENCE_LIFECYCLE_HASH = "sha256:" + hashlib.sha256(
    SEED_PPI_REFERENCE_TEXT.encode("utf-8")
).hexdigest()
PPI_RULE_KB_DOC_KEYS = {
    "ppi_guideline_general": SEED_PPI_REFERENCE_DOC_ID,
    "ppi_guideline_special_population": SEED_PPI_REFERENCE_DOC_ID,
    "ppi_drug_label_dose": SEED_PPI_REFERENCE_DOC_ID,
    "ppi_ddi_guideline": SEED_PPI_REFERENCE_DOC_ID,
    "ppi_hp_eradication_regimen": SEED_PPI_REFERENCE_DOC_ID,
    "ppi_administration_constraint": SEED_PPI_REFERENCE_DOC_ID,
}
SEED_RULE_COLLECTION_ID = "seed-case-platform-chart-qc-rules"
SEED_RULE_ID = "seed-chart-qc-chief-complaint"
SEED_DIRECTORY_FILE_ID = "seed-case-platform-directory-file"
SEED_DIRECTORY_TABLE_NAME = "sdt_case_platform_directory_seed"
SEED_DIRECTORY_ROWS = [
    ("神经内科", "护士站", "值班电话", "021-10086", "住院楼 A"),
    ("药学部", "值班药师", "药学咨询", "021-20086", "门诊楼 B"),
    ("信息科", "总机", "运维支持", "021-30086", "行政楼"),
]


def _compile_seed_pipeline_config(skill_config: dict, capability_type: str | None) -> dict:
    config = dict(skill_config or {})
    pipeline = config.get("pipeline")
    capability = str(capability_type or "").strip()
    if not pipeline or not capability:
        return config

    from app.skills_runtime.pipeline_plan import compile_pipeline_plan, pipeline_plan_to_dict

    plan = compile_pipeline_plan(pipeline, capability_type=capability)
    config["pipeline_plan"] = pipeline_plan_to_dict(plan)
    config["pipeline_plan_status"] = "valid" if plan.is_valid else "invalid"
    return config


def _ensure_sample_skill(
    conn,
    *,
    now: str,
    skill_code: str,
    skill_name: str,
    skill_category: str,
    applicable_review_type: str,
    skill_scope: str,
    capability_type: str | None,
    execution_profile: str,
    clinical_intent: str,
    logic_notes: str,
    input_schema: dict,
    output_schema: dict,
    skill_config: dict,
    compiled_dsl: dict,
    entry_shell_policy: str = "auto",
) -> str:
    from app.services.general_workflow_v2_service import assert_no_workflow_v2_definition

    # Seeding writes ``is_published = 1`` directly, so it is a publish route.
    # It carries no saved-version test proof and therefore may never ship a
    # general_workflow_v2 definition — the same rule the listing route follows.
    assert_no_workflow_v2_definition(compiled_dsl, caller="bootstrap_seed_skill")
    # Seed installation has no live-record trial or human approval proof.
    assert_child_completion_contract(None, {"input_schema_json": dumps_json(input_schema)},
                                     caller="bootstrap_seed_skill")
    skill_config = _compile_seed_pipeline_config(skill_config, capability_type)
    skill = fetch_one(conn, "SELECT skill_id, status, archived_by FROM skills WHERE skill_code = %s FOR UPDATE", (skill_code,))
    # An administrator's lifecycle decision survives deployment. Hold the row
    # lock through the seed update so concurrent archiving cannot be overwritten.
    if skill and skill["status"] == "archived" and skill.get("archived_by") != "system":
        return str(skill["skill_id"])
    if not skill:
        skill_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              skill_scope, capability_type, status, updated_by, created_at, updated_at,
              execution_profile, owner_user_id, visibility_scope
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                skill_name,
                skill_code,
                skill_category,
                applicable_review_type,
                skill_scope,
                capability_type,
                "published",
                "system",
                now,
                now,
                execution_profile,
                "system",
                "system",
            ),
        )
    else:
        skill_id = str(skill["skill_id"])
        execute(
            conn,
            """
            UPDATE skills
            SET skill_name = %s,
                skill_category = %s,
                applicable_review_type = %s,
                skill_scope = %s,
                capability_type = %s,
                status = 'published',
                updated_by = 'system',
                updated_at = %s,
                execution_profile = %s,
                owner_user_id = COALESCE(owner_user_id, 'system'),
                visibility_scope = COALESCE(visibility_scope, 'system')
            WHERE skill_id = %s
            """,
            (
                skill_name,
                skill_category,
                applicable_review_type,
                skill_scope,
                capability_type,
                now,
                execution_profile,
                skill_id,
            ),
        )

    version = fetch_one(
        conn,
        """
        SELECT skill_version_id
        FROM skill_versions
        WHERE skill_id = %s AND release_note = 'seed'
        ORDER BY created_at DESC, skill_version_id DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    if not version:
        version_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, clinical_intent,
              logic_notes, contraindication_notes, input_schema_json,
              output_schema_json, skill_config_json, rule_templates_json,
              risk_mapping_rules_json, compiled_dsl_json, validation_result,
              validation_messages_json, is_published, release_note, created_at,
              entry_shell_policy
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "v1.0.0",
                clinical_intent,
                logic_notes,
                None,
                dumps_json(input_schema),
                dumps_json(output_schema),
                dumps_json(skill_config),
                "[]",
                "[]",
                dumps_json(compiled_dsl),
                "pass",
                "[]",
                1,
                "seed",
                now,
                entry_shell_policy,
            ),
        )
    else:
        # Bump created_at on every bootstrap so the seed row stays the freshest
        # *published* version for this sample skill. Reason: publish_version
        # (skill_service.py) demotes every other version to is_published=0 when
        # a user publishes a custom draft on top, which left dirty dev DBs in
        # a state where a manually-published draft without skill_config.pipeline
        # was selected by _resolve_selected_skill_snapshots' "latest published"
        # ORDER BY. Re-asserting is_published=1 + created_at=now ensures the
        # seed (which carries skill_config.pipeline + pipeline_plan) wins the
        # selection for sample skills that the V2 dispatch needs to route.
        execute(
            conn,
            """
            UPDATE skill_versions
            SET version_label = %s,
                clinical_intent = %s,
                logic_notes = %s,
                contraindication_notes = %s,
                input_schema_json = %s,
                output_schema_json = %s,
                skill_config_json = %s,
                rule_templates_json = %s,
                risk_mapping_rules_json = %s,
                compiled_dsl_json = %s,
                validation_result = %s,
                validation_messages_json = %s,
                is_published = %s,
                release_note = %s,
                entry_shell_policy = %s,
                created_at = %s
            WHERE skill_version_id = %s
            """,
            (
                "v1.0.0",
                clinical_intent,
                logic_notes,
                None,
                dumps_json(input_schema),
                dumps_json(output_schema),
                dumps_json(skill_config),
                "[]",
                "[]",
                dumps_json(compiled_dsl),
                "pass",
                "[]",
                1,
                "seed",
                entry_shell_policy,
                now,
                str(version["skill_version_id"]),
            ),
        )
    return skill_id


_DEMO_SKILLS_DIR = Path(__file__).resolve().parents[1] / "chart_platform" / "demo_skills"
_APP_ROOT = Path(__file__).resolve().parents[1]

PLATFORM_DEMO_SKILL_FILES = [
    "chart_qc_platform_v2.json",
    "neurology_med_risk_v1.json",
    "ppi_analysis_v1.json",
    "ppi_table_batch_v1.json",
    "ppi_single_json_v1.json",
]

PPI_SINGLE_AGENTIC_SKILL_CODE = "platform-ppi-single-agentic-v1"
PPI_SINGLE_AGENTIC_SKILL_NAME = "PPI-Single Agentic点评"
PPI_SINGLE_AGENTIC_PACKAGE_ID = "canonical-ppi-single-agentic-package"
PPI_SINGLE_AGENTIC_RELEASE_NOTE = "ppi_single_agentic_seed"
PPI_SINGLE_AGENTIC_TEMPLATE_DIR = Path(__file__).resolve().parents[3] / "storage" / "skill-templates" / "ppi-single-agentic"

PPI_SINGLE_AGENTIC_INPUT_SCHEMA = {
    "source": "skill_md",
    "fields": [
        {
            "key": "prescription_json",
            "label": "处方 JSON",
            "type": "textarea",
            "required": True,
            "span": 2,
            "placeholder": "粘贴单张或多张 PPI 处方 JSON，支持中文字段名。",
            "description": "支持扁平处方数组，或包含 drugs[] 的单处方对象。字段可包含处方号、患者信息、疾病诊断、药品名称、剂量、频次、给药途径、疗程/天数等。",
        }
    ],
}

PPI_SINGLE_AGENTIC_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "schema_version": {"const": "ppi_single_agentic_findings_v1"},
        "records": {"type": "array", "items": {"type": "object"}},
    },
}

PPI_SINGLE_AGENTIC_SKILL_CONFIG = {
    "required_case_views": [],
    "required_assets": [],
    "run_contract": {
        "needs_case": False,
        "supports_case_upload": False,
        "needs_data_source": False,
        "needs_kb_selector": False,
        "needs_rule_selector": False,
    },
    "derived_views": {
        "enabled": False,
        "optional_views": [],
        "persistence": "run_local",
    },
    "ui_manifest": {
        "display_name": PPI_SINGLE_AGENTIC_SKILL_NAME,
        "short_description": "用标准 Agent Skill 流程点评结构化 PPI 处方，输出说明书/指南/文献原文依据。",
        "badges": ["PPI", "处方点评", "Agentic", "证据约束"],
        "empty_state_hint": "粘贴结构化处方 JSON 后运行。",
    },
    "evidence_policy": {
        "requires_source_backed_evidence_for": ["needs_review", "unreasonable"],
        "source_fields": ["doc_title", "page_no", "paragraph_id", "section", "quote_text"],
    },
}


def _read_json_file(path: Path, default: Any | None = None) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fp:
            return json.load(fp)
    except Exception:
        return {} if default is None else default


def _ppi_single_agentic_bundle_files(bundle_root: Path) -> list[Path]:
    if not bundle_root.exists() or not bundle_root.is_dir():
        return []
    return sorted(path for path in bundle_root.rglob("*") if path.is_file())


def _ppi_single_agentic_file_manifest(bundle_root: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for path in _ppi_single_agentic_bundle_files(bundle_root):
        rel_path = path.relative_to(bundle_root).as_posix()
        payload = path.read_bytes()
        files.append(
            {
                "path": rel_path,
                "role": "entrypoint" if rel_path == "SKILL.md" else "bundle_file",
                "media_type": "application/octet-stream" if path.suffix == ".sqlite" else "text/plain",
                "size_bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
    return files


def _ppi_single_agentic_package_hash(bundle_root: Path) -> str:
    digest = hashlib.sha256()
    for path in _ppi_single_agentic_bundle_files(bundle_root):
        rel_path = path.relative_to(bundle_root).as_posix()
        digest.update(rel_path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return "sha256:" + digest.hexdigest()


def _ppi_single_agentic_launch_contract(manifest: dict[str, Any]) -> dict[str, Any]:
    value = manifest.get("launch_contract") if isinstance(manifest, dict) else None
    if isinstance(value, dict) and value:
        return copy.deepcopy(value)
    return {
        "contract_schema_version": "v2",
        "mode": "job",
        "entry_label": "开始 PPI-Single Agentic 点评",
        "result_surface": "artifact_preview",
        "runner_scope": "general",
        "requires_upload": False,
        "accepts_file_types": ["json"],
        "max_files_per_run": 1,
        "max_file_size_mb": 5,
        "needs_case_pdf": False,
        "needs_kb_docs": False,
        "needs_rule_assets": False,
        "supports_inline_edit": False,
        "export_formats": [],
        "history_mode": "runs",
    }


def _ensure_ppi_single_agentic_skill(conn, *, now: str) -> str | None:
    bundle_root = PPI_SINGLE_AGENTIC_TEMPLATE_DIR
    skill_md_path = bundle_root / "SKILL.md"
    sqlite_path = bundle_root / "references" / "ppi_distilled_kb.sqlite"
    if not skill_md_path.exists() or not sqlite_path.exists():
        logger.warning("bootstrap: PPI-Single Agentic template missing under %s", bundle_root)
        return None

    skill_md = skill_md_path.read_text(encoding="utf-8")
    manifest = _read_json_file(bundle_root / "skill.pkg.json", {})
    package_hash = _ppi_single_agentic_package_hash(bundle_root)
    file_manifest = _ppi_single_agentic_file_manifest(bundle_root)
    launch_contract = _ppi_single_agentic_launch_contract(manifest)
    agent_policy = manifest.get("agent_policy") if isinstance(manifest.get("agent_policy"), dict) else {}
    agent_policy = {
        "max_steps": int(agent_policy.get("max_steps") or 80),
        "sandbox_image": str(agent_policy.get("sandbox_image") or "skill-runtime:latest"),
        "network_enabled": bool(agent_policy.get("network_enabled", False)),
    }
    compatibility_report = {
        "status": "compatible",
        "source": "bootstrap_ppi_single_agentic",
        "package_hash": package_hash,
        "suggested_runtime_mode": "deep_agent",
        "suggested_execution_protocol": "tool_runtime_v1",
    }

    package = fetch_one(
        conn,
        "SELECT package_id FROM skill_packages WHERE package_id = %s",
        (PPI_SINGLE_AGENTIC_PACKAGE_ID,),
    )
    package_params = (
        "system",
        "repo_seed_skill_template",
        "ppi_single_agentic",
        "storage/skill-templates/ppi-single-agentic",
        str(manifest.get("pack_format") or "deep_agent_bundle"),
        str(bundle_root),
        dumps_json({**manifest, "package_hash": package_hash}),
        dumps_json(file_manifest),
        "compatible",
        dumps_json(compatibility_report),
        "materialized",
        now,
        PPI_SINGLE_AGENTIC_PACKAGE_ID,
    )
    if package:
        execute(
            conn,
            """
            UPDATE skill_packages
               SET owner_user_id = %s,
                   source_type = %s,
                   source_ref = %s,
                   source_path = %s,
                   pack_format = %s,
                   bundle_root_path = %s,
                   manifest_json = %s,
                   file_manifest_json = %s,
                   compatibility_status = %s,
                   compatibility_report_json = %s,
                   import_status = %s,
                   updated_at = %s
             WHERE package_id = %s
            """,
            package_params,
        )
    else:
        execute(
            conn,
            """
            INSERT INTO skill_packages(
              owner_user_id, source_type, source_ref, source_path, pack_format,
              bundle_root_path, manifest_json, file_manifest_json, compatibility_status,
              compatibility_report_json, import_status, updated_at, package_id, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            package_params + (now,),
        )

    skill = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_code = %s", (PPI_SINGLE_AGENTIC_SKILL_CODE,))
    if not skill:
        skill_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              skill_scope, capability_type, status, updated_by, created_at, updated_at,
              execution_profile, owner_user_id, visibility_scope, skill_kind, domain_engine,
              capability_family, default_launch_contract_json
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                PPI_SINGLE_AGENTIC_SKILL_NAME,
                PPI_SINGLE_AGENTIC_SKILL_CODE,
                "drug",
                "general_task",
                "general",
                "ppi_prescription_review",
                "published",
                "system",
                now,
                now,
                "general_flexible",
                "system",
                "system",
                "package",
                "general",
                "ppi_prescription_review",
                dumps_json(launch_contract),
            ),
        )
    else:
        skill_id = str(skill["skill_id"])
        execute(
            conn,
            """
            UPDATE skills
               SET skill_name = %s,
                   skill_category = %s,
                   applicable_review_type = %s,
                   skill_scope = %s,
                   capability_type = %s,
                   status = %s,
                   updated_by = %s,
                   updated_at = %s,
                   execution_profile = %s,
                   owner_user_id = %s,
                   visibility_scope = %s,
                   skill_kind = %s,
                   domain_engine = %s,
                   capability_family = %s,
                   default_launch_contract_json = %s
             WHERE skill_id = %s
            """,
            (
                PPI_SINGLE_AGENTIC_SKILL_NAME,
                "drug",
                "general_task",
                "general",
                "ppi_prescription_review",
                "published",
                "system",
                now,
                "general_flexible",
                "system",
                "system",
                "package",
                "general",
                "ppi_prescription_review",
                dumps_json(launch_contract),
                skill_id,
            ),
        )

    version = fetch_one(
        conn,
        """
        SELECT skill_version_id
        FROM skill_versions
        WHERE skill_id = %s AND release_note = %s
        ORDER BY created_at DESC, skill_version_id DESC
        LIMIT 1
        """,
        (skill_id, PPI_SINGLE_AGENTIC_RELEASE_NOTE),
    )
    version_id = str(version["skill_version_id"]) if version else str(uuid.uuid4())
    version_values = (
        "v1.0.0",
        "标准 Agent Skill 版 PPI-Single 处方点评；使用蒸馏 SQLite 知识库和只读查询工具，输出说明书/指南/文献原文依据。",
        skill_md,
        dumps_json(PPI_SINGLE_AGENTIC_INPUT_SCHEMA),
        dumps_json(PPI_SINGLE_AGENTIC_OUTPUT_SCHEMA),
        dumps_json(PPI_SINGLE_AGENTIC_SKILL_CONFIG),
        dumps_json({"rules": [], "compile_meta": {"general_skill": True, "package_hash": package_hash}}),
        "pass",
        dumps_json(["ppi_single_agentic_seed_bundle"]),
        1,
        PPI_SINGLE_AGENTIC_RELEASE_NOTE,
        "deep_agent",
        "deep_agent",
        "tool_runtime_v1",
        dumps_json(agent_policy),
        str(manifest.get("pack_format") or "deep_agent_bundle"),
        str(skill_md_path),
        PPI_SINGLE_AGENTIC_PACKAGE_ID,
        "ppi_single_agentic",
        str(bundle_root),
        "ready",
        "ready",
        "compatible",
        dumps_json(compatibility_report),
        dumps_json(launch_contract),
        "chat",
        dumps_json(["ppi_single_agentic_findings_v1"]),
        "ppi-single-agentic/v1.0.0",
        package_hash,
        "repo_seed_skill_template",
        "platform_seed",
        now,
    )
    # Package install/upgrade writes is_published=1 directly, so it runs the same
    # Child completion gate as every other route into published state. The row
    # does not exist yet on first install, so the gate is handed the exact values
    # about to be written rather than a re-read.
    assert_child_completion_contract(
        None,
        {
            "skill_version_id": version_id,
            "skill_id": skill_id,
            "runtime_mode": "deep_agent",
            "runtime_adapter": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "input_schema_json": dumps_json(PPI_SINGLE_AGENTIC_INPUT_SCHEMA),
            "launch_contract_json": dumps_json(launch_contract),
            "output_object_types_json": dumps_json(["ppi_single_agentic_findings_v1"]),
            "evidence_convergence_json": None,
        },
        caller="bootstrap_package_install",
    )
    if version:
        execute(
            conn,
            """
            UPDATE skill_versions
               SET version_label = %s,
                   clinical_intent = %s,
                   logic_notes = %s,
                   input_schema_json = %s,
                   output_schema_json = %s,
                   skill_config_json = %s,
                   compiled_dsl_json = %s,
                   validation_result = %s,
                   validation_messages_json = %s,
                   is_published = %s,
                   release_note = %s,
                   runtime_adapter = %s,
                   runtime_mode = %s,
                   execution_protocol = %s,
                   agent_policy_json = %s,
                   pack_format = %s,
                   skill_md_path = %s,
                   package_id = %s,
                   source_ref = %s,
                   bundle_root_path = %s,
                   bundle_status = %s,
                   runtime_status = %s,
                   compatibility_status = %s,
                   compatibility_report_json = %s,
                   launch_contract_json = %s,
                   entry_shell_policy = %s,
                   output_object_types_json = %s,
                   method_version = %s,
                   method_compile_hash = %s,
                   source_type = %s,
                   authoring_source = %s,
                   created_at = %s
             WHERE skill_version_id = %s
            """,
            version_values + (version_id,),
        )
    else:
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
              input_schema_json, output_schema_json, skill_config_json, compiled_dsl_json,
              validation_result, validation_messages_json, is_published, release_note,
              runtime_adapter, runtime_mode, execution_protocol, agent_policy_json,
              pack_format, skill_md_path, package_id, source_ref, bundle_root_path,
              bundle_status, runtime_status, compatibility_status, compatibility_report_json,
              launch_contract_json, entry_shell_policy, output_object_types_json,
              method_version, method_compile_hash, source_type, authoring_source, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (version_id, skill_id) + version_values,
        )

    execute(
        conn,
        """
        UPDATE skill_packages
           SET materialized_skill_id = %s,
               materialized_version_id = %s,
               import_status = 'materialized',
               updated_at = %s
         WHERE package_id = %s
        """,
        (skill_id, version_id, now, PPI_SINGLE_AGENTIC_PACKAGE_ID),
    )
    return skill_id


def _overlay_ppi_single_package_asset(value: Any, *, skill_def: dict[str, Any], source_package: dict[str, Any]) -> Any:
    if not isinstance(value, dict):
        return value
    runtime_adapter = str(skill_def.get("runtime_adapter") or "").strip()
    if runtime_adapter != "clinical_prescription_json":
        return value
    payload = copy.deepcopy(value)
    product_id = str(skill_def.get("product_id") or "").strip()
    source_product_id = str(source_package.get("source_product_id") or payload.get("product_id") or "").strip()
    if runtime_adapter:
        payload["runtime_adapter"] = runtime_adapter
    if product_id:
        payload["product_id"] = product_id
    payload["source_product_id"] = source_product_id or "clinical_table_batch_review"
    payload["ppi_single_variant"] = True
    payload["input_adapter"] = "inline_prescription_json"
    source = payload.get("source_package") if isinstance(payload.get("source_package"), dict) else {}
    payload["source_package"] = {
        **source,
        "package_id": str(source_package.get("package_id") or ""),
        "source_ref": str(source_package.get("source_ref") or ""),
        "bundle_root_path": str(source_package.get("bundle_root_path") or ""),
        "variant": "ppi_single_json",
    }
    capability_bundle = payload.get("capability_bundle") if isinstance(payload.get("capability_bundle"), dict) else {}
    capability_bundle = {
        **capability_bundle,
        "accepts_file_types": [],
        "needs_case_pdf": False,
        "input_mode": "json_text",
        "inline_input_key": "prescription_json",
    }
    payload["capability_bundle"] = capability_bundle
    if isinstance(skill_def.get("input_schema"), dict):
        payload["input_schema"] = copy.deepcopy(skill_def["input_schema"])
    return payload


def _platform_demo_package_payload(skill_def: dict[str, Any]) -> dict[str, Any] | None:
    source_package = skill_def.get("source_package")
    if not isinstance(source_package, dict):
        return None
    package_id = str(source_package.get("package_id") or "").strip()
    bundle_root_rel = str(source_package.get("bundle_root_path") or "").strip()
    if not package_id or not bundle_root_rel:
        return None
    bundle_root = (_APP_ROOT / bundle_root_rel).resolve()
    if not bundle_root.exists() or not bundle_root.is_dir():
        logger.warning("bootstrap: demo package root missing for %s: %s", skill_def.get("skill_code"), bundle_root)
        return None
    authoring_bundle = _overlay_ppi_single_package_asset(
        _read_json_file(bundle_root / "compiled" / "authoring_bundle.json", {}),
        skill_def=skill_def,
        source_package=source_package,
    )
    runtime_bundle = _overlay_ppi_single_package_asset(
        _read_json_file(bundle_root / "compiled" / "runtime_bundle.json", {}),
        skill_def=skill_def,
        source_package=source_package,
    )
    compiled_dsl = _read_json_file(bundle_root / "compiled" / "compiled_dsl.json", {})
    if isinstance(compiled_dsl, dict):
        compiled_dsl = copy.deepcopy(compiled_dsl)
        source = compiled_dsl.get("source_package") if isinstance(compiled_dsl.get("source_package"), dict) else {}
        compiled_dsl["source_package"] = {
            **source,
            "package_id": package_id,
            "source_ref": str(source_package.get("source_ref") or ""),
            "variant": "ppi_single_json",
        }
    manifest = _read_json_file(bundle_root / "skill.pkg.json", {})
    return {
        "package_id": package_id,
        "source_ref": str(source_package.get("source_ref") or ""),
        "bundle_root_path": str(bundle_root),
        "method_version": str(source_package.get("method_version") or ""),
        "method_compile_hash": str(source_package.get("method_compile_hash") or ""),
        "authoring_bundle": authoring_bundle if isinstance(authoring_bundle, dict) else {},
        "runtime_bundle": runtime_bundle if isinstance(runtime_bundle, dict) else {},
        "compiled_dsl": compiled_dsl if isinstance(compiled_dsl, dict) else {},
        "manifest": manifest if isinstance(manifest, dict) else {},
    }


def _ensure_platform_demo_package(conn, *, now: str, package_payload: dict[str, Any] | None, skill_id: str) -> None:
    if not package_payload:
        return
    package_id = str(package_payload.get("package_id") or "").strip()
    bundle_root_path = str(package_payload.get("bundle_root_path") or "").strip()
    if not package_id or not bundle_root_path:
        return
    existing = fetch_one(conn, "SELECT package_id FROM skill_packages WHERE package_id = %s", (package_id,))
    manifest = package_payload.get("manifest") if isinstance(package_payload.get("manifest"), dict) else {}
    if not existing:
        execute(
            conn,
            """
            INSERT INTO skill_packages(
              package_id, owner_user_id, source_type, source_ref, pack_format, bundle_root_path,
              manifest_json, file_manifest_json, compatibility_status, compatibility_report_json,
              import_status, materialized_skill_id, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                package_id,
                "system",
                "package",
                str(package_payload.get("source_ref") or ""),
                str(manifest.get("pack_format") or "portable-skill-package/v2"),
                bundle_root_path,
                dumps_json(manifest),
                dumps_json(manifest.get("files") if isinstance(manifest.get("files"), list) else []),
                "compatible",
                dumps_json({"source": "platform_demo_seed"}),
                "ready",
                skill_id,
                now,
                now,
            ),
        )
        return
    execute(
        conn,
        """
        UPDATE skill_packages
           SET owner_user_id = COALESCE(owner_user_id, 'system'),
               source_type = COALESCE(source_type, 'package'),
               source_ref = COALESCE(NULLIF(source_ref, ''), %s),
               pack_format = COALESCE(NULLIF(pack_format, ''), %s),
               bundle_root_path = %s,
               manifest_json = CASE WHEN manifest_json IS NULL OR TRIM(manifest_json) = '' THEN %s ELSE manifest_json END,
               file_manifest_json = CASE WHEN file_manifest_json IS NULL OR TRIM(file_manifest_json) = '' THEN %s ELSE file_manifest_json END,
               compatibility_status = COALESCE(compatibility_status, 'compatible'),
               import_status = CASE WHEN import_status IS NULL OR TRIM(import_status) = '' THEN 'ready' ELSE import_status END,
               updated_at = %s
         WHERE package_id = %s
        """,
        (
            str(package_payload.get("source_ref") or ""),
            str(manifest.get("pack_format") or "portable-skill-package/v2"),
            bundle_root_path,
            dumps_json(manifest),
            dumps_json(manifest.get("files") if isinstance(manifest.get("files"), list) else []),
            now,
            package_id,
        ),
    )


def _ensure_platform_demo_skill(conn, *, now: str, skill_def: dict) -> str:
    """Bootstrap a platform demo skill with authoring fields (section_schema, facts_contract, etc.)."""
    skill_code = skill_def["skill_code"]
    skill = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_code = %s", (skill_code,))
    if not skill:
        skill_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              skill_scope, capability_type, status, updated_by, created_at, updated_at,
              execution_profile, owner_user_id, visibility_scope, default_launch_contract_json
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                skill_def["skill_name"],
                skill_code,
                skill_def["skill_category"],
                skill_def["applicable_review_type"],
                skill_def.get("skill_scope", "case"),
                skill_def.get("capability_type"),
                "published",
                "system",
                now,
                now,
                skill_def.get("execution_profile", "medical_strict"),
                "system",
                "system",
                dumps_json(skill_def.get("default_launch_contract") or skill_def.get("launch_contract"))
                if (skill_def.get("default_launch_contract") or skill_def.get("launch_contract"))
                else None,
            ),
        )
    else:
        skill_id = str(skill["skill_id"])

    package_payload = _platform_demo_package_payload(skill_def)
    _ensure_platform_demo_package(conn, now=now, package_payload=package_payload, skill_id=skill_id)

    # Load preset data
    section_schema = None
    facts_contract = None
    report_template = None
    preset_id = skill_def.get("section_schema_preset")
    if preset_id:
        try:
            from app.services.document_section_service import load_section_preset
            section_schema = load_section_preset(preset_id)
        except Exception:
            pass
    fc_preset_id = skill_def.get("facts_contract_preset")
    if fc_preset_id:
        try:
            from app.services.skill_authoring_service import load_facts_contract_preset
            facts_contract = load_facts_contract_preset(fc_preset_id)
        except Exception:
            pass
    rt_preset_id = skill_def.get("report_template_preset")
    if rt_preset_id:
        try:
            from app.services.skill_authoring_service import load_report_template_preset
            report_template = load_report_template_preset(rt_preset_id)
        except Exception:
            pass

    # Merge enabled_extensions into facts_contract
    if isinstance(facts_contract, dict) and skill_def.get("enabled_extensions"):
        facts_contract["enabled_extensions"] = skill_def["enabled_extensions"]

    authoring_meta = skill_def.get("authoring_meta") or {}
    runtime_adapter = skill_def.get("runtime_adapter")
    authoring_bundle = dict(
        (package_payload or {}).get("authoring_bundle")
        if isinstance((package_payload or {}).get("authoring_bundle"), dict)
        else (skill_def.get("authoring_bundle") or {})
    )
    runtime_bundle = (
        copy.deepcopy(package_payload.get("runtime_bundle"))
        if isinstance(package_payload, dict) and isinstance(package_payload.get("runtime_bundle"), dict)
        else None
    )
    compiled_dsl = (
        copy.deepcopy(package_payload.get("compiled_dsl"))
        if isinstance(package_payload, dict) and isinstance(package_payload.get("compiled_dsl"), dict)
        else copy.deepcopy(skill_def.get("compiled_dsl") or {})
    )
    product_id = (
        skill_def.get("product_id")
        or authoring_meta.get("product_id")
        or authoring_bundle.get("product_id")
        or skill_code
    )
    authoring_bundle.setdefault("product_id", product_id)
    authoring_bundle.setdefault("review_type", skill_def.get("applicable_review_type"))
    if runtime_adapter:
        authoring_bundle.setdefault("runtime_adapter", runtime_adapter)
    capability_bundle = authoring_bundle.get("capability_bundle")
    capability_bundle = capability_bundle if isinstance(capability_bundle, dict) else {}
    for source_key, bundle_key in (
        ("facts_contract_preset", "facts_contract_preset"),
        ("section_schema_preset", "section_schema_preset"),
        ("report_template_preset", "report_template_preset"),
    ):
        if skill_def.get(source_key):
            capability_bundle.setdefault(bundle_key, skill_def.get(source_key))
            authoring_bundle.setdefault(bundle_key, skill_def.get(source_key))
    if capability_bundle:
        authoring_bundle["capability_bundle"] = capability_bundle
    launch_contract = skill_def.get("launch_contract") or skill_def.get("default_launch_contract")
    authoring_bundle_json = dumps_json(authoring_bundle)
    runtime_bundle_json = dumps_json(runtime_bundle) if isinstance(runtime_bundle, dict) else None
    package_id = str((package_payload or {}).get("package_id") or "").strip() or None
    source_ref = str((package_payload or {}).get("source_ref") or "").strip() or None
    bundle_root_path = str((package_payload or {}).get("bundle_root_path") or "").strip() or None
    method_version = str((package_payload or {}).get("method_version") or "").strip() or None
    method_compile_hash = str((package_payload or {}).get("method_compile_hash") or "").strip() or None
    launch_contract_json = dumps_json(launch_contract) if launch_contract else None

    if skill:
        execute(
            conn,
            """
            UPDATE skills
            SET default_launch_contract_json = CASE
                  WHEN default_launch_contract_json IS NULL OR TRIM(default_launch_contract_json) = ''
                  THEN %s ELSE default_launch_contract_json END,
                updated_at = %s
            WHERE skill_id = %s
            """,
            (launch_contract_json, now, skill_id),
        )

    version = fetch_one(
        conn,
        "SELECT skill_version_id FROM skill_versions WHERE skill_id = %s AND release_note = 'platform_demo' ORDER BY created_at DESC LIMIT 1",
        (skill_id,),
    )
    if not version:
        version_id = str(uuid.uuid4())
        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, clinical_intent,
              logic_notes, input_schema_json, output_schema_json,
              skill_config_json, compiled_dsl_json,
              section_schema_json, facts_contract_json, report_template_json, authoring_meta_json,
              validation_result, validation_messages_json,
              is_published, release_note, runtime_adapter, authoring_bundle_json, runtime_bundle_json,
              launch_contract_json, package_id, source_ref, bundle_root_path, method_version,
              method_compile_hash, source_type, authoring_source, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "v1.0.0",
                skill_def.get("clinical_intent", ""),
                skill_def.get("logic_notes", ""),
                dumps_json(skill_def.get("input_schema") or {}),
                dumps_json(skill_def.get("output_schema") or {}),
                dumps_json(skill_def.get("skill_config") or {}),
                dumps_json(compiled_dsl),
                dumps_json(section_schema) if section_schema else None,
                dumps_json(facts_contract) if facts_contract else None,
                dumps_json(report_template) if report_template else None,
                dumps_json(authoring_meta) if authoring_meta else None,
                "pass",
                "[]",
                1,
                "platform_demo",
                runtime_adapter,
                authoring_bundle_json,
                runtime_bundle_json,
                launch_contract_json,
                package_id,
                source_ref,
                bundle_root_path,
                method_version,
                method_compile_hash,
                "package" if package_id else None,
                "platform_demo",
                now,
            ),
        )
    else:
        if package_id:
            execute(
                conn,
                """
                UPDATE skill_versions
                SET runtime_adapter = %s,
                    authoring_bundle_json = %s,
                    runtime_bundle_json = %s,
                    compiled_dsl_json = %s,
                    launch_contract_json = COALESCE(%s, launch_contract_json),
                    package_id = %s,
                    source_ref = %s,
                    bundle_root_path = %s,
                    method_version = %s,
                    method_compile_hash = %s,
                    source_type = 'package',
                    authoring_source = COALESCE(authoring_source, 'platform_demo')
                WHERE skill_version_id = %s
                """,
                (
                    runtime_adapter,
                    authoring_bundle_json,
                    runtime_bundle_json,
                    dumps_json(compiled_dsl),
                    launch_contract_json,
                    package_id,
                    source_ref,
                    bundle_root_path,
                    method_version,
                    method_compile_hash,
                    version["skill_version_id"],
                ),
            )
        else:
            execute(
                conn,
                """
                UPDATE skill_versions
                SET runtime_adapter = COALESCE(runtime_adapter, %s),
                    authoring_bundle_json = CASE
                      WHEN authoring_bundle_json IS NULL OR TRIM(authoring_bundle_json) = ''
                      THEN %s ELSE authoring_bundle_json END,
                    launch_contract_json = CASE
                      WHEN launch_contract_json IS NULL OR TRIM(launch_contract_json) = ''
                      THEN %s ELSE launch_contract_json END
                WHERE skill_version_id = %s
                """,
                (
                    runtime_adapter,
                    authoring_bundle_json,
                    launch_contract_json,
                    version["skill_version_id"],
                ),
            )
    return skill_id


def _ensure_seed_reference_kb(
    conn,
    *,
    now: str,
    skill_ids: list[str],
    ensure_retrieval_schema: bool = True,
) -> None:
    row = fetch_one(conn, "SELECT doc_id FROM kb_documents WHERE doc_id = %s", (SEED_REFERENCE_DOC_ID,))
    if not row:
        execute(
            conn,
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, source_file_id,
              upload_status, parse_status, index_status,
              total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
              visibility_scope, owner_user_id, source_channel, is_searchable,
              parse_strategy, status_updated_at, kb_tier, department_id,
              retrieval_tier,lifecycle_identity,lifecycle_hash
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s, %s,
              'seed',%s,%s)
            """,
            (
                SEED_REFERENCE_DOC_ID,
                "Case 平台样板参考依据",
                "guideline",
                None,
                "uploaded",
                "success",
                "success",
                1,
                0,
                0,
                1.0,
                now,
                "system",
                "system",
                "seed",
                True,
                "seed",
                "system",
                None,
                SEED_REFERENCE_LIFECYCLE_IDENTITY,
                SEED_REFERENCE_LIFECYCLE_HASH,
            ),
        )
    else:
        execute(
            conn,
            """
            UPDATE kb_documents
            SET doc_title = %s,
                doc_type = %s,
                upload_status = 'uploaded',
                parse_status = 'success',
                index_status = 'success',
                total_pages = 1,
                ocr_pages = 0,
                parse_failed_pages = 0,
                quality_score = 1.0,
                visibility_scope = 'system',
                owner_user_id = 'system',
                source_channel = 'seed',
                is_searchable = TRUE,
                parse_strategy = 'seed',
                kb_tier = 'system',
                retrieval_tier = 'seed',
                lifecycle_identity = %s,
                lifecycle_hash = %s
            WHERE doc_id = %s
            """,
            (
                "Case 平台样板参考依据",
                "guideline",
                SEED_REFERENCE_LIFECYCLE_IDENTITY,
                SEED_REFERENCE_LIFECYCLE_HASH,
                SEED_REFERENCE_DOC_ID,
            ),
        )

    for skill_id in skill_ids:
        binding = fetch_one(
            conn,
            "SELECT binding_id FROM skill_kb_bindings WHERE skill_id = %s AND doc_id = %s",
            (skill_id, SEED_REFERENCE_DOC_ID),
        )
        if not binding:
            execute(
                conn,
                """
                INSERT INTO skill_kb_bindings(
                  binding_id, skill_id, doc_id, binding_scope,
                  enabled, priority, binding_role, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    skill_id,
                    SEED_REFERENCE_DOC_ID,
                    "specific",
                    True,
                    100,
                    "reference",
                    now,
                ),
            )
        else:
            execute(
                conn,
                """
                UPDATE skill_kb_bindings
                SET binding_scope = %s,
                    enabled = %s,
                    priority = %s,
                    binding_role = %s
                WHERE binding_id = %s
                """,
                ("specific", True, 100, "reference", str(binding["binding_id"])),
            )

    if ensure_retrieval_schema and not ensure_pg_schema(conn=conn):
        return

    table_name = get_retrieval_chunks_table()
    chunk_text = SEED_REFERENCE_TEXT
    execute(
        conn,
        """INSERT INTO kb_chunks(
               kb_chunk_id,doc_id,chunk_order,page_no,paragraph_id,chunk_text,created_at,
               evidence_text,evidence_text_hash,retrieval_tier,lifecycle_identity,lifecycle_hash
             ) VALUES(%s,%s,0,1,'seed-p1',%s,%s,%s,%s,'seed',%s,%s)
             ON CONFLICT(kb_chunk_id) DO UPDATE SET
               doc_id=EXCLUDED.doc_id,chunk_order=EXCLUDED.chunk_order,page_no=EXCLUDED.page_no,
               paragraph_id=EXCLUDED.paragraph_id,chunk_text=EXCLUDED.chunk_text,
               evidence_text=EXCLUDED.evidence_text,evidence_text_hash=EXCLUDED.evidence_text_hash,
               retrieval_tier=EXCLUDED.retrieval_tier,lifecycle_identity=EXCLUDED.lifecycle_identity,
               lifecycle_hash=EXCLUDED.lifecycle_hash""",
        (
            SEED_REFERENCE_CHUNK_ID,
            SEED_REFERENCE_DOC_ID,
            chunk_text,
            now,
            chunk_text,
            SEED_REFERENCE_LIFECYCLE_HASH,
            SEED_REFERENCE_LIFECYCLE_IDENTITY,
            SEED_REFERENCE_LIFECYCLE_HASH,
        ),
    )
    execute(
        conn,
        f"""
        INSERT INTO {table_name}(
          chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
          page_no, paragraph_id, chunk_text, chunk_tsv, created_at, updated_at,
          visibility_scope, owner_user_id, file_id, folder_id, lifecycle_status, is_searchable,
          evidence_text,evidence_text_hash,retrieval_tier,lifecycle_identity,lifecycle_hash
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, to_tsvector('simple', %s), NOW(), NOW(),
          %s, %s, %s, %s, %s, %s,
          %s,%s,'seed',%s,%s
        )
        ON CONFLICT (chunk_id) DO UPDATE SET
          source_scope = EXCLUDED.source_scope,
          doc_id = EXCLUDED.doc_id,
          doc_title = EXCLUDED.doc_title,
          doc_version = EXCLUDED.doc_version,
          page_no = EXCLUDED.page_no,
          paragraph_id = EXCLUDED.paragraph_id,
          chunk_text = EXCLUDED.chunk_text,
          chunk_tsv = to_tsvector('simple', EXCLUDED.chunk_text),
          visibility_scope = EXCLUDED.visibility_scope,
          owner_user_id = EXCLUDED.owner_user_id,
          lifecycle_status = EXCLUDED.lifecycle_status,
          is_searchable = EXCLUDED.is_searchable,
          evidence_text = EXCLUDED.evidence_text,
          evidence_text_hash = EXCLUDED.evidence_text_hash,
          retrieval_tier = EXCLUDED.retrieval_tier,
          lifecycle_identity = EXCLUDED.lifecycle_identity,
          lifecycle_hash = EXCLUDED.lifecycle_hash,
          updated_at = NOW()
        """,
        (
            SEED_REFERENCE_CHUNK_ID,
            "kb",
            None,
            None,
            None,
            SEED_REFERENCE_DOC_ID,
            "Case 平台样板参考依据",
            "v1",
            1,
            "seed-p1",
            chunk_text,
            chunk_text,
            "system",
            "system",
            None,
            None,
            "active",
            True,
            chunk_text,
            SEED_REFERENCE_LIFECYCLE_HASH,
            SEED_REFERENCE_LIFECYCLE_IDENTITY,
            SEED_REFERENCE_LIFECYCLE_HASH,
        ),
    )
    from app.retrieval.vector_qdrant import upsert_semantic_chunks

    upsert_semantic_chunks(
        [{
            "chunk_id": SEED_REFERENCE_CHUNK_ID,
            "source_scope": "kb",
            "doc_id": SEED_REFERENCE_DOC_ID,
            "doc_title": "Case 平台样板参考依据",
            "doc_version": "v1",
            "page_no": 1,
            "paragraph_id": "seed-p1",
            "text": chunk_text,
            "evidence_text": chunk_text,
            "evidence_text_hash": SEED_REFERENCE_LIFECYCLE_HASH,
            "retrieval_tier": "seed",
            "lifecycle_identity": SEED_REFERENCE_LIFECYCLE_IDENTITY,
            "lifecycle_hash": SEED_REFERENCE_LIFECYCLE_HASH,
            "lifecycle_status": "active",
            "is_searchable": True,
        }],
        raise_on_error=False,
    )


def _ensure_seed_ppi_reference_kb(
    conn,
    *,
    now: str,
    skill_ids: list[str],
    ensure_retrieval_schema: bool = True,
) -> None:
    row = fetch_one(conn, "SELECT doc_id FROM kb_documents WHERE doc_id = %s", (SEED_PPI_REFERENCE_DOC_ID,))
    if not row:
        execute(
            conn,
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, source_file_id,
              upload_status, parse_status, index_status,
              total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
              visibility_scope, owner_user_id, source_channel, is_searchable,
              parse_strategy, status_updated_at, kb_tier, department_id,
              retrieval_tier,lifecycle_identity,lifecycle_hash
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s, %s,
              'seed',%s,%s)
            """,
            (
                SEED_PPI_REFERENCE_DOC_ID,
                "PPI 表格批量规则筛查参考依据",
                "guideline",
                None,
                "uploaded",
                "success",
                "success",
                1,
                0,
                0,
                1.0,
                now,
                "system",
                "system",
                "seed",
                True,
                "seed",
                "system",
                None,
                SEED_PPI_REFERENCE_LIFECYCLE_IDENTITY,
                SEED_PPI_REFERENCE_LIFECYCLE_HASH,
            ),
        )
    else:
        execute(
            conn,
            """
            UPDATE kb_documents
            SET doc_title = %s,
                doc_type = %s,
                upload_status = 'uploaded',
                parse_status = 'success',
                index_status = 'success',
                total_pages = 1,
                ocr_pages = 0,
                parse_failed_pages = 0,
                quality_score = 1.0,
                visibility_scope = 'system',
                owner_user_id = 'system',
                source_channel = 'seed',
                is_searchable = TRUE,
                parse_strategy = 'seed',
                kb_tier = 'system',
                retrieval_tier = 'seed',
                lifecycle_identity = %s,
                lifecycle_hash = %s
            WHERE doc_id = %s
            """,
            (
                "PPI 表格批量规则筛查参考依据",
                "guideline",
                SEED_PPI_REFERENCE_LIFECYCLE_IDENTITY,
                SEED_PPI_REFERENCE_LIFECYCLE_HASH,
                SEED_PPI_REFERENCE_DOC_ID,
            ),
        )

    for skill_id in skill_ids:
        binding = fetch_one(
            conn,
            "SELECT binding_id FROM skill_kb_bindings WHERE skill_id = %s AND doc_id = %s",
            (skill_id, SEED_PPI_REFERENCE_DOC_ID),
        )
        if not binding:
            execute(
                conn,
                """
                INSERT INTO skill_kb_bindings(
                  binding_id, skill_id, doc_id, binding_scope,
                  enabled, priority, binding_role, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    skill_id,
                    SEED_PPI_REFERENCE_DOC_ID,
                    "specific",
                    True,
                    200,
                    "reference",
                    now,
                ),
            )
        else:
            execute(
                conn,
                """
                UPDATE skill_kb_bindings
                SET binding_scope = %s,
                    enabled = %s,
                    priority = %s,
                    binding_role = %s
                WHERE binding_id = %s
                """,
                ("specific", True, 200, "reference", str(binding["binding_id"])),
            )

    if ensure_retrieval_schema and not ensure_pg_schema(conn=conn):
        return

    table_name = get_retrieval_chunks_table()
    chunk_text = SEED_PPI_REFERENCE_TEXT
    execute(
        conn,
        """INSERT INTO kb_chunks(
               kb_chunk_id,doc_id,chunk_order,page_no,paragraph_id,chunk_text,created_at,
               evidence_text,evidence_text_hash,retrieval_tier,lifecycle_identity,lifecycle_hash
             ) VALUES(%s,%s,0,1,'ppi-seed-p1',%s,%s,%s,%s,'seed',%s,%s)
             ON CONFLICT(kb_chunk_id) DO UPDATE SET
               doc_id=EXCLUDED.doc_id,chunk_order=EXCLUDED.chunk_order,page_no=EXCLUDED.page_no,
               paragraph_id=EXCLUDED.paragraph_id,chunk_text=EXCLUDED.chunk_text,
               evidence_text=EXCLUDED.evidence_text,evidence_text_hash=EXCLUDED.evidence_text_hash,
               retrieval_tier=EXCLUDED.retrieval_tier,lifecycle_identity=EXCLUDED.lifecycle_identity,
               lifecycle_hash=EXCLUDED.lifecycle_hash""",
        (
            SEED_PPI_REFERENCE_CHUNK_ID,
            SEED_PPI_REFERENCE_DOC_ID,
            chunk_text,
            now,
            chunk_text,
            SEED_PPI_REFERENCE_LIFECYCLE_HASH,
            SEED_PPI_REFERENCE_LIFECYCLE_IDENTITY,
            SEED_PPI_REFERENCE_LIFECYCLE_HASH,
        ),
    )
    execute(
        conn,
        f"""
        INSERT INTO {table_name}(
          chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
          page_no, paragraph_id, chunk_text, chunk_tsv, created_at, updated_at,
          visibility_scope, owner_user_id, file_id, folder_id, lifecycle_status, is_searchable,
          evidence_text,evidence_text_hash,retrieval_tier,lifecycle_identity,lifecycle_hash
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, to_tsvector('simple', %s), NOW(), NOW(),
          %s, %s, %s, %s, %s, %s,
          %s,%s,'seed',%s,%s
        )
        ON CONFLICT (chunk_id) DO UPDATE SET
          source_scope = EXCLUDED.source_scope,
          doc_id = EXCLUDED.doc_id,
          doc_title = EXCLUDED.doc_title,
          doc_version = EXCLUDED.doc_version,
          page_no = EXCLUDED.page_no,
          paragraph_id = EXCLUDED.paragraph_id,
          chunk_text = EXCLUDED.chunk_text,
          chunk_tsv = to_tsvector('simple', EXCLUDED.chunk_text),
          visibility_scope = EXCLUDED.visibility_scope,
          owner_user_id = EXCLUDED.owner_user_id,
          lifecycle_status = EXCLUDED.lifecycle_status,
          is_searchable = EXCLUDED.is_searchable,
          evidence_text = EXCLUDED.evidence_text,
          evidence_text_hash = EXCLUDED.evidence_text_hash,
          retrieval_tier = EXCLUDED.retrieval_tier,
          lifecycle_identity = EXCLUDED.lifecycle_identity,
          lifecycle_hash = EXCLUDED.lifecycle_hash,
          updated_at = NOW()
        """,
        (
            SEED_PPI_REFERENCE_CHUNK_ID,
            "kb",
            None,
            None,
            None,
            SEED_PPI_REFERENCE_DOC_ID,
            "PPI 表格批量规则筛查参考依据",
            "v1",
            1,
            "ppi-seed-p1",
            chunk_text,
            chunk_text,
            "system",
            "system",
            None,
            None,
            "active",
            True,
            chunk_text,
            SEED_PPI_REFERENCE_LIFECYCLE_HASH,
            SEED_PPI_REFERENCE_LIFECYCLE_IDENTITY,
            SEED_PPI_REFERENCE_LIFECYCLE_HASH,
        ),
    )
    from app.retrieval.vector_qdrant import upsert_semantic_chunks

    upsert_semantic_chunks(
        [{
            "chunk_id": SEED_PPI_REFERENCE_CHUNK_ID,
            "source_scope": "kb",
            "doc_id": SEED_PPI_REFERENCE_DOC_ID,
            "doc_title": "PPI 表格批量规则筛查参考依据",
            "doc_version": "v1",
            "page_no": 1,
            "paragraph_id": "ppi-seed-p1",
            "text": chunk_text,
            "evidence_text": chunk_text,
            "evidence_text_hash": SEED_PPI_REFERENCE_LIFECYCLE_HASH,
            "retrieval_tier": "seed",
            "lifecycle_identity": SEED_PPI_REFERENCE_LIFECYCLE_IDENTITY,
            "lifecycle_hash": SEED_PPI_REFERENCE_LIFECYCLE_HASH,
            "lifecycle_status": "active",
            "is_searchable": True,
        }],
        raise_on_error=False,
    )


def _ensure_seed_chart_qc_rule_assets(conn, *, now: str) -> None:
    execute(
        conn,
        """
        INSERT INTO rule_collections(
          collection_id, collection_name, capability_type, scope, description,
          status, owner_user_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (collection_id) DO UPDATE SET
          collection_name = EXCLUDED.collection_name,
          capability_type = EXCLUDED.capability_type,
          scope = EXCLUDED.scope,
          description = EXCLUDED.description,
          status = EXCLUDED.status,
          owner_user_id = EXCLUDED.owner_user_id,
          updated_at = EXCLUDED.updated_at
        """,
        (
            SEED_RULE_COLLECTION_ID,
            "样板病历质控规则集",
            "chart_qc",
            "case",
            "PR-10 样板 Skill 使用的最小病历质控规则卡集合。",
            "published",
            "system",
            now,
            now,
        ),
    )
    execute(
        conn,
        """
        INSERT INTO rule_assets(
          rule_id, collection_id, rule_code, rule_name, capability_type, scope,
          severity, rule_card_json, status, owner_user_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (rule_id) DO UPDATE SET
          collection_id = EXCLUDED.collection_id,
          rule_code = EXCLUDED.rule_code,
          rule_name = EXCLUDED.rule_name,
          capability_type = EXCLUDED.capability_type,
          scope = EXCLUDED.scope,
          severity = EXCLUDED.severity,
          rule_card_json = EXCLUDED.rule_card_json,
          status = EXCLUDED.status,
          owner_user_id = EXCLUDED.owner_user_id,
          updated_at = EXCLUDED.updated_at
        """,
        (
            SEED_RULE_ID,
            SEED_RULE_COLLECTION_ID,
            "QC-001",
            "主诉缺项检查",
            "chart_qc",
            "case",
            "medium",
            dumps_json(
                {
                    "applies_to": {
                        "clinical_domains": ["chart_qc"],
                        "capability_types": ["chart_qc"],
                    },
                    "required_views": ["patient_facts", "clinical_typing"],
                    "trigger_hints": ["chief_complaint_missing", "document_incomplete"],
                    "judgment_instruction": "检查病例中是否能明确识别主诉；若主诉缺失或不清晰，标记为需人工复核。",
                    "output_template": {
                        "finding_type": "issue",
                        "title": "病历疑似缺少主诉",
                        "risk_level": "medium",
                    },
                    "explanation_template": "主诉缺失会影响病历完整性判断，应提示人工复核。",
                }
            ),
            "published",
            "system",
            now,
            now,
        ),
    )


def _ensure_seed_directory_table(conn, *, now: str, skill_id: str) -> None:
    file_row = fetch_one(conn, "SELECT file_id FROM files WHERE file_id = %s", (SEED_DIRECTORY_FILE_ID,))
    if not file_row:
        execute(
            conn,
            """
            INSERT INTO files(
              file_id, original_name, stored_path, storage_backend, storage_key, storage_status,
              file_sha256, file_size_bytes, uploaded_by, created_at,
              visibility_scope, owner_user_id, source_channel, lifecycle_status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                SEED_DIRECTORY_FILE_ID,
                "case_platform_directory_seed.csv",
                None,
                "virtual",
                None,
                "unknown",
                "seed-case-platform-directory",
                0,
                "system",
                now,
                "system",
                "system",
                "seed",
                "active",
            ),
        )

    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{SEED_DIRECTORY_TABLE_NAME}" (
          "department" TEXT,
          "contact_name" TEXT,
          "position" TEXT,
          "phone" TEXT,
          "campus" TEXT
        )
        """
    )
    row = fetch_one(conn, f'SELECT COUNT(*) AS cnt FROM "{SEED_DIRECTORY_TABLE_NAME}"', ())
    if int((row or {}).get("cnt", 0)) <= 0:
        for seed_row in SEED_DIRECTORY_ROWS:
            execute(
                conn,
                f'INSERT INTO "{SEED_DIRECTORY_TABLE_NAME}"("department", "contact_name", "position", "phone", "campus") VALUES (%s, %s, %s, %s, %s)',
                seed_row,
            )

    table_row = fetch_one(
        conn,
        "SELECT table_id FROM skill_data_tables WHERE skill_id = %s AND pg_table_name = %s",
        (skill_id, SEED_DIRECTORY_TABLE_NAME),
    )
    if not table_row:
        execute(
            conn,
            """
            INSERT INTO skill_data_tables(
              table_id, skill_id, source_file_id, pg_table_name, original_name,
              sheet_name, column_names, row_count, enabled, owner_user_id, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                skill_id,
                SEED_DIRECTORY_FILE_ID,
                SEED_DIRECTORY_TABLE_NAME,
                "医院通讯录（样板）",
                None,
                dumps_json(["department", "contact_name", "position", "phone", "campus"]),
                len(SEED_DIRECTORY_ROWS),
                True,
                "system",
                now,
                now,
            ),
        )
    else:
        execute(
            conn,
            """
            UPDATE skill_data_tables
            SET source_file_id = %s,
                original_name = %s,
                sheet_name = %s,
                column_names = %s,
                row_count = %s,
                enabled = %s,
                owner_user_id = %s,
                updated_at = %s
            WHERE table_id = %s
            """,
            (
                SEED_DIRECTORY_FILE_ID,
                "医院通讯录（样板）",
                None,
                dumps_json(["department", "contact_name", "position", "phone", "campus"]),
                len(SEED_DIRECTORY_ROWS),
                True,
                "system",
                now,
                str(table_row["table_id"]),
            ),
        )


INITIAL_ADMIN_PASSWORD_FILE = Path("bootstrap") / "initial-admin-password.txt"


def _write_owner_only(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _seed_initial_admin(conn, settings) -> None:
    """Create the first admin; a generated password goes to an owner-only file, never to logs."""
    import secrets as _secrets
    from app.services.auth_service import create_user

    password = settings.initial_admin_password
    password_file = None
    if not password:
        password = _secrets.token_urlsafe(16)
        password_file = Path(settings.storage_root) / INITIAL_ADMIN_PASSWORD_FILE
        try:
            _write_owner_only(password_file, password + "\n")
        except OSError as exc:
            # Without a readable copy the generated password would lock everyone out.
            logger.error(
                "Initial admin not created: could not save the generated password to %s (%s). "
                "Set INITIAL_ADMIN_PASSWORD and restart.",
                password_file,
                exc.__class__.__name__,
            )
            return
    # Use "admin" as user_id to match hardcoded checks in skill_eval.py
    # (_check_owner_or_admin uses user_id == "admin") and skills.py
    # (updated_by = "admin" on import). PR2 will replace these with role checks.
    create_user(
        conn,
        user_id="admin",
        username=settings.initial_admin_username,
        password=password,
        role="admin",
        display_name="系统管理员",
    )
    if password_file is not None:
        logger.warning(
            "Admin user '%s' created with a generated password saved to %s (owner-only). "
            "Log in, change the password, then delete that file. "
            "Set INITIAL_ADMIN_PASSWORD to choose it yourself.",
            settings.initial_admin_username,
            password_file,
        )
    else:
        logger.warning(
            "Admin user '%s' created. Change password immediately!",
            settings.initial_admin_username,
        )


def ensure_seed_data(conn, *, ensure_retrieval_schema: bool = True) -> None:
    now = utc_now_iso()

    # ── PR1-RBAC: Seed admin user if users table is empty ──
    user_count = fetch_one(conn, "SELECT COUNT(*) AS cnt FROM users", ())
    if user_count and user_count["cnt"] == 0:
        _seed_initial_admin(conn, get_settings())

    # ── Seed default skills ──
    for skill_code, skill_name, review_type in DEFAULT_SKILLS:
        skill = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_code = %s", (skill_code,))
        if skill:
            execute(
                conn,
                """
                UPDATE skills
                SET skill_scope = %s,
                    capability_type = %s,
                    execution_profile = %s,
                    updated_at = %s
                WHERE skill_id = %s
                """,
                (
                    "case",
                    "medication_analysis",
                    "medical_strict",
                    now,
                    skill["skill_id"],
                ),
            )
            continue

        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())

        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              skill_scope, capability_type, status, visibility_scope, created_at, updated_at, execution_profile
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                skill_name,
                skill_code,
                "drug",
                review_type,
                "case",
                "medication_analysis",
                "published",
                "system",
                now,
                now,
                "medical_strict",
            ),
        )

        execute(
            conn,
            """
            INSERT INTO skill_versions(
              skill_version_id, skill_id, version_label, clinical_intent,
              logic_notes, contraindication_notes, input_schema_json,
              output_schema_json, rule_templates_json, risk_mapping_rules_json,
              compiled_dsl_json, validation_result, validation_messages_json,
              is_published, release_note, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "v1.0.0",
                "Bootstrap published version",
                "Bootstrap rule set",
                None,
                "{}",
                "{}",
                "[]",
                "[]",
                '{"rules": []}',
                "pass",
                "[]",
                1,
                "seed",
                now,
            ),
        )

    sample_skill_ids: dict[str, str] = {}
    for sample in SAMPLE_SKILLS:
        sample_skill_ids[sample["skill_code"]] = _ensure_sample_skill(
            conn,
            now=now,
            skill_code=sample["skill_code"],
            skill_name=sample["skill_name"],
            skill_category=sample["skill_category"],
            applicable_review_type=sample["applicable_review_type"],
            skill_scope=sample["skill_scope"],
            capability_type=sample.get("capability_type"),
            execution_profile=sample["execution_profile"],
            clinical_intent=sample["clinical_intent"],
            logic_notes=sample["logic_notes"],
            input_schema=sample["input_schema"],
            output_schema=sample["output_schema"],
            skill_config=sample["skill_config"],
            compiled_dsl=sample["compiled_dsl"],
            entry_shell_policy=str(sample.get("entry_shell_policy") or "auto"),
        )

    _ensure_seed_reference_kb(
        conn,
        now=now,
        skill_ids=[
            sample_skill_ids["sample-case-medication-analysis-v1"],
            sample_skill_ids["sample-case-pharma-education-v1"],
            sample_skill_ids["sample-case-chart-qc-v1"],
        ],
        ensure_retrieval_schema=ensure_retrieval_schema,
    )
    # Platform demo skills (PR-B5)
    platform_demo_ids: list[str] = []
    ppi_table_batch_demo_ids: list[str] = []
    for demo_file in PLATFORM_DEMO_SKILL_FILES:
        demo_path = _DEMO_SKILLS_DIR / demo_file
        if demo_path.exists():
            try:
                with demo_path.open("r", encoding="utf-8") as fp:
                    demo_def = json.load(fp)
                demo_id = _ensure_platform_demo_skill(conn, now=now, skill_def=demo_def)
                platform_demo_ids.append(demo_id)
                if str(demo_def.get("skill_code") or "") in {
                    "platform-ppi-table-batch-v1",
                    "platform-ppi-single-json-v1",
                }:
                    ppi_table_batch_demo_ids.append(demo_id)
            except Exception as exc:
                logger.warning("bootstrap: failed to load platform demo skill %s: %s", demo_file, exc)

    # Bind reference KB to platform demo skills
    if platform_demo_ids:
        _ensure_seed_reference_kb(
            conn,
            now=now,
            skill_ids=platform_demo_ids,
            ensure_retrieval_schema=False,
        )
    _ensure_seed_ppi_reference_kb(
        conn,
        now=now,
        skill_ids=ppi_table_batch_demo_ids,
        ensure_retrieval_schema=False,
    )
    bootstrap_ppi_rule_assets(
        conn,
        kb_doc_id_by_key=PPI_RULE_KB_DOC_KEYS,
        strict_sources=True,
    )
    _ensure_ppi_single_agentic_skill(conn, now=now)

    _ensure_seed_chart_qc_rule_assets(conn, now=now)
    _ensure_seed_directory_table(
        conn,
        now=now,
        skill_id=sample_skill_ids["sample-general-directory-query-v1"],
    )

    # ── Nanobot gateway identity binding ──
    # UPSERT: insert or fix stale/inactive record. Role = 'member' (was 'reviewer').
    execute(
        conn,
        """
        INSERT INTO im_user_bindings(
            binding_id, im_platform, im_user_id, platform_user_id,
            role, display_name, is_active, created_at, updated_at
        ) VALUES (%s, 'nanobot', 'gateway', 'nanobot-gateway',
                  'member', 'Nanobot Gateway', true, %s, %s)
        ON CONFLICT (im_platform, im_user_id) DO UPDATE SET
            role = 'member',
            is_active = true,
            platform_user_id = EXCLUDED.platform_user_id,
            display_name = EXCLUDED.display_name,
            updated_at = EXCLUDED.updated_at
        """,
        (str(uuid.uuid4()), now, now),
    )
