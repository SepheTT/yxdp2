import type { RunContract } from "./types";

export type FieldUiConfig = {
  visible: boolean;
  readonly: boolean;
};

export type RunContractUiConfig = {
  [K in keyof RunContract]: FieldUiConfig;
};

/**
 * Returns visibility and editability config for each run_contract field,
 * based on skill_scope locking rules (skill_config_service.py lines 92-96).
 *
 * Rules:
 * - needs_case: always readonly (forced by scope)
 * - supports_case_upload: hidden only for "general" scope; visible+editable otherwise
 * - needs_kb_selector / needs_rule_selector / needs_data_source: always visible+editable
 *
 * Fallback for unknown scope: behaves like "case" — aligned with backend infer_skill_scope()
 * which returns "general" only for execution_profile="general_flexible", else "case".
 */
export function getRunContractUiConfig(skillScope: string): RunContractUiConfig {
  const isGeneralScope = skillScope === "general";
  return {
    needs_case: { visible: true, readonly: true },
    supports_case_upload: { visible: !isGeneralScope, readonly: false },
    needs_kb_selector: { visible: true, readonly: false },
    needs_rule_selector: { visible: true, readonly: false },
    needs_data_source: { visible: true, readonly: false },
  };
}
