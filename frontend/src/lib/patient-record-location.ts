import type { PatientRecordDocument, PatientRecordSearchHit } from "./api";

export function locationLabel(value: PatientRecordDocument | PatientRecordSearchHit): string {
  if (value.source_kind === "mda_medcase") {
    return "detail_ids" in value ? `${value.group_kind === "category" ? "类别目录 · " : ""}${value.detail_ids.length} 条明细${value.date_raw ? ` · ${value.date_raw}` : ""}`
      : `明细 · 第 ${value.locator.segment_index + 1} 段`;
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
