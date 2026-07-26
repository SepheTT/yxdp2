"use client";

import React, { useState } from "react";
import { Loader2 } from "lucide-react";

import { formatDocumentDerivationProgress } from "@/lib/document-distillation-workbench";

/**
 * Non-blocking running state for a targeted derivation.
 *
 * Deliberately a strip of text, not an overlay or a modal: the run happens in
 * the background, so 原文, 切片, 问答 and navigation must all stay usable while it
 * proceeds. "查看进度" expands in place for the same reason.
 */
export function DocumentTargetedProgressBanner({
  objectiveText,
  completedUnits,
  totalUnits,
  progressPercent,
}: {
  objectiveText?: string | null;
  completedUnits?: number | null;
  totalUnits?: number | null;
  progressPercent?: number | null;
}) {
  const [expanded, setExpanded] = useState(false);
  const total = Number(totalUnits || 0);
  const completed = Number(completedUnits || 0);
  const percent = total > 0
    ? Math.min(100, Math.round((completed / total) * 100))
    : Math.min(100, Math.max(0, Number(progressPercent || 0)));
  const progressText = formatDocumentDerivationProgress({
    completed_units: completedUnits,
    total_units: totalUnits,
    progress_percent: progressPercent,
  });

  return (
    <section
      className="border-b bg-surface-subtle px-5 py-3"
      aria-live="polite"
      data-testid="targeted-progress-banner"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <Loader2 className="size-4 animate-spin text-muted-foreground" />
        <span className="font-medium">正在按目标整理</span>
        {progressText ? <span className="text-muted-foreground">{progressText}</span> : null}
        <span className="text-xs text-muted-foreground">
          任务会在后台继续，你可以继续阅读、问文档或离开页面
        </span>
        <button
          type="button"
          className="text-xs underline underline-offset-2"
          data-testid="targeted-progress-toggle"
          onClick={() => setExpanded((current) => !current)}
        >
          {expanded ? "收起进度" : "查看进度"}
        </button>
      </div>
      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-border-faint">
        <div className="h-full rounded-full bg-foreground/60" style={{ width: `${percent}%` }} />
      </div>
      {expanded ? (
        <div className="mt-2 text-xs text-muted-foreground" data-testid="targeted-progress-detail">
          <div>整理目标：{objectiveText?.trim() || "未记录整理目标"}</div>
          {progressText ? <div className="mt-0.5">{progressText}</div> : null}
        </div>
      ) : null}
    </section>
  );
}
