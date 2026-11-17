import type { PatientRecordDocument, PatientRecordSearchHit } from "./api";

export function locationLabel(value: PatientRecordDocument | PatientRecordSearchHit): string {
  if (value.source_kind === "mda_medcase") {
    return "detail_ids" in value ? `${value.group_kind === "category" ? "类别目录 · " : ""}${value.detail_ids.length} 条明细${value.date_raw ? ` · ${value.date_raw}` : ""}`
      : `${value.document?.document_type ?? "院内文书"} · 明细 ${value.detail_ordinal ?? ""}${value.detail_title ? ` · ${value.detail_title}` : ""}${value.detail_date ? ` · ${value.detail_date}` : ""} · 第 ${value.locator.segment_index + 1} 段`;
  }
  return "start_page" in value ? `第 ${value.start_page}${value.end_page === value.start_page ? "" : `–${value.end_page}`} 页` : `第 ${value.page_no} 页`;
}
export function locationTarget(versionId: string, value: PatientRecordSearchHit): string {
  const params = new URLSearchParams({ version: versionId, unit: value.unit_id });
  if (value.source_kind === "mda_medcase") {
    params.set("detail", value.locator.detail_id);
    params.set("start", String(value.detail_match_start ?? value.locator.detail_start + value.match_start));
    params.set("end", String(value.detail_match_end ?? value.locator.detail_start + value.match_end));
  } else params.set("page", String(value.page_no));
  return `?${params}`;
}
/** Python ranges count Unicode code points, not UTF-16 code units. */
export function codePointParts(text: string, start: number, end: number): [string, string, string] {
  const chars = Array.from(text);
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || end > chars.length) return [text, "", ""];
  return [chars.slice(0, start).join(""), chars.slice(start, end).join(""), chars.slice(end).join("")];
}

export type RecordCitationLocation = {
  page_no?: number | null; source_kind?: string; source_date?:string|null; version_id?: string; unit_id?: string;
  row_no?: number | null; representation?: string;
  locator?: import("./api").SnapshotLocator | null;
  locators?: (import("./api").SnapshotLocator & {start?: number;end?: number;unit_start?: number;unit_end?:number;chunk_start?: number;chunk_end?: number})[];
  original_locations?: {locator: import("./api").SnapshotLocator; start:number; end:number}[];
  start?: number; end?: number;
};
function isPdfCitation(source: RecordCitationLocation): boolean {
  return source.source_kind === "pdf" || (source.source_kind !== "mda_medcase" && source.page_no != null);
}
export function hasPdfRowLocation(source: RecordCitationLocation): boolean {
  return isPdfCitation(source) && Number.isSafeInteger(source.page_no) && source.page_no! > 0 &&
    Number.isSafeInteger(source.row_no) && source.row_no! >= 0 && Boolean(source.unit_id?.trim()) && source.representation === "table_text";
}
export function citationLocationLabel(source: RecordCitationLocation): string {
  if (isPdfCitation(source)) return Number.isSafeInteger(source.page_no) && source.page_no! > 0
    ? `第 ${source.page_no} 页${hasPdfRowLocation(source) ? `第 ${source.row_no! + 1} 行` : ""}` : "位置未核实";
  const loc=source.locator ?? source.locators?.[0] ?? source.original_locations?.[0]?.locator;
  const date=source.source_date ?? loc?.source_date;
  return loc ? `院内明细${date ? ` · ${date}` : ""}` : source.page_no ? `第 ${source.page_no} 页` : "位置未核实";
}
export function citationTargets(source: RecordCitationLocation): {version:string;detail:string;unit:string;start:number;end:number}[] {
  if (isPdfCitation(source)) return [];
  if (source.original_locations?.length) return source.original_locations.map(x=>({version:x.locator.version_id,detail:x.locator.detail_id,unit:x.locator.unit_id,start:x.start,end:x.end}));
  const spans=source.locators?.length ? source.locators : source.locator ? [{...source.locator,start:0,chunk_start:0,chunk_end:source.locator.detail_end-source.locator.detail_start}] : [];
  return spans.flatMap(loc=>{
    const a=Math.max(source.start ?? 0,loc.chunk_start ?? 0);
    const b=Math.min(source.end ?? loc.chunk_end ?? (loc.detail_end-loc.detail_start),loc.chunk_end ?? (loc.detail_end-loc.detail_start));
    return a<b ? [{version:loc.version_id,detail:loc.detail_id,unit:loc.unit_id,
      start:loc.detail_start+(loc.unit_start ?? 0)+a-(loc.chunk_start ?? 0),end:loc.detail_start+(loc.unit_start ?? 0)+b-(loc.chunk_start ?? 0)}] : [];
  });
}
export function citationHref(encounter: string, target: ReturnType<typeof citationTargets>[number]): string {
  return `/patient-records/${encodeURIComponent(encounter)}?${new URLSearchParams({version:target.version,detail:target.detail,unit:target.unit,start:String(target.start),end:String(target.end)})}`;
}
