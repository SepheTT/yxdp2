export function recordReportStatus(value: string | null | undefined): string {
  return ({ verified: "已核实", partial: "部分未核实", blocked: "已阻断", not_found: "未找到",
    source_verified: "来源已核实", unverified: "未核实", pending_pharmacist_review: "待药师审核" } as Record<string, string>)[value || ""] || value || "尚未生成";
}
