import { useReducer } from "react";
import type { SkillVersion } from "@/lib/api";
import type {
  AgentPolicy,
  DerivedViewName,
  EditorDraft,
  FieldSchema,
  ModelConfig,
  RequiredAssetName,
  RequiredCaseViewName,
  RuleTemplate,
  RunContract,
} from "./types";
import {
  createDefaultLaunchContract,
  createDefaultDerivedViewsConfig,
  createDefaultRunContract,
  DERIVED_VIEW_OPTIONS,
  normalizeEntryShellPolicyForDraft,
  normalizeLaunchContractForDraft,
  REQUIRED_ASSET_OPTIONS,
  REQUIRED_CASE_VIEW_OPTIONS,
} from "./types";

// ─── Actions ─────────────────────────────────────────────────────────

type Action =
  | { type: "SET_PROMPT"; payload: string }
  | { type: "SET_SCHEMA"; payload: FieldSchema[] }
  | { type: "ADD_FIELD"; payload?: Partial<FieldSchema> }
  | { type: "REMOVE_FIELD"; payload: number }
  | { type: "UPDATE_FIELD"; payload: { index: number; field: FieldSchema } }
  | { type: "SET_MODEL_CONFIG"; payload: ModelConfig }
  | { type: "SET_SECTION_SCHEMA"; payload: EditorDraft["section_schema"] }
  | { type: "SET_FACTS_CONTRACT"; payload: EditorDraft["facts_contract"] }
  | { type: "SET_REPORT_TEMPLATE"; payload: EditorDraft["report_template"] }
  | { type: "SET_AUTHORING_META"; payload: EditorDraft["authoring_meta"] }
  | { type: "SET_RULES"; payload: RuleTemplate[] }
  | { type: "SET_RISK_MAPPING"; payload: Record<string, unknown>[] }
  // Managed external operations are version-owned capability: they live in
  // skill_config and therefore ride along with the ordinary create-version
  // flow, which is what makes an edit to a published Skill produce a new
  // unpublished version instead of rewriting the published one.
  | { type: "SET_EXTERNAL_OPERATIONS"; payload: Array<{ connection_id: string; operation_id: string }> }
  | { type: "LOAD_FROM_VERSION"; payload: SkillVersion }
  | { type: "SET_CLINICAL_INTENT"; payload: string }
  | { type: "SET_CONTRAINDICATION"; payload: string }
  | { type: "SET_RUNTIME_MODE"; payload: "default" | "deep_agent" | "workflow" }
  | { type: "SET_AGENT_POLICY_TEXT"; payload: string }
  | { type: "SET_AGENT_POLICY"; payload: AgentPolicy | null }
  | { type: "SET_EXECUTION_PROTOCOL"; payload: string }
  | { type: "SET_REQUIRED_CASE_VIEWS"; payload: RequiredCaseViewName[] }
  | { type: "SET_REQUIRED_ASSETS"; payload: RequiredAssetName[] }
  | { type: "SET_DERIVED_VIEWS"; payload: EditorDraft["derived_views"] }
  | { type: "SET_RUN_CONTRACT"; payload: RunContract }
  | { type: "SET_ENTRY_SHELL_POLICY"; payload: EditorDraft["entry_shell_policy"] }
  | { type: "SET_LAUNCH_CONTRACT"; payload: EditorDraft["launch_contract"] }
  | { type: "APPLY_SKILL_SCOPE_RULES"; payload: string }
  | { type: "RESET_EMPTY_DRAFT_FOR_SCOPE"; payload: string };

// ─── Default State ───────────────────────────────────────────────────

const DEFAULT_MODEL_CONFIG: ModelConfig = {
  model: "",
  temperature: 0.7,
  max_tokens: 4096,
};

const DEFAULT_AGENT_POLICY_TEMPLATE: AgentPolicy = {
  sandbox_image: "skill-runtime:latest",
  allow_code_execution: true,
  allowed_paths: ["/input", "/work", "/output"],
};

const DEFAULT_AGENT_POLICY_TEXT = JSON.stringify(
  DEFAULT_AGENT_POLICY_TEMPLATE,
  null,
  2
);

function dedupeAllowedStrings<T extends string>(
  value: unknown,
  allowedValues: readonly T[],
): T[] {
  if (!Array.isArray(value)) {
    return [];
  }
  const allowed = new Set<string>(allowedValues);
  const seen = new Set<string>();
  const merged: T[] = [];
  for (const item of value) {
    const normalized = String(item ?? "").trim();
    if (!normalized || seen.has(normalized) || !allowed.has(normalized)) {
      continue;
    }
    seen.add(normalized);
    merged.push(normalized as T);
  }
  return merged;
}

function createHydratedDerivedViewsConfig(rawValue: unknown): EditorDraft["derived_views"] {
  const raw =
    typeof rawValue === "object" && rawValue !== null
      ? (rawValue as Record<string, unknown>)
      : {};

  const requiredLocalViews = dedupeAllowedStrings(
    raw.required_local_views,
    DERIVED_VIEW_OPTIONS,
  );
  const optionalViews = dedupeAllowedStrings(raw.optional_views, DERIVED_VIEW_OPTIONS).filter(
    (item) => !requiredLocalViews.includes(item),
  );

  return {
    enabled: Boolean(raw.enabled ?? false),
    optional_views: optionalViews,
    required_local_views: requiredLocalViews,
    persistence: "run_local",
  };
}

function normalizeStructuredDraftObject(value: unknown): Record<string, unknown> | null | undefined {
  if (value === undefined) return undefined;
  if (value === null) return null;
  if (typeof value !== "object" || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

export function applySkillScopeToDraft(state: EditorDraft, skillScope: string): EditorDraft {
  const isCaseScope = skillScope !== "general";
  return {
    ...state,
    required_case_views: isCaseScope ? state.required_case_views : [],
    run_contract: {
      ...state.run_contract,
      needs_case: isCaseScope,
      supports_case_upload: isCaseScope,
    },
    entry_shell_policy: normalizeEntryShellPolicyForDraft(state.entry_shell_policy, skillScope),
    launch_contract: normalizeLaunchContractForDraft(state.launch_contract, {
      skillScope,
      runtimeMode: state.runtime_mode,
      runtimeAdapter: state.runtime_adapter,
    }),
  };
}

export function createEmptyEditorDraft(skillScope = "case"): EditorDraft {
  return {
    prompt_template: "",
    input_schema: [],
    model_config: { ...DEFAULT_MODEL_CONFIG },
    clinical_intent: "",
    contraindication_notes: "",
    section_schema: undefined,
    facts_contract: undefined,
    report_template: undefined,
    authoring_meta: undefined,
    rule_templates: [],
    risk_mapping_rules: [],
    runtime_mode: "default",
    runtime_adapter: null,
    agent_policy: null,
    agent_policy_text: DEFAULT_AGENT_POLICY_TEXT,
    required_case_views: [],
    required_assets: [],
    derived_views: createDefaultDerivedViewsConfig(),
    run_contract: createDefaultRunContract(skillScope),
    entry_shell_policy: normalizeEntryShellPolicyForDraft("auto", skillScope),
    launch_contract: createDefaultLaunchContract(skillScope, "default"),
    _rawSkillConfig: {},
  };
}

// ─── Version ↔ Draft Conversion ─────────────────────────────────────

export function versionToEditorDraft(version: SkillVersion): EditorDraft {
  // prompt_template comes from logic_notes
  const prompt_template = version.logic_notes ?? "";

  // Parse input_schema: may be wrapped with { source: "prompt_editor", fields: [...] }
  let input_schema: FieldSchema[] = [];
  const rawInput = version.input_schema;
  if (rawInput) {
    if (
      (rawInput.source === "prompt_editor" || rawInput.source === "workflow_v2_start") &&
      Array.isArray(rawInput.fields)
    ) {
      input_schema = rawInput.fields as FieldSchema[];
    } else if (Array.isArray(rawInput)) {
      input_schema = rawInput as FieldSchema[];
    }
    // else: raw object schema — leave empty, user can re-define
  }

  // Parse model_config from output_schema
  let model_config: ModelConfig = { ...DEFAULT_MODEL_CONFIG };
  const rawOutput = version.output_schema;
  if (rawOutput) {
    if (rawOutput.model_config) {
      const mc = rawOutput.model_config as Record<string, unknown>;
      model_config = {
        model: (mc.model as string) ?? DEFAULT_MODEL_CONFIG.model,
        temperature:
          typeof mc.temperature === "number"
            ? mc.temperature
            : DEFAULT_MODEL_CONFIG.temperature,
        max_tokens:
          typeof mc.max_tokens === "number"
            ? mc.max_tokens
            : DEFAULT_MODEL_CONFIG.max_tokens,
      };
    }
  }

  // Parse rule_templates
  let rule_templates: RuleTemplate[] = [];
  if (Array.isArray(version.rule_templates)) {
    rule_templates = version.rule_templates as unknown as RuleTemplate[];
  }

  // Parse risk_mapping_rules
  let risk_mapping_rules: Record<string, unknown>[] = [];
  if (Array.isArray(version.risk_mapping_rules)) {
    risk_mapping_rules = version.risk_mapping_rules;
  }

  // Parse agent_policy from agent_policy_json
  let agent_policy: AgentPolicy | null = null;
  if (version.agent_policy_json) {
    try {
      agent_policy = typeof version.agent_policy_json === "string"
        ? JSON.parse(version.agent_policy_json)
        : version.agent_policy_json;
    } catch {
      // invalid JSON — leave null
    }
  }

  const rawSkillConfig =
    typeof version.skill_config === "object" && version.skill_config !== null
      ? (version.skill_config as Record<string, unknown>)
      : {};
  const requiredCaseViews = dedupeAllowedStrings(
    rawSkillConfig.required_case_views,
    REQUIRED_CASE_VIEW_OPTIONS,
  );
  const requiredAssets = dedupeAllowedStrings(
    rawSkillConfig.required_assets,
    REQUIRED_ASSET_OPTIONS,
  );
  const derivedViews = createHydratedDerivedViewsConfig(rawSkillConfig.derived_views);
  const rawRunContract =
    typeof rawSkillConfig.run_contract === "object" && rawSkillConfig.run_contract !== null
      ? (rawSkillConfig.run_contract as Record<string, unknown>)
      : {};
  const defaultRunContract = createDefaultRunContract(version.skill_scope ?? "case");
  const normalizedRuntimeMode =
    (version.runtime_mode as "default" | "deep_agent" | "workflow" | null | undefined) ?? "default";

  return {
    prompt_template,
    input_schema,
    model_config,
    clinical_intent: version.clinical_intent ?? "",
    contraindication_notes: version.contraindication_notes ?? "",
    section_schema: normalizeStructuredDraftObject(version.section_schema),
    facts_contract: normalizeStructuredDraftObject(version.facts_contract),
    report_template: normalizeStructuredDraftObject(version.report_template),
    authoring_meta: normalizeStructuredDraftObject(version.authoring_meta),
    rule_templates,
    risk_mapping_rules,
    runtime_mode: normalizedRuntimeMode,
    runtime_adapter: version.runtime_adapter ?? null,
    execution_protocol: version.execution_protocol ?? "code_block_v1",
    agent_policy,
    agent_policy_text: JSON.stringify(
      agent_policy ?? DEFAULT_AGENT_POLICY_TEMPLATE,
      null,
      2
    ),
    required_case_views: requiredCaseViews,
    required_assets: requiredAssets,
    derived_views: derivedViews,
    run_contract: {
      needs_case: Boolean(rawRunContract.needs_case ?? defaultRunContract.needs_case),
      supports_case_upload: Boolean(
        rawRunContract.supports_case_upload ?? defaultRunContract.supports_case_upload,
      ),
      needs_data_source: Boolean(rawRunContract.needs_data_source ?? false),
      needs_kb_selector: Boolean(rawRunContract.needs_kb_selector ?? false),
      needs_rule_selector: Boolean(rawRunContract.needs_rule_selector ?? false),
    },
    entry_shell_policy: normalizeEntryShellPolicyForDraft(
      version.entry_shell_policy,
      version.skill_scope ?? "case",
    ),
    launch_contract: normalizeLaunchContractForDraft(version.launch_contract, {
      skillScope: version.skill_scope ?? "case",
      runtimeMode: normalizedRuntimeMode,
      runtimeAdapter: version.runtime_adapter,
    }),
    _rawSkillConfig: rawSkillConfig,
  };
}

export function editorDraftToPayload(draft: EditorDraft): Record<string, unknown> {
  const rawSkillConfig = { ...draft._rawSkillConfig };
  delete rawSkillConfig.skill_scope;
  delete rawSkillConfig.capability_type;

  const payload: Record<string, unknown> = {
    logic_notes: draft.prompt_template,
    clinical_intent: draft.clinical_intent || undefined,
    contraindication_notes: draft.contraindication_notes || undefined,
    input_schema: {
      source: "prompt_editor",
      fields: draft.input_schema,
    },
    output_schema: {
      source: "prompt_editor",
      model_config: {
        model: draft.model_config.model,
        temperature: draft.model_config.temperature,
        max_tokens: draft.model_config.max_tokens,
      },
    },
    rule_templates: draft.rule_templates ?? [],
    risk_mapping_rules: draft.risk_mapping_rules ?? [],
    skill_config: {
      ...rawSkillConfig,
      run_contract: { ...draft.run_contract },
      required_case_views: draft.required_case_views,
      required_assets: draft.required_assets,
      derived_views: {
        enabled: draft.derived_views.enabled,
        optional_views: draft.derived_views.optional_views,
        required_local_views: draft.derived_views.required_local_views,
        persistence: "run_local",
      },
    },
  };

  if (draft.runtime_mode) {
    payload.runtime_mode = draft.runtime_mode;
  }
  if (draft.section_schema !== undefined) {
    payload.section_schema = draft.section_schema;
  }
  if (draft.facts_contract !== undefined) {
    payload.facts_contract = draft.facts_contract;
  }
  if (draft.report_template !== undefined) {
    payload.report_template = draft.report_template;
  }
  if (draft.authoring_meta !== undefined) {
    payload.authoring_meta = draft.authoring_meta;
  }
  if (draft.runtime_mode === "deep_agent" && draft.execution_protocol) {
    payload.execution_protocol = draft.execution_protocol;
  }
  if (draft.runtime_mode === "deep_agent") {
    const rawPolicy = draft.agent_policy_text?.trim() ?? "";
    if (!rawPolicy) {
      throw new Error("Agent Policy JSON 不能为空");
    }
    try {
      payload.agent_policy = JSON.parse(rawPolicy);
    } catch {
      throw new Error("Agent Policy JSON 格式无效");
    }
  }

  return payload;
}

// ─── Reducer ─────────────────────────────────────────────────────────

function reducer(state: EditorDraft, action: Action): EditorDraft {
  switch (action.type) {
    case "SET_PROMPT":
      return { ...state, prompt_template: action.payload };

    case "SET_SCHEMA":
      return { ...state, input_schema: action.payload };

    case "ADD_FIELD": {
      const newField: FieldSchema = {
        key: `field_${state.input_schema.length + 1}`,
        label: "",
        type: "text",
        ...action.payload,
      };
      return { ...state, input_schema: [...state.input_schema, newField] };
    }

    case "REMOVE_FIELD":
      return {
        ...state,
        input_schema: state.input_schema.filter(
          (_, i) => i !== action.payload
        ),
      };

    case "UPDATE_FIELD": {
      const updated = [...state.input_schema];
      updated[action.payload.index] = action.payload.field;
      return { ...state, input_schema: updated };
    }

    case "SET_MODEL_CONFIG":
      return { ...state, model_config: action.payload };

    case "SET_SECTION_SCHEMA":
      return { ...state, section_schema: action.payload };

    case "SET_FACTS_CONTRACT":
      return { ...state, facts_contract: action.payload };

    case "SET_REPORT_TEMPLATE":
      return { ...state, report_template: action.payload };

    case "SET_AUTHORING_META":
      return { ...state, authoring_meta: action.payload };

    case "SET_RULES":
      return { ...state, rule_templates: action.payload };

    case "SET_RISK_MAPPING":
      return { ...state, risk_mapping_rules: action.payload };

    case "SET_EXTERNAL_OPERATIONS":
      return {
        ...state,
        _rawSkillConfig: { ...state._rawSkillConfig, external_operations: action.payload },
      };

    case "LOAD_FROM_VERSION":
      return versionToEditorDraft(action.payload);

    case "SET_CLINICAL_INTENT":
      return { ...state, clinical_intent: action.payload };

    case "SET_CONTRAINDICATION":
      return { ...state, contraindication_notes: action.payload };

    case "SET_RUNTIME_MODE":
      return {
        ...state,
        runtime_mode: action.payload,
        launch_contract: normalizeLaunchContractForDraft(state.launch_contract, {
          skillScope: state.run_contract.needs_case ? "case" : "general",
          runtimeMode: action.payload,
          runtimeAdapter: state.runtime_adapter,
        }),
      };

    case "SET_AGENT_POLICY_TEXT":
      return { ...state, agent_policy_text: action.payload };

    case "SET_AGENT_POLICY":
      return { ...state, agent_policy: action.payload };

    case "SET_EXECUTION_PROTOCOL":
      return { ...state, execution_protocol: action.payload };

    case "SET_REQUIRED_CASE_VIEWS":
      return { ...state, required_case_views: action.payload };

    case "SET_REQUIRED_ASSETS":
      return { ...state, required_assets: action.payload };

    case "SET_DERIVED_VIEWS":
      return {
        ...state,
        derived_views: {
          enabled: action.payload.enabled,
          optional_views: action.payload.optional_views.filter(
            (item) => !action.payload.required_local_views.includes(item),
          ),
          required_local_views: action.payload.required_local_views.filter(
            (item, index, array) => array.indexOf(item) === index,
          ),
          persistence: "run_local",
        },
      };

    case "SET_RUN_CONTRACT":
      return { ...state, run_contract: action.payload };

    case "SET_ENTRY_SHELL_POLICY":
      return { ...state, entry_shell_policy: action.payload };

    case "SET_LAUNCH_CONTRACT":
      return { ...state, launch_contract: action.payload };

    case "APPLY_SKILL_SCOPE_RULES":
      return applySkillScopeToDraft(state, action.payload);

    case "RESET_EMPTY_DRAFT_FOR_SCOPE":
      return {
        ...createEmptyEditorDraft(action.payload),
        _rawSkillConfig: {},
      };

    default:
      return state;
  }
}

// ─── Hook ────────────────────────────────────────────────────────────

export function useSkillEditorState() {
  const [draft, dispatch] = useReducer(reducer, undefined, createEmptyEditorDraft);
  return { draft, dispatch };
}
