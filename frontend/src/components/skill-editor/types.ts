import type { EntryShellPolicy, LaunchContract } from "@/lib/api";

export type FieldSchema = {
  key: string;
  label: string;
  type: "text" | "number" | "textarea" | "select" | "date" | "switch" | "encounter";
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

export type LaunchMode = LaunchContract["mode"];
export type LaunchSurface = LaunchContract["result_surface"];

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

function defaultEntryLabel(mode: LaunchMode): string {
  if (mode === "workspace") return "打开工作台";
  if (mode === "chat") return "开始对话";
  return "开始分析";
}

export function getAllowedLaunchModes(
  runtimeMode?: string | null,
  skillScope?: string | null,
): LaunchMode[] {
  if (runtimeMode === "workflow") {
    return ["job"];
  }
  if (runtimeMode === "deep_agent") {
    return ["job", "workspace"];
  }
  if (skillScope !== "general") {
    return ["job"];
  }
  return ["job", "chat"];
}

export function getAllowedLaunchSurfaces(
  mode: LaunchMode,
  options?: { runtimeMode?: string | null; skillScope?: string | null; runtimeAdapter?: string | null },
): LaunchSurface[] {
  if (mode === "chat") {
    return ["chat_session"];
  }
  if (mode === "workspace") {
    return ["workspace_editor"];
  }
  if (options?.runtimeAdapter === "clinical_table_batch") {
    return ["table_batch_report"];
  }
  if (options?.runtimeMode === "workflow") {
    return ["artifact_preview"];
  }
  if (options?.runtimeMode === "deep_agent") {
    return ["artifact_preview", "review_detail"];
  }
  return ["review_detail"];
}

export function createDefaultLaunchContract(
  skillScope: string,
  runtimeMode?: string | null,
): LaunchContract {
  if (runtimeMode === "workflow") {
    return {
      mode: "job",
      entry_label: defaultEntryLabel("job"),
      result_surface: "artifact_preview",
      supports_inline_edit: false,
      export_formats: [],
      history_mode: "runs",
    };
  }
  if (runtimeMode === "deep_agent") {
    return {
      mode: "workspace",
      entry_label: defaultEntryLabel("workspace"),
      result_surface: "workspace_editor",
      supports_inline_edit: true,
      export_formats: [],
      history_mode: "session",
    };
  }
  if (skillScope === "general") {
    return {
      mode: "chat",
      entry_label: defaultEntryLabel("chat"),
      result_surface: "chat_session",
      supports_inline_edit: false,
      export_formats: [],
      history_mode: "session",
    };
  }
  return {
    mode: "job",
    entry_label: defaultEntryLabel("job"),
    result_surface: "review_detail",
    supports_inline_edit: false,
    export_formats: [],
    history_mode: "runs",
  };
}

export function normalizeLaunchContractForDraft(
  raw: unknown,
  options: { skillScope: string; runtimeMode?: string | null; runtimeAdapter?: string | null },
): LaunchContract {
  const fallback = createDefaultLaunchContract(options.skillScope, options.runtimeMode);
  if (!raw || typeof raw !== "object") {
    return fallback;
  }
  const input = raw as Partial<LaunchContract>;
  const allowedModes = getAllowedLaunchModes(options.runtimeMode, options.skillScope);
  const mode = allowedModes.includes(input.mode as LaunchMode)
    ? (input.mode as LaunchMode)
    : fallback.mode;
  const allowedSurfaces = getAllowedLaunchSurfaces(mode, options);
  const surface = allowedSurfaces.includes(input.result_surface as LaunchSurface)
    ? (input.result_surface as LaunchSurface)
    : getAllowedLaunchSurfaces(fallback.mode, options).includes(fallback.result_surface)
      ? fallback.result_surface
      : allowedSurfaces[0];
  const sessionMode = mode === "chat" || mode === "workspace";
  const acceptsFileTypes = Array.isArray(input.accepts_file_types)
    ? input.accepts_file_types.map((item) => String(item).trim().replace(/^\./, "").toLowerCase()).filter(Boolean)
    : undefined;
  const runnerScope = input.runner_scope === "case" || input.runner_scope === "general"
    ? input.runner_scope
    : undefined;
  const maxFilesPerRun = typeof input.max_files_per_run === "number" && input.max_files_per_run > 0
    ? input.max_files_per_run
    : undefined;
  const maxFileSizeMb = typeof input.max_file_size_mb === "number" && input.max_file_size_mb > 0
    ? input.max_file_size_mb
    : undefined;
  return {
    mode,
    entry_label: String(input.entry_label || defaultEntryLabel(mode)),
    result_surface: surface,
    supports_inline_edit: mode === "workspace",
    export_formats: Array.isArray(input.export_formats)
      ? input.export_formats.map((item) => String(item)).filter(Boolean)
      : [],
    history_mode: sessionMode ? "session" : "runs",
    ...(input.contract_schema_version ? { contract_schema_version: String(input.contract_schema_version) } : {}),
    ...(runnerScope ? { runner_scope: runnerScope } : {}),
    ...(acceptsFileTypes ? { accepts_file_types: acceptsFileTypes } : {}),
    ...(typeof input.requires_upload === "boolean" ? { requires_upload: input.requires_upload } : {}),
    ...(maxFilesPerRun ? { max_files_per_run: maxFilesPerRun } : {}),
    ...(maxFileSizeMb ? { max_file_size_mb: maxFileSizeMb } : {}),
    ...(typeof input.needs_kb_docs === "boolean" ? { needs_kb_docs: input.needs_kb_docs } : {}),
    ...(typeof input.needs_rule_assets === "boolean" ? { needs_rule_assets: input.needs_rule_assets } : {}),
    ...(typeof input.generates_rule_assets === "boolean" ? { generates_rule_assets: input.generates_rule_assets } : {}),
    ...(typeof input.uses_legacy_rule_reasoner === "boolean" ? { uses_legacy_rule_reasoner: input.uses_legacy_rule_reasoner } : {}),
    ...(typeof input.needs_case_pdf === "boolean" ? { needs_case_pdf: input.needs_case_pdf } : {}),
  } as LaunchContract;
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
  // Read-only round-trip from the selected version; runtime adapter is not user-editable here.
  runtime_adapter?: string | null;
  execution_protocol?: string;
  agent_policy?: AgentPolicy | null;
  agent_policy_text?: string;
  required_case_views: RequiredCaseViewName[];
  required_assets: RequiredAssetName[];
  derived_views: DerivedViewsConfig;
  run_contract: RunContract;
  entry_shell_policy: EntryShellPolicy;
  launch_contract: LaunchContract;
  _rawSkillConfig: Record<string, unknown>;
};

export function getAllowedEntryShellPolicies(skillScope?: string | null): EntryShellPolicy[] {
  if (skillScope !== "general") {
    return ["auto", "case_workspace"];
  }
  return ["auto", "chat"];
}

export function normalizeEntryShellPolicyForDraft(
  raw: unknown,
  skillScope?: string | null,
): EntryShellPolicy {
  const normalized = String(raw ?? "").trim();
  if (skillScope === "general" && normalized === "general_run") {
    return "chat";
  }
  const allowed = new Set(getAllowedEntryShellPolicies(skillScope));
  if (allowed.has(normalized as EntryShellPolicy)) {
    return normalized as EntryShellPolicy;
  }
  return "auto";
}
