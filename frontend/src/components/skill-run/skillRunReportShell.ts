import type { SkillRunDetail } from "@/lib/api";

export type SkillRunReportShell = "case-review" | "general-run";

export type SkillRunReportCapabilities = {
  shell: SkillRunReportShell;
  canShowCaseProcessing: boolean;
  canShowTableBatchReport: boolean;
  canShowGeneralOutput: boolean;
  canShowGeneralArtifacts: boolean;
};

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

export function selectSkillRunReportShell(detail: Pick<SkillRunDetail, "runner_scope">): SkillRunReportShell {
  return detail.runner_scope === "case" ? "case-review" : "general-run";
}

export function getSkillRunAnalysisResult(
  detail: Pick<SkillRunDetail, "analysis_result">,
): Record<string, unknown> {
  return recordValue(detail.analysis_result);
}

export function getSkillRunTableBatchReport(
  detail: Pick<SkillRunDetail, "analysis_result">,
): Record<string, unknown> {
  const analysisResult = getSkillRunAnalysisResult(detail);
  const directReport = recordValue(analysisResult.table_batch_report);
  if (Object.keys(directReport).length > 0) {
    return directReport;
  }
  const nestedReport = recordValue(recordValue(analysisResult.report).table_batch_report);
  return nestedReport;
}

export function isTableBatchReportV2(report: Record<string, unknown>): boolean {
  return report.schema_version === "v2";
}

export function getGeneralRunArtifacts(detail: Pick<SkillRunDetail, "analysis_result">): Record<string, unknown>[] {
  return recordArrayValue(getSkillRunAnalysisResult(detail).artifacts);
}

export function hasGeneralRunOutput(detail: Pick<SkillRunDetail, "analysis_result">): boolean {
  const output = getSkillRunAnalysisResult(detail).output;
  return output !== undefined && output !== null
    && (typeof output !== "string" || output.trim().length > 0);
}

export function getSkillRunReportCapabilities(detail: Pick<SkillRunDetail, "runner_scope" | "analysis_result">): SkillRunReportCapabilities {
  const shell = selectSkillRunReportShell(detail);
  const tableBatchReport = getSkillRunTableBatchReport(detail);
  return {
    shell,
    canShowCaseProcessing: shell === "case-review",
    canShowTableBatchReport: isTableBatchReportV2(tableBatchReport),
    canShowGeneralOutput: shell === "general-run" && hasGeneralRunOutput(detail),
    canShowGeneralArtifacts: shell === "general-run" && getGeneralRunArtifacts(detail).length > 0,
  };
}
