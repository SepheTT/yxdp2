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

export type EditorDraft = {
  prompt_template: string;
  input_schema: FieldSchema[];
  model_config: ModelConfig;
  clinical_intent?: string;
  contraindication_notes?: string;
  rule_templates?: RuleTemplate[];
  risk_mapping_rules?: Record<string, unknown>[];
  runtime_mode?: "default" | "deep_agent" | "workflow";
  execution_protocol?: string;
  agent_policy?: AgentPolicy | null;
  agent_policy_text?: string;
};
