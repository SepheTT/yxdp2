import { useReducer } from "react";
import type { SkillVersion } from "@/lib/api";
import type { EditorDraft, FieldSchema, ModelConfig, RuleTemplate } from "./types";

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
  | { type: "SET_CONTRAINDICATION"; payload: string };

// ─── Default State ───────────────────────────────────────────────────

const DEFAULT_MODEL_CONFIG: ModelConfig = {
  model: "",
  temperature: 0.7,
  max_tokens: 4096,
};

function createInitialDraft(): EditorDraft {
  return {
    prompt_template: "",
    input_schema: [],
    model_config: { ...DEFAULT_MODEL_CONFIG },
    clinical_intent: "",
    contraindication_notes: "",
    rule_templates: [],
    risk_mapping_rules: [],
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

  return {
    prompt_template,
    input_schema,
    model_config,
    clinical_intent: version.clinical_intent ?? "",
    contraindication_notes: version.contraindication_notes ?? "",
    rule_templates,
    risk_mapping_rules,
  };
}

export function editorDraftToPayload(draft: EditorDraft): Record<string, unknown> {
  return {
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
  };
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

    default:
      return state;
  }
}

// ─── Hook ────────────────────────────────────────────────────────────

export function useSkillEditorState() {
  const [draft, dispatch] = useReducer(reducer, undefined, createInitialDraft);
  return { draft, dispatch };
}
