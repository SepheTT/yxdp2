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
import type { RunProgressState } from "@/lib/run-progress";
import {
  agentActivityModeLabel,
  buildAgentActivityView,
  type AgentActivityTask,
} from "./agentActivity";

import { ExecutionProcessCard, ExecutionTimeline, executionDuration, type ExecutionStep } from "./ExecutionTimeline";

function taskDot(task: AgentActivityTask) {
  if (task.displayStatus === "completed") return <CheckCircle2 className="size-3.5 text-success-fg" />;
  if (task.displayStatus === "failed" || task.displayStatus === "blocked") return <AlertTriangle className="size-3.5 text-warning-fg" />;
  if (task.displayStatus === "in_progress") return <Loader2 className="size-3.5 animate-spin text-primary" />;
  return <CircleDot className="size-3.5 text-muted-foreground" />;
}

export function AgentActivityCard({
  runProgress,
  isComplete,
  toolCallId,
  actionSlot,
  mode,
  taskRoute = false,
  onRetryDelivery,
  className,
}: {
  runProgress?: RunProgressState;
  isComplete?: boolean;
  toolCallId?: string;
  actionSlot?: ReactNode;
  mode?: "source_qa";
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

  // 用户口径（2026-09-26）："思考第一句：执行过程 资料问答 已完成，后面没有耗时" +
  // "正文的开始有一句：资料问答 · 已生成 · 未独立模型核查，这个重复了，最好合并到思考开始的第一句"
  // + "资料问答那个要统一" —— 耗时统一用**墙钟**：与增强核验那条（pi-execution-rail 用 run 的
  // duration_ms）口径一致，取本回合进度事件里最早/最晚的 created_at 之差（事件都自带 created_at，
  // 见 source_qa_progress.py:16）；事件里没有时间戳时才退回"各步骤耗时之和"，一个都没有就不写。
  const sourceQaStepMs = steps.reduce(
    (sum, step) => sum + (typeof step.durationMs === "number" && step.durationMs > 0 ? step.durationMs : 0),
    0,
  );
  const eventTimes = (runProgress?.events || [])
    .map((event) => (event.created_at ? Date.parse(event.created_at) : Number.NaN))
    .filter((value) => Number.isFinite(value));
  const wallMs = eventTimes.length >= 2 ? Math.max(...eventTimes) - Math.min(...eventTimes) : undefined;
  const sourceQaDurationMs = mode === "source_qa" ? (wallMs ?? (sourceQaStepMs > 0 ? sourceQaStepMs : undefined)) : undefined;

  return (
    <ExecutionProcessCard
      className={className}
      toolCallId={toolCallId}
      testId={mode === "source_qa" ? "source-qa-progress" : "agent-activity-progress"}
      modeLabel={agentActivityModeLabel(view, mode, taskRoute)}
      status={view.status}
      statusLabel={view.awaitingUserSelection ? view.badgeLabel : undefined}
      // 顺序按用户口径：思考过程/思考已完成 · 资料问答 · **未独立模型核查** · 已完成 · 耗时（耗时放最后）。
      statusSuffix={mode === "source_qa" ? "未独立模型核查" : undefined}
      durationMs={mode === "source_qa" ? sourceQaDurationMs : undefined}
      summary={mode === "source_qa" ? undefined : view.subtitle}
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
