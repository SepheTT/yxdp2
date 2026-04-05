export type FieldSchema = {
  key: string;
  label: string;
  type: "text" | "number" | "textarea" | "select" | "date" | "switch";
  required?: boolean;
  placeholder?: string;
  description?: string;
  defaultValue?: unknown;
  options?: { label: string; value: string }[];
  span?: 1 | 2;
  group?: string;
};

export type ModelConfig = {
  model: string;
  temperature: number;
  max_tokens: number;
};

export type RuleTemplate = {
  id: string;
  check: string;
  condition: string;
  action: string;
  rule_type: "decision" | "info_check";
  section_title: string;
  emits_finding: boolean;
  source_anchor?: Record<string, unknown>;
};

export type AgentPolicy = {
  allowed_paths?: string[];
  max_steps?: number;
  timeout_seconds?: number;
  [key: string]: unknown;
};

export type StructuredDraftObject = Record<string, unknown> | null | undefined;

export type RunContract = {
  needs_case: boolean;
  supports_case_upload: boolean;
  needs_data_source: boolean;
  needs_kb_selector: boolean;
  needs_rule_selector: boolean;
};

export type DerivedViewName =
  | "medication_timeline_draft"
  | "risk_event_draft"
  | "clinical_phase_draft";

export type RequiredCaseViewName =
  | "patient_facts"
  | "clinical_typing"
  | "missing_critical_info";

export type RequiredAssetName =
  | "reference_kb"
  | "rule_assets"
  | "data_source";

export type DerivedViewsConfig = {
  enabled: boolean;
  optional_views: DerivedViewName[];
  required_local_views: DerivedViewName[];
  persistence: "run_local";
};

export const REQUIRED_CASE_VIEW_OPTIONS: RequiredCaseViewName[] = [
  "patient_facts",
  "clinical_typing",
  "missing_critical_info",
];

export const REQUIRED_ASSET_OPTIONS: RequiredAssetName[] = [
  "reference_kb",
  "rule_assets",
  "data_source",
];

export const DERIVED_VIEW_OPTIONS: DerivedViewName[] = [
  "medication_timeline_draft",
  "risk_event_draft",
  "clinical_phase_draft",
];

export const CAPABILITY_TYPE_SUGGESTIONS = [
  "chart_qc",
  "medication_analysis",
  "directory_query",
] as const;

/**
 * 按 skill_scope 生成初始 run_contract，与后端 normalize_skill_config() 逻辑对齐：
 * - case scope: needs_case=true, supports_case_upload=true
 * - general scope: needs_case=false, supports_case_upload=false
 * - 未知 scope 兜底为 case（与后端 infer_skill_scope() 行为一致）
 */
export function createDefaultRunContract(skillScope: string): RunContract {
  const isCaseScope = skillScope !== "general";
  return {
    needs_case: isCaseScope,
    supports_case_upload: isCaseScope,
    needs_data_source: false,
    needs_kb_selector: false,
    needs_rule_selector: false,
  };
}

export function createDefaultDerivedViewsConfig(): DerivedViewsConfig {
  return {
    enabled: false,
    optional_views: [],
    required_local_views: [],
    persistence: "run_local",
  };
}

export type EditorDraft = {
  prompt_template: string;
  input_schema: FieldSchema[];
  model_config: ModelConfig;
  clinical_intent?: string;
  contraindication_notes?: string;
  section_schema: StructuredDraftObject;
  facts_contract: StructuredDraftObject;
  report_template: StructuredDraftObject;
  authoring_meta: StructuredDraftObject;
  rule_templates?: RuleTemplate[];
  risk_mapping_rules?: Record<string, unknown>[];
  runtime_mode?: "default" | "deep_agent" | "workflow";
  execution_protocol?: string;
  agent_policy?: AgentPolicy | null;
  agent_policy_text?: string;
  required_case_views: RequiredCaseViewName[];
  required_assets: RequiredAssetName[];
  derived_views: DerivedViewsConfig;
  run_contract: RunContract;
  _rawSkillConfig: Record<string, unknown>;
};
