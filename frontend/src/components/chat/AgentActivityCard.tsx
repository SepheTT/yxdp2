"use client";

import { useMemo, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDot,
  Loader2,
  Search,
  RotateCcw,
  Wrench,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import type { RunProgressEvent, RunProgressState } from "@/lib/run-progress";
import { getRunResultStatus } from "@/lib/run-result-status";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import {
  agentActivityModeLabel,
  buildAgentActivityView,
  type AgentActivityTask,
} from "./agentActivity";

import { ExecutionProcessCard, ExecutionTimeline, type ExecutionStep } from "./ExecutionTimeline";

function taskDot(task: AgentActivityTask) {
  if (task.displayStatus === "completed") return <CheckCircle2 className="size-3.5 text-success-fg" />;
  if (task.displayStatus === "failed" || task.displayStatus === "blocked") return <AlertTriangle className="size-3.5 text-warning-fg" />;
  if (task.displayStatus === "in_progress") return <Loader2 className="size-3.5 animate-spin text-primary" />;
  return <CircleDot className="size-3.5 text-muted-foreground" />;
}

export function sourceQaElapsed(events: readonly RunProgressEvent[]) {
  const recorded = events.filter(event => event.event_type === "source_qa_progress" && event.payload?.historical_summary !== true);
  const first = recorded[0];
  if (first?.status !== "running" || !first.created_at) return undefined;
  const end = recorded.find(event => ["success", "failed", "cancelled"].includes(event.status));
  if (!end?.created_at || end.seq <= first.seq) return undefined;
  const elapsed = Date.parse(end.created_at) - Date.parse(first.created_at);
  return Number.isFinite(elapsed) && elapsed >= 0 ? elapsed : undefined;
}

export function AgentActivityCard({
  runProgress,
  isComplete,
  toolCallId,
  actionSlot,
  mode,
  taskRoute = false,
  sourceQaHasSources = false,
  onRetryDelivery,
  className,
}: {
  runProgress?: RunProgressState;
  isComplete?: boolean;
  toolCallId?: string;
  actionSlot?: ReactNode;
  mode?: "source_qa";
  sourceQaHasSources?: boolean;
  /** The in-flight request is known to be task handling before the run says so. */
  taskRoute?: boolean;
  onRetryDelivery?: (childRunId: string) => Promise<unknown>;
  className?: string;
}) {
  const [retryingDelivery, setRetryingDelivery] = useState(false);
  const [deliveryRecovered, setDeliveryRecovered] = useState(false);
  const view = useMemo(
    () => buildAgentActivityView(runProgress, { isComplete, mode }),
    [runProgress, isComplete, mode],
  );
  const visibleTasks = view.tasks.slice(0, 5);
  const hiddenTaskCount = Math.max(0, view.tasks.length - visibleTasks.length);
  const steps: ExecutionStep[] = view.steps.map((step, index) => ({
    id: step.seq, title: step.title, summary: step.summary, durationMs: step.durationMs,
    status: ["success", "done", "completed", "succeeded"].includes(step.status) ? "success"
      : ["failed", "error", "blocked"].includes(step.status) ? "failed"
      : step.status === "cancelled" ? "cancelled"
      : step.status === "degraded" ? "degraded"
      : index === view.steps.length - 1 && view.status === "running" ? "running" : "recorded",
  }));

  if (mode === "source_qa") {
    const status = runProgress?.status ?? view.status;
    const stopped = status === "failed" || status === "cancelled";
    const label = status === "success" && sourceQaHasSources ? "查过资料"
      : stopped ? "查看处理过程"
      : status === "running" ? "进行中 · 正在查资料"
      : getRunResultStatus({status})?.label ?? "查看处理过程";
    const completedSteps = steps.filter(step => step.status !== "failed" && step.status !== "cancelled");
    return <ExecutionProcessCard className={className} testId="source-qa-progress" modeLabel="资料问答"
      status={view.status} count={0} compactLabel={label} durationMs={sourceQaElapsed(runProgress?.events ?? [])}>
      {completedSteps.length > 0 ? <ExecutionTimeline steps={completedSteps.map(step => ({...step, summary: undefined}))} /> : null}
      {completedSteps.some(step => step.summary) && <AdminTechnicalDetails>{() => <ExecutionTimeline steps={completedSteps} />}</AdminTechnicalDetails>}
    </ExecutionProcessCard>;
  }

  return (
    <ExecutionProcessCard
      className={className}
      toolCallId={toolCallId}
      testId="agent-activity-progress"
      modeLabel={agentActivityModeLabel(view, mode, taskRoute)}
      status={view.status}
      statusLabel={view.awaitingUserSelection ? view.badgeLabel : undefined}
      summary={view.subtitle}
      count={steps.length}
      actions={actionSlot}
    >
      {view.tasks.length > 0 ? (
        <div className="border-b border-faint pb-4">
          <div className="mb-2 flex items-center justify-between gap-2">
            <div className="text-xs font-medium text-foreground">任务进度</div>
            {view.taskCounts?.total ? (
              <span className="text-[11px] text-muted-foreground">
                {view.taskCounts.completed ?? 0}/{view.taskCounts.total} 已完成
                {view.taskCounts.incomplete ? ` · ${view.taskCounts.incomplete} 未完成` : ""}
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
        <div className="pb-2">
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
        <div className="pb-2">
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

      {steps.length > 0 ? <ExecutionTimeline steps={steps} /> : null}
    </ExecutionProcessCard>
  );
}
