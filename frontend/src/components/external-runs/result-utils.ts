import type { CaseReviewReportV1, ExternalRunResult } from "@/lib/api";

const REDACTED_KEYS = new Set(["markdown", "storage_key", "stored_path"]);

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

function textValue(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

function firstText(...values: unknown[]): string {
  for (const value of values) {
    const text = textValue(value);
    if (text) return text;
  }
  return "";
}

function structuredAssetRef(item: Record<string, unknown>): Record<string, unknown> | null {
  return asRecord(item.structured_asset_ref);
}

function provenance(item: Record<string, unknown>): Record<string, unknown> | null {
  return asRecord(item.provenance);
}

function evidenceType(item: Record<string, unknown>): string {
  const ref = structuredAssetRef(item);
  return firstText(item.source_type, item.source_kind, item.source_scope, ref?.source_type);
}

function isTableCellEvidence(item: Record<string, unknown>): boolean {
  return evidenceType(item) === "table_cell" || firstText(item.doc_title) === "table_cell";
}

function evidenceDisplayRank(item: Record<string, unknown>): number {
  const type = evidenceType(item);
  if (type === "kb" || type === "case" || type.includes("kb") || structuredAssetRef(item)) return 0;
  if (isTableCellEvidence(item)) return 1;
  return 2;
}

function formatTableCellLocation(item: Record<string, unknown>): string {
  const itemProvenance = provenance(item);
  const sheetName = firstText(item.sheet_name, itemProvenance?.sheet_name);
  const rowIndex = firstText(item.row_idx, item.row_index, item.row, itemProvenance?.row_idx, itemProvenance?.row_index, itemProvenance?.row);
  const columnLetter = firstText(item.col_letter, item.column_letter, itemProvenance?.col_letter, itemProvenance?.column_letter);
  const columnName = firstText(item.col_name, item.column_name, item.field_name, itemProvenance?.col_name, itemProvenance?.column_name, itemProvenance?.field_name);
  const cellParts: string[] = [];
  if (rowIndex) cellParts.push(`第 ${rowIndex} 行`);
  if (columnLetter) cellParts.push(`${columnLetter} 列`);
  else if (columnName) cellParts.push(columnName);
  const parts = [sheetName, cellParts.join(" ")].filter(Boolean);
  return parts.join(" / ");
}

export function sanitizeExternalResultForDisplay(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => sanitizeExternalResultForDisplay(item));
  }
  if (value && typeof value === "object") {
    const next: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      if (REDACTED_KEYS.has(key.toLowerCase())) continue;
      next[key] = sanitizeExternalResultForDisplay(item);
    }
    return next;
  }
  return value;
}

export function externalResultDebugString(result: ExternalRunResult | null | undefined): string {
  return JSON.stringify(sanitizeExternalResultForDisplay(result ?? {}), null, 2);
}

export function caseReviewCountEntries(result: CaseReviewReportV1): Array<[string, unknown]> {
  const counts = result.counts;
  if (!counts || typeof counts !== "object" || Array.isArray(counts)) return [];
  return Object.entries(counts).filter(([, value]) => value !== undefined && value !== null);
}

export function caseReviewActionableFindings(result: CaseReviewReportV1): Array<Record<string, unknown>> {
  return Array.isArray(result.actionable_findings)
    ? result.actionable_findings.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item))
    : [];
}

export function isRecordFindingsResult(result: ExternalRunResult | null | undefined): boolean {
  const record = asRecord(result);
  if (!record) return false;
  return record.result_schema_version === "record_findings_v1";
}

export function recordFindingsRecords(result: Record<string, unknown>): Array<Record<string, unknown>> {
  const raw = result.records;
  return Array.isArray(raw) ? raw.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item)) : [];
}

export function recordFindingsForRecord(record: Record<string, unknown>): Array<Record<string, unknown>> {
  const raw = record.findings;
  return Array.isArray(raw) ? raw.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item)) : [];
}

export function evidenceItems(finding: Record<string, unknown>): Array<Record<string, unknown>> {
  const raw = finding.evidence;
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item))
    .filter(isDisplayableEvidence)
    .map((item, index) => ({ item, index }))
    .sort((left, right) => evidenceDisplayRank(left.item) - evidenceDisplayRank(right.item) || left.index - right.index)
    .map(({ item }) => item);
}

export function evidenceQuoteText(item: Record<string, unknown>): string {
  const itemProvenance = provenance(item);
  return firstText(item.quote_text, item.quote, item.text, item.content, itemProvenance?.raw_value, itemProvenance?.cell_value);
}

export function evidenceSourceTitle(item: Record<string, unknown>): string {
  const ref = structuredAssetRef(item);
  if (isTableCellEvidence(item)) {
    return firstText(item.citation_label, item.source, item.title);
  }
  return firstText(item.doc_title, ref?.doc_title, item.citation_label, item.source, item.title);
}

export function evidenceSourceLabel(item: Record<string, unknown>): string {
  const explicitLabel = firstText(item.source_label);
  if (explicitLabel) return explicitLabel;

  const type = evidenceType(item);
  if (isTableCellEvidence(item)) return "处方原始输入";
  if (type === "case") return "病历依据";
  if (type === "kb" || type.endsWith("_kb") || type.includes("kb_")) return "说明书/指南/文献依据";
  return type || "证据依据";
}

export function evidenceLocationText(item: Record<string, unknown>): string {
  const explicitLocation = firstText(item.location_text);
  if (explicitLocation) return explicitLocation;

  if (isTableCellEvidence(item)) {
    return formatTableCellLocation(item);
  }

  const ref = structuredAssetRef(item);
  const section = firstText(item.section, ref?.section);
  const pageNo = firstText(item.page_no, ref?.page_no);
  const paragraphId = firstText(item.paragraph_id, ref?.paragraph_id);
  const sourceChunkId = firstText(item.source_chunk_id, ref?.source_chunk_id);
  const parts: string[] = [];
  if (section) parts.push(section);
  if (pageNo) parts.push(`第 ${pageNo} 页`);
  if (paragraphId && paragraphId !== section) parts.push(`段落 ${paragraphId}`);
  if (!parts.length && sourceChunkId) parts.push(`chunk ${sourceChunkId}`);
  return parts.join(" / ");
}

export function isDisplayableEvidence(item: Record<string, unknown>): boolean {
  return Boolean(evidenceSourceTitle(item) || evidenceLocationText(item) || evidenceQuoteText(item));
}

export function displayText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}
