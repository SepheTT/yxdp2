import { useReducer } from "react";
import type { SkillVersion } from "@/lib/api";
import type { AgentPolicy, EditorDraft, FieldSchema, ModelConfig, RuleTemplate, RunContract } from "./types";
import { createDefaultRunContract } from "./types";

// ─── Actions ─────────────────────────────────────────────────────────

type Action =
  | { type: "SET_PROMPT"; payload: string }
  | { type: "SET_SCHEMA"; payload: FieldSchema[] }
  | { type: "ADD_FIELD"; payload?: Partial<FieldSchema> }
  | { type: "REMOVE_FIELD"; payload: number }
  | { type: "UPDATE_FIELD"; payload: { index: number; field: FieldSchema } }
  | { type: "SET_MODEL_CONFIG"; payload: ModelConfig }
  | { type: "SET_RULES"; payload: RuleTemplate[] }
  | { type: "SET_RISK_MAPPING"; payload: Record<string, unknown>[] }
  | { type: "LOAD_FROM_VERSION"; payload: SkillVersion }
  | { type: "SET_CLINICAL_INTENT"; payload: string }
  | { type: "SET_CONTRAINDICATION"; payload: string }
  | { type: "SET_RUNTIME_MODE"; payload: "default" | "deep_agent" | "workflow" }
  | { type: "SET_AGENT_POLICY_TEXT"; payload: string }
  | { type: "SET_AGENT_POLICY"; payload: AgentPolicy | null }
  | { type: "SET_EXECUTION_PROTOCOL"; payload: string }
  | { type: "SET_RUN_CONTRACT"; payload: RunContract }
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
  max_steps: 20,
  timeout_seconds: 300,
};

const DEFAULT_AGENT_POLICY_TEXT = JSON.stringify(
  DEFAULT_AGENT_POLICY_TEMPLATE,
  null,
  2
);

export function createEmptyEditorDraft(): EditorDraft {
  return {
    prompt_template: "",
    input_schema: [],
    model_config: { ...DEFAULT_MODEL_CONFIG },
    clinical_intent: "",
    contraindication_notes: "",
    rule_templates: [],
    risk_mapping_rules: [],
    runtime_mode: "default",
    agent_policy: null,
    agent_policy_text: DEFAULT_AGENT_POLICY_TEXT,
    run_contract: createDefaultRunContract("case"),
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
      rawInput.source === "prompt_editor" &&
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
  const rawRunContract =
    typeof rawSkillConfig.run_contract === "object" && rawSkillConfig.run_contract !== null
      ? (rawSkillConfig.run_contract as Record<string, unknown>)
      : {};

  return {
    prompt_template,
    input_schema,
    model_config,
    clinical_intent: version.clinical_intent ?? "",
    contraindication_notes: version.contraindication_notes ?? "",
    rule_templates,
    risk_mapping_rules,
    runtime_mode: (version.runtime_mode as "default" | "deep_agent" | "workflow") ?? "default",
    execution_protocol: version.execution_protocol ?? "code_block_v1",
    agent_policy,
    agent_policy_text: JSON.stringify(
      agent_policy ?? DEFAULT_AGENT_POLICY_TEMPLATE,
      null,
      2
    ),
    run_contract: {
      needs_case: Boolean(rawRunContract.needs_case ?? false),
      supports_case_upload: Boolean(rawRunContract.supports_case_upload ?? false),
      needs_data_source: Boolean(rawRunContract.needs_data_source ?? false),
      needs_kb_selector: Boolean(rawRunContract.needs_kb_selector ?? false),
      needs_rule_selector: Boolean(rawRunContract.needs_rule_selector ?? false),
    },
    _rawSkillConfig: rawSkillConfig,
  };
}

export function editorDraftToPayload(draft: EditorDraft): Record<string, unknown> {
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
      ...draft._rawSkillConfig,
      run_contract: { ...draft.run_contract },
    },
  };

  if (draft.runtime_mode) {
    payload.runtime_mode = draft.runtime_mode;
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

    case "SET_RULES":
      return { ...state, rule_templates: action.payload };

    case "SET_RISK_MAPPING":
      return { ...state, risk_mapping_rules: action.payload };

    case "LOAD_FROM_VERSION":
      return versionToEditorDraft(action.payload);

    case "SET_CLINICAL_INTENT":
      return { ...state, clinical_intent: action.payload };

    case "SET_CONTRAINDICATION":
      return { ...state, contraindication_notes: action.payload };

    case "SET_RUNTIME_MODE":
      return { ...state, runtime_mode: action.payload };

    case "SET_AGENT_POLICY_TEXT":
      return { ...state, agent_policy_text: action.payload };

    case "SET_AGENT_POLICY":
      return { ...state, agent_policy: action.payload };

    case "SET_EXECUTION_PROTOCOL":
      return { ...state, execution_protocol: action.payload };

    case "SET_RUN_CONTRACT":
      return { ...state, run_contract: action.payload };

    case "RESET_EMPTY_DRAFT_FOR_SCOPE":
      return {
        ...createEmptyEditorDraft(),
        run_contract: createDefaultRunContract(action.payload),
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
