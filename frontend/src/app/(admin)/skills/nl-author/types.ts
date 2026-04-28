export const NL_ALLOWED_REVIEW_TYPES = [
  "chart_qc_case_review",
  "medication_analysis_case_review",
  "stroke_medication_review",
  "pneumonia_medication_review",
  "ppi_medication_review",
  "antibiotic_medication_review",
] as const;

// NL authoring v1 only ships section_schema / facts_contract presets for
// chart_qc_case_review. Other review_types are visible in the dropdown so the
// UX shows what's coming, but selecting them produces a non-publishable
// preview (backend pipeline.NL_AUTHORING_SUPPORTED_REVIEW_TYPES enforces this
// — it skips persistence so dryrun isn't even available).
export const NL_AUTHORING_SUPPORTED_REVIEW_TYPES = [
  "chart_qc_case_review",
] as const;

export type NlAllowedReviewType = (typeof NL_ALLOWED_REVIEW_TYPES)[number];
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
