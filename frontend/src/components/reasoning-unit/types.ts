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

function normalizeStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.map((item) => String(item || "").trim()).filter(Boolean)
    : [];
}

function normalizeReasoningUnit(value: unknown, index: number): ReasoningUnit {
  const raw = value && typeof value === "object" ? (value as Record<string, unknown>) : {};
  const rawType = typeof raw.unit_type === "string" ? raw.unit_type : "review";
  const unitType: UnitType =
    rawType === "summary" || rawType === "education" || rawType === "review" ? rawType : "review";
  const fallback = createEmptyUnit(unitType);
  const rawEvidencePlan =
    raw.evidence_plan && typeof raw.evidence_plan === "object"
      ? (raw.evidence_plan as Record<string, unknown>)
      : {};
  const rawOutputSchema =
    raw.output_schema && typeof raw.output_schema === "object"
      ? (raw.output_schema as Record<string, unknown>)
      : {};
  const rawCompletionPolicy =
    raw.completion_policy && typeof raw.completion_policy === "object"
      ? (raw.completion_policy as Record<string, unknown>)
      : {};

  return {
    ...fallback,
    unit_id:
      typeof raw.unit_id === "string" && raw.unit_id.trim()
        ? raw.unit_id
        : `unit_${index + 1}`,
    unit_name:
      typeof raw.unit_name === "string" && raw.unit_name.trim()
        ? raw.unit_name
        : fallback.unit_name,
    unit_type: unitType,
    section_selectors: Array.isArray(raw.section_selectors)
      ? (raw.section_selectors as SectionSelector[])
      : fallback.section_selectors,
    fact_selectors: Array.isArray(raw.fact_selectors)
      ? (raw.fact_selectors as FactSelector[])
      : fallback.fact_selectors,
    evidence_plan: {
      intents: normalizeStringArray(rawEvidencePlan.intents),
      query_templates: normalizeStringArray(rawEvidencePlan.query_templates),
      max_chunks:
        typeof rawEvidencePlan.max_chunks === "number" && Number.isFinite(rawEvidencePlan.max_chunks)
          ? Math.max(1, rawEvidencePlan.max_chunks)
          : fallback.evidence_plan.max_chunks,
      citation_policy:
        rawEvidencePlan.citation_policy === "optional" ||
        rawEvidencePlan.citation_policy === "require_for_fail"
          ? rawEvidencePlan.citation_policy
          : fallback.evidence_plan.citation_policy,
    },
    checkpoints: Array.isArray(raw.checkpoints)
      ? (raw.checkpoints as Checkpoint[])
      : fallback.checkpoints,
    system_template:
      typeof raw.system_template === "string" ? raw.system_template : fallback.system_template,
    task_template:
      typeof raw.task_template === "string" ? raw.task_template : fallback.task_template,
    policy_notes:
      typeof raw.policy_notes === "string" ? raw.policy_notes : fallback.policy_notes,
    output_schema: {
      ...fallback.output_schema,
      ...(rawOutputSchema as Partial<OutputSchema>),
      citation_policy:
        typeof rawOutputSchema.citation_policy === "string"
          ? rawOutputSchema.citation_policy
          : fallback.output_schema.citation_policy,
    },
    completion_policy: {
      ...fallback.completion_policy,
      ...(rawCompletionPolicy as Partial<CompletionPolicy>),
      all_checkpoints_required:
        typeof rawCompletionPolicy.all_checkpoints_required === "boolean"
          ? rawCompletionPolicy.all_checkpoints_required
          : fallback.completion_policy.all_checkpoints_required,
      allow_insufficient_info:
        typeof rawCompletionPolicy.allow_insufficient_info === "boolean"
          ? rawCompletionPolicy.allow_insufficient_info
          : fallback.completion_policy.allow_insufficient_info,
      missing_evidence_action:
        rawCompletionPolicy.missing_evidence_action === "downgrade_to_insufficient" ||
        rawCompletionPolicy.missing_evidence_action === "block"
          ? rawCompletionPolicy.missing_evidence_action
          : fallback.completion_policy.missing_evidence_action,
    },
  };
}

export function normalizeReasoningSchema(value: unknown): ReasoningSchema {
  const fallback = createEmptySchema();
  if (!value || typeof value !== "object") {
    return fallback;
  }

  const raw = value as Record<string, unknown>;
  const rawAggregation =
    raw.aggregation_policy && typeof raw.aggregation_policy === "object"
      ? (raw.aggregation_policy as Record<string, unknown>)
      : null;

  const severityOrderFromLegacy =
    Array.isArray(raw.severity_levels) && raw.severity_levels.length > 0
      ? raw.severity_levels.map((item) => String(item))
      : null;

  const severityOrder =
    Array.isArray(rawAggregation?.severity_order) && rawAggregation?.severity_order.length
      ? rawAggregation.severity_order.map((item) => String(item))
      : severityOrderFromLegacy ?? fallback.aggregation_policy.severity_order;

  return {
    schema_version:
      typeof raw.schema_version === "string" && raw.schema_version.trim()
        ? raw.schema_version
        : fallback.schema_version,
    reasoning_units: Array.isArray(raw.reasoning_units)
      ? raw.reasoning_units.map((unit, index) => normalizeReasoningUnit(unit, index))
      : fallback.reasoning_units,
    aggregation_policy: {
      merge_strategy:
        typeof rawAggregation?.merge_strategy === "string" && rawAggregation.merge_strategy.trim()
          ? rawAggregation.merge_strategy
          : fallback.aggregation_policy.merge_strategy,
      report_template_ref:
        typeof rawAggregation?.report_template_ref === "string"
          ? rawAggregation.report_template_ref
          : fallback.aggregation_policy.report_template_ref,
      severity_order: severityOrder,
      include_unit_metadata:
        typeof rawAggregation?.include_unit_metadata === "boolean"
          ? rawAggregation.include_unit_metadata
          : fallback.aggregation_policy.include_unit_metadata,
    },
  };
}
