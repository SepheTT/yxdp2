export const NL_ALLOWED_REVIEW_TYPES = [
  "chart_qc_case_review",
  "medication_analysis_case_review",
  "stroke_medication_review",
  "pneumonia_medication_review",
  "ppi_medication_review",
  "antibiotic_medication_review",
  "followup_plan",
  "personalized_medication_plan",
  "insurance_audit",
  "insurance_appeal",
  "clinical_pathway_review",
  "custom_clinical_method",
] as const;

export const NL_METHOD_TYPES = [
  "chart_qc_case_review",
  "medication_analysis_case_review",
  "followup_plan",
  "personalized_medication_plan",
  "insurance_audit",
  "insurance_appeal",
  "clinical_pathway_review",
  "custom_clinical_method",
] as const;

export const NL_DOMAIN_VARIANTS = [
  "stroke_medication_review",
  "pneumonia_medication_review",
  "ppi_medication_review",
  "antibiotic_medication_review",
] as const;

// NL authoring still sends the author's selection through the legacy request
// field. Response rendering should use method type + domain variant from
// method_readiness as the primary state.
export const NL_AUTHORING_SUPPORTED_REVIEW_TYPES = [
  "chart_qc_case_review",
  "medication_analysis_case_review",
  "stroke_medication_review",
  "followup_plan",
  "insurance_appeal",
] as const;

export const METHOD_RUN_ASSERTION_METHOD_TYPES = [
  "medication_analysis_case_review",
  "followup_plan",
  "insurance_appeal",
] as const;

export type NlAllowedReviewType = (typeof NL_ALLOWED_REVIEW_TYPES)[number];
export type NlMethodType = (typeof NL_METHOD_TYPES)[number];
export type NlDomainVariant = (typeof NL_DOMAIN_VARIANTS)[number];
export type NlAuthoringSupportedReviewType =
  (typeof NL_AUTHORING_SUPPORTED_REVIEW_TYPES)[number];

export function requiresMethodRunAssertion(methodType: string | null | undefined): boolean {
  return METHOD_RUN_ASSERTION_METHOD_TYPES.includes(methodType as (typeof METHOD_RUN_ASSERTION_METHOD_TYPES)[number]);
}

export type SkillNormalizerSourceType =
  | "guideline_doc"
  | "hospital_protocol"
  | "clinical_experience";

export type SkillNormalizerSourceSpec = {
  type: SkillNormalizerSourceType;
  doc_ids: string[];
};

export type SkillNormalizerReviewTypeSource =
  | "auto_inferred"
  | "author_hint"
  | "candidate_pending_confirmation"
  | "undetermined";

export type SkillNormalizerWarningCode =
  | "draft_validation_failed"
  | "insufficient_mapping_coverage"
  | "numeric_threshold_downgraded"
  | "iterate_required"
  | "method_source_doc_id_undetermined"
  | "applicable_review_type_undetermined"
  | "applicable_review_type_confirmation_required";

export type SkillNormalizerWarning = {
  code: SkillNormalizerWarningCode | string;
  detail?: string | null;
  missing_items?: string[];
  affected_line_name?: string | null;
};

export type SkillNormalizerSupportStatus =
  | "existing_supported"
  | "v2_mvp_supported"
  | "draft_only"
  | "planned"
  | "planned_hybrid"
  | "candidate";

export type SkillNormalizerPublishGate =
  | "existing_gate"
  | "after_dryrun"
  | "never";

export const ASSERTION_BLOCK_REASON_COPY: Record<string, string> = {
  run_not_completed: "试跑尚未完成",
  run_not_succeeded: "试跑未成功",
  final_outcome_blocked: "最终结果被阻断",
  final_outcome_insufficient_info: "缺少足够信息",
  fallback_only: "只生成了系统兜底结果",
  patient_evidence_missing: "存在结果缺少病例证据",
  knowledge_evidence_missing: "存在用药点评结果缺少知识证据",
  policy_evidence_missing: "存在申诉结果缺少医保政策依据",
  artifact_output_missing: "申诉材料输出不完整",
  hybrid_contract_mismatch: "复合运行包契约需要补齐",
  budget_exceeded: "超过模型调用预算",
};

export const RUN_STATUS_COPY: Record<string, string> = {
  enqueueing: "排队中",
  queued: "排队中",
  running: "执行中",
  cancel_requested: "取消中",
  success: "已完成",
  completed: "已完成",
  partial_failed: "部分失败",
  failed: "失败",
  blocked: "已阻断",
  cancelled: "已取消",
};

export const RUN_PURPOSE_COPY: Record<string, string> = {
  authoring_dryrun: "创作试跑",
};

export const FINAL_OUTCOME_COPY: Record<string, string> = {
  normal: "正常完成",
  insufficient_info: "信息不足",
  blocked: "已阻断",
};

export type SkillNormalizerReadinessWarning = {
  code: "method_type_not_publishable"
    | "domain_variant_not_optimized"
    | "domain_variant_registry_pilot"
    | "facts_contract_missing"
    | "capability_catalog_mismatch"
    | "hybrid_contract_mismatch"
    | "weak_model_risk"
    | string;
  severity: "blocking" | "warning" | "info" | string;
  message: string;
};

export type SkillNormalizerCapabilityGroup = {
  group_id: string;
  group_label: string;
  capability_ids: string[];
  status: "ready" | "planned" | "missing" | string;
  reason?: string | null;
};

export type SkillNormalizerCapabilityCatalogEntry = {
  capability_id: string;
  display_name: string;
  runtime_step: string;
  inputs: string[];
  outputs: string[];
  uses_llm: boolean;
  evidence_behavior: string;
  applicable_method_types: string[];
  weak_model_notes: string;
  validation_issues?: string[];
  validation_status?: "ready" | "warning" | string;
};

export type SkillNormalizerHybridContract = {
  contract_id: string;
  method_type: string;
  label: string;
  status: "contract_defined" | string;
  scripts: Array<{
    label: string;
    purpose: string;
    compatibility_scan_required: boolean;
  }>;
  references: Array<{
    label: string;
    dependency_type: string;
    dependency_label: string;
    required: boolean;
  }>;
  artifact_schema: {
    label: string;
    outputs: Array<{
      kind: string;
      label: string;
    }>;
    required_sections: string[];
  };
  publish_gate_requirements: {
    script_compatibility_scan_required?: boolean;
    policy_kb_dependency_required?: boolean;
    method_run_assertion_required?: boolean;
    [key: string]: boolean | undefined;
  };
};

export type SkillNormalizerHybridGateReadiness = {
  status: string;
  status_label: string;
  summary: string;
  checks: Array<{
    kind: string;
    label: string;
    status: string;
    status_label: string;
    required: boolean;
    blocking_before_publish: boolean;
    summary: string;
  }>;
};

export type SkillNormalizerMethodReadiness = {
  method_type: NlMethodType | null;
  method_type_label: string;
  domain_variant: NlDomainVariant | null;
  domain_variant_label: string | null;
  legacy_review_type: NlAllowedReviewType | null;
  support_status: SkillNormalizerSupportStatus;
  publish_gate: SkillNormalizerPublishGate;
  publish_allowed_now: boolean;
  publish_blocked_reason: string | null;
  facts_contract_id: string | null;
  facts_contract_label: string | null;
  selected_catalog_summary?: Record<string, unknown> | null;
  selected_facts_contract_id?: string | null;
  selected_report_template_id?: string | null;
  catalog_hash_at_preview?: string | null;
  contract_version_compat?: {
    selected_contract: string | null;
    selected_report_template_id: string | null;
    alternatives: string[];
  } | null;
  hybrid_contract?: SkillNormalizerHybridContract | null;
  hybrid_gate_readiness?: SkillNormalizerHybridGateReadiness | null;
  capability_chain: SkillNormalizerCapabilityGroup[];
  evidence_policy_summary: string;
  weak_model: {
    status: "pass" | "warning" | "blocked" | string;
    reasons: string[];
    suggested_actions: string[];
  };
  llm_budget_estimate: {
    preprocessing_calls: number | null;
    reasoning_calls: number | null;
    reporting_calls: number | null;
  };
  next_action: {
    code: string;
    label: string;
  };
  warnings: SkillNormalizerReadinessWarning[];
};

export type SkillNormalizerMappingCoverage = {
  section_roles_mapped: string[];
  fact_paths_mapped: string[];
  section_roles_missing: string[];
  fact_paths_missing: string[];
};

export type SkillNormalizerDegradedMarker = {
  code: string;
  severity: "red" | "yellow" | "none";
  message: string;
  affected_line_name?: string | null;
};

export type SkillNormalizerPreview = {
  trigger_conditions: string[];
  judgment_points: string[];
  required_sections: string[];
  output_format: string;
  evidence_requirement: string;
  degraded_markers: SkillNormalizerDegradedMarker[];
};

export type SkillNormalizerPreviewResponse = {
  draft_id: string | null;
  skill_id: string | null;
  preview: SkillNormalizerPreview;
  warnings: SkillNormalizerWarning[];
  method_readiness: SkillNormalizerMethodReadiness;
  mapping_coverage: SkillNormalizerMappingCoverage;
  publishable: boolean;
  applicable_review_type: NlAllowedReviewType | null;
  review_type_source: SkillNormalizerReviewTypeSource;
  candidate_review_types: NlAllowedReviewType[];
  needs_review_type_confirmation: boolean;
  catalog_selection?: Record<string, unknown> | null;
  hash_echo?: {
    catalog_id?: string | null;
    catalog_version?: string | null;
    catalog_hash?: string | null;
    facts_contract_id?: string | null;
    report_template_id?: string | null;
    method_compile_hash?: string | null;
  } | null;
};

export type SkillNormalizerPreviewRequest = {
  nl_description: string;
  source: SkillNormalizerSourceSpec;
  skill_scope_hint?: "case";
  applicable_review_type_hint?: NlAllowedReviewType | null;
};

export type SkillNormalizerReviseRequest = {
  draft_id: string;
  revised_nl: string;
  keep_source?: boolean;
  applicable_review_type_hint?: NlAllowedReviewType | null;
};

export type SkillNormalizerFixtureMeta = {
  fixture_id: string;
  title: string;
  scenario_kind: "canonical_case" | "adversarial_case";
  category: string;
  status: "placeholder" | "ready";
  compliance_notice: string;
  tags: string[];
};

export type SkillNormalizerMethodTypeRegistryEntry = {
  review_type: NlAllowedReviewType | string;
  label: string;
  method_type: NlMethodType | string | null;
  method_type_label: string | null;
  domain_variant: NlDomainVariant | string | null;
  domain_variant_label: string | null;
  support_status: SkillNormalizerSupportStatus;
  publish_gate: SkillNormalizerPublishGate;
  publish_blocked_reason: string | null;
  next_action: {
    code: string;
    label: string;
  };
  capability_type: string;
  facts_contract_id: string | null;
  facts_contract_label: string | null;
  hybrid_contract?: SkillNormalizerHybridContract | null;
  hybrid_gate_readiness?: SkillNormalizerHybridGateReadiness | null;
  authoring_hint_allowed: boolean;
  nl_authoring_persist_supported: boolean;
  method_run_assertion_required?: boolean;
  knowledge_evidence_required?: boolean;
  phase: string;
};

export type SkillNormalizerHybridGateAssertion = {
  contract_id: string;
  status: "succeeded" | "failed" | string;
  checks: Array<{
    code: string;
    label: string;
    status: "succeeded" | "failed" | string;
    message: string;
  }>;
  present_artifact_kinds: string[];
  missing_artifact_kinds: string[];
  missing_artifact_labels: string[];
  issues: string[];
};

export type SkillNormalizerDryRunRequest = {
  draft_version_id: string;
  fixture_id: string;
  stream?: boolean;
  catalog_hash_at_preview?: string | null;
  facts_contract_id_at_preview?: string | null;
  report_template_id_at_preview?: string | null;
  method_compile_hash_at_preview?: string | null;
};

export type SkillNormalizerMethodRunAssertion = {
  assertion_version: 1 | number;
  run_id: string;
  skill_id: string | null;
  skill_version_id: string | null;
  task_archetype: NlMethodType | string | null;
  run_status: "queued" | "running" | "success" | "failed" | "blocked" | "partial_failed" | "cancelled" | string;
  status: "succeeded" | "failed";
  final_outcome: "normal" | "insufficient_info" | "blocked" | string;
  finding_count: number;
  non_insufficient_finding_count: number;
  evidence_link_count: number;
  findings_without_patient_evidence_count: number;
  findings_without_required_knowledge_evidence_count: number;
  findings_without_policy_evidence_count?: number;
  hybrid_gate_assertion?: SkillNormalizerHybridGateAssertion | null;
  fallback_only: boolean;
  llm_call_count_estimated: number | null;
  llm_call_count_actual: number | null;
  llm_attempt_count_actual: number | null;
  llm_budget_actual: SkillNormalizerLlmBudgetActual;
  budget_exceeded: boolean;
  derived_status_breakdown: {
    pass: number;
    warning: number;
    failed: number;
    insufficient_info: number;
    blocked: number;
  };
  blocking_reasons: string[];
  next_action: {
    code: "approve" | "revise" | "bind_evidence" | "reduce_complexity" | "rerun" | string;
    label: string;
  };
};

export type SkillNormalizerLlmBudgetCategory = {
  category: string;
  label: string;
  counted_tasks: string[];
  max_logical_calls: number | null;
  max_attempts: number | null;
  budget_exceeded: boolean;
  logical_call_count: number;
  attempt_count: number;
  retry_inflation: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  error_attempt_count: number;
  task_names: string[];
  exceeded_limits: SkillNormalizerLlmBudgetLimit[];
};

export type SkillNormalizerLlmBudgetTaskBreakdown = {
  task_name: string;
  category: string;
  category_label: string;
  logical_call_count: number;
  attempt_count: number;
  retry_inflation: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  error_attempt_count: number;
};

export type SkillNormalizerLlmBudgetLimit = {
  code: string;
  category: string;
  category_label: string;
  metric: string;
  actual: number;
  limit: number;
  message: string;
};

export type SkillNormalizerLlmBudgetActual = {
  budget_version: number;
  source: "llm_call_audit" | string;
  budget_exceeded: boolean;
  logical_call_count: number;
  attempt_count: number;
  retry_inflation: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  error_attempt_count: number;
  categories: SkillNormalizerLlmBudgetCategory[];
  task_breakdown: SkillNormalizerLlmBudgetTaskBreakdown[];
  exceeded_limits: SkillNormalizerLlmBudgetLimit[];
};

export type SkillNormalizerDryRunResponse = {
  run_id: string;
  run_purpose: "authoring_dryrun" | string;
  status: "queued" | "running" | "completed" | "failed" | string;
  findings_count: number;
  method_run_assertion: SkillNormalizerMethodRunAssertion;
};

export type SkillNormalizerDryRunAssertionRequest = {
  draft_version_id: string;
  run_id: string;
};

export type SkillNormalizerDryRunApproveRequest = {
  draft_version_id: string;
  run_id: string;
};

export type SkillNormalizerDryRunApproveResponse = {
  draft_id: string;
  run_id: string;
  approved_at: string;
};

export type SkillNormalizerPublishRequest = {
  draft_id: string;
  method_version: string;
  release_note?: string | null;
  approval_token_id?: string | null;
  catalog_hash_at_preview?: string | null;
  facts_contract_id_at_preview?: string | null;
  report_template_id_at_preview?: string | null;
  method_compile_hash_at_preview?: string | null;
};

export type SkillNormalizerPublishStatus = "published" | "draft_only";

export type SkillNormalizerPublishResponse = {
  skill_id: string;
  skill_version_id: string;
  status: SkillNormalizerPublishStatus;
  reason: "clinical_experience_draft_only" | null | string;
};
