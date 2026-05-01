export const NL_ALLOWED_REVIEW_TYPES = [
  "chart_qc_case_review",
  "medication_analysis_case_review",
  "stroke_medication_review",
  "pneumonia_medication_review",
  "ppi_medication_review",
  "antibiotic_medication_review",
] as const;

export const NL_METHOD_TYPES = [
  "chart_qc_case_review",
  "medication_analysis_case_review",
] as const;

export const NL_DOMAIN_VARIANTS = [
  "stroke_medication_review",
  "pneumonia_medication_review",
  "ppi_medication_review",
  "antibiotic_medication_review",
] as const;

// NL authoring still sends the author's selection through the legacy
// applicable_review_type_hint request field. Phase 1 response rendering should
// use method_type + domain_variant from method_readiness as the primary state.
export const NL_AUTHORING_SUPPORTED_REVIEW_TYPES = [
  "chart_qc_case_review",
] as const;

export type NlAllowedReviewType = (typeof NL_ALLOWED_REVIEW_TYPES)[number];
export type NlMethodType = (typeof NL_METHOD_TYPES)[number];
export type NlDomainVariant = (typeof NL_DOMAIN_VARIANTS)[number];
export type NlAuthoringSupportedReviewType =
  (typeof NL_AUTHORING_SUPPORTED_REVIEW_TYPES)[number];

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

export type SkillNormalizerReadinessWarning = {
  code: "method_type_not_publishable"
    | "domain_variant_not_optimized"
    | "facts_contract_missing"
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

export type SkillNormalizerDryRunRequest = {
  draft_version_id: string;
  fixture_id: string;
  stream?: boolean;
};

export type SkillNormalizerDryRunResponse = {
  run_id: string;
  run_purpose: "authoring_dryrun" | string;
  status: "queued" | "running" | "completed" | "failed" | string;
  findings_count: number;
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
};

export type SkillNormalizerPublishStatus = "published" | "draft_only";

export type SkillNormalizerPublishResponse = {
  skill_id: string;
  skill_version_id: string;
  status: SkillNormalizerPublishStatus;
  reason: "clinical_experience_draft_only" | null | string;
};
