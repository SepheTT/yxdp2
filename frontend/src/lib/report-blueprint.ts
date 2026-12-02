export type ReportStatus = "issue" | "manual_required" | "not_checked" | "no_concern" | "not_applicable" | "out_of_scope";
export type ReportColumn = "object" | "check" | "status" | "conclusion" | "reason" | "recommendation" | "basis";
export type ReportChoice = { key: string; title: string };
type Block = { id: string; title: string };
type SelectedChecks = { check_ids: string[]; statuses: ReportStatus[]; labels: Partial<Record<ReportStatus, string>> };
export type ReportMeasure = "count" | "ratio" | "automatic";
export type ReportFilter = { field: string; values: string[] };
export type ReportMetric = {
  unit: "item" | "object"; group_by: { field: string; split?: string | null }[];
  measures: ReportMeasure[]; filters: ReportFilter[]; numerator: ReportFilter[]; denominator: ReportFilter[];
  sort_by?: ReportMeasure | null; descending: boolean; limit?: number | null;
};
export type ReportField = ReportChoice & { values: ReportChoice[] };
export type ReportPart =
  | (Block & { kind: "text"; text: string })
  | (Block & { kind: "source_table"; source: "table" | "structured" | "document"; row_type?: string | null; columns: ReportChoice[] })
  | (Block & SelectedChecks & { kind: "ledger"; columns: ReportColumn[]; judgment_columns: ReportChoice[] })
  | (Block & SelectedChecks & { kind: "metric"; query?: ReportMetric | null })
  | (Block & { kind: "overview" | "aspects" | "delivery"; coverage_notes?: { search_terms: string[]; not_found: string; missing_source: string } | null })
  | (Block & SelectedChecks & { kind: "verdict"; match: "any" | "all"; label: string })
  | (Block & { kind: "prose"; requirement: string });
export type ReportOutlineKey = "single" | "batch";
export type ReportBlueprint = {
  schema_version: "report_blueprint/v1";
} & Record<ReportOutlineKey, { parts: ReportPart[]; template?: string | null }>;
export type ReportBlueprintView = {
  schema_version: "report_blueprint/v1";
  blueprint_hash: string;
  note?: string | null;
  blocks: (Block & { kind: ReportPart["kind"]; text?: string; columns?: string[]; rows?: (string | number)[][];
    note?: string | null; sentences?: { text: string; note?: string | null; refs: string[]; checks?: string[] }[] })[];
};
export type ReportSourceChoice = ReportChoice & { columns: ReportChoice[] };
export type BatchReportPreview = { view: ReportBlueprintView; fields: ReportField[]; can_generate: boolean };
