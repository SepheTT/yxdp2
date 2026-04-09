/** Reasoning Unit schema types — v0 */

export type UnitType = "review" | "summary" | "education";

export type SectionSelector = {
  by: "semantic_role" | "section_type";
  values: string[];
  required: boolean;
};

export type FactSelector = {
  path: string;
  required: boolean;
  alias: string;
};

export type EvidencePlan = {
  intents: string[];
  query_templates: string[];
  max_chunks: number;
  citation_policy: "require_for_fail" | "optional";
};

export type Checkpoint = {
  id: string;
  check: string;
  severity: string;
  source: "inline" | "library" | "imported";
  rule_ref: string;
  reference?: string;
};

export type OutputSchema = {
  schema_version: string;
  type: "checklist_review" | "summary_document" | "education_content";
  per_item?: string[];
  sections?: string[];
  citation_policy: string;
};

export type CompletionPolicy = {
  all_checkpoints_required: boolean;
  allow_insufficient_info: boolean;
  missing_evidence_action: "block" | "downgrade_to_insufficient";
  min_output_sections?: number;
};

export type ReasoningUnit = {
  unit_id: string;
  unit_name: string;
  unit_type: UnitType;
  section_selectors: SectionSelector[];
  fact_selectors: FactSelector[];
  evidence_plan: EvidencePlan;
  checkpoints: Checkpoint[];
  system_template: string;
  task_template: string;
  policy_notes: string;
  output_schema: OutputSchema;
  completion_policy: CompletionPolicy;
};

export type AggregationPolicy = {
  merge_strategy: string;
  report_template_ref: string;
  severity_order: string[];
  include_unit_metadata: boolean;
};

export type ReasoningSchema = {
  schema_version: string;
  reasoning_units: ReasoningUnit[];
  aggregation_policy: AggregationPolicy;
};

/** Validation issue for publish gate */
export type ValidationIssue = {
  level: "blocker" | "warning";
  unit_id?: string;
  message: string;
};

/** Create a new empty reasoning unit */
export function createEmptyUnit(type: UnitType = "review"): ReasoningUnit {
  const id = `unit_${Date.now()}`;
  return {
    unit_id: id,
    unit_name: type === "review" ? "新审查单元" : type === "summary" ? "新汇总单元" : "新教育单元",
    unit_type: type,
    section_selectors: [],
    fact_selectors: [],
    evidence_plan: { intents: [], query_templates: [], max_chunks: 8, citation_policy: "require_for_fail" },
    checkpoints: [],
    system_template: "",
    task_template: "",
    policy_notes: "",
    output_schema: {
      schema_version: "v0",
      type: type === "review" ? "checklist_review" : type === "summary" ? "summary_document" : "education_content",
      per_item: type === "review" ? ["result", "evidence", "detail", "severity"] : undefined,
      citation_policy: "require_for_fail",
    },
    completion_policy: {
      all_checkpoints_required: type === "review",
      allow_insufficient_info: true,
      missing_evidence_action: "block",
    },
  };
}

export function createEmptySchema(): ReasoningSchema {
  return {
    schema_version: "reasoning_schema_v0",
    reasoning_units: [],
    aggregation_policy: {
      merge_strategy: "concatenate_by_unit",
      report_template_ref: "",
      severity_order: ["严重不合理", "不合理", "需关注"],
      include_unit_metadata: true,
    },
  };
}
