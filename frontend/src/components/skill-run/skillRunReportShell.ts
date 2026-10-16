import type { SkillRunDetail } from "@/lib/api";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function recordValue(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {};
}

export function recordArrayValue(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(isRecord);
}

export function getSkillRunAnalysisResult(
  detail: Pick<SkillRunDetail, "analysis_result">,
): Record<string, unknown> {
  return recordValue(detail.analysis_result);
}

export function getGeneralRunArtifacts(detail: Pick<SkillRunDetail, "analysis_result">): Record<string, unknown>[] {
  return recordArrayValue(getSkillRunAnalysisResult(detail).artifacts);
}

export function hasGeneralRunOutput(detail: Pick<SkillRunDetail, "analysis_result">): boolean {
  const output = getSkillRunAnalysisResult(detail).output;
  return output !== undefined && output !== null
    && (typeof output !== "string" || output.trim().length > 0);
}
