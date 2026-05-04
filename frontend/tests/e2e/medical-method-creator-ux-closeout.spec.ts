import { expect, test, type Page, type Route } from "@playwright/test";
import { loadE2EEnv } from "./test-env";
import type { SkillNormalizerMethodRunAssertion } from "../../src/app/(admin)/skills/nl-author/types";

type ApiEnvelope<T> = {
  success: boolean;
  data: T;
  error: null;
};

const frontendDir = process.cwd();
const env = loadE2EEnv(frontendDir);
const corsHeaders = {
  "Access-Control-Allow-Origin": env.baseUrl,
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id, If-None-Match",
  "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
  "Access-Control-Expose-Headers": "ETag, Content-Disposition, Cache-Control, Content-Type, Content-Length",
};

function envelope<T>(data: T): ApiEnvelope<T> {
  return {
    success: true,
    data,
    error: null,
  };
}

async function fulfillJson(route: Route, status: number, data: unknown): Promise<void> {
  await route.fulfill({
    status,
    headers: {
      ...corsHeaders,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
}

function hybridContractPayload() {
  return {
    contract_id: "insurance_appeal_hybrid_v1",
    method_type: "insurance_appeal",
    label: "医保申诉复合运行包 V1",
    status: "contract_defined",
    scripts: [
      {
        label: "申诉适配性扫描",
        purpose: "先检查拒付原因、病例证据和申诉材料是否具备基本一致性。",
        compatibility_scan_required: true,
      },
    ],
    references: [
      { label: "医保政策依据", dependency_type: "policy_kb", dependency_label: "医保政策依据", required: true },
      { label: "病例证据附录", dependency_type: "case_evidence", dependency_label: "病例证据", required: true },
    ],
    artifact_schema: {
      label: "医保申诉材料",
      outputs: [
        { kind: "appeal_letter", label: "申诉正文" },
        { kind: "evidence_appendix", label: "证据附录" },
        { kind: "structured_findings", label: "结构化问题点" },
      ],
      required_sections: ["申诉理由", "病例证据", "医保政策依据", "建议补充材料"],
    },
    publish_gate_requirements: {
      script_compatibility_scan_required: true,
      policy_kb_dependency_required: true,
      method_run_assertion_required: true,
    },
  };
}

function hybridGateReadinessPayload() {
  return {
    status: "contract_defined",
    status_label: "契约已定义",
    summary: "复合方法试跑会检查脚本扫描声明、医保政策依据和输出物完整性；发布仍等待后续版本开放。",
    checks: [
      {
        kind: "script_compatibility",
        label: "脚本兼容性扫描",
        status: "contract_defined",
        status_label: "契约已定义",
        required: true,
        blocking_before_publish: true,
        summary: "确认申诉脚本能处理当前方法输入，并且不会绕过证据约束。",
      },
      {
        kind: "policy_dependency",
        label: "医保政策依据校验",
        status: "contract_defined",
        status_label: "契约已定义",
        required: true,
        blocking_before_publish: true,
        summary: "确认申诉材料绑定医保政策依据。",
      },
      {
        kind: "artifact_outputs",
        label: "输出物完整性",
        status: "contract_defined",
        status_label: "契约已定义",
        required: true,
        blocking_before_publish: true,
        summary: "确认申诉正文、证据附录和结构化问题点都按契约生成。",
      },
    ],
  };
}

async function mockApiCors(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/**`, async (route) => {
    if (route.request().method() !== "OPTIONS") {
      await route.fallback();
      return;
    }
    await route.fulfill({
      status: 204,
      headers: corsHeaders,
    });
  });
}

type MockAuthRole = "admin" | "member" | "viewer";

async function mockAuthMe(page: Page, role: MockAuthRole = "admin"): Promise<void> {
  const username = role === "admin" ? env.adminUsername : `playwright-${role}`;
  await page.route(`${env.apiBaseUrl}/auth/me`, async (route) => {
    await fulfillJson(route, 200, envelope({
      user_id: username,
      username,
      display_name: role === "admin" ? "Playwright Admin" : "Playwright Member",
      role,
    }));
  });
}

async function mockSkills(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skills*`, async (route) => {
    await fulfillJson(route, 200, envelope([
      {
        skill_id: "chart-qc-skill",
        skill_name: "住院病历质控",
        skill_code: "chart_qc_demo",
        skill_category: "医疗质控",
        skill_scope: "case",
        capability_type: "chart_qc",
        runtime_adapter: "clinical_case",
        execution_profile: "medical_strict",
        status: "published",
        current_version: "v1.0",
        published_version: "v1.0",
        visibility_scope: "user",
        can_run: true,
        updated_at: "2026-05-01T10:00:00Z",
      },
    ]));
  });
}

async function mockChartSkillVersions(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skills/chart-qc-skill/versions`, async (route) => {
    await fulfillJson(route, 200, envelope([
      {
        skill_version_id: "chart-qc-skill-version",
        skill_id: "chart-qc-skill",
        version_label: "v1.0",
        skill_scope: "case",
        capability_type: "chart_qc",
        input_schema: {},
        output_schema: {},
        facts_contract: {
          outputs: [
            {
              section_type: "admission_record",
              checklist_category: "入院记录",
              result_file_key: "admission",
              checklist: {
                items: [
                  {
                    id: "admission-chief-complaint",
                    group: "病历完整性",
                    field: "主诉",
                    check: "主诉应体现主要症状、持续时间和就诊原因。",
                    suggestion: "补充主诉关键时间线和主要症状。",
                    rule_ref: "A-01",
                    single_reject: false,
                  },
                  {
                    id: "admission-history",
                    group: "病历完整性",
                    field: "现病史",
                    check: "现病史应覆盖发病过程、诊疗经过和重要阴性症状。",
                    suggestion: "补充诊疗经过和鉴别诊断相关阴性症状。",
                    rule_ref: "A-02",
	                    single_reject: false,
	                  },
	                  ...Array.from({ length: 32 }, (_, index) => ({
	                    id: `admission-extra-${index + 1}`,
	                    group: "病历完整性",
	                    field: `补充检查项 ${index + 1}`,
	                    check: `用于验证规则清单长内容滚动的补充检查项 ${index + 1}。`,
	                    suggestion: "保持规则清单内容在 tab 内部滚动，不撑高弹窗外框。",
	                    rule_ref: `A-${String(index + 3).padStart(2, "0")}`,
	                    single_reject: false,
	                  })),
	                ],
	              },
	            },
            {
              section_type: "discharge_record",
              checklist_category: "出院记录",
              result_file_key: "discharge",
              checklist: {
                items: [
                  {
                    id: "discharge-diagnosis",
                    group: "诊断一致性",
                    field: "出院诊断",
                    check: "出院诊断应与住院期间检查、治疗和病程记录保持一致。",
                    suggestion: "核对诊断依据并补充必要说明。",
                    rule_ref: "D-01",
                    single_reject: true,
                  },
                ],
              },
            },
          ],
        },
        report_template: {
          severity_rules: [
            { rule_ref: "D-01", severity: "critical" },
          ],
        },
        authoring_meta: {
          source_document_title: "住院病历质量控制标准",
          source_document_path: "/mock/standards/chart-qc-inpatient-v1.md",
          local_policy_notes: "用于验证规则依据与规则清单弹窗布局。",
          rule_count: 3,
          single_reject_rules: ["D-01"],
        },
        rule_templates: [],
        risk_mapping_rules: [],
        compiled_dsl: {
          rules: [
            {
              rule_id: "global-diagnosis-consistency",
              checkpoint: "诊断与病程一致性",
              condition: "出院诊断与主要病程记录存在明显冲突。",
              action: "升级为需复核问题。",
              severity: "major",
            },
          ],
        },
        validation_messages: [],
        is_published: true,
        created_at: "2026-05-01T10:00:00Z",
      },
    ]));
  });
}

async function mockKbDocuments(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/kb/documents*`, async (route) => {
    await fulfillJson(route, 200, envelope([]));
  });
}

async function mockChartPresets(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/chart-studio/presets`, async (route) => {
    await fulfillJson(route, 200, envelope({
      section_presets: [],
      facts_presets: [],
      report_presets: [],
    }));
  });
}

async function mockNormalizerFixtures(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-normalize/fixtures`, async (route) => {
    await fulfillJson(route, 200, envelope([
      {
        fixture_id: "fixture-medication",
        title: "用药点评样例",
        scenario_kind: "canonical_case",
        category: "用药点评",
        status: "ready",
        compliance_notice: "合成样例",
      },
    ]));
  });
}

async function mockNormalizerMethodTypes(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-normalize/method-types`, async (route) => {
    await fulfillJson(route, 200, envelope([
      {
        review_type: "chart_qc_case_review",
        label: "病历质控",
        method_type: "chart_qc_case_review",
        method_type_label: "病历质控",
        domain_variant: null,
        domain_variant_label: null,
        support_status: "existing_supported",
        publish_gate: "existing_gate",
        publish_blocked_reason: null,
        next_action: { code: "run_existing_gate", label: "按现有病历质控流程继续" },
        capability_type: "chart_qc",
        facts_contract_id: "chart_qc_inpatient_v1",
        facts_contract_label: "病历质控事实 v1",
        authoring_hint_allowed: true,
        nl_authoring_persist_supported: true,
        method_run_assertion_required: false,
        knowledge_evidence_required: false,
        phase: "Phase 1",
      },
      {
        review_type: "medication_analysis_case_review",
        label: "用药点评",
        method_type: "medication_analysis_case_review",
        method_type_label: "用药点评",
        domain_variant: null,
        domain_variant_label: null,
        support_status: "v2_mvp_supported",
        publish_gate: "after_dryrun",
        publish_blocked_reason: "awaiting_dryrun",
        next_action: { code: "run_dryrun", label: "完成预览后进入试跑检查" },
        capability_type: "medication_analysis",
        facts_contract_id: "generic_clinical_facts_contract_v1",
        facts_contract_label: "通用临床事实契约",
        authoring_hint_allowed: true,
        nl_authoring_persist_supported: true,
        method_run_assertion_required: true,
        knowledge_evidence_required: true,
        phase: "Phase 1",
      },
      {
        review_type: "stroke_medication_review",
        label: "脑卒中用药点评",
        method_type: "medication_analysis_case_review",
        method_type_label: "用药点评",
        domain_variant: "stroke_medication_review",
        domain_variant_label: "脑卒中用药点评",
        support_status: "v2_mvp_supported",
        publish_gate: "after_dryrun",
        publish_blocked_reason: "awaiting_dryrun",
        next_action: { code: "run_dryrun", label: "完成预览后进入试跑检查" },
        capability_type: "medication_analysis",
        facts_contract_id: "generic_clinical_facts_contract_v1",
        facts_contract_label: "通用临床事实契约",
        authoring_hint_allowed: true,
        nl_authoring_persist_supported: true,
        method_run_assertion_required: true,
        knowledge_evidence_required: true,
        phase: "Phase 8",
      },
      {
        review_type: "followup_plan",
        label: "随访计划",
        method_type: "followup_plan",
        method_type_label: "随访计划",
        domain_variant: null,
        domain_variant_label: null,
        support_status: "v2_mvp_supported",
        publish_gate: "after_dryrun",
        publish_blocked_reason: "awaiting_dryrun",
        next_action: { code: "run_dryrun", label: "完成预览后进入试跑检查" },
        capability_type: "clinical_method",
        facts_contract_id: "generic_clinical_facts_contract_v1",
        facts_contract_label: "通用临床事实契约",
        authoring_hint_allowed: true,
        nl_authoring_persist_supported: true,
        method_run_assertion_required: true,
        knowledge_evidence_required: false,
        phase: "Phase 5",
      },
      {
        review_type: "insurance_audit",
        label: "医保审核",
        method_type: "insurance_audit",
        method_type_label: "医保审核",
        domain_variant: null,
        domain_variant_label: null,
        support_status: "planned",
        publish_gate: "never",
        publish_blocked_reason: "type_not_publishable",
        next_action: { code: "planned_type", label: "等待后续版本开放" },
        capability_type: "insurance_audit",
        facts_contract_id: null,
        facts_contract_label: null,
        authoring_hint_allowed: true,
        nl_authoring_persist_supported: false,
        method_run_assertion_required: false,
        knowledge_evidence_required: false,
        phase: "Phase 2",
      },
      {
        review_type: "insurance_appeal",
        label: "医保申诉",
        method_type: "insurance_appeal",
        method_type_label: "医保申诉",
        domain_variant: null,
        domain_variant_label: null,
        support_status: "planned_hybrid",
        publish_gate: "never",
        publish_blocked_reason: "type_not_publishable",
        next_action: { code: "run_hybrid_dryrun", label: "完成预览后进入复合方法试跑检查" },
        capability_type: "hybrid_method",
        facts_contract_id: "generic_clinical_facts_contract_v1",
        facts_contract_label: "通用临床事实契约",
        hybrid_contract: hybridContractPayload(),
        hybrid_gate_readiness: hybridGateReadinessPayload(),
        authoring_hint_allowed: true,
        nl_authoring_persist_supported: true,
        method_run_assertion_required: true,
        knowledge_evidence_required: false,
        phase: "Phase 6",
      },
    ]));
  });
}

async function mockNormalizerCapabilities(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-normalize/capabilities`, async (route) => {
    await fulfillJson(route, 200, envelope([
      {
        capability_id: "extract_patient_facts",
        display_name: "抽取患者事实",
        runtime_step: "extract_patient_facts",
        inputs: ["parsed_text", "chunks"],
        outputs: ["patient_facts"],
        uses_llm: true,
        evidence_behavior: "produces_patient_source_refs",
        applicable_method_types: ["medication_analysis_case_review", "followup_plan"],
        weak_model_notes: "需要分段输入和结构化 schema。",
        validation_issues: [],
        validation_status: "ready",
      },
      {
        capability_id: "extract_clinical_facts_v1",
        display_name: "整理临床事实",
        runtime_step: "extract_clinical_facts_v1",
        inputs: ["patient_facts"],
        outputs: ["clinical_decision_facts"],
        uses_llm: false,
        evidence_behavior: "normalizes_patient_facts",
        applicable_method_types: ["medication_analysis_case_review"],
        weak_model_notes: "依赖患者事实抽取质量。",
        validation_issues: [],
        validation_status: "ready",
      },
    ]));
  });
}

async function mockNormalizerPreview(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-normalize/preview`, async (route) => {
    const requestBody = route.request().postDataJSON() as { nl_description?: string } | null;
    const followupPlan = Boolean(requestBody?.nl_description?.includes("随访计划"));
    const insuranceAppeal = Boolean(requestBody?.nl_description?.includes("医保申诉"));
    const previewOnly = Boolean(requestBody?.nl_description?.includes("医保审核"));
    const methodType = insuranceAppeal ? "insurance_appeal" : previewOnly ? "insurance_audit" : followupPlan ? "followup_plan" : "medication_analysis_case_review";
    const methodLabel = insuranceAppeal ? "医保申诉" : previewOnly ? "医保审核" : followupPlan ? "随访计划" : "用药点评";
    const blockedPreview = previewOnly;
    await fulfillJson(route, 200, envelope({
      draft_id: blockedPreview ? null : insuranceAppeal ? "draft-insurance" : followupPlan ? "draft-followup" : "draft-medication",
      skill_id: blockedPreview ? null : insuranceAppeal ? "skill-insurance" : followupPlan ? "skill-followup" : "skill-medication",
      preview: {
        trigger_conditions: ["住院患者存在用药医嘱"],
        judgment_points: [insuranceAppeal ? "生成医保申诉材料" : followupPlan ? "生成出院后的随访节点" : previewOnly ? "检查医保审核要点" : "检查用药是否有明确适应证"],
        required_sections: ["入院记录", "医嘱", "病程记录"],
        output_format: "列出问题点、触发条件、证据段落和建议动作。",
        evidence_requirement: "每条非缺信息结论必须关联病例证据和知识证据。",
        degraded_markers: [],
      },
      warnings: [],
      method_readiness: {
        method_type: methodType,
        method_type_label: methodLabel,
        domain_variant: null,
        domain_variant_label: null,
        legacy_review_type: methodType,
        support_status: insuranceAppeal ? "planned_hybrid" : previewOnly ? "planned" : "v2_mvp_supported",
        publish_gate: blockedPreview ? "never" : "after_dryrun",
        publish_allowed_now: false,
        publish_blocked_reason: blockedPreview ? "type_not_publishable" : "awaiting_dryrun",
        facts_contract_id: blockedPreview ? null : "generic_clinical_facts_contract_v1",
        facts_contract_label: blockedPreview ? null : "通用临床事实契约",
        hybrid_contract: insuranceAppeal ? hybridContractPayload() : null,
        hybrid_gate_readiness: insuranceAppeal ? hybridGateReadinessPayload() : null,
        capability_chain: [
          {
            group_id: insuranceAppeal ? "hybrid_bundle_contract" : previewOnly ? "authoring_runtime" : "facts",
            group_label: insuranceAppeal ? "复合运行包契约" : previewOnly ? "创作运行路径" : "病例事实抽取",
            capability_ids: blockedPreview ? [] : ["extract_patient_facts", "extract_clinical_facts_v1"],
            status: insuranceAppeal ? "ready" : previewOnly ? "planned" : "ready",
            reason: insuranceAppeal
              ? "运行包需要同时约束脚本扫描、医保政策依据、证据附录和申诉正文输出。"
              : previewOnly
              ? "当前只开放预览层，试跑前还需要对应运行能力包。"
              : followupPlan
                ? "随访计划依赖诊断、治疗过程、出院状态和用药信息，避免脱离病例生成计划。"
                : "用药点评依赖患者事实和临床事实，避免直接从自由文本下结论。",
          },
        ],
        evidence_policy_summary: insuranceAppeal
          ? "医保申诉材料必须同时覆盖病例证据、医保政策依据和输出物完整性。"
          : followupPlan
            ? "随访计划结论必须覆盖病例证据。"
            : "用药点评结论需要同时覆盖病例证据和知识证据。",
        weak_model: {
          status: "pass",
          reasons: [],
          suggested_actions: [],
        },
        llm_budget_estimate: {
          preprocessing_calls: 1,
          reasoning_calls: insuranceAppeal ? 2 : 1,
          reporting_calls: insuranceAppeal ? 2 : 1,
        },
        next_action: {
          code: insuranceAppeal ? "run_hybrid_dryrun" : previewOnly ? "planned_type" : "run_dryrun",
          label: insuranceAppeal ? "完成预览后进入复合方法试跑检查" : previewOnly ? "等待后续版本开放" : "完成试跑验证",
        },
        warnings: (blockedPreview || insuranceAppeal) ? [
          {
            code: "method_type_not_publishable",
            severity: "blocking",
            message: insuranceAppeal
              ? "当前复合方法已开放试跑判定，但当前版本尚未开放发布。"
              : "当前方法类型已列入路线图，但当前版本暂未开放试跑或发布。",
          },
          ...(blockedPreview ? [{
            code: "facts_contract_missing",
            severity: "blocking",
            message: "当前方法缺少事实契约，无法稳定抽取病历事实。",
          }] : []),
        ] : [],
      },
      mapping_coverage: {
        section_roles_mapped: [],
        fact_paths_mapped: [],
        section_roles_missing: [],
        fact_paths_missing: [],
      },
      publishable: !blockedPreview && !insuranceAppeal,
      applicable_review_type: methodType,
      review_type_source: "auto_inferred",
      candidate_review_types: [],
      needs_review_type_confirmation: false,
    }));
  });
}

function methodRunAssertion(
  status: "succeeded" | "failed",
  blockingReasons: string[],
): SkillNormalizerMethodRunAssertion {
  const budgetExceeded = blockingReasons.includes("budget_exceeded");
  const runSucceeded = status === "succeeded" || budgetExceeded;
  const reasoningAttemptCount = budgetExceeded ? 31 : 1;
  const reasoningLimit = budgetExceeded
    ? [{
        code: "reasoning_attempt_count_budget_exceeded",
        category: "reasoning",
        category_label: "推理",
        metric: "attempt_count",
        actual: 31,
        limit: 30,
        message: "推理超过当前模型调用预算",
      }]
    : [];
  return {
    assertion_version: 1,
    run_id: "run-medication",
    skill_id: "skill-medication",
    skill_version_id: "version-medication",
    task_archetype: "medication_analysis_case_review",
    run_status: runSucceeded ? "success" : "queued",
    status,
    final_outcome: runSucceeded ? "normal" : "blocked",
    finding_count: runSucceeded ? 1 : 0,
    non_insufficient_finding_count: runSucceeded ? 1 : 0,
    evidence_link_count: runSucceeded ? 2 : 0,
    findings_without_patient_evidence_count: 0,
    findings_without_required_knowledge_evidence_count: 0,
    findings_without_policy_evidence_count: 0,
    hybrid_gate_assertion: null,
    fallback_only: false,
    llm_call_count_estimated: null,
    llm_call_count_actual: 1,
    llm_attempt_count_actual: reasoningAttemptCount,
    llm_budget_actual: {
      budget_version: 1,
      source: "llm_call_audit",
      budget_exceeded: budgetExceeded,
      logical_call_count: 1,
      attempt_count: reasoningAttemptCount,
      retry_inflation: budgetExceeded ? 30 : 0,
      prompt_tokens: budgetExceeded ? 360 : 120,
      completion_tokens: 40,
      total_tokens: budgetExceeded ? 400 : 160,
      error_attempt_count: 0,
      categories: [
        {
          category: "preprocessing",
          label: "预处理",
          counted_tasks: ["extract_patient_facts", "extract_segment_facts"],
          max_logical_calls: null,
          max_attempts: null,
          budget_exceeded: false,
          logical_call_count: 0,
          attempt_count: 0,
          retry_inflation: 0,
          prompt_tokens: 0,
          completion_tokens: 0,
          total_tokens: 0,
          error_attempt_count: 0,
          task_names: [],
          exceeded_limits: [],
        },
        {
          category: "reasoning",
          label: "推理",
          counted_tasks: ["run_reasoning_units"],
          max_logical_calls: 20,
          max_attempts: 30,
          budget_exceeded: budgetExceeded,
          logical_call_count: 1,
          attempt_count: reasoningAttemptCount,
          retry_inflation: budgetExceeded ? 30 : 0,
          prompt_tokens: budgetExceeded ? 360 : 120,
          completion_tokens: 40,
          total_tokens: budgetExceeded ? 400 : 160,
          error_attempt_count: 0,
          task_names: ["run_reasoning_units"],
          exceeded_limits: reasoningLimit,
        },
        {
          category: "reporting",
          label: "报告",
          counted_tasks: ["generate_report"],
          max_logical_calls: 3,
          max_attempts: 5,
          budget_exceeded: false,
          logical_call_count: 0,
          attempt_count: 0,
          retry_inflation: 0,
          prompt_tokens: 0,
          completion_tokens: 0,
          total_tokens: 0,
          error_attempt_count: 0,
          task_names: [],
          exceeded_limits: [],
        },
      ],
      task_breakdown: [],
      exceeded_limits: reasoningLimit,
    },
    budget_exceeded: budgetExceeded,
    derived_status_breakdown: {
      pass: runSucceeded ? 1 : 0,
      warning: 0,
      failed: 0,
      insufficient_info: 0,
      blocked: runSucceeded ? 0 : 1,
    },
    blocking_reasons: blockingReasons,
    next_action: {
      code: status === "succeeded" ? "approve" : budgetExceeded ? "reduce_complexity" : "rerun",
      label: status === "succeeded" ? "确认试跑通过" : budgetExceeded ? "降低方法复杂度后重新试跑" : "等待试跑完成",
    },
  };
}

function insuranceAppealAssertion(status: "succeeded" | "failed", blockingReasons: string[]) {
  const missingArtifact = blockingReasons.includes("artifact_output_missing");
  const policyMissing = blockingReasons.includes("policy_evidence_missing");
  const base = methodRunAssertion(status, blockingReasons);
  return {
    ...base,
    skill_id: "skill-insurance",
    skill_version_id: "version-insurance",
    task_archetype: "insurance_appeal",
    evidence_link_count: policyMissing ? 1 : 2,
    findings_without_policy_evidence_count: policyMissing ? 1 : 0,
    hybrid_gate_assertion: {
      contract_id: "insurance_appeal_hybrid_v1",
      status,
      checks: [
        {
          code: "script_compatibility",
          label: "脚本兼容性扫描",
          status: "succeeded",
          message: "复合运行包已声明脚本兼容扫描要求。",
        },
        {
          code: "policy_evidence",
          label: "医保政策依据校验",
          status: policyMissing ? "failed" : "succeeded",
          message: policyMissing ? "1 条非缺信息申诉结果缺少医保政策依据。" : "所有非缺信息申诉结果均已绑定医保政策依据。",
        },
        {
          code: "artifact_outputs",
          label: "输出物完整性",
          status: missingArtifact ? "failed" : "succeeded",
          message: missingArtifact ? "申诉材料输出不完整。" : "申诉正文、证据附录和结构化问题点均已生成。",
        },
      ],
      present_artifact_kinds: missingArtifact ? ["appeal_letter", "structured_findings"] : ["appeal_letter", "evidence_appendix", "structured_findings"],
      missing_artifact_kinds: missingArtifact ? ["evidence_appendix"] : [],
      missing_artifact_labels: missingArtifact ? ["证据附录"] : [],
      issues: [],
    },
    next_action: {
      code: status === "succeeded" ? "approve" : policyMissing ? "bind_evidence" : "complete_hybrid_gate",
      label: status === "succeeded" ? "确认试跑通过" : policyMissing ? "补齐结果证据后重新试跑" : "补齐申诉材料输出后重新试跑",
    },
  };
}

async function mockNormalizerDryrun(
  page: Page,
  finalAssertion: SkillNormalizerMethodRunAssertion = methodRunAssertion("succeeded", []),
): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-normalize/dryrun`, async (route) => {
    await fulfillJson(route, 200, envelope({
      run_id: "run-medication",
      run_purpose: "authoring_dryrun",
      status: "queued",
      findings_count: 1,
      method_run_assertion: methodRunAssertion("failed", ["run_not_completed"]),
    }));
  });

  await page.route(`${env.apiBaseUrl}/skill-normalize/dryrun-assertion`, async (route) => {
    await fulfillJson(route, 200, envelope(finalAssertion));
  });
}

async function mockReviewDetail(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/skill-runs/run-medication/case-detail`, async (route) => {
    await fulfillJson(route, 200, envelope({
      run_id: "run-medication",
      case_name: "用药点评样例",
      patient_id_masked: "P-001",
      review_types: ["medication_analysis_case_review"],
      status: "success",
      final_outcome: "normal",
      overall_summary: "已完成样例试跑。",
      model_info: "mock",
      skill_versions_used: ["version-medication"],
      findings: [
        {
          finding_id: "finding-1",
          finding_type: "medication_issue",
          conclusion_text: "存在需要关注的用药问题",
          risk_level: "medium",
          reasoning_path: "基于医嘱与指南证据完成判断。",
          recommendation: "建议药师复核。",
        },
      ],
      doctor_report: {
        summary: {
          critical: 0,
          issue: 1,
          needs_plan: 0,
          ok: 0,
          insufficient: 0,
        },
        items: [
          {
            finding_id: "finding-1",
            problem: "存在需要关注的用药问题",
            risk_level: "medium",
            reason: "基于医嘱与指南证据完成判断。",
            recommendation: "建议药师复核。",
          },
        ],
        markdown: "",
      },
    }));
  });
}

async function mockCommonApi(
  page: Page,
  options: { finalAssertion?: SkillNormalizerMethodRunAssertion; role?: MockAuthRole } = {},
): Promise<void> {
  await mockApiCors(page);
  await mockAuthMe(page, options.role ?? "admin");
  await mockSkills(page);
  await mockChartSkillVersions(page);
  await mockKbDocuments(page);
  await mockChartPresets(page);
  await mockNormalizerFixtures(page);
  await mockNormalizerMethodTypes(page);
  await mockNormalizerCapabilities(page);
  await mockNormalizerPreview(page);
  await mockNormalizerDryrun(page, options.finalAssertion);
  await mockReviewDetail(page);
}

async function expectNoDeveloperTerminology(page: Page): Promise<void> {
  for (const term of [
    "Phase 1",
    "Phase 1 主作者路径",
    "旧 review type",
    "旧接口",
    "applicable_review_type",
    "method_type",
    "domain_variant",
    "review_type",
    "legacy alias",
    "dry-run assertion",
    "method_run_assertion",
    "draft_only",
    "publishable",
    "Readiness",
    "run_id",
    "authoring_dryrun",
    "queued",
    "capability_ids",
    "runtime_step",
    "extract_patient_facts",
    "extract_clinical_facts_v1",
    "run_reasoning_units",
    "hybrid_contract",
    "artifact_schema",
    "script_id",
    "policy_kb",
    "dependency_type",
    "script_compatibility",
    "pending_integration",
    "contract_defined",
  ]) {
    await expect(page.getByText(term)).toHaveCount(0);
  }
}

test.describe("medical method creator phase 1 UX closeout", () => {
  test("skill studio routes clinical creation to the method creator", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/skill-studio", { waitUntil: "networkidle" });

    await expect(page.getByRole("heading", { name: "创作中心" })).toBeVisible();
    await expect(page.getByRole("link", { name: "新建临床方法" }).first()).toHaveAttribute("href", "/skills/nl-author");
    await expect(page.getByRole("link", { name: "自然语言创建" })).toHaveAttribute("href", "/skills/nl-author");
    await expect(page.getByRole("link", { name: "类型治理" })).toHaveAttribute("href", "/skills/type-registry");
    await expect(page.getByRole("link", { name: "能力治理" })).toHaveAttribute("href", "/skills/capability-catalog");
    await expect(page.getByText("用自然语言创建用药点评等证据审计方法")).toBeVisible();
    await expect(page.getByText("创建和管理病例、病历、质控、用药点评等临床技能")).toHaveCount(0);
  });

  test("type registry governance shows read-only gate and evidence metadata", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/skills/type-registry", { waitUntil: "networkidle" });

    await expect(page.getByText("类型注册表")).toBeVisible();
    await expect(page.getByText("门禁矩阵")).toBeVisible();
    await expect(page.getByText("脑卒中用药点评").first()).toBeVisible();
    await expect(page.getByText("stroke_medication_review")).toBeVisible();
    await expect(page.getByText("试跑后发布").first()).toBeVisible();
    await expect(page.getByText("知识证据").first()).toBeVisible();
    await expect(page.getByText("复合契约")).toBeVisible();
    await expect(page.getByText("可写 registry")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "刷新" })).toBeEnabled();
  });

  test("capability catalog governance shows read-only runtime and validation metadata", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/skills/capability-catalog", { waitUntil: "networkidle" });

    await expect(page.getByText("能力目录治理").first()).toBeVisible();
    await expect(page.getByText("能力矩阵")).toBeVisible();
    await expect(page.getByText("抽取患者事实")).toBeVisible();
    await expect(page.getByText("extract_patient_facts").first()).toBeVisible();
    await expect(page.getByText("medication_analysis_case_review").first()).toBeVisible();
    await expect(page.getByText("需要分段输入和结构化 schema。")).toBeVisible();
    await expect(page.getByText("目录校验通过").first()).toBeVisible();
    await expect(page.getByText("可写 capability")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "刷新" })).toBeEnabled();
  });

  test("registry governance routes stay admin-only for direct URL entry", async ({ page }) => {
    await mockCommonApi(page, { role: "member" });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/skills/type-registry", { waitUntil: "domcontentloaded" });
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByText("类型注册表")).toHaveCount(0);

    await page.goto("/skills/capability-catalog", { waitUntil: "domcontentloaded" });
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByText("能力目录治理")).toHaveCount(0);
  });

  for (const viewport of [
    { name: "desktop", width: 1440, height: 900 },
    { name: "tablet", width: 1024, height: 768 },
    { name: "mobile", width: 390, height: 844 },
  ]) {
    test(`registry governance surfaces stay readable on ${viewport.name}`, async ({ page }) => {
      await mockCommonApi(page);
      await page.setViewportSize({ width: viewport.width, height: viewport.height });

      await page.goto("/skills/type-registry", { waitUntil: "networkidle" });
      await expect(page.getByText("类型注册表").first()).toBeVisible();
      await expect(page.getByText("门禁矩阵")).toBeVisible();
      await expect(page.getByText("脑卒中用药点评").first()).toBeVisible();
      await expect(page.getByText("可写 registry")).toHaveCount(0);

      await page.goto("/skills/capability-catalog", { waitUntil: "networkidle" });
      await expect(page.getByText("能力目录治理").first()).toBeVisible();
      await expect(page.getByText("能力矩阵")).toBeVisible();
      await expect(page.getByText("抽取患者事实")).toBeVisible();
      await expect(page.getByText("可写 capability")).toHaveCount(0);
    });
  }

  test("chart workbench presents itself as maintenance, not the default creator", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1024, height: 768 });

    await page.goto("/skill-studio/chart", { waitUntil: "networkidle" });

    await expect(page.getByRole("heading", { name: "病历工作台" })).toBeVisible();
    await expect(page.getByText("维护、精修、调试已生成的病历质控、事件触发和病例型临床方法")).toBeVisible();
    await expect(page.getByRole("link", { name: "新建临床方法" })).toHaveAttribute("href", "/skills/nl-author");
    await page.getByRole("button", { name: "高级新建" }).click();
    await expect(page.getByRole("heading", { name: "高级新建 chart_qc / 事件触发技能" })).toBeVisible();
    await expect(page.getByText("普通用药点评或新的临床方法建议从“新建临床方法”开始")).toBeVisible();
    await expect(page.getByText("chart_qc_inpatient_v1")).toBeVisible();
    await expect(page.getByText("这里不创建 V2 用药点评")).toBeVisible();
    await expect(page.getByText("新建病历类技能")).toHaveCount(0);
  });

  for (const viewport of [
    { name: "desktop", width: 1440, height: 900 },
    { name: "mobile", width: 390, height: 844 },
  ]) {
    test(`chart rule preview keeps a stable dialog frame across tabs on ${viewport.name}`, async ({ page }) => {
      await mockCommonApi(page);
      await page.setViewportSize({ width: viewport.width, height: viewport.height });

      await page.goto("/skill-studio/chart", { waitUntil: "networkidle" });
      await page.getByRole("button", { name: "规则依据/清单" }).click();

      const dialog = page.getByTestId("chart-rule-preview-dialog");
      await expect(dialog).toBeVisible();
      await expect(dialog).toHaveAttribute("data-state", "open");
      await expect(dialog.locator(".animate-spin")).toHaveCount(0);
      await expect(dialog.getByText("住院病历质量控制标准")).toBeVisible();

      const basisBox = await dialog.boundingBox();
      await page.getByRole("tab", { name: "规则清单" }).click();
	      await expect(dialog.getByText("入院记录")).toBeVisible();
	      await expect(dialog.getByText("出院记录")).toBeVisible();
	      const checklistBox = await dialog.boundingBox();
	      const checklistPanelScrollable = await dialog
	        .locator('[role="tabpanel"][data-state="active"]')
	        .evaluate((element) => element.scrollHeight > element.clientHeight);

	      expect(Math.abs((basisBox?.height ?? 0) - (checklistBox?.height ?? 0))).toBeLessThanOrEqual(4);
	      expect(Math.abs((basisBox?.width ?? 0) - (checklistBox?.width ?? 0))).toBeLessThanOrEqual(4);
	      expect(checklistPanelScrollable).toBe(true);
	    });
  }

  test("chart advanced creation preserves selected clinical event mode", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1024, height: 768 });

    const createResponseGate: { release?: () => void } = {};
    await page.route(`${env.apiBaseUrl}/chart-studio/skills`, async (route) => {
      await new Promise<void>((resolve) => {
        createResponseGate.release = resolve;
      });
      await fulfillJson(route, 200, envelope({
        skill_id: "created-clinical-event",
        version_id: "created-version",
      }));
    });

    await page.goto("/skill-studio/chart", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "高级新建" }).click();
    await page.getByRole("button", { name: "事件触发型" }).click();
    await expect(page.getByText("不加载 chart_qc 预设")).toBeVisible();

    await page.getByLabel("技能名称").fill("实验室预警");
    await page.getByLabel("技能编码").fill("lab-alert-review");

    const createRequestPromise = page.waitForRequest((request) =>
      request.url() === `${env.apiBaseUrl}/chart-studio/skills` &&
      request.method() === "POST",
    );
    await page.getByRole("button", { name: "创建" }).click();
    const createRequest = await createRequestPromise;
    await expect(page.getByRole("button", { name: "创建" })).toBeDisabled();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("heading", { name: "高级新建 chart_qc / 事件触发技能" })).toBeVisible();

    const payload = JSON.parse(createRequest.postData() || "{}") as Record<string, unknown>;

    expect(payload).toMatchObject({
      skill_name: "实验室预警",
      skill_code: "lab-alert-review",
      clinical_mode: "clinical_event",
    });
    expect(payload.preset_bundle_id).toBeUndefined();

    createResponseGate.release?.();
    await expect(page).toHaveURL(/\/skill-studio\/chart\/created-clinical-event\?returnTo=\/skill-studio\/chart$/);
  });

  for (const viewport of [
    { name: "desktop", width: 1440, height: 900 },
    { name: "narrow", width: 1024, height: 768 },
    { name: "mobile", width: 390, height: 844 },
  ]) {
    test(`nl authoring page uses user-facing method creator terminology on ${viewport.name}`, async ({ page }) => {
      await mockCommonApi(page);
      await page.setViewportSize({ width: viewport.width, height: viewport.height });

      await page.goto("/skills/nl-author", { waitUntil: "networkidle" });

      await expect(page.getByRole("heading", { name: "新建临床方法" })).toBeVisible();
      await expect(page.getByText("Medical Method Creator")).toBeVisible();
      await expect(page.getByText("系统会识别方法类型和领域路径")).toBeVisible();
      await expectNoDeveloperTerminology(page);

      await page.locator("textarea").first().fill("创建一个用药点评方法，检查住院患者是否存在不合理用药。");
      await page.getByRole("button", { name: "经验性草稿" }).click();
      await page.getByRole("button", { name: "生成预览" }).click();

      await expect(page.getByText("方法就绪度").first()).toBeVisible();
      await expect(page.getByText("展示当前方法的支持等级、发布门禁与下一步建议。")).toBeVisible();
      await expect(page.getByText("用药点评依赖患者事实和临床事实")).toBeVisible();
      await expect(page.getByText("抽取患者事实")).toBeVisible();
      await expectNoDeveloperTerminology(page);

      await page.getByRole("button", { name: "开始试跑" }).click();
      await expect(page.getByText("状态：已完成")).toBeVisible();
      await expect(page.getByText("创作试跑")).toBeVisible();
      await expect(page.getByText("判定通过", { exact: true })).toBeVisible();
      await expect(page.getByText("模型调用预算观察")).toBeVisible();
      await expect(page.getByText("推理", { exact: true })).toBeVisible();
      await expectNoDeveloperTerminology(page);
    });
  }

  test("nl authoring explains the budget soft gate after a trial run exceeds it", async ({ page }) => {
    await mockCommonApi(page, {
      finalAssertion: methodRunAssertion("failed", ["budget_exceeded"]),
    });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/skills/nl-author", { waitUntil: "networkidle" });

    await page.locator("textarea").first().fill("创建一个用药点评方法，检查住院患者是否存在不合理用药。");
    await page.getByRole("button", { name: "经验性草稿" }).click();
    await page.getByRole("button", { name: "生成预览" }).click();
    await page.getByRole("button", { name: "开始试跑" }).click();

    await expect(page.getByText("判定未通过", { exact: true })).toBeVisible();
    await expect(page.getByText("预算：已超出")).toBeVisible();
    await expect(page.getByText("超过当前门禁")).toBeVisible();
    await expect(page.getByText("已超过：尝试次数 31 / 门禁 30")).toBeVisible();
    await expect(page.getByText("降低方法复杂度后重新试跑")).toBeVisible();
    await expect(page.getByRole("button", { name: "确认试跑通过" })).toBeDisabled();
    await expectNoDeveloperTerminology(page);
  });

  test("nl authoring lets followup plan enter the trial-run gate", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/skills/nl-author", { waitUntil: "networkidle" });

    await page.locator("textarea").first().fill("创建一个随访计划方法，安排出院后的复诊与用药随访。");
    await page.getByRole("button", { name: "经验性草稿" }).click();
    await page.getByRole("button", { name: "生成预览" }).click();

    await expect(page.getByText("随访计划").first()).toBeVisible();
    await expect(page.getByText("当前已支持").first()).toBeVisible();
    await expect(page.getByText("试跑判定通过后才可发布")).toBeVisible();
    await expect(page.getByRole("button", { name: "开始试跑" })).toBeEnabled();

    await page.getByRole("button", { name: "开始试跑" }).click();
    await expect(page.getByText("判定通过", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "确认试跑通过" })).toBeEnabled();
    await expectNoDeveloperTerminology(page);
  });

  test("nl authoring keeps preview-only types from enabling trial run or publish", async ({ page }) => {
    await mockCommonApi(page);
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/skills/nl-author", { waitUntil: "networkidle" });

    await page.locator("textarea").first().fill("创建一个医保审核方法，检查住院患者费用是否符合医保要求。");
    await page.getByRole("button", { name: "经验性草稿" }).click();
    await page.getByRole("button", { name: "生成预览" }).click();

    await expect(page.getByText("医保审核").first()).toBeVisible();
    await expect(page.getByText("类型开放视图")).toBeVisible();
    await expect(page.getByText("当前已支持").first()).toBeVisible();
    await expect(page.getByText("随访计划").first()).toBeVisible();
    await expect(page.getByText("医保申诉")).toBeVisible();
    await expect(page.getByText("复合方法已规划")).toBeVisible();
    await expect(page.getByText("当前方法类型已列入计划，当前版本尚未开放试跑和发布")).toBeVisible();
    await expect(page.getByText("当前方法类型已列入计划，当前版本暂未开放发布")).toBeVisible();
    await expect(page.getByRole("button", { name: "开始试跑" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "发布", exact: true })).toBeDisabled();
    await expectNoDeveloperTerminology(page);
  });

  for (const viewport of [
    { name: "desktop", width: 1440, height: 900 },
    { name: "tablet", width: 1024, height: 768 },
    { name: "mobile", width: 390, height: 844 },
  ]) {
    test(`nl authoring explains the hybrid contract for insurance appeal and keeps publish closed (${viewport.name})`, async ({ page }) => {
      await mockCommonApi(page, {
        finalAssertion: insuranceAppealAssertion("failed", ["artifact_output_missing"]),
      });
      await page.setViewportSize({ width: viewport.width, height: viewport.height });

      await page.goto("/skills/nl-author", { waitUntil: "networkidle" });

      await page.locator("textarea").first().fill("创建一个医保申诉方法，生成申诉正文和证据附录。");
      await page.getByRole("button", { name: "经验性草稿" }).click();
      await page.getByRole("button", { name: "生成预览" }).click();

      await expect(page.getByText("医保申诉").first()).toBeVisible();
      await expect(page.getByText("复合方法已规划").first()).toBeVisible();
      await expect(page.getByText("复合运行包", { exact: true })).toBeVisible();
      await expect(page.getByText("医保申诉复合运行包 V1")).toBeVisible();
      await expect(page.getByText("门禁准备度")).toBeVisible();
      await expect(page.getByText("脚本兼容性扫描", { exact: true })).toBeVisible();
      await expect(page.getByText("医保政策依据校验", { exact: true })).toBeVisible();
      await expect(page.getByText("输出物完整性", { exact: true })).toBeVisible();
      await expect(page.getByText("确认申诉材料绑定医保政策依据。")).toBeVisible();
      await expect(page.getByText("医保申诉材料必须同时覆盖病例证据、医保政策依据和输出物完整性。")).toBeVisible();
      await expect(page.getByText("申诉适配性扫描")).toBeVisible();
      await expect(page.getByText("需兼容扫描")).toBeVisible();
      await expect(page.getByText("医保政策依据 · 医保政策依据")).toBeVisible();
      await expect(page.getByText("申诉正文", { exact: true })).toBeVisible();
      await expect(page.getByText("证据附录", { exact: true })).toBeVisible();
      await expect(page.getByText("结构化问题点", { exact: true })).toBeVisible();
      await expect(page.getByText("insurance_appeal_hybrid_v1")).toHaveCount(0);
      await expect(page.getByRole("button", { name: "开始试跑" })).toBeEnabled();
      await expect(page.getByRole("button", { name: "发布", exact: true })).toBeDisabled();
      await page.getByRole("button", { name: "开始试跑" }).click();
      await expect(page.getByText("复合方法试跑检查")).toBeVisible();
      await expect(page.getByText("申诉材料输出不完整。")).toBeVisible();
      await expect(page.getByText("缺少输出物：证据附录")).toBeVisible();
      await expect(page.getByText("补齐申诉材料输出后重新试跑")).toBeVisible();
      await expect(page.getByRole("button", { name: "确认试跑通过" })).toBeDisabled();
      await expect(page.getByRole("button", { name: "发布", exact: true })).toBeDisabled();
      await expectNoDeveloperTerminology(page);
    });
  }
});
