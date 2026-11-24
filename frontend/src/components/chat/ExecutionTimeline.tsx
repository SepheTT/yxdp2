"use client";

import { useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, CircleDot, Loader2, Square, XCircle } from "lucide-react";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";
import { executionDuration } from "@/lib/execution-duration";

export type ExecutionStatus = "running" | "success" | "failed" | "cancelled" | "degraded" | "recorded" | "skipped" | "no_match";
export type ExecutionStep = {
  id: string | number;
  title: string;
  summary?: string;
  status: ExecutionStatus;
  durationMs?: number;
};

const labels: Record<ExecutionStatus, string> = {
  running: "进行中", success: "已完成", failed: "没跑完", cancelled: "已停止",
  degraded: "已降级完成", recorded: "已记录", skipped: "未执行", no_match: "未匹配",
};

function StepIcon({ status }: { status: ExecutionStatus }) {
  const cls = "size-5 shrink-0";
  if (status === "success") return <CheckCircle2 className={cn(cls, "text-success-fg")} aria-hidden="true" />;
  if (status === "failed") return <XCircle className={cn(cls, "text-danger-fg")} aria-hidden="true" />;
  if (status === "degraded") return <AlertTriangle className={cn(cls, "text-warning-fg")} aria-hidden="true" />;
  if (status === "cancelled") return <Square className={cn(cls, "text-muted-foreground")} aria-hidden="true" />;
  if (status === "running") return <Loader2 className={cn(cls, "motion-safe:animate-spin text-primary")} aria-hidden="true" />;
  return <CircleDot className={cn(cls, "text-muted-foreground")} aria-hidden="true" />;
}

/** Shared display only: never infer success from a later event or invent duration. */
export function ExecutionTimeline({ steps, rowTestId }: { steps: ExecutionStep[]; rowTestId?: string }) {
  return (
    <ol aria-label="执行步骤" className="relative space-y-0" data-testid="execution-timeline">
      {steps.map((step, index) => (
        <li key={step.id} className="relative flex min-w-0 gap-3 pb-5 last:pb-0 sm:gap-4" data-testid={rowTestId} data-step-status={step.status}>
          {index < steps.length - 1 ? <span aria-hidden="true" className="absolute bottom-0 left-[11px] top-6 border-l border-faint" /> : null}
          <span className="relative z-10 flex size-6 shrink-0 items-center justify-center"><StepIcon status={step.status} /></span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
              <p className="min-w-0 break-words text-[15px] font-semibold leading-6 text-foreground">{step.title}</p>
              <span className="shrink-0 text-[12px] leading-6 text-muted-foreground">
                {labels[step.status]}{executionDuration(step.durationMs) ? ` · ${executionDuration(step.durationMs)}` : ""}
              </span>
            </div>
            {step.summary ? <p className="mt-1 whitespace-pre-wrap break-words text-[14px] leading-6 text-muted-foreground">{step.summary}</p> : null}
          </div>
        </li>
      ))}
    </ol>
  );
}

/** A single disclosure for the entire process; step details are always inline. */
export function ExecutionProcessCard({
  modeLabel, status, statusLabel, summary, durationMs, count, children, actions, className, testId, toolCallId, compactLabel,
}: {
  modeLabel: string;
  status: ExecutionStatus;
  statusLabel?: string;
  summary?: ReactNode;
  durationMs?: number;
  count: number;
  children: ReactNode;
  actions?: ReactNode;
  className?: string;
  testId?: string;
  toolCallId?: string;
  compactLabel?: string;
}) {
  const [open, setOpen] = useState(!compactLabel);
  if (compactLabel) {
    return <Collapsible open={open} onOpenChange={setOpen} data-testid={testId}
      className={cn("my-2 min-w-0 rounded-lg border border-faint bg-surface-raised text-sm text-muted-foreground", className)}>
      <CollapsibleTrigger className="flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left focus-visible:outline focus-visible:outline-2">
        <span>{compactLabel}{executionDuration(durationMs) ? ` · ${executionDuration(durationMs)}` : ""}</span>
        <ChevronDown aria-hidden="true" className={cn("size-4", open && "rotate-180")} />
      </CollapsibleTrigger>
      <CollapsibleContent className="space-y-3 px-3 pb-3 pt-2">{children}</CollapsibleContent>
      {actions ? <div className="px-3 pb-3">{actions}</div> : null}
    </Collapsible>;
  }
  return (
    <Collapsible open={open} onOpenChange={setOpen} className={cn("my-3 min-w-0 rounded-[18px] bg-surface-raised p-4 sm:p-5", className)} data-testid={testId} data-tool-call-id={toolCallId} data-execution-process="true">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="text-[16px] font-semibold text-foreground">执行过程</h3>
            <span className="rounded-md bg-info-bg px-2 py-0.5 text-[12px] font-medium text-primary">{modeLabel}</span>
            <span className={cn("text-[12px]", status === "failed" || status === "degraded" ? "text-warning-fg" : "text-muted-foreground")}>
              {statusLabel || labels[status]}{executionDuration(durationMs) ? ` · ${executionDuration(durationMs)}` : ""}
            </span>
          </div>
          {summary ? <div className="mt-1.5 text-[14px] leading-6 text-muted-foreground">{summary}</div> : null}
        </div>
        <CollapsibleTrigger className="flex shrink-0 items-center gap-1.5 rounded-md py-1 text-[14px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <span>{open ? "收起过程" : "查看过程"}{count > 0 ? `（${count}）` : ""}</span>
          <ChevronDown aria-hidden="true" className={cn("size-4 transition-transform", open && "rotate-180")} />
        </CollapsibleTrigger>
      </div>
      <CollapsibleContent className="mt-5 space-y-4">{children}</CollapsibleContent>
      {actions ? <div className="mt-3">{actions}</div> : null}
    </Collapsible>
  );
}
