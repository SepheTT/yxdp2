import { DEFAULT_PLATFORM_APP_NAME } from "@/lib/branding-defaults";
import type { DocumentParseProgress } from "@/lib/document-availability";
import type { WorkflowCardsDisplaySnapshot } from '@/components/skill-studio/authoring/workflow-cards/workflow-card-run-projection';
import type { RunProgressState } from "@/lib/run-progress";
import type { IdentityCandidate, IdentityValue, RecordStatus } from "@/lib/patient-records";
import { chatReviewFailureMessage } from "./chat-review-failure";
import {
  resolveFeatureFlagFetchFailure,
  safeFeatureFlagDefaults,
} from "@/lib/feature-flag-policies";

/** @deprecated Use skill_ids instead of review_types for new code. */
export type ReviewType =
  | "stroke_medication_review"
  | "pneumonia_medication_review"
  | "ppi_medication_review"
  | "antibiotic_medication_review"
  | "medication_analysis_case_review"
  | "chart_qc_case_review"
  | "followup_plan"
  | "personalized_medication_plan"
  | "insurance_audit"
  | "insurance_appeal"
  | "clinical_pathway_review"
  | "custom_clinical_method"
  | "clinical_event_review"
  | "general_task";

export type RunStatus =
  | "enqueueing"
  | "queued"
  | "running"
  | "cancel_requested"
  | "success"
  | "partial_failed"
  | "failed"
  | "blocked"
  | "cancelled";
export type FinalOutcome = "normal" | "insufficient_info" | "blocked" | "issue" | "review_needed" | "ok";

export type ApiError = {
  code?: string;
  message?: string;
};

// Structured error for API responses — preserves status, error_code, and detail
// so callers can branch on error_code (e.g. "runtime_upgrade_required")
export function userFacingApiMessage(message: string, status: number): string {
  if (/[\u3400-\u9fff]/.test(message)) return message;
  const known: Record<string,string> = { 'entry_shell_required': '请先补全能力入口，再发布版本。', 'Failed to clear messages': '清空对话消息失败，请重试。', 'Failed to update session': '更新对话失败，请重试。', 'Failed to delete session': '删除对话失败，请重试。', 'Failed to clear sessions': '清空全部对话记录失败，请重试。' };
  if (known[message]) return known[message];
  return status === 403 ? '你没有权限执行此操作。' : status === 404 ? '内容不存在、已删除或当前账号无权查看。' : status === 401 ? '登录已失效，请重新登录。' : status === 409 ? '当前状态不允许此操作，请刷新后重试。' : status === 422 ? '填写的信息不符合要求，请核对后重试。' : '操作未完成，请稍后重试。';
}

export class ApiRequestError extends Error {
  status: number;
  error_code?: string;
  detail?: string;
  raw_detail?: unknown;

  constructor(status: number, message: string, error_code?: string, detail?: string, raw_detail?: unknown) {
    super(userFacingApiMessage(message, status));
    this.name = "ApiRequestError";
    this.status = status;
    this.error_code = error_code || (/^[a-zA-Z][a-zA-Z0-9_]*$/.test(message) ? message : undefined);
    this.detail = detail ?? message;
    this.raw_detail = raw_detail;
  }
}

type ApiEnvelope<T> = {
  success: boolean;
  data: T;
  error: ApiError | null;
};

export type LabelLibraryPackage = {
  available: boolean;
  package_version: string | null;
  data_license: string | null;
  source_label: string | null;
  label_count: number;
  reason?: string;
  reason_code?: string;
};

export type LabelLibraryEntry = {
  label_id: string;
  generic_name: string | null;
  trade_name: string | null;
  manufacturer: string | null;
  specs: (string | null)[];
  approvals: (string | null)[];
};

export type LabelLibrarySection = {
  section: string;
  text: string | null;
  items: { item_no: number; content: string | null; table_rows: string[][] }[];
};

export type LabelLibraryDetail = LabelLibraryEntry & {
  english_name: string | null;
  holder: string | null;
  dosage_form: string | null;
  approved_at: string | null;
  revised_at: string | null;
  ingredients: { name: string | null; english_name: string | null }[];
  source_metadata?: {
    source_category: string | null;
    classification_tree_reference: string | null;
    specification_variants: string[];
  };
  sections: LabelLibrarySection[];
  package_version: string;
};

export function getLabelLibraryPackage(): Promise<LabelLibraryPackage> {
  return requestJson('/label-library/package');
}

export function listLabelLibraryLabels(q: string, limit: number, offset: number): Promise<{
  items: LabelLibraryEntry[]; total: number; limit: number; offset: number; package_version: string;
}> {
  const params = new URLSearchParams({ q, limit: String(limit), offset: String(offset) });
  return requestJson(`/label-library/labels?${params}`);
}

export function getLabelLibraryLabel(labelId: string): Promise<LabelLibraryDetail> {
  return requestJson(`/label-library/labels/${encodeURIComponent(labelId)}`);
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isApiEnvelope<T>(value: unknown): value is ApiEnvelope<T> {
  return (
    isObjectRecord(value) &&
    typeof value.success === "boolean" &&
    ("data" in value || "error" in value)
  );
}

function formatApiDetail(detail: Record<string, unknown>): string | undefined {
  if (typeof detail.message === "string" && detail.message.trim()) {
    return detail.message;
  }
  const code = typeof detail.code === "string" ? detail.code : undefined;
  const fields = Array.isArray(detail.fields)
    ? detail.fields.map((item) => String(item ?? "").trim()).filter(Boolean)
    : [];
  if (code && fields.length > 0) {
    return `${code}: ${fields.join(", ")}`;
  }
  const errors = Array.isArray(detail.errors) ? detail.errors : [];
  if (code && errors.length > 0) {
    return `${code}: ${errors.length} validation error(s)`;
  }
  return code;
}

function getApiErrorInfo(value: unknown): { detail?: string; error_code?: string; raw_detail?: unknown } {
  if (!isObjectRecord(value)) {
    return {};
  }
  if (isObjectRecord(value.detail)) {
    return {
      detail: formatApiDetail(value.detail),
      error_code: typeof value.detail.code === "string" ? value.detail.code : undefined,
      raw_detail: value.detail,
    };
  }

  return {
    detail: typeof value.detail === "string" ? value.detail : undefined,
    error_code: typeof value.error_code === "string" ? value.error_code : undefined,
    raw_detail: value.detail,
  };
}

export type PublishGateReadiness = {
  code: string;
  params: Record<string, unknown>;
  legacy_message: string;
  severity: "info" | "warning" | "error" | string;
  message_zh: string;
  fix_hint_zh: string;
};

export function getPublishGateReadinessFromError(error: unknown): PublishGateReadiness | null {
  if (!(error instanceof ApiRequestError) || !isObjectRecord(error.raw_detail)) {
    return null;
  }
  const readiness = error.raw_detail.publish_gate_readiness;
  if (!isObjectRecord(readiness)) {
    return null;
  }
  const code = typeof readiness.code === "string" ? readiness.code : "";
  const message = typeof readiness.message_zh === "string" ? readiness.message_zh : "";
  const fixHint = typeof readiness.fix_hint_zh === "string" ? readiness.fix_hint_zh : "";
  if (!code || !message) {
    return null;
  }
  return {
    code,
    params: isObjectRecord(readiness.params) ? readiness.params : {},
    legacy_message: typeof readiness.legacy_message === "string" ? readiness.legacy_message : code,
    severity: typeof readiness.severity === "string" ? readiness.severity : "error",
    message_zh: message,
    fix_hint_zh: fixHint,
  };
}

export type ReviewListItem = {
  capability_version_id?: string | null;
  capability_version_number?: number | null;
  capability_version_created_at?: string | null;
  capability_version_published_at?: string | null;
  result_status_facts?: import("./run-result-status").RunResultFacts | null;
  result_completion?: import("./check-result-completion").CheckCompletionValue;
  run_id: string;
  runner_scope?: SkillScope | null;
  primary_skill_id?: string | null;
  skill_name?: string | null;
  skill_code?: string | null;
  case_id?: string | null;
  case_name: string;
  display_title?: string | null;
  display_subtitle?: string | null;
  patient_id_masked: string;
  review_types: ReviewType[];
  status: RunStatus;
  result_schema_version?: string | null;
  /** Conclusion text: the author's conclusion, 待人工判断 / 没查成, an older result's verdict, 批量结果, or empty. */
  final_outcome: string;
  /** Someone edited this run's result or one of its batch objects. */
  edited?: boolean;
  archived_at?: string | null;
  can_archive?: boolean;
  created_at: string;
  duration_ms?: number | null;
  operator: string;
};

export type SkillRunsMaintenanceStatus = {
  create_accept: boolean;
  retry_after_seconds: number;
  status_page_path: string;
  message: string;
};

export type ReviewListResponse = {
  items: ReviewListItem[];
  total: number;
  page: number;
  page_size: number;
  /** Skills over all runs the reader can see. */
  skills?: { skill_id: string; skill_name: string }[];
  /** Distinct conclusions among runs matching the current filters except the conclusion filter. */
  conclusions?: string[];
};

export type ReviewQuery = {
  only_mine?: boolean;
  result_status?: import("./run-result-status").RunResultStatusFilter;
  include_filter_choices?: boolean;
  archived?: boolean;
  completion?: string;
  limit_code?: string;
  status?: RunStatus | "";
  skill_id?: string;
  conclusion?: string;
  edited?: boolean;
  date_from?: string;
  date_to?: string;
  keyword?: string;
  page?: number;
  page_size?: number;
};

export type EvidenceItem = {
  evidence_id: string;
  doc_title: string;
  doc_version?: string | null;
  page_no?: number | null;
  paragraph_id?: string | null;
  section?: string | null;
  quote_text: string;
  quote_hash?: string | null;
  source_type?: ReviewDocumentSourceKind | string | null;
  source_label?: string | null;
  citation_label?: string | null;
  location_text?: string | null;
  source_scope?: "kb" | "case" | string | null;
  source_kind?: ReviewDocumentSourceKind | string | null;
  source_id?: string | null;
  source_chunk_id?: string | null;
  retrieval_score?: number | null;
  provenance?: Record<string, unknown> | null;
  structured_asset_ref?: Record<string, unknown> | null;
};

export type ReviewDocumentSourceKind = "kb" | "case" | "table_cell";

export type DecisionTreeCriterionEditPayload = {
  id: string;
  label?: string;
  keywords?: string[];
};

export type DecisionTreeActionEditPayload = {
  id: string;
  label?: string;
  text?: string;
};

export type SaveDecisionTreeVersionPayload = {
  base_version_id: string;
  criteria?: DecisionTreeCriterionEditPayload[];
  actions?: DecisionTreeActionEditPayload[];
  reassessment?: {
    instruction?: string;
  };
  release_note?: string;
  publish?: boolean;
  regression_suite_id?: string;
};

export type SaveDecisionTreeVersionResult = {
  skill_id: string;
  skill_version_id: string;
  version_id: string;
  status: string;
  archetype: "decision_tree" | string;
  edited?: {
    criteria?: number;
    actions?: number;
    reassessment?: number;
  };
};

export type DecisionTreePreviewPayload = {
  base_version_id: string;
  parsed_text: string;
  patient_facts?: Record<string, unknown>;
  criteria?: DecisionTreeCriterionEditPayload[];
  actions?: DecisionTreeActionEditPayload[];
  reassessment?: {
    instruction?: string;
  };
};

export type DecisionTreePreviewExpected = {
  matched_branch?: string;
  outcome?: string;
  risk_level?: string;
  degraded_reason?: string;
  matched_groups_contains?: string;
  criteria?: Record<string, string | boolean>;
};

export type DecisionTreePreviewBatchCase = {
  name: string;
  parsed_text: string;
  patient_facts?: Record<string, unknown>;
  expected?: DecisionTreePreviewExpected;
};

export type DecisionTreePreviewBatchPayload = {
  base_version_id: string;
  cases: DecisionTreePreviewBatchCase[];
  criteria?: DecisionTreeCriterionEditPayload[];
  actions?: DecisionTreeActionEditPayload[];
  reassessment?: {
    instruction?: string;
  };
};

export type DecisionTreePreviewResult = {
  skill_id: string;
  base_version_id: string;
  artifact_kind?: string;
  title?: string;
  content?: Record<string, unknown>;
  report?: Record<string, unknown>;
  degraded?: boolean;
  degraded_reason?: string;
  warnings?: Array<Record<string, unknown>>;
  summary?: Record<string, unknown>;
  criteria_results?: Array<Record<string, unknown>>;
  risk_groups?: Array<Record<string, unknown>>;
  recommended_actions?: string[];
  edited?: {
    criteria?: number;
    actions?: number;
    reassessment?: number;
  };
};

export type DecisionTreePreviewBatchResult = {
  skill_id: string;
  base_version_id: string;
  artifact_kind?: string;
  title?: string;
  total: number;
  passed: number;
  failed: number;
  skipped?: number;
  results: Array<{
    index: number;
    name: string;
    status?: "passed" | "failed" | "skipped" | string;
    passed: boolean;
    failures?: Array<Record<string, unknown>>;
    expected?: DecisionTreePreviewExpected;
    summary?: Record<string, unknown>;
    criteria_results?: Array<Record<string, unknown>>;
    risk_groups?: Array<Record<string, unknown>>;
    recommended_actions?: string[];
    degraded?: boolean;
    degraded_reason?: string;
    warnings?: Array<Record<string, unknown>>;
  }>;
  edited?: {
    criteria?: number;
    actions?: number;
    reassessment?: number;
  };
};

export type DecisionTreeDraftFromTextPayload = {
  base_version_id: string;
  draft_text: string;
};

export type DecisionTreeDraftFromTextResult = {
  skill_id: string;
  base_version_id: string;
  requires_doctor_confirmation?: boolean;
  draft: {
    criteria?: DecisionTreeCriterionEditPayload[];
    actions?: DecisionTreeActionEditPayload[];
    reassessment?: {
      instruction?: string;
    } | null;
    draft_meta?: Record<string, unknown>;
  };
  edited?: {
    criteria?: number;
    actions?: number;
    reassessment?: number;
  };
};

export type WeightedScoringPreviewPayload = {
  base_version_id: string;
  values?: Record<string, unknown>;
  patient_facts?: Record<string, unknown>;
  parsed_text?: string;
  value_sources?: Array<{ source_id: string; label?: string }>;
  indicators?: Array<{ id: string; label?: string; weight?: number }>;
  rules?: Array<{
    indicator_id: string;
    levels?: Array<{ label: string; new_label?: string; points?: number }>;
    rules?: Array<{ index: number; points?: number }>;
    default_points?: number;
  }>;
  normalization?: {
    grade_rules?: Array<{ index: number; gte?: number; lt?: number; grade?: string }>;
  } | null;
};

export type WeightedScoringPreviewResult = {
  skill_id: string;
  base_version_id: string;
  artifact_kind?: string;
  title?: string;
  content?: Record<string, unknown>;
  degraded?: boolean;
  degraded_reason?: string;
  warnings?: Array<Record<string, unknown>>;
  summary?: Record<string, unknown>;
  indicator_scores?: Array<Record<string, unknown>>;
  value_sources?: Array<Record<string, unknown>>;
  recommended_actions?: string[];
  edited?: Record<string, number>;
};

export type SaveWeightedScoringVersionPayload = Omit<
  WeightedScoringPreviewPayload,
  "values" | "patient_facts" | "parsed_text"
> & {
  release_note?: string;
  publish?: boolean;
  regression_suite_id?: string;
};

export type SkillRegressionArchetype = "decision_tree" | "weighted_scoring";

export type SkillRegressionSuite = {
  suite_id: string;
  skill_id: string;
  archetype: SkillRegressionArchetype;
  suite_name: string;
  cases: Array<Record<string, unknown>>;
  is_default: boolean;
  created_by?: string;
  updated_by?: string;
  created_at?: string;
  updated_at?: string;
};

export type CreateSkillRegressionSuitePayload = {
  suite_name: string;
  archetype: SkillRegressionArchetype;
  cases: Array<Record<string, unknown>>;
  is_default?: boolean;
};

export type UpdateSkillRegressionSuitePayload = {
  suite_name?: string;
  cases?: Array<Record<string, unknown>>;
  is_default?: boolean;
};

export type ArchetypeVersionDiff = {
  skill_id: string;
  base_version_id: string;
  target_version_id: string;
  archetype: SkillRegressionArchetype;
  total_changes: number;
  summary: Record<string, number>;
  changes: Array<{
    path: string;
    label: string;
    before?: unknown;
    after?: unknown;
    kind: "added" | "removed" | "changed";
  }>;
};

export type SaveWeightedScoringVersionResult = {
  skill_id: string;
  skill_version_id: string;
  version_id: string;
  status: string;
  archetype: "weighted_scoring";
  edited?: Record<string, number>;
};

export type WeightedScoringPreviewBatchCase = {
  name: string;
  values?: Record<string, unknown>;
  patient_facts?: Record<string, unknown>;
  parsed_text?: string;
  expected?: Record<string, unknown>;
};

export type WeightedScoringPreviewBatchPayload = Omit<
  SaveWeightedScoringVersionPayload,
  "release_note" | "publish"
> & {
  cases: WeightedScoringPreviewBatchCase[];
};

export type WeightedScoringPreviewBatchResult = {
  skill_id: string;
  base_version_id: string;
  artifact_kind?: string;
  title?: string;
  total: number;
  passed: number;
  failed: number;
  skipped?: number;
  results: Array<{
    index: number;
    name: string;
    status: "passed" | "failed" | "skipped";
    passed: boolean;
    failures?: Array<Record<string, unknown>>;
    expected?: Record<string, unknown>;
    summary?: Record<string, unknown>;
    indicator_scores?: Array<Record<string, unknown>>;
    value_sources?: Array<Record<string, unknown>>;
    recommended_actions?: string[];
    degraded?: boolean;
    degraded_reason?: string;
    warnings?: Array<Record<string, unknown>>;
  }>;
  edited?: Record<string, number>;
};

export type ReviewDocumentSourceMeta = {
  source_kind: string;
  source_id: string;
  file_id?: string | null;
  evidence_id?: string | null;
  original_name: string;
  content_type: string;
  preview_supported: "pdf" | "download" | "table_cell";
  etag: string;
  content_length?: number | null;
  cell?: {
    sheet_name?: string | null;
    cell_coord?: string | null;
    row_idx?: number | null;
    col_letter?: string | null;
    col_name?: string | null;
    raw_value?: string | null;
    evidence_subtype?: string | null;
  } | null;
  provenance?: Record<string, unknown> | null;
  preview_window?: {
    sheet_name?: string | null;
    target_cell?: string | null;
    rows?: Array<{
      row_idx?: number | null;
      cells?: Array<{
        coord?: string | null;
        row_idx?: number | null;
        col_letter?: string | null;
        value?: string | null;
        is_target?: boolean | null;
      }>;
    }>;
  } | null;
};

export type LaunchContractV2Fields = {
  contract_schema_version?: "v2" | string;
  runner_scope?: "case" | "general" | string;
  accepts_file_types?: string[];
  requires_upload?: boolean;
  max_files_per_run?: number;
  max_file_size_mb?: number;
  needs_kb_docs?: boolean;
  needs_rule_assets?: boolean;
  generates_rule_assets?: boolean;
  uses_legacy_rule_reasoner?: boolean;
  needs_case_pdf?: boolean;
  input_mode?: string;
  inline_input_key?: string;
};

export type LaunchContract = LaunchContractV2Fields & (
  | {
      mode: "job";
      entry_label: string;
      result_surface: "review_detail" | "artifact_preview";
      supports_inline_edit: boolean;
      export_formats: string[];
      history_mode: "runs";
    }
  | {
      mode: "chat";
      entry_label: string;
      result_surface: "chat_session";
      supports_inline_edit: false;
      export_formats: [];
      history_mode: "session";
    }
  | {
      mode: "workspace";
      entry_label: string;
      result_surface: "workspace_editor";
      supports_inline_edit: true;
      export_formats: string[];
      history_mode: "session";
    }
);

export type PlatformContext = {
  section_schemas?: Record<string, {
    schema_id?: string;
    schema_name?: string;
    section_count?: number;
  }>;
  document_sections?: Record<string, {
    sections_found?: number;
    total_chars?: number;
    total_pages?: number;
    not_identified_count?: number;
    section_names?: Array<{ section_type?: string; instance_name?: string }>;
    not_identified?: string[];
  }>;
  patient_facts_summary?: {
    medication_count?: number;
    diagnosis_count?: number;
    has_allergies?: boolean;
    medications?: string[];
    diagnoses?: string[];
    allergies?: string[];
  };
  clinical_facts_summary?: {
    has_clinical_typing?: boolean;
    has_missing_info?: boolean;
  };
  extension_facts?: Record<string, Record<string, { field_count?: number; fields?: Record<string, string> }>>;
  extension_facts_status?: string;
};

export type SkillMaterialRequirements = {
  description: string; category: string;
  fields: { label: string; type: string; required: boolean; multiple: boolean }[];
  file_constraints: { accepts_file_types?: string[]; requires_upload?: boolean; max_files_per_run?: number; max_file_size_mb?: number };
  chat_prepare_supported: boolean;
};

export type SkillItem = {
  description?: string | null;
  material_requirements?: SkillMaterialRequirements;
  run_available?: boolean;
  run_block_message?: string | null;
  runnable_version_id?: string;
  runnable_version_label?: string;
  runnable_version_number?: number | null;
  skill_id: string;
  skill_name: string;
  skill_code: string;
  skill_category: string;
  applicable_review_type: ReviewType;
  status: "draft" | "published" | "archived" | string;
  execution_profile?: string;
  skill_kind?: "prompt" | "package" | "workflow" | string | null;
  domain_engine?: "general" | "clinical" | string | null;
  capability_family?: string | null;
  domain_profile?: Record<string, unknown> | null;
  default_launch_contract?: LaunchContract | null;
  runtime_adapter?: string | null;
  output_object_types?: string[] | null;
  owner_user_id?: string | null;
  visibility_scope?: string | null;
  updated_by?: string | null;
  archived_at?: string | null;
  archived_by?: string | null;
  archived_reason?: string | null;
  replaced_by_skill_id?: string | null;
  replaced_at?: string | null;
  replacement_reason?: string | null;
  created_at: string;
  updated_at: string;
  current_version?: string | null;
  published_version?: string | null;
  clinical_intent?: string | null;
  tags?: string[];
  package_id?: string | null;
  package_source_type?: string | null;
  package_source_ref?: string | null;
  package_source_repo?: string | null;
  package_source_path?: string | null;
  package_source_branch?: string | null;
  package_import_status?: string | null;
  package_pack_format?: string | null;
  // Run summary fields (only present when include_run_summary=true)
  can_run?: boolean;
  run_block_reason?: string | null;
  effective_install_source?: "owner" | "user" | "system" | "default" | null;
  skill_scope?: SkillScope | null;
  capability_type?: string | null;
  entry_shell_policy?: EntryShellPolicy | null;
  preferred_entry_shell?: PreferredEntryShell | null;
  launch_contract?: LaunchContract | null;
  agent_product_profile_json?: AgentProductProfile | null;
  agent_product_profile?: AgentProductProfile | null;
};

export type AgentProductCategory =
  | "medication_review"
  | "clinical_quality"
  | "knowledge_assistance"
  | "content_creation"
  | "data_analysis"
  | "workflow_automation"
  | "general_productivity"
  | "other";

export type AgentProductProfile = {
  schema_version: "agent_product_profile_v1";
  agent_enabled: boolean;
  display_name?: string;
  short_description?: string;
  use_cases?: string[];
  product_category?: AgentProductCategory;
  tags?: string[];
};

export type AgentProfileValidationError = { code: string; path: string };
export type AgentProfileValidation = {
  valid: boolean;
  profile: AgentProductProfile | null;
  errors: AgentProfileValidationError[];
};

export type AgentExposureSubject = {
  user_id: string;
  role: string;
  department?: string | null;
  is_department_head?: boolean;
  is_clinical_reviewer?: boolean;
  simulated: boolean;
  simulation_authorizes_launch: boolean;
};

export type AgentExposureDiagnostic = {
  skill_id: string;
  skill_name?: string | null;
  skill_code?: string | null;
  status?: string | null;
  visibility_scope?: string | null;
  eligible: boolean;
  can_browse?: boolean;
  can_launch?: boolean;
  reason_codes: string[];
  primary_reason: string | null;
  remediation: string[];
  profile?: { value: AgentProductProfile | null; validation: AgentProfileValidation };
  published_version_count?: number;
  diagnostic_version_id?: string | null;
  resolved_version_id?: string | null;
  relationship?: string | null;
  runtime_can_run?: boolean;
  raw_resolver_reason?: string | null;
  launch_contract?: LaunchContract | null;
  entry_shell_policy?: string | null;
  output_object_types?: string[];
  subject: AgentExposureSubject;
};

export type AgentExposureDiagnosticList = {
  items: AgentExposureDiagnostic[];
  page: number;
  page_size: number;
  total: number;
  subject: AgentExposureSubject;
};

export type AgentCatalogItem = {
  agent_key: string;
  profile: AgentProductProfile;
  distribution_scope: "system" | "shared" | "user" | string;
  relations: {
    created_by_me: boolean;
    installed: boolean;
    system: boolean;
    shared: boolean;
  };
  availability: {
    can_browse: boolean;
    can_launch: boolean;
    mode: "launch" | "browse_only";
  };
  launch_contract: LaunchContract;
  entry_shell_policy?: EntryShellPolicy | string | null;
  output_object_types: string[];
  updated_at?: string | null;
  operations?: {
    resolved_version_id?: string | null;
    relationship?: string | null;
  };
};

export type CapabilityPresentation = "all" | "agent" | "skill";
export type CapabilityRelation = "all" | "created" | "installed" | "system" | "shared";
export type CapabilityKind = "all" | "skill" | "workflow";
export type CapabilityLifecycleFilter = "active" | "draft" | "published" | "archived";

export type CapabilityLibraryItem = {
  skill_id: string;
  ability_kind: "skill" | "workflow";
  processing_targets?: string[];
  presentation: "agent" | "skill";
  updated_at?: string | null;
  display: {
    name: string;
    description?: string | null;
    category?: string | null;
    tags: string[];
  };
  relations: {
    created_by_me: boolean;
    installed: boolean;
    system: boolean;
    shared: boolean;
  };
  install: {
    install_id?: string | null;
    installed_at?: string | null;
  };
  availability: {
    can_browse: boolean;
    can_launch: boolean;
    reason?: string | null;
    can_auto_select: boolean;
    auto_select_reason?: string | null;
  };
  lifecycle: {
    status: string;
    has_published_version: boolean;
    has_unpublished_changes: boolean;
    editable_version_id?: string | null;
    runnable_version_id?: string | null;
    runnable_version_label?: string | null;
    runnable_version_number?: number | null;
    can_edit: boolean;
    can_share: boolean;
    can_archive: boolean;
    can_delete: boolean;
    can_uninstall: boolean;
  };
  authoring: {
    editor_kind: "form" | "workflow_v2" | "package_report" | "none";
    recovery_action?: "published" | "new" | null;
    editor_url?: string | null;
    view_url?: string | null;
    blocked_reason?: string | null;
  };
  launch_contract: LaunchContract | Record<string, unknown>;
  resolved_version_id?: string | null;
  execution_route: "child_run" | "entry_shell";
  entry_shell_policy?: EntryShellPolicy | string | null;
  preferred_entry_shell?: PreferredEntryShell | string | null;
  output_object_types: string[];
  agent_detail_available: boolean;
};

export type CapabilityLibraryResult = {
  items: CapabilityLibraryItem[];
  facets: {
    all: number;
    agent: number;
    skill: number;
    created: number;
    installed: number;
    system: number;
    shared: number;
  };
  kind_facets: {
    all: number;
    skill: number;
    workflow: number;
  };
  lifecycle_facets: {
    active: number;
    draft: number;
    published: number;
    archived: number;
  };
  page: number;
  page_size: number;
  total: number;
};

export async function listCapabilityLibrary(query?: {
  presentation?: CapabilityPresentation;
  kind?: CapabilityKind;
  relation?: CapabilityRelation;
  lifecycle?: CapabilityLifecycleFilter;
  sort?: "updated_at";
  q?: string;
  category?: string;
  processing_target?: string;
  page?: number;
  page_size?: number;
}): Promise<CapabilityLibraryResult> {
  return requestJson<CapabilityLibraryResult>(withQuery("/capability-library", {
    presentation: query?.presentation,
    kind: query?.kind,
    relation: query?.relation,
    lifecycle: query?.lifecycle,
    sort: query?.sort,
    q: query?.q,
    category: query?.category,
    processing_target: query?.processing_target,
    page: query?.page,
    page_size: query?.page_size,
  }));
}

export type SkillScope = "case" | "general";
export type EntryShellPolicy = "auto" | "chat" | "case_workspace";
export type PreferredEntryShell = "chat" | "case_workspace";

export function preferredEntryShellFromLaunchContract(
  launchContract?: LaunchContract | null,
): PreferredEntryShell | null {
  if (!launchContract) {
    return null;
  }
  if (launchContract.mode === "chat") {
    return "chat";
  }
  if (launchContract.mode === "workspace") {
    return "case_workspace";
  }
  return null;
}

export type SkillTableColumn = { key?: string; label: string; required: boolean };
export type SkillRunConfigV2 = {
  material_policy?: {source: "library"; required: boolean; available: boolean; field?: string | null; extensions: string[]};
  table_columns?: SkillTableColumn[];
  batch_grouping?: "row" | "group" | null;
  table_input_policy?: import("@/components/skill-run/table-review-types").TableInputPolicy;
  description?: string | null;
  selected_version_published?: boolean;
  table_batch_entry?: { skill_id: string; skill_version_id: string } | null;
  skill_id: string;
  skill_name: string;
  skill_code: string;
  skill_category: string;
  execution_profile?: string | null;
  skill_scope: SkillScope;
  capability_type?: string | null;
  skill_kind?: "prompt" | "package" | "workflow" | string | null;
  domain_engine?: "general" | "clinical" | string | null;
  capability_family?: string | null;
  domain_profile?: Record<string, unknown> | null;
  selected_version_id?: string | null;
  selected_version_label?: string | null;
  selected_version_number?: number | null;
  /** The exact published version this request pinned, echoed by the host. */
  requested_version_id?: string | null;
  /** True when the host really resolved the pinned version, not a fallback. */
  version_pinned?: boolean;
  clinical_intent?: string | null;
  runtime_mode?: string | null;
  runtime_adapter?: string | null;
  runtime_status?: string | null;
  output_object_types?: string[] | null;
  /**
   * Which workflow runner this version is, projected by the host from the
   * compiled definition it stored. Null for anything that is not a workflow.
   */
  workflow_format?: string | null;
  table_review_profile?: string | null;
  /** Authored to review one table object; this page and its table batch are its entries, not chat. */
  table_object_skill?: boolean;
  input_schema?: { source?: string; fields?: Array<Record<string, unknown>> } | null;
  skill_config_json: Record<string, unknown>;
  output_schema_json: Record<string, unknown>;
  preferred_entry_shell?: PreferredEntryShell | null;
  launch_contract?: LaunchContract | null;
  package_id?: string | null;
  package_source_type?: string | null;
  package_source_ref?: string | null;
  package_source_repo?: string | null;
  package_source_path?: string | null;
  package_source_branch?: string | null;
  package_import_status?: string | null;
  package_pack_format?: string | null;
  can_run?: boolean;
  block_reason?: string | null;
  block_message?: string | null;
  alternative_versions?: { version_id: string; label: string }[];
  is_owner?: boolean;
  is_installed?: boolean;
  effective_install_source?: "owner" | "user" | "system" | "default" | null;
};

export type SupplementaryFileInput = {
  file_id: string;
  role: "patient_data" | "reference";
  association_confirmed?: true;
};

export async function uploadSupplementaryFiles(files: File[]): Promise<Array<{file_id: string; original_name: string}>> {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  form.append("upload_origin", "library");
  form.append("visibility_scope", "user");
  const result = await requestFormData<LibraryUploadResponse>("/library/files/upload", form, userHeaders());
  if (result.failed.length) throw new Error("有资料上传失败，请重试");
  return result.files;
}

export type SupplementSource = {
  source_ref: string; general_run_id: string; file_id: string; document_name: string; excerpt: string;
  start: number; end: number;
  channel: "supplemental_patient_data" | "supplement_reference";
  location: {page_no?: number; sheet?: string; row?: number; cell?: string};
};

export async function getSupplementSource(runId: string, sourceRef: string): Promise<SupplementSource> {
  return requestJson<SupplementSource>(`/skill-runs/${encodeURIComponent(runId)}/supplement-sources/${encodeURIComponent(sourceRef)}`, {headers: userHeaders(), cache: "no-store"});
}

export async function downloadSupplementSource(runId: string, sourceRef: string): Promise<void> {
  return downloadKnowledgeSourceFile(`${API_BASE}/skill-runs/${encodeURIComponent(runId)}/supplement-sources/${encodeURIComponent(sourceRef)}/download`);
}

export type CheckRunnerTrialOptions = {
  stage: "list" | "fill"; limit?: number; mapping: import('@/components/skill-run/table-review-types').TableMapping;
  file_id: string; list_run_id?: string | null;
};
export type CheckRunnerTrialReport = {
  schema_version: "check_runner/v1"; kind: "trial"; stage: "list" | "fill";
  coverage: {total: number; included: number; by_scope: Record<string, number>; reference: number;
    unassigned: string[]; scope_pending: string[]; reason_groups: Record<string, string[]>};
  groups: {group_id: string; label: string; unit_ids: string[]}[];
  units: {unit_id: string; group_id: string | null; text: string; fields: Record<string, unknown>; source: Record<string, unknown>;
    scope_ids: string[]; reason_label: string; reason: string; status: "decided" | "pending"; origin: "model" | "retry" | "host"}[];
  objects: import('@/components/skill-run/CheckRunnerReport').CheckRunnerReportValue[];
  material: {file_id: string; file_hash: string; mapping_hash: string; scope_decl_hash: string}; list_run_id: string;
};
export type CheckRunnerTrialInspection = import('@/components/skill-run/table-review-types').TableInspection & {
  scopes: {scope_id: string; text: string; mode: "each" | "group"; requires?: string | null}[];
  tool_inputs: import('@/components/skill-run/table-review-types').TableToolInput[];
};
export type CheckRunnerTrialPreview = import('@/components/skill-run/table-review-types').TablePreview & {mapping_hash: string; file_hash: string};
export type CheckRunnerTrialStatus = {
  skill_id: string; skill_version_id: string; status: "list" | "fill" | null; label: string | null;
  list_run: {run_id: string; stage: "list"; created_at: string; output_object: CheckRunnerTrialReport; mapping?: CheckRunnerTrialOptions["mapping"] | null} | null;
  fill_run: {run_id: string; stage: "fill"; created_at: string; output_object: CheckRunnerTrialReport; mapping?: CheckRunnerTrialOptions["mapping"] | null} | null;
};
export function getCheckRunnerTrialStatus(skillId: string, versionId: string) {
  return requestJson<CheckRunnerTrialStatus>(`/skill-editor/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/trial-status`);
}
export function inspectCheckRunnerTrial(payload: {skill_id: string; skill_version_id: string; file_id: string; sheet?: string}) {
  return requestJson<CheckRunnerTrialInspection>(`/skill-editor/${encodeURIComponent(payload.skill_id)}/versions/${encodeURIComponent(payload.skill_version_id)}/trial-inspect`, {method:'POST', body:JSON.stringify({file_id:payload.file_id, sheet:payload.sheet})});
}
export function previewCheckRunnerTrial(payload: {skill_id: string; skill_version_id: string; file_id: string; mapping: CheckRunnerTrialOptions['mapping']}) {
  return requestJson<CheckRunnerTrialPreview>(`/skill-editor/${encodeURIComponent(payload.skill_id)}/versions/${encodeURIComponent(payload.skill_version_id)}/trial-preview`, {method:'POST', body:JSON.stringify({file_id:payload.file_id, mapping:payload.mapping})});
}

export type SavedVersionPreviewPayload = {
  inputs: Record<string, unknown>;
  input_files?: string[];
  supplementary_files?: SupplementaryFileInput[];
  runtime_options?: Record<string, unknown> & {check_runner_trial?: CheckRunnerTrialOptions};
};

export function requestSavedVersionPreviewStream(skillId: string, versionId: string,
  payload: SavedVersionPreviewPayload, signal?: AbortSignal): Promise<Response> {
  return fetch(`${API_BASE}/skill-editor/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/preview-stream`, {
    method: "POST", headers: { ...userHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(payload), signal,
  });
}

export type ChatRunOrigin = {
  session_id: string; client_request_id: string; user_text: string; selection_source_turn_id?: string;
  requested_skill_id?: string; requested_version_id?: string;
};
export type ChatSkillRunCardData = {
  result_status_facts?: import("./run-result-status").RunResultFacts | null;
  schema: 'chat_skill_run_card/v1'; link_id: string; run_id: string; title: string; status: string;
  result_kind: 'check' | 'document' | 'other';
  counts: { issues: number | null; manual: number | null; unfinished: number | null;
    unit: 'item' | 'record' | 'object'; coverage_known: boolean } | null;
  issues_preview: { title: string; kind?: 'issue' | 'manual'; report_href: string }[]; progress_label: string; report_href: string;
  can_export: boolean; can_cancel: boolean; can_continue: boolean;
  failure_summary?: string | null; failure_stage?: string | null; coverage_note?: string | null; can_rerun?: boolean;
};
export async function getChatSkillRunCard(sessionId: string, runId: string): Promise<ChatSkillRunCardData> {
  return requestJson<ChatSkillRunCardData>(`/chat/sessions/${encodeURIComponent(sessionId)}/skill-runs/${encodeURIComponent(runId)}/card`,
    { headers: userHeaders(), cache: 'no-store' });
}

export type SkillRunCreatePayload = {
  chat_origin?: ChatRunOrigin;
  skill_id: string;
  /**
   * Exact published version to run. The publish handoff's 「立即运行」 opens a
   * specific version, so the submit must carry it; the host re-validates it
   * belongs to this Skill and is published.
   */
  skill_version_id?: string;
  skill_ids?: string[];
  case_id?: string;
  input_files?: string[];
  supplementary_files?: SupplementaryFileInput[];
  general_input?: Record<string, unknown>;
  input_text?: string;
  kb_scope?: { collection_ids?: string[]; doc_ids?: string[] };
  rule_scope?: { collection_ids?: string[]; rule_ids?: string[] };
  data_source_scope?: { table_ids?: string[] };
  runtime_options?: {
    stream?: boolean;
    safe_mode?: boolean;
    options?: Record<string, unknown>;
  };
};

export type SkillRunCreateResult = {
  run_id: string;
  runner_scope: SkillScope;
  status: RunStatus | string;
  primary_skill_id: string;
};

export type SkillRunEvent = {
  event_id: string;
  run_id: string;
  seq: number;
  event_type: string;
  status: string;
  label: string;
  detail?: string | null;
  payload?: Record<string, unknown>;
  created_at?: string | null;
};

export type SkillRunEventsResponse = {
  runner_scope: SkillScope;
  /** Raw technical events are available only to an ability author or admin after run ACL. */
  technical_access: true;
  items: SkillRunEvent[];
};

export type SkillRunProgressEvent = {
  tool?: string | null;
  args?: { page_no?: number; keywords?: string[]; query?: string; parameter_names?: string[] };
  tool_call_id?: string | null;
  duration_ms?: number | null;
  event_id?: string | null;
  run_id?: string | null;
  seq: number;
  event_type: string;
  status: string;
  category: "llm" | "tool" | "workflow" | "artifact" | "validation" | "system" | "unknown" | string;
  group: "reasoning" | "tool_activity" | "workflow_steps" | "results" | "validation" | "run_state" | "other" | string;
  title: string;
  summary?: string | null;
  created_at?: string | null;
};

export type BusinessRunStage = { code: string; label: string; count: number; state: "started" | "running" };

export type SkillRunProgressResponse = {
  run_id: string;
  runner_scope: SkillScope;
  status: RunStatus | string;
  current_step?: SkillRunProgressEvent | null;
  events: SkillRunProgressEvent[];
  next_after_seq: number;
  packet_progress?: PacketTrialProgress | null;
  business_stages?: BusinessRunStage[];
  event_count: number;
  technical_access: boolean;
};

export type SkillRunDetail = {
  result_status_facts?: import("./run-result-status").RunResultFacts | null;
  answer_notice?: string;
  answer_diagnostics?: string[];
  technical_access?: boolean;
  business_stages?: BusinessRunStage[];
  packet_progress?: PacketTrialProgress | null;
  item_review_report_hash?: string;
  capability_name?: string | null;
  task_display_name?: string | null;
  capability_skill_id?: string | null;
  capability_version_id?: string | null;
  capability_version_label?: string | null;
  capability_version_number?: number | null;
  operator_display_name?: string | null;
  object_display_name?: string | null;
  material_file_id?: string | null;
  material_encounter_id?: string | null;
  material_record_version_id?: string | null;
  material_encounters?: {encounter_id: string; version_id: string}[] | null;
  skill_id?: string | null;
  skill_version_id?: string | null;
  wrapper_skill_id?: string | null;
  wrapper_version_id?: string | null;
  result_completion?: import("./check-result-completion").CheckCompletionValue;
  /** The run's result in the author's confirmed shape, when the version has one. */
  result_view_source?: 'author' | 'legacy' | null;
  result_view?: AuthorResultView | null;
  skill_version_snapshot?: { skill_id?: string; skill_version_id?: string; version_label?: string; workflow_cards_display_snapshot?: WorkflowCardsDisplaySnapshot } | null;
  run_id: string;
  runner_scope: SkillScope;
  status: RunStatus | string;
  final_outcome?: FinalOutcome | string | null;
  primary_skill_id?: string | null;
  skill_scope?: SkillScope | null;
  ability_kind?: "skill" | "workflow" | null;
  capability_type?: string | null;
  result_schema_version?: string | null;
  case_snapshot_version?: number | null;
  analysis_result?: Record<string, unknown> | null;
  /** Live lifecycle of the patient-record version the run read; not part of its result. */
  record_version_status?: "active" | "voided" | null;
  derived_views?: Record<string, unknown> | null;
  derived_views_status?: string | null;
  error?: string | null;
  error_stage?: string | null;
  created_at?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
  duration_ms?: number | null;
  warnings?: Array<unknown>;
  trace?: GeneralTaskTrace | Record<string, unknown> | null;
  workflow_trace?: WorkflowTraceStep[] | null;
  trace_version?: string | null;
  events: SkillRunEvent[];
  platform_context?: PlatformContext | null;
  /** Host-projected KB sources this run adopted; absent when it used none. */
  knowledge_grounding?: import("@/lib/knowledge-grounding").KnowledgeGrounding | null;
};


export type RuleCollectionOption = {
  collection_id: string;
  collection_name: string;
  capability_type?: string | null;
  capability_family?: string | null;
  scope?: string | null;
  description?: string | null;
  status?: string | null;
  owner_user_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  signed_by?: string | null;
  signed_at?: string | null;
  version?: string | null;
  content_hash?: string | null;
  asset_doc_id?: string | null;
  candidate_count?: number | null;
  published_rule_count?: number | null;
};

export type RuleAssetCandidateRow = {
  candidate_row_id: string;
  collection_id: string;
  source_file_id?: string | null;
  source_sheet_name?: string | null;
  source_row_number?: number | null;
  raw_row: Record<string, unknown>;
  mapped_rule: Record<string, unknown>;
  review_status: "pending" | "approved" | "published" | "rejected" | string;
  review_note?: string | null;
  reviewer_user_id?: string | null;
  reviewed_at?: string | null;
  published_rule_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

export type RuleAssetItem = {
  rule_id: string;
  collection_id: string;
  rule_code?: string | null;
  rule_name: string;
  capability_type?: string | null;
  scope?: string | null;
  severity: string;
  evidence_grade?: string | null;
  alert_level?: string | null;
  rule_card_json: Record<string, unknown>;
  status: string;
  owner_user_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

export type RuleCollectionDetail = {
  collection: RuleCollectionOption & Record<string, unknown>;
  candidate_rows: RuleAssetCandidateRow[];
  rules: RuleAssetItem[];
};

export type RuleCandidateReviewResult = {
  collection_id: string;
  review_status: string;
  reviewed_count: number;
  candidate_row_ids: string[];
  reviewer_user_id: string;
  reviewed_at: string;
};

export type RuleCollectionSignResult = {
  collection_id: string;
  status: string;
  signed_by: string;
  signed_at: string;
  owner_user_id?: string | null;
};

export type RuleAssetPublishResult = {
  collection_id: string;
  published_count: number;
  asset_doc_id?: string | null;
  version?: string | null;
  content_hash?: string | null;
  rules: RuleAssetItem[];
};

/** One structured配置问题 a general_workflow_v2 validator reported. */
export type WorkflowValidationIssue = {
  code: string;
  message?: string | null;
  node_id?: string | null;
  field?: string | null;
};

export type SkillVersion = {
  published_version_number?: number | null;
  current_release_rolled_back?: boolean;
  workflow_cards_display_snapshot?: WorkflowCardsDisplaySnapshot;
  published_at?: string | null;
  snapshot_digest?: string | null;
  skill_version_id: string;
  skill_id: string;
  package_id?: string | null;
  package_source_type?: string | null;
  package_source_ref?: string | null;
  package_source_repo?: string | null;
  package_source_path?: string | null;
  package_source_branch?: string | null;
  package_import_status?: string | null;
  package_pack_format?: string | null;
  version_label: string;
  skill_scope?: SkillScope | null;
  capability_type?: string | null;
  skill_kind?: "prompt" | "package" | "workflow" | string | null;
  domain_engine?: "general" | "clinical" | string | null;
  capability_family?: string | null;
  domain_profile?: Record<string, unknown> | null;
  clinical_intent?: string | null;
  logic_notes?: string | null;
  contraindication_notes?: string | null;
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown>;
  section_schema?: Record<string, unknown> | null;
  facts_contract?: Record<string, unknown> | null;
  report_template?: Record<string, unknown> | null;
  facts_contract_id?: string | null;
  catalog_id?: string | null;
  catalog_version?: string | null;
  catalog_hash?: string | null;
  report_template_id?: string | null;
  chart_qc_catalog?: Record<string, unknown> | null;
  authoring_meta?: Record<string, unknown> | null;
  rule_templates: Record<string, unknown>[];
  risk_mapping_rules: Record<string, unknown>[];
  compiled_dsl: Record<string, unknown>;
  validation_result?: string | null;
  /**
   * workflow_v1 / general_workflow_v1 emit plain strings; general_workflow_v2
   * emits structured `{code, message, node_id, field}` so a配置问题 can be
   * located on the exact step and field. Readers must handle both.
   */
  validation_messages: Array<string | WorkflowValidationIssue>;
  is_published: boolean;
  default_agent_auto_select_enabled?: boolean;
  default_agent_auto_select_eligible?: boolean;
  default_agent_auto_select_reason?: string | null;
  release_note?: string | null;
  created_at: string;
  runtime_mode?: string | null;
  runtime_adapter?: string | null;
  execution_protocol?: string | null;
  has_bundle?: boolean;
  runtime_status?: string | null;
  runtime_error_text?: string | null;
  agent_policy_json?: string | null;
  material_runtime_limits?: Record<string, number> | null;
  skill_config?: Record<string, unknown> | null;
  runtime_bundle?: Record<string, unknown> | null;
  authoring_bundle?: Record<string, unknown> | null;
  authoring_bundle_json?: string | Record<string, unknown> | null;
  entry_shell_policy?: EntryShellPolicy | null;
  preferred_entry_shell?: PreferredEntryShell | null;
  launch_contract?: LaunchContract | null;
  output_object_types?: string[] | null;
};

export type ContentAssetFamily =
  | "general_skill"
  | "general_workflow_v2"
  | "uploaded_knowledge"
  | "distilled_knowledge";

export type ContentReleaseSelection = {
  family: ContentAssetFamily;
  skill_id?: string;
  skill_version_id?: string;
  doc_id?: string;
  document_id?: string;
  version_id?: string;
  required?: boolean;
};

export type ContentReleaseCandidate = {
  family: ContentAssetFamily;
  asset_key: string;
  label: string;
  detail?: string | null;
  selection: ContentReleaseSelection;
  snapshot_digest?: string | null;
  content_hash?: string;
  unavailable_reason?: string;
  error_code?: string;
  dependencies?: Array<{ asset_key: string; family: ContentAssetFamily; label: string;
    source_refs: Record<string, string>; content_hash: string; source_sha256?: string | null }>;
};

export type ContentReleaseCandidates = {
  source_environment_key: string;
  suggested_target_git_commit?: string | null;
  schema_capabilities?: string[];
  groups: Array<{
    family: ContentAssetFamily;
    label: string;
    items: ContentReleaseCandidate[];
  }>;
};

export type ContentBlocker = {
  code: string;
  category?: "fatal" | "retryable" | "remediation_required" | "restore_required" | string;
  detail?: string | null;
  current_state?: string | null;
  target_step?: number | null;
};

export type ContentReleaseRecord = {
  release_id: string;
  source_environment_key: string;
  target_environment_key: string;
  status: string;
  target_git_commit_sha: string;
  target_schema_capabilities: string[];
  based_on_receipt_id?: string | null;
  base_desired_state_hash?: string | null;
  desired_state_hash?: string | null;
  manifest_hash?: string | null;
  package_hash?: string | null;
  items: ContentReleaseSelection[];
  summary?: {
    asset_count?: number;
    file_count?: number;
    expanded_bytes?: number;
    required_asset_count?: number;
    families?: string[];
  } | null;
  blockers: ContentBlocker[];
  download_ready: boolean;
  created_at?: string | null;
  updated_at?: string | null;
};

export type ContentDeploymentItem = {
  asset_type: string;
  asset_key: string;
  family: ContentAssetFamily;
  content_hash: string;
  required: boolean;
  status: string;
  target_refs: Record<string, unknown>;
  proof_refs: Record<string, unknown>;
  error_code?: string | null;
  error_detail?: string | null;
  job_generation: number;
  attempt_count: number;
};

export type ContentDeploymentDecisions = {
  confirmed_removals: string[];
  retained_removals?: string[];
  replacements: Record<string, string>;
};

export type ContentDeploymentRemoval = {
  asset_key: string;
  asset_type: string;
  label: string;
  retain_by_default?: boolean;
  blockers: { code: string; detail: string; consumer_keys?: string[]; consumer_skill_ids?: string[] }[];
};

export type ContentReplacementCandidate = {
  skill_id: string;
  label: string;
  asset_type: string;
  status: string;
};

export type ContentDeployment = {
  deployment_id: string;
  release_id: string;
  target_environment_key: string;
  status: string;
  ui_step: number;
  allowed_actions: string[];
  base_desired_state_hash?: string | null;
  desired_state_hash: string;
  manifest_hash: string;
  archive_sha256: string;
  archive_bytes: number;
  expanded_bytes: number;
  file_count: number;
  is_current: boolean;
  job_generation: number;
  job_id?: string | null;
  error_code?: string | null;
  error_detail?: string | null;
  summary: Record<string, unknown>;
  blockers: ContentBlocker[];
  maintenance: Record<string, unknown>;
  removals?: ContentDeploymentRemoval[] | null;
  replacement_candidates?: ContentReplacementCandidate[];
  target_decisions?: Partial<ContentDeploymentDecisions>;
  receipt?: Record<string, unknown> | null;
  items: ContentDeploymentItem[];
  created_at?: string | null;
  updated_at?: string | null;
};

export type SkillPackage = {
  package_id: string;
  owner_user_id: string;
  source_type: string;
  source_ref?: string | null;
  source_repo?: string | null;
  source_path?: string | null;
  source_branch?: string | null;
  source_commit_sha?: string | null;
  pack_format?: string | null;
  bundle_root_path?: string | null;
  manifest?: Record<string, unknown>;
  file_manifest?: Array<Record<string, unknown>>;
  compatibility_status?: string | null;
  compatibility_report?: Record<string, unknown> | null;
  import_status?: string | null;
  materialized_skill_id?: string | null;
  materialized_skill_name?: string | null;
  materialized_version_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

export type SkillResourceActionState = "ready" | "empty" | "disabled" | "blocked" | string;

export type SkillResourceAction = {
  state: SkillResourceActionState;
  reason_code?: string | null;
  message?: string | null;
};

export type SkillResourceItem = {
  resource_id?: string | null;
  sha256?: string | null;
  source?: string | null;
  source_kind?: string | null;
  source_file_id?: string | null;
  actions?: Record<string, SkillResourceAction>;
  [key: string]: unknown;
};

export type SkillResourceGroup = {
  kind: "kb_document" | "package_file" | "rule_asset" | string;
  state: SkillResourceActionState;
  count: number;
  actions: Record<string, SkillResourceAction>;
  items: SkillResourceItem[];
  reason_code?: string | null;
  message?: string | null;
};

export type SkillResourcesResponse = {
  schema_version: string;
  skill_id: string;
  version: {
    skill_version_id?: string | null;
    version_label?: string | null;
    is_published: boolean;
  };
  groups: SkillResourceGroup[];
};

export type LocalSkillPackageImportResult = {
  package_id: string;
  pack_format: string;
  compatibility_status: string;
  suggested_runtime_mode?: string | null;
  suggested_execution_protocol?: string | null;
  is_bundle: boolean;
  ingest_mode: "file" | "directory" | "zip" | string;
  package: SkillPackage;
};

export type RemoteSkillPackageImportResult = {
  package_id: string;
  pack_format?: string | null;
  compatibility_status?: string | null;
  suggested_runtime_mode?: string | null;
  suggested_execution_protocol?: string | null;
  ability_kind: "skill" | "workflow";
  already_staged: boolean;
  package: SkillPackage;
};

export type PackageMaterializeResult = {
  package_id: string;
  skill_id: string;
  version_id: string;
  skill_name?: string | null;
  runtime_mode?: string | null;
  execution_protocol?: string | null;
  pack_format?: string | null;
  already_materialized?: boolean;
  package?: SkillPackage | null;
};

export type CreateSkillPayload = {
  skill_name: string;
  skill_code: string;
  skill_category: string;
  applicable_review_type: ReviewType;
  execution_profile?: "general_flexible";
  skill_scope?: SkillScope | null;
  capability_type?: string | null;
  skill_kind?: "prompt" | "package" | "workflow";
  domain_engine?: "general" | "clinical";
  capability_family?: string | null;
  domain_profile?: Record<string, unknown> | null;
  default_launch_contract?: LaunchContract | null;
};

export type CreateSkillVersionPayload = {
  version_label?: string;
  clinical_intent?: string;
  logic_notes?: string;
  contraindication_notes?: string;
  input_schema?: Record<string, unknown>;
  output_schema?: Record<string, unknown>;
  section_schema?: Record<string, unknown> | null;
  facts_contract?: Record<string, unknown> | null;
  report_template?: Record<string, unknown> | null;
  authoring_meta?: Record<string, unknown> | null;
  rule_templates?: Record<string, unknown>[];
  risk_mapping_rules?: Record<string, unknown>[];
  runtime_mode?: string;
  runtime_adapter?: string;
  execution_protocol?: string;
  agent_policy?: Record<string, unknown> | null;
  workflow_definition?: Record<string, unknown> | null;
  skill_config?: Record<string, unknown>;
  package_id?: string | null;
  runtime_bundle?: Record<string, unknown> | null;
  authoring_bundle?: Record<string, unknown> | null;
  entry_shell_policy?: EntryShellPolicy | null;
  launch_contract?: LaunchContract | null;
  output_object_types?: string[] | null;
};

export type WorkflowAvailableSkill = {
  skill_id: string;
  skill_name: string;
  skill_code: string;
  visibility_scope: "system" | "user" | "shared" | string;
  runtime_mode?: "default" | "deep_agent" | "workflow" | string | null;
  latest_published_version_id: string;
  latest_version_label: string;
  clinical_intent?: string | null;
};

export type ImportMarkdownSkillResult = {
  skill_id: string;
  version_id: string;
  package_id?: string | null;
  listing_id?: string | null;
  skill_name: string;
  skill_code: string;
  skill_category: string;
  applicable_review_type: ReviewType;
  detected_review_type: ReviewType;
  detected_skill_category: string;
  parse_summary: {
    title: string;
    rule_template_count: number;
    has_contraindication_notes: boolean;
    markdown_chars: number;
  };
  validation_result: string;
  validation_messages: string[];
  auto_sandbox_passed: boolean;
};

export type KbDocument = {
  parse_progress?: DocumentParseProgress | null;
  doc_id: string;
  doc_title: string;
  doc_type: string;
  version_label?: string | null;
  effective_date?: string | null;
  source_file_id?: string | null;
  upload_status: string;
  parse_status: string;
  index_status: string;
  total_pages?: number | null;
  ocr_pages?: number | null;
  parse_failed_pages?: number | null;
  quality_score?: number | null;
  bound_skill_count?: number;
  bound_skills?: Array<{
    skill_id: string;
    skill_name: string;
    skill_code: string;
  }>;
  created_at: string;
  // KB PDF engine upgrade
  parse_strategy?: "fast" | "vlm_ocr" | "force_vlm_ocr" | null;
  last_parse_error_text?: string | null;
  last_index_error_text?: string | null;
  // Document IR convergence: availability and version pointers. `index_status`
  // keeps its historical vocabulary (its 'success' still covers
  // ready_with_warnings), so the UI reads these instead.
  availability_state?: DocumentAvailabilityState | null;
  ingest_warning_codes?: string[];
  excluded_page_numbers?: number[];
  active_parse_run_id?: string | null;
  latest_parse_run_id?: string | null;
  document_structure_summary?: {
    status: "ready" | "unavailable";
    page_semantics?: "physical_page" | "logical_partition" | string | null;
    block_count: number;
    table_count: number;
    table_cell_count: number;
    matrix_safe_table_count?: number;
    limited_table_count?: number;
    untrusted_table_count?: number;
    figure_count?: number;
    structured_figure_count?: number;
    figure_needs_review_count?: number;
    warning_count: number;
  } | null;
  has_newer_attempt?: boolean;
  latest_ingest_request_status?: string | null;
  latest_ingest_stage?: string | null;
  latest_ingest_failure_code?: string | null;
};

export type AuditItem = {
  operator_display_name?: string | null;
  object_display_name?: string | null;
  run_id: string;
  case_id: string;
  status: RunStatus;
  started_at?: string | null;
  ended_at?: string | null;
  skill_version: string[];
  kb_snapshot_id?: string | null;
  model_name?: string | null;
  prompt_hash?: string | null;
  retrieval_trace_id?: string | null;
  retrieval_trace_count?: number;
  insufficient_judgement_count?: number | null;
  evidence_link_rate?: number | null;
  linked_finding_count?: number;
  error_type?: string | null;
  finding_count?: number;
};

export type AuditQuery = {
  status?: RunStatus | "";
  skill_id?: string;
  date_from?: string;
  date_to?: string;
  page?: number;
  page_size?: number;
};

export type DocumentAccessAuditItem = {
  access_id: string;
  run_id: string;
  user_id: string;
  user_display_name?: string | null;
  client_ip?: string | null;
  user_agent?: string | null;
  evidence_id?: string | null;
  source_kind: string;
  source_id: string;
  source_chunk_id?: string | null;
  requested_page_no?: number | null;
  access_type: DocumentAccessAuditAccessType;
  created_at: string;
  run_status?: string | null;
  case_id?: string | null;
  source_name?: string | null;
  source_file_size_bytes?: number | null;
};

export type DocumentAccessAuditAccessType =
  | "kb_chunk"
  | "table_cell_preview"
  | "meta"
  | "download"
  | "case_processing_summary"
  | "page_text"
  | "page_text_compare"
  | "section_inspect"
  | "structured_facts_full"
  | "case_chunk_inspect"
  | "audit_trace_download"
  | "finding_evidence_anchor"
  | "finding_span_view"
  | "finding_cache_hit";

export type DocumentAccessAuditQuery = {
  run_id?: string;
  user_id?: string;
  source_kind?: string;
  source_id?: string;
  access_type?: DocumentAccessAuditAccessType;
  date_from?: string;
  date_to?: string;
  page?: number;
  page_size?: number;
};

export type CaseProcessingStatus =
  | "not_started"
  | "pending"
  | "ready_empty"
  | "ready"
  | "ready_partial"
  | "failed"
  | "not_applicable";

export type CaseProcessingSummary = {
  run: {
    run_id: string;
    status?: string | null;
    final_outcome?: string | null;
    cancel_requested_at?: string | null;
    created_at?: string | null;
    started_at?: string | null;
    ended_at?: string | null;
    duration_ms?: number | null;
    execution_path?: string | null;
    case_skill_run_id?: string | null;
    qc_run_id?: string | null;
    qc_status?: string | null;
    owner_user_id?: string | null;
    can_view_raw_phi?: boolean;
  };
  case: {
    case_id?: string | null;
    case_name?: string | null;
    patient_id_masked?: string | null;
    case_version?: number | null;
    visit_date?: string | null;
  };
  skill: {
    skill_id?: string | null;
    skill_name?: string | null;
    skill_code?: string | null;
    skill_version_id?: string | null;
    version_label?: string | null;
    capability_type?: string | null;
    skill_missing?: boolean;
    snapshot_fallback?: boolean;
  };
  files: Array<{
    file_id?: string | null;
    source_file_id?: string | null;
    original_name?: string | null;
    file_size_bytes?: number | null;
    file_sha256?: string | null;
    storage_status?: string | null;
    page_count?: number | null;
    parsed_page_count?: number | null;
  }>;
  tabs: Record<string, {
    status: CaseProcessingStatus | string;
    count?: number;
    findings?: number;
    evidence_links?: number;
    documents?: number;
    sections?: number;
    audit_runs?: number;
    events?: number;
    source_run_id?: string | null;
    is_current_run_source?: boolean;
    section_schema_hash?: string | null;
    diagnostic_rows?: Array<Record<string, unknown>>;
    error_text?: string | null;
    updated_at?: string | null;
  }>;
  refresh: {
    mode: "manual";
    run_status?: string | null;
    is_terminal?: boolean;
  };
};

export type CaseProcessingPagesResponse = {
  status: CaseProcessingStatus | string;
  items: Array<{
    pdf_page_id?: string | null;
    file_id?: string | null;
    source_file_id?: string | null;
    display_name?: string | null;
    page_number?: number | null;
    text_source?: string | null;
    raw_text_len?: number | null;
    ocr_text_len?: number | null;
    main_text?: string;
    raw_text?: string;
    ocr_text?: string;
  }>;
  total: number;
  page: number;
  page_size: number;
  compare_raw_ocr?: boolean;
};

export type CaseProcessingDocumentSectionsResponse = {
  status: CaseProcessingStatus | string;
  items: Array<{
    index: number;
    section_type?: string | null;
    instance_name?: string | null;
    checklist_category?: string | null;
    semantic_roles?: string[];
    pages?: number[];
    char_count?: number | null;
    text_preview?: string;
    text?: string;
    evidence?: string | null;
  }>;
  total: number;
  page: number;
  page_size: number;
  section_schema_hash?: string | null;
  source_run_id?: string | null;
  is_current_run_source?: boolean;
  scan_summary?: unknown;
  diagnostic_rows?: Array<Record<string, unknown>>;
  include_text?: boolean;
  error_text?: string | null;
  message?: string;
};

export type CaseProcessingStructuredFactsResponse = {
  status: CaseProcessingStatus | string;
  mode: "summary" | "full";
  case_id?: string | null;
  case_version?: number | null;
  source_run_id?: string | null;
  is_current_run_source?: boolean;
  warning?: string | null;
  structured_status?: string | null;
  error_text?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  patient_facts_summary?: Record<string, unknown>;
  clinical_facts_summary?: Record<string, unknown>;
  pharmacy_core_summary?: Record<string, unknown>;
  patient_facts?: unknown;
  clinical_facts?: unknown;
  extraction_engine?: string;
  grounded_fact_summary?: {
    schema_version?: string;
    coverage?: {
      eligible_units?: number;
      processed_units?: number;
      failed_units?: number;
      complete?: boolean;
    };
    fact_count?: number;
    status_counts?: Record<string, number>;
  } | null;
  grounded_fact_set?: {
    extractor?: { engine?: string; engine_version?: string };
    coverage?: {
      eligible_units?: number;
      processed_units?: number;
      failed_units?: number;
      complete?: boolean;
    };
    facts?: Array<{
      fact_id?: string;
      fact_type?: string;
      value?: Record<string, unknown>;
      status?: string;
      alignment_status?: string;
      source_refs?: Array<{
        quote_text?: string;
        locator?: { page_no?: number; page_semantics?: string; structural_path?: string };
      }>;
      reason_codes?: string[];
    }>;
  } | null;
};

export type CaseProcessingEvidenceResponse = {
  status: CaseProcessingStatus | string;
  items: Array<{
    finding_id: string;
    finding_type?: string | null;
    risk_level?: string | null;
    reasoning_path?: string | null;
    recommendation?: string | null;
    confidence_score?: number | null;
    blocked?: boolean;
    case_skill_run_id?: string | null;
    capability_type?: string | null;
    source?: string | null;
    evidence_status?: string | null;
    severity?: string | null;
    title?: string | null;
    payload?: unknown;
    created_at?: string | null;
    evidence: Array<{
      evidence_id: string;
      finding_id?: string | null;
      doc_title?: string | null;
      doc_version?: string | null;
      page_no?: number | null;
      paragraph_id?: string | null;
      quote_text?: string | null;
      source_scope?: string | null;
      source_kind?: string | null;
      source_subkind?: string | null;
      source_id?: string | null;
      source_chunk_id?: string | null;
      chart_document_id?: string | null;
      chart_section_id?: string | null;
      kb_chunk_id?: string | null;
      retrieval_score?: number | null;
      is_cross_domain?: boolean | null;
      document_source_meta_url?: string | null;
      document_source_download_url?: string | null;
      kb_chunk_preview_url?: string | null;
    }>;
  }>;
  total: number;
  page: number;
  page_size: number;
  source_scope?: string | null;
  finding_id?: string | null;
};

// In Docker, SSR runs inside the frontend container where "localhost" doesn't reach
// the backend container. API_INTERNAL_URL (non-public, runtime env) provides the
// container-network address (e.g. http://backend:8000/api/v1) for server-side fetches.
// Client-side code always uses NEXT_PUBLIC_API_BASE_URL (baked at build time).
const _publicBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1").replace(/\/$/, "");
const API_BASE = (typeof window === "undefined" && process.env.API_INTERNAL_URL)
  ? process.env.API_INTERNAL_URL.replace(/\/$/, "")
  : _publicBase;
export { API_BASE };

export type BrandImageMode = "custom" | "default" | "hidden";

export type PlatformBranding = {
  institution_name: string;
  app_name: string;
  app_subtitle: string;
  login_hero_title: string;
  login_hero_description: string;
  login_support_line: string;
  login_footer_note: string;
  institution_logo_mode: BrandImageMode;
  institution_logo_url: string | null;
  login_logo_url: string | null;
  login_logo_updated_at?: string | null;
  product_logo_mode: BrandImageMode;
  product_logo_url: string | null;
  product_logo_updated_at?: string | null;
};

export const DEFAULT_PLATFORM_BRANDING: PlatformBranding = {
  institution_name: "",
  app_name: DEFAULT_PLATFORM_APP_NAME,
  app_subtitle: "AI Skill Workspace",
  login_hero_title: "知识有据，\n行动有章。",
  login_hero_description: "把组织经验沉淀为可执行、可追溯的能力。",
  login_support_line: "知识有据 · 过程可追 · 结果可审",
  login_footer_note: "院内账号登录 · 后续可接入医院 SSO",
  institution_logo_mode: "hidden",
  institution_logo_url: null,
  login_logo_url: null,
  login_logo_updated_at: null,
  product_logo_mode: "default",
  product_logo_url: null,
  product_logo_updated_at: null,
};

function normalizeBrandImageMode(value: unknown, fallback: BrandImageMode): BrandImageMode {
  return value === "custom" || value === "default" || value === "hidden" ? value : fallback;
}

export function resolveApiAssetUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  if (/^https?:\/\//i.test(url)) return url;
  const apiOrigin = API_BASE.replace(/\/api\/v1$/, "");
  if (url.startsWith("/")) {
    return `${apiOrigin}${url}`;
  }
  return `${API_BASE}/${url.replace(/^\/+/, "")}`;
}

export function normalizePlatformBranding(
  branding: Partial<PlatformBranding>,
): PlatformBranding {
  const institutionLogoUrl = resolveApiAssetUrl(
    branding.institution_logo_url ?? branding.login_logo_url,
  );
  return {
    institution_name: branding.institution_name?.trim() ?? DEFAULT_PLATFORM_BRANDING.institution_name,
    app_name: branding.app_name?.trim() || DEFAULT_PLATFORM_BRANDING.app_name,
    app_subtitle: branding.app_subtitle ?? DEFAULT_PLATFORM_BRANDING.app_subtitle,
    login_hero_title: branding.login_hero_title ?? DEFAULT_PLATFORM_BRANDING.login_hero_title,
    login_hero_description:
      branding.login_hero_description ?? DEFAULT_PLATFORM_BRANDING.login_hero_description,
    login_support_line: branding.login_support_line ?? DEFAULT_PLATFORM_BRANDING.login_support_line,
    login_footer_note: branding.login_footer_note ?? DEFAULT_PLATFORM_BRANDING.login_footer_note,
    institution_logo_mode: normalizeBrandImageMode(
      branding.institution_logo_mode,
      institutionLogoUrl ? "custom" : "hidden",
    ),
    institution_logo_url: institutionLogoUrl,
    login_logo_url: institutionLogoUrl,
    login_logo_updated_at: branding.login_logo_updated_at ?? null,
    product_logo_mode: normalizeBrandImageMode(branding.product_logo_mode, "default"),
    product_logo_url: resolveApiAssetUrl(branding.product_logo_url),
    product_logo_updated_at: branding.product_logo_updated_at ?? null,
  };
}

export async function getPlatformBranding(): Promise<PlatformBranding> {
  // Public endpoint: use raw fetch so a future accidental 401 does not trigger
  // handleUnauthorized() while the login page is rendering.
  // Client-only: do not call from Server Components, because API_INTERNAL_URL
  // may be container-only and must not leak into rendered asset URLs.
  const response = await fetch(`${API_BASE}/branding`, { cache: "no-store" });
  let payload: ApiEnvelope<PlatformBranding> | PlatformBranding | null = null;
  try {
    payload = (await response.json()) as ApiEnvelope<PlatformBranding> | PlatformBranding;
  } catch {
    payload = null;
  }
  if (!response.ok || payload === null) {
    throw new ApiRequestError(response.status, response.statusText || "request failed");
  }
  const data = isApiEnvelope<PlatformBranding>(payload) ? payload.data : payload;
  return normalizePlatformBranding(data);
}

export async function updatePlatformBranding(payload: {
  institution_name?: string;
  app_name?: string;
  app_subtitle?: string;
  login_hero_title?: string;
  login_hero_description?: string;
  login_support_line?: string;
  login_footer_note?: string;
  institution_logo_mode?: BrandImageMode;
  product_logo_mode?: BrandImageMode;
}): Promise<PlatformBranding> {
  const data = await requestJson<PlatformBranding>("/settings/branding", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
  return normalizePlatformBranding(data);
}

export async function uploadPlatformLoginLogo(file: File): Promise<PlatformBranding> {
  const formData = new FormData();
  formData.append("file", file);
  const data = await requestFormData<PlatformBranding>("/settings/branding/login-logo", formData);
  return normalizePlatformBranding(data);
}

export async function uploadPlatformProductLogo(file: File): Promise<PlatformBranding> {
  const formData = new FormData();
  formData.append("file", file);
  const data = await requestFormData<PlatformBranding>("/settings/branding/product-logo", formData);
  return normalizePlatformBranding(data);
}

// ── Offline delivery status (read-only, admin) ─────────────────────

export type OfflineReportEntryStatus = "ok" | "unreadable" | "unknown_schema" | "oversize";

export type OfflineReportEntry = {
  kind: string;
  file: string;
  status: OfflineReportEntryStatus | string;
  reason: string | null;
  schema_version: string | null;
  created_at: string | null;
  ok: boolean | null;
  blockers: string[];
  warnings: string[];
  next_actions: string[];
  mtime: string | null;
  report: Record<string, unknown> | null;
};

export type OfflineDeliveryStatus = {
  schema_version: string;
  manifest: OfflineReportEntry | null;
  sync_report_available: boolean;
  latest_reports: {
    sync: OfflineReportEntry | null;
    install: OfflineReportEntry | null;
    import: OfflineReportEntry | null;
    verify: OfflineReportEntry | null;
    config_check: OfflineReportEntry | null;
    rollback: OfflineReportEntry | null;
    business_regression: OfflineReportEntry | null;
  };
  summary: {
    ok: boolean | null;
    last_verified_at: string | null;
    business_regression_ok: boolean | null;
    last_business_regression_at: string | null;
    blocker_count: number;
    warning_count: number;
    empty: boolean;
  };
  blockers: string[];
  next_actions: string[];
  warnings: string[];
};

export async function fetchOfflineDeliveryStatus(): Promise<OfflineDeliveryStatus> {
  return requestJson<OfflineDeliveryStatus>("/platform/offline-delivery/status");
}

export type ExternalApiReadinessItem = {
  external_skill_id: string;
  skill_code: string;
  display_name?: string;
  requiredness: "required" | "optional" | string;
  status: string;
  readiness_status?: string | null;
  published?: boolean | null;
  published_version_id?: string | null;
  runtime_adapter?: string | null;
  runtime_status?: string | null;
  bundle_status?: string | null;
  exposure_status?: string | null;
  contract_status?: string | null;
  token_visibility?: Record<string, unknown> | null;
  warnings?: string[];
  blockers?: string[];
  next_actions?: string[];
};

export type ExternalApiReadinessStatus = {
  schema_version: string;
  manifest: OfflineReportEntry | null;
  deployment_profile: Record<string, unknown> | null;
  current_readiness: {
    ok: boolean;
    profile_id: string;
    items: ExternalApiReadinessItem[];
    blockers: string[];
    warnings: string[];
    next_actions: string[];
  } | null;
  latest_reports: {
    readiness: OfflineReportEntry | null;
    smoke: OfflineReportEntry | null;
  };
  summary: {
    ok: boolean | null;
    current_ok: boolean | null;
    latest_readiness_ok: boolean | null;
    latest_smoke_ok: boolean | null;
    last_readiness_at: string | null;
    last_smoke_at: string | null;
    blocker_count: number;
    warning_count: number;
    empty: boolean;
  };
  blockers: string[];
  next_actions: string[];
  warnings: string[];
};

export async function fetchExternalApiReadinessStatus(): Promise<ExternalApiReadinessStatus> {
  return requestJson<ExternalApiReadinessStatus>("/platform/external-api-readiness/status");
}

export type RuntimeDiagnosticReport = {
  schema_version: string;
  created_at: string;
  ok: boolean;
  input: { run_id: string; run_id_type: string };
  run_family: string;
  resolved_identity: Record<string, unknown>;
  external_run: Record<string, unknown> | null;
  internal_runs: {
    general: Record<string, unknown> | null;
    review: Record<string, unknown> | null;
  };
  timeline: Array<Record<string, unknown>>;
  runtime: Record<string, unknown>;
  artifacts: Record<string, unknown>;
  errors: Record<string, unknown>;
  diagnosis: {
    category: string;
    summary: string;
    signals?: Record<string, boolean>;
    blockers: string[];
    warnings: string[];
    next_actions: string[];
  };
  blockers: string[];
  warnings: string[];
  next_actions: string[];
};

export async function fetchRuntimeDiagnostic(runId: string): Promise<RuntimeDiagnosticReport> {
  return requestJson<RuntimeDiagnosticReport>(`/platform/runtime-diagnostics/${encodeURIComponent(runId)}`);
}

function withQuery(path: string, query?: Record<string, string | number | undefined | null>): string {
  if (!query) {
    return path;
  }

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }

  const encoded = params.toString();
  return encoded ? `${path}?${encoded}` : path;
}

function referenceSourcePath(path: string, referenceSource: boolean): string {
  if (!referenceSource) return path;
  return path + (path.includes("?") ? "&" : "?") + "reference_source=true";
}

function referenceSourceCache(referenceSource: boolean): RequestInit {
  return referenceSource ? { cache: "no-store" } : {};
}

/** Get current user ID for multi-tenant isolation. */
export function getUserId(): string {
  if (typeof window === "undefined") return "default";
  return localStorage.getItem("user_id") || "default";
}

/** Set user ID (call on login or identity switch). */
export function setUserId(id: string): void {
  if (typeof window !== "undefined") {
    localStorage.setItem("user_id", id || "default");
  }
}

/** Get auth token (Bearer token for server-side authentication). */
export function getAuthToken(): string {
  if (typeof window === "undefined") return "";
  return localStorage.getItem("auth_token") || "";
}

/** Set auth token (call on login). */
export function setAuthToken(token: string): void {
  if (typeof window !== "undefined") {
    if (token) {
      localStorage.setItem("auth_token", token);
    } else {
      localStorage.removeItem("auth_token");
    }
  }
}

/** Unified auth headers for all requests (SSE, fetch, etc). */
export function authHeaders(): Record<string, string> {
  const token = getAuthToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export function userHeaders(): Record<string, string> {
  const headers = authHeaders();
  // Only send X-User-Id when no JWT exists (debug/legacy mode).
  // When JWT is present, backend derives user_id from the token —
  // client-sent X-User-Id must NOT override it (prevents audit spoofing).
  if (!headers.Authorization) {
    const uid = getUserId();
    if (uid) {
      headers["X-User-Id"] = uid;
    }
  }
  return headers;
}

export type PatientRecordVisitField = { value: string; label: string; detail_id?: string; unit_id?: string; start?: number; end?: number; page?: number };
export type PatientRecordVisitSummary = Partial<Record<"admission_date" | "discharge_date" | "department" | "diagnosis" | "surgery", PatientRecordVisitField>>;
export type PatientRecordVersion = {
  visit_summary?: PatientRecordVisitSummary;
  version_id: string; encounter_id: string | null; uploaded_by: string; uploader_name?: string | null; upload_sequence: number;
  original_name: string; file_size_bytes: number; created_at: string; status: RecordStatus;
  revision: number; processing_status: string; voided?: boolean; is_valid?: boolean; is_readable?: boolean;
  is_default?: boolean; resolved_encounter_id?: string;
  processing?: {
    recognition?: { status: string; total_pages?: number; processed_pages?: number; total_details?: number; empty_source?: boolean };
    directory?: { status: string };
    classification?: { status: string; has_published?: boolean; run_ready?: boolean };
  };
  source_kind?: "pdf" | "mda_medcase"; read_at?: string; processing_mode?: "readable_only";
  source_record_number?: string | null; visit_date?: string | null;
  page_count?: number | null; identifier_summary?: { identifier_type: string; raw_value: string }[];
  identity_candidates?: PatientRecordIdentityState;
};
export type PatientRecordEncounter = {
  visit_summary?: PatientRecordVisitSummary;
  encounter_id: string; uploaded_by: string; hospital: string | null; source: string | null;
  uploader_name?: string | null;
  hospital_values?: string[]; source_values?: string[]; header_location?: string;
  display_summary: string | null; encounter_time: string | null; default_visit_date?: string | null; created_at: string; revision: number;
  resolved_encounter_id?: string; redirect_required?: boolean; resolved_revision?: number;
  identifier_summary: { identifier_type: string; raw_value: string }[];
  latest_uploaded_version_id?: string | null;
  latest_active_version_id: string | null; default_readable_version_id: string | null; default_run_ready?: boolean;
  default_empty_source?: boolean;
  latest_skill_run?: { run_id: string; created_at: string; status: string; conclusion?: string | null; skill_version_id?: string };
  version_count: number; active_version_count: number; voided_version_count: number; voided: boolean;
};
export type PatientRecordIdentityState = {
  status: "not_started" | "running" | "found" | "not_found" | "failed";
  candidates: IdentityCandidate[]; processed_pages: number[]; error_code: string | null; revision: number;
};
export type PatientRecordMatch = {
  encounter_id: string; revision: number; matched_by: string; conflicts: string[];
  warnings?: string[];
};
export type PatientRecordConfirmation = {
  revision: number; action: "new" | "append"; values: IdentityValue[];
  modification_basis?: string; encounter_id?: string; encounter_revision?: number;
};
export type PatientRecordProgress = {
  source_kind?: "pdf" | "mda_medcase"; total_details?: number; processed_details?: number; unit_count?: number;
  is_readable?: boolean; empty_source?: boolean; read_at?: string; operation_id?: string; operation_status?: string; error_code?: string | null;
  version_id: string; parse_run_id: string; voided: boolean; total_pages: number;
  processed_pages: number; success_pages: number; failed_pages: number; pending_pages: number;
  low_confidence_pages: number; needs_review_pages: number; suspected_blank_pages: number;
  stage: string; recognition_status: "running" | "complete"; updated_at: string;
  document_structure?: PatientRecordDocumentStructure;
  facts?: PatientRecordFactsProgress;
  sourceqa_index?: { status: "waiting" | "pending" | "running" | "complete" | "failed"; reason?: string | null };
};
export type PatientRecordDimension =
  | "basic_info" | "diagnosis" | "medication_order" | "lab_result"
  | "exam_report" | "vital_sign" | "procedure" | "billing";
export type PatientRecordFactsProgress = {
  status: "not_started" | "pending" | "running" | "failed" | "published" | "superseded" | "paused";
  label: string; completed: number; total: number; failed: number; error_code?: string | null;
  reason?: "stale_structure"; maintenance_status?: "required" | "requested" | "pending" | "running" | "failed" | "cancelled" | "superseded" | "completed";
  notice?: string;
};
export type PatientRecordFactSource = {
  source_id?: string; version_id: string; parse_run_id: string; generation_id?: string;
  unit_id: string | null; page_no: number | null; row_no?: number | null;
  locator?: SnapshotLocator; json_pointer?: string | null; raw_value?: string | null;
  detail_id?: string; raw_only?: boolean; citation_eligible?: boolean; date_raw?: string | null; detail_no?: number | null;
  document_type?: string; source_role?: string; extraction_method?: "narrative_model";
  excerpt?: string; can_highlight?: boolean; recognition?: "ocr"; scan_origin?: boolean;
  page_handwriting_signal?: boolean;
};
export type PatientRecordFact = {
  fact_id: string; dimension: PatientRecordDimension;
  fields: Record<string, string | null>; normalized: Record<string, string>;
  quality: "confirmed" | "needs_review"; combination_unclear: boolean;
  missing_fields?: Record<string, string>;
  his_metadata?: Record<string, unknown>;
  his_mapping?: string;
  sources: PatientRecordFactSource[];
  timeline?: { group_key: [string, string] | null; time: string | null; unknown_time: boolean };
};
export type PatientRecordFactsSummary = {
  version_id: string; parse_run_id: string; voided: boolean;
  dimensions: Record<PatientRecordDimension, { count: number; needs_review: number }>;
  facts: PatientRecordFactsProgress; has_published: boolean;
  reason?: "stale_structure"; notice?: string;
  failures: { page_no: number | null; message: string; reason_code: string }[];
  source_kind?: "pdf" | "mda_medcase"; processing_mode?: "readable_only" | "full";
  narrative_status?: "not_started" | "running" | "complete" | "partial";
  can_organize_narrative?: boolean;
  coverage?: { missing_sections?: Record<string, string> } | null;
  medications?: {
    generation_id: string;
    items: PatientRecordHisMedication[]; unresolved_items: PatientRecordHisMedication[]; excluded_items: PatientRecordHisMedication[];
    coverage: { expected_detail_count: number; base_medication_count: number; daily_medication_count: number };
    detail_decisions: { detail_id: string; status: string; role: string; reason_code?: string | null; item_ids: string[] }[];
  };
};
export type PatientRecordHisMedication = {
  item_id: string; name?: string | null; name_raw?: string | null; source_role: string;
  quality: string; issues: string[]; catalog_gap_note?: string | null;
  dose?: string | null; unit?: string | null; route?: string | null; frequency?: string | null;
  sources: PatientRecordFactSource[]; field_sources: Record<string, PatientRecordFactSource[]>;
  daily_expansions: { detail_id: string; status: string; sources?: PatientRecordFactSource[] }[];
};
export type PatientRecordFactList = {
  version_id: string; parse_run_id: string; voided: boolean;
  items: PatientRecordFact[]; total: number | null; needs_review_total?: number; page: number; page_size: number;
};
export type PatientRecordDocumentStructure = {
  status: "waiting" | "pending" | "running" | "failed" | "complete" | "superseded";
  rebuilding?: boolean;
  label: string; completed_windows: number; total_windows: number;
  typed_documents?: number; total_documents?: number; phase?: string; error_code?: string | null;
};
export type PatientRecordPdfDocument = {
  source_kind?: "pdf";
  document_id: string; document_type: string; start_page: number; end_page: number;
  start_unit_id: string; end_unit_id: string; unit_ids: string[];
  boundary_status: string; boundary_source: string;
  type_status?: string;
};
export type PatientRecordSnapshotDocument = {
  source_kind: "mda_medcase"; document_id: string; document_type: string;
  start_page: null; end_page: null; start_unit_id: string | null; end_unit_id: string | null;
  unit_ids: string[]; detail_ids: string[]; detail_labels?: Record<string, {title: string; date: string | null}>; source_code: string; group_kind: "category" | "detail";
  date_raw: string | null; order_index: number; boundary_status: string; boundary_source: string; type_status: string;
};
export type PatientRecordDocument = PatientRecordPdfDocument | PatientRecordSnapshotDocument;
export type PatientRecordDirectory = {
  version_id: string; parse_run_id: string; items: PatientRecordDocument[];
  total: number; document_structure: PatientRecordDocumentStructure;
};
export type PatientRecordPdfSearchHit = {
  source_kind?: "pdf";
  unit_id: string; page_no: number; match_start: number; match_end: number;
  snippet: { before: string; match: string; after: string };
  can_highlight: boolean; quality_grade: string | null; recognition?: "ocr"; scan_origin?: boolean;
  page_handwriting_signal?: boolean;
  document: Pick<PatientRecordPdfDocument, "document_id" | "document_type" | "start_page" | "end_page"> | null;
};
export type SnapshotLocator = {
  kind: "snapshot_detail"; version_id: string; parse_run_id: string; snapshot_sha256: string;
  manifest_sha256: string; record_document_id: string | null; detail_id: string; unit_id: string;
  source_date?: string | null; segment_index: number; field: "data_content"; start: number; end: number; detail_start: number; detail_end: number;
};
export type PatientRecordSnapshotSearchHit = Omit<PatientRecordPdfSearchHit, "source_kind" | "page_no" | "document"> & {
  source_kind: "mda_medcase"; page_no: null; locator: SnapshotLocator; detail_title?: string; detail_date?: string|null; detail_ordinal?: number; locators?: SnapshotLocator[]; detail_match_start?: number; detail_match_end?: number; document: PatientRecordSnapshotDocument | null;
};
export type PatientRecordSearchHit = PatientRecordPdfSearchHit | PatientRecordSnapshotSearchHit;
export type PatientRecordSearchResult = {
  version_id: string; query: string; page: number; page_size: number; total: number;
  items: PatientRecordSearchHit[];
  completeness: { failed_pages: number; processing_pages: number; directory_complete: boolean;
    source_kind?: "mda_medcase"; status?: "complete" | "partial" | "empty" | "not_ready";
    empty_source?: boolean; empty_details?: number; unreadable_details?: number; unsearched_details?: number | null };
};
export type PatientRecordQualitySignal = {
  code: string; triggered: boolean; reason?: string; affects_grade?: boolean;
  value?: { regions?: { visual_bbox: number[]; coordinate_space: string; basis: string }[] } | unknown;
};
export type PatientRecordPage = {
  parse_run_id: string; page_no: number; status: string; recognition_method: string | null;
  quality_grade: string | null; failure_reason: string | null; attempts: number;
  updated_at: string; quality_reasons: string[]; quality_signals: PatientRecordQualitySignal[];
  geometry: PatientRecordGeometry | null;
};
export type PatientRecordGeometry = {
  width: number; height: number; display_width: number; display_height: number;
  rotation: number; rotation_matrix: number[];
};
export type PatientRecordUnit = {
  unit_id: string; page_no: number; order_index: number;
  unit_type: "paragraph" | "table" | "image_region" | "unrecognized_region";
  recognition?: "ocr" | null; table_recognition?: "ocr" | null;
  scan_origin?: boolean; table_scan_origin?: boolean;
  page_handwriting_signal?: boolean;
  full_text: string; table_ref: {
    raw_structure?: { html?: string; text?: string };
    ocr_structure_reference?: { unit_id: string; raw_structure?: { html?: string; text?: string }; values_authoritative: boolean };
  } | null;
  structure_defect?: boolean; structure_note?: string | null;
  table_rows?: Array<Array<{ text: string; row_span: number; col_span: number;
    header: boolean; state: "text" | "blank" | "unrecognized" }>> | null;
  raw_table_text?: string;
  coordinates: {
    bbox: number[] | null; visual_bbox: number[] | null; coordinate_space: string | null;
    geometry: PatientRecordGeometry; can_highlight?: boolean;
  } | null;
  quality: { location_quality?: string; structure_quality?: string; numeric_alignment?: string } | null;
  usage_restrictions: string[]; content: { reason?: string; structure_issues?: string[];
    inline_images?: Array<{ bbox: number[]; char_offset: number; kind: "signature" | "handwriting_inline" | "other" }> };
};
export type PatientRecordPageContent = {
  version_id: string; parse_run_id: string; page: PatientRecordPage;
  units: PatientRecordUnit[]; transcript: Record<string, unknown> | null;
  other_text?: PatientRecordUnit[];
  view?: "reading" | "all"; selected_source?: string | null;
};

const patientRecordPath = (value: string) => `/patient-records/${value}`;
const recordId = (value: string) => encodeURIComponent(value);

export function listPatientRecordVersions(status: RecordStatus, uploadedBy?: string, limit = 200, offset = 0) {
  const params = new URLSearchParams({ status, limit: String(limit), offset: String(offset) });
  if (uploadedBy) params.set("uploaded_by", uploadedBy);
  return requestJson<{ items: PatientRecordVersion[]; total: number }>(patientRecordPath(`versions?${params}`));
}
export function getPatientRecordVersion(id: string) {
  return requestJson<PatientRecordVersion>(patientRecordPath(`versions/${recordId(id)}`));
}
export type PatientRecordRefresh = {
  status: 'not_needed' | 'fresh' | 'refreshed' | 'updated' | 'failed';
  version_id: string; read_at?: string; new_version_id?: string; reason?: 'owner_required' | 'source_unavailable';
};
export function refreshPatientRecordBeforeRun(id: string) {
  return requestJson<PatientRecordRefresh>(patientRecordPath(`versions/${recordId(id)}/prerun-refresh`), { method: 'POST' });
}
export function getPatientRecordProgress(id: string) {
  return requestJson<PatientRecordProgress>(patientRecordPath(`versions/${recordId(id)}/progress`));
}
export function organizePatientRecordNarrative(id: string) {
  return requestJson<{ generation_id: string; status: string }>(patientRecordPath(`versions/${recordId(id)}/facts/organize-narrative`), { method: "POST" });
}
export function resumePatientRecordFacts(id: string) {
  return requestJson<{ resumed: boolean }>(patientRecordPath(`versions/${recordId(id)}/facts/resume`), { method: "POST" });
}
export function getPatientRecordFactsSummary(id: string) {
  return requestJson<PatientRecordFactsSummary>(patientRecordPath(`versions/${recordId(id)}/facts/summary`));
}
export function listPatientRecordFacts(id: string, dimension: PatientRecordDimension, page = 1, pageSize = 200) {
  const params = new URLSearchParams({ dimension, page: String(page), page_size: String(pageSize) });
  return requestJson<PatientRecordFactList>(patientRecordPath(`versions/${recordId(id)}/facts?${params}`));
}
export function listPatientRecordPages(
  id: string, filter: "all" | "failed" | "low_confidence" = "all", limit = 100, offset = 0,
) {
  const params = new URLSearchParams({ filter, limit: String(limit), offset: String(offset) });
  return requestJson<{ items: PatientRecordPage[]; total: number }>(
    patientRecordPath(`versions/${recordId(id)}/pages?${params}`),
  );
}
export function getPatientRecordPageContent(id: string, page: number, parseRunId?: string, view: 'reading' | 'all' = 'reading') {
  return requestJson<PatientRecordPageContent>(withQuery(patientRecordPath(`versions/${recordId(id)}/pages/${page}/content`), {parse_run_id: parseRunId, view: view === 'reading' ? undefined : view}));
}
export function getPatientRecordDirectory(id: string, parseRunId?: string) {
  return requestJson<PatientRecordDirectory>(withQuery(patientRecordPath(`versions/${recordId(id)}/documents`), {parse_run_id: parseRunId}));
}
export function searchPatientRecord(id: string, query: string, page = 1, includeOtherText = false) {
  const params = new URLSearchParams({ q: query, page: String(page) });
  if (includeOtherText) params.set("include_other_text", "true");
  return requestJson<PatientRecordSearchResult>(patientRecordPath(`versions/${recordId(id)}/search?${params}`));
}
export function retryPatientRecordPages(id: string, pageNumbers: number[]) {
  return requestJson<{ scheduled_pages: number[] }>(patientRecordPath(`versions/${recordId(id)}/retry`), {
    method: "POST", body: JSON.stringify({ page_numbers: pageNumbers }),
  });
}
export type EncounterRunFilters = {
  q?: string; number_type?: "medical_record_no"; encounter_time_from?: string; encounter_time_to?: string;
  ready_only?: boolean; skill_id?: string; ran?: "yes" | "no";
};
export type EncounterSelectionResult<T> = { items: T[]; total: number; selectable_count: number; returned_count: number; organizing_count?: number };
export function listRunnableEncounters(filters: EncounterRunFilters, options: { ids_only: true }): Promise<EncounterSelectionResult<{encounter_id: string; version_id: string}>>;
export function listRunnableEncounters(filters: EncounterRunFilters, options?: { limit?: number; offset?: number; ids_only?: false }): Promise<EncounterSelectionResult<PatientRecordEncounter>>;
export function listRunnableEncounters(filters: EncounterRunFilters, options: { limit?: number; offset?: number; ids_only?: boolean } = {}) {
  return requestJson<EncounterSelectionResult<PatientRecordEncounter | {encounter_id: string; version_id: string}>>(
    withQuery("/patient-records/encounters", {status: "active", ...filters, ...options, ready_only: filters.ready_only === undefined ? undefined : String(filters.ready_only), ids_only: options.ids_only === undefined ? undefined : String(options.ids_only)}));
}
export function listPatientRecordEncounters(status: RecordStatus, uploadedBy?: string, limit = 200, offset = 0, query = "") {
  const params = new URLSearchParams({ status, limit: String(limit), offset: String(offset) });
  if (uploadedBy) params.set("uploaded_by", uploadedBy);
  if (query.trim()) params.set("q", query.trim());
  return requestJson<{ items: PatientRecordEncounter[]; total: number }>(patientRecordPath(`encounters?${params}`));
}
export function getPatientRecordEncounter(id: string) {
  return requestJson<PatientRecordEncounter>(patientRecordPath(`encounters/${recordId(id)}`));
}
export type PatientRecordReadSelection = {
  version_id: string; encounter_id: string; resolved_encounter_id: string;
  redirect_required: boolean; voided: boolean; content_base_url: string;
};
export function readPatientRecordVersion(encounterId: string, versionId?: string) {
  const query = versionId ? `?version_id=${encodeURIComponent(versionId)}` : "";
  return requestJson<PatientRecordReadSelection>(
    patientRecordPath(`encounters/${recordId(encounterId)}/read-version${query}`),
  );
}
export type PatientRecordMergeCandidate = {
  encounter_id: string; revision: number; source_revision: number; can_merge: boolean;
  hospital: string | null; source: string | null; display_summary: string | null;
  hospital_values?: string[]; source_values?: string[];
  evidence: { source_version_id: string; target_version_id: string; namespace: string; matched_by: string | null }[];
  conflicts: string[];
  warnings?: string[];
};
export function getPatientRecordMergeCandidates(id: string) {
  return requestJson<{ items: PatientRecordMergeCandidate[]; hints: PatientRecordMergeCandidate[] }>(
    patientRecordPath(`encounters/${recordId(id)}/merge-candidates`),
  );
}
export function mergePatientRecordEncounters(sourceId: string, targetId: string, sourceRevision: number,
  targetRevision: number, reason: string) {
  return requestJson<{ target_encounter_id: string; target: PatientRecordEncounter }>(
    patientRecordPath(`encounters/${recordId(sourceId)}/merge`),
    { method: "POST", body: JSON.stringify({
      target_encounter_id: targetId, source_revision: sourceRevision,
      target_revision: targetRevision, reason,
    }) },
  );
}
export function listPatientRecordEncounterVersions(id: string) {
  return requestJson<{ items: PatientRecordVersion[]; total: number }>(patientRecordPath(`encounters/${recordId(id)}/versions`));
}
export type PatientRecordRun = {
  result_status_facts?: import("./run-result-status").RunResultFacts | null;
  result_completion?: import("./check-result-completion").CheckCompletionValue;
  record_version_status: "active" | "voided";
  run_id: string; skill_id: string; skill_version_id: string; skill_name: string;
  version_label: string; published_version_number?: number | null; encounter_id: string; version_id: string; upload_sequence: number;
  status: string; report_status: string; created_at: string; ended_at: string | null;
  record_evidence_status: string | null; basis_status: string | null;
  clinical_review_status: string | null;
  issue_count?: number | null;
  /** The run's conclusion (author result, platform state or an older verdict). */
  conclusion?: string | null;
  /** With latest=true: how many runs this skill has on the record. */
  history_count?: number;
};
export function listPatientRecordRuns(encounterId: string, limit = 20, offset = 0,
  options: { latest?: boolean; skillId?: string } = {}) {
  const extra = `${options.latest ? "&latest=true" : ""}${options.skillId ? `&skill_id=${encodeURIComponent(options.skillId)}` : ""}`;
  return requestJson<{ items: PatientRecordRun[]; total: number }>(
    patientRecordPath(`encounters/${recordId(encounterId)}/runs?limit=${limit}&offset=${offset}${extra}`),
  );
}
export function getPatientRecordIdentity(id: string) {
  return requestJson<PatientRecordIdentityState>(patientRecordPath(`versions/${recordId(id)}/identity-candidates`));
}
export function matchPatientRecordIdentity(id: string, body: PatientRecordConfirmation) {
  return requestJson<{ items: PatientRecordMatch[] }>(patientRecordPath(`versions/${recordId(id)}/identity-matches`), { method: "POST", body: JSON.stringify(body) });
}
export function confirmPatientRecordIdentity(id: string, body: PatientRecordConfirmation) {
  return requestJson<PatientRecordVersion>(patientRecordPath(`versions/${recordId(id)}/identity-confirmation`), { method: "POST", body: JSON.stringify(body) });
}
export function changePatientRecordVersionStatus(id: string, action: "void" | "restore", revision: number) {
  return requestJson<PatientRecordVersion>(patientRecordPath(`versions/${recordId(id)}/${action}`), { method: "POST", body: JSON.stringify({ revision }) });
}
export function voidPatientRecordEncounter(id: string, revision: number) {
  return requestJson<PatientRecordEncounter>(patientRecordPath(`encounters/${recordId(id)}/void`), { method: "POST", body: JSON.stringify({ revision }) });
}

/** XHR keeps upload progress byte based; fetch does not expose upload progress. */
export function uploadPatientRecord(file: File, onProgress: (sent: number, total: number) => void): { promise: Promise<PatientRecordVersion>; abort: () => void } {
  const xhr = new XMLHttpRequest();
  const key = crypto.randomUUID();
  const promise = new Promise<PatientRecordVersion>((resolve, reject) => {
    xhr.open("POST", `${API_BASE}/patient-records/uploads`);
    Object.entries(userHeaders()).forEach(([name, value]) => xhr.setRequestHeader(name, value));
    xhr.setRequestHeader("Idempotency-Key", key);
    xhr.upload.onprogress = (event) => { if (event.lengthComputable) onProgress(event.loaded, event.total); };
    xhr.onload = () => {
      let payload: ApiEnvelope<PatientRecordVersion> | null = null;
      try { payload = JSON.parse(xhr.responseText) as ApiEnvelope<PatientRecordVersion>; } catch { /* invalid response */ }
      if (xhr.status >= 200 && xhr.status < 300 && payload?.success && payload.data) resolve(payload.data);
      else reject(new ApiRequestError(xhr.status, "上传失败", payload?.error?.code, typeof (payload as { detail?: unknown } | null)?.detail === "string" ? String((payload as { detail?: string }).detail) : undefined));
    };
    xhr.onerror = () => reject(new ApiRequestError(0, "网络连接中断"));
    xhr.onabort = () => reject(new ApiRequestError(0, "上传已取消"));
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
  return { promise, abort: () => xhr.abort() };
}

export async function patientRecordPageImage(id: string, page: number): Promise<string> {
  const response = await fetch(`${API_BASE}/patient-records/versions/${recordId(id)}/pages/${page}.png`, { headers: userHeaders(), cache: "no-store" });
  if (!response.ok) throw new ApiRequestError(response.status, "原页加载失败");
  return URL.createObjectURL(await response.blob());
}
export async function patientRecordTableImage(id: string, page: number, unitId: string): Promise<string> {
  const params = new URLSearchParams({ unit_id: unitId });
  const response = await fetch(
    `${API_BASE}/patient-records/versions/${recordId(id)}/pages/${page}/crop.png?${params}`,
    { headers: userHeaders(), cache: "no-store" },
  );
  if (!response.ok) throw new ApiRequestError(response.status, "表格原图加载失败");
  return URL.createObjectURL(await response.blob());
}

function handleUnauthorized(): void {
  if (typeof window === "undefined") return;
  // Stale JWT: drop everything and bounce to login. Avoids loops by
  // skipping when we're already on /login.
  try {
    localStorage.removeItem("auth_token");
    localStorage.removeItem("user_id");
  } catch {
    /* ignore storage errors */
  }
  if (window.location.pathname !== "/login") {
    const next = encodeURIComponent(window.location.pathname + window.location.search);
    window.location.replace(`/login?next=${next}`);
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...userHeaders(),
      ...(init?.headers ?? {})
    }
  });

  let payload: ApiEnvelope<T> | null = null;
  try {
    payload = (await response.json()) as ApiEnvelope<T>;
  } catch {
    payload = null;
  }

  if (!response.ok) {
    if (response.status === 401) {
      handleUnauthorized();
    }
    const fallback = response.statusText || "request failed";
    const raw = getApiErrorInfo(payload);
    const message = isApiEnvelope<T>(payload)
      ? payload.error?.message || raw.detail || fallback
      : raw.detail || fallback;
    throw new ApiRequestError(
      response.status,
      message,
      raw.error_code ?? (isApiEnvelope<T>(payload) ? payload.error?.code : undefined),
      raw.detail,
      raw.raw_detail,
    );
  }

  if (isApiEnvelope<T>(payload)) {
    if (!payload.success) {
      const fallback = response.statusText || "request failed";
      const raw = getApiErrorInfo(payload);
      const message = payload.error?.message || raw.detail || fallback;
      throw new ApiRequestError(response.status, message, raw.error_code ?? payload.error?.code, raw.detail, raw.raw_detail);
    }
    return payload.data;
  }

  if (payload === null) {
    throw new ApiRequestError(response.status, response.statusText || "request failed");
  }

  return payload as T;
}

async function requestFormData<T>(path: string, formData: FormData, extraHeaders?: Record<string, string>): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { ...userHeaders(), ...extraHeaders },
    body: formData
  });

  let payload: ApiEnvelope<T> | null = null;
  try {
    payload = (await response.json()) as ApiEnvelope<T>;
  } catch {
    payload = null;
  }

  if (!response.ok) {
    const fallback = response.statusText || "request failed";
    const raw = getApiErrorInfo(payload);
    const message = isApiEnvelope<T>(payload)
      ? payload.error?.message || raw.detail || fallback
      : raw.detail || fallback;
    throw new ApiRequestError(
      response.status,
      message,
      raw.error_code ?? (isApiEnvelope<T>(payload) ? payload.error?.code : undefined),
      raw.detail,
      raw.raw_detail,
    );
  }

  if (isApiEnvelope<T>(payload)) {
    if (!payload.success) {
      const fallback = response.statusText || "request failed";
      const raw = getApiErrorInfo(payload);
      const message = payload.error?.message || raw.detail || fallback;
      throw new ApiRequestError(response.status, message, raw.error_code ?? payload.error?.code, raw.detail, raw.raw_detail);
    }
    return payload.data;
  }

  if (payload === null) {
    throw new ApiRequestError(response.status, response.statusText || "request failed");
  }

  return payload as T;
}

export async function uploadCaseFiles(files: File[]): Promise<string[]> {
  const formData = new FormData();
  for (const file of files) {
    formData.append("files", file);
  }
  formData.append("upload_origin", "case");
  const data = await requestFormData<{ file_ids: string[] }>("/library/files/upload", formData, userHeaders());
  return data.file_ids;
}

export async function uploadFiles(files: File[]): Promise<string[]> {
  return uploadCaseFiles(files);
}

// ── Unified Library Upload ──

export type LibraryFileUploadResult = {
  file_id: string;
  original_name: string;
  visibility_scope: string;
  folder_id: string | null;
  source_channel: string;
  doc_id: string | null;
  doc_type: string | null;
  parse_status: string | null;
  index_status: string | null;
  is_searchable: boolean;
  is_ready?: boolean;
  progress?: number;
  source_kind?: "temporary_chat_pdf" | string | null;
  parse_quality?: "text_layer_fast" | string | null;
  readiness_reason?: "fast_text_unavailable" | string | null;
  dedup_hit?: boolean;
  existing_file_id?: string;
  restored_from_upload?: boolean;
};

export type UploadSkippedItem = {
  original_name: string;
  relative_path: string | null;
  reason: string;
  existing_file_id?: string;
  restored_from_upload?: boolean;
};

export type UploadFailedItem = {
  original_name: string;
  relative_path: string | null;
  reason: string;
};

export type UploadSummary = {
  received: number;
  accepted?: number;
  uploaded: number;
  deduped?: number;
  skipped_duplicate: number;
  skipped_unsupported: number;
  skipped_empty: number;
  failed: number;
};

export type LibraryUploadResponse = {
  summary: UploadSummary;
  files: LibraryFileUploadResult[];
  skipped: UploadSkippedItem[];
  failed: UploadFailedItem[];
  partial_success?: boolean;
};

export type ChatFileUploadResult = {
  file_id: string | null;
  error?: string;
  is_ready?: boolean;
  progress?: number;
  source_kind?: "temporary_chat_pdf" | string | null;
  parse_quality?: "text_layer_fast" | string | null;
  readiness_reason?: "fast_text_unavailable" | string | null;
};

const CHAT_UPLOAD_SUPPORTED_TYPES = "PDF、Word、Excel、CSV/TSV、TXT/Markdown、JSON/XML/HTML、图片";

function describeUploadSkippedItem(item: UploadSkippedItem | undefined): string {
  if (!item) return "上传失败";
  switch (item.reason) {
    case "skipped_unsupported":
      return `类型不支持（支持 ${CHAT_UPLOAD_SUPPORTED_TYPES}）`;
    case "skipped_empty":
      return "文件为空";
    case "skipped_duplicate":
      return item.existing_file_id ? "已复用已有文件" : "重复文件已跳过";
    default:
      return item.reason || "上传失败";
  }
}

function describeUploadFailedItem(item: UploadFailedItem | undefined): string {
  if (!item) return "上传失败";
  switch (item.reason) {
    case "queue_unavailable":
      return "解析队列不可用";
    case "storage_write_failed":
      return "文件写入失败";
    default:
      return item.reason || "上传失败";
  }
}

function describeChatUploadFailure(result: LibraryUploadResponse): string {
  if (result.skipped.length > 0) {
    return describeUploadSkippedItem(result.skipped[0]);
  }
  if (result.failed.length > 0) {
    return describeUploadFailedItem(result.failed[0]);
  }
  return "上传失败";
}

/** Combined headers for library API calls. */
function libraryHeaders(): Record<string, string> {
  return userHeaders();
}

export async function uploadLibraryFiles(payload: {
  files: File[];
  folder_id?: string;
  visibility_scope?: string;
  library_category?: LibraryFileCategory;
  doc_type?: string;
  skip_dedup?: boolean;
  upload_origin?: string;
  version_label?: string;
  effective_date?: string;
  kb_tier?: string;
  department_id?: string;
  relative_paths?: string[];
}): Promise<LibraryUploadResponse> {
  const formData = new FormData();
  for (const file of payload.files) {
    formData.append("files", file);
  }
  if (payload.folder_id) {
    formData.append("folder_id", payload.folder_id);
  }
  if (payload.visibility_scope) {
    formData.append("visibility_scope", payload.visibility_scope);
  }
  if (payload.library_category) {
    formData.append("library_category", payload.library_category);
  }
  if (payload.doc_type) {
    formData.append("doc_type", payload.doc_type);
  }
  if (payload.skip_dedup !== undefined) {
    formData.append("skip_dedup", String(payload.skip_dedup));
  }
  if (payload.upload_origin) {
    formData.append("upload_origin", payload.upload_origin);
  }
  if (payload.version_label) {
    formData.append("version_label", payload.version_label);
  }
  if (payload.effective_date) {
    formData.append("effective_date", payload.effective_date);
  }
  if (payload.kb_tier) {
    formData.append("kb_tier", payload.kb_tier);
  }
  if (payload.department_id) {
    formData.append("department_id", payload.department_id);
  }
  if (payload.relative_paths) {
    for (const rp of payload.relative_paths) {
      formData.append("relative_paths[]", rp);
    }
  }
  return requestFormData<LibraryUploadResponse>(
    "/library/files/upload",
    formData,
    libraryHeaders()
  );
}

/**
 * Upload files for chat use via the unified library pipeline.
 * Uses skip_dedup=true: if the same file (by SHA256) was uploaded before,
 * reuses the existing file_id; if that row's source file is missing, the
 * backend repairs it from the new upload before returning the existing id.
 * Returns input-aligned results with a user-visible reason at failure positions.
 */
export async function uploadChatFiles(files: File[]): Promise<ChatFileUploadResult[]> {
  const results: ChatFileUploadResult[] = [];
  for (const file of files) {
    try {
      const result = await uploadLibraryFiles({
        files: [file],
        skip_dedup: true,
        upload_origin: "chat",
      });
      // New upload → file_id from files[]
      if (result.files.length > 0) {
        const uploaded = result.files[0];
        results.push({
          file_id: uploaded.file_id,
          is_ready: uploaded.is_ready,
          progress: uploaded.progress,
          source_kind: uploaded.source_kind,
          parse_quality: uploaded.parse_quality,
          readiness_reason: uploaded.readiness_reason,
        });
      }
      // Duplicate → reuse existing_file_id from skipped[]
      else if (result.skipped.length > 0 && result.skipped[0].existing_file_id) {
        results.push({ file_id: result.skipped[0].existing_file_id });
      } else {
        results.push({ file_id: null, error: describeChatUploadFailure(result) });
      }
    } catch (err) {
      results.push({
        file_id: null,
        error: err instanceof Error && err.message ? err.message : "上传失败",
      });
    }
  }
  return results;
}

/** Query parse/index status of a chat attachment file. */
export async function getChatFileParseStatus(fileId: string): Promise<{
  file_id: string;
  parse_status: string;
  index_status?: string;
  is_ready: boolean;
  progress: number;
  /** Set for chat-uploaded PDFs: they never enter the KB parse pipeline. */
  source_kind?: "temporary_chat_pdf" | string | null;
  parse_quality?: "text_layer_fast" | string | null;
  readiness_reason?: "fast_text_unavailable" | string | null;
}> {
  return requestJson(`/chat/files/${fileId}/parse-status`);
}

export async function listSkillRuns(query: ReviewQuery & { skill_version_id?: string }, signal?: AbortSignal): Promise<ReviewListResponse> {
  return requestJson<ReviewListResponse>(
    withQuery("/skill-runs", {
      include_legacy_outcome: "false",
      include_filter_choices: query.include_filter_choices === false ? "false" : undefined,
      status: query.status,
      result_status: query.result_status,
      conclusion: query.conclusion,
      edited: query.edited ? "true" : undefined,
      completion: query.completion,
      limit_code: query.limit_code,
      archived: query.archived ? "true" : undefined,
      only_mine: query.only_mine ? "true" : undefined,
      date_from: query.date_from,
      date_to: query.date_to,
      keyword: query.keyword,
      skill_id: query.skill_id,
      skill_version_id: query.skill_version_id,
      page: query.page ?? 1,
      page_size: query.page_size ?? 20,
    }),
    { signal },
  );
}

export function setSkillRunArchived(runId: string, archived: boolean) {
  return requestJson<{run_id: string; archived_at: string | null}>(`/skill-runs/${encodeURIComponent(runId)}/archive`,
    { method: "PATCH", body: JSON.stringify({archived}) });
}


export async function saveDecisionTreeVersion(
  skillId: string,
  payload: SaveDecisionTreeVersionPayload,
): Promise<SaveDecisionTreeVersionResult> {
  return requestJson<SaveDecisionTreeVersionResult>(`/skills/${skillId}/decision-tree-version`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function previewDecisionTree(
  skillId: string,
  payload: DecisionTreePreviewPayload,
): Promise<DecisionTreePreviewResult> {
  return requestJson<DecisionTreePreviewResult>(`/skills/${skillId}/decision-tree-preview`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function previewDecisionTreeBatch(
  skillId: string,
  payload: DecisionTreePreviewBatchPayload,
): Promise<DecisionTreePreviewBatchResult> {
  return requestJson<DecisionTreePreviewBatchResult>(`/skills/${skillId}/decision-tree-preview-batch`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listSkillRegressionSuites(
  skillId: string,
  archetype?: "decision_tree" | "weighted_scoring",
): Promise<SkillRegressionSuite[]> {
  return requestJson<SkillRegressionSuite[]>(
    withQuery(`/skills/${skillId}/regression-suites`, {
      archetype,
    }),
  );
}

export async function createSkillRegressionSuite(
  skillId: string,
  payload: CreateSkillRegressionSuitePayload,
): Promise<SkillRegressionSuite> {
  return requestJson<SkillRegressionSuite>(`/skills/${skillId}/regression-suites`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateSkillRegressionSuite(
  skillId: string,
  suiteId: string,
  payload: UpdateSkillRegressionSuitePayload,
): Promise<SkillRegressionSuite> {
  return requestJson<SkillRegressionSuite>(`/skills/${skillId}/regression-suites/${suiteId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteSkillRegressionSuite(skillId: string, suiteId: string): Promise<{ deleted: boolean }> {
  return requestJson<{ deleted: boolean }>(`/skills/${skillId}/regression-suites/${suiteId}`, {
    method: "DELETE",
  });
}

export async function getArchetypeVersionDiff(
  skillId: string,
  baseVersionId: string,
  targetVersionId: string,
): Promise<ArchetypeVersionDiff> {
  return requestJson<ArchetypeVersionDiff>(
    withQuery(`/skills/${skillId}/archetype-version-diff`, {
      base_version_id: baseVersionId,
      target_version_id: targetVersionId,
    }),
  );
}

export async function draftDecisionTreeFromText(
  skillId: string,
  payload: DecisionTreeDraftFromTextPayload,
): Promise<DecisionTreeDraftFromTextResult> {
  return requestJson<DecisionTreeDraftFromTextResult>(`/skills/${skillId}/decision-tree-draft-from-text`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function previewWeightedScoring(
  skillId: string,
  payload: WeightedScoringPreviewPayload,
): Promise<WeightedScoringPreviewResult> {
  return requestJson<WeightedScoringPreviewResult>(`/skills/${skillId}/weighted-scoring-preview`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function previewWeightedScoringBatch(
  skillId: string,
  payload: WeightedScoringPreviewBatchPayload,
): Promise<WeightedScoringPreviewBatchResult> {
  return requestJson<WeightedScoringPreviewBatchResult>(`/skills/${skillId}/weighted-scoring-preview-batch`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function saveWeightedScoringVersion(
  skillId: string,
  payload: SaveWeightedScoringVersionPayload,
): Promise<SaveWeightedScoringVersionResult> {
  return requestJson<SaveWeightedScoringVersionResult>(`/skills/${skillId}/weighted-scoring-version`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getCaseProcessingSummary(runId: string): Promise<CaseProcessingSummary> {
  return requestJson<CaseProcessingSummary>(`/skill-runs/${runId}/case-processing/summary`);
}

export async function getCaseProcessingPages(
  runId: string,
  query: {
    file_id?: string;
    page?: number;
    page_size?: number;
    q?: string;
    compare_raw_ocr?: boolean;
  } = {},
): Promise<CaseProcessingPagesResponse> {
  return requestJson<CaseProcessingPagesResponse>(
    withQuery(`/skill-runs/${runId}/case-processing/pages`, {
      file_id: query.file_id,
      page: query.page ?? 1,
      page_size: query.page_size ?? 20,
      q: query.q,
      compare_raw_ocr: query.compare_raw_ocr ? "true" : undefined,
    }),
  );
}

export async function getCaseProcessingDocumentSections(
  runId: string,
  query: {
    section_type?: string;
    page?: number;
    page_size?: number;
    q?: string;
    include_text?: boolean;
  } = {},
): Promise<CaseProcessingDocumentSectionsResponse> {
  return requestJson<CaseProcessingDocumentSectionsResponse>(
    withQuery(`/skill-runs/${runId}/case-processing/document-sections`, {
      section_type: query.section_type,
      page: query.page ?? 1,
      page_size: query.page_size ?? 20,
      q: query.q,
      include_text: query.include_text ? "true" : undefined,
    }),
  );
}

export async function getCaseProcessingStructuredFacts(
  runId: string,
  mode: "summary" | "full" = "summary",
): Promise<CaseProcessingStructuredFactsResponse> {
  return requestJson<CaseProcessingStructuredFactsResponse>(
    withQuery(`/skill-runs/${runId}/case-processing/structured-facts`, { mode }),
  );
}

export async function getCaseProcessingEvidence(
  runId: string,
  query: {
    finding_id?: string;
    source_scope?: "case" | "kb" | "";
    page?: number;
    page_size?: number;
  } = {},
): Promise<CaseProcessingEvidenceResponse> {
  return requestJson<CaseProcessingEvidenceResponse>(
    withQuery(`/skill-runs/${runId}/case-processing/evidence`, {
      finding_id: query.finding_id,
      source_scope: query.source_scope,
      page: query.page ?? 1,
      page_size: query.page_size ?? 20,
    }),
  );
}

const REVIEW_DOCUMENT_SOURCE_META_CACHE_LIMIT = 128;
const reviewDocumentSourceMetaCache = new Map<string, ReviewDocumentSourceMeta>();
let reviewDocumentSourceMetaCacheGeneration = 0;

export function clearReviewDocumentSourceMetaCache(): void {
  reviewDocumentSourceMetaCacheGeneration += 1;
  reviewDocumentSourceMetaCache.clear();
}

function buildReviewDocumentSourceMetaCacheKey(
  runId: string,
  sourceKind: ReviewDocumentSourceKind,
  sourceId: string,
): string {
  return [getUserId() || "anonymous", runId, sourceKind, sourceId].join("::");
}

function getCachedReviewDocumentSourceMeta(
  cacheKey: string,
): ReviewDocumentSourceMeta | undefined {
  const cached = reviewDocumentSourceMetaCache.get(cacheKey);
  if (!cached) {
    return undefined;
  }
  reviewDocumentSourceMetaCache.delete(cacheKey);
  reviewDocumentSourceMetaCache.set(cacheKey, cached);
  return cached;
}

function setCachedReviewDocumentSourceMeta(
  cacheKey: string,
  value: ReviewDocumentSourceMeta,
): void {
  if (reviewDocumentSourceMetaCache.has(cacheKey)) {
    reviewDocumentSourceMetaCache.delete(cacheKey);
  }
  reviewDocumentSourceMetaCache.set(cacheKey, value);
  while (reviewDocumentSourceMetaCache.size > REVIEW_DOCUMENT_SOURCE_META_CACHE_LIMIT) {
    const oldestKey = reviewDocumentSourceMetaCache.keys().next().value;
    if (!oldestKey) {
      break;
    }
    reviewDocumentSourceMetaCache.delete(oldestKey);
  }
}

function buildReviewDocumentSourceMetaPath(
  runId: string,
  sourceKind: ReviewDocumentSourceKind,
  sourceId: string,
  pageNo?: number | null,
): string {
  return withQuery(
    `/skill-runs/${runId}/document-sources/${sourceKind}/${encodeURIComponent(sourceId)}/meta`,
    pageNo ? { page_no: pageNo } : {},
  );
}

export async function getReviewDocumentSourceMeta(
  runId: string,
  sourceKind: ReviewDocumentSourceKind,
  sourceId: string,
  pageNo?: number | null,
): Promise<ReviewDocumentSourceMeta> {
  const path = buildReviewDocumentSourceMetaPath(runId, sourceKind, sourceId, pageNo);
  const cacheKey = buildReviewDocumentSourceMetaCacheKey(runId, sourceKind, sourceId);
  const cacheGeneration = reviewDocumentSourceMetaCacheGeneration;
  const cached = getCachedReviewDocumentSourceMeta(cacheKey);

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...userHeaders(),
  };
  if (cached?.etag) {
    headers["If-None-Match"] = cached.etag;
  }

  const response = await fetch(`${API_BASE}${path}`, {
    headers,
    cache: "no-cache",
  });

  if (response.status === 304 && cached) {
    return cached;
  }

  if (response.status === 304) {
    const retryResponse = await fetch(`${API_BASE}${path}`, {
      headers: {
        "Content-Type": "application/json",
        ...userHeaders(),
      },
      cache: "reload",
    });
    if (!retryResponse.ok) {
      reviewDocumentSourceMetaCache.delete(cacheKey);
      throw await buildApiError(retryResponse);
    }
    const retryPayload = (await retryResponse.json()) as ApiEnvelope<ReviewDocumentSourceMeta>;
    if (!retryPayload.success || !retryPayload.data) {
      const fallback = retryResponse.statusText || "request failed";
      const raw = getApiErrorInfo(retryPayload);
      const message = retryPayload.error?.message || raw.detail || fallback;
      throw new ApiRequestError(retryResponse.status, message, raw.error_code ?? retryPayload.error?.code, raw.detail, raw.raw_detail);
    }
    if (cacheGeneration === reviewDocumentSourceMetaCacheGeneration) {
      setCachedReviewDocumentSourceMeta(cacheKey, retryPayload.data);
    }
    return retryPayload.data;
  }

  if (!response.ok) {
    reviewDocumentSourceMetaCache.delete(cacheKey);
    throw await buildApiError(response);
  }

  const payload = (await response.json()) as ApiEnvelope<ReviewDocumentSourceMeta>;
  if (!payload.success || !payload.data) {
    const fallback = response.statusText || "request failed";
    const raw = getApiErrorInfo(payload);
    const message = payload.error?.message || raw.detail || fallback;
    throw new ApiRequestError(response.status, message, raw.error_code ?? payload.error?.code, raw.detail, raw.raw_detail);
  }

  if (cacheGeneration === reviewDocumentSourceMetaCacheGeneration) {
    setCachedReviewDocumentSourceMeta(cacheKey, payload.data);
  }
  return payload.data;
}

export function getReviewDocumentSourceDownloadUrl(
  runId: string,
  sourceKind: ReviewDocumentSourceKind,
  sourceId: string,
  pageNo?: number | null,
): string {
  return `${API_BASE}${withQuery(
    `/skill-runs/${runId}/document-sources/${sourceKind}/${encodeURIComponent(sourceId)}/download`,
    pageNo ? { page_no: pageNo } : {},
  )}`;
}

export async function downloadReviewDocumentSource(
  runId: string,
  sourceKind: ReviewDocumentSourceKind,
  sourceId: string,
  pageNo?: number | null,
): Promise<void> {
  const response = await fetch(
    getReviewDocumentSourceDownloadUrl(runId, sourceKind, sourceId, pageNo),
    { headers: userHeaders(), cache: "no-store" },
  );
  if (!response.ok) {
    let detail = "下载失败";
    try {
      const body = await response.json();
      detail = body?.data?.detail || body?.detail || detail;
    } catch {
      // ignore json parse errors for binary endpoints
    }
    throw new ApiRequestError(response.status, detail);
  }

  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") || "";
  let filename = "document";
  const starMatch = disposition.match(/filename\*=UTF-8''([^\s;]+)/i);
  if (starMatch) {
    filename = decodeURIComponent(starMatch[1]);
  } else {
    const basicMatch = disposition.match(/filename=\"?([^\";]+)\"?/);
    if (basicMatch) filename = basicMatch[1];
  }

  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

// ─── Knowledge source preview (unified grounding) ───────────────────
//
// One metadata shape for every runtime, because one backend resolver produces it
// (`ResolvedKnowledgeSource.to_meta`). It carries no locator, no path and no
// internal identifier beyond the document id the caller already holds.
//
// Only these ACL-checked endpoints are ever called: a raw document/file URL is
// never assembled here, so a source can only be read through the resolver that
// re-checks the run/message, the current document ACL and the live locator.

export type KnowledgeSourceMeta = {
  source_kind: string;
  source_id: string;
  original_name: string;
  content_type: string;
  preview_supported: "pdf" | "download";
  etag: string;
  content_length?: number | null;
  file_unit_ordinal?: number;
  file_unit_excerpt?: string;
};

function chatMessageKnowledgeSourcePath(
  sessionId: string,
  messageId: string,
  sourceRef: string,
  action: "meta" | "download",
): string {
  return `/chat/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}`
    + `/knowledge-sources/${encodeURIComponent(sourceRef)}/${action}`;
}

/**
 * Ordinary-chat source metadata, addressed by the exact persisted message row.
 *
 * `messageId` must be the backend `chat_messages.message_id` — the route resolves
 * `(session_id, message_id)` together and a client-side UI id matches no row.
 * This endpoint answers with the metadata object directly rather than the
 * `{success, data}` envelope; `requestJson` returns such a body verbatim.
 */
export async function getChatMessageKnowledgeSourceMeta(
  sessionId: string,
  messageId: string,
  sourceRef: string,
): Promise<KnowledgeSourceMeta> {
  return requestJson<KnowledgeSourceMeta>(
    chatMessageKnowledgeSourcePath(sessionId, messageId, sourceRef, "meta"),
  );
}

export function getChatMessageKnowledgeSourceDownloadUrl(
  sessionId: string,
  messageId: string,
  sourceRef: string,
): string {
  return `${API_BASE}${chatMessageKnowledgeSourcePath(sessionId, messageId, sourceRef, "download")}`;
}

export async function downloadChatMessageKnowledgeSource(
  sessionId: string,
  messageId: string,
  sourceRef: string,
): Promise<void> {
  await downloadKnowledgeSourceFile(
    getChatMessageKnowledgeSourceDownloadUrl(sessionId, messageId, sourceRef),
  );
}

function generalRunKnowledgeSourcePath(
  runId: string,
  sourceRef: string,
  action: "meta" | "download",
): string {
  return `/general-tasks/${encodeURIComponent(runId)}`
    + `/knowledge-sources/${encodeURIComponent(sourceRef)}/${action}`;
}

export async function getGeneralRunKnowledgeSourceMeta(
  runId: string,
  sourceRef: string,
): Promise<KnowledgeSourceMeta> {
  return requestJson<KnowledgeSourceMeta>(
    generalRunKnowledgeSourcePath(runId, sourceRef, "meta"),
  );
}

export function getGeneralRunKnowledgeSourceDownloadUrl(runId: string, sourceRef: string): string {
  return `${API_BASE}${generalRunKnowledgeSourcePath(runId, sourceRef, "download")}`;
}

export async function downloadGeneralRunKnowledgeSource(
  runId: string,
  sourceRef: string,
): Promise<void> {
  await downloadKnowledgeSourceFile(getGeneralRunKnowledgeSourceDownloadUrl(runId, sourceRef));
}

function skillRunKnowledgeSourcePath(
  runId: string,
  sourceRef: string,
  action: "meta" | "download",
): string {
  return `/skill-runs/${encodeURIComponent(runId)}`
    + `/knowledge-sources/${encodeURIComponent(sourceRef)}/${action}`;
}

/** The unified `/skill-runs` mirror of the general-run endpoint above. */
export async function getSkillRunKnowledgeSourceMeta(
  runId: string,
  sourceRef: string,
): Promise<KnowledgeSourceMeta> {
  return requestJson<KnowledgeSourceMeta>(skillRunKnowledgeSourcePath(runId, sourceRef, "meta"));
}

export function getSkillRunKnowledgeSourceDownloadUrl(runId: string, sourceRef: string): string {
  return `${API_BASE}${skillRunKnowledgeSourcePath(runId, sourceRef, "download")}`;
}

export async function downloadSkillRunKnowledgeSource(
  runId: string,
  sourceRef: string,
): Promise<void> {
  await downloadKnowledgeSourceFile(getSkillRunKnowledgeSourceDownloadUrl(runId, sourceRef));
}

/**
 * Save the bytes of one already-authorized knowledge source URL.
 *
 * Same behaviour as `downloadReviewDocumentSource`, kept separate so the review
 * document-source path stays untouched. The filename comes from the response's
 * `Content-Disposition` only — never from a client-side guess.
 */
async function downloadKnowledgeSourceFile(url: string): Promise<void> {
  const response = await fetch(url, { headers: userHeaders(), cache: "no-store" });
  if (!response.ok) {
    let detail = "下载失败";
    try {
      const body = await response.json();
      detail = body?.data?.detail || body?.detail || detail;
    } catch {
      // ignore json parse errors for binary endpoints
    }
    throw new ApiRequestError(response.status, detail);
  }

  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") || "";
  let filename = "document";
  const starMatch = disposition.match(/filename\*=UTF-8''([^\s;]+)/i);
  if (starMatch) {
    filename = decodeURIComponent(starMatch[1]);
  } else {
    const basicMatch = disposition.match(/filename=\"?([^\";]+)\"?/);
    if (basicMatch) filename = basicMatch[1];
  }

  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(objectUrl);
}

export async function cancelSkillRun(
  runId: string,
): Promise<{ run_id: string; runner_scope: string; status: string; cancel_requested: boolean }> {
  return requestJson(`/skill-runs/${runId}/cancel`, {
    method: "POST",
  });
}

export async function cancelChatRun(
  runId: string,
): Promise<{ ok: true; run_id: string; changed: boolean }> {
  return requestJson(`/chat/runs/${runId}/cancel`, {
    method: "POST",
  });
}


export async function listSkills(filters?: {
  exclude_batch_wrappers?: boolean;
  record_version_ids?: string[];
  encounter_input?: boolean;
  category?: string;
  status?: string;
  keyword?: string;
  capability_type?: string;
  execution_profile?: string;
  visibility_scope?: string;
  tag?: string;
  sort_by?: "updated_at" | "created_at" | "name" | "category";
  sort_order?: "asc" | "desc";
  include_run_summary?: boolean;
  include_material_requirements?: boolean;
  active_published?: boolean;
  lifecycle_state?: "drift" | "replaced";
}): Promise<SkillItem[]> {
  return requestJson<SkillItem[]>(
    withQuery("/skills", {
      exclude_batch_wrappers: filters?.exclude_batch_wrappers ? "true" : undefined,
      encounter_input: filters?.encounter_input ? "true" : undefined,
      record_version_ids: filters?.record_version_ids?.join(","),
      category: filters?.category,
      status: filters?.status,
      keyword: filters?.keyword,
      capability_type: filters?.capability_type,
      execution_profile: filters?.execution_profile,
      visibility_scope: filters?.visibility_scope,
      tag: filters?.tag,
      sort_by: filters?.sort_by,
      sort_order: filters?.sort_order,
      include_run_summary: filters?.include_run_summary ? "true" : undefined,
      include_material_requirements: filters?.include_material_requirements ? "true" : undefined,
      active_published: filters?.active_published ? "true" : undefined,
      lifecycle_state: filters?.lifecycle_state,
    })
  );
}

// ─── Skill Lifecycle ──────────────────────────────────────────

export interface SkillLifecycleImpact {
  skill_id: string;
  status: string;
  replaced_by_skill_id?: string | null;
  replaced_at?: string | null;
  replacement_reason?: string | null;
  active_install_count: number;
  archived_install_count: number;
  historical_run_count: number;
  pinned_session_count: number;
  scheduled_task_count: number;
  listing_count: number;
  replacement_of_count: number;
  can_archive: boolean;
  can_restore: boolean;
  can_delete: boolean;
  delete_block_reasons: string[];
}

export async function getSkillLifecycleImpact(skillId: string): Promise<SkillLifecycleImpact> {
  return requestJson<SkillLifecycleImpact>(`/skills/${skillId}/lifecycle-impact`);
}

export async function archiveSkill(
  skillId: string,
  reason?: string,
  options?: { replaced_by_skill_id?: string; replacement_reason?: string },
): Promise<unknown> {
  return requestJson(`/skills/${skillId}/archive`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...userHeaders() },
    body: JSON.stringify({
      reason: reason || "",
      replaced_by_skill_id: options?.replaced_by_skill_id,
      replacement_reason: options?.replacement_reason,
    }),
  });
}

export async function restoreSkill(skillId: string): Promise<unknown> {
  return requestJson(`/skills/${skillId}/restore`, {
    method: "PATCH",
    headers: userHeaders(),
  });
}

export async function deleteSkill(
  skillId: string,
  opts?: { force?: boolean },
): Promise<unknown> {
  const path = opts?.force ? `/skills/${skillId}?force=true` : `/skills/${skillId}`;
  return requestJson(path, {
    method: "DELETE",
    headers: userHeaders(),
  });
}

/** Saved partial input only. Generation identities and owner are server-owned. */
export type AuthoringFormAssetRole = "input_sample" | "output_sample" | "template" | "reference" | "script" | "readme";
export type AuthoringFormState = "editing" | "generated" | "applied" | "published" | "archived";
export type AuthoringBundleAsset = {
  asset_ref: string; path: string; size_bytes: number; sha256: string; editable: boolean;
  source_kind: string; source_file_id?: string;
};
export type AuthoringBundleAssets = {
  schema_version: string; asset_revision: number; files: AuthoringBundleAsset[];
  prepared_asset_digest?: string; result_digest?: string; deleted_paths?: string[];
};
export type FormAssetOperation = {
  operation_id: string; action: "add" | "replace" | "delete"; file_id?: string | null;
  target_ref?: string | null; before_sha256?: string | null; confirmed?: boolean;
};
export type AuthoringFormCommonInput = {
  authoring_entry?: AuthoringEntry;
  name: string;
  purpose: string;
  input: string;
  checks: string;
  steps: string;
  output: string;
  basis: string;
  notes: string;
  assets: { file_id: string; role: AuthoringFormAssetRole }[];
  basis_file_ids: string[];
};
export type AuthoringRoute = 'material' | 'table' | 'encounter' | 'document' | 'batch' | 'workflow';
export type AuthoringEntry = {
  original_text: string;
  route: AuthoringRoute | null;
  suggestion?: (Omit<AuthoringFormTextDraft, 'sections' | 'batch_plan'> & {batch_plan?: BatchFlowSuggestion | null}) | null;
};
export type AbilityAuthoringFormInput = AuthoringFormCommonInput & {
  creation_intent?: {kind: 'checking' | 'writing' | 'clarify'};
  writing_section_requirements?: Record<string, string>;
  writing_section_source_priorities?: Record<string, string[]>;
  authoring_questions?: { schema_version: 'authoring_questions/v1' | 'authoring_questions/v2' | 'authoring_questions/v3'; original_requirement: string };
  decision?: DecisionRules | null;
  questions?: DecisionQuestion[];
  decision_confirmation?: { rules_hash: string; questions_hash: string; confirmed_by: string; confirmed_at: string } | null;
  decision_chapter_reviews?: Record<string, string>;
  mode?: "ability";
  processing?: "material" | "table" | "encounter" | "document";
  record_variant?: "general_record_check" | "medication_review";
  focus_scope_label?: string;
  table_columns?: SkillTableColumn[];
  asset_operations?: FormAssetOperation[];
  operation?: { connection_id: string; operation_id: string } | null;
  /** Whole prose of a skill the form did not build (e.g. imported); absent on ordinary forms. */
  body?: string;
  show_normal_items?: boolean;
  /** The result shape the author confirmed; absent on older forms. */
  batch_report?: { requirement: string };
  author_shape?: AuthorShapeValue;
  author_shape_confirmation?: { shape_hash: string; output_hash: string };
};
export type WorkflowAuthoringFormInput = AuthoringFormCommonInput & {
  mode: "workflow";
  cards: import("@/components/skill-studio/authoring/workflow-cards/workflow-card-types").WorkflowCards;
  batch_plan?: BatchFlowPlan | null;
};
export type BatchFlowSuggestion = { object_kind: 'table' | 'encounter'; grouping: 'row' | 'group' | 'unspecified'; child_query: string; summary_requirement: string; unsupported_reason: string };
export type BatchFlowPlan = BatchFlowSuggestion & { original_text: string; confirmed_original_text?: string | null;
  child_skill_id?: string | null; child_version_id?: string | null; confirmed: boolean };
export type BatchFlowOption = { skill_id: string; version_id: string; object_kind: 'table' | 'encounter'; name: string; version_label: string; description: string };
export const getBatchFlowOptions = () => requestJson<BatchFlowOption[]>('/general-authoring/batch-flow/options');
export type AuthoringFormInput = AbilityAuthoringFormInput | WorkflowAuthoringFormInput;
export type AuthoringFormSummary = {
  workspace_entry?: string | null;
  legacy_writing_read_only?: boolean;
  legacy_authoring_read_only?: boolean;
  entry_pending?: boolean;
  authoring_profile?:'b1_light/v1';
  questionnaire_progress?: {total:number;confirmed:number;pending?:number;stale?:number;resolved_count?:number;total_instances?:number};
  authoring_flow?: 'questions_v1';
  authoring_status?: 'complete' | 'incomplete' | 'stale';
  waiting_for_rule_package?: boolean;
  rule_package_wait_stale?: boolean;
  name?: string;
  mode?: "ability" | "workflow";
  processing?: AbilityAuthoringFormInput["processing"];
  form_draft_id: string;
  schema_version: "authoring_form_v1";
  revision: number;
  state: AuthoringFormState;
  created_at: string;
  updated_at: string;
};
export type AuthoringFormDraft = AuthoringFormSummary & { workspace?: AuthoringWorkspace; form: AuthoringFormInput; generation?: AuthoringFormPrepared;
  creation_notices?: { questionnaire_source_draft_id?: string; batch_summary_kept?: boolean; batch_summary_candidate?: string;
    retained_author_text?: { label: string; text: string }[] };
  creation_seed?: { entry: AuthoringEntry; sections: Record<AuthoringFormSectionKey, string> };
  writing_source_options?: {id: string; label: string}[];
  questionnaire?: AuthoringQuestionnaire;
  confirmed_body?: string;
  registered_items?: QuestionnaireItem[];
  registration_id_map?: Record<string,string>;
  retired_items?: {item: QuestionnaireItem; reason: string}[];
  confirmation_history?: Record<string, unknown>[];
  authoring_checkpoint?: AuthoringCheckpoint | null;
  authoring_checkpoints?: AuthoringCheckpoint[];
  reference_scope?: {current: {doc_id: string; file_id: string | null; status: string}[];
    added_file_ids: string[]; removed_file_ids: string[]; pending: boolean; baseline_version_id: string | null; baseline_changed?: boolean};
  decision_hash?: string | null; decision_confirmed?: boolean; decision_validation?: DecisionValidation;
  decision_chapters?: {id: string; content_hash: string; reviewed: boolean}[];
  workflow_return_contexts?: Record<string, WorkflowReturnContext>;
  /** The assistant's last look and the author's choices, kept beside the form (never part of it). */
  assist?: AuthoringAssist;
  last_applied_generation?: AuthoringFormPrepared; recovery_reason?: string;
  /** Set when the form edits a skill it did not build: only prose, files and basis change. */
  preserved_runtime?: { runtime_mode: "default" | "deep_agent"; reference_editable?: boolean;
    /** The kept version's own files, targetable by delete/replace on the first edit. */
    files?: (Pick<AuthoringBundleAsset, "asset_ref" | "path" | "sha256" | "size_bytes"> & Partial<AuthoringBundleAsset>)[] } };
export type AuthoringFormApplyResult = {
  skill_id: string; version_id: string; editor_kind?: string; editor_url: string;
  version_number?: number; created_at?: string;
  runtime_bridge?: {schema_version: 'authoring_runtime_bridge/v1'; state: 'generated_unpublished'; input_type: 'encounter';
    trial: {skill_id: string; version_id: string; endpoint: string; method: 'POST'; input_key: 'encounter'}};
  notices?: string[];
  document_batch_entry?: { skill_id: string; version_id: string; editor_kind?: string; editor_url: string };
};
export type ReferenceDataTool = "check_drug_interactions" | "read_drug_label";
export type AuthoringFormPrepared = {
  bundle_assets?: AuthoringBundleAssets;
  source_revision: number;
  source_hash?: string;
  assembler_version?: string;
  catalog_revision?: string;
  prepared_hash?: string;
  checks: Array<{ check_id: string; label: string; instruction: string; source_quote: string; no_concern_basis_roles?: string[]; no_concern_requires_tools?: ReferenceDataTool[];
    scope_id?: string; scope_text?: string; scope_mode?: "each" | "group"; requires?: string | null; tools?: string[] }>;
  platform_modules?: Array<{ name: string; label: string }>;
  checks_status?: "empty" | "organized" | "failed" | "deterministic";
  checks_error?: string | null;
  checks_review_hash?: string;
  issues: Array<{ code: string; field_keys: string[]; asset_id: string | null; message_template: string; owner_ref: string }
    | import("@/components/skill-studio/authoring/workflow-cards/workflow-card-types").WorkflowCardIssue>;
  workflow_cards?: WorkflowCardsSidecar;
  step_node_map?: WorkflowCardsSidecar["step_node_map"];
  projection?: import("@/components/skill-editor/workflow-mode/v2/workflow-v2-definition").WorkflowV2Definition;
  warnings?: import("@/components/skill-studio/authoring/workflow-cards/workflow-card-types").WorkflowCardIssue[];
  notices?: string[];
  preview?: { body: string; skill_md: string; bundle_files: Array<{ path: string; content: string }> };
  external_assets?: Array<{ file_id: string; role: AuthoringFormAssetRole; name: string; status: "library_only"; message: string }>;
  candidate?: Record<string, unknown> | null;
  apply_result?: AuthoringFormApplyResult | null;
  preview_run_id?: string | null;
};
export type PrepareAuthoringFormRequest = {
  expected_revision: number; retry_checks?: boolean; no_concern_reference_check_ids?: string[];
  no_concern_requires_tools?: Record<string, ReferenceDataTool[]>;
  scope_overrides?: Record<string, { scope_text: string; scope_mode: "each" | "group"; requires: string | null; tools: string[] }>;
};
export type GenerateAuthoringFormRequest = {
  expected_revision: number; prepared_hash: string; checks_review_hash: string; review_mode?: "organized" | "raw_only";
};
export function prepareAuthoringForm(formDraftId: string, payload: PrepareAuthoringFormRequest): Promise<AuthoringFormPrepared> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/prepare`, { method: "POST", body: JSON.stringify(payload) });
}
export function generateAuthoringForm(formDraftId: string, payload: GenerateAuthoringFormRequest): Promise<AuthoringFormApplyResult> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/generate`, { method: "POST", body: JSON.stringify(payload) });
}
/** Author choices only. Runtime routing, source structure and receipts remain server owned. */
export type BridgeCategory = 'no_concern' | 'issue' | 'manual_required';
export type BridgeColumn = {id: string; title: string; purpose: string; aspect_ids: string[]; document_types?: string[]};
export type BridgeReferenceRole = {aspect_id: string; file_id: string; role: 'standard' | 'supplement'};
export type BridgeReferenceScope = {proposal_hash: string; selected_ids: string[]; by_aspect?: Record<string,string[]>};
export type BridgeReferenceSuggestion = {id: string; reason: string; dependency: 'none'|'definition'|'exception'|'cross_reference'};
export type BridgeReferenceProposal = BridgeReferenceScope & {
  algorithm: string;
  status?: 'not_suggested'|'outdated'|'suggested';
  unreviewed_ids?: string[];
  aspects?: {aspect_id: string; file_ids?: string[]; suggested: BridgeReferenceSuggestion[]; possible: BridgeReferenceSuggestion[]; unreviewed_ids?: string[]}[];
  aspect_files?: Record<string,string[]>;
  manual_priority_ids?: Record<string,string[]>;
  entries: {id: string; file_id: string; document_id: string; document_name: string; title: string; pages: number[]; text: string; is_page_number?: boolean}[];
};
export type BridgeMaterialSelection = {proposal_hash: string; selected_ids: string[]};
export type BridgeMaterialAuthorSpan = {key: string; quote: string; text_hash: string};
export type BridgeMaterialGuideline = {id: string; document_name: string; title: string; pages: number[]};
export type BridgeMaterialDefinitionBasis = 'drug_label' | 'author_definition';
export type BridgeMaterialItem = {
  id: string; kind: 'classification'; title: string; definition: string; purpose?: 'target';
  author_spans: BridgeMaterialAuthorSpan[]; aspect_ids: string[]; aspect_labels: string[];
  source_ids: string[]; source_labels: string[]; guidelines: BridgeMaterialGuideline[];
  class_name?: string;
  definition_basis?: BridgeMaterialDefinitionBasis;
};
export type BridgeMaterialGap = {id: string; message: string; author_spans: BridgeMaterialAuthorSpan[]};
export type BridgeMaterialProposal = {
  status: 'not_suggested'|'suggested'|'outdated'; proposal_hash: string;
  items: BridgeMaterialItem[]; gaps: BridgeMaterialGap[];
};
export type BridgeManualMaterialItem = {
  kind: 'classification';
  class_name: string;
  definition_quote: {key: string; quote: string};
  aspect_ids: string[];
  source_ids: string[];
  guideline_ids: string[];
  purpose?: 'target';
  definition_basis?: BridgeMaterialDefinitionBasis;
};
export type BridgeManualTargetScope = {
  source_id: string;
  author_quote: string;
  field_values: Record<string,string[]>;
  target_class?: {class_name: string; author_quote: string};
};
export type BridgeTargetScopeProposal = {
  proposal_hash: string; status: 'suggested' | 'unsupported'; source_id: string | null;
  description: string; author_quote: string; unsupported_conditions: string[];
  target_class?: NonNullable<BridgeManualTargetScope['target_class']>;
};
export type BridgeScopeReceiptRef = {scope_key:string;hash:string;receipt_hash:string};
export type BridgeConfirmation = {
  checkpoint_id: string; capabilities_hash: string;
  target: {source_id: string | null; mode: 'author_scope' | 'exact_names' | 'all' | null; exact_names: string[]; sample_version_ids: string[]; scope_proposal_hash?: string; scope_receipt_refs?: Record<string,BridgeScopeReceiptRef>};
  background_source_ids: string[] | null; columns: BridgeColumn[] | null;
  background_mode?: 'all' | 'author_relevant';
  label_categories: Record<string, BridgeCategory>; reference_roles: BridgeReferenceRole[]; object_unit: 'source_row' | null;
  reference_scope?: BridgeReferenceScope;
  material_selection?: BridgeMaterialSelection;
};
export type BridgeGeneration = {
  generation_key: string; source_revision: number; checkpoint_id: string; checkpoint_hash: string;
  prepared_hash: string | null; apply_result: AuthoringFormApplyResult | null; failed: boolean; current: boolean;
  created_at: string | null; version_number: number | null; confirmation: BridgeConfirmation | null;
  preview_run_id: string | null; preview_run_ids: string[];
  summary: {target_label: string | null; mode: 'author_scope' | 'exact_names' | 'all' | null; exact_names: string[]; target_description?: string;
    background_labels: (string | null)[]; background_mode?: 'all' | 'author_relevant'; columns: BridgeColumn[]; labels: Record<string, BridgeCategory>;
    reference_clauses?: {document_name: string; title: string; pages: number[]}[];
    material_items?: BridgeMaterialItem[]};
};
export type BridgeSample = {encounter_id: string; version_id: string; label: string};
export type AuthoringBridge = {
  source_revision: number; bridge_revision: number; checkpoint_id: string; confirmation_current: boolean;
  confirmation: BridgeConfirmation | null; suggestions: BridgeConfirmation;
  aspects: {id: string; label: string}[]; labels: {id: string; word: string; meaning: string}[];
  reference_questions: {aspect_id: string; aspect_label: string; file_id: string; name: string; authored_usage: string}[];
  object_requirement: {range: string; unit: string; note: string}; records_requirement: {facts: string; limit: string};
  sources: {id: string; label: string; unit_label: string; target_supported: boolean; background_supported?: boolean; source_kind?: 'pdf'}[];
  narrative_scope: {document_types: string[]; pdf_document_types?: string[]} | null;
  categories: Record<BridgeCategory, string>; generation: BridgeGeneration | null; generations: BridgeGeneration[];
  samples: BridgeSample[]; selected_name_samples: Readonly<Record<string, readonly string[]>>;
  stale_reason?: string; sample_unavailable?: boolean;
  target_scope_proposal?: BridgeTargetScopeProposal;
  target_manual_options?: {id: string; label: string; fields: Record<string,{label: string; known_values: string[]}>; classification_supported: boolean}[];
  target_source_preference?: string | null;
  reference_scope_proposal?: BridgeReferenceProposal;
  reference_scope_unavailable?: boolean;
  material_proposal?: BridgeMaterialProposal;
  material_manual_segments?: {key: string; text: string; aspect_ids: string[]}[];
  material_manual_source_ids?: string[];
  material_has_reference_bindings?: boolean;
};
export type SaveAuthoringBridgeRequest = {
  expected_revision: number; expected_bridge_revision: number; request_id: string; confirmation: BridgeConfirmation;
  source_id?: string | null;
};
export type BridgeCandidates = {
  source_revision: number; source_id: string; version_id: string; identity: unknown;
  items: {name: string; count: number}[]; total: number; page: number; page_size: number; unknown_rows: number;
  sample: BridgeSample | null;
};
export type BridgePreview = {
  scope_receipt_ref?: BridgeScopeReceiptRef & {version_id:string}; bridge_revision?: number;
  sample_suggestion_failed?: boolean;
  source_revision: number; identity: unknown; object_count: number; check_count: number; item_count: number;
  background_count: number; unknown_count: number; candidate_count: number; included_count: number; excluded_count: number;
  selection_samples: {object_id: string; name: string; status: 'included' | 'excluded' | 'unknown'; reason: string; fields: Record<string,unknown>; sources: BridgePreview['objects'][number]['sources']}[];
  sample: BridgeSample | null;
  objects: {object_id: string; name: string; sources: {page_no: number | null; unit_id: string; char_start: number; char_end: number;
    locator?: SnapshotLocator; detail_id?: string; source_date?: string | null; citation_eligible: boolean}[]; issues: unknown[]; background_count?: number}[];
};
export function getAuthoringBridgeAvailability(): Promise<{ available: boolean; reason?: string }> {
  return requestJson('/general-authoring/forms/bridge-availability', { cache: 'no-store' });
}

export function getAuthoringBridge(formDraftId: string, sourceId?: string): Promise<AuthoringBridge> {
  return requestJson(withQuery(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge`, {source_id: sourceId}));
}
export function saveAuthoringBridge(formDraftId: string, payload: SaveAuthoringBridgeRequest): Promise<AuthoringBridge> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge`, {method: 'PUT', body: JSON.stringify(payload)});
}
export type StartBridgeGenerationRequest = {expected_revision: number; expected_bridge_revision: number};
export type BridgeGenerationStatus = {source_revision?: number} & (
  | {status: 'queued' | 'running'; phase?: 'preparing' | 'saving'}
  | {status: 'succeeded'; apply_result: AuthoringFormApplyResult}
  | {status: 'failed'; error_code?: string; message?: string});
export function getAuthoringBridgeGeneration(formDraftId: string): Promise<BridgeGenerationStatus | null> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge/generation`, {cache: 'no-store'});
}
export function startAuthoringBridgeGeneration(formDraftId: string, payload: StartBridgeGenerationRequest): Promise<BridgeGenerationStatus> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge/generation`, {method: 'POST', body: JSON.stringify(payload)});
}
export type SuggestAuthoringBridgeTargetRequest = {
  expected_revision: number; expected_bridge_revision: number; request_id: string;
  source_id?: string;
  manual_scope?: BridgeManualTargetScope;
};
export function suggestAuthoringBridgeTarget(formDraftId: string, payload: SuggestAuthoringBridgeTargetRequest): Promise<AuthoringBridge> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge/target-suggestions`,{method:'POST',body:JSON.stringify(payload)});
}
export function suggestAuthoringBridgeReferences(formDraftId: string, payload: {expected_revision:number;expected_bridge_revision:number;request_id:string}): Promise<AuthoringBridge> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge/reference-suggestions`,{method:'POST',body:JSON.stringify(payload)});
}
export type SuggestAuthoringBridgeMaterialsRequest = {
  expected_revision: number; expected_bridge_revision: number; request_id: string; confirmation: BridgeConfirmation;
  manual_item?: BridgeManualMaterialItem;
};
export function suggestAuthoringBridgeMaterials(formDraftId: string, payload: SuggestAuthoringBridgeMaterialsRequest): Promise<AuthoringBridge> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge/material-suggestions`,{method:'POST',body:JSON.stringify(payload)});
}
export function listAuthoringBridgeCandidates(formDraftId: string, query: {
  source_id: string; version_id: string; search?: string; page?: number; page_size?: number;
}): Promise<BridgeCandidates> {
  return requestJson(withQuery(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge/candidates`, query));
}
export function previewAuthoringBridge(formDraftId: string, payload: {expected_revision: number; confirmation: BridgeConfirmation; sample_version_id?: string}): Promise<BridgePreview> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/bridge/preview`, {method: 'POST', body: JSON.stringify(payload)});
}
export type AuthoringFormList = { items: AuthoringFormSummary[]; total: number; page: number; page_size: number };
export type CreateAuthoringFormRequest = { create_request_id: string; form?: Partial<AuthoringFormInput>; authoring_flow?: 'questions_v1' };
export type UpdateAuthoringFormRequest = { expected_revision: number; form: AuthoringFormInput; preview_run_id?: string;
  request_id?: string; questionnaire_edits?: QuestionnaireEdit[] };

export type QuestionnaireItem = {id: string; kind: 'aspect' | 'field' | 'scenario' | 'condition' | 'source' | 'relationship' | 'calculation' | 'representation' | 'expression' | 'rule' | 'parameter' | 'dispute' | 'inventory';
  label: string; roles?: ('time' | 'summary')[]; aspect_ids: string[]; scenario_ids: string[]; field_ids: string[]; related_ids: string[]};
export type QuestionSource = {kind: 'author_text' | 'source_text' | 'assistant_suggestion'; fragment: string; original_text: string;
  origin_candidate_id?: string | null; file_id?: string | null; document_id?: string | null; parse_run_id?: string | null;
  document_ir_hash?: string | null; item_id?: string | null; item_hash?: string | null; context_item_ids?: string[];
  context_hash?: string | null; context_checked?: boolean; applicability?: string};
export type QuestionAnswer = {text: string; requested_disposition: 'author' | 'source' | 'not_applicable' | 'reference' | 'pending';
  scope: string; premise: string; reason: string; impact: string; pending_reason: string; responsibility: string;
  empty_inventory_reason?: string;
  labels: string[]; sources: QuestionSource[]; reference_question_id?: string | null; dependency_question_ids: string[]};
export type AuthoringQuestion = {question_id: string; template_id: string; prompt: string; fingerprint: string; bindings: string[];
  family_id?: string; resolution_ref?: string | null; resolution_kind?: 'direct' | 'shared' | 'not_applicable' | 'unresolved'; decision_ref?: string | null; scope_ready?: boolean;
  dependencies_complete?: boolean; dependency_decision_ids?: string[];
  impact_cases?: SharedQuestionDecisionInput['impact_cases'];
  status: 'open' | 'draft' | 'pending' | 'stale' | 'confirmed_author' | 'confirmed_source' | 'confirmed_not_applicable';
  destination: 'body_section' | 'output_shape' | 'authoring_only' | 'explicit_reference'; unexpanded: boolean;
  answer: QuestionAnswer; source_unavailable?: boolean; readback: string; candidate_text: string;
  answer_hash: string; readback_hash: string; source_hash: string; target_before_hash: string;
  target_binding: {section: string; anchor: string; current_hash: string}; affected_question_ids: string[];
  confirmation?: {adopted_text: string} | null};
export type AuthoringQuestionnaire = {questions: AuthoringQuestion[]; total: number; unresolved_count: number; resolved_count: number;
  authoring_profile?: 'b1_light/v1'; core_complete?: boolean; light_material?:string; optional_shape_valid?:boolean; record_core_defaults?:boolean;
  core_questions?: import('./authoring-light').CoreQuestion[]; supplements?: import('./authoring-light').SupplementQuestion[];
  reference_options?: import('./authoring-light').MethodReference[]; metadata_errors?:string[];
  upgrade_notices?: string[];
  advanced_readback?:{id:string;title:string;text:string;scope:string[]}[];
  advanced_total?:number;advanced_unresolved_count?:number;core_confirmation_count?:number;
  template_responsibilities?:Record<string,'P'|'B'|'M'>;
  general_policy_binding?:{version:string;notice:string;text:string;aspect_ids:string[];topics:Record<string,string>};
  groups?: QuestionGroup[]; shared_decisions?: Record<string, SharedQuestionDecision>; registration_scopes?: Record<string, RegistrationScope>;
  table_progress?: {total: number; confirmed: number; pending: number; stale: number}; confirmation_count?: number; independent_answer_count?: number;
  legacy_confirmation_receipt_count?:number;
  unresolved_question_ids: string[]; requirements_complete: boolean; output_confirmation_required?: boolean; shape_valid: boolean; readback_hash: string;
  body_hash: string; sections: Record<string, string>};
export type AuthoringCheckpoint = {checkpoint_id: string; source_revision: number; created_at: string; valid: boolean;
  body?: Record<string, string>;
  core_rules?: {key: import('./authoring-light').CoreKey; core_answer: import('./authoring-light').CoreAnswer; effective_answer?: import('./authoring-light').CoreAnswer}[];
  reference_bindings?: Record<string, unknown>[];
};
export type RegistrationScope = {state: 'unresolved' | 'selected' | 'not_applicable'; reason: string; impact: string};
export type SharedQuestionDecisionInput = {decision_id: string; template_id: string; answer: QuestionAnswer;
  dependency_decision_ids: string[]; dependencies_complete: boolean; empty_inventory_kinds: QuestionnaireItem['kind'][];
  impact_cases: {gap_types:('missing'|'unread'|'unreadable'|'conflict'|'invalid'|'ambiguous')[];fragment:string}[]};
export type SharedQuestionDecision = SharedQuestionDecisionInput & {content_revision: number;source_unavailable?:boolean};
export type QuestionGroupMember = {question_id: string; decision_id: string; replaces_resolution_ref: string | null; replace_independent: boolean};
export type QuestionGroupDraft = {group_id: string; family_id: string; members: QuestionGroupMember[]};
export type QuestionCoverageRow = {label: string; category: string; status: string;
  cells: {template_id: string; decision_id: string | null; selected: boolean; pairs: {question_id: string; bindings: string[]; labels: string[]}[]}[]};
export type QuestionGroup = {group_id: string; family_id: string; group: string; title: string; template_ids: string[]; template_prompts: Record<string,string>;
  draft: QuestionGroupDraft; decisions: SharedQuestionDecision[]; members: {question_id: string; decision_id: string;forced_dependencies?:Record<string,string|null>}[];
  unconfirmed_dependency_question_ids?:string[];
  exceptions: {question_id: string; current_resolution_ref: string | null; status: string; remains_pending_or_separate: boolean}[];
  coverage_rows: QuestionCoverageRow[]; source_contexts: Record<string,{id: string; text: string; page_no: number | null}[]>;
  source_context_by_binding: Record<string,{id:string;text:string;page_no:number|null}[]>;
  body_changes: {decision_id:string;before:string[];after:string;destinations:string[]}[];
  registration_snapshot: {item:QuestionnaireItem;scope:RegistrationScope|null}[];
  related_decision_refs: {decision_id:string;content_revision:number;template_id:string}[];
  total: number; resolved_count: number; stale_count: number; unresolved_count: number; status: string; can_confirm: boolean; source_unavailable?: boolean;
  group_members_hash: string; group_readback_hash: string; decision_bundle_hash: string; targets_before_hash: string;
  displayed_coverage_hash: string; source_context_attestations: Record<string,string>};
export type ConfirmQuestionGroupRequest = {expected_revision: number; request_id: string; family_id: string;
  group_members_hash: string; group_readback_hash: string; decision_bundle_hash: string; targets_before_hash: string;
  displayed_coverage_hash: string; acknowledges_displayed_scope: true; source_context_attestations: Record<string,string>};
export type QuestionnaireEdit = {action: 'add_item' | 'rename_item' | 'request_remove' | 'answer' | 'add_question' | 'source_ambiguity' | 'requirement' |
  'upgrade_groups' | 'register_items' | 'set_item_scope' | 'save_group' | 'request_item_update' |
  'upgrade_light' | 'core_answer' | 'supplement' | 'light_material';
  core_answer?:import('./authoring-light').CoreAnswer;topic?:import('./authoring-light').Topic;
  registration_rows?: (QuestionnaireItem & {scope: RegistrationScope})[]; registration_scope?: RegistrationScope;
  registration_row?: QuestionnaireItem & {scope: RegistrationScope}; impact_cases?: SharedQuestionDecisionInput['impact_cases'];
  group?: QuestionGroupDraft; decisions?: SharedQuestionDecisionInput[]; dependencies_complete?: boolean; dependency_decision_ids?: string[];
  item_id?: string; kind?: QuestionnaireItem['kind']; label?: string; roles?: ('time' | 'summary')[]; aspect_ids?: string[]; scenario_ids?: string[];
  field_ids?: string[]; related_ids?: string[]; question_id?: string; answer?: QuestionAnswer; text?: string; reason?: string};
export type ConfirmQuestionRequest = {expected_revision: number; request_id: string;
  disposition: QuestionAnswer['requested_disposition'] | 'scope_change'; answer_hash: string; readback_hash: string;
  source_hash: string; target_before_hash: string};
export function confirmAuthoringQuestion(id: string, questionId: string, payload: ConfirmQuestionRequest): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, `questions/${encodeURIComponent(questionId)}/confirm`), {method: 'POST', body: JSON.stringify(payload)});
}
export function confirmAuthoringQuestionGroup(id: string, groupId: string, payload: ConfirmQuestionGroupRequest): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, `question-groups/${encodeURIComponent(groupId)}/confirm`), {method: 'POST', body: JSON.stringify(payload)});
}
export function completeAuthoringQuestionnaire(id: string, payload: {expected_revision: number; request_id: string; readback_hash: string}): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, 'complete'), {method: 'POST', body: JSON.stringify(payload)});
}

export type WorkspaceMaterial = { adapter_key: string; material_id: string; material_revision: string; source_revision?: string | null; source_kind?: string };
export type WorkspaceSections = { key?: string | null; title: string; source_quotes: string[]; priority_sources?: string[] }[];
export type WorkspaceTarget = { version_id: string; run_id: string };
export type WorkspaceAttempt = { request_key: string; purpose: string; skill_id: string | null;
  version_id: string | null; run_id: string; status: string; active: boolean; expected_workspace_revision: number;
  base_run_id?: string | null; impact_digest?: string; reserved?: boolean; complete?: boolean; review_eligible?: boolean; can_revise?: boolean;
  reference_file_ids?: string[]; shape?: Record<string, unknown> };
type WritingReaderPart = { text: string; reason?: string; source_ids?: string[] };
export type WorkspaceResultUnit = { run_id: string; unit_id: string; unit_digest: string; text: string; source_ids: string[];
  reader_parts?: unknown };
export type AuthoringWorkspace = {
  adapter_key: string | null; workspace_revision: number; shape: Record<string, unknown> | null;
  pending_input_file_ids?: string[];
  identification?: { question: string; key?: string; source_quotes?: string[]; entry_hint?: string | null };
  adapter_view?: unknown;
  materials: Partial<Record<"primary" | "secondary", WorkspaceMaterial | null>>;
  current: WorkspaceTarget | null; review_target: WorkspaceTarget | null; review_eligible: boolean;
  current_published?: boolean; current_previously_published?: boolean;
  writes_enabled?: boolean;
  attempts: WorkspaceAttempt[];
  views: Record<string, { units: WorkspaceResultUnit[]; result_digest: string }>;
  feedback: Record<string, WorkspaceFeedback>;
  comparison?: { before_run_id: string; after_run_id: string;
    groups: { key: string; rows: { before: string[]; after: string[]; changed: boolean }[] }[] } | null;
};
export type WorkspaceMark = {
  mark_id: string; run_id: string; unit_id: string | null; unit_digest: string; text: string;
};
export type WorkspaceChange = {
  mark_id: string; before?: string; after?: string; self_before?: string; self_text?: string;
  choice?: "apply" | "skip" | "self" | null;
  disposition?: "edit" | "reference" | "material" | "clarify"; evidence?: string; question?: string; answer?: string;
};
export type WorkspaceReferenceDelta = { add_file_ids: string[]; remove_file_ids: string[] };
export type WorkspaceFeedback = {
  unavailable?: boolean; marks?: WorkspaceMark[]; changes?: WorkspaceChange[]; reference_delta?: WorkspaceReferenceDelta;
  stale_mark_ids?: string[];
  diagnoses?: {logical_call_id: string; base_version_id: string; mark_ids: string[]; raw_response: {choices: unknown[]} | null}[];
};
export type WorkspaceUpdate = Pick<Partial<AuthoringWorkspace>, "shape" | "materials" | "pending_input_file_ids"> & {
  expected_workspace_revision: number; form?: AbilityAuthoringFormInput;
  marks?: WorkspaceMark[]; choices?: Pick<WorkspaceChange, "mark_id" | "choice" | "before" | "self_text" | "answer">[];
  feedback_run_id?: string; reference_delta?: WorkspaceReferenceDelta; review_run_id?: string; cancel_reserved_key?: string;
};
export type WorkspaceRun = {
  request_key: string; expected_workspace_revision: number; purpose: "initial" | "revision" | "material" | "secondary" | "repeat";
  base_version_id?: string; base_run_id?: string; expected_impact_digest?: string;
};

export type WorkspaceActionRequest = { action: string; request_id: string; expected_workspace_revision: number;
  base?: WorkspaceTarget; payload: Record<string, unknown> };

export function createAuthoringWorkspace(create_request_id: string, adapter_key: string | null, form: AbilityAuthoringFormInput) {
  return requestJson<AuthoringFormDraft>("/general-authoring/forms/workspaces", {
    method: "POST", body: JSON.stringify({ create_request_id, adapter_key, form }),
  });
}
export function runAuthoringWorkspaceAction<T = unknown>(id: string, request: WorkspaceActionRequest) {
  return requestJson<{draft: AuthoringFormDraft; result: T | null}>(formPath(id, "workspace/actions"), {
    method: "POST", body: JSON.stringify(request),
  });
}
export function updateAuthoringWorkspace(id: string, payload: WorkspaceUpdate) {
  return requestJson<AuthoringFormDraft>(`/general-authoring/forms/${encodeURIComponent(id)}/workspace`, {
    method: "PUT", body: JSON.stringify(payload),
  });
}
export function diagnoseAuthoringWorkspace(id: string, payload: { expected_workspace_revision: number; run_id: string; mark_ids: string[] }) {
  return requestJson<AuthoringFormDraft>(`/general-authoring/forms/${encodeURIComponent(id)}/trial-diagnose`, {
    method: "POST", body: JSON.stringify(payload),
  });
}
export async function startAuthoringWorkspaceRun(id: string, payload: WorkspaceRun) {
  const response = await fetch(`${API_BASE}/general-authoring/forms/${encodeURIComponent(id)}/workspace/runs`, {
    method: "POST", headers: { ...userHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    if (response.status === 401) handleUnauthorized();
    const raw = getApiErrorInfo(await response.json().catch(() => null));
    throw new ApiRequestError(response.status, raw.detail || "试跑未启动", raw.error_code, raw.detail, raw.raw_detail);
  }
  return response;
}

export function createAuthoringForm(payload: CreateAuthoringFormRequest): Promise<AuthoringFormDraft> {
  return requestJson("/general-authoring/forms", { method: "POST", body: JSON.stringify(payload) });
}
export function listAuthoringForms(params: { page?: number; page_size?: number } = {}): Promise<AuthoringFormList> {
  return requestJson(withQuery("/general-authoring/forms", params), { cache: "no-store" });
}
export function getAuthoringForm(formDraftId: string): Promise<AuthoringFormDraft> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}`, { cache: "no-store" });
}
export function adoptRecordQuestionnaire(formDraftId: string, expectedRevision: number): Promise<AuthoringFormDraft> {
  return requestJson(formPath(formDraftId, 'record-questionnaire'), {
    method: 'POST', body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}
export function switchAuthoringCreationRoute(formDraftId: string, expectedRevision: number, route: "single" | "batch"): Promise<AuthoringFormDraft> {
  return requestJson(formPath(formDraftId, "creation-route"), {
    method: "POST", body: JSON.stringify({ expected_revision: expectedRevision, route }),
  });
}
export function reopenAuthoringForm(payload: { skill_id: string; version_id: string; create_request_id: string }): Promise<AuthoringFormDraft> {
  return requestJson('/general-authoring/forms/reopen', { method: 'POST', body: JSON.stringify(payload) });
}
/** "Describe first" suggestion: the author's own words split into sections; no form is written. */
export type AuthoringFormTextDraft = {
  task_intent?: {kind: 'checking' | 'writing' | 'clarify'; source_quotes: string[]; clarification_question: string};
  writing_sections?: {title: string; requirement: string; source_quotes: string[]; priority_sources?: string[]}[];
  material_input?: {source?: 'selected' | 'per_run' | 'undecided'; source_quote?: string;
    granularity?: 'parts_then_merge' | 'whole' | 'undecided'; granularity_quote?: string};
  batch_plan?: BatchFlowSuggestion;
  processing: "material" | "table" | "encounter" | "document"; multi_step: boolean; name: string;
  sections: Record<"purpose" | "input" | "checks" | "steps" | "output" | "basis" | "notes", string>;
  empty_sections: string[]; fallback: boolean;
  /** Why everything went into purpose: spans could not be located, or the model gave no usable result. */
  fallback_reason: "quote_unlocated" | "model_failed" | null;
};
export function draftAuthoringFormFromText(text: string): Promise<AuthoringFormTextDraft> {
  return requestJson('/general-authoring/forms/draft-from-text', { method: 'POST', body: JSON.stringify({ text }) });
}
/** Editable suggestions only; persisted and confirmed through the existing questionnaire actions. */
export type AuthoringLightDraft = {
  original_text: string; name: string; answers: import('@/lib/authoring-light').CoreAnswer[];
  sources: Partial<Record<import('@/lib/authoring-light').CoreKey,string>>;
  missing: Record<import('@/lib/authoring-light').CoreKey,{field:string;message:string}[]>; fallback: boolean;
};
export function draftAuthoringLightFromText(text:string,suggestStandardSources=false):Promise<AuthoringLightDraft> {
  return requestJson('/general-authoring/forms/light-draft-from-text',{method:'POST',
    body:JSON.stringify(suggestStandardSources?{text,suggest_standard_sources:true}:{text})});
}
// The creation assistant (backend authoring_assist_service): advice on the saved form, never a write.
export type ReviewWritten = { status: string; quote: string; verified: boolean };
/** A change the author can take as shown: the platform checked that `find` occurs exactly once in that section. */
export type ReviewEdit = { section: AuthoringFormSectionKey; op: "replace" | "append"; find: string; text: string };
export type ReviewIssue = { id: string; key: string; kind: string; quote: string; quote2?: string; problem: string; suggestion: string;
  edit?: ReviewEdit | null; skip_effect?: string };
export type ReviewQuestion = { id: string; key: string; gap: string; section: AuthoringFormSectionKey; question: string; why: string; suggestion: string;
  edit?: ReviewEdit | null; skip_effect?: string };
export type AssistChoice = "apply" | "self" | "skip";
export type TrialFeedbackKind = "not_a_problem" | "missed" | "conclusion" | "shape";
export type TrialRun = { run_id: string; label: string; input: Record<string, unknown>; verdict: "right" | "wrong" | null;
  annotations?: DecisionItemFeedback[]; reviewed_at?: string | null; rules_hash?: string; stale?: boolean;
  feedback?: { kind: TrialFeedbackKind; text: string } | null; diagnosis?: { cause: string; evidence: string } | null };
export type TrialRound = { version_id: string; at?: string; change?: string; runs: TrialRun[] };
export type AuthoringAssist = {
  decision_package_wait?: { revision: number; at: string; stale: boolean; downloaded?: boolean };
  decision_package?: { revision: number; imported_at: string; metadata: unknown };
  decision_edited_ids?: string[];
  review?: { revision: number; at: string; result: RequirementReview };
  choices?: Record<string, { choice: AssistChoice; at: string; revision: number }>;
  understanding?: { hash: string; at: string; revision: number };
  shape_proposal?: { revision: number; at: string; result: ShapeProposal };
  trial_rounds?: TrialRound[];
};
export type ReviewDocument = { name: string; status: "matched" | "not_ready" | "ambiguous" | "missing";
  candidates: { file_id: string; name: string; searchable: boolean; selected: boolean }[] };
export type RequirementReview = { status: "done" | "failed"; reason?: string; elapsed_s: number; revision: number;
  job?: { what: string; object: string }; split?: { needed: boolean; parts: string[] };
  written?: Record<string, ReviewWritten>; issues?: ReviewIssue[]; questions?: ReviewQuestion[]; documents?: ReviewDocument[] };
export type ShapeProposal = { status: "done" | "failed"; reason?: string; elapsed_s: number; revision: number;
  batch_report_requirement?: string; shape?: AuthorShapeValue; suggestions?: string[]; notes?: string[];
  /** One example value per item key, for the preview only. */
  examples?: Record<string, string>; assist?: AuthoringAssist };
export type AuthoringFormSectionKey = "purpose" | "input" | "checks" | "steps" | "output" | "basis" | "notes";
const formPath = (formDraftId: string, rest: string) => `/general-authoring/forms/${encodeURIComponent(formDraftId)}/${rest}`;

export type DecisionOperand = { ref: string } | { literal: string | number | boolean | string[] | number[] };
export type DecisionCondition = { all: DecisionCondition[] } | { any: DecisionCondition[] } | { not: DecisionCondition }
  | { state_is: string; status: DecisionFact['status'] }
  | { op: 'eq' | 'ne' | 'lt' | 'lte' | 'gt' | 'gte' | 'in'; left: DecisionOperand; right: DecisionOperand };
export type DecisionBasis = { quote?: string; author_text?: string };
export type DecisionOption = { id: string; label: string; value?: string | number | boolean | null; group?: string; basis?: DecisionBasis };
export type DecisionMissing = { action: 'unknown' | 'use_value'; statuses?: ('absent' | 'incomplete')[];
  value?: string | number | boolean | unknown[]; basis?: DecisionBasis };
/** Optional fields follow the PR1 discriminated schemas; API writes validate the exact schema. */
export type DecisionNode = { id: string; label: string; group?: string; basis?: DecisionBasis;
  instruction?: string; type?: 'choice' | 'boolean' | 'number' | 'datetime' | 'events' | 'text';
  max_length?: number; ui_section?: 'evaluation' | 'costs';
  source?: 'material' | 'user_field'; binding?: string; evidence?: 'required' | 'user_value';
  options?: DecisionOption[]; domain?: { min?: number; max?: number; integer?: boolean };
  meaning?: string; precision?: 'day' | 'hour' | 'minute' | 'second'; missing?: DecisionMissing;
  unit?: string; items?: DecisionNode[]; rows?: DecisionNode[]; when?: DecisionCondition;
  value?: number | {ref: string}; result?: string; category?: string; each?: string; reason?: string;
  op?: 'select' | 'sum' | 'elapsed' | 'count' | 'ratio'; mode?: 'disjoint' | 'first_match';
  terms?: { ref?: string; literal?: number; weight?: number }[]; init?: number; min?: number; max?: number;
  numerator?: DecisionOperand; denominator?: DecisionOperand; scale?: number; round?: number;
  from?: DecisionOperand; to?: DecisionOperand; of?: string; refs?: string[]; where?: DecisionCondition };
export type DecisionRules = { schema_version: 'decision/v1'; title: string; inputs: DecisionNode[];
  calculations: DecisionNode[]; checks: DecisionNode[]; manual: DecisionNode[];
  conclusion: { label: string; options: DecisionOption[]; mode: 'disjoint' | 'first_match'; rows: DecisionNode[]; unmatched: 'manual' } };
export type DecisionQuestion = { id: string; topic?: string | null; related_rule_ids?: string[]; kind?: 'business' | 'missing' | 'format'; rule_id?: string | null; path?: string | null; question: string; quote: string;
  options: string[]; status: 'open' | 'answered' | 'skipped'; answer?: string | null };
export type DecisionIssue = { code: string; id: string; path: string; message: string; row_ids?: string[]; witness?: Record<string, unknown> };
export type DecisionValidation = { valid: boolean; errors: DecisionIssue[]; hints: DecisionIssue[] };
export type DecisionFact = { status: 'value' | 'absent' | 'incomplete' | 'unreadable' | 'conflict'; value?: unknown; sources?: unknown[] };
export type DecisionCalculation = { conclusion: { id: string; label: string; reasons: string[] }; explanation: string;
  scores: { label: string; value: number | null | unknown[] }[] };
export type DecisionPublishGate = { ready: boolean; items: { code: string; passed: boolean; message: string; blocking?: boolean }[]; mismatched_example_ids?: string[] };
export function importDecisionPackage(id: string, revision: number, rulePackage: Record<string, unknown>, confirmedReplace = false): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, 'decision/import'), { method: 'POST', body: JSON.stringify({ expected_revision: revision, package: rulePackage, confirmed_replace: confirmedReplace }) });
}
export function waitForDecisionPackage(id: string, revision: number): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, 'decision/wait'), { method: 'POST', body: JSON.stringify({ expected_revision: revision }) });
}
export function setDecisionQuestionAnswer(id: string, revision: number, questionId: string, answer: string): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, `decision/questions/${encodeURIComponent(questionId)}`), { method: 'PUT', body: JSON.stringify({ expected_revision: revision, status: 'answered', answer }) });
}
export function skipDecisionQuestion(id: string, revision: number, questionId: string): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, `decision/questions/${encodeURIComponent(questionId)}`), { method: 'PUT', body: JSON.stringify({ expected_revision: revision, status: 'skipped' }) });
}
export function saveDecisionRules(id: string, revision: number, decision: DecisionRules, questions: DecisionQuestion[]): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, 'decision'), { method: 'PUT', body: JSON.stringify({ expected_revision: revision, decision, questions }) });
}
export function confirmDecisionRules(id: string, revision: number, rulesHash: string): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, 'decision/confirm'), { method: 'POST', body: JSON.stringify({ expected_revision: revision, rules_hash: rulesHash }) });
}
export function reviewDecisionChapter(id: string, revision: number, chapterId: string, contentHash: string, reviewed: boolean): Promise<AuthoringFormDraft> {
  return requestJson(formPath(id, 'decision/chapter-review'), { method: 'PUT', body: JSON.stringify({ expected_revision: revision, chapter_id: chapterId, content_hash: contentHash, reviewed }) });
}
export function calculateDecisionRules(id: string, revision: number, decision: DecisionRules, facts: Record<string, DecisionFact>): Promise<DecisionCalculation> {
  return requestJson(formPath(id, 'decision/calculate'), { method: 'POST', body: JSON.stringify({ expected_revision: revision, decision, facts }) });
}
export function getDecisionPublishGate(skillId: string, versionId: string): Promise<DecisionPublishGate> {
  return requestJson(`/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/decision/publish-gate`, { cache: 'no-store' });
}
/** reviewAt names the look the choice answers; a newer look in between refuses it. */
export function setAssistChoice(formDraftId: string, key: string, choice: AssistChoice | null, reviewAt: string, expectedRevision: number): Promise<{ assist: AuthoringAssist }> {
  return requestJson(formPath(formDraftId, 'assist/choice'), { method: 'PUT', body: JSON.stringify({ key, choice, review_at: reviewAt, expected_revision: expectedRevision }) });
}
export function saveAuthoringAssistEdit(formDraftId: string, key: string, choice: "apply" | null,
  reviewAt: string, expectedRevision: number, text?: string): Promise<{ draft: AuthoringFormDraft; assist: AuthoringAssist }> {
  return requestJson(formPath(formDraftId, 'assist/choice'), { method: 'PUT',
    body: JSON.stringify({ key, choice, review_at: reviewAt, expected_revision: expectedRevision, text, ...(choice === null ? { revert_text: true } : {}) }) });
}
/** The platform records its own checklist hash for this revision as what the author confirmed. */
export function confirmAssistUnderstanding(formDraftId: string, expectedRevision: number): Promise<{ assist: AuthoringAssist }> {
  return requestJson(formPath(formDraftId, 'assist/understanding'), { method: 'PUT', body: JSON.stringify({ expected_revision: expectedRevision }) });
}
export function saveTrialRounds(formDraftId: string, rounds: TrialRound[]): Promise<{ assist: AuthoringAssist }> {
  return requestJson(formPath(formDraftId, 'assist/trial-rounds'), { method: 'PUT', body: JSON.stringify({ rounds }) });
}
export type TrialDiagnosis = { status: "done" | "failed"; reason?: string; run_id?: string;
  cause?: "rule_gap" | "missing_basis" | "material_gap" | "shape" | "flaky" | "not_enough_evidence"; cause_label?: string;
  evidence?: string; missing?: string; edit?: ReviewEdit | null; action?: "" | "select_basis" | "edit_shape" | "rerun" | "check_material"; revision?: number };
export function diagnoseTrial(formDraftId: string, payload: { run_id: string; kind: TrialFeedbackKind; text: string }): Promise<TrialDiagnosis> {
  return requestJson(formPath(formDraftId, 'trial-diagnose'), { method: 'POST', body: JSON.stringify(payload) });
}
export type AuthoringExample = { example_id: string; skill_id: string; label: string; input: Record<string, unknown>;
  expected: { conclusion: string; note: string; calculations?: Record<string, unknown>; decision_facts?: unknown }; source_run_id?: string | null; created_at: string };
export function listAuthoringExamples(formDraftId: string): Promise<{ skill_id: string; examples: AuthoringExample[] }> {
  return requestJson(formPath(formDraftId, 'examples'), { cache: 'no-store' });
}
export function saveAuthoringExample(formDraftId: string, payload: { run_id: string; label: string; input: Record<string, unknown>; conclusion: string; note?: string }): Promise<AuthoringExample> {
  return requestJson(formPath(formDraftId, 'examples'), { method: 'POST', body: JSON.stringify(payload) });
}
export function archiveAuthoringExample(formDraftId: string, exampleId: string): Promise<{ example_id: string; archived: boolean }> {
  return requestJson(formPath(formDraftId, `examples/${encodeURIComponent(exampleId)}`), { method: 'DELETE' });
}
export function reviewAuthoringRequirement(formDraftId: string, expectedRevision: number): Promise<RequirementReview & { assist?: AuthoringAssist }> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/requirement-review`,
    { method: 'POST', body: JSON.stringify({ expected_revision: expectedRevision }) });
}
export function proposeAuthoringShape(formDraftId: string, expectedRevision: number,
  change?: { request: string; shape?: AuthorShapeValue | null }): Promise<ShapeProposal> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/shape-proposal`, { method: 'POST',
    body: JSON.stringify({ expected_revision: expectedRevision, ...(change ? { change_request: change.request, shape: change.shape || null } : {}) }) });
}
export function confirmAuthoringShape(formDraftId: string, expectedRevision: number, shape: AuthorShapeValue, groupConfirmation?: ConfirmQuestionGroupRequest): Promise<AuthoringFormDraft> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/shape-confirm`,
    { method: 'POST', body: JSON.stringify({ expected_revision: expectedRevision, shape, ...(groupConfirmation ? {group_confirmation: groupConfirmation} : {}) }) });
}
export function getCapabilityEditor(skillId: string, versionId?: string): Promise<CapabilityLibraryItem['authoring']> {
  return requestJson(withQuery(`/capability-library/${encodeURIComponent(skillId)}/editor`, { version_id: versionId }), { cache: 'no-store' });
}
export function updateAuthoringForm(formDraftId: string, payload: UpdateAuthoringFormRequest): Promise<AuthoringFormDraft> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}`, { method: "PUT", body: JSON.stringify(payload) });
}

export type GeneralAuthoringResource = {
  file_id: string;
  role: "reference" | "sample" | "data_source";
  display_name?: string | null;
  doc_id?: string | null;
  collection_id?: string | null;
  version_policy?: "live_bound_document";
  readable?: boolean | null;
  index_status?: string | null;
  searchable?: boolean | null;
};



// --- general authoring session v2 -----------------------------------------
// One server-owned revision per session: chat turns and manual canvas/right-column
// submits share the same validator, CAS and undo history.

export type GeneralAuthoringSessionBase = {
  skill_id: string;
  version_id: string;
  snapshot_hash?: string;
  runtime_mode?: string;
  workflow_format?: string | null;
  was_active_published?: boolean;
  skill_name?: string;
};

export type GeneralAuthoringDiffEntry = {
  kind: string;
  path: string;
  change?: string;
  before?: unknown;
  after?: unknown;
  node_type?: string;
  before_lines?: number;
  after_lines?: number;
};

export type SkillBriefChoices = {
  object: "single" | "batch" | "table" | "question" | "document";
  source: "records" | "runtime" | "bound" | "undecided" | "operation";
  operation?: { connection_id: string; operation_id: string } | null;
  result: "text" | "json" | "file" | "report";
  multiple_steps: boolean;
  template_variant?: "medication_review" | "general_record_check" | null;
  batch_child?: { skill_id: string; skill_version_id: string } | null;
};
export type SkillBrief = {
  schema_version: "skill_brief_v1";
  revision: number;
  original_text: string;
  raw_text: string;
  raw_text_hash: string;
  content_hash: string;
  choices: SkillBriefChoices;
  table_checks?: Array<{check_id: string; label: string; instruction: string; source_quote?: string; no_concern_basis_roles?: Array<"object_original" | "reference_original">; no_concern_requires_tools?: ReferenceDataTool[]}>;
  inherited_requirements?: { text: string; skill_id: string; skill_version_id: string; display_name: string; content_hash: string; prompt_hash: string };
  points: Array<{ id: string; text: string; source_spans: Array<{ start: number; end: number; quote: string }>; origin?: "published_child" | "user"; assessment?: "inherited" | "supported" | "unsupported" | "needs_confirmation" | "professional_change"; message?: string; supported_fields?: string[] }>;
  notices: string[];
  platform_gaps: Array<{ point_ids: string[]; message: string }>;
  route: { object_type: "skill" | "workflow"; catalog_revision: string; exact_entry_refs: CatalogEntryRef[]; binding_refs: string[] };
  confirmation?: { brief_revision: number; content_hash: string; confirmed_by: string; confirmed_at: number } | null;
};
export type SkillBriefCoverage = {
  brief_hash: string; candidate_hash: string;
  structural_check: "passed" | "blocked";
  semantic_review_state: "needs_human" | "user_reviewed";
  items: Array<{ point_id: string; status: "retained" | "missing" | "supported" | "unsupported" | "needs_confirmation" | "professional_change"; executable_targets: Array<{ path: string; quote: string; target_hash: string; skill_id?: string; skill_version_id?: string; content_hash?: string }> }>;
};
export type SkillBriefOptions = {
  table_children?: Array<{ skill_id: string; skill_version_id: string; display_name: string; input_key: string }>;
  batch_children?: Array<{ skill_id: string; skill_version_id: string; display_name: string; professional_requirements: string; wrapper?: { skill_id: string; skill_version_id: string } }>;
  catalog_revision: string;
  objects: Array<{ id: SkillBriefChoices["object"]; title: string; description: string; available: boolean; note: string }>;
  templates: Array<{ variant: SkillBriefChoices["template_variant"]; label: string; selectable: boolean; catalog_status: string; acceptance_stale?: boolean }>;
  workflow_available: boolean;
  operations: Array<{ connection_id: string; operation_id: string; label: string }>;
};
export function getSkillBriefOptions(): Promise<SkillBriefOptions> {
  return requestJson("/general-authoring/brief-options");
}

export type GeneralAuthoringSession = {
  bundle_assets?: AuthoringBundleAssets;
  session_id: string;
  request_id: string;
  object_type: "skill" | "workflow";
  operation: "create" | "revise";
  brief?: SkillBrief | null;
  brief_phase?: "review" | "confirmed" | null;
  coverage?: SkillBriefCoverage | null;
  state: "ready" | "modifying" | "applying" | "applied_unpublished" | "discarded";
  revision: number;
  base?: GeneralAuthoringSessionBase | null;
  current?: Record<string, unknown> | null;
  can_undo: boolean;
  last_diff?: { kind: string; entries: GeneralAuthoringDiffEntry[]; entry_count?: number; total?: number; truncated?: boolean; entries_all?: GeneralAuthoringDiffEntry[] } | null;
  /**
   * Skill / workflow_v1 sessions publish the validator's own message strings.
   * general_workflow_v2 publishes host-owned `{code, message}` pairs only, so a
   * candidate value can never be echoed back into the session. Handle both.
   */
  validation?: { blocking: Array<string | { code: string; message?: string }>; warnings?: Array<{ code: string; message: string }>; checked?: string } | null;
  /** Host-owned. Never taken from the candidate. */
  workflow_format?: string | null;
  /**
   * 资料库 folders picked while describing the need.
   *
   * Host-resolved: every entry has already passed the folder ACL and the
   * dependency resolver, so `ready`/`reason_code`/`document_count` are facts the
   * platform proved rather than anything the browser computed.
   */
  collections?: GeneralAuthoringCollection[];
  conversation: Array<{ role: string; content: string; tool_trace?: Array<{ tool: string; ok: boolean }>; tool_trace_total?: number; tool_trace_truncated?: boolean; tool_trace_all?: Array<{ tool: string; ok: boolean }> }>;
  active_turn?: { turn_id: string; state: string; reason_code?: string | null } | null;
  apply_result?: {
    skill_id: string;
    skill_version_id: string;
    editor_kind?: "conversation" | "workflow_v2";
    editor_url: string;
  } | null;
  authoring_route_ready: boolean;
  runtime_model_ready: boolean;
  resources: GeneralAuthoringResource[];
  available_resources: GeneralAuthoringResource[];
  bound_resources?: { doc_id: string; display_name: string }[];
  resource_mode: "editable" | "inherited_readonly";
};

/** One 资料库 folder, as the host resolved it for this session. */
export type GeneralAuthoringCollection = {
  collection_id: string;
  display_name: string;
  /** Whether the folder's documents are readable and index-ready right now. */
  ready?: boolean;
  /** Stable reason when they are not; the UI turns it into a sentence. */
  reason_code?: string | null;
  document_count?: number;
};

export async function createGeneralAuthoringSession(payload: {
  brief_choices?: SkillBriefChoices;
  request_id: string;
  object_type: "skill" | "workflow";
  operation: "create" | "revise";
  description?: string;
  resources?: GeneralAuthoringResource[];
  /**
   * 资料库 folders the author picked, by id only.
   *
   * The session owner runs the folder ACL and the readiness resolver over these
   * and turns them into the model's `available_collections` — which is how a
   * 知识检索 step ends up scoped to a whole library rather than to documents
   * picked one at a time. Sending only the id is deliberate: nothing the browser
   * says about a folder's contents is trusted.
   */
  collections?: Array<{ collection_id: string }>;
  base?: { skill_id: string; version_id: string };
}): Promise<GeneralAuthoringSession> {
  return requestJson<GeneralAuthoringSession>("/general-authoring/sessions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getGeneralAuthoringSession(sessionId: string): Promise<GeneralAuthoringSession> {
  return requestJson<GeneralAuthoringSession>(`/general-authoring/sessions/${encodeURIComponent(sessionId)}`);
}

export async function runGeneralAuthoringTurn(
  sessionId: string,
  payload: { turn_id: string; expected_revision: number; message: string },
  signal?: AbortSignal,
): Promise<GeneralAuthoringSession> {
  return requestJson<GeneralAuthoringSession>(`/general-authoring/sessions/${encodeURIComponent(sessionId)}/turns`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}




export async function discardGeneralAuthoringSession(sessionId: string, expectedRevision: number): Promise<GeneralAuthoringSession> {
  return requestJson<GeneralAuthoringSession>(`/general-authoring/sessions/${encodeURIComponent(sessionId)}/discard`, {
    method: "POST",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

export async function applyGeneralAuthoringSession(
  sessionId: string,
  payload: { expected_revision: number; apply_request_id: string; brief_review_hash?: string },
): Promise<GeneralAuthoringSession> {
  return requestJson<GeneralAuthoringSession>(`/general-authoring/sessions/${encodeURIComponent(sessionId)}/apply`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// --- managed external connections (信息中心) --------------------------------
// Admin-only. The secret is write-only in both directions: it is sent on create
// / 更换密钥 and never appears in any response — a reader only ever learns
// `secret_configured`.

export type ExternalConnectionAuthType = "none" | "bearer_token" | "api_key_header" | "basic";
export type ExternalOperationEffect = "read" | "write";
export type ExternalOperationFieldType = "text" | "number" | "boolean" | "object" | "list";
export type ExternalOperationFieldLocation = "path" | "query" | "body";

export type ExternalOperationRequestField = {
  field_key: string;
  display_name: string;
  type: ExternalOperationFieldType;
  required?: boolean;
  location: ExternalOperationFieldLocation;
};

export type ExternalOperationResponseField = {
  field_key: string;
  display_name: string;
  type: ExternalOperationFieldType;
  required?: boolean;
  source_path: string[];
};

export type ExternalOperation = {
  operation_id: string;
  display_name: string;
  status: "active" | "inactive";
  effect: ExternalOperationEffect;
  method: string;
  path: string;
  request_fields: ExternalOperationRequestField[];
  response_format: "json";
  response_fields: ExternalOperationResponseField[];
  sample_response?: Record<string, unknown> | null;
  /** How many published capabilities/flows still reference this operation. */
  in_use_count: number;
};

export type ExternalConnection = {
  connection_id: string;
  display_name: string;
  status: "active" | "inactive";
  base_url: string;
  auth_type: ExternalConnectionAuthType;
  auth_config: Record<string, unknown>;
  secret_configured: boolean;
  operations: ExternalOperation[];
  config_revision: number;
  last_checked_revision: number;
  last_check_status: "needs_recheck" | "success" | "failed";
  last_checked_at?: string | null;
  ready: boolean;
  in_use_count: number;
  created_by?: string | null;
  updated_by?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  check_result?: { ok: boolean; detail?: string | null } | null;
};

export type ExternalOperationPayload = Omit<ExternalOperation, "in_use_count">;

export async function listManagedExternalConnections(): Promise<ExternalConnection[]> {
  const payload = await requestJson<{ connections: ExternalConnection[] }>("/managed-external-connections");
  return payload.connections ?? [];
}

export async function getManagedExternalConnection(connectionId: string): Promise<ExternalConnection> {
  return requestJson<ExternalConnection>(`/managed-external-connections/${encodeURIComponent(connectionId)}`);
}

export async function createManagedExternalConnection(payload: {
  connection_id: string;
  display_name: string;
  base_url: string;
  auth_type?: ExternalConnectionAuthType;
  auth_config?: Record<string, unknown>;
  secret?: string;
  operations?: ExternalOperationPayload[];
}): Promise<ExternalConnection> {
  return requestJson<ExternalConnection>("/managed-external-connections", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateManagedExternalConnection(
  connectionId: string,
  payload: {
    display_name?: string;
    base_url?: string;
    auth_type?: ExternalConnectionAuthType;
    auth_config?: Record<string, unknown>;
    secret?: string;
    status?: "active" | "inactive";
  },
): Promise<ExternalConnection> {
  return requestJson<ExternalConnection>(`/managed-external-connections/${encodeURIComponent(connectionId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function checkManagedExternalConnection(connectionId: string): Promise<ExternalConnection> {
  return requestJson<ExternalConnection>(
    `/managed-external-connections/${encodeURIComponent(connectionId)}/check`,
    { method: "POST" },
  );
}

export async function createManagedExternalOperation(
  connectionId: string,
  payload: ExternalOperationPayload,
): Promise<ExternalConnection> {
  return requestJson<ExternalConnection>(
    `/managed-external-connections/${encodeURIComponent(connectionId)}/operations`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export async function updateManagedExternalOperation(
  connectionId: string,
  operationId: string,
  payload: Partial<Omit<ExternalOperationPayload, "operation_id">>,
): Promise<ExternalConnection> {
  return requestJson<ExternalConnection>(
    `/managed-external-connections/${encodeURIComponent(connectionId)}/operations/${encodeURIComponent(operationId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export async function deleteManagedExternalOperation(
  connectionId: string,
  operationId: string,
): Promise<ExternalConnection> {
  return requestJson<ExternalConnection>(
    `/managed-external-connections/${encodeURIComponent(connectionId)}/operations/${encodeURIComponent(operationId)}`,
    { method: "DELETE" },
  );
}

// --- member-safe external operation catalog --------------------------------
// Authors only ever see business names, read/write effect and field contracts,
// and only for operations that are active on an active + freshly checked
// connection. Address, auth and secret state are structurally absent.

export type ExternalOperationCatalogField = {
  field_key: string;
  display_name: string;
  type: ExternalOperationFieldType;
  required?: boolean;
};

export type ExternalOperationCatalogOperation = CatalogSliceMetadata & {
  operation_id: string;
  display_name: string;
  effect: ExternalOperationEffect;
  request_fields: ExternalOperationCatalogField[];
  response_fields: ExternalOperationCatalogField[];
};

export type ExternalOperationCatalogConnection = {
  connection_id: string;
  display_name: string;
  operations: ExternalOperationCatalogOperation[];
};

export type ExternalOperationCatalog = {
  schema_version: number;
  catalog_revision?: string;
  connections: ExternalOperationCatalogConnection[];
};

export async function getExternalOperationCatalog(): Promise<ExternalOperationCatalog> {
  return requestJson<ExternalOperationCatalog>("/general-authoring/external-operation-catalog");
}

// --- workflow v2 studio ----------------------------------------------------
// The backend node registry is the capability fact source. The frontend keeps
// only a renderer map; it never re-declares a node's config contract.

export type WorkflowV2NodeCatalogEntry = CatalogSliceMetadata & {
  type: string;
  node_version: number;
  category: string;
  user_label: string;
  user_description: string;
  config_schema: { type: string; additional_fields: boolean; fields: Record<string, unknown> };
  input_ports: string[];
  output_ports: string[];
  dynamic_output_ports: boolean;
  output_schema: Array<{ key: string; type: string; nullable: boolean; user_label?: string }>;
  output_resolution: string;
  /**
   * Business names for the output keys this node can produce, minted by the
   * host. The editor renders these instead of the keys, so an ordinary user
   * never reads an internal field name and the two surfaces cannot drift.
   */
  output_key_labels?: Record<string, string>;
  side_effect: "none" | "read" | "write";
  side_effect_from_config: boolean;
  supports_sample_test: boolean;
  retryable_error_codes: string[];
  error_codes: string[];
  limits: Record<string, number>;
};

export type WorkflowV2NodeCatalog = {
  format: "general_workflow_v2";
  schema_version: number;
  catalog_schema_version: number;
  types: string[];
  graph_limits: Record<string, number>;
  error_policy_modes: string[];
  nodes: WorkflowV2NodeCatalogEntry[];
};

export async function getWorkflowV2NodeCatalog(): Promise<WorkflowV2NodeCatalog> {
  return requestJson<WorkflowV2NodeCatalog>("/general-authoring/workflow-v2/catalog");
}

export type WorkflowV2KnowledgeDocument = CatalogSliceMetadata & {
  id: string;
  display_name: string;
  ready: boolean;
  reason_code?: string | null;
};

export type WorkflowV2KnowledgeCollection = WorkflowV2KnowledgeDocument & {
  document_count: number;
};

export type WorkflowV2CapabilityEntry = CatalogSliceMetadata & {
  skill_id: string;
  version_id?: string | null;
  version_label?: string | null;
  display_name: string;
  callable: boolean;
  not_callable_reason?: string | null;
  input_fields: WorkflowV2CallInputField[];
};

export type WorkflowV2CallInputField = {
  key: string; label?: string; required: boolean; type?: string | null; raw_type?: string | null;
};

export type WorkflowV2CallContract = {
  schema_version: 1; skill_id: string; version_id: string; callable: boolean;
  reason_code: string | null; version_label?: string; display_name?: string;
  input_fields?: WorkflowV2CallInputField[];
  output_fields?: Array<{ key: string; type: string; nullable: boolean; user_label: string }>;
  result_contract?: Record<string, unknown> | null; contract_hash?: string;
};

export async function getWorkflowV2CallContract(skillId: string, versionId: string): Promise<WorkflowV2CallContract> {
  return requestJson<WorkflowV2CallContract>(
    `/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/call-contract`,
  );
}

export type WorkflowV2ResourceCatalog = {
  schema_version: number;
  catalog_revision?: string;
  documents: WorkflowV2KnowledgeDocument[];
  collections: WorkflowV2KnowledgeCollection[];
  capabilities: WorkflowV2CapabilityEntry[];
};

export async function getWorkflowV2ResourceCatalog(): Promise<WorkflowV2ResourceCatalog> {
  return requestJson<WorkflowV2ResourceCatalog>("/workflow-v2/resource-catalog");
}

export type WorkflowV2DraftRead = {
  batch_plan?: BatchFlowPlan;
  batch_form_draft_id?: string;
  table_preparation?: Pick<SkillRunConfigV2, 'table_columns' | 'batch_grouping' | 'table_input_policy'>;
  skill_id: string;
  version_id: string;
  is_published: boolean;
  workflow_definition: Record<string, unknown>;
  validation_result?: string | null;
  validation_messages: WorkflowValidationIssue[];
  draft_etag_hash: string;
  execution_definition_hash: string;
  input_schema_hash: string;
  dependency_manifest_hash: string;
};

/**
 * Read the stored draft and the ETag the next autosave must present.
 *
 * The ETag is a host digest, so the editor cannot derive it: without this read
 * the first compare-and-swap would have nothing to compare against.
 */
export async function getWorkflowV2Draft(
  skillId: string,
  versionId: string,
): Promise<WorkflowV2DraftRead> {
  return requestJson<WorkflowV2DraftRead>(
    `/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/draft`,
  );
}

export type WorkflowV2AutosaveResult = {
  skill_id: string;
  version_id: string;
  validation_result: string;
  validation_messages: WorkflowValidationIssue[];
  draft_etag_hash: string;
  execution_definition_hash: string;
  input_schema_hash: string;
  dependency_manifest_hash: string;
};

/**
 * Compare-and-swap autosave of the exact unpublished Version.
 *
 * A 409 means the stored draft moved on; the caller receives the current
 * definition instead of overwriting it.
 */
export async function autosaveWorkflowV2Draft(
  skillId: string,
  versionId: string,
  payload: { expected_draft_etag_hash: string; workflow_definition: Record<string, unknown> },
): Promise<WorkflowV2AutosaveResult> {
  return requestJson<WorkflowV2AutosaveResult>(
    `/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/draft`,
    { method: "PUT", body: JSON.stringify(payload) },
  );
}

export type WorkflowV2PublishReadiness = {
  test_run_id?: string | null;
  warnings?: string[];
  workflow_cards_display_snapshot?: WorkflowCardsDisplaySnapshot;
  schema_version: number;
  skill_id?: string;
  version_id?: string;
  version_label?: string;
  is_published?: boolean;
  definition_valid?: boolean;
  tested?: boolean;
  publishable: boolean;
  dependencies?: {
    knowledge_document_count?: number;
    capability_count?: number;
    capability_versions_locked?: boolean;
    external_connection_count?: number;
    external_operation_count?: number;
    model_route_count?: number;
  };
  blocking: Array<{ code: string; node_id?: string | null; field?: string | null }>;
};

export async function getWorkflowV2PublishReadiness(
  skillId: string,
  versionId: string,
): Promise<WorkflowV2PublishReadiness> {
  return requestJson<WorkflowV2PublishReadiness>(
    `/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/publish-readiness`,
  );
}

// ─── Workflow V2 Studio test runs ────────────────────────────────────
// The workbench holds no run state of its own: which run is current, what it
// did and whether it may be continued all come from these owner-scoped reads,
// so a refresh or a reopened editor recovers the same run.

export type WorkflowV2TestScope = "full_workflow" | "selected_step" | "resume_from";

export type WorkflowV2TestRunSummary = {
  run_id: string;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  duration_ms: number | null;
  test_scope: WorkflowV2TestScope | null;
  target_node_id: string | null;
  external_write_test_mode: "sample" | "real" | null;
  archived_at?: string | null;
  can_archive?: boolean;
};

export type WorkflowV2TestRunHistory = {
  schema_version: number;
  skill_id: string;
  version_id: string;
  items: WorkflowV2TestRunSummary[];
  /** A run still going right now — what the workbench resubscribes to. */
  current_run_id: string | null;
  latest_run_id: string | null;
};

export async function listWorkflowV2TestRuns(
  skillId: string,
  versionId: string,
  archived = false,
): Promise<WorkflowV2TestRunHistory> {
  return requestJson<WorkflowV2TestRunHistory>(
    withQuery(`/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/test-runs`, {
      archived: archived ? "true" : undefined,
    }),
  );
}

export type WorkflowV2RunEvent = {
  seq: number;
  event_type: string;
  status: string;
  payload: Record<string, unknown>;
};

export type WorkflowV2RunEventPage = {
  run_id: string;
  status: string;
  duration_ms: number | null;
  ended_at: string | null;
  events: WorkflowV2RunEvent[];
  last_seq: number;
};

/** Incremental read: only events after `afterSeq`, never the whole trace. */
export async function getWorkflowV2RunEvents(
  runId: string,
  afterSeq: number,
): Promise<WorkflowV2RunEventPage> {
  return requestJson<WorkflowV2RunEventPage>(
    withQuery(`/workflow-v2/test-runs/${encodeURIComponent(runId)}/events`, {
      after_seq: afterSeq,
    }),
  );
}

export type WorkflowV2ResumePlan = {
  schema_version: number;
  run_id: string;
  node_id: string;
  can_resume: boolean;
  /** Named refusal; the UI maps it to a business sentence. */
  blocking_code: string | null;
  /**
   * Which steps will be reused — display only. The executable values are
   * deliberately not part of this projection: a continuation names the failed
   * run and the host re-derives the reused values from it, so nothing that
   * passed through the browser can influence what gets replayed.
   */
  reused_node_ids: string[];
};

export async function getWorkflowV2ResumePlan(
  skillId: string,
  versionId: string,
  runId: string,
  nodeId: string,
): Promise<WorkflowV2ResumePlan> {
  return requestJson<WorkflowV2ResumePlan>(
    withQuery(
      `/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/resume-plan`,
      { run_id: runId, node_id: nodeId },
    ),
  );
}

/**
 * The publish receipt. Every field is a persisted host fact; `null` means the
 * host could not prove it and the page must say so rather than guess.
 */
export type WorkflowV2PublishResult = {
  warnings?: string[];
  workflow_cards_display_snapshot?: WorkflowCardsDisplaySnapshot;
  schema_version: number;
  skill_id: string;
  version_id: string;
  version_label: string;
  workflow_name: string;
  is_published: boolean;
  /** Real publish time from the publish audit row, not version creation time. */
  published_at: string | null;
  /** The actor who published, not the Skill owner. */
  published_by: string | null;
  published_by_user_id: string | null;
  release_note: string | null;
  test_record: {
    run_id: string;
    ended_at: string | null;
    run_count: number;
    external_write_test_mode: "sample" | "real" | null;
  } | null;
  dependencies: WorkflowV2PublishReadiness["dependencies"] | null;
  dependencies_frozen: boolean;
  has_external_writes: boolean;
};

export async function getWorkflowV2PublishResult(
  skillId: string,
  versionId: string,
): Promise<WorkflowV2PublishResult> {
  return requestJson<WorkflowV2PublishResult>(
    `/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/publish-result`,
  );
}

export async function listAvailableSkillsForWorkflow(
  scope: "system" | "user" = "user",
): Promise<WorkflowAvailableSkill[]> {
  const data = await requestJson<{ skills: WorkflowAvailableSkill[] }>(
    withQuery("/skills/available-for-workflow", { scope }),
  );
  return data.skills ?? [];
}

export async function importSkillFromUrl(url: string): Promise<ImportMarkdownSkillResult> {
  const formData = new FormData();
  formData.append("url", url);
  const response = await fetch(`${API_BASE}/skills/import-from-url`, {
    method: "POST",
    headers: userHeaders(),
    body: formData,
  });
  let payload: ApiEnvelope<ImportMarkdownSkillResult> | null = null;
  try {
    payload = (await response.json()) as ApiEnvelope<ImportMarkdownSkillResult>;
  } catch {
    payload = null;
  }
  if (!response.ok || !payload?.success) {
    const fallback = response.statusText || "request failed";
    const msg = payload?.error?.message || (payload as unknown as { detail?: string })?.detail || fallback;
    throw new Error(msg);
  }
  return payload.data;
}

export async function getSkillDetail(skillId: string): Promise<SkillItem> {
  return requestJson<SkillItem>(`/skills/${skillId}`);
}

export async function listAgentExposureDiagnostics(query?: {
  subject_user_id?: string;
  page?: number;
  page_size?: number;
  keyword?: string;
  reason?: string;
  eligible?: boolean;
}): Promise<AgentExposureDiagnosticList> {
  return requestJson<AgentExposureDiagnosticList>(withQuery("/agent-admin/exposure-diagnostics", {
    subject_user_id: query?.subject_user_id,
    page: query?.page,
    page_size: query?.page_size,
    keyword: query?.keyword,
    reason: query?.reason,
    eligible: typeof query?.eligible === "boolean" ? String(query.eligible) : undefined,
  }));
}

export async function getAgentCatalogDetail(skillId: string): Promise<AgentCatalogItem> {
  return requestJson<AgentCatalogItem>(`/agents/${encodeURIComponent(skillId)}`);
}

export async function getSkillResources(skillId: string, versionId?: string): Promise<SkillResourcesResponse> {
  return requestJson<SkillResourcesResponse>(withQuery(`/skills/${encodeURIComponent(skillId)}/resources`, { version_id: versionId }));
}

export async function importLocalSkillPackage(
  files: File[],
  options?: { relative_paths?: string[] },
): Promise<LocalSkillPackageImportResult> {
  const formData = new FormData();
  files.forEach((file) => {
    formData.append("files", file);
  });
  (options?.relative_paths ?? []).forEach((path) => {
    formData.append("relative_paths[]", path);
  });
  return requestFormData<LocalSkillPackageImportResult>(
    "/skills/packages/import-local",
    formData,
  );
}

export async function importRemoteSkillPackage(
  url: string,
): Promise<RemoteSkillPackageImportResult> {
  return requestJson<RemoteSkillPackageImportResult>(
    "/skills/packages/import-remote",
    {
      method: "POST",
      body: JSON.stringify({ url }),
    },
  );
}

export async function materializeSkillPackage(
  packageId: string,
): Promise<PackageMaterializeResult> {
  return requestJson<PackageMaterializeResult>(
    `/skills/packages/${packageId}/materialize`,
    {
      method: "POST",
      body: JSON.stringify({}),
    },
  );
}

export async function listSkillVersions(skillId: string): Promise<SkillVersion[]> {
  return requestJson<SkillVersion[]>(`/skills/${skillId}/versions`);
}

export async function getContentReleaseCandidates(): Promise<ContentReleaseCandidates> {
  return requestJson<ContentReleaseCandidates>("/skill-assets/content-release-candidates");
}

export async function createContentRelease(payload: {
  source_environment_key: string;
  target_environment_key: string;
  target_git_commit_sha: string;
  target_schema_capabilities?: string[];
  selections: ContentReleaseSelection[];
}, idempotencyKey?: string): Promise<ContentReleaseRecord> {
  return requestJson<ContentReleaseRecord>("/skill-assets/content-releases", {
    method: "POST",
    headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
    body: JSON.stringify(payload),
  });
}

export async function getContentRelease(releaseId: string): Promise<ContentReleaseRecord> {
  return requestJson<ContentReleaseRecord>(`/skill-assets/content-releases/${encodeURIComponent(releaseId)}`);
}

export async function preflightContentRelease(releaseId: string): Promise<ContentReleaseRecord> {
  return requestJson<ContentReleaseRecord>(`/skill-assets/content-releases/${encodeURIComponent(releaseId)}/preflight`, {
    method: "POST",
  });
}

export async function exportContentRelease(releaseId: string): Promise<ContentReleaseRecord> {
  return requestJson<ContentReleaseRecord>(`/skill-assets/content-releases/${encodeURIComponent(releaseId)}/export`, {
    method: "POST",
  });
}

export async function uploadContentDeployment(file: File, idempotencyKey?: string): Promise<ContentDeployment> {
  const body = new FormData();
  body.append("archive", file);
  return requestFormData<ContentDeployment>(
    "/skill-assets/content-deployments/upload",
    body,
    idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
  );
}

export type ContentReleaseIdentity = {
  release_id: string;
} & ({ receipt_kind: "activated"; activated_at: string } | { receipt_kind: "restored"; restored_at: string });

export type CurrentContentRelease = { target_environment_key: string } & (
  | { status: "confirmed"; release: ContentReleaseIdentity }
  | { status: "empty" | "changing" | "restore_required" | "check_failed" | "unconfirmed"; last_confirmed_release?: ContentReleaseIdentity }
);

export function getCurrentContentRelease(signal?: AbortSignal): Promise<CurrentContentRelease> {
  return requestJson("/skill-assets/content-environment/current-release", { cache: "no-store", signal });
}

export async function getContentDeployment(deploymentId: string): Promise<ContentDeployment> {
  return requestJson<ContentDeployment>(`/skill-assets/content-deployments/${encodeURIComponent(deploymentId)}`);
}

export async function preflightContentDeployment(
  deploymentId: string,
  backupReceipt?: Record<string, unknown> | null,
  decisions?: ContentDeploymentDecisions,
): Promise<ContentDeployment> {
  return requestJson<ContentDeployment>(`/skill-assets/content-deployments/${encodeURIComponent(deploymentId)}/preflight`, {
    method: "POST",
    body: JSON.stringify({ backup_receipt: backupReceipt ?? null, ...decisions }),
  });
}

export async function installContentDeployment(deploymentId: string, decisions?: ContentDeploymentDecisions): Promise<ContentDeployment> {
  return requestJson<ContentDeployment>(`/skill-assets/content-deployments/${encodeURIComponent(deploymentId)}/install`, {
    method: "POST",
    body: JSON.stringify({ maintenance_confirmed: true, ...decisions }),
  });
}

export async function validateContentDeploymentAsset(
  deploymentId: string,
  assetKey: string,
  proofRunId?: string | null,
  review?: {result_correct: boolean; reviewed_version_id: string; reviewed_basis_hash?: string},
): Promise<ContentDeployment> {
  return requestJson<ContentDeployment>(
    `/skill-assets/content-deployments/${encodeURIComponent(deploymentId)}/validations/${encodeURIComponent(assetKey)}`,
    { method: "POST", body: JSON.stringify({ proof_run_id: proofRunId ?? null, ...review }) },
  );
}

export async function activateContentDeployment(deploymentId: string, decisions?: ContentDeploymentDecisions): Promise<ContentDeployment> {
  return requestJson<ContentDeployment>(`/skill-assets/content-deployments/${encodeURIComponent(deploymentId)}/activate`, {
    method: "POST",
    ...(decisions ? { body: JSON.stringify(decisions) } : {}),
  });
}

export function prepareContentGeneralBatch(deploymentId: string): Promise<ContentDeployment> {
  return requestJson(`/skill-assets/content-deployments/${encodeURIComponent(deploymentId)}/prepare-batch`, { method: "POST" });
}

export async function retryContentDeploymentSmoke(deploymentId: string): Promise<ContentDeployment> {
  return requestJson<ContentDeployment>(`/skill-assets/content-deployments/${encodeURIComponent(deploymentId)}/smoke/retry`, {
    method: "POST",
  });
}

export async function importContentReceipt(receipt: Record<string, unknown>): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>("/skill-assets/content-receipts/import", {
    method: "POST",
    body: JSON.stringify({ receipt }),
  });
}

export async function reconcileContentRestoreEvidence(
  targetEnvironmentKey: string,
  payload: {
    handoff: Record<string, unknown>;
    backup_receipt: Record<string, unknown>;
    restore_result: Record<string, unknown>;
  },
): Promise<ContentDeployment> {
  return requestJson<ContentDeployment>(
    `/skill-assets/content-environments/${encodeURIComponent(targetEnvironmentKey)}/restore-evidence`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export async function runContentWorkflowValidation(
  skillId: string,
  versionId: string,
  inputs: Record<string, string>,
  options: ContentValidationOptions = {},
): Promise<string> {
  return runContentGeneralValidation(skillId, versionId, inputs, options);
}

export type ContentValidationOptions = {
  inputFiles?: string[];
  runId?: string;
  onRunId?: (id: string) => void;
  signal?: AbortSignal;
  timeoutMs?: number;
};

export async function runContentGeneralValidation(skillId: string, versionId: string,
  inputs: Record<string, unknown>, options: ContentValidationOptions = {}): Promise<string> {
  if (options.runId) return waitContentValidation(options.runId, options);
  const response = await requestSavedVersionPreviewStream(skillId, versionId,
    { inputs, input_files: options.inputFiles || [], runtime_options: {} }, options.signal);
  if (!response.ok) {
    throw new ApiRequestError(response.status, (await response.text()) || response.statusText);
  }
  const runId = response.headers.get("X-Run-Id");
  if (!runId) throw new ApiRequestError(500, "验证未返回运行编号，请核对运行记录后再试");
  options.onRunId?.(runId);
  const reader = response.body?.getReader();
  if (!reader) throw new ApiRequestError(500, "院内验证响应不可读");
  // Keep draining the execution stream; persisted status owns completion. A
  // slow/broken stream must not trap the UI or discard the already saved ID.
  void (async () => { try { while (!(await reader.read()).done) {} } catch { /* Recheck persisted run. */ } finally { reader.releaseLock(); } })();
  return waitContentValidation(runId, options);
}

export async function waitContentValidation(runId: string, options: ContentValidationOptions = {}): Promise<string> {
  const timeoutMs = options.timeoutMs ?? 120_000;
  const deadline = Date.now() + timeoutMs;
  const controller = new AbortController();
  const stop = () => controller.abort();
  const timer = setTimeout(stop, timeoutMs);
  options.signal?.addEventListener("abort", stop, { once: true });
  try {
    while (Date.now() < deadline) {
      if (options.signal?.aborted) throw new Error(`已停止等待，运行编号 ${runId} 可继续查询`);
      const detail = await getSavedVersionPreview(runId, controller.signal);
      if (detail.status === "success") return runId;
      if (["failed", "blocked", "cancelled"].includes(detail.status)) {
        throw new ApiRequestError(422, detail.error_text || `验证未通过，运行编号 ${runId}`);
      }
      await new Promise((resolve) => window.setTimeout(resolve, 500));
    }
  } catch (caught) {
    if (options.signal?.aborted) throw new Error(`已停止等待，运行编号 ${runId} 可继续查询`);
    if (!controller.signal.aborted) throw caught;
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", stop);
  }
  throw new ApiRequestError(504, `等待超时，运行编号 ${runId} 已保留，请继续查询；不会重新试跑`);
}

export async function downloadContentAsset(path: string, filename: string, method: "GET" | "POST" = "GET"): Promise<void> {
  const response = await fetch(`${API_BASE}${path}`, { method, headers: userHeaders() });
  if (!response.ok) throw new ApiRequestError(response.status, response.statusText || "下载失败");
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export async function downloadSkillVersionBundle(skillId: string, versionId: string): Promise<void> {
  await downloadContentAsset(
    `/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/bundle-download`,
    `${skillId}_${versionId}.skill.zip`,
  );
}

export type ExternalExposureReadiness = {
  skill_id: string;
  skill_version_id: string;
  skill_name?: string | null;
  skill_code?: string | null;
  capability_type?: string | null;
  version_label?: string | null;
  status: "ready" | "setup_required" | "blocked" | "unsupported" | string;
  interface?: {
    label?: string;
    adapter_kind?: string;
    implemented?: boolean;
  } | null;
  contract_source?: string | null;
  contract?: Record<string, unknown> | null;
  profile?: {
    profile_id?: string;
    label?: string;
    adapter_kind?: string;
    materialization_status?: "missing" | "present" | "drift" | string;
    setup_requirements?: string[];
  } | null;
  blockers?: Array<{ code: string; message: string; setup_fields?: string[] }>;
  suggested_external_skill_id?: string | null;
  suggested_file_policy?: {
    max_files?: number | null;
    allowed_content_types?: string[];
    max_file_size_bytes?: number | null;
  } | null;
  setup_options?: {
    kb_doc_ids?: Array<{
      doc_id: string;
      doc_title?: string | null;
      doc_type?: string | null;
      version_label?: string | null;
      binding_role?: string | null;
      priority?: number | null;
    }>;
  } | null;
  cancel_guarantee?: {
    accepted?: string;
    running_db_state?: string;
    running_compute?: string;
  } | null;
  existing_exposure?: {
    exposure_id?: string | null;
    external_skill_id?: string | null;
    display_name?: string | null;
    adapter_kind?: string | null;
    status?: string | null;
    active_key_prefix?: string | null;
    updated_at?: string | null;
  } | null;
};

export type AdminExternalExposure = {
  exposure_id: string;
  tenant_id?: string | null;
  tenant_name?: string | null;
  external_skill_id: string;
  display_name: string;
  skill_id: string;
  skill_name?: string | null;
  skill_version_id?: string | null;
  version_label?: string | null;
  adapter_kind: string;
  status: string;
  input_schema?: Record<string, unknown>;
  output_schema?: Record<string, unknown>;
  file_policy?: Record<string, unknown>;
  runtime_options?: Record<string, unknown>;
  active_key_prefix?: string | null;
  created_by?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

export type AdminExternalTenantSummary = {
  tenant_id: string;
  tenant_name?: string | null;
  status: string;
  metadata?: Record<string, unknown>;
  facade_user_id?: string | null;
  facade_username?: string | null;
  facade_user_active?: boolean;
  facade_user_exists?: boolean;
  active_key_prefix?: string | null;
  active_key_count?: number;
  active_exposure_count?: number;
  run_count_30d?: number;
  last_run_at?: string | null;
  last_error_code?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

export type AdminExternalTenantApiKey = {
  api_key_id?: string | null;
  key_prefix?: string | null;
  display_name?: string | null;
  status?: string | null;
  created_at?: string | null;
  revoked_at?: string | null;
  last_used_at?: string | null;
  plaintext_key?: string | null;
  display_once?: boolean;
  reused_existing?: boolean;
};

export type AdminExternalTenantDetail = {
  tenant: AdminExternalTenantSummary;
  api_keys: AdminExternalTenantApiKey[];
  exposures: AdminExternalExposure[];
  runs: AdminExternalRunSummary[];
  run_count?: number;
  run_limit?: number;
};

export type CreateAdminExternalTenantPayload = {
  tenant_id: string;
  tenant_name: string;
  department?: string;
  status?: "active" | "disabled" | string;
  ensure_facade_user?: boolean;
  generate_api_key?: boolean;
};

export type UpdateAdminExternalTenantPayload = {
  tenant_name?: string;
  status?: "active" | "disabled" | string;
};

export type ExternalRunResult =
  | { schema_version: "unknown"; raw_unavailable: true }
  | { schema_version: "unversioned"; [key: string]: unknown }
  | { schema_version: string; [key: string]: unknown };

export type AdminExternalRequestSummary = {
  external_skill_id?: string | null;
  mode?: string | null;
  client_reference_id?: string | null;
  has_patient_context?: boolean;
  file_count?: number;
  file_content_types?: string[];
  input_keys?: string[];
};

export type AdminExternalRunArtifact = {
  artifact_id?: string | null;
  client_file_id?: string | null;
  original_name?: string | null;
  content_type?: string | null;
  sha256?: string | null;
  size_bytes?: number | null;
  created_at?: string | null;
};

export type AdminExternalRunInspection = {
  run: {
    external_run_id: string;
    tenant_id?: string | null;
    tenant_name?: string | null;
    api_key_id?: string | null;
    key_prefix?: string | null;
    exposure_id?: string | null;
    external_skill_id?: string | null;
    adapter_kind?: string | null;
    skill_id?: string | null;
    skill_version_id?: string | null;
    mode?: string | null;
    status: string;
    error_json?: Record<string, unknown> | null;
    result_present?: boolean;
    internal_run_ref?: Record<string, unknown>;
    facade_user_id?: string | null;
    worker_id?: string | null;
    worker_claimed_at?: string | null;
    worker_heartbeat_at?: string | null;
    worker_attempts?: number | null;
    cancel_requested_at?: string | null;
    cancel_reason?: string | null;
    created_at?: string | null;
    started_at?: string | null;
    completed_at?: string | null;
  };
  result?: ExternalRunResult | null;
  request_summary?: AdminExternalRequestSummary | null;
  artifacts: AdminExternalRunArtifact[];
  internal?: Record<string, unknown> | null;
};

export type AdminExternalRunSummary = AdminExternalRunInspection["run"] & {
  archived_at?: string | null;
  archive_run_id?: string | null;
};

export type AdminExposureApiKey = {
  api_key_id?: string;
  key_prefix: string;
  plain_key?: string;
  display_once?: boolean;
  reuse_existing?: boolean;
  message?: string;
};

export type UpdateAdminExternalExposurePayload = {
  display_name?: string;
  status?: string;
  file_policy?: Record<string, unknown> | null;
  runtime_options?: Record<string, unknown> | null;
};

export async function getExternalExposureReadiness(
  skillId: string,
  skillVersionId: string,
  tenantId?: string,
): Promise<ExternalExposureReadiness> {
  return requestJson<ExternalExposureReadiness>(
    withQuery(`/admin/external/skills/${encodeURIComponent(skillId)}/exposure-readiness`, {
      skill_version_id: skillVersionId,
      tenant_id: tenantId,
    }),
  );
}

export async function listExternalExposureReadiness(params?: {
  tenant_id?: string;
  capability_type?: string;
  status?: string;
  profile?: string;
  search?: string;
  limit?: number;
}): Promise<{ items: ExternalExposureReadiness[]; count: number; limit?: number }> {
  return requestJson<{ items: ExternalExposureReadiness[]; count: number; limit?: number }>(
    withQuery("/admin/external/skills/exposure-readiness-list", {
      tenant_id: params?.tenant_id,
      capability_type: params?.capability_type,
      status: params?.status,
      profile: params?.profile,
      search: params?.search,
      limit: params?.limit,
    }),
  );
}

export async function listAdminExternalExposures(params?: {
  tenant_id?: string;
  status?: string;
}): Promise<{ exposures: AdminExternalExposure[] }> {
  return requestJson<{ exposures: AdminExternalExposure[] }>(
    withQuery("/admin/external/exposures", {
      tenant_id: params?.tenant_id,
      status: params?.status,
    }),
  );
}

export async function listAdminExternalTenants(params?: {
  status?: string;
  search?: string;
  limit?: number;
}): Promise<{ tenants: AdminExternalTenantSummary[]; count: number; limit: number }> {
  return requestJson<{ tenants: AdminExternalTenantSummary[]; count: number; limit: number }>(
    withQuery("/admin/external/tenants", {
      status: params?.status,
      search: params?.search,
      limit: params?.limit,
    }),
  );
}

export async function createAdminExternalTenant(
  payload: CreateAdminExternalTenantPayload,
): Promise<{ tenant: AdminExternalTenantSummary; api_key?: AdminExternalTenantApiKey | null }> {
  return requestJson<{ tenant: AdminExternalTenantSummary; api_key?: AdminExternalTenantApiKey | null }>(
    "/admin/external/tenants",
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export async function getAdminExternalTenant(tenantId: string, archived = false): Promise<AdminExternalTenantDetail> {
  return requestJson<AdminExternalTenantDetail>(withQuery(`/admin/external/tenants/${encodeURIComponent(tenantId)}`, {
    archived: archived ? "true" : undefined,
  }));
}

export async function updateAdminExternalTenant(
  tenantId: string,
  payload: UpdateAdminExternalTenantPayload,
): Promise<{ tenant: AdminExternalTenantSummary }> {
  return requestJson<{ tenant: AdminExternalTenantSummary }>(
    `/admin/external/tenants/${encodeURIComponent(tenantId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export async function ensureAdminExternalTenantFacadeUser(
  tenantId: string,
  department = "external",
): Promise<{ tenant: AdminExternalTenantSummary }> {
  return requestJson<{ tenant: AdminExternalTenantSummary }>(
    `/admin/external/tenants/${encodeURIComponent(tenantId)}/ensure-facade-user`,
    { method: "POST", body: JSON.stringify({ department }) },
  );
}

export async function rotateAdminExternalTenantKey(
  tenantId: string,
): Promise<{ tenant: AdminExternalTenantSummary; api_key: AdminExternalTenantApiKey }> {
  return requestJson<{ tenant: AdminExternalTenantSummary; api_key: AdminExternalTenantApiKey }>(
    `/admin/external/tenants/${encodeURIComponent(tenantId)}/rotate-key`,
    { method: "POST" },
  );
}

export async function getAdminExternalExposure(exposureId: string): Promise<{ exposure: AdminExternalExposure }> {
  return requestJson<{ exposure: AdminExternalExposure }>(
    `/admin/external/exposures/${encodeURIComponent(exposureId)}`,
  );
}

export async function updateAdminExternalExposure(
  exposureId: string,
  payload: UpdateAdminExternalExposurePayload,
): Promise<{ exposure: AdminExternalExposure }> {
  return requestJson<{ exposure: AdminExternalExposure }>(
    `/admin/external/exposures/${encodeURIComponent(exposureId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export async function rotateAdminExternalExposureKey(
  exposureId: string,
): Promise<{ api_key: AdminExposureApiKey }> {
  return requestJson<{ api_key: AdminExposureApiKey }>(
    `/admin/external/exposures/${encodeURIComponent(exposureId)}/rotate-key`,
    { method: "POST" },
  );
}

export async function inspectAdminExternalRun(externalRunId: string): Promise<AdminExternalRunInspection> {
  return requestJson<AdminExternalRunInspection>(
    `/admin/external/skill-runs/${encodeURIComponent(externalRunId)}`,
  );
}

export async function listAdminExternalRuns(params?: {
  tenant_id?: string;
  status?: string;
  external_skill_id?: string;
  skill_id?: string;
  exposure_id?: string;
  created_from?: string;
  created_to?: string;
  limit?: number;
  archived?: boolean;
}): Promise<{ runs: AdminExternalRunSummary[]; count: number; limit: number }> {
  return requestJson<{ runs: AdminExternalRunSummary[]; count: number; limit: number }>(
    withQuery("/admin/external/skill-runs", {
      tenant_id: params?.tenant_id,
      status: params?.status,
      external_skill_id: params?.external_skill_id,
      skill_id: params?.skill_id,
      exposure_id: params?.exposure_id,
      created_from: params?.created_from,
      created_to: params?.created_to,
      limit: params?.limit,
      archived: params?.archived ? "true" : undefined,
    }),
  );
}

export async function failAdminExternalRun(
  externalRunId: string,
  reason = "marked failed by admin",
): Promise<AdminExternalRunInspection> {
  return requestJson<AdminExternalRunInspection>(
    `/admin/external/skill-runs/${encodeURIComponent(externalRunId)}/fail`,
    { method: "POST", body: JSON.stringify({ reason }) },
  );
}

export async function retryAdminExternalRun(externalRunId: string): Promise<AdminExternalRunInspection> {
  return requestJson<AdminExternalRunInspection>(
    `/admin/external/skill-runs/${encodeURIComponent(externalRunId)}/retry`,
    { method: "POST", body: JSON.stringify({ confirm: true }) },
  );
}

export async function cleanupExternalArtifactOrphans(payload?: {
  dry_run?: boolean;
  part_max_age_seconds?: number;
  orphan_max_age_seconds?: number;
}): Promise<{
  dry_run: boolean;
  candidate_count: number;
  deleted_count: number;
  candidates: Array<Record<string, unknown>>;
  deleted: string[];
}> {
  return requestJson(
    "/admin/external/artifacts/janitor",
    { method: "POST", body: JSON.stringify(payload ?? { dry_run: true }) },
  );
}

export async function createSkillVersion(skillId: string, payload: CreateSkillVersionPayload): Promise<{ version_id: string }> {
  return requestJson<{ version_id: string }>(`/skills/${skillId}/versions`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function publishSkillVersion(
  skillId: string,
  versionId: string,
  releaseNote?: string,
  workspaceReviewRunId?: string
): Promise<{ skill_id: string; version_id: string; status: string; warnings?: string[] } & RecordBatchDraftResult> {
  return requestJson<{ skill_id: string; version_id: string; status: string; warnings?: string[] } & RecordBatchDraftResult>(`/skills/${skillId}/publish`, {
    method: "POST",
    body: JSON.stringify({ version_id: versionId, release_note: releaseNote, workspace_review_run_id: workspaceReviewRunId })
  });
}

export function getWorkspaceReviewReadiness(skillId: string, versionId: string) {
  return requestJson<{ready: boolean; run_id?: string; message: string; trial_ended_at?: string}>(
    `/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/workspace-review-readiness`);
}

export async function updateDefaultAgentAutoSelect(
  skillId: string,
  versionId: string,
  enabled: boolean,
): Promise<{
  skill_id: string;
  skill_version_id: string;
  default_agent_auto_select_enabled: boolean;
}> {
  return requestJson(
    `/skills/${skillId}/versions/${versionId}/default-agent-auto-select`,
    { method: "PATCH", body: JSON.stringify({ enabled }) },
  );
}

export async function rollbackSkillVersion(
  skillId: string,
  targetVersion: string,
  rollbackReason?: string
): Promise<{ skill_id: string; target_version: string; status: string }> {
  return requestJson<{ skill_id: string; target_version: string; status: string }>(`/skills/${skillId}/rollback`, {
    method: "POST",
    body: JSON.stringify({ target_version: targetVersion, rollback_reason: rollbackReason })
  });
}

function normalizeKbUploadDocType(docType: string): string {
  if (docType === "guideline_doc") {
    return "guideline";
  }
  if (docType === "hospital_protocol") {
    return "policy";
  }
  return docType;
}

export async function uploadKbLibraryDocuments(payload: {
  files: File[];
  doc_type: string;
  version_label?: string;
  effective_date?: string;
  kb_tier?: string;
  department_id?: string;
}): Promise<{ doc_ids: string[]; index_statuses: string[]; failed: UploadFailedItem[]; skipped: UploadSkippedItem[]; partial_success: boolean }> {
  const resp = await uploadLibraryFiles({
    files: payload.files,
    upload_origin: "kb",
    doc_type: normalizeKbUploadDocType(payload.doc_type),
    ...(payload.version_label && { version_label: payload.version_label }),
    ...(payload.effective_date && { effective_date: payload.effective_date }),
    ...(payload.kb_tier && { kb_tier: payload.kb_tier }),
    ...(payload.department_id && { department_id: payload.department_id }),
  });
  const doc_ids = resp.files.map((file) => file.doc_id).filter((id): id is string => Boolean(id));
  const index_statuses = resp.files
    .map((file) => file.index_status)
    .filter((status): status is string => Boolean(status));
  return {
    doc_ids,
    index_statuses,
    failed: resp.failed,
    skipped: resp.skipped,
    partial_success: Boolean(resp.partial_success || (resp.failed.length > 0 && doc_ids.length > 0)),
  };
}

export async function listKbDocuments(): Promise<KbDocument[]> {
  return requestJson<KbDocument[]>("/kb/documents");
}

export async function reparseKbDocument(
  docId: string,
  preflight?: ReparsePreflight,
): Promise<{
  doc_id: string;
  doc_title: string;
  parse_status: string;
  parse_strategy?: string;
}> {
  return requestJson(`/kb/documents/${docId}/reparse`, {
    method: "POST",
    body: JSON.stringify(
      preflight
        ? {
            text_supplement_ack: { ack_hash: preflight.ack_hash, acknowledged: true },
            expected_active_pair: preflight.expected_active_pair,
          }
        : {},
    ),
  });
}

export async function reindexKbDocument(docId: string): Promise<{
  doc_id: string;
  doc_title: string;
  index_status: string;
}> {
  return requestJson(`/kb/documents/${docId}/reindex`, {
    method: "POST",
    body: JSON.stringify({})
  });
}

// ─── KB Document Preview ──────────────────────────────────────────

export interface KbChunkItem {
  chunk_order: number;
  page_no: number | null;
  chunk_text: string;
}

export interface KbChunksResponse {
  doc_id: string;
  doc_title: string;
  parse_status: string;
  parse_strategy: string | null;
  index_status: string;
  last_parse_error_text: string | null;
  total_chunks: number;
  chunk_pages: number | null;
  page: number;
  page_size: number;
  has_more: boolean;
  stale: boolean;
  chunks: KbChunkItem[];
}

export type KbRetrievalDiagnosticsView = "summary" | "children" | "parents" | "excluded";

export interface KbRetrievalDiagnostics {
  contract_version: string;
  source_document_id: string;
  parse_run_id: string;
  annotation_id: string;
  projection_id: string;
  document_ir_hash: string;
  annotation_hash: string;
  projection_hash: string;
  doc_title: string;
  schema_versions: Record<string, string | null>;
  view: KbRetrievalDiagnosticsView;
  metrics?: {
    structure?: Record<string, unknown>;
    projection?: Record<string, unknown>;
  };
  parity?: {
    status: string;
    local_count?: number | null;
    pg_count?: number | null;
    qdrant_count?: number | null;
    qdrant_enabled?: boolean | null;
  };
  total?: number;
  items?: Array<Record<string, unknown>>;
  next_cursor: string | null;
}

export interface KbRetrievalPreview {
  contract_version: string;
  source_document_id: string;
  parse_run_id: string;
  annotation_id: string;
  projection_id: string;
  query: string;
  query_embedding_status: string;
  semantic_enabled: boolean;
  candidate_budget: number;
  context_token_budget: number;
  display_limit: number;
  total_candidates: number;
  candidates: Array<Record<string, unknown>>;
  parents: Array<Record<string, unknown>>;
  trace: Record<string, unknown>;
  limitations: string[];
  context_truncated: boolean;
}

export async function getKbDocumentChunks(
  docId: string,
  page?: number,
  pageSize?: number,
  referenceSource = false,
): Promise<KbChunksResponse> {
  return requestJson<KbChunksResponse>(
    referenceSourcePath(withQuery(`/kb/documents/${docId}/chunks`, {
      page: page ? String(page) : undefined,
      page_size: pageSize ? String(pageSize) : undefined,
    }), referenceSource),
    referenceSourceCache(referenceSource),
  );
}

export async function getKbRetrievalDiagnostics(
  docId: string,
  options: {
    view?: KbRetrievalDiagnosticsView;
    cursor?: string | null;
    limit?: number;
    section?: string;
    nodeId?: string;
    referenceSource?: boolean;
  } = {},
): Promise<KbRetrievalDiagnostics> {
  return requestJson<KbRetrievalDiagnostics>(
    referenceSourcePath(withQuery(`/kb/documents/${encodeURIComponent(docId)}/retrieval-diagnostics`, {
      view: options.view ?? "summary",
      cursor: options.cursor || undefined,
      limit: String(options.limit ?? 50),
      section: options.section || undefined,
      node_id: options.nodeId || undefined,
    }), options.referenceSource ?? false),
    referenceSourceCache(options.referenceSource ?? false),
  );
}

export async function previewKbRetrieval(
  docId: string,
  query: string,
  displayLimit = 12,
  referenceSource = false,
): Promise<KbRetrievalPreview> {
  return requestJson<KbRetrievalPreview>(
    referenceSourcePath(`/kb/documents/${encodeURIComponent(docId)}/retrieval-diagnostics/preview`, referenceSource),
    {
      method: "POST",
      headers: userHeaders(),
      body: JSON.stringify({ query, display_limit: displayLimit }),
      ...referenceSourceCache(referenceSource),
    },
  );
}

export async function downloadKbDocument(docId: string, referenceSource = false): Promise<void> {
  const resp = await fetch(
    referenceSourcePath(`${API_BASE}/kb/documents/${docId}/download`, referenceSource),
    { headers: userHeaders(), ...referenceSourceCache(referenceSource) },
  );
  if (!resp.ok) {
    let detail = "下载失败";
    try {
      const body = await resp.json();
      detail = body?.data?.detail || body?.detail || detail;
    } catch { /* ignore */ }
    throw new ApiRequestError(resp.status, detail);
  }
  const blob = await resp.blob();
  const disposition = resp.headers.get("Content-Disposition") || "";
  // RFC 5987: 优先解析 filename*=UTF-8''..., 再 fallback 到 filename=
  let filename = "document";
  const starMatch = disposition.match(/filename\*=UTF-8''([^\s;]+)/i);
  if (starMatch) {
    filename = decodeURIComponent(starMatch[1]);
  } else {
    const basicMatch = disposition.match(/filename="?([^";]+)"?/);
    if (basicMatch) filename = basicMatch[1];
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

// ─── PDF Parse Engine Settings ──────────────────────────────────────

export type PdfParseEngineInfo = {
  default_engine: string;
  available_engines: string[];
  vlm_ocr_enabled: boolean;
  vlm_ocr_internal_token_configured?: boolean;
  vlm_ocr_api_base_configured?: boolean;
  ocr_provider?: string;
  ocr_provider_label?: string;
  ocr_provider_configured?: boolean;
  ocr_adapter_ready?: boolean;
  ocr_adapter_reachable?: boolean;
  ocr_adapter_error?: string | null;
  ocr_provider_runtime_switchable?: boolean;
};

export type PdfParseEngineHealthReport = {
  schema_version: string;
  decision: {
    ready_for_force_vlm_ocr: boolean;
    blocking_reasons: string[];
  };
  configuration: {
    default_engine: string;
    current_default_is_force_vlm_ocr: boolean;
    router_enabled: boolean;
    vlm_ocr_enabled: boolean;
    vlm_ocr_internal_token_configured: boolean;
    vlm_ocr_api_base_configured: boolean;
    vlm_ocr_max_pages: number;
    ocr_provider?: string;
    ocr_provider_label?: string;
    ocr_provider_configured?: boolean;
    ocr_adapter_ready?: boolean;
    ocr_adapter_reachable?: boolean;
    ocr_adapter_error?: string | null;
    ocr_provider_runtime_switchable?: boolean;
  };
  live_probe: {
    requested: boolean;
    ran: boolean;
    passed: boolean | null;
    parse_status: string | null;
    total_pages: number;
    ocr_pages: number;
    failed_pages: number;
    skipped_pages: number;
    parse_sources: string[];
    skipped_reason: string | null;
    error_type: string | null;
    error_message_omitted: boolean;
  };
  sanitization: {
    synthetic_pdf_used: boolean;
    raw_text_omitted: boolean;
    file_path_omitted: boolean;
    upload_filename_omitted: boolean;
    token_omitted: boolean;
  };
};

export async function getPdfParseEngine(): Promise<PdfParseEngineInfo> {
  return requestJson<PdfParseEngineInfo>("/settings/pdf-parse-engine");
}

export async function updatePdfParseEngine(
  engine: string
): Promise<PdfParseEngineInfo> {
  return requestJson<PdfParseEngineInfo>("/settings/pdf-parse-engine", {
    method: "PATCH",
    body: JSON.stringify({ default_engine: engine }),
  });
}

export async function checkPdfParseEngineHealth(
  runLiveProbe = true
): Promise<PdfParseEngineHealthReport> {
  return requestJson<PdfParseEngineHealthReport>("/settings/pdf-parse-engine/health-check", {
    method: "POST",
    body: JSON.stringify({ run_live_probe: runLiveProbe }),
  });
}

export type KnowledgeOcrPolicy = {
  mode: "disabled" | "local_trusted" | "external_authorized" | string;
  configured: boolean;
  updated_by?: string | null;
  updated_at?: string | null;
  valid_modes?: string[];
  external_transmission_authorized?: boolean;
  cutover_allowed?: boolean;
};

export type LibraryMineruReadiness = {
  ready: boolean;
  blocking_reasons: string[];
  router_enabled: boolean;
  ocr_provider: string | null;
  ocr_provider_label: string | null;
  ocr_adapter_ready: boolean;
  ocr_adapter_reachable: boolean;
  ocr_policy_mode: string | null;
  ocr_policy_configured: boolean;
  unified_ingest_mode: string;
};

export async function getKnowledgeOcrPolicy(): Promise<KnowledgeOcrPolicy> {
  return requestJson<KnowledgeOcrPolicy>("/settings/knowledge-ocr-policy");
}

export async function updateKnowledgeOcrPolicy(
  mode: KnowledgeOcrPolicy["mode"],
): Promise<KnowledgeOcrPolicy> {
  return requestJson<KnowledgeOcrPolicy>("/settings/knowledge-ocr-policy", {
    method: "PUT",
    body: JSON.stringify({ mode }),
  });
}

export async function getLibraryMineruReadiness(): Promise<LibraryMineruReadiness> {
  return requestJson<LibraryMineruReadiness>("/settings/library-mineru-readiness");
}

// ─── LLM Model Settings ─────────────────────────────────────────

export type Qwen36ThinkingMode = "provider_default" | "enabled" | "disabled";

export type LlmModelInfo = {
  current_model: string;
  available_models: string[];
  env_default: string;
  model_registry_enabled?: "false" | "shadow" | "true";
  effective_model_registry_mode?: "false" | "shadow" | "true";
  registry_forced_disabled?: boolean;
  qwen36_thinking_mode?: Qwen36ThinkingMode;
  qwen36_thinking_source?: "system_settings" | "env" | "legacy_env" | "default";
  qwen36_thinking_allowed_modes?: Qwen36ThinkingMode[];
};

export async function getLlmModelInfo(): Promise<LlmModelInfo> {
  return requestJson<LlmModelInfo>("/settings/llm-model");
}

export type LlmModelUpdateResult = {
  current_model: string;
  source?: "registry" | "legacy";
  bootstrap_task_routes_synced?: number;
  global_config_version?: number;
};

export async function updateLlmModel(
  modelName: string
): Promise<LlmModelUpdateResult> {
  return requestJson<LlmModelUpdateResult>("/settings/llm-model", {
    method: "PUT",
    body: JSON.stringify({ model_name: modelName }),
  });
}

export async function updateQwen36ThinkingMode(
  mode: Qwen36ThinkingMode
): Promise<LlmModelInfo> {
  return requestJson<LlmModelInfo>("/settings/llm-model/qwen36-thinking", {
    method: "PATCH",
    body: JSON.stringify({ mode }),
  });
}

export type WebSearchSettings = {
  provider: "tavily";
  provider_label: string;
  configured: boolean;
  enabled: boolean;
  env_network_tools_enabled: boolean;
  ready: boolean;
  max_results_default: number;
  status: "not_configured" | "disabled" | "env_disabled" | "ready";
  updated_at?: string | null;
  updated_by?: string | null;
  settings_encryption_key_present?: boolean;
  key_mode?: string;
  temporary_key_data_volatile?: boolean;
};

export type WebSearchSettingsUpdate = {
  enabled: boolean;
  api_key?: string;
  max_results_default: number;
};

export type WebSearchTestResult = {
  ok: boolean;
  error?: string;
  reason?: string;
  provider?: string;
  query?: string;
  max_results?: number;
  result_count?: number;
  results?: Array<{
    title: string;
    url: string;
    snippet?: string;
    source?: string;
  }>;
  fetched_at?: string;
};

export async function getWebSearchSettings(): Promise<WebSearchSettings> {
  return requestJson<WebSearchSettings>("/settings/web-search");
}

export async function updateWebSearchSettings(
  payload: WebSearchSettingsUpdate
): Promise<WebSearchSettings> {
  return requestJson<WebSearchSettings>("/settings/web-search", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function testWebSearchSettings(
  query: string,
  maxResults?: number
): Promise<WebSearchTestResult> {
  return requestJson<WebSearchTestResult>("/settings/web-search/test", {
    method: "POST",
    body: JSON.stringify({ query, max_results: maxResults }),
  });
}

export type LlmProviderRow = {
  provider_id: string;
  provider_name: string;
  display_name: string;
  provider_type: "openai_compatible";
  api_base: string;
  api_key_kid: string;
  status: "enabled" | "disabled" | "archived";
  is_bootstrap: boolean;
  created_at?: string;
  updated_at?: string;
};

export type LlmRegistryModelRow = {
  model_id: string;
  provider_id: string;
  model_alias: string;
  model_name: string;
  display_name: string;
  capabilities: string[];
  status: "enabled" | "disabled" | "archived";
  is_default_chat: boolean;
  is_bootstrap: boolean;
  sort_order: number;
  created_at?: string;
  updated_at?: string;
};

export type LlmTaskRouteRow = {
  task_name: string;
  capability: "chat" | "reasoning" | "vision";
  model_id: string;
  description?: string | null;
  is_bootstrap: boolean;
};

export type LlmModelHealthRow = {
  model_id: string;
  provider_id: string;
  passed: boolean;
  gate_phase: "manual" | "daily" | "preflight" | "postflight" | "mfe";
  case_results: Array<{
    name?: string;
    case?: string;
    passed?: boolean;
    error_kind?: string;
  }>;
  created_at?: string;
};

export type LlmRegistryInfo = {
  global_config_version: number;
  model_registry_enabled?: "false" | "shadow" | "true";
  effective_model_registry_mode?: "false" | "shadow" | "true";
  registry_forced_disabled?: boolean;
  providers: LlmProviderRow[];
  models: LlmRegistryModelRow[];
  task_routing: LlmTaskRouteRow[];
  model_health: LlmModelHealthRow[];
  authoring_model_checks: Array<{ model_id: string; total_cases: number; passed_cases: number; checked_at?: string | null; matches_current_config?: boolean }>;
  phase0_startup_check_passed: boolean;
  phase0_runtime_check_passed: boolean;
  settings_encryption_key_present: boolean;
  key_mode: "persistent_v1" | "persistent_v2" | "rotating_v1_v2" | "temporary_mock";
  temporary_key_data_volatile: boolean;
  missing_items?: string[];
};

export type LlmRegistryMutationResult = {
  global_config_version?: number;
  provider_id?: string;
  model_id?: string;
  task_name?: string;
  bootstrap_task_routes_synced?: number;
  warnings?: string[];
  temporary_key_data_volatile?: boolean;
};

export type LlmProviderConnectResult = LlmRegistryMutationResult & {
  provider_id: string;
  discovered_models: Array<{
    model_id: string;
    model_name: string;
    model_alias: string;
  }>;
  discovered_model_count: number;
  forbidden_model_count: number;
  ignored_non_chat_model_count: number;
  manual_model_required: boolean;
  discovery_warning?: string | null;
  truncated: boolean;
};

export type LlmProviderHealthResult = {
  provider_id: string;
  model_id: string;
  model_alias: string;
  model_name: string;
  passed: boolean;
  cases: Array<{
    name: string;
    passed: boolean;
    elapsed_ms: number;
    error_kind?: string;
    error_text?: string;
  }>;
};

let cachedLlmRegistryConfigVersion: number | undefined;

function registryMutationHeaders(configVersion?: number): Record<string, string> | undefined {
  const version = configVersion ?? cachedLlmRegistryConfigVersion;
  return typeof version === "number" ? { "If-Match": String(version) } : undefined;
}

function rememberRegistryMutation<T extends LlmRegistryMutationResult>(result: T): T {
  if (typeof result.global_config_version === "number") {
    cachedLlmRegistryConfigVersion = result.global_config_version;
  }
  return result;
}

export async function getLlmRegistry(): Promise<LlmRegistryInfo> {
  const registry = await requestJson<LlmRegistryInfo>("/admin/llm/registry");
  cachedLlmRegistryConfigVersion = registry.global_config_version;
  return registry;
}

export async function createLlmProvider(
  payload: { provider_name: string; display_name?: string; api_base: string; api_key: string },
  configVersion?: number
): Promise<LlmRegistryMutationResult> {
  const result = await requestJson<LlmRegistryMutationResult>("/admin/llm/providers", {
    method: "POST",
    headers: registryMutationHeaders(configVersion),
    body: JSON.stringify(payload),
  });
  return rememberRegistryMutation(result);
}

export async function connectLlmProvider(
  payload: { display_name?: string; api_base: string; api_key?: string },
  configVersion?: number
): Promise<LlmProviderConnectResult> {
  const result = await requestJson<LlmProviderConnectResult>("/admin/llm/providers/connect", {
    method: "POST",
    headers: registryMutationHeaders(configVersion),
    body: JSON.stringify(payload),
  });
  return rememberRegistryMutation(result);
}

export async function updateLlmProvider(
  providerId: string,
  payload: { display_name?: string; api_base?: string; api_key?: string },
  configVersion?: number
): Promise<LlmRegistryMutationResult> {
  const result = await requestJson<LlmRegistryMutationResult>(`/admin/llm/providers/${providerId}`, {
    method: "PATCH",
    headers: registryMutationHeaders(configVersion),
    body: JSON.stringify(payload),
  });
  return rememberRegistryMutation(result);
}

export async function testLlmProvider(providerId: string, modelId?: string): Promise<LlmProviderHealthResult> {
  return requestJson<LlmProviderHealthResult>(`/admin/llm/providers/${providerId}/test`, {
    method: "POST",
    body: JSON.stringify({ model_id: modelId, include_long_context: true }),
  });
}

export async function createRegistryModel(
  payload: {
    provider_id: string;
    model_alias: string;
    model_name: string;
    display_name?: string;
    capabilities: string[];
    is_default_chat?: boolean;
    sort_order?: number;
  },
  configVersion?: number
): Promise<LlmRegistryMutationResult> {
  const result = await requestJson<LlmRegistryMutationResult>("/admin/llm/models", {
    method: "POST",
    headers: registryMutationHeaders(configVersion),
    body: JSON.stringify(payload),
  });
  return rememberRegistryMutation(result);
}

export async function promoteRegistryModel(
  modelId: string,
  configVersion?: number
): Promise<LlmRegistryMutationResult> {
  const result = await requestJson<LlmRegistryMutationResult>(`/admin/llm/models/${modelId}/promote-default`, {
    method: "POST",
    headers: registryMutationHeaders(configVersion),
  });
  return rememberRegistryMutation(result);
}

export async function upsertLlmTaskRoute(
  payload: { task_name: string; model_id: string; capability?: "chat" | "reasoning" | "vision"; description?: string },
  configVersion?: number
): Promise<LlmRegistryMutationResult> {
  const result = await requestJson<LlmRegistryMutationResult>("/admin/llm/task-routing", {
    method: "PUT",
    headers: registryMutationHeaders(configVersion),
    body: JSON.stringify(payload),
  });
  return rememberRegistryMutation(result);
}

export async function setLlmTaskRoutes(
  routes: Array<{ task_name: string; model_id: string; capability?: "chat" | "reasoning" | "vision"; description?: string }>,
  configVersion?: number
): Promise<LlmRegistryMutationResult & { task_names?: string[]; updated_count?: number }> {
  const result = await requestJson<LlmRegistryMutationResult & { task_names?: string[]; updated_count?: number }>("/admin/llm/task-routing/batch", {
    method: "PUT",
    headers: registryMutationHeaders(configVersion),
    body: JSON.stringify({ routes }),
  });
  return rememberRegistryMutation(result);
}

export async function setLlmScenarioAssignments(
  payload: {
    daily_chat_model_id: string;
    document_model_id: string;
    authoring_model_id: string;
  },
  configVersion?: number
): Promise<LlmRegistryMutationResult> {
  const result = await requestJson<LlmRegistryMutationResult>("/admin/llm/scenario-assignments", {
    method: "PUT",
    headers: registryMutationHeaders(configVersion),
    body: JSON.stringify(payload),
  });
  return rememberRegistryMutation(result);
}

export async function setLlmProviderAction(
  providerId: string,
  action: "enable" | "disable" | "archive",
  options?: { fallback_default_model_id?: string; configVersion?: number }
): Promise<LlmRegistryMutationResult> {
  const query = action === "enable" ? "" : withQuery("", { fallback_default_model_id: options?.fallback_default_model_id });
  const result = await requestJson<LlmRegistryMutationResult>(`/admin/llm/providers/${providerId}/${action}${query}`, {
    method: "POST",
    headers: registryMutationHeaders(options?.configVersion),
  });
  return rememberRegistryMutation(result);
}

export async function setLlmModelAction(
  modelId: string,
  action: "enable" | "disable" | "archive",
  options?: { fallback_default_model_id?: string; configVersion?: number }
): Promise<LlmRegistryMutationResult> {
  const query = action === "enable" ? "" : withQuery("", { fallback_default_model_id: options?.fallback_default_model_id });
  const result = await requestJson<LlmRegistryMutationResult>(`/admin/llm/models/${modelId}/${action}${query}`, {
    method: "POST",
    headers: registryMutationHeaders(options?.configVersion),
  });
  return rememberRegistryMutation(result);
}

// ─── KB Flex Binding Management ─────────────────────────────────────

export type KbSelectableDoc = {
  doc_id: string;
  doc_title: string;
  doc_type: string;
  version_label: string | null;
  index_status: string;
  created_at: string;
  already_bound: boolean;
  binding_id: string | null;
  source_channel?: string | null;
};

export type KbBinding = {
  binding_id: string;
  skill_id: string;
  doc_id: string;
  binding_scope: string;
  enabled: boolean;
  priority: number;
  created_at: string;
  doc_title: string;
  doc_type: string;
  version_label: string | null;
  index_status: string;
  folder_id?: string | null;
  folder_name?: string | null;
};

export type KbBindingMutationResult = {
  binding_id: string;
  skill_id: string;
  doc_id: string;
  binding_scope: string;
  enabled: boolean;
  priority: number;
  created_at: string;
};

export async function getSelectableKb(skillId: string): Promise<KbSelectableDoc[]> {
  return requestJson<KbSelectableDoc[]>(`/skills/${skillId}/kb-selectable`);
}

export async function listSkillBindings(skillId: string): Promise<KbBinding[]> {
  return requestJson<KbBinding[]>(`/skills/${skillId}/kb-bindings`);
}

export async function bindExistingDoc(
  skillId: string,
  payload: { doc_id: string; binding_scope?: string; enabled?: boolean; priority?: number; binding_role?: "reference" | "sample" },
): Promise<KbBindingMutationResult> {
  return requestJson<KbBindingMutationResult>(`/skills/${skillId}/kb-bindings/bind`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ─── Skill Market ────────────────────────────────────────────────────

export type MarketListing = {
  listing_id: string;
  skill_id: string;
  version_id?: string | null;
  latest_imported_version_id?: string | null;
  publisher_id: string;
  source_type: string;
  source_repo?: string | null;
  source_path?: string | null;
  package_id?: string | null;
  package_source_type?: string | null;
  package_source_ref?: string | null;
  package_source_repo?: string | null;
  package_source_path?: string | null;
  package_source_branch?: string | null;
  package_import_status?: string | null;
  package_pack_format?: string | null;
  status: "draft" | "published" | "archived";
  trust_level: "untrusted" | "community" | "official";
  display_name: string;
  display_description?: string | null;
  tags: string[];
  install_count: number;
  published_at?: string | null;
  created_at: string;
  updated_at: string;
  skill_name?: string;
  skill_code?: string;
  skill_category?: string;
  execution_profile?: string | null;
  skill_scope?: SkillScope | null;
  capability_type?: string | null;
  skill_kind?: "prompt" | "package" | "workflow" | string | null;
  domain_engine?: "general" | "clinical" | string | null;
  capability_family?: string | null;
  domain_profile?: Record<string, unknown> | null;
  runtime_adapter?: string | null;
  output_object_types?: string[] | null;
  entry_shell_policy?: EntryShellPolicy | null;
  preferred_entry_shell?: PreferredEntryShell | null;
  launch_contract?: LaunchContract | null;
};

export type SkillInstall = {
  install_id: string;
  user_id: string;
  listing_id: string;
  installed_skill_id: string;
  installed_version_id?: string | null;
  package_id?: string | null;
  package_source_type?: string | null;
  package_source_ref?: string | null;
  package_source_repo?: string | null;
  package_source_path?: string | null;
  package_source_branch?: string | null;
  package_import_status?: string | null;
  package_pack_format?: string | null;
  pin_version: boolean;
  status: "active" | "archived";
  installed_at: string;
  updated_at: string;
  display_name?: string;
  display_description?: string | null;
  trust_level?: string;
  tags?: string[];
  skill_name?: string;
  skill_code?: string;
  skill_status?: string;
  skill_category?: string;
  execution_profile?: string | null;
  skill_scope?: SkillScope | null;
  capability_type?: string | null;
  skill_kind?: "prompt" | "package" | "workflow" | string | null;
  domain_engine?: "general" | "clinical" | string | null;
  capability_family?: string | null;
  domain_profile?: Record<string, unknown> | null;
  runtime_adapter?: string | null;
  output_object_types?: string[] | null;
  entry_shell_policy?: EntryShellPolicy | null;
  preferred_entry_shell?: PreferredEntryShell | null;
  launch_contract?: LaunchContract | null;
};

export type CreateListingPayload = {
  skill_id: string;
  version_id?: string;
  source_type?: string;
  trust_level?: "untrusted" | "community" | "official";
  display_name?: string;
  display_description?: string;
  tags?: string[];
};

export type UpdateListingPayload = {
  status?: "draft" | "archived";
  display_name?: string;
  display_description?: string;
  tags?: string[];
  trust_level?: "untrusted" | "community" | "official";
};

export type InstallSkillPayload = {
  pin_version?: boolean;
};

export async function listMarketListings(filters?: {
  keyword?: string;
  tag?: string;
  include_all?: boolean;
}): Promise<MarketListing[]> {
  return requestJson<MarketListing[]>(
    withQuery("/market/listings", {
      keyword: filters?.keyword,
      tag: filters?.tag,
      include_all: filters?.include_all ? "true" : undefined,
    }),
  );
}

export async function createMarketListing(
  payload: CreateListingPayload,
): Promise<{ listing_id: string }> {
  return requestJson<{ listing_id: string }>("/market/listings", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateMarketListing(
  listingId: string,
  payload: UpdateListingPayload,
): Promise<MarketListing> {
  return requestJson<MarketListing>(`/market/listings/${listingId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function installMarketSkill(
  listingId: string,
  payload?: InstallSkillPayload
): Promise<SkillInstall> {
  return requestJson<SkillInstall>(`/market/listings/${listingId}/install`, {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export async function uninstallMarketSkill(installId: string): Promise<{ install_id: string; status: string }> {
  return requestJson<{ install_id: string; status: string }>(`/market/installs/${installId}`, {
    method: "DELETE",
  });
}

export async function listMyInstalls(): Promise<SkillInstall[]> {
  return requestJson<SkillInstall[]>("/market/installs");
}

// ─── GitHub Import ──────────────────────────────────────────────────

export type SkillSource = {
  source_id: string;
  owner: string;
  repo: string;
  branch: string;
  path: string;
  label?: string;
  builtin?: boolean;
};

export type SkillEntry = {
  skill_path: string;
  name: string;
  download_url?: string;
  is_bundle: boolean;
  has_scripts: boolean;
  has_references: boolean;
  has_assets: boolean;
  file_count: number;
};

export type PreviewResponse = {
  skill_path: string;
  resolved_ref: string;
  frontmatter: Record<string, unknown>;
  body_preview: string;
  raw_size: number;
  is_bundle: boolean;
  compatibility_preview: {
    status: string;
    suggested_runtime_mode: string;
    suggested_execution_protocol?: string;
    required_capabilities: string[];
    network_requirement: boolean;
    notes: string[];
    bundle_manifest: Record<string, number>;
    script_manifest?: Array<{ path: string; runtime: string; top_level: boolean }>;
    entrypoint_hints?: string[];
  };
  bundle_summary: {
    file_count: number;
    has_scripts: boolean;
    has_references: boolean;
    has_assets: boolean;
  };
};

export type ImportFromGitHubPayload = {
  source_id: string;
  skill_path: string;
  runtime_mode?: "default" | "deep_agent";
  auto_publish?: boolean;
};

export type ImportResult = {
  skill_id: string;
  version_id: string;
  listing_id: string;
  package_id?: string | null;
  source_repo: string;
  source_path: string;
  source_ref: string;
  pack_format: string;
  is_bundle: boolean;
  compatibility_status: string;
  suggested_execution_protocol?: string;
  runtime_mode: string;
  execution_protocol?: string;
  auto_publish_failed: boolean;
  auto_publish_failure_reason?: string;
  post_commit_error?: string;
  required_dependencies?: string[];
  missing_dependencies?: string[];
};

export type RefreshResult = {
  listing_id: string;
  version_id: string;
  package_id?: string | null;
  source_ref: string;
  compatibility_status: string;
  suggested_runtime_mode: string;
  suggested_execution_protocol?: string;
  runtime_mode: string;
  execution_protocol?: string;
  pack_format: string;
  is_bundle: boolean;
  post_commit_error?: string;
  missing_dependencies?: string[];
};

// Source management

export async function listGitHubSources(): Promise<SkillSource[]> {
  return requestJson<SkillSource[]>("/market/github-sources");
}

export async function listGitHubSkills(
  sourceId: string,
): Promise<SkillEntry[]> {
  return requestJson<SkillEntry[]>(`/market/github-sources/${sourceId}/skills`);
}

export async function previewGitHubSkill(
  sourceId: string,
  skillPath: string,
): Promise<PreviewResponse> {
  return requestJson<PreviewResponse>(
    withQuery(`/market/github-sources/${sourceId}/preview`, { skill_path: skillPath }),
  );
}

// Import & governance

export async function importFromGitHub(
  payload: ImportFromGitHubPayload,
): Promise<ImportResult> {
  return requestJson<ImportResult>("/market/import-from-github", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function refreshListing(
  listingId: string,
  options?: { runtime_mode?: "default" | "deep_agent" }
): Promise<RefreshResult> {
  return requestJson<RefreshResult>(`/market/listings/${listingId}/refresh`, {
    method: "POST",
    body: JSON.stringify(options ?? {}),
  });
}

export async function publishListing(
  listingId: string,
  payload?: { version_id?: string }
): Promise<{ listing_id: string; version_id: string; status: "published" }> {
  return requestJson<{ listing_id: string; version_id: string; status: "published" }>(
    `/market/listings/${listingId}/publish`,
    {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    }
  );
}

export async function unpublishListing(
  listingId: string,
): Promise<{ listing_id: string; status: "draft" }> {
  return requestJson<{ listing_id: string; status: "draft" }>(
    `/market/listings/${listingId}/unpublish`,
    {
      method: "POST",
      body: JSON.stringify({}),
    }
  );
}

export async function revalidateListing(
  listingId: string,
): Promise<{ runtime_status: string; runtime_error_text?: string }> {
  return requestJson<{ runtime_status: string; runtime_error_text?: string }>(
    `/market/listings/${listingId}/revalidate`,
    {
      method: "POST",
      body: JSON.stringify({}),
    }
  );
}

// URL shortcut import — pure frontend URL parsing + forward to importFromGitHub()
// Supports:
//   clawhub.ai/{owner}/{skill}  → source_id=clawhub, skill_path={owner}/{skill}
//   github.com/{owner}/{repo}/tree/{branch}/{path}/{skill} → match against known sources

export type ParsedImportUrl = {
  source_id: string;
  skill_path: string;
};

export function parseImportUrl(url: string, sources: SkillSource[]): ParsedImportUrl | null {
  const normalizedUrl = url.trim().replace(/[?#].*$/, "");

  // ClawHub URL: https://clawhub.ai/{owner}/{skill}
  const clawMatch = normalizedUrl.match(/^https?:\/\/clawhub\.ai\/([^/]+)\/([^/]+)\/?$/);
  if (clawMatch) {
    return { source_id: "clawhub", skill_path: `${clawMatch[1]}/${clawMatch[2]}` };
  }

  // GitHub tree/blob URL: https://github.com/{owner}/{repo}/tree|blob/{branch}/{path-prefix}/{skill-path}
  const ghMatch = normalizedUrl.match(
    /^https?:\/\/github\.com\/([^/]+)\/([^/]+)\/(?:tree|blob)\/([^/]+)\/(.+?)\/?$/
  );
  if (ghMatch) {
    const [, owner, repo, , fullPath] = ghMatch;
    // Strip trailing SKILL.md or filename for blob URLs pointing to files
    const cleanPath = fullPath.replace(/\/SKILL\.md$/, "").replace(/\/[^/]+\.md$/, "");
    // Match against configured sources by owner/repo (ignore branch — user may paste commit hash URLs)
    for (const src of sources) {
      if (src.owner.toLowerCase() === owner.toLowerCase() && src.repo.toLowerCase() === repo.toLowerCase()) {
        // Extract skill_path relative to the source's path prefix
        const prefix = src.path ? src.path + "/" : "";
        if (cleanPath.startsWith(prefix)) {
          const skillPath = cleanPath.slice(prefix.length);
          if (skillPath) {
            return { source_id: src.source_id, skill_path: skillPath };
          }
        }
        // Also try if the clean path itself is the skill path
        return { source_id: src.source_id, skill_path: cleanPath };
      }
    }
  }

  return null;
}

export async function importRepoShortcutFromUrl(
  url: string,
  sources?: SkillSource[]
): Promise<ImportResult> {
  const parsed = parseImportUrl(url, sources ?? []);
  if (!parsed) {
    throw new ApiRequestError(
      400,
      "不支持的 URL 格式，请输入 ClawHub 或 GitHub 仓库链接",
      "invalid_url"
    );
  }
  return importFromGitHub(
    { source_id: parsed.source_id, skill_path: parsed.skill_path, auto_publish: false },
  );
}

// ─── General Tasks ──────────────────────────────────────────────────

export type GeneralTaskCreate = {
  run_id: string;
  status: "queued";
  engine_profile: "general_flexible";
  runtime_mode: "default" | "deep_agent" | "workflow";
  execution_protocol?: string;
};

export type GeneralTaskArtifact = {
  name: string;
  path: string;
  size_bytes: number;
};

export type GeneralTaskTrace = {
  steps: Array<{
    step: number;
    tool: string;
    command_summary: string;
    exit_code: number;
    duration_ms: number;
    timestamp: string;
  }>;
  total_llm_calls: number;
  total_duration_ms: number;
};

export type WorkflowTraceStep = {
  node_id: string;
  type?: string | null;
  skill_id?: string | null;
  skill_name?: string | null;
  output_key?: string | null;
  status: "success" | "failed" | string;
  branch?: "yes" | "no" | boolean | null;
  output?: string | null;
  error?: string | null;
  child_run_id?: string | null;
  artifacts?: GeneralTaskArtifact[];
  duration_ms?: number | null;
};

export type GeneralTaskDetail = {
  run_id: string;
  skill_id: string;
  user_id: string;
  status: RunStatus;
  engine_profile: "general_flexible";
  runtime_mode: "default" | "deep_agent" | "workflow";
  execution_protocol?: string;
  output?: string | null;
  error?: string | null;
  error_stage?: string | null;
  artifacts: GeneralTaskArtifact[];
  warnings: string[];
  trace?: GeneralTaskTrace | null;
  workflow_trace?: WorkflowTraceStep[] | null;
  trace_version?: string | null;
  events?: Array<Record<string, unknown>>;
  started_at?: string | null;
  ended_at?: string | null;
  duration_ms?: number | null;
  created_at: string;
  /** Host-projected KB sources this run adopted; absent when it used none. */
  knowledge_grounding?: import("@/lib/knowledge-grounding").KnowledgeGrounding | null;
};

export async function createGeneralTask(payload: {
  skill_id: string;
  input_text: string;
  input_files?: string[];
  options?: Record<string, unknown>;
  safe_mode?: boolean;
}): Promise<GeneralTaskCreate> {
  return requestJson<GeneralTaskCreate>("/general-tasks", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getGeneralTask(runId: string): Promise<GeneralTaskDetail> {
  return requestJson<GeneralTaskDetail>(`/general-tasks/${runId}`);
}

export async function cancelSavedVersionPreview(runId: string): Promise<{
  run_id: string;
  status: string;
  /** The run really is over. Only ever true for a run that had not started. */
  cancelled: boolean;
  /**
   * The stop was recorded. A run already executing stays `running` until the
   * worker observes this and writes the real stop time itself, so "requested"
   * and "stopped" stay distinguishable.
   */
  cancel_requested?: boolean;
  cancel_requested_at?: string | null;
}> {
  return requestJson(`/skill-editor/previews/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
  });
}

/**
 * Saved-version preview status.
 *
 * Preview runs are recorded with run_purpose=studio_eval, which
 * `/general-tasks/{run_id}` cannot see (it reads a production-only view), so
 * polling must use this owner-scoped Studio endpoint instead.
 */
export type PacketTrialStageCode = 'background_select' | 'source_read' | 'narrative' | 'judgement' | 'followup' | 'summarizing';
export type PacketTrialStage = {
  code: PacketTrialStageCode; label: string; state: 'pending' | 'running' | 'completed' | 'not_required' | 'stopped';
  segments?: {total: number; completed: number; failed: number; running: number; pending: number} | null;
  pages?: {total: number; completed: number; failed: number; running: number; pending: number} | null;
  requested_pages?: number; response_pages?: number;
};
export type PacketTrialProgress = {
  schema_version: 'packet-progress/v1'; basis: 'persisted_execution_ledger'; run_status: RunStatus;
  stage: PacketTrialStageCode | 'waiting' | 'finished' | 'stopped'; label: string; stages: PacketTrialStage[];
  completion?: unknown; result_saved?: boolean; notice: string;
};
export type SavedVersionPreviewDetail<TOutput = import("@/components/skill-run/PatientRecordReport").PatientRecordReportValue | import("@/components/skill-run/CheckItemsReport").CheckItemsReportValue> = {
  technical_access?: boolean;
  /** Model tokens this trial (and its child runs) recorded; null when none were recorded. */
  model_usage?: { calls: number; tokens: number } | null;
  workspace_attempt?: { current?: boolean; purpose?: string };
  workspace_result?: import("@/components/skill-run/CheckItemsReport").CheckItemsReportValue;
  answer_notice?: string;
  answer_diagnostics?: string[];
  patient_record_report_view?: import("@/components/skill-run/PatientRecordReport").PatientRecordReportValue | null;
  item_review_report_hash?: string;
  business_stages?: BusinessRunStage[];
  result_completion?: import('./check-result-completion').CheckCompletionValue;
  result_view_source?: 'author' | 'legacy' | null;
  result_view?: AuthorResultView | null;
  skill_version_snapshot?: { skill_id?: string; skill_version_id?: string; version_label?: string; reference_basis_hash?: string; workflow_cards_display_snapshot?: WorkflowCardsDisplaySnapshot } | null;
  output_object?: TOutput | null;
  run_id: string;
  skill_id: string;
  skill_version_id: string;
  status: RunStatus;
  runtime_mode: GeneralTaskDetail["runtime_mode"];
  execution_protocol?: string | null;
  run_purpose: "studio_eval";
  output?: string | null;
  /** Reader-facing failure message. Authorized diagnostics are separate. */
  error_text?: string | null;
  error_stage?: string | null;
  artifacts: GeneralTaskArtifact[];
  warnings: string[];
  trace?: GeneralTaskTrace | null;
  workflow_trace?: WorkflowTraceStep[] | null;
  events?: Array<Record<string, unknown>>;
  packet_progress?: PacketTrialProgress | null;
  trace_version?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
  duration_ms?: number | null;
  created_at?: string | null;
  cancel_requested_at?: string | null;
  knowledge_grounding?: GeneralTaskDetail["knowledge_grounding"];
};

export type SavedVersionPreviewHistoryItem = Pick<SavedVersionPreviewDetail, "run_id" | "status" | "started_at" | "created_at"> & {
  archived_at?: string | null;
  can_archive?: boolean;
};
export function listSavedVersionPreviews(skillId: string, versionId: string, page = 1, signal?: AbortSignal, archived = false) {
  return requestJson<{items: SavedVersionPreviewHistoryItem[]; total: number; page_size: number}>(withQuery(
    `/skill-editor/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/previews`,
    { page, archived: archived ? "true" : undefined }), {signal});
}

export async function getSavedVersionPreview(runId: string, signal?: AbortSignal): Promise<SavedVersionPreviewDetail> {
  const { reader_error_text, ...detail } = await requestJson<SavedVersionPreviewDetail & { reader_error_text?: string }>(
    `/skill-editor/previews/${encodeURIComponent(runId)}`,
    { signal },
  );
  return reader_error_text ? { ...detail, error_text: reader_error_text } : detail;
}

export async function listAudits(
  query?: AuditQuery
): Promise<{ items: AuditItem[]; total: number; page: number; page_size: number }> {
  return requestJson(withQuery("/audits", query ?? {}));
}

export type AuditSkill = { skill_id: string; skill_name: string };

export function listAuditSkills(kind: "general" | "review"): Promise<AuditSkill[]> {
  return requestJson(withQuery("/audits/skills", { kind }));
}

// --- MCP Audit ---

export type McpAuditItem = {
  audit_id: string;
  im_platform: string;
  im_user_id: string;
  mcp_tool_name: string;
  source_skill?: string | null;
  result_status: string;
  error_code?: string | null;
  run_id?: string | null;
  matched_skill_id?: string | null;
  skill_match_method?: string | null;
  duration_ms?: number | null;
  created_at: string;
};

export async function listMcpAudits(
  query?: { status?: string; tool_name?: string; date_from?: string; date_to?: string; page?: number; page_size?: number }
): Promise<{ items: McpAuditItem[]; total: number; page: number; page_size: number }> {
  return requestJson(withQuery("/audits/mcp", query ?? {}));
}

// --- General Task Audit ---

export type GeneralTaskAuditItem = {
  result_status_facts?: import("./run-result-status").RunResultFacts | null;
  operator_display_name?: string | null;
  object_display_name?: string | null;
  run_id: string;
  skill_id?: string | null;
  skill_version_id?: string | null;
  user_id: string;
  status: string;
  runtime_mode?: string | null;
  error_text?: string | null;
  error_stage?: string | null;
  duration_ms?: number | null;
  started_at?: string | null;
  ended_at?: string | null;
  created_at: string;
  skill_name?: string | null;
  skill_code?: string | null;
};

export async function listGeneralTaskAudits(
  query?: { status?: string; result_status?: import("./run-result-status").RunResultStatusKey;
    skill_id?: string; skill_version_id?: string; date_from?: string; date_to?: string; page?: number; page_size?: number }
): Promise<{ items: GeneralTaskAuditItem[]; total: number; page: number; page_size: number }> {
  return requestJson(withQuery("/audits/general-tasks", query ?? {}));
}

export async function listDocumentAccessAudits(
  query?: DocumentAccessAuditQuery
): Promise<{ items: DocumentAccessAuditItem[]; total: number; page: number; page_size: number }> {
  return requestJson(withQuery("/audits/document-access", query ?? {}));
}

// ─── Feature Flags ───────────────────────────────────────────────────

export type FeatureFlags = {
  chat: boolean;
  chat_artifacts: boolean;
  default_agent_chat: boolean;
  mcp: boolean;
  skill_studio: boolean;
  studio_max_files: number;
  scheduler: boolean;
  skill_market: boolean;
  general_engine: boolean;
  system_kb_tab: boolean;
  product_shell_v1: boolean;
  agent_catalog_v1: boolean;
  launch_input_validator: boolean;
  launch_contract_v2_infer: boolean;
  selected_skill_snapshot_v1: boolean;
  retry_inherit_snapshot: boolean;
  general_workflow_v2: boolean;
  kb_pdf_engine_router_enabled: boolean;
  vlm_ocr_enabled: boolean;
  model_registry_enabled: "false" | "shadow" | "true";
};

const AUDITED_FLAG_DEFAULTS = safeFeatureFlagDefaults();
const DEFAULT_FLAGS: FeatureFlags = {
  chat: AUDITED_FLAG_DEFAULTS.chat as boolean,
  chat_artifacts: AUDITED_FLAG_DEFAULTS.chat_artifacts as boolean,
  default_agent_chat: AUDITED_FLAG_DEFAULTS.default_agent_chat as boolean,
  mcp: AUDITED_FLAG_DEFAULTS.mcp as boolean,
  skill_studio: AUDITED_FLAG_DEFAULTS.skill_studio as boolean,
  studio_max_files: 8,
  scheduler: AUDITED_FLAG_DEFAULTS.scheduler as boolean,
  skill_market: AUDITED_FLAG_DEFAULTS.skill_market as boolean,
  general_engine: AUDITED_FLAG_DEFAULTS.general_engine as boolean,
  system_kb_tab: AUDITED_FLAG_DEFAULTS.system_kb_tab as boolean,
  product_shell_v1: AUDITED_FLAG_DEFAULTS.product_shell_v1 as boolean,
  agent_catalog_v1: AUDITED_FLAG_DEFAULTS.agent_catalog_v1 as boolean,
  launch_input_validator: AUDITED_FLAG_DEFAULTS.launch_input_validator as boolean,
  launch_contract_v2_infer: AUDITED_FLAG_DEFAULTS.launch_contract_v2_infer as boolean,
  selected_skill_snapshot_v1: AUDITED_FLAG_DEFAULTS.selected_skill_snapshot_v1 as boolean,
  retry_inherit_snapshot: AUDITED_FLAG_DEFAULTS.retry_inherit_snapshot as boolean,
  general_workflow_v2: AUDITED_FLAG_DEFAULTS.general_workflow_v2 as boolean,
  kb_pdf_engine_router_enabled: AUDITED_FLAG_DEFAULTS.kb_pdf_engine_router_enabled as boolean,
  vlm_ocr_enabled: AUDITED_FLAG_DEFAULTS.vlm_ocr_enabled as boolean,
  model_registry_enabled: AUDITED_FLAG_DEFAULTS.model_registry_enabled as "false" | "shadow" | "true",
};
const FEATURE_FLAGS_FRESH_MS = 5 * 60 * 1000;
const FEATURE_FLAGS_LAST_KNOWN_GOOD_MS = 24 * 60 * 60 * 1000;
let featureFlagsCache: { flags: FeatureFlags; expiresAt: number; staleUntil: number } | null = null;
let featureFlagsInflight: Promise<FeatureFlagsFetchResult> | null = null;

export type FeatureFlagsFetchResult = {
  flags: FeatureFlags;
  available: boolean;
  fromCache: boolean;
  statusUnknown: boolean;
  source: "fresh" | "last_known_good" | "safe_default";
};

export const CHAT_FEATURE_UNAVAILABLE_MESSAGE = "对话暂不可用";

async function fetchFeatureFlagsFromApi(): Promise<FeatureFlags> {
  const resp = await fetch(`${API_BASE}/features`, { cache: "no-store" });
  if (!resp.ok) {
    throw new ApiRequestError(resp.status, "无法读取功能设置，请刷新后重试。");
  }
  const payload = await resp.json();
  return { ...DEFAULT_FLAGS, ...payload };
}

export async function getFeatureFlagsResult(): Promise<FeatureFlagsFetchResult> {
  const now = Date.now();
  if (featureFlagsCache && featureFlagsCache.expiresAt > now) {
    return {
      flags: featureFlagsCache.flags,
      available: true,
      fromCache: true,
      statusUnknown: false,
      source: "fresh",
    };
  }
  if (featureFlagsInflight) {
    return featureFlagsInflight;
  }

  const staleCache = featureFlagsCache;
  featureFlagsInflight = fetchFeatureFlagsFromApi()
    .then((flags) => {
      const fetchedAt = Date.now();
      featureFlagsCache = {
        flags,
        expiresAt: fetchedAt + FEATURE_FLAGS_FRESH_MS,
        staleUntil: fetchedAt + FEATURE_FLAGS_LAST_KNOWN_GOOD_MS,
      };
      return {
        flags,
        available: true,
        fromCache: false,
        statusUnknown: false,
        source: "fresh" as const,
      };
    })
    .catch(() => {
      const fallback = resolveFeatureFlagFetchFailure(staleCache, DEFAULT_FLAGS, Date.now());
      return {
        flags: fallback.flags,
        available: false,
        fromCache: fallback.fromCache,
        statusUnknown: true,
        source: fallback.source,
      };
    })
    .finally(() => {
      featureFlagsInflight = null;
    });

  return featureFlagsInflight;
}

export function peekFeatureFlagsResult(): FeatureFlagsFetchResult | null {
  const now = Date.now();
  if (!featureFlagsCache || featureFlagsCache.expiresAt <= now) {
    return null;
  }
  return {
    flags: featureFlagsCache.flags,
    available: true,
    fromCache: true,
    statusUnknown: false,
    source: "fresh",
  };
}

export async function getFeatureFlags(): Promise<FeatureFlags> {
  const result = await getFeatureFlagsResult();
  return result.flags;
}

/** Server-side feature flag fetch (no auth needed, no-store cache). Fail-closed on error. */
export async function getFeatureFlagsServerSide(): Promise<FeatureFlags> {
  try {
    const base = (process.env.API_INTERNAL_URL ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1").replace(/\/$/, "");
    const resp = await fetch(`${base}/features`, { cache: "no-store" });
    if (!resp.ok) return DEFAULT_FLAGS;
    return { ...DEFAULT_FLAGS, ...(await resp.json()) };
  } catch {
    return DEFAULT_FLAGS;
  }
}

// ─── Chat ────────────────────────────────────────────────────────────

export type ArtifactContentType = "markdown" | "html" | "code" | "text" | "svg";

export type ArtifactSourceType = "ai_generated" | "job_run";

/** Minimal artifact meta embedded in chat responses / tool_result JSON. */
export type ArtifactMeta = {
  artifact_id: string;
  title: string;
  content_type: ArtifactContentType;
  current_version: number;
  editable: boolean;
  source_type: ArtifactSourceType;
};

export type ComposerPolicy = {
  can_send: boolean;
  reason_code?: string;
  reason?: string;
  latest_target?: { kind: 'distilled_document'; document_id: string } | { kind: 'document_set'; document_ids: string[] };
};

export type ChatSession = {
  chat_skill_launch_supported?: boolean;
  composer_policy?: ComposerPolicy;
  matched_message_id?: string | null;
  match_snippet?: string;
  matched_at?: string | null;
  source_qa_enabled?: boolean;
  label_library_qa_available?: boolean;
  source_qa_preferences?: { default?: string } | null;
  session_id: string;
  title: string;
  user_id: string;
  model_name?: string | null;
  session_type?: "patient_record" | "chat" | "knowledge_query" | "scheduled_notify" | "pinned_skill";
  pinned_skill_id?: string | null;
  pinned_inputs_json?: string | null;
  artifactsEnabled?: boolean;
  status: string;
  message_count: number;
  last_message_at?: string | null;
  created_at: string;
  updated_at: string;
  default_skill_id?: string | null;
  default_skill_name?: string | null;
  default_skill_status?: "active" | "unavailable" | null;
  document_context_json?: string | null;
  controlled_publication_contract_json?: Record<string, unknown> | string | null;
  runtime_kind?: "legacy" | "pi_v1";
  runtime_lifecycle_state?: "open" | "resetting" | "deleting" | "lifecycle_failed";
  runtime_assigned_at?: string | null;
};

export type ApiChatMessage = {
  composerRecord?: { encounter_id: string; version_id: string; label: string; source_turn_id: string };
  messageType?: 'skill_run_request' | 'skill_run_card';
  skillRunCard?: ChatSkillRunCardData;
  id: string;
  role: "user" | "assistant";
  content: string;
  hasArtifact?: boolean;
  modelReferenceAction?: { sourceMessageId: string; kind: "partial" | "insufficient_support" };
  modelReferenceSourceMessageId?: string;
  documentGroundedAnswer?: import("@/lib/document-grounded-chat").DocumentGroundedAnswer;
  documentFeedback?: import("@/lib/document-grounded-chat").DocumentFeedbackState;
  /** Exact Host-verified controlled excerpt restored from the committed row. */
  controlledExcerptPublication?: import("@/lib/document-grounded-chat").ControlledExcerptPublication;
  /** Every Host-verified local QFO publication owned by this one parent message. */
  evidenceAnswerOutcome?: "answered" | "partial" | "excerpt_only" | "insufficient_evidence" | "needs_clarification" | "execution_failed";
  controlledExcerptPublications?: import("@/lib/document-grounded-chat").ControlledExcerptPublication[];
  /** Persisted message row that owns controlledExcerptPublication. */
  controlledExcerptMessageId?: string;
  /** Optional UI-only organization; never evidence or model context. */
  evidenceDisplay?: unknown;
  /** Known controlled result whose exact contract version is unsupported. */
  controlledExcerptUnavailable?: {
    status: "unsupported_controlled_publication";
    schema_version: string;
  };
  /** Host-verified KB sources adopted by this answer (see chat_message_adapter). */
  knowledgeGrounding?: import("@/lib/knowledge-grounding").KnowledgeGrounding;
  /**
   * The exact persisted `chat_messages.message_id` whose grounding was kept.
   *
   * Set only alongside `knowledgeGrounding`. Same-role rows merge into one UI
   * message, so the UI id names no row — the source preview endpoints need this
   * one instead, and its absence disables opening rather than guessing a row.
   */
  knowledgeGroundingMessageId?: string;
  /** Safe persisted Fast Answer route/status projection; no receipts or evidence payloads. */
  kbFastAnswer?: {
    status: string;
    answerMode: "fast_answer" | "evidence_first";
    selectedDocumentIds: string[];
    selectedCollectionIds: string[];
  };
  artifact_metas?: ArtifactMeta[];
  parts: Array<
    | { type: "text"; text: string }
    | {
        type: "tool-invocation";
        toolInvocation: {
          toolCallId: string;
          toolName: string;
          args: object;
          state: string;
          result?: string;
        };
      }
  >;
  createdAt?: string;
};

export type ChatInlineArtifact = {
  kind: "stored_html" | "stored_svg";
  artifact_type: "html" | "svg";
  title: string;
  run_id: string;
  filename: string;
  summary: string;
  size_bytes: number;
  source: "artifact_file" | "stdout_html" | string;
};

export type ChatSessionDetail = ChatSession & {
  messages: ApiChatMessage[];
  runProgressByToolCall?: Record<string, RunProgressState>;
  /** Server's current UTC time (ISO 8601) — used for heartbeat age calc. */
  server_now?: string;
};

/** Body for POST /chat/sessions/:id/messages */
export type SendChatMessageBody = {
  composer_record?: { encounter_id: string; version_id: string; label: string };
  composer_skill_mode?: 'prepare';
  composer_intent?: 'material_task';
  source_qa_mode?: "source_qa" | "enhanced";
  content: string;
  client_message_id?: string;
  controlled_output_mode?: "excerpt" | "explanation";
  document_answer_mode?: "document_only" | "model_general";
  requested_skill_id?: string;
  /**
   * Exact published version the 「在对话中使用」 handoff opened with. Only honoured
   * together with `requested_skill_id`; the host refuses the turn if that
   * version is not this Skill's, is unpublished, or is not runnable here.
   */
  requested_skill_version_id?: string;
  selection_source_turn_id?: string;
  file_ids?: string[];
  referenced_file_ids?: string[];
  selected_collection_ids?: string[];
  pinned_inputs?: Record<string, string>;
};

// ─── Pinned skill sessions ──────────────────────────────────────────

export async function createChatSession(
  titleOrOpts?: string | {
    title?: string;
    model_name?: string;
    default_skill_id?: string;
    session_type?: "patient_record" | "chat" | "knowledge_query";
  },
  modelName?: string,
): Promise<ChatSession> {
  const body: Record<string, unknown> = {};
  if (typeof titleOrOpts === "string" || titleOrOpts === undefined) {
    body.title = titleOrOpts || "";
    if (modelName) body.model_name = modelName;
  } else {
    if (titleOrOpts.title !== undefined) body.title = titleOrOpts.title;
    if (titleOrOpts.model_name !== undefined) body.model_name = titleOrOpts.model_name;
    if (titleOrOpts.default_skill_id !== undefined) {
      body.default_skill_id = titleOrOpts.default_skill_id;
    }
    if (titleOrOpts.session_type !== undefined) {
      body.session_type = titleOrOpts.session_type;
    }
  }
  const resp = await fetch(`${API_BASE}/chat/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...userHeaders() },
    body: JSON.stringify(body),
  });
  if (!resp.ok) throw await buildApiError(resp);
  return resp.json();
}

// ─── Unified chat artifacts v1 ──────────────────────────────────────

export type SessionArtifactSummary = {
  artifact_id: string;
  title: string;
  content_type: ArtifactContentType;
  source_type: ArtifactSourceType;
  current_version: number;
  has_user_edits: boolean;
  editable: boolean;
  previewable: boolean;
  size_bytes: number | null;
  created_at: string;
  updated_at: string;
  download_run_id: string | null;
  download_filename: string | null;
};

export type SessionUploadSummary = {
  file_id: string;
  filename: string;
  content_type: string;
  size_bytes: number | null;
  upload_action: "download" | "preview";
  created_at: string;
};

export type SessionArtifactsResponse = {
  artifacts: SessionArtifactSummary[];
  uploads: SessionUploadSummary[];
};

export type ArtifactContentResponse = {
  artifact_id: string;
  version_number: number;
  content_text: string;
  edit_source: "system" | "user_edit";
  edited_by_user_id: string | null;
  is_latest: boolean;
  created_at: string;
};

export type ArtifactVersionEntry = {
  version_number: number;
  edit_source: "system" | "user_edit";
  edited_by_user_id: string | null;
  base_version_number: number | null;
  created_at: string;
};

export type ArtifactVersionsResponse = {
  versions: ArtifactVersionEntry[];
  total: number;
  page: number;
  page_size: number;
};

export async function fetchSessionArtifacts(
  sessionId: string,
): Promise<SessionArtifactsResponse> {
  const resp = await fetch(
    `${API_BASE}/chat/sessions/${encodeURIComponent(sessionId)}/artifacts`,
    { headers: userHeaders() },
  );
  if (!resp.ok) throw await buildApiError(resp);
  return resp.json();
}

export async function retryChildArtifactDelivery(
  sessionId: string,
  childRunId: string,
): Promise<{
  ok: true;
  child_run_id: string;
  artifact_metas: ArtifactMeta[];
  already_delivered: boolean;
  recovered: boolean;
}> {
  return requestJson(
    `/chat/sessions/${encodeURIComponent(sessionId)}/child-runs/${encodeURIComponent(childRunId)}/retry-delivery`,
    { method: "POST", headers: userHeaders() },
  );
}

export async function fetchArtifactContent(
  artifactId: string,
  versionNumber?: number,
): Promise<ArtifactContentResponse> {
  const path = versionNumber !== undefined
    ? `/artifacts/${encodeURIComponent(artifactId)}/versions/${versionNumber}`
    : `/artifacts/${encodeURIComponent(artifactId)}/content`;
  const resp = await fetch(`${API_BASE}${path}`, { headers: userHeaders() });
  if (!resp.ok) throw await buildApiError(resp);
  return resp.json();
}

export async function fetchArtifactVersions(
  artifactId: string,
  page = 1,
  pageSize = 20,
): Promise<ArtifactVersionsResponse> {
  const resp = await fetch(
    `${API_BASE}/artifacts/${encodeURIComponent(artifactId)}/versions?page=${page}&page_size=${pageSize}`,
    { headers: userHeaders() },
  );
  if (!resp.ok) throw await buildApiError(resp);
  return resp.json();
}

export async function saveArtifactEdit(
  artifactId: string,
  contentText: string,
  baseVersionNumber: number,
): Promise<{
  version_id: string;
  version_number: number;
  edit_source: "user_edit";
  edited_by_user_id: string;
  base_version_number: number;
  created_at: string;
}> {
  const resp = await fetch(
    `${API_BASE}/artifacts/${encodeURIComponent(artifactId)}/versions`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", ...userHeaders() },
      body: JSON.stringify({
        content_text: contentText,
        base_version_number: baseVersionNumber,
      }),
    },
  );
  if (!resp.ok) throw await buildApiError(resp);
  return resp.json();
}

export async function downloadSessionUpload(
  sessionId: string,
  fileId: string,
  suggestedName?: string,
): Promise<void> {
  const resp = await fetch(
    `${API_BASE}/chat/sessions/${encodeURIComponent(sessionId)}/uploads/${encodeURIComponent(fileId)}/download`,
    { headers: userHeaders() },
  );
  if (!resp.ok) throw await buildApiError(resp);
  const blob = await resp.blob();
  // Parse Content-Disposition for the real filename (RFC 5987 → filename=)
  let filename = suggestedName || "file";
  const disposition = resp.headers.get("Content-Disposition") || "";
  const starMatch = disposition.match(/filename\*=UTF-8''([^\s;]+)/i);
  if (starMatch) {
    try {
      filename = decodeURIComponent(starMatch[1]);
    } catch {
      /* keep fallback */
    }
  } else {
    const basicMatch = disposition.match(/filename="?([^";]+)"?/);
    if (basicMatch) filename = basicMatch[1];
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export async function updateSessionDefaultSkill(
  sessionId: string,
  skillId: string | null,
): Promise<{
  session_id: string;
  default_skill_id: string | null;
  default_skill_name: string | null;
  default_skill_status: "active" | "unavailable" | null;
}> {
  const resp = await fetch(
    `${API_BASE}/chat/sessions/${encodeURIComponent(sessionId)}/default-skill`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...userHeaders() },
      body: JSON.stringify({ skill_id: skillId }),
    },
  );
  if (!resp.ok) throw await buildApiError(resp);
  return resp.json();
}

export async function listChatSessions(
  limit = 50,
  offset = 0,
  q?: string,
): Promise<{ items: ChatSession[]; total: number; has_more?: boolean }> {
  const resp = await fetch(
    `${API_BASE}/chat/sessions?limit=${limit}&offset=${offset}${q === undefined ? "" : `&q=${encodeURIComponent(q)}`}`,
    { headers: userHeaders() }
  );
  if (!resp.ok) throw await buildApiError(resp);
  return resp.json();
}

export async function requestChatModelReference(sessionId: string, sourceMessageId: string): Promise<{ message_id: string; state: string }> {
  return requestJson(`/chat/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(sourceMessageId)}/model-reference`, { method: "POST" });
}

export async function getChatSession(
  sessionId: string
): Promise<ChatSessionDetail> {
  const resp = await fetch(`${API_BASE}/chat/sessions/${sessionId}`, {
    headers: userHeaders(),
  });
  if (!resp.ok) throw new ApiRequestError(resp.status, resp.status === 403 ? "你没有权限查看此对话，请切换账号或联系对话所有者。" : resp.status === 404 ? "此对话不存在或已删除。" : "加载对话失败，请稍后重试。");
  return resp.json();
}

export type ChatModel = {
  id: string;
  name: string;
  default: boolean;
};

export type ChatModelCatalog = {
  chat_skill_launch_supported?: boolean;
  source_qa_enabled?: boolean;
  source_qa_default_enabled?: boolean;
  label_library_qa_available?: boolean;
  runtime_kind: "legacy" | "pi_v1";
  selection_locked: boolean;
  models: ChatModel[];
};

const CHAT_RUNTIME_ERROR_MESSAGES: Record<string, string> = {
  source_qa_requires_text_only_request: "本次包含材料或处理任务，不能使用资料问答核验。请保留材料重新发送，或先选择处理技能。",
  source_qa_disabled: "当前账号暂不能使用资料问答核验，请切换核验方式后重试。",
  source_qa_mode_invalid: "核验方式无效，请刷新页面后重新选择。",
  skill_materials_required: "请先选择技能并补齐材料，再发送处理任务。",
  agent_default_runtime_not_ready: "Agent Runtime 尚未就绪",
  agent_default_chat_disabled: "普通 Agent 对话当前已停用",
  agent_default_session_provision_failed: "Agent Runtime 暂时无法创建会话",
  legacy_default_agent_removed: "这是本地旧测试会话，现为只读；历史内容仍可查看和管理",
  chat_session_runtime_unsupported: "会话运行状态冲突，已阻止发送",
  notification_session_user_send_forbidden: "定时任务通知会话不接受手动消息",
  chat_session_fast_answer_not_allowed: "普通 AI 助手会话不能切换为快速查证，请从知识入口新建查证会话",
  knowledge_query_agent_handoff_required: "快速查证会话不能切换为 AI 助手，请使用“基于这些来源创建任务”",
};

export function chatRuntimeErrorMessage(error: unknown, fallback = "Agent Runtime 暂不可用"): string {
  const values = error instanceof ApiRequestError
    ? [error.error_code, error.detail, error.message]
    : [error instanceof Error ? error.message : String(error ?? "")];
  const text = values.filter(Boolean).join(" ");
  for (const value of values) {
    const reviewFailure = chatReviewFailureMessage(value);
    if (reviewFailure) return reviewFailure;
  }
  if (text.includes("document_source_context_mismatch") || text.includes("document_composable_scope_drift")) {
    return "本会话绑定的资料版本已失效或发生变化。请从知识库重新点击“问原文”建立新会话；不会自动改用新版或其他资料。";
  }
  if (text.includes("document_composable_runtime_unavailable")) return "原生资料问答当前不可用，已停止新生成；不会降回旧问答路径。";
  if (text.includes("document_composable_scope_extension_forbidden")) return "本会话仅查询创建时绑定的当前文档，不接受其他资料、附件或 Skill。需要组合任务请使用普通 Chat。";
  for (const [code, message] of Object.entries(CHAT_RUNTIME_ERROR_MESSAGES)) {
    if (text.includes(code)) return message;
  }
  return text.trim() || fallback;
}

export function isResidualLegacyOrdinarySession(session: Pick<
  ChatSession,
  "runtime_kind" | "session_type" | "pinned_skill_id" | "document_context_json"
>): boolean {
  return session.runtime_kind === "legacy"
    && (session.session_type == null || session.session_type === "chat")
    && !session.pinned_skill_id
    && !session.document_context_json;
}

export async function listChatModels(options?: { sessionId?: string }): Promise<ChatModelCatalog> {
  const query = options?.sessionId
    ? `?session_id=${encodeURIComponent(options.sessionId)}`
    : "";
  const resp = await fetch(`${API_BASE}/chat/models${query}`, {
    headers: userHeaders(),
  });
  if (!resp.ok) throw await buildApiError(resp);
  return resp.json();
}

export type ChatLifecycleOperation = {
  operation_id: string;
  action: "reset" | "delete";
  state: string;
  status_url: string;
  error_code?: string | null;
};

function newIdempotencyKey(): string {
  return typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `chat-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export async function clearChatMessages(
  sessionId: string,
  afterSeq?: number,
  idempotencyKey = newIdempotencyKey(),
): Promise<ChatLifecycleOperation | null> {
  const url = afterSeq != null
    ? `${API_BASE}/chat/sessions/${sessionId}/messages?after_seq=${afterSeq}`
    : `${API_BASE}/chat/sessions/${sessionId}/messages`;
  const resp = await fetch(url, {
    method: "DELETE",
    headers: { ...userHeaders(), "Idempotency-Key": idempotencyKey },
  });
  if (!resp.ok) throw new ApiRequestError(resp.status, "Failed to clear messages");
  return resp.status === 202 ? resp.json() : null;
}

export async function updateChatSession(
  sessionId: string,
  data: { title?: string; status?: string; model_name?: string }
): Promise<ChatSession> {
  const resp = await fetch(`${API_BASE}/chat/sessions/${sessionId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...userHeaders() },
    body: JSON.stringify(data),
  });
  if (!resp.ok) throw new ApiRequestError(resp.status, "Failed to update session");
  return resp.json();
}

export async function deleteChatSession(
  sessionId: string,
  idempotencyKey = newIdempotencyKey(),
): Promise<ChatLifecycleOperation | null> {
  const resp = await fetch(`${API_BASE}/chat/sessions/${sessionId}`, {
    method: "DELETE",
    headers: { ...userHeaders(), "Idempotency-Key": idempotencyKey },
  });
  if (!resp.ok) throw new ApiRequestError(resp.status, "Failed to delete session");
  return resp.status === 202 ? resp.json() : null;
}

export type ChatBulkDeleteResponse = {
  accepted_count: number;
  deleted_count: number;
  pending_count: number;
  operations: Array<{ session_id: string; operation_id: string }>;
};

export async function clearChatSessions(
  idempotencyKey = newIdempotencyKey(),
): Promise<ChatBulkDeleteResponse> {
  const resp = await fetch(`${API_BASE}/chat/sessions`, {
    method: "DELETE",
    headers: { ...userHeaders(), "Idempotency-Key": idempotencyKey },
  });
  if (!resp.ok) throw new ApiRequestError(resp.status, "Failed to clear sessions");
  return resp.json();
}

export async function getChatLifecycleOperation(
  sessionId: string,
  operationId: string,
): Promise<ChatLifecycleOperation> {
  return requestJson(`/chat/sessions/${encodeURIComponent(sessionId)}/lifecycle-operations/${encodeURIComponent(operationId)}`, {
    headers: userHeaders(),
  });
}

/** Adapter: backend ApiChatMessage → AI SDK v4 Message (createdAt string → Date) */
export function toInitialMessages(
  apiMessages: ApiChatMessage[]
): Array<Omit<ApiChatMessage, "createdAt"> & { createdAt?: Date }> {
  return apiMessages.map((m) => ({
    ...m,
    createdAt: m.createdAt ? new Date(m.createdAt) : undefined,
  }));
}

/** Chat API base URL for useChat */
export const CHAT_API_BASE = API_BASE;

function encodePathPreservingSlashes(path: string): string {
  return path
    .split("/")
    .filter((segment) => segment.length > 0)
    .map((segment) => encodeURIComponent(segment))
    .join("/");
}

async function buildApiError(response: Response): Promise<ApiRequestError> {
  let raw: unknown = null;
  try {
    raw = await response.json();
  } catch {
    raw = null;
  }
  const fallback = response.statusText || "request failed";
  const info = getApiErrorInfo(raw);
  const message = isApiEnvelope(raw)
    ? raw.error?.message || info.detail || fallback
    : info.detail || fallback;
  return new ApiRequestError(
    response.status,
    message,
    info.error_code ?? (isApiEnvelope(raw) ? raw.error?.code : undefined),
    info.detail,
    info.raw_detail,
  );
}

export async function fetchChatArtifactText(runId: string, filename: string): Promise<string> {
  const encodedRunId = encodeURIComponent(runId);
  const encodedPath = encodePathPreservingSlashes(filename);
  const response = await fetch(`${API_BASE}/chat/artifacts/${encodedRunId}/${encodedPath}`, {
    headers: userHeaders(),
  });
  if (!response.ok) {
    throw await buildApiError(response);
  }
  return response.text();
}

export async function downloadChatArtifact(
  runId: string,
  filename: string,
  suggestedName?: string,
): Promise<void> {
  const encodedRunId = encodeURIComponent(runId);
  const encodedPath = encodePathPreservingSlashes(filename);
  const response = await fetch(
    `${API_BASE}/chat/artifacts/${encodedRunId}/${encodedPath}?download=1`,
    { headers: userHeaders() },
  );
  if (!response.ok) {
    throw await buildApiError(response);
  }
  const blob = await response.blob();
  const downloadName = suggestedName || filename.split("/").pop() || "artifact";
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = downloadName;
  link.click();
  URL.revokeObjectURL(url);
}

export async function downloadControlledPublication(
  sessionId: string,
  messageId: string,
): Promise<void> {
  const response = await fetch(
    `${API_BASE}/chat/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/controlled-publication-export`,
    { headers: userHeaders() },
  );
  if (!response.ok) throw await buildApiError(response);
  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = match?.[1] || `controlled-publication-${messageId}.txt`;
  link.click();
  URL.revokeObjectURL(url);
}

// ─── Library Files & Folders ─────────────────────────────────────────

/**
 * How usable a document's *served* index is right now.
 *
 * This is deliberately separate from `index_status`, whose `'success'` still
 * covers `ready_with_warnings` so that every existing readiness/recall consumer
 * keeps treating a warned document as usable. The UI must read availability and
 * warning codes from these fields and never re-derive them from `index_status`,
 * and must never write a display word back into `index_status`.
 *
 * - `processing` — an ingest is in flight
 * - `ready` — served, no caveats
 * - `ready_with_warnings` — served, but something degraded (e.g. table
 *   structure was never verified because OCR is not authorized)
 * - `deferred` — accepted but intentionally not queued (ingest is paused)
 * - `failed` — terminal failure with no previously served version
 */
export type DocumentAvailabilityState =
  | "processing"
  | "ready"
  | "ready_with_warnings"
  | "deferred"
  | "failed";

/** `index_status` value reserved for the paused/deferred contract. */
export const INDEX_STATUS_INGEST_DEFERRED = "ingest_deferred";

export type LibraryFile = {
  document_quality?: LibraryDocumentQuality | null;
  parse_progress?: DocumentParseProgress | null;
  file_id: string;
  original_name: string;
  file_size_bytes: number;
  visibility_scope: "system" | "shared" | "user";
  owner_user_id: string;
  folder_id: string | null;
  source_channel: string;
  /** Raw capability attachment; no knowledge processing was requested. */
  is_authoring_attachment?: boolean;
  lifecycle_status: "active" | "archived" | "deleted";
  /** Server-resolved; the row must not infer 文档知识 state from other fields. */
  document_knowledge_summary?: DocumentKnowledgeSummary;
  /** Server-resolved canonical original-QA state, independent from 整理结果. */
  document_source_qa_summary?: DocumentSourceQaSummary;
  document_identity_conflict?: {code: string; message: string; filename_subject: string; body_subject: string} | null;
  created_at: string;
  doc_id: string | null;
  doc_type: string | null;
  parse_status: string | null;
  index_status: string | null;
  parse_strategy?: string | null;
  is_searchable: boolean;
  availability_state?: DocumentAvailabilityState | null;
  ingest_warning_codes?: string[];
  excluded_page_numbers?: number[];
  active_parse_run_id?: string | null;
  active_retrieval_projection_id?: string | null;
  text_supplement_summary?: SupplementSummary;
  latest_parse_run_id?: string | null;
  document_structure_summary?: {
    status: "ready" | "unavailable";
    page_semantics?: "physical_page" | "logical_partition" | string | null;
    block_count: number;
    table_count: number;
    table_cell_count: number;
    matrix_safe_table_count?: number;
    limited_table_count?: number;
    untrusted_table_count?: number;
    figure_count?: number;
    structured_figure_count?: number;
    figure_needs_review_count?: number;
    warning_count: number;
  } | null;
  has_newer_attempt?: boolean;
  /** Most recent ingest request for this doc, batch-looked-up by doc_id. */
  latest_ingest_request_status?: string | null;
  latest_ingest_stage?: string | null;
  latest_ingest_failure_code?: string | null;
  graph_status: string | null;
  storage_backend?: "local" | "virtual" | "s3" | "oss" | "minio" | string | null;
  storage_key?: string | null;
  storage_status?: "available" | "missing" | "unknown" | string | null;
  storage_last_checked_at?: string | null;
  storage_missing_detected_at?: string | null;
  stored_file_exists?: boolean | null;
  stored_file_error?: string | null;
};

export type LibraryDocumentQuality = {
  state: "needs_attention" | "reviewed_with_limits" | "clear" | "not_applicable";
  issues: Array<{
    code: string;
    title: string;
    description: string;
    action: "identity" | "content" | "supplement" | "reprocess" | "upload_clear_copy";
    pages?: number[];
    reviewable: boolean;
  }>;
  fingerprint: string;
  can_mark_reviewed: boolean;
  reviewed_at: string | null;
};

export type LibraryFileListResponse = {
  excluded_other_count?: number;
  items: LibraryFile[];
  total: number;
  page: number;
  page_size: number;
};

export type ParsedContentKind = "all" | "text" | "table" | "figure";

export type LibraryStructureCandidate = {
  repair_origin?: "failed_table" | "untrusted_table";
  repair_unavailable_reason?: string | null;
  raw_ocr_draft?: {
    draft_origin: "mineru_raw_unverified" | "identified_matrix_unverified";
    caption: string[];
    matrix: string[][];
    footnote: string[];
  } | null;
  candidate_kind: "table";
  status: "review_required" | string;
  candidate_hash: string;
  detector_version: string;
  parse_run_id: string;
  source_document_id?: string;
  source_file_sha256?: string;
  source_item_id: string;
  source_item_type: string;
  source_item_content_hash: string;
  page_no?: number | null;
  bbox?: number[] | null;
  bbox_space?: string | null;
  text: string;
  reason_codes: string[];
  derived_blocks: Array<{
    block_id: string;
    block_hash?: string;
    text_hash?: string;
  }>;
  raw_artifact_hash: string;
  document_ir_hash: string;
  visual_crop_bbox?: number[] | null;
  visual_suggestion?: {
    status: "suggested" | "review_required" | "failed" | "skipped" | string;
    reason?: string | null;
    asset_hash?: string | null;
    visual_crop_bbox?: number[] | null;
    validation?: {
      valid?: boolean;
      errors?: string[];
      warnings?: string[];
    };
    source_token_alignment?: {
      status?: "matched" | "review_required" | string;
      missing_from_visual?: string[];
      extra_in_visual?: string[];
      missing_source_text_tokens?: string[];
      extra_visual_text_tokens?: string[];
    };
    candidate?: {
      structure_kind?: "table" | "not_table" | "multiple_tables" | string;
      row_count?: number;
      column_count?: number;
      caption?: Array<{ text?: string }>;
      cells?: Array<{
        row_index?: number;
        column_index?: number;
        text?: string;
        rowspan?: number;
        colspan?: number;
        is_header?: boolean;
      }>;
      footnotes?: Array<{ text?: string }>;
      needs_human_review?: boolean;
      ambiguities?: string[];
    };
  } | null;
};

export type LibraryParsedContentItem = {
  kind: ParsedContentKind;
  id: string;
  text?: string;
  page_no?: number | null;
  page_order_index?: number | null;
  order_index?: number | null;
  bbox?: number[] | null;
  bbox_space?: string | null;
  source_kind?: "canonical_ir" | "generic_kb";
  source_ref?: Record<string, unknown>;
  role_hint?: string | null;
  source_boundary_status?: string | null;
  source_boundary_reason?: string | null;
  source_fragment_coverage_status?: "complete" | "partial" | "discarded" | string | null;
  caption?: string[];
  footnote?: string[];
  structure_status?: string | null;
  matrix_status?: "matrix_safe" | "available_with_limits" | "untrusted" | string;
  row_count?: number | null;
  column_count?: number | null;
  slot_map_hash?: string | null;
  slot_map_unknown_reasons?: string[];
  structure_html?: string;
  structure_html_hash?: string;
  hydrate_url?: string;
  figure_kind?: string;
  asset_ref?: string | null;
  asset_hash?: string | null;
  crop_transform?: Record<string, unknown> | null;
  graph_extraction_status?: "structured" | "needs_human_review" | "unsupported" | "parse_failed" | string;
  graph_review_status?: "unreviewed" | "accepted" | "rejected" | string;
  graph_hash?: string | null;
  qa_eligible?: boolean;
  node_count?: number;
  edge_count?: number;
  asset_url?: string;
  structure_candidate?: LibraryStructureCandidate | null;
  candidate_asset_url?: string | null;
};

export type LibraryDocumentStructureNode = {
  display_type: "node";
  structure_node_id: string;
  node_kind: string;
  parent_node_id?: string | null;
  label?: string | null;
  numbering?: string | null;
  level?: number | null;
  path: string[];
  eligibility?: string | null;
  source_kind?: string | null;
  start_page_no?: number | null;
  end_page_no?: number | null;
  child_count: number;
  span_conflicts: string[];
};

export type LibraryDocumentStructureUnit = {
  display_type: "unit";
  source_unit_id: string;
  unit_kind: string;
  unit_id: string;
  unit_order: number;
  section_node_id?: string | null;
  list_group_node_id?: string | null;
  semantic_group_node_id?: string | null;
  path: string[];
  resolution_status: string;
  unresolved_reason?: string | null;
  page_no?: number | null;
  role_hint?: string | null;
  source_boundary_status?: string | null;
  source_boundary_reason?: string | null;
  source_fragment_coverage_status?: "complete" | "partial" | "discarded" | string | null;
  retrieval_status?: string | null;
  retrieval_reason?: string | null;
  retrieval_chunk_count?: number;
  text_preview?: string | null;
  caption?: string[];
  matrix_status?: string | null;
};

export type LibraryDocumentStructurePage = {
  source_document_id: string;
  parse_run_id: string;
  annotation_id: string;
  projection_id: string;
  schema_versions: Record<string, string | null>;
  document_ir_hash: string;
  annotation_hash: string;
  projection_hash: string;
  metrics: Record<string, unknown>;
  evidence_state: "ready" | "partial_with_limits" | string;
  projection_summary: {
    child_chunk_count: number;
    semantic_parent_count: number;
    returned_unit_count: number;
    excluded_unit_count: number;
    partial_source_unit_count: number;
    chunk_policy: Record<string, unknown>;
    lexical_analyzer_version?: string | null;
  };
  total_nodes: number;
  total_units: number;
  nodes: LibraryDocumentStructureNode[];
  units: LibraryDocumentStructureUnit[];
  unresolved: LibraryDocumentStructureUnit[];
  next_cursor: string | null;
  generated_at: string;
};

export type LibraryParsedContentPage = {
  source_kind: "canonical_ir" | "generic_kb";
  source_document_id: string;
  document_id: string;
  parse_run_id: string | null;
  document_ir_hash: string | null;
  state: string;
  capabilities: {
    text: string;
    tables: string;
    figures: string;
  };
  limitations: string[];
  suspected_table_candidate_count?: number;
  review_items?: LibraryParsedContentItem[];
  unextracted_figure_count?: number;
  total: number;
  items: LibraryParsedContentItem[];
  next_cursor: string | null;
  generated_at: string;
};

export type LibraryParsedTable = {
  table_id: string;
  page_no: number | null;
  page_numbers: number[];
  caption: string[];
  footnote: string[];
  headers: number[];
  structure_status: string | null;
  row_count?: number | null;
  column_count?: number | null;
  matrix_status?: string | null;
  slot_map_hash?: string | null;
  slot_map_unknown_reasons?: string[];
  structure_html?: string;
  structure_html_hash?: string;
  slot_map?: Array<{
    slot_id: string;
    row_index: number;
    column_index: number;
    cell_id: string | null;
    origin_cell_id: string | null;
    slot_kind: string;
    cell_value_state: string;
    text: string;
    header_path_json: unknown[];
    rowspan: number;
    colspan: number;
  }>;
  cells: Array<{
    row_id: string;
    cell_id: string;
    row_index: number;
    column_index: number;
    rowspan: number;
    colspan: number;
    is_header: boolean;
    header_path: unknown[];
    cell_value_state?: string | null;
    text: string;
  }>;
  source_document_id?: string | null;
  parse_run_id?: string | null;
  document_ir_hash?: string | null;
};

export type LibraryParsedFigure = LibraryParsedContentItem & {
  nodes: Array<Record<string, unknown>>;
  edges: Array<Record<string, unknown>>;
  structure_mermaid?: string;
  structure_mermaid_hash?: string;
  natural_language_paths?: string[];
  structure_review?: {
    review_id?: string | null;
    graph_hash?: string | null;
    decision?: "accepted" | "rejected" | string;
    reason?: string | null;
    reviewer_user_id?: string | null;
    reviewed_at?: string | null;
  } | null;
  source_document_id?: string | null;
  parse_run_id?: string | null;
  document_ir_hash?: string | null;
};

export type LibraryStructureRepair = {
  repair_id: string;
  repair_kind?: "table" | "figure_graph" | string;
  request_id?: string | null;
  status: "queued" | "running" | "active" | "failed" | "stale" | "blocked" | string;
  request_status: string;
  last_completed_stage?: string | null;
  failure_stage?: string | null;
  failure_code?: string | null;
  failure_detail?: string | null;
  base_parse_run_id: string;
  result_parse_run_id?: string | null;
  result_projection_id?: string | null;
  created_at: string;
};

export type LibraryStructureRepairSourceLocation = {
  field: "caption" | "matrix" | "footnote";
  index?: number;
  row?: number;
  column?: number;
};

export function getLibraryStructureRepairSourceLocation(
  error: unknown,
): LibraryStructureRepairSourceLocation | null {
  if (!(error instanceof ApiRequestError) || !isObjectRecord(error.raw_detail)) return null;
  if (error.raw_detail.code !== "source_text_not_verified") return null;
  const location = error.raw_detail.location;
  if (!isObjectRecord(location)) return null;
  const field = location.field;
  if (field !== "caption" && field !== "matrix" && field !== "footnote") return null;
  const positiveInteger = (value: unknown) => (
    typeof value === "number" && Number.isInteger(value) && value > 0 ? value : undefined
  );
  const parsed: LibraryStructureRepairSourceLocation = {
    field,
    index: positiveInteger(location.index),
    row: positiveInteger(location.row),
    column: positiveInteger(location.column),
  };
  if (field === "matrix" && (!parsed.row || !parsed.column)) return null;
  if (field !== "matrix" && !parsed.index) return null;
  return parsed;
}

export type LibraryFileCategory = "my_files" | "chat_attachments" | "ai_generated" | "system_knowledge_base";

export type LibraryFileQuery = {
  category?: LibraryFileCategory;
  scope?: "system" | "user";
  folder_id?: string;
  q?: string;
  lifecycle_status?: "active" | "archived" | "deleted" | "all" | string;
  storage_status?: "usable" | "available" | "missing" | "unknown" | "all" | string;
  linked_skill_id?: string;
  index_status?: string;
  doc_type?: string;
  identity_state?: "awaiting_review" | "confirmed" | "needs_review";
  quality_state?: "needs_attention" | "reviewed_with_limits" | "clear";
  /** 文档知识: `available` means chat can actually resolve the document. */
  document_knowledge?: DocumentKnowledgeFilter;
  page?: number;
  page_size?: number;
  reference_documents_only?: boolean;
  /** Same server predicate authoring resource binding uses; readable is not always bindable. */
  authoring_bindable_only?: boolean;
  /** With folder_id: also list files in that folder's subfolders. */
  include_subfolders?: boolean;
};

export type DocumentKnowledgeFilter = "all" | "available" | "none";

export type DocumentKnowledgeAvailability = "none" | "building" | "available" | "failed";

export type DocumentSourceQaState =
  | "none"
  | "processing"
  | "available"
  | "available_with_limits"
  | "failed";

export type DocumentSourceQaSummary = {
  state: DocumentSourceQaState;
  limitations: string[];
  reason?: string | null;
};

/** Payload-free per-file knowledge state. Never carries `result_items_json`. */
export type DocumentKnowledgeSummary = {
  availability: DocumentKnowledgeAvailability;
  chat_status?: string | null;
  document_id?: string | null;
};

export type LibraryFolder = {
  folder_id: string;
  lifecycle_status?: "active" | "archived";
  folder_name: string;
  visibility_scope: "system" | "user";
  owner_user_id: string;
  parent_folder_id: string | null;
  sort_order: number;
  created_at: string;
  updated_at: string;
  file_count: number;
};

/**
 * `document_knowledge_*` describes 文档知识 built on this exact file.
 *
 * The count only ever includes an exact file→document binding. A document that
 * merely shares this file's content hash reports
 * `document_knowledge_relationship_status = "identity_unproven"` with a count of
 * 0, so it can never inflate the archive/delete confirmation or hand the UI a
 * document to open.
 */
export type DocumentKnowledgeRelationshipStatus =
  | "unlinked"
  | "ready"
  | "active_run"
  | "recoverable_run"
  | "identity_only_orphan"
  | "identity_unproven"
  | "ambiguous";

export type FileReferences = {
  file_id: string;
  skill_count: number;
  delete_blockers?: FileDeleteBlocker[];
  chat_count: number;
  review_count: number;
  document_knowledge_count: number;
  document_knowledge_document_id: string | null;
  document_knowledge_relationship_status: DocumentKnowledgeRelationshipStatus | null;
  document_knowledge_run_id: string | null;
  /** Distinguishes a retryable run from a terminally failed one. */
  document_knowledge_run_state: string | null;
};

export type LibraryFileTextPreview = {
  file_id: string;
  original_name: string;
  content_type: string;
  content: string;
  truncated: boolean;
};

export type LibraryDuplicateFile = {
  file_id: string;
  original_name: string;
  file_size_bytes: number;
  created_at: string;
  source_channel: string;
  folder_id: string | null;
  folder_name: string;
  doc_id: string | null;
  index_status: string | null;
  is_searchable: boolean;
  skill_count: number;
  chat_count: number;
  review_count: number;
  reference_count: number;
  recommended_keep: boolean;
  stored_file_exists: boolean | null;
  stored_file_error?: string | null;
};

export type LibraryDuplicateGroup = {
  file_sha256: string;
  sha_preview: string;
  duplicate_count: number;
  duplicate_extra_count: number;
  keeper_file_id: string;
  display_name: string;
  latest_created_at: string;
  files: LibraryDuplicateFile[];
};

export type LibraryDuplicateGroupsResponse = {
  groups: LibraryDuplicateGroup[];
  total_groups: number;
  total_files: number;
  total_duplicate_extras: number;
};

export type LibraryDuplicateCleanupResponse = {
  group_count: number;
  archived_count: number;
  archived_files: Array<{
    file_id: string;
    original_name: string;
    file_sha256: string;
    kept_file_id: string;
  }>;
};

export type LibraryStorageIntegrityRun = {
  scan_run_id?: string;
  scan_mode: "manual" | "scheduled" | "pre_cutover" | string;
  started_at: string;
  ended_at?: string | null;
  total_files: number;
  missing_count: number;
  newly_missing_count: number;
  notes: Record<string, unknown>;
};

export type LibraryStorageIntegrityOverview = {
  summary: {
    active_local_files: number;
    available_files: number;
    missing_files: number;
    unknown_files: number;
    virtual_files: number;
  };
  latest_scan: LibraryStorageIntegrityRun | null;
  recent_runs: LibraryStorageIntegrityRun[];
  baseline_scan: LibraryStorageIntegrityRun | null;
  maintenance_in_progress: boolean;
};

export type LibraryStorageIntegrityScanResult = {
  scan_mode: "manual" | "scheduled" | "pre_cutover" | string;
  started_at: string;
  ended_at: string;
  total_files: number;
  missing_count: number;
  newly_missing_count: number;
  notes: Record<string, unknown>;
  scan_run_recorded?: boolean;
  scan_run_record_error?: string;
  gate?: {
    passes: boolean;
    expected_missing: number | null;
    tolerance: number | null;
    baseline_scan_run_id?: string | null;
    reason: string;
  };
};

export type LibraryStorageIntegrityArchiveResult = {
  archived_count: number;
  healed_count?: number;
  reason_counts: Record<string, number>;
  healed_files_sample?: Array<{
    file_id: string;
    original_name?: string | null;
    source_channel?: string | null;
    healed_storage_key?: string | null;
  }>;
  archived_files_sample: Array<{
    file_id: string;
    original_name?: string | null;
    source_channel?: string | null;
    reason: string;
  }>;
  archived_at: string;
};

export async function listLibraryFiles(
  query?: LibraryFileQuery
): Promise<LibraryFileListResponse> {
  return requestJson<LibraryFileListResponse>(
    withQuery("/library/files", {
      category: query?.category,
      reference_documents_only: query?.reference_documents_only ? "true" : undefined,
      authoring_bindable_only: query?.authoring_bindable_only ? "true" : undefined,
      scope: query?.scope,
      folder_id: query?.folder_id,
      include_subfolders: query?.include_subfolders ? "true" : undefined,
      q: query?.q,
      lifecycle_status: query?.lifecycle_status,
      storage_status: query?.storage_status,
      linked_skill_id: query?.linked_skill_id,
      index_status: query?.index_status,
      doc_type: query?.doc_type,
      identity_state: query?.identity_state,
      quality_state: query?.quality_state,
      document_knowledge: query?.document_knowledge,
      page: query?.page,
      page_size: query?.page_size,
    }),
    { headers: libraryHeaders() }
  );
}

export async function markLibraryQualityReviewed(fileId: string, fingerprint: string): Promise<LibraryDocumentQuality> {
  return requestJson<LibraryDocumentQuality>(`/library/files/${encodeURIComponent(fileId)}/quality-review`, {
    method: "POST",
    headers: libraryHeaders(),
    body: JSON.stringify({ fingerprint }),
  });
}

/** List library files for chat reference picker (uses user auth, not admin). */
export async function listLibraryFilesForChat(
  query?: Pick<LibraryFileQuery, "q" | "page" | "page_size" | "category">
): Promise<LibraryFileListResponse> {
  return requestJson<LibraryFileListResponse>(
    withQuery("/library/files", {
      category: query?.category,
      q: query?.q,
      lifecycle_status: "active",
      storage_status: "usable",
      page: query?.page,
      page_size: query?.page_size,
    }),
    { headers: userHeaders() }
  );
}

export async function getLibraryFile(
  fileId: string,
  options?: { includeTextSupplementSummary?: boolean; referenceSource?: boolean },
): Promise<LibraryFile> {
  const query = new URLSearchParams();
  if (options?.includeTextSupplementSummary) query.set("include_text_supplement_summary", "true");
  if (options?.referenceSource) query.set("reference_source", "true");
  return requestJson<LibraryFile>(
    `/library/files/${fileId}${query.size ? `?${query}` : ""}`,
    {
      headers: libraryHeaders(),
      cache: options?.referenceSource ? "no-store" : undefined,
    },
  );
}

export async function patchLibraryFile(
  fileId: string,
  payload: {
    display_name?: string;
    folder_id?: string | null;
    lifecycle_action?: "archive" | "restore";
  }
): Promise<LibraryFile> {
  return requestJson<LibraryFile>(`/library/files/${fileId}`, {
    method: "PATCH",
    headers: libraryHeaders(),
    body: JSON.stringify(payload),
  });
}

export type FileDeleteBlocker = { reference_type: string; skill_id?: string; skill_name?: string; count: number; reason: string };
export type FileDeleteCheck = { file_id: string; can_delete: boolean; code?: string; message?: string; delete_blockers?: FileDeleteBlocker[] };

export function libraryFileDeleteFailure(error: unknown): string {
  const failure = error as { status?: number; error_code?: string; raw_detail?: { code?: string; message?: string } };
  if (failure?.error_code === "FILE_REFERENCED" || failure?.raw_detail?.code === "FILE_REFERENCED") {
    return failure.raw_detail?.message || "被能力引用，请先到能力中解除引用后再删除。";
  }
  const message = error instanceof Error ? error.message : "";
  if (failure?.status === 404 || failure?.error_code === "FILE_NOT_FOUND" || message.includes("FILE_NOT_FOUND")) {
    return "文件不存在或你无权查看";
  }
  if (failure?.status === 403 || failure?.error_code === "PERMISSION_DENIED" || message.includes("PERMISSION_DENIED")) {
    return "没有删除权限";
  }
  return message || "删除失败，请刷新后重试";
}

export async function checkLibraryFileDelete(fileId: string): Promise<FileDeleteCheck> {
  return requestJson(`/library/files/${fileId}/delete-check`, { headers: libraryHeaders() });
}

export async function deleteLibraryFile(
  fileId: string
): Promise<{ file_id: string; lifecycle_status: string; deleted_at: string }> {
  return requestJson(`/library/files/${fileId}`, {
    method: "DELETE",
    headers: libraryHeaders(),
  });
}

export async function getFileReferences(fileId: string): Promise<FileReferences> {
  return requestJson<FileReferences>(`/library/files/${fileId}/references`, {
    headers: libraryHeaders(),
  });
}

export async function createLibraryDocumentChatSession(
  fileId: string,
  options: { controlledExcerptExperiment?: boolean } = {},
): Promise<ChatSession> {
  return requestJson<ChatSession>(
    `/library/files/${encodeURIComponent(fileId)}/chat-session`,
    {
      method: "POST",
      body: JSON.stringify({
        controlled_excerpt_experiment: options.controlledExcerptExperiment === true,
      }),
    },
  );
}

export async function getLibraryParsedContent(
  fileId: string,
  options: {
    cursor?: string | null;
    limit?: number;
    kind?: ParsedContentKind;
    pageNo?: number | null;
    referenceSource?: boolean;
  } = {},
): Promise<LibraryParsedContentPage> {
  return requestJson<LibraryParsedContentPage>(referenceSourcePath(withQuery(`/library/files/${encodeURIComponent(fileId)}/parsed-content`, {
    cursor: options.cursor || undefined,
    limit: String(options.limit ?? 50),
    kind: options.kind ?? "all",
    page_no: options.pageNo != null && options.pageNo >= 1 ? String(options.pageNo) : undefined,
  }), options.referenceSource ?? false), referenceSourceCache(options.referenceSource ?? false));
}

export async function getLibraryDocumentStructure(
  fileId: string,
  options: { cursor?: string | null; limit?: number; referenceSource?: boolean } = {},
): Promise<LibraryDocumentStructurePage> {
  return requestJson<LibraryDocumentStructurePage>(
    referenceSourcePath(withQuery(`/library/files/${encodeURIComponent(fileId)}/document-structure`, {
      cursor: options.cursor || undefined,
      limit: String(options.limit ?? 50),
    }), options.referenceSource ?? false),
    referenceSourceCache(options.referenceSource ?? false),
  );
}

export async function getLibraryParsedTable(fileId: string, tableId: string, referenceSource = false): Promise<LibraryParsedTable> {
  return requestJson<LibraryParsedTable>(
    referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/parsed-content/tables/${encodeURIComponent(tableId)}`, referenceSource),
    referenceSourceCache(referenceSource),
  );
}

export async function getLibraryParsedFigure(fileId: string, figureId: string, referenceSource = false): Promise<LibraryParsedFigure> {
  return requestJson<LibraryParsedFigure>(
    referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/parsed-content/figures/${encodeURIComponent(figureId)}`, referenceSource),
    referenceSourceCache(referenceSource),
  );
}

export async function fetchLibraryParsedFigureAsset(fileId: string, figureId: string, referenceSource = false): Promise<Blob> {
  const response = await fetch(
    referenceSourcePath(`${API_BASE}/library/files/${encodeURIComponent(fileId)}/parsed-content/figures/${encodeURIComponent(figureId)}/asset`, referenceSource),
    { headers: libraryHeaders(), ...referenceSourceCache(referenceSource) },
  );
  if (!response.ok) throw await buildApiError(response);
  return response.blob();
}

export async function fetchLibraryStructureCandidateAsset(
  fileId: string,
  sourceItemId: string,
  fullPage = false,
  referenceSource = false,
): Promise<Blob> {
  const response = await fetch(
    referenceSourcePath(`${API_BASE}/library/files/${encodeURIComponent(fileId)}/parsed-content/candidates/${encodeURIComponent(sourceItemId)}/asset${fullPage ? "?full_page=true" : ""}`, referenceSource),
    { headers: libraryHeaders(), ...referenceSourceCache(referenceSource) },
  );
  if (!response.ok) throw await buildApiError(response);
  return response.blob();
}

export async function createLibraryStructureRepair(
  fileId: string,
  payload: {
    source_item_id: string;
    expected_parse_run_id: string;
    expected_document_ir_hash: string;
    expected_raw_artifact_hash: string;
    expected_candidate_hash: string;
    image_confirmation?: { contract_version: "table-image-confirmation/v1"; page_asset_hash: string };
    caption: string[];
    matrix: string[][];
    footnote: string[];
  },
  referenceSource = false,
): Promise<LibraryStructureRepair> {
  return requestJson<LibraryStructureRepair>(
    referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/parsed-content/structure-repairs`, referenceSource),
    { method: "POST", headers: libraryHeaders(), body: JSON.stringify(payload), ...referenceSourceCache(referenceSource) },
  );
}

export async function getLibraryStructureRepair(
  fileId: string,
  repairId: string,
  referenceSource = false,
): Promise<LibraryStructureRepair> {
  return requestJson<LibraryStructureRepair>(
    referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/parsed-content/structure-repairs/${encodeURIComponent(repairId)}`, referenceSource),
    referenceSourceCache(referenceSource),
  );
}

export async function reviewLibraryParsedFigure(
  fileId: string,
  figureId: string,
  payload: {
    expected_parse_run_id: string;
    expected_graph_hash: string;
    decision: "accepted" | "rejected";
    reason?: string;
  },
  referenceSource = false,
): Promise<LibraryParsedFigure> {
  return requestJson<LibraryParsedFigure>(
    referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/parsed-content/figures/${encodeURIComponent(figureId)}/structure-review`, referenceSource),
    { method: "POST", headers: libraryHeaders(), body: JSON.stringify(payload), ...referenceSourceCache(referenceSource) },
  );
}

export async function createLibraryFigureGraphRepair(
  fileId: string,
  figureId: string,
  payload: {
    expected_parse_run_id: string;
    expected_document_ir_hash: string;
    expected_graph_hash: string;
    expected_asset_hash: string;
    caption: string[];
    notes: string[];
    nodes: Array<{
      node_id: string;
      node_kind: "start" | "process" | "decision" | "terminal" | "annotation" | "unknown";
      text: string;
      bbox?: number[] | null;
    }>;
    edges: Array<{
      edge_id: string;
      from_node_id: string;
      to_node_id: string;
      condition_label: string;
      source_bbox?: number[] | null;
    }>;
  },
  referenceSource = false,
): Promise<LibraryStructureRepair> {
  return requestJson<LibraryStructureRepair>(
    referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/parsed-content/figures/${encodeURIComponent(figureId)}/structure-repairs`, referenceSource),
    { method: "POST", headers: libraryHeaders(), body: JSON.stringify(payload), ...referenceSourceCache(referenceSource) },
  );
}

type LibraryOriginalOptions = { referenceSource?: boolean };

export function getLibraryFileDownloadUrl(fileId: string, options?: LibraryOriginalOptions & { inline?: boolean }): string {
  return withQuery(`${API_BASE}/library/files/${encodeURIComponent(fileId)}/download`, {
    inline: options?.inline ? '1' : undefined,
    reference_source: options?.referenceSource ? 'true' : undefined,
  });
}

export async function fetchLibraryFileBlob(
  fileId: string,
  options?: LibraryOriginalOptions & { inline?: boolean },
): Promise<Blob> {
  const response = await fetch(getLibraryFileDownloadUrl(fileId, options), {
    headers: libraryHeaders(),
    cache: options?.referenceSource ? "no-store" : undefined,
  });
  if (!response.ok) {
    throw await buildApiError(response);
  }
  return response.blob();
}

export async function downloadLibraryFile(
  fileId: string,
  suggestedName?: string,
  options?: LibraryOriginalOptions,
): Promise<void> {
  const blob = await fetchLibraryFileBlob(fileId, options);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = suggestedName || "file";
  link.click();
  URL.revokeObjectURL(url);
}

export async function getLibraryFileTextPreview(fileId: string, options?: LibraryOriginalOptions): Promise<LibraryFileTextPreview> {
  const url = withQuery(`/library/files/${encodeURIComponent(fileId)}/text-preview`, {
    reference_source: options?.referenceSource ? 'true' : undefined,
  });
  return requestJson<LibraryFileTextPreview>(url, {
    headers: libraryHeaders(),
    cache: options?.referenceSource ? "no-store" : undefined,
  });
}

export async function listLibraryDuplicateGroups(): Promise<LibraryDuplicateGroupsResponse> {
  return requestJson<LibraryDuplicateGroupsResponse>("/library/duplicates", {
    headers: libraryHeaders(),
  });
}

export async function archiveLibraryDuplicateGroups(
  payload?: { file_sha256?: string }
): Promise<LibraryDuplicateCleanupResponse> {
  return requestJson<LibraryDuplicateCleanupResponse>("/library/duplicates/archive", {
    method: "POST",
    headers: libraryHeaders(),
    body: JSON.stringify(payload ?? {}),
  });
}

export async function reprocessLibraryFile(
  fileId: string,
  options?: { targetParseStrategy?: "mineru_table_first"; supplementPreflight?: ReparsePreflight },
): Promise<{
  file_id: string;
  doc_id: string;
  index_status: string;
  parse_status: string;
  is_searchable: boolean;
}> {
  return requestJson(`/library/files/${fileId}/reprocess`, {
    method: "POST",
    headers: libraryHeaders(),
    body: JSON.stringify({
      ...(options?.targetParseStrategy
        ? { target_parse_strategy: options.targetParseStrategy }
        : {}),
      ...(options?.supplementPreflight
        ? {
            text_supplement_ack: {
              ack_hash: options.supplementPreflight.ack_hash,
              acknowledged: true,
            },
            expected_active_pair: options.supplementPreflight.expected_active_pair,
          }
        : {}),
    }),
  });
}

export async function getLibraryStorageIntegrityOverview(): Promise<LibraryStorageIntegrityOverview> {
  return requestJson<LibraryStorageIntegrityOverview>("/library/storage-integrity", {
    headers: libraryHeaders(),
  });
}

export async function runLibraryStorageIntegrityScan(payload?: {
  scan_mode?: "manual" | "scheduled" | "pre_cutover";
  recent_grace_minutes?: number;
  phase?: "baseline" | "cutover";
  allowed_residual_missing?: number;
  notes?: Record<string, unknown>;
}): Promise<LibraryStorageIntegrityScanResult> {
  return requestJson<LibraryStorageIntegrityScanResult>("/library/storage-integrity/scan", {
    method: "POST",
    headers: libraryHeaders(),
    body: JSON.stringify(payload ?? {}),
  });
}

export async function archiveStrictIncompatibleLibraryFiles(payload?: {
  confirm?: boolean;
  sample_limit?: number;
}): Promise<LibraryStorageIntegrityArchiveResult> {
  return requestJson<LibraryStorageIntegrityArchiveResult>("/library/storage-integrity/archive-strict-incompatible", {
    method: "POST",
    headers: libraryHeaders(),
    body: JSON.stringify(payload ?? {}),
  });
}

export type SavedArtifactItem = {
  artifact_path: string;
  file_id: string;
  original_name: string;
};

export async function getSavedArtifacts(runId: string): Promise<{ items: SavedArtifactItem[] }> {
  return requestJson<{ items: SavedArtifactItem[] }>(
    withQuery("/library/files/saved-artifacts", { run_id: runId }),
    { headers: libraryHeaders() },
  );
}

export async function saveArtifactToLibrary(payload: {
  run_id: string;
  artifact_path: string;
  artifact_name?: string;
}): Promise<{
  file_id: string;
  original_name: string;
  saved_to_library: boolean;
  already_saved: boolean;
}> {
  return requestJson("/library/files/save-artifact", {
    method: "POST",
    headers: libraryHeaders(),
    body: JSON.stringify(payload),
  });
}

/**
 * `totals` is returned only with `count_for_picker=true`: `all` is every file the
 * matching list would show for the category, `unfiled` those with no folder.
 * Each folder's `file_count` is then its *direct* count under the same filter.
 */
export type LibraryFolderListResponse = {
  folders: LibraryFolder[];
  totals?: { all: number; unfiled: number };
};

export async function listLibraryFolders(
  scope?: "system" | "user" | "system_kb",
  pickerFilters?: Pick<LibraryFileQuery, "category" | "reference_documents_only" | "authoring_bindable_only" | "q"> & { include_archived?: boolean }
): Promise<LibraryFolderListResponse> {
  return requestJson<LibraryFolderListResponse>(
    withQuery("/library/folders", {
      scope,
      include_archived: pickerFilters?.include_archived ? "true" : undefined,
      count_for_picker: pickerFilters ? "true" : undefined,
      category: pickerFilters?.category,
      reference_documents_only: pickerFilters?.reference_documents_only ? "true" : undefined,
      authoring_bindable_only: pickerFilters?.authoring_bindable_only ? "true" : undefined,
      q: pickerFilters?.q,
    }),
    { headers: libraryHeaders() }
  );
}

export async function createLibraryFolder(payload: {
  folder_name: string;
  parent_folder_id?: string;
  visibility_scope?: "system" | "user";
}): Promise<LibraryFolder> {
  return requestJson<LibraryFolder>("/library/folders", {
    method: "POST",
    headers: libraryHeaders(),
    body: JSON.stringify(payload),
  });
}

export async function renameLibraryFolder(
  folderId: string,
  folderName: string
): Promise<LibraryFolder> {
  return requestJson<LibraryFolder>(`/library/folders/${folderId}`, {
    method: "PATCH",
    headers: libraryHeaders(),
    body: JSON.stringify({ folder_name: folderName }),
  });
}

/**
 * Rename and/or move a folder. `parent_folder_id: ""` moves it to the top
 * level; omitting the key leaves the parent unchanged. Errors: 409
 * FOLDER_NAME_CONFLICT, 400 FOLDER_MOVE_INVALID (into itself, a descendant or
 * another scope), 403, 404.
 */
export async function updateLibraryFolder(
  folderId: string,
  changes: { folder_name?: string; parent_folder_id?: string; lifecycle_action?: "archive" | "restore" },
): Promise<LibraryFolder> {
  return requestJson<LibraryFolder>(`/library/folders/${encodeURIComponent(folderId)}`, {
    method: "PATCH",
    headers: libraryHeaders(),
    body: JSON.stringify(changes),
  });
}

export async function deleteLibraryFolder(
  folderId: string
): Promise<{ folder_id: string; deleted: boolean }> {
  return requestJson(`/library/folders/${folderId}`, {
    method: "DELETE",
    headers: libraryHeaders(),
  });
}

// ─── File-bindings facade (Skill ↔ File) ────────────────────────────

export type FileBinding = {
  binding_id: string;
  skill_id: string;
  file_id: string | null;
  doc_id: string;
  binding_scope: string;
  enabled: boolean;
  priority: number;
  created_at: string;
  doc_title: string | null;
  file_name: string | null;
  binding_role: string | null; // "reference" | "sample" | null (= reference)
};

export async function listFileBindings(
  skillId: string
): Promise<FileBinding[]> {
  return requestJson<FileBinding[]>(
    `/library/skills/${skillId}/file-bindings`,
    { headers: libraryHeaders() }
  );
}

export async function createFileBinding(
  skillId: string,
  payload: {
    file_id: string;
    binding_scope?: string;
    enabled?: boolean;
    priority?: number;
    binding_role?: string | null;
  }
): Promise<FileBinding> {
  return requestJson<FileBinding>(
    `/library/skills/${skillId}/file-bindings`,
    {
      method: "POST",
      headers: libraryHeaders(),
      body: JSON.stringify(payload),
    }
  );
}

export async function deleteFileBinding(
  skillId: string,
  bindingId: string
): Promise<{ binding_id: string }> {
  return requestJson(`/library/skills/${skillId}/file-bindings/${bindingId}`, {
    method: "DELETE",
    headers: libraryHeaders(),
  });
}

// ─── Skill Scripts ──────────────────────────────────────────────────

export type SkillScript = {
  filename: string;
  size_bytes: number;
  extension: string;
};

export async function listSkillScripts(
  skillId: string
): Promise<{
  scripts: SkillScript[];
  total: number;
  published_version_id: string;
  bundle_root_path?: string | null;
  bundle_status?: "ready" | "missing" | "empty" | string;
  reason_code?: string | null;
  message?: string | null;
}> {
  return requestJson(`/library/skills/${skillId}/scripts`, {
    headers: libraryHeaders(),
  });
}

export async function uploadSkillScript(
  skillId: string,
  file: File
): Promise<{ filename: string; size_bytes: number; message: string }> {
  const formData = new FormData();
  formData.append("file", file);
  return requestFormData(`/library/skills/${skillId}/scripts`, formData, libraryHeaders());
}

export async function readSkillScript(
  skillId: string,
  filename: string
): Promise<{ filename: string; content: string; size_bytes: number }> {
  return requestJson(`/library/skills/${skillId}/scripts/${encodeURIComponent(filename)}/content`, {
    headers: libraryHeaders(),
  });
}

export async function deleteSkillScript(
  skillId: string,
  filename: string
): Promise<{ filename: string; message: string }> {
  return requestJson(`/library/skills/${skillId}/scripts/${encodeURIComponent(filename)}`, {
    method: "DELETE",
    headers: libraryHeaders(),
  });
}

// ─── Skill Bundle Files (references + assets) ──────────────────────

export type SkillBundleFile = {
  filename: string;
  directory: string;
  size_bytes: number;
  extension: string;
};

export async function listSkillBundleFiles(
  skillId: string
): Promise<{
  files: SkillBundleFile[];
  total: number;
  published_version_id: string;
  bundle_root_path?: string | null;
  bundle_status?: "ready" | "missing" | "empty" | string;
  reason_code?: string | null;
  message?: string | null;
}> {
  return requestJson(`/library/skills/${skillId}/bundle-files`, {
    headers: libraryHeaders(),
  });
}

export async function readSkillBundleFile(
  skillId: string,
  directory: string,
  filename: string
): Promise<{ filename: string; directory: string; content: string }> {
  return requestJson(`/library/skills/${skillId}/bundle-files/${encodeURIComponent(directory)}/${encodeURIComponent(filename)}/content`, {
    headers: libraryHeaders(),
  });
}

// ─── Skill Data Tables ──────────────────────────────────────────────

export type SkillDataTable = {
  table_id: string;
  skill_id: string;
  source_file_id: string;
  pg_table_name: string;
  original_name: string;
  sheet_name: string | null;
  column_names: string[] | string; // may be JSON string from backend
  row_count: number;
  enabled: boolean;
  created_at: string;
};

export async function listSkillDataTables(
  skillId: string
): Promise<{ tables: SkillDataTable[]; total: number }> {
  return requestJson(`/library/skills/${skillId}/data-tables`, {
    headers: libraryHeaders(),
  });
}

// ── User Management (admin) ────────────────────────────────────

export type UserItem = {
  user_id: string;
  username: string;
  display_name: string | null;
  email: string | null;
  role: string;
  access_profile: AccessProfile;
  access_profile_repaired?: boolean;
  department: string | null;
  is_department_head: boolean;
  is_clinical_reviewer: boolean;
  is_active: boolean;
  created_at: string | null;
};

export type UserListResponse = {
  items: UserItem[];
  total: number;
  page: number;
  page_size: number;
};

export type CreateUserPayload = {
  username: string;
  password: string;
  role?: string;
  access_profile?: AccessProfile;
  display_name?: string;
  email?: string;
  department?: string;
  is_department_head?: boolean;
  is_clinical_reviewer?: boolean;
  clinical_reviewer_reason?: string;
};

export type UpdateUserPayload = {
  role?: string;
  access_profile?: AccessProfile;
  display_name?: string;
  email?: string;
  department?: string;
  is_active?: boolean;
  is_department_head?: boolean;
};

export async function listUsers(query?: {
  q?: string;
  role?: string;
  page?: number;
  page_size?: number;
}): Promise<UserListResponse> {
  return requestJson<UserListResponse>(
    withQuery("/users", {
      q: query?.q,
      role: query?.role,
      page: query?.page,
      page_size: query?.page_size,
    })
  );
}

export async function createUser(payload: CreateUserPayload): Promise<UserItem> {
  return requestJson<UserItem>("/users", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateUser(userId: string, payload: UpdateUserPayload): Promise<UserItem> {
  return requestJson<UserItem>(`/users/${userId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function setClinicalReviewer(
  userId: string,
  payload: { granted: boolean; reason: string },
): Promise<UserItem> {
  return requestJson<UserItem>(`/users/${userId}/clinical-reviewer`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function resetUserPassword(userId: string, newPassword: string): Promise<{ user_id: string; password_reset: boolean }> {
  return requestJson<{ user_id: string; password_reset: boolean }>(`/users/${userId}/reset-password`, {
    method: "POST",
    body: JSON.stringify({ new_password: newPassword }),
  });
}

// ── Personal Profile ──────────────────────────────────────────

export type MeProfile = {
  user_id: string;
  username: string;
  display_name: string | null;
  email: string | null;
  role: string;
  access_profile: AccessProfile;
  department: string | null;
  created_at: string;
};

const ACCESS_PROFILE_OPTION_CATALOG = [
  {
    value: "standard",
    label: "标准模式",
    description: "显示账号有权使用的平台入口。",
    enabled: true,
  },
  {
    value: "chat_first",
    label: "聊天优先",
    description: "主要使用对话及其中获准的功能。其他页面受工作模式限制。",
    enabled: true,
  },
  {
    value: "chat_only",
    label: "仅聊天",
    description: "登录后进入 Chat，并限制其它工作台页面。",
    enabled: false,
  },
] as const;

type EnabledAccessProfileOption = Extract<
  (typeof ACCESS_PROFILE_OPTION_CATALOG)[number],
  { enabled: true }
>;

type ReservedAccessProfileOption = Extract<
  (typeof ACCESS_PROFILE_OPTION_CATALOG)[number],
  { enabled: false }
>;

export const ACCESS_PROFILE_OPTIONS = ACCESS_PROFILE_OPTION_CATALOG.filter(
  (option) => option.enabled,
) as ReadonlyArray<EnabledAccessProfileOption>;

export type AccessProfile = EnabledAccessProfileOption["value"];

const ACCESS_PROFILE_VALUE_SET = new Set<string>(
  ACCESS_PROFILE_OPTIONS.map((option) => option.value),
);

export function normalizeAccessProfile(value?: string | null): AccessProfile {
  if (value && ACCESS_PROFILE_VALUE_SET.has(value)) {
    return value as AccessProfile;
  }
  return "standard";
}

export async function getMe(): Promise<MeProfile> {
  return requestJson<MeProfile>("/auth/me");
}

export async function updateMe(payload: { display_name?: string; email?: string }): Promise<{
  user_id: string;
  username: string;
  display_name: string | null;
  email: string | null;
}> {
  return requestJson("/auth/me", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function changePassword(oldPassword: string, newPassword: string): Promise<{ message: string }> {
  return requestJson<{ message: string }>("/auth/change-password", {
    method: "POST",
    body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
  });
}

// ── Visibility (share/unshare) ───────────────────────────────────

export async function setSkillVisibility(
  skillId: string,
  visibility: string,
): Promise<{ skill_id: string; visibility_scope: string }> {
  return requestJson(`/skills/${skillId}/visibility`, {
    method: "PATCH",
    body: JSON.stringify({ visibility_scope: visibility }),
  });
}

// ─── Scheduled Tasks ──────────────────────────────────────────────

export type ScheduledTask = {
  task_id: string;
  user_id: string;
  task_name: string;
  trigger_type: "cron" | "interval" | "run_at";
  run_at?: string | null;
  completed_at?: string | null;
  cron_expression: string | null;
  interval_seconds: number | null;
  timezone: string;
  skill_id: string;
  skill_name?: string;
  /** Exact published version this task runs, when it was created with a pin. */
  skill_version_id?: string | null;
  input_text: string;
  network_enabled: boolean;
  timeout_seconds: number;
  overlap_policy: "skip" | "allow";
  max_retries: number;
  retry_delay_seconds: number;
  notify_on: "always" | "failure" | "never";
  is_active: boolean;
  current_run_id: string | null;
  config_error_reason: string | null;
  last_run_id: string | null;
  last_run_status: RunStatus | null;
  last_run_at: string | null;
  last_skip_at: string | null;
  last_skip_reason: string | null;
  next_run_at: string | null;
  total_runs: number;
  total_failures: number;
  created_at: string;
};

export type ScheduledTaskDetail = ScheduledTask & {
  supports_sandbox_settings?: boolean;
  recent_runs: Array<{
    run_id: string;
    status: string;
    archived_at?: string | null;
    can_archive?: boolean;
    runtime_mode?: "default" | "deep_agent" | "workflow" | null;
    started_at: string | null;
    duration_ms: number | null;
    output_preview: string;
    error: string | null;
    error_stage: string | null;
    retry_attempt: number;
  }>;
  current_skill_version_id?: string;
  current_skill_version_name?: string;
};

export type CreateScheduledTaskReq = {
  task_name: string;
  skill_id: string;
  /** Exact published version the 「创建定时任务」 handoff pre-selected. */
  skill_version_id?: string | null;
  input_text?: string;
  trigger_type: "cron" | "interval" | "run_at";
  run_at?: string;
  cron_expression?: string;
  interval_seconds?: number;
  network_enabled?: boolean;
  timeout_seconds?: number;
  overlap_policy?: "skip" | "allow";
  max_retries?: number;
  retry_delay_seconds?: number;
  notify_on?: "always" | "failure" | "never";
};

export type TriggerResult = {
  status: "accepted" | "skipped";
  run_id?: string;
  reason?: string;
};

export type ScheduledTaskListResponse = {
  items: ScheduledTask[];
  total: number;
  distinct_skills: Array<{ skill_id: string; skill_name: string }>;
};

export async function listScheduledTasks(params?: {
  status?: string;
  skill_id?: string;
  keyword?: string;
  limit?: number;
  offset?: number;
}): Promise<ScheduledTaskListResponse> {
  return requestJson(withQuery("/scheduled-tasks", params ?? {}));
}

export async function getScheduledTask(
  taskId: string,
  archived = false,
): Promise<ScheduledTaskDetail> {
  return requestJson(withQuery(`/scheduled-tasks/${taskId}`, { archived: archived ? "true" : undefined }));
}

export async function createScheduledTask(
  req: CreateScheduledTaskReq,
): Promise<ScheduledTask> {
  return requestJson("/scheduled-tasks", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export async function updateScheduledTask(
  taskId: string,
  req: Partial<CreateScheduledTaskReq>,
): Promise<ScheduledTask> {
  return requestJson(`/scheduled-tasks/${taskId}`, {
    method: "PATCH",
    body: JSON.stringify(req),
  });
}

export async function deleteScheduledTask(taskId: string): Promise<void> {
  const resp = await fetch(`${API_BASE}/scheduled-tasks/${taskId}`, {
    method: "DELETE",
    headers: userHeaders(),
  });
  if (!resp.ok && resp.status !== 204) {
    throw new ApiRequestError(resp.status, "删除失败");
  }
}

export async function triggerScheduledTask(
  taskId: string,
): Promise<TriggerResult> {
  return requestJson(`/scheduled-tasks/${taskId}/run`, { method: "POST" });
}

export async function pauseScheduledTask(
  taskId: string,
): Promise<ScheduledTask> {
  return requestJson(`/scheduled-tasks/${taskId}/pause`, { method: "POST" });
}

export async function resumeScheduledTask(
  taskId: string,
): Promise<ScheduledTask> {
  return requestJson(`/scheduled-tasks/${taskId}/resume`, { method: "POST" });
}

export type SelectableScheduledSkill = {
  skill_id: string;
  skill_name: string;
  skill_version_id: string;
  requires_input_text: boolean;
  supports_sandbox_settings: boolean;
};

export async function listSelectableScheduledSkills(
  target?: { skill_id: string; skill_version_id: string },
): Promise<SelectableScheduledSkill[]> {
  return requestJson(withQuery("/scheduled-tasks/selectable-skills", target ?? {}));
}

export async function previewCron(
  cronExpression: string,
): Promise<{ next_runs: string[] }> {
  return requestJson("/scheduled-tasks/preview-cron", {
    method: "POST",
    body: JSON.stringify({ cron_expression: cronExpression }),
  });
}

// ─── Sandbox Package Management ──────────────────────────────────

export type SandboxBuildJob = {
  build_id: string;
  action_type: string;
  status: string;
  snapshot_manifest_hash?: string;
  image_tag?: string;
  image_digest?: string;
  error_text?: string;
  requested_by: string;
  created_at: string;
  started_at?: string;
  finished_at?: string;
};

export type SandboxPackagesState = {
  management_enabled: boolean;
  backend: string;
  reason?: string | null;
  bootstrap_required: boolean;
  desired: {
    python: string[];
    npm: string[];
    manifest_hash: string;
  } | null;
  active: {
    python: string[];
    npm: string[];
    manifest_hash: string;
    image_tag: string;
    image_digest: string;
    build_id: string;
    activated_at: string;
  } | null;
  packages_dirty: boolean;
  current_job: SandboxBuildJob | null;
  build_history: SandboxBuildJob[];
};

export async function getSandboxPackages(): Promise<SandboxPackagesState> {
  return requestJson("/settings/sandbox-packages");
}

export async function updateSandboxPackages(
  pythonPackages: string[],
  npmPackages: string[],
): Promise<{ desired: SandboxPackagesState["desired"]; packages_dirty: boolean }> {
  return requestJson("/settings/sandbox-packages", {
    method: "PATCH",
    body: JSON.stringify({
      python_packages: pythonPackages,
      npm_packages: npmPackages,
    }),
  });
}

export async function triggerSandboxRebuild(): Promise<{
  build_id: string;
  status: string;
}> {
  return requestJson("/settings/sandbox-packages/rebuild", {
    method: "POST",
  });
}

export async function triggerSandboxRollback(
  targetBuildId: string,
): Promise<{ rollback_id: string; status: string }> {
  return requestJson("/settings/sandbox-packages/rollback", {
    method: "POST",
    body: JSON.stringify({ target_build_id: targetBuildId }),
  });
}

export async function getSandboxBuildLog(buildId: string): Promise<string> {
  const res = await fetch(`${API_BASE}/settings/sandbox-packages/builds/${buildId}/log`, {
    headers: userHeaders(),
  });
  if (!res.ok) throw new ApiRequestError(res.status, "Failed to fetch build log");
  return res.text();
}

// ─── Skill Run (public run page) ─────────────────────────────────────

export async function getSkillRunConfigV2(
  skillId: string,
  versionId?: string | null,
  recordVersionIds?: string[],
): Promise<SkillRunConfigV2> {
  return requestJson<SkillRunConfigV2>(withQuery(`/skills/${skillId}/run-config-v2`, {
    version_id: String(versionId ?? "").trim() || undefined,
    record_version_ids: recordVersionIds?.join(","),
  }));
}

export async function listRuntimeRuleCollections(skillId: string, versionId: string): Promise<RuleCollectionOption[]> {
  const response = await requestJson<{ items: RuleCollectionOption[] }>(
    withQuery(`/skills/${encodeURIComponent(skillId)}/run-rule-collections`, { version_id: versionId }),
  );
  return response.items;
}

export async function listRuleCollections(): Promise<RuleCollectionOption[]> {
  const resp = await requestJson<{ items: RuleCollectionOption[] }>("/rule-assets/collections");
  return resp.items ?? [];
}

export async function getRuleCollectionDetail(collectionId: string): Promise<RuleCollectionDetail> {
  return requestJson<RuleCollectionDetail>(`/rule-assets/collections/${encodeURIComponent(collectionId)}`);
}

export async function reviewRuleAssetCandidateRows(
  collectionId: string,
  payload: {
    candidate_row_ids: string[];
    review_status: "approved" | "rejected";
    review_note?: string | null;
  },
): Promise<RuleCandidateReviewResult> {
  return requestJson<RuleCandidateReviewResult>(
    `/rule-assets/collections/${encodeURIComponent(collectionId)}/candidate-rows/review`,
    { method: "PATCH", body: JSON.stringify(payload) },
  );
}

export async function signRuleCollection(
  collectionId: string,
): Promise<RuleCollectionSignResult> {
  return requestJson<RuleCollectionSignResult>(
    `/rule-assets/collections/${encodeURIComponent(collectionId)}/sign`,
    { method: "POST", body: JSON.stringify({ clinical_reviewer_confirmed: true }) },
  );
}

export async function publishRuleAssetCollection(
  collectionId: string,
  candidateRowIds: string[] = [],
): Promise<RuleAssetPublishResult> {
  return requestJson<RuleAssetPublishResult>(
    `/rule-assets/collections/${encodeURIComponent(collectionId)}/publish`,
    { method: "POST", body: JSON.stringify({ candidate_row_ids: candidateRowIds }) },
  );
}

export async function createUnifiedSkillRun(
  payload: SkillRunCreatePayload,
): Promise<SkillRunCreateResult> {
  return requestJson<SkillRunCreateResult>("/skill-runs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getSkillRunsMaintenanceStatus(): Promise<SkillRunsMaintenanceStatus> {
  return requestJson<SkillRunsMaintenanceStatus>("/skill-runs/maintenance-status");
}

export async function getUnifiedSkillRunDetail(runId: string): Promise<SkillRunDetail> {
  return requestJson<SkillRunDetail>(`/skill-runs/${runId}`);
}


export async function getUnifiedSkillRunEvents(
  runId: string,
  afterSeq = 0,
): Promise<SkillRunEventsResponse> {
  // Technical diagnostics only. Product pages and polling must use /progress.
  return requestJson<SkillRunEventsResponse>(
    withQuery(`/skill-runs/${runId}/events`, { after_seq: afterSeq }),
  );
}

export async function getUnifiedSkillRunProgress(
  runId: string,
  afterSeq = 0,
): Promise<SkillRunProgressResponse> {
  return requestJson<SkillRunProgressResponse>(
    withQuery(`/skill-runs/${runId}/progress`, { after_seq: afterSeq }),
  );
}

// ─── Session Runs (execution history) ─────────────────────────

export interface SessionRunArtifact {
  filename: string;
  size_bytes: number | null;
  downloadable: boolean;
}

export interface SessionRun {
  run_id: string;
  skill_name: string;
  status: string;
  duration_ms: number | null;
  runtime_mode?: "default" | "deep_agent" | "workflow" | null;
  workflow_trace_summary?: Array<{
    node_id?: string | null;
    skill_name: string;
    status: string;
    duration_ms?: number | null;
  }>;
  error_text: string | null;
  created_at: string;
  session_id: string;
  tool_call_id: string | null;
  artifacts: SessionRunArtifact[];
}

export interface SessionRunsResponse {
  runs: SessionRun[];
  truncated: boolean;
}

export async function getSessionRuns(
  sessionId: string,
  scope?: "session" | "skill",
  limit?: number,
): Promise<SessionRunsResponse> {
  return requestJson<SessionRunsResponse>(
    withQuery(`/chat/sessions/${sessionId}/runs`, {
      scope: scope || undefined,
      limit: limit ? String(limit) : undefined,
    }),
  );
}

// ─── AI Edit ──────────────────────────────────────────────────

export interface AIEditParams {
  selected_text: string;
  instruction: string;
  context_before?: string;
  context_after?: string;
  session_id?: string;
}

/**
 * Stream AI edit result. Returns a ReadableStream of text chunks.
 * Caller should use reader to consume and can abort via signal.
 */
export function streamAIEdit(
  params: AIEditParams,
  signal?: AbortSignal,
): Promise<Response> {
  return fetch(`${API_BASE}/chat/ai-edit`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...userHeaders() },
    body: JSON.stringify(params),
    signal,
  });
}

// ── Phase 1: Departments ─────────────────────────────────────────

export type DepartmentItem = {
  department_id: string;
  name: string;
  is_active: boolean;
  created_at?: string;
  updated_at?: string;
};

export async function listDepartments(opts?: { include_inactive?: boolean }): Promise<DepartmentItem[]> {
  const resp = await requestJson<{ items: DepartmentItem[] }>(
    withQuery("/departments", { include_inactive: opts?.include_inactive ? "true" : undefined })
  );
  return resp.items;
}

export async function createDepartment(payload: { name: string }): Promise<DepartmentItem> {
  return requestJson<DepartmentItem>("/departments", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateDepartment(
  departmentId: string,
  payload: { name?: string; is_active?: boolean },
): Promise<DepartmentItem> {
  return requestJson<DepartmentItem>(`/departments/${departmentId}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

// ── Phase 1: Review Approve ──────────────────────────────────────

// ── Phase 1: KB Upload Approval Settings ─────────────────────────

export type KbUploadApprovalMode = "admin_review" | "department_head_review" | "personal_direct" | "disabled";

export async function getKbUploadApprovalMode(): Promise<{ mode: KbUploadApprovalMode }> {
  return requestJson<{ mode: KbUploadApprovalMode }>("/settings/kb-upload-approval");
}

export async function setKbUploadApprovalMode(mode: KbUploadApprovalMode): Promise<{ mode: KbUploadApprovalMode }> {
  return requestJson<{ mode: KbUploadApprovalMode }>("/settings/kb-upload-approval", {
    method: "PATCH",
    body: JSON.stringify({ mode }),
  });
}

// ── Phase 1: KB Submissions ──────────────────────────────────────

export type KbSubmissionItem = {
  request_id: string;
  source_file_id: string;
  submitter_user_id: string;
  submitter_department_id: string | null;
  requested_kb_tier: string;
  requested_department_id: string | null;
  doc_title: string;
  doc_type: string;
  version_label: string | null;
  effective_date: string | null;
  approval_mode_snapshot: string;
  approval_status: "pending" | "approved" | "rejected";
  approved_by: string | null;
  approved_at: string | null;
  rejected_by: string | null;
  rejected_at: string | null;
  rejection_reason: string | null;
  created_doc_id: string | null;
  created_at: string;
  updated_at: string;
};

export type KbSubmissionListResponse = {
  items: KbSubmissionItem[];
  total: number;
  page: number;
  page_size: number;
};

export async function listKbSubmissions(query?: {
  status?: string;
  page?: number;
  page_size?: number;
}): Promise<KbSubmissionListResponse> {
  return requestJson<KbSubmissionListResponse>(
    withQuery("/kb/submissions", {
      status: query?.status,
      page: query?.page,
      page_size: query?.page_size,
    })
  );
}

export async function approveKbSubmission(requestId: string): Promise<{
  request_id: string;
  approval_status: string;
  created_doc_id: string;
  index_status: string;
}> {
  return requestJson(`/kb/submissions/${requestId}/approve`, { method: "POST" });
}

export async function rejectKbSubmission(requestId: string, reason?: string): Promise<{
  request_id: string;
  approval_status: string;
}> {
  return requestJson(`/kb/submissions/${requestId}/reject`, {
    method: "POST",
    body: JSON.stringify({ reason: reason || "" }),
  });
}

// ---------------------------------------------------------------------------
// Document distillation workbench
// ---------------------------------------------------------------------------

export type DocumentDistillationStatus = {
  run_id: string;
  source_id?: string | null;
  source_doc_type?: string | null;
  collection_id?: string | null;
  source_manifest_exists?: boolean;
  source_packet_exists?: boolean;
  prompt_exists?: boolean;
  raw_output_exists?: boolean;
  receipt_exists?: boolean;
  receipt_valid?: boolean | null;
  parsed_artifacts_exist?: boolean;
  reviewer_decisions_exist?: boolean;
  go_qualified?: boolean | null;
  collection_exists?: boolean;
  collection_status?: string | null;
  collection_stale?: boolean | null;
  items_by_review_status?: Record<string, number>;
  source_grounding_ready?: boolean;
  next_action: string;
  blocking_reasons?: string[];
  stage?: string;
  status?: string;
  progress_percent?: number;
  completed_units?: number;
  total_units?: number;
  error_code?: string;
  retryable?: boolean;
  source_title?: string;
  source_clearance?: string;
  parse_strategy?: string;
  review_mode?: string;
  run_kind?: "source_ingest" | "targeted_derivation" | "legacy_full";
  targeted_status?: string | null;
  human_decisions_complete?: boolean;
  artifact_mode?: string;
  structure_metrics?: Record<string, number>;
  scope_summary?: { mode?: string; selected_node_count?: number; scope_hash?: string };
  coverage?: { review_ready?: boolean; metrics?: Record<string, number> };
  /**
   * Targeted runs only: the complete source/coverage snapshot a 独立保存 must echo
   * back. Returned here so the review page never has to borrow the legacy
   * publish preview (`apply:false`) to learn these hashes.
   */
  target_source_anchor?: {
    source_run_id: string | null;
    source_document_id?: string | null;
    parse_run_id: string;
    document_ir_hash: string;
    coverage_state_hash: string;
    table_asset_hash: string;
  } | null;
  preflight?: {
    page_count?: number;
    parse_sources?: string[];
    unit_count?: number;
    estimated_input_tokens?: number;
    distiller_model_alias?: string;
    reviewer_model_alias?: string;
    ingestion_gate_passed?: boolean;
    table_structure_proven?: boolean;
  };
};

export type DocumentDistillationStructureNode = {
  structure_node_id: string;
  parent_id?: string | null;
  role: string;
  label: string;
  ordinal?: string;
  page_numbers: number[];
  eligible_for_distillation: boolean;
  status: string;
  source_role_confidence?: string;
  candidate_boundary_ids?: string[];
};

export type DocumentDistillationStructure = {
  schema_version: string;
  source_id: string;
  structure_map_hash: string;
  metrics: Record<string, number>;
  nodes: DocumentDistillationStructureNode[];
};

export type DocumentDistillationCoverage = {
  schema_version: string;
  scope_hash: string;
  structure_map_hash: string;
  coverage_hash: string;
  review_ready: boolean;
  metrics: Record<string, number>;
  grounded_extraction?: {
    coverage?: {
      eligible_units?: number;
      processed_units?: number;
      failed_units?: number;
      complete?: boolean;
    };
    fact_count?: number;
    verified_fact_count?: number;
    review_required_fact_count?: number;
    extractor?: string;
  };
  nodes: Array<{
    structure_node_id: string;
    role: string;
    in_scope: boolean;
    terminal_status: string;
    exclusion_reason?: string;
    candidate_item_ids: string[];
    continuation_count: number;
  }>;
};

export type DocumentSourceCoverageUnit = {
  coverage_unit_id: string;
  unit_type: string;
  source_ref: {
    source_type?: string;
    page_no?: number | null;
    page_numbers?: number[];
    table_id?: string;
    block_id?: string;
    row_id?: string;
    row_index?: number;
    cell_ids?: string[];
    caption_id?: string;
    footnote_id?: string;
  };
  coverage_status: "pending" | "extracted" | "no_eligible_knowledge" | "excluded_with_reason" | "needs_human_review" | "parse_failed";
  reason: string;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  candidate_item_ids_json: string[];
  spot_check_decision?: "confirmed" | "structure_mismatch" | null;
  value_tier_override?: string | null;
};

export type DocumentSourceCoverage = {
  schema_version: string;
  parse_run_id: string;
  document_ir_hash?: string;
  coverage_state_hash: string;
  coverage_complete: boolean;
  blocking_unit_count: number;
  table_asset_hash?: string | null;
  parse_status?: string;
  metrics: Record<string, number>;
  units: DocumentSourceCoverageUnit[];
  table_summaries?: DocumentTableSummary[];
};

export type DocumentTableSummary = {
  table_id: string;
  page_no?: number | null;
  page_numbers: number[];
  caption: string[];
  headers: unknown[];
  structure_status: string;
};

export type DocumentTablePreview = {
  table_id: string;
  page_no?: number | null;
  page_numbers: number[];
  caption: string[];
  footnote: string[];
  headers: unknown[];
  structure_status: string;
  cells: Array<{
    row_id: string;
    cell_id: string;
    row_index: number;
    column_index: number;
    rowspan: number;
    colspan: number;
    is_header: boolean;
    header_path: string[];
    text: string;
  }>;
};

export type DocumentDistillationCoverageResponse = {
  run_id: string;
  coverage: DocumentDistillationCoverage | null;
  source_coverage: DocumentSourceCoverage | null;
  table_preview?: DocumentTablePreview;
};

export type DocumentDistillationReviewItem = {
  item_id: string;
  item_type: string;
  statement_text: string;
  subject: Record<string, unknown>;
  page_numbers: number[];
  evidence_count: number;
  has_table_source: boolean;
  source_table_ids: string[];
  max_execution_class: string;
  candidate_hash: string;
  source_refs_hash: string;
  suggestion?: Record<string, unknown> | null;
  decision?: Record<string, unknown> | null;
  group_label?: string;
  extraction_engine?: string;
  alignment_status?: string;
};

export type DocumentDistillationReviewProgress = {
  candidate_count: number;
  decided_count: number;
  accepted_count: number;
  edited_accepted_count?: number;
  revise_count: number;
  rejected_count: number;
  merge_count: number;
  pending_count: number;
  complete: boolean;
  decisions: Array<Record<string, unknown>>;
};

export type DocumentDistillationRemediationCase = {
  case_id: string;
  run_id: string;
  collection_id?: string | null;
  case_type: string;
  triage_action?: "knowledge_repair" | "retrieval_followup" | "redistill" | "no_action" | null;
  status: string;
  answer_status?: string | null;
  note?: string | null;
  disposition_note?: string | null;
  created_at: string;
};

export type DocumentDistillationRepairRevision = {
  repair_revision_id: string;
  case_id: string;
  run_id: string;
  collection_id: string;
  repair_type: string;
  target_item_id?: string | null;
  target_stable_item_key?: string | null;
  replacement_item_id?: string | null;
  replacement_review_status?: string | null;
  replacement_item_hash?: string | null;
  replacement_source_refs_hash?: string | null;
  proposal_hash: string;
  status: string;
  created_by: string;
  reviewed_by?: string | null;
  activated_at?: string | null;
};

export type DocumentRepairEvidenceSelection =
  | { kind: "approved_ref"; item_id: string; ref_index: number }
  | { kind: "structural_block"; structural_block_id: string }
  | { kind: "candidate_ref"; candidate_item_id: string; expected_candidate_hash: string };

export type DocumentRepairContext = {
  case: {
    case_id: string;
    case_type: string;
    triage_action?: DocumentDistillationRemediationCase["triage_action"];
    status: string;
    note: string;
    version_id?: string | null;
    document_id?: string | null;
    document_title?: string | null;
    version_number?: number | null;
    projection_status?: string | null;
    projection_searchable?: boolean;
  };
  question_text: string;
  answer_text: string;
  target_items: Array<{
    item_id: string;
    item_type: string;
    statement_text: string;
    subject: Record<string, unknown>;
    source_refs: Array<{
      ref_index: number;
      source_text: string;
      page_no?: number | null;
      locator?: string | null;
      source_role?: string | null;
      quote_hash?: string | null;
    }>;
  }>;
  structural_candidates: Array<{
    structural_block_id: string;
    source_text: string;
    page_no?: number | null;
    locator?: string | null;
    source_role: string;
  }>;
  repair_revisions: Array<{
    repair_revision_id: string;
    repair_type: string;
    target_item_id?: string | null;
    status: string;
    created_by: string;
    reviewed_by?: string | null;
    statement_text: string;
    repair_note: string;
    evidence_sources: Array<{
      source_text: string;
      page_no?: number | null;
      locator?: string | null;
      source_role?: string | null;
    }>;
  }>;
};

export type DocumentRepairActivationResult = {
  repair_revision_id: string;
  status: "activated";
  knowledge_status: "activated";
  projection_status: "not_published" | "searchable" | "failed";
  projection_searchable: boolean;
  document_id?: string | null;
  version_id?: string | null;
  retrieval_mode?: "hybrid" | "lexical_only";
  error_code?: string | null;
};

export type DocumentDistillationEvidenceDetail = {
  item_id: string;
  item_type: string;
  subject: Record<string, unknown>;
  claim_text: string;
  condition_expression: Record<string, unknown>;
  required_facts: string[];
  source_refs: Array<Record<string, unknown>>;
  extraction_engine?: string;
  alignment_status?: string;
};

export type DocumentDistillationActionResult = Record<string, unknown>;

export type DistilledDocument = {
  document_id: string;
  title: string;
  status: "active" | "archived";
  current_version_id?: string | null;
  current_version_number?: number | null;
  current_run_id?: string | null;
};

export type DistilledDocumentVersion = {
  version_id: string;
  document_id: string;
  version_number: number;
  lifecycle_status: "staged" | "in_review" | "current" | "superseded" | "archived" | "blocked";
  run_id: string;
  collection_id: string;
  source_manifest_id: string;
  collection_content_hash?: string | null;
  created_at: string;
  activated_at?: string | null;
  projected_kb_doc_id?: string | null;
  projection_status?: "not_published" | "publishing" | "searchable" | "failed" | "superseded";
  projection_searchable?: boolean;
  projection_error?: string | null;
  retrieval_mode?: "hybrid" | "lexical_only" | null;
  semantic_ready?: boolean;
  expected_vector_count?: number;
  actual_vector_count?: number | null;
};

export type DistilledSkillKbProjectionResult = {
  document_id: string;
  version_id: string;
  projected_kb_doc_id: string;
  projection_hash: string;
  item_count: number;
  chunk_count: number;
  status: "ready" | "searchable" | "failed";
  dry_run: boolean;
  already_applied: boolean;
  error_code?: string;
  retrieval_mode?: "hybrid" | "lexical_only";
  semantic_ready?: boolean;
  embedding_status?: string;
  embedding_identity_hash?: string | null;
  expected_vector_count?: number;
  actual_vector_count?: number | null;
};

export type DocumentWorkspaceRun = {
  run_id: string;
  document_id?: string | null;
  source_file_id?: string | null;
  parse_strategy: string;
  source_title: string;
  source_authority: string;
  source_doc_type: string;
  artifact_mode: string;
  run_kind: "source_ingest" | "targeted_derivation" | "legacy_full";
  targeted_status?: "prepared" | "running" | "review_pending" | "partially_failed" | "source_stale" | "published" | "discarded" | "cancelled" | null;
  source_run_id?: string | null;
  source_parse_run_id?: string | null;
  source_document_ir_hash?: string | null;
  objective_text?: string;
  /**
   * Creation-time lineage only. It is deliberately *not* a publish baseline:
   * comparing it against the document's current version is what made publishing
   * one target expire every other pending target.
   */
  created_against_version_id?: string | null;
  stage: string;
  status: string;
  next_action: string;
  blocking_reasons: string[];
  progress_percent: number;
  completed_units?: number;
  total_units?: number;
  review_ready?: boolean | null;
  candidate_count: number;
  decided_count: number;
  accepted_count: number;
  updated_at: string;
  needs_attention: boolean;
};

/** One target's saved work result. Never carries `result_items_json`. */
export type DocumentTargetResultSummary = {
  target_result_id: string;
  target_run_id: string;
  document_id: string;
  objective_text: string;
  source_run_id?: string | null;
  source_document_id?: string | null;
  parse_run_id?: string;
  document_ir_hash?: string;
  status: "saved" | "stale";
  stale_reason?: string | null;
  revision: number;
  accepted_item_count: number;
  result_payload_hash: string;
  saved_at: string;
  updated_at: string;
};

/**
 * The derived status of one `{ run, target_result }` pair.
 *
 * `saved` outranks `review_pending` deliberately: a saved target may still be
 * re-reviewed, but counting it as 待审核 claims work that is already done.
 */
export type DocumentTargetPairStatus =
  | "running"
  | "prepared"
  | "review_pending"
  | "saved"
  | "stale"
  | "failed"
  | "discarded"
  | "cancelled"
  | "unknown";

export type DocumentTargetPair = {
  run: DocumentWorkspaceRun;
  target_result: DocumentTargetResultSummary | null;
  status: DocumentTargetPairStatus;
};

/**
 * Per-document target counts. Required, not optional: an optional shape gets
 * read as zero the moment a caller forgets it, which is exactly how a document
 * with three running targets reported "未创建".
 */
export type DocumentTargetSummary = {
  /** Only targets a worker is actually advancing. */
  running_count: number;
  /** Scoped but not started; used for the inline "待开始" note only. */
  prepared_count: number;
  review_pending_count: number;
  saved_count: number;
  stale_count: number;
  failed_count: number;
  target_count: number;
  /** Saved results the current merge version does not already contain. */
  updated_since_current_count: number;
  latest_updated_at: string | null;
};

export type DocumentLatestTarget = {
  run_id: string;
  objective_text: string;
  status: DocumentTargetPairStatus;
  review_ready?: boolean | null;
  candidate_count: number;
  decided_count: number;
  completed_units: number;
  total_units: number;
  progress_percent: number;
  updated_at: string;
  target_result: DocumentTargetResultSummary | null;
};

export type DocumentCurrentVersionMerge = {
  version_id: string;
  version_number?: number | null;
  merge_hash: string;
  input_refs: Array<{
    target_result_id: string;
    target_run_id?: string;
    objective_text?: string;
    revision: number;
    result_payload_hash: string;
  }>;
};

/** Admin activity counts for the 资料库 entry: target counts, not documents. */
/** Unfinished *task* counts — the same rows `/document-distillation` lists.
 *  Not target or document counts: a chip that counted saved targets advertised
 *  work the queue had nothing to show for. */
export type DocumentTargetActivitySummary = {
  running_count: number;
  review_pending_count: number;
  attention_count: number;
  total_count: number;
};

export type DocumentWorkspaceSummary = {
  document_id: string;
  title: string;
  source_authority: string;
  current_version_id?: string | null;
  current_version_number?: number | null;
  current_run_id?: string | null;
  active_run?: DocumentWorkspaceRun | null;
  source_run?: DocumentWorkspaceRun | null;
  current_source?: DocumentSourceIdentity | null;
  /** 一文多目标. There is no single `derivation_run` view of a document any more. */
  target_summary: DocumentTargetSummary;
  latest_target?: DocumentLatestTarget | null;
  current_task: string;
  open_feedback_count: number;
  chat_status: "ready" | "source_index_failed";
  source_status?: "ready" | "processing" | "failed";
  updated_at: string;
};

export type DocumentWorkspaceDetail = {
  document: DistilledDocument & { source_authority?: string; logical_source_key?: string };
  current_version?: DistilledDocumentVersion | null;
  current_version_merge?: DocumentCurrentVersionMerge | null;
  versions: DistilledDocumentVersion[];
  runs: DocumentWorkspaceRun[];
  active_run?: DocumentWorkspaceRun | null;
  source_run?: DocumentWorkspaceRun | null;
  current_source?: DocumentSourceIdentity | null;
  /** Compatibility projection of the one serial execution slot only. */
  derivation_run?: DocumentWorkspaceRun | null;
  /** The review workbench's unit: run + whether a person saved it. */
  targets: DocumentTargetPair[];
  target_summary: DocumentTargetSummary;
  updated_since_current_target_result_ids: string[];
  chat_status?: "ready" | "source_index_failed";
  source_status?: "ready" | "processing" | "failed";
  /** Whether `DocumentSourceWorkspace` may mount at all — never inferred from `chat_status`/`source_status`. */
  source_readiness: "ready" | "unavailable";
  source_reason: "ready" | "source_run_not_ready" | "document_source_index_unavailable";
  /** From the same document-scoped exact-recovery helper `/source-run/retry` enforces; never derived from `source_run` existing. */
  source_run_retryable: boolean;
  remediation_cases: DocumentDistillationRemediationCase[];
  current_task: string;
};

export type DocumentSourceIdentity = {
  document_id: string;
  source_run_id: string | null;
  parse_run_id: string;
  document_ir_hash: string;
  source_file_id: string;
  source_file_sha256: string;
  parse_status: string;
  source_index_status: "ready" | "failed";
  source_chunk_count: number;
  /** The canonical document this parse belongs to, once it has been rebuilt. */
  source_document_id?: string | null;
  /** The version the canonical document is currently *serving*. */
  canonical_active_parse_run_id?: string | null;
  /**
   * True when this parse run is the served canonical version. A rebuilt
   * document answers from the canonical KB projection and has no
   * `document_source` chunks, so `source_chunk_count` alone would report it as
   * broken.
   */
  canonical_source_ready?: boolean;
};

export type TargetedScopeNode = {
  structure_node_id: string;
  label: string;
  role: string;
  page_numbers: number[];
  matched: boolean;
  preview: string;
  table_ids: string[];
  eligible: boolean;
  estimated_unit_count: number;
  blocked: boolean;
  blocking_reason: string;
  untrusted_table_ids: string[];
};

export type TargetedScopePreview = DocumentSourceIdentity & {
  objective_text: string;
  objective_hash: string;
  expected_current_version_id: string | null;
  suggestions: TargetedScopeNode[];
  full_directory: TargetedScopeNode[];
  suggested_structure_node_ids: string[];
  estimated_unit_count: number;
  maximum_model_calls: number;
};

export type CurrentDerivedDocument = {
  document_id: string;
  document_title: string;
  current_version: {
    version_id: string;
    version_number: number;
    collection_id: string;
    published_at: string;
  } | null;
  objective: { text: string; hash: string } | null;
  source: Pick<
    DocumentSourceIdentity,
    | "source_run_id"
    | "source_document_id"
    | "parse_run_id"
    | "document_ir_hash"
    | "source_file_id"
    | "source_file_sha256"
  > | null;
  item_count: number;
  sections: Array<{
    section: string;
    page_numbers: number[];
    items: Array<{
      item_id: string;
      item_type: string;
      original_statement_text: string;
      statement_text: string;
      review_action: string;
      was_edited: boolean;
      page_numbers: number[];
      evidence: Array<{
        page_no?: number | null;
        quote_text: string;
        quote_hash: string;
        paragraph_id: string;
        source_chunk_id: string;
        document_block_id: string;
        table_id?: string | null;
        row_id?: string | null;
        cell_ids: string[];
        cell_header_paths: Record<string, string[]>;
      }>;
    }>;
  }>;
};

export type DocumentRelatedCandidate = {
  candidate_item_id: string;
  statement_text: string;
  item_type: string;
  review_bucket: "approved" | "accept" | "revise" | "reject" | "unreviewed";
  page_numbers: number[];
  evidence_count: number;
  candidate_hash: string;
  matched_terms: string[];
  match_score: number;
  can_create_omission: boolean;
};

function documentDistillationPath(runId: string, suffix = ""): string {
  return `/document-distillation/runs/${encodeURIComponent(runId)}${suffix}`;
}

export type DocumentKnowledgeTaskTab = "running" | "review" | "attention";

/**
 * Where a task's 创建时间 came from.
 *
 * `manifest` is the run's own recorded creation time. `document_fallback` means
 * the run had none (an old manifest, or no run at all) and the document row was
 * used instead. The distinction is shown, never smoothed over: `updated_at` is
 * not an acceptable stand-in for a creation time.
 */
export type DocumentKnowledgeTaskCreatedAtSource = "manifest" | "document_fallback";

/** One row of unfinished work. `/document-distillation` is a queue, not a
 *  document index — a fully saved, answerable document produces no task at all. */
export type DocumentKnowledgeTask = {
  task_kind: "source" | "target";
  document_id: string;
  document_title?: string | null;
  run_id?: string | null;
  queue_tab: DocumentKnowledgeTaskTab;
  queue_reason: string;
  stage: string;
  progress_percent: number;
  objective_text?: string | null;
  updated_at: string;
  created_at?: string | null;
  created_at_source?: DocumentKnowledgeTaskCreatedAtSource | null;
};

/**
 * One document's read-only 文档知识 projection for a 资料库 row.
 *
 * `source_task` and `latest_target_task` are deliberately separate: a document
 * can be 原文 building *and* hold a running target at the same time, and one
 * collapsed "latest task" would hide whichever of the two happened to be older.
 *
 * `projection_state = "unavailable"` is a per-document degradation. The file
 * list, its pagination and its selection keep working; only this row's target
 * summary is unknown.
 */
export type LibraryDocumentProjection = {
  target_summary: DocumentTargetSummary | null;
  source_task: DocumentKnowledgeTask | null;
  latest_target_task: DocumentKnowledgeTask | null;
  source_qa: {
    state: "none" | "processing" | "available" | "available_with_limits" | "failed";
    document_id: string;
    source_document_id: string | null;
    parse_run_id: string | null;
    limitations: string[];
    reason: string | null;
  } | null;
  organization: {
    headline_state:
      | "not_started"
      | "prepared"
      | "running"
      | "review_pending"
      | "needs_attention"
      | "saved"
      | "published"
      | "published_with_updates";
    target_summary: DocumentTargetSummary;
    current_version_id: string | null;
  } | null;
  projection_state: "ready" | "unavailable";
};

export type LibraryDocumentProjectionResponse = {
  activity: DocumentTargetActivitySummary;
  documents: Record<string, LibraryDocumentProjection>;
};

/** Documents per `library-projection` request, mirroring the backend cap. */
export const LIBRARY_PROJECTION_MAX_DOCUMENT_IDS = 100;

/**
 * The 资料库 file table's 文档知识 column, for the document ids on this page.
 *
 * Admin-only by contract. The library page must simply not call it for
 * member/viewer rather than calling it and swallowing a 403.
 */
export async function getLibraryDocumentProjection(
  documentIds: string[],
): Promise<LibraryDocumentProjectionResponse> {
  const params = new URLSearchParams();
  for (const documentId of documentIds) params.append("document_id", documentId);
  const query = params.toString();
  return requestJson(`/document-distillation/library-projection${query ? `?${query}` : ""}`);
}

export async function getDocumentDistillationWorkspace(): Promise<{
  tasks: DocumentKnowledgeTask[];
  counts: Record<DocumentKnowledgeTaskTab, number>;
  total: number;
}> {
  return requestJson("/document-distillation/workspace");
}

export async function getDocumentWorkspace(documentId: string): Promise<DocumentWorkspaceDetail> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/workspace`);
}

export async function createDocumentDistillationIntake(payload: {
  file: File;
  source_title: string;
  source_doc_type: string;
  source_authority: string;
  document_id?: string;
  source_clearance: "cleared" | "local_only";
  parse_strategy: "fast" | "vlm_ocr" | "force_vlm_ocr" | "mineru_table_first";
  ocr_transmission_authorized: boolean;
}): Promise<{ document_id: string; run_id: string; source_title: string; stage: string; next_action: string }> {
  const form = new FormData();
  form.append("file", payload.file);
  form.append("source_title", payload.source_title);
  form.append("source_doc_type", payload.source_doc_type);
  form.append("source_authority", payload.source_authority);
  form.append("document_id", payload.document_id || "");
  form.append("source_clearance", payload.source_clearance);
  form.append("phi_attestation", "false");
  form.append("parse_strategy", payload.parse_strategy);
  form.append("ocr_transmission_authorized", String(payload.ocr_transmission_authorized));
  return requestFormData("/document-distillation/intakes", form);
}

export type LibraryFileIntakeResult = {
  document_id: string;
  run_id: string | null;
  stage: string;
  next_action: string;
  reused_existing_document: boolean;
  recovery_action?: string;
};

/**
 * Fields the library-file endpoint still accepts but this entry point does not
 * let the user choose.
 *
 * `source_doc_type` is not consumed when the canonical path creates the
 * workbench document; `source_clearance` only ever rejects `blocked`, which this
 * UI never offers; `parse_strategy` / `ocr_transmission_authorized` feed the
 * intake-time parse-plan pre-check only — the canonical ingest's real strategy
 * belongs to the file's existing 资料库 record or the system default. They are
 * kept in one place so no component or page can drift into implying the user
 * chose them. Narrowing the request DTO itself is deliberately Later.
 */
const LIBRARY_FILE_INTAKE_COMPAT = {
  source_doc_type: "other",
  source_clearance: "local_only",
  parse_strategy: "fast",
  ocr_transmission_authorized: false,
} as const;

/**
 * Establish 文档知识 on a file that already lives in 资料库, for the first time.
 *
 * Reuses the existing file_id — no re-upload, no second files row. There is
 * deliberately no `document_id`: adding a new version of an existing document
 * stays in the document workbench, so the library entry cannot re-point a
 * document at a different file. Only the two values that cannot be safely
 * deferred are exposed: the title and the source authority, both of which enter
 * the new document's identity.
 */
export async function createDocumentKnowledgeFromLibraryFile(
  fileId: string,
  payload: { source_title: string; source_authority: string },
): Promise<LibraryFileIntakeResult> {
  return requestJson(
    `/document-distillation/library-files/${encodeURIComponent(fileId)}/intake`,
    {
      method: "POST",
      body: JSON.stringify({
        source_title: payload.source_title,
        source_authority: payload.source_authority,
        ...LIBRARY_FILE_INTAKE_COMPAT,
      }),
    },
  );
}

/**
 * Recover a 文档知识 whose run left no artefact to retry, on the *original*
 * document.
 *
 * Same idempotent file-scoped endpoint, different action: nothing is being
 * created, so nothing is asked of the user. The exact binding this file already
 * has decides the outcome server-side — `source_authority` is only consulted
 * when there is no exact binding, so the compat `unknown` cannot move an
 * exactly-bound file onto another document, and the compat title is never
 * written on the recovery branch.
 *
 * The response is verified rather than trusted: a reply that is not the same
 * document, or not marked as reused, means the click created something instead
 * of recovering it, and the caller must not navigate to it.
 */
export async function recoverDocumentKnowledgeFromLibraryFile(
  fileId: string,
  payload: { original_name: string; expected_document_id: string },
): Promise<LibraryFileIntakeResult> {
  const result = await requestJson<LibraryFileIntakeResult>(
    `/document-distillation/library-files/${encodeURIComponent(fileId)}/intake`,
    {
      method: "POST",
      body: JSON.stringify({
        source_title: payload.original_name,
        source_authority: "unknown",
        ...LIBRARY_FILE_INTAKE_COMPAT,
      }),
    },
  );
  if (!result.reused_existing_document || result.document_id !== payload.expected_document_id) {
    throw new Error("恢复没有落回原来的文档知识，已停止跳转，请刷新后在文档知识任务中核对。");
  }
  return result;
}

/** One 原文切片 of the document's current source run — the basis of 文档问答. */
export type DocumentSourceChunk = {
  chunk_id: string;
  page_no: number | null;
  paragraph_id: string;
  chunk_text: string;
};

export type DocumentSourceChunkPage = {
  document_id: string;
  source_run_id: string | null;
  source_document_id?: string | null;
  parse_run_id: string;
  /** Alias of `matched_total`, kept for callers that only page one result set. */
  total: number;
  /** Chunks in the current source run, ignoring any query. */
  source_total: number;
  /** Chunks the current query matched; equal to `source_total` without a query. */
  matched_total: number;
  offset: number;
  limit: number;
  /** The printed page this read was filtered by; `null` = the whole source. */
  page_no: number | null;
  items: DocumentSourceChunk[];
};

/**
 * One page of the document's current 原文切片.
 *
 * `pageNo` narrows the read to a single printed page so a side-by-side viewer
 * and this list can stay on the same page; pass `null` for the whole source,
 * which is what a cross-page full-text search needs.
 */
export async function getCurrentDocumentSourceChunks(
  documentId: string,
  offset: number,
  limit: number,
  q?: string,
  pageNo?: number | null,
): Promise<DocumentSourceChunkPage> {
  return requestJson<DocumentSourceChunkPage>(
    withQuery(`/document-distillation/documents/${encodeURIComponent(documentId)}/source-chunks`, {
      offset: String(offset),
      limit: String(limit),
      q: (q || "").trim() || undefined,
      page_no: pageNo != null && pageNo >= 1 ? String(pageNo) : undefined,
    }),
  );
}

export async function retryCurrentDocumentSourceIndex(
  documentId: string,
): Promise<{ document_id: string; source_readiness: Record<string, unknown> }> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/source-index/retry`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

/**
 * Re-enqueue *this document's own* 原文 run — never a run id supplied by the
 * caller, so this can only ever retry the document's own exact-bound run.
 * Refused with a 409 (`document_source_run_not_retryable` /
 * `document_source_already_available`) when the resolver cannot prove one.
 */
export async function retryDocumentSourceRun(documentId: string): Promise<{
  document_id: string;
  run_state: string | null;
  recovery_action: string;
  run_id: string;
  job_id: string;
  attempt_no?: number;
  status: string;
  /** True when a live job was already queued/deferred/in-progress — nothing new was enqueued. */
  already_active: boolean;
}> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/source-run/retry`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function previewTargetedDocumentScope(
  documentId: string,
  objectiveText: string,
): Promise<TargetedScopePreview> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/targeted-scope-preview`, {
    method: "POST",
    body: JSON.stringify({ objective_text: objectiveText }),
  });
}

export async function createTargetedDocumentDerivation(
  documentId: string,
  payload: {
    objective_text: string;
    objective_hash: string;
    source_run_id?: string;
    source_document_id?: string | null;
    parse_run_id: string;
    document_ir_hash: string;
    selected_structure_node_ids: string[];
    model_transmission_authorized: boolean;
  },
): Promise<{ run_id: string; targeted_status: string; unit_count: number; maximum_model_calls: number }> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/targeted-derivations`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function discardTargetedDocumentDerivation(
  documentId: string,
  runId: string,
): Promise<{ run_id: string; targeted_status: string }> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/targeted-derivations/${encodeURIComponent(runId)}/discard`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function reauthorizeTargetedDocumentDerivationModel(
  documentId: string,
  runId: string,
): Promise<{
  document_id: string;
  run_id: string;
  reauthorization_id: string;
  failed_unit_count: number;
  preserved_completed_unit_count: number;
  resolved_model: { model_alias?: string; model_name?: string } | null;
}> {
  // Retry changes no version, so it carries no version guard.
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/targeted-derivations/${encodeURIComponent(runId)}/reauthorize-model`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

/** The snapshot a 独立保存 must echo back; every value comes from the server. */
export type DocumentTargetResultSaveSnapshot = {
  expected_scope_hash: string;
  expected_decisions_hash: string;
  expected_parse_run_id: string;
  expected_coverage_state_hash: string;
  expected_table_asset_hash: string;
  /** Absent only on the very first save; never guessed locally. */
  expected_result_revision?: number | null;
};

export async function saveDocumentTargetResult(
  documentId: string,
  runId: string,
  snapshot: DocumentTargetResultSaveSnapshot,
): Promise<DocumentTargetResultSummary & { already_saved: boolean }> {
  return requestJson(
    `/document-distillation/documents/${encodeURIComponent(documentId)}/targeted-derivations/${encodeURIComponent(runId)}/save-result`,
    { method: "POST", body: JSON.stringify(snapshot) },
  );
}

export type DocumentTargetMergeCandidate = {
  candidate_id: string;
  target_result_id: string;
  objective_text: string;
  statement_text: string;
  page_numbers: number[];
};

export type DocumentTargetMergeConflictGroup = {
  conflict_group_id: string;
  item_type: string;
  subject: Record<string, unknown>;
  condition_expression: Record<string, unknown>;
  candidates: DocumentTargetMergeCandidate[];
};

export type DocumentTargetMergeCoverageSummary = {
  approved_item_count: number;
  drug_ids: string[];
  population_ids: string[];
  structured_table_count: number | null;
};

export type DocumentTargetMergePreview = {
  document_id: string;
  expected_current_version_id: string | null;
  current_version_number?: number | null;
  /** Canonical, recomputed server-side; publish must send this exact value back. */
  merge_hash: string;
  input_refs: Array<{
    target_result_id: string;
    target_run_id: string;
    objective_text: string;
    revision: number;
    result_payload_hash: string;
  }>;
  invalid_inputs: Array<{ target_result_id: string; reason: string }>;
  candidate_count: number;
  merged_item_count: number;
  exact_duplicate_count: number;
  duplicate_groups: Array<{
    kept_candidate_id: string;
    claim_text: string;
    dropped_candidate_ids: string[];
    target_result_ids: string[];
  }>;
  conflict_groups: DocumentTargetMergeConflictGroup[];
  conflict_selections: Record<string, string[]>;
  unresolved_conflict_group_ids: string[];
  coverage_comparison: {
    old: DocumentTargetMergeCoverageSummary;
    new: DocumentTargetMergeCoverageSummary;
    regression: boolean;
    reasons: string[];
  };
  allow_coverage_regression: boolean;
  must_confirm: string[];
  publishable: boolean;
};

/** Selections travel as `{ conflict_group_id, selected_candidate_ids }` — never indexes. */
export type DocumentTargetMergeSelection = {
  conflict_group_id: string;
  selected_candidate_ids: string[];
};

export async function previewDocumentTargetMerge(
  documentId: string,
  payload: {
    target_result_ids: string[];
    conflict_selections?: DocumentTargetMergeSelection[];
    allow_coverage_regression?: boolean;
  },
): Promise<DocumentTargetMergePreview> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/target-merge/preview`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export type DocumentTargetMergePublishResult = {
  document_id: string;
  document_title?: string;
  version_id: string;
  version_number: number;
  collection_id: string;
  run_id: string;
  merge_operation_id: string;
  merge_hash: string;
  merged_item_count: number;
  exact_duplicate_count: number;
  input_refs: DocumentTargetMergePreview["input_refs"];
};

export async function publishDocumentTargetMerge(
  documentId: string,
  payload: {
    target_result_ids: string[];
    conflict_selections?: DocumentTargetMergeSelection[];
    allow_coverage_regression?: boolean;
    expected_current_version_id: string | null;
    expected_merge_hash: string;
  },
): Promise<DocumentTargetMergePublishResult> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/target-merge/publish`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getCurrentDerivedDocument(
  documentId: string,
): Promise<CurrentDerivedDocument> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/current-derived`);
}

export async function listDocumentRelatedCandidates(
  documentId: string,
  caseId: string,
  query = "",
): Promise<{ document_id: string; case_id: string; run_id: string; items: DocumentRelatedCandidate[]; buckets: Record<string, number> }> {
  const suffix = query ? `?q=${encodeURIComponent(query)}` : "";
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/remediation-cases/${encodeURIComponent(caseId)}/related-candidates${suffix}`);
}

export async function redistillDocumentRemediationCase(
  documentId: string,
  caseId: string,
  payload: { mode: "related" | "full"; selected_structure_node_ids?: string[] },
): Promise<Record<string, unknown>> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/remediation-cases/${encodeURIComponent(caseId)}/redistill`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function createDocumentRetestSession(
  documentId: string,
  caseId: string,
): Promise<ChatSession & { case_id: string; question_text: string }> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/remediation-cases/${encodeURIComponent(caseId)}/retest-session`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function listDistilledDocuments(currentOnly = false): Promise<{ documents: DistilledDocument[] }> {
  return requestJson(currentOnly ? "/document-distillation/current-documents" : "/document-distillation/documents");
}

export async function listDistilledDocumentVersions(documentId: string): Promise<{ versions: DistilledDocumentVersion[] }> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/versions`);
}

export async function transitionDistilledDocumentVersion(documentId: string, versionId: string, action: "mark-in-review" | "activate" | "rollback" | "archive", payload: { apply: boolean; reason?: string; expected_current_version_id?: string | null }): Promise<DistilledDocumentVersion> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/versions/${encodeURIComponent(versionId)}/${action}`, {
    method: "POST", body: JSON.stringify(payload),
  });
}

export async function publishDistilledVersionToSkillKb(
  documentId: string,
  versionId: string,
  apply = false,
): Promise<DistilledSkillKbProjectionResult> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/versions/${encodeURIComponent(versionId)}/publish-skill-kb`, {
    method: "POST",
    body: JSON.stringify({ apply }),
  });
}

export async function createCurrentDocumentChatSession(documentId: string): Promise<ChatSession> {
  return requestJson(`/document-distillation/documents/${encodeURIComponent(documentId)}/chat-session`, {
    method: "POST", body: JSON.stringify({ document_id: documentId }),
  });
}

export async function createDocumentSetChatSession(
  documentIds: string[],
  options: { controlledExcerptExperiment?: boolean } = {},
): Promise<ChatSession> {
  return requestJson("/document-distillation/document-set/chat-session", {
    method: "POST",
    body: JSON.stringify({
      document_ids: documentIds,
      controlled_excerpt_experiment: options.controlledExcerptExperiment === true,
    }),
  });
}

export async function createControlledEvidenceChatSession(payload: {
  scopeKind: "knowledge_base" | "explicit_comparison";
  fileIds?: string[];
  collectionIds?: string[];
  modelName?: string;
}): Promise<ChatSession> {
  return requestJson<ChatSession>("/library/controlled-evidence-chat-session", {
    method: "POST",
    body: JSON.stringify({
      scope_kind: payload.scopeKind,
      file_ids: payload.fileIds || [],
      collection_ids: payload.collectionIds || [],
      model_name: payload.modelName || null,
    }),
  });
}

export async function preflightDocumentDistillationRun(runId: string): Promise<DocumentDistillationActionResult> {
  return requestJson<DocumentDistillationActionResult>(documentDistillationPath(runId, "/preflight"), {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function getDocumentDistillationStructure(runId: string): Promise<{ run_id: string; structure: DocumentDistillationStructure }> {
  return requestJson<{ run_id: string; structure: DocumentDistillationStructure }>(documentDistillationPath(runId, "/structure"));
}

export async function confirmDocumentDistillationScope(
  runId: string,
  payload: {
    mode: "full" | "selected" | "custom";
    objective_text?: string;
    selected_structure_node_ids?: string[];
    selected_knowledge_types?: string[];
    desired_outlets?: string[];
  },
): Promise<DocumentDistillationActionResult> {
  return requestJson<DocumentDistillationActionResult>(documentDistillationPath(runId, "/scope"), {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function getDocumentDistillationCoverage(runId: string, tableId?: string): Promise<DocumentDistillationCoverageResponse> {
  const query = tableId ? `?table_id=${encodeURIComponent(tableId)}` : "";
  return requestJson<DocumentDistillationCoverageResponse>(documentDistillationPath(runId, `/coverage${query}`));
}

export async function updateDocumentDistillationCoverage(
  runId: string,
  payload: {
    expected_coverage_state_hash: string;
    updates: Array<{
      coverage_unit_id: string;
      coverage_status?: "extracted" | "no_eligible_knowledge" | "excluded_with_reason";
      reason?: string;
      spot_check_decision?: "confirmed" | "structure_mismatch";
    }>;
  },
): Promise<{ run_id: string; source_coverage: DocumentSourceCoverage }> {
  return requestJson<{ run_id: string; source_coverage: DocumentSourceCoverage }>(documentDistillationPath(runId, "/coverage"), {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function saveDocumentDistillationResolutions(
  runId: string,
  payload: {
    expected_structure_map_hash: string;
    expected_scope_hash: string;
    decisions: Array<Record<string, unknown>>;
  },
): Promise<DocumentDistillationActionResult> {
  return requestJson<DocumentDistillationActionResult>(documentDistillationPath(runId, "/resolutions"), {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function startDocumentDistillationRun(runId: string, retry = false): Promise<DocumentDistillationActionResult> {
  return requestJson<DocumentDistillationActionResult>(documentDistillationPath(runId, retry ? "/retry" : "/start"), {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function listDocumentDistillationReviewItems(runId: string): Promise<{
  run_id: string;
  items: DocumentDistillationReviewItem[];
  decisions_hash: string;
}> {
  return requestJson<{
    run_id: string;
    items: DocumentDistillationReviewItem[];
    decisions_hash: string;
  }>(documentDistillationPath(runId, "/review-items"));
}

export async function getDocumentDistillationEvidenceDetail(runId: string, itemId: string): Promise<DocumentDistillationEvidenceDetail> {
  return requestJson<DocumentDistillationEvidenceDetail>(documentDistillationPath(runId, `/review-items/${encodeURIComponent(itemId)}/evidence`));
}

export async function saveDocumentDistillationContentDecisions(
  runId: string,
  decisions: Array<Record<string, unknown>>,
  expectedDecisionsHash: string,
): Promise<DocumentDistillationActionResult> {
  return requestJson<DocumentDistillationActionResult>(documentDistillationPath(runId, "/content-decisions"), {
    method: "PATCH",
    body: JSON.stringify({ decisions, expected_decisions_hash: expectedDecisionsHash }),
  });
}

export async function getDocumentDistillationReviewProgress(runId: string): Promise<DocumentDistillationReviewProgress> {
  return requestJson<DocumentDistillationReviewProgress>(documentDistillationPath(runId, "/review-progress"));
}

export async function triageDocumentDistillationRemediationCase(
  runId: string,
  caseId: string,
  payload: { triage_action: "knowledge_repair" | "retrieval_followup" | "redistill" | "no_action"; note?: string },
): Promise<DocumentDistillationRemediationCase> {
  return requestJson<DocumentDistillationRemediationCase>(documentDistillationPath(runId, `/remediation-cases/${encodeURIComponent(caseId)}/triage`), {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function getDocumentDistillationRepairContext(
  runId: string,
  caseId: string,
  query = "",
): Promise<DocumentRepairContext> {
  const suffix = query ? `?q=${encodeURIComponent(query)}` : "";
  return requestJson<DocumentRepairContext>(documentDistillationPath(runId, `/remediation-cases/${encodeURIComponent(caseId)}/repair-context${suffix}`));
}

export async function createDocumentDistillationRepairRevision(
  runId: string,
  caseId: string,
  proposal: {
    repair_type: "claim_correction" | "citation_replacement" | "omission" | "retraction";
    target_item_id?: string | null;
    claim_text?: string;
    knowledge_category?: "recommendation" | "dose" | "administration" | "conditional_indication" | "definition" | "policy_constraint" | "evidence_summary" | "other";
    topic?: string;
    evidence_selections?: DocumentRepairEvidenceSelection[];
    note?: string;
  },
): Promise<DocumentDistillationRepairRevision> {
  return requestJson<DocumentDistillationRepairRevision>(documentDistillationPath(runId, `/remediation-cases/${encodeURIComponent(caseId)}/repair-revisions`), {
    method: "POST", body: JSON.stringify(proposal),
  });
}

export async function approveAndActivateDocumentDistillationRepairRevision(
  runId: string,
  revisionId: string,
  note = "",
): Promise<DocumentRepairActivationResult> {
  return requestJson<DocumentRepairActivationResult>(documentDistillationPath(runId, `/repair-revisions/${encodeURIComponent(revisionId)}/approve-and-activate`), {
    method: "POST",
    body: JSON.stringify({ note }),
  });
}

export async function rejectDocumentDistillationRepairRevision(
  runId: string,
  revisionId: string,
  note: string,
): Promise<DocumentDistillationRepairRevision> {
  return requestJson<DocumentDistillationRepairRevision>(documentDistillationPath(runId, `/repair-revisions/${encodeURIComponent(revisionId)}/reject`), {
    method: "POST",
    body: JSON.stringify({ decision: "rejected", note }),
  });
}

export async function resolveDocumentDistillationRemediationCase(
  runId: string,
  caseId: string,
): Promise<DocumentDistillationRemediationCase> {
  return requestJson<DocumentDistillationRemediationCase>(documentDistillationPath(runId, `/remediation-cases/${encodeURIComponent(caseId)}/resolve`), {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function setDocumentChatFeedback(
  sessionId: string,
  messageId: string,
  payload: {
    reaction: "up" | "down" | "none";
    case_type?: string;
    note?: string;
  },
): Promise<import("@/lib/document-grounded-chat").DocumentFeedbackState> {
  return requestJson<import("@/lib/document-grounded-chat").DocumentFeedbackState>(
    `/chat/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/document-feedback`,
    { method: "PUT", body: JSON.stringify(payload) },
  );
}

export async function getDocumentChatSource(
  sessionId: string,
  messageId: string,
  sourceKey: string,
): Promise<import("@/lib/document-grounded-chat").DocumentSourceDetail> {
  return requestJson<import("@/lib/document-grounded-chat").DocumentSourceDetail>(
    `/chat/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/document-sources/${encodeURIComponent(sourceKey)}`,
  );
}

export async function getDocumentDistillationStatus(
  runId: string,
  collectionId?: string,
): Promise<DocumentDistillationStatus> {
  const query = collectionId ? `?collection_id=${encodeURIComponent(collectionId)}` : "";
  return requestJson<DocumentDistillationStatus>(documentDistillationPath(runId, `/status${query}`));
}

export type SnapshotDetail = {
  access_level: "full" | "summary_only";
  manifest: {
    snapshot_version: string;
    skill_id: string;
    skill_name: string;
    version_id: string;
    version_label: string;
    published_at: string;
    content_digest: string;
    runtime_adapter: string;
    domain_engine: string;
    pack_format: string;
    source_files: Array<{ name: string; size: number; sha256: string }>;
    compiled_files: Array<{ name: string; size: number; sha256: string }>;
  };
  source: Record<string, unknown> | null;
  compiled: Record<string, unknown> | null;
};

export type SnapshotDiff = {
  version_a: string;
  version_b: string;
  digest_a: string;
  digest_b: string;
  added_files: string[];
  removed_files: string[];
  changed_files: Array<{ name: string; diff_summary: string }>;
  reasoning_schema_diff: {
    units_added: string[];
    units_removed: string[];
    units_changed: Array<{ unit_id: string; changes: string[] }>;
  } | null;
};

export async function diffSkillVersionSnapshots(
  skillId: string,
  versionA: string,
  versionB: string,
): Promise<SnapshotDiff> {
  return requestJson(`/skills/${skillId}/snapshots/diff?a=${versionA}&b=${versionB}`);
}


export type RerankerSettings = {
  backend: "local" | "remote"; api_base: string; model_name: string;
  timeout_seconds: number; version: number; enabled: boolean;
  local_model_name: string; key_configured: boolean; source: string;
};
export const getRerankerSettings = () => requestJson<RerankerSettings>("/settings/reranker");
export const updateRerankerSettings = (body: Pick<RerankerSettings, "backend" | "api_base" | "model_name" | "timeout_seconds" | "version"> & {api_key?: string}) =>
  requestJson<RerankerSettings>("/settings/reranker", {method: "PUT", body: JSON.stringify(body)});
export const testRerankerSettings = () => requestJson<{ok: boolean; reason?: string; elapsed_ms?: number}>("/settings/reranker/test", {method: "POST"});


export type CatalogCategory = "input" | "material" | "knowledge" | "computation" | "judgement" | "output" | "guarantee";
export type CatalogEntryRef = { id: string; version: string | number; variant?: string | null };
export type CatalogAvailability = { available: boolean; reasons: string[]; prerequisites: string[] };
export type CatalogAcceptanceRef = {
  record_id: string; kind: "offline_contract" | "real_data" | "business_review" | "authoring_regression" | "consistency";
  entry_ref: CatalogEntryRef; binding_ref: string; status: "passed" | "failed" | "pending" | "stale";
  code_revision?: string; implementation_hash?: string; dependencies: Record<string, string>;
  dataset_ref?: string; protocol_ref?: string; result_ref?: string; result_hash?: string;
  metrics: Record<string, unknown>; limitations: string[]; approved_by?: string; approved_at?: string;
};
export type CatalogBinding = {
  id: string; variant?: string; implementation_hash?: string; runtime_mode?: string; protocol?: string; tool_name?: string;
  node_type?: string; adapter?: string; profile?: string; resource_ref?: { kind: string; id: string };
  connection_id?: string; operation_id?: string; effect: string; required_context: string[];
  selectable_as: string[]; gate_refs: string[]; inputs: unknown; parameters: Record<string, unknown>;
  outputs: unknown; budgets: Record<string, unknown>; evidence_boundary: string; availability: CatalogAvailability;
  acceptance_refs: CatalogAcceptanceRef[]; consistency_refs: CatalogAcceptanceRef[];
};
export type CatalogEntry = CatalogEntryRef & {
  category: CatalogCategory; kind: "input_type" | "block" | "tool" | "node" | "template" | "resource" | "guarantee";
  label: string; explanation: { what: string; when: string; when_not: string; example: string };
  inputs: unknown; parameters: Record<string, unknown>; outputs: unknown; evidence_boundary: string;
  dependencies: string[]; composition: Record<string, unknown>; bindings: CatalogBinding[];
  status: "trial" | "accepted" | "unavailable"; audience: string[]; visibility: "public" | "admin_dev";
  acceptance_stale?: boolean;
  selectable: boolean; availability: CatalogAvailability; acceptance_refs: CatalogAcceptanceRef[];
  consistency_refs: CatalogAcceptanceRef[]; metadata_gaps: string[];
};
export type CatalogSliceMetadata = {
  catalog_entry_ref?: CatalogEntryRef; available?: boolean; selectable?: boolean;
  catalog_status?: CatalogEntry["status"]; unavailable_reason?: string | null;
  acceptance_stale?: boolean;
};
export type RuntimeCapabilityCatalog = {
  schema_version: "runtime_capability_catalog_v2"; catalog_revision: string; availability_scope: string;
  selection_policy: { template_required_for: string[] };
  categories: CatalogCategory[]; entries: CatalogEntry[];
  input_types: (CatalogSliceMetadata & { id: string; description: string; input_only: boolean; available: boolean })[];
  tools: (CatalogSliceMetadata & { id: string; label: string; description: string; required_context: string[];
    required_input_types: string[]; effect: string; evidence_boundary: string; available: boolean })[];
  material_blocks: (CatalogSliceMetadata & Record<string, unknown>)[];
  templates: (CatalogSliceMetadata & CatalogEntryRef & Record<string, unknown>)[];
  nodes: (CatalogSliceMetadata & WorkflowV2NodeCatalogEntry)[];
  workflow_contract: Omit<WorkflowV2NodeCatalog, "nodes">;
  resources: WorkflowV2ResourceCatalog & { catalog_revision: string; status: "projected" | "not_projected" };
  operations: ExternalOperationCatalog & { catalog_revision: string };
  source_coverage?: { source_key: { source_id: string; item_id: string; environment: string; contract_revision?: string };
    verdict: string; canonical_ref?: string; excluded_reason?: string; binding_scope: string; decision_ref: string }[];
};
export function getRuntimeCapabilityCatalog(): Promise<RuntimeCapabilityCatalog> {
  return requestJson("/skills/runtime-capability-catalog");
}

// Fixed encounter batch: the server owns wrapper selection and all ACL checks.
export function getBatchCheckReadiness(skillId: string, versionId: string, trial = false) {
  return requestJson<{ ready: boolean; focus_field_key?: string; reason?: string; wrapper_version_id?: string }>(
    withQuery('/skill-runs/batch-check/readiness', { skill_id: skillId, skill_version_id: versionId, trial: String(trial) }));
}
// Mirrors backend BATCH_OBJECT_MAX (schemas/skill_runs.py): objects per table or record batch.
export const BATCH_OBJECT_MAX = 300;
export type BatchCheckCreatePayload = { chat_origin?: ChatRunOrigin; client_request_id?: string; skill_id: string; skill_version_id: string;
  encounters: import('@/components/skill-run/batch-check-types').BatchResource[]; focus: string; trial?: boolean; general_input?: Record<string, unknown> };
export function createBatchCheck(payload: BatchCheckCreatePayload) {
  return requestJson<{ run_id: string }>('/skill-runs/batch-check', { method: 'POST', body: JSON.stringify(payload) });
}
export function getBatchCheckSummary(runId: string) {
  return requestJson<import('@/components/skill-run/batch-check-types').BatchSummary>(`/skill-runs/${encodeURIComponent(runId)}/batch-check`);
}
export function continueBatchCheck(runId: string) {
  return requestJson<{ status: string }>(`/skill-runs/${encodeURIComponent(runId)}/continue`, { method: 'POST' });
}
// Table batches only: re-review the failed groups in the same run; successful groups keep their results.
export function rerunFailedTableGroups(runId: string) {
  return requestJson<{ status: string }>(`/skill-runs/${encodeURIComponent(runId)}/table-review/rerun-failed`, { method: 'POST' });
}
export async function downloadBatchCheck(runId: string): Promise<Blob> {
  const response = await fetch(`${API_BASE}/skill-runs/${encodeURIComponent(runId)}/batch-check/export`, {
    headers: userHeaders(), cache: 'no-store',
  });
  if (!response.ok) throw new Error(response.status === 403 ? '病历访问权限已变化，无法导出。' : 'Excel 下载失败。');
  return response.blob();
}

export function inspectTableReview(payload: { skill_id: string; skill_version_id: string; file_id: string; sheet?: string }) {
  return requestJson<import('@/components/skill-run/table-review-types').TableInspection>('/skill-runs/table-review/inspect', { method: 'POST', body: JSON.stringify(payload) });
}
export function previewTableReview(payload: { skill_id: string; skill_version_id: string; file_id: string; mapping: import('@/components/skill-run/table-review-types').TableMapping }) {
  return requestJson<import('@/components/skill-run/table-review-types').TablePreview>('/skill-runs/table-review/preview', { method: 'POST', body: JSON.stringify(payload) });
}
export type TableReviewStartPayload = { chat_origin?: ChatRunOrigin; skill_id: string; skill_version_id: string; file_id: string; mapping: import('@/components/skill-run/table-review-types').TableMapping; material_hash: string };
export function startTableReview(payload: TableReviewStartPayload) {
  return requestJson<{ run_id: string }>('/skill-runs/table-review/start', { method: 'POST', body: JSON.stringify(payload) });
}
export function getTableReviewSummary(runId: string) {
  return requestJson<import('@/components/skill-run/table-review-types').TableSummary>(`/skill-runs/${encodeURIComponent(runId)}/table-review/summary`);
}
export type TableSourceDisplay = {
  file_id: string;
  file_hash: string;
  sheet: string;
  header_rows: number[];
  columns: {column: string; field: string; levels: {text: string; anchor: string}[]}[];
  rows: {row: number; reference_text: string;
    cells: {column: string; coordinate: string; anchor: string; text: string; cell_ref?: string; value: string; unreadable_reason?: string}[]}[];
};
export function getTableReviewItem(runId: string, itemIndex: number | 'current', includeSource = false) {
  return requestJson<Record<string, unknown> & {source_table?: TableSourceDisplay}>(
    `/skill-runs/${encodeURIComponent(runId)}/table-review/items/${itemIndex}${includeSource ? '?include_source=true' : ''}`,
    {cache: 'no-store'},
  );
}
export function reuseTableReviewMapping(runId: string) {
  return requestJson<import('@/components/skill-run/table-review-types').TableMapping>(`/skill-runs/${encodeURIComponent(runId)}/table-review/mapping`);
}
export async function downloadTableReview(runId: string, format: "xlsx" | "docx" = "xlsx"): Promise<Blob & { downloadFilename?: string }> {
  const query = format === "docx" ? "?format=docx" : "";
  const response = await fetch(`${API_BASE}/skill-runs/${encodeURIComponent(runId)}/table-review/export${query}`, { headers: userHeaders(), cache: 'no-store' });
  if (!response.ok) throw new Error('处方导出失败');
  const blob = await response.blob();
  const disposition = response.headers.get('Content-Disposition') || '';
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
  const plain = /filename=(?:"([^"]+)"|([^;]+))/i.exec(disposition);
  let filename = plain?.[1] || plain?.[2]?.trim();
  if (encoded) { try { filename = decodeURIComponent(encoded); } catch { /* Use plain filename if malformed. */ } }
  return Object.assign(blob, { downloadFilename: filename?.split(/[\\/]/).pop() });
}
/** One skill's author-shaped results in a period as .xlsx. */
export async function downloadSkillRunsExport(query: { skill_id: string; date_from?: string; date_to?: string }): Promise<Blob & { downloadFilename?: string }> {
  const response = await fetch(`${API_BASE}${withQuery('/skill-runs/export', query)}`, { headers: userHeaders(), cache: 'no-store' });
  if (!response.ok) {
    const error = getApiErrorInfo(await response.json().catch(() => null));
    throw new ApiRequestError(response.status, error.detail || '导出失败', error.error_code, error.detail, error.raw_detail);
  }
  const blob = await response.blob();
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(response.headers.get('Content-Disposition') || '')?.[1];
  let filename = '运行记录结果.xlsx';
  if (encoded) { try { filename = decodeURIComponent(encoded); } catch { /* Keep the default name if malformed. */ } }
  return Object.assign(blob, { downloadFilename: filename.split(/[\\/]/).pop() || '运行记录结果.xlsx' });
}

// One projection of a run's result for every page and export (backend skill_result_view_service).
export type ResultSource = { source_kind?: string; source_ref?: string; document_name?: string; document_id?: string;
  ordinal?: number; locator_kind?: string;
  source_date?: string | null;
  file_id?: string; page_no?: number | string; row?: number | string; row_no?: number | null; column_name?: string; unit_id?: string;
  chunk_id?: string; quote?: string; excerpt?: string; refs?: string[]; fact_id?: string; locator?: Record<string, unknown>;
  version_id?: string; parse_run_id?: string; start?: number; end?: number; source_role?: string; representation?: string;
  checkpoint_locator_only?: boolean; excerpt_sha256?: string;
  locators?: Record<string, unknown>[]; original_locations?: Record<string, unknown>[]; physical_spans?: Record<string, unknown>[];
  location?: Record<string, unknown>; coordinates?: Record<string, unknown>; cell_ref?: string | {row: number; column: string};
  fields?: Record<string, unknown>; rows?: {row: number; fields: Record<string, unknown>}[];
  table_ref?: Record<string, unknown>; item_index?: number; parent_run_id?: string;
  rule_id?: string; skill_version_id?: string; source_locator?: Record<string, unknown> | string };
export type ResultEditMark = { user_id: string; at: string; reason?: string | null; original: unknown };
export type ResultViewHeader = { run_id: string; skill_id: string; skill_version_id: string | null; user_id: string;
  status: string; created_at: string; ended_at?: string | null };
export type ResultFieldView = { key: string; label: string; type: 'choice' | 'text' | 'cited_text'; options: string[];
  multi: boolean; value: string | string[]; sources: string[]; unverified: boolean; edit?: ResultEditMark | null };
export type ResultSectionView = { key: string; title: string; cited: boolean; text: string; sources: string[];
  unverified: boolean; edit?: ResultEditMark | null; reader_parts?: WritingReaderPart[] };
export type AuthorResultView = {
  table_rows?: {id: string; values: Record<string, string>; sources: string[]; state: "done" | "manual_required"; coverage_note?: string}[];
  evidence_review?: {number: number; text: string; reasons: string[]}[];
  supplementary_notes?: string[];
  item_review_report_hash?: string | null; review_hash?: string; decision?: import('@/components/decision-rules/types').DecisionResult; supplementary_sections?: {key: string; title: string; text: string; sources: string[]}[]; attention?: { text: string; sources: string[]; group?: 'coverage' | 'manual'; originals?: string[]; targets?: string[] }[]; warning_messages?: string[]; attention_technical?: string[]; result_completion?: import('./check-result-completion').CheckCompletionValue; schema: 'result_view/v1'; source: 'author'; kind: 'row' | 'sections'; show: string;
  writing_metrics?: { section_count: number; character_count: number; source_count: number; pending_sentence_count: number };
  state: 'done' | 'manual_required' | 'not_checked'; state_label: string; reasons: string[]; notes: string[];
  conclusion: { label: string; options: string[]; value: string | null; display: string; edit?: ResultEditMark | null } | null;
  fields: ResultFieldView[]; sections: ResultSectionView[]; refs: Record<string, ResultSource>; revision: number;
  stale_edits: string[]; editable: boolean; header?: ResultViewHeader;
  /** False when the run's result could not be arranged into the shape; its original record is then the result. */
  organized?: boolean };
export type LegacyResultView = { review_hash?: string; decision?: import('@/components/decision-rules/types').DecisionResult; schema: 'result_view/v1'; source: 'legacy' | null; header: ResultViewHeader; editable: false };
export type ResultView = AuthorResultView | LegacyResultView;
export type AuthorShapeValue = { kind: 'row' | 'sections'; conclusion: { label: string; options: string[] } | null;
  fields: { key: string; label: string; type: string; options: string[]; multi: boolean }[];
  sections: { key: string; title: string; cited: boolean }[]; show: string };
export type BatchResultBucket = 'problem' | 'manual' | 'running' | 'not_finished' | 'clear';
export type BatchDisplayBucket = BatchResultBucket | 'completed';
type ScopeReviewCounts = {reviewed: number; unreviewed: number};
export type BatchResultRow = { scope_reviews?: ScopeReviewCounts; review_scope?: 'run' | 'table_item'; review_pending_count?: number | null; review_total?: number; bucket: BatchResultBucket; review_hash?: string; decision?: import('@/components/decision-rules/types').DecisionResult; effective_conclusion?: {id: string; label: string; reasons: string[]}; reviewed?: boolean; started_at?: string | null; ended_at?: string | null; duration_ms?: number | null; result_completion?: import('./check-result-completion').CheckCompletionValue; item_index: number; label: string; child_run_id: string | null;
  material_gap_notes?: string[];
  display_bucket?: BatchDisplayBucket | null; representative_issue?: string; result_unverified?: boolean;
  state: 'done' | 'manual_required' | 'not_checked' | 'running' | 'legacy'; display: string; summary?: string;
  reasons?: string[]; view: AuthorResultView | null };
export type BatchResultView = { decision_rules_unavailable?: boolean; decision_projection?: import('@/components/decision-rules/types').DecisionProjection; completion_counts?: import('./check-result-completion').CheckCompletionCounts; schema: 'result_view/v1'; source: 'batch'; run_id: string; total: number;
  scope_reviews?: ScopeReviewCounts;
  display_counts?: Partial<Record<BatchDisplayBucket, number>>; display_total?: number;
  result_kind?: 'writing';
  counts: Record<string, number>; filtered: number; offset: number; rows: BatchResultRow[];
  shape: AuthorShapeValue | null; unfinished: boolean };
export type ResultEditRequest = { path: string; value: string | string[]; reason?: string | null;
  expected_revision: number; request_id: string };
export function getResultView(runId: string) {
  return requestJson<ResultView>(`/skill-runs/${encodeURIComponent(runId)}/result-view`, { cache: 'no-store' });
}
type BatchResultFilter = { display?: string | null; display_bucket?: BatchDisplayBucket | null; problem?: string | null; only_pending?: boolean };
export function getResultViewItems(runId: string, query: BatchResultFilter & { offset?: number; limit?: number } = {}) {
  const params = new URLSearchParams();
  if (query.offset) params.set('offset', String(query.offset));
  if (query.limit) params.set('limit', String(query.limit));
  if (query.display) params.set('display', query.display);
  if (query.display_bucket) params.set('display_bucket', query.display_bucket);
  if (query.problem) params.set('problem', query.problem);
  if (query.only_pending) params.set('only_pending', 'true');
  const suffix = params.toString() ? `?${params}` : '';
  return requestJson<BatchResultView>(`/skill-runs/${encodeURIComponent(runId)}/result-view/items${suffix}`, { cache: 'no-store' });
}
export function editResultView(runId: string, body: ResultEditRequest) {
  return requestJson<AuthorResultView>(`/skill-runs/${encodeURIComponent(runId)}/result-view/edits`,
    { method: 'PATCH', body: JSON.stringify(body) });
}
export async function downloadResultView(runId: string, query: BatchResultFilter = {}): Promise<Blob & { downloadFilename?: string }> {
  const response = await fetch(withQuery(`${API_BASE}/skill-runs/${encodeURIComponent(runId)}/result-view/export`, {...query, only_pending:query.only_pending ? "true" : undefined}), { headers: userHeaders(), cache: 'no-store' });
  if (!response.ok) throw new Error('结果导出失败');
  const blob = await response.blob();
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(response.headers.get('Content-Disposition') || '')?.[1];
  let filename = '结果.xlsx';
  if (encoded) { try { filename = decodeURIComponent(encoded); } catch { /* keep the default name */ } }
  return Object.assign(blob, { downloadFilename: filename });
}

// Hospital terminology review (human decisions only).
export type VocabularyAlias = { text: string; dimension: 'frequency' | 'route'; concept_id: string; reason: string; active?: boolean; override_public?: boolean; status?: string };
export type VocabularyScope = { scope_id: string; kind: 'public' | 'hospital'; hospital_name_raw: string | null; approval_basis: string | null; revision: number; active_release_id: string | null };
export type VocabularyConcept = { concept_id: string; dimension: 'frequency' | 'route'; label: string; broader_only?: boolean };
export type VocabularyDetail = VocabularyScope & { draft_json: { base_public_release_id: string; aliases: VocabularyAlias[] }; concepts: VocabularyConcept[]; diff: { dimension: string; text: string; change: string; before: VocabularyAlias | null; after: VocabularyAlias | null }[]; draft_hash: string; base_outdated: boolean };
export type VocabularyCandidate = { candidate_id: string; scope_id: string; dimension: string; raw_text: string; revision: number; status: string; decision: string | null; reason: string | null; count: number; sources: { href: string; source_ref: { page_no?: number; row_no?: number; coordinate?: string; anchor?: string; sheet?: string } }[] };
export const listVocabularyScopes = () => requestJson<{ items: VocabularyScope[] }>('/vocabulary/scopes', { cache: 'no-store' });
export const getVocabularyScope = (id: string) => requestJson<VocabularyDetail>(`/vocabulary/scopes/${encodeURIComponent(id)}`, { cache: 'no-store' });
export const listVocabularyCandidates = (scope: string, status: string, offset: number) => requestJson<{ items: VocabularyCandidate[]; total: number }>(withQuery('/vocabulary/candidates', { scope_id: scope, status, offset }), { cache: 'no-store' });
export const createVocabularyScope = (hospital_name: string, approval_basis: string) => requestJson<VocabularyScope>('/vocabulary/scopes', { method: 'POST', body: JSON.stringify({ hospital_name, approval_basis }) });
export const renameVocabularyHospital = (id: string, revision: number, hospital_name: string, approval_basis: string) => requestJson<VocabularyScope>(`/vocabulary/scopes/${encodeURIComponent(id)}/hospital`, { method: 'PATCH', body: JSON.stringify({ revision, hospital_name, approval_basis }) });
export const saveVocabularyDraft = (id: string, revision: number, draft: VocabularyDetail['draft_json']) => requestJson<VocabularyScope>(`/vocabulary/scopes/${encodeURIComponent(id)}/draft`, { method: 'PUT', body: JSON.stringify({ revision, draft }) });
export const reviewVocabularyCandidates = (payload: { items: { candidate_id: string; revision: number }[]; action: 'confirm' | 'reject' | 'ambiguous'; reason: string; scope_id?: string; scope_revision?: number; concept_id?: string; override_public?: boolean }) => requestJson<{ reviewed: number; scope_revision: number | null }>('/vocabulary/candidates/batch', { method: 'POST', body: JSON.stringify(payload) });
export const publishVocabularyScope = (id: string, revision: number, draft_hash: string) => requestJson<{ release_id: string }>(`/vocabulary/scopes/${encodeURIComponent(id)}/publish`, { method: 'POST', body: JSON.stringify({ revision, draft_hash }) });

export type VocabularyImportPreview = { revision: number; rows: string[][]; items: { row: number; values: string[]; status: 'new' | 'update' | 'conflict' | 'invalid'; reason: string; existing?: VocabularyAlias }[] };
export type VocabularyImportResult = { success: number; skipped: number; failed: number; revision: number; failures: { row: number; values: string[]; reason: string }[] };
export const previewVocabularyImport = (id: string, file: File) => {
  const body = new FormData(); body.append('file', file);
  return requestFormData<VocabularyImportPreview>(`/vocabulary/scopes/${encodeURIComponent(id)}/import/preview`, body, userHeaders());
};
export const confirmVocabularyImport = (id: string, preview: VocabularyImportPreview, adopt_rows: number[]) => requestJson<VocabularyImportResult>(`/vocabulary/scopes/${encodeURIComponent(id)}/import/confirm`, { method: 'POST', body: JSON.stringify({ revision: preview.revision, rows: preview.rows, adopt_rows }) });
export async function exportVocabulary(id: string, format: 'xlsx' | 'csv', template = false) {
  const response = await fetch(`${API_BASE}/vocabulary/scopes/${encodeURIComponent(id)}/export?format=${format}${template ? "&template=true" : ""}`, { headers: userHeaders(), cache: 'no-store' });
  if (!response.ok) throw new Error(response.status === 403 ? '您没有导出词库的权限。' : '词库导出失败，请刷新后重试。');
  return response.blob();
}

export type DocumentIdentityCard = {
  schema_version: number;
  source_snapshot: Record<string, string | null>;
  proposed_changes: { doc_type: string; version_label: string | null; effective_date: string | null };
  publication_year: number | null;
  publisher: string | null;
  authority_level: string;
  applicable_departments: string[];
  diseases: string[];
  drugs: string[];
  product: Record<string, string | string[] | null>;
  issues: string[];
  provenance?: Record<string, Array<{ page_no: number | null }> | { manual_basis?: string; actor?: string; source?: string; value?: string }>;
  sections: Array<{ section_name: string; state: string; fragments: Array<{ page_no: number | null; chunk_id: string; source_unit_id: string; char_start: number; char_end: number }> }>;
  precheck?: { actor: string; label: string; at: string; uncertainties: string[] };
};
export type DocumentIdentityView = {
  doc_id: string; doc_title?: string; replacement_file_id?: string; revision: number; state: string;
  stale_filename_fields?: string[];
  confirmed_stale_filename_fields?: string[];
  source_snapshot: Record<string, string | null>;
  card: DocumentIdentityCard | null; draft: DocumentIdentityCard | null;
  formal: DocumentIdentityCard['proposed_changes'];
  confirmed_by: string | null; confirmed_at: string | null;
  document_family_key: string; source_version_state: string;
  access_scope?: Record<string, string | null>;
  replaced_by_doc_id: string | null; replacement_target_doc_id: string | null; default_retrieval_excluded: boolean;
  events: Array<{ action: string; actor: string; created_at: string; reason: string; payload_json?: { change?: { file_id: string; doc_id: string; old_doc_type: string; new_doc_type: string }; metadata?: { precheck?: DocumentIdentityCard['precheck'] } } }>;
  preferences: { revision: number; products: Record<string, { doc_id: string; hospital_id: string }> };
};
export type DocumentIdentityMutation = {
  action: 'extract' | 'edit' | 'precheck' | 'confirm' | 'preference';
  operation_id: string; reason?: string; patch?: Record<string, unknown>;
  reviewer_kind?: 'human'; uncertainties?: string[];
  preferences_revision?: number; hospital_id?: string; enabled?: boolean;
};
export function getDocumentIdentity(fileId: string, referenceSource = false): Promise<DocumentIdentityView> {
  return requestJson(referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/identity`, referenceSource), {
    headers: libraryHeaders(), ...referenceSourceCache(referenceSource),
  });
}
export function mutateDocumentIdentity(fileId: string, revision: number, body: DocumentIdentityMutation, referenceSource = false): Promise<DocumentIdentityView> {
  return requestJson(referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/identity`, referenceSource), {
    method: 'POST', headers: { ...libraryHeaders(), 'If-Match': String(revision) }, body: JSON.stringify(body),
    ...referenceSourceCache(referenceSource),
  });
}

export type SourceVersionMutation = {
  action: 'stage' | 'publish' | 'undo' | 'family' | 'exclude';
  operation_id: string; reason: string; target_file_id?: string; target_revision?: number; enabled?: boolean;
};
export function mutateDocumentSourceVersion(fileId: string, revision: number, body: SourceVersionMutation, referenceSource = false): Promise<DocumentIdentityView> {
  return requestJson(referenceSourcePath(`/library/files/${encodeURIComponent(fileId)}/identity-version`, referenceSource), {
    method: 'POST', headers: { ...libraryHeaders(), 'If-Match': String(revision) }, body: JSON.stringify(body),
    ...referenceSourceCache(referenceSource),
  });
}


export type HisSourceRecord = {
  source_record_id: string; mc_code: string | null; visit_type: number; visit_date: string | null;
  department?: string; primary_diagnosis?: string; diagnosis?: string;
  detail_count: number; last_read_at: string | null; read_state?: 'readable' | 'restricted' | 'unread';
  last_version_id: string | null; last_encounter_id: string | null;
};
export function listHisSourceRecords(mcCode = "", visitDate = "", offset = 0) {
  return requestJson<{items:HisSourceRecord[];total:number}>(patientRecordPath("his-records/query"), {
    method:"POST", body:JSON.stringify({mc_code:mcCode || null,visit_date:visitDate || null,limit:50,offset}),
  });
}
export function readHisSourceRecord(sourceId: string, key: string) {
  return requestJson<{operation_id:string;status:string;version:PatientRecordVersion}>(
    patientRecordPath("his-records/read"),
    {method:"POST",headers:{"Idempotency-Key":key},body:JSON.stringify({source_record_id:sourceId})});
}
export function retryPatientRecordSnapshot(operationId: string) {
  return requestJson<{status:string}>(patientRecordPath(`snapshot-imports/${recordId(operationId)}/retry`),{method:"POST"});
}
export function getPatientRecordIdentitySource(versionId: string, candidateId: string) {
  return requestJson<{version_id:string;json_pointer:string;value:unknown;voided:boolean}>(
    patientRecordPath(`versions/${recordId(versionId)}/identity-source/${recordId(candidateId)}`));
}
export async function downloadPatientRecordOriginal(versionId: string) {
  const response=await fetch(`${API_BASE}/patient-records/versions/${recordId(versionId)}/original`,{headers:userHeaders(),cache:"no-store"});
  if (!response.ok) throw new ApiRequestError(response.status,"原件下载失败");
  const url=URL.createObjectURL(await response.blob());
  const link=document.createElement("a"); link.href=url; link.download="hospital-record.json"; link.click();
  URL.revokeObjectURL(url);
}


export type SnapshotUnit = {
  unit_id: string; page_no: null; order_index: number; unit_type: "text"; full_text: string;
  coordinates: null; table_ref: null; source: { method: "snapshot_text"; locator: SnapshotLocator };
};
export type SnapshotReading = {
  source_kind: "mda_medcase"; version_id: string; parse_run_id: string; voided: boolean;
  document: PatientRecordSnapshotDocument; units: SnapshotUnit[];
};
export type PatientRecordSnapshotDetail = SnapshotReading & {
  detail_id: string; data_content: string; data_json: Record<string, unknown> | null;
  raw: Record<string, unknown>; decode_status: string; status: "empty" | "transcribed";
};
export function getPatientRecordDocument(id: string, documentId: string) {
  return requestJson<SnapshotReading>(patientRecordPath(`versions/${recordId(id)}/documents/${recordId(documentId)}`));
}
export function getPatientRecordSnapshotDetail(id: string, detailId: string, parseRunId?: string) {
  return requestJson<PatientRecordSnapshotDetail>(withQuery(patientRecordPath(`versions/${recordId(id)}/snapshot/details/${recordId(detailId)}`), {parse_run_id: parseRunId}));
}
export function getPatientRecordUnitContent(id: string, unitId: string, parseRunId?: string) {
  return requestJson<SnapshotReading>(withQuery(patientRecordPath(`versions/${recordId(id)}/units/${recordId(unitId)}/content`), {parse_run_id: parseRunId}));
}
export function getPatientRecordUnitExcerpt(id: string, unitId: string, parseRunId: string, start: number, end: number, sha256: string) {
  return requestJson<{text: string}>(withQuery(patientRecordPath(`versions/${recordId(id)}/units/${recordId(unitId)}/content`),
    {parse_run_id: parseRunId, excerpt_start: start, excerpt_end: end, excerpt_sha256: sha256}));
}

export type WorkflowCardsSidecar = {
  schema_version: 'workflow_cards/v1';
  cards: import('@/components/skill-studio/authoring/workflow-cards/workflow-card-types').WorkflowCards;
  step_node_map: import('@/components/skill-studio/authoring/workflow-cards/workflow-card-types').WorkflowCardsPreparation['step_node_map'];
  execution_definition_hash: string;
};
export type WorkflowReturnContext = {
  context_id: string; request_id: string; step_id: string; source_revision: number; step_hash: string;
  child_form_draft_id: string; state: 'pending' | 'completed' | 'cancelled'; skill_id?: string; version_id?: string;
};
export function createWorkflowReturnContext(formDraftId: string, payload: { expected_revision: number; request_id: string; step_id: string }): Promise<WorkflowReturnContext> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/workflow-return-context`, { method: 'POST', body: JSON.stringify(payload) });
}
export function completeWorkflowReturnContext(formDraftId: string, contextId: string, payload: { expected_revision: number; action: 'complete' | 'cancel'; version_id?: string }): Promise<{ context: WorkflowReturnContext; form: AuthoringFormDraft; preparation?: import('@/components/skill-studio/authoring/workflow-cards/workflow-card-types').WorkflowCardsPreparation }> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/workflow-return-context/${encodeURIComponent(contextId)}/complete`, { method: 'POST', body: JSON.stringify(payload) });
}
export type WorkflowCardsProjection = {
  draft_etag_hash: string; cards_hash: string;
} & ({ reversible: true; cards: WorkflowCardsSidecar['cards']; step_node_map: WorkflowCardsSidecar['step_node_map']; execution_definition_hash: string }
  | { reversible: false; reason: string; message: string; nodes: Array<{ node_id: string; type: string; label: string; parent_node_id: string | null }> });
export function getWorkflowVersionCards(skillId: string, versionId: string): Promise<WorkflowCardsProjection> {
  return requestJson(`/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/cards`, { cache: 'no-store' });
}
export function saveWorkflowVersionCards(skillId: string, versionId: string, payload: { expected_draft_etag_hash: string; expected_cards_hash: string; cards: WorkflowCardsSidecar['cards'] }): Promise<{ cards_hash: string; draft_etag_hash: string; cards: WorkflowCardsSidecar['cards']; step_node_map: WorkflowCardsSidecar['step_node_map'] }> {
  return requestJson(`/workflow-v2/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/cards`, { method: 'PUT', body: JSON.stringify(payload) });
}
// Saved ability form analysis. Workflow cards are explicitly unavailable here.
export type AuthoringAnalysisSection = "purpose" | "input" | "checks" | "steps" | "output" | "basis" | "notes";
export type AuthoringAnalysisLocation = { section: AuthoringAnalysisSection; step_id: string | null; field_key: string };
export type AuthoringAnalysisRelatedLocation = AuthoringAnalysisLocation & { quote: string };
export type AuthoringAnalysisCategory = "platform_limit" | "contradiction" | "data_dependency" | "fixed_quantity" | "human_followup" | "output_format" | "basis_scope" | "other";
export type AuthoringAnalysisRuleCheck = {
  code: string; owner_ref: string; location: AuthoringAnalysisLocation;
  status: "verified" | "unavailable" | "unverified"; triggered: boolean;
  proof: "validator" | "confirmed_requirement"; requirement_ref: string | null;
  span: { start: number; end: number; quote: string } | null;
  params: Array<{ name: string; value: string }>;
  resource_access: "allowed" | "denied" | "not_applicable";
};
export type AuthoringAnnotation = AuthoringAnalysisLocation & {
  id: string; quote: string; kind: "must_fix" | "suggestion"; category: AuthoringAnalysisCategory;
  problem: string; advice: string; cannot_do_id: string | null;
  source: "platform" | "model" | "dependency_compare";
  anchor: {
    status: "unique" | "ambiguous" | "missing" | "field_only";
    start_utf16: number | null; end_utf16: number | null;
    matches: Array<{ start_utf16: number; end_utf16: number }>;
  };
  related_locations: AuthoringAnalysisRelatedLocation[];
  rule_evidence: { code: string; owner_ref: string; fact_hash: string } | null;
};
export type AuthoringRequiredInformation = AuthoringAnalysisRelatedLocation & { label: string; reason: string | null };
export type AuthoringAnalysisUsage = {
  logical_call_id: string; request_hash: string; finish_reason: string; final_usage_json: string;
  audit_source_id: string; prompt_hash: string; input_hash: string;
};
export type AuthoringSampleSelection = { file_id: string; role: "input_sample" | "reference" | "other"; sheet: string | null; header_rows: number[] };
export type AuthoringSampleStructure = {
  status: "confirmed" | "not_selected" | "not_input_sample" | "unconfirmed" | "unsupported" | "denied" | "read_failed" | "invalid_selection" | "empty";
  selection: AuthoringSampleSelection | null; file_hash: string | null; sheet: string | null; header_rows: number[];
  columns: Array<{ column: string; levels: Array<{ coordinate: string; anchor: string; text: string; formula: boolean }> }>;
  owner_ref: string;
};
export type AuthoringAnalysisInputContract = {
  processing_kind: "material" | "table" | "encounter" | "document" | "workflow"; status: "verified" | "unknown"; owner_ref: string;
  fields: Array<{ key: string; label: string; type: string; required: boolean }>;
  required_columns: Array<{ key: string; label: string }>; validator_checks: AuthoringAnalysisRuleCheck[];
};
export type AuthoringAnalysisDependencyProjection = {
  sample: AuthoringSampleStructure; contract: AuthoringAnalysisInputContract;
  mapping: { file_id: string; file_hash: string; sheet: string; header_rows: number[]; owner_ref: string;
    bindings: Array<{ key: string; label: string | null; column: string }> } | null;
  comparisons: Array<{
    label: string; layer: "contract_required" | "model_information";
    status: "present" | "missing" | "ambiguous" | "unknown" | "not_applicable";
    required: { key: string; label: string } | null; model_information: AuthoringRequiredInformation | null;
    columns: string[]; source: "confirmed_mapping" | "exact_name" | "none";
    alias_candidates: string[]; message: string; kind: "suggestion";
  }>;
  dependency_hash: string; values_status: "not_checked"; validator_checks: AuthoringAnalysisRuleCheck[];
};
export type AuthoringAnalysisProjection = {
  form_draft_id: string; revision: number; form_hash: string; snapshot_hash: string; dependency_hash: string;
  target_id: string;
  platform_snapshot: { status: "verified" | "unavailable" | "unverified"; catalog_revision: string | null; checks: AuthoringAnalysisRuleCheck[] };
  route_provenance: { provider_id: string; model_id: string; config_version: number; api_base_fingerprint: string;
    model_name: string | null; technical_config_fingerprint: string | null; route_fingerprint: string | null } | null;
  annotations: AuthoringAnnotation[]; required_information: AuthoringRequiredInformation[];
  unprojected_checks: AuthoringAnalysisRuleCheck[]; unavailable_checks: AuthoringAnalysisRuleCheck[];
};
export type AuthoringFormAnalysis = {
  analysis_id: string; form_draft_id: string; revision: number; form_hash: string; snapshot_hash: string; dependency_hash: string;
  mode: "ability" | "workflow"; available_modes: Array<"ability" | "workflow">; workflow_analysis_available: boolean;
  status: "ready" | "running" | "completed" | "partial" | "cancelled" | "stale" | "failed";
  scope: string[]; full_scope: boolean; started_at: number; deadline: number; message: string | null;
  platform_issues: AuthoringFormPrepared["issues"];
  targets: Array<{
    target_id: string; status: "pending" | "running" | "completed" | "failed" | "cancelled" | "stale";
    reason_code: string | null; attempt_id: string | null; attempt_count: number; attempts_json: string; model_analyzed: boolean;
    envelope: { projection: AuthoringAnalysisProjection; dependencies: AuthoringAnalysisDependencyProjection; usage: AuthoringAnalysisUsage | null };
  }>;
};
export type BeginAuthoringFormAnalysisRequest = {
  expected_revision: number; request_id: string; targets?: string[]; mode?: "ability" | "workflow";
};
export type AnalyzeAuthoringFormTargetRequest = { target_id: string; attempt_id: string };
export function beginAuthoringFormAnalysis(formDraftId: string, payload: BeginAuthoringFormAnalysisRequest): Promise<AuthoringFormAnalysis> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/analyses`, { method: "POST", body: JSON.stringify(payload) });
}
export function analyzeAuthoringFormTarget(formDraftId: string, analysisId: string, payload: AnalyzeAuthoringFormTargetRequest): Promise<AuthoringFormAnalysis> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/analyses/${encodeURIComponent(analysisId)}/targets`, { method: "POST", body: JSON.stringify(payload) });
}
export function getAuthoringFormAnalysis(formDraftId: string, analysisId: string): Promise<AuthoringFormAnalysis> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/analyses/${encodeURIComponent(analysisId)}`, { cache: "no-store" });
}
export function cancelAuthoringFormAnalysis(formDraftId: string, analysisId: string): Promise<AuthoringFormAnalysis> {
  return requestJson(`/general-authoring/forms/${encodeURIComponent(formDraftId)}/analyses/${encodeURIComponent(analysisId)}/cancel`, { method: "POST" });
}


export type BatchDocumentTypeResult = {
  batch_id: string;
  success_count: number;
  failed_count: number;
  results: { file_id: string; status: "success" | "failed"; reason?: string;
    old_doc_type?: string; new_doc_type?: string }[];
};
export async function batchUpdateLibraryDocType(body: {
  file_ids: string[]; doc_type: import("./document-types").DocumentType;
  batch_id: string; reason: string;
}): Promise<BatchDocumentTypeResult> {
  return requestJson<BatchDocumentTypeResult>("/library/files/batch-doc-type", {
    method: "POST", headers: libraryHeaders(), body: JSON.stringify(body),
  });
}

export type SkillRunControls = {
  process_cleared?: boolean; process_notice?: string | null; replay_reason?: string | null;
  status: string; can_stop: boolean; stop_requested: boolean; can_rerun: boolean;
  can_retry_preparation?: boolean;
  stop_reason?: string | null; rerun_reason?: string | null; chat_session_id?: string | null;
};
export function getSkillRunControls(runId: string): Promise<SkillRunControls> {
  return requestJson(`/skill-runs/${encodeURIComponent(runId)}/controls`, { cache: 'no-store' });
}
export function rerunSkillRun(runId: string): Promise<SkillRunCreateResult> {
  return requestJson(`/skill-runs/${encodeURIComponent(runId)}/rerun`, { method: 'POST' });
}

export function retrySkillRunPreparation(runId: string): Promise<SkillRunCreateResult> {
  return requestJson(`/skill-runs/${encodeURIComponent(runId)}/retry-preparation`, {
    method: 'POST', body: JSON.stringify({duplicate_cost_confirmed: true}),
  });
}

export type RecordBatchEntry = { skill_id: string; version_id: string; editor_url: string };
export type RecordBatchDraftResult = { record_batch_entry?: RecordBatchEntry | null; record_batch_message?: string | null };
export function createRecordBatchDraft(skillId: string, versionId: string): Promise<RecordBatchDraftResult> {
  return requestJson(`/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/record-batch-draft`, { method: 'POST' });
}
export type EncounterTrialReadiness = {
  run_id: string | null; trial_valid: boolean; reason: string | null; message_zh: string | null;
  publish_reason: string | null; publish_message_zh: string | null;
  can_approve: boolean; approved: boolean; workspace_review_current?: boolean;
  approval?: { run_id?: string; note?: string | null } | null;
};
export function getEncounterTrialReadiness(skillId: string, versionId: string, runId?: string | null): Promise<EncounterTrialReadiness> {
  return requestJson(`/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/encounter-trial-readiness${runId ? `?run_id=${encodeURIComponent(runId)}` : ''}`);
}
export function approveEncounterTrial(skillId: string, versionId: string, runId: string, note?: string): Promise<unknown> {
  return requestJson(`/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/encounter-trial-approval`, {
    method: 'POST', body: JSON.stringify({ run_id: runId, note: note || null }),
  });
}
export type PendingEncounterTrial = {
  skill_id: string; version_id: string; run_id: string; skill_name: string;
  version_label: string | null; readiness_state: 'needs_check';
  trial_created_at?: string | null; object_display_name?: string | null;
};
export function listPendingEncounterTrials(): Promise<{ items: PendingEncounterTrial[] }> {
  return requestJson('/skills/encounter-trials/pending');
}

export type BatchReport = {
  report_kind?: 'check_items' | 'author' | 'decision';
  word_truncated?: boolean;
  confirmed?: boolean;
  can_confirm?: boolean;
  delivery_scope?: {check: string; summary: string; verification: string} | null;
  delivery_facts?: {check: 'complete' | 'incomplete' | 'unknown'; summary: 'complete' | 'incomplete' | 'unknown'; verification: 'needs_review' | 'unknown' | 'verified'};
  delivery_details?: {label: string; item_index: number; child_run_id?: string | null; check?: string; verification?: string}[];
  runtime_limits?: import('./runtime-limit-visibility').RuntimeLimitVisibility;
  parent_run_id: string;
  status: 'waiting' | 'pending' | 'running' | 'done' | 'failed' | 'not_supported';
  reason?: string | null; failure_code?: string | null;
  row_count?: number | null; snapshot_hash?: string | null;
  docx_path?: string | null; xlsx_path?: string | null;
  model_name?: string | null; duration_ms?: number | null;
  can_generate: boolean;
};
export function getBatchReport(runId: string, includeDetails = false): Promise<BatchReport> {
  return requestJson(`/skill-runs/${encodeURIComponent(runId)}/batch-report${includeDetails ? '?include_details=true' : ''}`, { cache: 'no-store' });
}
export function regenerateBatchReport(runId: string): Promise<BatchReport> {
  return requestJson(`/skill-runs/${encodeURIComponent(runId)}/batch-report`, { method: 'POST' });
}
export function confirmBatchReport(runId: string): Promise<BatchReport> {
  return requestJson(`/skill-runs/${encodeURIComponent(runId)}/batch-report/confirm`, { method: 'POST' });
}

export const getDecisionRules = (skillId: string, versionId: string) => requestJson<{decision: import('@/components/decision-rules/types').DecisionRules | null}>(`/skills/${encodeURIComponent(skillId)}/versions/${encodeURIComponent(versionId)}/decision`, {cache:'no-store'});
export const markDecisionReview = (runId: string, itemIndex: number, stage: 'opened' | 'complete', resultHash: string) => requestJson<{reviewed: boolean}>(`/skill-runs/${encodeURIComponent(runId)}/batch-check/items/${itemIndex}/review?stage=${stage}&result_hash=${encodeURIComponent(resultHash)}`, {method:'POST'});

// Rule trials: host facts and deterministic comparisons, bound to the form revision and trial version.
export type DecisionTrialContext = { expected_revision: number; version_id: string };
export type TrialConditions = {identity: string; matches: {run_id: string; status: string; label: string}[]; unknown: string[]};
export function getTrialConditions(id: string, payload: DecisionTrialContext & {inputs: Record<string, unknown>; input_files: string[]}): Promise<TrialConditions> {
  return requestJson(formPath(id, 'decision/trial-conditions'), {method:'POST', body:JSON.stringify(payload)});
}
export type TrialComparison = {status: string; message?: string; before_run_id?: string;
  facts?: {id:string;label:string;before:unknown;after:unknown}[]; scores?: {id:string;label:string;before:unknown;after:unknown}[];
  conclusion_changed?:boolean; before_conclusion?:string; after_conclusion?:string};
export function compareDecisionTrial(id: string, runId: string, context: DecisionTrialContext): Promise<TrialComparison> {
  return requestJson(formPath(id, `decision/trials/${encodeURIComponent(runId)}/comparison`), {method:'POST', body:JSON.stringify(context)});
}
export type RequestPackageFile = {name:'requirements.txt'|'author-notes.txt'|'standard-items.txt';content:string};
export type RequestPackagePreview = {revision:number;files:RequestPackageFile[];standards:{file_id:string;title:string;sha256:string}[]};
export function previewRuleRequest(id:string, expected_revision:number):Promise<RequestPackagePreview> {
  return requestJson(formPath(id, 'decision/request-package/preview'), {method:'POST',body:JSON.stringify({expected_revision})});
}
export async function downloadRuleRequest(id:string, payload:{expected_revision:number;files:RequestPackageFile[];
  standards:{file_id:string;sha256:string;public_source:string}[];privacy_confirmed:true}):Promise<void> {
  const response=await fetch(`${API_BASE}${formPath(id, 'decision/request-package/download')}`, {
    method:'POST',headers:{...userHeaders(),'Content-Type':'application/json'},body:JSON.stringify(payload)});
  if(!response.ok){const error=await response.json().catch(()=>({}));throw new ApiRequestError(response.status,'下载未完成',undefined,typeof error.detail==='string'?error.detail:undefined);}
  const url=URL.createObjectURL(await response.blob());const a=document.createElement('a');a.href=url;a.download='rule-request.zip';a.click();URL.revokeObjectURL(url);
}
export type DecisionItemFeedback = { rule_id: string; kind: 'source' | 'standard' | 'missed' | 'other'; text: string; at?: string };
export type DecisionExampleComparison = { status: 'needs_trial' | 'recomputed'; message?: string; changed?: boolean;
  conclusion_changed?: boolean; calculations_changed?: boolean; previous_conclusion?: string;
  previous_calculations?: Record<string, unknown>; rule_id?: string; reason?: string;
  result?: {conclusion: {id: string; label: string}; calculations: Record<string, unknown>} };
export type DecisionExamples = {revision: number; version_id: string; rules_hash: string;
  examples: (AuthoringExample & {trial_input?: Record<string,unknown> | null; comparison: DecisionExampleComparison})[]};
export function getDecisionTrialData(id: string, context: DecisionTrialContext): Promise<{revision: number; version_id: string; rules_hash: string;
  trial: {run_id: string; label: string; facts: Record<string, DecisionFact>} | null}> {
  return requestJson(formPath(id, 'decision/trial-data'), {method:'POST', body:JSON.stringify(context)});
}
export function reviewDecisionTrial(id: string, runId: string, payload: DecisionTrialContext & ({action:'complete'} | ({action:'feedback'} & DecisionItemFeedback))): Promise<{assist: AuthoringAssist}> {
  return requestJson(formPath(id, `decision/trials/${encodeURIComponent(runId)}/review`), {method:'POST', body:JSON.stringify(payload)});
}
export function saveDecisionExample(id: string, runId: string, payload: DecisionTrialContext & {label: string; conclusion: string; calculations?: Record<string, number | null>; note?: string}): Promise<AuthoringExample> {
  return requestJson(formPath(id, `decision/trials/${encodeURIComponent(runId)}/example`), {method:'POST', body:JSON.stringify(payload)});
}
export function recomputeDecisionExamples(id: string, context: DecisionTrialContext): Promise<DecisionExamples> {
  return requestJson(formPath(id, 'decision/examples/recompute'), {method:'POST', body:JSON.stringify(context)});
}
export function acceptDecisionExample(id: string, exampleId: string, payload: DecisionTrialContext & {expected_rules_hash: string}): Promise<AuthoringExample> {
  return requestJson(formPath(id, `decision/examples/${encodeURIComponent(exampleId)}/accept`), {method:'POST', body:JSON.stringify(payload)});
}

export type TextSupplementState =
  | "pending"
  | "confirmed"
  | "applying"
  | "active"
  | "failed"
  | "needs_reanchor"
  | "superseded"
  | "rejected";
export type BodyPair = { parse_run_id: string; projection_id: string };
export type SupplementBase = {
  file_id: string;
  source_file_sha256: string;
  base_parse_run_id: string;
  base_projection_id: string;
  base_document_ir_hash: string;
  raw_artifact_hash: string;
};
export type SupplementRange = {
  unit_id: string;
  start: number;
  end: number;
  expected_text: string;
  text_hash: string;
  block_hash: string;
};
export type SupplementRegion = { bbox: number[]; range_index?: number | null };
export type SupplementAnchor = {
  prev_unit_id?: string | null;
  prev_unit_hash?: string | null;
  context_hash?: string | null;
  relation: string;
  anchor_unit_id: string;
  anchor_hash: string;
  next_unit_id?: string | null;
  next_unit_hash?: string | null;
  offset?: number | null;
  sequence: number;
};
export type SupplementPayload = {
  inverse_preview?: { before_text: string; after_text: string }[];
  base: SupplementBase;
  page_no: number;
  operation_kind: string;
  text: string;
  anchor: SupplementAnchor | null;
  ranges: SupplementRange[];
  comparison_regions: SupplementRegion[];
  bbox_space: string;
  small_scope_ack: boolean;
  draft_source_note: string;
  supersedes_draft_id?: string | null;
  import_key?: string | null;
};
export type SupplementConfirmation = {
  authorized_at?: string;
  confirmer_type: "human" | "claude_proxy";
  confirmed_at: string;
  confirmed_by?: { display_name?: string; username?: string };
  account_snapshot?: { display_name?: string; username?: string };
  proxy_name?: string;
  page_no: number;
  render_id: string;
  decision: string;
};
export type SupplementDisplayChange = { before_text: string; after_text: string };
export type SupplementDraft = {
  display_change?: SupplementDisplayChange;
  location_unit_ids?: string[];
  effective_ranges?: { block_id: string; start: number; end: number }[];
  created_by_name?: string;
  draft_id: string;
  revision: number;
  payload_hash: string;
  payload: SupplementPayload;
  ui_state: TextSupplementState;
  ui_state_label: string;
  message: string;
  reason_code?: string;
  can_edit: boolean;
  can_confirm: boolean;
  can_apply: boolean;
  can_retry: boolean;
  can_revert: boolean;
  read_only: boolean;
  confirmation?: SupplementConfirmation | null;
  created_by: string;
  created_at: string;
  failure_stage?: string;
  request_id?: string;
  repair_id?: string;
};
export type SupplementSummary = {
  unavailable?: boolean;
  message?: string;
  counts: Record<TextSupplementState, number>;
  effective_count: number;
  can_write: boolean;
  actionable_pending_count: number;
};
export type SupplementLimits = {
  schema_version: string;
  max_operation_codepoints: { soft: number; hard: number };
  max_effective_operations_per_document: { soft: number; hard: number };
  max_operation_bbox_ratio: { soft: number; hard: number };
  max_page_bbox_union_ratio: { hard: number };
};
export type SupplementUnit = {
  edit_rejection_reason?: string | null;
  unit_id: string;
  block_id: string | null;
  kind: string;
  origin: string;
  text: string;
  text_hash: string;
  block_hash: string;
  bbox: number[] | null;
  coordinate_status: string;
  page_order_index: number;
  body_order_index: number | null;
  editable: boolean;
  anchor_allowed: boolean;
};
export type SupplementEditorData = SupplementBase & {
  page_no: number;
  page_count: number;
  units: SupplementUnit[];
  page_image: {
    render_id: string;
    url: string;
    sha256: string;
    width_px: number;
    height_px: number;
    pdf_rotation: number;
  } | null;
  page_image_error?: string;
  drafts: SupplementDraft[];
  summary: SupplementSummary;
  limits: SupplementLimits;
  expected_active_pair: BodyPair;
};
export type SupplementListing = {
  items: SupplementDraft[];
  next_cursor: string | null;
  summary: SupplementSummary;
  expected_active_pair: BodyPair;
  limits: SupplementLimits;
};
export type SupplementOperation = SupplementPayload & {
  display_change?: SupplementDisplayChange;
  drafted_by?: string;
  drafted_at?: string;
  activated_at?: string;
  operation_id: string;
  draft_id: string;
  revision: number;
  confirmation_receipt: SupplementConfirmation;
  effective_ranges?: { block_id: string; start: number; end: number }[];
  snapshot_url?: string;
  effective_text?: string;
};
export type SupplementTrace = {
  parse_run_id: string;
  projection_id: string;
  page_no: number;
  items: SupplementOperation[];
};
export type BodyVersion = BodyPair & {
  body_version_id: string;
  ir_hash: string;
  current: boolean;
  created_at: string;
  activated_at: string;
  change_kind: string;
  actor: string;
  confirmation_summary: SupplementConfirmation[];
  delta_operations: SupplementOperation[];
  effective_supplements: SupplementOperation[];
  repair_manifest: BodyChange[];
  delta_repairs: BodyChange[];
  can_rollback: boolean;
  blocked_reason: string | null;
};
export type BodyChange = {
  change_id: string;
  change_kind: string;
  page_no: number;
  text?: string;
  operation_kind?: string;
  confirmation_type?: string;
  confirmed_by?: string;
  confirmed_at?: string;
};
export type BodyRollbackPreview = {
  target_pair: BodyPair;
  expected_active_pair: BodyPair;
  removed_changes: BodyChange[];
  restored_changes: BodyChange[];
  retained_count: number;
  preview_hash: string;
  can_rollback: boolean;
  blocked_reason: string | null;
  body_unchanged: boolean;
};
export type SupplementQueue = {
  groups: {
    unavailable?: boolean;
    message?: string;
    doc_id: string;
    file_id: string;
    title: string;
    counts: Record<TextSupplementState, number>;
    items: SupplementDraft[];
    can_write: boolean;
    read_only: boolean;
    next_item_cursor: string | null;
  }[];
  counts_by_state: Record<TextSupplementState, number>;
  matching_count: number;
  actionable_pending_count: number;
  next_cursor: string | null;
};
export type ReparsePreflight = {
  requires_confirmation: boolean;
  effective_count: number;
  ack_hash: string;
  expected_active_pair: BodyPair;
  message: string;
};
const supplementPath = (doc: string) =>
  `/library/documents/${encodeURIComponent(doc)}/text-supplements`;
export const getSupplementEditor = (doc: string, page: number, referenceSource = false) =>
  requestJson<SupplementEditorData>(referenceSourcePath(`${supplementPath(doc)}/editor?page_no=${page}`, referenceSource), referenceSourceCache(referenceSource));
export const listTextSupplements = (doc: string, cursor?: string, referenceSource = false) =>
  requestJson<SupplementListing>(
    referenceSourcePath(`${supplementPath(doc)}?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`, referenceSource), referenceSourceCache(referenceSource),
  );
export const saveTextSupplement = (
  doc: string,
  draft: SupplementPayload,
  existing?: SupplementDraft,
  referenceSource = false,
) =>
  requestJson<SupplementDraft>(referenceSourcePath(`${supplementPath(doc)}${existing ? `/${existing.draft_id}` : ""}`, referenceSource), {
    method: existing ? "PATCH" : "POST",
    body: JSON.stringify(existing ? { draft, expected_revision: existing.revision } : draft),
    ...referenceSourceCache(referenceSource),
  });
export const confirmTextSupplement = (
  doc: string,
  draft: SupplementDraft,
  image: { render_id: string; sha256: string },
) =>
  requestJson<SupplementConfirmation>(`${supplementPath(doc)}/${draft.draft_id}/confirm`, {
    method: "POST",
    body: JSON.stringify({
      expected_revision: draft.revision,
      payload_hash: draft.payload_hash,
      render_id: image.render_id,
      image_sha256: image.sha256,
    }),
  });
export const rejectTextSupplement = (doc: string, draft: SupplementDraft, reason: string) =>
  requestJson(`${supplementPath(doc)}/${draft.draft_id}/reject`, {
    method: "POST",
    body: JSON.stringify({
      expected_revision: draft.revision,
      payload_hash: draft.payload_hash,
      reason,
    }),
  });
export const applyTextSupplements = (
  doc: string,
  items: SupplementDraft[],
  expected_active_pair: BodyPair,
  idempotency_key: string,
) =>
  requestJson(`${supplementPath(doc)}/apply`, {
    method: "POST",
    body: JSON.stringify({
      items: items.map((d) => ({ draft_id: d.draft_id, revision: d.revision })),
      expected_active_pair,
      idempotency_key,
    }),
  });
export const retryTextSupplement = (doc: string, draft: string) =>
  requestJson(`${supplementPath(doc)}/${draft}/retry`, { method: "POST" });
export const revertTextSupplement = (
  doc: string,
  draft: string,
  operation_id: string,
  expected_active_pair: BodyPair,
  referenceSource = false,
) =>
  requestJson<SupplementDraft>(referenceSourcePath(`${supplementPath(doc)}/${draft}/revert-draft`, referenceSource), {
    method: "POST",
    ...referenceSourceCache(referenceSource),
    body: JSON.stringify({ operation_id, expected_active_pair }),
  });
export const getSupplementQueue = (query: URLSearchParams) =>
  requestJson<SupplementQueue>(`/library/text-supplements?${query}`);
export const getSupplementTrace = (doc: string, page: number, pair: BodyPair, referenceSource = false) =>
  requestJson<SupplementTrace>(
    referenceSourcePath(`${supplementPath(doc)}/trace?page_no=${page}&parse_run_id=${encodeURIComponent(pair.parse_run_id)}&projection_id=${encodeURIComponent(pair.projection_id)}`, referenceSource), referenceSourceCache(referenceSource),
  );
export const getBodyVersions = (doc: string, referenceSource = false) =>
  requestJson<{
    versions: BodyVersion[];
    activation_events: { reason: string; actor: string; time: string }[];
  }>(referenceSourcePath(`/library/documents/${doc}/body-versions`, referenceSource), referenceSourceCache(referenceSource));
export const previewBodyRollback = (
  doc: string,
  target_pair: BodyPair,
  expected_active_pair: BodyPair,
  referenceSource = false,
) =>
  requestJson<BodyRollbackPreview>(referenceSourcePath(`/library/documents/${doc}/body-versions/rollback-preview`, referenceSource), {
    method: "POST",
    ...referenceSourceCache(referenceSource),
    body: JSON.stringify({ target_pair, expected_active_pair }),
  });
export const rollbackBodyVersion = (doc: string, preview: BodyRollbackPreview, reason: string) =>
  requestJson(`/library/documents/${doc}/body-versions/rollback`, {
    method: "POST",
    body: JSON.stringify({
      target_pair: preview.target_pair,
      expected_active_pair: preview.expected_active_pair,
      preview_hash: preview.preview_hash,
      reason,
    }),
  });
export const reparseSupplementPreflight = (doc: string, intent: string) =>
  requestJson<ReparsePreflight>(`/library/documents/${doc}/reparse-preflight`, {
    method: "POST",
    body: JSON.stringify({ intent }),
  });
export async function fetchSupplementPageImage(doc: string, render: string, referenceSource = false): Promise<Blob> {
  const response = await fetch(
    referenceSourcePath(`${API_BASE}${supplementPath(doc)}/page-image?render_id=${encodeURIComponent(render)}`, referenceSource),
    { headers: userHeaders(), ...referenceSourceCache(referenceSource) },
  );
  if (!response.ok)
    throw new ApiRequestError(response.status, "原图暂时打不开，不能确认补录（需要对照原图）。");
  return response.blob();
}

export const reorderTextSupplements = (doc: string, items: SupplementDraft[]) =>
  requestJson(`${supplementPath(doc)}/reorder`, {
    method: "POST",
    body: JSON.stringify({
      items: items.map((d) => ({ draft_id: d.draft_id, revision: d.revision })),
    }),
  });

export const getTextSupplementDetail = (doc: string, draft: string, referenceSource = false) =>
  requestJson<
    SupplementDraft & {
      history: { event_kind: string; created_at: string; payload: Record<string, unknown> }[];
      revision_history: SupplementDraft[];
    }
  >(referenceSourcePath(`${supplementPath(doc)}/${draft}`, referenceSource), referenceSourceCache(referenceSource));


export type RunProcessRetentionSettings = { enabled: boolean; days: number; exclude_run_ids: string[] };
export function getRunProcessRetentionSettings(): Promise<RunProcessRetentionSettings> {
  return requestJson('/settings/run-process-retention', {cache: 'no-store'});
}
export function updateRunProcessRetentionSettings(value: RunProcessRetentionSettings): Promise<RunProcessRetentionSettings> {
  return requestJson('/settings/run-process-retention', {method: 'PUT', body: JSON.stringify(value)});
}

export type ItemReviewStatus = 'pending' | 'confirmed' | 'dismissed' | 'resolved';
export type ItemReviewHistory = {status: ItemReviewStatus; note: string; user_label: string; updated_at: string; current_result: boolean};
export type ItemReview = {item_key: string; item_hash: string; title: string; conclusion: string; reason: string;
  scope?: {rows: string[]; action: 'upload' | 'confirm' | 'search' | null; search: string | null}; review_notice?: string;
  status: ItemReviewStatus; note: string; revision: number; user_label: string | null; updated_at: string | null; history: ItemReviewHistory[]};
export type ItemReviewsValue = {report_hash: string | null; editable: boolean; total: number; pending_count: number; items: ItemReview[]};
export function getItemReviews(runId: string, itemIndex?: number) {
  return requestJson<ItemReviewsValue>(withQuery(`/skill-runs/${encodeURIComponent(runId)}/item-reviews`, {item_index:itemIndex}), {cache:'no-store'});
}
export function saveItemReview(runId: string, body: {item_key:string; item_hash:string; status:ItemReviewStatus; note:string; expected_revision:number; item_index?:number}) {
  return requestJson<ItemReviewsValue>(`/skill-runs/${encodeURIComponent(runId)}/item-reviews`, {method:'PATCH',body:JSON.stringify(body)});
}
