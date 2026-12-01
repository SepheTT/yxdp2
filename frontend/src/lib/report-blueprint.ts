export type ReportStatus = "issue" | "manual_required" | "not_checked" | "no_concern" | "not_applicable" | "out_of_scope";
export type ReportColumn = "object" | "check" | "status" | "conclusion" | "reason" | "recommendation" | "basis";
export type ReportChoice = { key: string; title: string };
type Block = { id: string; title: string };
type SelectedChecks = { check_ids: string[]; statuses: ReportStatus[]; labels: Partial<Record<ReportStatus, string>> };
export type ReportPart =
  | (Block & { kind: "text"; text: string })
  | (Block & { kind: "source_table"; source: "table" | "structured" | "document"; row_type?: string | null; columns: ReportChoice[] })
  | (Block & SelectedChecks & { kind: "ledger"; columns: ReportColumn[]; judgment_columns: ReportChoice[] })
  | (Block & SelectedChecks & { kind: "metric" })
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
    note?: string | null; sentences?: { text: string; note?: string | null; refs: string[] }[] })[];
};
export type ReportSourceChoice = ReportChoice & { columns: ReportChoice[] };
