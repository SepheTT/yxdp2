export function recordReportStatus(value: string | null | undefined): string {
  return ({ verified: "已核实", partial: "部分未核实", blocked: "已阻断", not_found: "未找到",
    source_verified: "来源已核实", unverified: "未核实", pending_pharmacist_review: "待药师审核" } as Record<string, string>)[value || ""] || value || "尚未生成";
}

// Historical persisted text uses the same labels as the structured report.
// Only host-rendered status lines are projected; arbitrary model text is retained.
export function patientRecordReportText(value: string): string {
  if (!value.startsWith("病历分析报告\n")) return value;
  return value.replace(/^(?:病历引用状态：|问题提示；病历引用状态：)[^\n]*$/gm, line =>
    line.replace(/(病历引用状态|依据状态)：(verified|partial|blocked|not_found|source_verified|unverified|pending_pharmacist_review)\b/g,
      (_, label: string, code: string) => `${label}：${recordReportStatus(code)}`));
}
