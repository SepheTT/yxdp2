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

export type RunContract = {
  needs_case: boolean;
  supports_case_upload: boolean;
  needs_data_source: boolean;
  needs_kb_selector: boolean;
  needs_rule_selector: boolean;
};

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
  run_contract: RunContract;
  _rawSkillConfig: Record<string, unknown>;
};
