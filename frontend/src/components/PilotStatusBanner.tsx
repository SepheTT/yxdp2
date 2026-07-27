"use client";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

export function isTableBatchPilotReport(value: unknown): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const report = value as Record<string, unknown>;
  return report.schema_version === "v2" && report.pilot_status === "pilot_unsigned_by_clinician";
}

export function isTableBatchPilotSchema(value: unknown): boolean {
  return String(value || "") === "table_batch_report_v2";
}

export function PilotStatusBanner({
  compact = false,
  className,
}: {
  compact?: boolean;
  className?: string;
}): JSX.Element {
  if (compact) {
    return (
      <Badge variant="warning" className={className}>
        Pilot · 未完成临床签核
      </Badge>
    );
  }

  return (
    <div
      className={cn(
        "rounded-[10px] border border-warning-border bg-warning-bg px-3 py-2 text-sm text-warning-fg",
        className,
      )}
    >
      <div className="font-medium">Pilot · 未完成临床签核</div>
      <div className="mt-1 text-xs leading-5">
        当前为表格规则筛查 Pilot 输出，需药师复核后使用。
      </div>
    </div>
  );
}
