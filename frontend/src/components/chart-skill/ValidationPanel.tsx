"use client";

import { AlertTriangle, CheckCircle2, XCircle } from "lucide-react";
import type { ChartValidationResult } from "@/lib/api";

type Props = {
  validation: ChartValidationResult | null;
};

export function ValidationPanel({ validation }: Props) {
  if (!validation) {
    return (
      <div className="text-xs text-muted-foreground py-2">
        正在校验...
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1.5">
        {validation.ready ? (
          <>
            <CheckCircle2 className="h-4 w-4 text-green-500" />
            <span className="text-sm font-medium text-green-700 dark:text-green-400">
              可以发布
            </span>
          </>
        ) : (
          <>
            <XCircle className="h-4 w-4 text-destructive" />
            <span className="text-sm font-medium text-destructive">
              存在阻断项
            </span>
          </>
        )}
      </div>

      {validation.blockers.length > 0 && (
        <div className="space-y-1">
          {validation.blockers.map((item, idx) => (
            <div
              key={`b-${idx}`}
              className="flex items-start gap-1.5 text-xs text-destructive"
            >
              <XCircle className="mt-0.5 h-3 w-3 shrink-0" />
              <span>{item.message}</span>
            </div>
          ))}
        </div>
      )}

      {validation.warnings.length > 0 && (
        <div className="space-y-1">
          {validation.warnings.map((item, idx) => (
            <div
              key={`w-${idx}`}
              className="flex items-start gap-1.5 text-xs text-amber-600 dark:text-amber-400"
            >
              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
              <span>{item.message}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
