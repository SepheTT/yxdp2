"use client";

import { useMemo, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleDot,
  Loader2,
  Search,
  RotateCcw,
  Wrench,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";
import type { RunProgressState } from "@/lib/run-progress";
import {
  buildAgentActivityView,
  type AgentActivityStatus,
  type AgentActivityTask,
} from "./agentActivity";

function statusIcon(status: AgentActivityStatus, awaitingUserSelection: boolean) {
  if (awaitingUserSelection) return <CircleDot className="size-4 text-primary" />;
  if (status === "success") return <CheckCircle2 className="size-4 text-success-fg" />;
  if (status === "failed") return <AlertTriangle className="size-4 text-warning-fg" />;
  if (status === "cancelled") return <CircleDot className="size-4 text-muted-foreground" />;
  return <Loader2 className="size-4 animate-spin text-primary" />;
}

function badgeClass(status: AgentActivityStatus, awaitingUserSelection: boolean): string {
  if (awaitingUserSelection) return "border-info-border bg-info-bg text-info-fg";
  if (status === "success") return "border-success-border bg-success-bg text-success-fg";
  if (status === "failed") return "border-warning-border bg-warning-bg text-warning-fg";
  if (status === "cancelled") return "border-faint bg-surface-subtle text-muted-foreground";
  return "border-info-border bg-info-bg text-info-fg";
}

function taskDot(task: AgentActivityTask) {
  if (task.status === "completed") return <CheckCircle2 className="size-3.5 text-success-fg" />;
  if (task.status === "failed" || task.status === "blocked") return <AlertTriangle className="size-3.5 text-warning-fg" />;
  if (task.status === "in_progress") return <Loader2 className="size-3.5 animate-spin text-primary" />;
  return <CircleDot className="size-3.5 text-muted-foreground" />;
}

export function AgentActivityCard({
  runProgress,
  isComplete,
  toolCallId,
  actionSlot,
  compactCompleted = false,
  onRetryDelivery,
  className,
}: {
  runProgress?: RunProgressState;
  isComplete?: boolean;
  toolCallId?: string;
  actionSlot?: ReactNode;
  compactCompleted?: boolean;
  onRetryDelivery?: (childRunId: string) => Promise<unknown>;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [compactOpen, setCompactOpen] = useState(false);
  const [retryingDelivery, setRetryingDelivery] = useState(false);
  const [deliveryRecovered, setDeliveryRecovered] = useState(false);
  const view = useMemo(
    () => buildAgentActivityView(runProgress, { isComplete }),
    [runProgress, isComplete],
  );
  const visibleTasks = view.tasks.slice(0, 5);
  const hiddenTaskCount = Math.max(0, view.tasks.length - visibleTasks.length);
  const showDetails = view.steps.length > 0 && !view.compact;

  const activityCard = (
    <div
      className={cn("mt-3 overflow-hidden rounded-[18px] bg-surface-subtle/60 shadow-[0_1px_0_rgba(255,255,255,0.65)_inset]", className)}
      data-tool-call-id={toolCallId}
    >
      <div className="flex items-start gap-3 px-3 py-3">
        <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-background/80">
          {statusIcon(view.status, view.awaitingUserSelection)}
        </div>
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium text-foreground">{view.title}</span>
            <Badge variant="outline" className={cn("h-5 px-1.5 text-[10px]", badgeClass(view.status, view.awaitingUserSelection))}>
              {view.badgeLabel}
            </Badge>
          </div>
          <div className="text-sm text-muted-foreground">{view.subtitle}</div>
        </div>
      </div>

      {view.tasks.length > 0 ? (
        <div className="mx-3 mb-3 rounded-[14px] bg-background/60 px-3 py-3">
          <div className="mb-2 flex items-center justify-between gap-2">
            <div className="text-xs font-medium text-foreground">任务进度</div>
            {view.taskCounts?.total ? (
              <span className="text-[11px] text-muted-foreground">
                {view.taskCounts.completed ?? 0}/{view.taskCounts.total} 已完成
              </span>
            ) : null}
          </div>
          <div className="space-y-1.5">
            {visibleTasks.map((task) => (
              <div key={task.taskId} className="flex min-w-0 items-start gap-2 text-xs">
                <span className="mt-0.5 shrink-0">{taskDot(task)}</span>
                <span className="min-w-0 flex-1 break-words text-foreground">{task.subject}</span>
                <span className="shrink-0 text-muted-foreground">{task.statusLabel}</span>
              </div>
            ))}
          </div>
          {hiddenTaskCount > 0 ? (
            <div className="mt-2 text-[11px] text-muted-foreground">还有 {hiddenTaskCount} 项</div>
          ) : null}
        </div>
      ) : null}

      {view.discovery ? (
        <div className="mx-3 mb-2 rounded-[14px] bg-background/55 px-3 py-2">
          <div className="flex min-w-0 items-start gap-2 text-xs">
            <Search className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
            <div className="min-w-0">
              <div className="font-medium text-foreground">{view.discovery.title}</div>
              {view.discovery.summary ? (
                <div className="mt-0.5 text-muted-foreground">{view.discovery.summary}</div>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {view.skillCalls.length > 0 ? (
        <div className="mx-3 mb-2 rounded-[14px] bg-background/55 px-3 py-2">
          <div className="mb-1.5 text-xs font-medium text-foreground">使用的能力</div>
          <div className="space-y-1.5">
            {view.skillCalls.map((call) => (
              <div key={call.key} className="flex min-w-0 items-start gap-2 text-xs">
                <Wrench className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
                <div className="min-w-0 flex-1">
                  <div className="break-words text-foreground">{call.name}</div>
                  {call.detail ? (
                    <div className="mt-0.5 line-clamp-2 text-muted-foreground">{call.detail}</div>
                  ) : null}
                </div>
                <span className="shrink-0 text-muted-foreground">{call.statusLabel}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {view.notices.length > 0 ? (
        <div className="mx-3 mb-2 rounded-[14px] bg-warning-bg px-3 py-2">
          <div className="space-y-1">
            {view.notices.map((notice) => (
              <div key={notice.seq} className="flex items-start gap-2 text-xs text-warning-fg">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                <span className="break-words">{notice.text}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {view.deliveryRecovery ? (
        <div className="px-3 pb-3">
          {view.deliveryRecovery.status === "recovered" || deliveryRecovered ? (
            <div className="text-xs text-success-fg">文件已恢复到当前会话</div>
          ) : (
            <Button
              variant="secondary"
              size="sm"
              disabled={retryingDelivery || !onRetryDelivery}
              onClick={() => {
                if (!onRetryDelivery) return;
                setRetryingDelivery(true);
                void onRetryDelivery(view.deliveryRecovery!.childRunId)
                  .then(() => setDeliveryRecovered(true))
                  .catch(() => undefined)
                  .finally(() => setRetryingDelivery(false));
              }}
            >
              {retryingDelivery ? (
                <Loader2 className="mr-1.5 size-3.5 animate-spin" />
              ) : (
                <RotateCcw className="mr-1.5 size-3.5" />
              )}
              {retryingDelivery ? "正在重试交付" : "重试交付"}
            </Button>
          )}
        </div>
      ) : null}

      {actionSlot ? (
        <div className="px-3 pb-3">
          {actionSlot}
        </div>
      ) : null}

      {showDetails ? (
        <Collapsible open={open} onOpenChange={setOpen}>
          <CollapsibleTrigger className="flex w-full items-center justify-between px-3 py-2 text-xs text-muted-foreground transition-colors hover:bg-background/50 hover:text-foreground">
            <span>查看步骤</span>
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </CollapsibleTrigger>
          <CollapsibleContent>
            <div className="mx-3 mb-3 space-y-1.5 rounded-[14px] bg-background/55 px-3 py-2">
              {view.steps.map((step, index) => (
                <div key={step.seq} className="flex min-w-0 gap-2 text-[11px] text-muted-foreground">
                  <span className="shrink-0 text-muted-foreground">{index + 1}.</span>
                  <span className="min-w-0 flex-1 break-words">
                    {step.title}
                    {step.summary ? <span className="text-muted-foreground"> · {step.summary}</span> : null}
                  </span>
                </div>
              ))}
            </div>
          </CollapsibleContent>
        </Collapsible>
      ) : null}
    </div>
  );

  if (compactCompleted) {
    return (
      <Collapsible open={compactOpen} onOpenChange={setCompactOpen}>
        <div
          className={cn("mt-2", className)}
          data-tool-call-id={toolCallId}
          data-agent-activity-compact="true"
        >
          <CollapsibleTrigger className="flex items-center gap-2 rounded-full px-1 py-1 text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[rgba(24,183,200,0.24)]">
            <CheckCircle2 className="size-3.5 text-success-fg" />
            <span>已完成</span>
            <span className="text-muted-foreground">·</span>
            <span>{compactOpen ? "收起执行过程" : "查看执行过程"}</span>
            {compactOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
          </CollapsibleTrigger>
          <CollapsibleContent>
            {activityCard}
          </CollapsibleContent>
        </div>
      </Collapsible>
    );
  }

  return activityCard;
}
